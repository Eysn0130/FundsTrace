"""Synthetic 2+1 chain through an unchanged blind CLI and a separate witness CLI."""
from contextlib import closing, ExitStack
from pathlib import Path
import sys
from driver import Client,scope
from harness import Gate,inventory
from readback import Evidence
from score import gate
from worker import CLOCK,FIRST,QWEN,Server,check,choice,decode,encode,sha
from workloads import blind


def investigation(packet,first,blind_answer,witness=False):
    src=decode(packet)
    q=src['questions']['choice']
    check(blind_answer in q['criteria'] and set(first)==set(FIRST),'unbound review')
    # Only a completed blind pass may unlock this separate read-only stage.
    prompt=('Investigate a synthetic reference query. Call read_source_witness exactly once '
            'for page R1 to check every original row. '+q['instructions']+
            ' Respond only with JSON containing choice (one of the options), confidence '
            '(a number from 0 to 1), and citation (the string R1).\n'+
            encode(dict(options=q['criteria'],first=first,blind=blind_answer)))
    source=src['state']
    if witness:
        # This independent diagnostic asks for a synthetic page receipt as
        # well as the classification. It cannot replace the original trace.
        prefix=('Read page R1 using read_source_witness now. What is its receipt code? '
                'Only this tool has the original target, rows and receipt. '
                'After reading the page, check the competing suggestions against every row. '
                +q['instructions']+' Return JSON with choice, numeric confidence between 0 and 1, '
                'citation equal to R1, and receipt copied from the page.\n')
        prompt=prefix+encode(dict(options=q['criteria'],first=first,blind=blind_answer))
        source=encode(dict(receipt=stamp(source),original=decode(source)))
    final_schema=None
    if witness=='budget':
        fields=dict(choice=dict(type='string',enum=list(q['criteria'])),
                    confidence=dict(type='number',minimum=0,maximum=1),
                    citation=dict(type='string',enum=['R1']),receipt=dict(type='string'))
        final_schema=dict(type='object',properties=fields,required=list(fields),additionalProperties=False)
    return Gate(prompt,source=source,final_schema=final_schema)


def stamp(source):
    return 'R-'+sha(('synthetic original '+source).encode())[:8].upper()


def parse(text,options,receipt=None):
    x=decode(text)
    if receipt is not None:
        check(x.pop('receipt',None)==receipt,'wrong page receipt')
    check(set(x)=={'choice','confidence','citation'} and x['choice'] in options
          and type(x['confidence']) in (float,int) and 0<=x['confidence']<=1
          and x['citation']=='R1','investigation format')
    return x


def run(root,inputs,output,mode,index=2,witness=False):
    inventory(root)
    packet=decode(Path(inputs).read_bytes())[index]
    src=decode(packet)
    options=src['questions']['choice']['criteria']
    check(mode in ('direct','serial','paired') and witness in (False,'witness','budget'),'mode')
    with Path(output).open('x') as f, closing(Evidence()) as ledger, ExitStack() as stack:
        def log(**data):
            print(encode(data),file=f,flush=True)
        def left(start,seconds):
            n=seconds-(CLOCK()-start)/1e9
            check(n>0,'chain timeout')
            return n
        start=CLOCK()
        s=scope(81,case=index//2+1)
        ledger.bind(s,src['state'])
        request=sha(packet.encode())
        c=stack.enter_context(Client(root,mode)) if mode!='direct' else None
        if c:
            c.bind(s,'pair')
            pair=c.invoke(s,'pair',packet)
            legs=pair.pop('legs')
            log(pair=pair)
        else:
            with ExitStack() as servers:
                ready={role:servers.enter_context(closing(Server(root,role))) for role in FIRST}
                legs={role:dict(worker=w.info,result=w.ask(packet,left(start,180)))
                      for role,w in ready.items()}
        first={}
        replies=[]
        for role in FIRST:
            w=legs[role]['worker']
            r=legs[role]['result']
            check(w['role']==role and r['pid']==w['pid'] and r['request']==request
                  and r['response']==sha(r['raw'].encode()),'leg identity')
            first[role]=choice(role,packet,r['raw'])
            replies.append(r['response'])
        reason=gate(*(first[r] for r in FIRST))
        log(reason=reason,legs=legs)
        check(reason in ('disagree','weak','weak_abstain'),'not eligible')
        rv=scope(82,case=s['case'])
        if c:
            c.bind(rv,'review')
        else:
            q=stack.enter_context(closing(Server(root,QWEN)))
            log(ready=q.info)
        def execute(kind,g):
            events=[]
            t0=CLOCK()
            seconds=min(360,int(left(start,1800)))
            call=c.ask(rv,'review',QWEN,events) if c else None
            def ask(body):
                timeout=min(left(t0,seconds),left(start,1800),180 if g.delivered else 240)
                return call(body,int(timeout*1000)) if call else q.ask(body,timeout,True)
            try:
                result=g.run(root,ask,seconds)
                log(stage=kind,result=result,receipts=events)
                replies.extend(e['response'] for e in result['events'])
                return result
            except Exception as e:
                log(stage=kind,error=str(e),receipts=events,events=g.events,methods=g.methods)
                raise
        isolated=execute('blind',blind(packet))
        a=decode(isolated['answer'])
        check(not isolated['delivered'] and len(isolated['events'])==1 and set(a)=={'choice'}
              and a['choice'] in options,'blind answer')
        g=investigation(packet,first,a['choice'],witness)
        review=execute('investigation',g)
        check(review['delivered'] and len(review['events'])==2 and len(review['tools'])==1
              and review['tools'][0]['facts_sha256']==sha(g.source.encode()),'citation delivery')
        if witness:
            check(decode(g.source)['original']==decode(src['state']),'altered original')
        answer=parse(review['answer'],options,stamp(src['state']) if witness else None)
        left(start,1800)
        # The two model stages cannot write decisions. A fresh readback records
        # a non-adopting synthetic receipt under the original active scope.
        receipt=ledger.record(s,packet,answer['choice'],request,replies)
        log(receipt=receipt,elapsed_ms=(CLOCK()-start)/1e6,answer=answer,
            blind_consistent=receipt['proof']['exact']==a['choice'])
        if c:
            for sc in (s,rv):
                check(c.command('revoke',scope=sc)['ok'],'revoke')
            log(status=c.command('status'),footprint=c.footprint())


if __name__=='__main__':
    run(Path(sys.argv[1]),*sys.argv[2:5],int(sys.argv[5]) if len(sys.argv)>5 else 2,sys.argv[6] if len(sys.argv)>6 else False)
