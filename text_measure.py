"""The seller's own measurements in a listing's text: a free, conservative reader that needs no model call.

Used for the text-first sieve before DeepSeek (triage.py) and when registering a bought garment
(owned_import.py). It reads a measurement only where its name and an explicit unit (cm, in, ") stand on the
same line, so a size tag or an unlabelled number is never taken for a garment measurement.
"""
import re


# Which seller measurements are read, and the words that name them. They are tried in this order, and a
# piece of text read once is not read again, so "sleeve length 25 in" is a sleeve and not also a length.
# A chest given all the way round (bröstomfång, chest circumference) is halved to the flat width.
# "Chest" on its own counts only when the value is a plausible flat width: "chest size 46 in" is the size on
# the tag, not a measurement. A sleeve measured from the armpit (underarm, inside sleeve) is another
# convention than the app's shoulder-seam sleeve, so it is not read.
_NAMES = (
    ('pit_to_pit', r'(?:arm)?pit[ \t-]*(?:to[ \t-]*)?(?:arm)?pit|p2p|across (?:the )?chest|'
                   r'chest (?:width|flat|laid flat|\(flat\)|\((?:arm)?pit[ \t-]*(?:to[ \t-]*)?(?:arm)?pit\))|'
                   r'(?:bröstvidd|brystvidde)(?: \((?:från |fra )?(?:arm)?h(?:åla|ule) (?:till|til) (?:arm)?h(?:åla|ule)\)| \(?(?:liggande|platt|flat)\)?)?|'
                   r'armhåla till armhåla|armhule til armhule|'
                   # German, French and Italian, for the other European eBay sites
                   r'achsel[ \t-]*(?:zu|bis)?[ \t-]*achsel|brustbreite|brustweite|'
                   r"(?:d')?aisselle [àa] aisselle|largeur (?:de )?poitrine|"
                   r"(?:da )?ascella[ \t-]*(?:a )?ascella|larghezza (?:del )?petto"),
    ('chest', r'chest'),
    # All the way round: halved, so every width is stored flat. Tried after the flat names, so "Bröstvidd 62 cm"
    # stays flat, while a bröstvidd/Brustweite too large to be flat on a man's garment ("Bröstvidd 126 cm") is
    # read as the circumference it almost certainly is.
    ('chest_round', r'bröstomfång|bröstomkrets|brystomkrets|brystvidde rundt|bröstvidd|brystvidde|'
                    r'chest circumference|chest (?:all (?:the way )?)?round|chest \((?:all (?:the way )?)?round\)|'
                    r'brustumfang|brustweite|tour de poitrine|circonferenza (?:del )?(?:petto|torace)'),
    ('sleeve', r'shoulder(?: seam)? to (?:the )?(?:end of (?:the )?)?(?:cuff|sleeve)(?: end)?|'
               r'sleeves?(?: length)?(?: \([^)\n]{0,30}\))?|ytterärmslängd|ytterärm|ärmlängd|ermelengde|'
               r'ärmellänge|armlänge|ärmel|longueur (?:de |des )?manches?|manches?|'
               r'lunghezza (?:della |delle )?manic(?:a|he)|manica|maniche'),
    ('shoulders', r'shoulders?(?: width)?(?: \(?seam to seam\)?)?(?: to shoulder)?'
                  r'(?![ \t]*(?:seam[ \t]*)?to[ \t]+(?:the[ \t]+)?(?:end|cuff|sleeve|hem|wrist|bottom))|'
                  r'axelbredd|axel[ \t-]*till[ \t-]*axel|skulderbredde|skulder[ \t-]*til[ \t-]*skulder|'
                  r'schulterbreite|schulter zu schulter|schultern?(?![ \t]*bis)|'
                  r"largeur (?:des |d')?[ée]paules|[ée]paules?(?![ \t]*(?:[àa]|au|jusqu))|"
                  r'larghezza (?:delle )?spalle|spall[ae](?![ \t]*(?:a|al|fino))'),
    ('length', r'(?:back |overall |total |body |front )?length(?: \([^)\n]{0,30}\))?|collar(?: seam)? to (?:the )?hem|'
               r'(?:back of (?:the )?)?neck(?: seam)? to (?:the )?hem|centre back(?: length)?|center back(?: length)?|'
               r'nape to hem|shoulder to hem|top to bottom|längd bak|lengde bak|längd|lengde|rygglängd|rygglengde|'
               r'gesamtlänge|rückenlänge|länge|longueur(?: totale| dos)?|lunghezza(?: totale| schiena)?'),
)
_NUMBER = r'(?<![\d.,])(\d{1,3}(?:[.,]\d{1,2})?)(?:[ \t-]+(\d)/(\d))?'
# A narrow range such as "approx 58 - 59 cm" is read as its middle; a wider one is left out as ambiguous.
_RANGE = r'(?:[ \t]*[-–][ \t]*(\d{1,3}(?:[.,]\d{1,2})?)(?![\d/]))?'
_RANGE_MAX = {'cm': 3.0, 'in': 1.0}
_UNIT = r'[ \t]*(cm\b|centimet(?:er|re)s?\b|in\b|inch(?:es)?\b|tum\b|"|”|“|″|\'\')'
_SEPARATOR = r'[ \t:=\-–—~]*(?:(?:is|are|beträgt)[ \t]+)?(?:mellan[ \t]+)?(?:approx(?:imately)?\.?[ \t]*|about[ \t]*|ca\.?[ \t]*)?'
_NOT_A_LETTER = r'(?<![^\W\d_])'


def _compile(names, columns=False):
    # columns: '15" back rise     31" inseam', where a wide gap separates one number-first pair from the next
    gap = r'(?=[ \t]{3,}\d)|' if columns else ''
    # "Pit to pit: 24 in" (tried first) and "24 inches pit to pit" / "24 in across the chest", on one line.
    return [(name, re.compile(rf'{_NOT_A_LETTER}(?:{words}){_SEPARATOR}{_NUMBER}{_RANGE}{_UNIT}', re.IGNORECASE),
             re.compile(rf'{_NUMBER}{_RANGE}{_UNIT}[ \t]+(?:in |of |across )?(?:the )?(?:{words})(?![^\W\d_])'
                        rf'(?:{gap}(?!{_SEPARATOR}\d))', re.IGNORECASE))  # "15 in Pit to pit: 20 in": the 15 is not it
            for name, words in names]


# Trousers and shorts have their own names, used instead of the ones above. A waist, seat or thigh is given flat or
# all the way round; without a word for it, the size of the number decides, and values that could be either are not
# read (_TROUSER_BOUNDS_CM). "Cavallo" (Italian) can be the rise or the inside leg, so it is not read. A bare "rise"
# is the front rise.
_HOW = r'(?: (?:width|measurement|measures|measured|across|flat|laid flat))*(?: \([^)\n]{0,30}\))?'
_NOT_TO = r'(?<!to )(?<!to the )(?<!from )(?<!from the )(?<!altezza )(?<!hauteur )(?<!hauteur de )(?<!inkl )(?<!inkl\. )'  # "hem to waist 104 cm" is no waist
_WAIST = (_NOT_TO + rf'(?:waist(?:band)?(?: circumference)?{_HOW}|midjemått|midjevidd|midjevidde|midjebredd|midjebredde|midjemål|midja|midje|'
          r'livvidde|linning|(?:bundweite|bundbreite|bund|taillenweite)(?: (?:einfach|liegend|flach|gemessen|ungedehnt))*|'
          r'tour de taille|largeur (?:de |[àa] )?(?:la )?taille(?: [àa] plat)?|taille [àa] plat|'
          # "en taille 58 cm" is a size; with a colon, or beside other trouser measurements, it is the waist
          r'(?<!en )taille(?=(?: ?\([^)\n]{0,30}\))? ?:|[^\n]{0,60}(?:cuisse|entre-?jambe|longueur|fourche))|'
          r'girovita|giro vita|vita)(?: \([^)\n]{0,30}\))?')
_SEAT = _NOT_TO + rf'(?:seat{_HOW}|hips?{_HOW}|stussvidd|stuss|sätesvidd|höftvidd|höft|hoftevidde|hofte|gesäß|hüftweite|hüfte|hanches|fianchi)'
_THIGH = _NOT_TO + rf'(?:thighs?{_HOW}|lårvidd|lårvidde|lår|oberschenkelweite|oberschenkel|cuisses?|coscia)'
_TROUSER_NAMES = (
    ('back_rise', rf'(?:back|rear) rise{_HOW}|rise \((?:back|rear)\)|gren(?:höjd)? bak|livhøyde bak|leibhöhe hinten'),
    ('front_rise', rf'(?:front )?rise{_HOW}|grenhöjd(?: fram)?(?: inkl\.? linning)?|gren fram|livhøyde(?: foran)?|skritthøyde|'
                   r'leibhöhe(?: vorne?)?|hauteur (?:de )?fourche'),
    ('inseam', rf'(?:inseam|inside[ -]leg|inner leg|inside seam)(?: length| seam)?{_HOW}|innerbenslängd|innerbenslengde|'
               r'innerben|innersöm|innersøm|innenbeinlänge|innenbein|schrittlänge|entrejambes?|entre-jambes?|interno gamba'),
    ('leg_opening', rf'(?:leg|hem|cuff|ankle) (?:opening|width){_HOW}|benvidd|benöppning|benåpning|fußweite|saumweite'),
    ('thigh', _THIGH), ('thigh_round', _THIGH),
    ('seat', _SEAT), ('seat_round', _SEAT),
    ('waist', _WAIST), ('waist_round', _WAIST),
)
_PATTERNS, _TROUSER_PATTERNS = _compile(_NAMES), _compile(_TROUSER_NAMES, columns=True)
_TROUSER_BOUNDS_CM = {'back_rise': (25, 60), 'front_rise': (18, 48), 'inseam': (45, 100), 'leg_opening': (12, 30),
                      'thigh': (20, 45), 'thigh_round': (52, 100), 'seat': (35, 75), 'seat_round': (84, 170),
                      'waist': (28, 62), 'waist_round': (66, 160)}
# "Size 36 in waist", "tagged 34 in inseam": the label, not a measurement. Only words in the same clause count.
_TAG = re.compile(r'\b(?:size|sized|tag|tagged|label|labell?ed|marked|storlek|størrelse|größe|taglia)\b', re.IGNORECASE)
_SENTENCE_BREAK = re.compile(r'[\n,;•|·()]|\.\s')
# eBay's item specifics "Inside Leg: 32 in" and "Waist Size: 36 in" are chosen from a size list; only a rise is measured.
_SPECIFICS = re.compile(r'\AItem specifics:\n(.*?)(?=\n\nDescription:|\Z)', re.DOTALL)


# A width said to be one layer is flat however large it is; the words stand in the name or right after the number.
_FLAT = re.compile(r'\b(?:flat|across|einfache?|liegend|flach|enkel|[àa] plat|liggande|platt)\b', re.IGNORECASE)
_FLAT_MAX_CM = {'waist': 85, 'seat': 90, 'thigh': 50}
# In inches a "flat" width above this is all the way round ("waist across 42 in"); in cm it is kept as stated.
_FLAT_MAX_INCHES_CM = 76.2
_NUMBER_FIRST = re.compile(rf'^[ \t]*{_NUMBER}{_UNIT}.*(?:cm|in|inch|inches|"|“|”|″)[ \t]+$', re.IGNORECASE)
_SIZE_LIST = re.compile(r'[ \t]*[,/][ \t]*\d{2}[ \t]*(?:cm|in|["“”″])[ \t]*[,/][ \t]*\d{2}')  # 27", 29", 31": sizes on offer
_MODEL = re.compile(r"\b(?:model|model's|modell|modellen|mannequin)\b", re.IGNORECASE)  # the model's body, not the garment
_WAIST_FIELD = re.compile(r'^Waist Size: (\d{2}(?:\.\d)?) ?(?:in|["“”″]|$)', re.IGNORECASE | re.MULTILINE)
_FRACTIONS = {'½': '1/2', '¼': '1/4', '¾': '3/4', '⅛': '1/8', '⅜': '3/8', '⅝': '5/8', '⅞': '7/8'}


def _plain(text):
    text = re.sub('[\u00a0\u2007\u2009\u202f]', ' ', text or '')
    return re.sub('(?<=\\d) ?([½¼¾⅛⅜⅝⅞])', lambda m: ' ' + _FRACTIONS[m.group(1)], text)


def _small_round_waist(cm, text, hips):
    """True when an unlabelled waist read as flat is really a small waist all the way round ("24 in waist"): it
    equals the seller's Waist Size field, the hips are far too wide for it, or the garment is an XS."""
    field = _WAIST_FIELD.search(text)
    if field and abs(float(field.group(1)) - cm / 2.54) <= 1:
        return True
    return cm >= 50 and (any(hip > 1.3 * cm and 2 * cm > hip + 8 for hip in hips)
                         or bool(re.search(r'\bx?xs\b', text, re.IGNORECASE)))


def _without_size_fields(text):
    return _SPECIFICS.sub(lambda m: '\n'.join(line for line in m.group(1).split('\n')
                                              if re.match(r'(?:front |back )?rise\b', line, re.IGNORECASE)), text)


_OTHER_SLEEVE = re.compile(r'under ?arm|arm ?pit|inside|inner|inseam|'
                           r"ab achsel|von (?:der )?achsel|innen|sous (?:le )?bras|depuis l'aisselle|"
                           r"dall'ascella|sotto (?:l')?ascella", re.IGNORECASE)
_CLAUSE_BREAK = re.compile(r'[\n,;•|·]')
_BOUNDS_CM = {'pit_to_pit': (25, 80), 'chest': (25, 80), 'chest_round': (80, 170), 'shoulders': (30, 65), 'sleeve': (35, 75),
              'length': (40, 130)}
# Garment types whose measurements are outside the clothing bounds above: a scarf is often 150-200 cm long.
TYPE_BOUNDS_CM = {'scarf': {'length': (100, 300)}, 'trousers': _TROUSER_BOUNDS_CM,
                  'shorts': {**_TROUSER_BOUNDS_CM, 'inseam': (5, 45), 'leg_opening': (18, 40)}}
_CONFLICT_CM = 1.5


def _to_cm(number, unit, numerator=None, denominator=None):
    value = float(number.replace(',', '.'))
    if numerator and denominator and int(denominator):
        value += int(numerator) / int(denominator)
    unit = unit.lower()
    return round(value, 1) if unit.startswith('c') else round(value * 2.54, 1)


def parse_detailed(text, garment_type=None):
    """Seller-stated measurements in `text`: {name: (cm, value as written, unit, text read, flat)}. flat is False
    for a chest (or a trouser waist, seat or thigh) given all the way round ("Bröstomfång ca 118 cm"): cm is then half the value as written. Only values with an explicit unit
    (cm, in, ") on the same line as the measurement's name are read. A measurement stated twice with
    different values is left out as a conflict, so it is never silently chosen. Values outside sensible
    bounds for a flat garment measurement (a circumference, a tag size, a shirt sleeve from the centre back)
    are not read. garment_type: a type in TYPE_BOUNDS_CM (scarf, trousers, shorts) uses its own bounds instead, and
    trousers and shorts their own names; without one, trouser measurements are not read."""
    text = original = _plain(text)
    bounds = {**_BOUNDS_CM, **TYPE_BOUNDS_CM.get(garment_type, {})}
    found, conflicts, taken, hips, unsure_waist = {}, set(), [], [], False
    trousers = garment_type in ('trousers', 'shorts')
    if trousers:
        text = _without_size_fields(text)
    for name, forward, backward in _TROUSER_PATTERNS if trousers else _PATTERNS:
        for match in [*forward.finditer(text), *backward.finditer(text)]:
            span = match.span()
            if any(start < span[1] and span[0] < end for start, end in taken):
                continue
            if name == 'sleeve':
                before = text[:span[0]]
                clause = before[max((m.end() for m in _CLAUSE_BREAK.finditer(before)), default=0):]
                after = _CLAUSE_BREAK.split(text[span[1]:], maxsplit=1)[0]
                if _OTHER_SLEEVE.search(clause + match.group(0) + after):
                    continue  # measured from the armpit: not the shoulder-seam sleeve the app uses
            if trousers and name in ('waist', 'waist_round', 'inseam'):
                clause = _SENTENCE_BREAK.split(text[:span[0]])[-1]
                if _TAG.search(clause + match.group(0)):
                    continue
            layer = name.removesuffix('_round')
            said_flat = trousers and layer in _FLAT_MAX_CM and bool(
                _FLAT.search(match.group(0) + re.split(r'[\n,;|•·\d]|\.\s', text[span[1]:span[1] + 20])[0]))
            if trousers and _MODEL.search(re.split(r'\n|\.\s', text[:span[0]])[-1]):
                continue
            if trousers and (_SIZE_LIST.match(text, span[1]) or re.match(r'[ \t]+to\b', text[span[1]:]) or (
                    match.re is forward and _NUMBER_FIRST.match(re.split(r'[\n,;|•·]', text[:span[0]])[-1]))):
                continue
            number, numerator, denominator, upper, unit = match.groups()
            if upper:
                low_value, high_value = float(number.replace(',', '.')), float(upper.replace(',', '.'))
                unit_key = 'cm' if unit.lower().startswith('c') else 'in'
                if numerator or not 0 <= high_value - low_value <= _RANGE_MAX[unit_key]:
                    continue  # a wide or odd range: ambiguous, so not read
                number = f'{(low_value + high_value) / 2:g}'
            cm = _to_cm(number, unit, numerator, denominator)
            flat = not name.endswith('_round')
            value = float(number.replace(',', '.')) + (int(numerator) / int(denominator) if numerator and denominator and int(denominator) else 0)
            low, high = bounds[name]
            if layer == 'seat':
                hips.append(cm)
            if said_flat and (unit.lower()[0] == 'c' or cm <= _FLAT_MAX_INCHES_CM):
                if not flat:
                    continue
                high = _FLAT_MAX_CM[layer]
            if not low <= cm <= high:
                continue
            taken.append(span)
            if not flat:
                cm = round(cm / 2, 1)
            key = 'pit_to_pit' if name in ('chest', 'chest_round') else name.removesuffix('_round')
            raw = re.sub(r'\s+', ' ', match.group(0)).strip()
            if key in found:
                if abs(found[key][0] - cm) > _CONFLICT_CM and name not in ('chest', 'chest_round'):
                    conflicts.add(key)  # a bare "chest" or a circumference never overrules an explicit pit to pit
            else:
                if name == 'waist':
                    unsure_waist = trousers and not said_flat
                found[key] = (cm, round(value, 2), 'cm' if unit.lower().startswith('c') else 'in', raw, flat)
    if unsure_waist and _small_round_waist(found['waist'][0], original, hips):
        found.pop('waist')
    for key in conflicts:
        found.pop(key, None)
    return found


# "200 x 30 cm", "72x12 in", "180 × 25cm": a scarf's length and width written without names. Only with a unit.
_DIMENSIONS = re.compile(r'(?<![\d.,])(\d{1,3}(?:[.,]\d)?)[ \t]*(?:cm)?[ \t]*[x×*][ \t]*(\d{1,3}(?:[.,]\d)?)[ \t]*'
                         r'(cm\b|in\b|inch(?:es)?\b|"|”|″)', re.IGNORECASE)


def scarf_length(text):
    """(length in cm, value as written, unit, text read) from "200 x 30 cm" in text, or None. The longer side is
    the length. Values outside the scarf bounds, or two different lengths in the text, are not read."""
    low, high = TYPE_BOUNDS_CM['scarf']['length']
    found = {}
    for match in _DIMENSIONS.finditer(text or ''):
        first, second, unit = match.groups()
        value = max(float(first.replace(',', '.')), float(second.replace(',', '.')))
        cm = _to_cm(f'{value:g}', unit)
        if low <= cm <= high:
            found.setdefault(cm, (cm, value, 'cm' if unit.lower().startswith('c') else 'in', match.group(0).strip()))
    if len({round(cm) for cm in found}) != 1:
        return None  # none, or a conflict: never silently chosen
    return next(iter(found.values()))


def parse_measurements(text):
    """{name: (cm, text read)}: parse_detailed without the value and unit as written."""
    return {name: (cm, raw) for name, (cm, value, unit, raw, flat) in parse_detailed(text).items()}


def measurement_key(name, garment_type):
    """The app's own name for a parsed measurement: knitwear has 'length', jackets, coats and shirts
    'back_length'."""
    if name == 'length' and garment_type in ('jacket', 'coat', 'shirt', 'waistcoat'):
        return 'back_length'
    return name
