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


# --- Scarves are judged by length --------------------------------------------------------------------------

import fill
import fit
import text_measure
import triage


def test_scarf_targets_get_the_scarf_type_and_other_accessories_stay_unmeasured():
    scarf = {'id': 'W028', 'category': 'Accessories', 'name': 'Heavy lambswool / cashmere scarf'}
    assert measure.garment_type_for(scarf) == 'scarf'
    assert measure.garment_type_for({**scarf, 'name': 'Langt skjerf'}) == 'scarf'
    assert measure.garment_type_for({**scarf, 'name': 'Lined leather gloves'}) is None
    assert measure.garment_type_for({**scarf, 'category': 'Knitwear', 'name': 'Scarf-neck jumper'}) == 'knitwear'
    assert fit.KEY['scarf'] == ('length',) and 'length' in measure.MEASUREMENTS['scarf']


def test_scarf_length_is_read_from_text_with_its_own_bounds():
    assert triage.readings_from_text('Cashmere scarf. Length: 180 cm', 'knitwear') == []  # too long for a jumper
    [reading] = triage.readings_from_text('Cashmere scarf. Length: 72 inches excluding fringe', 'scarf')
    assert (reading['name'], reading['value_cm'], reading['confidence']) == ('length', 182.9, 'high')
    assert text_measure.parse_detailed('Length: 180 cm') == {}  # unchanged for clothing


def test_a_scarf_length_that_may_include_fringes_is_low_confidence():
    [reading] = triage.readings_from_text('Lambswool scarf with fringes. Length 170 cm', 'scarf')
    assert reading['confidence'] == 'low' and 'frynser' in reading['note']
    [reading] = triage.readings_from_text('Length 170 cm plus fringes', 'scarf')
    assert reading['confidence'] == 'high'


def test_a_long_enough_scarf_counts_as_a_find_and_a_short_one_does_not():
    targets = {'scarf': {'length': (180, None)}}
    assert fill.status('scarf', [('length', 190, 'medium', 'unverified')], targets) == fill.FOUND
    assert fill.status('scarf', [('length', 178, 'high', 'unverified')], targets) == fill.NEAR  # can't be lengthened
    assert fill.status('scarf', [('length', 150, 'high', 'unverified')], targets) == fill.MISS
    assert fill.status('scarf', [], targets) == fill.UNKNOWN
    assert fill.status('scarf', [('length', 190, 'high', 'unverified')], {}) == fill.UNKNOWN  # no range set


def test_bn001_and_long_scarf_terms_reach_an_installed_plan(tmp_path):
    old_bn = {**wa.TARGET, 'search_terms': ['my beanie term']}
    path = plan(tmp_path, [old_bn, {'id': 'W028', 'category': 'Accessories', 'name': 'Scarf', 'enabled': True,
                                    'search_terms': ['vintage cashmere scarf navy']}])
    wa.update(path)
    by_id = {i['id']: i for i in json.loads(path.read_text(encoding='utf-8'))['items']}
    assert by_id['BN001']['search_terms'][0] == 'my beanie term' and 'black wool beanie' in by_id['BN001']['search_terms']
    assert {'long black cashmere scarf', 'purple cashmere scarf'} <= set(by_id['W028']['search_terms'])


def test_scarf_length_written_as_dimensions_in_the_title_is_read():
    [reading] = triage.readings_from_text('Item specifics: Material: Cashmere', 'scarf', 'Medici cashmere scarf 200x44 cm')
    assert (reading['value_cm'], reading['confidence']) == (200.0, 'high')
    [reading] = triage.readings_from_text('Size 30 × 180 cm', 'scarf')
    assert reading['value_cm'] == 180.0
    assert triage.readings_from_text('Scarf 72 x 12"', 'scarf')[0]['value_cm'] == 182.9
    assert triage.readings_from_text('Scarf 200x44', 'scarf') == []  # no unit
    assert triage.readings_from_text('Scarf 200x30 cm, also 160x30 cm', 'scarf') == []  # conflict
    assert triage.readings_from_text('Cardigan 200x44 cm', 'knitwear') == []  # only scarves
    [reading] = triage.readings_from_text('Fringed scarf', 'scarf', 'Wool scarf 180 x 30 cm')
    assert reading['confidence'] == 'low'  # may include the fringes
