"""Compare both directions of a complete registered mixed or placement series.

Uses published measurements only. No outcome prediction, inference or edits.
"""
import json
from pathlib import Path
import sys

import cut_trial
from delivery_join import correlation, digest
from metrics import burst
from prefix_times import aligned
from readback_v1 import FILE, FIRST, ONE, POST, check, decode, encode, load, one, sha
from trial_public import MIXED, TOPOLOGY, validate

# Only reviewed immutable public digests. No caller override or discovery of replacements.
RECEIPTS = {
    'mix_serial_ab': ('', 'e0d696a88801310202d6ae3d5c54e98681d3a00c44762c402da87290fb9db682'),
    'mix_resident_ab': ('_cut', 'c9d955761b1a312bab79b5c36473be3cb3be1128dd61f57a07f73747d826b511'),
    'mix_resident_ba': ('', '663ed993b069935d52a733d673eb2c3372d547fd4b35c0e26778260d65d627e5'),
    'mix_serial_ba': ('', '4896ad5a8e4bb8df4936e256a183707aabe9073c6f6b5a2571875fccab0aa165'),
    'topo_packed_ab': ('', 'c3badddd01fdf1cf28822df259c5377efad2d8963594f593decdb62177bb16b3'),
    'topo_spread_ab': ('', '83d948768ea0fb7736655ce909c5253a53a9ebfaeaacd1be46e7ce436155785e'),
    'topo_spread_ba': ('_cut', '43cc82caec6db5e0ba37132bed8dd48ef433ac64f07bfb3fb64295d1d629732d'),
    'topo_packed_ba': ('_cut', '52b3604b23d1cdd849d31b23530669d1af82184b8adb9f2bd89ab8b1df59096a'),
}
GROUPS = {'mixed': MIXED, 'topology': TOPOLOGY}
TOOL_FIELDS = ('turn', 'name', 'call_id_sha256', 'arguments_sha256', 'result_sha256')
RESULT_FIELDS = ('name', 'arguments_sha256', 'result_sha256')


def prefix(left, right, fields):
    n = 0
    for a, b in zip(left, right):
        if any(a[key] != b[key] for key in fields):
            break
        n += 1
    return dict(left=len(left), right=len(right), matched=n,
                first_different=None if n == len(left) == len(right) else n+1)


def state(doc, key, signature):
    row = doc['cases'][key]
    outcome = row['outcome']
    pair = row['two']
    r = pair['review']
    counts = outcome['product_review_counters']
    chats = [p for p in pair['posts'] if p['path'] == POST]
    final = chats[-1]
    pulse = doc['phases'][key]['chats'][-1]
    gate = outcome['gate_passed']
    check(gate is False and row['adoptions'] == 0 and row['score'] is None
          and counts['review_terminal_matched'] == int(r['terminal_match']),
          'status or gate changed')
    d1 = [one(p for p in row[a]['posts'] if p['path'] == ONE and p['role'] == FIRST[0])
          for a in ('single', 'two')]
    same = all(d1[0][k] == d1[1][k] for k in ('pid', 'parent', 'port', 'born_ticks'))
    check(r.get('terminal', {}).get('verdict_sha256') is None, 'verdict present')
    return dict(correlation_id=correlation(doc['name'], doc['checkout'], key),
                archive=signature, revision=doc['checkout'], kind=key,
                request_sha256=row['request_sha256'], tool_chain_sha256=doc['delivery_sha256'][key],
                stage=r['stage'], reason=r['review_reason'], first_gate=r['first_reason'],
                eligible=r['eligible'], terminal_match=r['terminal_match'], gate_passed=gate,
                proposed=False if r['stage'] == 'native_stream_rejected' else None,
                blind_proposal=r['blind_delivered'], delivered=bool(r['forwarded_tool_reads']),
                http_confirmed=len(r['tools']), forwarded=r['forwarded_tool_reads'],
                executed=r['attempted_tool_reads'], refused=counts['review_tool_refused'],
                verified=None, adopted=False, score=None, complete_investigation=outcome['complete_investigation'],
                elapsed_s=str(pair['elapsed_s']), case_s=row['total_s'],
                all_first_bytes_equal=outcome['all_first_bytes_equal'],
                between_arms_s=doc['phases'][key]['between_arms_s'],
                first_ms={a+'_'+p['role']: round(p['response']['after_s']*1000, 3)
                          for a in ('single', 'two') for p in row[a]['posts'] if p['path'] == ONE},
                d1_same_worker=same, cutoff=row.get('cutoff'),
                blind_equal=r['blind_proposal_equal'], gate_unchanged=r['gate_unchanged'],
                paired_ms=round(pair['elapsed_s']*1000, 3),
                phase=doc['phases'][key]['measured_arm_s']['two'],
                chats=burst(chats), final=burst([final]),
                last_request=final['sha256'], last_response=final['response'].get('sha256'),
                first_text_s=pulse['first_text_s'], remaining_start_s=pulse['remaining_start_s'],
                remaining_return_s=pulse['remaining_return_s'], tail_s=doc['phases'][key]['paired_tail_after_last_body_s'])


def foreground(doc):
    f = doc['wave']['front']
    t = doc['wave']['timing']
    m = f['meter']
    legs = [leg for turn in f['turns'] for leg in turn['legs']]
    native = round(sum(leg['ms'] for leg in legs), 6)
    preflight = round(sum(leg['preflight_ms'] for leg in legs), 6)
    rust_queue = round(sum(leg['queue_ms'] for leg in legs), 6)
    verify = round(sum(w['verify_ms'] for w in f['workers']), 6)
    load = round(sum(w['load_ms'] for w in f['workers']), 6)
    timed = round(sum(x['ms'] for x in f['turns']), 6)
    other = round(timed-native-preflight-rust_queue-verify-load, 6)
    check(other >= 0 and abs(t['arrival_to_foreground_settled_s']-t['foreground_queue_s']-
          t['foreground_with_verification_s']) < .000001 and
          t['foreground_with_verification_s']*1000 >= timed, 'foreground accounting')
    chat = [leg for leg in legs if 'timings' in leg]
    tokens = {k: sum(leg['timings'][k] for leg in chat) for k in
              ('prompt_n', 'predicted_n', 'cache_n', 'prompt_ms', 'predicted_ms')}
    return dict(offered=len(f['turns']), correct=f['correct'], citations=f['grounded'],
                rank_hits=f['rank_hits'], launches=len(f['workers']),
                queue_s=t['foreground_queue_s'], settled_s=t['arrival_to_foreground_settled_s'],
                paired_wait_s=t['paired_wait_s'], first_ms=[x['first_upstream_ms'] for x in f['turns']],
                turn_ms=[x['ms'] for x in f['turns']], cpu_s=m['cpu_s'],
                tree_kib=m['sampled_tree_kib'], pressure=f['pressure']['max'],
                native_ms=native, verify_ms=verify, load_ms=load, preflight_ms=preflight,
                rust_queue_ms=rust_queue, other_turn_ms=other, chat=tokens,
                embed_tokens=sum(sum(leg['counts']) for leg in legs if 'counts' in leg),
                outside_turns_ms=round(t['foreground_with_verification_s']*1000-timed, 6))


def observation(doc, signature, old):
    check(sha((encode(doc)+'\n').encode()) == signature, 'unbound observation')
    parser = cut_trial.validate if 'failure_profile' in doc else validate
    stat = parser(doc, old)
    rows = [state(doc, k, signature) for k in doc['order']]
    check(all(len(x['first_ms']) == 3 for x in rows), 'lost judge')
    table = dict(name=doc['name'], order=doc['order'], archive=signature, observations=rows,
                 complete=stat['complete'], offered=stat['attempts'],
                 first_drifts=stat['first_drifts'], native_http_timeouts=stat['native_http_timeouts'],
                 review_cpu_s=stat['review_cpu_s'], namespace_cpu_s=stat['whole_namespace_cpu_s'],
                 review_tree_kib=stat['review_sampled_rss_kib'], review_wall_s=stat['wall_s'],
                 review_load_s=stat['review_load_s'], review_launches=stat['launches'],
                 cgroup_max_events=stat['pressure'],
                 bounded_cuts=sum(x['cutoff'] is not None for x in rows),
                 review_wall_includes_foreground=doc['name'] in MIXED)
    if doc['name'] in MIXED:
        table.update(wall_s=doc['resources']['launch_to_exit_s'], foreground=foreground(doc))
    else:
        table.update(wall_s=doc['placement']['wall_s'], mask=doc['placement']['layout']['mask'],
                     parser_calls=len(doc['parser']),
                     parse_exceptions=[x for x in doc['parser'] if x['parser_result'] != 'returned'])
    return table


def compare(a, b, key):
    left, right = a['cases'][key], b['cases'][key]
    check(all(left[k] == right[k] for k in ('source', 'presentation', 'request_bytes', 'request_sha256')),
          'different material')
    x, y = left['two'], right['two']
    p, q = x['posts'], y['posts']
    m = aligned(p, q)
    # Compare only the measured common POST prefix. Call IDs can differ even
    # when the same tool with the same arguments returned the same evidence.
    matches = [[r for r in v[:m] if r['path'] == POST] for v in (p, q)]
    first = [all(left[arm]['native'][r]['sha256'] == right[arm]['native'][r]['sha256']
                 for r in left[arm]['native']) for arm in ('single', 'two')]
    tools = [v['review']['tools'] for v in (x, y)]
    chats = [[r for r in v if r['path'] == POST] for v in (p, q)]
    answers = [[dict(response=r['response'].get('sha256')) for r in v] for v in matches]
    observed = []
    for series in answers:
        n = sum(r['response'] is not None for r in series)
        check(all(r['response'] for r in series[:n]) and len(series)-n <= 1,
              'unobserved earlier response')
        observed.append(series[:n])
    final = [records[-1]['response'].get('sha256') for records in chats]
    return dict(kind=key, first_equal=all(first), posts=prefix(p, q, ('path', 'bytes', 'sha256')),
                common_chat_requests=len(matches[0]),
                matched_responses=prefix(*observed, ('response',)),
                left_common=burst(matches[0]), right_common=burst(matches[1]),
                tools=prefix(*tools, TOOL_FIELDS), evidence=prefix(*tools, RESULT_FIELDS),
                exact_final_request=chats[0][-1]['sha256'] == chats[1][-1]['sha256'],
                exact_final_response=None if None in final else final[0] == final[1])


def match(a, b):
    check((a['name'], b['name']) in {(g[i], g[j]) for g in GROUPS.values()
          for i, j in ((0, 1), (3, 2))}, 'unpaired arms')
    check(a['order'] == b['order'] and a['weights'] == b['weights']
          and a['procedure'] == b['procedure'] and a['pins'] == b['pins']
          and a['server'] == b['server'] and a['code'] == b['code'],
          'different workload or control')
    result = dict(left=a['name'], right=b['name'],
                  cases=[compare(a, b, k) for k in a['order']])
    if a['name'] in MIXED:
        x, y = [d['wave']['front'] for d in (a, b)]
        check(x['mode'] == 'serial' and y['mode'] == 'resident' and x['code'] == y['code'],
              'wrong intervention')
        result['foreground'] = []
        for u, v in zip(x['turns'], y['turns'], strict=True):
            check(all(u[f] == v[f] for f in ('ordinal', 'prompt', 'archive', 'page', 'source_range')),
                  'different foreground question')
            result['foreground'].append(dict(ordinal=u['ordinal'],
                vectors=u['vectors'] == v['vectors'], ranks=u['ranks'] == v['ranks'],
                answer=u['answer'] == v['answer'], history=u['history'] == v['history'],
                requests=[r['request'] == s['request'] for r, s in zip(u['legs'], v['legs'], strict=True)],
                responses=[r['response'] == s['response'] for r, s in zip(u['legs'], v['legs'], strict=True)]))
    else:
        check(a['placement']['layout']['policy'] == 'packed' and b['placement']['layout']['policy'] == 'spread'
              and a['placement']['binary'] == b['placement']['binary'], 'changed launcher')
    return result


def sample(values):
    ordered = sorted(values)
    # Match the M22 nearest-rank convention. Show maxima for very small samples.
    return dict(n=len(ordered), p50=ordered[(len(ordered)-1)//2], maximum=ordered[-1],
                p95=ordered[(19*len(ordered)-1)//20] if len(ordered) >= 20 else None)


def group(rows):
    check(len(rows) == 2 and (rows[0]['name'], rows[1]['name']) in {
          (g[i], g[3-i]) for g in GROUPS.values() for i in (0, 1)} and
          rows[0]['order'] == ['window', 'issuer'] and rows[1]['order'] == ['issuer', 'window'] and
          all(r['offered'] == 2 for r in rows), 'order coverage')
    result = {k: sum(r[k] for r in rows) for k in
              ('offered', 'complete', 'first_drifts', 'native_http_timeouts', 'bounded_cuts', 'cgroup_max_events')}
    for metric in ('wall_s', 'namespace_cpu_s'):
        result[metric] = round(sum(r[metric] for r in rows), 6)
    events = [e for row in rows for e in row['observations']]
    check(len(events) == 4 and result['complete'] == sum(e['complete_investigation'] for e in events),
          'missing outcomes')
    result.update(paired_all_ms=sample(e['paired_ms'] for e in events),
                  judges_ms={k: sample(e['first_ms'][k] for e in events) for k in events[0]['first_ms']},
                  delivered_results=sum(e['http_confirmed'] for e in events),
                  refused_reads=sum(e['refused'] for e in events),
                  successful_reads=sum(e['forwarded'] for e in events),
                  review_launches=sum(sum(r['review_launches'].values()) for r in rows),
                  review_load_s=round(sum(r['review_load_s'] for r in rows), 6))
    result['unsettled_investigations'] = result['offered']-result['complete']
    result['peak_review_tree_kib'] = max(v['review_tree_kib'] for v in rows)
    result['completed_investigations_per_min'] = round(60*result['complete']/result['wall_s'], 5)
    result.update(measured_financial_write=None, recorded_adoptions=0, cost_per_settlement=None)
    if 'foreground' in rows[0]:
        f = [r['foreground'] for r in rows]
        front = {k: sum(r[k] for r in f) for k in ('offered', 'correct', 'citations', 'launches', 'pressure')}
        wall = sum(r['settled_s'] for r in f)
        front['arrival_to_settlement_s'] = round(wall, 6)
        front['cpu_s'] = round(sum(r['cpu_s'] for r in f), 6)
        front['correct_per_min_charged_from_arrival'] = round(60*front['correct']/wall, 5)
        front['cpu_s_per_correct'] = round(front['cpu_s']/front['correct'], 5) if front['correct'] else None
        front['first_ms'] = sample(z for r in f for z in r['first_ms'])
        front['turn_ms'] = sample(z for r in f for z in r['turn_ms'])
        front['charge_ms'] = {k: round(sum(r[k] for r in f), 6) for k in
            ('native_ms', 'verify_ms', 'load_ms', 'preflight_ms', 'rust_queue_ms',
             'other_turn_ms', 'outside_turns_ms')}
        front['charge_ms']['external_queue_ms'] = round(sum(r['queue_s'] for r in f)*1000, 6)
        check(abs(sum(front['charge_ms'].values())-wall*1000) < .001, 'foreground wall')
        front['chat'] = {k: round(sum(r['chat'][k] for r in f), 6) for k in f[0]['chat']}
        front['embed_tokens'] = sum(r['embed_tokens'] for r in f)
        front['rank_hits'] = sum(r['rank_hits'] for r in f)
        front['peak_tree_kib'] = max(r['tree_kib'] for r in f)
        result['foreground'] = front
    return result


def read(base, name):
    check(name in RECEIPTS, 'unpublished trial')
    suffix, expected = RECEIPTS[name]
    data = (base/('ft25_'+name+suffix+'.json')).read_bytes()
    check(sha(data) == expected, 'archive identity')
    doc = decode(data)
    check(doc['name'] == name and data == (encode(doc)+'\n').encode() and
          ('failure_profile' in doc) is (suffix == '_cut'), 'moved or reclassified trial')
    return doc, expected


def run(transport, base, family):
    old = load(transport)
    names = GROUPS[family]
    docs, results, ids = [], [], set()
    for name in names:
        d, signature = read(base, name)
        row = observation(d, signature, old)
        for event in row['observations']:
            k = event['correlation_id']
            check(k not in ids, 'alias collision')
            ids.add(k)
        docs.append(d)
        results.append(row)
    ab = match(docs[0], docs[1])
    ba = match(docs[3], docs[2])
    check(len(ids) == 8, 'wrong denominator')
    check(len({r['archive'] for r in results}) == 4 and
          all(d['code'] == docs[0]['code'] and d['weights'] == docs[0]['weights'] and
              d['procedure'] == docs[0]['procedure'] for d in docs), 'series scope')
    strategies = {name.split('_')[1]: group([results[i], results[3-i]])
                  for i, name in enumerate(names[:2])}
    return dict(transport=FILE, trials=results, summaries=strategies, comparisons=[ab, ba],
                trial_digest=digest(results))


if __name__ == '__main__':
    print(json.dumps(run(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]), indent=2, allow_nan=False))
