"""Offline tests for required title words per wardrobe target (require_title_words, used by the pea coat target).

eBay's search also matches the seller's item details ("Style: Pea Coat"), so a pea coat search brought back a
Fox Brothers overcoat. Synthetic plan and listings only: no keys, network or real database."""
import json

import pytest

import garment_route
import peacoat
import search_prefilter
import tradera
import watcher

PC001 = {**peacoat.TARGET, 'enabled': True}
ITEMS = [PC001,
         {'id': 'W001', 'category': 'Outerwear', 'name': 'Navy overcoat', 'enabled': True, 'search_terms': ['x']},
         {'id': 'W002', 'category': 'Outerwear', 'name': 'Duffle coat', 'enabled': False, 'search_terms': ['x']},
         {'id': 'W004', 'category': 'Outerwear', 'name': 'Trench coat', 'enabled': True, 'search_terms': ['x']},
         {'id': 'W050', 'category': 'Tailoring', 'name': 'Sport coat', 'enabled': True, 'search_terms': ['x']}]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    monkeypatch.setattr(watcher, 'catalog', lambda: ITEMS)
    monkeypatch.setattr(watcher, 'swedish_pickup', lambda: False)
    with watcher.connect() as c:
        yield c


def add(conn, item_id, title, *targets, review=None):
    conn.execute('''INSERT INTO listings(item_id,title,url,image_url,seller,price,currency,first_seen,last_seen)
        VALUES(?,?,?,?,?,?,?,?,?)''', (item_id, title, 'https://www.ebay.co.uk/itm/1', '', 's', 10.0, 'GBP',
                                       '2026-12-01', '2026-12-01'))
    for target in targets:
        conn.execute('INSERT INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, target))
    if review:
        conn.execute("INSERT INTO listing_reviews(item_id,status,notes) VALUES(?,?,'')", (item_id, review))
    conn.commit()


def test_titles_must_say_what_the_garment_is():
    for title in ('Schott 740N Navy Melton Wool Mens 44', 'Vintage US Navy PEACOAT 40R', 'Navy P-Coat wool L',
                  'Wool Reefer Jacket Navy', 'Cabanjacka herr ull 52', 'Sjömansjacka marinblå',
                  'MENS DOUBLE BREASTED NAVY MARINE PEA BLACK WOOL COAT', 'Pea Jacket navy 42'):
        assert search_prefilter.target_accepts(title, PC001), title
    for title in ('Vintage Fox Brothers & Co Ltd Wool Mens Navy Blue Jacket One Size (L-XL)',
                  'Bogart Navy Fleece Jacket Peam Mens', 'Cabana stripe wool coat', None):
        assert not search_prefilter.target_accepts(title, PC001), title  # whole words only


def test_targets_without_the_list_accept_everything():
    assert search_prefilter.target_accepts('Fox Brothers navy wool coat', {'id': 'W001'})
    assert search_prefilter.target_accepts('anything', {'id': 'W001', 'require_title_words': [' ', '']})
    assert search_prefilter.target_accepts('anything', None)


def test_another_coat_target_is_found_from_the_title():
    kinds = garment_route.kinds(ITEMS)
    assert garment_route.coat_target('Crombie navy wool overcoat M', kinds, exclude='PC001') == 'W001'
    assert garment_route.coat_target('Burberry trench coat 50', kinds, exclude='PC001') == 'W004'
    assert garment_route.coat_target('Gloverall duffle coat', kinds, exclude='PC001') is None  # W002 is paused
    assert garment_route.coat_target('Fox Brothers navy wool coat', kinds, exclude='PC001') is None
    assert garment_route.coat_target('Crombie overcoat', kinds, exclude='W001') is None


def test_searches_leave_out_or_move_other_coats(conn, monkeypatch):
    found = [{'itemId': 'v1|1|0', 'title': 'Vintage Royal Navy Pea Coat Melton 42'},
             {'itemId': 'v1|2|0', 'title': 'Vintage Fox Brothers Wool Mens Navy Blue Jacket L-XL'},
             {'itemId': 'v1|3|0', 'title': 'Crombie navy wool overcoat 42R'}]
    monkeypatch.setattr(watcher, 'fetch', lambda *a, **k: iter(found))
    stats, prefilter = watcher.search_ebay(conn, 'token', [PC001], country='NO', max_queries=1)
    assert prefilter['not_this_target'] == 1 and stats['new'] == 2 and stats['moved'] == 1
    assert dict(conn.execute('SELECT item_id, wardrobe_id FROM matches')) == {'v1|1|0': 'PC001', 'v1|3|0': 'W001'}

    monkeypatch.setattr(tradera, 'search', lambda query, category, limit: iter([
        {'id': 11, 'shortDescription': 'Caban herr ull 52', 'itemType': 'PureBuyItNow', 'buyItNowPrice': 400,
         'itemUrl': 'https://www.tradera.com/item/1/11/x'},
        {'id': 12, 'shortDescription': 'Ullrock herr marinblå', 'itemType': 'PureBuyItNow', 'buyItNowPrice': 300,
         'itemUrl': 'https://www.tradera.com/item/1/12/x'},
        {'id': 13, 'shortDescription': 'Dubbelknäppt ulljacka herr', 'itemType': 'PureBuyItNow',
         'buyItNowPrice': 300, 'itemUrl': 'https://www.tradera.com/item/1/13/x'}]))
    stats = watcher.search_tradera(conn, [PC001], 40, {}, max_queries=1)
    assert stats['not_this_target'] == 1 and stats['new'] == 2 and stats['moved'] == 1
    matches = dict(conn.execute("SELECT item_id, wardrobe_id FROM matches WHERE item_id LIKE 'tradera:%'"))
    assert matches == {'tradera:11': 'PC001', 'tradera:12': 'W001'}


def test_stored_listings_are_sorted_out_the_same_way(conn):
    add(conn, 'pea', 'Vintage US Navy Peacoat 40R', 'PC001')
    add(conn, 'fox', 'Vintage Fox Brothers Wool Mens Navy Blue Jacket', 'PC001')
    add(conn, 'over', 'Crombie navy wool overcoat 42R', 'PC001')
    add(conn, 'both', 'Navy wool double breasted coat', 'PC001', 'W050')
    add(conn, 'saved', 'Navy wool coat 44', 'PC001', review='saved')
    add(conn, 'tweed', 'Harris Tweed sport coat 44R', 'W050')
    assert watcher.reject_off_target(conn) == {'moved': 1, 'rejected': 1}
    matches = sorted(conn.execute('SELECT item_id, wardrobe_id FROM matches'))
    assert matches == [('both', 'W050'), ('fox', 'PC001'), ('over', 'W001'), ('pea', 'PC001'),
                       ('saved', 'PC001'), ('tweed', 'W050')]
    reviews = dict(conn.execute('SELECT item_id, status FROM listing_reviews'))
    assert reviews == {'fox': 'rejected', 'saved': 'saved'}  # your own review is kept
    note = conn.execute("SELECT notes FROM listing_reviews WHERE item_id='fox'").fetchone()[0]
    assert 'pea coat' in note
    assert watcher.reject_off_target(conn) == {'moved': 0, 'rejected': 0}  # runs every time; nothing left to do


def test_running_peacoat_again_adds_the_words_to_an_installed_target(tmp_path):
    path = tmp_path / 'wardrobe.json'
    old = {key: value for key, value in peacoat.TARGET.items() if key != 'require_title_words'}  # as installed earlier
    path.write_text(json.dumps({'title': 'Plan', 'items': [old]}), encoding='utf-8')
    assert 'required title words' in peacoat.update(path)
    pc = json.loads(path.read_text(encoding='utf-8'))['items'][0]
    assert pc['require_title_words'] == peacoat.TARGET['require_title_words']
    pc['require_title_words'] = ['pea coat', 'my own word']
    path.write_text(json.dumps({'title': 'Plan', 'items': [pc]}), encoding='utf-8')
    assert peacoat.update(path) == 'PC001 already up to date; unchanged'  # your own list is kept
    assert json.loads(path.read_text(encoding='utf-8'))['items'][0]['require_title_words'] == ['pea coat', 'my own word']
