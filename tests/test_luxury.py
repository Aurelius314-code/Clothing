"""Dream search by cloth producer (luxury.py). Synthetic listings, no network."""
import requests

import luxury
import watcher

CONFIG = luxury.load()


def named(title):
    text = luxury.brands.normalize(title)
    return {p.id for p in CONFIG.producers if p.named_in(text)}


def item(number, title, **extra):
    return {'itemId': f'v1|{number}|0', 'title': title, 'itemWebUrl': f'https://www.ebay.co.uk/itm/{number}',
            'price': {'value': '100', 'currency': 'GBP'}, 'buyingOptions': ['FIXED_PRICE'], **extra}


def open_db(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    return watcher.connect()


def test_names_are_whole_words_in_any_spelling():
    assert named('Vintage HOLLAND & SHERRY blazer') == {'holland_sherry'}
    assert named('Holland and Sherry suit') == {'holland_sherry'}
    assert named('Reda Super 130s wool suit') == {'reda'}
    assert named('Redaelli grey wool blazer') == set()
    assert named('Tokyo Dragon wool sweatshirt') == set()


def test_ambiguous_names_need_context_and_comparisons_do_not_count():
    assert named('Drago wool suit') == {'drago'}
    assert named('Cappello coda di drago wool') == set()
    assert named('Nino Colombo cashmere sweater') == set()
    assert named('Cashmere scarf Loro Piana style') == set()
    assert named('Luciano Barbera wool blazer') == set()
    assert named('Luciano Barbera blazer, Carlo Barbera cloth') == {'carlo_barbera'}
    assert named('Jacket like Kiton, cloth by Loro Piana') == {'loro_piana'}


def test_every_producer_is_found_by_its_own_sql_patterns_and_search_term():
    conn = watcher.sqlite3.connect(':memory:')
    for producer in CONFIG.producers:
        assert producer.group in CONFIG.groups and str(producer.level) in CONFIG.levels
        assert any(conn.execute('SELECT ? LIKE ?', (producer.name, p)).fetchone()[0] for p in producer.like()), producer.id
        assert producer.named_in(luxury.brands.normalize(f'{producer.search} cloth wool cashmere bespoke')), producer.id


def test_garment_kinds():
    kinds = {'Kiton sport coat 42R': 'jacket', 'Loro Piana wool overcoat': 'coat', 'Brioni 3 piece suit': 'suit',
             'Zegna cashmere v neck sweater': 'knitwear', 'Fox Brothers flannel fabric 4 metres': 'cloth',
             'Scabal Herren Cordhose': 'trousers', 'Loro Piana cashmere scarf': 'accessory',
             'Zegna tweed jacket': 'jacket', 'Maglione Piacenza lana Veste 50': 'knitwear', 'Veste Kiton': 'jacket', 'Kiton': 'other'}
    assert {title: luxury.kind_of(title) for title in kinds} == kinds


def test_find_reads_titles_and_seller_text_and_keeps_your_rejections_out(tmp_path, monkeypatch):
    with open_db(tmp_path, monkeypatch) as conn:
        for number, title in enumerate(['Loro Piana blazer', 'Plain wool blazer', 'Loro Piana suit 36R', 'Kiton suit',
                                        'Ladies Loro Piana coat', 'Brioni blazer', 'Scabal blazer'], 100000000001):
            watcher.ingest(conn, item(number, title), 'W005')
        ids = [f'v1|{n}|0' for n in range(100000000001, 100000000008)]
        conn.execute("INSERT INTO listing_triage VALUES(?,'ok','2026-01-01',0,'Cloth woven by Fox Brothers')", (ids[1],))
        conn.execute("INSERT INTO listing_triage VALUES(?,'gone','2026-01-01',0,'')", (ids[5],))
        conn.execute("INSERT INTO listing_reviews VALUES(?,'rejected',?)", (ids[2], watcher.SIZE_NOTE.format('36')))
        conn.execute("INSERT INTO listing_reviews VALUES(?,'rejected','Not for me')", (ids[3],))
        found = {x['item_id']: x for x in luxury.find(conn, CONFIG)}
    assert set(found) == {ids[0], ids[1], ids[2], ids[6]}
    assert found[ids[1]]['producers'] == {'fox_brothers': luxury.TEXT}
    listings = list(found.values())
    in_titles = luxury.select(listings, CONFIG, title_only=True)
    assert ids[1] not in {x['item_id'] for x in in_titles}
    mine = luxury.select(listings, CONFIG, {'loro_piana'}, wrong_size=lambda title, kind: None)
    assert [x['item_id'] for x in mine] == [ids[0]]


def test_womens_clothes_and_loose_labels_are_left_out_but_dress_trousers_stay():
    for title in ('Hawico cashmere jumper dress size M', 'Ballantyne cashmere sweater with wool skirt',
                  'Cartellino tag card Ballantyne cashmere', 'Loro Piana coat womens',
                  'Barrie cashmere knit panel dress M', 'Hawico jumper tunic', 'Johnstons cardigan size 34/UK6',
                  'Ballantyne cashmere jumper UK 8'):
        assert CONFIG.excludes(title), title
    assert not CONFIG.excludes('Zegna wool dress pants 34')
    assert not CONFIG.excludes('Brioni dress shirt')
    assert not CONFIG.excludes('Loro Piana suede loafers UK 8')
    assert not CONFIG.excludes('Ballantyne cashmere jumper UK 42')


def test_a_seller_text_listing_many_producers_does_not_count(tmp_path, monkeypatch):
    with open_db(tmp_path, monkeypatch) as conn:
        for number, title in enumerate(['Plain blazer', 'Kiton blazer'], 300000000001):
            watcher.ingest(conn, item(number, title), 'W005')
            conn.execute("INSERT INTO listing_triage VALUES(?,'ok','2026-01-01',0,'Not Zegna: Kiton Brioni Scabal Dormeuil')",
                         (f'v1|{number}|0',))
        found = luxury.find(conn, CONFIG)
    assert [(x['title'], x['producers']) for x in found] == [('Kiton blazer', {'kiton': luxury.TITLE})]


def test_price_order_compares_currencies():
    base = {'producers': {'kiton': 'title'}, 'kind': 'suit', 'first_seen': '', 'last_seen': '', 'status': 'unreviewed'}
    listings = [{**base, 'item_id': 'sek', 'price': 900, 'currency': 'SEK'},
                {**base, 'item_id': 'gbp', 'price': 500, 'currency': 'GBP'},
                {**base, 'item_id': 'unknown', 'price': None, 'currency': ''}]
    assert [x['item_id'] for x in luxury.select(listings, CONFIG)] == ['gbp', 'sek', 'unknown']


def test_search_stores_named_finds_outside_the_analysis_queues(tmp_path, monkeypatch):
    asked = []

    def fetch(query, token, limit, category=None):
        asked.append((query, category))
        yield item(200000000001, 'Loro Piana cashmere blazer')
        yield item(200000000002, 'Plain cashmere blazer')  # eBay also matches item details
        yield item(200000000003, 'Loro Piana blazer womens')
    monkeypatch.setattr(watcher, 'fetch', fetch)
    with open_db(tmp_path, monkeypatch) as conn:
        counts = luxury.search(conn, 'token', CONFIG, ['loro_piana'], 'jacket')
        assert (counts['new'], counts['left_out'], counts['calls']) == (1, 2, 1)
        assert asked == [('Loro Piana (blazer,"sport coat",jacket)', luxury.MENS_CATEGORY)]
        assert conn.execute('SELECT item_id, wardrobe_id FROM matches').fetchall() == [('v1|200000000001|0', 'LUX')]
        assert watcher.pending_triage(conn, 10) == [] and watcher.pending_analysis(conn, 10) == []
        watcher.reject_off_target(conn)
        assert conn.execute('SELECT COUNT(*) FROM listing_reviews').fetchone()[0] == 0


def test_search_stops_at_the_daily_limit(tmp_path, monkeypatch):
    def fetch(*args, **kwargs):
        response = requests.Response()
        response.status_code = 429
        raise requests.HTTPError(response=response)
        yield
    monkeypatch.setattr(watcher, 'fetch', fetch)
    with open_db(tmp_path, monkeypatch) as conn:
        counts = luxury.search(conn, 'token', CONFIG, ['kiton', 'brioni'])
    assert counts['stopped'] and counts['calls'] == 1


def test_save_keeps_your_notes_but_not_the_automatic_size_note(tmp_path, monkeypatch):
    with open_db(tmp_path, monkeypatch) as conn:
        conn.execute("INSERT INTO listing_reviews VALUES('a','rejected',?)", (watcher.SIZE_NOTE.format('36'),))
        conn.execute("INSERT INTO listing_reviews VALUES('b','unreviewed','Ask about sleeves')")
        for item_id in 'abc':
            luxury.save(conn, item_id)
        assert conn.execute('SELECT * FROM listing_reviews ORDER BY item_id').fetchall() == [
            ('a', 'saved', ''), ('b', 'saved', 'Ask about sleeves'), ('c', 'saved', '')]
