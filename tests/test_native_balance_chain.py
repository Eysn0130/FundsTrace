"""Independent Python chains versus both Rust ledger readers."""
from datetime import datetime, timedelta
from decimal import Decimal
from random import Random

import pytest

from app import balance_chain as ledger, native
from test_balance_chain import LEDGER, imported, statement

pytestmark = pytest.mark.skipif(native.core is None, reason="build the native source and interval readers")
EPOCH = datetime(1970, 1, 1)
DAY = 86_400_000_000


def _native(rows):
    book = native.core.PhysicalBook()
    for start in range(0, len(rows), 73):
        book.extend(rows[start:start + 73])
    book.seal()
    found = {}
    for key, broken, placement in book.select([r[1] for r in rows if r[1] is not None]):
        if placement is None:
            found[key] = (broken, None)
        else:
            scope, forward, number, rank, timeline = placement
            points = book.timeline(timeline) if timeline is not None else []
            found[key] = (broken, (scope, "forward" if forward else "reverse", number, rank, points))
    return found


def _reference(rows):
    result = {}

    def placed():
        for index, (group, _, balance, change, both, wall, utc) in enumerate(rows):
            t = utc if utc is not None else wall
            clock = None if t is None else ledger.clock(EPOCH + timedelta(microseconds=t), utc is not None)
            moves = () if change is None else ((change, -change) if both else (change,))
            yield group, index, ledger.Entry(Decimal(balance) if balance is not None else None, moves, clock)

    for scope, stream in ledger.streams(placed()).items():
        chain = ledger.analyse(item for _, item in stream)
        points = {}
        for i, (position, _) in enumerate(stream):
            if position is None:
                continue
            _, key, _, _, _, wall, utc = rows[position]
            if wall is not None and key is not None and chain.segment[i] is not None:
                last = wall + DAY - 1 if utc is None and wall % DAY == 0 else wall
                points.setdefault(chain.segment[i], []).append((wall, last, key))
        for i, (position, _) in enumerate(stream):
            if position is None or (key := rows[position][1]) is None:
                continue
            number = chain.segment[i]
            result[key] = (i in chain.breaks, None if number is None else
                           (scope, chain.order[i], number, chain.rank[i], sorted(points.get(number, ()))))
    return result


@pytest.mark.parametrize("seed", [121, 4039, 83, 1405, 77, 9])
def test_physical_streams_order_and_every_statement_span(seed):
    rng = Random(seed)
    rows, balances = [], [0] * 5
    for i in range(2203):
        group = rng.randrange(5)
        amount = rng.choice([-32, 1, 1, 1, 0, 100, 21, -2, -1, -1])
        balances[group] += amount
        value = rng.randrange(23)
        at = i * 1000 - DAY
        if value < 5:
            at = rng.choice([0, -DAY, None, at + 2 * DAY, -1])
        if value == 7:
            rows.append((None, None, None, None, False, None, None))
        rows.append((group, None if value in (2, 3) else 2**53 + i + 1,
                     None if value == 5 else balances[group], None if value == 11 else amount,
                     rng.random() < .31, at, at if value in (0, 19) else None))
    for order in [rows, rows[::-1]]:
        expected = _reference(order)
        assert len(expected) >= 1600
        assert _native(order) == expected


@pytest.mark.parametrize("heading,reverse", [("余额", False), ("账户余额", True), ("可用余额", False)])
def test_source_member_projection_including_partial_queries(client, make_case, database, monkeypatch, heading, reverse):
    case = make_case("SYN member chain")
    _, flows = imported(client, case, statement(LEDGER[::-1] if reverse else LEDGER, heading))
    ids = sorted(int(row["id"]) for row in flows.values())
    assert len(ids) == 5
    for chosen in (ids[::2], ids[-1:], ids):
        with monkeypatch.context() as legacy:
            legacy.setattr(native, "core", None)
            expected = ledger._ledger_segments(case, chosen), ledger.ledger_evidence(case, chosen)
        assert (ledger._ledger_segments(case, chosen), ledger.ledger_evidence(case, chosen)) == expected
    with database.transaction():
        database.x("update flows set balance=balance+0.01 where id=? and case_id=?", [ids[1], case])
        with monkeypatch.context() as legacy:
            legacy.setattr(native, "core", None)
            expected = ledger._ledger_segments(case, ids)
        assert ledger._ledger_segments(case, ids) == expected


@pytest.mark.parametrize("seed", [4, 18, 233, 703, 1427])
def test_windows_match_the_full_movement_index_including_adjacent_clocks(database, make_case, seed, monkeypatch):
    case, foreign = make_case("SYN spans"), make_case("SYN unrelated")
    rng = Random(seed)
    start = datetime(2025, 1, 1)
    rows, questions = [], []
    for group in range(12):
        account, currency = f"main-{group}", rng.choice(["USD", "CNY"])
        origin = group % 2 == 1
        balance, at = 1500, start
        times = []
        for i in range(26):
            at += timedelta(seconds=rng.choice([0, 1, 1, 5, 13, 60, 803]))
            times.append(at)
            amount = rng.choice([1, 5, -3, 4, -10])
            balance += amount
            peer = "SYN-other"
            ends = (peer, account) if amount > 0 else (account, peer)
            wall = at + timedelta(hours=4) if origin else at
            rows.append((case, account, *ends, abs(amount), balance, wall, at if origin else None, currency))
        if group % 3 == 0:
            rows.append((case, peer, peer, account, 211, 1000, times[12], None, currency))
        if group % 7 == 0:
            rows.append((case, account, peer, account, 200, None, times[4], None, None))
        rows.append((foreign, account, account, peer, 483, None, times[4], None, currency))
        for _ in range(45):
            first, last = sorted(rng.sample(times, 2))
            questions.append((account, currency, first, last))
    database.executemany("""insert into flows(case_id,self_account,payer_account,payee_account,amount,
        balance,trade_time,trade_time_utc,currency) values(?,?,?,?,?,?,?,?,?)""", rows)
    targets = set(q[:2] for q in questions)
    original = ledger._movement_index(case, targets, account_claims={})
    expected = ledger.closed_by_time(case, questions, index=original)
    assert any(expected) and not all(expected)
    assert ledger.closed_by_time(case, questions, account_claims={}) == expected
    from app import mirror_candidates, mirror_pairs
    monkeypatch.setattr(mirror_candidates, "_eligible", lambda case: True)
    # Claim covering a real pair changes the spelling at comparison, but
    # cannot change the payer that appears in the underlying movement.
    with database.transaction():
        roster = mirror_candidates.Roster(case, {("main-3", "SYN-other"): ("main-3", "SYN-claimed")})
        roster.selection
        held = roster.retained(case)
        assert held is not None and roster.retained(foreign) is None
        assert ledger.closed_by_time(case, questions, account_claims={}, ledger=held) == expected
        # The same retained pass can project a second, smaller scope.
        short = [span for span in questions if span[0] == "main-3"]
        assert ledger.closed_by_time(case, short, account_claims={}, ledger=held) == ledger.closed_by_time(
            case, short, account_claims={})
        names = ["main-3", "main-10", "SYN-other", "SYN-unseen"]
        assert mirror_candidates.coverage(held, names) == mirror_pairs._coverage(case, names)
        by_id = {row["id"]: row for row in database.q_raw("""select id, self_account, payer_account,
              payee_account, amount, currency, balance, trade_time, trade_time_utc,
              case when trade_time_utc is null then 'unqualified' else 'utc' end basis
              from effective_flows where case_id=? and self_account in (select unnest(?::varchar[]))""", [case, names])}
        monkeypatch.setattr(mirror_candidates, "_PAGE", 9)
        found = list(mirror_candidates.movements(held, names))
        assert {item["id"]: item for item in found} == by_id
        ordered = [item["trade_time_utc"] or item["trade_time"] for item in found]
        assert ordered == sorted(ordered)
    assert roster.retained(case) is None
    with database.transaction():
        assert roster.retained(case) is None


def test_physical_book_reuse_is_bounded_to_one_revision_case_and_read(database, make_case, monkeypatch):
    from app import member_chain
    first, other = make_case("SYN one book"), make_case("SYN separate")
    calls = []

    def compute():
        calls.append(1)
        entry = member_chain._Member()
        entry.book.seal()
        entry.streams = ()
        return entry

    # Force the process-wide cache to miss. Only the current immutable
    # operation may reuse the first book, and never across two revisions.
    monkeypatch.setattr(ledger, "_cached", lambda case, rev, part, create: create())
    with member_chain.one_read(first, 2**30):
        original = member_chain._sealed(first, "a", "source", "book", compute)
        assert original is member_chain._sealed(first, "a", "source", "book", compute)
        assert original is not member_chain._sealed(first, "b", "source", "book", compute)
        assert original is not member_chain._sealed(other, "a", "source", "book", compute)
    assert len(calls) == 3 and member_chain._BOOKS.get() is None
    with member_chain.one_read(first, 100):
        member_chain._sealed(first, "a", "source", "book", compute)
        member_chain._sealed(first, "a", "source", "book", compute)
    assert len(calls) == 5


def test_aggregate_physical_buffers_obey_the_byte_limit_and_release_when_closed(database, make_case, monkeypatch):
    from app import member_chain, trace_navigation
    case = make_case("SYN bytes and cache ownership")
    def sealed():
        book = member_chain._Member()
        book.book.seal()
        book.streams = ()
        return book
    one = sealed()
    first, second = ("native", "SYN-source", "a"), ("native", "SYN-source", "b")
    monkeypatch.setattr(ledger, "_MEMBER_BYTES", one.retained_bytes)
    with database.read_lock():
        ledger.release(database._con)
        assert ledger._cached(case, "version", first, lambda: one) is one
        other = ledger._cached(case, "version", second, sealed)
        assert ledger._cached(case, "version", second, sealed) is other
        assert ledger._cached(case, "version", first, sealed) is not one
        auto = {}
        assert trace_navigation.remembered(auto, "members", first, lambda: one, limit=32) is one
        trace_navigation.remembered(auto, "members", second, sealed, limit=32)
        assert list(auto["members"]) == [second]
        ledger.release(database._con)
        assert not any(value[0] is database._con for value in ledger._CACHE.values())


def test_ordinary_physical_pages_match_the_row_reader_and_decline_whole_mixed_pages():
    from app import member_chain
    page, grouped = [], {}
    fast, slow = member_chain._Member(), member_chain._Member()
    ids = [2**53 + 1 + i for i in range(9013)]
    for i, fid in enumerate(ids):
        owner = None if i == 41 else "SYN-甲" if i % 3 else "SYN-乙"
        unit = None if i == 77 else "USD" if i % 3 else "CNY"
        n = grouped[owner, unit] = grouped.get((owner, unit), 0) + 1
        entry = ("SYN", "duplicate" if i % 7 == 2 else "imported", fid, owner, unit,
                 None if i == 405 else -1, None if i == 628 else 13,
                 None if i == 68 else 999999999999999999 - 13 * n,
                 None if i == 99 else i * 123, i * 123 if i % 4 == 0 else None, *([None] * 6))
        page.append(entry)
    for column, value in ((0, "OTHER"), (1, "unresolved"), (1, "cancelled"), (2, None),
                          (10, "{}"), (11, "liability"), (12, "pair"), (13, "123"), (14, "1"), (15, "1")):
        tail = list(page[-1])
        tail[column] = value
        assert not fast.book.postings([page[0], tuple(tail)], "SYN", lambda *_: pytest.fail("partial dispatch"))
    assert not fast.streams
    for offset in (0, 8192):
        part = page[offset:offset + 8192]
        assert fast.book.postings(part, "SYN", lambda account, unit: fast._group((ledger.account_key(account), unit)))
        slow.book.extend([slow.entry(row, ledger.account_key) for row in part])
    for member in (fast, slow):
        member.book.seal()
        member.streams = tuple(member.streams)
    assert fast.streams == slow.streams
    assert fast.select("SYN-data", "SYN", ids, True) == slow.select("SYN-data", "SYN", ids, True)
    with pytest.raises(ValueError):
        fast.book.postings(page, "SYN", lambda *_: 0)


def test_tied_journal_dispatches_ordinary_member_read(database, make_case, monkeypatch):
    from app import member_chain
    from benchmarks.large_ledger import with_supports
    cid = make_case("SYN physical postings")
    with database.import_transaction(single_thread=True) as con:
        with_supports(con, cid, 226, tied=True)
    ids = [row["id"] for row in database.q_raw("select id from flows where case_id=? order by id", [cid])]
    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        expected = ledger.ledger_evidence(cid, ids)
    monkeypatch.setattr(member_chain._Member, "entry", lambda *_: pytest.fail("row-by-row reading"))
    assert len(expected) == len(ids)
    assert ledger.ledger_evidence(cid, ids) == expected
