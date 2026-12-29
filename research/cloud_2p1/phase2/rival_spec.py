"""Conflicting third book arriving before and after a verified issuer write.

An extra credit has the same declared reference but a different local serial
and clock. No amount or payment is removed while the conflict is active.
"""
from dataclasses import asdict, replace
from decimal import Decimal
from pathlib import Path
import subprocess
import sys

from . import candidate, composition, fresh, intake
from .engine import require


def inputs():
    from .adversaries import wide
    from .fixtures import carriers
    books, truth = wide(904335,4,2,balances=False)
    credits, debits = books
    rival = replace(credits[2],stamp="2024-03-01 00:00:40",serial="SYN-TX-000097")
    require(all(x.serial!=rival.serial for x in credits) and rival.ref == debits[0].ref, "invalid control")
    return (carriers("issuer",books),carriers("issuer",(*books,(rival,))),truth,Decimal(rival.amount))


def check_books(service, sources, *, settled):
    from app import db
    from .issuer_audit import examine
    first, extra, truth, amount = inputs()
    source = first if len(sources)==2 else extra
    _, audit = examine(service.client,source,sources)
    rows = 5 if len(sources)==2 else 6
    require(audit["rows"]==rows and not audit["reversed"] and not db.q_raw(
        "select 1 from mirror_decisions where case_id=?",[sources[0].case]), "issuer census changed")
    if settled:
        require(audit["folds"] == [[truth["payer"],truth["receiver"]]]
                and audit["other"]==[[0,2],[0,3],[0,5]], "wrong winner or exclusion")
        gross = truth["total"]
    else:
        require(not audit["folds"], "live conflict folded")
        gross = format(amount*rows,".2f")
    require(audit["totals"] == [{"currency":"USD","amount":gross}], "missing or duplicate payment")
    print("verified",rows,"observations",int(settled),"folds",flush=True)


def reject(service, sources):
    from . import issuer, ordinary
    from .inventory import Incomplete
    case = sources[0].case
    for scope in (sources,sources[:2],sources[1:],sources[::2]):
        require(not issuer.offer(case,scope) and not ordinary.pair(case,scope), "omitted live credit")
        try:
            result = service.same_payment(case,scope)
        except Incomplete:
            result = None
        require(result is None, "obsolete scope visible")
    try:
        active = service.read(case,"issuer")
    except Incomplete:
        active = None
    require(active is None,"obsolete ruling")
    check_books(service,sources,settled=False)


def warm(service, folder):
    from . import issuer, issuer_audit
    case = service.create_case()
    first,extra,_,_ = inputs()
    sources = tuple(service.register(case,raw,f"original{i}.csv") for i,raw in enumerate(first.bodies))
    require(all(sources), "ordinary automatic intake required")
    grant = issuer.offer(case,sources)
    require(grant, "full group grant missing")
    check_books(service,sources,settled=False)
    conflict = service.register(case,extra.bodies[-1],"other.csv")
    require(conflict, "new rival missing")
    issuer_audit.refuse(case,grant)
    reject(service,(*sources,conflict))
    service.withdraw(case,conflict)
    issuer_audit.refuse(case,grant)
    current = issuer.offer(case,sources)
    require(current and current.revision!=grant.revision,"obsolete grant restored")
    decided = service.same_payment(case,sources)
    require(decided and service.same_payment(case,sources)==decided, "idempotence")
    check_books(service,sources,settled=True)
    second = service.register(case,extra.bodies[-1],"other.csv")
    require(second and second.batch!=conflict.batch, "source operation reused")
    issuer_audit.refuse(case,current)
    reject(service,(*sources,second))
    fresh.save(folder/"growth.json",[asdict(s) for s in (*sources,second)])


def run(folder,stage):
    with candidate.session(folder) as service:
        if stage=="warm":
            return warm(service,folder)
        from ..lifecycle import snapshot
        sources = tuple(intake.Source(**d) for d in fresh.read(folder/"growth.json"))
        case = sources[0].case
        if stage=="cold":
            reject(service,sources)
            service.withdraw(case,sources[-1])
            require(service.read(case,"issuer"), "original proof not restored")
            check_books(service,sources[:2],settled=True)
            for source in sources[:2]:
                service.withdraw(case,source)
        else:
            require(stage=="empty","wrong test stage")
        require(not service.read(case,"issuer") and snapshot(service.client,case)["count"]==0,
                "payment or rule survived withdrawal")
        print(stage,"empty",flush=True)


def main():
    sys.path.insert(0,str(Path.cwd()/"tests"))
    if len(sys.argv)==3:
        name,phase=sys.argv[1:]
        require(phase in ("warm","cold","empty"),"stage")
        run(composition.RUNS/name,phase)
        return
    folder=composition.create()
    print("growth",folder.name,flush=True)
    for phase in ("warm","cold","empty"):
        subprocess.run([sys.executable,"-B","-u","-m",__spec__.name,folder.name,phase],check=True)


if __name__=="__main__":
    main()
