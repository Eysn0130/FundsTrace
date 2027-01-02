/* Shared import state for both entry points. Hosts own HTTP, leases and refresh. */
// One folder request carries at most these (the server's multipart and size
// bounds). A folder is never split here: separate requests would lose readings
// that belong to the whole upload, such as another file's currency note. The
// server splits an over-limit ZIP into batches itself and keeps them, so a
// larger folder is refused with that advice. A file the server must refuse on
// its own still goes alone, so it never takes its neighbours with it.
const FOLDER_FILES = 1000, FOLDER_BYTES = 300 * 1024 * 1024, FOLDER_FILE_BYTES = 256 * 1024 * 1024;
export const FOLDER_LIMIT_MESSAGE = '所选文件夹超过 1000 个文件或 300 MB，不能作为一次导入读取。请压缩为 ZIP（不超过 300 MB）后上传，系统会自动分批并按整份资料判断币种；也可以分成较小的文件夹分别导入。';

/** Whether the original is an archive whose files are each read by their own columns. */
export function isPacked(preview) {
  return !!preview?.table_summary?.profile?.startsWith('funds-trace-table-archive-');
}

/** The columns of one file inside an archive as the user left them, or nothing where the file is not one table with one heading. */
export function packedMapping(item, member) {
  const tables = (item.preview?.table_summary?.documents ?? []).filter(row => row.member_path === member);
  const own = tables.length === 1 && tables[0].header_rows?.length === 1 ? tables[0] : undefined;
  if (!own) return undefined;
  const chosen = item.memberMappings?.find(row => row.member_path === member);
  return { member_path: member, mode: chosen?.mode ?? (own.mode || item.mode), mapping: { ...(chosen?.mapping ?? own.mapping) }, columns: own.columns ?? [] };
}

export function folderBatches(files) {
  const alone = files.filter(file => file.size > FOLDER_FILE_BYTES);
  const rest = files.filter(file => !(file.size > FOLDER_FILE_BYTES));
  if (rest.length > FOLDER_FILES || rest.reduce((total, file) => total + (file.size ?? 0), 0) > FOLDER_BYTES) return null;
  return [...alone.map(file => [file]), ...(rest.length ? [rest] : [])];
}

// Only a fresh automatic upload waits for suggestions. A later answer remains
// readable on the imported revision. Only a whole set the server holds
// adoptable replaces the import, once, and never after the user stopped.
const COLUMN_WAIT_MS = 30_000;
const readyRevision = preview => preview?.ready_evidence?.revision ?? preview?.layout_review?.revision;
const obsolete = failure => ['reread_source_changed', 'ready_evidence_stale', 'ready_evidence_unavailable', 'ready_evidence_expired',
  'source_changed', 'source_missing'].includes(failure?.code);
export function sourceIssueMessage(code) {
  if (code === 'source_missing') return '原件缺失，请核对文件后重新预览。';
  if (code === 'source_changed') return '原件已变化，请核对文件后重新预览。';
  if (code === 'ready_evidence_expired') return '预览已到期，继续导入时将按原映射重新预览。';
  return '原批次或预览已变化，请刷新导入记录后重新核对。';
}
const revisionFor = item => readyRevision(item.preview) ?? item.resume?.request?.ready_revision;
const clearedColumns = { columnHistory: false, columnDecisions: undefined, columnValues: undefined, columnQuestions: undefined, columnsPending: 0,
  columnError: '', checkedColumns: [], autoHeld: false, autoSubmit: false };

export function hasFixedPdfLayout(preview) {
  const profile = preview?.table_summary?.profile;
  return profile === 'pdf-review-v1' || profile === 'pdf-text-ledger-v1' || profile === 'pdf-text-observation-v1';
}

// A table of which only the direction marks were kept, because no column is known to hold the amount.
// The service takes no column choice for it.
export const amountUnread = summary => summary?.profile === 'funds-trace-table-v175' && summary.accepted === 0
  && !!summary.reason_counts?.csv_physical_source_only;
export const namesAmount = columns => columns.some(column => /^(交易|发生)?(金额|发生额)([（(].*[)）])?$/.test(String(column).replace(/\s/g, '')));
// A column the server checked whole and holds adoptable without the user. The
// server proves it again before anything is read with it.
function assessedColumn(row) {
  return row?.status === 'suggested' && row.basis === 'model_header_choice' && row.admission === 'auto'
    && row.agreement?.admitted === true && row.gate?.threshold_basis === 'calibrated_unit'
    && row.proof?.kind === 'assessed_column' && row.proof.level === 'assessed'
    && /^[0-9a-f]{64}$/.test(row.proof.calibration_sha256);
}
// Mapping evidence of a column adopted without the user. A rule's own column has
// a receipt to withdraw only when the whole-column check adopted it.
export const adoptedColumn = row => row.basis === 'model_agreed' || row.basis === 'model_verified'
  || row.basis === 'rule_verified';
// What the rules froze before any question was asked stays as it is.
const ruledColumn = row => row.status === 'frozen' && (row.basis === 'rule_balance_chain' || row.basis === 'rule_column_proof');
// Undo belongs to an existing frozen receipt, independent of today's admission gate.
export function canWithdrawColumn(row) {
  return row?.status === 'frozen' && (row.proof?.kind === 'three_vote_agreement'
    || row.proof?.kind === 'assessed_column');
}

export function createImportWorkflow(options) {
  const lifetime = new AbortController(), listeners = new Set();
  const receiptChecks = new WeakMap(), columnWatches = new WeakMap();
  const unconfirmed = '原任务未确认完成，后续文件未上传';
  const noSpace = failure => failure?.code === 'disk_low';  // A certain no of the service, nothing was written.
  const STOPPED_MESSAGE = '已停止后续文件；已提交任务继续处理';
  const OWED_MESSAGE = '上次没有导完，请重新选择这个文件。';
  const EXPIRED_MESSAGE = '尚未入账，上次的预览已失效，请重新选择这个文件。';
  const ELSEWHERE_MESSAGE = '这个文件正在另一个窗口中处理。';
  const CHANGED_MESSAGE = '导入状态已变化，请从导入记录核对。';
  const UNREADABLE_MESSAGE = '这个文件上次未能读取，请重新选择。';
  const PARTIAL_MESSAGE = '上次没有导完，其余批次请从导入记录继续。';
  const UNLISTED_MESSAGE = '导入清单未能更新，请重新开始导入。';
  let items = [], serial = 0, selectedId = null, reading = false, running = false, stopped = false, error = '', started = false;
  let intake = 0, dataVersion = 0, withdrawing = false;
  let snapshot;
  const alive = () => !lifetime.signal.aborted && !options.signal.aborted;
  const current = (item, token) => alive() && items.includes(item) && item.request === token;
  const active = item => ['uploading', 'previewing', 'committing', 'polling'].includes(item.phase);
  function publish() {
    snapshot = { items: items.map(({ files, clockStart, timed, autoCancelled, prepared, autoSubmit, copy, unsent, ...item }) => ({ ...item })), selectedId, reading, running, stopped, error, dataVersion, withdrawing };
    for (const listener of listeners) listener();
  }
  function task(item) {
    if (!alive() || !item.importId) return;
    options.onTask?.({ id: `import:${item.importId}`, importId: item.importId, operation: 'import',
      status: item.phase === 'done' ? 'success' : item.phase === 'failed' ? 'error' : item.phase === 'unknown' ? 'unknown' : 'running',
      title: item.phase === 'done' ? '流水导入已完成' : item.phase === 'failed' ? '流水导入未完成' : item.phase === 'unknown' ? '导入结果待核对' : '正在导入流水',
      detail: item.phase === 'unknown' ? '只查询原任务，确认前不会再次提交。' : item.phase === 'done' ? '处理结果已保存，可打开原任务查看。' : '关闭进度后已提交任务仍继续。',
      progress: item.job?.total > 0 ? { done: item.job.done, total: item.job.total } : null });
  }
  function update(item, value) {
    if (item.timed && value.phase && value.phase !== item.phase) {
      if (item.clockStart !== null) { item.processingMs = (item.processingMs ?? 0) + performance.now() - item.clockStart; item.clockStart = null; }
      if (['uploading', 'previewing', 'committing', 'polling'].includes(value.phase)) item.clockStart = performance.now();
    }
    if (value.phase === 'unknown') { item.timed = false; item.processingMs = undefined; item.clockStart = null; }
    Object.assign(item, value); publish();
  }
  function makeItem(filename, files = [], directory = false) {
    return { id: String(++serial), filename, files, directory, phase: 'queued', importId: null, preview: null, job: null,
      mode: 'A', mapping: {}, mappingDrafts: {}, marked: [], selfAccounts: [], selfAccountsText: '', referencePolicy: false, dirty: false, error: '', request: 0,
      notified: false, selectionInitialized: false, resume: null, sizeBytes: files.length ? files.reduce((total, file) => total + file.size, 0) : undefined,
      timed: files.length > 0, clockStart: null, processingMs: undefined };
  }
  function accept(item, value) {
    if (value.case_id !== options.target.caseId || item.importId && value.import_id !== item.importId) throw new Error('预览与当前案件导入记录不一致。');
    item.importId = value.import_id; if (!item.directory) item.filename = value.filename; item.preview = value;
    if (item.replacement) item.replacement = { ...item.replacement,
      rowsChanged: item.replacement.rowsChanged || item.replacement.previousRows !== value.table_summary?.accepted };
    if (value.batch) item.batch = value.batch;
    item.directionValues = item.partyColumns = item.memberMappings = undefined;
    item.mode = value.mode; item.mapping = { ...value.mapping }; item.mappingDrafts[value.mode] = item.mapping; item.referencePolicy = value.reference_policy === 'transaction-reference-v1';
    if (!item.selectionInitialized) { item.marked = value.self_accounts_in_file.map(account => account.account); item.selectionInitialized = true; }
    // An upload over a package limit arrives as batches of whole members; each
    // further batch is already a ready import and needs no second upload.
    if (value.next_batches?.length) {
      // Each batch is already a ready import: one not committed stays in the import records.
      const batches = value.next_batches.map(batch => Object.assign(makeItem(batch.filename), { prepared: batch, batch: batch.batch, materialGroupId: item.materialGroupId, entry: item.entry }));
      items.splice(items.indexOf(item) + 1, 0, ...batches);
    }
    columnWatches.delete(item);
    update(item, { retiredRevision: undefined, dirty: false, phase: 'ready', error: '', referenceReview: undefined, ...clearedColumns });
    // The public mapping evidence does not contain a receipt ID. A column
    // already adopted can still be withdrawn when there are no new questions.
    if (value.column_questions || value.column_review_positions || value.table_summary?.mapping_evidence?.some(adoptedColumn)) {
      void watchColumns(item);
    }
  }
  function retirePreview(item, failure) {
    columnWatches.delete(item);
    update(item, { ...clearedColumns, phase: 'failed', preview: null, resume: null, replacement: undefined,
      mapping: {}, dirty: false, referenceReview: undefined,
      error: sourceIssueMessage(failure?.code) });
  }
  function retireEvidence(item, failure, revision) {
    if (item.phase === 'ready') return retirePreview(item, failure);
    // A read failure cannot settle a write. Preserve the eventual receipt
    // without reopening any offer or source access on this revision.
    columnWatches.delete(item);
    item.retiredRevision = revision;
    if (item.job) item.job = { ...item.job, source_available: false };
    update(item, { ...clearedColumns, columnError: sourceIssueMessage(failure.code) });
  }
  // A position can be offered again, even within one preview revision.
  // Reuse values and confirmations only across an uninterrupted offer.
  function refreshOffers(item, watch, decisions) {
    const prior = watch.offers, offers = new Map(), values = {};
    let changed = false;
    for (const row of decisions) {
      if (row.status !== 'suggested') continue;
      const key = JSON.stringify(row), old = prior?.get(row.position);
      if (old?.key === key) {
        offers.set(row.position, old);
        if (item.columnValues?.[row.position]) values[row.position] = item.columnValues[row.position];
      } else {
        offers.set(row.position, { key, position: row.position, attempts: 0 });
        changed = true;
      }
    }
    watch.offers = offers;
    if (changed) watch.wake?.();
    return {
      checkedColumns: item.checkedColumns?.filter(id => offers.has(id) && offers.get(id) === prior?.get(id)),
      columnValues: Object.keys(values).length ? values : undefined,
    };
  }
  // Every unread suggestion gets a turn before an unavailable table gets
  // another attempt. A failure in one batch cannot starve the following ones.
  async function readColumnValues(item, watch, valid) {
    if (!options.client.columnValues || watch.readingValues || !watch.offers) return;
    watch.readingValues = true;
    const unread = () => [...watch.offers.values()].filter(offer =>
      offer.attempts < 10 && !item.columnValues?.[offer.position]);
    try {
      while (valid() && !item.columnHistory) {
        const round = unread();
        if (!round.length) return;
        let progressed = false;
        for (let i = 0; i < round.length; i += 16) {
          const batch = round.slice(i, i + 16).filter(offer => watch.offers.get(offer.position) === offer);
          if (!batch.length) continue;
          const revision = revisionFor(item), asked = new Map(batch.map(offer => [offer.position, offer]));
          for (const offer of batch) offer.attempts++;
          let columns = [];
          try {
            const response = await options.client.columnValues(item.importId, revision, [...asked.keys()], lifetime.signal);
            if (response.revision === revision) columns = response.columns;
          } catch (failure) {
            if (!valid() || item.columnHistory || failure?.name === 'AbortError') return;
            if (obsolete(failure)) return retireEvidence(item, failure, revision);
          }
          if (!valid() || item.columnHistory) return;
          const current = columns.filter(row => asked.has(row.position) &&
            watch.offers.get(row.position) === asked.get(row.position));
          if (current.length) {
            progressed = true;
            update(item, { columnValues: { ...item.columnValues,
              ...Object.fromEntries(current.map(row => [row.position, row.values])) } });
          }
          if (!valid()) return;
        }
        const remaining = unread();
        if (!remaining.length) return;
        const tries = remaining.reduce((min, offer) => Math.min(min, offer.attempts), 10);
        if (tries && !progressed) {
          const backoff = Math.min(60_000, (options.valueRetryMs ?? 2_000) * 2 ** (tries - 1));
          const delay = new AbortController();
          const wake = () => delay.abort();
          watch.wake = wake;
          lifetime.signal.addEventListener('abort', wake, { once: true });
          try { await pause(delay.signal, backoff); }
          finally { lifetime.signal.removeEventListener('abort', wake); delete watch.wake; }
        }
      }
    } finally { watch.readingValues = false; }
  }
  async function watchColumns(item, retry) {
    const revision = revisionFor(item), importId = item.importId;
    if (!options.client.columnDecisions || !revision || options.surface === 'legacy') return;
    const watch = {};
    columnWatches.set(item, watch);
    const valid = () => alive() && items.includes(item) && columnWatches.get(item) === watch &&
      item.importId === importId && revisionFor(item) === revision && !item.dirty && !item.job?.withdrawn && item.phase !== 'failed';
    watch.valid = valid;
    const deadline = performance.now() + (options.columnWaitMs ?? COLUMN_WAIT_MS);
    if (retry) {
      update(item, { columnError: '', columnsPending: (item.columnsPending ?? 0) + 1,
        columnQuestions: item.columnQuestions.map(cell => cell === retry ? { ...cell, state: 'deciding' } : cell) });
    } else update(item, { columnsPending: item.preview?.column_questions ?? 0 });
    let readingProgress = false;
    try {
      if (retry) {
        const { member_path, header_row, field } = retry;
        await options.client.askColumn(importId, { revision, member_path, header_row, field }, lifetime.signal);
      }
      while (valid()) {
        await pause(lifetime.signal);
        if (!valid()) return;
        readingProgress = true;
        const response = await options.client.columnDecisions(importId, revision, lifetime.signal);
        readingProgress = false;
        if (!valid()) return;
        if (response.source_issue && response.revision === revision) {
          throw Object.assign(new Error(sourceIssueMessage(response.source_issue)), { code: response.source_issue });
        }
        // Frozen choices retain the revision they originally came from. Only new
        // suggestions must have been issued for this precise revision.
        const decisions = response.decisions.filter(row => row.status === 'suggested' || row.status === 'frozen');
        if (response.revision !== revision || decisions.some(row => row.status === 'suggested' && row.scope.preview_revision !== revision)) {
          throw new Error('映射建议与当前预览不一致，请重新打开导入记录。');
        }
        const questions = response.questions ?? [];
        if (response.read_only) {
          if (item.phase === 'ready') return retirePreview(item, { code: 'ready_evidence_unavailable' });
          watch.offers?.clear();
          watch.wake?.();
          update(item, { ...clearedColumns, columnHistory: true, columnQuestions: questions, columnDecisions: decisions });
          return;
        }
        const suggested = decisions.some(row => row.status === 'suggested');
        const expired = performance.now() >= deadline;
        // The background plan is published after the upload responds. An empty
        // first read is not evidence that every planned question has finished.
        const planned = new Set(questions.map(cell => cell.position));
        for (const row of decisions) if (row.status === 'suggested') planned.add(row.position);
        const unplanned = !response.planned && response.questions ? Math.max(0, (item.preview?.column_questions ?? 0) - planned.size) : 0;
        // The submission deadline releases only the original rule result.
        // Keep this single read-only observer across commit, but never poll a missing plan forever.
        // With nothing asked, the frozen receipts are all this read is for.
        const asked = retry || !item.preview || item.preview.column_questions || item.preview.column_review_positions;
        const waitingForPlan = !!asked && response.planned === false && performance.now() < deadline + COLUMN_WAIT_MS;
        const pending = unplanned + (questions.length
          ? questions.filter(cell => cell.state === 'deciding').length : response.pending ?? 0);
        if (suggested && !retry && !stopped && !item.batch && !item.directory && !item.replacement &&
            !item.checkedColumns?.length && !watch.revoked &&
            decisions.every(row => assessedColumn(row) || ruledColumn(row))) {
          // Every answer so far can stand without the user. The rule result goes
          // in first as it always does; once all questions have ended, the whole
          // set is read in together, before the import or as one replacement.
          if (item.autoHeld && (!pending || expired)) { item.autoHeld = false; item.autoSubmit = true; }
          if (!pending && response.planned) {
            watch.assessed = decisions.filter(row => row.status === 'suggested').map(row => row.position);
          }
        } else if (suggested) item.autoHeld = false;
        else if (item.autoHeld && (!pending || expired)) { item.autoHeld = false; item.autoSubmit = true; }
        const currentOffers = refreshOffers(item, watch, decisions);
        const unpublished = !!asked && response.planned === false && !waitingForPlan;
        update(item, { ...currentOffers, columnQuestions: questions, columnDecisions: decisions,
          columnsPending: unpublished ? 0 : pending, columnError: unpublished ? '字段进度尚未返回，请稍后从导入记录查看。' : '' });
        void readColumnValues(item, watch, valid);
        if (item.autoSubmit || watch.assessed) void drain();
        if (unpublished || !pending && !waitingForPlan) return;
      }
    } catch (failure) {
      if (!valid()) return;
      if (obsolete(failure)) return retireEvidence(item, failure, revision);
      // After the deadline another upload can still own the queue. A
      // transient GET failure must not revoke the already queued rule commit.
      const transient = readingProgress && failure.name !== 'AbortError' &&
        (failure.status == null || failure.status >= 500 || [408, 429].includes(failure.status));
      update(item, { ...clearedColumns, autoSubmit: transient && item.autoSubmit,
        columnError: failure.message || '映射建议暂时无法读取，请重新打开导入记录。' });
    }
  }
  function stop(message = STOPPED_MESSAGE) {
    intake++;
    stopped = true;
    for (const item of items) {
      if (item.phase === 'queued') { item.files = []; item.phase = 'skipped'; item.error = message; }
      if (item.phase === 'uploading') item.autoCancelled = true;
      item.autoHeld = item.autoSubmit = false;
      // Files chosen later authorize only themselves, not an answer to one read before the stop.
      const watch = columnWatches.get(item);
      if (watch) { watch.assessed = undefined; watch.revoked = true; }
    }
    publish();
  }
  async function pause(signal, milliseconds = 300) {
    if (signal.aborted) return;
    await new Promise(resolve => {
      const finish = () => { clearTimeout(timer); signal.removeEventListener('abort', finish); resolve(); };
      const timer = setTimeout(finish, milliseconds);
      signal.addEventListener('abort', finish, { once: true });
    });
  }
  // While a first preview runs, its progress channel reports the rows read.
  function watchPreview(item, token, previewId) {
    const controller = new AbortController(), stop = () => controller.abort();
    lifetime.signal.addEventListener('abort', stop, { once: true });
    void (async () => {
      while (!controller.signal.aborted && current(item, token)) {
        await pause(controller.signal);
        if (controller.signal.aborted) break;
        try {
          const job = await options.client.job(previewId, controller.signal);
          if (!controller.signal.aborted && current(item, token) && job.stage === 'previewing'
            && job.import_id === previewId && job.case_id === options.target.caseId) {
            // Before any row is read the server may say why the preview waits (a startup redo);
            // once every row is read it says the preview is summarizing.
            const note = (!job.done || job.message === '正在汇总') && job.message && job.message !== '正在识别文件…' ? job.message : undefined;
            const percent = typeof job.percent === 'number' ? Math.max(job.percent, item.previewPercent ?? 0) : item.previewPercent;
            if (job.done > (item.rowsRead ?? 0) || note !== item.previewNote || percent !== item.previewPercent) {
              item.rowsRead = Math.max(job.done, item.rowsRead ?? 0) || undefined; item.previewNote = note;
              item.previewPercent = percent; publish();
            }
          }
        } catch { /* Not reading yet, or already finished: the preview itself reports. */ }
      }
    })();
    return () => { stop(); lifetime.signal.removeEventListener('abort', stop); };
  }
  async function readCommittedColumns(item, token) {
    const job = item.job, receipt = job?.result;
    if (!item.resume || item.preview || job?.withdrawn || job?.source_available === false ||
        !receipt?.table_summary || !options.client.columnDecisions || item.resume.surface !== 'v1') return;
    // Progress can be reopened before the commit exposes its frozen revision.
    // Only bind a final history entry for this exact source and batch.
    if (item.resume.stage !== 'done') {
      try {
        const history = await options.client.imports(lifetime.signal, item.importId);
        if (!current(item, token) || item.job !== job) return;
        const saved = history.items.find(row => row.import_id === item.importId);
        if (history.case_id !== options.target.caseId || saved?.case_id !== history.case_id ||
            saved.surface !== 'v1' || saved.stage !== 'done' || saved.source_available !== true ||
            (revisionFor(item) && revisionFor(item) !== saved.request?.ready_revision) ||
            receipt.source_id !== item.importId || saved.result?.source_id !== receipt.source_id ||
            !receipt.batch_id || saved.result.batch_id !== receipt.batch_id) {
          throw new Error('导入回执已变化，请重新打开导入记录。');
        }
        update(item, { resume: saved });
      } catch (error) {
        if (current(item, token)) update(item, { columnError: error.message || '请重新打开导入记录核对字段。' });
        return;
      }
    }
    void watchColumns(item);
  }
  async function poll(item, token, queryingOnly, signal) {
    update(item, { phase: 'polling', error: '', loadingMembers: false, queryingOnly });
    try {
      while (current(item, token)) {
        const job = await options.client.job(item.importId, signal);
        if (!current(item, token)) return;
        if (job.case_id !== options.target.caseId || job.import_id !== item.importId) throw new Error('导入进度与当前案件不一致。');
        // File presence on a task receipt cannot overrule a verified conflict
        // received while the same revision was committing.
        const retired = item.retiredRevision && item.retiredRevision === revisionFor(item);
        item.job = retired ? { ...job, source_available: false } : job;
        item.error = ''; item.queryingOnly = false;
        if (job.stage === 'done') {
          if (!job.result || job.result.ok == null) throw new Error('导入完成回执不完整，请重新查询原任务。');
          if (!item.notified) dataVersion++;
          if (job.withdrawn || job.source_available === false || job.result.source_id && job.result.source_id !== item.importId) {
            columnWatches.delete(item);
            if (!retired) Object.assign(item, clearedColumns);
          }
          update(item, { phase: 'done' }); task(item);
          // Values left out while the import ran can be read now.
          const watch = columnWatches.get(item);
          if (watch?.valid) {
            for (const offer of watch.offers?.values() ?? []) offer.attempts = 0;
            watch.wake?.();
            void readColumnValues(item, watch, watch.valid);
          }
          void readCommittedColumns(item, token);
          if (!item.notified) {
            item.notified = true;
            try { await options.onImported?.(); }
            catch { if (current(item, token)) update(item, { error: '导入已完成，列表刷新失败。请重新查询当前案件。' }); }
          }
          return;
        }
        if (job.stage === 'error') { update(item, { phase: 'failed', error: job.error || '导入失败，未完成写入。' }); task(item); return; }
        publish(); task(item); await pause(signal);
      }
    } catch (failure) {
      if (!current(item, token)) return;
      if (failure?.code === 'import_job_not_found' && item.retiredRevision) return retirePreview(item, failure);
      if (failure?.code === 'import_job_not_found') update(item, { phase: 'ready', queryingOnly: false, job: null, error: '服务端确认该导入任务尚未开始，请核对预览后重新开始导入。' });
      else { update(item, { phase: 'unknown', queryingOnly: false, error: `进度暂无法确认：${failure.message}。请重新查询进度，确认前不会再次提交。` }); task(item); }
    }
  }
  // The host reloads the case screen after every finished import and refuses writes meanwhile (case_not_editable).
  // A write refused there was never sent. It is no result to confirm: it is made again, every moment, until the
  // screen is back, and the files after it wait their turn. Only a stop, or this file being replaced, ends the wait.
  async function whenEditable(item, token, write) {
    // While it waits the item is marked unsent: a stop then holds it back whatever step it had reached.
    const halted = failure => item.stoppedByUser ? Object.assign(failure, { unsentStop: true }) : failure;
    try {
      for (;;) {
        try { item.unsent = false; return await write(); }
        catch (failure) {
          if (failure?.code !== 'case_not_editable') throw failure;
          if (!current(item, token) || item.stoppedByUser) throw halted(failure);
          item.unsent = true;
          await new Promise(resolve => setTimeout(resolve, options.editableWaitMs ?? options.intakeWaitMs ?? 1000));
          if (!current(item, token) || item.stoppedByUser) throw halted(failure);
        }
      }
    } finally { item.unsent = false; }
  }
  // Nothing is committed from a preview the list does not point at: after a stop it would be owed again.
  async function bound(item, token) {
    const binding = item.binding;
    if (!item.entry || !binding || binding.done) return true;
    try {
      await whenEditable(item, token, () => selections().bind(item.entry.entry_id, { import_ids: binding.ids, automatic: binding.automatic }, lifetime.signal));
      binding.done = true; return true;
    } catch { return false; }
  }
  async function runCommit(item, token, pollSignal) {
    if (!current(item, token)) return;
    if (item.entry && item.binding && !item.binding.done) {
      // Locked from here: the wait for the list may be long, and the mapping must not change under it.
      update(item, { phase: 'committing', error: '', job: null });
      if (!await bound(item, token)) { if (current(item, token)) update(item, { phase: 'ready', error: item.stoppedByUser ? '' : UNLISTED_MESSAGE }); return; }
      if (!current(item, token)) return;
    }
    const value = item.preview;
    const fixedPdf = hasFixedPdfLayout(value);
    item.refusal = undefined;
    update(item, { phase: 'committing', error: '', job: null });
    try {
      const result = await whenEditable(item, token, () => options.client.commit(item.importId, { mode: value.feedback ? value.mode : item.mode,
        mapping: value.feedback || fixedPdf ? value.mapping : item.mapping, mark_accounts: fixedPdf ? [] : item.marked,
        self_accounts: value.feedback || fixedPdf ? [] : item.selfAccounts,
        ...(readyRevision(value) ? { ready_revision: readyRevision(value) } : {}),
        ...(item.materialGroupId ? { material_group_id: item.materialGroupId } : {}) }, lifetime.signal));
      if (!current(item, token)) return;
      if (result.case_id !== options.target.caseId || result.import_id !== item.importId) throw new Error('导入确认与当前案件不一致。');
      // Reported as a task only once it was sent: a commit held back by a stop is no task to follow.
      task(item);
      await poll(item, token, false, pollSignal);
    } catch (failure) {
      if (!current(item, token)) return;
      // Stopped before it was sent: still a preview to confirm, with nothing to look up.
      if (failure?.unsentStop) { update(item, { phase: 'ready', error: '' }); return; }
      // Refused before anything was written: still a preview to confirm, once there is space.
      if (noSpace(failure)) { item.refusal = failure.message; update(item, { phase: 'ready', error: failure.message }); return; }
      if (obsolete(failure)) retirePreview(item, failure);
      else update(item, { phase: 'unknown', error: failure.message });
      task(item);
    }
  }
  async function followImport(item, token, submitting = false) {
    const controller = new AbortController();
    const cancelRead = () => controller.abort();
    lifetime.signal.addEventListener('abort', cancelRead, { once: true });
    const queryingOnly = item.phase === 'unknown' || item.queryingOnly === true;
    let settledToken;
    const hint = new Promise(resolve => {
      receiptChecks.set(item, () => {
        if (settledToken !== undefined) return;
        settledToken = ++item.request;
        resolve();
        cancelRead();
      });
    });
    try {
      const pending = submitting ? runCommit(item, token, controller.signal) : poll(item, token, queryingOnly, controller.signal);
      // The hint transfers the read before either request can publish a stale receipt.
      await Promise.race([pending, hint]);
      if (settledToken !== undefined && current(item, settledToken)) {
        await poll(item, settledToken, queryingOnly, lifetime.signal);
      }
      // A submission the user stopped before it was sent is back to a preview: theirs is the only stop.
      if (submitting && alive() && item.phase !== 'done' && !(item.phase === 'ready' && item.stoppedByUser)) stop(item.refusal ?? unconfirmed);
    } finally {
      lifetime.signal.removeEventListener('abort', cancelRead);
      receiptChecks.delete(item);
    }
  }
  // The positions waiting to be read in, each set once.
  function assessedReady(item) {
    const watch = columnWatches.get(item);
    if (!watch?.assessed || item.autoHeld || item.autoSubmit || item.dirty || item.checkedColumns?.length) return;
    if (item.phase === 'ready' ? item.preview?.automatic !== true && !item.resume
      : item.phase === 'done' && item.job?.result?.batch_id && item.job.result.source_id === item.importId
        && !item.job.withdrawn && item.job.source_available === true && !item.loadingMembers && options.client.previewLateColumns) return watch;
  }
  // Whatever kept the selected line from opening its waiting preview is over once the queue rests.
  async function drain() { await drainQueue(); await openSelected(); }
  async function drainQueue() {
    const awaitingSubmit = item => item.phase === 'ready' && !item.dirty && item.autoSubmit;
    if (!alive() || running || withdrawing || stopped || items.some(item => active(item) || item.phase === 'unknown')
      || !items.some(item => item.phase === 'queued' || awaitingSubmit(item) || assessedReady(item))) return;
    running = true;
    try {
      while (alive() && !stopped) {
        if (items.some(item => active(item) || item.phase === 'unknown')) break;
        const item = items.find(row => row.phase === 'queued') ?? items.find(awaitingSubmit) ?? items.find(assessedReady);
        if (!item) break;
        const assessed = !item.autoSubmit && item.phase !== 'queued' && assessedReady(item);
        if (assessed) {
          const choices = assessed.assessed.map(receipt_id => ({ receipt_id, confirmed_by_user: false }));
          assessed.assessed = undefined;
          if (item.phase === 'ready') await refreshPreview(item, choices);
          else if (await replaceSource(item, { column_decisions: choices }, true) === 'same_reading') {
            await followImport(item, ++item.request, true);
          }
          continue;
        }
        if (item.autoSubmit) {
          item.autoSubmit = false;
          await followImport(item, ++item.request, true);
          continue;
        }
        const token = ++item.request, selected = item.files, prepared = item.prepared; item.files = []; item.prepared = undefined;
        update(item, { phase: 'uploading', rowsRead: undefined, previewNote: undefined, previewPercent: undefined });
        const previewId = !prepared && options.client.reportsPreviewProgress ? crypto.randomUUID().replaceAll('-', '') : undefined;
        const unwatch = previewId ? watchPreview(item, token, previewId) : () => {};
        try {
          let value;
          try {
            const progress = previewId ? [previewId] : [];
            const kept = !prepared && item.entry && (item.kept || await item.copy);
            if (!current(item, token)) return;
            if (kept) {
              try { value = await previewKept(item, token, previewId); item.binding = { done: true }; }
              catch (failure) {
                if (!current(item, token)) return;
                // Without a file of its own in this window, or stopped by the user, it is not read another way.
                if (!selected.length || item.stoppedByUser) { awaitChoice(item, item.stoppedByUser ? '已停止；请重新选择这个文件。' : failure?.status === 400 || failure?.code?.startsWith('disk_') || failure?.code === 'database_stopped' ? failure.message : OWED_MESSAGE, failure?.code?.startsWith('disk_')); continue; }
                if (!['import_intake_not_staged', 'import_intake_held'].includes(failure?.code)) throw failure;
              }
            }
            value ??= prepared ?? await whenEditable(item, token, () => item.directory ? options.client.previewDirectory(selected, lifetime.signal, ...progress)
              : options.client.preview(selected[0], lifetime.signal, ...progress));
          } finally { unwatch(); }
          if (!current(item, token)) return;
          accept(item, value);
          if (item.entry && !prepared && item.binding?.done) {
            // Previewed from its kept copy: the service bound it there.
            for (const row of items) if (row.entry === item.entry) row.binding = item.binding;
          } else if (item.entry && !prepared) {
            // Every batch made from this file answers for the same line of the list.
            const binding = { ids: [value.import_id, ...(value.next_batches ?? []).map(batch => batch.import_id)], automatic: value.automatic === true, done: false };
            for (const row of items) if (row === item || row.entry === item.entry) row.binding = binding;
            if (!await bound(item, token)) { if (current(item, token)) update(item, { error: item.stoppedByUser ? '' : UNLISTED_MESSAGE }); continue; }
            if (!current(item, token)) return;
          }
          // Only a fresh upload can authorize automatic submission. Repreview,
          // recovery and resuming a stopped queue never replay this decision.
          // A stop that came while its listing was still on the way holds it too: what was not committed waits for the user.
          if (value.automatic === true && !value.layout_model_trial && !item.autoCancelled && !item.stoppedByUser) {
            if (item.columnsPending > 0) update(item, { autoHeld: true });
            else await followImport(item, token, true);
          }
        } catch (failure) {
          if (!current(item, token)) return;
          if (failure?.unsentStop) {
            // Stopped before its file was sent: it is chosen again, like any file the stop left unread.
            if (item.entry) awaitChoice(item, '已停止；请重新选择这个文件。');
            else update(item, { phase: 'skipped', error: STOPPED_MESSAGE });
            continue;
          }
          const fileFailure = failure?.status === 400 && failure?.failureKind === 'file';
          update(item, { phase: fileFailure || noSpace(failure) ? 'failed' : 'unknown', error: failure.message });
          // Read and refused as no statement: it stays listed to be chosen again, but is not an import left unfinished.
          if (fileFailure && item.entry && !item.importId) void selections()?.forget?.([item.entry.entry_id], false, true).catch(() => {});
          if (!fileFailure) stop(noSpace(failure) ? failure.message : unconfirmed);
        }
      }
    } finally { if (alive()) { running = false; publish(); } }
  }
  // A selection is listed with the service before its first file is read, so a stop cannot lose the files
  // that were still waiting. What an earlier selection still owes comes back as lines to choose again.
  const selections = () => (options.surface || 'v1') === 'v1' ? options.client.selections : undefined;
  const listedFiles = files => files.map(file => ({ relative_name: file.webkitRelativePath || file.name, size_bytes: file.size,
    ...(Number.isFinite(file.lastModified) && file.lastModified >= 0 ? { modified_ms: Math.trunc(file.lastModified) } : {}) }));
  const byName = files => [...files].sort((left, right) => left.relative_name < right.relative_name ? -1 : left.relative_name > right.relative_name ? 1 : 0);
  const sameFiles = (entry, files, exact = false) => { const kept = byName(entry.files), chosen = byName(files);
    return kept.length === chosen.length && kept.every((file, index) => file.relative_name === chosen[index].relative_name
      && file.size_bytes === chosen[index].size_bytes && (!exact || file.modified_ms === chosen[index].modified_ms)); };
  // A line whose file can be chosen again in place of it: one an earlier stop left owed, or one this window
  // listed and never got as far as a preview.
  const awaitsFile = row => row.reopened ? ['ready', 'previewing', 'failed'].includes(row.phase) : row.entry && !row.importId && !row.prepared && !row.batch && (row.owed ? row.entry.state === 'missing' : ['failed', 'skipped'].includes(row.phase));
  let owedLoaded = Promise.resolve();
  // One window is at the selections of a case at a time: it holds this from its first selection, or from going
  // on, until it closes. A second window opened on the same case only lists what is unfinished. Where the
  // browser has no such lock, only what a process that ended left behind is gone on with.
  let turn;
  function goingOn() {
    const locks = options.locks ?? globalThis.navigator?.locks;
    if (!locks?.request) return Promise.resolve(null);
    return turn ??= new Promise(resolve => {
      locks.request(`funds-import-go-on:${options.target.caseId}`, { ifAvailable: true }, lock => {
        resolve(!!lock);
        if (lifetime.signal.aborted) return undefined;
        return lock && new Promise(release => lifetime.signal.addEventListener('abort', release, { once: true }));
      }).catch(() => resolve(false));
    });
  }
  function loadOwed() {
    const client = selections();
    if (!client) return owedLoaded;
    return owedLoaded = (async () => {
      try {
        const owed = await client.pending(lifetime.signal);
        if (!alive() || owed.case_id !== options.target.caseId) return;
        // An entry whose bytes were kept goes on by itself, in its place, when a process that ended left it. Behind
        // one that must be chosen again every later file of the case waits to be chosen too: what a later file
        // books depends on the earlier ones.
        const unfinished = owed.items.filter(entry => ['missing', 'partial'].includes(entry.state) && !items.some(item => item.entry?.entry_id === entry.entry_id));
        const mine = !!client.preview && !!client.forget && unfinished.some(entry => entry.staged) ? await goingOn() : false;
        if (!alive()) return;
        let held = false;
        const lines = unfinished.map(entry => {
          const goesOn = (mine ?? entry.interrupted) && entry.state === 'missing' && entry.staged && !held;
          if (!goesOn && !(entry.state === 'missing' && entry.import_ids.length)) held = true;
          return Object.assign(makeItem(entry.name), goesOn ? { kept: true }
            : entry.state === 'missing' && !entry.unreadable && entry.import_ids.length === 1 && options.client.imports ? { reopened: true, phase: 'ready' } : { phase: 'failed', owed: true,
            error: entry.state === 'partial' ? PARTIAL_MESSAGE : entry.unreadable ? UNREADABLE_MESSAGE : OWED_MESSAGE }, { entry, directory: entry.directory,
            materialGroupId: entry.group_id, sizeBytes: entry.files.reduce((total, file) => total + file.size_bytes, 0) });
        });
        if (!lines.length) return;
        items = [...lines, ...items];
        if (selectedId === null) selectedId = lines[0].id;
        publish();
      } catch (failure) { if (alive()) { error = failure.message; publish(); } }
    })();
  }
  // What an import record says about a preview that was not submitted.
  function restored(source) {
    const saved = source.request || source;
    return { resume: source, importId: source.import_id, mode: saved.mode, mapping: saved.mapping, marked: saved.mark_accounts ?? [],
      selfAccounts: saved.self_accounts ?? [], selfAccountsText: (saved.self_accounts ?? []).join(','), selectionInitialized: saved.mark_accounts != null,
      referencePolicy: saved.reference_policy === 'transaction-reference-v1', phase: 'ready' };
  }
  function owe(item, message) {
    columnWatches.delete(item);
    update(item, { ...clearedColumns, phase: 'failed', owed: true, reopened: false, importId: null, preview: null, resume: null, mapping: {}, dirty: false, error: message });
  }
  // A file read before, whose preview was never submitted, opens on it again when its line is selected: read from the
  // retained original, as from the import records. Nothing is submitted by it. One line at a time, and never beside
  // another read. A window that is at the files of this case keeps them: none is taken over from it.
  async function openSelected(asked = false) {
    const item = items.find(row => row.id === selectedId);
    if (!item?.reopened || item.preview || item.resume || !(item.phase === 'ready' && !item.error || asked && ['ready', 'failed'].includes(item.phase))
      || !alive() || running || withdrawing || stopped && !asked || items.some(active)) return;
    const token = ++item.request, importId = item.entry.import_ids[0];
    item.stoppedByUser = false;
    update(item, { phase: 'previewing', error: '' });
    try {
      const free = await goingOn() !== false;
      if (!current(item, token)) return;
      if (!free) { turn = undefined; update(item, { phase: 'ready', error: ELSEWHERE_MESSAGE }); return; }
      const history = await options.client.imports(lifetime.signal, importId);
      if (!current(item, token)) return;
      const row = history.items.find(value => value.import_id === importId);
      if (history.case_id !== options.target.caseId || row && row.case_id !== history.case_id) throw new Error('导入记录与当前案件工作区不一致。');
      if (row && row.stage !== 'ready') { update(item, { phase: 'failed', reopened: false, entry: undefined, error: CHANGED_MESSAGE }); return; }
      if (!row?.source_available || row.surface !== 'v1' || row.replaces_source_id) { owe(item, EXPIRED_MESSAGE); return; }
      Object.assign(item, restored(row));
      await refreshPreview(item, undefined, true);
    } catch (failure) {
      if (current(item, token)) update(item, { phase: 'failed', error: failure.message });
    } finally { await drain(); }
  }
  async function listSelection(accepted, materialGroupId) {
    const client = selections();
    await owedLoaded;
    if (client.store) await goingOn();
    // A file chosen again takes the place, batch and order its first selection gave it.
    const again = [], fresh = [], taken = new Set();
    for (const item of accepted) {
      const files = listedFiles(item.files);
      const fits = exact => items.find(row => awaitsFile(row) && !taken.has(row) && row.directory === item.directory && sameFiles(row.entry, files, exact));
      const line = fits(true) ?? fits(false);
      if (line) { taken.add(line); again.push({ item, line }); } else fresh.push(item);
    }
    // A file chosen again is the file as it is now: whatever copy was kept of its line is given up before any of
    // the new bytes are sent, so that after another stop nothing older is gone on with.
    if (client.forget && again.length) {
      const ids = again.map(({ line }) => line.entry.entry_id);
      for (let start = 0; start < ids.length; start += 1000) await client.forget(ids.slice(start, start + 1000), false);
    }
    const listed = [];
    for (let start = 0; start < fresh.length; start += 1000) {
      const part = fresh.slice(start, start + 1000);
      let kept, entries;
      try {
        kept = await client.record({ group_id: materialGroupId, entries: part.map((item, index) => ({ position: start + index,
          name: item.filename, directory: item.directory, files: listedFiles(item.files) })) }, lifetime.signal);
        entries = part.map((_, index) => kept.items.find(entry => entry.position === start + index));
        if (kept.case_id !== options.target.caseId || entries.some(entry => !entry)) throw new Error('导入清单未能保存，请重新选择文件。');
      } catch (failure) {
        // What the service did keep (an earlier part, or this one with its answer lost) comes back as lines, so that
        // choosing the files again stands for them rather than beside them.
        await loadOwed();
        throw failure;
      }
      listed.push(...entries);
    }
    // Only now, with the new files listed, do the lines being replaced give up their place.
    fresh.forEach((item, index) => { item.entry = listed[index]; });
    again.sort((left, right) => items.indexOf(left.line) - items.indexOf(right.line));
    for (const { item, line } of again) {
      Object.assign(item, { entry: line.entry, materialGroupId: line.entry.group_id });
      if (line.owed || line.reopened) items.splice(items.indexOf(line), 1); else line.entry = undefined;
    }
    return [...again.map(({ item }) => item), ...fresh];
  }
  // The bytes follow the list, one file after another and without holding up the first import: an entry whose copy
  // is kept can go on by itself after a stop. Where a copy cannot be kept the file is read directly, as before.
  function keepCopies(chosen) {
    const client = selections();
    if (!client?.store || !client.preview || !client.forget) return;
    let previous = Promise.resolve();
    for (const item of chosen) {
      const files = item.files, entry = item.entry;
      item.copy = previous = previous.then(async () => {
        if (!alive() || !items.includes(item)) return false;
        try {
          for (const file of files) {
            const ordinal = entry.files.findIndex(listed => listed.relative_name === (file.webkitRelativePath || file.name));
            if (ordinal < 0) return false;
            if (item.phase === 'skipped' || item.stoppedByUser) return false;
            await client.store(entry.entry_id, ordinal, file, lifetime.signal);
          }
          if (item.phase === 'skipped' || item.stoppedByUser) return false;
          return true;
        } catch { return false; }
      });
    }
  }
  // Files the user stopped are not gone on with by themselves after a restart: their copies are given up, and
  // the lines stay to be chosen again.
  function forgetStopped() {
    const client = selections();
    if (!client?.forget) return;
    const ids = [...new Set(items.filter(item => item.entry && (item.phase === 'skipped' || item.stoppedByUser)).map(item => item.entry.entry_id))];
    for (let start = 0; start < ids.length; start += 1000) {
      const part = ids.slice(start, start + 1000);
      // Not answered, it is asked once more: what the user stopped must not go on by itself.
      void client.forget(part, true).catch(() => client.forget(part, true)).catch(() => {});
    }
  }
  // A file that cannot go on from its copy and has no file in this window waits to be chosen again, and so does
  // every kept file behind it: none is imported past it.
  function awaitChoice(item, message = OWED_MESSAGE, forAll = false) {
    for (const row of items.slice(items.indexOf(item))) {
      if (row !== item && !(row.kept && row.phase === 'queued')) continue;
      row.kept = false;
      Object.assign(row, { phase: 'failed', owed: true, error: row === item || forAll ? message : OWED_MESSAGE });
    }
    publish();
  }
  async function previewKept(item, token, previewId) {
    // The service takes the files of one case in the order they were chosen: while an earlier one is still being
    // committed (the redo after a stop included) this one waits its turn.
    for (;;) {
      try { return await selections().preview(item.entry.entry_id, lifetime.signal, ...(previewId ? [previewId] : [])); }
      catch (failure) {
        if (!['import_intake_wait', 'preview_busy', 'case_not_editable'].includes(failure?.code) || !current(item, token) || item.stoppedByUser) throw failure;
        await new Promise(resolve => setTimeout(resolve, options.intakeWaitMs ?? 1000));
        if (!current(item, token) || item.stoppedByUser) throw failure;
      }
    }
  }
  async function receive(read, directory, append) {
    if (!alive() || reading || withdrawing || (!append && (running || items.some(item => active(item) || item.phase === 'unknown' && item.importId)))) return;
    if (append && items.some(item => item.phase === 'unknown' && !item.importId)) {
      error = '请先从导入记录核对未确认的文件，再追加资料。'; publish(); return;
    }
    const token = ++intake;
    reading = true; error = ''; publish();
    try {
      const selection = read(lifetime.signal);
      const files = Array.isArray(selection) ? selection : await selection;
      if (!alive() || token !== intake || !files.length) return;
      if (directory && !options.client.previewDirectory) throw new Error('当前宿主不支持文件夹导入，请选择文件或压缩包。');
      const directoryPath = files[0].webkitRelativePath || files[0].name;
      const folder = directoryPath.includes('/') ? directoryPath.split('/')[0] : '所选文件夹';
      const parts = directory ? folderBatches(files) : null;
      if (directory && !parts) throw new Error(FOLDER_LIMIT_MESSAGE);
      const accepted = directory ? parts.map(group => makeItem(group.length === 1 && group[0].size > FOLDER_FILE_BYTES
        ? (group[0].webkitRelativePath || group[0].name) : folder, group, true))
        : files.map(file => makeItem(file.name, [file]));
      const materialGroupId = crypto.randomUUID().replaceAll('-', '');
      for (const item of accepted) item.materialGroupId = materialGroupId;
      // Without a list to keep (a host that leaves it out) the first file is read in this same turn, as before.
      const ordered = selections() ? await listSelection(accepted, materialGroupId) : accepted;
      if (!alive() || token !== intake) return;
      // Lines still owed stay in the list until their file is chosen again or they are removed.
      items = append ? [...items, ...ordered] : [...items.filter(item => item.owed || item.kept || awaitsFile(item) && item.reopened), ...ordered];
      if (!append || selectedId === null || !items.some(item => item.id === selectedId)) selectedId = ordered[0].id;
      keepCopies(ordered);
      // A fresh selection authorizes those files only. Previously skipped files stay skipped.
      stopped = false;
    } catch (failure) { if (alive() && token === intake) error = failure.message; }
    finally { if (alive()) { reading = false; publish(); } }
    await drain();
  }
  async function repreview(id, choices) {
    const item = items.find(row => row.id === id);
    if (!item || !alive() || running || withdrawing || items.some(active) || !['ready', 'failed'].includes(item.phase)
        || !item.preview && !item.resume?.source_available) return;
    await refreshPreview(item, choices);
    await drain();
  }
  async function refreshPreview(item, choices, opening = false) {
    const token = ++item.request;
    const revision = item.preview ? (item.phase === 'ready' ? readyRevision(item.preview) : undefined)
      : item.resume?.stage === 'ready' ? item.resume.request?.ready_revision : undefined;
    item.timed = true; item.processingMs = 0; item.clockStart = null;
    columnWatches.delete(item);
    update(item, { phase: 'previewing', error: '', job: null, dirty: true, rowsRead: undefined, previewNote: undefined,
      previewPercent: undefined, ...clearedColumns });
    const previewId = options.client.reportsPreviewProgress ? crypto.randomUUID().replaceAll('-', '') : undefined;
    const unwatch = previewId ? watchPreview(item, token, previewId) : () => {};
    try {
      const referenceChanged = item.preview?.reference_policy_available
        && item.referencePolicy !== (item.preview.reference_policy === 'transaction-reference-v1');
      const body = { mode: item.preview?.feedback ? item.preview.mode : item.mode,
        mapping: item.preview?.feedback ? item.preview.mapping : item.mapping,
        ...(revision ? { ready_revision: revision } : {}),
        ...(choices ? { column_decisions: choices } : {}),
        ...(item.directionValues ? { direction_values: item.directionValues } : {}),
        ...(item.partyColumns ? { party_columns: item.partyColumns } : {}),
        ...(item.memberMappings ? { member_mappings: item.memberMappings } : {}),
        ...(referenceChanged ? { reference_policy: item.referencePolicy ? 'transaction-reference-v1' : null } : {}) };
      let value;
      try {
        const read = () => options.client.repreview(item.importId, body, lifetime.signal, ...(previewId ? [previewId] : []));
        // On opening, the case screen itself may still be loading.
        value = await (opening ? whenEditable(item, token, read) : read());
      } finally { unwatch(); }
      if (current(item, token)) accept(item, value);
    } catch (failure) {
      if (!current(item, token)) return;
      if (opening && failure?.unsentStop) update(item, { phase: 'ready', resume: null, dirty: false });
      else if (opening && obsolete(failure)) owe(item, EXPIRED_MESSAGE);
      else if (obsolete(failure)) retirePreview(item, failure);
      else update(item, { phase: item.preview ? 'ready' : 'failed', error: failure.message });
    }
  }
  async function confirmColumns(id, receipts) {
    const item = items.find(row => row.id === id);
    if (!item || !alive() || running || withdrawing || items.some(active) || item.dirty || item.columnHistory || !receipts.length) return;
    const selected = receipts.map(position => item.columnDecisions?.find(row => row.position === position && row.status === 'suggested'));
    if (selected.some(row => !row) || new Set(receipts).size !== receipts.length) return;
    const choices = receipts.map(receipt_id => ({ receipt_id, confirmed_by_user: true }));
    if (item.phase === 'ready') return repreview(id, choices);
    return prepareReplacement(id, { column_decisions: choices });
  }
  async function prepareReplacement(id, intent) {
    const item = items.find(row => row.id === id);
    if (!item || !alive() || running || withdrawing || items.some(active) || item.dirty) return;
    const previous = item.job?.result;
    if (item.phase !== 'done' || item.loadingMembers || !previous?.batch_id || previous.source_id !== item.importId
      || item.job.withdrawn || item.job.source_available !== true
      || !options.client.previewLateColumns || !revisionFor(item) || items.some(row => row.phase === 'unknown')) return;
    running = true; publish();
    try { await replaceSource(item, intent); } finally { if (alive()) { running = false; publish(); } }
    await drain();
  }
  // Returns how the replacement preview reads the original, or false without one. `quiet`: nobody asked for it, so a refusal
  // leaves the finished import exactly as it is shown.
  async function replaceSource(item, intent, quiet = false) {
    const previous = item.job.result;
    // Only prepare the replacement. Its new ID goes through the very same
    // host-authorized commit as a fresh file. Keep the old receipt on refusal.
    const token = ++item.request;
    try {
      const result = await options.client.previewLateColumns(item.importId,
        { ready_revision: revisionFor(item), ...intent, preview_only: true }, lifetime.signal);
      if (!current(item, token)) return false;
      const value = result.preview;
      if (result.committed !== false || !result.import_id || result.import_id === item.importId ||
        value.import_id !== result.import_id || value.case_id !== options.target.caseId || !readyRevision(value)) {
        throw new Error('替换预览与当前导入记录不一致，请重新打开导入记录。');
      }
      Object.assign(item, { importId: result.import_id, resume: null, job: null, notified: false, mappingDrafts: {},
        replacement: { batchId: previous.batch_id, previousRows: previous.table_summary?.accepted,
          rowsChanged: result.changed.includes('rows_changed') } });
      accept(item, value);
      // The server compares today's reading before the choices with the imported one. Rows the
      // choices themselves complete are the point of the replacement, not a changed reading.
      return result.changed.length ? 'changed_reading' : 'same_reading';
    } catch (failure) {
      if (current(item, token)) {
        if (failure.code === 'column_apply_source_missing' || obsolete(failure)) {
          columnWatches.delete(item);
          update(item, { ...clearedColumns, job: { ...item.job, source_available: false }, error: failure.message });
        } else if (!quiet) update(item, { error: failure.message });
      }
      return false;
    }
  }
  async function reviewReference(id) {
    const item = items.find(row => row.id === id);
    const layout = item?.preview?.layout_review;
    const member = layout?.members.length === 1 ? layout.members[0] : undefined;
    if (!item || !alive() || running || withdrawing || items.some(active) || item.phase !== 'ready'
      || item.dirty || item.referencePolicy || !item.preview?.reference_policy_available
      || !member || member.header_rows.length !== 1 || !options.client.importReferenceTrial) return;
    const token = ++item.request;
    const request = { revision: layout.revision, member_path: member.member_path, header_row: member.header_rows[0] };
    update(item, { phase: 'previewing', error: '', referenceReview: undefined });
    try {
      const result = await options.client.importReferenceTrial(item.importId, request, lifetime.signal);
      if (!current(item, token)) return;
      const { facts, selection, records } = result.packet;
      if (facts.case_id !== options.target.caseId || facts.import_id !== item.importId
        || facts.revision !== request.revision || facts.member_path !== request.member_path || facts.header_row !== request.header_row) {
        throw new Error('编号核对范围已变化，请重新预览。');
      }
      const ready = result.prepared_preview;
      if (result.state === 'proposal' && ready?.reference_policy === 'transaction-reference-v1'
        && ready.layout_model_assisted && ready.automatic === false && selection?.choice === 'SEPARATE') {
        const positions = selection.refs.map(ref => records.find(record => record.id === ref)?.locator.column);
        if (positions.length !== 2 || !positions.every(column => Number.isInteger(column) && column > 0)
          || positions[0] === positions[1]) throw new Error('编号引文不完整，请回查原表。');
        accept(item, ready);
        update(item, { referenceReview: { positions, message: '' } });
      } else {
        const message = result.state === 'unavailable' ? '本机辅助暂不可用，可直接核对原表。' : '编号关系仍待核，请查原表。';
        update(item, { phase: 'ready', referenceReview: { message } });
      }
    } catch (failure) {
      if (current(item, token)) update(item, { phase: 'ready', referenceReview: { message: failure.message } });
    }
    await drain();
  }
  async function query(id) {
    const item = items.find(row => row.id === id);
    if (!item || !alive() || withdrawing || items.some(active) || receiptChecks.has(item) || !item.importId) return;
    await followImport(item, ++item.request);
    await drain();
  }
  async function start() {
    if (started || !alive()) return;
    started = true;
    const source = options.resume;
    if (!source) { await loadOwed(); await drain(); return; }
    if (source.case_id !== options.target.caseId || source.surface !== (options.surface || 'v1')) { error = '导入记录与当前案件工作区不一致。'; publish(); return; }
    const item = Object.assign(makeItem(source.filename), restored(source));
    items = [item]; selectedId = item.id; publish();
    if (source.stage === 'done') {
      if (!source.result || source.result.ok == null) { update(item, { phase: 'unknown', error: '历史导入回执不完整，请查询原任务。' }); return; }
      update(item, { phase: 'done', notified: true, loadingMembers: true, job: { ...source, source_available: false, done: source.result?.ok ?? 0, total: source.result?.total ?? 0, message: '完成', error: null } });
      const token = ++item.request;
      try {
        const job = await options.client.job(item.importId, lifetime.signal);
        if (!current(item, token)) return;
        if (job.case_id !== options.target.caseId || job.import_id !== item.importId || job.stage !== 'done'
          || job.result?.source_id !== source.result.source_id || job.result?.batch_id !== source.result.batch_id) {
          throw new Error('历史任务的成员处置尚无法确认。');
        }
        // Keep the original receipt; only the explicitly current member journal
        // is refreshed. A failed read cannot erase known durable completion.
        update(item, { loadingMembers: false, job: { ...item.job, member_results: job.member_results, withdrawn: job.withdrawn, source_available: job.source_available } });
        void readCommittedColumns(item, token);
      } catch {
        if (current(item, token)) update(item, { loadingMembers: false, error: '历史回执已保留，成员处置暂未读取，请稍后从导入记录重新打开。' });
      }
    } else if (source.stage === 'parsing' || source.stage === 'importing') await query(item.id);
    else if (source.source_available && (source.stage === 'ready' || source.recoverable)) {
      if (source.replaces_source_id) {
        const token = ++item.request, original = source.replaces_source_id;
        update(item, { phase: 'previewing' });
        try {
          const history = await options.client.imports(lifetime.signal, original);
          if (!current(item, token)) return;
          const previous = history.items.find(row => row.import_id === original && row.case_id === source.case_id);
          const metadata = await options.client.importSourceMetadata?.(original, lifetime.signal);
          if (!current(item, token)) return;
          if (history.case_id !== source.case_id || previous?.result?.source_id !== original || !previous.result.batch_id ||
            metadata && (metadata.case_id !== source.case_id || metadata.source_id !== original || metadata.withdrawn ||
              metadata.active_batch_id !== previous.result.batch_id)) {
            throw new Error('原批次已变化，请重新打开导入记录核对。');
          }
          const saved = previous.request;
          Object.assign(item, { phase: 'ready', replacement: { batchId: previous.result.batch_id,
            previousRows: previous.result.table_summary?.accepted }, marked: saved?.mark_accounts ?? [],
            selectionInitialized: saved?.mark_accounts != null, selfAccounts: saved?.self_accounts ?? [],
            selfAccountsText: (saved?.self_accounts ?? []).join(',') });
        } catch (failure) {
          if (current(item, token)) update(item, { phase: 'failed', resume: null, error: failure.message });
          return;
        }
      }
      await repreview(item.id);
    } else update(item, { phase: 'failed', error: '原始上传文件不可用于恢复，请重新上传。' });
  }
  function removeItem(item) {
    const index = items.indexOf(item);
    item.files = [];
    items.splice(index, 1);
    if (selectedId === item.id) selectedId = (items[index] ?? items[index - 1])?.id ?? null;
    publish();
  }
  async function withdraw(id, batchId) {
    if (!alive()) return false;
    if (withdrawing || reading || running || items.some(row => active(row) || row.phase === 'queued' || row.phase === 'unknown')) {
      throw new Error('请在导入结算后撤回。');
    }
    const item = items.find(row => row.id === id);
    const receipt = item?.phase === 'done' && item.job?.result;
    if (!receipt?.source_id || receipt.batch_id !== batchId || item.job.withdrawn || !options.client.withdrawImportSource) {
      throw new Error('该原件的导入状态已变化，请重新核对文件信息。');
    }
    withdrawing = true; publish();
    const token = ++item.request;
    try {
      const result = await options.client.withdrawImportSource(receipt.source_id, batchId, lifetime.signal);
      if (!current(item, token)) return false;
      if (result.case_id !== options.target.caseId || result.source_id !== receipt.source_id || result.batch_id !== batchId) {
        throw new Error('撤回回执与当前原件不一致，请重新核对文件信息。');
      }
      dataVersion++;
      removeItem(item);
      try {
        await options.onImported?.();
      } catch {
        if (alive()) error = '导入项已删除，案件数据暂未刷新。';
      }
      return alive();
    } finally { if (alive()) { withdrawing = false; publish(); void drain(); } }
  }
  function dispose() {
    lifetime.abort(); items = []; selectedId = null; reading = running = withdrawing = false; publish();
    options.signal.removeEventListener('abort', dispose);
  }
  options.signal.addEventListener('abort', dispose, { once: true });
  publish();
  return {
    snapshot: () => snapshot,
    subscribe: listener => { listeners.add(listener); return () => listeners.delete(listener); },
    // What was not committed when the user stopped waits for the user from then on, in this window and the next.
    stop: message => { for (const item of items) if (item.unsent || item.entry && ['queued', 'uploading', 'previewing', 'ready'].includes(item.phase)) item.stoppedByUser = true;
      message === undefined ? stop() : stop(message); forgetStopped(); },
    start, query, reviewReference, withdraw, dispose, confirmColumns,
    reviewMapping: id => prepareReplacement(id, { manual_review: true }),
    repreview: id => repreview(id),
    checkColumns(id, checked) {
      const item = items.find(row => row.id === id);
      if (!alive() || !item || item.dirty || item.columnHistory || !['ready', 'done'].includes(item.phase) || running || withdrawing) return;
      item.autoHeld = item.autoSubmit = false;
      update(item, { checkedColumns: checked });
    },
    async rejectColumn(id, receipt) {
      const item = items.find(row => row.id === id);
      const frozen = item?.columnDecisions?.find(row => row.position === receipt && row.status === 'frozen');
      if (item?.phase !== 'ready' || item.dirty || !canWithdrawColumn(frozen)) return;
      await repreview(id, [{ receipt_id: receipt, rejected_by_user: true }]);
    },
    async askColumn(id, position) {
      const item = items.find(row => row.id === id);
      const cell = item?.columnQuestions?.find(row => row.position === position);
      if (item?.phase !== 'ready' || item.dirty || !alive() || running || withdrawing || !options.client.askColumn ||
        cell?.state !== 'undecided' || cell.reason === 'question_limit') return;
      item.autoHeld = item.autoSubmit = false;
      await watchColumns(item, cell);
    },
    upload: (read, directory = false) => receive(read, directory, false),
    append: (read, directory = false) => receive(read, directory, true),
    remove(id) {
      const item = items.find(row => row.id === id);
      if (!alive() || withdrawing || !item || item.queryingOnly || !(['queued', 'ready', 'failed', 'skipped'].includes(item.phase) || item.phase === 'done' && item.job?.withdrawn)) return false;
      // Taken out by the user: no longer owed. A failed call leaves the line to come back, never the reverse.
      if (item.entry && item.phase !== 'done' && !items.some(row => row !== item && row.entry === item.entry && row.phase !== 'done')) void selections()?.remove(item.entry.entry_id, lifetime.signal).catch(() => {});
      removeItem(item); void openSelected();
      return true;
    },
    select(id) { if (alive() && items.some(item => item.id === id)) { selectedId = id; publish(); void openSelected(true); } },
    acceptAssisted(id, revision, value) {
      const item = items.find(row => row.id === id);
      if (!alive() || !item || item.phase !== 'ready' || item.dirty || item.preview?.layout_review?.revision !== revision
        || !(value.source_balance_binding || value.layout_model_assisted || value.layout_applied && value.layout_rule_evidence)
        || value.case_id !== options.target.caseId || value.import_id !== item.importId) return;
      accept(item, value);
    },
    replaced(id, job) {
      const item = items.find(row => row.id === id);
      if (!alive() || !item || item.phase !== 'done' || job.case_id !== options.target.caseId || job.stage !== 'done' || !job.result) return;
      Object.assign(item, { importId: job.import_id, job, resume: null });
      publish();
      options.onImported?.();
    },
    edit(id, change) {
      const item = items.find(row => row.id === id);
      if (!item || !alive() || active(item) || item.phase !== 'ready' || running && !item.autoSubmit) return;
      if (change.mode && change.mode !== item.mode) {
        item.mappingDrafts[item.mode] = item.mapping;
        if (item.mappingDrafts[change.mode]) change = { ...change, mapping: item.mappingDrafts[change.mode] };
      }
      // What a value means belongs to the column that is the direction now.
      if ((change.mapping ?? item.mapping).direction !== item.mapping.direction || change.mode) item.directionValues = undefined;
      // In an archive this holds for the one file whose columns changed.
      for (const file of change.memberMappings ?? []) {
        const before = packedMapping(item, file.member_path), other = row => row.member_path !== file.member_path;
        if (before && before.mapping.direction !== file.mapping?.direction) item.directionValues = item.directionValues?.filter(other);
        const named = new Set(Object.values(file.mapping ?? {}));
        item.partyColumns = item.partyColumns?.filter(row => other(row) || !named.has(before?.columns[row.column - 1]));
      }
      // A column the mapping names is no longer one to explain.
      if (change.mode) item.partyColumns = undefined;
      else if (change.mapping && item.partyColumns) {
        const named = new Set(Object.values(change.mapping));
        item.partyColumns = item.partyColumns.filter(row => !named.has(item.preview?.columns?.[row.column - 1]));
      }
      for (const key of ['mapping', 'mode', 'directionValues', 'partyColumns', 'memberMappings', 'marked', 'selfAccounts', 'selfAccountsText', 'referencePolicy']) if (Object.hasOwn(change, key)) item[key] = change[key];
      if (Object.hasOwn(change, 'selfAccountsText')) item.selfAccounts = change.selfAccountsText.split(/[,，;；\s]+/).filter(Boolean);
      else if (Object.hasOwn(change, 'selfAccounts')) item.selfAccountsText = change.selfAccounts.join(',');
      if (Object.keys(change).some(key => ['mapping', 'mode', 'directionValues', 'partyColumns', 'memberMappings', 'referencePolicy'].includes(key))) item.dirty = true;
      item.autoHeld = item.autoSubmit = false;
      if (item.dirty) {
        columnWatches.delete(item);
        Object.assign(item, clearedColumns, { referenceReview: undefined });
      }
      publish();
    },
    async commit(id) {
      const item = items.find(row => row.id === id);
      if (!item || !alive() || running || reading || withdrawing || item.phase !== 'ready' || item.dirty || item.checkedColumns?.length || !item.preview
        || !item.preview.feedback && !item.preview.table_summary && item.preview.stats.ok === 0
        || items.some(row => active(row) || row.phase === 'unknown')) return;
      // Asked for by the user now: an earlier stop no longer holds it back.
      item.autoHeld = item.autoSubmit = item.stoppedByUser = false;
      await followImport(item, ++item.request, true);
      await drain();
    },
    settled(importId) {
      const item = items.find(row => row.importId === importId);
      if (!item || !alive() || !['committing', 'polling', 'unknown'].includes(item.phase)) return;
      const check = receiptChecks.get(item);
      if (check) check();
      else if (item.phase === 'unknown') {
        // Another file's repreview can delay uploads without blocking this receipt read.
        void poll(item, ++item.request, true, lifetime.signal).then(drain);
      }
    },
  };
}
