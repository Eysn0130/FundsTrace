"""Every coinciding pair of a case is compared, however many rows the case holds.

A look at the original rows used to end the reading of the case's records early, without an error: the pairs after it
were never compared and stayed two accounts. Synthetic rows only.
"""
from datetime import timedelta
from decimal import Decimal

import pytest

from app import account_identity, db, same_side_pairs
from app.services import import_reprints

from test_cross_source_support import register
from test_ledger_fold_evidence import _check
from test_ledger_identity import _busy
from test_ledger_identity_copies import _verdicts
from test_ledger_identity_listed import _rows, _table

COUPLES = 6


def _couples(count):
    """``count`` books, each under two own numbers and at days of its own: ``[(numbers, rows)]``."""
    return [((f"62220200000{turn}0011", f"62220200000{turn}0029"),
             [(stamp + timedelta(minutes=17 * turn), counter, side, amount + turn, balance + 1000 * turn, f"{serial}-{turn}")
              for stamp, counter, side, amount, balance, serial in _busy(300)]) for turn in range(count)]


@pytest.mark.parametrize("files", ["one table", "a file each"])
def test_every_couple_is_compared_after_a_look_at_the_originals(client, make_case, files):
    """The books whose balance never moves are told by their original rows; every other couple has to be read on."""
    cid, couples = make_case(), _couples(COUPLES)
    # The balance of every other book never moves: only its original rows, cell for cell, show it is one.
    listed = [(numbers, _rows(rows, still=turn % 2 == 0)) for turn, (numbers, rows) in enumerate(couples)]
    if files == "one table":
        register(client, cid, _table("listed.csv", [(own, cells) for numbers, cells in listed for own in numbers]))
    else:
        for turn, (numbers, cells) in enumerate(listed):
            register(client, cid, _table(f"listed-{turn}.csv", [(own, cells) for own in numbers]))
    rows = [row for _, book in couples for row in book]
    canvas = _check(client, cid, len(rows), 2 * len(rows), f"{sum((row[3] for row in rows), Decimal()):.2f}")
    verdicts = _verdicts(cid)
    for numbers, _ in couples:
        assert verdicts[numbers] == "same" and len(set(numbers) & set(canvas["nodes"])) == 1


@pytest.mark.parametrize("first", ["6222020", "6222029"], ids=["compared before", "compared after"])
def test_an_unrelated_file_takes_no_link_away(client, make_case, first):
    """More rows than one batch of the reader, then a file of other books: every pair found before stands, and the
    new file's as well."""
    cid, couples = make_case(), _couples(4)
    register(client, cid, _table("listed.csv", [(own, _rows(rows, still=turn % 2 == 0)) for turn, (numbers, rows) in enumerate(couples) for own in numbers]))
    before = _verdicts(cid)
    links = db.q_raw("select member,ledger from standing_ledger_identities where case_id=? order by 1", [cid])
    assert sum(2 * len(rows) for _, rows in couples) > 2048 and len(links) == len(couples)
    other = [(stamp + timedelta(minutes=17 * 9), counter, side, amount + 9, balance + 9000, f"{serial}-9")
             for stamp, counter, side, amount, balance, serial in _busy(1200)]
    register(client, cid, _table("other.csv", [(own, _rows(other, still=True)) for own in (first + "00090011", first + "00090029")]))
    after = _verdicts(cid)
    assert before.items() <= after.items() and after[first + "00090011", first + "00090029"] == "same"
    assert account_identity.unread(cid) is None
    now = db.q_raw("select member,ledger from standing_ledger_identities where case_id=? order by 1", [cid])
    assert len(now) == len(links) + 1 and all(link in now for link in links)
    rows = [row for _, book in couples for row in book] + other
    _check(client, cid, len(rows), 2 * len(rows), f"{sum((row[3] for row in rows), Decimal()):.2f}")


def test_reading_on_after_another_statement_is_an_error_not_an_end(client):
    with pytest.raises(RuntimeError, match="another statement"):
        with db.raw_rows("select * from range(3000)") as rows:
            for number, _ in enumerate(rows):
                if number == 10:
                    db.q_raw("select 1")
    with db.raw_rows("select * from range(3000)") as rows:
        assert sum(1 for _ in rows) == 3000


def test_a_comparison_that_breaks_off_is_said_and_keeps_no_smaller_result(client, make_case, monkeypatch):
    """The reading fails where it looks at the original rows: the links of before stand, and the case says so."""
    cid, couples = make_case(), _couples(2)
    listed = [_table(f"listed-{turn}.csv", [(own, _rows(rows, still=True)) for own in numbers]) for turn, (numbers, rows) in enumerate(couples)]
    register(client, cid, listed[0])
    links = db.q_raw("select member,ledger from standing_ledger_identities where case_id=?", [cid])
    assert len(links) == 1 and account_identity.unread(cid) is None

    def broken(*_args):
        raise RuntimeError("another statement ended an open read of rows")
    monkeypatch.setattr(import_reprints, "beside_own_number", broken)
    register(client, cid, listed[1])
    assert account_identity.wait_idle(120) and account_identity.unread(cid) == "failed"
    assert db.q_raw("select member,ledger from standing_ledger_identities where case_id=?", [cid]) == links


def test_one_couple_that_cannot_be_compared_leaves_the_others_compared_and_the_case_marked(client, make_case, monkeypatch):
    """An error in the comparison of one couple: the other books count once, its own rows are asked, and every file waits to
    be checked again until a later reading ends."""
    cid, couples = make_case(), [(numbers, rows[:120]) for numbers, rows in _couples(3)]
    compare = account_identity._copies_unpaired

    def broken(ours, theirs, *args, **options):
        if ours[0].serial.endswith("-1"):
            raise KeyError("synthetic")
        return compare(ours, theirs, *args, **options)
    monkeypatch.setattr(account_identity, "_copies_unpaired", broken)
    for turn, (numbers, rows) in enumerate(couples):
        for own in numbers:
            register(client, cid, _table(f"{own}.csv", [(own, _rows(rows))]))

    def state():
        assert account_identity.wait_idle(120)
        response = client.get(f"/api/v1/cases/{cid}/stats")
        assert response.status_code == 200, response.text
        stats = response.json()
        joined = {row["member"][-5] for row in db.q_raw("select member from standing_ledger_identities where case_id=?", [cid])}
        return joined, account_identity.unread(int(cid)), stats["flows"], stats.get("unjudged_files", 0)
    assert state() == ({"0", "2"}, "failed", 480, 6)
    assert _verdicts(cid)[couples[1][0]] == account_identity.BROKEN
    assert same_side_pairs.undecided_count(int(cid)) == 120
    monkeypatch.setattr(account_identity, "_copies_unpaired", compare)
    with db.transaction():
        account_identity.read_later(int(cid))
    assert state() == ({"0", "1", "2"}, None, 360, 0)
