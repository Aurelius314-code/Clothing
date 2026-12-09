"""Your taste in patterns: listings whose title names a loud pattern are moved down, never hidden.

The words live in style_preferences.json next to the app (local, not in the repository). Without that file the
defaults below are used. Edit the list under ⚙️ Søkefiltre in the app.

Only the title is read, so a loud garment with a plain title still gets through, and a plain one called "check"
in some other sense can be moved down by mistake. It only changes the order: in the DeepSeek queue loud
listings come after every plain one, and in Annonser they come after plain listings with the same rank.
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


def load(path=None):
    """The loud-pattern words: your own list if you have saved one, else the defaults."""
    try:
        data = json.loads(Path(path or PREFERENCES).read_text(encoding='utf-8'))
        words = data.get('loud_patterns') if isinstance(data, dict) else None
        if isinstance(words, list):
            return [str(w).strip() for w in words if str(w).strip()]
    except (OSError, ValueError):
        pass  # no file yet, or a broken one: the defaults, rather than no sorting at all
    return list(DEFAULT_LOUD)


def save(words, path=None):
    """Write the list without risking a half-written file."""
    path = Path(path or PREFERENCES)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.style-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump({'loud_patterns': [w.strip() for w in words if w.strip()]}, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def matcher(words=None):
    """A function title -> the first loud word it names (whole words, any case), or ''. Compiled once."""
    padded = [(word, ' ' + shortlist._normalise(word) + ' ') for word in (load() if words is None else words)]
    padded = [(word, norm) for word, norm in padded if norm.strip()]

    def loud(title):
        text = ' ' + shortlist._normalise(title) + ' '
        return next((word for word, norm in padded if norm in text), '')
    return loud
