"""A grant-local route from a checked observation selection to its exact group, supports and original."""
from collections import OrderedDict
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
import json
from uuid import uuid4

import duckdb

from .. import analysis_snapshot, principal_ledger, table_financial
from . import case_database as database, case_database_check as check, imports, trace_review
from .cases import ServiceError
from .decisions import evidence, import_identity

# Always keep currencies apart. SQL identifiers below come only from this list.
GROUPS = ("currency", "currency,way", "currency,amount", "currency,way,amount",
          "currency,own_account,way", "currency,own_account,way,amount",
          "currency,way,peer_account", "currency,way,peer_account,peer_name")
_FIELDS = frozenset({"trade_time", "trade_date", "time_part", "currency", *table_financial.MONEY_FIELDS,
                     *(field + "_unit" for field in table_financial.MONEY_FIELDS)})


@dataclass(frozen=True)
class Page:
    sql: str
    by: str
    group: tuple | None = None
    offset: int = 0


@dataclass(frozen=True)
class Place:
    flow: int
    source: str
    record: int
    member: str
    row: int


def _selection(checked):
    """Only stored columns of the base ledger, its key among them. No joins, aggregates or partial pages.

    Columns beside the key change nothing: the selection is used by `flow_no` alone."""
    node = json.loads(checked.tree)["statements"][0]["node"]
    table = node.get("from_table") or {}
    columns = node.get("select_list") or []
    if (node["type"] != "SELECT_NODE" or table.get("type") != "BASE_TABLE"
            or table["table_name"].lower() != "ledger_rows" or table.get("column_name_alias")
            or node["cte_map"]["map"] or node["modifiers"] or node["group_sets"]
            or node["having"] or node["qualify"]
            or any(c["class"] != "COLUMN_REF" or c["alias"] for c in columns)
            or [c["column_names"][-1].lower() for c in columns].count("flow_no") != 1
            or _has_subquery(node["where_clause"])):
        raise database.QueryError("selection", "汇总请输入 SELECT flow_no FROM ledger_rows WHERE 条件，"
                                   "不含关联、计算列、子查询、分组、排序或分页。复杂查询请用 case_db_query 找线索。")


def _has_subquery(expr):
    if isinstance(expr, list):
        return any(map(_has_subquery, expr))
    return isinstance(expr, dict) and (expr.get("class") == "SUBQUERY" or any(map(_has_subquery, expr.values())))


@contextmanager
def _chosen(connection, checked):
    """The flows a checked selection names, as `chosen_flows`."""
    _selection(checked)
    connection.register("chosen_flows", check.execute(connection, checked, "select flow_no from (select 1)").df())
    try:
        yield
    finally:
        with suppress(duckdb.Error):  # What went wrong before is what is told. The next selection takes its place.
            connection.unregister("chosen_flows")


def _read(snap, page, limit):
    """The columns, the rows and, of single records, the days whose clock is unknown (`database.bare_days`)."""
    if page.by not in GROUPS and page.group != ():
        raise database.QueryError("group", "请选择所列分组方式。")
    # A group key is rebound as original typed values, including SQL NULL,
    # never parsed from the short display or retyped by the model.
    with database.checked_read(snap, page.sql) as checked, _chosen(snap.connection, checked):
        params = []
        selection = """with chosen as (
            select l.*, exists(select 1 from pending_members p where p.flow_no=l.flow_no) pending
            from ledger_rows l semi join chosen_flows f on f.flow_no=l.flow_no
        ) """
        if page.group is None:
            # Counterparties are listed largest first within a currency and way, so the first page answers "who most".
            order = page.by.replace("peer_account", "total desc nulls last,observed desc nulls last,peer_account", 1)
            sql = selection + f""", ranked as (
                select *, row_number() over (partition by {page.by},fact_key order by flow_no) rn
                from chosen
            ), supports as (
                select flow_no,count(*) n from ledger_supports
                group by flow_no
            )
            select {page.by},count(*) observations,
                case when upper(trim(currency)) in (select unnest(?::varchar[])) and count(amount)=count(*) then sum(amount) end observed,
                count(distinct fact_key) transactions,
                case when upper(trim(currency)) in (select unnest(?::varchar[])) and
                    count(*) filter (where fact_key is not null and
                       (fact_currency is distinct from currency or fact_amount is null))=0
                    then sum(fact_amount) filter (where rn=1 and fact_key is not null) end total,
                sum(n) supports,count(*) filter (where pending) pending,
                count(*) filter (where fact_key is null) excluded
            from ranked join supports using(flow_no) group by {page.by} order by {order}"""
            params.extend([list(principal_ledger.KNOWN_CURRENCIES)] * 2)
        else:
            predicate = " and ".join(f"l.{key} is not distinct from ?" for key in page.by.split(",") if key) or "true"
            # These program-authored details run outside the projected
            # selection. A registered range has no exact time of its own.
            stamp = 'case when l._time_lo is null then l."time" end' if snap.has_ranges else 'l."time"'
            sql = selection + f"""select l.flow_no,l.fact_key,l.currency,l.way,l.amount,{stamp} as "time",l.own_account,
                l.payer_account,l.payee_account,l.trade_no,l.pending,s.disposition,s.source_time,s.time_precision,
                s.file,s.header_row,
                s.source_id,s.record_no,s.sheet,s.src_row
                from chosen l join ledger_supports s using(flow_no)
                where {predicate}
                order by l.flow_no,s.source_id,s.record_no"""
            params.extend(page.group)
            if snap.unread:
                snap.clocks([row[0] for row in snap.connection.execute(sql + " limit ? offset ?", [*params, limit + 1, page.offset]).fetchall()])
        cursor = snap.connection.execute(sql + " limit ? offset ?", [*params, limit + 1, page.offset])
        return [d[0] for d in cursor.description], cursor.fetchall(), () if page.group is None else database.bare_days(snap)


def _original(snap, place, limit, seen=None):
    """Only exact financial/time fields of the selected physical record, never an arbitrary source or column.
    `seen` turns a text into what the reader may see of it."""
    with analysis_snapshot.case_read_snapshot(snap.case_id):
        if analysis_snapshot.revision(snap.case_id) != snap.revision:
            raise evidence.Unavailable("stale")
        locators = trace_review._locators(snap.case_id, [place.flow], include_ledger=True, every_source=True)
        entry = next((e for e in locators if (e["source_id"], e["record_no"]) == (place.source, place.record)), None)
        if not entry or (entry["member_path"], entry["source_row"]) != (place.member, place.row):
            raise evidence.Unavailable("stale")
        if entry["disposition"] not in ("imported", "duplicate"):
            key = place.flow, place.source, place.record, place.member, place.row
            if key not in database.reopened_links(snap.case_id, [place.flow]):
                raise evidence.Unavailable("stale")
        document, roles = trace_review._original_layout(snap.case_id, entry)
        header = trace_review._physical_header(entry, document)
        if not header or not entry["suffix"]:
            raise database.QueryError("layout", "本条没有可核验的原件或表头区域，未查完。")
        try:
            stream, _ = imports.get_source_file(snap.case_id, place.source)
        except ServiceError:
            raise evidence.Unavailable("source_unavailable") from None
        rows = trace_review._original_cells(stream, entry, document, roles, {int(header), place.row},
                                            physical_presence=True)
        # The verified stream is a copy. If the retained original changed
        # during parsing, do not deliver even the previous, authentic cells.
        try:
            imports._source(imports._source_session(snap.case_id, place.source))
        except ServiceError:
            raise evidence.Unavailable("source_unavailable") from None
    head, cells = rows.get(int(header)), rows.get(place.row)
    if not head or not cells:
        raise database.QueryError("cells", "本条原件物理行无法回读，未查完。")
    required = {(str(item["column_index"]), item["field"]) for item in roles
                if str(item.get("header_row")) == header and item.get("column_index") and item.get("field") in _FIELDS}
    listed = []
    for label, cell in zip(head, cells):
        if (len(cell["fields"]) == 1 and cell["fields"][0] in _FIELDS
                and cell.get("header_row") == int(header) and label["present"]
                and not import_identity.private(label["value"], cell["fields"])):
            required.discard((str(cell["column"]), cell["fields"][0]))
            listed.append([cell["column"], label["value"], cell["value"] if cell["present"] else None,
                           cell["fields"][0]])
    if required:
        raise database.QueryError("incomplete", "登记的时钟、金额、余额、单位或币种原格未能全部核回，未查完。")
    if not listed:
        raise database.QueryError("fields", "未核定可回送的交易时间、金额或币种列，未查完。")
    member = place.member
    if seen is not None:
        # A heading is the statement's own text: quoted without a sentence that talks about the review. A
        # value or a member name that is not a number, a time or a currency is named, not shown.
        from .decisions import shown_text

        listed = [[column, shown_text.kept(label)[0] if isinstance(label, str) else label,
                   seen(field, value) if isinstance(value, str) else value, field]
                  for column, label, value, field in listed]
        member = seen("sheet", member) if isinstance(member, str) else member
    listed = [cell[:3] for cell in listed]
    payload = {"flow_no": str(place.flow), "source_id": place.source, "record_no": str(place.record),
               "成员": member, "表头行": int(header), "物理行": place.row, "列号、原表头、原值": listed}
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(text) > limit:
        raise database.QueryError("wide", "原件位置或原格过长，未列，未查完。")
    # This lookup must never grant a review citation or satisfy a domain verifier.
    return evidence.Finding(text, {"original_rows": 1, "cells": len(listed)}, (), False)


class Drill:
    """Short-lived handles live with one tool registration, never with the shared case snapshot."""

    def __init__(self, permitted, rows, chars, *, log=False, by_number=False, shown=None, days_alone=False):
        self.log, self.by_number = log, by_number
        self.days_alone = days_alone  # An unknown clock is left out of the lines, as in `case_database.query`.
        # What the reader may see of a text value (`case_database.query`); None shows it as registered.
        self.shown = shown
        self.permitted = permitted
        self.rows, self.chars = rows, chars
        self.links = OrderedDict()

    def _save(self, prefix, item):
        handle = prefix + uuid4().hex[:12]
        self.links[handle] = item
        if len(self.links) > 500:
            self.links.popitem(last=False)
        return handle

    def read(self, snap, target):
        if target.get("handle", "").isdecimal():
            # The person's own question may name one record of the ledger directly. Never lent to the background review.
            if not self.by_number:
                raise database.QueryError("handle", "请传回汇总给出的 G、P 或 D 编号。")
            page = Page(f"SELECT flow_no FROM ledger_rows WHERE flow_no={int(target['handle'])}", "", ())
        elif "handle" in target:
            page = self.links.get(target["handle"])
            if page is None:
                raise database.QueryError("handle", "本次授权没有此下钻位置或已过期，请重新汇总。")
            if isinstance(page, Place):
                return _original(snap, page, self.chars, self.shown)
        else:
            page = Page(target["sql"], target["by"])
        columns, rows, days = _read(snap, page, self.rows)
        grouping = page.group is None
        lines = ["handle | " + " | ".join(columns)]
        used = len(lines[0])
        clipped = False
        for row in rows[:self.rows]:
            # A record whose own cell writes a clock keeps its midnight.
            known = not self.days_alone or not days or row[columns.index("time_precision")] in ("minute", "second", "fraction")
            cells = [database._cell(database.seen(self.shown, name, v), database.CELL_LIMIT)
                     for name, v in zip(columns, row if known else database._day_alone(columns, row, days))]
            line = " | ".join(cells)
            if used + len(line) + 17 > self.chars - 105:
                break
            clipped |= any(len(str(v)) > database.CELL_LIMIT for v in row)
            if grouping:
                handle = self._save("G", replace(page, group=row[:len(page.by.split(","))], offset=0))
            elif self.permitted(row[0]):
                handle = self._save("D", Place(row[0], *row[-4:]))
            else:
                handle = "仅定位"
            lines.append(f"{handle} | {line}")
            used += len(lines[-1]) + 1
        listed = len(lines) - 1
        more = listed < len(rows)
        if more and not listed:
            raise database.QueryError("wide", "行太宽，请缩小查询范围。")
        note = "按组内 fact_key 折计，组间不能累加。" if grouping else "每份支持一行，同 flow_no 勿重复计。"
        if self.log and not grouping:
            note += "原件由循迹保管，不在工作目录，用 D 编号回读原格。"
        note += f"从第{page.offset + 1}项列{listed}项。"
        if more:
            note += "未查完，下一页 " + self._save("P", replace(page, offset=page.offset + listed))
        if clipped:
            note += "有长格截断。"
        lines.append(note)
        if self.log:
            database.record(snap.case_id, digest_text=database.digest(page.sql),
                            tables=("ledger_rows", "source_records", "pending_members"), rows=listed, outcome="ok")
        return evidence.Finding("\n".join(lines), {"listed": listed, "more": int(more), **({"nothing": int(not rows and not page.offset)} if self.log else {})}, (), clipped or more)
