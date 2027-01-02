"""Opt-in: add Inverallan (IV001), the Scottish maker of hand-knitted aran cardigans, to your LOCAL wardrobe plan.

Close the app, then run   python inverallan.py --apply   (without --apply it only shows what it would do).
- IV001 is appended to wardrobe.json if it is not there; your own changes to an installed IV001 are kept.
- The shawl-collar cardigan target (W044), if you have it, also gets the search term in CARDIGAN_TERM. Its other
  terms and settings are kept, and a paused or already filled target stays that way.
wardrobe.json is backed up first as wardrobe.json.before-inverallan.bak. The targets are local, like HK001.

A title must say Inverallan and none of the excluded words (women's, children's, hats and other accessories). With
"collect_stored", Inverallan knitwear already found by the other knitwear searches is added on the next run and also
stays where it was. The fit uses your knitwear ranges under Mine mål, but these are thick outer-layer cardigans: a
range meant for fine pullovers may be too narrow for them.
"""
import argparse
import json
from pathlib import Path

import heritage_knitwear

TARGET = {
    'id': 'IV001', 'category': 'Knitwear', 'name': 'Inverallan aran cardigan (hand-knitted, Scottish)',
    'target_quantity': 1, 'owned_quantity': 0, 'priority': 1, 'optional': True, 'enabled': True,
    'notes': 'Thick cardigan worn as an outer layer: shawl collar, lumber or button front. Check pit to pit and '
             'length with room for a shirt and thin knit underneath, and check the label.',
    # The name is rare, so few searches are enough; the second spelling is a common misspelling.
    'search_terms': ['Inverallan', 'Inverallan cardigan', 'Inverallen cardigan'],
    'require_title_words': ['inverallan', 'inverallen'],
    'exclude_title_words': [
        'women', 'womens', 'woman', 'woman s', 'women s', 'ladies', 'dam', 'damen', 'femme', 'donna', 'girl', 'girls',
        'boy', 'boys', 'kids', 'youth', 'child', 'baby', 'hat', 'beanie', 'scarf', 'gloves', 'mittens', 'socks',
        'knitting pattern', 'inspired',
    ],
    'collect_stored': True,
}
CARDIGAN_TARGET = 'W044'
CARDIGAN_TERM = 'Inverallan shawl collar cardigan'


def plan_changes(data):
    """Add IV001 and the cardigan search term where they are missing. Returns the IDs that changed."""
    changed = [TARGET['id']] if heritage_knitwear.add_target(data, TARGET) else []
    for item in data['items']:
        if item.get('id') == CARDIGAN_TARGET and item.get('category') == 'Knitwear':
            terms = list(item.get('search_terms', []))
            if CARDIGAN_TERM.casefold() not in {str(t).casefold() for t in terms}:
                item['search_terms'] = terms + [CARDIGAN_TERM]
                changed.append(CARDIGAN_TARGET)
    return changed


def install(path):
    """Returns the IDs that changed; nothing is written when everything is there already."""
    return heritage_knitwear.change(path, plan_changes, 'inverallan')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='Change the local plan (otherwise preview)')
    parser.add_argument('--catalog', type=Path, default=Path(__file__).with_name('wardrobe.json'))
    args = parser.parse_args()
    if not args.apply:
        print(json.dumps(TARGET, indent=2, ensure_ascii=False))
        print(f'{CARDIGAN_TARGET} also gets the search term: {CARDIGAN_TERM}')
    else:
        changed = install(args.catalog)
        print(f"Changed {', '.join(changed)}" if changed else 'Inverallan is already in the plan; unchanged')


if __name__ == '__main__':
    main()
