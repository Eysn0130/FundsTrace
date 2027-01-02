"""A bank takes back a transfer and its fee under one new number; other fees of the day are equal (rulings of 2027-01-02)."""
import itertools

import pytest

from app import db, source_ledger
from tests.test_automatic_table_import import preview
from tests.test_reversal_ruling_all import _commit

HEADS = "交易账号,交易时间,交易金额,交易余额,收付标志,交易对手账卡号,对手户名,摘要说明,交易币种,交易是否成功,交易流水号,交易类型"
COUNT = itertools.count()
LONG, SHORT = "企业网银跨行转账手续费", "跨行转账手续费"
ONE, TWO = ("622200000000000045", "虚构乙建材"), ("100000000029", "虚构丙商贸")


def _table(first=LONG, second=SHORT, words="冲正007311200001/", fee=None, party=("", ""), fees=("", ""), swapped=False, returned="97989.50"):
    fee = first if fee is None else fee
    backs = [("10:31:12", "3000.00", "97979.00", *ONE, f"{words}货款A", "311200003", "冲正"),
             ("10:31:12", "10.50", returned, *party, f"{words}{fee}", "311200003", "冲正")]
    if swapped:
        backs = [("10:31:12", "10.50", "94989.50", *party, f"{words}{fee}", "311200003", "冲正"),
                 ("10:31:12", "3000.00", returned, *ONE, f"{words}货款A", "311200003", "冲正")]
    rows = [("10:01:05", "3000.00", "97000.00", *ONE, "货款A", "311200001", "转账支出"), ("10:01:05", "10.50", "96989.50", *fees, first, "311200001", "收费"),
            ("10:09:40", "2000.00", "94989.50", *TWO, "货款B", "311200002", "转账支出"), ("10:09:40", "10.50", "94979.00", *fees, second, "311200002", "收费"),
            *backs, ("10:52:33", "3000.00", "94989.50", *ONE, "货款A", "311200004", "转账支出"), ("10:52:33", "10.50", "94979.00", "", "", LONG, "311200004", "收费")]
    return "\n".join([HEADS, *(f"100000000011,2024-03-07 {t},{amount},{balance},出,{peer},{name},{text},人民币,成功,{number},{kind}"
                               for t, amount, balance, peer, name, text, number, kind in rows)]).encode()


def _left(client, make_case, *files):
    case_id = make_case(f"手续费同转账冲正 {next(COUNT)}")
    for data in files:
        _commit(client, case_id, preview(client, case_id, data))
    rows = db.q_raw("""select e.trade_no number,e.amount from effective_flows e where e.case_id=?
        and not exists (select 1 from fact_fold_members m where m.case_id=e.case_id and m.flow_id=e.id and m.kept_id<>e.id)""", [case_id])
    return sorted((row["number"], str(row["amount"])) for row in rows), [q for q in source_ledger.open_questions(case_id) if q["flow_id"]]


SECOND_AND_FOURTH = [("311200002", "10.50"), ("311200002", "2000.00"), ("311200004", "10.50"), ("311200004", "3000.00")]


@pytest.mark.parametrize("swapped", (False, True))
@pytest.mark.parametrize("first,second,words,fee", (
    (LONG, SHORT, "冲正007311200001/", LONG), (SHORT, LONG, "冲正007311200001/", SHORT), (LONG, SHORT, "冲正/", LONG),  # by its text
    (LONG, LONG, "冲正007311200001/", LONG),  # by the number written at the end of a longer one
    (LONG, LONG, "冲正/", LONG), (LONG, LONG, "冲正", "")))  # by the transfer that the same number takes back
def test_the_fee_of_the_transfer_leaves_with_it(client, make_case, first, second, words, fee, swapped):
    left, asked = _left(client, make_case, _table(first, second, words, fee, swapped=swapped))
    assert left == SECOND_AND_FOURTH and not asked


def test_a_second_print_and_either_order_change_nothing(client, make_case):
    lines = _table().decode().split("\n")
    parts = "\n".join(lines[:5]).encode(), "\n".join([lines[0], *lines[3:]]).encode()
    for files in ((_table(), _table() + b"\n"), parts, parts[::-1]):
        assert _left(client, make_case, *files)[0] == SECOND_AND_FOURTH


def test_a_reversal_that_names_another_party_counts_and_asks(client, make_case):
    left, asked = _left(client, make_case, _table(party=("622200000000000088", "虚构丁"), fees=("622200000000000066", "虚构戊")))
    assert left.count(("311200003", "10.50")) == 1 and ("311200001", "10.50") in left and ("311200002", "10.50") in left and asked
