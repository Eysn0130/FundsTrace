"""An upload is not a physical member. Check old links against the row that booked the flow."""
from functools import partial

import pytest

from app.services import import_posting_overlap as overlap
from test_cross_source_support import CNY_USD, base_rows, cold_reopen, funds
from test_folder_evidence import archive
from test_posting_citation_scope import _export
from test_source_ledger import add_source
from test_table_contract_lifecycle import source_records


def _register_v12(client, case, monkeypatch, members):
    with monkeypatch.context() as previous:
        previous.setattr(overlap, "POSTING_IDENTITY_VERSION", 12)
        previous.setattr(overlap, "POSTING_IDENTITY_READING", "posting-identity-v12+unmapped-source-reference-v5")
        previous.setattr(overlap, "held_rows", partial(overlap.held_rows, legacy_citations=True))
        _, job = add_source(client, case, archive(members), "both.zip")
    return job["result"]


def _locations(client, case, fid):
    page = client.get(f"/api/v1/cases/{case}/flows/{fid}/sources").raise_for_status().json()
    assert page["total"] == len(page["items"])
    return sorted((r["member_path"], r["member_row"], r["disposition"]) for r in page["items"])


@pytest.mark.parametrize("variant", ["ordinary", "reverse", "direct", "uncited"])
def test_old_archive_support_is_checked_across_members(client, database, make_case, monkeypatch, variant):
    case = make_case()
    rows = base_rows()
    if variant != "uncited":
        rows[2]["备注"] = "PUBLIC-3仅用于查询前笔，不是本笔流水号"
    members = [_export(rows, "all"), _export(rows if variant == "direct" else rows[:2], "part")]
    if variant == "reverse":
        members.reverse()
    receipt = _register_v12(client, case, monkeypatch, members)
    sid = receipt["source_id"]
    first, later = (name for name, _ in members)
    before = {(r["member_path"], r["source_row"]): r for r in source_records(client, case, sid)}
    target, other = (before[first, n]["flow_id"] for n in (3, 2))
    both = sorted([(first, 3, "imported"), (later, 3, "duplicate")])
    assert _locations(client, case, target) == both
    rejected = variant in ("ordinary", "reverse")
    for _ in range(2):
        cold_reopen(database)
        assert _locations(client, case, target) == ([(first, 3, "imported")] if rejected else both)
        assert _locations(client, case, other) == sorted([(first, 2, "imported"), (later, 2, "duplicate")])
        assert funds(client, case) == (4, CNY_USD)
        assert client.get(f"/api/v1/cases/{case}/imports/{sid}").raise_for_status().json()["result"] == receipt
        records = {(r["member_path"], r["source_row"]): r for r in source_records(client, case, sid)}
        row = records[later, 3]
        assert (row["disposition"], row["reason_code"], row["flow_id"]) == (
            ("unresolved", "conflicting_field", None) if rejected else ("duplicate", "transaction_valid", target))
        history = database.q_raw("""select r.member_path,r.source_row,h.flow_id from retired_duplicate_support h
            join import_records r using(case_id,source_id,record_no) where h.case_id=? and h.source_id=?""",
            [case, sid])
        assert history == ([{"member_path": later, "source_row": 3, "flow_id": int(target)}] if rejected else [])


def test_old_single_member_keeps_its_own_reprint(client, database, make_case, monkeypatch):
    case = make_case()
    rows = base_rows()
    rows.insert(2, rows[1].copy())
    receipt = _register_v12(client, case, monkeypatch, [_export(rows, "one")])
    records = source_records(client, case, receipt["source_id"])
    [fid] = [r["flow_id"] for r in records if r["source_row"] == 3]
    expected = [("one.csv", 3, "imported"), ("one.csv", 4, "duplicate")]
    assert _locations(client, case, fid) == expected
    cold_reopen(database)
    assert _locations(client, case, fid) == expected
    assert funds(client, case) == (4, CNY_USD)
