"""Does a listing's title show your size? Used only to decide what the free text check fetches first.

From your body measurements (body.py, via size_search.py's label sizes) a title is read as:
- 'yours'  it shows a size near yours: W42 or 42x32 trousers, a 46R or EU 58 jacket, an XL jumper;
- 'other'  it shows sizes, none of them near yours;
- None     it shows no size this can read.
A title never rejects anything: vintage labels are unreliable, so 'other' only means "checked later". Nothing
here becomes a measurement or changes the traffic light.

Numbers: trousers by waist label (W42, 42W, 42x32, waist 42) and European size words (storlek 60, Gr. 58,
taglia 60 ...); jackets, suits, coats and waistcoats by chest label (46R, 48 long, chest 46, 46") and European
size words. Letters (S ... XXXL) are read for every top, from your chest. Short and stout sizes are read for
jackets, coats and waistcoats too: German untersetzt sizes after a size word ("Gr. 29", "Größe 28 untersetzt")
and Swedish D sizes ("D116"), from size_search.py's untersetzt / sv_d sizes.
"""
import re

import size_search

# European size words; a bare "size 44" or "sz 44" can be either (US trousers: waist 44), so it counts both ways.
_EU = re.compile(r'\b(?:storlek|stl|strl|str|gr|größe|grösse|groesse|taglia|tg|taille|maat|eu|it|de|c)\.?'
                 r'[ \t:]*(\d{2})\b', re.IGNORECASE)
_EITHER = re.compile(r'\b(?:size|sz)\.?[ \t:]*(\d{2})\b', re.IGNORECASE)
# Short and stout sizes: a German untersetzt size after a size word (Gr. 29, Größe 28), a Swedish D size (D116).
_SHORT = re.compile(r'\b(?:gr|größe|grösse|groesse|size|sz|untersetzt)\.?[ \t:]*(2\d|3[0-6])\b(?![ \t]?(?:cm|mm|"|”|in\b))',
                    re.IGNORECASE)
_SHORT_AFTER = re.compile(r'\b(2\d|3[0-6])[ \t]*\(?untersetzt', re.IGNORECASE)
_SV_D = re.compile(r'\bD[ \t]?(\d{3})\b')
_TROUSER_INCH = re.compile(r'\bw[ \t]?(\d{2})\b|\b(\d{2})[ \t]?w\b|\b(\d{2})[ \t]?[x/][ \t]?\d{2}\b|'
                           r'\bwaist[ \t:]*(\d{2})\b', re.IGNORECASE)
_CHEST_INCH = re.compile(r'\b(\d{2})[ \t]?(?:r|s|l|xl|reg|regular|long|short)\b|\bchest[ \t:]*(\d{2})\b|'
                         r'\b(\d{2})(?:"|”|in\b|inch)', re.IGNORECASE)
# Not "Men's" (s), "M&S" (m) or "L32" (inseam): no letter, digit, apostrophe, & or hyphen on either side.
_LETTER = re.compile(r"(?<![\w'’&-])(xxs|xs|s|small|m|medium|l|large|xl|xxl|2xl|xxxl|3xl|4xl|xxxxl|"
                     r"extra[ -]large)(?![\w'’&-])", re.IGNORECASE)
_LETTERS = {'xxs': 0, 'xs': 1, 's': 2, 'small': 2, 'm': 3, 'medium': 3, 'l': 4, 'large': 4, 'xl': 5,
            'extra large': 5, 'extra-large': 5, 'xxl': 6, '2xl': 6, 'xxxl': 7, '3xl': 7, 'xxxxl': 8, '4xl': 8}
_WAIST_TYPES = {'trousers', 'shorts'}   # sized by the waist
_LETTER_TYPES = {'jacket', 'coat', 'waistcoat', 'knitwear', 'shirt'}
# Chest (cm) where each letter starts, as clothing makers roughly use them: S from 88, M 96, L 104, XL 112 ...
_LETTER_START = {2: 88, 3: 96, 4: 104, 5: 112, 6: 120, 7: 128, 8: 136}


def letter_sizes(chest_cm):
    """The letter your chest falls in and the next one up (vintage runs small): 117 cm -> {XL, XXL}."""
    if not chest_cm:
        return set()
    letter = max((n for n, start in _LETTER_START.items() if chest_cm >= start), default=2)
    return {letter, letter + 1}


def _numbers(pattern, title):
    return [int(n) for match in pattern.findall(title)
            for n in (match if isinstance(match, tuple) else (match,)) if n]


def short_matches(title, near):
    """(found, near yours) for short and stout sizes in a title: German untersetzt and Swedish D sizes."""
    if not near.get('untersetzt'):
        return False, False
    german = _numbers(_SHORT, title) + _numbers(_SHORT_AFTER, title)
    swedish = [n for n in _numbers(_SV_D, title) if 80 <= n <= 160 and n % 4 == 0]
    mine = set(near['untersetzt']) | {int(d[1:]) for d in near.get('sv_d', [])}
    found = german + swedish
    return bool(found), any(n in mine for n in found)


def reader(body_values):
    """A function (title, garment type) -> 'yours' / 'other' / None for these body measurements."""
    chest = body_values.get('chest')
    chest = chest.get('value_cm') if isinstance(chest, dict) else chest
    letters = letter_sizes(chest)
    sizes = {kind: size_search.label_sizes(kind, body_values) for kind in size_search.BODY_KEY}

    def read(title, kind):
        title = title or ''
        found = yours = False
        near = sizes.get(kind) or {}
        if near:
            either = _numbers(_EITHER, title)
            inch = _numbers(_TROUSER_INCH if kind in _WAIST_TYPES else _CHEST_INCH, title) + either
            eu = [n for n in _numbers(_EU, title) + either if 40 <= n <= 70]
            low, high = near['inch'][0], near['inch'][-1] + 1   # 42/44 -> 42 to 45
            found |= bool(inch or eu)
            yours |= any(low <= n <= high for n in inch)
            yours |= any(near['eu'][0] <= n <= near['eu'][-1] for n in eu)
            short_found, short_yours = short_matches(title, near)
            found |= short_found
            yours |= short_yours
        if kind in _LETTER_TYPES and letters:
            found_letters = {_LETTERS[m.lower()] for m in _LETTER.findall(title)}
            found |= bool(found_letters)
            yours |= bool(found_letters & letters)
        if yours:
            return 'yours'
        return 'other' if found else None
    return read


# --- Clearly the wrong size: left out before any eBay call ------------------------------------------
# The reader above only orders the text check. This part decides what is never fetched at all: a title (or the
# seller's "Size:" field) that shows ONLY sizes far from yours, such as "extra small" when you wear XL or a W30
# when you wear W42. Stricter patterns than the reader's: a title word that might be something else ("small
# check", "1940s", "28 inch length", "waist 42 cm") is not read as a size, and one size near yours anywhere in
# the title keeps the listing. The gaps are generous on purpose (vintage labels run small and vary) and can be
# changed under "size_reject" in search_filters.json.

DEFAULT_GAPS = {'enabled': True, 'letter_gap': 2, 'inch_gap': 3, 'eu_gap': 4}

_NOT_A_WORD = r"\w'’&/.-"
_STRICT_LETTER = re.compile(rf"(?<![{_NOT_A_WORD}])(xxxs|xxs|xs|s|m|l|xl|xxl|2xl|xxxl|3xl|4xl|xxxxl)"
                            rf"(?![{_NOT_A_WORD}])", re.IGNORECASE)
_LETTER_WORDS = re.compile(r'\b(xx[ -]?small|extra[ -]?extra[ -]?small|extra[ -]?small|x[ -]?small|'
                           r'xxx[ -]?large|xx[ -]?large|extra[ -]?extra[ -]?large|extra[ -]?large|x[ -]?large)\b',
                           re.IGNORECASE)
# "small", "medium" and "large" alone are often not a size ("small check"); only after a size word.
_SIZE_WORD = r'(?:size|sz|str|strl|stl|storlek|størrelse|gr|größe|taille|taglia|tg|maat)'
_PLAIN_WORDS = re.compile(rf'\b{_SIZE_WORD}\.?[ \t:]*(small|medium|large)\b', re.IGNORECASE)
_WORD_LETTER = {'xxsmall': 0, 'extraextrasmall': 0, 'extrasmall': 1, 'xsmall': 1, 'small': 2, 'medium': 3,
                'large': 4, 'xlarge': 5, 'extralarge': 5, 'xxlarge': 6, 'extraextralarge': 6, 'xxxlarge': 7}
_STRICT_LETTERS = {**_LETTERS, 'xxxs': -1}
_LETTER_NAMES = {-1: 'XXXS', 0: 'XXS', 1: 'XS', 2: 'S', 3: 'M', 4: 'L', 5: 'XL', 6: 'XXL', 7: 'XXXL', 8: '4XL'}
_NO_CM = r'(?![ \t]?(?:cm|mm))'
_STRICT_TROUSER = re.compile(rf'\bw[ \t]?(\d{{2}})\b{_NO_CM}|\b(\d{{2}})[ \t]?w\b|\b(\d{{2}})[ \t]?[x/][ \t]?\d{{2}}\b{_NO_CM}|'
                             rf'\bwaist[ \t:]*(\d{{2}})\b(?![ \t]?(?:cm|mm|"|”|in\b|inch))', re.IGNORECASE)
_STRICT_CHEST = re.compile(rf'\b(\d{{2}})[ \t]?(?:r|l|reg|regular|long)\b|\bchest[ \t:]*(\d{{2}})\b{_NO_CM}',
                           re.IGNORECASE)
_STRICT_EU = re.compile(rf'\b(?:storlek|størrelse|stl|strl|str|gr|größe|grösse|groesse|taglia|tg|taille|maat|eu)\.?'
                        rf'[ \t:]*(\d{{2}})\b{_NO_CM}', re.IGNORECASE)
_STRICT_EITHER = re.compile(rf'\b(?:size|sz)\.?[ \t:]*(\d{{2}})\b{_NO_CM}', re.IGNORECASE)
_INCH_RANGE = {'trousers': (24, 60), 'shorts': (24, 60)}          # anything else in inches: chest 30 to 60
_SIZE_FIELD = re.compile(r"^[^:\n]*\bsize\b[^:\n]*:[ \t]*([^\n]{1,40})$", re.IGNORECASE | re.MULTILINE)


def _distance(n, low, high):
    return low - n if n < low else n - high if n > high else 0


def gaps(config=None):
    """The rejection gaps: DEFAULT_GAPS, overridden by the "size_reject" object in search_filters.json."""
    merged = dict(DEFAULT_GAPS)
    merged.update({k: v for k, v in ((config or {}).get('size_reject') or {}).items() if k in DEFAULT_GAPS})
    return merged


def rejecter(body_values, config=None):
    """A function (text, garment type) -> a short Norwegian reason when the text shows only sizes clearly far
    from yours, else None. Without body measurements (or with size_reject disabled) it never rejects."""
    settings = gaps(config)
    chest = body_values.get('chest') if body_values else None
    chest = chest.get('value_cm') if isinstance(chest, dict) else chest
    letters = letter_sizes(chest)
    sizes = {kind: size_search.label_sizes(kind, body_values or {}) for kind in size_search.BODY_KEY}

    def reject(text, kind):
        if not settings['enabled'] or not text:
            return None
        far, near_found = [], False
        near = sizes.get(kind) or {}
        if near:
            low, high = near['inch'][0], near['inch'][-1] + 1
            eu_low, eu_high = near['eu'][0], near['eu'][-1]
            plausible = _INCH_RANGE.get(kind, (30, 60))
            inch = [n for n in _numbers(_STRICT_TROUSER if kind in _WAIST_TYPES else _STRICT_CHEST, text)
                    if plausible[0] <= n <= plausible[1]]
            eu = [n for n in _numbers(_STRICT_EU, text) if 40 <= n <= 70]
            either = _numbers(_STRICT_EITHER, text)
            for n in inch:
                (far if _distance(n, low, high) > settings['inch_gap'] else []).append(str(n))
                near_found |= _distance(n, low, high) <= settings['inch_gap']
            for n in eu:
                (far if _distance(n, eu_low, eu_high) > settings['eu_gap'] else []).append(f'EU {n}')
                near_found |= _distance(n, eu_low, eu_high) <= settings['eu_gap']
            for n in either:  # "size 44": inches or European, so far only when far both ways
                ways = []
                if plausible[0] <= n <= plausible[1]:
                    ways.append(_distance(n, low, high) <= settings['inch_gap'])
                if 40 <= n <= 70:
                    ways.append(_distance(n, eu_low, eu_high) <= settings['eu_gap'])
                if ways:
                    near_found |= any(ways)
                    if not any(ways):
                        far.append(str(n))
            near_found |= short_matches(text, near)[1]   # "Gr. 29" untersetzt is your size, never far
        if kind in _LETTER_TYPES and letters:
            found = [_STRICT_LETTERS[m.lower()] for m in _STRICT_LETTER.findall(text)]
            found += [_WORD_LETTER[re.sub(r'[ -]', '', m.lower())] for m in _LETTER_WORDS.findall(text)]
            found += [_WORD_LETTER[m.lower()] for m in _PLAIN_WORDS.findall(text)]
            for value in found:
                distance = min(abs(value - mine) for mine in letters)
                if distance >= settings['letter_gap']:
                    far.append(_LETTER_NAMES[value])
                else:
                    near_found = True
        if far and not near_found:
            return 'størrelse ' + '/'.join(dict.fromkeys(far)) + ' – langt fra din'
        return None
    return reject


def size_field_text(listing_text):
    """The seller's size fields from the item specifics ("Size: XS", "Waist Size: 32") as one line that
    rejecter() reads like a title ("size XS size 32"). Empty when there are none."""
    return ' '.join(f'size {value.strip()}' for value in _SIZE_FIELD.findall(listing_text or ''))
