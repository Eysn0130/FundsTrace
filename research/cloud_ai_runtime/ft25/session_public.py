"""Offline M22 private process and public evidence reconciliation for authorized turns."""
from pathlib import Path
import sys

from qwen_profiles import (HARNESS, M22, NODE, QWEN, SUPERVISOR, TIMINGS, check, closed, decode,
                           digest, encode, identity, select, sha)
from recovery_public import fixed, match, observe_worker
from lookup_readback import PROFILE
from driver import binding, scope
from worker import EMBED
from citation import Page
from sessions import BOOKS, INSTRUCTION
from workloads import QUERY_PREFIX, QUERIES
import live_report
import session_report

SHORT = '40cf15fd31f2e56e4658d54bfc1d9b722198886af9c3720a0a927971740cd7d7'
MEMORY = '8b3b7d010a3a464fb14dc69209612390024a8345510cf902bafd2208ba09bff5'
LONG = '69783f5013c7484e7f50e15dbd29f39784b45193930560af8807b337830e257a'
COMPLETE = ('sessions_serial_m22', 'sessions_resident_m22')
LIVE = {'live_memory_m22': ('serial', 'memory', '0'), 'live_grounded_m22': ('resident', 'grounded', '4')}
SIZES = ('window', 'reserved', 'material', 'estimate', 'rendered')


def authorized(case):
    check(type(case) is int and case in BOOKS, 'case')
    return tuple(scope(v, case=case, canvas=case, edition=case) for v in (case, 100+case))


def address(case, field):
    who, kb = authorized(case)
    check(field in ('shipment reference', 'packing slip'), 'page field')
    page = Page.read(who, kb, BOOKS[case], field)
    data = BOOKS[case][0].encode()
    check(data[page.start:page.end].decode() == page.value and
          sha(data) == page.source and sha(encode(BOOKS[case]).encode()) == page.archive, 'source')
    return page


def citation(page, record):
    if record is None:
        return None
    answer = digest(record['answer_sha'])
    exact = answer in {sha((page.value+e).encode()) for e in ('[R1]', ' [R1]')}
    match(record, dict(verified=exact, archive_sha=page.archive, page_sha=page.source, answer_sha=answer,
                       source_range=[page.start, page.end], chat=page.chat, lookup=page.lookup,
                       field=page.field))
    return dict(archive=page.archive, source=page.source, byte_range=[page.start, page.end],
                answer=answer, citation_matched=exact)


def retrieval(case, field, observed, *, live):
    docs = BOOKS[case]
    check(type(live) is bool and (not live or field == 'shipment reference'), 'query contract')
    query = ('What is the basalt shipment reference code?' if live else
             'What is the basalt '+field+' code in this archive?')
    texts = docs+[QUERY_PREFIX+x for x in [query, *QUERIES[1:]]]
    request = sha(encode(dict(model=EMBED, input=texts)).encode())
    ranks = observed['ranks']
    check(len(ranks) == 3, 'missing query')
    for rank in ranks:
        match(sorted(rank), [0, 1, 2])
    check(ranks[0][0] == 0, 'wrong original')
    return dict(request=request, vector=digest(observed['vector_sha']),
                rival_order=ranks, rank_hits=sum(r[0] == i for i, r in enumerate(ranks)))


def process(worker):
    if worker['role'] == QWEN:
        record = identity('stock', worker, set())
        record.pop('ordinal')
        return record
    return observe_worker(worker, PROFILE)


def content(event, window=32768):
    b = select(event['budget'], SIZES)
    check(all(type(v) is int and v > 0 for v in b.values()) and
          b['window'] == window and b['reserved'] == 256 and
          b['estimate']+256+4096 <= window and b['material']+256+512 <= window
          and b['rendered']+256 <= window, 'request budget')
    clock = select(event['timings'], TIMINGS)
    n = clock['predicted_n']
    match([clock['prompt_n'], clock['cache_n']], [b['rendered'], 0])
    check(type(n) is int and 0 < n <= 256, 'output limit')
    match(event['usage'], dict(prompt_tokens=b['rendered'], completion_tokens=n, total_tokens=b['rendered']+n,
                               prompt_tokens_details=dict(cached_tokens=0)))
    first = event['first_ms']
    check(first and set(first) <= {'tool_calls', 'content'} and
          all(0 < x <= event['ms'] for x in select(first, first.keys()).values()), 'first delta')
    return dict(**clock, first_ms=first, prompt=digest(event['budget']['prompt_sha256']),
                native=digest(event['native']), budget=b)


class Book:
    """Local process aliases are arm-local and cannot confer authority."""
    def __init__(self):
        self.entries = {}
        self.seen = set()
        self.job = 0

    def record(self, leg, wire, owner, role, limit=32768):
        self.job += 1
        worker = leg['worker']
        gen = leg['generation']
        check(type(gen) is int and gen > 0, 'generation')
        if gen not in self.entries:
            match(gen, len(self.entries)+1)
            key = worker['pid'], worker['birth']
            check(key not in self.seen, 'worker alias')
            self.seen.add(key)
            self.entries[gen] = worker
            process(worker)
        match(self.entries[gen], worker)
        match([leg['id'], leg['epoch'], leg['scope_digest'], leg['rust_dispatch'], leg['reuse'],
               leg['status'], worker['role'], wire['pid']],
              [self.job, owner['epoch'], binding(owner), True, False, 'ok', role, worker['pid']])
        req, reply = digest(wire['request']), digest(wire['response'])
        match([leg['request'], leg['input_digest'], leg['response'], leg['ms']],
              [req, req, reply, wire['ms']])
        cost = select(leg, ('queue_ms', 'elapsed_ms', 'ms'))
        extra = select(wire, ('preflight_ms', 'peak_kib'))
        check(cost['queue_ms']+cost['ms']+extra['preflight_ms'] <= cost['elapsed_ms']+.002,
              'dispatch clock')
        if role == EMBED:
            counts = wire['input_counts']
            check(len(counts) == 6 and all(type(v) is int and v > 0 for v in counts)
                  and sum(counts) <= 2048, 'truncated embedding')
            match([wire['usage']['prompt_tokens'], wire['usage']['total_tokens']], [sum(counts)]*2)
            details = dict(input_counts=counts)
        else:
            details = content(wire, limit)
        return dict(job=self.job, generation=gen, request=req, response=reply, **details, **extra, **cost)

    def read(self, starts):
        match(starts, len(self.entries))
        return [dict(generation=k, **process(w)) for k, w in self.entries.items()]


def metrics(rows, meta, mode, program):
    elapsed = sum(r['ms'] for r in rows)
    wall = meta['meter']['arm_wall_ms']
    check(elapsed <= wall+.001 and mode in ('serial', 'resident'), 'service wall')
    replies = [leg for row in rows for leg in row['dispatches']]
    correct = sum(r['correct'] for r in rows)
    ground = [r for r in rows if r['knowledge'] is not None]
    return dict(mode=mode, program=program, offered=len(rows), correct=correct,
                actual_calls=len(replies), knowledge_batches=len(ground),
                citations=sum(r['proof'] is not None and r['proof']['citation_matched'] for r in ground),
                complete_ranks=sum(r['knowledge']['rank_hits'] for r in ground),
                total_ms=round(elapsed, 6), correct_per_min=round(60000*correct/wall, 6),
                cpu_s_per_correct=round(meta['meter']['cpu_s']/correct, 6) if correct else None,
                totals={k: round(sum(e.get(k, 0) for e in replies), 6)
                        for k in (*TIMINGS, 'preflight_ms', 'queue_ms', 'ms')})


def one_shot(dev, name, prior):
    mode = name.split('_')[1]
    raw, meta = closed(dev, name, 'sessions', [mode])
    original = session_report.audit(dev/name)
    match([original['binary'], original['mode'], original['file']], [SUPERVISOR, mode, meta['archive']])
    records = []
    book = Book()
    for row, observed, old in zip(raw[:-1], original['turns'], prior['turns'], strict=True):
        case, field = row['case'], row['field']
        chat, kb = authorized(case)
        page = address(case, field)
        proof = citation(page, row.get('proof'))
        knowledge = retrieval(case, field, row, live=False)
        match(row['embedding']['request'], knowledge['request'])
        item = row.get('result', row)
        wires = [row['embedding'], *item['events']]
        dispatches = [book.record(r, w, chat if k else kb, QWEN if k else EMBED)
                      for k, (r, w) in enumerate(zip(row['receipts'], wires, strict=True))]
        tools = item['methods'].count('tools/call')
        error = row.get('error')
        if error is None:
            match(row['instruction_sha'], sha(INSTRUCTION.encode()))
            check(proof and row['correct'] is proof['citation_matched'] and tools == 1, 'source proof')
            tool, = item['tools']
            match(tool['facts_sha256'], page.source)
            result = dict(status='matched' if row['correct'] else 'citation_mismatch',
                          delivery=dict(call=digest(tool['call_sha256']), facts=page.source,
                                        **select(tool, ('tool_ms',))),
                          readback_ms=select(row, ('readback_ms',))['readback_ms'])
        else:
            check(row['correct'] is False and proof is None and tools <= 1 and 'result' not in row,
                  'failed turn credited')
            result = dict(status='missing_source' if error == 'missing source' else 'failed',
                          error_digest=sha(error.encode()), delivery=None, readback_ms=None)
        records.append(dict(ordinal=len(records)+1, history=digest(row['history_sha']),
                            first_upstream_ms=observed['first_upstream_ms'], tool_calls=tools, **result,
                            ms=select(row, ('ms',))['ms'], knowledge=knowledge, proof=proof,
                            correct=row['correct'], dispatches=dispatches, same_history=old['history'] == row['history_sha'], same_vector=old['vector'] == knowledge['vector'],
                            same_answer_status=old['correct'] is row['correct']))
    match([len(records), sum(r['correct'] for r in records)], [3, original['correct']])
    return dict(name=name, workers=book.read(original['starts']), records=records, **meta,
                summary=metrics(records, meta, mode, 'sessions'))


def oriented(raw, evidence, old, index, book):
    case, field = raw['case'], raw['field']
    chat, kb = authorized(case)
    match([raw['turn'], raw['issuer'], evidence['case'], evidence['correct']],
          [index, binding(chat), case, raw['correct']])
    match([old['turn'], old['case']], [index, case])
    proof = knowledge = None
    wires = raw['wires']
    if field:
        page = address(case, field)
        proof = citation(page, raw['proof'])
        check(proof is not None and proof['answer'] == raw['answer'] and
              proof['citation_matched'] is raw['correct'], 'missing source')
        lookup = raw['knowledge']
        knowledge = retrieval(case, field, lookup, live=True)
        index_call, = lookup['events']
        match(index_call['request'], knowledge['request'])
        match([w['action'] for w in wires], [True, False])
        trace = [(index_call, kb, EMBED), *((v, chat, QWEN) for v in wires)]
    else:
        match([raw['proof'], raw['knowledge'], [w['action'] for w in wires]], [None, None, [False]])
        trace = [(wires[0], chat, QWEN)]
    legs = [book.record(r, v, who, role) for r, (v, who, role) in
            zip(raw['receipts'], trace, strict=True)]
    values = select(raw, ('first_upstream_ms', 'ms', 'readback_ms'))
    check(0 < values['first_upstream_ms'] <= values['ms'] <= 240000 and
          sum(r['elapsed_ms'] for r in legs)+values['readback_ms'] <= values['ms']+.01, 'deadline')
    histories = [w['turn_messages'] for w in wires]
    match(histories, [w['turn_messages'] for w in old['events']])
    match([e['request'] for e in evidence['notices']], [r['request'] for r in legs])
    check(all(type(n) is int and n > 0 for n in histories), 'invalid length')
    return dict(ordinal=index, transcript_messages=histories, history=digest(raw['history']),
                answer=digest(raw['answer']), correct=raw['correct'], proof=proof, knowledge=knowledge,
                dispatches=legs, **values, same_answer=raw['answer'] == old['answer'],
                same_history=raw['history'] == old['history'],
                same_prompt=[a['budget']['prompt_sha256'] == b['budget']['prompt_sha256']
                             for a, b in zip(wires, old['events'], strict=True)],
                same_vector=None if not field else knowledge['vector'] == old['lookup_vector'])


def retained(dev, name, prior):
    args = LIVE[name]
    raw, meta = closed(dev, name, 'live', args)
    original = live_report.verify(dev/name)
    match([original['complete'], original['pin']['receipts']], [True, meta['archive']])
    book = Book()
    records = [oriented(r, evidence, old, index, book) for index, (r, evidence, old) in
               enumerate(zip(raw[:-1], original['events'], prior['events'], strict=True), 1)]
    calls = sum(x['knowledge'] is not None for x in records)
    check(len(records) == (3 if args[1] == 'memory' else 10) and calls == original['tool_calls']
          and sum(v['correct'] for v in records) == original['correct'], 'coverage')
    match(raw[-1]['footprint']['binary'], SUPERVISOR)
    workers = book.read(raw[-1]['state']['starts'])
    return dict(name=name, workers=workers, records=records, **meta, tools_called=calls,
                summary=metrics(records, meta, args[0], 'live'))


def publish(dev):
    short = fixed('sessions.json', SHORT)
    memory = fixed('live.json', MEMORY)['live-memory']
    grounded = fixed('live_long.json', LONG)['live-ground4']
    runs = [one_shot(dev, name, short[name.removesuffix('_m22')]) for name in COMPLETE]
    for name, prior in zip(LIVE, (memory, grounded), strict=True):
        runs.append(retained(dev, name, prior))
    check(len({a['archive'] for a in runs}) == 4, 'session replay')
    check(len(runs[0]['records']) == len(runs[1]['records']) == 3, 'one-shot coverage')
    matches = []
    for a, b in zip(runs[0]['records'], runs[1]['records'], strict=True):
        matches.append(dict(ordinal=a['ordinal'], history=a['history'] == b['history'],
                            status=a['status'] == b['status'], correct=a['correct'] == b['correct'],
                            retrieval=a['knowledge'] == b['knowledge'],
                            requests=[x['request'] for x in a['dispatches']] ==
                                     [x['request'] for x in b['dispatches']],
                            tools=a['tool_calls'] == b['tool_calls']))
    return dict(schema='ft25-sessions/1', source=M22, supervisor=SUPERVISOR, harness=HARNESS, node=NODE,
                skill=sha(INSTRUCTION.encode()), prior=[SHORT, MEMORY, LONG], trials=runs,
                one_shot_matches=matches, measured_financial_write=None, recorded_adoptions=0)


if __name__ == '__main__':
    print(encode(publish(Path(sys.argv[1]))))
