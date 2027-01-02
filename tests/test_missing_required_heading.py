"""A table whose time or amount stands under a heading the rules do not know: never dropped whole.

The heading row and the recognised columns are kept, the missing column is asked, and the user can name it
before or after the commit. All data is synthetic.
"""
import io
import threading

import pytest

from app import db
from app.services import import_column_apply
from app.services.decisions import import_queue
from test_automatic_table_import import preview
from test_decisions_import_queue import asked_column, models, staged  # noqa: F401
from test_folder_evidence import complete
from test_import_column_decision import repreview

HEAD = ["交易日期", "本方账号", "本方户名", "对方账号", "对方户名", "借贷标志", "发生额", "结余", "摘要", "凭证号"]
TIMES = ("起息日", "起息日期", "办理日期", "付款时间", "支付时间", "创建时间", "完成时间")
AMOUNTS = ("成交数", "款项")
ROWS = 30


def sheet(changes, before=(), rows=ROWS):
    out, balance = [[*line] for line in before] + [[changes.get(name, name) for name in HEAD]], 100000
    for i in range(rows):
        amount, flag = 100 + i * 7, "贷" if i % 3 == 0 else "借"
        balance += amount if flag == "贷" else -amount
        out.append([f"2026-03-{i + 1:02d}", "SYN6222000000011", "合成甲", f"SYN62220000{i % 5:05d}", f"合成乙{i % 5}", flag,
                    f"{amount}.00", f"{balance}.00", "货款", f"V{i:05d}"])
    return out


def book(*sheets):
    from openpyxl import Workbook
    made = Workbook()
    made.remove(made.active)
    for number, lines in enumerate(sheets, 1):
        page = made.create_sheet(f"表{number}")
        for line in lines:
            page.append(line)
    out = io.BytesIO()
    made.save(out)
    return out.getvalue()


def upload(client, case, payload):
    view = preview(client, case, payload, filename="合成.xlsx")
    import_queue.settle(client.app, 10)
    return view


CASES = [*(("交易日期", name, 1, "trade_time") for name in TIMES), *(("发生额", name, 7, "amount") for name in AMOUNTS)]


@pytest.mark.parametrize("known,name,column,field", CASES)
def test_the_heading_row_stays_and_the_missing_column_is_asked(client, make_case, models, known, name, column, field):
    models[1]["answer"] = lambda _role, _text: ("NONE", 0.99)
    case = make_case()
    view = upload(client, case, book(sheet({known: name})))
    summary = view["table_summary"]
    assert (summary["accepted"], summary["reason_counts"]) == (0, {
        "missing_time" if field == "trade_time" else "missing_amount": ROWS})
    assert summary["documents"][0]["header_rows"] == [1]
    questions = {item["column"]: item for item in staged(client, case, view).json()["questions"]}
    assert questions[column]["state"] == "undecided"
    # The user names the column in the original and the whole table is read again and booked.
    chosen = repreview(client, case, view, mapping={**view["mapping"], field: name})
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["table_summary"]["accepted"] == ROWS
    assert complete(client, case, chosen.json(), ready=True)["result"]["ok"] == ROWS


@pytest.mark.parametrize("name,is_asked", (("付款时间", True), ("起息日", False)))
def test_a_heading_that_names_another_day_is_not_asked_of_the_models(client, make_case, models, name, is_asked):
    """起息日 names another day than the payment's (06a97e025): models that would take it are not asked; the user can."""
    asked = []
    models[1]["answer"] = lambda _role, text: asked.append(asked_column(text)) or (
        ("trade_time", 0.99) if asked_column(text) == "C1" else ("NONE", 0.99))
    case = make_case()
    view = upload(client, case, book(sheet({"交易日期": name})))
    decisions = staged(client, case, view).json()["decisions"]
    assert ("C1" in asked, [item["column"] for item in decisions]) == ((True, [1]) if is_asked else (False, []))


@pytest.mark.parametrize("known,name,column,field", (("交易日期", "付款时间", 1, "trade_time"), CASES[-1]))
def test_the_models_answer_is_only_a_suggestion_until_the_user_takes_it(client, make_case, models, known, name, column, field):
    models[1]["answer"] = lambda _role, text: (field, 0.99) if asked_column(text) == f"C{column}" else ("NONE", 0.99)
    case = make_case()
    view = upload(client, case, book(sheet({known: name})))
    [decision] = staged(client, case, view).json()["decisions"]
    assert (decision["field"], decision["column"], decision["admission"]) == (field, column, "confirm_required")
    refused = repreview(client, case, view, column_decisions=[
        {"receipt_id": decision["position"], "confirmed_by_user": False}])
    assert refused.status_code == 422
    taken = repreview(client, case, view, column_decisions=[
        {"receipt_id": decision["position"], "confirmed_by_user": True}]).raise_for_status().json()
    assert taken["table_summary"]["accepted"] == ROWS


@pytest.mark.parametrize("known,name,column,field", (CASES[0], CASES[-1]))
def test_a_file_committed_with_nothing_booked_can_be_named_afterwards(client, make_case, models, known, name, column, field):
    models[1]["answer"] = lambda _role, _text: ("NONE", 0.99)
    case = make_case()
    view = upload(client, case, book(sheet({known: name})))
    assert complete(client, case, view, ready=True)["result"]["ok"] == 0
    revision = import_column_apply._old(case, view["import_id"])[2]
    again = import_column_apply.apply_sync(threading.Event(), case, view["import_id"], None, preview_only=True,
                                           ready_revision=revision)["preview"]
    chosen = repreview(client, case, again, mapping={**again["mapping"], field: name}).raise_for_status().json()
    assert complete(client, case, chosen, ready=True)["result"]["ok"] == ROWS
    assert db.q_raw("select count(*) n, sum(amount) s from flows where case_id=?", [case]) == [
        {"n": ROWS, "s": sum(100 + i * 7 for i in range(ROWS))}]


def test_a_heading_printed_again_on_a_later_page_is_read_as_one(client, make_case, models):
    models[1]["answer"] = lambda _role, _text: ("NONE", 0.99)
    lines = sheet({"交易日期": "起息日"})
    lines[16:16] = [lines[0]]
    case = make_case()
    view = upload(client, case, book(lines))
    chosen = repreview(client, case, view, mapping={**view["mapping"], "trade_time": "起息日"}).raise_for_status().json()
    assert chosen["table_summary"]["accepted"] == ROWS


NO_LEDGERS = {
    "余额表": [["账号", "户名", "币种", "账户余额", "余额日期"], *([f"SYN622200{i:04d}", f"合成{i}", "人民币", f"{i}00.00", "2026-03-01"]
                                                    for i in range(12))],
    "开户资料": [["客户姓名", "证件号码", "账号", "开户日期", "开户网点", "账户状态"],
             *([f"合成{i}", f"SYN{i:06d}", f"SYN622200{i:04d}", "2020-01-01", "合成支行", "正常"] for i in range(12))],
    "说明页": [["说明"], ["一、本表由合成程序导出"], ["二、金额单位为元"], ["三、如有疑问请核对原件"]],
    "订单": [["订单号", "客户名称", "商品名称", "数量", "单价", "创建时间"],
           *([f"SYN{i:06d}", f"合成{i}", "合成品", "2", "10.00", "2026-03-01"] for i in range(12))],
    "账户汇总": [["序号", "户名", "账号", "币种", "转出笔数", "转出金额", "转入笔数", "转入金额", "交易总额", "首次交易", "末次交易", "备注"],
             *([str(i + 1), f"合成{i}", f"SYN622200{i:04d}", "人民币", "3", "30.00", "2", "20.00", "50.00", "2026-03-01", "2026-04-01", "合成"]
               for i in range(12))],
    "对手汇总": [["对方账号", "对方户名", "转出金额", "转入金额", "首次交易日期", "备注"],
             *([f"SYN622200{i:04d}", f"合成{i}", "30.00", "20.00", "2026-03-01", "合成"] for i in range(12))],
    "对账汇总": [["账号", "户名", "借方笔数", "贷方笔数", "统计日期"], *([f"SYN622200{i:04d}", f"合成{i}", "3", "4", "2026-03-01"]
                                                      for i in range(12))],
}


@pytest.mark.parametrize("name", NO_LEDGERS)
def test_what_is_no_ledger_is_not_opened(client, make_case, models, name):
    models[1]["answer"] = lambda _role, _text: ("NONE", 0.99)
    case = make_case()
    view = upload(client, case, book(sheet({}), NO_LEDGERS[name]))
    [_ledger, other] = view["table_summary"]["documents"] if len(view["table_summary"]["documents"]) == 2 else [None, None]
    assert view["table_summary"]["accepted"] == ROWS
    assert not (view["table_summary"]["reason_counts"].keys() & {"missing_time", "missing_amount"})
    assert not other or not any(item["reason_code"] in ("missing_time", "missing_amount")
                                for item in other.get("column_questions", ()))
    assert all(item["member_path"] == "worksheets/0001" for item in staged(client, case, view).json()["questions"])


@pytest.mark.parametrize("above", ("对方信息", "收方信息"))
def test_a_group_name_above_the_heading_keeps_it_closed(client, make_case, models, above):
    case = make_case()
    view = upload(client, case, book(sheet({"交易日期": "起息日"}, before=[[above]])))
    assert view["table_summary"]["accepted"] == 0 and not view["table_summary"]["documents"][0]["header_rows"]


@pytest.mark.parametrize("known,name,column,field", (CASES[0], CASES[-1]))
@pytest.mark.parametrize("noted", [False, True], ids=["same bytes", "note added"])
def test_a_file_whose_missing_column_the_user_named_is_booked_once(client, database, make_case, models, noted, known, name, column, field):
    from test_same_file_twice import twice
    models[1]["answer"] = lambda _role, _text: ("NONE", 0.99)

    def named(client, case, payload, filename):
        view = preview(client, case, payload, filename=filename)
        import_queue.settle(client.app, 30)
        if view["table_summary"]["accepted"] or view["mapping"].get(field):
            return view
        return repreview(client, case, view, mapping={**view["mapping"], field: name}).raise_for_status().json()
    lines = sheet({known: name})
    first, second = book(lines), book([*lines, ["以下空白", *[None] * (len(HEAD) - 1)]])
    once, again = twice(client, database, make_case(), first, second if noted else first, "合成.xlsx", take=named)
    assert once == again == (ROWS, sum(100 + i * 7 for i in range(ROWS)))
