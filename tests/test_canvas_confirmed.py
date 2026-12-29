"""An answer of the canvas states of a sum what is certain and what is open, the same as every screen.

A payment two books write in unlike amounts counts by its receipts; what they leave stays beside a sum of what one
party was paid. All synthetic."""
from decimal import Decimal
import re

import pytest

from app import confirmed_totals
from app.services import canvas_flows, case_database
from test_confirmed_totals import HOLDER, PAYER as A, asked  # noqa: F401
from test_mirror_unequal import ASKED, PAYEE, PAYER, questions
from test_mirror_unequal_answers import answer


def ask(case, **target):
    snap = case_database.snapshot(int(case))
    try:
        return canvas_flows.Flows(canvas_flows.Facts(), print).read(snap, target)
    finally:
        case_database.release(int(case))


def first(text):
    return text.split("\n\n")[1]


def test_an_answer_states_what_is_certain_and_what_is_open_as_the_screens_do(client, asked):  # noqa: F811
    said = ask(asked, payer=A)
    split = client.get("/api/account-registry/profile", params={"case_id": asked, "account": A}).json()["out_certainty"]
    assert [(one["cnt"], one["amount_totals"][0]["amount"]) for one in (split["confirmed"], split["open"])] == [(4, "4600.00"), (4, "4600.00")]
    assert first(said).endswith("共 8 笔，合计 CNY 9,200.00。其中 4 组待核，暂按原样分别计。已确认 4 笔 CNY 4,600.00，待认定 4 笔 CNY 4,600.00。")
    # What came in and what went out are not one sum: only the open part of the whole is told.
    whole = client.get(f"/api/v1/cases/{asked}/stats").json()["certainty"]["open"]
    assert (whole["cnt"], whole["amount_totals"][0]["amount"]) == (6, "20600.00")
    assert first(ask(asked)).endswith("待认定 6 笔 CNY 20,600.00，其余已确认。")
    # Its possible second record stands under another account: of this sum nothing can fall away.
    assert "待认定" not in ask(asked, payee=HOLDER) and "待核" not in ask(asked, payee=HOLDER)


@pytest.mark.parametrize("state", ["pending", "failed"])
def test_nothing_is_called_certain_before_the_books_are_compared(asked, monkeypatch, state):  # noqa: F811
    monkeypatch.setattr(confirmed_totals, "state", lambda case: state)
    said = ask(asked, payer=A)
    assert "各份流水的比对未完成，这里的笔数和合计尚未确认。" in said and "已确认" not in said and "共 8 笔" in said


LEFT = "在收款方账上没有对应的收款"


@pytest.mark.parametrize("form, open_, sure, falls, left", [
    ("fee in its own column", "共 2 笔，合计 CNY 2,005.00", "1 笔 CNY 1,000.00", "1 笔 CNY 1,005.00", "CNY 5.00，"),
    ("one part of two is held", "共 2 笔，合计 CNY 2,884.30", "1 笔 CNY 721.07", "1 笔 CNY 2,163.23", "CNY 1,442.16（1 笔），")])
def test_a_sum_paid_to_someone_holds_what_reached_them(client, make_case, form, open_, sure, falls, left):
    case, [question] = questions(client, make_case, *ASKED[form][1])
    both = {"payer": PAYER, "payee": PAYEE}
    assert first(ask(case, **both)).endswith(f"{open_}。其中 1 组待核，暂按原样分别计。已确认 {sure}，待认定 {falls}。")
    assert answer(client, case, question, "same").status_code == 200
    count, amount = sure.split(" 笔 ")
    for target in (both, {"payee": PAYEE}, {"party": PAYEE}):
        said = ask(case, **target)
        assert f"付款方账上多记的 {left}{LEFT}（手续费等差额，或另一部分款），没有计入。" in said and "待认定" not in said, (target, said)
    # What was called certain before is what is counted now.
    assert first(ask(case, **both)).endswith(f"共 {count} 笔，合计 {amount}。")
    received = client.get("/api/account-registry/profile", params={"case_id": case, "account": PAYEE}).json()["in_amt"]
    assert f"，合计 CNY {Decimal(received):,.2f}，" in first(ask(case, payee=PAYEE))
    # The payer did pay it: it stands in what went out, beside no one more.
    out = client.get("/api/account-registry/profile", params={"case_id": case, "account": PAYER}).json()
    for target in ({"payer": PAYER}, {"party": PAYER}, {}):
        said = ask(case, **target)
        assert f"付款方账上多记的 {left}{LEFT}（手续费等差额，或另一部分款），计在付款方的付出里。" in said, (target, said)
        assert "| 7 个对方 |" in said or "| 14 个对方 |" in said, (target, said)
    said = ask(case, payer=PAYER, by="对方")
    paid = [Decimal(amount.replace(",", "")) for amount in re.findall(r"\| ([\d,.]+) \|$", said, re.M)]
    assert "| 收款方账上没有对应的部分 |" in said and len(paid) == 9 and "未写对方" not in said
    assert sum(paid) == Decimal(out["out_amt"]) and f"合计 CNY {sum(paid):,.2f}" in said, (out, said)


def test_a_payment_written_in_two_currencies_is_one_in_each(client, make_case):
    case, [question] = questions(client, make_case, *ASKED["exchange, dollars to yuan"][1])
    both = {"payer": PAYER, "payee": PAYEE}
    sums = "合计 CNY 25,276.78（1 笔）、USD 3,499.00（1 笔）。"
    assert first(ask(case, **both)).endswith("共 2 笔，" + sums + "其中 1 组待核，暂按原样分别计。有 1 笔可能与另一币种的一笔是同一笔：各币种的金额已确认，总笔数中 1 笔待认定。")
    assert answer(client, case, question, "same").status_code == 200
    said = ask(case, **both)
    assert first(said).endswith("共 1 笔，" + sums) and "其中 1 笔两边的账各写一种币种，是同一笔：每种币种各列一次，总笔数只计一次。" in said
    assert re.findall(r"\| (CNY|USD) \| (\d+) \| ([\d,.]+) \|$", said, re.M) == [("CNY", "1", "25,276.78"), ("USD", "1", "3,499.00")]
    for currency, amount in (("CNY", "25,276.78"), ("USD", "3,499.00")):
        alone = ask(case, **both, currency=currency)
        assert first(alone).endswith(f"共 1 笔，合计 {currency} {amount}。") and "是同一笔" not in alone
