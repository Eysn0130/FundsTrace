"""Compare every selected input of the Rust two-ledger scan with the
independent grouping queries. Names can only create pending comparisons.
"""
from random import Random

import pytest

from app import mirror_candidates, mirror_pairs as pairs, native

pytestmark = pytest.mark.skipif(native.core is None, reason="build the Rust mirror roster for differential tests")


def _equal(cid, database, books, used=()):
    groups = pairs._Classes(cid)
    groups.books = books
    groups.reversals = ({7}, {4})
    with database.transaction():
        expected_world = pairs._two_ledger_rows(cid, books, cross_basis=True)
        expected_rules = pairs._two_ledger_rows(cid, books, cross_basis=False)
        expected_pending = pairs._pending_candidates(cid, set(used), groups)
        expected_reuse = pairs.reused_numbers(cid, books)
        scope = groups.books = mirror_candidates.Roster(cid, books)
        assert pairs._two_ledger_rows(cid, scope, cross_basis=True) == expected_world
        assert pairs._two_ledger_rows(cid, scope, cross_basis=False) == expected_rules
        assert pairs._pending_candidates(cid, set(used), groups) == expected_pending
        assert pairs.reused_numbers(cid, scope) == expected_reuse
        return scope


def _insert(database, rows):
    database.executemany("""insert into flows(case_id,id,payer_account,payee_account,self_account,
        payer_name,payee_name,self_name,amount,balance,currency,trade_time,trade_time_utc,trade_no)
        values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)


@pytest.mark.parametrize("seed", [3, 18, 61, 527, 1319])
def test_competition_all_roles_including_unknown_utc_and_partial_sources(database, make_case, monkeypatch, seed):
    cid, foreign = make_case("SYN complete mirror domain"), make_case("SYN foreign")
    rng = Random(seed)
    ids = ["A", "B", "C", "D", "B-2", "B**", "777", "SYN-A", "SYN-0", "", None]
    labels = ["同名", "另一个", "合成甲", "合成乙", "商户", " 空 ", " ", None]
    unit = ["USD", "CNY", "CNY", "ABC", "EUR", None, ""]
    cents = ["5.40", "5.40", "13.45", "0.00", None, "-10.00", "9999999999999999.99"]
    wall = ["2044-02-29 00:00:00", "2044-03-01 11:21:20.023456", None]
    rows, conflicts, partials = [], [], []
    for i in range(515):
        p, q = rng.sample(ids, 2)
        own = rng.choice([p, p, q, q, rng.choice(ids)])
        value, payer, payee = rng.choice(cents), rng.choice(labels), rng.choice(labels)
        flow = 9007199254740995 + i
        current = cid if i != 142 else foreign
        rows.append((current, flow, p, q, own, payer, payee, rng.choice(labels),
                     value, rng.choice(cents), rng.choice(unit), rng.choice(wall), rng.choice(wall),
                     rng.choice(["000000042", "000000003", "", " SYN-TEST ", None])))
        if i % 7 == 3:
            state = rng.choice(["conflict", "confirmed", "unknown"])
            conflicts.append((current, flow, state, rng.choice(["conflicting_event_facts", "SYN-other"])))
        if "B**" in (p, q):
            for other in rng.sample(["A", "B", "C", "B**"], rng.randrange(1, 4)):
                partials.append((current, flow, "B**", other))
    with database.transaction():
        _insert(database, rows)
        database.executemany("insert into event_members(case_id,flow_id,status,reason) values(?,?,?,?)", conflicts)
        database.executemany("insert into account_partial_matches values (?,?,?,?)", partials)
        database.executemany("insert into account_spelling_matches values (?,?,?)", [(cid, "B-2", "B"), (cid, "B-2", "C")])
    monkeypatch.setattr(mirror_candidates, "_eligible", lambda case_id: True)
    monkeypatch.setattr(mirror_candidates, "_PAGE", 7)
    if seed in (18, 527):
        monkeypatch.setattr(mirror_candidates, "_MIN_LEDGER", 1)
    _equal(cid, database, {("C", "777"): ("C", "D"), ("SYN-A", "B"): ("A", "B")}, {rows[1][1]})


def test_a_name_is_only_a_link_and_two_masked_alternatives_both_remain(database, make_case, monkeypatch):
    monkeypatch.setattr(mirror_candidates, "_eligible", lambda case_id: True)
    cid = make_case("SYN ambiguity")
    now = "2042-01-01 11:11:11"
    rows = []
    for i, who, counter, name, amount in [
            (9, "A", "B**", "匿名", "65.01"), (10, "B", "B", "甲", "65.01"),
            (11, "B", "B", "甲", "65.01"), (12, "C", "C", "甲", "65.01"),
            (13, "A", "CARD", "乙", "78.02"), (14, "B", "B", "乙", "78.02")]:
        rows.append((cid, i, "A", counter, who, "合成", name, {"A": "合成", "B": "乙", "C": "丙"}[who],
                     amount, None, "CNY", now, None, "SYN-REFERENCE-1"))
    _insert(database, rows)
    database.executemany("insert into account_partial_matches values (?,?,?,?)",
                         [(cid, 9, "B**", "B"), (cid, 9, "B**", "C")])
    monkeypatch.setattr(mirror_candidates, "_MIN_LEDGER", 1)
    scope = _equal(cid, database, {})
    assert scope.may_meet()
    world, rules, pending, repeated = scope.selection
    assert not world and not rules
    assert set(repeated) == {9, 10, 11, 13, 14}
    linked = {key: (a, b, matches, ambiguous) for key, a, b, matches, ambiguous in pending}
    assert linked[9] == (None, None, None, True)
    assert all(linked[i][2] == [9] for i in (10, 11, 12))
    assert linked[13] == (None, "B", None, False)


@pytest.mark.parametrize("seed", [1319, 274, 888])
def test_repeated_serials_treat_missing_facts_and_supports_of_one_posting_exactly(database, make_case, seed):
    case = make_case("SYN competing serials")
    rng = Random(seed)
    stamps = [None, "1969-12-31 00:00:00", "1969-12-31 23:59:00", "1969-12-31 23:59:58",
              "1969-12-31 23:59:58.7", "1970-01-01 00:00:00"]
    rows, reps = [], {}
    for serial in range(104):
        number = rng.choice([f"SYN-{serial}", f"  000123{serial}  ", " N/A ", "000", "短", "X/Y", "ＡＢＣ９８０"])
        for i in range(rng.randrange(1, 14)):
            key = 2**53 + 300 + len(rows)
            peer = rng.choice(["BANK-A", "BANK-A", "BANK-B", "", None])
            p, q = ("A", peer) if i%4 else (peer, "A")
            rows.append((case, key, p, q, "A", "", "", "",
                         rng.choice([None, "100.01", "100.02", "0.00"]),
                         rng.choice([None, "5.05", "-1.00", "0.00"]), rng.choice(["CNY", None, "EUR"]),
                         rng.choice(stamps), rng.choice(stamps+[None]*12), number))
            reps[key] = serial * 10 + rng.choice([0, 1, 2])
    _insert(database, rows)
    roster = mirror_candidates.Roster(case, {})
    for rep in (lambda k: k, reps.get, lambda _: 17):
        assert pairs.reused_numbers(case, roster, rep) == pairs.reused_numbers(case, {}, rep)


def test_nested_roster_page_keeps_original_endpoints_and_owns_all_text():
    roster = native.core.MirrorRoster()
    number, cents = 2**53 + 13, 999999999999999999
    row = (number, "合成甲", "合成乙", "合成甲", "用户名", None, None, cents, "CNY", 1,
           "SYN-001", (77, None, cents, -cents))
    original = ("A", "B", "A", False, ("合成甲", "原始乙😀"))
    batch = [(row, original)]
    with pytest.raises((TypeError, ValueError)):
        roster.collect([*batch, (row, original[:-1])])
    roster.collect(batch)
    batch.clear()
    del row, original
    roster.complete()
    assert roster.locate(["合成甲"]) == 1
    assert roster.movements(0, 1) == [
        (number, "合成甲", "合成甲", "原始乙😀", cents, "CNY", -cents, 77, None)]


def test_only_an_empty_opposite_domain_can_avoid_the_full_roster(database, make_case, monkeypatch):
    cid, other = make_case("SYN opposite postings"), make_case("SYN another book")
    monkeypatch.setattr(mirror_candidates, "_MIN_LEDGER", 1)
    now = "2042-01-01 11:11:11"

    def entry(case, key, own, amount, unit="CNY", payer="A", payee="B"):
        return (case, key, payer, payee, own, "甲", "乙", "甲" if own == "A" else "乙",
                amount, None, unit, now, None, "SYN-REFERENCE-1")

    _insert(database, [entry(cid, 9, "A", "65.01"), entry(cid, 10, "B", "65.02"),
                       entry(cid, 11, "B", "65.01", "USD"), entry(other, 12, "B", "65.01")])
    with database.transaction():
        scope = mirror_candidates.Roster(cid, {})
        assert not scope.may_meet()
        assert scope.selection[:3] == ([], [], [])
        # Comparison-only aliases can change which side an own number names.
        _insert(database, [entry(cid, 13, "B", "65.01", payee="card")])
        assert not mirror_candidates.Roster(cid, {}).may_meet()
        assert mirror_candidates.Roster(cid, {("A", "card"): ("A", "B")}).may_meet()
        # A name or a partial counter number can link across distinct
        # endpoint keys, even when the exact reciprocal key never occurs.
        _insert(database, [entry(cid, 14, "A", "65.02", payee="masked")])
        assert mirror_candidates.Roster(cid, {}).may_meet()


def test_both_directions_need_two_resolved_owners_for_the_same_amount_and_unit(database, make_case, monkeypatch):
    monkeypatch.setattr(mirror_candidates, "_MIN_LEDGER", 1)
    case = make_case("SYN two directions on one book")
    now = "2042-01-01 11:11:11"
    rows = [(case, i, p, q, own, "甲", "甲", "甲", "65.01", None, unit, now, None, "SYN-REFERENCE-1")
            for i, p, q, own, unit in (
                (40, "A", "B", "A", "CNY"),
                (41, "B", "CARD", "CARD", "CNY"),
                (42, "A", "B", "B", "USD"))]
    _insert(database, rows)
    with database.transaction():
        assert mirror_candidates.Roster(case, {}).may_meet()
        database.x("insert into account_spellings values (?,'CARD','A')", [case])
        scope = _equal(case, database, {})
        assert scope.selection[:3] == ([], [], [])
        assert not scope.may_meet()
        # A distinct, late owner restores complete competition.
        _insert(database, [(case, 43, "A", "B", "B", "甲", "乙", "乙", "65.01", None,
                            "CNY", now, None, "SYN-REFERENCE-1")])
        fresh = _equal(case, database, {})
        assert fresh.may_meet() and set(fresh.selection[0]) == {40, 43}


def test_sparse_mirror_reads_owners_outside_the_pair_and_every_repeated_serial(database, make_case, monkeypatch):
    cid = make_case("SYN other amounts state actual owners")
    monkeypatch.setattr(mirror_candidates, "_MIN_LEDGER", 1)
    monkeypatch.setattr(mirror_candidates, "_eligible", lambda case_id: True)

    def row(i, p, q, own, amount, holder, other, serial=None):
        return (cid, i, p, q, own, "合成甲", other, holder, amount, None, "CNY",
                "2042-01-01 11:11:11", None, serial or f"SYN-{i}")

    _insert(database, [
        row(101, "A", "CARD", "A", "1.01", "合成甲", "合成乙"),
        row(102, "A", "B", "B", "1.01", "曾用名", "曾用名"),
        row(103, "B", "X", "B", "9.03", " 合成乙 ", "合成外"),
        row(104, "A", "C", "A", "2.02", "合成甲", "合成乙"),
        row(105, "A", "B", "B", "2.02", "曾用名", "曾用名"),
        row(106, "C", "X", "C", "9.06", "合成丙", "合成外"),
        row(107, "D", "X", "D", "9.07", "合成丁", "合成外", "SYN-D-100"),
        row(108, "D", "Y", "D", "9.08", "合成丁", "合成外", " SYN-D-100 "),
    ])
    with database.transaction():
        ids, holders = mirror_candidates._sparse({}, cid)
        # Only 103 supplies the name that links B. Only 106 makes C
        # an actual ledger, disallowing an apparent second link to B.
        assert ids == [101, 102, 104, 105, 107, 108]
        assert ("B", "合成乙") in holders and ("C", "合成丙") in holders
        sparse = _equal(cid, database, {})
        assert sparse.retained(cid) is None
        assert {x[0] for x in sparse.selection[2]} == {101, 102}
        assert sparse.repeated(lambda i: i) == {107, 108}
        assert not sparse.repeated(lambda i: 107 if i == 108 else i)
        with monkeypatch.context() as dense:
            dense.setattr(mirror_candidates, "_MAX_SPARSE", 1)
            assert mirror_candidates._sparse({}, cid) is None
            full = _equal(cid, database, {})
            assert full.retained(cid) is not None
            assert sorted(full.selection[2]) == sorted(sparse.selection[2])
            assert full.repeated(lambda i: i) == {107, 108}


def test_sparse_mirror_dispatch_reads_all_names_and_only_possible_postings(database, make_case, monkeypatch):
    from benchmarks.large_ledger import with_supports
    case = make_case("SYN one possible mirror among unrelated payments")
    big = 2**53 + 1
    original = native.core.MirrorRoster
    pages, names = [], []

    class Reader:
        def __init__(self):
            self.roster = original()

        def holders(self, rows):
            names.extend(rows)
            self.roster.holders(rows)

        def extend(self, rows):
            pages.extend(row[0] for row in rows)
            self.roster.extend(rows)

        def __getattr__(self, key):
            return getattr(self.roster, key)

    monkeypatch.setattr(native.core, "MirrorRoster", Reader)
    with database.import_transaction(single_thread=True) as con:
        with_supports(con, case, 32_768)
        _insert(database, [(case, big+i, "A", "B", owner, "甲", "乙", label, "65.01", None, "CNY",
                            "2042-01-01 11:11:11", None, f"SYN-REF-{i}")
                           for i, (owner, label) in enumerate((("A", "甲"), ("B", "乙")))])
        scope = _equal(case, database, {})
        assert scope.retained(case) is None
        assert sorted(scope.selection[0]) == sorted(pages) == [big, big+1]
        assert len(names) == len(set(names)) == 2048*3 + 2
        assert {("A", "甲"), ("B", "乙")} <= set(names)


def test_sparse_owner_names_never_seal_a_balance_book():
    roster = native.core.MirrorRoster()
    roster.holders([("SYN-A", "合成甲"), ("SYN-B", None)])
    with pytest.raises(ValueError):
        roster.collect([])
    assert roster.complete() == ([], [], [], [])
    with pytest.raises(ValueError):
        roster.holders([])


def test_last_opposite_withdrawal_republishes_empty_comparison(database, make_case, monkeypatch):
    case = make_case("SYN remove opposite")
    monkeypatch.setattr(mirror_candidates, "_MIN_LEDGER", 1)
    _insert(database, [(case, key, "A", "B", own, "甲", "乙", name, "65.01", None, "CNY",
                        "2042-01-01 11:11:11", None, "SYN-REFERENCE-1")
                       for key, own, name in [(40, "A", "甲"), (41, "B", "乙")]])

    def memberships():
        return [database.q_raw(f"select * from {table} where case_id=?", [case])
                for table in ("mirror_pairs", "mirror_groups", "mirror_group_members")]

    with database.transaction():
        assert pairs.rebuild(case) and any(memberships())
        database.x("delete from flows where case_id=? and id=41", [case])
        with monkeypatch.context() as blocked:
            blocked.setattr(mirror_candidates.Roster, "selection", property(
                lambda _: pytest.fail("needlessly materialized the whole one-sided ledger")))
            assert pairs.rebuild(case) and not any(memberships())
        monkeypatch.setattr(mirror_candidates.Roster, "may_meet", lambda _: True)
        assert not pairs.rebuild(case)
        assert not any(memberships())
