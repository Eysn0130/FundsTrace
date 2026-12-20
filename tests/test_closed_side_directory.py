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


def test_directory_gaps_follow_written_numbers_not_names(client, database, make_case):
    cid = make_case()
    cells = [_cell(n, [(0, 3), (45, 48)], extra=GAP_BEFORE) for n in range(620, 625)]
    cells.append(_cell(625, [(10, 13)], days=1))  # Only the 120-second proof can apply.
    CARRIERS["directory_once"](client, cid, *_books(*cells))
    ids = track_all(client, cid)
    before = peers(client, cid)
    assert counted(client, cid) == (59, [{"currency": "CNY", "amount": "3348.00"}], 11)
    # The third book never appears on the canvas. Its smaller amount can
    # disprove coverage but cannot be found as a same-amount rival.
    rows = []
    for cell, side in zip(cells, "ABAABA", strict=True):
        number = cell.account(side).replace("-", " ")
        account = "SYN-OTHER" if cell.number in (622, 623) else number
        card = cell.account(side) if cell.number == 622 else ""
        unit = "USD" if cell.number == 624 else "CNY"
        rows.append(["2041-03-02 10:00:20", "SYN-THIRD", "合成丙", account,
                     "合成甲" if side == "A" else "合成乙", "贷", "20", "", unit,
                     f"SYN-X{cell.number}", "转账", "", card])
    batch = register(client, cid, book("third.csv", rows, head=[*HEAD, "对方卡号"]))
    _reopen(database)
    # Only the different account with the same name and the explicit USD
    # leave their two pairs intact. Seven 300 CNY observations count again.
    expected = {key: peer for key, peer in before.items() if peer and key.startswith(("SYN-00623-", "SYN-00624-"))}
    assert {key: peer for key, peer in peers(client, cid).items() if peer} == expected
    graph = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()
    assert set(graph["tracked_ids"]) == set(map(int, ids))
    assert (graph["transaction_count"], len(graph["mirror_pending"])) == (66, 4)
    assert counted(client, cid) == (72, [{"currency": "CNY", "amount": "5548.00"},
                                        {"currency": "USD", "amount": "20.00"}], 4)
    assert withdraw(client, cid, batch) == 200
    _reopen(database)
    assert peers(client, cid) == before


@pytest.mark.parametrize("side,orders,mode,fold", [
    ("A", "124356", "reverse", False),
    ("A", "123356", "repeat", False),
    ("B", "124356", "reverse", False),
    ("B", "123356", "repeat", False),
    ("B", "133456", "opening-witness", False),
    ("A", "123456", "reverse-print", True),
    ("A", "124356", "split-members", True),
    ("A", "124356", "order-number", True),
])
def test_directory_posting_order_within_one_scope(client, database, make_case, side, orders, mode, fold):
    from test_folder_evidence import accepted
    from test_mirror_second_review import state

    cid = make_case()
    entries = []
    for name, data in _books():
        head, *rows = csv.reader(data.decode().splitlines())
        if mode == "order-number":
            head[head.index("交易流水号")] = "订单号"
        else:
            head.append("记账顺序号")
        for row, number in zip(rows, orders if name.startswith(side) else "123456", strict=True):
            if mode == "order-number":
                row[head.index("订单号")] = ("10" if name.startswith("A") else "20") + number
            else:
                row.append(number)
        if mode == "reverse-print":
            rows.reverse()
        if mode == "split-members" and name.startswith(side):
            entries.append(book("part.csv", rows[:3], head=head))
            rows = rows[3:]
        entries.append(book(name, rows, head=head))
    accepted(client, cid, entries, scope_bank=None)
    _reopen(database)
    # Two payments of 300 plus eight bookends. If a shared declaration
    # contradicts the balance links the two crossed matches remain possible.
    assert state(client, cid) == ((10, "608.00", 0) if fold else (12, "1208.00", 1))
    actual = peers(client, cid)
    for i in (0, 1):
        payer, payee = (f"SYN-00605-P{i}", f"SYN-00605-R{i}")
        if mode == "order-number":
            payer, payee = str(104 - i), str(203 + i)
        assert actual[payer] == (payee if fold else None)


@pytest.mark.parametrize("conflict", [False, True])
def test_directory_declared_order_and_balances_need_the_same_fee_order(client, make_case, conflict):
    from test_mirror_second_review import state

    # The 1.50 fee shares a second with P0. Only P0, fee, P1 chains:
    # 5698 -> 5696.50 -> 5396.50. Print newest first in both runs.
    cell = _cell(630, [(0, 3), (45, 48)], extra=GAP_BEFORE + [("A", "Z", "借", "1.50", 0, False)])
    entries = []
    for name, data in _books(cell):
        head, *rows = csv.reader(data.decode().splitlines())
        for index, row in enumerate(rows, 1):
            if name.startswith("A") and conflict and index in (3, 4):
                index = 7 - index
            row.append(str(index))
        entries.append(book(name, reversed(rows), head=[*head, "记账顺序号"]))
    cid = make_case()
    CARRIERS["directory_once"](client, cid, *entries)
    assert state(client, cid) == ((13, "1209.50", 1) if conflict else (11, "609.50", 0))


@pytest.mark.parametrize("carrier", ["single_twice", "zip", "directory_once"])
@pytest.mark.parametrize("mode", ["reversed", "ordered"])
def test_ordinary_and_directory_orders_constrain_the_same_run(client, database, make_case, carrier, mode):
    from test_mirror_pending_groups import export_import
    from test_mirror_second_review import state

    cid = make_case()
    entries = []
    for name, data in _books():
        header, *rows = csv.reader(data.decode().splitlines())
        numbers = "124356" if name.startswith("A") and mode == "reversed" else "123456"
        entries.append(book(name, [r + [n] for r, n in zip(rows, numbers, strict=True)], head=header + ["记账顺序号"]))
    CARRIERS[carrier](client, cid, *entries)
    _reopen(database)
    # Eight one-yuan bookends and four 300 yuan observations.
    expected = (12, "1208.00", 1) if mode == "reversed" else (10, "608.00", 0)
    assert state(client, cid) == expected
    assert len(listing(client, cid)["items"]) == 12
    if carrier != "directory_once":
        assert not database.q_raw("select 1 from resolved_endpoints where case_id=?", [cid])
        _, restored = export_import(client, cid)
        assert state(client, restored) == expected


@pytest.mark.parametrize("second,rank_inside", [(-5, True), (50, True), (20, False), (50, False)])
def test_fee_order_checks_both_sides_of_the_clock_cut(client, database, make_case, second, rank_inside):
    from test_mirror_second_review import state

    cell = _cell(639, [(0, 3), (45, 48)], extra=GAP_BEFORE + [("A", "Z", "借", "1.50", second, False)])
    entries = []
    for name, data in _books(cell):
        header, *rows = csv.reader(data.decode().splitlines())
        numbers = list(range(1, len(rows) + 1))
        if name.startswith("A") and rank_inside:
            # Place the fee between the payments by number even though
            # its clock is outside. The inner payment balances then fail.
            i = 2 if second < 0 else 3
            numbers[i], numbers[i + 1] = numbers[i + 1], numbers[i]
        entries.append(book(name, [r + [n] for r, n in zip(rows, numbers, strict=True)], head=header + ["记账顺序号"]))
    cid = make_case()
    CARRIERS["directory_once"](client, cid, *entries)
    _reopen(database)
    assert state(client, cid) == ((13, "1209.50", 1) if rank_inside else (11, "609.50", 0))


def test_order_reading_only_registers_the_physical_sequence():
    from app import event_resolution, table_import

    (_, content), _ = _books()
    head, *rows = csv.reader(content.decode().splitlines())
    header = head + ["记账顺序号"]
    data = book("payment.csv", [r + [i] for i, r in enumerate(rows, 1)], head=header)[1]
    with table_import.posting_order_reading(False):
        old = table_import.parse(data, suffix=".csv")
    fresh = table_import.parse(data, suffix=".csv")
    assert fresh["rows"] == old["rows"]
    for i, (previous, current) in enumerate(zip(old["records"], fresh["records"], strict=True), 1):
        details = dict(current["details"])
        note = event_resolution.validate_ledger(details.pop(event_resolution.LEDGER_FIELD))
        assert (note["posting_order"], note["posting_scope"], note["balance_kind"]) == (str(i), "1", "unknown")
        assert details == previous["details"]


def test_ordinary_order_is_local_to_each_header_region(client, make_case):
    from test_mirror_second_review import state

    entries = []
    for name, data in _books():
        head, *rows = csv.reader(data.decode().splitlines())
        header = head + ["记账顺序号"]
        # Each table separately numbers its rows 1,2,3. The two payments
        # have numbers 3,1 across the cut and cannot refute the clocks.
        body = [r + [i % 3 + 1] for i, r in enumerate(rows)]
        entries.append(book(name, [*body[:3], header, *body[3:]], head=header))
    cid = make_case()
    CARRIERS["zip"](client, cid, *entries)
    assert state(client, cid) == (10, "608.00", 0)


@pytest.mark.parametrize("order", [False, True])
@pytest.mark.parametrize("cold", [False, True])
def test_older_ready_cannot_add_unseen_posting_evidence(client, database, make_case, order, cold):
    import json
    from app import table_import
    from app.services import imports, upgrade_reread
    from test_amount_spellings import _preview, _commit
    from test_reading_gate import _saved_readings

    cid = make_case()
    (_, content), _ = _books()
    header, *rows = csv.reader(content.decode().splitlines())
    if order:
        content = book("payment.csv", [r + [i] for i, r in enumerate(rows, 1)], head=header + ["记账顺序号"])[1]
    with table_import.posting_order_reading(False):
        view = _preview(client, cid, content.decode())
    previous = imports._current_readings()
    assert previous.pop("posting_order") == 2
    _saved_readings(view, previous)
    if cold:
        from app import import_preview_cache
        import_preview_cache.discard()
    result = _commit(client, cid, view)
    if order:
        assert (result["stage"], result["error_code"]) == ("error", "posting_order_repreview")
        assert not database.q_raw("select 1 from import_sources where case_id=?", [cid])
        view = _preview(client, cid, content.decode())
        result = _commit(client, cid, view)
    assert result["stage"] == "done"
    [source] = database.q_raw("select parser_version,readings_json from import_sources where case_id=?", [cid])
    recorded = json.loads(source["readings_json"])
    assert recorded["posting_order"] == "posting-order-v2"
    assert upgrade_reread.current_readings(source["parser_version"])["posting_order"] == recorded["posting_order"]
    assert client.get(f"/api/v1/cases/{cid}/sources/{view['import_id']}/file").content == content


@pytest.mark.parametrize("carrier,second", [
    ("single_twice", "124356"), ("zip", "124356"), ("directory_once", "124356"),
    ("zip", "123456"), ("zip", "ordered"),
])
def test_duplicate_physical_order_columns_survive_reopen(client, database, make_case, carrier, second):
    import json
    from app import event_resolution
    from test_mirror_pending_groups import export_import
    from test_mirror_second_review import state

    cid = make_case()
    entries = []
    for name, data in _books():
        header, *rows = csv.reader(data.decode().splitlines())
        if name.startswith("A"):
            first, other = ("123456", "123456") if second == "ordered" else ("124356", second)
            rows = [r + [a, b.zfill(4)] for r, a, b in zip(rows, first, other, strict=True)]
            header += ["记账顺序号", "记账顺序号"]
        entries.append(book(name, rows, head=header))
    CARRIERS[carrier](client, cid, *entries)
    _reopen(database)
    expected = (10, "608.00", 0) if second == "ordered" else (12, "1208.00", 1)
    assert state(client, cid) == expected
    [record] = database.q_raw("""select r.details_json from import_records r join flow_sources fs
        on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        where f.case_id=? and f.trade_no='SYN-00605-P0'""", [cid])
    value = event_resolution.validate_ledger(json.loads(record["details_json"])[event_resolution.LEDGER_FIELD])
    assert value["posting_cells"] == [[15, first[2]], [16, other[2].zfill(4)]]
    if carrier == "zip":
        _, restored = export_import(client, cid)
        assert state(client, restored) == expected
