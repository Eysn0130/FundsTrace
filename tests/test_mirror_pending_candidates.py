"""The records two own ledgers may hold of one transfer (mirror_pairs._pending_candidates), fixed.

The reading was rewritten to read narrow first and the chosen records whole
last (RR, 2026-12-11): its rows, their columns in order, their types and the
order by trade_time and id must stay what the one-query reading gave.
Every row is synthetic (SYN-).
"""
from decimal import Decimal
from unittest.mock import Mock

from app import db, mirror_pairs
from test_cross_source_support import register

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额"

COLUMNS = ["id", "payer_account", "payee_account", "self_account", "amount", "currency", "trade_time", "trade_time_utc",
           "summary", "trade_no", "payer_name", "payee_name", "raw_payer_account", "raw_payee_account",
           "raw_self_account", "payer_card", "payee_card", "self_card", "self_source_card", "payer_display_account",
           "payee_display_account", "self_display_account", "basis", "event_conflict", "link_payer", "link_payee",
           "ambiguous_partners", "ambiguous", "unnamed_partners", "carded", "reversal"]


def _ledger(name, rows):
    return name, (HEAD + "\n" + "\n".join(rows) + "\n").encode()


def test_the_candidates_of_two_own_ledgers_are_read_as_before(client, make_case):
    cid = make_case("Synthetic pending candidates")
    # A pays B twice; B books both. A pays C's card, naming C's own name: the
    # record waits under C's key (F34). A pays an outsider: no candidate.
    register(client, cid, _ledger("SYN-A.csv", [
        "2026-03-02 10:00:00,SYN-A-0001,SYN甲,SYN-B-0002,SYN乙,借,100.00",
        "2026-03-03 11:00:00,SYN-A-0001,SYN甲,SYN-B-0002,SYN乙,借,100.00",
        "2026-03-04 12:00:00,SYN-A-0001,SYN甲,SYN-CARD-9,SYN丙,借,30.00",
        "2026-03-05 13:00:00,SYN-A-0001,SYN甲,SYN-OUT-7,SYN外,借,5.00"]))
    register(client, cid, _ledger("SYN-B.csv", [
        "2026-03-02 10:00:30,SYN-B-0002,SYN乙,SYN-A-0001,SYN甲,贷,100.00",
        "2026-03-07 11:00:00,SYN-B-0002,SYN乙,SYN-A-0001,SYN甲,贷,100.00"]))
    register(client, cid, _ledger("SYN-C.csv", [
        "2026-03-04 12:00:10,SYN-C-0003,SYN丙,SYN-A-0001,SYN甲,贷,30.00"]))
    with db.transaction():
        rows = mirror_pairs._pending_candidates(int(cid), set())
    assert [list(row) for row in rows] == [COLUMNS] * len(rows)
    found = [(row["raw_self_account"], row["raw_payer_account"], row["raw_payee_account"], row["amount"],
              str(row["trade_time"]), row["basis"], row["event_conflict"], row["link_payer"], row["link_payee"],
              row["ambiguous_partners"], row["ambiguous"], row["reversal"]) for row in rows]
    assert found == [
        ("SYN-A-0001", "SYN-A-0001", "SYN-B-0002", Decimal("100.00"), "2026-03-02 10:00:00", "unqualified", False, None, None, None, False, False),
        ("SYN-B-0002", "SYN-A-0001", "SYN-B-0002", Decimal("100.00"), "2026-03-02 10:00:30", "unqualified", False, None, None, None, False, False),
        ("SYN-A-0001", "SYN-A-0001", "SYN-B-0002", Decimal("100.00"), "2026-03-03 11:00:00", "unqualified", False, None, None, None, False, False),
        ("SYN-A-0001", "SYN-A-0001", "SYN-CARD-9", Decimal("30.00"), "2026-03-04 12:00:00", "unqualified", False, None, "SYN-C-0003", None, False, False),
        ("SYN-C-0003", "SYN-A-0001", "SYN-C-0003", Decimal("30.00"), "2026-03-04 12:00:10", "unqualified", False, None, None, None, False, False),
        ("SYN-B-0002", "SYN-A-0001", "SYN-B-0002", Decimal("100.00"), "2026-03-07 11:00:00", "unqualified", False, None, None, None, False, False),
    ]
    # Ordered by time, then id; a record already used is left out.
    assert [row["trade_time"] for row in rows] == sorted(row["trade_time"] for row in rows)
    with db.transaction():
        assert [row["id"] for row in mirror_pairs._pending_candidates(int(cid), {rows[0]["id"]})] == [
            row["id"] for row in rows[1:]]


def test_a_name_links_a_record_only_to_the_one_account_that_bears_it(client, make_case):
    """A pays two cards, one bearing the name of two own accounts and one no name: neither has a receipt to be linked to."""
    cid = make_case("Synthetic candidates by name")
    register(client, cid, _ledger("SYN-A.csv", [
        "2026-03-04 12:00:00,SYN-A-0001,SYN甲,SYN-CARD-9,SYN丙,借,30.00",
        "2026-03-05 12:00:00,SYN-A-0001,SYN甲,SYN-CARD-8,,借,40.00",
        "2026-03-06 12:00:00,SYN-A-0001,SYN甲,SYN-A-0001,SYN甲,借,30.00"]))
    for own, name, amount in (("SYN-C-0003", "SYN丙", "30.00"), ("SYN-D-0004", " SYN丙 ", "30.00"), ("SYN-E-0005", "", "40.00")):
        register(client, cid, _ledger(own + ".csv", [f"2026-03-04 12:00:10,{own},{name},SYN-A-0001,SYN甲,贷,{amount}"]))
    with db.transaction():
        assert mirror_pairs._pending_candidates(int(cid), set()) == []


def test_crossing_proofs_reopen_both_pairs_without_rereading_the_books(client, make_case, monkeypatch):
    from test_mirror_second_review import A, B, Z, book, row, state

    cid = make_case("SYN two windows, one ledger read")
    # The 102 receipt is within 120 seconds of its payment. The 101 receipt
    # comes later for an earlier payment. Both ledgers balance, but the
    # crossing proofs put all four records back into one question.
    rows = [row("2041-03-01 09:00:00", A, Z, "借", 1, 1000),
            row("2041-03-02 10:00:00.100", A, B, "借", 43, 957, "SYN-101"),
            row("2041-03-02 10:00:40.200", A, B, "借", 43, 914, "SYN-102"),
            row("2041-03-03 09:00:00", A, Z, "贷", 1, 915),
            row("2041-03-01 09:00:00", B, Z, "贷", 1, 500),
            row("2041-03-02 10:02:01", B, A, "贷", 43, 543, "SYN-102"),
            row("2041-03-02 10:02:41", B, A, "贷", 43, 586, "SYN-101"),
            row("2041-03-03 09:00:00", B, Z, "贷", 1, 587)]
    with monkeypatch.context() as observed:
        for name in ("_pending", "_pending_candidates", "_coverage", "_reversals"):
            observed.setattr(mirror_pairs, name, Mock(wraps=getattr(mirror_pairs, name)))
        register(client, cid, book("SYN-crossing.csv", rows))
        assert [len(call.args[1]) for call in mirror_pairs._pending.call_args_list] == [2, 0]
        assert (mirror_pairs._pending_candidates.call_count, mirror_pairs._coverage.call_count,
                mirror_pairs._reversals.call_count) == (1, 1, 1)
    assert state(client, cid) == (8, "176.00", 1)


def test_a_case_of_a_hundred_thousand_records_is_read_within_a_small_memory(client, make_case):
    """As an answer of the user has it read, joins in whatever order the engine picks: once every ledger row beside every other."""
    cid, count, books = int(make_case("SYN many")), 103_000, 40
    db.x(f"""insert into flows(id,case_id,trade_no,trade_time,payer_name,payer_account,payee_name,payee_account,amount,currency,self_account,self_name)
        select n,{cid},'S'||n,timestamp '2041-01-01'+to_seconds((n*104729)%60000000),if(paying,own_name,'N'||(n%60)),if(paying,own,other),
            if(paying,'N'||(n%60),own_name),if(paying,other,own),((hash(n)%200)+1)::decimal(18,2),'CNY',own,own_name
        from (select n,(6217000000000000000+n%{books})::varchar own,'N'||(n%20) own_name,hash(n*3)%2=0 paying,
            case n%3 when 0 then (6217000000000000000+(n//7)%{books})::varchar when 1 then '' else (6228480000000000000+(n*37)%3000)::varchar end other
            from range(1,{count}) t(n))""")
    db.x(f"""insert into mirror_card_doubts select {cid},id,id+1,(6217000000000000000+(id*13)%{books})::varchar,id%4=0
        from flows where case_id={cid} and id%50=1""")
    limit = db.q_raw("select current_setting('memory_limit') m")[0]["m"]
    db.x("set memory_limit='600MB'")
    try:
        with db.transaction():
            assert mirror_pairs._pending_candidates(cid, set())
    finally:
        db.x(f"set memory_limit='{limit}'")
