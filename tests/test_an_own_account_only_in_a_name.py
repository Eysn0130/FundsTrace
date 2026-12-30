"""An own account that stands only in the name of the file or a sheet counts and asks once for the file (ruling of
2026-12-30); every number is made up."""
import io
import json

import pytest
from openpyxl import Workbook

from app import table_amount_sign, table_import

OWN, NEXT = "6200990000000000019", "6228000000000000777"
HEAD = ["交易时间", "交易金额", "收付标志", "对方账号", "账户余额"]


def rows(day=1, own=None):
    held = 5000
    for at in range(6):
        held += 100 + at if at % 3 else -(100 + at)
        yield [*([own] if own else []), f"2026-05-{day + at:02d} 08:01:02", 100 + at, "收" if at % 3 else "付", f"60009900000000005{at:02d}", held]


def read(name, sheets, accounts=None):
    book = Workbook()
    book.remove(book.active)
    for title, lines in sheets:
        sheet = book.create_sheet(title)
        for line in lines:
            sheet.append(line)
    out = io.BytesIO()
    book.save(out)
    out.seek(0)
    with table_import.region_readings(table_accounts=accounts or {}):
        plan = table_import.parse(out, suffix=".xlsx", _structure_reading=True, _amount_sign=True, _source_name=name)
    asked = [json.loads(record["details"][table_amount_sign.QUESTION]) for record in plan["records"] if table_amount_sign.QUESTION in record["details"]]
    return plan, [row["self_account"] for row in plan["rows"]], [(question["field"], question["reason"]) for question in asked]


ASKED = [("account", table_import.NAMED_OWN_REASON)]


@pytest.mark.parametrize("name, title", [(f"{OWN}.xlsx", "流水"), (f"虚构甲{OWN}流水.xlsx", "流水"), ("a.xlsx", OWN)])
def test_it_counts_and_asks_once(name, title):
    _, owns, asked = read(name, [(title, [HEAD, *rows()])])
    assert owns == [OWN] * 6 and asked == ASKED


def test_the_name_of_the_file_asks_once_for_all_its_sheets():
    _, owns, asked = read(f"{OWN}.xlsx", [("五月", [HEAD, *rows()]), ("六月", [HEAD, *rows(11)])])
    assert owns == [OWN] * 12 and asked == ASKED


@pytest.mark.parametrize("order", [1, -1])
def test_the_same_number_written_as_own_inside_the_file_removes_the_question(order):
    for other in ([[f"账号：{OWN}"], HEAD, *rows(11)], [["本方账号", *HEAD], *rows(11, OWN)]):
        _, owns, asked = read(f"{OWN}.xlsx", [("五月", [HEAD, *rows()]), ("六月", other)][::order])
        assert owns == [OWN] * 12 and not asked


def test_another_number_inside_the_file_does_not():
    _, owns, asked = read(f"{OWN}.xlsx", [("五月", [HEAD, *rows()]), ("六月", [[f"账号：{NEXT}"], HEAD, *rows(11)])])
    assert sorted(owns) == [OWN] * 6 + [NEXT] * 6 and asked == ASKED


def test_the_answer_holds_for_every_table_that_takes_the_name():
    sheets = [("五月", [HEAD, *rows()]), ("六月", [HEAD, *rows(11)]), ("七月", [[f"账号：{NEXT}"], HEAD, *rows(21)])]
    plan, _, _ = read(f"{OWN}.xlsx", sheets)
    [record] = [record for record in plan["records"] if table_amount_sign.QUESTION in record["details"]]
    place = record["member_path"], json.loads(record["details"][table_amount_sign.QUESTION])["table"]
    assert read(f"{OWN}.xlsx", sheets, {place: "statement"})[1:] == ([OWN] * 12 + [NEXT] * 6, [])
    plan, owns, asked = read(f"{OWN}.xlsx", sheets, {place: "dealings"})
    assert owns == [NEXT] * 6 and not asked
    assert sum(record["details"].get("reason") == table_import.COLUMN_OF_OTHERS_REASON for record in plan["records"]) == 12


def test_a_line_between_the_rows_still_asks_where_the_name_is_settled():
    begun = [HEAD, *rows(), [f"账户代码：{NEXT}"], *([*line[:-1], line[-1] + 700000] for line in rows(11))]
    _, owns, asked = read(f"{OWN}.xlsx", [("五月", begun), ("六月", [[f"账号：{OWN}"], HEAD, *rows(21)])])
    assert sorted(owns) == [OWN] * 12 + [NEXT] * 6 and asked == [("account", table_import.UNSAID_LABEL_REASON)]
