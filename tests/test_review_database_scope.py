"""A query is a lead, never a reread of an original. Synthetic ledgers and a local MCP gateway."""
import json

import pytest

from app import analysis_snapshot
from app.services import case_database, case_database_review as review
from app.services.decisions import evidence, investigate, shown_text
from app.services.desktop_model_trial import Choice
from test_case_database import cases  # noqa: F401
from test_official_review_tools import agent_review, calls, gate
from test_product_card_queue import _settled, _test_card, _trace, local  # noqa: F401


def _scope(cid):
    return {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid), "record_ids": ["1", "2"]}


SQL = "select source_id, record_no, 999000.01 as amount from ledger_rows order by record_no"


def test_ledger_keys_and_a_calculation_never_prove_an_original_value(cases):
    first, _ = cases
    scope = _scope(first)
    tools = review.for_question(scope, lambda: True)
    schemas = {name: t.target_schema for name, t in tools.items()}
    lent = {t.name: t for t in investigate.as_review_tools(tools, schemas, scope)}
    query = lent[review.QUERY_TOOL].run
    # The task names the tables (`review.BRIEF`): the first query is answered without a schema call before it.
    text, report = query({"sql": SQL})
    schema, _ = lent[review.SCHEMA_TOOL].run({})
    assert "ledger_rows" in schema and "pairs_known" in schema
    assert "999000.01" in text and not report["cited"]
    assert report["numbers"]["listed"] == 3 and report["numbers"]["rows"] == 3
    assert SQL not in json.dumps(report) and '999000' not in json.dumps(report)
    _, refusal = query({"sql": "delete from ledger_rows"})
    assert refusal["numbers"] == {"refused": 1} and not refusal["cited"]
    assert '3' in query({"sql": "select count(*) from ledger_rows"})[0]


def test_database_tools_recheck_the_whole_grant_and_the_revision(cases):
    first, other = cases
    scope = _scope(first)
    live = True
    tools = review.for_question(scope, lambda: live)
    schema = tools[review.SCHEMA_TOOL].run
    for altered in (_scope(other), {**scope, "record_ids": ["2"]}, {**scope, "case_id": True}):
        with pytest.raises(evidence.Unavailable):
            schema(altered, {})
    assert schema(scope, {}).text
    live = False
    with pytest.raises(evidence.Unavailable, match="stale"):
        tools[review.QUERY_TOOL].run(scope, {"sql": SQL})
    live = True
    analysis_snapshot.invalidate(first)
    with pytest.raises(evidence.Unavailable, match="stale"):
        schema(scope, {})


@pytest.mark.parametrize("event", ["revision", "revoked", "wrong_snapshot"])
def test_no_finding_leaves_after_revocation_or_snapshot_replacement(cases, monkeypatch, event):
    first, other = cases
    scope = _scope(first)
    live = True
    tools = review.for_question(scope, lambda: live)
    tools[review.SCHEMA_TOOL].run(scope, {})
    query = case_database.query

    def changing(*a, **kw):
        nonlocal live
        original = query(*a, **kw)
        if event == "revision":
            analysis_snapshot.invalidate(first)
        else:
            live = False
        return original

    if event == "wrong_snapshot":
        second = case_database.snapshot(other)
        monkeypatch.setattr(case_database, "snapshot", lambda *_: second)
    else:
        monkeypatch.setattr(case_database, "query", changing)
    with pytest.raises(evidence.Unavailable, match="stale"):
        tools[review.QUERY_TOOL].run(scope, {"sql": SQL})


def test_a_review_result_names_a_remark_and_never_shows_it(cases):
    first, _ = cases
    scope = _scope(first)
    tools = review.for_question(scope, lambda: True)

    def ask(sql):
        return tools[review.QUERY_TOOL].run(scope, {"sql": sql})

    listed = ask("select flow_no, amount, way, own_account, summary, file from ledger_rows order by flow_no")
    rows = [line.split(" | ") for line in listed.text.splitlines()[1:4]]
    assert len(rows) == 3 and all(row[-1] == shown_text.MARK for row in rows)
    # A remark that is one whole business word is written; 退款 beside a number, or a word not listed, is not.
    assert [row[-2] for row in rows] == [shown_text.MARK, shown_text.MARK, "工资"]
    assert all(word not in listed.text for word in ("货款", "退款", "6222000011112222", "syn-first"))
    # What is registered as an amount, a way or an account is read as before.
    assert " | 123.45 | 出 | SYN-A | " in listed.text
    # A filter may still test the text; the result does not show it.
    assert ask("select count(*) n from ledger_rows where summary like '%退款%'").text.splitlines()[1] == "1"
    # Renamed or cut by the statement, a remark is no number of a number column and stays out.
    renamed = ask("select summary as trade_no, substr(summary, 1, 2) part from ledger_rows where summary like '货%'")
    assert renamed.text.splitlines()[1] == f"{shown_text.MARK} | {shown_text.MARK}"
    # Under another name the remark is not known for one.
    assert ask("select summary part from ledger_rows where summary='工资'").text.splitlines()[1] == shown_text.MARK
    # Gathered into a list, or quoted by the engine about a cast that failed, it is shown no more.
    listed = ask("select list(summary) texts from ledger_rows")
    assert not listed.numbers.get("refused") and shown_text.MARK in listed.text
    for statement in ("select cast(summary as integer) from ledger_rows", "select strptime(own_account, '%Y') from ledger_rows"):
        failed = ask(statement)
        assert failed.numbers == {"refused": 1} and failed.text.startswith("查询未能执行：") and "不展示" in failed.text
        assert all(word not in failed.text for word in ("货款", "退款", "工资", "6222000011112222", "SYN-A"))
    assert all(word not in listed.text for word in ("货款", "退款", "工资", "6222000011112222"))
    # A mistake in the statement itself is still answered in words about the statement, not with that line.
    wrong = ask("select balanse from ledger_rows")
    assert wrong.numbers == {"refused": 1} and "不展示" not in wrong.text


def test_a_passing_database_failure_leaves_the_grant_so_a_retry_reads(cases, monkeypatch):
    first, _ = cases
    scope = _scope(first)
    tools = review.for_question(scope, lambda: True)
    query, failed = case_database.query, []

    def once(*a, **kw):
        if not failed:
            failed.append(1)
            raise case_database.QueryError("io", "临时空间读写失败")
        return query(*a, **kw)

    monkeypatch.setattr(case_database, "query", once)
    with pytest.raises(evidence.Unavailable, match="io"):
        tools[review.QUERY_TOOL].run(scope, {"sql": SQL})
    # Only a question that is no longer the one asked is closed for good: the gate's retry reads on this grant.
    again = tools[review.QUERY_TOOL].run(scope, {"sql": SQL})
    assert failed == [1] and again.numbers["rows"] >= 1 and not again.numbers.get("refused")


@pytest.mark.parametrize("original", [True, False])
def test_only_an_original_read_can_authorize_a_supported_claim(client, make_case, local, original):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "reason": None, "review": {"state": "ready"}}
    runtime.single_choice = lambda tag, *_: Choice("C1" if tag == "d1-2b" else "C6", .99)
    prompts = []

    def answer(text, *args, **kwargs):
        prompts.append(text)
        if not kwargs.get("tools"):
            assert "首判候选" not in text and "case_db" not in text
            return {"choice": "C7"}
        replies = [calls("case_db_schema", {}, "list"),
                   calls("case_db_query", {"sql": SQL}, "clue"),
                   calls("case_db_summary", {"sql": "SELECT flow_no FROM ledger_rows",
                                             "by": "currency,way,amount"}, "summary")]
        if original:
            replies.append(calls("window_outflows", {"window": "day"}, "original"))
        replies.append(gate.says({"answer": "C7", "confidence": .98}))
        return agent_review(runtime, replies, text, *args, **kwargs)

    runtime.review_counterparty = answer
    _, token, revision = _test_card(client, cid, anchor, target)
    result = _settled(client, cid, "trace")
    assert (result["outcome"], result["reason"]) == (
        ("adopted", None) if original else ("undecided", "review_evidence_missing"))
    counts = json.loads(result["counts_json"])
    assert counts["review_sql_queries"] == counts["review_schema_reads"] == 1
    assert counts["review_source_reads"] == counts["review_cited"] == int(original)
    assert counts["review_sql_summaries"] == 1
    assert counts["review_sql_drills"] == counts["review_sql_originals"] == 0
    assert counts["review_tools_forwarded"] == 3 + int(original)
    assert len(prompts) == 2 and "首判候选" in prompts[1]
    assert runtime.published == ([(cid, target, token, revision, "C7")] if original else [])
    assert SQL not in json.dumps(runtime.official_review_receipt)
