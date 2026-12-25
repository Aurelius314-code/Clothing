"""Opt-in: a knitted beanie target (BN001) and more search terms for hats, scarves and gloves in your LOCAL plan.

Close the app, then run   python winter_accessories.py --apply   (without --apply it only shows what it would do).
- BN001 (warm wool or cotton beanie, black first) is appended to wardrobe.json if it is not there; an installed
  BN001 gets the default search terms it doesn't have yet.
- The hat, scarf (long; black, navy or purple first) and glove targets you already have (W026, W028, W029, W030, W031) get the default search terms
  they don't have yet. Your own terms, names, quantities and settings are kept. A target you removed from the plan
  is not added back, and a paused target (Aktivt søk off) is not switched on; both are listed in the output.
wardrobe.json is backed up first as wardrobe.json.before-accessories.bak. Run it again after an update; it only
adds what is missing. Accessories are bought by size, so they are searched but not measured from photos.
Search them alone with   python watcher.py --only BN001,W026,W028,W029,W030,W031
"""
import argparse
import json
from pathlib import Path

import heritage_knitwear

TARGET = {
    'id': 'BN001', 'category': 'Accessories', 'name': 'Knitted wool beanie / watch cap',
    'target_quantity': 1, 'owned_quantity': 0, 'priority': 2, 'optional': False, 'enabled': True,
    'notes': 'Warm and plain: black first, also navy or charcoal. Wool, merino, lambswool, cashmere or thick '
             'cotton. Check the label for the fibre; the title is only the seller\'s word.',
    'search_terms': [
        'black wool beanie', 'black merino beanie', 'black cashmere beanie', 'black cotton beanie',
        'black wool watch cap', 'black ribbed wool beanie',
        'wool beanie hat', 'merino wool beanie', 'lambswool beanie', 'cashmere beanie', 'wool watch cap',
        'navy wool watch cap', 'fisherman beanie wool', 'Johnstons cashmere beanie', 'Shetland wool beanie',
    ],
    # eBay also matches item details, so a beanie search returns caps, scarves and sets. Keep titles that say
    # what it is (whole words, any case; local words for the other eBay sites are in ebay_sites.json).
    'require_title_words': ['beanie', 'watch cap', 'knit cap', 'knitted cap', 'knit hat', 'knitted hat',
                            'wool hat', 'skull cap', 'cap comforter', 'toque', 'mössa', 'mössan', 'mössor', 'ullmössa', 'kashmirmössa', 'merinomössa',
                            'lue', 'luva'],
}

# Default search terms for the hat, scarf and glove targets in the repository's plan. Only appended when missing.
EXTRA_TERMS = {
    'W026': ['vintage felt fedora hat', 'Christys felt trilby', 'Lock felt hat vintage', 'Borsalino felt hat'],
    # Long scarves in black, navy or purple first; a standard scarf is often too short to wrap twice.
    'W028': ['long black cashmere scarf', 'long navy cashmere scarf', 'purple cashmere scarf',
             'black cashmere scarf', 'navy cashmere scarf', 'long cashmere scarf', 'long lambswool scarf',
             'Johnstons cashmere scarf', 'Begg cashmere scarf', 'Scottish lambswool scarf'],
    'W029': ['Lochcarron tartan scarf', 'Scottish tartan lambswool scarf'],
    'W030': ['Dents cashmere lined gloves', 'Chester Jefferies gloves', 'Pittards leather gloves'],
    'W031': ['Dents wool gloves', 'Shetland wool gloves', 'ragg wool gloves'],
}


def plan_changes(data):
    """Add BN001 if missing and append missing default terms to existing targets. Returns a list of what changed
    (empty when nothing did) and records targets that are paused or absent in `plan_changes.notes`."""
    changed, notes = [], []
    if heritage_knitwear.add_target(data, TARGET):
        changed.append('BN001')
    by_id = {item.get('id'): item for item in data['items']}
    for target_id, terms in {TARGET['id']: TARGET['search_terms'], **EXTRA_TERMS}.items():
        item = by_id.get(target_id)
        if item is None:
            notes.append(f'{target_id} er ikke i planen (ikke lagt til igjen)')
            continue
        have = {str(t).casefold() for t in item.get('search_terms', [])}
        new = [t for t in terms if t.casefold() not in have]
        if new:
            item['search_terms'] = list(item.get('search_terms', [])) + new
            changed.append(f"{target_id}: {', '.join(new)}")
        if not item.get('enabled', True):
            notes.append(f"{target_id} ({item.get('name', '')}) er satt på pause; slå på Aktivt søk for å søke")
    plan_changes.notes = notes
    return changed


plan_changes.notes = []


def update(path):
    """Apply plan_changes to the local wardrobe.json (after a backup). Returns (changes, notes)."""
    changed = heritage_knitwear.change(path, plan_changes, 'accessories')
    return changed or [], list(plan_changes.notes)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='Change the local plan (otherwise preview)')
    parser.add_argument('--catalog', type=Path, default=Path(__file__).with_name('wardrobe.json'))
    args = parser.parse_args()
    if not args.apply:
        data = json.loads(args.catalog.read_text(encoding='utf-8'))
        changed = plan_changes(data)
        print(json.dumps(TARGET, indent=2, ensure_ascii=False))
        print('Would change:' if changed else 'Nothing to change.', *changed, sep='\n  ')
    else:
        changed, _ = update(args.catalog)
        print('Changed:' if changed else 'Already up to date; unchanged', *changed, sep='\n  ')
    for note in plan_changes.notes:
        print('Note:', note)


if __name__ == '__main__':
    main()
