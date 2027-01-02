"""Persistent import workflow shared by the standalone HTTP surfaces.

The database owns session state; disk filenames never grant access. A completed
receipt is committed with its flows and remains readable after source cleanup.
"""
import asyncio
import contextlib
from bisect import bisect_right
import datetime as dt
import csv
from contextlib import ExitStack, closing, nullcontext
from copy import deepcopy
from decimal import Decimal, localcontext
import functools
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import threading
import time
import tempfile
import uuid
import zipfile
from itertools import islice
from urllib.parse import urlencode

import anyio

from app import analysis_snapshot, db, originals, importer, feedback_import, table_import, table_archive, import_validation, evidence_resolution
from app import case_derivation, diagnostics, disk_space, foreground, import_preview_cache, import_progress, pdf_import, pdf_text_import, pdf_text_observations, rar_archive, retained_directions, table_direction_recheck, source_column_use
from app import owed_tables, table_amount_sign
from app import table_question_scope, table_structure_reading
from app import pdf_glyphs, pdf_ledger, pdf_tables
from app import long_number_reading
from app import return_interval, statement_evidence, unit_statement_reading
from app import identity_complement as identity_reading
from app import row_readers, same_ledger_repeat, time_precision, transaction_time
from app.table_mapping import ACCOUNT_CARD_FIELDS, document_number_header
from .cases import ServiceError, preview_flow, require_case
from . import import_column_decision, import_ready_evidence
from .main_accounts import detect_without_own_column, mark_automatic


OWNER_TOKEN = uuid.uuid4().hex
TABLE_PROFILE = table_import.PROFILE
_CONFIRMED_LAYOUT = "_confirmed_layout_v1"
SOURCE_CURRENCY_INTERPRETATION_KEY = "_source_currency_interpretation"
SOURCE_CURRENCY_INTERPRETATION_VERSION = 7
# The amount-sign reading (D4, table_amount_sign) of new table sessions.
# Regressions of the former reading (old cases' source observations) turn it off.
AMOUNT_SIGN_READING = True
_REFRESHED_MONEY_READY = "_refreshed_money_ready"
_MONEY_MAPPING_FIELDS = {"amount", "income_amt", "expense_amt"}
_BANK_NAME_SOURCE_ONLY_POLICY = "reported-counter-bank-name-source-only-v1"
# This preview met the heading and gave it no use; the rows it accepted do not rest on it.
_BANK_NAME_UNASSIGNED_POLICY = "reported-counter-bank-name-unassigned-v1"
_PRE_FINANCIAL_TABLE_PROFILES = {importer.PARSER_VERSION, table_import.IDENTITY_PROFILE, table_import.ROLE_PROFILE}
_TRIAL_LAYOUT_DECISION = "_trial_layout_decision_v1"
_INTAKE_POLICY = "intake-v1"
_INTAKE_KEY = "_intake_policy"
_INTAKE_ITEMS = "_intake_items_v1"
_PDF_MEMBER_OBSERVATIONS = "_pdf_member_observations_v1"
_MEMBER_ISOLATION = "_member_isolation"
_BATCH = "_upload_batch_v1"
# How a file, or each archive member, was read (biff, ooxml, html, spreadsheetml, docx, text).
_READING = "_reading"
_MEMBER_READINGS = "_member_readings"
_PDF_MEMBERS = table_archive.PDF_MEMBERS_KEY
PDF_INTERRUPTED = "pdf_read_interrupted"
_NARRATIVE_DECISIONS = "_narrative_decisions_v1"
# Set on a frozen commit request when startup redoes it once (maintainer decision P6).
_RESUMED_AFTER_RESTART = "_resumed_after_restart"
# The interpretation generation a commit read its original with, and the mark of a
# session that re-reads a registered original after an upgrade (upgrade_reread, P5).
GENERATION_KEY = "_interpretation_generation"
UPGRADE_REREAD_KEY = "_upgrade_reread"
JUDGED_AGAIN_KEY = "_judged_again"  # Its batch: read again because a file it was judged beside is withdrawn (withdrawal_rejudge).
UPGRADE_REVERTED_KEY = "_upgrade_reverted"
# A user's own new reading of an original an upgrade re-read left for review:
# its write withdraws that registration in the same transaction.
REREAD_REPLACES_KEY = "_reread_replaces"
_REPLACEMENT_BINDING = "_replacement_binding"
# Private revocation target for unversioned commits. Never a column grant.
_ACCEPTED_REVISION = "_accepted_preview_revision"
# The code that froze a commit request, and when: a redo runs that request only
# under the same code; after an update the original is previewed again first.
_CODE_IDENTITY_KEY = "_code_identity"
_COMMITTED_AT_KEY = "_committed_at"
_code_identity = None


def code_identity():
    """The program reading frozen requests: its build (version and source digest, see
    app/code_identity.py) and the reading versions it carries. Unreadable counts as different."""
    global _code_identity
    if _code_identity is None:
        from app import code_identity as build_identity, table_contracts, table_sign_declarations, table_time_formats
        from .import_posting_overlap import POSTING_IDENTITY_VERSION
        identity = {"build": build_identity.load() or build_identity.unknown(),
                    "profiles": sorted({*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES,
                                        *feedback_import.SUPPORTED_PROFILES, *evidence_resolution.PROFILES,
                                        pdf_import.PROFILE, pdf_text_import.PROFILE, importer.PARSER_VERSION}),
                    "readings": [table_time_formats.SOURCE_TIME_POLICY, SOURCE_CURRENCY_INTERPRETATION_VERSION,
                                 POSTING_IDENTITY_VERSION, table_contracts.VERSION, table_sign_declarations.VERSION]}
        _code_identity = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:32]
    return _code_identity


_ACCOUNT_USE_CODE_TRIAL = "_account_use_code_trial_v1"
_REFERENCE_COLUMNS_TRIAL = "_verified_reference_columns_v1"
_TRANSACTION_STATUS_POLICY = "_transaction_status_policy"
_HISTORY_ADMISSION = "_history_admission_v1"
_REFERENCE_MODEL_BASIS = "model_verified_source_columns"
_REFERENCE_RULE_BASIS = "rule_verified_source_columns"
_PDF_TEXT_READERS = {
    pdf_text_import.PROFILE: pdf_text_import, **dict.fromkeys(pdf_text_observations.PROFILES, pdf_text_observations),
}
_PDF_PROFILES = (pdf_import.PROFILE, *_PDF_TEXT_READERS)
_extensions = {".csv", ".txt", ".tsv", ".xlsx", ".xls"} | rar_archive.ARCHIVE_SUFFIXES
# Spreadsheet names whose reader is chosen by the leading bytes (table_xls.detected_suffix).
_workbook_names = {".xlsm", ".et", ".html", ".htm", ".docx", ".dat", ".pdf"}
_max_upload = 300 * 1024 * 1024
_preview_lock = threading.Lock()
# First previews waiting for the one admitted slot, in arrival order.
_preview_queue = []
_preview_queue_lock = threading.Lock()
# Rows read by running first previews, by the client's preview id and case.
_preview_progress = {}
REDO_WAIT_MESSAGE = "正在自动完成上次中断的导入，完成后开始预览"
_preview_progress_lock = threading.Lock()
JOURNAL_CHUNK_RECORDS = 5_000
JOURNAL_CHUNK_BYTES = 8 * 1024 * 1024
_active_stages = ("parsing", "importing")
_messages = {"parsing": "解析文件…", "importing": "写入流水…", "done": "导入完成",
             "error": "导入失败，请检查文件与列映射后重试", "ready": "等待确认导入"}
_errors = {"import_interrupted": "上次导入被中断，未完成的数据已回滚，请确认后重试",
           "historical_evidence_overlap": "本案已有相同原件的历史资金解释，本次未写入任何资金；请在新案件导入完整目录",
           "preview_history_changed": "本案其他来源或自动映射的依据已变化，与已确认的预览不同，本次未写入任何资金。请重新预览后再确认。",
           "row_direction_shared": "另一份导入里也有这一笔，收付方向相反。这一份里若另有一行才是那一笔，请先指定那一行；否则请先收回那一份里的指定，或撤回其中一份导入",
           "row_direction_opposed": "同一笔在这份文件的另一处已写明或指定了相反的收付方向，原记录未改动",
           "row_direction_settled": "这张表里提同一问题的账号已有变化，请刷新后核对",
           "answer_unread": "这一行另有内容读不出，按所选答案仍不能计入，原记录未改动",
           "answer_still_counted": "按所选答案仍会计入这一行，原记录未改动",
           "row_direction_unread": "按所选方向仍不能入账，原记录未改动",
           "source_posting_repreview": "原件对资金成立的说明需要重新核对。请在导入记录中重新预览原件。",
           "posting_identity_repreview": "原行判重的读法已更新，旧预览中的行现在处置不同（接纳或待核）。请按同一原件重新预览后确认。",
           "amount_sign_repreview": "金额正负号的收付读法已更新，旧预览中的行现在读法不同。请按同一原件重新预览后确认。",
           "balance_reading_repreview": "余额的读法已更新（读不懂的余额不再扣住本行、写明的方向不因本行余额对不上而推翻、余额链可认定未写的方向或超过两位小数的金额），旧预览中的行现在读法不同。请按同一原件重新预览后确认。",
           "cell_reading_repreview": "原表单元格的读法已更新（金额、币种、时间写法、公式结果或摘要），旧预览中的行现在读法不同。请按同一原件重新预览后确认。",
           table_structure_reading.REPREVIEW: table_structure_reading.REPREVIEW_MESSAGE,
           pdf_tables.REPREVIEW: pdf_tables.REPREVIEW_MESSAGE,
           PDF_INTERRUPTED: "有 PDF 这次没有读完或读出的结果与预览时不同，本次未写入任何资金。请重新预览后再确认。",
           long_number_reading.REPREVIEW: long_number_reading.REPREVIEW_MESSAGE,
           return_interval.REPREVIEW: return_interval.REPREVIEW_MESSAGE,
           statement_evidence.REPREVIEW: statement_evidence.REPREVIEW_MESSAGE,
           unit_statement_reading.REPREVIEW: unit_statement_reading.REPREVIEW_MESSAGE,
           identity_reading.REPREVIEW: identity_reading.REPREVIEW_MESSAGE,
           same_ledger_repeat.REPREVIEW: same_ledger_repeat.REPREVIEW_MESSAGE,
           "reading_repreview": "原表的多项读法已更新，旧预览中的行现在读法不同。请按同一原件重新预览后确认。",
           "pdf_observations_changed": "PDF 来源观察无法按预览重新核对，请重新预览保留的原件",
           "layout_preview_changed": "已确认物理表区的案件来源发生变化，请上传原件重新核对",
           "source_changed": "上传文件校验失败，请重新上传文件",
           "reference_original_active": "同一原件已有活动导入。请查看原回执或撤回旧导入后重新确认。",
           "source_missing": "上传文件已清理或不存在，请重新上传文件",
           "ready_evidence_unavailable": "原件曾变化或缺失，未替换原批次。请重新核对原件并预览。",
           "reread_source_changed": "原批次已变化，未替换原批次。请重新打开导入记录核对。",
           "evidence_context_overlap": "相同原件的来源范围发生变化，无法安全衔接，未重复入账；请仅补辅助资料或在新案件导入完整目录",
           "trial_occurrence_conflict": "原件与历史流水的来源关联存在冲突，已停止本次导入",
           "no_importable_rows": "没有可导入的数据行，请检查列映射",
           "import_integrity_failed": "入库一致性校验失败，本次写入已全部回滚；原有数据未改动，请重试或联系维护人员",
           "import_memory_limit": "导入时内存不足，本次写入已回滚。请关闭占用内存的其他应用后重试，或分批导入原件。",
           "disk_full": "导入时磁盘空间不足，本次写入已回滚。请先腾出磁盘空间，再重试。",
           "import_failed": _messages["error"]}


# Imports of this process whose data transaction returned from its commit
# while the completion report is not known to be written, each with its
# worker thread. Process memory only: what another connection can read of a
# receipt, or a restart, never enters it.
_unreported = {}
_unreported_lock = threading.Lock()
_report_failures = set()


def _report_committed(*, wait=True):
    """Publish completion reports that their exited workers failed to write.

    Only the report is written, from the receipt already durable with its
    facts; no parsing or financial write is repeated. A worker still alive
    keeps its own report, and startup recovery keeps the previous owner's.
    A read-only caller passes wait=False: it never queues behind a writer and
    leaves the report to a later request.
    """
    if not _unreported or db.in_read_snapshot() or getattr(db._transaction_state, "depth", 0):
        # An enclosing transaction or snapshot belongs to its own operation.
        return
    with _unreported_lock:
        exited = [(import_id, worker) for import_id, worker in _unreported.items() if not worker.is_alive()]
    if not exited or not db._lock.acquire(blocking=wait):
        return
    try:
        for import_id, worker in exited:
            try:
                with db.transaction():
                    db.x("""update import_sessions set stage='done',updated_at=? where import_id=? and owner_token=?
                              and stage='importing' and result_json is not null""", [_now(), import_id, OWNER_TOKEN])
            except Exception as error:
                # Still unreported; the next request tries again.
                with _unreported_lock:
                    first = import_id not in _report_failures
                    _report_failures.add(import_id)
                if first:
                    diagnostics.record("import_completion_report_failed", error=error, import_id=import_id)
                continue
            with _unreported_lock:
                _report_failures.discard(import_id)
                if _unreported.get(import_id) is worker:
                    del _unreported[import_id]
    finally:
        db._lock.release()


def _now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _json(value):
    from app.import_staging import json_default
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=json_default)


def _close_staging(parsed):
    if parsed is not None:
        for name in ("table_plan", "feedback_plan"):
            plan = parsed[0].attrs.get(name)
            pool = plan.pop("_details_pool", None) if plan is not None else None
            if pool is not None:
                pool.close()
            store = plan.pop("_plan_store", None) if plan is not None else None
            if store is not None:
                store.close()


class _JournalRecords:
    """Replay a finalized operation journal without retaining its dictionaries.

    Only commit uses this after binding, cancellation proof and summary capture.
    Anonymous temporary storage is never a registered or reusable source file.
    """
    def __init__(self, records):
        self._stream = tempfile.TemporaryFile(mode="w+b", prefix="funds-trace-journal-", dir=db.DATA_DIR)
        self._count = len(records)
        digest = hashlib.sha256()
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(self._stream.fileno(), 0o600)
            for index in range(self._count):
                encoded = (_json(records[index]) + "\n").encode("utf-8")
                if self._stream.write(encoded) != len(encoded):
                    raise OSError("Incomplete temporary journal write")
                digest.update(encoded)
                # The plan and parser share this same list; leave no second
                # reference to all finalized source dictionaries during write.
                records[index] = None
            records.clear()
            self._stream.flush()
            self._digest = digest.digest()
        except BaseException:
            self._stream.close()
            raise

    def __len__(self):
        return self._count

    def __iter__(self):
        self._stream.seek(0)
        digest, count = hashlib.sha256(), 0
        for encoded in self._stream:
            digest.update(encoded)
            count += 1
            if count > self._count:
                raise importer.ImportError("来源语义临时快照不完整")
            yield json.loads(encoded)
        if count != self._count or digest.digest() != self._digest:
            raise importer.ImportError("来源语义临时快照不完整")

    def close(self):
        self._stream.close()


def _invalid_file():
    return ServiceError(400, "invalid_import_file", "无法读取流水文件，请检查文件格式、交易时间和列映射")


def _known_file_failure(error):
    """Trust only explicit format errors and their complete format-only chain."""
    import xlrd
    from olefile.olefile import OleFileError
    from xlrd.compdoc import CompDocError
    # olefile/xlrd raise these for bytes that are not a readable BIFF workbook
    # (HTML or text saved as .xls, truncated containers); still the file's format.
    known = (table_import.TableImportError, feedback_import.FeedbackImportError,
             csv.Error, UnicodeError, zipfile.BadZipFile, OleFileError, xlrd.XLRDError, CompDocError,
             rar_archive.ArchiveFormatError)
    visiting, checked = set(), set()

    def visit(value):
        identity = id(value)
        if identity in visiting or not isinstance(value, known):
            return False
        if identity in checked:
            return True
        visiting.add(identity)
        if any(child is not None and not visit(child)
               for child in (value.__cause__, value.__context__)):
            return False
        visiting.remove(identity)
        checked.add(identity)
        return True

    return visit(error)


def _missing():
    return ServiceError(404, "import_not_found", "导入会话不存在或不属于当前案件，请重新上传文件")


def _cid(case_id):
    return require_case(str(case_id))


def _reject_document_number_mapping(mapping):
    if any(field in ACCOUNT_CARD_FIELDS and document_number_header(table_import._norm(column))
           for field, column in mapping.items()):
        raise ServiceError(422, "invalid_mapping", "证件号码列不能映射为交易账号或卡号")


def _mapping(mode, mapping, columns):
    if mode not in importer.MODE_FIELDS or not isinstance(mapping, dict):
        raise ServiceError(422, "invalid_mapping", "流水模式或列映射无效，请重新预览")
    allowed = set(importer.MODE_FIELDS[mode]) | {"_time2", "self_account", "self_name"}
    if any(key not in allowed or not isinstance(column, str) or (column and column not in columns)
           for key, column in mapping.items()):
        raise ServiceError(422, "invalid_mapping", "列映射包含未知字段或文件中不存在的列，请重新预览")
    result = {key: column for key, column in mapping.items() if column}
    _reject_document_number_mapping(result)
    if not importer._validate(result, mode):
        raise ServiceError(422, "invalid_mapping", "列映射缺少交易时间、金额或交易双方，请补全后重新预览")
    return result


def _directory(create=False):
    root = Path(db.DATA_DIR).resolve()
    directory = root / "uploads"
    if create:
        directory.mkdir(exist_ok=True)
    if directory.is_symlink() or directory.resolve() != directory:
        raise ServiceError(409, "unsafe_upload_storage", "上传存储不可用，请联系维护人员")
    return directory


def _path(import_id, suffix):
    if not isinstance(import_id, str) or not re.fullmatch(r"[0-9a-f]{32}", import_id) or suffix not in {*_extensions, ".pdf"}:
        raise _missing()
    return _directory() / f"{import_id}{suffix}"


def _retire_source_grants(session):
    """A changed registration invalidates its open copies too. Capture the
    actual revisions now so a delayed reader cannot revoke a newer preview."""
    from .decisions.import_queue import COMMITTED_REVISION

    if session.get("case_id") is None:
        return
    source = session["import_id"]
    # Older implicit replacements kept neither revision. Their session is
    # still a revocation target, never a grant for column decisions.
    replacing = f"json_extract_string(request_json, '$.{REREAD_REPLACES_KEY}')"
    revision = f"""case when stage='ready' then coalesce(json_extract_string(request_json, '$.{_REDO_REVOCATION}'),
                                                        json_extract_string(request_json, '$.{import_ready_evidence._KEY}.revision'))
                        else coalesce(json_extract_string(request_json, '$.{COMMITTED_REVISION}'),
                                      json_extract_string(request_json, '$.{_ACCEPTED_REVISION}'),
                                      case when stage<>'done' and {replacing} is not null
                                           then 'unversioned:' || import_id end) end"""
    affected = db.q_raw(f"""select import_id, {revision} as revision from import_sessions
        where case_id=? and surface='v1'
          and (stage in ('ready','parsing','importing','done') or (stage='error' and {replacing} is not null))
          and ((import_id=? and (stage<>'ready' or {replacing} is not null))
               or (stage<>'done' and {replacing}=?))
          and {revision} is not null and revoked_revision is distinct from {revision}""",
        [session["case_id"], source, source])
    if affected:
        db.after_db_scope(db.x, f"""update import_sessions set revoked_revision={revision}
            where case_id=? and (import_id, {revision}) in (select unnest(?), unnest(?))""",
            [session["case_id"], [r["import_id"] for r in affected], [r["revision"] for r in affected]])


# On a computer too small for all the models at once, an original this large when unpacked is read without them: the
# tables of a large archive took 6.4 GB, part of it before the write. A table of 100,000 rows
# (upgrade_reread.SMALL_COMPUTER_ROWS) is seldom smaller.
LARGE_READING_BYTES = 16 * 1024 * 1024
# A packed member's own unpacked size is not listed; tables pack to about a tenth.
_PACKED = {".zip", ".xlsx", ".xlsm", ".docx", ".rar", ".7z"}


def _unpacked_size(source, suffix):
    """About how many bytes an original unpacks to, from its size and its member list. Reads no member."""
    size = _upload_size(source)
    try:  # Whatever its name: a workbook saved as .xls is read as what it is.
        with zipfile.ZipFile(source) as archive:
            return sum(info.file_size * (10 if Path(info.filename).suffix.lower() in _PACKED else 1)
                       for info in archive.infolist())
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
        return size * 10 if suffix in _PACKED else size
    finally:
        source.seek(0)


def _read_without_models(source, suffix):
    """Reading this original: a large one keeps the local models stopped on a small computer (db.models_away)."""
    large = db._relief_always and _unpacked_size(source, suffix) >= LARGE_READING_BYTES
    return db.models_away("import_reading") if large else nullcontext()


def retained_without_models(import_id):
    """``_read_without_models`` for a session's retained original; one that is missing is refused by its reader."""
    if not db._relief_always:
        return nullcontext()
    found = db.q_raw("select suffix from import_sessions where import_id=?", [import_id])
    try:
        with _path(import_id, found[0]["suffix"]).open("rb") as source:
            return _read_without_models(source, found[0]["suffix"])
    except (IndexError, OSError):
        return nullcontext()


def _source(session, *, snapshot=False):
    """Verify bytes from one no-follow FD; optionally retain that exact stream.

    Callers parsing or sending data use the anonymous snapshot instead of
    reopening the canonical path after validation. Commit verification omits
    the snapshot copy before the background worker starts.
    """
    if session["source_state"] != "retained":
        raise ServiceError(409, "source_missing", _errors["source_missing"])
    path = _path(session["import_id"], session["suffix"])
    digest = hashlib.sha256()
    size = 0
    verified = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b", dir=db.DATA_DIR) if snapshot else None
    try:
        try:
            if path.is_symlink():
                raise ServiceError(409, "source_missing", _errors["source_missing"])
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(descriptor, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if not stat.S_ISREG(opened.st_mode):
                    raise ServiceError(409, "source_missing", _errors["source_missing"])
                if opened.st_size != session["size_bytes"]:
                    raise ServiceError(409, "source_changed", _errors["source_changed"])
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    size += len(block)
                    if size > session["size_bytes"]:
                        raise ServiceError(409, "source_changed", _errors["source_changed"])
                    digest.update(block)
                    if verified is not None:
                        verified.write(block)
        except FileNotFoundError:
            raise ServiceError(409, "source_missing", _errors["source_missing"]) from None
        except OSError as error:
            if explained := disk_space.explain(error):  # Its checked copy did not fit.
                raise ServiceError(*explained) from error
            raise ServiceError(503, "source_unreadable", "暂时无法读取原件，请稍后重试") from None
        if size != session["size_bytes"] or digest.hexdigest() != session["sha256"]:
            raise ServiceError(409, "source_changed", _errors["source_changed"])
        if verified is not None:
            verified.seek(0)
        return verified
    except BaseException as error:
        if verified is not None:
            verified.close()
        if isinstance(error, ServiceError) and error.code in ("source_missing", "source_changed"):
            _retire_source_grants(session)
        raise


def _session(case_id, import_id, surface="v1", bind=False):
    if not isinstance(import_id, str) or not re.fullmatch(r"[0-9a-f]{32}", import_id):
        raise _missing()
    # A progress request may own a committed read-only snapshot while the
    # importer writes. Legacy binding still requires the writable transaction.
    context = db.read_lock() if not bind and db.in_read_snapshot() else db.transaction()
    with context:
        cid = _cid(case_id) if case_id is not None else None
        rows = db.q_raw(f"select * from import_sessions where import_id=? and surface=? and {_NOT_PROBE}",
                        [import_id, surface])
        if not rows:
            raise _missing()
        row = rows[0]
        if row["case_id"] is None and bind and cid is not None and surface == "legacy":
            db.x("update import_sessions set case_id=?,updated_at=? where import_id=? and case_id is null",
                 [cid, _now(), import_id])
            row["case_id"] = cid
        if row["case_id"] != cid:
            raise _missing()
        return row


def _accounts(rows):
    seen = {}
    for row in rows:
        account = (row.get("self_account") or "").strip()
        if account:
            entry = seen.setdefault(account, {"account": account, "name": (row.get("self_name") or "").strip(), "count": 0})
            entry["count"] += 1
    return sorted(seen.values(), key=lambda entry: -entry["count"])


_ROWS_READ = "rows_read"  # On a parsed frame: its rows by the reader that read them (row_readers).


def _parse(source, mode=None, mapping=None, *, identity_complement=None, model_columns=None, region_readings=None,
           unit_statement=None, retry_balance=None, explicit_statement=None, member_mappings=None, **options):
    """Parse a source; ``identity_complement`` turns the same-class identity reading on or off (None: as the caller's).

    The plan records whether the reading read it and whether a header it
    reads otherwise was met (identity_complement.AFFECTED, from headers only),
    for archive members too: every member is parsed inside this block.
    """
    if hasattr(source, "seek") and hasattr(source, "tell"):
        # The progress estimate's denominator; an archive replaces it with its members' expanded sizes.
        position = source.tell()
        import_progress.expect(source.seek(0, 2))
        source.seek(position)
    import_progress.reading()
    frozen_columns = (contextlib.nullcontext() if model_columns is None
                      else table_import.model_columns(model_columns))
    try:
        with (identity_reading.reading(identity_complement), identity_reading.recording() as used, frozen_columns,
              table_import.region_readings(**(region_readings or {})),
              unit_statement_reading.reading(unit_statement), return_interval.reading(retry_balance),
              statement_evidence.reading(explicit_statement), table_archive.member_mappings(member_mappings),
              row_readers.counting() as rows_read):
            identity_version = identity_reading.version()
            parsed = _parse_read(source, mode, mapping, **options)
    except table_import.ModelColumnError as error:
        # Raised where the parse ends: a frozen reading whose region the source does not have.
        raise ServiceError(422, "column_decision_invalid", str(error)) from None
    import_progress.summarizing()
    plan = parsed[0].attrs.get("table_plan") if parsed and hasattr(parsed[0], "attrs") else None
    if isinstance(plan, dict):
        plan[identity_reading.PLAN_FLAG] = identity_version
        if used[0]:
            plan[identity_reading.AFFECTED] = True
    if rows_read and parsed and hasattr(parsed[0], "attrs"):
        parsed[0].attrs[_ROWS_READ] = row_readers.told(rows_read)
    return parsed


def _tell_rows_read(import_id, parsed):
    """One line of the diagnostics for a finished preview: how many rows each reader read."""
    if rows_read := hasattr(parsed[0], "attrs") and parsed[0].attrs.pop(_ROWS_READ, None):
        diagnostics.record("import_rows_read", import_id=import_id, rows_read=rows_read)


def _parse_read(source, mode=None, mapping=None, *, suffix=None, feedback_profile=None, table_profile=None,
           reference_policy=None, verified_reference=None, _auto_event_profile=False, manual_mapping_evidence=False, confirmed_layout=None,
           intake_policy=None, pdf_member_observations=False, narrative_decisions=False, trial_members=False,
           transaction_status_policy=None, subaccount_choice=None, recognize_material_feedback=False,
           reported_bank_name_roles=False, retain_physical_csv=False, source_column_edits=None,
           direction_alternatives=False, reported_direction_codes=False, posting_selection=None,
           transaction_text_columns=False, member_isolation=None, upload_notes=None, defer_unreadable=False,
           amount_sign=None, structure_reading=True, source_name="", cell_reading=True, balance_reading=True,
           long_numbers=True):
    if not balance_reading:
        # The former balance reading, for the reading gate's comparison.
        with table_import.historical_balance_reading():
            return _parse(source, mode, mapping, suffix=suffix, feedback_profile=feedback_profile, table_profile=table_profile,
                          reference_policy=reference_policy, verified_reference=verified_reference,
                          _auto_event_profile=_auto_event_profile, manual_mapping_evidence=manual_mapping_evidence,
                          confirmed_layout=confirmed_layout, intake_policy=intake_policy,
                          pdf_member_observations=pdf_member_observations, narrative_decisions=narrative_decisions,
                          trial_members=trial_members, transaction_status_policy=transaction_status_policy,
                          subaccount_choice=subaccount_choice, recognize_material_feedback=recognize_material_feedback,
                          reported_bank_name_roles=reported_bank_name_roles, retain_physical_csv=retain_physical_csv,
                          source_column_edits=source_column_edits, direction_alternatives=direction_alternatives,
                          reported_direction_codes=reported_direction_codes, posting_selection=posting_selection,
                          transaction_text_columns=transaction_text_columns, member_isolation=member_isolation,
                          upload_notes=upload_notes, defer_unreadable=defer_unreadable,
                          amount_sign=amount_sign, structure_reading=structure_reading, source_name=source_name,
                          cell_reading=cell_reading, long_numbers=long_numbers)
    if not cell_reading:
        # The historical cell reading, for the reading gate's comparison.
        with table_import.historical_cell_reading():
            return _parse(source, mode, mapping, suffix=suffix, feedback_profile=feedback_profile, table_profile=table_profile,
                          reference_policy=reference_policy, verified_reference=verified_reference,
                          _auto_event_profile=_auto_event_profile, manual_mapping_evidence=manual_mapping_evidence,
                          confirmed_layout=confirmed_layout, intake_policy=intake_policy,
                          pdf_member_observations=pdf_member_observations, narrative_decisions=narrative_decisions,
                          trial_members=trial_members, transaction_status_policy=transaction_status_policy,
                          subaccount_choice=subaccount_choice, recognize_material_feedback=recognize_material_feedback,
                          reported_bank_name_roles=reported_bank_name_roles, retain_physical_csv=retain_physical_csv,
                          source_column_edits=source_column_edits, direction_alternatives=direction_alternatives,
                          reported_direction_codes=reported_direction_codes, posting_selection=posting_selection,
                          transaction_text_columns=transaction_text_columns, member_isolation=member_isolation,
                          upload_notes=upload_notes, defer_unreadable=defer_unreadable,
                          amount_sign=amount_sign, structure_reading=structure_reading, source_name=source_name,
                          long_numbers=long_numbers)
    # A previous large preview stays beside a newly parsed plan only where the computer has room for both.
    import_preview_cache.make_way()
    if amount_sign is None:
        amount_sign = AMOUNT_SIGN_READING
    status_option = {"transaction_status_policy": transaction_status_policy} if transaction_status_policy else {}
    try:
        if reference_policy is not None and table_profile not in table_import.VOUCHER_REFERENCE_PROFILES:
            raise ServiceError(422, "invalid_reference_policy", "引用策略仅适用于新版单文件表格，请重新上传预览")
        if table_profile not in (None, importer.PARSER_VERSION, *table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES):
            raise ServiceError(400, "invalid_table_file", "来源解析规则不受支持，请重新上传预览")
        if table_profile in (*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES):
            if suffix == ".rar" and not rar_archive.is_rar(source):
                raise table_import.TableImportError("RAR文件签名不符，整包未接纳")
            if suffix == ".7z" and not rar_archive.is_7z(source):
                raise table_import.TableImportError("7z文件签名不符，整包未接纳")
            standalone_profile = table_profile == table_import.STANDALONE_FEEDBACK_PROFILE
            reported_subaccount_fields = table_profile == table_import.REPORTED_SUBACCOUNT_FIELDS_PROFILE
            subaccount_profile = reported_subaccount_fields or table_profile in (
                table_import.STANDALONE_SUBACCOUNT_PROFILE, table_import.CHECKED_SUBACCOUNT_PROFILE)
            groups_profile = table_profile == table_import.STANDALONE_REPORTED_GROUPS_PROFILE
            personnel_profile = table_profile == table_import.REPORTED_PERSONNEL_FEEDBACK_PROFILE
            client_profile = table_profile == table_import.SCOPED_CLIENT_FEEDBACK_PROFILE
            address_profile = table_profile in table_import.STANDALONE_ADDRESS_FEEDBACK_PROFILES
            measure_profile = table_profile == table_import.STANDALONE_MEASURE_FEEDBACK_PROFILE
            account_feedback_profile = table_profile == table_import.STANDALONE_ACCOUNT_FEEDBACK_PROFILE
            registered_intake = intake_policy == _INTAKE_POLICY
            first_standalone_preview = (_auto_event_profile and table_profile == table_import.VOUCHER_REFERENCE_PROFILE
                                        and (registered_intake or recognize_material_feedback and suffix == ".csv"))
            plan = None
            if table_profile == table_import.STANDALONE_SOURCE_AUXILIARY_PROFILE:
                plan = table_import.standalone_source_auxiliary(source, suffix)
            elif (registered_intake or first_standalone_preview) and not mapping and confirmed_layout is None:
                if groups_profile:
                    plan = table_archive.direct_reported_subject_groups(source, suffix)
                elif reported_subaccount_fields:
                    plan = table_archive.direct_reported_subaccount_fields(source, suffix)
                elif table_profile == table_import.CHECKED_SUBACCOUNT_PROFILE:
                    from .subaccount_choice import checked_plan
                    plan = checked_plan(source, suffix, subaccount_choice)
                elif subaccount_profile or first_standalone_preview:
                    plan = table_archive.direct_subaccount_feedback(source, suffix)
                    if first_standalone_preview:
                        from .subaccount_choice import checked_plan
                        # Retain a signed material-only plan unless the selected
                        # action genuinely adds verified per-row information.
                        checked = checked_plan(source, suffix)
                        if checked is not None and (plan is None or any(
                                record["details"].get(table_import.SUBACCOUNT_RELATION_DETAIL) == "reported_parent_child_pair"
                                for record in checked["records"])):
                            plan = checked
                        source.seek(0)
                if plan is None and first_standalone_preview:
                    plan = table_archive.direct_reported_subject_groups(source, suffix)
                if plan is None and (address_profile or first_standalone_preview):
                    plan = table_archive.direct_standalone_address_feedback(
                        source, suffix, profile=table_profile if address_profile else None)
                if plan is None and (measure_profile or first_standalone_preview):
                    plan = table_archive.direct_standalone_measure_feedback(source, suffix)
                if plan is None and (account_feedback_profile or first_standalone_preview and posting_selection is None):
                    plan = table_archive.direct_standalone_account_feedback(source, suffix)
                if plan is None and (personnel_profile or first_standalone_preview):
                    plan = table_archive.direct_reported_personnel_feedback(source, suffix)
                if plan is None and not (subaccount_profile or groups_profile or address_profile or measure_profile
                                         or personnel_profile or client_profile or account_feedback_profile):
                    plan = table_archive.direct_intake_auxiliary(
                        source, suffix, narrative_decisions=narrative_decisions,
                        standalone_feedback=standalone_profile or first_standalone_preview,
                        require_standalone_feedback=standalone_profile or not registered_intake)
                if plan is None and first_standalone_preview:
                    plan = table_archive.direct_reported_subaccount_fields(source, suffix)
                if plan is not None and plan["profile"] in (table_import.STANDALONE_SUBACCOUNT_PROFILE,
                                                             table_import.CHECKED_SUBACCOUNT_PROFILE):
                    table_archive.attach_reported_subaccount_fields(source, suffix, plan)
            if plan is None and (client_profile or recognize_material_feedback) and not mapping and confirmed_layout is None:
                plan = table_archive.direct_scoped_client_feedback(source, suffix)
            if (plan is None and first_standalone_preview and not registered_intake
                    and not mapping and confirmed_layout is None and posting_selection is None):
                plan = table_import.standalone_source_auxiliary(source, suffix)
            if plan is None:
                if table_profile in table_import.STANDALONE_MATERIAL_PROFILES:
                    raise table_import.TableImportError("原件不再符合登记时的独立反馈资料范围")
                plan = (table_archive.parse(source, profile=table_profile, _stage=True, _operation_scopes=True,
                                            ordinary_source_posting=True,
                                            member_retention=(table_archive.MEMBER_RETENTION_POLICY
                                                              if intake_policy == _INTAKE_POLICY and table_profile in table_archive.EVIDENCE_PROFILES
                                                              else None),
                                            pdf_member_observations=pdf_member_observations,
                                            _trial_members=trial_members, member_isolation=member_isolation,
                                            upload_notes=upload_notes, defer_unreadable=defer_unreadable,
                                            narrative_decisions=narrative_decisions, amount_sign=amount_sign,
                                            structure_reading=structure_reading, long_numbers=long_numbers, source_name=source_name,
                                            **status_option) if table_profile in table_archive.SUPPORTED_PROFILES
                        else _standalone_table(source, suffix=suffix, mode=mode, mapping=mapping,
                                                profile=table_profile,
                                                voucher_reference=reference_policy is not None,
                                                _manual_mapping_evidence=manual_mapping_evidence,
                                                _confirmed_layout=confirmed_layout,
                                                _reported_bank_name_roles=reported_bank_name_roles,
                                                _retain_physical_csv=retain_physical_csv,
                                                _source_column_edits=source_column_edits,
                                                _transaction_text_columns=transaction_text_columns,
                                                _direction_alternatives=direction_alternatives,
                                                _reported_direction_codes=reported_direction_codes,
                                                _ordinary_source_posting=True, _posting_selection=posting_selection,
                                                _amount_sign=amount_sign,
                                                _structure_reading=structure_reading, _source_name=source_name,
                                                _long_numbers=long_numbers,
                                                _trial_xlsx=(intake_policy == _INTAKE_POLICY and _auto_event_profile
                                                             and table_profile == table_import.VOUCHER_REFERENCE_PROFILE
                                                             and suffix == ".xlsx"),
                                                _trial_csv=(intake_policy == _INTAKE_POLICY and _auto_event_profile
                                                            and table_profile == table_import.VOUCHER_REFERENCE_PROFILE
                                                            and suffix == ".csv"),
                                                **status_option,
                                                **({"_verified_reference": verified_reference} if verified_reference is not None else {}),
                                                **({"_auto_event_profile": True} if _auto_event_profile else {})))
            try:
                if plan["profile"] in evidence_resolution.PROFILES and "_plan_store" not in plan:
                    from app.import_staging import stage_plan
                    stage_plan(plan)
                frame = importer.pd.DataFrame(columns=plan["columns"])
                frame.attrs.update(source_row_kind=table_import.ROW_KIND, table_plan=plan)
                stats = dict(plan["stats"])
                stats["bad_examples"] = [{key: value for key, value in example.items()
                                          if key in ("row", "source_row", "reason")}
                                         for example in stats["bad_examples"]]
                return frame, plan["sheet"], plan["mode"], plan["mapping"], plan["rows"], stats
            except BaseException:
                pool = plan.pop("_details_pool", None)
                if pool is not None:
                    pool.close()
                if plan.get("_plan_store") is not None:
                    plan["_plan_store"].close()
                raise
        if suffix == ".zip":
            if mode is not None and (mode != "B" or mapping != feedback_import.MAPPING):
                raise ServiceError(422, "fixed_feedback_mapping", "资金反馈包使用已验证的固定格式规则，请重新上传预览")
            plan = feedback_import.parse(source, profile=feedback_profile or feedback_import.PROFILE, **status_option)
            frame = importer.pd.DataFrame(columns=feedback_import.COLUMNS)
            frame.attrs.update(source_row_kind="archive_record", feedback_plan=plan)
            stats = dict(plan["stats"])
            stats["bad_examples"] = [{"row": f"包内记录 {r['record_no']}", "source_row": r["record_no"],
                                      "reason": r["reason_code"]}
                                     for r in plan["records"] if r["disposition"] in ("review", "unresolved")][:3]
            return frame, "", "B", dict(feedback_import.MAPPING), plan["rows"], stats
        frame, sheet = importer.read_table(source, suffix=suffix)
        if suffix in {".csv", ".tsv", ".txt", ".xlsx"} and table_import._payer_role_columns(frame.columns):
            raise table_import.TableImportError("旧读表规则未核准付款银行账号和卡号的物理列，请按原件重新预览")
        if mapping is None:
            mode, mapping = importer.analyze(frame, mode_hint=mode)
        mapping = _mapping(mode, mapping, list(frame.columns))
        rows, stats = importer.build_rows(frame, mode, mapping)
        return frame, sheet, mode, mapping, rows, stats
    except table_import.ModelColumnError as error:
        raise ServiceError(422, "column_decision_invalid", str(error)) from None
    except (feedback_import.FeedbackImportError, table_import.TableImportError) as error:
        if explained := disk_space.explain(error):
            raise ServiceError(*explained) from error  # A reader wrapped it. The original is not what failed.
        code = "invalid_feedback_archive" if isinstance(error, feedback_import.FeedbackImportError) else "invalid_table_file"
        failure = ServiceError(400, code, str(error))
        failure.failure_kind = "file" if _known_file_failure(error) else "unknown"
        if failure.failure_kind == "unknown":
            # A reader wrapped an unexplained failure (its context is kept);
            # explicit format errors are expected and not recorded.
            diagnostics.record("import_read_failed", error=error, code=code)
        raise failure from None
    except ServiceError:
        raise
    except Exception as error:
        if disk_space.explain(error):
            raise  # The original is not what failed.
        # A reader defect surfaces as an unreadable file; keep its class and
        # location (never its message) so a report can be diagnosed.
        diagnostics.record("import_read_failed", error=error)
        raise _invalid_file() from None


def _matching_member_digests(case_id, plan):
    # Physical history requires the same member bytes. A standalone CSV may
    # also support an archive member under a different path, and some readers
    # retain links without an active operation. Leave those decisions to them.
    digests = sorted({member["sha256"] for member in plan["members"]})
    return [row[0] for row in db.con().execute("""select distinct sha256 from import_members
        where case_id=? and sha256 in (select unnest(?::varchar[]))""", [case_id, digests]).fetchall()]


def _reads_as_written(bind):
    """A comparison of a file with its case asks the same of a large case wherever it is made (``db.as_written``)."""
    @functools.wraps(bind)
    def bound(case_id, *args, **options):
        with db.as_written(case_id) if case_id is not None else nullcontext():
            return bind(case_id, *args, **options)
    return bound


@_reads_as_written
def _bind_feedback_plan(case_id, parsed, excluded=()):
    """Prevent changed auxiliary identity from adding the same physical money.

    ``excluded``: registered sources an upgrade re-read replaces; their rows are not met.
    """
    frame, _sheet, _mode, _mapping, rows, stats = parsed
    plan = frame.attrs.get("feedback_plan")
    if case_id is not None:
        evidence_resolution.reject_historical_overlap(case_id, plan, excluded)
    if (case_id is None or plan is None
            or not (rows or plan.get("cancelled_rows"))):
        return
    matched = _matching_member_digests(case_id, plan)
    if not matched:
        return matched
    members = {member["member_path"]: member["sha256"] for member in plan["members"]}
    transaction_members = [(member["member_path"], member["sha256"])
                           for member in plan["members"] if member["role"] == "transaction"]
    wanted = ",".join("(?,?)" for _ in transaction_members)
    profiles = sorted(feedback_import.SUPPORTED_PROFILES)
    supported = ",".join("?" for _ in profiles)
    cancellation_profiles = sorted(feedback_import.CANCELLATION_PROFILES)
    cancellation_supported = ",".join("?" for _ in cancellation_profiles)
    existing = {}
    prior_cancellation_members = set()
    for previous in db.q_raw(f"""
            select distinct r.member_path,m.sha256,r.source_row,
                   case when p.parser_version in ({supported}) and p.row_kind='archive_record'
                             and (r.disposition in ('imported','duplicate') or
                                  (p.parser_version in ({cancellation_supported}) and r.disposition='cancelled'
                                   and json_extract_string(r.details_json,'$.cancellation_role')='original'))
                        then json_extract_string(r.details_json,'$.own_identity_sha256') else null end identity_hash,
                   (p.parser_version in ({cancellation_supported}) and r.disposition='cancelled'
                    and json_extract_string(r.details_json,'$.cancellation_role')='original') prior_cancellation
            from import_records r
            join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            join (values {wanted}) wanted(member_path,sha256) on wanted.member_path=m.member_path and wanted.sha256=m.sha256
            left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            left join flows f on f.case_id=s.case_id and f.id=s.flow_id
            where r.case_id=? and (f.id is not null or
              (p.parser_version in ({cancellation_supported}) and r.disposition='cancelled'
               and json_extract_string(r.details_json,'$.cancellation_role')='original'))
            """ + (" and r.source_id not in (select unnest(?::varchar[]))" if excluded else ""),
            profiles + cancellation_profiles * 2
            + [value for member in transaction_members for value in member] + [case_id] + cancellation_profiles
            + ([sorted(excluded)] if excluded else [])):
        identity = previous["identity_hash"]
        if previous["prior_cancellation"]:
            prior_cancellation_members.add((previous["member_path"], previous["sha256"]))
        if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{64}", identity):
            identity = None
        existing.setdefault((previous["member_path"], previous["sha256"], previous["source_row"]), set()).add(identity)
    # Historical v1 parsing remains unchanged for unrelated members. A pending
    # v1 job may not re-create an occurrence from a member with a v3/v4/v5 cancellation
    # under a different auxiliary identity and evade its effective exclusion.
    legacy_guard = plan["profile"] == feedback_import.IDENTITY_PROFILE
    if legacy_guard and not prior_cancellation_members:
        return matched
    records = {record["record_no"]: record for record in plan["records"]}
    changed = False
    conflicting_originals = []
    for row in list(plan.get("cancelled_rows", [])):
        record = records[row["_source_row"]]
        previous = existing.get((record["member_path"], members[record["member_path"]], record["source_row"]))
        if previous and previous != {record["details"]["own_identity_sha256"]}:
            conflicting_originals.append(record["record_no"])
    if conflicting_originals:
        _note_history_admission(plan, conflicting_originals, "cancellation_identity_conflict", records=records)
        feedback_import.revoke_cancellations(plan, conflicting_originals)
        changed = True
    kept = []
    for row in rows:
        record = records[row["_source_row"]]
        path, source_row = record["member_path"], record["source_row"]
        if legacy_guard and (path, members[path]) not in prior_cancellation_members:
            kept.append(row)
            continue
        previous = existing.get((path, members[path], source_row))
        if previous and previous != {record["details"]["own_identity_sha256"]}:
            changed = True
            _note_history_admission(plan, [row["_source_row"]], "own_identity_conflict", [row], records)
            record.update(disposition="review" if legacy_guard else "unresolved", reason_code="own_identity_conflict",
                          record_key=feedback_import.record_key(path, members[path], source_row))
            if legacy_guard:
                record["details"]["review_reasons"] = "own_identity_conflict"
            else:
                record["details"].update(financial_effect="undetermined", validation_issues="own_identity_conflict")
            for field in ("own_identity_sha256", "own_identity_record"):
                record["details"].pop(field, None)
        else:
            kept.append(row)
    if not changed:
        return matched
    rows[:] = kept  # The parsed tuple and plan deliberately share this list.
    if plan["profile"] in feedback_import.CANCELLATION_PROFILES:
        feedback_import.refresh_stats(plan)
        stats.clear()
        stats.update(plan["stats"])
        stats["bad_examples"] = [{"row": f"包内记录 {record['record_no']}", "source_row": record["record_no"],
                                  "reason": record["reason_code"]}
                                 for record in plan["records"] if record["disposition"] in ("review", "unresolved")][:3]
        return matched
    counts, reasons, totals, directions = {}, {}, {}, {}
    for record in plan["records"]:
        disposition, reason = record["disposition"], record["reason_code"]
        counts[disposition] = counts.get(disposition, 0) + 1
        reasons[reason] = reasons.get(reason, 0) + 1
    with localcontext() as context:
        context.prec = 40
        for row in rows:
            currency = row["currency"]
            totals[currency] = totals.get(currency, Decimal("0.00")) + row["amount"]
            by_direction = directions.setdefault(currency, {"in": Decimal("0.00"), "out": Decimal("0.00")})
            direction = feedback_import.flow_direction(records[row["_source_row"]]["details"])
            by_direction[direction] += row["amount"]
    updated = plan["stats"]
    updated.update(ok=len(rows), reason_counts=reasons,
                   skipped=sum(counts.get(kind, 0) for kind in ("review", "unresolved", "non_monetary", "non_transaction")),
                   currency_totals={currency: format(amount, ".2f") for currency, amount in totals.items()},
                   currency_direction_totals={currency: {direction: format(amount, ".2f")
                                                         for direction, amount in values.items()}
                                              for currency, values in directions.items()})
    for kind in ("review", "unresolved", "non_monetary", "non_transaction", "auxiliary"):
        updated[kind] = counts.get(kind, 0)
    updated["bad_examples"] = [{"source_row": record["record_no"], "reason": record["reason_code"],
                                "member_path": record["member_path"], "member_row": record["source_row"]}
                               for record in plan["records"] if record["disposition"] in ("review", "unresolved")][:3]
    stats.clear()
    stats.update(updated)
    stats["bad_examples"] = [{"row": f"包内记录 {record['record_no']}", "source_row": record["record_no"],
                              "reason": record["reason_code"]}
                             for record in plan["records"] if record["disposition"] in ("review", "unresolved")][:3]
    return matched


def _note_history_admission(plan, numbers, basis, rows=(), records=None):
    """Record which rows this case's stored sources decided, and their money.

    Only called once history changed the plan, so a plan no stored source
    touches stays byte-identical for the preview cache.
    """
    noted = plan.setdefault(_HISTORY_ADMISSION, {})
    # One in-memory set and one forward pass: neither the staged rows nor
    # the staged records are probed once per row.
    wanted = set(numbers) - noted.keys()
    money = {row["_source_row"]: (str(row.get("amount")), row.get("currency") or "")
             for row in rows if row["_source_row"] in wanted}
    for number in sorted(wanted):
        record = records[number] if records is not None else plan["records"][number - 1]
        noted[number] = [record["member_path"], record["source_row"], basis, *money.get(number, ("", ""))]


def _history_admission(plan, spans=None):
    """The rows history decided, as closed record-number spans and one digest.

    The digest covers each row's source position, outcome, amount and
    currency. With spans, only the rows inside them are read.
    """
    noted = plan.get(_HISTORY_ADMISSION, {})
    numbers = sorted(noted)
    if spans is not None:
        # Spans are stored ascending and disjoint.
        starts = [first for first, _last in spans]
        numbers = [number for number in numbers
                   if (index := bisect_right(starts, number)) and number <= spans[index - 1][1]]
    if spans is None:
        spans = []
        for number in numbers:
            if spans and spans[-1][1] == number - 1:
                spans[-1][1] = number
            else:
                spans.append([number, number])
    digest = hashlib.sha256(_json([[number, *noted[number]] for number in numbers]).encode()).hexdigest()
    return {"spans": spans, "sha256": digest}


def _remember_history_admission(request, plan):
    # Stored even when history decided nothing: its absence marks a preview
    # that was never bound to this case's history.
    request[_HISTORY_ADMISSION] = _history_admission(plan)


def _repeated_beside(plan, rows, conflicting):
    """The rows left in ``rows`` that state the same money as a ``conflicting`` row of their own file.

    With that row gone nothing would show such a row for the repeated line it
    may be, and it would count as a payment of its own.
    """
    from app.import_staging import record_map
    records = record_map(plan)

    def stated(row):
        return (records[row["_source_row"]]["member_path"], importer._posting_key(row, default_currency="CNY"),
                row.get("self_account") or "", row.get("self_name") or "")

    held = {stated(row) for row in rows if row["_source_row"] in conflicting}
    return {row["_source_row"] for row in rows if row["_source_row"] not in conflicting and stated(row) in held}


def _table_history_conflicts(plan, rows, stats, conflicting, *, basis=table_import.HISTORY_CONFLICT_BASIS,
                             reason="同一来源已存在不同资金解释，本次未新增流水，防止重复累计", named=None):
    """Hold rows as unresolved; ``named`` gives some their own (reason code, text) instead of conflicting_field."""
    linked = plan.get(READING_HISTORY_LINKS) or {}
    if linked and conflicting and reason != table_import.READING_HISTORY_REASON:
        # A row an earlier structure reading registered as the same money is
        # that flow again (F75): only its text or balance differs.
        conflicting = {number for number in conflicting if number not in linked}
    if copies := plan.get(_REGISTERED_COPIES):
        # Read as its registered row is, whatever its flow states in another file's words.
        conflicting = set(conflicting).difference(copies)
    if not conflicting:
        return
    from . import import_posting_overlap
    if basis != import_posting_overlap.BASIS:  # Those holds were judged with every row in view.
        beside = _repeated_beside(plan, rows, conflicting).difference(plan.get(_REGISTERED_COPIES) or (), linked)
        conflicting = {*conflicting, *beside} if beside else conflicting
    _note_history_admission(plan, conflicting, basis, rows)
    for number in conflicting:
        code, text = (named or {}).get(number, ("conflicting_field", reason))
        record = plan["records"][number - 1]
        record.update(disposition="unresolved", reason_code=code)
        record["details"].pop("flow_sha256", None)
        record["details"].update(financial_effect="undetermined", validation_issues=code,
                                 counterparty_basis=basis,
                                 reason=text)
    from app.import_staging import StagedSequence
    if isinstance(rows, StagedSequence):
        rows.remove_numbers(conflicting)
    else:
        rows[:] = [row for row in rows if row["_source_row"] not in conflicting]
    if plan["profile"] in table_archive.CANCELLATION_PROFILES:
        from app import table_cancellations
        dependent = plan["_plan_store"].mapping() if plan.get("_plan_store") is not None else set()
        for pair in plan.get("cancellations", []):
            if pair["witness_record_no"] in conflicting:
                dependent.add(pair["original_record_no"])
        if dependent:
            _note_history_admission(plan, dependent, "cancellation_historical_conflict")
            table_cancellations.revoke_pairs(plan, dependent, reason="cancellation_historical_conflict")
        else:
            table_cancellations.refresh_stats(plan)
    else:
        table_import.refresh_stats(plan)
    stats.clear()
    stats.update(plan["stats"])
    stats["bad_examples"] = [{key: value for key, value in example.items() if key in ("row", "source_row", "reason")}
                             for example in stats["bad_examples"]]


def _ordinary_csv_member(profile, source, member):
    """The same closed text-CSV eligibility used by D01, never an Excel alias."""
    from app.table_cancellation_links import ordinary_csv_member
    return ordinary_csv_member(profile, source, member)


def _beside_registered_copies(case_id, plan, conflicting, excluded):
    """``conflicting`` without the rows an active source registered from these bytes with this very reading.

    Such a source joined a flow stated in another file's words (``T`` in a
    time): the file imported again joins it alike, instead of waiting.
    """
    if not conflicting:
        return conflicting
    links, conflicting = evidence_resolution.registered_copies(case_id, plan, set(conflicting), excluded)
    _join_registered_copies(plan, links)
    return conflicting


def _join_registered_copies(plan, links):
    if links:
        plan["_trial_occurrence_links"] = {**plan.get("_trial_occurrence_links", {}), **links}
        plan[_REGISTERED_COPIES] = sorted({*plan.get(_REGISTERED_COPIES, ()), *links})


def _counted_in(case_id, plan, numbers, sources):
    """Whether any of these rows, by its own path and physical row, is registered money of ``sources``."""
    from app.import_staging import record_map
    records = record_map(plan)
    places = {(records[number]["member_path"], records[number]["source_row"]) for number in numbers}
    cursor = db.con().execute("""select r.member_path,r.source_row from import_records r
        join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
        where r.case_id=? and r.source_id in (select unnest(?::varchar[]))""", [case_id, sorted(sources)])
    while batch := cursor.fetchmany(1024):
        if not places.isdisjoint(batch):
            return True
    return False


def _hold_same_bytes(case_id, plan, rows, stats, conflicting, excluded, reviewed):
    if conflicting and excluded and not reviewed and _counted_in(case_id, plan, conflicting, excluded):
        # An upgrade by itself never turns rows that counted into held ones; the user's own new preview shows them.
        raise ServiceError(409, "evidence_context_overlap", _errors["evidence_context_overlap"])
    _table_history_conflicts(plan, rows, stats, conflicting, basis=table_import.ARCHIVE_HISTORY_CONFLICT_BASIS)


def _bind_repeated_members(case_id, plan, rows, stats, excluded=(), reviewed=False):
    """One file put twice into an archive, each name stating another ledger, is one file: the later rows wait.

    A later copy that reads as the first is its repeat already
    (``import_posting_overlap``); folders of two declared institutions keep
    their own books.
    """
    from app.import_staging import record_map
    from .import_posting_overlap import _declared
    if plan["profile"] not in table_archive.SUPPORTED_PROFILES or not rows:
        return
    paths = {}
    for member in plan["members"]:
        if member.get("role", "table") in ("table", "transaction"):
            paths.setdefault(member["sha256"], []).append(member["member_path"])
    repeated = {path: digest for digest, found in paths.items() if len(found) > 1 for path in found}
    if not repeated:
        return
    records, first, conflicting = record_map(plan), {}, set()
    for row in rows:
        record = records[row["_source_row"]]
        if (digest := repeated.get(record["member_path"])) is None:
            continue
        scope = row.get("_occurrence_scope")
        stated = (importer._posting_key(row, default_currency="CNY"), row.get("self_account") or "", row.get("self_name") or "")
        key = digest, record["source_row"], scope if _declared(scope) else ""
        if first.setdefault(key, stated) != stated:
            conflicting.add(row["_source_row"])
    _hold_same_bytes(case_id, plan, rows, stats, conflicting, excluded, reviewed)


def _bind_same_bytes(case_id, plan, rows, stats, excluded=(), reviewed=False):
    """A file is known by its bytes: under another name or path each row is still the one an archive registered.

    A file met again under its own path, and a CSV imported alone, keep the
    rules below this one. Evidence archives and directories compare their
    occurrences and scopes instead (``reject_historical_overlap``,
    ``_bind_occurrence_history``).
    """
    from app.import_staging import record_map
    from .import_posting_overlap import _BY_ORIGINALS
    profile, archives = plan["profile"], table_archive.SUPPORTED_PROFILES
    if not rows or profile in evidence_resolution.OCCURRENCE_PROFILES or not (
            profile in archives or profile in table_import.SUPPORTED_PROFILES - _BY_ORIGINALS):
        return
    members = {member["member_path"]: member["sha256"] for member in plan["members"]}
    known = set(db.con().execute("""select distinct m.member_path,m.sha256
        from import_members m join import_sources s using(case_id,source_id)
        join import_source_operations op using(case_id,source_id)
        join import_records r using(case_id,source_id,member_path)
        join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
        where m.case_id=? and op.active and m.sha256 in (select unnest(?::varchar[]))
          and s.parser_version in (select unnest(?::varchar[])) and m.source_id not in (select unnest(?::varchar[]))""",
        [case_id, sorted(set(members.values())), sorted(archives), sorted(excluded)]).fetchall())
    digests = {digest for _path, digest in known}
    renamed = {path for path, digest in members.items() if digest in digests and (path, digest) not in known}
    if not renamed:
        return
    records = record_map(plan)
    asked = {row["_source_row"] for row in rows if records[row["_source_row"]]["member_path"] in renamed}
    links, conflicting = evidence_resolution.registered_copies(case_id, plan, asked, excluded, sources=archives, known=True)
    _join_registered_copies(plan, links)
    _hold_same_bytes(case_id, plan, rows, stats, conflicting, excluded, reviewed)


def _numbered_otherwise(read, registered):
    """Whether two ``(importer._row_key, own account, holder)`` of one physical row state the same clock, amount, currency
    and ends (docs/automatic-import.md) and another transaction number or holder."""
    from .import_posting_overlap import stated_trade_no
    if not isinstance(registered, tuple):
        return False
    (key, _, holder), (prior, _, prior_holder) = read, registered
    return all(key[at] == prior[at] for at in (1, 3, 6, 8, 10)) and (
        stated_trade_no({"trade_no": key[0]}) != stated_trade_no({"trade_no": prior[0]}) or holder != prior_holder)


def _bind_archive_header_history(case_id, plan, rows, stats, source, excluded=(), *, settling=False):
    # The history is read through a cursor on the shared connection, drained under the writers' lock.
    with db._lock:
        return _bind_archive_header_history_locked(case_id, plan, rows, stats, source, excluded, settling=settling)


def _bind_archive_header_history_locked(case_id, plan, rows, stats, source, excluded=(), *, settling=False):
    """Compare direct physical identities when archive-v4 has assessed them.

    Aggregate history once per identity. A plain CSV bridge does not make two
    different archive member paths equivalent, and no historical fact changes.
    A withdrawn source no longer holds a row, its held rows (invalid currency,
    ambiguous region header) included: withdraw, then upload again. A legacy
    source without an operation record keeps holding (active_support_sql).
    ``settling``: see ``_same_original_row``.
    """
    from app.table_cancellation_links import active_support_sql
    if not rows:
        return
    archive = plan["profile"] in table_archive.SUPPORTED_PROFILES
    members = {member["member_path"]: member for member in plan["members"]}
    ordinary = {path for path, member in members.items()
                if _ordinary_csv_member(plan["profile"], source, member)}
    if not archive and not ordinary:
        return
    fields = (*table_import.STORED_FLOW_FIELDS, "self_account", "self_name")
    def signature(row, default_currency=""):
        if settling:
            movement = _own_movement(row)
            return repr(movement if movement[4] else _reading_facts(row))
        return (importer._row_key(row, default_currency=default_currency),
                row.get("self_account") or "", row.get("self_name") or "")
    header_profiles = (table_archive.HEADER_PROFILE, table_archive.GUARDED_PROFILE, table_archive.PRECISE_PROFILE, table_archive.REFERENCE_ROLE_PROFILE, table_archive.OPTIONAL_REFERENCE_PROFILE, table_archive.TIME_ROLE_PROFILE, table_archive.ZONED_PROFILE, table_archive.SOURCE_CONTRACT_PROFILE, table_archive.SOURCE_TEXT_PROFILE, table_archive.BANK31_VARIANT_PROFILE, table_archive.SOURCE_LEDGER_PROFILE, table_archive.POSTING_PAIR_PROFILE, table_archive.AUXILIARY_SCOPE_PROFILE, table_archive.NATIVE_OBSERVATION_PROFILE, table_archive.UNORIENTED_PROFILE, table_archive.NATIVE31_PROFILE, table_archive.SOURCE_OBSERVATION_PROFILE, table_archive.AUXILIARY_ROWS_PROFILE, *table_archive.BANK_SOURCE_CSV_PROFILES)
    profiles = sorted(table_import.SUPPORTED_PROFILES | table_archive.SUPPORTED_PROFILES)
    digests = sorted({member["sha256"] for member in members.values()})
    cursor = db.con().execute(f"""
        select i.parser_version,i.filename,i.sheet,i.row_kind,i.sha256,
          r.member_path,m.sha256,m.role,m.encoding,r.source_row,r.disposition,r.reason_code,
          f.id,{','.join('f.' + field for field in fields)}
        from import_records r
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        join import_sources i on i.case_id=r.case_id and i.source_id=r.source_id
        left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        left join flows f on f.case_id=s.case_id and f.id=s.flow_id
        where r.case_id=? and i.row_kind=? and i.parser_version in ({','.join('?' for _ in profiles)})
          and m.sha256 in ({','.join('?' for _ in digests)})
          and (i.parser_version in ({','.join('?' for _ in header_profiles)}) or r.disposition in ('imported','duplicate') and f.id is not null)
          and {active_support_sql('i')}
        """ + (" and r.source_id not in (select unnest(?::varchar[]))" if excluded else ""),
        [case_id, table_import.ROW_KIND, *profiles, *digests, *header_profiles, *([sorted(excluded)] if excluded else [])])
    batch = cursor.fetchmany(1024)
    if not batch:
        return
    # Most new packages have no stored interpretations to compare. Only build
    # physical-position indexes when the same case has relevant history.
    store = plan.get("_plan_store")
    exact_wanted = store.mapping() if store is not None else {}
    for row in rows:
        record = plan["records"][row["_source_row"] - 1]
        path = record["member_path"]
        exact_wanted[path, members[path]["sha256"], record["source_row"]] = True
    bridge_wanted = store.mapping() if store is not None else {}
    for _path, digest, position in exact_wanted:
        bridge_wanted[digest, position] = True
    exact, bridge, v4_exact, v4_bridge, blocked_exact, blocked_bridge = [store.mapping() if store is not None else {} for _ in range(6)]
    different = "conflicting historical interpretations"
    while batch:
        for (profile, filename, sheet, row_kind, source_sha, path, digest, role, encoding,
             position, disposition, reason, fid, *facts) in batch:
            prior_archive = profile in table_archive.SUPPORTED_PROFILES
            prior_ordinary = _ordinary_csv_member(profile,
                {"filename": filename, "sheet": sheet, "row_kind": row_kind, "sha256": source_sha},
                {"member_path": path, "sha256": digest, "role": role, "encoding": encoding})
            if archive and prior_archive:
                key = (path, digest, position)
                if key not in exact_wanted:
                    continue
                history, presence, blocked = exact, v4_exact, blocked_exact
            elif prior_ordinary or ordinary and prior_archive:
                key = (digest, position)
                if key not in bridge_wanted:
                    continue
                history, presence, blocked = bridge, v4_bridge, blocked_bridge
            else:
                continue
            if profile in header_profiles:
                presence[key] = True
                if disposition == "unresolved" and reason in ("ambiguous_region_header", "invalid_currency"):
                    blocked[key] = True
            if fid is not None and disposition in ("imported", "duplicate"):
                value = signature(dict(zip(fields, facts)))
                history[key] = value if key not in history else history[key] if history[key] == value else different
        batch = cursor.fetchmany(1024)
    conflicting = store.mapping() if store is not None else set()
    for row in rows:
        number = row["_source_row"]
        record = plan["records"][number - 1]
        physical = (record["member_path"], members[record["member_path"]]["sha256"], record["source_row"])
        bridged = physical[1:]
        has_v4 = plan["profile"] in header_profiles or (physical in v4_exact if archive else bridged in v4_bridge)
        if not has_v4 and settling:
            continue
        value = signature(row, default_currency="CNY")
        if not has_v4:
            # Readings that compare no other fact here: one physical row under another number or holder is no second payment.
            if any(_numbered_otherwise(value, found) for found in (exact.get(physical), bridge.get(bridged))):
                conflicting.add(number)
            continue
        if (physical in blocked_exact or bridged in blocked_bridge
                or physical in exact and exact[physical] != value
                or bridged in bridge and bridge[bridged] != value):
            conflicting.add(number)
    conflicting = _beside_registered_copies(case_id, plan, conflicting, excluded)
    _table_history_conflicts(plan, rows, stats, conflicting, basis=table_import.ARCHIVE_HISTORY_CONFLICT_BASIS)


# Plan key: {record number: flow id} of rows an earlier structure reading
# registered as the same money with other text or balance (F75).
READING_HISTORY_LINKS = "_reading_history_links"


def _reading_facts(row):
    """The money facts a structure reading must agree on: time, amount, currency and both accounts."""
    from .import_posting_overlap import _key
    return _key({**row, "currency": importer._currency_or(row.get("currency"), "CNY")})


def _local_reading_sources(case_id, sources):
    """A portable journal is not custody of the original (F75)."""
    if not sources:
        return {}
    found = {}
    for session in db.q_raw("""
            select u.* from import_sessions u
            join import_sources i on i.case_id=u.case_id and i.source_id=u.import_id
                and i.sha256=u.sha256 and i.size_bytes=u.size_bytes and i.origin='upload'
            join import_source_operations o on o.case_id=i.case_id and o.source_id=i.source_id and o.active
            where u.case_id=? and u.stage='done' and u.source_state='retained'
              and u.import_id in (select unnest(?::varchar[]))""", [case_id, sorted(sources)]):
        try:
            _source(session)
        except ServiceError:
            continue
        found[session["import_id"]] = session
    return found


def _bind_reading_history(case_id, plan, rows, stats, excluded=()):
    """A row an earlier structure reading registered as other money is held (F75).

    When a member (path and digest) of this upload was registered by a source
    still active under another table structure reading (an earlier version,
    or none), other money, or a transaction where that source recorded a
    total, footer or other non-transaction line, is held under the existing
    history interception: withdraw the old source, then upload again.

    F75's exception for other text or balance belongs to the v1-v3
    sources it covered before v5. A new reader must not extend that
    exception to every preceding version: a manual remap of a v4 row
    could then link two different facts and make the case unrestorable.
    Even for v1-v3, a newly read v5 description cannot change the summary
    of a duplicate. A source without a recorded reading keeps every fact.
    ``excluded``: sources an upgrade re-read replaces (F44), never compared.
    """
    from app.table_cancellation_links import active_support_sql
    from .import_posting_overlap import historical_additions, HISTORY_HOLD
    structure = table_structure_reading
    if not rows or not plan.get(structure.PLAN_FLAG):
        return
    records = plan["records"]
    members = [(member["member_path"], member["sha256"]) for member in plan["members"]]
    wanted = ",".join("(?,?)" for _ in members)
    fields = (*table_import.STORED_FLOW_FIELDS, "self_account", "self_name")
    cursor = db.con().execute(f"""
        select r.member_path,r.source_row,r.source_id,json_extract_string(i.readings_json,'$.{structure.RECEIPT_KEY}'),f.id,
               {','.join('f.' + field for field in fields)}
        from import_records r
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        join (values {wanted}) wanted(member_path,sha256) on wanted.member_path=m.member_path and wanted.sha256=m.sha256
        join import_sources i on i.case_id=r.case_id and i.source_id=r.source_id
        left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        left join flows f on f.case_id=s.case_id and f.id=s.flow_id
        where r.case_id=? and (f.id is not null or r.disposition in ('non_transaction','auxiliary'))
          and coalesce(json_extract_string(i.readings_json,'$.{structure.RECEIPT_KEY}'),'')<>?
          and {active_support_sql('i')}
        """ + (" and r.source_id not in (select unnest(?::varchar[]))" if excluded else ""),
        [value for member in members for value in member] + [case_id, structure.POLICY]
        + ([sorted(excluded)] if excluded else []))
    batch = cursor.fetchmany(1024)
    if not batch:
        return
    store = plan.get("_plan_store")
    requested = store.mapping() if store is not None else {}
    for row in rows:
        record = records[row["_source_row"] - 1]
        requested[record["member_path"], record["source_row"]] = row
    conflicting = store.mapping() if store is not None else set()
    links = {}
    additions = store.mapping() if store is not None else {}
    sources = set()
    descriptions = structure.description_regions(plan)
    excluded_regions = set(descriptions) | {
        (entry["member_path"], entry["header_row"]) for entry in plan.get("mapping_evidence", ())
        if entry.get("basis") == "manual_override"}
    headers = {d["member_path"]: d.get("header_rows", ()) for d in plan["documents"]} if excluded_regions else {}
    named = {}
    summary_conflict = ("conflicting_field", "同一原行的摘要与已登记流水不同。请核对原件，本次未新增流水。")
    field_conflict = ("conflicting_field", "同一原行的规范字段与已登记流水不同。请核对原件，本次未新增流水。")
    while batch:
        for path, position, source_id, recorded, flow_id, *facts in batch:
            row = requested.get((path, position))
            if row is None:
                continue
            stored = dict(zip(fields, facts))
            if flow_id is None or _reading_facts(stored) != _reading_facts(row):
                conflicting.add(row["_source_row"])
                continue
            legacy = recorded in structure.POLICIES[:3]
            same_row = importer._row_key(stored) == importer._row_key(row, default_currency="CNY")
            if same_row and (not recorded or all((row.get(field) or "") == (stored.get(field) or "")
                                                 for field in ("self_account", "self_name"))):
                continue
            number = row["_source_row"]
            summary_changed = (row.get("summary") or "") != (stored.get("summary") or "")
            if legacy:
                index = bisect_right(headers.get(path, ()), position)
                region = (path, headers[path][index - 1]) if index else None
                extra = historical_additions(row, stored)
                if extra and links.get(number, flow_id) == flow_id and region not in excluded_regions:
                    links[number] = flow_id
                    sources.add(source_id)
                    copies = additions[number][0] if number in additions else {}
                    copies[source_id] = recorded
                    additions[number] = (copies, extra)
                    continue
                if not (summary_changed and region in descriptions):
                    plan.setdefault(HISTORY_HOLD, set()).add(number)
            conflicting.add(number)
            if recorded:
                records[number - 1]["details"].pop("source_ledger_evidence", None)
                named[number] = summary_conflict if summary_changed else field_conflict
        batch = cursor.fetchmany(1024)
    if links:
        local = _local_reading_sources(case_id, sources)
        links = {position: flow for position, flow in links.items() if position not in conflicting}
        for row in rows:
            number = row["_source_row"]
            if number in links:
                copies, extra = additions[number]
                source_id = min((src for src in copies if src in local),
                                key=lambda src: (local[src]["created_at"], src), default=None)
                record = records[number - 1]
                if source_id is None or not _adopt_recorded_reading(record, row, copies[source_id], extra):
                    record["details"].pop("source_ledger_evidence", None)
                    conflicting.add(number)
                    named[number] = field_conflict
                    plan.setdefault(HISTORY_HOLD, set()).add(number)
                    del links[number]
        plan[READING_HISTORY_LINKS] = links
        _note_history_admission(plan, links, "same_original_earlier_reading", rows)
    # An archive's held row carries the archive basis, as its other history
    # holds do; a package accepts the table basis on table sources only.
    basis = (table_import.ARCHIVE_HISTORY_CONFLICT_BASIS if plan["profile"] in table_archive.SUPPORTED_PROFILES
             else table_import.HISTORY_CONFLICT_BASIS)
    _table_history_conflicts(plan, rows, stats, conflicting, basis=basis, reason=table_import.READING_HISTORY_REASON, named=named)


def _adopt_recorded_reading(record, row, recorded, extra, *, policy=None):
    """One physical posting, one adopted fact set. Keep the original cells
    and the new reading's digest, without filling the older flow's blanks.
    The normal writer and package checks then compare all adopted fields.
    """
    details = record["details"]
    observed = table_import.flow_digest(row)
    if details.get("flow_sha256") != observed:
        raise import_validation.IntegrityError("historical observation changed")
    basis = json.loads(details.get(table_structure_reading.DETAIL_FIELD) or "{}")
    if policy:
        # Exporting an old journal happens outside its frozen parse context.
        basis.setdefault("policy", policy)
    basis["duplicate_support"] = {"reading": recorded, "not_adopted": sorted(extra), "observed_sha256": observed}
    note = table_structure_reading.detail(basis)
    if len(note.encode("utf-8")) > 1024:
        return False
    if encoded := details.get("source_ledger_evidence"):
        from app import source_ledger
        ledger = source_ledger.validate(encoded)
        if (ledger["kind"] != "financial" or table_import.flow_digest(ledger["row"]) != observed
                or any(ledger["row"][field] != (row.get(field) or "") for field in ("self_account", "self_name"))):
            raise import_validation.IntegrityError("historical source ledger changed")
        ledger["row"].update(extra)
        details["source_ledger_evidence"] = _json(ledger)
    row.update(extra)
    details.update(flow_sha256=table_import.flow_digest(row), table_structure_basis=note)
    return True


def _bind_occurrence_history(case_id, plan, rows, stats, excluded=(), *, settling=False):
    """The same physical occurrence read again with other facts is not a second payment.

    Review of 9874ead (high): a directory or evidence import keys its rows by
    their physical occurrence and their facts, so a row a newer reading reads
    differently (a summary formula's stored result for its text, say) would
    be booked again. A row whose occurrence already has an active flow with
    other facts is held as conflicting_field, as the single-file route holds
    a new interpretation of its row (_bind_table_history). ``excluded``:
    registered sources an upgrade re-read is about to replace; their rows
    are not met (upgrade_reread). ``settling``: see ``_same_original_row``.
    """
    if not rows or plan["profile"] not in evidence_resolution.OCCURRENCE_PROFILES:
        return
    digests = sorted({member["sha256"] for member in plan["members"]})
    if not digests:
        return
    fields = (*table_import.STORED_FLOW_FIELDS, "self_account", "self_name")
    profiles = sorted(evidence_resolution.OCCURRENCE_PROFILES)
    # A re-read excludes the source being replaced. Resolve surviving
    # members first, before touching any wide journal or transaction rows.
    members = db.con().execute("""
        select m.source_id,m.member_path,m.sha256
        from import_members m join import_sources i using(case_id,source_id)
        join import_source_operations op using(case_id,source_id)
        where m.case_id=? and op.active and m.sha256 in (select unnest(?::varchar[]))
          and i.parser_version in (select unnest(?::varchar[]))
        """ + (" and m.source_id not in (select unnest(?::varchar[]))" if excluded else ""),
        [case_id, digests, profiles, *([sorted(excluded)] if excluded else [])]).fetchall()
    by_source = {}
    for source, path, digest in members:
        by_source.setdefault(source, {})[path] = digest
    registered = {}
    for source, paths in by_source.items():
        cursor = db.con().execute(f"""
            with linked as materialized (
                select r.member_path,r.source_row,json_extract_string(r.details_json,'$.occurrence_scope') as scope,
                       f.flow_id
                from import_records r join flow_sources f
                  on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
                where r.case_id=? and r.source_id=? and r.disposition in ('imported','duplicate')
                  and r.member_path in (select unnest(?::varchar[]))
            )
            select l.member_path,l.source_row,l.scope,{','.join('v.' + field for field in fields)}
            from flows v join linked l on v.id=l.flow_id where v.case_id=?""",
            [case_id, source, list(paths), case_id])
        while batch := cursor.fetchmany(1024):
            for path, position, scope, *values in batch:
                stored = dict(zip(fields, values))
                key = evidence_resolution.occurrence_key(paths[path], position), scope or ""
                registered.setdefault(key, []).append(stored)
    if not registered:
        return
    conflicting = set()
    for row in rows:
        facts = registered.get((row.get("_occurrence_key"), row.get("_occurrence_scope") or ""))
        if facts is not None and not any(
                _same_original_row(stored, row) if settling else
                importer._row_key(stored) == importer._row_key(row, default_currency="CNY")
                and all((stored[field] or "") == (row.get(field) or "") for field in ("self_account", "self_name"))
                for stored in facts):
            conflicting.add(row["_source_row"])
    conflicting = _beside_registered_copies(case_id, plan, conflicting, excluded)
    _table_history_conflicts(plan, rows, stats, conflicting, basis=table_import.ARCHIVE_HISTORY_CONFLICT_BASIS)


def _own_movement(row):
    """What a row moves on its own account: time, amount, currency, account and side."""
    own = row.get("self_account") or ""
    return *_reading_facts(row)[:4], own, bool(own) and row.get("payer_account") == own


def _same_original_row(stored, row):
    """Whether two readings of one physical row state one movement of money of one own account.

    The row is then the posting it was registered as, whatever else its columns were read as (ruling of
    2026-12-24): ``held_rows`` books it under those facts. The other end may be another as well: a flow that two
    files state keeps the end of the first. A history check that comes before it (``settling``) leaves such a row
    to it, and the check after it holds what it could not settle.
    """
    mine, theirs = _own_movement(row), _own_movement(stored)
    return mine == theirs and (bool(mine[4]) or _reading_facts(stored) == _reading_facts(row))


def _bind_table_history(case_id, plan, rows, stats, matched, excluded=(), *, settling=False):
    """A new interpretation of the same physical row is not a second payment.

    Preserve v5-to-v5 advanced mappings. A role-aware assessment on either side
    requires exact historical facts; an old ready session cannot duplicate one.
    ``settling``: see ``_same_original_row``.
    """
    if not rows:
        return
    records = plan["records"]
    len(records)  # Preserve closed staged-record rejection without decoding.
    if not matched:
        return
    members = [(member["member_path"], member["sha256"]) for member in plan["members"]]
    wanted = ",".join("(?,?)" for _ in members)
    fields = (*table_import.STORED_FLOW_FIELDS, "self_account")
    role_profiles = sorted(table_import.ROLE_PROFILES)
    roles = ",".join("?" for _ in role_profiles)
    cursor = db.con().execute(f"""
        select r.member_path,r.source_row,{','.join('f.' + field for field in fields)}
        from import_records r
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        join (values {wanted}) wanted(member_path,sha256) on wanted.member_path=m.member_path and wanted.sha256=m.sha256
        join import_sources i on i.case_id=r.case_id and i.source_id=r.source_id
        join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        join flows f on f.case_id=s.case_id and f.id=s.flow_id
        where r.case_id=? and (? in ({roles}) or i.parser_version in ({roles}))
        """ + (" and r.source_id not in (select unnest(?::varchar[]))" if excluded else ""),
        [value for member in members for value in member]
        + [case_id, plan["profile"], *role_profiles, *role_profiles, *([sorted(excluded)] if excluded else [])])
    batch = cursor.fetchmany(1024)
    if not batch:
        return
    store = plan.get("_plan_store")
    requested = store.mapping() if store is not None else {}
    for row in rows:
        record = records[row["_source_row"] - 1]
        requested[record["member_path"], record["source_row"]] = row
    conflicting = store.mapping() if store is not None else set()
    while batch:
        for path, position, *facts in batch:
            row, stored = requested.get((path, position)), dict(zip(fields, facts))
            if row is not None and importer._row_key(stored) != importer._row_key(row, default_currency="CNY") and not (
                    settling and _same_original_row(stored, row)):
                conflicting.add(row["_source_row"])
        batch = cursor.fetchmany(1024)
    conflicting = _beside_registered_copies(case_id, plan, conflicting, excluded)
    _table_history_conflicts(plan, rows, stats, conflicting)


def _bind_stored_cancellation_history(case_id, plan, rows, stats, source, excluded=()):
    """An old ready interpretation cannot add conflicting v4 original/negative facts."""
    from app import table_cancellation_links, table_cancellations
    members = {member["member_path"]: member for member in plan["members"]}
    ordinary = any(_ordinary_csv_member(plan["profile"], source, member) for member in members.values())
    archive = plan["profile"] in table_archive.SUPPORTED_PROFILES
    if not rows:
        return
    # A standalone CSV can be renamed. Inside an archive both the path
    # and the digest must match before a historical proof can apply.
    identities = {(None if ordinary else path, member["sha256"]) for path, member in members.items()}
    store = plan.get("_plan_store")
    expected = store.mapping() if store is not None else {}
    cursor = db.con().execute(f"""with recursive {table_cancellation_links.ctes(scoped=True)}
            select member_path,sha256,original_row,cancellation_row,original_details from a02_valid"""
            + (" where proof_source_id not in (select unnest(?::varchar[]))" if excluded else ""),
            [case_id, *([sorted(excluded)] if excluded else [])]) if ordinary or archive else None
    while proofs := cursor.fetchmany(1024) if cursor else ():
        for path, digest, original_row, cancellation_row, details in proofs:
            identity = (None if ordinary else path, digest)
            if identity not in identities:
                continue
            notes = json.loads(details)
            original = (*identity, original_row)
            values = expected.get(original, set())
            values.add((notes.get("flow_sha256"), notes.get("cancellation_own_account_sha256"), notes.get("cancellation_own_name_sha256")))
            expected[original] = values
            cancelled = (*identity, cancellation_row)
            values = expected.get(cancelled, set())
            values.add(None)
            expected[cancelled] = values
    # A pair the amount-sign reading keeps out of the totals is as much a stored fact as a strict one: another
    # reading of the same file never adds one of its rows.
    kept_out = {(digest, row) for digest, row in db.con().execute(f"""
        select m.sha256,r.source_row from import_records r
        join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        where r.case_id=? and r.reason_code='reversal_pair' and m.sha256 in (select unnest(?::varchar[]))
          and {table_cancellation_links.active_support_sql('p')}
          {"and r.source_id not in (select unnest(?::varchar[]))" if excluded else ""}""",
        [case_id, sorted({member["sha256"] for member in members.values()}),
         *([sorted(excluded)] if excluded else [])]).fetchall()}
    if not expected and not kept_out:
        return
    conflicting = store.mapping() if store is not None else set()
    for row in rows:
        record = plan["records"][row["_source_row"] - 1]
        member = members[record["member_path"]]
        if (member["sha256"], record["source_row"]) in kept_out:
            conflicting.add(record["record_no"])
            continue
        key = (None if ordinary else record["member_path"], member["sha256"], record["source_row"])
        proofs = expected.get(key)
        if not proofs:
            continue
        actual = (table_import.flow_digest(row), table_cancellations.hash_value(row.get("self_account") or ""),
                  table_cancellations.hash_value(row.get("self_name") or ""))
        if any(value != actual for value in proofs):
            conflicting.add(record["record_no"])
    _table_history_conflicts(plan, rows, stats, conflicting, basis=table_import.ARCHIVE_HISTORY_CONFLICT_BASIS)


def _cancellation_history_batches(case_id, positions, excluded, fields):
    """Bound the wide history join to the requested physical proof rows."""
    from app import table_cancellation_links
    pending = iter(positions)
    while page := list(islice(pending, 4096)):
        # A standalone CSV can match an archive under another name. Use the
        # digest and physical row here; the caller still checks path and role.
        cursor = db.con().execute(f"""with wanted as (
                select unnest(?::varchar[]) digest, unnest(?::bigint[]) source_row
            ), history as materialized (
                select r.case_id,r.source_id,r.record_no,i.parser_version,i.filename,i.sheet,i.row_kind,
                    i.sha256 source_sha,r.member_path,m.sha256 digest,m.role,m.encoding,r.source_row,r.disposition,
                    ({table_cancellation_links.conflict_sql('i', 'r')}) validation_conflict,
                    json_extract_string(r.details_json,'$.source_ledger_evidence') historical_ledger
                from import_records r
                join import_sources i on i.case_id=r.case_id and i.source_id=r.source_id
                join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
                join wanted w on w.digest=m.sha256 and w.source_row=r.source_row
                where r.case_id=? {"and r.source_id not in (select unnest(?::varchar[]))" if excluded else ""}
            ), linked as materialized (
                select h.*,s.flow_id from history h
                left join flow_sources s on s.case_id=h.case_id and s.source_id=h.source_id and s.source_row=h.record_no
            ), facts as materialized (
                select f.case_id,f.id,{','.join('f.' + field for field in fields)} from flows f
                join (select distinct case_id,flow_id from linked) k on k.case_id=f.case_id and k.flow_id=f.id
            )
            select h.parser_version,h.filename,h.sheet,h.row_kind,h.source_sha,
                h.member_path,h.digest,h.role,h.encoding,h.source_row,h.disposition,h.validation_conflict,
                h.flow_id,f.id,f.amount<=0 and exists(select 1 from source_ledger_index l
                    where l.case_id=f.case_id and l.flow_id=f.id) ledger_observation,
                h.historical_ledger,{','.join('f.' + field for field in fields)}
            from linked h left join facts f on f.case_id=h.case_id and f.id=h.flow_id""",
            [[digest for digest, _ in page], [row for _, row in page], case_id, *([sorted(excluded)] if excluded else [])])
        while batch := cursor.fetchmany(1024):
            yield batch


def _bind_shared_cancellation_plan_history(case_id, plan, stats, excluded=()):
    """Recheck all three proof positions against direct actual history before write."""
    from app import table_cancellations
    from app.import_staging import record_map
    records = record_map(plan)
    members = {member["member_path"]: member["sha256"] for member in plan["members"]}
    exact, bridge = {}, {}
    for pair in plan["cancellations"]:
        for role, field in (("original", "original_record_no"), ("cancellation", "cancellation_record_no"),
                            ("witness", "witness_record_no")):
            record = records[pair[field]]
            position = (record["member_path"], members[record["member_path"]], record["source_row"])
            item = (pair["original_record_no"], role, record["details"])
            exact.setdefault(position, []).append(item)
            bridge.setdefault(position[1:], []).append(item)
    fields = (*table_import.STORED_FLOW_FIELDS, "self_account", "self_name")
    conflicting = set()
    for batch in _cancellation_history_batches(case_id, bridge, excluded, fields):
        for (profile, filename, sheet, row_kind, source_sha, path, digest, member_role, encoding,
             position, disposition, conflict, linked_id, fid, ledger_observation, historical_ledger, *facts) in batch:
            source = {"filename": filename, "sheet": sheet, "row_kind": row_kind, "sha256": source_sha}
            member = {"member_path": path, "sha256": digest, "role": member_role, "encoding": encoding}
            candidates = (bridge.get((digest, position), []) if _ordinary_csv_member(profile, source, member)
                          else exact.get((path, digest, position), []))
            actual = dict(zip(fields, facts)) if fid is not None else None
            for original, role, notes in candidates:
                invalid = conflict or linked_id is not None and fid is None or disposition in ("imported", "duplicate") and fid is None
                if actual is not None:
                    ledger_witness = ledger_observation and (role == "cancellation" or role == "witness"
                        and notes.get("cancellation_quality") in {"valid_zero", "negative_only"})
                    snapshot_value = notes.get("source_ledger_evidence") or historical_ledger
                    if ledger_witness and snapshot_value:
                        from app import source_ledger
                        snapshot = source_ledger.validate(snapshot_value)
                        invalid = invalid or snapshot["kind"] != "ledger" or table_import.flow_digest(actual) != table_import.flow_digest(snapshot["row"])
                        invalid = invalid or snapshot["signed_amount"] != notes.get("cancellation_amount")
                        invalid = invalid or snapshot["row"]["balance"] != notes.get("cancellation_balance")
                        invalid = invalid or snapshot["direction"] != notes.get("cancellation_direction")
                        invalid = invalid or snapshot["row"]["currency"] != notes.get("cancellation_currency")
                        invalid = invalid or dt.datetime.fromisoformat(snapshot["row"]["trade_time"]) != dt.datetime.fromisoformat(notes["cancellation_time"])
                    else:
                        invalid = invalid or role == "cancellation" or role == "witness" and notes.get("cancellation_quality") != "accepted"
                        invalid = invalid or table_import.flow_digest(actual) != notes.get("flow_sha256")
                    invalid = invalid or any(table_cancellations.hash_value(actual.get(field) or "") != notes.get(note)
                        for field, note in (("self_account", "cancellation_own_account_sha256"),
                                            ("self_name", "cancellation_own_name_sha256")))
                if invalid:
                    conflicting.add(original)
    if conflicting:
        _note_history_admission(plan, conflicting, "cancellation_historical_conflict")
        table_cancellations.revoke_pairs(plan, conflicting, reason="cancellation_historical_conflict")
        stats.clear()
        stats.update(plan["stats"])


@_reads_as_written
def _bind_table_plan(case_id, parsed, *, source=None, retained_holds=(), retained_reasons=None, commit=False, excluded_sources=(),
                     preview_changes=None, check_repeat_v2=False, reviewed=False):
    plan = parsed[0].attrs.get("table_plan")
    if plan is not None and plan["profile"] in _PDF_PROFILES:
        return
    store = plan.get("_plan_store") if plan is not None else None
    # The preview compared these rows with one another and with an empty case. Where the plan is proven to be the same and
    # the case is still empty, the same comparison would say the same.
    met_nothing = False
    if commit and store is not None and store.met_nothing and not (excluded_sources or retained_holds or retained_reasons or reviewed):
        from .import_posting_overlap import anything_booked
        met_nothing = not anything_booked(case_id) and import_preview_cache.unchanged(parsed)
    with store.working_maps() if store is not None and case_id is not None else nullcontext():
        matched = _bind_table_plan_history(case_id, parsed, source=source, excluded_sources=excluded_sources, reviewed=reviewed)
        if (case_id is not None and plan is not None
                and plan["profile"] in table_import.SUPPORTED_PROFILES | table_archive.SUPPORTED_PROFILES):
            from . import import_posting_overlap
            rows, stats = parsed[4:6]
            if preview_changes is not None and not plan.get(_HISTORY_ADMISSION):
                preview_changes.enter_context(store.preview_holds(plan, stats))
            fresh = import_posting_overlap.held_rows(case_id, plan, rows, source, _source, commit=commit,
                                                     excluded=excluded_sources, check_repeat_v2=check_repeat_v2,
                                                     met_nothing=met_nothing)
            nothing = isinstance(fresh, import_posting_overlap.NothingMet) and not fresh.booked
            met = fresh
            if answered := import_posting_overlap.answered_otherwise(case_id, plan, rows, excluded_sources) - fresh:
                fresh = fresh | answered
                plan.setdefault(import_posting_overlap.HOLD_REASONS, {}).update(dict.fromkeys(answered, import_posting_overlap.ANSWERED_REASON))
            plan.pop(import_posting_overlap.BALANCED_HERE, None)
            if not met_nothing and (balanced := import_posting_overlap.balanced_otherwise(
                    case_id, plan, rows, excluded_sources, fresh | set(retained_holds), met)):
                fresh = fresh | set(balanced)
                plan.setdefault(import_posting_overlap.HOLD_REASONS, {}).update(balanced)
            if commit:
                # What this reading holds by itself, before a frozen preview's
                # holds join it: the re-preview gate compares the two readings
                # (item 2). Only the commit reads it; a preview's plan stays as
                # the preview cache stamped it.
                plan[import_posting_overlap.FRESH_HOLD] = sorted(fresh)
            elif store is not None:
                store.met_nothing = nothing and met.edits == store.edits and not fresh and not plan.get(import_posting_overlap.BALANCED_HERE)
            holds = fresh | set(retained_holds)
            reasons = {number: code for number, code in (retained_reasons or {}).items() if number in holds - fresh}
            if reasons:    # Held by the preview alone: for the reason it showed.
                plan[import_posting_overlap.HOLD_REASONS] = {**plan.get(import_posting_overlap.HOLD_REASONS, {}), **reasons}
            if holds:
                plan[import_posting_overlap.HOLD] = sorted(holds)
                for number in holds.difference(plan.get(READING_HISTORY_LINKS, ())):
                    plan["records"][number - 1]["details"].pop("source_ledger_evidence", None)
                reason = ("有原币额、原交易时钟和收付两端相同的原行，原行同异待核。已保留原格。"
                          if plan["profile"] in table_import.CSV_DIRECT_ORIGINAL_PROFILES else
                          "本案已有可比原行，来源范围或原行同异待核。原件已保留，本行不新增资金。")
                # A hold the overlap check names (a registered row without
                # number evidence, an original that no longer decodes) keeps
                # its own reason: no field is in conflict.
                named = {number: (code, import_posting_overlap.HOLD_TEXTS[code])
                         for number, code in plan.get(import_posting_overlap.HOLD_REASONS, {}).items() if number in holds}
                _table_history_conflicts(plan, rows, stats, holds, basis=import_posting_overlap.BASIS, reason=reason,
                                         named=named)
            if matched:
                _bind_archive_header_history(case_id, plan, rows, stats, source, excluded_sources)
                _bind_occurrence_history(case_id, plan, rows, stats, excluded_sources)
                if plan["profile"] in table_import.SUPPORTED_PROFILES:
                    _bind_table_history(case_id, plan, rows, stats, matched, excluded_sources)
            for number,note in plan.get("_card_conflict_notes",{}).items():
                if number in holds:
                    details=plan["records"][number-1]["details"]
                    details["reason"]=details.get("reason","")+" "+note
            for number,(note,anchor,certified) in plan.get("_card_review_notes",{}).items():
                # A separate historic conflict or a previously frozen hold
                # takes priority over this intra-table interpretation.
                if anchor in holds or any(pos in holds for pos in certified):
                    continue
                details=plan["records"][number-1]["details"]
                previous=details.get("reason","")
                if note not in previous:
                    details["reason"]=(previous+" "+note).strip()
        return matched


def _legacy_table_ready_session(profile, session):
    """A table ready session from the legacy v4 parser must be re-previewed.

    That parser never checked an amount heading's unit or the currency
    column's role ("金额(万元)" 1.5 would be written as 1.50).
    """
    return profile == importer.PARSER_VERSION and session["suffix"] in {".csv", ".tsv", ".txt", ".xlsx", ".xls"}


def _remember_posting_overlap(request, plan):
    from .import_posting_overlap import ANSWERED_REASON, BALANCED_HERE, BALANCED_REASON, HOLD, HOLD_REASONS
    for key in (HOLD, HOLD_REASONS, BALANCED_HERE):
        request.pop(key, None)
    if plan and plan.get(HOLD):
        request[HOLD] = plan[HOLD]
        if named := {str(number): code for number, code in plan.get(HOLD_REASONS, {}).items()
                     if code in (ANSWERED_REASON, BALANCED_REASON)}:
            request[HOLD_REASONS] = named
        if plan.get(BALANCED_HERE):
            request[BALANCED_HERE] = True
    # The rows the same-ledger repeat reading (I7) wrote as repeats in this
    # preview: the confirmation must read the same (_refuse_same_ledger_repeats).
    request.pop(same_ledger_repeat.SESSION_KEY, None)
    if plan is not None:
        request[same_ledger_repeat.SESSION_KEY] = same_ledger_repeat.shown(plan)


# Plan key: the rows of this upload written as the registered rows they repeat byte for byte.
_REGISTERED_COPIES = "_registered_copies"


def _bind_table_plan_history(case_id, parsed, *, source=None, excluded_sources=(), reviewed=False):
    """Bind cancellation evidence to every stored interpretation of its original.

    A physical source occurrence can have several historical mappings. None of
    those facts or receipts is rewritten when a newer parser excludes money.
    """
    frame, _sheet, _mode, _mapping, rows, stats = parsed
    plan = frame.attrs.get("table_plan")
    if case_id is None or plan is None:
        return None
    if links := evidence_resolution.trial_occurrence_links(case_id, plan):
        plan["_trial_occurrence_links"] = links
    else:
        plan.pop("_trial_occurrence_links", None)
    copied = evidence_resolution.reject_historical_overlap(case_id, plan, excluded_sources)
    plan.pop(_REGISTERED_COPIES, None)
    if copied:
        # A file this case already imported adds nothing; the other files go on.
        links, conflicting = evidence_resolution.registered_copies(case_id, plan, copied, excluded_sources)
        _join_registered_copies(plan, links)
        _hold_same_bytes(case_id, plan, rows, stats, conflicting, excluded_sources, reviewed)
    # Check again in the commit transaction. Only the same-original checks
    # below can be skipped; the caller still compares cross-file postings.
    matched = _matching_member_digests(case_id, plan)
    plan.pop(evidence_resolution.MEMBER_REPEATS, None)
    if matched:
        if repeats := evidence_resolution.repeated_members(case_id, plan, excluded_sources):
            plan[evidence_resolution.MEMBER_REPEATS] = repeats
        # A row an earlier structure reading registered differently names
        # its own remedy (withdraw the old source), ahead of the generic hold.
        _bind_reading_history(case_id, plan, rows, stats, excluded_sources)
        _bind_same_bytes(case_id, plan, rows, stats, excluded_sources, reviewed)
        settling = plan["profile"] in table_import.SUPPORTED_PROFILES | table_archive.SUPPORTED_PROFILES
        _bind_archive_header_history(case_id, plan, rows, stats, source, excluded_sources, settling=settling)
        _bind_stored_cancellation_history(case_id, plan, rows, stats, source, excluded_sources)
        _bind_occurrence_history(case_id, plan, rows, stats, excluded_sources, settling=settling)
    # After the case's own history: the copy it registered stands, wherever it lies in the archive.
    _bind_repeated_members(case_id, plan, rows, stats, excluded_sources, reviewed)
    if plan["profile"] in table_import.SUPPORTED_PROFILES:
        _bind_table_history(case_id, plan, rows, stats, matched, excluded_sources, settling=True)
        return matched
    if not matched or plan["profile"] not in table_archive.CANCELLATION_PROFILES or not plan.get("cancelled_rows"):
        return matched
    from app import table_cancellations
    if (plan["profile"] in table_import.AUXILIARY_SCOPE_PROFILES or plan["profile"] in (table_archive.HEADER_PROFILE, table_archive.GUARDED_PROFILE, table_archive.PRECISE_PROFILE, table_archive.REFERENCE_ROLE_PROFILE, table_archive.OPTIONAL_REFERENCE_PROFILE, table_archive.TIME_ROLE_PROFILE, table_archive.ZONED_PROFILE, table_archive.SOURCE_CONTRACT_PROFILE, table_archive.SOURCE_TEXT_PROFILE, table_archive.BANK31_VARIANT_PROFILE, table_archive.SOURCE_LEDGER_PROFILE, table_archive.POSTING_PAIR_PROFILE)):
        _bind_shared_cancellation_plan_history(case_id, plan, stats, excluded_sources)
        return matched
    from app.import_staging import record_map
    records = record_map(plan)
    members = {member["member_path"]: member["sha256"] for member in plan["members"]}
    store = plan.get("_plan_store")
    requested = store.mapping() if store is not None else {}
    for row in plan["cancelled_rows"]:
        record = records[row["_source_row"]]
        requested[record["member_path"], members[record["member_path"]], record["source_row"]] = (row["_source_row"], row)
    for pair in plan.get("cancellations", []):
        record = records[pair["cancellation_record_no"]]
        requested[(record["member_path"], members[record["member_path"]], record["source_row"])] = (pair["original_record_no"], None)
    wanted_members = sorted({(path, digest) for path, digest, _row in requested})
    wanted = ",".join("(?,?)" for _ in wanted_members)
    fields = (*table_import.STORED_FLOW_FIELDS, "self_account", "self_name")
    conflicting = store.mapping() if store is not None else set()
    cursor = db.con().execute(f"""
            select r.member_path,m.sha256,r.source_row,{','.join('f.' + key for key in fields)}
            from import_records r
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id
              and m.member_path=r.member_path
            join (values {wanted}) wanted(member_path,sha256)
              on wanted.member_path=m.member_path and wanted.sha256=m.sha256
            join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            join flows f on f.case_id=s.case_id and f.id=s.flow_id
            where r.case_id=?
            """, [value for member in wanted_members for value in member] + [case_id])
    while batch := cursor.fetchmany(1024):
        for path, digest, position, *facts in batch:
            physical = (path, digest, position)
            if physical not in requested:
                continue
            original_no, row = requested[physical]
            previous = dict(zip(fields, facts))
            if (row is None or importer._row_key(previous) != importer._row_key(row)
                    or any((previous.get(key) or "") != (row.get(key) or "") for key in ("self_account", "self_name"))):
                conflicting.add(original_no)
    if conflicting:
        _note_history_admission(plan, conflicting, "cancellation_historical_conflict")
        table_cancellations.revoke_pairs(plan, conflicting, reason="cancellation_historical_conflict")
        stats.clear()
        stats.update(plan["stats"])
    return matched


def _preview_result(session, parsed, legacy=False, *, preserve_staging=False):
    from app.import_staging import record_map
    frame, _sheet, mode, mapping, rows, stats = parsed
    result = {"import_id": session["import_id"], "filename": session["filename"],
              "columns": list(frame.columns), "mode": mode, "mapping": mapping,
              "stats": stats, "preview": [preview_flow(row) for row in rows[:8]],
              "self_accounts_in_file": _accounts(rows)}
    plan = frame.attrs.get("feedback_plan")
    if plan is not None:
        result["feedback"] = _feedback_summary(plan)
        positions = record_map(plan)
        for preview, row in zip(result["preview"], rows):
            record = positions[row["_source_row"]]
            preview.update(source_member=record["member_path"], source_row=record["source_row"],
                           source_record_no=record["record_no"])
    table_plan = frame.attrs.get("table_plan")
    if table_plan is not None:
        result["table_summary"] = _table_summary(table_plan, session.get("filename"))
        request = json.loads(session.get("request_json") or "{}")
        result["reference_policy"] = request.get("reference_policy")
        result["reference_policy_basis"] = request.get("reference_policy_basis")
        if request.get(_REFERENCE_COLUMNS_TRIAL) and result["reference_policy_basis"] == _REFERENCE_MODEL_BASIS:
            result["layout_model_assisted"] = True
        regions = {}
        for entry in table_plan["mapping_evidence"]:
            if entry["field"] == "trade_no" or result["reference_policy"] is not None and entry["field"] == "voucher_reference":
                regions.setdefault((entry["member_path"], entry["header_row"]), set()).add(table_import._norm(entry["column"]))
        result["reference_policy_available"] = (not legacy and table_plan["profile"] in table_import.VOUCHER_REFERENCE_PROFILES
            and any("交易流水号" in names and names & {"凭证号", "凭证编号"} for names in regions.values()))
        positions = record_map(table_plan)
        for preview, row in zip(result["preview"], rows):
            record = positions[row["_source_row"]]
            preview.update(source_member=record["member_path"], source_row=record["source_row"],
                           source_record_no=record["record_no"])
        _preview_midnights(result["preview"], rows, positions)
    if table_plan is not None or plan is not None:
        active_plan = table_plan or plan
        if active_plan["profile"] in evidence_resolution.OCCURRENCE_PROFILES and not preserve_staging:
            # All preview samples/counts are captured. Identity replay needs
            # the complete journal, not another copy of financial staging.
            # Commit independently reparses the retained original.
            rows.clear()
            active_plan.get("cancelled_rows", []).clear()
        result["resolution"] = evidence_resolution.preview(active_plan)
    if not legacy:
        result["case_id"] = str(session["case_id"])
        if _CONFIRMED_LAYOUT in json.loads(session.get("request_json") or "{}"):
            result["layout_applied"] = True
    # Detach only the response metadata, never the parser's full rows/staging.
    # In-process callers must not mutate a sealed plan through this result.
    return deepcopy(result)


def _preview_midnights(previews, rows, positions):
    """time_precision.show_midnights for the rows of a preview, before their table is in the case.

    Another clock of their column is looked for among the first thousand rows; past them the day stands alone."""
    def locator(row):
        details = positions[row["_source_row"]]["details"]
        return {"time_evidence": details.get("source_time_evidence"),
                "time_evidence_limited": details.get("source_time_evidence_limited")}

    def table(row):
        record = positions[row["_source_row"]]
        return record["member_path"], record["details"].get("sheet")

    def bare(row):
        stamp = transaction_time.text(row.get("trade_time"))
        return row.get("trade_time_utc") is None and transaction_time.written(stamp) != stamp
    waiting = {}
    for preview, row in zip(previews, rows):
        for column in time_precision.midnight_columns(locator(row)) if bare(row) else ():
            waiting.setdefault((*table(row), column), []).append(preview)
    for row in islice(rows, 1000) if waiting else ():
        if row.get("trade_time") is None or bare(row):
            continue
        for column in time_precision.other_clock_columns(locator(row)):
            for preview in waiting.pop((*table(row), column), ()):
                preview["written_midnights"] = [preview["trade_time"][:10]]
        if not waiting:
            return


def _table_summary(plan, filename=None):
    from app.import_staging import StagedSequence
    stats = plan["stats"]
    records = plan["records"]
    unresolved = (records.select(disposition="unresolved") if isinstance(records, StagedSequence)
                  else (record for record in records if record["disposition"] == "unresolved"))
    if scope := plan.get("_posting_selected_results"):
        unresolved = (rec for rec in unresolved if str(rec["source_row"]) in scope)
    # Retained members that were not read: unreadable ones with their own
    # reason, and those of a format not yet supported.
    attachments = {member["member_path"] for member in plan["members"] if member["role"] == "attachment"}
    # The list reads plainly; the reader's own message stays as the detail.
    failures, kept = [], 0
    for record in ((plan["records"].select(disposition="unresolved") if isinstance(plan["records"], StagedSequence)
                    else plan["records"]) if attachments else ()):
        if record["member_path"] in attachments and record["reason_code"] in {table_archive.UNREADABLE_REASON, "unsupported_attachment"}:
            detail = (record["details"]["reason"] if record["reason_code"] == table_archive.UNREADABLE_REASON
                      else table_archive.UNADAPTED_MEMBER_REASON)
            reason = table_archive.plain_member_reason(detail)
            failures.append({"member_path": record["member_path"], "reason": reason, "rows": 1,
                             **({"detail": detail} if detail != reason else {})})
            kept += table_archive.member_kept(detail)
    # A sheet, or a text table of an archive, without a header the ordinary rules
    # recognise, whose rows were all left as an unknown table, is listed as not imported.
    headerless = {document["member_path"]: document for document in plan["documents"]
                  if "role" not in document and document.get("header_row") is None
                  and (document.get("sheet") or table_archive.archived_text(document, filename))}
    # Tables of a file or sheet whose own heading the rules do not know: their rows wait, and the list says where. One that
    # stands beside a table that was read is named by its columns, whether the row it shares counts or not.
    regions = {}
    beside = {(path, line): columns for path, line, *columns in plan.get(table_import.table_structure_reading.BESIDE, ())}
    if beside or stats["reason_counts"].get("ambiguous_region_header"):
        for record in (records.select(disposition="unresolved") if isinstance(records, StagedSequence) and not beside else records):
            waits = record["reason_code"] == "ambiguous_region_header"
            columns = beside.get((record["member_path"], int(record["source_row"]))) if beside and (
                waits or record["disposition"] == "accepted") else None
            if waits or columns:
                found = regions.setdefault((record["member_path"], *(columns or ())), {
                    "member_path": record["member_path"], "source_row": int(record["source_row"]), "rows": 0,
                    **({"columns": [column + 1 for column in columns]} if columns else {})})
                found["rows"] += 1
    # Rows counted with a question attached (a total its rows do not make, F75).
    questions = plan.get(table_import.table_structure_reading.TOTAL_QUESTION_COUNT, 0)
    question_counts = {table_import.table_structure_reading.TOTAL_QUESTION_FIELD: questions} if questions else {}
    # Counted rows a same-class identity column or the balance alert marks
    # (I1): counted while parsing, per member of an archive; the journal is
    # never read again for them.
    question_counts.update({field: count for field, count in
                            (plan.get(identity_reading.QUESTION_COUNTS) or {}).items() if count})
    if headerless:
        counts = dict.fromkeys(headerless, 0)
        for record in plan["records"]:
            if record["member_path"] in headerless:
                if record["reason_code"] != "unknown_table":
                    headerless.pop(record["member_path"])
                else:
                    counts[record["member_path"]] += 1
        for path, document in headerless.items():
            workbook = table_import.archive_workbook_path(path) or filename or "工作簿"
            failures.append({"member_path": path, "rows": counts[path],
                             "reason": table_archive.headerless_sheet_reason(workbook, document["sheet"] and int(path[-4:]), document["sheet"],
                                 money_missing=table_import.HEADING_WITHOUT_MONEY in document)})
            kept += 1
    return {"profile": plan["profile"], "record_total": len(plan["records"]),
            "accepted": len(plan["rows"]),
            "cancelled": stats.get("cancelled", 0), "excluded_flows": 0, "effective_added": None,
            **{key: stats[key] for key in ("unresolved", "non_monetary", "non_transaction", "auxiliary", "reason_counts", "currency_totals")},
            # Absent where nothing was counted, and from a preview kept before it was stated.
            **({"currency_direction_totals": stats["currency_direction_totals"]} if stats.get("currency_direction_totals") else {}),
            "members": plan["members"], "documents": plan["documents"],
            # Absent when there is none, as in the v1 receipt, so the stored
            # legacy receipt and its v1 reading stay the same document.
            **({"column_regions": plan["column_regions"]} if plan.get("column_regions") else {}),
            **({"member_names": plan[table_archive.MEMBER_NAMES_KEY]} if plan.get(table_archive.MEMBER_NAMES_KEY) else {}),
            **({"member_failures": failures} if failures else {}),
            **({"unread_regions": list(regions.values())} if regions else {}),
            **({"member_repeats": [{"member_path": path, "filename": name, **({"archive": archive} if archive else {}),
                                    "source_member": member}
                                   for path, (name, archive, member) in sorted(plan[evidence_resolution.MEMBER_REPEATS].items())]}
               if plan.get(evidence_resolution.MEMBER_REPEATS) else {}),
            **({"documents_kept": kept} if kept else {}),
            **({"question_counts": question_counts} if question_counts else {}),
            "mapping_evidence": [{key: str(value) for key, value in entry.items()}
                                 for entry in plan["mapping_evidence"]],
            "unsupported_attachments": stats["reason_counts"].get("unsupported_attachment", 0),
            "non_business_attachments": stats["reason_counts"].get("non_business_attachment", 0),
            "unresolved_examples": [{**{key: record[key] for key in ("member_path", "source_row", "reason_code")},
                                     "details": {key: value for key, value in record["details"].items()
                                                 if key in table_import.FIELD_EVIDENCE_DETAILS | table_import.TIME_EVIDENCE_DETAILS
                                                 | {"validation_issues", table_direction_recheck.DETAIL_FIELD,
                                                    table_import.table_tiered_headers.LEAF_PROOF_FIELD, retained_directions.DETAIL}
                                                 or (record["reason_code"] == table_import.CSV_PHYSICAL_SOURCE_REASON or plan.get("_posting_selected_results")) and key == "reason"
                                                 or record["reason_code"] in pdf_text_observations.DISPOSITIONS
                                                 and key in pdf_text_observations.DETAILS_FIELDS}}
                                    for record in islice(unresolved, 10)]}


def _intake_materials(parsed):
    plan = parsed[0].attrs.get("table_plan") or parsed[0].attrs.get("feedback_plan")
    if plan is None:
        return []
    documents = {doc["member_path"]: doc for doc in plan.get("documents", ())}
    metadata = {member["member_path"]: member for member in plan["members"]}
    windows = {}
    leaves = {}

    def item(path, header=None, page=None, source_row=None):
        key = path, header, page, source_row
        if key not in leaves:
            member = metadata[path]
            doc = documents.get(path, {})
            headers = windows.get(path, ())
            following = bisect_right(headers, header) if header else 0
            last = (headers[following] - 1 if header and following < len(headers) else
                    doc.get("source_rows") if header else source_row)
            leaves[key] = {
                "member_path": path, "member_sha256": member["sha256"], "size_bytes": member["size_bytes"],
                "sheet": doc.get("sheet") or None, "header_row": header, "last_row": last,
                "page": page, "source_row": source_row,
                "role": doc.get("intake_role") or doc.get("role") or member["role"],
                "row_count": 0, "accepted": 0, "auxiliary": 0, "unresolved": 0,
                "reason": None, "issue_reason": None,
            }
        return leaves[key]

    for path, member in metadata.items():
        doc = documents.get(path, {})
        windows[path] = tuple(doc.get("header_rows") or ([doc["header_row"]] if doc.get("header_row") else []))
        if member["role"] == "pdf":
            for page in range(1, doc.get("pdf_total_pages", 0) + 1):
                leaf = item(path, page=page)
                leaf["reason"] = "pdf_page_role_unresolved"
                leaf["unresolved"] = 1

    for row in plan["records"]:
        path, position = row["member_path"], row["source_row"]
        detail = row["details"]
        reason, disposition = row["reason_code"], row["disposition"]
        headers = windows[path]
        boundary = bisect_right(headers, position)
        page = int(detail["pdf_page"]) if "pdf_page" in detail else None
        note = reason == "preamble"
        locator = item(path, headers[boundary - 1] if boundary and not note else None,
                       page=page, source_row=position if note else None)
        if note:
            locator["role"] = "description"
        if not locator["row_count"] and page is not None:
            locator["unresolved"] = 0
            locator["reason"] = None
        locator["row_count"] += 1
        locator["accepted"] += disposition in ("accepted", "imported", "duplicate")
        locator["auxiliary"] += disposition == "auxiliary"
        locator["unresolved"] += disposition in ("review", "unresolved")
        if locator["reason"] is None:
            locator["reason"] = reason
        if disposition in ("review", "unresolved") and locator["issue_reason"] is None:
            locator["issue_reason"] = reason

    # A registered member remains browseable when it has no journal rows.
    seen = {key[0] for key in leaves}
    for path in metadata.keys() - seen:
        item(path)
    for leaf in leaves.values():
        if leaf["role"] == "table":
            leaf["role"] = "transaction" if leaf["accepted"] else "unknown"
        if issue := leaf.pop("issue_reason"):
            leaf["reason"] = issue
    return sorted(leaves.values(), key=lambda leaf: (
        leaf["member_path"], leaf["page"] or 0, leaf["header_row"] or leaf["source_row"] or 0))


def _intake_outcome(item, stage, available):
    role, reason = item["role"], item["reason"]
    if reason == table_archive.UNREADABLE_REASON or reason in {"pdf_invalid", "pdf_ocr_failed", "pdf_ocr_timeout"}:
        return "unreadable", "replace_or_retry"
    if role in ("pdf", pdf_text_observations.ROLE):
        return "review", "review_page" if item["page"] else "review_original" if available else "replace_original"
    if item["unresolved"]:
        if item["accepted"] or item["auxiliary"]:
            return "partial", "review_rows"
        return "review", "review_original" if role in ("unknown", "attachment") else "review_rows"
    if item["accepted"]:
        return ("imported", "review_rows") if stage == "done" else ("ready", "confirm_import")
    if item["auxiliary"]:
        return ("registered", "review_original") if stage == "done" else ("ready", "confirm_registration")
    return "review", "review_original"


def _table_profile(session):
    profile = json.loads(session.get("request_json") or "{}").get("_table_profile", importer.PARSER_VERSION)
    if profile not in (importer.PARSER_VERSION, *_PDF_PROFILES, *table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES):
        raise ServiceError(400, "invalid_table_file", "来源解析规则不受支持，请重新上传预览")
    return profile


def _reported_header_has_preamble(profile, request):
    if profile != table_import.CSV_REPORTED_HEADER_PROFILE:
        return False
    return any((entry["document"].get("header_row") or 0) > 1
               for entry in request.get(import_ready_evidence._KEY, {}).get("layout_members", ()))


def _table_overrides(session):
    return bool(json.loads(session.get("request_json") or "{}").get("_table_overrides", False))


def _legacy_identity_echoes(session, request, profile, mapping):
    """Find automatic V1 choices that could silently become manual overrides."""
    if _session_reading(request, identity_reading.RECEIPT_KEY) != 1 or profile in table_archive.SUPPORTED_PROFILES:
        return set()
    fields = {"self_account", "self_card"}.intersection(mapping)
    if not fields or not request.get("_table_overrides"):
        return fields
    # V1 could restore a cleared field even on a manually edited preview.
    # Replay automatic choices on both readings. Some roles need the actual
    # rows in the region (e.g. 本人卡号), so the stored header is insufficient.
    options = _run_options(session, request, is_table=True, layout=None, financial_scope=None)
    options.update(_reading_options(session, request))
    with _source(session, snapshot=True) as source:
        for version in (1, identity_reading.VERSION):
            source.seek(0)
            options["identity_complement"] = version
            parsed = _parse(source, **options)
            try:
                if version == 1:
                    fields = {field for field in fields if parsed[3].get(field) == mapping[field]}
                    if not fields:
                        return set()
                else:
                    fields.difference_update(parsed[3])
            finally:
                _close_staging(parsed)
    return fields


def _pdf_parsed(session, frozen):
    try:
        plan = pdf_import.replay(session, frozen)
    except (ValueError, TypeError, KeyError) as error:
        raise import_validation.IntegrityError("frozen PDF review changed") from error
    frame = importer.pd.DataFrame()
    frame.attrs.update(source_row_kind=pdf_import.ROW_KIND, table_plan=plan)
    return frame, "", "B", {}, plan["rows"], dict(plan["stats"])


def _read_pdf_text(source, size, digest, profile=None):
    pages = pdf_text_import.read_pages(source, size, digest)
    if profile in (None, pdf_text_import.PROFILE):
        page = pages[0] if pages is not None and len(pages) == 1 else None
        ledger = pdf_text_import.ledger_plan(page, digest, size)
        if ledger is not None or profile == pdf_text_import.PROFILE:
            return ledger
    return pdf_text_observations.plan(pages, digest, size, profile=profile)


def _pdf_text_parsed(plan, profile=None):
    if plan is None:
        if profile == pdf_text_import.PROFILE:
            raise ServiceError(409, "source_changed", "PDF 原页无法按已登记的账面约束重新核证")
        raise ServiceError(409, "pdf_observations_changed", _errors["pdf_observations_changed"])
    frame = importer.pd.DataFrame()
    frame.attrs.update(source_row_kind=_PDF_TEXT_READERS[plan["profile"]].ROW_KIND, table_plan=plan)
    return frame, "", plan["mode"], {}, plan["rows"], dict(plan["stats"])


def _validate_pdf_request(body, profile):
    if (body.mode != ("A" if profile == pdf_text_import.PROFILE else "B") or body.mapping
            or getattr(body, "reference_policy", None) is not None
            or _account_values(getattr(body, "self_accounts", None))
            or _account_values(getattr(body, "mark_accounts", None))):
        raise ServiceError(422, "invalid_pdf_mapping", "PDF 原页规则不接受手工映射或主账号覆盖")


def _validate_source_only_request(body, profile, *, apply_physical_layout=False):
    if (apply_physical_layout or body.mode != "B" or body.mapping
            or getattr(body, "reference_policy", None) is not None
            or _account_values(getattr(body, "self_accounts", None))
            or _account_values(getattr(body, "mark_accounts", None))):
        if profile in table_import.STANDALONE_MATERIAL_PROFILES or profile == table_import.reported_account_material.LISTING_PROFILE:
            raise ServiceError(422, "source_feedback_mapping_unsupported", "来源资料仅按原登记范围保留，不接受账主或资金映射")
        if profile in table_import.CSV_SHORT_HEADER_BANK_PROFILES:
            raise ServiceError(422, table_import.CSV_SHORT_HEADER_BANK_REASON, "银行原栏仅按逐行核证范围保留来源")
        if profile in table_import.PHYSICAL_CSV_SOURCE_PROFILES:
            raise ServiceError(422, table_import.CSV_PHYSICAL_SOURCE_REASON, "请按已核原列保留来源，未核物理格不能作为流水映射")
        raise ServiceError(422, table_import.CSV_TAIL_SOURCE_REASON, "末行缺格的CSV仅可按原登记范围保留来源")


def _reject_nonposting_amount_mapping(columns, mapping, profile):
    if table_import.mapping_uses_nonposting_amount(columns, mapping, profile):
        raise ServiceError(422, "invalid_mapping", "折算或转入转出相关金额原列不能用作原报金额、余额或来源币种")


def _table_mapping(mode, mapping, columns, *, profile, reject_nonposting_amounts=False):
    fields = table_import.mapping_fields(profile)
    if (mode not in ("A", "B") or not isinstance(mapping, dict)
            or any(key not in fields or not isinstance(value, str)
                   or not value or value not in columns for key, value in mapping.items())):
        raise ServiceError(422, "invalid_mapping", "表格映射字段不存在或不明确，请重新预览")
    _reject_document_number_mapping(mapping)
    if reject_nonposting_amounts:
        _reject_nonposting_amount_mapping(columns, mapping, profile)
    return dict(mapping)


def _feedback_summary(plan):
    stats = plan["stats"]
    return {"profile": plan["profile"],
            "record_total": sum(not feedback_import.is_attachment(record) for record in plan["records"]),
            "transaction_total": stats["total"], "accepted": len(plan["rows"]),
            "review": stats["review"], "non_transaction": stats["non_transaction"],
            "non_monetary": stats["non_monetary"], "unresolved": stats["unresolved"],
            "cancelled": stats.get("cancelled", 0),
            "auxiliary": stats["auxiliary"], "reason_counts": stats["reason_counts"],
            "currency_totals": stats["currency_totals"], "members": plan["members"],
            "review_examples": [{k: r[k] for k in ("member_path", "source_row", "reason_code")}
                                for r in plan["records"] if r["disposition"] == "review"][:10],
            "unresolved_examples": [{k: r[k] for k in ("member_path", "source_row", "reason_code")}
                                    for r in plan["records"] if r["disposition"] == "unresolved"
                                    and not feedback_import.is_attachment(r)][:10],
            **({"not_imported": plan["not_imported"]} if plan.get("not_imported") else {})}


def _feedback_profile(session):
    # Historical ready sessions were evaluated under v1. New sessions pin the
    # internal rule version at preview, including retries after a process restart.
    request = json.loads(session.get("request_json") or "{}")
    return request.get("_feedback_profile", feedback_import.IDENTITY_PROFILE)


IDENTITY_COLUMNS = ["case_id", "source_id", "record_no", "side", "account_column", "account_value", "card_column",
                    "card_value", "joined_column", "joined_value", "joined_shape", "key_from", "others_json"]


def _write_feedback_journal(cid, source_id, plan):
    """Persist disposition metadata; original cells stay in the uploaded file."""
    # One byte for each record, by its number: what its link says, or nothing. A journal is up to millions of records.
    dispositions = None, "imported", "duplicate"
    refs, linked = bytearray(len(plan["records"]) + 1), 0
    cursor = db.con().execute("select source_row,disposition from flow_sources where case_id=? and source_id=?", [cid, source_id])
    while batch := cursor.fetchmany(4096):
        for position, disposition in batch:
            if disposition not in {"imported", "duplicate"}:
                raise importer.ImportError("反馈包来源关联处置无效")
            if not 0 < position < len(refs):
                linked += 1  # A link to no record of this journal: the count below never agrees.
                continue
            linked += not refs[position]
            refs[position] = dispositions.index(disposition)
    columns = ["case_id", "source_id", "member_path", "role", "sha256", "size_bytes", "encoding", "row_count"]
    members = [[cid, source_id, *[member[key] for key in columns[2:]]] for member in plan["members"]]
    if members:
        db.insert_dataframe("import_members", importer.pd.DataFrame(members, columns=columns), columns)
    del members
    columns = ["case_id", "source_id", "record_no", "member_path", "source_row", "record_key", "disposition", "reason_code", "details_json"]
    values, encoded_bytes = [], 0
    identity_rows = []
    from .. import counterparty_copies

    def write_batch():
        frame = importer.pd.DataFrame(values, columns=columns)
        db.insert_dataframe("import_records", frame, columns)
        del frame
        values.clear()
        # The identity cells of the same records, in the same chunk.
        if identity_rows:
            db.insert_dataframe("import_identity_cells", importer.pd.DataFrame(identity_rows, columns=IDENTITY_COLUMNS),
                                IDENTITY_COLUMNS)
            identity_rows.clear()
    # Validate while encoding: staged records otherwise decode twice. The
    # caller's import transaction also rolls back earlier chunks on a late
    # sequence/link/count failure; no receipt is published before this returns.
    accepted_count = 0
    for number, record in enumerate(plan["records"], 1):
        if record["record_no"] != number:
            raise importer.ImportError("反馈包来源记录序号不连续")
        if record["disposition"] == "accepted":
            if not refs[number]:
                raise importer.ImportError("反馈包来源关联不完整")
            accepted_count += 1
        disposition = dispositions[refs[number]] or record["disposition"]
        # A staged record hands out copies: take the cells from one copy and encode that copy.
        record_details = dict(record["details"])
        if (cells := record_details.pop(table_import.IDENTITY_CELLS_FIELD, None)) is not None:
            found = table_import.identity_cell_rows(cells)
            identity_rows.extend([cid, source_id, record["record_no"], *row] for row in found)
            # The narrow table stays with the case; what the counterparty's copies are read by goes with its journal.
            if disposition in ("imported", "duplicate"):
                record_details.update(counterparty_copies.card_of(found))
        details = _json(record_details)
        size = len(details.encode("utf-8"))
        if size > JOURNAL_CHUNK_BYTES:
            raise importer.ImportError("来源语义元数据超出处理范围")
        if values and (len(values) >= JOURNAL_CHUNK_RECORDS or encoded_bytes + size > JOURNAL_CHUNK_BYTES):
            write_batch()
            encoded_bytes = 0
        values.append([cid, source_id, record["record_no"], record["member_path"], record["source_row"], record["record_key"],
                       disposition, record["reason_code"], details])
        encoded_bytes += size
    if accepted_count != linked:
        raise importer.ImportError("反馈包来源关联不完整")
    if values:
        write_batch()


class _PreviewCancelled(Exception):
    pass


async def _admit_preview(waiting, admitted):
    """Wait, in arrival order, for the one preview slot.

    Waiting holds no parser plan, archive copy or upload bytes beyond the
    request's own spool. A request whose client disconnects, or whose task is
    cancelled, leaves the queue without running. admitted[0] turns true in the
    same step that takes the slot; the caller releases it in its own finally,
    also when this function fails afterwards. Previews only wait behind one
    another or a redo: an upgrade re-read that holds the slot is asked to give it
    up, and one is refused when it does not (``_redo_preview``).
    """
    ticket, asked_at = object(), None
    with _preview_queue_lock:
        _preview_queue.append(ticket)
    disconnected = asyncio.Event()

    async def watch():
        # Multipart parsing has already consumed the request body.
        while (await waiting())["type"] != "http.disconnect":
            pass
        disconnected.set()

    watcher = asyncio.create_task(watch()) if waiting is not None else None
    try:
        while True:
            with _preview_queue_lock:
                refusal, gives_way = _redo_holder[0]
                if refusal is not None:
                    # The re-read gives the slot up when it can; asked again until it does.
                    asked_at = asked_at or time.monotonic()
                    if gives_way is None or time.monotonic() - asked_at > GIVE_WAY_LIMIT:
                        raise ServiceError(409, "preview_busy", refusal)
                    gives_way.set()
                if _preview_queue[0] is ticket and _preview_lock.acquire(blocking=False):
                    admitted[0] = True
                    _preview_queue.pop(0)
                    return
            if disconnected.is_set():
                raise ServiceError(499, "preview_cancelled", "预览已取消")
            await asyncio.sleep(0.05)
    finally:
        with _preview_queue_lock:
            if ticket in _preview_queue:
                _preview_queue.remove(ticket)
        if watcher is not None:
            watcher.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.gather(watcher, return_exceptions=True)


def _register_preview(progress):
    """Open a progress entry for a client-chosen preview id, unless a running preview has it."""
    if progress is None:
        return None
    case_id, preview_id = progress
    if not isinstance(preview_id, str) or not re.fullmatch(r"[0-9a-f]{32}", preview_id):
        return None
    # Never an import id: the progress read prefers a real import of that id.
    with _preview_progress_lock:
        if preview_id in _preview_progress:
            return None
        _preview_progress[preview_id] = {"case_id": str(case_id), "rows": import_progress.Rows(), "admitted": [False]}
    return preview_id


def _reporting(operation, preview_id):
    if preview_id is None:
        return operation

    def run(*args):
        with import_progress.reporting(_preview_progress[preview_id]["rows"]):
            return operation(*args)
    return run


async def _execute_preview(operation, *args, receive=None, waiting=None, progress=None):
    preview_id = _register_preview(progress)
    try:
        admitted = _preview_progress[preview_id]["admitted"] if preview_id is not None else None
        return await _execute_admitted(_reporting(operation, preview_id), *args, receive=receive, waiting=waiting,
                                       admitted=admitted)
    finally:
        if preview_id is not None:
            with _preview_progress_lock:
                _preview_progress.pop(preview_id, None)


async def _execute_admitted(operation, *args, receive=None, waiting=None, admitted=None):
    # One admitted preview at a time; later ones wait their turn (cancellable)
    # rather than holding more parser plans or ZIP copies at once. This also
    # covers directory construction; it must not re-enter admission.
    cancelled = threading.Event()
    monitor, admitted = None, admitted if admitted is not None else [False]

    async def watch_disconnect():
        # Multipart parsing has already consumed the request body.
        while (await receive())["type"] != "http.disconnect":
            pass
        cancelled.set()

    try:
        await _admit_preview(waiting, admitted)
        if receive is not None:
            monitor = asyncio.create_task(watch_disconnect())
        worker = asyncio.create_task(anyio.to_thread.run_sync(operation, cancelled, *args))
        try:
            return await asyncio.shield(worker)
        except _PreviewCancelled:
            raise ServiceError(499, "preview_cancelled", "预览已取消") from None
        except asyncio.CancelledError:
            cancelled.set()
            # FastAPI closes request UploadFiles when this call unwinds. Both
            # raw Task.cancel and AnyIO cancellation must wait for the worker.
            with anyio.CancelScope(shield=True):
                while not worker.done():
                    try:
                        await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
            if not worker.cancelled():
                worker.exception()
            raise
    finally:
        try:
            if monitor is not None:
                monitor.cancel()
                with anyio.CancelScope(shield=True):
                    await asyncio.gather(monitor, return_exceptions=True)
        finally:
            if admitted[0]:
                _preview_lock.release()


def _batch_notes(request):
    """The whole upload's foreign-currency notes, for a session that is one batch of it.

    Batches registered before these notes were recorded keep their reading.
    """
    batch = request.get(_BATCH)
    return batch.get("currency_notes") if isinstance(batch, dict) else None


def _upload_size(source):
    source.seek(0, os.SEEK_END)
    size = source.tell()
    source.seek(0)
    return size


def _discard_ready(import_ids):
    """Remove ready sessions this operation created; nothing was committed from them.

    Each original is queued for deletion in the same transaction (import_file_gc)
    and then removed by the registered purge, so a stop in between leaves no
    unregistered file.
    """
    with db.transaction():
        for import_id in import_ids:
            import_preview_cache.discard(import_id)
            for row in db.q_raw("select suffix,sha256 from import_sessions where import_id=? and stage='ready'", [import_id]):
                db.x("insert or ignore into import_file_gc(import_id,suffix,sha256,delete_after) values (?,?,?,?)",
                     [import_id, row["suffix"], row["sha256"], _now()])
                db.x("delete from import_sessions where import_id=? and stage='ready'", [import_id])
    purge_deleted_case_uploads()


def _upload_batches(cancelled, case_id, source, filename, surface, resolve_evidence, intake_trial, trial_members, limit,
                    profile):
    """Import an archive over a package limit as batches of whole members.

    Each batch is an ordinary upload of a ZIP holding those members with their
    paths and bytes unchanged, so it keeps every existing limit and lifecycle.
    A batch still over the record limit is halved. Every batch keeps the
    reading decided for the whole upload, and the upload-wide rule that a
    member stating a foreign currency withholds the CNY default of members
    without a currency column: a batch whose default a note outside it
    withholds is read again with the notes of the whole upload. Each batch
    session records the original upload, its index and the batch count. If
    any batch fails, the ready sessions created here are removed.
    """
    try:
        groups = table_archive.member_batches(source)
    except table_import.TableImportError as error:
        failure = ServiceError(400, "invalid_table_file", str(error))
        failure.failure_kind = "file"
        raise failure from None
    if not groups or len(groups) == 1 and len(groups[0]) < 2:
        raise limit  # One member alone exceeds the limit: nothing to split.
    source.seek(0)
    original = {"original_filename": filename, "original_sha256": hashlib.file_digest(source, "sha256").hexdigest(),
                "original_size": _upload_size(source)}
    stem = filename[:-len(Path(filename).suffix)] if Path(filename).suffix else filename

    def read(names, index, notes=None):
        with tempfile.TemporaryFile(mode="w+b", prefix="funds-trace-batch-", dir=db.DATA_DIR) as part:
            try:
                table_archive.write_batch(source, names, part)
            except table_import.TableImportError as error:
                failure = ServiceError(400, "invalid_table_file", str(error))
                failure.failure_kind = "file"
                raise failure from None
            batch = {**original, "index": index, "members": len(names), "profile": profile}
            if notes is not None:
                batch["currency_notes"] = notes
            found = {}
            result = _upload_sync(cancelled, case_id, part, f"{stem}（第{index}批）.zip", surface, resolve_evidence,
                                  intake_trial, trial_members=trial_members, batch=batch, collect=found)
            return [names, result, found]

    done, pending = [], list(reversed(groups))
    try:
        while pending:
            if cancelled.is_set():
                raise _PreviewCancelled()
            names = pending.pop()
            try:
                done.append(read(names, len(done) + 1))
            except ServiceError as error:
                if error.message in table_archive.BATCH_LIMIT_ERRORS and len(names) > 1:
                    half = len(names) // 2
                    pending.extend([names[half:], names[:half]])
                    continue
                raise
        # Batches keep archive order, so this is the order of the whole upload.
        notes = [path for _names, _result, found in done for path in found.get("notes", ())]
        for index, entry in enumerate(done, 1):
            names, result, found = entry
            others = set(notes) - set(found.get("notes", ()))
            letters, units = set(table_archive.LETTER_NOTES.values()), {note for note in others if note.startswith(table_archive.UNIT_NOTE)}
            if (found.get("defaulted") and others - letters - units or units
                    or found.get("lone") and others & letters):
                if cancelled.is_set():
                    raise _PreviewCancelled()
                _discard_ready([result["import_id"]])
                done[index - 1] = entry = read(names, index, notes)
        # Decided once for the whole upload: a batch of only metadata or
        # unreadable members is kept as retained originals; only an upload
        # with nothing at all to keep is a file failure.
        if not any(found.get("kept", True) for _names, _result, found in done):
            failure = ServiceError(400, "invalid_table_file", table_archive.nothing_kept_message(
                [item for _names, _result, found in done for item in found.get("unread", ())]))
            failure.failure_kind = "file"
            raise failure
        # Every session records the whole upload: a later reading of any batch,
        # and its commit, use the same notes (for the others they change nothing).
        count = len(done)
        with db.transaction():
            for index, (_names, result, _found) in enumerate(done, 1):
                name = f"{stem}（第{index}批，共{count}批）"[:236] + ".zip"
                rows = db.q_raw("select request_json from import_sessions where import_id=? and stage='ready'",
                                [result["import_id"]])
                if not rows:
                    raise ServiceError(409, "preview_changed", "分批导入的预览已变化，请重新上传")
                request = json.loads(rows[0]["request_json"])
                request[_BATCH].update(count=count, currency_notes=notes)
                db.x("update import_sessions set filename=?,request_json=?,updated_at=? where import_id=? and stage='ready'",
                     [name, _json(request), _now(), result["import_id"]])
                result["filename"] = name
                result["batch"]["count"] = count
    except BaseException:
        _discard_ready([result["import_id"] for _names, result, _found in done])
        raise
    first = done[0][1]
    first["next_batches"] = [result for _names, result, _found in done[1:]]
    return first


def _upload_sync(cancelled, case_id, source, filename, *args, **options):
    """``_read_upload``; a large original is read without the local models on a small computer."""
    with _read_without_models(source, Path(filename or "").suffix.lower()):
        return _read_upload(cancelled, case_id, source, filename, *args, **options)


def _read_upload(cancelled, case_id, source, filename, surface, resolve_evidence=False, intake_trial=False, *, trial_members=False,
                 batch=None, collect=None, redo_probe_of=None, replacing=(), review_of=None, review_binding=None,
                 held_out=None, compare_bookings=None):
    """``held_out``: a set that receives the original rows (member, physical row) this
    preview leaves for review; an upgrade re-read's write must find no others."""
    cid = _cid(case_id) if case_id is not None else None
    filename = Path((filename or "transactions.csv").replace("\\", "/")).name
    extension = Path(filename).suffix
    suffix = extension.lower() or ".csv"
    is_pdf = suffix == ".pdf" and intake_trial and surface == "v1"
    pdf_member_observations = intake_trial and suffix in rar_archive.ARCHIVE_SUFFIXES
    if suffix not in _extensions | _workbook_names and not is_pdf:
        raise ServiceError(400, "unsupported_file_type", "请上传 CSV、TXT、TSV、DAT、Excel、WPS 表格、网页或 Word 表格、文字型 PDF、ZIP、RAR 或 7z 文件")
    # A workbook is read by its leading bytes: HTML or XML saved as .xls, a
    # renamed XLSX, macro-enabled .xlsm (macros are never run) and WPS .et.
    # The display name keeps the real extension.
    from app import table_xls
    head = source.read(4096)
    if not is_pdf and suffix in {".pdf", ".xls"} and pdf_tables.is_pdf(head):
        # A text PDF alone is read as its tables, in the .xls reading family like a page or a document.
        reading, suffix = pdf_tables.READING, ".xls"
    elif suffix == ".pdf" and not is_pdf:
        raise ServiceError(400, "table_invalid", "这不是 PDF 文件，未导入")
    else:
        reading = None if suffix in rar_archive.ARCHIVE_SUFFIXES | {".pdf"} else table_xls.reading_kind(source, suffix)
        suffix = table_xls.detected_suffix(head, suffix)
    source.seek(0)
    if is_pdf and cid is None:
        raise ServiceError(422, "pdf_case_required", "请先选择案件，再上传 PDF")
    # Decide the parser before shortening the display name, and never remove
    # the real extension (including an unsupported one) by truncation.
    filename = (filename[:-len(extension)][:240 - len(extension)] + extension
                if extension else filename[:240])
    from . import book_scope
    books = book_scope.active
    if books:
        books.verify_ready_case(cid)
        if suffix != ".zip":
            raise ServiceError(409, "book_scope_changed", "来源超出当前两账范围")
        books.bind(source)
    expected_size = _upload_size(source)
    from . import ordinary_posting_review as posting_owner
    financial_scope = (posting_owner.active.open_upload(cid, source, suffix, expected_size)
                       if surface=="v1" and not intake_trial and posting_owner.active else None)
    if expected_size > _max_upload:
        raise ServiceError(400, "file_too_large", "文件超过 300MB，请拆分后重新上传")
    if suffix in {".zip", ".7z"} and table_archive.encrypted(source):
        failure = ServiceError(400, "encrypted_archive", table_archive.ENCRYPTED_ARCHIVE_MESSAGE)
        failure.failure_kind = "file"
        raise failure
    # The request owns this seekable spool until the worker has returned.
    # Failed parsing never creates a retained original.
    parsed, created, staged, reference_basis, member_isolation = None, False, False, None, None
    status_policy = table_import.TRANSACTION_STATUS_POLICY if surface == "v1" and intake_trial and not is_pdf else None
    # An interrupted import's own answers go before those of the import it replaces.
    row_directions = import_column_decision.kept_rows(redo_probe_of or review_of)
    try:
        if cancelled.is_set():
            raise _PreviewCancelled()
        if is_pdf:
            expected_digest = hashlib.file_digest(source, "sha256").hexdigest()
            source.seek(0)
            text_plan = _read_pdf_text(source, expected_size, expected_digest)
            if text_plan is None:
                source.seek(0)
                review = pdf_import.extract(source, expected_size, expected_digest, cancelled)
                if review is None or cancelled.is_set():
                    raise _PreviewCancelled()
        else:
            if books:
                archive_profile = table_archive.BANK_SOURCE_EVIDENCE_PROFILE
                resolve_evidence = True
            elif suffix in rar_archive.ARCHIVE_SUFFIXES and batch is None:
                resolve_evidence = (resolve_evidence or intake_trial or evidence_resolution.complete_family(source)
                                    or evidence_resolution.declared_auxiliary_family(source))
                readings = table_archive.leaf_readings(source)
                archive_profile = table_archive.evidence_profile(source)
                if (archive_profile == table_archive.BANK_SOURCE_EVIDENCE_PROFILE and readings
                        and (".xls" in readings or ".pdf" in readings and not intake_trial)):
                    # A member read as BIFF by its bytes, whatever its name, or as a PDF needs the XLS-capable reading.
                    archive_profile = table_archive.BANK_SOURCE_XLS_PROFILE
            # A table archive with members beyond the CSV-only reading (XLS,
            # XLSX, text, attachments) is read like a directory.
            # One batch keeps the reading decided for the whole upload.
            table_profile = batch["profile"] if batch is not None else (((archive_profile if resolve_evidence or archive_profile in table_archive.XLS_EVIDENCE_PROFILES
                               or table_archive.needs_directory_rules(source, readings) else table_archive.PROFILE)
                              if books or suffix in {".rar", ".7z"} or table_archive.should_parse(source, native_observations=True, retain_opaque=intake_trial) else None)
                             if suffix in rar_archive.ARCHIVE_SUFFIXES else table_import.VOUCHER_REFERENCE_XLS_PROFILE if suffix == ".xls" else table_import.VOUCHER_REFERENCE_EVIDENCE_PROFILE if resolve_evidence else TABLE_PROFILE)
            if suffix in rar_archive.ARCHIVE_SUFFIXES and table_profile in table_archive.SUPPORTED_PROFILES and not books:
                member_isolation = table_archive.MEMBER_ISOLATION_POLICY
            # An isolated upload over a package limit continues as batches of whole members.
            batched = batch is None and surface == "v1" and member_isolation and financial_scope is None
            if batched and suffix == ".zip" and table_archive.listed_over_limit(source, table_profile):
                # Reading up to the limit first would only be thrown away.
                try:
                    return _upload_batches(cancelled, case_id, source, filename, surface, resolve_evidence,
                                           intake_trial, trial_members, None, table_profile)
                except ServiceError as error:
                    if cancelled.is_set():
                        raise _PreviewCancelled() from None
                    if error.status != 400:
                        raise
                    # The file cannot be read so: the reading below names what is wrong, as for every other archive.
                    source.seek(0)
            try:
                with pdf_glyphs.cancellable(cancelled):
                    parsed = _parse(source, suffix=suffix, table_profile=table_profile, posting_selection=financial_scope,
                                    source_name=filename,
                                    feedback_profile=feedback_import.SIGNED_EVIDENCE_PROFILE if resolve_evidence and suffix == ".zip" and table_profile is None else None,
                                    _auto_event_profile=table_profile in table_import.CLOSED_BANK_SUCCESSORS,
                                    intake_policy=_INTAKE_POLICY if intake_trial else None,
                                    pdf_member_observations=pdf_member_observations, narrative_decisions=intake_trial,
                                    trial_members=trial_members, transaction_status_policy=status_policy,
                                    member_isolation=member_isolation, upload_notes=(batch or {}).get("currency_notes"),
                                    defer_unreadable=batch is not None,
                                    recognize_material_feedback=surface == "v1", reported_bank_name_roles=True,
                                    retain_physical_csv=surface == "v1" and not intake_trial,
                                    direction_alternatives=surface == "v1" and not intake_trial,
                                    reported_direction_codes=surface == "v1" and not intake_trial,
                                    transaction_text_columns=(surface == "v1" and not intake_trial and financial_scope is None
                                                              and suffix in {".csv", ".tsv", ".txt", ".xls", ".xlsx"}),
                                    region_readings=import_column_decision.region_readings(
                                        {import_column_decision.ROWS: row_directions}))
            except ServiceError as error:
                if cancelled.is_set():
                    raise _PreviewCancelled() from None
                # A batch reports its limit to its caller.
                if batched and error.message in table_archive.BATCH_LIMIT_ERRORS:
                    return _upload_batches(cancelled, case_id, source, filename, surface, resolve_evidence,
                                           intake_trial, trial_members, error, table_profile)
                raise
            if collect is not None:
                plan = parsed[0].attrs.get("table_plan") or {}
                collect.update(plan.get(table_archive.UPLOAD_NOTES_KEY) or {"notes": [], "defaulted": []})
                collect.update(plan.get(table_archive.UPLOAD_KEPT_KEY) or {"kept": True, "unread": []})
            if surface == "v1" and intake_trial and suffix == ".xlsx":
                reference_basis = parsed[0].attrs.get("table_plan", {}).get("_reference_policy_basis")
            if reference_basis is not None:
                _close_staging(parsed)
                parsed = None
                if cancelled.is_set():
                    raise _PreviewCancelled()
                source.seek(0)
                parsed = _parse(source, suffix=suffix, table_profile=table_import.VOUCHER_REFERENCE_PROFILE,
                                reference_policy=table_import.TRANSACTION_REFERENCE_POLICY,
                                intake_policy=_INTAKE_POLICY, narrative_decisions=True, transaction_status_policy=status_policy,
                                reported_bank_name_roles=True, source_name=filename,
                                region_readings=import_column_decision.region_readings({import_column_decision.ROWS: row_directions}))
        if cancelled.is_set():
            raise _PreviewCancelled()
        import_id = uuid.uuid4().hex
        directory = _directory(create=True)
        path = directory / f"{import_id}{suffix}"
        # Registered before any byte is written: a stop before the session commits
        # leaves a copy the next start finds and deletes (recover_staged_uploads).
        _stage_upload(import_id, suffix)
        staged = True
        digest, size = hashlib.sha256(), 0
        source.seek(0)
        with path.open("xb") as stream:
            created = True
            for block in iter(lambda: source.read(1024 * 1024), b""):
                if cancelled.is_set():
                    raise _PreviewCancelled()
                size += len(block)
                if size > _max_upload:
                    raise ServiceError(400, "file_too_large", "文件超过 300MB，请拆分后重新上传")
                if stream.write(block) != len(block):
                    raise OSError("Incomplete retained upload write")
                digest.update(block)
        originals.keep(path)
        now = _now()
        session = {"case_id": cid, "import_id": import_id, "filename": filename, "surface": surface,
                   "suffix": suffix, "size_bytes": size, "sha256": digest.hexdigest()}
        if is_pdf:
            if size != expected_size or session["sha256"] != expected_digest:
                raise ServiceError(409, "source_changed", "PDF 原件在预览期间发生变化")
            if text_plan is not None:
                parsed = _pdf_text_parsed(text_plan)
                request = {"_table_profile": text_plan["profile"]}
            else:
                frozen = pdf_import.freeze(session, review)
                parsed = _pdf_parsed(session, frozen)
                request = {"_table_profile": pdf_import.PROFILE, "_pdf_plan": frozen}
        elif "table_plan" in parsed[0].attrs:
            plan = parsed[0].attrs["table_plan"]
            from .import_posting_overlap import POSTING_IDENTITY_KEY, POSTING_IDENTITY_VERSION
            request = {"_table_profile": plan["profile"],
                       SOURCE_CURRENCY_INTERPRETATION_KEY: SOURCE_CURRENCY_INTERPRETATION_VERSION,
                       POSTING_IDENTITY_KEY: POSTING_IDENTITY_VERSION,
                       READINGS_KEY: _current_readings()}
            _remember_bank_name_policy(request, plan)
            _remember_direction_policies(request, plan)
            _remember_source_posting_holds(request, plan)
            if plan.get(source_column_use.TEXT_POLICY):
                request[source_column_use.TEXT_POLICY] = True
            if financial_scope:
                posting_owner.bind_ready(request, financial_scope, plan, session)
        else:
            request = {"_feedback_profile": parsed[0].attrs["feedback_plan"]["profile"]} if suffix == ".zip" else {}
        if reference_basis is not None:
            request.update(mode=parsed[2], mapping=parsed[3], reference_policy=table_import.TRANSACTION_REFERENCE_POLICY,
                           reference_policy_basis=reference_basis)
        if intake_trial or request.get("_table_profile") in table_import.STANDALONE_MATERIAL_PROFILES:
            request[_INTAKE_KEY] = _INTAKE_POLICY
        if intake_trial:
            request[_NARRATIVE_DECISIONS] = True
            if suffix == ".xlsx":
                request[_ACCOUNT_USE_CODE_TRIAL] = True
        if status_policy:
            request[_TRANSACTION_STATUS_POLICY] = status_policy
        if pdf_member_observations:
            request[_PDF_MEMBER_OBSERVATIONS] = True
        if member_isolation:
            request[_MEMBER_ISOLATION] = member_isolation
            _remember_member_readings(request, parsed)
        if reading:
            request[_READING] = reading
        if batch is not None:
            request[_BATCH] = batch
        if row_directions:
            request[import_column_decision.ROWS] = row_directions
        evidence_resolution.operation_context(parsed, session["sha256"])
        rows_read = parsed[0].attrs.pop(_ROWS_READ, None) if hasattr(parsed[0], "attrs") else None
        pure_stamp = None if is_pdf else import_preview_cache.stamp(parsed)
        with db.transaction(), ExitStack() as preview_changes:
            if books:
                books.verify_ready_case(cid)
            if cancelled.is_set():
                raise _PreviewCancelled()
            if cid is not None:
                _cid(cid)
                _bind_feedback_plan(cid, parsed, replacing)
                # An upgrade re-read previews as a fresh upload into the case without the sources it replaces.
                ordinary = surface == "v1" and not (books or financial_scope or replacing or review_of or redo_probe_of)
                _bind_table_plan(cid, parsed, source=session, excluded_sources=replacing, reviewed=review_of is not None,
                                 preview_changes=preview_changes if ordinary and pure_stamp is not None else None)
                _remember_posting_overlap(request, parsed[0].attrs.get("table_plan"))
                if bound_plan := parsed[0].attrs.get("table_plan") or parsed[0].attrs.get("feedback_plan"):
                    _remember_history_admission(request, bound_plan)
                    if held_out is not None:
                        held_out.update(_unresolved_rows(bound_plan))
                        if compare_bookings is not None:
                            # The retained source and the already-bound plan are both
                            # available here. The plan is closed before preview returns.
                            compare_bookings(bound_plan)
            if request.get(_INTAKE_KEY) == _INTAKE_POLICY:
                request[_INTAKE_ITEMS] = _intake_materials(parsed)
            if redo_probe_of is not None:
                # A redo's preview of an interrupted import's original (F45): never the user's upload.
                request[_REDO_PROBE_OF] = redo_probe_of
            if review_of is not None:
                # The user's own import in every other respect: listed, confirmed with its
                # main-account choice and history check, redone after a stop (review H-2).
                request[REREAD_REPLACES_KEY] = review_of
                if review_binding is not None:
                    request[_REPLACEMENT_BINDING] = review_binding
                require_replacement({**session, "source_state": "retained"}, request, bind=True)
            session["request_json"] = _json(request) if request else None
            db.x("""insert into import_sessions(import_id,case_id,surface,filename,suffix,sha256,size_bytes,
                      mode,mapping_json,columns_json,request_json,stage,created_at,updated_at,expires_at,source_state)
                    values (?,?,?,?,?,?,?,?,?,?,?,'ready',?,?,?,'retained')""",
                 [import_id, cid, surface, filename, suffix, session["sha256"], size,
                  parsed[2], _json(parsed[3]), _json(list(parsed[0].columns)),
                  session["request_json"],
                  now, now, now + dt.timedelta(days=7)])
            db.x("delete from import_upload_staging where import_id=?", [import_id])
            # Preview still consumes operation-private staging. A late disk
            # failure must roll back the ready session with its retained file.
            evidence_resolution.operation_context(parsed, session["sha256"])
            reference_choice_conflict = parsed[0].attrs.get("table_plan", {}).get("_reference_choice_conflict", False)
            result = _preview_result(session, parsed, legacy=surface == "legacy", preserve_staging=pure_stamp is not None)
            if surface == "v1" and not is_pdf:
                import_ready_evidence.remember_preview(import_id, result)
            if pure_stamp is not None:
                preview_changes.close()  # Keep the bound response and request, then verify the pure plan again.
                cache_session = db.q_raw("select * from import_sessions where import_id=?", [import_id])[0]
                # A PDF not read to its end this time may be read whole at the commit.
                if not pdf_cut_short(request) and import_preview_cache.retain(
                        import_preview_cache.key(cache_session, _table_profile(cache_session), _table_overrides(cache_session)),
                        parsed, pure_stamp):
                    parsed = None  # The finite cache now owns this one original plan.
        if rows_read:
            diagnostics.record("import_rows_read", import_id=import_id, rows_read=rows_read)
        result["automatic"] = not _preview_needs_confirmation(result, request, reference_basis=reference_basis, replacing=bool(replacing),
                                                             reference_choice_conflict=reference_choice_conflict)
        if result["automatic"] and not (replacing or review_of or redo_probe_of) and _words_wait(result):
            # The user's own upload waits for him. A file already imported is read again as before.
            result["automatic"] = False
        if batch is not None:
            result["batch"] = {key: batch[key] for key in ("index", "original_filename", "original_sha256")}
        return result
    except BaseException:
        if created:
            import_preview_cache.discard(import_id)
            originals.release(path)
            path.unlink(missing_ok=True)
        if staged:
            _unstage_upload(import_id)
        raise
    finally:
        _close_staging(parsed)


# Dispositions of a row left for review: a table's and a feedback package's.
HELD_DISPOSITIONS = ("unresolved", "review")


def _unresolved_rows(plan):
    """The original rows (member, physical row) a bound plan leaves for review."""
    from app.import_staging import StagedSequence
    records = plan["records"]
    found = ([item for held in HELD_DISPOSITIONS for item in records.select(disposition=held)]
             if isinstance(records, StagedSequence)
             else (record for record in records if record["disposition"] in HELD_DISPOSITIONS))
    return {(record["member_path"], int(record["source_row"])) for record in found}


def _one_side_waits(summary):
    """Whether a table reads money in or money out alone while rows of the file wait for their amount: the other side
    may stand in a column nobody has read, so the file is not half imported on its own."""
    if not (summary.get("reason_counts") or {}).get("missing_amount"):
        return False
    read = {}
    for item in summary.get("mapping_evidence") or ():
        if item.get("field") in ("amount", "income_amt", "expense_amt"):
            read.setdefault((item.get("member_path"), item.get("header_row")), set()).add(item["field"])
    return any(fields in ({"income_amt"}, {"expense_amt"}) for fields in read.values())


def _words_wait(result):
    """Whether a file of several tables has direction words or columns only the user can explain (once imported it takes no
    answer), or one side of its money is still unread."""
    summary = result.get("table_summary") or {}
    if _one_side_waits(summary):
        return True
    documents = summary.get("documents") or ()
    return ((len(documents) > 1 or any(len(document.get("header_rows") or ()) > 1 for document in documents))
            and any(value["waiting"] for document in documents for value in (
                *(value for column in document.get(table_import.OPEN_FLAGS, ()) for value in column["values"]),
                *document.get(table_import.OPEN_PARTIES, ()))))


def _preview_needs_confirmation(result, request, *, reference_basis=None, reference_choice_conflict=False, replacing=False):
    """Whether a preview waits for the user rather than committing on its own."""
    from . import ordinary_posting_review as posting_owner
    from .import_posting_overlap import ANSWERED_REASON, BALANCED_REASON, HOLD
    summary = result.get("table_summary") or {}
    # Rows an import holds for the user's own answer, or as another print of theirs counts by its balances, keep no
    # later reading of its original waiting.
    counts = summary.get("reason_counts", {})
    held = HOLD in request and not (replacing and counts.get(ANSWERED_REASON, 0) + counts.get(BALANCED_REASON, 0) == len(request[HOLD]))
    deliberate = summary.get("profile") in {
        *table_import.RETAINED_CSV_SOURCE_PROFILES, *table_import.CSV_TAIL_ORDINARY_PROFILES,
        table_import.BANK_FEEDBACK39_WORKBOOK_PROFILE,
        table_import.DEPOSIT_DIRECTION_TRIAL_PROFILE, table_import.REPORTED_PERSONNEL_FEEDBACK_PROFILE,
        table_import.REPORTED_SUBACCOUNT_FIELDS_PROFILE, table_import.SCOPED_SHORT_ADDRESS_FEEDBACK_PROFILE,
        table_import.SCOPED_CLIENT_FEEDBACK_PROFILE}
    # Same-use text columns only offer an optional choice of summary or
    # channel wording; they never withhold an otherwise automatic upload.
    deliberate = (deliberate or posting_owner.KEY in request or held
                  or _stored_direction_alternatives(request)
                  or bool(request.get(table_import.SOURCE_POSTING_HOLDS_KEY)))
    if (summary.get("unresolved") and not summary.get("accepted")
            and {"invalid_currency", "unknown_unit", "conflicting_unit", "currency_unit_conflict", "conflicting_field", pdf_ledger.REASON}.intersection(
                summary.get("reason_counts", {}))):
        deliberate = True
    return deliberate or reference_basis is not None or bool(
        result.get("reference_policy_available") and reference_choice_conflict)


async def _upload(case_id, file, surface, *, resolve_evidence=False, intake_trial=False, receive=None, preview_id=None):
    pdf = intake_trial and Path(file.filename or "").suffix.lower() == ".pdf"
    with _naming_redo_preview():
        return await _execute_preview(_upload_sync, case_id, file.file, file.filename, surface, resolve_evidence,
                                      intake_trial, receive=receive if pdf else None, waiting=receive,
                                      progress=(case_id, preview_id) if preview_id else None)


async def upload(case_id, file, *, intake_trial=False, receive=None, preview_id=None):
    return await _upload(case_id, file, "v1", intake_trial=intake_trial, receive=receive, preview_id=preview_id)


async def legacy_upload(file, case_id=None):
    return await _upload(case_id, file, "legacy")


def _directory_preview_sync(cancelled, case_id, files, surface, intake_trial=False):
    """Preserve relative paths/bytes in one registered original before preview.

    Starlette admits at most 1000 multipart files. Use the same explicit bound
    here; larger exports can be supplied as a bounded ZIP archive instead.
    """
    _cid(case_id)
    if not files or len(files) > 1000:
        raise ServiceError(400, "directory_file_count", "目录一次支持1至1000个文件；更大目录请使用ZIP")
    names, total, members = set(), 0, []
    for file in sorted(files, key=lambda item: item.filename or ""):
        name = file.filename or ""
        if name.endswith("/"):
            raise ServiceError(400, "unsafe_directory_path", "目录文件必须有明确的相对文件名")
        try:
            name = table_archive._path(name)
        except table_import.TableImportError:
            raise ServiceError(400, "unsafe_directory_path", "目录包含不安全或不明确的相对路径") from None
        if name in names:
            raise ServiceError(400, "duplicate_directory_path", "目录包含重复相对路径")
        names.add(name)
        if len(name.encode("utf-8")) > 4096 or name.endswith("/"):
            raise ServiceError(400, "unsafe_directory_path", "目录相对路径超出支持范围")
        size = _upload_size(file.file)
        total += size
        if size > table_archive.MAX_MEMBER_BYTES or total > _max_upload:
            raise ServiceError(400, "file_too_large", "目录原件累计超过300MB或单文件超过256MB，请分包上传")
        members.append((name, file.file))
    # Anonymous, operation-private disk storage; no complete ZIP in memory and
    # no unregistered permanent original if construction or parsing fails.
    with tempfile.TemporaryFile(mode="w+b", prefix="funds-trace-preview-", dir=db.DATA_DIR) as source:
        total = 0
        with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for name, member in members:
                if cancelled.is_set():
                    raise _PreviewCancelled()
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                size = 0
                with archive.open(info, "w") as target:
                    for block in iter(lambda: member.read(1024 * 1024), b""):
                        if cancelled.is_set():
                            raise _PreviewCancelled()
                        size += len(block)
                        total += len(block)
                        if size > table_archive.MAX_MEMBER_BYTES or total > _max_upload:
                            raise ServiceError(400, "file_too_large", "目录原件累计超过300MB或单文件超过256MB，请分包上传")
                        target.write(block)
        return _upload_sync(cancelled, case_id, source, _DIRECTORY_ORIGINAL, surface, True, intake_trial, trial_members=intake_trial)


async def upload_directory(case_id, files, *, surface="v1", intake_trial=False, receive=None, preview_id=None):
    with _naming_redo_preview():
        return await _execute_preview(_directory_preview_sync, case_id, files, surface, intake_trial, waiting=receive,
                                      progress=(case_id, preview_id) if preview_id else None)


def _reference_non_number_facts(rows):
    return {row["_source_row"]: import_validation._facts({**row, "trade_no": ""}) for row in rows}


def _retry_enabled(request):
    return return_interval.saved(_session_reading(request, return_interval.RECEIPT_KEY))


def _explicit_statement(request):
    return statement_evidence.saved(_session_reading(request, statement_evidence.RECEIPT_KEY))


def _unit_version(request):
    return unit_statement_reading.saved(_session_reading(request, unit_statement_reading.RECEIPT_KEY))


def _reading_options(session, request):
    """Read a saved session's source as its preview did: by its file name and its reading (L9)."""
    return {"source_name": session["filename"],
            "structure_reading": table_structure_reading.session_reading(_session_reading(request, table_structure_reading.RECEIPT_KEY)),
            # L8: and by its amount-sign reading.
            "amount_sign": table_amount_sign.session_read(request),
            "retry_balance": _retry_enabled(request),
            "explicit_statement": _explicit_statement(request),
            "long_numbers": _session_reading(request, long_number_reading.RECEIPT_KEY) == long_number_reading.VERSION,
            "unit_statement": _unit_version(request),
            "identity_complement": identity_reading.saved(_session_reading(request, identity_reading.RECEIPT_KEY)),
            **_member_reading_options(request)}


def _member_reading_options(request):
    """How a saved archive session reads its members: isolation, and as one batch of a larger upload."""
    return {"member_isolation": request.get(_MEMBER_ISOLATION), "upload_notes": _batch_notes(request),
            "defer_unreadable": _BATCH in request, "member_mappings": import_column_decision.member_mappings(request)}


def _before_reference_rule(source, session, request, proof):
    baseline = _parse(source, suffix=session["suffix"], table_profile=_table_profile(session),
                      **_reading_options(session, request),
                      intake_policy=request.get(_INTAKE_KEY),
                      transaction_status_policy=request.get(_TRANSACTION_STATUS_POLICY),
                      narrative_decisions=request.get(_NARRATIVE_DECISIONS) is True)
    try:
        plan = baseline[0].attrs["table_plan"]
        if fallback_rows := proof.get("fallback_rows"):
            expected = set(fallback_rows)
            eligible = {record["record_no"] for record in plan["records"]
                        if record["source_row"] in expected and record["disposition"] == "accepted"
                        and record["details"].get("trade_no_basis") == "legacy_voucher_fallback"}
            if len(eligible) != len(expected):
                raise ServiceError(422, "reference_layout_not_admitted", "原件缺号与既有凭证填补的范围不符")
            numbers = {row["_source_row"]: "" if row["_source_row"] in eligible else row["trade_no"]
                       for row in baseline[4]}
            return _reference_non_number_facts(baseline[4]), set(), numbers
        disagreement_rows = set(proof["differing_rows"])
        eligible = {record["record_no"] for record in plan["records"]
                    if record["source_row"] in disagreement_rows and record["disposition"] == "unresolved"
                    and record["reason_code"] == "conflicting_field"
                    and record["details"].get("validation_issues") == "conflicting_field"}
        prior_facts = _reference_non_number_facts(baseline[4])
        if len(prior_facts) != proof["previous_accepted"]:
            # Mixed history was rejected at entry. An active verified copy
            # can reduce the count shown by the unverified preview. Rebind
            # that count while keeping every original fact in prior_facts.
            if not _reference_history_conflicts(session, verified=False):
                raise ServiceError(422, "reference_layout_not_admitted", "原预览可办理的记录范围无法核对")
            evidence_resolution.operation_context(baseline, session["sha256"])
            _bind_feedback_plan(session["case_id"], baseline)
            _bind_table_plan(session["case_id"], baseline, source=session)
            if len(baseline[4]) != proof["previous_accepted"]:
                raise ServiceError(422, "reference_layout_not_admitted", "原预览可办理的记录范围无法核对")
        return prior_facts, eligible, None
    finally:
        _close_staging(baseline)


def _repreview(case_id, import_id, *args, **options):
    """``_read_again``; a large original is read without the local models on a small computer."""
    with retained_without_models(import_id):
        return _read_again(case_id, import_id, *args, **options)


def _read_again(case_id, import_id, body, surface, *, replay_frozen=False, apply_physical_layout=False, trial_roles=False,
               trial_layout_decision=None, field_note_policy=None, reference_trial=None, reference_rule=False, subaccount_choice=None, posting_ballot=None):
    with db.transaction():
        session = _session(case_id, import_id, surface, bind=True)
        if session["stage"] in _active_stages or session["stage"] == "done":
            raise ServiceError(409, "import_already_started", "任务已开始或已完成，请查看导入进度")
        revision = body.revision if apply_physical_layout else getattr(body, "ready_revision", None)
        same_mapping = (not apply_physical_layout and body.mode == session["mode"]
                        and body.mapping == json.loads(session["mapping_json"] or "{}"))
        if surface == "v1" and revision is not None:
            # Expiry ends the evidence grant. Only a plain echo of the saved
            # history entry may read the original anew and issue a new revision.
            renew = (same_mapping and not any((trial_roles, trial_layout_decision, field_note_policy, reference_trial,
                                               reference_rule, subaccount_choice, posting_ballot))
                     and getattr(body, "model_fields_set", vars(body).keys()) <= {"mode", "mapping", "ready_revision"})
            import_ready_evidence.require_revision(session, revision, renew=renew)
        request = json.loads(session.get("request_json") or "{}")
        request.pop(_ACCEPTED_REVISION, None)
        # What the user confirms next is the preview, its rows' answers included, no longer those answers alone.
        request.pop(import_column_decision.ANSWERING, None)
        request.pop(import_column_decision.FIRST_READING, None)
        if revision is None:
            require_replacement(session, request, bind=True, repreview=True)
            if (surface == "v1" and session["stage"] == "ready" and (
                    import_ready_evidence.requires_revision(session, request) or import_column_decision.frozen(request)
                    or import_column_decision.said(request)
                    or (request.get(import_ready_evidence._KEY) and request.get("_table_overrides") and not same_mapping))):
                raise ServiceError(409, "ready_evidence_stale", "字段确认已更新，请重新打开导入记录")
        stored_profile = request.get("_table_profile")
        refresh_account_feedback = stored_profile == table_import.AMBIGUOUS_CSV_SOURCE_PROFILE
        refresh_account_listing = stored_profile == table_import.reported_account_material.PREVIOUS_LISTING_PROFILE
        if refresh_account_listing:
            if surface != "v1" or apply_physical_layout or session["suffix"] != ".csv":
                raise ServiceError(409, "preview_changed", "请用留存原件重新核对短行位置")
            profile = table_import.reported_account_material.LISTING_PROFILE
        elif refresh_account_feedback:
            if (surface != "v1" or apply_physical_layout or session["suffix"] != ".csv"
                    or request.get(_INTAKE_KEY) != _INTAKE_POLICY):
                raise ServiceError(409, "preview_changed", "旧预览的来源用途不明确，请用原件重新上传")
            profile = table_import.STANDALONE_ACCOUNT_FEEDBACK_PROFILE
        else:
            profile = _table_profile(session)
        refresh_bank_workbook = (
            surface == "v1" and profile in {table_import.VOUCHER_REFERENCE_PROFILE,
                                             table_import.PREVIOUS_BANK_FEEDBACK39_WORKBOOK_PROFILE}
            and session["suffix"] == ".xlsx"
            and not (apply_physical_layout or request.get(_CONFIRMED_LAYOUT) or request.get(_INTAKE_KEY)
                     or request.get("reference_policy") or _table_overrides(session)
                     or getattr(body, "reference_policy", None))
            and body.mode == session["mode"] == "B" and body.mapping == json.loads(session["mapping_json"])
            and table_import.is_bank_feedback39(json.loads(session["columns_json"] or "[]")))
        if profile == table_import.PREVIOUS_BANK_FEEDBACK39_WORKBOOK_PROFILE:
            if not refresh_bank_workbook:
                raise ServiceError(409, "preview_changed", "请沿用原工作簿映射重新核对收付端点用途")
            profile = table_import.VOUCHER_REFERENCE_PROFILE
        refresh_direct_endpoints = profile == table_import.PREVIOUS_CSV_DIRECT_ORIGINAL_PROFILE
        if profile in table_import.CSV_DIRECT_ORIGINAL_PROFILES:
            if (surface != "v1" or apply_physical_layout or body.mode != session["mode"]
                    or body.mapping != json.loads(session["mapping_json"])):
                raise ServiceError(409, "preview_changed", "请按当前原件预览核对原报收付端点")
            if refresh_direct_endpoints:
                profile = table_import.VOUCHER_REFERENCE_PROFILE
        refresh_source_scope = profile == table_import.PREVIOUS_CSV_SOURCE_COLUMN_PROFILE
        if refresh_source_scope:
            if surface != "v1" or not revision:
                raise ServiceError(409, "preview_changed", "请按当前原件重新核对来源表区")
            profile = table_import.CSV_SOURCE_COLUMN_PROFILE
            # An old choice was offered before its row scope was proved.
            request.pop(source_column_use.CHOICES, None)
        refresh_reported_marker = profile == table_import.PREVIOUS_CSV_REPORTED_MARKER_HEADER_PROFILE
        if refresh_reported_marker:
            if surface != "v1" or apply_physical_layout:
                raise ServiceError(409, "preview_changed", "请按留存原件重新核对方向用途")
            profile = table_import.CSV_REPORTED_MARKER_HEADER_PROFILE
        refresh_reported_header = profile in {table_import.PREVIOUS_CSV_REPORTED_HEADER_PROFILE,
                                               table_import.CSV_TYPED_REPORTED_HEADER_PROFILE}
        if refresh_reported_header:
            if surface != "v1" or apply_physical_layout:
                raise ServiceError(409, "preview_changed", "请按同一原件重新核对原报账号与卡号")
            profile = table_import.CSV_REPORTED_HEADER_PROFILE
        from . import ordinary_book_review
        request.pop(ordinary_book_review.KEY,None)
        from . import ordinary_posting_review as posting_owner
        financial_scope = posting_owner.for_repreview(session,request,body,revision,posting_ballot)
        if financial_scope and any((apply_physical_layout,trial_roles,trial_layout_decision,field_note_policy,reference_trial,reference_rule,subaccount_choice)):
            raise ServiceError(409,"posting_mapping_changed","限定核对不得改变原件字段职责")
        refresh_direction_book = profile in table_import.PREVIOUS_CSV_DIRECTION_ROWS_PROFILES
        if refresh_direction_book:
            if surface != "v1":
                raise ServiceError(409, "preview_changed", "请按当前原件重新核对方向所指账方")
            profile = table_import.CSV_REPORTED_DIRECTION_ROWS_PROFILE
        column_edits = getattr(body, "column_edits", None)
        if column_edits is not None:
            supported = (profile in table_import.CSV_COLUMN_USE_PROFILES | table_import.EDITABLE_REPORTED_HEADER_PROFILES
                         or request.get(source_column_use.TEXT_POLICY) is True)
            if not supported or surface != "v1" or not revision or apply_physical_layout:
                raise ServiceError(409, "preview_changed", "请按当前来源预览修改原列用途")
            request[source_column_use.CHOICES] = [item.model_dump() for item in column_edits]
        stated_flags = getattr(body, "direction_values", None)
        if stated_flags is not None:
            if surface != "v1" or not revision or apply_physical_layout or profile not in (
                    *table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES):
                raise ServiceError(409, "preview_changed", "请按当前来源预览指定收支含义")
            import_column_decision.state_flags(request, [item.model_dump() for item in stated_flags])
        stated_parties = getattr(body, "party_columns", None)
        if stated_parties is not None:
            if surface != "v1" or not revision or apply_physical_layout or profile not in (
                    *table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES):
                raise ServiceError(409, "preview_changed", "请按当前来源预览指定列的含义")
            import_column_decision.state_parties(request, [item.model_dump() for item in stated_parties])
        stated_members = getattr(body, "member_mappings", None)
        if stated_members is not None:
            if surface != "v1" or not revision or apply_physical_layout or profile not in table_archive.SUPPORTED_PROFILES:
                raise ServiceError(409, "preview_changed", "请按当前压缩包预览改选文件字段")
            for item in stated_members:
                if item.mapping is not None and not set(item.mapping) <= set(table_import.mapping_fields(profile)):
                    raise ServiceError(422, "invalid_mapping", "表格映射字段不存在或不明确，请重新预览")
                _reject_document_number_mapping(item.mapping or {})
            import_column_decision.state_members(request, [item.model_dump() for item in stated_members])
        column_choice = getattr(body, "column_decisions", None)
        released = False
        if column_edits is not None or not same_mapping:
            # The user decides this mapping now; a frozen model choice no longer applies.
            if column_choice is not None:
                raise ServiceError(422, "column_decision_invalid", "请在同一预览中确认映射建议")
            # A stated layout or edited columns name every column anew: nothing earlier is kept.
            named = getattr(body, "mapping", None) if column_edits is None else None
            earlier = json.loads(session["mapping_json"] or "{}") if named else {}
            import_column_decision.supersede(request, {
                field for field, column in (named or {}).items() if earlier.get(field) == column})
        elif (surface == "v1" and column_choice is None and not financial_scope
              and "reference_policy" not in getattr(body, "model_fields_set", vars(body))):
            released = import_column_decision.release_unqualified(request)
        if column_choice is not None:
            if ("reference_policy" in body.model_fields_set
                    and body.reference_policy != request.get("reference_policy")
                    and any(not choice.confirmed_by_user and not choice.rejected_by_user for choice in column_choice)):
                raise ServiceError(422, "column_decision_invalid", "自动映射不能同时更改编号读法")
            if surface != "v1" or profile not in (*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES) or any(
                    (trial_roles, trial_layout_decision, field_note_policy, reference_trial, subaccount_choice,
                     financial_scope)):
                raise ServiceError(422, "column_decision_unsupported", "此来源暂不支持采用映射建议")
            import_column_decision.admit(case_id, import_id, session, request, column_choice, revision,
                                         replay_frozen=replay_frozen)
        refresh_short_header = profile == table_import.PREVIOUS_CSV_SHORT_HEADER_BANK_PROFILE
        if refresh_short_header:
            profile = table_import.CSV_SHORT_HEADER_BANK_PROFILE
        previous_ordinary_money = (_previous_ordinary_money(session, request, profile)
                                   and bool(json.loads(session["mapping_json"] or "{}").keys() & _MONEY_MAPPING_FIELDS))
        # These historical readers did not understand transaction unit columns.
        # Refresh on the original upload with today's reader before any write.
        # The two before the header reader also count a posting again whose stored number was altered.
        previous_generic_archive = (profile in {table_archive.HEADER_PROFILE, table_archive.CANCELLATION_PROFILE,
                                                table_archive.REFERENCE_PROFILE}
                                    and request.get(SOURCE_CURRENCY_INTERPRETATION_KEY) in (None, 1))
        if previous_ordinary_money and profile in _PRE_FINANCIAL_TABLE_PROFILES:
            profile = table_import.VOUCHER_REFERENCE_PROFILE
        elif previous_generic_archive:
            profile = table_archive.PROFILE
        if subaccount_choice is not None:
            items = request.get(_INTAKE_ITEMS, ())
            if profile != table_import.VOUCHER_REFERENCE_PROFILE or not revision:
                raise ServiceError(409, "subaccount_preview_changed", "已有处置或来源已发生变化")
            if not items:
                with _source(session, snapshot=True) as previous:
                    prior = _parse(previous, suffix=session["suffix"], table_profile=profile,
                                   **_reading_options(session, request))
                try:
                    items = _intake_materials(prior)
                finally:
                    _close_staging(prior)
            if not items or any(item["accepted"] or item["auxiliary"] for item in items):
                raise ServiceError(409, "subaccount_preview_changed", "不能改写此前已核的记录或资金")
            request[_INTAKE_KEY] = _INTAKE_POLICY
            profile = table_import.CHECKED_SUBACCOUNT_PROFILE
            request["_table_profile"] = profile
        layout = request.get(_CONFIRMED_LAYOUT)
        if (profile in table_import.RETAINED_CSV_SOURCE_PROFILES | table_import.STANDALONE_MATERIAL_PROFILES
                    or profile == table_import.reported_account_material.LISTING_PROFILE):
            _validate_source_only_request(body, profile, apply_physical_layout=apply_physical_layout)
        if profile == table_import.CSV_TAIL_REFERENCE_PROFILE and (
                apply_physical_layout or body.mode != session["mode"] or body.mapping != json.loads(session["mapping_json"])
                or "reference_policy" in body.model_fields_set and reference_trial is None
                and body.reference_policy != request.get("reference_policy")):
            raise ServiceError(422, "invalid_reference_policy", "末行缺格的编号用途仅可按原列核证")
        if profile in table_import.CSV_TAIL_ORDINARY_PROFILES and (
                apply_physical_layout or body.mode != session["mode"] or body.mapping != json.loads(session["mapping_json"])
                or getattr(body, "reference_policy", None) is not None):
            raise ServiceError(422, "invalid_mapping", "末行缺格仅按已核证的原表字段办理")
        if profile in table_import.DEPOSIT_CSV_TRIAL_PROFILES and (
                apply_physical_layout or body.mode != "B" or body.mapping != json.loads(session["mapping_json"])
                or getattr(body, "reference_policy", None) is not None):
            raise ServiceError(422, "deposit_direction_fixed", "存取款方向仅按本次核证的原表范围办理")
        if profile in _PDF_PROFILES:
            if apply_physical_layout:
                raise ServiceError(422, "invalid_pdf_mapping", "PDF 原页不使用表格布局映射")
            _validate_pdf_request(body, profile)
            if profile in _PDF_TEXT_READERS:
                with _source(session, snapshot=True) as original:
                    parsed = _pdf_text_parsed(
                        _read_pdf_text(original, session["size_bytes"], session["sha256"], profile), profile)
            else:
                _source(session)
                try:
                    parsed = _pdf_parsed(session, request.get("_pdf_plan"))
                except import_validation.IntegrityError:
                    raise ServiceError(409, "pdf_plan_changed", "冻结 PDF 复核结果无法核对，请重新上传原件") from None
            result = _preview_result(session, parsed, legacy=surface == "legacy")
            if profile == pdf_text_observations.PAGE_PROFILE:
                request[_INTAKE_ITEMS] = _intake_materials(parsed)
                db.x("update import_sessions set request_json=? where import_id=?", [_json(request), import_id])
            now = _now()
            db.x("update import_sessions set stage='ready',error_code=null,updated_at=?,expires_at=? where import_id=?",
                 [now, now + dt.timedelta(days=7), import_id])
            db.x("delete from import_file_gc where import_id=?", [import_id])
            result["automatic"] = True
            return result
        if apply_physical_layout:
            prior_code_layout = layout if (trial_roles and layout and layout.get("field_notes_policy")
                                           == table_import.table_source_roles.CODED_FIELD_NOTE_POLICY) else None
            if prior_code_layout is not None:
                field_note_policy = prior_code_layout["field_notes_policy"]
                trial_layout_decision = request.get(_TRIAL_LAYOUT_DECISION)
            layout = import_ready_evidence.confirmed_layout(
                session, body, profile, scoped_notes=trial_roles,
                evidence_layout=trial_roles and trial_layout_decision is not None,
            )
            if prior_code_layout is not None and layout["regions"] != prior_code_layout["regions"]:
                raise ServiceError(409, "trial_source_role_conflict", "原件用途码已核定当前物理表区和本方原列")
            if trial_roles and field_note_policy is not None:
                layout["field_notes_policy"] = field_note_policy
            if trial_roles:
                from . import import_column_trial

                if import_column_trial.mapping_conflict(session, layout["regions"]):
                    raise ServiceError(409, "trial_source_role_conflict", "原件说明与所选物理列冲突，请调整映射")
        elif layout and (revision is None or body.mode != session["mode"] or body.mapping != json.loads(session["mapping_json"])):
            raise ServiceError(409, "preview_changed", "已确认物理表区须按同一预览使用或重新确认表区")
        import_preview_cache.discard(import_id)
        columns = json.loads(session["columns_json"] or "[]")
        frozen_mapping = json.loads(session["mapping_json"] or "{}")
        # A physical-layout request carries regions instead of one whole-file
        # mapping, so the retained-selection refreshes below do not apply to it.
        chosen_mapping = None if apply_physical_layout else body.mapping
        direction_alternatives = _ordinary_direction_alternatives(session, request, profile)
        if (chosen_mapping is not None and direction_alternatives and not _stored_direction_alternatives(request)
                and body.mapping == frozen_mapping):
            directions, amounts = table_import.stored_direction_alternative_labels(columns, profile)
            chosen_mapping = {field: column for field, column in chosen_mapping.items()
                              if not (column in directions and field != "direction" or field == "direction" and column in amounts)}
        if (chosen_mapping is not None and profile in table_import.ORDINARY_COUNTER_BANK_ROLE_PROFILES
                and not _stored_bank_name_policy(request) and body.mapping == frozen_mapping
                and chosen_mapping.get("counter_bank") in table_import.stored_counter_bank_name_columns(columns, profile)):
            # Refresh a retained old selection on the same physical column.
            # Only the proved bank name is kept; other manual choices survive.
            chosen_mapping = {field: column for field, column in chosen_mapping.items() if field != "counter_bank"}
        refresh_tab_bank_role = table_import.needs_tab_counter_bank_refresh(columns, profile)
        if refresh_tab_bank_role:
            profile = table_import.COUNTER_BANK_NAME_TAB_PROFILE
        refresh_pdf_members = False
        with _source(session, snapshot=True) as source:
            try:
                refresh_endpoints = _old_reported_endpoint_scope(session, profile) and (
                    table_import.reported_endpoint_repreview_profile(source, session["suffix"], structure_reading=True))
                if _reported_header_has_preamble(profile, request):
                    scope = table_import._reported_header_plan(table_import._bytes(source))
                    if scope and scope["profile"] == table_import.CSV_REPORTED_MARKER_HEADER_PROFILE:
                        profile = table_import.CSV_REPORTED_MARKER_HEADER_PROFILE
                        refresh_reported_marker = True
            except table_import.TableImportError as exc:
                raise ServiceError(422, "invalid_table_file", str(exc)) from exc
            if refresh_endpoints:
                profile = refresh_endpoints
            if (profile == table_archive.BANK_SOURCE_EVIDENCE_PROFILE and request.get(_MEMBER_ISOLATION)
                    and not request.keys() & {_INTAKE_KEY, _PDF_MEMBER_OBSERVATIONS}
                    and ".pdf" in (table_archive.leaf_readings(source) or ())):
                # Previewed when a PDF in an archive was only kept, not read.
                profile, refresh_pdf_members = table_archive.BANK_SOURCE_XLS_PROFILE, True
            source.seek(0)
            is_table = profile in (*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES)
            overrides = bool(layout) or is_table and (_table_overrides(session) or body.mode != session["mode"]
                                                     or body.mapping != frozen_mapping)
            if is_table and not layout:
                _table_mapping(body.mode, chosen_mapping, columns, profile=profile, reject_nonposting_amounts=True)
                # 付款方账号 alone in a statement may well be its own account.
                own = body.mapping.get("self_account")
                if body.mode == "B" and own and own != json.loads(session["mapping_json"]).get("self_account") and own in {
                        column for field, column in body.mapping.items() if not field.startswith(("self_", "payer_", "payee_"))}:
                    raise ServiceError(422, "invalid_mapping", "所选本方账号列已作其他用途，请先改选那一项")
                if overrides and profile in table_archive.SUPPORTED_PROFILES:
                    raise ServiceError(422, "invalid_mapping", "反馈包按成员独立校验，不能使用整包字段覆盖")
                if (surface == "v1" and request.get(_INTAKE_KEY) == _INTAKE_POLICY
                        and body.mapping != json.loads(session["mapping_json"])
                        and table_import.mapping_contradicts_source_roles(columns, body.mapping, profile)):
                    raise ServiceError(422, "invalid_mapping", "原表头已明确该列的其他职责，不能采用这项映射")
            explicit_reference_policy = ("reference_policy" in getattr(body, "model_fields_set", vars(body))
                                         and (profile != table_import.CSV_TAIL_REFERENCE_PROFILE or reference_trial is not None))
            reference_policy = body.reference_policy if explicit_reference_policy else request.get("reference_policy")
            if reference_policy is not None and (surface != "v1" or profile not in table_import.VOUCHER_REFERENCE_PROFILES):
                raise ServiceError(422, "invalid_reference_policy", "引用策略仅适用于新版单文件表格的 v1 预览")
            clear_reference_trial = explicit_reference_policy or apply_physical_layout or overrides
            reference_proof = reference_trial or (None if clear_reference_trial else request.get(_REFERENCE_COLUMNS_TRIAL))
            if reference_proof is not None and _reference_history_conflicts(session, verified=True):
                raise ServiceError(409, "reference_original_active", _errors["reference_original_active"])
            if reference_trial is not None:
                prior_facts, eligible, expected_numbers = _before_reference_rule(source, session, request, reference_trial)
                source.seek(0)
            use_request_mapping = not layout and (not is_table or overrides)
            refresh_ordinary_money = (previous_ordinary_money and not refresh_endpoints and not overrides
                                      and not (explicit_reference_policy or reference_trial))
            if use_request_mapping and chosen_mapping is not None:
                # V1 also restored a cleared field in a manually edited preview.
                # Drop only the ambiguous echo, preserving other user choices.
                if is_table and (echoes := _legacy_identity_echoes(session, request, profile, frozen_mapping)):
                    chosen_mapping = {k: v for k, v in chosen_mapping.items()
                                      if k not in echoes or v != frozen_mapping.get(k)}
                # The frozen fields' own echo stays a model choice, not a manual one.
                chosen_mapping = import_column_decision.mapping_without_frozen(request, chosen_mapping)
            parsed = _parse(source, body.mode if use_request_mapping else None,
                            chosen_mapping if use_request_mapping else None, suffix=session["suffix"],
                            model_columns=import_column_decision.regions(request),
                            region_readings=import_column_decision.region_readings(request),
                            source_name=session["filename"],
                            feedback_profile=_feedback_profile(session) if session["suffix"] == ".zip" else None,
                            table_profile=profile, reference_policy=reference_policy, verified_reference=reference_proof,
                            reported_bank_name_roles=True,
                            direction_alternatives=direction_alternatives,
                            reported_direction_codes=(surface == "v1" and not overrides
                                                      and request.get(_INTAKE_KEY) != _INTAKE_POLICY),
                            source_column_edits=request.get(source_column_use.CHOICES),
                            transaction_text_columns=request.get(source_column_use.TEXT_POLICY) is True,
                            subaccount_choice=subaccount_choice, manual_mapping_evidence=overrides, confirmed_layout=layout,
                            posting_selection=financial_scope,
                            intake_policy=request.get(_INTAKE_KEY),
                            _auto_event_profile=refresh_ordinary_money or refresh_direct_endpoints or refresh_bank_workbook,
                            retain_physical_csv=refresh_direct_endpoints,
                            transaction_status_policy=request.get(_TRANSACTION_STATUS_POLICY),
                            pdf_member_observations=request.get(_PDF_MEMBER_OBSERVATIONS) is True,
                            **_member_reading_options(request),
                            narrative_decisions=request.get(_NARRATIVE_DECISIONS) is True)
        try:
            if (is_table and not layout and overrides and chosen_mapping
                    and table_import.query_holder_requires_region(
                        parsed[0].attrs.get("table_plan") or {}, columns, chosen_mapping, profile)):
                raise ServiceError(422, "invalid_mapping", "查询条件中的户名须按表区核对，不能整份文件改选")
            if (reference_trial is not None and not (reference_rule and expected_numbers is not None)
                    and parsed[5]["accepted"] <= reference_trial["previous_accepted"]):
                raise ServiceError(422, "reference_layout_not_admitted", "分列试算未增加可采纳的原始交易记录")
            if import_column_decision.frozen(request):
                import_column_decision.check_applied(session, request, parsed[0].attrs.get("table_plan"))
            import_column_decision.settle_flags(request, parsed[0].attrs.get("table_plan"), stated_flags is not None)
            import_column_decision.settle_parties(request, parsed[0].attrs.get("table_plan"), stated_parties is not None)
            import_column_decision.check_members(request, parsed[0].attrs.get("table_plan"))
            evidence_resolution.operation_context(parsed, session["sha256"])
            # A reviewed re-read previews again as a fresh upload without the registration it replaces.
            replacing = frozenset({request[REREAD_REPLACES_KEY]}) if request.get(REREAD_REPLACES_KEY) else frozenset()
            _bind_feedback_plan(session["case_id"], parsed, replacing)
            _bind_table_plan(session["case_id"], parsed, source=session, excluded_sources=replacing, reviewed=True)
            if reference_trial is not None:
                selected_facts = _reference_non_number_facts(parsed[4])
                additions = selected_facts.keys() - prior_facts.keys()
                if expected_numbers is not None:
                    facts_changed = (selected_facts != prior_facts or expected_numbers != {
                        row["_source_row"]: row["trade_no"] for row in parsed[4]})
                else:
                    facts_changed = (not additions or not additions <= eligible
                                     or any(selected_facts.get(number) != facts for number, facts in prior_facts.items()))
                if facts_changed:
                    raise ServiceError(422, "reference_layout_not_admitted", "分列试算未能保全既有事实并解决编号冲突")
            now = _now()
            renewed = revision and (session["revoked_revision"] == revision or session["expires_at"] <= now)
            if renewed:
                require_replacement(session, request, bind=True)
                # A held unversioned request cannot consume the renewed preview.
                db.x("update import_sessions set revoked_revision=? where import_id=?", [revision, import_id])
            db.x("""update import_sessions set mode=?,mapping_json=?,columns_json=?,stage='ready',error_code=null,
                      updated_at=?,expires_at=? where import_id=?""",
                 [parsed[2], _json(parsed[3]), _json(list(parsed[0].columns)), now, now + dt.timedelta(days=7), import_id])
            db.x("delete from import_file_gc where import_id=?", [import_id])
            request.pop(_HISTORY_ADMISSION, None)
            if bound_plan := parsed[0].attrs.get("table_plan") or parsed[0].attrs.get("feedback_plan"):
                _remember_history_admission(request, bound_plan)
            if not is_table:
                # Only this binding is refreshed; the rest of a feedback
                # package's stored request stays as its preview wrote it.
                kept = json.loads(session.get("request_json") or "{}")
                if kept.get(_HISTORY_ADMISSION) != request.get(_HISTORY_ADMISSION):
                    kept.pop(_HISTORY_ADMISSION, None)
                    if _HISTORY_ADMISSION in request:
                        kept[_HISTORY_ADMISSION] = request[_HISTORY_ADMISSION]
                    session["request_json"] = _json(kept) if kept else None
                    db.x("update import_sessions set request_json=? where import_id=?", [session["request_json"], import_id])
            if is_table:
                request.update(mode=parsed[2], mapping=parsed[3], _table_overrides=overrides,
                               _manual_mapping_evidence_v1=overrides)
                request[SOURCE_CURRENCY_INTERPRETATION_KEY] = SOURCE_CURRENCY_INTERPRETATION_VERSION
                from .import_posting_overlap import POSTING_IDENTITY_KEY, POSTING_IDENTITY_VERSION
                request[POSTING_IDENTITY_KEY] = POSTING_IDENTITY_VERSION
                request[READINGS_KEY] = _current_readings()
                if request.get(_MEMBER_ISOLATION):
                    _remember_member_readings(request, parsed)
                if str(request.get(_READING, "")).startswith("pdf-"):
                    request[_READING] = pdf_tables.READING
                if table_plan := parsed[0].attrs.get("table_plan"):
                    _remember_bank_name_policy(request, table_plan)
                    _remember_direction_policies(request, table_plan)
                    _remember_source_posting_holds(request, table_plan)
                    _remember_posting_overlap(request, table_plan)
                    if not table_plan.get(source_column_use.TEXT_POLICY):
                        request.pop(source_column_use.TEXT_POLICY, None)
                    if financial_scope:
                        posting_owner.bind_ready(request,financial_scope,table_plan,session)
                if (previous_ordinary_money or previous_generic_archive or refresh_endpoints or refresh_direct_endpoints or refresh_bank_workbook
                        or refresh_tab_bank_role or refresh_short_header or refresh_source_scope or refresh_direction_book
                        or refresh_reported_header or refresh_reported_marker or refresh_account_feedback
                        or refresh_account_listing or refresh_pdf_members):
                    request["_table_profile"] = parsed[0].attrs["table_plan"]["profile"]
                if previous_ordinary_money and surface == "v1":
                    request[_REFRESHED_MONEY_READY] = True
                if layout:
                    plan = parsed[0].attrs["table_plan"]
                    if not table_import.confirmed_plan_admissible(plan, layout["policy"]):
                        raise ServiceError(409, "layout_preview_changed", "当前案件中存在来源冲突，请重新核对预览")
                    request[_CONFIRMED_LAYOUT] = {
                        **layout, "plan_sha256": plan["_confirmed_layout_sha256"],
                        "bound_plan_sha256": table_import.confirmed_plan_sha256(plan),
                    }
                    if apply_physical_layout:
                        request.pop(_TRIAL_LAYOUT_DECISION, None)
                        if trial_layout_decision is not None:
                            request[_TRIAL_LAYOUT_DECISION] = trial_layout_decision
                if reference_policy is None:
                    request.pop("reference_policy", None)
                else:
                    request["reference_policy"] = reference_policy
                if explicit_reference_policy or apply_physical_layout:
                    request.pop("reference_policy_basis", None)
                if clear_reference_trial and request.pop(_REFERENCE_COLUMNS_TRIAL, None):
                    request.pop("reference_policy_basis", None)
                if reference_trial is not None:
                    request["reference_policy_basis"] = _REFERENCE_RULE_BASIS if reference_rule else _REFERENCE_MODEL_BASIS
                    request[_REFERENCE_COLUMNS_TRIAL] = reference_trial
                if request.get(_INTAKE_KEY) == _INTAKE_POLICY:
                    request[_INTAKE_ITEMS] = _intake_materials(parsed)
                db.x("update import_sessions set request_json=? where import_id=?", [_json(request), import_id])
                session["request_json"] = _json(request)
            result = _preview_result(session, parsed, legacy=surface == "legacy")
            from .import_posting_overlap import HOLD
            if (renewed or (session["revoked_revision"] and request.get(REREAD_REPLACES_KEY))
                    or request.get(_REPLACEMENT_BINDING, {}).get("revoked")
                    or released or posting_owner.KEY in request or HOLD in request or source_column_use.TEXT_POLICY in request
                    or request.get(table_import.SOURCE_POSTING_HOLDS_KEY) or import_column_decision.frozen(request)
                    or import_column_decision.said(request)):
                result["automatic"] = False
            if request.get(_TRIAL_LAYOUT_DECISION, {}).get("origin") == "model_assisted":
                result["layout_model_assisted"] = True
            if surface == "v1":
                import_ready_evidence.remember_preview(import_id, result)
            _tell_rows_read(import_id, parsed)
            return result
        finally:
            _close_staging(parsed)


def repreview(case_id, import_id, body, preview_id=None, *, replay_frozen=False):
    """``preview_id``: a client-chosen id whose progress reports the rows read while this runs."""
    preview_id = _register_preview((case_id, preview_id) if preview_id else None)
    if preview_id is None:
        return _repreview(case_id, import_id, body, "v1", replay_frozen=replay_frozen)
    _preview_progress[preview_id]["admitted"][0] = True
    try:
        with import_progress.reporting(_preview_progress[preview_id]["rows"]):
            return _repreview(case_id, import_id, body, "v1", replay_frozen=replay_frozen)
    finally:
        with _preview_progress_lock:
            _preview_progress.pop(preview_id, None)


def _reference_history_conflicts(session, *, verified):
    """Identical originals may repeat only under the same reference interpretation."""
    return bool(db.q_raw("""select 1 from import_sources s join import_source_operations o
        on o.case_id=s.case_id and o.source_id=s.source_id and o.active
        left join import_sessions prior on prior.case_id=s.case_id and prior.import_id=s.source_id
        where s.case_id=? and s.sha256=? and s.source_id<>? and s.parser_version<>?
        and (coalesce(json_extract_string(prior.request_json, '$._verified_reference_columns_v1.policy')=?, false) <> ?
          or prior.import_id is null and s.parser_version in (select unnest(?::varchar[])) and exists (
              select 1 from import_records r where r.case_id=s.case_id and r.source_id=s.source_id
                and json_extract_string(r.details_json, '$.source_reference_policy')=?))
        limit 1""", [session["case_id"], session["sha256"], session["import_id"], table_import.CSV_TAIL_SOURCE_PROFILE,
                      table_import.VERIFIED_REFERENCE_POLICY, verified, sorted(table_import.VERIFIED_REFERENCE_PROFILES),
                      table_import.VERIFIED_REFERENCE_POLICY]))


def prepare_reference_trial(case_id, import_id, revision, proof, *, rule=False):
    from app.api.models import RepreviewRequest

    session = _session(case_id, import_id)
    body = RepreviewRequest(mode=session["mode"], mapping=json.loads(session["mapping_json"]),
                            ready_revision=revision, reference_policy=table_import.TRANSACTION_REFERENCE_POLICY)
    prepared = _repreview(case_id, import_id, body, "v1", reference_trial=proof, reference_rule=rule)
    return {**prepared, "automatic": False}


def apply_layout(case_id, import_id, body, *, trial_roles=False, trial_layout_decision=None,
                 field_note_policy=None):
    return _repreview(case_id, import_id, body, "v1", apply_physical_layout=True, trial_roles=trial_roles,
                      trial_layout_decision=trial_layout_decision, field_note_policy=field_note_policy)


def legacy_repreview(body):
    return _repreview(body.case_id, body.import_id, body, "legacy")


def _account_values(value):
    if value is None:
        return None
    values = re.split(r"[,，;；\s]+", value.strip()) if isinstance(value, str) else value
    return list(dict.fromkeys(account.strip() for account in values if account.strip()))


def _request(body, mapping):
    return {"mode": body.mode, "mapping": mapping,
            "self_accounts": _account_values(getattr(body, "self_accounts", [])) or [],
            "mark_accounts": _account_values(getattr(body, "mark_accounts", None))}


def _mark_mains(cid, receipt, request):
    row_self = {item["account"]: item.get("name") or "" for item in receipt.get("self_accounts", []) if item.get("account")}
    if request["mark_accounts"] is None:
        mains = row_self
    else:
        mains = {account: row_self.get(account, "") for account in request["mark_accounts"]}
    for account in request["self_accounts"]:
        mains.setdefault(account, "")
    receipt["main_detected"] = []
    for account, name in mains.items():
        marked = mark_automatic(cid, account, name)
        receipt["main_detected"].append({"account": marked["account"], "name": marked["name"]})
    # A batch with no own column (a two-ended table among them) names its main
    # account by the share rule on commit; the button only runs it again (F29).
    if found := detect_without_own_column(cid, int(receipt["batch_id"])):
        if found["account"] not in {item["account"] for item in receipt["main_detected"]}:
            receipt["main_detected"].append({"account": found["account"], "name": found["name"], "basis": found["basis"]})


def _receipt(raw):
    result = {"total": raw.get("total", 0), "ok": raw.get("ok", 0), "skipped": raw.get("skipped", 0),
            "rows_dup": raw.get("rows_dup", 0), "batch_id": str(raw["batch_id"]),
            "bad_examples": raw.get("bad_examples", []), "self_accounts": raw.get("self_accounts", []),
            "self_accounts_count": raw.get("self_accounts_count", 0), "main_matched": raw.get("main_matched", []),
            "accounts_in_batch": raw.get("accounts_in_batch", 0), "main_detected": raw.get("main_detected", [])}
    for key in ("feedback", "table_summary", "source_id", "resolution", "layout_decision", "rows_corrected", "source_corrections",
                "trace_skipped", "trace_withdrawn", "readings", "model_mapping", "column_readings"):
        if key in raw:
            result[key] = raw[key]
    return result


def _structure_reading_profile(parsed):
    plan = parsed[0].attrs.get("table_plan") or {}
    # Fixed bank layouts also read independently worded remarks since v38.
    # Compare the saved selector before committing a stale preview.
    return plan.get("profile") in (table_import.READING_PROFILES | table_import.ARCHIVE_STRUCTURE_PROFILES
                                   | table_import.BANK_SOURCE_PROFILES)


def _reading_outcome(parsed, details=frozenset()):
    """Each record's disposition, its ``details`` keys, and each written row, whole, in source order.

    A row is compared by every field it writes (all but the parser's private
    keys), with its source sheet and row. Of a record's details only those
    the user sees as its outcome are compared (_READING_DETAILS), never a
    basis written as explanation.
    """
    frame, _sheet, _mode, _mapping, rows, _stats = parsed
    plan = frame.attrs.get("table_plan") or {}
    keys = sorted(details)
    records = sorted((record["member_path"], record["source_row"], record["disposition"], record["reason_code"],
                      tuple(str((record.get("details") or {}).get(key)) for key in keys))
                     for record in plan.get("records", ()))
    facts = sorted(json.dumps({key: str(value) for key, value in row.items()
                               if not key.startswith("_") or key in ("_source_sheet", "_source_row")},
                              ensure_ascii=False, sort_keys=True)
                   for row in rows)
    return records, facts


# The session-level readings, by the name a committed source records them
# (importer.SOURCE_READINGS): the current version, and the code a session
# saved before it gets when the reading changes its rows. S0 and S2b add
# their readings here.
READINGS_KEY = "_readings"
_READING_GATES = {
    table_import.CELL_READING_RECEIPT_KEY: (table_import.CELL_READING_VERSION, "cell_reading_repreview"),
    table_structure_reading.RECEIPT_KEY: (table_structure_reading.VERSION, table_structure_reading.REPREVIEW),
    table_amount_sign.RECEIPT_KEY: (table_amount_sign.VERSION, table_amount_sign.REPREVIEW),
    return_interval.RECEIPT_KEY: (return_interval.VERSION, return_interval.REPREVIEW),
    statement_evidence.RECEIPT_KEY: (statement_evidence.VERSION, statement_evidence.REPREVIEW),
    table_import.BALANCE_READING_RECEIPT_KEY: (table_import.BALANCE_READING_VERSION, "balance_reading_repreview"),
    long_number_reading.RECEIPT_KEY: (long_number_reading.VERSION, long_number_reading.REPREVIEW),
    unit_statement_reading.RECEIPT_KEY: (unit_statement_reading.VERSION, unit_statement_reading.REPREVIEW),
    identity_reading.RECEIPT_KEY: (identity_reading.VERSION, identity_reading.REPREVIEW),
    # Read while binding (import_posting_overlap.held_rows), not while
    # parsing: compared after the commit's binding (_refuse_same_ledger_repeats).
    same_ledger_repeat.RECEIPT_KEY: (same_ledger_repeat.VERSION, same_ledger_repeat.REPREVIEW),
}
# The record details each reading's comparison includes: what a record shows
# as its outcome (review of 26da7f0). Explanations such as currency_basis or
# direction_basis are not compared.
_OUTCOME_DETAILS = frozenset({"validation_issues", "financial_effect", "reversal_role", "reversal_pair_row",
                              "possible_reversal_pair", "amount_sign_question", "source_book_kind"})
_READING_DETAILS = {name: _OUTCOME_DETAILS for name in _READING_GATES}
# Structure reading v2 (F75) marks a counted row that reads like a total its
# page does not make (total_line_question); a held total is its own reason
# code (total_line_pending), compared with every record's reason.
_READING_DETAILS[table_structure_reading.RECEIPT_KEY] = _OUTCOME_DETAILS | {
    table_structure_reading.TOTAL_QUESTION_FIELD, table_structure_reading.TIME_QUESTION_FIELD,
    table_structure_reading.TAIL_QUESTION_FIELD} | table_question_scope.DETAILS
# The amount-sign reading's dots, pairs and questions (table_amount_sign.COMPARED_DETAILS).
_READING_DETAILS[table_amount_sign.RECEIPT_KEY] = _OUTCOME_DETAILS | table_amount_sign.COMPARED_DETAILS
_READING_DETAILS[return_interval.RECEIPT_KEY] = _READING_DETAILS[table_amount_sign.RECEIPT_KEY] | {table_amount_sign.ROLE_NOTE_FIELD}
_READING_DETAILS[statement_evidence.RECEIPT_KEY] = _READING_DETAILS[return_interval.RECEIPT_KEY] | {
    table_amount_sign.SUSPECT_REASON_FIELD, unit_statement_reading.CURRENCY_QUESTION_FIELD}
# Unit-statement reading v4 asks which currency a heading line leaves open.
_READING_DETAILS[unit_statement_reading.RECEIPT_KEY] = _OUTCOME_DETAILS | {unit_statement_reading.CURRENCY_QUESTION_FIELD}
# I1 (H3): the columns a row's own identity came from, its marks, and its own
# card (in the source-ledger observation) are compared too.
_READING_DETAILS[identity_reading.RECEIPT_KEY] = _OUTCOME_DETAILS | {
    identity_reading.COLUMNS_FIELD, identity_reading.CONFLICT_FIELD, identity_reading.BALANCE_FIELD,
    "source_account_column", "source_ledger_evidence"}


def _reading_details(names):
    return frozenset().union(*(_READING_DETAILS[name] for name in names))


def _reading_off(name, request):
    """The parse options that read the source by the session's own reading ``name``.

    Each reading turns only itself back, so a change is attributed to the
    reading that made it (review of 0f2fd7e). A session with no cell reading
    compares against none; one saved under a retired version is never
    compared (_refuse_changed_readings).
    """
    if name == table_import.CELL_READING_RECEIPT_KEY:
        return {"cell_reading": False}
    if name == statement_evidence.RECEIPT_KEY:
        return {"explicit_statement": _explicit_statement(request)}
    if name == return_interval.RECEIPT_KEY:
        return {"retry_balance": _retry_enabled(request)}
    if name == table_amount_sign.RECEIPT_KEY:
        return {"amount_sign": table_amount_sign.session_read(request)}
    if name == table_import.BALANCE_READING_RECEIPT_KEY:
        return {"balance_reading": False}
    if name == long_number_reading.RECEIPT_KEY:
        return {"long_numbers": False}
    if name == unit_statement_reading.RECEIPT_KEY:
        return {"unit_statement": _unit_version(request)}
    if name == identity_reading.RECEIPT_KEY:
        return {"identity_complement": identity_reading.saved(_session_reading(request, name))}
    if name == same_ledger_repeat.RECEIPT_KEY:
        return {}  # A binding reading: the parse is the same without it.
    return {"structure_reading": table_structure_reading.session_reading(_session_reading(request, name))}


def _readings_off(names, request):
    """The options that read the source by all of the session's own readings ``names``."""
    options = {}
    for name in names:
        options.update(_reading_off(name, request))
    return options


_READING_NAMES = {table_import.CELL_READING_RECEIPT_KEY: "单元格读法", table_structure_reading.RECEIPT_KEY: "表格结构读法",
                  table_amount_sign.RECEIPT_KEY: "金额正负号的收付读法",
                  return_interval.RECEIPT_KEY: return_interval.LABEL,
                  statement_evidence.RECEIPT_KEY: statement_evidence.LABEL,
                  table_import.BALANCE_READING_RECEIPT_KEY: "余额读法",
                  long_number_reading.RECEIPT_KEY: long_number_reading.LABEL,
                  unit_statement_reading.RECEIPT_KEY: unit_statement_reading.LABEL,
                  identity_reading.RECEIPT_KEY: identity_reading.LABEL,
                  same_ledger_repeat.RECEIPT_KEY: same_ledger_repeat.LABEL}
_REPREVIEW_READINGS = "_repreview_readings"
# Keys sessions saved before the readings dictionary carried.
_LEGACY_READING_KEYS = {table_import.CELL_READING_RECEIPT_KEY: table_import.CELL_READING_KEY,
                        table_structure_reading.RECEIPT_KEY: table_structure_reading.SESSION_KEY,
                        table_amount_sign.RECEIPT_KEY: table_amount_sign.SESSION_KEY,
                        long_number_reading.RECEIPT_KEY: long_number_reading.SESSION_KEY,
                        unit_statement_reading.RECEIPT_KEY: unit_statement_reading.SESSION_KEY}


def _current_readings():
    return {name: version for name, (version, _code) in _READING_GATES.items()}


def _session_reading(request, name):
    """The version of reading ``name`` a session was prepared under, or None."""
    readings = request.get(READINGS_KEY)
    if isinstance(readings, dict) and name in readings:
        return readings[name]
    return request.get(_LEGACY_READING_KEYS.get(name, ""))


def _pending_readings(request):
    """The readings a session was not prepared under in their current version."""
    # The registered readers accept JSON integers. Equality alone would
    # let 8.0 (or true in place of 1) suppress comparison with the
    # historical interpretation actually selected for this request.
    return [name for name, (version, _code) in _READING_GATES.items()
            if (type(saved := _session_reading(request, name)) is not int or saved != version
                or name == return_interval.RECEIPT_KEY and not _retry_enabled(request)
                or name == statement_evidence.RECEIPT_KEY and not _explicit_statement(request))]


def _refuse_changed_readings(parsed, request, pending, former, import_id):
    """One 409 when a reading the session predates reads the source otherwise (B4).

    Each pending reading is compared on its own, the others current (every
    record's disposition and every written fact), and then all of them
    together, all before a code is chosen: one changed reading gives its own
    code; several, or only their combination, give reading_repreview naming
    them. A session saved under a retired interim cell reading (1-6) counts
    as changed without a comparison.
    """
    changed, compared = [], []
    plan = parsed[0].attrs.get("table_plan")

    def differs(names):
        try:
            old = former(**_readings_off(names, request))
        except ServiceError:
            return True
        details = _reading_details(names)
        try:
            return _reading_outcome(old, details) != _reading_outcome(parsed, details)
        finally:
            _close_staging(old)

    for name in pending:
        if name == same_ledger_repeat.RECEIPT_KEY:
            continue  # Read while binding: _refuse_same_ledger_repeats.
        if name == table_structure_reading.RECEIPT_KEY and not _structure_reading_profile(parsed):
            continue
        if name == statement_evidence.RECEIPT_KEY and not (plan or {}).get(statement_evidence.PLAN_FLAG):
            continue
        if name == return_interval.RECEIPT_KEY and not (plan or {}).get(return_interval.PLAN_FLAG):
            continue  # Neither a changed assignment nor an unresolved interval was found.
        if name == table_amount_sign.RECEIPT_KEY and table_amount_sign.AFFECTED not in (plan or {}):
            continue  # The amount-sign reading did not read this source (a frozen profile).
        if name == table_import.BALANCE_READING_RECEIPT_KEY and not (plan or {}).get(table_import.BALANCE_AFFECTED):
            continue  # No balance column the reading reads.
        if name == long_number_reading.RECEIPT_KEY and not long_number_reading.applies(plan):
            continue  # No workbook: the long-number reading cannot read it otherwise.
        if name == identity_reading.RECEIPT_KEY and not identity_reading.applies(plan):
            continue  # No header with a column the identity reading reads otherwise (H3).
        if name == table_import.CELL_READING_RECEIPT_KEY:
            if plan is None:
                continue
            if _session_reading(request, name) in table_import.RETIRED_CELL_READINGS:
                changed.append(name)
                continue
        compared.append(name)
        if differs([name]):
            changed.append(name)
    if not changed and len(compared) > 1 and differs(compared):
        # No reading changes the rows alone, but together they do.
        changed = compared
    if changed:
        _refuse_readings(changed, request, import_id)


def _refuse_readings(changed, request, import_id):
    """409 for the changed readings: one gives its own code, several reading_repreview naming them."""
    if len(changed) == 1:
        code = _READING_GATES[changed[0]][1]
        raise ServiceError(409, code, _errors[code])
    # The job's message names them (_progress).
    db.x("update import_sessions set request_json=? where import_id=?",
         [_json({**request, _REPREVIEW_READINGS: list(changed)}), import_id])
    raise ServiceError(409, "reading_repreview", _errors["reading_repreview"])


def _run_options(session, request, *, is_table, layout, financial_scope):
    """The parse options a prepared session's import task reads its source with (also used to profile its columns)."""
    return dict(
        suffix=session["suffix"], source_name=session["filename"],
        feedback_profile=_feedback_profile(session) if session["suffix"] == ".zip" else None,
        table_profile=_table_profile(session),
        reference_policy=request.get("reference_policy") if is_table else None,
        verified_reference=request.get(_REFERENCE_COLUMNS_TRIAL),
        manual_mapping_evidence=bool(request.get("_manual_mapping_evidence_v1")), confirmed_layout=layout,
        reported_bank_name_roles=_stored_bank_name_policy(request),
        direction_alternatives=_stored_direction_alternatives(request),
        reported_direction_codes=request.get(retained_directions.ORDINARY_CODES_KEY) is True,
        source_column_edits=request.get(source_column_use.CHOICES),
        transaction_text_columns=request.get(source_column_use.TEXT_POLICY) is True,
        posting_selection=financial_scope,
        intake_policy=request.get(_INTAKE_KEY),
        transaction_status_policy=request.get(_TRANSACTION_STATUS_POLICY),
        pdf_member_observations=request.get(_PDF_MEMBER_OBSERVATIONS) is True,
        narrative_decisions=request.get(_NARRATIVE_DECISIONS) is True,
        model_columns=import_column_decision.regions(request),
        region_readings=import_column_decision.region_readings(request),
        **_member_reading_options(request))


def _refuse_same_ledger_repeats(request, plan, import_id):
    """Require a new preview when binding changes a same-ledger balance decision.

    A v2 preview saved its I7 pairs but not the D3 opening reprints.
    Recheck those edge decisions under its clock in held_rows. Older
    readings could fold an equal balance without a strict time order.
    """
    if plan is None:
        return
    version = _session_reading(request, same_ledger_repeat.RECEIPT_KEY)
    if version != same_ledger_repeat.VERSION:
        unknown = version != 2 or same_ledger_repeat.SESSION_KEY not in request
        if plan.get(same_ledger_repeat.EDGE_CHANGED) or (
                unknown and (plan.get(same_ledger_repeat.PLAN_KEY) or plan.get(same_ledger_repeat.DEFERRED))):
            _refuse_readings([same_ledger_repeat.RECEIPT_KEY], request, import_id)
    if (same_ledger_repeat.SESSION_KEY in request
            and request[same_ledger_repeat.SESSION_KEY] != same_ledger_repeat.shown(plan)):
        _refuse_readings([same_ledger_repeat.RECEIPT_KEY], request, import_id)


def _remember_member_readings(request, parsed):
    """How this preview read each member; an earlier preview's record goes."""
    plan = parsed[0].attrs.get("table_plan") or {}
    for key in (_MEMBER_READINGS, _PDF_MEMBERS):
        request.pop(key, None)
        if plan.get(key):
            request[key] = plan[key]


def pdf_cut_short(request):
    """Whether a preview left a PDF member out because it was not read to its end this time."""
    return bool(pdf_glyphs.PASSING & {*(request.get(_PDF_MEMBERS) or {}).values()})


def _require_previewed_pdfs(request, plan):
    """Refuse to write where a PDF member is not read as the preview showed it."""
    before, now = request.get(_PDF_MEMBERS) or {}, (plan or {}).get(_PDF_MEMBERS) or {}
    if now == before and table_archive.PDF_MEMBER_KEPT not in now.values():
        return
    kept = table_archive.PDF_MEMBER_KEPT in now.values() or before.keys() != now.keys()
    code = pdf_tables.REPREVIEW if kept else PDF_INTERRUPTED
    raise ServiceError(409, code, _errors[code])


def _parse_committed(session, request):
    """``_read_committed``; a large original is read without the local models on a small computer."""
    with retained_without_models(session["import_id"]):
        return _read_committed(session, request)


def _read_committed(session, request):
    """Read a committed session's retained original as its frozen request states."""
    from . import ordinary_posting_review as posting_owner
    import_id = session["import_id"]
    financial_scope = request.get(posting_owner.KEY)
    layout = request.get(_CONFIRMED_LAYOUT)
    profile = _table_profile(session)
    is_pdf_review = profile == pdf_import.PROFILE
    is_table = profile in (*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES)
    overrides = _table_overrides(session)
    parsed = None
    with _source(session, snapshot=True) as source:
        if profile in _PDF_TEXT_READERS:
            parsed = _pdf_text_parsed(_read_pdf_text(source, session["size_bytes"], session["sha256"], profile), profile)
        elif is_pdf_review:
            parsed = _pdf_parsed(session, request.get("_pdf_plan"))
        else:
            run_options = _run_options(session, request, is_table=is_table, layout=layout,
                                       financial_scope=financial_scope)
            run_mode = request["mode"] if not is_table or overrides else None
            run_mapping = (import_column_decision.mapping_without_frozen(request, request["mapping"])
                           if not is_table or overrides else None)
            pending = _pending_readings(request) if is_table else []
            try:
                if pending:
                    # The stored preview belongs to the former reading. Compare it with a
                    # fresh current parse, even if that preview is still in memory.
                    import_preview_cache.discard(import_id)
                elif not financial_scope and layout is None and _REFERENCE_COLUMNS_TRIAL not in request:
                    parsed = import_preview_cache.take(import_preview_cache.key(session, _table_profile(session), overrides))
            except (OSError, ValueError):
                raise import_validation.IntegrityError("preview scratch failed integrity verification") from None

            # An automatic v71 preview selected its event profile *after*
            # decoding as v69. Repeat the selection on the retained original
            # when the cached plan is gone. Merely labelling a v71 parse as
            # decoded by v69 would certify evidence we never checked.
            select_events = (profile == table_import.VOUCHER_REFERENCE_EVIDENCE_PROFILE
                             and not overrides and layout is None and not request.get("reference_policy")
                             and session["suffix"] in {".csv", ".tsv", ".txt", ".xlsx"}
                             and type(saved := _session_reading(request, table_amount_sign.RECEIPT_KEY)) is int
                             and saved >= 31)  # Every later reading pairs them too: a list of versions lost v35 here.
            if select_events:
                run_options.update(table_profile=table_import.VOUCHER_REFERENCE_PROFILE, _auto_event_profile=True,
                                   retain_physical_csv=session["surface"] == "v1" and not request.get(_INTAKE_KEY))

            def read_original(**off):
                source.seek(0)
                result = _parse(source, run_mode, run_mapping, **{**run_options, **off})
                if select_events and (result[0].attrs.get("table_plan") or {}).get("profile") != profile:
                    _close_staging(result)
                    raise import_validation.IntegrityError("saved event selection no longer matches the original")
                return result
            if parsed is None:
                try:
                    parsed = read_original()
                except ServiceError:
                    # The current readings no longer read what the
                    # session's own previewed (B4): a new preview, unless
                    # those fail too. Which pending reading fails cannot
                    # be told, so several are named together (review of
                    # 26da7f0).
                    # The amount-sign reading only reinterprets rows a
                    # parse read; it never makes a source unreadable.
                    # Nor do the balance and long-number readings (T3).
                    # Nor does the same-class identity reading (I1), except
                    # that a session prepared under the reported endpoint
                    # layout (v158) may no longer be read by it.
                    concerned = [name for name in pending if name not in {
                                 table_amount_sign.RECEIPT_KEY, return_interval.RECEIPT_KEY,
                                 statement_evidence.RECEIPT_KEY, table_import.BALANCE_READING_RECEIPT_KEY,
                                 long_number_reading.RECEIPT_KEY, unit_statement_reading.RECEIPT_KEY,
                                 same_ledger_repeat.RECEIPT_KEY} and (
                                 name != identity_reading.RECEIPT_KEY
                                 or profile in table_import.REPORTED_ENDPOINT_PROFILES) and (
                                 name != table_structure_reading.RECEIPT_KEY
                                 or profile in (*table_import.READING_PROFILES, *table_import.ARCHIVE_STRUCTURE_PROFILES,
                                                *table_import.REPORTED_ENDPOINT_PROFILES))]
                    if not concerned:
                        raise
                    _close_staging(read_original(**_readings_off(concerned, request)))
                    _refuse_readings(concerned, request, import_id)
            if pending:
                # A ready saved before a reading commits only what its own
                # readings previewed (B4; review of dcd789e).
                try:
                    _refuse_changed_readings(parsed, request, pending, read_original, import_id)
                except BaseException:
                    _close_staging(parsed)
                    raise
        try:
            evidence_resolution.operation_context(parsed, session["sha256"])
        except BaseException:
            _close_staging(parsed)  # the caller never receives it: its staging is released here
            raise
    return parsed


def _replacement_read_error(request, code):
    if request.get(REREAD_REPLACES_KEY):
        if code in ("source_changed", "source_missing"):
            return "ready_evidence_unavailable"
        if code == "source_unreadable":
            return code
    return None


def _run(import_id, prepared=None, *, defer_events=False):
    """Commit a session in ``parsing``; ``prepared`` is its already read original.

    Inside an enclosing transaction (upgrade_reread) the writes join it, and a
    failure makes that whole transaction roll back.
    """
    journal_records = None
    request = {}
    parsed = prepared
    carrying = False  # a review import's carry-over tables, until they are dropped
    # Holds the write lock from the data commit through the completion report.
    completing = ExitStack()
    try:
        with db._lock:
            found = db.q_raw("select * from import_sessions where import_id=? and owner_token=? and stage='parsing'",
                             [import_id, OWNER_TOKEN])
            if not found:
                return
            session = found[0]
        request = json.loads(session["request_json"])
        if defer_events and not (request.get(UPGRADE_REREAD_KEY) and getattr(db._transaction_state, "depth", 0)):
            raise RuntimeError("Event deferral requires the enclosing case re-read")
        from . import ordinary_posting_review as posting_owner
        financial_scope = request.get(posting_owner.KEY)
        if financial_scope:
            posting_owner.require_current(session,financial_scope,request.get("ready_revision"),ready=False)
        layout = request.get(_CONFIRMED_LAYOUT)
        if any(str(reading).startswith("pdf-") and reading != pdf_tables.READING
               for reading in (request.get(_READING), *(request.get(_MEMBER_READINGS) or {}).values())):
            raise ServiceError(409, pdf_tables.REPREVIEW, pdf_tables.REPREVIEW_MESSAGE)
        profile = _table_profile(session)
        is_pdf_review = profile == pdf_import.PROFILE
        is_pdf_text = profile == pdf_text_import.PROFILE
        is_pdf = profile in _PDF_PROFILES
        pdf_source_only = is_pdf and not is_pdf_text
        is_table = profile in (*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES)
        if parsed is None:
            # Until the write has ended: what was read stays in memory for it.
            completing.enter_context(retained_without_models(import_id))
            parsed = _parse_committed(session, request)
        _frame, sheet, mode, mapping, rows, stats = parsed
        plan = _frame.attrs.get("feedback_plan")
        table_plan = _frame.attrs.get("table_plan")
        _require_previewed_pdfs(request, table_plan)
        if import_column_decision.frozen(request):
            # The receipt names only column uses this task actually read.
            import_column_decision.check_applied(session, request, table_plan)
        import_column_decision.check_rows(request, table_plan)
        party_regions = import_column_decision.party_regions(session, request)
        if financial_scope and financial_scope["outcomes"]!=(table_plan or {}).get("_posting_selected_results"):
            raise ServiceError(409,"posting_review_changed","本次原件核证结果已变更，请重新预览")
        posting_key = table_import.SOURCE_POSTING_HOLDS_KEY
        if (table_plan or {}).get(posting_key) != request.get(posting_key):
            raise ServiceError(409, "source_posting_repreview", _errors["source_posting_repreview"])
        if request.get(retained_directions.ORDINARY_CODES_KEY) is True:
            head = (table_plan or {}).get(retained_directions.ORDINARY_CODES_KEY)
            if not head or rows:
                raise ServiceError(409, "preview_changed", "方向表头码义与当前原件预览不符，请重新预览")
            # Keep the ordinary mapping controls on preview. The formal
            # receipt can show the exact physical columns and explanations.
            table_plan["documents"][0].update(physical_headers=head, physical_width=len(head))
        from . import ordinary_book_review
        ordinary_book_review.apply(session,request.get(ordinary_book_review.KEY),table_plan)
        if profile == table_import.CSV_TAIL_REFERENCE_PROFILE and rows and _REFERENCE_COLUMNS_TRIAL not in request:
            raise ServiceError(422, "invalid_reference_policy", "请先核证末行缺格原表的编号用途")
        if not rows and plan is None and table_plan is None:
            raise ServiceError(422, "no_importable_rows", _errors["no_importable_rows"])
        with db.transaction():
            current = _session(session["case_id"], import_id, session["surface"])
            if current["owner_token"] != OWNER_TOKEN or current["stage"] != "parsing":
                return
            processed_total = len((plan or table_plan)["records"]) if plan or table_plan else len(rows)
            db.x("update import_sessions set stage='importing',total=?,updated_at=? where import_id=?",
                 [processed_total, _now(), import_id])
        if request.get(_RESUMED_AFTER_RESTART):
            _await_first_screen()
        phase = completing.enter_context(import_progress.writing(session))
        phase("等待写入")
        # One shared transaction includes the receipt, provenance and account
        # changes. Restart can never observe durable rows without their receipt.
        # No other write may run between the data commit and the completion
        # report: another import reading this session as still active would
        # persist a schedule-dependent review decision.
        # A re-read already owns its transaction and memory budget. Ordinary
        # imports need the same bounded headroom until the receipt commits, and
        # borrow it before the writers' lock (db._loans), through the completion report.
        from . import upgrade_reread
        budget = nullcontext() if getattr(db._transaction_state, "depth", 0) else db.memory_headroom(
            "import", relieve=upgrade_reread.models_give_way(session["case_id"], incoming=processed_total))
        limit = completing.enter_context(budget)
        completing.enter_context(db._lock)
        # A new reading of a registered original rewrites the canvases that show its rows; no other import uses one.
        canvases = (nullcontext() if getattr(db._transaction_state, "depth", 0) or request.get(REREAD_REPLACES_KEY)
                    or request.get(UPGRADE_REREAD_KEY) else db.canvases_beside())
        # The final ledger rebuild reads the entire case, not just the
        # new batch. Use the same worker budget as an upgrade re-read.
        from . import tracing
        # A replaced registration leaves the case waiting (upgrade_reread.hold_replacement).
        watched = None if defer_events or request.get(REREAD_REPLACES_KEY) else completing.enter_context(
            tracing.importing(session["case_id"]))
        mains, newly_main = None, set()
        with db.import_transaction(single_thread=limit is not None and upgrade_reread.serial_write(
                session["case_id"], limit, incoming=processed_total)) as con, canvases:
            current = _session(session["case_id"], import_id, session["surface"])
            if current["owner_token"] != OWNER_TOKEN or current["stage"] != "importing":
                return
            import_column_decision.check_qualified(request)
            if replaced := request.get(REREAD_REPLACES_KEY):
                # The user confirmed a new reading of this original: its registration goes with this
                # write, and canvas references and verdicts follow its rows (review H-2).
                batch_id = require_replacement(current, request)
                if request.get(import_column_decision.ANSWERING):
                    from . import import_row_direction_answer
                    import_row_direction_answer.require_current(session["case_id"], replaced, request)
                carrying = True
                upgrade_reread.hold_replacement(session["case_id"], replaced, import_id)
                # Confirming this reading does not verify a posting retained by a different registration.
                upgrade_reread.preserve_pending_copies(session["case_id"], batch_id, replacing=True)
                _withdraw_batch(session["case_id"], batch_id)
                upgrade_reread.own_retained_flows(session["case_id"])
            import_column_decision.check_party(session["case_id"], party_regions)
            # A new reading of a registered original meets the case without that registration,
            # as its preview did.
            replaced_sources = frozenset(filter(None, (request.get(REREAD_REPLACES_KEY), request.get(UPGRADE_REREAD_KEY))))
            if financial_scope:
                posting_owner.require_current(current,financial_scope,request.get("ready_revision"),ready=False)
            if (book_receipt := request.get(ordinary_book_review.KEY)) and book_receipt.get("choice"):
                ordinary_book_review.check_owner(current,book_receipt,book_receipt["revision"])
            if profile in table_import.VERIFIED_REFERENCE_PROFILES and _reference_history_conflicts(
                    session, verified=_REFERENCE_COLUMNS_TRIAL in request):
                raise ServiceError(409, "reference_original_active", _errors["reference_original_active"])
            phase("核对历史流水")
            feedback_digests = _bind_feedback_plan(session["case_id"], parsed, replaced_sources)
            from .import_posting_overlap import BALANCED_REASON, HOLD, HOLD_REASONS
            named = {int(number): code for number, code in request.get(HOLD_REASONS, {}).items()}
            retained = request.get(HOLD, ())
            if request.get(UPGRADE_REREAD_KEY):
                # Its preview met the former readings of the files read again with it. What they counted the other way
                # is settled here, against what counts by now: one of the prints has to.
                retained = [number for number in retained if named.get(number) != BALANCED_REASON]
            table_digests = _bind_table_plan(
                session["case_id"], parsed, source=session, retained_holds=retained, retained_reasons=named,
                commit=True, excluded_sources=replaced_sources, reviewed=REREAD_REPLACES_KEY in request,
                check_repeat_v2=_session_reading(request, same_ledger_repeat.RECEIPT_KEY) == 2)
            if request.get(import_column_decision.ANSWERING) and table_plan is not None:
                from .import_posting_overlap import counted_otherwise
                if against := counted_otherwise(session["case_id"], table_plan, rows, replaced_sources, {
                        (path, row) for path, row, way in request[import_column_decision.ANSWERING] if way}):
                    raise ServiceError(409, against[0], _errors[against[0]])
            # The confirmation covers the rows the case's stored sources
            # decided when it was previewed. One that is released or decided
            # differently now is written only after a new preview shows it.
            # Rows first held by this recheck keep booking nothing, as before.
            # An upgrade re-read has no user confirmation to keep: it takes what
            # the case's sources decide now, its earlier reading withdrawn.
            # Nor does an answer about single rows show a preview: the rest of its import goes by the case as it is.
            unasked = request.get(UPGRADE_REREAD_KEY) or request.get(import_column_decision.ANSWERING)
            if (plan or table_plan) is not None and not is_pdf and not unasked:
                confirmed = request.get(_HISTORY_ADMISSION)
                if confirmed is None:
                    # A ready session from before this binding, or a preview
                    # made without a case: what history held then is unknown.
                    # Any stored source of the case, withdrawn ones included,
                    # could have decided its rows.
                    stale = bool(db.q_raw("select 1 from import_sources where case_id=? limit 1", [session["case_id"]]))
                else:
                    stale = _history_admission(plan or table_plan, confirmed["spans"]) != confirmed
                if stale:
                    raise ServiceError(409, "preview_history_changed", _errors["preview_history_changed"])
            # A ready saved before the duplicate reading was versioned: rows its
            # preview accepted that this reading now holds need a new preview.
            from .import_posting_overlap import needs_new_preview
            if needs_new_preview(request, table_plan):
                raise ServiceError(409, "posting_identity_repreview", _errors["posting_identity_repreview"])
            if not unasked:
                _refuse_same_ledger_repeats(request, table_plan, import_id)
            if request.get(table_import.COUNTER_BANK_NAME_POLICY_KEY) == _BANK_NAME_SOURCE_ONLY_POLICY and rows:
                raise ServiceError(409, "preview_changed", "可准备的资金记录发生变化，请重新核对预览")
            if request.get(_INTAKE_KEY) == _INTAKE_POLICY:
                materials_before = request.get(_INTAKE_ITEMS, [])
                materials_after = _intake_materials(parsed)
                if (profile == pdf_text_observations.PAGE_PROFILE or request.get(_PDF_MEMBER_OBSERVATIONS) is True) and (
                    [item for item in materials_before if item["role"] == pdf_text_observations.ROLE]
                    != [item for item in materials_after if item["role"] == pdf_text_observations.ROLE]
                ):
                    raise ServiceError(409, "pdf_observations_changed", _errors["pdf_observations_changed"])
                request[_INTAKE_ITEMS] = materials_after
            # The digest covers how the rows met the withdrawn file: judged again without it, they may well differ.
            if layout and not request.get(JUDGED_AGAIN_KEY) and table_import.confirmed_plan_sha256(table_plan) != layout.get("bound_plan_sha256"):
                raise ServiceError(409, "layout_preview_changed", "案件来源发生变化，请重新核对预览")
            archive_csv = (table_plan is not None and table_plan["profile"] in table_archive.SUPPORTED_PROFILES
                           and table_plan["profile"] not in table_archive.EVIDENCE_PROFILES)
            standalone_keys = None
            if archive_csv and con.execute(
                    "select 1 from flows where case_id=? limit 1", [session["case_id"]]).fetchone() is not None:
                standalone_keys = {}
            manifest = (import_validation.table_manifest(table_plan, rows, verify_archive_csv=archive_csv,
                                                         standalone_csv_keys=standalone_keys)
                        if table_plan is not None else None)
            provenance = {"source_id": import_id, "filename": session["filename"], "sha256": session["sha256"],
                          "size_bytes": session["size_bytes"], "mode": mode, "mapping": mapping,
                          "sheet": sheet, "parser_version": (plan or table_plan)["profile"] if plan or table_plan else getattr(importer, "PARSER_VERSION", "funds-trace-import-v1"),
                          "row_kind": _frame.attrs.get("source_row_kind", "unknown")}
            # The readings the commit's parse actually read the source by are
            # recorded with it, so imported data says which readings produced
            # it after the session expires (review of 6a27b30, medium 5).
            if table_plan is not None and (readings := table_import.source_readings(table_plan)):
                provenance["readings"] = readings
            summary_snapshot = {}
            if provenance["parser_version"] in evidence_resolution.PROFILES:
                if plan is not None:
                    summary_snapshot["feedback"] = _feedback_summary(plan)
                if table_plan is not None:
                    summary_snapshot["table_summary"] = _table_summary(table_plan, session["filename"])
                # All mutations/proofs of records are finished. Their exact
                # read-only replay no longer overlaps the financial writer.
                if "_plan_store" not in (plan or table_plan):
                    journal_records = _JournalRecords((plan or table_plan)["records"])
                    (plan or table_plan)["records"] = journal_records
                    _close_staging(parsed)
            overlap_keys=(table_plan or {}).get("_card_posting_keys",{})
            # F75 supports the already registered observation. Its adopted
            # facts go through the same full link validation as any replay.
            overlap_links=(table_plan or {}).get("_card_existing_postings",{})
            reading_links=(table_plan or {}).get(READING_HISTORY_LINKS,{})
            if overlap_keys or overlap_links or reading_links:
                active_positions={row["_source_row"] for row in rows}
                overlap_keys={n:k for n,k in overlap_keys.items() if n in active_positions and k[3] in active_positions}
                overlap_links={n:v for n,v in overlap_links.items() if n in active_positions}
                reading_links={n:v for n,v in reading_links.items() if n in active_positions}
                if any(overlap_links.get(n, fid) != fid for n, fid in reading_links.items()):
                    raise ServiceError(409, "posting_link_stale", "同一原行的来源关联已变化，请重新预览")
                overlap_links.update(reading_links)
            answering = replaced and request.get(import_column_decision.ANSWERING)
            if request.get(JUDGED_AGAIN_KEY):
                # A withdrawal replays the same registration. Its old operation was
                # removed in this transaction, so there is no retired batch to transfer.
                if replaced or request.get(UPGRADE_REREAD_KEY) != import_id:
                    raise ServiceError(409, "reread_source_changed", _errors["reread_source_changed"])
                provenance["batch_id"] = request[JUDGED_AGAIN_KEY]
            elif previous := (replaced if answering else request.get(UPGRADE_REREAD_KEY)):
                if not answering:
                    retired = db.q_raw("""select batch_id from import_source_operations
                        where case_id=? and source_id=? and not active and batch_id is not null""",
                        [session["case_id"], previous])
                    if len(retired) != 1:
                        raise ServiceError(409, "reread_source_changed", _errors["reread_source_changed"])
                    # P5 creates a new batch. Keep the former ID on the
                    # inactive operation and evidence alongside its receipt.
                else:
                    # Only an answer transfers the selected batch to its replacement.
                    for journal in ("import_source_operations", "evidence_sources"):
                        db.x(f"update {journal} set batch_id=null where case_id=? and source_id=? and batch_id=? and not active",
                             [session["case_id"], previous, batch_id])
                    provenance["batch_id"] = batch_id
            phase("写入流水")
            receipt = importer.commit_rows(session["filename"], mode, rows, stats,
                                           case_id=session["case_id"], provenance=provenance,
                                           standalone_csv_keys=standalone_keys,
                                           occurrence_digests=feedback_digests if plan is not None else table_digests,
                                           posting_keys=overlap_keys, posting_links=overlap_links,
                                           trial_occurrence_links=(table_plan or {}).get("_trial_occurrence_links"),
                                           **({"verified_reference_rows": {
                                               record["record_no"]: record["details"][table_import.VERIFIED_REFERENCE_OCCURRENCE]
                                               for record in table_plan["records"]
                                               if record["disposition"] == "accepted"
                                               and table_import.VERIFIED_REFERENCE_OCCURRENCE in record["details"]
                                           }} if request.get(_REFERENCE_COLUMNS_TRIAL, {}).get("fallback_rows") else {}),
                                           # Ledger publication below refreshes after raw-write verification.
                                           refresh_source_index=not (pdf_source_only or plan is None and table_plan is not None
                                               and table_plan["profile"] in table_import.SOURCE_LEDGER_PROFILES))
            receipt["source_id"] = import_id
            if "readings" in provenance:
                receipt["readings"] = provenance["readings"]
            if model_mapping := import_column_decision.receipt(request):
                receipt["model_mapping"] = model_mapping
            if column_readings := import_column_decision.readings_receipt(request):
                receipt["column_readings"] = column_readings  # where each answered unit or day order came from
            db.x("insert into import_source_operations(case_id,source_id,batch_id,active) values (?,?,?,true)",
                 [session["case_id"], import_id, receipt["batch_id"]])
            if provenance["parser_version"] in evidence_resolution.PROFILES:
                db.x("insert into evidence_sources(case_id,source_id,batch_id,active) values (?,?,?,true)", [session["case_id"], import_id, receipt["batch_id"]])
            if provenance["parser_version"] in evidence_resolution.OCCURRENCE_PROFILES:
                receipt.update(summary_snapshot)
                rows.clear()
                (plan or table_plan).get("cancelled_rows", []).clear()
            if plan is not None or table_plan is not None:
                phase("核对原件")
            if plan is not None:
                _write_feedback_journal(session["case_id"], import_id, plan)
                if "feedback" not in receipt:
                    receipt["feedback"] = _feedback_summary(plan)
                receipt["feedback"]["excluded_flows"] = db.q_raw("""
                    select (select count(*) from flows where case_id=?) -
                           (select count(*) from source_effective_flows where case_id=?) n
                    """, [session["case_id"], session["case_id"]])[0]["n"]
            if table_plan is not None:
                _write_feedback_journal(session["case_id"], import_id, table_plan)
                from .import_posting_overlap import record_number_cells
                record_number_cells(session["case_id"], import_id, table_plan)
                # Positional, as every caller and wrapper of the read-back
                # takes it; the F75 links only when there are any.
                import_validation.verify_table_write(
                    session["case_id"], import_id, table_plan["profile"], manifest,
                    *((reading_links,) if reading_links else ()))
                if is_pdf_text:
                    actual = db.q_raw("""select f.self_account from flows f join flow_sources s
                        on f.case_id=s.case_id and f.id=s.flow_id where s.case_id=? and s.source_id=?
                        order by s.source_row""", [session["case_id"], import_id])
                    if [row["self_account"] for row in actual] != [row["self_account"] for row in rows]:
                        raise import_validation.IntegrityError("PDF ledger own account changed")
                del manifest
                if (provenance["parser_version"] in evidence_resolution.OCCURRENCE_PROFILES
                        or ("_plan_store" in table_plan and table_plan["profile"] in table_import.SOURCE_LEDGER_PROFILES)):
                    if "table_summary" not in receipt:
                        receipt["table_summary"] = _table_summary(table_plan, session["filename"])
                    # The ledger now reads the written journal in this transaction.
                    # The receipt already holds the summary and main declarations.
                    rows = []
                    table_plan.update(rows=rows, records=[], cancelled_rows=[])
                    _close_staging(parsed)
                if table_plan["profile"] in table_import.SOURCE_LEDGER_PROFILES:
                    from app import source_ledger
                    receipt["source_ledger"] = source_ledger.commit(session["case_id"], import_id, receipt["batch_id"])
                # A row this import separates by its number may still be
                # linked, from an earlier import of the same original, to the
                # flow the former rule folded it into.
                from .import_posting_overlap import correct_former_folds
                # The rows the duplicate reading kept apart or booked apart
                # again (ruling D3), not every row it named a posting for; a
                # held row wrote no link and moves nothing.
                corrections = correct_former_folds(session["case_id"], import_id,
                                                   sorted(set((table_plan or {}).get("_former_fold_rows", ()))))
                if corrections:
                    receipt.update(rows_corrected=len(corrections), source_corrections=corrections)
                    from app import analysis_snapshot
                    analysis_snapshot.invalidate(session["case_id"])
                if "table_summary" not in receipt:
                    receipt["table_summary"] = _table_summary(table_plan, session["filename"])
                from app import source_ledger
                # The source view already applies all financial exclusions.
                # Joining the display identities of the entire case twice
                # just to count rows can exhaust the import transaction.
                counts = db.q_raw("""select count(*) n, count(*) filter (where batch_id=?) added
                    from source_effective_flows where case_id=?""", [receipt["batch_id"], session["case_id"]])[0]
                total = db.q_raw("select count(*) n from flows where case_id=?", [session["case_id"]])[0]["n"]
                receipt["table_summary"].update(
                    excluded_flows=total - counts["n"] - source_ledger.nonpositive_count(session["case_id"]),
                    effective_added=counts["added"])
                from . import export_limits
                if cut := export_limits.suspects(session["case_id"], import_id, receipt["table_summary"]["documents"]):
                    receipt["table_summary"]["export_limit_suspects"] = cut
                if limits := export_limits.query_limits(session["case_id"], import_id):
                    receipt["table_summary"]["query_limits"] = limits
            if request.get(import_column_decision.ROWS):
                from . import import_answers
                import_answers.write(session["case_id"], import_id, request)
            if carrying:
                upgrade_reread.follow_replacement(session["case_id"])
                carrying = False
                if request.get(import_column_decision.ANSWERING):
                    from . import import_row_direction_answer
                    import_row_direction_answer.forget_replaced(session["case_id"], request, import_id)
            if not is_pdf and not unasked:
                mains = tracing.main_accounts(session["case_id"])
                _mark_mains(session["case_id"], receipt, request)
            if provenance["parser_version"] in evidence_resolution.PROFILES:
                # Provenance/write fidelity and the durable receipt summary are
                # now fixed. Release parser staging before replaying the journal.
                rows.clear()
                (plan or table_plan)["records"] = []
                (plan or table_plan).get("cancelled_rows", []).clear()
                if journal_records is not None:
                    journal_records.close()
                    journal_records = None
                _close_staging(parsed)
            if not pdf_source_only:
                phase("核对账户")
                receipt["resolution"] = evidence_resolution.rebuild(session["case_id"])
                if defer_events:
                    from .. import account_keys, counterparty_copies
                    counterparty_copies.refresh(session["case_id"])
                    account_keys.refresh(session["case_id"])
                else:
                    from .. import event_resolution
                    phase("核对同笔")
                    # A former import whose link this import moved changed too.
                    event_resolution.rebuild(session["case_id"], changed_sources=[import_id, *sorted(
                        {correction["source_id"] for correction in receipt.get("source_corrections", ())})])
            if request.get(import_column_decision.ANSWERING):
                from . import import_answers, import_row_direction_answer
                import_row_direction_answer.require_counted(session["case_id"], import_id, request)
                import_answers.require_status(session["case_id"], import_id, request)
                import_row_direction_answer.draw(session["case_id"], import_id, request)
            if mains is not None:
                newly_main = tracing.main_accounts(session["case_id"]) - mains
            from . import materials
            if previous_reading := request.get(UPGRADE_REREAD_KEY) or request.get(REREAD_REPLACES_KEY):
                # The new reading of a registered original keeps its batch and number;
                # no counter advances (an original without a label stays without).
                materials.transfer(session['case_id'], previous_reading, import_id)
            else:
                materials.register(session['case_id'],import_id,request.get('material_group_id') or import_id)
            if receipt["ok"] and _TRIAL_LAYOUT_DECISION in request:
                receipt["layout_decision"] = request[_TRIAL_LAYOUT_DECISION]
            receipt = _receipt(receipt)
            # How each file was read (for example html-v2, biff-v1) goes with the receipt.
            if isinstance(request.get(_READING), str):
                receipt["reading"] = request[_READING]
            if isinstance(request.get(_MEMBER_READINGS), dict) and request[_MEMBER_READINGS]:
                receipt["member_readings"] = request[_MEMBER_READINGS]
            if isinstance(batch := request.get(_BATCH), dict):
                # One batch of a larger upload: the receipt names the original and its place.
                receipt["batch"] = {key: batch[key] for key in ("index", "count", "original_filename", "original_sha256")
                                    if key in batch}
            if is_pdf:
                request.pop("_pdf_plan", None)
            if is_pdf or request.get(_INTAKE_KEY) == _INTAKE_POLICY:
                db.x("update import_sessions set request_json=? where import_id=?", [_json(request), import_id])
            phase("保存回执")
            # The durable receipt commits with the facts, but the job stays
            # active: DuckDB can show a large commit to other connections
            # while its commit-time checkpoint is still writing it, and an
            # exit then loses the whole transaction.
            db.x("""update import_sessions set done=?,total=?,result_json=?,error_code=null,
                      updated_at=?,expires_at=? where import_id=? and owner_token=?""",
                 [processed_total, processed_total, _json(receipt), _now(), _now() + dt.timedelta(days=30), import_id, OWNER_TOKEN])
        # The data commit has returned. If the report below fails, a later
        # request of this process publishes it once this thread has exited.
        if not getattr(db._transaction_state, "depth", 0):
            with _unreported_lock:
                _unreported[import_id] = threading.current_thread()
            # Which numbers are one ledger is read from the whole case, in a transaction of its own
            # that cannot undo the import, before the tracing below and the completion report.
            from .. import account_identity
            account_identity.read_now(session["case_id"], tell=False)  # told below, after the tracing
        # The serial re-read path admits no main accounts or trace state.
        if not defer_events:
            # Destinations between main accounts the rule proves are drawn without a
            # click (F31). Its own transaction: a failure never undoes the import.
            # Only this batch's steps are considered, and a record the user removed
            # from the canvas is never put back. A batch past the step limit is
            # owed and completed by the refresh in chunks; its receipt says so, and
            # how many automatically drawn steps this batch took off the canvas.
            try:
                # Said to wait before its own steps are decided: all of the case is decided again after this.
                waits = watched is None or tracing.marked_stale(session["case_id"])
                # Read before the transaction, whose lock a large original would hold.
                from .. import ledger_navigation
                ledger_navigation.read_unread_tables(session["case_id"])
                with db.transaction():
                    # Steps traced on the ledgers this batch changed are decided again (M1), then its new steps are registered.
                    phase("更新追踪")
                    withdrawn = tracing.after_import(session["case_id"], int(receipt["batch_id"]))
                    withdrawn += tracing.mains_marked(session["case_id"], newly_main)
                    traced = tracing.between_mains(session["case_id"], int(receipt["batch_id"]),
                                                   [*(item["account"] for item in receipt.get("main_detected", [])), *newly_main],
                                                   owe=True, import_id=import_id)
                    withdrawn += tracing.follow_rest(session["case_id"], watched, int(receipt["batch_id"]))
                    if traced["skipped"] is not None:
                        receipt["trace_skipped"] = {"steps": traced["skipped"], "limit": tracing.BATCH_STEP_LIMIT}
                    if withdrawn:
                        receipt["trace_withdrawn"] = {"steps": withdrawn}
                    if traced["skipped"] is not None or withdrawn:
                        db.x("update import_sessions set result_json=? where import_id=? and owner_token=?",
                             [_json(receipt), import_id, OWNER_TOKEN])
                if traced["skipped"] is not None or waits:
                    # The owed steps are drawn in the background right away, chunk by chunk; so is a case
                    # that waited before this batch.
                    tracing.refresh_later(session["case_id"])
            except Exception as error:
                # During a re-read, tracing joins the still-open case transaction.
                # A failed nested query has already marked it rollback-only.
                if (getattr(db._transaction_state, "depth", 0)
                        and getattr(db._transaction_state, "rollback_only", False)):
                    raise
                tracing.unwatch()
                diagnostics.record("import_trace_failed", error=error, import_id=import_id)
                # The import stands; its tracing waits for the next start or opening of the case.
                try:
                    with db.transaction():
                        tracing.mark_stale(session["case_id"], int(receipt["batch_id"]), import_id,
                                           [*(item["account"] for item in receipt.get("main_detected", [])), *newly_main])
                except Exception as marking:
                    if (getattr(db._transaction_state, "depth", 0)
                            and getattr(db._transaction_state, "rollback_only", False)):
                        raise
                    diagnostics.record("import_trace_mark_failed", error=marking, import_id=import_id)
        # Report completion only after the data commit has returned.
        with db.transaction():
            db.x("""update import_sessions set stage='done',updated_at=? where import_id=? and owner_token=?
                      and stage='importing' and result_json is not null""", [_now(), import_id, OWNER_TOKEN])
        with _unreported_lock:
            _unreported.pop(import_id, None)
        completing.close()
        # Committed: the case's running background decision is cut and asked again (a no-op inside a re-read).
        # A failure here is not the import's: it is recorded under its own name.
        try:
            from .decisions import queue as decision_queue
            decision_queue.source_changed(session["case_id"])
        except Exception as notifying:
            diagnostics.record("import_decision_notice_failed", error=notifying, import_id=import_id)
    except Exception as error:
        # Only an upgrade re-read runs this job inside another transaction.
        # Let its owner roll back and record the reason before issuing more SQL.
        if (getattr(db._transaction_state, "depth", 0)
                and (getattr(db._transaction_state, "rollback_only", False)
                     or isinstance(error, (MemoryError, db.duckdb.OutOfMemoryException, db.duckdb.InterruptException,
                                           foreground.GaveWay)))):
            raise
        code = ("import_memory_limit" if isinstance(error, (MemoryError, db.duckdb.OutOfMemoryException)) else
                "import_integrity_failed" if isinstance(error, import_validation.IntegrityError) else
                "disk_full" if (disk_space.explain(error) or ("", ""))[1] == "disk_full" else
                error.code if isinstance(error, ServiceError) and error.code in _errors else "import_failed")
        if request.get(_RESUMED_AFTER_RESTART) and isinstance(error, ServiceError):
            code = _replacement_read_error(request, error.code) or code
        diagnostics.record("import_failed", error=error, import_id=import_id, code=code)
        with db.transaction():
            now = _now()
            # A committed receipt is never turned into a failure.
            db.x("""update import_sessions set stage='error',done=0,result_json=null,error_code=?,updated_at=?,expires_at=?
                      where import_id=? and owner_token=? and stage in ('parsing','importing') and result_json is null""",
                 [code, now, now + dt.timedelta(days=30), import_id, OWNER_TOKEN])
    finally:
        completing.close()
        if carrying:
            from . import upgrade_reread
            upgrade_reread.release_replacement()
        import_preview_cache.discard(import_id)
        _close_staging(parsed)
        if journal_records is not None:
            journal_records.close()


def _check_saved_layout_amount_roles(session, manifest, layout, profile):
    """A previously ready physical selection may predate the amount-role check."""
    members = {entry["scope"]["member_path"]: entry for entry in manifest.get("layout_members", ())}
    with _source(session, snapshot=True) as snapshot:
        for region in layout["regions"]:
            entry = members.get(region["member_path"])
            if entry is None:
                raise ServiceError(409, "preview_changed", "已核证表区的物理范围已失效，请重新预览")
            row = region["header_row"]
            cells = import_ready_evidence._cells(snapshot, session, entry, {row}, profile, for_layout=True)[row]
            columns = table_import._columns([cell["value"] for cell in cells], profile)
            if any(not 1 <= column <= len(columns) for column in region["mapping"].values()):
                raise ServiceError(409, "preview_changed", "已核证表区的物理范围已失效，请重新预览")
            mapping = {field: columns[column - 1] for field, column in region["mapping"].items()}
            _table_mapping(region["mode"], mapping, columns, profile=profile, reject_nonposting_amounts=True)


def _previous_ordinary_money(session, stored, profile):
    return (profile in {table_import.VOUCHER_REFERENCE_PROFILE, *_PRE_FINANCIAL_TABLE_PROFILES}
            and session["suffix"] in {".csv", ".tsv", ".txt"}
            and stored.get(SOURCE_CURRENCY_INTERPRETATION_KEY) in (None, 1)
            and not any(stored.get(key) for key in (_CONFIRMED_LAYOUT, _INTAKE_KEY, _TRANSACTION_STATUS_POLICY,
                                                   "reference_policy", _REFERENCE_COLUMNS_TRIAL)))


def _standalone_table(source, **options):
    """Parse one table upload. A complete 32-column bank feedback CSV is read
    with the same strict reversal pairing as inside an archive (review H1,
    甲): format, not carrier, decides; its pairs are stated as D6 pairs."""
    if options.get("suffix", "").lower() != ".csv" or not options.get("_amount_sign"):
        return table_import.parse(source, **options)
    options["_strict_pairing"] = frozenset({table_import.BANK_FEEDBACK_32_COLUMNS})
    plan = table_import.parse(source, **options)
    # A complete 32-column header always carries its pairing hand-off, even
    # when the reading decides nothing itself (review NOFALL).
    if table_amount_sign.FALLBACK not in plan:
        return plan
    if isinstance(source, (bytes, bytearray, memoryview)):
        payload = bytes(source)
    else:
        source.seek(0)
        payload = source.read()

    def reparse(overrides):
        return table_import.parse(io.BytesIO(payload), **options, _amount_sign_overrides=overrides)
    from app import table_cancellations
    # The pairing reads the times its rows are booked at (amount-sign reading 29), and nothing else otherwise than it did.
    spelling = table_structure_reading.current_reversal_words(options.get("_structure_reading"), options["_amount_sign"])
    with table_structure_reading.reading(False, days=True, reversal_spelling=spelling):
        return table_cancellations.resolve_strict(plan, payload, reparse, record=False)


def _previous_money_equivalent(session, stored, columns, profile, manifest):
    if (not manifest or session["surface"] != "v1" or profile != table_import.VOUCHER_REFERENCE_PROFILE
            or not _previous_ordinary_money(session, stored, profile)):
        return False
    members = manifest.get("layout_members", ())
    if len(members) != 1 or members[0]["scope"]["header_rows"] != [1]:
        return False
    if stored.get(SOURCE_CURRENCY_INTERPRETATION_KEY) is None:
        earlier_aliases = table_import.SOURCE_CURRENCY_HEADINGS - {"币种代码"}
        if any(table_import._header_parts(column, profile)[0] in earlier_aliases
               for column in table_import._mapping_headers(columns, profile)):
            return False
    mapping = json.loads(session["mapping_json"])
    overrides = bool(stored.get("_table_overrides"))
    if overrides and "currency" not in mapping:
        return False
    try:
        with _source(session, snapshot=True) as original:
            plan = table_import.parse(original, suffix=session["suffix"], profile=profile,
                                      mode=session["mode"] if overrides else None, mapping=mapping if overrides else None,
                                      _auto_event_profile=True, _manual_mapping_evidence=overrides, _prove_previous_money=True,
                                      _unit_statement=_unit_version(stored), _return_interval=_retry_enabled(stored),
                                      _explicit_statement=_explicit_statement(stored),
                                      _amount_sign=table_amount_sign.session_read(stored),
                                      _structure_reading=table_structure_reading.session_reading(_session_reading(stored, table_structure_reading.RECEIPT_KEY)),
                                      _source_name=session["filename"])
    except table_import.TableImportError:
        return False
    document = plan["documents"][0] if plan.get("_previous_money_equivalent") else None
    return (document is not None and plan["columns"] == columns and plan["mode"] == session["mode"]
            and plan["mapping"] == mapping
            and all(document[field] == value for field, value in members[0]["scope"].items()))


def _stored_bank_name_policy(request):
    return request.get(table_import.COUNTER_BANK_NAME_POLICY_KEY) in (
        table_import.COUNTER_BANK_NAME_POLICY, _BANK_NAME_SOURCE_ONLY_POLICY, _BANK_NAME_UNASSIGNED_POLICY)


def _bank_name_mapping_present(plan):
    return any(item["field"] == "counter_bank_name" for item in plan["mapping_evidence"])


def _remember_bank_name_policy(request, plan):
    key = table_import.COUNTER_BANK_NAME_POLICY_KEY
    if request.get(key) in (_BANK_NAME_SOURCE_ONLY_POLICY, _BANK_NAME_UNASSIGNED_POLICY):
        request.pop(key)
    profile = plan["profile"]
    if profile not in table_import.ORDINARY_COUNTER_BANK_ROLE_PROFILES:
        return
    if _bank_name_mapping_present(plan):
        request[key] = table_import.COUNTER_BANK_NAME_POLICY
    elif key not in request and table_import.stored_counter_bank_name_columns(plan["columns"], profile):
        # A current preview can check a bank-name heading without selecting
        # a role for it. The import replays that decision; without it, it would
        # take this preview for one made before the heading was checked at all.
        request[key] = _BANK_NAME_UNASSIGNED_POLICY if plan["rows"] else _BANK_NAME_SOURCE_ONLY_POLICY


def _ordinary_direction_alternatives(session, request, profile):
    return (session["surface"] == "v1" and session["suffix"] in {".csv", ".tsv", ".txt"}
            and profile in table_import.DIRECTION_ALTERNATIVES_PROFILES
            and not request.get(_CONFIRMED_LAYOUT) and request.get(_INTAKE_KEY) != _INTAKE_POLICY)


def _stored_direction_alternatives(request):
    return request.get(table_import.DIRECTION_ALTERNATIVES_POLICY_KEY) == table_import.DIRECTION_ALTERNATIVES_POLICY


def _direction_alternatives_present(plan):
    return any(entry["basis"] == table_import.DIRECTION_ALTERNATIVES_POLICY for entry in plan["mapping_evidence"])


def _remember_direction_policies(request, plan):
    if _direction_alternatives_present(plan):
        request[table_import.DIRECTION_ALTERNATIVES_POLICY_KEY] = table_import.DIRECTION_ALTERNATIVES_POLICY
    else:
        request.pop(table_import.DIRECTION_ALTERNATIVES_POLICY_KEY, None)
    if plan.get(retained_directions.ORDINARY_CODES_KEY):
        request[retained_directions.ORDINARY_CODES_KEY] = True
    else:
        request.pop(retained_directions.ORDINARY_CODES_KEY, None)


def _remember_source_posting_holds(request, plan):
    key = table_import.SOURCE_POSTING_HOLDS_KEY
    if key in plan:
        request[key] = plan[key]
    else:
        request.pop(key, None)


def _old_direction_alternatives_changed(session, stored, profile, columns):
    if stored.get(table_import.DIRECTION_ALTERNATIVES_POLICY_KEY) == table_import.DIRECTION_ALTERNATIVES_TRIAL_POLICY:
        return True
    if _stored_direction_alternatives(stored) or not _ordinary_direction_alternatives(session, stored, profile):
        return False
    if table_structure_reading.reads_exported_codes(_reading_options(session, stored)["structure_reading"]):
        return False  # Its own preview read 收入/支出 as the flag's column where the cells said so (F91).
    if table_import.stored_direction_alternative_labels(columns, profile)[0]:
        return True
    members = stored.get(import_ready_evidence._KEY, {}).get("layout_members", ())
    if len(members) == 1 and len(members[0]["scope"]["header_rows"]) == 1:
        return False
    # A later region may declare a role absent from the first saved column list.
    with _source(session, snapshot=True) as original:
        parsed = _parse(original, suffix=session["suffix"], table_profile=profile, direction_alternatives=True,
                        **_reading_options(session, stored),
                        reference_policy=stored.get("reference_policy"), verified_reference=stored.get(_REFERENCE_COLUMNS_TRIAL))
    try:
        return _direction_alternatives_present(parsed[0].attrs["table_plan"])
    finally:
        _close_staging(parsed)


def _old_bank_name_ready_changed(session, stored, profile, columns):
    if (_stored_bank_name_policy(stored) or profile == table_import.COUNTER_BANK_NAME_TAB_PROFILE
            or profile not in table_import.ORDINARY_COUNTER_BANK_ROLE_PROFILES):
        return False
    if table_import.stored_counter_bank_name_columns(columns, profile):
        return True
    members = stored.get(import_ready_evidence._KEY, {}).get("layout_members", ())
    if len(members) == 1 and len(members[0]["scope"]["header_rows"]) == 1:
        return False
    if import_preview_cache.holds(import_preview_cache.key(session, profile, _table_overrides(session))):
        # This process sealed the preview with bank-name roles enabled and
        # recorded any role it proved, so the saved reading is not an old one.
        return False
    # A later region's columns aren't in the first saved mapping. Look at the
    # actual retained source before allowing the old interpretation to write.
    # Read it the way this session was registered: an intake source may only
    # be readable through its intake reader.
    with _source(session, snapshot=True) as original:
        parsed = _parse(original, suffix=session["suffix"], table_profile=profile,
                        **_reading_options(session, stored),
                        reference_policy=stored.get("reference_policy"),
                        verified_reference=stored.get(_REFERENCE_COLUMNS_TRIAL),
                        transaction_status_policy=stored.get(_TRANSACTION_STATUS_POLICY),
                        reported_bank_name_roles=True,
                        intake_policy=stored.get(_INTAKE_KEY),
                        pdf_member_observations=stored.get(_PDF_MEMBER_OBSERVATIONS) is True,
                        narrative_decisions=stored.get(_NARRATIVE_DECISIONS) is True)
    try:
        return _bank_name_mapping_present(parsed[0].attrs["table_plan"])
    finally:
        _close_staging(parsed)


def _old_reported_endpoint_scope(session, profile):
    return (profile in ({table_import.VOUCHER_REFERENCE_PROFILE, table_import.DEPOSIT_AMOUNT_PROFILE}
                        | table_import.PRIOR_ENDPOINT_NOTE_PROFILES)
            and session["suffix"] in {".csv", ".tsv", ".txt"}
            and table_import.reported_endpoint_columns(table_import._mapping_headers(
                json.loads(session["columns_json"] or "[]"), profile)) is not None)


def _equivalent_endpoint_ready(original, session, stored, profile, updated, manifest):
    if profile in table_import.PRIOR_ENDPOINT_NOTE_PROFILES:
        # Those ready receipts allowed a prefix to narrow the scope. Only
        # the refreshed original can authorize a new financial confirmation.
        return False
    if not manifest or any(stored.get(key) for key in (
            _INTAKE_KEY, _CONFIRMED_LAYOUT, _REFERENCE_COLUMNS_TRIAL, _TRANSACTION_STATUS_POLICY)):
        return False
    from app import source_ledger

    overrides = bool(stored.get("_table_overrides"))
    mapping = json.loads(session["mapping_json"]) if overrides else None
    mode = session["mode"] if overrides else None
    options = dict(suffix=session["suffix"], mode=mode, mapping=mapping,
                   _structure_reading=table_structure_reading.session_reading(_session_reading(stored, table_structure_reading.RECEIPT_KEY)),
                   _source_name=session["filename"],
                   voucher_reference=stored.get("reference_policy") is not None,
                   reference_policy=stored.get("reference_policy"), _manual_mapping_evidence=overrides,
                   _unit_statement=_unit_version(stored), _return_interval=_retry_enabled(stored),
                   _explicit_statement=_explicit_statement(stored),
                   _amount_sign=table_amount_sign.session_read(stored))
    try:
        plans = [table_import.parse(original, profile=version, **options) for version in (profile, updated)]
    except table_import.TableImportError:
        return False

    def recorded_outcomes(plan):
        for row in plan["records"]:
            ledger = json.loads(row["details"].get(source_ledger.FIELD, "{}"))
            details = row["details"]
            yield (row["record_key"], row["disposition"], row["reason_code"],
                   details.get("reason"), details.get("counterparty_basis"),
                   details.get("source_account_column"), details.get("source_field_evidence"),
                   ledger if ledger.get("kind") in {"ledger", "financial"} else None)

    old, new = plans
    for plan in plans:
        for document in plan["documents"]:
            for key in (table_import.COLUMN_QUESTIONS, table_import.COLUMN_QUESTIONS + "_omitted",
                        table_import.HEADING_WITHOUT_MONEY):
                document.pop(key, None)  # where to look, not what was read
    return (all(old[field] == new[field] for field in ("mode", "mapping", "columns", "documents", "rows"))
            and list(recorded_outcomes(old)) == list(recorded_outcomes(new)))


def _needs_currency_repreview(session, stored, columns, profile, manifest):
    if stored.get(SOURCE_CURRENCY_INTERPRETATION_KEY) == SOURCE_CURRENCY_INTERPRETATION_VERSION:
        return False
    if profile in table_import.SUPPORTED_PROFILES and profile not in table_import.STANDALONE_MATERIAL_PROFILES:
        layout_members = stored.get(import_ready_evidence._KEY, {}).get("layout_members", ())
        original_columns = table_import._mapping_headers(columns, profile)
        money = (_MONEY_MAPPING_FIELDS & json.loads(session.get("mapping_json") or "{}").keys()
                 or _MONEY_MAPPING_FIELDS & table_import._candidates(original_columns, profile).keys())
        multiple_regions = sum(len(entry["scope"]["header_rows"]) for entry in layout_members) > 1
        if money or multiple_regions:
            return not _previous_money_equivalent(session, stored, columns, profile, manifest)
    # A legacy archive preview retained only the first member's mapping.
    # Its original decisions cannot be recovered from that partial metadata.
    if profile in table_archive.SUPPORTED_PROFILES:
        return True
    if profile not in table_import.CURRENCY_CODE_ALIAS_PROFILES:
        return False
    members = stored.get(import_ready_evidence._KEY, {}).get("layout_members", ())
    if not members:
        return True
    new_headings = table_import.SOURCE_CURRENCY_HEADINGS - {"币种代码"}

    def affected(headings):
        return any(table_import._header_parts(heading, profile)[0] in new_headings for heading in headings)

    if affected(table_import._mapping_headers(columns, profile)):
        return True
    later_headers = []
    for entry in members:
        document = entry["document"]
        if affected(table_import._mapping_headers(document["columns"], profile)):
            return True
        later = set(entry["scope"]["header_rows"]) - {document["header_row"]}
        if later:
            later_headers.append((entry, later))
    if later_headers:
        with _source(session, snapshot=True) as snapshot:
            for entry, rows in later_headers:
                cells = import_ready_evidence._cells(snapshot, session, entry, rows, profile, for_layout=True)
                if any(affected([cell["value"] for cell in header]) for header in cells.values()):
                    return True
    return False


def _commit(case_id, import_id, body, surface, *, trial_roles=False, start=True, extra=None):
    _report_committed()
    with db.transaction():
        session = _session(case_id, import_id, surface, bind=True)
        if getattr(body, "column_edits", None) is not None:
            raise ServiceError(409, "preview_changed", "原列用途修改后请先重新预览")
        if getattr(body, "column_decisions", None) is not None:
            raise ServiceError(422, "column_decision_invalid", "映射建议须在预览中确认")
        revision = getattr(body, "ready_revision", None)
        manifest = None
        if surface == "v1" and session["stage"] not in (*_active_stages, "done") and revision is not None:
            manifest = import_ready_evidence.require_revision(session, revision)
        from . import import_source_money, materials
        material_group_id=materials.commit_group(session['case_id'],import_id,getattr(body,'material_group_id',None),session.get('request_json'))
        if session["stage"] in (*_active_stages, "done"):
            result = {"import_id": import_id, "started": False}
        else:
            case_derivation.require(session["case_id"])
            _source(session)
            if trial_roles:
                from . import import_column_trial

                if import_column_trial.mapping_conflict(session):
                    raise ServiceError(409, "trial_source_role_conflict", "原件说明与已登记映射冲突，请核对原件并重新预览")
            stored = json.loads(session.get("request_json") or "{}")
            if revision is None:
                require_replacement(session, stored, bind=True)
                # The old program could retire the original without marking
                # its implicit copy. Only a new, explicit confirmation can replace it.
                reviewed = stored.get(_REPLACEMENT_BINDING, {}).get("revoked") and stored.get(import_ready_evidence._KEY)
                if surface == "v1" and (reviewed or import_ready_evidence.requires_revision(session, stored)):
                    raise ServiceError(409, "ready_evidence_unavailable", "导入预览已失效，请重新预览")
            if stored.get("_table_profile") in {table_import.AMBIGUOUS_CSV_SOURCE_PROFILE,
                                               table_import.reported_account_material.PREVIOUS_LISTING_PROFILE}:
                raise ServiceError(409, "preview_changed", "请用留存原件重新预览，核对当前来源用途")
            profile = _table_profile(session)
            if profile == table_import.PREVIOUS_CSV_DIRECT_ORIGINAL_PROFILE:
                raise ServiceError(409, "preview_changed", "旧准备须用同一原件重新核对收付端点的适用行")
            if profile == table_import.PREVIOUS_BANK_FEEDBACK39_WORKBOOK_PROFILE:
                raise ServiceError(409, "preview_changed", "旧准备须用同一工作簿重新核对收付端点用途")
            if profile == table_import.PREVIOUS_CSV_SOURCE_COLUMN_PROFILE:
                raise ServiceError(409, "preview_changed", "旧来源用途未核物理表区，请用同一原件重新预览")
            if profile in table_import.PREVIOUS_CSV_DIRECTION_ROWS_PROFILES:
                raise ServiceError(409, "preview_changed", "旧方向用途未核原报方向所指账方，请用同一原件重新预览")
            if profile == table_import.PREVIOUS_CSV_SHORT_HEADER_BANK_PROFILE:
                raise ServiceError(409, "preview_changed", "请用同一原件重新预览银行原栏候选位置")
            if profile == table_import.PREVIOUS_CSV_REPORTED_HEADER_PROFILE:
                raise ServiceError(409, "preview_changed", "请用同一原件重新预览原报账号与卡号用途")
            if profile == table_import.PREVIOUS_CSV_REPORTED_MARKER_HEADER_PROFILE:
                raise ServiceError(409, "preview_changed", "请用同一原件重新预览表前的方向用途")
            if _reported_header_has_preamble(profile, stored):
                with _source(session, snapshot=True) as original:
                    try:
                        scope = table_import._reported_header_plan(table_import._bytes(original))
                    except table_import.TableImportError as exc:
                        raise ServiceError(409, "preview_changed", "表前的方向用途尚未核准，请重新预览") from exc
                if scope and scope["profile"] == table_import.CSV_REPORTED_MARKER_HEADER_PROFILE:
                    raise ServiceError(409, "preview_changed", "请用同一原件重新预览表前的方向用途")
            if _legacy_table_ready_session(profile, session):
                raise ServiceError(409, "preview_changed", "旧版准备未核对原币种和金额尺度，请重新上传原件预览")
            is_pdf = profile in _PDF_PROFILES
            is_table = profile in (*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES)
            if is_pdf:
                _validate_pdf_request(body, profile)
            if (profile in table_import.RETAINED_CSV_SOURCE_PROFILES | table_import.STANDALONE_MATERIAL_PROFILES
                    or profile == table_import.reported_account_material.LISTING_PROFILE):
                _validate_source_only_request(body, profile)
            if stored.get(_PDF_MEMBER_OBSERVATIONS) is True and (
                _account_values(getattr(body, "self_accounts", None))
                or _account_values(getattr(body, "mark_accounts", None))
            ):
                items = stored.get(_INTAKE_ITEMS, [])
                if any(item["role"] == pdf_text_observations.ROLE for item in items) and not any(
                    item["accepted"] for item in items
                ):
                    raise ServiceError(422, "invalid_pdf_mapping", "PDF 来源观察缺少账主依据，不能用于设置主账号")
            stored_policy = stored.get("reference_policy")
            if (profile == table_import.CSV_TAIL_REFERENCE_PROFILE and _REFERENCE_COLUMNS_TRIAL not in stored
                    and any(item["accepted"] for item in stored.get(_INTAKE_ITEMS, ()))):
                raise ServiceError(422, "invalid_reference_policy", "请先核证末行缺格原表的编号用途")
            layout = stored.get(_CONFIRMED_LAYOUT)
            if surface == "v1" and profile in table_import.REPORTED_ENDPOINT_PROFILES and revision is None:
                raise ServiceError(409, "preview_changed", "请按当前预览确认原报收付端点")
            if surface == "v1" and profile == table_import.BANK_FEEDBACK39_WORKBOOK_PROFILE and revision is None:
                raise ServiceError(409, "preview_changed", "请按当前工作簿预览确认原币、金额和端点")
            if (stored.get(_REFRESHED_MONEY_READY) and revision is None
                    and stored.get(import_ready_evidence._KEY, {}).get("layout_members")):
                raise ServiceError(409, "preview_changed", "请按当前原件预览确认币种与金额尺度")
            if ((layout or _REFERENCE_COLUMNS_TRIAL in stored or import_column_decision.frozen(stored)
                    or import_column_decision.said(stored)
                    or stored.get(retained_directions.ORDINARY_CODES_KEY) is True
                    or (stored.get(source_column_use.TEXT_POLICY) is True and source_column_use.CHOICES in stored)
                    or surface == "v1" and stored.get(import_source_money.RECEIPT_KEY) or profile in {
                    table_import.DEPOSIT_DIRECTION_TRIAL_PROFILE, table_import.REPORTED_PERSONNEL_FEEDBACK_PROFILE,
                    table_import.REPORTED_SUBACCOUNT_FIELDS_PROFILE, table_import.SCOPED_SHORT_ADDRESS_FEEDBACK_PROFILE,
                    table_import.SCOPED_CLIENT_FEEDBACK_PROFILE, table_import.CSV_SHORT_HEADER_BANK_PROFILE,
                    table_import.STANDALONE_ACCOUNT_FEEDBACK_PROFILE, table_import.reported_account_material.LISTING_PROFILE,
                    table_import.CSV_DIRECT_ORIGINAL_PROFILE,
                    *table_import.PHYSICAL_CSV_SOURCE_PROFILES,
                    *table_import.CSV_TAIL_ORDINARY_PROFILES})
                    and revision is None):
                raise ServiceError(409, "preview_changed", "提交已核证表区需要当前预览修订")
            if profile in table_import.VERIFIED_REFERENCE_PROFILES and _reference_history_conflicts(
                    session, verified=_REFERENCE_COLUMNS_TRIAL in stored):
                raise ServiceError(409, "reference_original_active", _errors["reference_original_active"])
            if "reference_policy" in getattr(body, "model_fields_set", vars(body)):
                if body.reference_policy is not None and (surface != "v1" or _table_profile(session) not in table_import.VOUCHER_REFERENCE_PROFILES):
                    raise ServiceError(422, "invalid_reference_policy", "引用策略仅适用于新版单文件表格的 v1 预览")
                if body.reference_policy != stored_policy:
                    raise ServiceError(409, "preview_changed", "引用策略与已校验预览不同，请先重新预览")
            columns = json.loads(session["columns_json"] or "[]")
            if (session["suffix"] in {".csv", ".tsv", ".txt", ".xlsx"}
                    and profile != table_import.PAYMENT_SOURCE_PROFILE
                    and table_import._payer_role_columns(table_import._mapping_headers(columns, profile))):
                raise ServiceError(409, "preview_changed", "旧预览未核付款银行账号与卡号两列职责，请重新上传原件预览")
            mapping = ({} if is_pdf else _table_mapping(body.mode, body.mapping, columns, profile=profile) if is_table
                       else _mapping(body.mode, body.mapping, columns))
            if is_table and (body.mode != session["mode"] or mapping != json.loads(session["mapping_json"])):
                raise ServiceError(409, "preview_changed", "映射与已校验预览不同，请先重新预览")
            if is_table:
                _reject_nonposting_amount_mapping(columns, mapping, profile)
                if _table_overrides(session) and _legacy_identity_echoes(session, stored, profile, mapping):
                    _refuse_readings([identity_reading.RECEIPT_KEY], stored, import_id)
                if (_old_direction_alternatives_changed(session, stored, profile, columns)
                        or _stored_direction_alternatives(stored) and revision is None):
                    raise ServiceError(409, "preview_changed", "请按同一原件的当前预览核对收付标志和交易金额")
                if _old_bank_name_ready_changed(session, stored, profile, columns):
                    raise ServiceError(409, "preview_changed", "请用同一原件重新核对对方银行名称的用途")
                if (surface == "v1" and _stored_bank_name_policy(stored) and stored.get(import_ready_evidence._KEY)
                        and revision is None):
                    raise ServiceError(409, "preview_changed", "请按当前预览确认原报对方银行名称")
                if _old_reported_endpoint_scope(session, profile):
                    with _source(session, snapshot=True) as original:
                        try:
                            updated = table_import.reported_endpoint_repreview_profile(
                                original, session["suffix"], structure_reading=table_structure_reading.session_reading(
                                    _session_reading(stored, table_structure_reading.RECEIPT_KEY)))
                        except table_import.TableImportError as exc:
                            raise ServiceError(409, "preview_changed", "原件端点作用域未核准，请重新核对") from exc
                        if updated and not _equivalent_endpoint_ready(original, session, stored, profile, updated, manifest):
                            raise ServiceError(409, "preview_changed", "请用已登记的同一原件重新预览收付端点")
                if _needs_currency_repreview(session, stored, columns, profile, manifest):
                    raise ServiceError(409, "preview_changed", "旧准备须按同一原件重新核对币种与金额尺度")
                if layout:
                    _check_saved_layout_amount_roles(session, manifest, layout, profile)
            if session["suffix"] == ".zip" and not is_table and (body.mode != "B" or mapping != feedback_import.MAPPING):
                raise ServiceError(422, "fixed_feedback_mapping", "资金反馈包的格式规则不可更改，请重新预览")
            request = _request(body, mapping)
            from . import ordinary_posting_review as posting_owner
            if context := stored.get(posting_owner.KEY):
                posting_owner.require_current(session,context,revision)
                if body.mode!=session["mode"] or mapping!=json.loads(session["mapping_json"]):
                    raise ServiceError(409,"posting_review_changed","核对的原行或映射已变更")
                request[posting_owner.KEY]={**context,"write_revision":revision}
                request["ready_revision"]=revision
            from . import ordinary_book_review
            if (book_receipt := stored.get(ordinary_book_review.KEY)) and book_receipt["revision"]==revision:
                if book_receipt.get("choice"):
                    ordinary_book_review.check_owner(session,book_receipt,revision)
                request[ordinary_book_review.KEY] = book_receipt
            request['material_group_id']=material_group_id
            if _HISTORY_ADMISSION in stored:
                request[_HISTORY_ADMISSION] = stored[_HISTORY_ADMISSION]
            if SOURCE_CURRENCY_INTERPRETATION_KEY in stored:
                request[SOURCE_CURRENCY_INTERPRETATION_KEY] = stored[SOURCE_CURRENCY_INTERPRETATION_KEY]
            for key in (READINGS_KEY, table_import.CELL_READING_KEY, table_structure_reading.SESSION_KEY,
                        table_amount_sign.SESSION_KEY, long_number_reading.SESSION_KEY, identity_reading.SESSION_KEY,
                        unit_statement_reading.SESSION_KEY):
                if key in stored:
                    request[key] = stored[key]
            if _stored_bank_name_policy(stored):
                request[table_import.COUNTER_BANK_NAME_POLICY_KEY] = stored[table_import.COUNTER_BANK_NAME_POLICY_KEY]
            if _stored_direction_alternatives(stored):
                request[table_import.DIRECTION_ALTERNATIVES_POLICY_KEY] = table_import.DIRECTION_ALTERNATIVES_POLICY
            if holds := stored.get(table_import.SOURCE_POSTING_HOLDS_KEY):
                request[table_import.SOURCE_POSTING_HOLDS_KEY] = holds
            if stored.get(retained_directions.ORDINARY_CODES_KEY) is True:
                request[retained_directions.ORDINARY_CODES_KEY] = True
            if stored.get(_INTAKE_KEY) == _INTAKE_POLICY:
                request[_INTAKE_KEY] = _INTAKE_POLICY
                request[_INTAKE_ITEMS] = stored.get(_INTAKE_ITEMS, [])
                for key in (import_ready_evidence._SOURCE_BALANCE_ROLES, import_source_money.RECEIPT_KEY):
                    if source_roles := stored.get(key):
                        request[key] = source_roles
            if stored.get(_PDF_MEMBER_OBSERVATIONS) is True:
                request[_PDF_MEMBER_OBSERVATIONS] = True
            for key in (_MEMBER_ISOLATION, _MEMBER_READINGS, _PDF_MEMBERS, _READING, _BATCH):
                if key in stored:
                    request[key] = stored[key]
            if stored.get(_NARRATIVE_DECISIONS) is True:
                request[_NARRATIVE_DECISIONS] = True
            if stored.get(_ACCOUNT_USE_CODE_TRIAL) is True:
                request[_ACCOUNT_USE_CODE_TRIAL] = True
            if status_policy := stored.get(_TRANSACTION_STATUS_POLICY):
                request[_TRANSACTION_STATUS_POLICY] = status_policy
            if is_pdf:
                request["_table_profile"] = profile
                if profile == pdf_import.PROFILE:
                    request["_pdf_plan"] = stored.get("_pdf_plan")
            if session["suffix"] == ".zip":
                request["_feedback_profile"] = _feedback_profile(session)
            if is_table:
                overrides = _table_overrides(session)
                request.update(_table_profile=_table_profile(session), _table_overrides=overrides,
                               _manual_mapping_evidence_v1=overrides)
                if source_column_use.CHOICES in stored:
                    request[source_column_use.CHOICES] = stored[source_column_use.CHOICES]
                if source_column_use.TEXT_POLICY in stored and revision is not None:
                    request[source_column_use.TEXT_POLICY] = stored[source_column_use.TEXT_POLICY]
                elif source_column_use.TEXT_POLICY in stored:
                    import_preview_cache.discard(import_id)
                from .import_posting_overlap import BALANCED_HERE, HOLD, HOLD_REASONS, POSTING_IDENTITY_KEY
                if POSTING_IDENTITY_KEY in stored:
                    request[POSTING_IDENTITY_KEY] = stored[POSTING_IDENTITY_KEY]
                for key in (HOLD, HOLD_REASONS, BALANCED_HERE):
                    if key in stored:
                        request[key] = stored[key]
                if same_ledger_repeat.SESSION_KEY in stored:
                    request[same_ledger_repeat.SESSION_KEY] = stored[same_ledger_repeat.SESSION_KEY]
                if stored_policy is not None:
                    request["reference_policy"] = stored_policy
                    if "reference_policy_basis" in stored:
                        request["reference_policy_basis"] = stored["reference_policy_basis"]
                    if _REFERENCE_COLUMNS_TRIAL in stored:
                        request[_REFERENCE_COLUMNS_TRIAL] = stored[_REFERENCE_COLUMNS_TRIAL]
                for kept in (import_column_decision.KEY, import_column_decision.FLAGS, import_column_decision.PARTIES,
                             import_column_decision.MEMBERS, import_column_decision.ROWS, import_column_decision.ANSWERING, import_column_decision.FIRST_READING):
                    if kept in stored:
                        request[kept] = stored[kept]
                if revision is not None and not (extra or {}).get(_RESUMED_UPDATED):
                    from .decisions.import_queue import COMMITTED_REVISION
                    # The preview's 2+1 questions keep being answered and shown after the import.
                    request[COMMITTED_REVISION] = revision
                if layout:
                    request[_CONFIRMED_LAYOUT] = layout
                    if _TRIAL_LAYOUT_DECISION in stored:
                        request[_TRIAL_LAYOUT_DECISION] = stored[_TRIAL_LAYOUT_DECISION]
            if surface == "v1" and revision is None:
                # A failed attempt has already replaced the ready manifest.
                # Its retry stays on that acceptance, without granting column access.
                accepted = (stored.get(import_ready_evidence._KEY) or {}).get("revision")
                if session["stage"] == "error" and stored.get(REREAD_REPLACES_KEY):
                    accepted = _accepted_revision(stored)
                if accepted:
                    request[_ACCEPTED_REVISION] = accepted
            if stored.get(REREAD_REPLACES_KEY) and _REPLACEMENT_BINDING not in stored:
                # Older open previews did not persist the original batch.
                require_replacement(session, stored, bind=True)
            for key in (REREAD_REPLACES_KEY, _REPLACEMENT_BINDING, UPGRADE_REREAD_KEY):
                if key in stored:
                    request[key] = stored[key]
            from . import upgrade_reread
            request[GENERATION_KEY] = upgrade_reread.REREAD_GENERATION
            request.update({_CODE_IDENTITY_KEY: code_identity(), _COMMITTED_AT_KEY: _now().isoformat()}, **(extra or {}))
            db.x("""update import_sessions set mode=?,mapping_json=?,request_json=?,stage='parsing',done=0,total=0,
                      result_json=null,error_code=null,attempt=attempt+1,owner_token=?,updated_at=?
                      where import_id=?""", [body.mode, _json(mapping), _json(request), OWNER_TOKEN, _now(), import_id])
            result = {"import_id": import_id, "started": True}
    if result["started"] and start:
        try:
            threading.Thread(target=_run, args=(import_id,), daemon=True, name=f"import-{import_id[:8]}").start()
        except Exception:
            import_preview_cache.discard(import_id)
            with db.transaction():
                now = _now()
                db.x("""update import_sessions set stage='error',error_code='import_failed',updated_at=?,expires_at=?
                          where import_id=? and owner_token=? and stage='parsing'""",
                     [now, now + dt.timedelta(days=30), import_id, OWNER_TOKEN])
            raise ServiceError(500, "import_start_failed", "无法启动导入任务，请重试") from None
    if surface == "v1":
        result["case_id"] = str(case_id)
    return result


def commit(case_id, import_id, body, *, trial_roles=False):
    return _commit(case_id, import_id, body, "v1", trial_roles=trial_roles)


def legacy_commit(body):
    return _commit(body.case_id, body.import_id, body, "legacy")


_RESUMED_NOTICE = "该导入曾因程序关闭中断，重启后已用保存的原文件自动完成，未重复入账"
# A redo after an update commits what a fresh upload would under the current reading.
_RESUMED_UPDATED = "_resumed_with_current_reading"
_RESUMED_UPDATED_NOTICE = "该导入曾因程序关闭中断，重启后已按当前版本的读法用保存的原文件自动完成，未重复入账"


def _resumed(session):
    return bool(session["request_json"] and json.loads(session["request_json"]).get(_RESUMED_AFTER_RESTART))


def _resumed_notice(session):
    """The one line a redo at start adds to its completion, once it is done; otherwise None."""
    request = json.loads(session["request_json"] or "{}")
    if session["stage"] != "done" or not request.get(_RESUMED_AFTER_RESTART):
        return None
    return _RESUMED_UPDATED_NOTICE if request.get(_RESUMED_UPDATED) else _RESUMED_NOTICE


def _progress(case_id, import_id, surface):
    session = _session(case_id, import_id, surface)
    if session["stage"] == "ready":
        raise ServiceError(404, "import_job_not_found", "导入任务不存在，请确认已开始导入")
    stage, error_code = session["stage"], session["error_code"]
    error = _errors.get(error_code, _messages["error"]) if stage == "error" else None
    if error and error_code == "source_unreadable":
        error = "暂时无法读取原件，未替换原批次。请稍后重试。"
    if error and error_code == "reading_repreview":
        names = json.loads(session["request_json"] or "{}").get(_REPREVIEW_READINGS) or []
        error += "（涉及：" + "、".join(_READING_NAMES.get(name, name) for name in names) + "）" if names else ""
    result = {"import_id": import_id, "stage": stage, "done": session["done"], "total": session["total"],
              "message": error or (stage == "importing" and import_progress.write_message(session)) or _messages[stage],
              "result": json.loads(session["result_json"]) if session["result_json"] and stage == "done" else None,
              "error": error, "error_code": error_code,
              "source_available": _source_available(session),
              "recoverable": stage == "error" and _source_available(session),
              "resumed_after_restart": _resumed(session), "resumed_notice": _resumed_notice(session)}
    feedback = (result["result"] or {}).get("feedback")
    if stage == "done" and feedback:
        result["message"] = f"自动处理完成，全部 {feedback['record_total']} 条来源记录已保存"
    if stage == "done" and result["resumed_notice"]:
        result["message"] = f"{result['message']}；{result['resumed_notice']}"
    if stage == "done" and (result["result"] or {}).get("source_id"):
        # Read only committed journal facts. In-flight writes have no per-file
        # completion receipt and must not be presented as successful imports.
        source_id = result["result"]["source_id"]
        operations = db.q_raw("select active from import_source_operations where case_id=? and source_id=?",
                              [session["case_id"], source_id])
        result["withdrawn"] = bool(operations and not operations[0]["active"])
        members = {}
        for row in db.q_raw("""select member_path,disposition,count(*) n from import_records
                where case_id=? and source_id=? group by member_path,disposition order by member_path,disposition""",
                [session["case_id"], source_id]):
            members.setdefault(row["member_path"], {})[row["disposition"]] = row["n"]
        result["member_results"] = [{"member_path": path, "dispositions": counts} for path, counts in members.items()]
    if surface == "v1":
        result["case_id"] = str(case_id)
    return result


SUMMARIZING_MESSAGE = "正在汇总"


def progress(case_id, import_id):
    _report_committed(wait=False)
    with db.read_snapshot():
        try:
            return _progress(case_id, import_id, "v1")
        except ServiceError as error:
            # A first preview has no import yet; it reports the rows read so far.
            cid = str(_cid(case_id))
            with _preview_progress_lock:
                entry = _preview_progress.get(import_id)
                own = entry is not None and entry["case_id"] == cid
                rows = entry["rows"].total if own else None
                percent = entry["rows"].percent if own else None
                summarizing = own and entry["rows"].summarizing
                waiting = (entry is not None and not entry["admitted"][0] and _redo_previewing.is_set()
                           and _redo_holder[0][0] is None)
            if error.code != "import_not_found" or rows is None:
                raise
            # Queued behind a startup redo of an interrupted import, the preview says so.
            return {"case_id": cid, "import_id": import_id, "stage": "previewing", "done": rows, "total": 0,
                    "message": REDO_WAIT_MESSAGE if waiting else SUMMARIZING_MESSAGE if summarizing else "正在识别文件…",
                    "percent": percent, "result": None, "error": None}


def legacy_progress(import_id, case_id=None):
    _report_committed(wait=False)
    with db.read_snapshot():
        return _progress(case_id, import_id, "legacy")



def _source_available(session):
    return _source_availability_issue(session) is None


def _source_availability_issue(session):
    # Availability is a cheap filesystem indication. Commit/repreview/download
    # always perform the full content digest check before using a source.
    if session["source_state"] != "retained":
        return "source_missing"
    try:
        path = _path(session["import_id"], session["suffix"])
        if stat.S_ISREG(path.lstat().st_mode):
            return None
    except FileNotFoundError:
        pass
    except (OSError, ServiceError):
        return "source_unreadable"
    _retire_source_grants(session)
    return "source_missing"


def _source_session(case_id, source_id):
    with db.read_lock():
        cid = _cid(case_id)
        rows = db.q_raw("select * from import_sources where case_id=? and source_id=? and origin='upload'", [cid, source_id])
        sessions = db.q_raw("select * from import_sessions where case_id=? and import_id=?", [cid, source_id])
        if (not rows or not sessions or rows[0]["sha256"] != sessions[0]["sha256"]
                or rows[0]["size_bytes"] != sessions[0]["size_bytes"]):
            raise _missing()
        return sessions[0]


def source_is_available(case_id, source_id):
    try:
        return _source_available(_source_session(case_id, source_id))
    except ServiceError:
        return False


def _registered_original(cid, source_id):
    rows = db.q_raw("""select p.case_id,p.filename,p.sha256,p.size_bytes,p.imported_at,m.material_name,
                s.import_id,s.source_state,s.suffix,b.id active_batch_id,o.active,s.request_json,s.revoked_revision
            from import_sources p
            left join import_sessions s on s.case_id=p.case_id and s.import_id=p.source_id
                and s.sha256=p.sha256 and s.size_bytes=p.size_bytes
            left join import_materials m on m.case_id=p.case_id and m.source_id=p.source_id
            left join import_source_operations o on o.case_id=p.case_id and o.source_id=p.source_id
            left join batches b on b.case_id=p.case_id and b.id=o.batch_id and o.active
                and s.stage='done' and cast(b.id as varchar)=json_extract_string(s.result_json,'$.batch_id')
                and json_extract_string(s.result_json,'$.source_id')=p.source_id
            where p.case_id=? and p.source_id=? and p.origin='upload'""", [cid, source_id])
    if not rows:
        raise _missing()
    return rows[0]


def _accepted_revision(request):
    from .decisions.import_queue import COMMITTED_REVISION

    return request.get(COMMITTED_REVISION) or request.get(_ACCEPTED_REVISION)


def replacement_binding(original):
    revision = _accepted_revision(json.loads(original["request_json"] or "{}"))
    return {"case_id": original["case_id"], "source_id": original["import_id"],
            "batch_id": original["active_batch_id"], "revision": revision,
            "revoked": bool(revision and original["revoked_revision"] == revision)}


class _ProbeReadError(ServiceError):
    """Only the redo's temporary copy failed verification."""


def require_replacement(session, request, *, bind=False, repreview=False):
    """Return only the original's still active, receipted batch. Even
    hard-linked uploads can become independent through a path replacement."""
    replaced = request.get(REREAD_REPLACES_KEY)
    if not replaced:
        return None
    try:
        original = _registered_original(session["case_id"], replaced)
    except ServiceError:
        raise ServiceError(409, "reread_source_changed", "原批次已变化，请重新打开导入记录核对") from None
    if (original["active_batch_id"] is None or original["sha256"] != session["sha256"]
            or original["size_bytes"] != session["size_bytes"]):
        raise ServiceError(409, "reread_source_changed", "原批次已变化，请重新打开导入记录核对")
    actual = replacement_binding(original)
    expected = request.get(_REPLACEMENT_BINDING)
    # A retired preview remains inspectable. Only a new user preview can
    # bind it again. The original case, batch and revision never float.
    if expected and any(expected[key] != actual[key] for key in ("case_id", "source_id", "batch_id", "revision")):
        raise ServiceError(409, "reread_source_changed", _errors["reread_source_changed"])
    _source(original)
    try:
        _source(session)
    except ServiceError as error:
        # The original above and the accepted upload after takeover are
        # still authoritative. Only the probe itself carries this marker.
        if _REDO_PROBE_OF in request:
            raise _ProbeReadError(error.status, error.code, error.message) from error
        raise
    retired = session.get("revoked_revision")
    stage = session.get("stage")
    preview = (request.get(import_ready_evidence._KEY) or {}).get("revision")
    historical = stage == "ready" and retired and retired == preview
    # Only a user preview can rebind after a confirmed loss. A frozen
    # pre-binding request cannot prove that the user reviewed it afterwards.
    renewing = repreview and stage == "error"
    accepted = _accepted_revision(request)
    retired_attempt = stage in (*_active_stages, "error") and retired and (not accepted or retired == accepted)
    if expected:
        changed = expected["revoked"] != actual["revoked"]
    else:
        changed = actual["revoked"] and (stage is not None or _REDO_PROBE_OF in request)
    if not renewing and (retired_attempt or (changed and not historical)):
        raise ServiceError(409, "ready_evidence_unavailable", _errors["ready_evidence_unavailable"])
    if bind:
        request[_REPLACEMENT_BINDING] = actual
    return original["active_batch_id"]


def source_metadata(case_id, source_id):
    with db.read_snapshot():
        cid = _cid(case_id)
        original = _registered_original(cid, source_id)
        batch_id = original["active_batch_id"]
        return {"case_id": str(cid), "source_id": source_id, "filename": original["filename"],
                "sha256": original["sha256"], "size_bytes": original["size_bytes"],
                "registered_at": original["imported_at"].isoformat(timespec="seconds") + "Z",
                "material_name": original["material_name"], "source_available": _source_available(original),
                "active_batch_id": str(batch_id) if batch_id is not None else None, "withdrawn": original["active"] is False}


# A page of a large case reads for seconds; one that holds its snapshot longer is not waited for.
READER_WAIT_SECONDS = 60


@contextlib.contextmanager
def _withdrawal(case_id):
    """A withdrawal rebuilds the same ledgers as an import, even for a tiny batch.

    Gives the case, and what a withdrawal that uses no canvas row holds meanwhile (``db.canvases_beside``)."""
    from . import upgrade_reread
    with ExitStack() as stack:
        if getattr(db._transaction_state, "depth", 0):
            stack.enter_context(db.transaction())
            yield _cid(case_id), nullcontext
            return
        cid = _cid(case_id)
        case_derivation.require(cid)
        # A graph reader may keep its old snapshot until the withdrawal
        # returns. Do not wait for that reader to change global settings,
        # except where the rebuild needs the borrowed budget: a large case.
        # The loan (taken before the writers' lock, db._loans) is then None.
        large = upgrade_reread.large_write(cid)
        limit = stack.enter_context(db.memory_headroom(
            "import", relieve=upgrade_reread.models_give_way(cid), wait=READER_WAIT_SECONDS if large else False))
        stack.enter_context(db._lock)
        if limit is None or not db._read_admission.acquire(timeout=READER_WAIT_SECONDS if large else 0):
            stack.enter_context(db.transaction())
            yield cid, nullcontext
            return
        try:
            stack.enter_context(db.import_transaction(single_thread=upgrade_reread.serial_write(cid, limit)))
        finally:
            db._read_admission.release()
        yield cid, db.canvases_beside


# Only a finished request can distinguish a rollback from the old committed
# snapshot of a writer still in progress. Keep no credentials or row data.
# Eviction and service restart give "unknown", never permission to replay.
_withdrawal_lock = threading.Lock()
_withdrawal_results = {}
_withdrawal_steps = {}  # the one that runs now -> what gives its present step (withdrawal_rejudge.Originals)


def _withdraw(operation_id, case_id, batch_id, source_id, chosen):
    """Withdraw the batch ``chosen(case)`` names and judge again what was judged beside it (``withdrawal_rejudge``).

    Returns (case, batch, steps taken off the canvases, the names of the files that stay as they were judged)."""
    key = (operation_id, str(case_id), str(batch_id), source_id)
    if operation_id:
        if not re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", operation_id):
            raise ServiceError(422, "invalid_request", "撤回操作标识无效")
        with _withdrawal_lock:
            if key in _withdrawal_results:
                raise ServiceError(409, "withdrawal_repeated", "请先核对原撤回结果")
            _withdrawal_results[key] = None
    from . import tracing, upgrade_reread, withdrawal_rejudge
    outcome, left = "not_applied", set()
    # Read before the write lock is taken: an original takes as long to read as at its import.
    originals = None if getattr(db._transaction_state, "depth", 0) else withdrawal_rejudge.Originals()
    try:
        if operation_id and originals:
            with _withdrawal_lock:
                _withdrawal_steps[key] = originals.step
        while True:
            # Each time: an import waited for may have ended without writing that it did.
            _report_committed()
            try:
                with upgrade_reread._rolled_back_cleanly(), _withdrawal(case_id) as (cid, canvases_beside):
                    batch = chosen(cid)
                    upgrade_reread.preserve_pending_copies(cid, batch)
                    steps, kept = withdrawal_rejudge.withdraw(cid, batch, left, canvases_beside, originals)
                    names = [row["filename"] for row in db.q_raw("""select filename from import_sources
                        where case_id=? and source_id in (select unnest(?::varchar[])) order by imported_at,source_id""", [cid, kept])] if kept else []
                    # A failure while leaving the transaction is not proof of
                    # rollback. Publication to the decision queue is post-commit.
                    outcome = "unknown"
                outcome = "withdrawn"
                break
            except withdrawal_rejudge.Refused as refused:
                left.update(refused.sources)
                outcome = "not_applied"
            except ServiceError as error:
                # Another import began while the originals were read: they are kept until it is done.
                if error.code != "import_in_progress" or not (originals and originals.wait()):
                    raise
            except withdrawal_rejudge.Unread as unread:
                outcome = "not_applied"
                left.update(originals.read(unread.sources))
    finally:
        if originals:
            originals.close()
        if operation_id:
            with _withdrawal_lock:
                _withdrawal_steps.pop(key, None)
                _withdrawal_results[key] = outcome
                if len(_withdrawal_results) > 1024:
                    oldest = next(k for k, value in _withdrawal_results.items() if value is not None)
                    del _withdrawal_results[oldest]
    # Committed: the case's running background decision is cut and asked again.
    from .decisions import queue as decision_queue
    decision_queue.source_changed(cid)
    # It looks in the background whether steps wait: read here, the answer would wait behind a page that is open.
    tracing.refresh_later(cid)
    return cid, batch, steps, names


def withdrawal_status(operation_id, case_id, batch_id, source_id):
    from .. import analysis_snapshot
    key = (operation_id, str(case_id), str(batch_id), source_id)
    with _withdrawal_lock:
        outcome, step = _withdrawal_results.get(key), _withdrawal_steps.get(key)
    if outcome is None:
        message = step() if step else None
        return {"state": "unknown", **({"message": message} if message else {})}
    with db.read_snapshot():
        cid = _cid(case_id)
        active = bool(db.q_raw("select 1 from batches where case_id=? and id=?", [cid, batch_id]))
        if source_id is not None:
            original = _registered_original(cid, source_id)
            if active and str(original["active_batch_id"]) != str(batch_id):
                return {"state": "unknown"}
            if not active and original["active"] is not False:
                return {"state": "unknown"}
        return {"case_id": str(cid), "batch_id": str(batch_id), "source_id": source_id,
                "operation_id": operation_id, "analysis_revision": analysis_snapshot.revision(cid),
                "state": outcome, "batch_active": active}


def withdraw_source(case_id, source_id, expected_batch_id, *, operation_id=None):
    def chosen(cid):
        batch_id = _registered_original(cid, source_id)["active_batch_id"]
        if batch_id is None or str(batch_id) != expected_batch_id:
            raise ServiceError(409, "source_operation_changed", "该原件的导入状态已变化，请重新核对文件信息。")
        if db.q_raw("select 1 from import_sessions where case_id=? and stage in ('parsing','importing') limit 1", [cid]):
            raise ServiceError(409, "import_in_progress", "请在当前案件的导入结算后撤回。")
        return batch_id

    cid, batch_id, steps, kept = _withdraw(operation_id, case_id, expected_batch_id, source_id, chosen)
    return {"case_id": str(cid), "source_id": source_id, "batch_id": str(batch_id), **_withdrawal_notes(steps, kept)}


def withdraw_batch(case_id, batch_id, *, operation_id=None):
    _, _, steps, kept = _withdraw(operation_id, case_id, batch_id, None, lambda cid: batch_id)
    return {"ok": True, **_withdrawal_notes(steps, kept)}


def _withdrawal_notes(steps, kept):
    # Automatically drawn steps the withdrawal took off the canvas are said, as on import (Mid 1). So are the files that
    # still count as they were judged beside the withdrawn one: only importing them again can change that.
    return {**({"trace_withdrawn": {"steps": steps}} if steps else {}), **({"import_again": {"filenames": kept}} if kept else {})}


def _withdraw_batch(case_id, batch_id, *, defer_projection=False):
    return _withdraw_batches(case_id, [batch_id], defer_projection=defer_projection)


def _withdraw_batches(case_id, batches, *, defer_projection=False):
    """Withdraw the batches in turn, and derive the case again once."""
    from . import tracing
    watched = None if defer_projection else tracing.watch(case_id)
    gone = [_withdraw_facts(case_id, batch_id, defer_projection=defer_projection) for batch_id in batches]
    if defer_projection:
        return 0
    from app import analysis_snapshot, event_resolution, source_ledger
    # The cards the remaining rows write beside their accounts decide whose number each is.
    source_ledger.refresh_index(db.con(), case_id)
    evidence_resolution.rebuild(case_id)
    event_resolution.rebuild(case_id, changed_sources=sorted({source for sources, *_ in gone for source in sources}))
    analysis_snapshot.invalidate(case_id, refresh_source_index=False)
    # The dots and receipts that name a withdrawn record go with it; the
    # anchors they left are decided again on the remaining ledger (F31, F32).
    return (sum(tracing.forget_flows(case_id, *named) for _, *named in gone)
            + tracing.follow_rest(case_id, watched))


def _withdraw_facts(case_id, batch_id, *, defer_projection):
    """Take a batch's own facts out of the case. Unless deferred: its sources, and what its tracing is forgotten by."""
    if not db.q("select id from batches where id=? and case_id=?", [batch_id, case_id]):
        raise ServiceError(404, "batch_not_found", "批次不存在")
    if not defer_projection:
        from . import tracing
        changed_sources = [row["source_id"] for row in db.q_raw("""
            select s.source_id from flow_sources s join flows f on f.id=s.flow_id and f.case_id=s.case_id
              where s.case_id=? and f.batch_id=?
            union select source_id from import_source_operations where case_id=? and batch_id=?
            """, [case_id, batch_id, case_id, batch_id])]
    # A flow written by this operation's row and still supported by another
    # ledger's row (stored before each ledger kept its own observation) takes
    # the own account that the remaining originals state, or none. It reads
    # the links this operation is about to remove, inside this transaction.
    from . import import_posting_overlap
    import_posting_overlap.reattribute_withdrawn_ledgers(case_id, batch_id, _source)
    # Withdraw this operation's support first. A retained source metadata
    # row alone is not support: require a live operation and its flow link.
    db.x("update import_source_operations set active=false where case_id=? and batch_id=?", [case_id, batch_id])
    db.x("update evidence_sources set active=false where case_id=? and batch_id=?", [case_id, batch_id])
    db.x("""update flows as f set batch_id=s.batch_id from (
             select fs.flow_id,min(e.batch_id) batch_id from flow_sources fs
             join import_source_operations e on e.case_id=fs.case_id and e.source_id=fs.source_id and e.active
             join batches b on b.case_id=e.case_id and b.id=e.batch_id
             where fs.case_id=? group by fs.flow_id
             ) s where f.case_id=? and f.batch_id=? and f.id=s.flow_id""", [case_id, case_id, batch_id])
    # batch_id is retained storage ownership, not the historical receipt.
    # Unlinked legacy imports keep their existing deletion behavior; never
    # infer another operation from filenames or resurrect removed facts.
    if not defer_projection:
        removed = [row["id"] for row in db.q("select id from flows where batch_id=? and case_id=?", [batch_id, case_id])]
        changed, ties = tracing.changed_records(case_id, "batch_id=?", [batch_id]), tracing.number_ties(case_id, batch_id)
        touched = {account for item in changed for account in item["accounts"]}
        db.x("delete from tracked_flows where case_id=? and flow_id in "
             "(select id from flows where batch_id=? and case_id=?)", [case_id, batch_id, case_id])
    from app import source_ledger
    db.x("""update import_records set disposition='removed',reason_code='flow_deleted'
             where case_id=? and not (
                disposition='non_transaction' and reason_code='reversal_pair'
                and (contains(details_json,'"reversal_support"') or (case_id,source_id,record_no) in (
                    select case_id,source_id,record_no from reversal_readbacks)))
             and not (
                disposition in ('unresolved','non_monetary','cancelled')
                and json_extract_string(details_json,'$.source_ledger_evidence') is not null
                and source_id in (select source_id from import_sources where parser_version in (""" + source_ledger._profiles() + """)))
             and (source_id,record_no) in
             (select s.source_id,s.source_row from flow_sources s join flows f on f.id=s.flow_id and f.case_id=s.case_id
              where s.case_id=? and (f.batch_id=? or s.source_id in
                (select source_id from import_source_operations where case_id=? and batch_id=?)))""",
         [case_id, case_id, batch_id, case_id, batch_id])
    db.x("""delete from flow_sources where case_id=? and
             (flow_id in (select id from flows where batch_id=? and case_id=?) or
              source_id in (select source_id from import_source_operations where case_id=? and batch_id=?))""",
         [case_id, batch_id, case_id, case_id, batch_id])
    db.x("delete from flows where batch_id=? and case_id=?", [batch_id, case_id])
    db.x("delete from batches where id=? and case_id=?", [batch_id, case_id])
    _name_first_remaining(case_id)
    return None if defer_projection else (changed_sources, removed, touched, changed, batch_id, ties)


def _name_first_remaining(case_id):
    """A payment whose first record was withdrawn is the first record of the earliest file that still states it: that row
    repeats nothing any more, and no file without it would say so. Money, owner and evidence stay as they are. A row that
    joined a payment written otherwise keeps saying so: its file is judged again."""
    db.x("""create or replace temp table first_remaining as
        select s.flow_id,min((s.source_id,s.source_row)) place from flow_sources s
        join flows f on f.case_id=s.case_id and f.id=s.flow_id
        join import_source_operations o on o.case_id=s.case_id and o.source_id=s.source_id and o.active and o.batch_id=f.batch_id
        where s.case_id=? and s.disposition='duplicate' and not exists (
            select 1 from flow_sources n where n.case_id=s.case_id and n.flow_id=s.flow_id and n.disposition='imported')
          and not exists (select 1 from import_records r where r.case_id=s.case_id and r.source_id=s.source_id
            and r.record_no=s.source_row and contains(r.details_json,'duplicate_support'))
        group by s.flow_id""", [case_id])
    db.x("""update flow_sources s set disposition='imported' from first_remaining n
            where s.case_id=? and s.flow_id=n.flow_id and (s.source_id,s.source_row)=n.place""", [case_id])
    db.x("""update import_records r set disposition='imported' from first_remaining n
            where r.case_id=? and (r.source_id,r.record_no)=n.place and r.disposition='duplicate'""", [case_id])
    db.x("drop table first_remaining")


def get_source_file(case_id, source_id):
    # Within a read snapshot (intake) the snapshot is the read: taking the writers' lock there waits
    # for a writer that itself waits for the snapshot to end.
    with db.read_lock():
        session = _source_session(case_id, source_id)
        return _source(session, snapshot=True), session["filename"]


def _require_intake_profile(profile, allow_trial):
    if not allow_trial and profile not in table_import.STANDALONE_MATERIAL_PROFILES:
        raise ServiceError(404, "model_trial_disabled", "此操作仅在桌面隔离试用中可用")


def _restored_intake(case_id, source_id, *, allow_trial=True):
    cid, source = _journal_source(case_id, source_id, include_pdf=True)
    _require_intake_profile(source["parser_version"], allow_trial)
    if source["origin"] != "package":
        raise _missing()
    rows = db.q_raw("""select m.member_path,m.role,m.sha256,m.size_bytes,
        coalesce(json_extract_string(r.details_json,'$.intake_material_role'),
                 json_extract_string(r.details_json,'$.source_role')) source_role,
        try_cast(json_extract_string(r.details_json,'$.pdf_page') as integer) page,
        r.disposition,r.reason_code,count(r.record_no) n
        from import_members m left join import_records r
          on r.case_id=m.case_id and r.source_id=m.source_id and r.member_path=m.member_path
        where m.case_id=? and m.source_id=? group by all order by m.member_path,page,r.reason_code""",
        [cid, source_id])
    leaves = {}
    for row in rows:
        path, page, disposition = row["member_path"], row["page"], row["disposition"]
        item = leaves.setdefault((path, page), {
            "member_path": path, "member_sha256": row["sha256"], "size_bytes": row["size_bytes"],
            "sheet": None, "header_row": None, "last_row": None, "page": page, "source_row": None,
            "row_count": 0, "accepted": 0, "auxiliary": 0, "unresolved": 0, "reason": row["reason_code"],
            "role": row["source_role"] or row["role"],
        })
        item["row_count"] += row["n"]
        item["accepted"] += row["n"] if disposition in ("imported", "duplicate") else 0
        item["auxiliary"] += row["n"] if disposition == "auxiliary" else 0
        if disposition in ("unresolved", "review"):
            item["unresolved"] += row["n"]
            item["reason"] = row["reason_code"]
    stage = "done" if db.q_raw(
        "select 1 from import_source_operations where case_id=? and source_id=? and active", [cid, source_id]
    ) else "withdrawn"
    items = []
    for item in leaves.values():
        if source["parser_version"] == pdf_text_import.PROFILE:
            item["role"] = "transaction"
        elif item["role"] == "table":
            item["role"] = "transaction" if item["accepted"] else "unknown"
        status, _ = _intake_outcome(item, stage, False)
        query = urlencode({"member_path": item["member_path"]})
        items.append({**item, "status": status if stage == "done" else "withdrawn",
                      "next_action": "replace_original", "original_url": None,
                      "records_url": f"/api/v1/cases/{cid}/imports/{source_id}/records?{query}"})
    return {"version": _INTAKE_POLICY, "case_id": str(cid), "source_id": source_id,
            "sha256": source["sha256"], "stage": stage, "source_available": False, "items": items}


def intake(case_id, import_id, *, allow_trial=True):
    """Display current material activity and its original positions."""
    with db.read_snapshot():
        try:
            session = _session(case_id, import_id)
        except ServiceError as error:
            if error.code != "import_not_found":
                raise
            return _restored_intake(case_id, import_id, allow_trial=allow_trial)
        _require_intake_profile(_table_profile(session), allow_trial)
        request = json.loads(session["request_json"] or "{}")
        if request.get(_INTAKE_KEY) != _INTAKE_POLICY:
            raise ServiceError(404, "intake_not_registered", "这次导入没有材料分类记录")
        stage = session["stage"]
        if stage == "done" and not db.q_raw(
            "select 1 from import_source_operations where case_id=? and source_id=? and active",
            [session["case_id"], import_id],
        ):
            stage = "withdrawn"
        available = _source_available(session)
        base = f"/api/v1/cases/{session['case_id']}"
        items = []
        for item in request.get(_INTAKE_ITEMS, ()):
            status, next_action = _intake_outcome(item, stage, available)
            if stage == "withdrawn":
                status = "withdrawn"
            if stage == "error":
                status, next_action = "error", "retry_import"
            if not available:
                next_action = "replace_original"
            member_path = item["member_path"]
            query = urlencode({"member_path": member_path})
            page = item.get("page")
            items.append({**item, "status": status, "next_action": next_action,
                          "original_url": f"{base}/sources/{import_id}/member-file?{query}"
                                          + (f"#page={page}" if page else "") if available else None,
                          "records_url": f"{base}/imports/{import_id}/records?{query}"
                                         + (f"&pdf_page={page}" if page else "") if stage == "done" else None})
        result = {"version": _INTAKE_POLICY, "case_id": str(session["case_id"]), "source_id": import_id,
                  "sha256": session["sha256"], "stage": stage, "source_available": available, "items": items}
        if available and stage == "ready" and session["expires_at"] and session["expires_at"] > _now():
            if layout_review := import_ready_evidence.layout_access(request.get(import_ready_evidence._KEY, {})):
                result["layout_review"] = layout_review
        if available and stage in {"ready", "done"}:
            notes = import_ready_evidence.intake_source_field_notes(session, items)
            if notes:
                result["source_field_notes"] = notes
        return result


def get_source_member_file(case_id, source_id, member_path, *, allow_trial=True):
    """Open only a known material position and verify any archive leaf bytes."""
    with nullcontext() if db.in_read_snapshot() else db.read_snapshot():
        session = _session(case_id, source_id)
        _require_intake_profile(_table_profile(session), allow_trial)
        request = json.loads(session["request_json"] or "{}")
        if request.get(_INTAKE_KEY) != _INTAKE_POLICY:
            raise _missing()
        member = next((item for item in request.get(_INTAKE_ITEMS, ()) if item["member_path"] == member_path), None)
        if member is None:
            raise _missing()
    return _open_registered_member(session, member)


def _open_registered_member(session, member):
    """Open a member whose authority was already checked against its registration."""
    from .. import import_originals

    member_path = member["member_path"]
    original = _source(session, snapshot=True)
    if session["suffix"] not in rar_archive.ARCHIVE_SUFFIXES:
        return original, session["filename"]
    worksheet = (table_import.archive_workbook_path(member_path)
                 if member.get("sheet") and member["size_bytes"] == 0 else None)
    leaf_path = worksheet or member_path
    with closing(original):
        output = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b", dir=db.DATA_DIR)
        try:
            with import_originals._member(original, leaf_path) as leaf:
                size, digest = 0, hashlib.sha256()
                for block in iter(lambda: leaf.read(1024 * 1024), b""):
                    size += len(block)
                    digest.update(block)
                    output.write(block)
                # The digest-checked archive owns the exact workbook bytes. A
                # worksheet's logical digest describes its cells, not that file.
                if not worksheet and (size != member["size_bytes"] or digest.hexdigest() != member["member_sha256"]):
                    raise ValueError("member digest changed")
            output.seek(0)
            return output, Path(leaf_path).name
        except (OSError, ValueError, zipfile.BadZipFile):
            output.close()
            raise ServiceError(409, "source_changed", "材料成员无法按登记摘要回读") from None
        except BaseException:
            output.close()
            raise


def _journal_source(case_id, source_id, *, include_pdf=False):
    cid = _cid(case_id)
    if not isinstance(source_id, str) or not re.fullmatch(r"[0-9a-f]{12,32}", source_id):
        raise _missing()
    row_kinds = ["archive_record", "table_record"]
    if include_pdf:
        row_kinds.extend((pdf_import.ROW_KIND, pdf_text_import.ROW_KIND, pdf_text_observations.ROW_KIND))
    found = db.q_raw("select * from import_sources where case_id=? and source_id=? and row_kind in (select unnest(?::varchar[]))",
                     [cid, source_id, row_kinds])
    if not found:
        raise _missing()
    return cid, found[0]


def _record_items(cid, source_id, *, disposition=None, member_path=None, source_row=None, pdf_page=None, limit=None, offset=0, include_preview=False, record_nos=None):
    from .. import bank_single_postings
    where, params = "r.case_id=? and r.source_id=?", [cid, source_id]
    if disposition is not None:
        where += " and r.disposition=?"
        params.append(disposition)
    if member_path is not None:
        where += " and r.member_path=?"
        params.append(member_path)
    if source_row is not None:
        where += " and r.source_row=?"
        params.append(source_row)
    if pdf_page is not None:
        where += " and json_extract_string(r.details_json,'$.pdf_page')=?"
        params.append(str(pdf_page))
    if record_nos is not None:
        where += ' and r.record_no in (select unnest(?::bigint[]))'
        params.append(record_nos)
        if record_nos:
            where += ' and r.record_no between ?::bigint and ?::bigint'
            params += [min(record_nos), max(record_nos)]
    paging = " limit ? offset ?" if limit is not None else ""
    if limit is not None:
        params += [limit, offset]
    rows = db.q_raw(f"""with _record_page as materialized (
                        select r.* from import_records r where {where} order by r.record_no{paging}
                        ) select r.*,f.flow_id,m.status current_event_state,m.reason current_event_reason,m.pending_group current_pending_group,
                        e.evidence_json current_single_proof from _record_page r left join flow_sources f
                        on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
                        left join event_members m on m.case_id=f.case_id and m.flow_id=f.flow_id
                        left join resolved_events e on e.case_id=m.case_id
                            and e.event_id=case when m.status='confirmed' then m.event_id end
                            and json_extract_string(e.evidence_json,'$.policy')='{bank_single_postings.POLICY}'
                        order by r.record_no""", params)
    # Only this already bounded page is projected. Original record values and
    # frozen receipt counts remain in their existing provenance contracts.
    flow_ids = list({row["flow_id"] for row in rows if row["flow_id"] is not None}) if include_preview else []
    flows = db.q_raw("select * from flows where case_id=? and id in (select unnest(?::bigint[]))",
                     [cid, flow_ids]) if flow_ids and limit is not None else []
    time_precision.show_midnights(cid, flows)
    previews = {row["id"]: preview_flow(row) for row in flows}
    return [{**{k: r[k] for k in ("record_no", "member_path", "source_row", "record_key", "disposition", "reason_code")},
             "details": {**json.loads(r["details_json"]),
                 **({bank_single_postings.PROOF_FIELD: r["current_single_proof"]} if r["current_single_proof"] else {}),
                 **({bank_single_postings.PENDING_FIELD if (r["current_event_reason"] or '').startswith('single_posting_') else "current_bank_posting_pair_pending": r["current_event_reason"]} if r["current_pending_group"] and r["current_event_state"] == "unknown" else {}),
                 **({"current_event_state": r["current_event_state"], "current_event_reason": r["current_event_reason"]} if (r["current_event_reason"] or '').startswith('single_posting_') else {}),
                 **({"current_event_state": "unknown", "current_event_reason": "time_basis_incomparable"} if r["current_event_reason"] == "time_basis_incomparable" else {"current_event_state": "conflict"} if r["current_event_state"] == "conflict" else {})},
             "flow_id": str(r["flow_id"]) if r["flow_id"] is not None else None,
             **({"preview": {**previews[r["flow_id"]], "source_member": r["member_path"],
                              "source_row": r["source_row"], "source_record_no": r["record_no"]}}
                if r["flow_id"] in previews else {})}
            for r in rows]


@analysis_snapshot.beside_writes("import_records")
def list_records(case_id, source_id, page=1, page_size=100, disposition=None, member_path=None, include_preview=False, source_row=None, *, pdf_page=None):
    with db.read_lock():
        cid, _ = _journal_source(case_id, source_id, include_pdf=True)
        condition, params = (" and disposition=?", [disposition]) if disposition is not None else ("", [])
        if member_path is not None:
            condition += " and member_path=?"
            params.append(member_path)
        if source_row is not None:
            condition += " and source_row=?"
            params.append(source_row)
        if pdf_page is not None:
            condition += " and json_extract_string(details_json,'$.pdf_page')=?"
            params.append(str(pdf_page))
        total = db.q_raw(f"select count(*) n from import_records where case_id=? and source_id=?{condition}",
                         [cid, source_id, *params])[0]["n"]
        stored = db.q_raw("select readings_json from import_sources where case_id=? and source_id=?", [cid, source_id])
        readings = json.loads(stored[0]["readings_json"]) if stored and stored[0]["readings_json"] else {}
        return {"case_id": str(cid), "source_id": source_id, "total": total, "page": page, "page_size": page_size,
                "readings": readings,
                "items": _record_items(cid, source_id, disposition=disposition, member_path=member_path, source_row=source_row, pdf_page=pdf_page, include_preview=include_preview,
                                       limit=page_size, offset=(page - 1) * page_size)}


def review_records(case_id, source_id, member_path, view='all', page=1, page_size=50, issue_index=None):
    """Page/filter frozen source rows; original bytes are a separate read-only view."""
    from .. import import_originals
    from . import import_layout_trial

    groups = {'all': None, 'review': ('review', 'unresolved'), 'accepted': ('imported', 'duplicate')}
    with db._lock:
        cid, source = _journal_source(case_id, source_id, include_pdf=True)
        members = db.q_raw('select * from import_members where case_id=? and source_id=? and member_path=?', [cid, source_id, member_path])
        if not members:
            raise _missing()
        scope, params = 'case_id=? and source_id=? and member_path=?', [cid, source_id, member_path]
        pdf_observation_member = False
        if members[0]['role'] == 'attachment':
            pdf_observation_member = Path(member_path).suffix.lower() == ".pdf" and bool(db.q_raw(
                f"select 1 from import_records where {scope} and reason_code in (select unnest(?::varchar[])) limit 1",
                [*params, list(pdf_text_observations.DISPOSITIONS)]))
            if not pdf_observation_member:
                raise ServiceError(422, 'source_rows_unavailable', '附件原件已保留，内部数据行尚不能读取')
        raw_counts = {row['disposition']: row['n'] for row in db.q_raw(
            f'select disposition,count(*) n from import_records where {scope} group by disposition', params)}
        counts = {name: sum(raw_counts.values()) if group is None else sum(raw_counts.get(key, 0) for key in group) for name, group in groups.items()}
        group = groups[view]
        where = scope + (' and disposition in (select unnest(?::varchar[]))' if group is not None else '')
        filtered = [*params, list(group)] if group is not None else params
        issue = None
        if issue_index is not None and counts['review'] and view != 'accepted':
            index = min(issue_index, counts['review'])
            rows = db.q_raw(f"select record_no,source_row,reason_code from import_records where {scope} and disposition in ('review','unresolved') order by record_no limit 1 offset ?", [*params, index - 1])
            issue = {'index': index, **rows[0]}
            rank = db.q_raw(f'select count(*) n from import_records where {where} and record_no<=?', [*filtered, issue['record_no']])[0]['n']
            page = (rank - 1) // page_size + 1
        page = min(page, max(1, (counts[view] + page_size - 1) // page_size))
        numbers = [row['record_no'] for row in db.q_raw(f'select record_no from import_records where {where} order by record_no limit ? offset ?', [*filtered, page_size, (page - 1) * page_size])]
        items = _record_items(cid, source_id, record_nos=numbers, limit=page_size, include_preview=True)
        for item in items:
            item['original'] = (pdf_text_observations.original_cells(item['details'])
                                if item['reason_code'] in pdf_text_observations.DISPOSITIONS else None)
            if source['parser_version'] == table_import.PREVIOUS_CSV_SOURCE_COLUMN_PROFILE:
                for key in (*table_import.FIELD_EVIDENCE_DETAILS, source_column_use.DETAIL):
                    item['details'].pop(key, None)
                if item['disposition'] == 'unresolved':
                    item['details']['reason'] = '旧版来源用途的表区待核，原格按物理位置保留。'
        if source["parser_version"] in _PDF_PROFILES or pdf_observation_member:
            try:
                stream, _ = (get_source_member_file(cid, source_id, member_path) if pdf_observation_member
                             else get_source_file(cid, source_id))
                stream.close()
                original_error = None
            except ServiceError as error:
                if error.status not in (404, 409):
                    raise
                original_error = "PDF 原件不可用"
            return {"case_id": str(cid), "source_id": source_id, "member_path": member_path, "view": view,
                    "counts": counts, "items": items, "total": counts[view], "page": page, "page_size": page_size,
                    "issue": issue, "original_error": original_error}
        sessions = db.q_raw('select * from import_sessions where case_id=? and import_id=?', [cid, source_id])
        session = sessions[0] if sessions else None
        receipt = json.loads(session['result_json'] or '{}') if session else {}
        if session and session['stage'] == 'done' and session['source_state'] == 'retained':
            booked = {str(row['id']): row['way'] for row in db.q_raw('''select id,case when self_account=payer_account then 'out'
                when self_account=payee_account then 'in' end way from flows
                where case_id=? and id in (select unnest(?::bigint[])) and payer_account is distinct from payee_account''',
                [cid, [int(item['flow_id']) for item in items if item['flow_id'] is not None]])}
            from . import import_answers, import_row_direction_answer
            alike = {}
            if any(owed_tables.asks_of_an_account(item['details'].get(table_import.table_amount_sign.QUESTION))
                   or item['details'].get(table_import.table_amount_sign.ANSWER) for item in items):
                alike = import_row_direction_answer.accounts_alike(cid, source_id, {member_path}, json.loads(session['request_json'] or '{}'))
            for item in items:
                if (choice := table_import.table_amount_sign.choice(item['disposition'], item['details'], booked.get(item['flow_id']))) is not None:
                    accounts = len(alike.get((member_path, item['source_row']), ()))
                    item['row_direction'] = {**choice, **({'accounts': accounts} if accounts else {})}
                if (whose := import_answers.account_choice(item['details'])) is not None:
                    item['table_account'] = whose
                if (counted := import_answers.status_choice(item['details'], item['disposition'])) is not None:
                    item['row_status'] = counted
        summary = receipt.get('table_summary') or {}
        documents = [document for document in summary.get('documents', []) if document['member_path'] == member_path]
        document = documents[0] if documents else {'header_row': 1} if source['parser_version'] in feedback_import.SUPPORTED_PROFILES else {}
        request = json.loads(session["request_json"] or "{}") if session else {}
        # Use the same raw-cell reader as the ready layout window for retained
        # small, unclassified trial tables. Its short rows stay unpadded.
        unclassified_trial_csv = (
            session is not None and session["suffix"] == ".csv" and member_path == "table.csv"
            and source["parser_version"] == table_import.VOUCHER_REFERENCE_PROFILE
            and request.get(_INTAKE_KEY) == _INTAKE_POLICY and document.get("header_rows") == []
            and set(summary.get("reason_counts", ())) == {"unknown_table"}
            and 1 <= document.get("source_rows", 0) <= import_layout_trial._MAX_SOURCE_ROWS
            and session["size_bytes"] <= import_layout_trial._MAX_FILE_BYTES
        )
        evidence = [entry for entry in summary.get('mapping_evidence', []) if entry.get('member_path') == member_path]
        review_profile = source["parser_version"]
        if (review_profile == table_import.AMBIGUOUS_CSV_SOURCE_PROFILE
                and members[0]["role"] == "auxiliary" and document.get("role") == "account" and evidence
                and all(entry.get("basis") == "closed_account_feedback_columns" for entry in evidence)):
            # Bind old account receipts by their recorded contract, not by
            # the colliding number. The persisted row decisions stay frozen.
            review_profile = table_import.STANDALONE_ACCOUNT_FEEDBACK_PROFILE
        book_column, active_book_batch = None, None
        if (session and session["surface"] == "v1" and session["stage"] == "done"
                and source["origin"] == "upload" and member_path == "table.csv"
                and session["suffix"] in {".csv", ".tsv", ".txt"}
                and source["parser_version"] in {table_import.VOUCHER_REFERENCE_PROFILE, table_import.TYPED_ENDPOINT_PROFILE}
                and len(summary.get("members", ())) == len(summary.get("documents", ())) == 1
                and source["sha256"] == members[0]["sha256"] == session["sha256"]
                and members[0]["role"] == "table" and document.get("header_rows") == [1]
                and session["size_bytes"] <= import_layout_trial._MAX_FILE_BYTES
                and 2 < document["source_rows"] <= import_layout_trial._MAX_SOURCE_ROWS
                and table_import.table_source_roles.explicit_ledger_projection(document["columns"])):
            direction = [entry for entry in evidence if entry["field"] == "direction"]
            if len(direction) == 1 and str(direction[0]["header_row"]) == "1":
                book_column = int(direction[0]["column_index"])
                active_book_batch = _registered_original(cid, source_id)["active_batch_id"]
        feedback_transaction = (source['parser_version'] in feedback_import.SUPPORTED_PROFILES
                                and members[0]['role'] == 'transaction')
        # Only a receipt that predates per-region evidence falls back to the
        # source mapping, and only for its transaction table: an auxiliary
        # member or another region never borrows a transaction role by name.
        if (not evidence and not summary.get('documents') and not summary.get('mapping_evidence')
                and (feedback_transaction or members[0]['role'] == 'table')):
            evidence = [{'field': field, 'column': column} for field, column in json.loads(source['mapping_json']).items()]
        if feedback_transaction:
            # The closed feedback schema reads this status independently of its
            # fixed financial MAPPING. This is display evidence, not a remap.
            evidence.append({'field': 'status', 'column': '交易是否成功'})
        # Verify/snapshot inside the owning scope; decoding holds no DB lock.
        original_error, original = None, None
        try:
            if numbers:
                original, _filename = get_source_file(cid, source_id)
        except ServiceError as error:
            if error.status not in (404, 409):
                raise
            original_error = '原件不可用，无法显示原始单元格'
    if original is not None:
        current_book_rows = None
        numbered_account_report = review_profile in table_import.reported_account_material.LISTING_RECEIPT_PROFILES
        recorded_positions = ({(int(entry["column_index"]), entry["field"]) for entry in evidence}
                              if numbered_account_report else set())
        physical_scope = ((1, len(document["columns"]))
                          if source['parser_version'] == table_import.BANK_FEEDBACK39_WORKBOOK_PROFILE
                          and document.get("header_rows") == [1]
                          and table_import.is_bank_feedback39(document.get("columns", ())) else None)
        cells = {}
        try:
            with original:
                cells = import_originals.read_cells(original, session['suffix'], members[0], document, evidence,
                                                    {item['source_row'] for item in items}, review_profile,
                                                    for_layout=unclassified_trial_csv, physical_presence=True,
                                                    shown_dates=True)
                if active_book_batch is not None:
                    original.seek(0)
                    with import_originals.csv_original_records(original, members[0]["encoding"], document,
                                                               source["parser_version"]) as records:
                        current_book_rows = list(islice(records, document["source_rows"] + 1))
            for item in items:
                row_cells = cells[item['source_row']]
                if (source['parser_version'] in {table_import.CSV_DIRECT_ORIGINAL_PROFILE, table_import.BANK_FEEDBACK39_WORKBOOK_PROFILE}
                        and item['reason_code'] == 'missing_identity'):
                    for entry in json.loads(item['details'].get('source_field_evidence', '[]')):
                        if entry.get('role') in {table_import.QUERY_ONLY_ACCOUNT_ROLE, table_import.QUERY_ONLY_IDENTIFIER_ROLE}:
                            if 1 <= entry['column_index'] <= len(row_cells):
                                cell = row_cells[entry['column_index'] - 1]
                                cell['fields'] = [field for field in cell['fields'] if field != entry['field']]
                if (source['parser_version'] == table_import.reported_account_material.PROFILE
                        and 'source_account_column' not in item['details']):
                    for cell in row_cells:
                        cell['fields'] = [field for field in cell['fields']
                                          if field != table_import.reported_account_material.ACCOUNT]
                if review_profile == table_import.STANDALONE_ACCOUNT_FEEDBACK_PROFILE:
                    table_archive.bind_account_feedback_original(
                        row_cells, item['details'].get('source_field_evidence', '[]'))
                if review_profile == table_import.CSV_PAIRED_MARKER_HEADER_PROFILE:
                    from .. import reported_headers

                    claims = reported_headers.paired_marker_evidence(item['details'].get('source_field_evidence', '[]'))
                    if claims is None or any(index > len(row_cells) for index in claims):
                        raise ValueError("两种原报标志与原行不符")
                    for cell in row_cells:
                        if claim := claims.get(cell["column"]):
                            if (claim["role"] not in cell["fields"] or claim["column"] != cell["header"]
                                    or claim["raw"] != cell["value"]):
                                raise ValueError("已登记的标志原格与原件不符")
                        else:
                            cell["fields"] = []
                if numbered_account_report:
                    fields = table_import.reported_account_material.listing_evidence(
                        item['details'].get('source_field_evidence', '[]'))
                    if fields is None or any(index > len(row_cells) for index in fields):
                        raise ValueError("原报账号用途位置与原行不符")
                    for cell in row_cells:
                        column = cell["column"]
                        cell["fields"] = []
                        if field := fields.get(column):
                            if ((column, field["role"]) not in recorded_positions or cell["value"] != field["raw"]
                                    or table_import._columns([field["column"]], review_profile)[0]
                                    != document["columns"][column - 1]):
                                raise ValueError("已登记用途与原格不符")
                            cell.update(header=field["column"], header_row=1, fields=[field["role"]])
                if text := item['details'].get(source_column_use.TEXT_DETAIL):
                    adopted = list(source_column_use.text_evidence(text, item['source_row'], row_cells,
                                                                  physical_scope=physical_scope))
                    positions = {(entry["role"], entry["column_index"]) for entry in adopted}
                    fields = json.loads(item['details'].get('source_field_evidence') or '[]')
                    fields = [entry for entry in fields if (entry.get("role"), entry.get("column_index")) not in positions]
                    fields.extend(adopted)
                    item['details']['source_field_evidence'] = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
                if source['parser_version'] in table_import.CSV_COLUMN_USE_PROFILES and (
                        use := source_column_use.read_detail(item['details'].get(source_column_use.DETAIL),
                                                            table_import.MAX_COLUMNS)):
                    first, last = use['region']
                    if use['region'] != document.get(source_column_use.SCOPE) or not first < item['source_row'] <= last:
                        raise ValueError('原行超出已核来源用途表区')
                    if (selection := use['selected']) is not None:
                        selected = row_cells[selection - 1]
                        if not selected['value'].strip() or len(row_cells) != len(document.get('physical_headers', ())):
                            raise ValueError('原格与登记的来源用途不一致')
                        selected['fields'] = [source_column_use.PLACE]
                if source['parser_version'] in table_import.CSV_DIRECTION_ROWS_PROFILES and (
                        direction := item['details'].get(retained_directions.DETAIL)):
                    claim = retained_directions.read_detail(
                        direction, scoped=source['parser_version'] != table_import.PREVIOUS_CSV_DIRECTION_ROWS_PROFILE)
                    first, last = document[retained_directions.SCOPE]
                    heading = claim['header_column']
                    columns = claim['possible_columns']
                    book = claim.get('book_scope') or {}
                    if (first != 1 or not first < item['source_row'] <= last
                            or heading != document.get(source_column_use.DIRECTION_COLUMN)
                            or any(column > len(row_cells) for column in (*columns, *book.get('columns', ())))
                            or claim['owner_column'] is not None and claim['owner_column'] > len(row_cells)):
                        raise ValueError('方向用途超出当前已登记原位')
                    if len(columns) == 1 and not claim['possible_missing']:
                        cell = row_cells[columns[0] - 1]
                        original_heading = document['physical_headers'][heading - 1]
                        if field_evidence := item['details'].get('source_field_evidence'):
                            recorded = [field for field in json.loads(field_evidence) if field.get('role') == 'direction']
                            if (len(recorded) != 1 or recorded[0].get('raw') != cell['value']
                                    or recorded[0].get('column_index') != columns[0]
                                    or recorded[0].get('column') != original_heading):
                                raise ValueError('方向用途与已登记原格不一致')
                        cell.update(header=original_heading, header_row=first, fields=['direction'])
                item['original'] = row_cells
        except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error, zipfile.BadZipFile, import_originals.ET.ParseError):
            original_error = '原始单元格暂无法读取，请另存原件查看'
        # Every check above compared the stored scalars, also where two records
        # share a row. What goes out shows a workbook date cell as the import read it.
        for row_cells in cells.values():
            for cell in row_cells:
                if (shown := cell.pop('shown', None)) is not None:
                    cell.update(value=shown, kind='date')
        if not original_error and current_book_rows and len(current_book_rows) == document["source_rows"]:
            notes = retained_directions.review_book_rows(current_book_rows, book_column, items)
            if notes:
                # This projected source fact is available only for the
                # operation that still supports the verified original.
                with db._lock:
                    active = _registered_original(cid, source_id)
                    if active["active_batch_id"] == active_book_batch and active["source_state"] == "retained":
                        for item in items:
                            if note := notes.get(item["source_row"]):
                                item["details"][retained_directions.BOOK_REVIEW] = note[retained_directions.DETAIL]
                                item["details"]["reason"] += " " + note["reason"]
    return {'case_id': str(cid), 'source_id': source_id, 'member_path': member_path, 'view': view,
            'counts': counts, 'items': items, 'total': counts[view], 'page': page, 'page_size': page_size,
            'issue': issue, 'original_error': original_error}


def _written_record(record):
    """One row of the report for a reader: the times the program read, also those inside the evidence kept as JSON
    text, by transaction_time.written. What the original's own cells write stays as they write it."""
    def written(text):
        if not isinstance(text, str) or not text.startswith("{") or "00:00" not in text:
            return text
        try:
            value = json.loads(text)
        except ValueError:
            return text  # a cell's own text
        shown = transaction_time.written_times(value)
        return text if shown == value else _json(shown)
    record = transaction_time.written_times(record)
    return {**record, "details": {key: written(value) for key, value in record["details"].items()}}


def get_disposition_report(case_id, source_id):
    """Snapshot the complete journal before download; no pagination truncation."""
    stream = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b", dir=db.DATA_DIR)
    try:
        with db._lock:
            cid, source = _journal_source(case_id, source_id, include_pdf=True)
            members = db.q_raw("""select member_path,role,sha256,size_bytes,encoding,row_count from import_members
                                    where case_id=? and source_id=? order by member_path""", [cid, source_id])
            metadata = {"case_id": str(cid), "source_id": source_id, "filename": source["filename"],
                        "sha256": source["sha256"], "profile": source["parser_version"],
                        "source_available": source_is_available(cid, source_id), "source_files": "not_included",
                        "members": members}
            stream.write((_json(metadata)[:-1] + ',"items":[').encode("utf-8"))
            offset, first = 0, True
            while items := _record_items(cid, source_id, limit=1000, offset=offset):
                for record in items:
                    if not first:
                        stream.write(b",")
                    stream.write(_json(_written_record(record)).encode("utf-8"))
                    first = False
                offset += len(items)
            stream.write(b"]}")
        stream.seek(0)
        return stream, f"import-{source_id}-report.json"
    except BaseException:
        stream.close()
        raise


def _source_references(source_id):
    from . import trial_delayed_pair

    profiles = sorted({*feedback_import.SUPPORTED_PROFILES, *table_import.SUPPORTED_PROFILES,
                       *table_archive.SUPPORTED_PROFILES})
    placeholders = ",".join("?" for _ in profiles)
    return db.q_raw(f"""select (select count(*) from flow_sources where source_id=?) +
                         (select count(*) from import_records r join import_sources s
                          on s.case_id=r.case_id and s.source_id=r.source_id where r.source_id=?
                          and (r.disposition not in ('non_transaction','auxiliary','removed')
                               or s.parser_version not in ({placeholders})
                               or (json_extract_string(r.details_json,'$.intake_material_role') in (?,?,?,?)
                                   and exists (select 1 from import_source_operations o
                                       where o.case_id=r.case_id and o.source_id=r.source_id and o.active)))) n""",
                    [source_id, source_id, *profiles, *trial_delayed_pair.DELAYED_ROLES,
                     trial_delayed_pair.SAME_INSTANT_ROLE, "ledger_registration"])[0]["n"]


def list_sessions(case_id, limit=100, import_id=None):
    _report_committed(wait=False)
    return _list_sessions(case_id, limit, import_id)


@analysis_snapshot.beside_writes("import_sessions", whole_case=False)
def _list_sessions(case_id, limit, import_id):
    from .decisions.import_queue import COMMITTED_REVISION

    cid = _cid(case_id)
    limit = max(1, min(int(limit), 200))
    if import_id is None:
        rows = db.q_raw(f"""select * from import_sessions where case_id=? and {_NOT_PROBE}
                            order by created_at desc,import_id desc limit ?""", [cid, limit])
    else:
        rows = db.q_raw(f"select * from import_sessions where case_id=? and import_id=? and {_NOT_PROBE}", [cid, import_id])
    withdrawn = {row["source_id"] for row in db.q_raw(
        "select source_id from import_source_operations where case_id=? and not active", [cid])}
    items = []
    for row in rows:
        request = json.loads(row["request_json"] or "{}")
        if request.get(UPGRADE_REREAD_KEY) and row["stage"] != "done":
            continue  # its case-level re-read status shows the progress
        available = _source_available(row)
        saved = {k: v for k, v in request.items() if not k.startswith("_")} if "mode" in request else None
        replacing = request.get(REREAD_REPLACES_KEY) if row["stage"] in ("ready", "error") else None
        if row["stage"] == "ready" and row["surface"] == "v1":
            revision = (request.get(import_ready_evidence._KEY) or {}).get("revision")
            if revision:
                # The preview row, not an earlier submit attempt, owns the current mapping.
                saved = {**(saved or {}), "mode": row["mode"], "mapping": json.loads(row["mapping_json"]),
                         "ready_revision": revision}
        if saved and row["stage"] == "done" and row["surface"] == "v1" and request.get(COMMITTED_REVISION):
            # Reopen late column suggestions for the exact revision this session imported.
            saved["ready_revision"] = request[COMMITTED_REVISION]
        items.append({"case_id": str(cid), "import_id": row["import_id"], "surface": row["surface"],
                      "filename": row["filename"], "mode": row["mode"], "mapping": json.loads(row["mapping_json"]),
                      "stage": row["stage"], "source_state": row["source_state"],
                      "created_at": row["created_at"].isoformat(timespec="seconds") + "Z",
                      "expires_at": row["expires_at"].isoformat(timespec="seconds") + "Z" if row["expires_at"] else None,
                      "error_code": row["error_code"], "attempt": row["attempt"],
                      "source_available": available, "recoverable": row["stage"] == "error" and available,
                      "resumed_after_restart": _resumed(row), "resumed_notice": _resumed_notice(row),
                      "upgrade_reread": bool(request.get(UPGRADE_REREAD_KEY)),
                      "upgrade_reverted": bool(request.get(UPGRADE_REVERTED_KEY)),
                      **({"replaces_source_id": replacing} if replacing else {}),
                      **({"withdrawn": True} if row["stage"] == "done" and row["import_id"] in withdrawn else {}),
                      "request": saved,
                      "result": json.loads(row["result_json"]) if row["result_json"] and row["stage"] == "done" else None})
    return {"case_id": str(cid), "items": items}


def _resuming(import_id, request, same_code):
    """Marked once: a redo stopped again is never redone. A request frozen by other code counts its attempt when it
    is committed again."""
    db.x("""update import_sessions set request_json=?,stage='parsing',done=0,total=0,result_json=null,
              error_code=null,attempt=attempt+?,owner_token=?,updated_at=? where import_id=?""",
         [_json({**request, _RESUMED_AFTER_RESTART: True}), int(same_code), OWNER_TOKEN, _now(), import_id])


def recover_interrupted():
    """Call once during startup, after the single database owner is established.

    An interrupted commit committed nothing: its data, receipt and provenance
    share one transaction, which the stop rolled back. When its frozen request,
    its retained original and its case remain, it is redone once (maintainer
    decision P6), one at a time in commit order so duplicates are attributed as
    they would have been. A request frozen by other code is not run as is: the
    original is previewed again and committed only when that preview needs no
    confirmation and maps the same. A redo interrupted again waits for the user.
    A committed receipt only has its completion reported.
    """
    import_preview_cache.discard()
    from app.import_staging import remove_left_scratch
    remove_left_scratch()
    queue = []
    with db.transaction():
        now = _now()
        # A redo's preview a stop left behind is no upload of the user's.
        for probe in db.q_raw(f"select import_id from import_sessions where not ({_NOT_PROBE})"):
            _retire_probe(probe["import_id"])
        # The receipt and its facts committed together; only the completion
        # report was lost. Never replay writes.
        db.x("""update import_sessions set stage='done',updated_at=? where stage='importing' and result_json is not null
                and (owner_token is null or owner_token<>?)""", [now, OWNER_TOKEN])
        interrupted = db.q_raw("""select s.*,exists(select 1 from cases c where c.id=s.case_id) case_exists
                                  from import_sessions s where s.stage in ('parsing','importing')
                                  and (s.owner_token is null or s.owner_token<>?)""", [OWNER_TOKEN])
        unavailable = 0
        for row in interrupted:
            request = json.loads(row["request_json"] or "{}")
            if ("mode" not in request or request.get(_RESUMED_AFTER_RESTART) or request.get(UPGRADE_REREAD_KEY)
                    or not row["case_exists"]):
                continue
            if issue := _source_availability_issue(row):
                if code := _replacement_read_error(request, issue):
                    _leave_interrupted(row["import_id"], code)
                    unavailable += 1
                continue
            same_code = request.get(_CODE_IDENTITY_KEY) == code_identity()
            if waited := case_derivation.waits(row["case_id"]):
                # Not tried before the case is derived: marked then (``_resuming``), so that a stop until then leaves
                # it to the next start.
                db.x("update import_sessions set stage='parsing',done=0,total=0,owner_token=? where import_id=?",
                     [OWNER_TOKEN, row["import_id"]])
            else:
                _resuming(row["import_id"], request, same_code)
            queue.append((request.get(_COMMITTED_AT_KEY) or row["updated_at"].isoformat(), row["import_id"],
                          same_code, row["case_id"], row["surface"], request, waited))
        rows = db.q_raw("""update import_sessions set stage='error',done=0,result_json=null,error_code='import_interrupted',
                           updated_at=?,expires_at=? where stage in ('parsing','importing')
                           and (owner_token is null or owner_token<>?) returning import_id""",
                        [now, now + dt.timedelta(days=30), OWNER_TOKEN])
    _keep_uploads()
    recover_staged_uploads()  # originals a stop left before their session existed
    purge_deleted_case_uploads()  # also the copies of retired probes, before any new preview
    queued = {item[1] for item in queue}
    for row in interrupted:
        diagnostics.record("import_resumed" if row["import_id"] in queued else "import_interrupted",
                           import_id=row["import_id"], stage=row["stage"])
    queue.sort(key=lambda item: (item[6], item[0], item[1]))  # nothing waits for the derivation of another case
    if queue:
        global _resume_worker
        try:
            _resume_worker = threading.Thread(target=_redo_interrupted, args=(queue,), daemon=True, name="import-resume")
            _resume_worker.start()
        except Exception:
            _resume_worker = None
            for _, import_id, *_ in queue:
                _leave_interrupted(import_id)
    return {"recovered": len(rows) + unavailable, "resumed": len(queue)}


_resume_worker = None


def wait_resumed(timeout=None):
    """Until the imports redone at start have finished (the upgrade re-read runs after them)."""
    worker = _resume_worker
    # Only a real thread is waited for: anything else (a stand-in left by a
    # caller) has nothing to wait for and must not stop the caller.
    if isinstance(worker, threading.Thread) and worker.ident is not None:
        worker.join(timeout)


def _leave_interrupted(import_id, code="import_interrupted"):
    with db.transaction():
        now = _now()
        db.x("""update import_sessions set stage='error',error_code=?,done=0,result_json=null,
                  updated_at=?,expires_at=? where import_id=? and result_json is null and stage<>'done'""",
             [code, now, now + dt.timedelta(days=30), import_id])
    return False


class _NotRedone(Exception):
    pass


def _stage_upload(import_id, suffix):
    with db.transaction():
        db.x("insert into import_upload_staging(import_id,suffix,run_id,created_at) values (?,?,?,?)",
             [import_id, suffix, OWNER_TOKEN, _now()])


def _unstage_upload(import_id):
    """After a failed upload removed its copy; a later start deletes it otherwise."""
    try:
        with db.transaction():
            db.x("delete from import_upload_staging where import_id=?", [import_id])
    except Exception:
        pass  # the registration stays for the next start


def _keep_uploads():
    """Every retained upload is read-only again: one from before the mark, or one whose other name was deleted."""
    try:
        for entry in os.scandir(_directory()):
            if re.fullmatch(r"[0-9a-f]{32}\.\w+", entry.name) and entry.is_file(follow_symlinks=False):
                if entry.stat(follow_symlinks=False).st_mode & stat.S_IWUSR:
                    originals.keep(entry.path)
    except (OSError, ServiceError):
        pass  # The mark is a help; no start fails on it.


def recover_staged_uploads():
    """Queue for deletion the originals an earlier run was writing when it stopped.

    Only rows of another run and without a session qualify: an upload of this
    run may still be writing. The copy, possibly partial, is hashed as it is and
    queued in import_file_gc, so purge_deleted_case_uploads deletes it with its
    usual checks (no session, no source reference, same bytes and inode). A
    missing copy only drops its registration; a non-regular path is left alone.
    """
    for row in db.q_raw("select * from import_upload_staging where run_id<>?", [OWNER_TOKEN]):
        import_id, suffix = row["import_id"], row["suffix"]
        if db.q_raw("select 1 from import_sessions where import_id=?", [import_id]):
            with db.transaction():
                db.x("delete from import_upload_staging where import_id=? and run_id<>?", [import_id, OWNER_TOKEN])
            continue
        try:
            # A row this version cannot name (a suffix of a later version, a
            # foreign ID) stays registered: startup never fails on it.
            path = _path(import_id, suffix)
            metadata = path.lstat()
        except FileNotFoundError:
            metadata = None
        except (OSError, ServiceError):
            continue
        if metadata is not None and not stat.S_ISREG(metadata.st_mode):
            continue
        digest = None
        if metadata is not None:
            try:
                descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(descriptor, "rb") as stream:
                    hasher = hashlib.sha256()
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        hasher.update(block)
                digest = hasher.hexdigest()
            except OSError:
                continue
        with db.transaction():
            if digest is not None:
                db.x("insert or ignore into import_file_gc(import_id,suffix,sha256,delete_after) values (?,?,?,?)",
                     [import_id, suffix, digest, _now()])
            db.x("delete from import_upload_staging where import_id=? and run_id<>?", [import_id, OWNER_TOKEN])


# The name a folder preview gives the original it registers.
_DIRECTORY_ORIGINAL = table_archive.DIRECTORY_ORIGINAL
# The interrupted import a redo's own preview of the retained original belongs to.
_REDO_PROBE_OF = "_redo_probe_of"
# Transaction-local revocation target, never a submitted column revision.
_REDO_REVOCATION = "_redo_revocation"
_NOT_PROBE = "(request_json is null or json_extract_string(request_json,'$._redo_probe_of') is null)"
_REDO_BUSY = "正在自动完成上次中断的导入，请稍后再预览"
_redo_previewing = threading.Event()


# While an upgrade re-read holds the preview slot: the message a preview is refused with, and the
# event that asks the re-read to give the slot up (None: it reads its case to the end). One value,
# replaced whole: a preview reads it without the slot.
_redo_holder = [(None, None)]
# How long a preview waits for the slot to be given up before it is refused.
GIVE_WAY_LIMIT = 15.0


@contextlib.contextmanager
def _redo_preview(busy=None, gives_way=None):
    """The single preview slot, held by a redo of an interrupted import (F45) or an upgrade re-read.

    A preview waits its turn behind a redo (F43, ``REDO_WAIT_MESSAGE``). An
    upgrade re-read passes ``busy``: while it holds the slot, a preview
    arriving or waiting is refused with that message (409 preview_busy), never
    queued behind it (P5): at once, or after ``GIVE_WAY_LIMIT`` when the event
    ``gives_way``, set by the preview, did not end the re-read's own reading.
    """
    with _preview_lock:
        _redo_holder[0] = busy, gives_way
        _redo_previewing.set()
        try:
            yield
        finally:
            _redo_previewing.clear()
            _redo_holder[0] = None, None


@contextlib.contextmanager
def _naming_redo_preview():
    """A preview refused because a redo holds the slot says so."""
    try:
        yield
    except ServiceError as error:
        if error.code == "preview_busy" and _redo_previewing.is_set():
            raise ServiceError(409, "preview_busy", _redo_holder[0][0] or _REDO_BUSY) from None
        raise


def share_original(old, new_id):
    """A new session over the same retained bytes (an upgrade re-read) links them instead of copying.

    Only when both registrations state the same digest and size; a file system
    without hard links keeps the copy. Deleting either path leaves the other.
    """
    rows = db.q_raw("select suffix,sha256,size_bytes from import_sessions where import_id=?", [new_id])
    if not rows or (rows[0]["sha256"], rows[0]["size_bytes"]) != (old["sha256"], old["size_bytes"]):
        return False
    source, target = _path(old["import_id"], old["suffix"]), _path(new_id, rows[0]["suffix"])
    try:
        if source.is_symlink() or not source.is_file() or os.path.samefile(source, target):
            return False
        linked = target.with_name(target.name + ".link")
        os.link(source, linked)
        originals.release(target)
        os.replace(linked, target)
        return True
    except OSError:
        return False


@contextlib.contextmanager
def original_again(old):
    """The id of a new session over the bytes ``old`` retains, linked, else copied; without the session nothing stays."""
    new_id = uuid.uuid4().hex
    source, target = _path(old["import_id"], old["suffix"]), _path(new_id, old["suffix"])
    _stage_upload(new_id, old["suffix"])
    try:
        if source.is_symlink() or not source.is_file():
            raise ServiceError(409, "source_missing", _errors["source_missing"])
        try:
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)
            originals.keep(target)
        yield new_id
    except BaseException:
        # A link shares its mark with the original it was made of.
        originals.release(target)
        target.unlink(missing_ok=True)
        if not source.is_symlink():
            originals.keep(source)
        _unstage_upload(new_id)
        raise


def _retire_probe(import_id):
    """Inside a transaction: drop a redo's preview session, queueing its copy of the original
    for deletion by registration (purge_deleted_case_uploads). True when this call removed it."""
    import_preview_cache.discard(import_id)
    rows = db.q_raw(f"""select suffix,sha256 from import_sessions where import_id=? and result_json is null
                        and not ({_NOT_PROBE})""", [import_id])
    if not rows:
        return False
    db.x("insert or ignore into import_file_gc(import_id,suffix,sha256,delete_after) values (?,?,?,?)",
         [import_id, rows[0]["suffix"], rows[0]["sha256"], _now()])
    db.x("delete from import_sessions where import_id=?", [import_id])
    return True


def _fresh_upload_reproduces(session, frozen):
    """Whether a plain upload of the retained original is how this import was previewed.

    Trial, PDF, folder and book-scoped previews take other inputs; after an
    update they wait for the user. So does one batch of a larger upload: its
    reading depends on the whole upload (its currency notes), which a plain
    upload of the batch alone cannot reproduce.
    """
    # Proved under the reading it was frozen with: never replayed by a newer program.
    return (plain_upload_shape(session, frozen) and not import_column_decision.needs_proof(frozen)
            # What the user said a flag means or a column holds is no part of a plain upload.
            and not import_column_decision.said(frozen))


def plain_upload_shape(session, frozen):
    """Whether the import was previewed as a plain upload of its retained original would be."""
    from . import book_scope
    return (session["surface"] in ("v1", "legacy") and session["filename"] != _DIRECTORY_ORIGINAL
            and book_scope.active is None and frozen.get("_table_profile") not in _PDF_PROFILES
            and not frozen.keys() & {_NARRATIVE_DECISIONS, _PDF_MEMBER_OBSERVATIONS, _TRANSACTION_STATUS_POLICY,
                                     _ACCOUNT_USE_CODE_TRIAL, "reference_policy_basis", _BATCH})


def _commit_after_update(case_id, import_id, surface, frozen):
    """Commit what a fresh upload of the retained original would commit on its own under this code.

    The original is previewed by the upload path itself, so the decision whether
    it needs confirmation is the upload's, with all its inputs. The preview runs
    outside the write lock, after the first screen. Under the lock only the
    comparison and the commit run, once the case and this redo's session are
    found unchanged: the preview needs no confirmation and maps as the frozen
    request does. Otherwise the import waits for the user, with nothing written.
    """
    from app.api.models import CommitRequest
    session = db.q_raw("select * from import_sessions where import_id=?", [import_id])[0]
    if (frozen.get(REREAD_REPLACES_KEY) and session["revoked_revision"]
            and session["revoked_revision"] == _accepted_revision(frozen)):
        return _leave_interrupted(import_id, "ready_evidence_unavailable")
    if not _fresh_upload_reproduces(session, frozen):
        return _leave_interrupted(import_id)
    _await_first_screen()
    fresh = None
    try:
        # TODO(F43): join the preview queue once it lands, so a user's preview waits instead of failing.
        # A user's review of an upgrade re-read stays one: its preview meets the case without
        # the registration it replaces, and carries that replacement over.
        replaced = frozen.get(REREAD_REPLACES_KEY)
        with _source(session, snapshot=True) as original, _redo_preview():
            preview = _upload_sync(threading.Event(), str(case_id), original, session["filename"], surface,
                                   redo_probe_of=import_id, replacing=frozenset({replaced}) if replaced else (),
                                   review_of=replaced, review_binding=frozen.get(_REPLACEMENT_BINDING))
        fresh = preview["import_id"]
        with db.transaction():
            current = db.q_raw("""select s.*,exists(select 1 from cases c where c.id=s.case_id) case_exists
                                  from import_sessions s where s.import_id=?""", [import_id])
            if (not current or not current[0]["case_exists"] or current[0]["stage"] != "parsing"
                    or current[0]["owner_token"] != OWNER_TOKEN or current[0]["result_json"] is not None
                    or not _resumed(current[0])):
                raise _NotRedone()
            current = current[0]
            require_replacement(current, frozen)
            new = db.q_raw("select * from import_sessions where import_id=?", [fresh])[0]
            if (preview.get("automatic") is not True or preview.get("mode") != frozen["mode"]
                    or preview.get("mapping") != frozen["mapping"]
                    or (new["sha256"], new["size_bytes"]) != (current["sha256"], current["size_bytes"])):
                raise _NotRedone()
            # The interrupted session takes the new preview's state, as a preview again by the user would.
            taken = {key: value for key, value in json.loads(new["request_json"] or "{}").items() if key != _REDO_PROBE_OF}
            confirmed, now_read = frozen.get(_PDF_MEMBERS) or {}, taken.get(_PDF_MEMBERS) or {}
            if pdf_cut_short(taken) or any(reading.startswith("pdf-") and not now_read.get(path, "").startswith("pdf-")
                                           for path, reading in confirmed.items()):
                # The user confirmed more than this preview read.
                raise ServiceError(409, PDF_INTERRUPTED, _errors[PDF_INTERRUPTED])
            taken.update({key: frozen[key] for key in (import_column_decision.ANSWERING, import_column_decision.FIRST_READING)
                          if key in frozen})
            if replaced:
                # A failed check rolls this temporary manifest back before
                # deferred revocation runs. Match the original acceptance.
                taken[_REDO_REVOCATION] = _accepted_revision(frozen) or "unversioned:" + import_id
            db.x("""update import_sessions set mode=?,mapping_json=?,columns_json=?,request_json=?,stage='ready',
                      expires_at=? where import_id=?""",
                 [new["mode"], new["mapping_json"], new["columns_json"], _json(taken) if taken else None,
                  new["expires_at"], import_id])
            _retire_probe(fresh)
            evidence = preview.get("ready_evidence") or preview.get("layout_review") or {}
            revision = evidence.get("revision") if surface == "v1" else None
            policy = {"reference_policy": frozen["reference_policy"]} if frozen.get("reference_policy") else {}
            body = CommitRequest(mode=frozen["mode"], mapping=frozen["mapping"],
                                 self_accounts=frozen.get("self_accounts") or [], mark_accounts=frozen.get("mark_accounts"),
                                 **({"ready_revision": revision} if revision else {}),
                                 **({"material_group_id": frozen["material_group_id"]} if frozen.get("material_group_id") else {}),
                                 **policy)
            extra = {_RESUMED_AFTER_RESTART: True, _RESUMED_UPDATED: True}
            # The probe validates the mapping only. Preserve the actual
            # submitted grant (or its absence), including pre-binding requests.
            from .decisions.import_queue import COMMITTED_REVISION
            for key in (COMMITTED_REVISION, _ACCEPTED_REVISION):
                if key in frozen:
                    extra[key] = frozen[key]
            _commit(str(case_id), import_id, body, surface, start=False, extra=extra)
        return True
    except (_NotRedone, _ProbeReadError, ValueError):
        return _leave_interrupted(import_id)
    except ServiceError as error:
        code = _replacement_read_error(frozen, error.code)
        if code or error.code in ("ready_evidence_unavailable", "reread_source_changed", PDF_INTERRUPTED):
            return _leave_interrupted(import_id, code or error.code)
        return _leave_interrupted(import_id)
    finally:
        if fresh is not None:
            # Its copy of the original is deleted by its registration, never directly.
            with db.transaction():
                _retire_probe(fresh)
            purge_deleted_case_uploads()


def _redo_interrupted(queue):
    """One worker, in commit order: each redo finishes before the next begins. Those of a case that waited to be derived
    come last."""
    for _, import_id, same_code, case_id, surface, frozen, waited in queue:
        try:
            if waited:
                case_derivation.settle(case_id)
                if case_derivation.ending():
                    return  # the program closes: the next start redoes it and those after it
                case_derivation.require(case_id)
                with db.transaction():
                    _resuming(import_id, frozen, same_code)
            if same_code or _commit_after_update(case_id, import_id, surface, frozen):
                _run(import_id)
        except Exception as error:
            diagnostics.record("import_failed", error=error, import_id=import_id, code="import_failed")
            _leave_interrupted(import_id)


# The workbench's first screen after a start must not wait behind a redo (the
# desktop gives it 120 s). A redo previews and writes only once the workbench
# page and its first data requests have been answered; other requests, such as
# polling, do not hold it back. The desktop host announces that its window will
# ask, so a redo also waits before the page is requested. Never beyond the limit.
_FIRST_SCREEN = frozenset(("/", "/api/cases", "/api/stats"))
_activity = {"page": None, "expected": False, "done": set()}
_FIRST_SCREEN_LIMIT = 60.0


def expect_first_screen():
    """Called by the desktop host before serving: its window loads the workbench next."""
    _activity["expected"] = True


def note_request(path):
    import time
    if path == "/" and _activity["page"] is None:
        _activity["page"] = time.monotonic()


def note_response(path):
    if path in _FIRST_SCREEN and _activity["page"] is not None:
        _activity["done"].add(path)


def _await_first_screen():
    import time
    started = time.monotonic()
    while ((_activity["page"] is not None or _activity["expected"]) and not _FIRST_SCREEN <= _activity["done"]
           and time.monotonic() - started < _FIRST_SCREEN_LIMIT):
        time.sleep(0.1)


def cleanup_uploads(case_id=None, now=None, dry_run=True):
    """Delete only registered, expired and unreferenced source files.

    Unlink happens under the database lock, so commit cannot start between the
    eligibility check and deletion. Failed unlinks retain their durable queue.
    No unknown files or directories are scanned.
    """
    now = now or _now()
    if now.tzinfo is not None:
        now = now.astimezone(dt.timezone.utc).replace(tzinfo=None)
    cid = _cid(case_id) if case_id is not None else None
    counts = {"dry_run": bool(dry_run), "eligible": 0, "deleted": 0, "missing": 0, "failed": 0,
              "protected": 0, "queued": 0}
    with db._lock:
        condition, params = ("and s.case_id=?", [cid]) if cid is not None else ("", [])
        sessions = db.q_raw(f"""select s.* from import_sessions s where s.source_state='retained'
                                and s.expires_at is not null and s.expires_at<=? {condition}""", [now, *params])
        for session in sessions:
            references = _source_references(session["import_id"])
            if session["stage"] in _active_stages or references:
                counts["protected"] += 1
                continue
            counts["eligible"] += 1
            if not dry_run:
                db.x("insert or ignore into import_file_gc(import_id,suffix,sha256,delete_after) values (?,?,?,?)",
                     [session["import_id"], session["suffix"], session["sha256"], now])
        queued = db.q_raw("""select g.*,s.case_id,s.stage,s.source_state,s.import_id session_id,s.expires_at from import_file_gc g
                              left join import_sessions s on s.import_id=g.import_id where g.delete_after<=?""", [now])
        _purge_queued([item for item in queued if cid is None or item["case_id"] == cid], now, counts, dry_run=dry_run)
    return counts


def purge_deleted_case_uploads(now=None):
    """Delete queued originals whose session is gone, which only a case deletion leaves.

    Called after a deletion commits, it also finishes earlier deletions' items
    (from before this ran, or a file that was in use). Expired uploads of
    existing cases are never touched. Failures stay queued for the next run.
    """
    now = now or _now()
    if now.tzinfo is not None:
        now = now.astimezone(dt.timezone.utc).replace(tzinfo=None)
    counts = {"dry_run": False, "eligible": 0, "deleted": 0, "missing": 0, "failed": 0, "protected": 0, "queued": 0}
    with db._lock:
        if getattr(db._transaction_state, "depth", 0):
            # An enclosing transaction may still roll the deletion back.
            return counts
        # No due-time filter: a gone session has no renewal, and the deletion's
        # database clock may run ahead of this process clock (coarse on Windows).
        queued = db.q_raw("""select g.*,null case_id,null stage,null source_state,null session_id,null expires_at
                              from import_file_gc g
                              where not exists (select 1 from import_sessions s where s.import_id=g.import_id)""")
        _purge_queued(queued, now, counts, dry_run=False)
    return counts


def _purge_queued(queued, now, counts, *, dry_run):
    """Unlink queued uploads that are still unreferenced, inactive and unchanged (caller holds db._lock)."""
    for item in queued:
        refs = _source_references(item["import_id"])
        if (item["stage"] in _active_stages or refs
                or (item["session_id"] is not None and (item["source_state"] != "retained"
                                                       or item["expires_at"] is None or item["expires_at"] > now))):
            counts["protected"] += 1
            continue
        counts["queued"] += 1
        if dry_run:
            continue
        import_preview_cache.discard(item["import_id"])
        try:
            path = _path(item["import_id"], item["suffix"])
            # Never follow or remove an attacker-controlled symlink.
            if path.is_symlink():
                raise OSError("Symlink upload")
            try:
                metadata = path.lstat()
            except FileNotFoundError:
                metadata = None
            mode = metadata.st_mode if metadata is not None else None
            if mode is not None:
                if not stat.S_ISREG(mode):
                    raise OSError("Not a regular upload")
                descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(descriptor, "rb") as stream:
                    opened = os.fstat(stream.fileno())
                    if not stat.S_ISREG(opened.st_mode):
                        raise OSError("Not a regular upload")
                    digest = hashlib.sha256()
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
                    current = path.lstat()
                    after_read = os.fstat(stream.fileno())
                    if (digest.hexdigest() != item["sha256"]
                            or (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino)
                            or (after_read.st_size, after_read.st_mtime_ns) != (opened.st_size, opened.st_mtime_ns)):
                        raise OSError("Registered upload changed")
                # Delete only bytes matching the durable queue, preserving
                # a replaced path for inspection and a later explicit retry.
                originals.release(path)
            path.unlink(missing_ok=True)
        except (OSError, ServiceError):
            counts["failed"] += 1
            continue
        with db.transaction():
            db.x("update import_sessions set source_state='cleaned',updated_at=? where import_id=?",
                 [now, item["import_id"]])
            db.x("delete from import_file_gc where import_id=?", [item["import_id"]])
        counts["missing" if mode is None else "deleted"] += 1
    return counts
