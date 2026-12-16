"""Which identifiers a case reads as one ledger, and which records as one leg (E line, ledger-identity-v1).

Every case is synthetic. Stored only: no reader of the case uses these tables yet, so the canvas and the
totals still count as before, and the case is read after each write, in the background.
"""
from datetime import datetime, timedelta
from decimal import Decimal

from app import account_identity, db
from test_cross_source_support import register, withdraw

ACCOUNT, CARD = "6230000000000101", "6222000011110001"
PAYER, THIRD = "6217000000000009", "6230000000000226"
COUNTERS = (PAYER, "6217000000000017", "6217000000000025", "6217000000000033", "6217000000000041",
            "6217000000000058")
START = datetime(2026, 1, 2, 10, 0, 7)


def _busy(count=60):
    """A ledger in daily use: ``(time, counterparty, side, amount, balance, serial)``."""
    rows, balance = [], Decimal(20000)
    for number in range(count):
        movement = Decimal((-1) ** number * (37 + 13 * (number % 11)) + (5 if number % 4 == 0 else 0))
        balance += movement
        rows.append((START + number * timedelta(hours=5, seconds=7), COUNTERS[number % len(COUNTERS)],
                     "贷" if movement > 0 else "借", abs(movement), balance, f"SYN-L-{number:03d}"))
    return rows


def _book(name, column, own, rows, *, holder="李四", serial=True):
    head = f"交易时间,{column},本方户名,对方账号,对方户名,借贷标志,交易金额,余额" + (",交易流水号" if serial else "")
    lines = [f"{stamp:%Y-%m-%d %H:%M:%S},{own},{holder},{counter},张三,{side},{amount:.2f},{balance:.2f}"
             + (f",{number}" if serial else "") for stamp, counter, side, amount, balance, number in rows]
    return name, "\n".join([head, *lines, ""]).encode()


def _read(cid):
    # The read after the last write may still wait for its turn: do it here.
    account_identity.ensure_all()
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
    cid = make_case("identity short")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy(12)))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy(12)))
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


def test_a_number_that_pays_two_parties_on_the_payer_ledger_tells_no_leg(client, make_case):
    """Advisor's veto: on the payer's own ledger one number pays two parties, so it is a batch number."""
    cid = make_case("identity batch")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    stamp, _, _, amount, _, number = _busy()[0]
    batch = [(stamp, ACCOUNT, "借", amount, Decimal("900.00"), number),
             (stamp, THIRD, "借", amount, Decimal("900.00") - amount, number)]
    register(client, cid, _book("payer.csv", "本方账号", PAYER, batch, holder="张三"))
    joined, held, _ = _read(cid)
    assert joined == {} and held[tuple(sorted((ACCOUNT, CARD)))] == "serial_not_unique"


def test_one_leg_written_with_two_counterparty_numbers_is_one_leg(client, make_case):
    """P3 of the plan: one ledger exported twice, one export naming the counterparty's account and the
    other its card. A table that states the leg twice shows two postings instead."""
    cid = make_case("identity counter")
    rows = _busy(6)
    other = [(stamp, CARD if counter == PAYER else counter, side, amount, balance, number)
             for stamp, counter, side, amount, balance, number in rows]
    register(client, cid, _book("one.csv", "本方账号", ACCOUNT, rows))
    register(client, cid, _book("two.csv", "本方账号", ACCOUNT, other))
    assert _read(cid)[2] == {"records": 2, "legs": 1, "held": 0}
    stamp, _, _, amount, balance, _ = rows[-1]
    batch = [(stamp + timedelta(days=1), counter, "借", amount, balance - amount, "SYN-B-001")
             for counter in (PAYER, THIRD)]
    register(client, cid, _book("batch.csv", "本方账号", ACCOUNT, batch))
    assert _read(cid)[2] == {"records": 4, "legs": 2, "held": 2}
    assert {row["held"] for row in db.q_raw(
        "select held from ledger_leg_folds where case_id=? and held is not null", [cid])} == {"leg_repeats_in_source"}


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
    """Stored only: a failure in this reading leaves the import committed and the case unread."""
    cid = make_case("identity failure")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))

    def broken(case_id):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(account_identity, "_joined", broken)
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["funds"]["observation_count"] == 120
    assert _read(cid)[0] == {} and not db.q_raw("select 1 from ledger_identity_state where case_id=?", [cid])
    monkeypatch.undo()
    assert len(_read(cid)[0]) == 1


def test_a_case_written_before_the_policy_is_read_after_start(client, make_case):
    cid = make_case("identity ensure")
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    before = _read(cid)
    with db.transaction():
        for table in ("ledger_identities", "ledger_identity_pairs", "ledger_leg_folds", "ledger_identity_state"):
            db.x(f"delete from {table} where case_id=?", [cid])
    account_identity.ensure_all()
    assert _read(cid) == before and len(before[0]) == 1
