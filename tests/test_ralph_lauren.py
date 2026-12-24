"""Offline tests for the opt-in Ralph Lauren sport coat target (ralph_lauren.py). Synthetic plan and listings only."""
import json

import pytest

import measure
import ralph_lauren
import search_prefilter
import tradera
import watcher

RL001 = ralph_lauren.TARGET
ITEMS = [{'id': 'W048', 'category': 'Tailoring', 'name': 'Corduroy sport coat', 'enabled': True, 'search_terms': ['x']},
         {'id': 'W013', 'category': 'Trousers', 'name': 'Corduroy trousers', 'enabled': True, 'search_terms': ['x']},
         RL001]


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


def test_install_once_with_backup_and_keeps_own_edits(tmp_path):
    path = tmp_path / 'wardrobe.json'
    path.write_text(json.dumps({'items': ITEMS[:2]}), encoding='utf-8')
    before = path.read_bytes()
    assert ralph_lauren.install(path) is True
    assert (tmp_path / 'wardrobe.json.before-ralph-lauren.bak').read_bytes() == before
    data = json.loads(path.read_text(encoding='utf-8'))
    assert [i['id'] for i in data['items']] == ['W048', 'W013', 'RL001']
    data['items'][-1]['search_terms'] = ['my own']
    path.write_text(json.dumps(data), encoding='utf-8')
    assert ralph_lauren.install(path) is False
    assert json.loads(path.read_text(encoding='utf-8')) == data


def test_titles():
    for title in ("Men's Polo Ralph Lauren Green Corduroy Classic Blazer Jacket Size XL", 'RRL Tweed Sportcoat Large',
                  'Ralph Lauren Purple Label Herringbone Sport Coat 46R', 'Ralph Lauren manchesterkavaj 54',
                  'Polo Ralph Lauren Cord Sakko Gr. 54'):
        assert search_prefilter.target_accepts(title, RL001), title
    for title in ('Harris Tweed Sport Coat 46R',                          # another brand
                  'Polo Ralph Lauren Corduroy Trucker Jacket XL',         # not tailored
                  'Polo Ralph Lauren Navy Blazer 46R',                    # cloth unknown
                  "Ralph Lauren Women's Tweed Blazer 12", 'Lauren Ralph Lauren Corduroy Blazer 46R',
                  'Chaps Ralph Lauren Tweed Sport Coat 46R', None):
        assert not search_prefilter.target_accepts(title, RL001), title


def test_exclusions_alone_and_blank_words():
    assert not search_prefilter.target_accepts('Women tweed', {'exclude_title_words': ['women']})
    assert search_prefilter.target_accepts('Tweed', {'exclude_title_words': ['', ' '], 'require_title_groups': [[], ['']]})


def test_judged_as_a_jacket_and_searched_in_swedish():
    assert measure.garment_type_for(RL001) == 'jacket'
    assert all('ralph lauren' in term for _, term, _ in tradera.searches([RL001]))


def test_stored_listings_are_added_and_keep_their_first_target(conn):
    title = 'Vintage Polo Ralph Lauren Corduroy Blazer XL'
    add(conn, 'fits', title, 'W048')
    add(conn, 'saved', title, 'W048', review='saved')
    add(conn, 'rejected', title, 'W048', review='rejected')
    add(conn, 'other', 'Corduroy blazer XL', 'W048')
    add(conn, 'trousers', title, 'W013')  # another garment type
    assert watcher.collect_stored(conn) == {'RL001': 2}
    assert sorted(conn.execute("SELECT item_id FROM matches WHERE wardrobe_id='RL001'")) == [('fits',), ('saved',)]
    assert conn.execute("SELECT COUNT(*) FROM matches WHERE wardrobe_id='W048'").fetchone()[0] == 4
    assert watcher.collect_stored(conn) == {}  # nothing left to do
    assert watcher.reject_off_target(conn) == {'moved': 0, 'rejected': 0}


def test_only_targets_with_title_words_collect(conn):
    add(conn, 'a', 'Corduroy blazer', 'W048')
    greedy = {**RL001, 'id': 'X1', 'require_title_words': []}
    assert watcher.collect_stored(conn, [ITEMS[0], greedy]) == {}
    assert watcher.collect_stored(conn, [ITEMS[0], {**RL001, 'enabled': False}]) == {}


def test_search_keeps_only_matching_titles(conn, monkeypatch):
    monkeypatch.setattr(watcher, 'fetch', lambda *a, **k: iter([
        {'itemId': 'v1|1|0', 'title': 'Polo Ralph Lauren Corduroy Sport Coat XL'},
        {'itemId': 'v1|2|0', 'title': 'Lauren Ralph Lauren Corduroy Sport Coat 46R'}]))
    stats, prefilter = watcher.search_ebay(conn, 'token', [RL001], country='NO', max_queries=1)
    assert stats['new'] == 1 and prefilter['not_this_target'] == 1
    assert conn.execute('SELECT item_id, wardrobe_id FROM matches').fetchall() == [('v1|1|0', 'RL001')]
