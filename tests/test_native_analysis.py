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
