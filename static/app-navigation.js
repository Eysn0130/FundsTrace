/* Shared navigation owns case changes. Embedded pages may only ask the host;
 * requests from old bindings or any other window never execute an action. */
(function () {
  'use strict';
  const channel = 'fundstrace:workspace', version = 1;
  const analysisFrame = document.querySelector('#analysisFrame');
  let analysisLoaded = false, revision = 0, pendingAlgorithm = null;
  const frame = document.querySelector('#casesFrame'), graphPage = document.querySelector('#graphPage');
  let page = 'home', surface = 'cases', loaded = false, busyOwner = null, pendingImportOpen = null;
  const feedbackInstances = { workspace: null, analysis: null };
  const navigationSources = { workspace: null, analysis: null };
  const feedbackModals = { workspace: false, analysis: false };
  let workbenchOpen = true, panelImports = null;
  function closePanelImports() {
    panelImports?.abort();
    panelImports = null;
  }
  const applyFeedbackModal = () => window.FundsFeedback?.setModalBlocked?.(page === 'analysis' ? feedbackModals.analysis : ['cases','accounts'].includes(page) ? feedbackModals.workspace : false);
  const handled = new Set();
  const sourceCopyRequests = new Map();
  // Both import and review request a registered copy through the exact same
  // desktop bridge. Neither flow passes an operating-system path to Main.
  async function sourceCopy(binding, payload, current, recheck) {
    const native = window.FundsDesktopSources;
    if (!native || !current() || !isCurrentCase(binding, false) ||
        !/^[a-f0-9]{12,32}$/.test(payload.sourceId) || !['open','reveal'].includes(payload.action))
      throw new Error('文件操作不可用');
    const prepared = await native.prepare({caseId:String(binding.caseId), sourceId:payload.sourceId});
    try {
      if (recheck && current()) await recheck();
      if (!current() || !isCurrentCase(binding, false)) throw new Error('案件或窗口已变化，请重新选择');
      await native.perform({ticket:prepared.ticket, action:payload.action});
    } catch (error) {
      await native.release(prepared.ticket);
      throw error;
    }
    if (!isCurrentCase(binding, false)) throw new Error('案件已变化');
    return {icon:prepared.icon};
  }
  window.FundsOpenReviewFile = (binding, sourceId, current, recheck) =>
    sourceCopy(binding, {sourceId, action:'open'}, current, recheck);

  const feedbackOperations = new Map();
  let layoutFeedback = null;
  window.addEventListener('funds:graph-metric', event => {
    const value = event.detail, feedback = window.FundsFeedback;
    if (!feedback || !value || !isCurrentCase(value)) return;
    if (value.phase === 'layout-phase' && value.layoutPhase === 'computing') layoutFeedback = { ...caseContext() };
    if (!layoutFeedback || !isCurrentCase(layoutFeedback)) return;
    let status, title, detail = '';
    if (value.phase === 'layout-phase' && ['computing','committing'].includes(value.layoutPhase)) {
      status = 'running'; title = value.layoutPhase === 'committing' ? '正在应用图谱布局' : '正在计算图谱布局'; detail = '可继续平移和缩放，收起任务不会取消布局。';
    } else if (value.phase === 'layout') {
      const warning = document.querySelector('#graphLayoutStatus')?.textContent || '';
      status = value.outcome === 'retained' || warning ? 'warning' : 'success'; title = value.outcome === 'retained' ? '本次布局未完成，已保留原图' : '图谱布局已完成'; detail = warning;
    } else if (value.phase === 'layout-phase' && value.layoutPhase === 'idle') { status = 'cancelled'; title = '图谱布局已停止'; detail = '布局计算已停止，交易数据保留。'; }
    if (!status) return;
    feedback.task({ id: 'graph:layout', scope: layoutFeedback, status, title, detail, announce: false,
      actions: [{ id: 'open', label: '返回画布', run: () => show('home') }] });
    if (status !== 'running') layoutFeedback = null;
  });
  function syncOperationFeedback() {
    const feedback = window.FundsFeedback;
    if (!feedback) return;
    const context = { caseId: String(state.caseId), generation: state.caseGeneration };
    const values = [
      ['canvas', '画布操作', window.FundsCanvasActions?.status?.(), '#btnCanvasActions'],
      ['data', '资料批量处理', window.FundsDataToolsActions?.status?.(), '#btnDataActions'],
      ['main', '主账号标记', window.FundsMainAccountsActions?.status?.(), '#btnMainActions'],
      ['case', '案件操作', caseWorkspace?.status?.(), '#btnCases'],
      ['export', '导出', exportWorkspace?.status?.(), '#btnExport'],
    ];
    for (const [key, title, value, trigger] of values) {
      const owner = value?.operationContext || value?.context;
      const id = 'operation:' + key, previous = feedbackOperations.get(id);
      if (!owner) {
        if (previous?.startsWith(context.caseId + ':' + context.generation + ':unknown:') && !value?.unknown && !value?.pending) {
          feedbackOperations.set(id, context.caseId + ':' + context.generation + ':resolved:');
          feedback.task({ id, scope: context, status: 'success', title: title + '核对已结束', detail: '请以原操作界面的核对结果为准。' });
        }
        continue;
      }
      if (String(owner.caseId) !== context.caseId) continue;
      // Canvas's public status deliberately does not expose whether its naming
      // dialog was cancelled or a write committed. Mirror its unknown lease,
      // not a guessed completion inferred from pending=false.
      if (key === 'canvas' && !value.unknown) continue;
      let status = value.unknown || value.phase === 'unknown' ? 'unknown' : value.pending && (value.sent === true || key === 'export' || key === 'case' && value.view === 'export' || ['capturing','exporting','importing'].includes(value.phase)) ? 'running'
        : ['done','complete'].includes(value.phase) ? 'success' : value.phase === 'error' ? 'error' : null;
      if (!status || !previous && !['running','unknown'].includes(status)) continue;
      if (owner.generation !== state.caseGeneration && status !== 'unknown') continue;
      const signature = [context.caseId, context.generation, status, value.action || value.view || '', value.refreshError || ''].join(':');
      if (previous === signature) continue;
      feedbackOperations.set(id, signature);
      if (value.refreshError && status === 'success') status = 'warning';
      feedback.task({ id, scope: context, status, title: title + (status === 'unknown' ? '结果待核对' : status === 'success' ? '已完成' : status === 'error' ? '未完成' : status === 'warning' ? '已完成，视图待刷新' : '进行中'),
        detail: status === 'unknown' ? '原操作结果尚未确认。请打开原操作界面核对，避免重复提交。' : status === 'warning' ? '写入已完成，刷新失败不会重新提交。' : '',
        actions: [{ id: 'open', label: status === 'unknown' ? '打开核对' : '查看操作', run: () => {
          if (String(state.caseId) !== context.caseId || state.caseGeneration !== context.generation) return;
          show('home'); document.querySelector(trigger)?.click();
        } }] });
    }
    const unresolved = accountActions?.operations(caseContext()) || [];
    const remaining = new Set();
    for (const operation of unresolved) {
      const id = 'account:' + operation.operationId, signature = context.caseId + ':' + context.generation + ':unknown:';
      remaining.add(id);
      if (feedbackOperations.get(id) === signature) continue;
      feedbackOperations.set(id, signature);
      feedback.task({ id, scope: context, status: 'unknown', title: '账户资料结果待核对',
        detail: '尚不能确认是否写入。请在账户与身份中核对原操作。', actions: [{ id: 'open', label: '打开核对', run: () => show('accounts') }] });
    }
    for (const [id, value] of feedbackOperations) if (id.startsWith('account:') && !remaining.has(id) && value === context.caseId + ':' + context.generation + ':unknown:') {
      feedbackOperations.set(id, context.caseId + ':' + context.generation + ':resolved:');
      feedback.task({ id, scope: context, status: 'success', title: '账户操作核对已结束', detail: '请以账户与身份页面的核对结果为准。' });
    }
  }
  function accountReason(context) {
    if (window.FundsDataToolsActions?.blocked(context)) return '资料批量操作尚未结束，请先核对';
    if (window.FundsMainAccountsActions?.blocked(context)) return '主账号操作尚未结束，请先核对';
    const cases=caseWorkspace?.status(), canvases=window.FundsCanvasActions?.status(), exported=exportWorkspace?.status();
    if (cases?.pending || cases?.phase==='unknown' || canvases?.pending || canvases?.unknown || exported?.pending || batchView.deleting) return '案件或画布正在处理，请稍后操作';
    if ([...accountDataWrites].some(write=>String(write.caseId)===String(context.caseId)) || nodeWrites.size || pcState.binding || nodeConfirmation || nodeWorkspace?.confirming) return '账户资料正在处理，请稍后操作';
    if (state.graphLoading || cancelAnnotationDrag || layoutJob || state.graphView.exportDepth || state.graphSelection?.status?.().dragging || window.FundsCanvasEditor?.history?.status?.().busy) return '画布正在处理，请稍后操作';
    return '';
  }
  // The embedded document checks synchronously, including the interval
  // between a binding change and delivery of its next context message.
  // Browsing and settling an issued job never require this permission.
  function panelAccess(child, caseId, generation) {
    if (!workbenchOpen || !loaded || !feedbackInstances.workspace || window.closed || !child
        || child !== frame.contentDocument || caseId !== String(state.caseId) || generation !== state.caseGeneration) return null;
    return { canvasGeneration: state.canvasGeneration, revision, writable: page === 'cases' && !busyOwner
      && !state.screenFailed && !state.screenRefreshRequired && !state.firstScreen && !state.graphLoading };
  }
  function importBlocker(context = caseContext()) {
    if (!workbenchOpen || window.closed) return '工作台已关闭，请重新打开';
    if (state.screenFailed) return '当前只读，编辑请重新打开';
    if (state.firstScreen || state.screenRefreshRequired) return '画布正在载入，请稍后再导入';
    return accountReason(context);
  }
  // Refused only by a canvas that is still loading or laying out: nothing was
  // sent, and the same import may be asked for again once it settles.
  function importWaits(context = caseContext()) {
    return ['画布正在载入，请稍后再导入', '画布正在处理，请稍后操作'].includes(importBlocker(context));
  }
  const accountActions=window.FundsAccountWorkspace?.create({
    context:caseContext,isCurrent:context=>isCurrentCase(context,false),request:caseRequest,
    blob:(path,options)=>caseRequest(path,options || {},true),leases:accountDataWrites,
    reason:accountReason,hasDrafts:hasNodeDrafts,main:()=>window.FundsMainAccountsActions,
    trigger:()=>document.querySelector('#navAccounts'),
    canWrite:async context=>(!window.FundsImportWorkflow || await window.FundsImportWorkflow.canWrite(context)) && isCurrentCase(context,false),
    onState:()=>{window.FundsAppNavigation?.sync();syncNodeWorkspaceControls();window.FundsCanvasActions?.sync();window.dispatchEvent(new CustomEvent('funds:account-state'));},
    changed:()=>window.FundsAppNavigation?.accountsChanged(),
    publish:async (context,kind)=>{
      if (!isCurrentCase(context,false)) return;
      const binding=caseContext(); state.forceRebuild=true;
      await loadGraph(true,binding);
      if (!isCurrentCase(binding)) return;
      if (kind==='identity-set' && page==='home') await doSearch(state.search.page || 1,{refresh:true});
      if (isCurrentCase(binding)) window.FundsAppNavigation?.accountsChanged();
    },
  });
  window.FundsAccountActions=accountActions;
  const post = message => { if (loaded) frame.contentWindow?.postMessage({channel,version,...message},location.origin); };
  function flushImportOpen() {
    if (!pendingImportOpen) return;
    if (pendingImportOpen.caseId !== String(state.caseId) || pendingImportOpen.generation !== state.caseGeneration) { pendingImportOpen = null; return; }
    if (!loaded || !feedbackInstances.workspace) return;
    post(pendingImportOpen); pendingImportOpen = null;
  }
  function context() {
    return {type:'context',surface,unresolvedOperations:accountActions?.operations(caseContext()) || [],caseId:String(state.caseId),name:state.cases.find(item=>String(item.id)===String(state.caseId))?.name || '当前案件',generation:state.caseGeneration,
      pendingImports:window.FundsImportWorkflow?.externalStatus?.(caseContext()) || [], desktopSources:!!window.FundsDesktopSources, navigationPending:!!busyOwner, revision, active:page===surface, retainedCaseIds:window.FundsWorkspaceSession.retainedCaseIds()};
  }
  let analysisScheduled = false;
  function loadAnalysis() {
    if (!analysisFrame.getAttribute('src')) analysisFrame.src=`/analysis?embedded=1&case_id=${encodeURIComponent(state.caseId)}`;
  }
  function ensureFrames() {
    if (!state.caseId || !state.cases.length) return;
    if (page === 'analysis') loadAnalysis();
    else if (window.FundsAgentStartup?.prewarm && window.requestIdleCallback && !analysisScheduled
             && page === 'home' && !busyOwner && !analysisFrame.getAttribute('src')) {
      // Reuse the same frame and its handshake. Loading reads the case summary only.
      const { caseId, caseGeneration } = state;
      analysisScheduled = true;
      window.requestIdleCallback(() => {
        analysisScheduled = false;
        if (page === 'home' && !busyOwner && !state.graphLoading && state.cases.length
            && state.caseId === caseId && state.caseGeneration === caseGeneration) loadAnalysis();
      });
    }
    if ((page==='cases' || page==='accounts') && !frame.getAttribute('src')) frame.src=`/workspace/?embedded=1&surface=${surface}&case_id=${encodeURIComponent(state.caseId)}`;
  }
  function sync(changed = false) {
    syncOperationFeedback();
    ensureFrames();
    if (state.caseId && state.cases.length) post(context());
    if (analysisLoaded) analysisFrame.contentWindow?.postMessage({channel,version,...context(),surface:'analysis',active:page==='analysis'},location.origin);
    // Whether preloaded or opened cold, the frame receives exactly one
    // shortcut after its binding. Never leave a handler on a future load.
    if (pendingAlgorithm && (page !== 'analysis' || pendingAlgorithm.caseId !== String(state.caseId)
      || pendingAlgorithm.generation !== state.caseGeneration || pendingAlgorithm.revision !== revision)) pendingAlgorithm = null;
    if (pendingAlgorithm && analysisLoaded) {
      analysisFrame.contentWindow?.postMessage({channel,version,...pendingAlgorithm},location.origin);
      pendingAlgorithm = null;
    }
    if (changed) { post({type:'cases-changed'}); if(analysisLoaded) analysisFrame.contentWindow?.postMessage({channel,version,type:'cases-changed'},location.origin); }
  }
  let homeRefresh;
  // Optional host pages (the desktop Agent workbench's 成果) register their own element and hooks.
  const extraPages = new Map();
  // During the first document load keep the last painted surface in place.
  // Navigation, case binding and requests still belong to the new page.
  const surfaceOf = name => name === 'home' ? graphPage : name === 'analysis' ? analysisFrame
    : name === 'cases' || name === 'accounts' ? frame : extraPages.get(name)?.element;
  const opening = document.querySelector('#pageOpening');
  let handoff;
  function finishHandoff(previous = handoff) {
    if (!previous || previous !== handoff) return;
    clearTimeout(previous.timer);
    opening.hidden = true;
    opening.removeAttribute('data-slow');
    previous.from.classList.toggle('page-outgoing', false);
    previous.to.classList.toggle('page-incoming', false);
    if (previous.from !== graphPage) previous.from.inert = previous.wasInert;
    handoff = null;
  }
  function prepareSurface(next) {
    const to = surfaceOf(next);
    if (handoff?.to === to) return;
    const from = handoff?.from || surfaceOf(page);
    finishHandoff();
    if (!from || from === to || !state.caseId || !state.cases.length ||
        !((to === frame && !loaded) || (to === analysisFrame && !analysisLoaded))) return;
    const pending = handoff = {from, to, wasInert:from.inert};
    from.inert = true;
    from.classList.toggle('page-outgoing', true);
    to.classList.toggle('page-incoming', true);
    // Brief loads need no intermediate screen. For slow loads keep the
    // document covered until its own ready event, even after the warning.
    opening.hidden = false;
    pending.timer = setTimeout(() => {
      if (pending === handoff) opening.setAttribute('data-slow', '');
    }, 12000);
  }
  function show(next,{tableQuery='refresh'}={}) {
    if (!['home','cases','accounts','analysis'].includes(next) && !extraPages.has(next)) return false;
    if (page === 'cases' && next !== page) closePanelImports();
    if (next !== page && page === 'home') { window.FundsWorkspaceSession.capture(); window.FundsCanvasDrafts?.save(); }
    const returning = page !== 'home' && next === 'home';
    if (next === 'cases' || next === 'accounts') surface=next;
    prepareSurface(next);
    page = next;
    applyFeedbackModal();
    graphPage.classList.toggle('page-inactive',page !== 'home'); graphPage.inert = page !== 'home';
    frame.hidden = page !== 'cases' && page !== 'accounts';
    analysisFrame.hidden = page !== 'analysis';
    for (const [name, extra] of extraPages) { extra.element.hidden = page !== name; extra.shown?.(page === name); }
    frame.title=surface === 'accounts' ? '账户与身份' : '案件与导入';
    for (const item of document.querySelectorAll('[data-nav-page]')) {
      if (item.dataset.navPage === page) item.setAttribute('aria-current','page'); else item.removeAttribute('aria-current');
    }
    sync();
    const url = new URL(location.href);
    if (page === 'home') url.searchParams.delete('page'); else url.searchParams.set('page',page);
    history.replaceState(null,'',url);
    if (page === 'home') requestAnimationFrame(()=>{state.graphCamera?.resize?.();scheduleGraphViewport();scheduleGraphLabels();});
    if (returning) homeRefresh=refreshAll({tableQuery}).then(() => true, () => {
      toast('部分数据刷新失败，请稍后重试','err'); return false;
    });
    return true;
  }
  function valid(message) {
    return message && message.channel===channel && message.version===version && typeof message.type==='string';
  }
  const feedbackObserver = window.FundsFeedbackWorkspace?.create({
    context: caseContext, feedback: () => window.FundsFeedback,
    isCurrent: context => String(context.caseId) === String(state.caseId) && context.generation === state.caseGeneration,
    fetch: (...args) => fetch(...args),
    leases: context => window.FundsImportWorkflow?.externalStatus?.(context) || [],
    release: async (context, id) => {
      const release = window.FundsImportWorkflow?.releaseExternal;
      if (typeof release !== 'function') throw new Error('导入回执核对尚未就绪');
      await release(context, id, id);
      if (String(context.caseId) === String(state.caseId) && context.generation === state.caseGeneration) {
        post({ type: 'feedback-import-settled', caseId: String(context.caseId), generation: context.generation, importId: id });
        window.dispatchEvent(new CustomEvent('funds:import-settled', { detail: { caseId: String(context.caseId), generation: context.generation, importId: id } }));
      }
    },
    changed: context => String(context.caseId) === String(state.caseId) && context.generation === state.caseGeneration ? dataChanged() : undefined,
    viewingImport: () => !frame.hidden,
    openAccount: () => show('accounts'),
    accountOperations: context => accountActions?.operations(context) || [],
    openImport: (importId, importSurface, context) => {
      if (String(context.caseId) !== String(state.caseId) || context.generation !== state.caseGeneration) return;
      if (importSurface === 'legacy') { show('home'); void window.FundsImportWorkflow?.restore?.(importId); }
      else {
        pendingImportOpen = { type: 'feedback-open-import', caseId: String(state.caseId), generation: state.caseGeneration, importId };
        show('cases'); flushImportOpen();
      }
    },
  });
  const syncFeedback = () => feedbackObserver?.sync();
  window.addEventListener('funds:feedback-binding', () => { finishHandoff(); pendingImportOpen = null; layoutFeedback = null; feedbackModals.workspace = feedbackModals.analysis = false; applyFeedbackModal(); syncFeedback(); });
  window.addEventListener('funds:feedback-ready', () => { window.FundsFeedback?.bind(caseContext()); syncFeedback(); });
  window.addEventListener('funds:import-state', syncFeedback);
  window.addEventListener('funds:operation-state', syncOperationFeedback);
  window.addEventListener('funds:account-state', syncOperationFeedback);
  window.addEventListener('pagehide', () => {
    workbenchOpen = false; closePanelImports();
    if (busyOwner?.source) busyOwner = null;
    feedbackObserver?.dispose();
  });
  window.addEventListener('pageshow', event => { if (event.persisted) workbenchOpen = true; });
  function detachFeedbackInstance(key) {
    if (key === 'workspace') closePanelImports();
    if (feedbackInstances[key]) feedbackObserver?.detachSource?.(key + ':' + feedbackInstances[key]);
    feedbackInstances[key] = null;
    if (busyOwner?.source && busyOwner.source === navigationSources[key]) busyOwner = null;
    navigationSources[key] = null;
  }
  function sameDocument(source, target) {
    return source?.child != null && source.child === target.contentDocument
      && source.window === target.contentWindow && !source.window.closed;
  }
  for (const [key, target] of [['workspace', frame], ['analysis', analysisFrame]]) target.addEventListener('load', () => {
    // A child may be interactive and have sent ready while images are still loading.
    // Only a different document ends its handshake and outstanding navigation.
    if (!sameDocument(navigationSources[key], target)) {
      detachFeedbackInstance(key); feedbackModals[key] = false; applyFeedbackModal();
      if (key === 'workspace') loaded = false; else analysisLoaded = false;
    }
    target.contentWindow?.postMessage({ channel, version, type: 'feedback-hello' }, location.origin);
  });
  window.addEventListener('message',async event=>{
    if (event.origin!==location.origin || !valid(event.data)) return;
    const fromAnalysis = event.source===analysisFrame.contentWindow;
    if (!fromAnalysis && event.source!==frame.contentWindow) return;
    const message = event.data;
    if (message.type === 'source-copy-cancel') {
      const request = sourceCopyRequests.get(message.requestId);
      if (!fromAnalysis && request && request.instanceId === message.instanceId && request.caseId === message.caseId && request.generation === message.generation) request.cancelled = true;
      return;
    }
    if (message.type === 'feedback-modal') {
      const key = fromAnalysis ? 'analysis' : 'workspace';
      if (message.caseId !== String(state.caseId) || message.generation !== state.caseGeneration ||
        message.instanceId !== feedbackInstances[key] || typeof message.open !== 'boolean') return;
      if (key === 'workspace' && feedbackModals[key] !== message.open) {
        // Keep the closed signal until a fresh dialog opens. A delayed
        // request from this same iframe must not create its own lifetime.
        if (!message.open) (panelImports ??= new AbortController()).abort();
        else {
          if (panelImports?.signal.aborted) panelImports = null;
          // A reply may have reached another page while this dialog was
          // closed. Reopening it can resume the deferred read, never the write.
          if (page === 'cases' && state.screenRefreshRequired && !state.firstScreen && !state.screenFailed) {
            const binding = caseContext();
            void refreshAll().catch(() => {
              if (page === 'cases' && isCurrentCase(binding)) toast('案件刷新未完成，请重新打开导入记录重试', 'err');
            });
          }
        }
      }
      feedbackModals[key] = message.open; applyFeedbackModal(); return;
    }
    if (message.type === 'feedback') {
      if (message.caseId !== String(state.caseId) || message.generation !== state.caseGeneration ||
        typeof message.instanceId !== 'string' || message.instanceId !== feedbackInstances[fromAnalysis ? 'analysis' : 'workspace'] ||
        fromAnalysis && !['analysis','download'].includes(message.event?.operation)) return;
      feedbackObserver?.receive(message.event, (fromAnalysis ? 'analysis:' : 'workspace:') + message.instanceId);
      return;
    }
    if (message.type==='ready') {
      const key = fromAnalysis ? 'analysis' : 'workspace';
      if (typeof message.instanceId === 'string' && /^[a-zA-Z0-9-]{12,80}$/.test(message.instanceId)) {
        const sender = fromAnalysis ? analysisFrame : frame;
        const child = sender.contentDocument;
        const prior = navigationSources[key];
        if (prior && (prior.id !== message.instanceId || !sameDocument(prior, sender))) {
          detachFeedbackInstance(key);
        }
        feedbackInstances[key] = message.instanceId;
        navigationSources[key] ??= { id: message.instanceId, window: event.source, child };
      }
      if(fromAnalysis) analysisLoaded=true; else loaded=true;
      sync(); flushImportOpen();
      const pending = handoff;
      if (pending && pending.to.contentWindow === event.source) {
        requestAnimationFrame(() => requestAnimationFrame(() => finishHandoff(pending)));
        // A minimised, locked or covered window paints no frames; the ready page must not stay covered.
        setTimeout(() => finishHandoff(pending), 300);
      }
      return;
    }
    if (message.type!=='request' || typeof message.requestId!=='string' || message.requestId.length>160 || handled.has(message.requestId)) return;
    // A WindowProxy survives reload. Pin the handshake and its document,
    // not whichever frame happens to be current when an await finishes.
    const switching = message.action === 'select-case' || message.action === 'open-canvas';
    const key = fromAnalysis ? 'analysis' : 'workspace', sender = fromAnalysis ? analysisFrame : frame;
    const source = switching ? navigationSources[key] : null;
    const sameSource = () => workbenchOpen && !window.closed && source && source === navigationSources[key]
      && sameDocument(source, sender);
    if (switching && (!sameSource() || (message.instanceId !== undefined && message.instanceId !== source.id))) return;
    const choosing = message.action === 'select-case';
    const owner = { source, switching };
    let original = switching && caseContext();
    // A case still opening settles on a canvas of its own; a case chosen meanwhile goes on from there.
    const opening = choosing && state.firstScreen;
    const ownsNavigation = () => busyOwner === owner && sameSource() && (!choosing || owner.choice === state.caseChoice);
    const canSwitch = () => ownsNavigation() && (isCurrentCase(original)
      || !!opening && isCurrentCase(original, false) && isCurrentCase(opening.context));
    // The last case chosen wins over a switch still under way. A write that holds the page is never displaced.
    const mayAcquire = () => !busyOwner || choosing && busyOwner.switching;
    // A choice made just before the page heard of the switch it had itself asked for still names the case before it.
    // No other old binding is accepted.
    const prior = choosing && busyOwner?.source === source ? busyOwner : null;
    const from = prior?.landed?.generation === state.caseGeneration ? prior.landed.from
      : prior?.target === String(state.caseId) ? prior.from : null;
    const bound = message.caseId === String(state.caseId) && message.generation === state.caseGeneration
      || !!from && message.caseId === String(from.caseId) && message.generation === from.generation
        && state.caseGeneration === from.generation + 1;
    const release = () => {
      if (busyOwner !== owner) return;
      busyOwner = null; sync();
    };
    const acquire = () => {
      if (!bound || !switching && (message.caseId!==String(state.caseId) || message.generation!==state.caseGeneration)) throw new Error('案件已变化，请重新操作');
      if (!mayAcquire()) throw new Error('正在切换案件，请稍后操作');
      if (busyOwner) busyOwner.superseded = true;
      if (choosing) {
        owner.choice = state.caseChoice = (state.caseChoice || 0) + 1;
        // Several choices may be on their way before the page hears of that one switch.
        owner.landed = from && { from, generation: state.caseGeneration };
        owner.from = original; owner.target = message.payload.caseId;
      }
      busyOwner = owner; sync();
    };
    const reply = (ok,error,details={}) => {
      if (switching && (!sameSource() || (ok && busyOwner !== owner))) return;
      // Not a failure to report: the user has since chosen another case.
      const superseded = !ok && switching && (owner.superseded || owner.choice !== undefined && owner.choice !== state.caseChoice);
      release();
      event.source?.postMessage({channel,version,type:'result',requestId:message.requestId,ok,...(error?{error}:{}),...(superseded?{superseded}:{}),...details},location.origin);
    };
    if (!bound) {reply(false,'案件已变化，请重新操作');return;}
    if (!['select-case','open-graph','open-canvas','track-cycle','case-action','account-action','import-acquire','import-release','data-changed','source-copy'].includes(message.action) || !message.payload || typeof message.payload!=='object') {reply(false,'不支持此操作');return;}
    if (fromAnalysis && !['select-case','open-graph','open-canvas','track-cycle','data-changed'].includes(message.action)) {reply(false,'不支持此分析操作');return;}
    handled.add(message.requestId);
    if (handled.size > 2048) handled.delete(handled.values().next().value);
    if (!mayAcquire()) { reply(false,'正在切换案件，请稍后操作'); return; }
    try {
      if (switching) {
        acquire();
        const startup = state.firstScreen?.startup;
        if (startup) {
          if (!await startup || !ownsNavigation() || !isCurrentCase(original, false)) throw new Error('工作台未就绪或已切换，请重新操作');
          // The opening settles on a canvas of its own (a scoped book, a link's, the one the case last showed) after
          // this request was made. The request is for the case, and goes on from the canvas the opening arrived at.
          original = caseContext();
        }
      }
      if (message.action==='source-copy') {
        const native=window.FundsDesktopSources, binding=caseContext(), payload=message.payload;
        if(!native || !feedbackInstances.workspace || message.instanceId!==feedbackInstances.workspace || typeof payload.sourceId!=='string' || !/^[a-f0-9]{12,32}$/.test(payload.sourceId) || !['open','reveal'].includes(payload.action)) throw new Error('文件操作不可用');
        const request={instanceId:message.instanceId,caseId:message.caseId,generation:message.generation,cancelled:false};
        sourceCopyRequests.set(message.requestId,request);
        try {
          const ok = () => !request.cancelled && event.source === frame.contentWindow &&
            request.instanceId === feedbackInstances.workspace;
          const answer = await sourceCopy(binding, payload, ok);
          if (ok()) reply(true,null,answer);
        } finally {sourceCopyRequests.delete(message.requestId);}
      } else if (message.action==='select-case') {
        if (typeof message.payload.caseId!=='string') throw new Error('案件标识无效');
        const rows = await refreshManagedCases(canSwitch);
        if (!canSwitch()) throw new Error('案件已变化，请重新操作');
        const target = rows.find(item=>String(item.id)===message.payload.caseId);
        if (!target) throw new Error('案件已不存在，请刷新案件列表');
        // Choosing the case that is still shown only calls off a switch that has not happened yet.
        if (String(target.id) !== String(state.caseId) && !await openManagedCase(target.id, caseContext(), { canSwitch, choice: owner.choice })) throw new Error('当前操作未完成，请处理后再切换');
        reply(true);
      } else if (message.action==='import-acquire') {
        const binding = caseContext();
        const reason = importBlocker(binding); if (reason) throw Object.assign(new Error(reason), importWaits(binding) ? { code: 'case_not_editable' } : {});
        if (page !== 'cases' || !loaded || panelImports?.signal.aborted || !message.instanceId || message.instanceId !== feedbackInstances.workspace) {
          throw new Error('导入窗口已变化，请重新打开');
        }
        panelImports ??= new AbortController();
        await window.FundsImportWorkflow.acquireExternal(binding, message.payload.importId, 'v1', panelImports.signal);
        sync(); reply(true);
      } else if (message.action==='import-release') {
        await window.FundsImportWorkflow.releaseExternal(caseContext(),message.payload.importId,message.payload.jobId,message.payload.rejected===true); sync(); reply(true);
      } else if (message.action==='data-changed') { await dataChanged(); reply(true);
      } else if (message.action==='track-cycle') {
        const binding=caseContext(), payload=message.payload;
        if(accountReason(binding) || accountActions?.blocked(binding)) throw new Error('当前写入或画布操作尚未结束，请先核对');
        if(typeof payload.name!=='string' || !payload.name.trim() || payload.name.length>60 || !Array.isArray(payload.flow_ids) || !payload.flow_ids.length || payload.flow_ids.some(id=>!/^\d+$/.test(String(id))) || !payload.snapshot || typeof payload.snapshot!=='object') throw new Error('分析画布参数无效');
        if(!await window.FundsImportWorkflow.canWrite(binding)) throw new Error('流水导入尚未结束，请先核对');
        if(!isCurrentCase(binding)) throw new Error('案件或画布已变化');
        acquire();
        const result=await window.FundsCanvasActions.withWrite(binding,async()=>{
          if(!isCurrentCase(binding)) throw new Error('案件或画布已变化');
          try {return await caseRequest('/api/canvases/from-flows',{method:'POST',...jsonOpts({case_id:binding.caseId,name:payload.name,flow_ids:payload.flow_ids,snapshot:payload.snapshot})});}
          catch(error){error.writeSent=true;throw error;}
        });
        await refreshCanvasList(state.canvasId);reply(true,null,{result});
      } else if (message.action==='open-canvas') {
        const binding=original, canvasId=message.payload.canvasId;
        const reason=accountReason(binding); if(reason || window.FundsCanvasActions?.blocked()) throw new Error(reason || '画布操作尚未确认，请先核对');
        if(typeof canvasId!=='string' || !/^[1-9]\d*$/.test(canvasId)) throw new Error('画布标识无效');
        if(window.FundsAccountActions?.blocked(binding) || !await window.FundsImportWorkflow.canWrite(binding)) throw new Error('当前写入尚未完成，请先核对');
        if(!canSwitch() || accountReason(binding) || window.FundsCanvasActions?.blocked()) throw new Error('案件或画布已变化，请重新打开');
        await loadCanvas(canvasId, { canSwitch, beforeActivate: () => show('home') });
        const target=caseContext();
        if(!ownsNavigation() || !isCurrentCase(binding,false) || target.canvasGeneration !== binding.canvasGeneration + 1 || String(target.canvasId)!==canvasId) throw new Error('画布已变化，请重新打开');
        await refreshCanvasList(target.canvasId);
        if(!ownsNavigation() || !isCurrentCase(target)) throw new Error('画布已变化，请重新打开');
        const flowId=message.payload.flowId;
        if(typeof flowId==='string' && /^[1-9]\d*$/.test(flowId)) { pendingFocusEdge=flowId; requestedCanvasId=state.canvasId; pendingGraphContext={...caseContext(),ready:false}; await applyPendingFocusEdge(); }
        if (!isCurrentCase(target)) throw new Error('画布已变化，请重新打开');
        reply(true);
      } else if (message.action==='open-graph') { show('home'); reply(true); }
      else if (message.action==='account-action') {
        const payload=message.payload, binding=caseContext();
        if (!accountActions) throw new Error('账户工作区未能初始化，请重新打开页面');
        if (payload.action==='mutate') await accountActions.mutate(payload.mutation,binding);
        else if (payload.action==='reconcile' && typeof payload.operationId==='string') await accountActions.reconcile(payload.operationId,binding);
        else if (payload.action==='main-accounts') {
          if (!window.FundsMainAccountsActions.open(document.querySelector('#navAccounts'))) throw new Error(accountReason(binding) || '主账号管理暂不可用');
        } else if (payload.action==='import-identity') {
          if (accountActions.blocked(binding)) throw new Error('账户操作尚未确认，请先核对');
          if (!window.FundsDataToolsActions.open('import',document.querySelector('#navAccounts'))) throw new Error(accountReason(binding) || '身份证对照表导入暂不可用');
        } else if (payload.action==='download-template') await window.FundsDataToolsActions.downloadTemplate();
        else if (payload.action==='view-flows' && typeof payload.account==='string' && payload.account.trim()) {
          const sourcePage=page, ownsQuery=window.FundsTableDrafts.captureQueryIntent();
          const value=await caseRequest('/api/account-registry/profile?'+new URLSearchParams({case_id:String(binding.caseId),account:payload.account}));
          if (!isCurrentCase(binding) || page!==sourcePage || !ownsQuery()
            || value.case_id!==String(binding.caseId) || value.account!==payload.account) throw new Error('案件或账户已变化，请重新选择');
          show('home',{tableQuery:'caller'});
          // The graph may have changed while the registry was open. Bind the
          // target once, after that read, unless the user has moved on.
          const returning=homeRefresh;
          if (!await returning || homeRefresh!==returning || page!=='home' || !isCurrentCase(binding) || !ownsQuery()) {
            throw new Error('画布或查询条件已变化，请重新选择');
          }
          const display=String(value.display_account || value.account_number || payload.account).trim();
          if (!await showAccountFlows(payload.account, display || payload.account)) throw new Error('目标账户的流水查询未完成');
        } else throw new Error('不支持此账户操作');
        sync();reply(true);
      } else {
        const action=message.payload.action;
        if (!['import','export','delete'].includes(action)) throw new Error('不支持此案件操作');
        if (page !== 'home' && action !== 'import') {
          const binding = caseContext(), actionPage = page;
          await refreshStats();
          if (!isCurrentCase(binding, false)) throw new Error('案件已变化，请重新操作');
          if (page !== actionPage) throw new Error('页面已变化，请重新操作');
          if (busyOwner) throw new Error('正在切换案件，请稍后操作');
        }
        caseWorkspace.open(document.querySelector('[data-nav-page="cases"]'));
        document.querySelector({import:'#btnImportCase',export:'#btnExportCase',delete:'#btnDelCase'}[action]).click();
        reply(true);
      }
    } catch(error) {reply(false,error?.message || '操作失败，请重试',{...(typeof error?.code==='string'?{code:error.code}:{}),...(typeof error?.operationId==='string'?{operationId:error.operationId}:{})});}
    finally {release();}
  });
  function invalidateCaseData() {
    resetTrialLedgerLookup(false);
    revision++;
    const change = {type:'data-changed',caseId:String(state.caseId),generation:state.caseGeneration};
    // The canvas import dialog lives in this document, outside the iframe bridge.
    window.dispatchEvent(new CustomEvent('funds:case-data-changed', { detail: change }));
    sync(); post(change);
    if(analysisLoaded) analysisFrame.contentWindow?.postMessage({channel,version,...change},location.origin);
  }
  async function dataChanged() {
    // A receipt retires the old home now, even if reading it again must
    // wait for the user to return. An in-progress opening owns its retry.
    // A receipt opened from history has no upload lease. It needs the
    // same complete read as an import queue before the next file can change.
    const refresh = page === 'home' || state.firstScreen || (page === 'cases' &&
      (feedbackModals.workspace || (panelImports && !panelImports.signal.aborted)));
    if (state.firstScreen) state.firstScreen.dirty = true;
    else if (refresh) state.screenRefreshRequired = true;
    else withdrawFirstScreen();
    invalidateCaseData();
    window.FundsUnifiedImport?.notifyChange?.(caseContext());
    if (refresh) await refreshAll();
  }
  function registerPage(name, {element, shown}) {
    if (['home','cases','accounts','analysis'].includes(name) || extraPages.has(name) || !(element instanceof HTMLElement)) throw Error('Invalid page');
    element.hidden = page !== name; extraPages.set(name, {element, shown});
    return () => { if (page === name) show('home'); extraPages.delete(name); };
  }
  window.FundsAppNavigation=Object.freeze({show,sync,dataChanged,invalidateCaseData,panelAccess,registerPage,get page(){return page},
    async showHomeAndWait(){show('home');await homeRefresh;return page==='home'},importBlocker,importWaits,
    receiveImportFeedback:(context,event)=>String(context.caseId)===String(state.caseId)&&context.generation===state.caseGeneration
      ? feedbackObserver?.receive(event,'canvas-import') ?? false : false,
    accountsChanged:()=>{sync();post({type:'accounts-changed',caseId:String(state.caseId),generation:state.caseGeneration});}});
  window.addEventListener('DOMContentLoaded',()=>{
    syncFeedback();
    for (const item of document.querySelectorAll('[data-nav-page]')) item.onclick=()=>show(item.dataset.navPage);
    document.querySelector('#fAccount').addEventListener('input',event=>{delete event.currentTarget.dataset.exactAccount;});
    document.querySelector('#navAnalysis').onclick=()=>show('analysis');
    for(const link of document.querySelectorAll('#analysisLink,[data-analysis-algorithm]')) link.addEventListener('click',event=>{
      if(event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      const algorithm=link.dataset.analysisAlgorithm;
      pendingAlgorithm = algorithm && state.caseId ? {type:'algorithm',algorithm,caseId:String(state.caseId),generation:state.caseGeneration,revision} : null;
      show('analysis');
    });
    document.querySelector('#navSettings').onclick=()=>window.FundsAppearance?.openSettings();
    if (window.FundsDesktopPreferences) document.querySelector('#browserCaption').hidden=true;
    // A page chosen on the rail before this script loaded (early-navigation.js) is the one to open.
    const requested=window.FundsEarlyNavigation?.take() ?? new URL(location.href).searchParams.get('page');
    show(['cases','accounts','analysis'].includes(requested)?requested:'home');
  });
})();
