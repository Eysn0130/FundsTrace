"""A text PDF from upload to receipt, original lookup, withdrawal and case package. All data is invented."""
import json
from pathlib import Path
import zipfile
import io

import pytest

from app import case_packages, pdf_tables, table_archive
from pdf_forms import Page, document
from test_automatic_table_import import preview
from test_feedback_import_api import complete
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


@pytest.mark.parametrize("name", ["附件/流水.pdf", "附件/流水.xls"])
def test_an_archive_member_keeps_its_former_reading(client, make_case, name, monkeypatch):
    """A PDF inside an archive is never read as a table here: registered archives keep their reading."""
    monkeypatch.setattr(pdf_tables, "read", lambda raw: pytest.fail("an archive member was read as a PDF"))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("交易.csv", "交易时间,本方账号,对方账号,收付标志,交易金额,交易币种\n"
                                   "2046-04-15 08:01:00,SYN-OWN,SYN-B,出,5.11,CNY\n")
        archive.writestr(name, ledger_bytes(6))
    cid = make_case("Synthetic archive with PDF")
    view = preview(client, cid, buffer.getvalue(), "资料.zip")
    assert view["table_summary"]["accepted"] == 1


def test_the_reading_label_names_the_locked_pdfium():
    lock = (Path(__file__).parents[1] / "requirements.txt").read_text()
    assert f"pypdfium2=={pdf_tables.PDFIUM}" in lock
    assert table_archive.member_reading("a.pdf") == ".pdf"
