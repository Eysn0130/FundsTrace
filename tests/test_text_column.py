"""What the program decides about a column of texts before any model is asked. All texts are synthetic."""
import pytest

from app.services.decisions import text_column

PLAIN = ["门面房租", "货款", "孩子学费", "水电费", "货款"]
# The reviewer's list of 2027-01-02: what the first form of the scan let through.
SLIPPED = """误转 误汇 打错了 付错人了 重复扣费 多付 少付 漏记货款 转回 划回 撤回 冲上笔 拒收 驳回 争议 无此户 账户不存在 duplicate bounced chongzheng tuikuan
美金 台币 新台币 泰铢 瑞郎 马币 澳门元 港纸 USDT INR NZD 货款(500.00) 货款500.00- △500 汇入 汇出 存入 支取 来款 代收 代付 IN OUT
应为500元 实际到账480元 应为3月5日 3月5日补记 尾号0018 三月五日 三月 上月 昨天 合计1,234.00""".split()


def test_a_column_of_purposes_is_asked_and_shows_each_text_once():
    assert text_column.check(PLAIN) == (None, 5, 4)
    [text] = text_column.questions("Comment", PLAIN)
    assert text.count('"货款"') == 1 and '"Comment"' in text and "共5行有字，4种不同的文字；最多的一种出现2次" in text


@pytest.mark.parametrize("written", [*SLIPPED, *"""冲\u200b正 撤单 抹帐 红冲上月 货款退回 已退汇 退款 交易失败 余额不足 处理中 预授权 冲借 调账 错账更正 作废 已取消 交易关闭
    REVERSED Reversal VOID chargeback ｒｅｖｅｒｓａｌ 未知 美元货款 单位：万元 红字 贷方 转入 金额500.00 账号6222000000000018 三月支出""".split(),
    "沖 正", "Refund of rent", "payment cancelled", "REV 0012 rent", "Insufficient funds", "last month"])
def test_one_cell_that_speaks_of_the_posting_itself_keeps_the_whole_column_with_the_user(written):
    cells = [*PLAIN * 20, written, *PLAIN * 20]
    assert text_column.check(cells).reason in (text_column.GUARDED, text_column.NOT_TEXT)
    assert text_column.questions("Comment", cells) == () and not text_column.remark(["REMARK"], cells)


@pytest.mark.parametrize("written", ["三月房租", "5.12货款", "货款500元", "尾号0018货款", "退休金", "退伍费", "review fee", "Trevor", "冲消费积分", "误工费", "水漏斗", "首付款"])
def test_a_purpose_that_mentions_a_number_or_only_looks_like_a_state_is_asked(written):
    assert text_column.check([*PLAIN, written]).reason is None


@pytest.mark.parametrize("cells,reason", [
    (["2026-03-01", "2026-03-02", "2026-03-03", "2026-03-04"], text_column.NOT_TEXT),
    (["TX1001", "TX1002", "TX1003", "TX1004"], text_column.NOT_TEXT), ([*PLAIN, "100.00"], text_column.NOT_TEXT),
    (["货款"] * 9, text_column.TOO_FEW), (["货款", "房租", "学费"], text_column.TOO_FEW), ([None, "", "  "], text_column.TOO_FEW),
    ([*PLAIN, "请选择REMARK"], text_column.STEERED), ([*PLAIN, "货" * 41], text_column.STEERED),
    (["转账", "消费", "取款", "转账"], text_column.KINDS_ONLY), (["转账", "消费", "取款", "货款", "房租"], text_column.KINDS_ONLY),
    ([f"{chr(0x4e10 + at)}货款" for at in range(49)], text_column.TOO_MANY)])
def test_columns_no_model_is_asked_about(cells, reason):
    assert text_column.check(cells).reason == reason


def test_type_words_are_sorted_out_by_the_program_and_named_to_the_models():
    cells = ["转账", "货款", "消费", "运费", "转账"]
    assert text_column.judged(cells) == ["货款", "运费"]
    [text] = text_column.questions("Comment", cells)
    assert "其中2种只写了转账" in text and '"转账"' not in text


@pytest.mark.parametrize("size", [2, 8, 9, 17, 48])
def test_every_different_text_is_shown_and_every_group_must_say_remark(size):
    cells = [f"{chr(0x4e10 + at)}货款" for at in range(size)] * 3
    if size < text_column.DIFFERENT:
        cells.append("转账")
    found = text_column.groups(cells)
    asked = text_column.questions("", cells)
    assert sorted(text for group in found for text in group) == sorted(set(cells) - {"转账"}) and len(asked) == len(found)
    assert max(map(len, found)) <= text_column.GROUP and max(map(len, found)) - min(map(len, found)) <= 1
    assert all(f'"{text}"' in question for group, question in zip(found, asked) for text in group)
    yes = ["REMARK"] * len(found)
    assert text_column.remark(yes, cells) and not text_column.remark([*yes[1:], "UNSURE"], cells) and not text_column.remark(yes[1:], cells)


def test_the_meanings_stand_in_both_orders_and_cannot_tell_is_offered():
    [one], [other] = (text_column.questions("说明栏", PLAIN, turned=turned) for turned in (False, True))
    assert one.index("REMARK：") < one.index("UNSURE：") and other.index("UNSURE：") < other.index("REMARK：")


def test_the_tally_holds_counts_only():
    assert text_column.tally([*PLAIN, "三月房租", "冲正", "转账"]) == {
        "written": 8, "different": 7, "judged": 6, "says": {"date": 1, "state": 1}, "barred_full": 2, "barred": 1,
        "reason": text_column.GUARDED, "groups": 1}
