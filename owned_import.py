"""Register a garment you bought from its listing, so you don't have to type it into the garment register.

Three sources, cheapest first:

- a listing already in the database: no API call. The title, photo, wardrobe target and the measurements
  already read from it are used.
- an eBay link or item number that is not in the database: one Browse API call, only when you press the
  button. eBay usually stops returning a listing through the API once it has sold or ended, so this works
  best right after you buy.
- the listing text copied from the eBay or Tradera page (title on the first line). Works for ended listings
  too, without the API or any scraping.

The seller's measurements go into the notes, marked as not checked. They are never stored as checked
measurements of your own garment: a listing number is not proof of fit (see CLAUDE.md).
"""
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

import listing_inspector
import measure
import shortlist
import tradera
from text_measure import measurement_key, parse_measurements  # noqa: F401 - used here and by the app

# The sources a draft can come from.
DATABASE, EBAY_API, PASTED = 'database', 'ebay_api', 'pasted'
SOURCE_LABELS = {DATABASE: 'Fra databasen', EBAY_API: 'Fra eBays API', PASTED: 'Fra innlimt tekst'}

def now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


ASPECT_NAMES = {
    'brand': ('Brand', 'Märke', 'Merke'),
    'size': ('Size', 'Chest Size', 'Jacket/Coat Size', 'Size (Men\'s)', 'Storlek', 'Størrelse'),
    'material': ('Material', 'Outer Shell Material', 'Fabric Type', 'Material (outer)', 'Material Composition'),
    'colour': ('Colour', 'Color', 'Färg', 'Farge'),
}

# Garment words in a title -> the garment type of a wardrobe target. Coats first: "wax jacket" is a coat,
# "sports coat" (no bare "coat" below) is a jacket.
_KINDS = (
    ('coat', r'overcoat|top ?coat|duffle|duffel|trench|raincoat|crombie|british warm|covert coat|'
             r'chesterfield|wax(?:ed)? jacket|pea ?coat|rock\b'),
    ('knitwear', r'cardigan|jumper|sweater|pullover|jersey|knit|kofta|tröja|genser'),
    ('jacket', r'blazer|sports? ?coat|sports? jacket|suit jacket|tweed jacket|kavaj'),
    ('trousers', r'trousers|chinos?\b|slacks|pants\b|byxor|bukse'),
    ('shirt', r'shirt|skjorta|skjorte'),
)


def _aspect(aspects, field):
    wanted = {n.casefold() for n in ASPECT_NAMES[field]}
    for name, value in aspects:
        if name.casefold() in wanted and value:
            return value
    return ''


def aspects_from_item(item):
    """[(name, value)] from a Browse API item's item specifics."""
    pairs = []
    for aspect in item.get('localizedAspects') or []:
        value = aspect.get('value')
        if isinstance(value, list):
            value = ', '.join(str(v) for v in value)
        if aspect.get('name') and value:
            pairs.append((aspect['name'].strip(), str(value).strip()))
    return pairs


def aspects_from_text(text):
    """[(name, value)] from "Name: value" lines in pasted listing text."""
    pairs = []
    for line in (text or '').splitlines():
        match = re.match(r'\s*([A-Za-zÅÄÖØÆåäöøæ\'/() ]{2,30}?)\s*:\s*(.+?)\s*$', line)
        if match:
            pairs.append((match.group(1).strip(), match.group(2).strip()))
    return pairs


def brand_in_title(title):
    """A brand from brands.json named in the title, else ''. A hint for the form, never proof."""
    words = ' ' + shortlist._normalise(title) + ' '
    for entry in shortlist._brand_config().get('brands', {}).values():
        for name in entry.get('names', []):
            if shortlist._contains(words, name):
                return name
    return ''


def clean_url(url):
    """An eBay or Tradera link without its tracking parameters; other links unchanged."""
    url = (url or '').strip()
    if item_number(url) or tradera.item_key(url):
        parts = urlsplit(url)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, '', ''))
    return url


def _draft(source, key, url, title, aspects, text, image_url='', matched=(), stored=None):
    title = (title or '').strip()
    return {
        'source': source, 'key': key, 'url': clean_url(url), 'title': title,
        'brand': _aspect(aspects, 'brand') or brand_in_title(title),
        'size': _aspect(aspects, 'size'),
        'material': _aspect(aspects, 'material'),
        'colour': _aspect(aspects, 'colour'),
        'image_url': image_url or '',
        'matched': list(matched),
        # Seller measurements: {name: (cm, as written)}. From the database these are the readings already
        # stored for the listing, with their verification status in place of the text as written.
        'measurements': stored if stored is not None else parse_measurements(text),
    }


def item_number(value):
    """eBay item number in a link or a bare number, else None."""
    return listing_inspector.item_number(value)


def stored_key(conn, value):
    """The database key of a listing already stored for this link or item number, else None."""
    value = (value or '').strip()
    number = item_number(value)
    if number:
        row = conn.execute("SELECT item_id FROM listings WHERE item_id LIKE ? ORDER BY last_seen DESC LIMIT 1",
                           (f'v1|{number}|%',)).fetchone()
        return row[0] if row else None
    key = tradera.item_key(value)
    if key and conn.execute('SELECT 1 FROM listings WHERE item_id=?', (key,)).fetchone():
        return key
    if value and conn.execute('SELECT 1 FROM listings WHERE item_id=?', (value,)).fetchone():
        return value
    return None


def draft_from_listing(conn, key):
    """A draft from a listing in the database. No API call."""
    row = conn.execute('SELECT title,url,image_url FROM listings WHERE item_id=?', (key,)).fetchone()
    if not row:
        raise LookupError(f'Annonsen {key} finnes ikke i databasen.')
    title, url, image = row
    photo = conn.execute('SELECT url FROM listing_photos WHERE item_id=? ORDER BY position LIMIT 1', (key,)).fetchone()
    matched = [r[0] for r in conn.execute('SELECT wardrobe_id FROM matches WHERE item_id=? ORDER BY rowid', (key,))]
    stored = {name: (cm, status) for name, cm, status in conn.execute(
        """SELECT name, value_cm, COALESCE(verification_status,'legacy_unverified') FROM listing_measurements
           WHERE item_id=? AND COALESCE(verification_status,'') != 'provisional'""", (key,))}
    text = (conn.execute('SELECT listing_text FROM listing_analysis WHERE item_id=?', (key,)).fetchone() or [''])[0] or ''
    if not stored:
        stored = None  # nothing stored except photo estimates: read the seller's own text instead
    fibres = conn.execute("""SELECT fibre, percent FROM listing_materials WHERE item_id=? AND part='shell'
                             ORDER BY percent DESC""", (key,)).fetchall()
    aspects = aspects_from_text(text)
    if fibres and not _aspect(aspects, 'material'):
        aspects.append(('Material', ', '.join(f'{p:g}% {f}' if p else f for f, p in fibres)))
    return _draft(DATABASE, key, url, title, aspects, text, (photo[0] if photo else image), matched, stored)


def draft_from_item(item, number):
    """A draft from a full Browse API listing (listing_inspector.inspect)."""
    photos = measure.photos_from_item(item)
    return _draft(EBAY_API, f'v1|{number}|0', item.get('itemWebUrl') or f'https://www.ebay.com/itm/{number}',
                  item.get('title', ''), aspects_from_item(item), measure.listing_text(item),
                  photos[0] if photos else '')


def draft_from_text(text, url=''):
    """A draft from listing text copied from the web page: the title is the first line that isn't a
    "Name: value" line."""
    lines = [line.strip() for line in (text or '').splitlines() if line.strip()]
    title = next((line for line in lines if not re.match(r'^[^:]{2,30}:\s', line)), '')
    if not title:
        raise ValueError('Fant ingen tittel. Lim inn teksten fra annonsen med tittelen øverst.')
    key = None
    number = item_number(url) if url else None
    if number:
        key = f'v1|{number}|0'
    elif url and tradera.item_key(url):
        key = tradera.item_key(url)
    return _draft(PASTED, key, url, title[:200], aspects_from_text(text), text)


def garment_kind(title):
    text = (title or '').casefold()
    for kind, words in _KINDS:
        if re.search(words, text):
            return kind
    return None


def suggest_target(title, items, matched=()):
    """The wardrobe target a bought garment most likely belongs to, or None.

    A listing found by a search keeps the target it was found for (the most important one if several).
    Otherwise the garment word in the title picks the type, and the target among that type sharing most
    words with the title wins; ties go to the higher priority.
    """
    enabled = [i for i in items if i.get('enabled', True)]
    by_id = {i['id']: i for i in enabled}
    found = [by_id[w] for w in matched if w in by_id]
    if found:
        return min(found, key=lambda i: i.get('priority', 9))['id']
    kind = garment_kind(title)
    if not kind:
        return None
    words = set(shortlist._normalise(title).split())
    best, best_score = None, 0
    for item in enabled:
        if measure.garment_type_for(item) != kind:
            continue
        text = ' '.join([item.get('name', ''), *item.get('search_terms', []), item.get('notes', '')])
        target_words = {w for w in shortlist._normalise(text).split() if len(w) > 2} - {'vintage', 'mens', 'wool'}
        score = len(words & target_words)
        if score > best_score or (score == best_score and score and item.get('priority', 9) < best.get('priority', 9)):
            best, best_score = item, score
    return best['id'] if best else None


STATUS_TEXT = {'human_verified': 'kontrollert av deg', 'seller_unverified': 'oppgitt av selger',
               'legacy_unverified': 'eldre måling'}


def notes_for(draft, garment_type=None):
    """Notes for the garment register: where it came from and the seller's measurements, marked as not
    checked against the garment."""
    lines = []
    if draft.get('url'):
        lines.append(f"Kjøpt fra annonsen: {draft['url']}")
    measured = []
    for name, (cm, raw) in sorted(draft.get('measurements', {}).items(),
                                   key=lambda kv: measure.ORDER.index(measurement_key(kv[0], garment_type))
                                   if measurement_key(kv[0], garment_type) in measure.ORDER else 99):
        key = measurement_key(name, garment_type)
        label = measure.LABELS.get(key, key) + (' flatt' if key in measure.WIDTHS else '')
        how = STATUS_TEXT.get(raw) or f'selger: {raw}'
        measured.append(f"{label} {cm:g} cm ({how})".replace('.', ','))
    if measured:
        lines.append('Annonsens mål, ikke målt på plagget: ' + ' · '.join(measured))
    extra = [f"{label}: {draft[field]}" for field, label in (('material', 'Materiale'), ('colour', 'Farge'))
             if draft.get(field)]
    if extra:
        lines.append(' · '.join(extra))
    return '\n'.join(lines)


def already_registered(conn, key):
    """garment_id of a garment already registered from this listing, else None."""
    if not key:
        return None
    row = conn.execute('''SELECT s.garment_id FROM owned_garment_sources s
        JOIN owned_garments g ON g.garment_id=s.garment_id WHERE s.listing_key=?''', (key,)).fetchone()
    return row[0] if row else None


def register(conn, draft, wardrobe_id, name, brand, size, fit, notes, image_url=''):
    """Add the garment to the register and remember which listing it came from.

    Returns (garment_id, created). The same listing is never registered twice: a second import returns the
    garment from the first. A listing in the database is marked purchased, so it stops showing up as a
    candidate; notes you wrote on it are kept.
    """
    key = draft.get('key')
    existing = already_registered(conn, key)
    if existing:
        return existing, False
    cursor = conn.execute(
        'INSERT INTO owned_garments(wardrobe_id,name,brand,size,fit,notes,image_url,created_at) VALUES(?,?,?,?,?,?,?,?)',
        (wardrobe_id, name.strip() or draft.get('title') or 'Plagg', brand.strip(), size.strip(), fit,
         notes, image_url or '', now()))
    garment_id = cursor.lastrowid
    if key:
        # A garment deleted from the register leaves its source behind in older databases: drop it first.
        conn.execute('DELETE FROM owned_garment_sources WHERE listing_key=?', (key,))
        conn.execute('INSERT INTO owned_garment_sources(garment_id,listing_key,url,source,imported_at) VALUES(?,?,?,?,?)',
                     (garment_id, key, draft.get('url', ''), draft.get('source', ''), now()))
        if conn.execute('SELECT 1 FROM listings WHERE item_id=?', (key,)).fetchone():
            conn.execute("""INSERT INTO listing_reviews(item_id,status,notes) VALUES(?, 'purchased', '')
                ON CONFLICT(item_id) DO UPDATE SET status='purchased'""", (key,))
    conn.commit()
    return garment_id, True


def bump_owned(catalog, wardrobe_id):
    """Count one more owned in the wardrobe plan (catalog is wardrobe.json as loaded). Returns the new
    count, or None if the target isn't in the plan. A target that reaches its wanted count stops being
    searched, as when you edit the count by hand."""
    for item in catalog.get('items', []):
        if item.get('id') == wardrobe_id:
            item['owned_quantity'] = int(item.get('owned_quantity', 0)) + 1
            return item['owned_quantity']
    return None


def lines(text):
    """The links or item numbers in a pasted block, one per line, in order, without repeats."""
    seen, out = set(), []
    for line in (text or '').splitlines():
        line = line.strip()
        if line and line not in seen:
            seen.add(line)
            out.append(line)
    return out
