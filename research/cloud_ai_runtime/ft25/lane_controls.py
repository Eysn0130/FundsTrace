"""Private process control operator and pin-checked, aggregate-only public reader."""
from pathlib import Path
import os
import sys

import lane_panel as panel
import lane_fault as fault
import deadline_spec as prior
from lane_live import CAP, FIRST, NS, bound, hashed, seal
from lane_plan import check, digest, encode, plan
from score import SERVER, judge_profile
from lane_panel import METER, select
from worker import choice, decode, stage

EXPECTED = dict(lost_host=('host_lost',), withdraw=('withdrawn',), cancel=('cancelled',),
                worker_exit=('worker_exited', 'identity_lost'), expiry=('timeout',),
                old_grant=('old_generation',), reopen=('reopen',))
SCHEMA = 'ft25-first-queue-faults/1'


def setup(revision):
    return dict(schema=SCHEMA, candidate=panel.RELEASE, binary=panel.EXECUTABLE, launch=revision,
                receipt=panel.APPROVAL, source=panel.code(revision), request=prior.REQUEST,
                reference=prior.M79, deadline_ns=CAP, order=list(fault.ORDERS))


def plant(name, previous):
    return dict(action=name, profile=plan()['profiles'][fault.mode(name)],
                binary=panel.EXECUTABLE, previous=previous if name == 'reopen' else None)


def execute(root):
    panel.room(root)
    panel.verify(root, True)
    revision = panel.head()
    config = setup(revision)
    directory = root/'ft25/lanes_controls'
    check(directory.resolve() == directory and not directory.exists(), 'preserve')
    packet = prior.packet(root/'dev')
    prior.reference(root/'dev')
    directory.mkdir(mode=0o700)
    chain = control = panel.pin(config)
    previous = None
    for name in fault.ORDERS:
        data = dict(plant(name, previous), packet=packet)
        panel.capture(root, directory, name, data, revision, control, chain, fault=True)
        arm = panel.locked(directory, name, revision, control, chain)
        check(arm['material'] == panel.pin(data), 'not injected')
        chain = panel.pin(arm)
        trace = decode((directory/name/'measurement').read_bytes())
        check(trace['action'] == name and trace['reason'] in EXPECTED[name], 'wrong refusal')
        previous = trace['hello']['boot']
        print(name, chain, flush=True)
    check(setup(revision) == config, 'changed operator')


def profile(role, threads):
    return dict(role=role, build='b12548-f8caa5ea3', archive=stage.ARCHIVE, server=SERVER,
                weight=next(x['sha256'] for x in stage.manifest() if x['id'] == role),
                slots=1, context=8192, threads=threads, params=judge_profile(threads))


def roster(group, conf):
    check(set(group) == {str(k) for k in range(1+conf['copies'])}, 'missing worker')
    pids = set()
    result = []
    for i in range(len(group)):
        row = group[str(i)]
        original = profile(FIRST[int(i > 0)], conf['d3' if i else 'd1'])
        observed = row['worker']
        check(all(observed[k] == v for k, v in original.items()) and
              row['issued'].isdigit() and observed['birth'].isdigit() and
              all(type(p) is int and p > 1 for p in (observed['pid'], row['adapter'])), 'role')
        pids.update((observed['pid'], row['adapter']))
        result.append(dict(profile=original, process=seal(row),
                      **select(observed, ('verify_ms', 'load_ms', 'peak_kib'))))
    check(len(pids) == 2*len(group), 'shared worker')
    return result


def prior_results(t, packet):
    events = t['prior']
    got = []
    jobs = {x['id']: x for x in fault.batch(packet, 1)}
    for event in events['deliveries']:
        row = event['row']
        job = jobs.pop(row['id'])
        check(row['binding'] == bound(job) and row['input_digest'] == prior.REQUEST
              and row['reuse'] is False and row['rust_dispatch'] is True and row['status'] == 'ok'
              and t['origin_ns'] <= row['checked_ns'] <= event['received_ns'] <= event['verified_ns']
              < t['origin_ns']+CAP and event['verified_ns'] <= t['trigger_ns'], 'prior')
        replies = {}
        for role in FIRST:
            leg = row['legs'][role]
            item = leg['result']
            identity = t['roster'][str(leg['generation']-1)]
            info = identity['worker']
            check(leg['worker'] == info and info['role'] == role and item['pid'] == info['pid']
                  and leg['adapter'] == identity['adapter'] and item['request'] == prior.REQUEST
                  and item['response'] == hashed(item['raw']) and item['bytes'] == len(packet.encode()) and
                  t['origin_ns'] <= leg['sent_ns'] <= item['start_ns'] < item['end_ns']
                  <= leg['received_ns'] <= row['checked_ns'], 'prior leg')
            choice(role, packet, item['raw'])
            replies[role] = item['response']
        got.append(replies)
    check(not jobs, 'prior incomplete')
    return got


def project(root, revision):
    panel.verify(root, True)
    config = setup(revision)
    folder = root/'ft25/lanes_controls'
    signature = chain = panel.pin(config)
    rows, boots = [], set()
    last = None
    packet = prior.packet(root/'dev')
    before = prior.reference(root/'dev')
    for name in fault.ORDERS:
        stamp = panel.locked(folder, name, revision, signature, chain)
        chain = panel.pin(stamp)
        material = dict(plant(name, last), packet=packet)
        check(stamp['material'] == panel.pin(material), 'input')
        trial = folder/name
        trace = decode((trial/'measurement').read_bytes())
        start = trace['origin_ns']
        hello = trace['hello']
        check(hello['version'] == plan()['schema'] and hello['profile'] == fault.mode(name)
              and hello['binary'] == panel.EXECUTABLE and hello['reference'] == panel.BINARY
              and len(hello['boot']) == 64 and hello['boot'] not in boots, 'different binary or boot')
        boots.add(hello['boot'])
        check(trace['profile'] == material['profile'] and trace['action'] == name and trace['exit'] == 2
              and start <= trace['trigger_ns'] <= trace['seen_ns'] <= trace['end_ns']
              and trace['reason'] in EXPECTED[name], 'intervention')
        check(all(name == 'expiry' and f.get('event') == 'sent' for f in trace['trailing']), 'late result')
        workers = []
        if name != 'reopen':
            workers = roster(trace['roster'], trace['profile'])
        else:
            check(trace['previous'] == last and trace['roster'] == {}, 'cold reopen')
        last = hello['boot']
        first = None
        follow = []
        if name in fault.TRIGGERS:
            check(start <= trace['connected_ns'] <= trace['trigger_ns'], 'no connection')
            first = trace['connected_ns']-start
            dispatch = trace['first']['calls']
            check([(x['slot'], x['id']) for x in dispatch] == [(0, 1), (1, 1)] and
                  all(start <= x['sent_ns'] <= trace['connected_ns'] for x in dispatch), 'start')
            if name == 'cancel':
                check(trace['after_first']['event'] == 'sent' and
                      [(v['slot'], v['id']) for v in trace['after_first']['calls']] == [(0, 2)], 'first leg')
            for evt in ([trace['after_first']] if name == 'cancel' else trace['trailing']):
                follow.extend([[v['slot'], v['id']] for v in evt['calls']])
        replies = prior_results(trace, packet) if name == 'old_grant' else []
        intervention = trace['intervention_ns']-start if 'intervention_ns' in trace else None
        rows.append(dict(name=name, receipt=chain, process=seal([hello, trace['parent'], trace['born']]),
            injected_signal_ns=intervention, collection_ns=stamp['collection_ns'],
            workers=workers, previous=replies, reason=trace['reason'], connection_ns=first,
            later_dispatches=follow, origin_to_trigger_ns=trace['trigger_ns']-start,
            origin_to_closed_ns=trace['seen_ns']-start, origin_to_exit_ns=trace['end_ns']-start,
            pressure=select(stamp['pressure'], ('low', 'high', 'max', 'oom', 'oom_kill')),
            meter=select(decode((trial/'meter').read_bytes()), METER)))
    return dict(config=config, prior=before, observations=rows, summary=verify(rows, before))


def verify(rows, before):
    check([r['name'] for r in rows] == list(fault.ORDERS)
          and len({r['process'] for r in rows}) == len({r['receipt'] for r in rows}) == len(rows), 'coverage')
    recovery = (panel.BASE/'evidence/ft25_recovery.json').read_bytes()
    check(digest(recovery) == prior.M79 and
          before == dict(responses=decode(recovery)['suites']['lifetime']['responses'],
                         counts={'CNY':2,'EUR':1}, scale=2, rivals=3, minor={'CNY':'3','EUR':'1'}), 'prior')
    groups, drift = 0, 0
    for r in rows:
        name = r['name']
        start, close, end = [r['origin_to_'+field+'_ns'] for field in ('trigger', 'closed', 'exit')]
        check(all(type(n) is int for n in (start, close, end)) and 0 < start <= close <= end and
              r['reason'] in EXPECTED[name] and r['meter']['exit'] == r['meter']['survivors']
              == r['pressure']['oom'] == r['pressure']['oom_kill'] == 0, 'status')
        if name in fault.TRIGGERS:
            check(0 < r['connection_ns'] <= start < CAP, 'missing trigger')
        else:
            check(r['connection_ns'] is None, 'wrong proof')
        intervention = r['injected_signal_ns']
        if name in ('cancel','worker_exit','expiry'):
            check(type(intervention) is int and r['connection_ns'] <= intervention <= start and
                  (intervention < start if name == 'cancel' else intervention == start), 'signal order')
        else:
            check(intervention is None, 'unexpected signal')
        measured = select(r['meter'], METER)
        check(measured['samples'] > 0 and measured['cpu_s'] > 0 and
              0 < end <= measured['arm_wall_ms']*10**6 <= r['collection_ns'], 'not metered')
        count = 0 if name == 'reopen' else 4 if name == 'old_grant' else 2
        check(len(r['workers']) == count and len(r['previous']) == (3 if name == 'old_grant' else 0),
              'scope')
        if name == 'cancel':
            check(r['later_dispatches'] == [[0, 2]], 'partial pair')
        elif name == 'expiry':
            check(close >= CAP and r['later_dispatches'] == [[0, 2], [0, 3]], 'missed expiry')
        else:
            check(not r['later_dispatches'], 'unexpected dispatch')
        cfg = plan()['profiles'][fault.mode(name)]
        for slot, w in enumerate(r['workers']):
            check(w['profile'] == profile(FIRST[int(slot > 0)], cfg['d3' if slot else 'd1']), 'profile')
        groups += count
        drift += sum(x != before['responses'] for x in r['previous'])
    return dict(positions=len(rows), starts=groups, prior_response_differences=drift,
                post_intervention_deliveries=0, business_verification=None, measured_financial_write=None)


if __name__ == '__main__':
    os.umask(0o077)
    cmd, *args = sys.argv[1:]
    if cmd == 'exercise':
        directory, = args
        execute(Path(directory))
    elif cmd == 'publish':
        directory, ref = args
        print(encode(project(Path(directory), ref)))
    else:
        source, ref, expected = args
        raw = Path(source).read_bytes()
        check(cmd == 'verify' and digest(raw) == expected and
              (encode(decode(raw))+'\n').encode() == raw, 'pin')
        data = decode(raw)
        result = verify(data['observations'], data['prior'])
        check(encode(data['config']) == encode(setup(ref)) and encode(result) == encode(data['summary']),
              'revision or result')
        print(encode(result))
