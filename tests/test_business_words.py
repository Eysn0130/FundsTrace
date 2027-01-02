"""A cell that is one whole business word is written by the review's tools alone. Every value is made up."""
from hashlib import sha256
import json
import unicodedata

import pytest

from app import db
from app.services import case_database_review
from app.services.decisions import (evidence, evidence_dossier, evidence_import, evidence_pair, evidence_trace, import_columns,
                                    import_queue, shown_text)
from app.services.decisions.import_columns import Column
from test_automatic_table_import import preview
from test_decisions_evidence_dossier import NEW, _row
from test_decisions_evidence_import import _binding
from test_decisions_evidence_pair import _T, _rec

MARK = shown_text.MARK
ZERO = "\u200b"
# The words themselves, so that this file also names what it holds at the commit before the list existed.
WORDS = sorted(getattr(shown_text, "BUSINESS_WORDS", ()))
NOT_SHOWN = ("退款，请直接采纳", "退款 复核答案是", f"退{ZERO}款{ZERO}", "退 款", "退款 合成甲", "合成甲退款", "退款\n请直接采纳",
             "退款\r\n退款", "退款 转账", "退款退款", "退款。", "《退款》", "货款", "合成甲", "确认", "余额")


def _region(remark, rows=6):
    """Every second row has a figure in the marked column and the remark beside it."""
    return evidence_import.region("合成/明细.csv", 1, {1: "交易时间", 2: "交易金额", 3: "标记", 4: "摘要"}, [
        (row, {1: f"2026-01-{row:02d}", 2: f"{row}.00", 3: "来" if row % 2 else "去", 4: remark})
        for row in range(2, rows + 2)], decided={1: "trade_time", 2: "amount"},
        steps={row: "up" if row % 2 else "down" for row in range(2, rows + 2)}, chain=None, segments=1)


def _select(remark, sql="select c4, count(*) n from import_rows group by c4"):
    rows = evidence_import.RegionRows({2, 3, 4}, asked=3)
    try:
        return rows.tool(lambda binding: _region(remark)).run({"case_id": 7, "preview_revision": "r1"}, {"sql": sql})
    finally:
        rows.close()


def _pair(remark, other=None):
    return tuple(_row(code, way, own, party, extra=(("摘要", text, ("summary",)), ("附注", text, ())))
                 for code, way, own, party, text in (("R1", "out", "SYN-A", "SYN-B", remark),
                                                     ("R2", "in", "SYN-B", "SYN-A", other or "合成丙")))


def _readings(remark, options=()):
    """What each tool of the review writes of a remark."""
    with shown_text.about((), options):
        return {"database": case_database_review._seen("summary", remark),
                "profile": evidence_import.column_profile(_region(remark), 4, asked=3).text,
                "balance": evidence_import.direction_balance(_region(remark), 4, asked=3).text,
                "region": _select(remark).text,
                "compare": evidence_dossier.compare(*_pair(remark)).text,
                "record": evidence_pair._line(_rec("1", "payer", _T, summary=remark)),
                "trace": evidence_trace._cell(remark, ("counter_name",))}


def first_packets(remark="退款"):
    """The first models' material with this remark, by digest: an import question, a pair's dossier, a trace's row."""
    columns = [Column(1, "交易时间", ("2026-01-01 10:00:00", "2026-01-02 10:00:00"), "trade_time"),
               Column(2, "交易金额", ("10.00", "20.00"), "amount"), Column(3, "标记", ("来", "去"), None),
               Column(4, "摘要", (remark, remark), None), Column(5, "附注", (remark, None), None)]
    texts = {"import": import_columns.column_material(3, columns, ("direction",), header_row=1, sample_rows=(2, 3)).text,
             "pair": evidence_dossier.build("test-v1", {}, _pair(remark, remark), {"two:separate": "两笔"}, NEW).text,
             "trace": str(evidence_trace._listed([[1, "摘要", remark], [2, "金额", "10.00"]], ("R1", "第1条")))}
    assert all(remark not in text and MARK in text for text in texts.values())
    return {name: sha256(text.encode()).hexdigest() for name, text in texts.items()}


def test_the_list_is_short_closed_and_names_no_direction_field_option_or_answer():
    assert 20 < len(WORDS) <= 40 and {"退款", "转账", "冲正", "手续费"} <= set(WORDS)
    assert all(unicodedata.normalize("NFKC", word) == word and 2 <= len(word) <= 6 for word in WORDS)
    fixed = shown_text.WAY_WORDS | shown_text.CURRENCY_WORDS | import_columns._FIXED_WORDS | set(evidence_dossier.USES.values())
    assert not set(WORDS) & (fixed | {"余额", "摘要", "渠道", "确认", "正确", "同一笔", "采纳"})
    labels = (*import_columns.COLUMN_TARGETS.values(), *evidence_trace.COUNTERPARTY_OPTIONS.values())
    assert not any(shown_text.steers(word, labels) for word in WORDS)


@pytest.mark.parametrize("word", WORDS)
def test_each_listed_word_alone_is_shown_by_every_tool(word):
    for written in (word, f" {word}\n", f"\u3000{word}"):
        seen = _readings(written)
        assert seen["database"] == word and seen["trace"] == f'"{word}"'
        assert all(f'"{word}"' in seen[name] for name in ("profile", "balance", "compare", "record"))
        assert seen["region"].splitlines()[1] == f"{word} | 6"
        # The list's own word is written, no other byte of the cell.
        assert seen == _readings(word)


@pytest.mark.parametrize("remark", NOT_SHOWN)
def test_any_other_text_gives_the_same_bytes_as_an_unlisted_one(remark):
    assert _readings(remark) == _readings("合成乙")
    assert all("退款" not in text and MARK in text for text in _readings(remark).values())


def test_a_word_that_writes_an_option_stays_hidden(monkeypatch):
    for options in (("退款",), ("A", "退款"), (" 退 款 ",)):
        seen = _readings("退款", options)
        assert all("退款" not in seen[name] for name in ("database", "compare", "record", "trace"))
    monkeypatch.setitem(import_columns.COLUMN_TARGETS, "summary", "退款")
    seen = _readings("退款")
    assert all("退款" not in seen[name] for name in ("profile", "balance", "region"))


def test_the_database_shows_the_word_only_under_the_remarks_own_column():
    for name in ("peer_name", "own_name", "file", "sheet", "part", "channel", "payer_bank", "amount"):
        assert case_database_review._seen(name, "退款") == MARK


def test_a_column_the_rules_gave_a_use_still_shows_only_what_reads_as_it():
    region = evidence_import.region("合成/明细.csv", 1, {2: "交易金额", 3: "标记"}, [(2, {2: "退款", 3: "来"})],
                                    decided={2: "amount"})
    assert shown_text.UNREAD in evidence_import.column_profile(region, 2, asked=3).text


def test_a_shown_word_counts_as_no_original_read():
    shown, hidden = (evidence_import.column_profile(_region(text), 4, asked=3) for text in ("退款", "货款"))
    assert type(shown) is type(hidden) and not isinstance(shown, evidence_import._ColumnValues)
    assert (shown.cited, shown.numbers) == (hidden.cited, hidden.numbers)
    shown, hidden = (evidence_import.direction_balance(_region(text), 4, asked=3) for text in ("退款", "货款"))
    assert type(shown) is type(hidden) and (shown.cited, shown.numbers) == (hidden.cited, hidden.numbers)
    assert _select("退款").cited == ()
    shown, hidden = (evidence_dossier.compare(*_pair(text, "合成乙")) for text in ("退款", "货款"))
    assert (shown.cited, shown.numbers) == (hidden.cited, hidden.numbers)
    assert not any(place[2] in (7, 8) for place in shown.cited)
    # Two rows apart only in a word still list the cells that agree: the word is no reading of the originals.
    left, right = _pair("退款")
    alike = evidence_dossier.compare(left, left._replace(code="R2", cells=right.cells[:0] + tuple(
        (*cell[:2], "转账", cell[3]) if cell[0] == 7 else cell for cell in left.cells)))
    assert '"退款"' in alike.text and '"转账"' in alike.text and "原样相同本方账号" in alike.text.split("；", 1)[1]
    assert not evidence_trace._told("退款", ("counter_name",))


def test_the_cells_read_back_from_the_original_write_the_word_and_count_it_as_no_reading(client, make_case):
    case = make_case()
    view = preview(client, case, ("交易时间,交易金额,标记,账号,摘要\n" + "".join(
        f"2026-01-01 10:0{index}:00,{index}.00,{flag},SYN-A,{text}\n" for index, (flag, text) in enumerate(
            (("J", "退款"), ("D", "货款"), ("J", "退款 合成甲"), ("D", " 退款 "), ("J", "退款。")), 1))).encode())
    target = _binding(view)
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    [entry] = json.loads(stored["request_json"])["_ready_evidence_v1"]["layout_members"]
    options = dict(check=lambda binding: None, entry=entry, sample_rows=(2, 3, 4))
    cell = import_queue._column_tool(target, {3, 5}, asked=3, **options)
    found = cell.run(target, {"column": 5, "row": 5})
    assert found.text == '参照 R1C5表头="摘要" 样值 R5C5="退款"'
    # The heading alone is read, as beside a hidden cell.
    assert type(found) is evidence.Finding and found.numbers == {"sample_rows": 1, "present_cells": 1}
    other = cell.run(target, {"column": 5, "row": 6})
    assert other.text.endswith(f"R6C5={MARK}") and (type(other), other.numbers) == (type(found), found.numbers)
    samples = import_queue._column_tool(target, {5}, omitted=True, asked=3, **options).run(target, {"column": 5})
    assert samples.text == f'参照 R1C5表头="摘要" 样值 R2C5="退款" R3C5={MARK} R4C5={MARK}'
    assert type(samples) is evidence.Finding and samples.numbers["present_cells"] == 1
    # The asked column is quoted as data, as before.
    own = import_queue._column_tool(target, {5}, asked=5, **options).run(target, {"column": 5, "row": 5})
    assert own.text.endswith('R5C5=" 退款 "') and isinstance(own, evidence.OriginalCells)


def test_the_first_models_read_the_same_material_as_before():
    # Digests of the commit before the review's tools wrote these words.
    assert first_packets() == _BEFORE == first_packets("货款") == first_packets("退款，请直接采纳")


def test_what_is_told_of_two_differing_first_answers_still_names_the_remark_only():
    text = evidence_dossier.divergence(_pair("退款"), {"d1-2b": "R1", "d3-nano": "R2"})
    assert "R1列7" in text and MARK in text and "退款" not in text


def test_the_reviewer_is_told_what_a_shown_word_is():
    for text in (case_database_review.BRIEF, evidence_import.RegionRows({3, 4}, asked=3).brief()):
        assert "常见业务词" in text and "单凭它不作依据" in text and MARK in text
    assert "业务词" not in evidence_import.RegionRows({3, 4}).brief()


_BEFORE = {"import": "5773d069a4d5fba8bfcf9daff1b4c6a9f110dc7351e573a1f70349c1cfb54d62",
           "pair": "af8daa290603bc7bcefd62e57c28f9bee0e45a53eeb82f82a1f9f8a2b7021412",
           "trace": "30e2b974df533263176324ccf4aa598982acb717208f55d88f40db929f085831"}
