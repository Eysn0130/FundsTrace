"""The same payments in two files, whose texts stand once under 摘要 and once under a heading nobody reads (fault 18, ruling of
2027-01-02): an unread column is never a difference, so the balances or the equal cells join them, whichever file comes first."""
from decimal import Decimal

import pytest

from app import db
from test_reversal_ruling_all import _commit, preview

OWN = "100000000017"
PARTIES = (("6222000000000000077", "虚构丙", "货款甲"), ("6222000000000000088", "虚构丁", "货款乙"), ("6222000000000000099", "虚构己", "货款丙"))


def _table(heading, balances, amounts=(50, 50, 50)):
    lines, balance = [f"本方账号,对方账号,对方户名,交易时间,交易金额,收付标志,余额,交易币种,{heading}"], 1000
    for day, ((account, name, text), amount) in enumerate(zip(PARTIES, amounts), 1):
        balance -= amount
        lines.append(f"{OWN},{account},{name},2024-03-0{day} 09:00:0{day},{amount}.00,出,{f'{balance}.00' if balances else ''},CNY,{text}")
    return "\n".join([*lines, ""]).encode()


def _total(case):
    rows = db.q_raw("""select e.amount from effective_flows e where e.case_id=? and not exists (select 1 from fact_fold_members m
        where m.case_id=e.case_id and m.flow_id=e.id and m.kept_id<>e.id)""", [case])
    return len(rows), sum(Decimal(str(row["amount"])) for row in rows)


@pytest.mark.parametrize("balances", (True, False))
@pytest.mark.parametrize("headings", (("摘要", "Comment"), ("Comment", "摘要"), ("摘要", "备用字段1")))
def test_three_payments_in_two_files_count_once(client, make_case, headings, balances):
    case = make_case()
    for heading in headings:
        _commit(client, case, preview(client, case, _table(heading, balances)))
    assert _total(case) == (3, Decimal("150.00"))


def test_another_amount_under_the_unread_heading_still_counts(client, make_case):
    case = make_case()
    _commit(client, case, preview(client, case, _table("摘要", True)))
    _commit(client, case, preview(client, case, _table("Comment", True, (50, 50, 60))))
    assert _total(case) == (4, Decimal("210.00"))
