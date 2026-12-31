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
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

import requests
from dotenv import load_dotenv

import body
import brands
import measure
import search_prefilter
import size_search
import title_size
import shortlist
import ship_from
import garment_route
import group_priority
import tradera
import fit
import style
import triage
import fill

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
                  'listing_analysis', 'listing_measurements', 'listing_materials', 'listing_source_snapshots',
                  'listing_condition')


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
    # Text-first sieve (triage.py): when a listing's full text was fetched before analysis, and whether eBay
    # still returned it ('ok') or not ('gone': sold or ended). The seller's numbers go to listing_measurements.
    conn.execute('''CREATE TABLE IF NOT EXISTS listing_triage (
        item_id TEXT PRIMARY KEY, status TEXT NOT NULL, checked_at TEXT NOT NULL, readings INTEGER DEFAULT 0,
        listing_text TEXT DEFAULT '')''')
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
    # Body measurements from a tailor (body.py): kept apart from the garment ranges above and only in
    # this local database, never in the repository.
    body.ensure_table(conn)
    # Fabric composition read from labels and text, one row per part (shell, lining, other) and fibre.
    conn.execute('''CREATE TABLE IF NOT EXISTS listing_materials (
        item_id TEXT NOT NULL, part TEXT NOT NULL, fibre TEXT NOT NULL, percent REAL, source TEXT,
        confidence TEXT, raw TEXT DEFAULT '', PRIMARY KEY(item_id, part, fibre))''')
    _add_column(conn, 'listing_measurements', 'verification_status', "TEXT NOT NULL DEFAULT 'legacy_unverified'")
    # Listings analysed before fabric reading existed have materials_read 0 and are analysed once more.
    _add_column(conn, 'listing_analysis', 'materials_read', 'INTEGER NOT NULL DEFAULT 0')
    # The seller's item specifics and description as sent to DeepSeek, shown in the app.
    _add_column(conn, 'listing_analysis', 'listing_text', "TEXT DEFAULT ''")
    # Condition (holes, stains, wear) read from the photos and text in the same DeepSeek request.
    # Additive: listings analysed before this have condition_read 0 and are not analysed again for it.
    conn.execute('''CREATE TABLE IF NOT EXISTS listing_condition (
        item_id TEXT NOT NULL, issue TEXT NOT NULL, severity TEXT NOT NULL, location TEXT DEFAULT '',
        source TEXT DEFAULT '', confidence TEXT, note TEXT DEFAULT '')''')
    conn.execute('CREATE INDEX IF NOT EXISTS listing_condition_item ON listing_condition(item_id)')
    _add_column(conn, 'listing_analysis', 'condition_read', 'INTEGER NOT NULL DEFAULT 0')
    _add_column(conn, 'listing_analysis', 'condition_overall', "TEXT DEFAULT ''")
    _add_column(conn, 'listing_analysis', 'condition_reviewed', "TEXT DEFAULT ''")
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


# eBay item-location passes, searched in this order (--regions), each with its own --limit-per-query:
#   gb     the main site's terms, UK sellers only
#   eu     the main site's terms, one pass per country in --eu-countries (eBay translates foreign titles,
#          so English terms find German or Italian sellers too)
#   sites  the other European eBay sites in ebay_sites.json, local terms, each site's own country only
#   world  the plain search with no location filter
# Only eBay's single-country filter (itemLocationCountry) is used. Its region filter (itemLocationRegion) is
# documented for EUROPEAN_UNION on the European sites, but a live check in December 2026 showed it ignored:
# EUROPEAN_UNION returned only US sellers and CONTINENTAL_EUROPE mostly Asian ones, on eBay UK and eBay DE alike.
REGIONS = ('gb', 'eu', 'sites', 'world')
REGION_NAMES = {'gb': 'UK', 'eu': 'EU countries', 'sites': 'other European eBay sites', 'world': 'worldwide'}
EU_COUNTRIES = ('DE', 'FR', 'IT', 'NL', 'ES', 'IE')  # default --eu-countries: large eBay countries, by size
SITES = ROOT / 'ebay_sites.json'


def load_sites(path=None):
    """The other European eBay sites (ebay_sites.json), or [] when the file is missing."""
    path = Path(path or SITES)
    if not path.exists():
        return []
    sites = json.loads(path.read_text(encoding='utf-8')).get('sites', [])
    for site in sites:
        if not re.fullmatch(r'EBAY_[A-Z]{2}', str(site.get('marketplace', ''))):
            raise ValueError(f"ebay_sites.json: invalid marketplace {site.get('marketplace')!r}")
        if not re.fullmatch(r'[A-Z]{2}', site_country(site)):
            raise ValueError(f"ebay_sites.json: invalid country {site.get('country')!r}")
    return sites


def site_country(site):
    """The country whose sellers a site is searched for: 'country' in ebay_sites.json, else EBAY_DE -> DE."""
    return str(site.get('country') or site['marketplace'][-2:])


def _ebay_passes(wardrobe_items, regions, sizes_for=None, sites=(), marketplace=None, max_queries=0,
                 eu_countries=EU_COUNTRIES):
    """Every (label, location filter, marketplace, wardrobe item, term, extra exclude words) of an eBay search,
    in the order they run: the gb pass, an eu pass per country, the sites pass site by site, the world pass."""
    searches = [(x, q) for x in wardrobe_items for q in x['search_terms']]
    if sizes_for:  # size words from your body measurements (size_search.py): sized searches first
        searches = size_search.expand(searches, sizes_for, 'inch')
    if max_queries:
        searches = searches[:max_queries]
    passes = []
    for region in regions:
        if region == 'gb':
            passes += [('UK', 'itemLocationCountry:GB', marketplace, item, term, ()) for item, term in searches]
        elif region == 'eu':
            for code in eu_countries:
                passes += [(f'EU {code}', f'itemLocationCountry:{code}', marketplace, item, term, ())
                           for item, term in searches]
        elif region == 'world':
            passes += [('worldwide', None, marketplace, item, term, ()) for item, term in searches]
        if region != 'sites':
            continue
        for site in sites:
            extra_words = site.get('require_title_words', {})
            site_searches = []
            for item in wardrobe_items:
                if item.get('require_title_words') and extra_words.get(item['id']):
                    item = {**item, 'require_title_words': [*item['require_title_words'], *extra_words[item['id']]]}
                site_searches += [(item, term) for term in site.get('terms', {}).get(item['id'], [])]
            if sizes_for:  # untersetzt sizes too where the site says "short_sizes": true (eBay DE)
                site_searches = size_search.expand(site_searches, sizes_for,
                                                   ('eu', 'untersetzt') if site.get('short_sizes') else 'eu')
            if max_queries:
                site_searches = site_searches[:max_queries]
            exclude = tuple(site.get('exclude_title_terms', []))
            passes += [(site.get('name') or site['marketplace'], f'itemLocationCountry:{site_country(site)}',
                        site['marketplace'], item, term, exclude) for item, term in site_searches]
    return passes


class EbayQuotaSpent(Exception):
    """This run's eBay call budget (--max-ebay-calls) is used up, or eBay answered 429."""


# Browse API calls this run; eBay allows 5,000 a day by default. search_max: the share of the run's budget the
# searches may use (--search-share), so the rest is left for reading listings (text check, analysis).
EBAY_CALLS = {'used': 0, 'max': 0, 'search_used': 0, 'search_max': 0}
_ebay_calls_lock = threading.Lock()


def _count_ebay_call(enforce=True, search=False):
    """Count one Browse API call. With enforce, refuse it once the run's budget is used; a search call is also
    refused once the searches have used their share (--search-share)."""
    with _ebay_calls_lock:
        if enforce and EBAY_CALLS['max'] and EBAY_CALLS['used'] >= EBAY_CALLS['max']:
            raise EbayQuotaSpent(f"this run's budget of {EBAY_CALLS['max']} eBay calls is used (--max-ebay-calls)")
        if search and EBAY_CALLS['search_max'] and EBAY_CALLS['search_used'] >= EBAY_CALLS['search_max']:
            raise EbayQuotaSpent(f"the searches' share of {EBAY_CALLS['search_max']} eBay calls is used "
                                 f"(--search-share); the rest is left for reading listings")
        EBAY_CALLS['used'] += 1
        EBAY_CALLS['search_used'] += search


def set_search_share(share):
    """Give the searches at most `share` (0 to 1) of the run's eBay budget; 1 or no budget means no cap."""
    budget = EBAY_CALLS['max']
    EBAY_CALLS['search_max'] = int(budget * share) if budget and 0 <= share < 1 else 0
    return EBAY_CALLS['search_max']


def ebay_calls_left():
    """Calls left in this run's budget, or None when there is no budget."""
    return max(0, EBAY_CALLS['max'] - EBAY_CALLS['used']) if EBAY_CALLS['max'] else None


def get_item(item_id, access_token):
    """The full listing: every photo, the description and the item specifics."""
    _count_ebay_call(enforce=False)  # the text check caps itself by ebay_calls_left() and stops on 429
    r = requests.get(f'https://api.ebay.com/buy/browse/v1/item/{quote(item_id, safe="")}',
                     headers=_ebay_headers(access_token), timeout=45)
    r.raise_for_status()
    return r.json()


def fetch(query, access_token, limit=100, filters=None, country=None, marketplace=None, sort=None, category=None):
    """Search results for sellers who ship to `country` (default EBAY_SHIP_TO_COUNTRY), with shipping quoted there.
    category: an eBay category ID to search in, or None for all of them."""
    country = country or _ship_to_country()
    headers = _ebay_headers(access_token, country, marketplace)
    for offset in range(0, limit, 200):
        # deliveryCountry limits results to sellers who will ship to that country.
        params = {'q': query, 'limit': min(200, limit - offset), 'offset': offset,
                  'filter': filters or f'deliveryCountry:{country}'}
        if sort:
            params['sort'] = sort
        if category:
            params['category_ids'] = category
        _count_ebay_call(search=True)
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


def ingest(conn, item, wardrobe_id=None, delivery=None, skip_rejected=False):
    """Store one listing. delivery: 'NO' or 'SE' when the search says where it can be sent, None otherwise.

    skip_rejected (searches): a listing marked rejected, by you or automatically, is left exactly as it is and
    'rejected_before' is returned: it is never stored, matched or read again.

    A listing already known to ship to Norway keeps its Norwegian price and shipping when a search for
    Sweden finds it again; only last seen and the wardrobe match are updated.
    """
    item_id = item.get('itemId')
    if not item_id:
        return 'skipped'
    if skip_rejected and conn.execute("SELECT 1 FROM listing_reviews WHERE item_id=? AND status='rejected'",
                                      (item_id,)).fetchone():
        return 'rejected_before'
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


OFF_TARGET_NOTE = 'Tittelen nevner ikke plaggtypen målet krever ({}), sortert ut automatisk'


def reject_off_target(conn, items=None):
    """Stored listings found for a target with required title words (require_title_words in wardrobe.json)
    whose title has none of them. One whose title names another coat target in the plan ("overcoat") is moved
    there; one that also belongs to another target just leaves this one; the rest are marked rejected. Listings
    you have reviewed are left alone. Runs every time, so words added to a target also clear old listings.
    Returns {'moved': n, 'rejected': n}."""
    items = items if items is not None else catalog()
    by_id = {item['id']: item for item in items}
    kinds_by_id = garment_route.kinds(items)
    rows = conn.execute("""SELECT m.item_id, m.wardrobe_id, l.title FROM matches m
        JOIN listings l ON l.item_id=m.item_id LEFT JOIN listing_reviews r ON r.item_id=m.item_id
        WHERE COALESCE(r.status,'unreviewed')='unreviewed' ORDER BY m.rowid""").fetchall()
    counts = {'moved': 0, 'rejected': 0}
    for item_id, wardrobe_id, title in rows:
        item = by_id.get(wardrobe_id)
        if item is None or search_prefilter.target_accepts(title, item):
            continue
        other = garment_route.coat_target(title, kinds_by_id, exclude=wardrobe_id)
        if other or conn.execute('SELECT 1 FROM matches WHERE item_id=? AND wardrobe_id<>?',
                                 (item_id, wardrobe_id)).fetchone():
            conn.execute('DELETE FROM matches WHERE item_id=? AND wardrobe_id=?', (item_id, wardrobe_id))
            if other:
                conn.execute('INSERT OR IGNORE INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, other))
                counts['moved'] += 1
            continue
        words = item.get('require_title_words') or [w for g in item.get('require_title_groups') or [] for w in g]
        note = OFF_TARGET_NOTE.format(', '.join(words[:3]))
        conn.execute("""INSERT INTO listing_reviews(item_id,status,notes) VALUES(?, 'rejected', ?)
            ON CONFLICT(item_id) DO UPDATE SET status='rejected', notes=excluded.notes
            WHERE listing_reviews.status='unreviewed'""", (item_id, note))
        counts['rejected'] += 1
    conn.commit()
    return counts


def collect_stored(conn, items=None):
    """Listings already stored for another target that also belong to a target with "collect_stored": true in
    wardrobe.json (ralph_lauren.py): a Polo corduroy blazer a general corduroy search found. They are added to that
    target and stay in the first one. Only within the same garment type, and not listings marked rejected.
    Such a target must have title words, or it would take everything. Runs every time. Returns {target: added}."""
    items = items if items is not None else catalog()
    kinds_by_id = garment_route.kinds(items)
    added = {}
    for item in items:
        if not (item.get('collect_stored') and item.get('enabled', True) and item.get('require_title_words')):
            continue
        same_type = [wid for wid, kind in kinds_by_id.items() if kind == kinds_by_id[item['id']] and wid != item['id']]
        marks = ','.join('?' * len(same_type))
        rows = conn.execute(f"""SELECT DISTINCT l.item_id, l.title FROM listings l JOIN matches m ON m.item_id=l.item_id
            LEFT JOIN listing_reviews r ON r.item_id=l.item_id
            WHERE m.wardrobe_id IN ({marks}) AND COALESCE(r.status,'unreviewed')<>'rejected'
            AND NOT EXISTS (SELECT 1 FROM matches own WHERE own.item_id=l.item_id AND own.wardrobe_id=?)""",
                            (*same_type, item['id'])).fetchall()
        new = [(item_id, item['id']) for item_id, title in rows if search_prefilter.target_accepts(title, item)]
        conn.executemany('INSERT OR IGNORE INTO matches(item_id,wardrobe_id) VALUES(?,?)', new)
        if new:
            added[item['id']] = len(new)
    conn.commit()
    return added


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


SIZE_NOTE = 'Feil størrelse i tittelen ({}), sortert ut automatisk uten oppslag'
TEXT_SIZE_NOTE = 'Feil størrelse i selgerens størrelsesfelt ({}), sortert ut etter tekstsjekken'
TEXT_MISS_NOTE = 'Selgerens mål bommer mer enn en skredder kan rette ({}), sortert ut etter tekstsjekken'


def _auto_reject(conn, item_id, note):
    """Mark a listing rejected with a note, unless you have reviewed it. A rejected listing is never searched
    in, text-checked or analysed again; you can undo it in the app."""
    conn.execute("""INSERT INTO listing_reviews(item_id,status,notes) VALUES(?, 'rejected', ?)
        ON CONFLICT(item_id) DO UPDATE SET status='rejected', notes=excluded.notes
        WHERE listing_reviews.status='unreviewed'""", (item_id, note))


def reject_wrong_size(conn, size_reject, items=None):
    """Stored listings that nothing has measured yet (no analysis, no stored measurement) whose title shows
    only sizes clearly far from yours (title_size.rejecter) are marked rejected, so the backlog never spends an
    eBay call on them. Listings you have reviewed are left alone. Runs every time, like the brand blacklist.
    Returns how many were rejected."""
    if size_reject is None:
        return 0
    types = garment_types(conn, items)
    rows = conn.execute("""SELECT l.item_id, l.title FROM listings l
        LEFT JOIN listing_reviews r ON r.item_id=l.item_id
        WHERE COALESCE(r.status,'unreviewed')='unreviewed'
          AND NOT EXISTS (SELECT 1 FROM listing_analysis a WHERE a.item_id=l.item_id AND a.status='ok')
          AND NOT EXISTS (SELECT 1 FROM listing_measurements m WHERE m.item_id=l.item_id)""").fetchall()
    rejected = 0
    for item_id, title in rows:
        kind = types.get(item_id)
        reason = size_reject(title, kind) if kind else None
        if reason:
            _auto_reject(conn, item_id, SIZE_NOTE.format(reason))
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


def _scoped_types(conn, wardrobe_ids):
    """item_id -> garment type, for every target or only the targets in wardrobe_ids."""
    if wardrobe_ids is None:
        return garment_types(conn)  # unscoped runs: every target, as before --only scoped the analysis
    wanted = set(wardrobe_ids)
    return garment_types(conn, [item for item in catalog() if item['id'] in wanted])


def _title_rule():
    """The title rules under Søkefiltre (excluded / required words) as a check on stored listings. Listings stored
    before a rule was added are only skipped, not rejected; price rules are left to the search."""
    filters = search_prefilter.load_config()
    options = {}

    def accepted(kind, title):
        if kind not in options:
            options[kind] = {key: value for key, value in search_prefilter.options_for(filters, kind).items()
                             if key in ('exclude_title_terms', 'require_any_title_terms')}
        return search_prefilter.accept_item({'title': title}, options[kind])[0]
    return accepted


def _first_targets(conn):
    """item_id -> the first wardrobe target the listing was found for (groups the queue by target)."""
    first = {}
    for item_id, wid in conn.execute('SELECT item_id, wardrobe_id FROM matches ORDER BY rowid'):
        first.setdefault(item_id, wid)
    return first


def pending_analysis(conn, limit, wardrobe_ids=None, include_text_no=False, skipped=None):
    """Listings to send to DeepSeek, best first: never analysed, failed fewer than MAX_ATTEMPTS times, or
    analysed before the fabric composition was read (analysed once more for that), or an eBay listing analysed
    without its full listing because eBay refused it (analysed once more, unless it has ended since).

    Order (triage.py): listings whose seller-stated key measurements all fit come first, then those without
    clear numbers (partial evidence first, then by how often their size label has fitted you), taking each
    wardrobe target in turn so one big target can't use the whole budget. Listings whose seller-stated
    numbers clearly miss are left out unless include_text_no, and listings eBay no longer returns are left out;
    neither is rejected. Listings whose title names a loud pattern (style.py, your list under Søkefiltre) come
    after every plain one; among equals, listings naming a preferred cloth (melton, kersey ...) come first. Rejected/purchased listings and garments sold by size are left out. When wardrobe_ids
    is supplied, only those targets are analysed; for targeted knitwear runs, heritage hints break ties.
    skipped: an optional dict that receives how many were left out and why.
    """
    if limit <= 0:
        return []
    types = _scoped_types(conn, wardrobe_ids)
    rows = conn.execute("""SELECT l.item_id, l.title, l.image_url FROM listings l
        LEFT JOIN listing_analysis a ON a.item_id=l.item_id
        LEFT JOIN listing_reviews r ON r.item_id=l.item_id
        WHERE (a.item_id IS NULL OR (a.status='error' AND a.attempts < ?)
               OR (a.status='ok' AND a.materials_read=0)
               -- analysed without the full eBay listing (eBay refused it): once more, unless it has ended
               OR (a.status='ok' AND l.item_id LIKE 'v1|%' AND COALESCE(a.listing_text,'')=''))
          AND COALESCE(r.status,'unreviewed') NOT IN ('rejected','purchased')
        ORDER BY l.first_seen DESC, l.item_id""", (MAX_ATTEMPTS,)).fetchall()
    # Targeted knitwear runs: brand/fibre hints break ties (the sorts below are stable, so this order is kept
    # among equals). Other runs stay newest first among equals.
    if wardrobe_ids is not None and types and set(types.values()) == {'knitwear'}:
        hint = shortlist.heritage_hinter()
        rows.sort(key=lambda row: -hint(row[1]) if row[0] in types else 0)
    accepted = _title_rule()
    targets = fit.load_targets(conn)
    readings = {}
    for item_id, name, value, confidence, status in conn.execute(
            'SELECT item_id, name, value_cm, confidence, verification_status FROM listing_measurements'):
        readings.setdefault(item_id, []).append((name, value, confidence, status))
    checked = dict(conn.execute('SELECT item_id, status FROM listing_triage'))
    rates = triage.learn_size_rates(conn, garment_types(conn), targets)
    first_target = _first_targets(conn)
    counts = skipped if skipped is not None else {}
    counts.setdefault('text_no', 0)
    counts.setdefault('gone', 0)
    counts.setdefault('loud', 0)
    counts.setdefault('preferred', 0)
    loud = style.matcher()
    preferred = style.matcher(kind='preferred')
    seller_text = dict(conn.execute('SELECT item_id, listing_text FROM listing_triage'))
    seller_text.update((i, t) for i, t in conn.execute("SELECT item_id, listing_text FROM listing_analysis WHERE COALESCE(listing_text,'') != ''"))
    queues = {}  # (a text-check no, a loud pattern, yes/maybe) -> rows: plain before loud, a no always last
    for item_id, title, image_url in rows:
        kind = types.get(item_id)
        if kind is None or not accepted(kind, title):
            continue
        if checked.get(item_id) == 'gone':
            counts['gone'] += 1
            continue
        verdict, rank = triage.verdict(kind, readings.get(item_id, []), targets)
        if verdict == triage.NO and not include_text_no:
            counts['text_no'] += 1
            continue
        evidence = {1: 0, 3: 1, 2: 1, 4: 2}.get(rank, 3)  # all fit, some fit, near / alterable, nothing known
        is_loud = bool(loud(title))
        counts['loud'] += is_loud
        liked = bool(preferred(title + '\n' + (seller_text.get(item_id) or '')))
        counts['preferred'] += liked
        queues.setdefault((verdict == triage.NO, is_loud, triage.ORDER[verdict]), []).append(
            (evidence, not liked, -triage.size_score(rates, kind, item_id, title), item_id, title, image_url, kind))
    jobs = []
    for order in sorted(queues):
        ranked = sorted(queues[order], key=lambda row: row[:3])  # stable: newest first among equals
        for evidence, _, _, item_id, title, image_url, kind in triage.interleave(
                ranked, lambda row: first_target.get(row[3])):
            photos = listing_photos(conn, item_id) or ([measure.full_size_photo(image_url)] if image_url else [])
            if not photos and not can_fetch_full_listing(item_id):
                continue  # added by hand from another site without a photo: nothing to read
            jobs.append((item_id, title, kind, photos))
            if len(jobs) >= limit:
                return jobs
    return jobs


def _fetch_full(item_id, title, access_token, check_brand=True, quiet=True):
    """(photos, text) of the full listing from the eBay or Tradera API, or ([], '') when it can't be fetched
    and quiet. Raises brands.Excluded when its Brand field names a blacklisted brand (check_brand=False for
    listings you have reviewed yourself); with quiet=False, also the request error."""
    if access_token and item_id.startswith('v1|'):
        try:
            full = get_item(item_id, access_token)
        except requests.RequestException:
            if quiet:
                return [], ''  # ended or unreachable listing
            raise
        brand = brands.excluded_brand(title, brands.brand_field(full)) if check_brand else None
        if brand:
            raise brands.Excluded(brand)
        return measure.photos_from_item(full), measure.listing_text(full)
    if item_id.startswith(tradera.KEY_PREFIX) and tradera.credentials():
        try:
            full = tradera.get_item(item_id)
        except (requests.RequestException, tradera.TraderaError):
            if quiet:
                return [], ''
            raise
        return tradera.photos(full), tradera.listing_text(full)
    return [], ''


TEXT_CHECK_NOTE_PREFIX = triage.NOTE.split('{')[0]  # 'tekstsjekk: «'


def restore_text_readings(conn, wardrobe_ids=None):
    """Read the stored text-check text (and title) of every text-checked listing again, and add the seller's
    measurements that are missing: ones the text check could not read when the listing was checked (trousers),
    or ones an earlier DeepSeek analysis replaced. No API calls, and nothing is rejected. A measurement already stored (read by DeepSeek or
    checked by you) is never replaced. Returns how many readings were added."""
    kinds = {item['id']: measure.garment_type_for(item) for item in catalog()}
    rows = conn.execute("""SELECT DISTINCT t.item_id, t.listing_text, l.title, m.wardrobe_id FROM listing_triage t
        JOIN listings l ON l.item_id=t.item_id
        JOIN matches m ON m.item_id=t.item_id WHERE t.status='ok' AND COALESCE(t.listing_text,'')<>''""").fetchall()
    added, done = 0, set()
    for item_id, text, title, wardrobe_id in rows:
        kind = kinds.get(wardrobe_id)
        if item_id in done or kind is None or (wardrobe_ids and wardrobe_id not in wardrobe_ids):
            continue
        done.add(item_id)
        before = conn.total_changes
        conn.executemany("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,note,verification_status)
            VALUES(?,?,?,?,?,?,?,?,?,'seller_unverified') ON CONFLICT(item_id,name) DO NOTHING""",
                         [(item_id, r['name'], r['value_cm'], r['raw_value'], r['raw_unit'], int(r['flat']), r['source'],
                           r['confidence'], r['note']) for r in triage.readings_from_text(text, kind, title)])
        added += conn.total_changes - before
    conn.commit()
    return added


def _save_triage(conn, item_id, status, readings=(), text='', photos=()):
    """Store one text check: the full photo set, the seller's numbers (never over a value already stored, so an
    analysis or your own check always wins) and the text."""
    if photos:
        store_photos(conn, item_id, list(photos))
    conn.executemany("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,note,verification_status)
        VALUES(?,?,?,?,?,?,?,?,?,'seller_unverified') ON CONFLICT(item_id,name) DO NOTHING""",
                     [(item_id, r['name'], r['value_cm'], r['raw_value'], r['raw_unit'], int(r['flat']), r['source'],
                       r['confidence'], r['note']) for r in readings])
    conn.execute("""INSERT INTO listing_triage(item_id,status,checked_at,readings,listing_text) VALUES(?,?,?,?,?)
        ON CONFLICT(item_id) DO UPDATE SET status=excluded.status, checked_at=excluded.checked_at,
        readings=excluded.readings, listing_text=excluded.listing_text""",
                 (item_id, status, utc_now(), len(readings), (text or '')[:8000]))


TRIAGE_TIERS = ('your size, from Europe', 'your size, elsewhere', 'no size in the title, from Europe',
                'no size in the title, elsewhere', 'another size, from Europe', 'another size, elsewhere')


def pending_triage(conn, limit, wardrobe_ids=None, order_counts=None, backlog_before=None):
    """Listings to text-check: never checked or analysed, not rejected or purchased, in a target with
    measurements, fetchable from an API and passing the title rules.

    Order (TRIAGE_TIERS): titles that show your size (title_size.py, from your body measurements) first, then
    titles with no size, then titles with another size; within each, sellers in Europe (cheaper shipping)
    first. Within a tier, newest first and each target in turn. A title never rejects a listing.
    order_counts: an optional dict that receives how many of the returned listings are in each tier.
    backlog_before: a time (this run's start); listings first seen before it (the backlog) all come before the
    ones this run's search found, each group in the tier order above.
    """
    if limit <= 0:
        return []
    types = _scoped_types(conn, wardrobe_ids)
    accepted = _title_rule()
    first_target = _first_targets(conn)
    size_of = title_size.reader(body.load(conn))
    rows = conn.execute("""SELECT l.item_id, l.title, l.item_country, l.first_seen FROM listings l
        LEFT JOIN listing_triage t ON t.item_id=l.item_id
        LEFT JOIN listing_analysis a ON a.item_id=l.item_id
        LEFT JOIN listing_reviews r ON r.item_id=l.item_id
        WHERE t.item_id IS NULL AND a.item_id IS NULL
          AND COALESCE(r.status,'unreviewed') NOT IN ('rejected','purchased')
        ORDER BY l.first_seen DESC, l.item_id""").fetchall()
    tiers = {}
    for item_id, title, country, first_seen in rows:
        kind = types.get(item_id)
        if kind is None or not can_fetch_full_listing(item_id) or not accepted(kind, title):
            continue
        tier = {'yours': 0, None: 2, 'other': 4}[size_of(title, kind)] + (country not in ship_from.EUROPE)
        new = bool(backlog_before) and first_seen >= backlog_before
        tiers.setdefault((new, tier), []).append((item_id, title, kind))
    jobs = []
    for new, tier in sorted(tiers):
        taken = triage.interleave(tiers[new, tier], lambda row: first_target.get(row[0]))[:limit - len(jobs)]
        jobs += taken
        if order_counts is not None and taken:
            label = TRIAGE_TIERS[tier] if not backlog_before else ('new: ' if new else 'backlog: ') + TRIAGE_TIERS[tier]
            order_counts[label] = len(taken)
        if len(jobs) >= limit:
            break
    return jobs


def triage_pending(conn, access_token, limit=500, workers=6, wardrobe_ids=None, size_reject=None,
                   reject_misses=False, backlog_before=None):
    """The free text check before analysis: fetch each listing once and read the seller's own measurements.
    No DeepSeek calls. Prints a summary and returns counts.

    Every listing is fetched at most once: a checked listing is never checked again. Set aside for good
    (marked rejected, so no later run reads or searches it again):
    - size_reject (title_size.rejecter): the seller's size fields ("Size: XS") show only sizes clearly far from
      yours and the text states no measurement;
    - reject_misses: a measurement the seller states explicitly misses your range by more than a tailor can fix
      (triage.hard_miss).
    """
    started = time.perf_counter()
    stats = {'checked': 0, triage.YES: 0, triage.MAYBE: 0, triage.NO: 0, triage.GONE: 0, 'failed': 0,
             'excluded_brand': 0, 'rejected_size': 0, 'rejected_miss': 0, 'elapsed_seconds': 0.0}
    order = {}
    jobs = [job for job in pending_triage(conn, limit, wardrobe_ids, order, backlog_before)
            if (job[0].startswith('v1|') and access_token) or (job[0].startswith(tradera.KEY_PREFIX) and tradera.credentials())]
    if not jobs:
        print('Text check: nothing new to check')
        return stats
    print(f'Text check (free, no DeepSeek): {len(jobs)} listing(s)...')
    print('  Order: ' + '; '.join(f'{count} {tier}' for tier, count in order.items()))
    targets = fit.load_targets(conn)
    reviewed = {row[0] for row in conn.execute("SELECT item_id FROM listing_reviews WHERE status='saved'")}
    stopped = None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_fetch_full, item_id, title, access_token, item_id not in reviewed, False): (item_id, kind, title)
                   for item_id, title, kind in jobs}
        protected = {row[0] for row in conn.execute("SELECT item_id FROM listing_reviews WHERE status<>'unreviewed'")}
        for done, future in enumerate(as_completed(futures), 1):
            item_id, kind, title = futures[future]
            try:
                photos, text = future.result()
            except brands.Excluded as exc:
                _reject_for_brand(conn, item_id, exc.brand)
                stats['excluded_brand'] += 1
                continue
            except requests.HTTPError as exc:
                code = exc.response.status_code if exc.response is not None else None
                if code == 404:  # eBay no longer returns it: sold or ended
                    _save_triage(conn, item_id, triage.GONE)
                    stats[triage.GONE] += 1
                    continue
                if code == 429:
                    stopped = 'eBay asks us to slow down (429); the rest is checked next run'
                    pool.shutdown(wait=False, cancel_futures=True)
                    break
                stats['failed'] += 1
                continue
            except tradera.RateLimited as exc:
                stopped = str(exc)
                pool.shutdown(wait=False, cancel_futures=True)
                break
            except (requests.RequestException, tradera.TraderaError):
                stats['failed'] += 1  # a network error is not an ended listing: checked again next run
                continue
            readings = triage.readings_from_text(text, kind, title)
            _save_triage(conn, item_id, 'ok', readings, text, photos)
            verdict, _ = triage.verdict(kind, [(r['name'], r['value_cm'], r['confidence'], 'seller_unverified')
                                               for r in readings], targets)
            stats[verdict] += 1
            stats['checked'] += 1
            if item_id not in protected:
                # For trousers only a stated waist outweighs the size field; an inseam says nothing about it.
                measured = (any(r['name'] == 'waist' for r in readings) if kind in ('trousers', 'shorts') else readings)
                size_reason = (size_reject(title_size.size_field_text(text), kind)
                               if size_reject and not measured else None)
                miss = triage.hard_miss(kind, readings, targets) if reject_misses and not size_reason else None
                if size_reason:
                    _auto_reject(conn, item_id, TEXT_SIZE_NOTE.format(size_reason))
                    stats['rejected_size'] += 1
                elif miss:
                    _auto_reject(conn, item_id, TEXT_MISS_NOTE.format(miss))
                    stats['rejected_miss'] += 1
            if done % 50 == 0:
                conn.commit()
                print(f'  {done}/{len(jobs)} checked')
    conn.commit()
    if stopped:
        print(f'Text check stopped: {stopped}')
    stats['elapsed_seconds'] = round(time.perf_counter() - started, 2)
    return stats


class FetchStopped(Exception):
    """eBay or Tradera refuses more calls for now (429, rate limit): stop the analysis run."""


class FetchSkipped(Exception):
    """The full listing can't be fetched right now: leave it in the queue for the next run."""


def _analyze_one(job, access_token, key, model, check_brand=True):
    """Runs in a worker thread: fetch the full listing, then read it. Returns (photos, readings, raw, text, ended).

    Raises brands.Excluded, before anything is sent to DeepSeek, when the full listing's Brand field
    names a brand on the blacklist (check_brand=False for listings you have reviewed yourself).
    Only a listing that has ended (eBay 404, or a Tradera error as before) is read from the photos stored
    earlier. When eBay refuses (429) FetchStopped is raised, and on other fetch errors FetchSkipped: either way
    nothing is sent to DeepSeek, so a listing is never analysed from the search thumbnail alone.
    """
    item_id, title, garment_type, photos = job
    is_ebay, ended = item_id.startswith('v1|'), False
    try:
        full_photos, text = _fetch_full(item_id, title, access_token, check_brand, quiet=False)
    except tradera.RateLimited as exc:
        raise FetchStopped(str(exc)) from exc
    except (requests.RequestException, tradera.TraderaError) as exc:
        code = getattr(getattr(exc, 'response', None), 'status_code', None)
        if is_ebay and code == 429:
            raise FetchStopped("eBay says today's call limit is reached (429); the rest waits for the next run") from exc
        if is_ebay and code != 404:
            raise FetchSkipped(f'eBay did not send the full listing ({code or type(exc).__name__}); '
                               f'it stays in the queue') from exc
        full_photos, text, ended = [], '', is_ebay  # ended: read the photos stored before
    photos = full_photos or photos
    if not photos and not text:
        raise measure.AnalysisError('no photos available (the listing may have ended)')
    readings, raw = measure.read_measurements(photos, garment_type, title, text, key, model)
    return photos, readings, raw, text, ended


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
    # Measurements you have checked yourself are kept; a new analysis only replaces the others. A text-check
    # reading (the seller's own number, e.g. a scarf length only in the title) is kept where the analysis
    # read nothing for that measurement.
    text_checked = conn.execute("""SELECT name,value_cm,raw_value,raw_unit,flat,source,confidence,note,verification_status
        FROM listing_measurements WHERE item_id=? AND verification_status != 'human_verified' AND note LIKE ?""",
                                (item_id, TEXT_CHECK_NOTE_PREFIX + '%')).fetchall()
    conn.execute("DELETE FROM listing_measurements WHERE item_id=? AND verification_status != 'human_verified'", (item_id,))
    conn.executemany("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,note,verification_status)
        VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_id,name) DO NOTHING""", [(item_id, r['name'], r['value_cm'], r['raw_value'], r['raw_unit'], int(r['flat']),
                                        r['source'], r['confidence'], r['note'], _unverified_status(r.get('source', ''))) for r in readings or []])
    conn.executemany("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,note,verification_status)
        VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_id,name) DO NOTHING""", [(item_id, *row) for row in text_checked])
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
    condition = measure.parse_condition(raw)
    if condition is not None:  # a reply without a condition section leaves an earlier reading alone
        overall, issues, reviewed = condition
        conn.execute('DELETE FROM listing_condition WHERE item_id=?', (item_id,))
        conn.executemany('INSERT INTO listing_condition(item_id,issue,severity,location,source,confidence,note) VALUES(?,?,?,?,?,?,?)',
                         [(item_id, i['issue'], i['severity'], i['location'], i['source'], i['confidence'], i['note']) for i in issues])
        conn.execute('UPDATE listing_analysis SET condition_read=1, condition_overall=?, condition_reviewed=? WHERE item_id=?',
                     (overall, reviewed, item_id))


def all_conditions(conn):
    """item_id -> (overall, issues, reviewed) for every listing whose condition has been read."""
    issues = {}
    for item_id, issue, severity, location, source, confidence, note in conn.execute(
            'SELECT item_id,issue,severity,location,source,confidence,note FROM listing_condition'):
        issues.setdefault(item_id, []).append({'issue': issue, 'severity': severity, 'location': location,
                                               'source': source, 'confidence': confidence, 'note': note})
    order, rank = measure.SEVERITY_ORDER, {'high': 3, 'medium': 2, 'low': 1}
    found = {}
    for item_id, overall, reviewed in conn.execute(
            "SELECT item_id,condition_overall,condition_reviewed FROM listing_analysis WHERE condition_read=1"):
        listed = sorted(issues.get(item_id, []), key=lambda i: (order.index(i['severity']) if i['severity'] in order else 9,
                                                               -rank.get(i['confidence'], 0)))
        found[item_id] = (overall, listed, reviewed or '')
    return found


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


def analyze_pending(conn, access_token, limit=100, workers=4, wardrobe_ids=None, include_text_no=False, jobs=None):
    """Read measurements for up to `limit` listings that have not been analysed yet, best first (see
    pending_analysis), or exactly the given jobs (fill_targets picks them). Prints progress.
    stats['stopped'] says why the run stopped early (DeepSeek refused the key, eBay's call limit)."""
    started = time.perf_counter()
    key, model = measure.api_key(), measure.model_name()
    stats = {'analyzed': 0, 'with_measurements': 0, 'failed': 0, 'excluded_brand': 0, 'queued': 0,
             'skipped_text_no': 0, 'skipped_gone': 0, 'loud_moved_down': 0, 'preferred_moved_up': 0, 'elapsed_seconds': 0.0}
    if not key:
        print('Photo analysis skipped: add DEEPSEEK_API_KEY to .env')
        return stats
    stats['excluded_brand'] += reject_blacklisted(conn)
    off_target = reject_off_target(conn)
    stats['off_target'] = off_target['rejected']
    stats['moved_to_other_target'] = off_target['moved']
    skipped = {}
    if jobs is None:
        jobs = pending_analysis(conn, limit, wardrobe_ids=wardrobe_ids, include_text_no=include_text_no, skipped=skipped)
    if not access_token:  # without eBay only the search thumbnail is known: eBay listings wait for eBay
        stats['waiting_for_ebay'] = sum(job[0].startswith('v1|') for job in jobs)
        jobs = [job for job in jobs if not job[0].startswith('v1|')]
    stats['skipped_text_no'], stats['skipped_gone'] = skipped.get('text_no', 0), skipped.get('gone', 0)
    stats['loud_moved_down'], stats['preferred_moved_up'] = skipped.get('loud', 0), skipped.get('preferred', 0)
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
                used_photos, readings, raw, text, ended = future.result()
            except (measure.AuthError, FetchStopped) as exc:
                stopped = str(exc)
                pool.shutdown(wait=False, cancel_futures=True)
                break
            except FetchSkipped as exc:
                stats['not_fetched'] = stats.get('not_fetched', 0) + 1
                print(f'{prefix}: skipped - {exc}')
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
                if ended:  # eBay no longer has it: marked like the text check does, so it isn't fetched again
                    conn.execute("""INSERT INTO listing_triage(item_id,status,checked_at) VALUES(?,?,?)
                        ON CONFLICT(item_id) DO UPDATE SET status=excluded.status, checked_at=excluded.checked_at""",
                                 (item_id, triage.GONE, utc_now()))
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
        stats['stopped'] = stopped
    stats['elapsed_seconds'] = round(time.perf_counter() - started, 2)
    return stats


def fill_targets(conn, access_token, wardrobe, goal=fill.GOAL, max_checks=fill.MAX_CHECKS,
                 max_per_target=fill.MAX_CHECKS_PER_TARGET, workers=4, include_text_no=False):
    """Send listings to DeepSeek, target by target, until each target has `goal` finds (fill.py).

    Each round a target short of finds sends as many of its next best candidates as it still lacks: the
    text-check yes listings first, then the maybe listings. Stops when every target has reached the goal or
    has no candidates left, at max_per_target checks for one target, at max_checks for the run, when the eBay
    call budget is used up, or when DeepSeek or eBay refuses. Returns {'targets': {id: line}, 'checks': n, ...}.
    """
    result = {'checks': 0, 'rounds': 0, 'targets': {}, 'stopped': None}
    if not measure.api_key():
        print('Filling skipped: add DEEPSEEK_API_KEY to .env')
        result['stopped'] = 'no DeepSeek key'
        return result
    names = {item['id']: item.get('name', '') for item in wardrobe}
    kinds = {item['id']: measure.garment_type_for(item) for item in wardrobe}
    wardrobe = [item for item in wardrobe if kinds[item['id']] in fit.RULES]  # bought by size: nothing to read
    used, tried, exhausted = {}, set(), set()
    left = max(0, max_checks)
    ebay_left = ebay_calls_left()  # each check fetches the full listing once: one eBay call
    while True:
        counts = fill.count_finds(conn, wardrobe, measure.garment_type_for)
        finds = {wid: c[fill.FOUND] for wid, c in counts.items()}
        budget = left if ebay_left is None else min(left, ebay_left)
        plan = fill.plan_round(finds, used, goal, max_per_target, budget, exhausted)
        if not plan:
            break
        result['rounds'] += 1
        jobs = []
        for wid, wanted in plan.items():
            # Ask for a few more than wanted: listings tried earlier this run (a failed fetch) are skipped.
            queue = [job for job in pending_analysis(conn, wanted + len(tried), wardrobe_ids=[wid],
                                                     include_text_no=include_text_no)
                     if job[0] not in tried]
            if not access_token:
                queue = [job for job in queue if not job[0].startswith('v1|')]
            if len(queue) < wanted:
                exhausted.add(wid)
            picked = queue[:wanted]
            tried.update(job[0] for job in picked)
            used[wid] = used.get(wid, 0) + len(picked)
            jobs += picked
        if not jobs:
            break
        print(f"Filling, round {result['rounds']}: {len(jobs)} listing(s) to DeepSeek for "
              + ', '.join(f'{wid} ({finds[wid]} found)' for wid in plan))
        stats = analyze_pending(conn, access_token, len(jobs), workers=workers, jobs=jobs)
        result['checks'] += len(jobs)
        left -= len(jobs)
        if ebay_left is not None:
            ebay_left -= sum(job[0].startswith('v1|') for job in jobs)
        if stats.get('stopped'):
            result['stopped'] = stats['stopped']
            break
    counts = fill.count_finds(conn, wardrobe, measure.garment_type_for)
    for wid, c in counts.items():
        reason = result['stopped'] or fill.why_stopped(wid, c[fill.FOUND], used.get(wid, 0), exhausted, left,
                                                       goal, max_per_target)
        result['targets'][wid] = (f"{wid} {names.get(wid, '')}: {c[fill.FOUND]} funn, {c[fill.NEAR]} nesten, "
                                  f"{used.get(wid, 0)} sjekket nå ({reason})")
    return result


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
                country=None, marketplace=None, sort=None, sizes_for=None, regions=('world',), sites=(),
                eu_countries=EU_COUNTRIES, size_reject=None):
    """Search eBay for every wardrobe target still wanted, for sellers who ship to `country`.

    Without a country this is the normal search (EBAY_SHIP_TO_COUNTRY, usually Norway). With 'SE' it
    finds sellers who ship to your Swedish address; listings that also ship to Norway stay marked
    for Norway. Returns (counts, prefilter counts).

    regions: item-location passes in order (REGIONS), e.g. ('gb', 'eu', 'world') searches every term among
    UK sellers first, then sellers in each of `eu_countries`, then everywhere, so the run's call budget goes to
    Europe first. 'sites' searches the other European eBay sites in `sites` (load_sites()) with their own terms,
    each for its own country's sellers. A filter a site refuses (eBay error 12517) skips that pass with a
    message; a 429 or a spent budget stops the search.

    size_reject: title_size.rejecter(); a listing whose title shows only sizes clearly far from yours is not
    stored (counted as wrong_size). Listings you or the app have rejected are not stored again.
    """
    country = country or _ship_to_country()
    delivery = country if country in ('NO', 'SE') else None
    passes = _ebay_passes(wardrobe_items, regions, sizes_for, sites, marketplace, max_queries, eu_countries)
    stats = {'new': 0, 'seen': 0, 'price_changed': 0, 'bid_changed': 0, 'skipped': 0, 'moved': 0,
             'rejected_before': 0}
    prefilter_stats = {'returned': 0, 'accepted': 0, 'rejected': 0, 'excluded_brand': 0, 'not_a_jacket': 0,
                       'not_this_target': 0, 'already_analyzed': 0, 'wrong_size': 0}
    if len(regions) > 1 or regions[0] != 'world':
        prefilter_stats['accepted_by_region'] = {label: 0 for label, *_ in passes}
    kinds_by_id = garment_route.kinds(catalog())
    skipped_passes = set()
    try:
        for search_pass in passes:
            if search_pass[0] in skipped_passes:
                continue
            _search_one(conn, access_token, search_pass, limit_per_query, filter_config, country, sort, delivery,
                        kinds_by_id, stats, prefilter_stats, skipped_passes, size_reject)
    except EbayQuotaSpent as exc:
        conn.commit()
        print(f'eBay search stopped: {exc}. The rest is searched next run.')
        stats['stopped'] = str(exc)
    return stats, prefilter_stats


def _search_one(conn, access_token, search_pass, limit_per_query, filter_config, country, sort, delivery,
                kinds_by_id, stats, prefilter_stats, skipped_passes, size_reject=None):
    """One search term in one pass of search_ebay (see _ebay_passes)."""
    label, location, marketplace, wardrobe_item, query, extra_exclude = search_pass
    options = search_prefilter.options_for(filter_config or {}, measure.garment_type_for(wardrobe_item))
    if extra_exclude:  # the site's own words for women's and children's clothes
        options = {**options, 'exclude_title_terms': [*options.get('exclude_title_terms', []), *extra_exclude]}
    server_options = options if marketplace is None else {**options, 'max_item_price': None}
    filters = search_prefilter.ebay_filters(server_options, country)  # a GBP price limit can't go to another eBay site
    if location:
        filters += ',' + location
    try:
        search_options = {'filters': filters, 'country': country, 'marketplace': marketplace}
        if sort:
            search_options['sort'] = sort
        for item in fetch(query, access_token, limit_per_query, **search_options):
            prefilter_stats['returned'] += 1
            if not search_prefilter.accept_item(item, options)[0]:
                prefilter_stats['rejected'] += 1
                continue
            target = wardrobe_item['id']
            if not search_prefilter.target_accepts(item.get('title'), wardrobe_item):
                # eBay also matches item details ("Style: Pea Coat"): an overcoat goes to the overcoat target
                target = garment_route.coat_target(item.get('title'), kinds_by_id, exclude=target)
                if target is None:
                    prefilter_stats['not_this_target'] += 1
                    continue
            if brands.excluded_brand(item.get('title'), item.get('brand')):
                prefilter_stats['excluded_brand'] += 1
                continue
            target = garment_route.route(item.get('title'), target, kinds_by_id)
            if target is None:
                prefilter_stats['not_a_jacket'] += 1
                continue
            if size_reject and size_reject(item.get('title'),
                                           kinds_by_id.get(target) or measure.garment_type_for(wardrobe_item)):
                prefilter_stats['wrong_size'] += 1
                continue
            prefilter_stats['accepted'] += 1
            if 'accepted_by_region' in prefilter_stats:
                prefilter_stats['accepted_by_region'][label] += 1
            existing_id = item.get('itemId')
            if existing_id and conn.execute(
                    "SELECT 1 FROM listing_analysis WHERE item_id=? AND status='ok'", (existing_id,)).fetchone():
                prefilter_stats['already_analyzed'] += 1
            stats['moved'] += target != wardrobe_item['id']
            stats[ingest(conn, item, target, delivery, skip_rejected=True)] += 1
        conn.commit()
    except requests.HTTPError as exc:
        conn.commit()
        response = exc.response
        if response is not None and response.status_code == 429:
            raise EbayQuotaSpent("eBay says today's call limit is reached (429)") from exc
        if location and response is not None and response.status_code == 400 and '12517' in response.text:
            print(f'eBay refused the location filter {location} on {marketplace or "this site"}; '
                  f'the {label} pass is skipped')
            skipped_passes.add(label)
            return
        print(f'API error for {query!r}: {exc}')
    except requests.RequestException as exc:
        print(f'API error for {query!r}: {exc}')


def category_summary(conn, since, wardrobe_items):
    """{category: (listings seen since `since`, of which new, of which sent from Europe)} for this run."""
    category_of = {item['id']: item.get('category') or '?' for item in wardrobe_items}
    europe = sorted(ship_from.EUROPE)
    marks = ','.join('?' * len(europe))
    counts = {}
    for wardrobe_id, seen, new, from_europe in conn.execute(f"""
            SELECT m.wardrobe_id, COUNT(*), SUM(l.first_seen >= ?), SUM(l.item_country IN ({marks}))
            FROM matches m JOIN listings l USING(item_id) WHERE l.last_seen >= ? GROUP BY m.wardrobe_id""",
            [since, *europe, since]):
        category = category_of.get(wardrobe_id)
        if category is None:
            continue
        total = counts.setdefault(category, [0, 0, 0])
        total[0] += seen
        total[1] += new or 0
        total[2] += from_europe or 0
    return {category: tuple(values) for category, values in counts.items()}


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


def search_tradera(conn, wardrobe_items, limit_per_query=40, filter_config=None, max_queries=0, sizes_for=None,
                   size_reject=None):
    """Search Tradera for every wardrobe target still wanted, with the Swedish terms in tradera.json.

    The same title and price filters as for eBay apply (prices compare only in the filter's
    currency, so a GBP limit does not stop SEK listings). Returns counts like the eBay search.
    """
    searches = tradera.searches(wardrobe_items)
    if sizes_for:  # European size words from your body measurements (size_search.py), and Swedish D sizes
        searches = size_search.expand(searches, sizes_for, ('eu', 'sv_d'))
    if max_queries:
        searches = searches[:max_queries]
    stats = {'returned': 0, 'rejected': 0, 'excluded_brand': 0, 'not_a_jacket': 0, 'not_this_target': 0, 'moved': 0,
             'new': 0, 'seen': 0, 'price_changed': 0, 'bid_changed': 0, 'skipped': 0, 'wrong_size': 0,
             'rejected_before': 0}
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
                target = wardrobe_item['id']
                if not search_prefilter.target_accepts(item.get('title'), wardrobe_item):
                    # a pea coat search also brings back other coats: an overcoat goes to the overcoat target
                    target = garment_route.coat_target(item.get('title'), kinds_by_id, exclude=target)
                    if target is None:
                        stats['not_this_target'] += 1
                        continue
                if brands.excluded_brand(item.get('title')):
                    stats['excluded_brand'] += 1
                    continue
                target = garment_route.route(item.get('title'), target, kinds_by_id)
                if target is None:
                    stats['not_a_jacket'] += 1
                    continue
                if size_reject and size_reject(item.get('title'),
                                               kinds_by_id.get(target) or measure.garment_type_for(wardrobe_item)):
                    stats['wrong_size'] += 1
                    continue
                stats['moved'] += target != wardrobe_item['id']
                stats[ingest(conn, item, target, 'SE' if swedish_pickup() else None, skip_rejected=True)] += 1
            conn.commit()
        except tradera.RateLimited as exc:
            print(f'Tradera search stopped: {exc}')
            break
        except (tradera.TraderaError, requests.RequestException) as exc:
            print(f'Tradera error for {query!r}: {exc}')
    if searches and not stats['returned']:
        print('Tradera returned nothing. Try one term with: python tradera.py "harris tweed kavaj"')
    return stats


SEARCH_SHARE = 0.3   # the searches' share of the eBay budget when a run also reads listings
TEXT_CHECK_DEFAULT = 500


def text_check_limit(requested, calls_left, reserve=0):
    """How many listings the text check may fetch: what you asked for (None: everything the eBay budget leaves
    after keeping `reserve` calls for the DeepSeek checks, or TEXT_CHECK_DEFAULT without a budget), never more
    than the budget leaves."""
    if calls_left is None:
        return TEXT_CHECK_DEFAULT if requested is None else requested
    room = max(0, calls_left - reserve) if requested is None else calls_left
    return room if requested is None else min(requested, room)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--report-only', action='store_true', help='No search; with --analyze-images, only analyse')
    parser.add_argument('--restore-text-readings', action='store_true',
                        help='Read the stored seller texts again and add measurements that are missing, such as '
                             'trouser measurements from before the text check read them (no API calls; scoped by --only). Run once after updating')
    parser.add_argument('--source', choices=('all', 'ebay', 'tradera'), default='all',
                        help='Where to search (default: every source with keys in .env)')
    parser.add_argument('--limit-per-query', type=int, default=40)
    parser.add_argument('--max-queries', type=int, default=0, help='0 means all enabled queries')
    parser.add_argument('--newly-listed', action='store_true', help='eBay: search newest listings first instead of Best Match')
    parser.add_argument('--regions', default='gb,eu,sites,world',
                        help='eBay passes in order, comma-separated: gb (UK sellers), eu (sellers in each of '
                             '--eu-countries), sites (eBay Germany, France and Italy in ebay_sites.json, each for '
                             'its own sellers, local terms), world (everyone). Default gb,eu,sites,world: Europe '
                             'first, cheaper shipping')
    parser.add_argument('--eu-countries', default=','.join(EU_COUNTRIES),
                        help='Countries for the eu pass, comma-separated two-letter codes, searched one by one '
                             f"(default {','.join(EU_COUNTRIES)}). Each country costs one call per search term")
    parser.add_argument('--max-ebay-calls', type=int, default=4500,
                        help="Most eBay API calls in one run (default 4500; eBay allows 5,000 a day). The text "
                             "check and analysis get what the search leaves. 0 means no budget")
    parser.add_argument('--no-size-words', action='store_true',
                        help='Don\'t add the label sizes from your body measurements (Mine mål) to the searches')
    parser.add_argument('--only', metavar='IDS_OR_CATEGORIES',
                        help='Search only these wardrobe targets or categories, comma-separated (for example W044 '
                             'or Knitwear). A target named by ID is searched even if you already own enough of it.')
    parser.add_argument('--review', nargs=3, metavar=('ITEM_ID', 'STATUS', 'NOTES'), help='Set status: ' + '/'.join(REVIEW_STATUSES))
    parser.add_argument('--analyze-images', action='store_true',
                        help='Read measurements from listing photos with DeepSeek (each listing is analysed once)')
    parser.add_argument('--analyze-limit', type=int, default=100, help='Most listings to analyse in one run (default 100)')
    parser.add_argument('--text-check', action='store_true',
                        help='Only the free text check: fetch listings and read the sellers\' own measurements, no DeepSeek '
                             '(it also runs before every --analyze-images)')
    parser.add_argument('--text-check-limit', type=int, default=None,
                        help='Most listings to text-check in one run (0 turns the text check off). Default: what the '
                             'eBay budget leaves after the search and the DeepSeek checks, or 500 without a budget')
    parser.add_argument('--search-share', type=float, default=SEARCH_SHARE,
                        help=f'Share of --max-ebay-calls the searches may use when the run also reads listings '
                             f'(--text-check, --fill-to, --analyze-images); the rest goes to reading, the backlog '
                             f'first (default {SEARCH_SHARE:g}; 1 = no cap)')
    parser.add_argument('--keep-wrong-sizes', action='store_true',
                        help='Don\'t set aside listings whose title or size field shows only sizes clearly far from '
                             'yours, or whose stated measurements miss by more than a tailor can fix')
    parser.add_argument('--include-text-no', action='store_true',
                        help='Also analyse listings whose own measurements clearly miss your ranges (last in the queue)')
    parser.add_argument('--fill-to', type=int, nargs='?', const=fill.GOAL, default=0, metavar='N',
                        help=f'Text check, then DeepSeek-check each target until it has N finds whose key measurements '
                             f'fit (default {fill.GOAL}): text-check yes first, then maybe. Replaces --analyze-limit')
    parser.add_argument('--fill-checks', type=int, default=fill.MAX_CHECKS,
                        help=f'Most DeepSeek checks in one --fill-to run, all targets together (default {fill.MAX_CHECKS})')
    parser.add_argument('--fill-checks-per-target', type=int, default=fill.MAX_CHECKS_PER_TARGET,
                        help=f'Most DeepSeek checks for one target in one --fill-to run (default {fill.MAX_CHECKS_PER_TARGET})')
    parser.add_argument('--tradera-shipping-limit', type=int, default=200,
                        help='With SWEDISH_PICKUP: most Tradera listings to look up shipping for in one run (default 200)')
    args = parser.parse_args()
    regions = tuple(r.strip().lower() for r in args.regions.split(',') if r.strip())
    if not regions or any(r not in REGIONS for r in regions):
        parser.error(f"--regions takes {', '.join(REGIONS)}, comma-separated")
    eu_countries = tuple(code.strip().upper() for code in args.eu_countries.split(',') if code.strip())
    if any(not re.fullmatch(r'[A-Z]{2}', code) or code == 'GB' for code in eu_countries):
        parser.error('--eu-countries takes two-letter country codes such as DE,FR (the UK is the gb pass)')
    EBAY_CALLS['max'] = max(0, args.max_ebay_calls)
    if not 0 < args.search_share <= 1:
        parser.error('--search-share takes a number above 0 and at most 1, such as 0.3')
    reads = bool(args.analyze_images or args.text_check or args.fill_to)
    if reads and set_search_share(args.search_share):
        print(f"Searches may use {EBAY_CALLS['search_max']} of {EBAY_CALLS['max']} eBay calls "
              f"(--search-share {args.search_share:g}); the rest reads listings, the backlog first")
    run_started = utc_now()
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
        size_reject = None
        if not args.keep_wrong_sizes:
            body_values = body.load(conn)
            if body_values:
                size_reject = title_size.rejecter(body_values, filter_config)
                wrong = reject_wrong_size(conn, size_reject)
                if wrong:
                    print(f'Wrong size in the title: {wrong} stored listing(s) not read yet marked rejected '
                          f'(off with --keep-wrong-sizes)')
        off_target = reject_off_target(conn)
        if any(off_target.values()):
            print(f"Required title words (wardrobe.json): {off_target['rejected']} stored listing(s) marked "
                  f"rejected, {off_target['moved']} moved to another coat target")
        for target, count in collect_stored(conn).items():
            print(f'{target}: {count} listing(s) already stored for other targets added')
        if args.only:
            try:
                wardrobe = group_priority.only(catalog(), group_priority.load(), args.only)
            except ValueError as exc:
                parser.error(str(exc))
            print('Searching only:', ', '.join(f"{x['id']} {x['name']}" for x in wardrobe) or 'nothing still wanted')
        else:
            wardrobe = group_priority.search_order(catalog(), group_priority.load())
        sizes_for = None
        if not args.no_size_words:
            body_values = body.load(conn)
            if body_values:
                def sizes_for(item):
                    return size_search.label_sizes(measure.garment_type_for(item), body_values)
                lines = size_search.describe(wardrobe, sizes_for, measure.garment_type_for)
                if lines:
                    print('Size words from your body measurements (off with --no-size-words): ' + '; '.join(lines))
        use_ebay = args.source == 'ebay' or (args.source == 'all' and ebay_configured())
        if not args.report_only and use_ebay:
            access_token = token()
            sort = 'newlyListed' if args.newly_listed else None
            sites = load_sites() if 'sites' in regions else []
            names = {'gb': 'UK', 'world': 'worldwide',
                     'eu': 'EU ' + '/'.join(eu_countries) if eu_countries else 'no EU countries',
                     'sites': ', '.join(f"{site.get('name') or site['marketplace']} ({site_country(site)})"
                                        for site in sites) or 'no other sites'}
            print('eBay passes:', ', then '.join(names[r] for r in regions))
            stats, prefilter_stats = search_ebay(conn, access_token, wardrobe, args.limit_per_query, filter_config,
                                                 args.max_queries, sort=sort, sizes_for=sizes_for, regions=regions,
                                                 sites=sites, eu_countries=eu_countries, size_reject=size_reject)
            print('Search prefilter:', prefilter_stats)
            print(stats)
            if swedish_pickup() and _ship_to_country() != 'SE':
                stats, prefilter_stats = search_ebay(conn, access_token, wardrobe, args.limit_per_query, filter_config,
                                                     args.max_queries, country='SE', marketplace=_sweden_marketplace(), sort=sort,
                                                     sizes_for=sizes_for, regions=regions, sites=sites,
                                                     eu_countries=eu_countries, size_reject=size_reject)
                print(f'eBay for your Swedish address ({_sweden_marketplace()}):', prefilter_stats, stats)
        elif not args.report_only and args.source == 'all':
            print('eBay skipped: add EBAY_CLIENT_ID and EBAY_CLIENT_SECRET to .env')
        if not args.report_only and args.source in ('all', 'tradera'):
            if tradera.credentials():
                print('Tradera:', search_tradera(conn, wardrobe, args.limit_per_query, filter_config, args.max_queries,
                                                 sizes_for=sizes_for, size_reject=size_reject))
                if swedish_pickup():
                    print('Tradera shipping looked up:', tradera_shipping(conn, args.tradera_shipping_limit))
            elif args.source == 'tradera':
                parser.error('add TRADERA_APP_ID and TRADERA_APP_KEY to .env (free at api.tradera.com/register)')
            else:
                print('Tradera skipped: add TRADERA_APP_ID and TRADERA_APP_KEY to .env')
        if not args.report_only:
            summary = category_summary(conn, run_started, catalog())
            if summary:
                print('Found this run, by category (seen / new / sent from Europe):')
                for category in sorted(summary, key=lambda c: -summary[c][0]):
                    seen, new, europe = summary[category]
                    print(f'  {category}: {seen} / {new} / {europe}')
        if EBAY_CALLS['used']:
            print(f"eBay calls so far this run: {EBAY_CALLS['used']}"
                  + (f" of {EBAY_CALLS['max']}" if EBAY_CALLS['max'] else ''))
        if args.restore_text_readings:
            scope = {item['id'] for item in wardrobe} if args.only else None
            print('Seller measurements added from the stored texts:', restore_text_readings(conn, scope))
        if args.analyze_images or args.text_check or args.fill_to:
            if access_token is None and ebay_configured():
                try:
                    access_token = token()
                except (RuntimeError, requests.RequestException) as exc:
                    print(f'No eBay access ({exc}); eBay listings wait in the queue until eBay answers again')
            scope = {item['id'] for item in wardrobe} if args.only else None
            reserve = args.fill_checks if args.fill_to else args.analyze_limit if args.analyze_images else 0
            text_limit = text_check_limit(args.text_check_limit, ebay_calls_left(), reserve)
            if args.text_check_limit is None or text_limit < args.text_check_limit:
                print(f'Text check: up to {text_limit} listings'
                      + (f' (the eBay budget left after the search, keeping {reserve} for DeepSeek checks)'
                         if ebay_calls_left() is not None else ''))
            print('Text check:', triage_pending(conn, access_token, text_limit, wardrobe_ids=scope,
                                                size_reject=size_reject, reject_misses=not args.keep_wrong_sizes,
                                                backlog_before=run_started))
            if args.fill_to:
                filled = fill_targets(conn, access_token, wardrobe, goal=min(args.fill_to, fill.MAX_FINDS),
                                      max_checks=args.fill_checks, max_per_target=args.fill_checks_per_target,
                                      include_text_no=args.include_text_no)
                print(f"Filling: {filled['checks']} DeepSeek check(s) in {filled['rounds']} round(s)")
                for line in filled['targets'].values():
                    print('  ' + line)
            elif args.analyze_images:
                analyze_limit = args.analyze_limit
                if ebay_calls_left() is not None and analyze_limit > ebay_calls_left():
                    analyze_limit = ebay_calls_left()
                    print(f'Analysis limited to {analyze_limit} listings by the eBay call budget')
                print(analyze_pending(conn, access_token, analyze_limit, wardrobe_ids=scope,
                                      include_text_no=args.include_text_no))
        print('Report:', report(conn))


if __name__ == '__main__':
    main()
