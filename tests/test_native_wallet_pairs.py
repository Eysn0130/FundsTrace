"""The bank, settlement, booking and order cases all use synthetic data."""
from collections import Counter
from itertools import product
import random

import pytest

from app import native, wallet_statement as wallet
from app.services import wallet_links
from test_cross_source_support import cold_reopen, register, withdraw
from test_wallet_statement import ALI_BOOK, ALI_ORDERS, LEDGER, PAYMENT, csv_file

pytestmark = pytest.mark.skipif(native.core is None, reason="build the payment index")

UID = wallet.ALI_UID + "2088000000000001"
PEER = wallet.ALI_UID + "2088000000000002"


def _row(index, book, payer=UID, payee=PEER, unit="CNY"):
    return {"kind": wallet.ALI_BOOK if book else wallet.ALI_ORDERS, "id": index, "self_account": UID,
            "currency": unit, "payer_account": payer, "payee_account": payee}


def _pairs(groups):
    return Counter((key, b["id"], o["id"]) for key, b, o in wallet_links._matching_observations(groups))


def test_all_compatible_order_occurrences_survive_regrouping_and_a_page_boundary(monkeypatch):
    # A whole repeated order straddles the normal page size. The next
    # order must stay independent despite having exactly the same ends.
    groups = {(UID, f"{i:020d}"): [_row(3 * i, True), _row(3 * i + 1, False), _row(3 * i + 2, False, unit="USD")]
              for i in range(1365)}
    shared, following = (UID, "123456789123456789"), (UID, "0123456789123456789")
    groups[shared] = [_row(i, i < 3) for i in range(7)]
    groups[following] = [_row(11, False), _row(12, True), _row(13, False, UID, PEER, "USD")]
    calls = []
    original = native.core.alipay_competition

    def count(entries):
        calls.append(len(entries))
        return original(entries)

    monkeypatch.setattr(native.core, "alipay_competition", count)
    actual = _pairs(groups)
    assert calls == [4102, 3]
    assert {pair for pair in actual if pair[0] == shared} == {(shared, b, o) for b in range(3) for o in range(3, 7)}
    assert {pair for pair in actual if pair[0] == following} == {(following, 12, 11)}
    assert sum(actual.values()) == 1365 + 12 + 1
    monkeypatch.setattr(native, "core", None)
    assert _pairs(groups) == actual


def test_directed_full_uids_and_currency_match_the_reference_with_every_duplicate(monkeypatch):
    invalid = [None, "", PEER[:-1], PEER + "0", PEER.replace("2088", "2087"),
               PEER.replace("2", "２"), PEER + "\n", "2088000000000002", "x" + PEER]
    ends = [(UID, PEER), (PEER, UID), (UID, UID), *((UID, bad) for bad in invalid)]
    rows = [_row(i, book, *pair, unit) for i, (book, pair, unit) in
            enumerate(product([True, False], ends, ["CNY", "USD", None, ""]))]
    rows.extend(dict(row) for row in rows[:8])
    rng = random.Random(6203)
    groups = {(UID, f"{i:030d}"): rng.sample(rows, len(rows)) for i in range(4)}
    expected = _pairs(groups)
    assert len(expected) == 4 * 2 * 4 and sum(expected.values()) == 4 * 2 * 4 * 2
    monkeypatch.setattr(native, "core", None)
    assert _pairs(groups) == expected


def test_direct_pairs_include_both_arrival_orders_and_use_exact_issuer_numbers(monkeypatch):
    ends = [(UID, PEER), (PEER, UID), (UID, UID), (UID, None), ("", PEER),
            (UID, PEER + "0"), (UID, PEER + "\n"), (UID, PEER.replace("2088", "２０８８"))]
    groups = {}
    for i, (book, order, unit, reverse) in enumerate(product(ends, ends, ("CNY", "USD"), (False, True))):
        items = [_row(1, True, *book), _row(2, False, *order, unit)]
        groups[UID, f"{i:030d}"] = items[::-1] if reverse else items
    groups[UID, "123456789123456789"] = [_row(3, True), _row(4, True)]
    selected = _pairs(groups)
    assert sum(selected.values()) == 4
    monkeypatch.setattr(native, "core", None)
    assert _pairs(groups) == selected


def test_another_recipient_of_this_order_blocks_proof_until_withdrawal(client, database, make_case, monkeypatch):
    case = make_case("SYN same order and two counterparties")
    calls = []
    original = native.core.alipay_competition
    direct = native.core.same_alipay_ends

    def one(*ends):
        calls.append(2)
        return direct(*ends)

    monkeypatch.setattr(native.core, "same_alipay_ends", one)

    def observe(entries):
        calls.append(len(entries))
        return original(entries)

    monkeypatch.setattr(native.core, "alipay_competition", observe)
    register(client, case, ("ledger.csv", csv_file([ALI_BOOK, *LEDGER], "gb18030")))
    register(client, case, ("orders.csv", csv_file([ALI_ORDERS, PAYMENT], "gb18030")))
    assert 2 in calls
    first, waiting, _ = wallet_links.ledger_pairs(case)
    assert len(first) == 1 and not waiting
    other = list(PAYMENT)
    other[8] = "2088000000000004(合成丁)"
    conflict = register(client, case, ("other.csv", csv_file([ALI_ORDERS, other], "gb18030")))
    cold_reopen(database)
    held = wallet_links.ledger_pairs(case)
    assert held[0] == set() and held[1] == first and 3 in calls
    with monkeypatch.context() as independently:
        independently.setattr(native, "core", None)
        assert wallet_links.ledger_pairs(case) == held
    assert withdraw(client, case, conflict) == 200
    cold_reopen(database)
    assert wallet_links.ledger_pairs(case)[:2] == (first, set())
