"""How much the text-first sieve (triage.py) would have saved on listings DeepSeek has already analysed.

Run on a COPY of your database (nothing is written, no API or model calls):

    python eval/triage_benchmark.py path/to/copy/wardrobe.sqlite3 path/to/wardrobe.json

For every listing analysed with its seller text stored, it replays two queue orders over the same listings:

- before: newest first, as the analysis queue worked until the text check
- after:  the text check's order (yes, then maybe by evidence and learned size label, no left out)

and counts how many fits each order finds within the first N analyses. A fit is a listing whose key
measurements, after analysis, are known and inside your ranges (discovery rank 1). Two definitions:

- seller: only seller-stated or checked numbers count (what the shortlist trusts)
- incl. photo: confident photo estimates count too (fits only visible on a tape in a photo)

Size labels are learned with two-fold cross-validation, so a listing's own measurements never rank it. Prints
counts only: no titles, prices or measurements, so the output can be shared.
"""
import json
import random
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fit  # noqa: E402
import shortlist  # noqa: E402
import triage  # noqa: E402
import watcher  # noqa: E402

CUTS = (20, 40, 80, 160, 320)


def is_fit(kind, readings, targets, with_photos):
    rows = [(n, v, c, 'seller_unverified' if with_photos and s == 'provisional' else s) for n, v, c, s in readings]
    return shortlist.discovery_rank(kind, rows, targets, fit.Verdict(fit.GREY, [], {})) == 1


def main(db_path, wardrobe_path, seed=1):
    items = json.loads(Path(wardrobe_path).read_text(encoding='utf-8'))['items']
    conn = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    types = watcher.garment_types(conn, items)
    targets = fit.load_targets(conn)
    stored = {}
    for item_id, name, value, confidence, status in conn.execute(
            'SELECT item_id,name,value_cm,confidence,verification_status FROM listing_measurements'):
        stored.setdefault(item_id, []).append((name, value, confidence, status))
    rows = conn.execute("""SELECT l.item_id, l.title, l.first_seen, a.listing_text FROM listings l
        JOIN listing_analysis a ON a.item_id=l.item_id
        WHERE a.status='ok' AND COALESCE(a.listing_text,'') != ''""").fetchall()
    rows = [r for r in rows if types.get(r[0]) in targets]
    first_target = watcher._first_targets(conn)

    # Two-fold cross-validated size rates: each half is ranked with rates learned from the other half only.
    random.Random(seed).shuffle(rows)
    halves = [set(r[0] for r in rows[::2]), set(r[0] for r in rows[1::2])]
    all_rates = []
    for held_out in halves:
        visible = {i: k for i, k in types.items() if i not in held_out}
        all_rates.append(triage.learn_size_rates(conn, visible, targets))

    entries = []
    for item_id, title, first_seen, text in rows:
        kind = types[item_id]
        text_readings = [(r['name'], r['value_cm'], r['confidence'], 'seller_unverified')
                         for r in triage.readings_from_text(text, kind)]
        verdict, rank = triage.verdict(kind, text_readings, targets)
        rates = all_rates[0] if item_id in halves[0] else all_rates[1]
        evidence = {1: 0, 3: 1, 2: 1, 4: 2}.get(rank, 3)
        entries.append({
            'id': item_id, 'first_seen': first_seen, 'verdict': verdict, 'target': first_target.get(item_id),
            'key': (triage.ORDER[verdict], evidence, -triage.size_score(rates, kind, item_id, title)),
            'fit': is_fit(kind, stored.get(item_id, []), targets, False),
            'fit_photo': is_fit(kind, stored.get(item_id, []), targets, True),
        })

    before = sorted(entries, key=lambda e: e['first_seen'], reverse=True)
    newest = sorted(entries, key=lambda e: e['first_seen'], reverse=True)
    after = []
    for order in sorted(set(triage.ORDER.values())):
        ranked = sorted((e for e in newest if e['key'][0] == order), key=lambda e: e['key'][1:])
        after += triage.interleave(ranked, lambda e: e['target'])
    sent = [e for e in after if e['verdict'] != triage.NO]

    counts = {v: sum(e['verdict'] == v for e in entries) for v in (triage.YES, triage.MAYBE, triage.NO)}
    print(f'Listings analysed with seller text: {len(entries)}  ({counts})')
    for label, key in (('seller', 'fit'), ('incl. photo', 'fit_photo')):
        total = sum(e[key] for e in entries)
        missed = sum(e[key] for e in entries if e['verdict'] == triage.NO)
        print(f'\nFits ({label}): {total}. Among the text-check "no" (not sent to DeepSeek): {missed}')
        print('  first N analyses:   ' + '  '.join(f'{n:>4}' for n in CUTS))
        print('  before (newest):    ' + '  '.join(f'{sum(e[key] for e in before[:n]):>4}' for n in CUTS))
        print('  after (text check): ' + '  '.join(f'{sum(e[key] for e in sent[:n]):>4}' for n in CUTS))
        found_after = sum(e[key] for e in sent)
        print(f'  DeepSeek calls to find every fit the text check sends on: before {_calls(before, key, found_after)},'
              f' after {_calls(sent, key, found_after)} (of {len(entries)} listings; {len(entries) - len(sent)} not sent)')


def _calls(order, key, needed):
    found = 0
    for n, entry in enumerate(order, 1):
        found += entry[key]
        if found >= needed:
            return n
    return len(order)


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
