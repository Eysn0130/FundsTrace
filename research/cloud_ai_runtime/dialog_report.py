"""Check entire conversations and expose both native and pipe timing."""
from pathlib import Path
import json
import sys
from checked import result

from score import dist
from worker import check,decode,sha


def report(root,names):
    out={}
    for n,name in enumerate(names):
        data,pin=result(root/name,'dialogue')
        rows=list(map(decode,data.splitlines()))
        bottom=rows.pop()
        check(bottom['footprint']['starts']==1 and bottom['runtime']['samples']>0,'unexpected lifecycle')
        if n==0:
            ref=rows
        check(len(rows)==len(ref),'incomplete dialogue')
        for a,b in zip(ref,rows):
            check(b['status']=='ok' and a['job']==b['job'],'turn mismatch')
            for field in ['user_body','turns','epoch','session','case','budget']:
                check(a[field]==b[field],'changed '+field)
            check(a['worker']['weight']==b['worker']['weight'] and
                  a['worker']['params']==b['worker']['params'],'profile mismatch')
            u=b['usage']
            t=b['timings']
            check(u['prompt_tokens']==b['budget']['rendered']==t['cache_n']+t['prompt_n']
                  and u['prompt_tokens_details']['cached_tokens']==t['cache_n']
                  and u['completion_tokens']==t['predicted_n'],'token counts')
            check(b['reuse'] or t['cache_n']==0,'unapproved reuse')
        times=[r['host_ms'] for r in rows]
        eligible=rows[1:-3]
        correct=sum(r['correct'] for r in rows)
        out[name]=dict(sha256=sha(data),pin=pin,host_first_ms=dist(r['host_first_ms'] for r in rows),
            host_ms=dist(times),continuations=len(eligible),
            continuation_first_ms=dist(r['host_first_ms'] for r in eligible),
            continuation_host_ms=dist(r['host_ms'] for r in eligible),sum_host_ms=round(sum(times),2),turns=len(rows),
            correct=correct,correct_chat_turns_per_service_minute=round(60000*correct/sum(times),3),
            answer_diff=[r['job'] for r,b in zip(rows,ref) if r['answer_sha']!=b['answer_sha']],
            cached_tokens=sum(r['timings']['cache_n'] for r in rows),worker=rows[0]['worker'],
            runtime=bottom['runtime'],events=[{k:v for k,v in x.items() if k!='worker'} for x in rows])
    return out


if __name__=='__main__':
    print(json.dumps(report(Path(sys.argv[1]),sys.argv[2:]),indent=2,allow_nan=False))
