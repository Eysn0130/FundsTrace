import type { WithdrawnImport } from '../../../contracts/api-v1';
import { ApiError, type FundsApi } from '../lib/api';
import type { FundsCaseContextV1, FundsHostActionsV1, FundsPanelSessionV1, FundsScopeBindingV1 } from '../panel/host';

export const changeChannel = 'fundstrace:reread:v1';

export interface WithdrawalCheck { id: string; sourceId?: string; batchId: string }

export function notifyChange(caseId: string, kind: 'data' | 'reread' | 'withdrawal-pending' | 'withdrawal-not-applied', withdrawal?: WithdrawalCheck) {
  const change = withdrawal ? { caseId, kind, withdrawal } : { caseId, kind };
  // A page which owns a listener can apply the change synchronously and
  // notify peers on that same channel, without receiving its own message.
  if (withdrawal && !window.dispatchEvent(new CustomEvent('funds:withdrawal', { detail: change, cancelable: true }))) return;
  if (typeof window.BroadcastChannel !== 'function') return;
  const channel = new window.BroadcastChannel(changeChannel);
  channel.postMessage(change);
  channel.close();
}

// A lost DELETE response is not a receipt. Check the exact historical batch
// and the current registration between two reads of the same case revision.
// Use imports, not job: the latter can also settle a pending import lease.
export async function withdrawalOutcome(api: FundsApi, caseId: string, check: WithdrawalCheck) {
  const { sourceId, batchId, id } = check;
  const signal = AbortSignal.timeout(120_000);
  const before = await api.stats(caseId, signal);
  if (before.case_id !== caseId || !/^[0-9a-f]{32}$/.test(before.analysis_revision ?? '')) return;
  let active: boolean | undefined;
  if (sourceId) {
    if (!api.importSourceMetadata) return;
    const history = await api.imports(caseId, signal, sourceId);
    const item = history.items[0];
    if (history.case_id !== caseId || history.items.length !== 1 || item.case_id !== caseId || item.import_id !== sourceId
      || item.stage !== 'done' || item.result?.source_id !== sourceId || item.result.batch_id !== batchId) return;
    const source = await api.importSourceMetadata(caseId, sourceId, signal);
    if (source.case_id !== caseId || source.source_id !== sourceId) return;
    if (source.withdrawn === true && source.active_batch_id === null) active = false;
    else if (source.withdrawn === false && source.active_batch_id === batchId) active = true;
    else return;
  }
  // Another window may have withdrawn the same source after this attempt
  // failed. Only this operation's transaction can supply a success receipt.
  const result = await api.withdrawalStatus?.(caseId, batchId, id, sourceId, signal);
  if (!result || result.case_id !== caseId || result.operation_id !== id || result.source_id !== (sourceId ?? null)
      || result.batch_id !== batchId || result.analysis_revision !== before.analysis_revision
      || typeof result.batch_active !== 'boolean' || (active !== undefined && active !== result.batch_active)
      || (result.state !== 'not_applied' && (result.state !== 'withdrawn' || result.batch_active))) return;
  const after = await api.stats(caseId, signal);
  if (after.case_id !== caseId || after.analysis_revision !== before.analysis_revision) return;
  return result.state;
}

export class FundsSessionRevokedError extends Error {
  readonly code = 'session_revoked';
  constructor() { super('案件会话已撤销，请使用当前工作区。'); this.name = 'AbortError'; }
}

/** Bind once; revocation prevents a captured old callback from starting work. */
export function createHttpFundsSession({ context, scopeKey, generation, transport, actions = {}, canWrite, withdrawalRevision, onWithdrawn }: {
  context: FundsCaseContextV1; scopeKey: string; generation: number; transport: FundsApi; actions?: FundsHostActionsV1;
  canWrite?: () => boolean;
  withdrawalRevision?: () => number | undefined;
  onWithdrawn?: (result: WithdrawnImport, signal: AbortSignal) => Promise<void>;
}): { session: FundsPanelSessionV1; revoke: () => void } {
  if (typeof context.caseId !== 'string' || !context.caseId || typeof context.name !== 'string' || typeof scopeKey !== 'string' || !scopeKey || !Number.isSafeInteger(generation) || generation < 0) throw new Error('案件会话绑定无效。');
  const binding: FundsScopeBindingV1 = Object.freeze({ caseId: context.caseId, scopeKey, generation });
  const boundContext = Object.freeze({ caseId: context.caseId, name: context.name });
  const lifetime = new AbortController();
  const ensureActive = (signal?: AbortSignal) => {
    if (lifetime.signal.aborted) throw new FundsSessionRevokedError();
    if (signal?.aborted) throw new DOMException('操作已中止。', 'AbortError');
  };
  const run = async <T>(signal: AbortSignal | undefined, operation: (combined: AbortSignal) => T | Promise<T>): Promise<T> => {
    ensureActive(signal);
    const controller = new AbortController();
    const abort = () => controller.abort();
    lifetime.signal.addEventListener('abort', abort, { once: true });
    signal?.addEventListener('abort', abort, { once: true });
    try {
      // The binding is rechecked before dispatch and after asynchronous return.
      ensureActive(signal);
      const result = await operation(controller.signal);
      ensureActive(signal);
      return result;
    } finally {
      lifetime.signal.removeEventListener('abort', abort);
      signal?.removeEventListener('abort', abort);
    }
  };
  // Recheck at dispatch. Even a callback captured while editable must
  // stop on a failed opening, an inactive panel or a replacement binding.
  const write = <T>(signal: AbortSignal | undefined, operation: (combined: AbortSignal) => Promise<T>) =>
    run(signal, combined => {
      if (canWrite && !canWrite()) throw Object.assign(new Error('当前案件不可编辑，请等待读取完成或重新打开。'), { code: 'case_not_editable' });
      return operation(combined);
    });
  const caseId = binding.caseId;
  const client: FundsPanelSessionV1['client'] = {
    binding,
    stats: signal => run(signal, combined => transport.stats(caseId, combined)),
    flows: (filters, signal) => run(signal, combined => transport.flows(caseId, filters, combined)),
    reportsPreviewProgress: true,
    preview: (file, signal, previewId) => write(signal, combined => previewId ? transport.preview(caseId, file, combined, previewId)
      : transport.preview(caseId, file, combined)),
    repreview: (importId, body, signal, previewId) => write(signal, combined => previewId
      ? transport.repreview(caseId, importId, body, combined, previewId) : transport.repreview(caseId, importId, body, combined)),
    commit: (importId, body, signal) => write(signal, combined => transport.commit(caseId, importId, body, combined)),
    job: (importId, signal) => run(signal, combined => transport.job(caseId, importId, combined)),
    imports: (signal, importId) => run(signal, combined => transport.imports(caseId, combined, importId)),
    sources: (flowId, page = 1, signal) => run(signal, combined => transport.sources(caseId, flowId, page, combined)),
    cleanup: (dryRun, signal) => (dryRun ? run : write)(signal, combined => transport.cleanup(caseId, dryRun, combined)),
  };
  const { selections, recordSelection, bindSelection, removeSelection } = transport;
  if (selections && recordSelection && bindSelection && removeSelection) client.selections = {
    pending: signal => run(signal, combined => selections(caseId, combined)),
    record: (body, signal) => write(signal, combined => recordSelection(caseId, body, combined)),
    bind: (entryId, body, signal) => write(signal, combined => bindSelection(caseId, entryId, body, combined)),
    remove: (entryId, signal) => write(signal, combined => removeSelection(caseId, entryId, combined)),
    ...(transport.storeSelectionFile && transport.previewSelection && transport.forgetSelectionFiles ? {
      // Giving copies up and keeping them change nothing of the case: neither waits for it to be editable.
      forget: (entryIds: string[], stopped: boolean, unreadable = false) => unreadable ? transport.forgetSelectionFiles!(caseId, entryIds, stopped, true)
        : transport.forgetSelectionFiles!(caseId, entryIds, stopped),
      store: (entryId: string, ordinal: number, file: Blob, signal?: AbortSignal) => run(signal, combined => transport.storeSelectionFile!(caseId, entryId, ordinal, file, combined)),
      preview: (entryId: string, signal?: AbortSignal, previewId?: string) => write(signal, combined => previewId
        ? transport.previewSelection!(caseId, entryId, combined, previewId) : transport.previewSelection!(caseId, entryId, combined)),
    } : {}),
  };
  const previewDirectory = transport.previewDirectory;
  if (previewDirectory) client.previewDirectory = (files, signal, previewId) => write(signal, combined => previewId
    ? previewDirectory(caseId, files, combined, previewId) : previewDirectory(caseId, files, combined));
  const importModelTrial = transport.importModelTrial;
  if (importModelTrial) client.importModelTrial = (importId, body, signal) =>
    write(signal, combined => importModelTrial(caseId, importId, body, combined));
  const importReferenceTrial = transport.importReferenceTrial;
  if (importReferenceTrial) client.importReferenceTrial = (importId, body, signal) =>
    write(signal, combined => importReferenceTrial(caseId, importId, body, combined));
  const importColumnEvidence = transport.importColumnEvidence;
  if (importColumnEvidence) client.importColumnEvidence = (importId, body, signal) =>
    run(signal, combined => importColumnEvidence(caseId, importId, body, combined));
  const { columnDecisions, columnValues, askColumn, previewLateColumns } = transport;
  if (columnDecisions) client.columnDecisions = (importId, revision, signal) =>
    run(signal, combined => columnDecisions(caseId, importId, revision, combined));
  if (columnValues) client.columnValues = (importId, revision, positions, signal) =>
    run(signal, combined => columnValues(caseId, importId, revision, positions, combined));
  if (askColumn) client.askColumn = (importId, body, signal) =>
    write(signal, combined => askColumn(caseId, importId, body, combined));
  if (previewLateColumns) client.previewLateColumns = (importId, body, signal) =>
    write(signal, combined => previewLateColumns(caseId, importId, body, combined));
  const { intakeStatus, importIntake, importIntakePage, downloadIntakeMember } = transport;
  if (intakeStatus) client.intakeStatus = signal => run(signal, intakeStatus);
  if (importIntake) client.importIntake = (sourceId, signal) => run(signal, combined => importIntake(caseId, sourceId, combined));
  if (importIntakePage) client.importIntakePage = (sourceId, member, page, signal) =>
    run(signal, combined => importIntakePage(caseId, sourceId, member, page, combined));
  if (downloadIntakeMember) client.downloadIntakeMember = (sourceId, member, filename, signal) =>
    run(signal, combined => downloadIntakeMember(caseId, sourceId, member, filename, combined));
  const { reread, revertReread, applyReread, reviewRereadSource } = transport;
  if (reviewRereadSource) client.reviewRereadSource = (sourceId, signal) => write(signal, combined => reviewRereadSource(caseId, sourceId, combined));
  if (reread) client.reread = signal => run(signal, combined => reread(caseId, combined));
  if (revertReread) client.revertReread = (revision, signal) =>
    write(signal, combined => revertReread(caseId, revision, combined));
  if (applyReread) client.applyReread = (signal, options) => write(signal, combined => applyReread(caseId, combined, options));
  const { importSourceMetadata, withdrawImportSource } = transport;
  // A menu authorizes only its own registration, until it closes or the
  // screen changes. A later read must not reactivate an earlier confirmation.
  let offer: { sourceId: string; batchId: string; revision?: number; signal?: AbortSignal } | undefined;
  if (importSourceMetadata) client.importSourceMetadata = (sourceId, signal) => run(signal, async combined => {
    const menu = offer = { sourceId, batchId: '', revision: withdrawalRevision?.(), signal };
    const source = await importSourceMetadata(caseId, sourceId, combined);
    if (!combined.aborted && source.case_id === caseId && source.source_id === sourceId && source.active_batch_id && source.withdrawn === false) {
      menu.batchId = source.active_batch_id;
    }
    return source;
  });
  let under: WithdrawalCheck | undefined;
  const { withdrawalStatus } = transport;
  if (withdrawImportSource && withdrawalStatus) client.withdrawalStep = (sourceId, signal) => run(signal, async combined =>
    under?.sourceId === sourceId ? (await withdrawalStatus(caseId, under.batchId, under.id, sourceId, combined)).message : undefined);
  if (withdrawImportSource) {
    // A canvas dialog shares its host document. An invalidation can retire
    // its menu even while metadata is still in flight.
    if (!withdrawalRevision) window.addEventListener('funds:case-data-changed', event => {
      const change = (event as CustomEvent).detail;
      if (change?.caseId === caseId && change.generation === generation) offer = undefined;
    }, { signal: lifetime.signal });
    const available = () => !importSourceMetadata || (offer?.batchId && !offer.signal?.aborted && offer.revision === withdrawalRevision?.());
    const authorize = (original: typeof offer): NonNullable<typeof client.withdrawImportSource> =>
      (sourceId, batchId, signal) => write(signal, async combined => {
        if (!available() || original !== offer || (original && (original.sourceId !== sourceId || original.batchId !== batchId))) {
          throw new Error('该原件的导入状态已变化，请重新核对文件信息。');
        }
        offer = undefined;
        const check = { id: crypto.randomUUID(), sourceId, batchId };
        let result: WithdrawnImport | undefined;
        under = check;
        try {
          // Only the UI is revocable after dispatch. The original case owns
          // the response even when its dialog or session has already gone.
          result = transport.withdrawalStatus
            ? await withdrawImportSource(caseId, sourceId, batchId, undefined, check.id)
            : await withdrawImportSource(caseId, sourceId, batchId);
          if (result?.case_id !== caseId || result.source_id !== sourceId || result.batch_id !== batchId) {
            throw new Error('撤回回执与当前原件不一致，请重新核对文件信息。');
          }
        } catch (error) {
          if (error instanceof ApiError && error.status !== undefined && [400, 403, 404, 409, 422].includes(error.status)) throw error;
          notifyChange(caseId, 'withdrawal-pending', check);
          const outcome = await withdrawalOutcome(transport, caseId, check).catch(() => undefined);
          if (outcome === 'not_applied') {
            notifyChange(caseId, 'withdrawal-not-applied', check);
            throw new Error('本次撤回未生效。请核对最新导入记录。', { cause: error });
          }
          if (!outcome) {
            if (result) throw error;
            throw new Error('撤回结果尚未确认，请重新打开原件信息核对。', { cause: error });
          }
          // Only settle this operation. Ordinary data changes can overtake
          // the original transaction while another window is still waiting.
          notifyChange(caseId, 'data', check);
          return { case_id: caseId, source_id: sourceId, batch_id: batchId };
        }
        if (combined.aborted) notifyChange(caseId, 'data');
        else await onWithdrawn?.(result, combined);
        return result;
      });
    Object.defineProperty(client, 'withdrawImportSource', {
      enumerable: true, get: () => (!canWrite || canWrite()) && available() ? authorize(offer) : undefined,
    });
  }
  // Read-only receipts retain their read and job APIs. Optional actions
  // also reflect live availability when the host sends a context update.
  if (canWrite) {
    for (const name of ['revertReread', 'applyReread', 'reviewRereadSource'] as const) {
      const method = client[name];
      if (method) Object.defineProperty(client, name, { get: () => canWrite() ? method : undefined });
    }
  }
  const importRecords = transport.importRecords;
  if (importRecords) client.importRecords = (sourceId, page = 1, signal, memberPath, sourceRow, pdfPage) => run(signal, combined => {
    if (pdfPage !== undefined) return importRecords(caseId, sourceId, page, combined, memberPath, sourceRow, pdfPage);
    if (sourceRow !== undefined) return importRecords(caseId, sourceId, page, combined, memberPath, sourceRow);
    if (memberPath !== undefined) return importRecords(caseId, sourceId, page, combined, memberPath);
    return importRecords(caseId, sourceId, page, combined);
  });
  const { importReview, compareImportRows, importSignedAmounts } = transport;
  if (importReview) client.importReview = (sourceId, memberPath, query, signal) => run(signal, combined => importReview(caseId, sourceId, memberPath, query, combined));
  if (compareImportRows) client.compareImportRows = (sourceId, body, signal) =>
    run(signal, combined => compareImportRows(caseId, sourceId, body, combined));
  if (importSignedAmounts) client.importSignedAmounts = (sourceId, memberPath, signal) =>
    run(signal, combined => importSignedAmounts(caseId, sourceId, memberPath, combined));
  const { rowDirections, answerRowDirections } = transport;
  if (rowDirections) client.rowDirections = (page, signal) => run(signal, combined => rowDirections(caseId, page, combined));
  if (answerRowDirections) {
    const answer: FundsPanelSessionV1['client']['answerRowDirections'] = (sourceId, body, signal) =>
      write(signal, combined => answerRowDirections(caseId, sourceId, body, combined));
    Object.defineProperty(client, 'answerRowDirections', { enumerable: true, get: () => !canWrite || canWrite() ? answer : undefined });
  }
  const { compareLedgers } = transport;
  if (compareLedgers) {
    const again = (signal?: AbortSignal) => write(signal, combined => compareLedgers(caseId, combined));
    Object.defineProperty(client, 'compareLedgers', { enumerable: true, get: () => !canWrite || canWrite() ? again : undefined });
  }
  const { currencyQuestions, dateQuestions, tableQuestions, answerImport } = transport;
  if (dateQuestions) client.dateQuestions = signal => run(signal, combined => dateQuestions(caseId, combined));
  if (tableQuestions) client.tableQuestions = signal => run(signal, combined => tableQuestions(caseId, combined));
  if (currencyQuestions) client.currencyQuestions = signal => run(signal, combined => currencyQuestions(caseId, combined));
  if (answerImport) {
    const answer: FundsPanelSessionV1['client']['answerImport'] = (sourceId, body, signal) =>
      write(signal, combined => answerImport(caseId, sourceId, body, combined));
    Object.defineProperty(client, 'answerImport', { enumerable: true, get: () => !canWrite || canWrite() ? answer : undefined });
  }
  const { importFundsReport, verifyImportSource, importReportRecords, importReportAccounts } = transport;
  if (importFundsReport) client.importFundsReport = (sourceId, query, signal) => run(signal, combined => importFundsReport(caseId, sourceId, query, combined));
  if (verifyImportSource) client.verifyImportSource = (sourceId, query, signal) => run(signal, combined => verifyImportSource(caseId, sourceId, query, combined));
  if (importReportRecords) client.importReportRecords = (sourceId, query, signal) => run(signal, combined => importReportRecords(caseId, sourceId, query, combined));
  if (importReportAccounts) client.importReportAccounts = (sourceId, query, signal) => run(signal, combined => importReportAccounts(caseId, sourceId, query, combined));
  const boundActions: FundsHostActionsV1 = {};
  const { openGraph, openLegacyImport, downloadSource, downloadImportReport, downloadFundsReport, sourceCopy } = actions;
  if (openGraph) boundActions.openGraph = signal => run(signal, combined => openGraph(combined));
  if (openLegacyImport) boundActions.openLegacyImport = (importId, signal) => run(signal, combined => openLegacyImport(importId, combined));
  if (downloadSource) boundActions.downloadSource = (source, signal) => run(signal, combined => downloadSource(source, combined));
  if (downloadImportReport) boundActions.downloadImportReport = (source, signal) => run(signal, combined => downloadImportReport(source, combined));
  if (downloadFundsReport) boundActions.downloadFundsReport = (source, signal) => run(signal, combined => downloadFundsReport(source, combined));
  if (sourceCopy) boundActions.sourceCopy = (sourceId, action, signal) => run(signal, combined => sourceCopy(sourceId, action, combined));
  return {
    session: Object.freeze({ context: boundContext, scopeKey, generation, signal: lifetime.signal, client: Object.freeze(client), actions: Object.freeze(boundActions) }),
    revoke: () => lifetime.abort(),
  };
}
