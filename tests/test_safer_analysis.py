"""Offline tests: size- and Europe-first text check, and analysis that never reads an eBay thumbnail alone.
All measurements are synthetic."""
import pytest
import requests

import body
import measure
import title_size
import tradera
import triage
import watcher

BODY = {'trouser_waist': 108.0, 'chest': 117.0}


@pytest.mark.parametrize('kind, title, expected', [
    ('trousers', 'Vintage Trousers Mens W44 Navy Wool Pleated', 'yours'),
    ('trousers', 'Vtg Tallia 42x32 Wool Birdseye Pleated', 'yours'),
    ('trousers', 'Mens Size 44 Grey 100% Wool Pleated Dress Pants', 'yours'),   # US "size 44" = waist 44
    ('trousers', 'Flanellhose Herren grau Gr. 60', 'yours'),
    ('trousers', "Men's grey flannel trousers W34 L32", 'other'),
    ('trousers', 'grey flannel trousers', None),
    ('jacket', 'Suitsupply Blazer Ullkavaj Storlek EU 58 UK/US 48R', 'yours'),
    ('jacket', 'Ralph Lauren Corduroy Sport Coat 48R', 'yours'),
    ('jacket', 'Polo Ralph Lauren manchesterkavaj XL', 'yours'),
    ('jacket', 'Harris Tweed jacket size 40R', 'other'),
    ('jacket', 'Vintage Orvis Corduroy Sport Coat 44R', 'other'),
    ('jacket', "Men's M&S tweed jacket", None),                               # not size S, not size M
    ('coat', 'Barbour Bedale C42/107cm', 'other'),
    ('knitwear', 'Pringle lambswool jumper XXL', 'yours'),
    ('knitwear', 'Pringle lambswool jumper L', 'other'),
    ('knitwear', "Men's Shetland jumper", None),
    ('shirt', 'Lee Flanellskjorta / Herr XL', 'yours'),
])
def test_title_size(kind, title, expected):
    assert title_size.reader(BODY)(title, kind) == expected


def test_letter_sizes_follow_the_chest_and_need_one():
    assert title_size.letter_sizes(117.0) == {5, 6}          # XL and XXL
    assert title_size.letter_sizes(100.0) == {3, 4}          # M and L
    assert title_size.letter_sizes(None) == set()
    assert title_size.reader({})('Jumper XL', 'knitwear') is None   # without measurements, no size is read


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    with watcher.connect() as conn:
        yield conn


def add_listing(conn, item_id, title, country, first_seen='2030-01-01T00:00:00+00:00', target='W009'):
    conn.execute('INSERT INTO listings(item_id,title,url,first_seen,last_seen,item_country) VALUES(?,?,?,?,?,?)',
                 (item_id, title, 'https://www.ebay.co.uk/itm/1', first_seen, first_seen, country))
    conn.execute('INSERT INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, target))


def test_text_check_goes_size_first_then_europe_first(db):
    body.save(db, BODY, 'Skredder')
    rows = [('v1|1|0', 'Grey flannel trousers W30', 'US'), ('v1|2|0', 'Grey flannel trousers W30', 'FR'),
            ('v1|3|0', 'Grey flannel trousers', 'US'), ('v1|4|0', 'Grey flannel trousers', 'GB'),
            ('v1|5|0', 'Grey flannel trousers W44', 'US'), ('v1|6|0', 'Grey flannel trousers W44', 'DE'),
            ('tradera:7', 'Flanellbyxor grå storlek 60', 'SE')]
    for n, (item_id, title, country) in enumerate(rows):
        add_listing(db, item_id, title, country, f'2030-01-0{n + 1}T00:00:00+00:00')  # later rows are newer
    order = {}
    jobs = watcher.pending_triage(db, 100, order_counts=order)
    assert [job[0] for job in jobs] == ['tradera:7', 'v1|6|0', 'v1|5|0', 'v1|4|0', 'v1|3|0', 'v1|2|0', 'v1|1|0']
    assert order == dict(zip(watcher.TRIAGE_TIERS, (2, 1, 1, 1, 1, 1)))
    assert [job[0] for job in watcher.pending_triage(db, 3)] == ['tradera:7', 'v1|6|0', 'v1|5|0']


def test_text_check_without_body_measurements_still_goes_europe_first(db):
    add_listing(db, 'v1|1|0', 'Grey flannel trousers W44', 'US', '2030-01-02T00:00:00+00:00')
    add_listing(db, 'v1|2|0', 'Grey flannel trousers W44', 'IT', '2030-01-01T00:00:00+00:00')
    assert [job[0] for job in watcher.pending_triage(db, 10)] == ['v1|2|0', 'v1|1|0']


def http_error(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(f'{status}', response=response)


def analyse_with(monkeypatch, error, item_id='v1|1|0'):
    def fake_fetch(*args, **kwargs):
        raise error
    sent = []
    monkeypatch.setattr(watcher, '_fetch_full', fake_fetch)
    monkeypatch.setattr(measure, 'read_measurements', lambda photos, *a, **k: sent.append(photos) or ([], '{}'))
    result = watcher._analyze_one((item_id, 'Cord jacket', 'jacket', ['stored.jpg']), 'token', 'key', 'model')
    return result, sent


def test_ebay_refusing_stops_the_analysis_before_deepseek(monkeypatch):
    with pytest.raises(watcher.FetchStopped):
        analyse_with(monkeypatch, http_error(429))


def test_other_fetch_errors_leave_the_listing_in_the_queue(monkeypatch):
    for error in (http_error(500), requests.ConnectionError('offline')):
        with pytest.raises(watcher.FetchSkipped):
            analyse_with(monkeypatch, error)


def test_an_ended_ebay_listing_is_read_from_stored_photos_and_marked(monkeypatch):
    (photos, _, _, text, ended), sent = analyse_with(monkeypatch, http_error(404))
    assert ended and photos == ['stored.jpg'] and sent == [['stored.jpg']] and text == ''


def test_tradera_errors_behave_as_before_and_its_rate_limit_stops(monkeypatch):
    (_, _, _, _, ended), sent = analyse_with(monkeypatch, tradera.TraderaError('gone'), 'tradera:1')
    assert not ended and sent == [['stored.jpg']]
    with pytest.raises(watcher.FetchStopped):
        analyse_with(monkeypatch, tradera.RateLimited('slow down'), 'tradera:1')


@pytest.fixture
def deepseek(monkeypatch):
    sent = []
    monkeypatch.setattr(measure, 'api_key', lambda: 'key')
    monkeypatch.setattr(measure, 'model_name', lambda: 'model')
    monkeypatch.setattr(measure, 'read_measurements', lambda photos, *a, **k: sent.append(photos) or ([], '{}'))
    return sent


def test_without_ebay_access_ebay_listings_wait_and_nothing_goes_to_deepseek(db, deepseek, monkeypatch):
    add_listing(db, 'v1|1|0', 'Brown corduroy sport coat', 'GB', target='W048')
    db.commit()
    stats = watcher.analyze_pending(db, None, 10)
    assert stats['waiting_for_ebay'] == 1 and stats['analyzed'] == 0 and deepseek == []
    assert db.execute('SELECT COUNT(*) FROM listing_analysis').fetchone()[0] == 0


def test_a_429_mid_run_saves_nothing_for_the_refused_listing(db, deepseek, monkeypatch):
    add_listing(db, 'v1|1|0', 'Brown corduroy sport coat', 'GB', target='W048')
    db.commit()

    def refuse(*args, **kwargs):
        raise http_error(429)
    monkeypatch.setattr(watcher, '_fetch_full', refuse)
    stats = watcher.analyze_pending(db, 'token', 10)
    assert stats['analyzed'] == 0 and deepseek == []
    assert db.execute('SELECT COUNT(*) FROM listing_analysis').fetchone()[0] == 0


def test_thumbnail_only_analyses_are_queued_again_unless_the_listing_ended(db, monkeypatch):
    for item_id in ('v1|1|0', 'v1|2|0', 'v1|3|0', 'tradera:4'):
        add_listing(db, item_id, 'Brown corduroy sport coat', 'GB', target='W048')
    watcher.save_analysis(db, 'v1|1|0', ['thumb.jpg'], [], '{}', model='m')            # no listing text: eBay refused
    watcher.save_analysis(db, 'v1|2|0', ['a.jpg', 'b.jpg'], [], '{}', model='m', text='Pit to pit 24"')
    watcher.save_analysis(db, 'v1|3|0', ['thumb.jpg'], [], '{}', model='m')            # no text, but ended:
    db.execute("INSERT INTO listing_triage(item_id,status,checked_at) VALUES('v1|3|0','gone','2030-01-01')")
    watcher.save_analysis(db, 'tradera:4', ['t.jpg'], [], '{}', model='m')            # Tradera: unchanged rule
    db.execute('UPDATE listing_analysis SET materials_read=1')
    db.commit()
    monkeypatch.setattr(watcher, 'garment_types', lambda conn: {i: 'jacket' for i in ('v1|1|0', 'v1|2|0', 'v1|3|0', 'tradera:4')})
    assert [job[0] for job in watcher.pending_analysis(db, 10)] == ['v1|1|0']


def test_an_ended_listing_found_during_analysis_is_marked_gone(db, deepseek, monkeypatch):
    add_listing(db, 'v1|1|0', 'Brown corduroy sport coat', 'GB', target='W048')
    db.commit()

    def ended(*args, **kwargs):
        raise http_error(404)
    monkeypatch.setattr(watcher, '_fetch_full', ended)
    monkeypatch.setattr(watcher, 'listing_photos', lambda conn, item_id: ['stored.jpg'])
    stats = watcher.analyze_pending(db, 'token', 10)
    assert stats['analyzed'] == 1 and deepseek == [['stored.jpg']]
    assert db.execute("SELECT status FROM listing_triage WHERE item_id='v1|1|0'").fetchone() == (triage.GONE,)
    assert watcher.pending_analysis(db, 10) == []   # not fetched again
