"""Extra paired rollups for the complete, route-timed ledger runs.

This is offline analysis. The original strict report owns field-by-field
verification and still decides parity, including visible discrepancies.
"""

import argparse
from collections import Counter, defaultdict
import math
from pathlib import Path
from statistics import median

from ledger_report import load, repeats, returns_after_selection, route_sample, row, summary, table


def duration_within(spans, elapsed):
    """Union of complete request intervals inside the trusted input window."""
    end = covered = 0.0
    for first, last in sorted(spans):
        assert math.isfinite(first) and math.isfinite(last) and -1 <= first <= last <= elapsed
        covered += max(0.0, last - max(first, end))
        end = max(end, last)
    assert covered <= elapsed + 1e-6
    return covered


def requests_within(event):
    main = [r for r in event['service'] if r[0] != 'other']
    elapsed = event['elapsed']

    def union(routes):
        return duration_within([(x[2], x[4]) for x in routes], elapsed)

    last = max((r[4] for r in main), default=0.0)
    covered = union(main)
    return dict(
        elapsed=elapsed,
        covered=covered,
        account=union([r for r in main if r[0] == 'account']),
        control=union([r for r in main if r[0] in ('main', 'profile')]),
        outside=max(0.0, elapsed - covered),
        after=elapsed - last,
        requests=len(main),
        bytes=sum(r[5] for r in main),
    )


def visits(profile, size):
    """Each visit has exactly one selection and close. Summary intervals are excluded."""
    groups = []
    current = []
    for event in profile['timings']:
        if event['name'] == 'pickAndOpen':
            continue
        if event['name'] == 'pick':
            assert not current
        else:
            assert current and current[0]['kind'] == event['kind']
        current.append(event)
        if event['name'] == 'close':
            assert current[1]['name'] == 'open'
            k = current[0]['kind']
            expected = 2 if k == 'unknown' else size
            modes = {'observations', 'events'}
            if k == 'fan':
                modes.add('relations')
            pages = [e for e in current if e['mode']]
            count = math.ceil(expected / 50)
            assert Counter((e['mode'], e['page']) for e in pages) == Counter(
                (m, i) for m in modes for i in range(1, count + 1)
            )
            assert sum(e['name'] == 'article' for e in current) == (2 if k == 'unknown' else 0)
            groups.append(current)
            current = []
    assert not current
    assert [g[0]['kind'] for g in groups] == ['mixed', 'edge', 'fan', 'unknown'] * len(profile['walks'])
    return groups


def pair_metrics(left, right):
    assert left.keys() == right.keys() and left
    diffs = defaultdict(list)
    wins = 0
    for slot, base in left.items():
        block, *_ = slot
        difference = right[slot] - base
        diffs[block].append(difference)
        wins += difference < 0
    return (
        len(left),
        wins,
        round(median(right[k] - v for k, v in left.items()), 1),
        ' / '.join(str(round(median(v), 1)) for _, v in sorted(diffs.items())),
    )


def aggregate(path, pilot=False):
    n, profiles, checks = load(path)
    size = profiles[0]['walks'][0]['mixed']['pages']['observations']['count']
    rounds = len(profiles[0]['walks'])
    assert checks and all(c['allPages'] for c in checks)
    if not pilot:
        assert n in {7999, 8000, 8001} and (size, rounds, len(checks)) == (501, 10, 2)
        assert not any(c['stableWire'] for c in checks)
    spans = defaultdict(dict)
    costs = defaultdict(list)
    intervals = defaultdict(list)
    route_counts = defaultdict(Counter)
    totals = defaultdict(Counter)
    for p in profiles:
        arm = p['measured']
        assert p['opening']['ids'] == n + 2 * size - 1
        assert (p['opening']['wasm'] > 0) == (arm == 'rustPager')
        for v, group in enumerate(visits(p, size)):
            start, opening, *_, close = group
            kind = start['kind']
            slot = (p['block'], v // 4)
            # Browser timestamps. The longer durations include input-driver
            # delays and row checking between actions, not just service time.
            windows = {
                'open': opening['elapsed'],
                'pick+open': opening['end'] - start['start'],
                'pick+close': close['end'] - start['start'],
            }
            for name, ms in windows.items():
                bucket = spans[kind, name, arm]
                assert slot not in bucket
                bucket[slot] = ms
            counts = totals[arm]
            for e in group:
                counts['trusted'] += 1
                counts['frames'] += e['frames']
                counts['over50'] += e['over50']
                counts['over100'] += e['over100']
                assert 0 <= e['over100'] <= e['over50'] <= e['frames']
                assert (e['worst'] > 50) == bool(e['over50']) and (e['worst'] > 100) == bool(e['over100'])
                routes = route_sample(e, size)
                route_counts[arm].update(r[0] for r in routes)
                counts['other'] += sum(r[0] == 'other' for r in e['service'])
                name = e['name']
                if e['mode']:
                    counts['views'] += 1
                    counts['rows'] += min(50, (2 if kind == 'unknown' else size) - 50 * (e['page'] - 1))
                if name == 'open':
                    label = kind + '-open'
                elif e['mode']:
                    label = e['mode']
                    intervals[arm, 'later'].append(e)
                    if e['page'] > 1:
                        last = e['page'] == math.ceil(size / 50)
                        intervals[arm, 'last' if last else 'interior'].append(e)
                else:
                    label = name
                intervals[arm, label].append(e)
                if name == 'article':
                    counts['articles'] += 1
                if e['mode'] or name == 'article':
                    costs[arm, label].append(requests_within(e))
    for arm, t in totals.items():
        walks = rounds * len(checks)
        pages = math.ceil(size / 50)
        assert t['rows'] == walks * (7 * size + 4)
        assert t['views'] == walks * (7 * pages + 2)
        assert t['articles'] == walks * 2 and t['trusted'] == walks * (7 * pages + 14)
        # Seven paginated modes, plus two unknown views. Each event
        # page also reads the actual members, as do the two originals.
        required = Counter(
            ids=7 * pages + 4,
            events=3 * pages + 1,
            account=pages + 1,
            manifest=2,
            bind=2,
            original=2,
            journal=2,
        )
        seen = route_counts[arm].copy()
        for route in ('main', 'profile'):
            assert seen.pop(route, 0) <= 3 * walks
        assert seen == Counter({key: qty * walks for key, qty in required.items()})
    return n, profiles, checks, spans, costs, intervals, route_counts, totals


def report(path, pilot):
    n, profiles, checks, spans, costs, intervals, routes, totals = aggregate(path, pilot)
    print('\n## Complete walks and observed animation frame gaps\n')
    table('N Arm Inputs Pages RowAppearances Originals Requests Other Frames Over50 Over100')
    for arm, t in sorted(totals.items()):
        row(
            n,
            arm,
            t['trusted'],
            t['views'],
            t['rows'],
            t['articles'],
            sum(routes[arm].values()),
            t['other'],
            t['frames'],
            t['over50'],
            t['over100'],
        )
    print('\n## Matched differences per paired visit (ms)\n')
    table(
        'N View Interval JS50 JS95 JSWorst Rust50 Rust95 RustWorst Pairs Earlier MedianDifference BlockMedians'
    )
    for view, interval, arm in sorted(spans):
        if arm == 'nativePager':
            left = spans[view, interval, arm]
            right = spans[view, interval, 'rustPager']
            row(
                n,
                view,
                interval,
                *summary(list(left.values())),
                *summary(list(right.values())),
                *pair_metrics(left, right),
            )
    print('\n## Individual trusted actions and mode totals (ms)\n')
    table('N Arm Input Samples Median P95 Worst Queue95 Gap95 WorstGap')
    for (arm, label), samples in sorted(intervals.items()):
        row(
            n,
            arm,
            label,
            len(samples),
            *summary([e['elapsed'] for e in samples]),
            summary([e['queue'] for e in samples])[1],
            *summary([e['worst'] for e in samples])[1:],
        )
    print('\n## Completed drawer requests, per-action p95 (ms)\n')
    table('N Arm Input Samples Requests Bytes Wall Covered Account MainOrProfile Outside AfterLast')
    for (arm, label), batches in sorted(costs.items()):
        row(
            n,
            arm,
            label,
            len(batches),
            sum(b['requests'] for b in batches),
            sum(b['bytes'] for b in batches),
            *(
                summary([b[k] for b in batches])[1]
                for k in ('elapsed', 'covered', 'account', 'control', 'outside', 'after')
            ),
        )
    print('\n## Difference counts across the same complete walks\n')
    table('N Block PairedFields RepeatFieldsJS RepeatFieldsRust ReturnFieldsJS ReturnFieldsRust')
    all_changes = [sum(c.values()) for _, (_, c) in sorted(repeats(profiles).items())]
    total = 0
    for check in checks:
        pair = sorted((p for p in profiles if p['block'] == check['block']), key=lambda p: p['measured'])
        back = [sum(returns_after_selection(p)[1].values()) for p in pair]
        length = len(check['differences'])
        total += length
        row(n, check['block'], length, '—', '—', *back)
    row(n, 'all', total, *all_changes, '—', '—')
    return total + sum(all_changes)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('runs', nargs='+', type=Path)
    parser.add_argument(
        '--pilot', action='store_true', help='admit smaller or ordered complete route-timed profiles'
    )
    parser.add_argument('--strict', action='store_true', help='also fail on any paired or repeat difference')
    args = parser.parse_args()
    differences = sum(report(path, args.pilot) for path in args.runs)
    if differences and args.strict:
        raise SystemExit('Recorded paired or repeated differences')
