"""Physical order is evidence only inside the named statement. All amounts here are synthetic."""
from decimal import Decimal

import pytest

from app import table_amount_sign as sign
from test_cross_file_reversal_124 import _files, _get, _money, _originals, _settle, _upload, _withdraw
from test_cross_source_support import cold_reopen
from test_two_ended_reversal_167 import _plan, _read


def _parts(clock, balance="89.96", closing="100.00"):
    debit, back = _originals()
    debit.update(交易时间="2026-02-04 09:50:00")
    back.update(交易时间="2026-02-04 11:06:00", 记账顺序号="6", 本笔交易后账面余额=closing)
    fee = dict(debit, 交易时间="2026-02-04" + (" " + clock if clock else ""), 收款账号="SYN-BANK",
               交易金额="0.03", 摘要="手续费", 交易流水号="SYN-FEE-101", 记账顺序号="5",
               本笔交易后账面余额=balance, 跨账簿事件参考号="")
    return debit, back, fee


@pytest.mark.parametrize("clock,balance,closing,proved", [
    ("10时", "89.96", "100.00", False),
    ("10时", "89.98", "99.97", False),
    ("10时", "89.96", "99.97", True),
    ("10:01:00", "89.96", "99.97", True),
    ("10:01:00", "89.96", "100.00", False),
    ("9时", "89.96", "99.97", False),
    ("11时", "89.96", "100.00", False),
    ("", "89.96", "100.00", False),
    ("00:00:00", "89.96", "100.00", False),
    ("09:77:00", "89.96", "100.00", False),
])
@pytest.mark.parametrize("reverse", [True, False])
def test_every_intervening_amount_must_fit_even_without_an_exact_clock(clock, balance, closing, proved, reverse):
    debit, back, fee = _parts(clock, balance, closing)
    lines = [debit, fee, back]
    if reverse:
        lines.reverse()
    records = _read(lines, [fee] if proved else lines)
    assert [r["source_row"] for r in records if r["reason_code"] == sign.PAIRED] == ([2, 4] if proved else [])
    assert records[1]["disposition"] == "accepted"


@pytest.mark.parametrize("clock,closing,proved", [
    ("10时", "100.00", False), ("10时", "99.97", True),
    ("9时", "100.00", False), ("", "100.00", False), ("00:00:00", "100.00", False),
])
def test_the_hour_on_a_separate_receipt_survives_rebuild(client, database, make_case, clock, closing, proved):
    cid = make_case()
    debit, back, fee = _parts(clock, closing=closing)
    _upload(client, cid, _files(debit, back, fee))
    for _ in range(2):
        rows = _money(client, cid, 1 if proved else 3, CNY="0.03" if proved else "20.05")
        [charge] = [r for r in rows if r["trade_no"] == fee["交易流水号"]]
        assert charge["amount"] == "0.03" and charge["source_ledger"] is None
        cold_reopen(database)
        _settle(cid)


@pytest.mark.parametrize("together", [False, True])
def test_late_fee_can_invalidate_a_previously_coherent_return(client, database, make_case, together):
    from test_two_ended_reversal_167 import _csv

    cid = make_case()
    debit, back, fee = _parts("10时")
    parts = [("prior.csv", _csv([debit, back]))] if together else _files(debit, back)
    _upload(client, cid, parts)
    _money(client, cid, 0)
    _, addition = _upload(client, cid, [("fee.csv", _csv([fee]))])
    _money(client, cid, 3, CNY="20.05")
    cold_reopen(database)
    _settle(cid)
    _money(client, cid, 3, CNY="20.05")
    _withdraw(client, cid, addition)
    _money(client, cid, 0)


@pytest.mark.parametrize("time,place", [("08时", "3"), ("12时", "7")])
def test_a_proved_disjoint_hour_stays_outside_the_balance_check(client, make_case, time, place):
    cid = make_case()
    debit, back, fee = _parts(time)
    fee.update(记账顺序号=place)
    _upload(client, cid, _files(debit, back, fee))
    _money(client, cid, 1, CNY="0.03")


@pytest.mark.parametrize("time,proved", [("10:01:00+08:00", True), ("10:02:00", False), ("10时", False)])
def test_a_mixed_clock_cannot_silently_excuse_the_charge(client, make_case, time, proved):
    cid = make_case()
    debit, back, fee = _parts(time, closing="99.97" if proved else "100.00")
    for item in (debit, back):
        item["交易时间"] += "+08:00"
    _upload(client, cid, _files(debit, back, fee))
    _money(client, cid, 1 if proved else 3, CNY="0.03" if proved else "20.05")


def test_before_v5_the_registered_marker_retains_its_original_reading():
    debit, back, fee = _parts("00:00:00")
    rows = [debit, fee, back]
    old = _plan(rows, version=4)
    assert [row["amount"] for row in old["rows"]] == [Decimal("0.03")]
    assert [r["source_row"] for r in old["records"] if r["reason_code"] == sign.PAIRED] == [2, 4]
    _read(rows, rows)


@pytest.mark.parametrize("claim", ["own", "cited"])
@pytest.mark.parametrize("time,accepted", [
    ("2030-06-01", True), ("2030-06-01 00:00:00", True),
    ("2030-06-01 09:77:00", True), ("2030-06-01 上午8时", True),
    ("2030-06-01 上午9时", False), ("2030-06-01 上午10时", False),
    ("2030-06-01 10:01:00", False), ("2030-05-31 09:77:00", True),
])
def test_a_named_return_can_only_use_consistent_local_order(claim, time, accepted):
    from test_reversal_two_ended import _rows, PAID, HEADERS, A, B
    from test_exported_codes import _read as statement

    number, purpose = (("SYN-LONG-7", "冲正") if claim == "own" else
                       ("SYN-LONG-5", "冲正 原交易流水号：SYN-LONG-7"))
    rows = _rows((time, *PAID[1:]), ("09:10:00", A, B, "20.00", "SYN-LONG-8", "转账"),
                 ("09:20:00", B, A, "20.00", number, purpose))
    plan = statement(HEADERS, *rows)
    assert len(plan["records"]) == 5
    assert [r["source_row"] for r in plan["records"] if r["reason_code"] == sign.PAIRED] == ([3, 5] if accepted else [])
    assert sum(r["amount"] for r in plan["rows"]) == Decimal("26" if accepted else "66")
    assert sum(r["trade_no"] == "SYN-LONG-8" for r in plan["rows"]) == 1
    if accepted:
        for index, other in ((1, 5), (3, 3)):
            details = plan["records"][index]["details"]
            assert details[sign.PAIR_ROW_FIELD] == str(other)
            assert sign.ENDS_FIELD not in details


@pytest.mark.parametrize("reason", ["other-side", "date-first", "card", "unnumbered", "twice", "not-a-return",
                                   "cross-unit", "different-amount", "reused", "reversed-order"])
def test_a_damaged_original_is_not_sorted_as_midnight(reason):
    from test_reversal_two_ended import _rows, PAID, HEADERS, A, B, C
    from test_exported_codes import _read as statement

    rows = _rows(("09:77:00", *PAID[1:]), ("09:10:00", A, B, "20.00", "SYN-LONG-8", "转账"),
                 ("09:20:00", B, A, "20.00", "SYN-LONG-7", "冲正"))
    if reason == "other-side":
        rows[3][1] = C
    elif reason == "date-first":
        rows[1][0] = "2030-06-01"
        rows[1], rows[3] = rows[3], rows[1]
    elif reason == "card":
        rows[1][2] = "SY****"
    elif reason == "unnumbered":
        rows[3][5] = ""
        rows.pop(2)
    elif reason == "twice":
        rows.insert(4, list(rows[3]))
    elif reason == "not-a-return":
        rows[3][6] = "退款"
    elif reason == "cross-unit":
        rows[3][4] = "USD"
    elif reason == "different-amount":
        rows[3][3] = "20.01"
    elif reason == "reused":
        rows[2][5] = rows[1][5]
    else:
        rows[1], rows[3] = rows[3], rows[1]
    plan = statement(HEADERS, *rows)
    assert len(plan["records"]) == len(rows)
    assert all(r["reason_code"] != sign.PAIRED for r in plan["records"])


@pytest.mark.parametrize("clock,closing,proved", [
    ("10:01:00+08:00", "99.97", True),
    ("10:02:00", "100.00", False),
    ("10时", "100.00", False),
    ("10:01:00+08:00", "100.00", False),
])
def test_unzoned_step_in_a_zoned_statement_is_not_discarded(clock, closing, proved):
    debit, back, fee = _parts(clock, closing=closing)
    for row in (debit, back):
        row["交易时间"] += "+08:00"
    rows = [debit, fee, back]
    _read(rows, [fee] if proved else rows)


def test_rereading_the_midnight_fee_is_reversible(client, database, make_case, monkeypatch):
    from contextvars import ContextVar
    from app import return_interval
    from app.services import imports, upgrade_reread
    from test_cross_source_support import register
    from test_repayment_lifecycle import receipt as active_reading
    from test_table_currency_region_lifecycle import receipt
    from test_two_ended_reversal_167 import _csv
    from test_upgrade_reread import facts, revert_current, status

    cid = make_case()
    debit, back, fee = _parts("00:00:00")
    content = _csv([debit, fee, back])
    with monkeypatch.context() as old:
        old.setattr(return_interval, "_ACTIVE", ContextVar("return_v4", default=4))
        old.setattr(upgrade_reread, "REREAD_GENERATION", 116)
        old.setitem(imports._READING_GATES, return_interval.RECEIPT_KEY, (4, return_interval.REPREVIEW))
        original = register(client, cid, ("day.csv", content))
    _settle(cid)
    previous = active_reading(database, cid)
    assert previous["return_interval"] == "return-interval-v4"
    old_facts, old_receipt = facts(database, cid), receipt(client, cid, original["source_id"])
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    _settle(cid)
    current = status(client, cid)
    assert (current["state"], current["generation"]) == ("current", 122)
    _money(client, cid, 3, CNY="20.05")
    assert active_reading(database, cid)["return_interval"] == "return-interval-v6"
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    cold_reopen(database)
    _settle(cid)
    assert active_reading(database, cid) == previous
    assert facts(database, cid) == old_facts
    assert receipt(client, cid, original["source_id"]) == old_receipt
    assert client.get(f"/api/v1/cases/{cid}/sources/{original['source_id']}/file").raise_for_status().content == content
    assert not upgrade_reread.run_pending()["reread"]
