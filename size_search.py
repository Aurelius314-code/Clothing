"""Size words for searches, taken from your own body measurements (body.py).

A search for "grey flannel trousers" brings back every size, and most listings are the wrong one. Adding the
label sizes your body measurements point to ("grey flannel trousers 42") finds more listings in your size.

This is discovery only. A size label never becomes a garment measurement and never decides the traffic light,
which still uses your garment ranges under Mine mål. The plain search terms still run too, so a listing that
doesn't show its size in the text isn't lost. The sized searches go first, so --max-queries keeps them.

Rules of thumb, kept loose on purpose (always two neighbouring even sizes):
- Trousers, from the waist where the trousers sit: inches = waist / 2.54; European (German/Swedish) = waist / 2 + 6.
- Jackets, suits, coats and waistcoats, from the chest: inches = chest / 2.54; European = chest / 2.
eBay gets the inch sizes and Tradera the European ones. The measurements are read from the local database when
the search runs; nothing personal is stored in this file.
"""
import math

BODY_KEY = {'trousers': 'trouser_waist', 'jacket': 'chest', 'coat': 'chest', 'waistcoat': 'chest'}


def _two_sizes(value):
    low = int(math.floor(value / 2)) * 2
    return [low, low + 2]


def label_sizes(garment_type, body):
    """{'inch': [...], 'eu': [...]} for one garment type, or {} when that type isn't searched by size here
    or the measurement is missing. body: {name: value in cm}, or body.load()'s rows."""
    key = BODY_KEY.get(garment_type)
    value = body.get(key) if key else None
    if isinstance(value, dict):
        value = value.get('value_cm')
    if not value or value <= 0:
        return {}
    eu = value / 2 + 6 if garment_type == 'trousers' else value / 2
    return {'inch': _two_sizes(value / 2.54), 'eu': _two_sizes(eu)}


def expand(searches, sizes_for, system):
    """Sized copies of each search first, then the original searches unchanged.

    searches: tuples of (wardrobe item, search term, ...anything else, such as a Tradera category).
    sizes_for: wardrobe item -> label_sizes() result. system: 'inch' for eBay, 'eu' for Tradera.
    """
    sized = []
    for search in searches:
        item, term, rest = search[0], search[1], tuple(search[2:])
        words = term.split()
        for size in (sizes_for(item) or {}).get(system, []):
            if str(size) not in words:
                sized.append((item, f'{term} {size}', *rest))
    return sized + list(searches)


def describe(wardrobe_items, sizes_for, garment_type_for):
    """One line per garment type for the terminal, e.g. 'trousers: eBay 42/44, Tradera 60/62'."""
    lines, seen = [], set()
    for item in wardrobe_items:
        kind = garment_type_for(item)
        if kind in seen:
            continue
        seen.add(kind)
        sizes = sizes_for(item) or {}
        if sizes:
            lines.append(f"{kind}: eBay {'/'.join(map(str, sizes['inch']))}, "
                         f"Tradera {'/'.join(map(str, sizes['eu']))}")
    return lines
