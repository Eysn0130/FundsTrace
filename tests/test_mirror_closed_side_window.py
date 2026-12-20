"""Competition around a closed ledger, via synthetic imports and the ordinary case views."""
from datetime import timedelta

from test_cross_source_support import register, withdraw
from test_mirror_closed_side import GAP_BEFORE, _cell
from test_mirror_closed_side_rule import _load, _reopen
from test_mirror_second_review import HEAD, book, peers, state


def _check(actual, cell, folded):
    payer, payee = (f"SYN-{cell.number:05d}-{end}0" for end in ("P", "R"))
    assert (actual[payer], actual[payee]) == ((payee, payer) if folded else (None, None)), cell.number


def test_unposted_rows_break_only_the_affected_proof(client, database, make_case):
    # The first three pairs initially have two closed books. In the rest only B closes.
    # A 7-yuan movement cannot rival a 300-yuan transfer but can break B's balance proof.
    near = "2041-03-02 10:00:12"
    examples = [
        # account, clock, direction, amount, currency, status, second clock, reason, still folded
        ("A", near, "未释义", "300", "CNY", "1", near, "invalid_direction", False),
        ("A", near, "借", "300", "CNY", "02", near, "unknown_status", False),
        ("A", near, "借", "300", "CNY", "1", "2041-03-02 10:00:14", "conflicting_time", False),
        ("A", near, "未释义", "300", "USD", "1", near, "invalid_direction", True),
        ("A", near, "未释义", "299.99", "CNY", "1", near, "invalid_direction", True),
        ("A", near, "贷", "300", "CNY", "02", near, "unknown_status", True),
        ("B", near, "贷", "7", "CNY", "02", near, "unknown_status", False),
        ("A", "2041-03-12 10:00:13", "未释义", "300", "CNY", "1", "2041-03-12 10:00:13", "invalid_direction", False),
        ("A", "2041-03-12 10:00:14", "未释义", "300", "CNY", "1", "2041-03-12 10:00:14", "invalid_direction", True),
    ]
    cid = make_case()
    cells = [_cell(300 + i, [(10, 13)], extra=() if i < 3 else GAP_BEFORE) for i in range(len(examples))]
    _load(client, cid, *cells)
    before = peers(client, cid)
    rows = []
    for cell, (own, stamp, sign, amount, unit, status, other, _, _) in zip(cells, examples, strict=True):
        _check(before, cell, True)
        rows.append([stamp, cell.account(own), "合成甲" if own == "A" else "合成乙", "", "", sign, amount,
                     "398.00", unit, f"SYN-X{cell.number}", "转账", "", status, other])
    later = "2041-05-31 12:00:01"
    rows.append([later, "SYN-Z", "合成丙", "", "", "借", "7", "100", "CNY", "SYN-Z1", "转账", "", "1", later])
    batch = register(client, cid, book("pending.csv", rows, head=[*HEAD, "交易是否成功", "交易日期时间"]))
    for i, (*_, reason, _) in enumerate(examples, 2):
        record = batch["rows"][i]
        assert (record["disposition"], record["reason_code"]) == ("unresolved", reason)
    # Nine sets of eight bookends + nine transfers + one posted 7 + five unpaired 300s.
    for cold in (False, True):
        if cold:
            _reopen(database)
        actual = peers(client, cid)
        for cell, (*_, folded) in zip(cells, examples, strict=True):
            _check(actual, cell, folded)
        assert state(client, cid) == (87, "4279.00", 5)
    assert withdraw(client, cid, batch) == 200
    _reopen(database)
    assert peers(client, cid) == before
    assert state(client, cid) == (81, "2772.00", 0)


def _zoned(cell):
    # The payer is already on the next calendar day at UTC 10:00.
    for row in cell.rows:
        hours = 14 if row.account == cell.account("A") else -5
        row.shown = f"{row.instant + timedelta(hours=hours)}{hours:+03d}:00"
    return cell


def test_ten_days_include_only_overlapping_intervals_on_either_clock(client, database, make_case):
    # [Feb 20 10:00:35, Mar 12 10:00:38.999999]. A bare clock could be UTC-12 through UTC+14.
    examples = [
        # zoned group, rival's source cell, overlaps
        (True, "2041-03-12 09:30:00+00:00", True),
        (True, "2041-03-12 17:30:00+08:00", True),
        (True, "2041-03-12 04:30:00-05:00", True),
        (True, "2041-02-19 22:00:35-12:00", True),
        (True, "2041-02-19 22:00:34-12:00", False),
        (True, "2041-03-12 05:00:39-05:00", False),
        (True, "2041-02-19 22:00", True),
        (True, "2041-02-19 22:00:34", False),
        (True, "2041-03-13", True),
        (True, "2041-03-13 00:00:39", False),
        (False, "2041-02-19 20:00:35+00:00", True),
        (False, "2041-02-19 20:00:34+00:00", False),
        (False, "2041-03-12 22:00:38+00:00", True),
        (False, "2041-03-12 22:00:39+00:00", False),
    ]
    cid = make_case()
    cells, rows = [], []
    for i, (zoned, stamp, _) in enumerate(examples, 320):
        cell = _cell(i, [(35, 38)], extra=GAP_BEFORE)
        cells.append(_zoned(cell) if zoned else cell)
        rows.append([stamp, cell.account("A"), "合成甲", "", "", "借", "300", "", "CNY", f"SYN-X{i}", "转账", ""])
    _load(client, cid, *cells)
    before = peers(client, cid)
    for cell in cells:
        _check(before, cell, True)
    batch = register(client, cid, book("clocks.csv", rows))
    assert sum(bool(r["flow_id"]) for r in batch["rows"].values()) == len(rows)
    _reopen(database)
    actual = peers(client, cid)
    for cell, (_, _, overlaps) in zip(cells, examples, strict=True):
        _check(actual, cell, not overlaps)
    assert withdraw(client, cid, batch) == 200
    assert peers(client, cid) == before


def test_three_day_assignment_keeps_the_last_possible_second(client, database, make_case):
    # One visible payment, two receipts. At exactly three days either receipt could
    # be its peer. A second later only the near receipt is possible, irrespective of local dates.
    cid = make_case()
    cells = []
    for i, seconds in enumerate((3 * 86400, 3 * 86400 + 1), 340):
        cell = _cell(i, [(35, 38), (35 + seconds, 35 + seconds)], hide={("payer", 1)}, extra=GAP_BEFORE)
        cells.append(_zoned(cell))
    _load(client, cid, *cells)
    _reopen(database)
    actual = peers(client, cid)
    _check(actual, cells[0], False)
    _check(actual, cells[1], True)
    assert actual["SYN-00340-R1"] is actual["SYN-00341-R1"] is None
    assert state(client, cid) == (21, "1516.00", 1)


def test_closure_cannot_skip_a_movement_written_after_the_bookend(client, database, make_case):
    # UTC 08:00:00 to 08:00:03. B's next bookend is three days later at
    # 10:00 UTC (05:00 local). At +14:00 an earlier entry reads 22:00.
    cid = make_case()
    cells = [_zoned(_cell(i, [(-7200, -7197)], days=3, extra=GAP_BEFORE)) for i in range(350, 353)]
    _load(client, cid, *cells)
    before = peers(client, cid)
    for cell in cells:
        _check(before, cell, True)
    stamps = ("2041-03-05 22:00:02+14:00", "2041-03-05 22:00:02", "2041-03-07 22:00:02+14:00")
    batch = register(client, cid, book("different-amount.csv", [
        [stamp, cell.account("B"), "合成乙", "", "", "贷", "7", "", "CNY", f"SYN-X{cell.number}", "转账", ""]
        for cell, stamp in zip(cells, stamps, strict=True)]))
    _reopen(database)
    actual = peers(client, cid)
    for cell in cells:
        _check(actual, cell, cell is cells[-1])
    assert withdraw(client, cid, batch) == 200
    assert peers(client, cid) == before
