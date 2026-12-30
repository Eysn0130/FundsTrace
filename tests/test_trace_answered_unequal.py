"""One payment two books write in unlike amounts, answered "one payment": the money is followed once, with what arrived.

What the receipt leaves of the payment's own row, a fee, stays with the payer. All synthetic.
"""
import csv
from datetime import timedelta
from decimal import Decimal
import io
import json

import pytest

from app import db
from test_ledger_identity_tracing import _settled
from test_mirror_unequal import DAY, FEE, FOURTH, HEADINGS, MINUTE, NAMES, PAYEE, PAYER, THIRD, account, got, move, paid, questions
from test_mirror_unequal_answers import answer
from test_proven_destinations import trace
from test_trace_answer import _step


def _short(own, *rows, held="0.00", extra=(), currency="CNY"):
    """A book of these rows alone, that held ``held`` before them, with other business on later days."""
    late = [move(DAY + timedelta(days=day), "贷", f"{311 + day}.17", account(950 + day), "虚构往来户", "货款") for day in (3, 5, 8)]
    before = move(DAY - timedelta(days=1), "贷", "0.13", account(940), "虚构往来户", "货款")
    out, balance = io.StringIO(newline=""), Decimal(held) - Decimal("0.13")
    writer = csv.writer(out)
    writer.writerow([*HEADINGS, *extra])
    for number, row in enumerate(sorted([before, *rows, *late], key=lambda row: row["at"])):
        balance += row["amount"] if row["side"] == "贷" else -row["amount"]
        writer.writerow([row["at"], own, NAMES[own], row["peer"], row["name"], row["side"], row["amount"], currency, balance,
                         f"SY{own[-3:]}{7301 + 13 * number}", row["summary"], *(row.get(name, "") for name in extra)])
    return own, out.getvalue()


def _case(client, make_case, payer, payee):
    cid, [question] = questions(client, make_case, payer, payee)
    for own in (PAYER, PAYEE):
        client.post("/api/main-accounts", json={"case_id": cid, "account": own}).raise_for_status()
    return cid, question


def _row(cid, own, end, amount):
    [row] = db.q_raw(f"select id from effective_flows where case_id=? and self_account=? and {end}=? and amount=cast(? as decimal(18,2))",
                     [cid, own, own, amount])
    return row["id"]


def _fee_case(client, make_case, *, out="1000.00", held="0.00"):
    cid, question = _case(client, make_case,
                          _short(PAYER, move(DAY - 5 * MINUTE, "贷", "1005.00", THIRD), paid("1005.00", **{FEE: "5.00"}), extra=(FEE,)),
                          _short(PAYEE, got("1000.00"), move(DAY + 5 * MINUTE, "借", out, FOURTH), held=held))
    return cid, question, {"in": _row(cid, PAYER, "payee_account", "1005.00"), "paid": _row(cid, PAYER, "payer_account", "1005.00"),
                           "got": _row(cid, PAYEE, "payee_account", "1000.00"), "out": _row(cid, PAYEE, "payer_account", out)}


STEPS = {("in", "target"): "paid", ("paid", "target"): "out", ("got", "target"): "out",
         ("out", "source"): "got", ("got", "source"): "in", ("paid", "source"): "in"}


def test_the_answer_lets_the_payment_be_followed_once(client, make_case):
    cid, question, ids = _fee_case(client, make_case)

    def picks():
        return {(anchor, way): trace(client, cid, ids[anchor], way)["picked_ids"] for anchor, way in STEPS}
    assert picks() == {step: [] for step in STEPS}
    assert answer(client, cid, question, "same").status_code == 200
    assert _settled(client, cid)[1] == []
    assert picks() == {step: [str(ids[found])] for step, found in STEPS.items()}
    edges, pending, _ = _settled(client, cid)
    assert edges == sorted([(THIRD, PAYER, 1), (PAYER, PAYEE, 1), (PAYEE, FOURTH, 1)]) and pending == []
    shown = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()["edges"]
    amounts = {(edge["source"], edge["target"]): Decimal(str(edge["amount_totals"][0]["amount"])) for edge in shown}
    assert amounts == {(THIRD, PAYER): 1005, (PAYER, PAYEE): 1000, (PAYEE, FOURTH): 1000}


@pytest.mark.parametrize("verdict", ["separate", "open"])
def test_what_stands_on_the_answer_goes_with_it(client, make_case, verdict):
    """Without the answer the other book's record may be a payment this one lacks: nobody has to ask the steps anew."""
    cid, question, ids = _fee_case(client, make_case)

    def drawn():
        _, pending, requests = _settled(client, cid)
        return {(row["anchor_id"], row["direction"]): json.loads(row["drawn_ids"]) for row in requests}, len(pending)
    trace(client, cid, ids["in"])
    trace(client, cid, ids["got"])
    steps = [(ids["in"], "target"), (ids["got"], "target")]
    open_steps, dots = drawn()
    assert [open_steps[step] for step in steps] == [[], []] and dots == 2
    assert answer(client, cid, question, "same").status_code == 200
    followed, dots = drawn()
    assert [followed[step] for step in steps] == [[ids["paid"]], [ids["out"]]] and dots == 0
    assert answer(client, cid, question, verdict).status_code == 200
    left, dots = drawn()
    assert [left[step] for step in steps] == [[], []] and dots == 2
    assert {row["flow_id"] for row in db.q_raw("select flow_id from tracked_flows where case_id=?", [cid])} == {ids["in"], ids["got"]}


@pytest.mark.parametrize("out, held, drawn, shares", [
    # 5.00 was there and nothing is left: all of the 1,000.00 is in it.
    ("1005.00", "5.00", True, ("1000.00", "1000.00")),
    ("1005.00", "300.00", False, ("705.00", "1000.00")),
    ("1000.00", "300.00", False, ("700.00", "1000.00"))])
def test_what_arrived_is_followed_not_what_was_paid(client, make_case, out, held, drawn, shares):
    """An outgoing 1,005.00 equals what the payer's book writes; at most the 1,000.00 received is in it."""
    cid, question, ids = _fee_case(client, make_case, out=out, held=held)
    assert answer(client, cid, question, "same").status_code == 200
    for anchor in ("paid", "got"):
        assert trace(client, cid, ids[anchor])["picked"] == drawn
        step = _step(client, cid, ids[anchor])
        parts = {part["flow_id"]: (part["lower"], part["upper"]) for part in step["proof"]["allocations"]}
        assert parts[str(ids["out"])] == shares, (anchor, step["proof"])


@pytest.mark.parametrize("held, drawn", [("0.00", True), ("300.00", False)])
def test_an_exchange_is_followed_in_the_currency_that_arrived(client, make_case, held, drawn):
    cid, question = _case(client, make_case,
                          _short(PAYER, move(DAY - 5 * MINUTE, "贷", "3499.00", THIRD), paid("3499.00", summary="购汇付款 汇率7.2240"), currency="USD"),
                          _short(PAYEE, got("25276.78", DAY + 4 * MINUTE), move(DAY + 9 * MINUTE, "借", "25276.78", FOURTH), held=held))
    came, sent = _row(cid, PAYER, "payee_account", "3499.00"), _row(cid, PAYER, "payer_account", "3499.00")
    arrived, onward = _row(cid, PAYEE, "payee_account", "25276.78"), _row(cid, PAYEE, "payer_account", "25276.78")
    assert trace(client, cid, sent)["picked"] == trace(client, cid, arrived, "source")["picked"] == 0
    assert answer(client, cid, question, "same").status_code == 200
    for anchor in (sent, arrived):
        assert trace(client, cid, anchor)["picked_ids"] == ([str(onward)] if drawn else [])
        assert trace(client, cid, anchor, "source")["picked_ids"] == [str(came)]
    [row] = [row for row in client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()["edges"]
             if (row["source"], row["target"]) == (PAYER, PAYEE)]
    assert row["cnt"] == 1 and {item["currency"]: Decimal(str(item["amount"])) for item in row["amount_totals"]} == {
        "USD": Decimal("3499.00"), "CNY": Decimal("25276.78")}
    assert answer(client, cid, question, "separate").status_code == 200
    _settled(client, cid)
    assert trace(client, cid, sent)["picked"] == trace(client, cid, arrived, "source")["picked"] == 0


def test_a_payment_received_in_parts_is_followed_from_each_receipt(client, make_case):
    cid, question = _case(client, make_case,
                          _short(PAYER, move(DAY - 5 * MINUTE, "贷", "2163.23", THIRD), paid("2163.23", summary="货款 PC50502498")),
                          _short(PAYEE, got("721.07", summary="PC50502498"), move(DAY + 4 * MINUTE, "借", "721.07", FOURTH),
                                 got("1442.16", DAY + 9 * MINUTE, summary="PC50502498"), move(DAY + 12 * MINUTE, "借", "1442.16", FOURTH)))
    whole = _row(cid, PAYER, "payer_account", "2163.23")
    assert answer(client, cid, question, "same").status_code == 200
    # No one record of the payee's book is the whole payment.
    assert trace(client, cid, whole)["picked"] == 0
    for amount in ("721.07", "1442.16"):
        assert trace(client, cid, _row(cid, PAYEE, "payee_account", amount))["picked_ids"] == [str(_row(cid, PAYEE, "payer_account", amount))]
        assert trace(client, cid, _row(cid, PAYEE, "payee_account", amount), "source")["picked_ids"] == [str(_row(cid, PAYER, "payee_account", "2163.23"))]
