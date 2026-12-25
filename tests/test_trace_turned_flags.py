"""A statement that writes every flag the wrong way round: the import books it by its balances, and tracing
settles its steps from the same cells as those of a statement written right. All money is worked by hand."""
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import db
from test_flags_against_balances import FLAG, HEADERS, OTHER
from test_proven_destinations import A, B, C, D, E, imported, rows_by, trace
from test_signed_amount_direction import _csv
from test_trace_rebuilt_balance import _range, as_shipped  # noqa: F401
from test_trace_route import model_path  # noqa: F401

# Interest month by month at a deposit's rate shows money held, so that the flags are what is wrong.
_BEFORE = [("in", E, "300.00", "转账"), ("out", E, "20.00", "转账"), ("in", E, "0.30", "结息"), ("in", E, "0.31", "结息"),
           ("in", E, "0.32", "结息")]
_STEP = [("in", B, "100.03", "转账"), ("out", C, "20.01", "转账"), ("out", D, "30.02", "转账"), ("in", E, "5.00", "转账")]


def _case(client, make_case, *, wrong, step=_STEP):
    balance, rows = Decimal("1000.00"), []
    for number, (way, other, amount, text) in enumerate([*_BEFORE, *step]):
        balance += Decimal(amount) if way == "in" else -Decimal(amount)
        stamp = datetime(2030, 2, 1, 9) + timedelta(days=30 * number)
        rows.append([f"{stamp:%Y-%m-%d %H:%M:%S}", A, other, amount, FLAG[OTHER[way] if wrong else way], f"{balance:.2f}", "CNY", text])
    cid = make_case(f"SYN turned flags {wrong}")
    imported(client, cid, _csv(HEADERS, rows), "turned.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    return cid, rows_by(client, cid)


def _bases(cid):
    return {row["basis"] for row in db.q_raw(
        "select json_extract_string(details_json,'$.direction_basis') basis from import_records where case_id=? and disposition='imported'", [cid])}


@pytest.mark.parametrize("spent,lower", [([], "0.00"), ([("out", E, "1270.93", "转账")], "40.03")])
def test_mixed_money_has_the_same_range_as_where_the_flags_are_right(client, make_case, spent, lower):
    found = []
    for wrong in (False, True):
        cid, ids = _case(client, make_case, wrong=wrong, step=spent + _STEP)
        assert _bases(cid) == {"source_flag_reversed_by_balances" if wrong else "explicit_direction"}
        trace(client, cid, ids[(B, A, "100.03")])
        found.append(_range(client, cid, ids[(B, A, "100.03")]))
    # 50.03 left before the next receipt. The older money, 1,280.93 or 10.00, could have paid all of it or 10.00.
    assert found[0] == found[1] == (lower, "50.03")


@pytest.fixture
def turned(client, make_case, monkeypatch):
    """The arguments of each posting that the step of a turned ledger read, all of which its cells support."""
    from app.services.decisions import trace_route
    check, calls = trace_route._turned_posting, []

    def spy(*args):
        calls.append(deepcopy(args))
        return check(*args)
    monkeypatch.setattr(trace_route, "_turned_posting", spy)
    cid, ids = _case(client, make_case, wrong=True)
    trace(client, cid, ids[(B, A, "100.03")])
    assert _range(client, cid, ids[(B, A, "100.03")]) and calls and all(check(*args) for args in calls)
    return check, calls


@pytest.mark.parametrize("heading,value", [
    ("收付标志", None), ("收付标志", ""), ("收付标志", "转账"), ("交易币种", "USD"), ("本方账号", B), ("交易金额", "-20.01"),
    ("交易时间", "2030-02-02 09:00:00")])
def test_a_cell_that_says_otherwise_refuses_the_posting(turned, heading, value):
    check, calls = turned
    for row, loc, booked, line, columns in calls:
        # Without a value: the flag written as it was booked, so that nothing was turned.
        line[HEADERS.index(heading)]["value"] = value if value is not None else FLAG[booked["direction"]]
        assert not check(row, loc, booked, line, columns)


def test_a_status_that_is_not_plain_success_refuses_the_posting(turned):
    check, calls = turned
    for row, loc, booked, line, columns in calls:
        assert not check(row, loc, {**booked, "reported_status": "failed"}, line, columns)
        assert not check(row, {**loc, "time_evidence": None}, booked, line, columns)
