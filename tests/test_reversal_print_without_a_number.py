"""Fault 20 (2027-01-02, seen in real files): one export says 冲正, another prints a type code and a minus amount, and the
serial numbers of one only count its rows. The reversal and its payment leave together, or both stay. Synthetic rows."""
import pytest

from app import db, source_ledger
from test_ordinary_role_headers import _commit, preview

HEAD = "交易卡号,交易账号,交易户名,交易时间,交易金额,交易余额,收付标志,交易对手账卡号,对手户名,交易币种,交易类型,摘要说明,交易流水号,交易是否成功"
ROWS = [("10:00:00", "3000.00", "7000.00", "100", "转账", ""), ("10:05:00", "-3000.00", "10000.00", "100", "冲正", "冲正"), ("15:00:00", "50.00", "9950.00", "101", "转账", "")]


def text(numbers, *, words, balance=True, party=True):
    lines = [HEAD]
    for (clock, amount, held, peer, kind, note), number in zip(ROWS, numbers):
        lines.append(",".join(["6222000000000000011", "1100000000000000011", "测试甲", f"2024-04-02 {clock}", amount, held if balance else "", "出",
                               f"6222000000000000{peer}" if party else "", f"测试户{peer}" if party else "", "CNY", kind if words else "1", note if words else "", number, "成功"]))
    return ("\n".join(lines) + "\n").encode()


def counted(client, case):
    certainty = client.get(f"/api/v1/cases/{case}/stats").json()["certainty"]
    legs = db.q_raw("select count(*) filter(where payer_account=self_account) paid,count(*) filter(where payer_account<>self_account) got from case_source_effective_flows(?) where amount=3000", [case])[0]
    return legs["paid"], legs["got"], certainty["open"]["cnt"]


COUNTS, GAPS = ("00000000001", "00000000002", "00000000003"), ("00000004156", "00000004169", "00000004182")


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("worded,coded", [(COUNTS, COUNTS), (COUNTS, GAPS), (GAPS, COUNTS), (GAPS, GAPS)], ids=["both count", "words count", "codes count", "both numbered"])
def test_the_reversal_leaves_with_its_payment_whatever_its_number(client, make_case, order, worded, coded):
    case = make_case("both")
    for raw in (text(worded, words=True), text(coded, words=False))[::order]:
        _commit(client, case, preview(client, case, raw))
    assert counted(client, case) == (0, 0, 0) and not source_ledger.open_questions(case)


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("form", [{"balance": False}, {"party": False}], ids=lambda form: next(iter(form)))
def test_without_that_proof_nothing_counts_as_certain_alone(client, make_case, order, form):
    case = make_case("unproved")
    for raw in (text(COUNTS, words=True), text(COUNTS, words=False, **form))[::order]:
        _commit(client, case, preview(client, case, raw))
    paid, got, waiting = counted(client, case)
    # Each of the two that counts is asked about: whether it is the payment that came back, or which way a minus moved it.
    assert waiting and len({item["flow_id"] for item in source_ledger.open_questions(case)}) >= paid + got, (paid, got, waiting)
