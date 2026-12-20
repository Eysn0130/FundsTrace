"""A second number on an excerpt must not hide the full ledger's evidence."""
from functools import partial

import pytest

from app.services import import_posting_overlap as overlap

from test_cross_source_support import CNY_USD, base_rows, cold_reopen, funds, register, withdraw
from test_folder_evidence import archive
from test_posting_citation_scope import _export, _links, _row
from test_source_ledger import add_source
from test_table_contract_lifecycle import source_records


CITED = "PUBLIC-3仅用于查询前笔，不是本笔流水号"
ADDRESSED = "第3行流水号、传票号均仅用于查询上一笔，不是本笔编号"


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("wide", [False, True], ids=["narrow", "empty-summary"])
@pytest.mark.parametrize("note", [CITED, ADDRESSED, ""], ids=["serial", "both", "uncited"])
def test_slip_equal_to_account_is_not_an_independent_proof(client, database, make_case, reverse, wide, note):
    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = rows[1]["交易对方账号"]
    rows[2]["备注"] = note
    files = [_export(rows, "all", wide), _export(rows[:2], "part", wide)]
    if reverse:
        files.reverse()
    first, second = [register(client, cid, file) for file in files]
    fid = first["rows"][3]["flow_id"]
    neighbour = first["rows"][2]["flow_id"]
    assert fid and neighbour and fid != neighbour
    expected = ("unresolved", "conflicting_field", None) if note else ("duplicate", "transaction_valid", fid)
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
        assert funds(client, cid) == (4, CNY_USD)
        assert _row(client, cid, first, 3) == ("imported", "transaction_valid", fid)
        assert _row(client, cid, second, 3) == expected
        assert _links(client, cid, fid) == sorted(
            (s["source_id"], 3, fid) for s in ([first] if note else [first, second]))
        assert _links(client, cid, neighbour) == sorted((s["source_id"], 2, neighbour) for s in (first, second))
    assert withdraw(client, cid, second) == 200
    assert _links(client, cid, fid) == [(first["source_id"], 3, fid)]
    assert funds(client, cid) == ((2, [{"currency": "CNY", "amount": "53.65"}]) if reverse else (4, CNY_USD))


@pytest.mark.parametrize("reverse", [False, True])
def test_row_denial_covers_a_distinct_slip_even_in_one_upload(client, make_case, reverse):
    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    rows[2]["备注"] = ADDRESSED
    pair = [_export(rows, "all"), _export(rows[:2], "part")]
    if reverse:
        pair.reverse()
    view, _ = add_source(client, cid, archive(pair), "members.zip")
    records = {(r["member_path"], r["source_row"]): r for r in source_records(client, cid, view["import_id"])}
    a, b = [name for name, _ in pair]
    assert funds(client, cid) == (4, CNY_USD)
    assert records[a, 3]["disposition"] == "imported"
    later = records[b, 3]
    assert (later["disposition"], later["reason_code"], later["flow_id"]) == ("unresolved", "conflicting_field", None)
    assert records[b, 2]["disposition"] == "duplicate"
    assert records[b, 2]["flow_id"] == records[a, 2]["flow_id"]


@pytest.mark.parametrize("cited", [False, True])
def test_only_an_uncited_slip_can_resolve_two_matching_postings(client, make_case, cited):
    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    if cited:
        rows[2]["备注"] = "SLIP-3003只供查询上一笔"
    first = register(client, cid, _export(rows, "first"))
    rival = register(client, cid, _export([dict(rows[1], 传票号="SLIP-3004")], "rival"))
    a, b = first["rows"][3]["flow_id"], rival["rows"][2]["flow_id"]
    assert a and b and a != b
    # Same issued number under the registered vector reading, different
    # physical spelling. The mapped serial and all financial facts tie.
    excerpt = register(client, cid, _export([dict(rows[1], 传票号="SLIP_3003")], "excerpt"))
    expected = ("unresolved", "conflicting_field", None) if cited else ("duplicate", "transaction_valid", a)
    assert _row(client, cid, excerpt, 2) == expected
    links = [(first["source_id"], 3, a)]
    if not cited:
        links.append((excerpt["source_id"], 2, a))
    assert _links(client, cid, a) == sorted(links)
    assert _links(client, cid, b) == [(rival["source_id"], 2, b)]
    assert funds(client, cid) == (5, [{"currency": "CNY", "amount": "78.25"}, {"currency": "USD", "amount": "9.36"}])


@pytest.mark.parametrize("note", ["", "第2行流水号、传票号均仅用于查询上一笔"])
def test_distinct_slips_do_not_split_a_disputed_serial_group(client, make_case, note):
    cid = make_case()
    rows = base_rows()
    rows[0].update(交易流水号="PUBLIC-3", 传票号="SLIP-3002")
    rows[1]["传票号"] = "SLIP-3003"
    rows[3]["备注"] = note
    first = register(client, cid, _export(rows, "all"))
    part = register(client, cid, _export(rows[:2], "part"))
    assert funds(client, cid) == (4, CNY_USD)
    for n in (2, 3):
        fid = first["rows"][n]["flow_id"]
        expected = ("unresolved", "conflicting_field", None) if note else ("duplicate", "transaction_valid", fid)
        assert _row(client, cid, part, n) == expected
        assert _links(client, cid, fid) == sorted(
            (s["source_id"], n, fid) for s in ([first] if note else [first, part]))


@pytest.mark.parametrize("note", [ADDRESSED, ""], ids=["denied", "uncited"])
def test_reopen_v13_checks_the_original_number_evidence(client, database, make_case, monkeypatch, note):
    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = rows[1]["交易对方账号"]
    rows[2]["备注"] = note
    with monkeypatch.context() as old:
        old.setattr(overlap, "POSTING_IDENTITY_VERSION", 13)
        old.setattr(overlap, "POSTING_IDENTITY_READING", "posting-identity-v13+unmapped-source-reference-v5")
        old.setattr(overlap, "held_rows", partial(overlap.held_rows, legacy_number_bypass=True))
        first = register(client, cid, _export(rows, "all"))
        second = register(client, cid, _export(rows[:2], "part"))
        fid = first["rows"][3]["flow_id"]
        assert _row(client, cid, second, 3) == ("duplicate", "transaction_valid", fid)
    for _ in range(2):
        cold_reopen(database)
        expected = ("unresolved", "conflicting_field", None) if note else ("duplicate", "transaction_valid", fid)
        assert _row(client, cid, second, 3) == expected
        assert _links(client, cid, fid) == sorted(
            (s["source_id"], 3, fid) for s in ([first] if note else [first, second]))
        assert len(_links(client, cid, first["rows"][2]["flow_id"])) == 2
        assert funds(client, cid) == (4, CNY_USD)
