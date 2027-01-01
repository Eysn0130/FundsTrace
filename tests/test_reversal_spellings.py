"""Synthetic statements with independent expected movements and reciprocal source positions."""
import csv
from decimal import Decimal
import io
import zipfile

import pytest

from app import table_amount_sign as sign, table_archive, table_import
from app.services import imports
from test_statements_of_unseen_banks import ABOVE, OWN, PARTY, workbook

CLOCKS = ("09:00:00", "09:30:00", "09:34:00", "11:00:00")
TIMES = tuple("2025-03-01 " + clock for clock in CLOCKS)
AMOUNTS = ("50.00", "10.00", "10.00", "5.00")
BALANCES = ("1000.00", "990.00", "1000.00", "995.00")
PAIRED, COUNTED = (1, 4), (1, 2, 3, 4)
STRONG = ("撤销", "撤消", "冲销", "冲消", "抹账", "抹賬", "沖正", "撤单")
ORDINARY = ("未撤消", "撤消失败", "退款", "发票红冲")
FEES = ("冲正手续费", "撤消手续费")


def statement(word, heading="摘要", *, balance=True, other=PARTY, amount="10.00", between=False, extra=()):
    headers = ["交易日期", "交易时间", "借贷标志", "交易金额", "余额", "对方户名", "对方账号", heading, *(k for k, _ in extra)]
    returned = Decimal("990") + Decimal(amount) - (7 if between else 0)
    items = [
        [CLOCKS[0], "贷", AMOUNTS[0], BALANCES[0], "合成乙", PARTY, "转账"],
        [CLOCKS[1], "借", AMOUNTS[1], BALANCES[1], "合成乙", PARTY, "转账"],
        [CLOCKS[2], "贷", amount, f"{returned:.2f}", "合成乙" if other == PARTY else "合成丙", other, word],
        [CLOCKS[3], "借", AMOUNTS[3], f"{returned - 5:.2f}", "合成乙", PARTY, "转账"],
    ]
    for i, row in enumerate(items):
        row.extend(value if i == 2 else "" for _, value in extra)
    if between:
        items.insert(2, ["09:31:00", "借", "7.00", "983.00", "合成丁", "6000990000000000099", "货款"])
    lines = [headers, *(["2025-03-01", *row] for row in items)]
    if not balance:
        for line in lines:
            del line[4]
    return workbook(*ABOVE, *lines)


def bank(word, *, minus=False, columns=None):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=sorted(columns or table_import.BANK_FEEDBACK_31_COLUMNS))
    writer.writeheader()
    for i in range(4):
        negative = i == 2 and minus
        writer.writerow({"交易卡号": OWN, "交易账号": OWN, "交易时间": TIMES[i], "收付标志": "出" if negative else "进出进出"[i],
                         "交易金额": "-10.00" if negative else AMOUNTS[i], "交易余额": BALANCES[i], "交易币种": "CNY",
                         "交易对手账卡号": PARTY, "对手户名": "合成乙", "摘要说明": word if i == 2 else "转账",
                         "交易流水号": f"SYN{i}", "交易是否成功": "01"})
    return out.getvalue().encode("utf-8-sig")


def packed(data):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("交易明细.csv", data)
    return out.getvalue()


def plan(data, suffix=".xlsx", *, structure=True, signs=True):
    if suffix == ".zip":
        return table_archive.parse(io.BytesIO(data), structure_reading=structure, amount_sign=signs, source_name="a.zip")
    return imports._standalone_table(io.BytesIO(data), suffix=suffix, _structure_reading=structure, _source_name="a" + suffix,
                                     _amount_sign=signs, _ordinary_source_posting=True, _auto_event_profile=True)


def membership(result, count=4):
    records = result["records"][-count:]
    assert len(records) == count
    booked = {row["_source_row"] for row in result["rows"]}
    assert len(result["rows"]) == len(booked)
    return (tuple(i for i, row in enumerate(records, 1) if row["record_no"] in booked),
            tuple(i for i, row in enumerate(records, 1)
                  if sign.QUESTION in row["details"] or sign.SUSPECT_REASON_FIELD in row["details"]))


@pytest.mark.parametrize("heading", ("摘要", "备注", "交易类型", "摘要说明"))
@pytest.mark.parametrize("word", STRONG + ORDINARY + FEES)
def test_each_word_in_each_column(heading, word):
    is_bank = heading == "摘要说明"
    result = plan(bank(word), ".csv") if is_bank else plan(statement(word, heading))
    assert membership(result) == (PAIRED if word in STRONG else COUNTED, (3,) if word in FEES else ())
    records = result["records"][-4:]
    start = 2 if is_bank else 4
    assert [r["source_row"] for r in records] == list(range(start, start + 4))
    if word in STRONG:
        assert [sign.reversal_marks(r["details"]) for r in records[1:3]] == [
            ("reversed", start + 2, True), ("reversal", start + 1, True)]
    elif word in FEES:
        assert records[2]["details"][sign.SUSPECT_REASON_FIELD] == sign.OF_THE_REVERSAL


@pytest.mark.parametrize("word", ("撤消", "冲消", "抹賬", "衝正", "撤單", "紅沖", "反交易"))
def test_strong_word_needs_an_original_in_the_right_book(word):
    assert membership(plan(statement(word, balance=False))) == (PAIRED, ())
    assert membership(plan(statement(word, between=True)), 5) == ((1, 3, 5), ())
    for options in ({"amount": "11.00"}, {"other": "6000990000000000099"}):
        assert membership(plan(statement(word, **options))) == (COUNTED, (3,))
    assert membership(plan(statement(word, "XQ"))) == (COUNTED, (2, 3))


@pytest.mark.parametrize("word", ("冲账", "冲帐", "沖賬", "冲回", "沖回"))
def test_conditional_word_keeps_its_proof_requirement(word):
    assert membership(plan(statement(word))) == (PAIRED, ())
    assert membership(plan(statement(word, other="6000990000000000099"))) == (COUNTED, (3,))
    assert membership(plan(statement(word, amount="11.00"))) == (COUNTED, ())
    assert membership(plan(statement(word, balance=False))) == (COUNTED, (3,))
    assert membership(plan(statement(word, between=True)), 5) == ((1, 2, 3, 4, 5), (4,))


@pytest.mark.parametrize("word", ("可撤消", "反沖正", "不是衝正", "未冲消", "非撤单", "撤單失败", "冲正处理中",
                                   "撤消预约", "预授权撤消", "撤單委托", "撤单位账户", "撤单退款", "冲消费积分",
                                   "发票紅沖", "退票", "退货", "退汇", "退汇手续费", "冲账户", "未撤消/退货",
                                   "不可冲消", "可抹賬", "不是沖回", "不是反交易", "未冲回手续费", "委托撤消", "账户撤單"))
def test_unrelated_meanings_never_cancel_a_payment(word):
    assert membership(plan(statement(word))) == (COUNTED, ())
    assert membership(plan(bank(word), ".csv")) == (COUNTED, ())


@pytest.mark.parametrize("word", ("借款冲销", "撤消担保金", "诉讼撤销退费", "冲正器退货", "押金冲销", "撤单 重新下单",
                                   "冲正后重新付款", "消费撤消/退货", "撤销/退款", "退货/撤单", "冲正或退货", "消費撤銷／退貨"))
def test_a_sentence_or_a_mixed_label_and_a_round_trip_do_not_prove_a_reversal(word):
    assert membership(plan(statement(word))) == (COUNTED, (3,))
    assert membership(plan(statement(word, amount="11.00"))) == (COUNTED, ())
    assert membership(plan(statement(word, "交易类型", other="6000990000000000099"))) == (COUNTED, (3,))
    assert membership(plan(bank(word), ".csv")) == (COUNTED, (3,))


@pytest.mark.parametrize("word", ("冲正手续费", "沖正手续费", "衝正查询费", "撤消手续费", "撤单手续费", "抹賬手续费",
                                   "冲回手续费", "沖賬手续费", "冲 正手续费", "冲 正 手续费"))
def test_identified_fee_does_not_raise_a_second_unread_column_question(word):
    for heading in ("摘要", "备注1", "客户备注"):
        result = plan(statement(word, heading))
        assert membership(result) == (COUNTED, (3,))
        details = result["records"][-2]["details"]
        assert details[sign.SUSPECT_REASON_FIELD] == sign.OF_THE_REVERSAL
        assert sign.QUESTION not in details
    for data, ext in ((bank(word), ".csv"), (packed(bank(word)), ".zip")):
        assert membership(plan(data, ext)) == (COUNTED, (3,))


def test_independent_mark_denial_and_statement_do_not_share_a_verdict():
    for heading, value in (("衝正标志", "否"), ("冲正标志", "未衝正"), ("备注", "未撤消"), ("交易类型", "非冲正")):
        assert membership(plan(statement("消费撤消", extra=[(heading, value)]))) == (COUNTED, (3,))
    for word in ("未冲正", "未撤消", "不是抹賬"):
        disputed = plan(statement(word, extra=[("衝正标志", "是")]))
        assert membership(disputed) == (COUNTED, (3,))
        assert disputed["records"][-2]["details"][sign.SUSPECT_REASON_FIELD] == sign.MARK_DISAGREES
    for word, denial in (("冲回", "未冲回"), ("不是冲正", "沖回")):
        assert membership(plan(statement(word, extra=[("备注", denial)]))) == (COUNTED, (3,))
    for extra in ([("备注", "衝正")], [("冲正标志", "是")]):
        assert membership(plan(statement("冲正手续费", extra=extra))) == (PAIRED, ())
    for word in ("手续费冲正", "冲正费", "订单支付撤消", "冲正-酒店房费", "红字冲销", "抹賬-保险理赔"):
        assert membership(plan(statement(word))) == (PAIRED, ())


def test_replay_keeps_both_sides_of_the_frozen_reading():
    inputs = statement("消费撤消"), bank("消费撤消"), statement("冲正手续费"), bank("冲正手续费")
    for version, signs in ((36, 32), (True, True), (36, 32), (True, 32), (36, True), (35, 31), (28, 29), (27, 29)):
        current = version is signs is True

        def read(raw, suffix):
            return membership(plan(raw, suffix, structure=version, signs=signs))

        assert read(inputs[0], ".xlsx") == ((PAIRED, ()) if current else (COUNTED, () if version == 27 else (2, 3)))
        assert read(inputs[2], ".xlsx") == ((PAIRED, ()) if version == 27 else (COUNTED, (3,)))
        for ext, wrap in ((".csv", bytes), (".zip", packed)):
            assert read(wrap(inputs[1]), ext) == ((PAIRED, ()) if current else (COUNTED, ()))
            assert read(wrap(inputs[3]), ext) == ((COUNTED, (3,)) if current else (PAIRED, ()))


@pytest.mark.parametrize("word", ("借款冲消", "消费撤消/退货", "沖賬", "冲回"))
def test_only_an_earlier_opposite_movement_of_the_same_currency_within_a_week_can_raise_a_doubt(word):
    def read(day, side="贷", currency="CNY", *, descending=False):
        lines = [
            ["2025-03-01 09:00:00", OWN, PARTY, "贷", "50.00", "CNY", "转账"],
            ["2025-03-01 09:30:00", OWN, PARTY, "借", "10.00", "CNY", "转账"],
            [day + " 09:34:00", OWN, PARTY, side, "10.00", currency, word],
            ["2025-03-10 11:00:00", OWN, PARTY, "借", "5.00", "CNY", "转账"],
        ]
        data = workbook(["交易时间", "本方账号", "对方账号", "借贷标志", "交易金额", "交易币种", "摘要"],
                        *(lines[::-1] if descending else lines))
        return membership(plan(data))

    assert read("2025-03-08") == (COUNTED, (3,))
    assert read("2025-03-08", descending=True) == (COUNTED, (2,))
    assert read("2025-03-09") == (COUNTED, ())
    assert read("2025-03-02", side="借") == (COUNTED, ())
    assert read("2025-03-02", currency="USD") == (COUNTED, ())
