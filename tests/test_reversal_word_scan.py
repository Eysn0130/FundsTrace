"""A cheap absence check must still reach every supported cancellation spelling."""
import pytest

from app import table_amount_sign as sign, table_structure_reading as structure


def test_all_current_reversals_reach_their_full_reading():
    with structure.reading(True):
        for value in (*sign.REVERSAL_WORDS, *sign.RED_WORDS, "反交易", "冲红", "红字冲", "reversed",
                      "REVERSAL", "冲 正", "撤\t销", "42；未冲正；抹帳"):
            assert sign.reversal(value), value
        for value in (*sign.OFFSET_WORDS, "冲回", "沖回"):
            assert sign.offset(value), value
        for text in ("不是冲正", "冲正手续费", "红冲发票", "未冲正", "反交易标志", "irreversally",
                     "not reversed", "（合成）", "32.09", "退款", "", None):
            assert not sign.reversal(text) and not sign.offset(text), text


@pytest.mark.parametrize("revision", [False, 24, 25, 26, 27, 28, 29, True])
def test_words_in_different_readings_do_not_change_one_another(revision):
    with structure.reading(revision):
        assert sign.reversal("撤销")
        assert sign.offset("冲账")
        assert sign.spending("消费") == "spend"
        assert sign.spending("冲正") is None
        assert bool(sign.reversal("reversal")) is structure.expanded_headings()
        assert bool(sign.offset("沖回")) is structure.expanded_headings()
