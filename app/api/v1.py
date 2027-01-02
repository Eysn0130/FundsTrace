"""Stable v1 routes; the legacy /api endpoints remain independently mounted."""
import logging
import sqlite3
from types import SimpleNamespace
from typing import Annotated, Literal

import duckdb
from fastapi import APIRouter, File, Path, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from urllib.parse import quote
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException

from app.services import assistance, cases, imports, import_intake_queue, import_ready_evidence, import_report, upgrade_reread
from app import diagnostics, disk_space, evidence_resolution, foreground, table_import
from .models import SubaccountColumnAction, ReportedResidenceAction, OpeningReplyAction
from .models import (ApiError, Case, CaseCreate, CaseList, CaseStats, CommitRequest,
                     CommitStarted, CurrencyQuestionList, DateQuestionList, FlowPage, ImportAnswersRequest, TableQuestionList, ImportJob, ImportPreview, RepreviewRequest, RowDirectionPage, RowDirectionsRequest,
                     ImportSessionList, CleanupRequest, CleanupResult, FlowSourceList, ImportRecordPage, ImportReviewPage, ResolutionRegistry)
from .models import ImportIntakeBinding, ImportIntakeForget, ImportIntakeList, ImportIntakeRequest, ImportIntakeStored
from .models import ImportReport, ImportReportIntegrity, ImportReportRecords, ImportReportAccountOptions, ImportSourceMetadata, WithdrawnImport
from .models import MirrorCoupleDecisionRequest, MirrorCoupleDecisionResult, MirrorDecisionRequest, MirrorDecisionResult, MirrorPairPage, MirrorPossibleDecisionRequest, MirrorPossibleList, RereadApplyRequest, RereadRevertRequest, RereadStatus
from .models import SameSideDecisionRequest, SameSideDecisionResult, SameSidePairPage
from .models import DecisionReasonClasses
from .models import ImportRowCompareRequest, ImportRowComparison, ImportSignedAmountReview
from .models import (ImportRecordedClock, ImportRecordedClockRequest, ImportReadyEvidence, ImportReadyProposal, ImportReadyProposalRequest, ImportReadyReadRequest,
                     ImportReadyVerdict, ImportReadyVerifyRequest)
from .models import ImportLayoutApplyRequest, ImportLayoutReadRequest, ImportLayoutTrial, ImportLayoutTrialRequest, ImportLayoutWindow
from .models import (AssistancePacket, ImportAssistanceRequest, ImportBalanceRoleTrialRequest, ImportModelTrialRequest, ImportPostingRoleTrialRequest, ImportReferenceTrialRequest,
                     ModelTrialResult, ModelTrialStatus, ReviewAssistanceRequest)
from .models import ColumnApplyRequest, ColumnApplyResult, ColumnMappingReview, ColumnMemory, ColumnSuggestionValues, ColumnUseAskRequest, ColumnUseAsked, ColumnUseDecisions, DecisionStatus
from .models import (ImportColumnEvidence, ImportColumnEvidenceRequest, IntakeReceipt, TrialReceiptHistory,
                     TrialTraceLookupRequest, TrialTraceLookupResult)


def error_response(status, code, message):
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def http_error_response(error):
    if explained := disk_space.explain(error):  # A body that could not be spooled comes as a plain 400.
        return error_response(*explained)
    if error.headers and error.headers.get("X-FundsTrace-Case") == "waits":
        return error_response(error.status_code, "case_waits", error.detail)
    messages = {400: "请求无效，请检查输入", 403: "系统未激活，请先完成激活", 404: "资源不存在，请重新选择",
                405: "请求方法不支持", 413: "文件过大，请拆分后重新上传"}
    response = error_response(error.status_code, f"http_{error.status_code}",
                              messages.get(error.status_code, "请求失败，请检查输入后重试"))
    if error.status_code == 405 and error.headers and "Allow" in error.headers:
        response.headers["Allow"] = error.headers["Allow"]
    return response


def install_error_handlers(app):
    """Cover routing-level 404/405 while preserving legacy exception handling."""
    fallback = app.exception_handlers.get(HTTPException, http_exception_handler)

    @app.exception_handler(HTTPException)
    async def versioned_http_exception(request, error):
        if request.url.path == "/api/v1" or request.url.path.startswith("/api/v1/"):
            return http_error_response(error)
        if explained := disk_space.explain(error):
            return JSONResponse(status_code=explained[0], content={"detail": explained[2]}, headers=getattr(error, "headers", None))
        return await fallback(request, error)

    @app.middleware("http")
    async def room_to_write(request, call_next):
        if not disk_space.refuses(request.method, request.url.path):
            return await call_next(request)
        async for _ in request.stream():  # Read to its end and not kept, or the sender sees a broken connection.
            pass
        if request.url.path.startswith("/api/v1/"):
            return error_response(409, "disk_low", disk_space.REFUSED)
        return JSONResponse(status_code=409, content={"detail": disk_space.REFUSED})

    # The older routes: what a full disk broke says so, and any other failure stays the server's.
    async def failed_write(request, error):
        if (explained := disk_space.explain(error)) is None:
            raise error
        status, _, message = explained
        diagnostics.record("api_failed", error=error, method=request.method, route=getattr(request.scope.get("route"), "path", None))
        return JSONResponse(status_code=status, content={"detail": message})

    for failure in (duckdb.Error, sqlite3.Error, OSError):
        app.add_exception_handler(failure, failed_write)


def _failure_kind(error):
    """file: the reader refused the file itself. One rule for the response header and for the selection list."""
    return getattr(error, "failure_kind", "file" if error.code in {
        "unsupported_file_type", "file_too_large", "directory_file_count", "unsafe_directory_path",
        "duplicate_directory_path"} else "unknown")


class ContractRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request):
            try:
                return await handler(request)
            except cases.ServiceError as error:
                response = error_response(error.status, error.code, error.message)
                response.headers["X-FundsTrace-Import-Failure-Kind"] = _failure_kind(error)
                return response
            except RequestValidationError:
                return error_response(422, "invalid_request", "请求参数无效，请检查案件、页码和必填字段")
            except HTTPException as error:
                return http_error_response(error)
            except Exception as error:
                route = request.scope.get("route")
                diagnostics.record("api_failed", error=error, method=request.method,
                                   route=getattr(route, "path", None),
                                   import_id=request.path_params.get("import_id"))
                if explained := disk_space.explain(error):
                    return error_response(*explained)
                return error_response(500, "internal_error", "操作失败，请重试；若持续失败，请联系维护人员")
        return wrapped


ERROR_RESPONSES = {status: {"model": ApiError, "description": description} for status, description in {
    400: "Invalid file or request", 403: "Application is not activated", 404: "Case, session or source not found",
    405: "HTTP method is not supported", 409: "State conflict or source unavailable", 422: "Invalid parameters or mapping",
    500: "Operation failed safely",
}.items()}
router = APIRouter(prefix="/api/v1", tags=["v1"], route_class=ContractRoute, responses=ERROR_RESPONSES)
CaseId = Annotated[str, Path(pattern=r"^[1-9][0-9]{0,18}$")]
ImportId = Annotated[str, Path(pattern=r"^[0-9a-f]{12,32}$")]
IntakeEntryId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


@router.get("/cases", response_model=CaseList, response_model_exclude_unset=True, operation_id="v1_list_cases")
def list_cases(with_counts: bool = False):
    return cases.list_cases(with_counts)


@router.post("/cases", response_model=Case, status_code=201, operation_id="v1_create_case")
def create_case(body: CaseCreate):
    return cases.create_case(body.name)


@router.get("/cases/{case_id}/stats", response_model=CaseStats, response_model_exclude_unset=True, operation_id="v1_case_stats")
def stats(case_id: CaseId):
    return cases.stats(case_id)


@router.get("/cases/{case_id}/flows", response_model=FlowPage, operation_id="v1_list_flows")
def flows(case_id: CaseId, account: str = "", kw: str = "", page: int = Query(1, ge=1, le=2_147_483_647),
          page_size: int = Query(50, ge=1, le=200), granularity: Literal["events", "observations"] = "events",
          time_from: str = "", time_to: str = "", min_amount: str | None = None, max_amount: str | None = None,
          currency: str | None = Query(None, max_length=100),
          sort: Literal["time_desc", "time_asc", "amount_desc", "amount_asc"] = "time_desc"):
    return cases.flows(case_id, account, kw, page, page_size, granularity, time_from=time_from, time_to=time_to,
                       min_amount=min_amount, max_amount=max_amount, currency=currency, sort=sort)


@router.get("/cases/{case_id}/flows/{flow_id}/sources", response_model=FlowSourceList, operation_id="v1_flow_sources")
def flow_sources(case_id: CaseId, flow_id: CaseId, page: int = Query(1, ge=1, le=2_147_483_647),
                 page_size: int = Query(50, ge=1, le=200)):
    return cases.flow_sources(case_id, flow_id, page, page_size)


@router.get("/cases/{case_id}/sources/{source_id}/file", operation_id="v1_source_file", response_class=StreamingResponse,
            responses={200: {"description": "Verified original source bytes", "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
def source_file(case_id: CaseId, source_id: ImportId):
    source, filename = imports.get_source_file(case_id, source_id)

    def chunks():
        try:
            while block := source.read(1024 * 1024):
                yield block
        finally:
            source.close()

    return StreamingResponse(chunks(), media_type="application/octet-stream", background=BackgroundTask(source.close),
                             headers={"Cache-Control": "no-store", "Content-Disposition": f"attachment; filename*=utf-8''{quote(filename, safe='')}"})


@router.get("/cases/{case_id}/sources/{source_id}/metadata", response_model=ImportSourceMetadata, operation_id="v1_source_metadata")
def source_metadata(case_id: CaseId, source_id: ImportId):
    return imports.source_metadata(case_id, source_id)


@router.delete("/cases/{case_id}/sources/{source_id}/operation", response_model=WithdrawnImport, operation_id="v1_withdraw_source")
def withdraw_source(case_id: CaseId, source_id: ImportId, request: Request,
                    expected_batch_id: str = Query(..., pattern=r"^[1-9][0-9]{0,18}$")):
    return imports.withdraw_source(case_id, source_id, expected_batch_id,
                                   operation_id=request.headers.get("X-FundsTrace-Withdrawal"))


@router.post("/cases/{case_id}/mirror-decisions", response_model=MirrorDecisionResult, operation_id="v1_mirror_decision")
def mirror_decision(case_id: CaseId, body: MirrorDecisionRequest):
    """Decide whether a pending group of two-ledger records is one transfer."""
    from app import mirror_pairs
    cases.require_case(case_id)
    return mirror_pairs.decide(int(case_id), body.group_key, body.member_ids, body.verdict, body.analysis_revision,
                               scope=body.scope)


@router.post("/cases/{case_id}/mirror-couple-decisions", response_model=MirrorCoupleDecisionResult, operation_id="v1_mirror_couple_decision")
def mirror_couple_decision(case_id: CaseId, body: MirrorCoupleDecisionRequest):
    """Answer several like questions between two books at once, each stored on its own."""
    from app import mirror_couple_card
    cases.require_case(case_id)
    return mirror_couple_card.decide(int(case_id), body.group_key, [(one.group_key, one.payer_id, one.payee_id) for one in body.pairs],
                                     body.verdict, body.analysis_revision)


@router.get("/cases/{case_id}/mirror-possible", response_model=MirrorPossibleList, operation_id="v1_mirror_possible")
def mirror_possible_pairs(case_id: CaseId, offset: int = Query(0, ge=0, le=1_000_000), one: str | None = Query(None, min_length=1, max_length=200),
                          two: str | None = Query(None, min_length=1, max_length=200), start: int = Query(0, ge=0, le=10_000_000)):
    """The pairs that may be one transfer and about which nobody is asked, by the two books; with ``one`` and ``two``, more of theirs."""
    from app import analysis_snapshot, db, mirror_possible
    cases.require_case(case_id)
    with db._lock:
        return {**mirror_possible.listed(int(case_id), offset, (one, two) if one and two else None, start),
                "analysis_revision": analysis_snapshot.revision(int(case_id))}


@router.post("/cases/{case_id}/mirror-possible-decisions", response_model=MirrorCoupleDecisionResult, operation_id="v1_mirror_possible_decision")
def mirror_possible_decision(case_id: CaseId, body: MirrorPossibleDecisionRequest):
    """Answer pairs of the list nobody is asked about, each stored on its own."""
    from app import mirror_possible
    cases.require_case(case_id)
    return mirror_possible.decide(int(case_id), [(one.payer_id, one.payee_id) for one in body.pairs], body.verdict, body.analysis_revision)


@router.get("/cases/{case_id}/mirror-groups/{group_key}/pairs", response_model=MirrorPairPage,
            operation_id="v1_mirror_group_pairs")
def mirror_group_pairs(case_id: CaseId, group_key: str = Path(pattern=r"^[0-9a-f]{32}$"),
                       offset: int = Query(0, ge=0, le=1_000_000), limit: int = Query(20, ge=1, le=64),
                       anchor: str | None = Query(None, pattern=r"^[1-9][0-9]{0,18}$")):
    """Candidate pairs of one pending same-pair group, a page at a time."""
    from app import analysis_snapshot, db, mirror_pairs
    cases.require_case(case_id)
    with db._lock:
        page = mirror_pairs.pair_page(int(case_id), group_key, offset, limit, anchor)
        return {**page, "analysis_revision": analysis_snapshot.revision(int(case_id))}


@router.post("/cases/{case_id}/same-side-decisions", response_model=SameSideDecisionResult,
             operation_id="v1_same_side_decision")
def same_side_decision(case_id: CaseId, body: SameSideDecisionRequest):
    """Answer whether two same-side flows of a pending group are one payment."""
    from app import same_side_pairs
    cases.require_case(case_id)
    return same_side_pairs.decide(int(case_id), body.group_key, body.member_ids, body.verdict, body.analysis_revision,
                                  scope=body.scope)


@router.get("/cases/{case_id}/same-side-groups/{group_key}/pairs", response_model=SameSidePairPage,
            operation_id="v1_same_side_group_pairs")
def same_side_group_pairs(case_id: CaseId, group_key: str = Path(pattern=r"^[0-9a-f]{32}$"),
                          offset: int = Query(0, ge=0, le=1_000_000), limit: int = Query(20, ge=1, le=64),
                          anchor: str | None = Query(None, pattern=r"^[1-9][0-9]{0,18}$")):
    """Pairs of one same-side pending group, a page at a time."""
    from app import analysis_snapshot, db, same_side_pairs
    from app.services.cases import ServiceError
    cases.require_case(case_id)
    with db._lock:
        page = same_side_pairs.pair_page(int(case_id), group_key, offset, limit, anchor)
        if page is None:
            raise ServiceError(404, "same_side_group_changed", "同侧待核分组已变化，请重新打开追踪核对")
        return {**page, "analysis_revision": analysis_snapshot.revision(int(case_id))}


@router.get("/cases/{case_id}/imports", response_model=ImportSessionList, operation_id="v1_import_sessions")
def sessions(case_id: CaseId, limit: int = Query(100, ge=1, le=200),
             import_id: str | None = Query(None, pattern=r"^[0-9a-f]{12,32}$")):
    return imports.list_sessions(case_id, limit, import_id)


@router.get("/cases/{case_id}/imports/{source_id}/records", response_model=ImportRecordPage,
            operation_id="v1_import_records")
def records(case_id: CaseId, source_id: ImportId, page: int = Query(1, ge=1, le=2_147_483_647),
            page_size: int = Query(100, ge=1, le=200),
            disposition: Literal["imported", "duplicate", "review", "unresolved", "non_monetary", "cancelled", "non_transaction", "auxiliary", "removed"] | None = None,
            member_path: str | None = Query(None, min_length=1, max_length=4096), include_preview: bool = False,
            source_row: int | None = Query(None, ge=1, le=2_147_483_647),
            pdf_page: int | None = Query(None, ge=1, le=2_147_483_647)):
    result = imports.list_records(case_id, source_id, page, page_size, disposition, member_path, include_preview, source_row,
                                pdf_page=pdf_page)
    from app.services import book_scope
    if (books := book_scope.active) and len(result["items"]) == 1 and result["items"][0].get("flow_id"):
        books.seal_revision(source_id,result["items"][0]["flow_id"])
    return result


@router.get('/cases/{case_id}/imports/{source_id}/review', response_model=ImportReviewPage,
            operation_id='v1_import_review')
def review(case_id: CaseId, source_id: ImportId, member_path: str = Query(..., min_length=1, max_length=4096),
           view: Literal['all', 'review', 'accepted'] = 'all', page: int = Query(1, ge=1, le=2_147_483_647),
           page_size: int = Query(50, ge=1, le=50), issue_index: int | None = Query(None, ge=1, le=2_147_483_647)):
    return imports.review_records(case_id, source_id, member_path, view, page, page_size, issue_index)


@router.post("/cases/{case_id}/imports/{source_id}/review/compare", response_model=ImportRowComparison,
             operation_id="v1_import_review_compare")
def compare_import_rows(case_id: CaseId, source_id: ImportId, body: ImportRowCompareRequest, request: Request, response: Response):
    _require_desktop_trial(request)
    response.headers["Cache-Control"] = "no-store"
    from app.services import trial_pair_comparison

    return trial_pair_comparison.compare(case_id, source_id, body)


@router.get("/cases/{case_id}/imports/{source_id}/review/signed-amounts",
            response_model=ImportSignedAmountReview | None, operation_id="v1_import_review_signed_amounts")
def import_review_signed_amounts(case_id: CaseId, source_id: ImportId, request: Request, response: Response,
                                 member_path: str = Query(..., min_length=1, max_length=4096)):
    _require_desktop_trial(request)
    response.headers["Cache-Control"] = "no-store"
    from app.services import signed_amount_review

    return signed_amount_review.review(case_id, source_id, member_path)


@router.get('/cases/{case_id}/imports/{source_id}/report', response_model=ImportReport, operation_id='v1_import_funds_report')
def funds_report(case_id: CaseId, source_id: ImportId, member_path: str = Query(...,min_length=1,max_length=4096),
                 currency: str | None = Query(None,max_length=16), account: str | None = Query(None,max_length=4096),
                 page: int = Query(1,ge=1,le=2_147_483_647), page_size: int = Query(20,ge=1,le=50),
                 accounts_page: int | None = Query(None,ge=1,le=2_147_483_647),relations_page: int | None = Query(None,ge=1,le=2_147_483_647),
                 timeline_grain: Literal['auto','day','month','year'] = 'auto',timeline_page: int = Query(1,ge=1,le=2_147_483_647),
                 peer_account: str | None = Query(None,max_length=4096),
                 timeline_scope: Literal['all','selected','except'] = 'all',timeline_accounts: list[str] = Query(default=[],max_length=200),
                 timeline_search: str = Query('',max_length=200),
                 expected_revision: str | None = Query(None,pattern=r'^[0-9a-f]{32}$')):
    return import_report.report(case_id,source_id,member_path,currency,account,page,page_size,expected_revision,accounts_page,relations_page,timeline_grain,timeline_page,peer_account,timeline_scope,timeline_accounts,timeline_search)


@router.get('/cases/{case_id}/imports/{source_id}/report/accounts',response_model=ImportReportAccountOptions,operation_id='v1_import_funds_accounts')
def funds_account_options(case_id: CaseId,source_id: ImportId,member_path: str = Query(...,min_length=1,max_length=4096),
                          expected_revision: str = Query(...,pattern=r'^[0-9a-f]{32}$'),currency: str = Query(...,max_length=16),
                          account: str | None = Query(None,max_length=4096),search: str = Query('',max_length=200),
                          page: int = Query(1,ge=1,le=2_147_483_647),page_size: int = Query(20,ge=1,le=50)):
    return import_report.account_options(case_id,source_id,member_path,expected_revision,currency,account,search,page,page_size)


@router.post('/cases/{case_id}/imports/{source_id}/report/verify',response_model=ImportReportIntegrity,operation_id='v1_import_funds_verify')
def funds_verify(case_id: CaseId,source_id: ImportId,member_path: str = Query(...,min_length=1,max_length=4096),
                 expected_revision: str = Query(...,pattern=r'^[0-9a-f]{32}$')):
    return import_report.verify(case_id,source_id,member_path,expected_revision)


@router.get('/cases/{case_id}/imports/{source_id}/report/records',response_model=ImportReportRecords,operation_id='v1_import_funds_records')
def funds_records(case_id: CaseId,source_id: ImportId,member_path: str = Query(...,min_length=1,max_length=4096),
                  expected_revision: str = Query(...,pattern=r'^[0-9a-f]{32}$'),currency: str | None = Query(None,max_length=16),
                  account: str | None = Query(None,max_length=4096),counterparty: str | None = Query(None,max_length=4096),
                  direction: Literal['in','out'] | None = None,page: int = Query(1,ge=1,le=2_147_483_647),page_size: int = Query(50,ge=1,le=50),
                  timeline_scope: Literal['all','selected','except'] = 'all',timeline_accounts: list[str] = Query(default=[],max_length=200),
                  time_start: str | None = Query(None,max_length=48),time_end: str | None = Query(None,max_length=48),time_basis: Literal['utc','unqualified'] | None = None,timeline_search: str = Query('',max_length=200)):
    return import_report.records(case_id,source_id,member_path,expected_revision,currency,account,counterparty,direction,page,page_size,timeline_scope,timeline_accounts,time_start,time_end,time_basis,timeline_search)


@router.get('/cases/{case_id}/imports/{source_id}/report/document',operation_id='v1_import_funds_document',
            response_class=StreamingResponse,responses={200:{'description':'Current-view member funds brief, bounded pages explicitly labeled',
                'content':{'text/html':{'schema':{'type':'string','format':'binary'}}}}})
def funds_document(case_id: CaseId,source_id: ImportId,member_path: str = Query(...,min_length=1,max_length=4096),
                   expected_revision: str = Query(...,pattern=r'^[0-9a-f]{32}$'),currency: str | None = Query(None,max_length=16),
                   account: str | None = Query(None,max_length=4096),page: int = Query(1,ge=1,le=2_147_483_647),page_size: int = Query(20,ge=1,le=50),
                   timeline_grain: Literal['auto','day','month','year'] = 'auto',timeline_page: int = Query(1,ge=1,le=2_147_483_647),
                   peer_account: str | None = Query(None,max_length=4096),
                   timeline_scope: Literal['all','selected','except'] = 'all',timeline_accounts: list[str] = Query(default=[],max_length=200),timeline_search: str = Query('',max_length=200),
                   accounts_page: int | None = Query(None,ge=1,le=2_147_483_647),relations_page: int | None = Query(None,ge=1,le=2_147_483_647)):
    content=import_report.document(case_id,source_id,member_path,expected_revision,currency=currency,account=account,page=page,page_size=page_size,accounts_page=accounts_page,relations_page=relations_page,
        timeline_grain=timeline_grain,timeline_page=timeline_page,peer_account=peer_account,timeline_scope=timeline_scope,timeline_accounts=timeline_accounts,timeline_search=timeline_search)
    return StreamingResponse(iter([content]),media_type='text/html; charset=utf-8',headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote('资金统计分析简报.html')})


@router.get("/cases/{case_id}/sources/{source_id}/report", operation_id="v1_import_report",
            response_class=StreamingResponse, responses={200: {"description": "Complete source disposition report",
                "content": {"application/json": {"schema": {"type": "string", "format": "binary"}}}}})
def report(case_id: CaseId, source_id: ImportId):
    stream, filename = imports.get_disposition_report(case_id, source_id)

    def chunks():
        try:
            while block := stream.read(1024 * 1024):
                yield block
        finally:
            stream.close()

    return StreamingResponse(chunks(), media_type="application/json", background=BackgroundTask(stream.close),
                             headers={"Cache-Control": "no-store", "Content-Disposition": f"attachment; filename*=utf-8''{quote(filename, safe='')}"})


@router.get("/cases/{case_id}/imports/selections", response_model=ImportIntakeList, operation_id="v1_import_selection_pending")
def intake_pending(case_id: CaseId):
    return import_intake_queue.pending(case_id)


@router.post("/cases/{case_id}/imports/selections", response_model=ImportIntakeList, operation_id="v1_import_selection_record")
def intake_record(case_id: CaseId, body: ImportIntakeRequest):
    return import_intake_queue.record(case_id, body.group_id, [entry.model_dump() for entry in body.entries])


@router.post("/cases/{case_id}/imports/selections/{entry_id}/sessions", response_model=ImportIntakeList,
             operation_id="v1_import_selection_bind")
def intake_bind(case_id: CaseId, entry_id: IntakeEntryId, body: ImportIntakeBinding):
    return import_intake_queue.bind(case_id, entry_id, body.import_ids, body.automatic, read_directly=True)


@router.put("/cases/{case_id}/imports/selections/{entry_id}/files/{ordinal}", response_model=ImportIntakeStored,
            operation_id="v1_import_selection_store", openapi_extra={"requestBody": {"required": True, "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
async def intake_store(case_id: CaseId, entry_id: IntakeEntryId, request: Request, ordinal: int = Path(ge=0, le=999)):
    return await import_intake_queue.store(case_id, entry_id, ordinal, request.stream())


@router.post("/cases/{case_id}/imports/selections/{entry_id}/preview", response_model=ImportPreview,
             operation_id="v1_import_selection_preview")
async def intake_preview(case_id: CaseId, entry_id: IntakeEntryId, request: Request):
    """Preview an entry from its kept copy, exactly as the same files uploaded now would be."""
    entry, kept = await run_in_threadpool(import_intake_queue.claim, case_id, entry_id)
    opened = []
    try:
        try:
            for name, path in kept:
                opened.append(SimpleNamespace(filename=name, file=open(path, "rb")))
            value = await (directory_upload(case_id, request, opened) if entry["directory"] else upload(case_id, request, opened[0]))
        finally:
            for file in opened:
                file.file.close()
    except cases.ServiceError as failure:
        # Not a statement: the copy is given up. Busy: it is asked for again in a moment.
        if failure.status == 400:
            await run_in_threadpool(import_intake_queue.refused, case_id, entry_id, _failure_kind(failure) == "file")
        else:
            await run_in_threadpool(import_intake_queue.unclaim, entry_id)
        raise
    except (OSError, duckdb.Error, sqlite3.Error) as error:
        if disk_space.explain(error):  # The copy is not at fault and is kept.
            await run_in_threadpool(import_intake_queue.unclaim, entry_id)
            raise
        await run_in_threadpool(import_intake_queue.refused, case_id, entry_id)
        if not isinstance(error, OSError):
            raise
        raise cases.ServiceError(409, "import_intake_not_staged", "这个文件需要重新选择") from None
    except Exception:
        # A copy the reading fails on is not tried by itself a second time.
        await run_in_threadpool(import_intake_queue.refused, case_id, entry_id)
        raise
    except BaseException:
        import_intake_queue.unclaim(entry_id)  # the page went away; the copy stays for the next opening
        raise
    made = [value["import_id"], *(batch["import_id"] for batch in value.get("next_batches") or [])]
    try:
        await run_in_threadpool(import_intake_queue.bind, case_id, entry_id, made, value.get("automatic") is True)
    except BaseException:
        # Removed or committed meanwhile: a preview the list does not point at is not left to be confirmed.
        await run_in_threadpool(imports._discard_ready, made)
        raise
    finally:
        await run_in_threadpool(import_intake_queue.unclaim, entry_id)
    return value


@router.post("/cases/{case_id}/imports/selections/forget", response_model=ImportIntakeList,
             operation_id="v1_import_selection_forget")
def intake_forget(case_id: CaseId, body: ImportIntakeForget):
    """Nothing given up is gone on with by itself: the copies go, the lines stay."""
    return import_intake_queue.forget(case_id, body.entry_ids, body.stopped, body.unreadable)


@router.delete("/cases/{case_id}/imports/selections/{entry_id}", response_model=ImportIntakeList,
               operation_id="v1_import_selection_remove")
def intake_remove(case_id: CaseId, entry_id: IntakeEntryId):
    return import_intake_queue.remove(case_id, entry_id)


@router.post("/cases/{case_id}/imports/cleanup", response_model=CleanupResult, operation_id="v1_cleanup_uploads")
def cleanup(case_id: CaseId, body: CleanupRequest):
    if body.dry_run:
        foreground.only_reads()
    return imports.cleanup_uploads(case_id=case_id, dry_run=body.dry_run)


@router.get("/cases/{case_id}/reread", response_model=RereadStatus, operation_id="v1_reread_status")
def reread_status(case_id: CaseId):
    return upgrade_reread.status(int(case_id))


@router.post("/cases/{case_id}/reread/revert", response_model=RereadStatus, operation_id="v1_reread_revert")
def reread_revert(case_id: CaseId, body: RereadRevertRequest):
    return upgrade_reread.revert(int(case_id), expected_revision=body.expected_revision)


@router.post("/cases/{case_id}/reread/apply", response_model=RereadStatus, operation_id="v1_reread_apply")
def reread_apply(case_id: CaseId, body: RereadApplyRequest | None = None):
    return upgrade_reread.apply(int(case_id), force_large=bool(body and body.force_large))


@router.post("/cases/{case_id}/reread/sources/{source_id}/preview", response_model=ImportPreview,
             operation_id="v1_reread_review_preview")
async def reread_review_preview(case_id: CaseId, source_id: ImportId):
    """Preview an original the re-read left for review; confirming it replaces its old registration."""
    with imports._naming_redo_preview():
        return await imports._execute_preview(upgrade_reread.review_preview_sync, int(case_id), source_id)


@router.get("/cases/{case_id}/resolution", response_model=ResolutionRegistry, operation_id="v1_resolution")
def resolution(case_id: CaseId):
    return evidence_resolution.registry(case_id)


@router.post("/cases/{case_id}/imports/directory/preview", response_model=ImportPreview, operation_id="v1_directory_preview")
async def directory_upload(case_id: CaseId, request: Request, files: list[UploadFile] = File(...)):
    preview_id = request.headers.get("X-FundsTrace-Preview-Id")
    if getattr(request.app.state, "desktop_model_trial", None) is not None:
        value = await imports.upload_directory(case_id, files, intake_trial=True, receive=request.receive, preview_id=preview_id)
        return await run_in_threadpool(_mark_trial_preview, value, request)
    value = await _rules_first(await imports.upload_directory(case_id, files, receive=request.receive, preview_id=preview_id))
    return await run_in_threadpool(_ask_columns, request, value)


async def _rules_first(value):
    """Rules before any question: the heading row, the units and day orders, and the columns the original proves."""
    if not value.get("table_summary"):
        return value
    from app.services.decisions import import_queue

    def apply():
        with imports.retained_without_models(value["import_id"]):
            return import_queue.apply_rules(value["case_id"], value["import_id"], value)

    try:
        return await run_in_threadpool(apply)
    except cases.ServiceError as refused:
        # The preview moved on or the proof no longer holds: the rules' preview stands as read.
        logging.getLogger(__name__).info("import rule not applied: %s", refused.code)
        return value


def _ask_columns(request, value):
    """Product path: after a ready preview, ask the background 2+1 about the
    columns the rules left open. Runs off the request and never changes the preview.
    It reads the database: an async route calls it in a worker thread, or every request waits for a writer with it."""
    from app.services import decisions

    if decisions.runtime_present(request.app.state) and value.get("ready_evidence"):
        from app.services.decisions import import_queue

        count, ready = import_queue.schedule(request.app, value["case_id"], value["import_id"], value)
        value["column_questions" if ready else "column_review_positions"] = count
    return value


def _mark_trial_preview(value, request):
    if getattr(request.app.state, "desktop_model_trial", None) is not None and value.get("layout_review"):
        summary = value.get("table_summary") or {}
        if summary.get("profile") in {table_import.CSV_TAIL_SOURCE_PROFILE, table_import.SCOPED_SHORT_ADDRESS_FEEDBACK_PROFILE,
                                      table_import.SCOPED_CLIENT_FEEDBACK_PROFILE}:
            return value
        unresolved = summary.get("unresolved", 0)
        documents = summary.get("documents", ())
        reason_counts = summary.get("reason_counts", {})
        session = None
        row_issues_only = False
        if unresolved and value.get("automatic") is True and summary.get("accepted", 0) > 0 and len(documents) == 1:
            profile = summary.get("profile")
            first_row = documents[0]["header_rows"] == [1]
            if profile == table_import.CODED_BANK_CSV_TRIAL_PROFILE and first_row:
                row_issues_only = sum(reason_counts.get(reason, 0) for reason in (
                    "conflicting_direction", "invalid_direction", "invalid_currency")) == unresolved
            elif profile == table_import.BANK_SOURCE_PROFILE and first_row and reason_counts.get("negative_amount") == unresolved:
                session = imports._session(value["case_id"], value["import_id"])
                row_issues_only = session["suffix"] == ".csv"
            elif profile == table_import.table_tiered_headers.GROUPED_PROFILE and len(documents[0]["header_rows"]) == 1:
                row_issues_only = sum(reason_counts.get(reason, 0) for reason in (
                    "conflicting_income_expense", "conflicting_amount", "missing_time", "invalid_time")) == unresolved
            elif profile == table_import.BANK_COMPONENT_TRIAL_PROFILE and len(documents[0]["header_rows"]) == 1:
                row_issues_only = sum(reason_counts.get(reason, 0) for reason in (
                    table_import.table_sign_declarations.LEG_OUTSIDE,
                    table_import.table_sign_declarations.LEG_UNPROVED)) == unresolved
        if unresolved and not row_issues_only and not value.get("layout_applied"):
            value["layout_model_trial"] = True
        from app.services import import_column_trial

        if (reason_counts.get("preamble")
                or any(member["sheet"] in assistance._SCOPED_NOTE_SHEETS or len(member["header_rows"]) > 1
                       for member in value["layout_review"]["members"])
                or any(import_column_trial.own_account_alias(column)
                       for document in documents for column in document["columns"])):
            if session is None:
                session = imports._session(value["case_id"], value["import_id"])
            if import_column_trial.mapping_conflict(session):
                value["layout_model_trial"] = value["layout_model_trial_conflict"] = True
    return value


@router.post("/cases/{case_id}/imports/preview", response_model=ImportPreview, operation_id="v1_upload_preview")
async def upload(case_id: CaseId, request: Request, file: UploadFile = File(...)):
    preview_id = request.headers.get("X-FundsTrace-Preview-Id")
    if getattr(request.app.state, "desktop_model_trial", None) is None:
        value = await imports.upload(case_id, file, receive=request.receive, preview_id=preview_id)
        from app.services import ordinary_posting_review
        if ordinary_posting_review.active and ordinary_posting_review.active.file.exists():
            value=await run_in_threadpool(ordinary_posting_review.active.observe,case_id,value)
        from app.services.ordinary_book_review import active
        value = await _rules_first(value)
        value = await run_in_threadpool(active.observe,case_id,value) if active is not None else value
        return await run_in_threadpool(_ask_columns, request, value)
    value = await imports.upload(case_id, file, intake_trial=True, receive=request.receive, preview_id=preview_id)
    value = await run_in_threadpool(_mark_trial_preview, value, request)
    prepared = value
    if value.get("layout_review") and not value.get("layout_model_trial_conflict"):
        from app.services import import_reference_trial

        prepared = await run_in_threadpool(import_reference_trial.prepare_upload, value)
    if prepared is not value:
        value = await run_in_threadpool(_mark_trial_preview, prepared, request)
    elif value.get("layout_model_trial") and not value.get("layout_model_trial_conflict"):
        from app.services import import_trial_rules
        value = await run_in_threadpool(import_trial_rules.prepare_upload, value)
    for key in ("desktop_reference_review_scope", "desktop_official_balance_scope", "desktop_official_counterparty_scope"):
        if (scope := getattr(request.app.state, key, None)) is not None:
            await run_in_threadpool(scope.bind_upload, value)
    return value


def _require_desktop_trial(request):
    if getattr(request.app.state, "desktop_model_trial", None) is None:
        raise cases.ServiceError(404, "model_trial_disabled", "此操作仅在桌面隔离试用中可用")


@router.get("/cases/{case_id}/imports/{import_id}/intake", response_model=IntakeReceipt, operation_id="v1_import_intake")
def intake(case_id: CaseId, import_id: ImportId, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return imports.intake(case_id, import_id, allow_trial=getattr(request.app.state, "desktop_model_trial", None) is not None)


@router.get("/cases/{case_id}/sources/{import_id}/member-file", operation_id="v1_intake_member_file",
            response_class=StreamingResponse,
            responses={200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
def intake_member_file(case_id: CaseId, import_id: ImportId, request: Request,
                       member_path: Annotated[str, Query(min_length=1, max_length=1024)]):
    stream, filename = imports.get_source_member_file(case_id, import_id, member_path,
        allow_trial=getattr(request.app.state, "desktop_model_trial", None) is not None)
    return StreamingResponse(iter(lambda: stream.read(1024 * 1024), b""), media_type="application/octet-stream",
                             background=BackgroundTask(stream.close),
                             headers={"Cache-Control": "no-store", "Content-Disposition": f"attachment; filename*=utf-8''{quote(filename, safe='')}"})


@router.get("/cases/{case_id}/sources/{import_id}/pdf-page/{page}", operation_id="v1_intake_pdf_page",
            response_class=Response, responses={200: {"content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}}})
def intake_pdf_page(case_id: CaseId, import_id: ImportId, request: Request,
                    page: Annotated[int, Path(ge=1, le=100)],
                    member_path: Annotated[str, Query(min_length=1, max_length=1024)]):
    _require_desktop_trial(request)
    from app.services import intake_pages

    return Response(intake_pages.pdf_page(case_id, import_id, member_path, page), media_type="image/png",
                    headers={"Cache-Control": "no-store"})


@router.post("/cases/{case_id}/sources/{import_id}/pdf-cell-review", operation_id="isolated_pdf_cell_review",
             include_in_schema=False)
def review_pdf_cell(case_id: CaseId, import_id: ImportId, request: Request, response: Response,
                    body: dict | None = None):
    _require_desktop_trial(request)
    if body:
        raise cases.ServiceError(422, "pdf_cell_action_only", "仅接受当前已授权的原格核对动作")
    grant = getattr(request.app.state, "approved_pdf_cell", None)
    if grant is None:
        raise cases.ServiceError(404, "pdf_cell_not_registered", "没有已授权的原格")
    response.headers["Cache-Control"] = "no-store"
    return grant.observe(str(case_id), import_id)


@router.post("/cases/{case_id}/imports/{import_id}/preview", response_model=ImportPreview, operation_id="v1_repreview")
def repreview(case_id: CaseId, import_id: ImportId, body: RepreviewRequest, request: Request):
    value = _mark_trial_preview(imports.repreview(case_id, import_id, body,
                                                  request.headers.get("X-FundsTrace-Preview-Id")), request)
    if value.get("layout_model_trial") and not value.get("layout_model_trial_conflict"):
        from app.services import import_trial_rules

        return import_trial_rules.prepare_upload(value, describe_only=True)
    if getattr(request.app.state, "desktop_model_trial", None) is None:
        _ask_columns(request, value)
    return value


@router.post("/cases/{case_id}/imports/{import_id}/ready-evidence", response_model=ImportReadyEvidence,
             operation_id="v1_read_ready_import_evidence")
def read_ready_import_evidence(case_id: CaseId, import_id: ImportId, body: ImportReadyReadRequest, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return import_ready_evidence.read(case_id, import_id, body)


@router.post("/cases/{case_id}/imports/{import_id}/ready-evidence/recorded-clock", response_model=ImportRecordedClock,
             operation_id="v1_read_recorded_clock")
def read_recorded_clock(case_id: CaseId, import_id: ImportId, body: ImportRecordedClockRequest, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return import_ready_evidence.recorded_clock(case_id, import_id, body)


@router.post("/cases/{case_id}/imports/{import_id}/ready-evidence/proposal", response_model=ImportReadyProposal,
             operation_id="v1_validate_ready_import_proposal")
def validate_ready_import_proposal(case_id: CaseId, import_id: ImportId, body: ImportReadyProposalRequest,
                                   response: Response):
    response.headers["Cache-Control"] = "no-store"
    return import_ready_evidence.propose(case_id, import_id, body)


@router.post("/cases/{case_id}/imports/{import_id}/ready-evidence/verify", response_model=ImportReadyVerdict,
             operation_id="v1_verify_ready_import_role")
def verify_ready_import_role(case_id: CaseId, import_id: ImportId, body: ImportReadyVerifyRequest, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return import_ready_evidence.verify(case_id, import_id, body)


@router.post("/cases/{case_id}/imports/{import_id}/layout-review", response_model=ImportLayoutWindow,
             operation_id="v1_read_import_layout")
def read_import_layout(case_id: CaseId, import_id: ImportId, body: ImportLayoutReadRequest, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return import_ready_evidence.layout(case_id, import_id, body)


@router.post("/cases/{case_id}/imports/{import_id}/layout-review/column-evidence",
             response_model=ImportColumnEvidence, operation_id="v1_import_column_evidence")
def import_column_evidence(case_id: CaseId, import_id: ImportId, body: ImportColumnEvidenceRequest,
                           request: Request, response: Response):
    _require_desktop_trial(request)
    response.headers["Cache-Control"] = "no-store"
    return import_ready_evidence.column_evidence(case_id, import_id, body)


@router.post("/cases/{case_id}/imports/{import_id}/layout-review/dry-run", response_model=ImportLayoutTrial,
             operation_id="v1_trial_import_layout")
def trial_import_layout(case_id: CaseId, import_id: ImportId, body: ImportLayoutTrialRequest, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return import_ready_evidence.trial_layout(case_id, import_id, body)


@router.post("/cases/{case_id}/imports/{import_id}/layout-review/apply", response_model=ImportPreview,
             operation_id="v1_apply_import_layout")
def apply_import_layout(case_id: CaseId, import_id: ImportId, body: ImportLayoutApplyRequest, response: Response, request: Request):
    response.headers["Cache-Control"] = "no-store"
    if getattr(request.app.state, "desktop_model_trial", None) is not None:
        return _mark_trial_preview(imports.apply_layout(case_id, import_id, body, trial_roles=True), request)
    return imports.apply_layout(case_id, import_id, body)


@router.post("/cases/{case_id}/imports/{import_id}/layout-review/assistance", response_model=AssistancePacket,
             operation_id="v1_import_assistance")
def import_assistance(case_id: CaseId, import_id: ImportId, body: ImportAssistanceRequest, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return assistance.import_assistance(case_id, import_id, body)


@router.post("/cases/{case_id}/review-assistance", response_model=AssistancePacket,
             operation_id="v1_review_assistance")
def review_assistance(case_id: CaseId, body: ReviewAssistanceRequest, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if body.explain:
        raise cases.ServiceError(422, "trace_explanation_trial_only", "追踪说明仅供桌面隔离试用")
    if body.ledger_binding is not None:
        raise cases.ServiceError(422, "trial_trace_binding_only", "账簿查询证明仅供当前隔离追踪核证")
    return assistance.review_assistance(case_id, body)


@router.get("/cases/{case_id}/imports/{import_id}/column-decisions", response_model=ColumnUseDecisions,
            operation_id="v1_column_use_decisions")
def column_use_decisions(case_id: CaseId, import_id: ImportId, request: Request, response: Response,
                         revision: Annotated[str, Query(min_length=1, max_length=64)]):
    """Background 2+1 column answers staged for this preview revision, awaiting proof or the user's
    confirmation, and where each planned question stands."""
    from app.services.decisions import import_queue

    response.headers["Cache-Control"] = "no-store"
    return import_queue.poll(request.app, case_id, import_id, revision)


@router.get("/cases/{case_id}/imports/{import_id}/column-decisions/values", response_model=ColumnSuggestionValues,
            operation_id="v1_column_suggestion_values")
def column_suggestion_values(case_id: CaseId, import_id: ImportId, response: Response,
                             revision: Annotated[str, Query(min_length=1, max_length=64)],
                             position: Annotated[list[Annotated[str, Query(max_length=200)]],
                                                 Query(min_length=1, max_length=16)]):
    """What the original writes in the columns suggested on this preview revision, for the user to see before confirming."""
    from app.services.decisions import import_shown_values

    response.headers["Cache-Control"] = "no-store"
    return import_shown_values.read(case_id, import_id, revision, position)


@router.post("/cases/{case_id}/imports/{import_id}/column-decisions/apply", response_model=ColumnApplyResult,
             operation_id="v1_apply_column_use")
async def apply_column_use(case_id: CaseId, import_id: ImportId, body: ColumnApplyRequest | ColumnMappingReview, request: Request):
    """Preview a manual correction or apply confirmed late suggestions on a retained source."""
    from app.services import import_column_apply

    choices = body.column_decisions if isinstance(body, ColumnApplyRequest) else None
    with imports._naming_redo_preview():
        result = await imports._execute_preview(import_column_apply.apply_sync, case_id, import_id,
                                                choices, body.preview_only, body.ready_revision)
    if not result["committed"]:
        await run_in_threadpool(_ask_columns, request, result["preview"])
    return result


@router.get("/cases/{case_id}/row-directions", response_model=RowDirectionPage, operation_id="v1_row_directions")
def row_directions(case_id: CaseId, page: Annotated[int, Query(ge=1)] = 1):
    """The rows waiting for in or out, then the rows the user gave one."""
    from app.services import import_row_direction_answer

    cases.require_case(case_id)
    return import_row_direction_answer.listed(int(case_id), page)


@router.post("/cases/{case_id}/imports/{source_id}/row-directions", response_model=CommitStarted,
             operation_id="v1_answer_row_directions")
def answer_row_directions(case_id: CaseId, source_id: ImportId, body: RowDirectionsRequest):
    """Say in or out for rows whose direction the original leaves open. The import that replaces this one is followed as any."""
    from app.services import import_row_direction_answer

    cases.require_case(case_id)
    return import_row_direction_answer.answer(int(case_id), source_id, [row.model_dump() for row in body.rows])


@router.get("/cases/{case_id}/currency-questions", response_model=CurrencyQuestionList, operation_id="v1_currency_questions")
def currency_questions(case_id: CaseId):
    """The files that state no currency where other rows of theirs are proven to be in a foreign one, the answered among them."""
    from app import assumed_currency, db

    cases.require_case(case_id)
    with db.read_lock():
        return assumed_currency.listed(int(case_id))


@router.get("/cases/{case_id}/date-questions", response_model=DateQuestionList, operation_id="v1_date_questions")
def date_questions(case_id: CaseId):
    """The payments two prints of one account date a day apart, whose day nothing proves, the answered among them."""
    from app import db, posting_days

    cases.require_case(case_id)
    with db.read_lock():
        return {"case_id": str(case_id), "items": [{**item, "amount": cases.amount(item["amount"])} for item in posting_days.listed(int(case_id))]}


@router.get("/cases/{case_id}/table-questions", response_model=TableQuestionList, operation_id="v1_table_questions")
def list_table_questions(case_id: CaseId):
    """What the case's originals ask of a whole table, as of the unit of its amounts, and what the user said of one."""
    from app import db
    from app.services import table_questions

    cases.require_case(case_id)
    with db.read_lock():
        return {"case_id": str(case_id), "items": table_questions.listed(int(case_id))}


@router.post("/cases/{case_id}/imports/{source_id}/answers", response_model=CommitStarted, operation_id="v1_answer_import")
def answer_import(case_id: CaseId, source_id: ImportId, body: ImportAnswersRequest):
    """Answer what an import asks of a table, by field. A direction starts the import that replaces this one."""
    from app.services import import_answers

    cases.require_case(case_id)
    return import_answers.answer(int(case_id), source_id, [item.model_dump() for item in body.answers], body.accounts)


@router.get("/import-column-memory", response_model=ColumnMemory, operation_id="v1_column_memory")
def column_memory(response: Response):
    """Column uses the user confirmed on this machine, offered again under the same heading row."""
    from app.services import import_column_decision

    response.headers["Cache-Control"] = "no-store"
    return {"entries": import_column_decision.memory()}


@router.delete("/import-column-memory/{header_sha256}/{field}", status_code=204,
               operation_id="v1_forget_column_memory")
def forget_column_memory(header_sha256: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")],
                         field: Literal["direction", "self_account", "self_name", "counter_account", "counter_name"]):
    from app.services import import_column_decision

    if not import_column_decision.forget(header_sha256, field):
        raise cases.ServiceError(404, "column_memory_missing", "没有这条确认记录")
    return Response(status_code=204)


@router.post("/cases/{case_id}/imports/{import_id}/column-decisions", response_model=ColumnUseAsked,
             operation_id="v1_ask_column_use")
def ask_column_use(case_id: CaseId, import_id: ImportId, body: ColumnUseAskRequest, request: Request, response: Response):
    from app.services import decisions
    from app.services.decisions import import_queue

    response.headers["Cache-Control"] = "no-store"
    if not decisions.runtime_present(request.app.state):
        raise cases.ServiceError(404, "model_runtime_absent", "本机模型未启用")
    return {"queued": import_queue.ask(request.app, case_id, import_id, body.revision, body.member_path,
                                       body.header_row, body.field)}


@router.get("/cases/{case_id}/decisions/status", response_model=DecisionStatus, operation_id="v1_decision_status")
def decision_status(case_id: CaseId, request: Request, response: Response):
    """Background 2+1 decisions of one case: whether models can answer, what is
    still being decided and the analysis revision to reload the graph on."""
    from app import analysis_snapshot, db
    from app.services.decisions import queue, registry

    response.headers["Cache-Control"] = "no-store"
    # Read live work first. A completion during the poll may need one more
    # poll, but an old receipt cannot make a just-finished answer disappear.
    state = queue.state_for_app(request.app, case_id)
    asking = {(item["domain"], item["position"]) for item in state["pending"]}

    def committed(cid):
        revision = analysis_snapshot.revision(cid)
        ended = [item for found in registry.ended(cid, ("pair", "trace"))
                 for item in ({**found, "position": place} for place in queue.shown(cid, found["domain"], found["position"]))
                 if (item["domain"], item["position"]) not in asking]
        return revision, ended

    with db.read_snapshot() as private:
        cid = cases.require_case(case_id)
        initialize = private and not db.q_raw("select 1 from analysis_state where case_id=?", [cid])
        if not initialize:
            revision, ended = committed(cid)
    if initialize:
        # An empty or legacy case needs its first revision. Exit read
        # admission before waiting for the writer and recheck the case.
        with db.transaction():
            revision, ended = committed(cases.require_case(case_id))
    runtime = getattr(request.app.state, "model_runtime", None)
    models = runtime.status() if runtime is not None else {"state": "unavailable", "reason": "runtime_absent"}
    return {"analysis_revision": revision, "models": {"state": models["state"], "reason": models["reason"]},
            **state, "ended": ended}


@router.get("/decisions/reason-classes", response_model=DecisionReasonClasses,
            operation_id="v1_decision_reason_classes")
def decision_reason_classes():
    """The class of every program reason code, for the yellow dots and red cells to count by."""
    from app.services.decisions import registry

    return {"classes": registry.classes()}


@router.get("/model-trial/status", response_model=ModelTrialStatus, operation_id="v1_model_trial_status")
def model_trial_status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    trial = getattr(request.app.state, "desktop_model_trial", None)
    return {"enabled": trial is not None, "configured": trial is not None and trial[0] is not None}


def _model_trial_endpoints(request, body):
    trial = getattr(request.app.state, "desktop_model_trial", None)
    if trial is None:
        raise cases.ServiceError(404, "model_trial_disabled", "此操作仅在桌面隔离试用中可用")
    if getattr(body, "reply", None) is not None:
        raise cases.ServiceError(422, "model_trial_request_only", "试用只接收当前核对请求")
    return trial[0]


def _run_model_trial(request, body, prepare, **options):
    from app.services import desktop_model_trial

    return desktop_model_trial.run(lambda reply: prepare(body.model_copy(update={"reply": reply})),
                                   _model_trial_endpoints(request, body), **options)


def _private_source_review(state, case_id, import_id, body, current, legacy):
    scope = getattr(state, current, None)
    if scope is not None:
        grant = scope.grant_for(case_id, import_id, body)
        return grant, lambda: (getattr(state, current, None) is scope and scope.grant_for(case_id, import_id, body) is grant)
    grant = getattr(state, legacy, None)
    return grant, lambda: getattr(state, legacy, None) is grant


def _counterparty_source_review_matches(state, case_id, import_id, body, source_sha256):
    from app.services.import_verbatim_counterparty import LocalCounterpartyReview

    grant, active = _private_source_review(state, case_id, import_id, body, "desktop_official_counterparty_scope",
                                           "desktop_verbatim_counterparty_review")
    if type(grant) is not LocalCounterpartyReview:
        return False
    return (body.header_row == 1 and grant.mode in {"single_qwen", "two_plus_one"}
            and (grant.case_id, grant.import_id, grant.revision, grant.source_sha256, grant.member_path, grant.column_start)
            == (int(case_id), import_id, body.revision, source_sha256, body.member_path, body.column_start)
            and active())


@router.post("/cases/{case_id}/imports/{import_id}/intake/opening-name-response",operation_id="v1_opening_name_response")
def opening_name_response(case_id: CaseId, import_id: ImportId, body: OpeningReplyAction,
                          request: Request, response: Response):
    from app.services import opening_name_response
    response.headers["Cache-Control"] = "no-store"
    return opening_name_response.run(case_id,import_id,body,getattr(request.app.state,"desktop_opening_reply_scope",None))


@router.post("/cases/{case_id}/imports/{import_id}/intake/reported-residence", operation_id="v1_reported_residence")
def reported_residence(case_id: CaseId, import_id: ImportId, body: ReportedResidenceAction,
                       request: Request, response: Response):
    from app.services import reported_residence
    response.headers["Cache-Control"] = "no-store"
    return reported_residence.run(case_id, import_id, body, getattr(request.app.state, "desktop_residence_scope", None))


@router.post("/cases/{case_id}/imports/{import_id}/intake/subaccount-column",
             operation_id="v1_subaccount_source_column")
def subaccount_source_column(case_id: CaseId, import_id: ImportId, body: SubaccountColumnAction,
                             request: Request, response: Response):
    from app.services import subaccount_choice
    response.headers["Cache-Control"] = "no-store"
    if body.observe and body.proposal is not None:
        raise cases.ServiceError(422, "subaccount_request_only", "双首判不接收预选列")
    return subaccount_choice.run(case_id, import_id, body, getattr(request.app.state, "desktop_subaccount_scope", None))


@router.post("/cases/{case_id}/imports/{import_id}/layout-review/model-trial", response_model=ModelTrialResult,
             operation_id="v1_import_model_trial")
def import_model_trial(case_id: CaseId, import_id: ImportId, body: ImportModelTrialRequest, request: Request,
                       response: Response, experimental_review_read: bool = False):
    response.headers["Cache-Control"] = "no-store"
    from app.services import import_user_decision

    endpoints = _model_trial_endpoints(request, body)
    if isinstance(body, ImportBalanceRoleTrialRequest):
        state = request.app.state
        if body.candidate is None:
            grant, active = _private_source_review(state, case_id, import_id, body, "desktop_official_balance_scope",
                                                   "desktop_verbatim_balance_review")
            if grant is not None:
                from app.services import import_verbatim_balance

                return import_verbatim_balance.run(case_id, import_id, body, endpoints, grant, active)
        from app.services import import_balance_trial

        return import_balance_trial.run(case_id, import_id, body)
    from app.services import desktop_model_trial

    source_review = None
    if imports._table_profile(imports._session(case_id, import_id)) == table_import.CSV_TAIL_SOURCE_PROFILE:
        if (isinstance(body, ImportAssistanceRequest) and not body.prepare_layout
                and body.field in {"counter_name", "counter_account", "counter_card"}):
            packet = assistance.import_assistance(case_id, import_id, body, column_trial=True)
            source_review = desktop_model_trial.counterparty_source_role(packet)
            if source_review and body.field == "counter_name":
                names = source_review["packet"]["facts"].get("counterparty_source_value_presence")
                if names and names["reported_name_rows"] and any(
                    record["locator"].get("column") == names["column"] for record in packet["records"]
                ):
                    return source_review
                source_review = None
            if (source_review is None and body.field == "counter_account" and body.support_member_path is None
                    and not _counterparty_source_review_matches(request.app.state, case_id, import_id, body,
                                                                packet["facts"]["sha256"])):
                if pending := assistance.retained_counter_account_review(packet):
                    return pending
        if source_review is None:
            raise cases.ServiceError(422, table_import.CSV_TAIL_SOURCE_REASON, "末行缺格的CSV仅供原件核对")
    elif isinstance(body, ImportPostingRoleTrialRequest):
        if body.source_row is not None:
            from app.services import import_row_direction, import_source_direction_review

            ordinary = import_row_direction.run(case_id, import_id, body)
            if ordinary["packet"]["facts"].get("source_posting_unresolved_competing_columns"):
                return ordinary
            state = request.app.state
            scope = getattr(state, "desktop_official_direction_scope", None)
            return import_source_direction_review.run(
                case_id, import_id, body, ordinary, scope,
                lambda: getattr(state, "desktop_official_direction_scope", None) is scope,
            )
        from app.services import import_posting_role_trial

        return import_posting_role_trial.run(case_id, import_id, body)
    elif decision := import_user_decision.run(case_id, import_id, body):
        return decision

    def prepare(reply):
        return assistance.import_assistance(case_id, import_id, body.model_copy(update={"reply": reply}),
                                            column_trial=True)

    if body.field == "counter_account":
        state = request.app.state
        official_scope = "desktop_official_counterparty_scope"
        if source_review is not None and getattr(state, official_scope, None) is None:
            return source_review
        grant, active = _private_source_review(state, case_id, import_id, body, official_scope,
                                               "desktop_verbatim_counterparty_review")
        if grant is not None:
            from app.services import import_verbatim_counterparty

            ordinary = source_review if source_review is not None else desktop_model_trial.run(prepare, None)
            return import_verbatim_counterparty.run(case_id, import_id, body, endpoints, grant, ordinary, active)
    if source_review is not None:
        return source_review

    result = desktop_model_trial.run(prepare, endpoints, experimental_review_read=experimental_review_read)
    if body.prepare_layout and result["state"] == "proposal":
        from app.services import import_trial_rules

        prepared = import_trial_rules.prepare_assisted(result)
        if prepared is None:
            result.update(state="pending", reason="layout_not_admitted")
        else:
            result["prepared_preview"] = prepared
    return result


@router.post("/cases/{case_id}/imports/{import_id}/layout-review/reference-policy-trial", response_model=ModelTrialResult,
             operation_id="v1_import_reference_policy_trial")
def import_reference_policy_trial(case_id: CaseId, import_id: ImportId, body: ImportReferenceTrialRequest,
                                  request: Request, response: Response):
    _require_desktop_trial(request)
    response.headers["Cache-Control"] = "no-store"
    from app.services import import_reference_trial

    state = request.app.state
    scope = getattr(state, "desktop_reference_review_scope", None)
    if scope is not None:
        grant = scope.grant_for(case_id, import_id, body)

        def active():
            return (getattr(state, "desktop_reference_review_scope", None) is scope
                    and scope.grant_for(case_id, import_id, body) is grant)
    else:
        grant = getattr(state, "desktop_verbatim_reference_review", None)

        def active():
            return getattr(state, "desktop_verbatim_reference_review", None) is grant

    return import_reference_trial.run(case_id, import_id, body, state.desktop_model_trial[0], grant=grant, active=active)


@router.post("/cases/{case_id}/review-model-trial", response_model=ModelTrialResult, operation_id="v1_review_model_trial")
def review_model_trial(case_id: CaseId, body: ReviewAssistanceRequest, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    from app.services import desktop_model_trial, trial_review_receipts, trial_trace_lookup

    if body.explain and body.kind == "pair":
        raise cases.ServiceError(422, "trace_explanation_only", "仅追踪卡可请求说明")
    endpoints = _model_trial_endpoints(request, body)

    def bound_ledger():
        if body.ledger_binding is None:
            return None
        _require_desktop_trial(request)
        if body.kind == "pair" or not body.anchor_id:
            raise cases.ServiceError(422, "invalid_trace_binding", "请选择所查账簿内的追踪流水")
        return trial_trace_lookup.require(case_id, body.ledger_binding, body.anchor_id)

    ledger_scope = bound_ledger()
    if body.kind == "pair":
        if (grant := getattr(request.app.state, "desktop_verbatim_pair_review", None)) is not None:
            from app.services import pair_verbatim_trial

            return pair_verbatim_trial.run(case_id, body, endpoints, grant,
                lambda: getattr(request.app.state, "desktop_verbatim_pair_review", None) is grant)
        if (decision := desktop_model_trial.pair_business(case_id, body, endpoints)) is not None:
            return decision
    range_tickets = {}
    # The dispatcher may prepare twice. Only this request owns its verified selected CSV rows.
    selected_read = {} if len(body.source_flow_ids) == len(body.target_flow_ids) == 2 else None
    result = _run_model_trial(request, body, lambda value: assistance.review_assistance(
        case_id, value, product=True, range_tickets=range_tickets, ledger_scope=ledger_scope, selected_read=selected_read),
        range_tickets=range_tickets, ledger_scope=ledger_scope)
    trial_review_receipts.record(case_id, body, result, range_tickets)
    if body.explain:
        desktop_model_trial.explain_trace(lambda _: assistance.review_assistance(
            case_id, body, product=True, ledger_scope=bound_ledger(), selected_read=selected_read), request.app.state.desktop_model_trial[0], result)
    return result


@router.post("/cases/{case_id}/trace-ledgers", response_model=TrialTraceLookupResult, operation_id="v1_trace_ledgers")
def trace_ledgers(case_id: CaseId, body: TrialTraceLookupRequest, request: Request, response: Response):
    _require_desktop_trial(request)
    response.headers["Cache-Control"] = "no-store"
    from app.services import trial_trace_lookup

    return trial_trace_lookup.lookup(case_id, body)


@router.get("/cases/{case_id}/model-trial/receipts/{receipt_id}", response_model=TrialReceiptHistory,
            operation_id="v1_model_trial_receipt")
def trial_receipt(case_id: CaseId, receipt_id: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")],
                  request: Request, response: Response):
    _require_desktop_trial(request)
    response.headers["Cache-Control"] = "no-store"
    from app.services import trial_review_receipts

    return trial_review_receipts.read(case_id, receipt_id)


@router.post("/cases/{case_id}/imports/{import_id}/commit", response_model=CommitStarted, operation_id="v1_commit_import")
def commit(case_id: CaseId, import_id: ImportId, body: CommitRequest, request: Request):
    started = imports.commit(case_id, import_id, body, trial_roles=True) \
        if getattr(request.app.state, "desktop_model_trial", None) is not None else imports.commit(case_id, import_id, body)
    try:
        # The import holds its own original from here on: the copy kept for going on after a stop is not needed.
        import_intake_queue.release(case_id)
    except Exception:
        pass
    return started


@router.get("/cases/{case_id}/imports/{import_id}", response_model=ImportJob, operation_id="v1_import_progress")
def progress(case_id: CaseId, import_id: ImportId):
    return imports.progress(case_id, import_id)
