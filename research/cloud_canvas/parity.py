"""Locate every mismatched edit in a completed matched browser matrix."""

import argparse
import json
from pathlib import Path

from summarize import FrameChecks, matched_arms, table, workload


def differences(left, right):
    """Keep wire order separate from drawing and checked visual output."""

    def diff(fields):
        return any(left[k] != right[k] for k in fields.split())

    a, b = left['frame'], right['frame']
    return {
        'Wire': a['wire'] != b['wire'],
        'Draw': a['order'] != b['order'],
        'Models': diff('nodeHash edgeHash'),
        'Camera': diff('camera'),
        'Clarity': diff('nodes edges small collisions clipped') or a['minimum'] != b['minimum'],
        'Text': a['labels'] != b['labels'] or any(v['mismatched'] for v in (a, b)),
        'Boxes': a['positions'] != b['positions'],
        'Hits': a['hits'] != b['hits'] or any(v['wrongOwner'] for v in (a, b)),
        **(
            {'Overlay': a['overlays'] != b['overlays'], 'Blocked': bool(a['blocked'] or b['blocked'])}
            if 'overlays' in a
            else {}
        ),
        'Bitmap': diff('bitmap'),
    }


def compare(n, label, rows, cols):
    faults = [differences(a, b) for a, b in rows]
    headers = list(faults[0])
    # One-based positions in edit order, so #1 is the first addition,
    # #2 the following removal and #3 the next addition.
    failed = {name: [i for i, d in enumerate(faults, 1) if d[name]] for name in headers}
    cols.append(
        [
            n,
            label,
            len(rows),
            *[
                'all' if len(found) == len(rows) else ','.join(map(str, found)) or '—'
                for found in failed.values()
            ],
        ]
    )
    return sum(any(hit for field, hit in row.items() if field != 'Wire') for row in faults)


def audit(folder):
    data = json.loads((folder / 'workload.json').read_text())
    rounds = data['rounds']
    blocks = workload(folder, data['sizes'], rounds)
    assert data['served'] and len(blocks) == data['blocks']
    reference = 'full' if data['scene_control'] else 'base'
    pairs = []
    repeated = []
    cross = within = 0
    for n in data['sizes']:
        previous = None
        for number, block in enumerate(blocks, 1):
            rows = matched_arms([block], n, rounds)
            assert list(rows) == [reference, 'rust']
            for row in rows['rust']:
                stats = row['rust']
                assert 'served' in row and (stats['dirtyNodes'], stats['dirtyEdges'], stats['removed']) == (
                    2,
                    3,
                    0,
                )
                assert bool(row.get('motion')) == data['motion']
            sample = list(zip(rows[reference], rows['rust'], strict=True))
            if not all('frame' in row for pair in sample for row in pair):
                raise ValueError(
                    'This matrix predates per-frame identity checks. Use summarize.py for counts.'
                )
            FrameChecks().add(n, sample, reference)
            cross += compare(n, number, sample, pairs)
            if number % 2 == 0:
                for arm in [reference, 'rust']:
                    repeat = list(zip(previous[arm], rows[arm], strict=True))
                    within += compare(n, f'{arm} {number - 1}/{number}', repeat, repeated)
            previous = rows
    names = list(differences(*sample[0]))
    table(['N', 'Block', 'Edits', *names], pairs)
    if repeated:
        table(['N', 'Arm blocks', 'Edits', *names], repeated)
    print(f'Cross-arm failures {cross} / {sum(row[2] for row in pairs)}')
    if repeated:
        print(f'Repeat failures {within} / {sum(row[2] for row in repeated)}')
    return cross, within


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument(
        '--strict', action='store_true', help='Fail on a draw order, content, hit or image mismatch'
    )
    args = parser.parse_args()
    try:
        result = audit(args.folder)
    except ValueError as exc:
        parser.error(str(exc))
    if args.strict and any(result):
        raise SystemExit(1)
