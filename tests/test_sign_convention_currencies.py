"""A sign convention is judged for each currency of a region; only a question carries it to another one.

Synthetic rows. The expected way, currency and question of every row are written out here, independent of the reader.
"""
import io
import json

import pytest

from app import table_import
from test_signed_amount_direction import _csv

HEAD = ["交易时间", "本方账号", "对方账号", "交易类型", "交易金额", "余额", "交易币种"]


def read(rows, newest):
    """{row as printed: (its way by its own account or "open", currency, whether it asks)}."""
    given = rows[::-1] if newest else rows
    plan = table_import.parse(io.BytesIO(_csv(HEAD, given)), suffix=".csv", _structure_reading=True,
                              _auto_event_profile=True, _amount_sign=True)
    flows, found = iter(plan["rows"]), {}
    for row, record in zip(given, plan["records"], strict=True):
        flow = next(flows) if record["disposition"] == "accepted" else None
        asks = "amount_sign_question" in record["details"]
        if flow is None:
            assert set(json.loads(record["details"]["amount_sign_question"])["candidates"]) == {"in", "out"}
            found[row[1], row[4]] = "open", row[6], asks
        else:
            assert str(flow["amount"]) == row[4].lstrip("-") and {flow["payer_account"], flow["payee_account"]} == {row[1], row[2]}
            found[row[1], row[4]] = "out" if flow["payer_account"] == row[1] else "in", flow["currency"], asks
    assert next(flows, None) is None and len(found) == len(rows)
    return found


def row(day, own, amount, currency, balance=""):
    return [f"2030-01-{day:02d} 10:00:00", own, "SYN-PEER", "", amount, balance, currency]


def denied(day, currency):
    """A plain amount beside a fall of the same size: here a plus is no receipt."""
    return [row(day, "SYN-C", "100.00", currency, "1000.00"), row(day + 1, "SYN-C", "20.00", currency, "980.00")]


def held(currency):
    return {("SYN-C", "100.00"): ("open", currency, True), ("SYN-C", "20.00"): ("out", currency, True)}


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("other", ["USDX", "USD"])
def test_an_undisputed_minus_lets_another_currency_count_with_its_question(other, newest):
    rows = [row(1, "SYN-A", "30.00", other), row(2, "SYN-B", "-5.00", "CNY"), row(3, "SYN-B", "7.00", "CNY")]
    # CNY has no proof either: it asks for itself (ruling of 2027-01-02).
    assert read(rows, newest) == {("SYN-A", "30.00"): ("in", other, True), ("SYN-B", "-5.00"): ("out", "CNY", True),
                                  ("SYN-B", "7.00"): ("in", "CNY", False)}


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("plus,minus", [("USD", "CNY"), ("USDX", "CNY"), ("CNY", "USD")])
def test_a_denied_currency_neither_lends_nor_takes_the_convention(plus, minus, newest):
    rows = [row(1, "SYN-A", "30.00", plus), row(2, "SYN-B", "-5.00", minus), *denied(3, "CNY")]
    assert read(rows, newest) == {("SYN-A", "30.00"): ("open", plus, True), ("SYN-B", "-5.00"): ("out", minus, True), **held("CNY")}


@pytest.mark.parametrize("newest", [False, True])
def test_a_currency_with_its_own_minus_keeps_its_reading_beside_a_denied_one(newest):
    rows = [row(1, "SYN-A", "30.00", "USD"), row(2, "SYN-A", "-4.00", "USD"),
            row(3, "SYN-B", "1.25", "CNY"), row(4, "SYN-B", "-5.00", "CNY"), *denied(5, "CNY")]
    assert read(rows, newest) == {
        ("SYN-A", "30.00"): ("in", "USD", True), ("SYN-A", "-4.00"): ("out", "USD", False),
        ("SYN-B", "1.25"): ("open", "CNY", True), ("SYN-B", "-5.00"): ("out", "CNY", True), **held("CNY")}


@pytest.mark.parametrize("newest", [False, True])
def test_a_denial_in_another_currency_changes_nothing(newest):
    rows = [row(1, "SYN-A", "1.25", "CNY"), row(2, "SYN-B", "-5.00", "CNY"), *denied(3, "USD")]
    assert read(rows, newest) == {("SYN-A", "1.25"): ("in", "CNY", True), ("SYN-B", "-5.00"): ("out", "CNY", False), **held("USD")}
