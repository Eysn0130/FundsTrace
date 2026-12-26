"""An amount correspondence and its exact conditional share are different decisions.

Expected bounds are worked by hand from the synthetic ledger. A complete
balance chain alone does not prove that the whole amount is attributable.
"""
from decimal import Decimal

import pytest

from test_proven_destinations import A, B, C, D, E, NAMES, imported, rows_by, trace

HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要"


def ledger(opening, *rows, drop=None, balances=True):
    """A's statement: ``rows`` of (time, counterparty, 进/出, amount), with an earlier 1.00 receipt from E so
    that the record before the anchor is in the file, and a balance chaining from ``opening`` (cents).
    ``drop`` leaves one row out after its balance was counted (a hidden record)."""
    lines, balance = [HEADER], opening
    for clock, counter, direction, amount in (("2026-04-30 09:00:00", E, "进", "1.00"), *rows):
        cents = int(Decimal(amount) * 100)
        balance += cents if direction == "进" else -cents
        if clock == drop:
            continue
        value = f"{balance // 100}.{balance % 100:02d}" if balances else ""
        lines.append(",".join([clock, A, NAMES[A], counter, NAMES.get(counter, ""), direction, amount, "CNY", value, "转账"]))
    return ("\n".join(lines) + "\n").encode()


def steps(client, cid, anchor, direction="target"):
    trace(client, cid, anchor, direction)
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"}).json()
    [step] = [step for step in review["review"]["trace_steps"] if step["direction"] == direction]
    return step


def _case(client, make_case, name, content):
    cid = make_case(f"SYN grade {name}")
    imported(client, cid, content, "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    return cid


@pytest.mark.parametrize("name,opening,rows,anchor,expected", [
    # Nothing before the receipt: all of the payment comes from it.
    ("whole", -100, [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00")],
     (B, A, "100.00"),
     {"grade": "balance_proven", "score": 100, "basis": "balance_certain", "balance": "whole", "certain": "100.00",
      "lower": "100.00", "upper": "100.00", "total": "100.00", "sentence": "入账前余额0.00元，出账100.00元全部来自本笔入账。"}),
    # 30.00 before; 20.00 paid first from it, then the 100.00: at least 70.00 of it is the receipt's.
    ("part", 2900, [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 10:00:00", C, "出", "20.00"),
                    ("2026-05-01 11:00:00", D, "出", "100.00")],
     (B, A, "100.00"),
     {"grade": "balance_partial", "score": 70, "basis": "balance_range", "balance": "part", "certain": "70.00",
      "lower": "70.00", "upper": "100.00", "total": "100.00",
      "sentence": "入账前余额30.00元，出账中至少70.00元、至多100.00元来自本笔入账。"}),
    # 整进散出: 10.00 before, two 50.00 right after; jointly at least 90.00 (each alone only 40.00).
    ("run", 900, [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 10:00:00", C, "出", "50.00"),
                  ("2026-05-01 11:00:00", D, "出", "50.00")],
     (B, A, "100.00"),
     {"grade": "balance_partial", "score": 70, "basis": "balance_range", "balance": "part", "certain": "90.00",
      "lower": "90.00", "upper": "100.00", "total": "100.00",
      "sentence": "入账前余额10.00元，出账中至少90.00元、至多100.00元来自本笔入账。"}),
    # 100.00 before: the balance alone could pay it.
    ("covers", 9900, [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00")],
     (B, A, "100.00"),
     {"grade": "amount_match", "score": 95, "basis": "exact_amount_unique", "balance": "covers", "certain": None,
      "lower": "0.00", "upper": "100.00", "total": "100.00",
      "sentence": "入账前余额100.00元已够支付，金额对应，本笔入账可解释0.00元至100.00元。"}),
])
def test_a_destination_is_graded_by_what_its_balances_prove(client, make_case, name, opening, rows, anchor, expected):
    cid = _case(client, make_case, name, ledger(opening, *rows))
    step = steps(client, cid, rows_by(client, cid)[anchor])
    assert step["status"] == "proven"
    assert step["proof"] == {**expected, "currency": "CNY"}
    assert len(step["proof"]["sentence"]) <= 60


def test_a_hidden_record_leaves_an_equal_amount_match(client, make_case):
    """A 5.00 payment between the receipt and the 100.00 is missing from the file (the balance jumps): the
    destination is still the unique equal amount, drawn, but graded 95, the balances not proved there."""
    rows = [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 10:00:00", C, "出", "5.00"),
            ("2026-05-01 11:00:00", D, "出", "100.00")]
    cid = _case(client, make_case, "hidden", ledger(-100, *rows, drop="2026-05-01 10:00:00"))
    step = steps(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert (step["status"], step["rule"]) == ("proven", "exact_amount")
    assert step["proof"]["grade"] == "amount_match" and step["proof"]["score"] == 95
    assert step["proof"]["balance"] == "unverified"
    assert "lower" not in step["proof"] and "upper" not in step["proof"]
    assert step["proof"]["sentence"] == "余额未能逐笔核对，唯一等额出账100.00元按金额对应。"


def test_a_ledger_without_balances_is_an_equal_amount_match(client, make_case):
    rows = [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00")]
    cid = _case(client, make_case, "no balance", ledger(-100, *rows, balances=False))
    step = steps(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert (step["proof"]["grade"], step["proof"]["balance"]) == ("amount_match", "unverified")
    assert "lower" not in step["proof"] and "upper" not in step["proof"]


def test_a_source_is_graded_the_same_way(client, make_case):
    """Tracing the 100.00 payment back: its only equal earlier receipt; nothing was there before it."""
    rows = [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00")]
    cid = _case(client, make_case, "source", ledger(-100, *rows))
    step = steps(client, cid, rows_by(client, cid)[(A, D, "100.00")], "source")
    assert step["status"] == "proven"
    assert (step["proof"]["lower"], step["proof"]["upper"]) == ("100.00", "100.00")
    assert {key: step["proof"][key] for key in ("grade", "score", "basis", "balance", "certain", "sentence")} == {
        "grade": "balance_proven", "score": 100, "basis": "balance_certain", "balance": "whole", "certain": "100.00",
        "sentence": "出账后余额0.00元，本笔出账中至少100.00元来自所选入账。"}


def test_large_amounts_keep_the_sentence_short(client, make_case):
    rows = [("2026-05-01 09:00:00", B, "进", "987654321.99"), ("2026-05-01 10:00:00", C, "出", "1.00"),
            ("2026-05-01 11:00:00", D, "出", "987654321.99")]
    cid = _case(client, make_case, "large", ledger(123456789000, *rows))
    step = steps(client, cid, rows_by(client, cid)[(B, A, "987654321.99")])
    assert step["proof"]["grade"] == "amount_match"
    assert len(step["proof"]["sentence"]) <= 60, step["proof"]["sentence"]


def test_a_source_paid_by_other_receipts_says_so(client, make_case):
    """Nothing before the 100.00 receipt from B, then 500.00 from C, then the 100.00 payment to D: its only
    equal earlier receipt is B's, but C's money alone pays it, so nothing of it must be B's: 95, and the
    sentence says the other funds sufficed (the balance before B's receipt does not cover it)."""
    rows = [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 10:00:00", C, "进", "500.00"),
            ("2026-05-01 11:00:00", D, "出", "100.00")]
    cid = _case(client, make_case, "other funds", ledger(-100, *rows))
    step = steps(client, cid, rows_by(client, cid)[(A, D, "100.00")], "source")
    assert (step["status"], step["rule"]) == ("proven", "exact_amount")
    assert (step["proof"]["grade"], step["proof"]["balance"], step["proof"]["certain"]) == ("amount_match", "covers", None)
    assert (step["proof"]["score"], step["proof"]["lower"], step["proof"]["upper"]) == (95, "0.00", "100.00")
    assert step["proof"]["sentence"] == "其余入账已够支付，金额对应，所选入账可解释0.00元至100.00元。"


def test_an_own_record_reached_through_an_event_on_the_wrong_side_is_unverified(client, make_case, database):
    """The anchor is B's record of what it paid A, that a confirmed event ties to A's 09:00 receipt; the chosen
    payment stands before that receipt in A's ledger, so the balances cannot prove it came from it."""
    from app import ledger_navigation
    rows = [("2026-05-01 08:00:00", D, "出", "100.00"), ("2026-05-01 09:00:00", B, "进", "100.00"),
            ("2026-05-01 10:00:00", C, "出", "1.00")]
    cid = _case(client, make_case, "bridge", ledger(10000, *rows))
    imported(client, cid, (HEADER + f"\n2026-05-01 09:00:00,{B},{NAMES[B]},{A},{NAMES[A]},出,100.00,CNY,93.00,转账\n").encode(),
             "b.csv")
    flows = {(row["self_account"], row["payer_account"], row["payee_account"]): row for row in database.q(
        "select * from effective_flows where case_id=? and amount=100", [cid])}
    anchor, own, chosen = (flows[key]["id"] for key in ((B, B, A), (A, B, A), (A, A, D)))
    for flow_id in (anchor, own):
        database.x("delete from event_members where case_id=? and flow_id=?", [cid, int(flow_id)])
        database.x("insert into event_members(case_id,flow_id,event_id,status,reason) values (?,?,'SYN-EV','confirmed','synthetic')",
                   [cid, int(flow_id)])
    decision = {"status": "proven", "rule": "exact_amount", "rows": [{"id": chosen, "amount": "100.00"}]}
    assert ledger_navigation.own_record(cid, A, flows[B, B, A])[0]["id"] == own
    proof = ledger_navigation.proof(cid, A, flows[B, B, A], decision, "target")
    assert (proof["grade"], proof["balance"]) == ("amount_match", "unverified")
    assert proof["sentence"] == "余额未能逐笔核对，唯一等额出账100.00元按金额对应。"



def test_reverse_correspondence_has_a_partial_lower_bound_when_new_money_arrives(client, make_case):
    rows = [("2026-05-01 09:00:00", B, "进", "100.00"),
            ("2026-05-01 10:00:00", C, "进", "30.01"),
            ("2026-05-01 11:00:00", D, "出", "100.00")]
    cid = _case(client, make_case, "source mixed", ledger(-100, *rows))
    step = steps(client, cid, rows_by(client, cid)[(A, D, "100.00")], "source")
    assert (step["status"], step["rule"]) == ("proven", "exact_amount")
    assert step["proof"] == {
        "grade": "balance_partial", "score": 70, "basis": "balance_range", "balance": "part",
        "certain": "69.99", "lower": "69.99", "upper": "100.00", "total": "100.00", "currency": "CNY",
        "sentence": "期间另有入账，出账中至少69.99元、至多100.00元来自所选入账。"}


def test_partial_share_keeps_the_last_cent_at_large_scale(client, make_case):
    amount = "90071992547409.91"
    rows = [("2026-05-01 09:00:00", B, "进", amount), ("2026-05-01 11:00:00", D, "出", amount)]
    cid = _case(client, make_case, "large exact cents", ledger(-99, *rows))
    proof = steps(client, cid, rows_by(client, cid)[(B, A, amount)])["proof"]
    assert (proof["certain"], proof["lower"], proof["upper"], proof["total"]) == (
        "90071992547409.90", "90071992547409.90", amount, amount)
    assert proof["score"] == 70 and len(proof["sentence"]) <= 60


@pytest.mark.parametrize("paid,refill,lower,upper,score,balance", [
    ("30.00", "50.00", "50.00", "70.00", 70, "part"),
    ("100.00", "100.00", "0.00", "0.00", 95, "excluded"),
])
def test_conditional_upper_bound_cannot_spend_the_same_money_twice(
        client, database, make_case, paid, refill, lower, upper, score, balance):
    """Exercise allocation for a given correspondence, separately from automated window selection."""
    from app import ledger_navigation

    rows = [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 09:30:00", C, "出", paid),
            ("2026-05-01 10:00:00", E, "进", refill), ("2026-05-01 11:00:00", D, "出", "100.00")]
    cid = _case(client, make_case, f"spent {paid}", ledger(-100, *rows))
    records = database.q("select * from effective_flows where case_id=? order by trade_time", [cid])
    anchor, debit = records[1], records[-1]
    decision = {"status": "proven", "rule": "exact_amount", "rows": [debit]}
    proof = ledger_navigation.proof(cid, A, anchor, decision, "target")
    assert (proof["lower"], proof["upper"], proof["score"], proof["balance"]) == (lower, upper, score, balance)
    assert proof["certain"] == (None if lower == "0.00" else lower)
    if upper == "0.00":
        assert "所选入账无法解释这笔出账" in proof["sentence"]
    else:
        assert "至少50.00元、至多70.00元" in proof["sentence"]


def _review(client, cid, anchor, limit=5):
    return client.get(f"/api/context/{anchor}", params={
        "case_id": cid, "canvas_id": 0, "x": limit, "review": "true"}).raise_for_status().json()


def test_other_ledger_round_trip_refutes_apparent_full_contribution(client, make_case):
    from test_trace_barred_dot import statement

    cid = _case(client, make_case, "third ledger", ledger(-100,
        ("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00")))
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    trace(client, cid, anchor)
    [original] = _review(client, cid, anchor)["suggestions"]["targets"]
    assert original["evidence"]["conditional_group_share"] == {"min": "100.00", "max": "100.00"}
    imported(client, cid, statement(C, ("2026-05-01 09:40:00", A, "进", "100.00"),
                                   ("2026-05-01 10:10:00", A, "出", "100.00")), "SYN-other1.csv")
    current = _review(client, cid, anchor)
    assert current["review"]["trace_steps"][0]["status"] == "pending"
    target = rows_by(client, cid)[(A, D, "100.00")]
    [entry] = [item["evidence"] for item in current["suggestions"]["targets"] if target in item["ids"]]
    assert entry["conditional_group_share"] is None
    assert "other_ledger_movement" in entry["reasons"]
    assert "2 笔收支" in entry["judgment"] and "全部来自" not in entry["basis"]


def test_trace_proof_carries_actual_selected_rows_even_outside_card(client, make_case):
    cid = _case(client, make_case, "one visible", ledger(900,
        ("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 09:30:00", C, "出", "1.00"),
        ("2026-05-01 10:00:00", E, "出", "2.00"), ("2026-05-01 11:00:00", D, "出", "100.00")))
    ids = rows_by(client, cid)
    anchor, target = ids[(B, A, "100.00")], ids[(A, D, "100.00")]
    trace(client, cid, anchor)
    card = _review(client, cid, anchor, limit=1)
    assert target not in {row["id"] for row in card["rows"]}
    assert card["review"]["trace_steps"][0]["row_ids"] == [target]


def test_stored_original_refutation_takes_precedence_on_read(client, make_case, monkeypatch):
    from app.services import trace_review

    cid = _case(client, make_case, "refuted", ledger(-100,
        ("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00")))
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    monkeypatch.setattr(trace_review, "auto_verify", lambda case, ids, anchors=None: {
        int(i): {"evidence_status": "refuted"} for i in ids})
    assert trace(client, cid, anchor)["decision"]["rule"] == "original_refuted"
    [step] = _review(client, cid, anchor)["review"]["trace_steps"]
    assert step["status"] == "pending" and step["rule"] == "original_refuted" and "proof" not in step


def test_minute_precision_does_not_override_a_posting_order(client, make_case):
    from test_principal_book_model import book_row, import_books

    cid = make_case("SYN minute and second")
    credit = book_row("B", "A", "B", "100.00", "100.00", 0, 2, "credit")
    debit = book_row("B", "B", "C", "100.00", "0.00", 0, 1, "debit")
    credit["交易时间"], debit["交易时间"] = "2026-01-01 10:00", "2026-01-01 10:00:30"
    ids = import_books(client, cid, [debit, credit])
    card = _review(client, cid, ids["SYN-B1-credit"]["id"])
    [entry] = [item["evidence"] for item in card["suggestions"]["targets"]
               if ids["SYN-B1-debit"]["id"] in item["ids"]]
    assert not entry["checks"]["order"]
    assert entry["conditional_group_share"] == {"min": "0.00", "max": "0.00"}
    assert "早于入账" in entry["judgment"]


def test_coarse_utc_window_includes_millisecond_competitors_in_posting_order(client, make_case):
    from test_principal_book_model import book_row, import_books

    cid = make_case("SYN UTC end precision")
    rows = []
    for serial, clock, payer, payee, balance, order in [
        ("source", "09:59:55", "A", "B", "100.00", 1),
        ("first", "10:00:00.100000", "B", "XX", "0.00", 2),
        ("refill", "10:00:00.200000", "YY", "B", "100.00", 3),
        ("selected", "10:00:00", "B", "C", "0.00", 4),
    ]:
        entry = book_row("B", payer, payee, "100.00", balance, 0, order, serial)
        entry["交易时间"] = f"2026-01-01 {clock}+00:00"
        rows.append(entry)
    ids = import_books(client, cid, rows)
    card = _review(client, cid, ids["SYN-B1-source"]["id"], limit=1)
    [evidence] = [g["evidence"] for g in card["suggestions"]["targets"] if ids["SYN-B1-selected"]["id"] in g["ids"]]
    assert evidence["conditional_group_share"] == {"min": "0.00", "max": "0.00"}
    assert evidence["other_entries"]["out"] == {"count": 1, "amount": "100.00"}


def test_withdrawn_destination_stays_withdrawn_on_the_card(client, make_case):
    from test_trace_barred_dot import statement

    cid = make_case("SYN withdraw traced debit")
    imported(client, cid, statement(A, ("2026-05-01 09:00:01", B, "进", "100.00")), "SYN-first.csv")
    later = imported(client, cid, statement(A, ("2026-05-01 10:45:02", D, "出", "100.00")), "SYN-next.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    assert trace(client, cid, anchor)["decision"]["status"] == "proven"
    client.delete(f"/api/batches/{later['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    [step] = _review(client, cid, anchor)["review"]["trace_steps"]
    assert (step["status"], step["rule"]) == ("pending", "destination_withdrawn")
    assert "proof" not in step and "basis" not in step
