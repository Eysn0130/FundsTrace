"""A legacy bank feedback package imports around system metadata and unreadable members.

The legacy 28-column reader refused a whole package for a __MACOSX/ folder,
._ resource forks, .DS_Store, Thumbs.db or a member without a suffix. Like the
intake's member isolation, bank-feedback-v10 skips operating-system metadata,
lists each member it cannot read as not imported and imports the rest.
Earlier reader versions keep refusing such a package, and a package with no
readable member or an unsafe or encrypted member is still refused whole.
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


def _case(client, name):
    return client.post("/api/v1/cases", json={"name": name}).json()["id"]


def test_system_metadata_is_skipped_and_the_package_imports(client):
    cid = _case(client, "Synthetic feedback with system metadata")
    view = preview(client, cid, _with(archive(ROWS), METADATA))
    feedback = view["feedback"]
    assert feedback["profile"] == feedback_import.PROFILE == "funds-trace-bank-feedback-v10"
    assert [member["member_path"] for member in feedback["members"]] == [
        "synthetic/transactions.csv", "synthetic/accounts.csv"]
    assert feedback.get("not_imported", []) == []
    assert feedback["currency_totals"] == {"CNY": "12.75"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    totals = client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"]
    assert totals == [{"currency": "CNY", "amount": "12.75"}]


def test_unreadable_members_are_listed_as_not_imported_and_the_rest_imports(client):
    cid = _case(client, "Synthetic feedback with unreadable members")
    view = preview(client, cid, _with(archive(ROWS), {**METADATA, **UNREADABLE}))
    feedback = view["feedback"]
    assert [member["member_path"] for member in feedback["members"]] == [
        "synthetic/transactions.csv", "synthetic/accounts.csv"]
    assert feedback["not_imported"] == [
        {"member_path": "synthetic/README", "reason": "non_csv_member"},
        {"member_path": "synthetic/notes", "reason": "non_csv_member"},
        {"member_path": "synthetic/other.csv", "reason": "unknown_schema"}]
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    assert job["result"]["feedback"]["not_imported"] == feedback["not_imported"]
    totals = client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"]
    assert totals == [{"currency": "CNY", "amount": "12.75"}]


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
    assert [member["member_path"] for member in plan["members"]] == ["synthetic/transactions.csv", "synthetic/accounts.csv"]
    assert plan["stats"]["currency_totals"] == {"CNY": "12.75"}
