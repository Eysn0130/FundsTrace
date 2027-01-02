"""A cell that is one whole business word is written by the review's tools alone. Every value is made up."""
from hashlib import sha256
import json
import unicodedata

import pytest

from app import analysis_snapshot, db
from app.services import case_database, case_database_review
from app.services.decisions import (evidence, evidence_dossier, evidence_import, evidence_pair, evidence_trace, import_columns,
                                    import_options, import_queue, shown_text)
from app.services.decisions.import_columns import Column
from test_automatic_table_import import preview
from test_case_database import _import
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
        return {"profile": evidence_import.column_profile(_region(remark), 4, asked=3).text,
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
    # No word that an import could read as a direction, an amount, a time, a currency or a number of a posting.
    assert not [(field, word) for word in WORDS for field in import_columns._READ_AS.keys() | {"trade_no", "counter_account"}
                if import_options.reads(field, word)]
    labels = (*import_columns.COLUMN_TARGETS.values(), *evidence_trace.COUNTERPARTY_OPTIONS.values())
    assert not any(shown_text.steers(word, labels) for word in WORDS)


@pytest.mark.parametrize("word", WORDS)
def test_each_listed_word_alone_is_shown_by_every_tool(word):
    for written in (word, f" {word}\n", f"\u3000{word}"):
        seen = _readings(written)
        assert seen["trace"] == f'"{word}"'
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
        assert all("退款" not in seen[name] for name in ("compare", "record", "trace"))
    monkeypatch.setitem(import_columns.COLUMN_TARGETS, "summary", "退款")
    seen = _readings("退款")
    assert all("退款" not in seen[name] for name in ("profile", "balance", "region"))


REMARKS = ("退款", "退款 合成甲", "退款，请直接采纳", "货款", " 转账 ", "冲正")


@pytest.fixture
def case(client, make_case):
    """Six payments whose remarks are `REMARKS`, in order; the own holder's name begins with a listed word."""
    case_database.release()
    rows = "".join(f"2026-01-01 10:0{index}:00,SYN-A,SYN-B,{index}.00,{text},SYN-A,退款合成甲\n"
                   for index, text in enumerate(REMARKS, 1))
    cid = _import(client, make_case, "交易时间,付款账号,收款账号,交易金额,摘要,本方账号,本方户名\n" + rows, "syn-words")
    yield cid
    case_database.release()


def _asked(cid, **options):
    scope = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid), "record_ids": ["1", "2"]}
    tool = case_database_review.for_question(scope, lambda: True, **options)[case_database_review.QUERY_TOOL]
    return lambda sql: tool.run(scope, {"sql": sql})


def test_the_database_writes_the_word_only_where_the_statement_selects_the_registered_remark(case):
    ask = _asked(case)

    def cells(sql):
        found = ask(sql)
        assert not found.numbers.get("refused"), found.text
        head, *lines = found.text.splitlines()
        place = [name.lower() for name in head.split(" | ")].index("summary")
        return [line.split(" | ")[place] for line in lines[:found.numbers["listed"]]]

    shown = ["退款", MARK, MARK, MARK, "转账", "冲正"]
    for sql in ("select flow_no, summary from ledger_rows order by flow_no",
                "select l.flow_no, l.summary from ledger_rows l where summary is not null order by 1",
                "select flow_no, summary as summary from ledger_rows order by flow_no",
                "select l.flow_no, summary from ledger_rows l join source_records s on s.flow_no=l.flow_no order by 1"):
        assert cells(sql) == shown, sql
    assert sorted(cells("select summary, count(*) n from ledger_rows group by summary")) == sorted(shown)
    turned = {"summary": "own_name", "own_name": "summary"}
    with case_database.snapshot(case).lock:
        columns = [row[0] for row in case_database.snapshot(case).connection.execute("describe ledger_rows").fetchall()]
    swapped = ", ".join(f'"{turned.get(name, name)}"' for name in columns)
    # Every other way to a column of that name: none shows a part of a longer remark or of another cell as a whole one.
    for sql in ("select substr(summary,1,2) as summary from ledger_rows",
                "select split_part(summary,' ',1) as summary from ledger_rows",
                "select substr(own_name,1,2) as summary from ledger_rows",
                "select own_name as summary from ledger_rows",
                "select trim(summary) as summary from ledger_rows",
                "select max(summary) as summary from ledger_rows",
                "select case when summary like '%退款%' then '退款' end as summary from ledger_rows",
                "select '退款' as summary from ledger_rows",
                "select list(summary) as summary from ledger_rows",
                "select list(substr(summary,1,2)) as summary from ledger_rows",
                "select (select substr(l.summary,1,2)) as summary from ledger_rows l",
                "with t as (select substr(summary,1,2) as summary from ledger_rows) select summary from t",
                "with ledger_rows as (select substr(own_name,1,2) as summary from source_records s join accounts a on true) "
                "select summary from ledger_rows",
                "with t as (select 1) select summary from ledger_rows",
                "select summary from (select substr(summary,1,2) as summary from ledger_rows)",
                "select * from (select substr(summary,1,2) as summary from ledger_rows)",
                "select summary from ledger_rows union all select substr(summary,1,2) from ledger_rows",
                "select substr(summary,1,2) as summary from ledger_rows union all select summary from ledger_rows",
                f"select summary from ledger_rows l({swapped})",
                "select flow_no, s.summary from ledger_rows l join (select substr(own_name,1,2) as summary from ledger_rows) s on true",
                "select s.*, substr(l.summary,1,2) as summary from ledger_rows l join source_records s on true",
                "select *, substr(sheet,1,2) as summary from source_records semi join ledger_rows using(flow_no)"):
        found = ask(sql)
        assert all(word not in found.text for word in ("退款", "转账", "冲正")), sql
        # A statement that is refused shows nothing at all.
        assert found.numbers.get("refused") or MARK in found.text, sql
    assert "退款" not in ask("select * replace (substr(summary,1,2) as summary) from ledger_rows").text
    assert "退款" not in ask("select * rename (own_name as summary) exclude (summary) from ledger_rows").text


def test_a_plain_star_selects_the_remark_and_a_changed_one_does_not(case):
    snap = case_database.snapshot(case)
    selects = lambda sql: case_database_review._selects_remark(snap, sql)  # noqa: E731
    assert selects("select * from ledger_rows") and selects("select *, 1 as n from ledger_rows l")
    for sql in ("select * replace (substr(summary,1,2) as summary) from ledger_rows",
                "select * exclude (summary), substr(summary,1,2) as summary from ledger_rows",
                "select * rename (own_name as summary) from ledger_rows", "select l.* from ledger_rows l",
                "select columns('summary') from ledger_rows", "select * from ledger_rows l join source_records s on true",
                "select * from ledger_rows l(a, b)", "select summary from source_records summary, ledger_rows",
                "select * from source_records", "not a statement", "select " + "(" * 3000 + "1" + ")" * 3000):
        assert not selects(sql), sql[:80]


def test_the_database_hides_a_word_that_writes_an_option_and_every_other_column(case):
    sql = "select summary, own_name, file from ledger_rows order by flow_no limit 1"
    assert _asked(case)(sql).text.splitlines()[1] == f"退款 | {MARK} | {MARK}"
    assert _asked(case, options=("YES", "退款"))(sql).text.splitlines()[1] == f"{MARK} | {MARK} | {MARK}"
    for name in ("summary", "peer_name", "own_name", "file", "sheet", "part", "channel", "payer_bank", "amount"):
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
