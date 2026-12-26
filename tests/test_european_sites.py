"""Offline tests for the other European eBay sites (ebay_sites.json): passes, routing and text measurements."""
import json

import pytest

import garment_route
import size_search
import text_measure
import watcher

TROUSERS = {'id': 'W901', 'category': 'Trousers', 'name': 'Flannel trousers', 'search_terms': ['flannel trousers'],
            'enabled': True, 'owned_quantity': 0, 'target_quantity': 1}
PEACOAT = {'id': 'PC901', 'category': 'Outerwear', 'name': 'Pea coat', 'search_terms': ['pea coat'],
           'require_title_words': ['pea coat'], 'enabled': True, 'owned_quantity': 0, 'target_quantity': 1}
SITES = [{'marketplace': 'EBAY_DE', 'name': 'eBay DE', 'exclude_title_terms': ['damen'],
          'require_title_words': {'PC901': ['cabanjacke']},
          'terms': {'W901': ['Flanellhose Herren'], 'PC901': ['Cabanjacke Wolle']}},
         {'marketplace': 'EBAY_IT', 'name': 'eBay IT', 'terms': {'W901': ['pantaloni flanella']}}]
BODY = {'trouser_waist': 100.0, 'chest': 104.0}


def sizes_for(item):
    return size_search.label_sizes(watcher.measure.garment_type_for(item), BODY)


def test_sites_run_after_uk_and_eu_and_before_worldwide_with_local_terms_and_european_sizes():
    passes = watcher._ebay_passes([TROUSERS], ('gb', 'eu', 'sites', 'world'), sizes_for, SITES,
                                  eu_countries=('NL',))
    gb, nl, de, it = ('itemLocationCountry:GB', 'itemLocationCountry:NL', 'itemLocationCountry:DE',
                      'itemLocationCountry:IT')
    assert [(label, location, marketplace, term) for label, location, marketplace, _, term, _ in passes] == [
        ('UK', gb, None, 'flannel trousers 38'), ('UK', gb, None, 'flannel trousers 40'),
        ('UK', gb, None, 'flannel trousers'),
        ('EU NL', nl, None, 'flannel trousers 38'), ('EU NL', nl, None, 'flannel trousers 40'),
        ('EU NL', nl, None, 'flannel trousers'),
        ('eBay DE', de, 'EBAY_DE', 'Flanellhose Herren 56'), ('eBay DE', de, 'EBAY_DE', 'Flanellhose Herren 58'),
        ('eBay DE', de, 'EBAY_DE', 'Flanellhose Herren'),
        ('eBay IT', it, 'EBAY_IT', 'pantaloni flanella 56'), ('eBay IT', it, 'EBAY_IT', 'pantaloni flanella 58'),
        ('eBay IT', it, 'EBAY_IT', 'pantaloni flanella'),
        ('worldwide', None, None, 'flannel trousers 38'), ('worldwide', None, None, 'flannel trousers 40'),
        ('worldwide', None, None, 'flannel trousers')]


def test_a_site_can_name_another_country_and_a_bad_one_is_refused(tmp_path):
    assert watcher.site_country({'marketplace': 'EBAY_DE'}) == 'DE'
    assert watcher.site_country({'marketplace': 'EBAY_DE', 'country': 'AT'}) == 'AT'
    bad = tmp_path / 'bad.json'
    bad.write_text(json.dumps({'sites': [{'marketplace': 'EBAY_DE', 'country': 'Austria', 'terms': {}}]}),
                   encoding='utf-8')
    with pytest.raises(ValueError):
        watcher.load_sites(bad)


def test_site_words_extend_a_targets_required_title_words_only_on_that_site():
    passes = watcher._ebay_passes([PEACOAT], ('gb', 'sites'), None, SITES)
    (_, _, _, uk_item, _, _), (_, _, _, de_item, de_term, exclude) = passes
    assert uk_item['require_title_words'] == ['pea coat']
    assert de_item['require_title_words'] == ['pea coat', 'cabanjacke'] and de_term == 'Cabanjacke Wolle'
    assert exclude == ('damen',)
    assert PEACOAT['require_title_words'] == ['pea coat']  # the plan itself is not changed


def test_search_sends_each_site_its_marketplace_eu_filter_and_exclusions(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    monkeypatch.setitem(watcher.EBAY_CALLS, 'max', 0)
    calls = []

    def fake_fetch(query, token, limit, filters=None, country=None, marketplace=None, **kwargs):
        calls.append((query, filters, marketplace))
        return iter([{'itemId': f'v1|{len(calls)}|0', 'title': f'{query} Damen' if marketplace else query,
                      'itemWebUrl': 'https://www.ebay.de/itm/1', 'price': {'value': '30', 'currency': 'EUR'},
                      'seller': {'username': 's'}, 'itemLocation': {'country': 'DE'}}])
    monkeypatch.setattr(watcher, 'fetch', fake_fetch)
    with watcher.connect() as conn:
        stats, prefilter = watcher.search_ebay(conn, 'token', [TROUSERS], country='NO', regions=('gb', 'sites'),
                                               sites=SITES[:1])
    assert calls == [('flannel trousers', 'deliveryCountry:NO,itemLocationCountry:GB', None),
                     ('Flanellhose Herren', 'deliveryCountry:NO,itemLocationCountry:DE', 'EBAY_DE')]
    assert prefilter['rejected'] == 1                      # "Damen" in the German title: women's, left out
    assert prefilter['accepted_by_region'] == {'UK': 1, 'eBay DE': 0}


def test_load_sites_reads_the_shipped_file_and_refuses_a_bad_marketplace(tmp_path):
    shipped = watcher.load_sites()
    assert [site['marketplace'] for site in shipped] == ['EBAY_DE', 'EBAY_FR', 'EBAY_IT']
    for site in shipped:
        assert all(isinstance(terms, list) and terms for terms in site['terms'].values())
    assert watcher.load_sites(tmp_path / 'missing.json') == []
    bad = tmp_path / 'bad.json'
    bad.write_text(json.dumps({'sites': [{'marketplace': 'ebay.de', 'terms': {}}]}), encoding='utf-8')
    with pytest.raises(ValueError):
        watcher.load_sites(bad)


def test_shipped_site_terms_name_only_targets_in_the_plan():
    plan = {item['id'] for item in watcher.catalog()} | {'HK001', 'PC001', 'UL001', 'RL001', 'BN001'}  # the opt-in local targets
    for site in watcher.load_sites():
        assert set(site['terms']) <= plan, site['marketplace']


@pytest.mark.parametrize('title, target', [
    ('Herren Wollmantel Navy Gr. 54', 'W001'), ('Manteau laine homme vintage', 'W001'),
    ('Cappotto uomo lana blu', 'W001'), ('Montgomery uomo lana blu', 'W002'),
    ('Regenmantel Herren beige', 'W004'), ('Barbour Wachsjacke oliv', 'W003'),
    ('Colani Jacke Herren navy', 'PC001'), ('Cabanjacke Wolle Herren', 'PC001'),
    ('Herren Steppjacke blau', None), ('Giubbotto uomo pelle', None),
    ('Cord Sakko Herren braun', 'W050'), ('Giacca doppiopetto uomo lana', 'W050'),
    ('Blouson Jacke Sakko Herren', 'W050'),            # tailored word outweighs outerwear
    ('Montgomery Ward tweed sport coat', 'W050'),      # a US shop, not a duffle
])
def test_routing_understands_german_french_and_italian(title, target):
    kinds = {'W050': 'jacket', 'W001': 'coat', 'W002': 'coat', 'W003': 'coat', 'W004': 'coat', 'PC001': 'coat'}
    assert garment_route.route(title, 'W050', kinds) == target


def cm(text):
    return {name: value for name, (value, _) in text_measure.parse_measurements(text).items()}


def test_text_measurements_in_german_french_and_italian():
    german = 'Achsel zu Achsel: 63 cm\nSchulterbreite: 50 cm\nÄrmellänge: 64 cm\nGesamtlänge: 80 cm'
    assert cm(german) == {'pit_to_pit': 63.0, 'shoulders': 50.0, 'sleeve': 64.0, 'length': 80.0}
    french = "D'aisselle à aisselle : 62 cm\nÉpaules : 49 cm\nManches : 65 cm\nLongueur : 79 cm"
    assert cm(french) == {'pit_to_pit': 62.0, 'shoulders': 49.0, 'sleeve': 65.0, 'length': 79.0}
    italian = 'Ascella-ascella 64 cm, spalle 51 cm, manica 63 cm, lunghezza 81 cm'
    assert cm(italian) == {'pit_to_pit': 64.0, 'shoulders': 51.0, 'sleeve': 63.0, 'length': 81.0}


def test_sleeves_measured_from_the_armpit_are_not_read_and_circumferences_are_halved():
    assert 'sleeve' not in text_measure.parse_measurements('Ärmellänge ab Achsel: 48 cm')
    assert 'sleeve' not in text_measure.parse_measurements("Manches depuis l'aisselle : 47 cm")
    # all the way round (too big to be flat on a man's garment): halved to the flat width
    assert text_measure.parse_measurements('Brustweite: 116 cm')['pit_to_pit'][0] == 58.0
    assert text_measure.parse_measurements('Schulter bis Saum: 80 cm').get('shoulders') is None
