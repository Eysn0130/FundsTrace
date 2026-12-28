"""A reversal needs one currency, and cannot precede its payment."""
from datetime import datetime
from decimal import Decimal

import pytest

from app import case_reversals, db
from test_case_reversals import HEAD, BEFORE, PAID, BACK, AFTER, _csv, _import, _load


def _open_currency(client, cid, lines):
    head, *rows = [row[:8] + row[9:] for row in [HEAD, *lines]]
    _import(client, cid, "unclear.csv", "币种：人民币/美元\n".encode() + _csv(head, rows))


def test_unidentified_currency_does_not_reverse_a_cny_payment(client, make_case):
    cid = make_case()
    _open_currency(client, cid, [*BEFORE, PAID])
    _load(client, cid, b=[BACK, *AFTER])
    assert db.q_raw("select distinct currency from flows where case_id=? and amount=300 order by 1", [cid]) == [
        {"currency": ""}, {"currency": "CNY"}]
    assert not db.q_raw("select role from case_reversals where case_id=? and paired", [cid])
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == 5


@pytest.mark.parametrize("unknown_first", [False, True])
def test_unidentified_currency_does_not_adopt_a_cny_print(client, make_case, unknown_first):
    cid = make_case()
    row = [*PAID[:-1], "SYN123456789"]
    for unknown in (unknown_first, not unknown_first):
        if unknown:
            _open_currency(client, cid, [row])
        else:
            _load(client, cid, known=[row])
    assert db.q_raw("select currency from flows where case_id=? order by currency", [cid]) == [
        {"currency": ""}, {"currency": "CNY"}]


def test_reversal_window_through_the_last_calendar_day():
    fact = {"midnight": False, "time": "9999-12-31 10:22:30", "amount": "10.00"}
    assert case_reversals._may_be(fact, Decimal(10), datetime(9999, 12, 25, 9))


@pytest.mark.parametrize("time_text", ["9999-12-31 00:00:00", "9999-12-31 23:59:00"])
def test_a_coarse_last_day_covers_its_own_return(client, make_case, time_text):
    from app.services import import_reprints

    cid = make_case()
    row = {"self_account": "SYN-A", "payer_account": "SYN-A", "payee_account": "SYN-B",
           "currency": "CNY", "trade_time": time_text, "amount": "1.00"}
    back = {**row, "trade_time": "9999-12-31 23:59:59.999999", "payer_account": "SYN-B", "payee_account": "SYN-A"}
    plan = {"records": [{"member_path": "one.csv"}] * 2}
    assert import_reprints._turned_back(cid, plan, {1: row, 2: back}, [1]) == {1}


@pytest.mark.parametrize("unclear_pair", [False, True])
@pytest.mark.parametrize("pair_first", [False, True])
def test_an_unlabelled_print_stays_separate_from_a_cancelled_cny_payment(client, make_case, unclear_pair, pair_first):
    cid = make_case()
    for paired in (pair_first, not pair_first):
        lines = [*BEFORE, PAID, BACK, *AFTER] if paired else [PAID]
        if paired == unclear_pair:
            _open_currency(client, cid, lines)
        else:
            _load(client, cid, known=lines)
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == 4
    assert db.q_raw("select currency from effective_flows where case_id=? and amount=300", [cid]) == [
        {"currency": "CNY" if unclear_pair else ""}]


@pytest.mark.parametrize("layout", ["together", "payment-first", "reversal-first"])
def test_a_failed_payment_and_its_reversal_keep_the_declared_currency_scope(client, make_case, layout):
    from test_reversal_of_failed import HEADERS, _rows

    cid = make_case()
    rows = _rows({"balance": ""}, {"balance": ""})
    rows[0][5] = ""
    split = layout != "together"
    if layout == "reversal-first":
        _import(client, cid, "explicit.csv", _csv(HEADERS, rows[2:]))
    source = [r[:6] + r[7:] for r in [HEADERS, *(rows[:2] if split else rows)]]
    _import(client, cid, "unlabelled.csv", "币种：人民币/美元\n".encode() + _csv(source[0], source[1:]))
    if layout == "payment-first":
        _import(client, cid, "explicit.csv", _csv(HEADERS, rows[2:]))
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == (3 if split else 2)
    from test_mirror_pending_groups import export_import
    _, restored = export_import(client, cid)
    assert client.get(f"/api/v1/cases/{restored}/stats").json()["flows"] == (3 if split else 2)
    if split:
        [batch] = db.q_raw("select id from batches where case_id=? and filename='unlabelled.csv'", [cid])
        client.delete(f"/api/batches/{batch['id']}", params={"case_id": cid}).raise_for_status()
        assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == 2
