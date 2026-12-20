"""A historical target can be ruled out before any replacement import runs."""

import pytest

from app.services import import_posting_overlap as overlap
from test_archive_reused_serial import export, original
from test_cross_source_support import cold_reopen
from test_folder_evidence import archive
from test_retired_duplicate_support import _facts, _legacy, _old_claim
from test_source_ledger import add_source
from test_table_contract_lifecycle import source_records


@pytest.mark.parametrize("stored", [False, True])
def test_first_read_rejects_a_disproved_target_without_assigning_another(client, database, make_case, stored):
    cid = make_case()
    _, a, b, view, receipt = _old_claim(client, database, cid, incomplete=not stored)
    sid = view["import_id"]
    if stored:
        # Same earlier misattribution with both independent numbers already registered.
        database.x("update flow_sources set flow_id=? where case_id=? and source_id=?", [b, cid, sid])
    assert _facts(client, cid, audit=0) == {a: ["one/a.csv"], b: ["selection.csv", "two/b.csv"]}
    cold_reopen(database)
    [row] = source_records(client, cid, sid)
    assert (row["disposition"], row["flow_id"], row["reason_code"]) == ("unresolved", None, "conflicting_field")
    assert "编号" in row["details"]["reason"] and "不一致" in row["details"]["reason"]
    assert row["details"]["validation_issues"] == row["reason_code"]
    assert _facts(client, cid, audit=1) == {a: ["one/a.csv"], b: ["two/b.csv"]}
    assert client.get(f"/api/v1/cases/{cid}/imports/{sid}").json()["result"] == receipt
    assert database.q_raw("select flow_id from retired_duplicate_support where case_id=? and source_id=?",
                          [cid, sid]) == [{"flow_id": int(b)}]


def test_conflict_and_unknown_keep_separate_reasons_in_one_registration(client, database, make_case, monkeypatch):
    cid = make_case()
    owner, a, b = original(client, cid)
    view, _ = add_source(client, cid, archive([("first.csv", export("SYN_P1")),
                                               ("second.csv", export("SYN_P2"))]), "selection.zip")
    sid = view["import_id"]
    _legacy(database, cid, sid)
    assert {r["member_path"]: r["flow_id"] for r in source_records(client, cid, sid)} == {
        "first.csv": a, "second.csv": b}
    # Both claims were put on the opposite observation. Only B is readable.
    database.x("""update flow_sources set flow_id=case when flow_id=? then ? else ? end
                  where case_id=? and source_id=?""", [a, b, a, cid, sid])
    for table in ("source_number_cells", "source_number_members", "source_number_unnamed"):
        database.x(f"delete from {table} where case_id=? and source_id=? and member_path='one/a.csv'", [cid, owner])
    decode, unreadable = overlap._decode_table, export("SYN-P1")
    monkeypatch.setattr(overlap, "_decode_table", lambda raw, *args: [] if raw == unreadable else decode(raw, *args))
    cold_reopen(database)
    rows = {r["member_path"]: r for r in source_records(client, cid, sid)}
    assert {name: (r["reason_code"], r["flow_id"]) for name, r in rows.items()} == {
        "first.csv": ("conflicting_field", None), "second.csv": ("overlap_number_unknown", None)}
    assert "不一致" in rows["first.csv"]["details"]["reason"]
    assert "不全" in rows["second.csv"]["details"]["reason"]
    assert _facts(client, cid, audit=2) == {a: ["one/a.csv"], b: ["two/b.csv"]}


def test_ambiguous_spelling_is_not_a_disproof_or_a_reason_to_undo_a_user_decision(
        client, database, make_case):
    from test_same_side_pending import _decide, _state

    cid = make_case()
    # P1 and P01 might be equivalent. The user already distinguished the
    # two observations. This says nothing about the legacy excerpt's target.
    owner, _ = add_source(client, cid, archive([("a.csv", export("SYN-P1")),
                                               ("b.csv", export("SYN-P01"))]), "ledger.zip")
    ids = {r["member_path"]: r["flow_id"] for r in source_records(client, cid, owner["import_id"])}
    assert _decide(client, cid, [("ledger.zip/a.csv", 2), ("ledger.zip/b.csv", 2)], "separate").status_code == 200
    view, _ = add_source(client, cid, export("SYN_P1"), "selection.csv")
    sid = view["import_id"]
    _legacy(database, cid, sid)
    assert source_records(client, cid, sid)[0]["flow_id"] == ids["a.csv"]
    database.x("update flow_sources set flow_id=? where case_id=? and source_id=?", [ids["b.csv"], cid, sid])
    cold_reopen(database)
    [row] = source_records(client, cid, sid)
    assert (row["reason_code"], row["flow_id"]) == ("overlap_number_unknown", None)
    assert "不一致" not in row["details"]["reason"]
    assert _facts(client, cid, audit=1) == {ids["a.csv"]: ["a.csv"], ids["b.csv"]: ["b.csv"]}
    assert _state(client, cid)[3] == []
