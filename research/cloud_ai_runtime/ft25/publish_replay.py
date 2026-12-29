"""Privacy projection after full local reconciliation of an M27 replay."""
from copy import deepcopy
import hashlib
import math
from pathlib import Path
import re
import sys

from metrics import trial
from readback_v1 import check, decode, encode, pin
from summary import run

BASE = Path(__file__).parent.parent / 'evidence'
CONTROL = {
    'registered_ab': '58fd22e0ab7f5e08814235014280488bb4a2ba3479dc9c9e88bb153de1e80b2b',
    'registered_ba': 'ef5716055ebaa8ec2c4520b4edf195d134e7b0c35ef792c2bd453766d330a3d1',
}
RUNTIME = '2f4194751c8ae261f007314c2690cb1cf4a13582d257da90c301057d763b9f81'
FIELDS = ('pid', 'born_ticks', 'port', 'parent')
EXTRA = set('''adapter actions bindings arms responses calls placements mode executable mask
               control_elapsed_ms per_action_ms trace_sha256 charged_mib ft25-runtime
               bridge_v2.py n min p50 p95 max mean count'''.split())


def leaves(obj, key=''):
    if type(obj) is dict:
        for k, child in obj.items():
            yield k, None
            yield from leaves(child, k)
    elif type(obj) is list:
        for item in obj:
            yield from leaves(item, key)
    else:
        yield key, obj


def inspect(doc):
    """Review every field and scalar against the immutable public control vocabulary."""
    keys = set(EXTRA)
    choices = {('review_reason', 'review_vote_unmeasured')}
    for name, expected in CONTROL.items():
        path = BASE / ('ft25_' + name + '.json')
        check(pin(path) == expected, 'control vocabulary changed')
        for key, value in leaves(decode(path.read_bytes())):
            keys.add(key)
            if type(value) is str:
                choices.add((key, value))
    check(doc['mode'] in ('reference', 'pinned') and
          doc['name'] == doc['mode'] + ('_ab' if doc['order'][0] == 'window' else '_ba'),
          'unreviewed experiment')
    choices.update((k, doc[k]) for k in ('mode', 'name'))
    count = 0
    for key, value in leaves(doc):
        check(key in keys, 'unreviewed field')
        if type(value) is str:
            check((key, value) in choices or re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', value),
                  'unreviewed string')
        elif type(value) in (int, float):
            check(math.isfinite(value) and abs(value) < 2**53, 'unexpected magnitude')
        else:
            check(value is None or type(value) is bool, 'unexpected type')
        count += 1
    return count


def project(original):
    check(original['adapter']['executable'] == RUNTIME and
          original['code']['ft25-runtime'] == RUNTIME, 'wrong controller')
    metrics = trial(original)
    inspect(original)
    doc = deepcopy(original)
    w = doc['workers']
    a = doc['adapter']
    check(len({row['pid'] for row in w}) == len(w) and
          all(row['parent'] == a['parent'] and row['pid'] not in (a['pid'], a['parent'])
              for row in w), 'ambiguous process')
    identity = {tuple(row[f] for f in FIELDS): i for i, row in enumerate(w, 1)}
    roles = {row['pid']: (i, row['role']) for i, row in enumerate(w, 1)}

    def replace(row):
        i = identity[tuple(row[f] for f in FIELDS)]
        check(row['role'] == w[i - 1]['role'], 'wrong worker')
        row.update(pid=1000 + i, born_ticks=2000 + i, port=3000 + i, parent=1000)

    cli = {}
    replaced = len(w) * len(FIELDS) + 2
    for case in doc['cases'].values():
        for arm in ('single', 'two'):
            for post in case[arm]['posts']:
                replace(post)
                replaced += len(FIELDS)
                if 'cli' in post:
                    child = post['cli']
                    check(set(child) == {'pid', 'parent', 'born_ticks'} and
                          child['parent'] == a['parent'], 'unexpected CLI identity')
                    key = (child['pid'], child['born_ticks'], child['parent'])
                    j = cli.setdefault(key, len(cli) + 1)
                    child.update(pid=4000 + j, born_ticks=5000 + j, parent=1000)
                    replaced += 3
    for row in w:
        replace(row)
    for arm in a['arms']:
        for placement in arm['placements']:
            i, role = roles[placement['pid']]
            check(role == placement['role'], 'wrong placement')
            placement['pid'] = 1000 + i
            replaced += 1
    check(sum(k in FIELDS and type(v) is int for k, v in leaves(doc)) == replaced,
          'unmapped identity')
    a.update(pid=900, parent=1000)
    check(trial(doc) == metrics, 'changed metrics')
    doc['identity_encoding'] = 'synthetic-order-v1'
    doc['unprojected_sha256'] = hashlib.sha256((encode(original) + '\n').encode()).hexdigest()
    return doc


def validate(projected):
    """Verify all aliases, references and non-identity metrics without access to a PID."""
    doc = deepcopy(projected)
    check(doc.pop('identity_encoding') == 'synthetic-order-v1' and
          re.fullmatch('[0-9a-f]{64}', doc.pop('unprojected_sha256')), 'unbound projection')
    total = inspect(doc)
    trial(doc)
    a = doc['adapter']
    check(a['mode'] == doc['mode'] and a['executable'] == RUNTIME == doc['code']['ft25-runtime']
          and a['pid'] == 900 and a['parent'] == 1000 and a['bindings'] == 4, 'controller')
    table = {}
    for i, row in enumerate(doc['workers'], 1):
        ident = tuple(row[k] for k in FIELDS)
        check(ident == (1000+i, 2000+i, 3000+i, 1000), 'worker alias')
        table[ident] = (row['role'], row['case'], row['arm'])
    seen = {}
    for case in doc['cases'].values():
        for arm in ('single', 'two'):
            for post in case[arm]['posts']:
                role, key, launched = table[tuple(post[k] for k in FIELDS)]
                check(role == post['role'] and case is doc['cases'][key] and
                      (launched == arm or (role == 'd1-2b' and launched == 'single' and
                                           arm == 'two')), 'wrong reference')
                if 'cli' in post:
                    child = post['cli']
                    j = seen.setdefault(child['pid'], len(seen)+1)
                    check(child == dict(pid=4000+j, born_ticks=5000+j, parent=1000),
                          'unmapped CLI')
    placed = set()
    for arm in a['arms']:
        for w in arm['placements']:
            i = w['pid'] - 1000
            ref = (w['pid'], 2000+i, 3000+i, 1000)
            check(ref not in placed and
                  table[ref] == (w['role'], arm['case'], arm['arm']), 'wrong deployment')
            mask = [0, 1, 2, 3] if doc['mode'] == 'pinned' and w['role'] == 'qwen35-9b' else list(range(5))
            check(w['mask'] == mask, 'placement')
            placed.add(ref)
    check(placed == table.keys(), 'unaccounted worker')
    return total


def publish(root, name):
    raw = run(root, name)
    local = root / 'ft25' / (name + '.json')
    check(local.read_bytes() == (encode(raw) + '\n').encode(), 'local readback mismatch')
    doc = project(raw)
    check(doc['unprojected_sha256'] == pin(local), 'wrong commitment')
    validate(doc)
    return (encode(doc) + '\n').encode()


if __name__ == '__main__':
    sys.stdout.buffer.write(publish(Path(sys.argv[1]), sys.argv[2]))
