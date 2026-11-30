"""Turn a raw eBay Browse API response into a small, sanitized test fixture.

    python tools/ebay_fixtures.py ebay_raw/search_knitwear.json tests/fixtures/ebay/search_knitwear.json

Keep raw responses in ebay_raw/ (git-ignored) and commit only the output. The output keeps
just the fields the watcher reads, and:
- replaces item numbers, listing links and image IDs with stable placeholders
  (the same original value always gets the same placeholder within one file, so photo
  order, duplicates across image lists and repeat sellers can still be tested);
- replaces seller usernames with seller-1, seller-2 ... and drops all other seller details;
- keeps only the country of the item location and of the shipping estimate;
- drops descriptions (they can name people, addresses or phone numbers), keeping their length.
Read the result before committing it anyway.
"""
import json
import re
import sys
from pathlib import Path

ITEM_FIELDS = ('itemId', 'title', 'price', 'currentBidPrice', 'bidCount', 'buyingOptions', 'condition',
               'conditionId', 'categoryId', 'itemWebUrl', 'image', 'thumbnailImages', 'additionalImages',
               'seller', 'itemLocation', 'shippingOptions', 'shipToLocations', 'localizedAspects',
               'description', 'shortDescription', 'itemEndDate', 'itemGroupHref', 'itemGroupType')
SHIPPING_FIELDS = ('shippingCostType', 'shippingCost', 'importCharges', 'type', 'shipToLocationUsedForEstimate')
PAGE_FIELDS = ('total', 'limit', 'offset', 'warnings')
EBAY_IMAGE = re.compile(r'^(https://i\.ebayimg\.com/(?:thumbs/)?images/g/)([^/?#]+)(/s-l\d+\.[a-z]+)', re.IGNORECASE)
ITEM_ID = re.compile(r'^v1\|(\d+)\|(\d+)$')


class Placeholders:
    def __init__(self):
        self._seen = {}

    def get(self, kind, value, make):
        key = (kind, value)
        if key not in self._seen:
            self._seen[key] = make(sum(1 for k in self._seen if k[0] == kind) + 1)
        return self._seen[key]


def _image(url, names):
    match = EBAY_IMAGE.match(url or '')
    if not match:
        return names.get('other-image', url, lambda n: f'https://example.invalid/image-{n}.jpg')
    return match.group(1) + names.get('image', match.group(2), lambda n: f'IMG{n:03d}') + match.group(3)


def _images(value, names):
    return [{'imageUrl': _image(image.get('imageUrl'), names)} for image in value or [] if image.get('imageUrl')]


def _number(item_id, names):
    match = ITEM_ID.match(item_id or '')
    original = match.group(1) if match else item_id
    return names.get('item', original, lambda n: f'9{n:011d}')


def sanitize_item(item, names):
    out = {}
    for field in ITEM_FIELDS:
        if field not in item:
            continue
        value = item[field]
        if field == 'itemId':
            match = ITEM_ID.match(value or '')
            variation = match and match.group(2) != '0'
            value = f'v1|{_number(value, names)}|{"1" if variation else "0"}'
        elif field == 'itemWebUrl':
            value = f'https://www.ebay.co.uk/itm/{_number(item.get("itemId"), names)}'
        elif field == 'itemGroupHref':
            value = 'https://api.ebay.com/buy/browse/v1/item/get_items_by_item_group?item_group_id=REDACTED'
        elif field == 'image':
            value = {'imageUrl': _image((value or {}).get('imageUrl'), names)}
        elif field in ('thumbnailImages', 'additionalImages'):
            value = _images(value, names)
        elif field == 'seller':
            username = (value or {}).get('username')
            value = {'username': names.get('seller', username, lambda n: f'seller-{n}')} if username else {}
        elif field == 'itemLocation':
            value = {'country': (value or {}).get('country')} if (value or {}).get('country') else {}
        elif field == 'shippingOptions':
            value = [_shipping(option) for option in value or []]
        elif field in ('description', 'shortDescription'):
            value = f'[removed: {len(value or "")} characters]'
        out[field] = value
    return out


def _shipping(option):
    out = {key: option[key] for key in SHIPPING_FIELDS if key in option}
    if 'shipToLocationUsedForEstimate' in out:
        out['shipToLocationUsedForEstimate'] = {'country': (out['shipToLocationUsedForEstimate'] or {}).get('country')}
    return out


def sanitize(response):
    """A search response ({'itemSummaries': [...]}) or one item, sanitized."""
    names = Placeholders()
    if 'itemSummaries' in response or 'total' in response:
        out = {key: response[key] for key in PAGE_FIELDS if key in response}
        out['itemSummaries'] = [sanitize_item(item, names) for item in response.get('itemSummaries') or []]
        return out
    return sanitize_item(response, names)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print(__doc__.split('\n\n')[1], file=sys.stderr)
        return 2
    source, target = Path(argv[0]), Path(argv[1])
    if 'ebay_raw' in target.resolve().parts:
        print('Write the sanitized fixture outside ebay_raw/, which is not committed.', file=sys.stderr)
        return 2
    data = sanitize(json.loads(source.read_text(encoding='utf-8')))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'Wrote {target}. Read it before committing.', file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
