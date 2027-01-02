"""A reported success flag keeps its meaning and physical column all the way through booking."""
import csv
import io
from decimal import Decimal
from zipfile import ZipFile

import pytest

from app import account_identity, native, table_import as table
from test_cross_source_support import register, cold_reopen, flows, funds, withdraw
from test_mirror_pending_groups import export_import


def _source(headings, reports, count=5):
    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(["交易流水号", "交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "交易后余额",
                     "币种", "摘要", *headings])
    for i in range(count):
        writer.writerow([f"BOOL-{i:04d}", f"2032-02-29 13:42:11.{i:06d}", "SYN-101", "SYN-102", "收入",
                         "10.12", "", "USD", "合成转账", *reports.get(i + 2, [""] * len(headings))])
    return text.getvalue().encode("utf-8-sig")


def _read(raw, structure=True, signs=True):
    return table.parse(raw, suffix=".csv", profile=table.BANK_SOURCE_ARCHIVE_PROFILE,
                       _structure_reading=structure, _amount_sign=signs,
                       reference_policy=table.TRANSACTION_REFERENCE_POLICY)


@pytest.mark.parametrize("heading, value", [
    ("success_flag", "否"), ("success_flag", "N"), ("success_flag", "no"), ("SUCCESS FLAG", " Ｎ "),
    ("交易是否成功", "否"), ("success_flag", "交易失败"), ("记录状态", "撤销")])
def test_a_negative_success_answer_excludes_the_exact_record(monkeypatch, heading, value):
    raw = _source([heading], {19: [value]}, count=64)
    with monkeypatch.context() as off:
        off.setattr(native, "module", None)
        reference = _read(raw)
    now = _read(raw)
    assert now == reference
    rejected = now["records"][17]
    assert (rejected["source_row"], rejected["disposition"], rejected["reason_code"]) == (
        19, "non_transaction", "failed_transaction")
    assert rejected["details"]["reported_status"] == "explicit_failure"
    assert [r["source_row"] for r in now["records"]] == list(range(2, 66))
    assert [r["trade_no"] for r in now["rows"]] == [f"BOOL-{i:04d}" for i in range(64) if i != 17]
    assert sum(r["amount"] for r in now["rows"]) == Decimal("637.56")
    assert {r["currency"] for r in now["rows"]} == {"USD"}


@pytest.mark.parametrize("heading,value", [("success_flag", "是"), ("success_flag", "YES"),
                                             ("success_flag", "0"), ("success_flag", "2"),
                                             ("账户状态", "撤销"), ("账户状态", "否")])
def test_other_roles_and_unexplained_codes_do_not_supply_a_negative_answer(heading, value):
    plan = _read(_source([heading], {3: [value]}))
    assert len(plan["rows"]) == 5
    assert plan["records"][1]["details"].get("reported_status") != "explicit_failure"


@pytest.mark.parametrize("heading,word", [("success_flag", "是"), ("success_flag", "YES"),
                                            ("记录状态", "成功"), ("result", "交易成功")])
@pytest.mark.parametrize("reverse", [False, True])
def test_reported_outcomes_that_disagree_cannot_silently_remove_a_payment(heading, word, reverse):
    headings = ["交易状态", heading]
    cells = ["失败", word]
    if reverse:
        headings.reverse()
        cells.reverse()
    plan = _read(_source(headings, {3: cells}))
    record = plan["records"][1]
    assert (record["source_row"], record["disposition"]) == (3, "accepted")
    assert record["details"]["reported_status"] == "unknown"
    assert "amount_sign_question" in record["details"]
    assert len(plan["rows"]) == 5


def test_v36_keeps_the_original_status_reading_in_a_replay():
    raw = _source(["success_flag"], {3: ["否"], 5: ["失败"]})
    before = _read(raw, 36, 32)
    labels = table.source_readings(before)
    assert labels["table_structure"] == "table-structure-reading-v36"
    assert labels["amount_sign"] == "amount-sign-reading-v32"
    assert [r["trade_no"] for r in before["rows"]] == ["BOOL-0000", "BOOL-0001", "BOOL-0002", "BOOL-0004"]
    assert [r["trade_no"] for r in _read(raw)["rows"]] == ["BOOL-0000", "BOOL-0002", "BOOL-0004"]


@pytest.mark.parametrize("archive", [False, True])
def test_success_flags_at_the_delivery_entry(client, database, make_case, archive):
    raw = _source(["success_flag"], {n: [v] for n, v in enumerate(("是", "否", "是", "失败", "是"), 2)})
    if archive:
        buf = io.BytesIO()
        with ZipFile(buf, "w") as z:
            z.writestr("one.csv", raw)
        raw = buf.getvalue()
    case = make_case("Synthetic success markers")
    receipt = register(client, case, ("flags.zip" if archive else "flags.csv", raw))
    assert account_identity.wait_idle(45)
    assert set(receipt["rows"]) == {2, 3, 4, 5, 6}
    assert [pos for pos in sorted(receipt["rows"]) if receipt["rows"][pos]["flow_id"]] == [2, 4, 6]
    for pos in (3, 5):
        assert receipt["rows"][pos]["reason_code"] == "failed_transaction"
    source = f"/api/v1/cases/{case}/sources/{receipt['source_id']}/file"
    assert client.get(source).raise_for_status().content == raw
    cold_reopen(database)
    _, restored = export_import(client, case)
    expected = (3, [{"currency": "USD", "amount": "30.36"}])
    for cid in (case, restored):
        cold_reopen(database)
        assert funds(client, cid) == expected
        assert sorted(flows(client, cid)) == ["BOOL-0000", "BOOL-0002", "BOOL-0004"]
    assert withdraw(client, case, receipt) == 200
    assert account_identity.wait_idle(45)
    cold_reopen(database)
    assert funds(client, case) == (0, [])
    assert funds(client, restored) == expected
