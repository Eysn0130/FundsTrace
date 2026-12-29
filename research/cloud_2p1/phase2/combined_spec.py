"""Small consumer of the three real opt-in operations in one application. No score or model input."""
from dataclasses import replace
import subprocess
import sys

from .candidate import session
from .composition import RUNS, create
from .engine import require
from .fresh import read, save, ROOT


def work(folder, stage):
    sys.path.insert(0, str(ROOT/"tests"))
    with session(folder) as client:
        from app import db
        from . import intake, postings
        if stage == "apply":
            from .fixtures import carriers
            from .adversaries import precise, wide
            from ..windows import Line, Window
            data = carriers("direction", precise(375712))
            direction = client.create_case()
            first = client.map_direction(direction, data.bodies[0])
            require(first and first == client.read(direction, "direction"), "column API")
            require(client.map_direction(direction, data.bodies[0]) == first, "repeat direction")
            try:
                client.map_direction(direction, carriers("direction", precise(375713)).bodies[0])
            except ValueError as error:
                require(str(error) == "another original already active", "wrong refusal")
            else:
                raise ValueError("accepted a second direction file")
            print("automatic column", flush=True)
            extended, expect = wide(178357, 6, 4)
            files = carriers("issuer", extended)
            payment = client.create_case()
            books = tuple(client.register(payment, b, f"book{i}.csv") for i,b in enumerate(files.bodies))
            require(all(books), "ordinary book preview required a choice")
            require(client.same_payment(payment, books[:1]) is None, "short competition")
            second = client.same_payment(payment, books)
            require(second and second == client.read(payment, "issuer"), "payment API")
            from .inventory import inventory
            current = inventory(payment, books)
            require(second.receipt.payer == current.id(expect["payer"])
                    and second.receipt.receiver == current.id(expect["receiver"])
                    and len(second.receipt.ids) == 7, "wrong multi-credit winner")
            require(tuple(client.register(payment,b,f"book{i}.csv") for i,b in enumerate(files.bodies))
                    == books and client.same_payment(payment, books) == second, "repeat payment")
            require(client.same_payment(payment, books[:1]) is None, "short repeat")
            try:
                client.register(payment, files.bodies[0], "different.csv")
            except ValueError as error:
                require(str(error) == "same original under another name", "wrong duplicate rejection")
            else:
                raise ValueError("duplicate book")
            print("registered payment", flush=True)
            ids = tuple(str(9033411563601401+n) for n in range(4))
            rows = tuple(Line(ids[n], f"2026-08-11 13:0{n}:06", value, post, "SYN-"+peer, "CNY")
                         for n, (value, post, peer) in enumerate([(7,12,"H"), (3,9,"J"), (7,2,"K"), (2,0,"L")]))
            sample = carriers("window", Window(5, rows, ids, "CNY"))
            window = client.create_case()
            original = client.register_window(window, sample.bodies[0], "window.csv")
            require(original and intake.automatic_owner(window, intake.window_owner(sample.bodies[0])),
                    "ordinary ledger preview required a choice")
            require(client.mixed_allocation(window, original, ids[:3], ids) is None, "partial request")
            result = client.mixed_allocation(window, original, ids, ids)
            require(result and client.read(window, "window") == result, "window API")
            require(client.mixed_allocation(window, original, ids, ids) == result, "repeat allocation")
            require(client.mixed_allocation(window, original, ids, ids[::-1]) is None, "changed manifest")
            require(db.q_raw("select count(*) as n from import_sessions")[0]["n"] == 4,
                    "repeat started a new upload")
            save(folder / "statement.json", postings.reconcile(client.client, sample.bodies[0], original))
            print("registered allocation", flush=True)
            cases = dict(direction=direction, issuer=payment, window=window)
            save(folder / "addresses.json", cases)
        else:
            cases = read(folder / "addresses.json")
            for kind, case in cases.items():
                result = client.read(case, kind)
                if stage == "cold":
                    require(result and result.case == case and result.domain == kind, "cold read")
                    src = result.sources[0]
                    from app.services import imports
                    if kind == "direction":
                        state = imports._source_session(case, src.upload)
                        with imports._source(state, snapshot=True) as stream:
                            require(client.map_direction(case, stream.read()) == result, "repeat cold map")
                    if kind == "issuer":
                        require(client.same_payment(case, result.sources) == result, "repeat cold payment")
                    if kind == "window":
                        from . import scopes, routes
                        scope = scopes.get(case, routes.POLICY)
                        state = imports._source_session(case, src.upload)
                        with imports._source(state, snapshot=True) as stream:
                            raw = stream.read()
                        require(postings.reconcile(client.client, raw, src) == read(folder / "statement.json"),
                                "cold posting drift")
                        require(client.mixed_allocation(case, src, scope.ids, scope.manifest) == result,
                                "repeat cold trace")
                    require(db.q_raw("select count(*) as n from import_sessions")[0]["n"] == 4,
                            "cold repeat started another upload")
                    for altered in (replace(src, case=case+1), replace(src, digest="0"*64)):
                        try:
                            client.withdraw(case, altered)
                        except ValueError as error:
                            require(str(error) in ("case changed", "source changed"), "wrong error")
                        else:
                            raise ValueError("withdrawn across scope")
                    require(client.read(case, kind) == result, "changed before withdrawal")
                    for source in result.sources:
                        client.withdraw(case, source)
                require(not client.read(case, kind), "residual answer")
                for table in ("flows", "mirror_pairs", "tracked_flows", "trace_requests"):
                    require(not db.q_raw(f"select 1 from {table} where case_id=?", [case]), "residual money")
        print("passed", stage, flush=True)
    try:
        client.create_case()
    except ValueError as error:
        require(str(error) == "application closed", "stale session")
    else:
        raise ValueError("closed client reused")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        folder = create()
        print("combined", folder.name, flush=True)
        for stage in ("apply", "cold", "empty"):
            subprocess.run([sys.executable, "-B", "-u", "-m", __spec__.name, folder.name, stage], check=True)
    else:
        _, local, stage = sys.argv
        require(stage in ("apply", "cold", "empty"), "stage")
        work(RUNS / local, stage)
