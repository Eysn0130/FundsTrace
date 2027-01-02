"""The same-pair time window (F35, maintainer ruling P2).

A payer's own-ledger record and the payee's own-ledger record of one transfer, equal in amount, accounts
and currency, are folded by rule when they lie within 3 natural days of each other and are the only such
pair there: each has no other candidate on the other ledger within 3 days. Pairs 3 to 10 days apart, or
within 3 days but with a competing candidate, wait for judgment (a yellow dot). Pairs more than 10 days
apart are two payments, without a dot. The 120-second rule (with its exact comparison of several
candidates) and "differing order numbers never fold by rule" stay as they were. A rule fold can be
answered "two payments". Since the external review of 2026-12-10 (item 2) a pair of two days folds only when
the two records also name one declared number. A shared order in the summary alone is insufficient.
The rule sees only what both ledgers cover (review of b57bdd9): each ledger here
also books 1.00 with an unrelated party on 20 December 2025 and 1 January 2027, so their coverage holds
every pair; ``_state`` leaves those four payments out. Expected counts are worked by hand from the synthetic
rows.
"""
import pytest

from app import mirror_pairs
from test_cross_source_support import register
from test_ledger_mirror_pairs import ledger, listing, stats, track_all


COVER = ("2025-12-20 09:00:00", "2027-01-01 09:00:00")


def _chained(own, flag, entries, notes=None):
    """CSV rows of one own ledger: ``entries`` as (time, counterparty, amount in cents), in time order, between
    a 1.00 transfer to an unrelated party before and after them (so the ledger's coverage holds every pair the
    test names), with a balance chaining through every row (so the ledger shows it lacks no record, P0-M)."""
    step = -1 if flag == "借" else 1
    balance, rows = 100000, []
    entries = [(COVER[0], "SYN-Z-0009", 100, None), *sorted((*entry, note) for entry, note in
                                                           zip(entries, notes or [None] * len(entries))),
               (COVER[1], "SYN-Z-0009", 100, None)]
    for stamp, counterparty, amount, note in entries:
        balance += step * amount
        rows.append(f"{stamp},{own},{counterparty},{flag},{amount // 100}.{amount % 100:02d},"
                    f"{balance // 100}.{balance % 100:02d}" + (f",{note or ''}" if notes else ""))
    return rows


ORDER = "订单号 PAY-0001"


def _book(name, own, counter, flag, times, summaries, numbered):
    """One own ledger of 100.00 transfers at ``times``; every summary names order PAY-0001 unless given
    (False: no summary)."""
    if summaries is None:
        summaries = [ORDER] * len(times)
    head = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额" + (",摘要" if summaries else "")
    rows = _chained(own, flag, [(stamp, counter, 10000) for stamp in times], summaries or None)
    if numbered:
        head += ",交易流水号"
        # Only the first payment and receipt declare the same serial. Further
        # candidates still compete with this otherwise provable three-day pair.
        rows = [row + (",SYN-XFER-001" if index == 1 else ",") for index, row in enumerate(rows)]
    return name, (head + "\n" + "\n".join(rows) + "\n").encode()


def _case(client, make_case, payer_times, payee_times, *, payee_first=False, payer_notes=None, payee_notes=None,
          numbered=True):
    cid = make_case(f"Synthetic window {payer_times} {payee_times} {payee_first}")
    books = [_book("payer.csv", "SYN-A-0001", "SYN-B-0002", "借", payer_times, payer_notes, numbered),
             _book("payee.csv", "SYN-B-0002", "SYN-A-0001", "贷", payee_times, payee_notes, numbered)]
    for book in reversed(books) if payee_first else books:
        register(client, cid, book)
    track_all(client, cid)
    return cid


def _state(client, cid):
    """(payments counted, records folded by rule, pending groups as (payers, payees))."""
    count, totals, folded = stats(client, cid)
    assert totals == [{"currency": "CNY", "amount": f"{(count['upper'] - 4) * 100 + 4}.00"}]
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    return count["upper"] - 4, folded, sorted((len(group["payer_ids"]), len(group["payee_ids"])) for group in graph["mirror_pending"])


@pytest.mark.parametrize("payee_first", [False, True])
@pytest.mark.parametrize("payee_time,expected", [
    ("2026-01-02 10:01:30", (1, 1, [])),        # 90 seconds: the 120-second rule, as before
    ("2026-01-03 11:00:00", (1, 1, [])),        # 25 hours, the only pair: folded
    ("2026-01-05 18:00:00", (1, 1, [])),        # 3 natural days: folded
    ("2026-01-06 09:00:00", (2, 0, [(1, 1)])),  # 4 days: waits, dot
    ("2026-01-07 10:00:00", (2, 0, [(1, 1)])),  # 5 days: waits, dot
    ("2026-01-12 10:00:00", (2, 0, [(1, 1)])),  # 10 days: waits, dot
    ("2026-01-13 10:00:00", (2, 0, [])),        # 11 days: two payments, no dot
])
def test_one_pair_by_the_days_between_its_records(client, make_case, payee_time, expected, payee_first):
    """On 99d0198: 90 seconds folded, 25 hours and later counted two without a dot, 2 min to 24 h a dot."""
    cid = _case(client, make_case, ["2026-01-02 10:00:00"], [payee_time], payee_first=payee_first)
    assert _state(client, cid) == expected


@pytest.mark.parametrize("payer_times,payee_times,expected", [
    # One payment, two receipts within 3 days: either could be it.
    (["2026-01-02 10:00:00"], ["2026-01-03 10:00:00", "2026-01-04 10:00:00"], (3, 0, [(1, 2)])),
    # Two payments, one receipt within 3 days of both.
    (["2026-01-02 10:00:00", "2026-01-04 10:00:00"], ["2026-01-03 10:00:00"], (3, 0, [(2, 1)])),
    # Two pairs a day apart: each record has two candidates.
    (["2026-01-02 10:00:00", "2026-01-03 10:00:00"], ["2026-01-03 09:00:00", "2026-01-04 09:00:00"], (4, 0, [(2, 2)])),
    # The receipt's other candidate is 3 days after it, though 4 days after the first payment.
    (["2026-01-02 10:00:00", "2026-01-06 10:00:00"], ["2026-01-03 10:00:00"], (3, 0, [(2, 1)])),
])
def test_a_competing_candidate_within_three_days_leaves_the_records_for_judgment(client, make_case, payer_times,
                                                                                  payee_times, expected):
    for payee_first in (False, True):
        cid = _case(client, make_case, payer_times, payee_times, payee_first=payee_first)
        assert _state(client, cid) == expected, payee_first


def test_a_candidate_beyond_three_days_does_not_compete(client, make_case):
    """The receipt a day after the payment is its only one within 3 days (the other is 6 days after it).
    Through v19 folded. From v20 a cross-day pair needs a number each side writes once on the relation, and
    both receipts write order PAY-0001: the number names neither, so the three wait (advisor's closing
    review of ad1c6e3). Without summaries the pair has no number at all and waits too."""
    cid = _case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-03 10:00:00", "2026-01-08 10:00:00"],
                numbered=False)
    assert _state(client, cid) == (3, 0, [(1, 2)])


def test_differing_order_numbers_in_the_summaries_do_not_hold_the_three_day_rule(client, make_case):
    """The only pair, a day apart, one serial and both ledgers closed: what the summaries name decides nothing (v34)."""
    cid = _case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-03 10:00:00"],
                payer_notes=["订单号 PAY-0001"], payee_notes=["订单号 PAY-0002"])
    assert _state(client, cid) == (1, 1, [])


def test_a_three_day_fold_can_be_answered_two_payments_and_back(client, make_case):
    from app import mirror_pairs
    cid = _case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-04 10:00:00"])
    assert _state(client, cid) == (1, 1, [])
    items = listing(client, cid)["items"]
    payer = next(str(item["id"]) for item in items if item["self_account"] == "SYN-A-0001" and item["amount"] == "100.00")
    payee = next(str(item["id"]) for item in items if item["self_account"] == "SYN-B-0002" and item["amount"] == "100.00")

    def answer(group, verdict):
        revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
        response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
            "group_key": group["group_key"], "member_ids": [payer, payee], "verdict": verdict,
            "analysis_revision": revision, "scope": "pair"})
        assert response.status_code == 200, response.text

    [group] = mirror_pairs.rule_groups(cid, [int(payee)])
    answer(group, "separate")
    assert _state(client, cid) == (2, 0, [])
    [group] = mirror_pairs.groups_for_rows(cid, [int(payer), int(payee)])
    answer(group, "same")
    assert _state(client, cid) == (1, 1, [])


def test_twenty_pairs_of_distinct_amounts_fold_without_a_review(client, make_case):
    """F36: twenty transfers, each booked by the payee a day later, every amount different: all folded by
    rule, nothing left to review."""
    cid = make_case("Synthetic twenty pairs")
    payer = [(f"2026-01-{day:02d} 10:00:00", "SYN-B-0002", 10000 + 100 * day) for day in range(1, 21)]
    payee = [(f"2026-01-{day + 1:02d} 09:00:00", "SYN-A-0001", 10000 + 100 * day) for day in range(1, 21)]
    orders = [f"PAY-{1000 + day}" for day in range(1, 21)]
    head = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额,交易流水号"
    register(client, cid, ("payer.csv", (head + "\n" + "\n".join(_chained("SYN-A-0001", "借", payer, orders)) + "\n").encode()))
    register(client, cid, ("payee.csv", (head + "\n" + "\n".join(_chained("SYN-B-0002", "贷", payee, orders)) + "\n").encode()))
    track_all(client, cid)
    count, totals, folded = stats(client, cid)
    assert totals == [{"currency": "CNY", "amount": "2214.00"}]  # 101 through 120, plus four bookends
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert (count["upper"] - 4, folded, graph["mirror_pending"]) == (20, 20, [])


def test_a_large_group_folds_its_unique_pairs_first(client, make_case):
    """F36: forty transfers of one amount every five days, each booked by the payee a day later (its only
    candidate within 3 days), and one more receipt the day before the twentieth: 39 pairs fold by rule,
    the twentieth payment and its two possible receipts wait (81 records, 42 counted). From v20 every record
    writes the same order PAY-0001, which names no one transfer, so no cross-day pair is proven: all 81
    count and wait (advisor's closing review of ad1c6e3)."""
    from datetime import date, timedelta
    start = date(2026, 1, 1)
    payer = [f"{start + timedelta(days=5 * n)} 10:00:00" for n in range(40)]
    payee = [f"{start + timedelta(days=5 * n + 1)} 09:00:00" for n in range(40)]
    payee.append(f"{start + timedelta(days=5 * 20 - 1)} 09:00:00")
    cid = _case(client, make_case, payer, sorted(payee), numbered=False)
    assert _state(client, cid) == (81, 0, [(40, 41)])


def test_a_competitor_imported_later_reopens_a_three_day_fold(client, make_case):
    """Ruling of 2026-12-04: the rule sees only the imported coverage. A unique pair folds; a receipt imported
    later, two days after the payment, competes: on rebuild the three wait with a dot."""
    cid = _case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-03 10:00:00"])
    assert _state(client, cid) == (1, 1, [])
    more = ("交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
            "2026-01-04 10:00:00,SYN-B-0002,SYN-A-0001,贷,100.00,700.00\n").encode()
    register(client, cid, ("payee-more.csv", more))
    track_all(client, cid)
    assert _state(client, cid) == (3, 0, [(1, 2)])


def test_a_ledger_missing_a_record_between_the_two_leaves_them_for_judgment(client, make_case):
    """P0-M (ruling 2026-12-10): the payee's ledger books two receipts of 100.00 from the payer, 30 seconds and
    two days after its one payment, but the export lacks the first (the balance does not chain where it was).
    The payment and the later receipt are then each other's only candidate within 3 days, yet the payee's
    ledger shows a gap between them: the rule waits with a dot instead of folding the payment onto the other
    receipt (one payment fewer). With the gap closed the payer's ledger still lacks what the later receipt was paid
    with, so the two ledgers disagree within three days, and the payment is not given to the nearer receipt either
    (v39, counter_records)."""
    payer = [("2026-01-02 10:00:00", "SYN-B-0002", 10000)]
    receipts = [("2026-01-02 10:00:30", "SYN-A-0001", 10000), ("2026-01-04 10:00:00", "SYN-A-0001", 10000)]
    for drop, expected in ((False, (3, 0, [(1, 2)])), (True, (2, 0, [(1, 1)]))):
        cid = make_case(f"Synthetic three-day gap {drop}")
        payee = _chained("SYN-B-0002", "贷", receipts)
        if drop:
            # The later rows keep their balances, so the chain breaks where the receipt was.
            payee = [row for row in payee if not row.startswith("2026-01-02 10:00:30")]
        register(client, cid, ledger("payer.csv", _chained("SYN-A-0001", "借", payer)))
        register(client, cid, ledger("payee.csv", payee))
        track_all(client, cid)
        assert _state(client, cid) == expected, drop
        assert drop or mirror_pairs.unproven_reasons(cid) == {"counter_records": 1}


def test_a_three_day_pair_without_a_balance_chain_waits(client, make_case):
    """P0-M: the only pair a day apart folds only when both ledgers show by their balances that they lack no
    record between the two; ledgers without a balance chain there leave it for judgment."""
    cid = make_case("Synthetic three-day no balance")
    for name, own, counter, flag, stamp in (("payer.csv", "SYN-A-0001", "SYN-B-0002", "借", "2026-01-02 10:00:00"),
                                            ("payee.csv", "SYN-B-0002", "SYN-A-0001", "贷", "2026-01-03 10:00:00")):
        rows = [f"{COVER[0]},{own},SYN-Z-0009,{flag},1.00,", f"{stamp},{own},{counter},{flag},100.00,",
                f"{COVER[1]},{own},SYN-Z-0009,{flag},1.00,"]
        file, data = ledger(name, rows, numbered=True)
        # Only the two records of the day between bear one number; what each book moves with Z is its own.
        for number in (b"0001", b"0003"):
            assert data.count(b"SYN-TRANSFER-" + number) == 1
            data = data.replace(b"SYN-TRANSFER-" + number, f"SYN-{name[:5].upper()}-".encode() + number)
        register(client, cid, (file, data))
    track_all(client, cid)
    assert _state(client, cid) == (2, 0, [(1, 1)])



@pytest.mark.parametrize("notes,numbered,expected", [
    (False, False, (2, 0, [(1, 1)])),                            # no number: the balances alone do not fold it
    (["转账"], False, (2, 0, [(1, 1)])),                          # a summary naming nothing
    ([ORDER], False, (2, 0, [(1, 1)])),                          # the same summary does not declare a serial
    ([ORDER], True, (1, 1, [])),                                   # the same declared serial on both ledgers
])
def test_a_pair_of_two_days_folds_only_when_both_name_one_number(client, make_case, notes, numbered, expected):
    """External review of 2026-12-10, item 2 (advisor ruling, measured: no new dot on the real cases):
    balances that chain prove the visible rows, not that no net-zero pair is missing between two days."""
    cid = _case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-03 11:00:00"],
                payer_notes=notes, payee_notes=notes, numbered=numbered)
    assert _state(client, cid) == expected


def test_two_ledgers_each_missing_a_net_zero_pair_do_not_fold_two_transfers_into_one(client, make_case):
    """Item 2's counterexample: A paid B 100.00 on the 3rd and on the 4th, each booked by B 30 seconds
    later. A's export lacks the 4th (a receipt and the payment, net zero), B's lacks the 3rd (the receipt
    and a payment on, net zero): both balances still chain. A's payment of the 3rd and B's receipt of the
    4th are two transfers: six records, 204.00, one dot (the complete ledgers: eight, 404.00)."""
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,币种,摘要"
    a = ["2041-01-01 09:00:00,SYN-A-0001,合成甲,SYN-Z-0009,,借,1.00,999,CNY,",
         "2041-01-03 10:00:00,SYN-A-0001,合成甲,SYN-B-0002,合成乙,借,100.00,899,CNY,",
         "2041-01-04 08:00:00,SYN-A-0001,合成甲,SYN-Z-0009,,贷,100.00,999,CNY,",
         "2041-01-04 15:17:00,SYN-A-0001,合成甲,SYN-B-0002,合成乙,借,100.00,899,CNY,",
         "2041-01-06 09:00:00,SYN-A-0001,合成甲,SYN-Z-0009,,借,1.00,898,CNY,"]
    b = ["2041-01-01 09:00:00,SYN-B-0002,合成乙,SYN-Z-0009,,贷,1.00,501,CNY,",
         "2041-01-03 10:00:30,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,100.00,601,CNY,",
         "2041-01-03 11:00:00,SYN-B-0002,合成乙,SYN-Z-0009,,借,100.00,501,CNY,",
         "2041-01-04 15:17:30,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,100.00,601,CNY,",
         "2041-01-06 09:00:00,SYN-B-0002,合成乙,SYN-Z-0009,,贷,1.00,602,CNY,"]
    for name, keep_a, keep_b, expected in (("complete", range(5), range(5), (8, "404.00", 0)),
                                           ("net-zero gaps", (0, 1, 4), (0, 3, 4), (6, "204.00", 1))):
        cid = make_case(f"Synthetic {name}")
        register(client, cid, ("a.csv", (head + "\n" + "\n".join(a[i] for i in keep_a) + "\n").encode()))
        register(client, cid, ("b.csv", (head + "\n" + "\n".join(b[i] for i in keep_b) + "\n").encode()))
        track_all(client, cid)
        count, _, _ = stats(client, cid)
        graph = client.get("/api/graph", params={"case_id": cid}).json()
        totals = {item["currency"]: item["amount"] for item in client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"]}
        assert (count["upper"], totals["CNY"], len(graph["mirror_pending"])) == expected, name
