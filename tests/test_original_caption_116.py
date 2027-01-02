"""Currency, direction and physical positions in synthetic statement counterexamples."""
from decimal import Decimal
from io import BytesIO

import pytest

from app import table_amount_sign as signs, table_import, table_structure_reading as structures
from test_reviewed_money_paths_37 import HEAD, OTHER, OWN, entry
from test_statement_evidence import encoded
from test_staged_binding_costs import close


def _plan(lines, version=True):
    data = encoded(lines)
    return table_import.parse(BytesIO(data), suffix=".csv", _structure_reading=version,
                              _amount_sign=True, _source_name="Synthetic.csv",
                              _explicit_statement=True, _return_interval=True)


def _ledger(lines, version=True):
    plan = _plan(lines, version)
    try:
        sources = {r["record_no"]: r for r in plan["records"]}
        assert len(sources) == len(plan["records"])
        return [(sources[row["_source_row"]]["source_row"], Decimal(row["amount"]), row["currency"],
                 row["payer_account"] == OWN) for row in plan["rows"]]
    finally:
        close(plan)


@pytest.mark.parametrize("label", ["摘要", "交易描述", "交易类型名称", "交易类型", "交易代码描述"])
@pytest.mark.parametrize("note", ["不是冲正", "并不是冲正", "不是 沖正", "不是撤销", "不是抹账"])
def test_denial_in_a_recognized_column_keeps_every_independent_payment(label, note):
    lines = [[*HEAD, label], *[entry(i, "出", "12.34", note if i in (1, 3) else "交易成功") for i in range(1, 5)]]
    assert _ledger(lines) == [(i, Decimal("12.34"), "CNY", True) for i in (2, 3, 4, 5)]


def test_further_wording_and_a_former_reading_are_not_erased_by_a_denial():
    lines = [[*HEAD, "摘要"], *[entry(i, "出", "12.34", "不是冲正" if i == 3 else "交易成功") for i in range(1, 5)]]
    assert [x[0] for x in _ledger(lines, 28)] == [2, 5]
    assert [x[0] for x in _ledger(lines)] == [2, 3, 4, 5]
    with structures.reading(True):
        assert signs.denies_reversal("这笔不是冲正")
        assert signs.reversal("不是冲正；另有一笔撤销")
        assert signs.reversal("冲正")
        assert not signs.reversal("冲正失败")


@pytest.mark.parametrize("title,scaled", [("金额：万元", "123400.00"), ("交易金额: 千元", "12340.00"),
                                           ("发生额：萬元", "123400.00")])
def test_amount_label_and_scale_above_a_single_movement_column(title, scaled):
    rows = [[title], HEAD, *[entry(i, "出", "12.34") for i in range(1, 5)]]
    assert _ledger(rows) == [(i, Decimal(scaled), "CNY", True) for i in (3, 4, 5, 6)]
    assert _ledger(rows, 28) == []


@pytest.mark.parametrize("note", [["万元"], ["经理：万元"], ["金额：万元", "另有说明"], ["金额：万元。余额以元为准"]])
def test_an_ambiguous_caption_cannot_scale_ordinary_payments(note):
    rows = [note, HEAD, entry(1, "出", "12.34")]
    assert all(x[1] == Decimal("12.34") for x in _ledger(rows))


def test_an_amount_caption_never_scales_an_explicit_balance_or_a_remark():
    rows = [["金额：万元"], [*HEAD, "余额（元）"], entry(1, "出", "12.34", "800.00")]
    plan = _plan(rows)
    try:
        for r in plan["rows"]:
            assert Decimal(r["balance"]) == Decimal("800.00")
            assert Decimal(r["amount"]) == Decimal("123400.00")
    finally:
        close(plan)
    assert _ledger([[*HEAD, "摘要"], entry(1, "出", "12.34", "金额：万元")]) == [(2, Decimal("12.34"), "CNY", True)]


def test_incompatible_unit_proof_never_selects_the_nearer_one():
    rows = [["单位：千元"], ["金额：万元"], HEAD, entry(1, "出", "12.34")]
    assert not _ledger(rows)
