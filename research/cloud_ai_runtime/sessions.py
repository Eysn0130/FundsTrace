"""Synthetic host-managed DSH histories. Every CLI invocation is a fresh process."""
from pathlib import Path
import subprocess
import sys

from citation import Page
from driver import Client,scope
from harness import Gate,box
from worker import CLOCK,EMBED,QWEN,check,decode,encode,sha
from workloads import DOCS,QUERIES,retrieve

INSTRUCTION='Read the original page R1 with read_source_witness once. Include [R1] after its code.'
BOOKS={1:['R1: Violet archive. Basalt shipment reference V-240. Packing slip V-385.',*DOCS[1:]],
       2:['R1: Bronze archive. Basalt shipment reference P-617. Packing slip P-354.',*DOCS[1:]]}


def skill(root):
    args=box(root)
    path=Path(__file__).resolve().with_name('skill_probe.mjs')
    cmd=args[:args.index('--chdir')]+['--ro-bind',path,'/probe.mjs','--chdir','/tmp','/bin/node','/probe.mjs']
    r=subprocess.run(cmd,env={},capture_output=True,timeout=20)
    check(r.returncode==0 and not r.stderr,'skill runtime')
    value=decode(r.stdout)
    check(value==dict(name='verify-synthetic-archive',content=INSTRUCTION,disposed=True),'skill receipt')
    return value['content']


def transcript(case,n=9):
    out=[]
    for i in range(n):
        shelf=f'{case*200+i}'
        out.append(dict(user=f'Card {shelf} records sample group {i+1}. What is its identifier?',
                        assistant=f'Card {shelf}.'))
    return out


def conversation(root,path,mode):
    check(mode in ['serial','resident'],'mode')
    instruction=skill(root)
    with Path(path).open('x') as f, Client(root,mode) as c:
        def log(**x):
            print(encode(x),file=f,flush=True)
        chats={}
        histories={}
        for case in BOOKS:
            histories[case]=transcript(case)
            chat=scope(case,case=case,canvas=case,edition=case)
            kb=scope(100+case,case=case,canvas=case,edition=case)
            c.bind(chat,'chat')
            c.bind(kb,'lookup')
            chats[case]=(chat,kb)
        for i,(case,field,truth) in enumerate([(1,'shipment reference','V-240'),
                (2,'shipment reference','P-617'),(1,'packing slip','V-385')]):
            begin=CLOCK()
            chat,kb=chats[case]
            receipts=[]
            docs=BOOKS[case]
            page=Page.read(chat,kb,docs,field)
            check(page.value==truth,'source differs from task card')
            question=f'What is the basalt {field} code in this archive?'
            evidence=retrieve(c.ask(kb,'lookup',EMBED,receipts),6,docs,[question,*QUERIES[1:]])
            check(evidence['ranks'][0][0]==0,'wrong retrieved page')
            original=docs[evidence['ranks'][0][0]]
            material=encode(histories[case])
            prompt=('Earlier turns for this archive only.\n'+material+'\nCurrent question. '+
                    question+' '+instruction+' Reply only with the code followed by [R1].')
            check(('P-617' if case==1 else 'V-240') not in prompt,'foreign transcript')
            live={'chat':chat.copy(),'kb':kb.copy()}
            def authorized(live=live,case=case,chat=chat,kb=kb):
                return live.get('chat')==chat and live.get('kb')==kb and kb['edition']==chat['edition']==case
            g=Gate(prompt,source=original,front=True,active=authorized)
            invoke=c.ask(chat,'chat',QWEN,receipts)
            def ask(body):
                ms=240000-int((CLOCK()-begin)/1e6)
                check(ms>0 and authorized(),'chat deadline')
                return invoke(body,ms)
            ready=CLOCK()
            result=None
            try:
                result=g.run(root,ask,max(1,int(240-(CLOCK()-begin)/1e9)))
                t=CLOCK()
                check(authorized() and len(result['tools'])==1 and result['delivered'] and
                      len(result['events'])==2 and
                      result['tools'][0]['facts_sha256']==sha(BOOKS[kb['edition']][0].encode()),'source binding')
                answer=result['answer']
                check(('P-617' if case==1 else 'V-240') not in answer,'cross-case content')
                proof=page.verify(live['chat'],live['kb'],BOOKS[case],result['tools'][0],answer)
                ok=proof['verified']
                if ok:
                    histories[case].append(dict(user=question,assistant=answer))
                log(i=i,case=case,field=field,correct=ok,ms=(CLOCK()-begin)/1e6,readback_ms=(CLOCK()-t)/1e6,
                    before_cli_ms=(ready-begin)/1e6,
                    history_sha=sha(material.encode()),history_turns=len(decode(material)),
                    instruction_sha=sha(instruction.encode()),vector_sha=evidence['vector_sha'],
                    ranks=evidence['ranks'],embedding=evidence['events'][0],proof=proof,
                    result=result,receipts=receipts)
            except Exception as exc:
                log(i=i,case=case,field=field,correct=False,vector_sha=evidence['vector_sha'],
                    ranks=evidence['ranks'],embedding=evidence['events'][0],history_sha=sha(material.encode()),
                    before_cli_ms=(ready-begin)/1e6,ms=(CLOCK()-begin)/1e6,
                    error=str(exc),events=g.events,methods=g.methods,receipts=receipts)
            finally:
                live.clear()
                check(not g.active(),'stale tool grant')
        for chat,kb in chats.values():
            for s in (chat,kb):
                check(c.command('revoke',scope=s)['ok'],'withdrawal')
        state=c.command('status')
        c.command('hold',on=True)
        check(not c.command('status')['workers'],'hold')
        log(status=state,footprint=c.footprint())


if __name__=='__main__':
    conversation(Path(sys.argv[1]),*sys.argv[2:])
