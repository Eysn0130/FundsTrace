"""Audit a closed Lite observation offline. No raw source, service ID or model body is exported."""
from itertools import permutations
import json
from pathlib import Path
import re
import subprocess
import sys

import lite_box
from kb_guard import (ASK, CAP, EMBED, INDEX, INPUTS, NATIVE, PINNED, SOURCE, binding, check,
                      decode, encode, expected, proof, seal, sha)
from readback_v1 import pin
from vector_public import METER, PREFIX, digest, select
from wave_public import MEMORY, worker

SEARCH = 'search_knowledge'
STAGES = ('stage', 'ready') + ('uploaded', 'chunks')*3 + ('candidate', 'cold_verified')


def code(revision):
    check(re.fullmatch('[0-9a-f]{40}', revision), 'revision')
    files = list(lite_box.LAB)+['kb_build.py', 'kb_stage.py']+[
        'ft25/'+f for f in (*lite_box.ADD, *lite_box.DRIVER, 'lite_box.py')]
    return {Path(f).name: sha(subprocess.check_output(['git', 'show', revision+':'+PREFIX+f]))
            for f in files}


def representations(items):
    # Whitelist exact producer representations. No changes to text, order or model.
    values = [list(items)] + ([items[0]] if len(items) == 1 else [])
    choices = set()
    for v in values:
        for extra in ({}, {'encoding_format': 'float'}):
            data = dict(model=EMBED, input=v, **extra)
            choices.update(proof(dict(entries)) for entries in permutations(data.items()))
    return choices


def dispatch(event, scope, request, residents, cap):
    receipt = event['receipt']
    ident = binding(scope)
    check(event['generation'] == ident == receipt['scope_digest'] and
          receipt['epoch'] == scope['epoch'] and receipt['status'] == 'ok' and
          receipt['rust_dispatch'] is True and receipt['reuse'] is False and
          receipt['request'] == request == receipt['input_digest'], 'dispatch identity')
    pair = receipt['generation']
    slot = receipt['worker']
    check(type(pair) is int and slot['role'] == EMBED and
          (pair in residents or all(v['pid'] != slot['pid'] for v in residents.values()))
          and residents.setdefault(pair, slot) == slot, 'worker changed')
    timing = select(receipt, ('ms', 'queue_ms', 'elapsed_ms'))
    check(0 < timing['ms'] and timing['queue_ms']+timing['ms'] <= timing['elapsed_ms']+.01
          and timing['elapsed_ms'] <= cap, 'native clock')
    return dict(scope=ident, worker=list(residents).index(pair)+1, request=request,
                response=digest(receipt['response']), **timing)


def operation(rows, n, residents):
    lane = 'lookup' if n else 'index'
    remaining = expected(lane, n)
    a, *middle, end = rows
    check((a['kind'], end['kind']) == (('lookup_start', 'lookup_end') if n else
          ('import_start', 'import_end')), 'boundaries')
    if n:
        check(a['ordinal'] == end['ordinal'] == n and
              a['request'] == proof([SEARCH, dict(query=ASK[n-1], limit=3)])
              and len(end['calls']) == 1, 'search')
    steps = [r['stage'] for r in middle if r['kind'] == 'progress']
    check(tuple(x for x in steps if x != 'processing') == (() if n else STAGES)
          and (not n or not steps), 'application stages')
    complete = [r for r in middle if r['kind'] != 'progress']
    gone = complete.pop()
    check(gone['kind'] == 'revoke' and gone['ordinal'] == n and
          gone['generation'] == binding(seal(n)) and gone['delivered'] == len(remaining)
          and len(complete) == 2*len(end['calls']), 'grant or reply coverage')
    out = []
    for i, call in enumerate(end['calls']):
        model, read = complete[2*i:2*i+2]
        counts = model['inputs']
        check(model['kind'] == 'model' and read['kind'] == 'relay_read' and
              model['ordinal'] == read['ordinal'] == n and 0 < len(counts) <= len(remaining)
              and len(counts) == read['count'] and all(type(v) is int and v > 0 for v in counts)
              and sum(counts) <= 2048, 'ordinal or batch')
        items, remaining = remaining[:len(counts)], remaining[len(counts):]
        check(model['texts'] == proof(items) and model['transport'] in representations(items),
              'transport transformation')
        request = proof(dict(model=EMBED, input=items))
        r = dispatch(model, seal(n), request, residents, CAP[lane])
        check(read['response'] == r['response'] and call['code'] == 200 and
              call['bytes'] > 0 and 0 <= call['ms'] <= CAP[lane], 'delivery')
        out.append(dict(**r, relay_wire=digest(call['wire']), relay_model=model['transport'],
                        relay=select(call, ('bytes', 'ms', 'code')), tokens=counts))
    elapsed = round((end['ns']-a['ns'])/1e6, 6)
    check(not remaining and 0 < elapsed and
          sum(x['elapsed_ms'] for x in out) <= elapsed+.1 and
          (gone['ns']-a['ns']) <= (180000 if n else CAP[lane])*10**6, 'lost input or deadline')
    result = dict(ordinal=n, calls=out, ms=elapsed)
    if n:
        matches = end['matches']
        check(len(matches) == len(INDEX) and all(type(v) is int and 0 <= v < 1000 for v in matches)
              and end['source_present'] is (matches[n-1] > 0)
              and end['unique_source'] is (matches[n-1] == 1 and all(v <= 1 for v in matches)),
              'source observation')
        result.update(matches=matches, source_present=end['source_present'],
                      unique_source=end['unique_source'], request=a['request'])
    return result


def validate(rows):
    check(all(type(r['ns']) is int and r['ns'] >= 0 for r in rows)
          and all(a['ns'] <= b['ns'] for a, b in zip(rows, rows[1:])), 'time')
    events = [r['kind'] for r in rows]
    fixed = ['open', 'import_start', 'import_end', 'duplicate_denied', 'cold_open', 'cold_verified',
             'lookup_start', 'lookup_end', 'lookup_start', 'lookup_end', 'lookup_start', 'lookup_end',
             'engine_closed', 'worker', 'closed']
    where = [i for i, kind in enumerate(events) if kind in fixed]
    check([events[i] for i in where] == fixed and where[0] == 0 and
          all(v+1 == where[j+1] for j, v in enumerate(where[:-1]) if j not in (1, 6, 8, 10))
          and where[-1] == len(rows)-1 and rows[0]['source'] == SOURCE and
          rows[0]['profile'] == NATIVE and rows[0]['supervisor'] == PINNED, 'coverage')
    residents = {}
    results = [operation(rows[where[i]:where[i+1]+1], n, residents)
               for n, i in enumerate((1, 6, 8, 10))]
    denied = rows[where[3]]
    check(denied['unchanged'] is True and denied['calls'] == len(results[0]['calls']) and
          rows[where[5]]['unchanged'] is True and rows[-3]['calls'] == len(ASK) and
          rows[-1]['head_unchanged'] is True, 'changed head or extra request')
    originals = [dict(original=sha(s.encode()), chunk=sha(s.encode())) for s in INPUTS]
    check(all(rows[where[i]]['originals'] == originals for i in (5, 7, 9, 11)), 'original reread')
    state = rows[-2]
    check(state['footprint']['binary'] == PINNED and state['footprint']['mode'] == 'serial'
          and len(residents) == state['state']['starts'], 'supervisor')
    proofs = [worker(w, i) for i, w in enumerate(residents.values(), 1)]
    check(len({w['params'] for w in proofs}) == 1, 'worker settings')
    cold = round((rows[where[5]]['ns']-rows[where[4]]['ns'])/1e6, 6)
    return dict(operations=results, originals=originals, workers=proofs, cold_reopen_ms=cold,
                source_present=sum(r['source_present'] for r in results[1:]),
                unambiguous=sum(r['unique_source'] for r in results[1:]), offered=len(ASK),
                native_batches=sum(len(r['calls']) for r in results),
                duplicate_denied=True, head_unchanged=True, business_verification=None)


def run(root, name):
    check(root.resolve() == root and root.is_absolute() and re.fullmatch('lite_[a-z0-9_]{1,24}', name),
          'observation location')
    out = root/'ft25'/name
    check(out.resolve() == out, 'trial root')
    stamp = decode((out/'stamp').read_bytes())
    meter = select(decode((out/'meter').read_bytes()), METER)
    pressure = select(stamp['pressure'], MEMORY)
    ref = lite_box.P/'evidence/ft25_lite_build.json'
    approval = decode(ref.read_bytes())
    check(stamp['name'] == name and stamp['source'] == SOURCE and stamp['profile'] == NATIVE and
          stamp['approval'] == pin(ref) and stamp['runtime'] == approval['runtime'] and
          stamp['app'] == lite_box.git('rev-parse', lite_box.UPSTREAM+':app') and
          stamp['unchanged'] is True and stamp['code'] == {**code(stamp['checkout']), 'ft-lab': PINNED}
          and select(stamp['meter'], METER) == meter and stamp['exit'] == meter['survivors']
          == meter['exit'] == pressure['oom'] == pressure['oom_kill'] == 0, 'invalid manifest')
    data = (out/'events').read_bytes()
    check(sha(data) == stamp['events'], 'changed observation')
    result = validate([decode(r) for r in data.splitlines()])
    return dict(profile=NATIVE, source=SOURCE, stamp=pin(out/'stamp'), events=sha(data),
                checkout=stamp['checkout'], code=stamp['code'], meter=meter, pressure=pressure,
                build=stamp['approval'], **result)


if __name__ == '__main__':
    print(json.dumps(run(Path(sys.argv[1]), sys.argv[2]), allow_nan=False, indent=2))
