"""Offline tests for the opt-in pea coat target (peacoat.py) and how pea coats are routed. Synthetic plan only."""
import json

import garment_route
import group_priority
import measure
import peacoat
import tradera

KINDS = {'W001': 'coat', 'W002': 'coat', 'W003': 'coat', 'W004': 'coat', 'W049': 'jacket', 'W050': 'jacket'}


def plan(tmp_path, items=None):
    path = tmp_path / 'wardrobe.json'
    path.write_text(json.dumps({'title': 'Plan', 'items': items or [
        {'id': 'W050', 'category': 'Tailoring', 'name': 'Sport coat', 'target_quantity': 1, 'owned_quantity': 0,
         'priority': 1, 'enabled': True, 'search_terms': ['wool sport coat']}]}), encoding='utf-8')
    return path


def test_install_adds_pc001_once_with_its_own_backup(tmp_path):
    path = plan(tmp_path)
    before = path.read_bytes()
    assert peacoat.install(path) is True
    data = json.loads(path.read_text(encoding='utf-8'))
    assert [i['id'] for i in data['items']] == ['W050', 'PC001']
    assert (tmp_path / 'wardrobe.json.before-peacoat.bak').read_bytes() == before
    assert peacoat.install(path) is False  # a second run changes nothing
    assert [i['id'] for i in json.loads(path.read_text(encoding='utf-8'))['items']] == ['W050', 'PC001']


def test_pc001_is_a_coat_searched_with_the_outerwear_category():
    assert measure.garment_type_for(peacoat.TARGET) == 'coat'
    items = [peacoat.TARGET, {**peacoat.TARGET, 'id': 'W003', 'name': 'Waxed jacket', 'enabled': False}]
    chosen = [i['id'] for i in group_priority.only(items, {}, 'Outerwear')]
    assert chosen == ['PC001']  # a paused target (Aktivt søk off) is not searched


def test_tradera_uses_the_swedish_words():
    words = [term for item, term, category in tradera.searches([peacoat.TARGET])]
    assert words == ['pea coat herr', 'caban herr ull', 'sjömansjacka ull', 'caban melton']


def test_pea_coats_go_to_pc001_when_it_is_in_the_plan():
    kinds = {**KINDS, 'PC001': 'coat'}
    for title in ('Schott 740N Pea Coat Navy Melton Wool Mens 44', 'Vintage US Navy Peacoat 40R Wool',
                  'Wool Reefer Jacket Navy Double Breasted', 'Caban herr ull marinblå strl 52',
                  'Pea coat overcoat navy wool'):
        assert garment_route.route(title, 'W050', kinds) == 'PC001', title
    assert garment_route.route('Navy wool double breasted blazer 46R', 'W049', kinds) == 'W049'
    assert garment_route.route('Gloverall duffle coat navy', 'W050', kinds) == 'W002'
    assert garment_route.route('Cabana stripe sport coat', 'W050', kinds) == 'W050'


def test_without_pc001_pea_coats_are_left_out_as_before():
    assert garment_route.route('Lacoste Pea Coat Mens 3XL Navy Blue Double Breasted', 'W049', KINDS) is None
    assert garment_route.route('Pea coat overcoat navy wool', 'W050', KINDS) == 'W001'  # as before: an overcoat
    assert garment_route.route('Barbour Bedale waxed jacket olive XL', 'W050', KINDS) == 'W003'


def test_a_paused_waxed_jacket_target_leaves_barbours_out():
    kinds = garment_route.kinds([{'id': 'W050', 'category': 'Tailoring', 'enabled': True},
                                 {'id': 'W003', 'category': 'Outerwear', 'enabled': False}])
    assert garment_route.route('Barbour Bedale waxed jacket olive XL', 'W050', kinds) is None


def test_running_again_adds_new_default_terms_and_keeps_your_own(tmp_path):
    path = plan(tmp_path)
    assert peacoat.update(path) == 'Added PC001'
    data = json.loads(path.read_text(encoding='utf-8'))
    pc = next(i for i in data['items'] if i['id'] == 'PC001')
    pc['search_terms'] = ['vintage wool pea coat', 'my own pea coat search']  # as installed earlier, plus your own
    path.write_text(json.dumps(data), encoding='utf-8')
    message = peacoat.update(path)
    assert 'melton wool pea coat' in message
    terms = next(i for i in json.loads(path.read_text(encoding='utf-8'))['items'] if i['id'] == 'PC001')['search_terms']
    assert terms[:2] == ['vintage wool pea coat', 'my own pea coat search']
    assert set(peacoat.TARGET['search_terms']) <= set(terms)
    assert peacoat.update(path) == 'PC001 already up to date; unchanged'
