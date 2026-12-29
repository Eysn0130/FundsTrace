"""Privacy-restricted publication check around the unchanged M22 collection and scorer.

The commitment check needs only the published object and current artifact
digests. Publication requires a closed chain and the original post-run reveal.
Never include the private seed, prompts, labels, decisions or local processes.
"""
from collections import Counter
from pathlib import Path
import math
import re
import subprocess
import sys

P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P))
import holdout
import paired_summary
import score
from worker import FIRST, check, decode, encode, sha
from vector_public import METER, digest, select

M22 = '45d5ddae4a68d3425ce01b1b5a3a8c856db098af'
SUPERVISOR = '4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3'
ROOT = 'research/cloud_ai_runtime/'
WEIGHTS = {'d1-2b': 'adca5789ad30ae6027e8e936749bb9f19673097492ab26fa1c5b69643ca50b4b',
           'd3-nano': 'a4d7563d9622a4c34cc7276a3381c3e27a25bbf8d4c0f5ee2f1404fc89ce2ab9'}
THREADS = {'control': (4, 4), 'serial': (4, 4), 'paired13': (1, 3), 'paired': (2, 2)}
KEYS = {'version', 'development', 'head', 'code', 'inputs', 'oracle', 'commitment',
        'prepare_ms', 'blocks', 'packets', 'groups', 'slices', 'arms'}
CURRENCIES = {'CNY', 'EUR', 'GBP', 'JPY', 'USD'}
ROUTES = {'disagree', 'weak_abstain', 'abstain', 'weak', 'proposal'}
KINDS = {'column', 'trace', 'mirror'}
FIELDS = ('tokens', 'digest', 'choice', 'confidence', 'probabilities', 'ok')


def exact(x, y):
    check(encode(x) == encode(y), 'inconsistent or retyped observation')


def fixed(record):
    check(set(record) == KEYS and type(record['version']) is int and record['version'] == 2 and
          type(record['blocks']) is int and record['blocks'] in (0, 3) and
          record['development'] is (record['blocks'] == 0) and
          re.fullmatch('[0-9a-f]{40}', record['head']), 'unpublished schedule')
    groups = holdout.cohorts(record['blocks'])
    exact(record['groups'], groups)
    exact(record['packets'], sum(groups))
    exact(record['arms'], holdout.schedule(groups))
    hashes = record['slices']
    check(len(hashes) == len(groups) == len(set(hashes)) and
          all(digest(x) for x in [*hashes, record['commitment'], record['inputs'], record['oracle']])
          and select(record, ('prepare_ms',))['prepare_ms'] > 0, 'commitment shape')


def commitment(root, file):
    raw = file.read_bytes()
    spec = decode(raw)
    fixed(spec)
    check((encode(spec)+'\n').encode() == raw and spec['code'] == holdout.artifacts(root)
          and spec['code']['ft-lab'] == SUPERVISOR, 'profile mismatch')
    subprocess.run(['git', 'merge-base', '--is-ancestor', M22, spec['head']], check=True)
    for name, signature in spec['code'].items():
        if name != 'ft-lab':
            check(not Path(name).is_absolute() and '..' not in Path(name).parts, 'illegal name')
            for reference in (M22, spec['head']):
                original = subprocess.check_output(['git', 'show', reference+':'+ROOT+name])
                check(sha(original) == signature, 'changed frozen source')
    return spec, sha(raw)


def originals(report):
    """Scale two is the synthetic source precision for every currency in this fixture."""
    t = report['original']
    book = t['minor_units']
    counts = t['counts']
    sizes = report['frozen']['packets']
    check(set(counts) == set(book) and set(book) <= CURRENCIES and book and
          t['packets'] == sizes and set(t['tasks']) <= KINDS and
          all(type(v) is int and v > 0 for v in [*counts.values(), *t['tasks'].values()]) and
          sum(t['tasks'].values())*2 == sizes and sum(counts.values()) == t['original_records']
          and type(t['unknown_required']) is int and 0 <= t['unknown_required'] <= sizes and
          t['unknown_required'] % 2 == 0, 'source accounting')
    balances = {}
    for key in sorted(book):
        value = book[key]
        check(type(value) is str and re.fullmatch(r'[1-9][0-9]{0,24}', value), 'non-exact amount')
        balances[key] = dict(unit='minor', scale=2, amount=value, count=counts[key])
    return dict(currencies=balances, original_count=sum(counts.values()), tasks=t['tasks'],
                abstention_packets=t['unknown_required'])


def stamp_chain(dest, spec):
    parent = holdout.digest(spec)
    stamps = []
    for index, arm in enumerate(spec['arms']):
        check(not (dest/(holdout.name_for(index, arm)+'.failed')).exists(), 'failed arm')
        _, stamp = holdout.verified(dest, index, arm, parent)
        parent = holdout.digest(stamp)
        stamps.append((stamp, parent))
    return stamps


def worker_profile(role, threads):
    return dict(threads=threads, weight=WEIGHTS[role], build='b12548-f8caa5ea3', context=8192,
                params=score.judge_profile(threads), server=score.SERVER)


def observation(row, stamp, link):
    arm = stamp['arm']
    exact(arm, row['arm'])
    mode = arm['mode']
    n = arm['length']
    check(row['file_sha256'] == stamp['file'] and row['receipt_chain_link'] == link and
          row['memory_events'] == stamp['memory_events'] and row['cpu_s'] == stamp['cpu_s'] and
          row['capsule_ms'] == round(stamp['elapsed_ms'], 2) and row['meter'] == stamp['tree'] and
          row['mode'] == mode and row['unresolved'] == n and row['formal_adoptions'] == row['settled'] == 0
          and row['timeouts'] == 0 and row['overlaps'] == (n if mode.startswith('paired') else 0),
          'unbound measurements')
    offers = row['offers']
    check(len(offers) == n and row['routing'] == Counter(x['route'] for x in offers)
          and set(row['routing']) <= ROUTES and set(row['roles']) == set(FIRST)
          and set(x['kind'] for x in offers) <= KINDS and
          row['both_correct'] == sum(all(v['correct']) for v in offers)
          and row['readback_chain'] == holdout.digest([[v['request'], *v['response_hashes']]
                                                        for v in offers]), 'evidence chain')
    check(all(offers[i]['source'] == offers[i+1]['source'] and
              offers[i]['request'] != offers[i+1]['request'] for i in range(0, n, 2)),
          'reversed evidence changed')
    for index, offer in enumerate(offers):
        check(offer['i'] == arm['start']+index and offer['reversed'] is bool(index % 2)
              and type(offer['required_abstention']) is bool and all(type(v) is bool for v in offer['correct'])
              and all(digest(v) for v in [offer['source'], offer['request'], *offer['response_hashes'],
                                          *offer['probability_sha']]), 'lost or moved response')
    check(row['analysis_ms'] == round(stamp['elapsed_ms']+row['preparation_share_ms']+
                                      row['readback_total_ms'], 3), 'uncharged preparation')
    legs = []
    for j, role in enumerate(FIRST):
        leg = row['roles'][role]
        worker = leg['worker']
        profile = worker_profile(role, THREADS[mode][j])
        exact(profile, {k: worker[k] for k in profile})
        check(leg['responses_sha256'] == holdout.digest([x['response_hashes'][j] for x in offers])
              and leg['correct'] == sum(x['correct'][j] for x in offers)
              and leg['input_tokens'] == sum(x['input_tokens'][j] for x in offers)
              and leg['output_tokens'] == 0, 'changed judge')
        legs.append(dict(role=role, responses=leg['responses_sha256'],
                         **select(leg, ('load_ms', 'verify_ms', 'peak_kib'))))
    d = row['diff']
    changes = {role: {k: len(d[role][k]) for k in FIELDS} for role in FIRST}
    gates = {str(cut): {k: len(d[str(cut)][k]) for k in ('crossings', 'route_changes')}
             for cut in (score.RAW_CUT, score.CARRIED)}
    return dict(chain=link, receipt=digest(row['file_sha256']), workers=legs, changes=changes,
                thresholds=gates, preparation_ms=round(row['preparation_share_ms'], 6),
                readback_ms=round(row['readback_total_ms'], 6), response_order=digest(row['readback_chain']),
                meter=select(row['meter'], METER))


def details(group):
    """Describe differences on both registered cutpoints. Do not reapply a decision rule."""
    def changed(role):
        pool = [x['diff'][role] for x in group]
        stats = {k: sum(len(v[k]) for v in pool) for k in FIELDS}
        for metric in ('max_abs_probability', 'max_abs_confidence'):
            stats[metric] = max(v[metric] for v in pool)
        for time in ('verify_ms', 'load_ms'):
            stats[time] = round(sum(x['roles'][role][time] for x in group), 3)
        return stats
    gates = {str(cut): {key: sum(len(x['diff'][str(cut)][key]) for x in group)
                        for key in ('route_changes', 'crossings')}
             for cut in (score.RAW_CUT, score.CARRIED)}
    return dict(by_role={role: changed(role) for role in FIRST}, by_threshold=gates,
                preparation_ms=round(sum(x['preparation_share_ms'] for x in group), 6),
                readback_ms=round(sum(x['readback_total_ms'] for x in group), 6))


def numeric(value):
    if isinstance(value, dict):
        return all(numeric(v) for v in value.values())
    if isinstance(value, list):
        return all(numeric(v) for v in value)
    return value is None or type(value) in (float, int) and math.isfinite(value)


def aggregate(report, source):
    summary = paired_summary.holdout(report)
    check(set(summary) == set(THREADS), 'incomplete modes')
    for mode, result in summary.items():
        rows = [row for row in report['runs'] if row['mode'] == mode]
        check(result['packets'] == 2*report['frozen']['packets'] == sum(result['routes'].values()) and
              result['runs'] == 2*len(report['frozen']['groups']) and
              result['verified_proposals']+result['wrong_proposals'] == result['routes'].get('proposal', 0)
              and result['abstentions_required'] == 2*source['abstention_packets']
              and result['adoptions'] == result['settled_per_min'] == 0
              and result['seconds_per_settlement'] is None, 'lost offers or unauthorized writes')
        result['changed_packets'] = len(result.pop('paired_drift'))
        result['accounting'] = details(rows)
        check(numeric(result), 'unapproved projection')
    return summary


def publish(root, dest, spec_file, revealed):
    spec, signature = commitment(root, spec_file)
    check(dest.is_relative_to(root) and revealed.is_relative_to(root), 'private files required')
    exact(decode((dest/'spec').read_bytes()), spec)
    stamps = stamp_chain(dest, spec)
    # Read only the original complete post-run report. Never read the private seed file.
    report = decode(revealed.read_bytes())
    exact(spec, report['frozen'])
    check(stamps[-1][1] == report['chain'] and len(stamps) == len(report['runs']), 'late reveal')
    results = [observation(r, stamp, link) for r, (stamp, link) in zip(report['runs'], stamps, strict=True)]
    source = originals(report)
    table = aggregate(report, source)
    return dict(version='ft25-panel-cost/1', commitment=signature, candidate=M22,
                supervisor=SUPERVISOR, chain=report['chain'], development=spec['development'],
                original=source, modes=table, receipts=results, archive=score.stage.ARCHIVE,
                profiles={m: {r: worker_profile(r, n) for r, n in zip(FIRST, t, strict=True)}
                          for m, t in THREADS.items()})


if __name__ == '__main__':
    command, root, *args = sys.argv[1:]
    root = Path(root).resolve()
    if command == 'check':
        path, = args
        record, signature = commitment(root, Path(path))
        print(signature, len(record['arms']), 2*record['packets']*len(THREADS))
    else:
        check(command == 'publish' and len(args) == 3, 'operation')
        print(encode(publish(root, *[Path(x).resolve() for x in args])))
