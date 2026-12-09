"""Offline tests for the text-first sieve before DeepSeek (triage.py and its use in watcher.py).
Synthetic listings only: no keys, network or real database."""
from unittest.mock import Mock, patch

import pytest
import requests

import brands
import style
import triage
import watcher

TARGETS = {'knitwear': {'pit_to_pit': (59.0, 62.0), 'length': (68.0, 72.0)},
           'jacket': {'pit_to_pit': (60.0, 62.0)}}
ITEMS = [{'id': 'K', 'category': 'Knitwear', 'name': 'Jumpers', 'enabled': True},
         {'id': 'J', 'category': 'Tailoring', 'name': 'Sport coats', 'enabled': True}]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    monkeypatch.setattr(watcher, 'catalog', lambda: ITEMS)
    monkeypatch.setattr(watcher.search_prefilter, 'load_config', lambda *a: {'enabled': False})
    monkeypatch.setattr(style, 'PREFERENCES', tmp_path / 'style_preferences.json')  # the defaults, not your own list
    with watcher.connect() as c:
        for kind, ranges in TARGETS.items():
            for name, (low, high) in ranges.items():
                c.execute('INSERT INTO fit_targets VALUES(?,?,?,?)', (kind, name, low, high))
        c.commit()
        yield c


def add(conn, item_id, title, target, first_seen='2026-12-01', readings=()):
    conn.execute('''INSERT INTO listings(item_id,title,url,image_url,seller,price,currency,first_seen,last_seen)
        VALUES(?,?,?,?,?,?,?,?,?)''', (item_id, title, 'https://www.ebay.co.uk/itm/1', 'https://i.ebayimg.com/images/g/a/s-l225.jpg',
                                       's', 10.0, 'GBP', first_seen, first_seen))
    conn.execute('INSERT INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, target))
    for name, value, status in readings:
        conn.execute("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,
            verification_status) VALUES(?,?,?,?,?,1,'text','high',?)""", (item_id, name, value, value, 'cm', status))
    conn.commit()


def seller(*pairs):
    return [(name, value, 'seller_unverified') for name, value in pairs]


# --- reading and judging ------------------------------------------------------------------------

def test_readings_use_the_garment_types_own_names():
    text = 'Pit to pit: 24 in\nLength: 27 in\nWaist: 22 in'
    knit = {r['name']: r for r in triage.readings_from_text(text, 'knitwear')}
    jacket = {r['name']: r for r in triage.readings_from_text(text, 'jacket')}
    assert set(knit) == {'pit_to_pit', 'length'} and knit['length']['value_cm'] == 68.6
    assert set(jacket) == {'pit_to_pit', 'back_length'}
    assert knit['pit_to_pit']['raw_value'] == 24 and knit['pit_to_pit']['raw_unit'] == 'in'
    assert knit['pit_to_pit']['source'] == 'text' and 'tekstsjekk' in knit['pit_to_pit']['note']


def test_implausible_values_are_marked_low_and_never_make_a_no():
    readings = triage.readings_from_text('Length: 45 cm', 'jacket')  # a jacket 45 cm long is a misreading
    assert readings[0]['confidence'] == 'low'
    rows = [(r['name'], r['value_cm'], r['confidence'], 'seller_unverified') for r in readings]
    assert triage.verdict('jacket', rows, TARGETS)[0] == triage.MAYBE


@pytest.mark.parametrize('rows, expected', [
    ([('pit_to_pit', 61, 'high', 'seller_unverified'), ('length', 70, 'high', 'seller_unverified')], triage.YES),
    ([('pit_to_pit', 61, 'high', 'seller_unverified')], triage.MAYBE),                          # length not stated
    ([('pit_to_pit', 54, 'high', 'seller_unverified'), ('length', 70, 'high', 'seller_unverified')], triage.NO),
    ([('pit_to_pit', 54, 'high', 'provisional')], triage.MAYBE),                                # photo guess: never a no
    ([('pit_to_pit', 54, 'low', 'seller_unverified')], triage.MAYBE),                           # uncertain: never a no
    ([], triage.MAYBE),
])
def test_verdict(rows, expected):
    assert triage.verdict('knitwear', rows, TARGETS)[0] == expected


@pytest.mark.parametrize('title, label', [
    ('Vintage Chaps Navy Hopsack 43R Blazer', '43'), ('Harris Tweed, 54, kavaj', '54'), ("Men's Pringle jumper XL", 'XL'),
    ("Men's grey cardigan", None), ('1970s blazer 100% wool £45', None), ('Pringle Large green', 'L'),
    ('44 L tweed', '44'), ('Size 46" chest', '46'), ('Price 54.50 blazer', None), ('X-Large jumper', 'XL'),
])
def test_size_label(title, label):
    assert triage.size_label(title) == label


def test_learned_size_rates_order_unknown_listings(conn):
    for n in range(4):
        add(conn, f'v1|46{n}|0', f'Tweed blazer 46R no{n}', 'J', readings=seller(('pit_to_pit', 61)))
        add(conn, f'v1|38{n}|0', f'Tweed blazer 38R no{n}', 'J', readings=seller(('pit_to_pit', 51)))
    types = watcher.garment_types(conn, ITEMS)
    rates = triage.learn_size_rates(conn, types, TARGETS)
    assert rates[('jacket', 'ebay', '46')] == (4, 4) and rates[('jacket', 'ebay', '38')] == (0, 4)
    high = triage.size_score(rates, 'jacket', 'v1|1|0', 'Blazer 46 Regular')
    low = triage.size_score(rates, 'jacket', 'v1|2|0', 'Blazer 38')
    unknown = triage.size_score(rates, 'jacket', 'v1|3|0', 'Blazer')
    assert high > unknown > low
    # Tradera sizes are EU sizes: learned separately, so an eBay 46 says nothing about a Tradera 46.
    assert triage.size_score(rates, 'jacket', 'tradera:9', 'Kavaj 46') == pytest.approx(
        triage.size_score(rates, 'jacket', 'tradera:9', 'Kavaj'))


def test_interleave_takes_each_group_in_turn():
    rows = ['a1', 'a2', 'a3', 'b1', 'c1', 'c2']
    assert triage.interleave(rows, lambda r: r[0]) == ['a1', 'b1', 'c1', 'a2', 'c2', 'a3']


# --- the analysis queue -------------------------------------------------------------------------

def test_queue_yes_first_then_maybe_by_evidence_and_size_misses_left_out(conn):
    add(conn, 'v1|1|0', 'Jumper XL', 'K', '2026-12-05')                                              # maybe, nothing known
    add(conn, 'v1|2|0', 'Jumper M', 'K', '2026-12-06', seller(('pit_to_pit', 52)))                  # no
    add(conn, 'v1|3|0', 'Jumper', 'K', '2026-12-01', seller(('pit_to_pit', 60), ('length', 70)))    # yes, oldest
    add(conn, 'v1|4|0', 'Jumper', 'K', '2026-12-04', seller(('pit_to_pit', 61)))                    # maybe, some evidence
    add(conn, 'v1|5|0', 'Blazer 46R', 'J', '2026-12-02')                                            # maybe, other target
    conn.execute("INSERT INTO listing_triage(item_id,status,checked_at) VALUES('v1|6|0','gone','t')")
    add(conn, 'v1|6|0', 'Jumper', 'K', '2026-12-07')                                                # sold: never sent
    skipped = {}
    order = [job[0] for job in watcher.pending_analysis(conn, 10, skipped=skipped)]
    assert order[0] == 'v1|3|0'
    assert order[1:] == ['v1|4|0', 'v1|5|0', 'v1|1|0']  # partial evidence first, targets taken in turn
    assert skipped == {'text_no': 1, 'gone': 1, 'loud': 0, 'preferred': 0}
    with_no = [job[0] for job in watcher.pending_analysis(conn, 10, include_text_no=True)]
    assert with_no[-1] == 'v1|2|0' and 'v1|6|0' not in with_no
    assert [job[0] for job in watcher.pending_analysis(conn, 2)] == ['v1|3|0', 'v1|4|0']


def test_a_no_is_not_rejected_and_a_checked_measurement_wins(conn):
    add(conn, 'v1|2|0', 'Jumper M', 'K', readings=seller(('pit_to_pit', 52)))
    assert watcher.pending_analysis(conn, 10) == []
    assert conn.execute('SELECT COUNT(*) FROM listing_reviews').fetchone()[0] == 0
    # You measured it yourself and it fits after all: it is a yes, whatever the seller wrote.
    conn.execute("UPDATE listing_measurements SET value_cm=61, verification_status='human_verified' WHERE item_id='v1|2|0'")
    assert [job[0] for job in watcher.pending_analysis(conn, 10)] == ['v1|2|0']


# --- the text check -----------------------------------------------------------------------------

def full_listing(text, photo='https://i.ebayimg.com/images/g/full/s-l500.jpg'):
    return {'description': text, 'image': {'imageUrl': photo}, 'localizedAspects': []}


def http_error(code):
    response = Mock(status_code=code)
    return requests.HTTPError(response=response)


def test_text_check_stores_seller_numbers_photos_and_status(conn):
    add(conn, 'v1|1|0', 'Jumper', 'K', '2026-12-05')
    add(conn, 'v1|2|0', 'Jumper', 'K', '2026-12-04')
    add(conn, 'v1|3|0', 'Jumper', 'K', '2026-12-03')
    add(conn, 'v1|4|0', 'Jumper', 'K', '2026-12-02')
    add(conn, 'v1|5|0', 'Primark jumper?', 'K', '2026-12-01')

    def fake_get_item(item_id, token):
        if item_id == 'v1|1|0':
            return full_listing('<p>Pit to pit: 24 in</p><p>Length: 27.5 in</p>')
        if item_id == 'v1|2|0':
            return full_listing('<p>Pit to pit: 21 in</p><p>Length: 27 in</p>')
        if item_id == 'v1|3|0':
            raise http_error(404)
        if item_id == 'v1|4|0':
            raise requests.ConnectionError('offline')
        return {**full_listing(''), 'localizedAspects': [{'name': 'Brand', 'value': 'Primark'}]}

    with patch.object(watcher, 'get_item', side_effect=fake_get_item), \
            patch.object(brands, 'excluded_brand', side_effect=lambda title, field: 'Primark' if field == 'Primark' else None), \
            patch.object(brands, 'brand_field', side_effect=lambda item: (item.get('localizedAspects') or [{}])[0].get('value')):
        stats = watcher.triage_pending(conn, 'token', limit=10, workers=2)
    assert (stats['yes'], stats['no'], stats['gone'], stats['failed'], stats['excluded_brand']) == (1, 1, 1, 1, 1)
    status = dict(conn.execute('SELECT item_id, status FROM listing_triage'))
    assert status == {'v1|1|0': 'ok', 'v1|2|0': 'ok', 'v1|3|0': 'gone'}  # the network error is tried again next run
    stored = conn.execute("""SELECT name, value_cm, source, verification_status FROM listing_measurements
        WHERE item_id='v1|1|0' ORDER BY name""").fetchall()
    assert stored == [('length', 69.8, 'text', 'seller_unverified'), ('pit_to_pit', 61.0, 'text', 'seller_unverified')]
    assert watcher.listing_photos(conn, 'v1|1|0') == ['https://i.ebayimg.com/images/g/full/s-l1600.jpg']
    assert conn.execute("SELECT status FROM listing_reviews WHERE item_id='v1|5|0'").fetchone()[0] == 'rejected'
    # Nothing is fetched twice, and the queue now knows: the yes first, the no and the sold one left out.
    assert [j[0] for j in watcher.pending_triage(conn, 10)] == ['v1|4|0']
    assert [j[0] for j in watcher.pending_analysis(conn, 10)] == ['v1|1|0', 'v1|4|0']


def test_text_check_never_overwrites_stored_values(conn):
    add(conn, 'v1|1|0', 'Jumper', 'K', readings=[('pit_to_pit', 60.0, 'human_verified')])
    with patch.object(watcher, 'get_item', return_value=full_listing('Pit to pit: 21 in')):
        watcher.triage_pending(conn, 'token', limit=10)
    assert conn.execute("SELECT value_cm, verification_status FROM listing_measurements WHERE item_id='v1|1|0'").fetchall() == \
        [(60.0, 'human_verified')]


def test_rate_limit_stops_the_text_check_without_marking_anything(conn):
    for n in range(3):
        add(conn, f'v1|{n}|0', 'Jumper', 'K')
    with patch.object(watcher, 'get_item', side_effect=http_error(429)):
        stats = watcher.triage_pending(conn, 'token', limit=10, workers=1)
    assert stats['checked'] == 0 and conn.execute('SELECT COUNT(*) FROM listing_triage').fetchone()[0] == 0


def test_text_check_skips_analysed_reviewed_and_title_excluded_listings(conn, monkeypatch):
    add(conn, 'v1|1|0', 'Jumper', 'K')
    add(conn, 'v1|2|0', 'Ladies jumper', 'K')
    add(conn, 'v1|3|0', 'Jumper', 'K')
    add(conn, 'manual:abc', 'Jumper', 'K')
    conn.execute("INSERT INTO listing_reviews VALUES('v1|3|0','rejected','')")
    monkeypatch.setattr(watcher.search_prefilter, 'load_config',
                        lambda *a: {'enabled': True, 'garment_types': {'knitwear': {'exclude_title_terms': ['ladies']}}})
    assert [j[0] for j in watcher.pending_triage(conn, 10)] == ['v1|1|0']
    assert watcher.pending_triage(conn, 0) == []
