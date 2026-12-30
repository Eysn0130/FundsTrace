"""An independent two-sided balance check for one registered synthetic eight-column format.

No role inference. No new source rows. Use every physical flag candidate with
the product's unmodified proof engine, its clock checks and its original floors.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal,localcontext

from ..engine import require
from ..fresh import binary,digest
from . import flag_guard as prior

VERSION = "explicit-both-balances-v1"


@dataclass(frozen=True)
class Finding:
    route: str
    reason: str
    column: int | None = None
    proof: bytes = b""


def controls(rows):
    """Try both candidates on both sides. The before equation runs backward in time."""
    from app import import_balance_proof as chain, table_import
    from app.services.decisions import import_queue as queue
    require((chain.MIN_STEPS,chain.MIN_AMOUNTS)==(20,5), "unregistered balance policy")
    cells = [dict(enumerate(r,1)) for r in rows]
    for r in cells:
        require(table_import._time(r[1])==datetime.fromisoformat(r[1]), "different clock")
    def inverse(value):
        sign = queue._chain_flag(value)
        return {"in":"out","out":"in"}.get(sign)

    def search(before,columns):
        combinations = [chain.Combination(2,None,None,7 if before else 4,col) for col in columns]
        # For adjacent times i and j, opening_i = opening_j - movement_i.
        # This is a comparison key only. The application keeps the literal original time.
        clock = ((lambda r:datetime.max-datetime.fromisoformat(r[1])) if before
                 else (lambda r:table_import._time(r[1])))
        return chain.prove(cells,combinations,money=queue._chain_money,
                           direction=inverse if before else queue._chain_flag,
                           segment=lambda r:(r[5],r[6]),when=clock,timed=lambda _:True)

    result = {}
    for before,name in ((False,"closing"),(True,"opening")):
        both = search(before,prior.FLAGS)
        claims = [search(before,[col]) for col in prior.FLAGS]
        eligible = [p for p in claims if p is not None]
        require(both==(eligible[0] if len(eligible)==1 else None), "lost competing interpretation")
        result[name] = (both,eligible)
    return result


def inspect(raw):
    """Use the stock route if already admitted. Extend only a tied closing-balance chain."""
    original = prior.inspect(raw)
    if original.column is not None:
        require(original.reason=="eligible" and original.column in prior.FLAGS,"unknown prior disposition")
        return Finding("stock",original.reason,original.column,original.evidence)
    if original.reason!="native_unproved":
        return Finding("hold",original.reason)

    from app import import_balance_proof as chain,table_import
    from app.services.decisions import import_queue as queue
    rows = prior.read(raw)
    candidates = prior.prepared(rows)
    if queue.balance_rule(candidates,("direction",),table_import.IDENTITY_PROFILE)[0]:
        return Finding("hold","conflicting_stock")
    if len({r[4] for r in rows})!=1 or {r[5] for r in rows}!={"CNY","USD"}:
        return Finding("hold","unsupported_book")
    streams = defaultdict(list)
    conflicts = {c:[] for c in prior.FLAGS}
    totals = defaultdict(Decimal)
    with localcontext() as ctx:
        ctx.prec = 70
        for index,r in enumerate(rows,2):
            amount,after,before = map(Decimal,(r[1],r[3],r[6]))
            if (amount<=0 or abs(after-before)!=amount
                    or not all(x.is_finite() and x.as_tuple().exponent==-2 for x in (amount,after,before))):
                return Finding("hold","precision")
            streams[r[4],r[5]].append((index,datetime.fromisoformat(r[0]),before,after))
            totals[r[5]] += amount
            for col in prior.FLAGS:
                if r[col-1]!=("贷" if after>before else "借"):
                    conflicts[col].append(index)
        heads = []
        accounts = []
        directions = set()
        for (account,unit),book in sorted(streams.items()):
            ascending = book[0][1]<book[-1][1]
            directions.add(ascending)
            sequence = book if ascending else book[::-1]
            if (not all(a[1]<b[1] and a[3]==b[2] for a,b in zip(sequence,sequence[1:]))
                    or {e[3]>e[2] for e in sequence}!={True,False}):
                return Finding("hold","clock_or_link")
            heads.append(sequence[0][0])
            accounts.append(dict(book=digest(account.encode()),currency=unit,
                                 physical_rows=[event[0] for event in sequence]))
        if len(directions)!=1:
            return Finding("hold","opposed_order")
        if len(rows)-len(streams)<chain.MIN_STEPS or len({r[1] for r in rows})<chain.MIN_AMOUNTS:
            return Finding("hold","threshold")
        clear = [c for c,failed in conflicts.items() if not failed]
        if len(clear)!=1 or not set(sum(conflicts.values(),[]))<=set(heads):
            return Finding("hold","not_an_opening_tie")
        winner, = clear
        checks = controls(rows)
    simultaneous,closing = checks["closing"]
    unique,opening = checks["opening"]
    if simultaneous or len(closing)!=2 or unique is None or len(opening)!=1:
        return Finding("hold","unproved")
    steps = len(rows)-len(streams)
    if ({p.combination.direction for p in closing}!=set(prior.FLAGS)
            or unique.combination.direction!=winner or len({p.order for p in closing})!=1
            or unique.order==closing[0].order
            or not all(p.steps==steps and p.rows==len(rows) and p.amounts>=chain.MIN_AMOUNTS
                       for p in closing+opening)):
        return Finding("hold","different_chains")
    projections = []
    for col in prior.FLAGS:
        stamp,check = prior.projection(rows,col)
        expected = "supported" if col==winner else "withheld"
        require(check["status"]==expected and (col==winner or check.get("reason")=="contradiction"),
                "arithmetic disagreement")
        projections.append(dict(column=col,source=stamp,receipt=digest(binary(check)),conflicts=conflicts[col]))
    evidence = dict(version=VERSION,original=digest(raw),books=accounts,signs=projections,
                    chosen=winner,rows=len(rows),steps=steps,order=closing[0].order,
                    opening_order=unique.order,amounts=unique.amounts,rivals=1,opening_balance=7,
                    totals={k:format(v,".2f") for k,v in totals.items()})
    return Finding("opening","both_balances",winner,binary(evidence))
