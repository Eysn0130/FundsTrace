# -*- coding: utf-8 -*-
"""资金追踪分析系统 — FastAPI 后端（DuckDB 存储）

各案件数据完全隔离（flows.case_id）：查询、统计、画像、导入、批次均按案件过滤。
"""
import base64
import datetime
from . import transaction_time
from collections import defaultdict
from contextlib import asynccontextmanager, contextmanager
from html import escape
import shutil
import tempfile
import io
import json
import math
import mimetypes
import os
import re
import sys
import urllib.parse
import unicodedata
import uuid
from datetime import datetime as _dt
from pathlib import Path
from typing import Annotated, List, Literal, Optional

import pandas as pd
import duckdb
from fastapi import FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator, model_validator

from . import db, diagnostics, importer, sample_data, table_import
from . import canvas_investigation, counterparty, evidence_resolution
from .case_packages import CASE_PKG_TABLES, CASE_PKG_COLS, delete_package_case, export_package, import_package, require_case, photo_name
from . import license as lic
from .services import imports as import_service
from .services import accounts as account_service
from .services import account_suggestions as account_suggestion_service
from .services import trace_review
from .services import decisions
from .services.knowledge import routes as knowledge_routes
from .services.cases import ServiceError
from .api.models import FundsProjection
from .main_account_routes import CaseIdIn, router as main_account_router
from .money import money_decimal, money_string, money_display
from .import_coverage import import_coverage

_CASES_WITHOUT_REVISION = """select c.id from cases c where not exists
    (select 1 from analysis_state a where a.case_id=c.id)"""


@asynccontextmanager
async def application_lifespan(application):
    try:
        # Even the empty default case can be the first one opened. Initialize only
        # missing generations before recovery or refresh can take the writer lock.
        from . import analysis_snapshot
        from .services import book_scope
        for row in db.q_raw(_CASES_WITHOUT_REVISION):
            if book_scope.active is None or row["id"] == book_scope.active.case_id:
                with db.transaction():
                    analysis_snapshot.revision(row["id"])
        import_service.recover_interrupted()
    except Exception as error:
        # The startup failure otherwise reaches only stderr, which the desktop discards.
        diagnostics.record("startup_failed", error=error)
        raise
    # After the interrupted imports above (F45): re-read originals an upgrade reads
    # differently (P5), in the background, skipping cases with an import in flight.
    # A crash of the previous run (in native code too) is recorded, and this run is watched.
    diagnostics.watch_crashes()
    from .services import upgrade_reread
    upgrade_reread.start_background()
    # Tracing decided by another rule, or whose re-decision failed, is decided again
    # in the background; the first screen does not wait, and opening a case does
    # it first for that case (its canvas shows 追踪结果待更新 meanwhile).
    import threading
    from .services import tracing

    from . import account_identity

    def refresh():
        # Where the ledger identities are switched on, the cases not read yet are queued for their worker.
        try:
            account_identity.ensure_all()
        except Exception as error:
            diagnostics.record("ledger_identity_failed", error=error)
        try:
            tracing.refresh_all()
        except Exception as error:
            diagnostics.record("trace_refresh_failed", error=error)
    threading.Thread(target=refresh, name="trace-refresh", daemon=True).start()
    yield
    # The case being read for its ledger identities ends at its next step and stays unread.
    account_identity.stop(10)


app = FastAPI(title="FundsTrace", version="1.0.0", lifespan=application_lifespan)
from .api.v1 import router as api_v1_router, install_error_handlers
from .pilot import mount_pilot

app.include_router(api_v1_router)
from .principal_routes import router as principal_router
app.include_router(principal_router)
app.include_router(main_account_router)
install_error_handlers(app)
mount_pilot(app)
# 智能分析模块（独立新增）：导入失败不影响主系统
try:
    from . import analysis_routes
    app.include_router(analysis_routes.router)
    ANALYSIS_OK = True
except Exception as e:  # pragma: no cover
    ANALYSIS_OK = False
    ANALYSIS_ERR = str(e)
    print("[警告] 智能分析模块加载失败：", ANALYSIS_ERR)


# ---------------- 可选的历史授权兼容接口 ----------------

class ActivateIn(BaseModel):
    key: str


@app.get("/license")
def license_page():
    return FileResponse(STATIC_DIR / "license.html")


@app.get("/api/license/info")
def license_info():
    return {**lic.status(), "activation_required": False}


@app.post("/api/license/activate")
def license_activate(body: ActivateIn):
    exp = lic.verify(body.key, lic.machine_code())
    if exp is None:
        if body.key.strip().startswith("FT2.") and not lic.status().get("public_key_fingerprint"):
            raise HTTPException(400, "管理员尚未配置有效的验签公钥，请完成公钥配置后再输入授权码")
        raise HTTPException(400, "授权码无效：请核对机器码与授权码是否匹配、是否已过期")
    lic.save_key(body.key)
    return {"ok": True, "expiry": "永久" if exp == "0" else exp}


if getattr(sys, "frozen", False):
    STATIC_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "static"
else:
    STATIC_DIR = db.ROOT / "static"


@app.get("/analysis")
def analysis_page():
    """智能分析页面（独立程序模块）"""
    return FileResponse(STATIC_DIR / "analysis.html")


class TrackIn(BaseModel):
    case_id: int
    flow_ids: List[int]
    canvas_id: int = 0   # 目标画布（0 = 默认）


class FlowSelectionIn(BaseModel):
    case_id: int
    canvas_id: int = 0
    flow_ids: List[str] = Field(min_length=1)
    page: int = Field(1, ge=1)
    size: int = Field(50, ge=1, le=500)

    @model_validator(mode="after")
    def valid_ids(self):
        if any(not re.fullmatch(r"[1-9][0-9]*", value) or int(value) > 9223372036854775807
               for value in self.flow_ids):
            raise ValueError("流水 ID 必须是有效的整数字符串")
        return self


class TrackStateIn(BaseModel):
    case_id: int
    expected_ids: List[int]
    desired_ids: List[int]
    canvas_id: int = 0
    review_token: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class CaseIn(BaseModel):
    name: str


class RePreviewIn(BaseModel):
    import_id: str
    mode: str
    mapping: dict
    case_id: int = 1
    self_accounts: str = ""    # 手动填写的本方账号（可选，逗号分隔）
    mark_accounts: Optional[str] = None    # 预览中勾选的本方账号（逗号分隔），显式标记为主账号
    reference_policy: Literal["transaction-reference-v1"] | None = None


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


# ---------------- 统计 / 案件 ----------------

@app.get("/api/stats")
def stats(case_id: int = 1):
    # Select the case and read its totals in the same view, including a missing
    # case's legacy empty response. A newly created case may still need a write.
    try:
        with db.read_snapshot():
            if not db.q_raw(_CASES_WITHOUT_REVISION + " and c.id=?", [case_id]):
                return _stats(case_id)
        # Release reader admission before taking the writer lock to initialize.
        with db.transaction():
            return _stats(case_id)
    except db.duckdb.OutOfMemoryException:
        # The interactive budget is short for this case's projections: borrow the write headroom,
        # which only a writer can (see services.cases.stats), and read under the lock as before.
        with db.memory_headroom("case_stats"), db.transaction():
            return _stats(case_id)


def _stats(case_id):
    from . import analysis_snapshot, event_resolution, funds_projection
    from .services import book_scope
    if books := book_scope.active:
        books.require_projection(case_id)
    # Missing generations initialize the source index before any facts are read.
    revision = analysis_snapshot.revision(case_id) if db.q_raw("select 1 from cases where id=?", [case_id]) else None
    # Accounts are counted below (account_count); the facts need only these columns.
    result = db.q(funds_projection.cte(
        "select case_id,id,amount,currency,balance from (select * from effective_flows where case_id=?) _funds_input") + """
        select
          (select count(*) from ordinary_facts) as flows,
          0 as accounts,
          (select count(*) from batches where case_id = ?) as batches
    """, [case_id, case_id])[0]
    result["import_coverage"] = import_coverage(case_id)
    if revision is None:
        return result  # Preserve the legacy empty response for a missing case.
    result["event_summary"] = event_resolution.summary(case_id)
    result["analysis_revision"] = revision
    current_resolution = evidence_resolution.summary(case_id)
    if current_resolution:
        result["resolution"] = current_resolution
        result.update(statistics_policy=evidence_resolution.POLICY, resolution_revision=result["resolution"]["revision"])
    result["funds"] = funds_projection.summary("select * from effective_flows where case_id=?", [case_id])
    result["statistics_policy"] = funds_projection.SELECTION_POLICY
    from . import source_ledger
    result["source_ledger"] = source_ledger.summary(case_id)
    from .services.cases import account_count
    result["accounts"] = account_count(case_id)
    return result


@app.get("/api/cases")
def list_cases():
    from .services import book_scope

    if books := book_scope.active:
        with db.read_snapshot():
            return db.q("select id, name, created_at, ?::bigint as scoped_canvas_id from cases where id=?",
                        [books.canvas_id, books.case_id])
    with db.read_snapshot():
        return db.q("select id, name, created_at from cases order by id")


@contextmanager
def _case_transaction(case_id):
    with db.transaction() as connection:
        require_case(case_id)
        yield connection


def _require_canvas(case_id, canvas_id):
    if canvas_id != 0 and not db.q("select id from canvases where id=? and case_id=?", [canvas_id, case_id]):
        raise HTTPException(404, "画布不存在", headers={"X-FundsTrace-Canvas-Error": "missing"})


def _require_flows(case_id, flow_ids, *, effective=False):
    ids = list(dict.fromkeys(int(i) for i in flow_ids))
    if ids:
        table = "effective_visible_flows" if effective else "flows"
        # Keep the original ownership check inside the transaction. A long
        # membership list should not create one SQL parameter/result per ID.
        if len(ids) >= 512 and all(-(1 << 63) <= i < (1 << 63) for i in ids):
            count = db.q_raw(f"select count(*) n from {table} where case_id=? "
                             "and id in (select unnest(?::bigint[]))", [case_id, ids])[0]["n"]
        else:
            marks = ",".join("?" for _ in ids)
            count = len(db.q_raw(f"select id from {table} where case_id=? and id in ({marks})", [case_id, *ids]))
        if count != len(ids):
            raise HTTPException(404, "流水不存在、已匹配冲正撤销或不属于当前案件" if effective
                                else "流水不存在或不属于当前案件")
    return ids


_DRAWABLE = counterparty.SQL_DRAWABLE


def _require_graphable(case_id, ids):
    if _undrawable(case_id, ids):
        raise HTTPException(422, "所选流水没有可显示的账号，原始事实仍保留在明细中")


def _undrawable(case_id, ids):
    """The records with no account to draw (placeholders at both ends)."""
    if not ids:
        return set()
    return {row["id"] for row in db.q(f"""select f.id from effective_visible_flows f where f.case_id=?
        and f.id in (select unnest(?::bigint[])) and not {_DRAWABLE}""", [case_id, sorted({int(i) for i in ids})])}


def _undrawable_note(count):
    """How many asked-for records were not drawn, and why (L6)."""
    return {"undrawable": {"count": count, "reason": "no_displayable_account"}} if count else {}


@app.post("/api/cases")
def create_case(body: CaseIn):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "案件名不能为空")
    try:
        with db.transaction():
            return db.q("insert into cases(name) values (?) returning id,name,created_at", [name])[0]
    except duckdb.ConstraintException as exc:
        raise HTTPException(400, "案件名已存在") from exc


# The knowledge page's entry script: empty unless the desktop mounted the knowledge base (app/services/knowledge).
knowledge_routes.mount_entry(app)


@app.delete("/api/cases/{case_id}")
def delete_case(case_id: int):
    # Its background decisions stop first; a running one is refused on return.
    queue = getattr(app.state, "decision_queue", None)
    if queue is not None:
        queue.drop_case(case_id)
    result = delete_package_case(case_id)
    if queue is not None:
        queue.drop_case(case_id)  # anything queued while the case was being deleted
    # The desktop's knowledge base moves the case's library out at once (to the Recycle Bin via Main).
    knowledge = getattr(app.state, "knowledge", None)
    if knowledge is not None:
        try:
            knowledge.case_deleted(case_id)
        except OSError:
            pass  # left for the next start's sweep
    return result


# ---------------- 演示数据 ----------------

@app.post("/api/sample-data")
def gen_sample(body: CaseIdIn):
    with _case_transaction(body.case_id):
        return sample_data.generate(case_id=body.case_id)

# ---------------- 导入 ----------------

@app.get("/api/batches")
def batches(case_id: int = 1):
    return db.q("select id, case_id, filename, mode, rows_total, rows_imported, rows_skipped, rows_dup, imported_at "
                "from batches where case_id = ? order by id desc", [case_id])


@app.delete("/api/batches/{batch_id}")
def del_batch(batch_id: int, case_id: int = Query(...), x_fundstrace_withdrawal: str | None = Header(None)):
    try:
        return import_service.withdraw_batch(case_id, batch_id, operation_id=x_fundstrace_withdrawal)
    except ServiceError as error:
        detail = "案件不存在" if error.code == "case_not_found" else error.message
        raise HTTPException(error.status, detail) from None


@app.get("/api/batches/{batch_id}/withdrawal")
def withdrawal_status(batch_id: int, case_id: int, operation_id: str, response: Response, source_id: str | None = None):
    response.headers["Cache-Control"] = "no-store"
    try:
        return import_service.withdrawal_status(operation_id, case_id, batch_id, source_id)
    except ServiceError as error:
        detail = "案件不存在" if error.code == "case_not_found" else error.message
        raise HTTPException(error.status, detail) from None


def _legacy_import_result(operation, *args):
    try:
        return operation(*args)
    except ServiceError as error:
        raise HTTPException(error.status, error.message) from None


def _legacy_preview_error(error):
    return HTTPException(error.status, error.message, headers={
        "X-FundsTrace-Import-Error-Code": error.code,
        "X-FundsTrace-Import-Failure-Kind": getattr(error, "failure_kind", "unknown"),
    })


@app.post("/api/import/directory/preview")
async def import_directory_preview(files: List[UploadFile] = File(...), case_id: int = Query(...)):
    try:
        return await import_service.upload_directory(case_id, files, surface="legacy")
    except ServiceError as error:
        raise _legacy_preview_error(error) from None


@app.post("/api/import/preview")
async def import_preview(file: UploadFile = File(...), case_id: Optional[int] = None):
    try:
        return await import_service.legacy_upload(file, case_id)
    except ServiceError as error:
        raise _legacy_preview_error(error) from None


@app.post("/api/import/repreview")
def repreview(body: RePreviewIn):
    return _legacy_import_result(import_service.legacy_repreview, body)


@app.post("/api/import/commit")
def commit(body: RePreviewIn):
    return _legacy_import_result(import_service.legacy_commit, body)


@app.get("/api/import/progress")
def import_progress(import_id: str, case_id: Optional[int] = None):
    return _legacy_import_result(import_service.legacy_progress, import_id, case_id)


@app.get("/api/account-registry")
def account_registry(case_id: int = Query(1, ge=1, le=2147483647),
                     source: Literal["flows", "identity"] = "flows", q: str = "",
                     page: int = Query(1, ge=1, le=2147483647),
                     page_size: int = Query(30, ge=1, le=100), account_exact: bool = False):
    try:
        return account_service.list_registry(case_id, source, q, page, page_size, account_exact)
    except ServiceError as error:
        raise HTTPException(error.status, error.message) from None


@app.get("/api/account-suggestions")
def account_suggestions(case_id: int = Query(..., ge=1, le=2147483647),
                        q: str = Query("", max_length=200),
                        source: Literal["flows", "identity", "all"] = "flows",
                        page_size: int = Query(30, ge=1, le=50),
                        offset: int = Query(0, ge=0, le=2147483647)):
    try:
        return account_suggestion_service.suggest_accounts(case_id, q, source, page_size, offset)
    except ServiceError as error:
        raise HTTPException(error.status, error.message) from None


@app.get("/api/account-registry/profile")
def account_registry_profile(case_id: int = Query(1, ge=1, le=2147483647),
                             account: str = Query(..., min_length=1)):
    try:
        return account_service.account_profile(case_id, account)
    except ServiceError as error:
        raise HTTPException(error.status, error.message) from None


# ---------------- 流水查询 ----------------

@app.get("/api/flows")
def flows(account: str = "", name: str = "", counter: str = "", kw: str = "",
          min_amount: Optional[str] = None, max_amount: Optional[str] = None,
          tfrom: str = "", tto: str = "", ids: Optional[str] = None, case_id: int = 1,
          tracked: int = 0, canvas_id: int | None = None,
          page: int = 1, size: int = Query(50, le=500), account_exact: bool = False,
          counter_exact: bool = False, entity: str = "", granularity: str = "events"):
    try:
        lower = money_decimal(min_amount) if min_amount not in (None, "") else None
        upper = money_decimal(max_amount) if max_amount not in (None, "") else None
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if lower is not None and upper is not None and lower > upper:
        raise HTTPException(422, "金额下限不能超过上限")
    conds, params = ["case_id = ?"], [case_id]
    if ids is not None:
        # An explicit selection with no IDs (e.g. an unposted source
        # relation) selects nothing. Only an omitted filter spans the case.
        id_list = [str(int(x)) for x in ids.split(",") if x.strip().isdecimal()]
        conds.append(f"id in ({','.join(id_list)})" if id_list else "false")
    if tracked:
        # 仅已上图：限定当前画布的追踪集合
        canvas_id = canvas_id or 0
        conds.append("id in (select flow_id from tracked_flows where case_id = ? and canvas_id = ?)")
        params += [case_id, canvas_id]

    def like(v):
        return f"%{v.strip()}%"

    if account.strip():
        conds.append("(payer_account = ? or payee_account = ? or self_account = ? or raw_self_account = ?)" if account_exact else """(payer_account ilike ? or payee_account ilike ? or self_account ilike ? or raw_self_account ilike ? or payer_display_account ilike ? or payee_display_account ilike ?
            or exists (select 1 from flow_source_card_aliases c where c.case_id=flows.case_id
                and c.flow_id=flows.id and c.own_card ilike ?)
            or exists (select 1 from resolution_entities e,
                unnest(json_extract_string(e.details_json,'$.cards[*]')) card(value)
                where e.case_id=flows.case_id and e.entity_id in (flows.payer_account,flows.payee_account,flows.self_account)
                  and card.value ilike ?)
            or exists (select 1 from resolution_entities e where e.case_id=flows.case_id
                and e.entity_id in (flows.payer_account,flows.payee_account,flows.self_account) and e.account_number ilike ?))""")
        params += [account.strip() if account_exact else like(account)] * (4 if account_exact else 9)
        conds[-1] = "(" + conds[-1] + (" or source_counter_account = ? or source_counter_id = ?)" if account_exact else " or source_counter_account ilike ? or source_counter_id ilike ?)")
        params += [account.strip() if account_exact else like(account)] * 2
    entity_query = unicodedata.normalize("NFKC", entity).strip().lower()
    if entity_query:
        # A free query searches complete row facts, independently of the bounded
        # suggestion pages. Identity is attached only to that case/account key.
        conds.append("""(
            contains(lower(coalesce(payer_account,'')), ?) or contains(lower(coalesce(payee_account,'')), ?)
            or contains(lower(coalesce(payer_name,'')), ?) or contains(lower(coalesce(payee_name,'')), ?)
            or contains(lower(coalesce(payer_display_account,'')), ?) or contains(lower(coalesce(payee_display_account,'')), ?)
            or exists (select 1 from flow_source_card_aliases c where c.case_id=flows.case_id
                and c.flow_id=flows.id and contains(lower(c.own_card), ?))
            or exists (select 1 from resolution_entities e,
                unnest(json_extract_string(e.details_json,'$.cards[*]')) card(value)
                where e.case_id=flows.case_id and e.entity_id in (flows.payer_account,flows.payee_account)
                  and contains(lower(card.value), ?))
            or exists (select 1 from resolution_entities e where e.case_id=flows.case_id
                and e.entity_id in (flows.payer_account,flows.payee_account)
                and contains(lower(e.account_number), ?))
            or exists (select 1 from effective_account_ids identity
                where identity.case_id=flows.case_id
                  and (identity.account=flows.payer_account or identity.account=flows.payee_account)
                  and contains(lower(coalesce(identity.id_no,'')), ?))
        )""")
        params += [entity_query] * 10
    if name.strip():
        conds.append("(payer_name ilike ? or payee_name ilike ?)")
        params += [like(name)] * 2
    if counter.strip():
        if counter_exact:
            conds.append("(payer_account = ? or payee_account = ?)")
            params += [counter.strip()] * 2
        else:
            conds.append("""(payer_name ilike ? or payer_account ilike ? or payee_name ilike ? or payee_account ilike ?
                or exists (select 1 from resolution_entities e,
                    unnest(json_extract_string(e.details_json,'$.cards[*]')) card(value)
                    where e.case_id=flows.case_id and e.entity_id in (flows.payer_account,flows.payee_account)
                      and contains(lower(card.value), ?))
                or exists (select 1 from resolution_entities e where e.case_id=flows.case_id
                    and e.entity_id in (flows.payer_account,flows.payee_account)
                    and contains(lower(e.account_number), ?))
                or exists (select 1 from effective_account_ids identity
                    where identity.case_id=flows.case_id
                      and (identity.account=flows.payer_account or identity.account=flows.payee_account)
                      and contains(lower(coalesce(identity.id_no,'')), ?)))""")
            params += [like(counter)] * 4 + [unicodedata.normalize("NFKC", counter).strip().lower()] * 3
        conds[-1] = "(" + conds[-1] + (" or source_counter_account = ? or source_counter_id = ?)" if counter_exact else " or source_counter_account ilike ? or source_counter_id ilike ?)")
        params += [counter.strip() if counter_exact else like(counter)] * 2
    if kw.strip():
        conds.append("(summary ilike ? or trade_no ilike ?)")
        params += [like(kw)] * 2
    if lower is not None:
        conds.append("amount >= ?")
        params.append(lower)
    if upper is not None:
        conds.append("amount <= ?")
        params.append(upper)
    try:
        time_clause, time_params, time_filter_basis = transaction_time.window(tfrom, tto)
    except (ValueError, TypeError):
        raise HTTPException(422, "时间格式无效，或时间边界混用了来源壁钟与显式偏移") from None
    from . import analysis_snapshot
    from .services import book_scope
    with analysis_snapshot.case_read_snapshot(case_id):
        if books := book_scope.active:
            books.require_projection(case_id, canvas_id)
            if canvas_id is None:
                canvas_id = books.canvas_id
        # Even unfiltered table rows offer canvas actions. Bind those to the
        # full membership in this read, independent of page and filters. An
        # ID-only detail (including /by-ids) makes no claim about a canvas.
        canvas = {}
        if canvas_id is not None or not ids:
            canvas_id = canvas_id or 0
            _require_canvas(case_id, canvas_id)
            canvas = {"case_id": case_id, "canvas_id": canvas_id,
                      "membership_digest": trace_review.canvas_membership(case_id, canvas_id)}
        if time_filter_basis == "utc" and not db.q_raw(
                "select 1 from effective_visible_flows as flows where " + " and ".join(conds) + " and trade_time_utc is not null limit 1", params):
            raise HTTPException(422, {"code": "time_basis_incomparable", "message": "当前范围没有可与UTC窗口比较的显式时区记录"})
        if time_clause:
            conds.append(time_clause)
            params.extend(time_params)
        where = "where " + " and ".join(conds)
        # Keep identity filters bound to this case and committed snapshot.
        from . import funds_projection
        if granularity not in {"events", "observations"}:
            raise HTTPException(422, "无效的明细粒度")
        source = f"select * from effective_visible_flows as flows {where}"
        off = (page - 1) * size
        rows, page_funds = funds_projection.page_with_summary(
            source, params, size, off, observations=granularity == "observations", unique_source=True)
        total = (page_funds["observation_count"] if granularity == "observations"
                 else page_funds["count"]["upper"] + page_funds.get("folded_observation_count", 0))
        # Match db.q's legacy wire conversion after the bounded raw lookup.
        for row in rows:
            if "trade_time" in row and row.get("trade_time_original"):
                row.update(transaction_time.public(row))
        rows = db.clean(rows)
        from . import source_ledger
        funds = funds_projection.summary(source_ledger.financial_source(source), params)
        resolution = evidence_resolution.summary(case_id)
        from . import analysis_snapshot, event_resolution
        revision = analysis_snapshot.revision(case_id)
        memberships = {item["flow_id"]: item for item in event_resolution.members(case_id, [row["id"] for row in rows])}
        for row in rows:
            member = memberships.get(str(row["id"]), {})
            # Internal fold keys never reach this DTO. Mirror fields appear only
            # on rows of a two-ledger pair whose both records are listed.
            for key in ("fact_rep_id", "fact_same_side_kept", "fact_mirror_peer_id", "fact_mirror_rule"):
                row.pop(key, None)
            if row.get("mirror_role") is None:
                row.pop("mirror_role", None)
                row.pop("mirror_peer_id", None)
            else:
                row["mirror_peer_id"] = str(row["mirror_peer_id"])
            # Same-side fields likewise only on a payment judged one with
            # two or more of its records listed.
            if row.get("same_side_role") is None:
                row.pop("same_side_role", None)
                row.pop("same_side_kept_id", None)
            else:
                row["same_side_kept_id"] = str(row["same_side_kept_id"])
            row.update(event_id=member.get("event_id"), event_state=member.get("status", "unknown"),
                       observation_ids=row.get("observation_ids", [str(row["id"])]),
                       granularity="observation" if granularity == "observations" else "confirmed_event" if row["fact_status"] == "confirmed" else "unresolved_observation")
        events = event_resolution.summary(case_id)
        from . import source_ledger
        source_ledger.decorate(case_id, rows)
        return {**canvas, "total": total, "page": page, "size": size, "rows": rows, "resolution": resolution,
                "analysis_revision": revision, "case_event_summary": events, "funds": funds, "time_filter_basis": time_filter_basis, "time_ordering": "within_basis"}


@app.post("/api/flows/by-ids")
def selected_flow_rows(body: FlowSelectionIn):
    """Page a frozen relationship without putting its complete ID set in a URL."""
    with db._lock:
        _require_canvas(body.case_id, body.canvas_id)
        ids = _require_flows(body.case_id, body.flow_ids)
        result = flows(case_id=body.case_id, ids=",".join(str(value) for value in ids),
                       page=body.page, size=body.size, granularity="events")
        for row in result["rows"]:
            row["id"] = str(row["id"])
            row["observation_ids"] = [str(value) for value in row["observation_ids"]]
        return result


@app.get("/api/accounts/{account}/profile")
def profile(account: str, case_id: int = 1):
    with db._lock:
        return _profile(account, case_id)


def _profile(account: str, case_id: int):
    from . import funds_projection, analysis_snapshot
    source = "select * from effective_flows where case_id=? and (payer_account=? or payee_account=?)"
    selection = [case_id, account, account]
    prefix = funds_projection.cte(source)
    def _query(sql, params):
        return db.q(prefix + sql, [*selection, *params])
    if not account:
        raise HTTPException(422, "账号缺失，无法定位账户画像")
    r = _query(f"""
        select count(*) as cnt,
          count(case when payer_account = ? then 1 end) as out_cnt,
          count(case when payee_account = ? then 1 end) as in_cnt,
          coalesce(sum(case when payer_account = ? then amount end), 0) as out_amt,
          coalesce(sum(case when payee_account = ? then amount end), 0) as in_amt,
          {transaction_time.sql_bounds()}
        from selected_observations where case_id = ? and (payer_account = ? or payee_account = ?)
    """, [account, account, account, account, case_id, account, account])[0]
    nm = _query("""
        select name from (
          select payer_name as name from selected_observations where case_id = ? and payer_account = ?
          union all select payee_name from selected_observations where case_id = ? and payee_account = ?
        ) where name is not null and name <> '' group by name order by count(*) desc limit 1
    """, [case_id, account, case_id, account])
    r["account"] = account
    r["name"] = nm[0]["name"] if nm else ""
    r["top_counterparties"] = _query("""
        select acct, max(nm) as name,
          sum(case when dir = 'out' then 1 else 0 end) as out_cnt,
          coalesce(sum(case when dir = 'out' then amt else 0 end), 0) as out_amt,
          sum(case when dir = 'in' then 1 else 0 end) as in_cnt,
          coalesce(sum(case when dir = 'in' then amt else 0 end), 0) as in_amt
        from (
          select payee_account as acct, payee_name as nm, 'out' as dir, amount as amt
            from ordinary_facts where case_id = ? and payer_account = ?
          union all
          select payer_account, payer_name, 'in', amount
            from ordinary_facts where case_id = ? and payee_account = ?
        ) where coalesce(acct,'')<>'' group by acct order by out_cnt desc, in_cnt desc, acct limit 20
    """, [case_id, account, case_id, account])
    rollups = funds_projection.account_summaries(source, selection)
    empty = funds_projection.summarize_rows([])
    sources = funds_projection.account_summaries(source, selection, selected=True)
    source_empty = funds_projection.empty_source_summary()
    r["funds"] = rollups[(3, None, None)]
    r["cnt"] = sources[(3, None, None)]["cnt"]
    r.update(_funds_directional(rollups.get((2, None, account), empty), rollups.get((1, account, None), empty)))
    for counter in r["top_counterparties"]:
        counter.update(_funds_directional(rollups.get((0, counter["acct"], account), empty),
                                          rollups.get((0, account, counter["acct"]), empty)))
    r.update(funds_projection.source_directional_fields(sources.get((2, None, account), source_empty), sources.get((1, account, None), source_empty)))
    for counter in r["top_counterparties"]:
        counter.update(funds_projection.source_directional_fields(sources.get((0, counter["acct"], account), source_empty), sources.get((0, account, counter["acct"]), source_empty)))
    r["analysis_revision"] = analysis_snapshot.revision(case_id)
    r["statistics_policy"] = funds_projection.SELECTION_POLICY
    from . import source_ledger
    r["source_ledger"] = source_ledger.summary(case_id, account=account, include_rows=True)
    if not r["name"]:
        names = db.q("select payer_name as name from effective_visible_flows where case_id=? and payer_account=? union all select payee_name from effective_visible_flows where case_id=? and payee_account=? limit 1", [case_id, account, case_id, account])
        r["name"] = names[0]["name"] if names else ""
    evidence_resolution.decorate_accounts(case_id, [r])
    evidence_resolution.decorate_accounts(case_id, r["top_counterparties"], key="acct")
    return r


# ---------------- 按币种汇总 ----------------

def _directional_money(rows):
    """Currency-separated totals; a mixed-currency scalar has no meaning."""
    result = {}
    for direction in ("out", "in"):
        totals = [{"currency": row["currency"], "amount": money_string(row[direction + "_amt"])}
                  for row in rows if row[direction + "_cnt"]]
        result[direction + "_totals"] = totals
        result[direction + "_amt"] = totals[0]["amount"] if len(totals) == 1 else (None if totals else "0.00")
    return result


# ---------------- 图谱 / 追踪 ----------------

@app.get("/api/graph", response_model=dict)
def graph(case_id: int, canvas_id: int = 0, response: Response = None,
          frame: Annotated[str | None, Header(alias="X-FundsTrace-Graph")] = None,
          accept: Annotated[str | None, Header()] = None) -> dict | Response:
    from . import analysis_snapshot
    from .services import book_scope
    stream = False
    with analysis_snapshot.case_read_snapshot(case_id):
        if books := book_scope.active:
            books.require_projection(case_id, canvas_id)
        if books is None and frame and re.fullmatch(r"rows-v1(:[0-9a-f]{32})?", frame):
            from . import graph_transfer
            _require_canvas(case_id, canvas_id)
            token = frame.partition(":")[2]
            delta = graph_transfer.changes(case_id, canvas_id, token) if token else None
            result = _graph(case_id, canvas_id, delta=delta)
            result = graph_transfer.encode(result, case_id, canvas_id, token, delta=delta, dependencies=True)
            stream = (accept == graph_transfer.STREAM_TYPE and len(result["nodes"]) >= graph_transfer._MIN_NODES
                      and not result.get("_frame", {}).get("base"))
        else:
            result = _graph(case_id, canvas_id)
    headers = {"Cache-Control": "no-store", "Vary": "X-FundsTrace-Graph, Accept"}
    if stream:
        return StreamingResponse(graph_transfer.stream_rows(result),
                                 media_type=graph_transfer.STREAM_TYPE, headers=headers)
    if response is not None:
        response.headers.update(headers)
    return result


@app.post("/api/canvas/investigation/time")
def canvas_investigation_time(body: canvas_investigation.TimeInvestigationIn):
    # Reopening a saved time window is part of the workbench's first screen.
    # The binding, observed rows and resulting totals must share its snapshot.
    from . import analysis_snapshot
    with analysis_snapshot.case_read_snapshot(body.case_id):
        require_case(body.case_id)
        _require_canvas(body.case_id, body.canvas_id)
        return _time_graph(body, ledger_display=decisions.product_cards(app.state))


def _time_graph(body, *, ledger_display=False):
    # The workbench draws the time result directly until a narrower
    # neighborhood is requested. Keep its timeline strictly financial.
    from . import source_ledger
    result = canvas_investigation.time_projection(body, ledger_display=ledger_display)
    return source_ledger.attach_graph(body.case_id, body.canvas_id, result, body, questions_only=True)


@app.post("/api/canvas/investigation/paths")
def canvas_investigation_paths(body: canvas_investigation.PathInvestigationIn):
    with db._lock:
        require_case(body.case_id)
        _require_canvas(body.case_id, body.canvas_id)
        return canvas_investigation.paths(body)


def _funds_directional(incoming, outgoing):
    from .funds_projection import directional_fields
    return directional_fields(incoming, outgoing)


@app.post("/api/graph/view")
def graph_view(body: canvas_investigation.TimeInvestigationIn) -> dict:
    """Read the active business view; viewport culling is never a scope input."""
    from . import analysis_snapshot
    with analysis_snapshot.case_read_snapshot(body.case_id):
        require_case(body.case_id)
        _require_canvas(body.case_id, body.canvas_id)
        return _graph(body.case_id, body.canvas_id, body)


def _name_leaf_source(source):
    """The graph's rows with a name-only counterparty keyed by its leaf (own account + name)."""
    from . import counterparty

    def side(blank, own, name):
        return (f"case when coalesce(f.{blank},'')='' and coalesce(f.{own},'')<>'' and {counterparty.sql_given('f.' + name, name=True)}"
                f" then {counterparty.sql_leaf_key('f.' + own, 'f.' + name)} else f.{blank} end as {blank}")
    return (f"select f.* replace({side('payer_account', 'payee_account', 'payer_name')},"
            f"{side('payee_account', 'payer_account', 'payee_name')}) from ({source}) f")


def _decorate_name_leaves(nodes, source, params):
    """Mark the leaf nodes: no account number, the own account they hang from."""
    from . import counterparty
    leaves = {}
    for row in db.q(f"""select distinct coalesce(nullif(f.payer_account,''),f.payee_account) as own_account,
            trim(case when coalesce(f.payer_account,'')='' then f.payer_name else f.payee_name end) as leaf_name
            from ({source}) f where (coalesce(f.payer_account,'')='')<>(coalesce(f.payee_account,'')='')
              and {counterparty.sql_given("case when coalesce(f.payer_account,'')='' then f.payer_name else f.payee_name end", name=True)}""",
                    params):
        leaves[counterparty.leaf_key(row["own_account"], row["leaf_name"])] = row
    for node in nodes:
        if (leaf := leaves.get(node["account"])) is not None:
            node.update(name=leaf["leaf_name"], display_account="", account_number="", is_same_name=0,
                        name_leaf={"own_account": leaf["own_account"]})


# Subtotal lines on an own node, in display order (F37).
_TERMINAL_LABELS = {("cash", "out"): "取现", ("cash", "in"): "存现", ("fee", "out"): "费用", ("fee", "in"): "费用退回",
                    ("interest", "in"): "利息", ("interest", "out"): "利息支出",
                    ("other", "out"): "其他支出", ("other", "in"): "其他收入"}


def _terminal_records(source):
    """Records with no counterparty at all, with their own account and subtotal line."""
    from . import counterparty
    absent = "case when coalesce(f.payer_account,'')='' then f.payer_name else f.payee_name end"
    return f"""select f.*,coalesce(nullif(f.payer_account,''),f.payee_account) _terminal_own,
            case when coalesce(f.payer_account,'')<>'' then 'out' else 'in' end _terminal_direction,
            {counterparty.sql_terminal_kind('f.summary', 'f.channel')} _terminal_kind
        from ({source}) f where (coalesce(f.payer_account,'')='')<>(coalesce(f.payee_account,'')='')
          and not {counterparty.sql_given(absent, name=True)}"""


def _terminal_dots(source, params, anchor_ids):
    """Where an undecided anchor with no counterparty carries its dot: it has
    no edge, so the dot sits on its own node's subtotal line (Mid 4)."""
    if not anchor_ids:
        return {}
    rows = db.q(f"""select id,_terminal_own,_terminal_direction,_terminal_kind from ({_terminal_records(source)}) t
        where id in (select unnest(?::bigint[]))""", [*params, sorted({int(item) for item in anchor_ids})])
    return {str(row["id"]): {"account": row["_terminal_own"],
                             "label": _TERMINAL_LABELS[(row["_terminal_kind"], row["_terminal_direction"])]}
            for row in rows}


def _decorate_terminals(nodes, source, params, dots=None):
    """Records with no counterparty at all: exact subtotals on their own node, no node of their own."""
    from . import funds_projection
    terminals = _terminal_records(source)
    keys = ("_terminal_own", "_terminal_direction", "_terminal_kind")
    groups = defaultdict(list)
    for row in db.q_raw(funds_projection.source_summary_query(terminals, keys, canonical=True), params):
        groups[tuple(row[key] for key in keys)].append(row)
    lines = defaultdict(list)
    for (own, direction, kind), rows in groups.items():
        label = _TERMINAL_LABELS[(kind, direction)]
        lines[own].append({"kind": kind, "direction": direction, "label": label,
                           **funds_projection.decode_source_summary(rows)})
        if anchors := sorted((anchor for anchor, dot in (dots or {}).items()
                              if (dot["account"], dot["label"]) == (own, label)), key=int):
            lines[own][-1]["trace_anchors"] = anchors
    order = list(_TERMINAL_LABELS)
    for node in nodes:
        if node["account"] in lines:
            node["terminal_subtotals"] = sorted(lines[node["account"]],
                                                key=lambda item: order.index((item["kind"], item["direction"])))


def _graph(case_id: int, canvas_id: int, view=None, *, delta=None):
    from . import funds_projection, event_resolution, analysis_snapshot
    canvas_source = """select f.* from effective_flows f join tracked_flows t
        on t.case_id=f.case_id and t.flow_id=f.id
        where f.case_id=? and t.canvas_id=?"""
    # A counterparty known by name only ends at a grey leaf under its own
    # account (F37): the leaf key stands for the empty side in the drawing and
    # in a view's relation filter, never in the facts.
    source = f"select f.* from ({_name_leaf_source(canvas_source)}) f where true"
    params = [case_id, canvas_id]
    if view is not None:
        if view.scope == "visible":
            accounts = set(view.visible_accounts)
            if any(edge.source not in accounts or edge.target not in accounts for edge in view.visible_edges):
                raise HTTPException(422, "可见关系的两端须包含在可见账号集合中")
            source += """ and (((coalesce(f.payer_account,'')='' or coalesce(f.payee_account,'')='')
                and coalesce(nullif(f.payer_account,''),nullif(f.payee_account,'')) in (select unnest(?::varchar[])))
                or exists (select 1 from (select unnest(?::varchar[]) as src,unnest(?::varchar[]) as dst) v
                where v.src=f.payer_account and v.dst=f.payee_account))"""
            params += [view.visible_accounts, [edge.source for edge in view.visible_edges], [edge.target for edge in view.visible_edges]]
        try:
            time_clause, time_params, time_basis = transaction_time.window(view.start, view.end, "f")
        except ValueError:
            raise HTTPException(422, "时间窗口的边界须使用相同时间依据") from None
        if time_basis == "utc" and not db.q_raw("select 1 from (" + source + ") s where trade_time_utc is not null limit 1", params):
            from . import source_ledger
            ledger_rows = source_ledger.selected_rows(case_id, canvas_id=canvas_id)
            if view.scope == "visible":
                accounts = set(view.visible_accounts)
                pairs = {(edge.source, edge.target) for edge in view.visible_edges}
                ledger_rows = [row for row in ledger_rows
                    if all(not row[side] or row[side] in accounts for side in ("payer_account", "payee_account"))
                    and (not row["payer_account"] or not row["payee_account"] or (row["payer_account"], row["payee_account"]) in pairs)]
            if (not any(row["trade_time_utc"] is not None for row in ledger_rows)
                    and not source_ledger.has_zoned_question(case_id, canvas_id, view)):
                raise HTTPException(422, {"code": "time_basis_incomparable", "message": "当前范围没有可与UTC窗口比较的显式时区记录"})
        clauses, clause_params = ([time_clause], list(time_params)) if time_clause else ([], [])
        if view.until is not None:
            # A playback frame cumulates the window's records on the clock they share. The basis is
            # judged on the records the timeline places, those naming both accounts, as the time
            # projection judges it; a one-sided record of the other basis only stays out of the frame.
            windowed = source + (" and (" + time_clause + ")" if time_clause else "")
            other = "is null" if view.until.tzinfo is not None else "is not null"
            if db.q_raw("select 1 from (" + windowed + ") s where trade_time is not null"
                        " and coalesce(payer_account,'')<>'' and coalesce(payee_account,'')<>''"
                        " and trade_time_utc " + other + " limit 1", params + list(time_params)):
                raise HTTPException(422, {"code": "time_basis_incomparable",
                                          "message": "播放时刻须与窗口内记录同为UTC或同为来源壁钟；含有区与未标时区记录的范围不能播放"})
            point_clause, point_params = transaction_time.sql_not_after(view.until, "f")
            clauses.append(point_clause)
            clause_params += point_params
            # A point inside a day has reached, but does not prove, its records with no proved time of day;
            # nor does any point those of the day the window ends inside.
            from . import time_precision
            unsettled = time_precision.unsettled(case_id, view.until, windowed, params + list(time_params), end=view.end)
            if unsettled:
                clauses.append("f.id not in (select unnest(?::bigint[]))")
                clause_params.append(unsettled)
        if clauses:
            source += " and ((" + " and ".join(clauses) + ")" + (" or f.trade_time is null)" if view.include_undated else ")")
            params += clause_params
        elif not view.include_undated:
            source += " and f.trade_time is not null"
    # Names, endpoints and original row IDs only depend on the selected observations.
    # Economic and ordinary-ledger amounts below still use their separate fact rollups.
    prefix = f"""with selected_observations as (select * from ({source}) f
        qualify row_number() over (partition by case_id,id order by id)=1) """
    # This projection contains just strings, integer flags and one optional
    # timestamp. Avoid recursively copying every row and every ID list.
    # Scope the outputs, never the inputs to the canonical fact selection.
    accounts = sorted(delta.accounts) if delta else None
    node_scope = edge_scope = ""
    node_params = [*params, case_id, case_id, case_id, case_id]
    edge_params = list(params)
    if delta:
        node_scope = "and n.account in (select unnest(?::varchar[]))"
        node_params.append(accounts)
        edge_scope = """and (payer_account,payee_account) in
            (select (unnest(?::varchar[]),unnest(?::varchar[])))"""
        pairs = sorted(delta.pairs)
        edge_params.extend([[a for a, _ in pairs], [b for _, b in pairs]])
    nodes = db.q_raw(prefix + f"""
        select n.account,max(n.name) as name,
            max(case when exists(select 1 from effective_main_accounts m
                where m.case_id=? and m.account=n.account) then 1 else 0 end) is_main,
            max(case when exists(select 1 from effective_main_accounts m
                where m.case_id=? and m.name<>'' and m.name=n.name and m.account<>n.account) then 1 else 0 end) is_same_name,
            max(ai.id_no) id_no,max(ap.updated_at) photo_at
        from (select payer_account account,payer_name as name from selected_observations
              union all select payee_account,payee_name from selected_observations) n
        left join effective_account_ids ai on ai.case_id=? and ai.account=n.account
        left join effective_account_photos ap on ap.case_id=? and ap.account=n.account
        where coalesce(n.account,'')<>'' {node_scope}
        group by n.account""", node_params)
    for node in nodes:
        if node["photo_at"] is not None:
            node["photo_at"] = db.clean(node["photo_at"])
    if view is not None and view.scope == "visible":
        # A relationship filter can retain an isolated node. Its current-view
        # totals are zero and its card falls back to an evidenced association;
        # do not leak the removed edge's latest card or totals back into it.
        present = {node["account"] for node in nodes}
        missing = [account for account in view.visible_accounts if account not in present]
        if missing:
            nodes.extend(db.q("""with canvas as (
                select f.* from effective_flows f join tracked_flows t on t.case_id=f.case_id and t.flow_id=f.id
                where f.case_id=? and t.canvas_id=?), subjects as (
                select payer_account account,payer_name as name from canvas
                union all select payee_account,payee_name from canvas)
                select account,max(name) as name from subjects where account in (select unnest(?::varchar[]))
                group by account""", [case_id, canvas_id, missing]))
    # sql_bounds already returns the original clock domain and formatted text.
    edges = db.q_raw(prefix + f"""select payer_account as source,list(distinct payer_name) as source_names,
        payee_account as target,list(distinct payee_name) as target_names,{transaction_time.sql_bounds()},
        list(distinct summary) filter(where summary is not null and summary<>'') summaries,
        list(id order by id) ids
        from selected_observations
        where coalesce(payer_account,'')<>'' and coalesce(payee_account,'')<>''
        {edge_scope} group by payer_account,payee_account""", edge_params)
    rollups, sources = funds_projection.graph_summaries(source, params, accounts=accounts)
    empty = funds_projection.summarize_rows([])
    source_empty = funds_projection.empty_source_summary()
    # A payment counts once, on its representative record's edge. Records whose
    # representative sits on another edge (a same-side pair judged one whose two
    # records resolve to different endpoints) count nothing on their own edge,
    # which names the edges they are counted on.
    elsewhere, counted_on = defaultdict(int), defaultdict(set)
    for row in funds_projection.observation_edges(case_id, source, params):
        elsewhere[(row["payer_account"], row["payee_account"])] += 1
        counted_on[(row["payer_account"], row["payee_account"])].add((row["rep_payer"], row["rep_payee"]))
    for edge in edges:
        # DISTINCT has no order. Keep multi-line summaries stable on reread
        # (including undo) without sorting the underlying observations.
        if edge["summaries"] and len(edge["summaries"]) > 1:
            edge["summaries"].sort()
        # The selected rows' own names; several are a stated conflict, not one of them.
        for side in ("source", "target"):
            edge[side + "_name"], edge[side + "_names"] = evidence_resolution.reported_names(edge[side + "_names"])
        key, moved = (0, edge["source"], edge["target"]), elsewhere.get((edge["source"], edge["target"]), 0)
        if key not in rollups and moved == len(edge["ids"]):
            funds, own = empty, source_empty
        else:
            funds, own = rollups[key], sources[key]
        edge.update(funds=funds, **own)
        if moved:
            edge["counted_elsewhere"] = moved
            edge["counted_on"] = [{"source": payer, "target": payee}
                                  for payer, payee in sorted(counted_on[(edge["source"], edge["target"])], key=str)]
        edge["currencies"] = [item["currency"] for item in edge["amount_totals"] if item["currency"]]
        if edge.get("pending_observation_count"):
            edge["funds_pending"] = True
            if edge["pending_observation_count"] > edge.get("pending_pair_observation_count", 0):
                edge["time_basis_pending"] = True
    for node in nodes:
        node.update(_funds_directional(rollups.get((2, None, node["account"]), empty), rollups.get((1, node["account"], None), empty)))
        node.update(funds_projection.source_directional_fields(sources.get((2, None, node["account"]), source_empty), sources.get((1, node["account"], None), source_empty)))
    # Traced steps the rule could not decide: a dot on the anchor's edge, or on
    # its own subtotal line when it has no counterparty (F31, Mid 4).
    from .services import tracing
    trace_pending = tracing.pending_on_canvas(case_id, canvas_id)
    # Every two-ended original ID occurs on exactly one source/target edge.
    # The rollup counts original observations, including members folded into
    # one fact. Only an unrepresented observation can add a terminal subtotal.
    # A partial (delta) read never has one: graph_transfer keeps a frame's
    # members only when every tracked record lies on an edge, and a delta only
    # admits two-sided records (test_one_sided_members_keep_every_read_complete).
    if delta is None and sum(len(edge["ids"]) for edge in edges) < rollups[(3, None, None)]["observation_count"]:
        dots = _terminal_dots(source, params, [item["anchor_id"] for item in trace_pending])
        for item in trace_pending:
            if item["anchor_id"] in dots:
                item["subtotal"] = dots[item["anchor_id"]]
        _decorate_terminals(nodes, source, params, dots)
    tracked = delta.tracked if delta else [r["flow_id"] for r in db.q_raw(
        "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])]
    mains = [r["account"] for r in db.q("select account from effective_main_accounts where case_id=?", [case_id])]
    focus = [{"account": r["account"], "scale": r.get("scale") or 1.6}
             for r in db.q("select account,scale from focus_nodes where case_id=?", [case_id])]
    evidence_resolution.decorate_accounts(case_id, nodes, source_sql=source, params=params)
    if any(node["account"].startswith(counterparty.LEAF_PREFIX) for node in nodes):
        _decorate_name_leaves(nodes, canvas_source, [case_id, canvas_id])
    cards = sorted({card for node in nodes for card in (node.get("cards") or []) if card})
    shared = {}
    if cards:
        for row in db.q_raw("""select c.own_card card, c.account
                from effective_visible_flows f join flow_source_card_aliases c
                  on c.case_id=f.case_id and c.flow_id=f.id
                where c.case_id=? and c.own_card in (select unnest(?::varchar[])) and c.account<>''
                group by 1,2""", [case_id, cards]):
            shared.setdefault(row["card"], set()).add(row["account"])
    for node in nodes:
        # A card can outlive or span account numbers (reissue, sub-account).
        # Keep those accounts visible in details; identity and totals stay per account.
        node["shared_accounts"] = sorted({account for card in node.get("cards") or []
                                          for account in shared.get(card, set())} - {node["account"]})[:20]
    # Why records written to a masked, scientific-notation or differently spelled number are read on a node (F15/F12).
    from . import account_keys
    readings = account_keys.node_readings(case_id, sorted({node["account"] for node in nodes}))
    # Which numbers two exports prove one ledger, and what may still be counted twice (account_identity).
    from . import account_identity
    ledgers = account_identity.node_marks(case_id, {node["account"] for node in nodes})
    for node in nodes:
        marks = ledgers.get(node["account"], {})
        node["identity_basis"] = (readings.get(node["account"], []) + marks.get("basis", []))[:20]
        node["possible_repeats"] = {"accounts": marks.get("accounts", [])[:20], "legs": marks.get("legs", 0)}
    ledgers_unread = account_identity.unread(case_id)
    event_resolution.decorate_edges(case_id, edges)
    current_resolution = evidence_resolution.summary(case_id)
    from . import source_ledger
    result = {"analysis_revision": analysis_snapshot.revision(case_id),
            "membership_digest": trace_review.canvas_membership(case_id, canvas_id),
            "funds": rollups[(3, None, None)],
            "case_event_summary": event_resolution.summary(case_id),
            "resolution_revision": (current_resolution or {}).get("revision"), "resolution": current_resolution,
            "statistics_policy": funds_projection.SELECTION_POLICY, "transaction_count": sources[(3, None, None)]["cnt"], "nodes": nodes, "edges": edges,
            "tracked_ids": tracked, "main_accounts": mains, "focus_nodes": focus,
            # Why exports of one ledger are not joined in this case ("memory", "failed"), else None.
            "ledgers_unread": ledgers_unread}
    from .services import book_scope
    product = decisions.product_cards(app.state)
    from . import mirror_pairs
    if product or (book_scope.active is None and result["funds"]["observation_count"] > 1):
        observations = set(tracked) if delta else {int(flow_id) for edge in edges for flow_id in edge["ids"]}
        # A two-ledger fold already counts the pair once; its "two observations
        # at their original sum" notice would contradict the graph (ticket P0-1).
        # An undecided possible same transfer holding both observations shows
        # no text either: only the edge's dot marks it (P0-3).
        journals = ({} if delta is None and product and len(edges) == 1 and len(observations) == 2
                    and not result["funds"]["confirmed_event_count"]
                    and not result["funds"].get("folded_observation_count")
                    and not any(group["verdict"] is None and not group["oversize"]
                                and {str(flow_id) for flow_id in observations} <= set(group["member_ids"])
                                for group in mirror_pairs.groups_for_rows(case_id, sorted(observations))) else None)
        if ledger := funds_projection.canvas_ledger_summary(
                case_id, observations, sources[(3, None, None)], result["funds"]["observation_count"],
                source_cache=journals, cross_source_only=not product):
            result["ledger_summary"] = ledger
        elif journals:
            from .services import trial_pair_comparison

            if trial_pair_comparison.account_pair_lead(case_id, observations, journals, with_registration=False):
                note = {"observation_count": len(observations)}
                edges[0]["source_observation_notice"] = note
                result["source_observation_notice"] = note
    source_ledger.attach_graph(case_id, canvas_id, result, view)
    source_ledger.attach_reversal_suspects(case_id, result)
    # Pending same-pair groups with both sides on this canvas (ticket P0-2).
    result["mirror_pending"] = mirror_pairs.pending_on_canvas(case_id, canvas_id)
    # Same-side rows no rule proves one payment or two (app/same_side_pairs.py).
    from . import same_side_pairs
    result["same_side_pending"] = same_side_pairs.pending_on_canvas(case_id, canvas_id)
    result["trace_pending"] = trace_pending
    # Traced steps waiting for a re-decision (another rule, or one that failed): the canvas says so.
    result["trace_stale"] = tracing.needs_refresh(case_id)
    # Tracked records with nothing to draw are counted, never silently lost (B1).
    undrawn = db.q(f"""select f.currency,count(*) n,sum(f.amount) amount from effective_visible_flows f
        join tracked_flows t on t.case_id=f.case_id and t.flow_id=f.id
        where f.case_id=? and t.canvas_id=? and not {_DRAWABLE} group by f.currency order by f.currency""",
                   [case_id, canvas_id])
    result["undrawn"] = {"count": sum(row["n"] for row in undrawn),
                         "amount_totals": [{"currency": row["currency"], "amount": money_string(row["amount"])}
                                           for row in undrawn]}
    return result



@app.get("/api/graph/possible-repeats")
def graph_possible_repeats(case_id: int, account: str, other: Optional[str] = None,
                           offset: Annotated[int, Query(ge=0)] = 0,
                           limit: Annotated[int, Query(ge=1, le=500)] = 200) -> dict:
    """The records behind a node's possible repeats (``possible_repeats``), read only."""
    from . import account_identity, analysis_snapshot
    with analysis_snapshot.case_read_snapshot(case_id):
        require_case(case_id)
        return {"analysis_revision": analysis_snapshot.revision(case_id),
                **account_identity.repeats(case_id, account, other, offset=offset, limit=limit)}


@app.get("/api/graph/ledgers-unread")
def graph_ledgers_unread(case_id: int) -> dict:
    """The case's ``ledgers_unread`` and analysis revision alone, for a canvas to poll while its
    ledgers are being checked: it fetches the graph again once either changes."""
    from . import account_identity, analysis_snapshot
    with analysis_snapshot.case_read_snapshot(case_id):
        require_case(case_id)
        return {"ledgers_unread": account_identity.unread(case_id),
                "analysis_revision": analysis_snapshot.revision(case_id)}


class FocusIn(BaseModel):
    case_id: int = 1
    account: str
    on: bool
    scale: float = 1.6


# ---------------- 画布（多桌布） ----------------

class CanvasSaveIn(BaseModel):
    case_id: int = 1
    canvas_id: Optional[int] = None   # 空 = 新建（另存为）
    name: str
    snapshot: dict                    # 前端画布快照（与导出 HTML 同构）


class CanvasRenameIn(BaseModel):
    case_id: int = 1
    canvas_id: int
    name: str


class CanvasFromFlowsIn(BaseModel):
    case_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=60)
    flow_ids: List[int]
    snapshot: dict


@app.get("/api/canvases")
def canvases_list(case_id: int = 1):
    """画布列表（不含快照体，避免大响应）"""
    from .services import book_scope

    with db.read_snapshot():
        if books := book_scope.active:
            books.require_projection(case_id)
            return db.q("select id, name, updated_at from canvases where case_id=? and id=?",
                        [case_id, books.canvas_id])
        return db.q("select id, name, updated_at from canvases where case_id = ? order by updated_at desc",
                    [case_id])


@app.post("/api/canvases/save")
def canvas_save(body: CanvasSaveIn):
    """保存画布：有 id 覆盖更新，无 id 新建"""
    with _case_transaction(body.case_id):
        name = body.name.strip()
        if not name:
            raise HTTPException(400, "画布名称不能为空")
        snap = json.dumps(body.snapshot, ensure_ascii=False)
        if body.canvas_id:
            _require_canvas(body.case_id, body.canvas_id)
            db.x("update canvases set name = ?, snapshot = ?, updated_at = current_timestamp where id = ?",
                 [name, snap, body.canvas_id])
            return {"ok": True, "canvas_id": body.canvas_id, "name": name}
        r = db.q("insert into canvases(case_id, name, snapshot) values (?,?,?) returning id",
                 [body.case_id, name, snap])[0]
        return {"ok": True, "canvas_id": r["id"], "name": name}


@app.post("/api/canvases/from-flows")
def canvas_from_flows(body: CanvasFromFlowsIn):
    """Create a dedicated analysis canvas and its membership as one operation.

    Retries reuse only marked canvases with the exact current flow set. Display
    names are not identifiers; user canvases and modified sets remain untouched.
    The marker contains no IDs, so case-package remapping stays lossless.
    """
    with _case_transaction(body.case_id):
        name = body.name.strip()
        if not name:
            raise HTTPException(400, "画布名称不能为空")
        ids = sorted(_require_flows(body.case_id, body.flow_ids, effective=True))
        _require_graphable(body.case_id, ids)
        if not ids:
            raise HTTPException(400, "请选择需要上图的流水")
        candidates = db.q(
            "select id,name from canvases where case_id=? "
            "and json_extract_string(snapshot, '$.analysisOrigin')='cycle.v1' order by id",
            [body.case_id])
        for candidate in candidates:
            tracked = [row["flow_id"] for row in db.q(
                "select flow_id from tracked_flows where case_id=? and canvas_id=? order by flow_id",
                [body.case_id, candidate["id"]])]
            if tracked == ids:
                return {"ok": True, "canvas_id": candidate["id"], "name": candidate["name"], "added": 0}
        snapshot = {**body.snapshot, "analysisOrigin": "cycle.v1"}
        canvas_id = db.q("insert into canvases(case_id,name,snapshot) values (?,?,?) returning id",
                         [body.case_id, name, json.dumps(snapshot, ensure_ascii=False)])[0]["id"]
        marks = ",".join("?" for _ in ids)
        db.x(f"insert into tracked_flows(case_id,flow_id,canvas_id) "
             f"select ?,id,? from effective_visible_flows where case_id=? and id in ({marks})",
             [body.case_id, canvas_id, body.case_id, *ids])
        return {"ok": True, "canvas_id": canvas_id, "name": name, "added": len(ids)}


@app.get("/api/canvases/{canvas_id}")
def canvas_load(canvas_id: int, case_id: int = 1):
    """调阅画布：返回快照 JSON"""
    from .services import book_scope
    with db.read_snapshot():
        if books := book_scope.active:
            books.require_projection(case_id, canvas_id)
        row = db.q("select id, name, snapshot from canvases where id = ? and case_id = ?",
                   [canvas_id, case_id])
    if not row:
        raise HTTPException(404, "画布不存在", headers={"X-FundsTrace-Canvas-Error": "missing"})
    return {"id": row[0]["id"], "name": row[0]["name"],
            "snapshot": json.loads(row[0]["snapshot"])}


class CanvasCloneIn(BaseModel):
    case_id: int = 1
    from_canvas: int = 0        # 源画布（0 = 默认画布也可另存）
    name: str
    snapshot: dict


@app.post("/api/canvases/clone")
def canvas_clone(body: CanvasCloneIn):
    """把源画布（含默认画布）的上图流水 + 形态另存为一张新画布；源画布保持不变"""
    with _case_transaction(body.case_id):
        _require_canvas(body.case_id, body.from_canvas)
        name = body.name.strip()
        if not name:
            raise HTTPException(400, "画布名称不能为空")
        snap = json.dumps(body.snapshot, ensure_ascii=False)
        r = db.q("insert into canvases(case_id, name, snapshot) values (?,?,?) returning id",
                 [body.case_id, name, snap])[0]
        new_id = r["id"]
        db.x("insert or ignore into tracked_flows(case_id, flow_id, canvas_id) "
             "select case_id, flow_id, ? from tracked_flows where case_id = ? and canvas_id = ?",
             [new_id, body.case_id, body.from_canvas])
        copied = db.q("select count(*) c from tracked_flows where case_id = ? and canvas_id = ?",
                      [body.case_id, new_id])[0]["c"]
        return {"ok": True, "canvas_id": new_id, "name": name, "copied": copied}

@app.post("/api/canvases/rename")
def canvas_rename(body: CanvasRenameIn):
    with _case_transaction(body.case_id):
        if body.canvas_id <= 0:
            raise HTTPException(400, "默认画布不可重命名，请另存为命名画布")
        _require_canvas(body.case_id, body.canvas_id)
        name = body.name.strip()
        if not name:
            raise HTTPException(400, "画布名称不能为空")
        db.x("update canvases set name = ?, updated_at = current_timestamp "
             "where id = ? and case_id = ?", [name, body.canvas_id, body.case_id])
        return {"ok": True}

@app.delete("/api/canvases/{canvas_id}")
def canvas_delete(canvas_id: int, case_id: int = 1,
                  expected_revision: Annotated[Optional[str], Query(pattern=r"^[0-9a-f]{32}$")] = None,
                  membership_digest: Annotated[Optional[str], Query(pattern=r"^[0-9a-f]{64}$")] = None):
    with _case_transaction(case_id):
        if canvas_id <= 0:
            raise HTTPException(400, "默认画布不可删除")
        _require_canvas(case_id, canvas_id)
        # Older clients do not send either field. A bound confirmation must
        # still match both the case facts and this canvas inside the delete.
        if expected_revision is not None or membership_digest is not None:
            from . import analysis_snapshot
            if expected_revision != analysis_snapshot.revision(case_id):
                raise HTTPException(409, "画布依据已更新，请刷新后重新确认删除",
                                    headers={"X-FundsTrace-Canvas-Error": "revision"})
            if membership_digest != trace_review.canvas_membership(case_id, canvas_id):
                raise HTTPException(409, "画布追踪已变更，请刷新后重新确认删除",
                                    headers={"X-FundsTrace-Canvas-Error": "membership"})
        db.x("delete from canvases where id = ? and case_id = ?", [canvas_id, case_id])
        # 画布删除时连同该画布的追踪记录（含未判定的追踪步骤）一起清理
        db.x("delete from tracked_flows where case_id = ? and canvas_id = ?", [case_id, canvas_id])
        db.x("delete from trace_pending where case_id = ? and canvas_id = ?", [case_id, canvas_id])
        db.x("delete from untracked_flows where case_id = ? and canvas_id = ?", [case_id, canvas_id])
        db.x("delete from trace_requests where case_id = ? and canvas_id = ?", [case_id, canvas_id])
        return {"ok": True}

@app.post("/api/focus-nodes/set")
def focus_node_set(body: FocusIn):
    """设置/取消节点重点展示（画布按倍数放大，1~4 倍；on=false 或 scale<=1 取消）"""
    with _case_transaction(body.case_id):
        acct = body.account.strip()
        if not acct:
            raise HTTPException(400, "账号不能为空")
        if body.on and body.scale > 1.0:
            scale = min(4.0, max(1.1, float(body.scale)))
            db.x("insert or replace into focus_nodes(case_id, account, scale) values (?,?,?)",
                 [body.case_id, acct, scale])
            return {"ok": True, "account": acct, "on": True, "scale": scale}
        db.x("delete from focus_nodes where case_id = ? and account = ?", [body.case_id, acct])
        return {"ok": True, "account": acct, "on": False}

@app.post("/api/track")
def track(body: TrackIn):
    with _case_transaction(body.case_id):
        _require_canvas(body.case_id, body.canvas_id)
        from .services import book_scope
        if books := book_scope.active:
            if len(body.flow_ids) != 1:
                raise HTTPException(403,"仅限所选原行")
            books.bind_live(body.case_id, body.canvas_id, body.flow_ids[0])
        ids = _require_flows(body.case_id, body.flow_ids, effective=True)
        # What can be drawn is drawn; records with no account at either end are counted, not drawn (L6).
        undrawable = _undrawable(body.case_id, ids)
        ids = [flow_id for flow_id in ids if flow_id not in undrawable]
        if ids:
            marks = ",".join("?" for _ in ids)
            before = db.q("select count(*) n from tracked_flows where case_id=? and canvas_id=?", [body.case_id, body.canvas_id])[0]["n"]
            db.x(f"insert or ignore into tracked_flows(case_id,flow_id,canvas_id) "
                 f"select ?,id,? from effective_visible_flows where case_id=? and id in ({marks})",
                 [body.case_id, body.canvas_id, body.case_id, *ids])
            from .services import tracing
            tracing.restored(body.case_id, body.canvas_id, ids)
            tracing.affirmed(body.case_id, body.canvas_id, ids)
            tracing.reconsider(body.case_id, body.canvas_id, ids)
            after = db.q("select count(*) n from tracked_flows where case_id=? and canvas_id=?", [body.case_id, body.canvas_id])[0]["n"]
            return {"ok": True, "added": after - before, **_undrawable_note(len(undrawable))}
        return {"ok": True, "added": 0, **_undrawable_note(len(undrawable))}


@app.delete("/api/track")
def untrack(body: TrackIn):
    with _case_transaction(body.case_id):
        _require_canvas(body.case_id, body.canvas_id)
        ids = _require_flows(body.case_id, body.flow_ids)
        if ids:
            marks = ",".join("?" for _ in ids)
            db.x(f"delete from tracked_flows where case_id=? and canvas_id=? and flow_id in ({marks})",
                 [body.case_id, body.canvas_id, *ids])
            # A removal by the user: automatic tracing never puts these back.
            from .services import tracing
            tracing.removed(body.case_id, body.canvas_id, ids)
        return {"ok": True}


@app.put("/api/track/state")
def restore_track_state(body: TrackStateIn):
    """按预期集合原子恢复当前画布追踪；过期历史不得覆盖新的追踪操作。"""
    with _case_transaction(body.case_id):
        from .services import book_scope
        if books := book_scope.active:
            books.bind_live(body.case_id,body.canvas_id)
            if not body.review_token:
                raise HTTPException(403,"需要当前核对卡令牌")
        _require_canvas(body.case_id, body.canvas_id)
        current = {row["flow_id"] for row in db.q(
            "select flow_id from tracked_flows where case_id=? and canvas_id=?",
            [body.case_id, body.canvas_id])}
        if current != set(body.expected_ids):
            raise HTTPException(409, "画布追踪已变更，请刷新后重试", headers={"X-FundsTrace-Canvas-Error": "membership"})
        desired = set(_require_flows(body.case_id, body.desired_ids))
        removed, added = sorted(current - desired), sorted(desired - current)
        review = None
        if body.review_token is not None:
            review = trace_review.verify_selection(body.review_token, body.case_id, body.canvas_id, removed, added)
        _require_flows(body.case_id, added, effective=True)
        undrawable = _undrawable(body.case_id, added)
        added = [flow_id for flow_id in added if flow_id not in undrawable]
        desired -= undrawable
        if removed:
            marks = ",".join("?" for _ in removed)
            db.x(f"delete from tracked_flows where case_id=? and canvas_id=? and flow_id in ({marks})",
                 [body.case_id, body.canvas_id, *removed])
        if added:
            marks = ",".join("?" for _ in added)
            db.x(f"insert into tracked_flows(case_id,flow_id,canvas_id) "
                 f"select ?,id,? from effective_visible_flows where case_id=? and id in ({marks})",
                 [body.case_id, body.canvas_id, body.case_id, *added])
        from .services import tracing
        tracing.removed(body.case_id, body.canvas_id, removed)
        tracing.restored(body.case_id, body.canvas_id, added)
        tracing.affirmed(body.case_id, body.canvas_id, added)
        # Records chosen in the review opened at an anchor are the user's
        # judgment on its step; other records only have steps decided again.
        if review is not None:
            tracing.judged(body.case_id, body.canvas_id, review.anchor_id, added)
        tracing.reconsider(body.case_id, body.canvas_id, added)
        return {"ok": True, "tracked_ids": sorted(desired), **_undrawable_note(len(undrawable))}


@app.delete("/api/graph")
def clear_graph(case_id: int, canvas_id: int = 0):
    """清空图谱：只清当前画布的追踪（不影响其他画布）"""
    with _case_transaction(case_id):
        _require_canvas(case_id, canvas_id)
        from .services import tracing
        tracing.removed(case_id, canvas_id, [row["flow_id"] for row in db.q(
            "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])])
        db.x("delete from tracked_flows where case_id = ? and canvas_id = ?", [case_id, canvas_id])
        db.x("delete from trace_pending where case_id = ? and canvas_id = ?", [case_id, canvas_id])
        db.x("delete from trace_requests where case_id = ? and canvas_id = ?", [case_id, canvas_id])
        return {"ok": True}

class BulkTrackIn(BaseModel):
    case_id: int
    flow_ids: List[int]     # 用户勾选的锚点流水
    direction: str          # source=追踪资金来源 / target=追踪资金去向
    x: int = 5              # 每笔锚点取最近 X 笔
    canvas_id: int = 0
    expected_ids: Optional[List[int]] = None


@app.post("/api/track/bulk")
def track_bulk(body: BulkTrackIn):
    """批量追踪（本笔交易一并上图）：
    - direction=target 资金去向：看【收款方】(必须是主账号)在锚点之后转出的钱 → 收款方视角
    - direction=source 资金来源：看【付款方】(必须是主账号)在锚点之前收到的钱 → 付款方视角
    对应方不是主账号 → 该锚点拒绝追踪并在 skipped 中说明（本笔仍上图）。"""
    with _case_transaction(body.case_id):
        _require_canvas(body.case_id, body.canvas_id)
        if body.expected_ids is not None:
            current = {row["flow_id"] for row in db.q(
                "select flow_id from tracked_flows where case_id=? and canvas_id=?",
                [body.case_id, body.canvas_id])}
            if current != set(body.expected_ids):
                raise HTTPException(409, "画布追踪已变更，请刷新后重试", headers={"X-FundsTrace-Canvas-Error": "membership"})
        _require_flows(body.case_id, body.flow_ids, effective=True)
        from . import source_ledger
        if source_ledger.information(body.case_id, body.flow_ids):
            raise HTTPException(422, "来源记账的资金影响未确定或已抵销，请使用上图查看来源关系；不能据此追踪资金来源去向")
        if not body.flow_ids:
            raise HTTPException(404, "未找到所选流水")
        if body.direction not in ("source", "target"):
            raise HTTPException(400, "direction 应为 source 或 target")
        x = max(1, min(50, body.x))
        id_str = ",".join(str(int(i)) for i in body.flow_ids)
        anchors = db.q(f"select *,cast(trade_time as varchar) _precise_time from effective_flows where case_id = ? and id in ({id_str})", [body.case_id])
        for row in anchors:
            precise = row.pop("_precise_time")
            row["trade_time"] = row.get("trade_time_original") or precise
        if not anchors:
            raise HTTPException(404, "未找到所选流水")
        # Anchors with no account at either end are not traced, only counted (L6).
        undrawable = _undrawable(body.case_id, [row["id"] for row in anchors])
        anchors = [row for row in anchors if row["id"] not in undrawable]
        mains = {r["account"] for r in db.q("select account from effective_main_accounts where case_id = ?",
                                            [body.case_id])}

        destination = None
        if body.direction == "target" and x == 1 and decisions.product_cards(app.state):
            from .services import trial_pair_comparison

            destination = trial_pair_comparison.recorded_destination(body.case_id, {row["id"] for row in anchors})
            if destination:
                _require_graphable(body.case_id, [int(destination["debit"]["id"])])

        pick_ids = set()
        detail = []
        skipped_main = []
        # Each main account's step is decided first; the proven ones are then
        # checked against their originals in one pass before any is drawn (F31, F32).
        from . import ledger_navigation
        from .services import tracing
        steps = {}
        for f in anchors if destination is None else ():
            acct = f["payer_account"] if body.direction == "source" else f["payee_account"]
            if acct in mains:
                navigation = ledger_navigation.neighbors(body.case_id, acct, f, body.direction, x)
                steps[f["id"]] = (navigation, tracing.decide(body.case_id, acct, f, body.direction, canvas_id=body.canvas_id))
        steps = {key: (navigation, decision) for (key, (navigation, _)), decision
                 in zip(steps.items(), tracing.adopt(body.case_id, [decision for _, decision in steps.values()], list(steps)))}
        for f in anchors:
            if body.direction == "source":
                # 资金来源：付款方（必须是主账号）在锚点【之前】收到的钱
                acct = f["payer_account"]
                acct_label = "付款方"
            else:
                # 资金去向：收款方（必须是主账号）在锚点【之后】转出的钱
                acct = f["payee_account"]
                acct_label = "收款方"
            picked = 0
            rows = []
            navigation = {"status": "not_main", "reasons": []}
            decision = None
            if destination:
                acct = destination["receiver_account"]
                target = int(destination["debit"]["id"])
                rows = [{"id": target}]
                pick_ids.add(target)
                picked = 1
                navigation = {"status": "recorded_next_spend", "reasons": []}
            elif acct in mains:
                # Only a destination the rule proves is drawn (F31, P4); an
                # undecided step draws nothing and marks its anchor for review.
                navigation, decision = steps[f["id"]]
                tracing.record(body.case_id, body.canvas_id, f["id"], body.direction, decision, navigation["rows"])
                tracing.requested(body.case_id, body.canvas_id, f["id"], body.direction, decision)
                rows = decision["rows"]
                for r in rows:
                    pick_ids.add(r["id"])
                picked = len(rows)
            else:
                skipped_main.append({"anchor_id": f["id"], "account": acct, "kind": acct_label})
            detail.append({
                "anchor_id": f["id"],
                "anchor_time": f["trade_time"],
                "account": acct,
                "counter_kind": "in" if body.direction == "source" else "out",
                "picked": picked,
                "picked_ids": [str(row["id"]) for row in rows],
                "is_main": acct in mains,
                "ordering": {key: navigation[key] for key in ("status", "reasons")},
            })
            if decision is not None:
                # The nearest candidates the ledger orders, and the rule's answer on them.
                detail[-1]["candidate_ids"] = [str(row["id"]) for row in navigation["rows"]]
                detail[-1]["decision"] = {key: decision[key] for key in ("status", "rule", "note") if decision.get(key)}
                detail[-1]["decision"].setdefault("rule", None)
            if not picked:
                # Why nothing extends this anchor (F28): not a main account, an
                # undecided step (F31), the ledger cannot say (ordering.reasons)
                # or no record on that side.
                detail[-1]["reason"] = ("not_main" if navigation["status"] == "not_main" else
                                        "pending" if decision is not None and decision["status"] == "pending" else
                                        "undetermined" if navigation["reasons"] else "no_candidates")
                if detail[-1]["reason"] == "pending":
                    # Where the dot is: the anchor's edge, or its own subtotal
                    # line when it has no counterparty (Mid 4).
                    on = _terminal_dots("select * from effective_flows where case_id=?", [body.case_id], [f["id"]])
                    detail[-1]["dot"] = {"on": "subtotal", **on[str(f["id"])]} if on else {"on": "edge"}
            if acct in mains and destination is None:
                # The conditional principal reads the candidates the ledger
                # orders, drawn or not; drawing does not change the shares.
                from . import principal_evidence
                detail[-1]["principal"] = principal_evidence.tracking_result(
                    body.case_id, acct, f, navigation["rows"], body.direction)
            pick_ids.add(f["id"])   # 锚点本身（本笔交易）也上图

        if pick_ids:
            from .services import tracing
            tracing.restored(body.case_id, body.canvas_id, pick_ids)
            ids2 = ",".join(str(i) for i in pick_ids)
            db.x(f"insert or ignore into tracked_flows(case_id, flow_id, canvas_id) "
                 f"select ?, f.id, ? from effective_flows f where f.case_id = ? and f.id in ({ids2}) and {_DRAWABLE}",
                 [body.case_id, body.canvas_id, body.case_id])
            tracing.reconsider(body.case_id, body.canvas_id, pick_ids, skip=[row["id"] for row in anchors])
        tracked_ids = [row["flow_id"] for row in db.q(
            "select flow_id from tracked_flows where case_id=? and canvas_id=? order by flow_id",
            [body.case_id, body.canvas_id])]
        result = {"ok": True, "tracked": len(pick_ids), "anchors": len(anchors),
                  "detail": detail, "skipped_not_main": skipped_main, "tracked_ids": tracked_ids,
                  **({"recorded_destination": destination} if destination else {}), **_undrawable_note(len(undrawable))}
        reviews = []
        if body.direction == "target" and decisions.runtime_present(app.state):
            from .services.decisions import trace_route
            reviews = trace_route.issue(body.case_id, body.canvas_id, detail)
    if reviews and body.expected_ids is not None:
        # The canvas editor first validates its tracked_ids against the
        # graph. A fast local answer must not race that initial read.
        result["trace_reviews"] = reviews
    elif reviews:
        by_anchor = {str(item["anchor_id"]): item for item in detail}
        for item in reviews:
            if check := trace_route.schedule(app, body.case_id, body.canvas_id, int(item["anchor_id"]),
                                             expected=item["ticket"]):
                by_anchor[item["anchor_id"]]["model_check"] = check
    return result


class TraceReviewTicket(BaseModel):
    anchor_id: int = Field(gt=0, lt=2**63)
    ticket: str = Field(pattern=r"^[0-9a-f]{64}$")


class TrackReviewIn(BaseModel):
    case_id: int
    canvas_id: int = 0
    trace_reviews: list[TraceReviewTicket]


@app.post("/api/track/review")
def track_review(body: TrackReviewIn):
    """After the canvas editor confirmed the bulk write, start only its still-live questions."""
    from .services.decisions import trace_route
    with db._lock:
        require_case(body.case_id)
        _require_canvas(body.case_id, body.canvas_id)
    checks = []
    if decisions.runtime_present(app.state):
        for item in body.trace_reviews:
            if check := trace_route.schedule(app, body.case_id, body.canvas_id, item.anchor_id, expected=item.ticket):
                checks.append(check)
    return {"ok": True, "checks": checks}


@app.delete("/api/track/review")
def revoke_track_review(body: TrackReviewIn):
    """End in-flight review authority without altering any user decision or tracked row."""
    from .services.decisions import trace_route
    with _case_transaction(body.case_id):
        _require_canvas(body.case_id, body.canvas_id)
        trace_route.revoke(body.case_id, body.canvas_id, body.trace_reviews)
    return {"ok": True}


@app.post("/api/track/refresh")
def track_refresh(body: CaseIdIn):
    """Decide the case's traced steps and dots again when they wait for it (another rule, or a failed re-decision)."""
    from .services import tracing
    with _case_transaction(body.case_id):
        waiting = tracing.needs_refresh(body.case_id)
    # Chunk by chunk, each in its own transaction (Mid 1 of the review of 2a9c0a7).
    # A refresh under way (in the background) is waited for at most 20 seconds; the page asks again later.
    current = tracing.refresh(body.case_id, wait=tracing.REFRESH_WAIT) if waiting else True
    # Automatically drawn steps this or a background refresh took off the canvas, said once (Mid 1).
    withdrawn = tracing.take_withdrawn(body.case_id)
    return {"ok": True, "trace_stale": not current, **({"trace_withdrawn": {"steps": withdrawn}} if withdrawn else {})}


@app.get("/api/context/{flow_id}")
def context(flow_id: int, x: int = Query(5, ge=1, le=50), side: str = "payee", case_id: int = 1,
            review: bool = False, canvas_id: int = 0,
            previous_review: str | None = Header(None, alias="X-FundsTrace-Review", pattern=r"^[0-9a-f]{32}$")):
    with db._lock:
        from .services import book_scope
        if books := book_scope.active:
            books.bind_live(case_id, canvas_id, flow_id)
        if review:
            _require_canvas(case_id, canvas_id)
        value = _context(flow_id, x, side, case_id, for_review=review)
        if not review:
            return value
        card = trace_review.read(case_id, canvas_id, flow_id, x, value, _context,
                                 product=decisions.product_cards(app.state))
        if decisions.runtime_present(app.state):
            from .services.decisions import card_queue
            if previous_review is None and card_queue.apply_pair_rule(case_id, canvas_id, flow_id, card):
                trace_review.revoke(card["review"]["token"], case_id, canvas_id)
                value = _context(flow_id, x, side, case_id, for_review=True)
                card = trace_review.read(case_id, canvas_id, flow_id, x, value, _context, product=True)
        if previous_review is not None:
            # Only a receipt of this very review can bridge a revision change.
            if receipt := trace_review.pair_receipt(previous_review, case_id, canvas_id, flow_id, card):
                card["review"]["pair_check_receipt"] = receipt
            else:
                try:
                    trace_review._require(previous_review, case_id, canvas_id, anchor_id=flow_id)
                except HTTPException:
                    trace_review.revoke(card["review"]["token"], case_id, canvas_id)
                    raise
        if decisions.runtime_present(app.state):
            from .services.decisions import trace_route
            # Bind both questions to the same live card before a fast answer can
            # change the revision. The existing single status follows the pair first.
            polling = previous_review is not None
            pair = card_queue.pairing(app, case_id, canvas_id, flow_id, card, check_only=polling)
            route = trace_route.schedule(app, case_id, canvas_id, flow_id, card, check_only=polling)
            if check := pair or route:
                card["review"]["model_check"] = check
            if pair and route:
                card["review"]["model_checks"] = [pair, route]
    if previous_review is not None:
        return card
    scope = getattr(app.state, "desktop_official_trace_scope", None)
    if scope is not None and (trial := scope.run(case_id, canvas_id, flow_id, card)) is not None:
        card["review"]["local_next_outflow_trial"] = trial
    pair_scope = getattr(app.state, "desktop_official_pair_scope", None)
    if pair_scope is not None and (trial := pair_scope.run(case_id, canvas_id, flow_id, card)) is not None:
        card["review"]["local_pair_selection_trial"] = trial
    return card


class EdgeReviewIn(BaseModel):
    case_id: int
    canvas_id: int = 0
    source: str = Field(min_length=1, max_length=512)
    target: str = Field(min_length=1, max_length=512)
    forward_ids: list[Annotated[int, Field(gt=0, lt=2**63)]] = Field(min_length=1, max_length=1024)
    reverse_ids: list[Annotated[int, Field(gt=0, lt=2**63)]] = Field(default_factory=list, max_length=1024)
    analysis_revision: str = Field(pattern=r"^[0-9a-f]{32}$")
    membership_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


@app.post("/api/context/edge")
def context_edge(body: EdgeReviewIn):
    with db._lock:
        _require_canvas(body.case_id, body.canvas_id)
        return trace_review.edge(body, _context, product=decisions.product_cards(app.state))


class ContextSummaryIn(BaseModel):
    case_id: int
    canvas_id: int = 0
    flow_ids: list[Annotated[int, Field(gt=0, lt=2**63)]] = Field(max_length=2548)


@app.post("/api/context/summary")
def context_summary(body: ContextSummaryIn,
                    review_token: str = Header(alias="X-FundsTrace-Review", pattern=r"^[0-9a-f]{32}$")):
    with db._lock:
        return trace_review.summary(review_token, body.case_id, body.canvas_id, body.flow_ids)


@app.get("/api/context/{anchor_id}/record/{flow_id}")
def context_record(anchor_id: int, flow_id: int, case_id: int, canvas_id: int = 0,
                   check_only: bool = False,
                   review_token: str = Header(alias="X-FundsTrace-Review", pattern=r"^[0-9a-f]{32}$")):
    # Direct opens and legacy check_only polls both read the original.
    # Identifier columns are checked by rules or an explicit /verify request.
    result = trace_review.original(case_id, canvas_id, anchor_id, flow_id, review_token,
                                   product=decisions.product_cards(app.state))
    from . import source_ledger
    with db.read_lock():
        note = source_ledger.direction_question_note(case_id, flow_id)
    if note:
        # The yellow dot of an undecided direction opens this explanation.
        result["message"] = note + (" " + result["message"] if result.get("message") else "")
    return result


class ContextCitationIn(BaseModel):
    source_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parser_version: str = Field(min_length=1, max_length=128)
    member_path: str = Field(min_length=1, max_length=4096)
    source_row: int = Field(strict=True, gt=0, lt=2**63)
    header_row: int = Field(strict=True, gt=0, lt=2**63)
    column: int = Field(strict=True, gt=0, le=table_import.MAX_COLUMNS)


class ContextCounterpartyCitationIn(BaseModel):
    case_id: int = Field(gt=0, lt=2**63)
    canvas_id: int = Field(default=0, ge=0, lt=2**63)
    analysis_revision: str = Field(pattern=r"^[0-9a-f]{32}$")
    candidate: Literal["account", "card"]
    citation: ContextCitationIn


@app.post("/api/context/{anchor_id}/record/{flow_id}/verify")
def verify_context_counterparty_column(anchor_id: int, flow_id: int, body: ContextCounterpartyCitationIn,
                                       review_token: str = Header(alias="X-FundsTrace-Review", pattern=r"^[0-9a-f]{32}$")):
    return _legacy_import_result(
        trace_review.verify_counterparty_column,
        body.case_id, body.canvas_id, anchor_id, flow_id, review_token, body.analysis_revision,
        body.candidate, body.citation.model_dump(),
    )


@app.delete("/api/context/review")
def close_context_review(case_id: int, canvas_id: int = 0,
                         review_token: str = Header(alias="X-FundsTrace-Review", pattern=r"^[0-9a-f]{32}$")):
    with db._lock:
        trace_review.revoke(review_token, case_id, canvas_id)
    return {"ok": True}


def _context(flow_id, x, side, case_id, *, for_review=False):
    """某笔流水的交易对手在该账户流水中、位于本笔前后各 X 笔的流水（限当前案件）"""
    f = db.q("select *,cast(trade_time as varchar) _precise_time from effective_visible_flows where id = ? and case_id = ?", [flow_id, case_id])
    if not f:
        raise HTTPException(404, "流水不存在")
    f = f[0]
    from . import source_ledger
    source_ledger.decorate(case_id, [f])
    precise = f.pop("_precise_time")
    f["trade_time"] = f.get("trade_time_original") or precise
    if (for_review or f.get("source_ledger")) and not f.get(("payer" if side == "payer" else "payee") + "_account"):
        side = "payer" if f["payer_account"] else "payee"
    if side == "payer":
        acct = f["payer_account"]
    else:
        side = "payee"
        acct = f["payee_account"]
    if not acct:
        raise HTTPException(422, "该侧账号缺失，无法定位账户流水；原交易仍保留在明细中")
    from . import ledger_navigation
    own = ledger_navigation.own_anchor(case_id, acct, f)
    window = ledger_navigation.context_window(case_id, acct, (own or f) if for_review else f, x, own_entry=own)
    rows = window["rows"]
    source_ledger.decorate(case_id, rows)
    for row in rows:
        row["dir"] = "out" if row["payer_account"] == acct else "in"
        row["book"] = "self" if row["self_account"] == acct else "counter" if row["self_account"] else ""
        if for_review and (not own or row["book"] != "self") and row.get("context_relation") in {"before", "after"}:
            row["context_relation"] = "unordered"
    result = {"anchor": f, "side": side, "account": acct, **window}
    from . import analysis_snapshot
    result["analysis_revision"] = analysis_snapshot.revision(case_id)
    result["display_account"] = f.get(side + "_display_account") or acct
    from . import event_resolution
    members = {row["flow_id"]: row for row in event_resolution.members(case_id, [f["id"], *(row["id"] for row in rows)])}
    for row in [f, *rows]:
        member = members.get(str(row["id"]), {})
        row["event_state"] = member.get("status", "unknown")
        row["event_id"] = member.get("event_id") if member.get("status") == "confirmed" else None
        row["context_group"] = "event:" + row["event_id"] if row["event_id"] else "record:" + str(row["id"])
    if for_review:
        return {**result, "_own_entry": own}
    displays = {}
    for row in rows:
        for role in ("payer","payee"):
            displays[row[role + "_account"]] = row.get(role + "_display_account") or row[role + "_account"]
        row["counter_display_account"] = row[("payer" if row["dir"] == "in" else "payee") + "_display_account"]
    financial_rows = [row for row in rows if not row.get("source_ledger")]
    # Score counterparties on canonical facts: both own-ledger records of one
    # transfer count once, as everywhere else.
    from . import funds_projection
    canonical_rows, result["funds"] = funds_projection.from_rows(case_id, financial_rows)
    # The projection orders by ID; scoring takes the first record in time order.
    position = {str(row["id"]): index for index, row in enumerate(financial_rows)}
    canonical_rows.sort(key=lambda row: position.get(str(row["id"]), len(position)))
    result["suggestions"] = _suggest_counterparties(canonical_rows, f) if not f.get("source_ledger") else {}
    observed_by_id = {str(row["id"]): row for row in rows}
    for items in result["suggestions"].values():
        if isinstance(items,list):
            for item in items:
                if isinstance(item,dict) and item.get("account") in displays:
                    item["display_account"] = displays[item["account"]]
                if isinstance(item, dict) and "ids" in item:
                    _, funds = funds_projection.from_rows(case_id, [observed_by_id[str(key)] for key in item["ids"]])
                    item.update(observation_count=item["cnt"], observation_total=item["total"],
                                metric_basis="observation_clue", funds=funds, **funds_projection.public_fields(funds))
    from . import principal_evidence
    if f.get("source_ledger"):
        result["principal"] = {"status": "unknown", "currency": f["currency"], "targets": [], "condition_basis": "source_evidence",
            "assessment": [{"condition": "economic_effect", "status": "unknown", "kind": "missing_evidence", "source_ids": [],
                            "message": "本笔为来源记账记录，资金影响未确定或已抵销，不用于本金归因"}]}
        return result
    result["principal"] = principal_evidence.context_result(case_id, acct, f, financial_rows, own_entry=own)
    if side == "payer":
        from . import ledger_navigation
        candidates = ledger_navigation.neighbors(case_id, acct, f, "source", x, own_entry=own)
        visible = {str(row["id"]) for row in rows}
        result["principal"] = principal_evidence.tracking_result(case_id, acct, f,
            [row for row in candidates["rows"] if str(row["id"]) in visible], "source", own_entry=own)
    return result


def _fmt_minutes(m):
    if m < 1:
        return "1 分钟内"
    if m < 60:
        return f"{int(m)} 分钟"
    if m < 1440:
        return f"{m / 60:.1f} 小时"
    return f"{m / 1440:.1f} 天"


def _tscore(dt_min):
    """时间紧邻性得分：快进快出的核心信号"""
    if dt_min <= 2:
        return 30
    if dt_min <= 10:
        return 25
    if dt_min <= 60:
        return 18
    if dt_min <= 360:
        return 10
    if dt_min <= 1440:
        return 5
    return 0


def _ascore(ratio):
    """金额匹配度得分：等额/近似额最高"""
    if amt_is_close(ratio, money_decimal("0.90"), money_decimal("1.10")):
        return 30
    if money_decimal("0.50") <= ratio < money_decimal("0.90") or money_decimal("1.10") < ratio <= money_decimal("1.50"):
        return 20
    if money_decimal("0.30") <= ratio < money_decimal("0.50"):
        return 12
    return 5


def amt_is_close(ratio, lo, hi):
    return lo <= ratio <= hi


def _suggest_counterparties(rows, anchor, *, limit=3):
    """在前后 X 笔候选中，按启发式规则推荐疑似来源 / 去向对手（可解释评分）"""
    try:
        at = _dt.fromisoformat(anchor["trade_time"])
    except (TypeError, ValueError):
        return {"sources": [], "targets": []}
    amt = money_decimal(anchor["amount"] or "0")

    groups, times = {}, {}
    for r in rows:
        if r["id"] == anchor["id"] or r.get("context_relation") == "unordered" or transaction_time.basis(r) != transaction_time.basis(anchor):
            continue
        try:
            times[r["id"]] = _dt.fromisoformat(r["trade_time"])
        except (TypeError, ValueError):
            continue
        if (r.get("currency") or "") != (anchor.get("currency") or ""):
            continue
        if r["dir"] == "in":       # 对手转入本方账户 → 对手是付款方
            acct, name = r["payer_account"], r["payer_name"]
        else:                       # 本方转出 → 对手是收款方
            acct, name = r["payee_account"], r["payee_name"]
        if not acct:
            continue
        g = groups.setdefault(acct, {"account": acct, "name": name or "", "flows": []})
        g["flows"].append(r)

    def build(g, kind):
        """kind='source'：锚点之前的转入；kind='target'：锚点之后的转出"""
        rel = "in" if kind == "source" else "out"
        fs = [f for f in g["flows"] if f["dir"] == rel]
        if not fs:
            return None
        if kind == "source":
            fs = [f for f in fs if f.get("context_relation") == "before" or not f.get("context_relation") and times[f["id"]] < at]
        else:
            fs = [f for f in fs if f.get("context_relation") == "after" or not f.get("context_relation") and times[f["id"]] > at]
        if not fs:
            return None
        ids = [f["id"] for f in fs]
        total = sum((money_decimal(f["amount"] or "0") for f in fs), money_decimal("0"))
        n = len(fs)
        ratio = (total / amt) if amt else 0
        dt_min = min(abs((times[f["id"]] - at).total_seconds()) for f in fs) / 60
        score = 40 + _tscore(dt_min) + _ascore(ratio)
        reasons = []
        tags = []
        first = fs[0]["trade_time"]
        if n >= 2 and amt and money_decimal("0.80") <= ratio <= money_decimal("1.05"):
            tags.append("疑似拆分转移")
            score += 15
            reasons.append(f"{n} 笔合计 {money_display(total)} {anchor.get('currency') or '未标注币种'} ≈ 锚点金额的 {ratio:.0%}")
        elif amt and money_decimal("0.90") <= ratio <= money_decimal("1.10"):
            reasons.append(f"金额 {money_display(total)} 与锚点（{money_display(amt)}）基本一致")
        else:
            reasons.append(f"{'转入' if kind == 'source' else '转出'} {money_display(total)} {anchor.get('currency') or '未标注币种'}" +
                           (f"（锚点的 {ratio:.0%}）" if amt else ""))
        reasons.insert(0, f"距锚点 {_fmt_minutes(dt_min)}")
        # 快进快出：本账户在锚点附近既有转入又有转出
        other = [f for f in g["flows"] if f["dir"] != rel]
        if other:
            o_dt = min(abs((times[f["id"]] - at).total_seconds()) for f in other) / 60
            if o_dt <= 60:
                tags.append("疑似过账")
                score += 10
        # 方向纯度
        opp = len([f for f in g["flows"] if f["dir"] != rel])
        if opp == 0:
            score += 5
        elif opp > n:
            score -= 15
        return {"account": g["account"], "name": g["name"], "score": min(100, score),
                "cnt": n, "total": total, "currency": anchor.get("currency") or "", "ids": ids,
                "first_time": first, "reasons": reasons, "tags": tags}

    sources, targets = [], []
    for g in groups.values():
        s = build(g, "source")
        if s:
            sources.append(s)
        t = build(g, "target")
        if t:
            targets.append(t)
    # 组合金额线索：对手分组可能交错发生，不能称为逐笔时序前缀。
    for kind, lst in (("source", sources), ("target", targets)):
        if amt and len(lst) >= 2:
            acc, picked = money_decimal("0"), []
            for x in sorted(lst, key=lambda i: i["first_time"]):
                acc += x["total"]
                picked.append(x)
                r_acc = acc / amt
                if money_decimal("0.85") <= r_acc <= money_decimal("1.05"):
                    tag = ("其中 {} 个来源合计 ≈ 锚点金额的 {:.0%}，仅为归集金额组合线索".format(len(picked), r_acc) if kind == "source"
                           else "其中 {} 个去向合计 ≈ 锚点金额的 {:.0%}，仅为分散金额组合线索".format(len(picked), r_acc))
                    for y in picked:
                        if tag not in y["tags"]:
                            y["tags"].append(tag)
                            y["score"] = min(100, y["score"] + 12)
                    break
                if r_acc > money_decimal("1.05"):
                    break
    sources.sort(key=lambda x: -x["score"])
    targets.sort(key=lambda x: -x["score"])
    return db.clean({"sources": sources[:limit], "targets": targets[:limit]})


# ---------------- 账号身份证 ----------------

_ID_RE = re.compile(r"^\d{15}$|^\d{17}[0-9Xx]$")


def _norm_acct(v) -> str:
    """账号规范化：Excel 数值列防科学计数法/丢 .0"""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    s = str(v).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


class AccountIdIn(BaseModel):
    case_id: int = 1
    account: str
    id_no: str = ""


def _metadata_subject_keys(case_id, account):
    """Keys covered by this explicit user edit under current unique evidence."""
    return sorted({account, *(row["raw_account"] for row in db.q_raw(
        "select raw_account from effective_account_subjects where case_id=? and account=?", [case_id, account]))})


@app.post("/api/account-ids/set")
def account_id_set(body: AccountIdIn):
    """设置/清除单个账号的身份证号（图谱抽屉编辑用）"""
    with _case_transaction(body.case_id):
        acct = body.account.strip()
        idno = body.id_no.strip().replace(" ", "").upper()
        if not acct:
            raise HTTPException(400, "账号不能为空")
        if idno and not _ID_RE.match(idno):
            raise HTTPException(400, "身份证号格式不正确（应为 15 位或 18 位）")
        subjects = _metadata_subject_keys(body.case_id, acct)
        db.x("delete from account_ids where case_id=? and account in (select unnest(?::varchar[]))", [body.case_id, subjects])
        if idno:
            db.x("insert or replace into account_ids(case_id, account, id_no) values (?,?,?)",
                 [body.case_id, acct, idno])
            return {"ok": True, "account": acct, "id_no": idno}
        return {"ok": True, "account": acct, "cleared": True}

@app.get("/api/account-ids/list")
def account_ids_list(case_id: int = 1):
    return db.q("select account, id_no, updated_at from account_ids where case_id = ? order by updated_at desc",
                [case_id])


@app.get("/api/account-ids/template")
def account_ids_template():
    """下载账号-身份证对照表导入模板（卡号必填、身份证号必填、户名选填）"""
    df = pd.DataFrame({
        "卡号": ["SYN-A", "SYN-B"],
        "户名": ["合成用户甲", "合成用户乙"],
        "身份证号": ["SYN-ID-REPLACE-LOCALLY", "SYN-ID-REPLACE-LOCALLY"],
    })
    buf = io.BytesIO()
    df.to_excel(buf, index=False, sheet_name="账号身份证对照表")
    fname = urllib.parse.quote("账号身份证对照表模板.xlsx")
    return Response(buf.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"})


@app.post("/api/account-ids/import")
async def account_ids_import(case_id: int = Form(...), file: UploadFile = File(...)):
    """批量导入账号-身份证对照表（xlsx/csv，自动识别「账号」「身份证」列）"""
    require_case(case_id)
    suffix = Path(file.filename or "").suffix.lower() or ".csv"
    if suffix == ".xls":
        raise HTTPException(400, "旧版 .xls 请另存为 .xlsx 后导入")
    content = await file.read(importer.ID_TABLE_MAX_BYTES + 1)
    if len(content) > importer.ID_TABLE_MAX_BYTES:
        raise HTTPException(400, "账号身份证表不能超过 16MiB")
    try:
        upload_dir = db.DATA_DIR / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".identity-", dir=upload_dir) as tmp:
            path = Path(tmp) / f"identities{suffix}"
            path.write_bytes(content)
            pairs = importer.read_id_table(path)
        rows, invalid, empty = [], 0, 0
        seen = set()
        for acct, idno in pairs:
            acct = _norm_acct(acct)
            idno = str(idno or "").strip().replace(" ", "").upper()
            if idno.lower() in ("nan", "none", ""):
                continue
            if not acct:
                empty += 1
                continue
            if not _ID_RE.match(idno):
                invalid += 1
                continue
            if acct in seen:
                continue
            seen.add(acct)
            rows.append((case_id, acct, idno))
        with _case_transaction(case_id):
            if rows:
                db.executemany("insert or replace into account_ids(case_id, account, id_no) values (?,?,?)", rows)
        return {"ok": True, "imported": len(rows), "invalid": invalid, "blank_account": empty}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, f"解析失败：{e}")


# ---------------- 账号照片（节点头像） ----------------

_PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
MAX_PHOTO_BYTES = 8 * 1024 * 1024


def _photo_dir(case_id: int) -> Path:
    d = db.DATA_DIR / "photos" / f"c{case_id}"
    return d


@contextmanager
def _photo_transaction(case_id):
    """Keep a filesystem backup until the matching database change commits."""
    with db._lock, tempfile.TemporaryDirectory(prefix="funds-trace-photo-") as tmp:
        directory = _photo_dir(case_id)
        backup = Path(tmp) / "photos"
        had_photos = False
        prepared = False
        try:
            with _case_transaction(case_id):
                if directory.exists():
                    shutil.copytree(directory, backup)
                    had_photos = True
                prepared = True
                yield directory
        except BaseException:
            # A failed backup has not authorized any mutation of the source.
            if prepared:
                if directory.exists():
                    shutil.rmtree(directory)
                if had_photos:
                    shutil.copytree(backup, directory)
            raise


def _photo_hash(account: str) -> str:
    import hashlib
    return hashlib.md5(account.encode("utf-8")).hexdigest()[:16]


def _circle_avatar(src: bytes, ring: str, cx: float = 0.5, cy: float = 0.5, r: float = 0.5) -> bytes:
    """按裁剪参数（中心 cx/cy、半径比例 r，均为相对原图宽高的 0~1 值）取方框 →
    圆形 → 按角色描边，输出 144px PNG（透明四角）"""
    from PIL import Image, ImageDraw
    img = Image.open(io.BytesIO(src)).convert("RGBA")
    w, h = img.size
    side = max(8, min(int(2 * r * min(w, h)), 4 * min(w, h)))
    x0 = int(cx * w - side / 2)
    y0 = int(cy * h - side / 2)
    img = img.crop((x0, y0, x0 + side, y0 + side))
    img = img.resize((144, 144), Image.LANCZOS)
    mask = Image.new("L", (144, 144), 0)
    ImageDraw.Draw(mask).ellipse((2, 2, 142, 142), fill=255)
    img.putalpha(mask)
    ImageDraw.Draw(img).ellipse((2, 2, 142, 142), outline=ring + "ff", width=5)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


@app.post("/api/account-photos/set")
async def account_photo_set(case_id: int = Form(...), account: str = Form(...),
                            file: UploadFile = File(...),
                            crop_cx: float = Form(0.5), crop_cy: float = Form(0.5),
                            crop_r: float = Form(0.5)):
    """上传节点照片（存原图与裁剪参数，展示时按需生成圆形头像）"""
    require_case(case_id)
    acct = account.strip()
    if not acct:
        raise HTTPException(400, "账号不能为空")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in _PHOTO_EXTS:
        raise HTTPException(400, "仅支持 jpg/png/webp/bmp 图片")
    content = await file.read(MAX_PHOTO_BYTES + 1)
    if len(content) > MAX_PHOTO_BYTES:
        raise HTTPException(400, "图片不能超过 8MB")
    from PIL import Image
    try:
        with Image.open(io.BytesIO(content)) as img:
            if Image.MAX_IMAGE_PIXELS is not None and img.width * img.height > Image.MAX_IMAGE_PIXELS:
                raise ValueError("Image pixel budget exceeded")
            img.verify()
    except Exception:
        raise HTTPException(400, "图片文件无效")
    crop_cx = min(1.0, max(0.0, crop_cx))
    crop_cy = min(1.0, max(0.0, crop_cy))
    crop_r = min(1.0, max(0.05, crop_r))
    h = _photo_hash(acct)
    with _photo_transaction(case_id) as directory:
        directory.mkdir(parents=True, exist_ok=True)
        subjects = _metadata_subject_keys(case_id, acct)
        for subject in subjects:
            for old in directory.glob(f"{_photo_hash(subject)}.*"):
                old.unlink()
        db.x("delete from account_photos where case_id=? and account in (select unnest(?::varchar[]))", [case_id, subjects])
        orig = directory / f"{h}.orig{ext}"
        orig.write_bytes(content)
        db.x("insert or replace into account_photos(case_id, account, fname, crop_cx, crop_cy, crop_r) "
             "values (?,?,?,?,?,?)", [case_id, acct, orig.name, crop_cx, crop_cy, crop_r])
    return {"ok": True, "account": acct}


@app.post("/api/account-photos/clear")
def account_photo_clear(body: AccountIdIn):
    acct = body.account.strip()
    if not acct:
        raise HTTPException(400, "账号不能为空")
    with _photo_transaction(body.case_id) as directory:
        subjects = _metadata_subject_keys(body.case_id, acct)
        for subject in subjects:
            for old in directory.glob(f"{_photo_hash(subject)}.*"):
                old.unlink()
        db.x("delete from account_photos where case_id=? and account in (select unnest(?::varchar[]))", [body.case_id, subjects])
    return {"ok": True, "cleared": True}


@app.get("/api/account-photos/orig")
def account_photo_orig(case_id: int, account: str):
    """原图（重新裁剪用）"""
    with _case_transaction(case_id):
        row = db.q("select fname from effective_account_photos where case_id = ? and account = ?",
                   [case_id, account])
        if not row:
            raise HTTPException(404, "无照片")
        if not photo_name(row[0]["fname"]):
            raise HTTPException(409, "照片文件名无效")
        p = _photo_dir(case_id) / row[0]["fname"]
        if not p.exists():
            raise HTTPException(404, "照片文件缺失")
        media = {".png": "image/png", ".webp": "image/webp", ".bmp": "image/bmp"}.get(p.suffix.lower(), "image/jpeg")
        return Response(p.read_bytes(), media_type=media)

@app.get("/api/account-photos/img")
def account_photo_img(case_id: int, account: str, ring: str = "#4caf7d"):
    """圆形头像（ring=描边色；按存的裁剪参数生成，重新裁剪后自动更新）"""
    with _case_transaction(case_id):
        if not re.match(r"^#[0-9a-fA-F]{6}$", ring):
            ring = "#4caf7d"
        row = db.q("select fname, updated_at, crop_cx, crop_cy, crop_r "
                   "from effective_account_photos where case_id = ? and account = ?", [case_id, account])
        if not row:
            raise HTTPException(404, "无照片")
        d = _photo_dir(case_id)
        if not photo_name(row[0]["fname"]):
            raise HTTPException(409, "照片文件名无效")
        orig = d / row[0]["fname"]
        if not orig.exists():
            raise HTTPException(404, "照片文件缺失")
        cx = 0.5 if row[0].get("crop_cx") is None else row[0]["crop_cx"]
        cy = 0.5 if row[0].get("crop_cy") is None else row[0]["crop_cy"]
        cr = 0.5 if row[0].get("crop_r") is None else row[0]["crop_r"]
        h = _photo_hash(account)
        stamp = str(row[0].get("updated_at") or "").replace("-", "").replace(":", "").replace(" ", "")
        stamp += _photo_hash(row[0]["fname"] + "|" + repr((cx, cy, cr)))
        cache = d / f"{h}.{stamp}.{ring.lstrip('#')}.png"
        if not cache.exists():
            try:
                cache.write_bytes(_circle_avatar(orig.read_bytes(), ring.upper(), cx, cy, cr))
            except Exception as e:
                raise HTTPException(500, f"头像生成失败: {e}")
        return Response(cache.read_bytes(), media_type="image/png",
                        headers={"Cache-Control": "max-age=3600"})

# ---------------- 导出 ----------------

class GraphRelationFilter(BaseModel):
    """A display-only aggregate relation filter; never combines currencies."""
    currency: str = Field(max_length=32, strict=True)
    min: Optional[str] = Field(default=None, max_length=40, strict=True)
    max: Optional[str] = Field(default=None, max_length=40, strict=True)

    @model_validator(mode="after")
    def validate_amounts(self):
        if self.min == "":
            self.min = None
        if self.max == "":
            self.max = None
        bounds = []
        for value in (self.min, self.max):
            if value is None:
                bounds.append(None)
                continue
            if not re.fullmatch(r"\d+(?:\.\d{1,2})?", value):
                raise ValueError("relation filter amounts must be non-negative decimal strings")
            bounds.append(money_decimal(value))
        if bounds[0] is not None and bounds[1] is not None and bounds[0] > bounds[1]:
            raise ValueError("relation filter minimum cannot exceed maximum")
        return self


class GraphAmountWidth(BaseModel):
    """The full tracked graph's exact single-currency visual encoding range."""
    currency: str = Field(max_length=32, strict=True)
    min_amount: Optional[str] = Field(default=None, max_length=40, strict=True)
    max_amount: Optional[str] = Field(default=None, max_length=40, strict=True)
    missing_edges: int = Field(ge=0, le=2_147_483_647, strict=True)
    invalid_edges: int = Field(ge=0, le=2_147_483_647, strict=True)
    scale: Literal["full-graph"]
    transform: Literal["sqrt"]
    min_width: Literal[1.5]
    max_width: Literal[7]

    @model_validator(mode="after")
    def validate_range(self):
        if (self.min_amount is None) != (self.max_amount is None):
            raise ValueError("amount width range must have both bounds or neither")
        for value in (self.min_amount, self.max_amount):
            if value is not None and not re.fullmatch(r"\d+(?:\.\d{1,2})?", value):
                raise ValueError("amount width bounds must be non-negative decimal strings")
        if self.min_amount is not None and money_decimal(self.min_amount) > money_decimal(self.max_amount):
            raise ValueError("amount width minimum cannot exceed maximum")
        return self


class GraphFrameTotal(BaseModel):
    currency: Optional[str] = Field(default=None, max_length=32, strict=True)
    amount: Optional[str] = Field(default=None, max_length=48, pattern=r"^-?\d+\.\d{2}$", strict=True)


class GraphFrameFacts(BaseModel):
    """A frame's counted transfers and their totals by currency, as its projection returned them."""
    cnt: int = Field(ge=0, le=2_147_483_647, strict=True)
    amount_totals: list[GraphFrameTotal] = Field(default_factory=list, max_length=1000)


class GraphOpenDay(GraphFrameFacts):
    """What the frame may hold without proving: records with no proved time of day.

    They lie on the point's own day, or on the day a bare window starts inside.
    ``date`` is the point's own day: None at a day's end, whose frame can still
    list records of the window's start day."""
    date: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    # The days of the listed records, which a later frame names (a window's start day).
    dates: Optional[list[Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]]] = Field(default=None, max_length=1000)
    # Of those records, how many may be the same transfer as a counted record (undecided).
    possible_same_count: int = Field(default=0, ge=0, le=2_147_483_647, strict=True)
    source_ledger_count: int = Field(default=0, ge=0, le=2_147_483_647, strict=True)


def _frame_totals(totals):
    """Totals written as the canvas writes them (static/money.js), currencies never added."""
    def one(row):
        amount = money_display(row.amount) if row.amount is not None else "—"
        return ("¥" if row.currency == "CNY" else f"{row.currency} " if row.currency else "未标注币种 ") + amount
    return " / ".join(one(row) for row in totals) or "—"


def _saved_bounds_sentence(window):
    """A saved window's bare bound inside its day: static/canvas-investigation.js savedBounds.

    The window selects that day's records with no proved time of day by their
    stored midnight: before a start inside the day, within an end inside it."""
    def inside(value, edge):
        try:
            bound = transaction_time.bound(value) if value else None
        except ValueError:
            return False
        if bound is None or bound.tzinfo is not None or len(value.strip()) == 10:
            return False
        return bound.time() != (datetime.time.min if edge == "start" else datetime.time.max)
    return (("；起点在当日内部：该日只写日期或零点的记录按日期计在起点之前，不选入" if inside(window.start, "start") else "")
            + ("；终点在当日内部：该日只写日期或零点的记录按日期选入" if inside(window.end, "end") else ""))


def _frame_sentence(window):
    """What a frame's point counts and what it reaches without proving: static/canvas-investigation.js frameFacts."""
    unknown, settled = window.time_of_day_unknown, window.settled_transactions
    # Source postings are drawn only in a narrower view, so only it names those left out.
    postings = unknown is not None and window.narrower_view and unknown.source_ledger_count
    if unknown is None or settled is None or not (unknown.cnt or postings):
        return ""
    parts = [f"确定 {settled.cnt} 笔 · {_frame_totals(settled.amount_totals)}"]
    if unknown.cnt:
        parts.append(f"另有时刻未知 {unknown.cnt} 笔 · {_frame_totals(unknown.amount_totals)}"
                     + (f"（{'、'.join(unknown.dates)}）" if unknown.dates else "") + "，未计入"
                     + (f"，其中 {unknown.possible_same_count} 条可能与已计入记录为同一笔（待认定）"
                        if unknown.possible_same_count else ""))
    if postings:
        parts.append(f"另有时刻未知的来源记账 {unknown.source_ledger_count} 条，未计入")
    sentence = "；".join(parts)
    return f"，全画布本帧：{sentence}（可能大于当前可见子图）" if window.narrower_view else f"：{sentence}"


class GraphTimeWindow(BaseModel):
    start: Optional[str] = Field(default=None, max_length=32)
    end: Optional[str] = Field(default=None, max_length=32)
    include_undated: bool = True
    preview: bool = False
    # The playback point a preview frame cumulates the window up to.
    until: Optional[str] = Field(default=None, max_length=32)
    # With a point inside a day: what the point proves, and what it reaches only by date.
    settled_transactions: Optional[GraphFrameFacts] = None
    time_of_day_unknown: Optional[GraphOpenDay] = None
    # The drawn view is narrower than the frame those figures count (a neighborhood or filter).
    narrower_view: Optional[bool] = None

    @model_validator(mode="after")
    def validate_window(self):
        # Reuse the same local-time input contract as the live projection.
        canvas_investigation.TimeInvestigationIn(case_id=1, start=self.start, end=self.end, until=self.until)
        return self


class GraphExportView(BaseModel):
    """Display scope only; hiding a neighborhood never deletes tracked facts."""
    scope: Literal["visible", "all"]
    mode: Literal["overview", "neighborhood", "filtered"]
    total_nodes: int = Field(ge=0, le=2_147_483_647, strict=True)
    total_edges: int = Field(ge=0, le=2_147_483_647, strict=True)
    visible_nodes: int = Field(ge=0, le=2_147_483_647, strict=True)
    visible_edges: int = Field(ge=0, le=2_147_483_647, strict=True)
    label_mode: Literal["auto", "all", "focus"]
    statistics_policy: Optional[Literal["typed-account-evidence-v1", "legacy_mirror_fifo", "evidence-bounded-funds-v1", "selected-transactions-v1"]] = None
    resolution_revision: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    analysis_revision: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    source_funds: Optional[FundsProjection] = None
    transaction_count: Optional[int] = Field(default=None, ge=0, le=2_147_483_647, strict=True)
    source_funds_scope: Optional[Literal["tracked_selection", "time_window_selection"]] = None
    relation_filter: Optional[GraphRelationFilter] = None
    amount_width: Optional[GraphAmountWidth] = None
    time_window: Optional[GraphTimeWindow] = None

    @model_validator(mode="after")
    def validate_counts(self):
        if self.visible_nodes > self.total_nodes or self.visible_edges > self.total_edges:
            raise ValueError("visible graph counts cannot exceed total graph counts")
        return self


class GraphHtmlDisplay(BaseModel):
    edge_labels: Optional[list[str]] = Field(default=None, alias="edgeLabels")


class DirectionOriginal(BaseModel):
    source_id: str = Field(pattern=r"^[0-9a-f]{12,32}$")
    record_no: int = Field(strict=True, gt=0, lt=2**63)
    record_key: str = Field(pattern=r"^[0-9a-f]{64}$")


class DirectionEdge(BaseModel):
    source: str
    target: str
    ids: list[Annotated[int, Field(gt=0, lt=2**63)]] = []
    records: list[DirectionOriginal] = []

    @field_validator("ids", mode="before")
    @classmethod
    def observation_ids(cls, values):
        # The workbench sends decimal strings. A boolean or a float must
        # not be coerced to the ID of a different, valid observation.
        if not isinstance(values, list) or any(_record_id(value) is None for value in values):
            raise ValueError("方向待核来源编号无效")
        return values


class GraphHtmlIn(BaseModel):
    """前端画布快照：所见即所得导出（保留节点位置/边线型/折点/标注及拖动位置）"""
    case_name: str = "资金图谱"
    case_id: Optional[int] = Field(default=None, gt=0)
    # The exported canvas; with it the same-pair note counts only this canvas.
    canvas_id: Optional[int] = Field(default=None, ge=0)
    # The canvas membership the snapshot was taken from (/api/graph's digest).
    membership_digest: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    w: int = 1200
    h: int = 800
    # The canvas's G6 models, or /api/graph rows as returned (see _html_snapshot_models).
    nodes: list = []
    edges: list = []
    # Read the canvas field switches, without embedding its other display settings.
    display: Optional[GraphHtmlDisplay] = Field(default=None, exclude=True)
    view: Optional[GraphExportView] = None

    @model_validator(mode="after")
    def validate_view(self):
        if self.view is not None:
            if self.view.scope == "all":
                expected = (self.view.total_nodes, self.view.total_edges)
            else:
                expected = (self.view.visible_nodes, self.view.visible_edges)
            if expected != (len(self.nodes), len(self.edges)):
                raise ValueError("export graph counts do not match its declared scope")
        return self


@app.post("/api/export/graph.html")
def export_graph_html(body: GraphHtmlIn):
    """按前端画布快照导出可交互 HTML：与原图完全一致，节点可拖拽（自包含单文件）"""
    # /api/graph rows and the canvas's G6 models become one model list first:
    # the note, the drawing, the labels and the amounts all read that list.
    # With the exported canvas named, the same-pair note covers the records
    # behind its relations, as for PNG and PDF.
    nodes, edges = _html_snapshot_models(body.nodes, body.edges, body.w, body.h, bound=body.case_id is not None)
    pending_note = _export_basis(body.case_id, body.view.analysis_revision if body.view else None, body.canvas_id,
                                 _snapshot_flow_ids(edges) if body.canvas_id is not None else None,
                                 membership=body.membership_digest, edges=edges, nodes=nodes,
                                 direction_edges=_snapshot_direction_edges(edges),
                                 window=body.view.time_window if body.view else None,
                                 edge_labels=body.display.edge_labels if body.display else None,
                                 view=body.view)
    g6 = (STATIC_DIR / "vendor" / "g6.min.js").read_text(encoding="utf-8")
    g6 = g6.replace("</script", "<\\/script")
    presentation = (STATIC_DIR / "graph-presentation.js").read_text(encoding="utf-8")
    presentation = re.sub(r"</script", r"<\\/script", presentation, flags=re.I)
    label_geometry = (STATIC_DIR / "graph-label-geometry.js").read_text(encoding="utf-8")
    label_geometry = re.sub(r"</script", r"<\\/script", label_geometry, flags=re.I)
    graph_routing = (STATIC_DIR / "graph-routing.js").read_text(encoding="utf-8")
    graph_routing = re.sub(r"</script", r"<\\/script", graph_routing, flags=re.I)
    route_quality = (STATIC_DIR / "graph-route-quality.js").read_text(encoding="utf-8")
    route_quality = re.sub(r"</script", r"<\\/script", route_quality, flags=re.I)
    data = body.model_dump()
    data["nodes"], data["edges"] = nodes, edges
    data.pop("canvas_id", None)  # scope for the same-pair note only, not display data
    data.pop("membership_digest", None)
    # Keep older export payloads unchanged when optional display metadata is absent.
    if body.view is not None:
        for key in ("relation_filter", "amount_width", "time_window", "statistics_policy", "resolution_revision", "analysis_revision", "source_funds", "source_funds_scope", "transaction_count"):
            if getattr(body.view, key) is None:
                data["view"].pop(key, None)
        if body.view.time_window is not None:
            for key in ("until", "settled_transactions", "time_of_day_unknown", "narrower_view"):
                if getattr(body.view.time_window, key) is None:
                    data["view"]["time_window"].pop(key, None)
            unknown = body.view.time_window.time_of_day_unknown
            if unknown is not None and unknown.dates is None:
                data["view"]["time_window"]["time_of_day_unknown"].pop("dates", None)
    payload = json.dumps(data, ensure_ascii=False)
    payload = payload.replace("</", "<\\/")   # 防止 JSON 中的字符串提前闭合 script
    # One clause for both titles: a request without the optional view still
    # states the undecided same-pair basis of the records it draws.
    pending_clause = "；" + pending_note if pending_note else ""
    if body.view is None:
        scope_text = f"导出图谱 {len(nodes)} 个账户 · {len(edges)} 条关系" + pending_clause
    else:
        view = body.view
        if view.scope == "all":
            scope_text = f"全部图谱 {view.total_nodes} 个账户 · {view.total_edges} 条关系"
        else:
            name = {"neighborhood": "当前邻域视图", "filtered": "当前筛选视图"}.get(view.mode, "当前图谱视图")
            scope_text = (f"{name} {view.visible_nodes} / {view.total_nodes} 个账户 · "
                          f"{view.visible_edges} / {view.total_edges} 条关系；"
                          "图谱仅显示当前视图，追踪数据未删除")
        if view.relation_filter is not None:
            rule = view.relation_filter
            currency = rule.currency or "未标注币种"
            conditions = []
            if rule.min is not None:
                conditions.append(f"不少于 {rule.min}")
            if rule.max is not None:
                conditions.append(f"不高于 {rule.max}")
            amount_range = "、".join(conditions) if conditions else "不限金额"
            prefix = "当前视图筛选设置" if view.scope == "all" else "筛选条件"
            scope_text += f"；{prefix}：按 {currency} 聚合关系金额，{amount_range}（不同币种不相加）"
        if view.statistics_policy == evidence_resolution.POLICY:
            scope_text += "; 统计口径：已接纳账务记录，未证同一经济事件的双方反馈各自保留"
            if view.resolution_revision:
                scope_text += f"；解析修订：{view.resolution_revision}"
        if view.statistics_policy == "selected-transactions-v1":
            scope_text += "；统计口径：已确认同笔计一次，两侧账本同一笔也计一次，其他有效流水分别保留，按原币种合计；交易额不等于来源本金"
            if view.transaction_count is not None:
                source_scope = "时间窗内追踪选择" if view.source_funds_scope == "time_window_selection" else "追踪选择"
                scope_text += f"；{source_scope} {view.transaction_count} 笔"
            if view.source_funds is not None:
                scope_text += f"，所选原观察 {view.source_funds.observation_count} 条（该统计范围可能大于当前可见子图）"
        if view.statistics_policy == "evidence-bounded-funds-v1":
            scope_text += "；统计口径：确认事件计一次，未决观察保留可确认范围；交易额不等于来源本金"
            if view.source_funds is not None:
                source_scope = "时间窗内追踪选择" if view.source_funds_scope == "time_window_selection" else "追踪选择"
                bounds = view.source_funds.count
                count = str(bounds.lower) if bounds.lower == bounds.upper else f"{bounds.lower}—{bounds.upper}"
                scope_text += f"；{source_scope}事件数 {count}，原观察 {view.source_funds.observation_count} 条（该统计范围可能大于当前可见子图）"
        scope_text += pending_clause
        if view.analysis_revision:
            scope_text += f"；分析修订：{view.analysis_revision}"
        labels = {"auto": "自动分级", "all": "全部", "focus": "仅重点"}
        scope_text += f" · 标签：{labels[view.label_mode]}"
        if view.time_window is not None:
            window = view.time_window
            basis = ("UTC 绝对时刻" if any(v and transaction_time.bound(v).tzinfo is not None
                                         for v in (window.start, window.end)) else "原始本地时间")
            scope_text += (f"；交易时间：{window.start or '不限起点'} 至 {window.end or '不限终点'}（{basis}，含边界）"
                           + ("" if window.until else _saved_bounds_sentence(window))
                           + f"；{'包含' if window.include_undated else '排除'}无时间流水；按窗口内实际流水重算金额")
            if window.preview:
                scope_text += "；时间回放预览帧"
            if window.until:
                scope_text += f"，窗口内累计至 {transaction_time.point_text(window.until)}" + _frame_sentence(window)
    amount_legend = ""
    if body.view is not None and body.view.amount_width is not None:
        width = body.view.amount_width
        extent = (f"{width.min_amount} — {width.max_amount}"
                  if width.min_amount is not None else "无可编码金额")
        scale = "当前时间窗口内全图统一比例" if body.view.time_window else "全图统一比例"
        text = (f"{width.currency or '未标注币种'} 金额→线宽 · {extent} · {scale} · "
                "平方根映射 sqrt（1.5–7px）")
        if width.missing_edges:
            text += f" · {width.missing_edges} 条无该币种，使用普通线宽"
        if width.invalid_edges:
            text += f" · {width.invalid_edges} 条金额无效，未编码"
        amount_legend = f'<span id="amountWidthLegend">{escape(text, quote=True)}</span>'
    replacements = {
        "__DATA__": payload,
        "__G6__": g6,
        "__PRESENTATION__": presentation,
        "__LABEL_GEOMETRY__": label_geometry,
        "__GRAPH_ROUTING__": graph_routing,
        "__ROUTE_QUALITY__": route_quality,
        "__AMOUNT_WIDTH__": amount_legend,
        "__CASE__": escape(body.case_name or "资金图谱", quote=True),
        "__VIEW__": escape(scope_text, quote=True),
    }
    # One pass preserves literal marker text inside case names and graph data.
    html = re.sub(r"__(?:DATA|G6|PRESENTATION|LABEL_GEOMETRY|GRAPH_ROUTING|ROUTE_QUALITY|AMOUNT_WIDTH|CASE|VIEW)__", lambda match: replacements[match.group()], HTML_TEMPLATE)
    fname = urllib.parse.quote(f"{body.case_name or '资金图谱'}_图谱.html")
    return Response(html, media_type="text/html; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"})


class GraphPdfIn(BaseModel):
    image: str   # 高清 PNG dataURL
    description: Optional[str] = Field(default=None, max_length=8192, strict=True)
    case_id: Optional[int] = Field(default=None, gt=0)
    expected_revision: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    # The exported canvas and the records its picture shows: the scope of the
    # same-pair note. Without them the description is kept as sent.
    canvas_id: Optional[int] = Field(default=None, ge=0)
    flow_ids: Optional[list[Annotated[int, Field(ge=1, le=2**63 - 1)]]] = None
    direction_edges: list[DirectionEdge] | None = None
    time_window: GraphTimeWindow | None = None
    membership_digest: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    def described(self):
        """The description with the undecided same-pair basis of this scope."""
        # canvas-investigation.js sends the playback caption as text, without
        # the frame's structured facts. Visible IDs cannot vouch for undrawn rows.
        if self.membership_digest is None and any(marker in (self.description or "") for marker in
                                                  ("时间播放预览", "时间回放", "累计至", "全画布本帧", "时刻未知")):
            raise HTTPException(409, "时间回放图片缺少画布成员摘要，请刷新画布后再导出")
        note = _export_basis(self.case_id, self.expected_revision, self.canvas_id, self.flow_ids,
                             note=self.canvas_id is not None and self.flow_ids is not None,
                             direction_edges=self.direction_edges, window=self.time_window,
                             membership=self.membership_digest, caption=self.description)
        return "\n".join(text for text in (self.description, note) if text) or self.description


# The facts the canvas copies under a G6 model's ``data`` (collectGraphSnapshot
# in static/app.js); /api/graph rows carry the same keys on the row itself.
_HTML_NODE_FACTS = ("out_cnt", "in_cnt", "out_amt", "in_amt", "out_totals", "in_totals", "out_funds", "in_funds",
                    "out_observation_count", "in_observation_count", "is_main", "is_same_name", "source_ledger")
_HTML_EDGE_FACTS = ("cnt", "ids", "amount_totals", "total", "currencies", "funds", "event_summary",
                    "pending_observation_count", "pending_pair_observation_count", "funds_pending",
                    "time_basis_pending", "kind", "source_ledger", "source_ledger_label", "counted_elsewhere",
                    "counted_on", "direction_question")


def _record_id(value):
    """A posted record ID (integer or decimal string) in the ID range, else None."""
    if type(value) is int or isinstance(value, str) and value.isascii() and value.isdigit():
        if 1 <= int(value) <= 2**63 - 1:
            return int(value)
    return None


def _flag(value):
    return value == 1 and not isinstance(value, bool)


def _html_money(value, code="CNY"):
    """FundsMoney.currency (static/money.js): the exact decimal string, never a float."""
    code = "" if code is None else str(code)
    prefix = "¥" if code == "CNY" else f"{code} " if code else "未标注币种 "
    if value is None or value == "":
        return prefix + "—"
    if type(value) is int and abs(value) <= 2**53 - 1:
        value = str(value)
    match = re.fullmatch(r"([+-]?)([0-9]+)(?:\.([0-9]{1,2}))?", value) if isinstance(value, str) else None
    if not match:
        return prefix + "金额格式错误"
    whole = re.sub(r"^0+(?=[0-9])", "", match[2])
    fraction = (match[3] or "").ljust(2, "0")
    sign = "-" if match[1] == "-" and (whole != "0" or fraction != "00") else ""
    return f"{prefix}{sign}{re.sub(r'(?<=[0-9])(?=(?:[0-9]{3})+$)', ',', whole)}.{fraction}"


def _html_count(value):
    text = str(value)
    return re.sub(r"\B(?=(?:[0-9]{3})+$)", ",", text) if re.fullmatch(r"-?[0-9]+", text) else "—"


def _html_edge_label(facts, fields=("money",), *, compact=False):
    """edgeLabel (static/app.js), including the choice to show no money or count."""
    if facts.get("kind") == "source_ledger":
        return ""
    cnt, total, totals = facts.get("cnt"), facts.get("total"), facts.get("amount_totals")
    rows = [row if isinstance(row, dict) else {} for row in totals] if isinstance(totals, list) else []
    currencies = facts.get("currencies") or []
    moved = facts.get("counted_elsewhere")
    lines = []
    printed_currency = False
    if "money" in fields:
        if type(cnt) is int and cnt == 0 and type(moved) is int and moved > 0:
            lines.append("已计入另一连线")
        elif cnt is not None or total is not None or any(row.get("amount") is not None for row in rows):
            count = "—" if cnt is None else _html_count(cnt) + "笔"
            if rows:
                amounts = "\n".join(_html_money(row.get("amount"), row.get("currency", "CNY")) for row in rows)
            else:
                code = currencies[0] if isinstance(currencies, list) and currencies else "CNY"
                amounts = "—" if total is None else _html_money(total, code)
            if "currency" in fields:
                amounts = re.sub(r"^¥", "CNY ", amounts, flags=re.M)
            printed_currency = bool(rows or (total is not None and currencies))
            if facts.get("source_observation_notice"):
                amounts, count = "原额合计" + amounts, count + "（同笔待核）"
            if compact:
                lines.append(f"{count}·{amounts}")
            else:
                lines.extend((amounts, count))
    if "currency" in fields and not printed_currency:
        codes = [row.get("currency") or "未标注币种" for row in rows] or currencies
        if codes:
            lines.append(" / ".join(codes))
    if "summary" in fields and facts.get("summaries"):
        lines.extend(facts["summaries"])
    if "time" in fields and (start := facts.get("tmin")):
        end = facts.get("tmax") or ""
        lines.append(start if start == end else f"{start} ~ {end}")
    return "\n".join(lines)


def _edge_label_matches(row, label, fields):
    """Accept only exact renderings, including the former count-first layout."""
    from itertools import combinations
    if not isinstance(label, str):
        return False
    # Old scripts omit display.edgeLabels. Match complete field combinations,
    # never just an amount prefix with unverified text or other currencies.
    options = ("money", "currency", "summary", "time")
    choices = (fields,) if fields is not None else (
        selected for size in range(len(options) + 1) for selected in combinations(options, size))
    for selected in choices:
        if label == _html_edge_label(row, selected):
            return True
        if "money" in selected and "·" in label and label == _html_edge_label(row, selected, compact=True):
            return True
    return False


def _html_node_label(row):
    """The same account name, marker and complete number as the canvas node."""
    mark = "★ " if _flag(row.get("is_main")) else "◆ " if _flag(row.get("is_same_name")) else ""
    name = str(row.get("name") or "(未知)")
    account = row.get("account")
    number = row.get("display_account") or row.get("account_number") or (
        "—" if str(account or "").startswith("fte_") else account or "")
    label = f"{mark}{name}" if row.get("name_leaf") else f"{mark}{name}\n{number}"
    for line in row.get("terminal_subtotals") or []:
        totals = line.get("amount_totals") or []
        money = "\n".join(_html_money(item.get("amount"), item.get("currency", "CNY")) for item in totals) or "—"
        label += f"\n{line.get('label', '')} {_html_count(line.get('cnt'))}笔·{money}"
    return label


def _html_node_size(row):
    """nodeSize (static/app.js) without the canvas's own focus scale or styles."""
    def seen(primary, fallback):
        value = row.get(primary) if row.get(primary) is not None else row.get(fallback)
        return value if type(value) is int else 0
    mark = 6 if _flag(row.get("is_main")) else 3 if _flag(row.get("is_same_name")) else 0
    return 28 + min(24, (seen("in_observation_count", "in_cnt") + seen("out_observation_count", "out_cnt")) * 2) + mark


def _html_relation_text(source, target, nodes):
    """graphRelationText (static/app.js): each end by name and number, never an internal entity ID,
    and whether the ends are accounts resolved from evidence or raw account numbers."""
    def end(account):
        node = nodes.get(str(account), {})
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        number = (node.get("display_account") or node.get("account_number") or data.get("display_account")
                  or data.get("account_number") or ("" if str(account).startswith("fte_")
                                                    or node.get("name_leaf") or data.get("name_leaf") else str(account)))
        return " ".join(str(part) for part in (node.get("name"), number) if part) or "—"
    resolved = any(str(account).startswith("fte_") for account in (source, target))
    return f"{end(source)} → {end(target)}，{'证据解析的账户' if resolved else '原始账号'}"


def _html_counted_on_text(facts, nodes):
    """countedElsewhereText (static/app.js): where an edge's records are counted, for the export tooltip."""
    moved, places = facts.get("counted_elsewhere"), facts.get("counted_on")
    if type(moved) is not int or moved <= 0 or not isinstance(places, list):
        return None
    named = [f"「{_html_relation_text(place.get('source'), place.get('target'), nodes)}」"
             for place in places if isinstance(place, dict)]
    return f"本连线有 {moved} 条记录计入另一连线{'、'.join(named)}，此处不重复计。"


def _html_snapshot_models(nodes, edges, width, height, *, bound=False):
    """One G6 model list for the HTML export, whichever shape was posted.

    The canvas posts G6 models (``id``; facts under ``data``). A script may post
    /api/graph rows as they are (``account``; facts and record IDs on the row).
    Rows become the models the canvas would send (ID, label, size, a ring
    position and ``data``), so the note, the drawing, the labels and the exact
    amount strings all come from this one list. Canvas models pass unchanged."""
    def finite(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    rows = [index for index, node in enumerate(nodes) if isinstance(node, dict) and "id" not in node
            and "account" in node]
    unplaced = [index for index in rows if not (finite(nodes[index].get("x")) and finite(nodes[index].get("y")))]
    # Display geometry only: the rows carry no positions; G6 would otherwise scatter them at random.
    cx, cy = max(width, 1) / 2, max(height, 1) / 2
    radius = 0 if len(unplaced) < 2 else max(min(cx, cy) * .7, 60 * len(unplaced) / (2 * math.pi))
    ring = {index: (round(cx + radius * math.cos(math.pi + 2 * math.pi * order / len(unplaced)), 2),
                    round(cy + radius * math.sin(math.pi + 2 * math.pi * order / len(unplaced)), 2))
            for order, index in enumerate(unplaced)}
    models = list(nodes)
    for index in rows:
        row = nodes[index]
        model = {key: value for key, value in row.items() if key not in _HTML_NODE_FACTS}
        model["id"] = row["account"]
        if model.get("label") is None:
            model["label"] = _html_node_label(row)
        model.setdefault("size", _html_node_size(row))
        if index in ring:
            model["x"], model["y"] = ring[index]
        model["data"] = {key: row[key] for key in _HTML_NODE_FACTS if key in row}
        models[index] = model
    by_account = {str(node.get("account") if "account" in node else node.get("id")): node
                  for node in nodes if isinstance(node, dict)}
    relations = []
    for edge in edges:
        if not isinstance(edge, dict):
            relations.append(edge)
            continue
        facts = {key: edge[key] for key in _HTML_EDGE_FACTS if key in edge}
        data = edge.get("data") if isinstance(edge.get("data"), dict) else None
        model = dict(edge)
        if facts or data is None:
            # Facts on the row itself (/api/graph, or a G6 model that keeps both):
            # move them under data. IDs named in either place both stay.
            merged = {**facts, **(data or {})}
            if "ids" in facts or "ids" in (data or {}):
                merged["ids"], seen = [], set()
                for ids in ((data or {}).get("ids"), facts.get("ids")):
                    for value in ids if isinstance(ids, list) else ():
                        key = _record_id(value)
                        key = json.dumps(value, sort_keys=True, default=str) if key is None else key
                        if key not in seen:
                            seen.add(key)
                            merged["ids"].append(value)
            if "source_ledger" in (facts.get("kind"), (data or {}).get("kind")):
                merged["kind"] = "source_ledger"
            model = {key: value for key, value in edge.items() if key not in _HTML_EDGE_FACTS}
            if merged or data is not None:
                model["data"] = merged
        shown = model["data"] if isinstance(model.get("data"), dict) else {}
        # Case-bound exports get their default labels from the live projection.
        if not bound and model.get("label") is None and (label := _html_edge_label({**edge, **shown})):
            model["label"] = label
        if not bound and isinstance(model.get("data"), dict) and (text := _html_counted_on_text({**edge, **shown}, by_account)):
            model["data"]["counted_on_text"] = text
        relations.append(model)
    return models, relations


def _snapshot_direction_edges(edges):
    """Consume the selection without embedding review URLs or locators in HTML."""
    result = []
    for edge in edges:
        data = edge.get("data") if isinstance(edge, dict) else None
        if not isinstance(data, dict):
            continue
        question = data.pop("direction_question", None)
        ids = data.get("ids")
        # Dropping both the marker and the locator cannot turn a zero-count
        # source edge into an ordinary financial relation.
        unposted = ids == [] and data.get("cnt") == 0 and data.get("total") is None
        if not (unposted or question or data.get("source_ledger") or data.get("kind") == "source_ledger"):
            continue
        # ids on the model can include ordinary money. Only the question
        # declares which of those IDs must still be pending directions.
        drawn = {_record_id(value) for value in ids} if isinstance(ids, list) else set()
        try:
            relation = DirectionEdge(source=edge.get("source"), target=edge.get("target"),
                ids=question.get("ids", []) if isinstance(question, dict) else [],
                records=question.get("records", []) if isinstance(question, dict) else [])
        except ValueError as error:
            raise HTTPException(422, "方向待核原行定位无效") from error
        if None in drawn or not set(relation.ids) <= drawn:
            raise HTTPException(409, "方向待核编号与连线不符，请刷新画布后再导出")
        # A mixed money edge without an ID list is rebound to the full
        # current relation before validating the original observations.
        if "ids" not in data and data.get("kind") != "source_ledger" and not question:
            continue
        if not drawn and (not relation.records or data.get("cnt") not in (None, 0)
                          or data.get("total") is not None or data.get("amount_totals")):
            raise HTTPException(409, "来源关系缺少可核实的原行，请刷新画布后再导出")
        result.append(relation)
    return result


def _snapshot_flow_ids(edges, *, include_sources=False):
    """IDs on the normalized drawing. Money notes omit source-only relations."""
    found = set()
    for edge in edges:
        data = edge.get("data") if isinstance(edge, dict) and isinstance(edge.get("data"), dict) else {}
        if not include_sources and data.get("kind") == "source_ledger":
            continue
        for value in data.get("ids") if isinstance(data.get("ids"), list) else ():
            if (record := _record_id(value)) is not None:
                found.add(record)
    return sorted(found)


def _export_graphs(case_id, canvas_id, window, selection, *, timeline=True):
    """Bind denominators to the canvas and legends to the pre-filter time projection."""
    full = _graph(case_id, canvas_id)
    if window is None:
        return full, full
    if window.until is None and (window.settled_transactions is not None or window.time_of_day_unknown is not None):
        raise HTTPException(409, "缺少回放时刻，无法核实帧内统计，请刷新画布后再导出")
    # The timeline excludes unlinked postings. Older /graph/view snapshots
    # may explicitly include them in a terminal subtotal.
    frame = _time_graph(selection) if timeline else _graph(case_id, canvas_id, selection)
    if window.until is None:
        return full, frame
    summary = (frame if timeline else canvas_investigation.time_projection(selection))["summary"]
    for supplied, current in ((window.settled_transactions, summary["transactions"]),
                              (window.time_of_day_unknown, summary["time_of_day_unknown"])):
        if supplied is None:
            continue
        # Older captions omit the list of days. Compare all the posted
        # currencies, counts and bounds, without ever adding unlike currencies.
        facts = supplied.model_dump()
        if facts.get("dates") is None:
            facts.pop("dates", None)
        if any(value != current[key] for key, value in facts.items()):
            raise HTTPException(409, "时间回放统计已变化，请刷新画布后再导出")
    return full, frame


def _check_graph_totals(full, nodes, edges):
    if (nodes, edges) != (len(full["nodes"]), len(full["edges"])):
        raise HTTPException(409, "画布范围已变化，请刷新画布后再导出")


def _relation_range(edge, currency):
    """The same interval used by graph-relations.js for filtering and exact widths."""
    projected = (edge.get("funds") or {}).get("totals")
    totals = projected if isinstance(projected, list) else edge.get("amount_totals", [])
    unknown = projected is not None and any(t.get("currency") is None for t in totals)
    matches = [t for t in totals if t.get("currency") == currency]
    if not matches:
        return (money_decimal("0"), None, False) if unknown else None
    if len(matches) != 1:
        raise HTTPException(409, "同一关系的币种合计不唯一，请刷新画布后再导出")
    row, = matches
    if row.get("amount") is not None:
        value = money_decimal(row["amount"])
        return value, None if unknown else value, not unknown
    upper = row.get("upper")
    return money_decimal(row["lower"]), None if unknown or upper is None else money_decimal(upper), False


def _width_limits(frame, currency):
    low = high = None
    missing = 0
    for edge in frame["edges"]:
        interval = _relation_range(edge, currency)
        if interval is None:
            missing += 1
        elif interval[2]:
            amount = interval[0]
            low = min(low, amount) if low is not None else amount
            high = max(high, amount) if high is not None else amount
    return low, high, missing


def _filter_pairs(frame, rule):
    lo = money_decimal(rule.min) if rule.min else None
    hi = money_decimal(rule.max) if rule.max else None
    for edge in frame["edges"]:
        interval = _relation_range(edge, rule.currency)
        if interval is None:
            continue
        lower, upper, _ = interval
        if (lo is None or upper is None or upper >= lo) and (hi is None or lower <= hi):
            yield edge["source"], edge["target"]


def _check_filtered_pairs(frame, rule, shown, *, exact):
    allowed = set(_filter_pairs(frame, rule))
    if not shown <= allowed or (exact and shown != allowed):
        raise HTTPException(409, "无法核实筛选范围，请刷新画布后再导出")


def _image_window_text(window):
    """canvas-investigation.js description, using the same checked facts as HTML."""
    title = "时间播放预览" if window.preview else "时间窗口"
    bounds = f"{window.start or '不限起点'} — {window.end or '不限终点'}（含边界）"
    if window.until:
        point = f" · 窗口内累计至 {transaction_time.point_text(window.until)}" + _frame_sentence(window)
    else:
        point = _saved_bounds_sentence(window).replace("；", " · ")
    undated = "含无时间记录" if window.include_undated else "排除无时间记录"
    return f"{title}：{bounds}{point} · {undated} · 按窗口内流水重算金额"


def _image_edge_ids(edge):
    """All original members carried by graphImageExportFlowIds, including source postings."""
    yield from map(int, edge["ids"])
    for row in (edge.get("source_ledger") or {}).get("records", ()):
        if row.get("id") is not None:
            yield int(row["id"])


def _check_image_scope(case_id, canvas_id, caption, flow_ids, *, membership, window, selection, direction_edges):
    # The workbench emits a fixed heading and optional legends. Plain images
    # carry no such claims. Never infer a window or a selection from pixels.
    lines = [line.strip() for line in caption.splitlines()]
    temporal = ("时间窗口：", "时间播放预览：")
    if not any(line.startswith(("金额→线宽", "关系筛选："))
               or (window and line.startswith(temporal))
               or (line.startswith("FundsTrace · ") and line.endswith(" · 导出全部标签")) for line in lines):
        return
    full, frame = _export_graphs(case_id, canvas_id, window, selection)
    # A neighborhood can omit entire relations, but cannot keep the old
    # amount on a relation after one of its records changes.
    ids = set(flow_ids or ())
    originals = {(e.source, e.target) for e in direction_edges or () if e.records}
    selected = [edge for edge in frame["edges"] if (edge["source"], edge["target"]) in originals
                or not ids.isdisjoint(_image_edge_ids(edge))]
    shown = {(edge["source"], edge["target"]) for edge in selected}
    endpoints = {account for pair in shown for account in pair}
    narrower = len(selected) != len(frame["edges"])
    for line in lines:
        if line.startswith(temporal) and (window is None or line != _image_window_text(window)):
            raise HTTPException(409, "图片时间窗口或回放统计已变化，请刷新画布后再导出")
        if line.startswith("FundsTrace · "):
            match = re.fullmatch(r"FundsTrace · (全部图谱|当前筛选视图|当前邻域视图) ([0-9]{1,10})/([0-9]{1,10}) 个账户 · "
                                 r"([0-9]{1,10})/([0-9]{1,10}) 条关系(?: · 导出全部标签)?", line)
            if not match:
                raise HTTPException(409, "图片范围不明确，请刷新画布后再导出")
            nodes, total_nodes, edges, total_edges = map(int, match.groups()[1:])
            _check_graph_totals(full, total_nodes, total_edges)
            # Hiding an account can leave another account isolated.
            if (edges != len(shown) or not len(endpoints) <= nodes <= len(frame["nodes"])
                    or (match[1] == "全部图谱" and (nodes, edges) != (total_nodes, total_edges))):
                raise HTTPException(409, "图片可见范围已变化，请刷新画布后再导出")
            narrower |= nodes != len(frame["nodes"])
        if line.startswith("金额→线宽"):
            match = re.fullmatch(r"金额→线宽：(.{1,32}) (—|[0-9]{1,37}(?:[.][0-9]{1,2})?) — (—|[0-9]{1,37}(?:[.][0-9]{1,2})?)"
                                 r" · sqrt · (当前时间窗口内)?全追踪图统一比例 1.5–7；未确定金额不映射线宽", line)
            if match and bool(match[4]) == (window is not None):
                code, low, high = match.groups()[:3]
                current = _width_limits(frame, "" if code == "未标注币种" else code)
                if tuple(None if x == "—" else money_decimal(x) for x in (low, high)) == current[:2]:
                    continue
            raise HTTPException(409, "图片金额图例无法核实，请刷新画布后再导出")
        if line.startswith("关系筛选："):
            match = re.fullmatch(r"关系筛选：(.{1,32}) · (.{1,40}) — (.{1,40})；金额范围相交的关系保留待核；追踪数据未删除", line)
            if not match:
                raise HTTPException(409, "图片筛选范围不明确，请刷新画布后再导出")
            code, low, high = match.groups()
            try:
                rule = GraphRelationFilter(currency="" if code == "未标注币种" else code,
                                           min=None if low == "不限下界" else low,
                                           max=None if high == "不限上界" else high)
            except ValueError:
                raise HTTPException(409, "图片筛选范围不明确，请刷新画布后再导出") from None
            _check_filtered_pairs(frame, rule, shown, exact=membership is None)
    if window and narrower and shown:
        # scopeGraph re-reads the selected pairs. This can attach additional
        # source postings to a payment without changing the timeline amount.
        selected = _visible_graph(case_id, canvas_id, selection, endpoints, shown)["edges"]
    if {i for edge in selected for i in _image_edge_ids(edge)} != ids:
        raise HTTPException(409, "图片关系范围已变化，请刷新画布后再导出")


def _check_snapshot_stats(view, full, frame):
    """The original canvas supplies denominators even when a filter hides a member."""
    if width := view.amount_width:
        bounds = tuple(money_decimal(x) if x is not None else None for x in (width.min_amount, width.max_amount))
        if width.invalid_edges or (*bounds, width.missing_edges) != _width_limits(frame, width.currency):
            raise HTTPException(409, "图谱金额图例已变化，请刷新画布后再导出")
    _check_graph_totals(full, view.total_nodes, view.total_edges)
    timed = view.source_funds_scope == "time_window_selection"
    source = frame if timed else full
    if ((timed and view.time_window is None)
            or (view.transaction_count is not None and view.transaction_count != source["transaction_count"])
            or (view.source_funds is not None and view.source_funds.model_dump() != source["funds"])):
        raise HTTPException(409, "画布范围或资金统计已变化，请刷新画布后再导出")


def _snapshot_projection(case_id, canvas_id, export_view, nodes, edges, *, membership, selection):
    """Match the workbench's time projection, then its visible business scope."""
    window = export_view.time_window if export_view else None
    timeline = bool(window and export_view.source_funds_scope == "time_window_selection")
    full, frame = _export_graphs(case_id, canvas_id, window, selection, timeline=timeline)
    if export_view:
        # Older /graph/view clients copied the local counts into both fields.
        # Only a verified binding can supply the omitted full denominators.
        if (membership and export_view.scope == "visible"
                and (export_view.total_nodes, export_view.total_edges)
                == (export_view.visible_nodes, export_view.visible_edges)):
            export_view.total_nodes = len(full["nodes"])
            export_view.total_edges = len(full["edges"])
        _check_snapshot_stats(export_view, full, frame)
    accounts = {row["account"] for row in frame["nodes"]}
    pairs = {(row["source"], row["target"]) for row in frame["edges"]}
    shown = [n.get("id") for n in nodes if isinstance(n, dict)]
    relations = [(e.get("source"), e.get("target")) for e in edges if isinstance(e, dict)]
    if (len(shown) != len(nodes) or len(relations) != len(edges)
            or any(not isinstance(a, str) or a not in accounts for a in shown)
            or any(not isinstance(a, str) or not isinstance(b, str) or (a, b) not in pairs for a, b in relations)):
        raise HTTPException(409, "图谱含当前画布范围外的账户或关系，请刷新画布后再导出")
    if export_view and export_view.scope == "all" and (set(shown) != accounts or set(relations) != pairs):
        raise HTTPException(409, "全部图谱的成员已变化，请刷新画布后再导出")
    # With no digest a bare filter cannot distinguish a stale subset from
    # extra local hiding. A narrower live selection can still bind its digest.
    if export_view and export_view.scope == "visible" and export_view.relation_filter:
        exact = export_view.mode == "filtered" and membership is None and not (window and window.narrower_view)
        _check_filtered_pairs(frame, export_view.relation_filter, set(relations), exact=exact)
    # Legacy requests can name a relation alone for its note. An isolated
    # visible account still contributes its own unlinked cash and fee rows.
    visible = set(shown) | {account for pair in relations for account in pair}
    # A legacy scoped read can retain an account with explicit zero
    # subtotals even if the whole window holds only a direction question.
    scoped_window = window and not timeline and export_view.scope == "visible"
    if not scoped_window and visible == accounts and set(relations) == pairs:
        return frame
    return _visible_graph(case_id, canvas_id, selection, visible, relations)


def _visible_graph(case_id, canvas_id, selection, visible, relations):
    try:
        bounds = selection.model_dump(include={"start", "end", "until", "include_undated"}) if selection else {}
        scoped = canvas_investigation.TimeInvestigationIn(
            case_id=case_id, canvas_id=canvas_id, scope="visible", visible_accounts=sorted(visible),
            visible_edges=[{"source": a, "target": b} for a, b in relations], **bounds)
    except ValueError:
        raise HTTPException(422, "图谱可见范围无效，请重新选择后导出") from None
    return _graph(case_id, canvas_id, scoped)


def _check_snapshot_edges(projection, edges, edge_labels=None):
    """Check amounts and their original members against the same live slice.

    A time filter can change a relation's members. A neighborhood or
    amount filter can hide whole relations. Neither can transfer an amount
    or a source-only observation to another set of records.
    """
    current = {(row["source"], row["target"]): row for row in projection["edges"]}
    accounts = {row["account"]: row for row in projection["nodes"]}
    for edge in edges:
        data = edge.get("data") if isinstance(edge, dict) else None
        source, target = (edge.get("source"), edge.get("target")) if isinstance(edge, dict) else (None, None)
        row = current.get((source, target)) if isinstance(source, str) and isinstance(target, str) else None
        unposted = (row and row.get("kind") == "source_ledger" and row.get("ids") == []
                    and (row.get("direction_question") or {}).get("records"))
        if not row or not isinstance(data, dict) or not (row.get("ids") or unposted):
            raise HTTPException(409, "图谱含当前画布范围外的关系，请刷新画布后再导出")
        members = set(map(int, row["ids"]))
        ids = data.get("ids")
        if "ids" in data:
            if not isinstance(ids, list) or not all(_record_id(i) in members for i in ids):
                raise HTTPException(409, "图谱含当前关系以外的流水，请刷新画布后再导出")
            # A legacy request may name just the visible records for a note,
            # without making any assertion about count or amount.
            if edge.get("label") in (None, "") and data.keys() <= {"ids", "kind"}:
                continue
        # Match the entire ordinary and source-ledger membership whenever
        # money is shown. A remaining valid ID does not prove an old total.
        if (("ids" in data and set(map(int, ids)) != members)
                or any(data[k] != row.get(k) for k in _HTML_EDGE_FACTS if k in data and k not in ("ids", "counted_elsewhere"))
                or ("cnt" in data and type(data["cnt"]) is not int)):
            raise HTTPException(409, "图谱金额或成员已变化，请刷新后重新导出")
        if "ids" not in data:
            if type(data.get("cnt")) is not int or not {"total", "amount_totals"} & data.keys():
                raise HTTPException(409, "无法按当前画布核实图谱金额，请刷新后重新导出")
            # Keep the rendered relation and its note on the same membership.
            data["ids"] = row["ids"]
        # Only the live fold can say where a record was counted. A mixed
        # edge keeps its own money label regardless of the old display hint.
        for key in ("counted_elsewhere", "counted_on", "counted_on_text"):
            data.pop(key, None)
            if key in row:
                data[key] = row[key]
        if text := _html_counted_on_text(row, accounts):
            data["counted_on_text"] = text
        if edge.get("label") is None:
            edge["label"] = _html_edge_label(row, ("money",) if edge_labels is None else edge_labels)
        elif not _edge_label_matches(row, edge["label"], edge_labels):
            raise HTTPException(409, "图谱连线标签已变化，请刷新画布后再导出")


def _terminal_lines(node):
    # The remaining currencies follow the first money line without a count
    # or category. Keep the entire suffix, including order and line breaks.
    lines = str(node.get("label") or "").splitlines()
    for index, line in enumerate(lines):
        if "笔·" in line and line.partition(" ")[0] in _TERMINAL_LABELS.values():
            return lines[index:]
    return []


def _check_snapshot_nodes(projection, nodes):
    current = {row["account"]: row for row in projection["nodes"]}
    for node in nodes:
        if not isinstance(node, dict):
            continue
        data = node["data"] if isinstance(node.get("data"), dict) else {}
        keys = set(data).intersection(_HTML_NODE_FACTS) - {"is_main", "is_same_name"}
        account = node.get("id")
        row = current.get(account) if isinstance(account, str) else None
        if (not row or any(data[k] != row.get(k) for k in keys)
                or any(item["terminal_subtotals"] != row.get("terminal_subtotals", [])
                       for item in (node, data) if "terminal_subtotals" in item)
                or _terminal_lines(node) != _terminal_lines({"label": _html_node_label(row)})):
            raise HTTPException(409, "图谱账户小计已变化，请刷新画布后再导出")


def _check_snapshot_sources(edges, observations):
    """An HTML relation may show source records even without a question marker."""
    for edge in edges:
        data = edge.get("data") if isinstance(edge, dict) else None
        if not isinstance(data, dict):
            continue
        ids = {_record_id(value) for value in data["ids"]} if isinstance(data.get("ids"), list) else set()
        sources = ids.intersection(observations)
        pair = edge.get("source"), edge.get("target")
        if (data.get("kind") == "source_ledger" and ids != sources
                or any((observations[i]["payer_account"], observations[i]["payee_account"]) != pair for i in sources)):
            raise HTTPException(409, "来源观察已不在当前连线，请刷新画布后再导出")
        ledger = data.get("source_ledger")
        if ledger is None:
            continue
        records = ledger.get("records") if isinstance(ledger, dict) else None
        if (not isinstance(records, list) or not sources or len(records) != len(sources)
                or ledger.get("count", len(records)) != len(sources)):
            raise HTTPException(409, "来源观察已变化，请刷新画布后再导出")
        for record in records:
            i = _record_id(record.get("id")) if isinstance(record, dict) else None
            if i not in sources or any(record[k] != observations[i]["source_ledger"].get(k)
                                       for k in ("source_id", "member_path", "source_row") if k in record):
                raise HTTPException(409, "来源观察已变化，请刷新画布后再导出")
            sources.remove(i)


def _check_canvas_membership(case_id, canvas_id, membership, flow_ids=None):
    """Refuse an export whose displayed canvas gained or lost records since.

    Tracking on a canvas does not move the case's analysis revision; the digest
    /api/graph returned is the canvas's own version. Call under db._lock."""
    from .services import tracing
    require_case(case_id)
    if canvas_id is not None:
        _require_canvas(case_id, canvas_id)
    # The graph may still display previously drawn steps during a refresh.
    # Its membership can match exactly even when those steps lost their proof.
    if tracing.needs_refresh(case_id):
        raise HTTPException(409, "追踪结果待更新，请在画布更新后重新导出")
    if membership is not None and trace_review.canvas_membership(case_id, canvas_id or 0) != membership:
        raise HTTPException(409, "画布上的流水已在其他窗口变化，请刷新画布后再导出",
                            headers={"X-FundsTrace-Canvas-Error": "membership"})
    # Older case-bound snapshots omit canvas_id when they show the default canvas.
    if flow_ids:
        # A refresh can retract a relation without changing the case revision.
        # Legacy clients send only the visible IDs, and a filtered picture
        # legitimately contains a subset. Check each named record in one read.
        ids = sorted(set(flow_ids))
        [row] = db.q_raw("""select count(*) n from tracked_flows t join effective_visible_flows f
                             on f.case_id=t.case_id and f.id=t.flow_id
                             where t.case_id=? and t.canvas_id=? and t.flow_id in (select unnest(?::bigint[]))""",
                         [case_id, canvas_id or 0, ids])
        if row["n"] != len(ids):
            raise HTTPException(409, "图谱含当前画布范围外的流水，请刷新画布后再导出")


def _export_basis(case_id, expected, canvas_id=None, flow_ids=None, *, note=True, membership=None,
                  edges=None, nodes=(), view=None, edge_labels=None, caption=None,
                  direction_edges=None, window=None):
    """Check the export's revision and read its same-pair note in one view.

    Both happen under the writer lock: a verdict or import arriving meanwhile
    either precedes the check (the export is refused) or follows the read (the
    file states the basis of the snapshot it carries)."""
    require_originals = bool(direction_edges)
    if require_originals:
        if case_id is None:
            raise HTTPException(422, "导出方向待核原行必须指定案件")
        # Older snapshots omit the default canvas. A source relation must
        # still be a current member of that particular canvas.
        if canvas_id is None:
            canvas_id = 0
    if (expected is not None or membership is not None) and case_id is None:
        raise HTTPException(422, "带分析修订或画布成员摘要的导出必须指定案件")
    if case_id is None:
        return ""
    from . import analysis_snapshot, mirror_pairs, same_side_pairs, source_ledger
    with db._lock:
        if expected is not None or require_originals:
            analysis_snapshot.revision(case_id, expected)
        _check_canvas_membership(case_id, canvas_id, membership, flow_ids if edges is None else None)
        source_canvas = canvas_id or 0
        source_view = (canvas_investigation.TimeInvestigationIn(case_id=case_id, canvas_id=source_canvas,
                    start=window.start, end=window.end, until=window.until, include_undated=window.include_undated)
                if window is not None else None)
        if edges is not None and (edges or nodes or view):
            projection = _snapshot_projection(case_id, source_canvas, view, nodes, edges,
                                              membership=membership, selection=source_view)
            _check_snapshot_edges(projection, edges, edge_labels)
            _check_snapshot_nodes(projection, nodes)
            if canvas_id is not None:
                flow_ids = _snapshot_flow_ids(edges)
        if edges is None and (expected is None or (membership is None and not flow_ids)):
            # The server cannot derive a bitmap's revision or selection from
            # its pixels. A bound empty selection therefore needs its digest.
            raise HTTPException(409, "图谱图片缺少可核实的修订或成员，请刷新画布后再导出")
        if edges is None and caption:
            _check_image_scope(case_id, source_canvas, caption, flow_ids, membership=membership,
                               window=window, selection=source_view, direction_edges=direction_edges)
        # An older ID-only image may also omit canvas_id. Check its source
        # observations on the default canvas without broadening the money note.
        try:
            observations = None
            if edges is not None:
                observations = source_ledger.export_observations(
                    case_id, source_canvas, _snapshot_flow_ids(edges, include_sources=True), source_view)
                if observations or require_originals:
                    _check_snapshot_sources(edges, observations)
            direction_count = source_ledger.direction_question_count(
                case_id, source_canvas, flow_ids, edges=direction_edges, view=source_view, observations=observations)
        except source_ledger.StaleOriginal as error:
            raise HTTPException(409, "方向待核原行已不在当前画布范围内，请刷新后再导出") from error
        if not note:
            return source_ledger.direction_question_export_note(direction_count)
        money_ids = flow_ids
        if flow_ids:
            source_ids = {r["flow_id"] for r in db.q_raw("""select flow_id from source_ledger_index
                where case_id=? and flow_id in (select unnest(?::bigint[]))""", [case_id, list(flow_ids)])}
            money_ids = [key for key in flow_ids if key not in source_ids]
        # Two-ledger groups, then same-side groups (D8): both still counted as
        # recorded; then rows whose direction is undecided (not counted).
        return "；".join(text for text in (
            mirror_pairs.least_count_note(mirror_pairs.undecided_count(case_id, canvas_id, money_ids)),
            same_side_pairs.note(same_side_pairs.undecided_count(case_id, canvas_id, money_ids),
                                 same_side_pairs.outside_count(case_id, canvas_id, money_ids)),
            source_ledger.direction_question_export_note(
                direction_count,
                source_ledger.question_counts(case_id))) if text)


def _graph_png_bytes(image: str) -> bytes:
    """Validate the canvas PNG without trusting its data URL's MIME label."""
    from PIL import Image
    prefix = "data:image/png;base64,"
    if not image.startswith(prefix):
        raise ValueError("expected a PNG data URL")
    png = base64.b64decode(image[len(prefix):], validate=True)
    with Image.open(io.BytesIO(png)) as decoded:
        if decoded.format != "PNG":
            raise ValueError("expected PNG image data")
        decoded.verify()
    return png


@app.post("/api/export/graph.png")
def export_graph_png(body: GraphPdfIn):
    """Keep view scope in PNG metadata, leaving the canvas pixels unchanged."""
    description = body.described()
    from PIL import Image, PngImagePlugin
    try:
        png = _graph_png_bytes(body.image)
        metadata = PngImagePlugin.PngInfo()
        if description is not None:
            metadata.add_itxt("Description", description)
        out = io.BytesIO()
        with Image.open(io.BytesIO(png)) as image:
            image.save(out, "PNG", pnginfo=metadata)
    except Exception:
        raise HTTPException(400, "图像转换失败：请提供有效的 PNG 图像") from None
    fname = urllib.parse.quote("资金图谱.png")
    return Response(out.getvalue(), media_type="image/png",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"})


@app.post("/api/export/graph.pdf")
def export_graph_pdf(body: GraphPdfIn):
    """把前端高清图谱 PNG 包装为单页 PDF，并保存范围元数据。"""
    description = body.described()
    try:
        png = _graph_png_bytes(body.image)
        pdf = _png_to_pdf_lossless(png, description)
    except Exception:
        raise HTTPException(400, "图像转换失败：请提供有效的 PNG 图像") from None
    fname = urllib.parse.quote("资金图谱.pdf")
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"})


def _png_to_pdf_lossless(png: bytes, description: Optional[str] = None) -> bytes:
    """优先 img2pdf；回退以 Flate 压缩保留完整 RGB 像素与 288dpi 页面。"""
    from PIL import Image
    img = Image.open(io.BytesIO(png))
    if img.mode != "RGB":
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (20, 22, 26))   # 铺深色底再拍平，避免透明通道
        bg.paste(img, mask=img.split()[-1])
        img = bg
    flat = io.BytesIO()
    img.save(flat, "PNG")
    metadata = {"title": "资金图谱", "creator": "FundsTrace"}
    if description is not None:
        metadata["subject"] = description
    try:
        import img2pdf
        return img2pdf.convert(flat.getvalue(), **metadata)   # 默认按 96dpi 定页面尺寸
    except Exception:
        from PIL import PdfParser
        import time
        import zlib

        # PDF literal strings normalize raw CR bytes, including the low byte of
        # Chinese characters such as 不 (U+4E0D). Hex strings preserve UTF-16BE.
        out = io.BytesIO()
        with PdfParser.PdfParser(f=out, mode="w+b") as pdf:
            for key, value in metadata.items():
                pdf.info[key.capitalize()] = PdfParser.PdfBinary(PdfParser.encode_text(value))
            pdf.info["CreationDate"] = pdf.info["ModDate"] = time.gmtime()
            pdf.start_writing()
            pdf.write_header()
            out.write(b"%\xe2\xe3\xcf\xd3\n")
            image_ref = pdf.next_object_id(0)
            page_ref = pdf.next_object_id(0)
            contents_ref = pdf.next_object_id(0)
            pdf.pages.append(page_ref)
            pdf.write_catalog()
            # Avoid both Pillow's indexed-color quantization and its expanded
            # ASCIIHex image stream. Flate stores the RGB bytes losslessly.
            pdf.write_obj(image_ref, Type=PdfParser.PdfName("XObject"),
                          Subtype=PdfParser.PdfName("Image"), Width=img.width, Height=img.height,
                          ColorSpace=PdfParser.PdfName("DeviceRGB"), BitsPerComponent=8,
                          Filter=PdfParser.PdfName("FlateDecode"), stream=zlib.compress(img.tobytes()))
            width, height = img.width * 72.0 / 288.0, img.height * 72.0 / 288.0
            pdf.write_page(page_ref, Resources=PdfParser.PdfDict(
                ProcSet=[PdfParser.PdfName("PDF"), PdfParser.PdfName("ImageC")],
                XObject=PdfParser.PdfDict(image=image_ref)),
                MediaBox=[0, 0, width, height], Contents=contents_ref)
            pdf.write_obj(contents_ref, stream=b"q %f 0 0 %f 0 0 cm /image Do Q\n" % (width, height))
            pdf.write_xref_and_trailer()
        return out.getvalue()


@app.get("/api/export/tracked.xlsx")
def export_tracked(case_id: int, canvas_id: int = 0, expected_revision: Optional[str] = None,
                   membership_digest: Annotated[Optional[str], Query(pattern=r"^[0-9a-f]{64}$")] = None):
    with db._lock:
        from . import analysis_snapshot, event_resolution, funds_projection, mirror_pairs
        revision = analysis_snapshot.revision(case_id, expected_revision)
        _check_canvas_membership(case_id, canvas_id, membership_digest)
        rows, pending = _tracked_export_data(case_id, canvas_id)
        # 「原始账簿观察」 lists the selected observations in the same order as 「追踪流水」.
        original_rows = sorted(rows, key=lambda row: (*transaction_time.order_key(row), row["id"]))
        from . import source_ledger
        source_ledger.decorate(case_id, rows)
        ledger_rows = [row for row in rows if row.get("source_ledger")]
        rows, funds = funds_projection.from_rows(case_id, [row for row in rows if not row.get("source_ledger")])
        rows = [*rows, *ledger_rows]
        rows.sort(key=lambda row: (*transaction_time.order_key(row), row["id"]))
        # Preserve the existing CSV/Excel export shape. The additional coverage
        # sheet applies only when this case has versioned import evidence.
        coverage = import_coverage(case_id) if db.q_raw(
            "select 1 from import_sources where case_id=? and row_kind in ('archive_record','table_record') limit 1", [case_id]) else None
        resolution = evidence_resolution.summary(case_id)
        events = event_resolution.summary(case_id)
        memberships = {item["flow_id"]: item for item in event_resolution.members(case_id, [row["id"] for row in rows])}
        for row in rows:
            member = memberships.get(str(row["id"]), {})
            row.update(event_id=member.get("event_id", ""), event_state=member.get("status", "unknown"))
        # Inside the same lock as the rows it describes.
        mirror_note = mirror_pairs.least_count_note(mirror_pairs.undecided_count(case_id, canvas_id))
        from . import same_side_pairs
        same_side_note = same_side_pairs.note(same_side_pairs.undecided_count(case_id, canvas_id),
                                              same_side_pairs.outside_count(case_id, canvas_id))
        registry = {}
        if resolution:
            wanted = {row[side + "_account"] for row in rows for side in ("payer", "payee")
                      if row[side + "_account"]}
            if "账号" in pending:
                wanted.update(pending["账号"])
            metadata = [{"account": account} for account in wanted]
            evidence_resolution.decorate_accounts(case_id, metadata,
                source_sql="select f.* from effective_flows f join tracked_flows tf on tf.flow_id=f.id where tf.case_id=? and tf.canvas_id=? and f.case_id=?",
                params=[case_id, canvas_id, case_id])
            registry = {item["account"]: item for item in metadata}
            _add_tracked_ledger_numbers(case_id, registry)
        snapshot = {"analysis_revision": revision, "case_event_summary": events, "funds": funds, "observations": original_rows}
    return _tracked_workbook(case_id, rows, pending, coverage, resolution, registry, snapshot, mirror_note=mirror_note,
                             same_side_note=same_side_note)


def _add_tracked_ledger_numbers(case_id, registry):
    """Capture the other numbers of the selected ledgers under the export lock.

    A pending recheck may finish without changing the revision. Check it here,
    alongside the rows and endpoint metadata, never while encoding the workbook.
    """
    from . import account_identity
    if not registry or account_identity.unread(case_id) is not None:
        return
    for row in db.q_raw("""select i.ledger,i.member,
            (select min(f.raw_self_account) from ledger_key_flows f where f.case_id=i.case_id
               and f.self_account=i.member and coalesce(f.raw_self_account,'')<>'') written
            from standing_ledger_identities i where i.case_id=? and i.member<>i.ledger
              and i.ledger in (select unnest(?::varchar[]))""", [case_id, list(registry)]):
        registry[row["ledger"]].setdefault("joined_numbers", set()).add(row["written"] or row["member"])


def _tracked_export_data(case_id, canvas_id):
    rows = db.q_raw("""
        select f.case_id, f.self_account, f.balance, f.trade_time, f.trade_time_utc, f.trade_time_original, f.trade_time_offset, f.trade_no, f.payer_name, f.payer_account, f.payer_bank,
               f.payee_name, f.payee_account, f.payee_bank, f.amount, f.currency, f.summary, f.channel, f.id,
               f.raw_self_account,f.raw_payer_account,f.raw_payee_account,f.payer_display_account,f.payee_display_account,
               f.payer_card,f.payee_card,coalesce(case when f.self_card_state='confirmed' then nullif(f.self_card,'') end,f.self_source_card) self_card,f.payer_source_account,f.payee_source_account,f.self_source_account,
               f.source_counter_account,f.source_counter_name,f.source_counter_bank
        from effective_visible_flows f join tracked_flows tf on tf.flow_id = f.id
        where tf.case_id = ? and tf.canvas_id = ? and f.case_id = ? order by f.trade_time
    """, [case_id, canvas_id, case_id])
    if not rows:
        raise HTTPException(400, "当前画布没有已追踪的流水")
    return rows, _pending_accounts(case_id, canvas_id)


def _tracked_workbook(case_id, rows, pending, coverage, current_resolution, registry, snapshot=None, mirror_note="",
                      same_side_note=""):
    cols = {"trade_time": "交易时间", "trade_no": "交易流水号",
            "payer_name": "付款户名", "payer_account": "付款账号", "payer_bank": "付款开户行",
            "payee_name": "收款户名", "payee_account": "收款账号", "payee_bank": "收款开户行",
            "amount": "交易金额", "currency": "币种", "summary": "摘要", "channel": "渠道", "id": "流水ID"}
    if any(row.get("source_ledger") for row in rows):
        rows = [dict(row) for row in rows]
        for row in rows:
            info = row.get("source_ledger")
            row.update(source_kind="来源记账" if info else "有效交易",
                       source_direction=info["source_direction"] if info else "",
                       source_counter_account=info["counter_account"] if info else "",
                       source_counter_name=info["counter_name"] if info else "",
                       source_counter_bank=info["counter_bank"] if info else "",
                       source_direction_status=info["direction"] if info else "",
                       source_effect={"unknown": "未确定", "no_movement": "零额", "paired_cancellation": "已匹配抵销"}[info["economic_effect"]] if info else "按资金统计",
                       source_balance_change=info["balance_change"]["difference"] if info else None,
                       source_balance_basis=info["balance_change"]["basis"] or info["balance_change"]["reason"] if info else "")
        cols.update(raw_self_account="本方账号", source_kind="记录含义", source_direction="来源标注方向", source_direction_status="方向状态", source_effect="资金影响",
                    source_counter_account="来源对方账号", source_counter_name="来源对方户名", source_counter_bank="来源对方开户行",
                    source_balance_change="本方客观余额差", source_balance_basis="余额差依据")
    if snapshot:
        cols.update(event_id="已关联事件ID", event_state="事件证据状态", observation_count="所选原分录数")
    if any(row.get("fact_pair_pending") for row in rows):
        rows = [{**row,
                 "pending_note": "来源记录金额；经济事件结论见资金统计" if row.get("fact_pair_pending") else ""}
                for row in rows]
        cols["pending_note"] = "资金关联说明"
    if current_resolution:
        rows = [dict(row) for row in rows]
        for row in rows:
            for side in ("payer", "payee"):
                identifier = row[side + "_account"]
                row[side + "_entity_id"] = identifier
                row[side + "_account"] = registry.get(identifier, {}).get("account_number", identifier)
        cols.update(payer_entity_id="付款实体ID", payee_entity_id="收款实体ID", payer_display_account="付款显示标识", payee_display_account="收款显示标识", raw_payer_account="原始付款账号", raw_payee_account="原始收款账号")
        cols.update(payer_card="当笔付款卡号", payee_card="当笔收款卡号", self_card="当笔本方卡号",
                    payer_source_account="来源付款账号", payee_source_account="来源收款账号", self_source_account="来源本方账号")
        pending = pending.copy()
        if "账号" in pending:
            pending["实体ID"] = pending["账号"]
            pending["显示标识"] = pending["账号"].map(lambda key: registry.get(key, {}).get("display_account", key))
            pending["账号"] = pending["账号"].map(lambda key: registry.get(key, {}).get("account_number", key))
    if any(row.get("trade_time_utc") is not None for row in rows):
        rows = [{**row, **transaction_time.public(row)} for row in rows]
        cols.update(trade_time_wall="来源壁钟", trade_time_original="来源时间原文", trade_time_offset="来源偏移",
                    trade_time_utc="UTC瞬间", trade_time_basis="时间依据")
    df = pd.DataFrame(rows, columns=list(cols)).rename(columns=cols)[list(cols.values())]
    # Excel's datetime representation/readers round to milliseconds. Preserve
    # the original timestamp as text, just as exact money and IDs below.
    def timestamp_text(value):
        if value is None or pd.isna(value):
            return None
        return value.isoformat(sep=" ") if hasattr(value, "isoformat") else str(value)
    df["交易时间"] = df["交易时间"].map(timestamp_text)
    # Excel numbers cannot preserve all DECIMAL(18,2) cents or bigint IDs.
    df["交易金额"] = df["交易金额"].map(lambda value: money_string(value) if value is not None and not pd.isna(value) else None)
    df["流水ID"] = df["流水ID"].map(str)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name="追踪流水")
        if snapshot and "funds" in snapshot:
            funds = snapshot["funds"]
            pd.DataFrame([{"币种": item["currency"] or "币种待定", "精确事件金额": item["amount"],
                           "已确认下界": item["lower"], "可能上界": item["upper"],
                           "事件数下界": funds["count"]["lower"], "事件数上界": funds["count"]["upper"],
                           "所选原分录数": funds["observation_count"], "修订": snapshot["analysis_revision"]}
                          for item in funds["totals"]]).to_excel(w, index=False, sheet_name="资金统计")
            originals = snapshot["observations"]
            if any(row.get("trade_time_utc") is not None for row in originals):
                originals = [{**row, **transaction_time.public(row)} for row in originals]
            original_cols = {"id": "原流水ID", "trade_time": "交易时间", "raw_self_account": "本方账号",
                             "amount": "观察金额", "balance": "本方原余额", "currency": "币种",
                             "raw_payer_account": "付款账号", "raw_payee_account": "收款账号", "trade_no": "原流水号"}
            if any(row.get("source_ledger") for row in originals):
                originals = [{**row, "source_direction": row.get("source_ledger", {}).get("source_direction", "")} for row in originals]
                original_cols.update(source_counter_account="来源对方账号", source_counter_name="来源对方户名",
                                     source_counter_bank="来源对方开户行", source_direction="来源标注方向")
            if any(row.get("trade_time_utc") is not None for row in originals):
                original_cols.update(trade_time_wall="来源壁钟", trade_time_original="来源时间原文", trade_time_offset="来源偏移",
                                     trade_time_utc="UTC瞬间", trade_time_basis="时间依据")
            original = pd.DataFrame(originals)
            for key in ("amount", "balance"):
                original[key] = original[key].map(lambda value: money_string(value) if value is not None and not pd.isna(value) else None)
            original["id"] = original["id"].map(str)
            original["trade_time"] = original["trade_time"].map(timestamp_text)
            original[list(original_cols)].rename(columns=original_cols).to_excel(w, index=False, sheet_name="原始账簿观察")
        # 待调取账号：当前画布出现、但尚未导入其本人流水的对手账户。
        pending = pending.copy()
        for column in ("首次交易", "末次交易"):
            if column in pending:
                pending[column] = pending[column].map(timestamp_text)
        pending.to_excel(w, index=False, sheet_name="待调取账号")
        # 账户卡号：画布标签用最近交易的卡号，其余卡号只在悬停和节点详情里看得到；这里逐账户列出，不改口径。
        # 认定合并的其他号码：同一本账另一份导出所写的号码（account_identity），只在认定已生效、不在核对中时列出。
        cards = []
        for item in sorted(registry.values(), key=lambda item: str(item.get("account_number") or item.get("account"))):
            listed = [str(card) for card in item.get("cards") or [] if card]
            others = item.get("joined_numbers", ())
            if not listed and not others:
                continue
            shown = str(item.get("display_account") or item.get("account_number") or item.get("account") or "")
            cards.append({"账号": item.get("account_number") or item.get("account"), "户名": "、".join(item.get("names") or []),
                          "显示卡号": shown if listed else "",
                          "其余卡号": "\n".join(sorted({card for card in listed if card != shown})),
                          "认定合并的其他号码": "\n".join(sorted(others))})
        if cards:
            pd.DataFrame(cards).to_excel(w, index=False, sheet_name="账户卡号")
        if snapshot:
            events = snapshot.get("case_event_summary")
            pd.DataFrame([
                ("分析修订", snapshot["analysis_revision"]),
                ("金额含义", "有效交易按已确认事件计一次；来源记账保留原值和标注方向，不直接相加认定资金总额。零额贡献为零；只有完整抵销依据才认定已匹配抵销。客观余额差不是跨账户资金流量或本金。"),
                ("事件统计范围", "当前画布选择中的有效交易进入资金统计；来源记账另列，原始账簿观察完整保留各自金额和余额。"),
                ("统一资金投影", json.dumps(snapshot.get("funds"), ensure_ascii=False)),
                ("事件证据", json.dumps(events, ensure_ascii=False) if events else "无可确认事件作用域"),
            ], columns=["项目", "说明"]).to_excel(w, index=False, sheet_name="分析修订")
        if coverage is not None:
            pd.DataFrame([
                ("流水口径", "当前画布的有效追踪流水；已匹配的冲正／撤销双方退出统计，普通退款仍保留，不代表结算净额或完整清算结果。"),
                ("覆盖范围", "以下完整性仅限本案已导入反馈来源的资金语义，不表示银行提供的数据齐全。"),
                ("资金效果未确定记录数", coverage["unresolved_records"]),
                ("非资金事件记录数", coverage["non_monetary_records"]),
                ("已匹配冲正撤销事件数", coverage.get("cancelled_records", 0)),
                ("保留原始流水中退出分析的笔数", coverage.get("excluded_flows", 0)),
                ("已导入来源资金语义是否完整", "是" if coverage["financial_interpretation_complete"] else "否"),
                ("未确定记录", "资金效果未确定的记录未计入流水统计；非资金事件单独保留，不计入金额与交易笔数。"),
                ("统计策略", "evidence-bounded-funds-v1"),
            ] + ([("同笔待认定", mirror_note)] if mirror_note else [])
              + ([("同侧待认定", same_side_note)] if same_side_note else [])
              + ([("解析修订", current_resolution["revision"]),
                   ("账务记录口径", "相同有据原件副本共享记录；两侧账本的同一笔（120 秒内或按日期规则）计一次；其余双方反馈未证明同一经济事件时分别保留，不宣称事件净额。")] if current_resolution else []), columns=["项目", "说明"]).to_excel(w, index=False, sheet_name="统计口径")
        # openpyxl otherwise interprets user strings beginning '=' as formulas
        # (and strings such as '#N/A' as errors). Preserve their literal value.
        for sheet in w.sheets.values():
            for row in sheet:
                for cell in row:
                    if isinstance(cell.value, str):
                        cell.data_type = "s"
    fname = f"追踪流水_案件{case_id}.xlsx"
    return Response(
        buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(fname)}"})


def _pending_accounts(case_id: int, canvas_id: int = 0) -> "pd.DataFrame":
    """待调取账号清单：当前画布图谱中出现、但未导入其本人流水的账户。
    排除口径：本案仍有以该账号为 self_account 的流水。主账号角色不代表已取得账簿。
    本方流水不限当前画布；同币种内按交易总额降序。"""
    ledgers = {r["account"] for r in db.q("""
        select distinct coalesce(e.entity_id,f.self_account) as account from flows f
        left join resolved_endpoints e on e.case_id=f.case_id and e.flow_id=f.id and e.role='self'
        where f.case_id = ? and f.self_account is not null and f.self_account <> ''
    """, [case_id])}
    from . import funds_projection
    source = """select f.* exclude(currency),coalesce(f.currency,'') currency from effective_flows f join tracked_flows tf on tf.flow_id=f.id
        where tf.case_id=? and tf.canvas_id=? and f.case_id=?"""
    nodes = db.q_raw(funds_projection.cte(source) + f""", t as (select * from selected_facts)
        select x.account as account, coalesce(x.currency, '') currency, list(distinct x.name) as names,
               sum(case when x.ispay = 1 then 1 else 0 end) as out_cnt,
               coalesce(sum(case when x.ispay = 1 then x.amount else 0 end), 0) as out_amt,
               sum(case when x.ispay = 0 then 1 else 0 end) as in_cnt,
               coalesce(sum(case when x.ispay = 0 then x.amount else 0 end), 0) as in_amt,
               {transaction_time.sql_bounds("x")},
               max(case when exists(select 1 from effective_main_accounts ma where ma.case_id=? and ma.account=x.account) then 1 else 0 end) as is_main,
               max(case when exists(select 1 from effective_main_accounts ma where ma.case_id=? and ma.account<>x.account and ma.name<>'' and ma.name=x.name) then 1 else 0 end) as is_same_name
        from (
            select payer_account as account, payer_name as name, 1 as ispay, amount, trade_time, trade_time_utc, currency from t
            union all
            select payee_account, payee_name, 0, amount, trade_time, trade_time_utc, currency from t
        ) x where coalesce(x.account,'')<>''
        group by x.account, coalesce(x.currency, '')
    """, [case_id, canvas_id, case_id, case_id, case_id])
    pending = [n for n in nodes if n["account"] not in ledgers]
    pending.sort(key=lambda x: (x["currency"], -((x["out_amt"] or 0) + (x["in_amt"] or 0)), x["account"]))
    # Accounts the canvas locates only through source-ledger rows (the graph
    # draws them too) are candidates as well; their signed source amounts stay
    # out of the effective-transaction totals.
    from . import source_ledger
    located = {}
    for row in source_ledger.selected_rows(case_id, canvas_id=canvas_id):
        info = row["source_ledger"]
        for side in (("self", "source_counter") if info["direction"] == "unknown" else ("payer", "payee")):
            account = row["source_counter_id"] if side == "source_counter" else row[side + "_account"]
            if account and account not in ledgers:
                item = located.setdefault(account, {"names": set(), "records": []})
                item["names"].add(row[side + "_name"] or "")
                role = {"source_counter": "来源对手", "payer": "来源标注付款方", "payee": "来源标注收款方", "self": "本方"}[side]
                book = row.get("raw_self_account") or row.get("self_account") or "未标明本方账号"
                item["records"].append(f"本方账号 {book} 的账簿记为{role}，{source_ledger.label(info)} {row['currency'] or '未标注币种'}")
    if not pending and not located:
        return pd.DataFrame([{"序号": 1, "户名": "（无待调取账号：图谱中的对手账户均已导入流水）"}])
    out, noted = [], set()
    for i, n in enumerate(pending, 1):
        note = "同户名主账号的关联账号（其流水尚未导入）" if n.get("is_same_name") == 1 else ""
        n["name"], names = evidence_resolution.reported_names(n["names"])
        if len(names) > 1:
            note = f"所选流水对该账号报有不同户名（{'、'.join(names)}），合计未按户名拆分，各笔户名见追踪流水" + ("；" + note if note else "")
        seen = located.get(n["account"])  # one row per currency: each of them says so
        if seen:
            noted.add(n["account"])
            note += ("；" if note else "") + f"另见来源记账 {len(seen['records'])} 条，资金效果待核，未计入本行合计"
        out.append({
            "序号": i,
            "户名": n.get("name") or "",
            "账号": n["account"],
            "币种": n["currency"],
            "转出笔数": str(n["out_cnt"]),
            "转出金额": money_string(n["out_amt"]),
            "转入笔数": str(n["in_cnt"]),
            "转入金额": money_string(n["in_amt"]),
            "交易总额": money_string(money_decimal(n["out_amt"]) + money_decimal(n["in_amt"])),
            "首次交易": n["tmin"],
            "末次交易": n["tmax"],
            "备注": note + "；来源记录合计，确认同笔计一次；经济事件结论见资金统计；收支合计不代表本金。",
        })
    for account, seen in sorted(located.items()):
        if account in noted:
            continue
        name, names = evidence_resolution.reported_names(seen["names"])
        shown = "；".join(seen["records"][:3]) + (f" 等{len(seen['records'])}条" if len(seen["records"]) > 3 else "")
        out.append({
            # No effective transaction and so no currency: the amounts are
            # absent (empty cells, like other missing values), not zero money.
            "序号": len(out) + 1, "户名": name, "账号": account, "币种": "",
            "转出笔数": "0", "转出金额": None, "转入笔数": "0", "转入金额": None, "交易总额": None,
            "首次交易": None, "末次交易": None,
            "备注": f"仅见来源记账，资金效果待核（{shown}）；原值与方向依来源标注，未计入有效交易合计。"
                    + (f"来源户名不一致（{'、'.join(names)}）。" if len(names) > 1 else ""),
        })
    return pd.DataFrame(out)


# ---------------- 案件包（跨电脑分发案件数据） ----------------

@app.get("/api/cases/{case_id}/export")
def export_case(case_id: int):
    content, case_name = export_package(case_id)
    fname = urllib.parse.quote(f"案件包_{case_name}.fundcase")
    return Response(content, media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"})


@app.post("/api/cases/import")
async def import_case(file: UploadFile = File(...)):
    """Validate a supported package, then atomically import new IDs and photos."""
    return await run_in_threadpool(import_package, file.file)


@app.post("/api/cases/import-jobs", status_code=202)
async def start_case_import(file: UploadFile = File(...)):
    """Restore a package as /api/cases/import does, in the background (stage and elapsed time)."""
    from .services import case_package_jobs
    return await run_in_threadpool(case_package_jobs.start, file.file)


@app.get("/api/cases/import-jobs")
def case_import_jobs():
    from .services import case_package_jobs
    return case_package_jobs.status()


@app.get("/api/cases/import-jobs/{job_id}")
def case_import_job(job_id: str):
    from .services import case_package_jobs
    return case_package_jobs.status(job_id)


@app.delete("/api/cases/import-jobs/{job_id}")
def dismiss_case_import_job(job_id: str):
    """The user has seen this finished restore's outcome: GET no longer reports it as last."""
    from .services import case_package_jobs
    return case_package_jobs.dismiss(job_id)


# Windows MIME registrations can classify ES modules as non-executable content.
mimetypes.add_type("text/javascript", ".mjs")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def static_no_cache(request, call_next):
    """静态资源每次回源校验（304 也极快）：版本升级后刷新即生效，
    避免浏览器长时间缓存旧 JS 导致新功能『看不见』。"""
    # An import redone at start begins after the workbench's first screen (F45).
    import_service.note_request(request.url.path)
    resp = await call_next(request)
    import_service.note_response(request.url.path)
    if request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


# r""" 原始字符串：模板内的 \n、\uXXXX 等转义必须留给浏览器的 JS 引擎解释，
# 若被 Python 提前转义（\n 变真实换行）会导致导出 HTML 的脚本语法错误、图谱空白。
# 数据来自前端画布快照（所见即所得）：节点坐标/样式、边线型/折点、标注及拖动位置全部按原图还原。
HTML_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>资金图谱 - __CASE__</title>
<style>
body{margin:0;background:#14161a;font:13px/1.5 "Microsoft YaHei",sans-serif;color:#e8ebf0;overflow:hidden}
#exportHeader{position:absolute;top:0;left:0;right:0;z-index:10;background:#1b1e24}
#topbar{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;min-height:46px;box-sizing:border-box;padding:8px 14px;border-bottom:1px solid #2a2e37}
#topbar b{font-size:15px}
#topbar .sub{color:#8a94a2;font-size:11px;margin-left:8px}
#topbar .tip{margin-left:auto;color:#8a94a2;font-size:11px}
#viewScope{padding:6px 14px 8px;color:#bbc4d0;font-size:12px;border-bottom:1px solid #2a2e37}
#mount{position:absolute;top:90px;left:0;right:0;bottom:0}
#legend{position:fixed;left:12px;bottom:10px;z-index:9;display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;max-width:calc(100vw - 48px);
background:rgba(27,30,36,.82);border:1px solid #2a2e37;border-radius:6px;padding:6px 12px;
font-size:11px;color:#aeb6c2;pointer-events:none}
#legend i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px;vertical-align:-1px}
#amountWidthLegend{flex-basis:100%;color:#c7d3dc;overflow-wrap:anywhere}
.wm{position:fixed;right:14px;bottom:10px;color:rgba(255,255,255,.14);font-size:12px;z-index:9;pointer-events:none}
#watermark{position:fixed;inset:0;z-index:8;pointer-events:none;background-repeat:repeat}
.g6-tooltip{z-index:11;max-width:320px;background:#1b1e24;border:1px solid #2a2e37;border-radius:6px;padding:6px 10px;color:#e8ebf0;font-size:12px}
</style></head>
<body>
<header id="exportHeader"><div id="topbar"><b>资金图谱</b><span class="sub">__CASE__ · FundsTrace</span>
<span class="tip">节点可拖拽 · 滚轮缩放 · 拖动空白平移 · 双击节点恢复视图</span></div>
<div id="viewScope" role="note">__VIEW__</div></header>
<div id="mount"></div>
<div id="legend">
<span><i style="background:#d77d79"></i>只转出(源头)</span>
<span><i style="background:#63b69d"></i>中转</span>
<span><i style="background:#7ca6d5"></i>只转入(沉淀)</span>
<span style="color:#e8c46a">★ 主账号</span>
<span style="color:#a79be0">◆ 同户名账号</span>
__AMOUNT_WIDTH__
</div>
<div class="wm">FundsTrace</div>
<div id="watermark"></div>
<script>__G6__</script>
<script id="graph-presentation">__PRESENTATION__</script>
<script id="graph-label-geometry">__LABEL_GEOMETRY__</script>
<script id="graph-routing">__GRAPH_ROUTING__</script>
<script id="graph-route-quality">__ROUTE_QUALITY__</script>
<script>
var DATA = __DATA__;
function buildWM(){
  var c=document.createElement('canvas');c.width=340;c.height=220;
  var g=c.getContext('2d');g.translate(170,110);g.rotate(-28*Math.PI/180);
  g.font='15px "Microsoft YaHei"';g.textAlign='center';g.fillStyle='rgba(255,255,255,0.055)';
  g.fillText('FundsTrace',0,0);
  var d=document.createElement('div');d.id='watermark';
  d.style.cssText='position:fixed;inset:0;z-index:8;pointer-events:none;background-image:url('+c.toDataURL()+');background-repeat:repeat';
  document.body.appendChild(d);
}
buildWM();
(function(){
  var presentation=window.FundsGraphPresentation,labelGeometry=window.FundsGraphLabelGeometry,routing=window.FundsGraphRouting;
  var routeQuality=typeof FundsGraphRouteQuality==='undefined'?null:FundsGraphRouteQuality;
  function finite(value){return typeof value==='number'&&isFinite(value);}
  function point(value){return value&&finite(value.x)&&finite(value.y)?{x:value.x,y:value.y}:null;}
  function ratio(value){return finite(value)&&value>=0&&value<=1?value:null;}
  function color(value){return typeof value==='string'&&/^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i.test(value)?value:null;}
  function nodeStyle(node){
    if(node.img)return {};
    var input=node.style||{},data=node.data||{},role=data.out_cnt>0?(data.in_cnt>0?'mid':'src'):'sink';
    return {fill:color(input.fill)||{src:'#d77d79',mid:'#63b69d',sink:'#7ca6d5'}[role],
      stroke:color(input.stroke)||(data.is_main===1?'#e8c46a':data.is_same_name===1?'#a79be0':{src:'#e7a19a',mid:'#9bd6bf',sink:'#b0c8e5'}[role]),
      lineWidth:finite(input.lineWidth)&&input.lineWidth>=.5&&input.lineWidth<=5?input.lineWidth:data.is_main===1?2.8:1.5,
      shadowBlur:0};
  }
  function edgeStyle(input){
    var safe=presentation.sanitizeEdge(input),stroke=safe.stroke||'#7f8b99';
    return Object.assign({stroke:stroke,lineWidth:1.4,lineDash:[],lineCap:'round',lineJoin:'round',lineAppendWidth:8},safe,
      {endArrow:{path:'M 6,0 L 18,6 L 18,-6 Z',d:3,fill:stroke}});
  }
  var nodes=DATA.nodes.map(function(n){
    var raw=n.annotation||{},annotation=presentation.create({annotations:[{id:n.id,text:raw.text,anchor:raw.anchor,
      dx:raw.dx,dy:raw.dy,size:raw.size,fontFamily:raw.fontFamily,color:raw.color}]}).annotations[0]||null;
    var displayStyle=presentation.sanitizeNode(n.displayStyle||{});
    var o={id:n.id,x:n.x,y:n.y,label:n.label,size:n.size,style:nodeStyle(n),data:n.data,labelVisible:n.labelVisible,
      type:['circle','rect','diamond','ellipse'].indexOf(n.type)>=0?n.type:'circle',
      displayStyle:displayStyle,groups:n.groups||[],pinned:n.pinned===true,labelStyle:n.labelStyle||{},
      labelOffset:point(n.labelOffset),photoBorder:presentation.sanitizeNode(n.photoBorder),annotation:annotation,
      labelCfg:{position:'bottom',offset:6,style:presentation.effectiveLabel('node',n.labelStyle)}};
    if(n.img){o.type='image';o.img=n.img;}
    return o;});
  var simpleGraph=labelGeometry.isSimpleGraph({nodes:DATA.nodes,edges:DATA.edges});
  var edges=DATA.edges.map(function(e){return {source:e.source,target:e.target,type:e.type,
    controlPoints:(e.controlPoints&&e.controlPoints.length)?e.controlPoints:undefined,
    label:(e.label==null?'':e.label),data:e.data,labelVisible:e.labelVisible,style:edgeStyle(e.style),
    lx:finite(e.lx)?e.lx:null,ly:finite(e.ly)?e.ly:null,labelRatio:ratio(e.labelRatio),
    labelManual:e.labelManual===true,labelPlacement:e.labelPlacement==='above'?'above':e.labelPlacement==='inline'?'inline':null,
    curvePolicy:['compact-arc','screen-right','obstacle-aware'].indexOf(e.curvePolicy)>=0?e.curvePolicy:null,
    routeManual:typeof e.routeManual==='boolean'?e.routeManual:undefined,
    routeAutoEligible:typeof e.routeAutoEligible==='boolean'?e.routeAutoEligible:undefined,
    labelStyle:e.labelStyle||{},labelCfg:{autoRotate:false,style:presentation.effectiveLabel('edge',e.labelStyle)}};});
  function graphHeight(){
    var top=document.getElementById('exportHeader').getBoundingClientRect().height;
    document.getElementById('mount').style.top=top+'px';
    return Math.max(1,window.innerHeight-top);
  }
  var graph=new G6.Graph({container:'mount',width:window.innerWidth,height:graphHeight(),
    modes:{default:['drag-canvas','zoom-canvas','drag-node',
      // An edge whose records are counted on another edge names it on hover.
      {type:'edge-tooltip',offset:12,shouldBegin:function(e){var d=e.item&&e.item.getModel().data;return !!(d&&d.counted_on_text);},
       formatText:function(m){return '<div class="edge-tip">'+String(m.data.counted_on_text).replace(/[&<>"]/g,function(c){
         return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];})+'</div>';}}]},
    defaultNode:{type:'circle',size:32,labelCfg:{position:'bottom',offset:6,style:presentation.effectiveLabel('node')}},
    defaultEdge:{type:'quadratic',style:edgeStyle(),labelCfg:{autoRotate:false,style:presentation.effectiveLabel('edge')}}});
  graph.data({nodes:nodes,edges:edges});
  graph.render();
  // Accepted obstacle-aware routes keep their saved drawing and follow later
  // endpoint drags. Automatic default arcs migrate to the compact policy below.
  var routeFrames=new WeakMap();
  function routeFrame(item,positions){
    var m=item.getModel(),source=point(positions.get(m.source)),target=point(positions.get(m.target));
    var controls=m.controlPoints;
    if(!source||!target||!Array.isArray(controls)||!controls.length||!controls.every(point))return null;
    return {source:source,target:target,controls:controls.map(point)};
  }
  var originalPositions=new Map(graph.getNodes().map(function(item){var m=item.getModel();return [m.id,m];}));
  graph.getEdges().forEach(function(item){var frame=routeFrame(item,originalPositions);if(frame)routeFrames.set(item,frame);});
  function children(item){var group=item.getContainer();return group.get('children')||[];}
  function named(item,name){return children(item).find(function(shape){return shape.get('name')===name;});}
  function textPoint(item){var text=named(item,'text-shape');return text?point({x:text.attr('x'),y:text.attr('y')}):null;}
  function clearOffsets(item){
    children(item).forEach(function(shape){var saved=shape._fundsExportOffset;if(!saved)return;
      if(shape.attr('x')===saved.x&&shape.attr('y')===saved.y)shape.attr({x:saved.baseX,y:saved.baseY});
      delete shape._fundsExportOffset;
    });
  }
  function offsetLabel(item,dx,dy){
    children(item).forEach(function(shape){
      if(shape.get('name')!=='text-shape')return;
      var base=point({x:shape.attr('x'),y:shape.attr('y')});if(!base)return;
      shape.attr({x:base.x+dx,y:base.y+dy});
      shape._fundsExportOffset={baseX:base.x,baseY:base.y,x:base.x+dx,y:base.y+dy};
    });
  }
  function pathAt(item,value){
    var shape=item.getKeyShape&&item.getKeyShape();if(!shape||typeof shape.getPoint!=='function')return null;
    // Convert the same geometric path into a bounded arc-length ratio, including curves/loops.
    var points=[],lengths=[0],total=0;
    for(var i=0;i<=64;i++){
      var p=point(shape.getPoint(i/64));if(!p)return null;points.push(p);
      if(i){total+=Math.hypot(p.x-points[i-1].x,p.y-points[i-1].y);lengths.push(total);}
    }
    if(!total)return points[0];
    var target=value*total;
    for(var j=1;j<points.length;j++)if(lengths[j]>=target){
      var t=(target-lengths[j-1])/(lengths[j]-lengths[j-1]||1);
      // Retain the sampled arc-length ratio, then evaluate the real path
      // instead of placing manual text on an approximation's straight chord.
      return point(shape.getPoint((j-1+t)/64));
    }
    return points[points.length-1];
  }
  function decoration(item,name,kind,attrs){
    var existing=named(item,name),group=item.getContainer();
    if(!attrs){if(existing&&existing.remove)existing.remove();return;}
    if(existing)existing.attr(attrs);
    else if(typeof group.addShape==='function')existing=group.addShape(kind,{name:name,capture:false,attrs:attrs});
  }
  function identity(item){
    var m=item.getModel(),data=m.data||{},size=Array.isArray(m.size)?Math.max.apply(Math,m.size):m.size||32;
    var stroke=data.is_main===1?'#e8c46a':data.is_same_name===1?'#a79be0':null;
    decoration(item,'funds-identity-ring','circle',stroke?{x:0,y:0,r:size/2+2.5,stroke:stroke,lineWidth:1.2,fill:null,shadowBlur:0}:null);
    var border=m.photoBorder||{};
    decoration(item,'funds-photo-border','circle',m.type==='image'&&(border.stroke||border.lineWidth)?
      {x:0,y:0,r:size/2,stroke:border.stroke||stroke||'#7ca6d5',lineWidth:border.lineWidth||1.5,fill:null}:null);
  }
  function annotation(item){
    var m=item.getModel(),note=m.annotation;if(!note){decoration(item,'funds-node-annotation','text',null);return;}
    var body=item.getKeyShape&&item.getKeyShape(),text=named(item,'text-shape'),zoom=Math.abs(graph.getZoom?graph.getZoom():1)||1;
    var bodyBox=body&&body.getCanvasBBox&&body.getCanvasBBox(),labelBox=text&&text.getCanvasBBox&&text.getCanvasBBox();
    var size=Array.isArray(m.size)?Math.max.apply(Math,m.size):m.size||32;
    var y=note.anchor==='above'?-size/2-10/zoom:size/2+10/zoom;
    if(bodyBox&&[bodyBox.minX,bodyBox.minY,bodyBox.maxX,bodyBox.maxY].every(finite)&&typeof graph.getPointByCanvas==='function'){
      var edge=note.anchor==='above'?bodyBox.minY-10:Math.max(bodyBox.maxY,labelBox&&finite(labelBox.maxY)?labelBox.maxY:bodyBox.maxY)+10;
      y=graph.getPointByCanvas((bodyBox.minX+bodyBox.maxX)/2,edge).y-m.y;
    }else if(note.anchor!=='above'){
      var labelLocal=text&&text.getBBox&&text.getBBox();if(labelLocal&&finite(labelLocal.maxY))y=Math.max(y,labelLocal.maxY+10/zoom);
    }
    decoration(item,'funds-node-annotation','text',{x:note.dx,y:y+note.dy,text:note.text,fontSize:note.size,
      lineHeight:Math.round(note.size*1.4),fontFamily:note.fontFamily,fill:note.color,fontWeight:'normal',fontStyle:'normal',
      textAlign:'center',textBaseline:note.anchor==='above'?'bottom':'top'});
  }
  function applyGeometry(){
    graph.setAutoPaint(false);
    graph.getNodes().concat(graph.getEdges()).forEach(function(item){
      labelGeometry.plain(item);
      clearOffsets(item);
      var m=item.getModel(),isEdge=m.source!==undefined,base=textPoint(item),visible=m.labelVisible!==false;
      var text=named(item,'text-shape');if(text){if(!visible)text.hide();else if(text.show)text.show();}
      if(isEdge){
        var key=item.getKeyShape&&item.getKeyShape();
        // Automatic labels belong to the actual parameter midpoint. Only an
        // explicit manual path ratio retains a user-selected path position.
        var anchor=m.labelManual&&m.labelRatio!==null?pathAt(item,m.labelRatio)
          :key&&typeof key.getPoint==='function'?point(key.getPoint(.5)):base;
        var before=key&&typeof key.getPoint==='function'?point(key.getPoint(.49)):null;
        var after=key&&typeof key.getPoint==='function'?point(key.getPoint(.51)):null;
        var horizontal=before&&after&&Math.abs(after.y-before.y)<=Math.abs(after.x-before.x)*.12;
        var above=simpleGraph&&m.routeAutoEligible!==false&&m.labelPlacement!=='inline'&&horizontal;
        labelGeometry.placeEdge(item,{anchor:anchor,above:above,gap:4,style:m.style,visible:visible});
      }else{
        labelGeometry.placeNode(item,{zoom:graph.getZoom?graph.getZoom():1});
        identity(item);annotation(item);
        presentation.decorateNode(item,m.displayStyle,{groups:m.groups,pinned:m.pinned,ink:'#24394c'});
      }
      presentation.decorateLabel(item,m.labelStyle);
    });
    graph.setAutoPaint(true);graph.paint();
  }
  function automaticRoute(m){
    return m.routeManual!==true&&m.type==='quadratic'&&(m.routeManual===false
      ||['compact-arc','screen-right','obstacle-aware'].indexOf(m.curvePolicy)>=0
      ||!Array.isArray(m.controlPoints)||!m.controlPoints.length);
  }
  function updateCurves(event,initial,eligible){
    var positions=new Map(graph.getNodes().map(function(item){var m=item.getModel();return [m.id,m];}));
    var moved=event&&event.item&&event.item.getModel&&event.item.getModel().id;
    graph.getEdges().forEach(function(item){
      var m=item.getModel();
      if(!automaticRoute(m)||eligible&&!eligible.has(item))return;
      if(!initial&&(moved==null||m.source!==moved&&m.target!==moved))return;
      var source=point(positions.get(m.source)),target=point(positions.get(m.target));if(!source||!target)return;
      var controls,policy=m.curvePolicy;
      // Partial exports lack the complete source topology. Preserve their saved
      // geometry instead of inventing a new automatic route from fewer facts.
      var compactRoute=completeTopology&&m.routeAutoEligible!==false&&m.curvePolicy!=='obstacle-aware'
        &&(initial||m.curvePolicy==='compact-arc');
      if(compactRoute){
        // A self-relation or temporarily coincident endpoints has no directed
        // chord. Retain its drawing rather than collapsing it into a point.
        if(m.source===m.target||Math.hypot(target.x-source.x,target.y-source.y)<1e-9)return;
        var control=labelGeometry.compactControlPoint(source,target);if(!control)return;
        controls=[control];policy='compact-arc';
      }else{
        if(initial)return;
        var frame=routeFrames.get(item);if(!frame)return;
        controls=routing.rebase(frame.controls,frame.source,frame.target,source,target);
      }
      if(JSON.stringify(m.controlPoints||[])!==JSON.stringify(controls)||m.curvePolicy!==policy){
        if(typeof graph.updateItem==='function')graph.updateItem(item,{type:'quadratic',curvePolicy:policy,controlPoints:controls});
        else {m.type='quadratic';m.curvePolicy=policy;m.controlPoints=controls;}
      }
      if(compactRoute){var next=routeFrame(item,positions);if(next)routeFrames.set(item,next);}
    });
  }
  var completeTopology=!DATA.view||DATA.view.scope==='all'
    ||DATA.view.total_nodes===DATA.nodes.length&&DATA.view.total_edges===DATA.edges.length;
  var gatePositions=new Map(graph.getNodes().map(function(item){var m=item.getModel();return [m.id,point(m)];}));
  function worldBox(shape){
    if(!shape||typeof shape.getCanvasBBox!=='function'||typeof graph.getPointByCanvas!=='function')return null;
    var box;try{box=shape.getCanvasBBox();}catch(_){return null;}
    if(!box||![box.minX,box.minY,box.maxX,box.maxY].every(finite))return null;
    var corners=[[box.minX,box.minY],[box.minX,box.maxY],[box.maxX,box.minY],[box.maxX,box.maxY]];
    var values;try{values=corners.map(function(p){return point(graph.getPointByCanvas(p[0],p[1]));});}catch(_){return null;}
    if(!values.every(Boolean))return null;
    return {minX:Math.min.apply(Math,values.map(function(p){return p.x;})),
      minY:Math.min.apply(Math,values.map(function(p){return p.y;})),
      maxX:Math.max.apply(Math,values.map(function(p){return p.x;})),
      maxY:Math.max.apply(Math,values.map(function(p){return p.y;}))};
  }
  function actualScene(eligible){
    var scene={nodes:[],edges:[],qualityEdges:[],items:new Map()},boxes=[],valid=true,workLeft=120000,segmentsLeft=36000;
    function label(item){
      var m=item.getModel();if(m.labelVisible===false||!m.label)return null;
      var box=worldBox(named(item,'text-shape'));if(!box)valid=false;else boxes.push(box);return box;
    }
    graph.getNodes().forEach(function(item){
      var m=item.getModel(),p=point(m),body=worldBox(item.getKeyShape&&item.getKeyShape()),text=label(item);
      if(!p||!body){valid=false;return;}boxes.push(body);
      scene.nodes.push({id:m.id,x:p.x,y:p.y,body:body,label:text});
    });
    graph.getEdges().forEach(function(item,index){
      if(!valid)return;
      var m=item.getModel(),id=String(index),key=item.getKeyShape&&item.getKeyShape(),path=key&&key.attr('path');
      var sampled=routeQuality.sample(path,{steps:24,maxSegments:Math.max(1,Math.min(4096,segmentsLeft)),
        maxWork:Math.max(1,workLeft)}),text=label(item);
      workLeft-=sampled.work;segmentsLeft-=sampled.segments.length;
      if(!sampled.valid||sampled.truncated||workLeft<0||segmentsLeft<0){valid=false;return;}boxes.push(sampled.bounds);
      scene.items.set(id,item);
      scene.qualityEdges.push({id:id,source:m.source,target:m.target,path:path,label:text});
      scene.edges.push({id:id,source:m.source,target:m.target,type:m.type,controlPoints:m.controlPoints||[],
        manual:!eligible.has(item),sampledPoints:sampled.points,
        labelWidth:text?text.maxX-text.minX:0,labelHeight:text?text.maxY-text.minY:0,
        labelRatio:m.labelManual?m.labelRatio:null,labelAnchor:text?{x:(text.minX+text.maxX)/2,y:(text.minY+text.maxY)/2}:null});
    });
    if(!valid||!boxes.length)return null;
    scene.bounds={minX:Math.min.apply(Math,boxes.map(function(b){return b.minX;})),
      minY:Math.min.apply(Math,boxes.map(function(b){return b.minY;})),
      maxX:Math.max.apply(Math,boxes.map(function(b){return b.maxX;})),
      maxY:Math.max.apply(Math,boxes.map(function(b){return b.maxY;}))};
    return scene;
  }
  function measure(scene){
    return scene&&routeQuality.evaluate({nodes:scene.nodes,edges:scene.qualityEdges,maxChecks:120000,steps:24});
  }
  function noWorse(before,after){
    if(!before||!after||!before.valid||!after.valid||!before.coverage.complete||!after.coverage.complete)return false;
    var kinds=['edgeNode','labelNode','edgeNodeLabel','edgeLabel','labelOverlap','collinearOverlap','crossings'];
    if(kinds.some(function(key){return after.counts[key]>before.counts[key];}))return false;
    var prior=before.collisionKeys,next=after.collisionKeys;
    // This self-contained export embeds the matching evaluator. Missing or
    // incomplete identities cannot certify that a different label stayed clear.
    if(!prior||!next)return false;
    return kinds.every(function(kind){
      var oldKeys=prior[kind],newKeys=next[kind];
      if(!Array.isArray(oldKeys)||!Array.isArray(newKeys)||oldKeys.length!==before.counts[kind]
        ||newKeys.length!==after.counts[kind]||!oldKeys.concat(newKeys).every(function(key){return typeof key==='string';}))return false;
      var known=new Set(oldKeys),current=new Set(newKeys);
      return known.size===oldKeys.length&&current.size===newKeys.length
        &&newKeys.every(function(key){return known.has(key);});
    });
  }
  function improveRoutes(event,initial){
    var moved=event&&event.item&&event.item.getModel&&event.item.getModel().id;
    if(!initial){
      var node=graph.getNodes().find(function(item){return item.getModel().id===moved;}),next=node&&point(node.getModel()),last=gatePositions.get(moved);
      if(!next||last&&next.x===last.x&&next.y===last.y)return;
      gatePositions.set(moved,next);
    }
    if(!completeTopology){graph._fundsRouteQuality={accepted:false,reason:'partial-topology'};return;}
    if(!routeQuality||!routing){graph._fundsRouteQuality={accepted:false,reason:'missing-quality'};return;}
    if(graph.getEdges().length>1500||graph.getNodes().length>3000){
      graph._fundsRouteQuality={accepted:false,reason:'obstacle-budget'};return;}
    var eligible=new Set(graph.getEdges().filter(function(item){
      var m=item.getModel();return automaticRoute(m)&&m.routeAutoEligible!==false&&m.source!==m.target
        &&(!initial||m.curvePolicy!=='obstacle-aware')&&(initial||m.source===moved||m.target===moved);
    }));
    if(!eligible.size)return;
    if(eligible.size>320){graph._fundsRouteQuality={accepted:false,reason:'route-budget'};return;}
    var beforeScene=actualScene(eligible),before=measure(beforeScene);
    if(!beforeScene||!before||!before.valid||!before.coverage.complete){
      graph._fundsRouteQuality={before:before,accepted:false,reason:beforeScene?'quality-budget':'missing-geometry'};return;}
    var saved=new Map(),positions=new Map(graph.getNodes().map(function(item){var m=item.getModel();return [m.id,m];}));
    eligible.forEach(function(item){var m=item.getModel();saved.set(item,{type:m.type,curvePolicy:m.curvePolicy,
      controlPoints:(m.controlPoints||[]).map(point),frame:routeFrames.get(item)});});
    function restore(){
      saved.forEach(function(prior,item){
        graph.updateItem(item,{type:prior.type,curvePolicy:prior.curvePolicy,controlPoints:prior.controlPoints});
        if(prior.frame)routeFrames.set(item,prior.frame);else routeFrames.delete(item);
      });applyGeometry();
    }
    try{
      if(initial){updateCurves(null,true,eligible);applyGeometry();}
      var proposalScene=actualScene(eligible);
      if(!proposalScene)throw new Error('missing-geometry');
      var proposal=routing.plan({nodes:proposalScene.nodes,edges:proposalScene.edges,conservative:true,
        routingBounds:beforeScene.bounds,maxChecks:120000,maxEdges:320,maxObstacleEdges:1500,maxObstacleSegments:36000});
      if(proposal.stats.limited)throw new Error('quality-budget');
      proposal.routes.forEach(function(route){
        var item=proposalScene.items.get(route.id);if(!eligible.has(item))return;
        graph.updateItem(item,{type:'quadratic',curvePolicy:'obstacle-aware',controlPoints:route.controlPoints});
      });applyGeometry();
      var afterScene=actualScene(eligible),after=measure(afterScene),box=beforeScene.bounds;
      var changed=Array.from(saved).filter(function(entry){var m=entry[0].getModel(),prior=entry[1];
        return m.curvePolicy!==prior.curvePolicy||JSON.stringify(m.controlPoints||[])!==JSON.stringify(prior.controlPoints);});
      var within=afterScene&&changed.every(function(entry){
        var item=entry[0],data=afterScene.qualityEdges.find(function(edge){return afterScene.items.get(edge.id)===item;});
        if(!data)return false;var sampled=routeQuality.sample(data.path,{steps:24,maxSegments:4096});
        return sampled.valid&&!sampled.truncated&&sampled.points.every(function(p){return p.x>=box.minX-1e-6
          &&p.x<=box.maxX+1e-6&&p.y>=box.minY-1e-6&&p.y<=box.maxY+1e-6;})
          &&(!data.label||data.label.minX>=box.minX-1e-6&&data.label.maxX<=box.maxX+1e-6
            &&data.label.minY>=box.minY-1e-6&&data.label.maxY<=box.maxY+1e-6);
      });
      var accepted=within&&noWorse(before,after);
      if(!accepted)restore();
      else changed.forEach(function(entry){var frame=routeFrame(entry[0],positions);if(frame)routeFrames.set(entry[0],frame);});
      graph._fundsRouteQuality={before:before,after:accepted?after:before,proposed:accepted?null:after,
        accepted:accepted,changed:accepted?changed.length:0,planner:proposal.stats,
        reason:accepted?'actual-quality-retained':'actual-quality-regression'};
    }catch(error){restore();graph._fundsRouteQuality={before:before,after:before,accepted:false,reason:error.message||'route-recovery'};}
  }
  function afterDrag(event){
    simpleGraph=labelGeometry.isSimpleGraph({
      nodes:graph.getNodes().map(function(item){return item.getModel();}),
      edges:graph.getEdges().map(function(item){return item.getModel();})});
    updateCurves(event);applyGeometry();
  }
  applyGeometry();
  graph.on('node:drag',afterDrag);
  graph.on('node:dragend',function(event){afterDrag(event);improveRoutes(event,false);});
  graph.on('viewportchange',applyGeometry);
  var refit=function(){try{
    var legend=document.getElementById('legend'),bounds=legend&&typeof legend.getBoundingClientRect==='function'?legend.getBoundingClientRect():null;
    var height=bounds&&finite(bounds.height)?bounds.height:legend&&finite(legend.offsetHeight)?legend.offsetHeight:0;
    graph.fitView([40,40,Math.max(40,height+28),40]);
  }catch(e){}};
  refit();
  improveRoutes(null,true);
  setTimeout(refit,150);
  window.__g=graph;
  window.addEventListener('resize',function(){try{graph.changeSize(window.innerWidth,graphHeight());refit();}catch(e){}});
  graph.on('node:dblclick',refit);
})();
</script></body></html>"""


if __name__ == "__main__":
    import webbrowser

    import uvicorn
    port = int(os.environ.get("FUND_PORT", "8300"))
    url = f"http://127.0.0.1:{port}"
    # 打包运行（双击 exe）时自动打开浏览器；源码调试时不弹
    if getattr(sys, "frozen", False):
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
        print(f"FundsTrace FundsTrace | {url} （浏览器将自动打开，关闭本窗口即退出系统）")
    uvicorn.run(app, host="127.0.0.1", port=port)
