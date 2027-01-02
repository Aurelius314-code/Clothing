"""Offline tests for the opt-in Inverallan target (inverallan.py). Synthetic plan and listings only."""
import json

import inverallan
import luxury
import measure
import search_prefilter
import shortlist
import title_size
import tradera
import watcher

IV001 = inverallan.TARGET
W044 = {'id': 'W044', 'category': 'Knitwear', 'name': 'Shawl-collar cardigan', 'enabled': False,
        'owned_quantity': 1, 'target_quantity': 1, 'search_terms': ['my own term']}
W005 = {'id': 'W005', 'category': 'Tailoring', 'name': 'Tweed sport coat', 'enabled': True, 'search_terms': ['x']}


def write(path, items):
    path.write_text(json.dumps({'items': items}), encoding='utf-8')
    return path


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))['items']


def test_install_adds_the_target_and_the_cardigan_term_once(tmp_path):
    path = write(tmp_path / 'wardrobe.json', [W044, W005])
    before = path.read_bytes()
    assert inverallan.install(path) == ['IV001', 'W044']
    assert (tmp_path / 'wardrobe.json.before-inverallan.bak').read_bytes() == before
    cardigan, tweed, added = read(path)
    assert cardigan == {**W044, 'search_terms': ['my own term', inverallan.CARDIGAN_TERM]}  # still paused
    assert tweed == W005 and added == IV001
    after = path.read_bytes()
    assert not inverallan.install(path)
    assert path.read_bytes() == after


def test_own_edits_are_kept_and_a_removed_cardigan_target_is_not_added_back(tmp_path):
    path = write(tmp_path / 'wardrobe.json', [W005, {**IV001, 'search_terms': ['mine'], 'enabled': False}])
    before = path.read_bytes()
    assert not inverallan.install(path)
    assert path.read_bytes() == before


def test_titles():
    for title in ('Inverallan 6A Shawl Collar Cardigan Navy 42', 'INVERALLAN hand knitted aran cardigan mens L',
                  'Inverallen lumber cardigan wool', 'Inverallan Strickjacke Herren'):
        assert search_prefilter.target_accepts(title, IV001), title
    for title in ('Chunky aran shawl cardigan L', "Inverallan women's cardigan S", 'Inverallan wool beanie',
                  'Inverallan inspired knitting pattern', None):
        assert not search_prefilter.target_accepts(title, IV001), title


def test_model_numbers_are_not_read_as_sizes():
    body = {'chest': 100.0}
    read, reject = title_size.reader(body), title_size.rejecter(body)
    for model in ('1A', '3A', '4A', '6A'):
        title = f'Inverallan {model} cardigan'
        assert read(title, 'knitwear') is None and not reject(title, 'knitwear'), title


def test_approved_brand_and_dream_search():
    assert measure.garment_type_for(IV001) == 'knitwear'
    assert shortlist.heritage_hint('Inverallan shawl cardigan 42') == 1
    assert shortlist.heritage_hint('Inverallan style cardigan') == 0
    assert luxury.load().by_id['inverallan'].named_in('inverallan 3a cardigan')


def test_tradera_and_every_other_ebay_site_search_for_it():
    assert [term for _, term, _ in tradera.searches([IV001])] == ['inverallan']
    sites = json.loads((watcher.ROOT / 'ebay_sites.json').read_text(encoding='utf-8'))['sites']
    assert all(site['terms'].get('IV001') == ['Inverallan'] for site in sites)


def test_stored_inverallan_knitwear_is_collected(tmp_path, monkeypatch):
    items = [{**W044, 'enabled': True}, IV001]
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    monkeypatch.setattr(watcher, 'catalog', lambda: items)
    with watcher.connect() as conn:
        for item_id, title in (('a', 'Inverallan shawl collar cardigan 42'), ('b', 'Shawl collar cardigan 42')):
            conn.execute('''INSERT INTO listings(item_id,title,url,image_url,seller,price,currency,first_seen,last_seen)
                VALUES(?,?,'https://www.ebay.co.uk/itm/1','','s',10.0,'GBP','2026-12-01','2026-12-01')''', (item_id, title))
            conn.execute("INSERT INTO matches(item_id,wardrobe_id) VALUES(?,'W044')", (item_id,))
        assert watcher.collect_stored(conn) == {'IV001': 1}
        assert conn.execute("SELECT item_id FROM matches WHERE wardrobe_id='IV001'").fetchall() == [('a',)]
