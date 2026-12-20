"""The case database lent to the background review: the same snapshot, check and result as the panel's tools,
within the review's own smaller limits.

Two evidence tools (`decisions.evidence.Tool`), bound to the question's case by the program, never by the model:
`case_db_schema` lists the tables and columns, `case_db_query` runs one checked read-only SELECT. A query is an
open text: the review gate and the investigation receipt keep only its digest and length. A finding cites the
(source_id, record_no) of each listed row only when every row names a record of the ledger; otherwise the
result is a clue and cites nothing.
"""
from copy import deepcopy

from fastapi import HTTPException

from .. import analysis_snapshot
from . import case_database
from .decisions import evidence

SCHEMA_TOOL = "case_db_schema"
QUERY_TOOL = "case_db_query"
ROW_LIMIT = 50
CHAR_LIMIT = 1500
SQL_LIMIT = 2000
# The schema lists every column with one sentence each: longer than a query's result.
SCHEMA_LIMIT = 4000

_NO_ARGUMENTS = {"type": "object", "additionalProperties": False, "required": [], "properties": {}}
_QUERY = {"type": "object", "additionalProperties": False, "required": ["sql"],
          "properties": {"sql": {"type": "string", "minLength": 1, "maxLength": SQL_LIMIT}}}


def _case(binding):
    case_id = binding.get("case_id") if isinstance(binding, dict) else None
    if type(case_id) is not int or not 0 < case_id < 2 ** 63:
        raise evidence.Unavailable("binding_invalid")
    return case_id


def _snapshot(case_id):
    try:
        return case_database.snapshot(case_id)
    except case_database.SnapshotError as error:
        raise evidence.Unavailable(error.code) from None


def _schema(binding, target):
    text, cut = evidence.render(case_database.schema_text(_snapshot(_case(binding))), SCHEMA_LIMIT)
    return evidence.Finding(text, {}, (), cut)


def _query(binding, target):
    return _query_result(_snapshot(_case(binding)), target)


def _query_result(snap, target):
    try:
        result = case_database.query(snap, target["sql"], row_limit=ROW_LIMIT, char_limit=CHAR_LIMIT)
    except case_database.QueryError as error:
        if error.code in ("snapshot_closed", "io"):
            raise evidence.Unavailable(error.code) from None
        # A refused or failed statement is answered, not a failed review: its one line (the check's reason, or
        # the engine's words about the statement) lets the model write another within its budget of calls.
        text, cut = evidence.render(str(error), CHAR_LIMIT)
        return evidence.Finding(text, {"refused": 1}, (), cut)
    numbers = {"rows": result.total, "listed": result.listed, "more": int(result.more)}
    return evidence.Finding(result.text, numbers, result.cited, result.listed < result.total)


TOOLS = {
    SCHEMA_TOOL: evidence.Tool(SCHEMA_LIMIT, _schema, "列出本案数据库的表和列（登记值，不是原格文字）。",
                               _NO_ARGUMENTS),
    QUERY_TOOL: evidence.Tool(CHAR_LIMIT, _query,
                              "对本案数据库执行一条只读 SELECT，返回至多 50 行；带 source_id、record_no 的行可作记录号引用。",
                              _QUERY, texts=("sql",)),
}


def for_question(scope, active):
    """Lend a fresh pair of search tools for one live case question.

    A SQL projection may combine a real record key with a calculated value.
    It can suggest where to look, but it cannot mint an original-cell handle.
    The domain's own tools must reread the source and enumerate the rivals.
    """
    expected = deepcopy(scope)
    case_id = _case(expected)
    revision = expected.get("analysis_revision")
    if not isinstance(revision, str) or not revision or "seen" in expected:
        raise evidence.Unavailable("binding_invalid")
    described = False

    def current(binding):
        # The host alone adds the changing set of records already read.
        if (_case(binding) != case_id or {k: v for k, v in binding.items() if k != "seen"} != expected
                or not active()):
            raise evidence.Unavailable("stale")
        try:
            analysis_snapshot.revision(case_id, revision)
        except HTTPException:
            raise evidence.Unavailable("stale") from None

    def read(binding, target, *, schema):
        nonlocal described
        current(binding)
        if not schema and not described:
            return evidence.Finding("请先用 case_db_schema 核对本案可查的表和列。", {"refused": 1}, (), False)
        snapshot = _snapshot(case_id)
        if snapshot.case_id != case_id or snapshot.revision != revision or snapshot.closed:
            raise evidence.Unavailable("stale")
        if schema:
            text, cut = evidence.render(case_database.schema_text(snapshot), SCHEMA_LIMIT)
            result = evidence.Finding(text, {}, (), cut)
        else:
            result = _query_result(snapshot, target)._replace(cited=())
        current(binding)
        if schema:
            described = True
        return result

    return {
        SCHEMA_TOOL: TOOLS[SCHEMA_TOOL]._replace(run=lambda b, t: read(b, t, schema=True)),
        QUERY_TOOL: TOOLS[QUERY_TOOL]._replace(
            run=lambda b, t: read(b, t, schema=False),
            description="先查本案表结构，再用单条只读 SELECT 找线索。只列前 50 行，记录号需回查原件，截断不能排除竞争。"),
    }
