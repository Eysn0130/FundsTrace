"""A legacy bank feedback package imports around system metadata and unreadable members.

The legacy 28-column reader refused a whole package for a __MACOSX/ folder,
._ resource forks, .DS_Store, Thumbs.db or a member without a suffix. Like the
intake's member isolation, bank-feedback-v10 skips operating-system metadata,
lists each member it cannot read as not imported and imports the rest.
Earlier reader versions keep refusing such a package, and a package with no
readable member or an unsafe or encrypted member is still refused whole.

Review of 6a27b30 (medium 2): system metadata is listed as not imported too
(system_metadata); every member not imported is registered as an attachment
member with one record, so it survives a case package and shows in the
import details; a package whose ZIP headers disagree (an open-stage error)
is refused whole, while only data failing its CRC isolates a member.
"""
import io
import zipfile

import pytest

from app import feedback_import
from test_feedback_import_api import archive, complete, preview, transaction

pytestmark = pytest.mark.usefixtures("legacy_feedback_reader")


def _with(base, extra):
    """The package ``base`` plus the members in ``extra`` (path -> bytes)."""
    result = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base)) as source, zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            target.writestr(info, source.read(info))
        for path, payload in extra.items():
            target.writestr(path, payload)
    return result.getvalue()


ROWS = [transaction(**{"交易流水号": "SYN-I1", "交易金额": "10.25"}),
        transaction(**{"交易流水号": "SYN-I2", "交易金额": "2.50", "收付标志": "进"})]
METADATA = {"__MACOSX/synthetic/._transactions.csv": b"\x00\x05\x16\x07Mac OS X",
            "synthetic/._accounts.csv": b"\x00\x05\x16\x07",
            "synthetic/.DS_Store": b"\x00\x00\x00\x01Bud1",
            "Thumbs.db": b"\xd0\xcf\x11\xe0"}
UNREADABLE = {"synthetic/README": "说明：合成样例".encode(),
              "synthetic/notes": b"synthetic note",
              "synthetic/other.csv": "列一,列二\n甲,乙\n".encode()}
# Since the intake resilience work, an uploaded package with a member other
# than CSV (or system metadata) is read by the directory rules of the table
# archive; the upload keeps the legacy reader only for CSV members.
UPLOAD_UNREADABLE = {"synthetic/other.csv": UNREADABLE["synthetic/other.csv"]}


def _case(client, name):
    return client.post("/api/v1/cases", json={"name": name}).json()["id"]


def test_system_metadata_is_skipped_and_the_package_imports(client):
    cid = _case(client, "Synthetic feedback with system metadata")
    view = preview(client, cid, _with(archive(ROWS), METADATA))
    feedback = view["feedback"]
    # v11 reads v10's member isolation with the amount-sign reading.
    assert feedback["profile"] == feedback_import.PROFILE == "funds-trace-bank-feedback-v11"
    assert [member["member_path"] for member in feedback["members"] if member["role"] != "attachment"] == [
        "synthetic/transactions.csv", "synthetic/accounts.csv"]
    assert feedback["not_imported"] == [{"member_path": path, "reason": "system_metadata"} for path in METADATA]
    assert feedback["currency_totals"] == {"CNY": "12.75"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    totals = client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"]
    assert totals == [{"currency": "CNY", "amount": "12.75"}]


def test_unreadable_members_are_listed_as_not_imported_and_the_rest_imports(client):
    cid = _case(client, "Synthetic feedback with unreadable members")
    view = preview(client, cid, _with(archive(ROWS), {**METADATA, **UPLOAD_UNREADABLE}))
    feedback = view["feedback"]
    assert [member["member_path"] for member in feedback["members"] if member["role"] != "attachment"] == [
        "synthetic/transactions.csv", "synthetic/accounts.csv"]
    assert feedback["not_imported"] == [
        *({"member_path": path, "reason": "system_metadata"} for path in METADATA),
        {"member_path": "synthetic/other.csv", "reason": "unknown_schema"}]
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    assert job["result"]["feedback"]["not_imported"] == feedback["not_imported"]
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "12.75"}]
    # The unreadable member is a file of the case, not an undecided or skipped row; system metadata is neither.
    cover, [batch] = stats["import_coverage"], client.get("/api/batches", params={"case_id": cid}).json()
    assert (cover["unread_files"], cover["unread_file_records"], batch["files_unread"]) == (1, 1, 1)
    assert batch["rows_skipped"] == job["result"]["skipped"]


def test_a_package_with_members_other_than_csv_uploads_by_the_directory_rules(client):
    cid = _case(client, "Synthetic feedback with members other than CSV")
    view = preview(client, cid, _with(archive(ROWS), {**METADATA, **UNREADABLE}))
    summary = view["table_summary"]
    assert view["feedback"] is None and summary["profile"] == "funds-trace-table-archive-v67"
    assert {member["member_path"] for member in summary["members"]} == {
        "synthetic/transactions.csv", "synthetic/accounts.csv", *METADATA, *UNREADABLE}
    assert summary["currency_totals"] == {"CNY": "12.75"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 2


@pytest.mark.parametrize("extra", [METADATA, UNREADABLE], ids=["metadata", "unreadable"])
def test_earlier_reader_versions_still_refuse_the_whole_package(extra):
    content = _with(archive(ROWS), extra)
    for version in sorted(feedback_import.SUPPORTED_PROFILES - feedback_import.ISOLATION_PROFILES
                          - feedback_import.EVIDENCE_PROFILES):
        with pytest.raises(feedback_import.FeedbackImportError):
            feedback_import.parse(io.BytesIO(content), profile=version)


def test_a_package_without_a_readable_member_is_still_refused():
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as package:
        for path, payload in {**METADATA, **UNREADABLE}.items():
            package.writestr(path, payload)
    with pytest.raises(feedback_import.FeedbackImportError):
        feedback_import.parse(io.BytesIO(content.getvalue()))


@pytest.mark.parametrize("path", ["../escape.csv", "synthetic/../../escape.csv", "/absolute.csv"])
def test_an_unsafe_member_still_refuses_the_whole_package(path):
    with pytest.raises(feedback_import.FeedbackImportError, match="unsafe_member_path"):
        feedback_import.parse(io.BytesIO(_with(archive(ROWS), {path: b"x"})))


def test_a_member_with_damaged_data_is_listed_and_the_rest_imports():
    good = archive(ROWS)
    package = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(good)) as source, zipfile.ZipFile(package, "w", zipfile.ZIP_STORED) as target:
        for info in source.infolist():
            target.writestr(info.filename, source.read(info))
        target.writestr("synthetic/copy.csv", source.read("synthetic/transactions.csv").replace(b"SYN-I1", b"SYN-C1"))
    damaged = bytearray(package.getvalue())
    damaged[damaged.index(b"SYN-C1")] = ord("X")  # the stored CRC no longer matches
    plan = feedback_import.parse(io.BytesIO(bytes(damaged)))
    assert plan["not_imported"] == [{"member_path": "synthetic/copy.csv", "reason": "invalid_archive"}]
    assert [(member["member_path"], member["role"]) for member in plan["members"]] == [
        ("synthetic/transactions.csv", "transaction"), ("synthetic/accounts.csv", "account"),
        ("synthetic/copy.csv", "attachment")]
    assert plan["stats"]["currency_totals"] == {"CNY": "12.75"}


def test_a_member_whose_zip_headers_disagree_refuses_the_whole_package():
    """An open-stage structural error (the local header names another file
    than the central directory) is no damaged member: the package is refused."""
    package = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(archive(ROWS))) as source, zipfile.ZipFile(package, "w", zipfile.ZIP_STORED) as target:
        for info in source.infolist():
            target.writestr(info.filename, source.read(info))
        target.writestr("synthetic/copy.csv", source.read("synthetic/transactions.csv"))
    content = bytearray(package.getvalue())
    name_at = content.index(b"synthetic/copy.csv")  # local headers precede the central directory
    assert bytes(content[name_at - 30:name_at - 26]) == b"PK\x03\x04"
    content[name_at + 14] = ord("x")  # the local header now names synthetic/copx.csv
    with pytest.raises(feedback_import.FeedbackImportError, match="invalid_archive"):
        feedback_import.parse(io.BytesIO(bytes(content)))


def test_members_not_imported_survive_the_case_package_and_show_in_the_records(client):
    cid = _case(client, "Synthetic feedback not imported round trip")
    view = preview(client, cid, _with(archive(ROWS), {**METADATA, **UPLOAD_UNREADABLE}))
    expected = [(item["member_path"], item["reason"]) for item in view["feedback"]["not_imported"]]
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 2

    def registered(case_id, source_id):
        response = client.get(f"/api/v1/cases/{case_id}/imports/{source_id}/records", params={"page_size": 100})
        assert response.status_code == 200, response.text
        records = response.json()["items"]
        return [(record["member_path"], record["reason_code"], record["disposition"]) for record in records
                if record["details"].get("role") == "attachment"]

    listed = registered(cid, view["import_id"])
    assert [(path, reason) for path, reason, _ in listed] == expected
    assert {disposition for path, reason, disposition in listed if reason == "system_metadata"} == {"auxiliary"}
    assert {disposition for path, reason, disposition in listed if reason != "system_metadata"} == {"unresolved"}
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("feedback.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    restored_id = restored.json()["case_id"]
    from app import db
    [source] = db.q_raw("select source_id from import_sources where case_id=?", [restored_id])
    assert registered(restored_id, source["source_id"]) == listed
    totals = client.get(f"/api/v1/cases/{restored_id}/stats").json()["amount_totals"]
    assert totals == [{"currency": "CNY", "amount": "12.75"}]


def test_members_not_imported_are_counted_apart_from_the_transactions(client):
    """Review of fa3ce0e (low 1): the registered attachments were counted as
    transactions in the totals and as skipped rows."""
    content = _with(archive([ROWS[0]]), {"synthetic/README": "说明".encode(), "synthetic/other.csv": "列一\n甲\n".encode()})
    plan = feedback_import.parse(io.BytesIO(content))
    assert [(item["member_path"], item["reason"]) for item in plan["not_imported"]] == [
        ("synthetic/README", "non_csv_member"), ("synthetic/other.csv", "unknown_schema")]
    assert (plan["stats"]["total"], plan["stats"]["ok"], plan["stats"]["skipped"], plan["stats"]["unresolved"]) == (1, 1, 0, 0)
    cid = _case(client, "Synthetic feedback counted apart")
    view = preview(client, cid, _with(archive([ROWS[0]]), {"synthetic/other.csv": "列一\n甲\n".encode()}))
    assert (view["feedback"]["transaction_total"], view["feedback"]["unresolved"]) == (1, 0)
    job = complete(client, cid, view)
    assert job["stage"] == "done"
    assert (job["result"]["total"], job["result"]["ok"], job["result"]["skipped"]) == (1, 1, 0)
