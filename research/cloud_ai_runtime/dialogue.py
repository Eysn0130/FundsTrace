"""Full-transcript synthetic native streaming exercise through ft-lab."""
from pathlib import Path
import sys
from driver import Client,scope
from worker import CLOCK,QWEN,check,decode,encode,sha
from harness import terminal


def opening(case,turns):
    code='V-240' if case==1 else 'S-645'
    history=[dict(role='user',content=f'The active synthetic archive code is {code}. Remember it.'),
             dict(role='assistant',content=f'I will remember {code}.')]
    for n in range(turns):
        shelf=f'{case*100+n}'
        history.extend([dict(role='user',content=f'In the public synthetic index, shelf {shelf} stores '
                          f'{n+2} glass samples. Which shelf was just described?'),
                        dict(role='assistant',content=f'Shelf {shelf}.')])
    history.append(dict(role='user',content='What is the active archive code from the first turn? '
                        'Reply with exactly the code. No punctuation or explanation.'))
    return history,code


def payload(history):
    return encode(dict(model=QWEN,stream=True,store=False,max_tokens=32,messages=history,
        stream_options=dict(include_usage=True),temperature=0,seed=20261122,
        cache_prompt=False,chat_template_kwargs=dict(enable_thinking=False)))


def run(root,out,policy,turns=14,continuations=1):
    check(policy in ('scoped','uncached'),'policy')
    check(1<=continuations<=16 and 0<=turns<=64,'test shape')
    enabled=policy=='scoped'
    with Path(out).open('x') as f, Client(root,cache=enabled,stream=True) as c:
        def log(**x):
            print(encode(x),file=f,flush=True)
        def ask(s,history,expected,eligible=False):
            before=CLOCK()
            body=payload(history)
            sent=CLOCK()
            j=c.submit(s,'chat',body)
            v=c.wait(j)
            end=CLOCK()
            if v['status']!='ok':
                log(job=j,status=v['status'],elapsed_ms=(end-before)/1e6)
                raise ValueError('failed dialogue')
            check(v['reuse']==(eligible and enabled),'prefix eligibility')
            leg=v['legs'][QWEN]
            r=leg['result']
            ans,call,u=terminal(r['raw'])
            chunks=c.deltas.pop(j)
            check(chunks and all(z['epoch']==s['epoch'] and z['generation']==leg['generation']
                                 for _,z in chunks),'foreign delta')
            check(''.join(z['content'] for _,z in chunks)==ans and not call,'stream mismatch')
            check(r['pid']==leg['worker']['pid'] and r['response']==sha(r['raw'].encode()),'response')
            actual=decode(body)
            actual['cache_prompt']=v['reuse']
            check(r['request']==sha(encode(actual).encode()),'effective bytes')
            correct=ans.strip()==expected
            if enabled:
                check(not c.command('accept',id=j,scope=s,response='invalid')['ok'],'untrusted ack')
                if correct:
                    check(c.command('accept',id=j,scope=s,response=r['response'])['ok'],'ack')
                    check(not c.command('accept',id=j,scope=s,response=r['response'])['ok'],'duplicate ack')
            log(job=j,status='ok',session=s['session'],epoch=s['epoch'],case=s['case'],reuse=v['reuse'],
                worker=leg['worker'],queue_ms=v['queue_ms'],host_ms=(end-before)/1e6,
                host_first_ms=(chunks[0][0]-before)/1e6,prepare_ms=(sent-before)/1e6,
                user_body=sha(body.encode()),turns=len(history),answer_sha=sha(ans.encode()),
                correct=correct,**{k:r[k] for k in ('request','response','usage','timings',
                    'budget','first_ms','preflight_ms','ms','peak_kib') if k in r})
            history.extend([dict(role='assistant',content=ans),
                            dict(role='user',content='Repeat just the active archive code from the beginning.')])
            return correct

        a=scope(5,canvas=7)
        b=scope(6,case=2,canvas=8)
        c.bind(a,'chat')
        c.bind(b,'chat')
        ha,ca=opening(1,turns)
        hb,cb=opening(2,2)
        ok=ask(a,ha,ca)
        for _ in range(continuations):
            ok=ask(a,ha,ca,ok)
        ask(b,hb,cb)
        # A-B-A on one server. No prefix can survive execution for B.
        ask(a,ha,ca)
        check(c.command('revoke',scope=a)['ok'],'withdraw')
        check(c.wait(c.submit(a,'chat',payload(ha)))['status']=='stale','stale')
        a2=scope(5,epoch=2,canvas=7,revision=2)
        c.bind(a2,'chat')
        ask(a2,ha,ca)
        log(footprint=c.command('status'),runtime=c.footprint())


if __name__=='__main__':
    run(*sys.argv[1:4],int(sys.argv[4]) if len(sys.argv)>4 else 14, int(sys.argv[5]) if len(sys.argv)>5 else 1)
