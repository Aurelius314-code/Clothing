"""Opt-in: add vintage Ralph Lauren sport coats (RL001) to your LOCAL wardrobe plan. Never replaces existing targets.

Close the app, then run   python ralph_lauren.py --apply   (without --apply it only shows the target). wardrobe.json
is backed up first as wardrobe.json.before-ralph-lauren.bak. The target is local, like HK001 and PC001. The fit uses
your jacket ranges under Mine mål. Your own changes to an installed RL001 are kept.
"""
import argparse
import json
from pathlib import Path

import heritage_knitwear

TARGET = {
    'id': 'RL001', 'category': 'Tailoring', 'name': 'Vintage Ralph Lauren sport coat',
    'target_quantity': 1, 'owned_quantity': 0, 'priority': 1, 'optional': True, 'enabled': True,
    'notes': 'Polo, RRL, Purple Label and Polo University Club in corduroy, tweed, flannel and similar natural cloth. '
             'The title does not prove the era: check the label.',
    'search_terms': [
        'Polo Ralph Lauren corduroy sport coat', 'vintage Polo Ralph Lauren corduroy blazer',
        'Polo Ralph Lauren tweed sport coat', 'vintage Polo Ralph Lauren herringbone blazer',
        'Polo Ralph Lauren houndstooth sport coat', 'Polo Ralph Lauren flannel blazer',
        'Polo Ralph Lauren moleskin blazer', 'RRL corduroy sport coat', 'RRL tweed sport coat',
        'Ralph Lauren Purple Label tweed sport coat', 'Polo University Club tweed sport coat',
    ],
    'require_title_words': ['ralph lauren', 'rrl', 'double rl', 'polo university'],
    # One word from every list: a tailored jacket (not a trucker or quilted jacket), in one of the cloths.
    'require_title_groups': [
        ['blazer', 'sport coat', 'sportcoat', 'sports coat', 'sportscoat', 'sport jacket', 'sports jacket',
         'suit jacket', 'tweed jacket', 'hacking jacket', 'norfolk jacket', 'kavaj', 'manchesterkavaj', 'tweedkavaj',
         'ullkavaj', 'sakko', 'cordsakko', 'tweedsakko'],
        ['corduroy', 'cord', 'needlecord', 'manchester', 'manchesterkavaj', 'cordsakko', 'velours', 'velluto',
         'velvet', 'moleskin', 'moleskine', 'tweed', 'tweedkavaj', 'tweedsakko', 'donegal', 'shetland', 'lambswool',
         'herringbone', 'fiskben', 'fischgrat', 'fischgrät', 'chevron', 'chevrons', 'houndstooth', 'flannel',
         'flanell', 'flanelle', 'flanella', 'camel hair', 'camelhair', 'cashmere'],
    ],
    # Women's and children's clothes, evening wear and suits, and the department-store lines.
    'exclude_title_words': [
        'women', 'womens', 'woman', 'woman s', 'women s', 'ladies', 'dam', 'damen', 'femme', 'donna', 'girl', 'girls',
        'boy', 'boys', 'kids', 'youth', 'tuxedo', 'dinner jacket', 'smoking', 'trousers', 'pants',
        'lauren ralph lauren', 'lauren by ralph lauren', 'ralph ralph lauren', 'ralph by ralph lauren', 'chaps',
        'polo jeans',
    ],
    'collect_stored': True,
}


def install(path):
    return heritage_knitwear.install(path, TARGET, 'ralph-lauren')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='Add RL001 to the local plan (otherwise preview)')
    parser.add_argument('--catalog', type=Path, default=Path(__file__).with_name('wardrobe.json'))
    args = parser.parse_args()
    if not args.apply:
        print(json.dumps(TARGET, indent=2, ensure_ascii=False))
    else:
        print('Added RL001' if install(args.catalog) else 'RL001 already exists; unchanged')


if __name__ == '__main__':
    main()
