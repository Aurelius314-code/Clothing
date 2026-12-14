"""Offline tests for the eBay seller sweep (--seller): seller names, sorting a shop's titles into wardrobe
targets, the sweep's eBay queries, and the text check and analysis scoped to the swept seller. Synthetic
targets and listings only; no live calls."""
import pytest
import requests

import seller_sweep
import watcher

# Synthetic plan in search order. Coat IDs W001/W002 match the coat routing in garment_route.py.
PLAN = [
    {'id': 'W001', 'category': 'Outerwear', 'name': 'Heavy overcoat', 'search_terms': ['vintage melton overcoat']},
    {'id': 'W002', 'category': 'Outerwear', 'name': 'Duffle coat', 'search_terms': ['vintage wool duffle coat']},
    {'id': 'W050', 'category': 'Tailoring', 'name': 'Single-breasted wool sport coat',
     'search_terms': ['vintage wool flannel blazer']},
    {'id': 'W005', 'category': 'Tailoring', 'name': 'Heavy tweed sport coat',
     'search_terms': ['vintage harris tweed sport coat', 'heavy tweed blazer herringbone']},
    {'id': 'W008', 'category': 'Tailoring', 'name': 'Odd waistcoat', 'search_terms': ['vintage tattersall waistcoat']},
    {'id': 'W016', 'category': 'Knitwear', 'name': 'Shetland crewnecks', 'search_terms': ['vintage Pringle Shetland sweater']},
    {'id': 'W019', 'category': 'Knitwear', 'name': 'Fine lambswool or cashmere V-neck',
     'search_terms': ['cashmere v neck jumper']},
    {'id': 'W044', 'category': 'Knitwear', 'name': 'Plain chunky shawl-collar cardigan',
     'search_terms': ['vintage chunky wool shawl collar cardigan']},
    {'id': 'W009', 'category': 'Trousers', 'name': 'Mid-grey flannel trousers',
     'search_terms': ['vintage grey flannel pleated trousers']},
    {'id': 'W022', 'category': 'Shirts', 'name': 'Oxford cloth shirts', 'search_terms': ['oxford cloth button down shirt']},
    {'id': 'W030', 'category': 'Accessories', 'name': 'Lined leather gloves', 'search_terms': ['lined leather gloves']},
]


@pytest.mark.parametrize('text, expected', [
    ('retroreserve', ['retroreserve']),
    (' RetroReserve , other_shop.1-x ', ['retroreserve', 'other_shop.1-x']),
    ('retroreserve,retroreserve', ['retroreserve']),
])
def test_seller_names(text, expected):
    assert seller_sweep.parse_sellers(text) == expected


@pytest.mark.parametrize('text', ['', ' , ', 'a|b', 'shop}', 'two words', 'shop,x{y'])
def test_a_name_that_could_break_the_filter_is_refused(text):
    with pytest.raises(ValueError):
        seller_sweep.parse_sellers(text)


def test_seller_filter():
    assert seller_sweep.seller_filter(['retroreserve']) == 'sellers:{retroreserve}'
    assert seller_sweep.seller_filter(['a', 'b']) == 'sellers:{a|b}'


def test_only_garment_types_with_targets_are_swept_in_plan_order():
    assert seller_sweep.kinds_in_plan(PLAN) == ['coat', 'jacket', 'waistcoat', 'knitwear', 'trousers', 'shirt']
    assert seller_sweep.kinds_in_plan([{**PLAN[0], 'enabled': False}, PLAN[-1]]) == []   # gloves: bought by size


@pytest.mark.parametrize('title, kind, expected', [
    # the word the target shares with the title decides
    ('Ballantyne 100% Cashmere V-Neck Sweater XL Made in Scotland', 'knitwear', 'W019'),
    ('POLO RALPH LAUREN Mens XL Shawl Collar Cable Knit Cardigan Sweater Gray Wool#109', 'knitwear', 'W044'),
    ('Paul Stuart 100% Cashmere Blazer Sport Coat Mens 46L Gray Herringbone #29', 'jacket', 'W005'),
    ('Grey Flannel Pleated Trousers W42', 'trousers', 'W009'),
    ('Brooks Brothers Oxford Button Down Shirt 17.5 Blue', 'shirt', 'W022'),
    ('Vintage Tweed Waistcoat 44', 'waistcoat', 'W008'),
    ('Vintage Gloverall Duffle Coat Navy XL', 'coat', 'W002'),          # the coat routing names it
    # no shared word: the first target of the type takes it, so nothing in the shop is missed
    ('Vtg Brooks Brothers Mens 46 LG Blazer Navy Blue 100% Cashmere Made In USA #198', 'jacket', 'W050'),
    ('Lacoste Woolmark Jumper Size 6 XL Rust', 'knitwear', 'W016'),
    # look-alikes, women's and children's clothes are left out
    ('Vtg CCM Toronto Maple Leafs Hockey Sweater Mens 52 XL', 'knitwear', None),
    ('Vintage Pringle Argyle Sweater Vest XL', 'knitwear', None),
    ('Vintage Pringle Argyle Sweater Vest XL', 'waistcoat', None),
    ('Billionaire Boys Club Mens 3XL Shirt Graphic Print', 'shirt', None),
    ('Vintage Rock Band T-Shirt XL', 'shirt', None),
    ('Vintage Rock Band T-Shirt XL', 'coat', None),
    ("Women's Wool Blazer Size 12", 'jacket', None),
    ('Adidas Track Suit Mens XL', 'jacket', None),
    ("Levi's Sweatpants XL", 'trousers', None),
    ('Lined leather gloves', 'knitwear', None),
])
def test_a_shop_title_goes_to_the_target_it_fits_best(title, kind, expected):
    assert seller_sweep.pick_target(title, kind, PLAN) == expected


def test_required_title_words_still_apply():
    plan = [{'id': 'PC001', 'category': 'Outerwear', 'name': 'Pea coat', 'search_terms': ['pea coat'],
             'require_title_words': ['pea coat', 'peacoat']}]
    assert seller_sweep.pick_target('Navy Wool Pea Coat XL', 'coat', plan) == 'PC001'
    assert seller_sweep.pick_target('Navy Wool Overcoat XL', 'coat', plan) is None


# --- the sweep ----------------------------------------------------------------------------

@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    monkeypatch.setitem(watcher.EBAY_CALLS, 'used', 0)
    monkeypatch.setitem(watcher.EBAY_CALLS, 'max', 0)
    with watcher.connect() as conn:
        yield conn


def item(number, title, seller='retroreserve'):
    return {'itemId': f'v1|{number}|0', 'title': title, 'itemWebUrl': f'https://www.ebay.com/itm/{number}',
            'price': {'value': '85.00', 'currency': 'USD'}, 'seller': {'username': seller},
            'itemLocation': {'country': 'US'}, 'buyingOptions': ['FIXED_PRICE', 'BEST_OFFER']}


SHOP = {
    '(blazer, sportcoat, sportscoat, tuxedo)': [
        item(1, 'Vtg Brooks Brothers Mens 46 LG Blazer Navy Blue 100% Cashmere Made In USA'),
        item(2, "Women's Wool Blazer Size 12"),
        item(3, 'Paul Stuart 100% Cashmere Blazer Sport Coat Mens 46L Gray Herringbone')],
    'sport coat': [item(3, 'Paul Stuart 100% Cashmere Blazer Sport Coat Mens 46L Gray Herringbone')],  # found twice
    '(sweater, jumper, cardigan, pullover, guernsey, gansey)': [
        item(4, 'POLO RALPH LAUREN Mens XL Shawl Collar Cable Knit Cardigan Sweater Gray Wool'),
        item(5, 'Vtg CCM Toronto Maple Leafs Hockey Sweater Mens 52 XL')],
}


def fake_shop(monkeypatch, shop=SHOP, fail=None):
    calls = []

    def fake_fetch(query, token, limit, filters=None, **kwargs):
        calls.append((query, filters, limit))
        if fail:
            fail(query)
        return iter(shop.get(query, []))
    monkeypatch.setattr(watcher, 'fetch', fake_fetch)
    return calls


def test_the_sweep_asks_for_the_sellers_listings_by_garment_word(db, monkeypatch):
    calls = fake_shop(monkeypatch)
    watcher.sweep_sellers(db, 'token', ['retroreserve'], PLAN, limit=400, country='NO')
    queries = [query for query, _, _ in calls]
    expected = [q for kind in ('coat', 'jacket', 'waistcoat', 'knitwear', 'trousers', 'shirt')
                for q in seller_sweep.TYPES[kind]['queries']]
    assert queries == expected
    assert all(filters == 'deliveryCountry:NO,sellers:{retroreserve}' for _, filters, _ in calls)
    assert {limit for _, _, limit in calls} == {400}


def test_the_sweep_stores_what_fits_the_plan_once_under_its_target(db, monkeypatch):
    fake_shop(monkeypatch)
    stats = watcher.sweep_sellers(db, 'token', ['retroreserve'], PLAN, country='NO')
    stored = dict(db.execute('SELECT item_id, wardrobe_id FROM matches'))
    assert stored == {'v1|1|0': 'W050', 'v1|3|0': 'W005', 'v1|4|0': 'W044'}
    assert stats['new'] == 3 and stats['accepted'] == 3
    assert stats['by_garment']['jacket'] == 2 and stats['by_garment']['knitwear'] == 1
    assert stats['not_this_garment'] == 2                     # the women's blazer and the hockey sweater
    assert db.execute("SELECT delivery_country, seller FROM listings WHERE item_id='v1|1|0'").fetchone() == \
        ('NO', 'retroreserve')


def test_a_429_stops_the_sweep_and_keeps_what_was_found(db, monkeypatch):
    def fail(query):
        if query.startswith('(sweater'):
            response = requests.Response()
            response.status_code = 429
            raise requests.HTTPError('429', response=response)
    calls = fake_shop(monkeypatch, fail=fail)
    stats = watcher.sweep_sellers(db, 'token', ['retroreserve'], PLAN, country='NO')
    assert 'stopped' in stats
    assert calls[-1][0].startswith('(sweater')                # nothing asked after the 429
    assert db.execute('SELECT COUNT(*) FROM matches').fetchone()[0] == 2   # the two jackets stay


def test_the_brand_blacklist_applies_to_a_sweep(db, monkeypatch):
    monkeypatch.setattr(watcher.brands, 'excluded_brand',
                        lambda title, brand=None: 'Brooks Brothers' if 'Brooks' in (title or '') else None)
    fake_shop(monkeypatch)
    stats = watcher.sweep_sellers(db, 'token', ['retroreserve'], PLAN, country='NO')
    assert stats['excluded_brand'] == 1
    assert 'v1|1|0' not in dict(db.execute('SELECT item_id, wardrobe_id FROM matches'))


# --- the text check and analysis after a sweep ----------------------------------------------

def add_listing(conn, item_id, title, seller, target='W050'):
    conn.execute('INSERT INTO listings(item_id,title,url,seller,first_seen,last_seen,item_country) '
                 'VALUES(?,?,?,?,?,?,?)', (item_id, title, 'https://www.ebay.com/itm/1', seller,
                                           '2030-01-01T00:00:00+00:00', '2030-01-01T00:00:00+00:00', 'US'))
    conn.execute('INSERT INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, target))


def test_the_text_check_and_analysis_can_take_only_the_swept_sellers(db):
    add_listing(db, 'v1|1|0', 'Wool flannel blazer 46L', 'RetroReserve')
    add_listing(db, 'v1|2|0', 'Wool flannel blazer 46R', 'someone_else')
    everyone = {job[0] for job in watcher.pending_triage(db, 10)}
    assert everyone == {'v1|1|0', 'v1|2|0'}
    assert [job[0] for job in watcher.pending_triage(db, 10, sellers=['retroreserve'])] == ['v1|1|0']
    assert [job[0] for job in watcher.pending_analysis(db, 10, sellers=['retroreserve'])] == ['v1|1|0']
    assert {job[0] for job in watcher.pending_analysis(db, 10)} == everyone
