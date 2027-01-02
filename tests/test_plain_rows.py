"""A plain row filled in from an earlier row of its kind says exactly what the full reading says."""
import ast
import csv
import datetime as dt
import io
import random
import re
import time
import symtable
import sys
import zipfile
from pathlib import Path

import openpyxl
import pytest

from app import db, plain_rows, table_amount_sign, table_archive, table_import

HEADERS = ["交易流水号", "交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收支标志", "交易金额", "交易后余额", "币种", "摘要"]
NUMBER, TIME, OWN, OWN_NAME, OTHER, NAME, FLAG, AMOUNT, BALANCE, CURRENCY, REMARK = range(11)
ROWS = 160


def ledger(rows=ROWS):
    balance, out = 50_000_000, []
    for i in range(rows):
        cents, paid = 10_001 + i * 737 % 9_000, i % 3 == 0
        balance += -cents if paid else cents
        out.append([f"SYN{i:010d}", f"2031-03-{1 + i // 40:02d} {8 + i // 60 % 10:02d}:{i % 60:02d}:07", "6222000000000011", "合成甲", f"62220099{i % 9 + 1:08d}",
                    f"合成{i % 7}公司", "支出" if paid else "收入", f"{cents / 100:.2f}", f"{balance / 100:.2f}", "CNY", f"第{i}批货款"])
    return out


def package(rows, headers=HEADERS, above=()):
    text, out = io.StringIO(), io.BytesIO()
    csv.writer(text, lineterminator="\r\n").writerows([*above, headers, *rows])
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("合成/a.csv", text.getvalue().encode("utf-8-sig"))
    return out.getvalue()


@pytest.fixture
def read(monkeypatch):
    facts, made = [], []
    decide, start = table_amount_sign.decide, plain_rows.Kinds.__init__
    monkeypatch.setenv("FUNDS_TRACE_READERS", "0")
    monkeypatch.setattr(table_amount_sign, "decide", lambda found, *args, **more: (
        facts.append([list(fact.items()) for fact in found]), decide(found, *args, **more))[1])
    monkeypatch.setattr(plain_rows.Kinds, "__init__", lambda self, *args: (start(self, *args), made.append(self))[0])

    def one(raw, mode):
        monkeypatch.setenv("FUNDS_TRACE_PLAIN_ROWS", mode)
        facts.clear(), made.clear()
        # As the service calls it (services.imports._parse_read): a reading called otherwise proves nothing of an upload.
        plan = dict(table_archive.parse(
            io.BytesIO(raw), structure_reading=True, amount_sign=True, long_numbers=True, _stage=True, _operation_scopes=True,
            ordinary_source_posting=True, source_name="合成.zip", profile=table_archive.evidence_profile(io.BytesIO(raw)),
            member_isolation=table_archive.MEMBER_ISOLATION_POLICY))
        plan.pop("_details_pool", None)
        plan["records"] = [{**record, "details": list(dict(record["details"]).items())} for record in plan["records"]]
        plan["rows"] = [list(row.items()) for row in plan["rows"]]
        store = plan.pop("_plan_store", None)  # Its values are read below; the place they are kept in differs each time.
        shown_plan = {name: repr(list(value) if type(value).__name__ == "StagedSequence" else value) for name, value in plan.items()}
        if store is not None:
            store.close()
        return shown_plan, [list(found) for found in facts], sum(kinds.filled for kinds in made)

    def both(rows, headers=HEADERS, above=(), modes=("1",)):
        """How many rows were filled in, after the whole result was compared with the full reading and row by row."""
        raw = package(rows, headers, above)
        plan, found, none = one(raw, "0")
        for mode in modes:
            other, seen, filled = one(raw, mode)
            assert none == 0 and [name for name in plan.keys() | other.keys() if plan.get(name) != other.get(name)] == [] and seen == found
        return filled
    both.one = one
    return both


def test_most_rows_of_an_ordinary_statement_are_filled_in(read):
    assert read(ledger(), modes=("check", "1")) >= ROWS - 20


@pytest.mark.parametrize("change", [
    lambda text: text.replace("-", "/"), lambda text: text + ".250", lambda text: text[:10] + " 00:00:00", lambda text: text[:17] + "00"])
def test_every_spelling_of_the_time(read, change):
    rows = ledger()
    for row in rows[30:]:
        row[TIME] = change(row[TIME])
    assert read(rows) > ROWS / 2


@pytest.mark.parametrize("column, text", [
    *((REMARK, text) for text in ("", "合计", "本页合计", "期末余额", "承前页", "冲正", "冲账", "未冲正", "退款", "撤销", "冲正手续费", "归还，冲销借款", "止付", "户名", "美元", "USD",
                                  "1", "-", "货款 ", "交易失败", "余额宝", "原交易流水号SYN0000000012冲正", "长" * 600, 'a"b\\c', "😀")),
    *((NAME, text) for text in ("合成\u200b公司", "\ufeff合成公司", "合成\u202e公司", "同上", "同前", "如上", "ditto", "（同上）", "同上户", "无", "账号", "合计", "12345678", "某某（冲正）", 'a"b\\c', "期末余额")),
    *((OTHER, text) for text in ("", "0", "0000000000", "****1234", "6.20099E+18", "62E12345678", "XX12345678", "6222-0000-1234", "1234", "6222000000000011")),
    *((NUMBER, text) for text in ("", "0000000000", "合计", "1E12345678", "12-345", "SYN0000000003", "6222000000000011")),
    *((OWN, text) for text in ("", "6222000000000022", "同上")),
    *((AMOUNT, text) for text in ("0.00", "-5.00", "1,000.00", "", "5.001", "1e3")),
    *((BALANCE, text) for text in ("", "-", "0.00", "x")),
    *((FLAG, text) for text in ("", "冲", "借", "D", "1")),
    *((CURRENCY, text) for text in ("", "USD", "人民币", "01", "HKD")),
    *((TIME, text) for text in ("", "2031-03-02", "2031-03-02 25:00:00", "2031-03-02T10:00:00+08:00", "20310302 101010"))])
def test_one_unusual_cell_among_plain_rows(read, column, text):
    rows = ledger()
    for at in (70, 71, 130):
        rows[at][column] = text
    read(rows)


@pytest.mark.parametrize("amount, balance", [("102.7", "5000.5"), ("100", "5000"), ("1,002.70", "5,000.00"), ("0100.00", "00.50"), ("5", "-0.00")])
def test_sums_keep_two_decimals_however_they_are_written(read, amount, balance):
    rows = ledger()
    for row in rows[40:]:
        row[AMOUNT], row[BALANCE] = amount, balance
    read(rows)


def test_what_the_first_rows_have_alike_is_not_taken_for_a_constant(read):
    """Forty payments of one minute to one party teach nothing about another day, hour, party or amount."""
    for make, headers in ((ledger, HEADERS), (common, COMMON)):
        rows = make()
        for row in rows[:40]:
            for at, name in enumerate(headers):
                if name not in {"交易流水号", "交易后余额", "凭证号"}:
                    row[at] = rows[0][at]
        rows[120][headers.index("交易时间" if headers is HEADERS else "交易日期")] = "2032-04-05 21:22:23"[:19 if headers is HEADERS else 10]
        assert read(rows, headers, modes=("check", "1")) > ROWS / 2
        workbooks(read, workbook(rows, headers))


def test_a_balance_that_equals_the_amount(read):
    rows = ledger()
    rows[90][BALANCE] = rows[90][AMOUNT]
    rows[91][BALANCE] = "-" + rows[91][AMOUNT]
    rows[92][BALANCE] = rows[93][BALANCE]
    assert read(rows) > ROWS / 2


@pytest.mark.parametrize("line", [
    ["合计", "", "", "", "", "", "", "100.00"], [], ["以下空白"], ["账号：6222000000000022"], ["币种：美元"], ["单位：万元"], HEADERS, ["", "", "账号", "户名", "账号", "户名"],
    ["", "2031-03-02 10:00:00", "", "", "", "", "", "", "", "", "承前页"]])
def test_a_line_between_plain_rows(read, line):
    rows = ledger()
    read([*rows[:90], line, *rows[90:]])


@pytest.mark.parametrize("heading, cell, filled", [
    *((heading, cell, True) for heading, cell in (
        ("本方开户行", "合成银行"), ("对方开户行", "合成银行"), ("交易渠道", "网银"), ("交易网点", "A"), ("柜员号", "77"), ("备注", "已核"), ("备注", ""),
        ("交易状态", "成功"), ("是否冲正", "否"), ("本方卡号", "6222000000000099"))),
    # Read in full: a payment that failed, a unit, a fee, a second day, or a balance before the payment.
    *((heading, cell, False) for heading, cell in (
        ("交易状态", "失败"), ("是否冲正", "是"), ("手续费", "0.50"), ("单位", "万元"), ("交易前余额", "5.00"), ("入账日期", "2031-03-09"))),
    *((heading, cell, None) for heading, cell in (("备注", "冲正"), ("单位", "元"), ("户名", "合成丙"), ("凭证号", "123"))),
    *((heading, cell, None) for heading, cell in (("交易对手", "合成乙"), ("借贷标志", "借"), ("账户", "6222000000000077"), ("相关账号", "6222000000000077")))])
def test_a_further_column(read, heading, cell, filled):
    found = read([[*row, cell] for row in ledger()], [*HEADERS, heading])
    assert filled is None or (found > ROWS / 2) is filled


COMMON = ["交易流水号", "凭证号", "交易日期", "交易时间", "本方账号", "本方卡号", "本方户名", "对方账号", "对方户名", "收入金额", "支出金额", "交易后余额", "币种", "摘要", "备注"]


def common(compact=False, blank=""):
    """The form most statements have: day and clock apart, a card, two numbers, two amount columns and two remarks."""
    out = []
    for i, row in enumerate(ledger()):
        day, clock = row[TIME].split(" ")
        sides = [blank, row[AMOUNT]] if row[FLAG] == "支出" else [row[AMOUNT], blank]
        out.append([row[NUMBER], f"{7_100_000_000 + i}", day.replace("-", "") if compact else day, clock.replace(":", "") if compact else clock, row[OWN],
                    "6217000000000011", row[OWN_NAME], row[OTHER], row[NAME], *sides, row[BALANCE], row[CURRENCY], row[REMARK], f"单{i}" if i % 2 else ""])
    return out


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("blank", ["", "0.00", "0"])
def test_the_common_form(read, compact, blank):
    assert read(common(compact, blank), COMMON, modes=("check", "1")) > ROWS / 2


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("heading, text", [
    *(("凭证号", text) for text in ("", "0", "00000000", "SYN0000000003", "12345", "6217000000000011", "凭证1")),
    *(("交易日期", text) for text in ("", "2031-3-2", "2031-02-30", "20310302", "2031/03/02", "450302")),
    *(("交易时间", text) for text in ("", "00:00:00", "000000", "10:11", "25:00:00", "80507", "030231", "310302", "020331", "310301", "0.5", "10:11:12.5", "不详")),
    *(("本方卡号", text) for text in ("", "6217000000000022", "6222000000000011", "6.217E+15", "****0011")),
    *(("收入金额", text) for text in ("", "0.00", "5.00", "-5.00", "1,000.00", "x")), *(("支出金额", text) for text in ("", "0.00", "5.00", "-5.00")),
    *(("备注", text) for text in ("冲正", "取消", "订单取消退款", "合计", "10:11:12", "2031-03-02 10:11:12", "第70批货款", "合成甲", "美元", "余额5.00",
                                "本文件交易时间表示受理时间，不是交易完成时间或记账时间。")),
    *(("摘要", text) for text in ("", "冲正", "取消", "合计", "撤销"))])
def test_one_unusual_cell_in_the_common_form(read, compact, heading, text):
    rows = common(compact)
    for at in (70, 71, 130):
        rows[at][COMMON.index(heading)] = text
    read(rows, COMMON)


@pytest.mark.parametrize("day, clock", [("20310127", "012631"), ("20310101", "311230"), ("20311231", "010132"), ("20310302", "020331")])
def test_a_clock_that_may_be_a_day_is_left_to_the_full_reader(read, day, clock):
    """012631 beside 27 January 2031 may be the day before, written a second time."""
    rows = common(compact=True)
    for row in rows[40:]:
        row[2] = day
    rows[100][3] = clock
    read(rows, COMMON)


def test_remarks_beside_a_day_without_a_clock(read):
    rows = common()
    for i, row in enumerate(rows[60:]):
        row[3], row[14] = "00:00:00", f"{10 + i % 9}:11:12" if i % 5 == 0 else ""
    read(rows, COMMON)


def test_an_own_card_that_contradicts_the_line_above(read):
    read(common(), COMMON, above=[["账号：6222000000000022", "户名：合成甲"]])
    read(common(), COMMON, above=[["账号：6222000000000011", "户名：合成甲"]])


def test_a_reversal_word_in_one_remark_still_finds_its_payment(read):
    rows = common()
    rows[100][9:11], rows[101][9:11], rows[101][7:9] = ["", "77.00"], ["77.00", ""], rows[100][7:9]
    rows[101][14] = "取消"
    assert read(rows, COMMON) > ROWS / 2


@pytest.mark.parametrize("heading", ["交易状态", "状态", "交易结果"])
@pytest.mark.parametrize("codes", ["00", "01", "AB"])
def test_codes_beside_rows_whose_balance_moved_or_stood_still(read, heading, codes):
    rows, still = [[*row, codes[0]] for row in ledger()], 0
    for at, row in enumerate(rows):
        if at % 20 == 19:  # The code of a payment that did not happen: the balance stands still.
            row[BALANCE], row[-1] = rows[at - 1][BALANCE], codes[1]
    read(rows, [*HEADERS, heading])
    read(rows, [*HEADERS, heading], above=[["状态说明：0-成功，1-失败"]])


def test_a_remark_with_a_clock_beside_a_day_without_one(read):
    rows = common()
    for i, row in enumerate(rows):
        row[3], row[14] = "00:00:00", f"时间 1{i % 9}:11:{i % 50 + 10}" if i > 60 and i % 3 == 0 else f"单{i}"
    read(rows, COMMON)


def test_a_voucher_that_repeats_the_number_of_its_row(read):
    rows = common()
    for i, row in enumerate(rows):
        row[0] = str(8_200_000_000 + i)
        if i in (70, 90, 130):
            row[1] = row[0]
        if i in (71, 91, 131):
            row[7] = row[0]
    read(rows, COMMON)


@pytest.mark.parametrize("says", ["否", "是", "", "正常", "冲正"])
@pytest.mark.parametrize("text", ["冲正", "冲红", "撤销", "原交易流水号SYN0000000012冲正", "退款", "退汇", "冲正手续费", "不是冲正", "冲销借款"])
def test_a_remark_beside_a_column_that_says_whether_it_is_a_reversal(read, says, text):
    """The column may oppose the remark, and a remark the column."""
    rows = [[*row, "否"] for row in ledger()]
    for at in (70, 90, 130):
        rows[at][REMARK], rows[at][-1] = text, says
    read(rows, [*HEADERS, "是否冲正"])


# What two imports never share, the switch apart: row numbers, moments, and digests and names made from them.
ANEW = {"id", "case_id", "batch_id", "batch_no", "flow_id", "created_at", "updated_at", "expires_at", "imported_at", "revision",
        "inputs", "outputs", "material_name", "sources_json"}


def stored_rows(case, import_id):
    """Every row kept of a case, table by table: {table: [{column: text}]}; the import's own random number is blanked."""
    kept = {}
    for table in db.q_raw("""select table_name as name, list(column_name order by column_index) as columns from duckdb_columns()
                             where not internal and schema_name='main' group by 1 order by 1"""):
        if "case_id" in table["columns"]:
            wanted = ",".join(f'cast("{name}" as varchar) "{name}"' for name in table["columns"])
            kept[table["name"]] = [{name: re.sub('"(batch_id|_committed_at)":"[^"]*"', "", str(value)).replace(import_id, "#") for name, value in row.items()} for row in
                                   db.q_raw(f"select {wanted} from {table['name']} where case_id=? order by all", [int(case)])]
    return kept


@pytest.mark.parametrize("make, headers", [(ledger, HEADERS), (common, COMMON)])
def test_an_upload_fills_rows_in_and_stores_the_same(client, make_case, monkeypatch, make, headers):
    """Through the server, to the stored rows: the reading alone was fast once while no upload filled in a single row."""
    made, start = [], plain_rows.Kinds.__init__
    monkeypatch.setattr(plain_rows.Kinds, "__init__", lambda self, *args: (start(self, *args), made.append(self))[0])
    monkeypatch.setenv("FUNDS_TRACE_READERS", "0")
    rows, stored = make(), []
    rows[90][headers.index("摘要")] = "冲正"
    raw = package(rows, headers)
    for mode in ("0", "0", "1"):
        monkeypatch.setenv("FUNDS_TRACE_PLAIN_ROWS", mode)
        made.clear()
        case = make_case(f"SYN {len(stored)}")
        view = client.post("/api/import/preview", params={"case_id": case}, files={"file": ("合成.zip", raw, "application/zip")})
        assert view.status_code == 200, view.text
        assert sum(kinds.filled for kinds in made) > (ROWS / 2 if mode == "1" else -1)
        view = view.json()
        done = client.post("/api/import/commit", json={"case_id": case, "import_id": view["import_id"], "mode": view["mode"],
                                                       "mapping": view["mapping"], "mark_accounts": ""})
        assert done.status_code == 200, done.text
        for _ in range(600):
            if (now := client.get("/api/import/progress", params={"case_id": case, "import_id": view["import_id"]}).json())["stage"] in ("done", "error"):
                break
            time.sleep(.1)
        assert now["stage"] == "done"
        stored.append(stored_rows(case, view["import_id"]))
    first, again, filled = stored
    assert len(first["flows"]) > ROWS - 10
    for other in (again, filled):  # The first pair shows that nothing else differs with the switch off.
        whole = [{table: sorted(tuple(item for item in row.items() if item[0] not in ANEW) for row in rows) for table, rows in run.items()}
                 for run in (first, other)]
        assert {table: [pair for pair in zip(rows, whole[1][table]) if pair[0] != pair[1]][:2] or len(rows)
                for table, rows in whole[0].items() if rows != whole[1][table]} == {}


@pytest.mark.parametrize("line", ["港币流水", "原币：美元", "（美元）", "(USD)", "【日元】", "以上为美元交易", "人民币流水"])
@pytest.mark.parametrize("column", [0, 5])
@pytest.mark.parametrize("with_currency", [True, False])
def test_a_line_that_says_a_currency_between_the_payments(read, line, column, with_currency):
    """The full reader holds the rows below it or leaves their currency open, by where they stand."""
    rows = [row if with_currency else row[:CURRENCY] + row[CURRENCY + 1:] for row in ledger(220)]
    headers = HEADERS if with_currency else HEADERS[:CURRENCY] + HEADERS[CURRENCY + 1:]
    read([*rows[:80], [""] * column + [line], *rows[80:]], headers)


@pytest.mark.parametrize("line", ["港币流水", "（美元）", "(USD)", "[港币]", "【日元】", "币种：美元"])
@pytest.mark.parametrize("make, headers", [(ledger, HEADERS), (common, COMMON)])
@pytest.mark.parametrize("more", [1, 20, 51])
def test_a_line_that_says_a_currency_and_the_heading_printed_again(read, line, make, headers, more):
    """The heading below the line does not end what the line says of the rows after it."""
    rows = make()
    read([*rows[:80], [line], *rows[80:80 + more], headers, *rows[80 + more:]], headers)
    read([*rows[:40], headers, *rows[40:80], [line], *rows[80:80 + more], headers, *rows[80 + more:]], headers)


@pytest.mark.parametrize("second", ["备注", "用途", "附言"])
@pytest.mark.parametrize("word", ["冲正", "撤销", "冲红", "退款", "手续费"])
@pytest.mark.parametrize("turned", [False, True])
def test_remarks_that_read_the_same_only_when_joined(read, second, word, turned):
    """甲 beside 冲正；乙 and 甲；冲正 beside 乙: each cell is judged by its own heading."""
    headers = [second if name == "备注" else name for name in COMMON]
    at, beside, rows = headers.index("摘要"), headers.index(second), common()
    pairs = [("甲", f"{word}；乙"), (f"甲；{word}", "乙")][::-1 if turned else 1]
    for number, row in enumerate(rows):
        row[at], row[beside] = (f"甲{number}款", f"乙{number}款") if number < 40 else pairs[number >= 90]
    read(rows, headers)


@pytest.mark.parametrize("heading", ["入账时间", "记账时间", "处理时间", "时间", "交易时间2"])
@pytest.mark.parametrize("day_alone", [True, False])
def test_a_second_clock_beside_the_time(read, heading, day_alone):
    """Whether the table's other clock is this payment's own is proved or counted over the whole table."""
    rows = [[*row, row[TIME][11:] if at % 3 else "09:08:07"] for at, row in enumerate(ledger())]
    for row in rows if day_alone else rows[60:80]:
        row[TIME] = row[TIME][:10]
    read(rows, [*HEADERS, heading])


@pytest.mark.parametrize("heading", ["交易状态", "处理结果", "返回信息", "备注", "扩展字段"])
@pytest.mark.parametrize("text", ["未入账", "拒付", "记账失败", "付款失败，款项退回", "第75行未入账", "本页交易均未入账", "以上交易均已入账", "不是失败", "R14"])
def test_what_a_cell_says_of_the_posting(read, heading, text):
    """The posting evidence reads the columns of outcomes in every row, filled in or not."""
    rows = [[*row, "成功"] for row in ledger()]
    for at in (70, 90, 91, 130):
        rows[at][-1] = text
    read(rows, [*HEADERS, heading])
    read([*rows[:100], ["以上交易均未入账"], *rows[100:]], [*HEADERS, heading])


@pytest.mark.parametrize("above", [True, False])
def test_rows_that_differ_from_a_line_about_all_postings(read, above):
    """Every row says 成功 and one line says that nothing was booked: only what each row handed over keeps all of them open."""
    rows, line = [[*row, "成功"] for row in ledger()], "本表交易未入账"
    if above:
        assert read(rows, [*HEADERS, "交易状态"], [[line]]) > ROWS / 2
    else:
        assert read([*rows[:100], [line] + [""] * len(HEADERS), *rows[100:]], [*HEADERS, "交易状态"]) > ROWS / 2


@pytest.mark.parametrize("line", ["营业机构：花呗", "本流水由系统自动生成", "本明细仅供参考", "流水到此结束", "以上为全部明细", "合计"])
def test_a_footer_before_the_heading_is_printed_again(read, line):
    rows = ledger(220)
    read([*rows[:80], [line], *rows[80:150], HEADERS, *rows[150:]])


def workbook(rows, headers, number_format="0.00", change=lambda sheet: None):
    """The same table with figures and moments as a workbook keeps them, and no cell where nothing is written."""
    book = openpyxl.Workbook()
    for at, row in enumerate([headers, *rows], 1):
        for place, (heading, text) in enumerate(zip(headers, row), 1):
            if at > 1 and text and heading in {"交易金额", "交易后余额", "收入金额", "支出金额"}:
                book.active.cell(at, place, float(text)).number_format = number_format
            elif at > 1 and heading == "交易时间" and len(text) > 10:
                book.active.cell(at, place, dt.datetime.fromisoformat(text))
            elif at > 1 and heading == "交易日期":
                book.active.cell(at, place, dt.date.fromisoformat(text))
            elif text:
                book.active.cell(at, place, text)
    change(book.active)
    out, inner = io.BytesIO(), io.BytesIO()
    book.save(inner)
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("合成/a.xlsx", inner.getvalue())
    return out.getvalue()


def workbooks(read, raw):
    plan, found, _none = read.one(raw, "0")
    for mode in ("check", "1"):
        other, seen, filled = read.one(raw, mode)
        assert [name for name in plan.keys() | other.keys() if plan.get(name) != other.get(name)] == [] and seen == found
    return filled


@pytest.mark.parametrize("number_format", ["General", "0.00", "#,##0.00", "0.00;[Red]-0.00", '0.00"元"'])
def test_figures_and_moments_of_a_workbook(read, number_format):
    assert workbooks(read, workbook(ledger(), HEADERS, number_format)) > ROWS / 2
    assert workbooks(read, workbook(common(), COMMON, number_format)) > ROWS / 2


@pytest.mark.parametrize("number_format", ["0.0,", '0.00"万元"', "[>200]0,;0.00"])
def test_a_number_format_that_shows_another_number(read, number_format):
    workbooks(read, workbook(ledger(), HEADERS, number_format))

    def one(sheet):
        sheet.cell(90, AMOUNT + 1).number_format = number_format
    workbooks(read, workbook(ledger(), HEADERS, change=one))


@pytest.mark.parametrize("column, value", [
    (AMOUNT, 107.381), (AMOUNT, -5.5), (AMOUNT, 0), (AMOUNT, 1e17), (AMOUNT, "=1+1"), (AMOUNT, True), (AMOUNT, "107.3"), (BALANCE, 5), (BALANCE, "=H90"),
    (TIME, dt.date(2031, 3, 2)), (TIME, 45_000.5), (TIME, dt.datetime(2031, 3, 2, 10, 11, 12, 500_000)), (OTHER, 6222009900000001), (OTHER, 12345678),
    (NUMBER, 7100000000), (REMARK, 5), (REMARK, None), (NAME, None), (FLAG, 1), (CURRENCY, None), (OWN, 6222000000000011)])
def test_one_unusual_cell_of_a_workbook(read, column, value):
    def one(sheet):
        for at in (70, 71, 130):
            sheet.cell(at, column + 1).value = value
    workbooks(read, workbook(ledger(), HEADERS, change=one))


@pytest.mark.parametrize("answer", ["counted", "not_counted"])
def test_a_row_the_user_judged_is_read_in_full(read, answer):
    """No plain row may take its place, nor the word on one row reach another."""
    raw, asked = package(ledger(), HEADERS), {("合成/a.csv", row): answer for row in (90, 91, 140)}
    untouched = read.one(raw, "0")[0]
    with table_import.region_readings(row_counts=asked):
        expected, found, _none = read.one(raw, "0")
        other, seen, _filled = read.one(raw, "1")
    assert [name for name in expected.keys() | other.keys() if expected.get(name) != other.get(name)] == [] and seen == found
    assert (expected["rows"] == untouched["rows"]) is (answer == "counted")


def shown(value, depth=0):
    """A working value in short: its length and its last parts."""
    if isinstance(value, dict):
        return type(value).__name__, len(value), [] if depth > 3 else [(repr(name)[:80], shown(part, depth + 1)) for name, part in list(value.items())[-4:]]
    if isinstance(value, (list, tuple, set, frozenset)):
        parts = sorted(value, key=repr) if isinstance(value, (set, frozenset)) else value
        return type(value).__name__, len(value), [] if depth > 3 else [shown(part, depth + 1) for part in list(parts)[-4:]]
    if type(value).__module__.startswith("app.") and hasattr(value, "__dict__"):
        return type(value).__name__, [] if depth > 3 else shown(vars(value), depth + 1)
    return re.sub(" at 0x[0-9a-f]+", "", repr(value))[:200]


# What the row before left that the next row sets again before it reads it, and findings that are worked out when they are missing.
LEFT_OVER = set((Path(__file__).parent / "fixtures/plain_row_left_over.txt").read_text(encoding="utf-8").split())


def working_values(monkeypatch, read, *tables):
    """The names of the working values of the row loop that differ between a filled row and one read in full, at any row."""
    real, now, apart = table_import.record_key, {}, {}

    def key(path, digest, index):
        frame = sys._getframe(1)
        if frame.f_code.co_name == "_parse" and "named_line" in frame.f_locals:
            now[path, index] = {name: shown(value) for name, value in frame.f_locals.items() if name != "raw_rows" and not callable(value)}
        return real(path, digest, index)
    monkeypatch.setattr(table_import, "record_key", key)
    for table in tables:
        seen = []
        for mode in ("0", "1"):
            now.clear()
            read(package(*table), mode)
            seen.append(dict(now))
        full, filled = seen
        assert full.keys() == filled.keys()
        for at in full:
            for name in full[at].keys() | filled[at].keys():
                if full[at].get(name) != filled[at].get(name):
                    apart.setdefault(name, (at[1], full[at].get(name), filled[at].get(name)))
    return apart


def test_a_filled_row_leaves_everything_the_rows_below_it_need(read, monkeypatch):
    """Check mode cannot see this: there the full reading leaves it as well."""
    rows = ledger(200)
    apart = working_values(
        monkeypatch, read.one, (rows,), (common(), COMMON), (common(True), COMMON, [["账号：6222000000000022"]]),
        ([*rows[:80], ["营业机构：花呗"], *rows[80:140], HEADERS, *rows[140:]],),
        ([*rows[:60], ["合计", "", "", "", "", "", "", "100.00"], *rows[60:], *rows[:30]],))
    assert {name: value for name, value in apart.items() if name not in LEFT_OVER} == {}


@pytest.mark.parametrize("above", [[["账号：6222000000000011", "户名：合成甲"]], [["单位：元"]], [["单位：万元"]], [["币种：美元"]], [["信用卡账单"]], [["合成银行交易明细"], []]])
def test_lines_above_the_heading(read, above):
    read(ledger(), above=above)


@pytest.mark.parametrize("leave", [NUMBER, OWN_NAME, NAME, BALANCE, CURRENCY, REMARK])
def test_a_table_without_one_of_the_columns(read, leave):
    headers = [name for at, name in enumerate(HEADERS) if at != leave]
    read([[cell for at, cell in enumerate(row) if at != leave] for row in ledger()], headers)


def test_two_books_repeated_rows_and_another_order(read):
    rows = ledger()
    for row in rows[1::2]:
        row[OWN] = "6222000000000033"
    random.Random(4).shuffle(rows)
    assert read([*rows, *rows[:40]]) > ROWS


def test_a_wrong_filling_is_noticed(read, monkeypatch):
    fill = plain_rows._Kind.fill
    monkeypatch.setattr(plain_rows._Kind, "fill", lambda self, *args: (lambda made: made and (made[0], {**made[1], "source_row": "1"}, made[2]))(fill(self, *args)))
    with pytest.raises(AssertionError, match="filled in from its kind"):
        read(ledger(), modes=("check",))


def test_every_value_the_loop_reads_was_judged():
    """A new value of the row loop must be looked at: may a plain row be filled in while it is set?"""
    source = (Path(__file__).parents[1] / "app/table_import.py").read_text(encoding="utf-8")
    parse = next(node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == "_parse")
    loop = max((node for node in ast.walk(parse) if isinstance(node, ast.For) and ast.unparse(node.iter) == "enumerate(raw_rows, start=1)"),
               key=lambda node: node.end_lineno - node.lineno)
    table = next(table for table in symtable.symtable(source, "table_import", "exec").get_children() if table.get_name() == "_parse")
    names = {symbol.get_name() for symbol in table.get_symbols() if symbol.is_local()}
    before = {node.id for node in ast.walk(parse) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.lineno < loop.lineno}
    before |= {node.name for node in ast.walk(parse) if isinstance(node, ast.FunctionDef) and node.lineno < loop.lineno}
    read = {node.id for node in ast.walk(loop) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    judged = set((Path(__file__).parent / "fixtures/plain_row_values.txt").read_text(encoding="utf-8").split())
    assert sorted((read & names & before) - judged) == []
