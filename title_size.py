"""Does a listing's title show your size? Used only to decide what the free text check fetches first.

From your body measurements (body.py, via size_search.py's label sizes) a title is read as:
- 'yours'  it shows a size near yours: W42 or 42x32 trousers, a 46R or EU 58 jacket, an XL jumper;
- 'other'  it shows sizes, none of them near yours;
- None     it shows no size this can read.
A title never rejects anything: vintage labels are unreliable, so 'other' only means "checked later". Nothing
here becomes a measurement or changes the traffic light.

Numbers: trousers by waist label (W42, 42W, 42x32, waist 42) and European size words (storlek 60, Gr. 58,
taglia 60 ...); jackets, suits, coats and waistcoats by chest label (46R, 48 long, chest 46, 46") and European
size words. Letters (S ... XXXL) are read for every top, from your chest.
"""
import re

import size_search

# European size words; a bare "size 44" or "sz 44" can be either (US trousers: waist 44), so it counts both ways.
_EU = re.compile(r'\b(?:storlek|stl|strl|str|gr|größe|grösse|groesse|taglia|tg|taille|maat|eu|it|de|c)\.?'
                 r'[ \t:]*(\d{2})\b', re.IGNORECASE)
_EITHER = re.compile(r'\b(?:size|sz)\.?[ \t:]*(\d{2})\b', re.IGNORECASE)
_TROUSER_INCH = re.compile(r'\bw[ \t]?(\d{2})\b|\b(\d{2})[ \t]?w\b|\b(\d{2})[ \t]?[x/][ \t]?\d{2}\b|'
                           r'\bwaist[ \t:]*(\d{2})\b', re.IGNORECASE)
_CHEST_INCH = re.compile(r'\b(\d{2})[ \t]?(?:r|s|l|xl|reg|regular|long|short)\b|\bchest[ \t:]*(\d{2})\b|'
                         r'\b(\d{2})(?:"|”|in\b|inch)', re.IGNORECASE)
# Not "Men's" (s), "M&S" (m) or "L32" (inseam): no letter, digit, apostrophe, & or hyphen on either side.
_LETTER = re.compile(r"(?<![\w'’&-])(xxs|xs|s|small|m|medium|l|large|xl|xxl|2xl|xxxl|3xl|4xl|xxxxl|"
                     r"extra[ -]large)(?![\w'’&-])", re.IGNORECASE)
_LETTERS = {'xxs': 0, 'xs': 1, 's': 2, 'small': 2, 'm': 3, 'medium': 3, 'l': 4, 'large': 4, 'xl': 5,
            'extra large': 5, 'extra-large': 5, 'xxl': 6, '2xl': 6, 'xxxl': 7, '3xl': 7, 'xxxxl': 8, '4xl': 8}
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
            inch = _numbers(_TROUSER_INCH if kind == 'trousers' else _CHEST_INCH, title) + either
            eu = [n for n in _numbers(_EU, title) + either if 40 <= n <= 70]
            low, high = near['inch'][0], near['inch'][-1] + 1   # 42/44 -> 42 to 45
            found |= bool(inch or eu)
            yours |= any(low <= n <= high for n in inch)
            yours |= any(near['eu'][0] <= n <= near['eu'][-1] for n in eu)
        if kind in _LETTER_TYPES and letters:
            found_letters = {_LETTERS[m.lower()] for m in _LETTER.findall(title)}
            found |= bool(found_letters)
            yours |= bool(found_letters & letters)
        if yours:
            return 'yours'
        return 'other' if found else None
    return read
