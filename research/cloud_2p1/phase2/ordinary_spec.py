"""Exercise native-only decisions through the same isolated consumer as the extensions."""
from dataclasses import replace
from decimal import Decimal
import subprocess
import sys

from . import candidate, composition, fresh, intake
from .engine import require

KINDS = ("payer","direct","native_range","subset","broken")


def ledger(kind):
    from ..windows import Line, Window
    from .fixtures import carriers
    ids = tuple(str(9081552347570921 + i) for i in range(4))
    opening, incoming, outgoing = {
        "direct": (0,12,[4,5,3]), "native_range":(7,11,[4,4,4]),
        "subset": (6,11,[4,11,2]), "broken":(6,11,[4,11,2])}[kind]
    after = opening
    rows = []
    for i, value in enumerate([incoming,*outgoing]):
        after += value if i==0 else -value
        balance = after + int(kind == "broken" and i == 3)
        rows.append(Line(ids[i], f"2026-04-26 15:0{i}:30",value,balance,"SYN-"+"HJKL"[i],"USD"))
    return carriers("window",Window(opening,tuple(rows),ids,"USD"))


def one(client,case,kind,stage):
    from app import db
    from . import adversaries, fixtures, ordinary, routes, scopes
    from .inventory import Incomplete
    from ..lifecycle import snapshot

    if kind == "payer":
        sample = fixtures.carriers("issuer",adversaries.wide(514035,1,0)[0])
        sources = tuple(client.register(case,raw,f"book{i}.csv") for i,raw in enumerate(sample.bodies))
        require(sources and all(sources), "automatic registration")
        result = client.same_payment(case,sources)
        require(result and result == client.read(case,"issuer") and isinstance(result.receipt,ordinary.Fold),
                "no symmetric native pair")
        view = snapshot(client.client,case)
        require(view["count"] == 2 and sorted(v["mirror_role"] for v in view["rows"].values())
                == ["folded","kept"] and len(view["amounts"]) == 1, "registration not folded")
        paid = Decimal(next(iter(view["rows"].values()))["amount"])
        require(view["amounts"] == [{"currency":"USD","amount":format(paid,".2f")}], "duplicate payment")
        require(client.same_payment(case,sources[:1]) is None and client.same_payment(case,sources) == result,
                "wrong repeat census")
        return sources

    sample = ledger(kind)
    src = client.register(case,sample.bodies[0],"original.csv")
    require(src, "not automatic")
    if stage == "apply":
        owner = sample.bodies[0].decode().splitlines()[1].split(",")[1]
        intake.checked(client.client.post("/api/main-accounts",json={"case_id":case,"account":owner}))
    ids = sample.ids
    if kind in ("direct","native_range") and stage=="apply":
        permit = ordinary.offer(case,src,ids,ids)
        require(permit, "no native authorization")
        try:
            ordinary.adopt(case,replace(permit,revision=""))
        except Incomplete as error:
            require(str(error)=="stale native trace grant","wrong refusal")
        else:
            raise ValueError("stale adoption")
        class Rollback(Exception):
            pass
        try:
            with db.transaction():
                ordinary.adopt(case,permit)
                raise Rollback
        except Rollback:
            pass
        require(not scopes.get(case,ordinary.POLICY) and not db.q_raw(
            "select 1 from trace_requests where case_id=?",[case]),"native rollback failed")
    require(client.trace_window(case,src,ids[:-1],ids) is None, "missing competitor")
    result = client.trace_window(case,src,ids,ids)
    print("read",kind,stage,flush=True)
    require(result == client.read(case,"window") == client.trace_window(case,src,ids,ids),"trace drift")
    require(client.trace_window(case,src,ids,ids[::-1]) is None,"foreign order")
    graph = intake.checked(client.client.get("/api/graph",params={"case_id":case}))
    requests = db.q_raw("select anchor_id from trace_requests where case_id=?",[case])
    if kind=="broken":
        require(result is None and not graph["tracked_ids"] and not requests,"broken balance settled")
    else:
        require(result and len(requests)==1 and not graph["trace_pending"], "no final answer")
        tracked = set(map(int,graph["tracked_ids"]))
        if kind=="subset":
            require(isinstance(result.receipt,dict) and result.receipt["result"]=="range"
                    and len(result.receipt["row_ids"])==3 and scopes.get(case,routes.POLICY)
                    and not scopes.get(case,ordinary.POLICY),"wrong subset rule")
        else:
            require(isinstance(result.receipt,ordinary.Path) and len(result.receipt.targets)==3
                    and set(result.receipt.tracked)==tracked and scopes.get(case,ordinary.POLICY)
                    and not scopes.get(case,routes.POLICY),"not native")
        require(requests[0]["anchor_id"] in tracked and len(tracked)==(4 if kind=="direct" else 1),
                "drawn amount without provenance")
    return (src,)


def check(folder,stage,kinds):
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    with candidate.session(folder) as client:
        from app import db
        from ..lifecycle import snapshot
        cases = {} if stage=="apply" else fresh.read(folder/"cases.json")
        for kind in kinds:
            case = client.create_case() if stage=="apply" else cases[kind]
            cases[kind]=case
            print(stage,kind,flush=True)
            if stage != "empty":
                sources = one(client,case,kind,stage)
                count = db.q_raw("select count(*) as n from import_sessions where case_id=?",[case])[0]["n"]
                require(count == len(sources), "duplicate registration")
                if stage == "cold":
                    for item in sources:
                        client.withdraw(case,item)
            if stage != "apply":
                require(snapshot(client.client,case)["count"]==0 and not client.read(
                    case,"issuer" if kind=="payer" else "window"),"remaining result")
            print(stage,kind,"passed",flush=True)
        if stage=="apply":
            fresh.save(folder/"cases.json",cases)


if __name__=="__main__":
    if sys.argv[1:2] == ["--step"]:
        _,_,name,stage,*kinds = sys.argv
        require(stage in ("apply","cold","empty") and set(kinds)<=set(KINDS),"invalid contract")
        check(composition.RUNS/name,stage,kinds)
    else:
        kinds = sys.argv[1:] or KINDS
        require(set(kinds) <= set(KINDS) and len(set(kinds))==len(kinds),"domains")
        folder=composition.create()
        print("ordinary",folder.name,flush=True)
        for stage in ("apply","cold","empty"):
            subprocess.run([sys.executable,"-B","-u","-m",__spec__.name,
                            "--step",folder.name,stage,*kinds],check=True)
