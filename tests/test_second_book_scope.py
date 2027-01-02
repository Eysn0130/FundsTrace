"""A direction is not proof of a settled owner or amount in another book."""
from decimal import Decimal

import pytest

from app import table_import, table_question_scope
from app.services.decisions import evidence_import


@pytest.mark.parametrize("key", sorted(table_question_scope.DETAILS))
def test_other_book_refuses_provisional_members_of_a_scoped_question(key):
    raw = ("交易时间,本方账号,对方账号,收支标志,交易金额,币种,交易流水号\n"
           "2031-04-07 11:00:01,SYN-OWNER,SYN-OTHER,支出,12.34,CNY,SYN-TRANSFER-1\n"
           "2031-04-07 11:00:02,SYN-OWNER,SYN-OTHER,支出,12.34,CNY,SYN-TRANSFER-2\n").encode()
    plan = table_import.parse(raw, suffix=".csv", _structure_reading=True, _amount_sign=True,
                              _ordinary_source_posting=True)
    member = plan["records"][0]["member_path"]
    before = evidence_import._written(plan, member, 1, 3)[3]
    assert set(before) == {2, 3}
    assert before[3].amount == Decimal("-12.34") and before[3].number == "SYN-TRANSFER-2"
    # A marker must only remove evidence. This is also true if the accompanying
    # scope metadata is damaged and cannot be used to resolve the question.
    plan["records"][1]["details"][key] = {table_question_scope.OWNER: "1/above/1",
                                          table_question_scope.SCALE: "1"}.get(key, "unresolved")
    _, _, accepted, evidence, _ = evidence_import._written(plan, member, 1, 3)
    assert accepted == {2, 3}
    assert evidence == {2: before[2]}
