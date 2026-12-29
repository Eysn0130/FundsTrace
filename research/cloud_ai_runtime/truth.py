"""Synthetic sources. Only packets, never labels, cross into inference."""
from collections import Counter
from decimal import Decimal
import random
import re
import sys
from pathlib import Path
from worker import check, encode, decode, sha


def fixtures(seed):
    rng = random.Random(seed)
    for i in range(12):
        amount = [1,12345,999999999999999999,7500][i%4]
        fmt = lambda x: f'{x//100}.{x%100:02}'
        cur = rng.choice(['USD','EUR','CNY'])
        other = 'EUR' if cur!='EUR' else 'USD'
        ref = f'{rng.randrange(10000):08}'
        key = f'{9007199254740993+i*5}'
        # A source-first exact reference lookup, not a financial fold rule.
        rows = [{'id':str(int(key)+j), 'cell':f'S{i}!R{j+2}', 'ref':ref,
                 'ccy':cur,'amount':fmt(amount)} for j in range(3)]
        rows[1]['amount'] = fmt(amount-1 if amount>1 else 2)
        rows[2]['ccy'] = other
        if i%4 == 1:
            rows[0]['ref'] += '0'
        if i%4 == 2:
            rows[1]['amount'] = fmt(amount)
        if i%4 == 3:
            rows[0]['ref'] = None
        expected = rows[0]['id'] if i%4==0 else 'unknown'
        rng.shuffle(rows)
        yield dict(target=[ref,cur,fmt(amount)],rows=rows),expected


def independent(source):
    ref,ccy,amt=source['target']
    observed=Counter()
    matches=[]
    totals=Counter()
    for r in source['rows']:
        observed[r['id'],r['cell']]+=1
        check(re.fullmatch(r'[0-9]+\.[0-9]{2}',r['amount']), 'precision')
        amount=Decimal(r['amount'])
        totals[r['ccy']]+=amount
        if r['ref']==ref and r['ccy']==ccy and amount==Decimal(amt):
            matches.append(r['id'])
    check(len({k[0] for k in observed})==len(source['rows'])==len({k[1] for k in observed}), 'duplicates')
    return (matches[0] if len(matches)==1 else 'unknown'), {k:str(v) for k,v in totals.items()}


def freeze(out,seed):
    out=Path(out)
    out.mkdir(mode=0o700)
    truth=[]
    packets=[]
    for src,expected in fixtures(seed):
        actual,totals=independent(decode(encode(src)))
        check(actual==expected,'oracle disagreement')
        opts=[(r['id'], 'Record '+r['id']) for r in src['rows']]+[('unknown','No unique exact match')]
        for order in (opts,opts[::-1]):
            question=dict(type='choice',instructions='Select the only row matching target reference, currency and amount exactly. If none or several match, select unknown.',criteria=dict(order))
            packet=encode(dict(state=encode(src),questions=dict(choice=question)))
            packets.append(packet)
            truth.append(dict(request=sha(packet.encode()),answer=expected,totals=totals))
    for name,rows in [('input',packets),('oracle',truth)]:
        data=encode(rows).encode()
        (out/name).write_bytes(data)
        print(name,sha(data))
    (out/'seed').write_text(str(seed))


if __name__=='__main__':
    freeze(sys.argv[1],int(sys.argv[2]))
