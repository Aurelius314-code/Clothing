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
    ('pit_to_pit', r'(?:arm)?pit[ \t-]*(?:to[ \t-]*)?(?:arm)?pit|under ?arm[ \t-]*to[ \t-]*under ?arm|p2p|across (?:the )?chest|chest across|'
                   r'chest (?:width|flat|laid flat|\(flat\)|\((?:arm)?pit[ \t-]*(?:to[ \t-]*)?(?:arm)?pit\))|'
                   r'(?:bröstvidd|brystvidde)(?: \((?:från |fra )?(?:arm)?h(?:åla|ule) (?:till|til) (?:arm)?h(?:åla|ule)\)| \(?(?:liggande|platt|flat)\)?)?|'
                   r'armhåla till armhåla|armhule til armhule|'
                   # German, French and Italian, for the other European eBay sites
                   r'achsel[ \t-]*(?:zu|bis)?[ \t-]*achsel|brustbreite|brustweite einfach|brustweite|'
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
               r'sleeves?(?: length)? from (?:the )?shoulder(?: seam)?|'
               r'sleeves?(?: length)?(?: \([^)\n]{0,30}\))?|ytterärmslängd|ytterärm|ärmlängd|ermelengde|'
               r'ärmellänge|armlänge|ärmel|longueur (?:de |des )?manches?|manches?|'
               r'lunghezza (?:della |delle )?manic(?:a|he)|manica|maniche'),
    ('shoulders', r'(?<!from )(?<!from the )shoulders?(?: width| across)?(?: \(?seam to seam\)?)?(?: to shoulder)?'
                  r'(?![ \t]*(?:seam[ \t]*)?to[ \t]+(?:the[ \t]+)?(?:end|cuff|sleeve|hem|wrist|bottom))|'
                  r'axelbredd|axel[ \t-]*till[ \t-]*axel|skulderbredde|skulder[ \t-]*til[ \t-]*skulder|'
                  r'schulterbreite|schulter zu schulter|schultern?(?![ \t]*bis)|'
                  r"largeur (?:des |d')?[ée]paules|[ée]paules?(?![ \t]*(?:[àa]|au|jusqu))|"
                  r'larghezza (?:delle )?spalle|spall[ae](?![ \t]*(?:a|al|fino))'),
    # Trousers. Only a waist stated as flat (across, laid flat) or as a circumference is read: "Waist 34 in" on its
    # own is usually the size on the tag. A plain "rise" counts as the front rise only when short enough to be one.
    ('waist', r'across (?:the )?waist(?:band)?|waist(?:band)? (?:across|flat|laid flat|\((?:laid )?flat\))|flat waist|'
              r'midja (?:platt|liggande|rakt över)|midjevidd (?:platt|liggande)|livvidde (?:flatt|liggende)|bundweite flach'),
    ('waist_round', r'waist circumference|waist (?:all (?:the way )?)?round|midjeomkrets|midjeomfång|livvidde rundt|bundumfang'),
    ('front_rise', r'front rise|rise \(front\)|grenhöjd fram|gren fram|livhøyde foran|leibhöhe vorne'),
    ('back_rise', r'back rise|rise \(back\)|grenhöjd bak|gren bak|livhøyde bak|leibhöhe hinten'),
    ('rise', r'rise'),
    ('inseam', r'inside leg(?: length)?|inseam|inner leg|innerbenslängd|innerbenlengde|schrittlänge|entrejambe'),
    ('leg_opening', r'width at (?:the )?hem|hem width|leg opening|leg width at hem|bottom width|benvidd(?: nertill)?|'
                    r'benåpning|benöppning|fußweite'),
    ('length', r'length from (?:the )?(?:base|bottom) of (?:the )?collar(?: seam)?|'
               r'(?:back |overall |total |body |front )?length(?: \([^)\n]{0,30}\))?|collar(?: seam)? to (?:the )?hem|'
               r'(?:back of (?:the )?)?neck(?: seam)? to (?:the )?hem|centre back(?: length)?|center back(?: length)?|'
               r'nape to hem|shoulder to hem|top to bottom|längd bak|lengde bak|längd|lengde|rygglängd|rygglengde|'
               r'gesamtlänge(?: des (?:sakkos|jacketts|mantels))?|rückenlänge|länge|longueur(?: totale| dos)?|lunghezza(?: totale| schiena)?'),
)
_NUMBER = r'(?<![\d.,])(\d{1,3}(?:[.,]\d{1,2})?)(?:[ \t-]+(\d)/(\d))?'
# A narrow range such as "approx 58 - 59 cm" is read as its middle; a wider one is left out as ambiguous.
_RANGE = r'(?:[ \t]*[-–][ \t]*(\d{1,3}(?:[.,]\d{1,2})?)(?![\d/]))?'
_RANGE_MAX = {'cm': 3.0, 'in': 1.0}
# The same range with the unit on both ends: "16.5” - 17.25”". A smaller second number ("28” — 1” spare")
# is not a range.
_RANGE_AFTER = re.compile(r'[ \t]*[-–—][ \t]*(\d{1,3}(?:[.,]\d{1,2})?)[ \t]*(?:cm\b|in\b|inch(?:es)?\b|"|”|“|″)', re.IGNORECASE)
_UNIT = r'[ \t]*(cm\b|centimet(?:er|re)s?\b|in\b|inch(?:es)?\b|tum\b|"|”|“|″|\'\')'
# "Collar seam to hem just under 30 in": the qualifier belongs to the number after it, so the number is read
# (and the number before the name, which belongs to the previous measurement, is not).
_SEPARATOR = (r'[ \t:=\-–—~]*(?:(?:is|are)[ \t]+)?'
              r'(?:approx(?:imately)?\.?[ \t]*|about[ \t]*|ca\.?[ \t]*|circa[ \t]*|c\.[ \t]*|roughly[ \t]*|around[ \t]*|'
              r'(?:just[ \t]+)?(?:under|over|below|above)[ \t]+)?')
_NOT_A_LETTER = r'(?<![^\W\d_])'
# "Pit to pit: 24 in" (tried first) and "24 inches pit to pit" / "24 in across the chest", on one line.
_PATTERNS = [(name, re.compile(rf'{_NOT_A_LETTER}(?:{words}){_SEPARATOR}{_NUMBER}{_RANGE}{_UNIT}', re.IGNORECASE),
              re.compile(rf'{_NUMBER}{_RANGE}{_UNIT}[ \t]+(?:in |of |across )?(?:the )?(?:{words})(?![^\W\d_])'
                         rf'(?!{_SEPARATOR}\d)(?=[ \t]*(?:$|[\n,;.)•|·]))', re.IGNORECASE))
             for name, words in _NAMES]
# Number before name ("24 in across the chest") counts only when the name ends its clause: in "15 in Pit to pit:
# 20 in" and "76 cm  Brustweite/chest width: 55 cm" the first number belongs to the measurement before.
_OTHER_SLEEVE = re.compile(r'under ?arm|arm ?pit|inside|inner|inseam|'
                           r"ab achsel|von (?:der )?achsel|innen|sous (?:le )?bras|depuis l'aisselle|"
                           r"dall'ascella|sotto (?:l')?ascella", re.IGNORECASE)
_CLAUSE_BREAK = re.compile(r'[\n,;•|·]')
_BOUNDS_CM = {'pit_to_pit': (25, 80), 'chest': (25, 80), 'chest_round': (80, 170), 'shoulders': (30, 65), 'sleeve': (35, 75),
              'length': (40, 130), 'waist': (25, 80), 'waist_round': (55, 160), 'front_rise': (15, 45), 'back_rise': (25, 60), 'rise': (15, 37),
              'inseam': (45, 100), 'leg_opening': (12, 40)}
_ROUND = {'chest_round': 'pit_to_pit', 'waist_round': 'waist'}  # read all the way round: halved to the flat width
_KEYS = {'chest': 'pit_to_pit', 'rise': 'front_rise', **_ROUND}
_CONFLICT_CM = 1.5


def _to_cm(number, unit, numerator=None, denominator=None):
    value = float(number.replace(',', '.'))
    if numerator and denominator and int(denominator):
        value += int(numerator) / int(denominator)
    unit = unit.lower()
    return round(value, 1) if unit.startswith('c') else round(value * 2.54, 1)


def parse_detailed(text):
    """Seller-stated measurements in `text`: {name: (cm, value as written, unit, text read, flat)}. flat is False
    for a chest given all the way round ("Bröstomfång ca 118 cm"): cm is then half the value as written. Only values with an explicit unit
    (cm, in, ") on the same line as the measurement's name are read. A measurement stated twice with
    different values is left out as a conflict, so it is never silently chosen. Values outside sensible
    bounds for a flat garment measurement (a circumference, a tag size, a shirt sleeve from the centre back)
    are not read."""
    text = text or ''
    found, conflicts, taken = {}, set(), []
    for name, forward, backward in _PATTERNS:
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
            number, numerator, denominator, upper, unit = match.groups()
            after = _RANGE_AFTER.match(text, span[1])
            if not upper and after and float(after.group(1).replace(',', '.')) >= float(number.replace(',', '.')):
                upper = after.group(1)
            if upper:
                low_value, high_value = float(number.replace(',', '.')), float(upper.replace(',', '.'))
                unit_key = 'cm' if unit.lower().startswith('c') else 'in'
                if numerator or name in ('waist', 'waist_round') or not 0 <= high_value - low_value <= _RANGE_MAX[unit_key]:
                    continue  # a wide or odd range, or a stretch waist (relaxed - stretched): ambiguous, so not read
                number = f'{(low_value + high_value) / 2:g}'
            cm = _to_cm(number, unit, numerator, denominator)
            flat = name not in _ROUND
            value = float(number.replace(',', '.')) + (int(numerator) / int(denominator) if numerator and denominator and int(denominator) else 0)
            low, high = _BOUNDS_CM[name]
            if not low <= cm <= high:
                continue
            taken.append(span)
            if not flat:
                cm = round(cm / 2, 1)
            key = _KEYS.get(name, name)
            raw = re.sub(r'\s+', ' ', match.group(0)).strip()
            if key in found:
                if abs(found[key][0] - cm) > _CONFLICT_CM and name not in ('chest', 'chest_round', 'rise', 'waist_round'):
                    conflicts.add(key)  # a bare "chest" or a circumference never overrules an explicit pit to pit
            else:
                found[key] = (cm, round(value, 2), 'cm' if unit.lower().startswith('c') else 'in', raw, flat)
    for key in conflicts:
        found.pop(key, None)
    return found


def parse_measurements(text):
    """{name: (cm, text read)}: parse_detailed without the value and unit as written."""
    return {name: (cm, raw) for name, (cm, value, unit, raw, flat) in parse_detailed(text).items()}


def measurement_key(name, garment_type):
    """The app's own name for a parsed measurement: knitwear has 'length', jackets, coats and shirts
    'back_length'."""
    if name == 'length' and garment_type in ('jacket', 'coat', 'shirt', 'waistcoat'):
        return 'back_length'
    return name
