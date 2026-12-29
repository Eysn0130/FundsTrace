"""Audit the isolated CLI process, session continuity and source-only receipts."""
import json
from pathlib import Path
import sys
from checked import result
from citation import Page,digest
from driver import binding,scope
from live import CODES,plan,reference
from score import dist,SERVER
from sessions import BOOKS
from worker import QWEN,EMBED,check,decode,encode,sha,stage


def verify(path):
    complete=(path/'pin').exists()
    if complete:
        data,pin=result(path,'live')
        mode,kind,rounds=pin['args']
    else:
        data=(path/'receipts').read_bytes()
        pin=None
        meter=decode((path/'meter').read_bytes())
        check(meter['exit']!=0,'unfinished')
    rows=list(map(decode,data.splitlines()))
    last=rows.pop()
    check(last['ok']==complete,'status')
    if not complete:
        return dict(complete=False,planned=last['plan'],stopped=last['stopped'],error=last['error'],
                    methods=last['methods'],attempted_file=sha(data),meter=meter,footprint=last['footprint'],
                    completed=[dict(turn=x['turn'],correct=x['correct'],ms=x['ms'])
                               for x in rows if 'turn' in x],credited=0)
    tasks=plan(int(rounds),kind)
    check(len(tasks)==len(rows)==last['plan'] and not last['state']['workers']
          and last['footprint']['mode']==mode and pin['code']['ft-lab']==last['footprint']['binary'],
          'CLI lifecycle')
    models={v['id']:v['sha256'] for v in stage.manifest()}
    workers={}
    history={i:digest(encode([])) for i in CODES}
    seq={i:0 for i in CODES}
    timeline=[]
    calls=correct=sourced=rank_hits=0
    for turn,((case,prompt,field),row) in enumerate(zip(tasks,rows),1):
        check((turn,case,field)==(row['turn'],row['case'],row['field']) and digest(prompt)==row['prompt'],
              'task order')
        chat=scope(case,case=case,edition=case,canvas=case)
        kb=scope(100+case,case=case,edition=case,canvas=case)
        check(row['issuer']==binding(chat) and history[case]==row['previous'] and
              seq[case]==row['start'] and row['start']<row['seq'],'foreign transcript')
        history[case],seq[case]=row['history'],row['seq']
        q=row['wires']
        check(row['answer']==q[-1]['content_sha'] and 0<row['first_upstream_ms']<=row['ms']<=240000,'clock')
        for event in q:
            u=event['usage']
            check(event['budget']['rendered']==u['prompt_tokens'] and
                  event['budget']['window']==32768 and u['prompt_tokens_details']['cached_tokens']==0,'budget')
        if field:
            page=Page.read(chat,kb,BOOKS[case],field)
            proof=row['proof']
            ok=row['answer'] in {digest(page.value+suffix) for suffix in ('[R1]',' [R1]')}
            check(proof==dict(verified=ok,archive_sha=page.archive,page_sha=page.source,
                source_range=[page.start,page.end],chat=page.chat,lookup=page.lookup,field=field,
                answer_sha=row['answer']),'original page')
            check([x['action'] for x in q]==[True,False] and q[1]['turn_messages']==q[0]['turn_messages']+2,
                  'tool count')
            index=row['knowledge']
            check(index['ranks'][0][0]==0 and len(index['events'])==1,'wrong source')
            rank_hits+=sum(v[0]==i for i,v in enumerate(index['ranks']))
            nodes=[(kb,EMBED,index['events'][0]),(chat,QWEN,q[0]),(chat,QWEN,q[1])]
            calls+=1
            sourced+=int(ok)
        else:
            ok=row['answer']==digest(reference(case) if kind=='grounded' else CODES[case])
            check(not row['knowledge'] and not row['proof'] and len(q)==1 and not q[0]['action'],'extra service')
            nodes=[(chat,QWEN,q[0])]
        check(len(nodes)==len(row['receipts']) and ok==row['correct'],'denominator')
        for (grant,role,event),r in zip(nodes,row['receipts']):
            w=r['worker']
            check(r['rust_dispatch'] and not r['reuse'] and r['scope_digest']==binding(grant)
                  and r['request']==event['request']==r['input_digest'] and r['response']==event['response']
                  and w['role']==role and w['server']==SERVER and w['weight']==models[role] and
                  w['pid']==event['pid'] and workers.setdefault(r['generation'],w)==w,'worker identity')
        correct+=int(ok)
        timeline.append(dict(turn=turn,case=case,session_start=row['start'],session_end=row['seq'],
            history=row['history'],answer=row['answer'],proof=row['proof'],correct=ok,
            lookup_vector=row['knowledge']['vector_sha'] if field else None,
            first_upstream_ms=row['first_upstream_ms'],ms=row['ms'],readback_ms=row['readback_ms'],
            notices=[{k:r[k] for k in ('generation','scope_digest','queue_ms','elapsed_ms','request',
                       'response','ms')} for r in row['receipts']],
            events=[{k:e[k] for k in ('native','turn_messages','action','budget','usage','first_ms',
                     'timings','preflight_ms') if k in e} for e in q]))
    check(calls==last['methods'].count('tools/call') and last['state']['starts']==len(workers),
          'session reconciliation')
    return dict(complete=True,pin=pin,turns=len(rows),correct=correct,tool_calls=calls,grounded=sourced,
        rank_hits=rank_hits,workers=workers,session_ends=seq,life_ms=last['life_ms'],
        first_upstream_ms=dist(r['first_upstream_ms'] for r in rows),turn_ms=dist(r['ms'] for r in rows),
        correct_per_min=round(60000*correct/pin['meter']['arm_wall_ms'],4),events=timeline)


if __name__=='__main__':
    print(json.dumps({name:verify(Path(sys.argv[1])/name) for name in sys.argv[2:]},indent=2,allow_nan=False))
