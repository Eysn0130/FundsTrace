"""Private V8 host. No development labels, prior model outputs or scoring modules."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys

from driver import Client, binding
from worker import CLOCK, FIRST, check, decode, encode, sha

VERSION = 'ft25-deadline/1'
SUPERVISOR = '4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3'
RUNTIME = '8f397eac7127c276eace9273141d8e9f7a17d14523b9d3387db20cc2d503de51'
EXECUTABLE = Path('/lab/ft25-deadline')
FIELDS = ('pid', 'birth', 'role', 'weight', 'server', 'archive', 'slots', 'build', 'params', 'threads', 'context')
MS = 1_000_000


def digest(x):
    return sha(x.encode())


def seal(obj):
    return digest(encode(obj))


def birth(pid):
    stat = Path('/proc', str(pid), 'stat').read_text().rsplit(') ', 1)[1].split()
    check(stat[0] not in ('X', 'Z'), 'dead process')
    return int(stat[19])


def status(client, result):
    live = client.command('status')
    check(live['active'] is None and live['starts'] == 2 and not live['held']
          and live['reserve_mib'] == 0 and len(live['workers']) == 2, 'worker set')
    ordered = sorted(live['workers'], key=lambda x: x['generation'])
    workers = []
    for n, (role, item) in enumerate(zip(FIRST, ordered, strict=True), 1):
        leg = result['legs'][role]
        profile = {f: leg['worker'][f] for f in FIELDS}
        check(item['role'] == role == profile['role'] and item['generation'] == n == leg['generation']
              and item['pid'] == profile['pid'] and profile['threads'] == 2 and profile['context'] == 8192
              and profile['slots'] == 1, 'different pair')
        workers.append(dict(adapter=item['adapter'], generation=n, info=profile))
    return dict(supervisor=client.proc.pid, workers=workers)


def worker_key(pair):
    return seal([pair, birth(pair['supervisor']), [birth(w['adapter']) for w in pair['workers']]])


def verified(pair, item, owner, payload):
    key = binding(owner)
    request = digest(payload)
    check(item['scope_digest'] == key and item['epoch'] == owner['epoch'] and
          item['rust_dispatch'] is True and item['reuse'] is False and item['input_digest'] == request
          and set(item['legs']) == set(FIRST), 'job mismatch')
    legs = []
    for role, worker in zip(FIRST, pair['workers'], strict=True):
        leg = item['legs'][role]
        out = leg['result']
        check({k: leg['worker'][k] for k in FIELDS} == worker['info'] and
              leg['generation'] == worker['generation'] and out['pid'] == worker['info']['pid']
              and out['request'] == request and out['bytes'] == len(payload.encode())
              and digest(out['raw']) == out['response'] and decode(out['raw'])['usage']['output_tokens'] == 0,
              'reply identity')
        legs.append(dict(role=role, generation=leg['generation'], request=request, response=out['response']))
    return dict(status='returned', scope_digest=key, epoch=owner['epoch'], rust_dispatch=True,
                reuse=False, input_digest=request, legs=legs)


def reap(client, pair):
    for w in pair['workers']:
        for child in (w['adapter'], w['info']['pid']):
            check(not Path('/proc', str(child)).exists(), 'survivor')
    observed = CLOCK()
    live = client.command('status')
    check(live['active'] is None and live['starts'] == 2 and live['workers'] == [], 'not drained')
    return observed


@contextmanager
def monitor(root, mode):
    with subprocess.Popen([EXECUTABLE, mode, root], stdin=-1, stdout=-1, bufsize=0, env={}) as ctrl:
        try:
            yield ctrl
            ctrl.stdin.close()
            check(ctrl.wait(timeout=5) == 0 and ctrl.stdout.read(1) == b'', 'extra frame or bad exit')
        finally:
            if ctrl.poll() is None:
                ctrl.kill()
                ctrl.wait()


def send(ctrl, op, **values):
    blob = (encode(dict(op=op, **values))+'\n').encode()
    check(len(blob) <= 1 << 20 and ctrl.stdin.write(blob) == len(blob), 'short command')
    ctrl.stdin.flush()


def receive(ctrl):
    data = bytearray()
    while not data.endswith(b'\n'):
        part = os.read(ctrl.stdout.fileno(), 4096)
        check(part and len(data)+len(part) <= 4096, 'lost observer')
        data.extend(part)
    out = decode(bytes(data))
    check('refused' not in out, 'observer refusal')
    return out


def prepare(ctrl, mode, owner, packet, binary, workers, job, budget):
    send(ctrl, 'attest', pair=workers)
    hello = receive(ctrl)
    ctx = hello['context']
    check(hello == dict(schema=VERSION, context=dict(mode=mode, controller=binary,
          boot=ctx['boot'], workers=worker_key(workers))) and len(ctx['boot']) == 64, 'pair attestation')
    source = digest(decode(packet)['state'])
    request = digest(packet)
    tag = binding(owner)
    permission = seal([VERSION, SUPERVISOR, ctx, tag, source, request, job, budget, RUNTIME])
    grant = dict(scope=owner, purpose='pair', source=source, permission=permission, runtime=RUNTIME)
    send(ctrl, 'prepare', offer=dict(id=job, binding=grant, body=packet, budget_ms=budget))
    minted = receive(ctrl)
    scope_id = digest('|'.join(('pair', tag, source, permission, RUNTIME)))
    challenge = seal([VERSION, SUPERVISOR, ctx, scope_id, job, budget, request, minted['minted_ns']])
    check(minted == dict(challenge=challenge, minted_ns=minted['minted_ns'])
          and 0 < minted['minted_ns'] <= CLOCK(), 'changed challenge')
    return ctx, grant, minted


def classify(result):
    if result['status'] == 'ok':
        return 'returned'
    check('legs' not in result and result['status'] in ('timeout', 'cancelled', 'stale', 'worker_failed'),
          'unexpected refusal or leaked reply')
    return 'withdrawn' if result['status'] == 'stale' else result['status']


def may_compare(notice, terminal, at, end, responses):
    return (terminal == 'returned' and notice['outcome'] == 'observed'
            and at < end and notice['checked_ns'] < end and notice['until_ns'] == end
            and type(responses) is list and len(responses) == 2 and responses == notice['responses']
            and all(type(x) is str and len(x) == 64 and x != '0'*64
                    and all(c in '0123456789abcdef' for c in x) for x in responses))


@contextmanager
def reader_pair(ctrl):
    with ThreadPoolExecutor(2) as readers:
        try:
            yield readers
        except BaseException:
            # A failed native read must not strand an observer on a missing callback.
            if ctrl.poll() is None:
                ctrl.kill()
                ctrl.wait()
            raise


def collect(ctrl, mode, c, pair, job, owner, packet, budget, grant, minted):
    # Two independent readers. Even a partial native line cannot hide an expiry.
    ready = Queue()

    def read(name, method):
        try:
            frame = method()
            ready.put((name, CLOCK(), frame))
        except BaseException:
            ready.put((name, CLOCK(), None))
            raise

    with reader_pair(ctrl) as readers:
        signal = readers.submit(read, 'monitor', lambda: receive(ctrl))
        origin = CLOCK()
        end = origin+budget*MS
        send(ctrl, 'begin', challenge=minted['challenge'], origin_ns=origin)
        submitted = CLOCK()
        check(submitted < end and c.submit(owner, 'pair', packet, budget) == job, 'late or wrong submission')
        written = CLOCK()
        native = readers.submit(read, 'native', lambda: c.wait(job))
        events = {}
        reaped_ns = responses = callback_ns = None
        broken = False
        for _ in range(2):
            # This bound concerns collecting the failure and cleaning up only.
            # Eligibility uses the original absolute deadline, never this interval.
            name, received, frame = ready.get(timeout=max(0, (end-CLOCK())/1e9)+30)
            check(name not in events and frame is not None, 'missing or duplicate terminal')
            events[name] = (received, frame)
            if name == 'monitor':
                continue
            check(frame['id'] == job, 'wrong job')
            status_code = classify(frame)
            if status_code == 'returned':
                check(status(c, frame) == pair, 'restarted')
                wire = verified(pair, frame, owner, packet)
                responses = [e['response'] for e in wire['legs']]
            else:
                reaped_ns = reap(c, pair)
                wire = dict(status=status_code)
            if 'monitor' not in events and (mode == 'observe' or CLOCK() < end):
                callback_ns = CLOCK()
                try:
                    send(ctrl, 'callback', event=dict(challenge=minted['challenge'], id=job,
                                                     binding=grant, wire=wire))
                except BrokenPipeError:
                    # A race is admissible only with an independently received
                    # and validated timer denial on the disposable signal pipe.
                    broken = True
        native.result()
        signal.result()
    native_ns, receipt = events['native']
    notice_ns, payload = events['monitor']
    notice = payload['notice']
    outcome = notice['outcome']
    check(set(payload) == {'notice'} and set(notice) == {'challenge', 'id', 'until_ns', 'checked_ns',
          'outcome', 'responses'} and notice['id'] == job and notice['challenge'] == minted['challenge']
          and notice['until_ns'] == end and origin <= notice['checked_ns'] <= notice_ns, 'terminal clock')
    check((not broken or mode == 'signal' and outcome == 'expired') and
          (outcome != 'expired' or notice['checked_ns'] >= end) and
          (outcome == 'observed' or notice['responses'] is None), 'invalid notice')
    accepted = may_compare(notice, status_code, CLOCK(), end, responses)
    return dict(origin=origin, submitted=submitted, written=written, end=end, native_ns=native_ns,
                native=receipt, reaped_ns=reaped_ns, callback_ns=callback_ns, broken=broken,
                notice_ns=notice_ns, notice=notice, eligible_comparison=accepted)


def cycle(root, data, emit, n):
    owner = data['owner']
    packet = data['packet']
    mode = data['mode']
    began = CLOCK()
    with Client(root, 'paired') as c:
        check(c.binary == SUPERVISOR, 'M22')
        c.bind(owner, 'pair')
        start = CLOCK()
        cold = c.invoke(owner, 'pair', packet, 180000)
        received = CLOCK()
        pair = status(c, cold)
        verified(pair, cold, owner, packet)
        checked = CLOCK()
        emit(cycle=n, job=1, begin=began, origin=start, native_ns=received, native=cold,
             pair=pair, finished=checked)
        check(cold['id'] == 1 and checked-start < 180000*MS, 'cold budget')
        for job, budget in ((2, 180000), (3, 50)):
            before = CLOCK()
            with monitor(root, mode) as ctrl:
                ctx, grant, minted = prepare(ctrl, mode, owner, packet, data['controller'], pair, job, budget)
                item = collect(ctrl, mode, c, pair, job, owner, packet, budget, grant, minted)
                finish = CLOCK()
                item['eligible_comparison'] &= finish < item['end']
            emit(cycle=n, job=job, begin=before, finished=finish, context=ctx, minted=minted,
                 released=CLOCK(), **item)
            if job == 2:
                check(item['eligible_comparison'], 'unavailable warm pair')
            else:
                check(item['native']['status'] == 'timeout' and not item['eligible_comparison']
                      and item['reaped_ns'] is not None, 'short outcome changed')
        check(c.order == [1, 2, 3] and not c.inputs and not c.ready, 'lost event')
    emit(cycle=n, closed=CLOCK())


def main(root):
    check(os.getpid() == 3 and os.getppid() == 2, 'private host')
    data = decode(Path('/lab/material').read_bytes())
    check(data['mode'] in ('observe', 'signal') and sha(EXECUTABLE.read_bytes()) == data['controller']
          and digest(data['packet']) == data['request'] and data['cycles'] == 10, 'material')
    with Path('/results/measurement').open('x') as sink:
        def emit(**item):
            print(encode(item), file=sink, flush=True)
        for n in range(1, 11):
            cycle(root, data, emit, n)


if __name__ == '__main__':
    main(Path(sys.argv[1]))
