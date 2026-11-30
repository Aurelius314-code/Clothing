"""Offline tests for tools/ebay_fixtures.py. The input below is hand-made in the shape of a Browse
search response (field names from eBay's documentation); it is not a recorded eBay response."""
import importlib.util
import json
from pathlib import Path

import measure
import watcher

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location('ebay_fixtures', ROOT / 'tools' / 'ebay_fixtures.py')
fixtures = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixtures)

RAW = {
    'href': 'https://api.ebay.com/buy/browse/v1/item_summary/search?q=harris+tweed&limit=2',
    'total': 812, 'limit': 2, 'offset': 0,
    'next': 'https://api.ebay.com/buy/browse/v1/item_summary/search?q=harris+tweed&limit=2&offset=2',
    'itemSummaries': [
        {'itemId': 'v1|315012345678|0', 'legacyItemId': '315012345678', 'title': 'Vintage Harris Tweed jacket 40R',
         'price': {'value': '45.00', 'currency': 'GBP'}, 'buyingOptions': ['FIXED_PRICE', 'BEST_OFFER'],
         'itemWebUrl': 'https://www.ebay.co.uk/itm/315012345678?hash=item49&amdata=enc%3AAQ',
         'itemAffiliateWebUrl': 'https://www.ebay.co.uk/itm/315012345678?mkevt=1&campid=5338',
         'image': {'imageUrl': 'https://i.ebayimg.com/images/g/AbCdEfGhIjKlMnOp/s-l225.jpg'},
         'thumbnailImages': [{'imageUrl': 'https://i.ebayimg.com/thumbs/images/g/AbCdEfGhIjKlMnOp/s-l225.jpg'}],
         'additionalImages': [{'imageUrl': 'https://i.ebayimg.com/thumbs/images/g/QrStUvWxYz012345/s-l225.jpg'},
                              {'imageUrl': 'https://i.ebayimg.com/thumbs/images/g/ZzYyXxWwVvUuTtSs/s-l225.webp'}],
         'seller': {'username': 'tweedlover_1972', 'feedbackPercentage': '99.8', 'feedbackScore': 4210},
         'itemLocation': {'postalCode': 'EH1***', 'country': 'GB', 'city': 'Edinburgh'},
         'shippingOptions': [{'shippingCostType': 'FIXED', 'shippingCost': {'value': '14.99', 'currency': 'GBP'},
                              'shipToLocationUsedForEstimate': {'country': 'NO', 'postalCode': '7350'},
                              'minEstimatedDeliveryDate': '2026-12-08T08:00:00.000Z'}]},
        {'itemId': 'v1|146098765432|446012345678', 'title': 'Pleated wool trousers W34',
         'currentBidPrice': {'value': '12.50', 'currency': 'GBP'}, 'bidCount': 3, 'buyingOptions': ['AUCTION'],
         'itemWebUrl': 'https://www.ebay.co.uk/itm/146098765432?var=446012345678&hash=item22',
         'seller': {'username': 'tweedlover_1972'}, 'shortDescription': 'Call me on +44 7700 900123, me@example.com',
         'shippingOptions': [{'shippingCostType': 'CALCULATED'}]},
    ],
}


def test_identifying_and_unused_fields_are_removed():
    text = json.dumps(fixtures.sanitize(RAW))
    for secret in ('tweedlover', '315012345678', '146098765432', '446012345678', 'AbCdEfGh', 'Edinburgh', 'EH1',
                   '7350', '7700 900123', 'example.com', 'feedback', 'Affiliate', 'mkevt', 'hash=', 'legacyItemId',
                   'next', 'minEstimatedDeliveryDate'):
        assert secret not in text, secret


def test_fields_the_watcher_reads_are_kept():
    first, second = fixtures.sanitize(RAW)['itemSummaries']
    assert first['price'] == {'value': '45.00', 'currency': 'GBP'}
    assert first['buyingOptions'] == ['FIXED_PRICE', 'BEST_OFFER']
    assert watcher._cheapest_shipping(first) == (14.99, 'GBP')
    assert first['shippingOptions'][0]['shipToLocationUsedForEstimate'] == {'country': 'NO'}
    assert first['itemLocation'] == {'country': 'GB'}
    assert second['currentBidPrice'] == {'value': '12.50', 'currency': 'GBP'} and second['bidCount'] == 3
    assert watcher._cheapest_shipping(second) == (None, '')  # calculated shipping without a quote stays unknown
    assert second['shortDescription'].startswith('[removed:')


def test_placeholders_keep_photo_order_duplicates_and_repeat_sellers():
    raw_item = RAW['itemSummaries'][0]
    clean = fixtures.sanitize(RAW)['itemSummaries']
    assert len(measure.photos_from_item(clean[0])) == len(measure.photos_from_item(raw_item)) == 3
    assert measure.photos_from_item(clean[0])[0] == 'https://i.ebayimg.com/images/g/IMG001/s-l1600.jpg'
    assert clean[0]['seller'] == clean[1]['seller'] == {'username': 'seller-1'}
    assert clean[0]['itemId'].endswith('|0') and clean[1]['itemId'].endswith('|1')
    assert watcher.ebay_item_key(clean[0]['itemWebUrl']) == clean[0]['itemId']


def test_single_item_and_command_line(tmp_path):
    source = tmp_path / 'ebay_raw' / 'item.json'
    source.parent.mkdir()
    source.write_text(json.dumps(RAW['itemSummaries'][0]), encoding='utf-8')
    target = tmp_path / 'fixtures' / 'item.json'
    assert fixtures.main([str(source), str(target)]) == 0
    assert json.loads(target.read_text(encoding='utf-8'))['seller'] == {'username': 'seller-1'}
    assert fixtures.main([str(source), str(source.parent / 'clean.json')]) == 2  # never into ebay_raw/
