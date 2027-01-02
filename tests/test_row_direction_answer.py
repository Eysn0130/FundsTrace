"""A row whose direction its original leaves open counts once the user says in or out, and only then.

The answer is given for one original row, is changed and taken back at will, and stays through a new reading of the
file and a case package. All values are synthetic.
"""
import io
import json
import pathlib
import time
import zipfile
from decimal import Decimal

import openpyxl
import pytest

from app import analysis_snapshot, mirror_pairs, originals, source_ledger, table_import
from app.services import imports, upgrade_reread
from test_automatic_table_import import preview
from test_cross_source_support import register
from test_direction_values import reread, values
from test_folder_evidence import complete
from test_ledger_mirror_pairs import HEAD as LEDGER, listing
from test_mirror_pending_groups import decide
from test_upgrade_reread import upgrade_amounts

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,币种,交易流水号,摘要"
OWN, OTHER = "6222000000000018", "6222000000000026"


def line(day, flag, amount, balance=""):
    return f"2026-03-0{day} 10:00:00,{OWN},合成甲,{OTHER},合成乙,{flag},{amount},{balance},CNY,SYN{day},转账"


def table(*rows):
    return "\n".join((HEAD, line(1, "进", "100.00"), *rows, line(9, "出", "20.00"), "")).encode()


OPEN = {"no direction": line(2, "", "50.00"), "unknown flag": line(2, "x", "50.00"), "minus against the flag": line(2, "进", "-50.00")}


@pytest.fixture
def opened(client, make_case):
    def load(content, name="a.csv"):
        case = int(make_case(f"SYN answer {name} {time.monotonic_ns()}"))
        register(client, case, (name, content))
        return case
    return load


def source(database, case):
    return database.q_raw("select source_id from import_source_operations where case_id=? and active", [case])[0]["source_id"]


def ask(client, database, case, direction, row=3, member="table.csv"):
    return client.post(f"/api/v1/cases/{case}/imports/{source(database, case)}/row-directions",
                       json={"rows": [{"member_path": member, "source_row": row, "direction": direction}]})


def settle(client, database, case, direction, **place):
    started = ask(client, database, case, direction, **place)
    assert started.status_code == 200, started.text
    return finished(client, database, case, started.json()["import_id"])


def waited(database, new):
    for _ in range(1200):
        [job] = database.q_raw("select stage,error_code from import_sessions where import_id=?", [new])
        if job["stage"] in ("done", "error"):
            break
        time.sleep(0.05)
    return job


def finished(client, database, case, new):
    job = waited(database, new)
    assert (job["stage"], job["error_code"]) == ("done", None)
    assert source(database, case) == new
    return new


def state(client, database, case):
    """The counted rows, what the canvas would read, and what is still asked."""
    flows = sorted((row["payer_account"] == OWN, str(row["amount"])) for row in database.q_raw(
        "select payer_account,amount from effective_flows where case_id=?", [case]))
    stats = client.get("/api/stats", params={"case_id": case}).json()
    assert stats["flows"] == len(flows)
    return flows, len(source_ledger.open_questions(case))


BASE = [(False, "100.00"), (True, "20.00")]


@pytest.mark.parametrize("kind", OPEN)
def test_an_open_row_counts_as_the_user_says_until_he_takes_it_back(client, database, opened, kind):
    case = opened(table(OPEN[kind]))
    assert state(client, database, case) == (BASE, 1)
    for way, out in (("in", False), ("out", True), ("in", False)):
        settle(client, database, case, way)
        assert state(client, database, case) == (sorted([*BASE, (out, "50.00")]), 0)
        # The counted record still stands on its own original row.
        [row] = database.q_raw("""select r.source_row,r.details_json from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
            where f.case_id=? and f.amount=50""", [case])
        assert row["source_row"] == 3 and json.loads(json.loads(row["details_json"])["row_direction_answer"])["direction"] == way
        assert ask(client, database, case, way).status_code == 409  # nothing to change
    settle(client, database, case, None)
    assert state(client, database, case) == (BASE, 1)


def test_a_row_its_original_settles_takes_no_answer(client, database, opened):
    case = opened("\n".join((HEAD, line(1, "进", "100.00", "100.00"), line(2, "", "50.00", "50.00"), line(3, "出", "20.00", "30.00"), "")).encode())
    before = state(client, database, case)
    assert before[1] == 0
    for row in (2, 3, 4, 99):
        refused = ask(client, database, case, "in", row=row)
        assert refused.status_code == 409 and "row_direction_settled" in refused.text, refused.text
    assert state(client, database, case) == before


def test_a_minus_read_as_a_repayment_moves_as_the_user_says_and_back(client, database, opened):
    """The payments prove the spelling, so nothing is asked: the row names them, and the user may still say otherwise."""
    spent = [(1, "101.37"), (2, "233.58"), (3, "412.91")]
    repaid = [(4, "334.95"), (5, "646.49"), (6, "747.86")]
    case = opened("\n".join((HEAD, *(line(day, "出", amount) for day, amount in spent),
                             *(line(day, "进", f"-{amount}") for day, amount in repaid), "")).encode())
    ruled = sorted([*((True, amount) for _, amount in spent), *((False, amount) for _, amount in repaid)])
    assert state(client, database, case) == (ruled, 0)

    def shown():
        page = client.get(f"/api/v1/cases/{case}/imports/{source(database, case)}/review",
                          params={"member_path": "table.csv", "view": "all"}).json()
        return {item["source_row"]: (item.get("row_direction"), item["details"].get("sign_convention")) for item in page["items"]}
    way, note = shown()[5]
    assert way == {"direction": "in", "answered": False} and "第 5 行等于第 2、3 行付款的合计" in note
    assert shown()[2][0] is None and ask(client, database, case, "in", row=2).status_code == 409
    settle(client, database, case, "out", row=5)
    assert state(client, database, case) == (sorted([(True, "334.95") if row == (False, "334.95") else row for row in ruled]), 0)
    assert shown()[5][0] == {"direction": "out", "answered": True} and shown()[6][0] == {"direction": "in", "answered": False}
    settle(client, database, case, None, row=5)
    assert state(client, database, case) == (ruled, 0) and shown()[5] == (way, note)


@pytest.mark.parametrize("second_first", [False, True])
def test_a_repayment_two_files_hold_never_counts_both_ways(client, database, make_case, second_first):
    rows = [*(line(day, "出", amount) for day, amount in ((1, "101.37"), (2, "233.58"), (3, "412.91"))),
            *(line(day, "进", f"-{amount}") for day, amount in ((4, "334.95"), (5, "646.49"), (6, "747.86")))]
    case = int(make_case("SYN 两份文件同一笔"))
    register(client, case, ("a.csv", "\n".join((HEAD, *rows, "")).encode()))
    first, other = source(database, case), ("b.csv", "\n".join((HEAD, *rows, line(8, "出", "9.13"), "")).encode())

    def counted():
        return [way for way, amount in state(client, database, case)[0] if amount == "334.95"]
    if second_first:
        # The other file is there already: its copy would count on its own.
        register(client, case, other)
        refused = client.post(f"/api/v1/cases/{case}/imports/{first}/row-directions",
                              json={"rows": [{"member_path": "table.csv", "source_row": 5, "direction": "out"}]})
        assert refused.status_code == 409 and "row_direction_shared" in refused.text and "b.csv" in refused.text
        assert counted() == [False]
        return
    settle(client, database, case, "out", row=5)
    assert counted() == [True]
    register(client, case, other)
    assert counted() == [True]
    assert database.q_raw("select source_row from import_records where case_id=? and reason_code='direction_answered_elsewhere'",
                          [case]) == [{"source_row": 5}]


def test_a_file_imported_while_an_answer_runs_stops_it(client, database, make_case, monkeypatch):
    from app.services import import_row_direction_answer
    rows = [*(line(day, "出", amount) for day, amount in ((1, "101.37"), (2, "233.58"), (3, "412.91"))),
            *(line(day, "进", f"-{amount}") for day, amount in ((4, "334.95"), (5, "646.49"), (6, "747.86")))]
    case = int(make_case("SYN 改判途中又导入一份"))
    register(client, case, ("a.csv", "\n".join((HEAD, *rows, "")).encode()))
    first = source(database, case)
    register(client, case, ("b.csv", "\n".join((HEAD, *rows, line(8, "出", "9.13"), "")).encode()))
    before = state(client, database, case)
    # As if the other file had come after the answer was taken.
    monkeypatch.setattr(import_row_direction_answer, "_shared", lambda *_: None)
    started = client.post(f"/api/v1/cases/{case}/imports/{first}/row-directions",
                          json={"rows": [{"member_path": "table.csv", "source_row": 5, "direction": "out"}]})
    assert started.status_code == 200, started.text
    assert waited(database, started.json()["import_id"]) == {"stage": "error", "error_code": "row_direction_shared"}
    assert state(client, database, case) == before


@pytest.mark.parametrize("number,counted", [("", [True]), ("other", [False, True])])
def test_a_repayment_one_workbook_holds_twice_counts_as_answered(client, database, make_case, number, counted):
    rows = [*(line(day, "出", amount) for day, amount in ((1, "101.37"), (2, "233.58"), (3, "412.91"))),
            *(line(day, "进", f"-{amount}") for day, amount in ((4, "334.95"), (5, "646.49"), (6, "747.86")))]
    book = openpyxl.Workbook()
    book.active.title = "一"
    for sheet, more in ((book.active, []), (book.create_sheet("二"), [line(8, "出", "9.13")])):
        for at, text in enumerate((HEAD, *rows, *more)):
            sheet.append((text.replace("SYN", "OTHER") if number and sheet is not book.active and at else text).split(","))
    body = io.BytesIO()
    book.save(body)
    case = int(make_case("SYN 一本里两页同一笔"))
    complete(client, case, preview(client, case, body.getvalue(), "a.xlsx"), ready=True)

    def ways():
        return [way for way, amount in state(client, database, case)[0] if amount == "334.95"]
    assert ways() == [False] * len(counted)
    member = database.q_raw("select min(member_path) m from import_records where case_id=? and source_row=5 and disposition='imported'", [case])[0]["m"]
    settle(client, database, case, "out", row=5, member=member)
    assert ways() == counted
    settle(client, database, case, None, row=5, member=member)
    assert ways() == [False] * len(counted)


def test_an_answer_leaves_another_payment_of_its_day_and_amount_counted(client, database, make_case):
    rows = [line(day, "出", amount) for day, amount in ((1, "101.37"), (2, "233.58"), (3, "412.91"))]
    rows += [line(day, "进", f"-{amount}") for day, amount in ((4, "334.95"), (4, "334.95"), (5, "646.49"), (6, "747.86"))]
    # Days alone and no numbers: two repayments of one amount on one day, told apart by their text only.
    rows = [row.replace(" 10:00:00", "").replace("SYN" + row[9], "").replace("转账", f"第{at}笔") for at, row in enumerate(rows)]
    case = int(make_case("SYN 同日两笔同额"))
    register(client, case, ("a.csv", "\n".join((HEAD, *rows, "")).encode()))

    def ways():
        return sorted(way for way, amount in state(client, database, case)[0] if amount == "334.95")
    assert ways() == [False, False]
    settle(client, database, case, "out", row=5)
    assert ways() == [False, True]


def _packed(first, *more, columns=None, client=None, database=None, case=None):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("a.csv", "\n".join((HEAD, *first, "")))
        archive.writestr("b.csv", "\n".join((HEAD, *first, *more, "")))
    view = preview(client, case, packed.getvalue(), "a.zip")
    if columns:
        view = reread(client, case, view, direction_values=[
            entry for member in ("a.csv", "b.csv") for entry in values(columns, column=6, member=member)]).raise_for_status().json()
    complete(client, case, view, ready=True)


def _several(client, database, case, *rows):
    started = client.post(f"/api/v1/cases/{case}/imports/{source(database, case)}/row-directions", json={"rows": [
        {"member_path": member, "source_row": row, "direction": way} for member, row, way in rows]})
    return started if started.status_code != 200 else waited(database, started.json()["import_id"])


def test_an_answer_takes_the_copy_of_its_row_and_not_its_twin(client, database, make_case):
    """Two repayments alike in every cell, held twice in an archive: one of them moves otherwise, with its copy."""
    rows = [line(day, "出", amount) for day, amount in ((1, "101.37"), (2, "233.58"), (3, "412.91"))]
    rows += [line(day, "进", f"-{amount}") for day, amount in ((4, "334.95"), (4, "334.95"), (5, "646.49"), (6, "747.86"))]
    rows = [row.replace(" 10:00:00", "").replace("SYN" + row[9], "") for row in rows]
    case = int(make_case("SYN 压缩包里各两笔"))
    _packed(rows, line(8, "出", "9.13"), client=client, database=database, case=case)

    def ways():
        return sorted(way for way, amount in state(client, database, case)[0] if amount == "334.95")
    assert ways() == [False, False]
    for way, counted in (("out", [False, True]), (None, [False, False]), ("out", [False, True])):
        settle(client, database, case, way, row=5, member="a.csv")
        assert ways() == counted


def test_one_answer_is_given_changed_and_taken_back_for_every_copy(client, database, make_case):
    case = int(make_case("SYN 压缩包里各一笔"))
    _packed([line(2, "甲", "50.00"), line(3, "乙", "70.00")], line(8, "乙", "9.13"), columns={"甲": "in", "乙": "out"},
            client=client, database=database, case=case)

    def ways():
        return [way for way, amount in state(client, database, case)[0] if amount == "50.00"]
    assert ways() == [False]
    refused = _several(client, database, case, ("a.csv", 2, "out"), ("b.csv", 2, "in"))
    assert refused.status_code == 422 and ways() == [False]
    assert _several(client, database, case, ("a.csv", 2, "out"), ("b.csv", 2, "out"))["stage"] == "done" and ways() == [True]
    for way, counted in (("in", [False]), ("out", [True]), (None, [False])):
        assert _several(client, database, case, ("a.csv", 2, way))["stage"] == "done"
        assert ways() == counted


def test_an_answer_that_joined_a_stated_print_can_be_taken_back_and_not_turned(client, database, make_case):
    """b.csv prints 进 for the payment a.csv leaves open."""
    spent = [line(1, "进", "100.00"), line(2, "出", "20.00")]
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("a.csv", "\n".join((HEAD, *spent, line(3, "", "50.00"), "")))
        archive.writestr("b.csv", "\n".join((HEAD, *spent, line(3, "进", "50.00"), line(8, "出", "9.13"), "")))
    case = int(make_case("SYN 一处写明一处没写"))
    complete(client, case, preview(client, case, packed.getvalue(), "a.zip"), ready=True)

    def ways():
        return [way for way, amount in state(client, database, case)[0] if amount == "50.00"]
    at_first = _several(client, database, case, ("a.csv", 4, "out"))
    assert at_first == {"stage": "error", "error_code": "row_direction_opposed"} and ways() == [False]
    settle(client, database, case, "in", row=4, member="a.csv")
    assert ways() == [False]
    refused = _several(client, database, case, ("a.csv", 4, "out"))
    assert refused.status_code == 409 and "row_direction_opposed" in refused.text and ways() == [False]
    settle(client, database, case, None, row=4, member="a.csv")
    assert ways() == [False]


def _one_answer(client, database, case, name, row, way):
    held = database.q_raw("""select p.source_id from import_sources p join import_source_operations o on o.case_id=p.case_id
        and o.source_id=p.source_id and o.active where p.case_id=? and p.filename=?""", [case, name])[0]["source_id"]
    started = client.post(f"/api/v1/cases/{case}/imports/{held}/row-directions",
                          json={"rows": [{"member_path": "table.csv", "source_row": row, "direction": way}]})
    return started if started.status_code != 200 else waited(database, started.json()["import_id"])


def test_a_payment_and_its_return_under_one_number_are_both_answered_in_an_archive(client, database, make_case):
    case = int(make_case("SYN 一个流水号两笔"))
    leg = line(5, "", "50.00")
    _packed([line(1, "进", "100.00"), line(2, "出", "20.00"), line(5, "出", "50.00"), leg], line(8, "出", "9.13"),
            client=client, database=database, case=case)

    def ways():
        return sorted(way for way, amount in state(client, database, case)[0] if amount == "50.00")
    assert ways() == [True]
    assert _several(client, database, case, ("a.csv", 5, "in"))["stage"] == "done" and ways() == [False, True]
    assert _several(client, database, case, ("b.csv", 5, "in"))["stage"] == "done" and ways() == [False, True]


def test_a_second_payment_waiting_beside_the_answered_one_is_released(client, database, make_case):
    """Days alone, no numbers. b.csv holds the payment of a.csv and another of its day and amount."""
    case = int(make_case("SYN 另有一笔同额"))
    plain = lambda day, flag, amount: line(day, flag, amount).replace(" 10:00:00", "").replace(f"SYN{day}", "")
    for name, more in (("a.csv", []), ("b.csv", [plain(2, "甲", "50.00")])):
        rows = [plain(2, "甲", "50.00"), *more, plain(3, "乙", "70.00")]
        view = preview(client, case, "\n".join((HEAD, *rows, "")).encode(), name)
        complete(client, case, reread(client, case, view, direction_values=values(
            {"甲": "in", "乙": "out"}, column=6)).raise_for_status().json(), ready=True)
        if name == "a.csv":
            settle(client, database, case, "out", row=2)

    def ways():
        return sorted(way for way, amount in state(client, database, case)[0] if amount == "50.00")
    assert ways() == [True]
    assert _one_answer(client, database, case, "b.csv", 2, "out")["stage"] == "done" and ways() == [True]
    assert _one_answer(client, database, case, "b.csv", 3, "in")["stage"] == "done" and ways() == [False, True]


def test_the_second_of_two_answered_payments_is_not_told_the_opposite_in_a_later_file(client, database, make_case):
    case = int(make_case("SYN 两笔都改判"))
    rows = [line(day, flag, amount).replace(" 10:00:00", "").replace(f"SYN{day}", "") for day, flag, amount in (
        (2, "甲", "50.00"), (2, "甲", "50.00"), (3, "乙", "70.00"))]
    for name, more in (("a.csv", []), ("b.csv", [line(8, "乙", "9.13")])):
        view = preview(client, case, "\n".join((HEAD, *rows, *more, "")).encode(), name)
        complete(client, case, reread(client, case, view, direction_values=values(
            {"甲": "in", "乙": "out"}, column=6)).raise_for_status().json(), ready=True)
        if name == "a.csv":
            settle(client, database, case, "out", row=2)
            settle(client, database, case, "out", row=3)

    def ways():
        return sorted(way for way, amount in state(client, database, case)[0] if amount == "50.00")
    assert ways() == [True, True]
    assert _one_answer(client, database, case, "b.csv", 2, "out")["stage"] == "done" and ways() == [True, True]
    assert _one_answer(client, database, case, "b.csv", 3, "in") == {"stage": "error", "error_code": "row_direction_shared"}
    assert ways() == [True, True]


def test_a_receipt_without_a_number_does_not_stand_for_the_numbered_print(client, database, make_case):
    case = int(make_case("SYN 另一行没有流水号"))
    bare = line(5, "进", "50.00").replace("SYN5", "")
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("a.csv", "\n".join((HEAD, line(1, "进", "100.00"), line(5, "", "50.00"), bare, "")))
        archive.writestr("b.csv", "\n".join((HEAD, line(1, "进", "100.00"), line(5, "进", "50.00"), line(8, "出", "9.13"), "")))
    complete(client, case, preview(client, case, packed.getvalue(), "a.zip"), ready=True)
    before = state(client, database, case)
    assert _several(client, database, case, ("a.csv", 3, "out")) == {"stage": "error", "error_code": "row_direction_opposed"}
    assert state(client, database, case) == before


@pytest.mark.parametrize("stated_first", [True, False])
def test_a_direction_another_file_states_under_the_same_number_never_counts_beside_the_opposite_answer(
        client, database, make_case, stated_first):
    case = int(make_case("SYN 另一份写明"))
    rows = [line(1, "进", "100.00"), line(2, "出", "20.00")]
    stated = ("b.csv", "\n".join((HEAD, *rows, line(5, "进", "50.00"), line(8, "出", "9.13"), "")).encode())
    register(client, case, ("a.csv", "\n".join((HEAD, *rows, line(5, "", "50.00"), "")).encode()))

    def ways():
        return [way for way, amount in state(client, database, case)[0] if amount == "50.00"]
    if stated_first:
        register(client, case, stated)
        assert _one_answer(client, database, case, "a.csv", 4, "out") == {"stage": "error", "error_code": "row_direction_shared"}
        assert ways() == [False]
        return
    assert _one_answer(client, database, case, "a.csv", 4, "out")["stage"] == "done"
    register(client, case, stated)
    assert ways() == [True]
    assert database.q_raw("select source_row from import_records where case_id=? and reason_code='direction_answered_elsewhere'",
                          [case]) == [{"source_row": 4}]


def test_a_row_waiting_for_an_answer_elsewhere_is_not_told_the_opposite(client, database, make_case):
    case = int(make_case("SYN 待核的一份"))
    for name, more in (("a.csv", []), ("b.csv", [line(8, "乙", "9.13")])):
        view = preview(client, case, "\n".join((HEAD, line(2, "甲", "50.00"), line(3, "乙", "70.00"), *more, "")).encode(), name)
        complete(client, case, reread(client, case, view, direction_values=values(
            {"甲": "in", "乙": "out"}, column=6)).raise_for_status().json(), ready=True)
        if name == "a.csv":
            settle(client, database, case, "out", row=2)
    before = state(client, database, case)[0]
    second = database.q_raw("""select r.source_id from import_records r join import_source_operations o on o.case_id=r.case_id
        and o.source_id=r.source_id and o.active where r.case_id=? and r.reason_code='direction_answered_elsewhere'""", [case])[0]["source_id"]
    started = client.post(f"/api/v1/cases/{case}/imports/{second}/row-directions",
                          json={"rows": [{"member_path": "table.csv", "source_row": 2, "direction": "in"}]})
    assert waited(database, started.json()["import_id"]) == {"stage": "error", "error_code": "row_direction_shared"}
    assert state(client, database, case)[0] == before


def test_an_answer_counts_a_row_once_held_for_another_file_that_is_gone(client, database, make_case):
    def load(name, *more):
        view = preview(client, case, "\n".join((HEAD, line(2, "甲", "50.00"), line(3, "乙", "70.00"), *more, "")).encode(), name)
        complete(client, case, reread(client, case, view, direction_values=values(
            {"甲": "in", "乙": "out"}, column=6)).raise_for_status().json(), ready=True)

    def ways():
        return [way for way, amount in state(client, database, case)[0] if amount == "50.00"]
    case = int(make_case("SYN 前一份已撤回"))
    load("a.csv")
    settle(client, database, case, "out", row=2)
    first = source(database, case)
    load("b.csv", line(8, "乙", "9.13"))
    assert ways() == [True]
    batch = database.q_raw("select batch_id from import_source_operations where case_id=? and source_id=?", [case, first])[0]["batch_id"]
    assert client.delete(f"/api/batches/{batch}", params={"case_id": case}).status_code == 200
    # The answer went with its file: the row counts as its own direction words read.
    assert ways() == [False]
    settle(client, database, case, "out", row=2)
    assert ways() == [True]


def test_a_file_with_a_copy_held_for_an_answer_is_read_again_after_an_update(client, database, make_case, monkeypatch):
    rows = [*(line(day, "出", amount) for day, amount in ((1, "101.37"), (2, "233.58"), (3, "412.91"))),
            *(line(day, "进", f"-{amount}") for day, amount in ((4, "334.95"), (5, "646.49"), (6, "747.86")))]
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("a.csv", "\n".join((HEAD, *rows, "")))
        archive.writestr("b.csv", "\n".join((HEAD, *rows, line(8, "出", "9.13"), "")))
    case = int(make_case("SYN 改判后升级重读"))
    complete(client, case, preview(client, case, packed.getvalue(), "a.zip"), ready=True)
    settle(client, database, case, "out", row=5, member="a.csv")
    before = state(client, database, case)[0]
    assert (True, "334.95") in before and (False, "334.95") not in before
    upgrade_amounts(monkeypatch, {("amount", Decimal("9.13")): Decimal("9.14")})
    upgrade_reread.reread_case(case)
    assert state(client, database, case)[0] == sorted([*(flow for flow in before if flow[1] != "9.13"), (True, "9.14")])


def test_one_answer_leaves_the_other_rows_open(client, database, opened):
    case = opened(table(line(2, "", "50.00"), line(3, "", "70.00")))
    assert state(client, database, case) == (BASE, 2)
    settle(client, database, case, "in", row=4)
    assert state(client, database, case) == (sorted([*BASE, (False, "70.00")]), 1)
    settle(client, database, case, "out", row=3)
    assert state(client, database, case) == (sorted([*BASE, (False, "70.00"), (True, "50.00")]), 0)
    settle(client, database, case, None, row=4)
    assert state(client, database, case) == (sorted([*BASE, (True, "50.00")]), 1)


def test_an_answer_stays_through_a_case_package(client, database, opened):
    case = opened(table(OPEN["minus against the flag"]))
    settle(client, database, case, "out")
    package = client.get(f"/api/cases/{case}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("a.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert state(client, database, int(restored.json()["case_id"])) == (sorted([*BASE, (True, "50.00")]), 0)


def test_an_answer_stays_through_a_new_reading_of_the_file(client, database, opened, monkeypatch):
    case = opened(table(OPEN["no direction"]))
    settle(client, database, case, "in")
    old = source(database, case)
    upgrade_amounts(monkeypatch, {("amount", Decimal("100.00")): Decimal("110.00")})
    outcome = upgrade_reread.reread_case(case)
    assert source(database, case) != old, outcome
    assert state(client, database, case) == ([(False, "110.00"), (False, "50.00"), (True, "20.00")], 0)
    settle(client, database, case, "out")
    assert state(client, database, case) == ([(False, "110.00"), (True, "20.00"), (True, "50.00")], 0)


def test_two_rows_take_their_directions_in_one_go(client, database, opened):
    case = opened(table(line(2, "", "50.00"), line(3, "x", "70.00")))
    started = client.post(f"/api/v1/cases/{case}/imports/{source(database, case)}/row-directions", json={"rows": [
        {"member_path": "table.csv", "source_row": 3, "direction": "in"},
        {"member_path": "table.csv", "source_row": 4, "direction": "out"}]})
    assert started.status_code == 200, started.text
    finished(client, database, case, started.json()["import_id"])
    assert state(client, database, case) == (sorted([*BASE, (False, "50.00"), (True, "70.00")]), 0)


def shown(client, case):
    """What the pages, the workbook and the canvas say of the rows that wait."""
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    workbook = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case}).content))
    listed = [[cell.value for cell in row] for row in workbook["收付待定"]][1:] if "收付待定" in workbook.sheetnames else []
    [own] = [node for node in client.get("/api/graph", params={"case_id": case}).json()["nodes"] if node["account"] == OWN]
    rows = client.get(f"/api/v1/cases/{case}/row-directions").json()["items"]
    return (stats.get("undecided_rows", []), stats.get("answered_rows", 0), [(row[2], row[4], row[5]) for row in listed],
            own.get("open_rows") and (own["open_rows"]["cnt"], own["open_rows"]["amount_totals"]),
            [(row["source_row"], row["amount"], row["direction"]) for row in rows])


def test_open_rows_are_listed_with_their_amounts_until_they_are_answered(client, database, opened):
    case = opened(table(line(2, "", "50.00"), line(4, "进", "-30.00")))
    flows = [row["id"] for row in database.q_raw("select id from effective_flows where case_id=?", [case])]
    assert client.post("/api/track", json={"case_id": case, "canvas_id": 0, "flow_ids": flows}).status_code == 200
    assert shown(client, case) == (
        [{"currency": "CNY", "count": 2, "amount": "80.00"}], 0, [(3, "50.00", "CNY"), (4, "30.00", "CNY")],
        (2, [{"currency": "CNY", "amount": "80.00"}]), [(3, "50.00", None), (4, "30.00", None)])
    settle(client, database, case, "out")
    assert shown(client, case) == (
        [{"currency": "CNY", "count": 1, "amount": "30.00"}], 1, [(4, "30.00", "CNY")],
        (1, [{"currency": "CNY", "amount": "30.00"}]), [(4, "30.00", None), (3, "50.00", "out")])
    settle(client, database, case, "in", row=4)
    assert shown(client, case) == ([], 2, [], None, [(3, "50.00", "out"), (4, "30.00", "in")])
    # The canvas still holds the rows it was given, by way of the import that replaced their source.
    assert database.q_raw("""select count(*) n from tracked_flows t join effective_flows f on f.case_id=t.case_id and f.id=t.flow_id
        where t.case_id=?""", [case])[0]["n"] == 2


def test_an_answered_row_is_drawn_where_the_rest_of_its_import_is(client, database, opened):
    case = opened(table(line(2, "", "50.00"), line(3, "进", "70.00"), line(4, "进", "90.00")))
    chosen = client.post("/api/canvases/save", json={"case_id": case, "name": "部分", "snapshot": {}}).json()["canvas_id"]
    flows = [row["id"] for row in database.q_raw("select id from effective_flows where case_id=? order by id", [case])]
    for canvas, ids in ((0, flows), (chosen, flows[:1])):
        assert client.post("/api/track", json={"case_id": case, "canvas_id": canvas, "flow_ids": ids}).status_code == 200

    def drawn():
        return [sorted(edge["total"] for edge in client.get("/api/graph", params={"case_id": case, "canvas_id": canvas}).json()["edges"])
                for canvas in (0, chosen)]

    first = drawn()
    settle(client, database, case, "in")
    whole, part = first
    assert [sum(map(float, edges)) for edges in drawn()] == [sum(map(float, whole)) + 50, sum(map(float, part))]
    settle(client, database, case, None)
    assert drawn() == first


def test_a_row_answer_keeps_the_main_account_the_user_set(client, database, opened):
    case = opened(table(line(2, "", "50.00")))
    before = database.q_raw("select account,source from main_accounts where case_id=? order by account", [case])
    settle(client, database, case, "in")
    assert database.q_raw("select account,source from main_accounts where case_id=? order by account", [case]) == before


def test_a_row_of_an_archive_takes_its_direction(client, database, make_case):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("a.csv", table(line(2, "", "50.00")))
        archive.writestr("b.csv", table(line(3, "", "70.00")).replace(b"100.00", b"101.00").replace(b"20.00", b"21.00"))
    case = int(make_case("SYN answer in an archive"))
    complete(client, case, preview(client, case, packed.getvalue(), "a.zip"), ready=True)
    rows = client.get(f"/api/v1/cases/{case}/row-directions").json()["items"]
    assert [row["amount"] for row in rows] == ["50.00", "70.00"]
    before = state(client, database, case)[0]
    settle(client, database, case, "out", row=rows[1]["source_row"], member=rows[1]["member_path"])
    assert state(client, database, case) == (sorted([*before, (True, "70.00")]), 1)


def test_an_answer_goes_before_what_was_said_of_the_whole_column(client, database, make_case):
    case = int(make_case("SYN answer beside a column"))
    view = preview(client, case, table(line(2, "甲", "50.00"), line(3, "甲", "70.00"), line(4, "甲", "80.00")))
    view = reread(client, case, view, direction_values=values({"甲": "in"}, column=6)).raise_for_status().json()
    complete(client, case, view, ready=True)
    settled = [(False, "50.00"), (False, "70.00"), (False, "80.00")]
    assert state(client, database, case) == (sorted([*BASE, *settled]), 0)
    settle(client, database, case, "out")   # The first row of that word, which the column's own list names.
    assert state(client, database, case) == (sorted([*BASE, *settled[1:], (True, "50.00")]), 0)
    review = client.get(f"/api/v1/cases/{case}/imports/{source(database, case)}/review", params={"member_path": "table.csv"}).json()
    assert [row.get("row_direction") for row in review["items"]][:4] == [
        None, {"direction": "out", "answered": True}, *[{"direction": "in", "answered": False}] * 2]
    settle(client, database, case, None)
    assert state(client, database, case) == (sorted([*BASE, *settled]), 0)


def test_an_answer_needs_the_file_it_is_about(client, database, opened):
    case = opened(table(OPEN["no direction"]))
    package = client.get(f"/api/cases/{case}/export").content
    restored = int(client.post("/api/cases/import", files={"file": ("a.fundcase", package)}).json()["case_id"])
    assert client.get(f"/api/v1/cases/{restored}/row-directions").json()["total"] == 1
    refused = ask(client, database, restored, "in")
    assert refused.status_code == 404 and "原件未留存" in refused.text, refused.text


def test_a_stop_in_between_leaves_the_former_import_as_it_was(client, database, opened, monkeypatch):
    case = opened(table(OPEN["no direction"]))
    before, old = state(client, database, case), source(database, case)
    real = table_import.table_amount_sign.decide
    monkeypatch.setattr(table_import.table_amount_sign, "decide", lambda *args, **kwargs: (_ for _ in ()).throw(MemoryError()))
    started = ask(client, database, case, "in")
    assert started.status_code == 200, started.text
    assert waited(database, started.json()["import_id"])["stage"] == "error"
    monkeypatch.setattr(table_import.table_amount_sign, "decide", real)
    assert (state(client, database, case), source(database, case)) == (before, old)
    settle(client, database, case, "in")
    assert state(client, database, case) == (sorted([*BASE, (False, "50.00")]), 0)


class _Unstarted:
    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass


@pytest.mark.parametrize("first,then", [(None, "in"), ("out", "in"), ("out", None)])
@pytest.mark.parametrize("updated", [False, True])
def test_an_answer_the_program_stopped_on_is_given_at_the_next_start(client, database, opened, monkeypatch, updated, first, then):
    case = opened(table(line(2, "", "50.00")))
    if first:
        settle(client, database, case, first)
    with monkeypatch.context() as stopped:
        stopped.setattr(imports.threading, "Thread", _Unstarted)
        started = ask(client, database, case, then)
    assert started.status_code == 200, started.text
    new = started.json()["import_id"]
    [row] = database.q_raw("select request_json from import_sessions where import_id=?", [new])
    request = json.loads(row["request_json"])
    if updated:
        request[imports._CODE_IDENTITY_KEY] = "another program"
    database.x("update import_sessions set owner_token='previous process',request_json=? where import_id=?", [json.dumps(request), new])
    imports.recover_interrupted()
    job = waited(database, new)
    assert (job["stage"], job["error_code"]) == ("done", None)
    [item] = client.get(f"/api/v1/cases/{case}/row-directions").json()["items"]
    assert (item["source_row"], item["direction"]) == (3, then)


def test_answering_again_and_again_keeps_the_first_reading_and_the_last(client, database, opened, monkeypatch):
    case = opened(table(line(2, "", "50.00")))
    origin = source(database, case)

    def kept():
        ids = {row["import_id"] for row in database.q_raw("select import_id from import_sessions where case_id=?", [case])}
        for table_name in ("import_sources", "import_records", "import_source_operations"):
            assert {row["source_id"] for row in database.q_raw(f"select distinct source_id from {table_name} where case_id=?", [case])} == ids
        return ids

    for way in ("in", "out", None, "in"):
        settle(client, database, case, way)
        assert kept() == {origin, source(database, case)}
        with database.transaction() as connection:  # The next start has nothing to build again.
            assert source_ledger._is_marked(source_ledger._index_marks(connection, case)[case], source_ledger._index_facts(connection, case)[case])
    package = client.get(f"/api/cases/{case}/export")
    restored = client.post("/api/cases/import", files={"file": ("a.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    [item] = client.get(f"/api/v1/cases/{restored.json()['case_id']}/row-directions").json()["items"]
    assert item["direction"] == "in"
    # Where a package could not hold two journals, the current one alone stays.
    monkeypatch.setattr(upgrade_reread, "PACKAGE_SAFE_RECORDS", 5)
    settle(client, database, case, "out")
    assert kept() == {source(database, case)}


def test_a_package_whose_open_row_states_no_amount_is_refused(client, database, opened):
    case = opened(table(line(2, "", "50.00")))
    [row] = database.q_raw("""select source_id,record_no,details_json from import_records
        where case_id=? and contains(details_json,'row_direction_open')""", [case])
    details = json.loads(row["details_json"])
    facts = json.loads(details["row_direction_open"])
    for amount in ("not a number", "NaN", "-1.00", "", 50):
        details["row_direction_open"] = json.dumps({**facts, "amount": amount})
        database.x("update import_records set details_json=? where case_id=? and source_id=? and record_no=?",
                   [json.dumps(details, ensure_ascii=False), case, row["source_id"], row["record_no"]])
        package = client.get(f"/api/cases/{case}/export").content
        assert client.post("/api/cases/import", files={"file": ("a.fundcase", package)}).status_code == 400
        # Read in place, such a row waits with its amount unknown.
        [listed] = client.get(f"/api/v1/cases/{case}/row-directions").json()["items"]
        assert (listed["amount"], listed["direction"]) == (None, None)


@pytest.mark.parametrize("limit", [None, 5])
def test_what_an_upgrade_can_put_back_stays(client, database, opened, monkeypatch, limit):
    case = opened(table(line(2, "", "50.00")))
    origin = source(database, case)
    [row] = database.q_raw("select request_json from import_sessions where import_id=?", [origin])
    request = {**json.loads(row["request_json"]), imports.GENERATION_KEY: upgrade_reread.REREAD_GENERATION - 1}
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), origin])
    database.x("update import_records set details_json=json_merge_patch(details_json,'{\"row_direction_open\":null}') where case_id=?", [case])
    database.x("delete from case_rereads where case_id=?", [case])
    assert upgrade_reread.reread_case(case) == "current"
    upgraded, before = source(database, case), state(client, database, case)
    assert upgraded != origin
    if limit:
        monkeypatch.setattr(upgrade_reread, "PACKAGE_SAFE_RECORDS", limit)
    for way in ("in", "out", "in"):
        settle(client, database, case, way)
    kept = {origin, source(database, case)} | (set() if limit else {upgraded})
    assert {row["source_id"] for row in database.q_raw("select source_id from import_sources where case_id=?", [case])} == kept
    # As when an original that was missing at the upgrade is read into it later.
    revision = analysis_snapshot.revision(case)
    database.x("update case_rereads set write_revision=?,issued_revision=?,tracked_digest=? where case_id=?",
               [revision, revision, upgrade_reread._tracked_digest(case), case])
    upgrade_reread.revert(case, expected_revision=upgrade_reread.status(case)["revert_revision"])
    assert (source(database, case), state(client, database, case)[0]) == (origin, before[0])


@pytest.mark.parametrize("content", [None, b"no parquet"])
def test_an_answer_is_given_beside_a_snapshot_nobody_can_read(client, database, opened, tmp_path, content):
    case = opened(table(line(2, "", "50.00")))
    settle(client, database, case, "in")
    before = source(database, case)
    if content:
        (tmp_path / "import_sources.parquet").write_bytes(content)
    database.x("""insert into case_rereads(case_id,generation,declined_generation,state,snapshot_dir,progress_done,progress_total,updated_at_utc)
        values (?,?,0,'current',?,0,0,now()) on conflict(case_id) do update set snapshot_dir=excluded.snapshot_dir""",
               [case, upgrade_reread.REREAD_GENERATION, str(tmp_path)])
    settle(client, database, case, "out")
    assert database.q_raw("select 1 from import_sources where source_id=?", [before]), "what it names is unknown: all of it stays"


def test_a_refused_answer_leaves_no_second_original_where_a_marked_file_cannot_be_deleted(client, database, opened, monkeypatch):
    case = opened(table(line(2, "", "50.00")))
    settle(client, database, case, "in")
    before = sorted(path.name for path in imports._directory().iterdir())
    held = imports._path(source(database, case), ".csv")
    marked, unlink = {held.stat().st_ino}, pathlib.Path.unlink

    def delete(path, missing_ok=False):
        if path.exists() and path.stat().st_ino in marked:
            raise PermissionError(13, "read-only")
        return unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(originals, "release", lambda path: marked.discard(path.stat().st_ino))
    monkeypatch.setattr(originals, "keep", lambda path: marked.add(path.stat().st_ino))
    monkeypatch.setattr(pathlib.Path, "unlink", delete)
    assert ask(client, database, case, "in").status_code == 409
    assert sorted(path.name for path in imports._directory().iterdir()) == before
    assert not database.q_raw("select 1 from import_upload_staging") and held.stat().st_ino in marked


@pytest.mark.parametrize("verdict", ["separate", "same"])
def test_a_verdict_on_a_row_outlives_its_answer_being_taken_back(client, database, make_case, verdict):
    case = int(make_case("SYN verdict " + verdict))
    ours, theirs = "SYN-A-0001", "SYN-B-0002"
    register(client, case, ("payer.csv", f"{LEDGER}\n2026-01-01 09:00:00,{ours},{theirs},借,1.00,\n2026-01-03,{ours},{theirs},,100.00,\n".encode()))

    def give(way):
        [row] = database.q_raw("""select o.source_id from import_source_operations o join import_sources s using(source_id)
            where o.case_id=? and o.active and s.filename='payer.csv'""", [case])
        started = client.post(f"/api/v1/cases/{case}/imports/{row['source_id']}/row-directions",
                              json={"rows": [{"member_path": "table.csv", "source_row": 3, "direction": way}]})
        assert started.status_code == 200, started.text
        assert waited(database, started.json()["import_id"])["stage"] == "done"

    def standing():
        return [(item["verdict"], sorted(item["sides"].values())) for item in mirror_pairs._decisions(case).values()], mirror_pairs.undecided_count(case)

    give("out")
    register(client, case, ("payee.csv", f"{LEDGER}\n2026-01-01 09:30:00,{theirs},{ours},贷,2.00,\n2026-01-03 15:00:00,{theirs},{ours},贷,100.00,\n".encode()))
    flows = [int(item["id"]) for item in listing(client, case)["items"]]
    assert client.post("/api/track", json={"case_id": case, "flow_ids": flows}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": case}).json()["mirror_pending"]
    assert decide(client, case, group, verdict).status_code == 200
    given = standing()
    give(None)
    give("out")
    assert standing() == given == ([(verdict, ["payee", "payer"])], 0)


def _likely_ledger():
    """An account that once passed a receipt on in halves, and a payment with a row like it 74 seconds later."""
    import test_table_restorations as ledger
    halves = [ledger._row(clock, party, amount, flag, f"{left}.00", f"{ledger.LONG}{n}") for n, (clock, party, amount, flag, left) in enumerate((
        ("08:00:00", ledger.D, "40.00", "进", 140), ("08:10:00", ledger.C, "20.00", "出", 120), ("08:20:00", ledger.C, "20.00", "出", 100)), 50)]
    rows = [*ledger._long(100), *halves, ledger.PAID, ledger._back("09:01:14"), *ledger._tail(100)]
    return "\n".join(",".join(row) for row in (ledger.HEADERS, *rows)).encode()


def _marked_ledger(twice=False, many=0):
    """A whole ledger with a payment and, half an hour later, a row like it that its balances join only as money in."""
    import test_table_restorations as ledger
    back = ledger._back("09:30:00")
    rows = [*ledger._long(100), ledger.PAID, back, *ledger._tail(100)]
    if twice:
        rows.insert(-1, back)
    if many:
        level = 101000
        rows = [*ledger._long(100000), ledger._row("08:00:00", ledger.D, "1000.00", "进", "101000.00", f"{ledger.LONG}77")]
        for n in range(many):
            for minute, left in ((0, level - 20 - n), (30, level)):
                rows.append(ledger._row(f"{9 + n // 2:02d}:{n % 2 * 15 + minute // 2:02d}:00", ledger.B, f"{20 + n}.00", "出", f"{left}.00", f"{ledger.LONG}{n}{minute}"))
        rows += ledger._tail(level)
    return "\n".join(",".join(row) for row in (ledger.HEADERS, *rows)).encode()


def _marked(database, case):
    """{source row: (how it counts, its question's reason, its answer)} of the rows that ask or were answered."""
    found = {}
    for row in database.q_raw("""select r.source_row,r.disposition,r.details_json,f.payer_account=f.self_account paid from import_records r
            join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
            left join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
            left join flows f on f.case_id=l.case_id and f.id=l.flow_id
            where r.case_id=? and r.disposition<>'duplicate'""", [case]):
        details = json.loads(row["details_json"])
        question = json.loads(details.get("amount_sign_question") or "{}")
        given = table_import.table_amount_sign.answered(details.get(table_import.table_amount_sign.ANSWER))
        if question or given:
            found[row["source_row"]] = ("out" if row["paid"] else "in", question.get("reason"), given)
    return found


@pytest.mark.parametrize("twice", [False, True])
def test_a_row_its_balances_contradict_shows_both_readings_and_takes_an_answer(client, database, opened, twice):
    case = opened(_marked_ledger(twice))
    asked = _marked(database, case)
    [(row, (way, reason, given))] = asked.items()
    assert (row, way, given) == (223, "in", None)
    assert "按支出，本行之前的余额应为 120.00；按收入，应为 80.00；相邻的原第 222 行余额 80.00" in reason
    for said in ("in", "out"):
        settle(client, database, case, said, row=row)
        assert _marked(database, case) == {row: (said, None, said)}
        settle(client, database, case, None, row=row)
        assert _marked(database, case) == asked


def test_only_an_answer_the_balances_stand_behind_says_so(client, database, opened, make_case):
    from app import table_amount_sign as sign

    def note(case, row):
        return json.loads(database.q_raw("""select r.details_json from import_records r join import_source_operations o
            on o.case_id=r.case_id and o.source_id=r.source_id and o.active where r.case_id=? and r.source_row=?""", [case, row])[0]["details_json"])["sign_convention"]
    case = opened(_marked_ledger())
    settle(client, database, case, "in", row=223)
    assert note(case, 223) == sign.TURNED_ANSWER_CONVENTION
    case = int(make_case("SYN 没有余额的一行"))
    register(client, case, ("a.csv", "\n".join((HEAD, line(1, "进", "9.00"), OPEN["minus against the flag"], "")).encode()))
    settle(client, database, case, "out")
    assert note(case, 3) == sign.ANSWER_CONVENTION


def test_a_likely_return_counts_as_the_balances_say_and_takes_an_answer(client, database, opened):
    case = opened(_likely_ledger())
    asked = _marked(database, case)
    [(row, (way, reason, given))] = asked.items()
    assert (way, given) == ("in", None) and "已按余额变动的方向计入。按支出" in reason
    assert len(source_ledger.open_questions(case)) == 1
    for said in ("in", "out"):
        settle(client, database, case, said, row=row)
        assert _marked(database, case) == {row: (said, None, said)} and not source_ledger.open_questions(case)
        settle(client, database, case, None, row=row)
        assert _marked(database, case) == asked


def test_a_marked_row_in_two_files_can_be_confirmed_and_is_not_turned_in_one_of_them(client, database, opened):
    case = opened(_marked_ledger())
    register(client, case, ("b.csv", _marked_ledger() + b"\n"))
    def kept():
        """The file whose print of the payment counts: the one the question stands at."""
        return database.q_raw("""select r.source_id from import_records r join import_source_operations o
            on o.case_id=r.case_id and o.source_id=r.source_id and o.active
            where r.case_id=? and r.source_row=223 and r.disposition='imported'""", [case])[0]["source_id"]
    def say(source_id, way):
        return client.post(f"/api/v1/cases/{case}/imports/{source_id}/row-directions",
                           json={"rows": [{"member_path": "table.csv", "source_row": 223, "direction": way}]})
    refused = say(kept(), "out")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "row_direction_shared"
    assert len(source_ledger.open_questions(case)) == 2
    for left in (1, 0):    # Each file prints its own row and is confirmed by itself.
        started = say(kept(), "in")
        assert started.status_code == 200, started.text
        assert waited(database, started.json()["import_id"])["stage"] == "done"
        assert len(source_ledger.open_questions(case)) == left
    assert waited(database, say(kept(), None).json()["import_id"])["stage"] == "done"
    assert len(source_ledger.open_questions(case)) == 1


def _ways(database, case, row_time):
    """How the active imports count the payment of one moment."""
    return sorted("in" if row["received"] else "out" for row in database.q_raw("""select distinct f.id,f.payee_account=f.self_account received
        from flows f join flow_sources l on l.case_id=f.case_id and l.flow_id=f.id
        join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
        join import_source_operations o on o.case_id=l.case_id and o.source_id=l.source_id and o.active
        where f.case_id=? and strftime(f.trade_time,'%H:%M:%S')=? and f.amount=20 and r.disposition in ('imported','duplicate')""", [case, row_time]))


def _counted_ways(client, database, case, row_time):
    """As ``_ways``, of the payments that count once the same payments are judged: a folded row counts nothing."""
    client.get(f"/api/v1/cases/{case}/stats").raise_for_status()
    return sorted("in" if row["received"] else "out" for row in database.q_raw("""select f.payee_account=f.self_account received from flows f
        where f.case_id=? and strftime(f.trade_time,'%H:%M:%S')=? and f.amount=20
          and not exists (select 1 from same_side_folds s where s.case_id=f.case_id and s.flow_id=f.id and s.kept_id<>f.id)""", [case, row_time]))


def _numberless(data):
    lines = [line.split(",") for line in data.decode().split("\n")]
    import test_table_restorations as ledger
    at = next(n for n, name in enumerate(ledger.HEADERS) if "流水" in name)
    return "\n".join(",".join("" if n == at and row is not lines[0] else cell for n, cell in enumerate(row)) for row in lines).encode()


@pytest.mark.parametrize("numbers", [True, False])
@pytest.mark.parametrize("build,at,counted", [("_marked_ledger", "09:30:00", "in"), ("_likely_ledger", "09:01:14", "in")])
def test_a_payment_two_files_hold_never_counts_both_ways_after_an_answer(client, database, opened, build, at, counted, numbers):
    data = globals()[build]()
    data = data if numbers else _numberless(data)
    case, said = opened(data), "in" if counted == "out" else "out"
    [row] = _marked(database, case)
    assert _ways(database, case, at) == [counted]
    settle(client, database, case, said, row=row)
    assert _ways(database, case, at) == [said]
    register(client, case, ("b.csv", data + b"\n"))
    assert _ways(database, case, at) == [said]


@pytest.mark.parametrize("numbers", [True, False])
@pytest.mark.parametrize("short_first", [False, True])
def test_a_shorter_export_of_the_same_rows_never_counts_a_likely_return_both_ways(client, database, make_case, short_first, numbers):
    whole = _likely_ledger() if numbers else _numberless(_likely_ledger())
    lines = whole.decode().split("\n")
    files = [("a.csv", whole), ("b.csv", "\n".join([lines[0], *lines[-6:]]).encode())]
    case = int(make_case("SYN 一份整本一份几行"))
    for file in reversed(files) if short_first else files:
        register(client, case, file)
    # Ruling of 2026-12-26: one number, and balances that prove the direction, decide it in either order. Without a number
    # the direction of the first file stands and the other row waits.
    assert _counted_ways(client, database, case, "09:01:14") == (["out"] if short_first and not numbers else ["in"])
    assert len(_waiting(database, case)) == (0 if numbers else 1)


def _last_rows(data, count=6):
    lines = data.decode().split("\n")
    return "\n".join([lines[0], *lines[-count:]]).encode()


def _waiting(database, case):
    """[(member, file, source row, reason)] of the rows the active imports leave waiting."""
    return [tuple(row.values()) for row in database.q_raw("""select r.member_path,p.filename,r.source_row,r.reason_code
        from import_records r join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        where r.case_id=? and r.disposition='unresolved' order by 1,2,3""", [case])]


def _one_second():
    """A payment and its return in one second."""
    import test_table_restorations as ledger
    rows = [*ledger._long(100), ledger._row("08:30:00", ledger.D, "1.00", "进", "101.00", f"{ledger.LONG}71"),
            ledger._row("08:31:00", ledger.D, "1.00", "出", "100.00", f"{ledger.LONG}72"),
            ledger.PAID, ledger._back("09:00:00"), *ledger._tail(100)]
    return "\n".join(",".join(row) for row in (ledger.HEADERS, *rows)).encode()


@pytest.mark.parametrize("numbers", [True, False])
@pytest.mark.parametrize("short_first", [False, True])
def test_a_payment_and_its_return_in_one_second_are_told_apart_by_their_balances(client, database, make_case, short_first, numbers):
    whole = _one_second() if numbers else _numberless(_one_second())
    files, case = [("a.csv", whole), ("b.csv", _last_rows(whole, 5))], int(make_case("SYN 同一秒"))
    for file in reversed(files) if short_first else files:
        register(client, case, file)
    assert _counted_ways(client, database, case, "09:00:00") == (["out", "out"] if short_first and not numbers else ["in", "out"])
    assert [reason for *_, reason in _waiting(database, case)] == ([] if numbers else ["direction_balanced_elsewhere"])


@pytest.mark.parametrize("numbers", [True, False])
@pytest.mark.parametrize("short_first", [False, True])
def test_two_tables_of_one_archive_never_count_a_return_both_ways(client, database, make_case, short_first, numbers):
    whole = _likely_ledger() if numbers else _numberless(_likely_ledger())
    case, archive = int(make_case("SYN 一个压缩包")), io.BytesIO()
    with zipfile.ZipFile(archive, "w") as pack:
        for name, data in sorted({("b" if short_first else "a") + ".csv": whole, "ab"[not short_first] + ".csv": _last_rows(whole)}.items()):
            pack.writestr(name, data)
    view = preview(client, case, archive.getvalue(), "a.zip")
    assert complete(client, case, view, ready=True)["stage"] == "done"
    assert _ways(database, case, "09:01:14") == ["in"]
    assert [(row, reason) for _, _, row, reason in _waiting(database, case)] == [(4, "direction_balanced_elsewhere")]


@pytest.mark.parametrize("numbers", [True, False])
@pytest.mark.parametrize("sheets", [True, False])
def test_an_answer_in_one_of_two_tables_never_counts_the_payment_both_ways(client, database, make_case, monkeypatch, sheets, numbers):
    whole = _likely_ledger() if numbers else _numberless(_likely_ledger())
    case, file = int(make_case("SYN 两张表")), io.BytesIO()
    if sheets:
        book = openpyxl.Workbook()
        for sheet, data in ((book.active, whole), (book.create_sheet("末几行"), _last_rows(whole))):
            for line in data.decode().split("\n"):
                sheet.append(line.split(","))
        book.save(file)
    else:
        with zipfile.ZipFile(file, "w") as pack:
            pack.writestr("a.csv", whole)
            pack.writestr("b.csv", _last_rows(whole))
    view = preview(client, case, file.getvalue(), "a.xlsx" if sheets else "a.zip")
    assert complete(client, case, view, ready=True)["stage"] == "done"
    [(member, _, row, reason)] = _waiting(database, case)
    assert (row, reason) == (4, "direction_balanced_elsewhere") and _ways(database, case, "09:01:14") == ["in"]
    [(place, asked)] = [(item["member_path"], item["source_row"]) for item in database.q_raw(
        "select member_path,source_row from import_records where case_id=? and disposition='imported' and contains(details_json,'已按余额变动的方向计入')", [case])]
    for said, waits in (("in", "direction_answered_elsewhere"), (None, "direction_balanced_elsewhere")):
        settle(client, database, case, said, row=asked, member=place)
        assert _ways(database, case, "09:01:14") == ["in"]
        assert [(line, why) for _, _, line, why in _waiting(database, case)] == [(4, waits)]
    settle(client, database, case, "out", row=asked, member=place)
    assert set(_ways(database, case, "09:01:14")) == {"out"} and not _waiting(database, case)
    for said in (None, "in"):
        settle(client, database, case, said, row=asked, member=place)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    upgrade_reread.reread_case(case)
    assert _ways(database, case, "09:01:14") == ["in"]


def test_a_payment_the_other_table_prints_as_well_does_not_wait(client, database, make_case):
    """One day without a clock: 20 paid, 20 paid, 20 received. The payments alone, in another file, are the same two."""
    head = "交易日期,本方账号,对方账号,金额,余额"
    rows = [f"2026-01-0{n},SYN-OWN,SYN-P{n},{5 + n}.00,{total}.00" for n, total in ((1, 6), (2, 13), (3, 21), (4, 30), (5, 40), (6, 51), (7, 63), (8, 76), (9, 90))]
    rows += ["2026-01-10,SYN-OWN,SYN-Q,10.00,100.00", "2026-01-11,SYN-OWN,SYN-B,20.00,80.00", "2026-01-11,SYN-OWN,SYN-B,20.00,60.00",
             "2026-01-11,SYN-OWN,SYN-B,20.00,80.00"]
    flagged = "\n".join(["交易日期,本方账号,对方账号,收付标志,金额,余额", "2026-01-11,SYN-OWN,SYN-B,付,20.00,80.00",
                         "2026-01-11,SYN-OWN,SYN-B,付,20.00,60.00", ""])
    case = int(make_case("SYN 一天三笔"))
    register(client, case, ("a.csv", "\n".join([head, *rows, ""]).encode()))
    register(client, case, ("b.csv", flagged.encode()))
    assert not [row for row in _waiting(database, case) if row[1] == "b.csv"]


@pytest.mark.parametrize("numbers", [True, False])
@pytest.mark.parametrize("shape", ["whole first", "short first", "one archive"])
@pytest.mark.parametrize("certain", [False, True])
def test_a_print_without_balances_never_counts_a_return_both_ways(client, database, make_case, certain, shape, numbers):
    import test_table_restorations as ledger
    whole = _likely_ledger() if not certain else "\n".join(",".join(row) for row in (
        ledger.HEADERS, *ledger._long(100), ledger.PAID, ledger._back("09:01:14"), *ledger._tail(100))).encode()
    whole = whole if numbers else _numberless(whole)
    at = next(n for n, name in enumerate(ledger.HEADERS) if "余额" in name)
    head, *rows = _last_rows(whole).decode().split("\n")
    bare = "\n".join([head, *(",".join("" if n == at else cell for n, cell in enumerate(row.split(","))) for row in rows)]).encode()
    files, case = [("a.csv", whole), ("b.csv", bare)], int(make_case("SYN 没写余额"))
    if shape == "one archive":
        pack = io.BytesIO()
        with zipfile.ZipFile(pack, "w") as archive:
            for file in files:
                archive.writestr(*file)
        assert complete(client, case, preview(client, case, pack.getvalue(), "a.zip"), ready=True)["stage"] == "done"
    for file in {"whole first": files, "short first": files[::-1]}.get(shape, ()):
        register(client, case, file)
    if numbers and shape != "one archive":
        # Ruling of 2026-12-26: one number, and the balances of one file prove the direction: one payment, either file first.
        assert _counted_ways(client, database, case, "09:01:14") == ["in"]
        return
    assert set(_ways(database, case, "09:01:14")) == ({"out"} if shape == "short first" else {"in"})
    assert "direction_balanced_elsewhere" in {reason for *_, reason in _waiting(database, case)}


@pytest.mark.parametrize("numbers", [True, False])
def test_a_second_file_of_rows_with_a_date_alone_waits_for_the_answer(client, database, opened, numbers):
    import test_table_restorations as ledger
    rows = [*ledger._long(100), ledger._row("2030-06-01", ledger.B, "20.00", "出", "80.00", f"{ledger.LONG}81"),
            ledger._row("2030-06-02", ledger.B, "20.00", "出", "100.00", f"{ledger.LONG}82"),
            *([row[0].replace("08:00:00", "").strip(), *row[1:]] for row in ledger._tail(100))]
    data = "\n".join(",".join(row) for row in (ledger.HEADERS, *rows)).encode()
    data = data if numbers else _numberless(data)
    case = opened(data)
    [row] = _marked(database, case)
    settle(client, database, case, "out", row=row)  # The balances say in, and so does the second file.
    register(client, case, ("b.csv", data + b"\n"))
    assert [(line, reason) for _, _, line, reason in _waiting(database, case)] == [(row, "direction_answered_elsewhere")]


@pytest.mark.parametrize("short_first", [False, True])
@pytest.mark.parametrize("certain", [False, True])
def test_a_re_read_counts_a_payment_of_two_files_once_and_as_its_balances_say(client, database, make_case, monkeypatch, certain, short_first):
    import test_table_restorations as ledger
    from app import table_restorations
    from app.services import import_posting_overlap, upgrade_reread
    whole = _likely_ledger() if not certain else "\n".join(",".join(row) for row in (
        ledger.HEADERS, *ledger._long(100), ledger.PAID, ledger._back("09:01:14"), *ledger._tail(100))).encode()
    files, case = [("a.csv", whole), ("b.csv", _last_rows(whole))], int(make_case("SYN 升级重读"))
    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "balanced_otherwise", lambda *args, **kwargs: set())
        former.setattr(table_restorations._Book, "likely", lambda self, found: {})
        former.setattr(table_restorations._Book, "stepped", lambda self, found, answers=None: {})
        for file in reversed(files) if short_first else files:
            register(client, case, file)
    assert _ways(database, case, "09:01:14") == (["in", "out"] if certain else ["out"])
    for _ in range(3):
        monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
        assert upgrade_reread.reread_case(case) in ("current", "unchanged")
        # Ruling of 2026-12-26: one number, and balances that prove the direction, make the two rows one payment.
        assert _counted_ways(client, database, case, "09:01:14") == ["in"]
        assert _waiting(database, case) == []
        assert not upgrade_reread._eligible(case)


def test_a_row_confirmed_for_itself_does_not_speak_for_the_ledger(client, database, opened):
    """Ten rows ask one by one; an eleventh joins them again, and those not yet answered go on asking."""
    case = opened(_marked_ledger(many=12))

    def say(ways):
        started = client.post(f"/api/v1/cases/{case}/imports/{source(database, case)}/row-directions", json={"rows": [
            {"member_path": "table.csv", "source_row": row, "direction": way} for row, way in ways.items()]})
        assert started.status_code == 200, started.text
        assert waited(database, started.json()["import_id"])["stage"] == "done"
    first = min(_marked(database, case))
    rows = [row for row in range(first, first + 24, 2)]
    say({rows[0]: "in"})
    say({rows[1]: "in"})
    say({row: "out" for row in rows[7:]})
    say({rows[0]: None})
    [asking] = [row for row, value in _marked(database, case).items() if value[1]]
    assert asking == rows[0]


def test_answers_among_many_such_rows_are_all_kept(client, database, opened):
    case = opened(_marked_ledger(many=12))

    def say(ways):
        started = client.post(f"/api/v1/cases/{case}/imports/{source(database, case)}/row-directions", json={"rows": [
            {"member_path": "table.csv", "source_row": row, "direction": way} for row, way in ways.items()]})
        assert started.status_code == 200, started.text
        assert waited(database, started.json()["import_id"])["stage"] == "done"
    first = min(_marked(database, case))
    rows = [row for row in range(first, first + 24, 2)]
    say({rows[0]: "in"})
    say({rows[1]: "in"})    # Ten are left, and each asks for itself.
    say({rows[-1]: "in"})
    say({row: "out" for row in rows[2:-1]})
    say({rows[1]: "out"})
    say({rows[0]: "out"})
    expected = {row: ("in" if row == rows[-1] else "out",) for row in rows}
    assert {row: value[:1] for row, value in _marked(database, case).items()} == expected
    assert all(value[1] is None and value[2] for value in _marked(database, case).values())
    say({rows[5]: None})
    assert set(_marked(database, case)) == set(rows) - {rows[5]}


def test_one_answer_settles_an_account_with_many_such_rows(client, database, opened):
    case = opened(_marked_ledger(many=12))
    asked = _marked(database, case)
    [(row, (way, reason, _))] = asked.items()
    assert way == "out" and reason.startswith(table_import.table_amount_sign.ROWS_DOUBT_REASON)
    settle(client, database, case, "out", row=row)    # Confirmed as marked: so are the others.
    assert _marked(database, case) == {row: ("out", None, "out")}
    settle(client, database, case, None, row=row)
    assert _marked(database, case) == asked
    settle(client, database, case, "in", row=row)    # Only this one came back: the account still asks about the rest.
    after = _marked(database, case)
    assert after.pop(row) == ("in", None, "in") and list(after) == [row + 2]    # Eleven are left: one speaks for them.
    assert after[row + 2][1].startswith(table_import.table_amount_sign.ROWS_DOUBT_REASON)


def card_book(*, flags, block=4, days=False, again=True, **changed):
    """Twelve payments of a card without balances, each block of rows printed twice where ``again``. ``flags``: by row."""
    rows = []
    for n in range(12):
        clock = "" if days else f" {8 + n:02d}:07:{13 + n}"
        cells = {"number": f"SYN{n:04d}", "amount": f"{100 + n}.00", **changed.get(f"row{n}", {})}
        rows.append(f"2026-03-0{1 + n // 4}{clock},{OWN},合成甲,{OTHER},合成乙,{flags[n % len(flags)]},{cells['amount']},,CNY,{cells['number']},消费")
    return rows if not again else [row for start in range(0, 12, block) for row in rows[start:start + block] * 2]


WAITING = ("出", "", "", "进")  # rows 1, 2, 5, 6, 9 and 10 of twelve


def test_a_waiting_payment_printed_twice_is_listed_once_and_one_answer_settles_it(client, database, opened):
    once = source_ledger.open_row_totals(source_ledger.open_rows(opened("\n".join((HEAD, *card_book(flags=WAITING, again=False), "")).encode())))
    case = opened("\n".join((HEAD, *card_book(flags=WAITING), "")).encode())
    assert source_ledger.open_row_totals(source_ledger.open_rows(case)) == once == [{"currency": "CNY", "count": 6, "amount": "633.00"}]
    assert [item["source_row"] for item in client.get(f"/api/v1/cases/{case}/row-directions").json()["items"]] == [3, 4, 11, 12, 19, 20]
    # The canvas node, the case's statistics and the workbook say the same.
    client.post("/api/track", json={"case_id": case, "flow_ids": [
        str(row["id"]) for row in database.q_raw("select id from effective_flows where case_id=?", [case])]}).raise_for_status()
    stated, _, sheet, node, _ = shown(client, case)
    assert "本案 6 条原行收付方向未能认定" in source_ledger.question_export_note(case)
    assert stated == once and len(sheet) == 6 and node == (6, [{"currency": "CNY", "amount": "633.00"}])
    settle(client, database, case, "out", row=3)
    assert source_ledger.open_row_totals(source_ledger.open_rows(case)) == [{"currency": "CNY", "count": 5, "amount": "532.00"}]
    assert [str(row["amount"]) for row in database.q_raw("select amount from effective_flows where case_id=?", [case])].count("101.00") == 1


@pytest.mark.parametrize("other", [{"number": "SYN9999"}, {"amount": "101.50"}, {"number": ""}], ids=["number", "amount", "no number"])
def test_waiting_rows_that_are_not_one_payment_stay_apart(client, opened, other):
    rows = card_book(flags=WAITING, again=False)
    twin = rows[1].replace("SYN0001", other.get("number", "SYN0001")).replace("101.00", other.get("amount", "101.00"))
    first = rows[1].replace("SYN0001", "") if other.get("number") == "" else rows[1]
    case = opened("\n".join((HEAD, rows[0], first, twin, *rows[2:], "")).encode())
    assert [row["source_row"] for row in source_ledger.open_rows(case)][:2] == [3, 4]
    assert source_ledger.open_row_totals(source_ledger.open_rows(case))[0]["count"] == 7


@pytest.mark.parametrize("lines", [
    # One batch pays three people under one number; two rows alike within one moment, side by side and apart.
    [f"2026-03-01 09:00:00,{OWN},合成甲,SYN-P{n},合成{n},,50.00,,CNY,SYN-B1,代发" for n in range(3)],
    [f"2026-03-01 09:00:00,{OWN},合成甲,{OTHER},合成乙,,50.00,,CNY,SYN-B1,代发"] * 2,
    [f"2026-03-01 09:00:00,{OWN},合成甲,{OTHER},合成乙,,{amount}.00,,CNY,SYN-B1,代发" for amount in (50, 70, 50)]],
    ids=["three payees", "side by side", "apart"])
def test_payments_under_one_number_that_no_second_print_explains_are_all_listed(client, opened, lines):
    case = opened("\n".join((HEAD, *card_book(flags=("出", "进"), again=False), *lines, "")).encode())
    assert [row["source_row"] for row in source_ledger.open_rows(case)] == [14 + n for n in range(len(lines))]


def test_rows_under_a_mere_count_of_the_rows_are_listed_each(client, opened):
    """No transaction number makes the two prints one payment, so the user is shown both."""
    counted = {f"row{n}": {"number": str(n + 1)} for n in range(12)}
    case = opened("\n".join((HEAD, *card_book(flags=WAITING, **counted), "")).encode())
    assert source_ledger.open_row_totals(source_ledger.open_rows(case)) == [{"currency": "CNY", "count": 12, "amount": "1266.00"}]


def test_the_same_rows_of_a_second_own_account_are_payments_of_their_own(client, database, opened):
    second = "6222000000000034"
    heading = HEAD.replace("本方账号,本方户名,", "")
    rows = [line.replace(f"{OWN},合成甲,", "") for line in card_book(flags=WAITING, again=False)]
    case = opened("\n".join((*(line for own in (OWN, second) for line in (f"账号：{own}" + "," * heading.count(","), heading, *rows, "")), "")).encode())
    assert source_ledger.open_row_totals(source_ledger.open_rows(case)) == [{"currency": "CNY", "count": 12, "amount": "1266.00"}]
    settle(client, database, case, "out", row=source_ledger.open_rows(case)[0]["source_row"])
    assert source_ledger.open_row_totals(source_ledger.open_rows(case)) == [{"currency": "CNY", "count": 11, "amount": "1165.00"}]


def test_waiting_rows_that_write_only_a_day_stand_for_themselves(client, opened):
    """One answer does not settle the other print there, so both are listed."""
    case = opened("\n".join((HEAD, *card_book(flags=WAITING, days=True), "")).encode())
    assert source_ledger.open_row_totals(source_ledger.open_rows(case))[0]["count"] == 12
