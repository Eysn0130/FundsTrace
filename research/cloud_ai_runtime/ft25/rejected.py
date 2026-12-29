"""Failure-only observer for a gateway's bounded diagnostic read.

No stream repair or substitution. This entry point refuses a successful trial.
Neither the measured program nor any existing scorer imports it.
"""
from pathlib import Path
import re
import sys

from box_v2 import SKILL
from metrics import burst
from proof_v2 import verify
from publish_replay import RUNTIME
from readback_v1 import (BASE, BUDGET, CHECKPOINT, FILE, PINS, POST, PUBLISHED, Q, SERVER,
                         SOURCES, baseline, check, compare, decode, encode, find, hex_digest,
                         lifecycle, load, native, number_fields, one, pin, reconcile, span,
                         stage, traffic, worker)
from summary import bound_revision, qualify, run as frozen

CUT = 'native_response_over_budget'
LIMIT = 128 * 1024
SOURCE = {
    'desktop_model_trial.py': '2403da8f0df6a8fac401f602e2dd4a05882354cce188ca64305339bbb4285e93',
    'official_review_gateway.py': 'd6acbd8b6491513f4960a3d69815ec01f518284ea317db20b7339154364533db',
}


def cutoff(send, headers, end, wire, origin):
    """Bind the incomplete last observation. Never create a missing DONE, timing or token."""
    check(send['seq'] == headers['seq'] == end['seq'] and
          send['path'] == wire['path'] == POST and send['role'] == Q and
          send['stream'] is True and send['has_tools'] is True and
          send.get('reasoning_budget_tokens', 0) == 0 and send['schema'] is False and
          send['size'] == wire['bytes'] and send['sha256'] == wire['sha256'] and
          hex_digest(wire['sha256']) and abs(send['t']-origin-wire['sent_s']) < 1 and
          send['t'] <= headers['t'] <= end['t'], 'cut request')
    check(headers['status'] == 200 and headers['chunked'] is True and
          'done' not in end and 'usage' not in end and 'timings' not in end and
          end.get('finish') is None and end['error'] is None and
          abs(end['t']-send['t']-end['after_s']) < 0.1 and
          abs(send['overall_left_s']-end['overall_left_s']-end['after_s']) < 0.1 and
          end['size'] == end['chunk_bytes'] == LIMIT+1 and hex_digest(end['sha256']) and
          end['sha256'] == end['chunk_digest'] and
          0 < end['after_s'] < send['stage_left_s'] <= send['overall_left_s'] <= BUDGET and
          0 < end['overall_left_s'] < send['overall_left_s'], 'not a bounded partial body')
    return dict(path=POST, role=Q, **worker(send), **number_fields(wire, 'sent_s bytes'),
                sha256=wire['sha256'], archive_post_equal=False,
                **number_fields(send, 'seq overall_left_s stage_left_s cache_prompt has_tools '
                               'schema messages stream max_tokens reasoning_budget_tokens'),
                headers=number_fields(headers, 'status chunked after_s'),
                cli=number_fields(send['cli'], 'pid parent born_ticks'), response=stage(end))


def interrupted(events, item, prior):
    review = item['review']
    check(review['stage'] == CUT and not review['terminal_match'] and
          not item.get('program_gate', {}).get('passed') and
          not item.get('proof', {}).get('assessed'), 'different failure')
    sends, replies, headers = (find(events, field) for field in ('send', 'response', 'headers'))
    posts = item['posts']
    check(len(posts) == len(sends) == len(replies) == len(headers) and
          [v['seq'] for v in sends] == sorted({v['seq'] for v in sends}) and
          [v['seq'] for v in sends] == [v['seq'] for v in replies] == [v['seq'] for v in headers],
          'missing wire event')
    last = sends[-1]
    clock = one(find(events, 'decision'))['offset']
    final = cutoff(last, headers[-1], replies[-1], posts[-1], clock)
    if len(posts) <= len(prior['posts']):
        final['archive_post_equal'] = posts[-1]['sha256'] == prior['posts'][len(posts)-1]['sha256']
    # Validate each earlier exchange under the unchanged complete-stream rule.
    earlier = [e for e in events if e.get('seq') != last['seq']]
    result = traffic(earlier, dict(item, posts=posts[:-1]), prior)
    result.append(final)
    check(len(result) == len(posts) and all(p['sha256'] == w['sha256'] and
          p['bytes'] == w['bytes'] and p['path'] == w['path']
          for p, w in zip(result, posts, strict=True)), 'incomplete accounting')
    return result


def case(events, item, old):
    cut = item['two']['review']['stage'] == CUT
    if not cut:
        row = compare(events, item, old)
    else:
        for k in ('sources', 'request_bytes', 'request_sha256', 'request_json', 'threshold',
                  'options', 'presentation', 'abstain', 'targets'):
            check(item[k] == old[k], 'changed evidence')
        finish = one(find(events, 'readback_end'))
        first = one(find(events, 'prepare'))
        row = dict(source=item['sources'], presentation=item['presentation'],
                   request_bytes=item['request_bytes'], request_sha256=item['request_sha256'],
                   total_s=span(first, finish), prep_s=span(first, find(events, 'arm')[0]),
                   post_lease_readback_s=span(find(events, 'arm_end')[-1], finish),
                   adoptions=0, score=None)
        for arm in ('single', 'two'):
            data, prior = item[arm], old[arm]
            current = [e for e in events if e['arm'] == arm]
            posts = (interrupted if arm == 'two' else traffic)(current, data, prior)
            eq = [(p['path'], p['sha256']) for p in prior['posts']]
            part = dict(lease_setup_s=data['lease_setup_s'], elapsed_s=data['elapsed_s'],
                        full_s=span(one(find(current, 'arm')), one(find(current, 'arm_end'))),
                        lease_wait_ns=sum(v['wait_ns'] for v in find(current, 'lease_wait')),
                        native=native(item, arm, posts, prior), posts=posts,
                        archive_posts_equal=eq == [(p['path'], p['sha256']) for p in posts])
            if arm == 'two':
                part['review'] = reconcile(data, current, prior, posts)
            row[arm] = part
    row['outcome'] = qualify(row, item['two'], old)
    if cut:
        check(row['two']['review']['review_reason'] == 'input_over_budget' and
              row['outcome']['status'] == 'incomplete' and
              not row['outcome']['complete_investigation'], 'interrupted success')
        chats = [p for p in row['two']['posts'] if p['path'] == POST]
        tail = chats[-1]
        row['cutoff'] = dict(limit_bytes=LIMIT, observed_bytes=tail['response']['size'],
                             remaining_s=one(e for e in find(events, 'response')
                                             if e['seq'] == tail['seq'])['overall_left_s'],
                             complete_chats_before_cut=burst(chats[:-1]),
                             complete_body=False, prefix_sha256=tail['response']['sha256'])
        # This digest identifies a prefix. The original trace is still checked
        # by the controller auditor before any public projection.
    return row


def run(root, name):
    check(root.is_absolute() and root == root.resolve() and name in ('pinned_ab', 'pinned_ba'),
          'unsupported trial')
    try:
        frozen(root, name)
    except ValueError as err:
        check(str(err) == 'incomplete stream', 'unexpected failure')
    else:
        raise ValueError('not rejected by the frozen observer')
    d = root / 'ft25' / name
    check(d == d.resolve(), 'unsafe root')
    stamp = decode((d / 'stamp').read_bytes())
    check(stamp['mode'] == 'pinned' and stamp['public'] == SOURCES and stamp['pins'] == PINS
          and stamp['exit'] == 0 and stamp['code']['ft25-runtime'] == RUNTIME
          and stamp['order'] == (['window', 'issuer'] if name == 'pinned_ab' else ['issuer', 'window'])
          and sorted(stamp['order']) == sorted(PUBLISHED)
          and all(pin(d/k) == stamp[k] for k in ('meter', 'finish', 'timeline', 'procedure', 'rust_trace')),
          'unsealed trial')
    check(all(pin(Path(__file__).resolve().parents[3] / 'app/services' / file) == digest for file, digest in SOURCE.items()),
          'gateway code drift')
    procedure = decode((d / 'procedure').read_bytes())
    check(stamp['procedure_file'] == stamp['code']['SKILL.md'] == procedure['source'] == SKILL
          and procedure['delivery'] == 'host-inline-v1' and procedure['bytes'] == 1797 and
          procedure['block_sha256'] == '0eba55db567fc57fe179c439eaaa1b300b156d0800e9519e143b7ab6f23bb945',
          'procedure')
    events = [decode(raw) for raw in (d / 'timeline').read_bytes().splitlines()]
    check([v['case'] for v in find(events, 'prepare')] == stamp['order'] and
          all(a['t'] <= b['t'] for a, b in zip(events, events[1:])) and events[-1]['event'] == 'closed',
          'clock')
    folder = decode((d / 'finish').read_bytes())['application']
    check(re.fullmatch('isolated-[a-z0-9_]{8}', folder), 'store')
    app = d / 'runs' / folder
    check(app.resolve() == app and list(app.parent.iterdir()) == [app], 'ambiguous store')
    old = load(root / 'ft25/v1/transport.json')
    baseline(old)
    cases = {}
    for key in stamp['order']:
        data = decode((app / ('native-' + key + '.json')).read_bytes())
        single = decode((app / ('single-' + key + '.json')).read_bytes())
        check(single['single'] == data['single'] and
              all(data[k] == v for k, v in single['packet'].items()), 'arm drift')
        cases[key] = case([v for v in events if v['case'] == key], data, old[key])
    pressure = number_fields(stamp['memory_events'], 'low high max oom oom_kill oom_group_kill')
    meter = number_fields(decode((d / 'meter').read_bytes()), 'arm_wall_ms exit samples sampled_tree_kib '
                          'sampled_anon_kib sampled_servers_kib child_max_kib cpu_s major_faults '
                          'immediate_survivors survivors')
    check(any('cutoff' in c for c in cases.values()) and
          meter['exit'] == meter['survivors'] == pressure['oom'] == pressure['oom_kill'] == 0,
          'cleanup or no cut')
    result = dict(version='ft25-rejected-stream-1', name=name, mode='pinned', order=stamp['order'],
                  checkout=stamp['checkout'], recipe=bound_revision(stamp), observer=CHECKPOINT,
                  cloud2=BASE, transport=FILE, public=SOURCES, pins=PINS, server=SERVER,
                  procedure={k: procedure[k] for k in ('source','delivery','block_sha256','bytes')},
                  stamp=pin(d / 'stamp'), timeline=stamp['timeline'], code=stamp['code'],
                  overall_seconds=BUDGET, pressure=pressure, meter=meter, workers=lifecycle(events),
                  cases=cases, frozen_observer='incomplete_stream', eligible_for_speedup=False)
    result['adapter'] = verify(d, stamp, result)
    return result


if __name__ == '__main__':
    print(encode(run(Path(sys.argv[1]), sys.argv[2])))
