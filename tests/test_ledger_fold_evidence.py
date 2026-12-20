"""Synthetic ledger controls through preview, commit, ordinary counts and the tracked canvas."""
from datetime import timedelta

import pytest

from app import account_identity, db, same_side_pairs
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_identity import ACCOUNT, CARD, COUNTERS, START, THIRD, _book, _busy
from test_ledger_identity_readers import _canvas


def _check(client, cid, count, observations, amount):
    assert account_identity.wait_idle(30)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert (stats["flows"], stats["funds"]["observation_count"], stats["amount_totals"]) == (
        count, observations, [{"currency": "CNY", "amount": amount}])
    canvas = _canvas(client, cid)
    assert canvas["unread"] is None and sum(edge[2] for edge in canvas["edges"]) == count
    return canvas


def _payment(client, cid, label, peer, reference, *, opening=False, holder="合成乙"):
    rows = ["交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,支付唯一编号"]
    if opening:
        rows.append(f"2026-01-02 09:01:01,{ACCOUNT},合成甲,{COUNTERS[4]},合成丁,贷,1000,1000,CREDIT1")
    rows.append(f"2026-01-02 09:02:01,{ACCOUNT},合成甲,{peer},{holder},借,100,900,{reference}")
    return register(client, cid, (label + ".csv", ("\n".join(rows) + "\n").encode()))


@pytest.mark.parametrize("scope", ["pair", "group"])
def test_a_later_export_cannot_bridge_payments_judged_apart(client, database, make_case, scope):
    cid = make_case()
    _payment(client, cid, "first", COUNTERS[0], "PAY-1-23", opening=True)
    _payment(client, cid, "second", COUNTERS[0], "PAY123")
    before = _check(client, cid, 3, 3, "1200.00")
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [group] = graph["same_side_pending"]
    answer = client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "scope": scope,
        "verdict": "separate", "analysis_revision": graph["analysis_revision"]})
    assert answer.status_code == 200, answer.text
    # The group case has no contrary number on the third row to decide the pair for us.
    third = _payment(client, cid, "third", COUNTERS[1], "OTHER-789" if scope == "pair" else "")
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
            account_identity.ensure_all()
        canvas = _check(client, cid, 4, 4, "1300.00")
        assert {(target, n, amount) for source, target, n, amount in canvas["edges"] if source == ACCOUNT} == {
            (COUNTERS[0], 2, "200.00"), (COUNTERS[1], 1, "100.00")}
        assert db.q_raw("select verdict,scope from same_side_decisions where case_id=?", [cid]) == [
            {"verdict": "separate", "scope": scope}]
        assert not db.q_raw("select id from effective_flows where case_id=? and raw_payee_account<>payee_account", [cid])
    assert withdraw(client, cid, third) == 200
    assert _check(client, cid, 3, 3, "1200.00") == before


@pytest.mark.parametrize("peer,reference,holder", [
    (COUNTERS[1], "OTHER-789", "合成乙"),
    (COUNTERS[1], "", "合成乙"),
    (COUNTERS[1], "PAY123", "合成丙"),
])
def test_prior_balance_alone_never_overrides_another_payee_or_number(client, make_case, peer, reference, holder):
    cid = make_case()
    _payment(client, cid, "first", COUNTERS[0], "PAY123", opening=True)
    _payment(client, cid, "second", peer, reference, holder=holder)
    assert {COUNTERS[0], peer} <= set(_check(client, cid, 3, 3, "1200.00")["nodes"])


def test_original_numbers_on_different_exports_stay_independent_of_the_mapped_serial(client, make_case):
    cid = make_case()
    # Same account in two spellings, same payee, same mapped serial and a closing balance.
    # The independent payment number is the only evidence against counting the two as one.
    for label, own in (("first", ACCOUNT), ("second", "6230-0000-0000-0101")):
        head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号,支付唯一编号"
        opening = f"2026-01-02 09:01:01,{own},合成甲,{COUNTERS[4]},合成丁,贷,1000,1000,TX-1,IN-1\n"
        debit = f"2026-01-02 09:02:01,{own},合成甲,{COUNTERS[0]},合成乙,借,100,900,TX-2,PAY-{label}\n"
        data = head + "\n" + (opening if label == "first" else "") + debit
        register(client, cid, (label + ".csv", data.encode()))
    canvas = _check(client, cid, 3, 3, "1200.00")
    assert (ACCOUNT, COUNTERS[0], 2, "200.00") in canvas["edges"]


@pytest.mark.parametrize("scope", ["pair", "group"])
def test_a_chain_of_folds_respects_a_separation_without_losing_the_legal_joins(monkeypatch, scope):
    apart = same_side_pairs._Apart()
    if scope == "pair":
        apart.add_pair(1, 4, "decision")
    else:
        apart.add_clique("decision", {1: 1, 2: 1, 3: 3, 4: 3})
    folds = [(1, 1), (2, 1), (3, 3), (4, 3)]
    legs = [(2, 2), (3, 2), (5, 5), (6, 5)]
    monkeypatch.setattr(db, "q_raw", lambda *_: [{"flow_id": f, "leg": leg} for f, leg in legs])
    assert sorted(same_side_pairs._with_ledger_legs(1, folds, apart)) == folds + [(5, 5), (6, 5)]


def test_independent_counterparty_books_overrule_one_serial_and_one_name(client, make_case):
    cid = make_case()
    first, peer, *facts = _busy(6)[1]
    register(client, cid, _book("one.csv", "本方账号", ACCOUNT, _busy(6)))
    register(client, cid, _book("two.csv", "本方账号", ACCOUNT, [(first, THIRD, *facts)]))
    _check(client, cid, 6, 7, "427.00")
    for i, account in enumerate((peer, THIRD)):
        rows = [(START + timedelta(days=i + 2), COUNTERS[3], "贷", 10 + i, 100 + i, f"SYN-P{i}")]
        last = register(client, cid, _book(f"peer-{i}.csv", "本方账号", account, rows, holder="张三"))
    canvas = _check(client, cid, 9, 9, "498.00")
    assert {(ACCOUNT, key, 1, "50.00") for key in (peer, THIRD)} <= set(canvas["edges"])
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 7, 8, "437.00")


@pytest.mark.parametrize("other,printed", [(1070, True), (970, False)])
def test_mixed_precision_repeated_print_needs_a_running_balance_not_just_the_net(client, make_case, other, printed):
    cid = make_case()
    rows = ["交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额"]
    for i, (clock, direction, amount, balance) in enumerate([
            ("09:00:07", "贷", 1000, 1000), ("10:00", "贷", 100, 1100), ("10:00", "贷", 100, 1100),
            ("10:00:30", "借", 30, other), ("11:00:05", "借", 10, 1060)]):
        rows.append(f"2026-01-03 {clock},{ACCOUNT},合成甲,{COUNTERS[i]},合成乙,{direction},{amount},{balance}")
    register(client, cid, ("printed.csv", ("\n".join(rows) + "\n").encode()))
    _check(client, cid, 4 if printed else 5, 5, "1140.00" if printed else "1240.00")


@pytest.mark.parametrize("time,reverse", [("10:00", False), ("10:00", True), ("", True), ("10:00:04", False)])
def test_a_return_inside_the_written_time_can_separate_two_debits(client, database, make_case, time, reverse):
    cid = make_case()
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额"
    # Same holder throughout, so the balance and the original precision have to decide.
    end = "10:00:52" if time == "10:00:04" else time
    entries = [("09:00:07", "贷", 1100, 1100), (time, "借", 100, 1000), ("10:00:30", "贷", 100, 1100),
               (end, "借", 100, 1000), ("11:00:05", "借", 20, 980)]
    rows = [f"{('2026-01-03 ' + t).strip()},{ACCOUNT},合成甲,{COUNTERS[i]},合成乙,{side},{value},{balance}"
            for i, (t, side, value, balance) in enumerate(entries)]
    register(client, cid, ("returns.csv", "\n".join([head, *(rows[::-1] if reverse else rows), ""]).encode()))
    before = _check(client, cid, 5, 5, "1420.00")
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, 5, 5, "1420.00") == before


@pytest.mark.parametrize("column,numbers,joined", [
    ("凭证号", None, False), ("交易流水号", [f"{i:08d}" for i in range(1, 7)], False),
    ("交易流水号", ["78169265", "57293819", "83467510", "57293819", "45093915", "78103451"], False),
    ("交易流水号", ["78169265", "57293819", "83467510", "91782530", "45093915", "78103451"], True),
])
def test_three_debits_need_original_unique_transaction_serials(client, make_case, column, numbers, joined):
    cid = make_case()
    rows = _busy(6)
    if numbers:
        rows = [(*row[:-1], number) for row, number in zip(rows, numbers)]
    for key in (ACCOUNT, THIRD):
        name, data = _book(key + ".csv", "本方账号", key, rows)
        last = register(client, cid, (name, data.replace("交易流水号".encode(), column.encode())))
    _check(client, cid, 6 if joined else 12, 12, "427.00" if joined else "854.00")
    [pair] = db.q_raw("select verdict,detail from standing_ledger_identity_pairs where case_id=?", [cid])
    assert (pair["verdict"] == "same") == pair["detail"].endswith(" bar=issued") == joined
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 6, 6, "427.00")


@pytest.mark.parametrize("conflict", [True, False])
def test_a_separately_mapped_voucher_can_contradict_the_shared_transaction_serial(client, make_case, conflict):
    from test_folder_evidence import accepted, account, table, transaction

    cid = make_case()
    bank = "Synthetic bank"
    for side in ("A", "B"):
        own, request = "SYN-BOOK-" + side, "SYN-REQUEST-" + side
        rows = [transaction(交易账号=own, 交易卡号="", 交易时间=str(stamp), 交易金额=f"{amount:.2f}",
                            交易余额=f"{balance:.2f}", 收付标志="进" if direction == "贷" else "出",
                            交易对手账卡号=counter, 交易流水号=serial,
                            凭证号=f"SYN-V-{side if conflict and i == 1 else 'shared'}-{i}")
                for i, (stamp, counter, direction, amount, balance, serial) in enumerate(_busy(6))]
        accepted(client, cid, [
            (f"root/{request}/{bank}交易明细信息.csv", table("transaction", rows)),
            ("manifest.csv", table("task", [{"请求单号": request, "银行名称": bank}])),
            (f"root/{request}/{bank}账户信息.csv", table("account", [account(number=own, card="", bank=bank)])),
        ], zipped=True)
    _check(client, cid, 12 if conflict else 6, 12, "854.00" if conflict else "427.00")


def test_withdrawing_the_serial_column_leaves_only_the_voucher_support(client, make_case, monkeypatch):
    cid = make_case()
    left = _book("left.csv", "本方账号", ACCOUNT, _busy(6))
    numbered = register(client, cid, left)
    register(client, cid, _book("right.csv", "本方账号", THIRD, _busy(6)))
    register(client, cid, ("voucher.csv", left[1].replace("交易流水号".encode(), "凭证号".encode())))
    _check(client, cid, 6, 12, "427.00")
    # Keep the background reader waiting: the old conclusion must already be hidden.
    with monkeypatch.context() as patch:
        patch.setattr(account_identity, "_read", lambda case_id: None)
        assert withdraw(client, cid, numbered) == 200 and account_identity.wait_idle(30)
        assert account_identity.unread(cid) == "pending"
        stats = client.get(f"/api/v1/cases/{cid}/stats").json()
        assert (stats["flows"], stats["amount_totals"]) == (12, [{"currency": "CNY", "amount": "854.00"}])
    account_identity.ensure_all()
    _check(client, cid, 12, 12, "854.00")


@pytest.mark.parametrize("conflict,reverse", [(True, False), (True, True), (False, True)])
def test_a_masked_middle_export_cannot_join_incompatible_holders(client, make_case, conflict, reverse):
    cid = make_case()
    rows = [(START + timedelta(days=0 if i < 6 else 1 if i == 6 else 2, minutes=i), *row[1:])
            for i, row in enumerate(_busy(13))]
    books = [(ACCOUNT, rows[:7], "合成甲"), (THIRD, rows[6:], "合成乙" if conflict else "合成甲"),
             (CARD, rows, "合成*")]
    for key, entries, holder in books[::-1] if reverse else books:
        source = register(client, cid, _book(key + ".csv", "本方账号", key, entries, holder=holder))
        if key == CARD:
            middle = source
    canvas = _check(client, cid, 27 if conflict else 13, 27, "2573.00" if conflict else "1229.00")
    assert len({ACCOUNT, CARD, THIRD} & set(canvas["nodes"])) == (3 if conflict else 1)
    assert withdraw(client, cid, middle) == 200
    assert {ACCOUNT, THIRD} <= set(_check(client, cid, 14, 14, "1344.00")["nodes"])
