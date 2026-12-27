"""Re-deciding only the traced steps a change can reach equals re-deciding all of them (L5 of the re-review).

Seeded synthetic ledgers of one main account: several records at one time,
records that state only their date, another currency, changes on the days
around window bounds, a window past its 200-record bound, and a batch
withdrawn and imported again. After every import and withdrawal the case
re-decided in full and the case re-decided narrowly show the same canvas,
dots and judgments, record by record.
"""
import random
from contextlib import contextmanager

import pytest

from app.services import tracing
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_proven_destinations import A, B, C, D, E, NAMES, dated_statement, imported, mixed_statement, trace


def state(client, database, cid):
    from test_proven_destinations import graph
    names = {row["id"]: (row["payer_account"], row["payee_account"], row["amount"], row["currency"], row["clock"])
             for row in database.q_raw("""select id,payer_account,payee_account,cast(amount as varchar) amount,currency,
                 cast(trade_time as varchar) clock from flows where case_id=?""", [cid])}
    value = graph(client, cid)
    judgments = sorted((names[row["anchor_id"]], row["direction"], names.get(row["chosen_id"]), row["state"])
                       for row in database.q_raw("select anchor_id,direction,chosen_id,state from trace_judgments where case_id=?", [cid]))
    return (sorted(names[int(flow)] for flow in value["tracked_ids"]),
            sorted((names[int(item["anchor_id"])], item["direction"], item["reason"]) for item in value["trace_pending"]),
            judgments)


@contextmanager
def narrow(on):
    before = tracing.NARROW
    tracing.NARROW = on
    try:
        yield
    finally:
        tracing.NARROW = before


def ledger(seed, long_window):
    """(base rows, dated rows, batches) of account A, by seed."""
    rng = random.Random(seed)
    amounts = ["100.00", "30.00", "70.00", "50.00", "20.00"]
    base = []
    for day in range(1, 5):
        clocks = sorted(rng.sample(range(8, 20), 5))
        for hour in clocks:
            minute = rng.choice([0, 0, 30])          # several records at one time
            if rng.random() < .45:
                base.append((f"2026-07-{day:02d} {hour:02d}:{minute:02d}:00", rng.choice([B, C]), "进", rng.choice(amounts),
                             "USD" if rng.random() < .1 else "CNY"))
            else:
                base.append((f"2026-07-{day:02d} {hour:02d}:{minute:02d}:00", rng.choice([D, E]), "出", rng.choice(amounts),
                             "USD" if rng.random() < .1 else "CNY"))
    if long_window:
        base.append(("2026-07-05 08:00:00", B, "进", "999.00", "CNY"))
        base += [(f"2026-07-05 {9 + index // 60:02d}:{index % 60:02d}:00", D, "出", f"{index + 1}.01", "CNY") for index in range(205)]
    dated = [(f"2026-07-0{rng.choice([2, 3])}", rng.choice([D, E]), "出", rng.choice(amounts))]
    batches = []
    for number in range(2):
        day = rng.choice([1, 2, 3, 4, 5]) if not long_window else 5
        batches.append([(f"2026-07-{day:02d} {rng.randrange(8, 21):02d}:{rng.choice([0, 15, 45]):02d}:00",
                         rng.choice([B, C, D, E]), rng.choice(["进", "出"]), rng.choice(amounts + ["150.00"]), "CNY")
                        for _ in range(3)])
    return base, dated, batches


def unique(rows):
    """Distinct records only (an identical repeat would be a duplicate import)."""
    seen, result = set(), []
    for row in rows:
        if row not in seen:
            seen.add(row)
            result.append(row)
    return result


@pytest.mark.parametrize(("seed", "long_window"), [(11, False), (23, False), (37, True)])
def test_narrow_re_decision_equals_the_full_one(client, database, make_case, seed, long_window):
    base, dated, batches = ledger(seed, long_window)
    cases = {mode: make_case(f"SYN equivalence {seed} {mode}") for mode in ("full", "narrow")}
    owned = {}

    def both(action):
        for mode, cid in cases.items():
            with narrow(mode == "narrow"):
                owned.setdefault(mode, []).append(action(cid))
        assert state(client, database, cases["full"]) == state(client, database, cases["narrow"])
        return [owned[mode][-1] for mode in cases]

    both(lambda cid: imported(client, cid, mixed_statement(A, *unique(base)), "base.csv")["result"]["batch_id"])
    dated_batches = both(lambda cid: imported(client, cid, dated_statement(A, *dated), "dated.csv")["result"]["batch_id"])
    for cid in cases.values():
        assert client.post("/api/main-accounts", json={"case_id": cid, "account": A}).status_code == 200

    def trace_all(cid):
        anchors = [row["id"] for row in database.q_raw(
            "select id from flows where case_id=? and payee_account=? order by trade_time,id", [cid, A])]
        response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": anchors, "direction": "target", "x": 3})
        assert response.status_code == 200, response.text
        sources = [row["id"] for row in database.q_raw(
            "select id from flows where case_id=? and payer_account=? order by trade_time,id limit 6", [cid, A])]
        response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": sources, "direction": "source", "x": 3})
        assert response.status_code == 200, response.text
    both(trace_all)

    def judge_first(cid):
        """The user answers the first undecided destination with its first listed candidate."""
        from test_proven_destinations import graph
        pending = [item for item in graph(client, cid)["trace_pending"] if item["direction"] == "target"]
        if not pending:
            return None
        anchor = pending[0]["anchor_id"]
        review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"}).json()
        chosen = next((row["id"] for row in review["rows"] if A in (row.get("raw_payer_account"), row.get("payer_account"))
                       and row["id"] != anchor), None)
        if chosen is None:
            return None
        current = graph(client, cid)["tracked_ids"]
        response = client.put("/api/track/state", json={"case_id": cid, "canvas_id": 0, "expected_ids": current,
                                                        "desired_ids": sorted({*current, int(chosen)}),
                                                        "review_token": review["review"]["token"]})
        assert response.status_code == 200, response.text
    both(judge_first)

    def add_changes(cid):
        # A full re-decision revisits every traced step, including the 205-row
        # window. Bound the asynchronous job separately from small ZIP imports.
        view = preview(client, cid, content, f"x{number}.csv")
        assert view["automatic"] is True, view
        job = complete(client, cid, view, timeout=60)
        assert job["stage"] == "done", job
        return job["result"]["batch_id"]

    for number, rows in enumerate(batches):
        content = mixed_statement(A, *unique(rows))
        added = both(add_changes)
        for cid, batch in zip(cases.values(), added):
            with narrow(cid == cases["narrow"]):
                assert client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code == 200
                # The files that stay may be read again: then their steps wait for the refresh, which runs behind the answer.
                assert tracing.refresh(cid) is not False and not tracing.needs_refresh(cid)
        assert state(client, database, cases["full"]) == state(client, database, cases["narrow"])
        both(add_changes)
    for cid, batch in zip(cases.values(), dated_batches):
        with narrow(cid == cases["narrow"]):
            assert client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code == 200
            assert tracing.refresh(cid) is not False and not tracing.needs_refresh(cid)
    assert state(client, database, cases["full"]) == state(client, database, cases["narrow"])
