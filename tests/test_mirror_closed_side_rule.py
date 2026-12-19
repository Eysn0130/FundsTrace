"""Closed-side rule through registered, synthetic two-ledger imports (v33)."""
from datetime import timedelta
from decimal import Decimal

import adversarial_world as world
from app import mirror_pairs
from test_cross_source_support import register, withdraw
from test_ledger_mirror_pairs import counted, listing, track_all
from test_mirror_closed_side import BURST, CELLS, FEES, GAP_BEFORE, START, _cell, _render
from test_mirror_pair_naming import name_pair
from test_mirror_pending_groups import decide
from test_mirror_recheck_fixes import modal_groups


def _load(client, cid, *cells):
    return [register(client, cid, item) for item in _render(cells).items()]


def _rows(client, cid, cell, amount="300.00"):
    return [row for row in listing(client, cid)["items"] if row["amount"] == amount
            and row["raw_self_account"] in (cell.account("A"), cell.account("B"))]


def _closed(client, cid, cell):
    rows = _rows(client, cid, cell)
    assert len(rows) == 22
    by_time = {row["trade_time"]: row for row in rows}
    for paid, received in BURST:
        payer, payee = [by_time[str(START + timedelta(seconds=s))] for s in (paid, received)]
        assert (payer["mirror_role"], payer["mirror_peer_id"]) == ("kept", payee["id"])
        assert (payee["mirror_role"], payee["mirror_peer_id"]) == ("folded", payer["id"])
    assert not mirror_pairs.groups_for_rows(cid, [row["id"] for row in rows])
    return rows


def _waiting(client, cid, cell):
    rows = _rows(client, cid, cell)
    assert rows and all(row["mirror_role"] is None for row in rows), cell.number
    [group] = mirror_pairs.groups_for_rows(cid, [row["id"] for row in rows])
    assert group["verdict"] is None
    return group


def _reopen(database):
    with database._lock:
        database._con.close()
        database._con = None
        database.con()


def test_rule_keeps_both_originals_reopens_and_withdraws(client, database, make_case):
    cid = make_case("SYN closed side rule")
    cell = CELLS["burst_gap_before"]
    payer, payee = _load(client, cid, cell)
    # 11 transfers of 300, 11 fees of 1.50 and 8 bookends of 1.
    expected = (30, [{"currency": "CNY", "amount": "3324.50"}], 11)
    assert counted(client, cid) == expected
    track_all(client, cid)
    rows = _closed(client, cid, cell)
    for row in rows:
        [origin] = client.get(f"/api/v1/cases/{cid}/flows/{row['id']}/sources").raise_for_status().json()["items"]
        source = payer if row["mirror_role"] == "kept" else payee
        assert (origin["source_id"], origin["observation_flow_id"], origin["observation_amount"]) == (
            source["source_id"], row["id"], "300.00")
    for row in rows[:2]:
        packet = client.get(f"/api/context/{row['id']}", params={"case_id": cid, "review": True}).raise_for_status().json()
        rule = packet["review"]["pair"]["two_ledger_rule"]
        assert rule["rule"] == "closed_side" and "一侧账本闭合" in rule["statement"]
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert not graph["mirror_pending"]
    [edge] = [edge for edge in graph["edges"] if edge["source"] == cell.account("A") and edge["target"] == cell.account("B")]
    assert (edge["cnt"], edge["total"], set(map(str, edge["ids"]))) == (11, "3300.00", {row["id"] for row in rows})
    # The previous reader stored no such folds. A cold start rebuilds them without changing the originals.
    database.x("delete from mirror_pairs where case_id=?", [cid])
    database.x("update mirror_state set policy='ledger-mirror-pairs-v32' where case_id=?", [cid])
    _reopen(database)
    assert counted(client, cid) == expected
    after = _closed(client, cid, cell)
    new_revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    assert new_revision != graph["analysis_revision"]
    assert after == [{**row, "analysis_revision": new_revision} for row in rows]
    [group] = modal_groups(client, cid, rows[0]["id"])
    assert group["facts"]["rule"] == "closed_side"
    assert decide(client, cid, group, "separate", graph["analysis_revision"]).status_code == 409
    assert decide(client, cid, group, "separate").status_code == 200
    _reopen(database)
    members = set(group["member_ids"])
    separate = [row for row in _rows(client, cid, cell) if row["id"] in members]
    assert len(separate) == 2 and all(row["mirror_role"] is None for row in separate)
    [pending] = [item for item in modal_groups(client, cid, rows[0]["id"]) if members <= set(item["member_ids"])]
    [answered] = [item for item in pending["pair_page"]["items"] if {item["payer"]["id"], item["payee"]["id"]} == members]
    assert answered["judged"] == "separate" and not answered["suggested"]
    assert name_pair(client, cid, pending, answered["payer"]["id"], answered["payee"]["id"], "same").status_code == 200
    _reopen(database)
    together = [row for row in _rows(client, cid, cell) if row["id"] in members]
    assert sorted(row["mirror_role"] for row in together) == ["folded", "kept"]
    assert {row["mirror_peer_id"] for row in together} == members
    assert withdraw(client, cid, payee) == 200
    _reopen(database)
    assert counted(client, cid) == (26, [{"currency": "CNY", "amount": "3320.50"}], 0)
    assert all(row["mirror_role"] is None for row in _rows(client, cid, cell))


def test_broken_run_ambiguous_matches_and_hidden_competition_wait(client, make_case):
    cid = make_case("SYN competing records")
    cells = [CELLS[name] for name in ("burst_payer_open", "overlap", "fewer_payments", "blank_rival",
                                      "fewer_receipts", "returned_and_missing", "erratic_clocks")]
    _load(client, cid, *cells)
    for cell in cells:
        _waiting(client, cid, cell)


def _restamp(cell):
    world._balances(cell)
    for row in cell.rows:
        row.shown = world._stamp(row.instant, "sec", "bare")
    return cell


def _named(number, reused):
    cell = _cell(number, BURST, extra=GAP_BEFORE + FEES)
    serial = next(r.serial for r in cell.rows if r.side == "payer" and r.transfer == 1)
    receipt = next(r for r in cell.rows if r.side == "payee" and r.transfer == 0)
    receipt.summary = f"附言 {serial}"
    if reused:
        cell.rows.append(world.Row(cell.account("A"), cell.account("Z"), "借", Decimal("5.00"), "CNY",
                                   START + timedelta(days=2), serial, "转账"))
    return _restamp(cell)


def test_reused_serial_cannot_name_a_rival(client, make_case):
    named, reused = _named(40, False), _named(41, True)
    cid = make_case("SYN closed side reused serial")
    _load(client, cid, named, reused)
    _waiting(client, cid, named)
    # The second payer's serial occurs again, on another posting outside the group.
    # The remark alone no longer names a rival. The clocks still have to prove every pair.
    rows = _closed(client, cid, reused)
    [second] = [row for row in rows if row["trade_time"] == str(START + timedelta(seconds=45))]
    assert int(second["id"]) in mirror_pairs.reused_numbers(cid)


def test_the_users_same_pair_refutes_the_clock_order(client, database, make_case):
    cell = _cell(42, BURST, extra=GAP_BEFORE + FEES)
    a, b = cell.account("A"), cell.account("B")
    for account, peer, sign, seconds in ((a, b, "借", 20 * 86400), (b, a, "贷", 20 * 86400 - 3600)):
        cell.rows.append(world.Row(account, peer, sign, Decimal("77.00"), "CNY", START + timedelta(seconds=seconds),
                                   f"SYN-00042-L{seconds}", "转账"))
    cid = make_case("SYN closed side user pair")
    _load(client, cid, _restamp(cell))
    _closed(client, cid, cell)
    ids = [row["id"] for row in _rows(client, cid, cell, "77.00")]
    [group] = mirror_pairs.groups_for_rows(cid, ids)
    assert decide(client, cid, group, "same").status_code == 200
    _reopen(database)
    assert sorted(row["mirror_role"] for row in _rows(client, cid, cell, "77.00")) == ["folded", "kept"]
    assert len(_waiting(client, cid, cell)["member_ids"]) == 22


def test_unshown_blank_peer_on_the_open_side_can_compete_and_be_withdrawn(client, database, make_case):
    cell = _cell(43, BURST, extra=GAP_BEFORE + FEES)
    cid = make_case("SYN unselected rival")
    _load(client, cid, cell)
    rows = _closed(client, cid, cell)
    # The canvas contains only the two sides of one transfer. The next import
    # is a separate excerpt from the open ledger just after the displayed run.
    chosen = [rows[0]["id"], rows[0]["mirror_peer_id"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": list(map(int, chosen))}).status_code == 200
    entry = f"2041-03-02 10:07:34,{cell.account('A')},合成甲,,,借,300.00,,CNY,SYN-EXTRA,转账,转账"
    source = register(client, cid, ("rival.csv", (",".join(world.HEAD) + "\n" + entry + "\n").encode()))
    _reopen(database)
    _waiting(client, cid, cell)
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [edge] = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "600.00")
    assert graph["mirror_pending"]
    assert withdraw(client, cid, source) == 200
    _reopen(database)
    _closed(client, cid, cell)


def test_crossed_local_numbers_only_veto_the_clock_assignment(client, make_case):
    cell = _cell(44, BURST, extra=GAP_BEFORE + FEES)
    payers = {row.transfer: row.serial for row in cell.rows if row.side == "payer"}
    for row in cell.rows:
        if row.side == "payee" and row.transfer in (0, 1):
            row.serial = payers[1 - row.transfer]
    cid = make_case("SYN crossed local numbers")
    _load(client, cid, cell)
    _waiting(client, cid, cell)


def test_open_side_available_balance_cannot_prove_the_run(client, make_case, monkeypatch):
    from test_trial_trace_decision import AVAILABLE, declaration, intake_note
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case("SYN open side balance")
    cell = CELLS["burst_gap_before"]
    _load(client, cid, cell)
    _closed(client, cid, cell)
    note = intake_note(client, cid, declaration(account=cell.account("A"), day=str(START.date()), balance=AVAILABLE))
    _waiting(client, cid, cell)
    assert withdraw(client, cid, note) == 200
    _closed(client, cid, cell)


def test_identical_masked_ends_do_not_establish_ledger_identity(client, make_case):
    cell = _cell(45, BURST, extra=GAP_BEFORE + FEES)
    cid = make_case("SYN masked account")
    for name, blob in _render([cell]).items():
        register(client, cid, (name, blob.replace(cell.account("A").encode(), b"6222XXXX4444")))
    rows = [row for row in listing(client, cid)["items"] if row["amount"] == "300.00"]
    assert len(rows) == 22 and all(row["mirror_role"] is None for row in rows)
    [group] = mirror_pairs.groups_for_rows(cid, [row["id"] for row in rows])
    assert len(group["member_ids"]) == 22 and group["verdict"] is None


def test_original_row_review_reports_only_the_exact_rule_pair(client, make_case, monkeypatch):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case("SYN two ledgers in one file")
    payer, payee = _render([CELLS["burst_gap_before"]]).values()
    blob = payer + payee.split(b"\n", 1)[1]
    source = register(client, cid, ("books.csv", blob))
    path = f"/api/v1/cases/{cid}/imports/{source['source_id']}/review/compare"

    def compare(left, right):
        positions = [next(n for n, line in enumerate(blob.splitlines(), 1) if key in line) for key in (left, right)]
        return client.post(path, json={"member_path": "table.csv",
                                      "record_nos": [source["rows"][n]["record_no"] for n in positions]}).raise_for_status().json()

    for left, right in ((b"-P0,", b"-R0,"), (b"-R0,", b"-P0,")):
        answer = compare(left, right)
        assert (answer["status"], answer["event_attribution"]) == ("same_by_rule", "unknown")
        rule = answer["two_ledger_rule"]
        assert rule["rule"] == "closed_side" and not rule["same_serial"] and "一侧账本闭合" in rule["statement"]
    assert "two_ledger_rule" not in compare(b"-P0,", b"-R1,")
