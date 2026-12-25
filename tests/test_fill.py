"""Offline tests for filling each target to a shortlist of DeepSeek-checked finds (fill.py, watcher.fill_targets).
Synthetic listings and targets only; DeepSeek and eBay are mocked, nothing touches a real database."""
from unittest.mock import patch

import pytest

import fill
import measure
import style
import watcher

TARGETS = {'knitwear': {'pit_to_pit': (59.0, 62.0), 'length': (68.0, 72.0)},
           'jacket': {'pit_to_pit': (60.0, 62.0), 'shoulders': (46.0, 48.0), 'sleeve': (63.0, 65.0),
                      'back_length': (78.0, 81.0)}}
ITEMS = [{'id': 'K', 'category': 'Knitwear', 'name': 'Jumpers', 'enabled': True},
         {'id': 'J', 'category': 'Tailoring', 'name': 'Sport coats', 'enabled': True}]
FITS = {'K': [('pit_to_pit', 60.0), ('length', 70.0)], 'J': [('pit_to_pit', 61.0), ('shoulders', 47.0), ('back_length', 79.0)]}
MISSES = {'K': [('pit_to_pit', 52.0), ('length', 70.0)], 'J': [('pit_to_pit', 61.0), ('shoulders', 43.0), ('back_length', 79.0)]}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, 'DB', tmp_path / 'test.sqlite3')
    monkeypatch.setattr(watcher, 'catalog', lambda: ITEMS)
    monkeypatch.setattr(watcher.search_prefilter, 'load_config', lambda *a: {'enabled': False})
    monkeypatch.setattr(style, 'PREFERENCES', tmp_path / 'style_preferences.json')
    monkeypatch.setattr(watcher, 'EBAY_CALLS', {**watcher.EBAY_CALLS, 'max': 0, 'used': 0})
    with watcher.connect() as c:
        for kind, ranges in TARGETS.items():
            for name, (low, high) in ranges.items():
                c.execute('INSERT INTO fit_targets VALUES(?,?,?,?)', (kind, name, low, high))
        c.commit()
        yield c


def add(conn, item_id, target, readings=(), first_seen='2026-12-01'):
    conn.execute('''INSERT INTO listings(item_id,title,url,image_url,seller,price,currency,first_seen,last_seen)
        VALUES(?,?,?,?,?,?,?,?,?)''', (item_id, 'Listing ' + item_id, 'https://www.ebay.co.uk/itm/1',
                                       'https://i.ebayimg.com/images/g/a/s-l225.jpg', 's', 10.0, 'GBP', first_seen, first_seen))
    conn.execute('INSERT INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, target))
    for name, value in readings:  # what the text check read from the seller's own description
        conn.execute("""INSERT INTO listing_measurements(item_id,name,value_cm,raw_value,raw_unit,flat,source,confidence,
            verification_status) VALUES(?,?,?,?,'cm',1,'text','high','seller_unverified')""", (item_id, name, value, value))
    conn.commit()


B = ('back_length', 79.0, 'high', 'provisional')   # a back length inside the range


def row(name, value, confidence='high', status='provisional'):
    return (name, value, confidence, status)


# --- judging one checked listing ----------------------------------------------------------------

@pytest.mark.parametrize('readings, expected', [
    ([row('pit_to_pit', 61), row('shoulders', 47), B], fill.FOUND),
    ([row('pit_to_pit', 62.8), row('shoulders', 47), B], fill.FOUND),                 # 0.8 cm too wide: can be taken in
    ([row('pit_to_pit', 61), row('shoulders', 47), row('sleeve', 68), B], fill.FOUND),  # 3 cm too long: can be shortened
    ([row('pit_to_pit', 61), row('shoulders', 47), row('back_length', 77)], fill.NEAR),  # 1 cm too short: can't be fixed
    ([row('pit_to_pit', 61), row('shoulders', 47), row('sleeve', 62.5), B], fill.FOUND),   # 0.5 cm short: within the fix
    ([row('pit_to_pit', 61), row('shoulders', 47), row('sleeve', 59)], fill.MISS),      # 4 cm too short
    ([row('pit_to_pit', 61), row('shoulders', 48.8), B], fill.NEAR),                  # shoulders just outside
    ([row('pit_to_pit', 61), row('shoulders', 43)], fill.MISS),
    ([row('pit_to_pit', 61)], fill.UNKNOWN),                                       # shoulders not read
    ([row('pit_to_pit', 61), row('shoulders', 47)], fill.UNKNOWN),                # back length not read: may be too short
    ([row('pit_to_pit', 61), row('shoulders', 47), row('back_length', 77.5)], fill.NEAR),  # 0.5 cm short: never a find
    ([row('pit_to_pit', 61), row('shoulders', 43, 'low')], fill.UNKNOWN),           # an uncertain read is ignored
])
def test_status_of_a_checked_jacket(readings, expected):
    assert fill.status('jacket', readings, TARGETS) == expected


def test_knitwear_just_outside_is_never_a_find():
    assert fill.status('knitwear', [row('pit_to_pit', 60), row('length', 67.5)], TARGETS) == fill.NEAR
    assert fill.status('knitwear', [row('pit_to_pit', 60), row('length', 69)], TARGETS) == fill.FOUND


def test_no_range_set_means_nothing_to_count():
    assert fill.status('shirt', [row('collar', 40)], TARGETS) == fill.UNKNOWN


# --- counting finds -----------------------------------------------------------------------------

def analysed(conn, item_id, readings):
    """As if DeepSeek had read the listing: seller numbers replaced by the analysis's readings."""
    watcher.save_analysis(conn, item_id, ['https://i.ebayimg.com/images/g/a/s-l1600.jpg'],
                          [{'name': n, 'value_cm': v, 'raw_value': v, 'raw_unit': 'cm', 'flat': True,
                            'source': 'photo 1', 'confidence': 'high', 'note': ''} for n, v in readings], raw='{}',
                          model='mock')
    conn.commit()


def test_only_checked_listings_count_and_closed_ones_never(conn):
    add(conn, 'v1|1|0', 'K', FITS['K'])                 # the seller's numbers fit, but DeepSeek hasn't checked it
    add(conn, 'v1|2|0', 'K')
    analysed(conn, 'v1|2|0', FITS['K'])                 # checked and fits
    add(conn, 'v1|3|0', 'K')
    analysed(conn, 'v1|3|0', FITS['K'])
    conn.execute("INSERT INTO listing_reviews VALUES('v1|3|0','purchased','')")
    add(conn, 'v1|4|0', 'K')
    analysed(conn, 'v1|4|0', FITS['K'])
    conn.execute("INSERT INTO listing_triage(item_id,status,checked_at) VALUES('v1|4|0','gone','t')")
    add(conn, 'v1|5|0', 'K', [('pit_to_pit', 60.0), ('length', 70.0)])
    conn.execute("UPDATE listing_measurements SET verification_status='human_verified' WHERE item_id='v1|5|0'")
    add(conn, 'v1|6|0', 'J')
    analysed(conn, 'v1|6|0', MISSES['J'])
    conn.commit()
    counts = fill.count_finds(conn, ITEMS, measure.garment_type_for)
    assert counts['K'][fill.FOUND] == 2                 # v1|2 by DeepSeek, v1|5 checked by you
    assert counts['J'] == {fill.FOUND: 0, fill.NEAR: 0, fill.MISS: 1, fill.UNKNOWN: 0}


# --- planning a round ---------------------------------------------------------------------------

def test_each_target_asks_for_what_it_lacks_within_the_caps():
    assert fill.plan_round({'A': 7, 'B': 10, 'C': 0}, {}, goal=10, max_per_target=20, left=100) == {'C': 10, 'A': 3}
    assert fill.plan_round({'C': 0}, {'C': 18}, goal=10, max_per_target=20, left=100) == {'C': 2}
    assert fill.plan_round({'C': 0}, {}, goal=10, exhausted={'C'}) == {}


def test_the_run_cap_is_shared_rather_than_used_by_the_first_target():
    plan = fill.plan_round({'A': 0, 'B': 0, 'C': 8}, {}, goal=10, max_per_target=20, left=5)
    assert sum(plan.values()) == 5 and plan['A'] == 2 and plan['B'] == 2 and plan['C'] == 1


# --- the fill loop, DeepSeek and eBay mocked ----------------------------------------------------

def fake_analysis(results):
    """_analyze_one stand-in: returns the readings listed for each item id, counting the calls."""
    calls = []

    def analyse(job, access_token, key, model, check_brand=True):
        calls.append(job[0])
        readings = [{'name': n, 'value_cm': v, 'raw_value': v, 'raw_unit': 'cm', 'flat': True, 'source': 'photo 1',
                     'confidence': 'high', 'note': ''} for n, v in results[job[0]]]
        return job[3] or ['https://i.ebayimg.com/images/g/a/s-l1600.jpg'], readings, '{}', 'text', False
    return analyse, calls


def run_fill(conn, results, **kwargs):
    analyse, calls = fake_analysis(results)
    with patch.object(measure, 'api_key', return_value='key'), patch.object(watcher, '_analyze_one', side_effect=analyse):
        result = watcher.fill_targets(conn, 'token', ITEMS, workers=1, **kwargs)
    return result, calls


def test_yes_listings_are_checked_first_and_the_run_stops_at_the_goal(conn):
    results = {}
    for n in range(4):                                            # text-check yes: seller's numbers fit
        add(conn, f'v1|y{n}|0', 'K', FITS['K'], first_seen=f'2026-12-0{n + 1}')
        results[f'v1|y{n}|0'] = FITS['K']
    for n in range(6):                                            # maybe: nothing stated
        add(conn, f'v1|m{n}|0', 'K', first_seen=f'2026-11-1{n}')
        results[f'v1|m{n}|0'] = FITS['K'] if n % 2 else MISSES['K']
    result, calls = run_fill(conn, results, goal=4)
    assert set(calls) == {f'v1|y{n}|0' for n in range(4)}        # four yes, all confirmed: no maybe needed
    assert result['rounds'] == 1 and '4 funn' in result['targets']['K'] and 'målet nådd' in result['targets']['K']


def test_too_few_confirmed_sends_more_candidates_until_the_goal(conn):
    results = {}
    for n in range(3):
        add(conn, f'v1|y{n}|0', 'K', FITS['K'])
        results[f'v1|y{n}|0'] = MISSES['K'] if n == 0 else FITS['K']   # DeepSeek finds one yes too narrow
    for n in range(8):
        add(conn, f'v1|m{n}|0', 'K', first_seen=f'2026-11-1{n}')
        results[f'v1|m{n}|0'] = FITS['K'] if n < 5 else MISSES['K']
    result, calls = run_fill(conn, results, goal=5)
    assert set(calls[:3]) == {f'v1|y{n}|0' for n in range(3)}  # the yes listings go first
    assert fill.count_finds(conn, ITEMS, measure.garment_type_for)['K'][fill.FOUND] == 5
    # Round 1: 3 yes (2 fit) + the 2 newest maybe (both miss); round 2: 3 maybe (2 fit); round 3: the 1 still lacking.
    assert calls[3:] == ['v1|m7|0', 'v1|m6|0', 'v1|m5|0', 'v1|m4|0', 'v1|m3|0', 'v1|m2|0'] and result['rounds'] == 3
    assert 'v1|m1|0' not in calls and 'målet nådd' in result['targets']['K']


def test_unalterable_near_misses_never_fill_the_shortlist(conn):
    add(conn, 'v1|1|0', 'J', FITS['J'])
    add(conn, 'v1|2|0', 'J', FITS['J'])
    results = {'v1|1|0': FITS['J'][:2] + [('back_length', 77.0)],      # 1 cm too short in the back
               'v1|2|0': FITS['J'] + [('sleeve', 59.0)]}            # 4 cm too short in the sleeve
    result, calls = run_fill(conn, results, goal=10)
    assert len(calls) == 2
    assert '0 funn' in result['targets']['J'] and 'ingen flere kandidater' in result['targets']['J']


def test_caps_bound_the_number_of_deepseek_checks(conn):
    results = {}
    for n in range(30):
        add(conn, f'v1|m{n:02d}|0', 'K')
        results[f'v1|m{n:02d}|0'] = MISSES['K']
    result, calls = run_fill(conn, results, goal=10, max_checks=100, max_per_target=12)
    assert len(calls) == 12 and 'taket på 12 sjekker' in result['targets']['K']
    conn.execute('DELETE FROM listing_analysis')
    result, calls = run_fill(conn, results, goal=10, max_checks=7, max_per_target=20)
    assert len(calls) == 7


def test_the_ebay_call_budget_bounds_the_checks(conn, monkeypatch):
    for n in range(10):
        add(conn, f'v1|m{n}|0', 'K')
    monkeypatch.setitem(watcher.EBAY_CALLS, 'max', 3)
    result, calls = run_fill(conn, {f'v1|m{n}|0': MISSES['K'] for n in range(10)}, goal=10)
    assert len(calls) == 3


def test_text_no_and_rejected_listings_are_not_used_to_fill(conn):
    add(conn, 'v1|1|0', 'K', MISSES['K'])                                     # text-check no
    add(conn, 'v1|2|0', 'K')
    conn.execute("INSERT INTO listing_reviews VALUES('v1|2|0','rejected','')")
    conn.commit()
    result, calls = run_fill(conn, {}, goal=10)
    assert calls == [] and 'ingen flere kandidater' in result['targets']['K']


def test_a_deepseek_refusal_stops_the_whole_fill(conn):
    for n in range(5):
        add(conn, f'v1|m{n}|0', 'K')
    with patch.object(measure, 'api_key', return_value='key'), \
            patch.object(watcher, '_analyze_one', side_effect=measure.AuthError('no credit')):
        result = watcher.fill_targets(conn, 'token', ITEMS, workers=1, goal=10)
    assert result['rounds'] == 1 and 'no credit' in result['stopped']


def test_without_a_deepseek_key_nothing_is_sent(conn):
    add(conn, 'v1|1|0', 'K', FITS['K'])
    with patch.object(measure, 'api_key', return_value=''), patch.object(watcher, '_analyze_one') as analyse:
        result = watcher.fill_targets(conn, 'token', ITEMS)
    assert not analyse.called and result['checks'] == 0


def test_a_failed_listing_is_not_retried_within_the_same_run(conn):
    add(conn, 'v1|1|0', 'K')
    add(conn, 'v1|2|0', 'K')

    def analyse(job, *args, **kwargs):
        if job[0] == 'v1|1|0':
            raise measure.AnalysisError('model said nothing')
        return job[3], [], '{}', '', False
    with patch.object(measure, 'api_key', return_value='key'), patch.object(watcher, '_analyze_one', side_effect=analyse) as mock:
        watcher.fill_targets(conn, 'token', ITEMS, workers=1, goal=10)
    assert sorted(call.args[0][0] for call in mock.call_args_list) == ['v1|1|0', 'v1|2|0']
