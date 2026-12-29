"""Real CLI preemption, one-shot page withdrawal and an explicit fresh authorized retry."""
from pathlib import Path
import sys

from driver import Client,binding,scope
from faults import reaped,status
from harness import Gate,inventory
from worker import CLOCK,QWEN,check,decode,encode,sha
from workloads import blind,foreground,DOCS


class Interrupted(Exception):
    pass


class Withdraw(Gate):
    def __init__(self,client,grant):
        self.live=True
        self.grant=grant
        self.client=client
        super().__init__(foreground(DOCS[0]).prompt,source=DOCS[0],front=True,
                         active=lambda:self.live)

    def mcp(self,x,headers):
        response=super().mcp(x,headers)
        if x['method']=='tools/call':
            check(self.delivered and len(self.tools)==1,'unverified tool')
            self.live=False
            check(self.client.command('revoke',scope=self.grant)['ok'],'withdrawal failed')
        return response


def run(root,inputs,path):
    inventory(root)
    packet=decode(Path(inputs).read_bytes())[0]
    start=CLOCK()
    rv=scope(1)
    chat=scope(2,case=2)
    withdrawn=scope(2,case=3,epoch=2)
    retry=scope(1,epoch=2)
    with Path(path).open('x') as f, Client(root,'serial',cache=True) as c:
        def log(**x):
            print(encode(x),file=f,flush=True)
        def invoke(g,grant,lane):
            receipts=[]
            ask=c.ask(grant,lane,QWEN,receipts)
            t=240 if lane=='chat' else (360*10**9+start-CLOCK())//10**9
            check(t>0,'original deadline elapsed')
            limit=CLOCK()+t*10**9
            def bounded(body):
                left=min(240000,(limit-CLOCK())//1_000_000)
                check(left>0,'turn expired')
                return ask(body,left)
            try:
                result=g.run(root,bounded,t)
            except Exception as e:
                log(kind='interrupted',error=str(e),issuer=binding(grant),receipts=receipts,
                    events=g.events,tools=g.tools,methods=g.methods,exchange=g.exchange)
                raise
            check(len(receipts)==len(result['events']) and all(not r['reuse'] and
                  r['scope_digest']==binding(grant) for r in receipts),'authority or cache')
            log(kind=lane,issuer=binding(grant),result=result,receipts=receipts)
            return result
        c.bind(rv,'review')
        c.bind(chat,'chat')
        requested=[]
        def preempt(body):
            requested.append(sha(body.encode()))
            check(len(requested)==1,'multiple blind jobs')
            j=c.submit(rv,'review',body,min(240000,360000-(CLOCK()-start)//1_000_000))
            ws=status(c,j,[QWEN])
            check(c.wait(c.submit(chat,'chat','{}'))['status']=='invalid_request','invalid admission')
            check(c.command('status')['active']==j,'invalid request displaced review')
            response=invoke(foreground(DOCS[0]),chat,'chat')
            check(response['answer'] in ('V-240[R1]','V-240 [R1]') and response['delivered']
                  and len(response['tools'])==response['methods'].count('tools/call')==1
                  and response['tools'][0]['facts_sha256']==sha(DOCS[0].encode()),'witness')
            refused=c.wait(j)
            check(refused['status']=='preempted' and refused['completed_legs']==0
                  and 'legs' not in refused and j not in c.deltas,'review returned')
            reaped(ws)
            log(kind='preempted',review=refused,request=requested[0],issuer=binding(rv),
                stopped=ws,invalid_refused=True)
            raise Interrupted
        g=blind(packet)
        try:
            g.run(root,preempt,360)
            raise ValueError('unexpected review success')
        except Interrupted:
            check(not g.history and not g.answer and not g.events,'review leak')
        for old in (rv,chat):
            check(c.command('revoke',scope=old)['ok'],'stale scope')
        c.bind(withdrawn,'chat')
        cut=Withdraw(c,withdrawn)
        try:
            invoke(cut,withdrawn,'chat')
            raise ValueError('late response')
        except ValueError as exc:
            check(str(exc)=='revoked before delivery' and cut.methods.count('tools/call')==1
                  and not cut.active() and cut.answer is None and not cut.history and not cut.pending
                  and len(cut.events)==len(cut.tools)==1,'revocation')
        stale=c.wait(c.submit(withdrawn,'chat','{}'))
        check(stale['status']=='stale' and 'legs' not in stale,'stale accepted')
        log(kind='withheld',stale=stale,history_erased=True)
        # The host explicitly reissues only the interrupted blind job, before
        # its original deadline. No tool is replayed. Epoch and job ID differ.
        c.bind(retry,'review')
        receipt=invoke(blind(packet),retry,'review')
        check(len(receipt['events'])==1 and receipt['events'][0]['request']==requested[0]
              and not receipt['delivered'] and not receipt['tools'] and not c.inputs,'blind retry')
        check(CLOCK()-start < 360*10**9,'original review deadline')
        check(c.command('revoke',scope=retry)['ok'],'final revoke')
        ws=c.command('status')['workers']
        check(c.command('hold',on=True)['held'],'import hold')
        reaped(ws)
        last=c.command('status')
        check(not last['workers'] and last['active'] is None,'shutdown')
        log(kind='end',status=last,order=c.order,total_ms=(CLOCK()-start)/1e6,footprint=c.footprint())


if __name__=='__main__':
    run(Path(sys.argv[1]),*sys.argv[2:])
