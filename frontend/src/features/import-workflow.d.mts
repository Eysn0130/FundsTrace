import type { ColumnSuggestionValues, ColumnUseDecisions, DirectionValues, ImportJob, ImportPreview, ImportSession, MemberMapping, PartyColumn } from '../../../contracts/api-v1';
import type { FundsCaseClientV1, FundsCaseContextV1 } from '../panel/host';
import type { FundsFeedbackPort } from '../feedback/Feedback';

export function sourceIssueMessage(code: string): string;
export function isPacked(preview: ImportPreview | null | undefined): boolean;
export function packedMapping(item: ImportItem, member: string | undefined): { member_path: string; mode: 'A' | 'B';
  mapping: Record<string, string>; columns: string[] } | undefined;
export type ImportPhase = 'queued' | 'uploading' | 'previewing' | 'ready' | 'committing' | 'polling' | 'done' | 'failed' | 'unknown' | 'skipped';
export interface ImportItem {
  id: string; filename: string; directory: boolean; phase: ImportPhase; importId: string | null;
  preview: ImportPreview | null; job: ImportJob | null; resume: ImportSession | null;
  mode: 'A' | 'B'; mapping: Record<string, string>; marked: string[]; selfAccounts: string[]; selfAccountsText: string;
  referencePolicy: boolean; dirty: boolean; error: string;
  /** Every direction value of this file the user gave a meaning, once they changed one. */
  directionValues?: DirectionValues[];
  partyColumns?: PartyColumn[];
  /** The columns chosen for single files of an archive since the last preview. */
  memberMappings?: MemberMapping[];
  referenceReview?: { message: string; positions?: [number, number] };
  materialGroupId?: string;
  sizeBytes?: number; processingMs?: number; loadingMembers?: boolean; queryingOnly?: boolean;
  /** One batch of an upload over a package limit: already a ready import. */
  batch?: { index: number; count?: number | null };
  /** Rows the running first preview has read so far, from its progress channel. */
  rowsRead?: number;
  /** Why a first preview has not started reading yet (a startup redo holds the slot), or that it is summarizing. */
  previewNote?: string;
  /** An estimate (0-99) of the upload the running preview has interpreted, from its progress channel. */
  previewPercent?: number;
  columnDecisions?: ColumnUseDecisions['decisions'];
  /** Original values of the suggested columns, by position. */
  columnValues?: Record<string, ColumnSuggestionValues['columns'][number]['values']>;
  columnQuestions?: ColumnUseDecisions['questions'];
  columnsPending?: number;
  checkedColumns?: string[];
  columnError?: string;
  columnHistory?: boolean;
  autoHeld?: boolean;
  replacement?: { batchId: string; rowsChanged: boolean };
}
export interface ImportState { items: ImportItem[]; selectedId: string | null; reading: boolean; running: boolean; stopped: boolean; error: string; withdrawing: boolean; dataVersion: number }
export function adoptedColumn(row: { basis?: string | null }): boolean;
export function canWithdrawColumn(row: ColumnUseDecisions['decisions'][number]): boolean;
export function amountUnread(summary: ImportPreview['table_summary']): boolean;
export function namesAmount(columns: readonly unknown[]): boolean;
export function hasFixedPdfLayout(preview: ImportPreview | null | undefined): boolean;
/** Folder requests to send, or null when the folder is over one request's limits (ask for a ZIP). */
export function folderBatches<T extends { size: number }>(files: T[]): T[][] | null;
export const FOLDER_LIMIT_MESSAGE: string;
export interface ImportWorkflow {
  snapshot(): ImportState; subscribe(listener: () => void): () => void; start(): Promise<void>;
  upload(read: (signal: AbortSignal) => File[] | Promise<File[]>, directory?: boolean): Promise<void>;
  append(read: (signal: AbortSignal) => File[] | Promise<File[]>, directory?: boolean): Promise<void>;
  remove(id: string): boolean;
  withdraw(id: string, batchId: string): Promise<boolean>;
  select(id: string): void; stop(message?: string): void; dispose(): void;
  acceptAssisted(id: string, revision: string, value: ImportPreview): void;
  /** A finished import that replaced the one this item shows. */
  replaced(id: string, job: ImportJob): void;
  checkColumns(id: string, checked: string[]): void;
  reviewMapping(id: string): Promise<void>;
  confirmColumns(id: string, receipts: string[]): Promise<void>;
  rejectColumn(id: string, receipt: string): Promise<void>;
  askColumn(id: string, position: string): Promise<void>;
  reviewReference(id: string): Promise<void>;
  edit(id: string, change: Partial<Pick<ImportItem, 'mode' | 'mapping' | 'directionValues' | 'partyColumns' | 'memberMappings' | 'marked' | 'selfAccounts' | 'selfAccountsText' | 'referencePolicy'>>): void;
  commit(id: string): Promise<void>; query(id: string): Promise<void>; repreview(id: string): Promise<void>; settled(importId: string): void;
}
export function createImportWorkflow(options: { target: FundsCaseContextV1; client: FundsCaseClientV1; signal: AbortSignal;
  resume?: ImportSession; surface?: 'v1' | 'legacy'; columnWaitMs?: number; valueRetryMs?: number; onImported?: () => void | Promise<void>; onTask?: FundsFeedbackPort['task'] }): ImportWorkflow;
