"""What names an open currency and what does not, how it is asked about, and that older readings stand as they were."""
import io

from openpyxl import Workbook
import pytest

from app import source_ledger, table_amount_sign, table_import, table_structure_reading, unit_statement_reading
from app.services import cases
from test_card_ledger_direction import _csv, _import

OWN, OTHER = "6222000000000018", "6222000000000026"
HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "账户币种"]


def _row(flag="借", currency="人民币", account="", day=2, amount="50.00"):
    return [f"2024-01-0{day} 10:00:00", OWN, OTHER, flag, amount, currency, account]


def _read(head, *rows, above=(), **readings):
    text = "".join(",".join(line) + "\n" for line in above).encode() + _csv(head, list(rows))
    return table_import.parse(text, suffix=".csv", _ordinary_source_posting=True, _amount_sign=True,
                              **{"_structure_reading": True, **readings})


def _booked(plan):
    return [(str(row["amount"]), row["currency"]) for row in plan["rows"]]


def _asked(plan):
    return [record["source_row"] for record in plan["records"] if table_amount_sign.QUESTION in record["details"]]


@pytest.mark.parametrize("cell,account,counted", [
    ("01", "人民币", "CNY"), ("XX", "美元", "USD"), ("韩元", "韩元", "韩元"), ("840", "美元", "USD"), ("港元户", "港币", "HKD"),
    ("840", "人民币", "840"), ("韩元", "人民币", "韩元"), ("日币", "人民币", "日币"), ("美钞", "人民币", "美钞"),
    ("港元户", "人民币", "港元户"), ("韩元", "美元", "韩元"), ("0840", "美元", "USD"), ("0840", "人民币", "0840"),
    *((cell, "人民币", cell) for cell in ("578", "挪威克朗", "外币", "外汇", "非人民币", "其他币种", "美元(现钞)", "美元-840", "HK$", "€", "$",
                                          "USD/CNY", "韩元(KRW)", "US", "现汇")),
    ("美元(现钞)", "美元", "USD"), ("USD/CNY", "美元", "USD/CNY"), ("A1", "人民币", "CNY"), ("未知", "人民币", "CNY"),
    ("人民币万元", "人民币", None), ("万元", "人民币", None), ("人民币万元", "美元", None)])
def test_another_column_names_no_cell_that_speaks_of_another_currency_or_writes_a_scale(cell, account, counted):
    plan = _read(HEAD, _row(currency=cell, account=account))
    assert _booked(plan) == ([("50.00", counted)] if counted else [])
    if counted not in ("CNY", "USD", "HKD"):
        assert counted is None or _asked(plan) == [2]


@pytest.mark.parametrize("cell", ["840", "韩元", "美钞", "人民币万元", "578", "美元(现钞)", "外币", "€"])
def test_a_flag_or_the_heading_of_the_amount_against_the_currency_cell_waits(cell):
    """As 币种 美元 beside 借-韩元 does; 01 speaks of nothing and is named by either."""
    head = HEAD[:6]
    yuan = [*head[:4], "交易金额(人民币)", "币种"]
    for names, flag in ((head, "借-人民币"), (yuan, "借")):
        assert not _booked(_read(names, _row(flag, cell)[:6]))
        assert _booked(_read(names, _row(flag, "01")[:6])) == [("50.00", "CNY")]
    assert not _booked(_read(head, _row("借-美元", "韩元")[:6]))
    assert _booked(_read(head, _row("借-美元", "840")[:6])) == [("50.00", "USD")]


def test_a_sum_never_takes_in_the_cell_that_speaks_of_another_currency(client, make_case):
    cid = make_case("SYN-币种不点名")
    _import(client, cid, "a.csv", _csv(HEAD, [_row(day=1, amount="15.00"), _row(currency="840", account="人民币"),
                                              _row(currency="人民币万元", account="人民币", day=3)]))
    totals = {item["currency"]: item["amount"] for item in client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"]}
    assert totals["CNY"] == "15.00" and totals["840"] == "50.00"
    assert {group["currency"]: group["count"] for group in cases.undecided_groups(int(cid))}["840"] == 1


@pytest.mark.parametrize("version", [12, 13])
def test_older_readings_read_what_they_read(version):
    booked = [*HEAD[:6], "入账金额", "入账币种"]
    old = {"_structure_reading": version, "_unit_statement": 3}
    assert table_structure_reading.VERSION == 15 and unit_statement_reading.VERSION == 4
    assert _booked(_read(booked, [*_row(currency="美元", amount="10.00")[:6], "72.00", "-"], **old)) == [("10.00", "USD")]
    assert _booked(_read(booked, [*_row(currency="美元", amount="10.00")[:6], "72.00", "-"])) != [("10.00", "USD")]
    assert not _booked(_read(HEAD[:6], _row("借-人民币", "840")[:6], **old))
    assert not _booked(_read(HEAD[:6], _row("借-人民币", "01")[:6], **old))
    opposed = _read(HEAD[:6], _row("借-美元", "人民币")[:6], **old)
    assert not opposed["rows"] and not _asked(opposed) and _asked(_read(HEAD[:6], _row("借-美元", "人民币")[:6]))
    assert not _booked(_read([*HEAD[:5], "账户币种"], [*_row("借-非美元")[:5], "美元"], **old))
    assert not _booked(_read(HEAD[:6], _row("840借", "美元")[:6], **old))
    assert _booked(_read(HEAD[:6], _row("840借", "美元")[:6])) == [("50.00", "USD")]


@pytest.mark.parametrize("above", ["账号：" + OWN + " 美元", "币种：美元"])
@pytest.mark.parametrize("flag", ["借-美元", "借-韩元", "借-非美元"])
def test_a_flag_that_names_no_currency_counts_below_a_line_that_names_one(above, flag):
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"]
    plan = _read(head, _row(flag)[:5], _row("贷", day=3)[:5], above=[[above]])
    assert _booked(plan)[-1][1] not in ("CNY", "USD") and _asked(plan)
    assert plan["records"][-1]["disposition"] == "accepted" and plan["records"][-1]["source_row"] == 4


@pytest.mark.parametrize("line", ["美元账户交易明细", "备注：美元账户", "备注：币种：美元", "备注:USD"])
def test_a_currency_named_beside_the_table_is_one_question_of_the_case(client, make_case, line):
    head, cid = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"], make_case("SYN-表外币种")
    _import(client, cid, "a.csv", (line + "\n").encode() + _csv(head, [_row(day=day)[:5] for day in (1, 2, 3)]))
    questions = source_ledger.open_questions(int(cid))
    assert [(item["field"], item["state"], item["currency"]) for item in questions] == [("currency", "counted", "")]
    assert cases.undecided_groups(int(cid)) == [{"currency": "", "count": 1}]
    assert "1 条记录币种待判定，已照常计入" in source_ledger.question_export_note(int(cid))
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"] == [{"currency": "", "amount": "150.00"}]


def test_a_payment_s_own_remark_names_no_currency():
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "备注"]
    for words in ("美元账户", "币种：美元", "备注：美元账户"):
        assert _booked(_read(head, [*_row()[:5], words], [*_row(day=3)[:5], ""])) == [("50.00", "CNY")] * 2


def test_each_sheet_that_names_a_foreign_currency_asks_once():
    book = Workbook()
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"]
    for number, sheet in enumerate((book.active, book.create_sheet("二"))):
        for line in (["美元账户交易明细"], head, *([row[0], OWN[:-1] + str(number), *row[2:5]] for row in (_row(day=1), _row(day=3)))):
            sheet.append(line)
    raw = io.BytesIO()
    book.save(raw)
    plan = table_import.parse(raw.getvalue(), suffix=".xlsx", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
    assert [row["currency"] for row in plan["rows"]] == [""] * 4 and _asked(plan) == [3, 3]
