"""Synthetic statement copies through preview, commit and the ordinary case readers."""
from decimal import Decimal
import re

import pytest

from app import account_identity, db
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, THIRD, _book, _busy, _total
from test_ledger_identity_readers import _exported


def _renumbered(data, row, number):
    """A synthetic book whose posting ``row`` bears ``number``."""
    old = _busy(row + 1)[row][5].encode()
    assert data.count(old) == 1
    return data.replace(old, number.encode())


@pytest.mark.parametrize("first,second,index,replacement,joined", [
    ("交易流水号", "交易流水号", 1, "DIFFERENT-999", False),
    ("交易流水号", "交易流水号", 2, "DIFFERENT-999", False),
    ("交易流水号", "交易流水号", 1, "syn-l20308920", True),
    ("凭证号", "凭证号", 1, "VOUCHER-999", True),
    ("交易流水号", "凭证号", 1, "VOUCHER-999", True),
])
def test_one_number_in_a_hundred(client, database, make_case, first, second, index, replacement, joined):
    cid = make_case()
    # Both sides bracket the 50.00 debit and the 63.00 credit with exact
    # balance links. Neither explains away two different transaction IDs.
    original = _busy(index + 1)[index][5]
    disputed = []
    for key, heading in ((ACCOUNT, first), (THIRD, second)):
        name, data = _book(key + ".csv", "本方账号", key, _busy(100))
        data = data.replace("交易流水号".encode(), heading.encode())
        if key == THIRD:
            data = _renumbered(data, index, replacement)
        last = register(client, cid, (name, data))
        disputed.append([str(last["rows"][index + 2]["flow_id"])])
    count, amount = (100, _total(_busy(100))) if joined else (200, _total(_busy(100), 2))
    before = _check(client, cid, count, 200, amount)
    [pair] = db.q_raw("select verdict,shared,detail from standing_ledger_identity_pairs where case_id=?", [cid])
    assert (pair["verdict"], pair["shared"]) == ("same" if joined else "number_differs", 99)
    if joined:
        assert "rows=99" in pair["detail"].split()
    else:
        assert {ACCOUNT, THIRD} <= before["marks"].keys()
        review = client.get("/api/graph/possible-repeats", params={
            "case_id": cid, "account": ACCOUNT, "other": THIRD}).raise_for_status().json()
        assert review["total"] == 100 and disputed in review["pairs"]
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, count, 200, amount) == before
    exported = _exported(client, cid)
    assert (len(exported), sum(Decimal(row[4]) for row in exported)) == (count, Decimal(amount))
    if not joined:
        assert {row[1] for row in exported} >= {original, replacement}
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 100, 100, _total(_busy(100)))


@pytest.mark.parametrize("rows", [100, 513])
@pytest.mark.parametrize("other,joined", [("{}", True), ("9{}", False)])
def test_the_leading_zeros_one_export_drops_are_no_other_number(client, database, make_case, rows, other, joined):
    """Two exports of one book under two spellings of its account: a few of the numbers begin with zeros, which the
    shorter one drops. The number alone proves nothing, the balances around the row do."""
    cid = make_case()
    for key, held in ((ACCOUNT, _busy(rows)[:rows * 7 // 10]), (THIRD, _busy(rows))):
        name, data = _book(key + ".csv", "本方账号", key, held)

        def number(found, key=key):
            index = int(found[1])
            if index % 30 != 7:
                return f"41{index:09d}"
            return f"{index:011d}" if key == THIRD else other.format(index)
        last = register(client, cid, (name, re.sub(r"SYN-L-(\d+)", number, data.decode()).encode()))
    stated = rows + rows * 7 // 10
    if joined:
        _check(client, cid, rows, stated, _total(_busy(rows)))
    else:
        _check(client, cid, stated, stated, f"{Decimal(_total(_busy(rows))) + Decimal(_total(_busy(rows)[:rows * 7 // 10])):.2f}")
    [pair] = db.q_raw("select verdict from standing_ledger_identity_pairs where case_id=?", [cid])
    assert pair["verdict"] == ("same" if joined else "number_differs")
    assert withdraw(client, cid, last) == 200
    _check(client, cid, rows * 7 // 10, rows * 7 // 10, _total(_busy(rows)[:rows * 7 // 10]))


def test_independent_account_spelling_does_not_fold_disputed_debit(client, database, make_case):
    cid = make_case()
    ids = set()
    for key in (ACCOUNT, "6230-0000-0000-0101"):
        name, data = _book(key + ".csv", "本方账号", key, _busy(100))
        if key != ACCOUNT:
            data = _renumbered(data, 1, "DIFFERENT-999")
        last = register(client, cid, (name, data))
        ids.add(str(last["rows"][3]["flow_id"]))
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
            account_identity.ensure_all()
        # One known account, 99 proven duplicates and two disputed 50.00 debits.
        canvas = _check(client, cid, 101, 200, _total(_busy(100) + _busy(100)[1:2]))
        assert ACCOUNT in canvas["nodes"] and "6230-0000-0000-0101" not in canvas["nodes"]
        review = client.get("/api/graph/possible-repeats", params={
            "case_id": cid, "account": ACCOUNT}).raise_for_status().json()
        assert any(set(group["ids"]) == ids for group in review["groups"])
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 100, 100, _total(_busy(100)))


def test_a_voucher_difference_needs_independent_balance_links(client, make_case):
    cid = make_case()
    rows = _busy(100)
    # Both print the same impossible balance on the 50.00 debit. There
    # are still 98 consecutive matching rows after it.
    rows[1] = (*rows[1][:4], Decimal("19000.00"), rows[1][5])
    for key in (ACCOUNT, THIRD):
        name, data = _book(key + ".csv", "本方账号", key, rows)
        data = data.replace("交易流水号".encode(), "凭证号".encode())
        if key == THIRD:
            data = _renumbered(data, 1, "VOUCHER-999")
        register(client, cid, (name, data))
    _check(client, cid, 200, 200, _total(rows, 2))


def test_a_repeated_bank_number_in_two_spellings_is_not_two_unique_debits(client, make_case):
    cid = make_case()
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, _busy(6))
        register(client, cid, (name, _renumbered(data, 3, _busy(2)[1][5].replace("-", "").lower())))
    _check(client, cid, 12, 12, "854.00")


@pytest.mark.parametrize("reverse", [False, True])
def test_a_spelling_alias_must_not_fold_conflicting_holders(client, database, make_case, reverse):
    """One whole number is one account however it is split (2026-12-03). Its two books name two holders on five rows:
    those count in both, and the account asks about them. The sixth names one holder, one number and one balance: it is
    one payment (ruling of 2026-12-26), so 11 rows of 12 count."""
    cid = make_case()
    alias = "6230-0000-0000-0101"
    first = _book("a.csv", "本方账号", ACCOUNT, _busy(6), holder="合成甲")
    name, data = _book("b.csv", "本方账号", alias, _busy(6), holder="合成甲")
    second = (name, data.replace("合成甲".encode(), "合成乙".encode(), 5))
    for book in ((second, first) if reverse else (first, second)):
        last = register(client, cid, book)
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
            account_identity.ensure_all()
        canvas = _check(client, cid, 11, 12, "752.00")
        assert ACCOUNT in canvas["nodes"] and alias not in canvas["nodes"]
        assert {number: mark["legs"] for number, mark in canvas["marks"].items()} == {ACCOUNT: 6}
        assert db.q_raw("select raw,account from account_spellings where case_id=?", [cid]) == [{"raw": alias, "account": ACCOUNT}]
    assert withdraw(client, cid, last) == 200
    remaining = _check(client, cid, 6, 6, "427.00")
    assert set(remaining["nodes"]) & {ACCOUNT, alias} == {alias if reverse else ACCOUNT}
    assert not db.q_raw("select raw from account_spelling_matches where case_id=?", [cid])


@pytest.mark.parametrize("first,other,last_name,joined", [
    ("合成甲", "合成乙", "合成甲", False),
    ("合成*", "合成乙", "合成甲", False),
    ("合成甲（上海）", "合成甲（北京）", "合成甲", False),
    ("ＡＢ 商贸", "ab商贸（借记卡）", "AB商贸", True),
    ("李四", "李*", "李 四", True),
])
def test_one_compatible_name_does_not_cancel_a_holder_conflict(
        client, database, make_case, first, other, last_name, joined):
    cid = make_case()
    rows = _busy(60)
    register(client, cid, _book("a.csv", "本方账号", ACCOUNT, rows, holder=first))
    name, data = _book("b.csv", "本方账号", THIRD, rows, holder=last_name)
    last = register(client, cid, (name, data.replace(last_name.encode(), other.encode(), 5)))
    count, amount = (60, _total(rows)) if joined else (120, _total(rows, 2))
    before = _check(client, cid, count, 120, amount)
    assert db.q_raw("select verdict from standing_ledger_identity_pairs where case_id=?", [cid]) == [
        {"verdict": "same" if joined else "names_differ"}]
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, count, 120, amount) == before
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 60, 60, _total(rows))


def test_a_late_holder_conflict_retracts_only_the_unsupported_spelling(client, database, make_case):
    cid = make_case()
    alias = "6230-0000-0000-0101"
    for number in (ACCOUNT, alias):
        register(client, cid, _book(number + ".csv", "本方账号", number, _busy(6), holder="合成甲"))
    before = _check(client, cid, 6, 12, "427.00")
    assert ACCOUNT in before["nodes"] and alias not in before["nodes"]
    # An extra 115.00 credit on the decorated number names another holder.
    last = register(client, cid, _book("late.csv", "本方账号", alias, _busy(7)[6:], holder="合成乙"))
    # One complete account, number and balance: the six stay one payment each though the numbers no longer join.
    split = _check(client, cid, 7, 13, "542.00")
    assert {number: mark["legs"] for number, mark in split["marks"].items()} == {ACCOUNT: 6}
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, 7, 13, "542.00") == split
    assert withdraw(client, cid, last) == 200
    assert _check(client, cid, 6, 12, "427.00") == before
