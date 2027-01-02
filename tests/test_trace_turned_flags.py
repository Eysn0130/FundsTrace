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
from test_trace_review import review
from test_trace_route import model_path  # noqa: F401

# Interest month by month at a deposit's rate shows money held, so that the flags are what is wrong.
_BEFORE = [("in", E, "300.00", "转账"), ("out", E, "20.00", "转账"), ("in", E, "0.30", "结息"), ("in", E, "0.31", "结息"),
           ("in", E, "0.32", "结息")]
_STEP = [("in", B, "100.03", "转账"), ("out", C, "20.01", "转账"), ("out", D, "30.02", "转账"), ("in", E, "5.00", "转账")]


def _workbook(rows):
    from io import BytesIO
    from openpyxl import Workbook
    book, out = Workbook(), BytesIO()
    for row in [HEADERS, *rows]:
        book.active.append(row)
    book.save(out)
    return out.getvalue()


def _case(client, make_case, *, wrong, step=_STEP, dates=False):
    balance, rows = Decimal("1000.00"), []
    for number, (way, other, amount, text) in enumerate([*_BEFORE, *step]):
        balance += Decimal(amount) if way == "in" else -Decimal(amount)
        stamp = datetime(2030, 2, 1, 9) + timedelta(days=30 * number)
        rows.append([stamp if dates == "date" else int(f"{stamp:%Y%m%d%H%M%S}") if dates else f"{stamp:%Y-%m-%d %H:%M:%S}", A, other, amount, FLAG[OTHER[way] if wrong else way], f"{balance:.2f}", "CNY", text])
    cid = make_case(f"SYN turned flags {wrong}")
    if dates:
        imported(client, cid, _workbook(rows), "turned.xlsx")
    else:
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


@pytest.mark.parametrize("wrong", [False, True])
@pytest.mark.parametrize("place", ["inside", "just before"])
def test_a_row_that_says_it_is_a_reversal_leaves_the_step_open_either_way(client, make_case, wrong, place):
    """The flag beside it may name the payment taken back: only the balances tell its way, in a turned ledger too."""
    spent = ("out", E, "1270.93", "冲正" if place == "just before" else "转账")
    step = [spent, _STEP[0], (*_STEP[1][:3], "冲正" if place == "inside" else "转账"), *_STEP[2:]]
    cid, ids = _case(client, make_case, wrong=wrong, step=step)
    trace(client, cid, ids[(B, A, "100.03")])
    assert _range(client, cid, ids[(B, A, "100.03")]) is None


@pytest.mark.parametrize("dates", ["date", "number"])
def test_time_cells_of_a_workbook_are_read_as_the_import_read_them(client, make_case, dates):
    """A date cell, or a time written as one plain number (20300731090000)."""
    cid, ids = _case(client, make_case, wrong=True, dates=dates)
    assert _bases(cid) == {"source_flag_reversed_by_balances"}
    trace(client, cid, ids[(B, A, "100.03")])
    assert _range(client, cid, ids[(B, A, "100.03")]) == ("0.00", "50.03")


def test_drawn_payments_of_a_turned_ledger_are_checked_against_their_cells(client, make_case):
    """1,280.93 left before the inflow: all that went out after it came from it."""
    from app.services import trace_review
    cid, ids = _case(client, make_case, wrong=True, step=[("out", E, "1280.93", "转账"), *_STEP])
    anchor, paid = ids[(B, A, "100.03")], [ids[(A, C, "20.01")], ids[(A, D, "30.02")]]
    assert sorted(trace(client, cid, anchor)["picked_ids"]) == sorted(paid)
    stored = trace_review._stored(cid, [int(row) for row in paid])
    assert {row["business_status"] for row in stored.values()} == {"verified"} and len(stored) == 2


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
    ("交易时间", "2030-02-02 09:00:00"), ("交易时间", "20300202"), ("交易时间", "0.5")])
def test_a_cell_that_says_otherwise_refuses_the_posting(turned, heading, value):
    check, calls = turned
    for row, loc, booked, line, columns in calls:
        # Without a value: the flag written as it was booked, so that nothing was turned.
        line[HEADERS.index(heading)]["value"] = value if value is not None else FLAG[booked["direction"]]
        if value and value.replace(".", "").isdigit() and heading == "交易时间":
            line[HEADERS.index(heading)]["kind"] = "number"
        assert not check(row, loc, booked, line, columns)


def test_a_status_that_is_not_plain_success_refuses_the_posting(turned):
    check, calls = turned
    for row, loc, booked, line, columns in calls:
        assert not check(row, loc, {**booked, "reported_status": "explicit_failure"}, line, columns)
        assert not check(row, {**loc, "time_evidence": None}, booked, line, columns)


def test_the_user_can_verify_a_cell_of_a_turned_ledger(client, make_case):
    cid, ids = _case(client, make_case, wrong=True)
    anchor = ids[(B, A, "100.03")]
    result = review(client, cid, anchor)
    headers, link = {"X-FundsTrace-Review": result["review"]["token"]}, f"/api/context/{anchor}/record/{anchor}"
    scope = client.get(link, params={"case_id": cid}, headers=headers).json()["originals"][0]["citation_scope"]
    body = {"case_id": cid, "analysis_revision": result["analysis_revision"], "candidate": "account",
            "citation": {**scope, "column": HEADERS.index("对方账号") + 1}}
    for changed, status in (({}, "supported"), ({"source_row": scope["source_row"] + 1}, "refuted"),
                            ({"column": HEADERS.index("本方账号") + 1}, "refuted")):
        outcome = client.post(link + "/verify", json={**body, "citation": {**body["citation"], **changed}}, headers=headers)
        assert outcome.status_code == 200, outcome.text
        assert outcome.json()["evidence_status"] == status, (changed, outcome.json())
