"""One original persistent grounded CLI pair. Host retains every tool and session check."""
from contextlib import ExitStack, closing
import os
from pathlib import Path
import socket
import subprocess
import sys

import ground_plan as plan
import qcpu_live as review
from driver import Client, binding
from harness import terminal
from lane_live import NS, hashed, seal, stat, until
from live import Conversation, drive
from sessions import BOOKS, INSTRUCTION, skill
from worker import CLOCK, EMBED, QWEN, check, death_signal, decode, encode, owner, sha

PROGRAM=hashed(encode(plan.script()))
EXE=Path('/lab/ft25-ground')
ALLOWED=('owner','retrieval','lookup','transcript','history','inactive session',
         'terminal mismatch','source unavailable','unapproved call','missing original',
         'session sequence','tool count','session event mismatch','unsolicited action',
         'foreign or stale response','citation','session','lookup_worker','profile',
         'grant','authority','replayed','protocol','history','shape','script','invalid',
         'scope','worker','retired','transcript mismatch','refused','missing_lookup',
         'dispatch timeout','dispatch memory','dispatch failed','dispatch busy','CLI exit',
         'CLI EOF','inactive turn','skill runtime','unexpected','turn','duplicate',
         'unopened','armed','unowned endpoint','no pending read','bad withdrawal')


def failure(exc):
    if isinstance(exc,(ValueError,review.Denied)) and str(exc) in ALLOWED:
        return str(exc)
    return review.reason(exc)


def granted(case,chat,kb):
    expected=plan.roles(case)
    check((chat,kb)==expected and chat['session']!=kb['session'],'owner')
    return dict(chat=chat,kb=kb,edition=seal(BOOKS[case]),page=hashed(BOOKS[case][0]))


def attested(root,supervisor,w,role):
    pid=w['pid']
    adapter,group,birth=stat(pid)
    registered,leader,issued=stat(adapter)
    proc=Path('/proc',str(adapter))
    check(leader==group==adapter and registered==supervisor and birth==w['birth']
          and os.path.samefile(proc/'exe',sys.executable),'owner')
    loader=('import runpy,sys;sys.path.insert(0,sys.argv[1]);'
            "del sys.argv[1];runpy.run_module('worker',run_name='__main__')")
    args=(proc/'cmdline').read_bytes().decode().split('\0')
    check(args[1:]==['-IB','-c',loader,str(plan.P),str(root),role,'4',''],'worker')
    native=Path('/proc',str(pid))
    cmd=(native/'cmdline').read_bytes().decode().split('\0')
    exe=str(root/'b12548/llama-server')
    check(os.readlink(native/'exe')==exe and cmd[:6]==[exe,'--model',str(root/(role+'.gguf')),
          '--alias',role,'--port'] and cmd[-1]=='' and cmd[6].isdigit() and seal(cmd[7:-1])==w['params'],
          'worker')
    owner(pid,int(cmd[6]))
    check(stat(pid)==(adapter,group,birth) and stat(adapter)==(supervisor,group,issued),'worker')
    check(w['role']==role and w['slots']==1 and w['threads']==4 and
          w['server']==plan.review.SERVERS['b12548'][1] and w['archive']==plan.review.SERVERS['b12548'][2],
          'worker')
    if role==QWEN:
        plan.review.exact(w,'stock')
    return dict(adapter=adapter,issued=issued)


def lookup_observation(h):
    if not h.current[2]:
        check(h.knowledge is None and not h.gate.tools,'retrieval')
        return None
    k=h.knowledge
    r,=k['events']
    check(r['request']==seal(plan.lookup(h.current[0])) and k['ranks'][0][0]==0,'lookup')
    return dict(request=r['request'],response=r['response'],vector=k['vector_sha'],
                start_ns=r['start_ns'],end_ns=r['end_ns'])


class Control(review.Review):
    """Only this alternative path has a second controller. No M22 worker is renamed."""
    def __enter__(self):
        check(sha(EXE.read_bytes())==self.binary,'server')
        self.pipe=subprocess.Popen([EXE,self.root,self.profile],env={},stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,preexec_fn=lambda p=os.getpid():death_signal(p))
        return self

    def start(self,h,m22,receipt,stack,request_end):
        self.limit=h.deadline
        v=self.read()
        self.trace['hello']=v
        check(v==dict(event='ready',profile=self.profile,version=plan.KIND,plan=PROGRAM,
              boot=v['boot'],binary=self.binary,reference=plan.review.SUPERVISOR)
              and len(v['boot'])==64,'protocol')
        e=receipt['reply']['legs'][EMBED]['worker']
        supervisor=m22.proc.pid
        adapter=attested(self.root,supervisor,e,EMBED)['adapter']
        command=dict(script=encode(plan.script()),origin=h.start,
                     supervisor=supervisor,adapter=adapter,embedding=e)
        r=self.exchange(command,'admit')
        self.key=seal([plan.KIND,PROGRAM,v['boot'],self.binary,self.profile,
                       plan.review.SUPERVISOR,h.start,e['server'],e['weight']])
        check(self.key==r['key'] and CLOCK()<r['until']<=min(h.deadline,CLOCK()+120*NS),'load')
        self.trace['load_start']=CLOCK()
        with review.physical((r['until'],request_end)):
            server=stack.enter_context(closing(review.launch(self.root,self.profile)))
            self.attach(server)
        self.trace['attached']=CLOCK()
        self.current=None

    def send_to(self,h,op,event,**params):
        case=h.current[0]
        check(self.active() and h.active() and h.deadline==self.limit,'scope')
        review.owned(self.root,self.worker,self.profile)
        grant=granted(case,*h.cases[case])
        v=self.exchange(dict(key=self.key,who=grant,command=dict(op=op,**params)),event)
        last=self.trail[-1]
        check(last['sent_ns']<=v['checked_ns']<=last['received_ns'],'clock')
        return v

    def forward(self,h,row,body):
        self.limit=h.deadline
        if self.current is None:
            reply=self.send_to(h,'begin','opened',ordinal=h.n,origin=h.start,lookup=lookup_observation(h))
            self.current=reply['grant']
            check(reply['until']==h.deadline and reply['ordinal']==h.n,'grant')
        d=None
        if h.gate.delivered:
            t,=h.gate.tools
            d={k:t[k] for k in ('call_sha256','facts_sha256')}
        issue=self.send_to(h,'issue','issued',body=body,grant=self.current,delivery=d)
        check(issue['body']==body and issue['request']==hashed(body) and issue['until']==self.limit,
              'protocol')
        row.update(ticket=issue['ticket'],issued=CLOCK())
        result=self.worker.ask(issue['body'],review.limits(self.limit),False)
        row.update(native=result,received=CLOCK())
        text,call,usage=terminal(result['raw'])
        check(bool(call)==(bool(h.current[2]) and not h.gate.delivered) and usage==result['usage']
              and result['pid']==self.worker.proc.pid and result['request']==issue['request']
              and result['response']==hashed(result['raw']),'callback')
        ack=self.send_to(h,'observe','observed',grant=self.current,
             result=dict(ticket=issue['ticket'],**{k:result[k] for k in review.CALLBACK}))
        check(ack['ticket']==issue['ticket'] and ack['response']==result['response']
              and ack['payload']==(seal(call) if call else hashed(text))
              and ack['tool'] is bool(call) and ack['until']==self.limit,'callback')
        return result

    def finish(self,h,record):
        proof=record['proof']
        raw=encode(h.history[h.current[0]])
        ack=self.send_to(h,'return','retained',grant=self.current,history=raw,answer=record['answer'],
                         citation=proof['page_sha'] if proof else None)
        self.current=None
        check(ack['digest']==hashed(raw)==record['history'] and ack['ordinal']==h.n and
              ack['authority'] is False,'readback')
        if h.n==len(h.tasks):
            self.live=False
            check(self.read()==dict(event='closed',reason=None) and not self.pipe.stdout.read(1)
                  and self.pipe.wait(timeout=5)==0,'retired')


class Adapter:
    """Only the trusted application can bind. The original Conversation owns turn checks."""
    def __init__(self,root,data,trace,stack):
        self.root,self.trace,self.stack=root,trace,stack
        self.reference=data['profile']=='resident'
        self.binary=data['binary']
        self.client=stack.enter_context(Client(root,'resident'))
        self.c=None
        self.last_lookup=None
        check(self.client.binary==plan.review.SUPERVISOR,'server')
        self.host=Conversation(self,plan.ROUNDS,'grounded',self.log)

    def bind(self,s,lane):
        self.client.bind(s,lane)

    def command(self,op,**params):
        check(op in ('revoke','hold','status'),'authority')
        if op=='revoke' and self.c and 'unloaded' not in self.trace:
            self.c.live=False
            if self.c.worker:
                self.c.worker.close()
                check(self.c.worker.proc.poll() is not None,'worker')
            if self.c.pipe.poll() is None:
                self.c.pipe.kill()
            self.c.pipe.wait(timeout=10)
            self.trace['unloaded']=CLOCK()
        result=self.client.command(op,**params)
        if op=='revoke':
            self.trace['retired'].append(binding(params['scope']))
        return result

    def original(self,row,s,lane,role,body,ms):
        row['sent_ms']=ms
        v=self.client.invoke(s,lane,body,ms)
        row.update(reply=v,received=CLOCK())
        check(v['input_digest']==hashed(body) and v['scope_digest']==binding(s)
              and v['reuse'] is False and v['rust_dispatch'] is True and list(v['legs'])==[role],'grant')
        leg=v['legs'][role]
        result=leg['result']
        check(result['pid']==leg['worker']['pid'] and result['request']==v['input_digest']
              and result['response']==hashed(result['raw']),'callback')
        row['observed']=attested(self.root,self.client.proc.pid,leg['worker'],role)
        if role==EMBED:
            self.last_lookup=row
        return result

    def ask(self,s,lane,role,receipts):
        def ask(body,ms):
            h=self.host
            case=h.current[0]
            chat,kb=h.cases[case]
            granted(case,chat,kb)
            check(h.active() and (lane,role,s) in (('chat',QWEN,chat),('lookup',EMBED,kb))
                  and type(ms) is int and 0<ms<=240000,'scope')
            m22=self.reference or role==EMBED
            row=dict(turn=h.n,role=role,scope=binding(s),origin=h.start,body=body,ms_limit=ms,
                     path_kind='m22' if m22 else 'ground',submitted=CLOCK())
            self.trace['calls'].append(row)
            request_end=min(h.deadline,row['submitted']+ms*1_000_000)
            with until(request_end):
                if m22:
                    result=self.original(row,s,lane,role,body,min(ms,h.remaining()))
                else:
                    if self.c is None:
                        self.c=self.stack.enter_context(Control(self.root,self.trace,self.binary))
                        self.c.start(h,self.client,self.last_lookup,self.stack,request_end)
                    result=self.c.forward(h,row,body)
                check(h.active() and result['request']==hashed(body) and result['bytes']==len(body.encode()),
                      'owner')
                receipts.append(dict(program=row['path_kind'],sequence=len(self.trace['calls']),
                                     request=result['request'],response=result['response']))
                row['released']=CLOCK()
                # The original retrieval utility consumes its copy of raw bytes.
                return result.copy()
        return ask

    def log(self,**record):
        h=self.host
        with until(h.deadline):
            item=dict(record=record,origin=h.start,entered=CLOCK(),
                      history=h.history[h.current[0]].copy(),tools=h.gate.tools.copy())
            self.trace['turns'].append(item)
            if self.c:
                self.c.finish(h,record)
            else:
                check(self.reference,'protocol')
            item['returned']=CLOCK()


def run(root,data,t):
    check(data['program']==PROGRAM and data['profile'] in ('resident',*plan.review.PARAMS),'script')
    check(skill(root)==INSTRUCTION,'skill')
    t.update(profile=data['profile'],origin=CLOCK(),calls=[],retired=[],turns=[])
    with ExitStack() as stack:
        adapter=Adapter(root,data,t,stack)
        h=adapter.host
        try:
            drive(root,h)
            check(h.done and not h.live and len(t['turns'])==10,'session')
            t.update(status=adapter.client.command('status'),binary=adapter.client.binary,complete=CLOCK())
        finally:
            t['methods']=h.gate.methods
            t['attempted']=h.n
            t['pending_tools']=len(h.gate.tools)
    t['cleanup']=CLOCK()


def main(root):
    check(os.getpid()==3 and os.getppid()==2 and socket.if_nameindex()==[(1,'lo')],'owner')
    os.setpgid(0,0)
    t=dict(begin=CLOCK())
    data=decode(Path('/lab/material').read_bytes())
    with Path('/results/measurement').open('x') as f:
        try:
            run(root,data,t)
        except Exception as exc:
            t['reason']=failure(exc)
            # Keep only local source line numbers in the private capture.
            code=exc.__traceback__
            t['site']=[]
            while code:
                if code.tb_frame.f_code.co_filename==__file__:
                    t['site'].append(code.tb_lineno)
                code=code.tb_next
        t['end']=CLOCK()
        print(encode(t),file=f,flush=True)


if __name__=='__main__':
    main(Path(sys.argv[1]))
