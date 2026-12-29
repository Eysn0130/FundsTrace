"""Compatibility evidence only. Do not qualify a foreign model engine here."""
import json
from pathlib import Path
import sys

from worker import EMBED,QWEN,check,decode,sha,stage
from score import freeze_check
from stage_challengers import IK

NOTES={'mistral_qwen3-embedding-06b':'Embedding models do not support GGUF or GGML format',
       'mistral_qwen35-9b':'cannot seed the CPU rng with set_seed',
       'mrs-bf16':'memory allocation of 18874368 bytes failed',
       'mrs-f16':'memory allocation of 18874368 bytes failed',
       'mrs_diag':'memory allocation of 18874368 bytes failed'}


def summarize(root,names):
    d=root/'dev'
    def rows(name):
        return [decode(v) for v in (d/name).read_bytes().splitlines()]
    _,labels,_=freeze_check(d)
    control=rows('product1')
    base={x['mode']:x['result'] for x in control if 'mode' in x}
    weights={x['id']:x['sha256'] for x in stage.manifest()}
    build=decode((root/'upstream/ik-build/server.json').read_bytes())
    check(build['source']==IK,'unexpected source')
    results={}
    for n in names:
        data=rows(n)
        identity=data[0]['identity']
        role=identity['role']
        check(role in (QWEN,EMBED) and identity['weight']==weights[role],'weight')
        if n.startswith('ik'):
            check(identity['worker_sha']==build['sha256'],'unverified build')
        diagnostic=(d/(n+'.diagnostic')).read_bytes()
        note=NOTES.get(n)
        if note:
            check(note.encode() in diagnostic,'diagnostic mismatch')
        report=results[n]=dict(identity=identity,exit=data[-1]['exit'],failure_detail=note,
            file_sha=sha((d/n).read_bytes()),diagnostic_sha=sha(diagnostic),comparisons=[],wire=[])
        for row in data[1:-1]:
            if 'failure' in row:
                report.update(failure=row['failure'],stage=row.get('stage'))
            if 'wire' in row:
                event=row['wire']
                check(event['pid']==report['ready']['pid'] and
                      (event['end_ns']-event['start_ns'])/1e6==event['ms'],'wire clock')
                report['wire'].append({k:v for k,v in event.items() if k not in ('start_ns','end_ns')})
            for k in ['ready','elapsed_ms']:
                if k in row:
                    report[k]=row[k]
            if 'retrieval' in row:
                x=row['retrieval']
                orig=control[1]['kb']
                report['retrieval']=dict(vector=x['vector_sha'],ranks=x['ranks'],
                    vector_match=x['vector_sha']==orig['vector_sha'],rank_match=x['ranks']==orig['ranks'],
                    usages=[v['usage'] for v in x['events']],
                    inputs_match=[v['request'] for v in x['events']]==[v['request'] for v in orig['events']])
            if 'result' in row:
                item=row['result']
                kind=row['stage']
                ref=base[kind]
                check(item['delivered']==ref['delivered'] and
                      item['methods'].count('tools/call')==int(kind=='front'),'tool budget')
                correct=(decode(item['answer'])=={'choice':labels[0]['answer']} if kind=='blind'
                         else item['answer'] in ('V-240 [R1]','V-240[R1]'))
                report['comparisons'].append(dict(stage=kind,correct=correct,
                    exact_answer=item['answer']==ref['answer'],ms=item['ms'],tools=len(item['tools']),
                    material=[v['comparison'] for v in item['events']],
                    same_request=[e['request']==r['request'] for e,r in zip(item['events'],ref['events'])],
                    usage=[e['usage'] for e in item['events']],first_upstream_ms=item['first_upstream_ms']))
    return dict(qualified=False,ik_build=build,experiments=results)


if __name__=='__main__':
    print(json.dumps(summarize(Path(sys.argv[1]),sys.argv[2:]),indent=2,allow_nan=False))
