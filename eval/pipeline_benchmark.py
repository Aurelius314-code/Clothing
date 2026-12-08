"""Offline pipeline benchmark: search -> analysis queue -> shortlist, on frozen synthetic listings.

Nothing leaves the machine. eBay, photo downloads and DeepSeek are replaced by a fake network that
answers from eval/fixtures/pipeline_fixture.json and sleeps a modelled latency per call, so the
thread pool and the analysis budget behave as they do live. The database is a temporary file; the
app's wardrobe.json, search filters, .env and wardrobe.sqlite3 are never read or written.

What it measures: API calls of each kind, photos downloaded, model calls and request size, elapsed
time, how the analysis budget is spent, how many truly fitting listings reach the top of the
"Beste" ordering, fitting listings pushed below unknown ones, and stored measurement errors.

What it does NOT measure: DeepSeek's reading accuracy. The model replies are part of the fixture,
so this compares the pipeline around the model (queueing, parsing, gating, ranking), not the model.
Token counts need a live run (DeepSeek reports them); offline only request size is counted.

Run from the project folder:
    python eval/pipeline_benchmark.py                       # this checkout
    python eval/pipeline_benchmark.py --compare ../other    # this checkout and another one, same fixture
    python eval/pipeline_benchmark.py --write-fixture       # regenerate the frozen fixture (deterministic)
"""
import argparse
import contextlib
import importlib
import importlib.util
import inspect
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from unittest import mock

EVAL_DIR = Path(__file__).resolve().parent
FIXTURE = EVAL_DIR / 'fixtures' / 'pipeline_fixture.json'
# Modelled seconds per call. Assumptions, not measurements: calibrate them against the
# "elapsed_seconds" a live run prints, then pass --latency model=... etc.
LATENCY = {'token': 0.3, 'search': 0.8, 'detail': 0.6, 'photo': 0.15, 'model': 10.0}
TOP_K = 10
TOLERANCE_CM = 1.0


# --- Frozen fixture -----------------------------------------------------------------------------

def make_fixture(seed=20261208):
    """Deterministic synthetic listings. No real listing, seller or personal measurement."""
    rnd = random.Random(seed)
    # Generic ranges for the benchmark only, deliberately not anybody's own measurements.
    targets = {'knitwear': {'pit_to_pit': [55, 58], 'length': [66, 70]},
               'jacket': {'pit_to_pit': [54, 57], 'shoulders': [45, 47]}}
    wardrobe = [
        {'id': 'HK001', 'category': 'Knitwear', 'name': 'Fine heritage knitwear (benchmark)', 'target_quantity': 3,
         'owned_quantity': 0, 'priority': 1, 'optional': True, 'enabled': True, 'notes': '',
         'search_terms': ['lockie jumper', 'lambswool cardigan', 'cashmere jumper']},
        {'id': 'KS01', 'category': 'Knitwear', 'name': 'Shetland crewnecks (benchmark)', 'target_quantity': 2,
         'owned_quantity': 0, 'priority': 2, 'optional': False, 'enabled': True, 'notes': '',
         'search_terms': ['shetland crewneck']},
        {'id': 'TJ01', 'category': 'Tailoring', 'name': 'Cord sport coat (benchmark)', 'target_quantity': 1,
         'owned_quantity': 0, 'priority': 1, 'optional': False, 'enabled': True, 'notes': '',
         'search_terms': ['cord jacket']},
    ]
    knit_titles = ['William Lockie lambswool jumper', 'Alan Paine merino cardigan', 'Pringle cashmere jumper',
                   'Hawico cashmere crew neck', 'Braemar lambswool jumper', 'John Smedley merino jumper',
                   'Grey wool jumper', 'Chunky knit cardigan', 'Mens jumper size L', 'Vintage knitted sweater',
                   'Lyle and Scott lambswool jumper made in Scotland', 'Cardigan shawl collar']
    cases = (['text_flat'] * 6 + ['text_round'] * 2 + ['text_no_unit'] + ['photo_verified'] * 4 +
             ['photo_ambiguous'] * 3 + ['size_only'] * 4)
    items, searches, replies, truth = {}, {}, {}, {}
    number = 0

    def listing(title, kind, case, fits):
        nonlocal number
        number += 1
        item_id = f'v1|9{number:08d}|0'
        lo_p, hi_p = targets[kind]['pit_to_pit']
        if kind == 'knitwear':
            lo_l, hi_l = targets[kind]['length']
            pit = rnd.uniform(lo_p + 0.4, hi_p - 0.4) if fits else rnd.choice([rnd.uniform(48, lo_p - 2.5), rnd.uniform(hi_p + 2.5, 66)])
            other = ('length', rnd.uniform(lo_l + 0.5, hi_l - 0.5) if fits else rnd.uniform(60, 74))
        else:
            lo_s, hi_s = targets[kind]['shoulders']
            pit = rnd.uniform(lo_p + 0.4, hi_p - 0.4) if fits else rnd.uniform(hi_p + 2.5, 64)
            other = ('shoulders', rnd.uniform(lo_s + 0.3, hi_s - 0.3) if fits else rnd.uniform(hi_s + 2, 52))
        dims = {'pit_to_pit': round(pit, 1), other[0]: round(other[1], 1)}
        photos = [f'https://i.ebayimg.com/images/g/BENCH{number:04d}p{p}/s-l1600.jpg' for p in range(rnd.randint(3, 9))]
        inch = lambda cm: round(cm / 2.54 * 2) / 2  # sellers round to half an inch  # noqa: E731
        text, measurements = '', []
        if case == 'text_flat':
            text = ' '.join(f'{n.replace("_", " ")} {inch(v)} in' for n, v in dims.items())
            measurements = [{'name': n, 'value': inch(v), 'unit': 'in', 'flat': True, 'source': 'text', 'confidence': 'high',
                             'note': ''} for n, v in dims.items()]
        elif case == 'text_round':
            text = f'Chest {inch(dims["pit_to_pit"] * 2)} inches'
            measurements = [{'name': 'pit_to_pit', 'value': inch(dims['pit_to_pit'] * 2), 'unit': 'in', 'flat': False,
                             'source': 'text', 'confidence': 'medium', 'note': 'all the way round'}]
        elif case == 'text_no_unit':
            # The seller means cm but gives no unit; the modelled reply assumes inches (a known risk).
            text = f'Pit to pit {round(dims["pit_to_pit"])}'
            measurements = [{'name': 'pit_to_pit', 'value': round(dims['pit_to_pit']), 'unit': 'in', 'flat': True,
                             'source': 'text', 'confidence': 'medium', 'note': 'no unit given'}]
        elif case in ('photo_verified', 'photo_ambiguous'):
            ok = case == 'photo_verified'
            measurements = [{'name': n, 'value': round(v + (rnd.uniform(-0.6, 0.6) if ok else rnd.uniform(-4, 4)), 1),
                             'unit': 'cm', 'flat': True, 'source': f'photo {i + 2}', 'confidence': 'high' if ok else 'low',
                             'start_visible': ok, 'end_visible': ok, 'scale_legible': True,
                             'evidence_status': 'verified' if ok else 'ambiguous', 'note': ''}
                            for i, (n, v) in enumerate(dims.items())]
        elif case == 'size_only':
            text = 'Size L'
        fibre = 'cashmere' if 'cashmere' in title.lower() else 'lambswool' if 'lambswool' in title.lower() else 'wool'
        items[item_id] = {
            'itemId': item_id, 'title': title, 'itemWebUrl': f'https://www.ebay.co.uk/itm/9{number:08d}',
            'image': {'imageUrl': photos[0]}, 'additionalImages': [{'imageUrl': u} for u in photos[1:]],
            'price': {'value': str(rnd.randint(25, 140)), 'currency': 'GBP'}, 'buyingOptions': ['FIXED_PRICE'],
            'itemLocation': {'country': 'GB'}, 'seller': {'username': f'bench_seller_{number % 7}'},
            'shippingOptions': [{'shippingCost': {'value': '18.00', 'currency': 'GBP'}}],
            'localizedAspects': [{'name': 'Material', 'value': fibre.title()}],
            'description': text,
        }
        replies[item_id] = json.dumps({'measurements': measurements, 'materials': [
            {'part': 'shell', 'fibre': fibre, 'percent': 100, 'source': 'text', 'confidence': 'high'}]})
        truth[item_id] = {'garment_type': kind, 'fits': fits, 'case': case, 'measurements': dims}
        return item_id

    for query in wardrobe[0]['search_terms']:
        results = []
        for k in range(16):
            case = cases[(k + len(searches) * 5) % len(cases)]
            title = f'{knit_titles[(k * 5 + len(searches)) % len(knit_titles)]} #{number + 1}'
            results.append(listing(title, 'knitwear', case, fits=rnd.random() < 0.35))
        searches[query] = results
    # The same listing is often found by more than one query.
    searches['cashmere jumper'] += searches['lockie jumper'][:3]
    searches['lambswool cardigan'] += searches['lockie jumper'][3:5]
    searches['shetland crewneck'] = [listing(f'Shetland wool crewneck #{number + 1}', 'knitwear', cases[k % len(cases)],
                                             fits=rnd.random() < 0.3) for k in range(10)]
    searches['cord jacket'] = [listing(f'Corduroy sport coat 42R #{number + 1}', 'jacket',
                                       ['text_flat', 'size_only', 'photo_verified'][k % 3], fits=rnd.random() < 0.3)
                               for k in range(24)]
    hk = [i for q in wardrobe[0]['search_terms'] for i in searches[q]]
    existing = {
        # An earlier full run stored these; the jackets are newer than the knitwear.
        'first_seen': {**{i: '2026-12-01T08:00:00Z' for i in hk}, **{i: '2026-12-07T08:00:00Z' for i in searches['cord jacket']},
                       **{i: '2026-11-20T08:00:00Z' for i in searches['shetland crewneck']}},
        'matches': {**{i: 'HK001' for i in hk}, **{i: 'TJ01' for i in searches['cord jacket']},
                    **{i: 'KS01' for i in searches['shetland crewneck']}},
        'reviews': {hk[1]: 'purchased', hk[7]: 'purchased', hk[12]: 'rejected', hk[20]: 'rejected'},
        # Analysed before fabric reading existed: due for one more analysis.
        'legacy_analysed': [hk[1], hk[7], hk[30]],
    }
    return {'about': 'Synthetic benchmark listings. Not real listings, sellers or personal measurements.',
            'seed': seed, 'wardrobe': wardrobe, 'targets': targets, 'searches': searches, 'items': items,
            'replies': replies, 'truth': truth, 'existing': existing}


# --- Fake network -------------------------------------------------------------------------------

class FakeNetwork:
    """Answers the app's requests.get/requests.post from the fixture and counts every call."""

    def __init__(self, fixture, scale):
        self.fx, self.scale = fixture, scale
        self.counts, self.lock = Counter(), threading.Lock()
        self.by_title = {item['title']: item_id for item_id, item in fixture['items'].items()}

    def _wait(self, kind, amount=1):
        with self.lock:
            self.counts[kind] += amount
        if self.scale:
            time.sleep(LATENCY[kind] * self.scale)

    def get(self, url, headers=None, params=None, timeout=None, **_):
        if url.startswith('https://api.ebay.com/buy/browse/v1/item_summary/search'):
            self._wait('search')
            found = self.fx['searches'].get(params['q'], [])
            page = found[params['offset']:params['offset'] + params['limit']]
            return _Response({'itemSummaries': [self._summary(i) for i in page]})
        if url.startswith('https://api.ebay.com/buy/browse/v1/item/'):
            self._wait('detail')
            item_id = url.rsplit('/', 1)[1].replace('%7C', '|')
            return _Response(self.fx['items'][item_id]) if item_id in self.fx['items'] else _Response({}, 404)
        if url.startswith('https://i.ebayimg.com/'):
            self._wait('photo')
            with self.lock:
                self.counts['photo_bytes'] += 2048
            return _Response(b'\xff\xd8 synthetic jpeg', headers={'Content-Type': 'image/jpeg'})
        raise AssertionError(f'unexpected GET in benchmark: {url}')

    def post(self, url, headers=None, json=None, data=None, timeout=None, **_):
        if url.startswith('https://api.ebay.com/identity/'):
            self._wait('token')
            return _Response({'access_token': 'benchmark-token'})
        if url.startswith('https://api.deepseek.com/'):
            content = json['messages'][0]['content']
            texts = [c['text'] for c in content if c['type'] == 'text']
            title = re.search(r'Listing title: (.*)', texts[0]).group(1).strip()
            with self.lock:
                self.counts['images_sent'] += sum(c['type'] == 'image_url' for c in content)
                self.counts['prompt_chars'] += sum(map(len, texts))
            self._wait('model')
            reply = self.fx['replies'][self.by_title[title]]
            return _Response({'choices': [{'message': {'content': reply}}]})
        raise AssertionError(f'unexpected POST in benchmark: {url}')

    def _summary(self, item_id):
        item = self.fx['items'][item_id]
        return {k: item[k] for k in ('itemId', 'title', 'itemWebUrl', 'image', 'price', 'buyingOptions', 'itemLocation',
                                     'seller', 'shippingOptions')}


class _Response:
    def __init__(self, body, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}
        self.content = body if isinstance(body, bytes) else b''
        self.text = '' if isinstance(body, bytes) else json.dumps(body)

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f'{self.status_code}')


# --- Scenarios ----------------------------------------------------------------------------------

def _seed_existing(conn, fx):
    ex = fx['existing']
    for item_id, wid in ex['matches'].items():
        item = fx['items'][item_id]
        conn.execute("""INSERT INTO listings(item_id,title,url,image_url,price,currency,first_seen,last_seen,item_country)
            VALUES(?,?,?,?,?,?,?,?,'GB')""", (item_id, item['title'], item['itemWebUrl'], item['image']['imageUrl'],
                                              float(item['price']['value']), 'GBP', ex['first_seen'][item_id],
                                              ex['first_seen'][item_id]))
        conn.execute('INSERT INTO matches(item_id,wardrobe_id) VALUES(?,?)', (item_id, wid))
    for item_id, status in ex['reviews'].items():
        conn.execute("INSERT INTO listing_reviews(item_id,status,notes) VALUES(?,?,'')", (item_id, status))
    for item_id in ex['legacy_analysed']:
        conn.execute("INSERT INTO listing_analysis(item_id,status,analyzed_at,attempts,materials_read) "
                     "VALUES(?,'ok','2026-10-01',1,0)", (item_id,))
    conn.commit()


def run_scenario(name, fx, scale, analyze_limit, search):
    import watcher
    import fit
    shortlist = importlib.import_module('shortlist') if importlib.util.find_spec('shortlist') else None
    net = FakeNetwork(fx, scale)
    env = {'DEEPSEEK_API_KEY': 'benchmark-dummy', 'DEEPSEEK_MODEL': 'benchmark', 'EBAY_SHIP_TO_COUNTRY': 'NO',
           'SWEDISH_PICKUP': '', 'STRICT_PHOTO_EVIDENCE': '', 'TRADERA_APP_ID': '', 'TRADERA_APP_KEY': '',
           'EBAY_CLIENT_ID': 'benchmark', 'EBAY_CLIENT_SECRET': 'benchmark'}
    scope = ['HK001']
    with contextlib.ExitStack() as stack:
        tmp = Path(tempfile.mkdtemp(prefix='pipeline-bench-'))
        stack.callback(shutil.rmtree, tmp, ignore_errors=True)  # runs after the connection is closed
        stack.enter_context(mock.patch.dict(os.environ, env))
        stack.enter_context(mock.patch('requests.get', net.get))
        stack.enter_context(mock.patch('requests.post', net.post))
        stack.enter_context(mock.patch('requests.Session.request', side_effect=AssertionError('unmocked network call')))
        stack.enter_context(mock.patch.object(watcher, 'DB', tmp / 'bench.sqlite3'))
        stack.enter_context(mock.patch.object(watcher, 'catalog', lambda: json.loads(json.dumps(fx['wardrobe']))))
        conn = stack.enter_context(contextlib.closing(watcher.connect()))
        with conn:
            conn.executemany('INSERT INTO fit_targets(garment_type,name,min_cm,max_cm) VALUES(?,?,?,?)',
                             [(k, n, lo, hi) for k, ranges in fx['targets'].items() for n, (lo, hi) in ranges.items()])
            _seed_existing(conn, fx) if not search else None
            started = time.perf_counter()
            token = watcher.token()
            search_stats = prefilter = {}
            if search:  # as `watcher.py --only HK001 --source ebay`
                wanted = [x for x in fx['wardrobe'] if x['id'] in scope]
                search_stats, prefilter = watcher.search_ebay(conn, token, wanted, 40, {}, 0)
            kwargs = {'wardrobe_ids': set(scope)} if 'wardrobe_ids' in inspect.signature(watcher.analyze_pending).parameters else {}
            with open(os.devnull, 'w') as quiet, contextlib.redirect_stdout(quiet):
                stats = watcher.analyze_pending(conn, token, analyze_limit, **kwargs)
            elapsed = time.perf_counter() - started
            result = _score(conn, fx, watcher, fit, shortlist, scope, net, stats, search_stats, prefilter)
    result.update({'scenario': name, 'analysis_scoped': bool(kwargs), 'wall_seconds': round(elapsed, 2),
                   'modelled_seconds': round(elapsed / scale, 1) if scale else None})
    return result


def _score(conn, fx, watcher, fit, shortlist, scope, net, stats, search_stats, prefilter):
    truth = fx['truth']
    analysed = [i for (i,) in conn.execute("SELECT item_id FROM listing_analysis WHERE status='ok' AND materials_read=1")]
    matches = dict(conn.execute('SELECT item_id, wardrobe_id FROM matches'))
    reviews = dict(conn.execute('SELECT item_id, status FROM listing_reviews'))
    in_scope = [i for i in analysed if matches.get(i) in scope]
    types = watcher.garment_types(conn)
    verdicts = fit.all_verdicts(conn, types)
    candidates = [i for (i,) in conn.execute('SELECT item_id FROM listings ORDER BY first_seen DESC')
                  if matches.get(i) in scope and reviews.get(i, 'unreviewed') in ('unreviewed', 'saved')]
    if shortlist:  # the "Beste kandidater først" order of this version
        ranks = shortlist.all_ranks(conn, types, verdicts)
        ordered = sorted(candidates, key=lambda i: ranks.get(i, (5, 0)))
        pushed_down = {i for i in candidates if ranks.get(i, (5, 0))[0] >= 6}
    else:  # "Beste treff først" before the shortlist: traffic light only
        ordered = sorted(candidates, key=lambda i: fit.RANK[verdicts[i].colour])
        pushed_down = {i for i in candidates if verdicts[i].colour == fit.RED}
    fitting = [i for i in candidates if truth[i]['fits']]
    errors, within, unsupported, by_source = [], 0, 0, Counter()
    for item_id, name, value, source, status, confidence in conn.execute(
            'SELECT item_id,name,value_cm,source,verification_status,confidence FROM listing_measurements'):
        real = truth.get(item_id, {}).get('measurements', {}).get(name)
        by_source['text' if source == 'text' else 'photo'] += 1
        if real is None:
            unsupported += 1
        elif abs(real - value) <= TOLERANCE_CM:
            within += 1
        else:
            errors.append({'item_id': item_id, 'name': name, 'stored_cm': value, 'true_cm': real,
                           'case': truth[item_id]['case'], 'status': status, 'confidence': confidence})
    return {
        'api_calls': {k: net.counts[k] for k in ('token', 'search', 'detail', 'photo', 'model')},
        'request_size': {'images_sent': net.counts['images_sent'], 'prompt_chars': net.counts['prompt_chars'],
                         'tokens': 'not available offline (DeepSeek reports usage on live runs)'},
        'search': {'returned': prefilter.get('returned', 0), 'eligible': prefilter.get('accepted', 0),
                   'new': search_stats.get('new', 0), 'seen_again': search_stats.get('seen', 0)},
        'analysis': {'queued': stats.get('queued', stats.get('analyzed', 0) + stats.get('failed', 0)),
                     'analysed': len(analysed), 'in_scope': len(in_scope),
                     'off_scope': len(analysed) - len(in_scope),
                     'purchased_or_rejected': sum(reviews.get(i) in ('purchased', 'rejected') for i in analysed),
                     'fitting_in_scope_analysed': sum(truth[i]['fits'] for i in in_scope if i in truth)},
        'shortlist': {'candidates': len(candidates), 'truly_fitting': len(fitting),
                      f'fitting_in_top_{TOP_K}': sum(truth[i]['fits'] for i in ordered[:TOP_K]),
                      'fitting_pushed_below_unknown': sorted(i for i in fitting if i in pushed_down)},
        # Low-confidence readings are shown as "sjekk bildet" and never colour or rank a listing.
        'measurements': {'stored': within + len(errors) + unsupported, 'within_1cm': within, 'errors': errors,
                         'errors_used_for_ranking': sum(e['confidence'] in ('high', 'medium') for e in errors),
                         'not_in_listing': unsupported, 'by_source': dict(by_source)},
    }


def run(scale, analyze_limit):
    fx = json.loads(FIXTURE.read_text(encoding='utf-8'))
    return [run_scenario('search_then_analyse', fx, scale, analyze_limit, search=True),
            run_scenario('analysis_only_catch_up', fx, scale, analyze_limit, search=False)]


def _print(label, results):
    for r in results:
        a, s, m = r['analysis'], r['shortlist'], r['measurements']
        print(f"[{label}] {r['scenario']}: calls {r['api_calls']} | images {r['request_size']['images_sent']} | "
              f"{r['wall_seconds']} s wall, ~{r['modelled_seconds']} s modelled")
        print(f"    analysed {a['analysed']} (in scope {a['in_scope']}, off scope {a['off_scope']}, purchased/rejected "
              f"{a['purchased_or_rejected']}, fitting found {a['fitting_in_scope_analysed']}) | top {TOP_K}: "
              f"{s[f'fitting_in_top_{TOP_K}']}/{s['truly_fitting']} fitting | pushed down: {len(s['fitting_pushed_below_unknown'])} "
              f"| readings {m['stored']} ({m['within_1cm']} within 1 cm, {len(m['errors'])} off of which "
              f"{m['errors_used_for_ranking']} not flagged uncertain, {m['not_in_listing']} unsupported)")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--repo', type=Path, default=EVAL_DIR.parent, help='checkout whose app modules to benchmark')
    parser.add_argument('--compare', type=Path, help='also run the same fixture against this other checkout')
    parser.add_argument('--scale', type=float, default=0.02, help='fraction of the modelled latency actually slept (0 = none)')
    parser.add_argument('--analyze-limit', type=int, default=12)
    parser.add_argument('--latency', nargs='*', default=[], metavar='KIND=SECONDS', help='override, e.g. model=14 photo=0.2')
    parser.add_argument('--json', action='store_true', help='print the full results as JSON')
    parser.add_argument('--write-fixture', action='store_true', help='regenerate the frozen fixture')
    args = parser.parse_args()
    for pair in args.latency:
        kind, value = pair.split('=')
        LATENCY[kind] = float(value)
    if args.write_fixture:
        FIXTURE.parent.mkdir(exist_ok=True)
        FIXTURE.write_text(json.dumps(make_fixture(), indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
        print('wrote', FIXTURE)
        return
    if args.compare:
        outputs = {}
        for repo in (args.repo, args.compare):
            cmd = [sys.executable, __file__, '--repo', str(repo), '--scale', str(args.scale),
                   '--analyze-limit', str(args.analyze_limit), '--json', '--latency', *[f'{k}={v}' for k, v in LATENCY.items()]]
            outputs[str(repo)] = json.loads(subprocess.run(cmd, check=True, capture_output=True, text=True).stdout)
        for repo, results in outputs.items():
            _print(Path(repo).resolve().name, results)
        return
    sys.path.insert(0, str(args.repo.resolve()))
    os.chdir(args.repo)
    results = run(args.scale, args.analyze_limit)
    if args.json:
        print(json.dumps(results, ensure_ascii=False))
    else:
        _print(args.repo.resolve().name, results)


if __name__ == '__main__':
    main()
