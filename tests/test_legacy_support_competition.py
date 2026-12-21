"""A single mapped serial must not hide another posting when checking old support."""
from functools import partial

import pytest

from app.services import import_posting_overlap as overlap
from test_cross_source_support import base_rows, cold_reopen, funds, register
from test_posting_citation_scope import _export, _links, _row


def _old_support(client, cid, monkeypatch, *, note="", slip="SLIP_3003", wide=False, rival_last=False):
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    rows[2]["备注"] = note
    with monkeypatch.context() as old:
        old.setattr(overlap, "POSTING_IDENTITY_VERSION", 13)
        old.setattr(overlap, "POSTING_IDENTITY_READING", "posting-identity-v13+unmapped-source-reference-v5")
        old.setattr(overlap, "held_rows", partial(overlap.held_rows, legacy_number_bypass=True))
        first = register(client, cid, _export(rows, "first", wide))
        pair = [("rival", "SLIP-3004"), ("excerpt", slip)]
        if rival_last:
            pair.reverse()
        sources = {name: register(client, cid, _export([dict(rows[1], 传票号=value)], name, wide))
                   for name, value in pair}
        rival, excerpt = sources["rival"], sources["excerpt"]
    a, b = first["rows"][3]["flow_id"], rival["rows"][2]["flow_id"]
    assert a and b and a != b
    assert _row(client, cid, excerpt, 2) == ("duplicate", "transaction_valid", a)
    return first, rival, excerpt


def _check(client, database, cid, inputs, reason):
    first, rival, excerpt = inputs
    a, b = first["rows"][3]["flow_id"], rival["rows"][2]["flow_id"]
    assert funds(client, cid) == (5, [{"currency": "CNY", "amount": "78.25"}, {"currency": "USD", "amount": "9.36"}])
    assert _row(client, cid, first, 3) == ("imported", "transaction_valid", a)
    assert _row(client, cid, rival, 2) == ("imported", "transaction_valid", b)
    assert _links(client, cid, b) == [(rival["source_id"], 2, b)]
    assert _row(client, cid, excerpt, 2) == (
        ("unresolved", reason, None) if reason else ("duplicate", "transaction_valid", a))
    links = [(first["source_id"], 3, a)]
    if not reason:
        links.append((excerpt["source_id"], 2, a))
    assert _links(client, cid, a) == sorted(links)
    audit = database.q_raw("select source_id,record_no,flow_id from retired_duplicate_support where case_id=?", [cid])
    assert audit == ([{"source_id": excerpt["source_id"], "record_no": 1, "flow_id": int(a)}] if reason else [])


@pytest.mark.parametrize("slip,wide,rival_last", [
    ("SLIP_3003", False, False), ("SLIP-3003", False, False),
    # In the old wide reader the excerpt could already be attached when
    # the rival arrived. Only the empty summary column changes in this pair.
    ("SLIP-3003", False, True), ("SLIP-3003", True, True),
], ids=["respelled", "exact", "late-rival", "late-rival-empty-summary"])
@pytest.mark.parametrize("note", ["SLIP-3003只供查询上一笔", ""], ids=["cited", "clean"])
def test_legacy_reused_serial_needs_independent_slip_on_both_sides(
        client, database, make_case, monkeypatch, slip, note, wide, rival_last):
    cid = make_case()
    inputs = _old_support(client, cid, monkeypatch, note=note, slip=slip, wide=wide, rival_last=rival_last)
    url = f"/api/v1/cases/{cid}/imports/{inputs[2]['source_id']}"
    receipt = client.get(url).raise_for_status().json()["result"]
    for _ in range(2):
        cold_reopen(database)
        _check(client, database, cid, inputs, "conflicting_field" if note else None)
        assert client.get(url).raise_for_status().json()["result"] == receipt
    page = client.get(url + "/review", params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()
    [original] = page["items"]
    assert [cell["value"] for cell in original["original"] if cell["column"] == (22 if wide else 21)] == [slip]


def test_missing_competitor_cannot_prove_old_link_or_reactivate_it(client, database, make_case, monkeypatch, tmp_path):
    cid = make_case()
    inputs = _old_support(client, cid, monkeypatch)
    path = database.DATA_DIR / "uploads" / (inputs[1]["source_id"] + ".csv")
    moved = path.rename(tmp_path / path.name)
    cold_reopen(database)
    _check(client, database, cid, inputs, "registered_original_unreadable")
    moved.rename(path)
    cold_reopen(database)
    _check(client, database, cid, inputs, "registered_original_unreadable")


def test_reverting_an_index_repair_does_not_reinstate_a_disproved_link(client, database, make_case, monkeypatch):
    from app.services import upgrade_reread
    from test_upgrade_reread import revert_current

    cid = make_case()
    inputs = _old_support(client, cid, monkeypatch, note="SLIP-3003只供查询上一笔")
    # Keep the mislinked snapshot. An independently repairable old number
    # register on the rival makes this a real P5 revision, not a label change.
    rival = inputs[1]["source_id"]
    database.x("delete from source_number_cells where case_id=? and source_id=?", [cid, rival])
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    assert upgrade_reread.reread_case(cid) == "current"
    assert _row(client, cid, inputs[2], 2) == ("unresolved", "conflicting_field", None)
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    _check(client, database, cid, inputs, "conflicting_field")
    cold_reopen(database)
    _check(client, database, cid, inputs, "conflicting_field")
