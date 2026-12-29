"""V6 process receipt verifier. Publish synthetic inputs by digest and numerical costs only."""
from pathlib import Path
import re
import subprocess
import sys

import lookup_box as box
import lookup_v6 as runtime
from driver import scope, binding
from query_plan import DOCS, ORDERS, WITHDRAW, material, schedule, truth, seal, body
from score import dist
from vector_public import ARCHIVE, METER, PIN, PREFIX, SERVER, digest, select
from worker import EMBED, check, decode, encode, sha

MODEL = '06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439'
PARAMS = '4968ea33e0935f05d234b17e6e9f1beddd25c56d1e859cff42da0d613752264a'
FROZEN = 'b48080a7fb67517d2f6bbc12c2b4beb52a5cdac0'
M22 = '45d5ddae4a68d3425ce01b1b5a3a8c856db098af'
PROFILE = dict(role=EMBED, weight=MODEL, server=SERVER, build=PIN, archive=ARCHIVE,
               params=PARAMS, threads=4, context=8192, slots=1)
PRESSURE = ('low', 'high', 'max', 'oom', 'oom_kill')
WORKER = ('verify_ms', 'load_ms', 'peak_kib')
TIMINGS = ('elapsed_ms', 'queue_ms', 'ms')
COST = ('response_bytes', 'request_bytes', 'peak_kib', 'preflight_ms', 'remaining_ns')
GROUP = ('ms', 'readback_ms', 'remaining_ns', 'budget_ns')


def artifact(rev, f):
    check(re.fullmatch('[0-9a-f]{40}', rev), 'unbound commit')
    return sha(subprocess.check_output(['git', 'show', rev+':'+PREFIX+f]))


def producer(revision, approved):
    fixed = {k: artifact(M22, k) for k in box.SOURCES}
    fixed['query_plan.py'] = artifact(FROZEN, 'ft25/query_plan.py')
    names = list(box.SOURCES)+['ft25/'+k for k in ('query_plan.py', 'lookup_box.py', 'lookup_v6.py')]
    current = {Path(k).name: artifact(revision, k) for k in names}
    check(all(current[k] == v for k, v in fixed.items()), 'frozen inputs or adapter changed')
    current.update({'ft-lab': runtime.SUPERVISOR, 'ft25-batch': digest(approved)})
    return current


def same(actual, wanted):
    # Strict scalar types, including JSON booleans and nulls.
    if type(actual) is not type(wanted):
        return False
    if isinstance(wanted, list):
        return len(actual) == len(wanted) and all(same(x, y) for x, y in zip(actual, wanted, strict=True))
    if isinstance(wanted, dict):
        return actual.keys() == wanted.keys() and all(same(actual[k], v) for k, v in wanted.items())
    return actual == wanted


def proof_rows(proofs, inputs, offset):
    check(len(proofs) == len(inputs), 'response length')
    rows = []
    for i, (r, text) in enumerate(zip(proofs, inputs, strict=True)):
        count = r['tokens']
        check(type(count) is int and count > 0, 'invalid usage')
        expected = dict(ordinal=offset+i, input_sha256=sha(text.encode()),
                        vector_sha256=digest(r['vector_sha256']), tokens=count)
        check(same(r, expected), 'vector order or identity')
        rows.append(expected)
    check(sum(r['tokens'] for r in rows) <= 2048, 'over budget')
    return rows


def event(raw, resident, number, inputs, offset):
    job = raw['job']
    active = scope(1 if number == 1 else 2)
    req = sha(body(inputs).encode())
    check(same(job['worker'], resident) and job['status'] == 'ok' and job['reuse'] is False
          and job['rust_dispatch'] is True and job['input_digest'] == job['request'] == req
          and job['scope_digest'] == binding(active) and same(job['epoch'], active['epoch'])
          and same(job['generation'], 1) and same(job['id'], number), 'worker or dispatch')
    result = dict(sequence=number, request=req, response=digest(job['response']),
                  rows=proof_rows(raw['proofs'], inputs, offset))
    return dict(**result, **select(job, TIMINGS), **select(raw, COST))


def proof_of_lease(first, last, mode, groups, order, approved):
    resident = first['index']['job']['worker']
    check(same({k: resident[k] for k in PROFILE}, PROFILE), 'embedding profile')
    w = first['worker']
    pids = [w['supervisor'], w['adapter'], resident['pid']]
    check(all(type(x) is int and x > 1 for x in pids) and len(set(pids)) == 3 and
          same(w['generation'], 1) and same(w['info'], {k: resident[k] for k in runtime.INFO})
          and re.fullmatch('[0-9]+', resident['birth']), 'process identity')
    o = first['owner']
    b = o['binding']
    issued, expiry = (o[k] for k in ('issued', 'expires'))
    check(all(type(x) is int and x > 0 for x in (issued, expiry))
          and expiry-issued == 300*10**9, 'grant time')
    index = first['index']['job']['response']
    plan = [seal(groups[i-1]) for i in order]
    boot, worker = (digest(o[k]) for k in ('boot', 'worker'))
    origin = seal(DOCS)
    identity = binding(scope(2))
    issuance = seal([boot, index, plan])
    permission = seal([runtime.VERSION, mode, identity, origin, runtime.RUNTIME, boot, issuance,
                       index, binding(scope(1)), issued, expiry, worker, MODEL, 'lookup', runtime.SUPERVISOR,
                       approved, plan])
    expected = dict(scope=scope(2), purpose='knowledge', source=origin,
                    runtime=runtime.RUNTIME, permission=permission)
    grant_id = sha('|'.join(['knowledge', identity, origin, permission, runtime.RUNTIME]).encode())
    check(same(b, expected) and first['authority'] == grant_id and
          same(o, dict(binding=expected, issued=issued, expires=expiry, boot=boot,
                       worker=worker, issuance=issuance, role='lookup', source_index=index,
                       source_scope=binding(scope(1)), model=MODEL, supervisor=runtime.SUPERVISOR, binary=approved,
                       version=runtime.VERSION)), 'source or grant changed')
    state = last['state']
    active = dict(role=EMBED, pid=resident['pid'], generation=1, adapter=w['adapter'])
    steps = 75 if mode == 'single' else 25
    check(same(state['workers'], [active]) and same(state['starts'], 1) and state['active'] is None
          and last['host']['binary'] == runtime.SUPERVISOR and last['host']['mode'] == 'serial'
          and last['mode'] == mode and same(last['commands'], 3+25+steps+25+1), 'lifecycle')
    return resident


def private(root, name, approved, code):
    base = root/'ft25'/('lookup_'+name)
    stamp = decode((base/'stamp').read_bytes())
    manifest = (base.parent/(base.name+'.material')).read_bytes()
    payload = box.inputs(name, approved)
    data = (base/'measurement').read_bytes()
    check(data.endswith(b'\n') and manifest == (encode(payload)+'\n').encode()
          and stamp['material'] == sha(manifest) and stamp['measurement'] == sha(data)
          and stamp['name'] == name and stamp['plan'] == box.CONTROL and stamp['code'] == code
          and same(stamp['meter'], decode((base/'meter').read_bytes()))
          and same(stamp['exit'], 0), 'trial binding')
    rows = list(map(decode, data.splitlines()))
    check(len(rows) == 27, 'missing or extra observations')
    mode = payload['mode']
    groups = payload['groups']
    start, last = rows[0], rows[-1]
    w = proof_of_lease(start, last, mode, groups, payload['order'], approved)
    index = event(start['index'], w, 1, DOCS, 0)
    count = 1
    observations = []
    for ordinal, (row, i) in enumerate(zip(rows[1:-1], payload['order'], strict=True), 1):
        check(same(row['group'], i) and same(row['ordinal'], ordinal), 'moved observation')
        inputs = groups[i-1]
        parts = [inputs] if mode == 'packed' else [[v] for v in inputs]
        events = []
        for offset, (r, items) in enumerate(zip(row['requests'], parts, strict=True)):
            count += 1
            events.append(event(r, w, count, items, offset))
        observations.append(dict(group=i, requests=events, result=row['result'], **select(row, GROUP)))
    arm = dict(name=name, observations=stamp['measurement'], material=sha(manifest), groups=observations,
               index=index, launches=1, worker=select(w, WORKER), setup_ms=start['setup_ms'],
               process_ms=last['elapsed_ms'], meter=select(stamp['meter'], METER),
               pressure=select(stamp['pressure'], PRESSURE))
    validate_arm(arm, approved)
    return arm, stamp['checkout']


def validate_call(call, number, batch, offset, previous):
    expected = sha(body(batch).encode())
    check(set(call) == set(COST+TIMINGS+('sequence', 'request', 'response', 'rows'))
          and same(call['sequence'], number) and call['request'] == expected
          and digest(call['response']) and same(call['request_bytes'], len(body(batch).encode())),
          'wire binding')
    stats = select(call, COST+TIMINGS)
    check(0 < stats['ms'] and 0 < stats['preflight_ms'] and 0 < stats['peak_kib']
          and 0 < stats['response_bytes'] <= 256*1024
          and 0 < stats['remaining_ns'] < previous and type(stats['remaining_ns']) is int
          and stats['queue_ms']+stats['ms']+stats['preflight_ms'] <= stats['elapsed_ms']+.002
          and stats['elapsed_ms'] <= (previous-stats['remaining_ns'])/1e6+.002,
          'overlapping phases or deadline')
    proof_rows(call['rows'], batch, offset)
    return stats['remaining_ns']


def validate_result(result, group):
    if group == WITHDRAW:
        check(same(result, dict(released=False, citations=None, ranks=None, code='stale_owner')),
              'stale release or missing refusal')
        return
    check(set(result) == {'released', 'code', 'citations', 'ranks'} and result['released'] is True and
          result['code'] is None and len(result['ranks']) == len(result['citations']) == 3,
          'lost results')
    for order, cited in zip(result['ranks'], result['citations'], strict=True):
        check(isinstance(order, list) and same(sorted(order), [0, 1, 2]) and
              cited == sha(DOCS[order[0]].encode()), 'rank or readback drift')


def metrics(values, fields):
    check(same(values, select(values, fields)), 'unapproved metric')


def validate_arm(arm, approved):
    name = arm['name']
    info = box.inputs(name, approved)
    check(set(arm) == {'name', 'observations', 'material', 'groups', 'index', 'launches', 'worker',
                       'setup_ms', 'process_ms', 'meter', 'pressure'} and same(arm['launches'], 1)
          and arm['material'] == sha((encode(info)+'\n').encode()) and digest(arm['observations']),
          'arm identity')
    meter = arm['meter']
    metrics(meter, METER)
    metrics(arm['pressure'], PRESSURE)
    metrics(arm['worker'], WORKER)
    check(meter['samples'] > 0 and meter['cpu_s'] > 0 and meter['sampled_tree_kib'] > 0 and
          same(meter['exit'], 0) and same(meter['survivors'], 0)
          and arm['pressure']['oom'] == arm['pressure']['oom_kill'] == 0, 'isolation')
    setup = select(arm, ('setup_ms', 'process_ms'))
    remaining = validate_call(arm['index'], 1, DOCS, 0, 240*10**9)
    check(240000-remaining/1e6 <= setup['setup_ms'] <= 240000 and
          0 < arm['worker']['verify_ms']+arm['worker']['load_ms'] <= arm['index']['elapsed_ms'],
          'index accounting')
    check(len(arm['groups']) == WITHDRAW, 'partial arm')
    clock = setup['setup_ms']
    number = 1
    for entry, group in zip(arm['groups'], schedule(name), strict=True):
        check(same(entry['group'], group) and set(entry) == set(GROUP+('group', 'requests', 'result')),
              'group identity')
        timings = select(entry, GROUP)
        budget = timings['budget_ns']
        check(type(budget) is int and 0 < budget <= 240*10**9, 'deadline')
        inputs = info['groups'][group-1]
        batches = [inputs] if info['mode'] == 'packed' else [[v] for v in inputs]
        check(len(entry['requests']) == len(batches), 'missing or extra dispatch')
        previous = budget
        for offset, (t, batch) in enumerate(zip(entry['requests'], batches, strict=True)):
            number += 1
            previous = validate_call(t, number, batch, offset, previous)
        after = timings['remaining_ns']
        check(type(after) is int and 0 < after < previous and
              0 < timings['readback_ms'] <= (previous-after)/1e6
              and timings['ms'] == (budget-after)/1e6, 'late completion')
        clock += timings['ms']
        validate_result(entry['result'], group)
    check(clock <= setup['process_ms'] <= meter['arm_wall_ms']+.001, 'wall accounting')


def flatten(arm):
    return [arm['index']]+[call for group in arm['groups'] for call in group['requests']]


def rows(arm):
    return {e['group']: [row for t in e['requests'] for row in t['rows']] for e in arm['groups']}


def compare(a, b):
    left, right = rows(a), rows(b)
    check(left.keys() == right.keys() == set(range(1, WITHDRAW+1)), 'coverage')
    baseline = {r['group']: r['result'] for r in a['groups']}
    experiment = {r['group']: r['result'] for r in b['groups']}
    fields = ('input_sha256', 'tokens', 'vector_sha256')
    counts = {k: 0 for k in fields}
    for i in left:
        for x, y in zip(left[i], right[i], strict=True):
            for k in fields:
                counts[k] += int(x[k] == y[k])
    ranks = citations = 0
    for i in range(1, WITHDRAW):
        for k, v in zip(baseline[i]['ranks'], experiment[i]['ranks'], strict=True):
            ranks += int(k == v)
        for k, v in zip(baseline[i]['citations'], experiment[i]['citations'], strict=True):
            citations += int(k == v)
    return dict(left=a['name'], right=b['name'], rows_equal=counts,
                identical_source_rows=same(a['index']['rows'], b['index']['rows']),
                full_ranks_equal=ranks, citations_equal=citations,
                withdrawal_equal=same(baseline[WITHDRAW], experiment[WITHDRAW]))


def totals(arms):
    calls = [t for a in arms for t in flatten(a)]
    positives = [g for a in arms for g in a['groups'] if g['group'] != WITHDRAW]
    no = [g for a in arms for g in a['groups'] if g['group'] == WITHDRAW]
    expected = truth(material())
    correct = sum(good == observed for g in positives
                  for good, observed in zip(expected[g['group']-1], g['result']['citations'], strict=True))
    wall = sum(a['meter']['arm_wall_ms'] for a in arms)
    cpu = sum(a['meter']['cpu_s'] for a in arms)
    events = sum(g['ms'] for g in positives+no)
    setup = sum(a['setup_ms'] for a in arms)
    native = sum(t['ms'] for t in calls)
    queue = sum(t['queue_ms'] for t in calls)
    preflight = sum(t['preflight_ms'] for t in calls)
    load = sum(a['worker']['load_ms'] for a in arms)
    verify = sum(a['worker']['verify_ms'] for a in arms)
    reread = sum(g['readback_ms'] for g in positives+no)
    other = wall-native-queue-preflight-load-verify-reread
    check(other >= 0 and wall >= events+setup, 'time conservation')
    return dict(arms=len(arms), released=len(positives)*3, correct=correct, withheld=len(no)*3,
                launches=sum(a['launches'] for a in arms), calls=len(calls),
                input_tokens=sum(r['tokens'] for t in calls for r in t['rows']),
                peak_tree_kib=max(a['meter']['sampled_tree_kib'] for a in arms),
                maximum_events=sum(a['pressure']['max'] for a in arms),
                wall_ms=round(wall, 3), cpu_s=round(cpu, 6),
                group_ms=dist(g['ms'] for g in positives), groups=len(positives),
                setup_ms=round(setup, 3), positive_ms=round(sum(g['ms'] for g in positives), 3),
                withdrawn_ms=round(sum(g['ms'] for g in no), 3),
                outside_ms=round(wall-setup-events, 3), queue_ms=round(queue, 3),
                native_ms=round(native, 3), verify_ms=round(verify, 3), load_ms=round(load, 3),
                preflight_ms=round(preflight, 3), readback_ms=round(reread, 3),
                other_ms=round(other, 3), correct_per_wall_min=round(60000*correct/wall, 6),
                cpu_s_per_correct=round(cpu/correct, 6) if correct else None)


def summarize(arms):
    check([x['name'] for x in arms] == list(ORDERS) and
          len({x['observations'] for x in arms}) == 4, 'arm order or duplicates')
    table = {k: totals([arms[i], arms[3-i]]) for i, k in enumerate(('single', 'packed'))}
    comparisons = [compare(arms[i], arms[j]) for i, j in ((0, 1), (3, 2), (0, 3), (1, 2))]
    identical = all(r['identical_source_rows'] and all(n == 75 for n in r['rows_equal'].values())
                    and r['full_ranks_equal'] == r['citations_equal'] == 72
                    and r['withdrawal_equal'] for r in comparisons)
    correct = all(t['released'] == t['correct'] == 144 and t['withheld'] == 6 for t in table.values())
    return dict(modes=table, comparisons=comparisons, identical=identical, citations_exact=correct,
                measured_financial_write=None, adopted=False)


def public(root, revision, approved):
    root = root.resolve()
    pins = producer(revision, approved)
    check(pins == box.code(root/'target/release/ft-lab', root/'ft25/batch-target-1/release/ft25-batch'),
          'execution bytes')
    arms = []
    for name in ORDERS:
        arm, checkout = private(root, name, approved, pins)
        check(checkout == revision, 'changed capture revision')
        arms.append(arm)
    output = dict(version=runtime.VERSION, revision=revision, code=pins, profile=PROFILE,
                  control=box.CONTROL, arms=arms, summary=summarize(arms))
    verify(output, revision, approved)
    return output


def verify(output, revision, approved):
    check(set(output) == {'version', 'revision', 'code', 'profile', 'control', 'arms', 'summary'}
          and output['version'] == runtime.VERSION and output['revision'] == revision
          and output['code'] == producer(revision, approved) and output['control'] == box.CONTROL
          and same(output['profile'], PROFILE), 'revision or profile')
    arms = output['arms']
    for arm in arms:
        validate_arm(arm, approved)
    result = summarize(arms)
    check(same(result, output['summary']), 'changed statistics or comparison')
    return result


if __name__ == '__main__':
    action, location, revision, approved, *pin = sys.argv[1:]
    if action == 'verify':
        raw = Path(location).read_bytes()
        check(pin == [sha(raw)], 'receipt identity')
        print(encode(verify(decode(raw), revision, approved)))
    else:
        check(action == 'publish' and not pin, 'operation')
        print(encode(public(Path(location), revision, approved)))
