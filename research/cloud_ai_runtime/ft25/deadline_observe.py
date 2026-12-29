"""Offline V8 verifier. Closed local capsules only. No process identifiers enter the projection."""
import deadline_box as box
import deadline_spec as spec
from deadline_live import RUNTIME, SUPERVISOR
from driver import binding
from panel_public import worker_profile
from readback import reconcile
from recovery_public import observe_worker
from score import gate
from vector_public import ARCHIVE, METER, digest, select
from worker import FIRST, check, choice, decode, encode, sha

M86 = '33fa9c1fbe58eb130f390ce82dc2a49dac9fa890'
MS = 1_000_000
COUNT = 10
PRESSURE = ('low', 'high', 'max', 'oom', 'oom_kill')


def match(x, expected):
    check(encode(x) == encode(expected), 'mismatch or retyping')


def h(value):
    return sha(value.encode())


def serial(v):
    check(type(v) is int and 0 < v < 1 << 64, 'unsigned time or ordinal')
    return v


def ordered(*values):
    a = [serial(t) for t in values]
    check(a == sorted(a), 'clock order')


def worker(role):
    return dict(**worker_profile(role, 2), role=role, slots=1, archive=ARCHIVE)


def inventory(pair, event):
    check(len(pair['workers']) == 2, 'worker count')
    descendants = {serial(pair['supervisor'])}
    records = []
    for i, (role, item) in enumerate(zip(FIRST, pair['workers'], strict=True), 1):
        info = event['legs'][role]['worker']
        actual = observe_worker(info, worker(role))
        match(item['generation'], i)
        match(item['info'], {k: info[k] for k in ('pid', 'birth', 'role', 'weight', 'server', 'archive',
                                                   'slots', 'build', 'params', 'threads', 'context')})
        descendants.update((serial(info['pid']), serial(item['adapter'])))
        records.append(dict(generation=i, **select(actual, ('load_ms', 'verify_ms', 'peak_kib'))))
    check(len(descendants) == 5 and min(descendants) > 1, 'process collision')
    return records


def complete(row, cold, packet, prior):
    result = row['native']
    owner = spec.owner()
    match([result[k] for k in ('status', 'id', 'scope_digest', 'epoch', 'input_digest', 'reuse', 'rust_dispatch')],
          ['ok', row['job'], binding(owner), owner['epoch'], spec.REQUEST, False, True])
    check(set(result['legs']) == set(FIRST), 'incomplete pair')
    proof = reconcile(decode(packet)['state'])
    exact = proof['exact']
    check(proof['source_sha'] == spec.SOURCE and proof['counts'] == prior['counts']
          and {k: str(v) for k, v in proof['minor'].items()} == prior['minor']
          and len(proof['rivals']) == prior['rivals'], 'source drift')
    spans, replies, votes = [], [], []
    for i, role in enumerate(FIRST, 1):
        leg = result['legs'][role]
        info, raw = leg['worker'], leg['result']
        match(leg['generation'], i)
        match(info, cold['native']['legs'][role]['worker'])
        answer = choice(role, packet, raw['raw'])
        usage = decode(raw['raw'])['usage']
        match([raw[k] for k in ('pid', 'request', 'bytes', 'response')],
              [info['pid'], spec.REQUEST, 743, h(raw['raw'])])
        a, b = raw['start_ns'], raw['end_ns']
        ordered(row['origin'], a, b, row['native_ns'])
        match(raw['ms'], (b-a)/MS)
        check(b > a and usage['output_tokens'] == 0, 'native service')
        spans.append((a, b))
        votes.append(answer)
        replies.append(dict(role=role, response=raw['response'], choice=h(answer['choice']),
                            probabilities=h(encode(answer['probabilities'])), confidence=answer['confidence'],
                            equal=raw['response'] == prior['responses'][role], correct=answer['choice'] == exact,
                            start_ns=a-row['origin'], duration_ns=b-a, input_tokens=usage['input_tokens'],
                            output_tokens=usage['output_tokens'], **select(raw, ('peak_kib',))))
    overlap = max(0, min(x[1] for x in spans)-max(x[0] for x in spans))
    check(row['finished'] < row['origin']+180000*MS, 'late healthy entry')
    ordered(row['begin'], row['origin'], row['native_ns'], row['finished'])
    return dict(replies=replies, overlap_ns=overlap, route=gate(*votes),
                both_correct=all(v['correct'] for v in replies),
                submitted_to_return_ns=row['native_ns']-row['origin'],
                through_check_ns=row['finished']-row['origin'],
                **select(result, ('queue_ms', 'elapsed_ms')))


def challenge(row, mode, binary, workers, boots):
    ctx = row['context']
    job = row['job']
    budget = 180000 if job == 2 else 50
    boot = digest(ctx['boot'])
    check(boot not in boots, 'repeated monitor')
    boots.add(boot)
    match(ctx, dict(mode=mode, controller=binary, boot=boot, workers=digest(workers)))
    owner = binding(spec.owner())
    permission = h(encode([spec.SCHEMA, SUPERVISOR, ctx, owner, spec.SOURCE, spec.REQUEST, job, budget, RUNTIME]))
    scope = h('|'.join(('pair', owner, spec.SOURCE, permission, RUNTIME)))
    minted = row['minted']['minted_ns']
    token = h(encode([spec.SCHEMA, SUPERVISOR, ctx, scope, job, budget, spec.REQUEST, minted]))
    match(row['minted'], dict(challenge=token, minted_ns=minted))
    first = row['origin']
    end = first+budget*MS
    notice = row['notice']
    stamp = notice['checked_ns']
    match([notice['id'], notice['challenge'], notice['until_ns'], row['end']], [job, token, end, end])
    ordered(row['begin'], minted, first, row['submitted'], row['written'], row['native_ns'],
            row['finished'], row['released'])
    ordered(first, stamp, row['notice_ns'], row['finished'])
    check(row['written'] < end and type(row['broken']) is bool, 'dispatch race')
    callback = row['callback_ns']
    if callback is not None:
        ordered(row['native_ns'], callback, row['finished'])
    if mode == 'observe' or job == 2:
        check(not row['broken'] and callback is not None, 'lost callback')
        ordered(callback, stamp)
    if row['broken']:
        check(mode == 'signal' and callback is not None and notice['outcome'] == 'expired',
              'broken event')
    if job == 2:
        match([row['eligible_comparison'], row['reaped_ns'], notice['outcome'], notice['responses']],
              [True, None, 'observed', [row['native']['legs'][r]['result']['response'] for r in FIRST]])
        check(row['finished'] < end, 'late warm')
    else:
        match([row['eligible_comparison'], notice['responses']], [False, None])
        match(notice['outcome'], 'expired' if stamp >= end else 'native_timeout')
        if stamp < end:
            check(callback is not None and callback <= stamp, 'early denial')
    return dict(setup_ns=first-row['begin'], issue_ns=row['submitted']-first,
                written_ns=row['written']-first, notice_ns=row['notice_ns']-first,
                observer_check_ns=stamp-first, exit_ns=row['released']-first)


def short(row, mode, monitor):
    data = row['native']
    check(set(data) == {'id', 'status', 'elapsed_ms', 'completed_legs'}, 'missing refusal or leaked legs')
    match([data['id'], data['status']], [3, 'timeout'])
    check(type(data['completed_legs']) is int and 0 <= data['completed_legs'] < 2, 'legs')
    t = row['origin']
    native = row['native_ns']-t
    first = min(native, monitor['notice_ns']) if mode == 'signal' else native
    ordered(row['native_ns'], row['reaped_ns'], row['finished'])
    check(type(data['elapsed_ms']) is int and 0 <= data['elapsed_ms']*MS <= native, 'native clock')
    return dict(**monitor, native_ns=native, native_elapsed_ms=data['elapsed_ms'],
                completed_legs=data['completed_legs'], denial_ns=first, reported=data['status'],
                outcome=row['notice']['outcome'], over_ns=max(0, first-50*MS), early=first < 50*MS,
                before_native=first < native, gone_ns=row['reaped_ns']-t, checked_ns=row['finished']-t,
                callback=row['callback_ns'] is not None, broken=row['broken'])


def records(rows, mode, packet, prior, binary, boots):
    check(len(rows) == 4*COUNT, 'missing cycle')
    answer = []
    prev = 1
    for i in range(COUNT):
        cold, warm, stop, close = rows[4*i:4*i+4]
        match([r['cycle'] for r in (cold, warm, stop, close)], [i+1]*4)
        match([r['job'] for r in (cold, warm, stop)], [1, 2, 3])
        match(sorted(close), ['closed', 'cycle'])
        ordered(prev, cold['begin'], cold['finished'], warm['begin'], warm['released'],
                stop['begin'], stop['released'], close['closed'])
        workers = inventory(cold['pair'], cold['native'])
        key = warm['context']['workers']
        meter = [challenge(r, mode, binary, key, boots) for r in (warm, stop)]
        answer.append(dict(ordinal=i+1, workers=workers, wall_ns=close['closed']-cold['begin'],
                           cold=complete(cold, cold, packet, prior),
                           warm=dict(**complete(warm, cold, packet, prior), **meter[0]),
                           short=short(stop, mode, meter[1])))
        prev = close['closed']
    return answer


def read(path):
    check(path.is_file() and path.resolve() == path, 'scope')
    return path.read_bytes()


def position(root, name, revision, binary, release, packet, prior, parents, boots):
    loc = root/'ft25'/('deadline_'+name)
    raw = read(loc/'stamp')
    stamp = decode(raw)
    data = read(loc/'measurement')
    required = (encode(box.material(name, binary, packet))+'\n').encode()
    check(read(loc.with_name(loc.name+'.material')) == required and data.endswith(b'\n'), 'frame or input')
    mode = name.split('_')[0]
    pins = box.code(revision, binary)
    match(pins, box.code(M86, binary))
    meter = decode(read(loc/'meter'))
    match([stamp[k] for k in ('name', 'plan', 'checkout', 'release', 'parents', 'code', 'material',
                              'exit', 'meter', 'measurement')],
          [name, box.CONTROL, revision, release, parents, pins, sha(required), 0, meter, sha(data)])
    match([meter['survivors'], meter['exit'], stamp['pressure']['oom'], stamp['pressure']['oom_kill']],
          [0, 0, 0, 0])
    check(meter['samples'] > 0 and serial(meter['sampled_tree_kib']) > 0, 'no meter')
    cycles = records([decode(x) for x in data.splitlines()], mode, packet, prior, binary, boots)
    check(sum(r['wall_ns'] for r in cycles) <= (meter['arm_wall_ms']+.001)*MS, 'overlap')
    parents.append(sha(raw))
    return dict(position=name, archive=sha(data), material=sha(required), stamp=sha(raw),
                cycles=cycles, pressure=select(stamp['pressure'], PRESSURE), meter=select(meter, METER))
