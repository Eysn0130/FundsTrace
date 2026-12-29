"""V7 public readback. Check coverage, leases, ordering, all rivals and costs before comparing."""
from collections import Counter
from pathlib import Path
import sys

import intake_observe as evidence
import intake_spec as spec
from intake_observe import (AMOUNTS, COST, MS, ROWS, SCHEMA, box, digest, match, positive,
                            prior, select, METER)
from test_intake_spec import PRIOR, RANKS, REPLY, VECTORS
from worker import EMBED, check, decode, encode, sha

APPROVED = '33bfaac845fa12709e4882b89a93a2589555d43dcc4b394d0e018d45da11013a'
BUILD = 'e03814f9cdff80501bdb2407352813b6c26a57b2841eea8fe8e2bbca41b7b017'
M64 = 'd1da9c4c51f65902b0e00567db9ec4c484190e49'
COUNTS = [20, 19, 19, 28, 26, 26]
FIELDS = ('response', 'lexical', 'vectors', 'ranks', 'citations', 'counts')
LANES = ('cold', 'lookup', 'index')


def baseline():
    """The supervisor and controller never see this archive or answer table."""
    raw = (spec.BASE/'evidence/mixed20.json').read_bytes()
    check(sha(raw) == PRIOR, 'reference changed')
    arms = decode(raw)
    check(len(arms) == 2, 'reference arms')
    for arm in arms:
        jobs = [r for r in arm['receipts'] if r['lane'] in ('index', 'lookup')]
        check(len(jobs) == 6, 'reference offers')
        for r in jobs:
            leg = r['legs'][EMBED]
            match([r['input'], r['vector_sha'], leg['response'], spec.digest(r['ranks']),
                   leg['input_counts'], [v[0] for v in r['ranks']]],
                  [spec.REQUEST, VECTORS, REPLY, RANKS, COUNTS, [0, 1, 2]])
    return dict(archive=PRIOR, vectors=VECTORS, response=REPLY, ranks=RANKS, counts=COUNTS,
                citations=[sha(t.encode()) for t in spec.DOCS], calls=12)


def provenance(revision, approved):
    raw = (spec.BASE/'evidence/ft25_intake_build.json').read_bytes()
    check(sha(raw) == BUILD and approved == APPROVED, 'build')
    state = decode(raw)
    match(state['candidate'], M64)
    match([x['sha256'] for x in state['clean_runs']], [approved]*2)
    plan = spec.commitment()
    match(sha((encode(plan)+'\n').encode()), box.CONTROL)
    return dict(schema=SCHEMA, revision=revision, candidate=M64, build=BUILD, plan=box.CONTROL,
                code=evidence.code(revision, approved), profile=prior.PROFILE,
                original=baseline(), request=spec.REQUEST, observer='ft25-intake-read/1')


def bounded(value, maximum):
    check(type(value) is int and 0 <= value <= maximum, 'out of range')
    return value


def unique(table):
    check(type(table) is list and 1 <= len(table) <= 133, 'missing native response')
    keys = {}
    for r in table:
        match(set(r), set(FIELDS))
        fp = digest(r['response'])
        digest(r['lexical'])
        digest(r['vectors'])
        check(len(r['ranks']) == len(r['citations']) == 3 and type(r['counts']) is list
              and len(r['counts']) == 6 and sum(map(positive, r['counts'])) <= 2048, 'inputs')
        for ranks, cited in zip(r['ranks'], r['citations'], strict=True):
            check(type(ranks) is list, 'missing rival')
            match(sorted(ranks), [0, 1, 2])
            match(cited, sha(spec.DOCS[ranks[0]].encode()))
        check(fp not in keys, 'repeated or conflicting response')
        keys[fp] = r


def accuracy(r, oracle):
    return dict(response=r['response'] == oracle['response'], vectors=r['vectors'] == oracle['vectors'],
                ranks=spec.digest(r['ranks']) == oracle['ranks'], counts=r['counts'] == oracle['counts'],
                citations=r['citations'] == oracle['citations'])


def times(row, origin_ms, serial, requested, table, used, sizes):
    ticket, number, issue, sent, budget, returned, finish, response = row
    limit = origin_ms*MS
    check(bounded(ticket, 132) == requested and positive(number) == serial, 'unknown submission')
    for value in (issue, sent, returned, finish):
        bounded(value, limit-1)
    check(issue <= sent < returned <= finish and positive(budget) == (limit-sent)//MS,
          'expired or altered budget')
    if response is None:
        check(ticket != 0, 'missing cold response')
        return None
    check(type(response) is list and len(response) == 1+len(COST), 'cost coverage')
    ref = bounded(response[0], len(table)-1)
    check(ref <= len(used), 'response order')
    used.add(ref)
    costs = select(dict(zip(COST, response[1:], strict=True)), COST)
    n = positive(costs['response_bytes'])
    check(sizes.setdefault(ref, n) == n and n <= 16 << 20, 'length')
    positive(costs['peak_kib'])
    q, e, native, prep = response[1:5]
    # M22 serializes queue and elapsed time in microseconds.
    check(0 < prep and native > 0 and q+prep+native <= e+.002
          and e <= budget and e <= (returned-sent)/MS+.002, 'non-nested clocks')
    return costs


def clocks(arm, cold, native):
    worker, meter, pressure = arm['worker'], arm['meter'], arm['pressure']
    for obj, fields in ((worker, prior.WORKER), (meter, METER), (pressure, AMOUNTS)):
        match(obj, select(obj, fields))
    for name in AMOUNTS:
        bounded(pressure[name], 2**53-1)
    match([meter['exit'], meter['survivors'], pressure['oom'], pressure['oom_kill'],
           arm['starts'], arm['revoked']], [0, 0, 0, 0, 1, 13])
    for key in ('samples', 'sampled_tree_kib', 'sampled_anon_kib', 'sampled_servers_kib'):
        positive(meter[key])
    bounded(meter['major_faults'], 2**53-1)
    positive(worker['peak_kib'])
    check(max(meter['sampled_anon_kib'], meter['sampled_servers_kib']) <= meter['sampled_tree_kib']
          and 0 < meter['cpu_s'] and worker['verify_ms'] > 0 and worker['load_ms'] > 0,
          'measurements')
    check(worker['verify_ms']+worker['load_ms']+cold['native_ms']+cold['preflight_ms']
          <= cold['elapsed_ms']+.002, 'overlapping load')
    gap = bounded(arm['gap_ns'], 900000*MS)
    burst = bounded(arm['burst_ns'], 600000*MS-1)
    cleanup = bounded(arm['cleanup_ns'], 900000*MS)
    total = (arm['rows'][0][6]+gap+burst+cleanup)/MS
    check(arm['rows'][-1][6] <= burst and native <= burst/MS+.002
          and total <= meter['arm_wall_ms']+.001, 'invalid serial wall time')


def validate_arm(arm, expected, oracle):
    match(set(arm), {'name', 'worker', 'gap_ns', 'burst_ns', 'cleanup_ns', 'revoked', 'starts',
                     'responses', 'rows', 'archive', 'material', 'meter', 'pressure'})
    match(arm['name'], expected)
    digest(arm['archive'])
    match(arm['material'], sha((encode(box.material(expected, APPROVED))+'\n').encode()))
    window = expected.startswith('window_')
    schedule = spec.schedule(expected.split('_')[1])
    table, rows = arm['responses'], arm['rows']
    unique(table)
    check(type(rows) is list and len(rows) == 133 and
          all(type(r) is list and len(r) == len(ROWS) for r in rows), 'coverage')
    # The first burst permits are emitted together by one present() call.
    first = [*range(1, 9), *range(129, 133)] if window else list(range(1, 133))
    by_id = sorted(rows, key=lambda r: positive(r[1]))
    match([r[1] for r in by_id], list(range(1, 134)))
    match([r[0] for r in by_id[:len(first)+1]], [0]+first)
    match([r[0] for r in rows[:1]], [0])
    check(by_id[0][2] == 0 and len(set(r[2] for r in by_id[1:len(first)+1])) == 1,
          'first issue time')
    check(all(a[3] <= b[3] for a, b in zip(by_id[1:], by_id[2:]))
          and by_id[len(first)][3] <= rows[1][5], 'initial submission order')
    active = {t: n for n, t in enumerate(first, 2)}
    active[0] = 1
    following = len(active)+1
    verified, used, sizes, last = {}, set(), {}, {}
    prior_done = native = 0
    for ordinal, row in enumerate(rows):
        i = bounded(row[0], 132)
        check(i in active and i not in verified, 'orphan or duplicate')
        spec_row = schedule[i]
        costs = times(row, spec_row['budget_ms'], active.pop(i), i, table, used, sizes)
        lane = spec_row['lane'] if i else 'cold'
        who = spec_row['owner']
        check(last.get(who, -1) < i, 'reordered owner')
        last[who] = i
        if i:
            check(prior_done <= row[5], 'overlapping callbacks')
            prior_done = row[6]
            if costs:
                native += costs['native_ms']+costs['preflight_ms']
        if window and 1 <= i <= 120:
            check(costs and following <= 133, 'busy cannot release a permit')
            child = by_id[following-1]
            check(child[0] == i+8 and child[0] not in active and ordinal+1 < len(rows) and
                  row[5] <= child[2] <= row[6] <= child[3] <= rows[ordinal+1][5], 'unearned permit')
            active[i+8] = following
            following += 1
        answer = None if costs is None else table[row[-1][0]]
        checks = None if answer is None else accuracy(answer, oracle)
        verified[i] = dict(lane=lane, owner=who, row=row, costs=costs, answer=answer,
                           matches=checks, correct=checks is not None and all(checks.values()))
    check(not active and len(verified) == 133 and following == 134
          and used == set(range(len(table))), 'unmatched output')
    clocks(arm, verified[0]['costs'], native)
    return verified


def distribution(values):
    xs = sorted(round(x, 6) for x in values)
    n = len(xs)
    return dict(n=n, p50=xs[(n-1)//2] if n else None,
                p95=xs[(19*n-1)//20] if n >= 20 else None,
                maximum=xs[-1] if xs else None)


def lane_summary(items, key):
    members = [item for item in items if item['lane'] == key]
    answered = [item for item in members if item['costs'] is not None]
    correct = [item for item in answered if item['correct']]
    def stage(steps):
        return distribution(steps(v['row'])/MS for v in members)
    def duration(values):
        return distribution(v['row'][6]/MS for v in values)
    def metric(name):
        return distribution(v['costs'][name] for v in answered)
    return dict(offered=len(members), delivered=len(answered), correct=len(correct),
                busy=len(members)-len(answered), timeouts=0,
                busy_accounted_ms=duration(v for v in members if v['costs'] is None),
                verified_correct_ms=duration(correct), all_delivered_ms=duration(answered),
                held_at_source_ms=stage(lambda r: r[3]), permit_wait_ms=stage(lambda r: r[2]),
                host_after_permit_ms=stage(lambda r: r[3]-r[2]),
                queue_ms=metric('queue_ms'), native_ms=metric('native_ms'),
                preflight_ms=metric('preflight_ms'),
                readback_ms=distribution((v['row'][6]-v['row'][5])/MS for v in answered),
                drift={k: sum(not v['matches'][k] for v in answered)
                       for k in ('response', 'vectors', 'ranks', 'counts', 'citations')})


def fair(items):
    # Simultaneous logical arrivals. Count intervening index completions at the host,
    # including while a producer holds the next offer. Do not treat a refusal as service.
    owners = range(1, 9)
    last = {i: 0 for i in owners}
    worst = {i: 0 for i in owners}
    seen, complete, right = Counter(), Counter(), Counter()
    count = 0
    for v in items:
        if v['lane'] != 'index':
            continue
        i = v['owner']
        seen[i] += 1
        if v['answer'] is not None:
            worst[i] = max(worst[i], count-last[i])
            count += 1
            complete[i] += 1
            right[i] += v['correct']
            last[i] = count
    check(all(seen[i] == 16 for i in owners), 'owner coverage')
    for i in owners:
        if complete[i] < 16:
            worst[i] = max(worst[i], count-last[i])
    scores = [complete[i] for i in owners]
    return dict(delivered=scores, correct=[right[i] for i in owners],
                intervening_max=[worst[i] for i in owners],
                jain=round(count*count/(8*sum(v*v for v in scores)), 6) if count else None)


def costs(group):
    items = [item for a, records in group for item in records.values()]
    wall_ms = sum(a['meter']['arm_wall_ms'] for a, v in group)
    cpu_s = sum(a['meter']['cpu_s'] for a, v in group)
    successful = sum(v['correct'] for v in items)
    delivered = [v for v in items if v['costs'] is not None]
    def total(key):
        return round(sum(v['costs'][key] for v in delivered), 6)
    return dict(offered=len(items), correct=successful, native_calls=len(delivered),
                input_tokens=sum(sum(v['answer']['counts']) for v in delivered),
                busy=len(items)-len(delivered), timeouts=0, launches=len(group),
                correct_per_wall_min=round(60000*successful/wall_ms, 6),
                wall_s_per_correct=round(wall_ms/(1000*successful), 6) if successful else None,
                cpu_s_per_correct=round(cpu_s/successful, 6) if successful else None,
                peak_tree_kib=max(a['meter']['sampled_tree_kib'] for a, v in group),
                max_events=sum(a['pressure']['max'] for a, v in group),
                wall_ms=round(wall_ms, 3), cpu_s=round(cpu_s, 6),
                native_ms=total('native_ms'), preflight_ms=total('preflight_ms'),
                verify_ms=round(sum(a['worker']['verify_ms'] for a, v in group), 6),
                load_ms=round(sum(a['worker']['load_ms'] for a, v in group), 6),
                cleanup_ms=round(sum(a['cleanup_ns'] for a, v in group)/MS, 6),
                lanes={k: lane_summary(items, k) for k in LANES})


def by_owner(records):
    mapping = {(v['owner'], (i-1)//8 if v['lane'] == 'index' else 0): v for i, v in records.items()}
    check(len(mapping) == 133, 'owner alias')
    return mapping


def changes(first, other):
    left, right = by_owner(first[1]), by_owner(other[1])
    check(left.keys() == right.keys(), 'identity')
    both = [k for k in left if left[k]['answer'] is not None and right[k]['answer'] is not None]
    different = {field: sum(left[k]['answer'][field] != right[k]['answer'][field] for k in both)
                 for field in FIELDS}
    return dict(first=first[0]['name'], other=other[0]['name'], matched=len(left),
                both_delivered=len(both), differences=different,
                lost_correct=sum(v['correct'] and not right[k]['correct'] for k, v in left.items()),
                gained_correct=sum(v['correct'] and not left[k]['correct'] for k, v in right.items()))


def summary(arms, oracle):
    check(type(arms) is list and len(arms) == len({arm['archive'] for arm in arms}) == 4, 'repeated arm')
    series = [(a, validate_arm(a, k, oracle)) for a, k in zip(arms, spec.ORDERS, strict=True)]
    comparisons = [changes(series[i], series[j]) for i, j in ((0, 1), (3, 2), (0, 3), (1, 2))]
    modes = {mode: costs([series[i], series[3-i]]) for i, mode in enumerate(('eager', 'window'))}
    positions = []
    for a, records in series:
        front = [records[i] for i in (0, 129, 130, 131, 132)]
        positions.append(dict(name=a['name'], fairness=fair(records.values()),
                              cold_then_lookup_ms=[round(v['row'][6]/MS, 6) if v['correct'] else None
                                                   for v in front],
                              busy_tickets=[i for i, v in records.items() if v['costs'] is None]))
    return dict(modes=modes, positions=positions, comparisons=comparisons,
                measured_financial_write=None, business_verification=None, recorded_adoptions=0)


def seal(arms, source):
    return dict(**source, row_fields=list(ROWS), response_fields=['answer_index', *COST],
                arms=arms, summary=summary(arms, source['original']))


def publish(root, revision, approved):
    source = provenance(revision, approved)
    boots = set()
    arms = [evidence.private(root, name, revision, approved, boots) for name in spec.ORDERS]
    return seal(arms, source)


def verify(data, revision, approved):
    record = decode(data)
    expected = seal(record['arms'], provenance(revision, approved))
    match(record, expected)
    match(data, (encode(record)+'\n').encode())
    return expected['summary']


if __name__ == '__main__':
    action, path, revision, approved, *expected = sys.argv[1:]
    if action == 'verify':
        raw = Path(path).read_bytes()
        match(expected, [sha(raw)])
        print(encode(verify(raw, revision, approved)))
    else:
        check(action == 'publish' and not expected, 'operation')
        print(encode(publish(Path(path), revision, approved)))
