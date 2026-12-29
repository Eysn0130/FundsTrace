"""Verify a closed V7 capture offline and strip local process and clock identities."""
from pathlib import Path

import intake_box as box
import intake_spec as spec
import lookup_readback as prior
from lookup_v6 import INFO, RUNTIME, SUPERVISOR
from driver import CAP, binding
from vector_public import METER, SERVER, digest, select
from worker import EMBED, check, decode, encode, sha

M53 = 'a41629d72f1cb676c07cb4344e80d2dfec427aab'
M62 = '22840285be1abfecc1978475a6a99b7f809a5b2d'
M65 = '7bedf6e36f7051146fe3e671551367242c12b5f6'
SCHEMA = 'ft25-intake/1'
MS = 1000000
ROWS = ('ticket', 'submission', 'issued_ns', 'submitted_ns', 'budget_ms', 'received_ns',
        'finished_ns', 'response')
COST = ('queue_ms', 'elapsed_ms', 'native_ms', 'preflight_ms', 'peak_kib', 'response_bytes')
AMOUNTS = ('low', 'high', 'max', 'oom', 'oom_kill')


def match(actual, expected):
    check(prior.same(actual, expected), 'unexpected value or type')


def positive(v):
    check(type(v) is int and 0 < v < 1 << 64, 'missing integer')
    return v


def code(revision, approved):
    fixed = {p: prior.M22 for p in ('stage.py', 'worker.py', 'driver.py', 'meter.py', 'workloads.py')}
    fixed.update({'ft25/lookup_v6.py': M53, 'ft25/intake_spec.py': M62,
                  'ft25/intake_box.py': M65, 'ft25/intake_live.py': M65})
    versions = {Path(f).name: prior.artifact(revision, f) for f in fixed}
    for f, ref in fixed.items():
        check(versions[Path(f).name] == prior.artifact(ref, f) ==
              sha((spec.BASE/f).read_bytes()), 'producer drift')
    return {**versions, 'ft-lab': SUPERVISOR, 'ft25-intake': digest(approved)}


def worker(cold, mode, approved):
    identity, raw, profile = cold['hello'], cold['worker'], cold['info']
    match(identity, dict(schema=SCHEMA, mode=mode, controller=approved,
                         boot=digest(identity['boot']), worker=digest(identity['worker'])))
    match({k: profile[k] for k in prior.PROFILE}, prior.PROFILE)
    pids = [positive(v) for v in (raw['supervisor'], raw['adapter'], profile['pid'])]
    check(min(pids) > 1 and len(set(pids)) == 3 and type(profile['birth']) is str
          and profile['birth'].isascii() and profile['birth'].isdigit()
          and 0 < int(profile['birth']) < 1 << 64, 'worker identity')
    match(raw, dict(supervisor=pids[0], adapter=pids[1], generation=1, info={k: profile[k] for k in INFO}))
    return select(profile, prior.WORKER)


def grants(rows, hello, origin):
    source = spec.digest(decode(spec.request())['input'][:3])
    result, keys = [], {}
    for r in rows[1:]:
        permission = spec.digest([SCHEMA, hello['controller'], hello['boot'], hello['worker'],
                                  hello['mode'], SUPERVISOR, SERVER, EMBED, prior.MODEL,
                                  r['lane'], r['binding'], source, RUNTIME, spec.REQUEST, origin])
        scope = spec.owner(r['owner'])
        match(binding(scope), r['binding'])
        grant = dict(scope=scope, purpose='knowledge', source=source, runtime=RUNTIME, permission=permission)
        result.append(dict(ticket=r['ticket'], lane=r['lane'], binding=grant, request=spec.REQUEST))
        key = sha('|'.join(['knowledge', r['binding'], source, permission, RUNTIME]).encode())
        keys[r['ticket']] = key
    return spec.digest(result), keys


def counters(active, good, busy):
    left = 132-len(active)-good-busy
    check(left >= 0, 'overcounted')
    return dict(offered=132, waiting=left, in_flight=len(active), returned=good, busy=busy, withdrawn=0)


def reveal(row, offer, table):
    event = row['outcome']
    if event['status'] == 'busy':
        match(event, dict(status='busy'))
        match(row['verified'], None)
        check(offer['ticket'] != 0, 'unmeasured start')
        return None
    match(event, dict(status='ok', rust_dispatch=True, reuse=False, generation=1,
                      scope_digest=offer['binding'], epoch=spec.owner(offer['owner'])['epoch'],
                      input_digest=spec.REQUEST, request=spec.REQUEST, response=digest(event['response'])))
    v = row['verified']
    check(set(v) == {'lexical', 'vectors', 'citations', 'ranks', 'costs'}, 'readback fields')
    check(set(v['costs']) == {*COST, 'counts'}, 'cost fields')
    measurement = dict(response=event['response'], lexical=digest(v['lexical']),
                       vectors=digest(v['vectors']), ranks=v['ranks'], citations=v['citations'],
                       counts=v['costs']['counts'])
    # Export a bounded table of distinct returns, including any drift from the old observations.
    key = spec.digest(measurement)
    match(table.setdefault(key, measurement), measurement)
    return [list(table).index(key), *select(v['costs'], COST).values()]


def record(row, offer, ordinal, origin, issued, table):
    sent, got, done = [positive(row[k]) for k in ('submitted', 'received', 'finished')]
    end = origin+offer['budget_ms']*MS
    check(origin <= issued <= sent < got <= done < end, 'request outside lease')
    match(row['limit'], (end-sent)//MS)
    return [offer['ticket'], ordinal, issued-origin, sent-origin, row['limit'], got-origin, done-origin,
            reveal(row, offer, table)]


def project(events, name, approved):
    check(len(events) == 136 and name in spec.ORDERS, 'missing history')
    mode, order = name.split('_')
    schedule = spec.schedule(order)
    cold, burst = events[:2]
    final, closed = events[-2:]
    check(cold['kind'] == 'cold' and burst['kind'] == 'burst'
          and final['kind'] == 'final' and closed['kind'] == 'closed', 'phases')
    match(set(cold), {'kind', 'begin', 'submitted', 'limit', 'received', 'finished', 'hello',
                      'info', 'worker', 'outcome', 'verified'})
    match(set(burst), {'kind', 'origin', 'initial', 'schedule'})
    match(set(final), {'kind', 'counts', 'end'})
    stats = worker(cold, mode, approved)
    start, origin = positive(cold['begin']), positive(burst['origin'])
    table = {}
    records = [record(cold, schedule[0], 1, start, start, table)]
    check(origin >= cold['finished'], 'cold overlap')
    hello = cold['hello']
    seal, keys = grants(schedule, hello, origin)
    match(burst['schedule'], seal)
    window = mode == 'window'
    initial = [*range(1, 9), *range(129, 133)] if window else list(range(1, 133))
    active = {ticket: number for number, ticket in enumerate(initial, 2)}
    next_id = len(active)+2
    match(burst['initial'], counters(active, 0, 0))
    good = busy = 0
    for row in events[2:-2]:
        match(set(row), {'kind', 'permit', 'owner', 'submitted', 'limit', 'received', 'finished',
                         'outcome', 'verified', 'counts'})
        d = row['permit']
        i = positive(d['ticket'])
        check(row['kind'] == 'result' and i in active, 'orphan result')
        seq = active.pop(i)
        r = schedule[i]
        match(row['owner'], r['owner'])
        issued = positive(d['issue_ns'])
        deadline = origin+r['budget_ms']*MS
        token = spec.digest([SCHEMA, keys[i], hello['worker'], hello['boot'], spec.REQUEST,
                             i, seq, origin, deadline])
        match(d, dict(ticket=i, physical=seq, challenge=token, arrival_ns=origin,
                      issue_ns=issued, until_ns=deadline))
        data = record(row, r, seq, origin, issued, table)
        records.append(data)
        if data[-1] is None:
            busy += 1
        else:
            good += 1
        if window and i <= 120:
            check(data[-1] is not None and i+8 not in active, 'unearned index credit')
            active[i+8] = next_id
            next_id += 1
        match(row['counts'], counters(active, good, busy))
    check(not active and good+busy == 132 and next_id == 134, 'unfinished')
    match(final['counts'], counters({}, good, busy))
    ended = positive(final['end'])
    done = positive(closed['end'])
    check(origin+records[-1][6] <= ended < origin+CAP['index']*MS and done >= ended, 'late close')
    match(closed, dict(kind='closed', revoked=13, workers=0, starts=1, end=done))
    return dict(name=name, worker=stats, gap_ns=origin-cold['finished'], burst_ns=ended-origin,
                cleanup_ns=done-ended, revoked=13, starts=1, responses=list(table.values()), rows=records)


def private(root, name, revision, approved, boots):
    check(root.is_absolute() and root == root.resolve() and name in spec.ORDERS, 'location')
    base = root/'ft25'/('intake_'+name)
    def load(path):
        check(path == path.resolve() and path.is_file(), 'unexpected link')
        return path.read_bytes()
    stamp = decode(load(base/'stamp'))
    measured = load(base/'measurement')
    material = load(base.with_name(base.name+'.material'))
    meter = decode(load(base/'meter'))
    check(measured.endswith(b'\n') and material == (encode(box.material(name, approved))+'\n').encode(),
          'measurement boundary')
    match(stamp, dict(name=name, plan=box.CONTROL, checkout=revision, code=code(revision, approved),
                      material=sha(material), exit=0, pressure=stamp['pressure'],
                      measurement=sha(measured), meter=meter))
    events = list(map(decode, measured.splitlines()))
    arm = project(events, name, approved)
    boot = events[0]['hello']['boot']
    check(boot not in boots, 'repeated controller')
    boots.add(boot)
    return dict(**arm, archive=stamp['measurement'], material=stamp['material'],
                meter=select(meter, METER), pressure=select(stamp['pressure'], AMOUNTS))
