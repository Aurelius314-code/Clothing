"""Opt-in: add a pea coat target (PC001) to your LOCAL wardrobe plan. Never replaces existing targets.

Close the app, then run   python peacoat.py --apply   (without --apply it only shows the target). Run it
again after an update to add new default search terms to an installed PC001; your own terms are kept.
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
        'Schott 740N peacoat', 'wool reefer jacket navy', 'melton wool pea coat', 'melton peacoat navy',
        'kersey wool pea coat',
        # Military issue: mass-produced in heavy melton, often cheaper than fashion brands. WWII originals are
        # collector's items; post-war surplus (1950s-80s) is the usual bargain. The era is the seller's word.
        'WWII US Navy pea coat', 'USN 10 button peacoat', 'US Navy issue peacoat 32 oz', 'Naval Clothing Factory peacoat',
        'Sterlingwear US Navy peacoat', 'military surplus pea coat wool', 'Royal Navy reefer jacket wool',
    ],
    # eBay's search also matches the seller's item details ("Style: Pea Coat"), so other coats come back too.
    # Only listings whose title says what they are are kept.
    'require_title_words': ['pea coat', 'peacoat', 'pea jacket', 'peajacket', 'p coat', 'pcoat', 'reefer',
                            'caban', 'cabanjacka', 'sjömansjacka', '740n', 'pea'],
}


def install(path):
    return heritage_knitwear.install(path, TARGET, 'peacoat')


def add_new_terms(data):
    """Append the default search terms an installed PC001 doesn't have yet (your own terms are kept), and the
    required title words if it has none. Returns what was added."""
    for item in data['items']:
        if item.get('id') == TARGET['id']:
            have = {t.casefold() for t in item.get('search_terms', [])}
            new = [t for t in TARGET['search_terms'] if t.casefold() not in have]
            item['search_terms'] = list(item.get('search_terms', [])) + new
            if 'require_title_words' not in item:  # added in a later version; your own list is kept
                item['require_title_words'] = list(TARGET['require_title_words'])
                new.append('the required title words')
            return new
    return []


def update(path):
    """Install PC001, or add new default search terms to it. Returns a short description of what changed."""
    if install(path):
        return 'Added PC001'
    added = heritage_knitwear.change(path, add_new_terms, 'peacoat')
    return f"Added to PC001: {', '.join(added)}" if added else 'PC001 already up to date; unchanged'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='Add PC001 to the local plan (otherwise preview)')
    parser.add_argument('--catalog', type=Path, default=Path(__file__).with_name('wardrobe.json'))
    args = parser.parse_args()
    if not args.apply:
        print(json.dumps(TARGET, indent=2, ensure_ascii=False))
    else:
        print(update(args.catalog))


if __name__ == '__main__':
    main()
