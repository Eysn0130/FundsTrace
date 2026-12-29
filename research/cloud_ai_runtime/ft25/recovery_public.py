"""Read closed M22 interruption checks. No identifiers, free-form error text or throughput claims."""
from collections import Counter
from pathlib import Path
import sys

from qwen_profiles import ARCHIVE, M22, P, SUPERVISOR, closed, digest, same, select
from lookup_readback import PROFILE
from panel_public import worker_profile
from test_intake_spec import RANKS, VECTORS
from worker import EMBED, FIRST, check, decode, encode, sha
from driver import binding, scope
import resilience_report

OLD = '95fcf9a48da6790101acbdda687f3309d2f620412b29cdf17883d2705525a202'
BOUNDARY = '96ee61112ddceb1762feec0068afd19c15cd98bfde3a0636cdef88beacabd7cf'
COST = ('verify_ms', 'load_ms', 'peak_kib')
FIELDS = ('id', 'status', 'expected')
SUITES = ('lifetime', 'circuit', 'faults')
LIMITS = ('pair', 'lookup', 'chat', 'review')


def fixed(file, sha256):
    raw = (P/'evidence'/file).read_bytes()
    check(sha(raw) == sha256, 'previous report')
    return decode(raw)


def match(values, reference):
    check(same(values, reference), 'different status, worker or field')


def observe_worker(w, expected):
    match({k: w[k] for k in expected}, expected)
    check(type(w['pid']) is int and w['pid'] > 1 and type(w['birth']) is str
          and w['birth'].isdigit() and int(w['birth']) > 0, 'missing worker')
    return dict(**expected, **select(w, COST))


def summary(row, mode):
    f = row['footprint']
    match([f['binary'], f['mode']], [SUPERVISOR, mode])
    return dict(mode=mode, **select(f, ('samples', 'sampled_rss_kib')))


def lifetime(rows, base):
    a, b, tail = rows
    phases = []
    for event, phase, count in ((a, 'loading', 2), (b, 'inference', 4)):
        slots = event['workers']
        desc = [v[k] for v in slots for k in ('adapter', 'pid') if v[k] is not None]
        children = event['subreaped']
        match(sorted(v['role'] for v in slots), sorted(FIRST))
        check(event['phase'] == phase and len(set(desc)) == len(children) == len(desc) == count
              and all(type(n) is int and n > 1 for n in desc)
              and all(type(code) is int for _, code in children), 'unowned child')
        match(sorted(v[0] for v in children), sorted(desc))
        phases.append(dict(phase=phase, collected=len(children), **select(event, ('elapsed_ms',))))
    previous = base[-1]
    match([tail['restart'], tail['input'], tail['scope'], tail['outputs']],
          [True, previous['input'], binding(scope(1)), previous['outputs']])
    match(sorted(x['role'] for x in tail['workers']), sorted(FIRST))
    return dict(phases=phases, restart=summary(tail, 'paired'), request=digest(tail['input']),
                responses={k: digest(tail['outputs'][k]) for k in FIRST}, prior_bytes_equal=True)


def failed(event, ticket, statuses):
    check(event['status'] in statuses and same(event['id'], ticket) and 'legs' not in event
          and same(event.get('completed_legs', 0), 0), 'unexpected result or exposed partial')
    row = dict(status=event['status'])
    if 'elapsed_ms' in event:
        row.update(**select(event, ('elapsed_ms',)))
    return row


def circuit(rows, base):
    check(len(rows) == 4, 'missing attempt')
    trials = []
    for i, (r, status, n) in enumerate(zip(rows[:-1], ('worker_failed', 'worker_failed', 'circuit_open'),
                                              (2, 4, 4), strict=True), 1):
        match(r['starts'], n)
        trials.append(dict(**failed(r['outcome'], i, [status]), starts=n))
    current = rows[-1]
    match(current['role'], EMBED)
    return dict(attempts=trials, recovery=summary(current, 'paired'),
                worker=observe_worker(current['worker'], PROFILE), response=digest(current['response']),
                prior_bytes_equal=current['response'] == base[-1]['response'])


def faults(rows, base):
    check(len(rows) == len(base) == 31, 'fault observations')
    current = [v for v in rows if 'id' in v]
    original = [v for v in base if 'id' in v]
    check(len(current) == len(original) == 27, 'fault denominator')
    events, rotation = [], []
    for e, old in zip(current, original, strict=True):
        fields = {k: old[k] for k in FIELDS}
        match({k: e[k] for k in FIELDS}, fields)
        n = e['id']
        check(e['status'] == e['expected'], 'outcome')
        generations = e['generations']
        check(all(type(i) is int and i > 0 for i in generations)
              and len(set(generations)) == len(generations) == len(old['generations']),
              'missing role or unexpected reply')
        if n in (18, 19, 20, 21):
            rotation.append(n)
        done = e['completed_legs']
        if done is not None:
            check(type(done) is int and 0 <= done < 2 and not generations, 'partial exposure')
        times = {k: None if e[k] is None else select(e, (k,))[k] for k in ('queue_ms', 'elapsed_ms')}
        if generations:
            check(e['status'] == 'ok' and times['queue_ms'] <= times['elapsed_ms'], 'job timing')
        else:
            check(e['status'] != 'ok', 'no worker')
        events.append(dict(job=n, status=e['status'], generations=generations, completed_legs=done, **times))
    drop, order, preempt, terminal = [v for v in rows if 'id' not in v]
    match(drop['duplicate'], dict(ack='submit', ok=False, reason='duplicate'))
    match(order, dict(rotation=[18, 20, 19, 21]))
    match(rotation, order['rotation'])
    end = terminal['status']
    match([end['active'], end['held'], end['reserve_mib'], [w['role'] for w in end['workers']]],
          [None, False, 0, [EMBED]])
    check(events[-1]['queue_ms'] >= 19000, 'grace bypass')
    return dict(summary=summary(terminal, 'paired'), events=events, rotation=rotation,
                starts=select(end, ('starts',))['starts'], duplicate_denied=True,
                counts=dict(Counter(e['status'] for e in events)), **select(preempt, ('interactive_wait_ms',)))


def limits(lane, rows, base):
    out = dict(lane=lane, summary=summary(rows[-1], 'serial2'))
    if lane == 'pair':
        a, b, candidate, _ = rows
        seen = set()
        trials = []
        for v, role, old in zip((a, b), FIRST, base['limits_pair']['rows'][:2], strict=True):
            expected = dict(**worker_profile(role, 2), role=role, slots=1, archive=ARCHIVE)
            w = observe_worker(v['worker'], expected)
            check(v['role'] == role and v['status'] in (400, 413, 500)
                  and v['request'] == old['request'], 'oversize pair')
            seen.add((v['worker']['pid'], v['worker']['birth']))
            trials.append(dict(worker=w, http=v['status'], request=digest(v['request']),
                               response=digest(v['response']), prior_bytes_equal=v['response'] == old['response']))
        check(len(seen) == 2, 'same worker')
        out.update(direct=trials, refusal=failed(candidate['outcome'], 1, ['contract_refused', 'over_budget']))
    elif lane == 'lookup':
        check(len(rows) == 6, 'lookup limits')
        batches = []
        for n, e in zip((1, 2, 6), rows[:3], strict=True):
            match(e['batch'], n)
            tokens = [20, 19, 19, 28, 26, 26]
            match(e['tokens'], [tokens[i:i+n] for i in range(0, 6, n)])
            check(len(e['ranks']) == 3, 'missing query')
            for index, rivals in enumerate(e['ranks']):
                match(sorted(rivals), [0, 1, 2])
                match(rivals[0], index)
            ranks = sha(encode(e['ranks']).encode())
            batches.append(dict(batch=n, ranks=ranks, tokens=e['tokens'], vectors=digest(e['sha']),
                                prior_vectors_equal=e['sha'] == VECTORS, prior_ranks_equal=ranks == RANKS))
        out.update(batches=batches, refusals=[failed(e, i, ['over_budget'])
                                             for i, e in enumerate(rows[3:5], 11)])
    else:
        check(lane in ('chat', 'review') and len(rows) == (3 if lane == 'chat' else 2), 'text limits')
        out.update(refusal=failed(rows[0], 1, ['over_budget']))
        if lane == 'chat':
            count = rows[1]['provisional']
            check(type(count) is int and count > 0, 'cancellation too early')
            out.update(interrupted=failed(rows[1]['interrupted'], 2, ['stale']), provisional=count)
    return out


def publish(dev):
    base = fixed('resilience.json', OLD)
    previous = fixed('limits.json', BOUNDARY)
    old = resilience_report.report(dev, '_m22')
    match(old['summary']['binary'], SUPERVISOR)
    suites = {}
    for program, inspect in zip(SUITES, (lifetime, circuit, faults), strict=True):
        rows, meta = closed(dev, program+'_m22', program, [])
        match(rows, old[program]['rows'])
        suites[program] = dict(**meta, **inspect(rows, base[program]['rows']))
    for lane in LIMITS:
        key = 'limits_'+lane
        rows, meta = closed(dev, key+'_m22', 'limits', [lane])
        suites[key] = dict(**meta, **limits(lane, rows, previous))
    check(len({v['archive'] for v in suites.values()}) == 7, 'duplicate trial')
    return dict(schema='ft25-recovery/1', source=M22, binary=SUPERVISOR, prior=OLD,
                earlier_limits=BOUNDARY, suites=suites, performance_credit=False,
                measured_financial_write=None, recorded_adoptions=0)


if __name__ == '__main__':
    print(encode(publish(Path(sys.argv[1]))))
