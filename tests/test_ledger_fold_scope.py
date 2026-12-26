"""Synthetic public controls for book-balance and original clock evidence."""
import pytest

from app import account_identity, db
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, COUNTERS, THIRD, _book, _busy, _total
from test_trace_balance_statement import _register, _withdraw


def _printed(client, cid):
    head = "交易时间,本方账号,本方户名,本方开户银行,对方账号,对方户名,借贷标志,交易金额,余额,交易币种"
    entries = [("09:00:07", "贷", 1000, 1000), ("10:00:08", "贷", 100, 1100),
               ("10:00:08", "贷", 100, 1100), ("11:00:11", "借", 30, 1070)]
    rows = [f"2026-01-03 {t},{ACCOUNT},合成甲,SYN-bank,{COUNTERS[i]},合成乙,{side},{value},{balance},CNY"
            for i, (t, side, value, balance) in enumerate(entries)]
    register(client, cid, ("print.csv", "\n".join([head, *rows]).encode()))


@pytest.mark.parametrize("first", [False, True])
def test_available_balance_cannot_prove_a_repeated_print(client, database, make_case, monkeypatch, first):
    cid = make_case()
    scope = dict(account=ACCOUNT, issuer="SYN-bank", day="2026-01-03")
    if first:
        note = _register(client, cid, monkeypatch, **scope)
        _printed(client, cid)
    else:
        _printed(client, cid)
        _check(client, cid, 3, 4, "1130.00")
        for changes in ({"currency": "USD"}, {"day": "2026-01-04"}, {"account": THIRD}):
            _register(client, cid, monkeypatch, **{**scope, **changes})
            _check(client, cid, 3, 4, "1130.00")
        note = _register(client, cid, monkeypatch, **scope)
    _check(client, cid, 4, 4, "1230.00")
    cold_reopen(database)
    account_identity.ensure_all()
    _check(client, cid, 4, 4, "1230.00")
    _withdraw(client, cid, note)
    _check(client, cid, 3, 4, "1130.00")


@pytest.mark.parametrize("entries,counted,questions", [
    ([("09:00:07", "贷", 1000, 1000), ("10:00:08", "贷", 100, 1100), ("10:00:08", "贷", 100, 1100), ("11:00:11", "借", 30, 1070)], 3, 0),
    ([("09:00:07", "贷", 1000, 1000), ("10:00:08", "贷", 100, 1100), ("10:00:08", "贷", 100, 1100)], 3, 1),
    ([("10:00:08", "贷", 100, 1100), ("10:00:08", "贷", 100, 1100), ("11:00:11", "借", 30, 1070)], 3, 1),
    ([("09:00:07", "贷", 1000, 1000), ("10:00:08", "贷", 100, 1100), ("10:00:08", "贷", 100, 1100), ("11:00:11", "借", 30, 1170)], 4, 1),
    ([("09:00:07", "贷", 1000, 900), ("10:00:08", "贷", 100, 1100), ("10:00:08", "贷", 100, 1100), ("11:00:11", "借", 30, 1070)], 4, 1),
    ([("09:00:07", "贷", 1000, 1000), ("10:00:08", "贷", 100, 1100), ("10:00:08", "借", 100, 1000), ("10:00:08", "贷", 100, 1100),
      ("11:00:11", "借", 30, 1070)], 5, 1),
], ids=["one movement", "nothing after", "nothing before", "another balance after", "another balance before", "a return between them"])
def test_only_a_ledger_that_moves_once_makes_two_complete_counterparties_one_payment(client, make_case, entries, counted, questions):
    """One table, one own number, two rows alike but for the complete number of the counterparty (ruling of 2026-12-26)."""
    cid = make_case()
    rows = ["交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额"]
    rows += [f"2026-01-03 {clock},{ACCOUNT},合成甲,{COUNTERS[i]},合成乙,{side},{amount},{balance}"
             for i, (clock, side, amount, balance) in enumerate(entries)]
    register(client, cid, ("print.csv", "\n".join(rows).encode()))
    total = sum(amount for _, _, amount, _ in entries) - (100 if counted < len(entries) else 0)
    canvas = _check(client, cid, counted, len(entries), f"{total}.00")
    assert sum(mark["legs"] for mark in canvas["marks"].values()) == questions, canvas["marks"]
    # Both numbers stay in the original rows, whichever row counts.
    assert {row["peer"] for row in db.q_raw("select case when payer_account=self_account then payee_account else payer_account end peer from flows where case_id=?",
                                            [cid])} >= {COUNTERS[i] for i, entry in enumerate(entries) if entry[1:] == ("贷", 100, 1100)}
    # Another file, and another reading, change nothing.
    for more in (1, 2):
        register(client, cid, _book(f"other{more}.csv", "本方账号", THIRD, _busy(more)[-1:]))
        assert account_identity.wait_idle(30)
        assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == counted + more


def test_a_statement_withdraws_the_balance_proof_between_exports(client, make_case, monkeypatch):
    cid = make_case()
    for own in (ACCOUNT, THIRD):
        register(client, cid, _book(own + ".csv", "本方账号", own, _busy(52), serial=False))
    _check(client, cid, 52, 104, _total(_busy(52)))
    with monkeypatch.context() as patch:
        patch.setattr(account_identity, "_read", lambda case_id: None)
        # An unrelated description must not suspend a standing CNY proof.
        _register(client, cid, monkeypatch, account=THIRD, currency="USD", day="2026-01-03")
        assert account_identity.wait_idle(30)
        assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 52
        note = _register(client, cid, monkeypatch, account=THIRD, day="2026-01-03")
        assert account_identity.wait_idle(30)
        # Even before the worker runs, no reader can count under the old proof.
        assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 104
    account_identity.ensure_all()
    _check(client, cid, 104, 104, _total(_busy(52), 2))
    _withdraw(client, cid, note)
    _check(client, cid, 52, 104, _total(_busy(52)))


@pytest.mark.parametrize("minutes", [(), (ACCOUNT,), (THIRD,), (ACCOUNT, THIRD)])
def test_same_debit_at_the_start_of_a_minute_counts_once(client, database, make_case, minutes):
    cid = make_case()
    rows = _busy(60)
    rows[1] = (rows[1][0].replace(second=0), *rows[1][1:])
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, rows)
        if own in minutes:
            data = data.replace(b"15:00:00", b"15:00")
        last = register(client, cid, (name, data))
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
            account_identity.ensure_all()
        _check(client, cid, 60, 120, _total(rows))
        if len(minutes) == 1:
            [kept] = db.q_raw("""select f.self_account from flows f join same_side_folds s
                on s.case_id=f.case_id and s.kept_id=f.id and s.flow_id<>s.kept_id
                where f.case_id=? and f.trade_no=?""", [cid, rows[1][-1]])
            assert kept["self_account"] not in minutes
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 60, 60, _total(rows))


@pytest.mark.parametrize("names,once", [(("李**", "李*四"), True), (("赵**", "钱**"), False)])
def test_balance_does_not_erase_visible_counterparty_names(client, make_case, names, once):
    cid = make_case()
    entries = [("09:00:07", "贷", 1000, 1000, "合成丙"), ("10:00:08", "贷", 100, 1100, names[0]),
               ("10:00:08", "贷", 100, 1100, names[1]), ("11:00:11", "借", 30, 1070, "合成丁")]
    rows = ["交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额"]
    for i, (clock, side, amount, balance, name) in enumerate(entries):
        rows.append(f"2026-01-03 {clock},{ACCOUNT},合成甲,{COUNTERS[i]},{name},{side},{amount},{balance}")
    register(client, cid, ("names.csv", "\n".join(rows).encode()))
    # One payment whose rows name two numbers under names not written in full: neither number is drawn for it.
    _check(client, cid, 3 if once else 4, 4, "1130.00" if once else "1230.00", alone=int(once))
    if once:
        # It is not lost: both rows stand in the account's records, open, each with the number it writes.
        from app import counterparty_copies
        [kept] = db.q_raw("""select f.id from flows f join same_side_folds s on s.case_id=f.case_id and s.flow_id=f.id and s.kept_id=f.id
            where f.case_id=? and f.amount=100""", [cid])
        assert str(kept["id"]) in counterparty_copies.held_flows(cid)
        assert all(number in counterparty_copies.note(cid, kept["id"]) for number in COUNTERS[1:3])
        listed = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
        assert [float(row["amount"]) for row in listed].count(100.0) == 2


def test_the_rest_of_the_minute_can_still_contain_a_return(client, make_case):
    cid = make_case()
    rows = _busy(60)
    stamp, peer, side, amount, balance, serial = rows[1]
    rows[1] = (stamp.replace(second=0), peer, side, amount, balance, serial)
    # Both reports show a 50 return. The next balance still starts 50 below
    # the return, so the two debits can stand on opposite sides of it.
    rows.insert(2, (stamp.replace(second=30), peer, "贷", amount, balance + amount, "SYN-RETURN"))
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, rows)
        if own == ACCOUNT:
            data = data.replace(b"15:00:00", b"15:00")
        register(client, cid, (name, data))
    _check(client, cid, 62, 122, _total([*rows, rows[1]]))
