"""One payment booked by both ledgers: the step is read from the account's own record, whichever the canvas keeps."""
import json

from app import db, ledger_navigation
from app.services import tracing
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, statement, trace
from test_trace_group_folds import _fold
from test_trace_refresh import settled
from test_trace_route import _register_payee

import pytest

SPLIT = f"{A[:4]}-{A[4:8]}-{A[8:12]}-{A[12:]}"


def _balanced(*rows):
    lines = statement(A, *(row[:4] for row in rows)).decode().splitlines()
    return "".join(f"{line},{value}\n" for line, value in zip(lines, ["余额", *(row[4] for row in rows)], strict=True)).encode()


def _case(client, make_case, *own, paid="2026-05-19 10:00:01", written=A):
    """B's ledger pays A 100 at ``paid``; A's own ledger holds the rows given."""
    cid = make_case("SYN both ledgers")
    imported(client, cid, statement(B, (paid, A, "出", "100.00")), "b.csv")
    imported(client, cid, _balanced(*own).replace(A.encode(), written.encode()), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    settled(client, cid)
    rows = db.q("select *,cast(trade_time as varchar) clock from effective_flows where case_id=? order by trade_time,id", [cid])
    rows = [{**row, "trade_time": row["clock"]} for row in rows if row["payer_account"] == B]
    return cid, *([row for row in rows if row["self_account"] == own] for own in (B, A))


@pytest.mark.parametrize("clock,near", [("09:58:30", True), ("09:57:00", False)])
def test_two_ledgers_clocks_may_differ_by_two_minutes(client, make_case, clock, near):
    """C's ledger alone states a payment A made shortly before B's money came: within what two clocks differ by, it
    may have come after, and have taken part of that money."""
    cid = make_case("SYN clocks of two ledgers")
    imported(client, cid, statement(A, ("2026-05-19 08:00:00", E, "进", "1.00"), ("2026-05-19 10:00:01", B, "进", "100.00"),
                                    ("2026-05-19 11:00:00", D, "出", "100.00"), ("2026-05-19 12:00:00", E, "进", "7.00")), "a.csv")
    imported(client, cid, statement(C, (f"2026-05-19 {clock}", A, "进", "60.00")), "c.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    settled(client, cid)
    anchor = rows_by(client, cid)[B, A, "100.00"]
    [row] = db.q("select *,cast(trade_time as varchar) _precise_time from effective_flows where case_id=? and id=?", [cid, int(anchor)])
    decision = ledger_navigation.proven(cid, A, tracing._anchor(row), "target")
    assert (decision["status"], decision["rule"]) == ("pending", "order_unknown" if near else "equal_sum_alone")


LATE = [("2026-05-19 08:00:00", E, "出", "1.00", "100.00"), ("2026-05-19 10:20:00", D, "出", "100.00", "0.00"),
        ("2026-05-19 10:30:11", B, "进", "100.00", "100.00"), ("2026-05-19 10:40:00", C, "出", "100.00", "0.00"),
        ("2026-05-19 11:00:00", E, "进", "7.00", "7.00")]


@pytest.mark.parametrize("written", [A, SPLIT], ids=["one spelling", "two spellings"])
@pytest.mark.parametrize("folded", [True, False])
def test_money_paid_out_before_it_arrived_is_never_its_destination(client, make_case, folded, written):
    """B paid at 10:00 and A received at 10:30: the equal payment A made at 10:20 is not of this money."""
    cid, [theirs], [ours] = _case(client, make_case, *LATE, written=written)
    db.x("delete from mirror_pairs where case_id=?", [cid])
    if folded:
        _fold(cid, [theirs], [ours], "three_day")
    decision = ledger_navigation.proven(cid, A, theirs, "target")
    paid = [row["payee_account"] for row in decision["rows"]]
    assert (decision["status"], decision["rule"], paid) == (
        ("proven", "exact_amount", [C]) if folded else ("pending", "order_unknown", []))
    if folded:
        assert ledger_navigation.proof(cid, A, theirs, decision, "target") == ledger_navigation.proof(cid, A, ours, decision, "target")


def test_the_kept_one_of_a_repeated_own_record_is_read(client, make_case):
    cid, [theirs], own = _case(client, make_case, LATE[0], *([LATE[2]] * 1), ("2026-05-19 10:30:11", B, "进", "100.00", "200.00"), *LATE[3:])
    assert len(own) == 2
    for flow in own:
        db.x("insert or replace into same_side_folds(case_id,flow_id,kept_id) values (?,?,?)", [cid, flow["id"], own[1]["id"]])
    _fold(cid, [theirs], own[1:], "120s")
    assert ledger_navigation.own_record(cid, A, theirs)[0]["id"] == own[1]["id"]


@pytest.mark.usefixtures("read_from")
def test_the_balances_of_the_own_ledger_answer_a_step_started_from_the_other(client, make_case):
    """Mixed money: the range is the same from either record."""
    rows = [("2026-05-19 08:00:00", E, "出", "1.00", "50.00"), ("2026-05-21 09:00:00", B, "进", "100.00", "150.00"),
            ("2026-05-21 10:00:00", D, "出", "120.00", "30.00"), ("2026-05-21 11:00:00", E, "进", "5.00", "35.00")]
    cid, [theirs], [ours] = _case(client, make_case, *rows)
    db.x("delete from mirror_pairs where case_id=?", [cid])
    _fold(cid, [theirs], [ours], "three_day")

    def step(flow):
        with db.transaction():
            row = db.q("select *,cast(trade_time as varchar) _precise_time from effective_flows where case_id=? and id=?", [cid, flow["id"]])
            answer = tracing.decide(cid, A, tracing._anchor(row[0]), "target", canvas_id=0)
        return answer["status"], answer["rule"], (answer.get("_route") or {}).get("proof")
    assert step(theirs) == step(ours)
    assert step(theirs)[2]


@pytest.mark.parametrize("hour,reached", [("2026-05-22 10:30:00", True), ("2026-05-19 10:30:00", False)])
def test_a_change_reaches_the_step_through_the_own_records_window(client, make_case, hour, reached):
    """B states the payment on 05-19, A's ledger on 05-22: only what stands about the latter bears on the step."""
    rows = [("2026-05-18 08:00:00", E, "出", "1.00", "50.00"), ("2026-05-19 09:00:00", E, "进", "1.00", "51.00"),
            ("2026-05-19 11:00:00", E, "出", "1.00", "50.00"), ("2026-05-20 08:00:00", E, "进", "2.00", "52.00"),
            ("2026-05-21 08:00:00", E, "出", "2.00", "50.00"), ("2026-05-22 09:00:00", B, "进", "100.00", "150.00"),
            ("2026-05-22 11:00:00", D, "出", "100.00", "50.00"), ("2026-05-23 11:00:00", E, "进", "5.00", "55.00")]
    cid, [theirs], [ours] = _case(client, make_case, *rows)
    db.x("delete from mirror_pairs where case_id=?", [cid])
    _fold(cid, [theirs], [ours], "three_day")
    change = {"accounts": {A}, "clock": ledger_navigation.transaction_time.clock({**ours, "trade_time": hour}), "own": A, "zoned": False}
    request = {"canvas_id": 0, "anchor_id": theirs["id"], "direction": "target", "drawn_ids": "[]"}
    assert bool(tracing._reachable(cid, [(request, theirs, A)], [change], set())[0]) == reached


def test_the_source_of_a_payment_is_read_from_the_payers_own_record(client, make_case):
    """A paid C at 10:40; C's ledger books it at 10:45, after another 100 had come to A."""
    cid = make_case("SYN source")
    imported(client, cid, _balanced(("2026-05-19 10:00:00", E, "出", "1.00", "0.00"), ("2026-05-19 10:30:00", B, "进", "100.00", "100.00"),
        ("2026-05-19 10:40:00", C, "出", "100.00", "0.00"), ("2026-05-19 10:43:00", D, "进", "100.00", "100.00"),
        ("2026-05-19 11:00:00", E, "出", "7.00", "93.00")), "a.csv")
    imported(client, cid, statement(C, ("2026-05-19 10:45:00", A, "进", "100.00")), "c.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    settled(client, cid)
    rows = db.q("select *,cast(trade_time as varchar) clock from effective_flows where case_id=? and payee_account=?", [cid, C])
    [ours], [theirs] = ([{**row, "trade_time": row["clock"]} for row in rows if row["self_account"] == own] for own in (A, C))
    db.x("delete from mirror_pairs where case_id=?", [cid])
    assert ledger_navigation.proven(cid, A, theirs, "source")["rule"] == "order_unknown"
    _fold(cid, [theirs], [ours], "three_day")
    decision = ledger_navigation.proven(cid, A, theirs, "source")
    assert decision["status"] == "proven" and [row["payer_account"] for row in decision["rows"]] == [B]


def _two_ended(content):
    lines = ["交易时间,本方账号,付款账号,收款账号,收付标志,交易金额,交易币种,余额"]
    for line in content.decode().splitlines()[1:]:
        clock, own, _, peer, _, flag, amount, currency, *rest = line.split(",")
        payer, payee = (peer, own) if flag == "进" else (own, peer)
        lines.append(",".join([clock, own, payer, payee, flag, amount, currency, rest[-1]]))
    return ("\n".join(lines) + "\n").encode()


@pytest.mark.parametrize("peer,written,altered", [(C, SPLIT, True), (C, SPLIT, False), (B, A, False)],
                         ids=["refuted", "supported", "paid back"])
def test_the_original_is_checked_as_from_the_own_record(client, make_case, peer, written, altered):
    """The account the destination shares with the step is the one its own ledger writes."""
    cid = make_case("SYN two ended")
    imported(client, cid, statement(B, ("2026-05-19 10:00:01", A, "出", "100.00")), "b.csv")
    rows = [("2026-05-19 08:00:00", E, "出", "1.00", "0.00"), ("2026-05-19 10:01:11", B, "进", "100.00", "100.00"),
            ("2026-05-19 10:40:00", peer, "出", "100.00", "0.00"), ("2026-05-19 11:00:00", E, "进", "7.00", "7.00")]
    imported(client, cid, _two_ended(_balanced(*rows)).replace(A.encode(), written.encode()), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    settled(client, cid)
    flows = {(row["self_account"], row["payer_account"]): row["id"] for row in db.q(
        "select id,self_account,payer_account from effective_flows where case_id=? and amount=100", [cid])}
    theirs, ours, paid = flows[B, B], flows[A, B], flows[A, A]
    db.x("delete from mirror_pairs where case_id=?", [cid])
    _fold(cid, [{"id": theirs}], [{"id": ours}], "120s")
    if altered:
        _register_payee(cid, paid, D)
    answers = []
    for anchor in (theirs, ours):
        db.x("delete from trace_verifications where case_id=?", [cid])
        with db.transaction():
            [row] = db.q("select *,cast(trade_time as varchar) _precise_time from effective_flows where case_id=? and id=?", [cid, anchor])
            decision = tracing.decide(cid, A, tracing._anchor(row), "target", canvas_id=0)
            [decision] = tracing.adopt(cid, [decision], [anchor])
        [receipt] = [json.loads(row["receipt_json"]) for row in db.q(
            "select receipt_json from trace_verifications where case_id=?", [cid])]
        assert receipt["anchor_id"] == str(anchor)
        answers.append((decision["status"], decision["rule"], receipt["evidence_status"]))
    assert answers == [("pending", "original_refuted", "refuted") if altered else ("proven", "exact_amount", "supported")] * 2


@pytest.mark.parametrize("written", [A, SPLIT], ids=["one spelling", "two spellings"])
def test_the_first_own_ledger_of_an_account_and_its_withdrawal_reach_every_step(client, make_case, written):
    """Records with no own column stand for the account's ledger until it has one, however far away and however written."""
    cid = make_case("SYN first own ledger")
    rows = [("2026-05-18 08:00:00", A, E, "3.00"), ("2026-05-19 10:00:00", B, A, "100.00"), ("2026-05-19 11:00:00", A, C, "100.00"),
            ("2026-05-20 09:00:00", B, A, "7.00"), ("2026-05-20 10:00:00", A, C, "8.00")]
    imported(client, cid, ("交易时间,付款账号,收款账号,交易金额,币种\n" + "".join(
        f"{clock},{payer},{payee},{amount},CNY\n" for clock, payer, payee, amount in rows)).encode(), "two.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    settled(client, cid)
    found = rows_by(client, cid)
    anchor = found[B, A, "100.00"]
    trace(client, cid, anchor)

    def reasons():
        assert graph(client, cid)["tracked_ids"] == [int(anchor)]
        return [dot["reason"] for dot in graph(client, cid)["trace_pending"]]
    # The one equal amount, with no balance written to prove it.
    assert reasons() == ["equal_sum_alone"]
    own = statement(A, ("2026-09-01 08:00:00", E, "出", "1.00"), ("2026-09-01 09:00:00", E, "进", "2.00"))
    batch = imported(client, cid, own.replace(A.encode(), written.encode()), "own.csv")["result"]["batch_id"]
    settled(client, cid)
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert graph(client, cid)["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "order_unknown"}]
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    settled(client, cid)
    assert reasons() == ["equal_sum_alone"]


def test_the_review_shows_the_records_around_the_own_ledgers_one(client, make_case):
    """What A paid before the money arrived is no candidate for where it went, whichever record the canvas keeps."""
    from test_trace_review import review
    rows = [*LATE[:3], ("2026-05-19 10:40:00", C, "出", "60.00", "40.00"), ("2026-05-19 11:00:00", E, "进", "7.00", "47.00")]
    cid, [theirs], [ours] = _case(client, make_case, *rows)
    db.x("delete from mirror_pairs where case_id=?", [cid])
    _fold(cid, [theirs], [ours], "three_day")
    shown = []
    for flow in (theirs, ours):
        trace(client, cid, str(flow["id"]))
        targets = review(client, cid, str(flow["id"]))["suggestions"]["targets"]
        shown.append([(item["account"], item["ids"]) for item in targets])
    assert shown[0] == shown[1]
    assert [account for account, _ in shown[0]] == [C]


def test_a_payment_told_only_within_its_group_offers_nothing_from_the_other_ledger(client, make_case):
    from test_trace_review import review
    cid, [theirs], [ours] = _case(client, make_case, *LATE)
    db.x("delete from mirror_pairs where case_id=?", [cid])
    _fold(cid, [theirs], [ours], "mutual_group")
    trace(client, cid, str(theirs["id"]))
    assert review(client, cid, str(theirs["id"]), x=5)["suggestions"]["targets"] == []


def test_a_choice_offered_around_the_own_record_is_accepted(client, make_case):
    """The dot opened on the other ledger's record is settled by what its card lists."""
    from test_trace_review import review
    rows = [LATE[0], LATE[2], ("2026-05-19 10:40:00", C, "出", "60.00", "40.00"), ("2026-05-19 10:50:00", E, "出", "60.00", "-20.00")]
    cid, [theirs], [ours] = _case(client, make_case, *rows)
    db.x("delete from mirror_pairs where case_id=?", [cid])
    _fold(cid, [theirs], [ours], "three_day")
    db.x("update flows set balance=null where case_id=?", [cid])
    trace(client, cid, str(theirs["id"]))
    card = review(client, cid, str(theirs["id"]), x=5)
    offered, shown = card["suggestions"]["targets"][0]["ids"], graph(client, cid)
    assert shown["trace_pending"]
    answer = client.put("/api/track/state", json={"case_id": cid, "canvas_id": 0, "expected_ids": shown["tracked_ids"],
        "desired_ids": sorted({*shown["tracked_ids"], *map(int, offered)}), "review_token": card["review"]["token"]})
    assert answer.status_code == 200, answer.text
    assert graph(client, cid)["trace_pending"] == []
