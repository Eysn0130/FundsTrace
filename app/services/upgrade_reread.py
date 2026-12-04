"""Re-read registered originals after an interpretation upgrade (maintainer decision P5).

When a release changes how a registered original is read, it bumps
``REREAD_GENERATION``. After the start's interrupted-import recovery (F45), a
low-priority background worker re-reads, case by case, every retained
original whose import used an older generation: the earlier operation is
withdrawn and the original committed again under the current reading, in one
transaction with a snapshot of the case's previous revision. Rows are compared
by original-row identity (original digest, member, physical row). The previous
revision can be inspected and restored exactly by one click while the case has
not been written since. Originals and receipts are never changed. See
docs/import-lifecycle.md「升级后自动重读」.
"""
import datetime as dt
import hashlib
import json
from pathlib import Path
import shutil
import threading
import time
import uuid

from .. import analysis_snapshot, db, diagnostics
from .cases import ServiceError

# The interpretation generation. Every change to how a registered original is
# read (parser, profile or interpretation rule) bumps it by one and adds a line
# here saying what it changed; old cases are then re-read once at start.
#   0  re-reading introduced (F44); nothing to re-read yet.
REREAD_GENERATION = 0
# The readings each generation pins (tests/test_upgrade_reread.py): a change of
# reading without a new generation fails that test. Until T1's
# importer.SOURCE_READINGS lands, the reading versions the program carries.
READINGS_PINNED = {0: "a2901c92c332876a4dd6f7a2c4d91b29"}


def readings_digest():
    """A digest of every versioned reading of registered originals in this program."""
    from app import importer, pdf_import, pdf_text_import, table_archive, table_contracts, table_import
    from app import table_sign_declarations, table_time_formats, feedback_import, evidence_resolution
    from .import_posting_overlap import POSTING_IDENTITY_VERSION
    from .imports import SOURCE_CURRENCY_INTERPRETATION_VERSION
    readings = {"profiles": sorted({*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES,
                                    *feedback_import.SUPPORTED_PROFILES, *evidence_resolution.PROFILES,
                                    pdf_import.PROFILE, pdf_text_import.PROFILE, importer.PARSER_VERSION}),
                "versions": [table_time_formats.SOURCE_TIME_POLICY, SOURCE_CURRENCY_INTERPRETATION_VERSION,
                             POSTING_IDENTITY_VERSION, table_contracts.VERSION, table_sign_declarations.VERSION]}
    return hashlib.sha256(json.dumps(readings, sort_keys=True).encode()).hexdigest()[:32]

BLOCKED = "升级后这个案件又有新的导入或认定，不能一键退回"
UPDATED_AGAIN = "程序在重读之后又更新过，上一修订不能一键退回"
NOTHING_TO_REVERT = "当前没有可以退回的升级重读"
# User data that is not part of a revision: canvases keep their layout, main
# marks and identity notes stay as the user left them, receipts are history.
_KEPT = {"account_ids", "account_photos", "analysis_state", "canvases", "focus_nodes", "import_sessions",
         "main_accounts", "tracked_flows", "case_rereads"}
_SAMPLES = 100
_ROW_GROUP = 20000
REREAD_BUSY = "正在自动重读升级后的原件，请稍后再预览"
# Until case packages split large tables (F61), a re-read that would take the
# case's source records past what one package member holds waits for the user:
# about 0.3 KB per record in Parquet (measured 1,000,000 records, 296 MB), so
# twice 900,000 records exceeds the 512 MiB member limit. Removed with F61.
PACKAGE_SAFE_RECORDS = 1_800_000
_worker = None
_worker_lock = threading.Lock()


class _Unchanged(Exception):
    pass


class _Moved(Exception):
    """The case was written while its originals were being read: try again at the next start."""


def revision_root():
    return Path(db.DATA_DIR) / "revisions"


def _now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _row(case_id):
    rows = db.q_raw("select * from case_rereads where case_id=?", [case_id])
    return rows[0] if rows else None


def _set(case_id, **fields):
    current = _row(case_id) or {"case_id": case_id, "generation": 0, "declined_generation": 0, "state": "none",
                                "snapshot_dir": None, "staging_dir": None, "write_revision": None,
                                "summary_json": None, "progress_done": 0, "progress_total": 0,
                                "code_identity": None, "review_json": None}
    current.update(fields, updated_at_utc=_now())
    columns = list(current)
    db.x(f"insert or replace into case_rereads({','.join(columns)}) values ({','.join('?' for _ in columns)})",
         [current[name] for name in columns])


def _case_tables():
    rows = db.q_raw("""select c.table_name from information_schema.columns c join information_schema.tables t
        on t.table_name=c.table_name and t.table_schema=c.table_schema
        where c.column_name='case_id' and c.table_schema='main' and t.table_type='BASE TABLE' order by 1""")
    return [row["table_name"] for row in rows if row["table_name"] not in _KEPT]


def _eligible(case_id):
    """Retained originals of this case whose active import used an older reading."""
    from . import imports
    rows = db.q_raw("""select s.*,o.batch_id from import_sessions s
        join import_sources src on src.case_id=s.case_id and src.source_id=s.import_id and src.origin='upload'
        join import_source_operations o on o.case_id=s.case_id and o.source_id=s.import_id and o.active
        where s.case_id=? and s.stage='done' order by s.created_at,s.import_id""", [case_id])
    sources = []
    for row in rows:
        request = json.loads(row["request_json"] or "{}")
        if ("mode" not in request or request.get(imports.GENERATION_KEY, 0) >= REREAD_GENERATION
                or imports._table_profile(row) in imports._PDF_PROFILES or not imports._source_available(row)):
            continue
        sources.append(row)
    return sources


def _busy(case_id, own=()):
    return bool(db.q_raw("""select 1 from import_sessions where case_id=? and stage in ('parsing','importing')
        and import_id not in (select unnest(?::varchar[])) limit 1""", [case_id, list(own)]))


def _due():
    if REREAD_GENERATION <= 0:
        return []
    with db._lock:
        cases = [row["id"] for row in db.q_raw("""select c.id from cases c left join case_rereads r on r.case_id=c.id
            where coalesce(r.generation,0)<? and coalesce(r.declined_generation,0)<? order by c.id""",
            [REREAD_GENERATION, REREAD_GENERATION])]
        return [case_id for case_id in cases if _eligible(case_id)]


# Complete persisted facts of a flow, and the facts a same-pair verdict rests on.
_FACT_COLUMNS = ("trade_no", "trade_time", "payer_name", "payer_account", "payer_bank", "payee_name", "payee_account",
                 "payee_bank", "amount", "balance", "currency", "summary", "channel", "trade_time_utc",
                 "trade_time_original", "trade_time_offset", "self_account", "self_name")
_PAIR_COLUMNS = ("amount", "currency", "payer_account", "payee_account", "trade_time", "trade_time_utc", "balance")
# Original-row identity: original digest, member, member digest, physical row.
_KEY = ("original", "member_path", "member", "source_row")
_K = ",".join(_KEY)
_TEMP = ("reread_before", "reread_after", "reread_bflows", "reread_aflows", "reread_unmatched", "reread_pairs",
         "reread_tracked")


def _capture(name, case_id, source_ids):
    """Every record of these sources with the complete facts of its flow, in the engine (never in Python)."""
    fact = ",".join(f"f.{column}" for column in _FACT_COLUMNS)
    pair = ",".join(f"f.{column}" for column in _PAIR_COLUMNS)
    db.x(f"""create temp table {name} as
        select s.sha256 original, r.member_path, m.sha256 member, r.source_row, r.source_id, r.record_no, s.filename,
               s.parser_version, hash(r.disposition, r.reason_code, r.details_json) record_digest,
               f.id flow_id, e.id is not null counted,
               case when f.id is not null then hash({fact}) end fact_digest,
               case when f.id is not null then hash({pair}) end pair_digest,
               cast(f.amount as varchar) amount, f.currency, f.payer_account, f.payee_account,
               cast(f.trade_time as varchar) trade_time, cast(f.balance as varchar) balance
        from import_records r
        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        left join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
          and fs.disposition in ('imported','duplicate')
        left join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        left join effective_flows e on e.case_id=f.case_id and e.id=f.id
        where r.case_id=? and r.source_id in (select unnest(?::varchar[]))""", [case_id, list(source_ids)])


def _drop_temp():
    for name in _TEMP:
        db.con().execute(f"drop table if exists {name}")


def _fact_of(row):
    return None if row is None else {"amount": row["amount"], "currency": row["currency"],
                                     "payer_account": row["payer_account"], "payee_account": row["payee_account"],
                                     "trade_time": row["trade_time"], "balance": row["balance"]}


def _diff():
    """What the re-read changed, by original-row identity, with the flow each row now uses.

    A row's facts are the complete persisted ones: every business column of its
    flow, and the disposition, reason and details of its record. An original
    registered more than once counts each of its flows once (multiset by
    distinct flow); money is summed over distinct flows. Kinds: added (counted
    now, not before), removed, changed (counted in both, facts differ) and other
    (the counted facts agree, another persisted fact differs).
    """
    from decimal import Decimal
    for side, source in (("b", "reread_before"), ("a", "reread_after")):
        db.x(f"""create temp table reread_{side}flows as
            select {_K}, flow_id, bool_or(counted) counted, any_value(fact_digest) fact_digest,
                   any_value(pair_digest) pair_digest, any_value(amount) amount, any_value(currency) currency,
                   any_value(payer_account) payer_account, any_value(payee_account) payee_account,
                   any_value(trade_time) trade_time, any_value(balance) balance,
                   min(struct_pack(s := source_id, r := record_no)) record, any_value(filename) filename
            from {source} where flow_id is not null group by {_K}, flow_id""")
    changed_keys = f"""(
        with fb as (select {_K}, list(struct_pack(c := counted, d := fact_digest) order by counted, fact_digest) items
                    from reread_bflows group by {_K}),
             fa as (select {_K}, list(struct_pack(c := counted, d := fact_digest) order by counted, fact_digest) items
                    from reread_aflows group by {_K}),
             rb as (select {_K}, list(distinct record_digest order by record_digest) items from reread_before group by {_K}),
             ra as (select {_K}, list(distinct record_digest order by record_digest) items from reread_after group by {_K}),
             keys as (select {_K} from reread_before union select {_K} from reread_after)
        select keys.* from keys
        left join fb using ({_K}) left join fa using ({_K}) left join rb using ({_K}) left join ra using ({_K})
        where fb.items is distinct from fa.items or rb.items is distinct from ra.items)"""
    # Counted flows no counted flow of equal facts answers, ranked within their row.
    db.x(f"""create temp table reread_unmatched as
        with b as (select *, row_number() over (partition by {_K}, fact_digest order by flow_id) n from reread_bflows where counted),
             a as (select *, row_number() over (partition by {_K}, fact_digest order by flow_id) n from reread_aflows where counted),
             ub as (select b.* from b anti join a using ({_K}, fact_digest, n)),
             ua as (select a.* from a anti join b using ({_K}, fact_digest, n)),
             both_sides as (select 'b' side, * from ub union all select 'a' side, * from ua),
             ranked as (select *, row_number() over (partition by {_K}, side order by fact_digest, flow_id) rank from both_sides),
             sizes as (select {_K}, count(*) filter (where side='b') ub, count(*) filter (where side='a') ua
                       from both_sides group by {_K})
        select ranked.*, case when rank <= least(ub, ua) then 'changed' when side='a' then 'added' else 'removed' end kind
        from ranked join sizes using ({_K})""")
    counts = {row["kind"]: row["n"] for row in db.q_raw(
        "select kind, count(*) filter (where side='a' or kind='removed') n from reread_unmatched group by kind")}
    counts = {"added": counts.get("added", 0), "removed": counts.get("removed", 0), "changed": counts.get("changed", 0)}
    counts["other"] = db.q_raw(f"""select count(*) n from {changed_keys} k
        where not exists (select 1 from reread_unmatched u where {' and '.join(f'u.{c} is not distinct from k.{c}' for c in _KEY)})""")[0]["n"]
    by_currency = {}
    for row in db.q_raw("""select coalesce(currency,'') currency, kind, count(distinct flow_id) n,
            cast(sum(cast(amount as decimal(38,2))) as varchar) total
        from (select distinct flow_id, currency, amount, kind from reread_unmatched
              where (kind='added' and side='a') or (kind='removed' and side='b') or (kind='changed' and side='a'))
        group by all order by all"""):
        entry = by_currency.setdefault(row["currency"], {"currency": row["currency"], "added": 0, "removed": 0, "changed": 0,
                                                         "added_amount": Decimal("0.00"), "removed_amount": Decimal("0.00")})
        entry[row["kind"]] += row["n"]
        if row["kind"] in ("added", "removed"):
            entry[f"{row['kind']}_amount"] += Decimal(row["total"])
    samples = []
    for key in db.q_raw(f"select * from {changed_keys} k order by {_K} limit {_SAMPLES}"):
        match = " and ".join(f"{column} is not distinct from ?" for column in _KEY)
        values = [key[column] for column in _KEY]
        rows = db.q_raw(f"select * from reread_unmatched where {match} order by side, rank", values)
        name = db.q_raw(f"select filename from reread_after where {match} union all select filename from reread_before where {match} limit 1",
                        [*values, *values])
        identity = {"filename": name[0]["filename"] if name else "", "member_path": key["member_path"],
                    "original": key["original"][:12], "source_row": key["source_row"]}
        befores = [row for row in rows if row["side"] == "b"]
        afters = [row for row in rows if row["side"] == "a"]
        if not rows:
            samples.append({**identity, "change": "other", "before": None, "after": None})
        for index in range(max(len(befores), len(afters))):
            previous = befores[index] if index < len(befores) else None
            current = afters[index] if index < len(afters) else None
            samples.append({**identity, "change": (current or previous)["kind"], "before": _fact_of(previous),
                            "after": _fact_of(current)})
    currencies = [{**entry, "added_amount": format(entry["added_amount"], ".2f"),
                   "removed_amount": format(entry["removed_amount"], ".2f")} for _, entry in sorted(by_currency.items())]
    return {**counts, "total": sum(counts.values()), "by_currency": currencies, "rows": samples[:_SAMPLES]}


def _pair_flows():
    """The flow each original row now uses, for every flow (counted or not): equal facts first, then in order.

    ``same_pair`` keeps a same-pair verdict: its facts (amount, currency, both
    accounts, time and balance) are unchanged.
    """
    db.x(f"""create temp table reread_pairs as
        with b as (select *, row_number() over (partition by {_K}, fact_digest order by flow_id) n from reread_bflows),
             a as (select *, row_number() over (partition by {_K}, fact_digest order by flow_id) n from reread_aflows),
             exact as (select b.flow_id old_id, a.flow_id new_id, b.pair_digest = a.pair_digest same_pair,
                              b.record old_record, a.record new_record
                       from b join a using ({_K}, fact_digest, n)),
             rb as (select *, row_number() over (partition by {_K} order by fact_digest, flow_id) k
                    from b where flow_id not in (select old_id from exact)),
             ra as (select *, row_number() over (partition by {_K} order by fact_digest, flow_id) k
                    from a where flow_id not in (select new_id from exact)),
             rest as (select rb.flow_id old_id, ra.flow_id new_id, rb.pair_digest = ra.pair_digest same_pair,
                             rb.record old_record, ra.record new_record
                      from rb join ra using ({_K}, k))
        select * from exact union all select * from rest""")


def _quoted(path):
    return "'" + str(path).replace("'", "''") + "'"


def _snapshot(case_id, directory):
    """The case's revision tables as Parquet files, with a manifest of their digests."""
    directory.mkdir(parents=True, exist_ok=False)
    manifest = {"case_id": case_id, "tables": {}}
    for table in [*_case_tables(), "tracked_flows"]:
        path = directory / f"{table}.parquet"
        # Bounded row groups: within the re-read's transaction a million source
        # records in one group exceed the engine's 1 GiB budget (measured).
        db.con().execute(f'copy (select * from "{table}" where case_id={int(case_id)}) to {_quoted(path)} '
                         f'(format parquet, row_group_size {_ROW_GROUP})')
        manifest["tables"][table] = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    (directory / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    return manifest


def _remap_canvases(case_id, pairs):
    """Canvas snapshot edges name flows: those of re-read rows follow them (``pairs``: old -> new)."""
    canvases = db.q_raw("select id,snapshot from canvases where case_id=? and snapshot is not null", [case_id])
    named = set()
    values = {}
    for canvas in canvases:
        try:
            value = json.loads(canvas["snapshot"])
        except ValueError:
            continue
        values[canvas["id"]] = value
        for edge in value.get("edges", ()) if isinstance(value, dict) else ():
            data = edge.get("data") if isinstance(edge, dict) else None
            if isinstance(data, dict) and isinstance(data.get("ids"), list):
                named.update(int(item) for item in data["ids"] if str(item).isdigit())
    if not named:
        return
    mapping = pairs(sorted(named))
    for canvas_id, value in values.items():
        changed = False
        for edge in value.get("edges", ()) if isinstance(value, dict) else ():
            data = edge.get("data") if isinstance(edge, dict) else None
            if isinstance(data, dict) and isinstance(data.get("ids"), list):
                ids = [type(item)(mapping[int(item)]) if str(item).isdigit() and int(item) in mapping else item
                       for item in data["ids"]]
                changed |= ids != data["ids"]
                data["ids"] = ids
        if changed:
            db.x("update canvases set snapshot=? where id=? and case_id=?",
                 [json.dumps(value, ensure_ascii=False), canvas_id, case_id])


def _tracked_digest(case_id):
    row = db.q_raw("""select count(*) n, cast(coalesce(sum(hash(flow_id, canvas_id)), 0) as varchar) h
        from tracked_flows where case_id=?""", [case_id])[0]
    return f"{row['n']}:{row['h']}"


def _carry_over(case_id):
    """Keep what the user did on the flow each original row now uses (set-based, in the engine).

    Canvas references follow the row, counted or not, also when its fact
    changed, but never onto a canvas deleted since. A same-pair verdict follows
    only unchanged pair facts (amount, currency, accounts, time and balance):
    otherwise it goes back to the user. Same-side verdicts and main marks are
    kept by original row and account.
    """
    db.x("""insert or ignore into tracked_flows(case_id,flow_id,canvas_id,tracked_at)
            select ?, coalesce(p.new_id, t.flow_id), t.canvas_id, t.tracked_at
            from reread_tracked t left join reread_pairs p on p.old_id=t.flow_id
            where exists (select 1 from flows f where f.case_id=? and f.id=coalesce(p.new_id, t.flow_id))
              and (t.canvas_id=0 or exists (select 1 from canvases c where c.case_id=? and c.id=t.canvas_id))""",
         [case_id, case_id, case_id])
    if db.q_raw("select 1 from mirror_decision_members where case_id=? limit 1", [case_id]):
        db.x("""update mirror_decision_members d set flow_id=p.new_id, source_id=p.new_record.s, source_row=p.new_record.r,
                  parser_version=i.parser_version
                from reread_pairs p join import_sources i on i.case_id=? and i.source_id=p.new_record.s
                where p.same_pair and d.case_id=? and d.flow_id=p.old_id
                  and d.source_id in (select distinct source_id from reread_before)""", [case_id, case_id])
    if db.q_raw("select 1 from same_side_decision_members where case_id=? limit 1", [case_id]):
        db.x("""update same_side_decision_members d set flow_id=p.new_id from reread_pairs p
                where d.case_id=? and d.flow_id=p.old_id and p.old_id<>p.new_id""", [case_id])
    _remap_canvases(case_id, lambda ids: {row["old_id"]: row["new_id"] for row in db.q_raw(
        "select old_id,new_id from reread_pairs where old_id<>new_id and old_id in (select unnest(?::bigint[]))", [ids])})


def _prepare(case_id, old, replacing):
    """A new session reading this original as a new upload would, committed but not yet written."""
    from . import imports
    from ..api.models import CommitRequest
    # As for an import redone after an update (F45): the original is previewed as
    # a fresh upload of it would be, and committed only when that upload would
    # commit on its own and maps it as its import did.
    frozen = json.loads(old["request_json"] or "{}")
    if not imports._fresh_upload_reproduces(old, frozen):
        raise ServiceError(409, "reread_needs_review", "新版本读法需要人工核对这份原件的映射")
    surface = old["surface"]
    # Marked when inserted: a stop before its commit leaves no upload of the user's (F45).
    with imports._source(old, snapshot=True) as stream, imports._redo_preview(REREAD_BUSY):
        # Read as a fresh upload into the case without the registration it replaces (from
        # the re-read's own list, never a scan); overlap with every other source counts.
        # Another source re-read in the same pass is met as registered now; the
        # write binds each new reading again after all earlier ones are withdrawn.
        preview = imports._upload_sync(threading.Event(), case_id, stream, old["filename"], surface,
                                       redo_probe_of=old["import_id"], replacing=replacing)
    new_id = preview["import_id"]
    try:
        imports.share_original(old, new_id)
        if (preview.get("automatic") is not True or preview.get("mode") != frozen.get("mode")
                or preview.get("mapping") != frozen.get("mapping")):
            raise ServiceError(409, "reread_needs_review", "新版本读法需要人工核对这份原件的映射")
        evidence = preview.get("ready_evidence") or preview.get("layout_review") or {}
        revision = evidence.get("revision") if surface == "v1" else None
        # The user's own-account choice is read again; main marks are kept as they are.
        body = CommitRequest(mode=preview["mode"], mapping=preview["mapping"], mark_accounts=[],
                             self_accounts=frozen.get("self_accounts") or [],
                             **({"ready_revision": revision} if revision else {}),
                             **({"reference_policy": frozen["reference_policy"]} if frozen.get("reference_policy") else {}))
        with db.transaction():
            # No longer a probe once committed as the re-read's own session, in one step.
            stored = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                         [new_id])[0]["request_json"] or "{}")
            stored.pop(imports._REDO_PROBE_OF, None)
            db.x("update import_sessions set request_json=? where import_id=?",
                 [imports._json(stored) if stored else None, new_id])
            imports._commit(case_id, new_id, body, surface, start=False,
                            extra={imports.UPGRADE_REREAD_KEY: old["import_id"]})
        with db._lock:
            session = db.q_raw("select * from import_sessions where import_id=?", [new_id])[0]
        # Parsed here, outside the write lock; the plan is staged on disk until the write.
        return new_id, imports._parse_committed(session, json.loads(session["request_json"])), _held(preview)
    except BaseException:
        with db.transaction():
            _retire(new_id)
        imports.purge_deleted_case_uploads()
        raise


def _held(result):
    """The rows a preview left for review, by reason: the write must find no more."""
    summary = result.get("table_summary") or {}
    counts = dict(summary.get("reason_counts") or {})
    counts.pop("transaction_valid", None)
    return {"unresolved": summary.get("unresolved", result.get("stats", {}).get("skipped", 0)), "reasons": counts}


def _queue_folder(path):
    """Inside a transaction: a revision folder no longer needed, deleted after the commit."""
    if path:
        db.x("insert or ignore into reread_folder_gc(path,registered_at) values (?,?)", [str(path), _now()])


def _drain_folders():
    """Delete the queued revision folders, then their queue rows; by registration only."""
    root = revision_root().resolve()
    for row in db.q_raw("select path from reread_folder_gc"):
        path = Path(row["path"])
        try:
            inside = path.resolve().is_relative_to(root)
        except OSError:
            inside = False
        if inside:
            shutil.rmtree(path, ignore_errors=True)
            try:
                path.parent.rmdir()
            except OSError:
                pass  # another revision of the case is still there
        if not inside or not path.exists():
            with db.transaction():
                db.x("delete from reread_folder_gc where path=?", [row["path"]])


def _retire(import_id):
    """Inside a transaction: drop a re-read session that never completed. Its copy of the
    original is deleted by registration after commit (imports.purge_deleted_case_uploads)."""
    from . import imports
    imports.import_preview_cache.discard(import_id)
    rows = db.q_raw("select suffix,sha256 from import_sessions where import_id=? and result_json is null and stage<>'done'",
                    [import_id])
    if rows:
        db.x("insert or ignore into import_file_gc(import_id,suffix,sha256,delete_after) values (?,?,?,?)",
             [import_id, rows[0]["suffix"], rows[0]["sha256"], _now()])
        db.x("delete from import_sessions where import_id=?", [import_id])


class _NeedsReview(Exception):
    """The write found rows to hold that its preview did not: nothing is written."""


def _record_count(case_id):
    return db.q_raw("select count(*) n from import_records where case_id=?", [case_id])[0]["n"]


def reread_case(case_id):
    """Re-read one case; returns ``current``, ``unchanged``, ``waiting``, ``review``, ``deferred`` or ``failed``."""
    from . import imports
    with db._lock:
        row = _row(case_id) or {}
        if _busy(case_id):
            _set(case_id, state="waiting")
            return "waiting"
        if not row.get("forced") and 2 * _record_count(case_id) > PACKAGE_SAFE_RECORDS:
            _set(case_id, state="deferred")
            return "deferred"
        sources = _eligible(case_id)
        previous = row
        with db.transaction():
            _set(case_id, state="running", progress_done=0, progress_total=len(sources),
                 attempts=(row.get("attempts") or 0) + 1)
    prepared, skipped, staging = [], [], None
    try:
        for done, old in enumerate(sources, 1):
            try:
                prepared.append((old, *_prepare(case_id, old, frozenset({old["import_id"]}))))
            except ServiceError as error:
                skipped.append(_review_item(old, error.code))
            with db.transaction():
                _set(case_id, progress_done=done)
            time.sleep(0)  # yield to request threads between originals
        if not prepared:
            raise _Unchanged()
        staging = revision_root() / str(case_id) / uuid.uuid4().hex
        with db.transaction():
            _set(case_id, staging_dir=str(staging))
        with db.import_transaction():
            old_ids = [old["import_id"] for old, *_ in prepared]
            new_ids = [new_id for _, new_id, *_ in prepared]
            still = db.q_raw("""select count(*) n from import_source_operations where case_id=? and active
                and source_id in (select unnest(?::varchar[]))""", [case_id, old_ids])[0]["n"]
            if _busy(case_id, new_ids) or still != len(old_ids):
                raise _Moved()
            try:
                _capture("reread_before", case_id, old_ids)
                db.x("create temp table reread_tracked as select flow_id,canvas_id,tracked_at from tracked_flows where case_id=?",
                     [case_id])
                _snapshot(case_id, staging)
                for old, *_ in prepared:
                    imports._withdraw_batch(case_id, old["batch_id"])
                held = []
                for old, new_id, parsed, expected in prepared:
                    imports._run(new_id, parsed)
                    stage = db.q_raw("select stage,error_code,result_json from import_sessions where import_id=?", [new_id])[0]
                    if stage["stage"] != "done":
                        raise RuntimeError(f"re-read import ended {stage['stage']} {stage['error_code']}")
                    written = _held(json.loads(stage["result_json"] or "{}"))
                    if written["unresolved"] > expected["unresolved"]:
                        held.append(_review_item(old, "reread_held_at_write",
                                                 written["unresolved"] - expected["unresolved"]))
                if held:
                    raise _NeedsReview(held)
                _capture("reread_after", case_id, new_ids)
                summary = _diff()
                if summary["total"] == 0:
                    raise _Unchanged()
                _pair_flows()
                _carry_over(case_id)
                db.con().execute(f"""copy (select new_id, old_id from reread_pairs where old_id<>new_id)
                    to {_quoted(staging / 'mapping.parquet')} (format parquet, row_group_size {_ROW_GROUP})""")
                lost = db.q_raw("""select count(distinct m.flow_id) n from mirror_decision_members m
                    where m.case_id=? and m.flow_id in (select flow_id from reread_bflows)
                      and not exists (select 1 from flows f where f.case_id=m.case_id and f.id=m.flow_id)""", [case_id])[0]["n"]
            finally:
                _drop_temp()
            summary.update(verdicts_to_confirm=lost, skipped_sources=skipped, generation=REREAD_GENERATION,
                           sessions=new_ids, completed_at_utc=_now().isoformat(timespec="seconds") + "Z")
            analysis_snapshot.invalidate(case_id)
            if previous.get("snapshot_dir"):
                _queue_folder(previous["snapshot_dir"])
            _set(case_id, generation=REREAD_GENERATION, state="current", snapshot_dir=str(staging), staging_dir=None,
                 summary_json=json.dumps(summary, ensure_ascii=False), write_revision=analysis_snapshot.revision(case_id),
                 progress_done=len(sources), code_identity=imports.code_identity(), attempts=0, forced=False,
                 tracked_digest=_tracked_digest(case_id), review_json=json.dumps(skipped, ensure_ascii=False))
        _drain_folders()
        return "current"
    except _Unchanged:
        _discard(prepared, staging)
        with db.transaction():
            # Nothing persisted changes: the generation is recorded, any earlier revision stays as it was.
            _set(case_id, generation=REREAD_GENERATION, staging_dir=None, attempts=0, forced=False,
                 state=previous.get("state") if previous.get("state") in ("current", "reverted") else "none",
                 progress_done=len(sources), review_json=json.dumps(skipped, ensure_ascii=False))
        return "unchanged"
    except _NeedsReview as reasons:
        _discard(prepared, staging)
        with db.transaction():
            # Not one source of the case is written: the user reviews before any new reading applies.
            _set(case_id, generation=REREAD_GENERATION, staging_dir=None, state="review", attempts=0, forced=False,
                 review_json=json.dumps([*skipped, *reasons.args[0]], ensure_ascii=False))
        return "review"
    except _Moved:
        _discard(prepared, staging)
        with db.transaction():
            _set(case_id, staging_dir=None, state="waiting", attempts=0)
        return "waiting"
    except Exception as error:
        diagnostics.record("import_failed", error=error, code="upgrade_reread_failed")
        _discard(prepared, staging)
        with db.transaction():
            _set(case_id, generation=REREAD_GENERATION, staging_dir=None, state="failed", attempts=0, forced=False,
                 summary_json=json.dumps({"error": type(error).__name__}, ensure_ascii=False))
        return "failed"


def _review_item(old, reason, rows=None):
    return {"source_id": old["import_id"], "filename": old["filename"], "reason": reason,
            **({"rows": rows} if rows is not None else {})}


def _discard(prepared, staging):
    from . import imports
    with db.transaction():
        for _, new_id, *_ in prepared:
            _retire(new_id)
        if staging:
            _queue_folder(staging)
    imports.purge_deleted_case_uploads()
    for _, _, parsed, _ in prepared:
        imports._close_staging(parsed)
    _drain_folders()


def cleanup():
    """At start: remove what a stopped re-read left, by registration only.

    A re-read stopped once is tried again at this start; one stopped again is
    failed, shown to the user, and waits for "重新尝试".
    """
    from . import imports
    with db.transaction():
        for row in db.q_raw("select case_id,staging_dir,state,attempts from case_rereads where staging_dir is not null or state='running'"):
            _queue_folder(row["staging_dir"])
            if row["state"] != "running":
                _set(row["case_id"], staging_dir=None)
            elif (row["attempts"] or 0) >= 2:
                _set(row["case_id"], staging_dir=None, state="failed", attempts=0, generation=REREAD_GENERATION,
                     summary_json=json.dumps({"error": "interrupted"}, ensure_ascii=False))
            else:
                _set(row["case_id"], staging_dir=None, state="pending")
        for session in db.q_raw("select import_id,request_json from import_sessions where stage<>'done'"):
            if json.loads(session["request_json"] or "{}").get(imports.UPGRADE_REREAD_KEY):
                _retire(session["import_id"])
    imports.purge_deleted_case_uploads()
    _drain_folders()


def _mark_due():
    """Before the first screen: the cases this start will re-read show as pending at once."""
    with db.transaction():
        for case_id in _due():
            if (_row(case_id) or {}).get("state") not in ("running", "failed"):
                _set(case_id, state="pending", progress_done=0, progress_total=len(_eligible(case_id)))


def _drain():
    """Re-read every due case, one at a time, until none is due (also cases queued by "apply")."""
    counts = {"reread": 0, "skipped": 0}
    seen = set()
    while due := [case_id for case_id in _due() if case_id not in seen]:
        for case_id in due:
            seen.add(case_id)
            outcome = reread_case(case_id)
            counts["reread" if outcome in ("current", "unchanged") else "skipped"] += 1
    return counts


def run_pending():
    """Re-read every due case once; never more than one case at a time."""
    if REREAD_GENERATION <= 0:
        return {"reread": 0, "skipped": 0}
    from . import imports
    imports.wait_resumed()  # interrupted imports are redone first (F45)
    imports._await_first_screen()  # and the workbench's first screen is answered first
    cleanup()
    return _drain()


def _start(target, *args):
    global _worker
    with _worker_lock:
        if _worker is not None and _worker.is_alive():
            return False
        _worker = threading.Thread(target=target, args=args, daemon=True, name="upgrade-reread")
        _worker.start()
        return True


def start_background():
    """Called after startup recovery: removes what a stopped re-read left, marks the due
    cases pending (before the first screen), then returns at once."""
    cleanup()
    if REREAD_GENERATION <= 0:
        return False
    _mark_due()
    return _start(run_pending)


def wait_idle(timeout=600):
    worker = _worker
    if worker is not None:
        worker.join(timeout)


def _require_case(case_id):
    if not db.q_raw("select 1 from cases where id=?", [case_id]):
        raise ServiceError(404, "case_not_found", "案件不存在")


def status(case_id):
    """Read from a committed snapshot: never waits for a re-read's write."""
    with db.read_snapshot():
        _require_case(case_id)
        row = _row(case_id) or {}
        state = row.get("state", "none")
        summary = json.loads(row["summary_json"]) if row.get("summary_json") and state in ("current", "reverted") else None
        if summary:
            summary.pop("sessions", None)
        blocked = _blocked(case_id, row) if state == "current" else None
        return {"case_id": str(case_id), "generation": REREAD_GENERATION, "state": state,
                "progress": {"done": row.get("progress_done", 0), "total": row.get("progress_total", 0)}
                if state in ("running", "pending") else None,
                "summary": summary, "message": _message(summary) if summary else _state_message(state),
                "revert_available": state == "current" and blocked is None, "revert_blocked": blocked,
                "needs_review": _still_to_review(case_id, row)}


def _still_to_review(case_id, row):
    """The originals left for review whose registration is still the one the re-read left."""
    items = json.loads(row["review_json"]) if row.get("review_json") else []
    if not items:
        return []
    active = {item["source_id"] for item in db.q_raw("""select source_id from import_source_operations
        where case_id=? and active and source_id in (select unnest(?::varchar[]))""", [case_id, [item["source_id"] for item in items]])}
    return [item for item in items if item["source_id"] in active]


def review_preview_sync(cancelled, case_id, source_id):
    """A preview of an original left for review, read as a fresh upload into the case without
    its old registration; confirming it replaces that registration in the same write."""
    from . import imports
    with db._lock:
        _require_case(case_id)
        listed = {item["source_id"] for item in _still_to_review(case_id, _row(case_id) or {})}
        rows = db.q_raw("""select s.* from import_sessions s join import_source_operations o
            on o.case_id=s.case_id and o.source_id=s.import_id and o.active where s.case_id=? and s.import_id=?""",
                        [case_id, source_id])
    if source_id not in listed or not rows:
        raise ServiceError(404, "reread_review_not_found", "这份原件不在需要核对的列表中")
    old = rows[0]
    with imports._source(old, snapshot=True) as stream:
        return imports._upload_sync(cancelled, str(case_id), stream, old["filename"], old["surface"],
                                    replacing=frozenset({source_id}), review_of=source_id)


DEFERRED = "案件较大，待案件包分片功能上线后再重读"
_STATES = {
    "deferred": DEFERRED,
    "review": "写入时出现了预览时没有的待核行，本案没有写入任何新读法，请核对下列原件",
    "waiting": "本案有导入进行中，下次启动时再按新版本重读",
    "failed": "按新版本重读没有完成，案件保持原样",
}


def _state_message(state):
    return _STATES.get(state)


def _blocked(case_id, row):
    """Why the previous revision cannot be restored as it was, or None."""
    from . import imports
    # A snapshot is restored only under the program that wrote it: a later
    # update may have migrated or re-derived what the snapshot holds.
    if row.get("code_identity") != imports.code_identity():
        return UPDATED_AGAIN
    if (analysis_snapshot.revision(case_id) != row.get("write_revision")
            or _tracked_digest(case_id) != row.get("tracked_digest")):
        return BLOCKED
    return None


def _message(summary):
    text = (f"本次升级改了 {summary['total']} 笔：新增 {summary['added']}，移除 {summary['removed']}，"
            f"内容变化 {summary['changed']}")
    if summary.get("other"):
        text += f"，其他原行变化 {summary['other']}"
    if summary.get("verdicts_to_confirm"):
        text += f"；其中 {summary['verdicts_to_confirm']} 笔原有认定需重新确认"
    return text + "。"


def revert(case_id):
    """Restore the previous revision exactly, atomically, while the case has not been written since."""
    from . import imports
    with db.import_transaction():
        _require_case(case_id)
        row = _row(case_id)
        if not row or row["state"] != "current" or not row["snapshot_dir"]:
            raise ServiceError(409, "reread_revert_unavailable", NOTHING_TO_REVERT)
        if reason := _blocked(case_id, row):
            raise ServiceError(409, "reread_revert_blocked", reason)
        directory = Path(row["snapshot_dir"])
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        if manifest["case_id"] != case_id:
            raise ServiceError(409, "reread_revert_unavailable", NOTHING_TO_REVERT)
        for table, entry in manifest["tables"].items():
            if _file_digest(directory / f"{table}.parquet") != entry["sha256"]:
                raise ServiceError(409, "reread_revert_unavailable", "上一修订的快照已损坏，不能退回")
        mapping = _quoted(directory / "mapping.parquet")
        db.x("create temp table reread_tracked as select flow_id,canvas_id,tracked_at from tracked_flows where case_id=?",
             [case_id])
        try:
            for table in manifest["tables"]:
                if table == "tracked_flows":
                    continue
                db.x(f'delete from "{table}" where case_id=?', [case_id])
                db.con().execute(f'insert into "{table}" by name select * from read_parquet({_quoted(directory / (table + ".parquet"))})')
            # Canvas references: the snapshot's, and those added since on the restored flows;
            # never onto a canvas deleted since. The layout itself stays.
            db.x("delete from tracked_flows where case_id=?", [case_id])
            db.x(f"""insert or ignore into tracked_flows(case_id,flow_id,canvas_id,tracked_at)
                select ?, t.flow_id, t.canvas_id, t.tracked_at from read_parquet({_quoted(directory / 'tracked_flows.parquet')}) t
                where exists (select 1 from flows f where f.case_id=? and f.id=t.flow_id)
                  and (t.canvas_id=0 or exists (select 1 from canvases c where c.case_id=? and c.id=t.canvas_id))""",
                 [case_id, case_id, case_id])
            db.x(f"""insert or ignore into tracked_flows(case_id,flow_id,canvas_id,tracked_at)
                select ?, coalesce(m.old_id, t.flow_id), t.canvas_id, t.tracked_at
                from reread_tracked t left join read_parquet({mapping}) m on m.new_id=t.flow_id
                where exists (select 1 from flows f where f.case_id=? and f.id=coalesce(m.old_id, t.flow_id))
                  and (t.canvas_id=0 or exists (select 1 from canvases c where c.case_id=? and c.id=t.canvas_id))""",
                 [case_id, case_id, case_id])
            _remap_canvases(case_id, lambda ids: {row["new_id"]: row["old_id"] for row in db.q_raw(
                f"select new_id,old_id from read_parquet({mapping}) where new_id in (select unnest(?::bigint[]))", [ids])})
        finally:
            db.con().execute("drop table if exists reread_tracked")
        summary = json.loads(row["summary_json"])
        for session in db.q_raw("select import_id,request_json from import_sessions where case_id=? and import_id in "
                                "(select unnest(?::varchar[]))", [case_id, summary.get("sessions", [])]):
            request = {**json.loads(session["request_json"]), imports.UPGRADE_REVERTED_KEY: True}
            db.x("update import_sessions set request_json=? where import_id=?", [imports._json(request), session["import_id"]])
        analysis_snapshot.invalidate(case_id)
        _queue_folder(row["snapshot_dir"])
        _set(case_id, state="reverted", declined_generation=row["generation"], snapshot_dir=None)
    _drain_folders()
    return status(case_id)


def _file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def apply(case_id):
    """Re-read on the user's request: after a revert, a failure, a review or a large-case wait.

    Queued when the worker is busy: the status says so instead of claiming it started.
    """
    with db.transaction():
        _require_case(case_id)
        row = _row(case_id) or {}
        if row.get("state") not in ("reverted", "pending", "failed", "review", "deferred", "waiting"):
            raise ServiceError(409, "reread_apply_unavailable", "当前没有可以重新应用的升级重读")
        if _busy(case_id):
            raise ServiceError(409, "import_in_progress", "请在当前案件的导入结算后再按新版本重读。")
        _set(case_id, declined_generation=0, generation=0, state="pending", attempts=0, forced=True,
             progress_done=0, progress_total=len(_eligible(case_id)))
    started = _start(_drain)
    result = status(case_id)
    result["queued"] = not started
    return result


def forget_case(case_id):
    """Inside a case deletion: drop its registration and queue its revision folders (deleted after commit)."""
    row = _row(case_id) or {}
    db.x("delete from case_rereads where case_id=?", [case_id])
    for path in (row.get("snapshot_dir"), row.get("staging_dir")):
        _queue_folder(path)
    return []


def remove_folders(paths):
    """After a case deletion commits: delete what it queued."""
    _drain_folders()
