"""Independent synthetic clearing events. No product, gate, evaluator, prior material or receipt dependency."""
from datetime import datetime,timedelta
from random import Random

HEADER = "交易时间,交易金额,记号甲,余额,本方账号,币种,交易前账面余额,记号乙"
OPEN = ("early_a","early_b","descending_a","descending_b")
BASE = ("later_a","later_b")
HOLD = ("identical","neither","unsafe","short","few","opposed","blank_unit","tied_time",
        "wrong_before","opaque","gap","milli","day","one_side")
CASES = OPEN+BASE+HOLD


def money(cents):
    n = str(cents).zfill(3)
    return n[:-2]+"."+n[-2:]


def events(rng,case,unit,day):
    # Journal signed postings independently of the presentation columns.
    n = 8 if case=="short" else rng.randrange(12,20)
    rising = ([True,False]*n)[:n]
    rng.shuffle(rising)
    if case=="one_side":
        rising = [True]*n
    amounts = rng.sample(range(10,90_000),n)
    current = rng.randrange(10**7,10**9)+(2**54 if unit=="USD" else 0)
    time = day+timedelta(seconds=rng.randrange(2,60))
    ledger = []
    for i,up in enumerate(rising):
        if not (case=="tied_time" and i==4):
            time += timedelta(seconds=rng.randrange(180,790))
        amount = (100+i%4 if case=="few" else amounts[i])
        change = amount if up else -amount
        ledger.append((str(time),unit,current,current+change,change,i))
        current += change
    return ledger


def render(rng,case):
    """A signed book, then a separately selected export with both physical candidates retained."""
    if case not in CASES:
        raise ValueError("unknown exercise")
    day = datetime(2026,1,1,8)+timedelta(days=rng.randrange(300))
    owner = str(rng.randrange(10000,999999)).zfill(10)
    books = {u:events(rng,case,u,day) for u in ("CNY","USD")}
    reversed_book = case.startswith("descending") or case=="later_b"
    ordered = sorted(sum(books.values(),[]),reverse=reversed_book)
    if case=="opposed":
        it = iter(reversed(books["USD"]))
        ordered = [next(it) if e[1]=="USD" else e for e in ordered]
    signal = rng.choice(("CNY","USD"))
    later = rng.randrange(2,len(books[signal])-2)
    active = case in OPEN+BASE
    column = (3 if case.endswith("_a") else 8) if active else None
    document = [HEADER]
    physical = []
    totals = dict(CNY=0,USD=0)
    for stamp,unit,before,after,change,i in ordered:
        if case=="gap" and unit==signal and i==later:
            continue
        sign,other = ("贷","借") if change>0 else ("借","贷")
        left = right = sign
        printed_unit = unit
        initial = money(before)
        amount = money(abs(change))
        if case=="day":
            stamp = stamp.split()[0]
        if case=="opaque":
            left = "J" if change>0 else "D"
            right = "D" if change>0 else "J"
        if unit==signal:
            if i==(0 if case in OPEN else later) and case not in ("identical","neither","opaque"):
                if column==8:
                    left = other
                else:
                    right = other
            if case in ("neither","unsafe") and i==0:
                left = other
                if case=="neither":
                    right = other
            if case=="wrong_before" and i==0:
                initial = money(before+1)
            if case=="blank_unit" and i==later:
                printed_unit = ""
            if case=="milli" and i==later:
                amount += "0"
        document.append(",".join((stamp,amount,left,money(after),owner,printed_unit,initial,right)))
        totals[unit] += abs(change)
        physical.append([len(document),unit,money(abs(change)),money(after),change>0])
    label = dict(family="opening" if case in OPEN else "stock" if active else case,
                 asserted=active,baseline=case in BASE,column=column,physical=physical,
                 totals={k:money(v) for k,v in totals.items()})
    return "\n".join(document)+"\n",label


def draw(seed):
    rng = Random(seed)
    order = list(CASES)
    rng.shuffle(order)
    return [render(rng,case) for case in order]
