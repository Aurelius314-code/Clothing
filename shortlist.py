"""Discovery ranking, deliberately separate from the human-verified fit traffic light."""
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import fit

# Fine, soft fibres only. "Pure new wool" just means not recycled and is often coarse, so it is no hint
# for fine knitwear. Geelong describes a wool grade, not the composition.
FIBRES = ('cashmere', 'merino', 'geelong', 'lambswool', 'lambs wool', 'camelhair', 'camel hair')


def _normalise(text):
    text = unicodedata.normalize('NFKD', (text or '').casefold().replace('&', ' and '))
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+', ' ', text).strip()


def _contains(words, term):
    norm = _normalise(term)
    return bool(norm and ' ' + norm + ' ' in words)


def _padded(terms):
    """Normalise once, padded with spaces for whole-word matching; empty terms are dropped."""
    return tuple(' ' + n + ' ' for n in map(_normalise, terms) if n)


BRANDS_FILE = Path(__file__).with_name('brands.json')


def _brand_config():
    """Use the existing catalogue, not a second brand database."""
    try:
        return json.loads(BRANDS_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}  # a discovery hint is optional, never break fit verification


@lru_cache(maxsize=4)
def _compile(stamp):
    """Knitwear brand and fibre phrases from brands.json, normalised once per version of the file."""
    config = _brand_config()
    matching = config.get('matching', {})
    patterns = matching.get('style_patterns', [])
    brands = []
    for entry in config.get('brands', {}).values():
        if 'knitwear' not in entry.get('categories', []):
            continue
        names = tuple((name, _padded(p.replace('{brand}', name) for p in patterns))
                      for name in _padded(entry.get('names', [])))
        brands.append((_padded(entry.get('require_any', [])), names))
    negations = [n for n in map(_normalise, matching.get('negation_words', [])) if n]
    fibres = tuple((fibre, tuple(f' {n}{fibre}' for n in negations)) for fibre in _padded(FIBRES))
    return tuple(brands), _padded(config.get('materials', {}).get('composition_traps', [])), fibres


def _rules():
    try:
        stamp = BRANDS_FILE.stat().st_mtime_ns
    except OSError:
        stamp = None
    return _compile(stamp)  # an edited brands.json is picked up without restarting the app


def _hint(title, rules):
    words = ' ' + _normalise(title) + ' '
    brands, traps, fibres = rules
    brand = any((not required or any(t in words for t in required))
                and any(name in words and not any(p in words for p in styles) for name, styles in names)
                for required, names in brands)
    fibre = (not any(t in words for t in traps)
             and any(f in words and not any(n in words for n in negated) for f, negated in fibres))
    return int(brand) + int(fibre)


def heritage_hint(title):
    """Title-only discovery hints, NOT proof of origin, age, composition or quality."""
    return _hint(title, _rules())


def heritage_hinter():
    """heritage_hint for many titles in one go: brands.json is checked once, not once per title."""
    rules = _rules()
    return lambda title: _hint(title, rules)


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
        if (name in wanted and confidence in ('high', 'medium') and status in ('human_verified', 'seller_unverified')
                and fit.comparable(kind, name, value, *wanted[name])):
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


def all_ranks(conn, garment_types, verdicts, item_ids=None):
    """One bulk read, no API calls. Official fit continues to come from fit.all_verdicts.

    item_ids: rank only these listings (the ones on screen), else every listing.
    """
    wanted = None if item_ids is None else set(item_ids)
    targets = fit.load_targets(conn)
    rules = _rules()
    unknown = fit.Verdict(fit.GREY, [], {})
    readings = {}
    for item_id, name, value, confidence, status in conn.execute(
            'SELECT item_id,name,value_cm,confidence,verification_status FROM listing_measurements'):
        if wanted is None or item_id in wanted:
            readings.setdefault(item_id, []).append((name, value, confidence, status))
    ranks = {}
    for item_id, title in conn.execute('SELECT item_id,title FROM listings'):
        if wanted is not None and item_id not in wanted:
            continue
        kind = garment_types.get(item_id)
        ranks[item_id] = (discovery_rank(kind, readings.get(item_id, []), targets, verdicts.get(item_id, unknown)),
                          -_hint(title, rules) if kind == 'knitwear' else 0)
    return ranks
