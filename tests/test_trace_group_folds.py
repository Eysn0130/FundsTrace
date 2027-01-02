"""Payments and receipts of two ledgers counted as one group: how many there are is known, not which is whose."""
from app import db, ledger_navigation
from test_proven_destinations import A, B, D, E, graph, imported, statement, trace
from test_trace_refresh import settled

import pytest


def _case(client, make_case, received, written=A):
    """B pays A 100 three times; A's own ledger shows the three receipts at the clocks given, and 100 paid to D."""
    cid = make_case("SYN three and three")
    imported(client, cid, statement(B, *((f"2026-05-19 10:00:{second}", A, "出", "100.00") for second in ("01", "21", "41"))), "b.csv")
    imported(client, cid, statement(A, *((f"2026-05-19 {clock}", B, "进", "100.00") for clock in received),
                                    ("2026-05-19 10:20:00", D, "出", "100.00"), ("2026-05-19 11:00:00", E, "进", "7.00")).replace(A.encode(), written.encode()), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    settled(client, cid)
    rows = db.q("select *,cast(trade_time as varchar) clock from effective_flows where case_id=? order by trade_time", [cid])
    return cid, *([row for row in rows if row["self_account"] == own and row["payee_account"] == A and row["payer_account"] == B]
                  for own in (B, A))


def _fold(cid, paid, got, rule):
    db.x("delete from mirror_pairs where case_id=?", [cid])
    for one, other in zip(paid, got, strict=True):
        db.x("insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule) values (?,?,?,?,?),(?,?,?,?,?)",
             [cid, one["id"], one["id"], other["id"], rule, cid, other["id"], one["id"], one["id"], rule])


def _ids(rows):
    return {int(row["id"]) for row in rows}


def _competing(cid, anchor):
    ledger = ledger_navigation._StepLedger(cid, A, anchor)
    whole = _ids(ledger_navigation._ledger_records(cid, A, anchor, "in", ">=", None))
    assert _ids(ledger.records("in", ">=", None)) == whole
    return whole


@pytest.mark.parametrize("rule,left", [("120s", 2), ("mutual_group", 3)])
def test_every_receipt_of_a_group_competes(client, make_case, rule, left):
    cid, paid, got = _case(client, make_case, ("10:00:11", "10:00:31", "10:00:51"))
    _fold(cid, paid, got, rule)
    assert len(_competing(cid, paid[0]) & _ids(got)) == left


def test_a_repeated_record_of_the_anchor_itself_never_competes(client, make_case):
    """Two receipts stated twice by one ledger are one record, inside a group as anywhere."""
    cid, paid, got = _case(client, make_case, ("10:00:11", "10:00:31", "10:00:51"))
    _fold(cid, paid[:2], got[:2], "mutual_group")
    for flow in got[1:]:
        db.x("insert into same_side_folds(case_id,flow_id,kept_id) values (?,?,?)", [cid, flow["id"], got[1]["id"]])
    assert _competing(cid, got[2]) & _ids(got) == _ids(got[:1])
    # Its two rows are one payment, which competes once.
    assert _competing(cid, got[0]) & _ids(got) == _ids(got[1:2])


@pytest.mark.parametrize("written", [A, f"{A[:4]}-{A[4:8]}-{A[8:12]}-{A[12:]}"], ids=["one spelling", "two spellings"])
def test_a_payment_of_a_group_has_no_known_place_in_the_other_ledger(client, make_case, written):
    """The receipts stand past the clocks' skew, and nothing says which of them is this payment."""
    cid, paid, got = _case(client, make_case, ("10:30:11", "10:30:31", "10:30:51"), written)
    assert len(got) == 3
    _fold(cid, paid, got, "mutual_group")
    for flow in paid:
        decision = ledger_navigation.proven(cid, A, {**flow, "trade_time": flow["clock"]}, "target")
        assert (decision["status"], decision["rule"]) == ("pending", "order_unknown")


def test_a_pair_that_becomes_part_of_a_group_is_decided_again(client, make_case):
    from app.services import tracing
    cid, paid, got = _case(client, make_case, ("10:00:11", "10:00:31", "10:00:51"))
    _fold(cid, paid, got, "120s")
    trace(client, cid, str(paid[2]["id"]))
    anchor = str(paid[2]["id"])

    def dot():
        [found] = graph(client, cid)["trace_pending"]
        assert (found["anchor_id"], found["direction"]) == (anchor, "target")
        return found["reason"]
    # Read from the receipt it is folded with, beside two others of its amount.
    assert dot() == "reverse_ambiguous"
    with db.transaction():
        watched = tracing.watch(cid)
        try:
            _fold(cid, paid, got, "mutual_group")
            tracing.follow_rest(cid, watched)
        finally:
            tracing.unwatch()
    assert dot() == "order_unknown"


@pytest.mark.parametrize("rule,shared", [("120s", True), ("mutual_group", False)])
def test_an_answer_is_shared_only_by_records_known_to_be_one_payment(client, make_case, rule, shared):
    from app.services import tracing
    cid, paid, got = _case(client, make_case, ("10:00:11", "10:00:31", "10:00:51"))
    _fold(cid, paid, got, rule)
    [spent] = db.q_raw("select id from flows where case_id=? and payee_account=?", [cid, D])
    one, other = paid[0]["id"], got[0]["id"]
    read = lambda: {key[0]: (value["state"], value["chosen"]) for key, value in tracing._judgments(cid, [one, other]).items()}
    tracing._judge(cid, one, "target", [spent["id"]])
    assert read() == {one: ("active", [spent["id"]]), **({other: ("active", [spent["id"]])} if shared else {})}
    # The second answer, that no record shows it, takes the place of the first only where both are one payment.
    tracing._judge(cid, other, "target", [other])
    assert read() == {one: ("active", [one] if shared else [spent["id"]]), other: ("active", [other])}
    # Answered apart, known as one payment only later: neither speaks for the other.
    if not shared:
        _fold(cid, paid, got, "120s")
        assert {state for state, _ in read().values()} == {"dormant"}
