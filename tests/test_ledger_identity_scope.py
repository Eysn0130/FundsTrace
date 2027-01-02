"""A ledger proof belongs to one issuer, holder and currency. Synthetic imports only."""
from decimal import Decimal

import pytest

from app import account_identity, db
from test_cross_source_support import cold_reopen, register, withdraw
from test_folder_evidence import accepted, account, table, transaction
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, CARD, THIRD, _book, _busy, _total
from test_ledger_identity_readers import _canvas, _exported
from test_trace_balance_statement import _register, _withdraw


ROWS = _busy(60)
ONCE = _total(ROWS)


def _two_exports(client, cid, database, last, *, same):
    count, amount = (60, ONCE) if same else (120, _total(ROWS, 2))
    before = _check(client, cid, count, 120, amount)
    tracked = _exported(client, cid)
    assert (len(tracked), sum(Decimal(row[4]) for row in tracked)) == (count, Decimal(amount))
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, count, 120, amount) == before
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 60, 60, ONCE)


@pytest.mark.parametrize("scope", ["different", "same", "child"])
def test_explicit_bank_and_ledger_level_survive_the_copy_check(client, database, make_case, monkeypatch, scope):
    cid = make_case()
    for i, own in enumerate((ACCOUNT, THIRD)):
        bank = "SYN-BANK-B" if i and scope == "different" else "SYN-BANK-A"
        request = f"SYN-R{i}"
        rows = [transaction(交易账号=own, 交易卡号="", 交易时间=str(t), 交易金额=f"{value:.2f}",
                            交易余额=f"{balance:.2f}", 收付标志="进" if side == "贷" else "出",
                            交易对手账卡号=peer, 交易流水号=number)
                for t, peer, side, value, balance, number in ROWS]
        members = [(f"root/{request}/{bank}交易明细信息.csv", table("transaction", rows)),
                   ("manifest.csv", table("task", [{"请求单号": request, "银行名称": bank}])),
                   (f"root/{request}/{bank}账户信息.csv", table("account", [account(own, "", bank)]))]
        if i and scope == "child":
            members.append(("sub.csv", table("subaccount", [
                {"银行名称": bank, "开户账号": ACCOUNT, "子账户账号": own, "币种": "CNY"}])))
        _, last = accepted(client, cid, members, zipped=True, scope_bank=None)
    assert account_identity.wait_idle(30)
    typed = db.q_raw("""select distinct t.bank,t.kind from resolution_entities t join resolved_endpoints r
        using(case_id,entity_id) where t.case_id=? and r.role='self'""", [cid])
    assert len({r["bank"] for r in typed}) == (2 if scope == "different" else 1)
    assert {r["kind"] for r in typed} == ({"account", "subaccount"} if scope == "child" else {"account"})
    if scope == "same":
        _check(client, cid, 60, 120, ONCE)
        _register(client, cid, monkeypatch, account=THIRD, issuer="SYN-BANK-B", day="2026-01-03")
        _check(client, cid, 60, 120, ONCE)
        note = _register(client, cid, monkeypatch, account=THIRD, issuer="SYN-BANK-A", day="2026-01-03")
        _check(client, cid, 120, 120, _total(ROWS, 2))
        _withdraw(client, cid, note)
    _two_exports(client, cid, database, last, same=scope == "same")


@pytest.mark.parametrize("first,second,same", [
    ("赵**", "钱**", False), ("钱**", "赵**", False), ("*甲", "**乙", False),
    ("李*", "李四", True), ("李**", "李*四", True),
])
def test_visible_parts_of_masked_holders(client, database, make_case, first, second, same):
    cid = make_case()
    for own, name in ((ACCOUNT, first), (THIRD, second)):
        last = register(client, cid, _book(own + ".csv", "本方账号", own, ROWS, holder=name))
    _two_exports(client, cid, database, last, same=same)


@pytest.mark.parametrize("conflicts", [(), (1,), (1, 3, 5)])
def test_independent_payment_numbers_are_checked_before_counting_debits(client, database, make_case, conflicts):
    cid = make_case()
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, ROWS)
        head, *lines = data.decode().splitlines()
        rows = [head + ",支付唯一编号"]
        for i, line in enumerate(lines):
            prefix = "OTHER" if own == THIRD and i in conflicts else "PAY"
            rows.append(f"{line},{prefix}-{701+i}")
        last = register(client, cid, (name, "\n".join(rows).encode()))
    assert account_identity.wait_idle(30)
    [pair] = db.q_raw("select verdict,detail from standing_ledger_identity_pairs where case_id=?", [cid])
    assert pair["verdict"] == ("number_differs" if conflicts else "same")
    assert pair["detail"].endswith(" bar=whole") == (not conflicts)
    _two_exports(client, cid, database, last, same=not conflicts)


@pytest.mark.parametrize("mixed", [True, False])
def test_balance_thresholds_cannot_pool_currencies(client, database, make_case, mixed):
    cid = make_case()
    # Two exports alike in every row are one book from 11 balances on (2026-12-24): a mixed one stays below that.
    size = 20 if mixed else 52
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, _busy(size), serial=False)
        head, *lines = data.decode().splitlines()
        rows = [head + ",交易币种", *(line + (",USD" if mixed and i % 2 else ",CNY")
                                   for i, line in enumerate(lines))]
        last = register(client, cid, (name, "\n".join(rows).encode()))

    def check(count, totals):
        assert account_identity.wait_idle(30)
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert (stats["flows"], {v["currency"]: v["amount"] for v in stats["amount_totals"]}) == (count, totals)
        assert sum(edge[2] for edge in _canvas(client, cid)["edges"]) == count

    # As many credits as debits. Neither stream meets the bar alone, nor do both.
    rows = _busy(size)
    credits, debits = _total(rows[::2]), _total(rows[1::2])
    twice = {"CNY": _total(rows[::2], 2), "USD": _total(rows[1::2], 2)}
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
            account_identity.ensure_all()
        check(2 * size if mixed else size, twice if mixed else {"CNY": _total(rows)})
    assert withdraw(client, cid, last) == 200
    check(size, {"CNY": credits, "USD": debits} if mixed else {"CNY": _total(rows)})


@pytest.mark.parametrize("complete", [True, False])
def test_each_currency_needs_a_whole_book_of_its_own(client, make_case, complete):
    cid = make_case()
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, ROWS)
        head, *lines = data.decode().splitlines()
        # Two complete books may reuse a serial in different currencies.
        # A single split book has ten rows of each, too few in either.
        rows = [head + ",交易币种"]
        for i, line in enumerate(lines):
            if complete or i < 10:
                rows.append(line + ",CNY")
            if complete or 10 <= i < 20:
                rows.append(line + ",USD")
        register(client, cid, (name, "\n".join(rows).encode()))
    assert account_identity.wait_idle(30)
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    assert stats["flows"] == (120 if complete else 40)
    assert stats["funds"]["observation_count"] == (240 if complete else 40)
    assert {v["currency"]: v["amount"] for v in stats["amount_totals"]} == (
        {"CNY": ONCE, "USD": ONCE} if complete else {"CNY": _total(ROWS[:10], 2), "USD": _total(ROWS[10:20], 2)})


@pytest.mark.parametrize("other,joined", [("same", True), ("balance", False), ("missing", False), ("time", False), ("rival", False)])
def test_a_short_second_currency_follows_a_proved_one_only_where_its_rows_are_the_same(client, database, make_case, other, joined):
    """Sixty CNY postings prove the ledger; the USD book, two postings, cannot prove it and must not speak against it."""
    cid = make_case()
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, ROWS)
        head, *lines = data.decode().splitlines()
        names = head.split(",")
        rows = [head + ",交易币种", *(line + ",CNY" for line in lines)]
        for i, line in enumerate(lines[:2]):
            cells = line.split(",")
            if own == THIRD and i == 1:
                if other == "missing":
                    continue
                if other == "balance":
                    column = next(n for n, name in enumerate(names) if "余额" in name)
                    cells[column] = str(Decimal(cells[column]) + 1)
                if other == "time":
                    column = next(n for n, name in enumerate(names) if "时间" in name)
                    cells[column] = cells[column][:-2] + "59"
            column = next(n for n, name in enumerate(names) if "流水号" in name)
            cells[column] = f"F{own[-3:]}{i}" if other == "time" else f"F{i}"
            rows.append(",".join(cells) + ",USD")
            if other == "rival" and i == 1:
                # A second posting of the same instant and amount, alike in both exports.
                cells[column] = "F9"
                balance = next(n for n, name in enumerate(names) if "余额" in name)
                cells[balance] = str(Decimal(cells[balance]) + 7)
                rows.append(",".join(cells) + ",USD")
        last = register(client, cid, (name, "\n".join(rows).encode()))
    assert account_identity.wait_idle(30)
    [pair] = db.q_raw("select verdict from standing_ledger_identity_pairs where case_id=?", [cid])
    assert (pair["verdict"] == "same") == joined
    if joined:
        for reopen in (False, True):
            if reopen:
                cold_reopen(database)
                account_identity.ensure_all()
                assert account_identity.wait_idle(30)
            stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
            assert stats["flows"] == 62
        assert withdraw(client, cid, last) == 200
        assert account_identity.wait_idle(30)
        assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 62
    else:
        assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == {"missing": 123, "rival": 126}.get(other, 124)


@pytest.mark.parametrize("minutes", [True, False])
def test_explicit_zero_seconds_are_not_inferred_from_the_stored_timestamp(client, make_case, minutes):
    cid = make_case()
    rows = [(stamp.replace(second=0), *rest) for stamp, *rest in _busy(52)]
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, rows, serial=False)
        register(client, cid, (name, data.replace(b":00,", b",") if minutes else data))
    _check(client, cid, 104 if minutes else 52, 104, _total(rows, 2 if minutes else 1))
    if not minutes:
        # A third, incompatible export cannot take seconds away from the first two.
        name, data = _book("other.csv", "本方账号", CARD, rows, serial=False, holder="合成乙")
        register(client, cid, (name, data.replace(b":00,", b",")))
        _check(client, cid, 104, 156, _total(rows, 2))
