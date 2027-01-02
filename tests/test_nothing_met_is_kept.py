"""What a preview finds in an empty case, that no two rows meet, is not searched for again at booking. It is searched for
again as soon as the case or the plan may be another. Synthetic files only."""
import time

import pytest

from app import import_preview_cache, table_amount_sign as sign
from app.services import import_posting_overlap as overlap, import_reprints

OWN, OTHER = "6200990000000000001", "6000990000000000012"
HEAD = "账号,交易时间,交易金额,借贷标志,对方账号,交易流水号,余额\n"


def rows(count, first=1):
    return [f"{OWN},2024-03-{1 + n // 24:02d} {n % 24:02d}:10:05,{first + n}.25,借,{OTHER},SYN{first + n:09d},{90000 - first - n}.00\n"
            for n in range(count)]


def preview(client, case, lines, name="合成.csv"):
    view = client.post(f"/api/v1/cases/{case}/imports/preview", data={"mode": "B"},
                       files={"file": (name, (HEAD + "".join(lines)).encode("utf-8-sig"))})
    assert view.status_code == 200, view.text
    return view.json()


def book(client, case, view):
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    done = client.post(f"{url}/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
                       **({"ready_revision": view["ready_evidence"]["revision"]} if view.get("ready_evidence") else {})})
    assert done.status_code in (200, 202), done.text
    until = time.monotonic() + 60
    while (now := client.get(url).json())["stage"] not in ("done", "error") and time.monotonic() < until:
        time.sleep(.05)
    return now


@pytest.fixture
def searches(monkeypatch):
    """The number of rows each search within a file went through."""
    seen, tables = [], import_reprints.table_prints
    monkeypatch.setattr(import_reprints, "table_prints", lambda plan, found, *more: seen.append(len(found)) or tables(plan, found, *more))
    return seen


def stored(database, case):
    shown = "select * exclude(id,case_id,source_id,import_id,batch_id,created_at,details_json) from"
    return [sorted(map(repr, database.con().execute(sql, [case]).fetchall())) for sql in (
        "select trade_time,amount,currency,payer_account,payee_account,self_account,trade_no,balance from flows where case_id=?",
        "select record_no,member_path,source_row,disposition,reason_code,json_keys(details_json) from import_records where case_id=?",
        "select r.member_path,r.source_row from flow_sources s join import_records r on r.case_id=s.case_id and r.source_id=s.source_id"
        " and r.record_no=s.source_row where s.case_id=?")]


def test_an_empty_case_is_searched_once_and_holds_what_a_second_search_would_leave(client, database, make_case, searches, monkeypatch):
    found = []
    for again in (False, True):
        if again:
            monkeypatch.setattr(import_preview_cache, "unchanged", lambda parsed: False)
        case = make_case(f"合成{again}")
        assert book(client, case, preview(client, case, rows(30)))["stage"] == "done"
        found.append(stored(database, case))
    assert searches == [30, 30, 30]
    assert found[0] == found[1] and len(found[0][0]) == 30


@pytest.mark.parametrize("earlier", [slice(0, 40), slice(20, 40)])
def test_a_file_booked_meanwhile_is_met_in_full(client, database, make_case, searches, monkeypatch, earlier):
    case = make_case()
    monkeypatch.setattr(import_preview_cache, "_roomy", lambda parsed: True)
    waiting = preview(client, case, rows(30), "后.csv")
    with monkeypatch.context() as patch:    # The other file's plan does not take the place of the waiting one.
        patch.setattr(import_preview_cache, "retain", lambda *given: False)
        first = preview(client, case, rows(40)[earlier], "先.csv")
    assert book(client, case, first)["stage"] == "done"
    assert import_preview_cache._slot[0][0] == waiting["import_id"] and import_preview_cache._slot[1][0].attrs["table_plan"]["_plan_store"].met_nothing
    searches.clear()
    book(client, case, waiting)
    assert searches[:1] == [30], "the case is no longer empty"
    assert database.q_raw("select count(*) n from flows where case_id=?", [case])[0]["n"] == 40


def test_a_case_that_held_a_withdrawn_import_is_not_taken_for_empty(client, database, make_case, searches):
    case = make_case()
    waiting = preview(client, case, rows(30))
    database.x("insert into import_source_operations(case_id,source_id,active) values (?,?,false)", [case, "a" * 32])
    searches.clear()
    assert book(client, case, waiting)["stage"] == "done"
    assert searches == [30]


@pytest.mark.parametrize("change", [
    lambda plan: plan["rows"][0].update(summary="合成改写"),
    lambda plan: plan["records"][3]["details"].update(合成=1),
    lambda plan: plan.update(合成=1),
])
def test_a_plan_changed_after_its_preview_is_searched_again(client, make_case, searches, monkeypatch, change):
    case, take = make_case(), import_preview_cache.take

    def changed(key):
        parsed = take(key)
        change(parsed[0].attrs["table_plan"])
        return parsed
    waiting = preview(client, case, rows(30))
    monkeypatch.setattr(import_preview_cache, "take", changed)
    searches.clear()
    book(client, case, waiting)
    assert searches == [30]


def test_doubles_within_the_file_are_found_and_found_again_at_booking(client, database, make_case, searches):
    lines = rows(30)
    case = make_case()
    assert book(client, case, preview(client, case, lines + lines[10:13]))["stage"] == "done"
    assert searches == [33, 33]
    assert database.q_raw("select count(*) n from flows where case_id=?", [case])[0]["n"] == 30


def test_the_directions_read_with_the_rows_count_until_an_edit(client, make_case, monkeypatch):
    """``balanced_otherwise`` takes them from ``held_rows`` only while nothing in the plan changed."""
    met, read, asked = [], [], overlap.balanced_otherwise

    def balanced(case, plan, staged, excluded, held, found):
        notes = overlap._posting_notes
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(overlap, "_posting_notes", lambda *given: read.append(1) or notes(*given))
            met.append(asked(case, plan, staged, excluded, held, found))
            assert isinstance(found, overlap.NothingMet) and not read
            plan["records"][staged[2]["_source_row"] - 1]["details"]["direction_basis"] = sign.RUNNING_BASIS
            met.append(asked(case, plan, staged, excluded, held, found))
            assert len(read) == 1
        return {}
    monkeypatch.setattr(overlap, "balanced_otherwise", balanced)
    preview(client, make_case(), rows(30))
    assert met == [{}, {}]
