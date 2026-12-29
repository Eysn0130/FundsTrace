"""Independent synthetic evidence receipts. No formal write path or production DB."""
from collections import Counter
from contextlib import closing
from decimal import Decimal
import re
import sqlite3

from worker import CLOCK, check, decode, encode, sha


def units(text):
    # Synthetic source cells are already stored DECIMAL(18,2) values.
    check(type(text) is str and re.fullmatch(r'-?(0|[1-9][0-9]{0,15})\.[0-9]{2}',text),'lossy amount')
    value=int(text.replace('.',''))
    check(Decimal(text)*100==value,'independent scaled amount')
    return value


def reconcile(source):
    raw=decode(source)
    ref,currency,amount=raw['target']
    target=units(amount)
    counts=Counter()
    totals=Counter()
    unique=set()
    locations=set()
    candidates=[]
    for row in raw['rows']:
        check(set(row)=={'id','cell','ref','ccy','amount'},'source shape')
        rid,cell=row['id'],row['cell']
        check(type(rid) is str and rid and type(cell) is str and cell
              and rid not in unique and cell not in locations,'record identity')
        value=units(row['amount'])
        cur=row['ccy']
        check(cur is None or type(cur) is str,'currency')
        unique.add(rid)
        locations.add(cell)
        counts[cur or '']+=1
        totals[cur or '']+=value
        if (ref and currency and row['ref']==ref and cur==currency and value==target):
            candidates.append(rid)
    check(len(unique)>=2,'no competing scope')
    return dict(counts=dict(counts),minor=dict(totals),rivals=sorted(unique),
                exact=candidates[0] if len(candidates)==1 else 'unknown',source_sha=sha(source.encode()))


class Evidence:
    """One synthetic authority. Reopen by file to exercise restart and readback."""
    def __init__(self,path=':memory:'):
        self.db=sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS states (
              sid INTEGER PRIMARY KEY, epoch INTEGER NOT NULL, binding TEXT UNIQUE,
              source TEXT, live INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS receipts (
              id TEXT PRIMARY KEY, binding TEXT NOT NULL, detail TEXT NOT NULL);
        """)

    def close(self):
        self.db.close()

    def bind(self,s,source):
        check(s['epoch']>0 and s['grant']>0 and s['revision']>0,'unbound')
        reconcile(source)
        with self.db:
            result=self.db.execute("""INSERT INTO states VALUES(?,?,?,?,1)
                ON CONFLICT(sid) DO UPDATE SET epoch=excluded.epoch,binding=excluded.binding,
                  source=excluded.source,live=1 WHERE states.epoch<excluded.epoch""",
                (s['session'],s['epoch'],encode(s),source))
            check(result.rowcount==1,'stale binding')

    def revoke(self,s):
        with self.db:
            check(self.db.execute('UPDATE states SET live=0 WHERE binding=? AND live=1',
                                  (encode(s),)).rowcount==1,'stale withdrawal')

    def _source(self,s):
        row=self.db.execute('SELECT source FROM states WHERE binding=? AND live=1',
                            (encode(s),)).fetchone()
        check(row is not None,'stale scope')
        return row[0]

    def read(self,s,identity):
        original=self._source(s)
        row=self.db.execute('SELECT detail FROM receipts WHERE id=? AND binding=?',
                            (identity,encode(s))).fetchone()
        check(row and decode(row[0])['proof']==reconcile(original),'receipt readback')
        return decode(row[0])

    def record(self,s,packet,proposal,request,responses):
        start=CLOCK()
        check(request==sha(packet.encode()),'different request')
        x=decode(packet)
        check(len(responses)>=2 and len(set(responses))==len(responses)
              and all(re.fullmatch(r'[a-f0-9]{64}',digest) for digest in responses),'reply provenance')
        identity=sha(encode([s,request]).encode())
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            original=self._source(s)
            check(original==x['state'],'evidence changed')
            proof=reconcile(original)
            options=x['questions']['choice']['criteria']
            check(set(options)=={*proof['rivals'],'unknown'},'missing rival')
            check(proposal in options,'foreign proposal')
            detail=dict(proof=proof,proposal=proposal,consistent=proposal==proof['exact'],
                        request=request,responses=responses,adopted=False,status='unresolved')
            changed=self.db.execute('INSERT OR IGNORE INTO receipts VALUES(?,?,?)',
                                    (identity,encode(s),encode(detail))).rowcount
            check(self.read(s,identity)==detail,'idempotence conflict')
        check(self.read(s,identity)==detail,'post-commit mismatch')
        return dict(identity=identity,consistent=detail['consistent'],inserted=bool(changed),
                    readback_ms=(CLOCK()-start)/1e6,proof=proof,status='unresolved')


def unchanged_rows(before,after):
    # All synthetic rivals are retained, including partial/ambiguous mirror candidates.
    return Counter(map(encode,before))==Counter(map(encode,after))


def replay(root,name):
    from driver import scope
    from score import freeze_check,read_run,gate,dist
    packets,truth,_=freeze_check(root)
    _,votes=read_run(root/name,packets,truth)
    timings=[]
    consistent,proposals=0,0
    with closing(Evidence()) as ledger:
        for i,(p,label,pair) in enumerate(zip(packets,truth,votes)):
            s=scope(1,case=i//2+1,epoch=i+1)
            ledger.bind(s,decode(p)['state'])
            routed=gate(*pair)=='proposal'
            proposals+=int(routed)
            proposal=pair[0]['choice'] if routed else 'unknown'
            receipt=ledger.record(s,p,proposal,label['request'],[x['digest'] for x in pair])
            check(receipt['inserted'] and receipt['proof']['exact']==label['answer'],'independent readback')
            check(receipt['proof']['minor']=={k:int(Decimal(v)*100) for k,v in label['totals'].items()},
                  'currency totals')
            timings.append(receipt['readback_ms'])
            consistent+=int(routed and receipt['consistent'])
        count=ledger.db.execute('SELECT COUNT(*) FROM receipts').fetchone()[0]
        check(count==len(packets),'dropped evidence')
    return dict(synthetic_receipts=count,proposals=proposals,consistent_proposals=consistent,
                adoptions=0,settled=0,unresolved=count,readback_ms=dist(timings))
