"""A ZIP or directory member read by the structure reading is re-read alike (F66).

A member whose data rows end in one extra comma (F2), that closes with a
print-time line (F19) or holds one misaligned middle line (F23) is read by the
structure reading on import. The overlap check re-reads registered and
uploaded originals; it must decode them by the same reading, or the member
reads as unreadable: both copies of a shared row are held (too little money)
or no number cells are recorded and a later copy is booked again. Expected
values are counted by hand from the synthetic rows: three payments of 10.00,
20.00 and 30.00 (60.00).
"""
import io
import json
import zipfile

import pytest

from app.services import import_posting_overlap
from test_feedback_import_api import complete

HEADER = ["交易时间", "本方账号", "交易对手账卡号", "交易金额", "收付标志", "交易币种"]
FULL = [[f"2026-01-0{n + 1} 10:00:00", "A-OWN", f"A-PEER{n}", amount, "出", "CNY"]
        for n, amount in enumerate(("10.00", "20.00", "30.00"))]
EXPECTED = (3, [{"currency": "CNY", "amount": "60.00"}])


def table(count, layout, numbered):
    header, body = HEADER, [list(row) for row in FULL[:count]]
    if numbered:
        header = HEADER + ["交易流水号"]
        body = [row + [f"SN-000{n}"] for n, row in enumerate(body)]
    lines = [",".join(header), *(",".join(row) for row in body)]
    if layout == "data":
        lines = [lines[0], *(line + "," for line in lines[1:])]
    elif layout == "footer":
        lines = [*lines, "打印时间：2026-02-01 10:00:00"]
    elif layout == "misaligned":
        lines = [*lines[:2], "备注,合成说明", *lines[2:]]
    return ("\n".join(lines) + "\n").encode()


def preview_of(client, case, carrier, members):
    base = f"/api/v1/cases/{case}/imports"
    if carrier == "directory":
        response = client.post(base + "/directory/preview", files=[("files", member) for member in members])
    elif carrier == "zip":
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as target:
            for name, data in members:
                target.writestr(name, data)
        response = client.post(base + "/preview", files={"file": ("pack.zip", stream.getvalue())})
    else:
        [member] = members
        response = client.post(base + "/preview", files={"file": member})
    assert response.status_code == 200, response.text[:400]
    return response.json()


def commit(client, case, view):
    job = complete(client, case, view)
    assert job["stage"] == "done", job
    return client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/records").json()["items"]


def send(client, case, carrier, members):
    return commit(client, case, preview_of(client, case, carrier, members))


def money(client, case):
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    return stats["flows"], stats["amount_totals"]


def steps(layout, numbered, carrier):
    keep = ("a.keep.csv", table(1, "plain", numbered))
    problem = ("export.csv", table(3, layout, numbered))
    normal = ("export.csv", table(3, "plain", numbered))
    return {
        "one upload": [(carrier, [keep, problem])],
        "problem then keep": [(carrier, [problem]), (carrier, [keep])],
        "keep then problem": [(carrier, [keep]), (carrier, [problem])],
        "problem then normal": [(carrier, [problem]), (carrier, [normal])],
    }


@pytest.mark.parametrize("numbered", [True, False])
@pytest.mark.parametrize("carrier", ["directory", "zip"])
@pytest.mark.parametrize("layout", ["data", "footer", "misaligned"])
def test_a_member_read_by_the_reading_meets_its_copies_like_a_plain_one(client, make_case, layout, carrier, numbered):
    for label, uploads in steps(layout, numbered, carrier).items():
        case = make_case(f"{layout} {carrier} {numbered} {label}")
        found = [send(client, case, *upload) for upload in uploads]
        assert money(client, case) == EXPECTED, (label, layout, carrier, numbered)
        reasons = [record["reason_code"] for records in found for record in records]
        assert "conflicting_field" not in reasons, (label, layout, carrier, numbered, reasons)
        # The row both copies hold is one flow: the later copy is a duplicate.
        assert "duplicate" in {record["disposition"] for record in found[-1]}, (label, layout, carrier, numbered)


@pytest.mark.parametrize("carrier", ["directory", "zip"])
def test_a_standalone_misaligned_table_then_a_container_copy(client, make_case, carrier):
    case = make_case(carrier)
    send(client, case, "alone", [("export.csv", table(3, "misaligned", True))])
    found = send(client, case, carrier, [("export.csv", table(3, "plain", True))])
    assert money(client, case) == EXPECTED
    assert {record["disposition"] for record in found} == {"duplicate"}


def number_members(database, case):
    return sorted(row["member_path"] for row in database.q(
        "select member_path from source_number_members where case_id=?", [case]))


def test_a_restored_case_meets_the_same_export_again(client, database, make_case):
    """S1 (B1 of the review of 1866aa1): the restore marks the members of a source whose readings record
    posting_identity v6 complete, so the restored case reads the same export again as the case does."""
    case = make_case()
    send(client, case, "zip", [("a.keep.csv", table(1, "plain", True)), ("export.csv", table(3, "data", True))])
    before = number_members(database, case)
    archive = client.get(f"/api/cases/{case}/export").content
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", archive)})
    assert restored.status_code == 200, restored.text
    again = restored.json()["case_id"]
    # The member marks the restore reads from the posting_identity reading (S1, B1).
    assert number_members(database, again) == before
    found = send(client, again, "zip", [("export.csv", table(3, "data", True))])
    assert money(client, again) == EXPECTED
    assert {(record["disposition"], record["reason_code"]) for record in found} == {("duplicate", "transaction_valid")}


# Registered numbers that are unknown (no number cells and no readable
# original) are not "no number": nothing can be compared, so every carrier
# holds the copy under the same reason (coordinator ruling on 5781676). Only
# rows that carry no number (placeholders included) are counted apart with a
# dot (M5, item 11).
CARRIERS = ["alone", "zip", "directory"]


@pytest.mark.parametrize("carrier", CARRIERS)
def test_a_registered_row_with_unknown_numbers_holds_its_copy(client, database, make_case, carrier):
    """Ruling 3: no number cells and no original: the copy is held for review, never booked again.

    Without a transaction number: on ft-cx1 a stored transaction number of the record's own decides
    alone (review of 8fd8bad, M5), so the rows of such an export join their flows instead."""
    case = make_case(carrier)
    send(client, case, carrier, [("export.csv", table(3, "data", False))])
    # As a source committed before its number cells were recorded, whose original was cleaned since.
    database.x("delete from source_number_cells where case_id=?", [case])
    database.x("delete from source_number_members where case_id=?", [case])
    database.x("update import_sessions set source_state='cleaned' where case_id=?", [case])
    view = preview_of(client, case, carrier, [("export.csv", table(3, "plain", False))])
    assert view["table_summary"]["reason_counts"] == {import_posting_overlap.NUMBER_UNKNOWN_REASON: 3}
    found = commit(client, case, view)
    assert money(client, case) == EXPECTED
    assert client.get(f"/api/v1/cases/{case}/stats").json()["import_coverage"]["unresolved_records"] == 3
    held = [record for record in found if record["disposition"] == "unresolved"]
    assert len(held) == 3 and {record["reason_code"] for record in held} == {import_posting_overlap.NUMBER_UNKNOWN_REASON}
    assert all(record["details"]["reason"].startswith("已登记的同一行缺少编号证据") for record in held)
    # The reason survives a case package round trip.
    archive = client.get(f"/api/cases/{case}/export").content
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", archive)})
    assert restored.status_code == 200, restored.text
    assert sorted(row["reason_code"] for row in database.q(
        "select reason_code from import_records where case_id=? and disposition='unresolved'",
        [restored.json()["case_id"]])) == [import_posting_overlap.NUMBER_UNKNOWN_REASON] * 3


@pytest.mark.parametrize("carrier", CARRIERS)
def test_an_accepted_member_that_no_longer_decodes_holds_its_rows(client, database, make_case, monkeypatch, carrier):
    """Item 2: a registered member the re-read cannot decode holds the rows it meets under its own reason.

    Without a transaction number, as above (on ft-cx1 a stored own transaction number decides alone)."""
    from app import diagnostics
    case = make_case(carrier)
    send(client, case, carrier, [("export.csv", table(3, "data", False))])
    registered = database.q("select source_id from import_sources where case_id=?", [case])[0]["source_id"]
    # Its rows' numbers can only come from its retained original now.
    database.x("delete from source_number_cells where case_id=?", [case])
    database.x("delete from source_number_members where case_id=?", [case])
    real = import_posting_overlap._decode_table
    current = {}

    def broken(raw, suffix, profile, reading, **kwargs):
        if current.get("registered"):
            raise import_posting_overlap.table.TableImportError("synthetic decode failure")
        return real(raw, suffix, profile, reading, **kwargs)

    recorded = []
    monkeypatch.setattr(diagnostics, "record", lambda event, **fields: recorded.append((event, fields)))
    original_rows = import_posting_overlap._original_rows

    def tracking(session, *args, **kwargs):
        current["registered"] = session.get("import_id") == registered
        try:
            return original_rows(session, *args, **kwargs)
        finally:
            current["registered"] = False

    monkeypatch.setattr(import_posting_overlap, "_decode_table", broken)
    monkeypatch.setattr(import_posting_overlap, "_original_rows", tracking)
    view = preview_of(client, case, carrier, [("export.csv", table(3, "plain", False))])
    assert view["table_summary"]["reason_counts"] == {import_posting_overlap.UNREADABLE_REASON: 3}
    found = commit(client, case, view)
    assert money(client, case) == EXPECTED
    held = [record for record in found if record["disposition"] == "unresolved"]
    assert {record["reason_code"] for record in held} == {import_posting_overlap.UNREADABLE_REASON} and len(held) == 3
    assert all(record["details"]["reason"].startswith("已登记原件按其读法回读失败") for record in held)
    assert ("overlap_reread_failed", {"import_id": registered, "code": import_posting_overlap.UNREADABLE_REASON}) in recorded
