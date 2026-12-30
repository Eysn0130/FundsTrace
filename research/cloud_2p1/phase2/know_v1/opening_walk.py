"""Real lifecycles for the opening proof, existing stock policy and unregistered controls."""
from dataclasses import asdict,replace
from decimal import Decimal,localcontext
import json

from ... import chronology
from ...lifecycle import snapshot
from .. import compare,intake
from ..engine import require
from ..fresh import binary,digest
from . import flag_guard,flag_walk,opening_pair

STAGES = ("apply","cold","retire","empty")


def ledger(client,raw,pin,source,stamp):
    from . import opening_admit
    require(pin.case==source.case and pin.upload==source.upload and pin.source==source.digest==digest(raw)
            and opening_admit.frozen(pin.case,pin.upload,raw,"done",pin)==stamp,"unbound readback")
    rows = flag_guard.read(raw)
    proof = json.loads(pin.proof)
    chosen = proof["columns"]["direction"]
    journal = source.records(client)
    current = snapshot(client,pin.case,clocks=True)
    require(len(journal)==len(rows)==current["count"]==len(current["rows"]),"lost or duplicated row")
    observed,seen = [],set()
    totals = {}
    with localcontext() as ctx:
        ctx.prec = 70
        for n,(cells,entry) in enumerate(zip(rows,journal,strict=True),2):
            number = entry["flow_id"]
            require(number and number not in seen and entry["disposition"]=="imported" and
                    entry["reason_code"]=="transaction_valid" and entry["source_row"]==n,"missing original link")
            seen.add(number)
            saved = current["rows"][number]
            clock,amount,_,after,account,unit,prior,_ = cells
            chronology.match(saved,clock)
            incoming = Decimal(after)>Decimal(prior)
            require(abs(Decimal(after)-Decimal(prior))==Decimal(amount) and
                    cells[chosen-1]==("贷" if incoming else "借") and
                    saved["id"]==number and saved["currency"]==unit and saved["amount"]==amount
                    and saved["balance"]==after and saved["raw_self_account"]==account
                    and (saved["raw_payer_account"],saved["raw_payee_account"])==
                    (("",account) if incoming else (account,"")) and not saved["mirror_peer_id"]
                    and saved["sources"]==[dict(source_id=source.upload,source_row=n-1,
                                                sha256=source.digest,source_available=True)],
                    "different signed posting or provenance")
            totals[unit] = totals.get(unit,Decimal(0))+Decimal(saved["amount"])
            observed.append([n,saved["currency"],saved["amount"],saved["balance"],incoming])
    amounts = {k:format(v,".2f") for k,v in totals.items()}
    require(len(current["amounts"])==len(amounts)==2 and proof["evidence"]["totals"]==amounts
            =={v["currency"]:v["amount"] for v in current["amounts"]},"wrong currency total")
    return dict(column=chosen,physical=observed,totals=amounts,ids=sorted(seen))


def apply(client,raw,*,cancel=False):
    from app import db
    from app.services import imports
    from app.services.decisions import import_queue as queue
    from . import opening_admit as permit
    compare.authorization()
    finding = opening_pair.inspect(raw)
    if finding.route!="opening":
        require(not cancel and finding.route in ("stock","hold"),"nonopening pilot")
        observed = flag_walk.apply(client,raw)
        require(observed["adopted"] is (finding.route=="stock"), "changed baseline")
        return dict(route=finding.route,original=observed)
    app = permit.Session(client)
    view,pin = app.preview(raw)
    identity = dict(case=app.case,grant=asdict(pin),original_preview=digest(binary(view)))
    if cancel:
        app.revoke()
        flag_walk.block(lambda:app.post(view,raw,pin),"inactive")
        flag_walk.empty(client,app.case)
        return dict(**identity,route="cancel",adopted=False)
    for field,altered in dict(case=pin.case+1,upload="0"*32,revision="stale",analysis="stale",
                              source="0"*64,last=pin.last-1,member="wrong.csv",fields=(),proof="{}",
                              view="0"*64).items():
        wrong = replace(pin,**{field:altered})
        flag_walk.block(lambda:app.post(view,raw,wrong),"inactive")
        flag_walk.block(lambda:permit.ready(app.case,view,raw,wrong),"stale application grant")
    flag_walk.block(lambda:app.post(view,raw+b"\n",pin),"different request")
    flag_walk.block(lambda:app.post(dict(view,automatic=False),raw,pin),"different request")
    stock = queue.balance_rule
    try:
        with db.transaction():
            permit.ready(app.case,view,raw,pin)
            raise flag_walk.Abort
    except flag_walk.Abort:
        pass
    require(queue.balance_rule is stock and permit.ACTIVE.get() is None and permit.offer(app.case,view,raw)==pin
            and not db.q_raw("select 1 from import_column_decisions where import_id=?",[pin.upload]),
            "failed mapping rollback")
    flag_walk.empty(client,app.case)
    ready,source,stored = app.post(view,raw,pin)
    flag_walk.block(lambda:app.post(view,raw,pin),"inactive")
    request = intake.request(ready)
    flag_walk.repeat(client,source,request)
    result = ledger(client,raw,pin,source,stored)
    try:
        with db.transaction():
            removed = imports.withdraw_source(app.case,source.upload,source.batch)
            require(str(removed["batch_id"])==str(source.batch),"wrong source removed")
            from ..columns_audit import untouched
            untouched(app.case)
            raise flag_walk.Abort
    except flag_walk.Abort:
        pass
    require(ledger(client,raw,pin,source,stored)==result,"withdrawal rollback failed")
    compare.authorization()
    return dict(**identity,route="opening",adopted=True,source=asdict(source),request=request,
                frozen=stored,result=result,rollback=True,repeat=True,stale_fields=10)


def reopen(client,raw,first,stage):
    from app import db
    from app.services.decisions import import_queue as queue
    from .. import columns
    compare.authorization()
    require(stage in STAGES[1:],"unknown phase")
    route = first["route"]
    if route in ("stock","hold"):
        return flag_walk.reopen(client,raw,first["original"],stage)
    case = first["case"]
    if route=="cancel":
        flag_walk.empty(client,case)
        require(not db.q_raw("select 1 from import_column_decisions where import_id=?",[first["grant"]["upload"]]),
                "cancelled decision")
        return dict(stage=stage,empty=True)
    require(route=="opening" and first["adopted"] is True,"unregistered branch")
    pin = columns.Offer(**first["grant"])
    source = intake.Source(**first["source"])
    require(source.case==case==pin.case and source.upload==pin.upload and source.digest==pin.source==digest(raw),
            "unbound cold read")
    if stage=="empty":
        current = first["request"]["ready_revision"]
        require(not queue._live(case,pin.upload,current,pin.source)
                and not queue._live(case,pin.upload,pin.revision,pin.source)
                and source.withdraw(client).status_code==409,"retired or repeated withdrawal")
        flag_walk.empty(client,case)
        return dict(stage=stage,empty=True)
    actual = ledger(client,raw,pin,source,first["frozen"])
    require(binary(actual)==binary(first["result"]),"different cold balances")
    if stage=="cold":
        flag_walk.repeat(client,source,first["request"])
        require(source.withdraw(client,batch=str(int(source.batch)+1)).status_code==409,"accepted stale batch")
        require(ledger(client,raw,pin,source,first["frozen"])==actual,"changed on stale denial")
        return dict(stage=stage,readback=digest(binary(actual)))
    intake.checked(source.withdraw(client))
    flag_walk.empty(client,case)
    return dict(stage=stage,withdrawn=True)
