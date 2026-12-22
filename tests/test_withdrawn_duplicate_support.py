"""A withdrawal can also remove the proof for a different batch's last link."""
import pytest

from app import evidence_resolution
from test_cross_source_support import CNY_USD, base_rows, cold_reopen, funds, register, withdraw
from test_posting_citation_scope import _export, _links, _row


RIVAL = [{"currency": "CNY", "amount": "13.44"}]
BOTH = [{"currency": "CNY", "amount": "78.25"}, {"currency": "USD", "amount": "9.36"}]


def _track(client, cid, ids):
    client.post("/api/track", json={"case_id": cid, "flow_ids": list(map(int, ids))}).raise_for_status()


def _check(client, cid, links, totals, tracked, graph_totals):
    assert funds(client, cid) == (len(links), totals)
    items = client.get(f"/api/v1/cases/{cid}/flows?granularity=observations").raise_for_status().json()["items"]
    assert {r["id"] for r in items} == set(links)
    for fid, positions in links.items():
        assert _links(client, cid, fid) == sorted((s["source_id"], n, fid) for s, n in positions)
    graph = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()
    assert set(map(str, graph["tracked_ids"])) == set(tracked)
    assert {r["currency"]: r["upper"] for r in graph["funds"]["totals"]} == {
        r["currency"]: r["amount"] for r in graph_totals}


@pytest.mark.parametrize("wide,excerpt_first,cited", [
    pytest.param(False, True, False, id="narrow-fxcwrza"),
    pytest.param(False, False, False, id="narrow-fcxwrza"),
    pytest.param(True, True, False, id="wide-fxcwrza"),
    pytest.param(True, False, False, id="wide-fcxwrza"),
    pytest.param(True, True, True, id="retired-before-withdrawal"),
])
def test_last_complete_copy_withdrawal(client, database, make_case, wide, excerpt_first, cited, monkeypatch):
    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    if cited:
        rows[2]["备注"] = "SLIP-3003只供查询上一笔"
    reason = "conflicting_field" if cited else "registered_original_unreadable"
    full = _export(rows, "first", wide)
    part = _export([rows[1]], "excerpt", wide)
    first = register(client, cid, full)
    copy_file = ("copy.csv", full[1])
    if excerpt_first:
        excerpt = register(client, cid, part)
        copy = register(client, cid, copy_file)
    else:
        copy = register(client, cid, copy_file)
        excerpt = register(client, cid, part)
    url = f"/api/v1/cases/{cid}"
    sid = excerpt["source_id"]
    receipt = client.get(f"{url}/imports/{sid}").raise_for_status().json()["result"]
    assert receipt["rows_dup"] == 1

    a = first["rows"][3]["flow_id"]
    links = {row["flow_id"]: [(copy, n)] for n, row in first["rows"].items()}
    links[a].append((excerpt, 2))
    _track(client, cid, links)
    assert withdraw(client, cid, first) == 200
    _check(client, cid, links, CNY_USD, links, CNY_USD)
    assert database.q_raw("select batch_id from flows where case_id=? and id=?", [cid, a]) == [
        {"batch_id": int((excerpt if excerpt_first else copy)["batch_id"])}]

    if cited:
        other = register(client, cid, ("other.csv", full[1]))
    rival = register(client, cid, _export([dict(rows[1], 传票号="SLIP-3004")], "rival", wide))
    b = rival["rows"][2]["flow_id"]
    assert b and b not in links
    links[b] = [(rival, 2)]
    if cited:
        # The competitor already retired the excerpt, but the complete
        # copy still proves the observation until the next withdrawal.
        assert withdraw(client, cid, other) == 200
        assert database.q_raw("select batch_id from flows where case_id=? and id=?", [cid, a]) == [
            {"batch_id": int(copy["batch_id"])}]
        links[a] = [(copy, 3)]
        assert _row(client, cid, excerpt, 2) == ("unresolved", reason, None)
    _track(client, cid, [b])
    _check(client, cid, links, BOTH, links, BOTH)

    if wide and excerpt_first and not cited:
        # Fail after last-link settlement, before publishing the new projection.
        def fail(case_id):
            assert database.q_raw("select id from flows where case_id=?", [case_id]) == [{"id": int(b)}]
            raise RuntimeError("synthetic projection failure")

        with monkeypatch.context() as patch:
            patch.setattr(evidence_resolution, "rebuild", fail)
            with pytest.raises(RuntimeError, match="synthetic projection failure"):
                withdraw(client, cid, copy)
        assert not database.q_raw("select 1 from retired_duplicate_support where case_id=?", [cid])
        assert _row(client, cid, excerpt, 2) == ("duplicate", "transaction_valid", a)
        _check(client, cid, links, BOTH, links, BOTH)

    assert withdraw(client, cid, copy) == 200
    links = {b: [(rival, 2)]}
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
        _check(client, cid, links, RIVAL, [b], RIVAL)
        assert _row(client, cid, excerpt, 2) == ("unresolved", reason, None)
        assert database.q_raw("select source_id,record_no,flow_id from retired_duplicate_support where case_id=?",
                              [cid]) == [{"source_id": sid, "record_no": 1, "flow_id": int(a)}]

    again = register(client, cid, ("again.csv", full[1]))
    assert all(row["disposition"] == "imported" for row in again["rows"].values())
    links.update({row["flow_id"]: [(again, n)] for n, row in again["rows"].items()})
    assert a not in links and len(links) == 5
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
        _check(client, cid, links, BOTH, [b], RIVAL)
        assert _row(client, cid, excerpt, 2) == ("unresolved", reason, None)
        assert client.get(f"{url}/imports/{sid}").raise_for_status().json()["result"] == receipt
        assert client.get(f"{url}/sources/{sid}/file").raise_for_status().content == part[1]


def _reread_and_revert(client, database, cid, monkeypatch, excerpt, unlocated):
    from app.services import upgrade_reread

    url = f"/api/v1/cases/{cid}"
    receipt_url = url + "/imports/" + excerpt["source_id"]
    receipt = client.get(receipt_url).raise_for_status().json()["result"]

    def check():
        assert funds(client, cid) == ((5, BOTH) if unlocated else (1, RIVAL))
        if unlocated:
            assert not _links(client, cid, unlocated)
        assert _row(client, cid, excerpt, 2) == ("unresolved", "registered_original_unreadable", None)
        assert client.get(receipt_url).raise_for_status().json()["result"] == receipt

    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    view = client.get(url + "/reread").raise_for_status().json()
    assert view["revert_available"] and view["revert_revision"]
    assert view["summary"]["total"] == 0
    check()
    body = {"expected_revision": view["revert_revision"]}
    assert client.post(url + "/reread/revert", json=body).raise_for_status().json()["state"] == "reverted"
    check()
    assert client.post(url + "/reread/revert", json=body).status_code == 409
    cold_reopen(database)
    check()


@pytest.mark.parametrize("proven,reread", [
    pytest.param(True, False, id="withdrawal-proved"),
    pytest.param(False, False, id="ambiguous-history"),
    pytest.param(True, True, id="withdrawal-proved-p5-revert"),
    pytest.param(False, True, id="ambiguous-history-p5-revert"),
])
def test_upgrade_retires_only_a_proven_last_withdrawal(client, database, make_case, monkeypatch, proven, reread):
    from app.services import duplicate_support
    from test_direct_copy_support import _locator

    cid = make_case()
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    full = _export(rows, "first", False)
    first = register(client, cid, full)
    x = register(client, cid, _export([rows[1]], "excerpt", False))
    copy = register(client, cid, ("copy.csv", full[1]))
    assert withdraw(client, cid, first) == 200
    rival = register(client, cid, _export([dict(rows[1], 传票号="SLIP-3004")], "rival", False))
    a, b = first["rows"][3]["flow_id"], rival["rows"][2]["flow_id"]
    # Reproduce the pre-v18 storage ownership. The old code retired X but
    # settled only the deleted batch. Do not change amounts or source rows.
    with monkeypatch.context() as old:
        old.setattr(duplicate_support, "settle_withdrawn_flows", lambda *_: [])
        assert withdraw(client, cid, copy) == 200
    assert not _links(client, cid, a)
    assert funds(client, cid) == (2, [{"currency": "CNY", "amount": "26.88"}])
    if not proven:
        _locator(database, cid, first["source_id"], {"2": None})
    with database.transaction():
        duplicate_support.recheck(cid, {x["source_id"]: 17})
    audit = database.q_raw("""select json_extract_string(details_json,'$._withdrawn_observation.original') as origin
                              from retired_duplicate_support where case_id=? and flow_id=?""", [cid, a])
    assert audit == [{"origin": first["source_id"] if proven else None}]
    assert funds(client, cid) == ((1, RIVAL) if proven else (2, [{"currency": "CNY", "amount": "26.88"}]))
    assert _row(client, cid, x, 2)[0] == "unresolved"
    if reread:
        if not proven:
            # X and the competing receipt alone both require review. Give
            # P5 a real change of ownership on the independent PUBLIC-2.
            prior = register(client, cid, _export([rows[0]], "prior"))
            held = register(client, cid, ("held.csv", full[1]))
            assert held["rows"][3]["disposition"] == "unresolved"
        _reread_and_revert(client, database, cid, monkeypatch, x, None if proven else a)
        assert _links(client, cid, b) == [(rival["source_id"], 2, b)]
        if not proven:
            assert _row(client, cid, prior, 2) == ("imported", "transaction_valid", prior["rows"][2]["flow_id"])
    if proven:
        repeat = register(client, cid, _export([rows[1]], "excerpt-replay", False))
        assert repeat["rows"][2]["disposition"] == "unresolved"
        assert funds(client, cid) == (1, RIVAL)
    again = register(client, cid, ("again.csv", full[1]))
    assert again["rows"][3]["disposition"] == ("imported" if proven else "unresolved")
    assert funds(client, cid) == (5, BOTH)
    cold_reopen(database)
    assert funds(client, cid) == (5, BOTH)
    assert _links(client, cid, b) == [(rival["source_id"], 2, b)]
    assert _row(client, cid, x, 2)[0] == "unresolved"
    if proven:
        restored = again["rows"][3]["flow_id"]
        assert restored not in (a, b)
        assert _links(client, cid, restored) == [(again["source_id"], 3, restored)]
    else:
        assert not _links(client, cid, a)
        assert _row(client, cid, again, 3) == ("unresolved", "overlap_number_unknown", None)
        # Unlocated A still counts once and cannot supply a link. This
        # independent row in the other ledger must keep its own support.
        _track(client, cid, [b])
        label = "rival" if reread else "renamed"
        duplicate = register(client, cid, _export([dict(rows[1], 传票号="SLIP-3004")], label, False))
        assert _row(client, cid, duplicate, 2) == ("duplicate", "transaction_valid", b)
        assert _links(client, cid, b) == sorted([(s["source_id"], 2, b) for s in (rival, duplicate)])
        assert withdraw(client, cid, rival) == 200
        cold_reopen(database)
        assert funds(client, cid) == (5, BOTH)
        assert not _links(client, cid, a)
        assert _links(client, cid, b) == [(duplicate["source_id"], 2, b)]
        assert _row(client, cid, x, 2)[0] == "unresolved"
        graph = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()
        assert list(map(str, graph["tracked_ids"])) == [b]


def test_same_position_cannot_choose_the_first_of_two_targets():
    from app.services.import_posting_overlap import _proven_replay

    cell = (1, False, (("交易流水号",), ("TX-100",)), ("交易流水号", "TX-100"), False, None, False, 0)
    row = {"trade_no": "TX-100"}
    entries = [(fid, row, sid, "table.csv", "digest", 7, False) for fid, sid in [(5, "s"), (7, "t")]]
    for order in (entries, entries[::-1]):
        assert not _proven_replay(row, order[0][0], "table.csv", 7, "digest", order, {("table.csv", 7): cell},
                                  {}, {}, {("digest", 7): {5, 7}}, 1, ())
