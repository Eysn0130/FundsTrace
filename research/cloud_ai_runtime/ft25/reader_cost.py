"""Associate V4 operating costs with actual native reads and observed reader branches.

Only a pinned public V4 capture qualifies. This reader never opens a socket,
parses a model frame, requests a retry or reconstructs an earlier missing reply.
"""
from pathlib import Path
import sys

import framing_v4
import paired_trials as paired
from readback_v1 import POST, check, encode, hex_digest, load, sha

# Source sites verified against the pinned native chat reader and its synthetic controls.
MIXED = {720: ('MixedSubmission', 'mixed_submission'),
         721: ('TerminalFailure', 'mixed_other_tool')}
INCOMPLETE = {705: 'finish_rejected', 709: 'terminator_or_finish_missing'}


def revision():
    src = Path(__file__).resolve().parents[3]/'app/services'
    check(sha((src/'official_review_wire.py').read_bytes()) == framing_v4.WIRE and
          sha((src/'official_review_gateway.py').read_bytes()) == framing_v4.GATE,
          'reader revision')


def branch(frame, reply):
    result, line = frame['parser_result'], frame['wire_line']
    check(result in framing_v4.CLASSES and type(frame['elapsed_ns']) is int
          and frame['elapsed_ns'] >= 0, 'invalid reader')
    if result == 'returned':
        check(line is None, 'return with failure site')
        return 'returned'
    check(line is None or type(line) is int and 1 <= line <= 798, 'unknown site')
    if line in MIXED:
        cls, code = MIXED[line]
        counts = reply['delta_events']
        check(result == cls and reply['finish'] == 'tool_calls' and reply['done'] is True and
              all(type(counts[k]) is int and counts[k] > 0 for k in ('text', 'tool')),
              'conflicting mixed observation')
        return code
    if line in INCOMPLETE:
        check(result == 'TerminalFailure', 'different exception')
        return INCOMPLETE[line]
    check(result != 'MixedSubmission', 'different submission site')
    return 'other_exception'


def attribute(post, pulse, parse):
    response = post['response']
    check(pulse['request'] == post['sha256'] and pulse['response'] == response.get('sha256')
          and 0 < response['after_s'] < post['stage_left_s'] and pulse['observed_s'] > 0
          and 0 < pulse['remaining_return_s'] < pulse['remaining_start_s'] <= 1800,
          'clock or exchange')
    common = dict(sequence=post['seq'], request=post['sha256'], native_response=pulse['response'],
                  observed_bytes=response['size'], first_text_s=pulse['first_text_s'],
                  remaining_s=pulse['remaining_return_s'], http_s=response['after_s'],
                  send_to_receive_log_s=pulse['observed_s'])
    if parse is None:
        check(pulse['complete'] is False and pulse['response'] is None and
              pulse['server_counters_present'] is False and response['size'] == 131073 and
              'done' not in response and 'timings' not in response and hex_digest(response['prefix_sha256']),
              'unexpected absence of parser')
        return dict(**common, prefix=response['prefix_sha256'], branch='bounded_prefix',
                    measured_parser_ns=None, server=None)
    check(parse['seq'] == post['seq'] and parse['origin'] == 'native' and
          pulse['response'] == parse['response_sha256'] and pulse['complete'] is True and
          parse['closing_ns'] is None, 'response and parser disagree')
    counters = response.get('timings')
    check(pulse['server_counters_present'] is bool(counters), 'missing counters')
    server = None
    if counters:
        # HTTP time encloses both counters. The residual is descriptive.
        # It cannot be assigned to a queue, a stall or the parser.
        gap = response['after_s']*1000 - counters['prompt_ms'] - counters['predicted_ms']
        server = dict(prefill_ms=counters['prompt_ms'], new_tokens=counters['prompt_n'],
                      reused=counters['cache_n'], decode_ms=counters['predicted_ms'],
                      generated=counters['predicted_n'], http_less_native_ms=round(gap, 6))
    return dict(**common, prefix=None, branch=branch(parse, response),
                measured_parser_ns=parse['elapsed_ns'], server=server)


def case(doc, key):
    trial = doc['cases'][key]
    armed = trial['two']
    reads = [r for r in doc['parser'] if r['case'] == key]
    native = [r for r in reads if r['origin'] == 'native']
    local = [r for r in reads if r['origin'] == 'gateway']
    check(len(local) <= 1 and reads == native+local, 'reader order')
    chats = [p for p in armed['posts'] if p['path'] == POST]
    check(len(chats) > 1 and len(native)+int('cutoff' in trial) == len(chats),
          'missing, duplicate or spurious parser')
    entries = []
    phases = doc['phases'][key]
    for i, (post, pulse) in enumerate(zip(chats, phases['chats'], strict=True)):
        item = attribute(post, pulse, native[i] if i < len(native) else None)
        entries.append(item)
    local_close = None
    if local:
        closing, = local
        check(closing['seq'] is None and type(closing['closing_ns']) is int
              and closing['closing_ns'] >= 0 and type(closing['elapsed_ns']) is int
              and closing['elapsed_ns'] >= 0 and 'cutoff' not in trial
              and closing['response_sha256'] not in {x['native_response'] for x in entries},
              'synthetic closing is not a native response')
        local_close = {k: closing[k] for k in ('response_sha256', 'parser_result', 'wire_line',
                                               'elapsed_ns', 'closing_ns')}
    review = armed['review']
    # A reader returning an object is independent of a terminal proof and of any gate.
    return dict(kind=key, native_reads=len(native), measured_native_parser_ns=sum(
                x['elapsed_ns'] for x in native), gateway=local_close, final=entries[-1],
                exceptions=[e for e in entries if e['branch'] not in ('returned', 'bounded_prefix')],
                paired_tail_s=phases['paired_tail_after_last_body_s'],
                lease_readback_s=trial['post_lease_readback_s'], stage=review['stage'],
                reason=review['review_reason'], terminal=review['terminal_match'],
                verified=None, recorded_adoptions=trial['adoptions'], measured_financial_write=None)


def run(transport, base, name):
    check(name in paired.TOPOLOGY, 'requires measured V4 reader')
    revision()
    doc, signature = paired.read(base, name)
    paired.observation(doc, signature, load(transport))
    check(doc['wire'] == framing_v4.WIRE, 'other reader')
    return dict(name=name, revision=doc['checkout'], archive=signature, wire=framing_v4.WIRE,
                gateway=framing_v4.GATE, cases=[case(doc, k) for k in doc['order']])


if __name__ == '__main__':
    print(encode(run(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])))
