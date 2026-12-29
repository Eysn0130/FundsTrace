"""Supplemental CPU cost from the public M22 meter. Never rescales the scorer."""
import math
from pathlib import Path
import random
import sys

from panel_public import (M22, METER, SUPERVISOR, THREADS, check, decode, digest,
                          encode, holdout, select, sha, worker_profile)
from worker import FIRST


def interval(pairs):
    if len(pairs) < 3:
        return None
    rng = random.Random(0xF7ABA)
    n = len(pairs)
    values = sorted(sum(pairs[rng.randrange(n)] for _ in pairs) for _ in range(4000))
    return dict(delta=round(sum(pairs), 4), lo95=round(values[99], 4), hi95=round(values[3899], 4))


def costs(data):
    check(data['version'] == 'ft25-panel-cost/1' and data['candidate'] == M22
          and data['supervisor'] == SUPERVISOR and type(data['development']) is bool, 'schema')
    sizes = holdout.cohorts(0 if data['development'] else 3)
    plan = holdout.schedule(sizes)
    rows = data['receipts']
    check(len(rows) == len(plan) == len(set(digest(x['chain']) for x in rows))
          and data['chain'] == rows[-1]['chain'] and set(data['modes']) == set(THREADS), 'chain')
    groups = {k: [0.0]*len(sizes) for k in THREADS}
    for arm, item in zip(plan, rows, strict=True):
        mode = arm['mode']
        expected = {r: worker_profile(r, n) for r, n in zip(FIRST, THREADS[mode], strict=True)}
        check(data['profiles'][mode] == expected and
              [v['role'] for v in item['workers']] == list(FIRST), 'worker')
        m = select(item['meter'], METER)
        # The guardian waits for the isolated child and samples only its PID namespace.
        check(m['survivors'] == m['exit'] == 0 and m['cpu_s'] > 0 and m['samples'] > 0
              and m['arm_wall_ms'] > 0 and m['sampled_tree_kib'] >= m['sampled_servers_kib'] > 2000000,
              'incomplete process tree')
        groups[mode][arm['group']] += m['cpu_s']
    result = {}
    for mode, group in groups.items():
        v = data['modes'][mode]
        selected = [x['meter'] for a, x in zip(plan, rows, strict=True) if a['mode'] == mode]
        count = v['both_correct']
        check(type(count) is int and 0 <= count <= v['packets'] == sum(sizes)*2 == sum(v['routes'].values())
              and count == sum(v['by_kind_correct'].values()) and len(selected) == v['runs'] == len(group)*2
              and v['adoptions'] == 0 and math.isfinite(v['cpu_s']) and v['cpu_s'] >= 0
              and v['max_tree_kib'] == max(m['sampled_tree_kib'] for m in selected), 'denominator')
        total = sum(group)
        delta = [y-x for x, y in zip(groups['control'], group, strict=True)]
        result[mode] = dict(outer_s=v['cpu_s'], waited_child_s=round(total, 6),
            child_s_per_both_correct=round(total/count, 4) if count else None,
            child_s_per_proposal_verified=round(total/v['verified_proposals'], 4) if v['verified_proposals'] else None,
            child_total_s_vs_control=interval(delta) if mode != 'control' else None,
            peak_anon_kib=max(m['sampled_anon_kib'] for m in selected),
            major_faults=sum(m['major_faults'] for m in selected))
    return result


def read(file, expected):
    raw = file.read_bytes()
    check(sha(raw) == digest(expected), 'public pin')
    return costs(decode(raw))


if __name__ == '__main__':
    file, expected = sys.argv[1:]
    print(encode(read(Path(file), expected)))
