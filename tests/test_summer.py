"""Offline tests for the opt-in summer targets (summer.py) and the shorts garment type. Synthetic data only."""
import json

import pytest

import fill
import fit
import measure
import search_prefilter
import size_search
import summer
import title_size
import tradera

BY_ID = {t['id']: t for t in summer.TARGETS}
BODY = {'chest': 104.0, 'trouser_waist': 100.0}


def test_install_once_with_its_own_backup_and_keeps_own_edits(tmp_path):
    path = tmp_path / 'wardrobe.json'
    mine = {**BY_ID['SP001'], 'search_terms': ['my own']}
    path.write_text(json.dumps({'items': [mine]}), encoding='utf-8')
    before = path.read_bytes()
    assert summer.install(path) == ['SS001', 'SB001', 'SH001', 'SJ001']
    assert (tmp_path / 'wardrobe.json.before-summer.bak').read_bytes() == before
    after = path.read_bytes()
    assert json.loads(after)['items'][0] == mine
    assert not summer.install(path)
    assert path.read_bytes() == after


def test_garment_types():
    assert {i: measure.garment_type_for(t) for i, t in BY_ID.items()} == {
        'SP001': 'knitwear', 'SS001': 'shirt', 'SB001': 'trousers', 'SH001': 'shorts', 'SJ001': 'jacket'}


@pytest.mark.parametrize('target, title', [
    ('SP001', 'John Smedley Sea Island Cotton Polo Shirt XL Navy'), ('SP001', 'Strickpolo Herren Baumwolle XL'),
    ('SP001', 'Polo Gran Sasso cotone uomo 54'), ('SS001', "Men's Irish Linen Shirt Blue XL"),
    ('SS001', 'Leinenhemd Herren blau XL'), ('SS001', 'Linneskjorta herr XL'),
    ('SB001', 'Mens Cream Linen Trousers Pleated W42'), ('SB001', 'Polo Chinos Pleated Stone 42x30'),
    ('SH001', 'Pleated Chino Shorts W42 Khaki'), ('SH001', 'Bermuda lin homme bleu'),
    ('SJ001', 'Mens Navy Linen Blazer 46R'), ('SJ001', 'Giacca lino uomo 56'), ('SJ001', 'Linnekavaj herr 56'),
])
def test_titles_accepted(target, title):
    assert search_prefilter.target_accepts(title, BY_ID[target])


@pytest.mark.parametrize('target, title', [
    ('SP001', 'Polo Ralph Lauren cotton knit jumper XL'), ('SP001', 'Cotton pique polo shirt XL'),
    ('SP001', 'John Smedley merino polo XL'), ('SS001', "Women's linen shirt 14"),
    ('SS001', 'Linen polyester shirt XL'), ('SB001', 'Grey wool flannel trousers navy W42'),
    ('SH001', 'Nike running shorts cotton XL'), ('SJ001', 'Harris Tweed blazer silk lining 46R'),
    ('SJ001', 'Navy blazer 46R'),
])
def test_titles_left_out(target, title):
    assert not search_prefilter.target_accepts(title, BY_ID[target])


def test_shorts_are_sized_by_the_waist_like_trousers():
    assert size_search.label_sizes('shorts', BODY) == size_search.label_sizes('trousers', BODY)
    assert title_size.reader(BODY)('Chino shorts W40', 'shorts') == 'yours'
    assert title_size.rejecter(BODY)('Chino shorts W30', 'shorts')


def test_shorts_have_their_own_ranges():
    targets = {'shorts': {'waist': (50, 52), 'inseam': (12, 18)}, 'trousers': {'inseam': (78, 84)}}

    def status(inseam):
        return fill.status('shorts', [('waist', 51, 'high', ''), ('inseam', inseam, 'high', '')], targets)
    assert status(15) == fill.FOUND
    assert status(23) == fill.FOUND    # can be shortened
    assert status(9) == fill.MISS      # can't be lengthened
    assert fill.status('shorts', [('waist', 51, 'high', '')], targets) == fill.UNKNOWN
    reading = {'name': 'inseam', 'value_cm': 15, 'confidence': 'high', 'note': ''}
    assert measure.flag_implausible([reading], 'shorts') == 0


def test_every_type_has_rules_for_the_mine_maal_tab():
    for kind in measure.TYPE_LABELS:
        assert kind in fit.KEY
        for name in measure.MEASUREMENTS[kind]:
            assert fit.rule_hint(kind, name) and measure.help_for(kind, name)


def test_local_words_pass_the_targets_own_title_rules():
    sites = json.loads((summer.Path(summer.__file__).with_name('ebay_sites.json')).read_text(encoding='utf-8'))
    for site in sites['sites']:
        for target in BY_ID:
            assert site['terms'][target], (site['name'], target)
    assert [term for _, term, _ in tradera.searches([BY_ID['SJ001']])][0] == 'linnekavaj herr'
