"""Summarize all synthetic investigation attempts without hiding rejected tools."""
from pathlib import Path
import json
import sys
from flow import parse,stamp
from readback import reconcile
from worker import FIRST,check,choice,decode,encode,sha


def summarize(root):
    output={}
    packet=decode((root/'input').read_bytes())[2]
    src=decode(packet)
    for test in ['flow','witness','budget']:
        for mode in ['direct','serial']:
            key=test+'_'+mode
            path=root/key
            data=path.read_bytes()
            rows=list(map(decode,data.splitlines()))
            first=next(x for x in rows if 'legs' in x)
            inv=next(x for x in rows if x.get('stage')=='investigation')
            blind=next(x['result'] for x in rows if x.get('stage')=='blind')
            check(not blind['delivered'] and len(blind['events'])==1 and
                  'tools/call' not in blind['methods'] and first['reason']=='disagree','blind isolation')
            r=inv.get('result',inv)
            check(r['methods'].count('tools/call')<=1,'unauthorized tool')
            record=dict(sha256=sha(data),reason=first['reason'],first={},
                blind=dict(answer=decode(blind['answer'])['choice'],request=blind['events'][0]['request'],
                           tokens=blind['events'][0]['usage'],ms=blind['ms']),
                investigation=dict(error=r.get('error'),methods=r['methods'],
                    events=[{k:v for k,v in o.items() if k in ('comparison','request','usage','budget',
                             'response','ms','timings','first_ms','withdrawn')} for o in r['events']]),
                adopted=False,unresolved=True)
            for role in FIRST:
                leg=first['legs'][role]
                result=leg['result']
                check(result['request']==sha(packet.encode()) and result['response']==sha(result['raw'].encode()),
                      'pair provenance')
                native=choice(role,packet,result['raw'])
                record['first'][role]=dict(response=result['response'],ms=result['ms'],confidence=native['confidence'])
            if mode=='serial':
                check(next(x['pair'] for x in rows if 'pair' in x)['rust_dispatch'],'actual Rust required')
                for stage in (inv,next(x for x in rows if x.get('stage')=='blind')):
                    check(len(stage['receipts'])==len(stage.get('result',stage)['events']) and
                          all(v['rust_dispatch'] for v in stage['receipts']),'missing receipt')
                control=output[test+'_direct']
                check(all(control['first'][k]['response']==record['first'][k]['response'] for k in FIRST)
                      and control['blind']['request']==record['blind']['request'],'changed chain')
                old=control['investigation']['events']
                record['all_request_digests_equal']=[a['request'] for a in old]==[a['request'] for a in r['events']]
                record['equal_after_id_mapping']=[a['comparison'] for a in old]==[a['comparison'] for a in r['events']]
            done=next((x for x in rows if 'receipt' in x),None)
            if done is None:
                check('error' in r,'incomplete attempt')
            else:
                receipt=done['receipt']
                check(test=='budget' and len(r['events'])==2 and r['events'][1]['withdrawn']
                      and r['delivered'] and len(r['tools'])==1,'missing final turn guard')
                check(receipt['proof']==reconcile(src['state']),'changed source')
                check(parse(r['answer'],src['questions']['choice']['criteria'],
                            stamp(src['state']))==done['answer'],'terminal integrity')
                record['verified']=dict(consistent=receipt['consistent'],readback_ms=receipt['readback_ms'],
                    elapsed_ms=done['elapsed_ms'],original_sha256=receipt['proof']['source_sha'],
                    receipt_sha256=sha(encode(receipt).encode()),first_upstream_ms=r['first_upstream_ms'],
                    tool_ms=r['tools'][0]['tool_ms'],answer=done['answer']['choice'],
                    confidence=done['answer']['confidence'],blind_consistent=done['blind_consistent'])
            output[key]=record
    return output


if __name__=='__main__':
    print(json.dumps(summarize(Path(sys.argv[1])),indent=2,allow_nan=False))
