"""Failure-only M28/M43 follow-up. A bounded prefix is never a full response.

The archived observer must still refuse. All requests, worker exchanges,
tool deliveries and bytes remain in their original order. No inference.
"""
from copy import deepcopy
import math
from pathlib import Path
import re
import sys

import mixed_readback
import rejected as cut
import summary_v3
import topology
import trial_public as public
import wave_public
from metrics import burst, trial
from readback_v1 import (BASE, BUDGET, CHECKPOINT, FILE, FIRST, ONE, PINS, POST, PUBLISHED, Q,
                         SERVER, SOURCES, baseline, check, decode, encode, find, hex_digest,
                         lifecycle, load, number_fields, one, pin, sha)

M38 = '355ffd673fd9a07fe84989e8c91e6e54bbef83d24450d5ee9c662dc849cc5b1a'
PROFILE = 'ft25-cut-observation/1'


def require_failure(root, name):
    check(root == root.resolve() and root.is_absolute() and name in public.MIXED+public.TOPOLOGY,
          'unknown position')
    check(pin(public.LAYOUT) == public.PROBE, 'different commitment')
    try:
        if name in public.MIXED:
            mixed_readback.run(root, name)
        else:
            topology.run(root, name, decode(public.LAYOUT.read_bytes()))
    except ValueError as err:
        check(str(err) == 'incomplete stream', 'different observer failure')
    else:
        raise ValueError('not refused')


def preceding(events, cases):
    """For the parser auditor only. Keep all framing events, including unexpected ones."""
    missing = set()
    for key, row in cases.items():
        if 'cutoff' not in row:
            continue
        n = row['two']['posts'][-1]['seq']
        arm = [e for e in events if e['case'] == key and e['arm'] == 'two']
        final = one(e for e in find(arm, 'send') if e['seq'] == n)
        check(not find(arm, 'closing_generated') and all(
            e['t'] <= final['t'] and e['body'] != row['cutoff']['prefix_sha256']
            for e in find(arm, 'framing')), 'parser after partial body')
        missing.add((key, n))
    selected = [e for e in events if not (e['arm'] == 'two' and e['event'] == 'send'
                and (e['case'], e['seq']) in missing)]
    check(len(events)-len(selected) == len(missing), 'prefix coverage')
    return topology.frames(selected)


def placement(out, stamp, doc, events):
    logs = out.with_suffix('.placement').read_bytes().splitlines()
    check(len(logs) == 2 and logs[0].startswith((out.name+' reference 0 ').encode()), 'launcher record')
    receipt = decode(logs[1])
    commitment = decode(public.LAYOUT.read_bytes())
    mask = topology.validate_layout(out.name, receipt, commitment)
    check(one(find(events, 'verified'))['cpus'] == mask and
          receipt['wall_s'] >= stamp['wall_s']-.001 and
          commitment['wire'] == topology.WIRE and commitment['gateway'] == topology.GATE,
          'different CPU or reader')
    # Controller validation includes the final, bounded, native exchange.
    doc.update(placement=receipt, wire=topology.WIRE,
               adapter=topology.verify(out, stamp, doc, mask), parser=preceding(events, doc['cases']))


def capture(root, name):
    require_failure(root, name)
    out = root/'ft25'/name
    check(out == out.resolve(), 'trial location')
    stamp = decode((out/'stamp').read_bytes())
    mix = name in public.MIXED
    reader = summary_v3 if mix else topology
    revision = reader.bound_revision(stamp)
    check(stamp['public'] == SOURCES and stamp['pins'] == PINS and stamp['exit'] == 0
          and sorted(stamp['order']) == sorted(PUBLISHED) and
          all(pin(out/k) == stamp[k] for k in ('meter', 'finish', 'timeline', 'procedure')),
          'unsealed trial')
    check(all(pin(Path(__file__).resolve().parents[3]/'app/services'/file) == code
              for file, code in cut.SOURCE.items()), 'service drift')
    proof = decode((out/'procedure').read_bytes())
    proc = {k: proof[k] for k in ('source', 'delivery', 'block_sha256', 'bytes')}
    check(stamp['procedure_file'] == stamp['code']['SKILL.md'] == proc['source'] == cut.SKILL
          and proc['delivery'] == 'host-inline-v1' and proc['bytes'] == 1797 and
          proc['block_sha256'] == '0eba55db567fc57fe179c439eaaa1b300b156d0800e9519e143b7ab6f23bb945',
          'procedure')
    events = list(map(decode, (out/'timeline').read_bytes().splitlines()))
    check([v['case'] for v in find(events, 'prepare')] == stamp['order'] and
          all(a['t'] <= b['t'] for a, b in zip(events, events[1:])) and events[-1]['event'] == 'closed',
          'clock')
    folder = decode((out/'finish').read_bytes())['application']
    check(re.fullmatch('isolated-[a-z0-9_]{8}', folder), 'store')
    app = out/'runs'/folder
    check(app.resolve() == app and list(app.parent.iterdir()) == [app], 'ambiguous store')
    old = load(root/'ft25/v1/transport.json')
    baseline(old)
    cases = {}
    for key in stamp['order']:
        data = decode((app/('native-'+key+'.json')).read_bytes())
        single = decode((app/('single-'+key+'.json')).read_bytes())
        check(single['single'] == data['single'] and
              all(data[k] == v for k, v in single['packet'].items()), 'arm drift')
        cases[key] = cut.case([v for v in events if v['case'] == key], data, old[key])
    pressure = number_fields(stamp['memory_events'], 'low high max oom oom_kill oom_group_kill')
    meter = number_fields(decode((out/'meter').read_bytes()), 'arm_wall_ms exit samples sampled_tree_kib '
                          'sampled_anon_kib sampled_servers_kib child_max_kib cpu_s major_faults '
                          'immediate_survivors survivors')
    check(any('cutoff' in c for c in cases.values()) and
          meter['exit'] == meter['survivors'] == pressure['oom'] == pressure['oom_kill'] == 0,
          'cleanup or no cut')
    doc = dict(version='ft25-mixed-3' if mix else 'ft25-topology-4', name=name,
               mode=stamp['mode'], order=stamp['order'], checkout=stamp['checkout'], recipe=revision,
               observer=CHECKPOINT, cloud2=BASE, transport=FILE, public=SOURCES, pins=PINS, server=SERVER,
               procedure=proc, stamp=pin(out/'stamp'), timeline=stamp['timeline'], code=stamp['code'],
               overall_seconds=BUDGET, pressure=pressure, meter=meter, workers=lifecycle(events),
               after_server_pin_to_ready_s=one(find(events, 'verified'))['t'],
               cases=cases, frozen_observer='incomplete_stream', eligible_for_speedup=False,
               failure_profile=PROFILE)
    public.require_order(name, doc)
    if mix:
        doc['wave'] = reader.reconcile_wave(out, stamp, events, doc['workers'])
        front = doc['wave']['front']['pin']['meter']
        doc['resources'] = dict(launch_to_exit_s=stamp['wall_s'],
            sum_sampled_tree_maxima_kib=front['sampled_tree_kib']+meter['sampled_tree_kib'],
            namespace_cpu_seconds=round(front['cpu_s']+meter['cpu_s'], 6))
    else:
        placement(out, stamp, doc, events)
    return doc, old, events


def inspect(doc):
    """Use the existing M38 and M45 public vocabularies. Check every scalar."""
    control = public.BASE/'ft25_pinned_ab_cut.json'
    check(pin(control) == M38, 'cut vocabulary drift')
    known = list(public.leaves(decode(control.read_bytes())))
    fields = {k for k, _ in known}
    terms = {(k, v) for k, v in known if type(v) is str}
    # Registered public tool name. The chain still checks the offer on each call.
    terms.add(('name', 'case_db_query'))
    extra = []
    n = 0
    for k, value in public.leaves(doc):
        n += 1
        if k == 'failure_profile':
            check(value is None or value == PROFILE, 'wrong profile')
        elif k not in fields or (type(value) is str and (k, value) not in terms and
                                  not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}', value)):
            extra.append({k: value})
        elif type(value) in (float, int):
            check(math.isfinite(value) and abs(value) < 2**53, 'magnitude')
        else:
            check(value is None or type(value) in (bool, str), 'scalar')
    public.inspect(dict(name=doc['name'], cases=extra))
    return n


def check_cut(key, row, old, timing):
    proof = row['cutoff']
    two = row['two']
    last = two['posts'][-1]
    r = last['response']
    review = two['review']
    outcome = row['outcome']
    counts = outcome['product_review_counters']
    chats = [p for p in two['posts'] if p['path'] == POST]
    pulse = timing['chats'][-1]
    check(review['stage'] == cut.CUT and review['review_reason'] == 'input_over_budget' and
          review['terminal_match'] is False and not review.get('terminal') and
          counts['review_stage_native_response_over_budget'] == 1 and
          counts['review_terminal_matched'] == 0 and outcome['status'] == 'incomplete' and
          outcome['complete_investigation'] is False and outcome['gate_passed'] is False
          and row['adoptions'] == 0 and row['score'] is outcome['score'] is None,
          'not an interrupted investigation')
    check(0 < proof['remaining_s'] == pulse['remaining_return_s'] < last['overall_left_s'] and
          abs(last['overall_left_s']-proof['remaining_s']-r['after_s']) < .1 and
          pulse['response'] is None and pulse['complete'] is False and
          pulse['server_counters_present'] is False and
          proof['complete_body'] is False and proof['limit_bytes'] == cut.LIMIT and
          proof['observed_bytes'] == r['size'] == r['chunk_bytes'] == cut.LIMIT+1 and
          proof['prefix_sha256'] == r['prefix_sha256'] == r['chunk_digest'] and
          hex_digest(r['prefix_sha256']) and last is chats[-1] and last['role'] == Q and
          last['stream'] is True and last['has_tools'] is True and last['schema'] is False and
          last['headers']['status'] == 200 and last['headers']['chunked'] is True and
          r['error'] is r['finish'] is None and not {'sha256', 'done', 'usage', 'timings'} & r.keys()
          and proof['complete_chats_before_cut'] == burst(chats[:-1]), 'prefix identity')
    check(row['source'] == old['sources'] and row['presentation'] == old['presentation'] and
          (row['request_bytes'], row['request_sha256']) == PUBLISHED[key][:2] and
          review['eligible'] and review['blind_delivered'] and not chats[0]['has_tools'] and
          chats[0]['schema'] and chats[0]['stage_left_s'] <= 360 and
          review['turns'] == len(chats), 'evidence or blind gate')
    for arm in ('single', 'two'):
        value = row[arm]
        roles = (FIRST[0],) if arm == 'single' else FIRST
        first = [p for p in value['posts'] if p['path'] == ONE]
        check(set(value['native']) == set(roles) and len(first) == len(roles), 'judge coverage')
        for role in roles:
            post = one(p for p in first if p['role'] == role)
            native = value['native'][role]
            original = old[arm]['first'][role]['response_sha256']
            check(post['sha256'] == row['request_sha256'] and post['bytes'] == row['request_bytes']
                  and post['stage_left_s'] <= 180 and post['response']['sha256'] == native['sha256']
                  and native['archive_bytes_equal'] is (native['sha256'] == original)
                  and native['input_tokens'] == post['response']['usage']['input_tokens']
                  and native['output_tokens'] == post['response']['usage']['output_tokens'] == 0,
                  'first judge bytes')
        for p in value['posts']:
            check(0 < p['stage_left_s'] <= p['overall_left_s'] <= BUDGET and
                  abs(p['sent_s']+p['overall_left_s']-BUDGET) <= .1 and
                  p['headers']['status'] == 200 and
                  0 <= p['response']['after_s'] < p['stage_left_s'], 'deadline or HTTP error')
    check(outcome['all_first_bytes_equal'] is all(
        x['archive_bytes_equal'] for a in ('single', 'two') for x in row[a]['native'].values()),
        'first judge equality')
    for c in chats[:-1]:
        x = c['response']
        check(x['error'] is None and x['done'] and x['sha256'] == x['chunk_digest'] and
              x['chunk_bytes'] == x['size'] and 'prefix_sha256' not in x,
              'earlier incomplete response')
        if not c['cache_prompt']:
            check(x.get('usage', {}).get('cached_tokens', 0) == 0 and
                  x.get('timings', {}).get('cache_n', 0) == 0, 'unauthorized cache')
    return public.delivered(two, old['two']['review']['offered'], counts)


def parser_coverage(doc):
    """Verify the reader on exactly the complete frames and deny a parser receipt for the cut."""
    check(pin(public.LAYOUT) == public.PROBE and doc['wire'] == topology.WIRE, 'layout or parser')
    topology.validate_layout(doc['name'], doc['placement'], decode(public.LAYOUT.read_bytes()))
    inputs = deepcopy(doc)
    for key, row in inputs['cases'].items():
        if 'cutoff' in row:
            tail = row['two']['posts'].pop()
            check(all(e['case'] != key or (e['origin'] == 'native' and e['seq'] < tail['seq']
                      and e['response_sha256'] != tail['response']['prefix_sha256'])
                      for e in doc['parser']), 'spurious parser call')
    public.verify_parser(inputs)


def chain(doc, key, old):
    row = doc['cases'][key]
    timing = doc['phases'][key]
    public.verify_phases(row, timing)
    if 'cutoff' in row:
        return check_cut(key, row, old, timing)
    return public.delivery(key, row, old)


def validate(doc, old):
    public.require_order(doc['name'], doc)
    check(doc['identity_encoding'] == 'synthetic-order-v1' and hex_digest(doc['unprojected_sha256'])
          and doc['failure_profile'] == PROFILE and doc['frozen_observer'] == 'incomplete_stream'
          and doc['eligible_for_speedup'] is False and
          any('cutoff' in row for row in doc['cases'].values()), 'wrong failure class')
    inspect(doc)
    public.confirm_build(doc)
    public.bind_workers(doc, project=False)
    stats = trial(doc)
    check(doc['delivery_sha256'] == {k: chain(doc, k, old[k]) for k in doc['order']},
          'ordered chain')
    if doc['name'] in public.MIXED:
        public.validate_wave(doc)
    else:
        parser_coverage(doc)
    return stats


def project(root, name):
    raw, old, events = capture(root, name)
    doc = deepcopy(raw)
    doc.update(identity_encoding='synthetic-order-v1', weights=public.models(),
               unprojected_sha256=sha((encode(raw)+'\n').encode()))
    if name in public.MIXED:
        doc['wave'] = wave_public.wave(root, name, raw['wave'])
    public.bind_workers(doc, project=True)
    doc['phases'] = {k: public.phases(events, k, doc['cases'][k]) for k in doc['order']}
    for key, row in doc['cases'].items():
        if 'cutoff' in row:
            r = row['two']['posts'][-1]['response']
            t = doc['phases'][key]['chats'][-1]
            check(r['sha256'] == t['response'] == row['cutoff']['prefix_sha256'], 'changed prefix')
            r['prefix_sha256'] = r.pop('sha256')
            t['response'] = None
    doc['delivery_sha256'] = {k: chain(doc, k, old[k]) for k in doc['order']}
    check(trial(raw) == validate(doc, old), 'projection drift')
    return doc


if __name__ == '__main__':
    if sys.argv[1] == 'verify':
        archive = load(Path(sys.argv[2]))
        for filename in sys.argv[3:]:
            data = Path(filename).read_bytes()
            receipt = decode(data)
            check(data == (encode(receipt)+'\n').encode(), 'noncanonical receipt')
            result = validate(receipt, archive)
            print(receipt['name'], sha(data), 'refused', result['complete'], result['attempts'])
    else:
        print(encode(project(Path(sys.argv[1]), sys.argv[2])))
