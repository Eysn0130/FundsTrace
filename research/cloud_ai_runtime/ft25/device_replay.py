"""Cross-check the portable simulator over stdin. Synthetic data only.

Never collect hardware, load a model, start a server or trust a file name
as evidence of binary identity. Compare the sealed offline device build.
"""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import release_readback as release
from rebuild import check, file, sha

BASE = Path(__file__).resolve().parent.parent
FIXTURE = 'ac2fab32ce77c0a7816372986963cd0f8f9df2d56ccb8154770c2ffc795cc26b'
MIB = 1 << 20
NO_DISPATCH = dict(simulation_only=True, hardware_qualified=False, dispatch_allowed=False)
BUDGET = {0: 0, 4: 1600, 8: 2400, 16: 3600, 24: 5200, 33: 8050}
MATRIX = [
    ('CPU only', 0, 0, 0), ('GTX 10', 4, 6, 0), ('GTX 16', 4, 6, 6),
    ('RTX 20', 6, 10, 10), ('RTX 3050', 4, 6, 6), ('RTX 3050', 6, 10, 10),
    ('RTX 3050 Ti', 4, 6, 6), ('RTX 3060', 6, 10, 10),
    ('RTX 3070', 8, 10, 10), ('RTX 3070 Ti', 8, 10, 10),
    ('RTX 3080', 8, 10, 10), ('RTX 3080', 16, 10, 10), ('RTX 3080 Ti', 16, 10, 10),
]


def wire(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()


def require(actual, expected):
    check(type(actual) is dict and all(k in actual and wire(actual[k]) == wire(v)
          for k, v in expected.items()), 'policy or type mismatch')


def matrix(doc):
    rows = [dict(label=name, capacity_gib=gb, simulated_completions=dict(
        cpu=10, vulkan=n, cuda124=n, cuda135=m)) for name, gb, n, m in MATRIX]
    expected = dict(**NO_DISPATCH, rows=rows, profile_offers=624, profile_denials=188,
                    profile_completions=436, negative_controls=5324, pre_input_retries=306,
                    stale_replies_ignored=306)
    check(wire(doc) == wire(expected), 'matrix changed')
    return expected


def scenario(backend='vulkan', layers=8, slots=1, lane='chat'):
    data = (BASE/'laptop.json').read_bytes()
    check(sha(data) == FIXTURE, 'changed policy vector')
    v = json.loads(data)
    v.update(ram_mib=16384, slots=slots, available_mib=13568, commit_free_mib=10240,
             logical_context=16384 if lane == 'review' else 32768)
    # Exactly 2,400 MiB after both reservations and existing display use.
    v['devices'][0].update(local_budget_mib=3440, backend_free_mib=3184, driver_free_mib=3184)
    owner = dict(session=12, case=13, grant=14, epoch=15, revision=16, edition=17, canvas=0)
    plan = dict(backend=backend, layers=layers)
    start = dict(view=v, owner=owner, at_ms=10)
    events = []
    for step, at in [('first_input', 20), ('reply', 30)]:
        claim = dict(measured=dict(deepcopy(start), at_ms=at), actual=dict(plan),
                     devices=[] if layers == 0 else [1], physical_context_per_slot=32768,
                     charged=dict(resident=0, committed=0, local=0))
        events.append(dict(event='sample', stage=step, attempt=1, claim=claim))
    events.append(dict(event='reap', at_ms=40, attempt=1, owner=dict(owner),
                       stopped=True, released=True))
    return dict(simulation_only=True, version=1, plan=plan, initial=start, lane=lane,
                until_ms=100, events=events)


def caps(layers, slots):
    extra = 1536*(slots-1)
    return dict(resident=(11520+extra)*MIB, committed=(8192+extra)*MIB,
                local=((BUDGET[layers]+extra)*MIB if layers else 0))


def examples():
    for backend, layers, sm, driver in [('cuda124', 8, 61, 55178), ('cuda135', 8, 75, 58000)]:
        s = scenario(backend, layers)
        for item in views(s):
            item['devices'][0].update(sm=sm, driver=driver)
        yield backend+'_floor', s, 'complete'
        for field, bad in [('driver', driver-1), ('sm', sm-1), (backend+'_image', False)]:
            t = deepcopy(s)
            t['initial']['view']['devices'][0][field] = bad
            yield backend+'_'+field, t, 'unavailable'
    for slots, lane, layers in [(1, 'chat', 4), (1, 'review', 8), (2, 'review', 24),
                                (2, 'chat', 33), (2, 'review', 0)]:
        s = scenario('cpu' if not layers else 'vulkan', layers, slots, lane)
        for v in views(s):
            v.update(ram_mib=24576, available_mib=13568+1536*(slots-1),
                     commit_free_mib=10240+1536*(slots-1))
            v['devices'][0].update(dedicated_mib=16384, backend_free_mib=14200,
                                   local_budget_mib=14200, driver_free_mib=14000)
            if not layers:
                v['devices'] = []
        yield 'layers_'+str(layers), s, 'complete'
        for key in ('available_mib', 'commit_free_mib'):
            t = deepcopy(s)
            t['initial']['view'][key] -= 1
            yield 'layers_'+str(layers)+'_'+key, t, 'unavailable'
    for key in ('local_budget_mib', 'driver_free_mib', 'backend_free_mib'):
        s = scenario()
        s['initial']['view']['devices'][0][key] -= 1
        yield 'low_'+key, s, 'unavailable'
    for k, val in [('discrete', False), ('on_ac', False), ('throttle', True),
                   ('temp_c', 82), ('watts', 75), ('pending_mib', 17)]:
        s = scenario()
        s['initial']['view']['devices'][0][k] = val
        yield k, s, 'unavailable'
    for k in ('vendor', 'device', 'luid', 'node_mask'):
        s = scenario()
        s['initial']['view']['devices'][0]['runtime'][k] += 1
        yield 'identity_'+k, s, 'unavailable'
    s = scenario()
    s['initial']['view']['devices'][0]['shared_mib'] = 8192
    yield 'shared', s, 'invalid_trace'
    s = scenario()
    s['initial']['view']['devices'] *= 2
    yield 'repeated', s, 'ambiguous'
    s = scenario()
    for v in views(s):
        v['chassis'] = 'desktop'
    yield 'desktop', s, 'complete'
    t = deepcopy(s)
    t['events'][1]['claim']['measured']['view']['chassis'] = 'laptop'
    yield 'chassis_swap', t, 'profile_changed'
    for left in (1, 0):
        s = scenario()
        for point in s['events'][:2]:
            claim = point['claim']
            claim['charged'] = {k: b-left for k, b in caps(8, 1).items()}
            v = claim['measured']['view']
            v.update(available_mib=2048+left, commit_free_mib=2048+left)
            v['devices'][0].update(driver_free_mib=784+left, backend_free_mib=784+left,
                                   local_used_mib=2656, local_budget_mib=3440+left)
        yield 'remaining_'+str(left), s, 'complete'
        for key in ('resident', 'committed', 'local'):
            t = deepcopy(s)
            t['events'][1]['claim']['charged'][key] += 1 if not left else -MIB
            expected = ('device_pressure' if key == 'local' else 'host_pressure') if left else 'allocation_exceeded'
            yield 'remaining_'+str(left)+'_'+key, t, expected
    for field in ('grant', 'revision', 'case', 'edition', 'epoch', 'session'):
        s = scenario()
        s['events'][1]['claim']['measured']['owner'][field] += 1
        yield field, s, 'binding_changed'
    for field, bad in [('devices', [0]), ('physical_context_per_slot', 16384),
                       ('actual', dict(backend='cpu', layers=0))]:
        s = scenario(lane='review')
        s['events'][1]['claim'][field] = bad
        yield field, s, 'retune'
    for reason in ('cancel', 'pressure', 'interrupted', 'out_of_memory'):
        s = scenario()
        s['events'][1] = dict(event='fault', at_ms=30, reason=reason, attempt=1)
        yield reason, s, 'worker_fault'
    s = scenario()
    s['until_ms'] = 40
    yield 'cleanup_deadline', s, 'timeout'


def views(s):
    return [s['initial']['view'], *[p['claim']['measured']['view'] for p in s['events'][:2]]]


def verify(trace, wanted, value, status):
    early = wanted in {'unavailable', 'invalid_trace', 'ambiguous'}
    check(type(status) is int and status == (2 if early else 0), 'simulator exit')
    require(value, dict(**NO_DISPATCH, simulation_complete=wanted == 'complete'))
    if early:
        require(value, {'denied': wanted})
        return
    view = trace['initial']['view']
    plan = trace['plan']
    require(value, dict(plan=plan, slots=view['slots'], logical_context=view['logical_context'],
                        physical_context_per_slot=32768, kv_floor_mib=1024*view['slots'],
                        caps_bytes=caps(plan['layers'], view['slots']), attempts=1, exposed=True,
                        cleanup_observed=True, remaining_ms=trace['until_ms']-40, stale_callbacks=0,
                        first_denial=None if wanted == 'complete' else wanted))
    if wanted == 'worker_fault':
        require(value, dict(first_fault=trace['events'][1]['reason']))
    if wanted == 'complete':
        require(value, dict(state='complete', latest_denial=None, first_fault=None))


def recoveries():
    # A second schedule. A matching CPU response may complete only the first row.
    base = scenario()
    gpu, cpu = base['events'], scenario('cpu', 0)['events']
    for event in cpu:
        event['attempt'] = 2
    stale = deepcopy(gpu[1])
    stale['claim']['measured']['at_ms'] = 25
    fault = dict(event='fault', attempt=1, at_ms=12, reason='health')
    close = dict(gpu[2], at_ms=14)
    retry = dict(event='retry_cpu', fresh=dict(deepcopy(base['initial']), at_ms=16))
    full = [fault, close, retry, cpu[0], stale, *cpu[1:]]
    want = dict(**NO_DISPATCH, first_denial='worker_fault', first_fault='health', latest_denial='worker_fault',
                exposed=True, attempts=2, stale_callbacks=1, cleanup_observed=True, remaining_ms=60,
                state='complete', simulation_complete=True, plan=dict(backend='cpu', layers=0),
                caps_bytes=caps(0, 1), logical_context=32768, physical_context_per_slot=32768,
                kv_floor_mib=1024, slots=1)
    yield 'health', dict(base, events=full), want
    yield 'late', dict(base, events=full, until_ms=30), dict(
        want, state='reaped', remaining_ms=0, latest_denial='timeout', simulation_complete=False)
    lost = deepcopy(full)
    lost[-1]['owner']['epoch'] += 1
    yield 'withdrawn', dict(base, events=lost), dict(
        want, state='blocked', latest_denial='revoked', simulation_complete=False)
    denied = dict(want, exposed=False, attempts=1, stale_callbacks=0, remaining_ms=84,
                  state='blocked', simulation_complete=False, plan=base['plan'], caps_bytes=caps(8, 1))
    for field in ('grant', 'commit_free_mib'):
        changed = deepcopy(retry)
        group = 'owner' if field == 'grant' else 'view'
        changed['fresh'][group][field] = 1
        yield field, dict(base, events=[fault, close, changed]), dict(
            denied, latest_denial='cpu_not_revalidated')
    for reason in ('out_of_memory', 'cancel'):
        yield reason, dict(base, events=[dict(fault, reason=reason), close, retry]), dict(
            denied, first_fault=reason, latest_denial='retry_denied')
    after_input = [gpu[0], dict(fault, at_ms=21), dict(close, at_ms=22),
                   dict(retry, fresh=dict(retry['fresh'], at_ms=23))]
    yield 'after_input', dict(base, events=after_input), dict(
        denied, exposed=True, latest_denial='retry_denied', remaining_ms=77)


def fixtures():
    items = list(examples())
    check(len(set(k for k, _, _ in items)) == len(items), 'duplicate control')
    return items


def run(root, label, version, receipt, expected):
    proof = release.verify('device', version, receipt.read_bytes(), expected, (root, label))
    target = root/'ft25/device-target-1/release'/proof['program']
    identity = proof['identity']['sha256']

    def execute(payload, *args):
        check(file(target) == identity, 'unexpected executable')
        result = subprocess.run([target, *args], input=payload, capture_output=True,
                                env={}, timeout=30)
        check(not result.stderr and len(result.stdout) < 32768, 'unexpected diagnostics')
        obj = json.loads(result.stdout)
        check(json.dumps(obj, allow_nan=False, separators=(',', ':')).encode()+b'\n' ==
              result.stdout, 'unrecognized output')
        return result.returncode, obj

    status, grid = execute(b'', '--matrix')
    check(status == 0, 'coverage matrix')
    summary = matrix(grid)
    trials = fixtures()
    results = []
    for key, trace, want in trials:
        status, value = execute(wire(trace))
        try:
            verify(trace, want, value, status)
        except ValueError:
            raise ValueError('different policy observation at '+key) from None
        results.append([key, sha(wire(trace)), status, sha(wire(value))])
    second = list(recoveries())
    follow = []
    for key, trace, want in second:
        status, value = execute(wire(trace))
        check(status == 0 and wire(value) == wire(want), 'different recovery observation at '+key)
        follow.append([key, sha(wire(trace)), status, sha(wire(value))])
    check(file(target) == identity, 'executable changed during simulated replay')
    return dict(format='ft25-policy-observation/1', **NO_DISPATCH,
                build=expected, source=version, executable=identity, runner=file(Path(__file__).resolve()),
                template=FIXTURE, schedule=sha(wire(trials)), simulated_grid=summary,
                recovery=dict(offers=len(second), schedule=sha(wire(second)),
                              completions=sum(w['simulation_complete'] for _, _, w in second),
                              observations_sha256=sha(wire(follow))),
                standard_input=dict(total=len(trials), matched=dict(Counter(w for _, _, w in trials)),
                                    observations_sha256=sha(wire(results))))


if __name__ == '__main__':
    root, label, version, receipt, expected = sys.argv[1:]
    print(json.dumps(run(Path(root), label, version, Path(receipt), expected), sort_keys=True, indent=2))
