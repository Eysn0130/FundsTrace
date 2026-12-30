"""V9 trusted host for isolated CPU measurements. No oracle, score or write capability."""
from contextlib import contextmanager
import os
import signal
from pathlib import Path
import subprocess
import sys

from driver import Client, binding, scope
from worker import CLOCK, FIRST, check, choice, decode, encode, owner, sha, stage, validate

VERSION = 'ft25-first-queue/1'
RUNTIME = '8f397eac7127c276eace9273141d8e9f7a17d14523b9d3387db20cc2d503de51'
M22 = '4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3'
NEW = Path('/lab/ft25-lanes')
NS = 1_000_000_000
CAP = 180*NS
MS = NS//1000
SERVER = '522b326d16d96db471d5a9d511c7a4b43efa08ae49204205444e291080fd9720'
CONTROL = ('serial', 'paired13')
DENIALS = ('timeout', 'pressure', 'insufficient_memory', 'accounting', 'load_timeout',
           'worker_exited', 'worker_refused', 'worker_identity_lost', 'identity_lost',
           'send_failed', 'busy', 'contract_refused', 'cancelled', 'stale',
           'worker_failed', 'circuit_open', 'invalid', 'expired', 'over_budget')


def seal(value):
    return sha(encode(value).encode())


def hashed(value):
    return sha(value.encode())


def offers(packets, schedule, seq):
    width = len(schedule)
    check(width in (3, 6) and type(seq) is int and seq > 0 and len(set(schedule)) == width
          and all(type(k) is int and 0 <= k < len(packets) for k in schedule), 'wave')
    batch = []
    for slot, index in enumerate(schedule, 1):
        number = (seq-1)*width+slot
        hand = scope(slot, case=index//2+1, epoch=seq, revision=1, edition=1, grant=1000+number)
        body = packets[index]
        check(all(validate(r, body) == '/v1/systemone' for r in FIRST), 'role')
        request = hashed(body)
        source = hashed(decode(body)['state'])
        permission = seal([VERSION, 'pair', binding(hand), source, request, RUNTIME])
        grant = dict(scope=hand, purpose='pair', source=source, permission=permission, runtime=RUNTIME)
        batch.append(dict(id=number, binding=grant, body=body, request=request))
    return batch


def bound(entry):
    b = entry['binding']
    return hashed('|'.join(['pair', binding(b['scope']), b['source'], b['permission'], b['runtime']]))


def stat(number):
    check(type(number) is int and number > 1, 'pid')
    fields = Path('/proc', str(number), 'stat').read_text().rsplit(') ', 1)[1].split()
    check(fields[0] not in ('X', 'Z'), 'exited')
    return int(fields[1]), int(fields[2]), fields[19]


def live(root, parent, worker, role, threads):
    pid = worker['pid']
    adapter, group, born = stat(pid)
    supervisor, leader, issued = stat(adapter)
    check(supervisor == parent and leader == group == adapter and born == worker['birth'], 'parent')
    runtime = Path('/proc', str(adapter))
    loader = ('import runpy,sys;sys.path.insert(0,sys.argv[1]);'
              "del sys.argv[1];runpy.run_module('worker',run_name='__main__')")
    args = (runtime/'cmdline').read_bytes().decode().split('\0')
    base = Path(__file__).resolve().parents[1]
    check(os.path.samefile(runtime/'exe', sys.executable)
          and args[1:] == ['-IB', '-c', loader, str(base), str(root), role, str(threads), ''],
          'unexpected adapter')
    d = Path('/proc', str(pid))
    exe = root/'b12548/llama-server'
    args = (d/'cmdline').read_bytes().decode().split('\0')
    check(args[-1] == '' and args[:6] == [str(exe), '--model', str(root/(role+'.gguf')),
          '--alias', role, '--port'] and args[6].isdigit() and seal(args[7:-1]) == worker['params']
          and os.readlink(d/'exe') == str(exe), 'flags')
    expected = ['--threads', str(threads), *(
        '--host 127.0.0.1 --offline --no-webui --no-slots --parallel 1 '
        '--no-cache-prompt --cache-ram 0 --ctx-checkpoints 32 --fit off '
        '--ctx-size 8192 --gpu-layers 0 --device none --log-disable '
        '--batch-size 8192 --ubatch-size 8192').split()]
    check(args[7:-1] == expected and worker['server'] == SERVER, 'wrong launch')
    owner(pid, int(args[6]))
    check(worker['role'] == role and worker['threads'] == threads and worker['slots'] == 1
          and worker['context'] == 8192 and worker['build'] == 'b12548-f8caa5ea3'
          and worker['archive'] == stage.ARCHIVE
          and worker['weight'] == next(x['sha256'] for x in stage.manifest() if x['id'] == role),
          'worker profile')
    check(stat(pid) == (adapter, group, born) and stat(adapter) == (parent, group, issued),
          'worker changed')
    return dict(adapter=adapter, issued=issued, worker=worker)


class Denied(Exception):
    """Explicit terminal denial. Keep the reason and never reuse the group."""


@contextmanager
def until(end):
    """A blocked host pipe cannot extend the original arrival deadline."""
    check(signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0), 'armed')
    def expire(*_):
        raise Denied('timeout')
    previous = signal.signal(signal.SIGALRM, expire)
    try:
        remaining = end-CLOCK()
        if remaining <= 0:
            raise Denied('timeout')
        signal.setitimer(signal.ITIMER_REAL, remaining/NS)
        yield
        if CLOCK() >= end:
            raise Denied('timeout')
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


class Pipe:
    def __init__(self, root, mode, binary):
        self.mode = mode
        self.binary = binary
        check(sha(NEW.read_bytes()) == binary and mode not in CONTROL, 'release')
        self.proc = subprocess.Popen([NEW, root, Path(__file__).resolve().parent.parent, mode],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env={'PATH': os.environ['PATH']})
        self.boot = None

    def hello(self):
        v = self.read()
        check(v['event'] == 'ready' and v['version'] == VERSION and v['binary'] == self.binary
              and v['profile'] == self.mode and v['reference'] == M22 and len(v['boot']) == 64
              and int(v['boot'], 16) > 0, 'boot')
        self.boot = v['boot']
        return v

    def send(self, op, **fields):
        line = (encode(dict(op=op, **fields))+'\n').encode()
        check(len(line) <= 2 << 20, 'whole host frame')
        self.proc.stdin.write(line)
        self.proc.stdin.flush()

    def read(self):
        raw = self.proc.stdout.readline(2 << 20)
        check(raw.endswith(b'\n'), 'interrupted pipe')
        return decode(raw)

    def start(self, items, seq, origin):
        self.send('start', wave=dict(boot=self.boot, sequence=seq, origin_ns=origin,
                                     end_ns=origin+CAP, offers=items))

    def stop(self):
        self.send('shutdown')
        check(self.read() == dict(event='closed', reason=None) and not self.proc.stdout.read(1)
              and self.proc.wait(15) == 0, 'controller stop')

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            self.proc.stdin.close()
        except BrokenPipeError:
            pass
        try:
            if self.proc.poll() is None:
                self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(10)
            raise
        finally:
            self.proc.stdout.close()


def verify_delivery(trace, root, item, row, origin, received):
    grant = item['binding']
    check(row['id'] == item['id'], 'reply order')
    if row.get('status') != 'ok':
        raise Denied(row.get('status'))
    check(row['rust_dispatch'] is True and row['reuse'] is False
          and row['input_digest'] == item['request'] and set(row['legs']) == set(FIRST), 'response')
    profile = trace['profile']
    control = profile['supervisor'] == 'M22'
    if control:
        check(row['scope_digest'] == binding(grant['scope'])
              and row['epoch'] == grant['scope']['epoch'], 'scope')
    else:
        check(row['binding'] == bound(item) and origin <= row['checked_ns'] <= received, 'lease')
    for i, role in enumerate(FIRST):
        leg = row['legs'][role]
        info = leg['worker']
        slot = leg['generation']-1
        count = profile['copies']
        check(type(leg['generation']) is int and (slot == 0 if i == 0 else 1 <= slot <= count),
              'different role')
        identity = live(root, trace['parent'], info, role, profile['d1' if not i else 'd3'])
        check(trace['roster'].setdefault(str(slot), identity) == identity, 'worker replaced')
        x = leg['result']
        check(x['pid'] == info['pid'] and x['request'] == item['request']
              and x['bytes'] == len(item['body'].encode()) and x['response'] == hashed(x['raw'])
              and origin <= x['start_ns'] < x['end_ns'] <= received
              and x['ms'] == (x['end_ns']-x['start_ns'])/MS, 'worker result')
        if not control:
            check(identity['adapter'] == leg['adapter'] and
                  origin <= leg['sent_ns'] <= x['start_ns'] < x['end_ns']
                  <= leg['received_ns'] <= row['checked_ns'], 'late callback')
        choice(role, item['body'], x['raw'])


def control(c, entries, state):
    for item in entries:
        c.bind(item['binding']['scope'], 'pair')
    for item in entries:
        issued = CLOCK()
        ms = (state['end_ns']-issued)//MS
        if ms <= 0:
            raise Denied('timeout')
        check(c.submit(item['binding']['scope'], 'pair', item['body'], ms=ms) == item['id'], 'ordinal')
        state['events'].append(dict(event='submit', id=item['id'], issued_ns=issued, budget_ms=ms))
    for _ in entries:
        record = c.read()
        check('id' in record and c.ready.pop(record['id']) == record, 'event')
        yield record
    check(not c.ready and not c.inputs, 'pending')
    status = c.command('status')
    check(status['active'] is None and not status['held'] and status['reserve_mib'] == 0
          and status['starts'] == len(status['workers']) == 2, 'control roster')
    state['events'].append(status)


def candidate(c, entries, state):
    c.start(entries, state['seq'], state['origin_ns'])
    while True:
        frame = c.read()
        if 'status' in frame:
            yield frame
            continue
        kind = frame['event']
        if kind == 'closed':
            raise Denied(frame['reason'])
        check(kind in ('admit', 'loaded', 'sent', 'drained'), 'unexpected')
        state['events'].append(frame)
        if kind == 'drained':
            check(frame['sequence'] == state['seq'], 'drain')
            break


def serve(parent, trace, root, data):
    direct = trace['profile']['supervisor'] == 'M22'
    actor = parent.proc.pid
    expected = M22 if direct else data['binary']
    check(parent.binary == expected and sha(Path('/proc', str(actor), 'exe').read_bytes()) == expected,
          'wrong supervisor')
    with until(trace['begin_ns']+CAP):
        trace.update(parent=actor, born=stat(actor)[2], hello=None if direct else parent.hello())
    for seq, slots in enumerate(data['schedule'], 1):
        origin = CLOCK() if seq > 1 else trace['begin_ns']
        state = dict(seq=seq, origin_ns=origin, end_ns=origin+CAP, events=[], deliveries=[])
        trace['waves'].append(state)
        with until(state['end_ns']):
            batch = offers(data['packets'], slots, seq)
            pending = {item['id']: item for item in batch}
            check(len(pending) == len(slots), 'duplicate')
            program = control if direct else candidate
            for result in program(parent, batch, state):
                received = CLOCK()
                check(result['id'] in pending and trace['born'] == stat(actor)[2], 'late or repeated')
                item = pending.pop(result['id'])
                verify_delivery(trace, root, item, result, origin, received)
                verified = CLOCK()
                if verified >= state['end_ns']:
                    raise Denied('timeout')
                state['deliveries'].append(dict(received_ns=received, verified_ns=verified, row=result))
            check(not pending and len(state['deliveries']) == len(slots), 'missing')
            state['drained_ns'] = CLOCK()
    check(len(trace['roster']) == 1+trace['profile']['copies'], 'worker count')
    if not direct:
        parent.stop()


def refusal(trace):
    check(trace['complete'] is False and trace['denial'] in (*DENIALS, None), 'not a refusal')
    return dict(reason=trace['denial'] or 'host_error', waves_started=len(trace['waves']),
                scheduled=24, observed_deliveries=sum(len(w['deliveries']) for w in trace['waves']),
                elapsed_ns=trace['closed_ns']-trace['begin_ns'])


def measure(root, data):
    mode, profile = data['mode'], data['profile']
    direct = profile['supervisor'] == 'M22'
    check(direct == (mode in CONTROL) and len(data['packets']) == 24
          and sorted(i for w in data['schedule'] for i in w) == list(range(24)), 'incomplete panel')
    trace = dict(version=VERSION, mode=mode, profile=profile, roster={}, waves=[],
                 denial=None, complete=False, begin_ns=CLOCK())
    try:
        with Client(root, mode) if direct else Pipe(root, mode, data['binary']) as parent:
            serve(parent, trace, root, data)
        trace['complete'] = True
    except Denied as error:
        check(error.args[0] in DENIALS, 'unknown refusal')
        trace['denial'] = error.args[0]
    finally:
        trace['closed_ns'] = CLOCK()
        if not trace['complete']:
            # A failed series remains unopened. The operator may inspect
            # this small, answer-free accounting record independently.
            with Path('/results/refusal').open('x') as out:
                print(encode(refusal(trace)), file=out)
        with Path('/results/measurement').open('x') as out:
            print(encode(trace), file=out)
    check(trace['complete'] and trace['denial'] is None, 'unclosed position')


if __name__ == '__main__':
    measure(Path(sys.argv[1]), decode(Path('/lab/material').read_bytes()))
