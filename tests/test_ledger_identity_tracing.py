"""A traced step follows the ledgers: exports joined after it was drawn, or withdrawn again, decide it anew."""
from datetime import timedelta
from decimal import Decimal
import json
from time import monotonic, sleep

import pytest

from app import account_identity, db, ledger_navigation
from app.services import tracing
from test_cross_source_support import register, withdraw
from test_ledger_identity import ACCOUNT, CARD, THIRD, _book, _busy
from test_ledger_identity_copies import _sheet
from test_proven_destinations import graph, trace


def _settled(client, cid):
    """The steps as drawn once the ledgers are read and nothing waits."""
    assert account_identity.wait_idle(60)
    end = monotonic() + 30
    while tracing.needs_refresh(cid):
        assert monotonic() < end, "the traced steps were not decided again"
        sleep(.05)
    shown = graph(client, cid)
    assert shown["trace_stale"] is False
    requests = db.q("select anchor_id,direction,drawn_ids from trace_requests where case_id=? order by all", [cid])
    return (sorted((edge["source"], edge["target"], edge["cnt"]) for edge in shown["edges"]),
            sorted(json.dumps(item, sort_keys=True, default=str) for item in shown["trace_pending"]), requests)


def _traced(client, make_case, *books):
    cid = make_case()
    sources = [register(client, cid, book) for book in books]
    assert account_identity.wait_idle(60)
    client.post("/api/main-accounts", json={"case_id": cid, "account": ACCOUNT}).raise_for_status()
    return cid, sources


def test_a_step_drawn_before_the_card_export_arrives_reads_the_joined_ledger(client, make_case):
    """The payer writes the card, the ledger arrives under the account: nothing to follow until the
    card's own export ties the two. The step then reads the one ledger, each posting once."""
    rows = _busy()
    stamp, _, side, amount, balance, number = rows[0]
    payer = "6217000000000099"
    rows[0] = (stamp, payer, side, amount, balance, number)
    paying = [(stamp, CARD, "借", amount, 5000 - amount, number)]
    cid, _ = _traced(client, make_case, _book("acc.csv", "本方账号", ACCOUNT, rows),
                     _book("payer.csv", "本方账号", payer, paying))
    [anchor] = db.q_raw("select id from flows where case_id=? and self_account=?", [cid, payer])
    client.post("/api/main-accounts", json={"case_id": cid, "account": CARD}).raise_for_status()
    trace(client, cid, anchor["id"])
    before = _settled(client, cid)
    card = register(client, cid, _book("card.csv", "本方卡号", CARD, rows))
    joined = _settled(client, cid)
    assert db.q_raw("select member,ledger from standing_ledger_identities where case_id=?", [cid])
    print("BEFORE", before[1:], "JOINED", joined[1:])
    tracing.mark_stale(cid)
    assert tracing.refresh(cid) and _settled(client, cid) == joined
    assert withdraw(client, cid, card) == 200
    assert _settled(client, cid) == before


@pytest.mark.parametrize("short", [False, True], ids=["one account", "still two accounts"])
def test_a_step_stays_with_its_payment_when_a_table_prints_the_book_under_a_second_number(client, make_case, short):
    """The table arrives after the step was drawn: the step follows the payment, not the row printed again."""
    busy, payer, on = _busy(), "6217000000000099", "6217000000000777"
    stamp, _, side, first, balance, _ = busy[0]
    left, stamp, amount, number = balance - first * (1 if side == "贷" else -1), stamp - timedelta(hours=1), Decimal("777.77"), "SYN-IN-1"
    # Nothing is in the account before the receipt: no older money can have paid the equal amount (2026-12-29).
    rows = [(stamp, payer, "贷", amount, amount, number),
            (stamp + timedelta(minutes=2), on, "借", amount, Decimal(0), "SYN-ON-1"),
            (stamp + timedelta(minutes=5), "6217000000000888", "贷", left, left, "SYN-OLD-1"), *busy]
    cid, _ = _traced(client, make_case, _book("acc.csv", "本方账号", ACCOUNT, rows),
                     _book("payer.csv", "本方账号", payer, [(stamp, ACCOUNT, "借", amount, 5000 - amount, number)]))
    [anchor] = db.q_raw("select id from flows where case_id=? and self_account=?", [cid, payer])
    trace(client, cid, anchor["id"])
    before = _settled(client, cid)
    listed = register(client, cid, _sheet("listed.csv", [(ACCOUNT, rows), (THIRD, rows[:30] + rows[31:] if short else rows)]))
    after = _settled(client, cid)
    verdicts = {row["verdict"] for row in db.q_raw("select verdict from standing_ledger_identity_pairs where case_id=?", [cid])}
    assert ("counted_once" if short else "same") in verdicts

    assert (payer, ACCOUNT, 1) in before[0] and (ACCOUNT, on, 1) in before[0]
    assert after == before
    assert withdraw(client, cid, listed) == 200
    assert _settled(client, cid) == before


@pytest.mark.parametrize("first", ["own", "listed"])
def test_two_joined_exports_print_a_proved_payment_once_whichever_came_first(client, make_case, first):
    from app import balance_chain
    busy, payer, on = _busy(), "6217000000000099", "6217000000000777"
    stamp, amount = busy[0][0] - timedelta(hours=1), Decimal("777.77")
    opened = busy[0][4] - busy[0][3] * (1 if busy[0][2] == "贷" else -1)
    rows = [(stamp, payer, "贷", amount, amount, "SYN-IN-1"), (stamp + timedelta(minutes=2), on, "借", amount, Decimal(0), "SYN-ON-1"),
            (stamp + timedelta(minutes=5), "6217000000000888", "贷", opened, opened, "SYN-OLD-1"), *busy]
    books = [_book("acc.csv", "本方账号", ACCOUNT, rows), _sheet("listed.csv", [(ACCOUNT, rows), (THIRD, rows)])]
    cid, _ = _traced(client, make_case, _book("payer.csv", "本方账号", payer, [(stamp, ACCOUNT, "借", amount, 5000 - amount, "SYN-IN-1")]),
                     *(books if first == "own" else books[::-1]))
    [anchor] = db.q_raw("select id from flows where case_id=? and self_account=?", [cid, payer])
    trace(client, cid, anchor["id"])
    assert (ACCOUNT, on, 1) in _settled(client, cid)[0]

    # A pair held for a judgment is two rows until it is answered.
    [fold, *_] = db.q_raw("select flow_id,leg from standing_ledger_leg_folds where case_id=? and held is null and leg<>flow_id order by 1", [cid])
    both = {fold["flow_id"]: {}, fold["leg"]: {}}
    assert set(balance_chain._read_once(cid, both)) == {fold["leg"]}
    db.x("update ledger_leg_folds set held='open' where case_id=? and flow_id=?", [cid, fold["flow_id"]])
    assert set(balance_chain._read_once(cid, both)) == set(both)


def test_books_that_may_be_one_have_the_steps_decided_again_when_they_come_and_go(client, make_case, monkeypatch):
    """Too few rows join them, and an open row of one may still be the other's (``ledger_navigation.maybe_one``)."""
    cid, _ = _traced(client, make_case, _book("acc.csv", "本方账号", ACCOUNT, _busy(12), serial=False))
    retraced, retrace = [], account_identity._retrace
    monkeypatch.setattr(account_identity, "_retrace", lambda case: (retraced.append(case), retrace(case)))
    assert account_identity.maybe_one(cid) == set()
    card = register(client, cid, _book("card.csv", "本方卡号", CARD, _busy(12), serial=False))
    assert account_identity.wait_idle(60)
    assert account_identity.maybe_one(cid) == {frozenset({ACCOUNT, CARD})} and retraced
    assert ledger_navigation.maybe_one(cid, {ACCOUNT}) >= {ACCOUNT, CARD}
    retraced.clear()
    assert withdraw(client, cid, card) == 200
    assert account_identity.wait_idle(60)
    assert account_identity.maybe_one(cid) == set() and retraced
    assert ledger_navigation.maybe_one(cid, {ACCOUNT}) == {ACCOUNT}
