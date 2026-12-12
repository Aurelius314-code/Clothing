"""Offline tests for Europe-first eBay passes, the eBay call budget and the per-category summary. No live calls."""
import pytest
import requests

import watcher

JACKET = {'id': 'W902', 'category': 'Tailoring', 'name': 'Cord sport coat', 'search_terms': ['cord jacket', 'cord blazer'],
          'enabled': True, 'owned_quantity': 0, 'target_quantity': 1}


def http_error(status, text=''):
    response = requests.Response()
    response.status_code = status
    response._content = text.encode()
    return requests.HTTPError(f'{status} error', response=response)


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    monkeypatch.setitem(watcher.EBAY_CALLS, 'used', 0)
    monkeypatch.setitem(watcher.EBAY_CALLS, 'max', 0)
    with watcher.connect() as conn:
        yield conn


def record_fetch(monkeypatch, fail=None):
    calls = []

    def fake_fetch(query, token, limit, filters=None, **kwargs):
        calls.append((query, filters))
        if fail:
            fail(query, filters)
        return iter([])
    monkeypatch.setattr(watcher, 'fetch', fake_fetch)
    return calls


def test_every_term_is_searched_in_the_uk_then_each_eu_country_then_everywhere(db, monkeypatch):
    calls = record_fetch(monkeypatch)
    _, prefilter = watcher.search_ebay(db, 'token', [JACKET], country='NO', regions=('gb', 'eu', 'world'),
                                       eu_countries=('DE', 'FR'))
    assert calls == [
        ('cord jacket', 'deliveryCountry:NO,itemLocationCountry:GB'),
        ('cord blazer', 'deliveryCountry:NO,itemLocationCountry:GB'),
        ('cord jacket', 'deliveryCountry:NO,itemLocationCountry:DE'),
        ('cord blazer', 'deliveryCountry:NO,itemLocationCountry:DE'),
        ('cord jacket', 'deliveryCountry:NO,itemLocationCountry:FR'),
        ('cord blazer', 'deliveryCountry:NO,itemLocationCountry:FR'),
        ('cord jacket', 'deliveryCountry:NO'),
        ('cord blazer', 'deliveryCountry:NO')]
    assert prefilter['accepted_by_region'] == {'UK': 0, 'EU DE': 0, 'EU FR': 0, 'worldwide': 0}


def test_the_ignored_region_filter_is_never_sent(db, monkeypatch):
    # eBay ignored itemLocationRegion in a live check (EUROPEAN_UNION gave US sellers): only country filters
    calls = record_fetch(monkeypatch)
    watcher.search_ebay(db, 'token', [JACKET], country='NO', regions=watcher.REGIONS, sites=watcher.load_sites())
    assert calls and not any('itemLocationRegion' in filters for _, filters in calls)


def test_without_regions_the_search_is_unchanged(db, monkeypatch):
    calls = record_fetch(monkeypatch)
    _, prefilter = watcher.search_ebay(db, 'token', [JACKET], country='NO')
    assert calls == [('cord jacket', 'deliveryCountry:NO'), ('cord blazer', 'deliveryCountry:NO')]
    assert 'accepted_by_region' not in prefilter


def test_a_location_filter_the_site_refuses_skips_that_pass_and_the_rest_runs(db, monkeypatch):
    def fail(query, filters):
        if 'itemLocationCountry:DE' in filters:
            raise http_error(400, '{"errors":[{"errorId":12517}]}')
    calls = record_fetch(monkeypatch, fail)
    stats, _ = watcher.search_ebay(db, 'token', [JACKET], country='NO', regions=('eu', 'world'),
                                   eu_countries=('DE', 'FR'))
    assert [filters for _, filters in calls] == [
        'deliveryCountry:NO,itemLocationCountry:DE',  # refused once, then the EU DE pass is skipped
        'deliveryCountry:NO,itemLocationCountry:FR', 'deliveryCountry:NO,itemLocationCountry:FR',
        'deliveryCountry:NO', 'deliveryCountry:NO']
    assert 'stopped' not in stats


def test_another_400_only_skips_that_search(db, monkeypatch):
    def fail(query, filters):
        if query == 'cord jacket':
            raise http_error(400, '{"errors":[{"errorId":12001}]}')
    calls = record_fetch(monkeypatch, fail)
    watcher.search_ebay(db, 'token', [JACKET], country='NO', regions=('gb',))
    assert [query for query, _ in calls] == ['cord jacket', 'cord blazer']


def test_429_stops_the_whole_ebay_search(db, monkeypatch):
    def fail(query, filters):
        raise http_error(429)
    calls = record_fetch(monkeypatch, fail)
    stats, _ = watcher.search_ebay(db, 'token', [JACKET], country='NO', regions=('gb', 'eu', 'world'))
    assert len(calls) == 1
    assert '429' in stats['stopped']


def test_call_budget_counts_and_stops_searches_but_not_full_listings(monkeypatch):
    monkeypatch.setitem(watcher.EBAY_CALLS, 'used', 0)
    monkeypatch.setitem(watcher.EBAY_CALLS, 'max', 2)
    watcher._count_ebay_call()
    watcher._count_ebay_call()
    assert watcher.ebay_calls_left() == 0
    with pytest.raises(watcher.EbayQuotaSpent):
        watcher._count_ebay_call()
    watcher._count_ebay_call(enforce=False)  # get_item: the text check caps itself instead
    assert watcher.EBAY_CALLS['used'] == 3
    monkeypatch.setitem(watcher.EBAY_CALLS, 'max', 0)
    assert watcher.ebay_calls_left() is None


def test_budget_stops_paging_mid_search_and_keeps_what_was_found(db, monkeypatch):
    monkeypatch.setitem(watcher.EBAY_CALLS, 'max', 1)
    page = [{'itemId': f'v1|{n}|0', 'title': f'Cord jacket {n}', 'itemWebUrl': f'https://www.ebay.co.uk/itm/{n}',
             'price': {'value': '20', 'currency': 'GBP'}, 'seller': {'username': 's'}} for n in range(200)]

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {'itemSummaries': page}
    gets = []
    monkeypatch.setattr(watcher.requests, 'get', lambda *a, **k: gets.append(1) or Response())
    stats, prefilter = watcher.search_ebay(db, 'token', [JACKET], limit_per_query=1000, country='NO',
                                           regions=('gb', 'world'))
    assert len(gets) == 1                       # the second page would pass the budget
    assert prefilter['returned'] == 200 and stats['new'] == 200
    assert 'budget' in stats['stopped']
    assert db.execute('SELECT COUNT(*) FROM listings').fetchone()[0] == 200


def test_category_summary_counts_seen_new_and_european_listings(db):
    since = '2030-01-02T00:00:00+00:00'
    rows = [('a', '2030-01-02T01:00:00+00:00', '2030-01-02T01:00:00+00:00', 'GB', 'W902'),   # new, Europe
            ('b', '2029-12-01T00:00:00+00:00', '2030-01-02T02:00:00+00:00', 'US', 'W902'),   # seen again, not Europe
            ('c', '2029-12-01T00:00:00+00:00', '2029-12-01T00:00:00+00:00', 'DE', 'W902'),   # not seen this run
            ('d', '2030-01-02T03:00:00+00:00', '2030-01-02T03:00:00+00:00', None, 'W901')]   # new, country unknown
    for item_id, first, last, country, wardrobe_id in rows:
        db.execute('INSERT INTO listings(item_id,title,url,first_seen,last_seen,item_country) VALUES(?,?,?,?,?,?)',
                   (item_id, item_id, 'https://example.invalid/' + item_id, first, last, country))
        db.execute('INSERT INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, wardrobe_id))
    wardrobe = [JACKET, {'id': 'W901', 'category': 'Trousers'}]
    assert watcher.category_summary(db, since, wardrobe) == {'Tailoring': (2, 1, 1), 'Trousers': (1, 1, 0)}
