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

import contextlib
import datetime as dt
import decimal
import hashlib
import json
import re
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from .. import counterparty, counterparty_copies, db, duckdb_engine, funds_projection, rar_archive, source_ledger, table_import, table_time_formats, time_precision
from .. import time_range_projection, transaction_time
from . import canvas_sums, case_database_check as check, case_money_guard, import_row_clock

TABLES = ("ledger_rows", "accounts", "pairs_known", "source_records", "pending_members")

# A case is taken over in parts, each one statement of the main database written straight to a file and put together
# here: row by row through Python a large case takes minutes, and in one statement more memory than its budget.
# Who stands on either side: `payer_key` and `payee_key` as the canvas draws them (counterparty.leaf_source), and
# which of the two the ledger books. It books no counterparty for a move inside one account (`own_transfer`). A table
# of payer and payee names no own account, and a blank there is not the blank of an end without a number. Where it
# writes names alone the canvas draws nothing; here each end goes by its name, as a counterparty without a number does.
_NAME_ONLY = {end: f"""case when coalesce(payer_account,'')='' and coalesce(payee_account,'')='' and own_transfer is null and {counterparty.sql_given(end + '_name', name=True)}
    then {counterparty.sql_leaf_key("''", end + '_name')} else {end}_account end {end}_key""" for end in ("payer", "payee")}
_SIDES_SQL = f"""select id,{_NAME_ONLY['payer']},{_NAME_ONLY['payee']},self_account,nullif(self_account,'')=payer pays,nullif(self_account,'')=payee gets,
    own_transfer,coalesce(payer,'')<>'' payer_booked,coalesce(payee,'')<>'' payee_booked from (""" + counterparty.leaf_source(
    """select case_id,id,payer_account,payee_account,payer_account payer,payee_account payee,self_account,payer_name,payee_name,own_transfer
    from effective_flows where case_id={case}""") + ")"
_CARDS_SQL = "select id,self_source_card,payer_bank,payee_bank from effective_flows where case_id={case}"
_WRITTEN_SQL = """select id,coalesce(trade_time,trade_time_utc) "time",trade_time_utc utc_time,amount,balance,currency,self_account own_account,
    self_name own_name,payer_account,payer_name,payer_bank,payee_account,payee_name,payee_bank,
    summary,remark,channel,trade_no,trade_time
    from flows left join (select flow_id,string_agg(remark,'；' order by remark) remark from flow_remarks where case_id={case} group by flow_id) on flow_id=id
    where case_id={case}"""
# Reuse the product's per-observation fact partition: only records in an event, a fold or a pending link come out of
# it, every other one is a payment of its own.
_FACTS_SQL = funds_projection.cte("select case_id,id,amount,currency,balance from flows where case_id={case}", unique=True, totals=True) + (
    "select id,fact_event_id,fact_rep_id,fact_amount,fact_currency from selected_observations")
_MEMBERS_SQL = "select flow_id id,event_id,status,reason from event_members where case_id={case}"
# Every active original record of a flow. Journal ordinals and member-local physical rows are different keys.
_LINKS_SQL = """select fs.flow_id id,r.source_id,r.record_no,r.member_path sheet,r.source_row src_row,r.disposition,
    exists(select 1 from import_members m where m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path) registered
    from flow_sources fs join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
    where fs.case_id={case} and r.disposition<>'removed' and fs.disposition in ('imported','duplicate')"""
_RECORDS_SQL = """select source_id,record_no,member_path sheet,source_row src_row,disposition,reason_code,
    json_extract_string(json_extract_string(details_json,'$.source_ledger_evidence'),'$.row.trade_time') registered_time,
    json_extract_string(details_json,'$.source_time_evidence') time_evidence,
    json_extract_string(details_json,'$.source_time_evidence_limited') time_evidence_limited,
    json_extract_string(json_extract_string(details_json,'$.source_ledger_evidence'),'$.header_scope') header_scope
    from import_records where case_id={case} and disposition<>'removed'"""
_SOURCES_SQL = """select s.source_id,coalesce(mt.material_name,s.filename) file,s.filename,s.parser_version,session.suffix is not null has_suffix,
    json_extract(session.result_json,'$.table_summary.member_names') member_names,
    op.active is distinct from false standing
    from import_sources s left join import_materials mt using(case_id,source_id) left join import_source_operations op using(case_id,source_id)
    left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id where s.case_id={case}"""
_PARTS = {"sides": _SIDES_SQL, "cards": _CARDS_SQL, "written": _WRITTEN_SQL, "facts": _FACTS_SQL, "members": _MEMBERS_SQL,
          "links": _LINKS_SQL, "records": _RECORDS_SQL, "sources": _SOURCES_SQL,
          "sheets": "select source_id,member_path sheet from import_members where case_id={case}",
          "marks": "select account,source,name from effective_main_accounts where case_id={case}"}

# Private to canvas selection. Keep the real member key for joining and the name the user sees
# for searching. Standalone readers also register keys (table.csv, worksheets/0001).
_FILES_SQL = """create table file_members as
    with labels as (select s.source_id,j.key path,json_extract_string(j.value,'$') label
        from {sources} s, json_each(s.member_names) j where s.standing),
    members as (select source_id,sheet,regexp_replace(sheet,'(^|/)worksheets/[0-9]{4}$','') path from {sheets})
    select s.source_id,m.sheet,s.file,s.filename,s.has_suffix,
        case when lower(regexp_extract(s.filename,'[.][^./]+$')) in (select unnest(?::varchar[]))
            then regexp_replace(coalesce(a.label,b.label,m.path),'(^|/)worksheets/[0-9]{4}$','') end member_name
    from members m join {sources} s using(source_id)
    left join labels a on a.source_id=m.source_id and a.path=m.sheet
    left join labels b on b.source_id=m.source_id and b.path=m.path
    where s.standing"""

# Keep the journal's disposition even after a later statement has reopened the observation.
# Only the exact checked link may stand beside ordinary imports. The journal's record number
# and its member-local physical row are independent, including after a package remap.
def _reopened(flow):
    return f"""exists (select 1 from reopened h where h.flow_no=l.{flow} and h.source_id=l.source_id
        and h.record_no=l.record_no and h.sheet=l.sheet and h.src_row=l.src_row)"""


# A retained session first, then an ordinary import and the lowest source and record number.
SOURCE_ORDER = "has_suffix desc,(disposition='imported') desc,source_id,record_no"
_CHOSEN_SQL = f"""create temp table chosen as select l.id,l.source_id,l.record_no,l.sheet,l.src_row,s.file from {{links}} l join {{sources}} s using(source_id)
    where l.registered and s.standing and (l.disposition in ('imported','duplicate') or {_reopened('id')})
    qualify row_number() over (partition by l.id order by {SOURCE_ORDER})=1"""
# Every table is written in a stated order, its own key: a statement that names no order reads the rows as they were
# written, and each snapshot of a revision must answer it alike. A conflicted observation stays searchable but is
# outside the ordinary transaction totals. An event goes by one short, lossless label, which sets neither order nor
# display preference: its lowest member.
_LEDGER_SQL = """insert into ledger_rows by name select c.source_id,c.record_no,k.id flow_no,c.file,c.sheet,c.src_row,
    w."time",w.amount,w.balance,w.currency,
    case when k.own_transfer is not null then case k.own_transfer when 'out' then '出' when 'in' then '入' end
        when k.pays then '出' when k.gets then '入' end way,
    w.own_account,w.own_name,b.self_source_card own_card,w.payer_account,w.payer_name,b.payer_bank,w.payee_account,w.payee_name,b.payee_bank,
    case when b.payer_bank is distinct from w.payer_bank then '由账户资料补' end payer_bank_basis,
    case when b.payee_bank is distinct from w.payee_bank then '由账户资料补' end payee_bank_basis,
    -- An end the ledger does not book (own_transfers, a placeholder) names no counterparty.
    case when k.pays then case when k.payee_booked then w.payee_account end
        when k.gets then case when k.payer_booked then w.payer_account end end peer_account,
    case when k.own_transfer is not null then '本人账户内划转' when k.pays then w.payee_name when k.gets then w.payer_name end peer_name,
    w.summary,w.remark,w.channel,w.trade_no,w.utc_time,
    case when m.status='conflict' then null when f.fact_event_id is not null then 'event:'||e.member_no
         else 'flow:'||coalesce(f.fact_rep_id,k.id) end fact_key,
    case when m.status is distinct from 'conflict' then case when f.id is null then w.amount else f.fact_amount end end fact_amount,
    case when m.status is distinct from 'conflict' then case when f.id is null then w.currency else f.fact_currency end end fact_currency,
    m.status event_status,m.reason event_reason
    from {sides} k join {written} w on w.id=k.id join {cards} b on b.id=k.id join chosen c on c.id=k.id
    left join {facts} f on f.id=k.id left join {members} m on m.id=k.id left join event_labels e on e.event_id=f.fact_event_id
    where k.id between ? and ? and w.id between ? and ? and b.id between ? and ? order by k.id"""
# A repeated delivery of a ledger is another support, not another observation.
_SUPPORTS_SQL = """insert into source_records by name select r.source_id,r.record_no,l.id flow_no,s.file,r.sheet,r.src_row,r.disposition,r.reason_code
    from {records} r join {sources} s using(source_id) left join {links} l on l.source_id=r.source_id and l.record_no=r.record_no and l.registered
    where s.standing and r.source_id in (select unnest(?::varchar[])) and r.record_no between ? and ? order by r.source_id,r.record_no"""
# What the clock columns of `source_records` are read from, until they are (`_clocks`).
_CLOCKS_SQL = f"""create table record_clocks as select r.source_id,r.record_no,l.id flow_no,r.sheet,r.src_row,s.parser_version,
    coalesce(r.registered_time,w.trade_time::varchar) registered_time,r.time_evidence,r.time_evidence_limited,r.header_scope,
    {_reopened('id')} reopened
    from {{records}} r join {{sources}} s using(source_id) left join {{links}} l on l.source_id=r.source_id and l.record_no=r.record_no and l.registered
    left join {{written}} w on w.id=l.id where s.standing"""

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
    select mp.flow_id,mp.kept_id,mp.rule,(select group_key from mirror_fold_groups g
        where g.case_id=mp.case_id and g.flow_id=mp.flow_id) group_key,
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
    coalesce(decision_id,'same_side_number') basis,coalesce(actor,'rule') decided_by,null::varchar group_key from side
union all
select flow_id::varchar,kept_id::varchar,case when group_key is null then '两侧账本同笔' else '两侧账本同组' end,
    case when rule='decided_same' then coalesce(decision_id,rule) else rule end,
    case when rule='decided_same' then coalesce(actor,'user') else 'rule' end,group_key from mirror
union all
-- One payment written in unlike amounts: its row beside its first receipt. Each keeps a key of its own.
select c.flow_id::varchar,(select min(r.flow_id) from covered_payments r where r.case_id=c.case_id and r.unit=c.unit and r.side='payee')::varchar,
    '同笔金额不同','decided_same','user',c.unit from covered_payments c where c.case_id=$1 and c.side='payer'
union all
select flow_id::varchar,kept_id::varchar,'清算说明同笔',event_id,'unrecorded',null from settled
where flow_id<>kept_id and not exists(select 1 from fact_fold_members k where k.case_id=$1 and k.flow_id=settled.flow_id)
) order by flow_no::bigint"""

_SCHEMA = {
    "ledger_rows": """create table ledger_rows (
        source_id varchar not null, record_no bigint not null, flow_no bigint not null,
        file varchar, sheet varchar, src_row bigint, "time" timestamp,
        amount decimal(18,2), balance decimal(18,2), currency varchar, way varchar,
        own_account varchar, own_name varchar, own_card varchar,
        payer_account varchar, payer_name varchar, payer_bank varchar, payer_bank_basis varchar,
        payee_account varchar, payee_name varchar, payee_bank varchar, payee_bank_basis varchar,
        peer_account varchar, peer_name varchar,
        summary varchar, remark varchar, channel varchar, trade_no varchar,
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
        basis varchar, decided_by varchar, group_key varchar)""",
}

# One sentence per column, shown by the schema tool (Chinese, the panel's language).
DESCRIPTIONS = {
    "ledger_rows": ("本案生效观察，每个 flow_no 一行、只有一个方向。登记值，来源仅列首选项。同笔两侧可能都在", {
        "source_id": "来源号", "record_no": "登记记录序号（不是物理行号）", "flow_no": "内部观察号，用于下钻，银行交易流水号见 trade_no",
        "file": "材料名", "sheet": "工作表或压缩包成员", "src_row": "原件物理行号",
        "time": "登记本地时间，缺时退到 UTC。只写小时的时点为空，可按整小时查，精度见 source_records", "amount": "金额", "balance": "余额，未知为空", "currency": "币种",
        "way": "出、入，或空", "own_account": "本方账号（原件所写）", "own_name": "本方户名",
        "own_card": "本方卡号（原件所写）", "payer_account": "付款方账号（原件所写）", "payer_name": "付款方户名",
        "payer_bank": "付款方开户行，原件所写，没写才由账户资料补", "payer_bank_basis": "原件没写付款方开户行时记“由账户资料补”，否则为空", "payee_account": "收款方账号（原件所写）", "payee_name": "收款方户名",
        "payee_bank": "收款方开户行，原件所写，没写才由账户资料补", "payee_bank_basis": "原件没写收款方开户行时记“由账户资料补”，否则为空",
        "peer_account": "对方账号，出取收款方、入取付款方。几份原件写的对方不一致时为空", "peer_name": "对方户名，取法同上",
        "summary": "摘要", "remark": "原件另有的备注栏，前面是原表头，没有为空", "channel": "渠道", "trade_no": "交易流水号",
        "utc_time": "有时区依据的 UTC 时刻", "fact_key": "普通统计同键计一次，冲突排除项为空",
        "fact_amount": "普通统计金额，须按 fact_key 去重", "fact_currency": "普通统计币种",
        "event_status": "事件判定，多数为空，conflict 为冲突。剔除冲突写 fact_key IS NOT NULL，这不等于去重", "event_reason": "判定原因码"}),
    "source_records": ("活动来源每个登记位置一行，主键 (source_id,record_no)。按 flow_no 找多份支持，勿联表累加金额", {
        "source_id": "来源号", "record_no": "登记序号", "flow_no": "关联观察，可空，未必生效",
        "file": "材料名", "sheet": "成员路径", "header_row": "已登记表头行，可空", "src_row": "物理行",
        "disposition": "imported 入账、duplicate 重复支持、review 或 unresolved 待核等",
        "reason_code": "处置原因码", "source_time": "本行交易时钟，未核明为空",
        "time_precision": "date 日期、date_or_midnight 午夜未定、hour 小时、minute 分、second 秒、fraction 小数秒、空未知"}),
    "pending_members": ("待核组每成员一行，按 kind 和 group_key 找整组，再按 flow_no 查观察。成员间不一定能配对", {
        "flow_no": "观察号", "kind": "mirror 双边、same_side 同侧、event 事件",
        "group_key": "组号", "side": "双边角色", "candidates_complete": "组内候选是否列全，空未知，不能证明组外无竞争"}),
    "accounts": ("本案本方账户（按原件所写的账号），每个一行", {
        "account": "本方账号", "name": "户名，多个用“、”连接", "cards": "用过的卡号，最近的在前",
        "main_mark": "主账号标记来源（manual 人工、auto 自动），不是主账号为空", "records": "记录数",
        "first_time": "最早交易时间", "last_time": "最晚交易时间"}),
    "pairs_known": ("已认定的同笔或重复关系，每条被并入的流水一行；待定的不在其中", {
        "flow_no": "被并入的内部观察号", "kept_flow_no": "代表这件事的内部观察号",
        "kind": "两侧账本同笔、两侧账本同组、同侧重复，或清算说明同笔；同笔金额不同是一笔付款对几条收款（或含手续费、换汇），"
                "两边 fact_key 不同，合计时收款照计，付款行只计收款没有覆盖的部分",
        "basis": "规则码（serial 同流水号、120s 两分钟内、same_day 同日、three_day 三日内、mutual 双方互写、mutual_name 双方互写而户名不同、mutual_later 双方互写而收款当日晚记、mutual_group 双方互写按笔数、card 按卡号对应账号、number 几本账写的同一号码只有一本账逐笔对上、named 一本账写明另一本账而后者完整且只有这一笔、both_books 一本账写明另一本账而两本账前后 10 分钟余额都连续、same_side_number 同侧号码相连等）"
                 "或决定编号、清算事件编号",
        "decided_by": "认定方：rule 规则、user 用户、model 模型；unrecorded 表示案件里没有记下由谁认定（清算说明同笔）",
        "group_key": "两侧账本同组的组号，其他为空。同组是几笔付款对几笔收款、笔数相等：只知道共几笔，不知道哪笔对哪笔，"
                     "kept_flow_no 只为少计一次，不表示这两条是同一笔。整组的流水是本组各行的 flow_no 与 kept_flow_no"}),
}

# Front-end defaults; the background review sets its own smaller limits.
ROW_LIMIT, CHAR_LIMIT, CELL_LIMIT = 200, 6000, 60
# Rows read past which the total is reported as "more than".
COUNT_LIMIT = 100_000
TIMEOUT_SECONDS = 20
MEMORY_FLOOR, MEMORY_CAP = 256 * 1024**2, 2 * 1024**3
# Snapshots kept at once and how long an unused one stays.
KEEP, IDLE_SECONDS = 2, 600
# One in a file holds little memory and takes far longer to build again.
FILE_IDLE_SECONDS = 4 * 3600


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
    """Remove every snapshot a previous process left, and nothing else in the folder. The caller holds the main
    database, which one process at a time can open: no other is reading one of these. One that cannot be removed
    now is left for the next start."""
    folder = _folder()
    for left in list(folder.iterdir()) if folder.is_dir() else ():
        if re.fullmatch(r"[0-9a-f]{32}\.(duckdb(\.wal|\.tmp)?|parts)", left.name):
            _remove(left)


def _remove(path):
    """A file or folder of a snapshot, if it is there and the system lets go of it."""
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


def _remove_store(path):
    for left in ("", ".wal", ".tmp"):
        _remove(path.with_name(path.name + left))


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
    registry: str = ""  # The registered names it was built with (`_registry`).
    documents: dict = field(default_factory=dict)
    # Whether the clock columns of `source_records` are still to be read (`clocks`).
    unread: bool = False
    kept: dict = field(default_factory=dict)  # What was worked out of it, for the next question.
    used: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)
    closed: bool = False
    closing: bool = False  # Whoever still reads it stops (`release`).
    has_reread_holds: bool = False
    stopped: threading.Event = field(default_factory=threading.Event)  # The running read is out of time.
    carrier_stamps: dict = field(default_factory=dict, repr=False)
    has_ranges: bool = False

    def clocks(self, flows=None):
        """Before the clock columns of `source_records` are used, under `lock`: of a large case they are read when asked for."""
        if self.unread:
            _clocks(self.connection, self.documents, flows, lambda: self.closing or self.stopped.is_set(),
                    ranges=self.has_ranges)
            self.unread = flows is not None

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            self.connection.close()
            if self.path is not None:
                _remove_store(self.path)


_BATCH = 8192
# What the program itself puts beside the tables for a moment (`_clocks`, the drill-down).
REGISTERED = frozenset({"incoming", "chosen_flows"})
# Rows put in order at once.
STRETCH = 200_000
# Flows from which a case is kept in a file rather than in memory, and its written clocks are read only when asked for.
LARGE = 200_000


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
    if role is None and locator.get("reopened") and time_precision.writes_seconds(locator, stamp=stamp):
        # An excluded row has no ordinary clock role (table_import). Its verified
        # pair still binds the original transaction cells. Apply the reader's
        # priority only here, without changing the journal or borrowing a clock.
        role = "transaction" if any(e["role"] == "transaction" for e in proof["values"]) else "unspecified"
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
        literal = table_time_formats.plain_time(wall, dashed=True, dotted=True) or wall
        digits.append(import_row_clock._clock_digits(literal, binding))
    return import_row_clock._resolution(max(digits)) if digits else None


def _source_record(row, documents):
    from . import trace_review

    document = documents.get((row["source_id"], row["sheet"]))
    if document:
        row["header_scope"] = trace_review._physical_header(
            {"header_scope": row["header_scope"], "source_row": int(row["src_row"])}, document)
    locator = {key: row.pop(key) for key in ("time_evidence", "time_evidence_limited")}
    locator["reopened"] = row.get("reopened", False)
    scope = row.pop("header_scope")
    header = scope if scope and scope.isdecimal() and 0 < int(scope) < int(row["src_row"]) else None
    row.update(header_row=header, source_time=None, time_precision=None)
    registered, profile = row.pop("registered_time"), row.pop("parser_version")
    if not registered:
        return
    try:
        stamp = dt.datetime.fromisoformat(registered)
        if row.get("day_bound"):
            # These clocks never went through the scalar reader. An opaque or limited
            # clock still identifies its registered day, never a minute or an instant.
            if stamp.tzinfo is None and stamp.time() == dt.time.min:
                low, high = transaction_time.printed_range(stamp, locator)
                row.update(earliest=low, latest=high, time_precision="hour" if low.hour == high.hour else "date")
            return
        if not document or not header or locator["time_evidence_limited"]:
            return
        precision = _registered_clock(locator, document, header, stamp, profile)
        if precision:
            row.update(source_time=str(stamp), time_precision=precision)
    except (ValueError, KeyError, TypeError):
        return  # An old or incomplete clock declaration proves no precision.


def reopened_links(case_id, flow_ids=None):
    """Verified exceptions to the original disposition, within the caller's one committed read.

    Only a linked D6 position can be an exception. Reuse the original pair validators
    (including frozen readback digests), never replay an original or infer a direction.
    The effective ledger still decides which observations count.
    """
    from .. import reversal_support, table_amount_sign as sign, two_ended_reversals as ends

    scope = "and s.flow_id in (select unnest(?::bigint[]))" if flow_ids is not None else ""
    rows = db.q_raw(f"""select s.flow_id,s.source_id,r.record_no,r.member_path,r.source_row,
            x.role,x.partner_source,x.partner_record,contains(r.details_json,'"{sign.ENDS_FIELD}"') two_ended,
            {','.join('f.' + k for k in source_ledger.FLOW_FIELDS)}
        from import_records r join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        join batches b on b.case_id=o.case_id and b.id=o.batch_id
        join flows f on f.case_id=s.case_id and f.id=s.flow_id
        left join case_reversals x on x.case_id=r.case_id and x.source_id=r.source_id and x.record_no=r.record_no
        where r.case_id=? {scope} and r.disposition='non_transaction' and r.reason_code='{sign.PAIRED}'
          and m.role='table' and r.record_no>0 and r.source_row between 2 and m.row_count+1
          and (s.disposition='duplicate' or s.disposition='imported' and f.batch_id=o.batch_id)
          and (x.role is null or (x.flow_id=s.flow_id and not x.paired and x.role in ('cited_rival','cited_receipt','reopened_status')))""",
        [case_id, list(flow_ids)] if flow_ids is not None else [case_id])
    if not rows:
        return set()
    wanted = {(r["source_id"], r["record_no"]): r for r in rows}
    # A debit need not carry a question of its own. Its exact mate must
    # either have been reassigned by number or still name it as the
    # original of a return disputed by the other book's receipt.
    returns = {}
    if any(r["role"] in (None, "reopened_status") for r in rows):
        returns = {(r["source_id"], r["record_no"], r["flow_id"]): r for r in db.q_raw(
            """select x.* from case_reversals x join flow_sources s
                on s.case_id=x.case_id and s.source_id=x.source_id and s.source_row=x.record_no and s.flow_id=x.flow_id
            where x.case_id=? and s.disposition in ('imported','duplicate') and (
                (x.paired and x.role='reversal' and x.partner_source<>x.source_id)
                or (not x.paired and x.role='cited_receipt'))""", [case_id])}
    checked = set()
    try:
        for two_ended in {r["two_ended"] for r in rows}:
            reader = ends if two_ended else reversal_support
            sources = {r["source_id"] for r in rows if r["two_ended"] == two_ended}
            for first, last in reader.saved_pairs(case_id, next(iter(sources)) if len(sources) == 1 else None):
                for leg, mate in ((first, last), (last, first)):
                    key = leg["source_id"], leg["record_no"]
                    row = wanted.get(key)
                    if not row or row["two_ended"] != two_ended or leg["id"] != row["flow_id"]:
                        continue
                    if two_ended and ends.print_identity(row) != ends.print_identity(leg):
                        continue
                    partner = row["partner_source"], row["partner_record"]
                    if row["role"] in (None, "reopened_status"):
                        back = returns.get((mate["source_id"], mate["record_no"], mate["id"]))
                        if leg is not first or not back:
                            continue
                        if two_ended:
                            if (row["role"] or back["role"] != "cited_receipt"
                                    or (back["partner_source"], back["partner_record"]) != key):
                                continue
                        elif back["role"] != "reversal" or leg["pending"] != (row["role"] == "reopened_status"):
                            continue
                    if row["role"] and partner != (mate["source_id"], mate["record_no"]) and not (two_ended and partner == key):
                        continue
                    if row["role"] == "cited_receipt" and (not two_ended or leg is not last):
                        continue
                    checked.add((leg["id"], *key, leg["member_path"], leg["position"]))
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, RecursionError) as error:
        raise SnapshotError("ledger_incomplete", "冲正原行和登记依据不一致，案件数据快照未建。") from error
    if checked and flow_ids is not None:
        # A live drill or click cannot rely on a link left behind after the observation
        # stopped counting. During the build this join is already made by _LEDGER_SQL.
        live = {r["id"] for r in db.q_raw(f"select id from {db.case_flows(case_id)} where id in (select unnest(?::bigint[]))",
                                          [[link[0] for link in checked]])}
        checked = {link for link in checked if link[0] in live}
    return checked


def _take(folder, case_id):
    """The parts of the case as files, in the caller's committed read: {name: how a statement reads it}."""
    # The reader of the open read, else the shared connection its lock is held for (db.read_snapshot).
    reader = getattr(db._read_state, "connection", None) or db.con()
    parts = {}
    # A posting another original names the currency of is read in that currency, and the other party
    # is the one the copies of the payment name (counterparty_copies), as on every page of the product.
    book = source_ledger.settled_flows_sql(case_id, every=True)
    for name, sql in _PARTS.items():
        if name in ("written", "facts"):
            before, found, after = sql.partition(" from flows ")
            if not found or " from flows " in after:
                raise RuntimeError(f"case database part {name} does not read the postings once")
            sql = f"{before} from {counterparty_copies.filled(book) if name == 'written' else book} {after}"
        path = (folder / f"{name}.parquet").as_posix().replace("'", "''")
        reader.execute(f"copy ({sql.replace('{case}', str(int(case_id)))}) to '{path}' (format parquet)")
        parts[name] = f"read_parquet('{path}')"
    return parts


def _insert(connection, table, frame):
    connection.register("incoming", frame)
    try:
        connection.execute(f"insert into {table} by name select * from incoming")
    finally:
        connection.unregister("incoming")


def _copy(connection, table, sql, params):
    """A small reading of the main database. Every column arrives as text and is cast by the table's declared type."""
    import pandas as pd
    rows = db.q_raw(sql, params)
    for start in range(0, len(rows), _BATCH):
        _insert(connection, table, pd.DataFrame(rows[start:start + _BATCH], dtype=object))


def _stretches(connection, sql, params=()):
    """(first, last) of each STRETCH rows by an ascending number: put in order all at once, a large case takes too much memory."""
    starts = [row[0] for row in connection.execute(
        f"select n from ({sql}) qualify (row_number() over (order by n)-1)%{STRETCH}=0 order by n", params).fetchall()]
    return [(start, after - 1) for start, after in zip(starts, [*starts[1:], (1 << 62) + 1])]


def _together(counts):
    """The sources in their order, as many at once as make no more than a STRETCH: a case can have a thousand small ones."""
    groups, held = [], STRETCH
    for source, count in counts:
        if held + count > STRETCH:
            groups.append([])
            held = 0
        groups[-1].append(source)
        held += count
    return groups


def _clocks(connection, documents, flows=None, stop=lambda: False, *, day_bound=False, ranges=False):
    """Read the clock columns of `source_records` from the registered cells, for these flows or (None) all that are left.
    `stop` is asked between rows: interrupting the connection ends a statement, not the reading of the cells."""
    import pandas as pd
    chosen, params = ("where flow_no in (select unnest(?::bigint[]))", [flows]) if flows is not None else ("", [])
    if day_bound:
        chosen, params = "where " + time_range_projection.DAY_BOUND, [table_time_formats.DAY_BOUND_POLICY] * 2
    names = ["source_id", "record_no", "sheet", "src_row", "parser_version", "registered_time", "time_evidence", "time_evidence_limited", "header_scope", "reopened"]
    while True:
        rows = [dict(zip(names, row)) for row in connection.execute(
            f"select {','.join(names)} from record_clocks {chosen} order by source_id,record_no limit {_BATCH}", params).fetchall()]
        if not rows:
            return
        for row in rows:
            if stop():
                raise duckdb.InterruptException("stopped")
            row["day_bound"] = day_bound
            _source_record(row, documents)
        columns = ["source_id", "record_no", "header_row", "source_time", "time_precision"]
        if day_bound:
            columns += ["earliest", "latest"]
        connection.register("incoming", pd.DataFrame([[None if row.get(name) is None else str(row[name]) for name in columns]
            for row in rows], columns=columns, dtype=object))
        try:
            bounds = ",_source_time_lo=i.earliest::timestamp,_source_time_hi=i.latest::timestamp" if day_bound else ""
            if ranges:
                # A date and a written unzoned midnight remain visible as
                # registered, but cannot prove any subdivision of their day.
                bounds = """,_source_time_hi=case when i.time_precision in ('date','date_or_midnight')
                    then i.source_time::timestamp + interval '23:59:59.999999' end"""
            connection.execute(f"""update source_records s set header_row=i.header_row::bigint,source_time=i.source_time::timestamp,time_precision=i.time_precision{bounds}
                from incoming i where s.source_id=i.source_id and s.record_no=i.record_no::bigint""")
            connection.execute("delete from record_clocks c using incoming i where c.source_id=i.source_id and c.record_no=i.record_no::bigint")
        finally:
            connection.unregister("incoming")


def _load(connection, case_id):
    """Fill the snapshot from one committed read of the case; returns the revision it belongs to, the registered names and the registered layouts."""
    from .. import analysis_snapshot
    for table in (*_SCHEMA.values(), *canvas_sums.TABLES.values()):
        connection.execute(table)
    folder = _folder() / f"{uuid.uuid4().hex}.parts"
    folder.mkdir(parents=True)
    try:
        with analysis_snapshot.case_read_snapshot(case_id):
            give_way(case_id)
            revision, registry = _now(case_id)
            parts = _take(folder, case_id)
            reopened = reopened_links(case_id)
            _copy(connection, "pending_members", _PENDING_SQL, [case_id])
            from . import upgrade_reread
            stamps = {}
            held = upgrade_reread.disputed_payments(case_id, stamps=stamps)
            _copy(connection, "pairs_known", _PAIRS_SQL, [case_id])
            documents = _documents(case_id)

        def run(sql, params=()):
            for name, reading in parts.items():
                sql = sql.replace("{" + name + "}", reading)
            return connection.execute(sql, params)

        run(_FILES_SQL, [sorted(rar_archive.ARCHIVE_SUFFIXES)])
        run("create temp table reopened(flow_no bigint, source_id varchar, record_no bigint, sheet varchar, src_row bigint)")
        if reopened:
            run("""insert into reopened select unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::bigint[]),
                       unnest(?::varchar[]),unnest(?::bigint[])""", list(zip(*reopened)))
        run(_CHOSEN_SQL)
        run("create temp table event_labels as select event_id,min(id) member_no from {members} where status='confirmed' group by event_id")
        for bounds in _stretches(connection, f"select id n from {parts['sides']}"):
            run(_LEDGER_SQL, [*bounds] * 3)
        # `facts` holds the records something decides about, and no other.
        run("insert into flow_sides select id,nullif(payer_key,''),nullif(payee_key,''),id in (select id from {facts}) from {sides} order by id")
        for sources in _together(run("select source_id,count(*) from {records} group by 1 order by 1").fetchall()):
            for bounds in (_stretches(connection, f"select record_no n from {parts['records']} where source_id=?", sources)
                           if len(sources) == 1 else [(0, (1 << 62))]):
                run(_SUPPORTS_SQL, [sources, *bounds])
        run(f"""create temp view ledger_supports as select l.* from source_records l
            where l.flow_no is not null and (l.disposition in ('imported','duplicate') or {_reopened('flow_no')})""")
        run(_CLOCKS_SQL)
        run("""create temp table main_marks as select distinct w.own_account account,m.source main_mark
            from {sides} k join {written} w on w.id=k.id join {marks} m on m.account=k.self_account where coalesce(w.own_account,'')<>''""")
        registered = {account: name.strip() for account, name in run("select account,name from {marks} where trim(coalesce(name,''))<>''").fetchall()}
        # Every standing flow must come with the original record it is cited by: a flow
        # without one would silently drop out of the inner join.
        standing = run("select count(*) from {sides}").fetchone()[0]
    finally:
        shutil.rmtree(folder, ignore_errors=True)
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
    for table in ("main_marks", "chosen", "event_labels"):
        connection.execute(f"drop table {table}")
    # sided_rows takes its private clock bounds from this very ledger.
    ranges = time_range_projection.prepare(connection, lambda: _clocks(connection, documents, day_bound=True))
    canvas_sums.load(connection, _insert, registered)
    if not ranges:
        for side in ("lo", "hi"):
            connection.execute(f"alter table sided_rows add column _time_{side} timestamp")
    if held:
        # These are not duplicate groups. Preserve original amounts and mark
        # only their affected rows on the private projection of this revision.
        connection.execute("alter table sided_rows add column reread_pending boolean default false")
        connection.execute("""update sided_rows set pending=true, reread_pending=true
            where flow_no in (select unnest(?::bigint[]))""", [sorted(held)])
    return revision, registry, documents, bool(held), stamps, ranges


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


BUSY = "后台正在核对流水，现在不能查账。请稍后再问一次。"


def compared(case_id):
    """In a read of the case: refuse it while its books are not compared, for the copies of one book would count twice.
    ``comparing``: asked again shortly it may be read. ``uncompared``: it broke off, and the text says what helps."""
    from .. import account_identity, case_derivation
    why = account_identity.unread(case_id)
    if why is not None:
        raise SnapshotError("comparing", BUSY) if why == "pending" else SnapshotError("uncompared", case_derivation.message(why))


def give_way(case_id):
    """In a read of the case: one whose books are not compared is not read (``compared``), and a large one leaves the memory
    to a write that borrowed it (analysis_snapshot.beside_writes says why). A loan never starts during a read, so what this
    lets through is through."""
    from .upgrade_reread import large_write
    compared(case_id)
    if db._active_headroom is not None and db._headroom_thread != threading.get_ident() and large_write(case_id):
        raise SnapshotError("busy", BUSY)


def committed(case_id):
    """A read of the case as committed, which waits for no writer: an upgrade re-read writes for minutes in one go.
    Inside a snapshot or a write of this thread's own it is that one's view."""
    from .. import analysis_snapshot
    if db.in_read_snapshot() or getattr(db._transaction_state, "depth", 0):
        return contextlib.nullcontext()
    return analysis_snapshot.case_read_snapshot(case_id)


def _large(case_id):
    with committed(case_id):
        return db.q_raw("select count(*) n from flows where case_id=?", [case_id])[0]["n"] > LARGE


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
        connection = duckdb_engine.connect(str(path), config={"temp_directory": str(path) + ".tmp"})
    else:
        connection = duckdb_engine.connect()
    try:
        _bound(connection, _memory_budget())
        revision, registry, documents, held, stamps, ranges = _load(connection, case_id)
        if not (later := connection.execute("select count(*) from ledger_rows").fetchone()[0] > LARGE):
            _clocks(connection, documents, ranges=ranges)
        if path is not None:
            connection.execute("checkpoint")
        reserved = frozenset(name.lower() for (name,) in connection.execute(
            "select view_name from duckdb_views() union select table_name from duckdb_tables()").fetchall()) | REGISTERED
        rows = {table: connection.execute(f"select count(*) from {table}").fetchone()[0] for table in TABLES}
        _lock(connection)
        if not support_current(stamps):
            raise SnapshotError("snapshot_closed", "原件的支持证据已变化，请重试。")
    except BaseException as error:
        connection.close()
        if path is not None:
            _remove_store(path)
        if isinstance(error, duckdb.OutOfMemoryException):
            raise SnapshotError("memory", "本案流水太多，超出内存上限，没有读成。") from None
        raise
    return Snapshot(case_id, revision, store, connection, path, reserved, rows, time.monotonic() - started, registry,
                    documents, later, has_reread_holds=held, carrier_stamps=stamps, has_ranges=ranges)


def _registry(case_id):
    """What the case's accounts are registered as. A name changed there is no new revision of the case, but answers use it."""
    rows = db.q_raw("select account,name,source from main_accounts where case_id=? order by all", [case_id])
    return hashlib.sha256(repr([tuple(row.values()) for row in rows]).encode()).hexdigest()


def _now(case_id):
    from .. import analysis_snapshot
    with committed(case_id):
        return analysis_snapshot.revision(case_id), _registry(case_id)


_cache: dict = {}
_cache_lock = threading.Lock()


def support_current(stamps):
    """Additional registered files may change while the database revision stays fixed."""
    if not stamps:
        return True
    from . import upgrade_reread
    return upgrade_reread.support_is_current(stamps)


def _reusable(snapshot, current):
    return ((snapshot.revision, snapshot.registry) == current and not snapshot.closed and not snapshot.closing
            and support_current(snapshot.carrier_stamps))


def check_support(snapshot):
    if not support_current(getattr(snapshot, "carrier_stamps", None)):
        raise QueryError("snapshot_closed", "原件的支持证据已变化，请重试。")


def snapshot(case_id, *, store=None):
    """The case's snapshot at its current revision: reused within a revision, rebuilt when it or a registered name changes."""
    from .. import analysis_snapshot
    store = store or ("file" if _large(case_id) else "memory")
    with committed(case_id):
        compared(case_id)  # also where the books are compared again and the revision is still the same
        current = _now(case_id)
    key = case_id, store
    with _cache_lock:
        found = _cache.get(key)
        if found is not None and _reusable(found, current):
            found.used = time.monotonic()
            return found
    fresh = build(case_id, store=store)
    try:
        current = _now(case_id)
    except BaseException:
        fresh.close()  # Of a case deleted meanwhile nothing is kept.
        raise
    with _cache_lock:
        # Another caller may have been done first, with this revision or, where the case changed meanwhile, a later one.
        newer = next((item for one, item in _cache.items() if one[0] == case_id and _reusable(item, current)
                      and (one == key or (fresh.revision, fresh.registry) != current)), None)
        if newer is not None:
            newer.used = time.monotonic()
        else:
            # An earlier revision goes however it was kept: the case may have been a large one then.
            stale = [_cache.pop(one) for one in [*_cache] if one == key or one[0] == case_id and (_cache[one].revision, _cache[one].registry) != (fresh.revision, fresh.registry)]
            _cache[key] = fresh
            expired = _expire_locked()
    if newer is not None:
        fresh.close()
        return newer
    for old in [*stale, *expired]:
        if old is not None and old is not fresh:
            old.close()
    try:
        with committed(case_id):
            analysis_snapshot.revision(case_id)
            if not support_current(fresh.carrier_stamps):
                raise SnapshotError("snapshot_closed", "原件的支持证据已变化，请重试。")
    except BaseException:
        release(case_id)  # Deleted while it was being put there.
        raise
    return fresh


def _expire_locked():
    now = time.monotonic()
    expired = [key for key, item in _cache.items() if now - item.used > (FILE_IDLE_SECONDS if item.store == "file" else IDLE_SECONDS)]
    by_age = sorted((item.used, key) for key, item in _cache.items() if key not in expired)
    expired += [key for _, key in by_age[:max(0, len(by_age) - KEEP)]]
    return [_cache.pop(key) for key in expired]


def release(case_id=None):
    """Close the snapshots of one case (a session ended, the case was deleted), or all of them."""
    with _cache_lock:
        keys = [key for key in _cache if case_id is None or key[0] == case_id]
        gone = [_cache.pop(key) for key in keys]
    for item in gone:
        item.closing = True  # Whoever still reads it is not waited for.
        while not item.lock.acquire(timeout=0.1):
            with contextlib.suppress(duckdb.Error):
                item.connection.interrupt()
        item.lock.release()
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
    """What the case holds, in one line: how many records, over which time, in which currencies and own accounts. For a
    query of the model's own, how to write an end that keeps the last day."""
    with snap.lock:
        if snap.closed:
            raise SnapshotError("snapshot_closed", "案件快照已关闭。")
        count, first, last, currencies = snap.connection.execute(
            """select count(*),min("time")::date::varchar,max("time")::date::varchar||'（这天也在内，SQL 的终点写 time < '''||(max("time")::date+1)::varchar||'''）',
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
    # The statement's own OFFSET (0 without one), or None where it is not a plain whole number: where the next
    # page starts is this plus the rows listed. Its own LIMIT, where it wrote a plain one.
    offset: "int | None" = 0
    limit: "int | None" = None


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


def written_midnights(snap, stamps):
    """`time_precision.written_midnights` of records of the snapshot, as committed: it waits for no writer. Of a case that
    has changed since, none: such a day is told alone, and `verify` ends the answer."""
    from .. import analysis_snapshot
    if not stamps:
        return set()
    with committed(snap.case_id):
        return time_precision.written_midnights(snap.case_id, stamps) if analysis_snapshot.revision(snap.case_id) == snap.revision else set()


def bare_days(snap, *, projected=False):
    """The midnights of the case that stand for a day whose clock is unknown, read under `lock`: those of a record
    whose original proves no instant (`utc_time`) and does not write the midnight out among other clocks
    (`written_midnights`)."""
    # A checked SELECT has already removed the scalar of a day-bound
    # reading. Its marker must not hide another row's written midnight.
    masked = projected and snap.has_ranges
    key = "scalar bare days" if masked else "bare days"
    if key not in snap.kept:
        bare = dict(snap.connection.execute(
            """select flow_no,"time" from ledger_rows where utc_time is null and "time"=date_trunc('day',"time")"""
            + (" and _time_lo is null" if masked else "")).fetchall())
        written = written_midnights(snap, bare)
        snap.kept[key] = frozenset(when for flow, when in bare.items() if flow not in written)
    return snap.kept[key]


_BUCKETS = frozenset({"date_trunc", "datetrunc", "time_bucket"})


def _bucket_columns(tree, columns):
    """The places of result columns that hold the start of an hour, a day or a month a statement grouped by, under
    whatever name it passed them on: such a midnight is the bucket's, and stays as it is. A name is followed through the
    whole statement, so a time elsewhere in it under a bucket's name is taken for one. What a value is only divided,
    ordered or tested by makes it no bucket."""
    def parts(node):
        if isinstance(node, dict):
            yield node
            node = [part for key, part in node.items() if key not in ("partitions", "orders", "order_bys", "filter", "filter_expr", "when_expr")]
        if isinstance(node, list):
            for part in node:
                yield from parts(part)

    items = [item for node in parts(json.loads(tree)) if isinstance(node.get("select_list"), list) for item in node["select_list"]]
    names, before = set(), -1
    while len(names) != before:
        before = len(names)
        for item in items:
            name = item.get("alias") or (item.get("column_names") or [""])[-1]
            if name and any(str(part.get("function_name")).lower() in _BUCKETS
                            or str((part.get("column_names") or [None])[-1]).lower() in names for part in parts(item)):
                names.add(name.lower())
    return {place for place, column in enumerate(columns)
            if column.lower() in names or any(f"{function}(" in column.lower() for function in _BUCKETS)}


def _day_alone(columns, row, days, buckets=()):
    """The row with an unknown clock left out: the day alone, never 00:00:00. A row that shows its proved instant under
    `utc_time` keeps its midnights, and a bucket's start (`_bucket_columns`) stays.

    By the day, not by the record: a proved midnight on a day another record leaves open is written as that day, unless
    `utc_time` stands beside it, which speaks for every time of its row. A time the statement itself wrote as text or put in a list is not looked at."""
    if "utc_time" in columns and row[columns.index("utc_time")] is not None:
        return row
    return tuple(value.date() if isinstance(value, dt.datetime) and value in days and place not in buckets else value
                 for place, value in enumerate(row))


_FIGURES = (bool, int, float, decimal.Decimal, dt.date, dt.time, dt.timedelta)


def seen(shown, name, value):
    """A value of the result column `name` as its reader may see it, when the caller gave `shown(name, text)`:
    a text through it, also inside a list, a struct or a map (as pairs, keys too: two keys shown alike stay
    two); a number or a time as it is; anything else (bytes, a type of the engine's own) through its text."""
    if shown is None or value is None or isinstance(value, _FIGURES):
        return value
    if isinstance(value, str):
        return shown(name, value)
    if isinstance(value, (list, tuple)):
        return [seen(shown, name, item) for item in value]
    if isinstance(value, dict):
        return [[seen(shown, name, key), seen(shown, name, item)] for key, item in value.items()]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return shown(name, bytes(value).decode("utf-8", "replace"))
    return shown(name, str(value))


# The engine's errors that speak of the statement and of the tables' own names only: where it could not parse
# it, or found no such column, table or function.
_OF_THE_STATEMENT = ("Parser Error", "Binder Error", "Catalog Error")
_ERROR_CLASS = re.compile(r"[A-Za-z]+(?: [A-Za-z]+){0,3} Error")
DATA_ERROR = "引擎在读取数据时出错（如类型转换、日期格式或数值范围不符），出错的值不展示。请改写语句，例如改用 try_cast 或 try_strptime。"


def engine_words(message):
    """The engine's words about a failed statement, for a reader that is shown no text of the data. An error
    about the statement itself is passed on whole. Any other can repeat a cell (a failed cast names the value
    it could not read, quoted or not, and cut anywhere): only its class is kept, with one fixed line."""
    kind = message.split(":", 1)[0].strip()
    if kind in _OF_THE_STATEMENT:
        return message
    return (kind if _ERROR_CLASS.fullmatch(kind) else "Error") + "：" + DATA_ERROR


def _render(columns, rows, total, more, *, char_limit, cell_limit, keyed, clue, shown=None):
    header = " | ".join(_cell(name, cell_limit) for name in columns)
    truncated = any(len(name) > cell_limit for name in columns)
    tail = f"共 {'超过 ' if more else ''}{total} 行，已列 {{}} 行。" + ("只作线索，不能作为依据引用。" if clue else "")
    budget = char_limit - len(tail.format(len(rows))) - 1
    if len(header) > budget:
        return ("列过多，请减少输出列再查。\n" + tail.format(0))[:char_limit], 0, True
    lines, used = [header], len(header)
    for row in rows:
        cells = [_cell(seen(shown, name, value), cell_limit) for name, value in zip(columns, row)]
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
def checked_read(snap, sql, timeout=TIMEOUT_SECONDS, tables=TABLES, *, guard_totals=False, days_alone=False):
    """One serialized read, including any trusted grouping over the checked selection. `tables` are the only
    ones the statement may read: the case's own, or those of another locked connection built like a snapshot."""
    with snap.lock:
        check_support(snap)
        if snap.closed or snap.closing:
            raise QueryError("snapshot_closed", "这份案件数据快照已关闭，请重试。")
        try:
            checked = check.check(snap.connection, sql, tables, snap.reserved)
        except check.Rejected as refused:
            raise QueryError(refused.code, str(refused)) from None
        snap.stopped = stopped = threading.Event()
        done = threading.Event()

        def stop():
            # An interruption between two statements is lost, so it is repeated until the read has ended.
            wait = timeout
            while not done.wait(wait):
                stopped.set()
                snap.connection.interrupt()
                wait = 0.1
        timer = threading.Thread(target=stop, daemon=True, name="case-query-limit")
        timer.start()
        try:
            if "source_records" in checked.tables:
                snap.clocks()  # Stopped, it goes on from there the next time.
            if guard_totals:
                currencies, folded = snap.connection.execute(
                    """select list(distinct coalesce(currency,'') order by coalesce(currency,'')),
                       count(fact_key)>count(distinct fact_key) from ledger_rows""").fetchone()
                if refused := case_money_guard.refusal(checked.tree, currencies or (), folded):
                    raise QueryError("total", refused)
            if snap.has_ranges:
                checked = time_range_projection.project(snap.connection, checked, DESCRIPTIONS, proved_only=guard_totals,
                                                        days_alone=days_alone)
            yield checked
            check_support(snap)
        except check.Rejected as refused:
            raise QueryError(refused.code, str(refused)) from None
        except RecursionError:
            raise QueryError("too_deep", check.TOO_DEEP) from None
        except duckdb.InterruptException:
            if snap.closing:
                raise QueryError("snapshot_closed", "这份案件数据快照已关闭，请重试。") from None
            raise QueryError("timeout", f"查询超过 {timeout} 秒，已中止。请缩小范围。") from None
        except duckdb.OutOfMemoryException:
            raise QueryError("memory", "查询超出内存上限，已中止。请缩小范围。") from None
        except (duckdb.IOException, duckdb.PermissionException):
            # Their words can name a local path (a spill folder, the user's name): never passed on.
            raise QueryError("io", "查询时读写临时空间失败，已中止。请缩小范围后重试。") from None
        except duckdb.Error as error:
            # The engine's own words (a missing column, a failed cast) let the model correct the statement.
            # They can quote a cell: a reader that is shown no text gets them through `engine_words`.
            failure = QueryError("failed", f"查询未能执行：{str(error)[:400]}")
            failure.engine = str(error)[:400]
            raise failure from None
        finally:
            done.set()
            timer.join()  # It must not reach the next read.
            snap.used = time.monotonic()


def query(snap, sql, *, row_limit=ROW_LIMIT, char_limit=CHAR_LIMIT, cell_limit=CELL_LIMIT,
          timeout=TIMEOUT_SECONDS, leads_only=False, guard_totals=False, tables=TABLES, shown=None, days_alone=False):
    """Run one checked SELECT on the snapshot and return a fixed-order, bounded text result.
    With `guard_totals`, a total mixing currencies or counting a payment twice is refused. `shown(column,
    text)` turns each text value into what the reader may see of it (a background review:
    `case_database_review._seen`). With `days_alone`, for a text that goes to a person, an unknown time of day is
    left out (`bare_days`). A printed interval has no scalar payment time in either result."""
    with checked_read(snap, sql, timeout, tables, guard_totals=guard_totals, days_alone=days_alone) as checked:
        # Fixed order: the statement's own ORDER BY, else every column left to right.
        cursor = check.execute(snap.connection, checked, None if checked.ordered else "select * from (select 1) order by all")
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
        # A window extremum is an instant only when its bounds coincide.
        # Each source interval lies on one day, so its date is still certain.
        if checked.window_bounds:
            for index, row in enumerate(kept):
                cells = list(row)
                for place in checked.window_bounds:
                    lo, hi = cells[place]
                    cells[place] = lo if lo == hi else lo.date()
                kept[index] = tuple(cells)
        # Only the case's own tables hold registered records a row can name.
        known = _known_records(snap.connection, columns, kept) if tables is TABLES else None
        days = bare_days(snap, projected=True) if days_alone and any(isinstance(value, dt.datetime) for row in kept for value in row) else ()
    clue = leads_only or known is None
    written = kept
    if days:
        buckets = _bucket_columns(checked.tree, columns)
        written = [_day_alone(columns, row, days, buckets) for row in kept]
    notice = ("部分流水的时刻精度不足，只列出确定符合时段的流水。请用 case_db_summary 核对未计入的笔数和金额。"
              if checked.partial_time else "")
    text, listed, truncated = _render(columns, written, min(total, COUNT_LIMIT), more, char_limit=max(0, char_limit - len(notice)),
                                      cell_limit=cell_limit, keyed=known is not None, clue=clue, shown=shown)
    text += notice[:char_limit]
    # Each record once, in the order it first appears.
    cited = () if clue else tuple(dict.fromkeys(known[:listed]))
    return Result(text, min(total, COUNT_LIMIT), listed, more, checked.tables, digest(sql), clue, cited, truncated,
                  len(kept) == 1 and all(value in (None, 0) for value in kept[0]) and _totals_only(checked.tree),
                  tuple(columns), tuple(kept[:listed]), _own_offset(checked.tree), _own_offset(checked.tree, "limit"))


def _own_offset(tree, part="offset"):
    """The outermost OFFSET a statement wrote: 0 without one, None where it is not a plain whole number.
    With `part` "limit", its LIMIT the same way, None without one."""
    found = 0 if part == "offset" else None
    for modifier in json.loads(tree)["statements"][0]["node"].get("modifiers") or ():
        if modifier.get("type") != "LIMIT_MODIFIER" or modifier.get(part) is None:
            continue
        literal = modifier[part].get("literal") or {}
        text = literal.get("text") if literal.get("kind") == "INTEGER" else None
        if not isinstance(text, str) or not text.isdecimal():
            return None
        found = int(text)
    return found


def next_page(result, rows, key="唯一键"):
    """One line on how to ask for the rows `result` did not list, by the statement's own offset; "" when it
    listed them all. A page is cut by characters as well as by `rows`, so the next one starts after the rows
    really listed, not after a full page. `key` names what to order by (at most 12 characters)."""
    if not 0 < result.listed < result.total:
        return ""
    start = (f"OFFSET {result.offset + result.listed}" if result.offset is not None
             else f"OFFSET 在原来的数上加 {result.listed}")
    # A statement that asked for fewer rows itself keeps what is left of its own number.
    if result.limit is not None and result.limit < rows:
        rows = max(result.limit - result.listed, 1)
    return (f"\n下一页：同一条 SQL 先按{key}排序，末尾写 LIMIT {rows} {start}（原有的 LIMIT、OFFSET 换掉）。"
            "每页可能因篇幅列不满。")


# The longest `next_page` line: the room a caller keeps for it.
NEXT_PAGE_ROOM = len(next_page(Result("", 2 * COUNT_LIMIT, COUNT_LIMIT, False, (), "", True, offset=None), 50,
                               "x" * 12))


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
