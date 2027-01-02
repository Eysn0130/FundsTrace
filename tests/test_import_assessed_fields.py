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


@pytest.fixture(autouse=True)
def short_tables(monkeypatch):
    # Three postings stand for a ledger here; test_import_assessed holds how many an amount really needs.
    monkeypatch.setattr(import_assessed, "_MOVE_STEPS", 2)
    monkeypatch.setattr(import_assessed, "_MOVE_SIZES", 2)


HEAD = ["交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "余额", "摘要", "交易渠道", "交易流水号", "币种"]
ROWS = [["2026-01-01 10:01:00", "SYN-A", "SYN-B", "支出", "10.00", "90.00", "货款", "柜面", "N001", "CNY"],
        ["2026-01-01 10:02:00", "SYN-A", "SYN-C", "收入", "30.00", "120.00", "退款", "网银", "N002", "CNY"],
        ["2026-01-01 10:03:00", "SYN-A", "SYN-B", "支出", "5.50", "114.50", "运费", "柜面", "N003", "CNY"]]
# Income and expense in two columns instead of a marker and an amount.
SPLIT = [[*row[:3], *(("", row[4]) if row[3] == "支出" else (row[4], "")), *row[5:]] for row in ROWS]
# field: (heading the rules leave open, column from 1, path)
CASES = {"balance": ("本次账面余额", 6, "balance__chain_closed"),
         "expense_amt": ("本次取出数额", 5, "expense_amt__chain_closed"),
         # 业务事由 now has a direct rule. Exercise the full decision path on an unlisted heading.
         "summary": ("交易明细摘要", 7, "summary__whole_column"),
         "channel": ("柜台通道信息", 8, "channel__whole_column"),
         "currency": ("资金币别代号", 10, "currency__whole_column"),
         # The table is opened by its other headings (F93). A heading no rule knows has a path of its own.
         "amount": ("实际金额", 5, "amount__chain_closed"),
         "amount, unfamiliar": ("钱数", 5, "amount__unfamiliar_chain_closed"),
         "amount, unit written": ("款项多少(元)", 5, "amount__unfamiliar_chain_closed"),
         "trade_time": ("业务时间戳", 1, "trade_time__only_date"),
         "trade_time, unfamiliar": ("款项发生时间", 1, "trade_time__unfamiliar_only_date"),
         "trade_time, answered": ("款子划走时间", 1, "trade_time__unfamiliar_heading_answered"),
         "trade_time, abbreviated": ("DONGZHANGSJ", 1, "trade_time__unfamiliar_heading_answered")}


def _rows(field, rows=ROWS):
    """The currency is asked about only where a row states one its unbound column cannot settle."""
    return [*rows[:2], [*rows[2][:9], "USD"]] if field == "currency" else rows


def _table(field):
    heading, column, _path = CASES[field]
    names, rows = HEAD, ROWS
    if field == "expense_amt":
        names, rows = [*HEAD[:3], "收入金额", "支出金额", *HEAD[5:]], SPLIT
    head = [heading if n == column else name for n, name in enumerate(names, 1)]
    rows = _rows(field, rows)
    return "\n".join(",".join(line) for line in [head, *rows]).encode() + b"\n"


def _archive(content):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("甲/明细.csv", content)
    return packed.getvalue()


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "archive"])
@pytest.mark.parametrize("field", list(CASES))
def test_an_assessed_use_reaches_the_ledger(client, make_case, models, monkeypatch, field, packed):
    content, (_heading, column, path) = _table(field), CASES[field]
    field = field.split(",")[0]
    models[1]["answer"] = lambda _role, text: (
        (field, 0.95) if asked_column(text) == f"C{column}" else ("NONE", 0.99))
    model = calibration.model_revision(client.app.state.model_runtime, review.REVIEW_VERSION)
    monkeypatch.setattr(calibration, "ENTRIES", tuple(calibration.Entry(
        "import", import_assessed.CLAIM, path, import_assessed.question(narrowed), model, 0.8, None, 300, 0, "0" * 64)
        for narrowed in (False, True)))
    case = make_case()
    view = (preview(client, case, _archive(content), filename="合成.zip") if packed else preview(client, case, content))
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
        (line[0], line[4], line[5], line[6], line[9]) for line in _rows(field)]
    [used] = job["result"]["model_mapping"]
    assert (used["field"], used["column"], used["basis"], used["proof_kind"]) == (
        field, column, "model_verified", "assessed_column")


def _csv(head, rows):
    return "\n".join(",".join(line) for line in [head, *rows]).encode() + b"\n"


def _zip(members):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        for path, content in members.items():
            archive.writestr(path, content)
    return packed.getvalue()


def _calibrate(client, monkeypatch, *paths):
    model = calibration.model_revision(client.app.state.model_runtime, review.REVIEW_VERSION)
    monkeypatch.setattr(calibration, "ENTRIES", tuple(calibration.Entry(
        "import", import_assessed.CLAIM, path, import_assessed.question(*kind), model, 0.8, None, 300, 0, "0" * 64)
        for path in paths for kind in ((False,), (True,), (False, True))))


def _renamed(changes):
    return [changes.get(name, name) for name in HEAD]


def _other(rows, account):
    """The same table for another account, days and references."""
    return [[row[0].replace("2026-01-01", "2026-02-02"), account, *row[2:6], row[6] + account, row[7], row[8].replace("N", "M"), row[9]]
            for row in rows]


def _adopt(client, case, view, decisions):
    return repreview(client, case, view, column_decisions=[
        {"receipt_id": decision["position"], "confirmed_by_user": False} for decision in decisions])


def test_columns_that_open_rows_and_columns_that_do_not_are_adopted_together(client, make_case, models, monkeypatch):
    head, rows = _renamed({"收支标志": "标记", "摘要": CASES["summary"][0]}), [
        [*row[:3], {"支出": "借", "收入": "贷"}[row[3]], *row[4:]] for row in ROWS]
    models[1]["answer"] = lambda _role, text: (
        {"C4": "direction", "C7": "summary"}.get(asked_column(text), "NONE"), 0.95)
    monkeypatch.setattr(import_assessed, "_DIRECTION_STEPS", 1)
    _calibrate(client, monkeypatch, "direction__chain_closed", "summary__whole_column")
    case = make_case()
    view = preview(client, case, _csv(head, rows))
    assert view["table_summary"]["accepted"] == 2
    assert import_queue.settle(client.app, 10)
    decisions = staged(client, case, view).raise_for_status().json()["decisions"]
    assert {(d["field"], d["admission"]) for d in decisions} == {("direction", "auto"), ("summary", "auto")}
    ready = _adopt(client, case, view, decisions).raise_for_status().json()
    assert complete(client, case, ready, ready=True)["result"]["ok"] == 3


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "archive"])
def test_plain_business_reason_reaches_the_ledger_by_rule(client, make_case, models, packed):
    case = make_case()
    blob = _csv(_renamed({"摘要": "业务事由"}), ROWS)
    view = preview(client, case, _archive(blob) if packed else blob, "book.zip" if packed else "book.csv")
    [fact] = [r for r in view["table_summary"]["mapping_evidence"] if r["field"] == "summary"]
    assert (fact["column_index"], fact["basis"]) == ("7", "reading_header_alias")
    assert import_queue.settle(client.app, 10)
    assert not staged(client, case, view).raise_for_status().json()["decisions"]
    assert complete(client, case, view, ready=True)["result"]["ok"] == 3
    booked = client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["items"]
    assert sorted((r["amount"], r["summary"]) for r in booked) == sorted((r[4], r[6]) for r in ROWS)


def test_plain_business_reason_leaves_only_the_direction_to_the_models(client, make_case, models, monkeypatch):
    head = _renamed({"收支标志": "标记", "摘要": "业务事由"})
    rows = [[*r[:3], {"支出": "借", "收入": "贷"}[r[3]], *r[4:]] for r in ROWS]
    models[1]["answer"] = lambda _role, text: (
        {"C4": "direction", "C7": "summary"}.get(asked_column(text), "NONE"), 0.95)
    monkeypatch.setattr(import_assessed, "_DIRECTION_STEPS", 1)
    _calibrate(client, monkeypatch, "direction__chain_closed", "summary__whole_column")
    case = make_case()
    view = preview(client, case, _csv(head, rows))
    assert view["table_summary"]["accepted"] == 2
    assert import_queue.settle(client.app, 10)
    decisions = staged(client, case, view).raise_for_status().json()["decisions"]
    assert [(d["field"], d["admission"]) for d in decisions] == [("direction", "auto")]
    ready = _adopt(client, case, view, decisions).raise_for_status().json()
    assert complete(client, case, ready, ready=True)["result"]["ok"] == 3
    booked = client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["items"]
    assert sorted((r["amount"], r["summary"]) for r in booked) == sorted((r[4], r[6]) for r in rows)


def test_an_answer_reaches_only_its_own_member(client, make_case, models, monkeypatch):
    # The same file name in two folders, one further down, another heading row, and a damaged workbook.
    unread = _renamed({"余额": "本次账面余额"})
    members = {"甲/明细.csv": _csv(unread, ROWS), "乙/明细.csv": _csv(HEAD, _other(ROWS, "SYN-D")),
               "乙/丙/丁/明细.csv": _csv(["编号", *unread], [["1", *row] for row in _other(ROWS, "SYN-E")]),
               "乙/坏.xlsx": b"PK\x03\x04 not a workbook"}
    models[1]["answer"] = lambda _role, text: (
        ("balance", 0.95) if asked_column(text) in ("C6", "C7") else ("NONE", 0.99))
    _calibrate(client, monkeypatch, "balance__chain_closed")
    case = make_case()
    view = preview(client, case, _zip(members), filename="合成.zip")
    assert import_queue.settle(client.app, 20)
    decisions = [d for d in staged(client, case, view).raise_for_status().json()["decisions"] if d["admission"] == "auto"]
    assert {(d["scope"]["member_path"], d["column"]) for d in decisions} == {("甲/明细.csv", 6), ("乙/丙/丁/明细.csv", 7)}
    # Only the first is adopted: neither its namesake nor the deeper member gains anything.
    [first] = [d for d in decisions if d["scope"]["member_path"] == "甲/明细.csv"]
    ready = _adopt(client, case, view, [first]).raise_for_status().json()
    def balances(shown):
        return {(e["member_path"], e["column_index"], e["basis"]) for e in shown["table_summary"]["mapping_evidence"]
                if e["field"] == "balance"}
    before, after = balances(view), balances(ready)
    assert {tuple(map(str, e)) for e in after - before} == {("甲/明细.csv", "6", "model_verified")}
    assert ready["table_summary"]["accepted"] == view["table_summary"]["accepted"] == 9
    job = complete(client, case, ready, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 9
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]
    held = {}
    for row in rows:
        held.setdefault(row["summary"][2:] or "SYN-A", []).append(row["balance"])
    assert sorted(held["SYN-A"]) == sorted(held["SYN-D"]) == ["114.50", "120.00", "90.00"]
    assert held["SYN-E"] == [None] * 3


def test_a_member_is_asked_what_the_same_table_alone_is(client, make_case, models):
    from app.services import import_column_decision
    from app.services.decisions import import_queue

    models[1]["answer"] = lambda _role, _text: ("NONE", 0.99)
    content = ("交易时间,本方账号,对方账号,收支标志,交易金额,本次账面余额,业务事由\n"
               "2026-01-01 10:01:00,SYN-A,SYN-B,支出,10.00,90.00,货款\n"
               "2026-01-01 10:02:00,SYN-A,SYN-C,收入,30.00,120.00,退款\n").encode()
    asked = []
    for name, data in (("合成.csv", content), ("合成.zip", _zip({"甲/明细.csv": content}))):
        case = make_case(name)
        view = preview(client, case, data, filename=name)
        assert import_queue.settle(client.app, 10)
        questions = staged(client, case, view).json()["questions"]
        asked.append(sorted(question["position"].split(":", 1)[1] for question in questions))
    assert asked[0] and asked[0] == asked[1]
