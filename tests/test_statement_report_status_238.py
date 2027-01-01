"""A source's outcome outside the primary status column still governs its transaction."""
import csv
import io
from decimal import Decimal

import pytest

from app import native, statement_field_plan as plan, table_import as table


@pytest.mark.parametrize("heading,mark", [("记录状态", "撤销"), ("result", "撤销"),
                                           ("交易状态", "撤销"), ("success_flag", "否")])
def test_reported_cancellation_is_not_erased_by_field_projection(monkeypatch, heading, mark):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["交易流水号", "交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "交易后余额", "币种", "摘要", heading])
    for i in range(64):
        writer.writerow([f"REF-A-{i:08d}", f"2032-02-29 13:42:11.{i:06d}", "000-1101", "000-3201",
                         "收入" if i % 2 else "支出", "10.12", "-0.00" if i % 3 else "", "USD", "合成转账",
                         mark if i == 17 else ""])
    data = stream.getvalue().encode("utf-8-sig")

    def read():
        return table.parse(data, suffix=".csv", profile=table.BANK_SOURCE_ARCHIVE_PROFILE,
                           _structure_reading=True, _amount_sign=True, reference_policy=table.TRANSACTION_REFERENCE_POLICY)

    with monkeypatch.context() as off:
        off.setattr(native, "module", None)
        expected = read()
    consumed = []
    original = plan._Window.__call__

    def observe(window, *args, **kwargs):
        result = original(window, *args, **kwargs)
        if window.accepted is not None:
            consumed.append(kwargs["source_row"])
        return result

    monkeypatch.setattr(plan._Window, "__call__", observe)
    actual = read()
    assert [r["source_row"] for r in actual["records"]] == list(range(2, 66))
    record = actual["records"][17]
    assert (record["disposition"], record["reason_code"]) == ("non_transaction", "failed_transaction")
    assert record["details"]["reported_status"] == "explicit_failure"
    assert len(actual["rows"]) == 63
    assert all(r["trade_no"] != "REF-A-00000017" for r in actual["rows"])
    assert all(r["amount"].as_tuple() == Decimal("10.12").as_tuple() and r["currency"] == "USD" for r in actual["rows"])
    assert 19 not in consumed
    if plan.enabled() and heading in ("记录状态", "result", "success_flag"):
        assert consumed == [i for i in range(2, 66) if i != 19]
    assert actual == expected


def test_archive_status_excludes_exactly_one_observation_through_restore(client, database, make_case):
    from zipfile import ZipFile

    from app import account_identity
    from test_cross_source_support import cold_reopen, flows, funds, register, withdraw
    from test_mirror_pending_groups import export_import

    table_text = io.StringIO(newline="")
    writer = csv.writer(table_text)
    writer.writerow(["交易流水号", "交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "交易后余额", "币种", "摘要", "记录状态"])
    for i in range(64):
        writer.writerow([f"STATUS-{i:06d}", f"2032-02-29 13:42:11.{i:06d}", "SYN-101", "SYN-102",
                         "收入" if i % 2 else "支出", "10.12", "", "USD", "合成转账", "撤销" if i == 17 else ""])
    blob = io.BytesIO()
    with ZipFile(blob, "w") as archive:
        archive.writestr("status.csv", table_text.getvalue().encode("utf-8-sig"))
    cid = make_case("Synthetic reported cancellation")
    source = register(client, cid, ("status.zip", blob.getvalue()))
    assert account_identity.wait_idle(60)
    rejected = source["rows"][19]
    assert (rejected["disposition"], rejected["reason_code"]) == ("non_transaction", "failed_transaction")
    assert not rejected["flow_id"]
    assert client.get(f"/api/v1/cases/{cid}/sources/{source['source_id']}/file").raise_for_status().content == blob.getvalue()
    expected = (63, [{"currency": "USD", "amount": "637.56"}])
    expected_ids = {f"STATUS-{i:06d}" for i in range(64) if i != 17}
    cold_reopen(database)
    assert funds(client, cid) == expected
    assert set(flows(client, cid)) == expected_ids
    _, restored = export_import(client, cid)
    assert funds(client, restored) == expected
    assert withdraw(client, cid, source) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert funds(client, cid) == (0, [])
    assert funds(client, restored) == expected
    assert set(flows(client, restored)) == expected_ids
