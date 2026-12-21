"""An independent number must mean the same thing in notes and in a proposed link."""
from functools import partial

import pytest

from app.services import import_posting_overlap as overlap
from test_automatic_table_import import preview
from test_cross_source_support import CNY_USD, base_rows, cold_reopen, funds, register, withdraw
from test_posting_citation_scope import _export, _links, _row


@pytest.mark.parametrize("wide", [False, True], ids=["narrow", "empty-summary"])
@pytest.mark.parametrize("note,slip", [
    ("SLIP_3003只供查询上一笔", "SLIP_3003"),
    ("SLIP_3003只供查询上一笔", "SLIP-3003"),
    ("", "SLIP_3003"),
], ids=["note-like-excerpt", "note-unlike-both", "one-target"])
def test_slip_reading_in_both_regions(client, database, make_case, monkeypatch, wide, note, slip):
    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    rows[2]["备注"] = note  # Outside the excerpt.
    first = register(client, cid, _export(rows, "first", wide))
    a = first["rows"][3]["flow_id"]
    rival_file = _export([dict(rows[1], 传票号="SLIP-3004")], "rival", wide)
    if note:
        rival = register(client, cid, rival_file)
    file = _export([dict(rows[1], 传票号=slip)], "excerpt", wide)
    with monkeypatch.context() as former:
        former.setattr(overlap, "held_rows", partial(overlap.held_rows, legacy_literal_numbers=True))
        previous = preview(client, cid, file[1], file[0])
        reason = "conflicting_field" if wide and not note else "transaction_valid"
        assert previous["table_summary"]["reason_counts"] == {reason: 1}

    excerpt = register(client, cid, file)
    expected = ("unresolved", "conflicting_field", None) if note else ("duplicate", "transaction_valid", a)
    assert _row(client, cid, excerpt, 2) == expected
    if not note:
        # A clean independent slip is usable even before another payment
        # with this serial arrives. The third source must not move the link.
        assert funds(client, cid) == (4, CNY_USD)
        rival = register(client, cid, rival_file)
    b = rival["rows"][2]["flow_id"]
    assert a and b and a != b
    links = [(first["source_id"], 3, a)]
    if not note:
        links.append((excerpt["source_id"], 2, a))
    cold_reopen(database)
    assert _row(client, cid, excerpt, 2) == expected
    assert _links(client, cid, a) == sorted(links)
    assert _links(client, cid, b) == [(rival["source_id"], 2, b)]
    totals = (5, [{"currency": "CNY", "amount": "78.25"}, {"currency": "USD", "amount": "9.36"}])
    assert funds(client, cid) == totals
    assert withdraw(client, cid, excerpt) == 200
    assert _links(client, cid, a) == [(first["source_id"], 3, a)]
    assert _links(client, cid, b) == [(rival["source_id"], 2, b)]
    assert funds(client, cid) == totals


def test_single_match_allows_only_the_proven_number_to_differ(client, make_case):
    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    first = register(client, cid, _export(rows, "first", True))
    fid = first["rows"][3]["flow_id"]
    changed = dict(rows[1], 传票号="SLIP_3003", 交易网点名称="另一网点")
    excerpt = register(client, cid, _export([changed], "excerpt", True))
    assert _row(client, cid, excerpt, 2) == ("unresolved", "conflicting_field", None)
    assert _links(client, cid, fid) == [(first["source_id"], 3, fid)]
    assert funds(client, cid) == (4, CNY_USD)


@pytest.mark.parametrize("note,cited", [
    ("SLIP_3003", True),
    ("见ＮＯ．ＳＬＩＰ＿３００３，仅供查询", True),
    ("查询 slip 3003。", True),
    ("reference SLIP 3003 only", True),
    ("No.SLIP 3003 仅供查询", True),
    ("前笔X-SLIP_3003", False),
    ("另见SLIP-30030", False),
    ("另见SLIP_03003", False),
    ("另见SLIP_30 03", False),
])
def test_secondary_reference_must_be_a_whole_issued_number(note, cited):
    rows = [["PUBLIC-3", " SLIP-3003\t", ""], ["PUBLIC-4", "", note]]
    region = overlap._RegionCitations(rows, 1, 2, {0, 1}, legacy_citations=False, number_columns={1})
    assert region.status(1, rows[0], 0, [(0, rows[0][0])]) == "exclusive"
    assert region.status(1, rows[0], 1, [(1, rows[0][1])]) == ("reference_in_note" if cited else "exclusive")
