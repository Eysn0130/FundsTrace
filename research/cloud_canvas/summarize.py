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
        if path.stem.startswith('full-'):
            stats = row['full']
            assert stats['fullControl'] and not stats['wasmBytes'] and 'rust' not in row
            assert stats['rebuilt'] == row['n'] and stats['patches'] == i + 1 and not stats['fallbacks']
            assert stats['dirtyNodes'] == 2 and stats['dirtyEdges'] == 3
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


class FrameChecks:
    """Compare actual label and pick identities separately from camera counts."""

    def __init__(self):
        self.pairs = []
        self.detail = []
        self.occlusion = []

    def add(self, n, paired, reference):
        if not any('frame' in row for pair in paired for row in pair):
            return  # Older pilot reports have only clarity counts.
        frames = [(a['frame'], b['frame']) for a, b in paired]
        measured = any('overlays' in row or 'blocked' in row for pair in frames for row in pair)
        for i, arm in enumerate((reference, 'rust')):
            data = [pair[i] for pair in frames]
            for pair, row in zip(paired, data, strict=True):
                counts = pair[i].get('clarity', pair[i])
                assert row['visible'] == counts['nodes'] + counts['edges'] > 0 and row['targets'] > 0
                assert row['minimum'] > 0 and (row['minimum'] < 10) == (counts['small'] > 0)
                for name in ['labels', 'positions', 'hits', 'wire', 'order']:
                    assert len(row[name]) == 64 and len(bytes.fromhex(row[name])) == 32
            if measured:
                for r in data:
                    for field in ['overlays', 'blocked']:
                        if not isinstance(r.get(field), list) or not all(
                            isinstance(v, list)
                            and len(v) == 3
                            and v[0] in ('body', 'edge', 'node')
                            and all(isinstance(k, str) and k for k in v)
                            for v in r[field]
                        ):
                            raise ValueError('Incomplete frame overlay observation')
                    assert len(r['blocked']) <= r['targets']
                self.occlusion.append(
                    [
                        n,
                        arm,
                        len(data),
                        sum(bool(r['overlays']) for r in data),
                        sum(v[0] != 'body' for r in data for v in r['overlays']),
                        sum(v[0] == 'body' for r in data for v in r['overlays']),
                        sum(len(r['blocked']) for r in data),
                    ]
                )
            self.detail.append(
                [
                    n,
                    arm,
                    sum(r['visible'] for r in data),
                    min(r['minimum'] for r in data),
                    sum(r['mismatched'] for r in data),
                    sum(r['targets'] for r in data),
                    sum(r['wrongOwner'] for r in data),
                ]
            )

        def bitmap(pair):
            a, b = (v.get('scene', v) for v in pair)
            return a['bitmap'] == b['bitmap']

        self.pairs.append(
            [
                n,
                len(frames),
                *(
                    sum(a[k] == b[k] for a, b in frames)
                    for k in ['wire', 'order', 'labels', 'positions', 'hits']
                ),
                sum(
                    a['order'] == b['order'] and not bitmap(pair)
                    for pair, (a, b) in zip(paired, frames, strict=True)
                ),
                sum(
                    a['order'] != b['order'] and not bitmap(pair)
                    for pair, (a, b) in zip(paired, frames, strict=True)
                ),
            ]
        )

    def report(self):
        if self.pairs:
            table(
                'N Pairs WireOrder DrawOrder Text Positions Hits DiffSameOrder DiffChangedOrder'.split(),
                self.pairs,
            )
            table('N Arm Labels MinPx WrongText Picks WrongOwner'.split(), self.detail)
            if self.occlusion:
                table(
                    'N Arm Views OverlaidViews LabelIntersections BodyIntersections BlockedCenters'.split(),
                    self.occlusion,
                )


def workload(folder, sizes, rounds):
    manifest = folder / 'workload.json'
    if not manifest.exists():
        return [folder]
    options = json.loads(manifest.read_text())
    assert options['completed'] == options['blocks'] > 0, 'matrix is incomplete'
    assert rounds == options['rounds'] and sizes == options['sizes'], 'use the recorded rounds and sizes'
    if options['blocks'] == 1:
        return [folder]
    return [folder / f'block-{i + 1}' for i in range(options['blocks'])]


def matched_arms(blocks, n, rounds):
    reference = 'full' if (blocks[0] / f'full-{n}.log').is_file() else 'base'
    arms = {reference: [], 'rust': []}
    for block in blocks:
        for arm in arms:
            rows = read(block / f'{arm}-{n}.log')
            assert len(rows) == 2 * rounds and all(row['n'] == n for row in rows), (block, arm, n)
            arms[arm].extend(rows)
    return arms


def repeatability(n, arm, rows, rounds):
    """Disjoint adjacent block pairs, matching edit, warm-up position and implementation."""
    width = 2 * rounds
    pairs = [
        (rows[i + j], rows[i + width + j])
        for i in range(0, len(rows) - width, 2 * width)
        for j in range(width)
    ]
    assert pairs and all(a['add'] == b['add'] for a, b in pairs)

    def same(a, b, key):
        return a['frame'][key] == b['frame'][key]

    return [
        n,
        arm,
        len(pairs),
        *[sum(same(a, b, key) for a, b in pairs) for key in ('wire', 'order', 'labels', 'positions', 'hits')],
        sum(a['nodeHash'] == b['nodeHash'] and a['edgeHash'] == b['edgeHash'] for a, b in pairs),
        sum(a['camera'] == b['camera'] for a, b in pairs),
        sum(a['bitmap'] == b['bitmap'] for a, b in pairs),
        sum(a['bitmap'] != b['bitmap'] and same(a, b, 'order') for a, b in pairs),
    ]


def summarize(folder, sizes, rounds):
    blocks = workload(folder, sizes, rounds)
    latency, stages, tail, visual, motion = [], [], [], [], []
    frame_checks = FrameChecks()
    repeats = []
    refresh = []
    contrasts = []
    memory = []
    intervals = []
    inputs = []
    neutral = []
    matched = []
    for n in sizes:
        arms = matched_arms(blocks, n, rounds)
        for arm, rows in arms.items():

            def values(key):
                return [v[key] for v in rows]

            if len(blocks) > 1 and 'frame' in rows[0]:
                repeats.append(repeatability(n, arm, rows, rounds))
            if arm != 'base' and any('reuse' in v[arm] for v in rows):
                reports = [v[arm].get('reuse', {}) for v in rows]
                used = [r for r in reports if r.get('partial')]
                assert all(r['reusedNodes'] + r['refreshedNodes'] == n for r in used)
                refresh.append(
                    [
                        n,
                        arm,
                        len(rows),
                        len(used),
                        sum('compact' in r.get('denied', []) for r in reports),
                        *[
                            stat([r[k] for r in used]) if used else '—'
                            for k in ['refreshedNodes', 'unaligned']
                            for stat in [min, median, max]
                        ],
                    ]
                )
            if 'combinedRss' in rows[0]:
                for row in rows:
                    chrome, runner, combined = (row[k] for k in ['peakRss', 'runnerRss', 'combinedRss'])
                    assert min(chrome, runner) > 0 and max(chrome, runner) <= combined <= chrome + runner
                    assert row['rssSamples'] > 0 and row['rssWorstGapMs'] > 0
                memory.append(
                    [
                        n,
                        arm,
                        sum(values('rssSamples')),
                        max(values('rssWorstGapMs')),
                        *[max(values(k)) / 1048576 for k in ['peakRss', 'runnerRss', 'combinedRss', 'heap']],
                        max(row.get('rust', {}).get('wasmBytes', 0) for row in rows) / 1048576,
                    ]
                )
            if 'intervals' in rows[0]:
                for row in rows:
                    assert abs(sum(row['intervals']) - row['queryMs']) < 0.001
                    assert all(span > 0 for span in row['intervals'])
                spans = [v for r in rows for v in r['intervals']]
                slow = [v for v in spans if v > 50]
                intervals.append(
                    [
                        n,
                        arm,
                        len(spans),
                        median(spans),
                        p95(spans),
                        max(spans),
                        len(slow),
                        100 * sum(slow) / sum(spans),
                    ]
                )
            if 'motion' in rows[0]:
                samples = values('motion')
                if 'inputs' in samples[0]:
                    for sample in samples:
                        assert len(sample['inputs']) == sample['queue']['count']
                        for i, k in [(1, 'queue'), (2, 'twoFrames')]:
                            durations = [row[i] for row in sample['inputs']]
                            assert p95(durations) == sample[k]['p95'] and max(durations) == sample[k]['worst']
                    events = [e for sample in samples for e in sample['inputs']]
                    for group in ('all', 'canvas', 'canvasWrap', 'other'):
                        selected = [
                            e
                            for e in events
                            if group == 'all'
                            or group == e[0]
                            or (group == 'other' and e[0] not in ('canvas', 'canvasWrap'))
                        ]
                        durations = [[v[i] for v in selected] for i in (1, 2)]
                        inputs.append(
                            [
                                n,
                                arm,
                                group,
                                len(selected),
                                *[stat(v) if v else '—' for v in durations for stat in (median, p95, max)],
                            ]
                        )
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
                        max(query),
                        median([v['editMs'] for v in selected]),
                        p95([v['editMs'] for v in selected]),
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
        pairs = list(zip(arms['full' if 'full' in arms else 'base'], arms['rust'], strict=True))
        frame_checks.add(n, pairs, 'full' if 'full' in arms else 'base')
        if len(blocks) > 1:
            for add in [True, False]:
                changes = [b['queryMs'] - a['queryMs'] for a, b in pairs if a['add'] == add]
                medians = [median(changes[i : i + rounds]) for i in range(0, len(changes), rounds)]
                contrasts.append(
                    [
                        n,
                        '+' if add else '-',
                        len(changes),
                        median(changes),
                        sum(d < 0 for d in changes),
                        *medians,
                    ]
                )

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
    table(
        ['Accounts', 'Arm', 'Edit', 'GET median', 'GET p95', 'GET worst', 'Edit median', 'Edit p95'], latency
    )
    if contrasts:
        table(
            [
                'Accounts',
                'Edit',
                'Pairs',
                'Median GET Δ',
                'Δ < 0',
                *[f'Block {i + 1} Δ' for i in range(len(blocks))],
            ],
            contrasts,
        )
    table(
        'Accounts Arm PUT Projection Encode Server KiB Body Read JSON Expand Index Wasm Layout Render Labels Viewport Draw Region FullDraw Table'.split(),
        stages,
    )
    table('Accounts Arm Down95 Pick95 Event95 Frame95 Gap95 Worst RSSMax HeapMax'.split(), tail)
    if memory:
        table(
            'N Arm Samples MaxGapMs BrowserMiB RunnerMiB TogetherMiB EndHeapMiB IndexWasmMiB'.split(), memory
        )
    if intervals:
        table('Accounts Arm QuerySpans Median P95 Worst Over50 TimeInOver50%'.split(), intervals)
    if inputs:
        table('Accounts Arm Target Moves Queue Queue95 Worst TwoFrames TwoFrames95 Worst'.split(), inputs)
    table('Accounts Pairs Models Camera Bitmap Clarity OverlapMax ClippedMax'.split(), visual)
    frame_checks.report()
    if repeats:
        table(
            'N SameArm Pairs WireOrder DrawOrder Text Positions Hits Models Camera Bitmap DiffSameOrder'.split(),
            repeats,
        )
    if refresh:
        table('N Arm Edits Partial Compact RefreshMin Median Max AnchorMin Median Max'.split(), refresh)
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
