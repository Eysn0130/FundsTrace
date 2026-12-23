"""Every use the rules leave open goes the same way in: money, balance, text, time, alone or in an archive.

Synthetic originals and calibration entries that exist only inside these tests."""
import io
import zipfile

import pytest

from app.services.decisions import calibration, import_assessed, import_queue, review
from test_automatic_table_import import preview
from test_decisions_import_queue import asked_column, models, staged  # noqa: F401
from test_folder_evidence import complete
from test_import_column_decision import repreview

HEAD = ["交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "余额", "摘要", "交易渠道", "交易流水号", "币种"]
ROWS = [["2026-01-01 10:01:00", "SYN-A", "SYN-B", "支出", "10.00", "90.00", "货款", "柜面", "N001", "CNY"],
        ["2026-01-01 10:02:00", "SYN-A", "SYN-C", "收入", "30.00", "120.00", "退款", "网银", "N002", "CNY"],
        ["2026-01-01 10:03:00", "SYN-A", "SYN-B", "支出", "5.50", "114.50", "运费", "柜面", "N003", "CNY"]]
# Income and expense in two columns instead of a marker and an amount.
SPLIT = [[*row[:3], *(("", row[4]) if row[3] == "支出" else (row[4], "")), *row[5:]] for row in ROWS]
# field: (heading the rules leave open, column from 1, path)
CASES = {"balance": ("本次余额", 6, "balance__chain_closed"),
         "expense_amt": ("本次取出数额", 5, "expense_amt__chain_closed"),
         "summary": ("业务事由", 7, "summary__whole_column"),
         "channel": ("柜台通道信息", 8, "channel__whole_column"),
         "trade_no": ("账务流水标识", 9, "trade_no__whole_column"),
         "currency": ("原币币别代号", 10, "currency__whole_column")}


def _table(field):
    heading, column, _path = CASES[field]
    names, rows = HEAD, ROWS
    if field == "expense_amt":
        names, rows = [*HEAD[:3], "收入金额", "支出金额", *HEAD[5:]], SPLIT
    head = [heading if n == column else name for n, name in enumerate(names, 1)]
    return "\n".join(",".join(line) for line in [head, *rows]).encode() + b"\n"


def _archive(content):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("甲/明细.csv", content)
    return packed.getvalue()


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "archive"])
@pytest.mark.parametrize("field", list(CASES))
def test_an_assessed_use_reaches_the_ledger(client, make_case, models, monkeypatch, field, packed):
    _heading, column, path = CASES[field]
    models[1]["answer"] = lambda _role, text: (
        (field, 0.95) if asked_column(text) == f"C{column}" else ("NONE", 0.99))
    model = calibration.model_revision(client.app.state.model_runtime, review.REVIEW_VERSION)
    monkeypatch.setattr(calibration, "ENTRIES", tuple(calibration.Entry(
        "import", import_assessed.CLAIM, path, import_assessed.question(narrowed), model, 0.9, None, 300, 0, "0" * 64)
        for narrowed in (False, True)))
    case = make_case()
    view = (preview(client, case, _archive(_table(field)), filename="合成.zip") if packed
            else preview(client, case, _table(field)))
    assert all(entry["field"] != field for entry in view["table_summary"]["mapping_evidence"])
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (decision["field"], decision["column"], decision["admission"], decision["agreement"]["reason"]) == (
        field, column, "auto", None)
    ready = repreview(client, case, view, column_decisions=[
        {"receipt_id": decision["position"], "confirmed_by_user": False}]).raise_for_status().json()
    job = complete(client, case, ready, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]
    assert sorted((r["trade_time"], r["amount"], r["balance"], r["summary"], r["currency"]) for r in rows) == [
        (line[0], line[4], line[5], line[6], line[9]) for line in ROWS]
    [used] = job["result"]["model_mapping"]
    assert (used["field"], used["column"], used["basis"], used["proof_kind"]) == (
        field, column, "model_verified", "assessed_column")
