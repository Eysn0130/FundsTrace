"""Validate paired benchmark logs and write only aggregate tables to stdout.
Usage: python -B ledger_report.py run-file [run-file ...] [--strict]
"""

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
from statistics import median


def row(*values):
    print('| ' + ' | '.join(map(str, values)) + ' |')


def table(columns):
    labels = columns.split()
    row(*labels)
    row(*(['---'] * len(labels)))


def summary(values):
    if not values:
        return ['—'] * 3
    order = sorted(values)
    return [format(n, '.1f') for n in (median(order), order[math.ceil(0.95 * len(order)) - 1], order[-1])]


def load(path):
    data = []
    with path.open() as stream:
        for line in stream:
            if line.startswith('{'):
                data.append(json.loads(line))
    (setup,) = [r for r in data if 'fixture' in r]
    arms = ['nativePager', 'rustPager']
    blocks = setup['blocks']
    profiles = [r for r in data if 'measured' in r]
    assert [r['measured'] for r in profiles] == [
        a for i in range(blocks) for a in (arms[::-1] if i % 2 else arms)
    ]
    checks = [r for r in data if 'differences' in r]
    assert [r['block'] for r in checks] == list(range(1, blocks + 1))
    assert {r['summary'] for r in data if 'summary' in r} == set(arms)
    for result in profiles:
        assert len(result['walks']) == setup['rounds']
        assert result['opening']['nodes'] == result['opening']['edges'] == setup['fixture']
        assert result['memory']['rssSamples'] > 1
        for i, walk in enumerate(result['walks']):
            assert set(walk) == {'mixed', 'unknown', 'edge', 'fan'}
            for kind, measured in walk.items():
                expected = 2 if kind == 'unknown' else setup['size']
                modes = {'events', 'observations'}
                if kind == 'fan':
                    modes.add('relations')
                if i:
                    modes = {'events' if kind == 'edge' else 'observations'}
                    expected = min(100, expected)
                assert set(measured['pages']) == modes
                assert all(info['count'] == expected for info in measured['pages'].values())
                if kind == 'unknown':
                    assert len(measured['articles']) == 2
    for a, b in zip(profiles[::2], profiles[1::2], strict=True):

        def sequence(p):
            return [(e['kind'], e['name'], e.get('page'), e.get('mode')) for e in p['timings']]

        assert a['block'] == b['block'] and sequence(a) == sequence(b)
    return setup['fixture'], profiles, checks


def report(runs):
    rows = defaultdict(list)
    print('## Trusted input through a usable frame (ms)\n')
    table('N Arm View Action Samples Median P95 Worst Queue95 Gap95 MaxGap EventSamples Event95')
    for n, profiles, _ in runs:
        for p in profiles:
            for sample in p['timings']:
                rows[n, p['measured'], sample['kind'], sample['name']].append(sample)
    for (n, arm, view, name), values in sorted(rows.items()):
        events = [r['event'] for r in values if r['event'] is not None]
        row(
            n,
            arm,
            view,
            name,
            len(values),
            *summary([r['elapsed'] for r in values]),
            summary([r['queue'] for r in values])[1],
            *summary([r['worst'] for r in values])[1:],
            len(events),
            summary(events)[1],
        )
    print('\n## Sampled peak memory (MiB) and sampling gaps (ms)\n')
    table(
        'N Block Arm StartupMs BrowserGroup Runner Combined Samples MaxGap CollectedHeapDelta DocumentsDelta ListenersDelta'
    )

    def mib(n):
        return format(n / (1024 * 1024), '.2f')

    for n, profiles, _ in runs:
        for p in profiles:
            mem = p['memory']

            def change(key):
                return p['end'][key] - p['start'][key]

            row(
                n,
                p['block'],
                p['measured'],
                p['coldMs'],
                mib(mem['peakRss']),
                mib(mem['runnerRss']),
                mib(mem['combinedRss']),
                mem['rssSamples'],
                round(mem['rssWorstGapMs'], 1),
                mib(change('heap')),
                change('documents'),
                change('jsEventListeners'),
            )
    print('\n## Visible labels, endpoints and frame checks\n')
    table('N Block Arm View Text MinPx Clipped Small Collisions Checks WrongOwner Mismatch Overlay Blocked')
    for n, profiles, _ in runs:
        for p in profiles:
            for kind, m in p['walks'][0].items():
                snap = m['view']
                live = snap['view']
                c = snap['clarity']
                row(
                    n,
                    p['block'],
                    p['measured'],
                    kind,
                    live['visible'],
                    live['minimum'],
                    c['clipped'],
                    c['small'],
                    c['collisions'],
                    live['targets'],
                    live['wrongOwner'],
                    live['mismatched'],
                    snap['overlays'],
                    snap['blocked'],
                )
    print('\n## Cross-arm differences\n')
    table('N Block Differences Fields')
    for n, _, checks in runs:
        for result in checks:
            labels = [str('/'.join(map(str, r))) for r in result['differences']]
            row(n, result['block'], len(labels), ', '.join(labels) or '—')


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('runs', nargs='+', type=Path)
    cli.add_argument('--strict', action='store_true')
    args = cli.parse_args()
    runs = [load(path) for path in args.runs]
    assert len({n for n, _, _ in runs}) == len(runs)
    report(runs)
    if args.strict and any(r['differences'] for _, _, checks in runs for r in checks):
        raise SystemExit('Recorded cross-arm differences')
