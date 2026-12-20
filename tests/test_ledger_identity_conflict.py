"""Synthetic statement copies through preview, commit and the ordinary case readers."""
from decimal import Decimal

import pytest

from app import account_identity, db
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, THIRD, _book, _busy
from test_ledger_identity_readers import _exported


@pytest.mark.parametrize("first,second,index,replacement,joined", [
    ("交易流水号", "交易流水号", 1, "DIFFERENT-999", False),
    ("交易流水号", "交易流水号", 2, "DIFFERENT-999", False),
    ("交易流水号", "交易流水号", 1, "syn-l001", True),
    ("凭证号", "凭证号", 1, "VOUCHER-999", True),
    ("交易流水号", "凭证号", 1, "VOUCHER-999", True),
])
def test_one_number_in_a_hundred(client, database, make_case, first, second, index, replacement, joined):
    cid = make_case()
    # Both sides bracket the 50.00 debit and the 63.00 credit with exact
    # balance links. Neither explains away two different transaction IDs.
    original = f"SYN-L-{index:03d}"
    disputed = []
    for key, heading in ((ACCOUNT, first), (THIRD, second)):
        name, data = _book(key + ".csv", "本方账号", key, _busy(100))
        data = data.replace("交易流水号".encode(), heading.encode())
        if key == THIRD:
            data = data.replace(original.encode(), replacement.encode())
        last = register(client, cid, (name, data))
        disputed.append([str(last["rows"][index + 2]["flow_id"])])
    count, amount = (100, "10260.00") if joined else (200, "20520.00")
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
    _check(client, cid, 100, 100, "10260.00")


def test_independent_account_spelling_does_not_fold_disputed_debit(client, database, make_case):
    cid = make_case()
    ids = set()
    for key in (ACCOUNT, "6230-0000-0000-0101"):
        name, data = _book(key + ".csv", "本方账号", key, _busy(100))
        if key != ACCOUNT:
            data = data.replace(b"SYN-L-001", b"DIFFERENT-999")
        last = register(client, cid, (name, data))
        ids.add(str(last["rows"][3]["flow_id"]))
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
            account_identity.ensure_all()
        # One known account, 99 proven duplicates and two disputed 50.00 debits.
        canvas = _check(client, cid, 101, 200, "10310.00")
        assert ACCOUNT in canvas["nodes"] and "6230-0000-0000-0101" not in canvas["nodes"]
        review = client.get("/api/graph/possible-repeats", params={
            "case_id": cid, "account": ACCOUNT}).raise_for_status().json()
        assert any(set(group["ids"]) == ids for group in review["groups"])
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 100, 100, "10260.00")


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
            data = data.replace(b"SYN-L-001", b"VOUCHER-999")
        register(client, cid, (name, data))
    _check(client, cid, 200, 200, "20520.00")


def test_a_repeated_bank_number_in_two_spellings_is_not_two_unique_debits(client, make_case):
    cid = make_case()
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, _busy(6))
        register(client, cid, (name, data.replace(b"SYN-L-003", b"syn-l001")))
    _check(client, cid, 12, 12, "854.00")


@pytest.mark.parametrize("reverse", [False, True])
def test_a_spelling_alias_must_not_fold_conflicting_holders(client, database, make_case, reverse):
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
        canvas = _check(client, cid, 12, 12, "854.00")
        assert {ACCOUNT, alias} <= set(canvas["nodes"])
        assert set(canvas["marks"]) == {ACCOUNT, alias}
        assert not db.q_raw("select raw from account_spellings where case_id=?", [cid])
        assert {(row["raw"], row["account"]) for row in db.q_raw(
            "select raw, account from account_spelling_matches where case_id=?", [cid])} == {
                (ACCOUNT, alias), (alias, ACCOUNT)}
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
    register(client, cid, _book("a.csv", "本方账号", ACCOUNT, _busy(6), holder=first))
    name, data = _book("b.csv", "本方账号", THIRD, _busy(6), holder=last_name)
    last = register(client, cid, (name, data.replace(last_name.encode(), other.encode(), 5)))
    count, amount = (6, "427.00") if joined else (12, "854.00")
    before = _check(client, cid, count, 12, amount)
    assert db.q_raw("select verdict from standing_ledger_identity_pairs where case_id=?", [cid]) == [
        {"verdict": "same" if joined else "names_differ"}]
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, count, 12, amount) == before
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 6, 6, "427.00")


def test_a_late_holder_conflict_retracts_only_the_unsupported_spelling(client, database, make_case):
    cid = make_case()
    alias = "6230-0000-0000-0101"
    for number in (ACCOUNT, alias):
        register(client, cid, _book(number + ".csv", "本方账号", number, _busy(6), holder="合成甲"))
    before = _check(client, cid, 6, 12, "427.00")
    assert ACCOUNT in before["nodes"] and alias not in before["nodes"]
    # An extra 115.00 credit on the decorated number names another holder.
    last = register(client, cid, _book("late.csv", "本方账号", alias, _busy(7)[6:], holder="合成乙"))
    split = _check(client, cid, 13, 13, "969.00")
    assert {ACCOUNT, alias} <= split["marks"].keys()
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, 13, 13, "969.00") == split
    assert withdraw(client, cid, last) == 200
    assert _check(client, cid, 6, 12, "427.00") == before


def test_a_stored_conflicting_spelling_is_retired_before_first_read(client, database, make_case, monkeypatch):
    from app import account_keys

    cid = make_case()
    alias = "6230-0000-0000-0101"
    # Seed the prior spelling rule, including its downstream projections.
    # The ledger policy itself is current and cannot trigger a replay.
    with monkeypatch.context() as old:
        old.setattr(account_keys, "_clusters", lambda names: [sorted(names)])
        register(client, cid, _book("a.csv", "本方账号", ACCOUNT, _busy(6), holder="合成甲"))
        name, data = _book("b.csv", "本方账号", alias, _busy(6), holder="合成甲")
        register(client, cid, (name, data.replace("合成甲".encode(), "合成乙".encode(), 5)))
        assert alias not in _check(client, cid, 12, 12, "854.00")["nodes"]
        assert account_keys.mapping(cid) == {alias: ACCOUNT}

    def graph(case_id=cid):
        return client.get("/api/graph", params={"case_id": case_id}).raise_for_status().json()

    other = make_case("same spellings, compatible holders")
    for number in (ACCOUNT, alias):
        register(client, other, _book(number + ".csv", "本方账号", number, _busy(6), holder="合成甲"))
    intact = _check(client, other, 6, 12, "427.00")
    assert alias not in intact["nodes"]
    intact_revision = graph(other)["analysis_revision"]
    old_revision = graph()["analysis_revision"]
    cold_reopen(database)
    first = graph()
    assert first["analysis_revision"] != old_revision
    assert {ACCOUNT, alias} <= {node["account"] for node in first["nodes"]}
    assert not db.q_raw("select raw from account_spellings where case_id=?", [cid])
    account_identity.ensure_all()
    after = _check(client, cid, 12, 12, "854.00")
    assert {ACCOUNT, alias} <= after["marks"].keys()
    revision = graph()["analysis_revision"]
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, 12, 12, "854.00") == after
    assert graph()["analysis_revision"] == revision
    assert _check(client, other, 6, 12, "427.00") == intact
    assert graph(other)["analysis_revision"] == intact_revision
