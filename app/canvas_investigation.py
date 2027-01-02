"""Read-only, bounded projections of the effective transactions tracked on a canvas.

These are investigative leads, never an attribution of conserved principal. Time
values remain the local, timezone-free transaction timestamps stored by import.
"""
from collections import defaultdict, deque
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import counterparty, db, evidence_resolution, time_precision, transaction_time
from .money import money_string

MAX_FLOWS = 20_000
MAX_PROVENANCE = 80_000
MAX_SEARCH_STEPS = 50_000
MAX_SEARCH_STATES = 10_000


class VisibleEdge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=512)
    target: str = Field(min_length=1, max_length=512)


class TimeInvestigationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: int = Field(gt=0)
    canvas_id: int = Field(default=0, ge=0)
    scope: Literal["all", "visible"] = "all"
    visible_accounts: list[str] = Field(default_factory=list, max_length=20_000)
    visible_edges: list[VisibleEdge] | None = Field(default=None, max_length=20_000)
    start: datetime | None = None
    end: datetime | None = None
    include_undated: bool = True
    # A playback frame: the window's records cumulated up to a timeline point, on
    # the clock those records share. The window bounds keep their own basis.
    until: datetime | None = None

    @field_validator("start", "end", "until", mode="before")
    @classmethod
    def local_timestamp(cls, value, info):
        if value is None:
            return value
        if not isinstance(value, (str, datetime)):
            raise ValueError("时间须为本地交易时间字符串，不接受 Unix 时间数值")
        try:
            parsed = transaction_time.bound(value)
        except ValueError as error:
            raise ValueError("时间格式无效") from error
        # A window ending on a date holds that whole day, as the transaction list reads the same bound.
        return transaction_time.day_end(parsed) if info.field_name == "end" and isinstance(value, str) and len(value) == 10 else parsed

    @field_validator("visible_accounts")
    @classmethod
    def account_lengths(cls, values):
        if any(not item or len(item) > 512 for item in values):
            raise ValueError("可见账号不能为空且不得超过 512 字符")
        return list(dict.fromkeys(values))

    @model_validator(mode="after")
    def valid_window(self):
        if self.start is not None and self.end is not None and (self.start.tzinfo is None) != (self.end.tzinfo is None):
            raise ValueError("时间边界须同为来源壁钟，或同带显式偏移")
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError("开始时间不能晚于结束时间")
        if self.scope == "visible" and self.visible_edges is None:
            raise ValueError("当前可见范围须明确提供账号及有向关系集合")
        return self


class PathInvestigationIn(TimeInvestigationIn):
    start_account: str = Field(min_length=1, max_length=512)
    end_account: str = Field(min_length=1, max_length=512)
    max_hops: int = Field(default=4, ge=1, le=8)
    max_paths: int = Field(default=20, ge=1, le=50)
    currency: str | None = Field(default=None, max_length=32)
    mode: Literal["topological", "chronological"] = "topological"

    @model_validator(mode="after")
    def different_endpoints(self):
        if self.start_account == self.end_account:
            raise ValueError("起点和终点须为不同账号；本工具查询不重复账号的有向路径")
        return self


def _stamp(value):
    return value.isoformat(sep=" ") if value is not None else None


def _totals(rows):
    totals = defaultdict(lambda: Decimal("0"))
    with localcontext() as context:
        context.prec = 40
        for row in rows:
            totals[row["currency"]] += row["amount"]
    return [{"currency": currency, "amount": money_string(amount)} for currency, amount in sorted(totals.items(), key=lambda item: item[0] or "")]


def _clock_summary(counted, observed):
    """Time fields of the counted rows, comparable only if every observation is.

    A fold counts one record for money, but the folded observation keeps its
    own clock: a zoned and an unqualified side still share no time axis."""
    if len(transaction_time.domains(observed)) > 1:
        return {"time_basis": "mixed", "time_ordering": "unknown", "time_min": None, "time_max": None}
    return transaction_time.summary(counted)


def _display_record(row, mirrors):
    """The record of this selection a fact's time is displayed from.

    That is the payer's own record when the canvas and window hold it, else the
    earliest record they hold, so the choice does not follow import order and
    never shows a record the selection left out. Prepared by analytics.ledger_clocks,
    it carries ``_day_only``.
    """
    records = row.get("_entries")
    if not records:
        return row
    scope = {str(flow_id) for flow_id in [row["id"], *mirrors.get(row["id"], [])]}
    held = [entry for entry in records if entry["id"] in scope] or [row]
    return transaction_time.display_record(held)


def _ends(row):
    """The two ends the canvas draws a record between, None where it names no one.

    A side known by name only ends at its leaf under the own account (F37), as in main._graph."""
    payer, payee = row["payer_account"] or None, row["payee_account"] or None
    if row.get("own_transfer"):
        return payer, payee  # inside one account (own_transfers): no counterparty, whatever name its cell bears
    if payer is None and payee and counterparty.given(row["payer_name"], name=True):
        payer = counterparty.leaf_key(payee, row["payer_name"])
    elif payee is None and payer and counterparty.given(row["payee_name"], name=True):
        payee = counterparty.leaf_key(payer, row["payee_name"])
    return payer, payee


def _nodes(row):
    """The nodes that show a record: its ends, or the account alone of a move inside it that states no way."""
    return {end for end in _ends(row) if end} or ({row["self_account"]} if row.get("own_transfer") == "unknown" else set())


def _on_one_clock(rows, observed):
    """The rows a shared time axis is judged on.

    The records naming two accounts decide the clock. Another record (cash, a fee, a counterparty known by
    name only) joins it when it has the same basis and otherwise stays out of the axis and its frames."""
    kinds = transaction_time.domains(row for row in observed if row["payer_account"] and row["payee_account"])
    return [row for row in rows if transaction_time.basis(row) in kinds] if len(kinds) == 1 else rows


def _first_stamp(row, mirrors, by_id, date_only, end, basis):
    """When a cumulative window first holds this fact: the earliest time one of its records in the selection proves.

    A frame counts a fact once any of its records is proved by the point, so a
    playback point is that record's time, whichever record the fact displays and
    whichever was imported first. A record in ``date_only`` has no proved time of
    day and is proved at that day's end. A source wall-clock window ending earlier
    that day still gives it a point, the window's end, where it is listed as of
    unknown time rather than dropped. A record of another ``basis`` than the
    points' proves none. Records keep the form _load gives them.
    """
    stamps = []
    for flow_id in [row["id"], *mirrors.get(row["id"], [])]:
        stamp = by_id[flow_id]["trade_time"] if transaction_time.basis(by_id[flow_id]) == basis else None
        if stamp is not None and flow_id in date_only:
            stamp = transaction_time.day_end(stamp)
            if end is not None and end.tzinfo is None:
                stamp = min(stamp, end)
        if stamp is not None:
            stamps.append(stamp)
    return min(stamps, default=None)


def _step_times(values, observed, mirrors):
    """First and last displayed time of a path step, each at the precision it was recorded.

    Each fact shows the record _display_record picks; a date-only record shows its date.
    """
    shown = [_display_record(row, mirrors) for row in values]
    clocks = _clock_summary(shown, observed)
    timed = [row for row in shown if row.get("trade_time") is not None]
    result = {}
    for name, bound, pick in (("first_time", clocks["time_min"], min), ("last_time", clocks["time_max"], max)):
        stamp = pick(transaction_time.clock(row) for row in timed) if bound is not None else None
        dated = stamp is not None and any(row.get("_day_only") for row in timed if transaction_time.clock(row) == stamp)
        result.update({name: bound[:10] if dated else bound,
                       name + "_precision": None if bound is None else "date" if dated else "time"})
    return result


def _show_midnights(case_id, paths, flows, selected):
    """Name the days whose midnight the originals write out, on each payment, step and hop check of ``paths``."""
    from . import analytics
    time_precision.show_midnights(case_id, flows, key="trade_time_entry_id")
    checks = [check for path in paths for check in path.get("hop_checks", ())]
    time_precision.show_midnights(case_id, [record for flow in flows for record in flow["provenance"]] + [
        check[side + "_entry_provenance"] for check in checks for side in ("credit", "debit")
        if side + "_entry_provenance" in check], key="flow_id")
    shown = {flow["id"]: flow for flow in flows}
    for path in paths:
        for step in path["steps"]:
            rows = [shown[flow_id] for flow_id in step["flow_ids"]]
            days = {step[bound] for bound in ("first_time", "last_time") if step[bound + "_precision"] == "date"}
            if written := sorted(day for day in days if all(day in row.get("written_midnights", ()) for row in rows
                                 if row["trade_time_precision"] == "date" and row["trade_time_wall"][:10] == day)):
                step["written_midnights"] = written
    analytics.show_check_midnights(case_id, checks, selected)


def _load(body, *, drawing=False):
    """The canvas's records inside the request, each payment once.

    ``drawing`` reads every record the canvas counts, as its nodes and subtotals show them:
    also those with one end only. Path research walks relations and reads two-ended ones."""
    # A bounded full canvas is necessary before mirror matching: filtering first
    # could turn a later ledger mirror into a second transaction.
    from . import posting_days
    rows = db.q_raw(f"""
        select f.* from {posting_days.dated(body.case_id, "effective_flows")} f
        join tracked_flows t on t.flow_id=f.id and t.case_id=f.case_id
        where f.case_id=? and t.canvas_id=? order by f.trade_time, f.id limit ?
    """, [body.case_id, body.canvas_id, MAX_FLOWS + 1])
    if len(rows) > MAX_FLOWS:
        raise HTTPException(413, {"code": "canvas_investigation_limit", "limit": MAX_FLOWS,
                                  "message": "画布有效流水超过研判上限，请将所需流水另存为较小画布；未返回部分金额或路径"})
    from . import funds_projection
    mirrors = {}
    graphable = rows if drawing else [row for row in rows if row["payer_account"] and row["payee_account"]]
    if body.scope == "visible":
        accounts = set(body.visible_accounts)
        allowed = {(edge.source, edge.target) for edge in body.visible_edges}
        if any(source not in accounts or target not in accounts for source, target in allowed):
            raise HTTPException(422, "可见关系的两端须包含在可见账号集合中")
        graphable = [row for row in graphable if _ends(row) in allowed
                     or drawing and not all(_ends(row)) and accounts.intersection(_nodes(row))]
    absolute = any(value is not None and value.tzinfo is not None for value in (body.start, body.end))
    comparable_scope = [row for row in graphable if getattr(body, "currency", None) is None or row["currency"] == body.currency]
    if absolute and not any(row.get("trade_time_utc") is not None for row in comparable_scope):
        raise HTTPException(422, {"code": "time_basis_incomparable", "message": "当前范围没有显式时区依据，无法与UTC窗口比较；请按来源壁钟核对"})
    scope_rows, scope_funds = funds_projection.from_rows(body.case_id, graphable)
    canonical = graphable
    selected = []
    for row in canonical:
        stamp = row["trade_time"]
        if stamp is None:
            if body.include_undated:
                selected.append(row)
        elif transaction_time.matches(row, body.start, body.end):
            selected.append(row)
    # Unqualified midnights whose source proves no time of day: the date alone is known.
    # Only a frame's point and the timeline's points read it.
    date_only = time_precision.day_only(body.case_id, {
        row["id"]: row["trade_time"] for row in selected if row["trade_time"] is not None and row.get("trade_time_utc") is None
    }) if body.until is not None or drawing else set()
    unsettled = []
    if body.until is not None:
        # The window decides which records are observed; the point only cumulates them.
        if transaction_time.domains(_on_one_clock(selected, selected)) - {transaction_time.point_basis(body.until)}:
            raise HTTPException(422, {"code": "time_basis_incomparable",
                                      "message": "播放时刻须与窗口内记录同为UTC或同为来源壁钟；含有区与未标时区记录的范围不能播放"})
        selected = [row for row in selected if row["trade_time"] is None or transaction_time.not_after(row, body.until)]
        # A point inside a day has reached, but does not prove, its records with no proved time of day;
        # nor does any point those of the day a window ends inside.
        days = transaction_time.open_days(body.end, body.until)
        unsettled = [row for row in selected if row["id"] in date_only and row["trade_time"] in days]
        selected = [row for row in selected if not (row["id"] in date_only and row["trade_time"] in days)]
        # A window starting inside a day may hold that day's records with no proved time of day, or
        # not: the window leaves them out by their midnight, and every frame lists them apart.
        edge = transaction_time.open_start(body.start, body.until)
        if edge is not None:
            possible = time_precision.day_only(body.case_id, {
                row["id"]: row["trade_time"] for row in graphable
                if row.get("trade_time_utc") is None and row["trade_time"] == edge})
            unsettled += [row for row in graphable if row["id"] in possible]
    selected_raw = selected
    selected, selected_funds = funds_projection.from_rows(body.case_id, selected_raw)
    mirrors.update(_fact_records(body.case_id, selected_raw, selected))
    time_summary = _clock_summary(_on_one_clock(scope_rows, graphable), _on_one_clock(graphable, graphable))
    selected_time = _clock_summary(_on_one_clock(selected, selected_raw), _on_one_clock(selected_raw, selected_raw))
    for collection in (rows, scope_rows, selected):
        for row in collection:
            row["trade_time_wall"] = row.get("trade_time_wall", row["trade_time"])
            row["trade_time"] = (transaction_time.clock(row).replace(tzinfo=timezone.utc)
                                 if row.get("trade_time_utc") is not None else row["trade_time"])
    dated = [row["trade_time"] for row in scope_rows if row["trade_time"] is not None]
    summary = {
        "tracked_effective_count": len(rows), "scope_raw_count": len(graphable),
        "scope_count": funds_projection.payments(scope_rows), "selected_count": funds_projection.payments(selected),
        # Each original observation without a zone, not each folded fact, stays out of a UTC window.
        "time_incomparable_count": sum(row.get("trade_time_utc") is None and row["trade_time"] is not None for row in graphable) if absolute else 0,
        "mirror_duplicate_count": len(graphable) - len(scope_rows),
        "missing_time_count": sum(row["trade_time"] is None for row in scope_rows),
        "excluded_undated_count": sum(row["trade_time"] is None for row in scope_rows) if not body.include_undated else 0,
        "excluded_non_graphable_count": sum(not (_nodes(row) if drawing else row["payer_account"] and row["payee_account"])
                                            for row in rows),
        **time_summary, "scope_time_basis": time_summary["time_basis"],
        "time_basis": selected_time["time_basis"], "time_ordering": selected_time["time_ordering"], "time_filter_basis": "utc" if (body.start or body.end) is not None and (body.start or body.end).tzinfo is not None else "source_wall_clock",
        "funds": selected_funds, "scope_funds": scope_funds,
        "amount_totals": funds_projection.public_fields(selected_funds)["amount_totals"],
    }
    if body.until is not None:
        summary["time_of_day_unknown"] = _time_of_day_unknown(body, selected_raw, unsettled)
    return rows, selected, mirrors, summary, date_only


def _fact_records(case_id, raw, facts):
    """The other records of each fact among ``raw``, the selection: confirmed event members, or the records a
    fold joins (``fact_fold_members``: a two-ledger mirror, a same-side payment judged one, or both)."""
    from . import event_resolution
    mirrors = {}
    memberships = {item["flow_id"]: item for item in event_resolution.members(case_id, [row["id"] for row in raw])}
    by_event = defaultdict(list)
    for row in raw:
        member = memberships.get(str(row["id"]), {})
        if member.get("status") == "confirmed":
            by_event[member["event_id"]].append(row["id"])
    for row in facts:
        if row.get("fact_event_id"):
            mirrors[row["id"]] = [item for item in by_event[row["fact_event_id"]] if item != row["id"]]
    folds = {row["id"]: row["fact_rep_id"] for row in facts if row.get("fact_rep_id") is not None}
    if folds:
        # Every record a fold joins, under the record that represents the fact.
        members = defaultdict(set)
        for item in db.q_raw("""select flow_id,kept_id from fact_fold_members
                where case_id=? and kept_id in (select unnest(?::bigint[]))""", [case_id, sorted(set(folds.values()))]):
            members[item["kept_id"]].update((item["flow_id"], item["kept_id"]))
        held = {row["id"] for row in raw}
        for flow_id, kept in folds.items():
            mirrors[flow_id] = sorted((members[kept] | {kept}) & held - {flow_id})
    return mirrors


def _time_of_day_unknown(body, settled, unsettled):
    """Facts a frame may hold only through records with no proved time of day.

    Those are records of the point's own day, which the day's end proves, and
    records of a day a bare window starts or ends inside, which no point proves.
    They are listed apart from the frame's counted facts. A fact also proved by
    another record is counted, not listed here. ``date`` stays the point's own
    day; ``dates`` are the days of the listed records. A path's currency limits
    them as it limits steps.
    """
    from . import funds_projection
    day = transaction_time.open_day(body.until)
    currency = getattr(body, "currency", None)
    facts, records = [], {}
    days = {row["id"]: row["trade_time"].date().isoformat() for row in unsettled if row["trade_time"] is not None}
    if unsettled:
        reached = settled + unsettled
        candidates, _ = funds_projection.from_rows(body.case_id, reached)
        records = _fact_records(body.case_id, reached, candidates)
        proved = {row["id"] for row in settled}
        facts = [row for row in candidates if proved.isdisjoint([row["id"], *records.get(row["id"], [])])
                 and (currency is None or row["currency"] == currency)]
    fields = funds_projection.transaction_fields(facts)
    ids = sorted(flow_id for row in facts for flow_id in [row["id"], *records.get(row["id"], [])])
    return {"date": day.date().isoformat() if day is not None else None,
            "dates": sorted({days[flow_id] for flow_id in ids if flow_id in days}), "cnt": fields["cnt"],
            "amount_totals": fields["amount_totals"], "ids": [str(flow_id) for flow_id in ids],
            "possible_same_count": _possible_same(body.case_id, ids, [row["id"] for row in settled]),
            "source_ledger_count": 0}


def _possible_same(case_id, unknown, counted):
    """Unknown records in an undecided same-pair group with a counted record: possibly that same transfer."""
    if not unknown or not counted:
        return 0
    return db.q_raw("""select count(distinct u.flow_id) n from mirror_group_members u
        join mirror_groups g on g.case_id=u.case_id and g.group_key=u.group_key and g.verdict is null
        join mirror_group_members c on c.case_id=u.case_id and c.group_key=u.group_key
        where u.case_id=? and u.flow_id in (select unnest(?::bigint[])) and c.flow_id in (select unnest(?::bigint[]))""",
        [case_id, sorted(unknown), sorted(counted)])[0]["n"]


def _provenance(case_id, ids):
    if not ids:
        return {}
    rows = db.q_raw("""
        select f.flow_id,f.source_id,f.source_row,f.disposition,s.filename,s.sha256,
               s.sheet,s.row_kind,s.parser_version,r.member_path,r.source_row as member_row
        from flow_sources f join import_sources s on s.source_id=f.source_id and s.case_id=f.case_id
        left join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
        where f.case_id=? and f.flow_id in (select unnest(?::bigint[]))
        order by f.flow_id,f.source_id,f.source_row limit ?
    """, [case_id, list(ids), MAX_PROVENANCE + 1])
    if len(rows) > MAX_PROVENANCE:
        raise HTTPException(413, {"code": "canvas_provenance_limit", "limit": MAX_PROVENANCE,
                                  "message": "来源引用超过研判上限，请缩小画布；未返回不完整来源"})
    grouped = defaultdict(list)
    for row in rows:
        flow_id = row.pop("flow_id")
        row["source_row"] = str(row["source_row"])
        if row["member_row"] is not None:
            row["member_row"] = str(row["member_row"])
        grouped[flow_id].append(row)
    return grouped


def _flow(row, mirrors, references, by_id, display=None):
    """One fact with its original records; ``display`` is the record of them its time is shown from."""
    original_ids = [row["id"], *mirrors.get(row["id"], [])]
    shown = row if display is None else display
    payer_display = row.get("payer_display_account") or row["payer_account"]
    payee_display = row.get("payee_display_account") or row["payee_account"]
    return {
        "id": str(row["id"]), "trade_no": row["trade_no"], **transaction_time.public(shown),
        **({} if display is None else {"trade_time_precision": None if shown.get("trade_time") is None
                                       else "date" if shown.get("_day_only") else "time",
                                       "trade_time_entry_id": str(shown["id"])}),
        "source": row["payer_account"], "source_name": row["payer_name"],
        "target": row["payee_account"], "target_name": row["payee_name"],
        "source_display_account": payer_display, "target_display_account": payee_display,
        "payer_display_account": payer_display, "payee_display_account": payee_display,
        "self_account": row.get("self_account") or "",
        "self_display_account": row.get("self_display_account") or row.get("self_account") or "",
        "amount": money_string(row["amount"]) if row["amount"] is not None else None, "currency": row["currency"], "summary": row["summary"],
        "granularity": "confirmed_event" if row.get("fact_status") == "confirmed" else "unresolved_observation",
        "observation_count": row.get("observation_count", 1),
        "original_ids": [str(flow_id) for flow_id in original_ids],
        "mirror_ids": [str(flow_id) for flow_id in mirrors.get(row["id"], [])],
        "provenance": [{"flow_id": str(flow_id), **transaction_time.public(by_id[flow_id]),
                        "sources": references.get(flow_id, [])} for flow_id in original_ids],
    }


def _account_metadata(case_id, accounts, observation_ids=None):
    """Fetch display aliases only for the already bounded investigation scope."""
    rows = [{"account": account} for account in sorted(accounts)]
    scope = {} if observation_ids is None else {
        "source_sql": "select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))",
        "params": [case_id, list(observation_ids)]}
    evidence_resolution.decorate_accounts(case_id, rows, **scope)
    return {row["account"]: row for row in rows}


def _display_account(account, metadata):
    return metadata.get(account, {}).get("display_account") or account


def _resolve_account(token, metadata):
    """An exact ambiguous identifier expands to every in-scope entity match.

    Names are not identifiers. The current scope and case, rather than the full
    registry, establish the set which can enter this path query.
    """
    token = token.strip()
    if token in metadata:
        return {token}
    return {account for account, item in metadata.items()
            if token in {item.get("display_account"), item.get("account_number"), *item.get("cards", [])}}


def _resolution_metadata(body):
    from . import event_resolution, analysis_snapshot, funds_projection
    from .services import trace_review
    case_id = body.case_id
    resolution = evidence_resolution.summary(case_id)
    return {"analysis_revision": analysis_snapshot.revision(case_id),
            # Windows and paths can hide a same-size replacement. Compare the
            # full canvas under the same read lock as the scoped result.
            "membership_digest": trace_review.canvas_membership(case_id, body.canvas_id),
            "case_event_summary": event_resolution.summary(case_id),
            "statistics_policy": funds_projection.POLICY,
            "resolution_revision": resolution["revision"] if resolution is not None else None}


def _show_record_times(edges, facts, mirrors, by_id):
    """Each relation's first and last time, from the records _display_record picks; its record numbers as text."""
    grouped = defaultdict(list)
    for row in facts:
        grouped[_ends(row)].append(row)
    for edge in edges:
        edge["ids"] = [str(flow_id) for flow_id in edge["ids"]]
        if values := grouped.get((edge["source"], edge["target"])):
            clocks = _clock_summary([_display_record(row, mirrors) for row in values],
                                    [by_id[flow_id] for row in values for flow_id in [row["id"], *mirrors.get(row["id"], [])]])
            edge.update(tmin=clocks["time_min"], tmax=clocks["time_max"], time_basis=clocks["time_basis"])


def time_projection(body, draw, *, ledger_display=False):
    """The canvas inside a time window or a playback frame.

    ``draw(case_id, canvas_id, body)`` is the canvas's own reading (main._graph): the window's nodes,
    relations and totals are read by the function that reads the whole canvas and a filtered view,
    never added up a second time here."""
    from .services import book_scope
    if books := book_scope.active:
        books.require_projection(body.case_id, body.canvas_id)
    rows, selected, mirrors, summary, date_only = _load(body, drawing=True)
    if body.until is not None:
        # The canvas's source postings the frame leaves out for the same reason.
        from . import source_ledger
        summary["time_of_day_unknown"]["source_ledger_count"] = source_ledger.open_count(body.case_id, body.canvas_id, body)
    original_ids = {flow_id for row in selected for flow_id in [row["id"], *mirrors.get(row["id"], [])]}
    references = _provenance(body.case_id, original_ids)
    by_id = {row["id"]: row for row in rows}
    from . import analytics, funds_projection
    eligible = selected
    # Displayed times come from the records this selection holds, as in path research.
    analytics.ledger_clocks(body.case_id, selected, orders=False)
    transactions = funds_projection.transaction_fields(eligible)
    summary = {**summary, 'selected_count': len(eligible), 'transactions': transactions,
               'amount_totals': transactions['amount_totals']}
    drawn = draw(body.case_id, body.canvas_id, body)
    _show_record_times(drawn["edges"], eligible, mirrors, by_id)
    displays = {node["account"]: node.get("display_account", node["account"]) for node in drawn["nodes"]}
    for edge in drawn["edges"]:
        edge.update({side + "_display_account": displays[edge[side]] for side in ("source", "target")})
    policy = _resolution_metadata(body)
    timeline, unplaced = defaultdict(list), 0
    for row in eligible:
        # One clock basis only: the selection's records then compare with each other.
        stamp = _first_stamp(row, mirrors, by_id, date_only, body.end, summary["time_basis"]) if summary["time_basis"] != "mixed" else None
        if stamp is not None:
            timeline[stamp].append(row)
        else:
            unplaced += summary["time_basis"] != "mixed" and row["trade_time"] is not None
    # Counted in the window and in none of its frames: their clock cannot be compared with the axis.
    summary["other_clock_count"] = unplaced
    ledger = drawn.get("ledger_summary") if ledger_display else None
    return {
        **stated(body, summary, drawn["undrawn"], policy), "nodes": drawn["nodes"], "edges": drawn["edges"],
        "flows": [_flow(row, mirrors, references, by_id, _display_record(row, mirrors)) for row in selected],
        "timeline": [{"time": _stamp(stamp), "funds": funds_projection.summarize_rows(values),
                      **funds_projection.public_fields(funds_projection.summarize_rows(values))}
                     for stamp, values in sorted(timeline.items())],
        **({"ledger_summary": ledger} if ledger else {}),
    }


def stated(body, summary, undrawn, policy):
    """What a projection states of its whole selection, beside its accounts, relations and records."""
    from . import account_identity, funds_projection
    return {
        "case_id": str(body.case_id), "canvas_id": str(body.canvas_id), "scope": body.scope,
        "ledgers_unread": account_identity.unread(body.case_id),
        "window": {"start": _stamp(body.start), "end": _stamp(body.end), "include_undated": body.include_undated,
                   "until": _stamp(body.until)},
        "summary": summary, "funds": summary["funds"], "time_min": summary["time_min"], "time_max": summary["time_max"],
        "undrawn": undrawn, "complete": True, "limits": {"max_canvas_flows": MAX_FLOWS, "max_provenance": MAX_PROVENANCE},
        **policy, "statistics_policy": funds_projection.SELECTION_POLICY, "transaction_count": summary["selected_count"],
        "semantics": "selected_confirmed_events_and_unresolved_observations; explicit_utc_or_unqualified_wall_clock; inclusive_window",
    }


def paths(body):
    from . import funds_projection
    from .table_import import _ISO_CURRENCIES
    rows, selected, mirrors, summary, _ = _load(body)
    summary["time_window_count"] = len(selected)
    summary["excluded_by_currency_count"] = 0
    if body.currency is not None:
        summary["excluded_by_currency_count"] = sum(row["currency"] != body.currency for row in selected)
        selected = [row for row in selected if row["currency"] == body.currency]
    # What a payment's receipts leave uncovered (a fee) stays with the payer: it is no step to the other account.
    selected = [row for row in selected if not row.get("fact_rest")]
    if body.mode == "chronological":
        summary["excluded_undated_for_chronology_count"] = sum(row["trade_time"] is None for row in selected)
        summary["excluded_unknown_currency_for_chronology_count"] = sum(row["currency"] not in _ISO_CURRENCIES for row in selected)
        summary["excluded_nonpositive_for_chronology_count"] = sum(row["amount"] is None or row["amount"] <= 0 for row in selected)
        selected = [row for row in selected if row["trade_time"] is not None and row["currency"] in _ISO_CURRENCIES and row["amount"] is not None and row["amount"] > 0]
    summary["selected_count"] = funds_projection.payments(selected)
    summary["funds"] = funds_projection.summarize_rows(selected)
    summary["transactions"] = funds_projection.transaction_fields(selected)
    summary["amount_totals"] = summary["transactions"]["amount_totals"]
    # The other relations a fact's records stand on (a same-side payment judged
    # one across an evidence record and a table row) are real connections of
    # the fact, never a second count (ruling on 4e3a1a2).
    canvas_rows = {row["id"]: row for row in rows}
    observed = {}
    for row in selected:
        own = (row["payer_account"], row["payee_account"])
        found = sorted({(canvas_rows[flow_id]["payer_account"], canvas_rows[flow_id]["payee_account"])
                        for flow_id in mirrors.get(row["id"], []) if flow_id in canvas_rows} - {own})
        found = [edge for edge in found if edge[0] and edge[1]]
        if found:
            observed[row["id"]] = found
    metadata = _account_metadata(body.case_id, {account for row in selected
                                              for relation in [(row["payer_account"], row["payee_account"]),
                                                               *observed.get(row["id"], [])]
                                              for account in relation},
                                 {flow_id for row in selected for flow_id in [row["id"], *mirrors.get(row["id"], [])]})
    start_accounts = _resolve_account(body.start_account, metadata)
    end_accounts = _resolve_account(body.end_account, metadata)
    # A path always stays within one currency, including explicitly unknown "".
    # Topology traverses aggregated directed relations; chronology traverses
    # original canonical occurrences, each proved later than the one before it
    # on the transit account's ledger, as the whole-case analysis orders them.
    chronological = body.mode == "chronological"
    from . import analytics
    analytics.ledger_clocks(body.case_id, selected, orders=chronological)
    unproved, reversed_pairs = set(), set()
    grouped = defaultdict(list)
    for row in selected:
        for payer, payee in [(row["payer_account"], row["payee_account"]), *observed.get(row["id"], [])]:
            grouped[(payer, payee, row["currency"])].append(row)
    # Hops from each account to an end account by directed relations within one currency:
    # a step left out is counted only when its target reaches the end in the hops left.
    # Time and accounts already passed are not considered, so the counts are upper bounds.
    distance = {}
    if chronological:
        reverse = defaultdict(set)
        for source, target, currency in grouped:
            reverse[(target, currency or "")].add(source)
        frontier = deque((account, currency) for account in sorted(end_accounts)
                         for currency in sorted({currency or "" for _, _, currency in grouped}))
        distance = dict.fromkeys(frontier, 0)
        while frontier:
            node = frontier.popleft()
            for source in reverse.get(node, ()):
                if (source, node[1]) not in distance:
                    distance[(source, node[1])] = distance[node] + 1
                    frontier.append((source, node[1]))
    adjacency = defaultdict(list)
    for (source, target, currency), values in sorted(grouped.items(), key=lambda item: (item[0][0], item[0][1], item[0][2] or "")):
        if chronological:
            for row in values:
                adjacency[source].append((target, currency, [row], row))
        else:
            adjacency[source].append((target, currency, values, None))
    queue = deque((account, [account], [], None, None) for account in sorted(start_accounts))
    found, examined, reason = [], 0, None
    if len(queue) > MAX_SEARCH_STATES:
        reason = "search_state_limit"
    while queue and reason is None:
        account, visited, steps, currency, previous = queue.popleft()
        if len(steps) >= body.max_hops:
            continue
        for target, edge_currency, values, entry in adjacency.get(account, []):
            examined += 1
            if examined > MAX_SEARCH_STEPS:
                reason = "search_step_limit"
                break
            if target in visited or (steps and currency != edge_currency):
                continue
            if chronological and previous is not None:
                # The credit into this account must be proved earlier than the debit
                # out of it; an order the records leave open is not a strict step.
                relation = analytics.time_relation(previous, entry, account)
                if relation != -1:
                    if distance.get((target, edge_currency or ""), body.max_hops) <= body.max_hops - len(steps) - 1:
                        (unproved if relation is None else reversed_pairs).add((previous["id"], entry["id"]))
                    continue
            next_steps = steps + [(account, target, edge_currency, values)]
            next_visited = visited + [target]
            if target in end_accounts:
                found.append((next_visited, next_steps, edge_currency))
                if len(found) > body.max_paths:
                    found.pop()
                    reason = "result_limit"
                    break
            elif len(next_steps) < body.max_hops:
                if len(queue) >= MAX_SEARCH_STATES:
                    reason = "search_state_limit"
                    break
                queue.append((target, next_visited, next_steps, edge_currency, entry))
    original_ids = {flow_id for _, steps, _ in found for _, _, _, values in steps for row in values
                    for flow_id in [row["id"], *mirrors.get(row["id"], [])]}
    references = _provenance(body.case_id, original_ids)
    by_id = {row["id"]: row for row in rows}
    # A hop check may compare the transit account's own record of a fact that the
    # canvas or window left out; its evidence is returned with the check.
    scope_ids = {str(flow_id) for row in selected for flow_id in [row["id"], *mirrors.get(row["id"], [])]}
    undecided = iter(funds_projection.undecided_among(
        body.case_id, [[[row["id"], *mirrors.get(row["id"], [])] for row in values] for _, steps, _ in found
                       for _, _, _, values in steps]))
    records = {entry["id"]: entry for row in selected for entry in row.get("_entries", ())}
    outside = set()
    result = []
    principal_budget = {"remaining": 20}
    for accounts, steps, currency in found:
        result.append({"accounts": accounts,
                       "display_accounts": [_display_account(account, metadata) for account in accounts],
                       "hops": len(steps), "currency": currency,
                       "steps": [{"source": source, "target": target, "currency": step_currency,
                                  "source_display_account": _display_account(source, metadata),
                                  "target_display_account": _display_account(target, metadata),
                                  "funds": funds_projection.summarize_rows(values),
                                  "count": funds_projection.payments(values), "undecided_groups": next(undecided),
                                  "amount": funds_projection.transaction_fields(values)["amount_totals"][0]["amount"],
                                  "flow_ids": [str(row["id"]) for row in values],
                                  # Folded observations keep their own clock: mixed bases give no range.
                                  **_step_times(values, [by_id[flow_id] for row in values
                                                         for flow_id in [row["id"], *mirrors.get(row["id"], [])]], mirrors)}
                                 for source, target, step_currency, values in steps]})
        if chronological:
            # The pair of times each step was ordered by, and whose ledger wrote them.
            result[-1]["hop_checks"] = [
                {**check, "credit_id": str(check["credit_id"]), "debit_id": str(check["debit_id"]),
                 "display_account": _display_account(check["account"], metadata),
                 **{side + "_entry_in_scope": None if check[side + "_entry_id"] is None
                    else check[side + "_entry_id"] in scope_ids for side in ("credit", "debit")}}
                for check in analytics.hop_checks([values[0] for _, _, _, values in steps],
                                                  [target for _, target, _, _ in steps[:-1]])]
            outside.update(check[side + "_entry_id"] for check in result[-1]["hop_checks"]
                           for side in ("credit", "debit") if check[side + "_entry_in_scope"] is False)
        from . import principal_evidence
        result[-1]["principal"] = principal_evidence.path_result(
            body.case_id, body, result[-1], by_id, budget=principal_budget)
    if outside:
        outside_references = _provenance(body.case_id, {int(flow_id) for flow_id in outside})
        for path in result:
            for check in path["hop_checks"]:
                for side in ("credit", "debit"):
                    if check[side + "_entry_in_scope"] is False:
                        entry = records.get(check[side + "_entry_id"], {"id": check[side + "_entry_id"]})
                        check[side + "_entry_provenance"] = {
                            "flow_id": str(entry["id"]), **transaction_time.public(entry),
                            "sources": outside_references.get(int(entry["id"]), [])}
    if chronological:
        # Distinct credit-then-debit pairs, whose debit could still reach the end, left out
        # because the records leave their order open or put the debit first. A truncated
        # search counts only the pairs it examined.
        summary["excluded_unproved_order_step_count"] = len(unproved)
        summary["excluded_reversed_order_step_count"] = len(reversed_pairs)
        summary["excluded_order_counts_complete"] = reason is None
    evidence_ids = {row["id"] for _, steps, _ in found for _, _, _, values in steps for row in values}
    flows = [_flow(row, mirrors, references, by_id, _display_record(row, mirrors))
             for row in selected if row["id"] in evidence_ids]
    _show_midnights(body.case_id, result, flows, selected)
    return {"case_id": str(body.case_id), "canvas_id": str(body.canvas_id), "scope": body.scope,
            "start_accounts": sorted(start_accounts), "end_accounts": sorted(end_accounts),
            "start_display_accounts": [_display_account(account, metadata) for account in sorted(start_accounts)],
            "end_display_accounts": [_display_account(account, metadata) for account in sorted(end_accounts)],
            "mode": body.mode, "currency": body.currency, "paths": result, "complete": reason is None,
            "flows": flows,
            "truncation_reason": reason, "summary": summary,
            "completeness_scope": "simple_paths_within_requested_scope_window_currency_and_max_hops",
            "limits": {"max_hops": body.max_hops, "max_paths": body.max_paths, "search_steps": min(examined, MAX_SEARCH_STEPS),
                       "max_search_steps": MAX_SEARCH_STEPS, "max_search_states": MAX_SEARCH_STATES,
                       "max_canvas_flows": MAX_FLOWS},
            **_resolution_metadata(body), "statistics_policy": funds_projection.SELECTION_POLICY,
            "semantics": "simple_directed_paths; same_currency; " +
                         ("strictly_increasing_transit_ledger_times; " if chronological else "topological_only; ") +
                         "relationship_amounts_are_not_principal; separate_recorded_book_first_exit_attribution"}
