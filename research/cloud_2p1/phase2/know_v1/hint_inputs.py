"""Open synthetic examples for one narrow diagnostic. No trial inputs, learned facts or model outputs."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, localcontext

from ..engine import require
from ..fresh import binary, digest
from . import flag_guard as guard

# The first two files differ at the chronologically first entry in one stream.
# In one order it is the last physical data row. The timed controls disagree
# only at a later movement, always with a readable prior statement row.
CASES = ("first_left","first_right","later_left","later_right","both_first","identical","codes","date_only")
EXPECTED = {"first_left":3,"first_right":8,"later_left":3,"later_right":8}
LENGTH = 9


def money(cents):
    require(type(cents) is int and cents>=0, "bad monetary unit")
    return f"{cents//100}.{cents%100:02d}"


def events(position,unit):
    """An ordered clearing stream in integer minor units, before printing the competing columns."""
    p = CASES.index(position)+1
    post = 100_000_000+p*373 if unit=="CNY" else 2**54+p*193
    for i in range(LENGTH):
        when = datetime(2026,3,p,10,int(unit=="USD"))+timedelta(minutes=4*i)
        amount = 67*(i+1)+p*41+int(unit=="USD")
        signed = -amount if (i+p+int(unit=="USD"))%3==1 else amount
        yield when,signed,post,post+signed
        post += signed


def fixture(position):
    by_unit = {}
    for unit in ("CNY","USD"):
        printed = []
        for i,(when,signed,start,end) in enumerate(events(position,unit)):
            sign,other = ("贷","借") if signed>0 else ("借","贷")
            left = right = sign
            if unit=="USD":
                if (position,i) in (("first_left",0),("later_left",5),("both_first",0)):
                    right = other
                if (position,i) in (("first_right",0),("later_right",5),("both_first",0),("date_only",5)):
                    left = other
            masked = position=="codes"
            if masked:
                left = "J" if i%2 else "D"
                right = "D" if i%2 else "J"
            stamp = str(when.date() if position=="date_only" else when)
            printed.append([stamp,money(abs(signed)),left,"" if masked else money(end),
                            str(42+CASES.index(position)).zfill(10),unit,"" if masked else money(start),right])
        by_unit[unit] = printed
    if position in ("first_left","later_right","both_first"):
        by_unit["USD"].reverse()
    body = [guard.HEADER]
    for pair in zip(by_unit["CNY"],by_unit["USD"],strict=True):
        body.extend(pair)
    return ("\n".join(",".join(fields) for fields in body)+"\n").encode()


def verify(position,body):
    """Separate Decimal check over physical cells including both opening rows and every rival."""
    require(body==fixture(position),"different public material")
    rows = guard.read(body)
    require(len(rows)==2*LENGTH and len({r[4] for r in rows})==1,"bad inventory")
    streams = defaultdict(list)
    totals = defaultdict(Decimal)
    conflicts = {k:[] for k in guard.FLAGS}
    with localcontext() as ctx:
        ctx.prec = 70
        for idx,row in enumerate(rows,2):
            when,amount,left,after,_,unit,before,right = row
            value = Decimal(amount)
            require(value>0 and value.as_tuple().exponent==-2,"lost cent")
            totals[unit] += value
            if position=="codes":
                require(not before and not after and {left,right}=={"J","D"},"leaking sign")
                # The printed tokens can denote either class. No polarity from this file.
                streams[unit].append((when,value,left,right))
                continue
            pre,post = Decimal(before),Decimal(after)
            require(abs(post-pre)==value and all(v.as_tuple().exponent==-2 for v in (pre,post)),
                    "bad source movement")
            streams[unit].append((when,pre,post,idx))
            for column in guard.FLAGS:
                if row[column-1]!=("贷" if post>pre else "借"):
                    conflicts[column].append(idx)
        require(set(streams)=={"USD","CNY"} and all(len(v)==LENGTH for v in streams.values()),
                "lost currency or observation")
        for unit,book in streams.items():
            if position=="codes":
                # Two feasible, opposite signed histories, both preserving every observed amount.
                for polarity in ("J","D"):
                    balance = Decimal(10000)
                    for _,amount,left,right in book:
                        balance += amount if left==polarity else -amount
                        require(balance>0 and left!=right,"infeasible history")
            elif position!="date_only":
                ordered = sorted(book)
                require(all(a[0]<b[0] and a[2]==b[1] for a,b in zip(ordered,ordered[1:])),
                        "unreconciled stream")
                require(sum((v[2]-v[1] for v in ordered),Decimal(0))==ordered[-1][2]-ordered[0][1],
                        "chain drift")
    valid = [k for k in guard.FLAGS if not conflicts[k]]
    supported = valid[0] if len(valid)==1 and position not in ("codes","date_only") else None
    require(supported==EXPECTED.get(position),"unexpected independent disposition")
    if position.startswith("first_") or position=="both_first":
        earliest = min(streams["USD"])[3]
        require(set(sum(conflicts.values(),[]))=={earliest},"not an opening difference")
    reason = dict(codes="no_balances",date_only="unordered",both_first="contradiction",
                  identical="ambiguous").get(position,"physical_unique")
    return dict(source=digest(body),rows=len(rows),basis=reason,unique=supported,
                conflicts=None if position=="codes" else [conflicts[k] for k in guard.FLAGS],
                amounts={k:str(v) for k,v in sorted(totals.items())})


def controls():
    reviewed = [verify(k,fixture(k)) for k in CASES]
    require(len({r["source"] for r in reviewed})==len(CASES)==8,"duplicate source")
    return digest(binary(reviewed))


if __name__=="__main__":
    print("RESULT",controls())
