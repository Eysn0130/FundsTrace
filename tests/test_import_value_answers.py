"""The user answers the unit or the day/month order a table leaves open: preview, import, change, withdrawal.
Synthetic originals only."""
import io
import json
import zipfile

import pytest

from app import db
from app.services import upgrade_reread
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_table_answers import ledger


def text(lines):
    return ("\n".join(lines) + "\n").encode()


def questions(view, reading=None):
    return [{"member_path": document["member_path"], **{key: item[key] for key in ("header_row", "column", "reading", "value")}}
            for document in view["table_summary"]["documents"] for item in document.get("value_questions", ())
            if reading in (None, item["reading"])]


def answer(client, case, view, *values, **extra):
    return client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={
        "mode": view["mode"], "mapping": view["mapping"], "ready_revision": view["ready_evidence"]["revision"],
        "region_values": list(values), **extra})


def chosen(view, value, reading=None):
    return [{**item, "value": value} for item in questions(view, reading)]


def flows(client, case):
    items = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]
    return sorted((item["trade_time"], item["payer_account"], item["payee_account"], item["amount"], item["balance"]) for item in items)


def written(client, make_case, lines, filename="synthetic.csv"):
    """The flows of the same table where the source itself writes the answer."""
    case = make_case("Written")
    complete(client, case, preview(client, case, text(lines), filename), ready=True)
    return flows(client, case)


def test_an_upload_waits_for_the_unit_and_books_it_as_if_written(client, make_case):
    case = make_case()
    view = preview(client, case, text(ledger()))
    assert view["awaiting_answer"] is True and view["table_summary"]["accepted"] == 0
    after = answer(client, case, view, *chosen(view, "万元")).raise_for_status().json()
    assert "awaiting_answer" not in after and after["automatic"] is False
    assert after["table_summary"]["accepted"] == 3 and questions(after)[0]["value"] == "万元"
    job = complete(client, case, after, ready=True)
    assert job["stage"] == "done", job
    assert flows(client, case) == written(client, make_case, ledger("交易金额(万元)")) != []
    [reading] = job["result"]["column_readings"]
    assert (reading["reading"], reading["column"], reading["value"], reading["decided_by"], reading["basis"]) == (
        "unit", 5, "万元", "user", "用户选定")


def test_an_answer_can_be_changed_and_taken_back(client, make_case):
    case = make_case()
    view = preview(client, case, text(ledger()))
    first = answer(client, case, view, *chosen(view, "万元")).raise_for_status().json()
    second = answer(client, case, first, *chosen(first, "元")).raise_for_status().json()
    assert second["preview"][0]["amount"] != first["preview"][0]["amount"]
    again = answer(client, case, second, *chosen(second, "元")).raise_for_status().json()
    stored = json.loads(db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]["request_json"])
    assert len(stored["_column_decision_v1"]["readings"]) == 1
    back = answer(client, case, again, *chosen(again, None)).raise_for_status().json()
    assert back["awaiting_answer"] is True
    assert back["table_summary"]["accepted"] == 0 and back["table_summary"]["documents"] == view["table_summary"]["documents"]


def test_a_plain_repreview_keeps_the_answer(client, make_case):
    case = make_case()
    view = preview(client, case, text(ledger()))
    after = answer(client, case, view, *chosen(view, "元")).raise_for_status().json()
    same = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={
        "mode": after["mode"], "mapping": after["mapping"], "ready_revision": after["ready_evidence"]["revision"]}).raise_for_status().json()
    assert questions(same)[0]["value"] == "元" and same["table_summary"]["accepted"] == 3 and same["automatic"] is False


@pytest.mark.parametrize("change", ["no_question", "stale", "unversioned", "twice", "option", "with_mapping"])
def test_what_is_refused_leaves_the_preview_as_it_was(client, make_case, change):
    case = make_case()
    view = preview(client, case, text(ledger()))
    [value] = chosen(view, "元")
    extra, values = {}, [value]
    if change == "no_question":
        values = [{**value, "column": 6}]
    elif change == "stale":
        extra = {"ready_revision": "0" * 32}
    elif change == "unversioned":
        extra = {"ready_revision": None}
    elif change == "twice":
        values = [value, {**value, "value": "万元"}]
    elif change == "option":
        values = [{**value, "value": "dmy"}]
    else:
        extra = {"mapping": {key: column for key, column in view["mapping"].items() if key != "summary"}}
    assert answer(client, case, view, *values, **extra).status_code in (409, 422)
    after = answer(client, case, view, value)
    assert after.status_code == 200, after.text


def test_a_commit_takes_no_answer_and_names_its_preview(client, make_case):
    case = make_case()
    view = preview(client, case, text(ledger()))
    after = answer(client, case, view, *chosen(view, "元")).raise_for_status().json()
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/commit"
    body = {"mode": after["mode"], "mapping": after["mapping"], "mark_accounts": []}
    assert client.post(url, json={**body, "ready_revision": after["ready_evidence"]["revision"],
                                  "region_values": chosen(view, "元")}).status_code == 422
    assert client.post(url, json=body).status_code == 409
    assert flows(client, case) == []


def test_blank_unit_cells_import_first_and_are_answered_after(client, make_case):
    case = make_case()
    head = "交易时间,本方账号,对方账号,收付标志,交易金额,单位,备注"
    def table(blank):
        return [head, *(f"2026-07-{day:02d} 10:00:00,SYN-BOOK1,SYN-PEER1,入,{money},{word or blank}," for day, (money, word) in enumerate(
            (("1.5", "万元"), ("2", ""), ("3000", "元"), ("4", "")), 1))]
    view = preview(client, case, text(table("")))
    assert view["awaiting_answer"] is True and view["table_summary"]["accepted"] == 2
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and len(first := flows(client, case)) == 2
    # Reviewed again: a new preview bound to the import it replaces. Nothing moves before the user imports it.
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply"
    opened = client.post(url, json={"manual_review": True, "preview_only": True, "ready_revision": view["ready_evidence"]["revision"]})
    assert opened.status_code == 200, opened.text
    again = opened.json()["preview"]
    after = answer(client, case, again, *chosen(again, "万元")).raise_for_status().json()
    assert flows(client, case) == first and after["table_summary"]["accepted"] == 4
    job = complete(client, case, after, ready=True)
    assert job["stage"] == "done", job
    assert flows(client, case) == written(client, make_case, table("万元"))
    # Taken back the same way: row for row what stood before the answer.
    url = f"/api/v1/cases/{case}/imports/{after['import_id']}/column-decisions/apply"
    opened = client.post(url, json={"manual_review": True, "preview_only": True, "ready_revision": after["ready_evidence"]["revision"]})
    assert opened.status_code == 200, opened.text
    kept = opened.json()["preview"]
    assert questions(kept)[0]["value"] == "万元" and kept["table_summary"]["accepted"] == 4
    back = answer(client, case, kept, *chosen(kept, None)).raise_for_status().json()
    assert complete(client, case, back, ready=True)["stage"] == "done"
    assert flows(client, case) == first


DAYS = ["交易日期,本方账号,对方账号,收付标志,交易金额,备注", "03/04/2026,SYN-BOOK1,SYN-PEER1,入,10,", "05/04/2026,SYN-BOOK1,SYN-PEER1,出,20,"]


def test_one_day_order_holds_for_every_table_of_the_heading(client, make_case):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("a.csv", text(DAYS))
        archive.writestr("b.csv", text([DAYS[0], "07/08/2026,SYN-BOOK2,SYN-PEER1,入,30,"]))
    case = make_case()
    view = preview(client, case, stream.getvalue(), "synthetic.zip")
    asked = questions(view, "day_order")
    assert len(asked) == 2 and view["awaiting_answer"] is True
    split = answer(client, case, view, {**asked[0], "value": "dmy"}, {**asked[1], "value": "mdy"})
    assert split.status_code == 422, split.text
    after = answer(client, case, view, *({**item, "value": "dmy"} for item in asked)).raise_for_status().json()
    assert complete(client, case, after, ready=True)["stage"] == "done"
    assert [row[0][:10] for row in flows(client, case)] == ["2026-04-03", "2026-04-05", "2026-08-07"]


def test_a_day_order_another_member_proves_is_the_only_one_offered(client, make_case):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("a.csv", text([DAYS[0], "25/04/2026,SYN-BOOK1,SYN-PEER1,入,10,"]))
        archive.writestr("b.csv", text([DAYS[0], "07/08/2026,SYN-BOOK2,SYN-PEER1,入,30,"]))
    case = make_case()
    view = preview(client, case, stream.getvalue(), "synthetic.zip")
    [document] = [item for item in view["table_summary"]["documents"] if item.get("value_questions")]
    assert document["value_questions"][0]["options"] == ["dmy"]
    assert not any("told_day_orders" in item for item in view["table_summary"]["documents"])
    assert answer(client, case, view, *chosen(view, "mdy")).status_code == 422
    after = answer(client, case, view, *chosen(view, "dmy")).raise_for_status().json()
    assert complete(client, case, after, ready=True)["stage"] == "done"
    assert [row[0][:10] for row in flows(client, case)] == ["2026-04-25", "2026-08-07"]


BALANCED = ["交易时间,本方账号,对方账号,收付标志,交易金额(单位),账户余额",
            "2026-07-01 10:00:00,SYN-BOOK1,SYN-PEER1,入,2,900", "2026-07-02 10:00:00,SYN-BOOK1,SYN-PEER1,入,3,40",
            "2026-07-03 10:00:00,SYN-BOOK1,SYN-PEER1,出,1,7000"]


def test_a_unit_changes_or_goes_after_the_balance_was_answered(client, make_case):
    """What the balance may be hangs on the unit beside it: with another unit, or none, it is asked again."""
    case = make_case()
    first = answered(client, case, "万元", BALANCED)
    assert [item["value"] for item in questions(first, "balance_unit")] == [None]
    both = answer(client, case, first, *chosen(first, "元", "balance_unit")).raise_for_status().json()
    assert [item["value"] for item in questions(both)] == ["万元", "元"]
    changed = answer(client, case, both, *chosen(both, "千元", "unit")).raise_for_status().json()
    assert [item["value"] for item in questions(changed)] == ["千元", None]
    both = answer(client, case, changed, *chosen(changed, "元", "balance_unit")).raise_for_status().json()
    back = answer(client, case, both, *chosen(both, None, "unit")).raise_for_status().json()
    assert back["awaiting_answer"] is True and [item["value"] for item in questions(back)] == [None]
    assert answer(client, case, back, *chosen(back, None, "unit")).status_code == 422  # nothing left to take back


def test_a_table_that_waits_for_its_unit_and_its_days_asks_both(client, make_case):
    view = preview(client, make_case(), text(["交易日期,本方账号,对方账号,收付标志,交易金额(单位),备注",
                                              "03/04/2026,SYN-BOOK1,SYN-PEER1,入,10,", "05/04/2026,SYN-BOOK1,SYN-PEER1,入,20,"]))
    assert {item["reading"] for item in questions(view)} == {"unit", "day_order"}


def test_the_options_are_found_once_however_often_the_header_is_printed(client, make_case, monkeypatch):
    from app import table_answers

    calls, real = [], table_answers.unit_options
    monkeypatch.setattr(table_answers, "unit_options", lambda *args: calls.append(1) or real(*args))
    lines = ledger()
    preview(client, make_case(), text(lines))
    once = len(calls)
    calls.clear()
    preview(client, make_case("Printed again"), text(lines * 12))
    assert len(calls) == once


def test_an_answer_of_another_generation_is_asked_again(client, make_case, monkeypatch):
    case = make_case()
    view = preview(client, case, text(ledger()))
    after = answer(client, case, view, *chosen(view, "元")).raise_for_status().json()
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    base = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    body = {"mode": after["mode"], "mapping": after["mapping"], "ready_revision": after["ready_evidence"]["revision"]}
    assert client.post(base + "/commit", json={**body, "mark_accounts": []}).status_code == 409
    fresh = client.post(base + "/preview", json=body).raise_for_status().json()
    assert fresh["awaiting_answer"] is True and questions(fresh)[0]["value"] is None


def test_a_row_booked_without_the_answer_is_never_moved(client, make_case, monkeypatch):
    from app.services import import_value_answers as answers

    before = {1: (11, 1), 2: (22, 2)}
    plan = {"documents": [{"member_path": "m", "columns": ["a"], "header_rows": [1, 10], "region_columns": {"10": ["b"]}}],
            "records": [{"record_no": number, "member_path": "m", "source_row": row, "disposition": kind}
                        for number, row, kind in ((1, 2, "accepted"), (2, 11, "accepted"), (3, 12, "accepted"))]}
    place = frozenset({("m", 1, "unit", 1)})

    def check(after, **kinds):
        monkeypatch.setattr(answers, "booked", lambda _plan: after)
        rows = [{**record, "disposition": kinds.get(f"r{record['record_no']}", record["disposition"])} for record in plan["records"]]
        return answers.check(before, {**plan, "records": rows}, place)

    assert check({**before, 3: (33, 3)}) == 1
    assert check({1: (11, 9), 2: (22, 2)}) == 0  # the balance of the answered table may be read by the answer
    for after, kinds in (({1: (12, 1), 2: (22, 2)}, {}), ({2: (22, 2)}, {"r1": "unresolved"}),
                         ({1: (11, 1), 2: (22, 9)}, {}), ({1: (11, 1)}, {"r2": "cancelled"})):
        with pytest.raises(answers.ServiceError):
            check(after, **kinds)
    assert check({2: (22, 2)}, r1="cancelled") == 0  # its reversal is read now
    # The row of another table goes with it only where its reversal stands in the answered one.
    pair = plan["records"][1]
    pair["details"] = {"reversal_pair_row": "2"}
    assert check({1: (11, 1)}, r2="non_transaction") == 0
    pair["details"] = {"reversal_pair_row": "12"}
    with pytest.raises(answers.ServiceError):
        check({1: (11, 1)}, r2="non_transaction")
    plan["records"] = plan["records"][:1]
    with pytest.raises(answers.ServiceError):
        check({1: (11, 1)})  # a booked row the new reading no longer holds


BLANK = ["交易时间,本方账号,对方账号,收付标志,交易金额,单位,备注", "2026-07-01 10:00:00,SYN-BOOK1,SYN-PEER1,入,1.5,万元,",
         "2026-07-02 10:00:00,SYN-BOOK1,SYN-PEER1,入,2,,", "2026-07-03 10:00:00,SYN-BOOK1,SYN-PEER1,入,3000,元,"]


def answered(client, case, value="万元", lines=None, filename="synthetic.csv"):
    view = preview(client, case, text(lines or ledger()), filename)
    return answer(client, case, view, *chosen(view, value)).raise_for_status().json()


def stopped(client, case, view, monkeypatch):
    """A commit whose worker never ran, as a stopped process leaves it."""
    from app.services import imports

    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", lambda **kwargs: type("Idle", (), {"start": lambda self: None})())
        client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit", json={"mode": view["mode"], "mapping": view["mapping"],
                    "mark_accounts": [], "ready_revision": view["ready_evidence"]["revision"]}).raise_for_status()
    db.x("update import_sessions set owner_token='previous-process' where import_id=?", [view["import_id"]])


@pytest.mark.parametrize("updated", [False, True])
def test_an_interrupted_import_keeps_the_answer_or_waits_for_the_user(client, make_case, monkeypatch, updated):
    from app.services import imports
    from test_import_column_decision import finished

    case = make_case()
    view = answered(client, case)
    stopped(client, case, view, monkeypatch)
    if updated:
        request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]["request_json"])
        db.x("update import_sessions set request_json=? where import_id=?",
             [json.dumps({**request, imports._CODE_IDENTITY_KEY: "0" * 32}), view["import_id"]])
    imports.recover_interrupted()
    job = finished(client, case, view["import_id"])
    if updated:
        assert job["stage"] == "error" and flows(client, case) == []
    else:
        assert job["stage"] == "done" and flows(client, case) == written(client, make_case, ledger("交易金额(万元)"))


def test_an_update_rereads_what_waits_and_leaves_what_was_answered_to_the_user(client, make_case, monkeypatch):
    waiting, told = make_case("Waiting"), make_case("Told")
    view = preview(client, waiting, text(BLANK))
    assert view["awaiting_answer"] is True and view["automatic"] is True
    complete(client, waiting, view, ready=True)
    complete(client, told, answered(client, told, lines=BLANK), ready=True)
    before = flows(client, waiting), flows(client, told)
    assert [len(rows) for rows in before] == [2, 3]
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    upgrade_reread.run_pending()
    assert (flows(client, waiting), flows(client, told)) == before
    status = {case: client.get(f"/api/v1/cases/{case}/reread").raise_for_status().json() for case in (waiting, told)}
    assert status[waiting]["needs_review"] == []
    [review] = status[told]["needs_review"]
    assert review["reason"] == "reread_needs_review"
    again = client.post(f"/api/v1/cases/{told}/reread/sources/{review['source_id']}/preview").raise_for_status().json()
    assert again["awaiting_answer"] is True and questions(again)[0]["value"] is None
    after = answer(client, told, again, *chosen(again, "万元")).raise_for_status().json()
    assert complete(client, told, after, ready=True)["stage"] == "done"
    assert flows(client, told) == before[1]


def test_another_file_booked_meanwhile_does_not_refuse_the_answer(client, make_case):
    case = make_case()
    view = preview(client, case, text(ledger()), "waits.csv")
    other = preview(client, case, text([line.replace("SYN-BOOK1", "SYN-BOOK9") for line in ledger("交易金额(元)")]), "reads.csv")
    assert other["automatic"] is True and "awaiting_answer" not in other
    complete(client, case, other, ready=True)
    assert len(flows(client, case)) == 3
    after = answer(client, case, view, *chosen(view, "元"))
    assert after.status_code == 200, after.text
    complete(client, case, after.json(), ready=True)
    assert len(flows(client, case)) == 6


def test_the_answer_stays_when_the_rules_cannot_run_again(client, make_case, monkeypatch):
    from app.services.decisions import import_queue

    case = make_case()
    view = preview(client, case, text(ledger()))

    def fail(*_args, **_kwargs):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(import_queue, "apply_rules", fail)
    after = answer(client, case, view, *chosen(view, "元")).raise_for_status().json()
    assert questions(after)[0]["value"] == "元" and after["table_summary"]["accepted"] == 3


def test_the_legacy_surface_takes_no_answer(client, make_case):
    case = make_case()
    view = client.post("/api/import/preview", data={"case_id": case}, files={"file": ("synthetic.csv", text(ledger()))})
    assert view.status_code == 200, view.text
    assert "awaiting_answer" not in view.json()
    body = {"case_id": int(case), "import_id": view.json()["import_id"], "mode": view.json()["mode"], "mapping": view.json()["mapping"]}
    refused = client.post("/api/import/repreview", json={**body, "region_values": [
        {"member_path": "synthetic.csv", "header_row": 1, "column": 5, "reading": "unit", "value": "元"}]})
    assert refused.status_code != 200 or refused.json()["table_summary"]["accepted"] == 0


def test_a_package_carries_what_the_answer_booked(client, make_case):
    case = make_case()
    complete(client, case, answered(client, case), ready=True)
    exported = client.get(f"/api/cases/{case}/export")
    assert exported.status_code == 200, exported.text
    restored = client.post("/api/cases/import", files={"file": ("case.fundcase", exported.content)})
    assert restored.status_code == 200, restored.text
    assert flows(client, restored.json()["case_id"]) == flows(client, case) != []


def test_the_same_original_under_another_unit_is_not_booked_twice(client, make_case):
    case = make_case()
    complete(client, case, answered(client, case, "元"), ready=True)
    first = flows(client, case)
    view = preview(client, case, text(ledger()), "again.csv")
    response = answer(client, case, view, *chosen(view, "万元")) if view.get("awaiting_answer") else None
    if response is not None and response.status_code == 200:
        complete(client, case, response.json(), ready=True)
    assert len(flows(client, case)) == len(first), (response and response.text)


def test_one_choice_answers_a_package_of_very_many_tables(client, make_case):
    stream, members, tables = io.BytesIO(), 200, 3  # more places than the 512 a smaller cap would take
    with zipfile.ZipFile(stream, "w") as archive:
        for index in range(members):
            archive.writestr(f"t{index:03d}.csv", text([line for table in range(tables) for line in (
                DAYS[0] + f",附注{table}", f"0{table + 1}/04/2026,SYN-BOOK{index},SYN-PEER1,入,10,,")]))
    case = make_case()
    view = preview(client, case, stream.getvalue(), "synthetic.zip")
    asked = questions(view, "day_order")
    assert len(asked) == members * tables and view["awaiting_answer"] is True
    after = answer(client, case, view, *({**item, "value": "mdy"} for item in asked)).raise_for_status().json()
    assert after["table_summary"]["accepted"] == members * tables and "awaiting_answer" not in after
