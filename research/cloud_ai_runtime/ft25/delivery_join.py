"""Join an owner's semantic history to observed transport. No decision or grant issuer."""
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sys

from publish_replay import BASE, CONTROL, RUNTIME, validate
from readback_v1 import FILE, ONE, POST, PUBLISHED, check, decode, pin

PEER = '38c076bca97b85d1b4a059b3c9020944d365daa7'
HISTORY = '6c2825124ee928c80853651704a44d44113ac172504a1976684ac5e6bf888065'
REFERENCE = '9e08472a3ef4fde3678d97d568b40ffef2abcd27'
APPROVED = {
    'reference_ab': '445326e38993d3e55463148962ad85db18569709b53997fc41eceeb34fd74bf2',
    'reference_ba': 'c451d1d210689537c61fbfa4afd8d82aaae42bd66e47b48b26739c23f151dba8',
}


def digest(item):
    data = json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False) + '\n'
    return hashlib.sha256(data.encode()).hexdigest()


def correlation(name, revision, kind):
    return 'syn-ft25-' + digest([name, revision, kind])[:20]


def checked_hash(s):
    return type(s) is str and re.fullmatch('[a-f0-9]{64}', s) and s != '0'*64


def chain(run, offered, *, archived=False):
    """Match each actual delivery to its following POST, preserving order."""
    review = run['review']
    items = review['deliveries' if archived else 'tools']
    chats = [p for p in run['posts'] if p['path'] == POST]
    check(len(items) == review['forwarded_tool_reads'] and len(chats) == review['turns']
          and review['blind_delivered'] and review['disclosed_after_blind'], 'delivery counts')
    seen = set()
    records = []
    for j, tool in enumerate(items):
        turn = tool['turn']
        check(type(turn) is int and turn == j+3 and turn <= len(chats) and tool['name'] in offered,
              'turn or capability')
        send = chats[turn-1]
        row = {key: tool[key] for key in
               ('name', 'arguments_sha256', 'call_id_sha256', 'result_sha256', 'turn')}
        row['post'] = send['sha256']
        check(all(checked_hash(row[k]) for k in row if k not in ('name', 'turn')) and
              row['call_id_sha256'] not in seen, 'unbound tool')
        seen.add(row['call_id_sha256'])
        if not archived:
            check(tool['sequence'] == j+1 and tool['result_chars'] > 0 and
                  tool['delivery_sent_s'] == send['sent_s'] and send['headers']['status'] == 200
                  and send['messages'] == 3+2*j and chats[turn-2]['has_tools'] and
                  tool['result_to_send_s'] > 0, 'missing delivery')
        records.append(row)
    return digest(records)


def reconcile(history, transport):
    """Consume the pinned six public observations without interpreting an answer."""
    check(pin(history) == HISTORY and pin(transport) == FILE, 'owner revision')
    side, old = (decode(p.read_bytes()) for p in (history, transport))
    check(side['schema'] == 'ft25-semantic/1' and side['synthetic_only'] is True
          and side['activation'] is side['production'] is False and
          side['evidence_revision'] == 'synthetic-interchange-rule/1', 'version')
    sources = {'development': (FILE, old)}
    for name, checksum in CONTROL.items():
        f = BASE / ('ft25_' + name + '.json')
        check(pin(f) == checksum, 'control digest')
        sources[name] = (checksum, decode(f.read_bytes()))
    pending = {(n, k) for n in sources for k in PUBLISHED}
    for event in side['observations']:
        name, key = event['name'], event['kind']
        check((name, key) in pending, 'unexpected or duplicate authority')
        pending.remove((name, key))
        sha, doc = sources[name]
        case = doc['cases'][key]
        pair = case['two']
        review = pair['review']
        archived = name == 'development'
        offered = old['cases'][key]['two']['review']['offered']
        reason = pair['review_gate']['reason'] if archived else review['review_reason']
        check(event['archive'] == sha and
              event['correlation_id'] == correlation(name, event['revision'], key) and
              event['request_sha256'] == case['request_sha256'] == PUBLISHED[key][1] and
              Decimal(event['elapsed_s']) == Decimal(str(pair['elapsed_s'])) and
              event['stage'] == review['stage'] and event['reason'] == reason and
              event['terminal_match'] is review['terminal_match'] and
              event['forwarded'] == review['forwarded_tool_reads'] and
              event['delivered'] is (event['forwarded'] > 0) and
              event['tool_chain_sha256'] == chain(pair, offered, archived=archived), 'join')
    check(not pending, 'missing histories')
    return side, old


def observation(doc, kind, old, revision):
    """A transport event can establish delivery, but cannot verify an economic claim."""
    case = doc['cases'][kind]
    run, outcome = case['two'], case['outcome']
    review = run['review']
    before = old['cases'][kind]
    expected = before['two']['review']['offered']
    check(case['request_sha256'] == before['request_sha256'] and case['source'] == before['sources']
          and case['presentation'] == before['presentation'], 'changed evidence')
    for post in run['posts']:
        check(0 < post['stage_left_s'] <= post['overall_left_s'] <= 1800 and
              abs(post['sent_s']+post['overall_left_s']-1800) <= 0.1 and
              0 <= post['response']['after_s'] < post['stage_left_s'], 'delivery deadline')
    first = [p for p in run['posts'] if p['path'] == ONE]
    chats = [p for p in run['posts'] if p['path'] == POST]
    check(len(first) == 2 and all(p['stage_left_s'] <= 180 and
          p['sha256'] == case['request_sha256'] and p['response']['usage']['output_tokens'] == 0
          for p in first) and chats and not chats[0]['has_tools'] and
          chats[0]['stage_left_s'] <= 360, 'separate first and blind clocks')
    terminal = review.get('terminal')
    parsed = None
    if review['terminal_match']:
        check(terminal and terminal['gateway_close'] is False
              and terminal['model_request_sha256'] == [q['sha256'] for q in chats[1:]]
              and terminal['final_model_response_sha256'] == chats[-1]['response']['sha256'],
              'terminal mismatch')
        check(terminal['verdict_sha256'] is None, 'unexamined verdict')
    elif review['stage'] == 'native_stream_rejected':
        parsed = False
    counters = outcome['product_review_counters']
    check(review['forwarded_tool_reads'] == counters['review_tools_forwarded'] ==
          counters['review_tools_executed'] and counters['review_tool_refused'] == 0 and
          counters['review_terminal_matched'] == int(review['terminal_match']) and
          case['score'] is outcome['score'] is None, 'counter mismatch')
    check(outcome['gate_passed'] is False and case['score'] is None and case['adoptions'] == 0,
          'authority changed')
    return dict(correlation_id=correlation(doc['name'], revision, kind), kind=kind,
                name=doc['name'], revision=revision, request_sha256=case['request_sha256'],
                tool_chain_sha256=chain(run, expected), stage=review['stage'],
                reason=review['review_reason'], eligible=review['eligible'],
                terminal_match=review['terminal_match'], gate_passed=outcome['gate_passed'],
                complete_investigation=outcome['complete_investigation'],
                offered=None, first_gate=review['first_reason'], first_proposals=len(first),
                blind_proposal=review['blind_delivered'], cited=counters['review_cited'],
                source_reads=counters['review_source_reads'], originals=counters['review_sql_originals'],
                http_confirmed=review['forwarded_tool_reads'], answer=dict(status='withheld'),
                executed=counters['review_tools_executed'], refused=counters['review_tool_refused'],
                forwarded=review['forwarded_tool_reads'], proposed=parsed,
                delivered=bool(review['forwarded_tool_reads']), verified=None, adopted=False,
                score=None, elapsed_s=str(run['elapsed_s']))


def collect(history, transport, approved, revision):
    side, old = reconcile(history, transport)
    events = []
    for name, signature in approved.items():
        path = BASE / ('ft25_' + name + '.json')
        check(pin(path) == signature, 'different observed input')
        doc = decode(path.read_bytes())
        validate(doc)
        for kind in doc['order']:
            event = observation(doc, kind, old, revision)
            event['archive'] = signature
            events.append(event)
    ids = [v['correlation_id'] for v in [*side['observations'], *events]]
    check(len(set(ids)) == len(ids), 'correlation reuse')
    return dict(**{k: side[k] for k in ('schema', 'evidence_revision', 'synthetic_only',
                'production', 'activation')}, operator='settled-transfer.1', executable=RUNTIME,
                owner=PEER, history=HISTORY, reconciled=len(side['observations']), observations=events)


if __name__ == '__main__':
    print(json.dumps(collect(Path(sys.argv[1]), Path(sys.argv[2]), APPROVED, REFERENCE), indent=2))
