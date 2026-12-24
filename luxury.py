"""The dream search (✨ Drømmesøk): window-shop listings by who made the cloth, whatever the wardrobe plan says.

The producers, the words that name them and their search terms are data in luxury_mills.json. find() looks through
the listings already stored, titles and seller text alike, without any API call. search() asks eBay, one call per
producer, and stores what it finds like every other search, under the pseudo target LUX. LUX is not in
wardrobe.json, so dream finds never use the text check, DeepSeek or a place in the shortlist.

A producer named in a listing is the seller's word. It proves neither the cloth nor that the garment is genuine.
"""
import json
import re
from pathlib import Path

import brands
import watcher

CONFIG = Path(__file__).with_name('luxury_mills.json')
TARGET = 'LUX'
TARGET_LABEL = '✨ Drømmesøk'
MENS_CATEGORY = '260012'  # eBay's "Men" under Clothes, Shoes & Accessories: clothing and accessories
TITLE, TEXT = 'title', 'text'
NAME_DROPPING = 4  # a seller text naming this many producers lists search words, not the cloth
# Automatic rejections because of size (watcher.SIZE_NOTE, TEXT_SIZE_NOTE, TEXT_MISS_NOTE). The dream view can show
# these; everything else rejected stays out.
SIZE_REJECTIONS = ('Feil størrelse i ', 'Selgerens mål bommer')

# Garment kinds, by words in the normalised title. The first match wins: a "sport coat" is a jacket, not a coat.
# kind -> (name shown, title words, words for the eBay search)
KINDS = {
    'jacket': ('Blazere og jakker', r'sports? ?coats?|sports? ?jackets?|blazers?|sakko|giacca|kavaj|hacking jacket',
               '(blazer,"sport coat",jacket)'),
    'suit': ('Dresser', r'suits?|anzug|abito|completo|kostym|costume', 'suit'),
    'coat': ('Frakker', r'\w*coats?|\w*mantel|cappotto|soprabito|manteau|\w*rock|trench|parka', '(overcoat,topcoat,coat)'),
    'trousers': ('Bukser', r'trousers|pants|slacks|chinos|jeans|hose|\w+hose|pantalon[ei]?|\w*byxor', '(trousers,pants)'),
    'knitwear': ('Strikk', r'jumpers?|sweaters?|cardigans?|pullover|knitwear|knit|maglione|maglia|cardigan|pull|tröja|troja|kofta|'
                           r'roll ?neck|turtle ?neck|v ?neck|crew ?neck|polo ?neck', '(jumper,sweater,cardigan)'),
    'shirt': ('Skjorter', r'shirts?|hemd|camicia|chemise|skjorta', 'shirt'),
    'accessory': ('Skjerf, slips og tilbehør', r'scar(?:f|ves)|ties?|neckties?|gloves?|hats?|caps?|sciarpa|cravatta|schal|krawatte|'
                                               r'halsduk|slips|echarpe|cravate|beanie', '(scarf,tie,gloves)'),
    'cloth': ('Stoff i metervare', r'fabric|suit length|cloth length|metres?|meters?|yards?|\d+m|stoff|tessuto|tyg', None),
    'other': ('Annet', r'jackets?|jacke|jacka|veste', None),
}
_KIND_WORDS = [(kind, re.compile(rf'(?<!\w)(?:{words})(?!\w)')) for kind, (_, words, _) in KINDS.items()]
_KIND_WORDS = [pair for pair in _KIND_WORDS if pair[0] != 'other']
_PLAIN_JACKET = re.compile(rf'(?<!\w)(?:{KINDS["other"][1]})(?!\w)')


# "Jumper dress size M" is a woman's dress; "dress pants" and "dress shirt" are not.
_DRESS = re.compile(r'(?<!\w)dress(?! (?:pants?|trousers?|slacks|chinos|shirts?|shoes?|boots?|suits?|coats?|jackets?|blazers?|'
                    r'scar(?:f|ves)|gloves?|ties?|socks?|belts?|vests?|waistcoats?)(?!\w))(?!\w)')
# UK 6 to 22 on knitwear is a woman's size; men's knitwear is S to XL or a chest size.
_WOMENS_UK = re.compile(r'(?<!\w)uk ?(?:6|8|10|12|14|16|18|20|22)(?!\w)')


def _any_word(words):
    words = [brands.normalize(word) for word in words or ()]
    return re.compile(r'(?<!\w)(?:' + '|'.join(map(re.escape, words)) + r')(?!\w)') if words else None


class Producer:
    def __init__(self, data):
        self.id, self.name, self.group = data['id'], data['name'], data['group']
        self.level, self.country, self.note = int(data['level']), data.get('country', ''), data.get('note', '')
        self.search = data.get('search') or data['name']
        self.words = data['words']
        self._named = _any_word(self.words)
        self._context = _any_word(data.get('context'))
        # "Loro Piana style" and "like Loro Piana" name somebody else's cloth.
        names = '|'.join(re.escape(brands.normalize(w)) for w in self.words)
        self._not = re.compile(rf'(?<!\w)(?:(?:{names}) (?:style|type|look|inspired|quality)|'
                               rf'(?:like|similar to|not) (?:{names}))(?!\w)')
        self._never = _any_word(data.get('not'))

    def named_in(self, normalized):
        """Whether text already passed through brands.normalize() names this producer."""
        if not self._named.search(normalized):
            return False
        rest = self._not.sub(' ', normalized)
        if self._never:
            rest = self._never.sub(' ', rest)
        return bool(self._named.search(rest)) and (self._context is None or bool(self._context.search(rest)))

    def like(self):
        """SQL LIKE patterns no wider than needed to find every text named_in() could accept."""
        return ['%' + '%'.join(w for w in brands.normalize(words).split() if w != 'and') + '%' for words in self.words]


class Config:
    def __init__(self, data):
        self.producers = [Producer(p) for p in data['producers']]
        self.by_id = {p.id: p for p in self.producers}
        self.groups, self.levels = data['groups'], data['levels']
        self.rates = {k: v for k, v in data['rough_nok'].items() if not k.startswith('_')}
        self.excluded = _any_word(data.get('exclude_words'))

    def excludes(self, title):
        text = brands.normalize(title)
        return bool((self.excluded and self.excluded.search(text)) or _DRESS.search(text)
                    or (_WOMENS_UK.search(text) and kind_of(title) == 'knitwear'))

    def rough_value(self, price, currency):
        """Price in very rough kroner, for sorting only. None when the price or currency is unknown."""
        rate = self.rates.get(currency)
        return price * rate if price is not None and rate else None


def load(path=CONFIG):
    return Config(json.loads(Path(path).read_text(encoding='utf-8')))


def kind_of(title):
    text = brands.normalize(title)
    for kind, words in _KIND_WORDS:
        if words.search(text):
            return kind
    return 'jacket' if _PLAIN_JACKET.search(text) else 'other'


def _shown(status, notes):
    if status == 'rejected':
        return (notes or '').startswith(SIZE_REJECTIONS)
    return status != 'purchased'


def signature(conn):
    """Changes when listings or seller texts are added, so names() has something new to read."""
    return tuple(conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                 for table in ('listings', 'listing_triage', 'listing_analysis'))


def names(conn, config):
    """{item ID: {producer ID: 'title' or 'text'}} for every stored listing that names a producer, by where the
    name was read. The slow part of find(): it goes through every title and seller text."""
    likes = [pattern for producer in config.producers for pattern in producer.like()]
    found = {}

    def scan(rows, where):
        for item_id, text in rows:
            normalized = brands.normalize(text)
            named_here = [p.id for p in config.producers if p.named_in(normalized)]
            if not named_here or (where == TEXT and len(named_here) >= NAME_DROPPING):
                continue
            for producer_id in named_here:
                found.setdefault(item_id, {}).setdefault(producer_id, where)

    def named(column):
        return '(' + ' OR '.join([f'{column} LIKE ?'] * len(likes)) + ')'

    scan(conn.execute(f'SELECT item_id, title FROM listings WHERE {named("title")}', likes), TITLE)
    for table in ('listing_triage', 'listing_analysis'):
        scan(conn.execute(f'SELECT item_id, listing_text FROM {table} WHERE {named("listing_text")}', likes), TEXT)
    return found


def find(conn, config, found=None):
    """The listings in `found` (default names()) worth showing: a list of dicts with the listing's fields, 'kind'
    and 'producers'. Reads the database only."""
    found = names(conn, config) if found is None else found
    listings = []
    ids = list(found)
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        for row in conn.execute(f'''SELECT l.item_id, l.title, l.url, l.image_url, l.price, l.currency, l.buying_options,
                l.current_bid, l.bid_count, l.item_country, l.first_seen, l.last_seen, COALESCE(r.status,'unreviewed'),
                COALESCE(r.notes,''), COALESCE(t.status,'')
                FROM listings l LEFT JOIN listing_reviews r ON r.item_id=l.item_id
                LEFT JOIN listing_triage t ON t.item_id=l.item_id
                WHERE l.item_id IN ({','.join('?' * len(part))})''', part):
            listing = dict(zip(('item_id', 'title', 'url', 'image_url', 'price', 'currency', 'buying_options',
                                'current_bid', 'bid_count', 'country', 'first_seen', 'last_seen', 'status', 'notes',
                                'text_check'), row))
            if listing['text_check'] == 'gone' or not _shown(listing['status'], listing['notes']):
                continue
            if config.excludes(listing['title']):
                continue
            listing['kind'] = kind_of(listing['title'])
            listing['producers'] = found[listing['item_id']]
            listings.append(listing)
    return listings


def select(listings, config, producers=(), kinds=(), order='price', seen_since='', title_only=False, wrong_size=None):
    """Filter and sort find()'s listings. Empty producers or kinds means all of them.

    wrong_size: title_size.rejecter() to leave out sizes clearly far from yours, or None to dream in every size.
    """
    chosen = []
    for listing in listings:
        named = {p: where for p, where in listing['producers'].items()
                 if (not producers or p in producers) and (not title_only or where == TITLE)}
        if not named or (kinds and listing['kind'] not in kinds) or listing['last_seen'] < seen_since:
            continue
        if wrong_size and (listing['status'] == 'rejected' or wrong_size(listing['title'], listing['kind'])):
            continue
        chosen.append({**listing, 'producers': named})
    chosen.sort(key=lambda x: x['first_seen'], reverse=True)
    if order == 'price':
        chosen.sort(key=lambda x: config.rough_value(x['price'], x['currency']) or 0, reverse=True)
    elif order == 'level':
        chosen.sort(key=lambda x: min((config.by_id[p].level, where != TITLE) for p, where in x['producers'].items()))
    return chosen


def query_for(producer, kind=None):
    words = KINDS[kind][2] if kind else None
    return f'{producer.search} {words}' if words else producer.search


def search(conn, access_token, config, producers, kind=None, limit=50):
    """Ask eBay for listings that ship to your country, one call per producer, and store those whose title names the
    producer. Returns counts, with 'errors' (messages) and 'stopped' when eBay's daily limit was reached."""
    counts = {'returned': 0, 'new': 0, 'seen': 0, 'left_out': 0, 'calls': 0, 'errors': [], 'stopped': False}
    country = watcher._ship_to_country()
    for producer_id in producers:
        producer = config.by_id[producer_id]
        counts['calls'] += 1
        try:
            for item in watcher.fetch(query_for(producer, kind), access_token, limit, category=MENS_CATEGORY):
                counts['returned'] += 1
                title = item.get('title') or ''
                if (not producer.named_in(brands.normalize(title)) or config.excludes(title)
                        or brands.excluded_brand(title, item.get('brand'))):
                    counts['left_out'] += 1
                    continue
                outcome = watcher.ingest(conn, item, TARGET, country if country in ('NO', 'SE') else None,
                                         skip_rejected=True)
                if outcome == 'new':
                    counts['new'] += 1
                elif outcome in ('skipped', 'rejected_before'):
                    counts['left_out'] += 1
                else:
                    counts['seen'] += 1
        except watcher.EbayQuotaSpent:
            counts['stopped'] = True
        except watcher.requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 429:
                counts['stopped'] = True
            else:
                counts['errors'].append(f'{producer.name}: {exc}')
        except watcher.requests.RequestException as exc:
            counts['errors'].append(f'{producer.name}: {exc}')
        conn.commit()
        if counts['stopped']:
            break
    return counts


def save(conn, item_id):
    """Star a listing. Your own notes are kept; an automatic wrong-size note is dropped with the rejection."""
    row = conn.execute('SELECT notes FROM listing_reviews WHERE item_id=?', (item_id,)).fetchone()
    notes = (row[0] or '') if row else ''
    if notes.startswith(SIZE_REJECTIONS):
        notes = ''
    conn.execute('''INSERT INTO listing_reviews(item_id,status,notes) VALUES(?,'saved',?)
        ON CONFLICT(item_id) DO UPDATE SET status='saved', notes=excluded.notes''', (item_id, notes))
    conn.commit()
