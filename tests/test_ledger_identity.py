"""Which identifiers a case reads as one ledger, and which records as one leg (E line, ledger-identity-v5).

Every case is synthetic. A case is read after each write that changes its records. What the canvas and
the totals make of the reading is in test_ledger_identity_readers.
"""
from datetime import datetime, timedelta
from decimal import Decimal
import threading

import pytest

from app import account_identity, db
from test_cross_source_support import cold_reopen, register, withdraw

ACCOUNT, CARD = "6230000000000101", "6222000011110001"
PAYER, THIRD = "6217000000000009", "6230000000000226"
COUNTERS = (PAYER, "6217000000000017", "6217000000000025", "6217000000000033", "6217000000000041",
            "6217000000000058")
START = datetime(2026, 1, 2, 10, 0, 7)


def _busy(count=60):
    """A ledger in daily use, that pays and is paid by each of six: ``(time, counterparty, side, amount, balance, serial)``.
    What a holder pays to three alone proves no one book (2026-12-29)."""
    rows, balance = [], Decimal(20000)
    for number in range(count):
        movement = Decimal((-1) ** number * (37 + 13 * (number % 53)) + (5 if number % 4 == 0 else 0))
        balance += movement
        rows.append((START + number * timedelta(hours=5, seconds=7), COUNTERS[(number + number // 6) % 6],
                     "贷" if movement > 0 else "借", abs(movement), balance, f"SYN-L-{20301001 + 7919 * number}"))
    return rows


def _total(rows, times=1):
    """The money of ``times`` copies of ``rows``, as the totals state it."""
    return f"{times * sum(row[3] for row in rows):.2f}"


def _book(name, column, own, rows, *, holder="李四", serial=True):
    head = f"交易时间,{column},本方户名,对方账号,对方户名,借贷标志,交易金额,余额" + (",交易流水号" if serial else "")
    lines = [f"{stamp:%Y-%m-%d %H:%M:%S},{own},{holder},{counter},张三,{side},{amount:.2f},{balance:.2f}"
             + (f",{number}" if serial else "") for stamp, counter, side, amount, balance, number in rows]
    return name, "\n".join([head, *lines, ""]).encode()


def _read(cid):
    # The read after the last write may still wait for its turn.
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    return (
        {row["member"]: row["ledger"] for row in db.q_raw(
            "select member,ledger from ledger_identities where case_id=?", [cid])},
        {(row["left_key"], row["right_key"]): row["verdict"] for row in db.q_raw(
            "select left_key,right_key,verdict from ledger_identity_pairs where case_id=? and verdict<>'same'", [cid])},
        db.q_raw("""select count(*) records,count(distinct leg) legs,count(*) filter (where held is not null) held
            from ledger_leg_folds where case_id=?""", [cid])[0])


def test_an_account_export_and_a_card_export_of_one_ledger_are_read_as_one(client, make_case):
    """S7 of the plan: the same sixty postings under the account number and under the card number.
    Withdrawing one export takes the reading back."""
    cid = make_case("identity two exports")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    assert _read(cid) == ({}, {}, {"records": 0, "legs": 0, "held": 0})
    card = register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    joined, held, legs = _read(cid)
    assert len(joined) == 1 and set(joined.items()) <= {(CARD, ACCOUNT), (ACCOUNT, CARD)} and held == {}
    assert legs == {"records": 120, "legs": 60, "held": 0}
    # Stored only: the totals still count both exports.
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["funds"]["observation_count"] == 120
    assert withdraw(client, cid, card) == 200
    assert _read(cid) == ({}, {}, {"records": 0, "legs": 0, "held": 0})


def test_exports_without_serials_meet_the_same_bar(client, make_case):
    cid = make_case("identity bare")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy(), serial=False))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy(), serial=False))
    joined, held, legs = _read(cid)
    assert len(joined) == 1 and held == {} and legs == {"records": 120, "legs": 60, "held": 0}


def test_too_short_a_coincidence_is_stored_open_with_its_reason(client, make_case):
    """Without a serial column the short coincidence stays open."""
    cid = make_case("identity short")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy(12), serial=False))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy(12), serial=False))
    joined, held, legs = _read(cid)
    assert joined == {} and set(held.values()) == {"copy_short_rows"} and legs["records"] == 0
    [row] = db.q_raw("select shared,detail from ledger_identity_pairs where case_id=?", [cid])
    assert row["shared"] == 12 and "rows=12" in row["detail"]


def test_two_holders_are_never_one_ledger(client, make_case):
    """Two accounts a script runs alike, under two names: the name keeps them apart."""
    cid = make_case("identity names")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy(), holder="王五"))
    joined, held, legs = _read(cid)
    assert joined == {} and set(held.values()) == {"names_differ"} and legs["records"] == 0


def test_keys_that_pay_each_other_are_never_one_ledger(client, make_case):
    """A third export shows the account paying the card: a ledger does not pay itself."""
    cid = make_case("identity transact")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    assert len(_read(cid)[0]) == 1
    later = [(START + timedelta(days=40), CARD, "借", Decimal("12.00"), Decimal("19000.00"), "SYN-X-001")]
    register(client, cid, _book("later.csv", "本方账号", ACCOUNT, later))
    joined, held, legs = _read(cid)
    assert joined == {} and set(held.values()) == {"members_transact"} and legs["records"] == 0


def test_a_ledger_that_posts_once_to_each_key_keeps_them_apart(client, make_case):
    """Two keys hold one leg alike, under one number. The payer's own ledger posts twice under that number,
    once to each: two receipts on two ledgers. Paying one of them and a stranger tells nothing of the two."""
    cid = make_case("identity posted twice")
    # The last two imports wait for the comparison of the two long books: 15 s alone, more beside other tests.
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    stamp, _, _, amount, _, number = _busy()[0]
    batch = [(stamp, ACCOUNT, "借", amount, Decimal("900.00"), number),
             (stamp, THIRD, "借", amount, Decimal("900.00") - amount, number)]
    stranger = register(client, cid, _book("payer.csv", "本方账号", PAYER, batch, holder="张三"), timeout=120)
    joined, held, _ = _read(cid)
    assert len(joined) == 1 and held == {}
    assert withdraw(client, cid, stranger) == 200
    batch[1] = (stamp, CARD, *batch[1][2:])
    register(client, cid, _book("payer.csv", "本方账号", PAYER, batch, holder="张三"), timeout=120)
    joined, held, _ = _read(cid)
    assert joined == {} and held[tuple(sorted((ACCOUNT, CARD)))] == "counter_posts_twice"


def _savings():
    """The shape a real pair showed (counts only were reported): a ledger whose exports write most rows
    to the day, post a transfer and its fee under one number, and date interest and its tax a day apart."""
    rows, balance, day = [], Decimal(50000), datetime(2026, 1, 5)
    for number in range(160):
        day += timedelta(days=1)
        movement = Decimal((-1) ** number * (211 + 17 * (number % 61)))
        balance += movement
        stamp = day if number % 2 else day + timedelta(hours=9 + number % 8, minutes=number % 50, seconds=3 + number % 50)
        rows.append((stamp, COUNTERS[number % len(COUNTERS)], "贷" if movement > 0 else "借", abs(movement), balance,
                     f"SYN-S-{number:03d}"))
        if number % 10 in (3, 4):
            balance -= Decimal("1.50")
            rows.append((stamp, "", "借", Decimal("1.50"), balance, f"SYN-S-{number:03d}"))
        if number % 40 == 19:
            for side, amount, name in (("贷", Decimal("8.40"), "INT"), ("借", Decimal("1.68"), "TAX")):
                balance += amount if side == "贷" else -amount
                rows.append((day + timedelta(hours=23, minutes=58, seconds=10), "", side, amount, balance,
                             f"SYN-{name}-{number:03d}"))
    return rows


def test_exports_that_date_interest_a_day_apart_and_repeat_numbers_are_one_ledger(client, make_case):
    """A number the ledger itself writes on two postings is read as no number, and keeps no pair apart."""
    cid = make_case("identity savings")
    rows = _savings()
    later = [(stamp + timedelta(days=1) if number[4:7] in ("INT", "TAX") else stamp, *rest, number)
             for stamp, *rest, number in rows]
    assert sum(one != other for one, other in zip(rows, later)) == 8
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, rows))
    register(client, cid, _book("card.csv", "本方卡号", CARD, later))
    joined, held, legs = _read(cid)
    assert len(joined) == 1 and held == {}
    [row] = db.q_raw("select shared,detail from ledger_identity_pairs where case_id=?", [cid])
    assert row["shared"] == len(rows) - 8 and "shifted=8" in row["detail"]
    # The postings the exports date a day apart count once like the rest.
    assert legs == {"records": 2 * len(rows), "legs": len(rows), "held": 0}


@pytest.mark.parametrize("heading", ["交易流水号", "凭证号"])
def test_postings_the_two_exports_do_not_write_alike_count_once(client, make_case, heading):
    """Four omitted numbers and two different numbers on the same 240 movements.
    The balance chain can support differing vouchers, never conflicting bank IDs."""
    from test_ledger_fold_evidence import _check

    cid = make_case("identity two writings")
    rows = _busy(240)
    other = [(stamp, counter, side, amount, balance,
              "" if 10 <= position < 14 else f"SYN-K-{position}" if position in (20, 21) else number)
             for position, (stamp, counter, side, amount, balance, number) in enumerate(rows)]
    sources = []
    for name, data in (_book("acc.csv", "本方账号", ACCOUNT, rows), _book("card.csv", "本方卡号", CARD, other)):
        sources.append(register(client, cid, (name, data.replace("交易流水号".encode(), heading.encode()))))
    joined, held, legs = _read(cid)
    [row] = db.q_raw("select shared,detail from ledger_identity_pairs where case_id=?", [cid])
    # A number one export leaves out differs from nothing: those four are alike as the case first compares them.
    assert row["shared"] == (238 if heading == "交易流水号" else 234), row["detail"]
    if heading == "交易流水号":
        assert joined == {} and held == {(CARD, ACCOUNT): "number_differs"}
        assert legs == {"records": 0, "legs": 0, "held": 0}
        canvas = _check(client, cid, 480, 480, _total(rows, 2))
        assert {ACCOUNT, CARD} <= canvas["marks"].keys()
        review = client.get("/api/graph/possible-repeats", params={
            "case_id": cid, "account": ACCOUNT, "other": CARD, "limit": 240}).raise_for_status().json()
        assert review["total"] == 240
        for position in (20, 21):
            assert [[str(src["rows"][position + 2]["flow_id"])] for src in sources] in review["pairs"]
    else:
        assert len(joined) == 1 and held == {} and "twins=2 two_ways=4" in row["detail"]
        assert legs == {"records": 480, "legs": 240, "held": 0}
        _check(client, cid, 240, 480, _total(rows))


def test_one_table_that_holds_the_ledger_under_both_numbers_states_each_posting_once(client, make_case):
    """One sheet lists the postings under the account and again under the card (two queries pasted into
    one table). They are one ledger, and each posting is one, as with two files."""
    cid = make_case("identity one table")
    _, account = _book("acc.csv", "本方账号", ACCOUNT, _busy())
    _, card = _book("card.csv", "本方账号", CARD, _busy())
    register(client, cid, ("both.csv", account + card.split(b"\n", 1)[1]))
    joined, held, legs = _read(cid)
    assert len(joined) == 1 and held == {} and legs == {"records": 120, "legs": 60, "held": 0}


def test_a_row_one_table_prints_twice_is_one_posting_where_the_ledger_runs_through_it_once(client, make_case):
    """Each number's rows state one posting twice, the counterparty by two of its numbers. The
    transaction number and the balance after it are one, so it is one posting before any two numbers are compared,
    at the end of the ledger as well (posting-identity-v14)."""
    for position, legs in ((70, {"records": 280, "legs": 140, "held": 0}), (139, {"records": 280, "legs": 140, "held": 0})):
        cid = make_case(f"identity printed twice {position}")
        rows = _busy(140)
        stamp, _, *rest = rows[position]
        rows = rows[:position] + [(stamp, THIRD, *rest)] + rows[position:]
        _, account = _book("acc.csv", "本方账号", ACCOUNT, rows)
        _, card = _book("card.csv", "本方账号", CARD, rows)
        register(client, cid, ("both.csv", account + card.split(b"\n", 1)[1]))
        joined, held, found = _read(cid)
        assert len(joined) == 1 and held == {} and found == legs
        [ledger] = joined.values()
        assert account_identity.node_marks(cid, {ledger})[ledger]["legs"] == 0


def test_two_postings_of_one_instant_that_print_the_balance_after_both_stay_two(client, make_case):
    """One table states two payments of one amount at one instant, each row printing the balance after
    both. The balance before them is not the one a single posting starts from, though the next row starts
    from the balance they print: two postings, which the rows under the other number state again."""
    cid = make_case("identity instant total")
    rows = _busy(140)
    stamp, _, side, amount, balance, number = rows[70]
    step = amount if side == "借" else -amount
    rows = (rows[:70] + [(stamp, counter, side, amount, balance - step, number) for counter in (PAYER, THIRD)]
            + [(*row[:4], row[4] - step, row[5]) for row in rows[71:]])
    _, account = _book("acc.csv", "本方账号", ACCOUNT, rows)
    _, card = _book("card.csv", "本方账号", CARD, rows)
    register(client, cid, ("both.csv", account + card.split(b"\n", 1)[1]))
    joined, held, found = _read(cid)
    assert len(joined) == 1 and held == {} and found == {"records": 282, "legs": 141, "held": 0}


@pytest.mark.parametrize("column,second,held", [("本方卡号", CARD, 0), ("本方账号", "6230-0000-0000-0101", 2)])
def test_only_numbers_the_comparison_joined_count_once_without_the_balance_before(client, make_case, column, second, held):
    """Two exports of one ledger, both missing the rows before one posting. Under an account and a card
    that the comparison of the exports read as one ledger, the posting counts once. Under one account
    written two ways nothing was compared: without the balance it starts from, it is held."""
    cid = make_case(f"identity gap {column}")
    rows = _busy(140)
    rows = rows[:70] + rows[73:]
    register(client, cid, _book("one.csv", "本方账号", ACCOUNT, rows))
    register(client, cid, _book("two.csv", column, second, rows))
    joined, _, found = _read(cid)
    assert len(joined) == (0 if held else 1) and found == {"records": 274, "legs": 137, "held": held}
    assert {row["held"] for row in db.q_raw(
        "select held from ledger_leg_folds where case_id=? and held is not null", [cid])} == (
            {"leg_no_prior_balance"} if held else set())


def test_one_leg_written_with_two_counterparty_numbers_is_one_leg(client, make_case):
    """P3 of the plan: one ledger exported twice, one export naming the counterparty's account and the other its
    card, or one table stating the leg twice: the number and the balance are one, and the import counts one posting."""
    cid = make_case("identity counter")
    rows = _busy(6)
    other = [(stamp, CARD if counter == PAYER else counter, side, amount, balance, number)
             for stamp, counter, side, amount, balance, number in rows]
    register(client, cid, _book("one.csv", "本方账号", ACCOUNT, rows))
    register(client, cid, _book("two.csv", "本方账号", ACCOUNT, other))
    assert _read(cid)[2] == {"records": 0, "legs": 0, "held": 0}
    assert db.q_raw("select count(*) n from flows where case_id=?", [cid])[0]["n"] == 6
    stamp, _, _, amount, balance, _ = rows[-1]
    batch = [(stamp + timedelta(days=1), counter, "借", amount, balance - amount, "SYN-B-001")
             for counter in (PAYER, THIRD)]
    register(client, cid, _book("batch.csv", "本方账号", ACCOUNT, batch))
    assert _read(cid)[2] == {"records": 0, "legs": 0, "held": 0}
    assert db.q_raw("select count(*) n from flows where case_id=?", [cid])[0]["n"] == 7


def test_a_holder_name_written_two_ways_keeps_no_keys_apart(client, make_case):
    """Width, spaces and a bracketed note are writing, not another holder."""
    cid = make_case("identity name writing")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy(), holder="李 四（借记卡）"))
    joined, held, _ = _read(cid)
    assert len(joined) == 1 and held == {}


def test_a_posting_that_names_its_own_ledger_is_no_transfer_between_two(client, make_case):
    """Both exports hold one row whose counterparty is the account itself: under the account number both
    ends are the own key, under the card number it reads as the card paying the account. One leg on one
    balance is one ledger's posting, not a transfer between two."""
    cid = make_case("identity own transfer")
    rows = _busy()
    stamp, _, _, _, balance, _ = rows[-1]
    own = rows + [(stamp + timedelta(hours=1), ACCOUNT, "借", Decimal("12.00"), balance - 12, "SYN-L-OWN")]
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, own))
    register(client, cid, _book("card.csv", "本方卡号", CARD, own))
    joined, held, _ = _read(cid)
    assert len(joined) == 1 and held == {}


def test_reading_the_identities_never_fails_an_import(client, make_case, monkeypatch):
    """A failure in this reading leaves the import committed and the case unread, each record counted as written."""
    cid = make_case("identity failure")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))

    read = account_identity._joined

    def broken(case_id, *_):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(account_identity, "_joined", broken)
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["funds"]["observation_count"] == 120
    assert _read(cid)[0] == {} and account_identity.unread(cid) == "failed"
    # The totals do not look finished: both files wait to be checked again.
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["unjudged_files"] == 2
    monkeypatch.setattr(account_identity, "_joined", read)
    assert len(_read(cid)[0]) == 1
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["flows"] == 60 and "unjudged_files" not in stats


def test_files_wait_to_be_checked_while_their_books_are_compared_and_after_a_restart(client, make_case, database, monkeypatch):
    """The totals look finished only when the comparison has ended: not while it runs, nor where the program was closed first."""
    cid, compare = make_case("identity pending"), account_identity._compared
    waiting = lambda: {name: value for name, value in client.get(f"/api/v1/cases/{cid}/stats").json().items()
                       if name in ("flows", "unjudged_files", "ledgers_pending")}
    assert waiting() == {"flows": 0}
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    assert account_identity.wait_idle(60) and waiting() == {"flows": 60}

    def again():
        with db.transaction():
            # As a program with other rules finds the case.
            db.x("update ledger_identity_state set policy='former' where case_id=?", [cid])
        account_identity.ensure_all()
    begun, go = threading.Event(), threading.Event()

    def held(case_id):
        begun.set()
        assert go.wait(60)
        return compare(case_id)
    monkeypatch.setattr(account_identity, "_compared", held)
    again()
    assert begun.wait(60)
    assert waiting() == {"flows": 60, "unjudged_files": 2, "ledgers_pending": True}
    go.set()
    assert account_identity.wait_idle(60) and waiting() == {"flows": 60}

    def closed(_case_id):
        raise account_identity._Cancelled
    monkeypatch.setattr(account_identity, "_compared", closed)
    again()
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    # Opened again, every print counts until the books are compared.
    assert waiting() == {"flows": 120, "unjudged_files": 2, "ledgers_pending": True}
    monkeypatch.setattr(account_identity, "_compared", compare)
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and waiting() == {"flows": 60}


def test_the_identities_are_not_read_where_switched_off(client, make_case, monkeypatch):
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", "off")
    cid = make_case("identity off")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    assert _read(cid) == ({}, {}, {"records": 0, "legs": 0, "held": 0})
    assert not db.q_raw("select 1 from ledger_identity_state where case_id=?", [cid])
    # A measurement reads one case at will.
    account_identity._read(cid)
    assert len(_read(cid)[0]) == 1


def test_writes_of_a_waiting_case_are_read_once_and_a_stop_leaves_the_case_unread(client, make_case, monkeypatch):
    cid = make_case("identity worker")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    assert len(_read(cid)[0]) == 1
    reads, started, go = [], threading.Event(), threading.Event()
    refresh = account_identity.refresh

    def slow(case_id, *compared):
        reads.append(case_id)
        started.set()
        assert go.wait(60)
        account_identity._step()
        return refresh(case_id, *compared)
    monkeypatch.setattr(account_identity, "refresh", slow)
    with db.transaction():
        for _ in range(3):
            account_identity.read_later(cid)
    assert started.wait(60)
    # Asked to stop while it reads: the case ends at its next step, unread.
    stopper = threading.Thread(target=account_identity.stop, args=(60,))
    stopper.start()
    while not account_identity._cancel.is_set():
        pass
    go.set()
    stopper.join(60)
    assert reads == [cid] and account_identity.wait_idle(0)
    # Nothing it names was touched: the identities stand on, the case waits to be checked.
    assert account_identity.unread(cid) == "pending"
    assert db.q_raw("select 1 from standing_ledger_identities where case_id=?", [cid])
    assert len(_read(cid)[0]) == 1 and reads == [cid, cid]


@pytest.mark.parametrize("how", ["stored", "raised"])
def test_a_stop_that_times_out_leaves_the_database_alone_and_the_case_not_failed(client, make_case, monkeypatch, how):
    """The application closes the database after waiting ten seconds for the worker (advisor
    2026-12-17). A worker past that wait touches the database no more, in particular not to take
    up what it stored or to record a failure: an error from a database closing under it is no failure."""
    cid = make_case(f"identity stop timeout {how}")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    assert len(_read(cid)[0]) == 1
    started, go, entered = threading.Event(), threading.Event(), []
    refresh, transaction, failed = account_identity.refresh, db.import_transaction, []

    def slow(case_id, *compared):
        # Stored whole before the stop, or failing as the database closes under it.
        stored = refresh(case_id, *compared) if how == "stored" else None
        started.set()
        assert go.wait(60)
        if how == "raised":
            raise RuntimeError("synthetic: the connection closed")
        return stored

    def counted(**kwargs):
        if account_identity._cancel.is_set() and threading.current_thread() is account_identity._worker:
            entered.append(1)
        return transaction(**kwargs)
    monkeypatch.setattr(account_identity, "refresh", slow)
    monkeypatch.setattr(db, "import_transaction", counted)
    monkeypatch.setattr(account_identity, "_failed", lambda case_id, error: failed.append(error))
    with db.transaction():
        db.x("delete from ledger_identity_state where case_id=?", [cid])
        account_identity.read_later(cid)
    assert started.wait(60)
    worker = account_identity._worker
    assert account_identity.stop(0.05) is False
    go.set()
    worker.join(60)
    assert not worker.is_alive() and entered == [] and failed == []
    monkeypatch.setattr(account_identity, "refresh", refresh)
    monkeypatch.setattr(db, "import_transaction", transaction)
    assert account_identity.unread(cid) == "pending"
    assert len(_read(cid)[0]) == 1


def test_a_worker_that_outlives_close_finds_the_database_closed_not_reopened(client, make_case, monkeypatch):
    """Advisor 2026-12-17: a worker past its check for a stop may wait for the writers' lock while the
    database closes. Once it closed, the worker neither opens it again nor marks the case failed."""
    cid = make_case("identity closed")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    assert len(_read(cid)[0]) == 1
    reached, go, failed = threading.Event(), threading.Event(), []
    headroom = db.memory_headroom

    def held(*args, **kwargs):
        if threading.current_thread() is account_identity._worker:
            reached.set()
            assert go.wait(60)
        return headroom(*args, **kwargs)
    monkeypatch.setattr(db, "memory_headroom", held)
    monkeypatch.setattr(account_identity, "_failed", lambda case_id, error: failed.append(error))
    with db.transaction():
        db.x("delete from ledger_identity_state where case_id=?", [cid])
        account_identity.read_later(cid)
    assert reached.wait(60)
    worker = account_identity._worker
    db.close(0.05)
    go.set()
    worker.join(60)
    assert not worker.is_alive() and db._con is None and failed == []
    monkeypatch.setattr(db, "memory_headroom", headroom)
    db._closed = False
    assert account_identity.unread(cid) == "pending"
    assert len(_read(cid)[0]) == 1




def test_a_write_between_the_comparison_and_its_store_has_the_case_read_again(client, make_case, monkeypatch):
    """The comparison reads the case a statement at a time, with writers going between: where one
    wrote the case (its analysis revision moved), what was compared is dropped and the case is read
    again, never stored over the write."""
    from app import analysis_snapshot
    cid = make_case("identity written between")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    assert account_identity.wait_idle(60)
    compared, stored, calls = account_identity._compared, account_identity.refresh, []

    def written_between(case_id):
        result = compared(case_id)
        if not calls:
            analysis_snapshot.invalidate(case_id)  # a writer that came between two statements
        calls.append("compared")
        return result

    def storing(case_id, result=None):
        calls.append("stored")
        return stored(case_id, result)
    monkeypatch.setattr(account_identity, "_compared", written_between)
    monkeypatch.setattr(account_identity, "refresh", storing)
    with db.transaction():
        db.x("delete from ledger_identity_state where case_id=?", [cid])
        account_identity.read_later(cid)
    assert account_identity.wait_idle(60)
    assert calls == ["compared", "compared", "stored"]
    assert account_identity.unread(cid) is None and len(_read(cid)[0]) == 1

SLOW = "select count(*) n from range(100000000000) t(i) where i % 7 = 3"


def test_a_stop_ends_the_statement_the_worker_runs(client, make_case, monkeypatch):
    """One statement of a large case can run for minutes (an exit measured 12.9 seconds, the host
    kills at 12): a stop ends the statement the worker runs under the writers' lock. It rolls back and
    the case stays unread, not failed."""
    import time
    cid = make_case("identity stop statement")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    started, failed = threading.Event(), []

    def slow(case_id, *compared):
        started.set()
        db.q_raw(SLOW)
    monkeypatch.setattr(account_identity, "refresh", slow)
    monkeypatch.setattr(account_identity, "_failed", lambda case_id, error: failed.append(error))
    with db.transaction():
        db.x("delete from ledger_identity_state where case_id=?", [cid])
        account_identity.read_later(cid)
    assert started.wait(60)
    time.sleep(0.2)
    begun = time.monotonic()
    assert account_identity.stop(10) is True
    assert time.monotonic() - begun < 3 and failed == []
    assert account_identity.unread(cid) == "pending"


def test_closing_waits_for_another_writer_and_never_ends_its_statement(database):
    """An import whose statement is ended reports a failure, and only one that left no report is redone at
    the next start (test_import_auto_resume): closing waits for the write, whatever the wait for the worker."""
    started, wrote = threading.Event(), []

    def write():
        with db.transaction():
            started.set()
            db.q_raw("select sum(i%7) n from range(1500000000) t(i)")
            wrote.append(db._closed)
    writer = threading.Thread(target=write)
    writer.start()
    assert started.wait(10)
    db.close(0.05)
    writer.join(30)
    assert wrote == [False] and db._con is None
    db._closed = False


def test_a_stop_ends_no_statement_of_a_writer_that_took_the_lock(database):
    """The lock may pass from the worker to an import between a look at its holder and the interrupt."""
    ended = []
    connection = type("Connection", (), {"interrupt": lambda self: ended.append(True)})()
    with db._lock:
        held, db._con = db._con, connection
        try:
            db.interrupt(threading.get_ident() + 1)
            assert ended == []
            db.interrupt(threading.get_ident())
            assert ended == [True]
        finally:
            db._con = held


def test_the_worker_is_not_awaited_within_a_transaction():
    with db.transaction(), pytest.raises(RuntimeError):
        account_identity.wait_idle(0)
    with db.transaction(), pytest.raises(RuntimeError):
        account_identity.stop(0)


def test_a_case_written_before_the_policy_is_read_after_start(client, make_case):
    cid = make_case("identity ensure")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    before = _read(cid)
    with db.transaction():
        for table in ("ledger_identities", "ledger_identity_pairs", "ledger_leg_folds", "ledger_identity_state"):
            db.x(f"delete from {table} where case_id=?", [cid])
    assert _read(cid) == before and len(before[0]) == 1


def test_equal_debit_serials_lower_no_bar(client, make_case):
    """Review of 2026-12-24: twelve rows alike under equal serials were joined, and with them two accounts one
    batch pays and sweeps. A batch number stands on each account it moves, so twelve rows stay open."""
    cid = make_case("identity issued")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy(12)))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy(12)))
    joined, held, legs = _read(cid)
    assert joined == {} and set(held.values()) == {"copy_short_rows"} and legs["records"] == 0


@pytest.mark.parametrize("how", ["debits_differ", "no_serials", "row_numbers", "row_numbers_with_gaps"])
def test_two_ledgers_paid_alike_are_not_joined(client, make_case, how):
    """Counterexamples of the ruling: one payer credits two accounts alike, row for row. Their
    debits carry serials of their own; or the tables have no serial column; or the serial column
    counts the rows."""
    cid = make_case(f"identity alike {how}")
    rows = _busy(12)
    if how.startswith("row_numbers"):
        step = 3 if how.endswith("gaps") else 1
        rows = [(*row[:5], str(step * number + 1)) for number, row in enumerate(rows)]
    theirs = [(*row[:5], "SYN-M-" + row[5]) if row[2] == "借" else row
              for row in rows] if how == "debits_differ" else rows
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, rows, serial=how != "no_serials"))
    register(client, cid, _book("card.csv", "本方卡号", CARD, theirs, serial=how != "no_serials"))
    joined, held, _ = _read(cid)
    assert joined == {} and len(held) == 1


def test_a_round_trip_repeated_at_one_instant_is_two_postings_not_one_printed_twice(client, make_case):
    """One table states in, out, in, out of one amount at one instant, each with its own counterparty.
    Other records of the instant may run between the two alike: the instant shows no order, so nothing
    shows one posting printed twice. They are held, each counted as written (test_balance_chain_review
    mid4)."""
    cid = make_case("identity round trip")
    stamp = START
    rows = [(stamp, counter, side, Decimal(100), Decimal(balance), None)
            for counter, side, balance in ((PAYER, "贷", 100), (THIRD, "借", 0),
                                           (COUNTERS[1], "贷", 100), (COUNTERS[2], "借", 0))]
    register(client, cid, _book("trip.csv", "本方账号", ACCOUNT, rows, serial=False))
    assert _read(cid)[2] == {"records": 4, "legs": 2, "held": 4}
    assert not db.q_raw("select 1 from same_side_folds where case_id=? and flow_id<>kept_id", [cid])


def _instant(client, cid, before, at, after):
    """One table of rows ``(counterparty, side, amount, balance)`` at three instants an hour apart."""
    rows = [(START + timedelta(hours=hour), counter, side, Decimal(amount), Decimal(balance), None)
            for hour, part in enumerate((before, at, after)) for counter, side, amount, balance in part]
    register(client, cid, _book("instant.csv", "本方账号", ACCOUNT, rows, serial=False))
    return _read(cid)[2]


@pytest.mark.parametrize("name,before,at,after,expected", [
    # Two in, one out between them: the instant takes 1000 to 1100 only with both ins counted.
    ("two ins one out", [(PAYER, "贷", 1000, 1000)],
     [(COUNTERS[1], "贷", 100, 1100), (THIRD, "借", 100, 1000), (COUNTERS[2], "贷", 100, 1100)],
     [(COUNTERS[3], "借", 10, 1090)], {"records": 2, "legs": 1, "held": 2}),
    # One in printed twice, once without its counterparty, and an unrelated payment: not certain to be one.
    ("printed twice beside another", [(PAYER, "贷", 1000, 1000)],
     [(COUNTERS[1], "贷", 100, 1100), ("", "贷", 100, 1100), (THIRD, "借", 30, 1070)],
     [(COUNTERS[3], "借", 10, 1060)], {"records": 2, "legs": 1, "held": 2}),
    # The same with two complete counterparties: two payments, whatever the balances say (2026-12-26).
    ("two counterparties beside another", [(PAYER, "贷", 1000, 1000)],
     [(COUNTERS[1], "贷", 100, 1100), (COUNTERS[2], "贷", 100, 1100), (THIRD, "借", 30, 1070)],
     [(COUNTERS[3], "借", 10, 1060)], {"records": 2, "legs": 1, "held": 2}),
    # The instant before leaves no one balance: nothing to account for the instant from.
    ("no one balance before", [(PAYER, "贷", 500, 1000), (COUNTERS[4], "借", 500, 500)],
     [(COUNTERS[1], "贷", 100, 1100), (COUNTERS[2], "贷", 100, 1100), (THIRD, "借", 30, 1070)],
     [(COUNTERS[3], "借", 10, 1060)], {"records": 2, "legs": 1, "held": 2}),
])
def test_an_instant_is_accounted_for_whole_before_a_leg_stated_twice_counts_once(client, make_case, name, before,
                                                                                 at, after, expected):
    """Records alike at an instant that holds others count once only where the balance the ledger
    reaches the instant with and the one it leaves with allow no other count."""
    cid = make_case(f"identity instant {name}")
    assert _instant(client, cid, before, at, after) == expected
