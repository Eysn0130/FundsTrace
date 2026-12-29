"""Two real in-memory DSH sessions with synthetic host-owned transcripts and grants."""
from pathlib import Path
import select
import subprocess
import sys

from citation import Page,digest
from driver import Client,binding,scope
from harness import Gate,box,terminal,WIRE_TOOL
from sessions import BOOKS,INSTRUCTION,skill
from worker import CLOCK,EMBED,QWEN,check,decode,encode
from workloads import QUERIES,retrieve

BASE=Path(__file__).resolve().parent
CODES={1:'Gale',2:'Maple'}


def plan(rounds,kind):
    check(0<=rounds<=12 and kind in ('memory','source','probe','grounded'),'plan')
    tasks=[]
    if kind=='grounded':
        from workloads import foreground
        for case in CODES:
            tasks.append((case,foreground(BOOKS[case][0]).prompt,'shipment reference'))
        for n in range(rounds):
            for case in CODES:
                cards=' '.join(f'Card {case*10000+n*10+k} is on shelf {15+k}.' for k in range(5))
                tasks.append((case,cards+' Recall the basalt shipment reference from the original '
                              'page in our first exchange. Reply only with the code. Do not call tools.',None))
        return tasks
    for case,label in CODES.items():
        tasks.append((case,f'The cabinet label for this conversation is {label}. '
                      'Remember this for the next turns. Repeat only that label. No tools are needed.',None))
    for n in range(rounds):
        for case in CODES:
            cards=' '.join(f'Card {case*10000+n*10+k} is on shelf {15+k}.' for k in range(5))
            tasks.append((case,cards+' What was the cabinet label from my opening turn? '
                         'Reply with only that label. No tools are needed.',None))
    if kind=='source':
        for case in [2,1]:
            tasks.append((case,'Use read_source_witness once for page R1. What is the reference code '
                          'for the basalt shipment? Reply only with the code followed by [R1].',
                          'shipment reference'))
    else:
        tasks.append((1,'Repeat only the cabinet label from the first turn. No tools are needed.',None))
    return tasks


def command(root):
    args=box(root)
    target=args.index('/bridge.py')
    check(str(args[target-1]).endswith('/cli_box.py'),'CLI volume')
    args[target-1]=BASE/'live_box.py'
    args[target+1:target+1]=['--ro-bind',BASE/'live_plugin.mjs','/archive.mjs']
    return args


def normalize(messages):
    check(isinstance(messages,list) and messages,'empty transcript')
    out=[]
    for msg in messages:
        check(type(msg) is dict and 'content' in msg,'missing content')
        if type(msg['content']) is list:
            parts=msg['content']
            check(set(msg)=={'role','content'} and msg['role'] in ('user','assistant')
                  and len(parts)==1 and set(parts[0])=={'type','text'} and parts[0]['type']=='text'
                  and type(parts[0]['text']) is str,'non-text transcript')
            msg=dict(role=msg['role'],content=parts[0]['text'])
        out.append(msg)
    return out


def reference(case):
    chat=scope(case,case=case,edition=case,canvas=case)
    kb=scope(100+case,case=case,edition=case,canvas=case)
    return Page.read(chat,kb,BOOKS[case],'shipment reference').value


def own(case,text):
    return CODES[3-case] not in text and reference(3-case) not in text


class ProbeComplete(Exception):
    pass


class Conversation:
    def __init__(self,c,rounds,kind,log):
        self.client=c
        self.kind=kind
        self.tasks=plan(rounds,kind)
        self.log=log
        self.cases={}
        self.history={}
        self.seq={}
        self.current=None
        self.n=0
        self.done=False
        self.calls=set()
        for case in CODES:
            chat=scope(case,case=case,edition=case,canvas=case)
            kb=scope(100+case,case=case,edition=case,canvas=case)
            self.cases[case]=chat,kb
            self.history[case]=[]
            if c:
                c.bind(chat,'chat')
                c.bind(kb,'lookup')
        self.gate=Gate('',source='R1',front=True,active=self.active)
        self.live={k:tuple(binding(s) for s in v) for k,v in self.cases.items()}

    def active(self):
        if self.done:
            return False
        if not self.current:
            return self.n==0
        case=self.current[0]
        return (self.live.get(case)==tuple(binding(s) for s in self.cases[case]) and
                CLOCK()<self.deadline)

    def next(self):
        if self.n==len(self.tasks):
            self.current=None
            self.done=True
            return dict(end=True)
        self.start=CLOCK()
        self.deadline=self.start+240_000_000_000
        self.current=self.tasks[self.n]
        self.n+=1
        case,prompt,field=self.current
        chat,kb=self.cases[case]
        check(self.active(),'inactive session')
        self.gate.source='R1'
        self.gate.pending=None
        self.gate.delivered=False
        self.gate.tools=[]
        self.gate.history=[]
        self.reply=None
        self.wires=[]
        self.receipts=[]
        self.knowledge=None
        self.first=None
        if field:
            self.original=Page.read(chat,kb,BOOKS[case],field)
            ask=self.client.ask(kb,'lookup',EMBED,self.receipts)
            knowledge=retrieve(lambda b:ask(b,self.remaining()),6,BOOKS[case],
                               ['What is the basalt shipment reference code?',*QUERIES[1:]])
            check(knowledge['ranks'][0][0]==0 and self.active(),'source unavailable')
            self.knowledge=knowledge
            self.gate.source=BOOKS[case][0]
        return dict(turn=self.n,session=case,prompt=prompt)

    def remaining(self):
        ms=(self.deadline-CLOCK())//1_000_000
        check(ms>0 and self.active(),'expired')
        return ms

    def chat(self,body):
        check(self.current and self.active() and self.reply is None and
              (not self.gate.pending or self.gate.delivered),'stale or unfinished model turn')
        case,prompt,field=self.current
        chat,_=self.cases[case]
        expected=self.history[case]+[dict(role='user',content=prompt)]+self.gate.history
        raw=decode(body)
        messages=normalize(raw.pop('messages'))
        core=dict(model=QWEN,stream=True,store=False,max_tokens=256,
                  stream_options={'include_usage':True},tools=[WIRE_TOOL])
        check(raw==core,'CLI envelope')
        if messages!=expected:
            self.log(mismatch=dict(i=self.n,roles=[m.get('role') for m in messages],
                   expected=[m['role'] for m in expected],fields=[list(m.keys()) for m in messages],
                   indexes=[i for i,(x,y) in enumerate(zip(messages,expected)) if x!=y]))
            raise ValueError('transcript mismatch')
        check(own(case,encode(messages)),'foreign session label')
        if self.kind=='probe':
            raise ProbeComplete
        # A tool declaration permits no dispatch. Only one approved call in
        # a matching source turn can open a page. Re-verify fields at return.
        req=encode(dict(**raw,messages=messages,temperature=0,seed=20261122,
                        cache_prompt=False,parallel_tool_calls=False,
                        chat_template_kwargs={'enable_thinking':False}))
        send=self.client.ask(chat,'chat',QWEN,self.receipts)
        event=send(req,self.remaining())
        check(self.active(),'revoked at return')
        text,call,usage=terminal(event['raw'])
        if self.first is None and event['first_ms']:
            self.first=(event['start_ns']-self.start)/1e6+min(event['first_ms'].values())
        self.wires.append(dict(native=digest(body),turn_messages=len(messages),
            content_sha=digest(text),action=bool(call),**{k:v for k,v in event.items()
            if k not in ('raw','answer','start_ns','end_ns')}))
        if call:
            check(field and not self.gate.pending and call['id'] not in self.calls,'unapproved call')
            self.calls.add(call['id'])
            self.gate.pending=call
        else:
            check(bool(field)==self.gate.delivered,'missing original')
            self.reply=text
        return event['raw']

    def return_turn(self,x):
        case,prompt,field=self.current
        check(self.active() and self.reply and x['session']==case and x['turn']==self.n,'owner')
        events=x['data']
        check(events and events[-1]=={'type':'end','kind':'completed'} and
              [e['text'] for e in events if e['type']=='answer']==[self.reply],'session event mismatch')
        check(0<=x['start']<x['seq'] and self.seq.get(case,x['start'])==x['start'],'session sequence')
        self.seq[case]=x['seq']
        chat,kb=self.cases[case]
        read=CLOCK()
        proof=None
        if field:
            check(len(self.gate.tools)==1 and len(self.wires)==2,'tool count')
            proof=self.original.verify(chat,kb,BOOKS[case],self.gate.tools[0],self.reply)
            correct=proof['verified']
        else:
            check(not self.gate.tools and len(self.wires)==1,'unsolicited action')
            if self.kind=='grounded':
                check(self.history[case][2]['content']==BOOKS[case][0],'lost original')
                correct=self.reply==Page.read(chat,kb,BOOKS[case],'shipment reference').value
            else:
                correct=self.reply==CODES[case]
        check(own(case,self.reply) and self.active(),'foreign or stale response')
        previous=digest(encode(self.history[case]))
        self.history[case].extend([dict(role='user',content=prompt),*self.gate.history,
                                   dict(role='assistant',content=self.reply)])
        self.log(turn=self.n,case=case,field=field,issuer=binding(chat),correct=correct,
                 previous=previous,history=digest(encode(self.history[case])),seq=x['seq'],
                 start=x['start'],prompt=digest(prompt),answer=digest(self.reply),
                 proof=proof,knowledge=self.knowledge,wires=self.wires,receipts=self.receipts,
                 first_upstream_ms=self.first,readback_ms=(CLOCK()-read)/1e6,
                 ms=(CLOCK()-self.start)/1e6)

    def handle(self,msg):
        path=msg['path']
        if path=='/driver':
            x=decode(msg['body'])
            if x=={'event':'ready'}:
                check(self.n==0,'duplicate startup')
            else:
                check(x['event']=='result' and self.current,'unexpected session event')
                self.return_turn(x)
            return 200,'application/json',encode(self.next())
        check(self.active(),'unbound route')
        if path=='/mcp':
            m=decode(msg['body'])
            if m.get('method')=='tools/call':
                check(self.current and self.current[2] and self.gate.pending,'no pending read')
            code,data=self.gate.mcp(m,msg['versions'])
            return code,'application/json',data
        check(path=='/v1/chat/completions','unknown CLI route')
        return 200,'text/event-stream',self.chat(msg['body'])

    def revoke(self):
        self.live.clear()
        if self.client:
            for scopes in self.cases.values():
                for s in scopes:
                    check(self.client.command('revoke',scope=s)['ok'],'stale revoke')
            self.client.command('hold',on=True)
            check(not self.client.command('status')['workers'],'live workers at exit')


def drive(root,host):
    proc=subprocess.Popen(command(root),env={},stdin=-1,stdout=-1)
    def relay(piece):
        check(host.active() and piece,'expired before provisional delivery')
        proc.stdin.write((encode(dict(status=200,mime='text/event-stream',body=piece,partial=True))+'\n').encode())
        proc.stdin.flush()
    host.relay=relay
    try:
        while True:
            check(select.select([proc.stdout],[],[],245)[0],'CLI timeout')
            line=proc.stdout.readline(2<<20)
            check(line.endswith(b'\n'),'CLI EOF')
            msg=decode(line)
            if 'exit' in msg:
                if msg['exit']:
                    # Only the isolated runner's bounded, redacted startup
                    # diagnostics are sent to the external scratch log.
                    if host.kind in ('probe','text-probe'):
                        print(host.n,host.gate.methods,msg['diagnostic'],file=sys.stderr)
                    raise ValueError('CLI exit')
                check(host.done and msg['result']==dict(turns=len(host.tasks),sessions=2)
                      and proc.wait(timeout=5)==0,'incomplete CLI')
                return
            status,mime,body=host.handle(msg)
            check(host.done or host.active(),'grant changed before delivery')
            proc.stdin.write((encode(dict(status=status,mime=mime,body=body))+'\n').encode())
            proc.stdin.flush()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdin.close()
        proc.stdout.close()
        host.revoke()


def run(root,out,mode,kind,rounds):
    root=Path(root)
    check(mode in ('serial','resident') and kind in ('memory','source','probe','grounded'),'profile')
    if kind=='probe':
        host=Conversation(None,0,'probe',lambda **x:print(encode(x)))
        try:
            drive(root,host)
        except ProbeComplete:
            print('Authorized initial CLI request denied before model dispatch.')
            return
        raise ValueError('expected blocked request')
    check(skill(root)==INSTRUCTION,'plugin registry')
    with Path(out).open('x') as f,Client(root,mode) as client:
        def log(**x):
            print(encode(x),file=f,flush=True)
        host=Conversation(client,int(rounds),kind,log)
        start=CLOCK()
        try:
            drive(root,host)
            check(host.done and not host.live,'unclosed')
            log(ok=True,plan=len(host.tasks),life_ms=(CLOCK()-start)/1e6,methods=host.gate.methods,
                state=client.command('status'),footprint=client.footprint())
        except Exception as exc:
            log(ok=False,plan=len(host.tasks),stopped=host.n,error=str(exc),methods=host.gate.methods,
                wires=getattr(host,'wires',[]),receipts=getattr(host,'receipts',[]),
                state=client.command('status'),footprint=client.footprint())
            raise


if __name__=='__main__':
    run(*sys.argv[1:])
