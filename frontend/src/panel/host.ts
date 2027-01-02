import type { ImportIntakeBinding, ImportIntakeList, ImportIntakeRequest, ImportIntakeStored } from '../../../contracts/api-v1';
import type { CaseStats, CleanupResult, CommitRequest, FlowPage, FlowSourceList, ImportJob, ImportPreview, ImportSourceMetadata, ImportRecordPage, ImportReviewPage, ImportReport, ImportReportIntegrity, ImportReportRecords, ImportReportAccountOptions, ImportSessionList, RepreviewRequest, WithdrawnImport, ImportAssistanceRequest, ImportBalanceRoleTrialRequest, ImportPostingRoleTrialRequest, ModelTrialResult } from '../../../contracts/api-v1';
import type { ImportReferenceTrialRequest, ImportRowCompareRequest, ImportRowComparison, ImportSignedAmountReview } from '../../../contracts/api-v1';
import type { ColumnUseDecisions, ColumnSuggestionValues, ColumnUseAskRequest, ColumnUseAsked, ColumnApplyRequest, ColumnApplyResult, ColumnMappingReview, ImportColumnEvidence, ImportColumnEvidenceRequest, IntakeReceipt, ModelTrialStatus } from '../../../contracts/api-v1';
import type { CommitStarted, CurrencyQuestionList, DateQuestionList, ImportAnswersRequest, RereadStatus, RowDirectionPage, RowDirectionsRequest, TableQuestionList } from '../../../contracts/api-v1';

export const FUNDS_PANEL_VERSION = 'funds-panel.v1' as const;

export type FundsCaseContextV1 = Readonly<{ caseId: string; name: string }>;
export type FundsScopeBindingV1 = Readonly<{ caseId: string; scopeKey: string; generation: number }>;
/** The range, currency and order are optional: a host that does not know them lists as before and answers without `cnt`. */
export type FundsFlowFiltersV1 = Readonly<{ account: string; kw: string; page: number; time_from?: string; time_to?: string; min_amount?: string; max_amount?: string; currency?: string; sort?: 'time_desc' | 'time_asc' | 'amount_desc' | 'amount_asc' }>;
export type FundsTrendSelectionV1 = Readonly<{ timelineSearch?: string; timelineScope?: 'all' | 'selected' | 'except'; timelineAccounts?: readonly string[] }>;
export type FundsReportQueryV1 = FundsTrendSelectionV1 & Readonly<{ memberPath: string; currency?: string; account?: string; peerAccount?: string; timelineGrain?: 'auto' | 'day' | 'month' | 'year'; timelinePage?: number; page?: number; accountsPage?: number; relationsPage?: number; expectedRevision?: string }>;
export type FundsReportRecordsQueryV1 = FundsReportQueryV1 & Readonly<{ expectedRevision: string; counterparty?: string; direction?: 'in' | 'out'; timeStart?: string; timeEnd?: string; timeBasis?: 'utc' | 'unqualified' }>;
export type FundsReportAccountQueryV1 = Readonly<{ memberPath: string; expectedRevision: string; currency: string; account?: string; search?: string; page?: number }>;
export type FundsReportDownloadV1 = FundsReportQueryV1 & Readonly<{ sourceId: string; filename: string; expectedRevision: string }>;

/** Case-bound use cases. File is a browser pilot input, not an IPC contract. */
export type ImportModelTrialRequest = ImportAssistanceRequest | ImportPostingRoleTrialRequest | ImportBalanceRoleTrialRequest;

export interface FundsCaseClientV1 {
  readonly binding: FundsScopeBindingV1;
  stats(signal?: AbortSignal): Promise<CaseStats>;
  flows(filters: FundsFlowFiltersV1, signal?: AbortSignal): Promise<FlowPage>;
  /** When true, a previewId (32 hex) passed to preview or repreview lets job(previewId) report rows read while it runs. */
  readonly reportsPreviewProgress?: boolean;
  preview(file: File, signal?: AbortSignal, previewId?: string): Promise<ImportPreview>;
  previewDirectory?(files: File[], signal?: AbortSignal, previewId?: string): Promise<ImportPreview>;
  repreview(importId: string, body: RepreviewRequest, signal?: AbortSignal, previewId?: string): Promise<ImportPreview>;
  importModelTrial?(importId: string, body: ImportModelTrialRequest, signal?: AbortSignal): Promise<ModelTrialResult>;
  importReferenceTrial?(importId: string, body: ImportReferenceTrialRequest, signal?: AbortSignal): Promise<ModelTrialResult>;
  importColumnEvidence?(importId: string, body: ImportColumnEvidenceRequest, signal?: AbortSignal): Promise<ImportColumnEvidence>;
  columnDecisions?(importId: string, revision: string, signal?: AbortSignal): Promise<ColumnUseDecisions>;
  /** What the original writes in these suggested columns, at most 16 at a time. One left out was not read yet. */
  columnValues?(importId: string, revision: string, positions: string[], signal?: AbortSignal): Promise<ColumnSuggestionValues>;
  askColumn?(importId: string, body: ColumnUseAskRequest, signal?: AbortSignal): Promise<ColumnUseAsked>;
  /** Prepare a replacement only. The normal commit takes the host lease on the new ID. */
  previewLateColumns?(importId: string, body: ColumnApplyRequest | ColumnMappingReview, signal?: AbortSignal): Promise<ColumnApplyResult>;
  intakeStatus?(signal?: AbortSignal): Promise<ModelTrialStatus>;
  importIntake?(sourceId: string, signal?: AbortSignal): Promise<IntakeReceipt>;
  importIntakePage?(sourceId: string, member: string, page: number, signal?: AbortSignal): Promise<string>;
  downloadIntakeMember?(sourceId: string, member: string, filename: string, signal?: AbortSignal): Promise<void>;
  commit(importId: string, body: CommitRequest, signal?: AbortSignal): Promise<{ case_id: string; import_id: string; started: boolean }>;
  job(importId: string, signal?: AbortSignal): Promise<ImportJob>;
  importSourceMetadata?(sourceId: string, signal?: AbortSignal): Promise<ImportSourceMetadata>;
  withdrawImportSource?(sourceId: string, batchId: string, signal?: AbortSignal): Promise<WithdrawnImport>;
  /** What the withdrawal of this registration is doing now, if it runs from this window. */
  withdrawalStep?(sourceId: string, signal?: AbortSignal): Promise<string | undefined>;
  imports(signal?: AbortSignal, importId?: string): Promise<ImportSessionList>;
  importRecords?(sourceId: string, page?: number, signal?: AbortSignal, memberPath?: string, sourceRow?: number, pdfPage?: number): Promise<ImportRecordPage>;
  importReview?(sourceId: string, memberPath: string, query: {view: ImportReviewPage['view']; page: number; issueIndex?: number}, signal?: AbortSignal): Promise<ImportReviewPage>;
  compareImportRows?(sourceId: string, body: ImportRowCompareRequest, signal?: AbortSignal): Promise<ImportRowComparison>;
  /** Original rows whose direction their source leaves open, and the ones the user answered. */
  rowDirections?(page: number, signal?: AbortSignal): Promise<RowDirectionPage>;
  /** Starts the comparison of the case's books again where it broke off; changes nothing where it waits or runs. */
  compareLedgers?(signal?: AbortSignal): Promise<void>;
  /** Files whose rows state no currency though others of the file are proven in a foreign one, the answered ones included. */
  currencyQuestions?(signal?: AbortSignal): Promise<CurrencyQuestionList>;
  dateQuestions?(signal?: AbortSignal): Promise<DateQuestionList>;
  /** What an original asks of a whole table, the answered ones included. */
  tableQuestions?(signal?: AbortSignal): Promise<TableQuestionList>;
  answerImport?(sourceId: string, body: ImportAnswersRequest, signal?: AbortSignal): Promise<CommitStarted>;
  /** Starts an import that replaces this source; it is followed with `job`. */
  answerRowDirections?(sourceId: string, body: RowDirectionsRequest, signal?: AbortSignal): Promise<CommitStarted>;
  answerImport?(sourceId: string, body: ImportAnswersRequest, signal?: AbortSignal): Promise<CommitStarted>;
  importSignedAmounts?(sourceId: string, memberPath: string, signal?: AbortSignal): Promise<ImportSignedAmountReview | null>;
  importFundsReport?(sourceId: string, query: FundsReportQueryV1, signal?: AbortSignal): Promise<ImportReport>;
  verifyImportSource?(sourceId: string, query: Readonly<{ memberPath: string; expectedRevision: string }>, signal?: AbortSignal): Promise<ImportReportIntegrity>;
  importReportRecords?(sourceId: string, query: FundsReportRecordsQueryV1, signal?: AbortSignal): Promise<ImportReportRecords>;
  importReportAccounts?(sourceId: string, query: FundsReportAccountQueryV1, signal?: AbortSignal): Promise<ImportReportAccountOptions>;
  sources(flowId: string, page?: number, signal?: AbortSignal): Promise<FlowSourceList>;
  cleanup(dryRun: boolean, signal?: AbortSignal): Promise<CleanupResult>;
  /** The list of what a selection asked to import, kept so that a stop cannot lose the files still waiting; a host may leave it out. */
  selections?: Readonly<{
    pending(signal?: AbortSignal): Promise<ImportIntakeList>;
    record(body: ImportIntakeRequest, signal?: AbortSignal): Promise<ImportIntakeList>;
    bind(entryId: string, body: ImportIntakeBinding, signal?: AbortSignal): Promise<ImportIntakeList>;
    remove(entryId: string, signal?: AbortSignal): Promise<ImportIntakeList>;
    /** Keeping a copy of a listed file, and previewing an entry from its copy, so that a stopped selection goes on by itself. */
    store?(entryId: string, ordinal: number, file: Blob, signal?: AbortSignal): Promise<ImportIntakeStored>;
    preview?(entryId: string, signal?: AbortSignal, previewId?: string): Promise<ImportPreview>;
    forget?(entryIds: string[], stopped: boolean, unreadable?: boolean): Promise<ImportIntakeList>;
  }>;
  /** Re-reading retained originals after an upgrade (P5); a host may leave these out. */
  reread?(signal?: AbortSignal): Promise<RereadStatus>;
  revertReread?(expectedRevision: string, signal?: AbortSignal): Promise<RereadStatus>;
  /** ``forceLarge``: re-read a case too large for one package member now (its package cannot be exported until then). */
  applyReread?(signal?: AbortSignal, options?: { forceLarge?: boolean }): Promise<RereadStatus>;
  /** A preview of an original the re-read left for review; confirming it replaces its old registration. */
  reviewRereadSource?(sourceId: string, signal?: AbortSignal): Promise<ImportPreview>;
}

export interface FundsHostActionsV1 {
  openGraph?(signal?: AbortSignal): void | Promise<void>;
  openLegacyImport?(importId: string, signal?: AbortSignal): void | Promise<void>;
  downloadSource?(source: Readonly<{ sourceId: string; filename: string }>, signal?: AbortSignal): Promise<void>;
  downloadImportReport?(source: Readonly<{ sourceId: string; filename: string }>, signal?: AbortSignal): Promise<void>;
  downloadFundsReport?(source: FundsReportDownloadV1, signal?: AbortSignal): Promise<void>;
  sourceCopy?(sourceId: string, action: 'open' | 'reveal', signal?: AbortSignal): Promise<{ icon?: string }>;
}

export interface FundsPanelSessionV1 {
  readonly context: FundsCaseContextV1;
  readonly scopeKey: string;
  readonly generation: number;
  readonly signal: AbortSignal;
  readonly client: FundsCaseClientV1;
  readonly actions?: FundsHostActionsV1;
}

export interface FundsPanelHostV1 {
  readonly version: typeof FUNDS_PANEL_VERSION;
  readonly session: FundsPanelSessionV1 | null;
}
