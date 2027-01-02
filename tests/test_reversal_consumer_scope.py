"""Current spelling cannot authorize decisions on another party, time or transfer."""
import pytest

from app.services import import_row_direction, import_source_direction_review
from app.services.decisions import import_assessed, import_party_proof, pair_assessed, trace_counterparty


@pytest.mark.parametrize("word", ["冲正", "沖正", "衝正", "撤销", "撤銷", "撤消", "冲消", "抹賬", "紅沖"])
def test_an_independent_correction_is_not_an_ordinary_time_or_pair(word):
    assert import_assessed._other_event(word + "日期")
    assert pair_assessed._OTHER_EVENT.search(word)
    assert trace_counterparty._AGENT.search(word)
    assert import_row_direction._status_conflicts(["交易状态", "交易类型"], [word, "转账"]) == [1]


@pytest.mark.parametrize("word", ["沖正", "冲正", "衝正", "撤消", "撤銷", "撤销"])
def test_a_written_correction_cannot_support_a_direction_or_counterparty(word):
    assert import_source_direction_review._SCOPED_CLAIM.search("本笔" + word)
    assert not import_party_proof.heading_speaks(word + "货款账号")
    assert not import_party_proof.heading_speaks(word + "往来方账号")


def test_do_not_expand_cancellation_to_unrelated_words():
    # A purpose alone does not identify the opposite party.
    assert not import_party_proof.heading_speaks("货款账号")
    assert import_party_proof.heading_speaks("往来方账号")
    assert not import_assessed._other_event("交易日期")
    assert not import_row_direction._status_conflicts(["交易状态"], ["交易成功"])
    assert import_row_direction._status_conflicts(["衝正標誌", "交易状态"], ["是", "成功"]) == [1]
    for text in ("普通消费", "冲消费积分", "撤单位账户", "交付货款"):
        assert not pair_assessed._OTHER_EVENT.search(text)
        assert not trace_counterparty._AGENT.search(text)
        assert not import_source_direction_review._SCOPED_CLAIM.search(text)
