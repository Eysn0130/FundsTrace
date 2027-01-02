"""Whose number a cell is, where the table leaves it open: the user says once for the table, and the case is then as if the
file had headed the column so, or left the other number out."""
import pytest

from app import source_ledger
from test_confirmed_totals import read
from test_cross_source_support import withdraw
from test_mirror_pending_groups import export_import
from test_order_answers import _booked, _case, _listed
from test_ownership_scope_207 import respond
from test_party_columns import A, B, C, as_csv, table

MIXED = [[A], [B], ["合成乙"], [C]]
RIVAL = [[A, B], [B, B], [A, C]]
PAIR = ["对方账号", "对方账号"]
# {kind: (the file that leaves it open, the column asked about, the answer, the file that leaves nothing open, how many rows ask)}
KINDS = {
    "either": (table(["对方"], MIXED), 5, "both", table(["对方账号", "对方户名"], [[A, ""], [B, ""], ["", "合成乙"], [C, ""]]), 4),
    "account": (table(["对方"], [[A], ["K2077"], [B]]), 5, "account", table(["对方账号"], [[A], ["K2077"], [B]]), 3),
    "name": (table(["对方"], [["合成乙"], ["合成丙"], [A]]), 5, "name", table(["对方户名"], [["合成乙"], ["合成丙"], [A]]), 3),
    "nobody": (table(["对方"], MIXED), 5, "none", table([], [[]] * 4), 4),
    "first": (table(PAIR, RIVAL), 5, "column_5", table(["对方账号"], [[A], [B], [A]]), 2),
    "second": (table(PAIR, RIVAL), 5, "column_6", table(["对方账号"], [[B], [B], [C]]), 2),
}


@pytest.mark.parametrize("kind", KINDS)
def test_the_party_said_counts_as_if_the_file_stated_it(client, database, make_case, kind):
    asks, column, value, states, rows = KINDS[kind]
    field = "party_number" if value.startswith("column") else "party"
    truth = _booked(database, _case(client, database, make_case, "SYN states", as_csv(states))[0])
    case, result = _case(client, database, make_case, "SYN asks", as_csv(asks))
    before = _booked(database, case)
    [asked] = _listed(client, case)
    assert (asked["field"], asked["value"], asked["answerable"], asked["count"], asked["source_row"]) == (field, None, True, rows, 2), asked
    assert value in asked["candidates"] and len(asked["rows"]) == rows
    flow = {str(row["id"]) for row in database.q_raw("select id from flows where case_id=?", [case])}
    assert len(source_ledger.reversal_suspects(case, flow)) == rows
    src = respond(client, database, case, result["source_id"], asked["member_path"], 2, value, field=field)
    assert _booked(database, case) == truth
    assert not source_ledger.reversal_suspects(case, {str(row["id"]) for row in database.q_raw("select id from flows where case_id=?", [case])})
    [said] = _listed(client, case)
    assert (said["value"], said["count"], said["source_row"]) == (value, rows, 2)
    respond(client, database, case, src, asked["member_path"], 2, None, field=field)
    assert _booked(database, case) == before and [item["value"] for item in _listed(client, case)] == [None]


def test_a_row_the_answer_contradicts_asks_again_and_ends(client, database, make_case):
    """The column holds accounts, and one row writes another account beside it: which of the two is asked for that row."""
    raw = as_csv(table(["对方账号", "对方"], [[A, B], [B, B], ["", C]]))
    case, result = _case(client, database, make_case, "SYN contradiction", raw)
    database.x("insert into tracked_flows(case_id,canvas_id,flow_id) select case_id,0,id from flows where case_id=? on conflict do nothing", [case])
    [asked] = _listed(client, case)
    assert (asked["candidates"], asked["count"]) == (["account", "name", "both", "none"], 2)
    src = respond(client, database, case, result["source_id"], "table.csv", 2, "account", field="party")
    waiting, answered = _listed(client, case)
    assert (waiting["source_row"], waiting["candidates"], answered["value"]) == (2, ["column_6", "as_counted"], "account")
    respond(client, database, case, src, "table.csv", 2, "column_6", field="party")
    said = _listed(client, case)
    assert sorted(item["value"] for item in said) == ["account", "column_6"]
    assert _booked(database, case) == _booked(database, _case(client, database, make_case, "SYN one", as_csv(table(["对方账号"], [[B], [B], [C]])))[0])
    assert database.q_raw("select count(*) n from tracked_flows where case_id=? and canvas_id=0", [case])[0]["n"] == 3


def test_a_cell_that_does_not_fit_the_answer_can_be_closed(client, database, make_case):
    case, result = _case(client, database, make_case, "SYN rest", as_csv(table(["对方"], MIXED)))
    src = respond(client, database, case, result["source_id"], "table.csv", 2, "account", field="party")
    after = _booked(database, case)
    waiting, _ = _listed(client, case)
    assert (waiting["source_row"], waiting["candidates"], waiting["count"]) == (4, ["as_counted"], 1)
    respond(client, database, case, src, "table.csv", 4, "as_counted", field="party")
    assert _booked(database, case) == after and {item["value"] for item in _listed(client, case)} == {"account", "as_counted"}


def test_a_damaged_number_is_closed_as_it_counts(client, database, make_case):
    raw = as_csv(table(["对方账号"], [["6.20099E+18"], [B], ["6.21077E+18"]]))
    case, result = _case(client, database, make_case, "SYN damaged", raw)
    before = _booked(database, case)
    [asked] = _listed(client, case)
    assert (asked["candidates"], asked["source_row"], asked["count"]) == (["as_counted"], 2, 2)   # However many numbers are cut.
    assert read(client, f"/api/v1/cases/{case}/stats")["table_questions"] == {"waiting": 1, "answered": 0}
    src = respond(client, database, case, result["source_id"], "table.csv", 2, "as_counted", field="party_number")
    assert _booked(database, case) == before
    assert read(client, f"/api/v1/cases/{case}/stats")["table_questions"] == {"waiting": 0, "answered": 1}
    _, restored = export_import(client, case)
    assert _booked(database, restored) == before and _listed(client, restored) == []
    assert withdraw(client, case, read(client, f"/api/v1/cases/{case}/imports/{src}")["result"]) == 200
    assert _listed(client, case) == []
