"""Independent checks on what the closed-side proof may use, through synthetic CSV imports."""
import pytest

from app import mirror_closed_side, mirror_pairs
from test_cross_source_support import register, withdraw
from test_feedback_import_api import complete
from test_ledger_mirror_pairs import counted
from test_mirror_closed_side import GAP_BEFORE, _cell, _render
from test_mirror_closed_side_rule import _load, _reopen, _rows
from test_mirror_pending_groups import confirm_local_pair
from test_mirror_second_review import book, peers


TWO = [(0, 3), (45, 48)]


def _check_pairs(actual, cell, folded, count=2):
    # The generator numbers the true payment and receipt before rendering either book.
    for i in range(count):
        paid, received = (f"SYN-{cell.number:05d}-{side}{i}" for side in ("P", "R"))
        assert actual[paid] == (received if folded else None)
        assert actual[received] == (paid if folded else None)


@pytest.mark.parametrize("side,heading,folded", [
    ("A", "账户可用余额", False), ("B", "日终余额", False),
    ("A", "授信余额", False), ("B", "交易对方余额", False), ("B", "交易后账面余额", True),
])
def test_balance_mapping_keeps_values_but_only_book_balances_prove_pairs(client, database, make_case, side, heading, folded):
    cid = make_case()
    cell = _cell(50, TWO, extra=GAP_BEFORE)
    for name, blob in _render([cell]).items():
        if not name.startswith(side):
            register(client, cid, (name, blob))
            continue
        path = f"/api/v1/cases/{cid}/imports"
        blob = blob.replace("余额".encode(), heading.encode(), 1)
        view = client.post(path + "/preview", files={"file": (name, blob)}).raise_for_status().json()
        view = client.post(f"{path}/{view['import_id']}/preview", json={
            "mode": "B", "mapping": {**view["mapping"], "balance": heading}}).raise_for_status().json()
        assert view["mapping"]["balance"] == heading
        assert complete(client, cid, view)["stage"] == "done"

    # Eight 1-yuan bookends plus either two transfers or four unpaired observations.
    total, amount, pairs = (10, "608.00", 2) if folded else (12, "1208.00", 0)
    assert counted(client, cid) == (total, [{"currency": "CNY", "amount": amount}], pairs)
    _reopen(database)
    _check_pairs(peers(client, cid), cell, folded)
    assert {r["trade_no"]: r["balance"] for r in _rows(client, cid, cell)} == {
        r.serial: f"{r.balance:.2f}" for r in cell.rows if r.side in ("payer", "payee")}


@pytest.mark.parametrize("previous", ["ledger-mirror-pairs-v33", "ledger-mirror-pairs-v34"])
def test_cold_open_rechecks_an_old_fold_carried_by_an_available_balance(client, database, make_case, previous):
    cid = make_case()
    cell = _cell(54, TWO, extra=GAP_BEFORE)
    for name, blob in _render([cell]).items():
        if not name.startswith("A"):
            register(client, cid, (name, blob))
            continue
        path = f"/api/v1/cases/{cid}/imports"
        blob = blob.replace("余额".encode(), "账户可用余额".encode(), 1)
        view = client.post(path + "/preview", files={"file": (name, blob)}).raise_for_status().json()
        view = client.post(f"{path}/{view['import_id']}/preview", json={
            "mode": "B", "mapping": {**view["mapping"], "balance": "账户可用余额"}}).raise_for_status().json()
        assert complete(client, cid, view)["stage"] == "done"

    # Reproduce the previous projection of two transfers, without changing either observation.
    ids = {r["trade_no"]: r["id"] for r in _rows(client, cid, cell)}
    for i in range(2):
        payer, payee = (ids[f"SYN-00054-{side}{i}"] for side in ("P", "R"))
        database.x("""insert into mirror_pairs (case_id, flow_id, kept_id, peer_id, rule)
                      values (?,?,?,?,'closed_side'), (?,?,?,?,'closed_side')""",
                   [cid, payer, payer, payee, cid, payee, payer, payer])
    database.x("update mirror_state set policy=? where case_id=?", [previous, cid])
    assert counted(client, cid) == (10, [{"currency": "CNY", "amount": "608.00"}], 2)
    _reopen(database)
    assert counted(client, cid) == (12, [{"currency": "CNY", "amount": "1208.00"}], 0)
    _check_pairs(peers(client, cid), cell, False)
    assert database.q("select policy from mirror_state where case_id=?", [cid]) == [
        {"policy": "ledger-mirror-pairs-v35"}]


def test_net_zero_gap_in_open_book_needs_every_intervening_movement(client, database, make_case):
    cid = make_case()
    cells = [_cell(n, TWO, extra=GAP_BEFORE) for n in (51, 52, 53)]
    _load(client, cid, *cells)
    initial = peers(client, cid)
    rows = []
    for cell, unit, minute in zip(cells, ("CNY", "USD", "CNY"), ("10:00", "10:00", "10:03"), strict=True):
        _check_pairs(initial, cell, True)
        for second, sign, balance in ((10, "贷", "120.00"), (25, "借", "100.00")):
            rows.append([f"2041-03-02 {minute}:{second}", cell.account("Z"), "合成丙", cell.account("A"),
                         "合成甲", sign, "20.00", balance, unit, f"SYN-Z-{cell.number}-{second}", "转账", ""])
    third = register(client, cid, book("third.csv", rows))
    assert sum(bool(r["flow_id"]) for r in third["rows"].values()) == 6
    _reopen(database)
    after = peers(client, cid)
    for cell in cells:
        _check_pairs(after, cell, cell is not cells[0])
    assert withdraw(client, cid, third) == 200
    _reopen(database)
    assert peers(client, cid) == initial


def test_scan_compares_whole_intervals_and_unposted_rows_on_the_open_side(client, database, make_case):
    # The actual scan begins on Feb 20 at 10:00:35. Even a minute can straddle it.
    examples = [
        ("", "借", "300.00", "CNY", True),
        ("2041-02-30", "借", "300.00", "CNY", True),
        ("2041-02-20", "借", "300.00", "CNY", True),
        ("2041-02-20 10:00", "借", "300.00", "CNY", True),
        ("2041-02-20 10:00:34", "借", "300.00", "CNY", False),
        ("2041-02-19", "借", "300.00", "CNY", False),
        ("2041-03-12 10:00:39", "借", "300.00", "CNY", False),
        ("", "贷", "300.00", "CNY", False),
        ("", "借", "299.99", "CNY", False),
        ("", "借", "300.00", "USD", False),
    ]
    cid = make_case()
    cells = [_cell(60 + i, [(35, 38)], extra=GAP_BEFORE) for i in range(len(examples))]
    _load(client, cid, *cells)
    initial = peers(client, cid)
    rows = []
    for cell, (clock, sign, amount, unit, _) in zip(cells, examples, strict=True):
        _check_pairs(initial, cell, True, 1)
        rows.append([clock, cell.account("A"), "合成甲", "", "", sign, amount, "", unit,
                     f"SYN-RIVAL-{cell.number}", "转账", ""])
    batch = register(client, cid, book("competitors.csv", rows))
    assert batch["rows"][2]["reason_code"] == "missing_time"
    assert batch["rows"][3]["reason_code"] == "invalid_time"
    assert not batch["rows"][2]["flow_id"] and not batch["rows"][3]["flow_id"]
    for reopen in (False, True):
        if reopen:
            _reopen(database)
        after = peers(client, cid)
        for cell, (*_, competes) in zip(cells, examples, strict=True):
            _check_pairs(after, cell, not competes, 1)
    assert withdraw(client, cid, batch) == 200
    _reopen(database)
    assert peers(client, cid) == initial


@pytest.mark.parametrize("paid,received,refuted", [
    ("2041-03-22", "2041-03-21 23:59:50", True),
    ("2041-03-22", "2041-03-22 02:00:00", False),
    ("2041-03-22 00:00:00+00:00", "2041-03-21 22:00:00+00:00", True),
    ("2041-03-22 00:00:00+00:00", "2041-03-21 23:59:30+00:00", False),
])
def test_manual_pair_survives_and_checks_clock_at_written_precision(client, database, make_case, paid, received, refuted):
    cid = make_case()
    cell = _cell(70, TWO, extra=GAP_BEFORE)
    _load(client, cid, cell)
    a, b = cell.account("A"), cell.account("B")
    register(client, cid, book("witness.csv", [
        [paid, a, "合成甲", b, "合成乙", "借", "77.00", "", "CNY", "SYN-PAID", "转账", ""],
        [received, b, "合成乙", a, "合成甲", "贷", "77.00", "", "CNY", "SYN-RECEIVED", "转账", ""],
    ]))
    _check_pairs(peers(client, cid), cell, True)
    confirm_local_pair(client, cid, [r["id"] for r in _rows(client, cid, cell, "77.00")])
    _reopen(database)
    after = peers(client, cid)
    assert after["SYN-PAID"] == "SYN-RECEIVED" and after["SYN-RECEIVED"] == "SYN-PAID"
    _check_pairs(after, cell, not refuted)
    # Direct rechecks read stored decisions, rebuilds use only decisions from that rebuild.
    sides = {int(r["id"]): "payer" if r["raw_self_account"] == a else "payee" for r in _rows(client, cid, cell)}
    outcome = mirror_closed_side.prove(cid, mirror_pairs._GroupPairs(cid, sides))
    assert outcome.reason == ("clock_order_refuted" if refuted else None)


@pytest.mark.parametrize("heading,folded", [
    ("账户可用余额", False), ("日终余额", False), ("余额（可用）", False), ("余额（对方）", False),
    ("账户余额", True), ("交易余额（元）", True),
])
def test_a_120_second_match_requires_book_balances_on_the_registered_sources(
        client, database, make_case, heading, folded):
    case = make_case()
    cell = _cell(81, [(0, 3)])
    for name, blob in _render([cell]).items():
        blob = blob.replace("余额".encode(), heading.encode(), 1)
        path = f"/api/v1/cases/{case}/imports"
        view = client.post(path + "/preview", files={"file": (name, blob)}).raise_for_status().json()
        view = client.post(f"{path}/{view['import_id']}/preview", json={
            "mode": "B", "mapping": {**view["mapping"], "balance": heading}}).raise_for_status().json()
        assert view["mapping"]["balance"] == heading
        assert complete(client, case, view)["stage"] == "done"

    # Eight distinct bookends of one yuan; the two 300-yuan observations
    # are counted separately until the rule can independently prove both books.
    expected = (9, [{"currency": "CNY", "amount": "308.00"}], 1) if folded else (
        10, [{"currency": "CNY", "amount": "608.00"}], 0)
    assert counted(client, case) == expected
    _reopen(database)
    assert counted(client, case) == expected
    _check_pairs(peers(client, case), cell, folded, 1)
