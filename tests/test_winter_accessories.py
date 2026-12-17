"""Offline tests for the opt-in beanie target and hat/scarf/glove search terms (winter_accessories.py). Synthetic plan."""
import json

import measure
import search_prefilter
import tradera
import winter_accessories as wa


def plan(tmp_path, items):
    path = tmp_path / 'wardrobe.json'
    path.write_text(json.dumps({'title': 'Plan', 'items': items}), encoding='utf-8')
    return path


def items():
    return [
        {'id': 'W026', 'category': 'Accessories', 'name': 'My hat', 'target_quantity': 2, 'owned_quantity': 1,
         'priority': 1, 'enabled': True, 'search_terms': ['my own hat term', 'Borsalino felt hat']},
        {'id': 'W030', 'category': 'Accessories', 'name': 'Gloves', 'target_quantity': 1, 'owned_quantity': 0,
         'priority': 2, 'enabled': False, 'search_terms': []},
    ]


def test_apply_adds_bn001_and_missing_terms_keeping_own_data(tmp_path):
    path = plan(tmp_path, items())
    before = path.read_bytes()
    changed, notes = wa.update(path)
    data = json.loads(path.read_text(encoding='utf-8'))
    by_id = {i['id']: i for i in data['items']}
    assert [i['id'] for i in data['items']] == ['W026', 'W030', 'BN001']
    hat = by_id['W026']
    assert hat['search_terms'][:2] == ['my own hat term', 'Borsalino felt hat']
    assert hat['search_terms'].count('Borsalino felt hat') == 1  # no duplicate of a term already there
    assert (hat['name'], hat['target_quantity'], hat['owned_quantity']) == ('My hat', 2, 1)
    assert by_id['W030']['enabled'] is False  # a paused target stays paused, and is reported
    assert any('W030' in n and 'pause' in n for n in notes)
    assert any('W028' in n for n in notes) and 'W028' not in by_id  # a removed target is not added back
    assert (tmp_path / 'wardrobe.json.before-accessories.bak').read_bytes() == before
    assert 'BN001' in changed


def test_second_run_changes_nothing_and_writes_no_new_backup(tmp_path):
    path = plan(tmp_path, items())
    wa.update(path)
    after = path.read_bytes()
    changed, _ = wa.update(path)
    assert changed == [] and path.read_bytes() == after
    assert not (tmp_path / 'wardrobe.json.before-accessories-2.bak').exists()


def test_bn001_is_not_measured_and_keeps_only_beanie_titles():
    assert measure.garment_type_for(wa.TARGET) is None  # bought by size, no photo analysis
    for title in ('Johnstons of Elgin Cashmere Beanie Navy', 'Vintage US Navy wool watch cap',
                  'Grå ullmössa herr', 'Kashmirmössa grå', 'British army cap comforter'):
        assert search_prefilter.target_accepts(title, wa.TARGET), title
    for title in ('Cashmere scarf and gloves set', 'Tweed flat cap Harris', 'Fur felt trilby hat'):
        assert not search_prefilter.target_accepts(title, wa.TARGET), title


def test_tradera_and_ebay_sites_have_bn001_words():
    words = [term for item, term, category in tradera.searches([wa.TARGET])]
    assert words and all(w for w in words)
    sites = json.load(open('ebay_sites.json', encoding='utf-8'))['sites']
    for site in sites:
        assert site['terms'].get('BN001') and site['require_title_words'].get('BN001')
