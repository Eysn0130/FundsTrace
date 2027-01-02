"""A currency an original writes so that nobody can read it, or leaves open: the user says once for the sheet or file which it
is, and the case is then as if the file had written it."""
import csv
import io

import pytest

from app import source_ledger
from test_confirmed_totals import read
from test_cross_source_support import withdraw
from test_mirror_pending_groups import export_import
from test_order_answers import _booked, _case, _listed
from test_ownership_scope_207 import cold, respond
from test_signed_amount_direction import _import

OWN, PEER = "6217000000001110001", "6217000000002220002"
HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额"]


def _lines(*more, flags=("收", "付", "收")):
    """Payments whose balances prove nothing of a currency: each with the cells of its further columns."""
    return [[f"2041-04-0{day} 09:01:30", OWN, "合成甲", PEER, "合成乙", flag, f"{day}0.00", "", *(cells or ())]
            for day, (flag, cells) in enumerate(zip(flags, more or (None,) * len(flags)), 1)]


def _file(rows, *more, above=()):
    out = io.StringIO()
    csv.writer(out).writerows([*([line] for line in above), [*HEAD, *more], *rows])
    return out.getvalue().encode()


def _scaled(rows):
    return [[*row[:6], row[6].replace(".00", "0000.00"), *row[7:]] for row in rows]


CELLS = (["02"], ["人民币"], ["02"])
NOTE = ["以下为美元账户流水"]
# {kind: (the file that leaves it open, the answer, the file that writes it, how many rows it is about)}
KINDS = {
    "cell": (_file(_lines(*CELLS), "币种"), "HKD", _file(_lines(["HKD"], ["人民币"], ["HKD"]), "币种"), 2),
    "account": (_file(_lines(*(["外币户"],) * 3), "账户性质"), "USD", _file(_lines(*(["USD"],) * 3), "币种"), 3),
    "line": (_file(_lines(), above=NOTE), "USD", _file(_lines(*(["USD"],) * 3), "币种", above=NOTE), 3),
    "line denied": (_file(_lines(), above=NOTE), "CNY", _file(_lines()), 3),
    "flag": (_file(_lines(flags=("收-外币", "付-外币", "收-外币"))), "EUR", _file(_lines(*(["EUR"],) * 3), "币种"), 3),
    "contradiction": (_file(_lines(*(["人民币"],) * 3, flags=("贷-美元",) * 3), "币种"), "USD", _file(_lines(*(["USD"],) * 3, flags=("贷",) * 3), "币种"), 3),
    "scale": (_file(_lines(*(["人民币万元"],) * 3), "币种"), "CNY 万元", _file(_scaled(_lines())), 3),
    "booked": (_file(_lines(["HKD", "5.00", "XYZ"], ["HKD", "6.00", "XYZ"], ["HKD", "7.00", "XYZ"]), "币种", "入账金额", "入账币种"), "GBP",
               _file(_lines(["HKD", "5.00", "GBP"], ["HKD", "6.00", "GBP"], ["HKD", "7.00", "GBP"]), "币种", "入账金额", "入账币种"), 3),
    "original": (_file(_lines(["3.00", "USD"], ["4.00", "USD"], ["5.00", "USD"]), "原币金额", "币种"), "CNY",
                 _file(_lines(["3.00", "USD"], ["4.00", "USD"], ["5.00", "USD"]), "原币金额", "币种").replace("交易金额".encode(), "交易金额(CNY)".encode()), 3),
}


@pytest.mark.parametrize("kind", KINDS)
def test_the_currency_said_counts_as_if_the_file_wrote_it(client, database, make_case, kind):
    asks, value, states, rows = KINDS[kind]
    field = "booked_currency" if kind == "original" else "written_currency"
    truth = _booked(database, _case(client, database, make_case, "SYN states", states)[0])
    assert len(truth) == 3
    case, result = _case(client, database, make_case, "SYN asks", asks)
    before = _booked(database, case)
    [asked] = _listed(client, case)
    assert (asked["field"], asked["value"], asked["answerable"], asked["count"]) == (field, None, True, rows), asked
    assert value in asked["candidates"] and len(asked["rows"]) == rows
    if not before:   # A row that does not count yet is shown with its amount as the file writes it.
        assert [row["printed"] for row in asked["rows"]] == ["10.00", "20.00", "30.00"]
    place = asked["member_path"], asked["source_row"]
    src = respond(client, database, case, result["source_id"], *place, value, field=field)
    assert _booked(database, case) == truth
    assert not source_ledger.open_questions(case)
    [said] = _listed(client, case)
    assert (said["value"], said["count"], said["source_row"]) == (value, rows, asked["source_row"])
    respond(client, database, case, src, *place, None, field=field)
    assert _booked(database, case) == before and len(_listed(client, case)) == 1


def test_each_writing_is_its_own_question_and_keeps_its_answer(client, database, make_case):
    raw = _file(_lines(["02"], ["XYZ"], ["02"]), "币种")
    case, result = _case(client, database, make_case, "SYN two writings", raw)
    database.x("insert into tracked_flows(case_id,canvas_id,flow_id) select case_id,0,id from flows where case_id=? on conflict do nothing", [case])
    first, second = _listed(client, case)
    assert [(item["cells"][-1]["raw"], item["count"]) for item in (first, second)] == [("02", 2), ("XYZ", 1)]
    assert read(client, f"/api/v1/cases/{case}/stats")["table_questions"] == {"waiting": 2, "answered": 0}
    src = respond(client, database, case, result["source_id"], "table.csv", 2, "HKD", field="written_currency")
    assert [row[2] for row in _booked(database, case)] == ["HKD", "XYZ", "HKD"]
    # The one the user does not know either stays a currency of its own, and is asked about no more.
    src = respond(client, database, case, src, "table.csv", 3, "as_written", field="written_currency")
    after = _booked(database, case)
    assert [row[2] for row in after] == ["HKD", "XYZ", "HKD"] and not source_ledger.open_questions(case)
    assert read(client, f"/api/v1/cases/{case}/stats")["table_questions"] == {"waiting": 0, "answered": 2}
    assert database.q_raw("select count(*) n from tracked_flows where case_id=? and canvas_id=0", [case])[0]["n"] == 3
    flow = database.q_raw("select id from effective_flows where case_id=? and amount=30", [case])[0]["id"]
    from app.services import import_answers
    dot = import_answers.question_of(case, flow)
    assert (dot["source_row"], dot["value"], dot["covers"]) == (2, "HKD", 1)
    _, restored = export_import(client, case)
    assert _booked(database, restored) == after and not source_ledger.open_questions(int(restored))
    assert respond(client, database, case, src, "table.csv", 4, "USD", field="written_currency", status=409) == "answer_settled"
    assert respond(client, database, case, src, "table.csv", 2, "QQQ", field="written_currency", status=422) == "answer_invalid"
    assert withdraw(client, case, read(client, f"/api/v1/cases/{case}/imports/{src}")["result"]) == 200
    assert _listed(client, case) == [] and not _booked(database, case)


def test_the_amount_in_the_original_currency_can_be_kept(client, database, make_case):
    case, result = _case(client, database, make_case, "SYN keep", KINDS["original"][0])
    before = _booked(database, case)
    assert [row[1:3] for row in before] == [("3.00", "USD"), ("4.00", "USD"), ("5.00", "USD")]
    [asked] = _listed(client, case)
    respond(client, database, case, result["source_id"], asked["member_path"], asked["source_row"], "as_original", field="booked_currency")
    assert _booked(database, case) == before and not source_ledger.open_questions(case)
    [said] = _listed(client, case)
    assert (said["value"], said["count"]) == ("as_original", 3)


@pytest.mark.parametrize("kind", ["cell", "line"])
def test_totals_name_what_waits_and_another_file_leaves_the_answer(client, database, make_case, kind):
    raw, value, _, rows = KINDS[kind]
    case, _ = _case(client, database, make_case, "SYN totals", raw)
    counted = len(_booked(database, case))
    certainty = lambda: read(client, f"/api/v1/cases/{case}/stats")["certainty"]
    if counted:   # Rows that count under a currency nobody can read are named beside the total; the others wait outside it.
        assert certainty()["open"]["cnt"] == rows
    [asked] = _listed(client, case)
    respond(client, database, case, asked["source_id"], asked["member_path"], asked["source_row"], value, field="written_currency")
    after = _booked(database, case)
    assert certainty()["state"] == "settled" and len(after) == 3
    other = _file([["2041-05-01 09:01:30", OWN, "合成甲", PEER, "合成乙", "收", "70.00", "", "XYZ"]], "币种")
    _, job = _import(client, case, "other.csv", other)
    cold(database, case)
    assert len(_booked(database, case)) == 4 and [item["value"] for item in _listed(client, case)] == [None, value]
    assert withdraw(client, case, job["result"]) == 200
    cold(database, case)
    assert _booked(database, case) == after and [item["value"] for item in _listed(client, case)] == [value]
