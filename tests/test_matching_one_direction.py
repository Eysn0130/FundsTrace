"""One-sided admission is recomputed in the write and agrees with complete pairing after each change."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app import db, mirror_pairs
from test_cross_source_support import register, withdraw
from test_event_import import csv_rows


PAYER = "6200110000002001"
RECEIVER = "6200110000002179"
TABLES = ("mirror_pairs", "mirror_groups", "mirror_group_members", "mirror_card_ends", "mirror_card_doubts",
          "covered_payments", "mirror_waiting", "mirror_fold_groups", "same_side_folds")


def _book(own, *, dollar):
    return csv_rows([{
        "交易流水号": f"TX20261124000{number}", "本方账号": own, "交易时间": f"2026-11-24 10:30:0{number}",
        "付款账号": PAYER, "收款账号": RECEIVER, "交易金额": price, "交易币种": unit,
        "收付标志": "出" if own == PAYER else "入",
    } for number, (unit, price) in enumerate([("CNY", "1.23"), ("USD", "7.89")][:2 if dollar else 1])])


def _state(cid):
    result = {table: db.q_raw(f"select * from {table} where case_id=? order by all", [cid]) for table in TABLES}
    result["posted"] = db.q_raw(f"""select id, self_account, payer_account, payee_account, amount, currency
            from {db.case_flows(cid)} where case_id=? order by id""", [cid])
    return result


def _compare(cid, monkeypatch, *, one_side):
    with db.transaction():
        expected = _state(cid)
        assert mirror_pairs._one_side_only(cid, mirror_pairs._Classes(cid)) is one_side
        with monkeypatch.context() as full:
            full.setattr(mirror_pairs, "_one_side_only", lambda *args: False)
            mirror_pairs.rebuild(cid)
            assert _state(cid) == expected
        mirror_pairs.rebuild(cid)
        assert _state(cid) == expected
    return expected


@pytest.mark.parametrize("first", [PAYER, RECEIVER])
def test_same_amount_on_the_other_book_and_withdrawal_reopen_the_proof(client, make_case, monkeypatch, first):
    cid = make_case("合成两本账")
    other = PAYER if first == RECEIVER else RECEIVER
    observed = []
    original = mirror_pairs._one_side_only

    def measured(case, classes):
        answer = original(case, classes)
        if case == cid:
            observed.append(answer)
        return answer

    monkeypatch.setattr(mirror_pairs, "_one_side_only", measured)
    register(client, cid, ("first.csv", _book(first, dollar=True)))
    assert any(observed)
    alone = _compare(cid, monkeypatch, one_side=True)
    assert not any(alone[key] for key in TABLES)
    assert sorted((row["currency"], row["amount"]) for row in alone["posted"]) == [
        ("CNY", Decimal("1.23")), ("USD", Decimal("7.89"))]
    added = register(client, cid, ("other.csv", _book(other, dollar=False)))
    joined = _compare(cid, monkeypatch, one_side=False)
    assert len(joined["posted"]) == 3
    assert joined["mirror_pairs"] or joined["mirror_groups"]
    assert withdraw(client, cid, added) == 200
    assert _compare(cid, monkeypatch, one_side=True) == alone


def test_bounded_inspection_never_samples_or_assumes_aliases(make_case):
    cid = make_case("合成限额")
    classes = SimpleNamespace(kept={}, books={})
    assert not mirror_pairs._one_side_only(cid, classes)
    with db.transaction():
        assert not mirror_pairs._one_side_only(cid, classes)
        db.x("""insert into flows(case_id,self_account,payer_account,payee_account,amount)
                select ?,?,?,?,1.23 from range(256)""", [cid, PAYER, PAYER, RECEIVER])
        assert mirror_pairs._one_side_only(cid, classes)
        assert not mirror_pairs._one_side_only(cid, SimpleNamespace(kept={1: 2}, books={}))
        assert not mirror_pairs._one_side_only(cid, SimpleNamespace(kept={}, books={("A", "B"): ("B", "A")}))
        db.x("""insert into flows(case_id,self_account,payer_account,payee_account,amount)
                values (?,?,?,?,1.23)""", [cid, PAYER, PAYER, RECEIVER])
        assert not mirror_pairs._one_side_only(cid, classes)


@pytest.mark.parametrize("first", [PAYER, RECEIVER])
def test_registered_batch_checks_every_endpoint_and_rescans_after_withdrawal(client, make_case, monkeypatch, first):
    from datetime import datetime, timedelta

    from test_cross_source_support import cold_reopen

    cid = make_case("合成整批复核")
    other = RECEIVER if first == PAYER else PAYER
    start = datetime(2026, 11, 24, 10, 30)
    rows = []
    expected = []
    for n in range(259):
        stamp = start + timedelta(seconds=n)
        currency = "CNY" if n % 3 == 0 else "USD"
        cents = 123 + n * 100
        price = f"{cents // 100}.{cents % 100:02d}"
        expected.append((currency, Decimal(price)))
        rows.append({"交易流水号": f"TX20261124000{n}", "本方账号": first, "交易时间": str(stamp),
                     "付款账号": PAYER, "收款账号": RECEIVER, "交易金额": price, "交易币种": currency,
                     "收付标志": "出" if first == PAYER else "入"})
    register(client, cid, ("one.csv", csv_rows(rows)))
    alone = _compare(cid, monkeypatch, one_side=True)
    assert not any(alone[table] for table in TABLES)
    assert sorted((row["currency"], row["amount"]) for row in alone["posted"]) == sorted(expected)
    cold_reopen(db)
    assert _state(cid) == alone
    # The only counterpart is beyond the original bounded prefix.
    extra = register(client, cid, ("other.csv", _book(other, dollar=False)))
    paired = _compare(cid, monkeypatch, one_side=False)
    assert len(paired["posted"]) == len(rows) + 1
    assert paired["mirror_pairs"] or paired["mirror_groups"]
    assert withdraw(client, cid, extra) == 200
    assert _compare(cid, monkeypatch, one_side=True) == alone


def test_a_missing_or_different_endpoint_behind_the_prefix_declines_the_batch(make_case, monkeypatch):
    cid = make_case("合成尾行")
    classes = SimpleNamespace(kept={}, books={})
    with db.transaction():
        db.x("""insert into flows(case_id,self_account,payer_account,payee_account,amount)
                select ?,?,?,?,1.23 from range(258)""", [cid, PAYER, PAYER, RECEIVER])
        db.x("""insert into flow_sources(case_id,source_id,source_row,flow_id,disposition)
                select case_id,'SYN',id,id,'imported' from flows where case_id=?""", [cid])
        assert mirror_pairs._one_side_only(cid, classes)
        [row] = db.q_raw("select max(id) last_id from flows where case_id=?", [cid])
        last = row["last_id"]
        for changed in (RECEIVER, None, "", "SYN-UNBOUND"):
            db.x("update flows set self_account=? where case_id=? and id=?", [changed, cid, last])
            assert not mirror_pairs._one_side_only(cid, classes)
        db.x("update flows set self_account=? where case_id=? and id=?", [PAYER, cid, last])
        with monkeypatch.context() as altered:
            altered.setattr(db, "case_flows", lambda _:
                f"(select * replace (case when id={int(last)} then 'SYN-OTHER' else self_account end as self_account) from flows)")
            assert not mirror_pairs._one_side_only(cid, classes)
        db.x("delete from flow_sources where case_id=? and flow_id=?", [cid, last])
        assert not mirror_pairs._one_side_only(cid, classes)
