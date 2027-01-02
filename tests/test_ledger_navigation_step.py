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
        # The account holds most of this case, so it is read from the whole of it (scoped_flows.LARGEST_SHARE).
        if "from case_effective_flows(" in query or "from effective_flows" in query:
            projections.append(query)
        return read(query, params)

    monkeypatch.setattr(database, "q_raw", observed)

    def trace():
        return navigation.proven(cid, "SYN-A", anchor, "target")

    with database.read_snapshot():
        first = trace()
    assert len(projections) == 1
    # The one equal amount; the ledger writes no balance, so it is not proved.
    assert (first["status"], first["rule"], first["rows"]) == ("pending", "equal_sum_alone", [])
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
    assert (first["status"], first["rule"]) == ("pending", "equal_sum_alone")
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


def test_single_account_trace_with_wide_unrelated_memos_stays_in_memory_budget(database, make_case):
    cid = make_case()
    anchor, chosen, _ = _book(database, cid)
    connection = database.con()
    connection.execute("set threads=1")
    connection.execute("""insert into flows(case_id,trade_time,self_account,payer_account,payee_account,
            amount,balance,summary)
        select ?,timestamp '2041-01-01 09:00:00' + i * interval '1 second','SYN-' || i::varchar,
            'SYN-' || i::varchar,'SYN-OTHER',1,2,repeat(md5(i::varchar),32)
        from range(1,65537) t(i)""", [cid])
    connection.execute("checkpoint")
    connection.execute("set memory_limit='96MiB'")
    decision = navigation.proven(cid, "SYN-A", anchor, "target")
    assert (decision["status"], decision["rule"]) == ("pending", "equal_sum_alone")
    assert (decision["candidates"][-1]["id"], decision["candidates"][-1]["amount"]) == (chosen["id"], AMOUNT)
    assert [r["trade_time"][-6:] for r in decision["candidates"]] == ["123457", "123458"]


def test_group_balance_requires_one_confirmed_opposite_book_in_the_same_case(database, make_case):
    from app.services.trace_group_evidence import _other_ledger_balances

    cid = make_case()
    _, chosen, add = _book(database, cid)
    peer = add("09:00:01.123459", "SYN-A", "SYN-D", "SYN-D", AMOUNT)
    same = add("09:00:01.123460", "SYN-A", "SYN-D", "SYN-A", AMOUNT)
    rival = add("09:00:01.123461", "SYN-A", "SYN-D", "SYN-D", AMOUNT)
    other = make_case("SYN-other-book")
    _, _, add_other = _book(database, other)
    foreign = add_other("09:00:01.123462", "SYN-A", "SYN-D", "SYN-D", AMOUNT)
    for row in (chosen, same, peer, rival, foreign):
        database.x("update flows set balance=? where id=?", ["301.29" if row == peer else "999.99", row["id"]])
        database.x("""insert into event_members(case_id,flow_id,event_id,status,reason)
            values (?,?,'SYN-opposite',?,'synthetic')""",
            [row["case_id"], row["id"], "pending" if row == rival else "confirmed"])
    selected = _other_ledger_balances(cid, [chosen, chosen])
    assert list(selected) == [str(chosen["id"])]
    balance = selected[str(chosen["id"])]
    assert (balance["flow_id"], balance["account"], balance["amount"]) == (str(peer["id"]), "SYN-D", "301.29")
    database.x("update event_members set status='confirmed' where case_id=? and flow_id=?", [cid, rival["id"]])
    assert _other_ledger_balances(cid, [chosen]) == {}


@pytest.mark.parametrize("witness", ["own", "shown", "unrelated"])
def test_opposing_book_keeps_only_in_scope_fold_witnesses(database, make_case, witness):
    cid = make_case()
    incoming, _, add = _book(database, cid)
    opposing = add("09:00:01.123459", "SYN-A", "SYN-D", "SYN-D", AMOUNT)
    outside = add("08:00:01", "SYN-X", "SYN-Y", "SYN-A" if witness == "own" else "", AMOUNT)
    database.x("update flows set currency='USD' where id=?", [outside["id"]])
    for row in (opposing, outside):
        database.x("""insert into event_members(case_id,flow_id,event_id,status,reason)
            values (?,?,'SYN-event','confirmed','synthetic')""", [cid, row["id"]])
    shown = [incoming["id"]]
    if witness == "shown":
        shown.append(outside["id"])
    rows = navigation._other_ledger_rows(cid, "SYN-A", incoming, None, None, shown, AMOUNT)
    assert [r["id"] for r in rows] == ([opposing["id"]] if witness == "unrelated" else [])
