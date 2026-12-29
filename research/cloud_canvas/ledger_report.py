"""Validate paired benchmark logs and write only aggregate tables to stdout.
Usage: python -B ledger_report.py run-file [run-file ...] [--strict]
"""

import argparse
from collections import Counter, defaultdict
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


def planned(size, complete):
    """Independent list of trusted actions, including synthetic summary rows."""
    for kind in ('mixed', 'edge', 'fan', 'unknown'):
        initial = 'events' if kind == 'edge' else 'observations'
        yield kind, 'pick', 1, None
        yield kind, 'open', 1, initial
        yield kind, 'pickAndOpen', None, None
        count = size if kind != 'unknown' else 2
        last = math.ceil(count / 50)
        for step in range(2, (last if complete else min(last, 2)) + 1):
            yield kind, 'page', step, initial
        if complete:
            modes = ['observations' if kind == 'edge' else 'events']
            if kind == 'fan':
                modes.append('relations')
            for mode in modes:
                for step in range(1, last + 1):
                    yield kind, mode + 'Page', step, mode
        if kind == 'unknown':
            for _ in range(2):
                yield kind, 'article', 1, None
                yield kind, 'articleClose', 1, None
        yield kind, 'close', 1, None


def route_sample(sample, size):
    """Single-observation synthetic events. Native profile reads can outlast the row."""
    kind, name, mode = sample['kind'], sample['name'], sample.get('mode')
    required = Counter()
    if name == 'article':
        required.update(('manifest', 'bind', 'original', 'journal', 'ids'))
    elif mode:
        required['ids'] = 1
        if mode == 'events':
            required['events'] = 1
        if name == 'open' and kind in ('mixed', 'unknown'):
            required['account'] = math.ceil(size / 50) if kind == 'mixed' else 1

    metrics = sample['service']
    assert len(metrics) <= sample['fetches']
    assert sum(row[-1] for row in metrics) <= sample['bytes']
    for route, server, start, headers, finish, count in metrics:
        assert all(math.isfinite(v) for v in (server, start, headers, finish, count))
        assert server >= 0 and count >= 0 and -1 <= start <= headers <= finish <= sample['elapsed']
    focus = [m for m in metrics if m[0] != 'other']
    seen = Counter(m[0] for m in focus)
    # Only the selected row has to be usable. The main and profile replies
    # run alongside the drawer and can still be outstanding at that frame.
    if name == 'open' and kind != 'edge':
        for key in ('main', 'profile'):
            assert seen.pop(key, 0) <= 1
    assert seen == required, (kind, name, sample.get('page'), seen, required)
    return focus


def validate_actions(setup, result):
    order = [(e['kind'], e['name'], e.get('page'), e.get('mode')) for e in result['timings']]
    assert order == [
        action
        for i in range(setup['rounds'])
        for action in planned(setup['size'], i == 0 or setup.get('allPages', False))
    ]
    last = 0
    for i, e in enumerate(result['timings']):
        assert all(math.isfinite(e[k]) and e[k] >= 0 for k in ('queue', 'worst', 'elapsed'))
        assert e['event'] is None or math.isfinite(e['event']) and e['event'] > 0
        if e['name'] == 'pickAndOpen':
            pick, opened = result['timings'][i - 2 : i]
            assert e['elapsed'] == opened['end'] - pick['start']
            assert e['worst'] == max(pick['worst'], opened['worst']) and e['queue'] == pick['queue']
            continue
        assert e['frames'] >= 2 and e['start'] >= last
        assert e['end'] - e['start'] == e['elapsed'] and 0 <= e['ready'] <= e['elapsed']
        if 'fetches' in e:
            assert e['fetches'] >= 0 and e['bytes'] >= 0
            if e['fetches']:
                assert math.isclose(e['toLast'] + e['afterLast'], e['elapsed'])
                assert e['slowest'] >= 0 and e['afterLast'] >= 0
            else:
                assert e['toLast'] is e['afterLast'] is e['slowest'] is None and e['bytes'] == 0
        if setup.get('routeTiming'):
            route_sample(e, setup['size'])
        last = e['end']


def validate_transport(rows, n):
    """The opening stream and a JSON response using prior rows are distinct."""
    assert [r['stage'] for r in rows] == ['open', 'remove', 'restore']
    for i, stage in enumerate(rows):
        large = n >= 8000
        assert stage['framed'] == large
        reads = stage['reads']
        assert len(reads) == 1 and reads[0]['status'] == 200 and reads[0]['versioned'], reads
        (reply,) = reads
        assert reply['base'] == (large and i > 0), stage
        media = 'application/x-ndjson' if large and i == 0 else 'application/json'
        assert reply['media'] == media, stage
        assert stage['streams'] == int(large), stage
        if i and large:
            assert 0 < stage['nodeRefs'] <= n and 0 < stage['edgeRefs'] <= n, stage
        else:
            assert stage['nodeRefs'] == stage['edgeRefs'] == 0, stage


def comparison_fields(profile, legacy=False):
    """Rebuild the expected mismatch paths from saved data, independent of the runner."""
    fields = {}
    for label, key in (('graph', 'opening'), ('final', 'final')):
        for item in ('content', 'models', 'ids', 'nodes', 'edges'):
            fields[label, item] = profile[key][item]
    for i, walk in enumerate(profile['walks'], 1):
        for kind, details in walk.items():
            for name, value in details.items():
                if name == 'view':
                    if value is None:
                        continue
                    for area, data in value.items():
                        if isinstance(data, dict):
                            for metric, sample in data.items():
                                fields[i, kind, area, metric] = sample
                        else:
                            fields[i, kind, area] = data
                elif name == 'pages' and not legacy:
                    for mode, section in value.items():
                        for metric, sample in section.items():
                            fields[i, kind, name, mode, metric] = sample
                else:
                    fields[i, kind, name] = value
    return fields


def changed(first, current):
    assert first.keys() == current.keys(), 'Unequal comparison coverage'
    return {k for k in first if first[k] != current[k]}


def verify_differences(pair, check, legacy):
    assert all(p['block'] == check['block'] for p in pair)
    left, right = (comparison_fields(p, legacy) for p in pair)
    expected = changed(left, right)
    recorded = Counter(tuple(entry) for entry in check['differences'])
    assert recorded == Counter(expected), ('Inaccurate difference list', recorded, expected)


def returns_after_selection(profile):
    """Within one browser, compare walks 3+ to walk 2 after native drawer close."""
    walks = profile['walks']
    if len(walks) < 3 or not all(entry['view'] for walk in walks for entry in walk.values()):
        return 0, Counter()
    return repeats([{**profile, 'walks': walks[1:]}])[profile['measured']]


def repeats(profiles):
    """Compare each complete walk with the first one for the same arm and size."""
    first = {}
    counts = Counter()
    totals = defaultdict(Counter)
    for profile in profiles:
        arm = profile['measured']
        for walk in profile['walks']:
            if not all(entry['view'] for entry in walk.values()):
                continue
            fields = comparison_fields({**profile, 'walks': [walk]})
            if arm not in first:
                first[arm] = fields
                continue
            counts[arm] += 1
            for key in changed(first[arm], fields):
                parts = key[1:] if key[0] == 1 else key
                totals[arm]['/'.join(parts)] += 1
    return {arm: (counts[arm], totals[arm]) for arm in first}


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
        validate_actions(setup, result)
        if 'transport' in result:
            validate_transport(result['transport'], setup['fixture'])
        assert len(result['walks']) == setup['rounds']
        assert result['opening']['nodes'] == result['opening']['edges'] == setup['fixture']
        for k in ('content', 'nodes', 'edges', 'ids', 'models'):
            assert result['opening'][k] == result['final'][k], k
        if 'allPages' in setup:
            assert (result['firstUse'] is not None) == (setup['rounds'] > 1)
        assert result['memory']['rssSamples'] > 1
        if 'active' in result:
            assert result['opening']['frame'] == (setup['fixture'] >= 8000)
            assert 1 < result['active']['rssSamples'] <= result['memory']['rssSamples']
            for metric in ('peakRss', 'runnerRss', 'combinedRss'):
                assert 0 < result['active'][metric] <= result['memory'][metric]
        for i, walk in enumerate(result['walks']):
            assert set(walk) == {'mixed', 'unknown', 'edge', 'fan'}
            for kind, measured in walk.items():
                expected = 2 if kind == 'unknown' else setup['size']
                modes = {'events', 'observations'}
                if kind == 'fan':
                    modes.add('relations')
                full = not i or setup.get('allPages', False)
                assert bool(measured['view']) == full
                if not full:
                    modes = {'events' if kind == 'edge' else 'observations'}
                    expected = min(100, expected)
                assert set(measured['pages']) == modes
                assert all(info['count'] == expected for info in measured['pages'].values())
                if kind == 'unknown':
                    assert len(measured['articles']) == 2
                if full and i:
                    first = result['walks'][0][kind]
                    assert measured['articles'] == first['articles']
                    for mode, item in measured['pages'].items():
                        assert item == first['pages'][mode], (i + 1, kind, mode, 'repeated page drift')
    for a, b in zip(profiles[::2], profiles[1::2], strict=True):

        def sequence(p):
            return [(e['kind'], e['name'], e.get('page'), e.get('mode')) for e in p['timings']]

        assert a['block'] == b['block'] and sequence(a) == sequence(b)
    for i, check in enumerate(checks):
        verify_differences(profiles[i * 2 : i * 2 + 2], check, 'allPages' not in setup)
        check['stableWire'] = setup.get('stableWire', False)
        check['allPages'] = setup.get('allPages', False)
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
    print('\n## Graph transport before input measurement\n')
    table('N Block Arm Stage Response PriorFrame ReusedNodes ReusedEdges')
    for n, profiles, _ in runs:
        for p in profiles:
            for event in p.get('transport', []):
                (read,) = event['reads']
                row(
                    n,
                    p['block'],
                    p['measured'],
                    event['stage'],
                    read['media'],
                    read['base'],
                    event['nodeRefs'],
                    event['edgeRefs'],
                )
    print('\n## Active rounds only (MiB and milliseconds)\n')
    table('N Block Arm Frame StreamReads BrowserGroup Runner Combined Samples MaxGap')
    for n, profiles, _ in runs:
        for p in profiles:
            if 'active' in p:
                mem = p['active']
                row(
                    n,
                    p['block'],
                    p['measured'],
                    p['opening']['frame'],
                    p['opening']['streams'],
                    *(mib(mem[k]) for k in ('peakRss', 'runnerRss', 'combinedRss')),
                    mem['rssSamples'],
                    round(mem['rssWorstGapMs'], 1),
                )
    print('\n## Fetch metrics in the input window (ms)\n')
    table('N Arm View Action WithFetch Actions RequestCount ByteSum Slowest95 LastByte95 AfterLast95')
    for (n, arm, view, name), values in sorted(rows.items()):
        timed = [e for e in values if 'fetches' in e]
        hits = [e for e in timed if e['fetches']]
        if timed:
            row(
                n,
                arm,
                view,
                name,
                len(hits),
                len(timed),
                sum(e['fetches'] for e in hits),
                sum(e['bytes'] for e in hits),
                *(summary([e[k] for e in hits])[1] for k in ('slowest', 'toLast', 'afterLast')),
            )

    print('\n## Completed drawer requests in each input window (ms)\n')
    table('N Arm View Action Actions Foreground Other Bytes Server95 Client95 LastByte95 Remaining95')
    by_route = defaultdict(list)
    for (n, arm, view, name), values in sorted(rows.items()):
        timed = [e for e in values if 'service' in e]
        if not timed:
            continue
        groups = [[m for m in e['service'] if m[0] != 'other'] for e in timed]
        for group in groups:
            for metric in group:
                by_route[n, arm, metric[0]].append(metric)
        hits = [(e, g) for e, g in zip(timed, groups, strict=True) if g]
        last = [max(m[4] for m in g) for e, g in hits]
        count = sum(map(len, groups))
        row(
            n,
            arm,
            view,
            name,
            len(timed),
            count,
            sum(e['fetches'] for e in timed) - count,
            sum(m[-1] for g in groups for m in g),
            summary([max(m[1] for m in g) for e, g in hits])[1],
            summary([max(m[4] - m[2] for m in g) for e, g in hits])[1],
            summary(last)[1],
            summary([e['elapsed'] - t for (e, g), t in zip(hits, last, strict=True)])[1],
        )
    print('\n## Request details by route (ms)\n')
    table('N Arm Route Requests Bytes Server95 Headers95 Body95 Client95 MaxClient')
    for (n, arm, route), values in sorted(by_route.items()):
        row(
            n,
            arm,
            route,
            len(values),
            sum(m[-1] for m in values),
            summary([m[1] for m in values])[1],
            summary([m[3] - m[2] for m in values])[1],
            summary([m[4] - m[3] for m in values])[1],
            *summary([m[4] - m[2] for m in values])[1:],
        )
    print('\n## Retained after the first complete round (MiB and counts)\n')
    table('N Block Arm HeapDelta BackingDelta DocumentsDelta NodesDelta ListenersDelta')
    for n, profiles, _ in runs:
        for p in profiles:
            if p.get('firstUse'):

                def growth(key):
                    return p['end'][key] - p['firstUse'][key]

                backing = (
                    mib(growth('backing'))
                    if all(p[t].get('backing') is not None for t in ('firstUse', 'end'))
                    else '—'
                )
                row(
                    n,
                    p['block'],
                    p['measured'],
                    mib(growth('heap')),
                    backing,
                    growth('documents'),
                    growth('nodes'),
                    growth('jsEventListeners'),
                )
    print('\n## Visible labels, endpoints and frame checks\n')
    table(
        'N Block Arm View Views MinText MinPx MaxClipped MaxSmall MaxCollisions Checks WrongOwner Mismatch MaxOverlay MaxBlocked'
    )
    for n, profiles, _ in runs:
        for p in profiles:
            kinds = p['walks'][0]
            for kind in kinds:
                snaps = [w[kind]['view'] for w in p['walks'] if w[kind]['view']]
                live = [s['view'] for s in snaps]
                px = [s['minimum'] for s in live if s['minimum'] is not None]
                row(
                    n,
                    p['block'],
                    p['measured'],
                    kind,
                    len(snaps),
                    min(s['visible'] for s in live),
                    min(px) if px else '—',
                    *(max(s['clarity'][k] for s in snaps) for k in ('clipped', 'small', 'collisions')),
                    *(sum(s[k] for s in live) for k in ('targets', 'wrongOwner', 'mismatched')),
                    *(max(s[k] for s in snaps) for k in ('overlays', 'blocked')),
                )
    print('\n## Each subsequent complete walk against the first in the same arm\n')
    table('N Arm Comparisons Differences Counts')
    for n, profiles, _ in runs:
        for arm, (count, diff) in sorted(repeats(profiles).items()):
            row(
                n,
                arm,
                count,
                sum(diff.values()),
                ', '.join(f'{name} × {qty}' for name, qty in sorted(diff.items())) or '—',
            )
    print('\n## Within each profile after the initial selection sequence\n')
    table('N Block Arm Comparisons Differences Counts')
    for n, profiles, _ in runs:
        for profile in profiles:
            count, changes = returns_after_selection(profile)
            row(
                n,
                profile['block'],
                profile['measured'],
                count,
                sum(changes.values()),
                ', '.join(f'{name} × {qty}' for name, qty in sorted(changes.items())) or '—',
            )
    print('\n## Cross-arm differences\n')
    table('N Block StableWire AllPages Differences Fields')
    for n, _, checks in runs:
        for result in checks:
            labels = [str('/'.join(map(str, r))) for r in result['differences']]
            row(
                n,
                result['block'],
                result['stableWire'],
                result['allPages'],
                len(labels),
                ', '.join(labels) or '—',
            )


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('runs', nargs='+', type=Path)
    cli.add_argument('--strict', action='store_true')
    args = cli.parse_args()
    runs = [load(path) for path in args.runs]
    assert len({n for n, _, _ in runs}) == len(runs)
    report(runs)
    if args.strict:
        if any(r['differences'] for _, _, checks in runs for r in checks):
            raise SystemExit('Recorded cross-arm differences')
        if any(diff for _, profiles, _ in runs for _, diff in repeats(profiles).values()):
            raise SystemExit('Recorded repeat differences')
