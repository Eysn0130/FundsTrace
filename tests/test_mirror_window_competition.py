"""Mirror proofs must see the original endpoints and every clock in their interval."""
from test_cross_source_support import register, withdraw
from test_mirror_closed_side import GAP_BEFORE, _cell, _render
from test_mirror_closed_side_rule import _load, _reopen
from test_mirror_closed_side_window import _zoned
from test_mirror_second_review import HEAD, book, peers, state


def _verify(client, database, cid, cells, folded, source, expected, before):
    for cold in (False, True):
        if cold:
            _reopen(database)
        actual = peers(client, cid)
        for cell, keep in zip(cells, folded, strict=True):
            for row in cell.rows:
                if row.side == "payer" and not row.hidden:
                    paid = row.serial
                    received = f"SYN-{cell.number:05d}-R{row.transfer}"
                    assert (actual[paid], actual[received]) == ((received, paid) if keep else (None, None)), paid
        assert state(client, cid) == expected
    assert withdraw(client, cid, source) == 200
    _reopen(database)
    assert (peers(client, cid), state(client, cid)) == before


def _pending(client, cid, rows):
    # Include a real, unrelated posting so the import can commit the pending observations.
    rows.append(["2041-04-30 11:00:01", "SYN-O-10", "合成丙", "SYN-O-20", "", "借", "7", "CNY",
                 "SYN-OTHER", "转账", "", "1"])
    batch = register(client, cid, book("extra.csv", rows, head=[h for h in HEAD if h != "余额"] + ["交易是否成功"]))
    for number, row in enumerate(rows[:-1], 2):
        result = batch["rows"][number]
        assert (result["disposition"], result["reason_code"], result["flow_id"]) == (
            "unresolved", "unknown_status" if row[-1] == "02" else "invalid_direction", None)
    return batch


def test_third_book_gaps_in_a_run_and_on_the_closed_side(client, database, make_case):
    # Two payments need the order of the clocks. A is open before them,
    # B alone closes. Two unseen movements can net to zero inside A's run.
    cases = [
        # opposite account, time, unit, status, still proved
        ("A", "10:00", "CNY", "02", False),
        ("A", "10:00", "CNY", "1", False),
        ("A", "10:00", "USD", "02", True),
        ("A", "10:03", "CNY", "02", True),   # past A's run
        ("B", "10:03", "CNY", "02", False),  # still within B's closure
        ("C", "10:00", "CNY", "02", True),
    ]
    cid = make_case()
    cells = [_cell(n, [(0, 3), (45, 48)], extra=GAP_BEFORE) for n in range(710, 716)]
    _load(client, cid, *cells)
    before = peers(client, cid), state(client, cid)
    assert before[1] == (60, "3648.00", 0)
    rows = []
    for cell, (party, clock, unit, status, _) in zip(cells, cases, strict=True):
        for second, sign in [(10, "贷"), (25, "借")]:
            peer = cell.account(party).replace("-", "　 " if second == 10 else "")
            rows.append([f"2041-03-02 {clock}:{second}", cell.account("Z"), "合成丙", peer, "另一个户名",
                         sign if status == "02" else "未释义", "20", unit, f"SYN-X{cell.number}-{second}", "", "", status])
    # Each of three unproved groups restores 2 x 300 to the total, plus the unrelated 7.
    _verify(client, database, cid, cells, [c[-1] for c in cases], _pending(client, cid, rows),
            (67, "5455.00", 3), before)


def test_spelling_and_direction_in_the_wider_window(client, database, make_case):
    # Five days away, only a possible alternative to the actual payment matters.
    # A blank or unidentifiable other party does not rule out that alternative.
    cases = [
        # owner, peer, sign, unit, folded
        ("A", "B", "未释义", "CNY", False),
        ("A", "B", "贷", "CNY", True),   # B -> A
        ("A", "B", "借", "USD", True),
        ("A", "C", "借", "CNY", True),
        ("", "B", "借", "CNY", False),  # B is named on the other book
        ("", "B", "贷", "CNY", True),
        ("", "A", "贷", "CNY", False),  # A is the payer here
        ("", "A", "借", "CNY", True),
    ]
    cid = make_case()
    cells = [_cell(n, [(10, 13)], extra=GAP_BEFORE) for n in range(720, 728)]
    _load(client, cid, *cells)
    before = peers(client, cid), state(client, cid)
    assert before[1] == (72, "2464.00", 0)
    rows = []
    for cell, (own, other, direction, unit, _) in zip(cells, cases, strict=True):
        own = cell.account(own).replace("-", "  ") if own else "SYN-****"
        peer = cell.account(other).replace("-", "")
        peer = peer[:5] + "-" + peer[5:]  # a different grouping, even with a conflicting name
        rows.append(["2041-03-07 10:00:12", own, "合成丙", peer, "另一个户名", direction, "300", unit,
                     f"SYN-X{cell.number}", "", "", "1" if direction == "未释义" else "02"])
    _verify(client, database, cid, cells, [c[-1] for c in cases], _pending(client, cid, rows),
            (76, "3371.00", 3), before)


def test_short_window_checks_both_offsets_and_the_written_boundary(client, database, make_case):
    # 18:00:35..38 UTC +/- 120 seconds. The +14 row sorts beyond B's
    # next wall-clock record. Reverse the displacement for A at 02:00 UTC.
    cases = [
        ("B", "2041-03-02 13:00:37-05:00", False),
        ("B", "2041-03-03 08:00:37+14:00", False),
        ("B", "2041-03-02 18:00:37+00:00", False),
        ("B", "2041-03-03 08:02:38+14:00", False),
        ("B", "2041-03-03 08:02:39+14:00", True),
        ("A", "2041-03-01 13:58:35-12:00", False),
        ("A", "2041-03-01 13:58:34-12:00", True),
    ]
    cid = make_case()
    cells, rows = [], []
    for number, (side, stamp, _) in enumerate(cases, 730):
        start = 28835 if side == "B" else -28765
        cell = _zoned(_cell(number, [(start, start + 3)], days=1))
        cells.append(cell)
        rows.append([stamp, cell.account(side), "合成乙" if side == "B" else "合成甲", "", "", "贷", "7", "",
                     "CNY", f"SYN-X{number}", "", ""])
    _load(client, cid, *cells)
    before = peers(client, cid), state(client, cid)
    assert before[1] == (63, "2156.00", 0)
    batch = register(client, cid, book("offset.csv", rows))
    assert all(r["flow_id"] for r in batch["rows"].values())
    # Seven 7-yuan postings and five additional observations of 300.
    _verify(client, database, cid, cells, [c[-1] for c in cases], batch, (75, "3705.00", 5), before)


def test_all_cards_in_the_run_compete_without_joining_their_owners(client, database, make_case):
    import csv

    cid = make_case()
    cells = [_cell(n, [(0, 3), (45, 48)], extra=GAP_BEFORE) for n in range(740, 743)]
    disputed = "6222000000000123"
    for name, data in _render(cells).items():
        if name.startswith("B"):
            register(client, cid, (name, data))
            continue
        head, *rows = csv.reader(data.decode().splitlines())
        for row in rows:
            # The second debit alone states a different card. Two accounts
            # claim it. A rival naming it must reach both but join neither.
            second = row[9].endswith("-P1") and row[1] != cells[-1].account("A")
            row.append(disputed if second else "62220000000" + row[1].split("-")[1])
        register(client, cid, book(name, rows, head=[*head, "本方卡号"]))
    before = peers(client, cid), state(client, cid)
    assert before[1] == (30, "1824.00", 0)
    pending = _pending(client, cid, [
        ["2041-03-02 10:00:22", "SYN-Z09", "合成丙", "6222-0000 0000　0123", "", "贷", "20", "CNY",
         "SYN-X777", "", "", "02"]])
    _verify(client, database, cid, cells, [False, False, True], pending, (35, "3031.00", 2), before)


def test_posted_ambiguous_spelling_is_only_a_veto(client, database, make_case):
    # F15 deliberately keeps these names and split positions separate. A row
    # might still concern the ledger, but cannot become its balance witness.
    cid = make_case()
    cells = [_cell(750, [(10, 13)], days=1), _cell(751, [(0, 3), (45, 48)], extra=GAP_BEFORE),
             _cell(752, [(10, 13)], days=1), _cell(753, [(10, 13)], days=1),
             _cell(754, [(10, 13)], extra=GAP_BEFORE)]
    _load(client, cid, *cells)
    before = peers(client, cid), state(client, cid)
    assert before[1] == (46, "1840.00", 0)
    rows = []
    for cell in cells:
        a = cell.account("A").replace("-", "")
        possible = a[:5] + "-" + a[5:]
        if cell.number == 754:
            # Five days later: only the wider same-amount search reaches it.
            rows.append(["2041-03-07 10:00:15", possible, "合成丙", "", "", "借", "300", "", "CNY", "SYN-X754", "", ""])
            continue
        own, other = (possible, "") if cell.number == 752 else (cell.account("Z"), possible)
        rows.append(["2041-03-02 10:00:15", own, "合成丙", other, "另一个户名", "贷", "7", "",
                     "USD" if cell.number == 753 else "CNY", f"SYN-X{cell.number}", "", ""])
    batch = register(client, cid, book("alternate.csv", rows))
    assert all(r["flow_id"] for r in batch["rows"].values())
    _verify(client, database, cid, cells, [False, False, False, True, False], batch, (56, "3661.00", 4), before)
