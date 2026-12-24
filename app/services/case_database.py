"""Read-only case database for the Agent panel and the background review.

A snapshot is a separate DuckDB database holding one case's current ledger
and source links at one analysis revision. It holds no case number and
nothing of any other case. Once loaded it is locked: one thread, a memory
budget borrowed through ``db.spare_memory``, no Python replacement scans, no
external access, and a locked configuration, so no statement run on it can
read a file, the environment, another database or change a setting. The
statement check (``case_database_check``) is the second, independent layer;
what runs is the syntax tree that check accepted.

Results go to the local model with the original values. Receipts and the
local query record keep only the statement's digest, the tables it reads and
the number of rows; the statement text stays in the isolated review record.
"""
from __future__ import annotations

import datetime as dt
import decimal
import hashlib
import json
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path

import duckdb

from .. import db, duckdb_engine, funds_projection, table_import, table_time_formats, time_precision
from . import canvas_sums, case_database_check as check, case_money_guard, import_row_clock

TABLES = ("ledger_rows", "accounts", "pairs_known", "source_records", "pending_members")

# One record per standing flow; when several original records support it, the
# one the review evidence tools cite (decisions/evidence_pair._SOURCE_SQL,
# applied to the whole case): an active source operation, imported or
# duplicate, a session with a suffix first, imported before duplicate, then
# the lowest source and record number.
# Every table is written in a stated order, its own key: a statement that names no order reads the
# rows as they were written, and each snapshot of a revision must answer it alike.
# Reuse the product's per-observation fact partition. A conflicted observation
# stays searchable but is outside the ordinary transaction totals.
# Read a range of flows at a time ($2 to $3): the wide rows of a large case fit no memory budget at once,
# and none of these columns depends on which other flows are read with it.
_LEDGER_SQL = funds_projection.cte("select * from effective_flows where case_id=$1 and id between $2 and $3") + """, chosen as (
    select fs.flow_id,fs.source_id,fs.source_row record_no,r.member_path,r.source_row src_row
    from flow_sources fs
    join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
    join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
    join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
    left join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
    left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
    where fs.case_id=$1 and fs.flow_id between $2 and $3 and r.disposition in ('imported','duplicate') and op.active is distinct from false
    qualify row_number() over (partition by fs.flow_id order by
        (session.suffix is not null) desc,(r.disposition='imported') desc,s.source_id,r.record_no)=1
)
select c.source_id,c.record_no::varchar record_no,f.id::varchar flow_no,
    coalesce(mt.material_name,s.filename) file,c.member_path sheet,c.src_row::varchar src_row,
    coalesce(f.trade_time,f.trade_time_utc)::varchar "time",f.amount::varchar amount,f.balance::varchar balance,
    f.currency,
    case when f.own_transfer is not null then case f.own_transfer when 'out' then '出' when 'in' then '入' end
        when f.self_account=f.payer_account then '出' when f.self_account=f.payee_account then '入' end way,
    f.raw_self_account own_account,f.self_name own_name,f.self_source_card own_card,
    f.raw_payer_account payer_account,f.payer_name,f.payer_bank,
    f.raw_payee_account payee_account,f.payee_name,f.payee_bank,
    -- An end the ledger does not book (own_transfers, a placeholder) names no counterparty.
    case when f.self_account=f.payer_account then case when coalesce(f.payee_account,'')<>'' then f.raw_payee_account end
        when f.self_account=f.payee_account then case when coalesce(f.payer_account,'')<>'' then f.raw_payer_account end end peer_account,
    case when f.own_transfer is not null then '本人账户内划转' when f.self_account=f.payer_account then f.payee_name when f.self_account=f.payee_account then f.payer_name end peer_name,
    f.summary,f.channel,f.trade_no,f.trade_time_utc::varchar utc_time,
    case when em.status='conflict' then null when f.fact_event_id is not null then 'event:'||eg.member_no::varchar
         else 'flow:'||coalesce(f.fact_rep_id,f.id)::varchar end fact_key,
    case when em.status is distinct from 'conflict' then f.fact_amount::varchar end fact_amount,
    case when em.status is distinct from 'conflict' then f.fact_currency end fact_currency,
    em.status event_status,em.reason event_reason
from selected_observations f
left join event_members em on em.case_id=f.case_id and em.flow_id=f.id
-- One short, lossless group label per event. This member number sets neither order nor display preference.
left join (select event_id,min(flow_id) member_no from event_members
           where case_id=$1 and status='confirmed' and event_id in (
               select event_id from event_members where case_id=$1 and flow_id between $2 and $3)
           group by event_id) eg on eg.event_id=f.fact_event_id
join chosen c on c.flow_id=f.id
join import_sources s on s.case_id=f.case_id and s.source_id=c.source_id
left join import_materials mt on mt.case_id=f.case_id and mt.source_id=c.source_id
where f.case_id=$1 order by f.id"""

# Journal ordinals and member-local physical rows are different keys. A
# repeated delivery of a ledger is another support, not another observation.
# Read a range of records at a time too, from ($2,$3) to ($4,$5).
_RECORDS_SQL = """select r.source_id,r.record_no::varchar record_no,fs.flow_id::varchar flow_no,
    coalesce(mt.material_name,s.filename) file,r.member_path sheet,r.source_row::varchar src_row,
    r.disposition,r.reason_code,s.parser_version,
    coalesce(json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.row.trade_time'),
             f.trade_time::varchar) registered_time,
    json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
    json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited,
    json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.header_scope') header_scope
from import_records r join import_sources s using(case_id,source_id)
left join import_materials mt using(case_id,source_id)
left join import_source_operations op using(case_id,source_id)
left join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
left join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
where r.case_id=$1 and (r.source_id,r.record_no) between ($2,$3) and ($4,$5)
    and op.active is distinct from false and r.disposition<>'removed'
order by r.source_id,r.record_no"""

_PENDING_SQL = """select * from (
select m.flow_id::varchar flow_no,'mirror' kind,m.group_key,m.side,
    (g.candidates_complete and not g.oversize)::varchar candidates_complete
from mirror_group_members m join mirror_groups g using(case_id,group_key)
where m.case_id=$1 and g.verdict is null
union all
select m.flow_id::varchar,'same_side',m.group_key,null,(not g.oversize)::varchar
from same_side_group_members m join same_side_groups g using(case_id,group_key)
where m.case_id=$1 and not coalesce(g.settled,false) and (g.oversize or exists (
    select 1 from same_side_group_pairs p where p.case_id=m.case_id and p.group_key=m.group_key and p.judged is null))
union all
select flow_id::varchar,'event',pending_group,null,null from event_members
where case_id=$1 and pending_group is not null and status='unknown'
) order by flow_no::bigint,kind,group_key,side"""

# The main-account marks of the case, by the number as each own record wrote it.
_MAIN_SQL = """select distinct f.raw_self_account account,m.source main_mark
from effective_flows f join effective_main_accounts m on m.case_id=f.case_id and m.account=f.self_account
where f.case_id=? and coalesce(f.raw_self_account,'')<>''"""

# Established relations only (nothing pending): the two-ledger folds (mirror_pairs, a
# rule code, or ``decided_same`` and the standing "same" decision naming the record),
# the same-side folds (a standing "same" decision naming the record, else the number
# rule), and the records a confirmed settlement notice joins (event_members, the
# lowest record kept). A same-side fold wins over a mirror row of the same record,
# as fact_fold_members reads them.
_PAIRS_SQL = """with mirror_standing as (
    select d.decision_id,d.actor,d.seq,m.flow_id from mirror_decisions d
    join mirror_decision_members m on m.case_id=d.case_id and m.decision_id=d.decision_id
    where d.case_id=$1 and d.verdict='same'
      and not exists(select 1 from mirror_decisions n where n.case_id=d.case_id and n.supersedes=d.decision_id)
), side_standing as (
    select d.decision_id,d.actor,d.seq,m.flow_id from same_side_decisions d
    join same_side_decision_members m on m.case_id=d.case_id and m.decision_id=d.decision_id
    where d.case_id=$1 and d.verdict='same'
      and not exists(select 1 from same_side_decisions n where n.case_id=d.case_id and n.supersedes=d.decision_id)
), side as (
    select s.flow_id,s.kept_id,
      (select decision_id from side_standing d where d.flow_id in (s.flow_id,s.kept_id) order by seq desc limit 1) decision_id,
      (select actor from side_standing d where d.flow_id in (s.flow_id,s.kept_id) order by seq desc limit 1) actor
    from same_side_folds s where s.case_id=$1 and s.flow_id<>s.kept_id
      and not exists(select 1 from case_reversals x where x.case_id=s.case_id and x.paired and x.flow_id in (s.flow_id,s.kept_id))
), mirror as (
    select mp.flow_id,mp.kept_id,mp.rule,
      (select decision_id from mirror_standing d where d.flow_id in (mp.flow_id,mp.kept_id) order by seq desc limit 1) decision_id,
      (select actor from mirror_standing d where d.flow_id in (mp.flow_id,mp.kept_id) order by seq desc limit 1) actor
    from mirror_pairs mp where mp.case_id=$1 and mp.flow_id<>mp.kept_id
      and not exists(select 1 from same_side_folds s where s.case_id=mp.case_id and s.flow_id=mp.flow_id)
), settled as (
    select m.flow_id,min(m.flow_id) over (partition by m.event_id) kept_id,m.event_id
    from event_members m where m.case_id=$1 and m.status='confirmed'
)
select * from (
select flow_id::varchar flow_no,kept_id::varchar kept_flow_no,'同侧重复' kind,
    coalesce(decision_id,'same_side_number') basis,coalesce(actor,'rule') decided_by from side
union all
select flow_id::varchar,kept_id::varchar,'两侧账本同笔',
    case when rule='decided_same' then coalesce(decision_id,rule) else rule end,
    case when rule='decided_same' then coalesce(actor,'user') else 'rule' end from mirror
union all
select flow_id::varchar,kept_id::varchar,'清算说明同笔',event_id,'unrecorded' from settled
where flow_id<>kept_id and not exists(select 1 from fact_fold_members k where k.case_id=$1 and k.flow_id=settled.flow_id)
) order by flow_no::bigint"""

_SCHEMA = {
    "ledger_rows": """create table ledger_rows (
        source_id varchar not null, record_no bigint not null, flow_no bigint not null,
        file varchar, sheet varchar, src_row bigint, "time" timestamp,
        amount decimal(18,2), balance decimal(18,2), currency varchar, way varchar,
        own_account varchar, own_name varchar, own_card varchar,
        payer_account varchar, payer_name varchar, payer_bank varchar,
        payee_account varchar, payee_name varchar, payee_bank varchar,
        peer_account varchar, peer_name varchar,
        summary varchar, channel varchar, trade_no varchar,
        utc_time timestamp, fact_key varchar, fact_amount decimal(18,2), fact_currency varchar,
        event_status varchar, event_reason varchar, primary key (source_id, record_no))""",
    "source_records": """create table source_records (
        source_id varchar, record_no bigint, flow_no bigint, file varchar, sheet varchar, src_row bigint,
        disposition varchar, reason_code varchar, header_row bigint, source_time timestamp,
        time_precision varchar, primary key (source_id, record_no))""",
    "pending_members": """create table pending_members (
        flow_no bigint, kind varchar, group_key varchar, side varchar, candidates_complete boolean)""",
    "pairs_known": """create table pairs_known (
        flow_no bigint not null primary key, kept_flow_no bigint not null, kind varchar not null,
        basis varchar, decided_by varchar)""",
}

# One sentence per column, shown by the schema tool (Chinese, the panel's language).
DESCRIPTIONS = {
    "ledger_rows": ("本案生效观察，每个 flow_no 一行、只有一个方向。登记值，来源仅列首选项。同笔两侧可能都在", {
        "source_id": "来源号", "record_no": "登记记录序号（不是物理行号）", "flow_no": "流水号",
        "file": "材料名", "sheet": "工作表或压缩包成员", "src_row": "原件物理行号",
        "time": "登记本地时间，缺时退到 UTC，精度见 source_records", "amount": "金额", "balance": "余额，未知为空", "currency": "币种",
        "way": "出、入，或空", "own_account": "本方账号（原件所写）", "own_name": "本方户名",
        "own_card": "本方卡号（原件所写）", "payer_account": "付款方账号（原件所写）", "payer_name": "付款方户名",
        "payer_bank": "付款方开户行", "payee_account": "收款方账号（原件所写）", "payee_name": "收款方户名",
        "payee_bank": "收款方开户行", "peer_account": "对方账号，出取收款方、入取付款方", "peer_name": "对方户名，取法同上",
        "summary": "摘要", "channel": "渠道", "trade_no": "交易流水号",
        "utc_time": "有时区依据的 UTC 时刻", "fact_key": "普通统计同键计一次，冲突排除项为空",
        "fact_amount": "普通统计金额，须按 fact_key 去重", "fact_currency": "普通统计币种",
        "event_status": "事件判定，多数为空，conflict 为冲突。剔除冲突写 fact_key IS NOT NULL，这不等于去重", "event_reason": "判定原因码"}),
    "source_records": ("活动来源每个登记位置一行，主键 (source_id,record_no)。按 flow_no 找多份支持，勿联表累加金额", {
        "source_id": "来源号", "record_no": "登记序号", "flow_no": "关联观察，可空，未必生效",
        "file": "材料名", "sheet": "成员路径", "header_row": "已登记表头行，可空", "src_row": "物理行",
        "disposition": "imported 入账、duplicate 重复支持、review 或 unresolved 待核等",
        "reason_code": "处置原因码", "source_time": "本行交易时钟，未核明为空",
        "time_precision": "date 日期、date_or_midnight 午夜未定、minute 分、second 秒、fraction 小数秒、空未知"}),
    "pending_members": ("待核组每成员一行，按 kind 和 group_key 找整组，再按 flow_no 查观察。成员间不一定能配对", {
        "flow_no": "观察号", "kind": "mirror 双边、same_side 同侧、event 事件",
        "group_key": "组号", "side": "双边角色", "candidates_complete": "组内候选是否列全，空未知，不能证明组外无竞争"}),
    "accounts": ("本案本方账户（按原件所写的账号），每个一行", {
        "account": "本方账号", "name": "户名，多个用“、”连接", "cards": "用过的卡号，最近的在前",
        "main_mark": "主账号标记来源（manual 人工、auto 自动），不是主账号为空", "records": "记录数",
        "first_time": "最早交易时间", "last_time": "最晚交易时间"}),
    "pairs_known": ("已认定的同笔或重复关系，每条被并入的流水一行；待定的不在其中", {
        "flow_no": "被并入的流水号", "kept_flow_no": "保留代表这件事的流水号",
        "kind": "两侧账本同笔、同侧重复，或清算说明同笔",
        "basis": "规则码（120s 两分钟内、same_day 同日、three_day 三日内、same_side_number 同侧号码相连等）"
                 "或决定编号、清算事件编号",
        "decided_by": "认定方：rule 规则、user 用户、model 模型；unrecorded 表示案件里没有记下由谁认定（清算说明同笔）"}),
}

# Front-end defaults; the background review sets its own smaller limits.
ROW_LIMIT, CHAR_LIMIT, CELL_LIMIT = 200, 6000, 60
# Rows read past which the total is reported as "more than".
COUNT_LIMIT = 100_000
TIMEOUT_SECONDS = 20
MEMORY_FLOOR, MEMORY_CAP = 256 * 1024**2, 2 * 1024**3
# Snapshots kept at once and how long an unused one stays.
KEEP, IDLE_SECONDS = 2, 600


class SnapshotError(Exception):
    """The snapshot could not be built faithfully; ``code`` is stable."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class QueryError(Exception):
    """A statement refused or stopped; ``code`` is stable, the message is for the model."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _folder():
    return db.DATA_DIR / "case-query"


def sweep_orphans():
    """Remove every snapshot file a previous process left (one process owns the data folder)."""
    folder = _folder()
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)


def _memory_budget():
    return max(MEMORY_FLOOR, min(db.spare_memory(), MEMORY_CAP))


@dataclass
class Snapshot:
    case_id: int
    revision: str
    store: str
    connection: duckdb.DuckDBPyConnection
    path: Path | None
    reserved: frozenset
    rows: dict
    built_seconds: float
    used: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)
    closed: bool = False

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            self.connection.close()
            if self.path is not None:
                for leftover in (self.path, self.path.with_name(self.path.name + ".wal")):
                    leftover.unlink(missing_ok=True)


_BATCH = 8192
# How many flows or records of the case one reading of the main database takes.
_SEGMENT = 131_072


def _flow_ranges(case_id):
    """``(first, last, count)`` of each range of the case's effective flows, in the order of their ids."""
    return [tuple(row.values()) for row in db.q_raw("""select min(id) first_id,max(id) last_id,count(*) n from (
            select id,row_number() over (order by id) place from effective_flows where case_id=?)
        group by (place-1)//? order by first_id""", [case_id, _SEGMENT])]


def _record_ranges(case_id):
    """``(source, record, source, record)``: the first and the last of each range of the case's records, in their order."""
    return [tuple(row.values()) for row in db.q_raw("""select arg_min(source_id,place) first_source,arg_min(record_no,place) first_record,
            arg_max(source_id,place) last_source,arg_max(record_no,place) last_record from (
            select source_id,record_no,row_number() over (order by source_id,record_no) place from import_records where case_id=?)
        group by (place-1)//? order by min(place)""", [case_id, _SEGMENT])]


def _documents(case_id):
    # Some two-ended records have no own-ledger header_scope. Keep only
    # registered header positions and their physical clock bindings.
    docs = {}
    with db.raw_rows("""select import_id,json_extract(result_json,'$.table_summary.documents') documents,
                   json_extract(result_json,'$.table_summary.mapping_evidence') mappings
            from import_sessions where case_id=? and stage='done'""", [case_id]) as rows:
        for row in rows:
            for item in json.loads(row["documents"] or "[]") or ():
                docs[row["import_id"], item["member_path"]] = {
                    "header_row": item.get("header_row"), "header_rows": item.get("header_rows") or (), "clocks": {}}
            for item in json.loads(row["mappings"] or "[]") or ():
                document = docs.get((row["import_id"], item.get("member_path")))
                if document and item.get("field") in ("trade_time", "time_part"):
                    key = str(item.get("header_row")), str(item.get("column_index"))
                    document["clocks"].setdefault(key, []).append(item)
    return docs


def _clock_columns(entries, document, header, profile):
    """Reproduce the registered reader's priority without changing the retained cells."""
    bound = []
    for entry in entries:
        if entry["role"] not in ("transaction", "unspecified"):
            continue
        bindings = document["clocks"].get((header, str(entry["column_index"])), ())
        if len(bindings) != 1:
            return []
        bound.append((entry, bindings[0]))

    # A date or time part alone does not displace the other part. As in
    # table_import._interpret, only a full transaction clock takes priority.
    if not any(e["role"] == "unspecified" for e, _ in bound):
        return bound
    if any(b.get("source_role") == "transaction_time" for _, b in bound):
        return [(e, b) for e, b in bound if e["role"] == "transaction"]
    compact = profile == table_import.COMPACT_DATED_CLOCK_PROFILE
    explicit = any(e["role"] == "transaction" and b["field"] == "trade_time" and (
        e["basis"] == "explicit_offset" or not table_import._date_only(e["raw"])
        and table_import._time(e["raw"], compact_dated_clock=compact and not b.get("time_format")) is not None)
        for e, b in bound)
    if not explicit:
        return bound
    # Ask the registered parser which generic headers can corroborate the
    # transaction. Keep the journal's physical role even for manual mappings.
    candidates = table_import._candidates([e["column"] for e, _ in bound], profile)
    corroborating = {item["index"] for field in ("trade_time", "time_part")
                     for item in candidates.get(field, ()) if item.get("time_corroborates")}
    return [(e, b) for i, (e, b) in enumerate(bound) if e["role"] == "transaction" or i in corroborating]


def _registered_clock(locator, document, header, stamp, profile):
    """Check this support's own clock against its registered time. Never parse a loose cell as a date."""
    raw = locator["time_evidence"]
    if not table_time_formats.validate_source_time_evidence(raw):
        return
    proof = json.loads(raw)
    role = proof["ordinary_time_role"]
    selected = _clock_columns(proof["values"], document, header, profile)
    if not role or not any(entry["role"] == role for entry, _ in selected):
        return
    values, candidates, parts, issues = [], {"trade_time": [], "time_part": []}, {}, []
    for entry, binding in selected:
        if entry["basis"] not in ("source_wall_clock", "explicit_offset"):
            return
        # The reader takes the registered date and clock roles, including
        # manually confirmed split columns. Never infer them from the text.
        candidates[binding["field"]].append({
            "index": len(values), "source_name": entry["column"], "time_role": entry["role"],
            "time_format": binding.get("time_format"), "precise_time": profile in table_import.PRECISE_PROFILES})
        values.append(entry["wall_clock"])
    times = table_import._financial_times(
        values, candidates, issues, source_parts=parts,
        compact_dated_clock=profile == table_import.COMPACT_DATED_CLOCK_PROFILE,
        corroboration_notes={} if profile == table_import.TRADE_CLOCK_PRECISION_TRIAL_PROFILE else None)
    if issues or set(times) != {stamp}:
        return
    # Day/offset and second checks must see exactly the cells that established
    # this row's value. A neighbouring business timestamp cannot lend its zone.
    if len(selected) != len(proof["values"]):
        raw = json.dumps({**proof, "values": [e for e, _ in selected]}, ensure_ascii=False)
    source = {**locator, "time_evidence": raw, "profile": profile, "registered_time": stamp}
    precision, _ = time_precision.of(stamp, source)
    if precision != "time":
        return precision
    # The registered reader has checked agreement. Intersect the written
    # precisions here: the normalized stamp loses explicit :00 and .000.
    digits = []
    for index, (entry, binding) in enumerate(selected):
        if parts[index][0] == "date":
            continue
        wall = entry["wall_clock"]
        literal = table_time_formats.plain_time(wall) or wall
        digits.append(import_row_clock._clock_digits(literal, binding))
    return import_row_clock._resolution(max(digits)) if digits else None


def _source_record(row, documents):
    from . import trace_review

    document = documents.get((row["source_id"], row["sheet"]))
    if document:
        row["header_scope"] = trace_review._physical_header(
            {"header_scope": row["header_scope"], "source_row": int(row["src_row"])}, document)
    locator = {key: row.pop(key) for key in ("time_evidence", "time_evidence_limited")}
    scope = row.pop("header_scope")
    header = scope if scope and scope.isdecimal() and 0 < int(scope) < int(row["src_row"]) else None
    row.update(header_row=header, source_time=None, time_precision=None)
    registered, profile = row.pop("registered_time"), row.pop("parser_version")
    if not registered or not document or not header or locator["time_evidence_limited"]:
        return
    try:
        stamp = dt.datetime.fromisoformat(registered)
        precision = _registered_clock(locator, document, header, stamp, profile)
        if precision:
            row.update(source_time=str(stamp), time_precision=precision)
    except (ValueError, KeyError, TypeError):
        return  # An old or incomplete clock declaration proves no precision.


def _copy(connection, table, sql, case_id, ranges=((),)):
    """Stream the main database into a snapshot table, a range of the case and a bounded batch at a time.
    Every column arrives as text (exact: no float money) and is cast by the table's declared type."""
    for bounds in ranges:
        with db.raw_rows(sql, [case_id, *bounds], frames=True) as frames:
            for frame in frames:
                _insert(connection, table, frame)


def _copy_records(connection, case_id):
    """``_copy`` of ``source_records``, each with the clock its own cells are registered by."""
    import pandas as pd
    documents = _documents(case_id)
    for bounds in _record_ranges(case_id):
        with db.raw_rows(_RECORDS_SQL, [case_id, *bounds]) as rows:
            while batch := list(islice(rows, _BATCH)):
                for row in batch:
                    _source_record(row, documents)
                _insert(connection, "source_records", pd.DataFrame(batch, dtype=object))


def _insert(connection, table, frame):
    connection.register("incoming", frame)
    try:
        connection.execute(f"insert into {table} by name select * from incoming")
    finally:
        connection.unregister("incoming")


def _load(connection, case_id):
    """Fill the snapshot from one committed read of the case; returns the revision it belongs to."""
    from .. import analysis_snapshot
    for table in _SCHEMA:
        connection.execute(_SCHEMA[table])
    connection.execute("create table main_marks (account varchar, main_mark varchar)")
    with analysis_snapshot.case_read_snapshot(case_id):
        revision = analysis_snapshot.revision(case_id)
        flows = _flow_ranges(case_id)
        _copy(connection, "ledger_rows", _LEDGER_SQL, case_id, [(first, last) for first, last, _ in flows])
        _copy_records(connection, case_id)
        _copy(connection, "pending_members", _PENDING_SQL, case_id)
        # Every standing flow must come with the original record it is cited by: a flow
        # without one would silently drop out of the inner join.
        standing = sum(count for _, _, count in flows)
        _copy(connection, "main_marks", _MAIN_SQL, case_id)
        _copy(connection, "pairs_known", _PAIRS_SQL, case_id)
        canvas_sums.load(connection, case_id, _insert)
    copied = connection.execute("select count(*) from ledger_rows").fetchone()[0]
    if copied != standing:
        raise SnapshotError("ledger_incomplete", f"本案生效流水 {standing} 条，其中 {standing - copied} 条找不到所依的原始记录，"
                            "案件数据快照未建。")
    connection.execute("""create table accounts as
        with cards as (
          select own_account,own_card,max("time") last_used from ledger_rows
          where coalesce(own_card,'')<>'' group by all
        )
        select l.own_account account,
          string_agg(distinct l.own_name,'、' order by l.own_name) name,
          (select string_agg(c.own_card,'、' order by c.last_used desc nulls last,c.own_card)
             from cards c where c.own_account=l.own_account) cards,
          (select min(main_mark) from main_marks m where m.account=l.own_account) main_mark,
          count(*) records,min(l."time") first_time,max(l."time") last_time
        from ledger_rows l where coalesce(l.own_account,'')<>'' group by l.own_account order by l.own_account""")
    connection.execute("drop table main_marks")
    return revision


def _bound(connection, memory):
    """Before any data: one thread, the borrowed memory budget, no Python object read by its name."""
    # One thread: rows that tie under a statement's own ORDER BY come back in the same order every time.
    # tests/test_case_database_review.py (ties) checks the bytes repeat; on this data it did not turn red with
    # eight threads either, so it does not guard this line on its own.
    connection.execute("set threads=1")
    connection.execute(f"set memory_limit='{int(memory)}B'")
    connection.execute("set python_enable_replacements=false")


def _lock(connection):
    """After loading: nothing outside this database, and no setting can change again."""
    connection.execute("set enable_external_access=false")
    connection.execute("set lock_configuration=true")


def build(case_id, *, store="memory"):
    """A new locked snapshot of the case's current ledger. ``store``: memory, or file (a
    temporary database under the data folder, removed on close and at the next start)."""
    if store not in ("memory", "file"):
        raise ValueError(store)
    started = time.monotonic()
    path = None
    if store == "file":
        _folder().mkdir(parents=True, exist_ok=True)
        path = _folder() / f"{uuid.uuid4().hex}.duckdb"
        connection = duckdb_engine.connect(str(path), config={"temp_directory": ""})
    else:
        connection = duckdb_engine.connect()
    try:
        _bound(connection, _memory_budget())
        revision = _load(connection, case_id)
        if path is not None:
            connection.execute("checkpoint")
        reserved = frozenset(name.lower() for (name,) in connection.execute(
            "select view_name from duckdb_views() union select table_name from duckdb_tables()").fetchall())
        rows = {table: connection.execute(f"select count(*) from {table}").fetchone()[0] for table in TABLES}
        _lock(connection)
    except BaseException:
        connection.close()
        if path is not None:
            path.unlink(missing_ok=True)
        raise
    return Snapshot(case_id, revision, store, connection, path, reserved, rows, time.monotonic() - started)


_cache: dict = {}
_cache_lock = threading.Lock()


def snapshot(case_id, *, store="memory"):
    """The case's snapshot at its current revision: reused within a revision, rebuilt when it changes."""
    from .. import analysis_snapshot
    current = analysis_snapshot.revision(case_id)
    key = case_id, store
    with _cache_lock:
        found = _cache.get(key)
        if found is not None and found.revision == current and not found.closed:
            found.used = time.monotonic()
            return found
    fresh = build(case_id, store=store)
    with _cache_lock:
        stale = _cache.pop(key, None)
        _cache[key] = fresh
        expired = _expire_locked()
    for old in [stale, *expired]:
        if old is not None and old is not fresh:
            old.close()
    return fresh


def _expire_locked():
    now = time.monotonic()
    expired = [key for key, item in _cache.items() if now - item.used > IDLE_SECONDS]
    by_age = sorted((item.used, key) for key, item in _cache.items() if key not in expired)
    expired += [key for _, key in by_age[:max(0, len(by_age) - KEEP)]]
    return [_cache.pop(key) for key in expired]


def release(case_id=None):
    """Close the snapshots of one case (a session ended, the case was deleted), or all of them."""
    with _cache_lock:
        keys = [key for key in _cache if case_id is None or key[0] == case_id]
        gone = [_cache.pop(key) for key in keys]
    for item in gone:
        item.close()


def schema_text(snap):
    with snap.lock:
        if snap.closed:
            raise SnapshotError("snapshot_closed", "案件快照已关闭。")
        return _schema_text(snap)


def _schema_text(snap):
    lines = []
    for table in TABLES:
        title, columns = DESCRIPTIONS[table]
        lines.append(f"{table}（{snap.rows[table]} 行）：{title}")
        types = dict(snap.connection.execute(
            "select column_name,data_type from duckdb_columns() where table_name=? order by column_index",
            [table]).fetchall())
        lines += [f"  {name} {types[name]}：{text}" for name, text in columns.items()]
    lines.append(RESULT_NOTE)
    return "\n".join(lines)


def extent(snap):
    """What the case holds, in one line: how many records, over which time, in which currencies and own accounts."""
    with snap.lock:
        if snap.closed:
            raise SnapshotError("snapshot_closed", "案件快照已关闭。")
        count, first, last, currencies = snap.connection.execute(
            """select count(*),min("time")::date::varchar,max("time")::date::varchar,
                string_agg(distinct coalesce(currency,'未写'),'、' order by coalesce(currency,'未写')) from ledger_rows""").fetchone()
        accounts = snap.connection.execute("select count(*) from accounts").fetchone()[0]
    if not count:
        return "本案还没有生效流水。"
    span = f"时间 {first} 至 {last}" if first else "没有登记时间"
    return f"本案共 {count} 条流水，{span}，币种 {currencies}，本方账户 {accounts} 个。"


RESULT_NOTE = ("结果格式：每格里的竖线写成 ¦、换行写成空格，空值写 ∅，超过每格上限的截断并以 … 结尾；"
               "[source_id:record_no] 仅定位。SQL 计算、关联与汇总只作线索，不能证明原值。"
               "按币种统计，分组间同一 fact_key 不能累加。用唯一键排序后 LIMIT、OFFSET 按已列数补页，"
               "总行数仅针对当前 SQL，截断、筛选或查空不能排除竞争。")


@dataclass
class Result:
    text: str
    total: int
    listed: int
    more: bool
    tables: tuple
    digest: str
    clue: bool
    # The (source_id, record_no) of the listed rows, each once in order of first appearance, when every row names
    # a record of `ledger_rows`.
    cited: tuple = ()
    truncated: bool = False
    # The one row that counts and totals give over no record at all.
    empty: bool = False
    # The listed rows themselves, for the program's own check of an answer.
    columns: tuple = ()
    rows: tuple = ()


def digest(sql):
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()[:16]


def _cell(value, width):
    if value is None:
        text = "∅"
    elif isinstance(value, decimal.Decimal):
        text = format(value, "f")
    elif isinstance(value, dt.datetime):
        text = value.isoformat(sep=" ")
    else:
        text = str(value)
    text = text.replace("\r", " ").replace("\n", " ").replace("|", "¦")
    return text if len(text) <= width else text[:width - 1] + "…"


def _render(columns, rows, total, more, *, char_limit, cell_limit, keyed, clue):
    header = " | ".join(_cell(name, cell_limit) for name in columns)
    truncated = any(len(name) > cell_limit for name in columns)
    tail = f"共 {'超过 ' if more else ''}{total} 行，已列 {{}} 行。" + ("只作线索，不能作为依据引用。" if clue else "")
    budget = char_limit - len(tail.format(len(rows))) - 1
    if len(header) > budget:
        return ("列过多，请减少输出列再查。\n" + tail.format(0))[:char_limit], 0, True
    lines, used = [header], len(header)
    for row in rows:
        cells = [_cell(value, cell_limit) for value in row]
        line = " | ".join(cells)
        if keyed:
            values = dict(zip(columns, row))
            line = f"[{values['source_id']}:{values['record_no']}] " + line
        if used + len(line) + 1 > budget:
            break
        truncated |= any(len(str(value)) > cell_limit for value in row)
        lines.append(line)
        used += len(line) + 1
    listed = len(lines) - 1
    lines.append(tail.format(listed))
    return "\n".join(lines), listed, truncated or listed < total or more


@contextmanager
def checked_read(snap, sql, timeout=TIMEOUT_SECONDS):
    """One serialized read, including any trusted grouping over the checked selection."""
    with snap.lock:
        if snap.closed:
            raise QueryError("snapshot_closed", "这份案件数据快照已关闭，请重试。")
        try:
            checked = check.check(snap.connection, sql, TABLES, snap.reserved)
        except check.Rejected as refused:
            raise QueryError(refused.code, str(refused)) from None
        timer = threading.Timer(timeout, snap.connection.interrupt)
        timer.start()
        try:
            yield checked
        except duckdb.InterruptException:
            raise QueryError("timeout", f"查询超过 {timeout} 秒，已中止。请缩小范围。") from None
        except duckdb.OutOfMemoryException:
            raise QueryError("memory", "查询超出内存上限，已中止。请缩小范围。") from None
        except (duckdb.IOException, duckdb.PermissionException):
            # Their words can name a local path (a spill folder, the user's name): never passed on.
            raise QueryError("io", "查询时读写临时空间失败，已中止。请缩小范围后重试。") from None
        except duckdb.Error as error:
            # The engine's own words (a missing column, a failed cast) let the model correct the statement.
            raise QueryError("failed", f"查询未能执行：{str(error)[:400]}") from None
        finally:
            timer.cancel()
            snap.used = time.monotonic()


def query(snap, sql, *, row_limit=ROW_LIMIT, char_limit=CHAR_LIMIT, cell_limit=CELL_LIMIT,
          timeout=TIMEOUT_SECONDS, leads_only=False, guard_totals=False):
    """Run one checked SELECT on the snapshot and return a fixed-order, bounded text result.
    With `guard_totals`, a total mixing currencies or counting a payment twice is refused."""
    with checked_read(snap, sql, timeout) as checked:
        if guard_totals:
            currencies, folded = snap.connection.execute(
                """select list(distinct coalesce(currency,'') order by coalesce(currency,'')),
                   count(fact_key)>count(distinct fact_key) from ledger_rows""").fetchone()
            if refused := case_money_guard.refusal(checked.tree, currencies or (), folded):
                raise QueryError("total", refused)
        # Fixed order: the statement's own ORDER BY, else every column left to right.
        wrapper = "select * from json_execute_serialized_sql(?)" + ("" if checked.ordered else " order by all")
        cursor = snap.connection.execute(wrapper, [checked.tree])
        columns = [d[0] for d in cursor.description]
        kept, total = [], 0
        while total <= COUNT_LIMIT:
            batch = cursor.fetchmany(2048)
            if not batch:
                break
            if len(kept) < row_limit:
                kept += batch[:row_limit - len(kept)]
            total += len(batch)
        more = total > COUNT_LIMIT
        known = _known_records(snap.connection, columns, kept)
    clue = leads_only or known is None
    text, listed, truncated = _render(columns, kept, min(total, COUNT_LIMIT), more, char_limit=char_limit,
                                      cell_limit=cell_limit, keyed=known is not None, clue=clue)
    # Each record once, in the order it first appears.
    cited = () if clue else tuple(dict.fromkeys(known[:listed]))
    return Result(text, min(total, COUNT_LIMIT), listed, more, checked.tables, digest(sql), clue, cited, truncated,
                  len(kept) == 1 and all(value in (None, 0) for value in kept[0]) and _totals_only(checked.tree),
                  tuple(columns), tuple(kept[:listed]))


def _totals_only(tree):
    """Whether the one row is the count or total an ungrouped statement gives even over no record."""
    node = json.loads(tree)["statements"][0]["node"]
    return (node["type"] == "SELECT_NODE" and not node["group_expressions"] and not node["group_sets"]
            and case_money_guard.totals(node["select_list"]))


def _known_records(connection, columns, rows):
    """The (source_id, record_no) of each row, or None unless the result has both columns and every row names a
    record of the ledger: a statement may write any value under those names."""
    if "source_id" not in columns or "record_no" not in columns:
        return None
    at = columns.index("source_id"), columns.index("record_no")
    keys = [(row[at[0]], row[at[1]]) for row in rows]
    if not all(type(source) is str and type(record) is int for source, record in keys):
        return None
    if keys:
        found = connection.execute(
            "select count(*) from (select distinct * from (select unnest(?::varchar[]) s, unnest(?::bigint[]) r)) k"
            " join ledger_rows l on l.source_id = k.s and l.record_no = k.r",
            [[key[0] for key in keys], [key[1] for key in keys]]).fetchone()[0]
        if found != len(set(keys)):
            return None
    return keys


def _log_path():
    return db.DATA_DIR / "logs" / "case-query.jsonl"


_LOG_LIMIT = 1024 * 1024
_log_lock = threading.Lock()


def record(case_id, *, digest_text, tables, rows, outcome):
    """One local line per front-end query: time, digest, tables, rows, outcome; no values, never uploaded."""
    entry = {"at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "case_id": int(case_id),
             "digest": digest_text, "tables": list(tables), "rows": int(rows), "outcome": outcome}
    path = _log_path()
    with _log_lock:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > _LOG_LIMIT:
                path.replace(path.with_suffix(".jsonl.1"))
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass  # The record never changes a query's outcome.
