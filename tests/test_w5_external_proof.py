"""A W5 fold needs a feasible clock order and no evidence of missing lines in another book."""
import pytest

from test_cross_source_support import register, withdraw
from test_mirror_second_review import A, B, DAY, HEAD, Z, book, row, state


D = "SYN-C-0003"


def _ledgers(client, cid, *, middle=None, serial=""):
    a = [row("09:40:30", A, Z, "贷", 1, 1000),
         *(middle or [row("10:00:10", A, B, "借", 100, 900, serial)]),
         row("10:10:30", A, Z, "贷", 1, 896 if middle else 901)]
    b = [row("09:40:30", B, Z, "贷", 1, 100), row("10:00:11", B, A, "贷", 100, 200, serial),
         row("10:10:30", B, Z, "贷", 1, 201)]
    for member in (book("a.csv", a), book("b.csv", b)):
        register(client, cid, member)


@pytest.mark.parametrize("feasible", [False, True])
def test_minute_tie_does_not_reverse_ordered_seconds(client, make_case, feasible):
    cid = make_case("SYN minute and two seconds")
    # A closes only in order +5, -10, -100 (impossible), or -100, +5, -10
    # (the minute-only record may be placed between the two precise records).
    middle = [row(f"{DAY} 10:00", A, Z, "贷", 5, 905 if feasible else 1005),
              row("10:00:10", A, B, "借", 100, 900 if feasible else 895),
              row("10:00:20", A, D, "借", 10, 895 if feasible else 995)]
    _ledgers(client, cid, middle=middle)
    assert state(client, cid) == ((7, "119.00", 0) if feasible else (8, "219.00", 1))


@pytest.mark.parametrize("serial", ["", "SYN-SHARED-1842"], ids=["W5", "W2"])
def test_other_book_exposes_missing_lines_only_against_w5(client, make_case, serial):
    from app import mirror_pairs

    cid = make_case("SYN third ledger")
    _ledgers(client, cid, serial=serial)
    assert state(client, cid) == (5, "104.00", 0)
    # D saw B pay it and paid A. Neither account's own book shows that movement.
    third = register(client, cid, book("d.csv", [row("10:00:12", D, B, "贷", 100, 600),
                                                  row("10:00:13", D, A, "借", 100, 500)]))
    assert state(client, cid) == ((7, "304.00", 0) if serial else (8, "404.00", 1))
    assert mirror_pairs.unproven_reasons(cid)["ledger_unclosed"] == (0 if serial else 1)
    assert withdraw(client, cid, third) == 200
    assert state(client, cid) == (5, "104.00", 0)


def test_external_evidence_is_scoped_and_needs_distinct_own_entries(client, make_case, database, monkeypatch):
    """A's CNY book has one payment to D. A second receipt cannot use that payment again."""
    from datetime import datetime
    from app import balance_chain
    from test_ledger_mirror_pairs import hundred

    cid = make_case("SYN external line coverage")
    _ledgers(client, cid, middle=[row("10:00:10", A, B, "借", 100, 900),
                                  row("10:00:25", A, D, "借", 5, 895)])
    unrelated = make_case("SYN unrelated ledger")
    register(client, unrelated, book("other.csv", [row("10:00:13", D, A, "借", 7, 500)]))
    usd = row("10:00:15", D, B, "借", 9, 400)
    usd[HEAD.index("币种")] = "USD"
    register(client, cid, book("d.csv", [row("10:00:26", D, A, "贷", 5, 505), usd,
                                         row("10:08:15", D, B, "借", 17, 488)]))
    assert hundred(client, cid) == ["folded", "kept"]
    register(client, cid, book("again.csv", [row("10:00:27", D, A, "贷", 5, 510)]))
    assert hundred(client, cid) == ["", ""]

    start, end = (datetime.fromisoformat(f"{DAY} {clock}") for clock in ("09:58:10", "10:02:11"))
    spans = [(account, "CNY", start, end) for account in (A, B)]
    queries = []
    original = database.q_raw

    def count_reads(sql, params=None):
        queries.append(sql)
        return original(sql, params)

    monkeypatch.setattr(database, "q_raw", count_reads)
    assert balance_chain.closed_by_time(cid, spans * 25) == [False, True] * 25
    # All records write precise nonzero seconds, so no source-precision lookup is needed.
    assert len(queries) == 1


@pytest.mark.parametrize("clock,missing", [(DAY, True), (f"{DAY} 09:58", True), ("09:58:09", False)])
def test_other_book_competes_at_its_written_precision(client, make_case, clock, missing):
    cid = make_case("SYN peer clock precision")
    _ledgers(client, cid)
    # The proof window opens at 09:58:10. Only a second ending before it is certainly outside.
    register(client, cid, book("d.csv", [row(clock, D, A, "借", 7, 500)]))
    assert state(client, cid) == ((7, "211.00", 1) if missing else (6, "111.00", 0))
