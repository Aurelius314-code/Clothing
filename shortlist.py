"""Discovery ranking, deliberately separate from the human-verified fit traffic light."""
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import fit

FIBRES = ('cashmere', 'merino', 'geelong', 'lambswool', 'lambs wool', 'pure new wool', 'camelhair', 'camel hair')


def _normalise(text):
    text = unicodedata.normalize('NFKD', (text or '').casefold().replace('&', ' and '))
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+', ' ', text).strip()


def _contains(words, term):
    norm = _normalise(term)
    return bool(norm and ' ' + norm + ' ' in words)


@lru_cache(maxsize=1)
def _brand_config():
    """Use the existing catalogue, not a second brand database. Restart after editing it."""
    path = Path(__file__).with_name('brands.json')
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}  # a discovery hint is optional, never break fit verification


def heritage_hint(title):
    """Title-only discovery hints, NOT proof of origin, age, composition or quality."""
    words = ' ' + _normalise(title) + ' '
    config = _brand_config()
    matching = config.get('matching', {})
    brand = False
    for entry in config.get('brands', {}).values():
        if 'knitwear' not in entry.get('categories', []):
            continue
        required = entry.get('require_any', [])
        if required and not any(_contains(words, t) for t in required):
            continue
        for name in entry.get('names', []):
            if not _contains(words, name):
                continue
            if any(_contains(words, p.replace('{brand}', name)) for p in matching.get('style_patterns', [])):
                continue
            brand = True
            break
        if brand:
            break
    traps = config.get('materials', {}).get('composition_traps', [])
    fibre = (not any(_contains(words, t) for t in traps)
             and any(_contains(words, f) and not any(_contains(words, n + ' ' + f)
                     for n in matching.get('negation_words', [])) for f in FIBRES))
    return int(brand) + int(fibre)


def discovery_rank(kind, readings, targets, official):
    """Lower is better. Never changes the verified verdict or hides an uncertain listing.

    Seller-stated dimensions are useful for triage, not verified facts. Low-confidence
    readings and AI-only measurements never produce a negative discovery decision.
    """
    if official.colour == fit.GREEN:
        return 0
    if official.colour == fit.RED:
        return 7
    wanted = {n: rng for n, rng in targets.get(kind, {}).items()
              if n in fit.RULES.get(kind, {}) and any(v is not None for v in rng)}
    key = set(fit.KEY.get(kind, ())) & wanted.keys()
    grades = {}
    for name, value, confidence, status in readings:
        if name in wanted and confidence in ('high', 'medium') and status in ('human_verified', 'seller_unverified'):
            grades[name] = fit.judge_reading(kind, name, value, *wanted[name])[0]
    if fit.RED in grades.values():
        return 6  # still visible: the seller's number may be wrong
    if key and key <= grades.keys() and all(g == fit.GREEN for g in grades.values()):
        return 1
    if official.colour == fit.YELLOW:
        return 2
    if grades and all(g == fit.GREEN for g in grades.values()):
        return 3
    if grades:
        return 4
    return 5


def all_ranks(conn, garment_types, verdicts):
    """One bulk read, no API calls. Official fit continues to come from fit.all_verdicts."""
    targets = fit.load_targets(conn)
    readings = {}
    for item_id, name, value, confidence, status in conn.execute(
            'SELECT item_id,name,value_cm,confidence,verification_status FROM listing_measurements'):
        readings.setdefault(item_id, []).append((name, value, confidence, status))
    ranks = {}
    for item_id, title in conn.execute('SELECT item_id,title FROM listings'):
        kind = garment_types.get(item_id)
        official = verdicts.get(item_id, fit.Verdict(fit.GREY, [], {}))
        ranks[item_id] = (discovery_rank(kind, readings.get(item_id, []), targets, official),
                          -heritage_hint(title) if kind == 'knitwear' else 0)
    return ranks
