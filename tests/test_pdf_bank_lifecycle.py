"""A text PDF from upload to receipt, original lookup, withdrawal and case package. All data is invented."""
import json
from pathlib import Path
import zipfile
import io

import pytest

from app import case_packages, pdf_tables, table_archive
from app.services import upgrade_reread
from pdf_forms import Page, document
from test_automatic_table_import import preview
from test_feedback_import_api import complete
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


def test_an_unproved_pdf_waits_and_counts_nothing(client, database, make_case):
    cid = make_case("Synthetic PDF hold")
    ledger, rows = signed_grid(entries(20))
    rows.pop(8)
    view = preview(client, cid, ledger.raw(rows), "流水.pdf")
    assert view["table_summary"]["reason_counts"]["pdf_unverified"] == 19
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (0, 19)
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
            archive.writestr(name, raw)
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
    rows.pop(8)
    view = member_preview(client, cid, "zip", [("交易.csv", CSV), ("甲.pdf", ledger_bytes()), ("乙.pdf", ledger.raw(rows))])
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (21, 19)
    assert view["table_summary"]["reason_counts"]["pdf_unverified"] == 19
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


def test_an_archive_previewed_before_its_pdf_was_read_is_previewed_again(client, database, make_case):
    cid = make_case("Synthetic archive reading change")
    view = member_preview(client, cid, "zip", [("交易.csv", CSV), ("流水.pdf", ledger_bytes())])
    row = database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]
    request = json.loads(row["request_json"])
    request["_member_readings"].pop("流水.pdf")
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), view["import_id"]])
    job = complete(client, cid, view)
    assert job["stage"] == "error" and pdf_tables.REPREVIEW_MESSAGE in json.dumps(job, ensure_ascii=False)
    assert not facts(database, cid)


@pytest.mark.parametrize("route", ["zip", "directory"])
def test_an_upgrade_reads_the_pdf_an_archive_only_kept_and_can_be_reverted(client, database, make_case, monkeypatch, route):
    cid = make_case("Synthetic archive of the former reading")
    listed = table_archive.leaf_readings
    with monkeypatch.context() as former:
        former.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION - 1)
        former.setattr(pdf_tables, "is_pdf", lambda _raw: False)
        former.setattr(table_archive, "leaf_readings",
                       lambda source: {".bin" if reading == ".pdf" else reading for reading in listed(source)})
        view = member_preview(client, cid, route, [("交易.csv", CSV), ("流水.pdf", ledger_bytes())])
        assert failures(view) == {"流水.pdf": table_archive.UNADAPTED_MEMBER_REASON}
        assert complete(client, cid, view)["result"]["ok"] == 1
    before = facts(database, cid)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    state = client.get(f"/api/v1/cases/{cid}/reread").json()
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


def test_the_reading_label_names_the_locked_pdfium():
    lock = (Path(__file__).parents[1] / "requirements.txt").read_text()
    assert f"pypdfium2=={pdf_tables.PDFIUM}" in lock
