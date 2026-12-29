"""The compact analysis plan versus the row contract, plus independent exact cases."""
import json
from decimal import Decimal
from itertools import product
from random import Random

import pytest

from app import analytics, native, wallet_statement
from app.money import wire_money
from app.services import qwen_device
from test_analysis_read import mixed_case
from test_analysis_money import insert_flow

pytestmark = pytest.mark.skipif(native.core is None, reason="build the Rust module to compare both readers")


def compare(case, params, monkeypatch):
    def calculate():
        with analytics.db._lock:
            return json.dumps(wire_money(analytics.run_all(case, params)), sort_keys=True, ensure_ascii=False)
    with monkeypatch.context() as old:
        old.setattr(native, "core", None)
        expected = calculate()
    compact = calculate()
    assert json.loads(compact) == json.loads(expected)
    return json.loads(compact)


@pytest.mark.parametrize("seed", [1, 4, 6, 7])
def test_full_ledger_folds_timestamps_and_competition(client, database, make_case, monkeypatch, seed):
    rng, case = mixed_case(client, database, make_case, seed)
    monkeypatch.setattr(analytics, "_READ_ROWS", rng.randrange(2, 24))
    compare(case, {"ff_min_amount": "0.00", "ff_window_minutes": 1440, "ff_tolerance": 1,
                   "out_sigma": 0.5, "cycle_window_days": 60}, monkeypatch)


@pytest.mark.parametrize("seed", [7, 31, 67, 89, 99, 1234])
def test_deterministic_selection_including_ties_and_date_precision(database, make_case, monkeypatch, seed):
    case = make_case("SYN time domains and amount extremes")
    rng = Random(seed)
    rows = []
    for i in range(88):
        payer, payee = rng.sample(range(7), 2)
        when = rng.choice([None, "2043-01-02 00:00:00", "2043-01-02 10:02:00",
                           f"2043-01-02 10:{i%60:02}:00.{i:06}", "2043-01-03 00:00:02"])
        unit = rng.choice(["CNY", "CNY", "CNY", "USD", "", None])
        value = rng.choice([None, "-0.01", "0", "0.01", "8.01", "12.99", "9.99", "9999999999999999.99"])
        own = payer if i % 2 else payee
        rows.append((case, f"NO-{i}", when, f"A{payer}", f"N{payer//2}", f"A{payee}", f"N{payee//2}",
                     f"A{own}", value, unit, when if i % 5 == 2 else None))
    database.executemany("""insert into flows(case_id,trade_no,trade_time,payer_account,payer_name,
        payee_account,payee_name,self_account,amount,currency,trade_time_utc)
        values (?,?,?,?,?,?,?,?,?,?,?)""", rows)
    params = {"ff_min_amount": "0.00", "ff_tolerance": rng.choice(["0", "1", "0.25", "0.12500000000000000009"]),
              "ff_max_pairs": rng.choice([1, 5, 30]), "out_sigma": 0.4, "cycle_window_days": 1,
              "cycle_max_len": 5, "cycle_max": 3, "subjects": rng.choice([[], ["N1", "A6"], ["A1"]])}
    compare(case, params, monkeypatch)


def test_an_exact_cent_at_the_upper_limit_and_the_first_tie_win(database, make_case, monkeypatch):
    case = make_case()
    for p, q, amount, minute in [("A", "B", "9999999999999999.99", 1), ("B", "A", "9999999999999999.98", 2),
                                 ("C", "B", "1.00", 4), ("B", "C", "1.00", 5)]:
        insert_flow(database, case, p, q, amount, minute=minute)
    result = compare(case, {"ff_min_amount": "0.01", "ff_tolerance": 0}, monkeypatch)
    assert result["source_snapshot"]["amount_total"] == "20000000000000001.97"
    assert result["cycles"]["cycles"][0]["total"] == "2.00"
    assert result["fast_flows"]["count"] == 1
    assert result["fast_flows"]["pairs"][0]["in_flow"]["amount"] == "1.00"


def test_payment_state_and_native_headroom_agree_at_thresholds():
    for way, status, required in product(("收", "支", "入账", "出账", "收入", "其他", "", "unknown"),
            ("交易成功", "交易失败", "交易关闭", "已部分退款", "待收款", "未支付成功", ""), [True, False]):
        assert native.core.wallet_state(way, status, required) == wallet_statement._reference_state(way, status, required)
    for total, free in product([6400, 7499, 7500, 8192, 11263, 11264, 24000], [0, 6399, 6400, 10239, 10240, 20000]):
        assert native.core.qwen_layers(total, free) == qwen_device._placement(total, free)
    gib = 1024**3
    for free, reserve in product([0, gib, 2*gib, 12*gib], [0, gib, 7*gib, 2**63-1]):
        assert native.core.reread_growth(4*gib, free, reserve) == min(4*gib, max(0, free - reserve - gib))


def test_single_event_reading_uses_complete_confirmed_members_of_the_case(database, make_case):
    """The hidden member and every other ledger of one event count. An unconfirmed reference supplies no order."""
    from app.analysis_book import Book

    case = make_case("SYN event owners")
    other = make_case("SYN other event")
    book = object.__new__(Book)
    book.case_id = case
    values = [(case, 15, "P", "same", "confirmed"), (case, 17, "P", "same", "confirmed"),
              (case, 19, "R", "same", "confirmed"), (case, 22, "S", "same", "unknown"),
              (case, 35, "T", "alone", "confirmed"), (case, 38, "U", "held", "unknown"),
              (other, 39, "Y", "same", "confirmed")]
    database.executemany("""insert into flows(case_id,id,payer_account,payee_account,self_account,amount,currency)
        values (?,?,'P','R',?,1,'CNY')""", [row[:3] for row in values])
    database.executemany("""insert into event_members(case_id,flow_id,event_id,status,reason)
        values (?,?,?,?,'SYN')""", [(cid, key, event, status) for cid, key, _, event, status in values])
    # No order on the ledger reporting two confirmed entries. Do not
    # redirect the single flow's order to another ledger or pending event.
    with database.read_lock():
        assert sorted(book._exceptional([(1, 15, "P", "same"), (2, 35, "T", "alone"), (3, 38, "U", "held"),
                                         (4, 22, "S", None), (5, 35, "T", None)])) == [
            (1, "R", 19), (2, "T", 35), (4, "S", 22)]


def test_borrowed_ledger_page_is_validated_before_mutation():
    book = native.core.AnalysisBook([], [])
    row = (2**53 + 1, "SYN付款", "SYN收款", None, "😀", "SYN收款", 2**53 + 1, "CNY", 0, None)
    with pytest.raises((TypeError, ValueError)):
        book.extend((row, row[:-1]))
    assert len(book) == 0
    book.extend((row,))
    assert book.midnights(0, 1) == [(2**53 + 1, 0)]
    book.seal([])
    with pytest.raises(ValueError):
        book.extend((row,))


def test_selected_groups_keep_unshown_folds_without_reading_unrelated_members(database, make_case, monkeypatch):
    from app import funds_projection, same_side_pairs

    cid, other = make_case("SYN shown members"), make_case("SYN other members")
    # The only open pair names 1 and 3, while 2 is the posting of 1
    # actually in the selection. Group B is a large unresolved group.
    database.x("""insert into same_side_groups(case_id,group_key,oversize,policy,settled)
        values (?,'A',false,'SYN',null),(?,'B',true,'SYN',false),
               (?,'C',true,'SYN',true),(?,'D',true,'SYN',false),(?,'D',true,'SYN',false)""",
               [cid, cid, cid, cid, other])
    database.x("""insert into same_side_group_members
        select ?,k,f from (values ('A',1),('A',2),('A',3),('B',4),('B',5),('B',6),('C',7),('C',8)) t(k,f)
        union all select ?,'D',i from range(9,8201) t(i)
        union all select ?,'D',i from range(1,5) t(i)""", [cid, cid, other])
    database.x("insert into same_side_group_pairs values (?,'A',1,3,'SYN',null)", [cid])
    database.x("insert into same_side_folds values (?,1,2)", [cid])
    ids = [9, 8, 7, 6, 5, 3, 2, 9, 2]
    selections = [[[2], [3]], [[2, 3]], [[5], [6], [3], [2]], [[7], [8]], [[9]], []]

    def read():
        return (same_side_pairs.undecided_groups(cid, ids),
                funds_projection.undecided_among(cid, selections))

    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        expected = read()
    assert expected == ([
        {"group_key": "A", "oversize": False, "member_ids": ["1", "2", "3"], "open_pairs": [["2", "3"]]},
        {"group_key": "B", "oversize": True, "member_ids": ["4", "5", "6"], "open_pairs": None},
    ], [1, 0, 2, 0, 0, 0])
    observed = []
    pending = same_side_pairs._pending

    def seen(case, rows):
        observed.append([r["flow_id"] for r in rows])
        return pending(case, rows)

    monkeypatch.setattr(same_side_pairs, "_pending", seen)
    assert read() == expected
    assert observed == [list(range(1, 7))] * 2
    assert not same_side_pairs.undecided_groups(cid, [])
    assert not same_side_pairs.undecided_groups(cid, [1, 2])
    assert same_side_pairs.undecided_groups(other, [2, 3])[0]["member_ids"] == ["1", "2", "3", "4"]
    # Loading the whole group must still include its last member.
    assert same_side_pairs.undecided_groups(cid, [9, 8200])[0]["member_ids"] == list(map(str, range(9, 8201)))


def test_only_an_open_mirror_in_this_read_can_require_projecting_the_selection(database, make_case, monkeypatch):
    from app import funds_projection

    cid, other = make_case("SYN empty mirror"), make_case("SYN open mirror")
    database.x("""insert into mirror_groups
        (case_id,group_key,stage,question,candidates,candidates_complete,location_json,
         source_revision,oversize,score_same,facts_json,policy,verdict)
        select i,'SYN','SYN','SYN','[]',true,'{}','SYN',false,0,'{}','SYN',verdict
        from (values (?, 'separate'), (?, null)) t(i,verdict)""", [cid, other])
    calls = []
    query = database.q_raw

    def audit(sql, params=None):
        if "effective_flows_among(" in sql:
            calls.append(params[0])
        return query(sql, params)

    monkeypatch.setattr(database, "q_raw", audit)
    for verdict, reads in (("separate", []), (None, [cid]), ("same", [cid])):
        database.x("update mirror_groups set verdict=? where case_id=?", [verdict, cid])
        assert funds_projection.undecided_among(cid, [[[7], [11]]]) == [0]
        assert calls == reads
    assert funds_projection.undecided_among(other, [[[7], [11]]]) == [0]
    assert calls == [cid, other]


def test_native_order_page_never_breaks_a_rank_conflict_by_majority():
    def support(ids):
        physical = native.core.PhysicalBook()
        physical.extend([(0, key, 10000 - 100 * rank, -100, False, 1, None)
                         for rank, key in enumerate(ids, 1)])
        physical.seal()
        return physical

    def read(orders):
        book = native.core.AnalysisBook([], [])
        book.extend([(key, "SYN-A", "SYN-B", "SYN-A", "", "", 100, "CNY", 1, None) for key in (11, 12)])
        book.seal([])
        book.set_physical_orders([(0, "SYN-A", 11), (1, "SYN-A", 12)], orders)
        return book.orders_for([0, 1])

    page = native.core.PhysicalOrders()
    for name in ("z", "a", "a"):
        page.include(support([11, 12]), [11, 12], lambda *_, name=name: name)
    assert read(page) == [(0, "SYN-A", 11, "1", ["a", "z"]), (1, "SYN-A", 12, "2", ["a", "z"])]
    # A single entry with no proved place supplies neither scope nor rank.
    page.include(support([12]), [12], lambda *_: pytest.fail("unproved scope"))
    page.include(support([15, 11]), [11], lambda *_: "different")
    page.include(support([11, 12]), [11, 12], lambda *_: "later")
    assert read(page) == [(1, "SYN-A", 12, "2", ["a", "later", "z"])]
    # Contradictory occurrences within a single member are equally binding.
    page.include(support([12, 12]), [12], lambda *_: "repeated")
    assert read(page) == []
    with pytest.raises(ValueError):
        page.include(native.core.PhysicalBook(), [11], lambda *_: "unsealed")


def test_analysis_ties_read_the_complete_physical_members_at_the_real_entry(database, make_case, monkeypatch):
    from app import analysis_book, analysis_snapshot, event_resolution, member_chain
    from benchmarks.large_ledger import with_supports

    case = make_case("SYN full order")
    count = 4101
    with database.import_transaction(single_thread=True) as con:
        with_supports(con, case, count, tied=True)
        con.execute("""update flows set payer_account='SYN-A',self_account='SYN-A',payee_account='SYN-B',
                       balance=9000.00-id,amount=1.00,currency='CNY',trade_time='2041-01-01 10:02:01'
                       where case_id=?""", [case])
        analysis_snapshot.invalidate(case)
    ids = [r["id"] for r in database.q_raw("select id from flows where case_id=? order by id", [case])]
    assert ids[-1] - ids[0] + 1 == count
    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        evidence = event_resolution.ledger_metadata(case, ids)
    ranks = {int(key): (v["posting_order"], v["order_scopes"]) for key, v in evidence.items()}
    assert [ranks[key][0] for key in ids] == list(map(str, range(1, count + 1)))
    assert len({tuple(scopes) for _, scopes in ranks.values()}) == 1 and ranks[ids[0]][1]

    def forbidden(*a, **kw):
        pytest.fail("ordinary order requested full metadata")

    with monkeypatch.context() as monitor:
        monitor.setattr(event_resolution, "ledger_metadata", forbidden)
        monitor.setattr(member_chain._Member, "select", forbidden)
        with database.read_lock(), analysis_book.capture(["cycles"]):
            book = analytics.load_flows(case)
            assert isinstance(book, analysis_book.Book)
            fetched = book.core.orders_for(book.core.tied())
    assert len(fetched) == count
    assert {fid: (rank, scopes) for _, name, fid, rank, scopes in fetched if name == "SYN-A"} == ranks


def test_analysis_orders_decline_sources_with_authority_to_override_the_chain(database, make_case, monkeypatch):
    from app import analysis_snapshot, balance_chain, event_resolution, member_chain
    from benchmarks.large_ledger import with_supports

    case = make_case("SYN order authority")
    with database.import_transaction(single_thread=True) as con:
        with_supports(con, case, 12, tied=True)
        analysis_snapshot.invalidate(case)
    ids = [r["id"] for r in database.q_raw("select id from flows where case_id=? order by id", [case])]
    assert event_resolution.analysis_orders(case, ids) is not None

    with monkeypatch.context() as guard, database.transaction():
        guard.setattr(balance_chain, "_statements", lambda _: [{"SYN": "balance description"}])
        assert event_resolution.analysis_orders(case, ids) is None
    with monkeypatch.context() as guard:
        guard.setattr(member_chain, "_selected_members",
                      lambda *args: iter([("SYN", "missing", None, ids)]))
        assert event_resolution.analysis_orders(case, ids) is None
    database.x("update import_sources set parser_version=? where case_id=?",
               [sorted(event_resolution.PROFILES)[0], case])
    assert event_resolution.analysis_orders(case, ids) is None
