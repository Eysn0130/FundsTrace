"""Two real DSH sessions, no page grant or tools. Compare full and scoped plaintext turns."""
from pathlib import Path
import sys
from citation import digest
from driver import Client,binding
from harness import terminal
from live import Conversation,ProbeComplete,drive,normalize
from worker import CLOCK,QWEN,check,decode,encode

PHRASES={1:'Amber atlas 4172 violet shelf 9031',2:'Cedar prism 6351 silver box 2784'}


def turns(depth):
    check(1<=depth<=16,'test length')
    prompts=[]
    # Consecutive exchanges plus a switch and a return to the original agent.
    for case in [1]*(depth+1)+[2]*2+[1]*2:
        n=sum(k==case for k,_,_ in prompts)
        if n==0:
            q=f'The phrase for this conversation is "{PHRASES[case]}". Remember the phrase. '
        else:
            q=' '.join(f'Index {case*1000+n*10+j} has {j+2} spare labels.' for j in range(6))
            q+=' What is the phrase from my opening message? '
        prompts.append((case,q+'Repeat only the exact phrase, without quotes or punctuation.',None))
    return prompts


class Plain(Conversation):
    def __init__(self,client,mode,depth,log):
        super().__init__(client,0,'memory',log)
        self.kind=mode
        self.tasks=turns(depth)
        self.gate.source=None
        self.ack=None

    def next(self):
        follow=super().next()
        self.gate.source=None
        self.dispatched=False
        return follow

    def chat(self,body):
        check(self.active() and self.current and not self.dispatched,'no second request')
        self.dispatched=True
        case,prompt,_=self.current
        chat,_=self.cases[case]
        native=decode(body)
        messages=normalize(native.pop('messages'))
        check(native==dict(model=QWEN,stream=True,store=False,max_tokens=256,
                stream_options=dict(include_usage=True)),'plaintext envelope')
        check(messages==self.history[case]+[dict(role='user',content=prompt)] and
              PHRASES[3-case] not in encode(messages),'foreign or omitted history')
        if self.kind=='text-probe':
            raise ProbeComplete
        native.update(messages=messages,temperature=0,seed=20261122,cache_prompt=False,
                      chat_template_kwargs=dict(enable_thinking=False))
        payload=encode(native)
        first=None
        sent=CLOCK()
        issued=self.client.submit(chat,'chat',payload,self.remaining())
        self.prefix=''
        def relay(v):
            nonlocal first
            check(self.active() and v['job']==issued and v['epoch']==chat['epoch'] and
                  v['scope_digest']==binding(chat) and self.kind!='buffered','stale fragment')
            piece=v['wire_fragment']
            check(piece and len(self.prefix)+len(piece)<=16<<20,'wire bound')
            self.prefix+=piece
            self.relay(piece)
            if first is None:
                first=CLOCK()
        self.client.on_delta=relay
        try:
            v=self.client.wait(issued)
        finally:
            self.client.on_delta=None
        check(v['status']=='ok' and self.active() and set(v['legs'])=={QWEN}
              and v['epoch']==chat['epoch'] and v['rust_dispatch'],'unavailable')
        check(v['reuse']==(self.ack==binding(chat) and self.kind=='scoped'),'prefix authorization')
        native['cache_prompt']=v['reuse']
        leg=v['legs'][QWEN]
        r=leg['result']
        raw=r['raw']
        text,call,u=terminal(raw)
        check(r['request']==digest(encode(native)) and r['pid']==leg['worker']['pid']
              and r['response']==digest(raw) and raw.startswith(self.prefix)
              and text==r['answer'] and text and not call and PHRASES[3-case] not in text,
              'native integrity')
        chunks=self.client.deltas.pop(issued,[])
        if self.kind!='buffered':
            check(first and ''.join(d['content'] for _,d in chunks)==text
                  and all(d['generation']==leg['generation'] for _,d in chunks),'damaged stream')
        else:
            check(not chunks,'buffered fragment')
        self.reply=text
        self.ready=CLOCK()
        self.event=dict(request=digest(payload),effective=r['request'],native=digest(body),
            job=issued,scope=binding(chat),revision=chat['revision'],generation=leg['generation'],
            rust_dispatch=v['rust_dispatch'],worker=leg['worker'],queue_ms=v['queue_ms'],
            elapsed_ms=v['elapsed_ms'],reuse=v['reuse'],messages=len(messages),
            usage=u,fragment_count=len(chunks),prefix_sha256=digest(self.prefix),
            upstream_first_ms=(r['start_ns']-self.start)/1e6+r['first_ms']['content'],
            relay_first_ms=(first-self.start)/1e6 if first else None,
            client_request_ms=(sent-self.start)/1e6,validated_ms=(self.ready-self.start)/1e6,
            **{k:r[k] for k in ('timings','budget','preflight_ms','response','ms')})
        return raw[len(self.prefix):]

    def return_turn(self,x):
        case,prompt,_=self.current
        chat,_=self.cases[case]
        events=x['data']
        check(self.active() and self.reply and x['turn']==self.n and x['session']==case
              and events[-1]==dict(type='end',kind='completed') and
              [e['text'] for e in events if e['type']=='answer']==[self.reply],'terminal event')
        text=[e for e in events if e['type']=='text']
        seen=[int(e['observed']) for e in text]
        rev=[e['revision'] for e in text]
        check(text and ''.join(e['text'] for e in text)==self.reply and
              self.start<=seen[0]<=seen[-1]<=CLOCK() and seen==sorted(seen) and
              rev==sorted(set(rev)),'CLI stream observation')
        check(not self.gate.tools and not self.gate.history and 'tools/call' not in self.gate.methods
              and self.seq.get(case,0)==x['start']<x['seq'],'tool or sequence')
        self.seq[case]=x['seq']
        correct=self.reply==PHRASES[case]
        previous=digest(encode(self.history[case]))
        self.history[case].extend([dict(role='user',content=prompt),dict(role='assistant',content=self.reply)])
        self.ack=None
        if self.kind=='scoped' and correct:
            check(self.client.command('accept',id=self.event['job'],scope=chat,
                  response=self.event['response'])['ok'],'stale acceptance')
            self.ack=binding(chat)
        check(self.active(),'expired before receipt')
        self.log(turn=self.n,case=case,prompt=digest(prompt),answer=digest(self.reply),
                 previous=previous,history=digest(encode(self.history[case])),start=x['start'],seq=x['seq'],
                 correct=correct,event=self.event,cli_first_ms=(seen[0]-self.start)/1e6,
                 cli_last_ms=(seen[-1]-self.start)/1e6,cli_pieces=len(text),
                 turn_ms=(CLOCK()-self.start)/1e6)


def run(root,path,mode,depth):
    check(mode in ('text-probe','buffered','uncached','scoped'),'profile')
    if mode=='text-probe':
        try:
            drive(root,Plain(None,mode,1,lambda **_:None))
        except ProbeComplete:
            with Path(path).open('x') as f:
                print(encode(dict(probe=True)),file=f)
            return
        raise ValueError('no initial CLI request')
    with Path(path).open('x') as f,Client(root,cache=mode=='scoped',stream=mode!='buffered') as c:
        def log(**x):
            print(encode(x),file=f,flush=True)
        host=Plain(c,mode,int(depth),log)
        start=CLOCK()
        try:
            drive(root,host)
            state=c.command('status')
            check(host.done and not host.live and not state['workers'] and not c.inputs,'release')
            log(ok=True,plan=len(host.tasks),methods=host.gate.methods,status=state,
                footprint=c.footprint(),life_ms=(CLOCK()-start)/1e6)
        except Exception as exc:
            log(ok=False,plan=len(host.tasks),stopped=host.n,error=str(exc)[:140],
                methods=host.gate.methods,footprint=c.footprint())
            raise


if __name__=='__main__':
    run(Path(sys.argv[1]),*sys.argv[2:])
