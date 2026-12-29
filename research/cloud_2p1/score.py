"""Offline identity-level checks over a complete lifecycle.run result."""
from hashlib import sha256

from . import books, chronology, oracle


def evaluate(data):
    if set(data) != set(oracle.PAIR):
        raise ValueError("incomplete denominator")
    for attr in ("source_id", "batch_id"):
        values = [r[attr] for t in data.values() for r in t["receipts"]]
        if any(type(v) is not str or not v for v in values) or len(set(values)) != len(values):
            raise ValueError("reused or missing "+attr)
    if len({r["case"] for r in data.values()}) != len(data):
        raise ValueError("case reused")
    outcomes = {}
    for key, files in books.pairs().items():
        trial = data[key]
        failures = []
        initial = trial["snapshot"]
        if initial != trial["reopen"] or trial["after"] != trial["final"]:
            failures.append("cold_state_changed")
        count, pairs, totals = oracle.PAIR[key]
        if len(trial["receipts"]) != len(files):
            failures.append("source_count")
        ids = []
        precision = []
        for file, receipt in zip(files, trial["receipts"], strict=True):
            if receipt["digest"] != sha256(books.csv(file)).hexdigest():
                failures.append("source_bytes")
            if set(receipt["links"]) != {str(i) for i in range(2, 2+len(file))} or (
                    receipt["links"].keys() != receipt["dispositions"].keys()):
                failures.append("physical_coverage")
            for i, row in enumerate(file, 2):
                ident = receipt["links"].get(str(i))
                ids.append(ident)
                cancelled = key == "p04" and len(ids) in (1, 2)
                disposition = (["non_transaction", "reversal_pair"] if cancelled else
                               ["imported", "transaction_valid"])
                if receipt["dispositions"].get(str(i)) != disposition:
                    failures.append("journal_reason")
                # D6 leaves both physical cells accessible but creates no effective flows.
                if cancelled:
                    if ident is not None:
                        failures.append("reversal_link")
                    continue
                if not isinstance(ident, str) or ident not in initial["rows"]:
                    failures.append(f"missing_id_{len(ids)}")
                    continue
                actual = initial["rows"][ident]
                chronology.match(actual, row.stamp)
                precision.append(actual["clock"]["precision"])
                want = (ident, row.amount, row.currency, row.balance or None, row.owner)
                if tuple(actual[k] for k in ("id", "amount", "currency", "balance", "raw_self_account")) != want:
                    failures.append("observation")
                ends = (row.owner, row.peer) if row.flag == "借" else (row.peer, row.owner)
                if (actual["raw_payer_account"], actual["raw_payee_account"]) != ends:
                    failures.append("wrong_endpoint")
                if actual["trade_no"] != row.serial:
                    failures.append("wrong_serial")
                # This table has one header and no blank lines. /records
                # uses physical i; flow_sources.source_row is record_no i-1.
                if actual["sources"] != [{"source_id": receipt["source_id"], "source_row": i-1,
                                         "sha256": receipt["digest"], "source_available": True}]:
                    failures.append("provenance")
        live = [i for i in ids if i is not None]
        if len(ids) != count or len(set(live)) != len(live) or set(live) != set(initial["rows"]):
            failures.append("identity_set")
        if initial["count"] != len(live):
            failures.append("count")
        if initial["amounts"] != [{"currency": c, "amount": amount} for c, amount in totals.items()]:
            failures.append("total")
        links = {ids[a]: ids[b] for a, b in pairs} | {ids[b]: ids[a] for a, b in pairs}
        actual_pairs = []
        for i, row in initial["rows"].items():
            peer = row["mirror_peer_id"]
            if row["mirror_role"] == "kept" and peer in live and i in live:
                actual_pairs.append([ids.index(i), ids.index(peer)])
            if row["mirror_peer_id"] != links.get(i):
                failures.append("wrong_pair")
            if row["mirror_role"] != (("kept" if i == ids[0] else "folded") if i in links else None):
                failures.append("wrong_role")
        if sorted(actual_pairs) != [list(p) for p in pairs]:
            failures.append("wrong_folding_positions")
        survivors = {i for i in ids[len(files[0]):] if i is not None}
        after = trial["after"]
        if set(after["rows"]) != survivors or after["count"] != len(survivors):
            failures.append("withdraw_identity")
        for ident in survivors:
            if after["rows"].get(ident) != dict(initial["rows"][ident], mirror_peer_id=None, mirror_role=None):
                failures.append("withdraw_effect")
        expected = [] if len(files) == 1 else [{"currency": files[1][0].currency,
                                               "amount": "24.68" if len(files[1]) == 2 else "12.34"}]
        if after["amounts"] != expected:
            failures.append("withdraw_total")
        outcomes[key] = {"issues": sorted(set(failures)), "links": ids, "amounts": initial["amounts"],
                         "folds": sorted(actual_pairs), "batches": len(files), "precision": precision,
                         "remaining": sorted(after["rows"]), "remaining_amounts": after["amounts"],
                         "cold": initial == trial["reopen"] and after == trial["final"]}
    return outcomes
