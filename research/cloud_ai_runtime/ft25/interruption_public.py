"""Account for one preempted review, a foreground turn and withdrawal before delivery."""
from pathlib import Path
import sys

from session_public import (HARNESS, M22, NODE, QWEN, SUPERVISOR, binding, check, closed, content,
                            digest, encode, fixed, match, process, scope, select, sha)
from harness import TOOL
from qwen_profiles import METHODS
from workloads import DOCS
import interaction_report

HISTORICAL = '55e6ce68811bb2703eae9d115976391afa2ca5edb269628c5b0c29ad90d96c8d'
TRIAL = 'interaction_m22'
PARTS = ('foreground', 'interrupted', 'retry')
JOBS = ((3, 4), (5,), (7,))


def part(data, before, name, jobs, owner, worker):
    review = name == 'retry'
    cut = name == 'interrupted'
    stamp = binding(owner)
    match(data['issuer'], stamp)
    match(data['methods'], METHODS+([] if review else ['tools/call']))
    match(len(data['tools']), 0 if review else 1)
    executions = []
    for tool in data['tools']:
        match([tool['name'], tool['facts_sha256']], [TOOL, sha(DOCS[0].encode())])
        executions.append(dict(call=digest(tool['call_sha256']), facts=tool['facts_sha256'],
                               delivered_to_cli=not cut, **select(tool, ('tool_ms',))))
    events = []
    for job, leg, wire, previous in zip(jobs, data['dispatched'], data['native'], before['native'],
                                        strict=True):
        match([leg['id'], leg['status'], leg['generation'], leg['epoch'], leg['scope_digest'],
               leg['input_digest'], leg['request'], leg['response'], leg['ms'], leg['rust_dispatch'],
               leg['reuse'], wire['pid'], wire['withdrawn']],
              [job, 'ok', 2, owner['epoch'], stamp, wire['request'], wire['request'], wire['response'],
               wire['ms'], True, False, worker['pid'], False])
        charge = select(leg, ('queue_ms', 'elapsed_ms', 'ms'))
        setup = select(wire, ('peak_kib', 'preflight_ms'))
        check(charge['queue_ms']+charge['ms']+setup['preflight_ms'] <= charge['elapsed_ms']+.002,
              'clock')
        events.append(dict(job=job, generation=2, request=digest(leg['request']),
                           response=digest(leg['response']), comparison=digest(wire['comparison']),
                           prior_request=leg['request'] == previous['request'],
                           prior_comparison=wire['comparison'] == previous['comparison'],
                           **charge, **setup, **content(wire, 16384 if review else 32768)))
    if cut:
        match([data['answer'], data['elapsed_ms'], data['first_upstream_ms']], [None, None, None])
    else:
        digest(data['answer'])
        phase = select(data, ('elapsed_ms', 'first_upstream_ms'))
        check(0 < phase['first_upstream_ms'] <= phase['elapsed_ms'] <= (360000 if review else 240000),
              'turn timing')
    return dict(bound_to=stamp, tools=executions, events=events, answer=data['answer'],
                prior_answer_match=data['answer'] == before['answer'] if not cut else None,
                elapsed_ms=data['elapsed_ms'], first_upstream_ms=data['first_upstream_ms'])


def verify(data, prior, worker):
    stop, withheld = data['preemption'], data['withdrawal']
    refused, stopped = stop['review'], stop['stopped']
    match([stop['invalid_refused'], refused['id'], refused['status'], refused['completed_legs'],
           stop['issuer'], len(stopped), stopped[0]['generation'], stopped[0]['role']],
          [True, 1, 'preempted', 0, binding(scope(1)), 1, 1, QWEN])
    check('legs' not in refused and stopped[0]['pid'] != worker['pid'], 'stopped worker reused')
    match(withheld['stale'], dict(status='stale', id=6))
    match(withheld['history_erased'], True)
    check(data['adopted'] is False and type(data['retry_correct']) is bool, 'authority')
    end = data['summary']
    match([end['order'], end['status']['held'], end['status']['workers'], end['status']['active'],
           end['status']['starts']], [[2, 1, 3, 4, 5, 6, 7], True, [], None, 2])
    total = select(end, ('total_ms',))['total_ms']
    check(0 < total < 360000, 'deadline reset')
    leases = [scope(2, case=2), scope(2, case=3, epoch=2), scope(1, epoch=2)]
    stages = {name: part(data[name], prior[name], name, jobs, owner, worker)
              for name, jobs, owner in zip(PARTS, JOBS, leases, strict=True)}
    retry = stages['retry']
    match(stop['request'], retry['events'][0]['request'])
    check(retry['bound_to'] != stop['issuer'] and
          sum(x['elapsed_ms'] or 0 for x in stages.values()) <= total, 'retry or clock')
    return dict(**stages, worker=process(worker), starts=2, stopped=1, issued=7, invalid_refused=True,
                preempted=dict(job=1, request=digest(stop['request']), **select(refused, ('elapsed_ms',))),
                retry_correct=data['retry_correct'], history_erased=True, stale=1,
                total_ms=total, remaining_ms=round(360000-total, 6))


def publish(dev):
    before = fixed('interaction.json', HISTORICAL)
    raw, meta = closed(dev, TRIAL, 'interaction', [])
    observed = interaction_report.interaction(dev, TRIAL)
    worker, = observed['workers'].values()
    match(observed['pin']['receipts'], meta['archive'])
    match(raw[-1]['footprint']['binary'], SUPERVISOR)
    match(raw[2]['error'], 'revoked before delivery')
    check(raw[0]['result']['delivered'] is True and not raw[4]['result']['delivered']
          and raw[0]['result']['answer'].replace(' ', '') == 'V-240[R1]', 'terminal')
    return dict(schema='ft25-interruption/1', revision=M22, source=HISTORICAL, node=NODE,
                harness=HARNESS, **meta, observation=verify(observed, before, worker),
                measured_financial_write=None, recorded_adoptions=0)


if __name__ == '__main__':
    print(encode(publish(Path(sys.argv[1]))))
