"""Offline tests for size words in searches (size_search.py). All measurements are synthetic."""
import body
import size_search
import tradera
import watcher

TROUSERS = {'id': 'W901', 'category': 'Trousers', 'name': 'Flannel trousers', 'search_terms': ['flannel trousers'],
            'enabled': True, 'owned_quantity': 0, 'target_quantity': 1}
JACKET = {'id': 'W902', 'category': 'Tailoring', 'name': 'Cord sport coat', 'search_terms': ['cord jacket', 'cord blazer'],
          'enabled': True, 'owned_quantity': 0, 'target_quantity': 1}
SCARF = {'id': 'W903', 'category': 'Accessories', 'name': 'Scarf', 'search_terms': ['wool scarf'],
         'enabled': True, 'owned_quantity': 0, 'target_quantity': 1}
BODY = {'trouser_waist': 100.0, 'chest': 104.0}


def sizes_for(item):
    return size_search.label_sizes(watcher.measure.garment_type_for(item), BODY)


def test_trousers_use_the_trouser_waist():
    # 100 cm = 39.4 in -> 38/40; European 100 / 2 + 6 = 56 -> 56/58
    assert size_search.label_sizes('trousers', BODY) == {'inch': [38, 40], 'eu': [56, 58]}


def test_jackets_coats_and_waistcoats_use_the_chest():
    # 104 cm = 40.9 in -> 40/42; European 104 / 2 = 52 -> 52/54
    for kind in ('jacket', 'coat', 'waistcoat'):
        assert size_search.label_sizes(kind, BODY) == {'inch': [40, 42], 'eu': [52, 54], 'untersetzt': [25, 26, 27],
                                                       'sv_d': ['D100', 'D104', 'D108']}


def test_types_bought_otherwise_or_missing_measurements_get_no_size_words():
    for kind in ('knitwear', 'shirt', None):
        assert size_search.label_sizes(kind, BODY) == {}
    assert size_search.label_sizes('trousers', {'chest': 104.0}) == {}
    assert size_search.label_sizes('jacket', {}) == {}


def test_reads_body_load_rows_directly():
    rows = {'chest': {'value_cm': 104.0, 'source': 'Skredder', 'measured_on': '', 'notes': ''}}
    assert size_search.label_sizes('jacket', rows)['eu'] == [52, 54]


def test_expand_puts_sized_searches_first_and_keeps_the_originals():
    searches = [(TROUSERS, 'flannel trousers'), (SCARF, 'wool scarf')]
    assert size_search.expand(searches, sizes_for, 'inch') == [
        (TROUSERS, 'flannel trousers 38'), (TROUSERS, 'flannel trousers 40'),
        (TROUSERS, 'flannel trousers'), (SCARF, 'wool scarf')]


def test_expand_keeps_extra_fields_and_skips_a_size_already_in_the_term():
    searches = [(TROUSERS, 'flanellbyxor 56', 302074)]
    assert size_search.expand(searches, sizes_for, 'eu') == [
        (TROUSERS, 'flanellbyxor 56 58', 302074), (TROUSERS, 'flanellbyxor 56', 302074)]


def test_describe_lists_each_garment_type_once():
    lines = size_search.describe([TROUSERS, JACKET, JACKET, SCARF], sizes_for, watcher.measure.garment_type_for)
    assert lines == ['trousers: eBay 38/40, Tradera 56/58',
                     'jacket: eBay 40/42, Tradera 52/54, untersetzt 25/26/27 (eBay DE), D100/D104/D108 (Tradera)']


def test_ebay_search_runs_sized_queries_first_and_max_queries_keeps_them(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    queries = []
    monkeypatch.setattr(watcher, 'fetch', lambda query, *a, **k: queries.append(query) or iter([]))
    with watcher.connect() as conn:
        watcher.search_ebay(conn, 'token', [JACKET], country='NO', sizes_for=sizes_for)
        assert queries == ['cord jacket 40', 'cord jacket 42', 'cord blazer 40', 'cord blazer 42',
                           'cord jacket', 'cord blazer']
        queries.clear()
        watcher.search_ebay(conn, 'token', [JACKET], max_queries=2, country='NO', sizes_for=sizes_for)
        assert queries == ['cord jacket 40', 'cord jacket 42']
        queries.clear()
        watcher.search_ebay(conn, 'token', [JACKET], country='NO')  # without size words: unchanged
        assert queries == ['cord jacket', 'cord blazer']


def test_tradera_search_uses_european_sizes(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    queries = []
    monkeypatch.setattr(tradera, 'search', lambda query, category, limit: queries.append(query) or iter([]))
    monkeypatch.setattr(tradera, 'load_config', lambda: {'terms': {'W901': ['flanellbyxor']}})
    with watcher.connect() as conn:
        watcher.search_tradera(conn, [TROUSERS], 40, sizes_for=sizes_for)
    assert queries == ['flanellbyxor 56', 'flanellbyxor 58', 'flanellbyxor']


def test_sizes_come_from_the_saved_body_measurements(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    with watcher.connect() as conn:
        body.save(conn, {'trouser_waist': 100.0}, 'Skredder')
        saved = body.load(conn)
    assert size_search.label_sizes('trousers', saved) == {'inch': [38, 40], 'eu': [56, 58]}


# --- Short and stout sizes (German untersetzt, Swedish D) ---------------------------------------------
STOUT = {'chest': 121.0, 'trouser_waist': 112.0}  # synthetic


def test_jackets_get_untersetzt_and_swedish_d_sizes_trousers_do_not():
    # EU 60/62 -> untersetzt one below and the two halves: 29/30/31; Swedish D = twice the EU size
    sizes = size_search.label_sizes('jacket', STOUT)
    assert sizes['eu'] == [60, 62]
    assert sizes['untersetzt'] == [29, 30, 31]
    assert sizes['sv_d'] == ['D116', 'D120', 'D124']
    assert 'untersetzt' not in size_search.label_sizes('trousers', STOUT)


def test_expand_with_several_systems_adds_each_size_then_the_plain_term():
    def stout_sizes(item):
        return size_search.label_sizes(watcher.measure.garment_type_for(item), STOUT)
    out = size_search.expand([(JACKET, 'cord sakko')], stout_sizes, ('eu', 'untersetzt'))
    assert [term for _, term in out] == ['cord sakko 60', 'cord sakko 62', 'cord sakko 29', 'cord sakko 30',
                                         'cord sakko 31', 'cord sakko']


def test_only_sites_with_short_sizes_get_untersetzt_words():
    def stout_sizes(item):
        return size_search.label_sizes(watcher.measure.garment_type_for(item), STOUT)
    sites = [{'marketplace': 'EBAY_DE', 'short_sizes': True, 'terms': {'W902': ['Cord Sakko']}},
             {'marketplace': 'EBAY_FR', 'terms': {'W902': ['veste velours']}}]
    passes = watcher._ebay_passes([JACKET], ('sites',), sizes_for=stout_sizes, sites=sites)
    de = [term for _, _, market, _, term, _ in passes if market == 'EBAY_DE']
    fr = [term for _, _, market, _, term, _ in passes if market == 'EBAY_FR']
    assert 'Cord Sakko 30' in de and 'Cord Sakko 60' in de
    assert not any(term.endswith((' 29', ' 30', ' 31')) for term in fr)


def test_tradera_gets_swedish_d_sizes():
    def stout_sizes(item):
        return size_search.label_sizes(watcher.measure.garment_type_for(item), STOUT)
    out = size_search.expand([(JACKET, 'manchesterkavaj', 302074)], stout_sizes, ('eu', 'sv_d'))
    assert 'manchesterkavaj D120' in [term for _, term, _ in out]


def test_describe_mentions_short_sizes():
    def stout_sizes(item):
        return size_search.label_sizes(watcher.measure.garment_type_for(item), STOUT)
    line = size_search.describe([JACKET], stout_sizes, watcher.measure.garment_type_for)[0]
    assert 'untersetzt 29/30/31' in line and 'D120' in line
