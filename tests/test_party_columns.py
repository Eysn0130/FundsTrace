"""A column that names someone while no rule reads it: one question for the whole column, answered in the import dialog.
Every row is compared with its own original cells. Synthetic originals only."""
import csv
from datetime import datetime, timedelta
import io
import json

import pytest

from app import db
from test_automatic_table_import import preview
from test_direction_values import reread
from test_folder_evidence import complete
from test_reselect_unread_column import as_xlsx

OWN = "6200990000000000001"
A, B, C = "6000990000000000011", "6000990000000000012", "6000990000000000013"
MARK = "party_account_question"


def table(headings, rows):
    return [["交易时间", "交易金额", "借贷标志", "账号", *headings], *(
        [f"{datetime(2024, 1, 1, 9, 30, 5) + timedelta(hours=7 * n)}", f"{100 + n}.25", "贷" if n % 2 == 0 else "借", OWN, *cells]
        for n, cells in enumerate(rows))]


def as_csv(rows):
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue().encode()


def asked(view):
    return [item for document in view["table_summary"]["documents"] for item in document.get("party_columns", ())]


def says(use, column=5, member="table.csv", header_row=1):
    return [{"member_path": member, "header_row": header_row, "column": column, "use": use}]


def booked(client, case, count):
    """(the other party's number, its name, whether the row still asks) of every payment, in the order of the table."""
    rows = db.q_raw("select payer_account,payer_name,payee_account,payee_name,amount from flows where case_id=? order by trade_time", [case])
    marked = {row["source_row"] for row in db.q_raw(
        f"""select source_row from import_records r where case_id=? and contains(details_json,'"{MARK}"')
            and exists (select 1 from import_source_operations o where o.case_id=r.case_id and o.source_id=r.source_id and o.active)""", [case])}
    found = []
    for n, row in enumerate(rows):
        own, other = ("payee", "payer") if n % 2 == 0 else ("payer", "payee")
        assert (row[own + "_account"], f"{row['amount']:.2f}") == (OWN, f"{100 + n}.25")
        found.append((row[other + "_account"] or "", row[other + "_name"] or "", n + 2 in marked))
    assert len(found) == count
    return found


def answered(client, case, name, content, use, **place):
    view = preview(client, case, content, name)
    second = reread(client, case, view, party_columns=says(use, **place))
    assert second.status_code == 200, second.text
    second = second.json()
    assert second["automatic"] is False
    complete(client, case, second, ready=True)
    return view, second


TWO = f"{A} {B} 虚构丁"
MIXED = [[A], ["虚构乙"], ["-"], [""], [B + " 虚构丙"], [C + ".0"], [TWO]]


@pytest.mark.parametrize("carrier", ["csv", "xlsx"])
@pytest.mark.parametrize("use, expected", [
    ("both", [(A, "", 0), ("", "虚构乙", 0), ("", "", 0), ("", "", 0), (B, "虚构丙", 0), (C, "", 0), ("", "", 1)]),
    ("none", [("", "", 0)] * 7),
    ("name", [("", A, 0), ("", "虚构乙", 0), ("", "", 0), ("", "", 0), ("", B + " 虚构丙", 0), ("", C + ".0", 0), ("", TWO, 0)]),
    # Words in a column of accounts are no account, and two numbers in one cell not one: those rows go on asking.
    ("account", [(A, "", 0), ("", "", 1), ("", "", 0), ("", "", 0), (B, "", 0), (C, "", 0), ("", "", 1)]),
])
def test_one_answer_settles_the_column(client, make_case, carrier, use, expected):
    case, rows = make_case(), table(["对方"], MIXED)
    name, content = ("table.csv", as_csv(rows)) if carrier == "csv" else ("table.xlsx", as_xlsx(rows)[1])
    view = preview(client, case, content, name)
    [column] = asked(view)
    assert column == {"header_row": 1, "column": 5, "heading": "对方", "rows": 5, "waiting": 1, "use": None}
    member = view["table_summary"]["documents"][0]["member_path"]
    case = make_case("SYN-2")
    _first, second = answered(client, case, name, content, use, member=member)
    [column] = asked(second)
    assert (column["use"], column["waiting"]) == (use, sum(mark for *_party, mark in expected))
    assert booked(client, case, 7) == [(number, who, bool(mark)) for number, who, mark in expected]


# Cell by cell, as the rule reads such a column; the cell nobody can split is kept whole as the name and asks.
BY_CELL = [(A, "", False), ("", "虚构乙", False), ("", "", False), ("", "", False), (B, "虚构丙", False), (C, "", False), ("", TWO, True)]


def test_without_an_answer_every_row_counts_and_the_cell_nobody_can_split_asks(client, make_case):
    case = make_case()
    complete(client, case, preview(client, case, as_csv(table(["对方"], MIXED))), ready=True)
    assert booked(client, case, 7) == BY_CELL


def test_the_answer_fills_and_never_replaces_what_a_rule_reads(client, make_case):
    rows = table(["对方账号", "对方"], [[A, A], ["", B], [A, C], [C, "虚构丙"], ["无", C]])
    case = make_case()
    first, second = answered(client, case, "table.csv", as_csv(rows), "account", column=6)
    assert asked(first)[0]["waiting"] == 4
    # Another number beside the one read, and words among the accounts, go on asking.
    assert booked(client, case, 5) == [(A, "", False), (B, "", False), (A, "", True), (C, "", True), (C, "", False)]
    assert asked(second)[0]["waiting"] == 2
    [row] = db.q_raw("select details_json from import_records where case_id=? and source_row=4", [case])
    assert "不同的号码" in json.loads(json.loads(row["details_json"])[MARK])["reason"]
    case = make_case("SYN-2")
    _first, second = answered(client, case, "table.csv", as_csv(rows), "none", column=6)
    assert booked(client, case, 5) == [(A, "", False), ("", "", False), (A, "", False), (C, "", False), ("无", "", False)]


@pytest.mark.parametrize("headings, cells, answers, expected", [
    # A short number or one that shows its end is an account in a column of accounts, as under 对方账号.
    (["对方"], [["1234"], ["*0011"], ["账号:" + A], ["虚构店2号"]], {5: "account"}, [("1234", "", 0), ("*0011", "", 0), (A, "", 0), ("", "", 1)]),
    (["对方资金账号", "往来方信息"], [[A, A], [A, B], ["", C]], {5: "account", 6: "account"}, [(A, "", 0), ("", "", 1), (C, "", 0)]),
    # The cell nobody can split asks until its own column is answered, though the other column fills what it lacks.
    (["对方", "往来方信息"], [[A, A], [TWO, C]], {6: "account"}, [(A, "", 0), (C, TWO, 1)]),
    (["对方资金账号", "往来方信息"], [[A, A], [A, B], ["", C]], {6: "account", 5: "account"}, [(A, "", 0), ("", "", 1), (C, "", 0)]),
    (["对方资金账号", "往来方信息"], [["虚构甲", "虚构甲"], ["虚构甲", "虚构乙"], ["", "虚构丙"]], {5: "name", 6: "name"},
     [("", "虚构甲", 0), ("", "", 1), ("", "虚构丙", 0)]),
    (["对方资金账号", "往来方信息"], [[A, B + " 虚构乙"], [A, "虚构乙"], [A + " 虚构甲", "虚构乙"]], {5: "both", 6: "both"},
     [("", "", 1), (A, "虚构乙", 0), ("", "", 1)]),
    (["对方户名", "对方"], [["虚构甲", "虚构乙"], ["虚构甲", A], ["虚构甲", A + " 虚构乙"], ["虚构甲", A + " 虚构甲"], ["虚*甲", A + " 虚构甲"]], {6: "both"},
     [("", "虚构甲", 1), (A, "虚构甲", 0), ("", "虚构甲", 1), (A, "虚构甲", 0), (A, "虚*甲", 0)]),
    (["对方账号", "对方"], [[A, B + " 虚构乙"], [A, A + " 虚构甲"], [A, B], ["", B + " 虚构乙"]], {6: "both"},
     [(A, "", 1), (A, "虚构甲", 0), (A, "", 1), (B, "虚构乙", 0)]),
    (["对方账号", "对方户名", "对方"], [[A, "虚构甲", B], [A, "虚构甲", "虚构乙"], ["", "虚构甲", A], [A, "", "虚构甲"]], {7: "both"},
     [(A, "虚构甲", 1), (A, "虚构甲", 1), (A, "虚构甲", 0), (A, "虚构甲", 0)]),
])
def test_a_cell_that_contradicts_the_row_fills_nothing_and_asks(client, make_case, headings, cells, answers, expected):
    case = make_case()
    view = preview(client, case, as_csv(table(headings, cells)))
    second = reread(client, case, view, party_columns=[item for column, use in answers.items() for item in says(use, column=column)])
    assert second.status_code == 200, second.text
    complete(client, case, second.json(), ready=True)
    assert booked(client, case, len(cells)) == [(number, who, bool(mark)) for number, who, mark in expected]


def test_a_thousand_rows_take_one_answer(client, make_case):
    cells = [[f"60009900000{n:08d}"] if n % 3 == 0 else [f"虚构{'甲乙丙丁戊己庚辛壬癸'[n % 10]}公司"] if n % 3 == 1 else [""] for n in range(1000)]
    case = make_case()
    first, second = answered(client, case, "table.csv", as_csv(table(["对方"], cells)), "both")
    assert (asked(first)[0]["waiting"], asked(second)[0]["waiting"]) == (667, 0)
    assert booked(client, case, 1000) == [
        (cell, "", False) if n % 3 == 0 else ("", cell, False) for n, [cell] in enumerate(cells)]


def test_leaving_the_answer_out_takes_it_back_and_a_wrong_place_is_refused(client, make_case):
    case = make_case()
    view = preview(client, case, as_csv(table(["对方"], MIXED)))
    second = reread(client, case, view, party_columns=says("both")).raise_for_status().json()
    # Without the field the answer goes on; an empty list takes it back.
    third = reread(client, case, second).raise_for_status().json()
    assert asked(third)[0]["use"] == "both"
    fourth = reread(client, case, third, party_columns=[]).raise_for_status().json()
    assert (asked(fourth)[0]["use"], asked(fourth)[0]["waiting"]) == (None, 1)
    for wrong in (says("both", column=2), says("name", column=4), says("both", header_row=2), says("both", member="other.csv")):
        refused = reread(client, case, fourth, party_columns=wrong)
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, "party_columns_invalid"), refused.text
    twice = reread(client, case, fourth, party_columns=[*says("both"), *says("name")])
    assert twice.status_code == 422
    complete(client, case, fourth, ready=True)
    assert booked(client, case, 7) == BY_CELL


def test_naming_the_column_in_the_mapping_ends_the_answer(client, make_case):
    case = make_case()
    view = preview(client, case, as_csv(table(["对方"], [[A], ["虚构乙"]])))
    second = reread(client, case, view, party_columns=says("none")).raise_for_status().json()
    third = reread(client, case, second, {**second["mapping"], "counter_name": "对方"}).raise_for_status().json()
    assert not asked(third)
    complete(client, case, third, ready=True)
    assert booked(client, case, 2) == [("", A, False), ("", "虚构乙", False)]


def test_a_workbook_of_two_sheets_waits_and_each_sheet_has_its_own_question(client, make_case):
    import openpyxl

    book = openpyxl.Workbook()
    for sheet, rows in ((book.active, table(["对方"], [[A], ["虚构乙"]])), (book.create_sheet("二"), [
            [str(cell).replace("2024-", "2025-") for cell in row] for row in table(["对方"], [["虚构丙"], [B]])])):
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    case = make_case()
    view = preview(client, case, out.getvalue(), "two.xlsx")
    assert view["automatic"] is False
    places = [document["member_path"] for document in view["table_summary"]["documents"]]
    assert len(asked(view)) == len(places) == 2
    second = reread(client, case, view, party_columns=[*says("both", member=places[0]), *says("none", member=places[1])]).raise_for_status().json()
    assert [(column["use"], column["waiting"]) for column in asked(second)] == [("both", 0), ("none", 0)]
    complete(client, case, second, ready=True)
    rows = db.q_raw("select payer_account,payer_name,payee_account,payee_name from flows where case_id=? order by trade_time", [case])
    assert [tuple(row.values())[:2] if n % 2 == 0 else tuple(row.values())[2:] for n, row in enumerate(rows)] == [
        (A, ""), ("", "虚构乙"), ("", ""), ("", "")]


@pytest.mark.parametrize("carrier", ["csv", "xlsx"])
@pytest.mark.parametrize("heading", ["对方资金账号", "往来方信息"])
def test_a_column_no_rule_reads_takes_the_same_answer(client, make_case, carrier, heading):
    cells = [[A], ["虚构乙"], [""], [B + " 虚构丙"]]
    name, content = ("table.csv", as_csv(table([heading], cells))) if carrier == "csv" else ("table.xlsx", as_xlsx(table([heading], cells))[1])
    case = make_case()
    view = preview(client, case, content, name)
    [column] = asked(view)
    assert (column["heading"], column["waiting"], column["use"]) == (heading, 3, None)
    member = view["table_summary"]["documents"][0]["member_path"]
    second = reread(client, case, view, party_columns=says("both", member=member)).raise_for_status().json()
    assert asked(second)[0]["waiting"] == 0
    complete(client, case, second, ready=True)
    assert booked(client, case, 4) == [(A, "", False), ("", "虚构乙", False), ("", "", False), (B, "虚构丙", False)]


def test_each_of_two_open_columns_has_its_own_question(client, make_case):
    rows = table(["对方资金账号", "往来方信息", "对方"], [[A, "虚构甲", "虚构甲"], [B, "虚构乙", B], ["", C, "虚构丙"]])
    case = make_case()
    view = preview(client, case, as_csv(rows))
    assert [(column["heading"], column["waiting"]) for column in asked(view)] == [("对方资金账号", 2), ("往来方信息", 3), ("对方", 3)]
    second = reread(client, case, view, party_columns=[*says("account"), *says("none", column=6), *says("name", column=7)]).raise_for_status().json()
    assert [(column["use"], column["waiting"]) for column in asked(second)] == [("account", 0), ("none", 0), ("name", 0)]
    complete(client, case, second, ready=True)
    assert booked(client, case, 3) == [(A, "虚构甲", False), (B, B, False), ("", "虚构丙", False)]


def test_a_finished_import_takes_the_answer_and_keeps_it_when_reviewed_again(client, make_case):
    """What the import dialog offers after booking: the earlier batch stays until the new reading is confirmed, then it is replaced."""
    def review(view):
        return client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply", json={
            "manual_review": True, "ready_revision": view["ready_evidence"]["revision"], "preview_only": True}).raise_for_status().json()["preview"]

    case = make_case()
    view = preview(client, case, as_csv(table(["对方"], MIXED)), "table.csv")
    assert view["automatic"] is True
    complete(client, case, view, ready=True)
    told = reread(client, case, review(view), party_columns=says("both")).raise_for_status().json()
    assert booked(client, case, 7) == BY_CELL
    complete(client, case, told, ready=True)
    both = [(A, "", False), ("", "虚构乙", False), ("", "", False), ("", "", False), (B, "虚构丙", False), (C, "", False), ("", "", True)]
    assert booked(client, case, 7) == both
    again = review(told)
    assert (asked(again)[0]["use"], asked(again)[0]["waiting"]) == ("both", 1)
    turned = reread(client, case, again, party_columns=says("none")).raise_for_status().json()
    complete(client, case, turned, ready=True)
    assert booked(client, case, 7) == [("", "", False)] * 7
    assert db.q_raw("select count(*) n from import_source_operations where case_id=? and active", [case]) == [{"n": 1}]


@pytest.mark.parametrize("heading", ["对方单位账号", "交易对手本次完整账号", "对手方账户(卡号)", "对方账号号码"])
@pytest.mark.parametrize("carrier", [as_csv, as_xlsx], ids=["csv", "xlsx"])
def test_an_upload_reads_the_other_party_in_either_file_type(client, make_case, carrier, heading):
    """What the heading says holds in a CSV, whose profile sorts accounts from cards, as in a workbook."""
    rows = table([heading], [[A], [B], [""], [C]])
    name, raw = ("table.csv", as_csv(rows)) if carrier is as_csv else as_xlsx(rows)
    view = preview(client, make_case(), raw, name)
    assert asked(view) == [] and view["mapping"]["counter_account"] == heading
