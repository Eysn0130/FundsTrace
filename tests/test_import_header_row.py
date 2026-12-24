"""The heading row of a table no rule recognised, from the whole table or not at all. Synthetic rows."""
from decimal import Decimal
import io

from openpyxl import Workbook
import pytest

from app import db, table_import
from app.services.decisions import import_queue, import_readings
from test_automatic_table_import import preview
from test_decisions_import_queue import asked_column, models, staged  # noqa: F401
from test_folder_evidence import complete

HEAD = ["交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "余额", "摘要"]
ROWS = [["2026-01-01 10:01:00", "SYN-A", "SYN-B", "支出", "10.00", "90.00", "货款"],
        ["2026-01-01 10:02:00", "SYN-A", "SYN-C", "收入", "30.00", "120.00", "退款"],
        ["2026-01-01 10:03:00", "SYN-A", "SYN-B", "支出", "5.50", "114.50", "运费"]]
TOTAL = ["合计", "", "", "", "45.50", "", ""]


def _head(**renamed):
    return [renamed.get(name, name) for name in HEAD]


AMOUNT, TIME = _head(交易金额="本次数额"), _head(交易时间="本笔时间戳")


def _read(*lines):
    return import_readings.header_row(
        {number: dict(enumerate(line, 1)) for number, line in enumerate(lines, 1)}, table_import.VOUCHER_REFERENCE_PROFILE)


@pytest.mark.parametrize("head", [AMOUNT, TIME], ids=["amount", "time"])
@pytest.mark.parametrize("above", [0, 1, 3])
def test_a_heading_the_whole_table_bears_out_is_found_under_its_notes(head, above):
    assert _read(*[["合成说明"]] * above, head, *ROWS) == above + 1


@pytest.mark.parametrize("lines", [
    [["交易信息", "", "账户信息", "", "金额信息", "", ""], AMOUNT, *ROWS],
    [AMOUNT, ROWS[0], AMOUNT, *ROWS[1:]],
    [AMOUNT, *ROWS, TOTAL],
    [AMOUNT, *ROWS, ["本页合计", "45.50"]],
    [AMOUNT, *ROWS, [], ["另一张表"], TIME, *ROWS],
    [AMOUNT, *ROWS, [], ["账号", "户名", "开户行", "状态", "备注"], ["SYN-A", "合成", "合成行", "正常", ""]],
    [ROWS[0], AMOUNT, *ROWS[1:]],
    [AMOUNT],
], ids=["two-level", "repeated", "total", "short-total", "second-table", "account-table", "row-above", "no-rows"])
def test_anything_but_one_plain_table_stays_open(lines):
    assert _read(*lines) is None


def test_a_row_that_breaks_the_reading_or_the_balance_leaves_it_open():
    for column, text in ((0, "待定"), (4, "若干"), (4, "10.01"), (3, "其他"), (4, "")):
        rows = [list(row) for row in ROWS]
        rows[1][column] = text
        assert _read(AMOUNT, *rows) is None


def test_two_columns_that_could_both_be_meant_leave_it_open():
    head, rows = [*AMOUNT, "账面数额"], [[*row, row[4]] for row in ROWS]
    assert _read(head, *rows) is None


@pytest.mark.parametrize("head", [HEAD, _head(交易金额="数字"), _head(交易金额="对方余额"), _head(交易金额="本次数额(美元)"),
                                  _head(交易金额="本次数额", 交易时间="本笔时间戳")])
def test_no_missing_column_or_none_that_could_be_it_is_no_heading(head):
    assert _read(head, *ROWS) is None


def _csv(*lines):
    return "\n".join(",".join(line) for line in lines).encode() + b"\n"


def _xlsx(*lines):
    book = Workbook()
    for line in lines:
        book.active.append(line)
    kept = io.BytesIO()
    book.save(kept)
    return kept.getvalue()


# Rows in no order of time: which column is the time is then left to the question.
MIXED = [ROWS[1], ROWS[0], ROWS[2]]


@pytest.mark.parametrize("field, head, column, form", [
    ("amount", AMOUNT, 5, "csv"), ("amount", AMOUNT, 5, "xlsx"), ("amount", AMOUNT, 5, "zip"),
    ("trade_time", TIME, 1, "csv"), ("trade_time", TIME, 1, "xlsx"), ("trade_time", TIME, 1, "zip")])
def test_a_table_without_a_known_heading_is_opened_asked_and_booked(
        client, make_case, models, monkeypatch, field, head, column, form):
    from test_import_assessed_fields import _adopt, _calibrate, _zip

    models[1]["answer"] = lambda _role, text: (
        (field, 0.95) if asked_column(text) == f"C{column}" else ("NONE", 0.99))
    _calibrate(client, monkeypatch, "amount__chain_closed", "trade_time__whole_column")
    case = make_case()
    content = {"csv": _csv, "xlsx": _xlsx, "zip": lambda *lines: _zip({"甲/明细.csv": _csv(*lines)})}[form](
        head, *(MIXED if field == "trade_time" else ROWS))
    view = preview(client, case, content, filename=f"合成.{form}")
    # The heading row alone books nothing.
    assert view["table_summary"]["accepted"] == 0
    assert view["table_summary"]["documents"][0]["header_rows"] == [1]
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (decision["field"], decision["column"], decision["admission"]) == (field, column, "auto")
    ready = _adopt(client, case, view, [decision]).raise_for_status().json()
    job = complete(client, case, ready, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert sorted((r["trade_time"], r["amount"], r["balance"]) for r in rows) == [(r[0], r[4], r[5]) for r in ROWS]


@pytest.mark.parametrize("form", ["csv", "xlsx"])
@pytest.mark.parametrize("name,cells", [("本笔时间戳", None), ("实际还款日期", 10), ("放款日期", 10), ("登记日期", 10), ("数据日期", 10)])
def test_an_unnamed_time_is_asked_about_and_books_as_the_user_says(client, make_case, form, name, cells):
    case = make_case()
    rows = [[row[0][:cells], *row[1:]] for row in ROWS]
    view = preview(client, case, {"csv": _csv, "xlsx": _xlsx}[form](_head(交易时间=name), *rows), filename=f"合成.{form}")
    assert view["table_summary"]["accepted"] == 0 and view["table_summary"]["documents"][0]["header_rows"] == [1]
    ready = _again(client, case, view, {**view["mapping"], "trade_time": name})
    assert ready["table_summary"]["accepted"] == 3
    assert complete(client, case, ready, ready=True)["result"]["ok"] == 3


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "archive"])
@pytest.mark.parametrize("lines", [[AMOUNT, *ROWS, TOTAL], [AMOUNT, ROWS[0], AMOUNT, *ROWS[1:]]])
def test_a_table_the_whole_of_which_does_not_bear_the_heading_out_books_nothing(client, make_case, lines, packed):
    # Its heading row names all but the amount: the row is kept so that the user can name that column, no more.
    from test_import_assessed_fields import _zip

    case = make_case()
    view = preview(client, case, _zip({"明细.csv": _csv(*lines)}) if packed else _csv(*lines),
                   filename="合成.zip" if packed else "合成.csv")
    summary = view["table_summary"]
    assert summary["accepted"] == 0 and summary["reason_counts"]["missing_amount"] == len(ROWS)
    assert summary["documents"][0]["header_rows"][:1] == [1]
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    assert "unrecognized_members" not in stored["request_json"]
    job = complete(client, case, view)
    assert job["stage"] in ("done", "error") and not db.q_raw("select 1 from flows")


@pytest.mark.parametrize("change", ["parser", "original"])
def test_a_heading_row_is_bound_to_its_original_and_parser(client, make_case, monkeypatch, change):
    kept = import_queue._stage

    def altered(case_id, import_id, revision, position, decision):
        if change == "parser":
            decision["proof"]["parser"] = "another"
        else:
            decision["scope"]["source_sha256"] = "0" * 64
        kept(case_id, import_id, revision, position, decision)
    monkeypatch.setattr(import_queue, "_stage", altered)
    view = preview(client, make_case(), _csv(TIME, *MIXED))
    assert view["table_summary"]["documents"][0]["header_rows"] == []
    assert not db.q_raw("select 1 from import_column_decisions")


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "archive"])
def test_a_heading_is_found_while_a_unit_is_still_open(client, make_case, packed):
    from test_import_assessed_fields import _zip
    from test_import_readings import _rows

    # The amount is known by name but not its unit, and the time is not known at all.
    head = _head(交易时间="本笔时间戳", 交易金额="交易金额(单位)")
    content = _csv(head, *_rows(scale=100))
    case = make_case()
    view = preview(client, case, _zip({"明细.csv": content}) if packed else content,
                   filename="合成.zip" if packed else "合成.csv")
    # The time column is still a question: nothing is booked, and the upload goes on as it did before.
    assert view["table_summary"]["documents"][0]["header_rows"] == [1]
    assert view["table_summary"]["accepted"] == 0 and view["table_summary"]["unresolved"] == 24
    assert not db.q_raw("select 1 from flows")


def test_the_scales_the_headings_name_are_used_and_a_wrong_one_leaves_it_open():
    rows = [[*row[:5], str(Decimal(row[5]) / 100), row[6]] for row in ROWS]
    named = _head(交易时间="本笔时间戳", 余额="余额(万元)")
    assert _read(named, *[[*row[:5], f"{Decimal(row[5]) / 10000:f}", row[6]] for row in ROWS]) == 1
    assert _read(named, *rows) is None
    broken = [list(row) for row in ROWS]
    broken[1][4] = "31.00"
    assert _read(_head(交易时间="本笔时间戳", 交易金额="交易金额(单位)"), *broken) is None


@pytest.mark.parametrize("line", [
    ["2026-01-01 23:59:59", "SYN-A", "", "收入", "5000.00", "", "收入合计"],
    ["2026-01-01 23:59:59", "SYN-A", "", "", "5000.00", "", "合计"],
    ["2026-01-01 23:59:59", "SYN-A", "", "收入", "5000.00", "114.50", "本月合计"],
    ["2026-01-01 23:59:59", "合计", "", "收入", "5000.00", "114.50", ""],
    ["2026-01-01 23:59:59", "SYN-A", "", "收入", "5000.00", "", ""]], ids=str)
def test_a_dated_total_under_the_table_leaves_it_open(line):
    assert _read(AMOUNT, *ROWS, line) is None
    assert _read(TIME, *ROWS, line) is None


@pytest.mark.parametrize("line, found", [
    (["对方信息"], None), (["", "对方信息"], None), (["", "", "对方"], None), (["交易对手信息"], None), (["", "合成标题"], None),
    *((["", ""] * side + [text], None) for side in (0, 1) for text in (
        "对方客户信息", "往来单位信息", "对方单位", "对方账户及户名", "收方信息", "付方信息", "商户信息", "收款方明细", "收方", "付方",
        "收方账户", "转入方信息", "转出方", "受益人信息", "第三方信息", "关联方信息", "户主信息", "交易商户", "付款人清单",
        "Counterparty", "Payee Information", "对方信息：", "基本情况", "对方信息：账号、户名",
        "收款方：账号/户名", "对方说明", "对方账号：SYN-B", "客户信息：账号、户名", "往来账户明细", "客户明细", "他行账户明细", "去向账户明细")),
    *(([text], 2) for text in ("本方账号：SYN-A", "本方户名: 合成", "查询期间：2026-01-01 至 2026-02-28", "单位：元", "合成说明")),
    (["往来明细"], 2),
    (["合成银行交易明细"], 2), (["账户交易流水"], 2), (["查询结果：共 3 笔"], 2)], ids=str)
def test_only_a_title_or_a_note_may_stand_alone_above_the_heading(line, found):
    assert _read(line, AMOUNT, *ROWS) == found


def test_a_wrong_amount_beside_a_row_without_a_direction_is_not_borne_out():
    rows = [*ROWS, ["2026-01-01 10:04:00", "SYN-A", "SYN-B", "收入", "1.00", "115.50", "运费"],
            ["2026-01-01 10:05:00", "SYN-A", "SYN-B", "收入", "1.00", "116.50", "运费"]]
    assert _read(AMOUNT, *rows) == 1
    for wrong, column, text in ((1, 4, "31.00"), (1, 4, "30.00")):
        broken = [list(row) for row in rows]
        broken[wrong][column], broken[3][3] = text, ""
        assert _read(AMOUNT, *broken) is None


def _members(count, head=AMOUNT):
    return {f"{n:03d}/明细.csv": _csv(head, *[[row[0], f"SYN-{n}", *row[2:]] for row in ROWS]) for n in range(count)}


def _packed(members):
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:
        for name, raw in members.items():
            target.writestr(name, raw)
    return out.getvalue()


@pytest.mark.parametrize("count, batch", [(65, 64), (5, 2)])
def test_more_members_than_one_repreview_takes_are_taken_in_turns(client, make_case, monkeypatch, count, batch):
    monkeypatch.setattr(import_queue, "RULE_BATCH", batch)
    monkeypatch.setattr(import_queue, "RULE_SECONDS", 600)
    view = preview(client, make_case("合成多成员"), _packed(_members(count)), filename="合成.zip")
    assert all(document["header_rows"] == [1] for document in view["table_summary"]["documents"])


def test_a_directory_reads_as_the_same_files_packed_do(client, make_case):
    members = _members(3)
    packed = preview(client, make_case("合成打包"), _packed(members), filename="合成.zip")
    response = client.post(f"/api/v1/cases/{make_case('合成目录')}/imports/directory/preview",
                           files=[("files", (name, raw)) for name, raw in members.items()])
    assert response.status_code == 200, response.text
    keys = ("accepted", "unresolved", "reason_counts")
    assert {key: response.json()["table_summary"][key] for key in keys} == {key: packed["table_summary"][key] for key in keys}
    assert all(document["header_rows"] == [1] for document in response.json()["table_summary"]["documents"])


def test_the_balance_rule_stops_at_its_time_when_it_settles_nothing(client, make_case, monkeypatch):
    from test_import_assessed_fields import _zip

    # Money headings the rule has to look at, and a balance that never closes.
    head = ["交易时间", "本方账号", "对方账号", "收支标志", "本次数额", "本次结存数", "摘要"]
    rows = [[f"2026-01-{i + 1:02d} 10:00:00", "SYN-A", "SYN-B", "支出", "1.00", f"{(i * 7919) % 97}.00", "货款"] for i in range(24)]
    looked, kept = [], import_queue._whole_region
    monkeypatch.setattr(import_queue, "_whole_region", lambda *args, **more: looked.append(1) or kept(*args, **more))
    headers = import_queue.settle_headers

    def then_late(*args):
        found = headers(*args)
        looked.clear()
        monkeypatch.setattr(import_queue, "RULE_SECONDS", -1)
        return found
    monkeypatch.setattr(import_queue, "settle_headers", then_late)
    monkeypatch.setattr(import_queue, "enqueue", lambda *args, **more: 0)
    preview(client, make_case(), _zip({f"{n}/明细.csv": _csv(head, *rows) for n in range(4)}), filename="合成.zip")
    import_queue.settle(client.app, 10)
    assert len(looked) == 1


# Tables that are no ledger, as a case holds them beside its ledgers. Each keeps what it was: no heading, no question.
OTHERS = {
    "accounts": [["账号", "户名", "开户日期", "开户行", "币种", "余额", "状态"],
                 *[[f"SYN-{n}", f"合成{n}", f"2020-01-0{n}", "合成支行", "CNY", f"{n}00.00", "正常"] for n in range(1, 6)]],
    "summary": [["对方账号", "对方户名", "收付方向", "累计转入", "累计转出", "余额", "最近一次日期"],
                *[[f"SYN-{n}", f"合成{n}", "收入", f"{n}0.00", f"{n}.00", f"{n}00.00", f"2026-01-0{n}"] for n in range(1, 6)]],
    "notes": [["项目", "说明", "日期", "经办", "份数"], *[[f"第{n}项", "合成说明", f"2026-01-0{n}", "合成", str(n)] for n in range(1, 6)]],
    "calls": [["本机号码", "对方号码", "呼叫类型", "开始日期", "通话秒数", "费用", "备注"],
              *[["SYN-A", f"SYN-{n}", "主叫", f"2026-01-0{n} 10:00:00", str(n * 7), f"0.{n}0", ""] for n in range(1, 6)]],
    "freezes": [["账号", "户名", "冻结日期", "到期日期", "冻结余额", "文书号", "状态"],
                *[[f"SYN-{n}", "合成", f"2026-01-0{n}", f"2027-01-0{n}", f"{n}0.00", f"SYN-D{n}", "生效"] for n in range(1, 6)]],
    # In the order of their dates like a ledger, and nothing in them was paid: booked, they would count money twice or early.
    "contracts": [["付款账号", "收款账号", "付款户名", "收款户名", "金额", "合同签订日期"],
                  *[["SYN-A", f"SYN-{n}", "合成甲", f"合成{n}", "1000.00", f"2026-0{n}-01"] for n in range(1, 6)]],
    "contracts with a subject": [["付款账号", "收款账号", "收款户名", "摘要", "金额", "合同签订日期"],
                                 *[["SYN-A", f"SYN-{n}", f"合成{n}", "合成货款", "1000.00", f"2026-0{n}-01"] for n in range(1, 6)]],
    "repayments": [["付款账号", "收款账号", "付款户名", "收款户名", "金额", "约定还款日"],
                   *[["SYN-A", "SYN-B", "合成甲", "合成乙", "1000.00", f"2027-0{n}-01"] for n in range(1, 6)]],
    "months": [["本方账号", "本方户名", "收入金额", "支出金额", "余额", "统计日期"],
               *[["SYN-A", "合成甲", "300.00", "100.00", f"{1000 + 200 * n}.00", f"2026-0{n}-01"] for n in range(1, 6)]]}


@pytest.mark.parametrize("form", ["csv", "xlsx"])
@pytest.mark.parametrize("lines", OTHERS.values(), ids=OTHERS)
def test_a_table_that_is_no_ledger_raises_no_question_and_books_nothing(client, make_case, models, lines, form):
    case = make_case()
    view = preview(client, case, {"csv": _csv, "xlsx": _xlsx}[form](*lines), filename=f"合成.{form}")
    assert import_queue.settle(client.app, 10)
    summary = view["table_summary"]
    assert summary["accepted"] == 0 and not summary["documents"][0]["header_rows"]
    assert not models[0] and not db.q_raw("select 1 from import_column_decisions")


NAMED = ["申请时间", "约定还款日", "本方账号", "对方账号", "收付方向", "交易金额", "账户余额"]


def _entries(*times):
    """Five rows of one closing ledger, each opening with its cells of ``times``."""
    return [[*(cells[n] for cells in times), "SYN-BOOK", f"SYN-P{n}", "支", f"{n + 1}.00", f"{1000 - sum(range(1, n + 2))}.00"]
            for n in range(5)]


def _again(client, case, view, mapping):
    from test_import_column_decision import repreview

    return repreview(client, case, view, mapping=mapping).raise_for_status().json()


@pytest.mark.parametrize("names, chosen", [(("业务时点", "清算日期"), "清算日期"), (("业务时点", "系统登记时间"), "系统登记时间"),
                                          (("申请时间", "约定还款日"), "申请时间"), (("交易创建时间", "清算日期"), "交易创建时间")])
def test_the_time_the_user_chooses_replaces_the_one_its_cells_told(client, make_case, names, chosen):
    stamps = [f"2026-01-0{n} 10:0{n}:01" for n in range(1, 6)]
    others = [f"2026-07-0{n}" for n in range(1, 6)]
    case = make_case()
    view = preview(client, case, _csv([*names, *NAMED[2:]], *_entries(stamps, others)))
    ready = _again(client, case, view, {**view["mapping"], "trade_time": chosen, "self_account": "本方账号", "counter_account": "对方账号",
                                       "direction": "收付方向", "amount": "交易金额", "balance": "账户余额"})
    assert ready["table_summary"]["accepted"] == 5
    assert complete(client, case, ready, ready=True)["result"]["ok"] == 5
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    expected = stamps if chosen == names[0] else [f"{day} 00:00:00" for day in others]
    assert sorted(row["trade_time"] for row in rows) == expected


def test_a_clock_the_user_takes_away_is_not_put_back(client, make_case):
    days, clocks = [f"2026-01-0{n}" for n in range(1, 6)], [f"1{n}:0{n}:01" for n in range(1, 6)]
    case = make_case()
    view = preview(client, case, _csv(["交易日期", "业务时刻", *NAMED[2:]], *_entries(days, clocks)))
    assert view["mapping"]["time_part"] == "业务时刻"
    # Repeating the shown mapping keeps it; leaving it out takes it away.
    kept = _again(client, case, view, view["mapping"])
    assert kept["mapping"]["time_part"] == "业务时刻" and kept["table_summary"]["accepted"] == 5
    ready = _again(client, case, kept, {field: column for field, column in kept["mapping"].items() if field != "time_part"})
    assert "time_part" not in ready["mapping"] and ready["table_summary"]["accepted"] == 5
    assert complete(client, case, ready, ready=True)["result"]["ok"] == 5
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert sorted(row["trade_time"] for row in rows) == [f"{day} 00:00:00" for day in days]


@pytest.mark.parametrize("names,columns", [
    (("交易日期", "业务时刻"), 1), (("交易日期", "业务时点"), 2)])
def test_changing_another_column_leaves_the_clock_its_cells_told(client, make_case, names, columns):
    days, clocks = [f"2026-01-0{n}" for n in range(1, 6)], [f"1{n}:0{n}:01" for n in range(1, 6)]
    stamps = [f"{day} {clock}" for day, clock in zip(days, clocks)]
    rows = [[*row, "合成甲", "合成乙"] for row in _entries(days, clocks if columns == 1 else stamps)]
    case = make_case()
    view = preview(client, case, _csv([*names, *NAMED[2:], "摘要", "随附说明"], *rows))
    ready = _again(client, case, view, {**view["mapping"], "summary": "随附说明"})
    assert ready["table_summary"]["accepted"] == 5
    assert complete(client, case, ready, ready=True)["result"]["ok"] == 5
    booked = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert sorted(row["trade_time"] for row in booked) == stamps


def test_a_placeholder_clock_stays_blank_after_a_repeated_preview(client, make_case):
    days, clocks = [f"2026-01-0{n}" for n in range(1, 6)], ["11:01:01", "-", "13:03:01", "无", "15:05:01"]
    case = make_case()
    view = preview(client, case, _csv(["交易日期", "业务时刻", *NAMED[2:]], *_entries(days, clocks)))
    assert view["table_summary"]["accepted"] == 5
    ready = _again(client, case, view, view["mapping"])
    assert ready["table_summary"]["accepted"] == 5
    assert complete(client, case, ready, ready=True)["result"]["ok"] == 5
