"""Opt-in: add a pea coat target (PC001) to your LOCAL wardrobe plan. Never replaces existing targets.

Close the app, then run   python peacoat.py --apply   (without --apply it only shows the target).
wardrobe.json is backed up first as wardrobe.json.before-peacoat.bak. The target is local, like HK001, so the
repository's wardrobe.json is not changed and git pull keeps working. Pea coats that a blazer search finds are
moved to this target (garment_route.py) instead of being left out, and Tradera uses the Swedish words for PC001
in tradera.json. The fit uses your coat ranges under Mine mål.
"""
import argparse
import json
from pathlib import Path

import heritage_knitwear

TARGET = {
    'id': 'PC001', 'category': 'Outerwear', 'name': 'Pea coat (heavy navy wool)',
    'target_quantity': 1, 'owned_quantity': 0, 'priority': 1, 'optional': False, 'enabled': True,
    'notes': 'Heavy melton or kersey wool, navy or charcoal, double-breasted, hip length. Room for a jumper '
             'underneath: check pit to pit against your coat range.',
    'search_terms': [
        'vintage wool pea coat', 'vintage navy peacoat wool', 'Royal Navy pea coat', 'US Navy peacoat vintage',
        'Schott 740N peacoat', 'wool reefer jacket navy',
    ],
}


def install(path):
    return heritage_knitwear.install(path, TARGET, 'peacoat')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='Add PC001 to the local plan (otherwise preview)')
    parser.add_argument('--catalog', type=Path, default=Path(__file__).with_name('wardrobe.json'))
    args = parser.parse_args()
    if not args.apply:
        print(json.dumps(TARGET, indent=2, ensure_ascii=False))
    else:
        print('Added PC001' if install(args.catalog) else 'PC001 already exists; unchanged')


if __name__ == '__main__':
    main()
