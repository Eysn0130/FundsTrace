"""The original values shown beside a suggested column before the user confirms it. Synthetic originals only."""
from datetime import datetime
from io import BytesIO
import re
import zipfile

import openpyxl
import pytest

from app import db, import_originals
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


def shown(client, case, view, revision=None, positions=None):
    positions = positions or [row["position"] for row in staged(client, case, view).json()["decisions"]] or ["none"]
    response = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/values",
                          params={"revision": revision or view["ready_evidence"]["revision"], "position": positions})
    assert response.status_code != 200 or response.headers["cache-control"] == "no-store"
    return response


def pairs(client, case, view):
    [column] = shown(client, case, view).raise_for_status().json()["columns"]
    return [(row["source_row"], row["value"]) for row in column["values"]]


def workbook(*sheets):
    book = openpyxl.Workbook()
    book.remove(book.active)
    for number, rows in enumerate(sheets):
        sheet = book.create_sheet(f"合成{number}")
        for row in rows:
            sheet.append(row)
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


HEAD = ["交易时间", "交易金额", "标记", "账号", "对方"]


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


@pytest.mark.parametrize("tail", ["合计,30.00,共7笔,,\n", "制表人：合成甲,,制表,,\n", "\n,,合成柜员,,\n"])
def test_only_posting_rows_are_shown(client, make_case, models, tail):
    view, _decision = ready(client, case := make_case(), models[1], OPEN_DIRECTION + tail.encode())
    assert pairs(client, case, view) == [(2, "收"), (3, "付")]


def test_a_second_table_shows_its_own_rows(client, make_case, models):
    tail = "\n合成第二表,,第二表说明,,\n交易时间,交易金额,标记,账号,对方\n2026-02-01 10:00:00,7.00,入,SYN-A,SYN-B\n"
    models[1]["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    view = preview(client, case := make_case(), OPEN_DIRECTION + tail.encode())
    assert import_queue.settle(client.app, 10)
    # The first table's column holds the title's text too and is not suggested.
    assert pairs(client, case, view) == [(8, "入")]


def test_each_sheet_shows_its_own_rows(client, make_case, models):
    case = make_case()
    models[1]["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    view = preview(client, case, workbook(
        [HEAD, ["2026-01-01 10:00:00", 100.25, "付", "SYN-A", "SYN-B"], ["2026-01-01 10:05:00", 22.5, "付", "SYN-A", "SYN-C"],
         ["2026-01-01 10:07:00", 3, "收", "SYN-A", "SYN-D"]],
        [["合成标题"], HEAD, ["2026-01-02 10:00:00", 1.25, "出", "SYN-A", "SYN-B"], ["2026-01-02 10:05:00", 2.5, "入", "SYN-A", "SYN-C"]],
    ), "synthetic.xlsx")
    assert import_queue.settle(client.app, 10)
    body = shown(client, case, view).raise_for_status().json()["columns"]
    assert {column["position"].split(":")[1]: [(row["source_row"], row["value"]) for row in column["values"]] for column in body} == {
        "0": [(2, "付"), (4, "收")], "1": [(3, "出"), (4, "入")]}


def test_a_member_of_an_archive_is_read(client, make_case, models):
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("合成一.csv", OPEN_DIRECTION)
        archive.writestr("合成二.csv", WITH_BLANKS)
    case = make_case()
    models[1]["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    view = preview(client, case, stream.getvalue(), "synthetic.zip")
    assert import_queue.settle(client.app, 10)
    body = shown(client, case, view).raise_for_status().json()["columns"]
    assert sorted([row["source_row"] for row in column["values"]] for column in body) == [[2, 3], [2, 4]]


def offer(view, field, column, rows):
    """A staged suggestion as `adopt` leaves it, for fields whose offer needs more than this file is about."""
    scope = {"source_sha256": db.q_raw("select sha256 from import_sessions where import_id=?", [view["import_id"]])[0]["sha256"],
             "member_path": view["ready_evidence"]["scopes"][0]["member_path"], "header_row": 1, "region_last_row": rows[-1],
             "preview_revision": view["ready_evidence"]["revision"]}
    return {"kind": "column_use_decision", "version": 1, "scope": scope, "field": field, "column": column, "shown_rows": rows,
            "heading_sha256": "0" * 64, "header_sha256": "0" * 64, "basis": "remembered_confirmation", "proof": {"kind": "none"},
            "admission": "confirm_required", "first": [], "review": None, "material_sha256": "0" * 64, "material_counts": {},
            "runtime_revision": None, "gate": {}}


def test_a_workbooks_date_is_shown_as_a_date(client, make_case):
    case = make_case()
    view = preview(client, case, workbook([
        [*HEAD, "合成时刻"], [datetime(2026, 1, 1, 10, 1), 1, "收", "SYN-A", "SYN-B", datetime(2026, 1, 1, 10, 1)],
        [datetime(2026, 1, 2, 11, 2), 2, "付", "SYN-A", "SYN-C", datetime(2026, 1, 2)]]), "synthetic.xlsx")
    revision = view["ready_evidence"]["revision"]
    import_queue._stage(case, view["import_id"], revision, f"{revision[:12]}:0:1:counter_name", offer(view, "counter_name", 6, [2, 3]))
    shown_now = pairs(client, case, view)
    assert [row for row, _text in shown_now] == [2, 3]
    assert shown_now[0][1].startswith("2026-01-01") and "10:01" in shown_now[0][1] and shown_now[1][1].startswith("2026-01-02")


def test_a_long_cell_is_cut_and_marked(client, make_case):
    case = make_case()
    view = preview(client, case, OPEN_DIRECTION.decode().replace("SYN-B", LONG).encode())
    revision = view["ready_evidence"]["revision"]
    import_queue._stage(case, view["import_id"], revision, f"{revision[:12]}:0:1:counter_name", offer(view, "counter_name", 5, [2, 3]))
    [column] = shown(client, case, view).raise_for_status().json()["columns"]
    assert column["values"] == [{"source_row": 2, "value": LONG[:64], "excerpt": True},
                                {"source_row": 3, "value": "SYN-C", "excerpt": False}]


def test_a_column_that_cannot_be_read_yet_is_left_out(client, make_case, models):
    case = make_case()
    view, _decision = ready(client, case, models[1])
    revision = view["ready_evidence"]["revision"]
    db.x("update import_sessions set stage='importing', request_json=json_merge_patch(request_json, ?) where import_id=?",
         [f'{{"{import_queue.COMMITTED_REVISION}":"{revision}","_ready_evidence_v1":null}}', view["import_id"]])
    try:
        assert shown(client, case, view).raise_for_status().json() == {"revision": revision, "columns": []}
    finally:
        db.x("update import_sessions set stage='error' where import_id=?", [view["import_id"]])


def test_past_the_time_limit_the_rest_is_left_for_the_next_request(client, make_case, models, monkeypatch):
    case = make_case()
    models[1]["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    rows = [HEAD, ["2026-01-01 10:05:00", 22.5, "付", "SYN-A", "SYN-C"], ["2026-01-01 10:07:00", 3, "收", "SYN-A", "SYN-D"]]
    view = preview(client, case, workbook(rows, rows, rows), "synthetic.xlsx")
    assert import_queue.settle(client.app, 10)
    monkeypatch.setattr(import_shown_values, "SECONDS", -1)
    left = [row["position"] for row in staged(client, case, view).json()["decisions"]]
    assert len(left) == 3
    while left:
        [column] = shown(client, case, view, positions=left).raise_for_status().json()["columns"]
        assert [row["value"] for row in column["values"]] == ["付", "收"]
        left.remove(column["position"])


def test_a_late_suggestion_of_an_imported_source_shows_them_too(client, make_case, models):
    case = make_case()
    view, decision = imported_with_a_late_answer(client, case, models[1])
    [column] = shown(client, case, view).raise_for_status().json()["columns"]
    assert column == {"position": decision["position"], "values": [
        {"source_row": 2, "value": "收", "excerpt": False}, {"source_row": 3, "value": "付", "excerpt": False}]}


def test_another_case_an_old_revision_and_a_withdrawn_import_get_none(client, make_case, models):
    case, other = make_case(), make_case("Synthetic other case")
    view, decision = imported_with_a_late_answer(client, case, models[1])
    assert shown(client, other, view, positions=[decision["position"]]).status_code == 404
    assert shown(client, case, view, "0" * 32, [decision["position"]]).status_code == 409
    batch = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}").json()["result"]["batch_id"]
    client.delete(f"/api/v1/cases/{case}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": batch}).raise_for_status()
    assert shown(client, case, view, positions=[decision["position"]]).status_code == 409


def test_a_preview_replaced_while_the_file_is_read_gets_none(client, make_case, models, monkeypatch):
    case = make_case()
    view, _decision = ready(client, case, models[1])
    read = import_originals.read_cells

    def replaced(*args, **kwargs):
        found = read(*args, **kwargs)
        client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                    json={"mode": view["mode"], "mapping": view["mapping"]}).raise_for_status()
        return found

    monkeypatch.setattr(import_originals, "read_cells", replaced)
    assert shown(client, case, view).status_code == 409


def test_an_original_that_cannot_be_read_by_cell_keeps_the_suggestion(client, make_case, models, monkeypatch):
    case = make_case()
    view, decision = ready(client, case, models[1])

    def broken(*args, **kwargs):
        raise ValueError("synthetic")

    monkeypatch.setattr(import_originals, "read_cells", broken)
    assert shown(client, case, view).raise_for_status().json()["columns"] == [{"position": decision["position"], "values": []}]
    assert [row["status"] for row in staged(client, case, view).json()["decisions"]] == ["suggested"]


def test_an_original_that_cannot_be_opened_this_time_is_asked_again(client, make_case, models, monkeypatch):
    case = make_case()
    view, decision = ready(client, case, models[1])
    read, failed = import_originals.read_cells, []

    def once(*args, **kwargs):
        if not failed:
            failed.append(True)
            raise OSError("synthetic")
        return read(*args, **kwargs)

    monkeypatch.setattr(import_originals, "read_cells", once)
    assert shown(client, case, view).raise_for_status().json()["columns"] == []
    [column] = shown(client, case, view).raise_for_status().json()["columns"]
    assert column["position"] == decision["position"] and column["values"]


@pytest.mark.parametrize("column,values", [(5, [(2, "SYN-B"), (3, "SYN-C")]), (6, [(2, "SYN-D")])])
def test_a_cell_with_a_shared_formula_hides_only_itself(client, make_case, column, values):
    source = BytesIO(workbook([[*HEAD, "合成备注"], ["2026-01-01 10:01:00", 1, "收", "SYN-A", "SYN-B", "SYN-D"],
                               ["2026-01-02 11:02:00", 2, "付", "SYN-A", "SYN-C", "SYN-E"]]))
    shared = BytesIO()
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(shared, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            if name.endswith("sheet1.xml"):
                data, changed = re.subn(rb'<c r="F3".*?</c>', b'<c r="F3" t="str"><f t="shared" si="0"/><v>SYN-E</v></c>', data)
                assert changed == 1
            new.writestr(name, data)
    case = make_case()
    view = preview(client, case, shared.getvalue(), "synthetic.xlsx")
    revision = view["ready_evidence"]["revision"]
    import_queue._stage(case, view["import_id"], revision, f"{revision[:12]}:0:1:counter_name", offer(view, "counter_name", column, [2, 3]))
    assert pairs(client, case, view) == values


def test_a_superseded_offer_cannot_reuse_its_position_while_reading(client, make_case, models, monkeypatch):
    from app.services.decisions import import_queue
    case = make_case()
    view, decision = ready(client, case, models[1])
    read, display = import_originals.read_cells, import_queue._staged_for_display
    finished = False

    def current(*args, **kwargs):
        offers, issue = display(*args, **kwargs)
        if finished:
            offers = [{**row, "column": row["column"] + 1} if row["position"] == decision["position"] else row for row in offers]
        return offers, issue

    def after(*args, **kwargs):
        nonlocal finished
        found = read(*args, **kwargs)
        finished = True
        return found

    monkeypatch.setattr(import_originals, "read_cells", after)
    monkeypatch.setattr(import_queue, "_staged_for_display", current)
    result = shown(client, case, view, positions=[decision["position"]])
    assert finished and result.status_code == 200
    assert result.json()["columns"] == []

@pytest.mark.parametrize("replacement", ["column", "rows", "revision", "other_case"])
def test_an_offer_cannot_change_before_the_first_values_read(client, make_case, replacement):
    case = make_case("Synthetic offer")
    other = make_case("Other synthetic offer")
    view = preview(client, case, workbook([
        [*HEAD, "合成备注"], ["2026-01-01 10:01:00", 1, "收", "SYN-A", "SYN-B", "SYN-D"],
        ["2026-01-02 11:02:00", 2, "付", "SYN-A", "SYN-C", "SYN-E"]]), "synthetic.xlsx")
    revision = view["ready_evidence"]["revision"]
    position = f"{revision[:12]}:0:1:counter_name"
    current = offer(view, "counter_name", 5, [2, 3])
    import_queue._stage(case, view["import_id"], revision, position, current)
    [issued] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert issued["position"] == position and issued["column"] == 5

    def receipt():
        [r] = db.q_raw("""select case_id,preview_revision,decision_json,recorded_at from import_column_decisions
                         where import_id=? and position=?""", [view["import_id"], position])
        return r

    stored = receipt()
    changed = offer(view, "counter_name", 6 if replacement == "column" else 5,
                    [3] if replacement == "rows" else [2, 3])
    other_revision = ("a" if not revision.startswith("a") else "b") + revision[1:]
    target = other_revision if replacement == "revision" else revision
    changed["scope"]["preview_revision"] = target
    with pytest.raises(import_queue.ServiceError) as problem:
        import_queue._stage(other if replacement == "other_case" else case, view["import_id"], target, position, changed)
    assert problem.value.code == "ready_evidence_stale"
    assert receipt() == stored
    assert pairs(client, case, view) == [(2, "SYN-B"), (3, "SYN-C")]
    # A retry of exactly the same receipt is idempotent, including the time of first issue.
    import_queue._stage(case, view["import_id"], revision, position, current)
    assert receipt() == stored
