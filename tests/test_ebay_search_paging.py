"""Offline tests for paging through eBay Browse search results.

These use a fake requests.get. They check the request parameters against the paging rule in
eBay's documentation (offset must be 0 or a multiple of limit, error 12515); they are not
proof of how the live API answers.
"""
import pytest

import watcher


class FakeResponse:
    def __init__(self, items):
        self._items = items

    def raise_for_status(self):
        pass

    def json(self):
        return {'itemSummaries': self._items}


@pytest.fixture
def fake_search(monkeypatch):
    """Serves `available` numbered results and records the parameters of every request."""
    calls = []
    state = {'available': 0}

    def get(url, headers=None, params=None, timeout=None):
        assert url == 'https://api.ebay.com/buy/browse/v1/item_summary/search'
        calls.append(dict(params))
        start, stop = params['offset'], min(params['offset'] + params['limit'], state['available'])
        return FakeResponse([{'itemId': f'v1|{n}|0'} for n in range(start, stop)])

    monkeypatch.setattr(watcher.requests, 'get', get)
    monkeypatch.setenv('EBAY_SHIP_TO_COUNTRY', 'NO')

    def run(limit, available):
        state['available'] = available
        calls.clear()
        return list(watcher.fetch('harris tweed', 'token', limit)), calls

    return run


@pytest.mark.parametrize('limit', [40, 200, 250, 260, 330, 401, 1000])
def test_every_offset_is_a_multiple_of_the_page_size(fake_search, limit):
    items, calls = fake_search(limit, available=5000)
    for params in calls:
        assert params['limit'] <= 200
        assert params['offset'] % params['limit'] == 0, params
    assert len(items) == limit
    assert len({item['itemId'] for item in items}) == limit  # no page repeated or skipped


def test_default_limit_is_one_request(fake_search):
    items, calls = fake_search(40, available=5000)
    assert calls == [{'q': 'harris tweed', 'limit': 40, 'offset': 0, 'filter': 'deliveryCountry:NO'}]
    assert len(items) == 40


def test_stops_when_ebay_runs_out_of_results(fake_search):
    items, calls = fake_search(600, available=230)
    assert len(items) == 230
    assert [c['offset'] for c in calls] == [0, 200]


def test_limit_is_capped_at_the_search_maximum(fake_search):
    items, calls = fake_search(20_000, available=50_000)
    assert len(items) == 10_000
    assert max(c['offset'] for c in calls) < 10_000


def test_zero_limit_makes_no_request(fake_search):
    items, calls = fake_search(0, available=100)
    assert items == [] and calls == []
