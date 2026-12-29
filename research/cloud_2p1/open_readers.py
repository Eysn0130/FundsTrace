"""Exercise the already frozen, open generators on application readers.

The command takes only a group. Input never comes from a user-specified
path. A copied deposit book is not eligible to repair a missing manifest.
"""
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

from . import books, challenges, chronology, holdout, registered_columns, registered_routes, synthetic
from .lifecycle import check, snapshot
from .verify import require


def payment(client, handle, files):
    from app import db
    from test_cross_source_support import register, cold_reopen, withdraw

    case = check(client.post("/api/cases", json={"name": "open-payment-"+handle}))["id"]
    sources, originals, digests, links = [], [], [], []
    for m, file in enumerate(files):
        blob = books.csv(file)
        source = register(client, case, (f"book{m}.csv", blob), timeout=180)
        require(set(source["rows"]) == set(range(2, 2+len(file))), "missing observation")
        digest = sha256(blob).hexdigest()
        sources.append(source)
        digests.append(digest)
        for pos, row in enumerate(file, 2):
            origin = source["rows"][pos]
            require(origin["disposition"] == "imported" and origin["reason_code"] == "transaction_valid"
                    and type(origin["flow_id"]) is str, "original excluded or ignored")
            links.append(origin["flow_id"])
            originals.append((row, m, pos))
    initial = snapshot(client, case, clocks=True)
    require(initial["count"] == len(links) == len(set(links)) == 3
            and set(links) == set(initial["rows"]), "omitted or repeated posting")
    observed = []
    for ident, (row, m, pos) in zip(links, originals, strict=True):
        entry = initial["rows"][ident]
        chronology.match(entry, row.stamp)
        payer, payee = (row.owner, row.peer) if row.flag == "借" else (row.peer, row.owner)
        require(entry["sources"] == [{"source_id": sources[m]["source_id"], "source_row": pos-1,
                                      "sha256": digests[m], "source_available": True}]
                and entry["raw_self_account"] == row.owner and entry["raw_payer_account"] == payer
                and entry["raw_payee_account"] == payee and entry["trade_no"] == row.serial
                and entry["amount"] == row.amount and entry["balance"] == (row.balance or None)
                and (not row.currency or entry["currency"] == row.currency), "changed movement")
        observed.append(dict(id=ident, member=m, physical=pos, currency=entry["currency"],
                             amount=entry["amount"], role=entry["mirror_role"], peer=entry["mirror_peer_id"]))
    cold_reopen(db)
    require(initial == snapshot(client, case, clocks=True), "cold payment")
    debit, = [m for row, m, _ in originals if row.flag == "借"]
    require(withdraw(client, case, sources[debit]) == 200, "withdraw debit")
    cold_reopen(db)
    remaining = snapshot(client, case, clocks=True)
    keep = {i: dict(initial["rows"][i], mirror_role=None, mirror_peer_id=None)
            for i, (_, m, _) in zip(links, originals, strict=True) if m != debit}
    require(remaining["rows"] == keep and remaining["count"] == len(keep) == 2, "changed credits")
    require(withdraw(client, case, sources[1-debit]) == 200, "withdraw credits")
    cold_reopen(db)
    require(snapshot(client, case) == {"count": 0, "rows": {}, "amounts": []}, "residual payment")
    return {"sources": digests, "postings": observed, "amounts": initial["amounts"],
            "surviving": sorted(remaining["rows"]), "after": remaining["amounts"],
            "reopened": True, "withdrawn": True}


def interval(client, name, window):
    from test_proven_destinations import B, C, D, E
    aliases = {"SYN-H": B}
    peers = sorted({line.peer for line in window.rows[1:]})
    require(len(peers) == len(window.rows)-1 and set(peers) <= {"SYN-J", "SYN-K", "SYN-L", "SYN-M"},
            "unsupported peer inventory")
    aliases.update(zip(peers, (C, D, E)[:len(peers)], strict=True))
    row = registered_routes.exercise(client, name, window, extra_peers=aliases)
    if "unrepresented" not in row:
        row["alias_order"] = peers
    return row


def measure(group):
    if group not in ("direction", "issuer", "window"):
        raise ValueError("unregistered experiment")
    with synthetic.fresh_client() as client:
        if group == "direction":
            return registered_columns.previews(client, holdout.decks()[0])
        tasks, read = {"issuer": (challenges.issuer_deck, payment),
                       "window": (challenges.window_deck, interval)}[group]
        folder = Path(tempfile.mkdtemp(prefix="open-"+group+"-", dir=synthetic.SCRATCH))
        print("partial receipts in", folder.name, file=sys.stderr, flush=True)
        results = {}
        for key, source in tasks()[0].items():
            print("reading", key, file=sys.stderr, flush=True)
            record = results[key] = read(client, key, source)
            with (folder/(key+".json")).open("x") as f:
                json.dump(record, f, indent=2)
            print(key, record.get("status"), record.get("unrepresented"),
                  [r["role"] for r in record.get("postings", [])], file=sys.stderr, flush=True)
        return results


if __name__ == "__main__":
    group, = sys.argv[1:]
    print(json.dumps(measure(group), ensure_ascii=False, indent=2))
