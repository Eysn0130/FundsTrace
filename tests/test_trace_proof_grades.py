"""The two grades of a proven trace step (T-A, I3; maintainer 2026-12-10, ruling of the same day).

A destination (source) the rule proves is drawn either way. Its grade says what proves it:
``balance_proven`` (100) when the own ledger's balances chain row by row from the record before the
anchor to the chosen record and show that more than nothing of it must come from the anchor, with the
program-computed amount in the sentence; ``amount_match`` (95) otherwise, the opening balance alone
covering it or the balances not proved there. Expected figures are worked by hand from the synthetic rows.
"""
import pytest

from test_proven_destinations import A, B, C, D, E, NAMES, imported, rows_by, trace

HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要"


def ledger(opening, *rows, drop=None, balances=True):
    """A's statement: ``rows`` of (time, counterparty, 进/出, amount), with an earlier 1.00 receipt from E so
    that the record before the anchor is in the file, and a balance chaining from ``opening`` (cents).
    ``drop`` leaves one row out after its balance was counted (a hidden record)."""
    lines, balance = [HEADER], opening
    for clock, counter, direction, amount in (("2026-04-30 09:00:00", E, "进", "1.00"), *rows):
        cents = round(float(amount) * 100)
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
      "total": "100.00", "sentence": "入账前余额0.00元，出账100.00元全部来自本笔入账。"}),
    # 30.00 before; 20.00 paid first from it, then the 100.00: at least 70.00 of it is the receipt's.
    ("part", 2900, [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 10:00:00", C, "出", "20.00"),
                    ("2026-05-01 11:00:00", D, "出", "100.00")],
     (B, A, "100.00"),
     {"grade": "balance_proven", "score": 100, "basis": "balance_certain", "balance": "part", "certain": "70.00",
      "total": "100.00", "sentence": "入账前余额30.00元，出账中至少70.00元来自本笔入账。"}),
    # 整进散出: 10.00 before, two 50.00 right after; jointly at least 90.00 (each alone only 40.00).
    ("run", 900, [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 10:00:00", C, "出", "50.00"),
                  ("2026-05-01 11:00:00", D, "出", "50.00")],
     (B, A, "100.00"),
     {"grade": "balance_proven", "score": 100, "basis": "balance_certain", "balance": "part", "certain": "90.00",
      "total": "100.00", "sentence": "入账前余额10.00元，出账中至少90.00元来自本笔入账。"}),
    # 100.00 before: the balance alone could pay it.
    ("covers", 9900, [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00")],
     (B, A, "100.00"),
     {"grade": "amount_match", "score": 95, "basis": "exact_amount_unique", "balance": "covers", "certain": None,
      "total": "100.00", "sentence": "入账前余额100.00元不少于本笔入账，唯一等额出账100.00元按金额对应。"}),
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
    assert step["proof"]["sentence"] == "余额未能逐笔核对，唯一等额出账100.00元按金额对应。"


def test_a_ledger_without_balances_is_an_equal_amount_match(client, make_case):
    rows = [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00")]
    cid = _case(client, make_case, "no balance", ledger(-100, *rows, balances=False))
    step = steps(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert (step["proof"]["grade"], step["proof"]["balance"]) == ("amount_match", "unverified")


def test_a_source_is_graded_the_same_way(client, make_case):
    """Tracing the 100.00 payment back: its only equal earlier receipt; nothing was there before it."""
    rows = [("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00")]
    cid = _case(client, make_case, "source", ledger(-100, *rows))
    step = steps(client, cid, rows_by(client, cid)[(A, D, "100.00")], "source")
    assert step["status"] == "proven"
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
    assert step["proof"]["sentence"] == "其余资金已够支付本笔出账，唯一等额入账100.00元按金额对应。"


def test_an_own_record_reached_through_an_event_on_the_wrong_side_is_unverified(client, make_case, database):
    """The anchor is another ledger's record that a confirmed event ties to A's 09:00 receipt; the chosen
    payment stands before that receipt in A's ledger, so the balances cannot prove it came from it."""
    from app import ledger_navigation
    rows = [("2026-05-01 08:00:00", D, "出", "100.00"), ("2026-05-01 09:00:00", B, "进", "100.00"),
            ("2026-05-01 10:00:00", C, "出", "1.00")]
    cid = _case(client, make_case, "bridge", ledger(10000, *rows))
    imported(client, cid, (HEADER + f"\n2026-05-01 12:00:00,{C},{NAMES[C]},{E},{NAMES[E]},出,7.00,CNY,93.00,转账\n").encode(),
             "c.csv")
    ids = rows_by(client, cid)
    anchor, own, chosen = ids[(C, E, "7.00")], ids[(B, A, "100.00")], ids[(A, D, "100.00")]
    for flow_id in (anchor, own):
        database.x("delete from event_members where case_id=? and flow_id=?", [cid, int(flow_id)])
        database.x("insert into event_members(case_id,flow_id,event_id,status,reason) values (?,?,'SYN-EV','confirmed','synthetic')",
                   [cid, int(flow_id)])
    decision = {"status": "proven", "rule": "exact_amount", "rows": [{"id": chosen, "amount": "100.00"}]}
    proof = ledger_navigation.proof(cid, A, {"id": int(anchor), "currency": "CNY"}, decision, "target")
    assert (proof["grade"], proof["balance"]) == ("amount_match", "unverified")
    assert proof["sentence"] == "余额未能逐笔核对，唯一等额出账100.00元按金额对应。"
