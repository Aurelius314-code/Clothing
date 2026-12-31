"""Fill each search target to a small shortlist of DeepSeek-checked finds.

The text check (triage.py) sorts listings into yes (the seller's key measurements all fit), maybe and no.
Filling then works per wardrobe target, in rounds:

1. Count the target's finds: listings DeepSeek has read (or you have checked yourself) whose key measurements
   are all read and every read measurement is inside your range under Mine mål or alterable by a tailor.
   A measurement that can't be altered (back length, shoulders, knitwear) and is even slightly outside never
   counts: fewer finds rather than ones that are too short.
2. A target with fewer than the goal (default 10) sends its next best candidates to DeepSeek, as many as it
   still lacks: the text-check yes listings first, then the maybe listings (pending_analysis decides the order).
3. Count again and repeat, until every target has reached the goal, has no candidates left, or the per-target
   or per-run cap on DeepSeek checks is used up. The eBay call budget applies as before (one full-listing call
   per check).

A find is a discovery result, not verified fit: a DeepSeek reading from a photo or the seller's number can be
wrong, so nothing is rejected or hidden here, and a listing that does not count as a find stays in the archive.
No extra API calls are made except the DeepSeek checks themselves (and their full-listing fetch).
"""
import fit

FOUND, NEAR, MISS, UNKNOWN = 'found', 'near', 'miss', 'unknown'
LABELS = {FOUND: '✅ DeepSeek-sjekket: nøkkelmålene passer',
          NEAR: '🟡 DeepSeek-sjekket: like utenfor på et mål som ikke kan sys om – teller ikke som funn',
          MISS: '🔴 DeepSeek-sjekket: et mål ser ut til å bomme (kan være feillest)',
          UNKNOWN: '⚪ DeepSeek-sjekket: nøkkelmål mangler'}
GOAL = 10            # finds wanted per target
MAX_FINDS = 15       # never show more than this many per target
MAX_CHECKS = 60      # DeepSeek checks per run, all targets together
MAX_CHECKS_PER_TARGET = 20
# Measurements that can't be altered and must also be read (when you have a range for them) before a listing
# counts as a find. A jacket whose back length is unknown may be too short, and that can't be fixed.
ALSO_REQUIRED = {'jacket': ('back_length',), 'coat': ('back_length',)}


def grade(kind, name, value_cm, low=None, high=None):
    """green / alterable / near / miss for one reading.

    alterable: outside your range by no more than a tailor can usually fix (fit.RULES), e.g. a sleeve to shorten.
    near: just outside on a measurement that can't be fixed that way (shoulders, back length, knitwear), only
    within the seller's tape tolerance. Such a listing is never used to fill the shortlist: fewer finds are
    better than finds that are too short in the back or sleeve.
    """
    rule = fit.RULES[kind][name]
    if low is not None and value_cm < low:
        off, fix = low - value_cm, rule.fix_small
    elif high is not None and value_cm > high:
        off, fix = value_cm - high, rule.fix_big
    else:
        return 'green'
    if off <= fix:
        return 'alterable'
    return 'near' if off <= rule.near else 'miss'


def required(kind, targets):
    """The measurements that must be read before a listing of this kind can count as a find: the key
    measurements (fit.KEY) and, for jackets and coats, the back length, each only where you have a range."""
    wanted = {n for n, rng in targets.get(kind, {}).items()
              if n in fit.RULES.get(kind, {}) and any(v is not None for v in rng)}
    key = set(fit.KEY.get(kind, ())) & wanted
    return key | (set(ALSO_REQUIRED.get(kind, ())) & wanted) if key else set()


def status(kind, readings, targets):
    """found / near / miss / unknown for one analysed listing.

    readings: (name, value_cm, confidence, verification_status) as stored in listing_measurements. Every
    reading with high or medium confidence counts here, a DeepSeek photo reading included: this only decides
    when to stop checking more listings, it never rejects one. Low-confidence readings are ignored.
    found: every key measurement (fit.KEY) you have a range for is read, and every read measurement is inside
    your range or alterable by a tailor; for jackets and coats the back length must be read too, since a
    back that may be too short can't be fixed. near: the only problem is a measurement just outside that can't be
    altered (not counted as a find). miss: a measurement clearly outside. unknown: a key measurement is unread.
    """
    wanted = {n: rng for n, rng in targets.get(kind, {}).items()
              if n in fit.RULES.get(kind, {}) and any(v is not None for v in rng)}
    key = required(kind, targets)
    if not key:
        return UNKNOWN  # no range set for the key measurements: nothing to count against
    grades = {}
    for name, value, confidence, _status in readings:
        if (name in wanted and confidence in ('high', 'medium') and value is not None
                and fit.comparable(kind, name, value, *wanted[name])):
            grades[name] = grade(kind, name, value, *wanted[name])
    if 'miss' in grades.values():
        return MISS
    if 'near' in grades.values():
        return NEAR
    if not key <= grades.keys():
        return UNKNOWN
    return FOUND


def count_finds(conn, items, garment_type_for):
    """{target id: {found/near/miss/unknown: count}} for every target in items.

    A listing counts once DeepSeek has read it successfully, or when every key measurement is one you have
    checked yourself. Rejected and purchased listings, and listings eBay no longer returns, are not counted.
    """
    targets = fit.load_targets(conn)
    readings = {}
    for item_id, name, value, confidence, verification in conn.execute(
            'SELECT item_id, name, value_cm, confidence, verification_status FROM listing_measurements'):
        readings.setdefault(item_id, []).append((name, value, confidence, verification))
    analysed = {row[0] for row in conn.execute("SELECT item_id FROM listing_analysis WHERE status='ok'")}
    gone = {row[0] for row in conn.execute("SELECT item_id FROM listing_triage WHERE status='gone'")}
    closed = {row[0] for row in conn.execute(
        "SELECT item_id FROM listing_reviews WHERE status IN ('rejected','purchased')")}
    kinds = {item['id']: garment_type_for(item) for item in items}
    counts = {wid: {FOUND: 0, NEAR: 0, MISS: 0, UNKNOWN: 0} for wid in kinds}
    for item_id, wid in conn.execute('SELECT DISTINCT item_id, wardrobe_id FROM matches'):
        if wid not in counts or item_id in gone or item_id in closed:
            continue
        kind = kinds[wid]
        rows = readings.get(item_id, [])
        if item_id not in analysed:
            key = required(kind, targets)
            checked = {r[0] for r in rows if r[3] == 'human_verified'}
            if not key or not key <= checked:
                continue  # the seller's text alone is not a DeepSeek check
            rows = [r for r in rows if r[3] == 'human_verified']
        counts[wid][status(kind, rows, targets)] += 1
    return counts


def plan_round(finds, used, goal=GOAL, max_per_target=MAX_CHECKS_PER_TARGET, left=MAX_CHECKS, exhausted=()):
    """{target id: how many listings to send to DeepSeek now}.

    finds: {target: found count}; used: {target: checks this run}; left: checks left this run.
    Each target short of the goal asks for what it still lacks, within its own cap; targets take turns
    (fewest finds first) so the run cap is shared rather than used up by the first target.
    """
    wants = {}
    for wid in sorted(finds, key=lambda w: (finds[w], w)):
        if wid in exhausted:
            continue
        lacking = goal - finds[wid]
        room = max_per_target - used.get(wid, 0)
        if lacking > 0 and room > 0:
            wants[wid] = min(lacking, room)
    plan = {}
    while left > 0 and wants:
        for wid in list(wants):
            if left <= 0:
                break
            plan[wid] = plan.get(wid, 0) + 1
            left -= 1
            wants[wid] -= 1
            if not wants[wid]:
                del wants[wid]
    return plan


def why_stopped(wid, finds, used, exhausted, left, goal=GOAL, max_per_target=MAX_CHECKS_PER_TARGET):
    """One Norwegian line on why filling a target stopped."""
    if finds >= goal:
        return 'målet nådd'
    if wid in exhausted:
        return 'ingen flere kandidater'
    if used >= max_per_target:
        return f'taket på {max_per_target} sjekker for målet er brukt'
    if left <= 0:
        return 'taket på sjekker for kjøringen er brukt'
    return 'stoppet'
