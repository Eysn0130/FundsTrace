"""Synthetic ledger controls through preview, commit, ordinary counts and the tracked canvas."""
from datetime import timedelta
from decimal import Decimal

import pytest

from app import account_identity, db, same_side_pairs
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_identity import ACCOUNT, CARD, COUNTERS, START, THIRD, _book, _busy, _total
from test_ledger_identity_readers import _canvas


def _check(client, cid, count, observations, amount, *, alone=0):
    """``alone``: how many of the payments stand on their own account only."""
    assert account_identity.wait_idle(30)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert (stats["flows"], stats["funds"]["observation_count"], stats["amount_totals"]) == (
        count, observations, [{"currency": "CNY", "amount": amount}])
    canvas = _canvas(client, cid)
    assert canvas["unread"] is None and canvas["undrawn"] == 0
    assert (sum(edge[2] for edge in canvas["edges"]), sum(line[2] for line in canvas["alone"])) == (count - alone, alone)
    assert sum(Decimal(item[3]) for item in (*canvas["edges"], *canvas["alone"])) == Decimal(amount)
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
    _payment(client, cid, "first", COUNTERS[0], "PAY-456", opening=True)
    _payment(client, cid, "second", COUNTERS[0], "PAY123")
    before = _check(client, cid, 3, 3, "1200.00")
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [group] = graph["same_side_pending"]
    assert same_side_pairs.undecided_count(int(cid)) == 1
    answer = client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "scope": scope,
        "verdict": "separate", "analysis_revision": graph["analysis_revision"]})
    assert answer.status_code == 200, answer.text
    # The numbers differ, so both count without the answer too: what the answer does is close the question.
    assert same_side_pairs.undecided_count(int(cid)) == 0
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
        # The answer stands. The third payment's other number beside the same balance is a question of its own (row 1).
        judged = {frozenset((row["left_id"], row["right_id"])): row["judged"] for row in db.q_raw(
            "select left_id,right_id,judged from same_side_group_pairs where case_id=?", [cid])}
        assert judged.pop(frozenset(map(int, group["member_ids"]))) == "separate"
        assert list(judged.values()) == ([None, None] if scope == "pair" else [])
        assert same_side_pairs.undecided_count(int(cid)) == (1 if scope == "pair" else 0)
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
        number = "PAY-100001" if label == "first" else "PAY-200002"
        debit = f"2026-01-02 09:02:01,{own},合成甲,{COUNTERS[0]},合成乙,借,100,900,TX-2,{number}\n"
        data = head + "\n" + (opening if label == "first" else "") + debit
        register(client, cid, (label + ".csv", data.encode()))
    canvas = _check(client, cid, 3, 3, "1200.00")
    assert (ACCOUNT, COUNTERS[0], 2, "200.00") in canvas["edges"]
    assert same_side_pairs.undecided_count(int(cid)) == 1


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


def test_one_number_and_balance_are_one_posting_whichever_counterparty_is_written(client, make_case):
    """The own account moved once: its number, second, amount and balance are one (ruling of 2026-12-24). A book the
    case holds of either counterparty does not make it two; with a book of both, no counterparty is chosen."""
    cid = make_case()
    first, peer, *facts = _busy(6)[1]
    register(client, cid, _book("one.csv", "本方账号", ACCOUNT, _busy(6)))
    register(client, cid, _book("two.csv", "本方账号", ACCOUNT, [(first, THIRD, *facts)]))
    _check(client, cid, 6, 6, "427.00")
    for i, account in enumerate((peer, THIRD)):
        rows = [(START + timedelta(days=i + 2), COUNTERS[3], "贷", 10 + i, 100 + i, f"SYN-P{i}")]
        last = register(client, cid, _book(f"peer-{i}.csv", "本方账号", account, rows, holder="张三"))
        if account == peer:
            drawn = _check(client, cid, 7, 7, "437.00")
            assert (ACCOUNT, peer, 1, "50.00") in drawn["edges"]
    # Both written numbers are now own accounts of this case, so neither is chosen (docs/import-lifecycle.md, the other party
    # from the copies): the payment still counts, in the account's own subtotal without a party, and is asked about there.
    assert account_identity.wait_idle(30)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert (stats["flows"], stats["amount_totals"]) == (8, [{"currency": "CNY", "amount": "448.00"}])
    canvas = _canvas(client, cid)
    assert sum(edge[2] for edge in canvas["edges"]) == 7 and not any(
        edge[0] == ACCOUNT and edge[1] in (peer, THIRD) for edge in canvas["edges"])
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [node] = [node for node in graph["nodes"] if node["account"] == ACCOUNT]
    [aside] = node["terminal_subtotals"]
    assert (aside["direction"], aside["cnt"], aside["total"], len(aside["trace_anchors"])) == ("out", 1, "50.00", 1)
    assert withdraw(client, cid, last) == 200
    assert _check(client, cid, 7, 7, "437.00") == drawn


@pytest.mark.parametrize("other,masked,printed", [(1070, True, True), (970, True, False), (1070, False, False)])
def test_mixed_precision_repeated_print_needs_a_running_balance_not_just_the_net(client, make_case, other, masked, printed):
    """The second row writes the number of the same counterparty masked. Another complete number is another party,
    whatever the balances say (ruling of 2026-12-26)."""
    cid = make_case()
    others = list(COUNTERS)
    if masked:
        others[2] = f"{COUNTERS[1][:6]}{'*' * (len(COUNTERS[1]) - 10)}{COUNTERS[1][-4:]}"
    rows = ["交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额"]
    for i, (clock, direction, amount, balance) in enumerate([
            ("09:00:07", "贷", 1000, 1000), ("10:00", "贷", 100, 1100), ("10:00", "贷", 100, 1100),
            ("10:00:30", "借", 30, other), ("11:00:05", "借", 10, 1060)]):
        rows.append(f"2026-01-03 {clock},{ACCOUNT},合成甲,{others[i]},合成乙,{direction},{amount},{balance}")
    register(client, cid, ("printed.csv", ("\n".join(rows) + "\n").encode()))
    canvas = _check(client, cid, 4 if printed else 5, 5, "1140.00" if printed else "1240.00")
    assert sum(mark["legs"] for mark in canvas["marks"].values()) == (0 if printed else 1), canvas["marks"]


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


@pytest.mark.parametrize("column,numbers", [
    ("凭证号", None), ("交易流水号", [f"{i:08d}" for i in range(1, 7)]),
    ("交易流水号", ["78169265", "57293819", "83467510", "57293819", "45093915", "78103451"]),
    ("交易流水号", ["78169265", "57293819", "83467510", "91782530", "45093915", "78103451"]),
])
def test_equal_transaction_serials_join_no_short_books(client, make_case, column, numbers):
    """Three debits under equal serials joined two accounts that one batch pays and sweeps (review of
    2026-12-24). Whatever the numbers, six rows alike are shown as a possible repeat and counted as written."""
    cid = make_case()
    rows = _busy(6)
    if numbers:
        rows = [(*row[:-1], number) for row, number in zip(rows, numbers)]
    for key in (ACCOUNT, THIRD):
        name, data = _book(key + ".csv", "本方账号", key, rows)
        last = register(client, cid, (name, data.replace("交易流水号".encode(), column.encode())))
    canvas = _check(client, cid, 12, 12, "854.00")
    assert {ACCOUNT, THIRD} <= canvas["marks"].keys()
    [pair] = db.q_raw("select verdict from standing_ledger_identity_pairs where case_id=?", [cid])
    assert pair["verdict"] == "copy_short_rows"
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 6, 6, "427.00")


@pytest.mark.parametrize("conflict", [True, False])
def test_a_separately_mapped_voucher_can_contradict_the_shared_transaction_serial(client, make_case, conflict):
    from test_folder_evidence import accepted, account, table, transaction

    cid = make_case()
    bank, book = "Synthetic bank", _busy(60)
    for side in ("A", "B"):
        own, request = "SYN-BOOK-" + side, "SYN-REQUEST-" + side
        rows = [transaction(交易账号=own, 交易卡号="", 交易时间=str(stamp), 交易金额=f"{amount:.2f}",
                            交易余额=f"{balance:.2f}", 收付标志="进" if direction == "贷" else "出",
                            交易对手账卡号=counter, 交易流水号=serial,
                            凭证号=f"SYN-V-{side if conflict and i == 1 else 'shared'}-{i}")
                for i, (stamp, counter, direction, amount, balance, serial) in enumerate(book)]
        accepted(client, cid, [
            (f"root/{request}/{bank}交易明细信息.csv", table("transaction", rows)),
            ("manifest.csv", table("task", [{"请求单号": request, "银行名称": bank}])),
            (f"root/{request}/{bank}账户信息.csv", table("account", [account(number=own, card="", bank=bank)])),
        ], zipped=True)
    _check(client, cid, 120 if conflict else 60, 120, _total(book, 2 if conflict else 1))


def test_withdrawing_the_long_export_leaves_too_few_rows_to_join(client, make_case, monkeypatch):
    cid = make_case()
    book = _busy(60)
    long = register(client, cid, _book("left.csv", "本方账号", ACCOUNT, book))
    register(client, cid, _book("right.csv", "本方账号", THIRD, book))
    register(client, cid, _book("short.csv", "本方账号", ACCOUNT, book[:12]))
    _check(client, cid, 60, 120, _total(book))
    apart = f"{sum(row[3] for row in book + book[:12]):.2f}"
    # Keep the background reader waiting: the old conclusion must already be hidden.
    with monkeypatch.context() as patch:
        patch.setattr(account_identity, "_read", lambda case_id: None)
        assert withdraw(client, cid, long) == 200 and account_identity.wait_idle(30)
        assert account_identity.unread(cid) == "pending"
        stats = client.get(f"/api/v1/cases/{cid}/stats").json()
        assert (stats["flows"], stats["amount_totals"]) == (72, [{"currency": "CNY", "amount": apart}])
    account_identity.ensure_all()
    _check(client, cid, 72, 72, apart)


@pytest.mark.parametrize("conflict,reverse", [(True, False), (True, True), (False, True)])
def test_a_masked_middle_export_cannot_join_incompatible_holders(client, make_case, conflict, reverse):
    cid = make_case()
    rows = [(START + timedelta(days=0 if i < 60 else 1 if i == 60 else 2, minutes=i), *row[1:])
            for i, row in enumerate(_busy(121))]
    books = [(ACCOUNT, rows[:61], "合成甲"), (THIRD, rows[60:], "合成乙" if conflict else "合成甲"),
             (CARD, rows, "合成*")]
    for key, entries, holder in books[::-1] if reverse else books:
        source = register(client, cid, _book(key + ".csv", "本方账号", key, entries, holder=holder))
        if key == CARD:
            middle = source
    halves = rows + rows[60:61]
    canvas = _check(client, cid, 243 if conflict else 121, 243, _total(rows + halves if conflict else rows))
    assert len({ACCOUNT, CARD, THIRD} & set(canvas["nodes"])) == (3 if conflict else 1)
    assert withdraw(client, cid, middle) == 200
    assert {ACCOUNT, THIRD} <= set(_check(client, cid, 122, 122, _total(halves))["nodes"])


@pytest.mark.parametrize("own,holders", [("30004", ("张三丰", "李四光")), ("600010XXXX003", ("张三丰", "李四光")), (ACCOUNT, ("合成甲", "合成甲"))],
                         ids=["short", "masked", "whole"])
def test_another_payment_number_beside_one_number_and_balance_counts_and_is_asked(client, make_case, own, holders):
    """A second issued number that differs never makes the two one payment (table, row 2), least of all two holders of a short account."""
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号,本笔支付唯一编号"
    files = [(f"{n}.csv", f"{head}\n2026-01-02 09:02:01,{own},{holder},{COUNTERS[0]},合成乙,借,100,900,TX-20002,PAY00{n}\n".encode())
             for n, holder in enumerate(holders, 1)]
    for turn, order in enumerate((files, files[::-1])):
        cid = make_case(f"another payment number {turn}")
        for file in order:
            register(client, cid, file)
        stats = client.get(f"/api/v1/cases/{cid}/stats").json()
        assert (stats["flows"], stats["amount_totals"]) == (2, [{"currency": "CNY", "amount": "200.00"}])
        assert same_side_pairs.undecided_count(int(cid)) == 1
