"""Offline tests for saving eBay calls: wrong sizes set aside before any call, rejected listings never read or
stored again, and the run's budget shared between searching and reading. Synthetic body measurements and
listings only: no keys, network or real database."""
from unittest.mock import patch

import pytest

import body
import style
import title_size
import triage
import watcher

BODY = {'chest': 100.0, 'trouser_waist': 86.0}   # synthetic: letters M/L, jackets 38/40 in, trousers 32/34 in
TARGETS = {'knitwear': {'pit_to_pit': (50.0, 53.0), 'length': (66.0, 70.0)}}
ITEMS = [{'id': 'K', 'category': 'Knitwear', 'name': 'Jumpers', 'enabled': True},
         {'id': 'J', 'category': 'Tailoring', 'name': 'Sport coats', 'enabled': True},
         {'id': 'T', 'category': 'Trousers', 'name': 'Flannel trousers', 'enabled': True}]
KIND = {'K': 'knitwear', 'J': 'jacket', 'T': 'trousers'}


@pytest.fixture
def reject():
    return title_size.rejecter(BODY)


# --- reading a clearly wrong size ------------------------------------------------------------------

@pytest.mark.parametrize('title, kind', [
    ('Pringle lambswool jumper størrelse extra small', 'knitwear'),
    ('Lyle & Scott jumper XS', 'knitwear'),
    ('Shetland jumper XXL', 'knitwear'),
    ('Shetland jumper Size: Extra Extra Large', 'knitwear'),
    ('Harris Tweed jacket 46R', 'jacket'),
    ('Harris Tweed jacket 34 long', 'jacket'),
    ('Kavaj stl 58', 'jacket'),
    ('Flannel trousers W40 L32', 'trousers'),
    ('Flannel trousers 28x30', 'trousers'),
])
def test_clearly_wrong_sizes_are_read(reject, title, kind):
    assert reject(title, kind)


@pytest.mark.parametrize('title, kind', [
    ('Shetland jumper L', 'knitwear'),                    # yours
    ('Shetland jumper XL', 'knitwear'),                   # one step off: vintage runs small, kept
    ('Small check Shetland jumper', 'knitwear'),          # "small" is not a size here
    ('Large cable jumper', 'knitwear'),
    ('Jumper size S fits M', 'knitwear'),                 # one size near yours keeps it
    ('Mens S/S polo shirt M&S', 'shirt'),                 # S/S is short sleeves, M&S a shop
    ("Men's 1940s Harris Tweed jacket", 'jacket'),        # an era, not 40 short
    ('Harris Tweed jacket 42R', 'jacket'),                # within the gap
    ('Harris Tweed jacket 30 inch length', 'jacket'),     # a length, not a chest
    ('Flannel trousers waist 42 cm', 'trousers'),         # a flat cm width, not a label
    ('Flannel trousers W36', 'trousers'),                 # within the gap
    ('Harris Tweed jacket', 'jacket'),                    # no size: unknown is kept
    ('Harris Tweed jacket XS', 'trousers'),               # letters are not read for trousers
])
def test_unclear_or_near_sizes_are_kept(reject, title, kind):
    assert reject(title, kind) is None


def test_without_body_measurements_or_when_switched_off_nothing_is_rejected():
    assert title_size.rejecter({})('Jumper XS', 'knitwear') is None
    off = title_size.rejecter(BODY, {'size_reject': {'enabled': False}})
    assert off('Jumper XS', 'knitwear') is None


def test_gaps_can_be_widened_in_search_filters():
    wide = title_size.rejecter(BODY, {'size_reject': {'letter_gap': 3, 'inch_gap': 8}})
    assert wide('Jumper XXL', 'knitwear') is None and wide('Jumper XS', 'knitwear') is None
    assert wide('Jumper XXS', 'knitwear')
    assert wide('Flannel trousers W40', 'trousers') is None


def test_size_fields_from_item_specifics():
    text = 'Item specifics:\nBrand: Pringle\nSize: XS\nSize Type: Regular\nColour: Navy\n\nDescription:\nlovely'
    assert title_size.size_field_text(text) == 'size XS size Regular'
    assert title_size.size_field_text('Description:\nno fields') == ''


# --- the database ----------------------------------------------------------------------------------

@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    monkeypatch.setattr(watcher, 'catalog', lambda: ITEMS)
    monkeypatch.setattr(watcher.search_prefilter, 'load_config', lambda *a: {'enabled': False})
    monkeypatch.setattr(style, 'PREFERENCES', tmp_path / 'style_preferences.json')
    monkeypatch.setitem(watcher.EBAY_CALLS, 'used', 0)
    monkeypatch.setitem(watcher.EBAY_CALLS, 'max', 0)
    monkeypatch.setitem(watcher.EBAY_CALLS, 'search_used', 0)
    monkeypatch.setitem(watcher.EBAY_CALLS, 'search_max', 0)
    with watcher.connect() as c:
        for kind, ranges in TARGETS.items():
            for name, (low, high) in ranges.items():
                c.execute('INSERT INTO fit_targets VALUES(?,?,?,?)', (kind, name, low, high))
        c.commit()
        yield c


def add(conn, item_id, title, target, first_seen='2026-12-01T00:00:00+00:00'):
    conn.execute('''INSERT INTO listings(item_id,title,url,image_url,seller,price,currency,first_seen,last_seen)
        VALUES(?,?,?,?,?,?,?,?,?)''', (item_id, title, 'https://www.ebay.co.uk/itm/1', '', 's', 10.0, 'GBP',
                                       first_seen, first_seen))
    conn.execute('INSERT INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, target))
    conn.commit()


def review(conn, item_id):
    row = conn.execute('SELECT status, notes FROM listing_reviews WHERE item_id=?', (item_id,)).fetchone()
    return row and row[0]


def test_stored_backlog_with_a_wrong_title_size_is_set_aside_once(conn, reject):
    add(conn, 'v1|1|0', 'Lyle & Scott jumper XS', 'K')
    add(conn, 'v1|2|0', 'Lyle & Scott jumper L', 'K')
    add(conn, 'v1|3|0', 'Pringle jumper XS', 'K')           # you saved it yourself
    add(conn, 'v1|4|0', 'Pringle jumper extra small', 'K')  # already measured: the numbers speak, not the label
    conn.execute("INSERT INTO listing_reviews VALUES('v1|3|0','saved','')")
    conn.execute("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,
        verification_status) VALUES('v1|4|0','pit_to_pit',52,52,'cm',1,'text','high','seller_unverified')""")
    assert watcher.reject_wrong_size(conn, reject) == 1
    assert review(conn, 'v1|1|0') == 'rejected' and review(conn, 'v1|2|0') is None
    assert review(conn, 'v1|3|0') == 'saved' and review(conn, 'v1|4|0') is None
    assert 'uten oppslag' in conn.execute("SELECT notes FROM listing_reviews WHERE item_id='v1|1|0'").fetchone()[0]
    assert 'v1|1|0' not in [j[0] for j in watcher.pending_triage(conn, 10)]   # no call is spent on it
    assert watcher.reject_wrong_size(conn, reject) == 0                     # and it is not counted again
    assert watcher.reject_wrong_size(conn, None) == 0


def test_a_rejected_listing_found_again_is_not_stored_or_matched(conn):
    add(conn, 'v1|1|0', 'Jumper', 'K')
    conn.execute("INSERT INTO listing_reviews VALUES('v1|1|0','rejected','Feil størrelse')")
    item = {'itemId': 'v1|1|0', 'title': 'Jumper, price cut', 'price': {'value': '5', 'currency': 'GBP'}}
    assert watcher.ingest(conn, item, 'J', skip_rejected=True) == 'rejected_before'
    assert conn.execute("SELECT title FROM listings WHERE item_id='v1|1|0'").fetchone()[0] == 'Jumper'
    assert conn.execute("SELECT wardrobe_id FROM matches WHERE item_id='v1|1|0'").fetchall() == [('K',)]
    assert watcher.ingest(conn, item, 'K') == 'price_changed'   # adding it by hand in the app still works


def test_search_leaves_wrong_sizes_and_rejected_listings_out(conn, reject, monkeypatch):
    conn.execute("INSERT INTO listing_reviews VALUES('v1|9|0','rejected','')")
    found = [{'itemId': 'v1|1|0', 'title': 'Shetland jumper XS'}, {'itemId': 'v1|2|0', 'title': 'Shetland jumper L'},
             {'itemId': 'v1|9|0', 'title': 'Shetland jumper'}]
    monkeypatch.setattr(watcher, 'fetch', lambda *a, **k: iter(found))
    item = {**ITEMS[0], 'search_terms': ['shetland jumper'], 'owned_quantity': 0, 'target_quantity': 1}
    stats, pre = watcher.search_ebay(conn, 'token', [item], size_reject=reject)
    assert pre['wrong_size'] == 1 and stats['new'] == 1 and stats['rejected_before'] == 1
    assert [r[0] for r in conn.execute('SELECT item_id FROM listings')] == ['v1|2|0']


def full_listing(text, aspects=()):
    return {'description': text, 'image': {'imageUrl': 'https://i.ebayimg.com/images/g/x/s-l500.jpg'},
            'localizedAspects': [{'name': n, 'value': v} for n, v in aspects]}


def test_text_check_sets_aside_wrong_size_fields_and_hard_misses_for_good(conn, reject):
    add(conn, 'v1|1|0', 'Shetland jumper', 'K')    # Size: XS, no measurements -> set aside
    add(conn, 'v1|2|0', 'Shetland jumper', 'K')    # pit to pit 15 in = 38 cm: far too small -> set aside
    add(conn, 'v1|3|0', 'Shetland jumper', 'K')    # Size: XS but measures right: the numbers win
    add(conn, 'v1|4|0', 'Shetland jumper', 'K')    # just outside (alterable / tape tolerance): kept
    add(conn, 'v1|5|0', 'Shetland jumper', 'K')    # far too small but you saved it: kept
    conn.execute("INSERT INTO listing_reviews VALUES('v1|5|0','saved','')")
    pages = {'v1|1|0': full_listing('', [('Size', 'XS')]),
             'v1|2|0': full_listing('Pit to pit: 15 in'),
             'v1|3|0': full_listing('Pit to pit: 20.5 in', [('Size', 'XS')]),
             'v1|4|0': full_listing('Pit to pit: 49 cm'),
             'v1|5|0': full_listing('Pit to pit: 15 in')}
    with patch.object(watcher, 'get_item', side_effect=lambda item_id, token: pages[item_id]):
        stats = watcher.triage_pending(conn, 'token', 10, workers=1, size_reject=reject, reject_misses=True)
    assert (stats['rejected_size'], stats['rejected_miss'], stats['checked']) == (1, 1, 5)
    assert [review(conn, f'v1|{n}|0') for n in range(1, 6)] == ['rejected', 'rejected', None, None, 'saved']
    # Never read again: not in the text check, the analysis queue or a later search.
    assert watcher.pending_triage(conn, 10) == []
    assert {j[0] for j in watcher.pending_analysis(conn, 10, include_text_no=True)} == {'v1|3|0', 'v1|4|0', 'v1|5|0'}
    assert watcher.ingest(conn, {'itemId': 'v1|2|0', 'title': 'x'}, 'K', skip_rejected=True) == 'rejected_before'


def test_without_the_switches_the_text_check_rejects_nothing(conn):
    add(conn, 'v1|1|0', 'Shetland jumper', 'K')
    with patch.object(watcher, 'get_item', return_value=full_listing('Pit to pit: 15 in', [('Size', 'XS')])):
        stats = watcher.triage_pending(conn, 'token', 10, workers=1)
    assert stats['rejected_miss'] == stats['rejected_size'] == 0 and review(conn, 'v1|1|0') is None


def test_hard_miss_needs_an_explicit_high_confidence_number():
    rows = triage.readings_from_text('Pit to pit: 15 in', 'knitwear')
    assert triage.hard_miss('knitwear', rows, TARGETS) == 'pit_to_pit 38.1 cm'
    assert triage.hard_miss('knitwear', [{**rows[0], 'confidence': 'low'}], TARGETS) is None
    assert triage.hard_miss('knitwear', triage.readings_from_text('Pit to pit: 52 cm', 'knitwear'), TARGETS) is None
    assert triage.hard_miss('knitwear', rows, {}) is None   # no range set: nothing to miss


# --- sharing the eBay budget -----------------------------------------------------------------------

def test_the_search_stops_at_its_share_and_leaves_the_rest_for_reading(conn, monkeypatch):
    monkeypatch.setitem(watcher.EBAY_CALLS, 'max', 100)
    assert watcher.set_search_share(0.3) == 30
    for _ in range(30):
        watcher._count_ebay_call(search=True)
    with pytest.raises(watcher.EbayQuotaSpent, match='search-share'):
        watcher._count_ebay_call(search=True)
    watcher._count_ebay_call(enforce=False)   # reading a listing still goes through
    assert watcher.ebay_calls_left() == 69
    assert watcher.set_search_share(1) == 0   # 1 means no cap


def test_search_share_without_a_budget_is_no_cap(conn):
    assert watcher.set_search_share(0.3) == 0


@pytest.mark.parametrize('requested, left, reserve, expected', [
    (None, None, 0, watcher.TEXT_CHECK_DEFAULT),   # no budget: as before
    (200, None, 0, 200),
    (None, 3150, 60, 3090),                        # the rest of the budget, keeping the DeepSeek checks
    (500, 3150, 60, 500),                          # what you asked for
    (5000, 3150, 60, 3150),                        # never more than the budget leaves
    (None, 40, 60, 0),
])
def test_text_check_limit(requested, left, reserve, expected):
    assert watcher.text_check_limit(requested, left, reserve) == expected


def test_backlog_is_read_before_this_runs_new_listings(conn):
    body.save(conn, BODY)
    add(conn, 'v1|1|0', 'Shetland jumper L', 'K', '2026-12-19T10:00:00+00:00')   # new this run, your size
    add(conn, 'v1|2|0', 'Shetland jumper', 'K', '2026-12-10T00:00:00+00:00')     # backlog, no size
    add(conn, 'v1|3|0', 'Shetland jumper L', 'K', '2026-12-05T00:00:00+00:00')   # backlog, your size
    order = {}
    jobs = watcher.pending_triage(conn, 10, order_counts=order, backlog_before='2026-12-19T09:00:00+00:00')
    assert [j[0] for j in jobs] == ['v1|3|0', 'v1|2|0', 'v1|1|0']
    assert list(order) == ['backlog: your size, elsewhere', 'backlog: no size in the title, elsewhere',
                           'new: your size, elsewhere']
    assert [j[0] for j in watcher.pending_triage(conn, 10)][0] == 'v1|1|0'   # without it: newest first, as before


# --- Short and stout sizes are read as yours, never as far ---------------------------------------------
_STOUT = {'chest': 121.0, 'trouser_waist': 112.0}  # synthetic: EU 60/62, untersetzt 29/30/31


def test_untersetzt_and_d_sizes_read_as_yours():
    read = title_size.reader(_STOUT)
    assert read('Cord Sakko Herren Gr. 30 braun', 'jacket') == 'yours'
    assert read('Tweed Sakko 31 untersetzt', 'jacket') == 'yours'
    assert read('Manchesterkavaj D120 brun', 'jacket') == 'yours'
    assert read('Sakko Gr. 25 untersetzt', 'jacket') == 'other'
    assert read('Cordhose Gr. 29', 'trousers') != 'yours'


def test_untersetzt_size_is_never_rejected_as_far():
    reject = title_size.rejecter(_STOUT)
    assert reject('Sakko Gr. 30 untersetzt size S', 'jacket') is None
    assert reject('Cord Sakko Gr. 30', 'jacket') is None
