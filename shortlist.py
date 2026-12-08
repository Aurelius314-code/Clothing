"""Discovery ranking, deliberately separate from the human-verified fit traffic light."""
import re
import fit

BRANDS = (
    'william lockie', 'alan paine', 'john smedley', 'scott & charters',
    'johnstons of elgin', 'johnstons', 'ballantyne', 'barrie', 'hawico',
    'pringle', 'lyle & scott', 'peter scott', 'braemar', 'the scotch house', 'dunn & co',
)
FIBRES = ('cashmere', 'merino', 'geelong', 'lambswool', 'lambs wool', 'pure new wool')


def _normalise(text):
    return re.sub(r'[^a-z0-9]+', ' ', (text or '').casefold().replace('&', ' and ')).strip()


def heritage_hint(title):
    """Title-only discovery hints, NOT proof of origin, age, composition or quality."""
    words = ' ' + _normalise(title) + ' '
    brand = any(' ' + _normalise(b) + ' ' in words for b in BRANDS)
    fibre = any(' ' + _normalise(f) + ' ' in words for f in FIBRES)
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
