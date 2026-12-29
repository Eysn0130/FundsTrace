"""Validate a completed matrix. Emit human-readable summaries, never raw profiles."""

import argparse
import json
from math import ceil
from pathlib import Path
from statistics import median


def p95(values):
    return sorted(values)[ceil(len(values) * 0.95) - 1]


def read(path):
    lines = path.read_text().splitlines()
    assert lines and lines[0].startswith("['4.8.19'"), path
    assert not any(line.startswith(('pageerror', 'error', 'Traceback')) for line in lines), path
    rows = [json.loads(line) for line in lines if line.startswith('{"n"')]
    for i, row in enumerate(rows):
        assert row['n'] == row['checked'] and row['add'] == (i % 2 == 0)
        assert row.get('enabled', True) and abs(row['zoom'] - 1) <= 1e-15 and len(row['net']) == 1
        assert row['protocol'] == ('json' if row['n'] < 8000 else 'references')
        paths = {entry['path']: entry for entry in row['server']}
        assert paths['_graph']['delta'] == (row['n'] >= 8002)
        assert all(paths[name]['status'] == 200 for name in ['/api/track/state', '/api/graph', '/api/flows'])
        assert row['net'][0]['bytes'] == paths['/api/graph']['size']
        if path.stem.startswith('rust'):
            assert row['rust']['patches'] == i + 1 and row['rust']['fallbacks'] == 0
            assert row['rust']['rebuilt'] == 0
        row.update(
            write=paths['/api/track/state']['end'],
            serverMs=paths['/api/graph']['end'],
            bodyMs=row['net'][0]['body'],
            kib=row['net'][0]['bytes'] / 1024,
            readMs=row['times']['readGraphData'],
            project=paths['_graph']['end'],
            encode=paths.get('encode', {}).get('end', 0),
            rows=paths['/api/flows']['end'],
            kernel=row.get('rust', {}).get('kernelMs', 0),
            index=row['times']['createIndex'],
            render=row['times']['renderGraph'],
            labels=row['times'].get('applyGraphLabels', 0),
            layout=sum(
                row['times'].get(k, 0) for k in ['placeIncremental', 'openingOverview', 'run', 'relayout']
            ),
            viewport=row['times'].get('applyGraphViewport', 0),
            draw=row['times'].get('draw', 0),
            paint=row['times'].get('_drawAll', 0),
            region=row['times'].get('_drawRegion', 0),
            consume=row['times'].get('consumeJSON', 0),
            expand=row['times'].get('expand', 0),
            rss=row['peakRss'] / 1048576,
            heapMiB=row['heap'] / 1048576,
            eventMax=max([e['duration'] for e in row['events']] + [0]),
        )
    return rows


def table(headers, rows):
    print('| ' + ' | '.join(headers) + ' |')
    print('|' + '---|' * len(headers))
    for fields in rows:
        print(
            '| '
            + ' | '.join(f'{value:.1f}' if isinstance(value, float) else str(value) for value in fields)
            + ' |'
        )
    print()


def summarize(folder, sizes, rounds):
    latency, stages, tail, visual, motion = [], [], [], [], []
    neutral = []
    matched = []
    for n in sizes:
        arms = {arm: read(folder / f'{arm}-{n}.log') for arm in ('base', 'rust')}
        for arm, rows in arms.items():
            assert len(rows) == 2 * rounds

            def values(key):
                return [v[key] for v in rows]

            if 'motion' in rows[0]:
                samples = values('motion')
                assert all(m['queue']['count'] == sum(m['targets'].values()) for m in samples)
                assert all(m['queryUntilEnabled'] is not None for m in samples)
                motion.append(
                    [
                        n,
                        arm,
                        sum(m['queue']['count'] for m in samples),
                        sum(m['targets'].get('canvas', 0) for m in samples),
                        sum(m['targets'].get('canvasWrap', 0) for m in samples),
                        sum(m['initialGuard'] for m in samples),
                        median(m['queryUntilEnabled'] for m in samples),
                        *[
                            stat(m[key][field] for m in samples)
                            for key in ('queue', 'twoFrames', 'gap', 'host')
                            for stat, field in ((median, 'p95'), (max, 'worst'))
                        ],
                    ]
                )
            for add in [True, False]:
                selected = [v for v in rows if v['add'] == add]
                query = [v['queryMs'] for v in selected]
                latency.append(
                    [
                        n,
                        arm,
                        '+' if add else '-',
                        median(query),
                        p95(query),
                        median([v['editMs'] for v in selected]),
                    ]
                )
            stages.append(
                [n, arm]
                + [
                    median(values(k))
                    for k in 'write project encode serverMs kib bodyMs readMs consume expand index kernel layout render labels viewport draw region paint rows'.split()
                ]
            )
            tail.append(
                [
                    n,
                    arm,
                    p95(values('inputMs')),
                    p95(values('hitMs')),
                    p95(values('eventMax')),
                    median(values('frame95')),
                    p95(values('worstMs')),
                    max(values('worstMs')),
                    max(values('rss')),
                    max(values('heapMiB')),
                ]
            )
        pairs = list(zip(arms['base'], arms['rust']))

        def count(fields):
            return sum(all(a[k] == b[k] for k in fields) for a, b in pairs)

        if 'neutral' in pairs[0][0]:

            def settled(*fields):
                return sum(all(a['neutral'][k] == b['neutral'][k] for k in fields) for a, b in pairs)

            neutral.append(
                [
                    n,
                    len(pairs),
                    sum(a['motion']['hover'] == b['motion']['hover'] for a, b in pairs),
                    settled('nodeHash', 'edgeHash'),
                    settled('camera'),
                    settled('bitmap'),
                    settled('nodes', 'edges', 'clipped', 'small', 'collisions'),
                ]
            )
        if 'matched' in pairs[0][0]:

            def visits(*fields):
                return sum(all(a['matched'][k] == b['matched'][k] for k in fields) for a, b in pairs)

            matched.append(
                [
                    n,
                    len(pairs),
                    visits('nodeHash', 'edgeHash'),
                    visits('camera'),
                    visits('bitmap'),
                    visits('nodes', 'edges', 'clipped', 'small', 'collisions'),
                    sum(a['motion']['visits'] == b['motion']['visits'] for a, b in pairs),
                ]
            )
        visual.append(
            [
                n,
                len(pairs),
                count(['nodeHash', 'edgeHash']),
                count(['camera']),
                count(['bitmap']),
                count(['nodes', 'edges', 'clipped', 'small', 'collisions']),
                max(v['collisions'] for v in arms['rust']),
                max(v['clipped'] for v in arms['rust']),
            ]
        )
    table(['Accounts', 'Arm', 'Edit', 'GET median', 'GET p95', 'Edit median'], latency)
    table(
        'Accounts Arm PUT Projection Encode Server KiB Body Read JSON Expand Index Wasm Layout Render Labels Viewport Draw Region FullDraw Table'.split(),
        stages,
    )
    table('Accounts Arm Down95 Pick95 Event95 Frame95 Gap95 Worst RSSMax HeapMax'.split(), tail)
    table('Accounts Pairs Models Camera Bitmap Clarity OverlapMax ClippedMax'.split(), visual)
    if neutral:
        table('Accounts Pairs SameLiveHover NeutralModels Camera Bitmap Clarity'.split(), neutral)
    if matched:
        table('Accounts Pairs RevisitModels Camera Bitmap Clarity IdenticalLiveVisits'.split(), matched)
    if motion:
        assert len(motion) == 2 * len(sizes)
        table(
            'Accounts Arm Moves Direct Pane Guarded UntilEnabled Queue95 Worst FramePair95 Worst Gap95 Worst Host95 Worst'.split(),
            motion,
        )


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('folder', type=Path)
    cli.add_argument('--rounds', type=int, default=5)
    cli.add_argument('--sizes', nargs='+', type=int, default=[7999, 8000, 8001, 8002])
    args = cli.parse_args()
    summarize(args.folder, args.sizes, args.rounds)
