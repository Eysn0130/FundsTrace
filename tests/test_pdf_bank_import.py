"""Text PDF ledgers through the ordinary table import: layouts, page evidence and refusals. All data is invented."""
import datetime as dt
from decimal import Decimal
import io
import math
import re
import sys
import threading
import time

import pytest

from app import paths, pdf_glyphs, pdf_tables, table_amount_sign, table_import
from app.services import imports
from pdf_forms import Page, document, width
from pdf_ledgers import Ledger, money

CARD, ACCOUNT, OTHER = "6222020200011112222", "0200011101020304050", "6222021234567890123"


def plan_of(raw, name="流水.pdf"):
    parsed = imports._parse(
        io.BytesIO(raw), suffix=".xls", table_profile=table_import.VOUCHER_REFERENCE_XLS_PROFILE, _auto_event_profile=True,
        reported_bank_name_roles=True, recognize_material_feedback=True, direction_alternatives=True,
        reported_direction_codes=True, retain_physical_csv=True, transaction_text_columns=True, source_name=name,
        structure_reading=True, amount_sign=True)
    return parsed[0].attrs["table_plan"]


def flows(plan):
    """``(time, signed cents, balance cents, counter account)`` of each accepted row."""
    result = []
    for row in plan["rows"]:
        out = row["payer_account"] == row["self_account"]
        result.append((row["trade_time"], int(row["amount"] * 100) * (-1 if out else 1),
                       None if row["balance"] is None else int(row["balance"] * 100),
                       row["payee_account"] if out else row["payer_account"]))
    return result


def reasons(plan):
    return [record["details"]["reason"] for record in plan["records"] if record["reason_code"] == "pdf_unverified"]


def drop(page, texts):
    """Take printed strings off a page."""
    page.ops = [op for op in page.ops if not any(f"<{text.encode('utf-16-be').hex()}>" in op.lower() for text in texts)]


def assert_whole_hold(raw, words):
    plan = plan_of(raw)
    assert not plan["rows"]
    held = reasons(plan)
    assert held and all(words in reason for reason in held), held[:1]
    return plan


def entries(count, start=100_000, day=dt.datetime(2024, 1, 2, 9, 0, 5)):
    """Invented movements ``(time, signed cents, balance cents)``, never twice the same amount."""
    result, balance = [], start
    for index in range(count):
        change = (1 if index % 3 else -1) * (1_234 + index * 77)
        balance += change
        result.append((day + dt.timedelta(hours=7 * index), change, balance))
    return result


def expected(items, counter=OTHER, clock=True):
    return [(time if clock else dt.datetime.combine(time, dt.time()), change, balance, counter)
            for time, change, balance in items]


# The layouts below follow the shapes common bank statements print; no bank's own form is copied.

def signed_grid(items, **options):
    """Ruled, one signed amount column, every cell centred vertically, date and account on two lines."""
    ledger = Ledger([
        ("交易日期", 20, 80, "left"), ("账号", 80, 150, "left"), ("储种", 150, 180, "left"), ("序号", 180, 210, "left"),
        ("币种", 210, 245, "left"), ("钞汇", 245, 270, "left"), ("摘要", 270, 320, "left"), ("地区", 320, 350, "left"),
        ("收入/支出金额", 350, 430, "right"), ("余额", 430, 510, "right"), ("对方户名", 510, 590, "left"),
        ("对方账号", 590, 680, "left"), ("渠道", 680, 760, "left")],
        **{"ruled": True, "valign": "middle", "per_page": 12, **options},
        head=lambda number, count: [[(300, "借记账户历史明细（电子版）")],
                                    [(20, f"卡号 {CARD}"), (300, "户名：测试甲"), (500, "起止日期：2024-01-01 — 2024-12-31")]],
        foot=lambda number, count: [[(350, f"第 {number} 页/共 {count} 页")]])
    rows = [[f"{time:%Y-%m-%d}\n{time:%H:%M:%S}", f"{ACCOUNT[:13]}\n{ACCOUNT[13:]}", "活期", f"{index:05d}", "人民币", "钞",
             "转账" if change > 0 else "消费", "0200", money(change, "+"), money(balance),
             "测试乙" if index % 4 else "测试丙科技有限\n公司", f"{OTHER[:13]}\n{OTHER[13:]}", "快捷支付"]
            for index, (time, change, balance) in enumerate(items)]
    return ledger, rows


def plain_list(items, **options):
    """No rules, narrow blanks between columns, long names on a second line under the first."""
    ledger = Ledger([
        ("交易日期", 20, 75, "left"), ("交易时间", 75, 120, "left"), ("交易摘要", 120, 170, "left"),
        ("交易金额", 170, 235, "right"), ("本次余额", 235, 305, "right"), ("对方户名", 312, 380, "left"),
        ("对方账号", 385, 480, "left"), ("日志号", 485, 540, "left"), ("交易附言", 545, 640, "left")],
        **{"per_page": 14, **options},
        head=lambda number, count: [[(320, "账户活期交易明细清单")],
                                    [(20, "户名：测试甲"), (200, f"账户：{CARD}"), (420, "币种：人民币")]],
        foot=lambda number, count: [[(20, "温馨提示：本清单仅供参考"), (600, f"第{number}页，共{count}页")]])
    rows = [[f"{time:%Y%m%d}", f"{time:%H%M%S}", "转存" if change > 0 else "消费", money(change, "+"), money(balance),
             "测试乙" if index % 5 else "测试丁贸易有\n限公司", OTHER, f"{100000 + index}", "货款 3 万元" if index % 2 else "财付通"]
            for index, (time, change, balance) in enumerate(items)]
    return ledger, rows


SPLIT = [("交易日期", 20, 80, "left"), ("凭证号", 80, 130, "left"), ("摘要", 130, 210, "left"),
         ("借方发生额", 210, 290, "right"), ("贷方发生额", 290, 370, "right"), ("余额", 370, 450, "right"),
         ("对方户名", 455, 540, "left"), ("对方账号", 545, 650, "left")]


def split_book(items, start=100_000, per_page=8, ruled=True, **options):
    """Debit and credit columns with carried balances, page subtotals and a running total."""
    ledger = Ledger(SPLIT, ruled=ruled, per_page=10_000, **options)
    pages, before, spent, earned = [], start, 0, 0
    count = -(-len(items) // per_page)
    for number in range(count):
        chunk = items[number * per_page:(number + 1) * per_page]
        out, came = sum(-change for _t, change, _b in chunk if change < 0), sum(change for _t, change, _b in chunk if change > 0)
        spent, earned = spent + out, earned + came
        rows = [["", "", "承前页", "", "", money(before), "", ""]]
        rows += [[f"{time:%Y-%m-%d}", f"{index:03d}", "往来", money(-change) if change < 0 else "", money(change) if change > 0 else "",
                  money(balance), "测试乙公司", OTHER] for index, (time, change, balance) in enumerate(chunk, number * per_page)]
        before = chunk[-1][2]
        rows += [["", "", "本页小计", money(out), money(came), "", "", ""], ["", "", "过次页", "", "", money(before), "", ""]]
        if number == count - 1:
            rows[-1] = ["", "", "累计", money(spent), money(earned), money(before), "", ""]
        ledger.head = [[(300, "账户明细对账单")], [(20, f"账号：{ACCOUNT}"), (220, "户名：测试甲公司"), (420, "币种：人民币"), (560, "单位：元")]]
        ledger.foot = [[(320, f"第 {number + 1} 页"), (380, f"共 {count} 页")]]
        pages += ledger.pages(rows)
    return pages


@pytest.mark.parametrize("options", [{}, {"valign": "top"}, {"valign": "bottom"}, {"ruled": False}, {"ruled": False, "valign": "bottom"},
                                     {"heading": "first"}])
def test_signed_amounts_in_every_alignment(options):
    items = entries(30)
    ledger, rows = signed_grid(items, **options)
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected(items)
    assert not [record for record in plan["records"] if record["disposition"] == "unresolved"]
    names = {row["payer_name"] for row in plan["rows"]} | {row["payee_name"] for row in plan["rows"]}
    assert "测试丙科技有限公司" in names
    last = plan["records"][-1]["details"]
    assert (last["document_page"], last["document_line"]) == ("3", "6")


@pytest.mark.parametrize("valign", ["top", "middle"])
def test_an_unruled_list_with_wrapped_names(valign):
    items = entries(40)
    ledger, rows = plain_list(items, valign=valign)
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected(items)
    assert {row["self_account"] for row in plan["rows"]} == {CARD}


def test_newest_first_reads_the_same_rows():
    items = entries(20)[::-1]
    ledger, rows = plain_list(items)
    assert flows(plan_of(ledger.raw(rows))) == expected(items)


@pytest.mark.parametrize("ruled", [True, False])
def test_split_columns_with_carried_balances_and_subtotals(ruled):
    items = entries(20)
    plan = plan_of(document(split_book(items, ruled=ruled)))
    assert flows(plan) == expected(items, clock=False)
    # Carried balances and subtotals are no records of their own.
    assert plan["stats"]["reason_counts"] == {"preamble": 2, "transaction_valid": 20}


@pytest.mark.parametrize("same_line", [False, True])
def test_a_bilingual_heading(same_line):
    items = entries(16)
    second = ["Date", "Currency", "Transaction Amount", "Balance", "Transaction Type", "Counter Party"]
    names = ["记账日期", "货币", "交易金额", "联机余额", "交易摘要", "对手信息"]
    columns = [(name, 20 + index * 125, 135 + index * 125, "left") for index, name in enumerate(names)]
    titles = [f"{name} {other}" for name, other in zip(names, second)] if same_line else [f"{a}\n{b}" for a, b in zip(names, second)]
    ledger = Ledger(columns, titles=titles, per_page=9, head=[[(20, "户    名：测试甲"), (220, f"账号：{CARD}")]],
                    foot=lambda number, count: [[(380, f"{number}/{count}")]])
    rows = [[f"{time:%Y-%m-%d}", "CNY", money(change), money(balance), "快捷支付", f"测试乙 {OTHER}"] for time, change, balance in items]
    plan = plan_of(ledger.raw(rows))
    assert [item[:3] for item in flows(plan)] == [item[:3] for item in expected(items, clock=False)]
    assert plan["documents"][0]["columns"] == names


def test_a_direction_column_beside_one_amount():
    items = entries(15)
    columns = [("交易时间", 20, 110, "left"), ("借贷标志", 115, 160, "center"), ("交易金额", 165, 240, "right"),
               ("账户余额", 245, 320, "right"), ("摘要", 330, 420, "left"), ("对方账号", 430, 540, "left")]
    ledger = Ledger(columns, head=[[(20, f"账号：{CARD}"), (300, "币种：人民币")]])
    rows = [[f"{time:%Y-%m-%d %H:%M:%S}", "贷" if change > 0 else "借", money(abs(change)), money(balance), "往来", OTHER]
            for time, change, balance in items]
    assert flows(plan_of(ledger.raw(rows))) == expected(items)


def test_several_accounts_in_one_original():
    first, second = entries(11), entries(9, start=5_000_000)
    ledger, rows = plain_list(first)
    other, more = plain_list(second)
    other.head = lambda number, count: [[(320, "账户活期交易明细清单")], [(20, "户名：测试甲"), (200, f"账户：{ACCOUNT}"), (420, "币种：人民币")]]
    plan = plan_of(document(ledger.pages(rows) + other.pages(more)))
    assert flows(plan) == expected(first) + expected(second)
    assert [row["self_account"] for row in plan["rows"]] == [CARD] * 11 + [ACCOUNT] * 9
    assert len(plan["documents"]) == 2


def test_a_row_cut_by_the_page_end_is_one_row():
    items = entries(8)
    ledger, rows = signed_grid(items, valign="top")
    first, second = [list(row) for row in rows[:4]], rows[4:]
    # The fourth row's counterparty goes on at the top of the next page, under a repeated heading.
    first[3][10], rest = "测试戊科", "技有限公司"
    ledger.head = ledger.foot = []
    pages = ledger.pages(first) + ledger.pages([[None] * 10 + [rest, None, None]] + second)
    plan = plan_of(document(pages))
    assert [item[:3] for item in flows(plan)] == [item[:3] for item in expected(items)]
    assert "测试戊科技有限公司" in {row["payer_name"] for row in plan["rows"]} | {row["payee_name"] for row in plan["rows"]}


def test_rotation_watermark_and_double_struck_text_change_nothing():
    items = entries(10)
    ledger, rows = plain_list(items)
    upright = ledger.pages(rows)
    for page in upright:
        page.text(250, 400, "仅供参考", 40, matrix=(.7, .7, -.7, .7))
        page.ops += [op.replace(" Tm ", " Tm ") for op in page.ops if "Tj" in op][:20]
    assert flows(plan_of(document(upright))) == expected(items)
    for page in upright:
        page.rotate = 90
    assert flows(plan_of(document(upright))) == expected(items)


def test_radical_characters_read_as_the_characters_they_look_like():
    items = entries(6)
    ledger, rows = plain_list(items)
    ledger.titles = [title.replace("日", "⽇").replace("户", "⼾").replace("金", "⾦") for title in ledger.titles]
    assert flows(plan_of(ledger.raw(rows))) == expected(items)


def test_a_heading_on_two_lines_and_figures_placed_one_by_one():
    items = entries(12)
    ledger, rows = plain_list(items)
    ledger.titles = ["交易\n日期", "交易\n时间", "交易\n摘要", "交易\n金额", "本次\n余额", "对方\n户名", "对方\n账号", "日志号", "交易\n附言"]
    pages = ledger.pages(rows)
    for page in pages:
        placed, page.ops = page.ops, []
        for op in placed:
            head, _, text = op.partition(" Tm <")
            parts, text = head.split(), bytes.fromhex(text.removesuffix("> Tj ET")).decode("utf-16-be")
            x, size = float(parts[-2]), float(parts[2])
            for part in re.findall(r"[^\x00-\x7f]+|.", text):
                if part != " ":
                    page.text(x, page.size[1] - float(parts[-1]), part, size)
                x += width(part, size)
    assert flows(plan_of(document(pages))) == expected(items)


@pytest.mark.parametrize("ruled", [True, False])
def test_a_foreign_name_wrapped_in_the_first_row_is_no_second_heading(ruled):
    items = entries(9)
    ledger, rows = plain_list(items, ruled=ruled, valign="bottom", per_page=3)
    for row in rows:
        row[5] = "ABC TRADING C\nO LTD"
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected(items)
    names = {row["payee_name"] if row["payer_account"] == CARD else row["payer_name"] for row in plan["rows"]}
    assert {name.replace(" ", "") for name in names} == {"ABCTRADINGCOLTD"}


def test_many_pages_keep_every_row_and_its_place():
    items = entries(3000)
    ledger, rows = plain_list(items, per_page=25)
    table, = pdf_tables.read(ledger.raw(rows))["tables"]
    assert not table["holds"] and not table["doubts"]
    data = table["rows"][table["header"] + 1:]
    assert [row[4] for row in data] == [money(balance) for _time, _change, balance in items]


def test_a_reader_left_early_leaves_no_process_behind(monkeypatch):
    started = []
    popen = pdf_glyphs.subprocess.Popen
    monkeypatch.setattr(pdf_glyphs.subprocess, "Popen", lambda *args, **options: started.append(popen(*args, **options)) or started[-1])
    ledger, rows = plain_list(entries(400), per_page=10)
    pages = pdf_glyphs.pages(ledger.raw(rows))
    assert next(pages)["number"] == 1
    pages.close()
    assert started[0].returncode is not None


# What the page does not prove stays unresolved.

def test_a_time_cut_beside_another_column_is_never_completed_by_guess():
    items = entries(12)
    columns = [("交易时间", 20, 70, "left"), ("摘要", 70, 130, "left"), ("交易金额", 130, 200, "right"), ("账户余额", 200, 280, "right"),
               ("对方账号", 285, 390, "left")]
    ledger = Ledger(columns, valign="bottom", head=[[(20, f"账号：{CARD}"), (300, "币种：人民币")]])
    rows = [[f"{time:%Y-%m-%d %H}\n{time:%M:%S}", "往来", money(change, "+"), money(balance), OTHER] for time, change, balance in items]
    pages = ledger.pages(rows)
    assert set(flows(plan_of(document(pages)))) <= set(expected(items))

CROWDED = [("交易时间", 20, 100, "left"), ("摘要", 100, 160, "left"), ("交易金额", 160, 230, "right"), ("账户余额", 230, 300, "right"),
           ("对方账号", 300, 400, "left"), ("对方户名", 400, 480, "left")]


@pytest.mark.parametrize("ruled", [True, False])
@pytest.mark.parametrize("column, text", [(3, "{}ABC"), (1, "转账转账转账转账12"), (4, "ABC{}"), (0, "{} 9")])
def test_text_run_into_the_next_column_never_enters_wrong(ruled, column, text):
    items = entries(12)
    ledger = Ledger(CROWDED, ruled=ruled, head=[[(20, f"账号：{CARD}"), (300, "币种：人民币")]])
    rows = [[f"{time:%Y-%m-%d %H:%M:%S}", "往来", money(change, "+"), money(balance), OTHER, "测试乙"] for time, change, balance in items]
    rows[5][column] = text.format(rows[5][column])
    plan = plan_of(ledger.raw(rows))
    assert set(flows(plan)) <= set(expected(items))
    if plan["rows"]:
        assert flows(plan) in (expected(items), expected(items[:5] + items[6:]))


def broken(change_rows):
    items = entries(24)
    ledger, rows = signed_grid(items)
    change_rows(rows)
    return ledger.raw(rows)


def broken_at(plan):
    """What the import says of the rows at a break: the counted ones, then the waiting ones."""
    counted = [record["details"]["reason"] for record in plan["records"]
               if record["disposition"] == "accepted" and "相差" in record["details"].get("reason", "")]
    return counted, reasons(plan)


@pytest.mark.parametrize("change, spoiled, counted, waiting", [
    (lambda rows: rows.pop(7), 7, "第 1 页第 8 笔与上一笔的余额相差 17.73", None),
    (lambda rows: rows[9].__setitem__(8, "+9.99"), 9, "第 1 页第 10 笔与上一笔的余额相差", None),
    (lambda rows: rows[13].__setitem__(9, "1.00"), 13, "第 2 页第 2 笔与上一笔的余额相差", None),
    (lambda rows: rows.insert(5, list(rows[5])), None, None, "第 1 页第 7 笔与第 1 页第 6 笔的时间、金额和余额都相同"),
], ids=["row missing", "amount", "balance", "row twice"])
def test_a_break_of_the_balances_leaves_the_rows_on_either_side(change, spoiled, counted, waiting):
    plan = plan_of(broken(change))
    items = expected(entries(24))
    kept = [item for index, item in enumerate(items) if index != spoiled]
    assert [flow for flow in flows(plan) if flow in items] == kept
    assert len(plan["rows"]) == (23 if counted and "8 笔" in counted else 24)
    found = broken_at(plan)
    assert [len(part) for part in found] == [bool(counted), bool(waiting)]
    assert (counted or waiting) in (found[0] or found[1])[0]


@pytest.mark.parametrize("layout", ["grid", "list", "newest first", "split"])
def test_rows_a_listing_leaves_out_change_no_other_row(layout):
    items = entries(20)
    for gone in ({4}, {4, 5}, {3, 11}, {0}, {19}, {2, 8, 15}):
        left = [item for index, item in enumerate(items) if index not in gone]
        if layout == "split":
            raw = document(split_book(left))
        else:
            ledger, rows = (signed_grid if layout == "grid" else plain_list)(left[::-1] if layout == "newest first" else left)
            raw = ledger.raw(rows)
        plan = plan_of(raw)
        allowed = expected(left, clock=layout != "split")
        got = flows(plan)
        assert set(got) <= set(allowed) and len(set(got)) == len(got), gone
        # Only a row at a break may wait.
        assert len(got) >= len(left) - len(gone), (gone, reasons(plan))


def test_a_stretch_printed_again_counts_once():
    items = entries(16)
    ledger, rows = plain_list([*items[:9], *items[4:]])
    assert sorted(flows(plan_of(ledger.raw(rows)))) == sorted(expected(items))


def chained(changes, *, start=100_000, first=dt.datetime(2024, 1, 2, 9, 0, 5), hours=7):
    items, balance = [], start
    for index, change in enumerate(changes):
        balance += change
        items.append((first + dt.timedelta(hours=hours * index), change, balance))
    return items


def signed_book(items, *, extra=None, **options):
    columns = [("交易日期", 20, 110, "left"), ("交易金额", 130, 200, "right"), ("账户余额", 200, 280, "right"), ("对方账号", 285, 390, "left")]
    rows = [[f"{time:%Y-%m-%d %H:%M:%S}", money(change, "+"), "" if balance is None else money(balance), OTHER] for time, change, balance in items]
    if extra:
        columns.append((extra[0], 395, 520, "left"))
        rows = [[*row, value] for row, value in zip(rows, extra[1], strict=True)]
    return Ledger(columns, head=[[(20, f"账号：{CARD}"), (300, "币种：人民币")]], **options), rows


BREAKING = [5000, -3000, 1000, -2000, 7700, -900, 4400, -1250, 3300, -777]


@pytest.mark.parametrize("line", ["卡号：6222020200033334444", "账号 6222020200033334444", "美元账户", "储种：定期", "Account No. 6222020200033334444",
                                  "定期存款", "子户 002", "尾号 4444", "姓名：测试乙", "明细账户二",
                                  "副卡明细", "说明：以下为定期存款明细", "注：以下为附属卡交易", "备注：账户二明细", "提示：以下交易属于李四账户", "说明：另一账户明细", "定期存款测试银行", "结算户工商银行对账单", "编号：002", "结算户 起止日期：2024-02-01 至 2024-02-28", "开户网点：测试支行 账户 002", "期初余额：5,550.00"])
@pytest.mark.parametrize("blank", [0, 1])
def test_a_break_where_the_page_names_another_ledger_holds_the_original(line, blank):
    first, second = chained(BREAKING), chained(BREAKING, start=555_000, first=dt.datetime(2024, 2, 2, 9, 0, 5))
    pages = []
    for number, items in enumerate((first, second)):
        ledger, rows = signed_book(items, per_page=99)
        if number:
            ledger.head = [[(20, line)]]
            rows[0][2] = "" if blank else rows[0][2]
            ledger.repeat_heading = False
        pages += ledger.pages(rows)
    plan = plan_of(document(pages))
    # Two ledgers told apart are as good; counted as one with a row left out is not.
    assert not [reason for reason in broken_at(plan)[0] if "可能缺少流水" in reason]


@pytest.mark.parametrize("name, values", [("分账号", ("001", "002")), ("账户类型", ("活期", "定期")), ("备注", ("人民币", "美元"))])
def test_two_ledgers_told_apart_by_a_column_are_not_rows_left_out(name, values):
    first, second = chained(BREAKING), chained(BREAKING, start=555_000, first=dt.datetime(2024, 2, 2, 9, 0, 5))
    ledger, rows = signed_book(first + second, extra=(name, [values[0]] * 10 + [values[1]] * 10))
    assert not broken_at(plan_of(ledger.raw(rows)))[0]


def test_a_single_row_a_column_tells_apart_from_the_rest_waits():
    first, second = chained(BREAKING)[:1], chained(BREAKING, start=555_000, first=dt.datetime(2024, 2, 2, 9, 0, 5))
    ledger, rows = signed_book(first + second, extra=("分账号", ["001"] + ["002"] * 10))
    assert flows(plan_of(ledger.raw(rows))) == expected(second)


@pytest.mark.parametrize("name", ["起息日", "清算日期", "交易网点"])
def test_a_column_of_days_or_places_makes_no_second_ledger(name):
    items = chained(BREAKING * 2, hours=5)
    gone = next(index for index in range(5, 20) if items[index][0].date() != items[index + 1][0].date())  # the last row of a day
    left = [item for index, item in enumerate(items) if index != gone]
    values = [("0200" if index < gone else "0317") if name == "交易网点" else f"{item[0]:%Y-%m-%d}" for index, item in enumerate(left)]
    ledger, rows = signed_book(left, extra=(name, values))
    assert flows(plan_of(ledger.raw(rows))) == expected(left)


def test_a_break_stands_where_the_whole_table_has_it_not_its_own_account():
    pages = []
    for number, card in enumerate((CARD, "6222020200033334444")):
        for part, start in enumerate((100_000 * (number + 1), 555_000)):
            items = chained(BREAKING, start=start, first=dt.datetime(2024, 1 + 2 * part + number, 2, 9, 0, 5))
            ledger, rows = signed_book(items, extra=("储种", ["活期" if number == 0 else "定期"] * 10), per_page=99)
            pages.append((part, ledger, rows))
    body = []
    for part in (0, 1):
        groups = [(ledger, rows) for at, ledger, rows in pages if at == part]
        ledger = groups[0][0]
        if part:
            ledger.head, ledger.repeat_heading = [[(20, "户名：测试乙")]], False
        body += ledger.pages(groups[0][1] + groups[1][1])
    assert_whole_hold(document(body), "可能换了账户或币种")


def test_two_accounts_that_empty_alike_are_not_printed_twice():
    items = [(dt.datetime(2024, 1, 2 + index // 2), (-1) ** index * (5000 + index // 2 * 100), 0 if index % 2 else 5000 + index // 2 * 100) for index in range(12)]
    columns = [("交易日期", 20, 110, "left"), ("交易金额", 130, 200, "right"), ("账户余额", 200, 280, "right"), ("对方账号", 285, 390, "left"), ("账号", 395, 520, "left")]
    rows = [[f"{time:%Y-%m-%d}", money(change, "+"), money(balance), OTHER, card] for card in (CARD, "6222020200033334444") for time, change, balance in items]
    assert len(flows(plan_of(Ledger(columns, head=[[(20, "账户明细"), (300, "币种：人民币")]]).raw(rows)))) == 24


def test_a_red_amount_under_a_flag_never_counts_the_way_of_the_black_ones():
    # 借 -22.00 is 22.00 given back; -44.00 above it is not printed, so the balances read it as paid.
    items = chained([5000, -3000, 1000, -2000, 7700, -900, -4400, 2200, -1250, 3300, -777])
    ledger, rows = signed_book(items, extra=("借贷标志", ["借" if change < 0 or index == 7 else "贷" for index, (_time, change, _balance) in enumerate(items)]))
    for index, (row, (_time, change, _balance)) in enumerate(zip(rows, items)):
        row[1] = money(-change if index == 7 else abs(change))
    assert flows(plan_of(ledger.raw(rows))) == expected(items)
    assert flows(plan_of(ledger.raw(rows[:6] + rows[7:]))) == expected([item for index, item in enumerate(items) if index not in (6, 7)])


@pytest.mark.parametrize("line", ["2024-02-02 至 2024-02-28", "2 月份", "打印时间：2024-03-01 10:00:00", "校验码：A8842", "温馨提示：请妥善保管账户信息",
                                  "温馨提示：以下交易如有疑问请到开户网点核对", "说明：本对账单为账户明细",
                                  "测试银行股份有限公司北京分行", "测试银行个人账户交易明细", "流水号：202403010001"])
def test_a_line_new_on_a_page_that_names_no_ledger_leaves_the_rows_counted(line):
    items = chained(BREAKING * 2)
    pages = []
    for number, part in enumerate((items[:10], items[11:])):
        ledger, rows = signed_book(part, per_page=99)
        ledger.head = [[(20, line)]] if number else [[(20, "测试银行")], *ledger.head]
        pages += ledger.pages(rows)
    assert len(flows(plan_of(document(pages)))) == 19


def test_one_minus_among_plain_amounts_leaves_a_whole_ledger_counted():
    items = chained([5000, -3100, 1200, -7700, 900, -4400, 1250, 3300, -777, 2600, 1700, -3900, 820, -1111, 2020, -640, 555, -321, 888, 1234, -432, 600])
    ledger, rows = signed_book(items)
    for index, row in enumerate(rows):
        row[1] = row[1].lstrip("+" if index == 5 else "+-")
    assert flows(plan_of(ledger.raw(rows))) == expected(items)[1:]


@pytest.mark.parametrize("changes, gone, wrong", [
    ([-4000, -1000, 4000, -2000, -3500, -2600, -4100], {2}, {3}),
    ([-4000, -1000, 4000, -2000, -3500, 5200, -2600, -4100, -700], {2, 5}, {3, 6}),
])
@pytest.mark.parametrize("newest", [False, True])
def test_a_minus_never_counts_as_received_beside_minuses_paid(changes, gone, wrong, newest):
    items = chained(changes)
    left = [item for index, item in enumerate(items) if index not in gone]
    ledger, rows = signed_book(left[::-1] if newest else left)
    plan = plan_of(ledger.raw(rows))
    assert not {flow[0] for flow in flows(plan)} & {items[index][0] for index in wrong}
    assert set(flows(plan)) <= set(expected(items)) and len(flows(plan)) >= len(left) - len(wrong) - 1


def test_plain_amounts_beside_few_minuses_never_count_as_paid():
    items = chained([5000, 3000, -1000, 1500, -1800, 900, 2100, 4300, -6600, 3300, 1200, 800, 2500, 700])
    ledger, rows = signed_book([item for index, item in enumerate(items) if index not in (4, 8)])
    for row in rows:
        row[1] = row[1].lstrip("+")
    assert set(flows(plan_of(ledger.raw(rows)))) <= set(expected(items))


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("changes, minus", [
    # Purchases are written plainly and a refund with a minus: nothing says that the wages above them came in.
    ([800000, -3000, -1250, -9900, -4500, 1990, -700, -8800, -2300, -1500, -640], {5}),
    # A refund first and wages taken back later, both with a minus.
    ([5200, -3000, -1250, -9900, 300000, -4500, -880, -6000, -7700, -2600, 12000, -3140, -990], {0, 6}),
    # The one row that speaks against the signs is held itself.
    ([-50000, 3000, 1250, 50000, 9900, 4500, 8800], {3}),
])
def test_a_first_row_is_not_paid_because_rows_written_like_it_are(newest, changes, minus):
    items = chained(changes, start=1_000_000)
    ledger, rows = signed_book(items)
    for index, row in enumerate(rows):
        row[1] = ("-" if index in minus else "") + row[1].lstrip("+-")
    found = sorted(flows(plan_of(ledger.raw(rows[::-1] if newest else rows))))
    assert found == [item for item in expected(items)[1:] if item in found] and len(found) >= len(items) - 2


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("changes", [
    [800000, -3000, -1250, -9900, -4500, 1990, -700, -8800], [5000, -3000, 1000, -2000, 7700, -900, 4400, -1250],
    [800000, -3000, -1250, -9900, -4500, -700, -8800]])
def test_a_first_row_received_under_a_column_of_minuses_is_never_silent(newest, changes):
    items = chained(changes, start=1_000_000)
    ledger, rows = signed_book(items)
    for row in rows:
        row[1] = "-" + row[1].lstrip("+-")
    counted = [record for record in plan_of(ledger.raw(rows[::-1] if newest else rows))["records"] if record["disposition"] == "accepted"]
    assert "amount_sign_question" in counted[-1 if newest else 0]["details"]


@pytest.mark.parametrize("newest", [False, True])
def test_a_lone_plus_below_does_not_make_a_plain_first_payment_come_in(newest):
    items = chained([-50000, -3000, 1990, -1250, -9900, -4500, -8800, -700], start=1_000_000)
    ledger, rows = signed_book(items)
    for index, row in enumerate(rows):
        row[1] = ("+" if index == 2 else "") + row[1].lstrip("+-")
    found = flows(plan_of(ledger.raw(rows[::-1] if newest else rows)))
    assert all(item in expected(items)[1:] for item in found)


def test_a_written_plus_never_counts_as_paid():
    # +10.00 below a -20.00 that is not printed: the balances alone read it as 10.00 paid.
    items = chained([5000, -3000, -2000, 1000, -2000, 7700, -900, 4400, 600])
    ledger, rows = signed_book([item for index, item in enumerate(items) if index != 2])
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected([item for index, item in enumerate(items) if index not in (0, 2, 3)])
    [reason] = reasons(plan)  # The first row waits for its side by the ordinary rules.
    assert "第 3 笔" in reason and "相差 20.00" in reason


def test_a_row_printed_again_waits_with_its_balance_missing_too():
    items = chained(BREAKING)
    again = [(time, change, None if index == 4 else balance) for index, (time, change, balance) in enumerate(items)]
    ledger, rows = signed_book([*items[:7], *again[2:7], *items[7:]])
    assert sorted(flows(plan_of(ledger.raw(rows)))) == expected(items)


def test_a_stretch_printed_again_that_closes_on_itself_counts_once():
    items = chained([5000, -1000, 3000, -2000, 700, -900], hours=24)
    # -10, +30, -20 leave the balance where it was, so the second print closes as well.
    ledger, rows = signed_book([*items[:4], *items[1:4], *items[4:]])
    assert sorted(flows(plan_of(ledger.raw(rows)))) == expected(items)


def test_like_payments_of_one_day_are_not_a_second_print():
    items = chained([5000, 1000, -1000, 1000, -1000, 700], first=dt.datetime(2024, 1, 2), hours=0)
    ledger, rows = signed_book(items)
    assert len(flows(plan_of(ledger.raw(rows)))) == 6


def test_a_break_on_one_page_explains_no_subtotal_of_another():
    columns = [("交易日期", 20, 80, "left"), ("摘要", 130, 210, "left"), ("借方发生额", 210, 290, "right"),
               ("贷方发生额", 290, 370, "right"), ("余额", 370, 450, "right"), ("对方账号", 455, 560, "left")]

    def book(more):
        items, pages = chained(BREAKING, hours=24), []
        for number, part in enumerate((items[:5], items[5:])):
            paid, came = (sum(abs(change) for _time, change, _balance in part if (change > 0) == side) + (more if number else 0) for side in (False, True))
            rows = [[f"{time:%Y-%m-%d}", "往来", money(-change) if change < 0 else "", money(change) if change > 0 else "", money(balance), OTHER]
                    for time, change, balance in part if number or change != 1000]
            rows.append(["", "本页小计", money(paid), money(came), "", ""])
            pages += Ledger(columns, ruled=True, per_page=99, head=[[(20, f"账号：{ACCOUNT}"), (420, "币种：人民币")]]).pages(rows)
        return document(pages)

    assert len(flows(plan_of(book(0)))) == 9
    # 88.88 in and out on the second page, printed in its subtotal alone.
    assert_whole_hold(book(8888), "第 2 页的「本页小计")


def test_a_break_on_a_row_that_is_no_payment_is_told_beside_it():
    items = chained([5000, -3000, 0, -2000, 0, 7700, -900])
    kept = [item for index, item in enumerate(items) if index != 3]
    ledger, rows = signed_book(kept)
    plan = plan_of(ledger.raw(rows))
    counted = broken_at(plan)[0]
    waiting = [record["details"]["reason"] for record in plan["records"] if record["disposition"] == "unresolved"]
    # A zero beside a balance that moved is no row to pass over: it waits itself, and says so on its own line.
    assert len(flows(plan)) == 4 and not counted and len(waiting) == 1 and "第 1 页第 4 笔与上一笔的余额相差 20.00" in waiting[0]
    # One the bank calls failed is no payment: the break is told on the counted row beside it.
    ledger, rows = signed_book(kept, extra=("交易状态", ["成功", "成功", "成功", "失败", "成功", "成功"]))
    plan = plan_of(ledger.raw(rows))
    counted, waiting = broken_at(plan)
    assert len(flows(plan)) == 4 and not waiting and len(counted) == 1 and "第 1 页第 4 笔与上一笔的余额相差 20.00" in counted[0]


def test_a_side_only_the_balance_tells_waits_at_a_break():
    items = entries(12)
    # No sign and no flag: which way a row went shows in the balances alone.
    columns = [("交易时间", 20, 110, "left"), ("交易金额", 130, 200, "right"), ("账户余额", 200, 280, "right"), ("对方账号", 285, 390, "left")]
    ledger = Ledger(columns, head=[[(20, f"账号：{CARD}"), (300, "币种：人民币")]])
    rows = [[f"{time:%Y-%m-%d %H:%M:%S}", money(abs(change)), money(balance), OTHER] for time, change, balance in items]
    plan = plan_of(ledger.raw(rows[:5] + rows[6:]))
    assert set(flows(plan)) <= set(expected(items))


def test_balances_that_never_close_hold_the_original_and_name_the_first_break():
    ledger, rows = plain_list(entries(12))
    assert_whole_hold(ledger.raw(rows[::2]), "第 1 页第 2 笔的金额与相邻余额对不上，相差")


def test_a_side_the_balance_disproves_waits_alone():
    plan = plan_of(broken(lambda rows: rows[9].__setitem__(8, rows[9][8].translate(str.maketrans("+-", "-+")))))
    items = expected(entries(24))
    assert flows(plan) == items[:9] + items[10:]
    [reason] = reasons(plan)
    assert reason.startswith("第 1 页第 10 笔") and "相反" in reason


def test_a_missing_row_that_leaves_the_next_amount_with_the_other_sign_never_counts_that_row():
    items, balance = [], 100_000
    for index, change in enumerate([5_000, -3_000, 1_000, -2_000, 7_700, -900, 4_400, -1_250]):
        balance += change
        items.append((dt.datetime(2024, 1, 2 + index, 9), change, balance))
    # Without the 20.00 paid, the balance after +10.00 seems to have fallen by 10.00.
    moved = [*items[:2], (items[3][0], -2_000, items[2][2] - 3_000), (items[2][0].replace(day=6), 1_000, items[3][2]), *items[4:]]
    ledger, rows = plain_list(moved)
    plan = plan_of(ledger.raw([*rows[:2], *rows[3:]]))
    # The ordinary reading leaves the first row, whose sign one row contradicts, without a side.
    assert flows(plan) == expected([moved[1], *moved[4:]])
    [reason] = reasons(plan)
    assert "相反" in reason


def test_a_wrong_subtotal_holds_the_original():
    items = entries(12)
    pages = split_book(items)
    wrong = money(sum(-change for _t, change, _b in items[:8] if change < 0))
    for index, op in enumerate(pages[0].ops):
        if wrong.encode("utf-16-be").hex() in op:
            pages[0].ops[index] = op.replace(wrong.encode("utf-16-be").hex(), "1.23".encode("utf-16-be").hex())
    assert_whole_hold(document(pages), "本页小计")


def test_a_missing_page_holds_the_original():
    ledger, rows = plain_list(entries(40))
    pages = ledger.pages(rows)
    assert_whole_hold(document([pages[0], pages[2]]), "页")


def test_without_balance_or_totals_nothing_is_counted():
    items = entries(6)
    columns = [("交易日期", 20, 80, "left"), ("支出金额", 90, 160, "right"), ("收入金额", 170, 240, "right"), ("对方账号", 250, 350, "left")]
    rows = [[f"{time:%Y-%m-%d}", money(-change) if change < 0 else "", money(change) if change > 0 else "", OTHER]
            for time, change, _balance in items]
    ledger = Ledger(columns, head=[[(20, f"账号：{CARD}"), (200, "币种：人民币")]])
    plan = plan_of(ledger.raw(rows))
    assert not plan["rows"] and all("没有可核对" in reason for reason in reasons(plan))
    out, came = sum(-change for _t, change, _b in items if change < 0), sum(change for _t, change, _b in items if change > 0)
    plan = plan_of(ledger.raw([*rows, ["合计", money(out), money(came), ""]]))
    assert [item[:2] for item in flows(plan)] == [item[:2] for item in expected(items, clock=False)]
    assert_whole_hold(ledger.raw([*rows, ["合计", money(out + 1), money(came), ""]]), "合计")


def test_one_row_alone_does_not_hold_the_other_accounts():
    first, second = entries(11), entries(1, start=5_000_000)
    ledger, rows = plain_list(first)
    other, more = plain_list(second)
    other.head = lambda number, count: [[(20, "户名：测试甲"), (200, f"账户：{ACCOUNT}"), (420, "币种：人民币")]]
    plan = plan_of(document(ledger.pages(rows) + other.pages(more)))
    assert flows(plan) == expected(first)
    assert plan["stats"]["unresolved"] == 1


def test_money_under_the_table_that_is_no_total_waits_beside_the_rows():
    ledger, rows = plain_list(entries(6))
    ledger.foot = [[(20, "调整"), (180, "88.00")]]
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected(entries(6))
    assert plan["stats"]["unresolved"] == 1


@pytest.mark.parametrize("spoil, words", [
    (lambda pages: pages.insert(1, Page().image()), "图片"),
    (lambda pages: setattr(pages[0], "field", "100.00"), "表单"),
])
def test_content_outside_the_text_holds_the_original(spoil, words):
    ledger, rows = plain_list(entries(6))
    pages = ledger.pages(rows)
    spoil(pages)
    assert_whole_hold(document(pages), words)


def test_a_remark_never_changes_money_or_unit():
    items = entries(8)
    ledger, rows = plain_list(items)
    for row in rows:
        row[8] = "金额 9,999.99 万元"
    assert flows(plan_of(ledger.raw(rows))) == expected(items)


@pytest.mark.parametrize("raw, message", [
    (lambda ledger, rows: document([Page().image(), Page().image()]), pdf_tables.NO_TEXT),
    (lambda ledger, rows: ledger.raw(rows, encrypt=True), pdf_glyphs.PASSWORD),
    (lambda ledger, rows: ledger.raw(rows)[:900], pdf_glyphs.DAMAGED),
    (lambda ledger, rows: ledger.raw(rows, to_unicode=False), pdf_tables.NO_CODES),
    (lambda ledger, rows: document([Page().text(50, 50, "关于开户事项的说明")]), pdf_tables.NO_TABLE),
], ids=["scan", "password", "cut off", "no codes", "no table"])
def test_an_original_without_a_readable_ledger_is_refused(raw, message):
    ledger, rows = plain_list(entries(4))
    with pytest.raises(Exception) as caught:
        plan_of(raw(ledger, rows))
    assert message in str(getattr(caught.value, "message", caught.value))


def test_amounts_keep_every_cent():
    items = [(dt.datetime(2024, 1, 2, 9), 1, 10**12 + 1), (dt.datetime(2024, 1, 3, 9), 987_654_321_099, 10**12 + 987_654_321_100),
             (dt.datetime(2024, 1, 4, 9), -7, 10**12 + 987_654_321_093), (dt.datetime(2024, 1, 5, 9), -99, 10**12 + 987_654_320_994)]
    ledger, rows = plain_list(items)
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected(items)
    assert sum(row["amount"] for row in plan["rows"]) == Decimal("9876543212.06")


# Whatever is left out of the rows must show: a page, a line or a change of ledger never goes unnoticed.

SIDES = [("交易日期", 20, 80, "left"), ("支出金额", 90, 160, "right"), ("收入金额", 170, 240, "right"), ("对方账号", 250, 350, "left")]


def sides_with_total(items):
    rows = [[f"{time:%Y-%m-%d}", money(-change) if change < 0 else "", money(change) if change > 0 else "", OTHER] for time, change, _b in items]
    out, came = sum(-change for _t, change, _b in items if change < 0), sum(change for _t, change, _b in items if change > 0)
    return [*rows, ["合计", money(out), money(came), ""]]


def test_two_accounts_on_one_page_stay_apart():
    items = entries(9)
    ledger = Ledger(SIDES, head=[[(20, f"账号：{CARD}"), (200, "币种：人民币")]])
    page, = ledger.pages(sides_with_total(items[:5]))
    page.text(20, 260, f"账号：{ACCOUNT}", 8).text(200, 260, "币种：人民币", 8)
    y = ledger._row(page, 273, ledger.titles)
    for row in sides_with_total(items[5:]):
        y = ledger._row(page, y, row)
    plan = plan_of(document([page]))
    assert [item[:2] for item in flows(plan)] == [item[:2] for item in expected(items, clock=False)]
    assert [row["self_account"] for row in plan["rows"]] == [CARD] * 5 + [ACCOUNT] * 4


@pytest.mark.parametrize("label", ["Account No.: ", "客户账号 ", "一卡通："])
def test_another_account_over_a_repeated_heading_is_another_ledger(label):
    items = entries(10)
    ledger, rows = plain_list(items)
    other, more = plain_list(items)
    other.head = [[(20, "户名：测试甲"), (200, f"{label}{ACCOUNT}")]]
    plan = plan_of(document(ledger.pages(rows[:5]) + other.pages(more[5:])))
    assert {row["self_account"] for row in plan["rows"][:5]} == {CARD}
    assert not [row for row in plan["rows"] if row["self_account"] == CARD and row["trade_time"] >= items[5][0]]


def test_a_second_currency_on_one_page_is_not_read_in_the_first():
    items = entries(6)
    ledger, rows = plain_list(items)
    ledger.foot = []
    page, = ledger.pages(rows[:3])
    page.text(20, 300, f"账户：{CARD}", 8).text(420, 300, "币种：美元", 8)
    y = ledger._row(page, 313, ledger.titles)
    for row in rows[3:]:
        y = ledger._row(page, y, row)
    plan = plan_of(document([page]))
    assert not [row for row in plan["rows"] if row["trade_time"] >= items[3][0] and row.get("currency") == "CNY"]


@pytest.mark.parametrize("number", ["6222 0202 0001 1112 222", "6222-0202-0001-1112-222", "6222  0202  0001  1112  222"])
def test_an_account_printed_in_groups_is_one_number(number):
    items = entries(6)
    ledger, rows = plain_list(items)
    ledger.head = [[(20, "户名：测试甲"), (200, f"账号：{number}"), (420, "币种：人民币")]]
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected(items) and {row["self_account"] for row in plan["rows"]} == {CARD}


@pytest.mark.parametrize("statement, right, own", [
    ("账号：6222 0202 0001 1112", "1", "6222020200011112"), ("账号：622202 0200011112222", "第1页", CARD),
    ("账号：622202 0200 0111 12222", "2024-01-01 至 2024-12-31", CARD), ("账号：62220202 00011112222", "1", CARD),
    ("账号：6222 0202 0001 1112 2024-01-01 至 2024-12-31", "", "6222020200011112"), ("账号：6222 0202 0001 1112 3 笔", "", "6222020200011112"),
    ("账号：622202-0200011112222", "", CARD), (f"账号：{CARD} 1/1", "起止日期：2024-01-01 至 2024-12-31", CARD), ("客户号：123456789 账号：NRA0200011119999", "", "NRA0200011119999"),
    ("账号：11-014901040012345", "", "11-014901040012345")])
def test_the_stated_account_is_the_whole_number_and_nothing_beside_it(statement, right, own):
    items = entries(6)
    ledger, rows = plain_list(items)
    ledger.head = [[(20, "户名：测试甲"), (100, statement), (420, right)]]
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected(items) and {row["self_account"] for row in plan["rows"]} == {own}


def assert_open_currency(plan, count):
    """As a sheet that names a foreign currency outside its columns: every row counts in no currency and it is asked (F91)."""
    assert [row["currency"] for row in plan["rows"]] == [""] * count
    assert any(table_amount_sign.QUESTION in record["details"] for record in plan["records"])


@pytest.mark.parametrize("closing", [["期末余额：1,000.00"], ["总笔数：4"], ["期初余额：1,000.00", "期末余额：1,000.00"], ["本页小计 4 笔"]])
@pytest.mark.parametrize("own, currency", [(CARD, "美元"), ("NRA0200011118888", "人民币")])
def test_a_second_ledger_begins_at_its_own_statement(closing, own, currency):
    items = entries(9)
    ledger = Ledger(SIDES, head=[[(20, f"账号：{CARD}"), (250, "币种：人民币")]])
    page, = ledger.pages(sides_with_total(items[:5]))
    y = 24 + 26 + 7 * 14 + 20
    for line in [f"账号：{own} 币种：{currency}", *closing]:
        page.text(20, y, line, 8)
        y += 12
    y = ledger._row(page, y + 1, ledger.titles)
    for row in sides_with_total(items[5:]):
        y = ledger._row(page, y, row)
    plan = plan_of(document([page]))
    if currency != "人民币":
        assert_open_currency(plan, len(items))
        return
    assert [row["self_account"] for row in plan["rows"] if row["self_account"] != CARD] == [own] * 4
    assert len([row for row in plan["rows"] if row["self_account"] == CARD]) <= 5


def test_an_account_whose_end_is_unclear_holds_the_original():
    ledger, rows = plain_list(entries(6))
    ledger.head = [[(100, "账号：6222 0202 0001 1112 0001"), (420, "币种：人民币")]]
    assert_whole_hold(ledger.raw(rows), "账号分组不清")


@pytest.mark.parametrize("statement", ["币　种：美元", "Curr: USD", "Cur.: USD", "币 种：USD", f"账号：{CARD} 美元", "美元活期明细"])
def test_a_foreign_ledger_is_never_counted_in_yuan(statement):
    items = entries(6)
    ledger, rows = plain_list(items)
    ledger.head = [[(20, "户名：测试甲"), (100, f"账号：{CARD}")], [(20, statement)]]
    assert_open_currency(plan_of(ledger.raw(rows)), len(items))


@pytest.mark.parametrize("remark", ["往来", "备注：货款"])
def test_the_first_of_two_ledgers_keeps_its_rows_wherever_the_date_stands(remark):
    """Whole amounts, the date behind a remark and a voucher number."""
    items = [(time, change * 100) for time, change, _b in entries(9)]
    columns = [("摘要", 20, 80, "left"), ("凭证号", 85, 130, "left"), ("交易日期", 135, 195, "left"), ("支出金额", 200, 270, "right"),
               ("收入金额", 275, 345, "right"), ("对方账号", 350, 450, "left")]

    def block(some):
        whole = lambda cents: str(cents // 100)
        rows = [[remark, f"{index:04d}", f"{time:%Y-%m-%d}", whole(-change) if change < 0 else "", whole(change) if change > 0 else "", OTHER]
                for index, (time, change) in enumerate(some, 1)]
        return [*rows, ["合计", "", "", whole(sum(-change for _t, change in some if change < 0)), whole(sum(change for _t, change in some if change > 0)), ""]]

    ledger = Ledger(columns, head=[[(20, f"账号：{CARD}"), (200, "币种：人民币")]])
    page, = ledger.pages(block(items[:5]))
    page.text(20, 180, f"账号：{ACCOUNT}", 8).text(200, 180, "币种：人民币", 8)
    y = ledger._row(page, 193, ledger.titles)
    for row in block(items[5:]):
        y = ledger._row(page, y, row)
    plan = plan_of(document([page]))
    assert [item[:2] for item in flows(plan)] == [(time.replace(hour=0, minute=0, second=0), change) for time, change in items]
    assert [row["self_account"] for row in plan["rows"]] == [CARD] * 5 + [ACCOUNT] * 4


def test_a_printing_number_that_changes_by_page_starts_no_ledger():
    items = entries(20)
    ledger, rows = plain_list(items, per_page=10)
    ledger.head = lambda number, count: [[(20, f"查询流水号：20240401100000{number:04d}"), (300, f"账号：{CARD}" if number == 1 else "明细")]]
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected(items) and len(plan["documents"]) == 1


def without(page, texts):
    marks = [f"<{text.encode('utf-16-be').hex()}>" for text in texts]
    page.ops = [op for op in page.ops if not any(mark in op for mark in marks)]


def test_rows_before_the_first_heading_hold_the_original():
    ledger, rows = plain_list(entries(30), per_page=10)
    pages = ledger.pages(rows)
    without(pages[0], ledger.titles)
    assert_whole_hold(document(pages), "没有读进表格")


@pytest.mark.parametrize("remark, unit", [("备注：货款", 1), ("往来", 100), ("备注：货款", 100)])
def test_no_row_above_the_first_heading_goes_aside_as_a_statement(remark, unit):
    """Rows with a label in their remark, and rows in whole units, are rows too."""
    items = [(time, change * unit, balance) for time, change, balance in entries(12)]
    cells = [[f"{time:%Y-%m-%d}", money(-change) if change < 0 else "", money(change) if change > 0 else "", remark] for time, change, _b in items]
    if unit == 100:
        cells = [[cell.replace(",", "").removesuffix(".00") for cell in row] for row in cells]
    ledger = Ledger([*SIDES[:3], ("摘要", 250, 350, "left")], head=[[(20, f"账号：{CARD}"), (200, "币种：人民币")]], per_page=4)
    out, came = sum(-change for _t, change, _b in items[4:] if change < 0), sum(change for _t, change, _b in items[4:] if change > 0)
    pages = ledger.pages([*cells, ["合计", money(out), money(came), ""]])
    without(pages[0], ledger.titles)
    assert_whole_hold(document(pages), "没有读进表格")


@pytest.mark.parametrize("valign", ["top", "middle", "bottom"])
def test_rows_on_several_lines_above_the_first_heading_hold_the_original(valign):
    items = entries(12)
    columns = [("交易时间", 20, 80, "left"), ("摘要", 85, 150, "left"), ("交易金额", 155, 230, "right"), ("账户余额", 235, 310, "right"),
               ("对方账号", 320, 390, "left")]
    rows = [[f"{time:%Y-%m-%d}\n{time:%H:%M:%S}", "财付通:转账", money(change, "+"), money(balance), f"{OTHER[:12]}\n{OTHER[12:]}"]
            for time, change, balance in items]
    ledger = Ledger(columns, head=[[(20, f"账号：{CARD}"), (200, "币种：人民币")]], per_page=2, valign=valign)
    pages = ledger.pages(rows)
    without(pages[0], ledger.titles)
    assert_whole_hold(document(pages), "没有读进表格")


@pytest.mark.parametrize("strips", [3, 10])
def test_a_scanned_page_cut_into_strips_holds_the_original(strips):
    ledger, rows = plain_list(entries(30), per_page=10)
    pages = ledger.pages(rows)
    pages[2] = Page().text(600, 590, "3", 8)
    for index in range(strips):
        pages[2].image(0, index * 570 / strips, 842, (index + 1) * 570 / strips)
    assert_whole_hold(document(pages), "第 3 页主要是图片")


def test_the_paper_of_every_page_is_no_scan():
    ledger, rows = plain_list(entries(30), per_page=10)
    pages = ledger.pages(rows)
    for page in pages:
        for index in range(8):
            page.image(0, index * 595 / 8, 842, (index + 1) * 595 / 8)
    assert flows(plan_of(document(pages))) == expected(entries(30))


def test_a_picture_below_the_rows_holds_the_original():
    ledger, rows = plain_list(entries(8))
    page, = ledger.pages(rows)
    page.image(0, 300, 842, 590)
    assert_whole_hold(document([page]), "第 1 页主要是图片")


def test_a_scanned_page_with_a_printed_page_number_holds_the_original():
    ledger, rows = plain_list(entries(30), per_page=10)
    pages = ledger.pages(rows)
    pages[2] = Page().image().text(600, 570, "第3页，共3页", 8)
    assert_whole_hold(document(pages), "第 3 页主要是图片")


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("remark, channel", [("本月结息", "柜员"), ("累计付息", "经办柜面"), ("小计利息", "柜员"), ("合计付款", "网上银行"), ("打印费", "柜员"),
                                             ("本月收入", "柜员"), ("累计收入", "柜员"), ("本日支出", "柜员"), ("合计", "柜员")])
def test_a_remark_never_takes_a_row_away(remark, channel, first):
    items = entries(8)
    columns = [("摘要", 50, 120, "left"), ("交易日期", 125, 190, "left"), ("交易金额", 195, 270, "right"), ("账户余额", 275, 350, "right"),
               ("对方账号", 360, 460, "left"), ("渠道", 470, 540, "left")]
    rows = [["往来", f"{time:%Y-%m-%d}", money(change, "+"), money(balance), OTHER, "网上银行"] for time, change, balance in items]
    rows[0 if first else -1][0], rows[0 if first else -1][5] = remark, channel
    ledger = Ledger(columns, head=[[(20, f"账号：{CARD}"), (200, "币种：人民币")]])
    assert flows(plan_of(ledger.raw(rows))) == expected(items, clock=False)


@pytest.mark.parametrize("words", ["{0}合计：{1} {2}合计：{3}", "总{0}：{1} 总{2}：{3}"])
@pytest.mark.parametrize("sides", [("支出", "收入"), ("借方", "贷方")])
def test_a_total_under_any_usual_name_settles_a_ledger_without_balances(words, sides):
    items = entries(8)
    *rows, total = sides_with_total(items)
    ledger = Ledger(SIDES, head=[[(20, f"账号：{CARD}"), (200, "币种：人民币")]])
    line = words.format(sides[0], total[1], sides[1], total[2])
    plan = plan_of(ledger.raw([*rows, ("line", [(20, line)])]))
    assert [item[:2] for item in flows(plan)] == [item[:2] for item in expected(items, clock=False)]
    assert_whole_hold(ledger.raw([*rows[1:], ("line", [(20, line)])]), "不相等")


@pytest.mark.parametrize("name", ["借贷合计", "交易合计", "金额合计", "全部合计", "本期合计", "合计人民币"])
def test_a_total_row_under_any_usual_name_is_no_row(name):
    items = entries(8)
    *rows, total = sides_with_total(items)
    ledger = Ledger(SIDES, head=[[(20, f"账号：{CARD}"), (200, "币种：人民币")]])
    plan = plan_of(ledger.raw([*rows, [name, *total[1:]]]))
    assert [item[:2] for item in flows(plan)] == [item[:2] for item in expected(items, clock=False)]


def test_a_printing_time_under_the_table_is_no_row():
    items = entries(8)
    ledger, rows = plain_list(items)
    for foot in ("2024-03-31 10:00:00 打印", "2024-12-31 10:00:00 柜员 00123", "起止日期 2024-01-01 至 2024-12-31 共 8 笔"):
        ledger.foot = [[(20, foot)]]
        assert flows(plan_of(ledger.raw(rows))) == expected(items), foot


def test_ledger_text_that_is_not_read_holds_the_original():
    items = entries(12)
    ledger, rows = plain_list(items)
    raw = ledger.raw(rows)
    cropped = raw.replace(b"/MediaBox[0 0 842 595]", b"/MediaBox[0 0 842 595]/CropBox[0 420 842 595]")
    assert cropped != raw
    assert_whole_hold(cropped, "没有读入")
    page, = ledger.pages(rows)
    page.text(700, 560, f"{items[0][0]:%Y-%m-%d} 转存 12.34 1,000.00", 8, matrix=(0, 1, -1, 0))
    assert_whole_hold(document([page]), "没有读入")
    # Rows cut apart by the page's edge, and rows that lean by a degree.
    page, = ledger.pages(rows[:9])
    for index, (time, change, balance) in enumerate(items[9:]):
        for x, text in ((900, f"{time:%Y-%m-%d}"), (960, money(change, "+")), (1020, money(balance))):
            page.text(x, 300 + 14 * index, text, 8)
    assert_whole_hold(document([page]), "没有读入")
    for lean in (0.014, 0.05):
        page, = ledger.pages(rows[:9])
        for index, row in enumerate(rows[9:]):
            for column, cell in zip(ledger.columns, row):
                page.text(column[1] + 2, 330 + 14 * index, cell.replace("\n", ""), 8, matrix=(1, lean, -lean, 1))
        assert_whole_hold(document([page]), "没有读入")
    # Whole amounts say no less.
    page, = ledger.pages(rows)
    page.text(20, 560, f"{items[0][0]:%Y-%m-%d} 转存 1234 100000", 8, mode=3)
    assert_whole_hold(document([page]), "没有读入")
    # A margin note or a watermark that states no row does not.
    page, = ledger.pages(rows)
    page.text(830, 560, "本回单 1 式 2 份，仅供核对", 8, matrix=(0, 1, -1, 0))
    assert flows(plan_of(document([page]))) == expected(items)


def away(op, how):
    """One printed string made invisible, set at another angle or put beside the page."""
    if how == "invisible":
        return op.replace(" 0 Tr ", " 3 Tr ")
    parts = op.split()
    at = parts.index("Tm")
    if how == "beside":
        parts[at - 2] = str(float(parts[at - 2]) + 900)
    else:
        lean, x, y = {"leaning": 0.02, "sideways": math.pi / 2}[how], float(parts[at - 2]), float(parts[at - 1])
        cos, sin = math.cos(lean), math.sin(lean)
        place = (x, y) if how == "leaning" else (800 - y, x)
        parts[at - 6:at] = [f"{value:.5f}" for value in (cos, sin, -sin, cos, *place)]
    return " ".join(parts)


@pytest.mark.parametrize("how", ["invisible", "beside", "leaning", "sideways"])
@pytest.mark.parametrize("valign", ["top", "middle", "bottom"])
@pytest.mark.parametrize("columnwise", [False, True])
def test_rows_on_several_lines_that_are_not_read_hold_the_original(how, valign, columnwise):
    items = entries(10)
    ledger, rows = signed_grid(items, ruled=False, valign=valign, per_page=30)
    whole, = ledger.pages(rows)
    kept, = ledger.pages(rows[:7])
    count = len(kept.ops) - len(ledger.foot(1, 1))
    tail = [away(op, how) for op in whole.ops[count:]]
    if columnwise:
        tail.sort(key=lambda op: float(op.split()[op.split().index("Tm") - 2]))
    whole.ops[count:] = tail
    assert_whole_hold(document([whole]), "没有读入")


def test_a_watermark_with_a_date_on_every_page_is_no_row():
    items = entries(30)
    ledger, rows = plain_list(items, per_page=10)
    pages = ledger.pages(rows)
    for page in pages:
        page.text(200, 500, "张三 8812 2024-12-31", 20, matrix=(0.8, 0.6, -0.6, 0.8))
    assert flows(plan_of(document(pages))) == expected(items)


@pytest.mark.parametrize("names, values", [
    (["期初余额", "本期支出", "本期收入", "期末余额"], ["1,000.00", "", "", ""]),
    (["支出笔数", "支出金额", "收入笔数", "收入金额"], ["", "", "", ""])])
def test_a_box_of_sums_above_the_table_is_no_row(names, values):
    items = entries(12)
    out, came = [change for _t, change, _b in items if change < 0], [change for _t, change, _b in items if change > 0]
    if names[0] == "期初余额":
        values = ["1,000.00", money(-sum(out)), money(sum(came)), money(items[-1][2])]
    else:
        values = [str(len(out)), money(-sum(out)), str(len(came)), money(sum(came))]
    ledger, rows = plain_list(items)
    ledger.head = [*ledger.head(1, 1), [(60 + 120 * index, name) for index, name in enumerate(names)],
                   [(60 + 120 * index, value) for index, value in enumerate(values)]]
    assert flows(plan_of(ledger.raw(rows))) == expected(items)


@pytest.mark.parametrize("line", [
    [(22, "起止日期："), (90, "2024-01-01 至 2024-12-31"), (290, "余额："), (360, "1,000.00")],
    [(22, "打印日期："), (90, "2024-12-31"), (290, "笔数："), (380, "12")],
    [(22, "开户日期 2010-05-06"), (360, "客户号 12345678")]])
def test_a_statement_with_its_values_apart_is_no_row(line):
    items = entries(12)
    ledger, rows = signed_grid(items)
    ledger.head = [[(20, f"卡号 {CARD}"), (300, "户名：测试甲")], line]
    assert flows(plan_of(ledger.raw(rows))) == expected(items)


def test_rows_after_the_last_balance_are_not_proved_by_it():
    items = entries(12)
    ledger, rows = plain_list(items)
    rows[-1][3], rows[-1][4], rows[-2][4] = "+7,777.77", "", ""
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected(items[:10]) and len(reasons(plan)) == 2


@pytest.mark.parametrize("foot", ["第{}页，共{}页", "{}/{}", "Page {} of {}", "共{1}页 第{0}页", "第{}/{}页", "页码：{}/{}", "页次 {}/{}",
                                  "总页数：{1} 当前页：{0}", "Page: {}/{}", "{}/{}页", "{} of {}",
                                  "第{}頁/共{}頁", "页数：{}/{}", "当前页/总页数：{}/{}", "Page {} / Total {}", "第{}张/共{}张", "本页余额 1,000.00  第{}页/共{}页", "打印日期:2024-12-31 {}/{}"])
def test_fewer_pages_than_the_original_names_hold_it(foot):
    ledger, rows = plain_list(entries(30), per_page=10)
    ledger.foot = lambda number, count: [[(600, foot.format(number, count))]]
    pages = ledger.pages(rows)
    assert flows(plan_of(document(pages))) == expected(entries(30))
    assert_whole_hold(document(pages[:2]), "写明共 3 页")


def test_a_page_total_said_once_counts_for_the_rest():
    ledger, rows = plain_list(entries(30), per_page=10)
    ledger.foot = lambda number, count: [[(600, "第1页 共3页" if number == 1 else f"第{number}页")]]
    assert_whole_hold(document(ledger.pages(rows)[:2]), "写明共 3 页")


WITHOUT_FONTS = """
import ctypes, sys
sys.path.insert(0, sys.argv.pop(1))
import pypdfium2, pypdfium2.raw as api
api.FPDF_DestroyLibrary()
nowhere = ctypes.create_string_buffer(sys.argv.pop(1).encode())
paths = (ctypes.POINTER(ctypes.c_char) * 2)(ctypes.cast(nowhere, ctypes.POINTER(ctypes.c_char)), None)
api.FPDF_InitLibraryWithConfig(api.FPDF_LIBRARY_CONFIG(version=2, m_pUserFontPaths=paths, m_pIsolate=None, m_v8EmbedderSlot=0))
from app import pdf_glyphs
pdf_glyphs.main()
"""


def test_the_fonts_of_the_machine_do_not_change_the_reading(monkeypatch, tmp_path):
    items = entries(12)
    ledger, rows = plain_list(items)
    raw = ledger.raw(rows)
    here = list(pdf_glyphs.pages(raw))
    monkeypatch.setattr(pdf_glyphs, "_command", lambda: [sys.executable, "-I", "-c", WITHOUT_FONTS, str(paths.ROOT), str(tmp_path)])
    assert list(pdf_glyphs.pages(raw)) == here
    # A lone Chinese character is lost there: the reading must say so.
    page, = ledger.pages(rows)
    alone = Page().text(700, 500, "贷").ops[0].replace("0020>", ">")
    page.ops.append(alone)
    assert_whole_hold(document([page]), "缺少中文字体")


def test_a_cancelled_reading_stops_at_once():
    ledger, rows = plain_list(entries(3000), per_page=5)
    event, started = threading.Event(), time.monotonic()
    with pdf_glyphs.cancellable(event), pytest.raises(pdf_glyphs.PdfReadError, match=pdf_glyphs.CANCELLED):
        for page in pdf_glyphs.pages(ledger.raw(rows)):
            event.set()
    assert page["number"] == 1 and time.monotonic() - started < 60


def test_a_web_table_that_mentions_a_pdf_is_still_a_web_table():
    assert pdf_tables.is_pdf(b"\xef\xbb\xbf%PDF-1.7") and not pdf_tables.is_pdf(b"<html><title>%PDF-1.4</title>")


@pytest.mark.parametrize("heading", ["every", "first"])
@pytest.mark.parametrize("at", [40, 380, 560])
@pytest.mark.parametrize("names", [("支出合计", "收入合计"), ("总支出(元)", "总收入(元)")])
def test_a_box_of_sums_on_every_page_joins_no_row(heading, at, names):
    items = entries(36)
    ledger, rows = plain_list(items, per_page=12, heading=heading)
    above = ledger.head

    def head(number, count):
        changes = [change for _t, change, _b in items[12 * (number - 1):12 * number]]
        sums = money(-sum(change for change in changes if change < 0)), money(sum(change for change in changes if change > 0))
        return above(number, count) + [[(at + 100 * index, text) for index, text in enumerate(line)] for line in (names, sums)]

    ledger.head = head
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected(items)
    assert {row[side] for row in plan["rows"] for side in ("payer_name", "payee_name")} == {"测试甲", "测试乙", "测试丁贸易有限公司"}
    assert {row["summary"] for row in plan["rows"]} == {row["summary"] for row in plan_of(plain_list(items)[0].raw(rows))["rows"]}


def test_a_hidden_row_beside_a_repeated_watermark_is_missed_on_no_page():
    items = entries(30)
    ledger, rows = plain_list(items, per_page=10)
    for lost in range(3):
        pages = ledger.pages(rows)
        for number, page in enumerate(pages):
            page.text(200, 500, "张三 8812 2024-12-31", 20, matrix=(0.8, 0.6, -0.6, 0.8))
            if number == lost:
                page.text(900, 300, "20240105 100000").text(1000, 300, "消费 12.34 987.66")
        assert_whole_hold(document(pages), "没有读入")


@pytest.mark.parametrize("every", [True, False])
@pytest.mark.parametrize("lines", [
    [["币种", "期初余额", "借方发生额", "贷方发生额", "期末余额"], ["人民币", "{first}", "{out}", "{came}", "{last}"]],
    [["账号", "币种", "支出笔数", "支出金额"], [CARD, "人民币", "4", "CNY {out}"]],
    [["起止日期", "支出合计", "收入合计"], ["2024-01-01", "￥ {out}", "￥ {came}"]],
    [["项目", "支出", "收入"], ["笔数", "4", "8"], ["金额", "{out}", "{came}"]],
    [["", "笔数", "金额"], ["支出", "4", "{out}"], ["收入", "8", "{came}"]],
    [["支出合计", "收入合计"], ["(元)", "(元)"], ["{out}", "{came}"]],
    [["支出合计", "收入合计"], ["Withdrawals", "Deposits"], ["{out}", "{came}"]]])
def test_a_box_that_also_tells_whose_sums_they_are(every, lines):
    items = entries(36)
    ledger, rows = plain_list(items, per_page=12)
    above = ledger.head

    def head(number, count):
        chunk = items[12 * (number - 1):12 * number]
        sums = {"first": money(chunk[0][2] - chunk[0][1]), "last": money(chunk[-1][2]),
                "out": money(-sum(change for _t, change, _b in chunk if change < 0)),
                "came": money(sum(change for _t, change, _b in chunk if change > 0))}
        box = [[(300 + 90 * index, text.format(**sums)) for index, text in enumerate(line) if text] for line in lines]
        return above(number, count) + (box if every or number == 1 else [])

    ledger.head = head
    plan = plan_of(ledger.raw(rows))
    assert flows(plan) == expected(items)
    assert {row[side] for row in plan["rows"] for side in ("payer_name", "payee_name")} == {"测试甲", "测试乙", "测试丁贸易有限公司"}


def test_a_lone_row_under_an_unknown_date_name_is_no_box():
    items = entries(11)
    columns = [("凭证日期", 20, 90, "left"), ("支出", 100, 170, "right"), ("收入", 180, 250, "right"), ("余额", 260, 330, "right")]
    rows = [[f"{time:%Y-%m-%d}", money(-change) if change < 0 else "", money(change) if change > 0 else "", money(balance)]
            for time, change, balance in items]
    head = [[(20, f"账号：{CARD}"), (300, "币种：人民币")]]
    known = Ledger([("交易日期", *columns[0][1:]), *columns[1:]], head=head)
    assert_whole_hold(document(Ledger(columns, head=head).pages(rows[:1]) + known.pages(rows[1:])), "没有读进表格")


@pytest.mark.parametrize("name", ["Tran.Date", "项目", "月份", "交易期间"])
@pytest.mark.parametrize("form", ["%d/%m/%Y", "%m-%d", "%d%b%Y", "%m月%d日", "%Y-%m-%d"])
@pytest.mark.parametrize("count", [1, 3])
def test_rows_under_a_heading_that_reads_like_a_box_are_not_lost_unsaid(name, form, count):
    items = entries(16)
    columns = [("交易日期", 20, 90, "left"), ("借方发生额", 120, 200, "right"), ("贷方发生额", 210, 290, "right"), ("余额", 300, 380, "right")]

    def pages(first, form, some):
        rows = [[f"{time:{form}}", money(-change) if change < 0 else "", money(change) if change > 0 else "", money(balance)]
                for time, change, balance in some]
        return Ledger([(first, *columns[0][1:]), *columns[1:]], head=[[(20, f"账号：{CARD}"), (300, "币种：人民币")]]).pages(rows)

    raw = document(pages("交易日期", "%Y-%m-%d", items[:-count]) + pages(name, form, items[-count:]))
    assert not plan_of(raw)["rows"] and reasons(plan_of(raw))


@pytest.mark.parametrize("name, form", [("起始日期", "%Y-%m-%d"), ("起始日期", "%m%d"), ("", "%d/%m/%Y"), ("月份", "%m%d")])
@pytest.mark.parametrize("last", ["余额", "终止日期"])
def test_a_lone_row_that_no_column_explains_holds_the_original(name, form, last):
    items = entries(16)
    columns = [("交易日期", 20, 90, "left"), ("支出", 120, 200, "right"), ("收入", 210, 290, "right"), ("余额", 300, 380, "right")]
    cells = lambda form, some: [[f"{time:{form}}", money(-change) if change < 0 else "", money(change) if change > 0 else "", money(balance)]
                                for time, change, balance in some]
    head = [[(20, f"账号：{CARD}"), (300, "币种：人民币")]]
    odd = [(name, 20, 90, "left"), *columns[1:]] + ([("终止日期", 390, 450, "left")] if last == "终止日期" else [])
    rows = [row + [""] * (len(odd) - 4) for row in cells(form, items[-1:])]
    raw = document(Ledger(columns, head=head).pages(cells("%Y-%m-%d", items[:-1])) + Ledger(odd, head=head).pages(rows))
    assert_whole_hold(raw, "整份待核")


def test_whole_amounts_above_an_unread_heading_hold_the_original():
    """One row to a page, its date on two lines, whole amounts, and no heading on the first page."""
    items = [(time, change * 100, balance * 100) for time, change, balance in entries(6)]
    columns = [("交易时间", 20, 90, "left"), ("借方发生额", 120, 200, "right"), ("贷方发生额", 210, 290, "right"), ("账户余额", 300, 380, "right")]
    whole = lambda cents: f"{cents // 100:,}"
    rows = [[f"{time:%Y-%m-%d}\n{time:%H:%M:%S}", whole(-change) if change < 0 else "", whole(change) if change > 0 else "", whole(balance)]
            for time, change, balance in items]
    ledger = Ledger(columns, head=[[(20, f"账号：{CARD}"), (300, "币种：人民币")]], per_page=1, valign="middle")
    pages = ledger.pages(rows)
    drop(pages[0], [name for name, *_place in columns])
    assert_whole_hold(document(pages), "第 1 页有流水样的行没有读进表格")


def test_pages_without_a_row_are_named():
    items = entries(20)
    ledger, rows = plain_list(items, per_page=10)
    cover = Page().text(300, 200, "个人账户对账单", 16).text(300, 260, "测试银行股份有限公司")
    notes = Page().text(20, 100, "本对账单仅供核对，请妥善保管")
    pages = ledger.pages(rows)
    for number, page in enumerate(pages, 1):
        drop(page, [f"第{number}页，共2页"])
    plan = plan_of(document([cover, *pages, notes, notes]))
    assert flows(plan) == expected(items)
    assert plan["documents"][0]["pages_without_rows"] == "1、4-5"
