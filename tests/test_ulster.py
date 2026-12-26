"""Offline tests for the opt-in ulster coat target (ulster.py). Synthetic plan and listings only."""
import json

import pytest

import garment_route
import group_priority
import measure
import search_prefilter
import tradera
import ulster
import watcher

UL001 = ulster.TARGET
ITEMS = [{'id': 'W001', 'category': 'Outerwear', 'name': 'Heavy overcoat', 'enabled': True, 'search_terms': ['x']},
         {'id': 'W005', 'category': 'Tailoring', 'name': 'Tweed sport coat', 'enabled': True, 'search_terms': ['x']},
         UL001]
KINDS = {'W001': 'coat', 'W002': 'coat', 'W004': 'coat', 'W005': 'jacket', 'W050': 'jacket'}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    monkeypatch.setattr(watcher, 'catalog', lambda: ITEMS)
    monkeypatch.setattr(watcher, 'swedish_pickup', lambda: False)
    with watcher.connect() as c:
        yield c


def add(conn, item_id, title, target, review=None):
    conn.execute('''INSERT INTO listings(item_id,title,url,image_url,seller,price,currency,first_seen,last_seen)
        VALUES(?,?,'https://www.ebay.co.uk/itm/1','','s',10.0,'GBP','2026-12-01','2026-12-01')''', (item_id, title))
    conn.execute('INSERT INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, target))
    if review:
        conn.execute("INSERT INTO listing_reviews(item_id,status,notes) VALUES(?,?,'')", (item_id, review))
    conn.commit()


def test_install_once_with_its_own_backup_and_keeps_own_edits(tmp_path):
    path = tmp_path / 'wardrobe.json'
    path.write_text(json.dumps({'items': ITEMS[:2]}), encoding='utf-8')
    before = path.read_bytes()
    assert ulster.install(path) is True
    assert (tmp_path / 'wardrobe.json.before-ulster.bak').read_bytes() == before
    data = json.loads(path.read_text(encoding='utf-8'))
    assert [i['id'] for i in data['items']] == ['W001', 'W005', 'UL001']
    data['items'][-1]['search_terms'] = ['my own']
    path.write_text(json.dumps(data), encoding='utf-8')
    assert ulster.install(path) is False
    assert json.loads(path.read_text(encoding='utf-8')) == data


def test_ul001_is_a_coat_searched_with_the_outerwear_category():
    assert measure.garment_type_for(UL001) == 'coat'
    assert [i['id'] for i in group_priority.only([UL001], {}, 'Outerwear')] == ['UL001']


def test_titles():
    for title in ('Vintage Mens Ulster Coat Herringbone Wool Double Breasted 42', 'Donegal Tweed Ulster Overcoat 44R',
                  'Ulster collar polo coat camel hair L', 'Herren Ulster Mantel Wolle Gr. 54', 'Ulstermantel grau 52',
                  'Cappotto ulster uomo lana', 'Ulster rock herr ull strl 52', 'Ulsterrock 1950-tal'):
        assert search_prefilter.target_accepts(title, UL001), title
    for title in ('Herringbone wool overcoat 42R',                # no ulster
                  'Magee Donegal tweed jacket made in Ulster 44R',  # a jacket, not a coat
                  'Ulster Rugby training coat XL', "Women's ulster coat camel 12", 'Ulster Weavers tea towel', None):
        assert not search_prefilter.target_accepts(title, UL001), title


def test_tradera_uses_the_swedish_words():
    words = [term for item, term, category in tradera.searches([UL001])]
    assert words == ['ulster rock herr', 'ulsterrock ull', 'ulster överrock']


def test_ulster_coats_from_a_blazer_search_go_to_ul001_only_when_it_is_in_the_plan():
    kinds = {**KINDS, 'UL001': 'coat'}
    assert garment_route.route('Vintage tweed ulster overcoat 42', 'W005', kinds) == 'UL001'
    assert garment_route.route('Ulstermantel Herren Wolle', 'W050', kinds) == 'UL001'
    assert garment_route.route('Magee tweed sport coat made in Ulster', 'W005', kinds) == 'W005'
    assert garment_route.route('Vintage tweed ulster overcoat 42', 'W005', KINDS) == 'W001'  # as before


def test_stored_overcoats_that_say_ulster_are_collected_and_stay_where_they_were(conn):
    add(conn, 'a', 'Vintage Ulster Overcoat Herringbone Wool 42R', 'W001')
    add(conn, 'b', 'Navy wool overcoat 42R', 'W001')
    add(conn, 'c', 'Ulster coat tweed 44', 'W001', review='rejected')
    add(conn, 'd', 'Tweed ulster coat 42', 'W005')  # another garment type: not collected
    assert watcher.collect_stored(conn) == {'UL001': 1}
    rows = conn.execute("SELECT item_id, wardrobe_id FROM matches WHERE item_id IN ('a','b','c') ORDER BY 1, 2").fetchall()
    assert rows == [('a', 'UL001'), ('a', 'W001'), ('b', 'W001'), ('c', 'W001')]
    assert watcher.collect_stored(conn) == {}  # a second run adds nothing
