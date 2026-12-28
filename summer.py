"""Opt-in: add spring and summer clothes (SP001 to SJ001) to your LOCAL wardrobe plan. Never replaces existing targets.

Close the app, then run   python summer.py --apply   (without --apply it only shows the targets). wardrobe.json is
backed up first as wardrobe.json.before-summer.bak. The targets are local, like HK001 and PC001, so the repository's
wardrobe.json is not changed and git pull keeps working. Your own changes to an installed target are kept.

SP001 knitted polo shirts in cotton or linen (knitwear ranges), SS001 linen, oxford, seersucker and madras shirts,
SB001 linen and light cotton trousers, SH001 cotton and linen shorts (their own ranges: Mine mål → Shorts) and
SJ001 light blazers in linen, seersucker, cotton or silk.

A title must name the garment and the cloth (or a maker of fine knitwear), and none of the excluded words. With
"collect_stored", clothes already found by the other searches of the same garment type are added on the next run and
also stay where they were. The title is the seller's word: check the label.
"""
import argparse
import json
from pathlib import Path

import heritage_knitwear

NOT_MENS = ['women', 'womens', 'woman', 'woman s', 'women s', 'ladies', 'dam', 'damen', 'femme', 'donna', 'girl',
            'girls', 'boy', 'boys', 'kids', 'youth', 'child', 'baby', 'toddler', 'maternity']
SYNTHETIC = ['polyester', 'acrylic', 'nylon', 'viscose', 'rayon', 'poly', 'banlon', 'ban lon']
LINEN = ['linen', 'leinen', 'lin', 'lino', 'linne']


def _target(target_id, category, name, quantity, notes, terms, words, groups, exclude=()):
    return {'id': target_id, 'category': category, 'name': name, 'target_quantity': quantity, 'owned_quantity': 0,
            'priority': 1, 'optional': True, 'enabled': True, 'notes': notes, 'search_terms': terms,
            'require_title_words': words, 'require_title_groups': groups,
            'exclude_title_words': [*NOT_MENS, *SYNTHETIC, *exclude], 'collect_stored': True}


TARGETS = [
    _target('SP001', 'Knitwear', 'Knitted polo shirts (cotton or linen)', 3,
            'Fine-gauge knit with a knitted collar that keeps its shape, not piqué. British and Italian makers.',
            ['John Smedley sea island cotton polo', 'John Smedley knitted polo shirt', 'Sunspel knitted polo cotton',
             'Gran Sasso knitted polo cotton', 'Zanone polo cotton', 'Fedeli polo cotton', 'Drumohr cotton polo',
             'Ballantyne cotton polo', 'Alan Paine cotton polo', 'mens knitted polo shirt cotton',
             'mens linen knit polo', 'vintage Italian knit polo cotton'],
            ['polo', 'polos', 'poloshirt', 'strickpolo', 'piké', 'pikétröja', 'pikéskjorta'],
            [['knit', 'knitted', 'knitwear', 'strick', 'strickpolo', 'gestrickt', 'maille', 'tricot', 'maglia',
              'stickad', 'sea island', 'fine gauge', *LINEN, 'john smedley', 'smedley', 'gran sasso', 'zanone',
              'fedeli', 'drumohr', 'ballantyne', 'alan paine', 'cruciani', 'malo', 'slowear', 'sunspel']],
            ['ralph lauren', 'pique', 'piqué', 'polo neck', 'polo coat', 'roll neck', 'rollneck', 'turtleneck',
             'rugby', 'golf', 'wool', 'merino', 'cashmere', 'lambswool', 'jersey']),
    _target('SS001', 'Shirts', 'Summer shirts (linen, oxford, seersucker, madras)', 3,
            'Linen or cotton, long or short sleeves. Collar around the label size of your neck.',
            ['mens linen shirt', 'mens Irish linen shirt', 'Ralph Lauren linen shirt', 'Brooks Brothers linen shirt',
             'Charles Tyrwhitt linen shirt', 'Hackett linen shirt', 'short sleeve oxford shirt button down mens',
             'mens seersucker shirt', 'mens madras shirt short sleeve'],
            [*LINEN, 'leinenhemd', 'linneskjorta', 'oxford', 'oxfordhemd', 'oxfordskjorta', 'seersucker', 'madras'],
            [['shirt', 'shirts', 'hemd', 'leinenhemd', 'oxfordhemd', 'chemise', 'chemisette', 'camicia', 'skjorta',
              'linneskjorta', 'oxfordskjorta', 'kortärmad', 'button down', 'popover']],
            ['shorts', 'trousers', 'dress', 'shoes', 'polo shirt', 'nightshirt', 't shirt', 'tee', 'flannel']),
    _target('SB001', 'Trousers', 'Summer trousers (linen or light cotton)', 2,
            'Linen or light cotton in stone, cream or navy. High rise; pleats give room when sitting.',
            ['mens linen trousers pleated', 'mens Irish linen trousers', 'Ralph Lauren linen trousers',
             'mens stone chinos pleated cotton', 'mens cream cotton trousers pleated', 'mens navy chinos pleated cotton',
             'mens gurkha trousers cotton', 'mens seersucker trousers'],
            ['trousers', 'pants', 'slacks', 'chino', 'chinos', 'hose', 'leinenhose', 'pantalon', 'pantaloni', 'byxor',
             'linnebyxor'],
            [[*LINEN, 'leinenhose', 'linnebyxor', 'seersucker', 'gurkha', 'stone', 'cream', 'ivory', 'sand', 'beige',
              'navy', 'lightweight', 'summer']],
            ['shorts', 'wool', 'flannel', 'corduroy', 'cord', 'moleskin', 'tweed', 'jeans', 'denim', 'suit',
             'stretch', 'skinny', 'slim']),
    _target('SH001', 'Trousers', 'Summer shorts (cotton or linen)', 2,
            'Cotton or linen with a proper waistband, not gym shorts. Set the inside leg under Mine mål → Shorts.',
            ['mens pleated chino shorts', 'mens linen shorts', 'mens gurkha shorts cotton', 'mens bermuda shorts cotton',
             'mens seersucker shorts', 'Ralph Lauren pleated chino shorts', 'vintage khaki shorts pleated'],
            ['shorts', 'bermuda', 'bermudas', 'leinenshorts', 'linneshorts', 'chinosshorts', 'chinoshorts'],
            [[*LINEN, 'leinenshorts', 'linneshorts', 'chinosshorts', 'chinoshorts', 'chino', 'chinos', 'cotton', 'baumwolle', 'coton', 'cotone',
              'bomull', 'seersucker', 'madras', 'gurkha', 'khaki', 'pleated', 'bermuda', 'bermudas', 'twill']],
            ['swim', 'swimming', 'gym', 'running', 'football', 'basketball', 'cargo', 'denim', 'jeans', 'cycling',
             'boxer', 'boxers', 'underwear', 'stretch', 'sweat', 'elasticated', 'board shorts', 'suit']),
    _target('SJ001', 'Tailoring', 'Summer blazer (linen, seersucker, cotton or silk)', 1,
            'Light sport coat for the office. Check shoulders and back length: they cannot be altered.',
            ['mens linen blazer', 'mens Irish linen jacket', 'mens linen sport coat', 'mens seersucker blazer',
             'mens cotton blazer unstructured', 'mens silk linen sport coat', 'Ralph Lauren linen blazer',
             'Hackett linen blazer', 'Boglioli cotton jacket'],
            ['blazer', 'sport coat', 'sportcoat', 'sports coat', 'sport jacket', 'sports jacket', 'suit jacket',
             'jacket', 'sakko', 'leinensakko', 'veste', 'giacca', 'kavaj', 'linnekavaj', 'linneblazer', 'bomullskavaj'],
            [[*LINEN, 'leinensakko', 'linnekavaj', 'linneblazer', 'bomullskavaj', 'seersucker', 'cotton', 'baumwolle', 'coton',
              'cotone', 'bomull', 'silk', 'madras']],
            ['wool', 'tweed', 'corduroy', 'cord', 'velvet', 'moleskin', 'velour', 'waxed', 'quilted', 'denim',
             'padded', 'bomber', 'harrington', 'field jacket', 'chore', 'trousers', 'tuxedo', 'dinner jacket',
             'smoking', 'waistcoat', 'manchester', 'velluto', 'velours', 'samt']),
]


def _add_all(data):
    return [target['id'] for target in TARGETS if heritage_knitwear.add_target(data, target)]


def install(path):
    """Add the targets that are missing. Returns their IDs; nothing is written when all are there already."""
    return heritage_knitwear.change(path, _add_all, 'summer')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='Add the targets to the local plan (otherwise preview)')
    parser.add_argument('--catalog', type=Path, default=Path(__file__).with_name('wardrobe.json'))
    args = parser.parse_args()
    if not args.apply:
        print(json.dumps(TARGETS, indent=2, ensure_ascii=False))
    else:
        added = install(args.catalog)
        print(f"Added {', '.join(added)}" if added else 'All summer targets already exist; unchanged')


if __name__ == '__main__':
    main()
