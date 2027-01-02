import type { ImportIntakeBinding, ImportIntakeList, ImportIntakeRequest, ImportIntakeStored } from '../../../contracts/api-v1';
import type { Case, CaseList, CaseStats, FlowPage, ImportPreview, ImportJob, ImportSourceMetadata, ImportRecordPage, ImportReviewPage, ImportReport, ImportReportIntegrity, ImportReportRecords, ImportReportAccountOptions, CommitRequest, RepreviewRequest, ImportSessionList, FlowSourceList, CleanupResult, WithdrawnImport, ModelTrialResult } from '../../../contracts/api-v1';
import type { ImportReferenceTrialRequest, ImportRowCompareRequest, ImportRowComparison, ImportSignedAmountReview } from '../../../contracts/api-v1';
import type { FundsFlowFiltersV1, ImportModelTrialRequest, FundsReportDownloadV1, FundsReportQueryV1, FundsReportRecordsQueryV1, FundsReportAccountQueryV1 } from '../panel/host';
import type { ColumnUseDecisions, ColumnSuggestionValues, ColumnUseAskRequest, ColumnUseAsked, ColumnApplyRequest, ColumnApplyResult, ColumnMappingReview, ImportColumnEvidence, ImportColumnEvidenceRequest, IntakeReceipt, ModelTrialStatus } from '../../../contracts/api-v1';
import type { CommitStarted, CurrencyQuestionList, DateQuestionList, ImportAnswersRequest, RereadRevertRequest, RereadStatus, RowDirectionPage, RowDirectionsRequest, TableQuestionList } from '../../../contracts/api-v1';

import type { Certainty } from './certainty';

export class ApiError extends Error {
  constructor(public code: string, message: string, public status?: number, public failureKind?: string) { super(message); }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try { response = await fetch(`/api/v1${path}`, init); }
  catch (error) {
    if (error instanceof Error && error.name === 'AbortError') throw error;
    throw new ApiError('network_error', '无法连接本地服务，请检查服务是否运行。');
  }
  const payload = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(payload?.error?.code || 'request_failed', payload?.error?.message || '请求失败，请重试。', response.status,
    response.headers.get('X-FundsTrace-Import-Failure-Kind') || 'unknown');
  return payload as T;
}

const json = (body: unknown): RequestInit => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const previewHeaders = (previewId?: string): RequestInit => previewId ? { headers: { 'X-FundsTrace-Preview-Id': previewId } } : {};
const casePath = (id: string) => `/cases/${encodeURIComponent(id)}`;
const reportQuery = (query: FundsReportQueryV1, pageSize: number) => { const params = new URLSearchParams({
  member_path: query.memberPath, page: String(query.page ?? 1), page_size: String(pageSize),
  ...(query.accountsPage !== undefined ? { accounts_page: String(query.accountsPage) } : {}),
  ...(query.relationsPage !== undefined ? { relations_page: String(query.relationsPage) } : {}),
  ...(query.currency !== undefined ? { currency: query.currency } : {}),
  ...(query.account !== undefined ? { account: query.account } : {}),
  ...(query.peerAccount !== undefined ? { peer_account: query.peerAccount } : {}),
  ...(query.timelineGrain !== undefined ? { timeline_grain: query.timelineGrain } : {}),
  ...(query.timelinePage !== undefined ? { timeline_page: String(query.timelinePage) } : {}),
  ...(query.expectedRevision !== undefined ? { expected_revision: query.expectedRevision } : {}),
  ...(query.timelineScope !== undefined ? { timeline_scope: query.timelineScope } : {}),
  ...(query.timelineSearch !== undefined ? { timeline_search: query.timelineSearch } : {}),
});
  for (const account of query.timelineAccounts || []) params.append('timeline_accounts', account);
  return params;
};
const reportPath = (id: string, sourceId: string) => `${casePath(id)}/imports/${encodeURIComponent(sourceId)}/report`;
const intakeSource = (id: string, sourceId: string) => `${casePath(id)}/sources/${encodeURIComponent(sourceId)}`;

async function download(path: string, filename: string, signal?: AbortSignal): Promise<void> {
  const response = await fetch(`/api/v1${path}`, { signal });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new ApiError(payload?.error?.code || 'download_failed', payload?.error?.message || '无法下载文件。', response.status);
  }
  const blob = await response.blob();
  if (signal?.aborted) throw new DOMException('下载已中止。', 'AbortError');
  const url = URL.createObjectURL(blob);
  try {
    const link = document.createElement('a'); link.href = url; link.download = filename;
    document.body.appendChild(link); link.click(); link.remove();
  } finally { URL.revokeObjectURL(url); }
}

export const api = {
  cases: (signal?: AbortSignal) => request<CaseList>('/cases', { signal }),
  /** Each case's count of transactions as currently determined. A service without it answers the plain list. */
  caseCounts: (signal?: AbortSignal) => request<{ items: { id: string; flow_count?: number | null; certainty?: Certainty | null }[] }>('/cases?with_counts=true', { signal }),
  createCase: (name: string, signal?: AbortSignal) => request<Case>('/cases', { ...json({ name }), signal }),
  stats: (id: string, signal?: AbortSignal) => request<CaseStats>(`${casePath(id)}/stats`, { signal }),
  flows: (id: string, filters: FundsFlowFiltersV1, signal?: AbortSignal) => {
    const { account, kw, page, ...rest } = filters;
    // Conditions left empty stay out of the address, so the service applies its own defaults.
    const optional = Object.fromEntries(Object.entries(rest).filter(([, value]) => value));
    return request<FlowPage>(`${casePath(id)}/flows?${new URLSearchParams({ account, kw, ...optional, page: String(page), page_size: '50', granularity: 'events' })}`, { signal });
  },
  // The optional preview id lets the import progress channel report rows read.
  preview: (id: string, file: File, signal?: AbortSignal, previewId?: string) => {
    const body = new FormData(); body.append('file', file);
    return request<ImportPreview>(`${casePath(id)}/imports/preview`, { method: 'POST', body, signal, ...previewHeaders(previewId) });
  },
  previewDirectory: (id: string, files: File[], signal?: AbortSignal, previewId?: string) => {
    const body = new FormData();
    for (const file of files) body.append('files', file, file.webkitRelativePath || file.name);
    return request<ImportPreview>(`${casePath(id)}/imports/directory/preview`, { method: 'POST', body, signal, ...previewHeaders(previewId) });
  },
  repreview: (id: string, importId: string, body: RepreviewRequest, signal?: AbortSignal, previewId?: string) => {
    const init = json(body), progress = previewHeaders(previewId).headers as Record<string, string> | undefined;
    return request<ImportPreview>(`${casePath(id)}/imports/${encodeURIComponent(importId)}/preview`,
      { ...init, signal, ...(progress ? { headers: { ...(init.headers as Record<string, string>), ...progress } } : {}) });
  },
  importModelTrial: (id: string, importId: string, body: ImportModelTrialRequest, signal?: AbortSignal) =>
    request<ModelTrialResult>(`${casePath(id)}/imports/${encodeURIComponent(importId)}/layout-review/model-trial`, { ...json(body), signal }),
  importReferenceTrial: (id: string, importId: string, body: ImportReferenceTrialRequest, signal?: AbortSignal) =>
    request<ModelTrialResult>(`${casePath(id)}/imports/${encodeURIComponent(importId)}/layout-review/reference-policy-trial`, { ...json(body), signal }),
  importColumnEvidence: (id: string, importId: string, body: ImportColumnEvidenceRequest, signal?: AbortSignal) =>
    request<ImportColumnEvidence>(`${casePath(id)}/imports/${encodeURIComponent(importId)}/layout-review/column-evidence`, { ...json(body), signal }),
  columnDecisions: async (id: string, importId: string, revision: string, signal?: AbortSignal) => {
    const value = await request<ColumnUseDecisions | null>(`${casePath(id)}/imports/${encodeURIComponent(importId)}/column-decisions?${new URLSearchParams({ revision })}`, { signal });
    if (signal?.aborted) throw new DOMException('操作已中止。', 'AbortError');
    if (!value) throw new ApiError('network_error', '字段进度读取中断，请稍后从导入记录查看。');
    return value;
  },
  columnValues: (id: string, importId: string, revision: string, positions: string[], signal?: AbortSignal) =>
    request<ColumnSuggestionValues>(`${casePath(id)}/imports/${encodeURIComponent(importId)}/column-decisions/values?${new URLSearchParams([['revision', revision], ...positions.map(position => ['position', position])])}`, { signal }),
  askColumn: (id: string, importId: string, body: ColumnUseAskRequest, signal?: AbortSignal) =>
    request<ColumnUseAsked>(`${casePath(id)}/imports/${encodeURIComponent(importId)}/column-decisions`, { ...json(body), signal }),
  previewLateColumns: (id: string, importId: string, body: ColumnApplyRequest | ColumnMappingReview, signal?: AbortSignal) =>
    request<ColumnApplyResult>(`${casePath(id)}/imports/${encodeURIComponent(importId)}/column-decisions/apply`,
      { ...json({ ...body, preview_only: true }), signal }),
  intakeStatus: (signal?: AbortSignal) => request<ModelTrialStatus>('/model-trial/status', { signal }),
  importIntake: (id: string, sourceId: string, signal?: AbortSignal) =>
    request<IntakeReceipt>(`${casePath(id)}/imports/${encodeURIComponent(sourceId)}/intake`, { signal }),
  downloadIntakeMember: (id: string, sourceId: string, member: string, filename: string, signal?: AbortSignal) =>
    download(`${intakeSource(id, sourceId)}/member-file?${new URLSearchParams({member_path:member})}`, filename, signal),
  importIntakePage: async (id: string, sourceId: string, member: string, page: number, signal?: AbortSignal) => {
    const response = await fetch(`/api/v1${intakeSource(id, sourceId)}/pdf-page/${page}?${new URLSearchParams({member_path:member})}`, { signal });
    if (!response.ok) {
      const payload = await response.json().catch(() => null);
      throw new ApiError(payload?.error?.code || 'page_unavailable', payload?.error?.message || '无法显示原件页。', response.status);
    }
    const data = await response.blob();
    return new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error('无法显示原件页。'));
      reader.onload = () => resolve(String(reader.result));
      reader.readAsDataURL(data);
    });
  },
  commit: (id: string, importId: string, body: CommitRequest, signal?: AbortSignal) =>
    request<{ case_id: string; import_id: string; started: boolean }>(`${casePath(id)}/imports/${encodeURIComponent(importId)}/commit`, { ...json(body), signal }),
  job: (id: string, importId: string, signal?: AbortSignal) =>
    request<ImportJob>(`${casePath(id)}/imports/${encodeURIComponent(importId)}`, { signal }),
  importSourceMetadata: (id: string, sourceId: string, signal?: AbortSignal) =>
    request<ImportSourceMetadata>(`${casePath(id)}/sources/${encodeURIComponent(sourceId)}/metadata`, { signal }),
  withdrawImportSource: (id: string, sourceId: string, batchId: string, signal?: AbortSignal, operationId?: string) =>
    request<WithdrawnImport>(`${casePath(id)}/sources/${encodeURIComponent(sourceId)}/operation?${new URLSearchParams({ expected_batch_id: batchId })}`,
      { method: 'DELETE', signal, headers: operationId ? { 'X-FundsTrace-Withdrawal': operationId } : undefined }),
  withdrawalStatus: async (caseId: string, batchId: string, operationId: string, sourceId: string | undefined, signal: AbortSignal) => {
    const query = new URLSearchParams({ case_id: caseId, operation_id: operationId, ...(sourceId ? { source_id: sourceId } : {}) });
    const response = await fetch(`/api/batches/${encodeURIComponent(batchId)}/withdrawal?${query}`, { signal });
    if (!response.ok) throw new Error('撤回结果暂时无法核对。');
    return await response.json() as { state: string; case_id?: string; batch_id?: string; source_id?: string | null;
      operation_id?: string; batch_active?: boolean; analysis_revision?: string; message?: string };
  },
  imports: (id: string, signal?: AbortSignal, importId?: string) =>
    request<ImportSessionList>(`${casePath(id)}/imports?${importId === undefined ? 'limit=100' : 'import_id=' + encodeURIComponent(importId)}`, { signal }),
  importRecords: (id: string, sourceId: string, page = 1, signal?: AbortSignal, memberPath?: string, sourceRow?: number, pdfPage?: number) =>
    request<ImportRecordPage>(`${casePath(id)}/imports/${encodeURIComponent(sourceId)}/records?${new URLSearchParams({
      page: String(page), page_size: '50', ...(memberPath !== undefined ? { member_path: memberPath, include_preview: 'true' } : {}),
      ...(sourceRow !== undefined ? { source_row: String(sourceRow) } : {}), ...(pdfPage !== undefined ? { pdf_page: String(pdfPage) } : {}),
    })}`, { signal }),
  importReview: (id: string, sourceId: string, memberPath: string, query: {view: ImportReviewPage['view']; page: number; issueIndex?: number}, signal?: AbortSignal) =>
    request<ImportReviewPage>(`${casePath(id)}/imports/${encodeURIComponent(sourceId)}/review?${new URLSearchParams({member_path:memberPath,view:query.view,page:String(query.page),page_size:'50',...(query.issueIndex !== undefined ? {issue_index:String(query.issueIndex)} : {})})}`, {signal}),
  compareImportRows: (id: string, sourceId: string, body: ImportRowCompareRequest, signal?: AbortSignal) =>
    request<ImportRowComparison>(`${casePath(id)}/imports/${encodeURIComponent(sourceId)}/review/compare`, { ...json(body), signal }),
  rowDirections: (id: string, page: number, signal?: AbortSignal) =>
    request<RowDirectionPage>(`${casePath(id)}/row-directions?page=${page}`, { signal }),
  answerRowDirections: (id: string, sourceId: string, body: RowDirectionsRequest, signal?: AbortSignal) =>
    request<CommitStarted>(`${casePath(id)}/imports/${encodeURIComponent(sourceId)}/row-directions`, { ...json(body), signal }),
  dateQuestions: (id: string, signal?: AbortSignal) => request<DateQuestionList>(`${casePath(id)}/date-questions`, { signal }),
  compareLedgers: async (id: string, signal?: AbortSignal): Promise<void> => {
    const response = await fetch('/api/graph/ledgers-unread', { ...json({ case_id: id }), signal });
    if (!response.ok) throw new ApiError('request_failed', '未能重新核对，请重试。', response.status);
  },
  tableQuestions: (id: string, signal?: AbortSignal) => request<TableQuestionList>(`${casePath(id)}/table-questions`, { signal }),
  currencyQuestions: (id: string, signal?: AbortSignal) => request<CurrencyQuestionList>(`${casePath(id)}/currency-questions`, { signal }),
  answerImport: (id: string, sourceId: string, body: ImportAnswersRequest, signal?: AbortSignal) =>
    request<CommitStarted>(`${casePath(id)}/imports/${encodeURIComponent(sourceId)}/answers`, { ...json(body), signal }),
  importSignedAmounts: (id: string, sourceId: string, memberPath: string, signal?: AbortSignal) =>
    request<ImportSignedAmountReview | null>(`${casePath(id)}/imports/${encodeURIComponent(sourceId)}/review/signed-amounts?${new URLSearchParams({member_path:memberPath})}`, {signal}),
  importFundsReport: (id: string, sourceId: string, query: FundsReportQueryV1, signal?: AbortSignal) =>
    request<ImportReport>(`${reportPath(id, sourceId)}?${reportQuery(query, 20)}`, { signal }),
  importReportAccounts: (id: string, sourceId: string, query: FundsReportAccountQueryV1, signal?: AbortSignal) =>
    request<ImportReportAccountOptions>(`${reportPath(id,sourceId)}/accounts?${new URLSearchParams({member_path:query.memberPath,expected_revision:query.expectedRevision,currency:query.currency,search:query.search || '',page:String(query.page || 1),...(query.account !== undefined ? {account:query.account} : {})})}`,{signal}),
  verifyImportSource: (id: string, sourceId: string, query: Readonly<{ memberPath: string; expectedRevision: string }>, signal?: AbortSignal) =>
    request<ImportReportIntegrity>(`${reportPath(id, sourceId)}/verify?${new URLSearchParams({ member_path: query.memberPath, expected_revision: query.expectedRevision })}`, { method: 'POST', signal }),
  importReportRecords: (id: string, sourceId: string, query: FundsReportRecordsQueryV1, signal?: AbortSignal) => {
    const parameters = reportQuery(query, 50);
    if (query.counterparty !== undefined) parameters.set('counterparty', query.counterparty);
    if (query.direction !== undefined) parameters.set('direction', query.direction);
    if (query.timeStart !== undefined) parameters.set('time_start', query.timeStart);
    if (query.timeEnd !== undefined) parameters.set('time_end', query.timeEnd);
    if (query.timeBasis !== undefined) parameters.set('time_basis', query.timeBasis);
    return request<ImportReportRecords>(`${reportPath(id, sourceId)}/records?${parameters}`, { signal });
  },
  sources: (id: string, flowId: string, page = 1, signal?: AbortSignal) =>
    request<FlowSourceList>(`${casePath(id)}/flows/${encodeURIComponent(flowId)}/sources?page=${page}&page_size=50`, { signal }),
  downloadSource: (id: string, sourceId: string, filename: string, signal?: AbortSignal): Promise<void> =>
    download(`${casePath(id)}/sources/${encodeURIComponent(sourceId)}/file`, filename, signal),
  downloadImportReport: (id: string, sourceId: string, filename: string, signal?: AbortSignal): Promise<void> =>
    download(`${casePath(id)}/sources/${encodeURIComponent(sourceId)}/report`, filename, signal),
  downloadFundsReport: (id: string, source: FundsReportDownloadV1, signal?: AbortSignal): Promise<void> =>
    download(`${reportPath(id, source.sourceId)}/document?${reportQuery(source, 20)}`, source.filename, signal),
  selections: (id: string, signal?: AbortSignal) => request<ImportIntakeList>(`${casePath(id)}/imports/selections`, { signal }),
  recordSelection: (id: string, body: ImportIntakeRequest, signal?: AbortSignal) =>
    request<ImportIntakeList>(`${casePath(id)}/imports/selections`, { ...json(body), signal }),
  bindSelection: (id: string, entryId: string, body: ImportIntakeBinding, signal?: AbortSignal) =>
    request<ImportIntakeList>(`${casePath(id)}/imports/selections/${encodeURIComponent(entryId)}/sessions`, { ...json(body), signal }),
  // Sent when the user stops, often as the window closes: it outlives the page and waits for nothing.
  forgetSelectionFiles: (id: string, entryIds: string[], stopped: boolean, unreadable = false) =>
    request<ImportIntakeList>(`${casePath(id)}/imports/selections/forget`, { ...json({ entry_ids: entryIds, stopped, ...(unreadable ? { unreadable } : {}) }), keepalive: true }),
  removeSelection: (id: string, entryId: string, signal?: AbortSignal) =>
    request<ImportIntakeList>(`${casePath(id)}/imports/selections/${encodeURIComponent(entryId)}`, { method: 'DELETE', signal }),
  storeSelectionFile: (id: string, entryId: string, ordinal: number, file: Blob, signal?: AbortSignal) =>
    request<ImportIntakeStored>(`${casePath(id)}/imports/selections/${encodeURIComponent(entryId)}/files/${ordinal}`,
      { method: 'PUT', body: file, headers: { 'Content-Type': 'application/octet-stream' }, signal }),
  previewSelection: (id: string, entryId: string, signal?: AbortSignal, previewId?: string) =>
    request<ImportPreview>(`${casePath(id)}/imports/selections/${encodeURIComponent(entryId)}/preview`, { method: 'POST', signal, ...previewHeaders(previewId) }),
  cleanup: (id: string, dryRun = true, signal?: AbortSignal) => request<CleanupResult>(`${casePath(id)}/imports/cleanup`, { ...json({ dry_run: dryRun }), signal }),
  reread: (id: string, signal?: AbortSignal) => request<RereadStatus>(`${casePath(id)}/reread`, { signal }),
  revertReread: (id: string, expectedRevision: string, signal?: AbortSignal) =>
    request<RereadStatus>(`${casePath(id)}/reread/revert`, {
      ...json({ expected_revision: expectedRevision } satisfies RereadRevertRequest), signal,
    }),
  applyReread: (id: string, signal?: AbortSignal, options?: { forceLarge?: boolean }) =>
    request<RereadStatus>(`${casePath(id)}/reread/apply`, { ...json({ force_large: options?.forceLarge === true }), signal }),
  reviewRereadSource: (id: string, sourceId: string, signal?: AbortSignal) =>
    request<ImportPreview>(`${casePath(id)}/reread/sources/${encodeURIComponent(sourceId)}/preview`, { method: 'POST', signal }),
};

type OptionalUseCase = 'caseCounts' | 'compareLedgers' | 'currencyQuestions' | 'dateQuestions' | 'tableQuestions' | 'answerImport' | 'storeSelectionFile' | 'previewSelection' | 'forgetSelectionFiles' | 'selections' | 'recordSelection' | 'bindSelection' | 'removeSelection' | 'previewDirectory' | 'reread' | 'revertReread' | 'applyReread' | 'reviewRereadSource' | 'importSourceMetadata' | 'withdrawImportSource' | 'withdrawalStatus' | 'importRecords' | 'importReview' | 'compareImportRows' | 'rowDirections' | 'answerRowDirections' | 'importSignedAmounts' | 'importFundsReport' | 'verifyImportSource' | 'importReportRecords' | 'importReportAccounts' | 'downloadFundsReport' | 'importModelTrial' | 'importReferenceTrial' | 'importColumnEvidence' | 'columnDecisions' | 'columnValues' | 'askColumn' | 'previewLateColumns' | 'intakeStatus' | 'importIntake' | 'importIntakePage' | 'downloadIntakeMember';
export type FundsApi = Omit<typeof api, OptionalUseCase> & Partial<Pick<typeof api, OptionalUseCase>>;
