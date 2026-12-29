"""The original values shown beside a suggested column before the user confirms it. Synthetic originals only."""
from io import BytesIO

import openpyxl

from app import db
from app.services import imports
from app.services.decisions import import_queue, import_shown_values
from test_automatic_table_import import preview
from test_decisions_import_queue import COUNTER_ACCOUNT, DIRECTION, by_field, models, staged, historical_identity_questions  # noqa: F401
from test_import_column_apply import imported_with_a_late_answer
from test_import_column_decision import OPEN_ACCOUNTS, OPEN_DIRECTION, ready

LONG = "合成渠道说明" * 20
WITH_BLANKS = ("交易时间,交易金额,标记,账号,对方\n"
               "2026-01-01 10:00:00,100.25,收,SYN-A,SYN-B\n"
               "2026-01-01 10:01:00,1.50,收,SYN-A,SYN-B\n"
               "2026-01-01 10:05:00,22.50,付,SYN-A,SYN-C\n").encode()


def shown(client, case, view, revision=None):
    response = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/values",
                          params={"revision": revision or view["ready_evidence"]["revision"]})
    assert response.status_code != 200 or response.headers["cache-control"] == "no-store"
    return response


def test_a_suggestion_comes_with_the_first_different_values_and_their_rows(client, make_case, models):
    case = make_case()
    view, decision = ready(client, case, models[1], WITH_BLANKS)
    body = shown(client, case, view).raise_for_status().json()
    assert body == {"revision": view["ready_evidence"]["revision"], "columns": [{"position": decision["position"], "values": [
        {"source_row": 2, "value": "收", "excerpt": False}, {"source_row": 4, "value": "付", "excerpt": False}]}]}


def test_the_values_are_kept_nowhere(client, make_case, models, historical_identity_questions, caplog):
    case = make_case()
    models[1]["answer"] = by_field({COUNTER_ACCOUNT: ("C5", 0.9)})
    view = preview(client, case, OPEN_ACCOUNTS)
    assert import_queue.settle(client.app, 10)
    with caplog.at_level("DEBUG"):
        [column] = shown(client, case, view).raise_for_status().json()["columns"]
    assert [(row["source_row"], row["value"]) for row in column["values"]] == [
        (n + 1, f"622200001111000{n}") for n in (1, 2, 3)]
    assert "622200001111" not in caplog.text
    assert "622200001111" not in staged(client, case, view).text
    rows = db.q_raw("select decision_json from import_column_decisions where case_id=?", [case])
    assert rows and not any("622200001111" in row["decision_json"] for row in rows)


def test_a_workbook_and_a_long_cell_are_shown(client, make_case, models):
    book = openpyxl.Workbook()
    for row in (["交易时间", "交易金额", "标记", "账号", "对方"], ["2026-01-01 10:00:00", 100.25, None, "SYN-A", "SYN-B"],
                ["2026-01-01 10:05:00", 22.5, "付", "SYN-A", "SYN-C"], ["2026-01-01 10:07:00", 3, "收", "SYN-A", "SYN-D"]):
        book.active.append(row)
    stream = BytesIO()
    book.save(stream)
    case = make_case()
    view = preview(client, case, stream.getvalue(), "synthetic.xlsx")
    session = db.q_raw("select * from import_sessions where import_id=?", [view["import_id"]])[0]
    scope = {"member_path": view["ready_evidence"]["scopes"][0]["member_path"], "header_row": 1, "region_last_row": 4}
    with imports._source(session, snapshot=True) as source:
        found = import_shown_values._first(source, session, imports._table_profile(session),
                                           import_shown_values._entry(import_shown_values._entries(session), scope), scope, {3})
    assert found == {3: [(3, "付"), (4, "收")]}
    text = OPEN_DIRECTION.decode().replace("SYN-B", LONG)
    case = make_case("Synthetic long cell")
    view = preview(client, case, text.encode())
    session = db.q_raw("select * from import_sessions where import_id=?", [view["import_id"]])[0]
    scope = {"member_path": view["ready_evidence"]["scopes"][0]["member_path"], "header_row": 1, "region_last_row": 4}
    with imports._source(session, snapshot=True) as source:
        found = import_shown_values._first(source, session, imports._table_profile(session),
                                           import_shown_values._entry(import_shown_values._entries(session), scope), scope, {5})
    assert found[5][0] == (2, LONG)


def test_a_late_suggestion_of_an_imported_source_shows_them_too(client, make_case, models):
    case = make_case()
    view, decision = imported_with_a_late_answer(client, case, models[1])
    [column] = shown(client, case, view).raise_for_status().json()["columns"]
    assert column == {"position": decision["position"], "values": [
        {"source_row": 2, "value": "收", "excerpt": False}, {"source_row": 3, "value": "付", "excerpt": False}]}


def test_another_case_an_old_revision_and_a_withdrawn_import_get_none(client, make_case, models):
    case, other = make_case(), make_case("Synthetic other case")
    view, _decision = imported_with_a_late_answer(client, case, models[1])
    assert shown(client, other, view).status_code == 404
    assert shown(client, case, view, "0" * 32).status_code == 409
    batch = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}").json()["result"]["batch_id"]
    client.delete(f"/api/v1/cases/{case}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": batch}).raise_for_status()
    assert shown(client, case, view).status_code == 409


def test_a_preview_replaced_while_the_file_is_read_gets_none(client, make_case, models, monkeypatch):
    case = make_case()
    view, _decision = ready(client, case, models[1])
    read = import_shown_values._first

    def replaced(*args):
        found = read(*args)
        client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                    json={"mode": view["mode"], "mapping": view["mapping"]}).raise_for_status()
        return found

    monkeypatch.setattr(import_shown_values, "_first", replaced)
    assert shown(client, case, view).status_code == 409


def test_an_original_that_cannot_be_read_by_cell_keeps_the_suggestion(client, make_case, models, monkeypatch):
    case = make_case()
    view, decision = ready(client, case, models[1])

    def broken(*args):
        raise ValueError("synthetic")

    monkeypatch.setattr(import_shown_values, "_first", broken)
    assert shown(client, case, view).raise_for_status().json()["columns"] == [{"position": decision["position"], "values": []}]
    assert [row["status"] for row in staged(client, case, view).json()["decisions"]] == ["suggested"]
