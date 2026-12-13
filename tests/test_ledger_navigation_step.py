"""A trace step may share account records only within its current locked view."""
import pytest

from app import ledger_navigation as navigation

AMOUNT = "9007199254740993.01"


def _book(database, cid, *, reverse=False):
    def add(clock, payer, payee, own, amount):
        return database.q("""insert into flows(case_id,trade_time,payer_account,payee_account,
            self_account,amount,currency) values (?,?,?,?,?,?,'CNY') returning *""",
            [cid, f"2026-05-19 {clock}", payer, payee, own, amount])[0]
    anchor = add("09:00:01.123456", "SYN-B", "SYN-A", "SYN-A", AMOUNT)
    # For a source the extra payment must follow the anchor, or it closes the window.
    add("09:00:01.123459" if reverse else "09:00:01.123457", "SYN-A", "SYN-C", "SYN-A", "9007199254740993.00")
    chosen = add("09:00:01.123458", "SYN-A", "SYN-D", "SYN-A", AMOUNT)
    return anchor, chosen, add


def test_one_account_projection_per_step_and_no_reuse_across_writes(database, make_case, monkeypatch):
    cid = make_case()
    anchor, chosen, add = _book(database, cid)
    read = database.q_raw
    projections = []

    def observed(query, params=None):
        if "from effective_flows" in query:
            projections.append(query)
        return read(query, params)

    monkeypatch.setattr(database, "q_raw", observed)

    def trace():
        return navigation.proven(cid, "SYN-A", anchor, "target")

    with database.read_snapshot():
        first = trace()
    assert len(projections) == 1
    assert (first["status"], first["rule"]) == ("proven", "exact_amount")
    assert [(row["id"], row["amount"]) for row in first["rows"]] == [(chosen["id"], AMOUNT)]
    assert [row["trade_time"][-6:] for row in first["candidates"]] == ["123457", "123458"]

    with pytest.raises(RuntimeError, match="synthetic rollback"):
        with database.transaction():
            add("10:00:00", "SYN-A", "SYN-E", "SYN-A", AMOUNT)
            assert trace()["rule"] == "several_exact_amounts"
            raise RuntimeError("synthetic rollback")
    assert trace() == first

    # A competing record on a different ledger is not another own candidate.
    other = add("09:00:01.123457", "SYN-A", "SYN-D", "SYN-D", AMOUNT)
    pending = trace()
    assert (pending["status"], pending["note"]) == ("pending", navigation.OTHER_LEDGER)
    for item in (chosen, other):
        database.x("""insert into event_members(case_id,flow_id,event_id,status,reason)
            values (?,?,'SYN-event','confirmed','synthetic')""", [cid, item["id"]])
    assert trace() == first


@pytest.mark.parametrize("direction", ["target", "source"])
def test_full_ranges_preserve_the_complete_decision_when_the_account_exceeds_the_copy_limit(
        database, make_case, direction):
    cid = make_case()
    incoming, outgoing, add = _book(database, cid, reverse=direction == "source")
    anchor = incoming if direction == "target" else outgoing

    def trace():
        return navigation.proven(cid, "SYN-A", anchor, direction)

    first = trace()
    assert (first["status"], first["rule"]) == ("proven", "exact_amount")
    database.x("""insert into flows(case_id,trade_time,payer_account,payee_account,self_account,amount,currency)
        select ?,timestamp '2025-01-01' + i * interval '1 second','SYN-A','SYN-C','SYN-A',1.23,'USD'
        from range(?) r(i)""", [cid, navigation.PROOF_WINDOW])
    assert trace() == first
    # A rival beyond the probe still participates.
    if direction == "target":
        add("10:00:01", "SYN-A", "SYN-E", "SYN-A", AMOUNT)
    else:
        add("08:59:01", "SYN-E", "SYN-A", "SYN-A", AMOUNT)
    assert trace()["rule"] == "several_exact_amounts"


def test_proof_checks_persisted_balance_and_confirmed_bridge(client, database, make_case):
    from test_proven_destinations import A, B, C, imported
    from test_trace_proof_grades import ledger

    cid = make_case("SYN step proof")
    imported(client, cid, ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.00"),
                                 ("2026-05-01 11:00:00", C, "出", "100.00")), "SYN.csv")
    anchor, chosen = database.q("select * from effective_flows where case_id=? and amount=100 order by trade_time", [cid])
    decision = navigation.proven(cid, A, anchor, "target")
    # A stale rendering is not allowed to suppress a balance the current ledger proves.
    decision["rows"][0]["balance"] = None

    def grade():
        return navigation.proof(cid, A, anchor, decision, "target")

    with database.read_snapshot():
        assert grade()["certain"] == "100.00"
    with pytest.raises(RuntimeError, match="synthetic rollback"):
        with database.transaction():
            database.x("update flows set balance=null where case_id=? and id=?", [cid, chosen["id"]])
            decision["rows"][0]["balance"] = "0.00"
            assert grade()["balance"] == "unverified"
            raise RuntimeError("synthetic rollback")
    assert grade()["certain"] == "100.00"
    for item in (anchor, chosen):
        database.x("delete from event_members where case_id=? and flow_id=?", [cid, item["id"]])
        database.x("""insert into event_members(case_id,flow_id,event_id,status,reason)
            values (?,?,'SYN-event','confirmed','synthetic')""", [cid, item["id"]])
    assert grade()["balance"] == "unverified"
