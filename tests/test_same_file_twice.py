"""Every table form newly read since F82 books a file imported twice once: the same bytes, and the same postings
with a closing note added. The number of postings and their sum stay. All data is synthetic."""
from decimal import Decimal
import io

from openpyxl import Workbook
import pytest

from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_late_headings import _head, _rows
from test_totals_and_party_headings import BOTH, HEAD, INCOME, OVER, PAIR, ROWS, total


def book(rows):
    made, out = Workbook(), io.BytesIO()
    for row in rows:
        made.active.append(row)
    made.save(out)
    return out.getvalue()


FORMS = {"totals": [HEAD, *ROWS, total("收入合计", INCOME)], "party labels": [OVER, PAIR, *BOTH],
         "late time": _rows(_head(交易日期="记账日")), "late amount": _rows(_head(发生额="本次发生额")),
         "late name": _rows(_head(对方户名="往来单位简称"))}


def booked(database, case):
    found = database.q_raw("select count(*) n, sum(amount) s from flows where case_id=?", [case])[0]
    return found["n"], found["s"]


def twice(client, database, case, first, second, filename, take=preview):
    """What the case holds after each of two imports, each committed as its preview says it can be."""
    seen = []
    for payload in (first, second):
        view = take(client, case, payload, filename=filename)
        assert complete(client, case, view, ready=bool(view.get("ready_evidence")), timeout=120)["stage"] == "done"
        seen.append(booked(database, case))
    return seen


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("noted", [False, True], ids=["same bytes", "note added"])
def test_a_file_imported_twice_is_booked_once(client, database, make_case, form, noted):
    rows = FORMS[form]
    first, second = book(rows), book([*rows, ["以下空白", *[None] * (len(rows[-1]) - 1)]] if noted else rows)
    once, again = twice(client, database, make_case("合成重复案"), first, second if noted else first, "合成.xlsx")
    assert once == again and once[0] in (24, 40) and once[1] > Decimal(0)
