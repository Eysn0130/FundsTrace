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

BLOCKED = "升级后这个案件又有新的导入或认定，不能一键退回"
UPDATED_AGAIN = "程序在重读之后又更新过，上一修订不能一键退回"
NOTHING_TO_REVERT = "当前没有可以退回的升级重读"
# User data that is not part of a revision: canvases keep their layout, main
# marks and identity notes stay as the user left them, receipts are history.
_KEPT = {"account_ids", "account_photos", "analysis_state", "canvases", "focus_nodes", "import_sessions",
         "main_accounts", "tracked_flows", "case_rereads"}
_SAMPLES = 100
_ROW_GROUP = 20000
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


def _facts(case_id, source_ids):
    """Counted facts by original-row identity: (original, member, member digest, physical row)."""
    if not source_ids:
        return {}
    rows = db.q_raw("""select s.source_id,s.sha256 original,s.parser_version,r.member_path,m.sha256 member,r.source_row,
            r.record_no,f.id flow_id,cast(f.amount as varchar) amount,f.currency,f.payer_account,f.payee_account
        from import_records r
        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        left join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
          and fs.disposition in ('imported','duplicate')
        left join effective_flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        where r.case_id=? and r.source_id in (select unnest(?::varchar[]))
        order by s.sha256,r.member_path,r.source_row,r.record_no""", [case_id, list(source_ids)])
    found = {}
    for row in rows:
        key = row["original"], row["member_path"], row["member"], row["source_row"]
        found.setdefault(key, []).append(row)
    return found


def _fact(row):
    return None if row["flow_id"] is None else {
        "amount": row["amount"], "currency": row["currency"],
        "payer_account": row["payer_account"], "payee_account": row["payee_account"]}


def _compare(before, after):
    """N by original-row identity; the flow each unchanged counted fact now uses, and
    the flow each changed one now uses (its original row still counted)."""
    from decimal import Decimal
    counts = {"added": 0, "removed": 0, "changed": 0}
    by_currency, samples, mapping, followed = {}, [], [], []

    def money(currency):
        return by_currency.setdefault(currency or "", {"currency": currency or "", "added": 0, "removed": 0, "changed": 0,
                                                       "added_amount": Decimal("0.00"), "removed_amount": Decimal("0.00")})

    for key in sorted(before.keys() | after.keys(), key=lambda item: tuple(str(part) for part in item)):
        old_rows, new_rows = before.get(key, []), after.get(key, [])
        olds = [row for row in old_rows if row["flow_id"] is not None]
        news = [row for row in new_rows if row["flow_id"] is not None]
        old_facts, new_facts = [_fact(row) for row in olds], [_fact(row) for row in news]
        unchanged = [fact for fact in old_facts if fact in new_facts]
        changed_olds = []
        for old in olds:
            match = next((new for new in news if _fact(new) == _fact(old) and new.get("_paired") is None), None)
            if match is not None:
                match["_paired"] = True
                mapping.append((old["flow_id"], match, old))
            else:
                changed_olds.append(old)
        followed.extend((old["flow_id"], new, old) for old, new in zip(
            changed_olds, [new for new in news if new.get("_paired") is None]))
        if sorted(map(json.dumps, old_facts)) == sorted(map(json.dumps, new_facts)):
            continue
        rest_old = [fact for fact in old_facts if fact not in unchanged]
        rest_new = [fact for fact in new_facts if fact not in unchanged]
        changes = []
        for index in range(max(len(rest_old), len(rest_new))):
            previous = rest_old[index] if index < len(rest_old) else None
            current = rest_new[index] if index < len(rest_new) else None
            change = "added" if previous is None else "removed" if current is None else "changed"
            changes.append((change, previous, current))
        for change, previous, current in changes:
            counts[change] += 1
            if change in ("added", "changed"):
                entry = money(current["currency"])
                entry[change] += 1
                if change == "added":
                    entry["added_amount"] += Decimal(current["amount"])
            if change == "removed":
                entry = money(previous["currency"])
                entry["removed"] += 1
                entry["removed_amount"] += Decimal(previous["amount"])
            if len(samples) < _SAMPLES:
                samples.append({"member_path": key[1], "source_row": key[3], "change": change,
                                "before": previous, "after": current})
    currencies = [{**entry, "added_amount": format(entry["added_amount"], ".2f"),
                   "removed_amount": format(entry["removed_amount"], ".2f")}
                  for _, entry in sorted(by_currency.items())]
    total = sum(counts.values())
    return {**counts, "total": total, "by_currency": currencies, "rows": samples}, mapping, followed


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


def _remap_canvases(case_id, mapping):
    if not mapping:
        return
    for canvas in db.q_raw("select id,snapshot from canvases where case_id=? and snapshot is not null", [case_id]):
        try:
            value = json.loads(canvas["snapshot"])
        except ValueError:
            continue
        changed = False
        for edge in value.get("edges", ()) if isinstance(value, dict) else ():
            data = edge.get("data") if isinstance(edge, dict) else None
            if isinstance(data, dict) and isinstance(data.get("ids"), list):
                ids = [type(item)(mapping[int(item)]) if str(item).isdigit() and int(item) in mapping else item
                       for item in data["ids"]]
                changed |= ids != data["ids"]
                data["ids"] = ids
        if changed:
            db.x("update canvases set snapshot=? where id=? and case_id=?", [json.dumps(value, ensure_ascii=False),
                                                                           canvas["id"], case_id])


def _carry_over(case_id, mapping, followed, tracked, new_versions):
    """Keep what the user did on the flow each original row now uses.

    Canvas references follow the row, also when its fact changed. A same-pair
    verdict follows only an unchanged fact: on a changed one it goes back to
    the user. Same-side verdicts and main marks are kept by original row and
    account and need nothing here. Set-based: a million rows are one statement
    each, not one statement per row.
    """
    moved = {old: new["flow_id"] for old, new, _ in (*mapping, *followed) if old != new["flow_id"]}
    if tracked:
        db.x("""insert or ignore into tracked_flows(case_id,flow_id,canvas_id,tracked_at)
                select ?,coalesce(m.new_id,t.flow_id),t.canvas_id,t.tracked_at
                from (select unnest(?::bigint[]) flow_id,unnest(?::bigint[]) canvas_id,unnest(?::timestamp[]) tracked_at) t
                left join (select unnest(?::bigint[]) old_id,unnest(?::bigint[]) new_id) m on m.old_id=t.flow_id
                where exists (select 1 from flows f where f.case_id=? and f.id=coalesce(m.new_id,t.flow_id))""",
             [case_id, [row["flow_id"] for row in tracked], [row["canvas_id"] for row in tracked],
              [row["tracked_at"] for row in tracked], list(moved), list(moved.values()), case_id])
    kept = [(old, new, previous) for old, new, previous in mapping
            if old != new["flow_id"] or previous["source_id"] != new["source_id"]]
    if kept and db.q_raw("select 1 from mirror_decision_members where case_id=? limit 1", [case_id]):
        db.x("""update mirror_decision_members d set flow_id=x.new_flow,source_id=x.new_source,source_row=x.new_row,
                  parser_version=x.new_version
                from (select unnest(?::bigint[]) old_flow,unnest(?::varchar[]) old_source,unnest(?::bigint[]) old_row,
                             unnest(?::bigint[]) new_flow,unnest(?::varchar[]) new_source,unnest(?::bigint[]) new_row,
                             unnest(?::varchar[]) new_version) x
                where d.case_id=? and d.flow_id=x.old_flow and d.source_id=x.old_source and d.source_row=x.old_row""",
             [[old for old, _, _ in kept], [previous["source_id"] for _, _, previous in kept],
              [previous["record_no"] for _, _, previous in kept], [new["flow_id"] for _, new, _ in kept],
              [new["source_id"] for _, new, _ in kept], [new["record_no"] for _, new, _ in kept],
              [new_versions[new["source_id"]] for _, new, _ in kept], case_id])
    if kept and db.q_raw("select 1 from same_side_decision_members where case_id=? limit 1", [case_id]):
        db.x("""update same_side_decision_members d set flow_id=x.new_flow
                from (select unnest(?::bigint[]) old_flow,unnest(?::bigint[]) new_flow) x
                where d.case_id=? and d.flow_id=x.old_flow""",
             [[old for old, _, _ in kept], [new["flow_id"] for _, new, _ in kept], case_id])
    _remap_canvases(case_id, moved)
    return moved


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
    with imports._source(old, snapshot=True) as stream, imports._redo_preview():
        # Read as a fresh upload into the case without the registration it replaces (from
        # the re-read's own list, never a scan); overlap with every other source counts.
        # Another source re-read in the same pass is met as registered now; the
        # write binds each new reading again after all earlier ones are withdrawn.
        preview = imports._upload_sync(threading.Event(), case_id, stream, old["filename"], surface,
                                       redo_probe_of=old["import_id"], replacing=replacing)
    new_id = preview["import_id"]
    try:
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
        return new_id, imports._parse_committed(session, json.loads(session["request_json"]))
    except BaseException:
        with db.transaction():
            _retire(new_id)
        imports.purge_deleted_case_uploads()
        raise


def _remove(path):
    """A registered snapshot or staging folder, and its case folder once that is empty."""
    if path:
        shutil.rmtree(path, ignore_errors=True)
        try:
            Path(path).parent.rmdir()
        except OSError:
            pass  # another revision of the case is still there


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


def reread_case(case_id):
    """Re-read one case; returns ``current``, ``unchanged``, ``waiting``, ``skipped`` or ``failed``."""
    from . import imports
    with db._lock:
        if _busy(case_id):
            _set(case_id, state="pending")
            return "waiting"
        sources = _eligible(case_id)
        previous = _row(case_id) or {}
        _set(case_id, state="running", progress_done=0, progress_total=len(sources))
    prepared, skipped, staging = [], [], None
    try:
        for done, old in enumerate(sources, 1):
            try:
                prepared.append((old, *_prepare(case_id, old, frozenset({old["import_id"]}))))
            except ServiceError as error:
                skipped.append({"source_id": old["import_id"], "filename": old["filename"], "reason": error.code})
            with db.transaction():
                _set(case_id, progress_done=done)
            time.sleep(0)  # yield to request threads between originals
        if not prepared:
            raise _Unchanged()
        staging = revision_root() / str(case_id) / uuid.uuid4().hex
        with db.transaction():
            _set(case_id, staging_dir=str(staging))
        with db.import_transaction():
            old_ids = [old["import_id"] for old, _, _ in prepared]
            new_ids = [new_id for _, new_id, _ in prepared]
            still = db.q_raw("""select count(*) n from import_source_operations where case_id=? and active
                and source_id in (select unnest(?::varchar[]))""", [case_id, old_ids])[0]["n"]
            if _busy(case_id, new_ids) or still != len(old_ids):
                raise _Moved()
            before = _facts(case_id, old_ids)
            flows_before = {row["id"] for row in db.q_raw("select id from flows where case_id=?", [case_id])}
            tracked = db.q_raw("select flow_id,canvas_id,tracked_at from tracked_flows where case_id=?", [case_id])
            _snapshot(case_id, staging)
            for old, _, _ in prepared:
                imports._withdraw_batch(case_id, old["batch_id"])
            for _, new_id, parsed in prepared:
                imports._run(new_id, parsed)
                stage = db.q_raw("select stage,error_code from import_sessions where import_id=?", [new_id])[0]
                if stage["stage"] != "done":
                    raise RuntimeError(f"re-read import ended {stage['stage']} {stage['error_code']}")
            after = _facts(case_id, new_ids)
            summary, mapping, followed = _compare(before, after)
            if summary["total"] == 0:
                raise _Unchanged()
            versions = {row["source_id"]: row["parser_version"] for row in db.q_raw(
                "select source_id,parser_version from import_sources where case_id=? and source_id in (select unnest(?::varchar[]))",
                [case_id, new_ids])}
            moved = _carry_over(case_id, mapping, followed, tracked, versions)
            db.con().execute(f"""copy (select unnest(?::bigint[]) new_id,unnest(?::bigint[]) old_id)
                to {_quoted(staging / 'mapping.parquet')} (format parquet, row_group_size {_ROW_GROUP})""",
                             [list(moved.values()), list(moved)])
            lost = db.q_raw("""select count(distinct flow_id) n from mirror_decision_members where case_id=?
                and flow_id in (select unnest(?::bigint[])) and flow_id not in (select id from flows where case_id=?)""",
                [case_id, sorted(flows_before), case_id])[0]["n"]
            summary.update(verdicts_to_confirm=lost, skipped_sources=skipped, generation=REREAD_GENERATION,
                           sessions=new_ids, completed_at_utc=_now().isoformat(timespec="seconds") + "Z")
            analysis_snapshot.invalidate(case_id)
            _set(case_id, generation=REREAD_GENERATION, state="current", snapshot_dir=str(staging), staging_dir=None,
                 summary_json=json.dumps(summary, ensure_ascii=False), write_revision=analysis_snapshot.revision(case_id),
                 progress_done=len(sources), code_identity=imports.code_identity(),
                 review_json=json.dumps(skipped, ensure_ascii=False))
        if previous.get("snapshot_dir") and previous["snapshot_dir"] != str(staging):
            _remove(previous["snapshot_dir"])
        return "current"
    except _Unchanged:
        _discard(prepared, staging)
        with db.transaction():
            # Nothing counted changes: the generation is recorded, any earlier revision stays as it was.
            _set(case_id, generation=REREAD_GENERATION, staging_dir=None,
                 state=previous.get("state") if previous.get("state") in ("current", "reverted") else "none",
                 progress_done=len(sources), review_json=json.dumps(skipped, ensure_ascii=False))
        return "unchanged"
    except _Moved:
        _discard(prepared, staging)
        with db.transaction():
            _set(case_id, staging_dir=None, state="pending")
        return "waiting"
    except Exception as error:
        diagnostics.record("import_failed", error=error, code="upgrade_reread_failed")
        _discard(prepared, staging)
        with db.transaction():
            _set(case_id, generation=REREAD_GENERATION, staging_dir=None, state="failed",
                 summary_json=json.dumps({"error": type(error).__name__}, ensure_ascii=False))
        return "failed"


def _discard(prepared, staging):
    from . import imports
    with db.transaction():
        for _, new_id, _ in prepared:
            _retire(new_id)
    imports.purge_deleted_case_uploads()
    for _, _, parsed in prepared:
        imports._close_staging(parsed)
    _remove(staging)


def cleanup():
    """At start: remove attempts a stopped process left, by their registration only."""
    from . import imports
    with db.transaction():
        for row in db.q_raw("select case_id,staging_dir,state from case_rereads where staging_dir is not null or state='running'"):
            _remove(row["staging_dir"])
            _set(row["case_id"], staging_dir=None, state="pending" if row["state"] == "running" else row["state"])
        for session in db.q_raw("select import_id,request_json from import_sessions where stage<>'done'"):
            if json.loads(session["request_json"] or "{}").get(imports.UPGRADE_REREAD_KEY):
                _retire(session["import_id"])
    imports.purge_deleted_case_uploads()


def run_pending():
    """Re-read every due case once; never more than one case at a time."""
    counts = {"reread": 0, "skipped": 0}
    if REREAD_GENERATION <= 0:
        return counts
    from . import imports
    imports.wait_resumed()  # interrupted imports are redone first (F45)
    imports._await_first_screen()  # and the workbench's first screen is answered first
    cleanup()
    for case_id in _due():
        outcome = reread_case(case_id)
        counts["reread" if outcome in ("current", "unchanged") else "skipped"] += 1
    return counts


def _start(target, *args):
    global _worker
    with _worker_lock:
        if _worker is not None and _worker.is_alive():
            return False
        _worker = threading.Thread(target=target, args=args, daemon=True, name="upgrade-reread")
        _worker.start()
        return True


def start_background():
    """Called after startup recovery: removes what a stopped re-read left, then returns at once."""
    cleanup()
    if REREAD_GENERATION <= 0:
        return False
    return _start(run_pending)


def wait_idle(timeout=600):
    worker = _worker
    if worker is not None:
        worker.join(timeout)


def _require_case(case_id):
    if not db.q_raw("select 1 from cases where id=?", [case_id]):
        raise ServiceError(404, "case_not_found", "案件不存在")


def status(case_id):
    with db._lock:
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
                "summary": summary, "message": _message(summary) if summary else None,
                "revert_available": state == "current" and blocked is None, "revert_blocked": blocked,
                "needs_review": json.loads(row["review_json"]) if row.get("review_json") else []}


def _blocked(case_id, row):
    """Why the previous revision cannot be restored as it was, or None."""
    from . import imports
    # A snapshot is restored only under the program that wrote it: a later
    # update may have migrated or re-derived what the snapshot holds.
    if row.get("code_identity") != imports.code_identity():
        return UPDATED_AGAIN
    if analysis_snapshot.revision(case_id) != row.get("write_revision"):
        return BLOCKED
    return None


def _message(summary):
    text = (f"本次升级改了 {summary['total']} 笔：新增 {summary['added']}，移除 {summary['removed']}，"
            f"金额变化 {summary['changed']}")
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
            if hashlib.sha256((directory / f"{table}.parquet").read_bytes()).hexdigest() != entry["sha256"]:
                raise ServiceError(409, "reread_revert_unavailable", "上一修订的快照已损坏，不能退回")
        back = {item["new_id"]: item["old_id"] for item in db.q_raw(
            f"select new_id,old_id from read_parquet({_quoted(directory / 'mapping.parquet')})")}
        tracked = db.q_raw("select flow_id,canvas_id,tracked_at from tracked_flows where case_id=?", [case_id])
        for table in manifest["tables"]:
            if table == "tracked_flows":
                continue
            db.x(f'delete from "{table}" where case_id=?', [case_id])
            db.con().execute(f'insert into "{table}" by name select * from read_parquet({_quoted(directory / (table + ".parquet"))})')
        # Canvas references: those of the restored flows come back; the layout itself stays.
        db.x("delete from tracked_flows where case_id=?", [case_id])
        db.con().execute(f"insert or ignore into tracked_flows by name select * from read_parquet({_quoted(directory / 'tracked_flows.parquet')})")
        for item in tracked:
            flow = back.get(item["flow_id"], item["flow_id"])
            db.x("insert or ignore into tracked_flows(case_id,flow_id,canvas_id,tracked_at) select ?,?,?,? "
                 "where exists (select 1 from flows where case_id=? and id=?)",
                 [case_id, flow, item["canvas_id"], item["tracked_at"], case_id, flow])
        _remap_canvases(case_id, back)
        summary = json.loads(row["summary_json"])
        for session in db.q_raw("select import_id,request_json from import_sessions where case_id=? and import_id in "
                                "(select unnest(?::varchar[]))", [case_id, summary.get("sessions", [])]):
            request = {**json.loads(session["request_json"]), imports.UPGRADE_REVERTED_KEY: True}
            db.x("update import_sessions set request_json=? where import_id=?", [imports._json(request), session["import_id"]])
        analysis_snapshot.invalidate(case_id)
        _set(case_id, state="reverted", declined_generation=row["generation"], snapshot_dir=None)
    _remove(row["snapshot_dir"])
    return status(case_id)


def apply(case_id):
    """Re-read again on the user's request, also a generation the user reverted."""
    with db.transaction():
        _require_case(case_id)
        if _busy(case_id):
            raise ServiceError(409, "import_in_progress", "请在当前案件的导入结算后再按新版本重读。")
        _set(case_id, declined_generation=0, generation=0, state="pending")
    _start(reread_case, case_id)
    return status(case_id)


def forget_case(case_id):
    """Inside a case deletion: drop its registration; returns the snapshot folders to remove after commit."""
    row = _row(case_id)
    db.x("delete from case_rereads where case_id=?", [case_id])
    row = row or {}
    return [path for path in (row.get("snapshot_dir"), row.get("staging_dir")) if path]


def remove_folders(paths):
    for path in paths:
        _remove(path)
