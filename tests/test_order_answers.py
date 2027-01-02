"""A minus between a named payer and payee: the user says once for the table which way those payments moved, and the case is
then as if the file had printed them without the minus."""
import io
import zipfile

import pytest

from app import source_ledger
from test_confirmed_totals import read
from test_cross_source_support import withdraw
from test_import_column_apply import finished
from test_mirror_pending_groups import export_import
from test_ownership_scope_207 import cold, respond
from test_signed_amount_direction import _csv, _import

HEAD = ["交易时间", "付款方账号", "付款方户名", "收款方账号", "收款方户名", "交易金额", "交易币种", "交易流水号", "摘要"]
A, B, C = ("6217000000001110001", "合成甲"), ("6217000000002220002", "合成乙"), ("6217000000003330003", "合成丙")


def _line(day, payer, payee, amount, note="货款"):
    return [f"2041-03-{day:02} 09:10:11", *payer, *payee, amount, "CNY", f"S7K{day:02}QX81", note]


ROWS = [_line(1, A, B, "30.00"), _line(2, A, B, "-100.00"), _line(3, C, A, "-7.50"), _line(4, B, A, "12.00")]


def _plain(value, rows=ROWS):
    """The same rows printed without a minus."""
    return [[*row[:5], row[5][1:], *row[6:]] if row[5].startswith("-") and value == "as_listed" else
            [row[0], *row[3:5], *row[1:3], row[5][1:], *row[6:]] if row[5].startswith("-") else row for row in rows]


def _booked(database, case):
    return sorted(tuple(str(row[key]) for key in ("trade_time", "amount", "currency", "payer_account", "payer_name", "payee_account", "payee_name", "trade_no", "summary"))
                  for row in database.q_raw("select * from effective_flows where case_id=?", [int(case)]))


def _case(client, database, make_case, name, raw, filename="two.csv"):
    case = int(make_case(name))
    _, job = _import(client, case, filename, raw)
    cold(database, case)
    return case, job["result"]


def _listed(client, case):
    return read(client, f"/api/v1/cases/{case}/table-questions")["items"]


def _packed(raw):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("two.csv", raw)
    return out.getvalue()


PRINTS = {"csv": (lambda rows: _csv(HEAD, rows), "two.csv"),
          "every page": (lambda rows: _csv(HEAD, [*rows[:2], HEAD, *rows[2:]]), "two.csv"),
          "archive": (lambda rows: _packed(_csv(HEAD, rows)), "two.zip")}


@pytest.mark.parametrize("kind", PRINTS)
def test_the_order_given_counts_as_if_the_file_stated_it(client, database, make_case, kind):
    written, filename = PRINTS[kind]
    truth = {value: _booked(database, _case(client, database, make_case, "SYN " + value, written(_plain(value)), filename)[0]) for value in ("as_listed", "reversed")}
    case, result = _case(client, database, make_case, "SYN asked", written(ROWS), filename)
    database.x("insert into tracked_flows(case_id,canvas_id,flow_id) select case_id,0,id from flows where case_id=? on conflict do nothing", [case])
    before = _booked(database, case)
    assert len(before) == 2
    [asked] = _listed(client, case)
    assert (asked["field"], asked["value"], asked["candidates"], asked["answerable"], asked["count"]) == ("orientation", None, ["as_listed", "reversed"], True, 2)
    assert [(row["source_row"], row["trade_time"], row["printed"], row["currency"]) for row in asked["rows"]] == [
        (2 + (kind == "every page") * at + 1 + at, f"2041-03-0{at + 2} 09:10:11", printed, "CNY") for at, printed in enumerate(("-100.00", "-7.50"))]
    assert read(client, f"/api/v1/cases/{case}/stats")["table_questions"] == {"waiting": 1, "answered": 0}
    src, place = result["source_id"], (asked["member_path"], asked["source_row"])
    for value in ("reversed", "as_listed"):
        src = respond(client, database, case, src, *place, value, field="orientation")
        assert _booked(database, case) == truth[value]
        assert not source_ledger.open_questions(case)
        assert read(client, f"/api/v1/cases/{case}/stats")["table_questions"] == {"waiting": 0, "answered": 1}
        [said] = _listed(client, case)
        assert (said["value"], said["count"], said["source_row"]) == (value, 2, asked["source_row"])
        # The canvas that held every record of the file holds those that count now as well.
        assert database.q_raw("select count(*) n from tracked_flows where case_id=? and canvas_id=0", [case])[0]["n"] == 4
    _, restored = export_import(client, case)
    cold(database, restored)
    assert _booked(database, restored) == truth["as_listed"] and not source_ledger.open_questions(int(restored))
    src = respond(client, database, case, src, *place, None, field="orientation")
    assert _booked(database, case) == before and len(source_ledger.open_questions(case)) == 2
    assert withdraw(client, case, read(client, f"/api/v1/cases/{case}/imports/{src}")["result"]) == 200
    assert _listed(client, case) == [] and not _booked(database, case)


def test_any_row_of_the_table_takes_the_answer_and_another_doubt_stays(client, database, make_case):
    # The second payment has no time that can be read: which way it moved does not make it count.
    rows = [*ROWS, ["2041-13-45 09:10:11", *_line(5, A, C, "-9.00")[1:]]]
    case, result = _case(client, database, make_case, "SYN two doubts", _csv(HEAD, rows))
    [asked] = _listed(client, case)
    assert asked["count"] == 2 and asked["source_row"] == 3
    two = [{"member_path": "table.csv", "source_row": row, "field": "orientation", "value": value} for row, value in ((3, "reversed"), (4, "as_listed"))]
    assert client.post(f"/api/v1/cases/{case}/imports/{result['source_id']}/answers", json={"answers": two}).status_code == 422
    src = respond(client, database, case, result["source_id"], "table.csv", 4, "reversed", field="orientation")
    assert _booked(database, case) == sorted(_booked(database, _case(client, database, make_case, "SYN plain", _csv(HEAD, _plain("reversed")))[0]))
    assert respond(client, database, case, src, "table.csv", 2, "reversed", field="orientation", status=409) == "answer_settled"
    assert [item["source_row"] for item in _listed(client, case)] == [3]
    assert respond(client, database, case, src, "table.csv", 3, "sideways", field="orientation", status=422) == "answer_invalid"


@pytest.mark.parametrize("value", ["reversed", "as_listed"])
@pytest.mark.parametrize("first", [True, False], ids=["other file first", "other file last"])
def test_a_payment_another_file_states_as_told_counts_once(client, database, make_case, value, first):
    """The other file prints the same payments without a minus, under the same numbers."""
    other = _csv(HEAD, [_plain(value)[2], _plain(value)[1], _line(9, A, B, "1.00")])

    def both(name, raw):
        case, sources = int(make_case(name)), {}
        for filename, content in (("first.csv", other), ("two.csv", raw))[::1 if first else -1]:
            _, job = _import(client, case, filename, content)
            sources[filename] = job["result"]["source_id"]
        cold(database, case)
        return case, sources["two.csv"]

    asked, source = both("SYN asked beside", _csv(HEAD, ROWS))
    [item] = _listed(client, asked)
    started = client.post(f"/api/v1/cases/{asked}/imports/{source}/answers", json={"answers": [
        {"member_path": item["member_path"], "source_row": item["source_row"], "field": "orientation", "value": value}]}).raise_for_status().json()
    assert finished(client, asked, started["import_id"])["stage"] == "done"
    cold(database, asked)
    figures = [read(client, f"/api/v1/cases/{case}/stats")["amount_totals"] for case in (asked, both("SYN stated beside", _csv(HEAD, _plain(value)))[0])]
    assert figures[0] == figures[1] and figures[0][0]["amount"] == "150.50"
