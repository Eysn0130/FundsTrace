"""The unit of a table that only a neighbouring sheet, an unclear line or its own total names: the user says it once for the
table, and the case is then as if the file had stated it from the start."""
from decimal import Decimal

import pytest

from app import event_resolution, evidence_resolution, source_ledger
from test_confirmed_totals import read
from test_cross_source_support import withdraw
from test_mirror_pending_groups import export_import
from test_ownership_scope_207 import all_surfaces, cold, receipt, respond, sheet_bytes
from test_signed_amount_direction import _import
from test_unit_written_beside_the_table import HEAD, OWN, _rows

STATED = ("甲", [["单位：万元"], HEAD, *_rows()])


def _booked(database, case):
    """Everything a payment is counted with; the rows of a table with a caption stand one line lower."""
    return sorted((str(row["trade_time"]), str(row["amount"]), str(row["balance"]), row["currency"], row["payer_account"] or "", row["payee_account"] or "")
                  for row in database.q_raw("select * from effective_flows where case_id=?", [int(case)]))


def _source(database, case):
    [row] = database.q_raw("select source_id from import_source_operations where case_id=? and active", [int(case)])
    return row["source_id"]


def _case(client, database, make_case, name, sheets):
    raw = sheet_bytes(sheets)
    case = int(make_case(name))
    _import(client, case, "amounts.xlsx", raw)
    cold(database, case)
    return case, raw


def _listed(client, case):
    return read(client, f"/api/v1/cases/{case}/table-questions")["items"]


SILENT = {"another sheet": [STATED, ("乙", [HEAD, *_rows(3)])],
          "unclear line": [("乙", [["单位：万元 各数另行放大"], HEAD, *_rows(3)])],
          "its own total": [("乙", [HEAD, *_rows(3), ["合计：37.50万元"]])],
          "every page": [STATED, ("乙", [HEAD, *_rows(3)[:1], HEAD, *_rows(3)[1:]])]}


def _stating(sheets, unit):
    """The same file with the unit above every silent table, and nothing unclear."""
    return [(name, rows if name == "甲" else [[f"单位：{unit}"], *(row for row in rows if len(row) > 1)]) for name, rows in sheets]


@pytest.mark.parametrize("kind", SILENT)
def test_the_unit_given_counts_as_if_the_file_stated_it(client, database, make_case, kind):
    case, raw = _case(client, database, make_case, "SYN asked", SILENT[kind])
    truth = {unit: _booked(database, _case(client, database, make_case, "SYN " + unit, _stating(SILENT[kind], unit))[0]) for unit in ("元", "万元")}
    before = _booked(database, case)
    first = "万元" if kind == "unclear line" else "元"
    assert before == truth[first]   # As counted while it is asked.
    [asked] = _listed(client, case)
    assert (asked["field"], asked["value"], asked["candidates"], asked["answerable"]) == ("unit", None, ["元", "万元"], True)
    assert asked["count"] == len(asked["rows"]) == 3 and {"heading": HEAD[2], "raw": "12.50"} in asked["cells"]
    assert read(client, f"/api/v1/cases/{case}/stats")["table_questions"] == {"waiting": 1, "answered": 0}
    place = asked["member_path"], asked["source_row"]
    src = asked["source_id"]
    for unit in ("万元", "元"):
        src = respond(client, database, case, src, *place, unit, field="unit")
        assert _booked(database, case) == truth[unit]
        assert not source_ledger.open_questions(case)
        certainty = read(client, f"/api/v1/cases/{case}/stats")
        assert certainty["table_questions"] == {"waiting": 0, "answered": 1}
        [said] = _listed(client, case)
        assert (said["value"], said["count"], said["source_row"], said["reason"]) == (unit, 3, asked["source_row"], asked["reason"])
        receipt(client, case, src, raw)
    assert respond(client, database, case, src, *place, "元", field="unit", status=409) == "answer_unchanged"
    assert respond(client, database, case, src, *place, "亿元", field="unit", status=422) == "answer_invalid"
    src = respond(client, database, case, src, *place, None, field="unit")
    assert _booked(database, case) == before
    [again] = _listed(client, case)
    assert {**again, "source_id": asked["source_id"]} == asked


def test_the_answer_survives_a_package_and_goes_with_its_file(client, database, make_case):
    case, _ = _case(client, database, make_case, "SYN package", SILENT["another sheet"])
    [asked] = _listed(client, case)
    respond(client, database, case, asked["source_id"], asked["member_path"], asked["source_row"], "万元", field="unit")
    counted = _booked(database, case)
    _, restored = export_import(client, case)
    cold(database, restored)
    assert _booked(database, restored) == counted and not source_ledger.open_questions(int(restored))
    with database._lock:
        evidence_resolution.rebuild(case)
        event_resolution.rebuild(case, force_full=True)
    assert _booked(database, case) == counted
    job = read(client, f"/api/v1/cases/{case}/imports/{_source(database, case)}")["result"]
    assert withdraw(client, case, job) == 200
    assert _listed(client, case) == [] and read(client, f"/api/v1/cases/{case}/stats")["flows"] == 0
    # The file again asks again: what was said went with the withdrawn one.
    _import(client, case, "amounts.xlsx", sheet_bytes(SILENT["another sheet"]))
    assert [item["value"] for item in _listed(client, case)] == [None]


def test_a_row_with_a_unit_of_its_own_keeps_it(client, database, make_case):
    rows = _rows(3)
    rows[1][2] = "12.50元"
    case, _ = _case(client, database, make_case, "SYN own unit", [STATED, ("乙", [HEAD, *rows])])
    [asked] = _listed(client, case)
    assert asked["count"] == 2
    respond(client, database, case, asked["source_id"], asked["member_path"], asked["source_row"], "万元", field="unit")
    amounts = sorted(Decimal(row[1]) for row in _booked(database, case))
    assert amounts == [Decimal("12.50")] + [Decimal("125000.00")] * 5
    assert [item["count"] for item in _listed(client, case)] == [2]


def test_a_total_speaks_for_the_currency_it_adds_up(client, database, make_case):
    rows = [[*line, unit] for line, unit in zip([*_rows(), *_rows(3)], ["CNY"] * 3 + ["USD"] * 3)]
    rows[4][2] = "13.50"
    case, _ = _case(client, database, make_case, "SYN total", [("明细", [[*HEAD, "交易币种"], *rows, ["合计：37.50万元"]])])
    before = _booked(database, case)
    [asked] = _listed(client, case)
    assert asked["count"] == 3 and {row["currency"] for row in asked["rows"]} == {"CNY"}
    respond(client, database, case, asked["source_id"], asked["member_path"], asked["source_row"], "万元", field="unit")
    after = _booked(database, case)
    assert [row for row in after if row[3] == "USD"] == [row for row in before if row[3] == "USD"]
    assert [row[1] for row in after if row[3] == "CNY"] == ["125000.00"] * 3


@pytest.mark.parametrize("total,unit,factor", [("0.00375亿元", "亿元", 10 ** 8), ("37.50百万元", "百万元", 10 ** 6)])
def test_a_unit_no_reading_converts_is_offered_and_counts(client, database, make_case, total, unit, factor):
    # Nothing proves a total of 亿元 whose figure is another: only one that equals the plain sum is asked about.
    case, _ = _case(client, database, make_case, "SYN large", [("明细", [HEAD, *_rows(), [f"合计：37.50{unit}"]])])
    [asked] = _listed(client, case)
    assert asked["candidates"] == ["元", unit]
    respond(client, database, case, asked["source_id"], asked["member_path"], asked["source_row"], unit, field="unit")
    assert {Decimal(row[1]) for row in _booked(database, case)} == {Decimal("12.50") * factor}
    _, restored = export_import(client, case)
    assert _booked(database, restored) == _booked(database, case)


def test_a_total_gives_its_unit_to_rows_that_wait_for_something_else_alike(client, database, make_case):
    """A row without a direction, one whose amount no yuan has: what is answered first changes nothing."""
    rows = [[*line, unit] for line, unit in zip([*_rows(), *_rows(3), *_rows(6)[:1]], ["CNY"] * 4 + ["USD"] * 3)]
    for row in rows:
        row[4] = ""   # no balances
    rows[3][3], rows[4][2], rows[5][2], rows[6][2:4] = "", "20.00", "13.505", ["40.00", ""]
    sheets = [("明细", [[*HEAD, "交易币种"], *rows, ["合计：37.50万元"]])]
    told = []
    for unit_first in (True, False):
        case, source = _case(client, database, make_case, f"SYN turn {unit_first}", sheets)
        [asked] = _listed(client, case)
        assert asked["count"] == 3
        source, path = asked["source_id"], asked["member_path"]
        steps = [(asked["source_row"], "万元", "unit"), (5, "in", "direction"), (8, "in", "direction")]
        for row, value, field in steps if unit_first else [steps[2], *steps[:2]]:
            source = respond(client, database, case, source, path, row, value, field=field)
        told.append(_booked(database, case))
    assert told[0] == told[1]
    assert sorted((row[3], Decimal(row[1])) for row in told[0]) == [("CNY", Decimal(125000))] * 4 + [("USD", Decimal(20)), ("USD", Decimal(40))]


def test_ten_thousand_yuan_are_no_unit_of_another_currency(client, database, make_case):
    rows = [[*row, code] for row, code in zip(_rows(3), ("CNY", "USD", "CNY"))]
    head = [*HEAD, "币种"]
    case, _ = _case(client, database, make_case, "SYN asked", [STATED, ("乙", [head, *rows])])
    stated, _ = _case(client, database, make_case, "SYN stated", [STATED, ("乙", [["单位：万元"], head, *rows])])
    [asked] = _listed(client, case)
    source = respond(client, database, case, asked["source_id"], asked["member_path"], asked["source_row"], "万元", field="unit")
    assert _booked(database, case) == _booked(database, stated) and len(_booked(database, case)) == 5
    held = [[(row["disposition"], row["reason_code"]) for row in database.q_raw("""select r.disposition,r.reason_code from import_records r
        join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        where r.case_id=? and r.disposition='unresolved'""", [one])] for one in (case, stated)]
    assert held == [[("unresolved", "currency_unit_conflict")]] * 2
    # In yuan they count as they are written.
    respond(client, database, case, source, asked["member_path"], asked["source_row"], "元", field="unit")
    assert sorted(Decimal(row[1]) for row in _booked(database, case))[:3] == [Decimal("12.50")] * 3


def test_yuan_answered_leaves_a_row_that_writes_yuan_counted(client, database, make_case):
    rows = _rows(3)
    rows[1][2] = "12.50元"
    case, _ = _case(client, database, make_case, "SYN asked", [("乙", [["单位：万元 各数另行放大"], HEAD, *rows])])
    stated, _ = _case(client, database, make_case, "SYN stated", [("乙", [["单位：元"], HEAD, *rows])])
    [asked] = _listed(client, case)
    respond(client, database, case, asked["source_id"], asked["member_path"], asked["source_row"], "元", field="unit")
    assert _booked(database, case) == _booked(database, stated) and len(_booked(database, case)) == 3


def test_every_total_says_which_part_waits_for_the_unit_until_it_is_given(client, database, make_case):
    case, _ = _case(client, database, make_case, "SYN beside", SILENT["another sheet"])
    waits = (3, "375000.00", 3, "37.50")
    all_surfaces(client, case, OWN, waits, waits, None)
    [asked] = _listed(client, case)
    respond(client, database, case, asked["source_id"], asked["member_path"], asked["source_row"], "万元", field="unit")
    said = read(client, f"/api/v1/cases/{case}/stats")["certainty"]
    assert said["state"] == "settled" and not (said["open"] or {}).get("cnt")
    assert read(client, f"/api/v1/cases/{case}/stats")["amount_totals"] == [{"currency": "CNY", "amount": "750000.00"}]


def test_another_file_that_comes_and_goes_leaves_the_answer(client, database, make_case):
    case, _ = _case(client, database, make_case, "SYN beside another", SILENT["another sheet"])
    [asked] = _listed(client, case)
    respond(client, database, case, asked["source_id"], asked["member_path"], asked["source_row"], "万元", field="unit")
    counted = _booked(database, case)
    _, job = _import(client, case, "other.xlsx", sheet_bytes([("丙", [["单位：元"], HEAD, *_rows(6)])]))
    cold(database, case)
    assert len(_booked(database, case)) == 9 and [item["value"] for item in _listed(client, case)] == ["万元"]
    assert withdraw(client, case, job["result"]) == 200
    cold(database, case)
    assert _booked(database, case) == counted and [item["value"] for item in _listed(client, case)] == ["万元"] and not source_ledger.open_questions(case)
