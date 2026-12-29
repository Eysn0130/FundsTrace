"""Fixed multi-session burst. Queue index work first and let urgent grants rotate."""
from pathlib import Path
import sys
from dialogue import opening,payload
from driver import Client,binding,scope
from faults import reaped
from harness import terminal
from worker import CLOCK,EMBED,FIRST,QWEN,check,decode,encode,sha
from workloads import DOCS,QUERIES,QUERY_PREFIX,retrieve


LANE={1:'chat',2:'chat',3:'lookup',4:'index',5:'index',6:'pair',7:'pair'}


def grant(session):
    return scope(session,case=session,edition=session,canvas=session)


def message(session,n,packets):
    lane=LANE[session]
    if lane=='chat':
        return payload(opening(session,n+1)[0])
    if lane in ('index','lookup'):
        docs=list(DOCS)+[QUERY_PREFIX+q for q in QUERIES]
        return encode(dict(model=EMBED,input=docs))
    return packets[0 if session==6 else 5]


def run(root,source,path,mode):
    check(mode in ('serial','resident','paired13'),'strategy')
    packets=decode(Path(source).read_bytes())
    with Path(path).open('x') as f,Client(root,mode,stream=True) as c:
        def log(**x):
            print(encode(x),file=f,flush=True)
        start=CLOCK()
        for session,lane in LANE.items():
            c.bind(grant(session),lane)
        entries={}
        def add(session,n=1):
            start_ns=CLOCK()
            body=message(session,n,packets)
            submitted=CLOCK()
            key=c.submit(grant(session),LANE[session],body)
            entries[key]=(session,n,body,start_ns,submitted)
        # The first chat is already in the foreground when the low-priority
        # work arrives. Each subsequent chat turn has a fresh complete prompt.
        add(1)
        for k in (4,5):
            add(k)
            add(k,2)
        add(3)
        add(3,2)
        add(2)
        counts={}
        while entries:
            if not c.ready:
                c.read()
                continue
            received=CLOCK()
            j=next(iter(c.ready))
            response=c.wait(j)
            session,n,body,begin,sent=entries.pop(j)
            counts[session]=counts.get(session,0)+1
            check(n==counts[session],'scope FIFO')
            lane=LANE[session]
            summary=dict(job=j,session=session,turn=n,lane=lane,status=response['status'],
                issuer=binding(grant(session)),input=sha(body.encode()),prepare_ms=(sent-begin)/1e6,
                host_ms=(received-begin)/1e6,arrived_ms=(sent-start)/1e6,
                released_ms=(received-start)/1e6,queue_ms=response.get('queue_ms'),
                elapsed_ms=response.get('elapsed_ms'))
            pieces=c.deltas.pop(j,[])
            if response['status']!='ok':
                check('legs' not in response,'unauthorized partial')
                log(**summary,provisional=len(pieces))
            else:
                legs=response['legs']
                check(response['rust_dispatch'] and not response['reuse']
                      and response['scope_digest']==summary['issuer']
                      and response['input_digest']==summary['input'] and set(legs)==
                      (set(FIRST) if lane=='pair' else {QWEN if lane=='chat' else EMBED}),'dispatch')
                artifact={}
                for role,leg in legs.items():
                    r=leg['result']
                    w=leg['worker']
                    check(r['pid']==w['pid'] and r['request']==summary['input']
                          and r['response']==sha(r['raw'].encode()),'worker')
                    artifact[role]=dict(worker=w,generation=leg['generation'],
                        **{k:r[k] for k in ('ms','request','response','budget','usage','timings',
                            'preflight_ms','input_counts','start_ns','end_ns') if k in r})
                    if role==QWEN:
                        ans,call,_=terminal(r['raw'])
                        check(pieces and not call and ''.join(p['content'] for _,p in pieces)==ans and
                              ''.join(p['wire_fragment'] for _,p in pieces)==r['raw'][:sum(
                                  len(p['wire_fragment']) for _,p in pieces)] and
                              all(p['generation']==leg['generation'] for _,p in pieces),'stream parity')
                        summary.update(answer=sha(ans.strip().encode()),first_ms=(pieces[0][0]-begin)/1e6)
                    elif role==EMBED:
                        def confirm(x):
                            check(x==body,'KB input mapping')
                            return dict(r)
                        kb=retrieve(confirm,6)
                        summary.update(vector_sha=kb['vector_sha'],ranks=kb['ranks'])
                    else:
                        # Only the post-run scorer has access to frozen outcomes.
                        artifact[role]['native']=r['raw']
                log(**summary,legs=artifact,rust_dispatch=True)
            if lane=='chat' and n==1:
                add(session,2)
                if session==1:
                    add(6)
                    add(7)
        check(len(c.order)==12 and not c.inputs and not c.deltas,'coverage')
        last=c.command('status')
        check(c.command('hold',on=True)['held'],'hold')
        reaped(last['workers'])
        for session in LANE:
            check(c.command('revoke',scope=grant(session))['ok'],'revoke')
        log(order=c.order,starts=last['starts'],wall_ms=(CLOCK()-start)/1e6,
            state=c.command('status'),footprint=c.footprint())


if __name__=='__main__':
    run(Path(sys.argv[1]),*sys.argv[2:])
