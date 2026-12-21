"""A blank summary column cannot decide which posting an excerpt supports."""
import pytest

from test_cross_source_support import base_rows, cold_reopen, funds, register
from test_posting_citation_scope import _export, _links, _row


@pytest.mark.parametrize("wide", [False, True], ids=["narrow", "empty-summary"])
@pytest.mark.parametrize("slip", ["SLIP-3003", "SLIP_3003"])
@pytest.mark.parametrize("cited", [False, True], ids=["clean", "cited"])
def test_same_serial_competition_requires_independent_slip(client, database, make_case, wide, slip, cited):
    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    if cited:
        rows[2]["备注"] = "SLIP-3003只供查询上一笔"
    first = register(client, cid, _export(rows, "first", wide))
    rival = register(client, cid, _export([dict(rows[1], 传票号="SLIP-3004")], "rival", wide))
    a, b = first["rows"][3]["flow_id"], rival["rows"][2]["flow_id"]
    assert a and b and a != b
    file = _export([dict(rows[1], 传票号=slip)], "excerpt", wide)
    excerpt = register(client, cid, file)
    cold_reopen(database)
    assert funds(client, cid) == (5, [{"currency": "CNY", "amount": "78.25"}, {"currency": "USD", "amount": "9.36"}])
    url = f"/api/v1/cases/{cid}/sources/{excerpt['source_id']}/file"
    assert client.get(url).raise_for_status().content == file[1]
    expected = ("unresolved", "conflicting_field", None) if cited else ("duplicate", "transaction_valid", a)
    assert _row(client, cid, excerpt, 2) == expected
    links = [(first["source_id"], 3, a)]
    if not cited:
        links.append((excerpt["source_id"], 2, a))
    assert _links(client, cid, a) == sorted(links)
    assert _links(client, cid, b) == [(rival["source_id"], 2, b)]


@pytest.mark.parametrize("counterexample", ["cited-rival", "summary"])
def test_a_matching_slip_does_not_replace_other_checks(client, make_case, counterexample):
    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    rival_row = dict(rows[1], 传票号="SLIP-3004")
    excerpt_row = rows[1].copy()
    if counterexample == "cited-rival":
        # Checking only the proposed target would miss this restriction.
        rows[3]["备注"] = "SLIP-3004只供查询上一笔"
    else:
        excerpt_row["交易摘要"] = "不同用途"
    first = register(client, cid, _export(rows[:3], "first", True))
    rival = register(client, cid, _export([rival_row, rows[3]], "rival", True))
    excerpt = register(client, cid, _export([excerpt_row], "excerpt", True))
    assert _row(client, cid, excerpt, 2) == ("unresolved", "conflicting_field", None)
    for source, number in ((first, 3), (rival, 2)):
        fid = source["rows"][number]["flow_id"]
        assert _links(client, cid, fid) == [(source["source_id"], number, fid)]
    assert funds(client, cid) == (5, [{"currency": "CNY", "amount": "78.25"}, {"currency": "USD", "amount": "9.36"}])


@pytest.mark.parametrize("cited", [False, True], ids=["clean", "cited"])
@pytest.mark.parametrize("copy_rival", [False, True], ids=["target", "rival"])
def test_new_excerpt_checks_surviving_original_copies(client, database, make_case, cited, copy_rival):
    from test_cross_source_support import withdraw

    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    if cited:
        rows[2]["备注"] = "SLIP_3003只供查询上一笔"
    other = [dict(rows[1], 传票号="SLIP-3004")]
    a = register(client, cid, _export(rows, "first", True))
    b = register(client, cid, _export(other, "rival", True))
    copy = register(client, cid, _export(other if copy_rival else rows, "copy", True))
    assert withdraw(client, cid, b if copy_rival else a) == 200
    cold_reopen(database)
    x = register(client, cid, _export([dict(rows[1], 传票号="SLIP_3003")], "excerpt", True))
    first, rival = (a, copy) if copy_rival else (copy, b)
    left, right = first["rows"][3]["flow_id"], rival["rows"][2]["flow_id"]
    assert left and right and left != right
    expected = ("unresolved", "conflicting_field", None) if cited else ("duplicate", "transaction_valid", left)
    for _ in range(2):
        assert _row(client, cid, x, 2) == expected
        links = [(first["source_id"], 3, left)]
        if not cited:
            links.append((x["source_id"], 2, left))
        assert _links(client, cid, left) == sorted(links)
        assert _links(client, cid, right) == [(rival["source_id"], 2, right)]
        assert funds(client, cid) == (5, [{"currency": "CNY", "amount": "78.25"}, {"currency": "USD", "amount": "9.36"}])
        cold_reopen(database)


@pytest.mark.parametrize("wide,remove_first", [(False, True), (False, False), (True, True)])
@pytest.mark.parametrize("cited", [False, True])
def test_competitor_after_withdrawal_preserves_the_last_ledger(client, database, make_case, wide, remove_first, cited):
    from test_cross_source_support import withdraw

    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    if cited:
        rows[2]["备注"] = "SLIP-3003只供查询上一笔"
    first = register(client, cid, _export(rows, "first", wide))
    copy = register(client, cid, _export(rows, "copy", wide))
    owner, withdrawn = (copy, first) if remove_first else (first, copy)
    assert withdraw(client, cid, withdrawn) == 200
    usd = {"currency": "USD", "amount": "9.36"}
    assert funds(client, cid) == (4, [{"currency": "CNY", "amount": "64.81"}, usd])
    rival = register(client, cid, _export([dict(rows[1], 传票号="SLIP-3004")], "rival", wide))
    a, b = first["rows"][3]["flow_id"], rival["rows"][2]["flow_id"]
    total = (5, [{"currency": "CNY", "amount": "78.25"}, usd])
    assert funds(client, cid) == total
    assert _links(client, cid, a) == [(owner["source_id"], 3, a)]
    excerpt = register(client, cid, _export([dict(rows[1], 传票号="SLIP_3003")], "excerpt", wide))
    cold_reopen(database)
    assert funds(client, cid) == total
    expected = ("unresolved", "conflicting_field", None) if cited else ("duplicate", "transaction_valid", a)
    assert _row(client, cid, excerpt, 2) == expected
    assert _links(client, cid, a) == sorted([(owner["source_id"], 3, a)] +
                                          ([] if cited else [(excerpt["source_id"], 2, a)]))
    assert _links(client, cid, b) == [(rival["source_id"], 2, b)]
    assert withdraw(client, cid, excerpt) == 200
    assert funds(client, cid) == total
    for n in range(2, 6):
        fid = first["rows"][n]["flow_id"]
        assert _links(client, cid, fid) == [(owner["source_id"], n, fid)]
