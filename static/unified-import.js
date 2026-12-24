/* Canvas adapter for the same React import workflow used by the case panel. */
(function () {
  'use strict';
  let modulePromise, view = null, intent = 0, restored = false, last = null;
  const navigation = new URL(window.location.href).searchParams;
  const current = context => isCurrentCase(context, false);
  function revoke() {
    intent++;
    if (view) { const previous = view; view = null; previous.controller.abort(); previous.mount?.dispose(); previous.element.remove(); }
  }
  function feedback(context, event) {
    if (!current(context)) return false;
    if (event.kind === 'task' && event.importId) {
      last = { context, importId: event.importId, status: event.status };
    }
    return window.FundsAppNavigation.receiveImportFeedback(context, event);
  }
  function importModule() {
    return modulePromise ||= import('/workspace/assets/import-entry.js').catch(error => {
      modulePromise = null;
      throw error;
    });
  }
  async function display(context, resume) {
    revoke(); const token = intent, controller = new AbortController();
    const element = document.createElement('div'); element.className = 'funds-trace ft-import-mount';
    document.body.append(element); const owner = view = { context, controller, element, mount: null };
    try {
      const module = await importModule();
      if (token !== intent || !current(context) || controller.signal.aborted) return;
      const name = state.cases.find(item => String(item.id) === String(context.caseId))?.name || '当前案件';
      const canWrite = () => view === owner && isCurrentCase(context) && !state.screenFailed && !state.screenRefreshRequired && !state.firstScreen && !state.graphLoading;
      owner.mount = module.mountImport(element, {
        canWrite,
        caseId: String(context.caseId), name, generation: context.generation, signal: controller.signal, resume,
        acquire: async (id, surface) => {
          if (!canWrite()) throw new Error('当前案件不可编辑，请重新打开');
          return window.FundsImportWorkflow.acquireExternal(context, id, surface);
        },
        release: (id, jobId, rejected) => window.FundsImportWorkflow.releaseExternal(context, id, jobId, rejected),
        changed: async () => { if (current(context)) await window.FundsAppNavigation.dataChanged(); },
        feedback: event => feedback(context, event), close: () => { if (view === owner) { if (last && ['success', 'error'].includes(last.status)) last = null; revoke(); if (resume) void showOwedBehind(context.caseId); } },
        openNewImport: () => { if (view === owner && current(context)) void display(context); } });
    } catch (failure) {
      modulePromise = null;
      if (token === intent && current(context)) { revoke(); toast('导入界面加载失败，请重新打开：' + String(failure.message).slice(0, 160), 'err'); }
    }
  }
  // Files an earlier selection listed and a stop kept from being imported are never dropped quietly: once for
  // each case this page opens, they are announced, and the import opens on them unless another import is showing.
  const owedSeen = new Set();
  let owedBehind = null;
  async function owedCount(context, announce = true) {
    const response = await fetch('/api/v1/cases/' + encodeURIComponent(context.caseId) + '/imports/selections');
    if (!response.ok) throw new Error('导入清单暂时无法读取');
    const value = await response.json();
    if (!current(context) || value.case_id !== String(context.caseId)) return 0;
    owedSeen.add(String(context.caseId));
    const owed = value.items.filter(entry => entry.state === 'missing' || entry.state === 'partial').length;
    if (owed && announce) toast('上次有 ' + owed + ' 项没有导完，请重新选择。', 'warn');
    return owed;
  }
  async function caseEntered() {
    const context = caseContext();
    if (!restored || context.caseId == null || owedSeen.has(String(context.caseId))) return;
    try { if (await owedCount(context) && current(context) && !view) await display(context); }
    catch (failure) { if (current(context)) toast(String(failure.message).slice(0, 180), 'err'); }
  }
  // An import that reopened on its own stood in front of the files still owed, and a notice raised under an open
  // dialog or before the canvas was bound may never have been seen: they are shown when that import is closed.
  async function showOwedBehind(caseId) {
    const context = caseContext();
    if (owedBehind !== String(caseId) || String(context.caseId) !== owedBehind) return;
    owedBehind = null;
    try { if (await owedCount(context) && current(context) && !view) await display(context); }
    catch { /* The list is read again the next time the import opens. */ }
  }
  async function restore(requestedId) {
    if (!requestedId && restored) return;
    const importId = requestedId || navigation.get('import_id'), context = caseContext(), token = ++intent;
    if (context.caseId == null) return;
    restored = true;
    if (!requestedId && importId) {
      const location = new URL(window.location.href); location.searchParams.delete('import_id');
      window.history.replaceState(null, '', location);
      if (navigation.get('case_id') !== String(context.caseId)) { toast('导入链接与当前案件不一致，请从本案导入记录中打开。', 'err'); return; }
    }
    if (!requestedId) void noticeReread(context);
    if (importId && !/^[a-f0-9]{12,32}$/.test(importId)) return;
    try {
      const response = await fetch('/api/v1/cases/' + encodeURIComponent(context.caseId) + '/imports' + (importId ? '?import_id=' + encodeURIComponent(importId) : ''));
      if (!response.ok) throw new Error('导入记录暂时无法读取');
      const value = await response.json();
      if (token !== intent || !current(context)) return;
      if (value.case_id !== String(context.caseId)) throw new Error('导入记录与当前案件不一致');
      const item = importId ? value.items.find(row => row.import_id === importId && row.case_id === String(context.caseId))
        : value.items.find(row => row.case_id === String(context.caseId) && (['parsing', 'importing'].includes(row.stage) || row.stage === 'error' && row.error_code === 'import_interrupted'));
      let owed = 0;
      // A list that cannot be read must not keep an interrupted import from reopening.
      if (!requestedId && !importId) try { owed = await owedCount(context, !item); } catch (failure) { toast(String(failure.message).slice(0, 180), 'err'); }
      if (token !== intent || !current(context)) return;
      if (item && owed) owedBehind = String(context.caseId);
      // An import the last stop interrupted is redone once at start. Its line follows its own
      // completion, whatever the dialog does meanwhile; only a case change ends the wait.
      if (!importId) for (const row of value.items) {
        if (row.case_id === String(context.caseId) && row.resumed_after_restart
          && ['parsing', 'importing', 'done'].includes(row.stage) && !resumeNoticed(context, row.import_id)) void noticeResumed(context, row);
      }
      if (item) {
        if (['parsing', 'importing'].includes(item.stage)) await window.FundsImportWorkflow.observeExternal(context, item.import_id, item.surface);
        if (token === intent && current(context)) await display(context, item);
      }
      else if (importId) toast('未找到当前案件的导入记录，请从导入记录中核对。', 'warn');
      else if (owed) await display(context);
    } catch (failure) { if (token === intent && current(context)) toast(String(failure.message).slice(0, 180), 'err'); }
  }
  // After an upgrade the service re-reads the case's retained originals (P5). Its summary
  // is said once per revision; details and the revert are in the case's import records.
  const rereadKey = context => 'fundsTrace.rereadNotices.' + String(context.caseId);
  let watchedCase;
  async function noticeReread(context, restart = false) {
    const path = '/api/v1/cases/' + encodeURIComponent(context.caseId) + '/reread';
    // The case binding owns the poll, independently of the import dialog.
    if (!current(context) || (!restart && watchedCase && current(watchedCase))) return;
    const owner = watchedCase = { ...context };
    const watching = () => watchedCase === owner && current(context);
    let status, pending = false, failures = 0;
    // Retain the watcher through a transient status failure. A known job
    // can run for a long time, even after another window closed its dialog.
    for (let delay = 2000; watching(); delay = Math.min(delay * 2, 60000)) {
      try {
        const response = await fetch(path);
        if (!response.ok) throw new Error('升级重读状态暂时无法读取');
        status = await response.json();
        if (!watching() || status.case_id !== String(context.caseId)) return;
        failures = 0;
        if (!status.restoring && !['pending', 'running'].includes(status.state)) break;
        pending = true;
        const opening = state.firstScreen;
        if (opening && current(opening.context)) opening.checkReread = true;
      } catch {
        if (!watching()) return;
        failures++;
        if (failures === 1 && pending) window.FundsAppNavigation?.invalidateCaseData?.();
        // Cold start can miss pending altogether. Keep the same backoff
        // until this binding sees a result, checking committed facts even
        // while the status endpoint alone is down.
        if (pending || failures > 1) void reconcileReread(context, watching, !pending && !restart);
      }
      await new Promise(resolve => setTimeout(resolve, delay));
    }
    if (!watching()) return;
    if (!pending && !restart && !['current', 'reverted'].includes(status.state)) return;
    // The completion time is a notice key, not an analysis revision. A
    // first answer can already be terminal while this window has old rows.
    void reconcileReread(context, watching);
    if (status.state !== 'current' || !status.summary) return;
    const mark = String(status.generation) + ':' + String(status.summary.completed_at_utc);
    let announced = false;
    try { announced = localStorage.getItem(rereadKey(context)) === mark; } catch { /* storage unavailable */ }
    if (announced || !status.message) return;
    toast(String(status.message).slice(0, 200) + ' 可在“案件与导入 → 导入记录”中查看明细或退回。');
    try { localStorage.setItem(rereadKey(context), mark); } catch { /* said again when storage is unavailable */ }
  }
  // A panel may finish an operation after the other workbenches have
  // already stopped polling. The message carries no facts or authority.
  const changes = typeof window.BroadcastChannel === 'function'
    ? new window.BroadcastChannel('fundstrace:reread:v1') : null;
  function notifyChange(context) {
    if (current(context)) changes?.postMessage({ caseId: String(context.caseId), kind: 'data' });
  }
  function notifyCanvasDeleted(context) {
    changes?.postMessage({ caseId: String(context.caseId), canvasId: String(context.canvasId), kind: 'canvas-deleted' });
  }
  // Keep unconfirmed operations through queries, tab changes and A -> B -> A.
  // A case can have multiple writers. A later import or another withdrawal
  // says nothing about whether this particular transaction has committed.
  const withdrawals = new Map();
  function pendingWithdrawal(context = caseContext()) {
    return withdrawals.get(String(context.caseId))?.values().next().value;
  }
  function receiveChange(data) {
    const check = data?.withdrawal;
    if (check && typeof data.caseId === 'string' && typeof check.id === 'string' && check.id
        && typeof check.batchId === 'string' && check.batchId
        && (check.sourceId === undefined || typeof check.sourceId === 'string' && check.sourceId)) {
      const pending = withdrawals.get(data.caseId) ?? new Map();
      const key = JSON.stringify([check.id, check.sourceId, check.batchId]);
      if (data.kind === 'withdrawal-pending') {
        if (pending.has(key)) return;
        pending.set(key, { check });
        withdrawals.set(data.caseId, pending);
      } else if (data.kind === 'data' || data.kind === 'withdrawal-not-applied') {
        const settled = pending.delete(key);
        if (settled && data.kind === 'withdrawal-not-applied' && String(state.caseId) === data.caseId) {
          toast('本次撤回未生效。请核对最新导入记录。', 'warn');
        }
        if (!pending.size) withdrawals.delete(data.caseId);
      }
    }
    const context = caseContext();
    if (context.caseId == null || data?.caseId !== String(context.caseId)) return;
    if (data.kind === 'canvas-deleted') {
      if (context.canvasId && String(context.canvasId) === data.canvasId) void refreshChangedScreen({ retry: true });
      return;
    }
    // Read our own current snapshot immediately. Never wait on the optional
    // upgrade status to withdraw a confirmation or an editable old scene.
    resetBatchView({ refresh: true });
    void refreshChangedScreen({ retry: true });
    window.FundsAppNavigation.invalidateCaseData();
    if (data.kind === 'reread') void noticeReread(context, true);
  }
  if (changes) changes.onmessage = ({ data }) => receiveChange(data);
  window.addEventListener('funds:withdrawal', event => {
    event.preventDefault();
    receiveChange(event.detail);
    changes?.postMessage(event.detail);
  });
  // A dispatched batch belongs to the original case, even after A → B → A.
  // Like a peer, a new local binding gets only a hint and reads its own data.
  function notifyWithdrawal(context, pending = false, withdrawal, outcome) {
    const kind = pending ? 'withdrawal-pending' : outcome === 'not_applied' ? 'withdrawal-not-applied' : 'data';
    const data = { caseId: String(context.caseId), kind, withdrawal };
    changes?.postMessage(data);
    receiveChange(data);
  }
  async function retryWithdrawal(context, entry) {
    if (!entry || !isCurrentCase(context) || pendingWithdrawal(context) !== entry || entry.reading) return;
    const { check } = entry;
    entry.reading = true;
    try {
      // A read already dispatched belongs to the original case, just like
      // the DELETE. Never reuse an old panel's write callback for recovery.
      const outcome = check.sourceId
        ? await (await importModule()).checkSourceWithdrawal(String(context.caseId), check.sourceId, check.batchId, check.id)
        : await batchWithdrawalOutcome(context, check);
      if ((outcome === 'withdrawn' || outcome === 'not_applied') && pendingWithdrawal(context) === entry) {
        notifyWithdrawal(context, false, check, outcome);
        return;
      }
    } catch { /* Keep the same read-only retry until the evidence is complete. */ }
    finally { entry.reading = false; }
    if (isCurrentCase(context) && pendingWithdrawal(context) === entry) {
      toast('撤回结果仍待核对，请稍后重新读取。', 'warn', context);
    }
  }
  const RESUMED_LINE = '该导入曾因程序关闭中断，重启后已用保存的原文件自动完成，未重复入账';
  const resumedKey = context => 'fundsTrace.resumedImportNotices.' + String(context.caseId);
  function resumeNoticed(context, importId) {
    try { return JSON.parse(localStorage.getItem(resumedKey(context)) || '[]').includes(importId); } catch { return false; }
  }
  async function noticeResumed(context, row) {
    let found = row;
    // The session list serves v1 and legacy sessions alike.
    const path = '/api/v1/cases/' + encodeURIComponent(context.caseId) + '/imports?import_id=' + encodeURIComponent(row.import_id);
    for (let wait = 0; ['parsing', 'importing'].includes(found.stage) && wait < 900; wait++) {
      await new Promise(resolve => setTimeout(resolve, 1000));
      if (!current(context)) return;
      const response = await fetch(path);
      if (!response.ok) return;
      const value = await response.json();
      found = value.items?.find(item => item.import_id === row.import_id && item.case_id === String(context.caseId));
      if (!found) return;
    }
    if (found.stage !== 'done' || !current(context) || resumeNoticed(context, row.import_id)) return;
    // The service words the line: a redo after an update used the current version's reading.
    toast((found.resumed_notice || RESUMED_LINE) + '：' + String(row.filename).slice(0, 80));
    try {
      const seen = JSON.parse(localStorage.getItem(resumedKey(context)) || '[]').filter(id => id !== row.import_id).slice(-49);
      localStorage.setItem(resumedKey(context), JSON.stringify([...seen, row.import_id]));
    } catch { /* the line may repeat when storage is unavailable */ }
  }
  function open() {
    if (state.screenFailed) { toast('当前只读，编辑请重新打开', 'warn'); return; }
    if (state.firstScreen || state.screenRefreshRequired || state.graphLoading) { toast('画布尚未载入，请稍后再导入', 'warn'); return; }
    if (view && current(view.context)) return;
    if (last && current(last.context) && !['success', 'error'].includes(last.status)) return restore(last.importId);
    const context = caseContext();
    if (context.caseId == null) { toast('请先选择案件，再导入流水。', 'err'); return; }
    return display(context);
  }
  window.FundsUnifiedImport = Object.freeze({ open, restore, revoke, noticeReread, notifyChange, notifyCanvasDeleted, notifyWithdrawal, pendingWithdrawal, retryWithdrawal });
  window.addEventListener('funds:feedback-binding', () => { if (view && !current(view.context)) revoke(); void caseEntered(); });
  window.addEventListener('funds:import-settled', event => { if (view && current(view.context) && String(event.detail?.caseId) === String(view.context.caseId) && event.detail.generation === view.context.generation) view.mount?.settled(event.detail.importId); });
  window.addEventListener('pagehide', revoke);
})();
