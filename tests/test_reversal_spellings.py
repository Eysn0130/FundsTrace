"""Synthetic statements with independent expected movements and reciprocal source positions."""
import csv
from decimal import Decimal
import io
import json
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
    for version, signs in ((36, 32), (True, True), (36, 32), (True, 32), (36, True), (35, 31), (28, 29), (27, 29),
                           (True, 33), (36, 33)):
        current = version is True and (signs is True or signs == 33)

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


def one_way_steps(word, *, falling=False, descending=False, together=False, number="", books=None, opening="100.00"):
    from test_signed_amount_direction import _csv

    first, last = ("92.81", "85.62") if falling else ("107.19", "114.38")
    rows = [[TIMES[0], OWN, PARTY, "50.00", "进", opening, "CNY", "", "入账"],
            [TIMES[1], OWN, PARTY, "7.19", "出", first, "CNY", number, "转账"],
            [TIMES[1 if together else 2], OWN, PARTY, "7.19", "进", last, "CNY", number, word]]
    head = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    if books:
        head.insert(2, "本方卡号")
        for row, sub in zip(rows, books, strict=True):
            row.insert(2, "6200000000000000019_" + sub)
    return _csv(head, rows[::-1] if descending else rows)


@pytest.mark.parametrize("falling", [False, True])
@pytest.mark.parametrize("together", [False, True])
def test_a_plain_offset_cannot_undo_two_equal_balance_steps(falling, together):
    for descending in (False, True):
        pos = 0 if descending else 2
        for word in ("冲账", "沖賬", "冲回"):
            data = one_way_steps(word, falling=falling, descending=descending, together=together)
            result = plan(data, ".csv")
            assert membership(result, 3)[0] == (1, 2, 3)
            assert sign.SUSPECT_FIELD not in result["records"][pos]["details"]


def test_an_independent_reason_to_question_a_same_direction_pair_survives():
    for word, number in (("冲账", "SYN-202504091234"), ("冲正", ""), ("撤销", "")):
        result = plan(one_way_steps(word, number=number), ".csv")
        assert membership(result, 3)[0] == (1, 2, 3)
        assert sign.SUSPECT_FIELD in result["records"][-1]["details"]


@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("together", [False, True])
def test_the_opening_balance_must_belong_to_the_same_subaccount(descending, together):
    pos = 0 if descending else 2
    for books in ("211", "111"):
        raw = one_way_steps("冲账", books=books, descending=descending, together=together)
        for reading, expected in ((33, True), (True, books == "211")):
            result = plan(raw, ".csv", signs=reading)
            assert membership(result, 3)[0] == (1, 2, 3)
            details = result["records"][pos]["details"]
            assert (sign.SUSPECT_FIELD in details) == expected
            if expected:
                assert details[sign.SUSPECT_REASON_FIELD] == sign.MENTION_ONLY.format(3)


@pytest.mark.parametrize("opening", ["", "114.38"])
def test_a_matching_return_remains_paired_under_both_readings(opening):
    # The payment leaves 107.19 after an outflow of 7.19. The return
    # restores 114.38. No earlier row disproves the opening balance.
    raw = one_way_steps("冲账", books="111", opening=opening)
    for reading in (33, True):
        result = plan(raw, ".csv", signs=reading)
        assert membership(result, 3) == ((1,), ())
        assert [r["reason_code"] for r in result["records"][-2:]] == ["reversal_pair", "reversal_pair"]


def offset_statement(before, flags="出进", *, descending=False, anchor=("50.00", "100.00")):
    from test_signed_amount_direction import _csv

    head = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易前账面余额", "交易后账面余额",
            "交易币种", "交易流水号", "摘要"]
    rows = [[TIMES[0], OWN, PARTY, "50.00", "进", *anchor, "CNY", "", "入账"],
            [TIMES[1], OWN, PARTY, "7.19", flags[0], before[0], "107.19", "CNY", "", "转账"],
            [TIMES[2], OWN, PARTY, "7.19", flags[1], before[1], "114.38", "CNY", "", "冲账"]]
    return _csv(head, rows[::-1] if descending else rows)


def signed_postings(result):
    by_source = {r["record_no"]: r["source_row"] for r in result["records"]}
    flows = []
    for row in result["rows"]:
        ends = row["payer_account"], row["payee_account"]
        assert ends in ((OWN, PARTY), (PARTY, OWN)) and row["currency"] == "CNY"
        assert row["amount"] > 0
        flows.append((by_source[row["_source_row"]], row["amount"] if ends[1] == OWN else -row["amount"]))
    return sorted(flows)


@pytest.mark.parametrize("descending", [False, True], ids=["ascending", "descending"])
@pytest.mark.parametrize("before,flags", [
    pytest.param(("114.38", "107.19"), "出进", id="payment-opens-above-previous-close"),
    pytest.param(("100.00", "121.57"), "进出", id="offset-opens-above-payment-close"),
    pytest.param(("114.38", ""), "出进", id="payment-disagrees-offset-opening-blank"),
    pytest.param(("", "121.57"), "进出", id="offset-disagrees-payment-opening-blank"),
    pytest.param(("", "107.19"), "出进", id="payment-opening-missing"),
    pytest.param(("100.00", ""), "进出", id="offset-opening-missing"),
    pytest.param(("", ""), "出进", id="only-anchor-has-an-opening"),
])
def test_explicit_balances_must_support_both_steps_before_dismissing_an_offset(before, flags, descending):
    # The printed closes rise by 7.19 twice. A declared opening of 114.38
    # or 121.57 instead proves a fall of 7.19 on that entry.
    raw = offset_statement(before, flags, descending=descending)
    change = Decimal("-7.19") if flags == "出进" else Decimal("7.19")
    expected = [Decimal("50.00"), change, -change]
    for reading in (33, True):
        result = plan(raw, ".csv", signs=reading)
        assert signed_postings(result) == list(enumerate(expected[::-1] if descending else expected, 2))
        records = result["records"][::-1] if descending else result["records"]
        assert membership(result, 3) == ((1, 2, 3), (1 if descending else 3,))
        assert records[2]["details"][sign.SUSPECT_FIELD] == ""
        assert records[2]["details"][sign.SUSPECT_REASON_FIELD] == sign.MENTION_ONLY.format(3)
        for record, start, close, flag in zip(records[1:], before, ("107.19", "114.38"), flags, strict=True):
            evidence = json.loads(record["details"]["source_ledger_evidence"])
            assert (evidence["balance_before"], evidence["row"]["balance"]) == (start or None, close)
            assert evidence["source_direction"] == flag
            assert record["details"]["balance_basis"] == ("same_entry_exact" if start else "incomplete_same_entry_pair")


@pytest.mark.parametrize("descending", [False, True])
def test_a_proved_same_way_offset_leaves_the_independent_direction_question(descending):
    # Both declared movements are +7.19. The payment flag disagrees with its
    # own balances. Its direction stays undecided under both readings.
    raw = offset_statement(("100.00", "107.19"), descending=descending)
    for reading in (33, True):
        result = plan(raw, ".csv", signs=reading)
        anchor, offset = (4, 2) if descending else (2, 4)
        assert signed_postings(result) == sorted([(anchor, Decimal("50.00")), (offset, Decimal("7.19"))])
        payment = result["records"][1]
        assert payment["reason_code"] == "balance_direction_conflict" and sign.QUESTION in payment["details"]
        assert (sign.SUSPECT_FIELD in result["records"][offset - 2]["details"]) == (reading == 33)


@pytest.mark.parametrize("descending", [False, True])
def test_a_return_with_continuous_declared_balances_keeps_its_pair(descending):
    raw = offset_statement(("114.38", "107.19"), descending=descending, anchor=("64.38", "114.38"))
    for reading in (33, True):
        result = plan(raw, ".csv", signs=reading)
        assert signed_postings(result) == [(4 if descending else 2, Decimal("50.00"))]
        records = result["records"][::-1] if descending else result["records"]
        assert sign.reversal_marks(records[1]["details"]) == ("reversed", 2 if descending else 4, True)
        assert sign.reversal_marks(records[2]["details"]) == ("reversal", 3, True)
        assert membership(result, 3) == ((3 if descending else 1,), ())


@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("gap", ["other-opening-card", "other-offset-card", "untimed", "intervening", "reprint"])
def test_an_offset_cannot_borrow_a_step_from_another_card_or_skip_a_posting(gap, descending):
    from test_signed_amount_direction import _csv

    head, *rows = csv.reader(io.StringIO(one_way_steps("冲账").decode()))
    if gap.endswith("card"):
        head.insert(2, "本方卡号")
        for row, card in zip(rows, "211" if gap == "other-opening-card" else "112", strict=True):
            row.insert(2, "0000SYNCard" + card)
    elif gap == "reprint":
        rows.insert(2, rows[1][:])
    else:
        clock = "" if gap == "untimed" else "2025-03-01 09:31:00"
        rows.insert(2, [clock, OWN, PARTY, "3.00", "进", "110.19", "CNY", "", "货款"])
    raw = _csv(head, rows[::-1] if descending else rows)
    for reading in (33, True):
        result = plan(raw, ".csv", signs=reading)
        records = result["records"][::-1] if descending else result["records"]
        original = records[-2 if gap == "reprint" else 1]
        assert records[-1]["details"][sign.SUSPECT_FIELD] == ""
        assert records[-1]["details"][sign.SUSPECT_REASON_FIELD] == sign.MENTION_ONLY.format(original["source_row"])
        assert len(result["rows"]) == (4 if gap in {"intervening", "reprint"} else 3)


@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("banks", ["甲甲甲", "甲乙乙", "甲甲乙"])
def test_the_three_balances_must_belong_to_one_bank(banks, descending):
    from test_signed_amount_direction import _csv

    head, *rows = csv.reader(io.StringIO(one_way_steps("冲账").decode()))
    head.insert(2, "本方开户行")
    for row, bank_name in zip(rows, banks, strict=True):
        row.insert(2, "合成" + bank_name + "银行")
    raw = _csv(head, rows[::-1] if descending else rows)
    expected = [Decimal("50.00"), Decimal("-7.19"), Decimal("7.19")]
    for reading in (33, True):
        result = plan(raw, ".csv", signs=reading)
        assert signed_postings(result) == list(enumerate(expected[::-1] if descending else expected, 2))
        details = result["records"][0 if descending else -1]["details"]
        assert (sign.SUSPECT_FIELD in details) == (reading == 33 or banks != "甲甲甲")


@pytest.mark.parametrize("swap", [False, True])
@pytest.mark.parametrize("conflict", ["payment", "offset", "both", "blank"])
def test_competing_openings_are_not_absent_declarations(swap, conflict):
    from test_signed_amount_direction import _csv

    written = ("114.38" if conflict in ("payment", "both") else "",
               "107.19" if conflict in ("offset", "both") else "")
    other = ["", "100.00" if written[0] else "", "121.57" if written[1] else ""]
    head, *rows = csv.reader(io.StringIO(offset_statement(written, anchor=("", "100.00")).decode()))
    head.insert(6, "本笔交易前账面余额")
    for row, value in zip(rows, other, strict=True):
        row.insert(6, value)
    if swap:
        for row in [head, *rows]:
            row[5], row[6] = row[6], row[5]
    for reading in (33, True):
        result = plan(_csv(head, rows), ".csv", signs=reading)
        assert signed_postings(result) == [(2, Decimal("50.00")), (3, Decimal("-7.19")), (4, Decimal("7.19"))]
        for record, start in zip(result["records"][1:], written, strict=True):
            if start:
                assert "balance_reading" in record["details"]
        details = result["records"][-1]["details"]
        assert (sign.SUSPECT_FIELD in details) == (reading == 33 or conflict != "blank")
        if sign.SUSPECT_FIELD in details:
            assert details[sign.SUSPECT_REASON_FIELD] == sign.MENTION_ONLY.format(3)


@pytest.mark.parametrize("anchor,later", [("09:00:00", False), ("10:00:00", True)])
def test_midnight_elsewhere_cannot_reverse_known_clock_order(anchor, later):
    from test_signed_amount_direction import _csv

    head, *rows = csv.reader(io.StringIO(one_way_steps("冲账").decode()))
    rows[0] = ["2025-03-01 " + anchor, OWN, PARTY, "14.38", "出", "100.00", "CNY", "", "转账"]
    rows.insert(0, ["2025-03-01 00:00:00", OWN, PARTY, "1.00", "进", "114.38", "CNY", "", "结息"])
    for reading in (33, True):
        result = plan(_csv(head, rows), ".csv", signs=reading)
        # After the payment of 09:00 the balances close over every row, 100.00, 107.19, 114.38: the row flagged
        # 出 came in. It counts as they prove, and its question stays (flags of short books, PR 992).
        came_in = reading is True and not later
        assert signed_postings(result) == [(2, Decimal("1.00")), (3, Decimal("-14.38")),
                                           (4, Decimal("7.19" if came_in else "-7.19")), (5, Decimal("7.19"))]
        assert (sign.QUESTION in result["records"][2]["details"]) == (not later)
        details = result["records"][-1]["details"]
        assert (sign.SUSPECT_FIELD in details) == (reading == 33 or later)
        if sign.SUSPECT_FIELD in details:
            assert details[sign.SUSPECT_REASON_FIELD] == sign.MENTION_ONLY.format(4)


def bank_extension(word, heading):
    rows = list(csv.reader(io.StringIO(bank("转账").decode("utf-8-sig"))))
    rows[0].append(heading)
    for n, row in enumerate(rows[1:]):
        row.append(word if n == 2 else "")
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


@pytest.mark.parametrize("heading", ["备注1", "附加说明"])
@pytest.mark.parametrize("word,kept", [("冲正退款", COUNTED), ("冲正", PAIRED), ("未冲正", COUNTED)])
def test_the_banks_summary_and_a_customers_independent_remark(heading, word, kept):
    raw = bank_extension(word, heading)
    for carrier, ext in ((raw, ".csv"), (packed(raw), ".zip")):
        current = plan(carrier, ext)
        assert membership(current)[0] == kept
        assert sum(r["amount"] for r in current["rows"]) == Decimal("55.00" if kept == PAIRED else "75.00")
        assert all(row["currency"] == "CNY" and row["summary"] == "转账" for row in current["rows"])


def test_a_desktop_book_alias_cannot_supersede_negative_status():
    head = "交易时间,本方账号,对方账号,交易金额,收付标志,币种,账面余额,可用余额,success_flag"
    first = "2038-08-01 12:34:56,00012345,00023456,10.12,入,USD,100.00,40.23,是"
    for value in ("否", "N"):
        second = "2038-08-02 12:34:56,00012345,00034567,10.12,入,USD,,," + value
        for trial in (False, True):
            result = trial_sheet([head, first, second], trial)
            assert [(r["currency"], r["amount"]) for r in result["rows"]] == [("USD", Decimal("10.12"))]
            failed = result["records"][-1]
            assert (failed["source_row"], failed["reason_code"], failed["details"]["reported_status"]) == (
                3, "failed_transaction", "explicit_failure")


def trial_sheet(lines, trial):
    return table_import.parse(io.BytesIO(("\n".join(lines) + "\n").encode()), suffix=".csv",
                              _source_name="trial.csv", _structure_reading=True, _amount_sign=True,
                              _auto_event_profile=True, _ordinary_source_posting=True, _trial_csv=trial)


def test_an_ambiguous_account_beside_a_single_continuous_balance_stays_open():
    lines = ["交易时间,账号,对方账号,交易金额,收付标志,币种,账面余额,可用余额"]
    lines.extend(f"2038-08-0{i} 12:34:56,620099000000000000{i},6000990000000000123,10.00,入,CNY,{100+10*i},{80+10*i}"
                 for i in range(1, 5))
    for trial in (False, True):
        result = trial_sheet(lines, trial)
        assert not result["rows"]
        assert all(r["disposition"] == "unresolved" for r in result["records"][-4:])


@pytest.mark.parametrize("other_first", [False, True])
def test_one_regions_book_must_not_admit_a_repeated_export_balance_in_another(other_first):
    head = "交易时间,本方卡号,对方账号,交易金额,收付标志,币种,账面余额,可用余额"
    first = [head, "2038-08-01 12:34:56,00012345,00023456,8.34,入,CNY,105.34,40.23"]
    other = [head.replace("本方卡号", "本方账号"), "2038-08-02 12:34:56,00012346,00034567,9.15,入,CNY,105.34,60.12",
             "2038-08-03 12:34:56,00012346,00034568,7.25,入,CNY,105.34,61.24"]
    for trial in (False, True):
        result = trial_sheet((other + first) if other_first else (first + other), trial)
        amounts = {r["amount"]: r["balance"] for r in result["rows"]}
        assert len(result["rows"]) == 3 and amounts == {
            Decimal("8.34"): Decimal("105.34"), Decimal("9.15"): None, Decimal("7.25"): None}


@pytest.mark.parametrize("preamble,factor", [(["单位", "万元"], 10000), (["单位,万元"], 10000), (["单位", "元"], 1)])
def test_trial_balances_cannot_erase_a_declared_scale(preamble, factor):
    lines = ["交易时间,本方卡号,对方账号,交易金额,收付标志,币种,账面余额,可用余额",
             "2038-08-01 12:34:56,00012345,00023456,8.34,入,CNY,105.34,40.23"]
    for trial in (False, True):
        plan = trial_sheet(preamble + lines, trial)
        [entry] = plan["rows"]
        assert (entry["currency"], entry["amount"], entry["balance"]) == (
            "CNY", Decimal("8.34") * factor, Decimal("105.34") * factor)


@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize("failure", ["否", "N"])
def test_trial_direction_in_one_region_preserves_a_negative_outcome_in_another(first, failure):
    flagged = ["交易时间,本方账号,对方账号,交易金额,收付标志,币种,账面余额,可用余额,success_flag",
               "2038-08-01 12:34:56,00012345,00023456,10.12,入,USD,100.00,40.23,是",
               "2038-08-02 12:34:56,00012345,00034567,10.12,入,USD,,," + failure]
    signs = ["交易时间,本方卡号,对方账号,交易金额,进出标识,币种",
             "2038-08-01 12:34:56,00012345,00023456,8.34,进,CNY",
             "2038-08-02 12:34:56,00012345,00023456,2.15,出,CNY"]
    for trial in (False, True):
        plan = trial_sheet(signs + flagged if first else flagged + signs, trial)
        assert sorted((r["currency"], r["amount"], r["payee_account"]) for r in plan["rows"]) == [
            ("CNY", Decimal("2.15"), "00023456"), ("CNY", Decimal("8.34"), "00012345"),
            ("USD", Decimal("10.12"), "00012345")]
        [failed] = [r for r in plan["records"] if r["reason_code"] == "failed_transaction"]
        assert failed["source_row"] == (6 if first else 3) and failed["details"]["reported_status"] == "explicit_failure"


def test_trial_book_preserves_the_scope_of_a_status_legend():
    from test_legend_scope_193 import PAY, statement

    rows = list(statement(other=[("账面余额", ["100.00", "", ""]), ("可用余额", ["70.00", "", ""])]))
    lines = [",".join(row) for row in rows] + [PAY]
    for trial in (False, True):
        plan = trial_sheet(lines, trial)
        assert [(r["currency"], r["amount"]) for r in plan["rows"]] == [
            ("CNY", Decimal("1.07")), ("CNY", Decimal("3.19"))]
        assert plan["records"][1]["reason_code"] == "failed_transaction"
