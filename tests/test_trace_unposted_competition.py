"""A balanced pair can hide another payment. Trace both ways through the registered sources."""
import pytest

from app.services import tracing
from test_cross_source_support import register, withdraw
from test_ledger_mirror_pairs import listing
from test_mirror_closed_side_rule import _reopen
from test_mirror_pending_groups import confirm_local_pair
from test_mirror_second_review import HEAD, book
from test_proven_destinations import A, B, C, D, E, NAMES, graph, imported, judge, rows_by, statement, trace
from test_trace_direction_contradicted import _book
from test_trace_retained_until import _ROWS
from test_trace_review import review
from test_trace_route_split_block import _FORCED, _LATER, _MIXED


def _main(client, cid):
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()


def _step(client, cid, anchor):
    [step] = review(client, cid, anchor, x=5)["review"]["trace_steps"]
    return step


def _gap(clock, side, *, owner=A, peer=C, currency="CNY", status="1", second=None, balance="", amount="50.00"):
    stamp = "2026-05-19 " + clock
    return [stamp, owner, NAMES[owner], peer, NAMES[peer], side, amount, balance, currency,
            "SYN-" + clock, "转账", "", "2026-05-19 " + second if second else stamp, status]


def _add(client, cid, gaps, reasons):
    # Only this unrelated row posts. Its clock cannot locate the other rows of the batch.
    distant = "2026-09-21 10:00:12"
    posted = [distant, E, "戊", B, "乙", "借", "7.00", "100.00", "CNY", "SYN-Z", "转账", "", distant, "1"]
    source = register(client, cid, book("other.csv", [*gaps, posted], head=[*HEAD, "交易日期时间", "交易是否成功"]))
    assert len(gaps) == len(reasons)
    for index, reason in enumerate(reasons, 2):
        row = source["rows"][index]
        assert (row["disposition"], row["reason_code"], row["flow_id"]) == ("unresolved", reason, None)
    return source


def _matched(client, cid):
    imported(client, cid, _book(("08:00:00", E, "出", "1.00", "0.00"), ("09:00:00", B, "进", "50.00", "50.00"),
                                 ("10:00:00", D, "出", "50.00", "0.00"), ("11:00:00", C, "进", "1.00", "1.00")),
             "own.csv")
    _main(client, cid)
    ids = rows_by(client, cid)
    return ids[B, A, "50.00"], ids[A, D, "50.00"]


@pytest.mark.parametrize("direction", ["target", "source"])
@pytest.mark.parametrize("reason", ["conflicting_time", "invalid_direction", "unknown_status"])
def test_unposted_rivals_retract_an_exact_step_and_withdrawal_restores_it(client, make_case, database, direction, reason):
    cid = make_case()
    credit, debit = _matched(client, cid)
    anchor, chosen = (credit, debit) if direction == "target" else (debit, credit)
    assert trace(client, cid, anchor, direction)["picked_ids"] == [chosen]
    original = _step(client, cid, anchor)
    assert (original["proof"]["score"], original["proof"]["certain"]) == (100, "50.00")
    if reason == "conflicting_time":
        # 50 -> 0 -> 50. The later debit could consume the refill instead of the selected credit.
        gaps = [_gap("09:20:12", "借", peer=E, second="09:20:14", balance="0.00"),
                _gap("09:30:12", "贷", second="09:30:14", balance="50.00")]
    elif reason == "invalid_direction":
        gaps = [_gap("09:20:12", "未释义")]
    else:
        gaps = [_gap("09:20:12", "借" if direction == "target" else "贷", status="02")]
    batch = _add(client, cid, gaps, [reason] * len(gaps))
    for cold in (False, True):
        if cold:
            _reopen(database)
        view = graph(client, cid)
        assert not view["trace_stale"] and view["tracked_ids"] == [int(anchor)]
        assert view["trace_pending"] == [{"anchor_id": anchor, "direction": direction, "reason": "order_unknown"}]
        assert _step(client, cid, anchor) == {"direction": direction, "status": "pending", "rule": "order_unknown"}
    detail = trace(client, cid, anchor, direction, x=1)
    assert detail["picked_ids"] == [] and detail["candidate_ids"] == [chosen]
    assert withdraw(client, cid, batch) == 200
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), int(chosen)}
    assert not graph(client, cid)["trace_pending"] and _step(client, cid, anchor) == original


def test_unrelated_ledger_currency_and_times_keep_the_proved_amount(client, make_case):
    cid = make_case()
    credit, debit = _matched(client, cid)
    gaps = [_gap("09:20:12", "借", owner=B, status="02"), _gap("09:30:12", "未释义", currency="USD"),
            _gap("15:00:00", "未释义"), _gap("10:30:00", "借", status="02", amount="5.00")]
    _add(client, cid, gaps, ["unknown_status", "invalid_direction", "invalid_direction", "unknown_status"])
    for anchor, chosen, direction in ((credit, debit, "target"), (debit, credit, "source")):
        assert trace(client, cid, anchor, direction)["picked_ids"] == [chosen]
        assert _step(client, cid, anchor)["proof"]["certain"] == "50.00"


def test_other_book_and_reverse_rival_stay_active_until_each_is_withdrawn(client, make_case):
    cid = make_case()
    credit, debit = _matched(client, cid)
    assert trace(client, cid, credit)["picked_ids"] == [debit]
    other = _add(client, cid, [_gap("09:15:00", "贷", owner=C, peer=A, status="02")], ["unknown_status"])
    assert graph(client, cid)["tracked_ids"] == [int(credit)]
    reverse = _add(client, cid, [_gap("08:30:00", "贷", status="02")], ["unknown_status"])
    assert withdraw(client, cid, other) == 200
    assert graph(client, cid)["tracked_ids"] == [int(credit)]
    assert not trace(client, cid, credit)["picked_ids"]
    judge(client, cid, credit, debit)
    assert withdraw(client, cid, reverse) == 200
    assert _step(client, cid, credit)["rule"] == "user_judgment"
    assert set(graph(client, cid)["tracked_ids"]) == {int(credit), int(debit)}


def test_visible_automatic_credit_keeps_its_dot_but_not_the_unproved_debit(client, make_case):
    cid = make_case()
    credit, debit = _matched(client, cid)
    client.post("/api/track", json={"case_id": cid, "flow_ids": [int(credit)]}).raise_for_status()
    client.post("/api/main-accounts", json={"case_id": cid, "account": D}).raise_for_status()
    assert set(graph(client, cid)["tracked_ids"]) == {int(credit), int(debit)}
    source = _add(client, cid, [_gap("09:40:00", "未释义")], ["invalid_direction"])
    current = graph(client, cid)
    assert current["tracked_ids"] == [int(credit)]
    assert current["trace_pending"] == [{"anchor_id": credit, "direction": "target", "reason": "order_unknown"}]
    assert _step(client, cid, credit)["withdrawn"] == "order_unknown"
    assert withdraw(client, cid, source) == 200
    assert set(graph(client, cid)["tracked_ids"]) == {int(credit), int(debit)}
    assert not graph(client, cid)["trace_pending"]


def _mirrors(client, cid, rows):
    imported(client, cid, _book(*rows), "own.csv")
    amount = rows[1][3]
    imported(client, cid, statement(B, ("2026-05-19 09:00:02", A, "出", amount)), "payer.csv")
    ids = {row["raw_self_account"]: row["id"] for row in listing(client, cid)["items"]
           if row["amount"] == amount and row["raw_payee_account"] == A}
    confirm_local_pair(client, cid, [ids[A], ids[B]])
    _main(client, cid)
    return ids[B], ids[A]


def test_mirror_retention_depends_on_the_receiving_book_without_a_retrace(client, make_case, database):
    cid = make_case()
    peer, _ = _mirrors(client, cid, _ROWS)
    assert trace(client, cid, peer)["decision"]["rule"] == "retained_until"
    batch = _add(client, cid, [_gap("10:15:00", "未释义")], ["invalid_direction"])
    for cold in (False, True):
        if cold:
            _reopen(database)
        view = graph(client, cid)
        assert not view["trace_stale"] and view["tracked_ids"] == [int(peer)]
        assert view["trace_pending"] == [{"anchor_id": peer, "direction": "target", "reason": "window_empty"}]
        assert _step(client, cid, peer)["rule"] == "window_empty"
    assert withdraw(client, cid, batch) == 200
    assert not graph(client, cid)["trace_pending"]
    assert _step(client, cid, peer)["until"] == "2026-05-19 11:00:00"


@pytest.mark.parametrize("kind,lower,upper,score", [
    ("equal", "100.03", "100.03", 100), ("forced", "50.03", "50.03", 100), ("mixed", "49.03", "50.03", 70)])
def test_mirror_uses_the_same_verified_posting_for_the_route_and_grade(
        client, make_case, database, kind, lower, upper, score):
    cid = make_case()
    book_rows = _MIXED if kind == "mixed" else _FORCED
    rows = ([*_FORCED[:2], *_LATER, ("10:00:00", C, "出", "100.03", "0.00")] if kind == "equal"
            else [*book_rows[:3], *_LATER, book_rows[-1]])
    peer, own = _mirrors(client, cid, rows)
    ids = rows_by(client, cid)
    expected = ([ids[A, C, "100.03"]] if kind == "equal" else
                [ids[A, C, "20.01"], ids[A, D, "30.02"]] if kind == "forced" else [])
    for anchor in (peer, own):
        detail = trace(client, cid, anchor, x=1)
        assert detail["anchor_id"] == int(anchor) and detail["picked_ids"] == expected
    _reopen(database)
    step = _step(client, cid, peer)
    assert step == _step(client, cid, own)
    proof = step["proof"]
    assert (proof["lower"], proof["upper"], proof["score"]) == (lower, upper, score)
    assert proof["chain"] == "time" and proof["certain"] == lower
    if kind == "forced":
        assert tracing.route_receipt(cid, 0, peer, reread=True)["proof"] == proof
        batch = _add(client, cid, [_gap("10:15:00", "未释义")], ["invalid_direction"])
        assert set(graph(client, cid)["tracked_ids"]) == {int(peer), int(own)}
        for anchor in (peer, own):
            assert tracing.route_receipt(cid, 0, anchor) is None
            assert "proof" not in _step(client, cid, anchor)
        assert withdraw(client, cid, batch) == 200
        assert _step(client, cid, peer) == _step(client, cid, own) == step


def test_reverse_grades_the_payers_posting_from_either_side(client, make_case):
    cid = make_case()
    imported(client, cid, _book(*_FORCED[:2], *_LATER, ("10:00:00", C, "出", "100.03", "0.00")), "own.csv")
    imported(client, cid, statement(C, ("2026-05-19 10:00:02", A, "进", "100.03")), "receiver.csv")
    credit = rows_by(client, cid)[B, A, "100.03"]
    debits = [row["id"] for row in listing(client, cid)["items"]
              if row["amount"] == "100.03" and row["raw_payer_account"] == A]
    confirm_local_pair(client, cid, debits)
    _main(client, cid)
    for anchor in debits:
        assert trace(client, cid, anchor, "source")["picked_ids"] == [credit]
        proof = _step(client, cid, anchor)["proof"]
        assert (proof["score"], proof["certain"], proof["chain"]) == (100, "100.03", "time")


@pytest.mark.parametrize("direction", ["target", "source"])
@pytest.mark.parametrize("currency,competes", [("CNY", True), ("USD", False)])
def test_unoriented_rival_without_any_balance_field(client, make_case, database, direction, currency, competes):
    cid = make_case()
    credit, debit = _matched(client, cid)
    anchor, chosen = (credit, debit) if direction == "target" else (debit, credit)
    assert trace(client, cid, anchor, direction)["picked_ids"] == [chosen]
    proof = _step(client, cid, anchor)
    gap = _gap("09:21:00", "未释义", currency=currency)
    separate = _gap("13:02:00", "借", owner=E, peer=B, amount="7.00")
    select = [i for i, name in enumerate(HEAD) if name != "余额"]
    batch = register(client, cid, book("supplement.csv", [[row[i] for i in select] for row in (gap, separate)],
                                       head=[HEAD[i] for i in select]))
    assert batch["rows"][2]["reason_code"] == "invalid_direction" and not batch["rows"][2]["flow_id"]
    for cold in (False, True):
        if cold:
            _reopen(database)
        step = _step(client, cid, anchor)
        if competes:
            assert step == {"direction": direction, "status": "pending", "rule": "order_unknown"}
            assert graph(client, cid)["tracked_ids"] == [int(anchor)]
        else:
            assert step == proof and not graph(client, cid)["trace_pending"]
    assert withdraw(client, cid, batch) == 200
    assert _step(client, cid, anchor) == proof


def test_mirror_keeps_the_joint_ten_yuan_opening_interval(client, make_case, database):
    cid = make_case()
    # Either the existing 10 yuan or the new deposit may pay part of the 50.03.
    peer, own = _mirrors(client, cid, [
        ("08:00:00", E, "进", "10.00", "10.00"), ("09:00:00", B, "进", "100.03", "110.03"),
        ("10:00:00", C, "出", "20.01", "90.02"), ("11:00:00", D, "出", "30.02", "60.00")])
    for anchor in (own, peer):
        assert not trace(client, cid, anchor, x=1)["picked_ids"]
    _reopen(database)
    for anchor in (own, peer):
        step = _step(client, cid, anchor)
        assert step["status"] == "pending" and step["conditional_range"]
        proof = step["proof"]
        assert (proof["lower"], proof["upper"]) == ("40.03", "50.03")
        assert proof["score"] < 100 and tracing.route_receipt(cid, 0, anchor) is None
