"""What the user answers where a table leaves its unit or its day/month order open. Synthetic."""
import pytest

from app import table_import

PROFILE = table_import.VOUCHER_REFERENCE_PROFILE
MEMBER = "table.csv"
HEAD = "交易时间,本方账号,对方账号,收付标志,{amount},{balance},备注"


def parse(lines, answers=None, header=1, **more):
    raw = ("\n".join(lines) + "\n").encode()
    with table_import.region_readings(answers={(MEMBER, header): answers} if answers else None):
        return table_import.parse(raw, suffix=".csv", profile=PROFILE, **more)


def asked(plan):
    return [{key: item[key] for key in ("reading", "header_row", "column", "options", "value", "rows")}
            for document in plan["documents"] for item in document.get(table_import.VALUE_QUESTIONS, ())]


def booked(plan):
    return [(row["_source_row"], str(row["amount"]), str(row["balance"]) if row["balance"] is not None else None,
             row["payer_account"], row["payee_account"], str(row["trade_time"])) for row in plan["rows"]]


def ledger(amount="交易金额(单位)", balance="账户余额(元)", rows=((1, "入", "1.5", ""), (2, "出", "0.5", ""), (3, "入", "2", "")), note=""):
    return [HEAD.format(amount=amount, balance=balance),
            *(f"2026-07-{day:02d} 10:00:00,SYN-BOOK1,SYN-PEER1,{flag},{money},{left},{note}" for day, flag, money, left in rows)]


def test_a_heading_that_names_no_unit_asks_for_one():
    plan = parse(ledger())
    assert booked(plan) == []
    assert asked(plan) == [{"reading": "unit", "header_row": 1, "column": 5, "options": ["元", "角", "分", "千元", "万元"],
                            "value": None, "rows": 3}]


@pytest.mark.parametrize("word", ["元", "角", "千元", "万元"])
@pytest.mark.parametrize("balance", ["账户余额(元)", "账户余额", "账户余额(万元)"])
def test_an_answered_unit_reads_as_if_the_heading_wrote_it(word, balance):
    rows = ((1, "入", "1.5", "10001.5"), (2, "出", "0.5", "10001"), (3, "入", "2", "10003"))
    answered, written = parse(ledger(balance=balance, rows=rows), {("unit", 5): word}), parse(ledger(f"交易金额({word})", balance, rows))
    assert booked(answered) == booked(written) != []
    assert asked(answered)[0]["value"] == word
    assert all(f"第 5 列单位由用户选定为「{word}」" in record["details"]["reason"] for record in answered["records"]
               if record["disposition"] == "accepted")


@pytest.mark.parametrize("answers", [{("unit", 5): "万元"}, {("unit", 6): "元"}, {("day_order", 1): "dmy"}, {("unit_blank", 5): "元"},
                                     {("balance_unit", 6): "元"}])
def test_an_answer_to_no_question_is_refused(answers):
    with pytest.raises(table_import.ModelColumnError):
        parse(ledger("交易金额(元)"), answers)


@pytest.mark.parametrize("line", [",,,,,,注：本表金额以万元列示", "2026-07-31,SYN-BOOK1,合计,,600,,金额单位：万元", "合计,,,,4,,金额单位：万元"])
@pytest.mark.parametrize("word", ["元", "万元"])
def test_a_table_held_by_a_note_is_released_by_the_answer(line, word):
    lines = [*ledger("交易金额"), line]
    held = parse(lines)
    assert booked(held) == [] and [(item["reading"], item["column"]) for item in asked(held)] == [("unit", 5)]
    assert booked(parse(lines, {("unit", 5): word})) == booked(parse(ledger(f"交易金额({word})")))


def blanks(*rows):
    head = "交易时间,本方账号,对方账号,收付标志,交易金额,单位,备注"
    return [head, *(f"2026-07-{day:02d} 10:00:00,SYN-BOOK1,SYN-PEER1,入,{money},{word}," for day, (money, word) in enumerate(rows, 1))]


@pytest.mark.parametrize("word", ["元", "万元"])
def test_a_blank_unit_cell_is_read_as_if_the_answer_stood_in_it(word):
    rows = (("1.5", "万元"), ("2", ""), ("3000", "元"), ("4", ""))
    held = parse(blanks(*rows))
    assert [row for row, *_ in booked(held)] == [1, 3]
    assert asked(held) == [{"reading": "unit_blank", "header_row": 1, "column": 6, "options": ["元", "万元"], "value": None, "rows": 2}]
    answered = parse(blanks(*rows), {("unit_blank", 6): word})
    assert booked(answered) == booked(parse(blanks(*((money, unit or word) for money, unit in rows))))
    assert asked(answered)[0]["value"] == word


def test_a_unit_column_that_writes_a_unit_no_answer_names_asks_nothing():
    assert asked(parse(blanks(("1.5", "百万元"), ("2", ""), ("3", "万元")))) == []


def days(*dates):
    return [HEAD.format(amount="交易金额(元)", balance="账户余额(元)"), *(f"{date} 10:00:00,SYN-BOOK1,SYN-PEER1,入,{at}.00,," for at, date in enumerate(dates, 1))]


@pytest.mark.parametrize("order,first", [("dmy", "2026-04-03"), ("mdy", "2026-03-04")])
def test_an_undecided_day_order_is_asked_and_read(order, first):
    held = parse(days("03/04/2026", "05/06/2026"))
    assert booked(held) == [] and asked(held) == [
        {"reading": "day_order", "header_row": 1, "column": 1, "options": ["dmy", "mdy"], "value": None, "rows": 2}]
    answered = parse(days("03/04/2026", "05/06/2026"), {("day_order", 1): order})
    assert booked(answered)[0][-1].startswith(first) and asked(answered)[0]["value"] == order


def test_a_day_order_the_dates_prove_is_not_asked():
    assert asked(parse(days("03/04/2026", "25/06/2026"))) == []
    with pytest.raises(table_import.ModelColumnError):
        parse(days("03/04/2026", "25/06/2026"), {("day_order", 1): "dmy"})


def test_a_heading_printed_again_is_one_question():
    lines = [*ledger(), *ledger()]
    assert [(item["header_row"], item["rows"]) for item in asked(parse(lines))] == [(1, 6)]
    assert len(booked(parse(lines, {("unit", 5): "元"}))) == 6


def test_amounts_that_read_in_no_cell_rule_a_unit_out():
    rows = [(day, "入", f"{day}.23", "") for day in range(1, 7)]
    assert asked(parse(ledger(rows=rows)))[0]["options"] == ["元", "千元", "万元"]
    assert "元" in asked(parse(ledger(rows=[(1, "入", "1234", ""), (2, "入", "500", ""), (3, "入", "12.3456", "")])))[0]["options"]
