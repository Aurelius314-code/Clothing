"""Your taste: listings naming a loud pattern are moved down, listings naming a cloth you prefer are moved up.

Two word lists live in style_preferences.json next to the app (local, not in the repository). Without that file
the defaults below are used. Edit both under ⚙️ Søkefiltre in the app. Neither list hides anything; they only
change the order: in the DeepSeek queue, and among listings with the same rank in Annonser.

- Loud patterns are read from the title only, since a description often says "check the photos". A loud
  garment with a plain title still gets through.
- Preferred cloth (melton, kersey ...) is read from the title and the seller's text, since sellers often name
  the cloth only in the description. Naming a cloth is the seller's word, not proof of the composition.
"""
import json
import os
import tempfile
from pathlib import Path

import shortlist

PREFERENCES = Path(__file__).with_name('style_preferences.json')

# Loud patterns and colours in English, Swedish and Norwegian. Subtle weaves (herringbone, pinstripe, birdseye,
# barleycorn, nailhead) are deliberately not here.
DEFAULT_LOUD = [
    'check', 'checked', 'checks', 'checkered', 'chequered', 'plaid', 'tartan', 'windowpane', 'window pane', 'overcheck', 'over check',
    'houndstooth', 'dogtooth', 'glen check', 'glen plaid', 'prince of wales', 'gun club', 'argyle', 'fair isle',
    'nordic', 'jacquard', 'intarsia', 'patterned', 'multicolour', 'multicolor', 'multi colour', 'colourful',
    'colorful', 'novelty', 'rutig', 'rutet', 'rutete', 'ruta', 'överruta', 'mönstrad', 'mønstret', 'flerfärgad',
]
# Heavy, dense cloth worth seeing first.
DEFAULT_PREFERRED = ['melton', 'kersey', '32 oz', '32oz', '30 oz', '30oz', 'navy issue', 'naval issue']

_KEYS = {'loud': 'loud_patterns', 'preferred': 'preferred_words'}
_DEFAULTS = {'loud': DEFAULT_LOUD, 'preferred': DEFAULT_PREFERRED}


def _read(path):
    try:
        data = json.loads(Path(path or PREFERENCES).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}  # no file yet, or a broken one: the defaults, rather than no sorting at all


def load(path=None, kind='loud'):
    """A word list ('loud' or 'preferred'): your own if you have saved one, else the defaults."""
    words = _read(path).get(_KEYS[kind])
    if isinstance(words, list):
        return [str(w).strip() for w in words if str(w).strip()]
    return list(_DEFAULTS[kind])


def save(loud=None, path=None, preferred=None):
    """Write the lists given; a list not given keeps what is saved. Never leaves a half-written file."""
    path = Path(path or PREFERENCES)
    data = {_KEYS[k]: load(path, k) for k in _KEYS}
    for kind, words in (('loud', loud), ('preferred', preferred)):
        if words is not None:
            data[_KEYS[kind]] = [w.strip() for w in words if w.strip()]
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.style-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def matcher(words=None, kind='loud'):
    """A function text -> the first listed word it names (whole words, any case), or ''. Compiled once."""
    padded = [(word, ' ' + shortlist._normalise(word) + ' ') for word in (load(kind=kind) if words is None else words)]
    padded = [(word, norm) for word, norm in padded if norm.strip()]

    def found(text):
        text = ' ' + shortlist._normalise(text) + ' '
        return next((word for word, norm in padded if norm in text), '')
    return found
