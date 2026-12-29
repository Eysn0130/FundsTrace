"""Private V7 host. Receives the registered materials and schedule without expected outcomes."""
from collections import Counter
from contextlib import ExitStack, contextmanager
import math
import os
import signal
from pathlib import Path
from select import select
import subprocess
import sys

from driver import CAP, Client, binding
from lookup_v6 import FIELDS, MODEL, NS, RUNTIME, SUPERVISOR, inspect, physical, readback, seal
from worker import CLOCK, EMBED, check, decode, encode, sha

SERVER = '522b326d16d96db471d5a9d511c7a4b43efa08ae49204205444e291080fd9720'
SCHEMA = 'ft25-intake/1'
LIMIT = 256*1024
MS = 10**6


def timer(end):
    delta = end-CLOCK()
    check(delta > 0, 'timeout')
    return delta/NS


@contextmanager
def bounded(until):
    # A quiet worker cannot postpone the host's deadline by holding a pipe open.
    old = signal.getsignal(signal.SIGALRM)
    check(signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0), 'unexpected timer')
    def expire(*_):
        raise TimeoutError('deadline')
    signal.signal(signal.SIGALRM, expire)
    try:
        signal.setitimer(signal.ITIMER_REAL, timer(until))
        yield
        timer(until)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


class Controller:
    def __init__(self, root, mode, binary):
        exe = Path('/lab/ft25-intake')
        check(sha(exe.read_bytes()) == binary and mode in ('window', 'eager'), 'controller')
        self.proc = subprocess.Popen([exe, mode, root], env={}, cwd='/tmp',
                                     stdin=-1, stdout=-1, bufsize=0, start_new_session=True)
        for stream in (self.proc.stdin, self.proc.stdout):
            os.set_blocking(stream.fileno(), False)

    def call(self, op, until, **payload):
        end = min(until, CLOCK()+5*NS)
        frame = memoryview((encode(dict(op=op, **payload))+'\n').encode())
        check(len(frame) <= LIMIT and self.proc.poll() is None, 'command')
        while frame:
            _, ready, _ = select([], [self.proc.stdin], [], timer(end))
            check(ready and CLOCK() < end, 'send')
            n = os.write(self.proc.stdin.fileno(), frame)
            check(n > 0, 'short write')
            frame = frame[n:]
        reply = bytearray()
        while not reply.endswith(b'\n'):
            ready, _, _ = select([self.proc.stdout], [], [], timer(end))
            check(ready and CLOCK() < end, 'receive')
            part = os.read(self.proc.stdout.fileno(), 65536)
            check(part and len(reply)+len(part) <= LIMIT, 'frame')
            reply.extend(part)
        obj = decode(bytes(reply))
        check('refused' not in obj and CLOCK() < end, 'controller refused')
        return obj

    def close(self):
        try:
            self.proc.stdin.close()
            check(self.proc.wait(timeout=2) == 0, 'intake exit')
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            self.proc.stdout.close()


def offer(row, owner, hello, origin, source):
    role = row['lane']
    bind = binding(owner)
    check(bind == row['binding'] and owner['session'] == row['owner'] and
          CAP[role] == row['budget_ms'] and role in ('index', 'lookup'), 'authority')
    token = seal([SCHEMA, hello['controller'], hello['boot'], hello['worker'], hello['mode'],
                  SUPERVISOR, SERVER, EMBED, MODEL, role, bind, source, RUNTIME, row['request'], origin])
    grant = dict(scope=owner, purpose='knowledge', source=source, runtime=RUNTIME, permission=token)
    return dict(ticket=row['ticket'], lane=role, binding=grant, request=row['request'])


def validate_permit(d, item, hello, origin, sequence):
    b = item['binding']
    end = origin+CAP[item['lane']]*MS
    key = sha('|'.join(['knowledge', binding(b['scope']), b['source'], b['permission'], RUNTIME]).encode())
    token = seal([SCHEMA, key, hello['worker'], hello['boot'], item['request'],
                  item['ticket'], sequence, origin, end])
    check(set(d) == {'ticket', 'physical', 'arrival_ns', 'issue_ns', 'until_ns', 'challenge'}
          and d['ticket'] == item['ticket'] and d['physical'] == sequence
          and d['arrival_ns'] == origin <= d['issue_ns'] <= CLOCK() < end == d['until_ns']
          and d['challenge'] == token, 'ticket proof')


def observed(event, owner, worker, packet, texts):
    check(event['status'] == 'ok' and event['scope_digest'] == binding(owner)
          and event['epoch'] == owner['epoch'] and event['rust_dispatch'] is True and
          event['reuse'] is False and set(event['legs']) == {EMBED}, 'wrong receipt')
    leg = event['legs'][EMBED]
    out = leg['result']
    check(leg['worker'] == worker and leg['generation'] == 1 and out['pid'] == worker['pid']
          and out['request'] == event['input_digest'] == sha(packet.encode())
          and out['response'] == sha(out['raw'].encode()), 'native identity')
    proofs, raw = inspect(out['raw'], out['input_counts'], texts, 0)
    match = readback(texts[:3], raw[:3], raw[3:])
    normalized = [[x/n for x in v] for v in raw for n in [math.sqrt(sum(x*x for x in v))]]
    ranks = []
    for query in normalized[3:]:
        scores = [sum(a*b for a, b in zip(query, v, strict=True)) for v in normalized[:3]]
        ranks.append(sorted(range(3), key=lambda k: -scores[k]))
    check(ranks == match['ranks'], 'rank mismatch')
    actual = {**event, 'request': out['request'], 'response': out['response']}
    claim = {**{k: actual[k] for k in FIELDS}, 'generation': 1}
    costs = dict(queue_ms=event['queue_ms'], elapsed_ms=event['elapsed_ms'], native_ms=out['ms'],
                 preflight_ms=out['preflight_ms'], peak_kib=out['peak_kib'],
                 response_bytes=len(out['raw'].encode()), counts=out['input_counts'])
    return claim, dict(costs=costs, lexical=seal(proofs), vectors=seal(normalized), **match)


def checked_busy(msg):
    check(set(msg) == {'id', 'status'} and msg['status'] == 'busy', 'not a clean busy refusal')
    return dict(status='busy'), None


def accounts(c, window, active, completed, refused):
    running = len(active)
    wait = 132-running-completed-refused
    expected = dict(offered=132, waiting=wait, in_flight=running, returned=completed,
                    busy=refused, withdrawn=0)
    check(encode(c) == encode(expected) and min(wait, running) >= 0, 'credit accounting')
    if window:
        counts = Counter(v['owner'] for v in active.values() if v['lane'] == 'index')
        check(max(counts.values(), default=0) <= 1, 'multiple pending for one owner')
    else:
        check(wait == 0, 'lost eager offer')


def burst(c, ctl, info, packet, items, owners, rows, hello, emit):
    origin = CLOCK()
    window = hello['mode'] == 'window'
    source = seal(items[:3])
    plan = [offer(r, owners[r['owner']], hello, origin, source) for r in rows[1:]]
    opened = ctl.call('present', origin+CAP['lookup']*MS, origin_ns=origin, offers=plan)
    grants = opened['dispatch']
    expected = list(range(1, 9))+list(range(129, 133)) if window else list(range(1, 133))
    check([d['ticket'] for d in grants] == expected, 'initial presentation')
    jobs, sent = {}, set()

    def submit(d):
        i = d['ticket']
        check(type(i) is int and 1 <= i <= 132 and i not in sent, 'duplicate submission')
        row, action = rows[i], plan[i-1]
        validate_permit(d, action, hello, origin, c.next_id+1)
        owner = owners[row['owner']]
        check(owner == action['binding']['scope'] and binding(owner) == row['binding']
              and row['request'] == sha(packet.encode()), 'changed owner or input')
        at = CLOCK()
        available = (d['until_ns']-at)//MS
        check(0 < available <= row['budget_ms'], 'dispatch budget')
        j = c.submit(owner, row['lane'], packet, available)
        check(j == d['physical'] and j not in jobs, 'wrong submission')
        jobs[j] = dict(owner=row['owner'], lane=row['lane'], ticket=i, raw=d, at=at, limit=available)
        sent.add(i)

    for d in grants:
        submit(d)
    accounts(opened['counts'], window, jobs, 0, 0)
    emit(kind='burst', origin=origin, initial=opened['counts'], schedule=seal(plan))
    good = rejected = 0
    while jobs:
        with bounded(min(v['raw']['until_ns'] for v in jobs.values())):
            message = c.read()
        received = CLOCK()
        j = message['id']
        check(c.ready.pop(j) == message and j in jobs, 'orphan callback')
        state = jobs.pop(j)
        d = state['raw']
        i = state['ticket']
        t = rows[i]
        grant = plan[i-1]['binding']
        owner = owners[state['owner']]
        check(received < d['until_ns'] and binding(owner) == t['binding'] and grant['scope'] == owner,
              'withdrawn or expired')
        if message['status'] == 'ok':
            wire, verified = observed(message, owner, info, packet, items)
            good += 1
        else:
            wire, verified = checked_busy(message)
            rejected += 1
        event = dict(ticket=i, physical=j, challenge=d['challenge'], binding=grant, wire=wire)
        reply = ctl.call('observe', d['until_ns'], receipt=event)
        result = reply['observation']
        finished = CLOCK()
        nxt = result['next']
        check(finished < d['until_ns'] and result['retired'] == dict(ticket=i, physical=j)
              and result['response'] == wire.get('response') and binding(owner) == t['binding'], 'delivery')
        more = window and i <= 120
        check((nxt is not None) == more, 'missing credit')
        if more:
            check(nxt['ticket'] == i+8 and rows[i+8]['owner'] == t['owner']
                  and wire['status'] == 'ok', 'moved or early credit')
            submit(nxt)
        accounts(reply['counts'], window, jobs, good, rejected)
        emit(kind='result', permit=d, owner=t['owner'], submitted=state['at'], limit=state['limit'],
             received=received, finished=finished, outcome=wire, verified=verified,
             counts=reply['counts'])
    check(good+rejected == len(sent) == 132 and not c.deltas and not c.inputs and not c.ready, 'lost work')
    close = ctl.call('finish', origin+CAP['index']*MS)
    accounts(close['final'], window, jobs, good, rejected)
    emit(kind='final', counts=close['final'], end=CLOCK())


def run(root):
    data = decode(Path('/lab/material').read_bytes())
    rows, owners = data['rows'], [None, *data['owners']]
    packet = data['request']
    items = decode(packet)['input']
    check(len(rows) == 133 and len(owners) == 14 and len(items) == 6
          and all(v['ticket'] == i and v['request'] == sha(packet.encode())
                  and v['binding'] == binding(owners[v['owner']]) for i, v in enumerate(rows)),
          'scope list')
    with Path('/results/measurement').open('x') as sink, ExitStack() as exit_stack:
        def emit(**row):
            print(encode(row), file=sink, flush=True)
        mode = data['mode']
        begin = CLOCK()
        c = exit_stack.enter_context(Client(root))
        check(c.binary == SUPERVISOR, 'supervisor')
        ctl = Controller(root, mode, data['binary'])
        exit_stack.callback(ctl.close)
        for owner in owners[1:]:
            c.bind(owner, 'index' if owner['session'] <= 8 else 'lookup')
        cold = owners[13]
        until = begin+CAP['lookup']*MS
        send = CLOCK()
        limit = (until-send)//MS
        check(0 < limit <= CAP['lookup'], 'cold budget')
        with bounded(until):
            msg = c.invoke(cold, 'lookup', packet, limit)
        receive = CLOCK()
        check(msg['id'] == 1, 'cold identity')
        leg = msg['legs'][EMBED]
        info = leg['worker']
        wire, verified = observed(msg, cold, info, packet, items)
        worker = physical(c, leg)
        hello = ctl.call('attest', until, worker=worker)
        check(set(hello) == {'schema', 'mode', 'controller', 'boot', 'worker'}
              and hello['mode'] == mode and hello['schema'] == SCHEMA
              and hello['controller'] == data['binary']
              and len(hello['boot']) == len(hello['worker']) == 64, 'attestation')
        finished = CLOCK()
        check(finished < until and binding(cold) == rows[0]['binding'], 'cold deadline')
        emit(kind='cold', begin=begin, submitted=send, limit=limit, received=receive,
             finished=finished, hello=hello, info=info, worker=worker, outcome=wire, verified=verified)
        burst(c, ctl, info, packet, items, owners, rows, hello, emit)
        check(physical(c, leg) == worker and len(c.order) == 133, 'worker drift')
        check(c.command('hold', on=True)['held'] is True, 'import hold')
        for owner in owners[1:]:
            check(c.command('revoke', scope=owner)['ok'] is True, 'revoke')
        last = c.command('status')
        check(not last['workers'] and last['starts'] == 1 and last['active'] is None, 'cleanup')
        emit(kind='closed', revoked=13, workers=0, starts=1, end=CLOCK())


if __name__ == '__main__':
    run(Path(sys.argv[1]))
