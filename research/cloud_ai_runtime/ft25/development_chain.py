"""Offline readback of the pre-existing 752-byte M22 development diagnostic only."""
from decimal import Decimal
from pathlib import Path
import sys

from qwen_profiles import ARCHIVE, HARNESS, M22, METHODS, NODE, QWEN, SUPERVISOR, closed, digest, select
from session_public import content, process
from recovery_public import fixed, match, observe_worker
from panel_public import worker_profile
from driver import binding, scope
from flow import investigation, parse, stamp
from harness import TOOL
from readback import reconcile, units
from score import freeze_check, gate
from worker import FIRST, check, choice, decode, encode, sha
import interaction_report

CHAIN = '614c5bf60c321f687066d687d9e927888e35c386e037cd5c1b09b73fa44b17d4'
SOURCE = '40bc7292dcd85241ebccdf3094bc442ce310fd91906b5a9d1eb79573d8228f04'
REQUEST = '2e15421af2a735a9007efcd3912f57b34af51ce9d8c9a96999a0bb802aa9d966'
POSITIONS = ('direct_a', 'serial_a', 'paired_a', 'paired_b', 'serial_b', 'direct_b')
FIRST_SCOPE = scope(81, case=2)
REVIEW = scope(82, case=2)


def sha_text(value):
    return sha(value.encode())


def original(packet, truth):
    check(sha_text(packet) == REQUEST == truth['request'] and len(packet.encode()) == 752, 'input')
    body = decode(packet)
    source = body['state']
    proof = reconcile(source)
    match(proof['source_sha'], SOURCE)
    match(proof['exact'], truth['answer'])
    match(proof['minor'], {k: int(Decimal(v)*100) for k, v in truth['totals'].items()})
    options = list(body['questions']['choice']['criteria'])
    match(sorted(options), sorted([*proof['rivals'], 'unknown']))
    old = fixed('chain18.json', CHAIN)['readback']
    match([proof['counts'], proof['minor'], len(proof['rivals'])], [old['counts'], old['minor'], old['rivals']])
    rows = []
    for entry in decode(source)['rows']:
        amount, currency = entry['amount'], entry['ccy']
        check(currency in ('CNY', 'EUR'), 'unregistered units')
        rows.append(dict(observation=sha_text(entry['id']), source_cell=sha_text(entry['cell']),
                         reference=sha_text(entry['ref']), currency=currency, scale=2,
                         scaled=str(units(amount)), record=sha_text(encode(entry))))
    for currency, value in proof['minor'].items():
        subset = [entry for entry in rows if entry['currency'] == currency]
        match([len(subset), sum(int(e['scaled']) for e in subset)], [proof['counts'][currency], value])
    return dict(request=REQUEST, source=SOURCE, bytes=752, counts=proof['counts'], rows=rows,
                totals_scaled={k: str(v) for k, v in proof['minor'].items()}, scale=2), proof


def judge(leg, packet, role, threads, ordinal, direct):
    w, event = leg['worker'], leg['result']
    expected = dict(**worker_profile(role, threads), role=role, slots=1, archive=ARCHIVE)
    actual = observe_worker(w, expected)
    if direct:
        check('generation' not in leg, 'wrong direct trial')
    else:
        match(leg['generation'], ordinal)
    match([event['request'], event['bytes'], event['pid'], event['response']],
          [REQUEST, 752, w['pid'], sha_text(event['raw'])])
    vote = choice(role, packet, event['raw'])
    usage = decode(event['raw'])['usage']
    match(usage['output_tokens'], 0)
    check(type(event['start_ns']) is type(event['end_ns']) is int
          and 0 < event['start_ns'] < event['end_ns']
          and (event['end_ns']-event['start_ns'])/1e6 == event['ms'], 'native clock')
    effect = sha_text(encode(vote['probabilities']))
    return vote, dict(worker=actual, request=REQUEST, response=event['response'],
                      input_tokens=usage['input_tokens'], output_tokens=0, probabilities=effect,
                      choice=sha_text(vote['choice']), confidence=vote['confidence'],
                      **select(event, ('ms', 'peak_kib')))


def judges(model, packet, mode, pair):
    direct = mode == 'direct'
    match(sorted(model['legs']), sorted(FIRST))
    if direct:
        match(pair, None)
        receipt = None
    else:
        check(mode in ('serial', 'paired'), 'unknown mode')
        match([pair['id'], pair['epoch'], pair['scope_digest'], pair['input_digest'], pair['status'],
               pair['rust_dispatch'], pair['reuse']], [1, 1, binding(FIRST_SCOPE), REQUEST, 'ok', True, False])
        receipt = select(pair, ('queue_ms', 'elapsed_ms'))
        check(receipt['queue_ms'] <= receipt['elapsed_ms'] <= 180000, 'pair coverage')
    votes, events = {}, {}
    spans = []
    seen = set()
    for i, role in enumerate(FIRST, 1):
        leg = model['legs'][role]
        votes[role], events[role] = judge(leg, packet, role, 2 if mode == 'paired' else 4, i, direct)
        spans.append((leg['result']['start_ns'], leg['result']['end_ns']))
        seen.add((leg['worker']['pid'], leg['worker']['birth']))
    check(len(seen) == 2, 'judge worker collision')
    reason = gate(*(votes[role] for role in FIRST))
    check(reason == model['reason'] and reason in ('weak', 'weak_abstain', 'disagree'), 'ineligible')
    left, right = spans
    overlap = max(0, min(left[1], right[1])-max(left[0], right[0]))/1e6
    check(mode == 'paired' or overlap == 0, 'unexpected concurrency')
    return votes, dict(role_events=events, disposition=reason, supervisor=receipt, overlap_ms=overlap)


def stage(row, name, worker, source_digest):
    check(row['stage'] == name and 'error' not in row, 'failed review')
    data = row['result']
    hearing = name == 'investigation'
    match(data['methods'], METHODS+(['tools/call'] if hearing else []))
    match([data['delivered'], len(data['tools']), len(data['events'])],
          [hearing, int(hearing), 1+int(hearing)])
    received = []
    for t in data['tools']:
        match([t['name'], t['facts_sha256']], [TOOL, source_digest])
        received.append(dict(call=digest(t['call_sha256']), facts=source_digest, **select(t, ('tool_ms',))))
    costs = select(data, ('ms', 'first_upstream_ms'))
    check(0 < data['first_upstream_ms'] <= data['ms'] <= 360000, 'stage duration')
    native = []
    for index, event in enumerate(data['events']):
        match([event['pid'], event['withdrawn']], [worker['pid'], hearing and index == 1])
        timing = select(event, ('ms', 'preflight_ms', 'peak_kib'))
        check(timing['ms']+timing['preflight_ms'] <= (180000 if index else 240000), 'phase')
        native.append(dict(request=digest(event['request']), response=digest(event['response']),
                           comparison=digest(event['comparison']), catalog_withdrawn=event['withdrawn'],
                           **content(event, 16384), **timing))
    check(sum(e['ms']+e['preflight_ms'] for e in native) <= costs['ms'], 'stage clocks')
    return dict(answer=sha_text(data['answer']), native=native, tools=received, **costs)


def parsed(rows, packet, worker, votes, proof):
    blind, inquiry, output = rows
    options = decode(packet)['questions']['choice']['criteria']
    source = decode(packet)['state']
    a = decode(blind['result']['answer'])
    check(set(a) == {'choice'} and a['choice'] in options, 'blind choice')
    gate_input = investigation(packet, votes, a['choice'], 'budget')
    match(decode(gate_input.source), dict(receipt=stamp(source), original=decode(source)))
    b = parse(inquiry['result']['answer'], options, stamp(source))
    match(output['answer'], b)
    statement = output['receipt']
    match(statement['proof'], proof)
    match(statement['identity'], sha_text(encode([FIRST_SCOPE, REQUEST])))
    consistent = b['choice'] == proof['exact']
    match([statement['inserted'], statement['status'], output['blind_consistent'], statement['consistent']],
          [True, 'unresolved', a['choice'] == proof['exact'], consistent])
    first = stage(blind, 'blind', worker, None)
    second = stage(inquiry, 'investigation', worker, sha_text(gate_input.source))
    clock = select(output, ('elapsed_ms',))['elapsed_ms']
    reread = select(statement, ('readback_ms',))['readback_ms']
    check(first['ms']+second['ms']+reread <= clock < 1800000, 'chain deadline')
    return dict(blind=first, investigation=second, decision_status='unresolved',
                blind_consistent=output['blind_consistent'], final_consistent=consistent,
                readback_ms=reread, elapsed_ms=clock, remaining_ms=round(1800000-clock, 6))


def read(rows, packet, mode, proof, binary):
    if mode == 'direct':
        model, ready, blind, inquiry, output = rows
        worker, pair = ready['ready'], None
        match([blind['receipts'], inquiry['receipts']], [[], []])
    else:
        claim, model, blind, inquiry, output, end = rows
        pair = claim['pair']
        worker = blind['receipts'][0]['worker']
        match([end['footprint']['mode'], end['footprint']['binary'], end['status']['starts'],
               end['status']['active']], [mode, binary, 3, None])
        live, = end['status']['workers']
        match([live['role'], live['generation'], live['pid']], [QWEN, 3, worker['pid']])
    votes, one = judges(model, packet, mode, pair)
    resident = process(worker)
    check(worker['role'] == QWEN, 'role')
    stages = parsed([blind, inquiry, output], packet, worker, votes, proof)
    dispatches = []
    if pair:
        seen = {}
        for stage_row in (blind, inquiry):
            reply = interaction_report.turn(stage_row, REVIEW, True, seen)
            for leg in reply['dispatched']:
                match([leg['id'], leg['generation'], leg['epoch'], leg['status'], leg['scope_digest']],
                      [len(dispatches)+2, 3, 1, 'ok', binding(REVIEW)])
                cost = select(leg, ('queue_ms', 'elapsed_ms', 'ms'))
                check(cost['queue_ms']+cost['ms'] <= cost['elapsed_ms']+.002, 'elapsed')
                dispatches.append(dict(job=leg['id'], generation=3, **cost))
        match(seen, {3: worker})
        check(len(dispatches) == 3, 'incomplete chain')
    return dict(mode=mode, first=one, worker=resident, dispatches=dispatches, **stages)


def previous(dev):
    packets, answers, _ = freeze_check(dev)
    packet = packets[2]
    source, proof = original(packet, answers[2])
    base = fixed('chain18.json', CHAIN)
    results = []
    for file, key, name in (('budget_direct', base['direct_result'], 'direct'),
                            ('chain18/receipts', base['pin']['receipts'], 'serial')):
        content_bytes = (dev/file).read_bytes()
        check(sha(content_bytes) == key, 'historical capture')
        record = read(list(map(decode, content_bytes.splitlines())), packet, name, proof,
                      base['pin']['code']['ft-lab'])
        results.append(record)
    check(results[0]['first']['disposition'] == results[1]['first']['disposition'] == base['reason'],
          'reference route')
    for v in results:
        match([v['final_consistent'], v['blind_consistent']], [base['readback']['consistent'],
                                                              base['readback']['blind_consistent']])
        for role in FIRST:
            match(v['first']['role_events'][role]['response'], base['judges'][role]['response'])
    return source, proof, packet, results


def comparison(a, b):
    x = a['first']
    y = b['first']
    keys = ('request', 'response', 'probabilities', 'confidence', 'choice', 'input_tokens', 'output_tokens')
    diffs = {role: {k: x['role_events'][role][k] == y['role_events'][role][k] for k in keys} for role in FIRST}
    turns = {}
    for name in ('blind', 'investigation'):
        calls = list(zip(a[name]['native'], b[name]['native'], strict=True))
        fields = ('request', 'response', 'comparison', 'prompt', 'prompt_n', 'predicted_n')
        turns[name] = {k: [t[k] == u[k] for t, u in calls] for k in fields}
        turns[name].update(answer=a[name]['answer'] == b[name]['answer'],
                           source=[t['facts'] for t in a[name]['tools']] ==
                                  [t['facts'] for t in b[name]['tools']])
    return dict(first=diffs, same_route=x['disposition'] == y['disposition'],
                final_consistency_unchanged=a['final_consistent'] == b['final_consistent'], **turns)


def aggregate(rows):
    wall = sum(x['meter']['arm_wall_ms'] for x in rows)
    cpu = sum(x['meter']['cpu_s'] for x in rows)
    consistent = sum(x['final_consistent'] for x in rows)
    return dict(offered=len(rows), unresolved=len(rows), source_consistent=consistent,
                wall_ms=round(wall, 3), cpu_s=round(cpu, 6),
                peak_tree_kib=max(x['meter']['sampled_tree_kib'] for x in rows),
                consistent_per_min=round(60000*consistent/wall, 5),
                cpu_s_per_consistent=round(cpu/consistent, 6) if consistent else None,
                recorded_adoptions=0, measured_financial_write=None, seconds_per_settlement=None)


def publish(dev):
    source, proof, packet, references = previous(dev)
    rows = []
    for pos in POSITIONS:
        name = 'flow_m22_'+pos
        mode = pos.split('_')[0]
        items, meta = closed(dev, name, 'flow', [mode, '2', 'budget'])
        receipt = read(items, packet, mode, proof, SUPERVISOR)
        check(receipt['elapsed_ms'] <= meta['meter']['arm_wall_ms']+.001, 'wall')
        rows.append(dict(name=name, **meta, **receipt))
    check(len({r['archive'] for r in rows}) == len(rows), 'duplicate capture')
    for row in rows:
        row['vs_first_direct'] = comparison(rows[0], row)
        row['vs_historical_direct'] = comparison(references[0], row)
    summaries = {mode: aggregate([r for r in rows if r['mode'] == mode])
                 for mode in ('direct', 'serial', 'paired')}
    return dict(schema='ft25-development-chain/1', historical=CHAIN, revision=M22,
                node=NODE, harness=HARNESS, material=source, arms=rows, summary=summaries)


if __name__ == '__main__':
    op, location = sys.argv[1:]
    if op == 'prior':
        data, _, _, refs = previous(Path(location))
        print(sha_text(encode([data, comparison(*refs)])))
    else:
        check(op == 'publish', 'command')
        print(encode(publish(Path(location))))
