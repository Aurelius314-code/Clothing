"""Text-first sieve before the paid photo analysis.

The full listing is fetched once (free Browse API / Tradera API call) and the seller's own measurements are read
from its item specifics and description with text_measure (no model call). Each listing gets a verdict:

- yes:   every key measurement for its garment type is stated and inside your range under Mine mål.
- maybe: no measurements, only some, or a value just outside your range that a tailor could fix.
- no:    a key measurement the seller states is clearly outside your range.

The verdict only decides the ORDER of the DeepSeek queue: yes first, then maybe, and no only when asked for
(--include-text-no). The verdict itself rejects nothing: the seller's number can be wrong, and seller-stated
measurements raise or lower priority without proving fit (CLAUDE.md). The one exception, at the user's request,
is hard_miss(): an explicit number that misses by more than a tailor can fix sets the listing aside for good
(watcher.triage_pending, off with --keep-wrong-sizes), so it is not fetched and discarded again every day. The readings are stored as the seller's
unverified numbers, so the app shows them and the shortlist ranks by them straight away.
"""
import re
from collections import OrderedDict

import fill
import fit
import measure
import shortlist
import text_measure

YES, MAYBE, NO, GONE = 'yes', 'maybe', 'no', 'gone'
# Queue order. A listing not text-checked yet goes with maybe: no evidence either way. A listing eBay no
# longer returns (sold or ended) is never sent to DeepSeek: there is nothing left to buy.
ORDER = {YES: 0, MAYBE: 1, None: 1, NO: 2, GONE: 3}
LABELS = {YES: '✅ Tekstsjekk: selgerens mål passer – først i køen til bildeanalysen',
          MAYBE: '❔ Tekstsjekk: selgerens mål mangler eller er usikre – i køen til bildeanalysen',
          NO: '⛔ Tekstsjekk: selgerens mål passer ikke – ikke sendt til bildeanalysen',
          GONE: '🚫 Tekstsjekk: eBay viser ikke annonsen lenger (solgt eller avsluttet)'}
NOTE = 'tekstsjekk: «{}»'


_FRINGE = re.compile(r'fring|frynse|frans|fransen|frange|frangia|tassel|dusk', re.IGNORECASE)
_WITHOUT_FRINGE = re.compile(r'(?:excl\w*|excluding|without|not including|plus|\+|uten|utan|exkl\w*|ohne|zzgl\.?|sans|'
                             r'senza|escluse?)[ \t]+(?:the[ \t]+)?(?:\w+[ \t]+)?(?:fring|frynse|frans|fransen|frange|frangia|tassel)',
                             re.IGNORECASE)


_ADJUSTABLE = re.compile(r'\blet(?:ting)?[ -](?:it |them )?(?:out|down)\b|\b(?:seam|hem) allowance|\balterations?\b|elastic|expand|stretche[sd]|'
                         r'läggas? ut|legges? ut|auslassen', re.IGNORECASE)


def readings_from_text(text, garment_type, title=''):
    """The seller's measurements as readings in the format watcher.save_analysis uses. Only measurements the
    garment type has are kept; values outside the plausible range for the type are marked low confidence (so
    they never count against a listing)."""
    names = measure.MEASUREMENTS.get(garment_type, {})
    readings = []
    for name, (cm, value, unit, raw, flat) in text_measure.parse_detailed(text, garment_type).items():
        key = text_measure.measurement_key(name, garment_type)
        if key not in names:
            continue
        reading = {'name': key, 'value_cm': cm, 'raw_value': value, 'raw_unit': unit, 'flat': flat,
                   'source': 'text', 'confidence': 'high', 'note': NOTE.format(raw[:80])}
        if garment_type == 'scarf':
            _flag_fringes(reading, text)
        if garment_type in ('trousers', 'shorts') and (not flat or (key in ('waist', 'inseam') and _ADJUSTABLE.search(text))):
            reading['confidence'] = 'medium'  # may be the label size, or can be let out: ranks, never a hard miss
        readings.append(reading)
    if garment_type == 'scarf' and not any(r['name'] == 'length' for r in readings):
        dimensions = text_measure.scarf_length(f'{title}\n{text}')
        if dimensions:
            cm, value, unit, raw = dimensions
            readings.append({'name': 'length', 'value_cm': cm, 'raw_value': value, 'raw_unit': unit, 'flat': True,
                             'source': 'text', 'confidence': 'high', 'note': NOTE.format(raw[:80])})
            _flag_fringes(readings[-1], f'{title}\n{text}')
    measure.flag_implausible(readings, garment_type)
    return readings


def _flag_fringes(reading, text):
    """A scarf length that may include the fringes is not counted for or against the listing."""
    if _FRINGE.search(text) and not _WITHOUT_FRINGE.search(text):
        reading['confidence'] = 'low'
        reading['note'] += '; usikkert om lengden er med eller uten frynser'


def verdict(garment_type, readings, targets):
    """(yes/maybe/no, discovery rank), judged like the shortlist judges seller numbers. readings are
    (name, value_cm, confidence, verification_status) as stored in listing_measurements: seller-stated and
    checked values count; photo estimates and low-confidence values never make a listing a no."""
    unknown = fit.Verdict(fit.GREY, [], {})
    rank = shortlist.discovery_rank(garment_type, readings, targets, unknown)
    if rank == 1:
        return YES, rank
    if rank == 6:
        if garment_type in ('trousers', 'shorts') and _only_rise_short(garment_type, readings, targets):
            return MAYBE, 4
        return NO, rank
    return MAYBE, rank


RISE_TO_FLY_CM = 6  # how much shorter a front rise can be when the seller measured to the end of the fly


def _only_rise_short(garment_type, readings, targets):
    """True when the only miss is a seller's front rise short by no more than RISE_TO_FLY_CM: it may have been
    measured to the end of the fly instead of the crotch seam, so a photo check is worth it."""
    low = targets.get(garment_type, {}).get('front_rise', (None, None))[0]
    rest = [r for r in readings if not (r[0] == 'front_rise' and r[3] == 'seller_unverified'
                                        and low is not None and low - RISE_TO_FLY_CM <= r[1] < low)]
    unknown = fit.Verdict(fit.GREY, [], {})
    return len(rest) < len(readings) and shortlist.discovery_rank(garment_type, rest, targets, unknown) != 6


def hard_miss(garment_type, readings, targets):
    """'name value cm' for the first measurement the seller states explicitly (high confidence, read from the
    text with name and unit) that is outside your range by more than a tailor can fix and more than a seller's
    tape is usually off (fill.grade 'miss'), else None. Used to set such a listing aside for good after the
    text check, at your request: reading it again every day only to discard it again wastes eBay calls.
    For trousers and shorts only the waist does: sellers often measure the rise to the end of the fly, and the
    inseam, seat and thigh in ways that differ more than the fit does.
    A sleeve never sets a coat, shirt or jumper aside: sellers measure those in several ways.
    readings: dicts from readings_from_text()."""
    wanted = {n: rng for n, rng in targets.get(garment_type, {}).items()
              if n in fit.RULES.get(garment_type, {}) and any(v is not None for v in rng)}
    for reading in readings:
        name = reading['name']
        if name == 'sleeve' and garment_type in fit.OTHER_SLEEVE_TYPES:
            continue
        if garment_type in ('trousers', 'shorts') and name != 'waist':
            continue
        if name in wanted and reading.get('confidence') == 'high' and reading.get('value_cm') is not None:
            if fill.grade(garment_type, name, reading['value_cm'], *wanted[name]) == 'miss':
                return f"{name} {reading['value_cm']:g} cm"
    return None


def interleave(rows, group_of):
    """Take rows in turn from each group (wardrobe target), keeping the order within a group, so one target
    with many new listings can't use the whole analysis budget."""
    groups = OrderedDict()
    for row in rows:
        groups.setdefault(group_of(row), []).append(row)
    queues = list(groups.values())
    out = []
    while queues:
        for queue in list(queues):
            out.append(queue.pop(0))
            if not queue:
                queues.remove(queue)
    return out


# --- Size labels as a learned hint -------------------------------------------------------------------
# A size label is never a measurement (CLAUDE.md), but it is a strong hint for the ORDER of listings without
# measurements in their text. Which labels tend to fit you is learned from your own database: listings whose
# seller-stated or checked pit-to-pit is known. Nothing personal is written into the code.

_NUMBER_SIZE = re.compile(r'(?<![\d£$€.,/])(3[4-9]|4\d|5\d|6[0-2])(?:\s?(?:R|L|S|XL|Reg(?:ular)?|Long|Short|"|”|in\b))?'
                          r'(?![\d%/]|[.,]\d)', re.IGNORECASE)
_LETTER_SIZE = re.compile(r"(?<!['’\w])(XXXL|3XL|XXL|2XL|XL|L|M|S|XS)(?![\w'’])")
_WORD_SIZE = re.compile(r'\b(x-?large|extra large|large|medium|small)\b', re.IGNORECASE)
_WORDS = {'xlarge': 'XL', 'extra large': 'XL', 'large': 'L', 'medium': 'M', 'small': 'S'}
_LETTERS = {'2XL': 'XXL', '3XL': 'XXXL'}
SMOOTHING = 2  # how many measured listings a label needs before its own hit rate outweighs the average


def market(item_id):
    """EU sizes on Tradera and UK/US sizes on eBay share numbers (a 46 is not a 46), so labels are learned per site."""
    return 'tradera' if item_id.startswith('tradera:') else 'ebay'


def size_label(title):
    """The size label in a title ('46', 'XL', ...), else None. Numbers win over letters, as in '44 L'."""
    title = title or ''
    match = _NUMBER_SIZE.search(title)
    if match:
        return match.group(1)
    match = _LETTER_SIZE.search(title)
    if match:
        return _LETTERS.get(match.group(1), match.group(1))
    match = _WORD_SIZE.search(title)
    return _WORDS[match.group(1).lower().replace('-', '')] if match else None


def learn_size_rates(conn, garment_types, targets):
    """{(garment type, site, label): (fits, measured)} plus {(garment type, site): (fits, measured)} for the
    average. A listing counts as measured when its pit-to-pit is stated by the seller or checked by you (not a
    photo estimate), and as a fit when that width is inside your range or close enough to alter."""
    widths = {}
    for item_id, value, confidence, status in conn.execute(
            """SELECT item_id, value_cm, confidence, verification_status FROM listing_measurements
               WHERE name='pit_to_pit'"""):
        if status in ('seller_unverified', 'human_verified') and confidence != 'low':
            if status == 'human_verified' or item_id not in widths:
                widths[item_id] = value
    rates = {}
    for item_id, title in conn.execute('SELECT item_id, title FROM listings'):
        kind = garment_types.get(item_id)
        wanted = targets.get(kind, {}).get('pit_to_pit')
        if item_id not in widths or not wanted or kind not in fit.RULES:
            continue
        hit = fit.judge_reading(kind, 'pit_to_pit', widths[item_id], *wanted)[0] != fit.RED
        for key in ((kind, market(item_id), size_label(title)), (kind, market(item_id))):
            fits, measured = rates.get(key, (0, 0))
            rates[key] = (fits + hit, measured + 1)
    return rates


def size_score(rates, kind, item_id, title):
    """Smoothed share of measured listings with this label that fitted; the average for the site when the
    label is unknown or rare. Only orders the queue."""
    base_fits, base_n = rates.get((kind, market(item_id)), (0, 0))
    average = (base_fits + 1) / (base_n + 2)
    fits, measured = rates.get((kind, market(item_id), size_label(title)), (0, 0))
    return (fits + SMOOTHING * average) / (measured + SMOOTHING)
