"""A complete cancellation and a candidate extra print need separate balance evidence."""
from decimal import Decimal

import pytest

from app import table_amount_sign as sign
from test_cross_file_reversal_124 import _files, _get, _money, _settle, _upload, _withdraw
from test_cross_source_support import cold_reopen
from test_local_return_bounds_205 import _parts
from test_mirror_pending_groups import export_import
from test_two_ended_reversal_167 import _csv, _plan


@pytest.mark.parametrize("serial", ["own", "cited"])
@pytest.mark.parametrize("middle,when,paired", [
    ("09:10:01", "09:20:01", True), ("09:10:00.000001", "09:20:00", True),
    ("10:10:00", "09:20:00", False), ("10:10:01", "09:20:00", False),
    ("10:10:00.000001", "09:20:00", False), ("10:10", "09:20:00", False),
    ("上午10时", "09:20:00", False),
])
def test_all_printed_clocks_constrain_physical_order(serial, middle, when, paired):
    from test_exported_codes import _read
    from test_reversal_two_ended import A, B, PAID, HEADERS, _rows

    day = "2030-06-01"
    number, remark = ("SYN-LONG-7", "冲正") if serial == "own" else ("SYN-LONG-5", "冲正 原交易流水号：SYN-LONG-7")
    rows = _rows((day, *PAID[1:]), ("09:10:00", A, B, "20.00", "SYN-LONG-8", "转账"),
                 (when, B, A, "20.00", number, remark))
    rows[0][0] = day + " 08:00:01"
    rows[2][0] = day + " " + middle
    rows[4][0] = "2030-06-09 09:00:01"
    plan = _read(HEADERS, *rows)
    assert len(plan["records"]) == 5
    assert [r["source_row"] for r in plan["records"] if r["reason_code"] == sign.PAIRED] == ([3, 5] if paired else [])
    assert sum(row["amount"] for row in plan["rows"]) == Decimal("26" if paired else "66")
    assert all(sign.ENDS_FIELD not in r["details"] for r in plan["records"])


@pytest.mark.parametrize("at,closing,paired", [
    ("2026-02-04 09:49", "100.00", True),
    ("2026-02-04 09:50", "100.00", False),
    ("2026-02-04 09:50", "99.97", False),
    ("2026-02-04 09:51", "99.97", True),
    ("2026-02-05 00:30:00Z", "100.00", True),
    ("2026-02-04 23:06:00Z", "100.00", False),
    ("2026-02-03 19:50:30Z", "100.00", False),
    ("2026-02-03 19:50:29Z", "100.00", True),
])
def test_disjoint_or_uncertain_intervals(at, closing, paired):
    pay, back, charge = _parts("10时", closing=closing)
    pay["交易时间"] = "2026-02-04 09:50:30"
    charge["交易时间"] = at
    plan = _plan([pay, charge, back])
    assert [row["trade_no"] for row in plan["rows"]] == [
        x["交易流水号"] for x in ([charge] if paired else [pay, charge, back])]
    assert [r["source_row"] for r in plan["records"] if r["reason_code"] == sign.PAIRED] == ([2, 4] if paired else [])


@pytest.mark.parametrize("order,second,paired", [("5", "6", True), ("6", "5", False), ("5", "5", False)])
def test_balance_and_local_posting_order_must_agree(order, second, paired):
    pay, back, fee = _parts("10时", closing="99.94")
    fee["记账顺序号"] = order
    next_fee = dict(fee, 交易流水号="SYN-FEE-202", 记账顺序号=second, 交易时间="2026-02-04 11:01:00",
                    本笔交易后账面余额="89.93")
    back["记账顺序号"] = "7"
    result = _plan([pay, fee, next_fee, back])
    assert sum(row["amount"] for row in result["rows"]) == Decimal("0.06" if paired else "20.08")


@pytest.mark.parametrize("layout", ["one", "split", "serial", "balance", "event"])
def test_the_original_balance_run_still_matters_after_another_import(client, database, make_case, layout):
    cid = make_case()
    pay, back, fee = _parts("10时")
    extra = layout in ("event", "balance")
    if extra:
        change = {"跨账簿事件参考号": "SYN-OTHER-42"} if layout == "event" else {"本笔交易后账面余额": "89.98"}
        _upload(client, cid, [("distinct.csv", _csv([dict(pay, **change)]))])
    _upload(client, cid, _files(pay, back) if layout == "split" else [("both.csv", _csv([pay, back]))])
    if layout == "serial":
        later = [dict(pay, 交易时间="2026-05-04 09:50:00", 跨账簿事件参考号="SYN-E54"),
                 dict(back, 交易时间="2026-05-04 11:06:00", 交易流水号="SYN-RETURN543")]
        _, prior = _upload(client, cid, [("later.csv", _csv(later))], zipped=True)
    _money(client, cid, int(extra), **({"CNY": "10.01"} if extra else {}))
    _, addition = _upload(client, cid, [("fee.csv", _csv([fee]))])
    expected = "30.06" if extra else "20.05"
    count = 4 if extra else 3
    _money(client, cid, count, CNY=expected)
    if layout == "serial":
        _withdraw(client, cid, prior)
        _money(client, cid, count, CNY=expected)
    _, restored = export_import(client, cid)
    cold_reopen(database)
    for case in (cid, restored):
        _settle(case)
        _money(client, case, count, CNY=expected)
        stats = _get(client, case, "stats")["certainty"]
        assert stats["open"]["cnt"] == 2
        assert stats["confirmed"]["cnt"] == count - 2
        rows = _get(client, case, "flows", granularity="observations")["items"]
        if extra:
            refs = [_get(client, case, f"flows/{r['id']}/sources")["items"]
                    for r in rows if r["trade_no"] == pay["交易流水号"]]
            assert sorted((ref["member_path"], ref["member_row"]) for group in refs for ref in group) == [
                ("both.csv", 2), ("distinct.csv", 2)]
    _withdraw(client, cid, addition)
    _money(client, cid, int(extra), **({"CNY": "10.01"} if extra else {}))
    _money(client, restored, count, CNY=expected)


@pytest.mark.parametrize("minute,paired", [("09:50", False), ("09:49", True)])
def test_minute_coverage_on_a_separate_statement(client, make_case, minute, paired):
    cid = make_case()
    pay, back, fee = _parts(minute)
    pay["交易时间"] = "2026-02-04 09:50:30"
    _upload(client, cid, [("both.csv", _csv([pay, back]))])
    _upload(client, cid, [("fee.csv", _csv([fee]))])
    _money(client, cid, 1 if paired else 3, CNY="0.03" if paired else "20.05")


def test_saved_v5_minute_and_v6_restore_keep_their_own_receipts(client, database, make_case, monkeypatch):
    from contextvars import ContextVar

    from app import return_interval
    from app.services import imports, upgrade_reread
    from test_cross_source_support import register
    from test_repayment_lifecycle import receipt as active_reading
    from test_table_currency_region_lifecycle import receipt
    from test_upgrade_reread import facts, revert_current, status

    cid = make_case()
    debit, back, fee = _parts("09:50")
    debit["交易时间"] = "2026-02-04 09:50:30"
    content = _csv([debit, fee, back])
    earlier = _plan([debit, fee, back], version=5)
    assert [r["trade_no"] for r in earlier["rows"]] == [fee["交易流水号"]]
    with monkeypatch.context() as old:
        old.setattr(return_interval, "_ACTIVE", ContextVar("return_v5", default=5))
        old.setattr(upgrade_reread, "REREAD_GENERATION", 120)
        old.setitem(imports._READING_GATES, return_interval.RECEIPT_KEY, (5, return_interval.REPREVIEW))
        source = register(client, cid, ("minute.csv", content))["source_id"]
    _settle(cid)
    prior = receipt(client, cid, source)
    original = facts(database, cid)
    assert active_reading(database, cid)["return_interval"] == "return-interval-v5"
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    _settle(cid)
    assert status(client, cid)["state"] == "current"
    assert active_reading(database, cid)["return_interval"] == "return-interval-v6"
    _money(client, cid, 3, CNY="20.05")
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    cold_reopen(database)
    _settle(cid)
    assert facts(database, cid) == original
    assert receipt(client, cid, source) == prior
    assert client.get(f"/api/v1/cases/{cid}/sources/{source}/file").raise_for_status().content == content
    assert not upgrade_reread.run_pending()["reread"]
