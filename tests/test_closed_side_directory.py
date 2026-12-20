"""Closed-side proof needs both reciprocal source numbers and the actual ledger bindings."""
import csv

import pytest

from test_cross_source_support import register, withdraw
from test_ledger_mirror_pairs import counted, listing, track_all
from test_mirror_closed_side import GAP_BEFORE, _cell, _render
from test_mirror_closed_side_rule import _reopen
from test_mirror_directory_carrier import CARRIERS
from test_mirror_pending_groups import decide
from test_mirror_recheck_fixes import modal_groups
from test_mirror_second_review import HEAD, book, peers


def _books(*cells):
    for name, data in _render(cells or [_cell(605, [(0, 3), (45, 48)], extra=GAP_BEFORE)]).items():
        head, *rows = csv.reader(data.decode().splitlines())
        for row in rows:
            row.extend(["SYN BANK", "SYN BANK"])
        yield book(name, rows, head=head + ["本方开户银行", "对方开户银行"])


@pytest.mark.parametrize("carrier", ["single_twice", "zip", "directory_once"])
def test_reciprocal_books_count_once_in_each_carrier(client, database, make_case, carrier):
    cid = make_case("SYN closed " + carrier)
    CARRIERS[carrier](client, cid, *_books())
    # Eight one-yuan bookends and two 300 CNY transfers. R0 is 42 seconds
    # before P1, ruling out the crossed assignment on these ledgers.
    ids = track_all(client, cid)
    assert len(ids) == 12
    for reopened in (False, True):
        if reopened:
            _reopen(database)
        graph = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()
        assert (counted(client, cid), len(graph["mirror_pending"])) == (
            (10, [{"currency": "CNY", "amount": "608.00"}], 2), 0)
        rows = {row["trade_no"]: row for row in listing(client, cid)["items"]}
        assert {row["id"] for row in rows.values()} == set(ids)
        for index in (0, 1):
            payer, payee = (rows[f"SYN-00605-{side}{index}"] for side in ("P", "R"))
            assert (payer["mirror_role"], payer["mirror_peer_id"]) == ("kept", payee["id"])
            assert (payee["mirror_role"], payee["mirror_peer_id"]) == ("folded", payer["id"])


@pytest.mark.parametrize("which,original,replacement", [
    ("B", "SYN BANK,SYN BANK", "SYN BANK,OTHER BANK"),
    ("B", "SYN BANK,SYN BANK", "SYN BANK,"),
    ("B", "SYN-00605-A", "SYN-00605-C"),
    ("B", "合成甲", "合成丙"),
    ("AB", "SYN-00605-A", "6222XXXX4444"),
    ("B", "对方账号", "对方卡号"),
    ("B", "对方账号", "交易对手账卡号"),
    ("A", "本方账号", "本方卡号"),
], ids=["different-bank", "missing-bank", "same-name-other-account", "conflicting-name",
        "masked", "counter-card", "mixed-column", "own-card"])
def test_directory_needs_the_original_account_on_each_side(client, make_case, which, original, replacement):
    cid = make_case()
    books = [(name, data.replace(original.encode(), replacement.encode()) if name[0] in which else data)
             for name, data in _books()]
    CARRIERS["directory_once"](client, cid, *books)
    assert counted(client, cid) == (12, [{"currency": "CNY", "amount": "1208.00"}], 0)
    assert all(row["mirror_role"] is None for row in listing(client, cid)["items"])


def test_directory_separate_survives_reopen(client, database, make_case):
    cid = make_case()
    CARRIERS["directory_once"](client, cid, *_books())
    track_all(client, cid)
    payer = next(row for row in listing(client, cid)["items"] if row["trade_no"] == "SYN-00605-P0")
    [group] = modal_groups(client, cid, payer["id"])
    assert group["facts"]["rule"] == "closed_side"
    assert decide(client, cid, group, "separate").status_code == 200
    _reopen(database)
    members = set(group["member_ids"])
    rows = [row for row in listing(client, cid)["items"] if row["id"] in members]
    assert len(rows) == 2 and all(row["mirror_role"] is None for row in rows)
    [pending] = modal_groups(client, cid, payer["id"])
    [answer] = [p for p in pending["pair_page"]["items"] if {p["payer"]["id"], p["payee"]["id"]} == members]
    assert answer["judged"] == "separate" and not answer["suggested"]


def test_directory_competes_with_original_numbers_outside_the_canvas(client, database, make_case):
    cid = make_case()
    cells = [_cell(n, [(0, 3), (45, 48)], extra=GAP_BEFORE) for n in range(610, 615)]
    CARRIERS["directory_once"](client, cid, *_books(*cells))
    track_all(client, cid)
    before = peers(client, cid)
    assert counted(client, cid) == (50, [{"currency": "CNY", "amount": "3040.00"}], 10)
    # A separate plain CSV has numbers, not directory entity IDs. Five
    # days later the same amount can still compete on either book. The
    # fourth row is outside that proof by currency. A third ledger's
    # smaller entry inside the run must also be accounted for.
    rows = []
    for cell, (side, peer, sign, unit, status) in zip(cells, [
        ("A", "", "借", "CNY", "1"), ("B", "A", "贷", "CNY", "1"),
        ("A", "", "借", "CNY", "02"), ("A", "", "借", "USD", "1"),
        ("Z", "A", "贷", "CNY", "1"),
    ], strict=True):
        stamp, amount = ("2041-03-02 10:00:20", "20") if side == "Z" else ("2041-03-07 10:00:20", "300")
        rows.append([stamp, cell.account(side), "", cell.account(peer) if peer else "", "", sign, amount,
                     "", unit, f"SYN-X{cell.number}", "转账", "", status])
    batch = register(client, cid, book("others.csv", rows, head=[*HEAD, "交易是否成功"]))
    assert batch["rows"][4]["reason_code"] == "unknown_status"
    _reopen(database)
    after = peers(client, cid)
    assert {key: other for key, other in after.items() if other} == {
        key: other for key, other in before.items() if other and key.startswith("SYN-00613-")}
    assert withdraw(client, cid, batch) == 200
    _reopen(database)
    assert peers(client, cid) == before
