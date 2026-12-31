"""Body measurements from a tailor, kept only in your local database.

These are measurements of your body, not of a garment, so they are never compared directly with a
listing. They are the default basis for every garment range under Mine mål: garment_ranges() adds the
ease in EASE to each body measurement. A range you type in yourself for one garment type replaces the
default for that measurement (fit.load_targets).

The values live in the body_measurements table of wardrobe.sqlite3, which is not in the repository.
Nothing here is sent anywhere, and no real measurements belong in this file or in the tests.
"""
import datetime

CIRCUMFERENCE, LENGTH = 'circumference', 'length'

# (key, label, kind), grouped as on a tailor's measuring sheet. Circumferences are all the way round.
GROUPS = (
    ('Overkropp og jakke', (
        ('neck', 'Halsvidde', CIRCUMFERENCE),
        ('shoulder_width', 'Skulderbredde', LENGTH),
        ('chest', 'Brystomkrets', CIRCUMFERENCE),
        ('under_chest', 'Under brystet', CIRCUMFERENCE),
        ('waist', 'Midjeomkrets', CIRCUMFERENCE),
        ('hips', 'Hofteomkrets', CIRCUMFERENCE),
        ('back_length', 'Rygglengde', LENGTH),
        ('arm_length', 'Armlengde', LENGTH),
        ('armhole', 'Rundt skulderleddet (armhull)', CIRCUMFERENCE),
        ('upper_arm', 'Overarm', CIRCUMFERENCE),
        ('elbow', 'Albue', CIRCUMFERENCE),
        ('wrist', 'Håndledd', CIRCUMFERENCE),
    )),
    ('Bukser', (
        ('trouser_waist', 'Livvidde der buksa sitter', CIRCUMFERENCE),
        ('trouser_hips', 'Hoftevidde', CIRCUMFERENCE),
        ('front_rise', 'Livhøyde foran (skritt til liv)', LENGTH),
        ('back_rise', 'Livhøyde bak (skritt til liv)', LENGTH),
        ('outseam', 'Ytre benlengde', LENGTH),
        ('inseam', 'Innerbenslengde', LENGTH),
        ('thigh', 'Lår', CIRCUMFERENCE),
        ('knee', 'Kne', CIRCUMFERENCE),
        ('ankle', 'Ankel / fot rundt', CIRCUMFERENCE),
    )),
)
LABELS = {key: label for _, items in GROUPS for key, label, _ in items}
KINDS = {key: kind for _, items in GROUPS for key, _, kind in items}
ORDER = list(LABELS)

MAX_CM = 300.0

# Garment range = body measurement (halved for a flat width) + ease, per garment type:
# garment measurement -> (body measurement, divide by, least ease, most ease), in cm.
# Rules of thumb for classic menswear; adjust them here, or set a range under Mine mål for one garment.
# Not derived, since the body doesn't decide them: the length of a coat or waistcoat, the inseam of shorts,
# leg openings, scarves, and the shoulders of knitwear (often dropped).
_TROUSERS = {
    'waist': ('trouser_waist', 2, 1, 2),
    'seat': ('trouser_hips', 2, 1.5, 3.5),
    'front_rise': ('front_rise', 1, -2, 0),
    'back_rise': ('back_rise', 1, -2, 2),
    'thigh': ('thigh', 2, 2.5, 4.5),
}
EASE = {
    'jacket': {
        'pit_to_pit': ('chest', 2, 4.5, 6.5),
        'shoulders': ('shoulder_width', 1, -1, 1),
        'sleeve': ('arm_length', 1, -1, 1),
        'back_length': ('back_length', 1, -2, 1),
        'waist': ('waist', 2, 3, 7),
    },
    'coat': {  # worn over a jacket
        'pit_to_pit': ('chest', 2, 7.5, 9.5),
        'shoulders': ('shoulder_width', 1, 0, 4),
        'sleeve': ('arm_length', 1, 0, 3),
    },
    'waistcoat': {
        'pit_to_pit': ('chest', 2, 1.5, 3.5),
        'waist': ('waist', 2, 1, 5),
    },
    'shirt': {
        'collar': ('neck', 1, 1, 2),
        'pit_to_pit': ('chest', 2, 2.5, 4.5),
        'sleeve': ('arm_length', 1, 0, 3),
        'back_length': ('back_length', 1, -4, 6),
    },
    'knitwear': {
        'pit_to_pit': ('chest', 2, 0.5, 3.5),
        'length': ('back_length', 1, -12, -8),
        'sleeve': ('arm_length', 1, 0, 4),
    },
    'trousers': {**_TROUSERS, 'inseam': ('inseam', 1, 0, 8)},
    'shorts': dict(_TROUSERS),
}

SCHEMA = '''CREATE TABLE IF NOT EXISTS body_measurements (
    name TEXT PRIMARY KEY, value_cm REAL NOT NULL, source TEXT DEFAULT '',
    measured_on TEXT DEFAULT '', notes TEXT DEFAULT '')'''


def ensure_table(conn):
    """Create the table if it is missing. Additive: never touches rows that are already there."""
    conn.execute(SCHEMA)


def load(conn):
    """name -> {'value_cm', 'source', 'measured_on', 'notes'} for every saved, known measurement."""
    ensure_table(conn)
    saved = {}
    for name, value, source, measured_on, notes in conn.execute(
            'SELECT name,value_cm,source,measured_on,notes FROM body_measurements'):
        if name in LABELS:
            saved[name] = {'value_cm': value, 'source': source or '', 'measured_on': measured_on or '',
                           'notes': notes or ''}
    return saved


def garment_ranges(conn):
    """{garment_type: {name: (low, high)}} derived from the saved body measurements plus EASE.

    A body measurement that is missing gives no range: nothing is guessed."""
    saved = load(conn)
    return {kind: ranges for kind, rules in EASE.items()
            if (ranges := {name: (round(saved[key]['value_cm'] / divide + low, 1),
                                  round(saved[key]['value_cm'] / divide + high, 1))
                           for name, (key, divide, low, high) in rules.items() if key in saved})}


def _date_text(measured_on):
    if measured_on is None:
        return ''
    if isinstance(measured_on, datetime.date):
        return measured_on.isoformat()
    return str(measured_on).strip()


def save(conn, values, source='', measured_on=None):
    """values: {name: value in cm, or None to remove it}. Returns how many rows changed.

    Only new or changed values take the given source and date, so typing in one corrected number
    doesn't relabel the rest. Unknown names are ignored; a value outside 0-300 cm raises ValueError
    before anything is written.
    """
    ensure_table(conn)
    for name, value in values.items():
        if name in LABELS and value is not None and not 0 < float(value) <= MAX_CM:
            raise ValueError(f'{LABELS[name]}: {value} cm er ikke et gyldig kroppsmål')
    current = load(conn)
    source, date_text = (source or '').strip(), _date_text(measured_on)
    changed = 0
    for name, value in values.items():
        if name not in LABELS:
            continue
        if value is None:
            if name in current:
                conn.execute('DELETE FROM body_measurements WHERE name=?', (name,))
                changed += 1
            continue
        value = round(float(value), 1)
        if name in current and current[name]['value_cm'] == value:
            continue
        conn.execute('''INSERT INTO body_measurements(name,value_cm,source,measured_on) VALUES(?,?,?,?)
            ON CONFLICT(name) DO UPDATE SET value_cm=excluded.value_cm, source=excluded.source,
            measured_on=excluded.measured_on''', (name, value, source, date_text))
        changed += 1
    conn.commit()
    return changed


def flat_equivalent(name, value_cm):
    """Half a circumference: the body's own flat width, with no ease added. None for lengths.

    Useful as a floor when reading listings (a garment's flat width must be larger than this),
    never as a garment size.
    """
    if value_cm is None or KINDS.get(name) != CIRCUMFERENCE:
        return None
    return round(value_cm / 2, 1)
