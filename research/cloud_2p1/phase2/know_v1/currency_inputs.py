"""New, independent, local synthetic payment-book controls.

Construct the expected projection from the underlying events. The application
receives only the original files. No registered trial supplies an input.
"""
import os
from random import Random

from ... import books
from ..engine import require
from ..fresh import binary,digest,read,save
from . import data

VERSION = "ft2-currency-challenge/1"
LOCAL = data.ROOT/"currency-challenge-v1"
QUESTIONS = LOCAL/"inputs.json"
ANSWERS = LOCAL/"reference.json"


def amount(v):
    require(type(v) is int and v>0,"positive synthetic amount")
    return f"{v//100}.{v%100:02d}"


def render(rng,issue):
    """One payment plus its equal-value rival, or two incompatible currencies."""
    match,rival = rng.sample(range(100000,999999),2)
    x,y = rng.sample(range(1000,9999),2)
    a,b = f"SYN-X-{x:04d}",f"SYN-Y-{y:04d}"
    value = rng.randrange(25,48000)
    day = f"2026-11-{rng.randrange(1,29):02d}"
    mixed = issue=="cross_currency"
    currency = "USD" if not mixed else "CNY"
    order = [match] if mixed else [match,rival]
    rng.shuffle(order)
    if issue=="tail":
        order = [match,rival]
    # Truth precedes serialization. A blank or unknown unit defeats the whole bundle.
    source = rng.randrange(2)
    dest = 1-source
    peer_row = 2+order.index(match)
    row = 2
    bad = None
    if issue=="payer":
        bad = source,row
    elif issue=="payee":
        bad = dest,peer_row
    elif issue in ("tail","unsupported"):
        bad = dest,2+order.index(rival)
    elif issue not in ("complete","cross_currency"):
        raise ValueError("unknown control")
    if bad:
        reference = dict(decision="pending",coordinate=list(bad),reason=(
            "unsupported_unit" if issue=="unsupported" else "missing_unit"))
    else:
        totals = {"CNY":amount(value),"USD":amount(value)} if mixed else {"USD":amount(2*value)}
        remaining = {"USD":amount(value*len(order))} if dest else {currency:amount(value)}
        reference = dict(decision="mixed" if mixed else "reciprocal",totals=totals,
                         remaining=remaining,amount=amount(value),rows=1+len(order),
                         folds=[] if mixed else [[[source,row],[dest,peer_row]]],
                         other=[] if mixed else [[dest,2+order.index(rival)]])

    def posting(m,n,event):
        payer = m==source
        code = currency if payer else "USD"
        if bad==(m,n):
            code = "ZZZ" if issue=="unsupported" else ""
        return books.Posting(day+(" 11:07:01" if payer else f" 11:07:{n:02d}"),
                             a if payer else b,b if payer else a,"借" if payer else "贷",
                             amount(100000-value if payer else (n-1)*value),
                             f"SYN-TX-{event}",f"SYN-REF-{event}",code,amount(value))

    batch = [None,None]
    batch[source] = [posting(source,2,match)]
    batch[dest] = [posting(dest,n,event) for n,event in enumerate(order,2)]
    return [books.csv(side).decode() for side in batch],reference


def create():
    LOCAL.mkdir(mode=0o700,exist_ok=False)
    rng = Random(int.from_bytes(os.urandom(32),"big"))
    cases = ["complete","payer","payee","tail","unsupported","cross_currency"]
    rng.shuffle(cases)
    examples = [render(rng,case) for case in cases]
    inputs,expected = map(list,zip(*examples,strict=True))
    require(len({digest(binary(x)) for x in inputs})==len(inputs)==6,"duplicate trial")
    save(QUESTIONS,inputs)
    save(ANSWERS,dict(salt=os.urandom(32).hex(),truth=expected))
    return links()


def links():
    require(LOCAL.resolve()==LOCAL and not LOCAL.is_symlink(),"unexpected storage")
    return dict(schema=VERSION,positions=6,inputs=digest(QUESTIONS.read_bytes()),
                truth=digest(ANSWERS.read_bytes()),activation=False,production=False,synthetic_only=True)


def packets(registered):
    require(registered["schema"]==VERSION and digest(QUESTIONS.read_bytes())==registered["inputs"],
            "different test inputs")
    rows = read(QUESTIONS)
    require(len(rows)==registered["positions"]==6 and all(len(pair)==2 for pair in rows),"wrong population")
    return [tuple(x.encode() for x in pair) for pair in rows]


def reference(registered):
    require(registered==links(),"changed commitment")
    return read(ANSWERS)["truth"]
