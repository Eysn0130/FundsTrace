import type { ImportJob, ImportPreview, ImportSession } from '../../../contracts/api-v1';
import type { ColumnSuggestions, FundsCaseClientV1, FundsCaseContextV1 } from '../panel/host';
import type { FundsFeedbackPort } from '../feedback/Feedback';

export type ImportPhase = 'queued' | 'uploading' | 'previewing' | 'ready' | 'committing' | 'polling' | 'done' | 'failed' | 'unknown' | 'skipped';
export interface ImportItem {
  id: string; filename: string; directory: boolean; phase: ImportPhase; importId: string | null;
  preview: ImportPreview | null; job: ImportJob | null; resume: ImportSession | null;
  mode: 'A' | 'B'; mapping: Record<string, string>; marked: string[]; selfAccounts: string[]; selfAccountsText: string;
  referencePolicy: boolean; dirty: boolean; error: string;
  referenceReview?: { message: string; positions?: [number, number] };
  materialGroupId?: string;
  sizeBytes?: number; processingMs?: number; loadingMembers?: boolean; queryingOnly?: boolean;
  /** One batch of an upload over a package limit: already a ready import. */
  batch?: { index: number; count?: number | null };
  /** Rows the running first preview has read so far, from its progress channel. */
  rowsRead?: number;
  /** Why a first preview has not started reading yet (for example a startup redo holds the slot). */
  previewNote?: string;
  /** Open columns of this preview the background models are still deciding. */
  columnsPending?: number;
  /** Their suggestions for this preview: shown to confirm, never a mapping by themselves. */
  columnDecisions?: ColumnSuggestions['decisions'];
  /** An automatic upload waiting for those answers before it is submitted. */
  autoHeld?: boolean;
}
export interface ImportState { items: ImportItem[]; selectedId: string | null; reading: boolean; running: boolean; stopped: boolean; error: string; withdrawing: boolean; dataVersion: number }
export function hasFixedPdfLayout(preview: ImportPreview | null | undefined): boolean;
/** Folder requests to send, or null when the folder is over one request's limits (ask for a ZIP). */
export function folderBatches<T extends { size: number }>(files: T[]): T[][] | null;
export const FOLDER_LIMIT_MESSAGE: string;
export const COLUMN_WAIT_MS: number;
export interface ImportWorkflow {
  snapshot(): ImportState; subscribe(listener: () => void): () => void; start(): Promise<void>;
  upload(read: (signal: AbortSignal) => File[] | Promise<File[]>, directory?: boolean): Promise<void>;
  append(read: (signal: AbortSignal) => File[] | Promise<File[]>, directory?: boolean): Promise<void>;
  remove(id: string): boolean;
  withdraw(id: string, batchId: string): Promise<boolean>;
  select(id: string): void; stop(message?: string): void; dispose(): void;
  acceptAssisted(id: string, revision: string, value: ImportPreview): void;
  reviewReference(id: string): Promise<void>;
  edit(id: string, change: Partial<Pick<ImportItem, 'mode' | 'mapping' | 'marked' | 'selfAccounts' | 'selfAccountsText' | 'referencePolicy'>>): void;
  commit(id: string): Promise<void>; query(id: string): Promise<void>; repreview(id: string): Promise<void>; settled(importId: string): void;
  confirmColumns(id: string, receipts: string[]): Promise<void>;
  rejectColumn(id: string, receipt: string): Promise<void>;
}
export function createImportWorkflow(options: { target: FundsCaseContextV1; client: FundsCaseClientV1; signal: AbortSignal;
  resume?: ImportSession; surface?: 'v1' | 'legacy'; columnWaitMs?: number; onImported?: () => void | Promise<void>; onTask?: FundsFeedbackPort['task'] }): ImportWorkflow;
