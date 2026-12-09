"""Vintage Wardrobe Watcher - eBay Browse API search, SQLite archive and HTML report."""
import argparse
import base64
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

import requests
from dotenv import load_dotenv

import brands
import measure
import search_prefilter
import shortlist
import ship_from
import garment_route
import group_priority
import tradera

ROOT = Path(__file__).resolve().parent
DB = ROOT / 'wardrobe.sqlite3'
CATALOG = ROOT / 'wardrobe.json'
REVIEW_STATUSES = ('unreviewed', 'saved', 'rejected', 'purchased')
backup_error = None  # why today's automatic database backup failed, if it did
MAX_ATTEMPTS = 3  # a listing whose analysis keeps failing is given up after this many tries
SHORT_LINK_HOSTS = {'ebay.us', 'ebay.io'}  # share links from the eBay app, without the item number
# The website must be eBay itself (www.ebay.co.uk, ebay.com, ebay.com.au ...), not a lookalike such as
# ebay.com.example.net or notebay.com. The path matches both /itm/123456789012 and the older
# /itm/Some-Title-Words/123456789012 form; tracking parameters are ignored.
EBAY_HOST = re.compile(r'(?:^|\.)ebay\.[a-z]{2,3}(?:\.[a-z]{2})?$', re.IGNORECASE)
EBAY_ITEM_PATH = re.compile(r'^/itm/(?:[^/]+/)?(\d{9,15})(?:/|$)', re.IGNORECASE)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def ebay_item_key(url):
    """Item ID in the Browse API's own format ('v1|<item number>|0') for an eBay listing URL, else None.

    Using the API's format means a listing added by hand and the same listing found later
    by the API search end up as one record. (Listings with size/colour variations get a
    different suffix from the API, so those can still appear twice.)
    """
    parsed = urlparse((url or '').strip())
    if parsed.scheme not in ('http', 'https') or not EBAY_HOST.search(parsed.hostname or ''):
        return None
    match = EBAY_ITEM_PATH.match(parsed.path)
    return f'v1|{match.group(1)}|0' if match else None


def listing_key(url):
    """The database key for an eBay or Tradera listing URL, else None."""
    return ebay_item_key(url) or tradera.item_key(url)


def can_fetch_full_listing(item_id):
    """True for listings whose full photos and description can be fetched again from an API."""
    return item_id.startswith(('v1|', tradera.KEY_PREFIX))


def resolve_ebay_url(url):
    """Follow an eBay share link (ebay.us/..., ebay.io/...) to the listing it points to.

    Other addresses are returned unchanged. Raises requests.RequestException if the link can't be followed.
    """
    host = urlparse(url).netloc.lower().removeprefix('www.')
    if host not in SHORT_LINK_HOSTS:
        return url
    r = requests.get(url, headers=measure.BROWSER_HEADERS, allow_redirects=True, timeout=15, stream=True)
    r.close()
    for candidate in [r.url] + [hop.headers.get('Location', '') for hop in r.history]:
        if ebay_item_key(candidate):
            return candidate
    return r.url


def has_flag(conn, key):
    return conn.execute('SELECT 1 FROM meta WHERE key=?', (key,)).fetchone() is not None


def set_flag(conn, key):
    conn.execute('INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)', (key, utc_now()))


def _add_column(conn, table, column, declaration):
    if column not in {row[1] for row in conn.execute(f'PRAGMA table_info({table})')}:
        conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {declaration}')


def _migrate_v04(conn):
    """One-time fixes for databases made by v0.3. Runs once per database file."""
    if has_flag(conn, 'migrated_v0.4'):
        return
    # v0.3 seeded these two trousers under W009/W010, which are the flannel trousers in wardrobe.json.
    conn.execute('''UPDATE owned_garments SET wardrobe_id=NULL WHERE
        (wardrobe_id='W009' AND name='High-waisted pleated chinos') OR
        (wardrobe_id='W010' AND name='Second high-waisted pleated trousers')''')
    # A register that already has garments counts as seeded, so deleting them never re-seeds.
    if conn.execute('SELECT COUNT(*) FROM owned_garments').fetchone()[0]:
        set_flag(conn, 'garments_seeded')
    # Listing notes now live only in listing_reviews.
    conn.execute("""INSERT OR IGNORE INTO listing_reviews(item_id,status,notes)
        SELECT item_id, COALESCE(NULLIF(status,''),'unreviewed'), notes FROM listings
        WHERE COALESCE(notes,'') != ''""")
    # Manually entered eBay listings are re-keyed to their eBay item number.
    manual = conn.execute("SELECT item_id,url FROM listings WHERE item_id LIKE 'manual:%'").fetchall()
    for old_key, url in manual:
        new_key = ebay_item_key(url)
        if not new_key or conn.execute('SELECT 1 FROM listings WHERE item_id=?', (new_key,)).fetchone():
            continue  # not an eBay URL, or a record for that item exists already: leave it alone
        for table in ('listings', 'price_history', 'matches', 'listing_reviews'):
            conn.execute(f'UPDATE {table} SET item_id=? WHERE item_id=?', (new_key, old_key))
    set_flag(conn, 'migrated_v0.4')


LISTING_TABLES = ('listings', 'price_history', 'matches', 'listing_reviews', 'listing_photos',
                  'listing_analysis', 'listing_measurements', 'listing_materials', 'listing_source_snapshots')


def _migrate_v08(conn):
    """Tradera listings imported in the European tab before v0.8 were keyed by a code made from the
    link; give them their item number, as the Tradera search does. Runs once per database file."""
    if has_flag(conn, 'migrated_v0.8'):
        return
    tables = [t for t in LISTING_TABLES if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()]
    for old_key, url in conn.execute("SELECT item_id,url FROM listings WHERE item_id LIKE 'tradera:%'").fetchall():
        suffix = old_key[len(tradera.KEY_PREFIX):]
        new_key = tradera.item_key(url)
        if (suffix.isdigit() and len(suffix) <= 10) or not new_key or \
                conn.execute('SELECT 1 FROM listings WHERE item_id=?', (new_key,)).fetchone():
            continue  # already an item number, no item number in the link, or that listing exists: leave it
        for table in tables:
            conn.execute(f'UPDATE {table} SET item_id=? WHERE item_id=?', (new_key, old_key))
    set_flag(conn, 'migrated_v0.8')


def connect():
    global backup_error
    from db_backup import automatic_backup
    try:
        automatic_backup(DB)  # snapshot before any schema migrations or writes
        backup_error = None
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        # A failed copy must not lock you out: the app (and its restore button) still has to open.
        backup_error = f'{type(exc).__name__}: {exc}'
        print(f'Warning: automatic backup of {Path(DB).name} failed ({backup_error})', file=sys.stderr)
    conn = sqlite3.connect(DB)
    conn.execute('''CREATE TABLE IF NOT EXISTS listings (
        item_id TEXT PRIMARY KEY, title TEXT NOT NULL, url TEXT, image_url TEXT,
        seller TEXT, price REAL, currency TEXT, first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL, fingerprint TEXT, notes TEXT DEFAULT '',
        status TEXT DEFAULT 'unreviewed')''')  # notes/status are legacy; reviews live in listing_reviews
    _add_column(conn, 'listings', 'buying_options', "TEXT DEFAULT ''")
    _add_column(conn, 'listings', 'shipping_cost', 'REAL')
    _add_column(conn, 'listings', 'shipping_currency', "TEXT DEFAULT ''")
    # Auctions: the leading bid (or the opening bid when nobody has bid) and how many bids there are.
    # NULL when the source didn't say. For a listing with a buy-now price too, `price` is the buy-now price.
    _add_column(conn, 'listings', 'current_bid', 'REAL')
    _add_column(conn, 'listings', 'bid_count', 'INTEGER')
    # Where the listing can be delivered: 'NO' (to Norway), 'SE' (to your Swedish address), NULL (not known).
    # A listing once seen shipping to Norway stays 'NO'. shipping_checked_at: when Tradera shipping was looked up.
    had_delivery = 'delivery_country' in {row[1] for row in conn.execute('PRAGMA table_info(listings)')}
    _add_column(conn, 'listings', 'delivery_country', 'TEXT')
    _add_column(conn, 'listings', 'shipping_checked_at', 'TEXT')
    # The seller's country (eBay's item location). Older eBay listings get it when a search finds them again.
    _add_column(conn, 'listings', 'item_country', 'TEXT')
    conn.execute("UPDATE listings SET item_country='SE' WHERE item_id LIKE 'tradera:%' AND item_country IS NULL")
    if not had_delivery:  # listings found by the eBay search before v0.8 were all searched as shipping to Norway
        conn.execute("UPDATE listings SET delivery_country='NO' WHERE item_id LIKE 'v1|%' AND COALESCE(buying_options,'') != ''")
    conn.execute('''CREATE TABLE IF NOT EXISTS price_history (
        item_id TEXT NOT NULL, observed_at TEXT NOT NULL, price REAL,
        currency TEXT, PRIMARY KEY(item_id, observed_at))''')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_fingerprint ON listings(fingerprint)')
    conn.execute('''CREATE TABLE IF NOT EXISTS matches (
        item_id TEXT NOT NULL, wardrobe_id TEXT NOT NULL,
        PRIMARY KEY(item_id,wardrobe_id))''')
    conn.execute('''CREATE TABLE IF NOT EXISTS listing_reviews (
        item_id TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'unreviewed',
        notes TEXT DEFAULT '')''')
    conn.execute('''CREATE TABLE IF NOT EXISTS owned_garments (
        garment_id INTEGER PRIMARY KEY AUTOINCREMENT, wardrobe_id TEXT, name TEXT NOT NULL,
        brand TEXT DEFAULT '', size TEXT DEFAULT '', fit TEXT DEFAULT 'good',
        notes TEXT DEFAULT '', image_url TEXT DEFAULT '', created_at TEXT NOT NULL)''')
    # Which listing a garment in the register was imported from (owned_import.py), so the same purchase is
    # never registered twice. Garments typed in by hand have no row here.
    conn.execute('''CREATE TABLE IF NOT EXISTS owned_garment_sources (
        garment_id INTEGER PRIMARY KEY, listing_key TEXT NOT NULL UNIQUE, url TEXT DEFAULT '',
        source TEXT DEFAULT '', imported_at TEXT NOT NULL)''')
    conn.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)')
    # Photo reading. (Databases from the first DeepSeek version also have a listings.measurements
    # column; it is no longer used.)
    conn.execute('''CREATE TABLE IF NOT EXISTS listing_photos (
        item_id TEXT NOT NULL, position INTEGER NOT NULL, url TEXT NOT NULL,
        PRIMARY KEY(item_id, position))''')
    conn.execute('''CREATE TABLE IF NOT EXISTS listing_analysis (
        item_id TEXT PRIMARY KEY, status TEXT NOT NULL, analyzed_at TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, photo_count INTEGER DEFAULT 0, model TEXT DEFAULT '',
        error TEXT DEFAULT '', raw TEXT DEFAULT '')''')
    conn.execute('''CREATE TABLE IF NOT EXISTS listing_measurements (
        item_id TEXT NOT NULL, name TEXT NOT NULL, value_cm REAL NOT NULL, raw_value REAL, raw_unit TEXT,
        flat INTEGER, source TEXT, confidence TEXT, note TEXT DEFAULT '',
        PRIMARY KEY(item_id, name))''')
    # Your own target ranges for the traffic light, in cm with widths flat.
    conn.execute('''CREATE TABLE IF NOT EXISTS fit_targets (
        garment_type TEXT NOT NULL, name TEXT NOT NULL, min_cm REAL, max_cm REAL,
        PRIMARY KEY(garment_type, name))''')
    # Fabric composition read from labels and text, one row per part (shell, lining, other) and fibre.
    conn.execute('''CREATE TABLE IF NOT EXISTS listing_materials (
        item_id TEXT NOT NULL, part TEXT NOT NULL, fibre TEXT NOT NULL, percent REAL, source TEXT,
        confidence TEXT, raw TEXT DEFAULT '', PRIMARY KEY(item_id, part, fibre))''')
    _add_column(conn, 'listing_measurements', 'verification_status', "TEXT NOT NULL DEFAULT 'legacy_unverified'")
    # Listings analysed before fabric reading existed have materials_read 0 and are analysed once more.
    _add_column(conn, 'listing_analysis', 'materials_read', 'INTEGER NOT NULL DEFAULT 0')
    # The seller's item specifics and description as sent to DeepSeek, shown in the app.
    _add_column(conn, 'listing_analysis', 'listing_text', "TEXT DEFAULT ''")
    _migrate_v04(conn)
    _migrate_v08(conn)
    _reroute_coats(conn)
    conn.commit()
    return conn


def token():
    client = os.environ.get('EBAY_CLIENT_ID')
    secret = os.environ.get('EBAY_CLIENT_SECRET')
    if not client or not secret:
        raise RuntimeError('Fill in EBAY_CLIENT_ID and EBAY_CLIENT_SECRET in .env')
    credentials = base64.b64encode(f'{client}:{secret}'.encode()).decode()
    r = requests.post('https://api.ebay.com/identity/v1/oauth2/token',
                      headers={'Authorization': f'Basic {credentials}', 'Content-Type': 'application/x-www-form-urlencoded'},
                      data={'grant_type': 'client_credentials', 'scope': 'https://api.ebay.com/oauth/api_scope'}, timeout=30)
    r.raise_for_status()
    return r.json()['access_token']


def _ship_to_country():
    country = os.getenv('EBAY_SHIP_TO_COUNTRY', 'NO').strip().upper()
    if not re.fullmatch(r'[A-Z]{2}', country):
        raise RuntimeError('EBAY_SHIP_TO_COUNTRY must be a two-letter country code, for example NO')
    return country


def swedish_pickup():
    """SWEDISH_PICKUP in .env: you can receive parcels at an address or pickup point in Sweden."""
    return os.environ.get('SWEDISH_PICKUP', '').strip().lower() in ('1', 'true', 'yes', 'on')


def _sweden_marketplace():
    """The eBay site searched for sellers who ship to Sweden (default eBay Germany, the largest in the EU)."""
    return os.getenv('EBAY_SWEDEN_MARKETPLACE_ID', 'EBAY_DE').strip() or 'EBAY_DE'


def _ebay_headers(access_token, country=None, marketplace=None):
    return {'Authorization': f'Bearer {access_token}',
            'X-EBAY-C-MARKETPLACE-ID': marketplace or os.getenv('EBAY_MARKETPLACE_ID', 'EBAY_GB'),
            'X-EBAY-C-ENDUSERCTX': f'contextualLocation=country%3D{country or _ship_to_country()}'}


def get_item(item_id, access_token):
    """The full listing: every photo, the description and the item specifics."""
    r = requests.get(f'https://api.ebay.com/buy/browse/v1/item/{quote(item_id, safe="")}',
                     headers=_ebay_headers(access_token), timeout=45)
    r.raise_for_status()
    return r.json()


def fetch(query, access_token, limit=100, filters=None, country=None, marketplace=None, sort=None):
    """Search results for sellers who ship to `country` (default EBAY_SHIP_TO_COUNTRY), with shipping quoted there."""
    country = country or _ship_to_country()
    headers = _ebay_headers(access_token, country, marketplace)
    for offset in range(0, limit, 200):
        # deliveryCountry limits results to sellers who will ship to that country.
        params = {'q': query, 'limit': min(200, limit - offset), 'offset': offset,
                  'filter': filters or f'deliveryCountry:{country}'}
        if sort:
            params['sort'] = sort
        r = requests.get('https://api.ebay.com/buy/browse/v1/item_summary/search', headers=headers, params=params, timeout=45)
        r.raise_for_status()
        items = r.json().get('itemSummaries', [])
        yield from items
        if len(items) < params['limit']:
            break


def fingerprint(title, seller):
    normalized = re.sub(r'[^a-z0-9]+', ' ', (title or '').lower()).strip()
    return hashlib.sha256(f'{(seller or "").lower()}|{normalized}'.encode()).hexdigest()


def is_auction_only(buying_options):
    options = set((buying_options or '').split(','))
    return 'AUCTION' in options and 'FIXED_PRICE' not in options


def _money(data):
    try:
        return float(data['value']), data.get('currency', '')
    except (KeyError, TypeError, ValueError):
        return None, ''


def _cheapest_shipping(item):
    """Cheapest shipping quote eBay gives for the buyer's country, or (None, '') if there is none."""
    quotes = [_money(option.get('shippingCost')) for option in item.get('shippingOptions') or []]
    quotes = [quote for quote in quotes if quote[0] is not None]
    return min(quotes) if quotes else (None, '')


def store_photos(conn, item_id, photos):
    if photos:
        conn.execute('DELETE FROM listing_photos WHERE item_id=?', (item_id,))
        conn.executemany('INSERT INTO listing_photos(item_id,position,url) VALUES(?,?,?)',
                         [(item_id, n, url) for n, url in enumerate(photos, 1)])


def listing_photos(conn, item_id):
    return [url for (url,) in conn.execute('SELECT url FROM listing_photos WHERE item_id=? ORDER BY position', (item_id,))]


def ingest(conn, item, wardrobe_id=None, delivery=None):
    """Store one listing. delivery: 'NO' or 'SE' when the search says where it can be sent, None otherwise.

    A listing already known to ship to Norway keeps its Norwegian price and shipping when a search for
    Sweden finds it again; only last seen and the wardrobe match are updated.
    """
    item_id = item.get('itemId')
    if not item_id:
        return 'skipped'
    now = utc_now()
    country = ship_from.country_of(item)
    if delivery == 'SE':
        known = conn.execute('SELECT delivery_country FROM listings WHERE item_id=?', (item_id,)).fetchone()
        if known and known[0] == 'NO':
            conn.execute('UPDATE listings SET last_seen=?, item_country=COALESCE(?, item_country) WHERE item_id=?',
                         (now, country, item_id))
            if wardrobe_id:
                conn.execute('INSERT OR IGNORE INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, wardrobe_id))
            return 'seen'
    title = item.get('title', '')
    seller = (item.get('seller') or {}).get('username', '')
    price, currency = _money(item.get('price') or item.get('currentBidPrice'))
    shipping_cost, shipping_currency = _cheapest_shipping(item)
    buying_options = ','.join(item.get('buyingOptions') or [])
    image_url = (item.get('image') or {}).get('imageUrl', '')
    current_bid = _money(item.get('currentBidPrice'))[0]
    try:
        bid_count = int(item['bidCount'])
    except (KeyError, TypeError, ValueError):
        bid_count = None
    old = conn.execute('SELECT price,currency FROM listings WHERE item_id=?', (item_id,)).fetchone()
    conn.execute('''INSERT INTO listings(item_id,title,url,image_url,seller,price,currency,first_seen,last_seen,
        fingerprint,buying_options,shipping_cost,shipping_currency,current_bid,bid_count,delivery_country,item_country)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET
        title=excluded.title,url=excluded.url,image_url=excluded.image_url,
        seller=excluded.seller,price=excluded.price,currency=excluded.currency,
        last_seen=excluded.last_seen,fingerprint=excluded.fingerprint,buying_options=excluded.buying_options,
        -- Tradera search results carry no shipping, so keep the price looked up from the full listing.
        shipping_cost=CASE WHEN excluded.shipping_cost IS NULL AND listings.item_id LIKE 'tradera:%'
            THEN listings.shipping_cost ELSE excluded.shipping_cost END,
        shipping_currency=CASE WHEN excluded.shipping_cost IS NULL AND listings.item_id LIKE 'tradera:%'
            THEN listings.shipping_currency ELSE excluded.shipping_currency END,
        current_bid=excluded.current_bid,bid_count=excluded.bid_count,
        delivery_country=COALESCE(excluded.delivery_country,listings.delivery_country),
        item_country=COALESCE(excluded.item_country,listings.item_country)''',
        (item_id, title, item.get('itemWebUrl', ''), image_url, seller, price, currency, now, now,
         fingerprint(title, seller), buying_options, shipping_cost, shipping_currency, current_bid, bid_count, delivery,
         country))
    if not listing_photos(conn, item_id):
        # The full photo list replaces these when the listing is analysed, so photo numbers stay stable.
        store_photos(conn, item_id, measure.photos_from_item(item))
    if wardrobe_id:
        conn.execute('INSERT OR IGNORE INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, wardrobe_id))
    if old is None:
        conn.execute('INSERT OR IGNORE INTO price_history VALUES(?,?,?,?)', (item_id, now, price, currency))
        return 'new'
    if tuple(old) == (price, currency):
        return 'seen'
    if is_auction_only(buying_options):
        return 'bid_changed'  # a rising bid is not a price change, so it stays out of the price history
    conn.execute('INSERT OR IGNORE INTO price_history VALUES(?,?,?,?)', (item_id, now, price, currency))
    return 'price_changed'


def catalog():
    return json.loads(CATALOG.read_text(encoding='utf-8'))['items']


def _reroute_coats(conn, items=None):
    """Once: coats and outer jackets that blazer searches stored under a jacket target.

    A coat with a target of its own (duffle, trench, overcoat, waxed jacket) is moved there. The rest
    leave the jacket target and are marked rejected, unless you have already reviewed them. New search
    results are sorted the same way before they are stored (see garment_route).
    """
    if has_flag(conn, 'rerouted_coats_v1'):
        return
    kinds_by_id = garment_route.kinds(items if items is not None else catalog())
    rows = conn.execute("""SELECT m.item_id, m.wardrobe_id, l.title FROM matches m
        JOIN listings l ON l.item_id=m.item_id""").fetchall()
    for item_id, wardrobe_id, title in rows:
        target = garment_route.route(title, wardrobe_id, kinds_by_id)
        if target == wardrobe_id:
            continue
        conn.execute('DELETE FROM matches WHERE item_id=? AND wardrobe_id=?', (item_id, wardrobe_id))
        if target:
            conn.execute('INSERT OR IGNORE INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, target))
        elif not conn.execute('SELECT 1 FROM matches WHERE item_id=?', (item_id,)).fetchone():
            conn.execute("""INSERT INTO listing_reviews(item_id,status,notes) VALUES(?, 'rejected', ?)
                ON CONFLICT(item_id) DO NOTHING""", (item_id, garment_route.REJECT_NOTE))
    set_flag(conn, 'rerouted_coats_v1')


def _reject_for_brand(conn, item_id, brand):
    """Mark a listing rejected because of its brand. A review of your own (saved, purchased) is kept."""
    conn.execute("""INSERT INTO listing_reviews(item_id,status,notes) VALUES(?, 'rejected', ?)
        ON CONFLICT(item_id) DO UPDATE SET status='rejected',
            notes=CASE WHEN COALESCE(listing_reviews.notes,'')='' THEN excluded.notes ELSE listing_reviews.notes END
        WHERE listing_reviews.status='unreviewed'""", (item_id, brands.REJECT_NOTE.format(brand)))


def reject_blacklisted(conn):
    """Stored listings whose title names a brand on the blacklist in brands.json are marked rejected,
    unless you have reviewed them. Runs every time, so a brand added to the list also clears old listings.
    Returns how many were rejected."""
    rows = conn.execute("""SELECT l.item_id, l.title FROM listings l
        LEFT JOIN listing_reviews r ON r.item_id=l.item_id
        WHERE COALESCE(r.status,'unreviewed')='unreviewed'""").fetchall()
    blacklist = brands.blacklist()
    rejected = 0
    for item_id, title in rows:
        brand = blacklist.match(title)
        if brand:
            _reject_for_brand(conn, item_id, brand)
            rejected += 1
    conn.commit()
    return rejected


# --- Reading measurements from photos -------------------------------------------------

def garment_types(conn, items=None):
    """item_id -> garment type ('jacket', 'trousers', ...), from the wardrobe target each listing matched."""
    kind_of = {x['id']: measure.garment_type_for(x) for x in (items if items is not None else catalog())}
    types = {}
    for item_id, wid in conn.execute('SELECT item_id,wardrobe_id FROM matches ORDER BY rowid'):
        kind = kind_of.get(wid)
        if kind and item_id not in types:
            types[item_id] = kind
    return types


def pending_analysis(conn, limit, wardrobe_ids=None):
    """Listings still to analyse, newest first: never analysed, failed fewer than MAX_ATTEMPTS times,
    or analysed before the fabric composition was read (analysed once more for that).

    Rejected/purchased listings and garments sold by size are left out. When wardrobe_ids is supplied,
    only matching targets are analysed; heritage hints break discovery priority for knitwear.
    """
    if limit <= 0:
        return []
    if wardrobe_ids is None:
        types = garment_types(conn)  # unscoped runs: unchanged from before --only scoped the analysis
    else:
        wanted = set(wardrobe_ids)
        types = garment_types(conn, [item for item in catalog() if item['id'] in wanted])
    rows = conn.execute("""SELECT l.item_id, l.title, l.image_url FROM listings l
        LEFT JOIN listing_analysis a ON a.item_id=l.item_id
        LEFT JOIN listing_reviews r ON r.item_id=l.item_id
        WHERE (a.item_id IS NULL OR (a.status='error' AND a.attempts < ?)
               OR (a.status='ok' AND a.materials_read=0))
          AND COALESCE(r.status,'unreviewed') NOT IN ('rejected','purchased')
        ORDER BY l.first_seen DESC, l.item_id""", (MAX_ATTEMPTS,)).fetchall()
    # Only rank targeted knitwear runs by brand/fibre hints. Global runs retain chronological order.
    if wardrobe_ids is not None and types and set(types.values()) == {'knitwear'}:
        hint = shortlist.heritage_hinter()
        rows.sort(key=lambda row: -hint(row[1]) if row[0] in types else 0)
    # The title rules under Søkefiltre (excluded / required words) also keep listings stored before a rule
    # was added out of the analysis budget. They are only skipped, not rejected; price rules are left to the search.
    filters = search_prefilter.load_config()
    options = {}
    jobs = []
    for item_id, title, image_url in rows:
        if item_id in types:
            kind = types[item_id]
            if kind not in options:
                options[kind] = {key: value for key, value in search_prefilter.options_for(filters, kind).items()
                                 if key in ('exclude_title_terms', 'require_any_title_terms')}
            if not search_prefilter.accept_item({'title': title}, options[kind])[0]:
                continue
            photos = listing_photos(conn, item_id) or ([measure.full_size_photo(image_url)] if image_url else [])
            if not photos and not can_fetch_full_listing(item_id):
                continue  # added by hand from another site without a photo: nothing to read
            jobs.append((item_id, title, types[item_id], photos))
            if len(jobs) >= limit:
                break
    return jobs


def _analyze_one(job, access_token, key, model, check_brand=True):
    """Runs in a worker thread: fetch the full listing, then read it. Returns (photos, readings, raw, text).

    Raises brands.Excluded, before anything is sent to DeepSeek, when the full listing's Brand field
    names a brand on the blacklist (check_brand=False for listings you have reviewed yourself).
    """
    item_id, title, garment_type, photos = job
    text = ''
    if access_token and item_id.startswith('v1|'):
        try:
            full = get_item(item_id, access_token)
        except requests.RequestException:
            pass  # ended or unreachable listing: fall back to the photos stored from the search
        else:
            brand = brands.excluded_brand(title, brands.brand_field(full)) if check_brand else None
            if brand:
                raise brands.Excluded(brand)
            photos = measure.photos_from_item(full) or photos
            text = measure.listing_text(full)
    elif item_id.startswith(tradera.KEY_PREFIX) and tradera.credentials():
        try:
            full = tradera.get_item(item_id)
            photos = tradera.photos(full) or photos
            text = tradera.listing_text(full)
        except (requests.RequestException, tradera.TraderaError):
            pass  # ended or unreachable listing: fall back to the photos stored from the search
    if not photos and not text:
        raise measure.AnalysisError('no photos available (the listing may have ended)')
    readings, raw = measure.read_measurements(photos, garment_type, title, text, key, model)
    return photos, readings, raw, text


def save_analysis(conn, item_id, photos, readings=None, raw='', error=None, model='', text=''):
    """Store one result: measurements, fabric composition (read from raw) and the listing text.

    A failure never removes readings or materials from an earlier successful analysis.
    """
    store_photos(conn, item_id, photos)
    now = utc_now()
    if error:
        conn.execute("""INSERT INTO listing_analysis(item_id,status,analyzed_at,attempts,photo_count,model,error)
            VALUES(?,'error',?,1,?,?,?) ON CONFLICT(item_id) DO UPDATE SET status='error',
            analyzed_at=excluded.analyzed_at, attempts=listing_analysis.attempts+1, error=excluded.error""",
                     (item_id, now, len(photos), model, error))
        return
    # Measurements you have checked yourself are kept; a new analysis only replaces the others.
    conn.execute("DELETE FROM listing_measurements WHERE item_id=? AND verification_status != 'human_verified'", (item_id,))
    conn.executemany("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,note,verification_status)
        VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_id,name) DO NOTHING""", [(item_id, r['name'], r['value_cm'], r['raw_value'], r['raw_unit'], int(r['flat']),
                                        r['source'], r['confidence'], r['note'], _unverified_status(r.get('source', ''))) for r in readings or []])
    conn.execute('DELETE FROM listing_materials WHERE item_id=?', (item_id,))
    conn.executemany("""INSERT INTO listing_materials(item_id,part,fibre,percent,source,confidence,raw)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(item_id,part,fibre) DO NOTHING""",
                     [(item_id, m['part'], m['fibre'], m['percent'], m['source'], m['confidence'], m['raw'])
                      for m in measure.parse_materials(raw)])
    conn.execute("""INSERT INTO listing_analysis(item_id,status,analyzed_at,attempts,photo_count,model,error,raw,materials_read,listing_text)
        VALUES(?,'ok',?,1,?,?,'',?,1,?) ON CONFLICT(item_id) DO UPDATE SET status='ok', analyzed_at=excluded.analyzed_at,
        attempts=listing_analysis.attempts+1, photo_count=excluded.photo_count, model=excluded.model, error='', raw=excluded.raw,
        materials_read=1, listing_text=excluded.listing_text""",
                 (item_id, now, len(photos), model, (raw or '')[:20000], (text or '')[:8000]))


def _unverified_status(source):
    """Status of a reading nobody has checked: an AI estimate from a photo, or the seller's own number."""
    return 'provisional' if source.startswith('photo') or source == 'manual' else 'seller_unverified'


def save_checked_measurements(conn, item_id, garment_type, entries):
    """Store the measurements you have checked yourself for one listing, in cm with widths flat.

    entries: {name: (value_cm or None, checked)}. Checked readings count for the traffic light.
    A changed value is stored as checked, an empty value removes the reading, a value for a
    measurement the analysis missed is added as checked, and unchecking a reading makes it
    unverified again. Returns how many measurements changed.
    """
    wanted = measure.MEASUREMENTS.get(garment_type, {})
    current = {row[0]: row[1:] for row in conn.execute(
        'SELECT name,value_cm,source,verification_status,note FROM listing_measurements WHERE item_id=?', (item_id,))}
    changed = 0
    for name, (value, checked) in entries.items():
        if name not in wanted:
            continue
        old = current.get(name)
        if value is None:
            if old:
                conn.execute('DELETE FROM listing_measurements WHERE item_id=? AND name=?', (item_id, name))
                changed += 1
            continue
        value = round(float(value), 1)
        if old is None:
            conn.execute("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,note,verification_status)
                VALUES(?,?,?,?,'cm',1,'manual','high','Lagt inn manuelt','human_verified')""", (item_id, name, value, value))
            changed += 1
            continue
        old_value, source, status, note = old
        if abs(old_value - value) >= 0.05:
            note = '; '.join(filter(None, [note, f'rettet manuelt fra {old_value:g} cm']))
            conn.execute("""UPDATE listing_measurements SET value_cm=?, raw_value=?, raw_unit='cm', flat=1, confidence='high',
                note=?, verification_status='human_verified' WHERE item_id=? AND name=?""", (value, value, note[:300], item_id, name))
        elif checked and status != 'human_verified':
            conn.execute("""UPDATE listing_measurements SET confidence='high', verification_status='human_verified'
                WHERE item_id=? AND name=?""", (item_id, name))
        elif not checked and status == 'human_verified':
            conn.execute('UPDATE listing_measurements SET verification_status=? WHERE item_id=? AND name=?',
                         (_unverified_status(source), item_id, name))
        else:
            continue
        changed += 1
    conn.commit()
    return changed


def analyze_pending(conn, access_token, limit=100, workers=4, wardrobe_ids=None):
    """Read measurements for up to `limit` listings that have not been analysed yet. Prints progress."""
    started = time.perf_counter()
    key, model = measure.api_key(), measure.model_name()
    stats = {'analyzed': 0, 'with_measurements': 0, 'failed': 0, 'excluded_brand': 0, 'queued': 0, 'elapsed_seconds': 0.0}
    if not key:
        print('Photo analysis skipped: add DEEPSEEK_API_KEY to .env')
        return stats
    stats['excluded_brand'] += reject_blacklisted(conn)
    jobs = pending_analysis(conn, limit, wardrobe_ids=wardrobe_ids)
    if not jobs:
        print('Photo analysis: nothing new to analyse')
        return stats
    stats['queued'] = len(jobs)
    print(f'Analysing {len(jobs)} listing(s) with {model}...')
    stopped = None
    reviewed = {row[0] for row in conn.execute("SELECT item_id FROM listing_reviews WHERE status IN ('saved','purchased')")}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_analyze_one, job, access_token, key, model, job[0] not in reviewed): job for job in jobs}
        for done, future in enumerate(as_completed(futures), 1):
            item_id, title, _, photos = futures[future]
            prefix = f'  [{done}/{len(jobs)}] {title[:60]}'
            try:
                used_photos, readings, raw, text = future.result()
            except measure.AuthError as exc:
                stopped = str(exc)
                pool.shutdown(wait=False, cancel_futures=True)
                break
            except brands.Excluded as exc:
                _reject_for_brand(conn, item_id, exc.brand)
                stats['excluded_brand'] += 1
                print(f'{prefix}: skipped - {exc.brand} is on the brand blacklist (brands.json)')
            except Exception as exc:  # one listing failing must not stop the rest
                error = str(exc) if isinstance(exc, measure.AnalysisError) else f'{type(exc).__name__}: {exc}'
                save_analysis(conn, item_id, photos, error=error, model=model)
                stats['failed'] += 1
                print(f'{prefix}: FAILED - {error}')
            else:
                save_analysis(conn, item_id, used_photos, readings, raw, model=model, text=text)
                stats['analyzed'] += 1
                stats['with_measurements'] += bool(readings)
                found = ', '.join(f"{r['name']} {r['value_cm']} cm" for r in readings) or 'no measurements shown'
                fabric = ', '.join(f"{m['percent']:g}% {m['fibre']}" if m['percent'] is not None else m['fibre']
                                   for m in measure.parse_materials(raw) if m['part'] == 'shell') or 'fabric not shown'
                print(f'{prefix}: {found} | {fabric}')
            conn.commit()
    conn.commit()
    if stopped:
        print(f'Photo analysis stopped: {stopped}')
    stats['elapsed_seconds'] = round(time.perf_counter() - started, 2)
    return stats


# --- Report ---------------------------------------------------------------------------

REPORT_STYLE = ('body{font:15px system-ui;background:#f7f5f0;color:#222;max-width:1150px;margin:2rem auto;padding:0 1rem}'
                'article{display:flex;gap:1.2rem;padding:1rem;background:white;border:1px solid #ddd;border-radius:12px;margin:1rem 0}'
                'img{width:130px;height:140px;object-fit:contain}h3{margin:.3rem 0}a{color:#1f4b6e}small{color:#666}.m{color:#2d5a3d}'
                'table{border-collapse:collapse;width:100%;background:white}td,th{padding:.5rem;border-bottom:1px solid #ddd;text-align:left}'
                '@media(max-width:600px){img{width:90px;height:100px}}')


def report(conn):
    items = catalog()
    by_id = {x['id']: x for x in items}
    rows = conn.execute('''SELECT l.item_id,l.title,l.url,l.image_url,l.seller,l.price,l.currency,
        l.shipping_cost,l.shipping_currency,l.buying_options,l.first_seen,l.last_seen,
        COALESCE(r.status,'unreviewed'),COALESCE(r.notes,l.notes,''),
        (SELECT COUNT(*) FROM listings x WHERE x.fingerprint=l.fingerprint) AS similar
        FROM listings l LEFT JOIN listing_reviews r ON l.item_id=r.item_id
        ORDER BY l.first_seen DESC LIMIT 2000''').fetchall()
    matched = {}
    for item_id, wid in conn.execute('SELECT item_id,wardrobe_id FROM matches'):
        matched.setdefault(item_id, []).append(wid)
    readings = {}
    for item_id, name, value_cm, source, confidence in conn.execute(
            'SELECT item_id,name,value_cm,source,confidence FROM listing_measurements'):
        readings.setdefault(item_id, []).append((name, value_cm, source, confidence))
    import material
    fabrics = material.all_statuses(conn)
    esc = lambda v: html.escape(str(v if v is not None else ''), quote=True)
    cards = []
    for (item_id, title, url, img, seller, price, currency, ship, ship_currency, options,
         first, last, status, notes, similar) in rows:
        labels = ', '.join(by_id[x]['name'] for x in matched.get(item_id, []) if x in by_id)
        safe_url = url if (url or '').startswith('https://') else '#'
        safe_img = img if (img or '').startswith('https://') else ''
        price_text = f'{price:.2f} {currency}' if price is not None else 'Price unknown'
        if is_auction_only(options):
            price_text += ' (current bid)'
        shipping_text = f' + {ship:.2f} {ship_currency} shipping' if ship is not None else ''
        relist = f' · Possible relisting ({similar} with same seller and title)' if similar > 1 else ''
        found = sorted(readings.get(item_id, []), key=lambda r: measure.ORDER.index(r[0]))
        measured = ''
        if found:
            parts = [f"{name.replace('_', ' ')}{' (flat)' if name in measure.WIDTHS else ''} {value:.1f} cm"
                     f"{' ?' if confidence == 'low' else ''} [{source}]" for name, value, source, confidence in found]
            measured = f'<p class="m">Measured: {esc(" · ".join(parts))}</p>'
        fabric_status, fabric_text, _ = fabrics.get(item_id, (material.UNKNOWN, '', []))
        fabric = f'<p>Stoff: {esc(material.LABELS[fabric_status])}{esc(" – " + fabric_text if fabric_text else "")}</p>'
        cards.append(f'<article><img loading="lazy" src="{esc(safe_img)}" alt=""><div><h3><a href="{esc(safe_url)}" target="_blank" rel="noopener noreferrer">{esc(title)}</a></h3><p><strong>{esc(price_text)}</strong>{esc(shipping_text)} · {esc(seller)} · {esc(status)}</p>{measured}{fabric}<p>{esc(labels)}</p><small>First: {esc(first)} · Last: {esc(last)}{esc(relist)} · {esc(notes)}</small></div></article>')
    inventory = ''.join(f'<tr><td>{esc(x["category"])}</td><td>{esc(x["name"])}</td><td>{esc(x["owned_quantity"])}/{esc(x["target_quantity"])}</td><td>{esc(x["priority"])}</td></tr>' for x in items)
    page = ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Vintage Wardrobe Watcher</title><style>{REPORT_STYLE}</style><h1>Vintage Wardrobe Watcher</h1>'
            '<p>Local archive. Similarity flags are possible relistings, not proof. Measurements are read from each listing by DeepSeek; '
            '"?" marks an uncertain reading and [photo N] says which photo to check.</p>'
            '<h2>Wardrobe plan</h2><table><tr><th>Category</th><th>Garment</th><th>Owned / target</th><th>Priority (1 highest)</th></tr>'
            + inventory + '</table><h2>Archived listings</h2>' + '\n'.join(cards) + '</html>')
    path = ROOT / 'report.html'
    path.write_text(page, encoding='utf-8')
    return path


def ebay_configured():
    return bool(os.environ.get('EBAY_CLIENT_ID') and os.environ.get('EBAY_CLIENT_SECRET'))


def search_ebay(conn, access_token, wardrobe_items, limit_per_query=40, filter_config=None, max_queries=0,
                country=None, marketplace=None, sort=None):
    """Search eBay for every wardrobe target still wanted, for sellers who ship to `country`.

    Without a country this is the normal search (EBAY_SHIP_TO_COUNTRY, usually Norway). With 'SE' it
    finds sellers who ship to your Swedish address; listings that also ship to Norway stay marked
    for Norway. Returns (counts, prefilter counts).
    """
    country = country or _ship_to_country()
    delivery = country if country in ('NO', 'SE') else None
    searches = [(x, q) for x in wardrobe_items for q in x['search_terms']]
    if max_queries:
        searches = searches[:max_queries]
    stats = {'new': 0, 'seen': 0, 'price_changed': 0, 'bid_changed': 0, 'skipped': 0, 'moved': 0}
    prefilter_stats = {'returned': 0, 'accepted': 0, 'rejected': 0, 'excluded_brand': 0, 'not_a_jacket': 0,
                       'already_analyzed': 0}
    kinds_by_id = garment_route.kinds(catalog())
    for wardrobe_item, query in searches:
        options = search_prefilter.options_for(filter_config or {}, measure.garment_type_for(wardrobe_item))
        server_options = options if marketplace is None else {**options, 'max_item_price': None}
        filters = search_prefilter.ebay_filters(server_options, country)  # a GBP price limit can't go to another eBay site
        try:
            search_options = {'filters': filters, 'country': country, 'marketplace': marketplace}
            if sort:
                search_options['sort'] = sort
            for item in fetch(query, access_token, limit_per_query, **search_options):
                prefilter_stats['returned'] += 1
                if not search_prefilter.accept_item(item, options)[0]:
                    prefilter_stats['rejected'] += 1
                    continue
                if brands.excluded_brand(item.get('title'), item.get('brand')):
                    prefilter_stats['excluded_brand'] += 1
                    continue
                target = garment_route.route(item.get('title'), wardrobe_item['id'], kinds_by_id)
                if target is None:
                    prefilter_stats['not_a_jacket'] += 1
                    continue
                prefilter_stats['accepted'] += 1
                existing_id = item.get('itemId')
                if existing_id and conn.execute(
                        "SELECT 1 FROM listing_analysis WHERE item_id=? AND status='ok'", (existing_id,)).fetchone():
                    prefilter_stats['already_analyzed'] += 1
                stats['moved'] += target != wardrobe_item['id']
                stats[ingest(conn, item, target, delivery)] += 1
            conn.commit()
        except requests.RequestException as exc:
            print(f'API error for {query!r}: {exc}')
    return stats, prefilter_stats


def tradera_shipping(conn, limit=200):
    """Look up the Swedish shipping price of Tradera listings bound for your Swedish address.

    Tradera's search gives no shipping, so each new listing's full page is fetched once (at most
    `limit` per run; the rest follow on later runs). Returns how many were looked up.
    """
    rows = conn.execute("""SELECT item_id FROM listings WHERE item_id LIKE 'tradera:%' AND delivery_country='SE'
        AND shipping_checked_at IS NULL ORDER BY first_seen DESC LIMIT ?""", (limit,)).fetchall()
    done = 0
    for (item_id,) in rows:
        try:
            cost = tradera.cheapest_shipping(tradera.get_item(item_id))
        except tradera.RateLimited as exc:
            print(f'Tradera shipping stopped: {exc}')
            break
        except tradera.TraderaError:
            cost = None  # ended or removed: nothing to look up again
        except requests.RequestException:
            continue  # network trouble: try again next run
        conn.execute("UPDATE listings SET shipping_cost=?, shipping_currency=?, shipping_checked_at=? WHERE item_id=?",
                     (cost, tradera.CURRENCY if cost is not None else '', utc_now(), item_id))
        done += 1
        if done % 25 == 0:
            conn.commit()
    conn.commit()
    return done


def search_tradera(conn, wardrobe_items, limit_per_query=40, filter_config=None, max_queries=0):
    """Search Tradera for every wardrobe target still wanted, with the Swedish terms in tradera.json.

    The same title and price filters as for eBay apply (prices compare only in the filter's
    currency, so a GBP limit does not stop SEK listings). Returns counts like the eBay search.
    """
    searches = tradera.searches(wardrobe_items)
    if max_queries:
        searches = searches[:max_queries]
    stats = {'returned': 0, 'rejected': 0, 'excluded_brand': 0, 'not_a_jacket': 0, 'moved': 0,
             'new': 0, 'seen': 0, 'price_changed': 0, 'bid_changed': 0, 'skipped': 0}
    kinds_by_id = garment_route.kinds(catalog())
    for wardrobe_item, query, category in searches:
        options = search_prefilter.options_for(filter_config or {}, measure.garment_type_for(wardrobe_item))
        try:
            for raw in tradera.search(query, category, limit_per_query):
                stats['returned'] += 1
                item = tradera.to_listing(raw)
                if not search_prefilter.accept_item(item, options)[0]:
                    stats['rejected'] += 1
                    continue
                if brands.excluded_brand(item.get('title')):
                    stats['excluded_brand'] += 1
                    continue
                target = garment_route.route(item.get('title'), wardrobe_item['id'], kinds_by_id)
                if target is None:
                    stats['not_a_jacket'] += 1
                    continue
                stats['moved'] += target != wardrobe_item['id']
                stats[ingest(conn, item, target, 'SE' if swedish_pickup() else None)] += 1
            conn.commit()
        except tradera.RateLimited as exc:
            print(f'Tradera search stopped: {exc}')
            break
        except (tradera.TraderaError, requests.RequestException) as exc:
            print(f'Tradera error for {query!r}: {exc}')
    if searches and not stats['returned']:
        print('Tradera returned nothing. Try one term with: python tradera.py "harris tweed kavaj"')
    return stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--report-only', action='store_true', help='No search; with --analyze-images, only analyse')
    parser.add_argument('--source', choices=('all', 'ebay', 'tradera'), default='all',
                        help='Where to search (default: every source with keys in .env)')
    parser.add_argument('--limit-per-query', type=int, default=40)
    parser.add_argument('--max-queries', type=int, default=0, help='0 means all enabled queries')
    parser.add_argument('--newly-listed', action='store_true', help='eBay: search newest listings first instead of Best Match')
    parser.add_argument('--only', metavar='IDS_OR_CATEGORIES',
                        help='Search only these wardrobe targets or categories, comma-separated (for example W044 '
                             'or Knitwear). A target named by ID is searched even if you already own enough of it.')
    parser.add_argument('--review', nargs=3, metavar=('ITEM_ID', 'STATUS', 'NOTES'), help='Set status: ' + '/'.join(REVIEW_STATUSES))
    parser.add_argument('--analyze-images', action='store_true',
                        help='Read measurements from listing photos with DeepSeek (each listing is analysed once)')
    parser.add_argument('--analyze-limit', type=int, default=100, help='Most listings to analyse in one run (default 100)')
    parser.add_argument('--tradera-shipping-limit', type=int, default=200,
                        help='With SWEDISH_PICKUP: most Tradera listings to look up shipping for in one run (default 200)')
    args = parser.parse_args()
    load_dotenv(ROOT / '.env')
    with connect() as conn:
        if args.review:
            item_id, status, notes = args.review
            if status not in REVIEW_STATUSES:
                parser.error('Invalid review status')
            if not conn.execute('SELECT 1 FROM listings WHERE item_id=?', (item_id,)).fetchone():
                parser.error('Unknown item ID')
            conn.execute('INSERT INTO listing_reviews VALUES(?,?,?) ON CONFLICT(item_id) DO UPDATE SET status=excluded.status,notes=excluded.notes', (item_id, status, notes))
            conn.commit()
            print('Report:', report(conn))
            return
        access_token = None
        filter_config = search_prefilter.load_config()
        cleared = reject_blacklisted(conn)
        if cleared:
            print(f'Brand blacklist (brands.json): {cleared} stored listing(s) marked rejected')
        if args.only:
            try:
                wardrobe = group_priority.only(catalog(), group_priority.load(), args.only)
            except ValueError as exc:
                parser.error(str(exc))
            print('Searching only:', ', '.join(f"{x['id']} {x['name']}" for x in wardrobe) or 'nothing still wanted')
        else:
            wardrobe = group_priority.search_order(catalog(), group_priority.load())
        use_ebay = args.source == 'ebay' or (args.source == 'all' and ebay_configured())
        if not args.report_only and use_ebay:
            access_token = token()
            sort = 'newlyListed' if args.newly_listed else None
            stats, prefilter_stats = search_ebay(conn, access_token, wardrobe, args.limit_per_query, filter_config,
                                                 args.max_queries, sort=sort)
            print('Search prefilter:', prefilter_stats)
            print(stats)
            if swedish_pickup() and _ship_to_country() != 'SE':
                stats, prefilter_stats = search_ebay(conn, access_token, wardrobe, args.limit_per_query, filter_config,
                                                     args.max_queries, country='SE', marketplace=_sweden_marketplace(), sort=sort)
                print(f'eBay for your Swedish address ({_sweden_marketplace()}):', prefilter_stats, stats)
        elif not args.report_only and args.source == 'all':
            print('eBay skipped: add EBAY_CLIENT_ID and EBAY_CLIENT_SECRET to .env')
        if not args.report_only and args.source in ('all', 'tradera'):
            if tradera.credentials():
                print('Tradera:', search_tradera(conn, wardrobe, args.limit_per_query, filter_config, args.max_queries))
                if swedish_pickup():
                    print('Tradera shipping looked up:', tradera_shipping(conn, args.tradera_shipping_limit))
            elif args.source == 'tradera':
                parser.error('add TRADERA_APP_ID and TRADERA_APP_KEY to .env (free at api.tradera.com/register)')
            else:
                print('Tradera skipped: add TRADERA_APP_ID and TRADERA_APP_KEY to .env')
        if args.analyze_images:
            if access_token is None and ebay_configured():
                try:
                    access_token = token()
                except (RuntimeError, requests.RequestException) as exc:
                    print(f'No eBay access ({exc}); eBay listings are analysed from stored photos only, without descriptions')
            scope = {item['id'] for item in wardrobe} if args.only else None
            print(analyze_pending(conn, access_token, args.analyze_limit, wardrobe_ids=scope))
        print('Report:', report(conn))


if __name__ == '__main__':
    main()
