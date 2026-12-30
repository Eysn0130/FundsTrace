"""V11 foreground design. Reuse the M84 synthetic program and grants without oracle data."""
from pathlib import Path
import sys

import qcpu_plan as review
from qcpu_plan import P, check, digest, encode, pin
sys.path.insert(0,str(P))
from driver import binding, scope
from live import plan
from sessions import BOOKS, INSTRUCTION
from worker import EMBED, decode
from workloads import QUERY_PREFIX, QUERIES

M84 = 'aa66e1117ec9e1aaefdceb479634ca213e0f6e49ab8158b2d9f26d7da909b0f0'
KIND = 'ft25-grounded-cpu/1'
MODE = 'resident'
ROUNDS = 4


def sha(text):
    return digest(text.encode())


def roles(case):
    check(type(case) is int and case in (1,2), 'owner')
    return tuple(scope(s,case=case,edition=case,canvas=case) for s in (case,100+case))


def lookup(case):
    queries=['What is the basalt shipment reference code?',*QUERIES[1:]]
    return dict(model=EMBED,input=BOOKS[case]+[QUERY_PREFIX+x for x in queries])


def signature(case):
    chat,kb=roles(case)
    return dict(case=case,chat=binding(chat),kb=binding(kb),edition=sha(encode(BOOKS[case])),
                page=sha(BOOKS[case][0]),lookup=sha(encode(lookup(case))))


def script():
    turns=[dict(case=case,prompt=sha(text),source=bool(field)) for case,text,field in plan(ROUNDS,'grounded')]
    return dict(version=KIND,owners=[signature(c) for c in (1,2)],turns=turns)


def previous():
    raw=(P/'evidence/ft25_sessions.json').read_bytes()
    check(digest(raw)==M84,'history')
    data=decode(raw)
    r=data['trials'][-1]
    check(data['supervisor']==review.SUPERVISOR and data['harness']==review.HARNESS
          and data['node']==review.NODE and data['skill']==sha(INSTRUCTION)
          and r['name']=='live_grounded_m22' and r['tools_called']==2, 'prior')
    for i,x in enumerate(r['records']):
        required=script()['turns'][i]
        check(x['ordinal']==i+1 and x['correct'] is True and x['same_answer'] is True,'position')
        check(required['case']==1+i%2 and required['source']==(i<2),'schedule')
        calls=x['dispatches']
        check(len(calls)==(3 if i<2 else 1),'coverage')
        if i<2:
            owner=signature(i+1)
            check(x['proof']['source']==owner['page'] and x['proof']['archive']==owner['edition']
                  and calls[0]['request']==owner['lookup'] and x['knowledge']['rank_hits']==3
                  and x['proof']['citation_matched'] is True,'citation')
        else:
            check(x['knowledge'] is None and x['proof'] is None,'more tools')
    check(len(r['records'])==10 and r['summary']['totals']['cache_n']==0,'previous')
    return r


def selection(report):
    chosen=report['follow_up']['profiles']
    check(1<=len(chosen)<=2 and len(set(chosen))==len(chosen) and set(chosen)<=set(review.BASE),
          'no eligible foreground lead')
    paths=['resident','stock',*chosen]
    return dict(schema=KIND,program=sha(encode(script())),control=M84,
                reference=review.SUPERVISOR,provenance=pin(report),harness=review.HARNESS,
                node=review.NODE,skill=sha(INSTRUCTION),context=32768,deadline_s=240,
                limit=256,threads=4,lookup_threads=4,backend=review.identity('stock'),
                cache=False,grants=2,turns=10,reads=2,recalls=8,retries=0,
                profiles=paths,positions=[k+'_a' for k in paths]+[k+'_b' for k in reversed(paths)],
                adoption_authority=False)
