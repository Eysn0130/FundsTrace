"""Serialize only a rejected, reconciled diagnostic. No eligibility or score."""
from copy import deepcopy
import hashlib
import math
from pathlib import Path
import re
import sys

from delivery_join import APPROVED
from publish_replay import BASE, CONTROL, FIELDS, RUNTIME, leaves
from readback_v1 import check, decode, encode, pin
from rejected import CUT, LIMIT, run


def inspect(doc):
    permitted = {
        ('version', 'ft25-rejected-stream-1'), ('stage', CUT),
        ('review_reason', 'input_over_budget'), ('name', 'route_bounds'),
        ('identity_encoding', 'synthetic-order-v1'),
        ('frozen_observer', 'incomplete_stream'), ('mode', 'pinned'),
        ('name', 'pinned_ab'), ('name', 'pinned_ba'),
    }
    fields = set('''complete_body complete_chats_before_cut cutoff decode_rate decode_s
        generated limit_bytes observed_bytes prefill_rate prefill_s prefix_sha256 reused
        review_stage_native_response_over_budget timed frozen_observer eligible_for_speedup'''.split())
    for name, expected in {**CONTROL, **APPROVED}.items():
        path = BASE / ('ft25_' + name + '.json')
        check(pin(path) == expected, 'changed vocabulary')
        for key, value in leaves(decode(path.read_bytes())):
            fields.add(key)
            if type(value) is str:
                permitted.add((key, value))
    check(doc['version'] == 'ft25-rejected-stream-1' and doc['mode'] == 'pinned'
          and doc['adapter']['executable'] == RUNTIME and doc['eligible_for_speedup'] is False
          and doc['frozen_observer'] == 'incomplete_stream', 'unrecognized rejection')
    size = 0
    for key, value in leaves(doc):
        check(key in fields, 'unrecognized field')
        if type(value) is str:
            check((key, value) in permitted or re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', value),
                  'unrecognized string')
        elif type(value) in (int, float):
            check(math.isfinite(value) and abs(value) < 2**53, 'measurement')
        else:
            check(value is None or type(value) is bool, 'scalar')
        size += 1
    cut = 0
    for case in doc['cases'].values():
        check(not case['adoptions'] and case['score'] is None and
              case['outcome']['gate_passed'] is False, 'authority')
        if 'cutoff' in case:
            cut += 1
            proof = case['cutoff']
            review = case['two']['review']
            resp = case['two']['posts'][-1]['response']
            check('done' not in resp and 'timings' not in resp and 'usage' not in resp and
                  resp['error'] is None and resp['finish'] is None and
                  resp['size'] == resp['chunk_bytes'] == LIMIT+1 and
                  review['review_reason'] == 'input_over_budget' and
                  case['outcome']['status'] == 'incomplete' and
                  proof['limit_bytes'] == LIMIT and proof['observed_bytes'] == LIMIT+1
                  and proof['complete_body'] is False and review['stage'] == CUT
                  and not review['terminal_match'] and not case['outcome']['complete_investigation']
                  and 'sha256' not in resp and resp['prefix_sha256'] == proof['prefix_sha256']
                  and resp['chunk_digest'] == proof['prefix_sha256'], 'partial response')
    check(cut > 0, 'no bounded read')
    return size


def project(raw):
    doc = deepcopy(raw)
    adapter = doc['adapter']
    supervisor = adapter['parent']
    aliases = {}
    roles = {}
    cli = {}
    count = 2
    adapter.update(pid=900, parent=1000)
    for i, worker in enumerate(doc['workers'], 1):
        key = tuple(worker[k] for k in FIELDS)
        check(key not in aliases and worker['pid'] not in roles and worker['parent'] == supervisor,
              'ambiguous worker')
        roles[worker['pid']] = (i, worker['role'])
        aliases[key] = dict(pid=1000+i, born_ticks=2000+i, port=3000+i, parent=1000)
        worker.update(aliases[key])
        count += 4
    for arm in adapter['arms']:
        for placement in arm['placements']:
            i, role = roles[placement['pid']]
            check(role == placement['role'], 'role')
            placement['pid'] = 1000+i
            count += 1
    for case in doc['cases'].values():
        for arm in ('single', 'two'):
            for post in case[arm]['posts']:
                key = tuple(post[k] for k in FIELDS)
                check(post['role'] == roles[post['pid']][1], 'worker role')
                post.update(aliases[key])
                count += 4
                if 'cli' in post:
                    child = post['cli']
                    check(set(child) == {'pid', 'parent', 'born_ticks'} and
                          child['parent'] == supervisor, 'CLI')
                    n = cli.setdefault((child['pid'], child['born_ticks']), len(cli)+1)
                    child.update(pid=4000+n, born_ticks=5000+n, parent=1000)
                    count += 3
        if 'cutoff' in case:
            end = case['two']['posts'][-1]['response']
            end['prefix_sha256'] = end.pop('sha256')
    check(count == sum(k in FIELDS and type(v) is int for k, v in leaves(doc)),
          'unmapped identity')
    doc['identity_encoding'] = 'synthetic-order-v1'
    doc['unprojected_sha256'] = hashlib.sha256((encode(raw) + '\n').encode()).hexdigest()
    inspect(doc)
    return doc


if __name__ == '__main__':
    print(encode(project(run(Path(sys.argv[1]), sys.argv[2]))))
