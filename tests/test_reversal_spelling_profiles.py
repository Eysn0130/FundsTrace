"""Closed forms, strict evidence, fallback and replay must use the same frozen vocabulary."""
import csv
import io
import json
import re

import pytest

from app import feedback_cancellations, feedback_import, reversal_spelling, source_posting_scope
from app import table_amount_sign as sign, table_cancellations, table_import, table_status, table_structure_reading as structure
from test_feedback_cancellations import assert_unmatched, parse as parse_legacy, round_trip as legacy_rows
from test_reversal_spellings import AMOUNTS, BALANCES, COUNTED, OWN, PAIRED, PARTY, TIMES, bank, membership, packed, plan
from test_table_cancellations import COLUMNS, round_trip, source


FAMILIES = {
    "撤销": ("撤销", "撤消", "撤銷", "撤 消", "撤单", "撤單"),
    "冲正": ("冲正", "沖正", "衝正", "冲 正"),
    "冲销": ("冲销", "冲消", "沖銷", "沖消", "衝銷"),
    "抹账": ("抹账", "抹帐", "抹賬", "抹帳"),
    "红冲": ("红冲", "紅沖", "红沖"),
    "冲账": ("冲账", "冲帐", "沖賬", "沖帳", "冲賬"),
}


@pytest.mark.parametrize("word", FAMILIES)
def test_matching_positions_and_semantic_readers(word):
    expression = re.compile(reversal_spelling.pattern(word))

    def read(text):
        flag = sign.compound_flag("贷-" + text)
        return (sign.reversal(text), sign.offset(text), sign.charge_of_reversal(text + "手续费"),
                sign.mark_heading("是否" + text), sign.marked(text + "标志", "是"),
                sign.marked("冲正标志", "已" + text), sign.silent_heading("被" + text + "流水号"),
                flag and flag["mark"], table_status.action("预授权" + text), table_status.limit_label("预授权" + text),
                [table_status.status([("交易状态", label, "state")]) for label in ("已" + text, "未" + text, text + "失败")],
                list(source_posting_scope._claims("本笔已" + text, 0, statement_field=False, mention=False, identifiers=False)),
                feedback_cancellations.cancellation_text({"摘要说明": "已" + text, "备注": "", "交易类型": ""}))

    for written in FAMILIES[word]:
        text = "代付" + written + "，原流水号SYN104001"
        assert expression.search(text).span() == (2, 2 + len(written))
        assert len(reversal_spelling.plain(text)) == len(text)
        assert reversal_spelling.plain(text)[2 + len(written):] == "，原流水号SYN104001"
        assert reversal_spelling.read(text) == text
        with structure.reading(True):
            assert sign.original_number(text) == "SYN104001"
            assert read(written.replace(" ", "")) == read(word)
            assert sign.reversal(written) == (word != "冲账")
            assert sign.offset(written) == (word == "冲账")
            assert not sign.reversal("未" + written)
            assert not sign.offset("未" + written)
        assert sign.reversal(written, later=True) == (word != "冲账")
        assert sign.offset(written, later=True) == (word == "冲账")


def test_guarded_tokens_and_position_preservation():
    expression = re.compile(reversal_spelling.pattern("撤销|冲销|冲正|抹账|红冲"))
    for value in ("取消", "冲消费积分", "撤单位", "撤单退款", "撤單返还", "消费", "某單位銷售部"):
        assert reversal_spelling.plain(value) == value
        assert not expression.search(value)
    assert reversal_spelling.plain("撤消消费") == "撤销消费"
    assert reversal_spelling.plain("冲消费用") == "冲销费用"


def test_cached_headings_and_status_follow_the_reading_even_after_a_pause():
    for version in (36, True, 36, False, True, 24, True):
        current = version is True
        with structure.reading(version):
            assert table_import._reversal_mark_columns(["衝正标志"]) == ((0,) if current else ())
            assert sign.silent_heading("被撤消流水号") == ("original" if current else None)
            assert sign.compound_flag("贷-撤消")["mark"] == ("reversal" if current else None)
            assert table_status.told_failure("备注", "本笔已撤單") is current
            structure.pause(fixed=True)
            assert not structure.expanded_headings()
            assert sign.reversal("抹賬") is current
            assert sign.reversal("冲正手续费") is not current
            assert sign.charge_of_reversal("冲正手续费") is current
    assert not structure.reversal_words()


def uniform(word):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=sorted(table_import.UNIFORM_FEEDBACK_37_COLUMNS))
    writer.writeheader()
    for i in range(4):
        writer.writerow({"交易时间": TIMES[i], "本方账号": OWN, "查询账号": OWN, "本方卡号": OWN, "查询卡号": OWN,
                         "交易对方账号": PARTY, "交易对方名称": "合成乙", "交易金额": AMOUNTS[i], "交易余额": BALANCES[i],
                         "币种": "CNY", "借贷标志": "进出进出"[i], "交易是否成功": "01", "交易流水号": f"SYN{i}",
                         "交易摘要": word if i == 2 else "转账"})
    return out.getvalue().encode("utf-8-sig")


@pytest.mark.parametrize("word", ("撤销", "撤消", "冲消", "抹賬", "紅沖", "反交易", "撤单", "衝正", "冲正手续费", "冲正查询费"))
def test_fixed_layouts_archive_and_signed_evidence(word):
    fee = word.endswith("费")
    expected = (COUNTED, (3,)) if fee else (PAIRED, ())
    for raw in (bank(word), uniform(word)):
        assert membership(plan(raw, ".csv")) == expected
        assert membership(plan(packed(raw), ".zip")) == expected
    signed = plan(bank(word, minus=True), ".csv")
    assert membership(signed) == expected
    notes = signed["records"][-2]["details"]
    if fee:
        assert notes["source_signed_amount"] == "-10.00"
        back = next(row for row in signed["rows"] if row["_source_row"] == signed["records"][-2]["record_no"])
        assert (back["payer_account"], back["payee_account"], str(back["amount"])) == (PARTY, OWN, "10.00")
    else:
        posting = json.loads(notes["reversal_posting"])
        assert (posting["sign"], posting["flag"], posting["amount"]) == ("-", "out", "10.00")


@pytest.mark.parametrize("word", ("冲正", "衝正", "撤消", "抹賬", "冲消", "消费撤消", "冲正手续费", "未撤消", "撤消失败"))
def test_strict_pair_or_fallback_requires_the_original_evidence(word):
    strict = word in ("冲正", "衝正", "撤消")
    pair = strict or word in ("抹賬", "冲消", "消费撤消")
    rows = round_trip()
    rows[-1]["摘要说明"] = word
    for columns in (COLUMNS, feedback_import.COLUMNS, (*COLUMNS[:-1], "不明字段")):
        raw, archive = source(rows, header=columns)
        parsed = plan(archive, ".zip")
        assert membership(parsed, 3)[0] == ((1,) if pair else (1, 2, 3))
        first, second = parsed["records"][-2:]
        if strict and columns in (COLUMNS, feedback_import.COLUMNS):
            expected = [{"original_record_no": 2, "cancellation_record_no": 3, "witness_record_no": 1}]
            assert parsed["cancellations"] == table_cancellations.validate_evidence(parsed["records"]) == expected
            assert [r["reason_code"] for r in (first, second)] == ["matched_cancellation"] * 2
            assert second["details"]["cancellation_amount"] == "-10.00"
            assert second["details"]["cancellation_action"] == "affirmative"
        else:
            assert not parsed["cancellations"]
            assert [r["reason_code"] for r in (first, second)] == ["reversal_pair" if pair else "transaction_valid"] * 2
        if pair:
            assert sign.reversal_marks(first["details"]) == ("reversed", 4, True)
            assert sign.reversal_marks(second["details"]) == ("reversal", 3, True)
        if word.endswith("费"):
            assert membership(parsed, 3)[1] == (3,)
        if columns == COLUMNS:
            standalone = plan(raw, ".csv")
            assert membership(standalone, 3) == (((1,) if pair else (1, 2, 3)), (3,) if word.endswith("费") else ())


def test_legacy_feedback_does_not_inherit_the_current_strict_vocabulary():
    old = legacy_rows()
    assert len(parse_legacy(old)["cancellations"]) == 1
    old[-1]["摘要说明"] = "撤消"
    assert_unmatched(parse_legacy(old))
    with structure.reading(True):
        assert feedback_cancellations.cancellation_text(old[-1])
    assert_unmatched(parse_legacy(old))


@pytest.mark.parametrize("word", ("冲正手续费", "冲正查询费", "撤消手续费", "冲回手续费"))
def test_projection_retains_the_same_single_charge_warning(monkeypatch, word):
    from app import native, statement_field_plan
    from test_statement_field_plan_112 import exact

    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["交易流水号", "交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "交易后余额", "币种", "摘要", "记录状态"])
    for i in range(64):
        writer.writerow([f"REF-A-{i:08d}", f"2032-02-29 13:42:11.{i:06d}", "000-1101", "000-3201",
                         "收入" if i % 2 else "支出", "10.12" if i in (16, 17) else f"{20 + i}.12", "", "USD",
                         word if i == 17 else "合成转账", ""])
    data = stream.getvalue().encode("utf-8-sig")

    def read():
        return table_import.parse(data, suffix=".csv", profile=table_import.BANK_SOURCE_ARCHIVE_PROFILE,
                                  _structure_reading=True, _amount_sign=True,
                                  reference_policy=table_import.TRANSACTION_REFERENCE_POLICY)

    with monkeypatch.context() as off:
        off.setattr(native, "module", None)
        reference = read()
    accepted = []
    call = statement_field_plan._Window.__call__

    def observe(window, *args, **kwargs):
        result = call(window, *args, **kwargs)
        if window.accepted is not None:
            accepted.append(kwargs["source_row"])
        return result

    monkeypatch.setattr(statement_field_plan._Window, "__call__", observe)
    actual = read()
    assert [r["source_row"] for r in actual["records"] if r["details"].get(sign.SUSPECT_REASON_FIELD)] == [19]
    assert actual["records"][17]["details"][sign.SUSPECT_REASON_FIELD] == sign.OF_THE_REVERSAL
    assert len(actual["rows"]) == 64
    assert exact(actual) == exact(reference)
    if statement_field_plan.enabled():
        assert accepted == [i for i in range(2, 66) if i != 19]
