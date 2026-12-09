"""Opt-in addition to a LOCAL wardrobe plan; never replaces existing targets or settings."""
import argparse
import copy
import json
import os
from pathlib import Path
import tempfile

TARGET = {
    'id': 'HK001', 'category': 'Knitwear',
    'name': 'Fine heritage knitwear (jumpers and cardigans)',
    'target_quantity': 3, 'owned_quantity': 0, 'priority': 1, 'optional': True, 'enabled': True,
    'notes': 'Fine natural-fibre office knitwear. Check actual garment dimensions, label and condition.',
    'search_terms': [
        'William Lockie jumper', 'William Lockie cardigan',
        'William Lockie camelhair', 'William Lockie camel hair',
        'Alan Paine jumper', 'Alan Paine cardigan',
        'John Smedley merino', 'Scott Charters jumper', 'Johnstons cashmere jumper',
        'Ballantyne cashmere jumper', 'Barrie cashmere jumper', 'Hawico cashmere jumper',
        'Pringle cashmere jumper', 'Lyle Scott lambswool jumper', 'Peter Scott cashmere jumper',
        'Braemar cashmere jumper', 'Scotch House cashmere jumper', 'Dunn Co wool cardigan',
        'Scottish cashmere jumper', 'Scottish lambswool cardigan',
    ],
}


def add_target(data, target=None):
    """Return True only when a new target was appended. Preserve all existing data."""
    target = target or TARGET
    items = data['items']
    for item in items:
        if item.get('id') == target['id']:
            if item.get('category') != target['category']:
                raise ValueError(f"{target['id']} already belongs to another category; no changes made")
            return False
    items.append(copy.deepcopy(target))
    return True


def install(path, target=None, label='heritage'):
    """Atomic write, preserving a pre-install backup. Close the app before running. Also used by other opt-in
    targets (peacoat.py) with their own target and backup name."""
    return bool(change(path, lambda data: add_target(data, target), label))


def change(path, edit, label='heritage'):
    """Apply edit(data) to the local wardrobe.json; write it (after a backup) only when edit returns something
    true, which is returned. The file is never half-written, and an edit made meanwhile is not overwritten."""
    path = Path(path)
    original = path.read_bytes()
    data = json.loads(original.decode('utf-8'))
    result = edit(data)
    if not result:
        return result
    # Never overwrite a previous backup: after removing the target and installing again, the next free name is used.
    for number in range(1, 1000):
        backup = path.with_name(path.name + (f'.before-{label}.bak' if number == 1 else f'.before-{label}-{number}.bak'))
        try:
            with backup.open('xb') as f:
                f.write(original)
            break
        except FileExistsError:
            continue
    else:
        raise RuntimeError(f'too many wardrobe.json backups; remove old .before-{label}*.bak files first')
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.wardrobe-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write('\n')
        if path.read_bytes() != original:
            raise RuntimeError('wardrobe.json changed while installing; no changes written')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--apply', action='store_true', help='Add target to the local plan (otherwise preview)')
    p.add_argument('--catalog', type=Path, default=Path(__file__).with_name('wardrobe.json'))
    args = p.parse_args()
    if not args.apply:
        print(json.dumps(TARGET, indent=2))
    else:
        print('Added HK001' if install(args.catalog) else 'HK001 already exists; unchanged')


if __name__ == '__main__':
    main()
