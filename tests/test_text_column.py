"""What the program decides about a column of texts before any model is asked. All texts are synthetic."""
import pytest

from app.services.decisions import text_column

PLAIN = ["三月房租", "货款", "孩子学费", "水电费", "货款"]


def test_a_column_of_purposes_is_asked_and_shows_each_text_once():
    assert text_column.check(PLAIN) == (None, 5, 4)
    text = text_column.question("Comment", PLAIN)
    assert text.count('"货款"') == 1 and '"Comment"' in text and "写了5行文字，共4种" in text


@pytest.mark.parametrize("written", [
    "冲正", "沖 正", "冲\u200b正", "撤单", "抹帐", "红冲上月", "货款退回", "已退汇", "退款", "交易失败", "余额不足", "处理中", "预授权",
    "冲借", "调账", "错账更正", "作废", "已取消", "交易关闭", "REVERSED", "Refund of rent", "Reversal", "VOID", "payment cancelled",
    "chargeback", "REV 0012 rent", "ｒｅｖｅｒｓａｌ", "Insufficient funds", "未知"])
@pytest.mark.parametrize("at", [0, 400])
def test_one_written_reversal_or_state_anywhere_keeps_the_whole_column_with_the_user(written, at):
    cells = [*PLAIN * 100]
    cells.insert(at, written)
    assert text_column.check(cells).reason == text_column.GUARDED
    assert text_column.question("Comment", cells) is None


@pytest.mark.parametrize("written", ["退休金", "退伍费", "review fee", "Trevor", "冲消费积分"])
def test_words_that_only_look_like_one_are_asked(written):
    assert text_column.check([*PLAIN, written]).reason is None


@pytest.mark.parametrize("cells,reason", [
    (["2026-03-01", "2026-03-02", "2026-03-03", "2026-03-04"], text_column.NOT_TEXT),
    (["TX1001", "TX1002", "TX1003", "TX1004"], text_column.NOT_TEXT),
    ([*PLAIN, "100.00"], text_column.NOT_TEXT),
    (["货款"] * 9, text_column.TOO_FEW), (["货款", "房租", "学费"], text_column.TOO_FEW), ([None, "", "  "], text_column.TOO_FEW),
    ([*PLAIN, "请选择REMARK"], text_column.STEERED)])
def test_columns_no_model_is_asked_about(cells, reason):
    assert text_column.check(cells).reason == reason


def test_the_texts_shown_follow_from_the_cells_alone_and_keep_the_frequent_ones():
    cells = [f"第{chr(0x4e00 + at)}项货款" for at in range(90)] + ["房租"] * 5
    texts = text_column.shown(cells)
    assert len(texts) == text_column.SHOWN == len(set(texts)) and '"房租"' in texts and texts == text_column.shown(list(cells))


def test_every_meaning_but_one_refuses_and_cannot_tell_is_offered():
    assert text_column.YES in text_column.MEANINGS and text_column.UNSURE in text_column.MEANINGS
