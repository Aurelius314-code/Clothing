"""Opt-in: add a wool overcoat with an ulster collar (UL001) to your LOCAL wardrobe plan. Never replaces existing targets.

Close the app, then run   python ulster.py --apply   (without --apply it only shows the target). wardrobe.json is
backed up first as wardrobe.json.before-ulster.bak. The target is local, like HK001 and PC001, so the repository's
wardrobe.json is not changed and git pull keeps working. The fit uses your coat ranges under Mine mål. Your own
changes to an installed UL001 are kept.

A title must say ulster and name a coat, and none of the excluded words (women's, children's, Ulster Rugby
merchandise). With "collect_stored", ulster coats already found by the overcoat searches are added to UL001 on the
next run, including --report-only, and also stay where they were. The trade-off: a coat with an ulster collar whose
title doesn't say ulster is not collected. The title is the seller's word; check the collar in the photos.
"""
import argparse
import json
from pathlib import Path

import heritage_knitwear

TARGET = {
    'id': 'UL001', 'category': 'Outerwear', 'name': 'Ulster overcoat (wool, ulster collar)',
    'target_quantity': 1, 'owned_quantity': 0, 'priority': 2, 'optional': True, 'enabled': True,
    'notes': 'Heavy wool overcoat with a wide ulster collar, usually double-breasted: tweed, herringbone, melton or '
             'camel hair. Room for a jacket underneath: check pit to pit against your coat range.',
    'search_terms': [
        'ulster coat', 'ulster overcoat', 'vintage ulster coat wool', 'ulster collar overcoat',
        'double breasted ulster coat', 'herringbone ulster overcoat', 'tweed ulster coat', 'Donegal tweed ulster coat',
        'ulster collar polo coat',
    ],
    'require_title_words': ['ulster', 'ulstermantel', 'ulsterrock'],
    # One word from this list too: a coat, so an "Ulster" tweed jacket or a rugby top is left out.
    'require_title_groups': [
        ['coat', 'overcoat', 'over coat', 'topcoat', 'top coat', 'greatcoat', 'great coat', 'polo coat', 'ulstermantel',
         'ulsterrock', 'mantel', 'wollmantel', 'herrenmantel', 'wintermantel', 'manteau', 'pardessus', 'cappotto',
         'paletot', 'rock', 'överrock', 'ullrock', 'vinterrock', 'herrrock'],
    ],
    'exclude_title_words': [
        'women', 'womens', 'woman', 'woman s', 'women s', 'ladies', 'dam', 'damen', 'femme', 'donna', 'girl', 'girls',
        'boy', 'boys', 'kids', 'youth', 'child', 'rugby', 'gaa', 'jersey', 'shirt', 'hoodie', 'fleece',
        'ulster weavers', 'tea towel',
    ],
    'collect_stored': True,
}


def install(path):
    return heritage_knitwear.install(path, TARGET, 'ulster')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='Add UL001 to the local plan (otherwise preview)')
    parser.add_argument('--catalog', type=Path, default=Path(__file__).with_name('wardrobe.json'))
    args = parser.parse_args()
    if not args.apply:
        print(json.dumps(TARGET, indent=2, ensure_ascii=False))
    else:
        print('Added UL001' if install(args.catalog) else 'UL001 already exists; unchanged')


if __name__ == '__main__':
    main()
