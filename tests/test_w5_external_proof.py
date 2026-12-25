"""A W5 fold needs a feasible clock order and no evidence of missing lines in another book."""
import pytest

from test_cross_source_support import register, withdraw
from test_mirror_second_review import A, B, DAY, HEAD, Z, book, row, state
from test_mirror_serial_source import serial_book


D = "SYN-C-0003"


def _ledgers(client, cid, *, middle=None, serial="", scoped=False):
    a = [row("09:40:30", A, Z, "贷", 1, 1000),
         *(middle or [row("10:00:10", A, B, "借", 100, 900, serial)]),
         row("10:10:30", A, Z, "贷", 1, 896 if middle else 901)]
    b = [row("09:40:30", B, Z, "贷", 1, 100), row("10:00:11", B, A, "贷", 100, 200, serial),
         row("10:10:30", B, Z, "贷", 1, 201)]
    for name, rows in (("a.csv", a), ("b.csv", b)):
        register(client, cid, serial_book(name, rows, scoped, at=1))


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


@pytest.mark.parametrize("serial,scoped", [
    ("", False), ("SYN-SHARED-1842", False), ("SYN-SHARED-1842", True),
], ids=["W5", "local", "scoped"])
def test_other_book_exposes_missing_lines_only_against_w5(client, make_case, serial, scoped):
    from app import mirror_pairs
    from test_mirror_second_review import flows

    cid = make_case("SYN third ledger")
    _ledgers(client, cid, serial=serial, scoped=scoped)
    assert state(client, cid) == (5, "104.00", 0)
    # D saw B pay it and paid A. Neither account's own book shows that movement.
    third = register(client, cid, book("d.csv", [row("10:00:12", D, B, "贷", 100, 600),
                                                  row("10:00:13", D, A, "借", 100, 500)]))
    assert state(client, cid) == ((7, "304.00", 0) if scoped else (8, "404.00", 1))
    assert mirror_pairs.unproven_reasons(cid)["ledger_unclosed"] == (0 if scoped else 1)
    if scoped:
        # D contests closure here too. Only the declared reference remains.
        [(_, closed, _)] = mirror_pairs.proof_census(cid)[0]
        assert not closed
        pairs = mirror_pairs.rule_pairs(cid, [item["id"] for item in flows(client, cid)])
        assert len(pairs) == 2 and all("参考号相同" in pair["statement"] for pair in pairs.values())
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
    # One count chooses how the ledgers are read, then one read answers all fifty spans, and one finds which numbers
    # their rows name are cards of the ledgers themselves (own_transfers). All records write precise nonzero
    # seconds, so no source-precision lookup is needed.
    counts = [sql for sql in queries if "account_flow_ids(?,?)) wanted" in sql]
    cards = [sql for sql in queries if "from card_accounts" in sql]
    assert (len(counts), len(cards), len(queries)) == (1, 1, 3)


@pytest.mark.parametrize("clock,missing", [(DAY, True), (f"{DAY} 09:58", True), ("09:58:09", False)])
def test_other_book_competes_at_its_written_precision(client, make_case, clock, missing):
    cid = make_case("SYN peer clock precision")
    _ledgers(client, cid)
    # The proof window opens at 09:58:10. Only a second ending before it is certainly outside.
    register(client, cid, book("d.csv", [row(clock, D, A, "借", 7, 500)]))
    assert state(client, cid) == ((7, "211.00", 1) if missing else (6, "111.00", 0))


def directory_contrast(client, cid, carrier, *, paid="10:00:00", received="10:00:30",
                       first="10:00:12", last="10:00:13", currency="CNY"):
    """A and B record 100 and 50. D records B→D→A, absent from both own ledgers."""
    from test_mirror_directory_carrier import HEAD as heading, PAYER, PAYEE, _folder

    a = (PAYER[0], PAYER[1].replace(b"10:00:00", paid.encode()))
    b = (PAYEE[0], PAYEE[1].replace(b"10:00:30", received.encode()))
    d = ("third.csv", (heading.rstrip() + ",交易币种\n"
         f"2026-01-02 {first},SYN-D-0004,丁,SYN-B-0002,乙,贷,100.00,600.00,{currency}\n"
         f"2026-01-02 {last},SYN-D-0004,丁,SYN-A-0001,甲,借,100.00,500.00,{currency}\n").encode())
    if carrier == "directory":
        _folder(client, cid, a, b, d)
    else:
        register(client, cid, a)
        register(client, cid, b)
        if carrier == "mixed":
            _folder(client, cid, d)
        else:
            register(client, cid, d)


@pytest.mark.parametrize("carrier", ["plain", "directory", "mixed"])
def test_third_ledger_can_contest_one_end_without_being_a_mirror_candidate(client, make_case, carrier):
    from app import mirror_pairs
    from test_ledger_mirror_pairs import counted, listing

    cid = make_case("SYN reciprocal directory books " + carrier)
    directory_contrast(client, cid, carrier)
    # Four opening/closing rows, four 100.00 observations, and a proven pair of 50.00.
    assert state(client, cid) == (9, "454.00", 1)
    assert counted(client, cid) == (9, [{"currency": "CNY", "amount": "454.00"}], 1)
    assert mirror_pairs.unproven_reasons(cid)["ledger_unclosed"] == 1
    items = listing(client, cid)["items"]
    assert sorted(row["mirror_role"] for row in items if row["amount"] == "50.00") == ["folded", "kept"]
    assert [row["mirror_role"] for row in items if row["amount"] == "100.00"] == [None] * 4


@pytest.mark.parametrize("paid,received,first,last,inside", [
    ("10:00:01", "10:00:30", "10:02:50", "10:02:51", False),
    ("10:00:59", "10:00:30", "10:02:50", "10:02:51", True),
    ("10:00", "10:00:30", "10:02:50", "10:02:51", True),
    ("10:00:30", "10:00", "10:02:50", "10:02:51", True),
    ("10:00", "10:00:30", "09:57:58", "09:57:59", False),
    ("10:00", "10:00:30", "09:58:00", "09:58:01", True),
    ("10:00", "10:00:30", "10:03:00", "10:03:01", False),
])
def test_entire_written_time_of_both_records_bounds_the_w5_window(client, make_case, paid, received, first, last, inside):
    """Inside the envelope D's records contest the balances' proof. Outside it the proof stands, and since v39 the pair
    waits because D writes transfers its two parties' books lack, minutes away (counter_records)."""
    from app import mirror_pairs

    cid = make_case("SYN full precision of W5 envelope")
    directory_contrast(client, cid, "plain", paid=paid, received=received, first=first, last=last)
    assert state(client, cid) == (9, "454.00", 1)
    reasons = mirror_pairs.unproven_reasons(cid)
    assert (reasons.get("ledger_unclosed", 0), reasons.get("counter_records", 0)) == ((1, 0) if inside else (0, 1))


def test_directory_competition_stays_in_its_own_currency_and_case(client, make_case):
    from test_ledger_mirror_pairs import counted
    foreign = make_case("SYN another case with the same account texts")
    directory_contrast(client, foreign, "directory")
    cid = make_case("SYN USD does not contest CNY")
    directory_contrast(client, cid, "directory", currency="USD")
    assert counted(client, cid) == (8, [{"currency": "CNY", "amount": "154.00"},
                                       {"currency": "USD", "amount": "200.00"}], 2)
    assert counted(client, foreign) == (9, [{"currency": "CNY", "amount": "454.00"}], 1)


@pytest.mark.parametrize("receipts", [1, 2])
def test_directory_external_receipts_need_distinct_compatible_own_movements(client, make_case, receipts):
    from test_ledger_mirror_pairs import counted, hundred
    from test_mirror_directory_carrier import _folder

    cid = make_case("SYN matched directory movements")
    a = [row("09:40:30", A, Z, "贷", 1, 1000), row("10:00:10", A, B, "借", 100, 900),
         row("10:00:20", A, D, "借", 5, 895), row("10:10:30", A, Z, "贷", 1, 896)]
    b = [row("09:40:30", B, Z, "贷", 1, 100), row("10:00:11", B, A, "贷", 100, 200),
         row("10:10:30", B, Z, "贷", 1, 201)]
    d = [row("10:00:26", D, A, "贷", 5, 505), row("10:00:27", D, A, "贷", 5, 510)]
    _folder(client, cid, book("a.csv", a), book("b.csv", b), book("d.csv", d[:receipts]))
    # D has no bookends, so each of its rows still counts. Only the first can
    # correspond to A's single 5.00 payment in the proof of the A→B transfer.
    if receipts == 1:
        assert hundred(client, cid) == ["folded", "kept"]
        assert counted(client, cid) == (7, [{"currency": "CNY", "amount": "114.00"}], 1)
    else:
        assert hundred(client, cid) == ["", ""]
        assert counted(client, cid) == (9, [{"currency": "CNY", "amount": "219.00"}], 0)


def test_available_balance_is_not_a_posting_chain(client, make_case, monkeypatch):
    from test_trial_trace_decision import AVAILABLE, declaration, intake_note

    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case("SYN available balance is not a ledger")
    _ledgers(client, cid)
    assert state(client, cid) == (5, "104.00", 0)
    note = intake_note(client, cid, declaration(account=A, day=DAY, balance=AVAILABLE))
    assert state(client, cid) == (6, "204.00", 1)
    assert withdraw(client, cid, note) == 200
    assert state(client, cid) == (5, "104.00", 0)


@pytest.mark.parametrize("serial", ["暂无", "未知", "不详", "NaN", "N/A", "无无", "無", "Ｎ／Ａ", "000-000"])
def test_placeholder_cannot_join_two_excerpts(client, make_case, serial):
    cid = make_case("SYN unscoped bank numbers " + serial)
    register(client, cid, book("a.csv", [row("10:00:10", A, B, "借", 100, "", serial)]))
    register(client, cid, book("b.csv", [row("10:00:11", B, A, "贷", 100, "", serial)]))
    assert state(client, cid) == (2, "200.00", 1)


@pytest.mark.parametrize("clock", ["", "SYN-invalid-clock"])
def test_unplaced_movement_in_another_book_blocks_only_the_affected_chain(client, make_case, clock):
    cid = make_case("SYN unknown movement time")
    _ledgers(client, cid)
    assert state(client, cid) == (5, "104.00", 0)
    # Keep a valid unrelated row so the ordinary import registers the journal.
    missing = row(clock, D, A, "贷", 7, 107)
    other = row("10:03:11", D, Z, "借", 1, 106)
    source = register(client, cid, book("unknown.csv", [missing, other]))
    assert source["rows"][2]["reason_code"] in {"missing_time", "invalid_time"}
    assert state(client, cid) == (7, "205.00", 1)
    assert withdraw(client, cid, source) == 200
    assert state(client, cid) == (5, "104.00", 0)


@pytest.mark.parametrize("early_balance, expected", [(999, (7, "205.00", 1)), (950, (6, "105.00", 0))])
def test_available_statement_reaches_a_window_only_in_its_segment(client, make_case, monkeypatch,
                                                                 early_balance, expected):
    from test_trial_trace_decision import AVAILABLE, declaration, intake_note

    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case("SYN statement before bookends")
    register(client, cid, book("a.csv", [
        row("09:20:30", A, Z, "贷", 1, early_balance), row("09:40:30", A, Z, "贷", 1, 1000),
        row("10:00:10", A, B, "借", 100, 900), row("10:10:30", A, Z, "贷", 1, 901)]))
    register(client, cid, book("b.csv", [
        row("09:40:30", B, Z, "贷", 1, 100), row("10:00:11", B, A, "贷", 100, 200),
        row("10:10:30", B, Z, "贷", 1, 201)]))
    assert state(client, cid) == (6, "105.00", 0)
    note = intake_note(client, cid, declaration(account=A, day=DAY, since="09:20", until="09:21", balance=AVAILABLE))
    assert state(client, cid) == expected
    assert withdraw(client, cid, note) == 200
    assert state(client, cid) == (6, "105.00", 0)
