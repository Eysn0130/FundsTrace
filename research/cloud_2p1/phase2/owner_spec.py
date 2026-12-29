"""Reject rival owners before import and reject a stale grant after a manual reclassification.

The only manual operation in this probe is a negative control. Neither case
may have a financial trace request, a drawn step or an adopted result.
"""
import sys
from pathlib import Path

from . import candidate, composition, intake
from .engine import require


def run():
    sys.path.insert(0, str(Path.cwd() / "tests"))
    folder = composition.create()
    print("owner controls", folder.name, flush=True)
    with candidate.session(folder) as client:
        from app import db
        from . import ordinary, routes, routes_audit, scopes
        from .ordinary_spec import ledger

        sample = ledger("subset")
        raw, = sample.bodies
        owner = intake.window_owner(raw)
        rival = raw.replace(owner.encode(), b"6234780200271113", 1)
        case = client.create_case()
        try:
            client.register_window(case, rival, "competing.csv")
        except ValueError as error:
            require(str(error) == "competing ledger owners", "unrelated refusal")
        else:
            raise ValueError("ambiguous owner accepted")
        require(not db.q_raw("select 1 from import_sessions where case_id=?", [case]), "unexpected upload")
        for tab in ("direct", "subset"):
            record = ledger(tab)
            payload, = record.bodies
            target = client.create_case()
            account = intake.window_owner(payload)
            original = client.register_window(target, payload, "book.csv")
            require(original and intake.automatic_owner(target, account), "owner unproven")
            domain = ordinary if tab == "direct" else routes
            permit = domain.offer(target, original, record.ids, record.manifest)
            require(permit, "no automatic grant")
            answer = intake.checked(client.client.post("/api/main-accounts",
                                    json={"case_id": target, "account": account}))
            require(answer["source"] == "manual" and not intake.automatic_owner(target, account),
                    "manual control not exercised")
            routes_audit.refuse(target, permit)
            require(client.trace_window(target, original, record.ids, record.manifest) is None
                    and not scopes.get(target, domain.POLICY), "manual principal adopted")
            try:
                client.register_window(target, payload, "book.csv")
            except ValueError as error:
                require(str(error) == "missing native automatic owner", "unrelated repeat refusal")
            else:
                raise ValueError("manual principal returned as automatic")
            for table in ("trace_requests", "tracked_flows", "trace_judgments"):
                require(not db.q_raw(f"select 1 from {table} where case_id=?", [target]), "residual conclusion")
            client.withdraw(target, original)
            print(tab, "manual provenance refused and withdrawn", flush=True)


if __name__ == "__main__":
    run()
