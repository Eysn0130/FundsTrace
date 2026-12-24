"""A text PDF from upload to receipt, original lookup, withdrawal and case package. All data is invented."""
import contextlib
from datetime import datetime
import json
from pathlib import Path
import zipfile
import io
import sys

import pytest

from app import case_packages, pdf_glyphs, pdf_tables, table_archive
from app.services import imports, upgrade_reread
from pdf_forms import Page, document
from test_api_v1 import poll
from test_automatic_table_import import preview
from test_feedback_import_api import complete
from test_import_auto_resume import idle_thread
from test_intake_formats import biff_bytes
from test_intake_resilience import directory
from test_pdf_bank_import import OTHER, entries, plain_list, signed_grid, split_book
from test_table_contract_lifecycle import facts, source_records


def ledger_bytes(count=20, build=plain_list):
    ledger, rows = build(entries(count))
    return ledger.raw(rows)


def records_page(client, cid, source_id, **query):
    response = client.get(f"/api/v1/cases/{cid}/imports/{source_id}/records", params={"limit": 100, **query})
    assert response.status_code == 200, response.text
    return response.json()


def committed(client, cid, raw, name="流水.pdf"):
    view = preview(client, cid, raw, name)
    assert view["automatic"], view
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    return view, job


@pytest.mark.parametrize("name", ["流水.pdf", "流水.PDF", "流水.xls"])
def test_a_pdf_commits_like_any_other_table(client, database, make_case, name):
    cid = make_case("Synthetic PDF ledger")
    view, job = committed(client, cid, ledger_bytes(), name)
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (20, 0)
    assert (job["result"]["ok"], job["result"]["rows_dup"]) == (20, 0)
    assert len(facts(database, cid)) == 20
    request = json.loads(database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]["request_json"])
    assert request["_reading"] == pdf_tables.READING
    # The same original again adds nothing.
    again = complete(client, cid, preview(client, cid, ledger_bytes(), "副本.pdf"))
    assert (again["result"]["ok"], again["result"]["rows_dup"]) == (0, 20)


def test_each_record_opens_its_own_cells_and_page(client, make_case):
    cid = make_case("Synthetic PDF cells")
    view, _job = committed(client, cid, ledger_bytes())
    items = [item for item in records_page(client, cid, view["import_id"], include_preview=True)["items"] if item["disposition"] == "imported"]
    assert len(items) == 20
    last = items[-1]
    assert (last["details"]["document_page"], last["details"]["document_line"]) == ("2", "6")
    assert OTHER in json.dumps(last, ensure_ascii=False)


def test_a_withdrawn_pdf_leaves_nothing(client, database, make_case):
    cid = make_case("Synthetic PDF withdrawal")
    view, job = committed(client, cid, ledger_bytes())
    response = client.delete(f"/api/v1/cases/{cid}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": job["result"]["batch_id"]})
    assert response.status_code == 200, response.text
    assert not facts(database, cid)


def test_a_listing_with_a_row_left_out_and_one_printed_twice_commits_the_others(client, database, make_case):
    cid = make_case("Synthetic PDF with breaks")
    ledger, rows = signed_grid(entries(20))
    raw = ledger.raw([*rows[:8], *rows[9:15], rows[14], *rows[15:]])
    _view, job = committed(client, cid, raw)
    assert (job["result"]["ok"], job["result"]["table_summary"]["unresolved"]) == (19, 1)
    records = source_records(client, cid, job["result"]["source_id"])
    [waiting] = [record for record in records if record["reason_code"] == "pdf_unverified"]
    assert "相同" in waiting["details"]["reason"]
    [beside] = [record for record in records if "相差" in record["details"].get("reason", "") and record["flow_id"]]
    assert "第 1 页第 9 笔" in beside["details"]["reason"]
    before = facts(database, cid)
    restored = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
    assert facts(database, restored) == before


def test_an_unproved_pdf_waits_and_counts_nothing(client, database, make_case):
    cid = make_case("Synthetic PDF hold")
    ledger, rows = signed_grid(entries(20))
    del rows[1::2]
    view = preview(client, cid, ledger.raw(rows), "流水.pdf")
    assert view["table_summary"]["reason_counts"]["pdf_unverified"] == 10
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (0, 10)
    assert not view["automatic"]
    assert not facts(database, cid)


@pytest.mark.parametrize("raw, message", [
    (lambda: document([Page().image()]), pdf_tables.NO_TEXT),
    (lambda: b"not a pdf at all", "PDF"),
    (lambda: ledger_bytes()[:700], "损坏"),
])
def test_an_unreadable_pdf_writes_nothing(client, database, make_case, raw, message):
    cid = make_case("Synthetic unreadable PDF")
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("流水.pdf", raw())})
    assert response.status_code in (400, 422) and message in response.text
    assert not database.q_raw("select * from import_sessions where case_id=?", [cid])
    assert not database.q_raw("select * from import_sources where case_id=?", [cid])


@pytest.mark.parametrize("held", [False, True])
def test_a_case_package_restores_pdf_records(client, database, make_case, held):
    cid = make_case("Synthetic PDF package")
    raw = document(split_book(entries(20)))
    if held:
        ledger, rows = plain_list(entries(12))
        other, more = plain_list(entries(1, start=9_000_000))
        other.head = [[(20, "户名：测试甲"), (200, "账户：6222020200099998888"), (420, "币种：人民币")]]
        raw = document(ledger.pages(rows) + other.pages(more))
    view, _job = committed(client, cid, raw)
    assert view["table_summary"]["unresolved"] == held
    package = case_packages.export_package(cid)[0]
    restored = case_packages.import_package(package)["case_id"]
    assert facts(database, restored) == facts(database, cid)
    source = database.q_raw("select source_id, filename from import_sources where case_id=?", [restored])[0]
    assert source["filename"] == "流水.pdf"
    strip = lambda items: [{key: value for key, value in item.items() if key != "flow_id"} for item in items]
    assert strip(source_records(client, restored, source["source_id"])) == strip(source_records(client, cid, view["import_id"]))


def test_a_preview_under_an_older_reading_is_made_again(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic PDF reading change")
    view = preview(client, cid, ledger_bytes(), "流水.pdf")
    monkeypatch.setattr(pdf_tables, "READING", "pdf-v0/other")
    job = complete(client, cid, view)
    assert job["stage"] == "error" and pdf_tables.REPREVIEW_MESSAGE in json.dumps(job, ensure_ascii=False)
    assert not facts(database, cid)


CSV = ("交易时间,本方账号,对方账号,收付标志,交易金额,交易币种\n2046-04-15 08:01:00,SYN-OWN,SYN-B,出,5.11,CNY\n").encode()


def packed(route, members):
    """One preview request of members as an archive or as a chosen directory."""
    if route == "directory":
        return "directory", members
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, raw in members:
            archive.writestr(zipfile.ZipInfo(name), raw)  # The same bytes whenever it is packed.
    return "资料.zip", buffer.getvalue()


def member_preview(client, cid, route, members):
    name, body = packed(route, members)
    response = directory(client, cid, body) if route == "directory" else client.post(
        f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, body)})
    assert response.status_code == 200, response.text
    return response.json()


def failures(view):
    return {item["member_path"]: item["reason"] for item in view["table_summary"].get("member_failures", [])}


@pytest.mark.parametrize("route", ["zip", "directory"])
@pytest.mark.parametrize("name", ["附件/流水.pdf", "附件/流水.xls"])
def test_a_member_pdf_is_read_like_the_same_file_alone(client, database, make_case, name, route):
    cid = make_case("Synthetic archive with PDF")
    view = member_preview(client, cid, route, [("交易.csv", CSV), (name, ledger_bytes())])
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (21, 0) and not failures(view)
    request = json.loads(database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]["request_json"])
    [(path, reading)] = [item for item in request["_member_readings"].items() if item[1] == pdf_tables.READING]
    assert path.endswith(name)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 21, job
    items = [item for item in records_page(client, cid, view["import_id"], include_preview=True)["items"] if item["details"].get("document_page")]
    assert (items[-1]["details"]["document_page"], items[-1]["details"]["document_line"]) == ("2", "6")
    assert OTHER in json.dumps(items[-1], ensure_ascii=False)
    # The same statement alone adds nothing, and neither does it after a package round trip.
    again = complete(client, cid, preview(client, cid, ledger_bytes(), "副本.pdf"))
    assert (again["result"]["ok"], again["result"]["rows_dup"]) == (0, 20)
    restored = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
    assert facts(database, restored) == facts(database, cid)


def test_an_archive_of_a_pdf_already_imported_alone_is_refused_like_a_workbook(client, database, make_case):
    cid = make_case("Synthetic PDF then archive")
    committed(client, cid, ledger_bytes())
    before = facts(database, cid)
    name, raw = packed("zip", [("流水.pdf", ledger_bytes())])
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, raw)})
    assert (response.status_code, response.json()["error"]["code"]) == (409, "evidence_context_overlap")
    assert facts(database, cid) == before


def test_one_unproved_member_pdf_holds_only_itself(client, database, make_case):
    cid = make_case("Synthetic archive with a held PDF")
    ledger, rows = signed_grid(entries(20))
    del rows[1::2]
    view = member_preview(client, cid, "zip", [("交易.csv", CSV), ("甲.pdf", ledger_bytes()), ("乙.pdf", ledger.raw(rows))])
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (21, 10)
    assert view["table_summary"]["reason_counts"]["pdf_unverified"] == 10
    assert sum(view["table_summary"]["currency_direction_totals"]["CNY"][side] is not None for side in ("in", "out")) == 2


def test_member_pdfs_without_a_ledger_are_kept_and_say_why(client, make_case):
    cid = make_case("Synthetic archive with other PDFs")
    letter = document([Page().text(100, 100, "协查函").text(100, 140, "请予配合，联系电话见附件。")])
    unread = document([Page().text(20, 60 + 14 * index, f"2024-01-{index + 1:02d} 往来 {index + 1}.25 9{index}.50") for index in range(3)])
    view = member_preview(client, cid, "zip", [
        ("交易.csv", CSV), ("函.pdf", letter), ("扫描.pdf", document([Page().image()])), ("无表头.pdf", unread), ("坏.pdf", ledger_bytes()[:700])])
    assert view["table_summary"]["accepted"] == 1
    assert failures(view) == {
        "函.pdf": "PDF 中没有找到带交易时间和金额的流水表格", "扫描.pdf": "无法读取文字：这份 PDF 是扫描件或图片",
        "无表头.pdf": "PDF 第 1 页有流水样的行，但没有认出表头", "坏.pdf": "文件损坏或不完整，无法读取"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 1, job


@contextlib.contextmanager
def former_reading(monkeypatch):
    """The release before: a PDF in an archive was only kept, under the profile that cannot read it."""
    listed, parse = table_archive.leaf_readings, table_archive._parse

    def forget(plan):
        plan.pop(table_archive.PDF_MEMBERS_KEY, None)
        return plan
    with monkeypatch.context() as former:
        former.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION - 1)
        former.setattr(table_archive, "leaf_readings",
                       lambda source: {".bin" if reading == ".pdf" else reading for reading in listed(source) or ()})
        former.setattr(table_archive, "_parse", lambda *args, **options: forget(parse(*args, **options)))
        former.setattr(pdf_tables, "is_pdf", lambda _raw: False)
        yield former


def former_import(client, cid, monkeypatch, route, members):
    with former_reading(monkeypatch):
        view = member_preview(client, cid, route, members)
        assert complete(client, cid, view)["stage"] == "done"
    return view


def again(client, cid, view):
    """Preview the retained original of a session again, as the import dialog does."""
    response = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview", json={"mode": view["mode"], "mapping": view["mapping"]})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("route", ["zip", "directory"])
def test_an_archive_previewed_before_its_pdf_was_read_is_previewed_again(client, database, make_case, monkeypatch, route):
    cid = make_case("Synthetic archive reading change")
    with former_reading(monkeypatch):
        view = member_preview(client, cid, route, [("交易.csv", CSV), ("流水.pdf", ledger_bytes())])
    assert view["table_summary"]["accepted"] == 1
    imports.import_preview_cache.discard(view["import_id"])  # The program was restarted for its update.
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", pdf_tables.REPREVIEW)
    assert not facts(database, cid)
    view = again(client, cid, view)
    assert view["table_summary"]["accepted"] == 21 and not failures(view)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 21, job


@pytest.mark.parametrize("name", ["流水.pdf", "资料.zip"])
def test_a_preview_of_a_former_pdf_reading_is_previewed_again_and_commits(client, database, make_case, monkeypatch, name):
    cid = make_case("Synthetic PDF reading version")
    raw = ledger_bytes() if name.endswith(".pdf") else packed("zip", [("表.xls", biff_bytes("E")), ("流水.pdf", ledger_bytes())])[1]
    with monkeypatch.context() as former:
        former.setattr(pdf_tables, "READING", "pdf-v0/0")
        view = preview(client, cid, raw, name)
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", pdf_tables.REPREVIEW)
    fresh = again(client, cid, view)
    assert fresh["table_summary"]["accepted"] == view["table_summary"]["accepted"]
    job = complete(client, cid, fresh)
    assert job["stage"] == "done" and job["result"]["ok"] == view["table_summary"]["accepted"], job


@contextlib.contextmanager
def interrupted(monkeypatch, message):
    def stop(_raw):
        raise pdf_glyphs.PdfReadError(message)
    with monkeypatch.context() as stopped:
        stopped.setattr(pdf_tables, "result", stop)
        # The commit reads the original itself, as after a restart.
        stopped.setattr(imports.import_preview_cache, "take", lambda _key: None)
        yield


@pytest.mark.parametrize("message", [pdf_glyphs.STALLED, pdf_glyphs.BROKEN])
def test_a_pdf_not_read_to_its_end_at_the_commit_writes_nothing(client, database, make_case, monkeypatch, message):
    cid = make_case("Synthetic interrupted reading")
    view = member_preview(client, cid, "zip", [("交易.csv", CSV), ("流水.pdf", ledger_bytes())])
    with interrupted(monkeypatch, message):
        job = complete(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", "pdf_read_interrupted")
    assert not facts(database, cid)
    job = complete(client, cid, again(client, cid, view))
    assert job["stage"] == "done" and job["result"]["ok"] == 21, job


def test_a_pdf_not_read_to_its_end_in_the_preview_says_so(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic stalled preview")
    with interrupted(monkeypatch, pdf_glyphs.STALLED):
        view = member_preview(client, cid, "zip", [("交易.csv", CSV), ("流水.pdf", ledger_bytes())])
    assert failures(view) == {"流水.pdf": "PDF 读取超时，请拆分后重试"}
    monkeypatch.setattr(imports.import_preview_cache, "take", lambda _key: None)
    assert complete(client, cid, view)["error_code"] == "pdf_read_interrupted" and not facts(database, cid)


def test_a_child_that_ends_without_a_word_is_not_a_damaged_file(monkeypatch):
    monkeypatch.setattr(pdf_glyphs, "_command", lambda: [sys.executable, "-c", "pass"])
    for _attempt in range(2):
        with pytest.raises(pdf_glyphs.PdfReadError, match="读取中断"):
            pdf_tables.result(document([Page().text(10, 10, "合成中断")]))


def reread_state(client, cid):
    return client.get(f"/api/v1/cases/{cid}/reread").raise_for_status().json()


@pytest.mark.parametrize("route", ["zip", "directory"])
def test_an_upgrade_reads_the_pdf_an_archive_only_kept_and_can_be_reverted(client, database, make_case, monkeypatch, route):
    cid = make_case("Synthetic archive of the former reading")
    view = former_import(client, cid, monkeypatch, route, [("交易.csv", CSV), ("流水.pdf", ledger_bytes())])
    assert failures(view) == {"流水.pdf": table_archive.UNADAPTED_MEMBER_REASON}
    before = facts(database, cid)
    assert len(before) == 1
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    state = reread_state(client, cid)
    if route == "directory":
        # A directory is never replayed by itself: it is listed for the user to preview again.
        assert [item["reason"] for item in state["needs_review"]] == ["reread_needs_review"]
        assert facts(database, cid) == before
        return
    assert len(facts(database, cid)) == 21, state
    assert (state["state"], state["summary"]["added"], state["summary"]["changed"], state["summary"]["removed"]) == ("current", 20, 0, 0)
    reverted = client.post(f"/api/v1/cases/{cid}/reread/revert", json={"expected_revision": state["revert_revision"]})
    assert reverted.status_code == 200, reverted.text
    assert facts(database, cid) == before


def test_an_upgrade_that_could_not_read_a_pdf_to_its_end_is_not_settled(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic interrupted upgrade")
    former_import(client, cid, monkeypatch, "zip", [("交易.csv", CSV), ("流水.pdf", ledger_bytes())])
    before = facts(database, cid)
    with interrupted(monkeypatch, pdf_glyphs.STALLED):
        upgrade_reread.run_pending()
    [item] = reread_state(client, cid)["needs_review"]
    assert item["reason"] == "pdf_read_interrupted" and facts(database, cid) == before
    response = client.post(f"/api/v1/cases/{cid}/reread/sources/{item['source_id']}/preview")
    assert response.status_code == 200, response.text
    assert complete(client, cid, response.json())["stage"] == "done"
    assert len(facts(database, cid)) == 21


def test_archives_sharing_one_pdf_do_not_hold_up_the_rest_of_the_case(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic archives sharing a PDF")
    other = signed_grid(entries(15, start=7_000_00, day=datetime(2025, 1, 2, 9)))
    lines = [CSV, CSV.replace(b"5.11", b"6.22").replace(b"04-15", b"04-16"), CSV.replace(b"5.11", b"7.33").replace(b"04-15", b"04-17")]
    for line, statement in zip(lines, (ledger_bytes(), ledger_bytes(), other[0].raw(other[1])), strict=True):
        former_import(client, cid, monkeypatch, "zip", [("交易.csv", line), ("流水.pdf", statement)])
    before = facts(database, cid)
    assert len(before) == 3
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    state = reread_state(client, cid)
    assert (state["state"], state["summary"]["added"]) == ("current", 35), state
    assert [item["reason"] for item in state["needs_review"]] == ["evidence_context_overlap"]
    assert len(facts(database, cid)) == 38
    client.post(f"/api/v1/cases/{cid}/reread/revert", json={"expected_revision": state["revert_revision"]}).raise_for_status()
    assert facts(database, cid) == before


def test_an_archive_registered_twice_is_read_again_together(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic archive registered twice")
    for _copy in range(2):
        former_import(client, cid, monkeypatch, "zip", [("交易.csv", CSV), ("流水.pdf", ledger_bytes())])
    before = facts(database, cid)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    state = reread_state(client, cid)
    assert len(facts(database, cid)) == 21 and not state["needs_review"], state
    client.post(f"/api/v1/cases/{cid}/reread/revert", json={"expected_revision": state["revert_revision"]}).raise_for_status()
    assert facts(database, cid) == before


@pytest.mark.parametrize("name", ["__MACOSX/s.pdf", "._s.pdf", "sub/._s.xls"])
def test_a_pdf_among_system_files_never_holds_up_its_archive(client, database, make_case, monkeypatch, name):
    cid = make_case("Synthetic system files")
    members = [("交易.csv", CSV), (name, ledger_bytes())]
    job = complete(client, cid, member_preview(client, cid, "zip", members))
    assert job["stage"] == "done" and job["result"]["ok"] == 1, job
    former = make_case("Synthetic system files of the former reading")
    former_import(client, former, monkeypatch, "zip", members)
    former_import(client, former, monkeypatch, "zip", [("另.csv", CSV.replace(b"5.11", b"6.22")), ("流水.pdf", ledger_bytes())])
    upgrade_reread.run_pending()
    assert not reread_state(client, former)["needs_review"] and len(facts(database, former)) == 22


@pytest.mark.parametrize("updated", [False, True])
def test_an_interrupted_import_redone_while_its_pdf_stalls_writes_nothing(client, database, make_case, monkeypatch, updated):
    cid = make_case("Synthetic stalled redo")
    view = member_preview(client, cid, "zip", [("交易.csv", CSV), ("流水.pdf", ledger_bytes())])
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", idle_thread)
        client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit",
                    json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}).raise_for_status()
    database.x("update import_sessions set owner_token='previous-process' where import_id=?", [view["import_id"]])
    if updated:
        monkeypatch.setattr(imports, "code_identity", lambda: "synthetic-other-program")
    with interrupted(monkeypatch, pdf_glyphs.STALLED):
        assert imports.recover_interrupted() == {"recovered": 0, "resumed": 1}
        job = poll(client, cid, view["import_id"])
    assert (job["stage"], job["error_code"]) == ("error", "pdf_read_interrupted") and not facts(database, cid)
    job = complete(client, cid, again(client, cid, view))
    assert job["stage"] == "done" and job["result"]["ok"] == 21, job
