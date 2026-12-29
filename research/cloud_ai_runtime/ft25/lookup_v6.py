"""Private V6 driver. Receives only source text, query groups, schedule and executable hash."""
from contextlib import ExitStack
import math
import os
from pathlib import Path
import re
from select import select
import subprocess
import sys

from driver import Client, scope, binding
from worker import CLOCK, EMBED, check, decode, encode, sha

VERSION = 'ft25-lookup-cohort/1'
RUNTIME = '8f397eac7127c276eace9273141d8e9f7a17d14523b9d3387db20cc2d503de51'
MODEL = '06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439'
SUPERVISOR = '4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3'
INFO = ('pid', 'birth', 'role', 'weight', 'server', 'archive', 'build', 'params', 'threads',
        'slots', 'context')
FIELDS = ('scope_digest', 'epoch', 'status', 'rust_dispatch', 'reuse', 'request',
          'input_digest', 'response')
NS = 10**9
LIMIT = 1 << 20


def seal(x):
    return sha(encode(x).encode())


def body(items):
    return encode(dict(model=EMBED, input=items))


def remaining(until):
    check(CLOCK() < until, 'deadline')
    return max(0, (until-CLOCK())/NS)


class Pipe:
    """One local writer. A partial frame or timeout terminates the experiment."""
    def __init__(self, root, mode, binary):
        exe = Path('/lab/ft25-batch')
        check(mode in ('single', 'packed') and sha(exe.read_bytes()) == binary, 'controller')
        self.seq = 0
        self.proc = subprocess.Popen([exe, mode, root], stdin=-1, stdout=-1, bufsize=0,
                                     cwd='/tmp', env={}, start_new_session=True)
        for stream in (self.proc.stdin, self.proc.stdout):
            os.set_blocking(stream.fileno(), False)

    def close(self):
        try:
            self.proc.stdin.close()
            check(self.proc.wait(timeout=2) == 0, 'controller exit')
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            self.proc.stdout.close()

    def call(self, op, deadline, *, deny=None, **kwargs):
        end = min(CLOCK()+3*NS, deadline)
        row = memoryview((encode(dict(op=op, **kwargs))+'\n').encode())
        check(len(row) <= LIMIT and self.proc.poll() is None, 'protocol')
        self.seq += 1
        while row:
            _, ready, _ = select([], [self.proc.stdin], [], remaining(end))
            check(ready and CLOCK() < end, 'send')
            n = os.write(self.proc.stdin.fileno(), row)
            check(n > 0, 'partial command')
            row = row[n:]
        frame = bytearray()
        while not frame.endswith(b'\n'):
            ready, _, _ = select([self.proc.stdout], [], [], remaining(end))
            check(ready and CLOCK() < end, 'receive')
            block = os.read(self.proc.stdout.fileno(), 65536)
            check(block and len(frame)+len(block) <= LIMIT, 'framing')
            frame.extend(block)
        response = decode(bytes(frame))
        check(response['seq'] == self.seq and CLOCK() < end, 'late')
        if deny is not None:
            check(response == dict(seq=self.seq, ok=False, code=deny), 'withdrawal')
            return deny
        check(response['ok'] is True and set(response) == {'seq', 'ok', 'result'}, 'refused')
        return response['result']


def inspect(raw, counts, items, offset):
    """Validate raw decimal spelling independently of the Rust RawValue parser."""
    obj = decode(raw)
    rows = obj['data']
    text = re.findall(r'"embedding"\s*:\s*(\[[^\[\]]+\])', raw)
    check(obj['object'] == 'list' and obj['model'] == EMBED
          and len(rows) == len(items) == len(text) == len(counts)
          and obj['usage']['prompt_tokens'] == obj['usage']['total_tokens'] == sum(counts) <= 2048,
          'native body')
    proofs, vectors = [], []
    for i, (r, name, array, count) in enumerate(zip(rows, items, text, counts, strict=True)):
        vec = r['embedding']
        check(r['object'] == 'embedding' and r['index'] == i and type(count) is int and count > 0
              and vec == decode(array) and len(vec) == 1024
              and all(type(x) in (float, int) and math.isfinite(x) for x in vec), 'vector')
        norm = math.sqrt(math.fsum(x*x for x in vec))
        check(0 < norm < math.inf, 'empty vector')
        proofs.append(dict(ordinal=offset+i, input_sha256=sha(name.encode()),
                           vector_sha256=sha(array.encode()), tokens=count))
        vectors.append(vec)
    return proofs, vectors


def physical(c, job):
    status = c.command('status')
    w, = status['workers']
    info = {k: job['worker'][k] for k in INFO}
    check(w['role'] == info['role'] == EMBED and info['weight'] == MODEL
          and w['pid'] == info['pid'] and status['starts'] == w['generation'] == job['generation'] == 1
          and status['active'] is None, 'worker changed')
    return dict(supervisor=c.proc.pid, adapter=w['adapter'], generation=1, info=info)


def ask(c, handle, lane, items, end, offset=0):
    events = []
    sent = body(items)
    budget = (end-CLOCK())//10**6
    check(0 < budget <= 240000, 'time remaining')
    result = c.ask(handle, lane, EMBED, events)(sent, budget)
    job, = events
    check(job['scope_digest'] == binding(handle) and job['request'] == sha(sent.encode())
          and not job['reuse'] and result['pid'] == job['worker']['pid'], 'dispatch')
    counts = result['input_counts']
    proofs, rows = inspect(result['raw'], counts, items, offset)
    exchange = {k: job[k] for k in FIELDS}
    exchange.update(raw=result['raw'], input_counts=counts)
    observation = dict(job=job, proofs=proofs, preflight_ms=result['preflight_ms'],
                       peak_kib=result['peak_kib'], request_bytes=len(sent.encode()),
                       response_bytes=len(result['raw'].encode()), remaining_ns=end-CLOCK())
    remaining(end)
    return observation, exchange, rows


def register(mode, hello, worker, index, docs, plan):
    start = CLOCK()
    lease = scope(2)
    grant = dict(scope=lease, purpose='knowledge', source=seal(docs), runtime=RUNTIME)
    owner = dict(binding=grant, version=VERSION, boot=hello['boot'],
                 issuance=seal([hello['boot'], index, plan]), source_index=index, source_scope=binding(scope(1)), issued=start,
                 expires=start+300*NS, worker=worker, model=MODEL, role='lookup',
                 supervisor=SUPERVISOR, binary=hello['binary'])
    grant['permission'] = seal([VERSION, mode, binding(lease), grant['source'], RUNTIME,
        owner['boot'], owner['issuance'], index, owner['source_scope'], start, owner['expires'], worker,
        MODEL, owner['role'], SUPERVISOR, owner['binary'], plan])
    return owner


def readback(docs, source, rows):
    check(len(docs) == len(source) == len(rows) == 3, 'result size')
    ranks, citations = [], []
    for q in rows:
        scores = [sum(x*y for x, y in zip(q, r, strict=True)) /
                  math.sqrt(sum(x*x for x in q)*sum(y*y for y in r)) for r in source]
        order = sorted(range(3), key=lambda j: -scores[j])
        # Second ranking uses Euclidean distance on independently normalized rows.
        norm = math.hypot(*q)
        distances = [math.dist([v/norm for v in q], [v/w for v in r])
                     for r in source for w in [math.hypot(*r)]]
        check(len(set(scores)) == 3 and len(set(distances)) == 3 and
              order == sorted(range(3), key=distances.__getitem__), 'ambiguous rank')
        ranks.append(order)
        citations.append(sha(docs[order[0]].encode()))
    return dict(ranks=ranks, citations=citations)


def source_docs():
    return decode(Path('/lab/material').read_bytes())['documents']


def lookup(c, pipe, worker, owner, mode, docs, source, items, group, ordinal):
    start = CLOCK()
    end = min(start+240*NS, owner['expires'])
    handle = owner['binding']['scope']
    check(source_docs() == docs, 'source expired')
    ref = pipe.call('start', end, owner=owner, inputs=items, until=end)
    ticket = ref['ticket']
    dispatches, proofs, rows = [], [], []
    split = [items] if mode == 'packed' else [[q] for q in items]
    for batch in split:
        check(ref['ticket'] == ticket and ref['body'] == body(batch), 'cohort order')
        obs, exchange, vectors = ask(c, handle, 'lookup', batch, end, len(rows))
        check(physical(c, obs['job']) == worker, 'worker changed')
        exchange['worker'] = owner['worker']
        ref = pipe.call('observe', end, owner=owner, ticket=ticket, exchange=exchange)
        dispatches.append(obs)
        proofs.extend(obs['proofs'])
        rows.extend(vectors)
    check(ref == dict(ticket=ticket, body=None) and len(proofs) == 3, 'partial response')
    check(source_docs() == docs and seal(docs) == owner['binding']['source'], 'new edition')
    at = CLOCK()
    if group == 25:
        # Deny release after real inference and before any ranking or citation.
        check(pipe.call('withdraw', end, owner=owner) == {'withdrawn': True}, 'withdraw')
        for s in (handle, scope(1)):
            check(c.command('revoke', scope=s)['ok'], 'job revoke')
        code = pipe.call('release', end, owner=owner, ticket=ticket, deny='stale_owner')
        result = dict(released=False, citations=None, ranks=None, code=code)
    else:
        receipt = pipe.call('release', end, owner=owner, ticket=ticket)
        check(receipt == dict(rows=proofs) and source_docs() == docs, 'stale proof')
        result = dict(released=True, code=None, **readback(source_docs(), source, rows))
    finish = CLOCK()
    check(finish < end, 'late group')
    return dict(group=group, ordinal=ordinal, requests=dispatches, result=result,
                ms=(finish-start)/1e6, readback_ms=(finish-at)/1e6,
                remaining_ns=end-finish, budget_ns=end-start)


def run(root):
    material = decode(Path('/lab/material').read_bytes())
    docs, groups = material['documents'], material['groups']
    order, mode, binary = (material[k] for k in ('order', 'mode', 'binary'))
    check(len(groups) == 25 and sorted(order) == list(range(1, 26)) and order[-1] == 25,
          'control coverage')
    plan = [seal(groups[j-1]) for j in order]
    with ExitStack() as stack:
        out = stack.enter_context(Path('/results/measurement').open('x'))

        def record(row):
            print(encode(row), file=out, flush=True)

        begin = CLOCK()
        pipe = Pipe(root, mode, binary)
        stack.callback(pipe.close)
        c = stack.enter_context(Client(root, 'serial'))
        limit = begin+240*NS
        hello = pipe.call('hello', limit)
        check(c.binary == SUPERVISOR and hello['version'] == VERSION
              and hello['binary'] == binary and hello['mode'] == mode, 'identity')
        origin = scope(1)
        c.bind(origin, 'index')
        index, exchange, source = ask(c, origin, 'index', docs, limit)
        worker = physical(c, index['job'])
        key = pipe.call('attest', limit, worker=worker)['worker']
        exchange['worker'] = key
        owner = register(mode, hello, key, exchange['response'], docs, plan)
        c.bind(owner['binding']['scope'], 'lookup')
        ref = pipe.call('bind', limit, owner=owner, origin=origin, items=docs, index=exchange, plan=plan)
        check(ref['index'] == index['proofs'] and CLOCK() < limit, 'source registration')
        record(dict(index=index, owner=owner, worker=worker, authority=ref['authority'],
                    setup_ms=(CLOCK()-begin)/1e6))
        for ordinal, group in enumerate(order, 1):
            record(lookup(c, pipe, worker, owner, mode, docs, source, groups[group-1], group, ordinal))
        state = c.command('status')
        check(not c.inputs and not c.ready and state['starts'] == 1, 'incomplete worker')
        record(dict(host=c.footprint(), state=state, commands=pipe.seq, mode=mode,
                    elapsed_ms=(CLOCK()-begin)/1e6))


if __name__ == '__main__':
    run(Path(sys.argv[1]))
