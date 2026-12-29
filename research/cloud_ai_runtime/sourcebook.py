"""Blind synthetic reference tasks. Numbers and identities are generated here.
These narrower matching predicates are unrelated to authority to fold or post.
"""
from collections import Counter
from contextlib import closing
from decimal import Decimal
import random
import sqlite3

from readback import units
from worker import check, decode, encode, sha

RULES={
    'column': 'Which original column matches every register amount in row order with the exact same precision?',
    'mirror': 'Which credit matches the debit on reference, sender, recipient, currency and amount exactly?',
    'trace': 'Which earlier credit to the debit sender has the same reference, currency and amount as the debit?',
}
END=' Select the unique matching ID. Select unknown if none or several qualify.'


def fmt(n):
    return f'{n//100}.{n%100:02}'


def cases(seed,blocks=1):
    rng=random.Random(seed)
    modes=[(kind,k) for _ in range(blocks) for kind in RULES for k in range(4)]
    rng.shuffle(modes)
    base=rng.randrange(10**16,9*10**16)
    for i,(kind,mode) in enumerate(modes):
        sheet=f'S{rng.randrange(10000000,99999999)}'
        value=rng.choice([1,999999999999999999,rng.randrange(100,10000000)])
        near=value-1 if value>1 else 2
        cur,other=rng.sample(['CNY','EUR','GBP','JPY','USD'],2)
        def tid(j):
            return str(base+10*i+j)
        if kind=='column':
            rows=[dict(id=tid(j),cell=f'{sheet}!A{j+2}',ccy=cur if j!=1 else other,amount=fmt(n))
                  for j,n in enumerate((rng.randrange(10,20000),1,value))]
            cols=[]
            for j,letter in enumerate(rng.sample('BCD',3)):
                cells=[dict(cell=f'{sheet}!{letter}{k+2}',text=r['amount']) for k,r in enumerate(rows)]
                if j==1 and mode!=3:
                    cells[-1]['text']=fmt(near)
                if j==2:
                    cells[1]['text']='0.010'
                if mode==2 and j==0:
                    cells[0]['text']=None
                cols.append(dict(id=f'{sheet}!{letter}',header='Amount '+letter,cells=cells))
            correct=cols[0]['id'] if mode<2 else 'unknown'
            rng.shuffle(cols)
            yield dict(kind=kind,register=rows,columns=cols),correct
            continue

        ref=f'00{rng.randrange(100000,999999)}'
        sender,recipient=[f'00{n}' for n in rng.sample(range(10000,99999),2)]
        debit=dict(id=tid(0),cell=sheet+'!A2',side='debit',ref=ref,sender=sender,
                   recipient=recipient,ccy=cur,amount=fmt(value),second=200)
        offsets=rng.sample([1,2,3,4],4)
        rivals=[]
        for j,k in enumerate(offsets):
            r=dict(debit,id=tid(k),cell=f'{sheet}!A{k+2}',side='credit',
                   second=190-j if kind=='trace' else 230+j)
            if kind=='trace':
                r.update(sender=recipient,recipient=sender)
            if j==0 and mode==2:
                r['ref']=None
            if j==1 and mode!=3:
                r['amount']=fmt(near)
            if j==2:
                r['ccy']=other
            if j==3:
                if kind=='mirror':
                    r['sender']=sender.lstrip('0')
                else:
                    r['second']=200
            rivals.append(r)
        correct=rivals[0]['id'] if mode<2 else 'unknown'
        rng.shuffle(rivals)
        yield dict(kind=kind,debit=debit,rivals=rivals),correct


def prove(src):
    # A separate relational implementation knows neither seed nor construction mode.
    kind=src['kind']
    counts,totals,decimal=Counter(),Counter(),Counter()
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE original (id TEXT PRIMARY KEY, cell TEXT UNIQUE, currency TEXT, minor TEXT)')
        def row(r):
            check(type(r['id']) is str and type(r['cell']) is str,'identity')
            n=units(r['amount'])
            cur=r['ccy']
            db.execute('INSERT INTO original VALUES(?,?,?,?)',(r['id'],r['cell'],cur,str(n)))
            counts[cur]+=1
            totals[cur]+=n
            decimal[cur]+=Decimal(r['amount'])
        if kind=='column':
            db.execute('CREATE TABLE register_data (pos INTEGER PRIMARY KEY, value TEXT)')
            db.execute('CREATE TABLE cols (id TEXT, pos INTEGER, cell TEXT UNIQUE, value TEXT, PRIMARY KEY(id,pos))')
            for k,r in enumerate(src['register']):
                row(r)
                db.execute('INSERT INTO register_data VALUES(?,?)',(k,r['amount']))
            for col in src['columns']:
                check(len(col['cells'])==len(src['register']),'short column')
                for k,c in enumerate(col['cells']):
                    check(c['cell']==col['id']+str(k+2),'mislocated cell')
                    db.execute('INSERT INTO cols VALUES(?,?,?,?)',(col['id'],k,c['cell'],c['text']))
            options=[col['id'] for col in src['columns']]
            query="""SELECT id FROM cols JOIN register_data USING(pos)
                     GROUP BY id HAVING SUM(cols.value IS NOT register_data.value)=0"""
        else:
            check(kind in ('trace','mirror'),'domain')
            db.execute('CREATE TABLE facts(id TEXT PRIMARY KEY, side TEXT, ref TEXT, sender TEXT, recipient TEXT, t INTEGER)')
            for r in [src['debit'],*src['rivals']]:
                row(r)
                db.execute('INSERT INTO facts VALUES(?,?,?,?,?,?)',
                           tuple(r[k] for k in ('id','side','ref','sender','recipient','second')))
            options=[r['id'] for r in src['rivals']]
            query="""WITH all_facts AS (SELECT * FROM facts JOIN original USING(id))
                     SELECT c.id FROM all_facts d JOIN all_facts c
                     ON d.ref=c.ref AND d.currency=c.currency AND d.minor=c.minor
                     WHERE d.side='debit' AND c.side='credit' AND """ + (
                'd.sender=c.sender AND d.recipient=c.recipient' if kind=='mirror'
                else 'c.recipient=d.sender AND c.t<d.t')
        check(len(options)==len(set(options))>=3,'rivals')
        matches=[x[0] for x in db.execute(query)]
        check(sum(counts.values())==db.execute('SELECT COUNT(*) FROM original').fetchone()[0],'omission')
    check(all(v==100*decimal[k] for k,v in totals.items()),'currency precision')
    return dict(answer=matches[0] if len(matches)==1 else 'unknown',rivals=options,counts=dict(counts),
                totals=dict(totals),kind=kind,source_sha=sha(encode(src).encode()))


def make(seed,blocks=1):
    packets=[]
    labels=[]
    rng=random.Random(seed^0xffa408)
    for src,expected in cases(seed,blocks):
        original=encode(src)
        verified=prove(decode(original))
        check(expected==verified['answer'],'independent disagreement')
        opts=[(k,'Original '+k) for k in verified['rivals']]+[('unknown','No unique match')]
        rng.shuffle(opts)
        for order in (opts,opts[::-1]):
            question=dict(type='choice',instructions=RULES[src['kind']]+END,criteria=dict(order))
            packet=encode(dict(state=original,questions=dict(choice=question)))
            packets.append(packet)
            labels.append(dict(request=sha(packet.encode()),**verified))
    return packets,labels


def audit(packets,labels):
    totals,counts,kinds=Counter(),Counter(),Counter()
    seen=set()
    locations=set()
    check(len(packets)==len(labels)>0 and len(labels)%2==0,'denominator')
    for i,(p,label) in enumerate(zip(packets,labels)):
        x=decode(p)
        src=decode(x['state'])
        actual=prove(src)
        check(dict(request=sha(p.encode()),**actual)==label,'changed evidence')
        q=x['questions']['choice']
        expected={k:'Original '+k for k in actual['rivals']}
        expected['unknown']='No unique match'
        check(set(x)=={'state','questions'} and set(x['questions'])=={'choice'} and
              set(q)=={'type','criteria','instructions'} and q['type']=='choice'
              and q['criteria']==expected and
              q['instructions']==RULES[src['kind']]+END,'incomplete input')
        if i%2==0:
            original=x['state']
            order=list(q['criteria'])
            kinds[actual['kind']]+=1
            totals.update(actual['totals'])
            counts.update(actual['counts'])
            rows=src['register'] if 'register' in src else [src['debit'],*src['rivals']]
            for r in rows:
                check(r['id'] not in seen,'duplicate ID')
                check(r['cell'] and r['cell'] not in locations,'duplicate source position')
                seen.add(r['id'])
                locations.add(r['cell'])
        else:
            check(x['state']==original and list(q['criteria'])==order[::-1],'reversal')
    return dict(original_records=len(seen),tasks=dict(kinds),counts=dict(counts),minor_units=dict(totals),
                packets=len(labels),unknown_required=sum(x['answer']=='unknown' for x in labels))
