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
          if (!canWrite()) throw Object.assign(new Error('当前案件不可编辑，请重新打开'), { code: 'case_not_editable' });
          return window.FundsImportWorkflow.acquireExternal(context, id, surface);
        },
        release: (id, jobId, rejected) => window.FundsImportWorkflow.releaseExternal(context, id, jobId, rejected),
        changed: async () => { if (current(context)) await window.FundsAppNavigation.dataChanged(); },
        feedback: event => feedback(context, event), close: () => { if (view === owner) { if (last && ['success', 'error'].includes(last.status)) last = null; revoke(); void caseEntered(context.caseId); } },
        openNewImport: () => { if (view === owner && current(context)) void display(context); } });
    } catch (failure) {
      modulePromise = null;
      if (token === intent && current(context)) { revoke(); toast('导入界面加载失败，请重新打开：' + String(failure.message).slice(0, 160), 'err'); }
    }
  }
  // Files an earlier selection listed and a stop kept from being imported are never dropped quietly: for each
  // case this page enters they are announced and the import opens on them. That happens only while no other
  // import is showing, since a notice under an open dialog is held back and may be cleared before it is seen; a
  // case whose files could not be shown yet waits, and is shown when that import closes or the case is entered again.
  const owedShown = new Set(), owedWaiting = new Set();
  let restoring = null;
  async function showOwed(context) {
    const key = String(context.caseId);
    if (view) { owedWaiting.add(key); return; }
    try {
      const response = await fetch('/api/v1/cases/' + encodeURIComponent(context.caseId) + '/imports/selections');
      if (!response.ok) throw new Error('导入清单暂时无法读取');
      const value = await response.json();
      if (!current(context) || value.case_id !== key) return;
      // A second reading for the same case, begun before the first one answered, adds nothing to it.
      if (owedShown.has(key) && !owedWaiting.has(key)) return;
      const unfinished = value.items.filter(entry => entry.state === 'missing' || entry.state === 'partial');
      // A file that was read and is no statement stays in the list, but opening the case does not bring the import up for it.
      const owed = unfinished.filter(entry => !entry.unreadable).length;
      if (owed && view) { owedWaiting.add(key); return; }
      owedShown.add(key); owedWaiting.delete(key);
      if (!owed) return;
      // A file whose copy was kept goes on by itself once the import opens. Behind one that must be chosen again
      // every later file of the case waits to be chosen too.
      // With a lock between windows the import itself finds out whether another window is at these files.
      const locks = !!window.navigator?.locks?.request;
      let held = false;
      const chosenAgain = unfinished.filter(entry => {
        if (entry.state === 'missing' && entry.staged && (locks || entry.interrupted) && !held) return false;
        if (!(entry.state === 'missing' && entry.import_ids.length)) held = true;
        return !entry.unreadable;
      }).length;
      if (chosenAgain) toast('上次有 ' + chosenAgain + ' 项没有导完，请重新选择。', 'warn');
      else {
        // Going on writes to the case: the import opens once the case can be edited, not over its first loading.
        const loading = () => state.firstScreen || state.graphLoading || state.screenRefreshRequired;
        for (let turn = 0; turn < 300 && loading() && !state.screenFailed && current(context) && !view; turn++) await new Promise(resolve => setTimeout(resolve, 200));
        // Whatever kept it from opening, the case is looked at again when it is entered or the import in front closes.
        if (!current(context) || view || loading() || state.screenFailed) { owedShown.delete(key); owedWaiting.add(key); return; }
        toast('上次没有导完的 ' + owed + ' 项正在接着导入。');
      }
      await display(context);
    } catch (failure) {
      if (owedShown.has(key) && !owedWaiting.has(key)) return;
      owedWaiting.add(key);
      if (current(context)) toast(String(failure.message).slice(0, 180), 'err');
    }
  }
  function caseEntered(caseId) {
    const context = caseContext(), key = String(context.caseId);
    if (!restored || context.caseId == null || restoring === key || caseId != null && String(caseId) !== key
      || owedShown.has(key) && !owedWaiting.has(key)) return;
    return showOwed(context);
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
    if (!requestedId) restoring = String(context.caseId);
    try {
      const response = await fetch('/api/v1/cases/' + encodeURIComponent(context.caseId) + '/imports' + (importId ? '?import_id=' + encodeURIComponent(importId) : ''));
      if (!response.ok) throw new Error('导入记录暂时无法读取');
      const value = await response.json();
      if (token !== intent || !current(context)) return;
      if (value.case_id !== String(context.caseId)) throw new Error('导入记录与当前案件不一致');
      const item = importId ? value.items.find(row => row.import_id === importId && row.case_id === String(context.caseId))
        : value.items.find(row => row.case_id === String(context.caseId) && (['parsing', 'importing'].includes(row.stage) || row.stage === 'error' && row.error_code === 'import_interrupted'));
      // The files still owed wait behind an import that reopens on its own.
      if (!requestedId && !importId && item) owedWaiting.add(String(context.caseId));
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
      else await showOwed(context);
    } catch (failure) { if (token === intent && current(context)) toast(String(failure.message).slice(0, 180), 'err'); }
    finally {
      // Whatever kept this opening from showing the files still owed, the case is looked at once more.
      if (!requestedId) { restoring = null; if (!view) void caseEntered(context.caseId); }
    }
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
  // Keep provisional amounts visible. A check can finish without a new
  // revision. One outstanding read belongs to the entire canvas binding.
  let ledgerWatch, ledgerBinding;
  function ledgerNotice(message) {
    const node = document.getElementById?.('graphLedgerStatus');
    if (node && node.textContent !== message) node.textContent = message;
  }
  function stopLedger() {
    if (ledgerWatch) {
      clearTimeout(ledgerWatch.timer);
      ledgerWatch.controller.abort();
      ledgerWatch = null;
    }
    ledgerBinding = null;
    ledgerNotice('');
  }
  function watchLedger(context, stats, graph, withdrawn = false) {
    if (!isCurrentCase(context)) return;
    const values = [stats?.ledgers_unread, graph?.ledgers_unread];
    const pending = values.includes('pending');
    const revision = stats?.analysis_revision || graph?.analysis_revision;
    if (ledgerWatch && isCurrentCase(ledgerWatch.context) && pending && ledgerWatch.revision === revision
        && ledgerWatch.withdrawn === withdrawn) return;
    stopLedger();
    const reason = pending ? '正在核对同一账本的重复记录。'
      : values.includes('memory') ? '内存不足，未完成同账核对。'
      : values.includes('failed') ? '未完成同账核对。'
      : stats?.undecided_groups?.length || graph?.same_side_pending?.length || graph?.mirror_pending?.length
        ? '还有记录待认定。' : '';
    if (!reason) return;
    ledgerBinding = context;
    const warning = withdrawn ? '原件状态已变，已暂停显示旧金额。' : '当前笔数和金额可能包含重复记录。';
    ledgerNotice(reason + warning);
    if (!pending) return;
    const controller = new AbortController();
    const owner = ledgerWatch = { context, revision, controller, withdrawn };
    const live = () => ledgerWatch === owner && isCurrentCase(context)
      && (!withdrawn || state.screenRefreshRequired);
    // Withdrawing a stale graph holds graphLoading until it is replaced.
    // The bound status poll itself must be able to request that replacement.
    const busy = () => state.firstScreen || (!withdrawn && state.graphLoading) || pendingWithdrawal(context);
    const schedule = delay => { if (live()) owner.timer = setTimeout(check, delay); };
    async function check() {
      if (!live()) return;
      if (state.screenFailed) {
        ledgerWatch = null;
        ledgerNotice('未完成同账核对，请重新打开。' + warning);
        return;
      }
      if (busy()) { schedule(2000); return; }
      try {
        const response = await fetch('/api/graph/ledgers-unread?case_id=' + encodeURIComponent(context.caseId),
          { signal: controller.signal, cache: 'no-store', priority: 'low' });
        if (!live()) return;
        if ([401, 403, 404, 405, 410].includes(response.status)) {
          ledgerNotice('当前无法读取核对状态。' + warning);
          return;
        }
        const canvasError = response.headers?.get?.('X-FundsTrace-Canvas-Error');
        if (response.status === 409 && ['statement-pending', 'statement-unavailable'].includes(canvasError)) {
          if (!withdrawn || canvasError === 'statement-unavailable') {
            rejectedScreenRead({ status: 409, canvasError, message: '原件状态已变，请重新核对。' }, context);
            return;
          }
          schedule(2000);
          return;
        }
        if (!response.ok) throw new Error('未取得核对状态');
        const next = await response.json();
        if (!live()) return;
        if (!next.analysis_revision || ![null, 'pending', 'memory', 'failed'].includes(next.ledgers_unread))
          throw new Error('核对状态不完整');
        if (!state.screenFailed && !busy() && (next.analysis_revision !== revision || next.ledgers_unread !== 'pending')) {
          window.FundsAppNavigation?.invalidateCaseData?.();
          await refreshChangedScreen({ retry: true });
        }
        if (!live()) return;
        ledgerNotice(reason + warning);
        schedule(2000);
      } catch {
        if (!live()) return;
        ledgerNotice('未取得最新核对状态，稍后重试。' + warning);
        schedule(5000);
      }
    }
    schedule(1000);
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
  window.FundsUnifiedImport = Object.freeze({ open, restore, revoke, noticeReread, watchLedger, notifyChange, notifyCanvasDeleted, notifyWithdrawal, pendingWithdrawal, retryWithdrawal });
  window.addEventListener('funds:feedback-binding', () => {
    if (ledgerBinding && !isCurrentCase(ledgerBinding)) stopLedger();
    if (view && !current(view.context)) revoke();
    void caseEntered();
  });
  window.addEventListener('funds:import-settled', event => { if (view && current(view.context) && String(event.detail?.caseId) === String(view.context.caseId) && event.detail.generation === view.context.generation) view.mount?.settled(event.detail.importId); });
  window.addEventListener('pagehide', () => { stopLedger(); revoke(); });
  window.addEventListener('pageshow', event => { if (event.persisted) watchLedger(caseContext(), state.stats, state.lastGraph); });
})();
