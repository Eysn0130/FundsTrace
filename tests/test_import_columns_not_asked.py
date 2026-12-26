"""Columns their heading settles are not put to a model. Synthetic originals only."""
import pytest

from app import db, table_import
from app.services.decisions import import_assessed, import_queue
from test_automatic_table_import import preview
from test_folder_evidence import complete

PROFILE = "auto"


def _asked(view):
    asks, _skipped = import_queue.plan(view["case_id"], view["import_id"], view)
    return {key[2]: scope["fields"] for _position, key, _columns, scope, _headings in asks}


def _booked(client, make_case, values, heading="币种名称"):
    rows = [f"2026-01-0{n + 1} 10:00:00,SYN-A,SYN-B{n},{10 + n}.00,出,{value}" for n, value in enumerate(values)]
    view = preview(client, make_case(f"{heading} {len(values)}"),
                   (f"交易时间,本方账号,对方账号,交易金额,收付标志,{heading}\n" + "\n".join(rows) + "\n").encode())
    # The plan is of a preview: it is empty once the file is booked.
    asked = _asked(view)
    complete(client, view["case_id"], view, ready=True)
    return asked, [row["currency"] for row in db.q_raw(
        "select currency from flows where case_id=? order by trade_time", [view["case_id"]])]


@pytest.mark.parametrize("values,booked", [
    (["人民币", "人民币"], ["CNY", "CNY"]), (["美元", "美元"], ["USD", "USD"]),
    (["人民币", "美元", "", "港币"], ["CNY", "USD", "CNY", "HKD"]), (["", ""], ["CNY", "CNY"])])
def test_a_currency_name_read_on_every_row_is_not_asked(client, make_case, values, booked):
    asked, currencies = _booked(client, make_case, values)
    assert currencies == booked and asked.get("C6") is None


def test_a_currency_that_was_not_read_keeps_its_question_and_books_nothing(client, make_case):
    asked, currencies = _booked(client, make_case, ["人民币", "XYZ", "美元"])
    assert currencies == ["CNY", "USD"] and tuple(asked["C6"]) == ("currency",)


def _flags(client, make_case, heading, column="借,贷,借,贷"):
    rows = [f"2026-01-0{n + 1} 10:00:00,SYN-A,SYN-B{n},{10 + n}.00,{value}" for n, value in enumerate(column.split(","))]
    return preview(client, make_case(f"flags {heading}"),
                   (f"交易时间,本方账号,对方账号,交易金额,{heading}\n" + "\n".join(rows) + "\n").encode())


@pytest.mark.parametrize("heading,asked", [
    ("对手金额", False), ("对手余额(元)", False), ("对手发生额", False), ("金额标记", True), ("标记", True)])
def test_a_sum_is_never_asked_as_the_direction(client, make_case, heading, asked):
    fields = _asked(_flags(client, make_case, heading)).get("C5", ())
    assert ("direction" in fields) == asked


@pytest.mark.parametrize("heading", ["轧账时间", "轧帐日期", "场内轧账日", "递交时间", "材料递交日期"])
def test_the_day_books_are_closed_or_papers_handed_in_is_not_the_posting(client, make_case, heading):
    assert import_assessed.names_other("trade_time", heading, PROFILE)
    rows = [f"2026-01-0{n + 1} 22:33:20,SYN-A,SYN-B{n},{10 + n}.00,出" for n in range(4)]
    view = preview(client, make_case(heading), (f"{heading},本方账号,对方账号,交易金额,收付标志\n" + "\n".join(rows) + "\n").encode())
    assert "C1" not in _asked(view) and not view["table_summary"]["accepted"]


@pytest.mark.parametrize("heading", ["交易时间", "款项发生时间", "记账日期"])
def test_a_heading_that_names_the_posting_is_none_of_them(heading):
    assert not import_assessed.names_other("trade_time", heading, PROFILE)
