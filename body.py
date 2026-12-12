"""Body measurements from a tailor, kept only in your local database.

These are measurements of your body, not of a garment. They are stored apart from the garment
ranges under Mine mål and are never compared directly with a listing: a garment needs ease on top
of a body measurement, and how much depends on the garment, the layer and the silhouette you want.
The traffic light keeps using only the garment ranges you set yourself.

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
