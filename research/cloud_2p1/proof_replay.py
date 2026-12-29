"""Write, reopen and revoke every research decision in independent processes.

All IDs below identify invented exercises. The SQLite journal holds only
the experiment and is never connected to application data or a model.
"""
from dataclasses import asdict, replace
from hashlib import sha256
import json
import sqlite3

from . import books, challenges, examples, holdout, oracle, processes, windows
from .verify import require


def fingerprint(data):
    value = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return sha256(value.encode()).hexdigest()


def decks():
    yield "direction", "import", examples.statements()
    yield "correspondence", "pair", books.pairs()
    yield "destination", "trace", windows.sample()
    yield "unseen_direction", "import", holdout.decks()[0]
    yield "unseen_issuer", "pair", challenges.issuer_deck()[0]
    yield "unseen_window", "trace", challenges.window_deck()[0]


def must_refuse(action, *args):
    from .receipts import Stale
    try:
        action(*args)
    except Stale:
        return
    raise AssertionError("stale receipt was reusable")


def write(folder, _saved):
    from .receipts import Ledger
    ledger = Ledger(folder/"proofs.db")
    inventory = {}
    for group, domain, tasks in decks():
        for handle, source in tasks.items():
            name = group + "/" + handle
            ticket = ledger.register(group, handle, domain, source)
            must_refuse(ledger.apply, "other", ticket)
            must_refuse(ledger.apply, group, replace(ticket, digest="0"*64))
            must_refuse(ledger.apply, group, replace(ticket, revision=ticket.revision+1))
            require(ledger.get(group, ticket) is None, "write before grant")
            first = ledger.apply(group, ticket)
            require(ledger.apply(group, ticket) == first, "retry changed decision")
            inventory[name] = {"ticket": asdict(ticket), "decision": first}
    return {"initial": inventory}


def reopen(folder, saved):
    from .receipts import Ledger, Ticket
    ledger = Ledger(folder/"proofs.db")
    observations = {}
    for name, record in saved["initial"].items():
        ticket = Ticket(**record["ticket"])
        restored = ledger.get(ticket.case, ticket)
        require(restored == record["decision"], "cold proof changed")
        observations[name] = fingerprint(restored)
        ledger.withdraw(ticket.case, ticket)
        must_refuse(ledger.apply, ticket.case, ticket)
    return {"after_restart": observations}


def revoked(folder, saved):
    from .receipts import Ledger, Ticket
    path = folder/"proofs.db"
    ledger = Ledger(path)
    with sqlite3.connect(path) as db:
        count, live = db.execute("select count(*), sum(live) from inventory").fetchone()
        events = dict(db.execute("select status, count(*) from audit group by status"))
    require(count == len(saved["initial"]) and live == 0 and events["withdrawn"] == count
            and sum(events.values()) == count*2, "duplicate, incomplete or live decision")
    for group, domain, tasks in decks():
        for handle, source in tasks.items():
            old = Ticket(**saved["initial"][group+"/"+handle]["ticket"])
            must_refuse(ledger.get, group, old)
            fresh = ledger.register(group, handle, domain, source)
            require(fresh.revision == old.revision + 1 and fresh.digest == old.digest, "restoration")
            must_refuse(ledger.apply, group, old)
            require(ledger.get(group, fresh) is None, "decision followed a new grant")
            ledger.withdraw(group, fresh)
    return {"audit": events}


def pair_truth(group, key, data, task, labels):
    positions = [(f"book{n}.csv", line) for n, rows in enumerate(task) for line, _ in enumerate(rows, 2)]
    require([(r["member"], r["row"]) for r in data["scope"]] == positions, "incomplete pair scope")
    if group == "correspondence":
        count, pairs, totals = oracle.PAIR[key]
        require(count == len(positions), "omitted observation")
        excluded = []
    else:
        label = labels[key]
        pairs, totals, excluded = [], None, []
        if label:
            pairs, totals = [label["positions"]], label["totals"]
            member, row = label["excluded"]
            excluded = [{"member": member, "row": row, "column": 12, "basis": "distinct_issuer_event"}]
    require(data["pairs"] == [list(p) for p in pairs] and data.get("exclusions", []) == excluded,
            "wrong pair or exclusion")
    require(data.get("totals") == (totals if pairs else None), "wrong pair amount")
    return bool(pairs)


def trace_truth(group, key, data, task, labels):
    if group == "destination":
        shares = oracle.TRACE[key]
        draw = ["000082", "000083"] if key in {"t01", "t11", "t14"} else []
        joint = {"t01": [5, 5], "t02": [2, 5], "t03": [4, 5], "t10": [5, 5], "t11": [5, 5],
                 "t14": [900719925474099301, 900719925474099301]}.get(key)
    else:
        label = labels[key] or {}
        shares, draw, joint = label.get("shares"), label.get("draw", []), label.get("joint")
    require(data["draw"] == draw and data["shares"] == ([list(s) for s in shares] if shares else None),
            "incorrect share or endpoint")
    if not shares:
        require(data["joint"] is None and not data.get("targets"), "missing evidence became a bound")
        return False
    require(data["joint"]["cents"] == joint and data["targets"] == list(task.manifest[1:])
            and data["currency"] == task.currency, "joint amount, identity or currency")
    for total, witness in zip(joint, data["joint"]["witnesses"], strict=True):
        require(len(witness) == len(shares) and sum(witness) == total and total <= task.rows[0].amount
                and sum(line.amount for line in task.rows[1:])-total <= task.opening
                and all(lo <= n <= hi for n, (_, lo, hi) in zip(witness, shares, strict=True)), "bad joint witness")
    return key != "t10"


def judge(saved):
    # Only the parent scores the completed exercise. No labels are sent to a judge.
    answers = saved["initial"]
    require(set(answers) == set(saved["after_restart"]), "incomplete readback")
    extra = {"unseen_direction": holdout.decks()[1], "unseen_issuer": challenges.issuer_deck()[1],
             "unseen_window": challenges.window_deck()[1]}
    groups = {}
    covered = set()
    bounds = {}
    for group, domain, tasks in decks():
        verified, digests, results = [], {}, {}
        for handle, task in tasks.items():
            name = group+"/"+handle
            covered.add(name)
            entry = answers[name]
            ticket, decision = entry["ticket"], entry["decision"]
            require((ticket["case"], ticket["domain"], ticket["source"], ticket["revision"])
                    == (group, domain, handle, 1), "misbound exercise")
            digests[handle] = ticket["digest"]
            results[handle] = fingerprint(decision)
            require(saved["after_restart"][name] == results[handle], "stale read")
            proof = decision["proof"]
            labels = extra.get(group)
            if domain == "import":
                choice = (labels or oracle.IMPORT)[handle]
                require(proof["choice"] == choice and proof["rows"] == (
                    list(range(2, len(task.rows)+2)) if choice else []), "column evidence")
                if choice:
                    require(proof["column"] == 3 and all(
                        (book["account"], book["currency"]) == task.rows[n-2][4:6]
                        for book in proof["books"] for n in book["rows"]), "wrong book or physical column")
                expected = bool(choice)
            elif domain == "pair":
                expected = pair_truth(group, handle, proof, task, labels)
            else:
                expected = trace_truth(group, handle, proof, task, labels)
                if group == "destination" and proof["joint"]:
                    bounds[handle] = proof["joint"]
            require(decision["status"] == ("verified" if expected else "withheld"), "false receipt")
            if expected:
                verified.append(handle)
        groups[group] = {"total": len(tasks), "verified": len(verified), "withheld": len(tasks)-len(verified),
                         "originals_sha256": fingerprint(digests), "decisions_sha256": fingerprint(results),
                         "verified_ids": verified}
    require(set(answers) == covered and len(covered) == 127, "lost exercise")
    require(saved["audit"]["verified"] == sum(v["verified"] for v in groups.values()), "audit count")
    return {"store": "synthetic SQLite only", "processes": 3, "total": len(answers),
            "audit": saved["audit"], "groups": groups, "joint": bounds,
            "checks_per_item": ["foreign case", "changed digest", "wrong revision", "idempotent apply",
                                "cold proof", "withdrawal", "cold revocation", "same bytes new revision"]}


if __name__ == "__main__":
    processes.main("proof_replay", {"write": write, "reopen": reopen, "revoked": revoked}, judge)
