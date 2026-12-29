"""Public M31 relay handoff. Verify the unedited observer first, then project process aliases."""
import json
from pathlib import Path
import re
import subprocess
import sys

import relay_readback as original
from driver import binding
from readback_v1 import SERVER, check, decode, encode, pin, sha
from retrieve_v2 import DOCS, MODEL, PINNED, authority, corpus, payload, proof
from vector_public import ARCHIVE, METER, PIN, PREFIX, digest, select
from wave_public import MEMORY, worker

M31 = '86a5bc5096dfd14b0c8f2bbf7f999e822e231e01'
PROFILE = 'ft25-relay/5'
DENIALS = [401, 404, 403, 403, 502, 502]


def required():
    names = list(original.LAB)+['ft25/'+v for v in (*original.ADD, 'relay_box.py', 'relay_v5.py')]
    pairs = {Path(n).name: sha(subprocess.check_output(['git', 'show', M31+':'+PREFIX+n])) for n in names}
    return {**pairs, 'ft-lab': PINNED, 'relay.py': original.RELAY, 'models.py': original.MODELS}


def validate_step(v, spec, used):
    check(encode(v['spec']) == encode(spec), 'changed order')
    s = corpus(spec[3])
    for kind, leg in zip(('source', 'query'), v['legs'], strict=True):
        stop = bool(spec[-1] and kind == 'query')
        req = sha(payload(spec, kind).encode())
        auth = authority(spec, kind)
        check(leg['scope'] == binding(auth['scope']) and leg['source'] == proof(s) == auth['source']
              and leg['request'] == req and kind == leg['kind'] and leg['withdrawn'] is stop,
              'wrong scope or model input')
        check(type(leg['worker']) is int and leg['worker'] > 0 and
              leg['response'] == digest(leg['response']) and leg['wire_status'] == (502 if stop else 200)
              and (leg['delivered'] is None if stop else leg['delivered'] == leg['response'])
              and leg['negative'] == DENIALS and
              leg['summary'] == dict(count=5, failed=4+int(stop), inflight=0, embedding=3, wiki=1, dsh=1),
              'unauthorized release or changed refusal')
        used.add(leg['worker'])
        check(len(leg['tokens']) == 3 and sum(leg['tokens']) <= 2048 and
              all(type(t) is int and t > 0 for t in leg['tokens']), 'token budget')
        m = select(leg, ('native_ms', 'queue_ms', 'elapsed_ms', 'relay_ms'))
        check(0 < m['native_ms'] and m['native_ms']+m['queue_ms'] <= m['elapsed_ms']+.01
              and m['elapsed_ms'] <= m['relay_ms']+.1 and m['relay_ms'] < 240000, 'clock')
    check(len(v['ranks']) == len(v['citations']) == (0 if spec[-1] else 3), 'retracted or missing answer')
    correct = 0
    for i, row in enumerate(v['ranks']):
        check(all(type(j) is int for j in row) and sorted(row) == [0, 1, 2] and
              v['citations'][i] == sha(s[row[0]].encode()), 'rival or citation drift')
        correct += int(DOCS[i] == s[row[0]])
    return correct


def validate(data):
    check(data['profile'] == PROFILE and data['candidate'] == M31 and data['code'] == required() and
          re.fullmatch('[0-9a-f]{40}', data['checkout']) and data['name'] == 'relay_first',
          'wrong observation')
    original.code(dict(code=data['code'], checkout=data['checkout']))
    for key in ('stamp', 'events', 'observer'):
        digest(data[key])
    used = set()
    hits = sum(validate_step(row, spec, used) for row, spec in zip(data['steps'], original.STEPS, strict=True))
    check(used == set(range(1, 1+len(data['workers']))), 'unused worker')
    for i, w in enumerate(data['workers'], 1):
        check(w['ordinal'] == i and w['role'] == original.EMBED and w['model'] == MODEL and
              w['server'] == SERVER and w['build'] == PIN and w['archive'] == ARCHIVE and
              w['threads'] == 4 and w['slots'] == 1 and w['context'] == 8192,
              'placement or weight')
        digest(w['params'])
        select(w, ('verify_ms', 'load_ms', 'peak_kib'))
    check(len({w['params'] for w in data['workers']}) == 1, 'profile drift')
    meter = select(data['meter'], METER)
    p = select(data['pressure'], MEMORY)
    legs = [v for row in data['steps'] for v in row['legs']]
    check(meter['exit'] == meter['survivors'] == p['oom'] == p['oom_kill'] == 0 and
          sum(v['relay_ms'] for v in legs) <= meter['arm_wall_ms'] and
          data['correct'] == hits and data['offered'] == 12 and len(legs) == 10 and
          data['negative_http'] == sum(len(v['negative']) for v in legs) == 60 and
          data['withheld_after_inference'] == sum(v['withdrawn'] for v in legs) == 1
          and data['business_verification'] is None, 'denominator')
    return dict(native=len(legs), correct=hits, prompts=sum(sum(v['tokens']) for v in legs),
                queue_s=round(sum(v['queue_ms'] for v in legs)/1000, 6),
                native_s=round(sum(v['native_ms'] for v in legs)/1000, 6),
                response_s=round(sum(v['relay_ms'] for v in legs)/1000, 6),
                wall_s=round(meter['arm_wall_ms']/1000, 6))


def project(root, name):
    check(name == 'relay_first', 'unregistered position')
    base = root/'ft25'
    ref = original.run(root, name)
    saved = (base/(name+'.json')).read_bytes()
    check(saved == (json.dumps(ref, indent=2, allow_nan=False)+'\n').encode(), 'original readback')
    stamp = ref['stamp']
    path = base/name
    raw = (path/'relay').read_bytes()
    check(sha(raw) == stamp['sha256'], 'capture changed')
    rows = list(map(decode, raw.splitlines()))
    status = rows.pop()
    work = ref['workers']
    workers = [worker(w, i) for i, w in enumerate(work.values(), 1)]
    check(len(work) == len({w['pid'] for w in work.values()}) == status['state']['starts']
          and all(type(g) is int and g > 0 and type(w['pid']) is int and w['pid'] > 0
                  and re.fullmatch('[1-9][0-9]{0,19}', w['birth']) for g, w in work.items()),
          'missing process birth or alias collision')
    steps = []
    for r, verified in zip(rows, ref['steps'], strict=True):
        legs = []
        for v in verified['legs']:
            k = v['kind']
            event = r[k]['receipt']
            j = event['generation']
            check(event['worker'] == work[j] and event['request'] == v['rust']['request'] and
                  event['response'] == v['rust']['response'] and event['status'] == 'ok' and
                  event['reuse'] is False and event['rust_dispatch'] is True, 'worker coverage')
            legs.append(dict(kind=k, worker=list(work).index(j)+1, request=digest(event['request']),
                response=digest(event['response']), scope=v['scope'], source=v['source'],
                withdrawn=v['withdrawn'], wire_status=v['status'], delivered=v['delivered'],
                tokens=v['count'], negative=v['negative'], summary=v['summary'],
                native_ms=event['ms'], relay_ms=v['elapsed_ms'],
                **select(event, ('queue_ms', 'elapsed_ms'))))
        steps.append(dict(spec=verified['spec'], legs=legs, ranks=verified['ranks'],
                          citations=verified['citations']))
    result = dict(profile=PROFILE, name=name, candidate=M31, checkout=stamp['checkout'],
                  stamp=pin(path/'stamp'), events=sha(raw), observer=sha(saved), code=stamp['code'],
                  workers=workers, meter=select(stamp['meter'], METER), pressure=select(stamp['pressure'], MEMORY),
                  steps=steps, offered=ref['authorized_released'], correct=ref['correct'],
                  negative_http=ref['negative_http'], withheld_after_inference=ref['rejected_after_inference'],
                  business_verification=None)
    validate(result)
    return result


if __name__ == '__main__':
    if sys.argv[1] == 'verify':
        data = Path(sys.argv[2]).read_bytes()
        obj = decode(data)
        check(data == (encode(obj)+'\n').encode(), 'noncanonical')
        print(sha(data), encode(validate(obj)))
    else:
        print(encode(project(Path(sys.argv[1]), sys.argv[2])))
