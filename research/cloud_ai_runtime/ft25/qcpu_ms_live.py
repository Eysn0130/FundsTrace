"""V10.1 trusted host. The sole launch change is a whole-millisecond CLI allowance."""
from contextlib import closing
import os
from pathlib import Path
import select
import socket
import subprocess
import sys

from harness import box
from qcpu_clock import whole
import qcpu_live as previous
from qcpu_live import (CLOCK, FIRST, FIRST_SCOPE, NS, Evidence, blind, check, closing_group,
                       decode, encode, hashed, investigation, inventory, judges, limits,
                       parse, plan, reason, stamp, until)


# Compared with harness.Gate.run by qcpu_ms_box before launch.
def run_cli(self,root,ask,seconds,ms):
    check(self.active(),'withdrawn before CLI launch')
    cmd=box(root)
    start=CLOCK()
    proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,env={})
    try:
        def send(obj):
            proc.stdin.write(encode(obj).encode()+b'\n')
            proc.stdin.flush()
        send(dict(prompt=self.prompt,front=self.front,ms=ms))
        while True:
            left=seconds-(CLOCK()-start)/1e9
            check(left>0 and self.active() and select.select([proc.stdout],[],[],left)[0],'CLI timeout')
            line=proc.stdout.readline(20<<20)
            check(line,'CLI EOF')
            msg=decode(line)
            if 'exit' in msg:
                check(msg['exit']==0 and proc.wait(timeout=5)==0,'CLI failed')
                check(self.active() and self.answer and self.answer==msg['answer'],'terminal mismatch')
                check((0 if not self.delivered else 1)==len(self.tools),'tool count')
                return dict(answer=self.answer,ms=(CLOCK()-start)/1e6,events=self.events,
                            tools=self.tools,exchange=self.exchange,first_upstream_ms=(self.first_ns-start)/1e6 if self.first_ns else None,
                            methods=self.methods,delivered=self.delivered)
            start_request=CLOCK()
            if msg['path']=='/mcp':
                status,body=self.mcp(decode(msg['body']),msg['versions'])
                mime='application/json'
            else:
                check(msg['path']=='/v1/chat/completions','unknown route')
                status,body,mime=200,self.chat(msg['body'],ask),'text/event-stream'
            check(self.active(),'revoked before delivery')
            check((CLOCK()-start)/1e9 < seconds,'CLI deadline')
            send(dict(status=status,mime=mime,body=body))
            self.exchange.append(dict(path=msg['path'],elapsed_ms=(CLOCK()-start_request)/1e6))
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdin.close()
        proc.stdout.close()
        if not self.active():
            self.answer=None
            self.history.clear()
            self.pending=None


class Review(previous.Review):
    def stage(self,name,gate):
        record = dict(stage=name)
        self.trace['stages'].append(record)
        start = CLOCK()
        end = min(self.limit,start+360*NS)
        record['origin'] = start
        gate.active = lambda: self.active() and CLOCK()<end
        try:
            with until(end):
                control = self.send('stage','ready_stage',prompt=gate.prompt,start_ns=start)
                check(control['until']==end,'clock')
                at=CLOCK()
                ms=whole(end-at)
                record.update(launch_ns=at,launch_ms=ms)
                answer=run_cli(gate,self.root,lambda body:self.ask(gate,end,body),(end-at)/NS,ms)
                record.update(result=answer,serialized=CLOCK())
                self.send('returned','serialized',answer=hashed(answer['answer']))
                record['received']=CLOCK()
                return answer
        finally:
            if 'received' not in record:
                record['partial'] = dict(events=gate.events,tools=gate.tools,methods=gate.methods,
                                         delivered=gate.delivered,exchange=gate.exchange)


# Identical to qcpu_live.run and main. Bind Review locally without
# modifying the original host, even in memory.
def run(root,data,trace):
    packet,profile = data['packet'],data['profile']
    source = decode(packet)['state']
    options = decode(packet)['questions']['choice']['criteria']
    check(hashed(packet)==plan.PACKET and hashed(source)==plan.SOURCE and profile in plan.PARAMS,'pair')
    trace.update(profile=profile,origin=CLOCK(),native=[],stages=[],at='prepare')
    outer=trace['origin']+1800*NS
    with until(trace['origin']+180*NS):
        inventory(root)
    with closing(Evidence()) as ledger:
        ledger.bind(FIRST_SCOPE,source)
        try:
            trace.update(at='first',prepared=CLOCK())
            votes=judges(root,packet,trace)
            replies=[trace['first']['model']['legs'][role]['result']['response'] for role in FIRST]
            with Review(root,trace,data['binary']) as c:
                trace.update(at='admit',controller=CLOCK())
                with until(min(outer,trace['origin']+180*NS)):
                    deadline=c.begin(packet)
                with closing_group(root,profile,c,trace,deadline):
                    trace['at']='blind'
                    isolated=c.stage('blind',blind(packet))
                    a=decode(isolated['answer'])
                    check(not isolated['delivered'] and len(isolated['events'])==1 and set(a)=={'choice'}
                          and a['choice'] in options,'blind answer')
                    trace['at']='investigation'
                    g=investigation(packet,votes,a['choice'],'budget')
                    review=c.stage('investigation',g)
                    check(review['delivered'] and len(review['events'])==2 and len(review['tools'])==1
                          and review['tools'][0]['facts_sha256']==hashed(g.source)
                          and decode(g.source)['original']==decode(source),'review delivery')
                    trace['at']='readback'
                    with until(outer):
                        answer=parse(review['answer'],options,stamp(source))
                        trail=[e['response'] for s in trace['stages'] for e in s['result']['events']]
                        check(len(trail)==3 and c.active(),'scope')
                        receipt=ledger.record(FIRST_SCOPE,packet,answer['choice'],plan.PACKET,replies+trail)
                        check(receipt['inserted'] and receipt['status']=='unresolved','receipt')
                        c.close(receipt,trail)
                        trace['output']=dict(receipt=receipt,answer=answer,
                            blind_consistent=receipt['proof']['exact']==a['choice'],
                            elapsed_ms=(CLOCK()-trace['origin'])/1e6)
                    trace['at']='cleanup'
        finally:
            ledger.revoke(FIRST_SCOPE)
            trace['revoked']=CLOCK()
    limits(outer)
    trace['at']='complete'



def main(root):
    check(os.getpid()==3 and os.getppid()==2 and socket.if_nameindex()==[(1,'lo')],'ownership')
    os.setpgid(0,0)
    data=decode(Path('/lab/material').read_bytes())
    trace=dict(begin=CLOCK())
    with Path('/results/measurement').open('x') as stream:
        try:
            run(root,data,trace)
        except Exception as exc:
            trace['reason']=reason(exc)
        trace['end']=CLOCK()
        print(encode(trace),file=stream,flush=True)


if __name__=='__main__':
    main(Path(sys.argv[1]))
