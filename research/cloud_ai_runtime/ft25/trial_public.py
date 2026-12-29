"""Additional read-only projection for M28 mixed and M43 topology observations.

The original observer must pass byte for byte. Never derive a successful
observation from a rejected stream. No packet, local PID or message escapes.
"""
from copy import deepcopy
import math
from pathlib import Path
import re
import sys

import crosscheck
import summary_v3
import mixed_readback
import topology
import stage
import wave_public
from delivery_join import APPROVED, chain, checked_hash, digest
from metrics import trial
from publish_replay import BASE, CONTROL, EXTRA, FIELDS, RUNTIME, leaves
from readback_v1 import (BASE as ARCHIVE, BUDGET, FILE, FIRST, ONE, POST, PUBLISHED, Q,
                         baseline, check, decode, encode, load, one, pin, sha)
from vector_public import select

MIXED = ('mix_serial_ab', 'mix_resident_ab', 'mix_resident_ba', 'mix_serial_ba')
TOPOLOGY = tuple(topology.SEQUENCE)
LAYOUT = BASE / 'ft25_placement.json'
PROBE = '7d8676ada7217ba0d123ae68bb4095d1ece530b4c80a0673b941e5120b78c26c'


M28 = '914880643fb1dcfe8786678d87a712ca79fc9f50'
M43 = '593ed2b1009d2ccc1ba02519c80175523cc5c8f3'


def models():
    return {m['id']: {'bytes': m['bytes'], 'sha256': m['sha256']}
            for m in stage.manifest() if m['id'] in (*FIRST, Q)}


def confirm_build(doc):
    check(doc['recipe'] == doc['checkout'] and doc['weights'] == models() and
          set(doc['weights']) == {*FIRST, Q}, 'artifact drift')
    fixed = M28 if doc['name'] in MIXED else M43
    proof = summary_v3.bound_revision if doc['name'] in MIXED else topology.bound_revision
    check(proof(doc) == doc['checkout'] and proof(dict(doc, checkout=fixed)) == fixed,
          'source revision drift')


def require_order(name, doc):
    check(name in MIXED+TOPOLOGY and name == doc['name'], 'trial name')
    family, mode, order = name.split('_')
    check(doc['order'] == (['window', 'issuer'] if order == 'ab' else ['issuer', 'window'])
          and doc['mode'] == (mode if family == 'mix' else 'reference')
          and doc['version'] == ('ft25-mixed-3' if family == 'mix' else 'ft25-topology-4')
          and doc['cloud2'] == ARCHIVE and doc['transport'] == FILE and doc['overall_seconds'] == BUDGET,
          'experimental assignment')


def read(root, name):
    check(name in MIXED+TOPOLOGY and root == root.resolve(), 'unknown store')
    if name in MIXED:
        original = mixed_readback.run(root, name)
    else:
        original = topology.run(root, name, decode(LAYOUT.read_bytes()))
    require_order(name, original)
    saved = root/'ft25'/(name+('.m31.json' if name in MIXED else '.json'))
    check(saved.read_bytes() == (encode(original)+'\n').encode(), 'frozen readback changed')
    return original, pin(saved)


def bind_workers(doc, *, project):
    """Map only after verifying the actual births, arms and parent relationships."""
    workers = doc['workers']
    parent = workers[0]['parent']
    mapping, roles, cli, used, allocated = {}, {}, {}, set(), set()
    adapter = doc.get('adapter')
    check((adapter is None) is (doc['name'] in MIXED), 'unexpected controller')
    total = 0

    def substitute(row, keys, values):
        nonlocal total
        total += len(keys)
        for key, value in zip(keys, values, strict=True):
            check(type(row[key]) is int and row[key] > 0, 'invalid local identity')
            if project:
                row[key] = value
            else:
                check(row[key] == value, 'unmapped local identity')

    for i, w in enumerate(workers, 1):
        key = tuple(w[k] for k in FIELDS)
        check(w['parent'] == parent and w['pid'] not in roles and w['pid'] != parent and
              w['arm'] in ('single', 'two') and w['case'] in PUBLISHED and
              w['role'] in (*FIRST, Q), 'worker list')
        mapping[key] = (1000+i, 2000+i, 3000+i, 1000)
        roles[w['pid']] = (w['role'], w['case'], w['arm'], i)
        substitute(w, FIELDS, mapping[key])
    for kind in doc['order']:
        for arm in ('single', 'two'):
            for p in doc['cases'][kind][arm]['posts']:
                key = tuple(p[k] for k in FIELDS)
                role, case, start, i = roles[p['pid']]
                w = workers[i-1]
                check(case == kind and role == p['role'] and
                      (start == arm or (role == FIRST[0] and start == 'single' and arm == 'two')) and
                      w['ready_s'] <= w['stopped_s'] and
                      (p['path'] == ONE and role in FIRST or p['path'] in (POST, '/tokenize') and role == Q),
                      'unbound worker')
                used.add(i)
                substitute(p, FIELDS, mapping[key])
                if p['path'] == POST:
                    c = p['cli']
                    check(set(c) == {'pid', 'parent', 'born_ticks'} and c['parent'] == parent and
                          c['pid'] not in roles and c['pid'] != parent, 'unbound CLI')
                    key = c['pid'], c['born_ticks'], c['parent']
                    j = cli.setdefault(key, len(cli)+1)
                    substitute(c, ('pid', 'born_ticks', 'parent'), (4000+j, 5000+j, 1000))
    check(used == set(range(1, len(workers)+1)), 'unreferenced process')
    if adapter:
        check(adapter['parent'] == parent and adapter['pid'] not in roles and
              adapter['executable'] == doc['code']['ft25-runtime'] == RUNTIME
              and adapter['bindings'] == 4 and adapter['mode'] == doc['mode'], 'M27')
        substitute(adapter, ('pid', 'parent'), (900, 1000))
        for arm in adapter['arms']:
            for place in arm['placements']:
                role, case, stage, i = roles[place['pid']]
                check(i not in allocated and role == place['role'] and case == arm['case']
                      and stage == arm['arm'] and place['mask'] == doc['placement']['layout']['mask'],
                      'allocation')
                allocated.add(i)
                substitute(place, ('pid',), (1000+i,))
        check(allocated == used, 'unaccounted placement')
    check(sum(key in FIELDS and value is not None for key, value in leaves(doc)) == total,
          'unmapped identity')


def delivered(two, offered, counters):
    """Join all result messages. A refusal in history contributes no successful read."""
    review = two['review']
    items = review['tools']
    executed = review['attempted_tool_reads']
    forwarded = review['forwarded_tool_reads']
    refused = counters['review_tool_refused']
    check(all(type(v) is int and v >= 0 for v in (executed, forwarded, refused)) and
          executed == counters['review_tools_executed'] == forwarded == counters['review_tools_forwarded']
          and len(items) == forwarded+refused and
          all(len({t[k] for t in items}) == len(items)
              for k in ('call_id_sha256', 'result_sha256')) and
          all(t['end_s'] <= t['start_s']+t['wall_s']+.000002 for t in items), 'tool coverage')
    if not refused:
        return chain(two, offered)
    # No business alias. A refusal response can be in the following prompt.
    # The old join requires an accepted evidence read for every result.
    chats = [p for p in two['posts'] if p['path'] == POST]
    check(refused == 1 and not counters['review_verdict_refused'] and
          review['blind_delivered'] and review['disclosed_after_blind'] and
          len(chats) == review['turns'], 'unaccounted refusal')
    ordered = []
    for i, t in enumerate(items):
        n = t['turn']
        check(type(n) is int and n == i+3 and n <= len(chats) and t['sequence'] == i+1
              and t['name'] in offered and t['result_chars'] > 0, 'tool position')
        post = chats[n-1]
        check(chats[n-2]['has_tools'] and post['messages'] == 3+2*i and
              post['headers']['status'] == 200 and t['delivery_sent_s'] == post['sent_s']
              and t['result_to_send_s'] > 0, 'tool destination')
        receipt = {k: t[k] for k in ('name', 'turn', 'arguments_sha256', 'call_id_sha256', 'result_sha256')}
        receipt['post'] = post['sha256']
        check(all(checked_hash(v) for k, v in receipt.items() if k not in ('name', 'turn')),
              'tool receipt')
        ordered.append(receipt)
    return digest(ordered)


def delivery(key, row, old):
    check(row['source'] == old['sources'] and row['presentation'] == old['presentation'] and
          (row['request_bytes'], row['request_sha256']) == PUBLISHED[key][:2] and
          row['score'] is None and row['adoptions'] == 0, 'different evidence')
    for arm in ('single', 'two'):
        a = row[arm]
        roles = (FIRST[0],) if arm == 'single' else FIRST
        check(set(a['native']) == set(roles) and
              len([p for p in a['posts'] if p['path'] == ONE]) == len(roles), 'first judge count')
        for role in roles:
            p = one(r for r in a['posts'] if r['path'] == ONE and r['role'] == role)
            native, original = a['native'][role], old[arm]['first'][role]
            check(p['sha256'] == row['request_sha256'] and p['bytes'] == row['request_bytes']
                  and p['response']['sha256'] == native['sha256']
                  and native['archive_bytes_equal'] is (native['sha256'] == original['response_sha256'])
                  and native['input_tokens'] == p['response']['usage']['input_tokens']
                  and native['output_tokens'] == p['response']['usage']['output_tokens'] == 0,
                  'first judge bytes')
    r = row['two']['review']
    posts = row['two']['posts']
    chats = [p for p in posts if p['path'] == POST]
    check(len(chats) == r['turns'] and r['eligible'] and r['blind_delivered'] and
          not chats[0]['has_tools'] and chats[0]['schema'] and
          row['outcome']['score'] is None and row['outcome']['gate_passed'] is False,
          'investigation scope')
    check(row['outcome']['all_first_bytes_equal'] is all(
        x['archive_bytes_equal'] for a in ('single', 'two') for x in row[a]['native'].values()),
        'first judge equality')
    for p in posts:
        check(0 < p['stage_left_s'] <= p['overall_left_s'] <= BUDGET and
              abs(p['sent_s']+p['overall_left_s']-BUDGET) <= .1, 'deadline')
        if p['path'] == ONE:
            check(p['stage_left_s'] <= 180, 'first budget')
        if row['outcome']['complete_investigation']:
            check(p['headers']['status'] == 200 and
                  0 <= p['response']['after_s'] < p['stage_left_s'], 'late result')
    check(chats[0]['stage_left_s'] <= 360, 'blind budget')
    for c in chats:
        x = c['response']
        if x.get('error') is None:
            check(x.get('done') and x['sha256'] == x['chunk_digest'] and
                  x['chunk_bytes'] == x['size'], 'missing complete response')
        if not c['cache_prompt']:
            check(x.get('usage', {}).get('cached_tokens', 0) == 0
                  and x.get('timings', {}).get('cache_n', 0) == 0, 'cache without permission')
    if r['terminal_match']:
        term = r['terminal']
        check(r['stage'] == 'terminal_matched' and
              term['model_request_sha256'] == [p['sha256'] for p in chats[1:]]
              and term['final_model_response_sha256'] == chats[-1]['response']['sha256'],
              'terminal binding')
    return delivered(row['two'], old['two']['review']['offered'],
                     row['outcome']['product_review_counters'])


def phases(events, key, row):
    live = [e for e in events if e['case'] == key]
    obs = crosscheck.timing(live, row)
    data = obs['measured_arm_s']
    accounted = sum(data[a]['full'] for a in ('single', 'two'))
    # In M28 the foreground lease is between the two measured arms.
    gap = row['total_s']-accounted-row['prep_s']-row['post_lease_readback_s']
    check(gap >= -.00001, 'overlap')
    obs['between_arms_s'] = round(gap, 6)
    return obs


PHASE_KEYS = set("""phases measured_arm_s case_total_s paired_logged_s paired_to_arm_exit_s
    paired_tail_after_last_body_s after_last_serialization_remaining_s shutdowns chats
    request response remaining_start_s remaining_return_s observed_progress
    last_empty_progress_s first_semantic_frame_s first_text_s observed_s server_counters_present
    complete between_arms_s full unassigned load tool_excl_tokenize serialization lease_lock
    chat first tokenize delivery_sha256""".split())
MIX_KEYS = set("""wave charged_bytes front pin release resume wait timing resources launch_to_exit_s
    sum_sampled_tree_maxima_kib namespace_cpu_seconds program receipt correct tool_calls grounded
    rank_hits life_ms ordinal model archive scope_digest params verify_ms load_ms peak_kib
    prompt history answer citation_verified page source_range vectors ranks legs first_upstream_ms
    readback_ms worker queue_ms elapsed_ms ms preflight_ms counts cli_request action content
    first_ms budget window reserved rendered material estimate prompt_sha256 cached build
    tool_calls reasoning_content thread threads slots context""".split()) | set(wave_public.DELAY)
TOPO_KEYS = set("""placement layout policy allowed domains mask cpu_cgroup usage_usec user_usec
    system_usec nr_periods nr_throttled throttled_usec stable quota period start_mib end_mib
    binary controller issuer wire parser origin response_sha256 parser_result wire_line elapsed_ns
    closing_ns""".split())
CODES = set("""isolate.py box_v3.py replay_v3.py foreground_v3.py lease_wave.py
    ft-lab harness.py driver.py live.py live_box.py live_plugin.mjs sessions.py workloads.py
    citation.py skill_probe.mjs cli_box.py box_v4.py replay_v4.py framing_v4.py""".split())


def inspect(doc):
    fields = set(EXTRA) | {'weights', Q} | PHASE_KEYS | CODES | {'unprojected_sha256', 'identity_encoding'}
    values = set()
    for name, expected in {**CONTROL, **APPROVED}.items():
        path = BASE/('ft25_'+name+'.json')
        check(pin(path) == expected, 'changed vocabulary')
        for k, v in leaves(decode(path.read_bytes())):
            fields.add(k)
            if type(v) is str:
                values.add((k, v))
    fields |= MIX_KEYS if doc['name'] in MIXED else TOPO_KEYS
    values |= {('name', k) for k in MIXED+TOPOLOGY}
    values |= {('mode', k) for k in ('serial', 'resident')}
    values |= {('version', k) for k in ('ft25-mixed-3', 'ft25-topology-4', '0.4.0')}
    values |= {('policy', k) for k in topology.MASKS}
    values |= {('origin', k) for k in ('native', 'gateway')}
    values |= {('parser_result', k) for k in topology.CLASSES}
    values |= {('role', wave_public.EMBED), ('program', 'grounded')}
    n = 0
    for k, v in leaves(doc):
        check(k in fields, 'unreviewed field')
        if type(v) is str:
            check((k, v) in values or re.fullmatch(r'[a-f0-9]{64}|[a-f0-9]{40}', v), 'unreviewed value')
        elif type(v) in (int, float):
            check(math.isfinite(v) and abs(v) < 2**53, 'magnitude')
        else:
            check(v is None or type(v) is bool, 'scalar type')
        n += 1
    return n


def verify_phases(row, timing):
    check(timing['case_total_s'] == row['total_s'] and
          timing['paired_logged_s'] == row['two']['elapsed_s'] and
          timing['paired_tail_after_last_body_s'] >= 0, 'clock origin')
    accounted = row['prep_s']+row['post_lease_readback_s']+timing['between_arms_s']
    for a in ('single', 'two'):
        data = timing['measured_arm_s'][a]
        parts = ('load', 'tool_excl_tokenize', 'serialization', 'lease_lock', 'chat', 'first', 'tokenize')
        check(data['full'] == row[a]['full_s'] and
              abs(sum(select(data, parts).values())+data['unassigned']-data['full']) <= .00001,
              'overlapping charges')
        accounted += data['full']
    check(abs(accounted-row['total_s']) <= .00001, 'case charges')
    chats = [p for p in row['two']['posts'] if p['path'] == POST]
    for p, t in zip(chats, timing['chats'], strict=True):
        r = p['response']
        check(t['request'] == p['sha256'] and t['response'] == r.get('sha256')
              and t['remaining_start_s'] == p['overall_left_s']
              and t['first_text_s'] == r.get('first_text_s')
              and t['server_counters_present'] is ('timings' in r)
              and t['complete'] == r.get('done', False)
              and abs(t['sent_s']+p['overall_left_s']-BUDGET) < 1, 'stage binding')


def validate_wave(doc):
    v = doc['wave']
    f = v['front']
    check(f['mode'] == doc['mode'] and 0 < v['charged_bytes'] < 4*1024**3, 'wave mode')
    for k in ('release', 'resume', 'wait'):
        wave_public.digest(v[k])
    t = select(v['timing'], wave_public.DELAY)
    a = t['arrival_to_capacity_s']
    b = t['foreground_queue_s']
    c = t['arrival_to_foreground_settled_s']
    d = t['paired_wait_s']
    check(0 < a <= b < c <= d+a+.000000001 and d+a < 480 and
          abs(c-b-t['foreground_with_verification_s']) < .000001 and
          abs(d+a+t['paired_after_wait_s']-t['arrival_to_paired_return_s']) < .000001,
          'wave clock')
    wave_public.validate(f)
    m = doc['meter']
    resources = doc['resources']
    first = doc['order'][0]
    check(abs(resources['namespace_cpu_seconds']-m['cpu_s']-f['meter']['cpu_s']) < .00001 and
          resources['sum_sampled_tree_maxima_kib'] ==
          m['sampled_tree_kib']+f['meter']['sampled_tree_kib'] and
          doc['phases'][first]['between_arms_s']+.00001 >= d and
          all((r['case'], r['arm'], r['role']) == (first, stage, FIRST[0])
              for r, stage in zip(doc['workers'][:2], ('single', 'two'), strict=True)), 'wave isolation')


def verify_parser(doc):
    count = 0
    for key in doc['order']:
        p = doc['cases'][key]['two']
        reads = [x for x in doc['parser'] if x['case'] == key]
        native = [v for v in p['posts'] if v['path'] == POST and v['response']['error'] is None]
        for x, y in zip(native, [t for t in reads if t['origin'] == 'native'], strict=True):
            check(y['response_sha256'] == x['response']['sha256'] and x['seq'] == y['seq']
                  and y['closing_ns'] is None, 'native readback')
        local = [t for t in reads if t['origin'] == 'gateway']
        check(not local or len(local) == 1 and local[0] is reads[-1] and local[0]['seq'] is None
              and type(local[0]['closing_ns']) is int and local[0]['closing_ns'] >= 0,
              'synthetic closing')
        check(all(t['origin'] in ('native', 'gateway') and t['parser_result'] in topology.CLASSES
                  and type(t['elapsed_ns']) is int and t['elapsed_ns'] >= 0 for t in reads),
              'unknown parser')
        topology.terminal_writer(p, reads)
        count += len(reads)
    check(count == len(doc['parser']), 'unmatched parse')


def validate(doc, archive):
    require_order(doc['name'], doc)
    check(doc['identity_encoding'] == 'synthetic-order-v1' and
          re.fullmatch('[a-f0-9]{64}', doc['unprojected_sha256']), 'projection')
    inspect(doc)
    confirm_build(doc)
    bind_workers(doc, project=False)
    metrics = trial(doc)
    for key in doc['order']:
        row = doc['cases'][key]
        check(doc['delivery_sha256'][key] == delivery(key, row, archive[key]), 'delivery chain')
        verify_phases(row, doc['phases'][key])
    if doc['name'] in MIXED:
        validate_wave(doc)
    else:
        check(pin(LAYOUT) == PROBE, 'different placement commitment')
        mask = topology.validate_layout(doc['name'], doc['placement'], decode(LAYOUT.read_bytes()))
        check(doc['wire'] == topology.WIRE and mask == doc['placement']['layout']['mask'],
              'wrong parser or layout')
        verify_parser(doc)
    return metrics


def project(root, name):
    original, raw_sha = read(root, name)
    archive = load(root/'ft25/v1/transport.json')
    baseline(archive)
    raw = root/'ft25'/name/'timeline'
    check(pin(raw) == original['timeline'], 'changed clock')
    events = list(map(decode, raw.read_bytes().splitlines()))
    doc = deepcopy(original)
    doc['weights'] = models()
    doc['identity_encoding'] = 'synthetic-order-v1'
    doc['unprojected_sha256'] = raw_sha
    if name in MIXED:
        doc['wave'] = wave_public.wave(root, name, original['wave'])
    bind_workers(doc, project=True)
    doc['phases'] = {k: phases(events, k, doc['cases'][k]) for k in doc['order']}
    doc['delivery_sha256'] = {k: delivery(k, doc['cases'][k], archive[k]) for k in doc['order']}
    check(trial(original) == validate(doc, archive), 'observation drift')
    return doc


if __name__ == '__main__':
    if sys.argv[1] == 'verify':
        archive = load(Path(sys.argv[2]))
        baseline(archive)
        for name in sys.argv[3:]:
            raw = Path(name).read_bytes()
            obj = decode(raw)
            check((encode(obj)+'\n').encode() == raw, 'noncanonical receipt')
            result = validate(obj, archive)
            print(obj['name'], sha(raw), result['complete'], result['attempts'])
    else:
        print(encode(project(Path(sys.argv[1]), sys.argv[2])))
