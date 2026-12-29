"""Repeat pinned Electron inputs in isolated windows, including full data audits."""

import argparse
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile

from summarize import FrameChecks, p95, table


def read(path, arm, n, rounds):
    entries = [json.loads(line) for line in path.read_text().splitlines() if line.startswith('{"electron"')]
    assert len(entries) == 1, path
    info = entries[0]
    assert info['electron'] == '44.7.2' and info['chrome'] == '152.0.7977.149'
    assert info['n'] == n and info['arm'] == arm and info['peakKiB'] > 0
    assert len(info['results']) == 2 * rounds
    for i, row in enumerate(info['results']):
        assert row['included'] == (i % 2 == 0) and row['renderer'] == '4.8.19'
        assert row['viewport'] == [1600, 1000] and abs(row['zoom'] - 1) <= 1e-15
        assert row['protocol'] == ('json' if n < 8000 else 'references') and len(row['net']) == 1
        assert row['queryMs'] > 0 and row['editMs'] >= row['queryMs']
        if arm == 'rust':
            stats = row['wasm']
            assert stats['patches'] == i + 1 and not stats['fallbacks']
            assert stats['dirtyNodes'] == 2 and stats['dirtyEdges'] == 3
        else:
            assert row['wasm'] is None
    return info


def report(folder, sizes, rounds):
    timings = []
    comparisons = []
    frame_checks = FrameChecks()
    for n in sizes:
        results = {}
        for arm in ['base', 'rust']:
            info = read(folder / f'{arm}-{n}.log', arm, n, rounds)
            rows = results[arm] = info['results']
            for action in [True, False]:
                cases = [r for r in rows if r['included'] == action]
                values = [r['queryMs'] for r in cases]
                timings.append(
                    [
                        n,
                        arm,
                        '+' if action else '-',
                        median(values),
                        p95(values),
                        median(r['editMs'] for r in cases),
                        p95([r['inputMs'] for r in cases]),
                        median(r['times']['createIndex'] for r in cases),
                        median(r['times']['renderGraph'] for r in cases),
                        median(r['frame95'] for r in cases),
                        max(r['worstMs'] for r in cases),
                        info['peakKiB'] / 1024,
                    ]
                )
        pairs = list(zip(results['base'], results['rust'], strict=True))

        frame_checks.add(n, pairs, 'base')

        def matches(*keys):
            return sum(all(a['scene'][k] == b['scene'][k] for k in keys) for a, b in pairs)

        comparisons.append(
            [
                n,
                len(pairs),
                matches('nodeHash', 'edgeHash'),
                matches('camera'),
                matches('bitmap'),
                sum(a['clarity'] == b['clarity'] for a, b in pairs),
                max(r['clarity']['collisions'] for r in results['rust']),
                max(r['clarity']['small'] for r in results['rust']),
            ]
        )
    table(
        'N Arm Edit GET50 GET95 Edit50 Down95 Index50 Render50 Frame95Median Worst PeakMiB'.split(), timings
    )
    table('N Pairs Models Camera Bitmap Clarity Collisions Tiny'.split(), comparisons)
    frame_checks.report()


def run(args):
    folder = Path(tempfile.mkdtemp(prefix='canvas-pinned-'))
    print(folder, flush=True)
    for i, n in enumerate(args.sizes):
        for arm in ['base', 'rust'] if i % 2 == 0 else ['rust', 'base']:
            print(n, arm, flush=True)
            command = [
                sys.executable,
                '-B',
                str(Path(__file__).with_name('runtime.py')),
                '--electron',
                str(args.electron),
                '--wasm',
                str(args.wasm),
                '--n',
                str(n),
                '--rounds',
                str(args.rounds),
            ]
            if arm == 'base':
                command.append('--base')
            elif args.all_tools:
                command.append('--all-tools')
            elif args.reuse:
                command.append('--reuse')
            with (folder / f'{arm}-{n}.log').open('x') as out, (folder / f'{arm}-{n}.err').open('x') as err:
                subprocess.run(command, stdout=out, stderr=err, check=True)
            validated = read(folder / f'{arm}-{n}.log', arm, n, args.rounds)
            assert bool(validated.get('allTools')) == (args.all_tools and arm == 'rust')
            if args.reuse and arm == 'rust' and n < 8000:
                details = [r['wasm'].get('reuse', {}) for r in validated['results']]
                print('refresh', details, flush=True)
    report(folder, args.sizes, args.rounds)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--electron', type=Path)
    cli.add_argument('--wasm', type=Path)
    cli.add_argument('--rounds', type=int, default=3)
    cli.add_argument('--sizes', type=int, nargs='+', default=[7999, 8000, 8001])
    cli.add_argument('--report', type=Path)
    cli.add_argument('--reuse', action='store_true')
    cli.add_argument(
        '--all-tools', action='store_true', help='enable reuse, settled hover, curves and offline reader'
    )
    args = cli.parse_args()
    if args.all_tools:
        args.reuse = True
    if args.report:
        report(args.report, args.sizes, args.rounds)
    elif not args.electron or not args.wasm or args.rounds < 1 or min(args.sizes) < 5:
        cli.error('Provide the pinned Electron executable, Wasm binary and a positive workload.')
    else:
        run(args)
