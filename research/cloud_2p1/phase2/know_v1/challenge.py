"""Independent full-document challenge of proposals. Read-only, never an adoption grant.

The synthetic native bank contract declares posting markers, direction and the event namespace.
Local serials, proximity and a memo by themselves never identify a payment. Trace ranges assume
fungible units and a complete strictly ordered same-day ledger, with no spending priority.
"""
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
import re
import unicodedata

from ..engine import require

IMPORT = "交易时间,交易金额,发生标记,余额,本方账号,币种,交易前账面余额"
PAIR = ("交易时间,本方账号,对方账号,借贷标志,交易金额,余额,币种,交易流水号,参考号机构,参考号渠道,参考号业务域,"
        "跨账簿事件参考号,本方户名,对方户名,摘要")
LEDGER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要"
CODES = {"CNY","USD"}
REGISTER = ("SYN-BANK","SYN-CLEAR","SYN-PAY")
COURSE = "native-original-challenge/1"


class Insufficient(ValueError):
    pass


def check(condition, reason):
    if not condition:
        raise Insufficient(reason)


def book(body, header):
    check(type(body) is bytes and 0 < len(body) <= 65536, "input_limit")
    doc = body.decode("utf-8")
    check(doc == unicodedata.normalize("NFC",doc) and doc.endswith("\n") and '"' not in doc and
          all(c == "\n" or c.isprintable() for c in doc), "unsafe_structure")
    name, *records, _ = doc.split("\n")
    check(header == name and 1 <= len(records) <= 100, "columns")
    entries = [row.split(",") for row in records]
    check(all(len(r) == len(header.split(",")) and all(cell == cell.strip() for cell in r)
              for r in entries), "unequal_width")
    return entries


def cents(cell, *, positive=False):
    check(re.fullmatch(r"(?:0|[1-9][0-9]{0,13})\.[0-9]{2}",cell), "money_or_balance_missing")
    x = int(Decimal(cell)*100)
    check(not positive or x>0,"nonpositive")
    return x


def money(units):
    require(type(units) is int and units >= 0, "invalid bound")
    return f"{units//100}.{units%100:02d}"


def when(value):
    try:
        stamp = datetime.strptime(value,"%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise Insufficient("clock") from None
    check(str(stamp)==value, "clock")
    return stamp


def number(value):
    check(re.fullmatch("[0-9]{4,24}",value) and value.strip("0"), "missing_identity")
    return value


def memo(value):
    # Strictly supplemental context. No vocabulary can grant the scoped event or prove origin of funds.
    check(re.fullmatch(r"[一-鿿0-9 ]{1,80}",value) and not re.search(
        "冲|退|撤|取消|失败|未成|拒|作废|待|调账|费用|手续费|冻结|挂账|垫付|更正|利息",value),
        "adverse_or_uninterpretable_remark")


def direction(sample):
    check(len(sample.bodies)==1 and not sample.ids and not sample.manifest, "carrier")
    rows = book(sample.bodies[0],IMPORT)
    ledgers, totals = defaultdict(list), Counter()
    signs = []
    for n,(stamp,amount,flag,post,owner,code,start) in enumerate(rows,2):
        check(code in CODES and flag in ("借","贷"), "unverified_polarity")
        before, after, units = cents(start),cents(post),cents(amount,positive=True)
        delta = after-before
        check(delta == (units if flag == "贷" else -units), "contradictory_movement")
        ledgers[number(owner),code].append((when(stamp),before,after,delta,n))
        totals[code] += units
        signs.append([n,owner,code,flag,amount,post])
    for parts in ledgers.values():
        if parts[0][0] > parts[-1][0]:
            parts.reverse()
        check(len(parts)>=3 and {row[3]>0 for row in parts[1:]}=={False,True}, "insufficient_transitions")
        check(all(a[0]<b[0] and a[2]==b[1] for a,b in zip(parts,parts[1:])), "broken_book")
    # Every other physical field is tested against the same movements.
    alternatives = [i+1 for i,cells in enumerate(zip(*rows,strict=True))
                    if list(cells) == [entry[3] for entry in signs]]
    check(alternatives == [3],"competing_columns")
    return dict(claim="direction",column=3,extent=len(rows)),dict(rows=signs,columns=7,
           totals={k:money(n) for k,n in totals.items()},books=len(ledgers),consistent=alternatives)


def issuer(sample):
    check(len(sample.bodies)==2 and len(set(sample.bodies))==2 and not sample.ids and not sample.manifest, "books")
    observed = []
    for index,raw in enumerate(sample.bodies):
        for n, row in enumerate(book(raw,PAIR),2):
            stamp,owner,peer,side,amount,post,cur,local,bank,channel,domain,ref,name,other,note = row
            check(all(re.fullmatch("SYN-[A-Z]-[0-9]{4}",v) for v in (owner,peer))
                  and name=="Holder-"+owner and other=="Holder-"+peer and owner!=peer,
                  "unnamed_or_same_party")
            check(cur in CODES and side in ("借","贷"), "currency_or_side")
            units = cents(amount,positive=True)
            memo(note)
            check((bank,channel,domain)==REGISTER and re.fullmatch("SYN-REF-[1-9][0-9]{5}",ref)
                  and local=="SYN-TX-"+ref[8:], "event_not_declared")
            observed.append(((index,n),when(stamp),owner,peer,side,units,cents(post) if post else None,cur,ref))
    pay = [x for x in observed if x[4]=="借"]
    credits = sorted((x for x in observed if x[4]=="贷"),key=lambda x:x[1])
    check(len(pay)==1 and len(credits)>=2 and len({c[-1] for c in credits})==len(credits), "duplicated_event")
    place,clock,owner,other,_,units,_,cur,ref = pay[0]
    check(all(c[0][0]!=place[0] and c[2:4]==(other,owner) and c[5]==units and c[7]==cur and
              clock <= c[1] and (c[1]-clock).total_seconds()<=120 for c in credits), "unresolved_rival")
    check(all(a[1]<b[1] for a,b in zip(credits,credits[1:])), "ambiguous_order")
    if any(c[6] is not None for c in credits):
        check(all(c[6] is not None and c[6]>=units for c in credits)
              and all(a[6]+units==b[6] for a,b in zip(credits,credits[1:])), "credit_balances")
    selected = [c for c in credits if c[8]==ref]
    check(len(selected)==1, "not_unique")
    others = sorted(list(c[0]) for c in credits if c[8]!=ref)
    result = dict(claim="event",payer=list(place),receiver=list(selected[0][0]),currency=cur,amount=money(units))
    result["rival" if len(others)==1 else "rivals"] = others[0] if len(others)==1 else others
    return result,dict(positions=len(observed),columns=15,exclude=others,authority=list(REGISTER),
                       reference_column=12,totals={cur:money(units*len(credits))})


def window(sample):
    check(len(sample.bodies)==1 and sample.ids == sample.manifest and len(sample.ids) == len(set(sample.ids))
          and 2<=len(sample.ids)<=24 and all(number(x) for x in sample.ids),"window_manifest")
    rows = book(sample.bodies[0],LEDGER)
    check(len(rows)==len(sample.ids)+1, "unexplained_posting")
    holder,cur=rows[0][1],rows[0][7]
    names, uses, clocks, balances = {}, [], [], []
    for i,(stamp,owner,title,peer,party,side,amount,code,post,note) in enumerate(rows):
        memo(note)
        check(owner==holder and owner!=peer and code==cur and cur in CODES, "mixed_ledger")
        for key,label in ((owner,title),(peer,party)):
            check(label and names.setdefault(number(key),label)==label, "party_conflict")
        check(side==("进" if i==1 else "出"), "extra_inflow_or_refund")
        clocks.append(when(stamp))
        balances.append(cents(post))
        units = cents(amount,positive=True)
        if i:
            check(balances[-2]+(units if i==1 else -units)==balances[-1], "contradictory_balance")
            if i==1:
                principal = units
            else:
                uses.append(units)
    check(all(a<b for a,b in zip(clocks,clocks[1:])) and clocks[0].date()<clocks[1].date()
          and len({t.date() for t in clocks[1:]})==1,"window_clock")
    opening = balances[0]
    check(opening>0 and balances[-1]>0 and principal+opening>=sum(uses), "not_mixed_range")

    def interval(total):
        low,high = max(total-opening,0),min(total,principal)
        check(low<=high,"impossible_range")
        return [money(low),money(high)]
    return dict(claim="range",opening=money(opening),currency=cur,joint=interval(sum(uses)),
                bounds=[interval(u) for u in uses]),dict(principal=money(principal),columns=10,
                prior_row=2, observations=len(rows), debits=list(map(money,uses)), manifest=list(sample.ids))


def inspect(sample):
    identity = sample.identity()
    action = dict(direction=direction,issuer=issuer,window=window)[sample.kind]
    result = dict(version=COURSE,source=identity,physical_rows=sum(len(s.splitlines())-1 for s in sample.bodies))
    try:
        claim,evidence = action(sample)
    except Insufficient as err:
        return dict(**result,conclusion={"claim":"unknown"},reason=str(err))
    return dict(**result,conclusion=claim,evidence=evidence)
