/* 资金追踪分析系统 — 前端逻辑 */
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const preferenceStorage = window.FundsDesktopPreferences || localStorage;
/* 每案上次打开的画布，只记两个 ID。重启后回到那张；画布已不在就回默认画布。 */
const CANVAS_MEMORY = /^[1-9]\d{0,18}:[1-9]\d{0,18}(?:,[1-9]\d{0,18}:[1-9]\d{0,18}){0,15}$/;
function rememberedCanvases() {
  let raw = '';
  try { raw = preferenceStorage.getItem('fund_last_canvas') || ''; } catch (_) { /* Nothing is remembered. */ }
  return CANVAS_MEMORY.test(raw) && raw.length <= 256 ? raw.split(',').map(entry => entry.split(':')) : [];
}
function rememberedCanvas(caseId) {
  const entry = rememberedCanvases().findLast(([owner]) => owner === String(caseId));
  return entry ? Number(entry[1]) : 0;
}
function rememberCanvas(caseId, canvasId) {
  const owner = String(caseId), id = String(canvasId || 0), known = rememberedCanvases();
  if (!/^[1-9]\d{0,18}$/.test(owner)) return;
  const kept = known.filter(entry => entry[0] !== owner);
  if (/^[1-9]\d{0,18}$/.test(id)) kept.push([owner, id]);
  let text = '';
  for (let from = Math.max(0, kept.length - 16); from <= kept.length; from++) {
    text = kept.slice(from).map(entry => entry.join(':')).join(',');
    if (text.length <= 256) break;
  }
  if (text === known.map(entry => entry.join(':')).join(',')) return;
  try { if (text) preferenceStorage.setItem('fund_last_canvas', text); else preferenceStorage.removeItem('fund_last_canvas'); }
  catch (_) { /* The canvas opens all the same. */ }
}
window.FundsCanvasMemory = Object.freeze({ last: rememberedCanvas, remember: rememberCanvas });
let linkedCanvas = false;
let cancelGraphImageExport = null;
let exportWorkspace = null;
window.FundsRecordLocate = locateFlowRecord;
let caseWorkspace = null;
let dataToolsWorkspace = null;
let mainAccountsWorkspace = null;
let neighborhoodWorkspace = null;
let nodeFinderWorkspace = null;
let activeGraphFocus = null;
let graphLocateFeedback = null;
let minimapNavigation = null;
let minimapExpanded = false;
let minimapColors;
let activeMinimapNavigation = null;

const state = {
  caseId: null,
  caseGeneration: 0,
  cases: [],
  stats: {},
  tracked: new Set(),
  positions: {},
  graph: null,
  graphResizeObserver: null,
  graphResizeHandler: null,
  graphCamera: null,
  graphDisposers: [],
  graphSelection: null,
  minimap: null,
  graphInited: false,
  graphLoading: false,
  lastGraph: { nodes: [], edges: [], tracked_ids: [] },
  layout: 'auto',
  layoutDirection: 'LR',   // 资金阅读方向：LR 从左到右，TB 从上到下
  edgeLabels: new Set(['money']),
  edgeLabelPos: {},   // 边标签沿线位置 { 'source=>target': t(0~1) }
  edgeType: preferenceStorage.getItem('fund_edge_type') || 'quadratic',   // line/polyline/quadratic
  edgeSnapshotLabels: {},
  edgeTypes: {},   // 每条边已保存的线型；全局线型操作会清除此覆盖
  edgeBendPos: {},    // 折线折点 { 'source=>target': [{x,y}] }
  mainAccounts: new Set(),
  focusNodes: new Map(),   // 重点展示 { 账号: 放大倍数 1.1~4 }
  showIds: preferenceStorage.getItem('fund_show_ids') !== '0',   // 画布显示身份证号（默认开）
  showPhotos: preferenceStorage.getItem('fund_show_photos') !== '0',   // 画布显示节点照片（默认开）
  forceRebuild: false,   // 照片上传/清除/开关后整图重建（G6 对已有节点改 type 渲染不可靠）
  forceFit: true,   // 案件切换/清空后需要重新适应画布；平时上图不改变用户视图
  canvasId: 0,   // 当前画布 id（0 = 默认画布；每张画布有独立的追踪集合）
  canvasGeneration: 0,
  canvasName: '',
  graphView: newGraphView(),
  presentation: newGraphPresentation(),
  search: { page: 1, total: 0, size: 50 },
  ctx: null,   // 当前上下文查询 {flowId, side, x, data}
  imp: null,   // 导入预览状态
};

/* ---------------- 基础工具 ---------------- */
function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
const fmtMoney = v => FundsMoney.format(v, '');
const fmtMoney2 = fmtMoney;
const fmtShort = fmtMoney; // Monetary graph labels retain every cent, including large values.
const fmtCount = v => FundsMoney.count(v);
const moneyLabel = (value, currency) => FundsMoney.currency(value, currency);
const totalLabel = (totals, fallback, currency) => FundsMoney.totals(totals, fallback, currency);
function moneyHtml(value, currency) { return esc(moneyLabel(value, currency)); }
function totalsHtml(totals, fallback, currency) { return esc(totalLabel(totals, fallback, currency)).replace(/\n/g, '<br>'); }
function fundsCount(_funds, fallback) {
  if (fallback == null) return '—';
  return `${fmtCount(fallback)} 笔`;
}
function fundsTotal(funds, totals, fallback, currency) { return totalLabel(totals, fallback, currency); }
function fundsTotalHtml(funds, totals, fallback, currency) { return esc(fundsTotal(funds, totals, fallback, currency)).replace(/\n/g, '<br>'); }
// What of an account's sum is certain, then what an open question may take away: both as the service states them.
function certainHtml(certainty, count, totals, fallback) {
  const {state: settled = 'settled', confirmed, open} = certainty || {}, sure = !!(confirmed && (open?.cnt || open?.amount_totals?.length));
  return {count: fundsCount(null, sure ? confirmed.cnt : count),
    total: fundsTotalHtml(null, sure ? confirmed.amount_totals : totals, sure ? undefined : fallback),
    open: settled !== 'settled' && count ? '<small class="open-part">待重新核对</small>'
      : sure ? `<small class="open-part">${open.cnt ? '待认定 ' + esc(fundsCount(null, open.cnt)) : '金额待认定'}${open.amount_totals.length ? `<br>${fundsTotalHtml(null, open.amount_totals)}` : ''}</small>` : ''};
}
function fmtTime(s) { return s ? String(s).replace('T', ' ') : ''; }   // 保留来源小数秒
// 一笔的交易时间。没有时区的零点只证明到日（FundsTime.day，与 time_precision.day_only 同一口径）。
const CLOCK_UNPROVED = '时刻未证';
// The summary, then what the original writes in a remark column of its own (备注：…).
const flowSummary = row => [row.summary, row.source_remarks].filter(Boolean).join('；');
function fmtTradeTime(row) { const day = FundsTime.day(row); return day ? `${day} ${CLOCK_UNPROVED}` : fmtTime(row?.trade_time); }
// 操作时间（非交易时间）：服务按 UTC 记的，按本机时区显示。
function fmtLocalStamp(utc, seconds = true) {
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/.exec(String(utc || ''));
  if (!m) return String(utc || '');
  const at = new Date(Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0))), two = n => String(n).padStart(2, '0');
  return `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())} ${two(at.getHours())}:${two(at.getMinutes())}${seconds ? ':' + two(at.getSeconds()) : ''}`;
}

function toast(msg, type = 'ok', scope = caseContext()) {
  if (scope && !isCurrentCase(scope, scope.canvasId !== undefined)) return false;
  return window.FundsFeedback?.notify({ scope, severity: ({ ok: 'success', err: 'error', warn: 'warning', info: 'info' })[type] || 'info',
    title: String(msg), dedupeKey: String(type) + ':' + String(msg) });
}

async function api(path, { stopOnDenial = false, ...opts } = {}) {
  // Transport never chooses a presentation. The owning operation may retry or
  // show an inline error; uncaught errors retain their original binding.
  const scope = caseContext();
  let res;
  try { res = await fetch(path, opts); }
  catch (error) { if (error && typeof error === 'object') error.feedbackScope = scope; throw error; }
  try {
    if (!res.ok) {
      // A live review has to retire its ticket as soon as the server
      // denies access. Its response body can stall or be incomplete.
      if (stopOnDenial && (res.status === 401 || res.status === 403)) {
        void res.body?.cancel().catch(() => {});
        throw Object.assign(new Error('核对授权已失效'), { status: res.status });
      }
      let msg = await res.text();
      // Legacy routes answer {detail}; v1 routes answer {error:{message}}. A JSON
      // body with neither is never shown raw.
      let code;
      try { const body = JSON.parse(msg); code = body?.error?.code; msg = body?.detail || body?.error?.message || '请求失败，请稍后重试'; } catch (e) { /* 纯文本 */ }
      throw Object.assign(new Error(String(msg)), { status: res.status, feedbackScope: scope,
        canvasError: res.headers?.get?.('X-FundsTrace-Canvas-Error'),
        // The case is being calculated anew: nothing asked about has changed, and the same can be asked again.
        waits: code === 'case_waits' || res.headers?.get?.('X-FundsTrace-Case') === 'waits' });
    }
    const ct = res.headers.get('content-type') || '';
    if (ct.split(';',1)[0] === 'application/x-ndjson') return res;
    return ct.includes('json') ? await res.json() : res;
  } catch (error) {
    if (error && typeof error === 'object') {
      error.feedbackScope = scope;
      if (!res.ok) error.status = res.status;
    }
    throw error;
  }
}
const jsonOpts = body => ({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

function caseContext() {
  return { caseId: state.caseId, canvasId: state.canvasId, generation: state.caseGeneration, canvasGeneration: state.canvasGeneration };
}
function isCurrentCase(context, canvas = true) {
  return context.caseId === state.caseId && context.generation === state.caseGeneration
    && (!canvas || (context.canvasId === state.canvasId && context.canvasGeneration === state.canvasGeneration));
}
function bindFeedback() {
  const context = caseContext();
  window.FundsFeedback?.setModalBlocked?.(false);
  window.FundsFeedback?.bind(context);
  if (typeof window.dispatchEvent === 'function' && typeof CustomEvent === 'function') window.dispatchEvent(new CustomEvent('funds:feedback-binding', { detail: context }));
}
function operationFeedbackChanged() {
  if (typeof window.dispatchEvent === 'function' && typeof CustomEvent === 'function') window.dispatchEvent(new CustomEvent('funds:operation-state', { detail: null }));
}
async function confirmFeedback({ title, message, accept = '确认', danger = false, scope = caseContext() }) {
  if (!isCurrentCase(scope)) return false;
  const result = window.FundsFeedbackDialogs
    ? await window.FundsFeedbackDialogs.confirm({ title, message, accept, danger, scope })
    : await confirm(message);
  return result === true && isCurrentCase(scope);
}
window.addEventListener('unhandledrejection', event => {
  const error = event.reason;
  if (error?.name === 'AbortError' || !error?.feedbackScope || !isCurrentCase(error.feedbackScope)) return;
  toast(error.message || '当前操作未完成，请重试读取或查看详情。', 'err', error.feedbackScope);
});
function selectCase(caseId) {
  state.graphView?.edgeGesture?.cancel();
  state.graphSelection?.cancelMove?.();
  if (state.ctx) closeContext();
  revokePendingGraphTarget();
  window.FundsMainAccountsActions?.revoke();
  window.FundsDataToolsActions?.revoke();
  window.FundsCanvasActions?.revoke();
  exportWorkspace?.revoke();
  caseWorkspace?.revoke();
  resetNodeWorkspace();
  cancelGraphLayout();
  state.caseId = Number(caseId);
  state.caseGeneration += 1;
  state.canvasId = 0;
  state.canvasName = '';
  state.layout = 'auto'; state.layoutDirection = 'LR';
  state.canvasGeneration += 1;
  bindFeedback();
  resetGraphView();
  state.presentation = newGraphPresentation();
  revokePhotoCrop(true);
  state.positions = {};
  state.edgeLabelPos = {};
  state.edgeBendPos = {}; state.edgeTypes = {}; syncEdgeTypeControl();
  state.edgeSnapshotLabels = {};
  state.ctx = null;
  state.imp = null;
  state.tracked = new Set();
  state.lastGraph = { nodes: [], edges: [], tracked_ids: [] };
  state.graphLoading = true;
  state.mainAccounts = new Set();
  state.focusNodes = new Map();
  state.stats = {};
  state.search.page = 1;
  state.forceFit = true;
  closeDrawer();
  $('#ctxModal').style.display = 'none';
  window.FundsUnifiedImport?.revoke();
  $('#flowTbody').innerHTML = '';
  resetBatchView();
  $('#canvasSel').innerHTML = '<option value="0">默认画布</option>';
  $('#canvasSel').value = '0';
  $('#flowCkAll').checked = false;
  $('#flowCkAll').indeterminate = false;
  syncFlowCkCount();
  $('#caseSelect').value = String(state.caseId);
  if (state.graph) { state.graph.clear(); state.graphInited = false; }
  preferenceStorage.setItem('fund_case', state.caseId);
  const url = new URL(window.location.href);
  url.searchParams.set('case_id', String(state.caseId));
  window.history.replaceState(null, '', url);
  $('#analysisLink').href = `/analysis?case_id=${encodeURIComponent(state.caseId)}`;
  updateHeader();
  void window.FundsUnifiedImport?.noticeReread?.(caseContext());
}

/* ---------------- 初始化 ---------------- */
/* ---------------- 全站水印（FundsTrace） ---------------- */
function initWatermark() {
  if (document.querySelector('#watermark')) return;
  const txt = 'FundsTrace';
  const wm = document.createElement('div');
  wm.id = 'watermark';
  // Canvas 平铺：旋转 -28°，透明度低不影响阅读
  const cell = document.createElement('canvas');
  cell.width = 340; cell.height = 220;
  const g = cell.getContext('2d');
  const paintCell = () => {
    // Resetting the canvas also resets its transform; repeated previews cannot accumulate rotation.
    cell.width = 340;
    g.translate(170, 110); g.rotate(-28 * Math.PI / 180);
    g.font = '15px "Microsoft YaHei", sans-serif';
    g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillStyle = graphTheme() === 'light' ? 'rgba(17, 17, 17, 0.055)' : 'rgba(255, 255, 255, 0.055)';
    g.fillText(txt, 0, 0);
    g.font = '10px "Microsoft YaHei", sans-serif';
    g.fillText(new Date().toLocaleDateString('zh-CN'), 0, 18);
  };
  paintCell();
  window.addEventListener('funds-appearance-change', () => {
    paintCell(); wm.style.backgroundImage = `url(${cell.toDataURL()})`;
  });
  wm.style.cssText = `position:fixed;inset:0;z-index:9999;pointer-events:none;` +
    `background-image:url(${cell.toDataURL()});background-repeat:repeat;`;
  document.body.appendChild(wm);
  // 防误删：被移除或隐藏时自动重建
  const guard = new MutationObserver(() => {
    const el = document.querySelector('#watermark');
    if (!el || el.style.display === 'none' || el.style.visibility === 'hidden') {
      if (el) el.remove();
      document.body.appendChild(wm);
    }
  });
  guard.observe(document.body, { childList: true, subtree: false });
  const guardStyle = new MutationObserver(() => {
    if (wm.style.display === 'none' || wm.style.visibility === 'hidden' || wm.style.opacity === '0') {
      wm.style.cssText = `position:fixed;inset:0;z-index:9999;pointer-events:none;` +
        `background-image:url(${cell.toDataURL()});background-repeat:repeat;`;
    }
  });
  guardStyle.observe(wm, { attributes: true });
}

window.addEventListener('DOMContentLoaded', async () => {
  // The workbench registers its files page with app-navigation.js, which
  // is parsed after this script. A cached loader can otherwise arrive first.
  if (window.FundsAgentWorkbench) void import('/__agent/loader.js');
  const startup = Promise.withResolvers();
  let opening;
  try {
    initWatermark();
    bindUI();
    bindTrialLedgerLookup();
    installNeighborhood();
    installNodeFinder();
    initGraph();
    installAnnotationDialog();
    // Only this opening can signal the desktop. A successful named-canvas
    // activation hands back its own binding; never adopt a later one by ID.
    let startupContext = await loadCases();
    function checkOpening(requireGraph = false) {
      if (!startupContext || !isCurrentCase(startupContext)) throw new Error('启动期间案件或画布已切换');
      if (requireGraph && state.graphLoading) throw new Error('初始图谱尚未载入');
    }
    checkOpening();
    // During canvas resolution the opening still owns the saved display and
    // filters. Coalesce a data notification until that binding is known.
    // A reload or direct workspace link can expose navigation before the
    // desktop signal. Only this document's opening holds those requests.
    opening = state.firstScreen = { context: startupContext, dirty: false, startup: startup.promise };
    const scopedCanvas = state.cases.find(entry => entry.id === state.caseId)?.scoped_canvas_id;
    // The scoped book takes precedence over a link. Resolve its selector
    // before the snapshot too, so a retry never shows the default label.
    if (scopedCanvas > 0) pendingCanvasId = scopedCanvas;
    // Neither a book nor a link names a canvas or a flow: the case reopens on the canvas it last showed, if that is still there.
    // It is a convenience, never a destination: it is forgotten until this opening completes, so a canvas that cannot be
    // read is tried once, and the opening goes on with the default canvas as if nothing had been remembered.
    const resumed = !pendingCanvasId && !pendingFocusEdge && !linkedCanvas ? window.FundsCanvasMemory?.last(state.caseId) || 0 : 0;
    if (resumed) window.FundsCanvasMemory.remember(state.caseId, 0);
    opening.requestedCanvas = pendingCanvasId;
    void window.FundsImportWorkflow?.restore();
    await refreshStats();
    checkOpening();
    let namedLink = opening.requestedCanvas > 0;
    if (namedLink) startupContext = await refreshCanvasList(null, { openRequested: true, openingCase: true });
    else if (resumed) {
      const owner = startupContext;
      pendingCanvasId = resumed;
      try {
        startupContext = await refreshCanvasList(null, { openRequested: true, openingCase: true, optional: true });
        namedLink = state.canvasId === resumed;
      } catch (error) {
        pendingCanvasId = 0;
        if (state.firstScreen !== opening || !isCurrentCase(owner, false)) throw error;
        if (state.canvasId) activateCanvas(0, { openingCase: true });
        $('#canvasSel').value = '0'; state.canvasName = '';
        startupContext = opening.context = caseContext();
      }
    }
    checkOpening();
    if (scopedCanvas > 0 && state.canvasId !== scopedCanvas) throw new Error('指定画布不存在');
    if (!state.canvasId) {
      await loadGraph(true, startupContext, { tableQuery: 'caller' });
    }
    checkOpening(true);
    try {
      await applyPendingFocusEdge();
    } catch (error) {
      // A failed camera restore may still leave a valid, readable first page.
      try {
        if (isCurrentCase(startupContext) && !state.graphLoading) {
          opening.keepPage = await doSearch(1, { refresh: true });
        }
      } finally { throw error; }
    }
    checkOpening(true);
    if (!namedLink) {
      await refreshCanvasList(null);
      checkOpening(true);
    }
    opening.context = startupContext;
    await settleFirstScreen(opening, namedLink && state.canvasId ? state.search.page || 1 : 1);
    checkOpening(true);
    window.FundsCanvasMemory?.remember(state.caseId, state.canvasId);
    delete state.firstScreen;
    syncScreenAccess();
    window.fundsWorkbenchReady = true;
    window.dispatchEvent(new CustomEvent('funds-trace:workbench', { detail: 'ready' }));
    startup.resolve(true);
  } catch (error) {
    startup.resolve(false);
    if (state.firstScreen === opening) delete state.firstScreen;
    if (opening && isCurrentCase(opening.context)) {
      // Statistics or the list can fail before loadCanvas claims the binding.
      // Keep the destination, never a default graph or a grant to edit it.
      if (opening.requestedCanvas > 0 && !state.canvasId) {
        pendingCanvasId = 0;
        activateCanvas(opening.requestedCanvas, { openingCase: true });
        state.pendingCanvasRestore = { context: caseContext(), needsList: true };
        $('#canvasSel').value = String(opening.requestedCanvas);
      }
      // A failed desktop opening cannot become an editable session through
      // a late refresh or a table retry. Only a new binding can grant that.
      state.screenFailed = true;
      if (!opening.keepPage) withdrawFirstScreen(error);
      syncScreenAccess();
    }
    window.dispatchEvent(new CustomEvent('funds-trace:workbench', { detail: 'failed' }));
    throw error;
  }
});

function withdrawFirstScreen(error) {
  revokeCanvasOutputs();
  if (state.ctx && !state.ctx.closed) closeContext();
  // A failed refresh can be retried, but an incomplete graph must never
  // authorize an edit or be paired with a replacement table on its own.
  state.screenRefreshRequired = true;
  state.statsRequest = null;
  window.FundsTableDrafts.withdrawOpening(error);
  if (!state.lastGraph) return;
  state.graphLoading = true;
  window.FundsCanvasEditor?.membership?.withdraw?.();
  revokeGraphReads();
  cancelGraphLayout();
  closeDrawer();
  // The accounts stay named: when the screen is read again, those did not leave the canvas and come back.
  state.lastGraph = { nodes: [], edges: [], tracked_ids: [], resolution_revision: state.lastGraph.resolution_revision,
    withdrawn: state.lastGraph.withdrawn || state.lastGraph.nodes.map(node => node.account) };
  state.tracked = new Set(); state.mainAccounts = new Set(); state.focusNodes = new Map();
  state.stats = {};
  resetGraphView();
  state.graph?.clear(); state.graphInited = false;
  window.FundsInvestigation?.sync?.();
  updateHeader();
}

function revokeCanvasOutputs() {
  window.FundsCanvasActions?.revokeDelete?.();
  window.FundsCanvasEditor?.revokeClear?.();
  if (typeof exportWorkspace !== 'undefined') exportWorkspace?.revoke();
}

// Only a required, current screen read can revoke the binding. Optional
// endpoints (for example reread status in a restricted book) may deny access.
function rejectedScreenRead(error, context) {
  if (![403, 404].includes(error?.status) || !isCurrentCase(context)) return false;
  retireScreen(error, context);
  return true;
}

function retireScreen(error, context, { missing = false } = {}) {
  if (missing || !state.firstScreen) {
    // Retire captured callbacks, including a late graph or page for this ID.
    state.graphLoading = true;
    activateCanvas(context.canvasId);
    if (context.canvasId) state.pendingCanvasRestore = { context: caseContext(), needsList: true };
  }
  state.screenFailed = true;
  withdrawFirstScreen(error);
  resetBatchView();
  window.FundsCanvasActions?.revoke();
  window.FundsAppNavigation?.invalidateCaseData?.();
  syncScreenAccess();
}

async function reconcileReread(context, watching, speculative = false) {
  // Status and cross-window messages are hints only. Compare the service's
  // revision with this window's own binding before replacing its screen.
  const binding = caseContext();
  if (!watching() || (state.screenFailed && state.graphLoading)) return;
  let stats;
  try { stats = await api(`/api/stats?case_id=${context.caseId}`); }
  catch (error) {
    if (watching() && rejectedScreenRead(error, binding)) return;
  }
  if (!isCurrentCase(binding) || !watching() || (state.screenFailed && state.graphLoading)) return;
  const revision = stats?.analysis_revision;
  // An unavailable optional status check alone cannot disprove the
  // readable committed screen, or block its initial publication.
  if (speculative && !revision) return;
  if (revision && revision === state.stats?.analysis_revision
      && (state.graphLoading || revision === state.lastGraph.analysis_revision)) return;
  resetBatchView({ refresh: true });
  window.FundsAppNavigation?.invalidateCaseData?.();
  await refreshChangedScreen({ retry: true, verifiedStats: revision ? stats : null });
}

// P5 completion, or a page from a different snapshot. Use the same bounded
// graph/table/projection read after ready, without a second desktop signal.
async function refreshChangedScreen({ retry = false, verifiedStats = null } = {}) {
  if (state.screenFailed && !retry) return false;
  const active = state.firstScreen;
  if (active && isCurrentCase(active.context)) {
    if (!active.refresh) {
      active.dirty = true;
      if (window.FundsUnifiedImport?.pendingWithdrawal?.()) withdrawFirstScreen();
      return false;
    }
    // The opener owns settlement and reporting, including failed reloads.
    active.refresh();
    return false;
  }
  const context = caseContext();
  if (window.FundsUnifiedImport?.pendingWithdrawal?.(context)) {
    withdrawFirstScreen();
    syncScreenAccess();
    return false;
  }
  const screen = state.firstScreen = { context, dirty: true, verifiedStats };
  try {
    await settleFirstScreen(screen, state.search.page || 1);
    return isCurrentCase(context);
  } catch (error) {
    if (isCurrentCase(context)) withdrawFirstScreen(error);
    return false;
  } finally {
    if (state.firstScreen === screen) {
      delete state.firstScreen;
      syncScreenAccess();
    }
  }
}

// A completion notification can replace the first table read, or arrive while
// its graph is waiting for a time window and the visible subset. Wake the
// opener immediately, even if an obsolete transport never answers.
async function settleFirstScreen(opening, page) {
  const { context } = opening;
  let current, retries = 0;
  const stopped = Promise.withResolvers();
  opening.cancel = stopped.resolve;
  const timer = setTimeout(() => stopped.resolve({ error: new Error('首屏读取超时') }), 120000);
  function follow(task) {
    current?.replaced.resolve();
    opening.dirty = false;
    const read = current = { task, replaced: Promise.withResolvers() };
    // Observe each rejection at registration, including a late failure from
    // an obsolete refresh. Only the current read can decide the opening.
    read.done = task.then(async loaded => {
      if (read !== current || !isCurrentCase(context)) return;
      if (!loaded) {
        if (opening.dirty) return;
        opening.queryFailed = true;
        throw new Error('首屏流水查询未完成');
      }
      await window.FundsInvestigation?.waitForOpeningProjection();
    }).catch(error => ({ error }));
    return task;
  }
  opening.follow = follow;
  opening.refresh = (retry = true) => {
    withdrawFirstScreen();
    const read = async () => {
      if (window.FundsUnifiedImport?.pendingWithdrawal?.(context)) throw new Error('撤回结果待核对');
      await refreshStats();
      if (!isCurrentCase(context) || current?.task !== task) return false;
      const saved = state.pendingCanvasRestore;
      if (saved && isCurrentCase(saved.context)) {
        if (saved.needsList) {
          await refreshCanvasList(context.canvasId, { requireTarget: true });
          if (!isCurrentCase(context) || current?.task !== task || state.pendingCanvasRestore !== saved) return false;
        }
        const snapshot = saved.snapshot ?? await readCanvasSnapshot(context);
        if (!isCurrentCase(context) || current?.task !== task) return false;
        await loadOpeningGraph(context, snapshot, { tableQuery: 'caller' });
        if (!isCurrentCase(context) || current?.task !== task || state.graphLoading) return false;
        window.FundsWorkspaceSession?.restore();
        page = state.search.page || 1;
      } else {
        await loadGraph(retry, context, { tableQuery: 'caller' });
        if (!isCurrentCase(context) || current?.task !== task || state.graphLoading) return false;
      }
      return doSearch(page, { refresh: true });
    };
    const task = follow(read());
    return task;
  };
  try {
    if (opening.dirty) opening.refresh();
    else doSearch(page, { refresh: true });
    for (;;) {
      const read = current;
      const result = await Promise.race([read.done, read.replaced.promise, stopped.promise]);
      if (!isCurrentCase(context)) throw new Error('启动期间案件或画布已切换');
      if (read !== current) continue;
      if (result?.error && !result.error.screenChanged) throw result.error;
      if (!result && !opening.dirty && window.FundsTableDrafts.openingCurrent()) {
        if (window.FundsUnifiedImport?.pendingWithdrawal?.(context)) throw new Error('撤回结果待核对');
        delete state.screenRefreshRequired;
        return;
      }
      if (++retries > 2) throw new Error('首屏数据持续变化，请重新打开');
      opening.refresh();
    }
  } finally {
    current = null;
    clearTimeout(timer);
  }
}

function syncScreenAccess() {
  window.FundsCanvasEditor?.membership?.syncAvailability?.();
  window.FundsAppNavigation?.sync?.();
  if (typeof batchView !== 'undefined' && batchView.bound) setBatchBusy();
}

async function refreshAll({ tableQuery = 'refresh' } = {}) {
  if (window.FundsUnifiedImport?.pendingWithdrawal?.()) return refreshChangedScreen({ retry: true });
  if (state.screenFailed) {
    if (!state.graphLoading && !state.firstScreen && tableQuery !== 'caller') await refreshChangedScreen({ retry: true });
    return;
  }
  const context = caseContext();
  const opening = state.firstScreen;
  if (tableQuery !== 'caller' && opening && isCurrentCase(opening.context)) {
    if (!opening.refresh) { opening.dirty = true; return; }
    await opening.refresh();
    if (isCurrentCase(context) && !state.graphLoading) await loadBatches();
    return;
  }
  // A known change while away from home retires all four views together.
  // A newly observed revision in refreshStats takes the same path.
  if (state.screenRefreshRequired) {
    if (!await refreshChangedScreen({ retry: true })) throw new Error('画布刷新未完成');
  } else if (!await refreshStats()) {
    if (!isCurrentCase(context) || state.firstScreen !== opening) return;
    await loadGraph(true, context, { tableQuery: 'caller' });
    if (!isCurrentCase(context) || state.firstScreen !== opening) return;
    // A commit may land between the two requests. Do not leave this
    // graph editable if the next page fails instead of detecting the race.
    if (state.lastGraph?.analysis_revision && state.lastGraph.analysis_revision !== state.stats?.analysis_revision) {
      if (!await refreshChangedScreen()) throw new Error('画布刷新未完成');
    } else if (tableQuery !== 'caller') await doSearch(state.search.page || 1, { refresh: true });
  }
  if (!isCurrentCase(context)) return;
  await loadBatches();
}

/* ---------------- 线标注（多选） ---------------- */
function initEdgeLabels() {
  let arr = null;
  try {
    const raw = preferenceStorage.getItem('fund_edge_labels');
    if (raw) arr = JSON.parse(raw);
    else {
      const legacy = preferenceStorage.getItem('fund_edge_label');  // 旧版单选值迁移
      if (legacy) arr = legacy === 'all' ? ['money', 'time', 'summary'] : [legacy];
    }
  } catch (e) { arr = null; }
  if (!Array.isArray(arr)) arr = ['money'];
  state.edgeLabels = new Set(arr.filter(x => ['money', 'time', 'summary', 'currency'].includes(x)));
  if (arr.length && !state.edgeLabels.size) state.edgeLabels.add('money');
}

function saveEdgeLabels() {
  preferenceStorage.setItem('fund_edge_labels', JSON.stringify([...state.edgeLabels]));
  preferenceStorage.removeItem('fund_edge_label');  // 清掉旧版键
}

/* ---------------- 案件 ---------------- */
/* 一次性画布目标：分析页等入口用 ?canvas_id=... 打开指定画布，避免落回默认画布。 */
let pendingCanvasId = 0;
/* 一次性聚焦目标：?focus_edge=<流水 id> 在出图后立刻选中该笔资金流向。 */
let pendingFocusEdge = 0;
/* URL 请求的目标画布；聚焦必须等它真的激活，否则会选中默认画布里的同名流水。 */
let requestedCanvasId = 0;
let pendingGraphContext = null;
function revokePendingGraphTarget() {
  pendingCanvasId = requestedCanvasId = pendingFocusEdge = 0; pendingGraphContext = null;
  const url = new URL(window.location.href);
  url.searchParams.delete('canvas_id'); url.searchParams.delete('focus_edge');
  window.history.replaceState(null, '', url);
}
async function loadCases() {
  const context = caseContext();
  const cases = await api('/api/cases');
  if (!isCurrentCase(context)) return;
  state.cases = cases;
  const sel = $('#caseSelect');
  sel.innerHTML = state.cases.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
  const params = new URLSearchParams(window.location.search);
  const requested = params.get('case_id');
  const canvasId = Number(params.get('canvas_id') || 0) || 0;
  linkedCanvas = params.has('canvas_id');
  const focusEdge = /^[1-9]\d*$/.test(params.get('focus_edge') || '') ? params.get('focus_edge') : 0;
  const saved = requested || preferenceStorage.getItem('fund_case');
  selectCase((saved && state.cases.some(c => c.id == saved)) ? Number(saved) : state.cases[0].id);
  // A missing requested case cannot grant its canvas/focus target to a fallback.
  if (!requested || String(state.caseId) === requested) {
    pendingCanvasId = requestedCanvasId = canvasId; pendingFocusEdge = focusEdge;
    if (canvasId || focusEdge) pendingGraphContext = { ...caseContext(), ready: false };
  }
  return caseContext();
}

/* 出图后把第一笔资金流向选中并拉进视野：不改追踪事实，只动选择与相机。 */
async function applyPendingFocusEdge() {
  const flowId = pendingFocusEdge;
  const context = pendingGraphContext;
  if (!flowId || !context || !isCurrentCase(context, false) || !state.graph || !state.caseId || state.graphLoading) return false;
  // 还停在默认画布（目标画布尚未激活）时先不消费聚焦请求。
  if (requestedCanvasId && state.canvasId !== requestedCanvasId) return false;
  context.ready = true;
  // Initial layout owns the final coordinates. Its completion retries this
  // pending focus instead of allowing its camera fit to overwrite the target.
  if (layoutJob) return false;
  // 用接口返回的图谱数据定位这条流水所属的关系边，再取它的 G6 图元；
  // 边模型不一定带 ids，直接读模型会漏。
  const edge = (state.lastGraph.edges || []).find(item => (item.ids || []).some(id => String(id) === String(flowId)));
  if (!edge) return false;
  const item = state.graphView.edgeItems.get(edgeKey(edge)) || state.graph.findById(edgeKey(edge));
  if (!item) return false;
  const endpoints = [state.graph.findById(edge.source), state.graph.findById(edge.target)].filter(Boolean);
  if (!endpoints.length) return false;
  revokePendingGraphTarget();
  // A first layout has just set the accounts travelling. The amount is placed on the line as it is drawn: draw it where
  // it comes to rest first.
  window.FundsGraphMotion?.finish(state.graph);
  closeDrawer(false); selectItem(item); refreshSelectedEdgeAppearance();
  const result = await focusGraphItems(endpoints, { allowHistoryBusy: true, readingEnvelope:true, surround: state.graph.getNodes(),
    preferredZoom:Math.max(.85, state.graph.getZoom?.() || 1) });
  return !!result?.ok;
}
// 聚焦在「画布切换完成」之后调用：applyCanvasSnapshot 会重置视图，先选中会被清掉。

async function refreshStats() {
  const context = caseContext();
  const opening = state.firstScreen;
  const request = state.statsRequest = {};
  // Consume a terminal-state check only once, after withdrawal. Any retry
  // must read statistics again along with its own graph and table.
  const verified = opening?.verifiedStats;
  if (verified) delete opening.verifiedStats;
  let stats;
  try { stats = verified || await api(`/api/stats?case_id=${context.caseId}`); }
  catch (error) {
    if (request === state.statsRequest && opening === state.firstScreen) rejectedScreenRead(error, context);
    throw error;
  }
  if (request !== state.statsRequest || opening !== state.firstScreen || !isCurrentCase(context)
      || window.FundsUnifiedImport?.pendingWithdrawal?.(context)) return;
  if (!opening && stats.analysis_revision && state.lastGraph?.analysis_revision
      && stats.analysis_revision !== state.lastGraph.analysis_revision) {
    if (!await refreshChangedScreen({ retry: true, verifiedStats: stats })) throw new Error('画布刷新未完成');
    return true;
  }
  state.stats = stats;
  noteDataRevision(stats.analysis_revision, (stats.certainty?.state ?? 'settled') === 'settled');
  updateHeader();
}
// Every other page keeps what it read until the case changes. An answer on the canvas, a withdrawal or a decision made
// in the background all show as a later revision here. An import has announced itself already, but not at which
// revision the pages read after it: they are told again. So they are once copied books are compared, which may end
// without a finding and at the same revision: their figures are marked until then.
function noteDataRevision(revision, settled) {
  if (!revision) return;
  const seen = state.dataRevision;
  state.dataRevision = { caseId: state.caseId, generation: state.caseGeneration, revision, settled };
  if (seen && seen.caseId === state.caseId && seen.generation === state.caseGeneration
      && (seen.revision !== revision || seen.settled !== settled)) {
    window.FundsAppNavigation?.invalidateCaseData?.();
  }
}
function updateHeader() {
  const s = state.stats || {};
  const countLabel = s.flows == null && s.funds?.observation_count != null ? `来源观察 <b>${fmtCount(s.funds.observation_count)} 条</b>` : `流水 <b>${esc(fundsCount(s.funds, s.flows))}</b>`;
  const trackedLabel = state.lastGraph?.transaction_count === null && state.lastGraph?.funds ? `${fmtCount(state.lastGraph.funds.observation_count)} 条来源观察` : fundsCount(state.lastGraph?.funds, state.lastGraph?.transaction_count ?? state.tracked.size);
  $('#statLine').hidden = true;
  $('#statLine').innerHTML =
    `${countLabel}${s.source_ledger?.count ? ` · 来源记账 <b>${fmtCount(s.source_ledger.count)} 条</b>` : ""} · 账户 <b>${fmtCount(s.accounts || 0)}</b> 个 · 已上图 <b>${esc(trackedLabel)}</b>${state.lastGraph?.source_ledger?.count ? ` · 来源记账已上图 ${fmtCount(state.lastGraph.source_ledger.count)} 条` : ""}`;
  const coverage = s.import_coverage, coverageNote = $('#importCoverageNote');
  const hasCoverageGaps = coverage?.scope === 'source_reported_flows' && [coverage?.unresolved_records, coverage?.cancelled_records, coverage?.reversed_records, coverage?.failed_records, coverage?.excluded_flows, coverage?.non_monetary_records].some(value => value > 0);
  if (coverageNote) {
    coverageNote.hidden = true;
    $('#statLine').title = s.flows == null && s.funds?.observation_count != null ? '来源观察条数记录来源过账；同笔关系未确定，不能作为确定交易笔数或累计金额。原始时间与各自余额见来源核对。' : coverage?.scope === 'source_reported_flows' ? '原始金额展示合计；已确认同笔只计一次，两侧账本同一笔也只计一次，其余来源逐条保留。原始来源行见案件与导入。' : '';
    const transactionScope = s.flows == null ? `当前有效交易笔数未确定${s.funds?.observation_count != null ? `；来源观察 ${fmtCount(s.funds.observation_count)} 条` : ''}。` : `当前流水 ${fundsCount(s.funds, s.flows)}（已确认同笔、两侧账本同一笔各只计一次）。`;
    const amountScope = s.flows == null ? '同笔关系未确定，不代表结算净额。' : '展示合计保留原始金额；已确认同笔只计一次，两侧账本同一笔也只计一次，其余来源逐条保留，不代表结算净额。';
    coverageNote.textContent = !hasCoverageGaps ? '' : `${transactionScope}来源审计保留 ${fmtCount(coverage?.unresolved_records ?? 0)} 条资金含义未确定的条目、${fmtCount((coverage?.cancelled_records ?? 0) + (coverage?.reversed_records ?? 0))} 条已配对冲正/撤销记录、${fmtCount(coverage?.failed_records ?? 0)} 条来源标记未成功的记录及 ${fmtCount(coverage?.non_monetary_records ?? 0)} 条无资金变动记录；除自动配对的冲正和来源标记未成功的记录随文件撤回外，审计包含历史处理，撤回后仍保留，不表示当前仍有对应流水或历史问题已解决。${amountScope}${(coverage?.excluded_flows ?? 0) > 0 ? `本案有 ${fmtCount(coverage.excluded_flows)} 条留存来源流水未计入有效统计。` : ''}`;
    if (s.resolution?.conflicts) coverageNote.textContent += ` 账户资料有 ${fmtCount(s.resolution.conflicts)} 处冲突，原始记录已保留，可在账户详情中核对。`;
    if (s.event_summary?.conflict_entries) coverageNote.textContent += ` ${fmtCount(s.event_summary.conflict_entries)} 条来源的同笔关联资料存在矛盾，同笔结论未确定；原行、账号、方向与金额仍保留。请在“案件与导入”的导入记录中核对原行与原值。`;
  }
  // Missing statistics during recovery do not prove an empty case.
  const empty = (s.funds?.observation_count ?? s.flows) === 0 && !(s.source_ledger?.count > 0);
  $('#emptyHint').style.display = empty ? 'flex' : 'none';
  // The case-empty class hides only the legend. Revoke it with the
  // cleared graph, without inviting an import before statistics arrive.
  const awaitingCase = state.graphLoading && !state.graphView.nodeItems.size
    && (s.funds?.observation_count ?? s.flows) == null && !(s.source_ledger?.count > 0);
  $('#canvasWrap').classList.toggle('case-empty', empty || awaitingCase);
  syncMinimapNavigation();
  exportWorkspace?.refresh();
  caseWorkspace?.refresh();
  window.FundsAppNavigation?.sync();
}

/* ---------------- 流水查询（当前案件） ---------------- */
function searchParams(page) {
  return flowQueryParameters(page, readFlowFilters());
}

function readFlowFilters() {
  return {
    account: $('#fAccount').value.trim(), name: $('#fName').value.trim(),
    counter: $('#fCounter').value.trim(), kw: $('#fKw').value.trim(),
    min_amount: $('#fMin').value, max_amount: $('#fMax').value,
    tfrom: $('#fFrom').value, tto: $('#fTo').value, tracked: !!$('#fTracked')?.checked,
    accountKey: exactFlowAccount($('#fAccount')), counterKey: exactFlowAccount($('#fCounter')),
  };
}

function flowQueryParameters(page, { accountKey, counterKey, tracked, ...values }) {
  const p = { case_id: state.caseId, ...values, page, size: state.search.size, granularity: 'events' };
  if (tracked) p.tracked = 1;
  p.canvas_id = state.canvasId || 0;
  if (accountKey) { p.account_exact = 1; p.account = accountKey; }
  else { p.entity = p.account; delete p.account; }
  if (counterKey) { p.counter_exact = 1; p.counter = counterKey; }
  Object.keys(p).forEach(k => { if (p[k] === '' || p[k] == null) delete p[k]; });
  return new URLSearchParams(p);
}

function exactFlowAccount(field) {
  const key = field.dataset?.exactAccount;
  if (field.dataset?.exactRevision != null && field.dataset.exactRevision !== (state.lastGraph?.resolution_revision ?? '')) return null;
  return key && (field.dataset.exactValue || key) === field.value.trim() ? key : null;
}

function bindFlowAccount(field, key, display = field.value) {
  if (key == null) {
    delete field.dataset.exactAccount;
    delete field.dataset.exactValue;
    delete field.dataset.exactRevision;
    return;
  }
  field.dataset.exactAccount = key;
  field.dataset.exactValue = display.trim();
  field.dataset.exactRevision = state.lastGraph?.resolution_revision ?? '';
}

function showAccountFlows(account, display, counterAccount = '', counterDisplay = '') {
  switchTab('search');
  $('#workspace')?.fundsWorkspaceShell?.setSidebarCollapsed(false);
  for (const id of ['#fName', '#fKw', '#fMin', '#fMax', '#fFrom', '#fTo']) $(id).value = '';
  $('#fTracked').checked = false;
  for (const [id, key, value] of [['#fAccount', account, display], ['#fCounter', counterAccount, counterDisplay]]) {
    const field = $(id);
    field.value = value;
    bindFlowAccount(field, key);
  }
  return doSearch(1);
}

async function doSearch(page = 1) {
  const context = caseContext();
  const r = await api('/api/flows?' + searchParams(page));
  if (!isCurrentCase(context)) return;
  state.search.page = r.page;
  state.search.total = r.total;
  renderFlows(r.rows);
  $('#resultInfo').textContent = ''; $('#resultInfo').title = ''; $('#resultInfo').hidden = true;
}

function partyCell(name, acct) {
  return `<span class="party-name" title="${esc(name || '')}">${esc(name || '')}</span><span class="mono" title="${esc(acct)}">${esc(acct)}</span>`;
}

let syncFlowTableScroll = () => {};
let unbindFlowTableScroll = () => {};

function bindFlowTableView() {
  const viewport = $('#flowTableScroll'), density = $('#flowTableDensity'), wrap = $('#flowTableWrap');
  if (!viewport || !density || !wrap) return;
  const apply = () => {
    viewport.dataset.flowDensity = density.value === 'comfortable' ? 'comfortable' : 'compact';
    viewport.dataset.flowWrap = ['single','two-line'].includes(wrap.value) ? wrap.value : 'wrap';
    syncFlowTableScroll();
  };
  density.onchange = apply;
  wrap.onchange = apply;
  apply();
}

function bindTableHorizontalScroll({ viewport, range, left, right, table }) {
  return window.FundsTableScroll.bind({ viewport, range, left, right, table });
}

function bindFlowTableScroll() {
  unbindFlowTableScroll();
  const control = bindTableHorizontalScroll({ viewport: $('#flowTableScroll'), range: $('#flowHorizontalPosition'),
    left: $('#flowScrollLeft'), right: $('#flowScrollRight'), table: $('#flowTable') });
  syncFlowTableScroll = control?.sync || (() => {});
  unbindFlowTableScroll = control?.destroy || (() => {});
}

function flowTimeCell(row) {
  const text = fmtTradeTime(row), split = /^(\d{4}-\d{2}-\d{2})[ T](.*)$/.exec(text);
  return split ? `<span class="flow-date">${esc(split[1])}</span><span class="flow-clock">${esc(split[2])}</span>` : esc(text);
}

function sourceLedgerText(row) {
  const info = row.source_ledger;
  if (!info) return '';
  const effect = {unknown:'资金影响未确定', no_movement:'零额', paired_cancellation:'已匹配抵销'}[info.economic_effect];
  const change = info.balance_change;
  const delta = change?.difference;
  const balance = change?.status === 'observed' && delta != null ? `；本方余额差 ${delta.startsWith('-') ? '' : '+'}${delta} ${row.currency || ''}（客观差值）` : '；余额差未确定';
  const direction = info.source_direction?.trim() ? `方向未识别（${info.source_direction.trim()}）` : '方向未提供';
  const counter = info.counter_account ? ` · 对方 ${info.counter_name || ''} ${info.counter_account}${info.counter_bank ? `（${info.counter_bank}）` : ''}` : '';
  return `${info.direction === 'unknown' ? `${direction} · 本方 ${row.raw_self_account || row.self_account || info.self_account}${counter}` : `来源标注${info.source_direction}`} · 原值 ${info.signed_amount} · ${effect}${balance}`;
}
function sourceLedgerHtml(row) {
  return row.source_ledger ? `<small class="source-ledger-note">${esc(sourceLedgerText(row))}</small>` : '';
}
function renderFlows(rows) {
  const tracked = new Set([...state.tracked].map(String));
  $('#flowTbody').innerHTML = rows.length ? rows.map(r => `
    <tr data-id="${esc(r.id)}" data-observation-ids="${esc(flowObservationIds(r).join(','))}" class="clickable${foldedRow(r) ? ' mirror-folded' : ''}" tabindex="0" aria-label="流水 ${esc(fmtTradeTime(r))}${mirrorRowNote(r)}，双击或 Enter 查看详情">
      <td><label class="flow-anchor"><input type="checkbox" class="flow-ck" data-id="${esc(r.id)}" data-observation-ids="${esc(flowObservationIds(r).join(','))}"></label></td>
      <td title="${esc(fmtTradeTime(r))}">${flowTimeCell(r)}</td>
      <td title="${esc([r.payer_name,r.payer_display_account || r.payer_account].filter(Boolean).join('\n'))}">${partyCell(r.payer_name, r.payer_display_account || r.payer_account)}</td>
      <td title="${esc([r.payee_name,r.payee_display_account || r.payee_account].filter(Boolean).join('\n'))}">${partyCell(r.payee_name, r.payee_display_account || r.payee_account)}</td>
      <td class="amt">${r.undecided ? '<i class="undecided-dot" role="img" aria-label="待认定" title="待认定"></i>' : ''}<span class="flow-amount-value">${moneyHtml(r.amount, r.currency)}</span>${r.source_ledger ? sourceLedgerHtml(r) : ''}</td>
      <td class="sum" title="${esc(flowSummary(r))}"><span class="flow-summary">${esc(flowSummary(r))}</span></td>
      <td class="acts"><span class="flow-row-actions">
        <button class="btn tiny${flowObservationIds(r).some(id => tracked.has(String(id))) ? '' : ' primary'} act-track">${flowObservationIds(r).some(id => tracked.has(String(id))) ? '移出' : '上图'}</button>
        ${'payer_account' in r && 'payee_account' in r && !r.payer_account && !r.payee_account && r.own_transfer !== 'unknown'
          ? '<button class="btn tiny act-ctx" data-original="true" aria-label="方向未知，查看原行">原行</button>'
          : '<button class="btn tiny act-ctx" title="查看前后 X 条记录" aria-label="查看前后 X 条记录">前后</button>'}
      </span></td>
    </tr>`).join('')
    : '<tr><td colspan="7" class="flow-empty muted"><span>暂无匹配的流水</span></td></tr>';
  $('#flowCkAll').checked = false;
  $('#flowCkAll').indeterminate = false;
  syncFlowCkCount();
  syncFlowTableScroll();
}

function flowObservationIds(row) {
  if (Array.isArray(row.observation_ids)) return [...new Set([...row.observation_ids, ...(row.mirror_peer_id ? [row.mirror_peer_id] : [])].map(String))];
  if (row.dataset?.observationIds !== undefined) return [...new Set(row.dataset.observationIds.split(',').filter(Boolean))];
  return [row.dataset?.id ?? row.id];
}

// Two-ledger mirror rows (both present) select, track and untrack together.
function mirrorRowNote(row) {
  // Several that could be exchanged fold as a group: no row of it is any one other's.
  if (row.mirror_role && !row.mirror_peer_id) return '，与对侧账本的几笔整组对应';
  if (row.mirror_role) return row.mirror_role === 'folded' ? '，对侧账本记录，与另一行为同一笔' : '，与对侧账本记录为同一笔';
  // Two records of one side judged one payment: only the kept one is counted.
  return row.same_side_role === 'folded' ? '，与另一行为同一笔' : '';
}

function foldedRow(row) { return row.mirror_role === 'folded' || row.same_side_role === 'folded'; }

/* ---------------- 追踪上图 ---------------- */
function syncFlowCkCount() {
  const n = $$('#flowTbody .flow-ck').filter(c => c.checked).length;
  $('#flowCkCount').textContent = `已勾选 ${n} 条记录`;
}

async function trackFlows(ids) {
  if (!ids || !ids.length) return toast('未选择流水', 'err');
  const context=caseContext();
  const result = await api('/api/track', { method: 'POST', ...jsonOpts({ case_id: context.caseId, flow_ids: ids, canvas_id: context.canvasId || 0 }) });
  if(!isCurrentCase(context))return;
  state.justAdded = new Set(ids);
  state.forceFit = false;  // 追加保持相机；首批无坐标图谱由初布局适配。
  // Records with no account at either end are counted, not drawn (L6).
  const undrawable = Number(result?.undrawable?.count || 0);
  const offset = Number(result?.offset?.count || 0);  // Taken back by a reversal of another file: counts nowhere.
  toast(`已上图 ${ids.length - undrawable - offset} 条记录${state.canvasName ? `（画布「${state.canvasName}」）` : ''}${undrawable ? `；${undrawable} 条两端都没有可显示的账号，未上图` : ''}`, undrawable ? 'warn' : 'ok');
  await loadGraph();
}

async function untrackFlows(ids) {
  if (!ids || !ids.length) return;
  await api('/api/track', { method: 'DELETE', ...jsonOpts({ case_id: state.caseId, flow_ids: ids, canvas_id: state.canvasId || 0 }) });
  toast(`已移除 ${ids.length} 条记录`);
  closeDrawer();
  await loadGraph();
}

/* Display scope never changes the complete tracked graph or transaction facts. */
function newGraphPresentation(value) {
  return typeof FundsGraphPresentation !== 'undefined' ? FundsGraphPresentation.create(value) : {
    version: 1, relationFilter: { currency: null, min: '', max: '', active: false },
    amountWidth: { enabled: false, currency: null }, nodeLabels: {}, nodeStyles: {}, edgeLabels: {}, edgeStyles: {},
    hiddenAccounts: [], onlyAccounts: null, annotations: [], pinnedAccounts: [], groups: [],
    timeWindow: {start:'',end:'',includeUndated:true},
  };
}
function graphViewIsFiltered() {
  const p = state.presentation;
  return !!(p.relationFilter.active || p.hiddenAccounts.length || p.onlyAccounts !== null || window.FundsInvestigation?.active?.());
}
function graphLabelStyle(kind, id) {
  return (kind === 'node' ? state.presentation.nodeLabels[id] : state.presentation.edgeLabels[id]) || {};
}
function graphTheme() {
  return document.documentElement?.dataset?.ftTheme === 'light' ? 'light' : 'dark';
}
function graphPalette(theme = graphTheme()) { return FundsGraphPresentation.palette(theme); }
function graphRelationStyle(edge, muted = false, theme = graphTheme(), encoding = state.graphView.amountWidths) {
  const key = edgeKey(edge), custom = state.presentation.edgeStyles[key] || {};
  const width = encoding?.widths.get(key);
  const palette = graphPalette(theme), stroke = custom.stroke || (edge.kind === 'source_ledger' ? '#89959f' : muted ? palette.mutedEdge : palette.edge);
  const direction = !muted && !custom.stroke && edge.kind!=='source_ledger'
    && state.graphView.index?.edgeKeys?.size>1000;
  const arrow = direction ? {fill:theme==='light'?'#425e77':'#bdcbd9',
    stroke:theme==='light'?'#ffffff':'#181818',lineWidth:1} : {fill:stroke};
  return { ...denseEdgeStyle(muted), lineDash: edge.kind === 'source_ledger' ? [5,4] : [], ...custom, stroke,
    lineWidth: width ?? custom.lineWidth ?? (muted ? 0.75 : 1.4), lineCap:'round', lineJoin:'round', lineAppendWidth:8,
    endArrow: muted ? false : { ...graphArrow(), ...arrow } };
}
function graphAmountWidthMetadata(encoding=state.graphView.amountWidths) {
  if(!encoding)return null;
  const legend=encoding.legend;
  return {currency:legend.currency,min_amount:legend.minAmount,max_amount:legend.maxAmount,
    missing_edges:encoding.missing.size,invalid_edges:encoding.invalid.size,scale:'full-graph',transform:'sqrt',min_width:1.5,max_width:7};
}
function graphImageExportLines() {
  const view=state.graphView,filter=state.presentation.relationFilter,encoding=graphAmountWidthMetadata();
  if(!view.index || state.graphLoading)return [];
  const lines=[`FundsTrace · ${graphViewIsFiltered()?'当前筛选视图':view.visibleIds?'当前邻域视图':'全部图谱'} ${view.index.nodeIds.size}/${state.lastGraph.nodes.length} 个账户 · ${view.index.edgeKeys.size}/${state.lastGraph.edges.length} 条关系 · 导出全部标签`];
  if(filter.active)lines.push(`关系筛选：${filter.currency||'未标注币种'} · ${filter.min||'不限下界'} — ${filter.max||'不限上界'}；金额范围相交的关系保留待核；追踪数据未删除`);
  if(encoding)lines.push(`金额→线宽：${encoding.currency||'未标注币种'} ${encoding.min_amount??'—'} — ${encoding.max_amount??'—'} · sqrt · ${window.FundsInvestigation?.active?.()?'当前时间窗口内':''}全追踪图统一比例 1.5–7；未确定金额不映射线宽`);
  const temporal=window.FundsInvestigation?.description?.();if(temporal)lines.push(temporal);
  return lines;
}
/* Records behind the relations in the picture: the scope of an image export's
 * undecided same-pair note. The picture draws no dot; the server writes the
 * note for exactly these records into the PNG and PDF metadata. */
function graphImageExportFlowIds() {
  const ids=new Set();
  for(const item of state.graph?.getEdges?.()||[]) {
    const model=item.getModel(),data=model.data||model;
    if(data.kind!=='source_ledger')for(const id of data.ids||[])ids.add(String(id));
  }
  return [...ids];
}
function newGraphView(labelMode) {
  const requested = labelMode || new URLSearchParams(window.location.search).get('label_mode');
  // Historic snapshots use labelMode. "all" also enabled every arrow.
  return { labelMode: requested === 'all' ? 'all' : 'auto',
    fullIndex: null, index: null, visibleIds: null, root: null, direction: 'both', remaining: 0,
    selectedAccount: null, hoveredAccount: null, hoveredEdge: null, selectedEdge: null, previewAccounts: new Set(), policy: null,
    revision: 0, labelTimer: null, fitZoom: 1, viewportFrame: null,
    clipIndex: null, clipped: new Set(), nodeItems: new Map(), edgeItems: new Map(),
    hitIndex: typeof FundsGraphViewport === 'undefined' ? null : FundsGraphViewport.createHitIndex(),
    edgeLabelGeometry: new Map(),
    labeledNodes: new Set(), labeledEdges: new Set(), mutedEdges: new Set(), edgeDensityMode: false,
    drawnNodes: 0, drawnEdges: 0, exportDepth: 0, amountWidths: null, recentNodeIds: new Set(), autoRoutes: {} };
}
function resetGraphView() {
  window.FundsGraphMotion?.finish();
  // Another case or canvas, or a graph being replaced, withdraws what was asked. The full graph,
  // undo and redo reset the view of the same canvas: its questions are still in the queue.
  if (state.graphLoading || graphAsking.binding !== graphAskingBinding()) resetGraphAsking();
  state.graphView.syncHidden=null;
  state.graphView.gpu?.dispose();
  $('#graphContainer')?.classList?.remove('graph-node-moving');
  clearGraphHover();
  updateGraphLedgerSummary();
  closeEdgeTraceDialog(false);
  state.graphView.openingFit?.cancel();
  cancelAnnotationDrag?.(); closeAnnotationEditor();
  clearGraphLocateFeedback();
  state.graphCamera?.cancelComposition?.();
  cancelGraphImageExport?.();
  releaseIdleGraphLayoutWorker();
  state.graphSelection?.destroy(); state.graphSelection = null;
  clearTimeout(state.graphView.labelTimer);clearTimeout(state.graphView.settleTimer);
  if (state.graphView.viewportFrame != null) cancelAnimationFrame(state.graphView.viewportFrame);
  state.minimap?.clear();
  state.graphView = newGraphView(state.graphView.labelMode);
  if ($('#neighborAccount')) $('#neighborAccount').value = '';
  graphMetric('reset');
}
function activateCanvas(id) {
  if (state.ctx && !state.ctx.closed) closeContext();
  if (pendingGraphContext && requestedCanvasId !== id) revokePendingGraphTarget();
  window.FundsCanvasActions?.revoke();
  caseWorkspace?.revoke();
  exportWorkspace?.revoke();
  resetNodeWorkspace();
  cancelGraphLayout();
  window.FundsGraphMotion?.finish();
  // Selection cleanup redraws edge labels. Release it while the old graph's
  // paths and view are still live, before clear retires their geometry.
  closeDrawer();
  // Revoke the prior graph before any request can yield. Its data must never
  // acquire the new canvas ID while the replacement graph is still loading.
  state.graphLoading = true;
  state.lastGraph = { nodes: [], edges: [], tracked_ids: [] };
  state.tracked = new Set(); state.mainAccounts = new Set(); state.focusNodes = new Map();
  state.positions = {}; state.edgeLabelPos = {}; state.edgeBendPos = {}; state.edgeTypes = {}; state.edgeSnapshotLabels = {};
  state.presentation = newGraphPresentation();
  state.layout = 'auto'; state.layoutDirection = 'LR';
  syncEdgeTypeControl();
  state.justAdded = null; state.forceFit = true;
  if (state.graph) state.graph.clear();
  state.graphInited = false;
  state.canvasId = id; state.canvasGeneration += 1; bindFeedback(); resetGraphView(); revokePhotoCrop(true);
  // The opening of the workbench records its canvas when it completes, not while it may still fail. A canvas chosen
  // while an earlier screen is still loading is a choice like any other.
  if (!state.firstScreen?.startup) window.FundsCanvasMemory?.remember(state.caseId, id);
  // Batch data is case-wide, but every row, menu and confirmation also
  // captures this canvas generation. Retire those callbacks before yielding.
  resetBatchView({ refresh: true });
  updateHeader(); updateGraphViewStatus();
}
function updateGraphLedgerSummary(summary, observationNote, undrawn, traceStale) {
  const node = $('#graphLedgerSummary');
  if (!node) return;
  const count = summary?.count;
  const ledger = count != null ? `账面往来 ${fmtCount(count)} 笔 · ${totalLabel(summary.amount_totals).replaceAll('\n', ' / ')}（${fmtCount(summary.observation_count)} 条原行）`
    : '';
  // Tracked records with no account to draw (placeholders at both ends) are counted, not lost.
  const missing = undrawn?.count ? `未绘制 ${fmtCount(undrawn.count)} 笔 · ${totalLabel(undrawn.amount_totals).replaceAll('\n', ' / ')}（无可显示账号）` : '';
  // Traced steps waiting for a re-decision (a new rule, or one that failed) are named until it is done.
  // A refresh that failed is told apart from one still waiting (it is retried after a pause).
  const failed = traceStale && state.traceRefreshFailures > 0;
  const text = [ledger, missing, failed ? '追踪结果更新失败，稍后重试' : traceStale ? '追踪结果待更新' : ''].filter(Boolean).join(' · ');
  if (node.textContent !== text) node.textContent = text;
}
function graphMetric(phase, extra = {}) {
  syncMinimapNavigation(phase === 'node-drag');
  if (typeof CustomEvent !== 'function' || typeof window.dispatchEvent !== 'function') return;
  const view = state.graphView;
  window.dispatchEvent(new CustomEvent('funds:graph-metric', { detail: {
    phase, ...caseContext(), at: performance.now(), labelMode: view.labelMode,
    nodes: state.lastGraph.nodes.length, edges: state.lastGraph.edges.length,
    renderedNodes: view.index?.nodeIds.size || 0, renderedEdges: view.index?.edgeKeys.size || 0,
    labels: (view.policy?.nodeIds.size || 0) + (view.policy?.edgeKeys.size || 0),
    drawnNodes: view.drawnNodes, drawnEdges: view.drawnEdges,
    createdLabels: view.labeledNodes.size + view.labeledEdges.size, ...extra,
  } }));
}
function updateGraphViewStatus() {
  syncMinimapNavigation();
  const view = state.graphView, full = state.lastGraph;
  if (!neighborhoodWorkspace) {
    if ($('#btnExpandNeighbors')) $('#btnExpandNeighbors').disabled = !view.visibleIds || !view.remaining;
    if ($('#btnNeighborhood')) $('#btnNeighborhood').disabled = !full.nodes.length;
  }
  if ($('#btnGraphOverview')) $('#btnGraphOverview').disabled = !view.visibleIds && !graphViewIsFiltered();
  window.FundsCanvasActions?.sync();
  if ($('#graphLabelMode')) $('#graphLabelMode').value = view.labelMode === 'all' ? 'all' : 'auto';
  window.FundsRibbonCommands?.sync();
  exportWorkspace?.refresh();
  neighborhoodWorkspace?.update();
  nodeFinderWorkspace?.update();
}
function setLabelShapes(item, visible) {
  const children = item.getContainer?.()?.get?.('children') || [];
  let changed=false;
  for (const shape of children) {
    const name = shape.get('name'), kind = shape.get('className');
    if (name === 'text-shape' || name === 'text-bg-shape' || kind === 'node-label' || kind === 'edge-label') {
      if(shape.get('visible')!==visible){if (visible) shape.show?.(); else shape.hide?.();changed=true;}
      }
  }
  return changed;
}
const graphArrow = () => ({path:'M 6,0 L 18,6 L 18,-6 Z',d:3,fill:'#7f8b99'});
function denseEdgeStyle(muted) {
  // An opaque low-contrast stroke avoids alpha accumulation at dense crossings.
  return {stroke:muted?'#3f4854':'#7f8b99',lineWidth:muted?0.75:1.4,strokeOpacity:1,endArrow:muted?false:graphArrow()};
}
// The hovered relation's amount is drawn over the other amounts. The selected
// relation's amount is drawn over the accounts as well: hovering leaves what
// is in front of an account as it is, a selection may change it.
function raiseGraphEdgeLabel(item, key) {
  const view=state.graphView, raise=window.FundsGraphViewport?.raiseLabel;
  if (!raise || typeof G6==='undefined' || G6.version!=='4.8.19') return;
  const text=(item.getContainer?.()?.get?.('children')||[]).find(shape=>shape.get('name')==='text-shape');
  if (text) raise(text, view.exportDepth ? 0 : key===view.selectedEdge ? 2 : key===view.hoveredEdge ? 1 : 0);
}
function graphInteractionEdgeStyle(model, muted) {
  const style = graphRelationStyle(model, muted), view = state.graphView, key = edgeKey(model);
  const selected = key === view.selectedEdge, hovered = key === view.hoveredEdge;
  if (!view.exportDepth && (selected || hovered)) {
    style.stroke = graphPalette().selection; style.strokeOpacity = selected ? 1 : .65;
    if (style.endArrow) style.endArrow = { ...style.endArrow, fill: style.stroke };
  }
  return style;
}
function applyGraphEdgeDetail(repaintKeys = [], windowItems = state.graphView.clipResult) {
  const view=state.graphView, graph=state.graph;
  if (!graph || !view.index) return;
  const dense=view.index.edgeKeys.size>1000 && view.labelMode!=='all' && !view.exportDepth;
  const focused=new Set();
  if(view.selectedEdge) focused.add(view.selectedEdge);
  if(view.hoveredEdge) focused.add(view.hoveredEdge);
  const roots=[...new Set([view.selectedAccount,view.hoveredAccount])].filter(id=>view.index.incidentEdges.has(id));
  const adjacent=roots.map(id=>view.index.incidentEdges.get(id).values());
  // Reserve direction for the active accounts. Then give each local payee
  // a turn before a hub can spend the entire budget on offscreen targets.
  if (dense && windowItems?.localDirections) {
    for (const iterator of adjacent) {
      const first=iterator.next();
      if (!first.done) focused.add(first.value);
    }
    const payees=[];
    for (const target of windowItems.nodeIds) {
      const sources=view.index.incoming.get(target);
      if (sources?.size) payees.push({target,sources:sources.values()});
      const loop=edgeKey({source:target,target});
      if (focused.size<80 && windowItems.edgeKeys.has(loop)) focused.add(loop);
    }
    while (focused.size<80 && payees.length) {
      for (let i=0;i<payees.length && focused.size<80;) {
        const {target,sources}=payees[i], next=sources.next();
        if (next.done) { payees.splice(i,1); continue; }
        const key=edgeKey({source:next.value,target});
        if (windowItems.edgeKeys.has(key)) focused.add(key);
        i++;
      }
    }
  }
  while(dense && focused.size<80 && adjacent.length) {
    for(let i=0;i<adjacent.length && focused.size<80;) {
      const next=adjacent[i].next();
      if(next.done) adjacent.splice(i,1); else {focused.add(next.value);i++;}
    }
  }
  const changedMode=dense!==view.edgeDensityMode;
  const repaint = new Set(repaintKeys);
  const keys=changedMode?view.index.edgeKeys:new Set([...(view.focusedEdges||[]),...focused,...repaint]);
  for(const key of keys) {
    const muted=dense&&!focused.has(key), item=view.edgeItems.get(key);
    if(item && !item.destroyed && (muted!==view.mutedEdges.has(key) || repaint.has(key))) {
      const model = item.getModel();
      // model.style is the base for later G6 path refreshes. Hover paint
      // itself must never update the item (which also rebuilds its text).
      if (item.passive) window.FundsGraphScene.promote(item);
      model.style = graphRelationStyle(model, muted);
      FundsGraphLabelGeometry.paintEdge(item, graphInteractionEdgeStyle(model, muted), true);
      raiseGraphEdgeLabel(item, key);
      if (!muted && typeof G6!=='undefined' && G6.version==='4.8.19') window.FundsGraphViewport?.layerEdgeLabels?.(item);
      if(muted)view.mutedEdges.add(key);else view.mutedEdges.delete(key);
    }
  }
  view.edgeDensityMode=dense;view.focusedEdges=focused;
  window.FundsGraphViewport?.setReadingOrder?.(graph,view,windowItems,focused);
}
let graphLabelMeasure = null;
function graphLabelContext() {
  if(!graphLabelMeasure)graphLabelMeasure=document.createElement('canvas').getContext?.('2d');
  return graphLabelMeasure;
}
function graphTextSize(text, style, cacheable = true) {
  graphLabelContext();
  if(typeof FundsGraphLabelGeometry!=='undefined'&&typeof FundsGraphLabelGeometry.measureText==='function')return FundsGraphLabelGeometry.measureText(graphLabelMeasure,text,style,cacheable);
  const lines=String(text??'').split('\n');
  if(graphLabelMeasure)graphLabelMeasure.font=`${style.fontStyle} ${style.fontWeight} ${style.fontSize}px ${style.fontFamily}`;
  let width=0;
  for(const line of lines){const metrics=graphLabelMeasure?.measureText?.(line);
    width=Math.max(width,metrics?Math.max(metrics.width,(metrics.actualBoundingBoxLeft||0)+(metrics.actualBoundingBoxRight||0)):Array.from(line).length*style.fontSize);}
  return {width:width+12,height:style.fontSize+Math.max(0,lines.length-1)*style.lineHeight+6};
}
function graphLayoutNode(model, fixed = false, cacheable = true, metrics = null) {
  const size=Array.isArray(model.size)?Math.max(...model.size):model.size||32;
  const text=model.fundsLabel??model.label, slot=metrics?.slots.get(text);
  let label;
  if (slot!==undefined) {
    label={width:metrics.sizes[slot], height:metrics.sizes[slot+1]};
  } else {
    label=graphTextSize(text,effectiveGraphLabelStyle('node',model.id),cacheable);
    if (metrics && metrics.slots.size*2 < metrics.sizes.length) {
      const index=metrics.slots.size*2;
      metrics.slots.set(text,index);
      metrics.sizes[index]=label.width; metrics.sizes[index+1]=label.height;
    }
  }
  return {id:model.id,x:model.x,y:model.y,fixed:fixed||state.presentation.pinnedAccounts?.includes(model.id),isMain:model.data?.is_main===1,size,
    width:Math.max(size,label.width),height:size+6+label.height,offsetX:0,offsetY:(6+label.height)/2};
}
function effectiveGraphLabelStyle(kind, id, theme = graphTheme()) {
  return FundsGraphPresentation.effectiveLabel(kind, graphLabelStyle(kind, id), theme);
}
// Theme changes recolour existing shapes only. Never rebuild, relayout, save or record history.
function applyGraphTheme({ paint = true } = {}) {
  const graph = state.graph, view = state.graphView;
  if (!graph || view.exportDepth) return;
  const palette = graphPalette();
  let changedScene=false;
  // A live theme preview changes the inks, including an in-flight fan.
  view.movingArcs=null;
  view.gpu?.finishFan?.();
  for (const [kind, items] of [['node', graph.getNodes?.() || []], ['edge', graph.getEdges?.() || []]]) {
    for (const item of items) {
      const model = item.getModel(), id = kind === 'node' ? model.id : edgeKey(model);
      const fill = effectiveGraphLabelStyle(kind, id).fill;
      model.labelCfg = { ...model.labelCfg, style: { ...model.labelCfg?.style, fill } };
      if (item.passive) {
        changedScene=true;
        if (kind==='edge') model.style=graphRelationStyle(model,true);
        continue;
      }
      // G6 restores this cache on deselection. Keep the label ink in sync without
      // recording a transient selection outline or hover shadow as the base style.
      const originalText = item.get?.('originStyle')?.['text-shape'];
      if (originalText) originalText.fill = fill;
      for (const shape of labelShapes(item)) {
        if (shape.get('name') === 'text-shape') shape.attr('fill', fill);
      }
      FundsGraphPresentation.decorateLabel?.(item,effectiveGraphLabelStyle(kind,id));
      if (kind !== 'edge') continue;
      const style = graphInteractionEdgeStyle(model, view.mutedEdges.has(id));
      // This helper retains the label cutout, hit path, manual positions and cached arrows.
      FundsGraphLabelGeometry.paintEdge(item, style);
      const styles = item.get?.('styles');
      if (styles?.selected) item.set?.('styles', { ...styles, selected: { ...styles.selected, stroke: palette.selection,
        endArrow: style.endArrow } });
      const outline = item.getContainer?.()?.get?.('children')?.find(shape => shape.get('name') === 'funds-edge-selection-outline');
      outline?.attr('stroke', palette.selection);
    }
  }
  // Passive inks live in the models, without a G6 attr setter to
  // enqueue damage. Invalidate the scene once for a palette change.
  if (changedScene) graph.get('group').onCanvasChange('attr');
  state.graphSelection?.refresh();
  window.FundsRibbonCommands?.sync();
  if (paint) graph.paint();
}
window.addEventListener('funds-appearance-change', () => applyGraphTheme());
function labelShapes(item) {
  return (item.getContainer?.()?.get?.('children')||[]).filter(shape =>
    ['text-shape','text-bg-shape'].includes(shape.get('name')));
}
function resetAutoLabelOffset(item) {
  (item.getContainer?.()?.get?.('children')||[]).find(shape=>shape.get('name')==='funds-label-leader')?.remove?.();
  // The label adapter owns only transient geometry, never transaction facts.
  if(item._fundsHasLabelLeader){delete item.getModel().fundsLabelLeader;item._fundsHasLabelLeader=false;}
  for(const shape of labelShapes(item)) {
    const offset=shape._fundsLabelOffset;
    if(!offset)continue;
    // G6 can recreate or update a shape between passes. Restore only the
    // coordinates written by this adapter, never subtract from a fresh shape.
    if(shape.attr('x')===offset.x && shape.attr('y')===offset.y) shape.attr({x:offset.baseX,y:offset.baseY});
    delete shape._fundsLabelOffset;
  }
}
function graphLabelBounds(item, kind, measured = true) {
  state.graphView.syncHidden?.(item);
  const children=labelShapes(item), graph=state.graph, m=item.getModel();
  if (!(m.fundsLabel ?? m.label)) return null;
  if(measured) {
    const bounds=children.find(s=>s.get('name')==='text-bg-shape')?.getCanvasBBox?.()
      ||children.find(s=>s.get('name')==='text-shape')?.getCanvasBBox?.();
    if(bounds && [bounds.minX,bounds.minY,bounds.maxX,bounds.maxY].every(Number.isFinite)) return bounds;
  }
  const zoom=Math.abs(graph.getZoom?.()||1), style=effectiveGraphLabelStyle(kind,kind==='node'?m.id:edgeKey(m));
  const measuredText=graphTextSize(m.fundsLabel??m.label,style);
  const width=measuredText.width*zoom,height=measuredText.height*zoom;
  let anchor;
  if(kind==='node') {
    // Lazy labels must use the same rendered body and screen-space gap as
    // placeNode. Nominal size misses stroke/shadow/photo bounds and can make
    // an absent label collide with its own node forever, until hover forces it.
    const body=FundsGraphLabelGeometry.nodeBodyBounds(item);
    if(!body)return null;
    const x=(body.minX+body.maxX)/2, y=body.maxY+6*zoom;
    return {minX:x-width/2,minY:y,maxX:x+width/2,maxY:y+height};
  } else {
    const saved=state.edgeSnapshotLabels[edgeKey(m)], ratio=state.edgeLabelPos[edgeKey(m)];
    const path=ratio!=null?edgePts(item):null;
    anchor=path?ptAtRatio(path,ratio):saved?.manual!==false&&saved?.lx!=null?{x:saved.lx,y:saved.ly}:item.getKeyShape?.()?.getPoint?.(0.5);
    if(!anchor) {
      const a=state.graphView.nodeItems.get(m.source)?.getModel(), b=state.graphView.nodeItems.get(m.target)?.getModel();
      if(a&&b)anchor={x:(a.x+b.x)/2,y:(a.y+b.y)/2};
    }
  }
  if(!anchor || !Number.isFinite(anchor.x)||!Number.isFinite(anchor.y)) return null;
  const point=graph.getCanvasByPoint?.(anchor.x,anchor.y)||anchor;
  return {minX:point.x-width/2,minY:point.y-height/2,maxX:point.x+width/2,maxY:point.y+height/2};
}
function graphNodeBodyBounds(item) {
  state.graphView.syncHidden?.(item);
  const shape=item?.getKeyShape?.()?.getCanvasBBox?.();
  if(shape&&[shape.minX,shape.minY,shape.maxX,shape.maxY].every(Number.isFinite))return shape;
  if(!item)return null;
  const m=item.getModel(), size=Array.isArray(m.size)?Math.max(...m.size):m.size||32;
  const point=state.graph.getCanvasByPoint?.(m.x,m.y)||{x:m.x,y:m.y}, radius=size/2*Math.abs(state.graph.getZoom?.()||1);
  return [point.x,point.y,radius].every(Number.isFinite)?{minX:point.x-radius,minY:point.y-radius,maxX:point.x+radius,maxY:point.y+radius}:null;
}
function graphBodyWorld(item, unproject) {
  state.graphView.syncHidden?.(item);
  const shape=item.getKeyShape?.()?.getCanvasBBox?.();
  if(shape&&unproject&&[shape.minX,shape.minY,shape.maxX,shape.maxY].every(Number.isFinite)) {
    const points=[unproject(shape.minX,shape.minY),unproject(shape.minX,shape.maxY),unproject(shape.maxX,shape.minY),unproject(shape.maxX,shape.maxY)];
    return {minX:Math.min(...points.map(p=>p.x)),minY:Math.min(...points.map(p=>p.y)),maxX:Math.max(...points.map(p=>p.x)),maxY:Math.max(...points.map(p=>p.y))};
  }
  const m=item.getModel(),size=Array.isArray(m.size)?Math.max(...m.size):m.size||32;
  return {minX:m.x-size/2,minY:m.y-size/2,maxX:m.x+size/2,maxY:m.y+size/2};
}
function graphChromeBox(element) {
  // A fading-out popover has already yielded its space to the live capsule.
  const target = element.id === 'graphMinimapPanel' && element.dataset?.expanded === 'false'
    ? element.querySelector('.minimap-capsule') || element : element;
  return target.getBoundingClientRect();
}
function graphChromeObstacles() {
  if(state.graphView.exportDepth)return [];
  const container=$('#graphContainer').getBoundingClientRect?.();if(!container)return [];
  return ['legend','graphMinimapPanel'].flatMap(id=>{
    const element=$('#'+id);if(!element || element.hidden || !element.getClientRects?.().length)return [];
    const box=graphChromeBox(element);
    return [{key:'chrome:'+id,bounds:{minX:box.left-container.left,minY:box.top-container.top,maxX:box.right-container.left,maxY:box.bottom-container.top}}];
  });
}
// Camera targets use the space that the user can actually see. Keep these
// floating forms out of layout/label routing: opening a menu never moves nodes.
function graphFocusObstacles() {
  const container = $('#graphContainer')?.getBoundingClientRect?.();
  if (!container) return [];
  const width = container.width ?? container.right - container.left, height = container.height ?? container.bottom - container.top;
  const elements = new Set([...$$('.toolbar-menu,.ribbon-popover,.modal,dialog'), $('#drawer'),
    $('#legend'), $('#graphMinimapPanel')]);
  return [...elements].flatMap(element => {
    if (!element || element.hidden || element.inert || element.style?.display === 'none' || !element.getClientRects?.().length) return [];
    if (element.id === 'drawer' && !element.classList.contains('open')) return [];
    if (element.tagName === 'DIALOG' && !element.open) return [];
    const box = graphChromeBox(element.classList?.contains('modal') ? element.querySelector('.modal-box') || element : element);
    const bounds = { minX: Math.max(0, box.left - container.left), minY: Math.max(0, box.top - container.top),
      maxX: Math.min(width, box.right - container.left), maxY: Math.min(height, box.bottom - container.top) };
    return bounds.maxX > bounds.minX && bounds.maxY > bounds.minY ? [{ bounds }] : [];
  });
}
function captureGraphLocation() {
  // Capture is called only for an explicit search or flow-row focus. Claim intent before
  // the request yields so an old animation/default Fit cannot outrank it.
  state.graphCamera?.cancelFocus?.('search');
  clearGraphHover();
  clearGraphLocateFeedback();
  return { context: caseContext(), graph: state.graph, view: state.graphView, revision: state.graphView.revision,
    intent: state.graphCamera?.getIntent?.(), matrix: JSON.stringify(state.graph?.get?.('group')?.getMatrix?.() || null) };
}
function clearGraphLocateFeedback() {
  if (!graphLocateFeedback) return;
  clearTimeout(graphLocateFeedback.timer);
  graphLocateFeedback.layer.remove(); graphLocateFeedback = null;
  state.graphSelection?.setFeedbackTargets?.([]);
}
function graphFlowItems(flowId) {
  const graph = state.graph, id = String(flowId ?? '');
  const edges = id ? (graph?.getEdges?.() || []).filter(item => {
    const model = item.getModel();
    return (model.data?.ids ?? model.ids ?? []).some(value => String(value) === id);
  }) : [];
  const accounts = new Set(edges.flatMap(item => [item.getModel().source, item.getModel().target]));
  return { edges, nodes: [...accounts].filter(account => graphAccountAvailability(account).visible).map(account => graph.findById(account)) };
}
function showGraphLocateFeedback(items, { flowId } = {}) {
  clearGraphLocateFeedback();
  const graph = state.graph, container = $('#graphContainer'), flow = flowId != null;
  const targets = (Array.isArray(items) ? items : [items]).filter(item => item?.getModel?.() && graph?.findById?.(item.getModel().id) === item);
  if (!targets.length || !container?.appendChild) return;
  const zoom = graph.getZoom?.() || 1;
  const layer = document.createElement('div'); layer.className = 'graph-selection-layer graph-locate-layer';
  layer.setAttribute('aria-hidden', 'true');
  if (flow) {
    layer.classList.add('graph-flow-layer'); layer.dataset.flowId = String(flowId);
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', `0 0 ${container.clientWidth} ${container.clientHeight}`);
    svg.setAttribute('width', '100%'); svg.setAttribute('height', '100%');
    const defs = document.createElementNS(svg.namespaceURI, 'defs'), mask = document.createElementNS(svg.namespaceURI, 'mask');
    mask.id = 'graph-flow-label-gap'; mask.setAttribute('maskUnits', 'userSpaceOnUse');
    const rect = (box, fill) => {
      const node = document.createElementNS(svg.namespaceURI, 'rect');
      for (const [key, value] of Object.entries({ x: box.minX, y: box.minY, width: box.maxX - box.minX, height: box.maxY - box.minY, fill })) node.setAttribute(key, String(value));
      mask.appendChild(node);
    };
    rect({ minX: 0, minY: 0, maxX: container.clientWidth, maxY: container.clientHeight }, 'white');
    defs.appendChild(mask); svg.appendChild(defs);
    const paths = document.createElementNS(svg.namespaceURI, 'g'); paths.setAttribute('mask', 'url(#graph-flow-label-gap)');
    for (const item of graphFlowItems(flowId).edges) {
      if (item.getContainer().get('visible') === false) continue;
      const key = item.getKeyShape(), path = key.attr('path'), matrix = key.getTotalMatrix() || [1,0,0,0,1,0,0,0,1];
      if (!path || matrix.length !== 9 || !matrix.every(Number.isFinite)) continue;
      const line = document.createElementNS(svg.namespaceURI, 'path');
      line.setAttribute('d', Array.isArray(path) ? path.map(segment => segment.join(' ')).join(' ') : path);
      line.setAttribute('transform', `matrix(${[matrix[0],matrix[1],matrix[3],matrix[4],matrix[6],matrix[7]].join(' ')})`);
      line.setAttribute('fill', 'none'); line.setAttribute('stroke', 'currentColor'); line.setAttribute('stroke-width', '2.5');
      line.setAttribute('vector-effect', 'non-scaling-stroke'); line.setAttribute('stroke-linecap', 'round'); paths.appendChild(line);
      for (const shape of item.getContainer().get('children')) {
        if (shape.get('type') !== 'text' || shape.get('visible') === false) continue;
        const box = shape.getCanvasBBox();
        if (box && [box.minX,box.minY,box.maxX,box.maxY].every(Number.isFinite)) rect({ minX: box.minX - 3, minY: box.minY - 3, maxX: box.maxX + 3, maxY: box.maxY + 3 }, 'black');
      }
    }
    svg.appendChild(paths); layer.appendChild(svg);
  }
  for (const item of targets) {
    const model = item.getModel(), box = flow ? FundsGraphLabelGeometry.nodeBodyBounds(item) : null;
    const point = box ? { x: (box.minX + box.maxX) / 2, y: (box.minY + box.maxY) / 2 } : graph.getCanvasByPoint(model.x, model.y);
    const raw = Array.isArray(model.size) ? model.size : [model.size || 32, model.size || 32];
    const halo = document.createElement('div'); halo.className = 'graph-selection-halo';
    Object.assign(halo.style, { left: `${point.x}px`, top: `${point.y}px`,
      width: `${flow && box ? box.maxX - box.minX + 8 : Math.max(24, (raw[0] || 32) * zoom + 16)}px`,
      height: `${flow && box ? box.maxY - box.minY + 8 : Math.max(24, (raw[1] || raw[0] || 32) * zoom + 16)}px` });
    const ring = document.createElement('div'); ring.className = 'graph-selection-ring ' + (flow ? 'graph-flow-node' : 'graph-locate-arrival');
    halo.appendChild(ring); layer.appendChild(halo);
  }
  container.appendChild(layer);
  state.graphSelection?.setFeedbackTargets?.(targets.map(item => item.getModel().id));
  const feedback = { layer, timer: null }; graphLocateFeedback = feedback;
  feedback.timer = setTimeout(() => { if (graphLocateFeedback === feedback) clearGraphLocateFeedback(); }, flow ? 650 : 1250);
}
function currentGraphLocation(binding, camera = true) {
  return !!binding && isCurrentCase(binding.context) && binding.graph === state.graph && binding.view === state.graphView
    && binding.revision === state.graphView.revision && (!camera || binding.intent === state.graphCamera?.getIntent?.()
      && binding.matrix === JSON.stringify(state.graph?.get?.('group')?.getMatrix?.() || null));
}
function graphLocationBlocker(allowHistoryBusy = false) {
  if (!state.caseId || !state.graph || state.graphLoading) return '当前画布尚未就绪';
  if (layoutJob && layoutJob.phase !== 'computing' || state.graphView.exportDepth || state.graphSelection?.status?.().dragging
    || !allowHistoryBusy && window.FundsCanvasEditor?.history.status().busy && layoutJob?.phase !== 'computing') return '画布正在处理，请稍后定位';
  return '';
}
function graphAccountAvailability(account) {
  const id = String(account ?? '');
  const tracked = state.lastGraph.nodes.some(node => String(node.account ?? node.id) === id);
  // A node clipped outside the viewport is still a visible member of the view.
  const visible = tracked && !!state.graph?.findById?.(id) && (!state.graphView.index || state.graphView.index.nodeIds.has(id));
  return { visible, tracked, reason: visible ? '' : tracked ? '该账户不在当前显示范围；可调整邻域、关系筛选或账户显示条件' : '该账户尚未上图，请先追踪相关流水' };
}
function clearGraphHover() {
  const view = state.graphView, previous = view.hoveredEdge;
  if (!view.hoveredAccount && !previous) return;
  view.hoveredAccount = null; view.hoveredEdge = null;
  state.graphSelection?.setHover?.([]);
  $('#graphContainer').style.cursor = '';
  $('#graphContainer').removeAttribute?.('data-graph-hit');
  applyGraphEdgeDetail(previous ? [previous] : []);
  if (state.graph?.get?.('autoPaint') !== false) state.graph?.paint?.();
}
function hoverGraphItem(kind, item) {
  const graph = state.graph, view = state.graphView;
  if (!item || item.destroyed) return;
  const model = item.getModel(), member = kind === 'node' ? graph?.findById(model.id) : view.edgeItems.get(edgeKey(model));
  if (member !== item || state.graphLoading || layoutJob
    || view.exportDepth || state.graphSelection?.status?.().dragging || window.FundsCanvasEditor?.history?.status?.().busy) return;
  if (kind === 'node' ? model.id === view.hoveredAccount : edgeKey(model) === view.hoveredEdge) return;
  const previous = view.hoveredEdge;
  view.hoveredAccount = kind === 'node' ? model.id : null;
  view.hoveredEdge = kind === 'edge' ? edgeKey(model) : null;
  state.graphSelection?.setHover?.(kind === 'node' ? [model.id] : [model.source, model.target]);
  const container=$('#graphContainer');
  container.setAttribute?.('data-graph-hit',kind);
  container.style.cursor = kind === 'node' ? 'grab' : 'pointer';
  applyGraphEdgeDetail([previous, view.hoveredEdge].filter(Boolean));
  if (graph.get?.('autoPaint') !== false) graph.paint();
}
function installGraphLabelPicking(graph) {
  const canvas = graph.get?.('canvas');
  if (G6.version !== '4.8.19' || typeof canvas?.getShape !== 'function') return;
  const pick = canvas.getShape;
  const visible = work => state.graph === graph && !state.graphLoading && window.FundsGraphViewport?.withVisibleItems
    ? FundsGraphViewport.withVisibleItems(graph, state.graphView, work) : work();
  // G6 drag-canvas reads aggregate bounds *before* translating. Limit
  // both operations to the same visible groups as the Space gesture.
  const drag = graph.get('modeController')?.currentBehaves?.find(b => b.type === 'drag-canvas');
  if (typeof drag?.updateViewport === 'function' && window.FundsGraphViewport?.pan) {
    // G6 starts measuring at the first recognized drag event. Fast input
    // can already be many pixels from the press when it crosses that threshold.
    let press;
    graph.on('mousedown', event => {
      press = !event.item && event.originalEvent?.button === 0
        && Number.isFinite(event.clientX) && Number.isFinite(event.clientY)
        ? { x:event.clientX, y:event.clientY } : null;
    });
    const update = drag.updateViewport;
    drag.updateViewport = function (event) {
      if (press && this.origin) this.origin = press;
      press = null;
      if (graph === state.graph && !state.graphLoading && this.origin
        && FundsGraphViewport.translateSurface?.(graph, state.graphView,
          event.clientX-this.origin.x, event.clientY-this.origin.y, true)) {
        this.origin = { x:event.clientX, y:event.clientY };
        return;
      }
      const move = () => update.call(this, event);
      return graph === state.graph && !state.graphLoading ? FundsGraphViewport.pan(graph, state.graphView, move) : move();
    };
    const settle = () => {
      press = null;
      if (graph === state.graph && !graph.destroyed) finishGraphPan(graph);
    };
    graph.on('mouseup', () => { press = null; });
    graph.on('canvas:dragend', settle);
    window.addEventListener('blur', settle);
    state.graphDisposers.push(() => window.removeEventListener('blur', settle));
  }
  const drawRegion = canvas._drawRegion;
  if (typeof drawRegion === 'function') {
    canvas._drawRegion = function () {
      const view = state.graphView;
      // Direction changes during deep zoom dirty the hidden overview. Leave
      // that damage queued for the settled camera instead of painting the
      // entire old graph underneath the already complete preview.
      if (state.graph === graph && !view.exportDepth && view.gpu?.zooming) return;
      if (state.graph === graph && view.gpu?.settling && !view.exportDepth && view.clipResult
        && view.clipped.size>=2000 && this.get('refreshElements')?.length>=2000) {
        // The camera moved every item. The old and new dirty rectangles
        // together cover the entire surface, so just paint the new window.
        return visible(() => {
          for (const shape of this.get('refreshElements')) {
            if (!shape.destroyed) shape.set('hasChanged',false);
          }
          this._drawAll();
        });
      }
      if (state.graph === graph && !state.graphLoading && (view.movingArcs || view.arcPreview)) {
        const rendered = visible(() => FundsGraphViewport.drawLocalArcs?.(graph,this,view));
        if (rendered) return;
        // The transient strokes do not update G6's previous-paint bounds.
        // Reestablish them once on release, interruption or camera change.
        if (view.arcPreview) {
          view.arcPreview = false;
          return visible(() => this._drawAll());
        }
      }
      // Native batch paint uses one rectangle both to clear pixels and
      // to select overlapping shapes. Include old subpixel ink in the
      // clear, but query a wider band so the unmodified neighbors just
      // outside that clip can repaint their antialiased edges too.
      if (state.graph === graph && !view.exportDepth && !view.overviewMove && view.drawnNodes >= 8000
        && this.get('refreshElements')?.length > 128 && graph.getZoom() <= .1) {
        const measure = this._getRefreshRegion, box = measure.call(this);
        if (box) {
          const ctx = this.get('context'), {minX,minY,maxX,maxY} = box;
          ctx.save();
          try {
            ctx.beginPath(); ctx.rect(minX-4,minY-4,maxX-minX+8,maxY-minY+8); ctx.clip();
            this._getRefreshRegion = () => ({minX:minX-8,minY:minY-8,maxX:maxX+8,maxY:maxY+8});
            return visible(() => drawRegion.call(this));
          } finally {
            this._getRefreshRegion = measure;
            ctx.restore();
          }
        }
      }
      if (state.graph === graph && !state.graphLoading && view.clipResult && view.drawnNodes >= 8000
        && !view.exportDepth && graph.getZoom() <= .1
        && window.FundsGraphViewport?.drawOverviewRegion) {
        const gesture = view.overviewMove;
        return visible(() => FundsGraphViewport.drawOverviewRegion(graph, this, () => {
          if (gesture) { gesture.gpu?.release(gesture); gesture.rejected = true; }
          return drawRegion.call(this);
        }, gesture, view));
      }
      if (view.overviewMove) { view.gpu?.release(view.overviewMove); view.overviewMove.rejected = true; }
      return visible(() => drawRegion.call(this));
    };
  }
  // The pinned Canvas event adapter passes the native event into getShape.
  // Returning the owned text here keeps hover, mouse down/up, drag, click
  // and the menu on the same G6 item, including a crossing path underneath.
  canvas.getShape = function (x, y, event) {
    if (event && state.graph === graph && !state.graphLoading && !state.graphView.exportDepth) {
      // A held Space gesture belongs to the camera, even over dense geometry.
      if (state.graphSelection?.panMode?.() || state.graphView.surfacePan || state.graphView.gpu?.zooming) return null;
      // Mouse compatibility events round client coordinates. Preserve the
      // corresponding pointer sample for both hit testing and movement.
      const sample=state.graphSelection?.matchingPointer?.(event);
      if (sample) {
        x+=sample.x-event.clientX;
        y+=sample.y-event.clientY;
      }
      // G6 can also pick from document-level events during a gesture. Its
      // scene contains padded/offscreen shapes, but the bitmap stops here.
      if (x < 0 || y < 0 || x >= graph.getWidth?.() || y >= graph.getHeight?.()) return null;
      // The selection controller owns a held primary pointer. Re-picking
      // thousands of subpixel labels underneath it cannot change the owner.
      if ((state.graphView.drawnNodes >= 8000 || state.graphView.movingArcs) && ((event.type === 'mousemove' && (event.buttons & 1))
        || (event.type === 'mouseup' && state.graphSelection?.status?.().dragging))) {
        const held = state.graphSelection?.pointerItem?.();
        if (held && !held.destroyed) return held.getKeyShape();
      }
      const point = graph.getPointByCanvas(x, y);
      // These targets are already resolved in paint coordinates, including
      // the live dot hit discs. Traversing every G6 edge first adds input lag.
      const view=state.graphView;
      const native=()=>visible(()=>pick.call(this,x,y,event));
      const resolve=()=>view.drawnNodes>=8000 && view.clipIndex && window.FundsGraphViewport?.pickNearby
        ? FundsGraphViewport.pickNearby(graph,view,point.x,point.y,native) : native();
      return view.hitIndex?.pick(point.x,point.y,resolve) || resolve();
    }
    return event ? visible(() => pick.call(this, x, y, event)) : pick.call(this, x, y, event);
  };
}
function updateGraphHover(graph, event) {
  if (state.graph !== graph || state.graphView.edgeGesture || cancelAnnotationDrag || state.graphSelection?.hasPointer?.()) return;
  const item = event.item;
  if (!item || item.destroyed) clearGraphHover();
  else {
    const edge=!!item.getModel().source, view=state.graphView;
    hoverGraphItem(edge ? 'edge' : 'node', item);
    if (view.hoveredEdge || view.hoveredAccount) {
      const target=event.target?.get?.('name');
      const cursor=edge ? (isLabelShape(event.target) ? 'move' : 'pointer')
        : TRACE_NODE_DOT_SHAPES.includes(target) ? 'pointer' : 'grab';
      const style=$('#graphContainer').style;
      if (style.cursor!==cursor) style.cursor=cursor;
    }
  }
}
async function focusGraphItems(items, { binding, maxZoom, preferredZoom, readingEnvelope = false, allowHistoryBusy = false, flowId, surround, surroundZoom = .85 } = {}) {
  const token = binding || captureGraphLocation(), reason = graphLocationBlocker(allowHistoryBusy);
  if (reason) return { ok: false, reason };
  if (!currentGraphLocation(token)) return { ok: false, reason: '定位已取消，画布或视角已变化' };
  const graph = state.graph, targets = [...new Set(items)].filter(item => {
    const m = item?.getModel?.();
    return m && Number.isFinite(m.x) && Number.isFinite(m.y) && graph.findById?.(m.id) === item;
  });
  if (!targets.length || !state.graphCamera?.focus) return { ok: false, reason: '当前画布暂不可定位' };
  // Keep a precise search readable without selecting it or opening its editor.
  // Preview targets own the locate emphasis only. All enabled labels remain visible.
  const view = state.graphView, previews = new Set(targets.length <= 10 ? targets.map(item => item.getModel().id) : []);
  view.previewAccounts = previews;
  // Locating changes the camera only. Read the already measured geometry;
  // a graph still being initialized needs the initial label publication.
  if (!view.clipIndex) applyGraphLabels(false);
  const inverse = graphUnprojector();
  const frame = members => { let bounds = null; for (const item of members) {
    let box;
    if (readingEnvelope) {
      // Measure the full anchored text at its intended reading scale.
      const model = item.getModel(), body = graphRouteWorldBounds(FundsGraphLabelGeometry.nodeBodyBounds(item),inverse) || graphBodyWorld(item, inverse);
      const text = graphTextSize(model.fundsLabel ?? model.label, effectiveGraphLabelStyle('node', model.id));
      box = { minX: Math.min(body.minX, model.x - text.width / 2), minY: body.minY,
        maxX: Math.max(body.maxX, model.x + text.width / 2), maxY: body.maxY + 6 + text.height };
      const measured = labelShapes(item).find(shape => shape.get('name') === 'text-shape')?.getBBox?.();
      if (measured) {
        box.minX = Math.min(box.minX, model.x + measured.minX);
        box.maxX = Math.max(box.maxX, model.x + measured.maxX);
        box.minY = Math.min(box.minY, model.y + measured.minY);
        box.maxY = Math.max(box.maxY, model.y + measured.maxY);
      }
    } else box = graphIndexedBounds(item, 'node', inverse) || graphBodyWorld(item, inverse);
    if (!box || !Object.values(box).every(Number.isFinite)) continue;
    if (!bounds) bounds = { ...box };
    else { bounds.minX = Math.min(bounds.minX, box.minX); bounds.minY = Math.min(bounds.minY, box.minY);
      bounds.maxX = Math.max(bounds.maxX, box.maxX); bounds.maxY = Math.max(bounds.maxY, box.maxY); }
  } return bounds; };
  let bounds = frame(targets), whole = false;
  // A target opened with its canvas is shown in that canvas: the frame takes in every node while all of them stay
  // readable, and closes on the target only when the graph is too large for that.
  if (bounds && surround?.length > targets.length && surround.length <= 200) {
    const all = frame([...new Set([...targets, ...surround])].filter(item => graph.findById?.(item?.getModel?.()?.id) === item && item.isVisible?.() !== false));
    const container = $('#graphContainer')?.getBoundingClientRect?.();
    let fit = null;
    try { fit = all && container && FundsGraphLayout.fitViewport({ bounds: all, width: container.width, height: container.height,
      obstacles: graphFocusObstacles(), padding: 24, maxZoom: Math.min(preferredZoom ?? graph.getZoom(), maxZoom || Infinity) }); } catch (_) { /* The target alone is framed. */ }
    if (fit && fit.fits !== false && fit.zoom >= surroundZoom) { bounds = all; whole = true; }
  }
  if (!bounds) { if (view.previewAccounts === previews) view.previewAccounts.clear(); return { ok: false, reason: '节点位置尚未准备完成' }; }
  const point = targets.length === 1 && !whole ? targets[0].getModel()
    : { x: (bounds.minX + bounds.maxX) / 2, y: (bounds.minY + bounds.maxY) / 2 };
  const focus = { graph }; activeGraphFocus = focus;
  let result;
  try { result = await state.graphCamera.focus({ x: point.x, y: point.y }, {
    bounds, obstacles: graphFocusObstacles(), maxZoom, preferredZoom, duration: 320,
    isCurrent: () => currentGraphLocation(token, false) && !graphLocationBlocker(allowHistoryBusy),
    onFrame: () => {
      // Submit camera clipping and boundary placement in the same frame.
      const autoPaint = graph.get?.('autoPaint') !== false;
      graph.setAutoPaint(false);
      try { applyGraphViewport(); state.graphSelection?.refresh(); }
      finally { graph.setAutoPaint(autoPaint); }
    },
    onFinish: () => { if (currentGraphLocation(token, false)) { scheduleGraphViewport(); state.graphSelection?.refresh(); } }
  }); } finally { if (activeGraphFocus === focus) activeGraphFocus = null; }
  if (!result.ok && view.previewAccounts === previews) { view.previewAccounts.clear(); scheduleGraphLabels(); }
  if (result.ok && (flowId != null || targets.length === 1) && currentGraphLocation(token, false) && view.previewAccounts === previews)
    showGraphLocateFeedback(targets, { flowId });
  const messages = { 'unavailable-space': '当前浮层遮挡了可用区域，请关闭部分浮层后定位', hidden: '页面已切换，定位已取消',
    superseded: '已改为定位最新搜索结果', resized: '画布尺寸已变化，定位已取消', 'camera-changed': '视角已由手动操作接管' };
  return result.ok ? result : { ok: false, reason: messages[result.reason] || '定位已取消，可再次搜索' };
}
async function locateGraphAccount(account, { binding } = {}) {
  if (binding && !currentGraphLocation(binding)) return { ok: false, reason: '定位已取消，画布或视角已变化' };
  const available = graphAccountAvailability(account);
  if (!available.visible) return { ok: false, reason: available.reason };
  return focusGraphItems([state.graph.findById(String(account))], { binding, preferredZoom: Math.max(.85, state.graph.getZoom?.() || 1) });
}
async function locateGraphFields(fields, { binding, flowId, quiet = false } = {}) {
  if (binding && !currentGraphLocation(binding)) return { ok: false, reason: '定位已取消，画布或视角已变化' };
  const tokens = Object.entries(fields || {}).filter(([, value]) => String(value ?? '').trim())
    .map(([kind, value]) => [kind, kind.startsWith('exact') ? String(value).trim() : String(value).trim().toLocaleLowerCase()]);
  const related = graphFlowItems(flowId).nodes;
  if (!tokens.length && !related.length) return { ok: false, reason: '本次查询没有账户定位条件' };
  const nodes = state.lastGraph.nodes, matches = new Set();
  for (const [kind, query] of tokens) {
    if (kind === 'exactAccount' || kind === 'exactCounterparty') {
      for (const node of nodes) if (String(node.account ?? node.id) === query) matches.add(String(node.account ?? node.id));
      continue;
    }
    const numbers = node => [node.account ?? node.id, node.display_account, node.account_number, ...(node.cards || [])]
      .filter(value => typeof value === 'string').map(value => value.toLocaleLowerCase());
    const exact = kind !== 'name' ? nodes.filter(node => numbers(node).includes(query)) : [];
    const candidates = exact.length ? exact : nodes.filter(node => kind === 'name' ? String(node.name || '').toLocaleLowerCase().includes(query)
      : kind === 'account' ? numbers(node).some(value => value.includes(query))
      : numbers(node).some(value => value.includes(query)) || String(node.name || '').toLocaleLowerCase().includes(query)
        || (['entity', 'counterparty'].includes(kind) && String(node.id_no || '').toLocaleLowerCase().includes(query)));
    for (const node of candidates) matches.add(String(node.account ?? node.id));
  }
  const visible = related.length ? related.map(item => item.getModel().id) : [...matches].filter(id => graphAccountAvailability(id).visible);
  let result;
  if (!visible.length) result = { ok: false, reason: matches.size ? '匹配账户不在当前显示范围；查询结果已保留，可调整图内显示条件后定位' : '当前追踪图中没有匹配账户；查询结果已保留' };
  else if (visible.length > 100) result = { ok: false, reason: `当前画布匹配 ${fmtCount(visible.length)} 个账户，请补全账号或户名后定位` };
  else result = await focusGraphItems(visible.map(id => state.graph.findById(id)), { binding, flowId, preferredZoom: Math.max(.85, state.graph.getZoom?.() || 1) });
  if (!quiet && !result.ok && (!binding || currentGraphLocation(binding, false))) toast(result.reason, 'info');
  return result;
}
window.FundsGraphLocator = Object.freeze({ capture: captureGraphLocation, availability: graphAccountAvailability,
  previewAccount: locateGraphAccount, previewFields: locateGraphFields });

function installNodeFinder() {
  if (!window.FundsNodeFinder || nodeFinderWorkspace) return;
  let cached = null, accounts = [], finderPreview = null;
  const read = () => {
    const graph = state.graph, view = state.graphView, binding = JSON.stringify(caseContext());
    const ready = !!state.caseId && !!graph && !state.graphLoading, dataRevision = window.FundsEntitySearch?.revision || 0;
    if (!cached || cached.dataRevision !== dataRevision || cached.graph !== graph || cached.revision !== view.revision || cached.ready !== ready || cached.binding !== binding) {
      cached = { graph, revision: view.revision, ready, binding, dataRevision };
      accounts = ready ? graph.getNodes().filter(item => !view.index || view.index.nodeIds.has(item.getModel().id))
        .map(item => { const model = item.getModel(); return { account: String(model.id), displayAccount: model.data?.display_account, accountNumber: model.data?.account_number, ...(model.data?.cards?.length ? { cards: model.data.cards } : {}), name: String(model.data?.name || ''), ...(model.data?.id_no ? { idNo: String(model.data.id_no) } : {}) }; })
        .sort((a, b) => a.account.localeCompare(b.account)) : [];
    }
    return { binding, revision: view.revision, source: graph, ready, accounts, recent: [...view.recentNodeIds || []] };
  };
  const current = snapshot => {
    const next = read();
    return snapshot.binding === next.binding && snapshot.revision === next.revision && snapshot.source === next.source && next.ready;
  };
  nodeFinderWorkspace = window.FundsNodeFinder.create({ read, formatCount: fmtCount, blocker: graphLocationBlocker,
    locate: (ids, snapshot) => {
      if (!current(snapshot)) return { ok: false, reason: '画布已更新，请重新查找' };
      const graph = state.graph, visible = new Set(read().accounts.map(item => item.account));
      if (!ids.length || ids.some(id => !visible.has(id))) return { ok: false, reason: '匹配账户已不在当前显示范围' };
      const result = focusGraphItems(ids.map(id => graph.findById(id)), { binding: captureGraphLocation(),
        readingEnvelope: ids.length === 1, preferredZoom: Math.max(ids.length === 1 ? 1.25 : .85, graph.getZoom?.() || 1) });
      finderPreview = state.graphView.previewAccounts;
      return result;
    },
    select: (ids, snapshot) => {
      if (!current(snapshot)) return { ok: false, reason: '画布已更新，请重新查找' };
      const reason = neighborhoodBlocker();
      if (reason) return { ok: false, reason: reason.replace('查看邻域', '选中结果').replace('应用', '选择') };
      const visible = new Set(read().accounts.map(item => item.account));
      if (!ids.length || ids.some(id => !visible.has(id))) return { ok: false, reason: '匹配账户已不在当前显示范围' };
      if (ids.length === 1) state.graphSelection?.select(ids[0], { foreground: true });
      else state.graphSelection?.rebind(ids);
      return { ok: true };
    },
    cancel: () => {
      state.graphCamera?.cancelFocus?.('search'); clearGraphLocateFeedback();
      if (state.graphView.previewAccounts?.size) { state.graphView.previewAccounts.clear(); scheduleGraphLabels(); }
    },
    clearPreview: () => {
      if (finderPreview && state.graphView.previewAccounts === finderPreview) {
        clearGraphLocateFeedback(); finderPreview.clear(); finderPreview = null; scheduleGraphLabels();
      }
    }
  });
  window.FundsNodeFinderActions = Object.freeze({ update: () => nodeFinderWorkspace.update(), getState: () => nodeFinderWorkspace.getState(),
    search: query => { nodeFinderWorkspace.open(); return nodeFinderWorkspace.search(query); }, locateNew: () => nodeFinderWorkspace.locateNew() });
  for (const event of ['funds:graph-metric', 'funds:main-accounts-state']) window.addEventListener(event, () => nodeFinderWorkspace.update());
}
function labelViewport(rect) {
  return rect && rect.maxX > rect.minX && rect.maxY > rect.minY ? rect : null;
}
function indexNodeHit(item, shape, key, priority, box = shape?.getBBox?.()) {
  const { x, y, id } = item.getModel();
  const bounds = box && { minX: box.minX + x, minY: box.minY + y, maxX: box.maxX + x, maxY: box.maxY + y };
  state.graphView.hitIndex?.put(key + id, bounds, shape, item, priority);
  return bounds;
}
// The few accounts everyone else gathers around keep readable names when a
// large canvas is zoomed out. The text itself and the saved canvas are
// unchanged, and a name only grows into the clear space around its account.
const CENTER_NAME_PIXELS=11, CENTER_NAME_LIMIT=12, enlargedNames=new WeakMap();
function graphCenters(view) {
  const index=view.index;
  if(view.centerIndex===index)return view.centers;
  view.centerIndex=index; view.centerZoom=null; view.centers=new Set();
  if(!index?.neighbors||index.nodeIds.size<40||index.nodeIds.size>=8000)return view.centers;
  for(const id of index.nodeIds) {
    const near=index.neighbors.get(id);let own=0;
    if((near?.size||0)<8)continue;
    for(const other of near)if((index.neighbors.get(other)?.size||0)===1&&++own===4)break;
    if(own===4)view.centers.add(id);
  }
  return view.centers;
}
function centerNameScale(item, text, style, zoom) {
  const view=state.graphView, wanted=Math.min(CENTER_NAME_LIMIT,CENTER_NAME_PIXELS/(style.fontSize*zoom));
  // Neighbours are not indexed while a scene is being rebuilt. Look again after.
  if(!view.clipIndex)view.centerZoom=null;
  if(!(wanted>1.02)||view.exportDepth||view.fitting||!view.clipIndex)return 1;
  const {id,x,y}=item.getModel(), size=graphTextSize(String(text.attr('text')??''),style);
  const half=size.width/2, top=item.getKeyShape().getBBox().maxY;
  let scale=wanted;
  const area={minX:x-half*wanted,maxX:x+half*wanted,minY:y+top,maxY:y+top+size.height*wanted+6};
  for(const other of view.clipIndex.query(area).nodeIds) {
    if(other===id)continue;
    const near=view.nodeItems.get(other), m=near?.getModel(), key=near?.getKeyShape?.()?.getBBox?.();if(!key)continue;
    const label=graphTextSize(m.fundsLabel??m.label??'',effectiveGraphLabelStyle('node',other)), reach=Math.max(key.maxX,label.width/2);
    if(m.y+key.maxY+label.height<=y+top)continue;
    scale=Math.min(scale,Math.max((Math.abs(m.x-x)-reach)/half,(m.y+key.minY-y-top-6)/size.height));
  }
  return Math.max(1,Math.floor(scale*20)/20);
}
function sizeCenterName(item, zoom) {
  const id=item.getModel().id, center=graphCenters(state.graphView).has(id), enlarged=enlargedNames.get(state.graph);
  if(!center&&!enlarged?.has(id))return false;
  const text=labelShapes(item).find(shape=>shape.get('name')==='text-shape');if(!text)return false;
  const style=effectiveGraphLabelStyle('node',id), scale=center?centerNameScale(item,text,style,zoom):1;
  if(scale===1)enlarged?.delete(id);
  else if(enlarged)enlarged.add(id);
  else enlargedNames.set(state.graph,new Set([id]));
  if(text.attr('fontSize')===style.fontSize*scale)return false;
  text.attr({fontSize:style.fontSize*scale,lineHeight:style.lineHeight*scale});
  return true;
}
// A changed zoom only touches these names, never every label on the canvas.
function refreshCenterNames(zoom) {
  const view=state.graphView, centers=graphCenters(view);let changed=false;
  if(view.centerZoom===zoom)return false;
  // Text is measured on the finished shapes, never on travelling ones.
  window.FundsGraphMotion?.finish(state.graph);
  view.centerZoom=zoom;
  for(const id of new Set([...centers,...enlargedNames.get(state.graph)||[]])) {
    const item=view.nodeItems.get(id);
    if(!item||item.passive||!sizeCenterName(item,zoom))continue;
    syncGraphNodeLabel(item,zoom);syncTraceNodeDot(item);changed=true;
  }
  return changed;
}
function syncGraphNodeLabel(item, zoom) {
  state.graphView.syncHidden?.(item);
  indexNodeHit(item, item.getKeyShape?.(), 'body:', 2);
  if (item.passive) {
    const text=item.getContainer().getChildren()[1];
    indexNodeHit(item,text,'node-text:',1);
    return;
  }
  sizeCenterName(item, zoom);
  const result = FundsGraphLabelGeometry.placeNode(item, { zoom });
  const text = result.bbox && labelShapes(item).find(shape => shape.get('name') === 'text-shape');
  if (text) {
    FundsGraphLabelGeometry.useTextLineHit?.(text, graphLabelContext());
    if (typeof G6!=='undefined' && G6.version==='4.8.19') window.FundsGraphViewport?.prepareLabel?.(text);
  }
  indexNodeHit(item, text, 'node-text:', 1, result.bbox);
  const { id, x, y } = item.getModel(), box = result.bbox;
  if (box) state.graphView.clipIndex?.include('node', id, {
    minX:box.minX+x,maxX:box.maxX+x,minY:box.minY+y,maxY:box.maxY+y,
  });
}
function applyGraphLabels(paint = true, { clipToViewport = true, changed } = {}) {
  const graph = state.graph, view = state.graphView;
  if (!graph || !view.index) return;
  window.FundsGraphMotion?.finish(graph);
  const autoPaint = graph.get?.('autoPaint') !== false;
  if (paint) graph.setAutoPaint(false);
  try {
    clearTimeout(view.labelTimer); view.labelTimer = null;
    if (!view.nodeItems.size) for (const n of graph.getNodes()) view.nodeItems.set(n.getModel().id, n);
    if (!view.edgeItems.size) for (const e of graph.getEdges()) view.edgeItems.set(edgeKey(e.getModel()), e);
    const zoom = graph.getZoom?.() || 1;
    applyGraphEdgeDetail();
    for (const [kind, items, labeled] of [['node', view.nodeItems, view.labeledNodes], ['edge', view.edgeItems, view.labeledEdges]]) {
      for (const key of changed ? changed[kind] : items.keys()) {
        const item = items.get(key);
        if (!item) continue;
        resetAutoLabelOffset(item);
        const model = item.getModel();
        model.fundsLabel ??= model.label ?? '';
        const label = model.fundsLabel || undefined;
        if (model.label !== label) graph.updateItem(item, { label });
        if (label) {
          labeled.add(key);
          setLabelShapes(item, true);
        } else labeled.delete(key);
        if (kind === 'edge') syncGraphEdgeLabel(item);
        else syncGraphNodeLabel(item, zoom);
      }
    }
    view.policy = { nodeIds: view.labeledNodes, edgeKeys: view.labeledEdges };
    renderNodeAnnotations(false);
    syncGraphDisplayDecorations();
    refreshSelectedEdgeAppearance();
    if (view.clipIndex && clipToViewport) applyGraphViewport();
    updateGraphViewStatus();
  } finally { if (paint) { graph.setAutoPaint(autoPaint); if (autoPaint) graph.paint(); } }
}
function graphViewportRect(graph = state.graph) {
  if (!graph?.getPointByCanvas) return null;
  const c = $('#graphContainer');
  const a = graph.getPointByCanvas(0, 0), b = graph.getPointByCanvas(c.clientWidth, c.clientHeight);
  return { minX: Math.min(a.x,b.x), minY: Math.min(a.y,b.y), maxX: Math.max(a.x,b.x), maxY: Math.max(a.y,b.y) };
}
function restoreGraphClipping(view = state.graphView) {
  view.gpu?.stop();
  window.FundsGraphViewport?.finishSurface?.(view, false);
  for (const item of view.clipped) { try { setGraphItemVisible(view, item, true); } catch (_) { /* disposed graph */ } }
  view.panDeferred = false; view.syncHidden = null;
  view.clipped.clear();
  view.clipResult = null; view.drawList = null;
}
function graphUnprojector() {
  const graph=state.graph;
  if (!graph?.getPointByCanvas) return null;
  const o=graph.getPointByCanvas(0,0), x=graph.getPointByCanvas(1,0), y=graph.getPointByCanvas(0,1);
  if (![o.x,o.y,x.x,x.y,y.x,y.y].every(Number.isFinite)) return null;
  return (a,b)=>({x:o.x+a*(x.x-o.x)+b*(y.x-o.x),y:o.y+a*(x.y-o.y)+b*(y.y-o.y)});
}
function graphItemBounds(item, unproject = graphUnprojector()) {
  state.graphView.syncHidden?.(item);
  const b=item.getContainer?.()?.getCanvasBBox?.();
  if (!b || !unproject || ![b.minX,b.minY,b.maxX,b.maxY].every(Number.isFinite)) return null;
  return graphRouteWorldBounds(b, unproject);
}
function graphIndexedBounds(item, kind, unproject) {
  const actual=graphItemBounds(item,unproject), label=graphLabelBounds(item,kind,false);
  if(!label || !unproject)return actual;
  const a=unproject(label.minX,label.minY),b=unproject(label.maxX,label.maxY);
  const estimated={minX:Math.min(a.x,b.x),minY:Math.min(a.y,b.y),maxX:Math.max(a.x,b.x),maxY:Math.max(a.y,b.y)};
  if(!actual)return estimated;
  return {minX:Math.min(actual.minX,estimated.minX),minY:Math.min(actual.minY,estimated.minY),
    maxX:Math.max(actual.maxX,estimated.maxX),maxY:Math.max(actual.maxY,estimated.maxY)};
}
function graphWorkspaceBounds(includeHiddenLabels=true) {
  const graph=state.graph, inverse=graphUnprojector();
  if(!graph || !inverse)return null;
  let bounds=null;
  for(const [items,kind] of [[graph.getNodes(),'node'],[graph.getEdges(),'edge']])for(const item of items) {
    state.graphView.syncHidden?.(item);
    const boxes=includeHiddenLabels?[graphIndexedBounds(item,kind,inverse)]:[
      item.getKeyShape?.()?.getCanvasBBox?.(),
      ...(item.getModel().label!==undefined?labelShapes(item).filter(shape=>shape.get('visible')!==false).map(shape=>shape.getCanvasBBox?.()):[])
    ].filter(Boolean).map(box=>{
      const a=inverse(box.minX,box.minY),b=inverse(box.maxX,box.maxY);
      return {minX:Math.min(a.x,b.x),minY:Math.min(a.y,b.y),maxX:Math.max(a.x,b.x),maxY:Math.max(a.y,b.y)};
    });
    for(const box of boxes) {
      if(!box || ![box.minX,box.minY,box.maxX,box.maxY].every(Number.isFinite))continue;
      if(!bounds)bounds={...box};
      else {bounds.minX=Math.min(bounds.minX,box.minX);bounds.minY=Math.min(bounds.minY,box.minY);
        bounds.maxX=Math.max(bounds.maxX,box.maxX);bounds.maxY=Math.max(bounds.maxY,box.maxY);}
    }
  }
  return bounds;
}
function graphWorkspaceObstacles({width,height}) {
  const container=$('#graphContainer'), dx=width-container.clientWidth,dy=height-container.clientHeight;
  return graphChromeObstacles().map(obstacle=>{
    const x=obstacle.key==='chrome:legend'?0:dx, y=dy;
    const box=obstacle.bounds;
    return {...obstacle,bounds:{minX:box.minX+x,maxX:box.maxX+x,minY:box.minY+y,maxY:box.maxY+y}};
  });
}
function paintWorkspaceResize(graph) {
  // The pinned G6 4.8.19 Canvas clears its bitmap in changeSize, but paint()
  // only queues the next rAF. ResizeObserver runs after that frame's rAF.
  // Flush this renderer's full draw before paint so chrome cannot expose an
  // empty frame. Keep the private seam version/feature guarded; vendor stays pinned.
  if(graph!==state.graph || graph?.destroyed || state.graphView.exportDepth
    || typeof G6==='undefined' || G6.version!=='4.8.19')return false;
  const canvas=graph.get?.('canvas');
  if(canvas?.get?.('el')?.tagName!=='CANVAS' || typeof canvas._clearFrame!=='function' || typeof canvas._drawAll!=='function')return false;
  try {canvas._clearFrame();canvas._drawAll();return true;}
  catch (_) {graph.paint?.();return false;}
}
function graphMinimapNode(item) {
  const m = item.getModel();
  return {id:m.id,x:m.x,y:m.y,size:m.size,isMain:m.data?.is_main===1};
}
function rebuildGraphViewport({ labelsReady = false, retained, changed } = {}) {
  const graph = state.graph, view = state.graphView;
  if (!graph) return;
  // renderGraph has just populated both maps from this generation. Other
  // callers can replace G6 items without going through that render.
  if (!labelsReady || !view.nodeItems.size) view.nodeItems = new Map(graph.getNodes().map(n => [n.getModel().id,n]));
  if (!labelsReady || !view.edgeItems.size) view.edgeItems = new Map(graph.getEdges().map(e => [edgeKey(e.getModel()),e]));
  view.drawList = null;
  view.hitIndex?.setNodeOrder(graph.get?.('nodeGroup')?.getChildren?.());
  view.hitIndex?.setEdgeOrder?.(graph.get?.('edgeGroup')?.getChildren?.());
  if (!labelsReady) renderNodeAnnotations(false);
  const unproject=graphUnprojector();
  const measureNode=n=>({...graphMinimapNode(n),bounds:graphItemBounds(n,unproject)});
  const measureEdge=(key,e)=>{
    const m = e.getModel();
    return {source:m.source,target:m.target,controlPoints:m.controlPoints,bounds:graphItemBounds(e,unproject),
      labelBounds:view.edgeLabelGeometry.get(key)?.bounds,...state.edgeSnapshotLabels[key]};
  };
  let nodes;
  if (changed && retained?.clip?.patch && !view.exportDepth && !annotationList().length) {
    const deltaNodes=[], deltaEdges=[];
    for (const id of changed.node) {
      const item=view.nodeItems.get(id);
      if (item) deltaNodes.push(measureNode(item));
    }
    for (const key of changed.edge) {
      const item=view.edgeItems.get(key);
      if (item) deltaEdges.push(measureEdge(key,item));
    }
    view.clipIndex=retained.clip;
    view.clipIndex.patch(deltaNodes,deltaEdges,id=>view.nodeItems.get(id)?.getModel(),
      changed.removedNodes,changed.removedEdges);
    if (minimapExpanded) nodes=graph.getNodes().map(graphMinimapNode);
  } else {
    if (window.FundsGraphViewport?.prepareItem && view.nodeItems.size >= 8000) {
      // Stream measured extents directly into the packed index. Do not
      // keep a second scene of boxes or seed a closed minimap.
      view.clipIndex = FundsGraphViewport.build({live: {
        nodes:view.nodeItems, edges:view.edgeItems, measureNode, measureEdge,
      }});
      if (minimapExpanded) nodes=graph.getNodes().map(graphMinimapNode);
    } else {
      nodes=Array.from(view.nodeItems.values(),measureNode);
      const edges=Array.from(view.edgeItems,([key,e])=>measureEdge(key,e));
      view.clipIndex = typeof FundsGraphViewport === 'undefined' ? null : FundsGraphViewport.build({nodes,edges});
    }
  }
  view.clipResult = null;
  if (view.nodeItems.size >= 8000 && !view.gpu && window.FundsGraphGPU && G6.version === '4.8.19') {
    let previewDirections = false;
    view.gpu = FundsGraphGPU.create(graph,
      () => graph === state.graph && view === state.graphView && !graph.destroyed && !view.exportDepth,
      requireFull => graphCameraInteractionAllowed() && !state.graphSelection?.hasPointer?.()
        && view.nodeItems.size>=8000 && !view.surfacePan && (view.drawnNodes>=8000 || graph.getZoom()>.1) && (!requireFull || !view.clipped.size),
      (scale,dx,dy,matrix,local) => {
        state.graphSelection?.positionHalo?.(scale,dx,dy);
        const zoom = matrix && matrix[0]*scale;
        let items;
        if (view.clipIndex && (local ? zoom>=.1 : zoom>=.14 && scale>2)) {
          const x = matrix[6]*scale+dx, y = matrix[7]*scale+dy;
          items = view.clipIndex.query({minX:-x/zoom,minY:-y/zoom,
            maxX:(graph.getWidth()-x)/zoom,maxY:(graph.getHeight()-y)/zoom},120/zoom);
          items.localDirections = zoom>=.35 && view.edgeDensityMode && items.nodeIds.size<=80;
        }
        if (previewDirections || items?.localDirections) applyGraphEdgeDetail([],items);
        previewDirections = !!items?.localDirections;
        if (!items) return null;
        const groups=new Set();
        for (const key of items.edgeKeys) groups.add(view.edgeItems.get(key)?.getContainer());
        for (const id of items.nodeIds) groups.add(view.nodeItems.get(id)?.getContainer());
        return groups;
      },
      matrix => FundsGraphViewport.commitZoom(graph,view,matrix,
        () => graph===state.graph && view===state.graphView && !graph.destroyed));
  }
  // Link while the initial graph settles. Never block a drag waiting for
  // shader compilation on implementations with parallel linking.
  if (view.index?.incidentEdges?.maxDegree>=512) view.gpu?.prepareFan?.();
  view.minimapDirty = !nodes;
  if (nodes) state.minimap?.setData({nodes});
  applyGraphViewport();
  state.graphSelection?.refresh();
}
function setGraphItemVisible(view, item, visible) {
  if (!item) return false;
  const group = item.getContainer?.(), clipped = view.clipped.has(item);
  if (visible) {
    if (!clipped && group?.get?.('visible') !== false) return false;
    view.syncHidden?.(item);
    if (view.panDeferred) group?.applyMatrix?.(group.get('parent').getTotalMatrix());
    group?.show?.();
    view.clipped.delete(item);
  } else {
    if (clipped) return false;
    group?.hide?.();
    view.clipped.add(item);
  }
  return true;
}
function applyGraphViewport(labels = false) {
  const graph = state.graph, view = state.graphView;
  if (!graph || !view.clipIndex || view.exportDepth) return;
  const rect = graphViewportRect(graph), zoom = graph.getZoom() || 1, padding = 120 / zoom;
  const autoPaint=graph.get?.('autoPaint')!==false;
  graph.setAutoPaint(false);
  let changed=false;
  try {
    if (annotationList().length && view.annotationZoom !== zoom) {
      renderNodeAnnotations(false);
      changed = true;
    }
    changed = refreshCenterNames(zoom) || changed;
    // During a captured translation the 120px overscan remains a conservative
    // superset until the camera consumes most of that band. Geometry changes
    // and scale changes always invalidate the reuse.
    const last = view.clipResult;
    if (view.panDeferred && rect && last?.rect && last.zoom === zoom && last.version === view.clipIndex.version
      && Math.abs(rect.minX - last.rect.minX) <= padding * .75 && Math.abs(rect.minY - last.rect.minY) <= padding * .75
      && Math.abs(rect.maxX - last.rect.maxX) <= padding * .75 && Math.abs(rect.maxY - last.rect.maxY) <= padding * .75) {
      view.viewportRect = labelViewport(rect);
      state.minimap?.setViewport(rect);
      return;
    }
    const full = view.clipIndex.containsAll(rect,padding);
    const result = full ? {nodeIds:view.index.nodeIds,edgeKeys:view.index.edgeKeys,full:true} : view.clipIndex.query(rect,padding);
    const previous = view.clipResult;
    if (full) {
      for (const item of view.clipped) changed = setGraphItemVisible(view, item, true) || changed;
    } else for (const [items, before, after] of [[view.nodeItems, previous?.nodeIds, result.nodeIds], [view.edgeItems, previous?.edgeKeys, result.edgeKeys]]) {
      if (!before) {
        for (const [id, item] of items) changed = setGraphItemVisible(view, item, after.has(id)) || changed;
      } else {
        for (const id of before) if (!after.has(id)) changed = setGraphItemVisible(view, items.get(id), false) || changed;
        for (const id of after) if (!before.has(id)) changed = setGraphItemVisible(view, items.get(id), true) || changed;
      }
    }
    if (changed) view.drawList = null;
    result.rect = rect; result.zoom = zoom; result.version = view.clipIndex.version;
    result.localDirections = !full && view.index.edgeKeys.size > 1000 && zoom >= .35
      && result.nodeIds.size <= 80;
    view.clipResult=result; view.drawnNodes=result.nodeIds.size; view.drawnEdges=result.edgeKeys.size;
    if (result.localDirections || previous?.localDirections) {
      applyGraphEdgeDetail();
      changed = true;
    }
    view.viewportRect = labelViewport(rect);
    if (labels) applyGraphLabels(false);
    state.minimap?.setViewport(rect);
  } finally {
    graph.setAutoPaint(autoPaint);
    if (autoPaint && (changed || labels)) graph.paint();
  }
}
function scheduleGraphViewport() {
  const graph=state.graph,view=state.graphView,context=caseContext(),revision=view.revision;
  if (view.exportDepth || view.viewportFrame != null || typeof requestAnimationFrame !== 'function') return;
  view.viewportFrame=requestAnimationFrame(() => {
    view.viewportFrame=null;
    if (graph!==state.graph || view!==state.graphView || revision!==view.revision || !isCurrentCase(context)) return;
    applyGraphViewport();
  });
}
function scheduleGraphLabels() {
  const graph = state.graph, view = state.graphView, context = caseContext(), revision = view.revision;
  clearTimeout(view.labelTimer);
  view.labelTimer = setTimeout(() => {
    if (view !== state.graphView || graph !== state.graph || revision !== view.revision || !isCurrentCase(context)) return;
    applyGraphLabels();
  }, 0);
}
function neighborhoodBlocker(ignoreHistory = false) {
  const context = caseContext(), camera = graphLocationBlocker(ignoreHistory);
  if (camera) return camera.replace('定位', '应用');
  if (layoutJob) return '画布布局正在处理，请稍后查看邻域';
  if (window.FundsDataToolsActions?.blocked(context) || window.FundsMainAccountsActions?.blocked(context)) return '案件资料操作尚未结束，请先完成或核对';
  const cases = caseWorkspace?.status(), canvas = window.FundsCanvasActions?.status(), exported = exportWorkspace?.status();
  if (cases?.pending || cases?.phase === 'unknown' || canvas?.pending || canvas?.unknown || exported?.pending || batchView.deleting) return '案件或画布正在处理，请稍后应用';
  if ([...accountDataWrites].some(write => String(write.caseId) === String(context.caseId)) || nodeWrites.size || pcState.binding
    || nodeConfirmation || nodeWorkspace?.confirming || ['loading','removing'].includes(nodeWorkspace?.phase)) return '账户资料正在处理，请稍后应用';
  if (hasNodeDrafts()) return '账户资料有未保存修改，请先保存或放弃后再查看邻域';
  return '';
}
function installNeighborhood() {
  if (!window.FundsNeighborhood || neighborhoodWorkspace) return;
  let source = null, accounts = [];
  neighborhoodWorkspace = window.FundsNeighborhood.create({
    read: () => {
      const view = state.graphView;
      if (source !== state.lastGraph) {
        source = state.lastGraph; accounts = source.nodes.map(node => ({ account: String(node.account ?? node.id), name: node.name || '',
          displayAccount: node.display_account || node.account_number || String(node.account ?? node.id) }));
      }
      const index = view.fullIndex || FundsGraphView.createIndex(source);
      const adjacent = view.direction === 'in' ? index.incoming : view.direction === 'out' ? index.outgoing : index.neighbors;
      const neighbors = adjacent.get(view.root) || new Set();
      return { binding: JSON.stringify(caseContext()), ready: !!state.caseId && !!state.graph && !state.graphLoading,
        revision: view.revision, source, graph: source, presentation: state.presentation, accounts,
        applied: { root: view.visibleIds ? view.root || '' : '', name: view.root ? accounts.find(node => node.account === view.root)?.name || '' : '',
          direction: view.direction, nodes: view.index?.nodeIds.size || 0, edges: view.index?.edgeKeys.size || 0,
          expanded: view.visibleIds ? [...neighbors].filter(id => view.visibleIds.has(id)).length : 0,
          remaining: view.visibleIds ? [...neighbors].filter(id => !view.visibleIds.has(id)).length : 0, totalNeighbors: neighbors.size } };
    },
    blocker: () => neighborhoodBlocker(), formatCount: fmtCount,
    preview: ({ account, direction }, snapshot) => {
      const result = FundsGraphView.neighborhood(FundsGraphView.createIndex(snapshot.graph), account, { direction, limit: 50 });
      const display = FundsGraphPresentation.displayData(snapshot.graph, snapshot.presentation, result.nodeIds);
      return { nodes: display.stats.visibleNodes, edges: display.stats.visibleEdges, rootFound: result.rootFound, remaining: result.remaining };
    },
    locate: (account, binding) => binding === JSON.stringify(caseContext()) ? locateGraphAccount(account) : { ok: false, reason: '画布已切换，请重新搜索' },
    commit: async ({ account, direction }, binding) => {
      if (binding !== JSON.stringify(caseContext()) || neighborhoodBlocker()) return false;
      return await exploreNeighborhood(account, true, { direction }) === true;
    },
    expand: async binding => {
      if (binding !== JSON.stringify(caseContext()) || neighborhoodBlocker()) return false;
      return await exploreNeighborhood(state.graphView.root, false, { direction: state.graphView.direction }) === true;
    }
  });
  window.FundsNeighborhoodActions = Object.freeze({ update: () => neighborhoodWorkspace.update(), getState: () => neighborhoodWorkspace.getState() });
  for (const event of ['funds:graph-metric','funds:main-accounts-state']) window.addEventListener(event, () => neighborhoodWorkspace.update());
  document.addEventListener('funds:toolbar-menu-change', () => {
    if (activeGraphFocus?.graph === state.graph) state.graphCamera?.cancelFocus?.('overlay-changed');
  });
}
async function exploreNeighborhood(account, reset = false, options = {}) {
  const reason = neighborhoodBlocker(true);
  if (reason) { toast(reason, 'err'); return false; }
  account = String(account ?? '').trim();
  const view = state.graphView;
  if (!view.fullIndex) view.fullIndex = FundsGraphView.createIndex(state.lastGraph);
  const direction = ['both','in','out'].includes(options.direction) ? options.direction
    : !reset && view.visibleIds && view.root === account ? view.direction : 'both';
  const continuing=!reset&&view.visibleIds&&view.root===account&&view.direction===direction;
  const previousVisible=continuing?new Set(view.visibleIds):null;
  const result = FundsGraphView.neighborhood(view.fullIndex, account, { direction, limit: 50,
    visible: continuing ? view.visibleIds : null });
  if (!result.rootFound) { toast('当前追踪图谱中未找到该账号，请输入完整账号', 'err'); return false; }
  savePositions(); closeDrawer();
  view.visibleIds = result.nodeIds; view.root = account; view.direction = direction; view.remaining = result.remaining;
  view.recentNodeIds=previousVisible?new Set([...result.nodeIds].filter(id=>!previousVisible.has(id))):new Set();
  view.selectedAccount = account; view.hoveredAccount = null;
  if (!neighborhoodWorkspace) $('#neighborAccount').value = account;
  state.forceFit = false;
  graphMetric('request', { reason: 'neighborhood' });
  renderGraph();
  // Continued expansion preserves the user's mental map; changing the center
  // uses the same camera path as explicit search, with no node relayout.
  if (!continuing && graphAccountAvailability(account).visible) {
    await focusGraphItems([state.graph.findById(account)], { allowHistoryBusy: true, preferredZoom: Math.max(.85, state.graph.getZoom?.() || 1) });
  }
  return true;
}
function showGraphOverview() {
  return applyGraphOverview();
}

function applyGraphOverview() {
  savePositions(); closeDrawer();
  window.FundsInvestigation?.resetPreview?.();
  state.presentation = newGraphPresentation({ ...state.presentation, relationFilter: {}, hiddenAccounts: [], onlyAccounts: null,
    timeWindow:{start:'',end:'',includeUndated:true} });
  const mode = state.graphView.labelMode,autoRoutes=state.graphView.autoRoutes;
  resetGraphView(); state.graphView.labelMode = mode;state.graphView.autoRoutes=autoRoutes;
  state.graphView.fullIndex = FundsGraphView.createIndex(state.lastGraph);
  state.forceFit = true;
  graphMetric('request', { reason: 'overview' });
  renderGraph();
  watchGraphAsking();
}

/* ---------------- 图谱 ---------------- */
function minimapCameraAvailable(graph) {
  return !!graph && state.graph === graph && minimapExpanded
    && minimapNavigation?.isNavigationAvailable?.() !== false && graphCameraInteractionAllowed();
}
function currentMinimapNavigation(token) {
  return token.graph === state.graph && token.view === state.graphView
    && token.revision === state.graphView.revision && isCurrentCase(token.context)
    && minimapCameraAvailable(token.graph);
}
function clearMinimapNavigationFeedback(token = activeMinimapNavigation) {
  if (token !== activeMinimapNavigation) return;
  activeMinimapNavigation = null;
  const panel = $('#graphMinimapPanel');
  if (panel) panel.dataset.navigating = 'false';
}
function interruptGraphCamera(graph) {
  if (state.graph !== graph) return;
  state.graphCamera?.resize();
  state.graphCamera?.cancelComposition?.();
  clearMinimapNavigationFeedback();
  clearGraphLocateFeedback();
  if (state.graphView.previewAccounts?.size) { state.graphView.previewAccounts.clear(); scheduleGraphLabels(); }
}
function navigateMinimap(graph, point, interaction) {
  if (!minimapCameraAvailable(graph) || !Number.isFinite(point?.x) || !Number.isFinite(point?.y)) return;
  interruptGraphCamera(graph);
  if (!minimapCameraAvailable(graph)) return;
  if (interaction?.kind === 'drag') {
    const c = $('#graphContainer'), p = graph.getCanvasByPoint(point.x, point.y);
    graph.translate(c.clientWidth / 2 - p.x, c.clientHeight / 2 - p.y);
    applyGraphViewport(); return;
  }
  if (!state.graphCamera?.focus) return;
  const token = { graph, view: state.graphView, revision: state.graphView.revision, context: caseContext() };
  activeMinimapNavigation = token;
  const position = interaction?.position, marker = $('#minimapTarget'), canvas = $('#graphMinimap');
  if (marker && canvas && Number.isFinite(position?.x) && Number.isFinite(position?.y)) {
    marker.style.left = `${position.x / canvas.width * 100}%`;
    marker.style.top = `${position.y / canvas.height * 100}%`;
    $('#graphMinimapPanel').dataset.navigating = 'true';
  }
  // A region click preserves the reading scale and centers that exact region.
  // The real camera drives both canvases; dragging stays directly under the hand.
  state.graphCamera.focus(point, { duration: 280, obstacles: [],
    isCurrent: () => activeMinimapNavigation === token && currentMinimapNavigation(token),
    onFrame: () => {
      if (activeMinimapNavigation !== token || !currentMinimapNavigation(token)) return;
      // G6 paint queues its draw for the next frame. Refresh clipping now so
      // that draw cannot combine the new matrix with the previous visible set.
      applyGraphViewport(); state.graphSelection?.refresh();
    },
    onFinish: () => {
      if (activeMinimapNavigation !== token) return;
      clearMinimapNavigationFeedback(token);
      if (currentMinimapNavigation(token)) { scheduleGraphViewport(); state.graphSelection?.refresh(); }
    }
  });
}
/* Navigation chrome owns display preference only, never canvas facts/history. */
function syncMinimapNavigation(controlsOnly = false) {
  minimapNavigation?.sync({controlsOnly: controlsOnly === true});
  state.minimap?.setEnabled?.(minimapExpanded && graphCameraInteractionAllowed());
  if (activeMinimapNavigation && !currentMinimapNavigation(activeMinimapNavigation)) state.graphCamera?.cancelFocus?.('minimap-unavailable');
}
function bindMinimapNavigation() {
  if (!window.FundsMinimapNavigation) return;
  minimapNavigation?.destroy();
  minimapNavigation = window.FundsMinimapNavigation.create({
    document, storage: preferenceStorage,
    getState: () => ({ loading: state.graphLoading, busy: !graphCameraInteractionAllowed(),
      hasNodes: !!state.graphView.nodeItems.size, zoom: state.graph?.getZoom?.(), minZoom: state.graph?.get?.('minZoom'),
      status: state.minimap?.getStatus?.().state || 'empty' }),
    onExpandedChange: expanded => {
      minimapExpanded = expanded;
      if (expanded && state.graphView.minimapDirty && state.graph && state.minimap) {
        state.graphView.minimapDirty = false;
        state.minimap.setData({ nodes:state.graph.getNodes().map(graphMinimapNode) });
        state.minimap.setViewport(graphViewportRect());
      }
      state.minimap?.cancelNavigation?.();
      state.minimap?.setEnabled?.(expanded && graphCameraInteractionAllowed());
      state.graphCamera?.cancelFocus?.('minimap-chrome');
      scheduleGraphViewport(); scheduleGraphLabels();
    },
    onLayoutChange: () => {
      state.minimap?.cancelNavigation?.();
      state.graphCamera?.cancelFocus?.('minimap-chrome');
      scheduleGraphViewport(); scheduleGraphLabels();
    },
    onThemeChange: (_theme, colors) => {
      minimapColors = colors;
      state.minimap?.setColors?.(colors);
    },
    onZoom: direction => window.FundsRibbonCommands?.execute({in:'zoomIn',out:'zoomOut',reset:'zoomReset'}[direction]),
    onFit: () => {
      if (!graphCameraInteractionAllowed() || !state.graphView.nodeItems.size) return false;
      fitGraph(1.6); syncMinimapNavigation(); return true;
    },
    onPan: direction => {
      if (!graphCameraInteractionAllowed() || !state.graphView.nodeItems.size) return false;
      const delta={left:[100,0],right:[-100,0],up:[0,100],down:[0,-100]}[direction];
      if (!delta) return false;
      state.graphCamera?.resize(); state.graphCamera?.cancelComposition?.();
      state.graph.translate(...delta); scheduleGraphViewport(); return true;
    },
  });
  syncMinimapNavigation();
}

function initGraph() {
  state.graphView.gpu?.dispose(); state.graphView.gpu = null;
  state.graphCamera?.resize();
  const chromeOffset = state.graphCamera?.getOffset();
  const chromeTransform = state.graphCamera?.getTransform?.();
  state.graphCamera?.destroy();
  cancelGraphLayout();
  releaseIdleGraphLayoutWorker();
  if (typeof G6 === 'undefined') {
    toast('图谱引擎 G6 未加载（vendor/g6.min.js 缺失），图谱功能不可用', 'err');
    return;
  }
  // 可重入：销毁旧实例（整图重建时彻底清画布，避免 G6 clear() 在 canvas 上留残影）
  state.graphSelection?.destroy(); state.graphSelection = null;
  clearGraphAskingPulses();
  for (const dispose of state.graphDisposers.splice(0)) dispose();
  if (state.graph) {
    state.minimap?.destroy(); state.minimap = null;
    try { state.graph.destroy(); } catch (e) { /* 忽略 */ }
    state.graph = null;
    state.graphInited = false;
  }
  state.graphResizeObserver?.disconnect();
  if (state.graphResizeHandler) window.removeEventListener('resize', state.graphResizeHandler);
  const c = $('#graphContainer');
  const nativeNodeDrag = typeof FundsGraphSelection === 'undefined';
  // G6 4.8.19 adds an anonymous document listener on every behaviour bind.
  // Its unbind removes only graph events. Keep the graph-local bindings and
  // reset modifier keys in this graph's disposable visibility handler below.
  const localBinding = G6.version === '4.8.19' ? {
    bind(owner) {
      this.graph = owner;
      if (this.type === 'drag-canvas') owner.get('canvas').set('draggable', true);
      for (const [name, callback] of Object.entries(this.events || {})) owner.on(name, callback);
    },
  } : {};
  if (typeof FundsGraphLabelGeometry !== 'undefined') FundsGraphLabelGeometry.installStraightLanes?.(G6);
  const graph = new G6.Graph({
    container: c,
    width: c.clientWidth || 900,
    height: c.clientHeight || 600,
    modes: { default: [
      { ...localBinding, type: 'drag-canvas', shouldBegin: () => graphCameraInteractionAllowed() },
      { ...localBinding, type: 'zoom-canvas', shouldBegin: () => graphCameraInteractionAllowed() },
      ...(nativeNodeDrag ? [{...localBinding,type:'drag-node',shouldBegin:()=>!layoutJob&&!state.graphLoading&&!window.FundsCanvasEditor?.history.status().busy}] : []),
    ] },
    plugins: [],
    fitView: false,
    animate: false,
    minZoom: 0.0001,
    maxZoom: 4,
    defaultNode: {
      type: 'circle', size: 32,
      style: { stroke: '#0e1013', lineWidth: 2 },
      labelCfg: {
        position: 'bottom', offset: 6,
        style: effectiveGraphLabelStyle('node'),
      },
    },
    defaultEdge: {
      type: 'quadratic',
      style: {
        stroke: '#7f8b99', lineWidth: 1.4,
        endArrow: graphArrow(),
      },
      labelCfg: {
        autoRotate: false,
        style: effectiveGraphLabelStyle('edge'),
      },
    },
    nodeStateStyles: { selected: { stroke: graphPalette().selection, lineWidth: 3 }, recent: { lineDash: [4, 3] } },
    edgeStateStyles: { selected: { stroke: '#f5a623' } },
  });
  if (G6.version==='4.8.19' && window.FundsGraphScene) {
    window.FundsGraphScene.install(graph,(kind,m)=>{
      const view=state.graphView, p=state.presentation;
      if (view.index?.nodeIds?.size<8000 || !view.index || !m.label || view.exportDepth || graph!==state.graph) return false;
      if (kind==='node') return m.type==='circle' && Number.isFinite(m.size) && !m.data?.is_main && !m.data?.is_same_name
        && !p.nodeStyles[m.id] && !p.nodeLabels[m.id] && !labelMarked(m.id);
      if (kind!=='edge' || m.type!=='quadratic' || m.curvePolicy!=='compact-arc' || m.style.endArrow!==false
        || m.controlPoints?.length!==1 || m.source===m.target || view.amountWidths || m.data?.kind==='source_ledger') return false;
      const k=edgeKey(m);
      return !p.edgeStyles[k] && !p.edgeLabels[k] && !view.mirrorDotEdges?.has(k)
        && !Number.isFinite(state.edgeLabelPos[k]) && !(state.edgeSnapshotLabels[k]?.manual!==false && Number.isFinite(state.edgeSnapshotLabels[k]?.lx));
    },graphLabelContext());
  }
  // G6 deletes position/path keys in its state snapshots. Compact their
  // dictionary storage at creation, before a large scene promotes it into
  // old space. Every item retains its own writable base for deselection.
  graph.on('afteradditem', ({item}) => {
    if (item.passive) return;
    if (G6.version === '4.8.19' && state.graphView.index?.nodeIds?.size >= 8000) {
      window.FundsGraphViewport?.prepareItem?.(item);
    }
    const origin = item.get?.('originStyle');
    if (!origin) return;
    for (const key of ['text-shape', 'circle-keyShape', 'edge-shape']) {
      if (origin[key]) origin[key] = { ...origin[key] };
    }
  });
  state.graph = graph;
  installGraphLabelPicking(graph);
  const mini = $('#graphMinimap');
  if (mini?.getContext && typeof FundsGraphMinimap !== 'undefined') {
    state.minimap = FundsGraphMinimap.create({ canvas: mini,
      colors: minimapColors,
      canNavigate: () => minimapExpanded && minimapNavigation?.isNavigationAvailable?.() !== false
        && state.graph === graph && graphCameraInteractionAllowed(),
      onStatusChange: () => syncMinimapNavigation(),
      onGestureStart: () => {
        interruptGraphCamera(graph);
        if (minimapCameraAvailable(graph)) state.minimap?.setViewport(graphViewportRect(graph));
      },
      onNavigate: (point, interaction) => navigateMinimap(graph, point, interaction) });
    syncMinimapNavigation();
  }
  graph.on('viewportchange', () => {
    if (state.graph !== graph) return;
    state.graphView.gpu?.invalidate();
    window.FundsGraphViewport?.finishSurface?.(state.graphView, false);
    syncMinimapNavigation();
    clearGraphLocateFeedback();
    clearGraphHover();
    scheduleGraphAskingPulses();
    // The camera matrix and the labels drawn with it belong to the same
    // frame. Programmatic batches do this once after their final matrix.
    if (graph.get?.('autoPaint') !== false) applyGraphViewport();
  });
  graph.on('wheelzoom', () => graphMetric('viewport', { action: 'zoom' }));
  graph.on('mousemove', event => updateGraphHover(graph, event));
  const leaveGraph = () => { if (state.graph === graph) clearGraphHover(); };
  c.addEventListener('pointerleave', leaveGraph);
  window.addEventListener('blur', leaveGraph);
  state.graphDisposers.push(() => window.removeEventListener('blur', leaveGraph));
  state.graphDisposers.push(() => c.removeEventListener('pointerleave', leaveGraph));
  graph.on('node:dblclick', event => {
    if (TRACE_NODE_DOT_SHAPES.includes(event.target?.get?.('name')) || state.graphSelection?.status?.().dragging) return;
    const source = event.originalEvent || event;
    if ((source.button == null || source.button === 0) && !source.ctrlKey && !source.metaKey) exploreNeighborhood(event.item.getModel().id);
  });
  initGraphSelection(graph, c);
  state.graphDisposers.push(installAnnotationDrag(c, graph));
  if (typeof FundsGraphSelection === 'undefined') graph.on('node:click', ev => {
    if (!layoutJob && !state.graphLoading && !window.FundsCanvasEditor?.history.status().busy) {
      closeDrawer(false); selectItem(ev.item);
    }
  });
  graph.on('node:click', ev => {
    // A subtotal line's dot opens the trace review at its anchor (Mid 4).
    if(!TRACE_NODE_DOT_SHAPES.includes(ev.target?.get?.('name')))return;
    if(layoutJob||state.graphLoading||window.FundsCanvasEditor?.history.status().busy)return;
    const model=ev.item.getModel(), line=nodeSubtotalLines(model.data)[traceNodeDotLine(model)];
    const marks=line&&nodePairHits(model)?.get(line.label), hits=marks?.filter(hit=>hit.kind!=='same_side')||[];
    if(hits.length)requestMirrorJudgment('dot',hits);
    else if(marks?.length)void openContext(String(marks[0].anchor)).catch(() => {});
    // Rows whose direction is open are settled in their own import.
    else if(line?.source_id)void window.FundsUnifiedImport?.restore(line.source_id);
    else if(line)void openContext(String(line.trace_anchors[0])).catch(() => {});
  });
  // The circled "!" after a number names the account's other cards on hover.
  let cardTitle=false;
  const cardHover=ev=>{
    const others=CARD_MARK_SHAPES.includes(ev.target?.get?.('name'))?otherCards(ev.item?.getModel?.().data):[];
    if(others.length){c.title=`其余卡号\n${others.join('\n')}`;cardTitle=true;}
    else if(cardTitle){c.removeAttribute('title');cardTitle=false;}
  };
  graph.on('node:mousemove',cardHover);
  graph.on('node:mouseleave',()=>{if(cardTitle){c.removeAttribute('title');cardTitle=false;}});
  graph.on('edge:click', ev => {
    if(layoutJob||state.graphLoading||state.graphView.edgeGesture?.moved||state.graphSelection?.status?.().dragging||window.FundsCanvasEditor?.history.status().busy)return;
    const source = ev.originalEvent || ev;
    if (source.button != null && source.button !== 0) return;
    if (MIRROR_DOT_SHAPES.includes(ev.target?.get?.('name'))) {
      // The dot asks about the undecided same-pair groups it was drawn for (P0-3);
      // with none, it opens the trace review at a same-side pending record,
      // whose 同侧 column lists the pairs (one dot per edge, D7).
      const drawn = state.graphView.mirrorDotEdges?.get(edgeKey(ev.item.getModel())) || [];
      const review = hit => hit.kind === 'same_side' || hit.kind === 'trace';
      const question = hit => hit.kind === 'direction_question' || hit.kind === 'possible_reversal';
      const hits = drawn.filter(hit => !review(hit) && !question(hit)), anchor = drawn.find(review);
      const asked = drawn.find(question);
      if (hits.length) requestMirrorJudgment('dot', hits);
      else if (anchor) void openContext(String(anchor.anchor)).catch(() => {});
      else if (asked) void openDirectionQuestion(String(asked.anchor)).catch(() => {});
      return;
    }
    c.focus?.({ preventScroll: true });
    foregroundGraphItem(ev.item);
    closeDrawer(false); selectItem(ev.item);
  });
  // G6 emits raw drag events even without its drag-node behavior. They
  // can outlive pointer capture. Only the installed mover may update geometry.
  if (nativeNodeDrag) {
    graph.on('node:dragstart', () => { captureEdgeLabelRatios(); cancelGraphLayout(); });
    graph.on('node:drag', event => {
      if (!event.item) return;
      refreshDraggedGraphGeometry([event.item]);
      graphMetric('node-drag');
    });
    graph.on('dragnodeend', () => { refreshGraphRoutesAndLabels(); restoreEdgeLabelPositions();savePositions(); rebuildGraphViewport(); scheduleGraphLabels(); graphMetric('node-drag'); });
    graph.on('node:dragend', () => savePositions());
  }
  graph.on('node:mousedown', () => { if (!layoutJob) cancelGraphImageExport?.(); });
  graph.on('canvas:drag', () => graphMetric('canvas-drag'));
  graph.on('canvas:dragend', () => graphMetric('canvas-drag'));
  if (!state.graphSelection) graph.on('canvas:click', () => { if (_selItem) closeDrawer(); });
  initEdgeLabelDrag(graph);
  initEdgeBendDrag(graph);
  state.graphCamera = window.FundsWorkspaceCamera.create({
    container: c, graph, initialOffset: chromeOffset, initialTransform: chromeTransform,
    isCurrent: () => state.graph === graph,
    isSuspended: () => !!state.graphView.exportDepth || !!state.graphSelection?.status?.().preview,
    canCompose: () => !state.graphLoading&&!layoutJob&&!window.FundsCanvasEditor?.history?.status?.().busy,
    getContentBounds: graphWorkspaceBounds,
    getVisibilityBounds: () => graphWorkspaceBounds(false),
    getViewportObstacles: graphWorkspaceObstacles,
    onResize: ({ width, height, before }) => {
      // Keeping the picture still while the canvas itself moves is not a user's pan.
      const fit = state.graphView.cameraFit;
      if (before && sameGraphMatrix(fit?.matrix, before)) fit.matrix = Array.from(graph.get('group').getMatrix());
      clearGraphLocateFeedback();
      clearGraphHover();
      if (layoutJob && (layoutJob.input?.width !== width || layoutJob.input?.height !== height)) layoutJob.invalidate?.();
      scheduleGraphViewport(); scheduleGraphLabels(); state.graphSelection?.refresh();
      paintWorkspaceResize(graph);
    }
  });
  const interruptCamera = () => interruptGraphCamera(graph);
  for(const type of ['pointerdown','wheel'])c.addEventListener(type,interruptCamera,{capture:true,passive:true});
  state.graphDisposers.push(()=>{for(const type of ['pointerdown','wheel'])c.removeEventListener(type,interruptCamera,true);});
  // A drag or a wheel turn can move the picture before the camera reports it.
  const restPulses=event=>{if((graphAsking.layer||graphAsking.pulseTimer)&&(event.type==='wheel'||event.buttons))scheduleGraphAskingPulses();};
  for(const type of ['pointermove','wheel'])c.addEventListener(type,restPulses,{capture:true,passive:true});
  state.graphDisposers.push(()=>{for(const type of ['pointermove','wheel'])c.removeEventListener(type,restPulses,true);});
  const hideLocateFeedback = () => {
    if (localBinding.bind) {
      for (const behavior of graph.get('modeController')?.currentBehaves || []) behavior.keydown = false;
    }
    if (document.hidden) { clearGraphLocateFeedback(); clearGraphHover(); }
    else scheduleGraphSettle(graph, state.graphView);
  };
  document.addEventListener('visibilitychange', hideLocateFeedback);
  state.graphDisposers.push(() => document.removeEventListener('visibilitychange', hideLocateFeedback));
  const resize = () => { state.graphCamera?.resize(); scheduleGraphSettle(graph, state.graphView); };
  if (typeof ResizeObserver !== 'undefined') { state.graphResizeObserver = new ResizeObserver(resize); state.graphResizeObserver.observe(c); }
  else { state.graphResizeHandler = resize; window.addEventListener('resize', resize); }
}

function foregroundGraphItem(item) {
  const group = item.getContainer?.();
  if (!group?.toFront || group.get?.('parent')?.getChildren?.().at(-1) === group) return;
  // Keep the typed G6 layers intact: a relationship can cover another
  // relationship, but must never be promoted over the account layer.
  group.toFront();
  const slice = state.graphView.drawList;
  if (slice) {
    const list = item.getModel().source ? slice.visibleEdges : slice.visibleNodes;
    const i = list.indexOf(group);
    if (i >= 0) list.push(...list.splice(i, 1));
  }
  if (item.getModel().source) state.graphView.hitIndex?.edgeToFront?.(group);
  else state.graphView.hitIndex?.nodeToFront(group);
  if (state.graph.get?.('autoPaint') !== false) state.graph.paint();
}

function finishGraphPan(graph) {
  const view=state.graphView;
  window.FundsGraphViewport?.settlePan?.(view,()=>graph===state.graph && view===state.graphView && !graph.destroyed);
}

function initGraphSelection(graph = state.graph, c = $('#graphContainer')) {
  if (typeof FundsGraphSelection !== 'undefined') {
    const context = caseContext();
    let movingBends = [];
    state.graphSelection = FundsGraphSelection.create({ graph, container: c, context, selectionColor: () => graphPalette().selection,
      isCurrent: binding => graph === state.graph && isCurrentCase(binding) && !state.graphLoading,
      canInteract: () => !layoutJob&&!window.FundsCanvasEditor?.history.status().busy,
      otherEditActive: () => !!(state.graphView.edgeGesture || cancelAnnotationDrag),
      canDrag: event => !TRACE_NODE_DOT_SHAPES.includes(event.target?.get?.('name')),
      onPanStart: () => { interruptGraphCamera(graph); clearGraphHover(); },
      translatePan: (dx, dy) => {
        if (G6.version === '4.8.19' && window.FundsGraphViewport?.translateSurface?.(graph,state.graphView,dx,dy)) return;
        const move = () => graph.translate(dx, dy);
        return G6.version === '4.8.19' && window.FundsGraphViewport?.pan
          ? FundsGraphViewport.pan(graph, state.graphView, move) : move();
      },
      onPanEnd: () => finishGraphPan(graph),
      onForeground: foregroundGraphItem,
      onChange: ({ ids }) => {
        closeDrawer(false);
        state.graphView.previewAccounts?.clear();
        state.graphView.selectedAccount = ids.size <= 10 ? [...ids].at(-1) || null : null;
        applyGraphEdgeDetail(); updateGraphViewStatus();
      },
      onMoveStart: ({ ids }) => {
        clearGraphHover();
        c.classList.add('graph-node-moving');
        cancelGraphLayout({notify:false});
        // Live automatic labels need no ratios. Resolve legacy saved positions
        // only on the incident edges involved in this gesture.
        const incident = new Set();
        for (const id of ids) for (const key of state.graphView.index?.incidentEdges.get(id) || []) incident.add(key);
        const view = state.graphView;
        view.fanPivot = ids.size === 1 && incident.size >= 512 ? graph.findById(ids.values().next().value)?.getModel() : null;
        if (ids.size === 1 && incident.size <= 8 && view.drawnNodes >= 8000 && graph.getZoom() <= .1) {
          const groups = [...incident].map(key => view.edgeItems.get(key)?.getContainer());
          groups.push(graph.findById(ids.values().next().value)?.getContainer());
          if (groups.every(Boolean)) view.overviewMove = {groups, gpu:view.gpu};
        }
        captureEdgeLabelRatios(incident);
        movingBends = selectedBends(ids);
        window.dispatchEvent(new CustomEvent('funds:selection-drag-start', { detail: { ids } }));
      },
      onBeforeMove: ({ offsetX, offsetY }) => {
        for (const { key, item, start } of movingBends) {
          const moved = start.map(p => ({ x: p.x + offsetX, y: p.y + offsetY }));
          state.edgeBendPos[key] = moved;
          item.getModel().controlPoints = moved;
        }
      },
      onSceneMove: ({ restored }) => {
        if (restored) state.graphCamera?.resume();
        applyGraphViewport();
      },
      ownsMove: () => {
        const move=state.graphView.overviewMove;
        return !!move?.image && !move.rejected && !state.graphView.exportDepth;
      },
      onAfterMove: ({ ids, preview, edges }) => {
        if (preview || moveHeldOverview(graph,edges)) return;
        refreshDraggedGraphGeometry([...ids].map(id => graph.findById(id)).filter(Boolean), { movingEdges:edges });
      },
      onMoveEnd: result => {
        c.classList.remove('graph-node-moving');
        const move = state.graphView.overviewMove;
        move?.gpu?.release(move);
        state.graphView.overviewMove = null;
        state.graphView.gpu?.parkFan?.(); state.graphView.fanPivot=null;
        const settledArcs = state.graphView.movingArcs;
        state.graphView.movingArcs = null;
        if (move?.image) for (const group of move.groups) group.onCanvasChange('matrix');
        movingBends = [];
        try {
          if (result.moved || move?.deferred || settledArcs || (result.cancelled && !result.preview)) {
            const moved = [...result.ids].map(id => graph.findById(id)).filter(Boolean);
            const edges = refreshDraggedGraphGeometry(moved, { restoreLabels:true, settledArcs });
            try {
              if(result.committed&&!result.cancelled) {
                const eligibleKeys=new Set([...edges].map(edge => edgeKey(edge.getModel())));
                if(eligibleKeys.size)improveGraphRoutes({fit:false,eligibleKeys});
              }
            } catch(_) {
              state.graphView.routeQuality={accepted:false,reason:'route-error'};
              toast('节点已移动，连线路径优化未完成，可重新布局后重试。','err');
            } finally {
              savePositions(moved, edges);
              if (!minimapExpanded && state.graphView.nodeItems.size >= 8000) state.graphView.minimapDirty = true;
              else if (state.minimap) {
                state.minimap.setData({nodes:graph.getNodes().map(graphMinimapNode)});
                state.minimap.setViewport(graphViewportRect(graph));
              }
              graphMetric('node-drag');
            }
          }
        } finally {
          window.dispatchEvent(new CustomEvent('funds:selection-drag-end', { detail: result }));
        }
      },
    });
  }
}

// With a captured pointer and fixed full-view camera, the node and its
// text translate as one group. Only update the attached arcs. Rebuild the
// hit/viewport indices once at release, including a return to the origin.
function moveHeldOverview(graph,edges) {
  const view=state.graphView, move=view.overviewMove;
  if (!move?.image || move.rejected || view.exportDepth || !view.clipResult || view.clipped.size
    || !state.graphSelection?.pointerItem?.() || edges.size+1!==move.groups.length
    || !graph.get('group').getMatrix()?.every((v,i)=>v===move.matrix[i])) return false;
  const node=move.groups.at(-1).get('item'), id=node.getModel().id;
  if (node!==state.graphSelection.pointerItem() || node.getModel().type!=='circle'
    || labelMarked(id) || annotationShapes.has(id) || state.presentation.nodeLabels[id]) return false;
  for (const item of edges) {
    const m=item.getModel(),key=edgeKey(m);
    if (!move.groups.includes(item.getContainer()) || m.curvePolicy!=='compact-arc'
      || m.labelPlacement!=='inline' || view.mirrorDotEdges.has(key) || state.presentation.edgeLabels[key]
      || Number.isFinite(state.edgeLabelPos[key]) || state.edgeBendPos[key]?.length || state.edgeTypes[key]) return false;
    const c=FundsGraphLabelGeometry.compactControlPoint(item.getSource().getModel(),item.getTarget().getModel());
    if (!c) return false;
    m.controlPoints=[c];
    const label=view.edgeLabelGeometry.get(key);
    if (!(item.passive ? item.moveInline(label) : FundsGraphLabelGeometry.moveInlineArc(item,m,label,true))) return false;
  }
  move.deferred=true;
  return true;
}

// A manual bend belongs to the whole relationship. Move it only when both
// endpoints move together; boundary relationships retain their anchored bends.
function selectedBends(ids) {
  const bends = [];
  for (const [key, start] of Object.entries(state.edgeBendPos)) {
    const endpoints = edgeKeyEndpoints(key);
    if (!endpoints || !ids.has(endpoints.source) || !ids.has(endpoints.target)) continue;
    const item = state.graphView.edgeItems.get(key)
      || state.graphView.nodeItems.get(endpoints.source)?.getEdges?.()?.find(edge => edgeKey(edge.getModel()) === key);
    if (item) bends.push({ key, item, start });
  }
  return bends;
}

function isCurrentGraphGesture(gesture, graph) {
  return graph === state.graph && isCurrentCase(gesture.context)
    && gesture.view === state.graphView && gesture.revision === state.graphView.revision;
}

function startGraphEdgeGesture(event, graph, finish) {
  const source=event.originalEvent||event.event||event;
  if ((source.button!=null&&source.button!==0)||source.ctrlKey||source.metaKey||graph!==state.graph||state.graphLoading
    ||state.graphView.edgeGesture||cancelAnnotationDrag||state.graphSelection?.hasPointer?.()||state.graphSelection?.panMode?.()
    ||layoutJob||window.FundsCanvasEditor?.history.status().busy) return false;
  cancelGraphLayout();
  const key = edgeKey(event.item.getModel());
  if (window.dispatchEvent(new CustomEvent('funds:edge-drag-start', { cancelable:true, detail:{key} })) === false) return false;
  // The press keeps the browser from moving the keyboard here. Without it, undo right after the drag would still go to
  // the text field that had it.
  $('#graphContainer')?.focus?.({ preventScroll: true });
  state.graphView.edgeGesture = {key, moved:false, cancel:() => finish?.(true)};
  return true;
}
function edgeDragStarted(active, event) {
  if (!active.moved) {
    if (!Number.isFinite(event.clientX) || !Number.isFinite(event.clientY)) return false;
    const distance = Math.hypot(event.clientX - active.startX, event.clientY - active.startY);
    active.moved = !Number.isFinite(distance) || distance >= 4;
    if (active.moved) {
      if (state.graphView.edgeGesture) state.graphView.edgeGesture.moved=true;
      foregroundGraphItem(active.edge);
    }
  }
  return active.moved;
}

// Saving a single relation must not redraw or snapshot unrelated labels.
function finishGraphEdgeGesture(active, cancelled, removed = false) {
  state.graphView.edgeGesture=null;
  if (active.moved) clearGraphHover();
  const committed = !cancelled && (removed || !!active.moved);
  if (committed) {
    cacheEdgeLabel(active.edge);
    const view = state.graphView;
    if (view.clipIndex) {
      const bounds = graphItemBounds(active.edge);
      view.clipIndex.replace('edge', active.key, bounds, view.edgeLabelGeometry.get(active.key)?.bounds);
    }
    state.graph.paint();
  }
  window.dispatchEvent(new CustomEvent('funds:edge-drag-end', { detail:{cancelled, committed, removed} }));
}
function bindGraphEdgeGesture(move, finish) {
  const moving=event=>{
    if(typeof event.buttons==='number'&&!(event.buttons&1))finish(false);
    else move(event);
  };
  const done=()=>finish(false),exit=event=>{if(event.relatedTarget===null)done();};
  const up=event=>{
    if(event.button!=null && event.button!==0)return;
    if(Number.isFinite(event.clientX)&&Number.isFinite(event.clientY))move(event);
    done();
  };
  const cancel=event=>{if(event.isPrimary!==false && (!event.pointerType||event.pointerType==='mouse'))finish(true);};
  const hidden=()=>{if(document.hidden)done();},escape=event=>{if(event.key==='Escape')finish(true);};
  window.addEventListener('mousemove',moving);window.addEventListener('mouseup',up);
  window.addEventListener('pointercancel',cancel);
  window.addEventListener('blur',done);window.addEventListener('mouseout',exit);
  window.addEventListener('keydown',escape);document.addEventListener?.('visibilitychange',hidden);
  return ()=>{
    window.removeEventListener('mousemove',moving);window.removeEventListener('mouseup',up);
    window.removeEventListener('pointercancel',cancel);
    window.removeEventListener('blur',done);window.removeEventListener('mouseout',exit);
    window.removeEventListener('keydown',escape);document.removeEventListener?.('visibilitychange',hidden);
  };
}

/* ---------------- 折线折点：拖动添加/移动折点，双击折点删除 ----------------
   - 按住边空白处拖动 → 在该位置插入一个新折点（不覆盖已有折点）
   - 按住已有折点附近（≤10px）拖动 → 移动该折点
   - 双击已有折点附近（≤20px）→ 删除该折点；全部删完自动还原线型 */
function initEdgeBendDrag(graph) {
  let bend = null;   // { edge, key, pts, idx }

  // Several handles can fall inside the same screen-space tolerance at
  // low zoom. Use the same nearest handle for moving and deleting.
  function closestBend(points, anchor, pixels) {
    const limit = (pixels / (graph.getZoom?.() || 1)) ** 2;
    let best = -1, distance = Infinity;
    for (let i = 0; i < points.length; i++) {
      const d = (points[i].x - anchor.x) ** 2 + (points[i].y - anchor.y) ** 2;
      if (d <= limit && d < distance) { best = i; distance = d; }
    }
    return best;
  }

  graph.on('edge:mousedown', e => {
    if (!e.item || !['polyline', 'line'].includes(e.item.getModel().type || graphEdgeType(e.item.getModel()))) return;
    if (isLabelShape(e.target) || graphEdgeAltPressed(e)) return;            // 标签拖拽交给标签逻辑（按住 Alt 时整条线都是标签的把手）
    if (MIRROR_DOT_SHAPES.includes(e.target?.get?.('name'))) return;  // 同笔黄点只弹层，不插折点
    if (e.item && e.item.getModel().type === 'loop') return;
    const binding = { context: caseContext(), view: state.graphView, revision: state.graphView.revision,
      startX: e.clientX, startY: e.clientY };
    const m = e.item.getModel();
    const key = edgeKey(m);
    const cps = (state.edgeBendPos[key] || []).map(p => ({ x: p.x, y: p.y }));
    const anchor = graph.getPointByClient(e.clientX, e.clientY);
    if(!anchor||![anchor.x,anchor.y].every(Number.isFinite))return;
    const original={points:state.edgeBendPos[key]?.map(p=>({...p})),type:m.type,
      controlPoints:m.controlPoints?.map(p=>({...p}))||[],curvePolicy:m.curvePolicy};
    const hit = closestBend(cps, anchor, 10);
    if (hit >= 0) {
      if(!startGraphEdgeGesture(e,graph,finish))return;
      bend = { ...binding, edge: e.item, key, pts: cps, idx: hit, original,
        offsetX:cps[hit].x-anchor.x, offsetY:cps[hit].y-anchor.y };
      e.preventDefault && e.preventDefault();
      return;
    }
    // 插入模式：投影到 源→折点…→目标 各段，取最近段插入
    const src = graph.findById(m.source), tgt = graph.findById(m.target);
    if (!src || !tgt) return;
    const sm = src.getModel(), tm = tgt.getModel();
    if (sm.x == null || tm.x == null) return;
    const chain = [{ x: sm.x, y: sm.y }, ...cps, { x: tm.x, y: tm.y }];
    let seg = 0, bd = Infinity;
    for (let i = 1; i < chain.length; i++) {
      const ax = chain[i - 1].x, ay = chain[i - 1].y;
      const dx = chain[i].x - ax, dy = chain[i].y - ay;
      const L2 = dx * dx + dy * dy || 1e-6;
      const u = Math.max(0, Math.min(1, ((anchor.x - ax) * dx + (anchor.y - ay) * dy) / L2));
      const d = (ax + dx * u - anchor.x) ** 2 + (ay + dy * u - anchor.y) ** 2;
      if (d < bd) { bd = d; seg = i; }
    }
    const idx = seg - 1;
    const pts = cps.slice();
    pts.splice(idx, 0, { x: anchor.x, y: anchor.y });
    if(!startGraphEdgeGesture(e,graph,finish))return;
    bend = { ...binding, edge: e.item, key, pts, idx, original };
    e.preventDefault && e.preventDefault();
  });

  const move = e => {
    if (!bend) return;
    if (!isCurrentGraphGesture(bend, graph)) { bend = null; return; }
    if (!edgeDragStarted(bend, e)) return;
    try {
      const p = graph.getPointByClient(e.clientX, e.clientY);
      bend.pts[bend.idx] = { x:p.x+(bend.offsetX||0), y:p.y+(bend.offsetY||0) };
      state.edgeBendPos[bend.key] = bend.pts.map(q => ({ x: q.x, y: q.y }));
      // 直线模式下拖出的边按需转为折线（只影响该条边），其余边保持直线
      const upd = { controlPoints: state.edgeBendPos[bend.key], curvePolicy:null };
      upd.type = graphEdgeType(bend.edge.getModel());
      try { graph.updateItem(bend.edge, upd); } catch (err) { /* 忽略 */ }
      syncGraphEdgeLanes(bend.edge);
      syncGraphEdgeLabel(bend.edge); refreshSelectedEdgeAppearance();
    } catch (err) { /* 忽略 */ }
  };

  const finish = cancelled => {
    const active=bend;bend=null;
    if(!active||!isCurrentGraphGesture(active,graph))return;
    if(cancelled && active.moved) {
      if(active.original.points)state.edgeBendPos[active.key]=active.original.points;
      else delete state.edgeBendPos[active.key];
      graph.updateItem(active.edge,{type:active.original.type,controlPoints:active.original.controlPoints,curvePolicy:active.original.curvePolicy});
      syncGraphEdgeLanes(active.edge);
      syncGraphEdgeLabel(active.edge);refreshSelectedEdgeAppearance();
    }
    finishGraphEdgeGesture(active, cancelled);
  };
  const dispose=bindGraphEdgeGesture(move,finish);
  state.graphDisposers.push(() => { bend = null;dispose(); });

  graph.on('edge:dblclick', e => {
    if(layoutJob||state.graphLoading||window.FundsCanvasEditor?.history.status().busy)return;
    if (!e.item || !['polyline', 'line'].includes(e.item.getModel().type || graphEdgeType(e.item.getModel()))) return;
    if (isLabelShape(e.target) || MIRROR_DOT_SHAPES.includes(e.target?.get?.('name'))) return;
    const key = edgeKey(e.item.getModel());
    const cps = state.edgeBendPos[key];
    if (!cps || !cps.length) return;
    const anchor = graph.getPointByClient(e.clientX, e.clientY);
    const bi = closestBend(cps, anchor, 20);
    if (bi < 0 || !startGraphEdgeGesture(e, graph)) return;
    const remaining = cps.filter((_, i) => i !== bi);
    if (remaining.length) state.edgeBendPos[key] = remaining;
    else delete state.edgeBendPos[key];
    graph.updateItem(e.item, { controlPoints:remaining, type:graphEdgeType(e.item.getModel()) });
    syncGraphEdgeLanes(e.item);
    syncGraphEdgeLabel(e.item);
    refreshSelectedEdgeAppearance();
    finishGraphEdgeGesture({ edge:e.item, key }, false, true);
  });
}

/* ---------------- 边标签拖拽（沿线上平移） ---------------- */
/* One directed endpoint pair, recoverable without ambiguity: '%' and '=>'
 * inside an endpoint are escaped, so the first '=>' is always the separator
 * and two different pairs never share a key. Ordinary account texts keep the
 * historical `source=>target` form. graph-view.js, graph-relations.js,
 * graph-viewport.js, graph-routing.js and graph-export-geometry.js build the
 * same key. */
function edgeKey(m) { return edgeKeyPart(m.source) + '=>' + edgeKeyPart(m.target); }
function edgeKeyPart(value) {
  const id=String(value);
  return id.includes('%') || id.includes('=>') ? id.replace(/%/g,'%25').replace(/=>/g,'=%3E') : id;
}
function edgeKeyEndpoints(key) {
  const at = String(key).indexOf('=>'), decode = value => value.replace(/=%3E/g, '=>').replace(/%25/g, '%');
  return at < 0 ? null : { source: decode(key.slice(0, at)), target: decode(key.slice(at + 2)) };
}
function graphEdgeType(edge) {
  if (edge.source === edge.target) return 'loop';
  const type = state.edgeTypes[edgeKey(edge)] || state.edgeType;
  return type === 'line' && state.edgeBendPos[edgeKey(edge)]?.length ? 'polyline' : type;
}
function graphWithinSmallGeometryBudget(full) {
  return full.nodes.length <= 24 && full.edges.length <= 30;
}
function graphHasSimpleGeometry(positions) {
  if(typeof FundsGraphLabelGeometry==='undefined')return false;
  const graph=state.graph,full=state.lastGraph;
  if(!graphWithinSmallGeometryBudget(full))return false;
  // Test the complete tracked graph, so filtering cannot reroute a complex case.
  return FundsGraphLabelGeometry.isSimpleGraph({nodes:full.nodes.map(n=>{
    const p=positions?.get(n.account)||graph?.findById?.(n.account)?.getModel?.()||state.positions[n.account];
    return {id:n.account,x:p?.x,y:p?.y};
  }),edges:full.edges});
}
// The other direction between the same two accounts, in the complete tracked
// graph, so that a display filter cannot move a line sideways.
function graphReverseEdge(edge) {
  const full=state.lastGraph,view=state.graphView,edges=full?.edges||[];
  if(view.reverseEdges?.graph!==full||view.reverseEdges.edges!==edges||view.reverseEdges.count!==edges.length) {
    const map=new Map();
    for(const e of edges)if(e.source!==e.target&&!map.has(e.source+'\u0001'+e.target))map.set(e.source+'\u0001'+e.target,e);
    view.reverseEdges={graph:full,edges,count:edges.length,map};
  }
  return view.reverseEdges.map.get(edge.target+'\u0001'+edge.source);
}
// Every route names its lane, so an update also clears one that no longer applies.
function graphEdgeRoute(edge,positions) {
  const key=edgeKey(edge),type=graphEdgeType(edge),points=state.edgeBendPos[key];
  const manual=Object.prototype.hasOwnProperty.call(state.edgeTypes,key)||points?.length;
  const source=positions?.get(edge.source),target=positions?.get(edge.target);
  const cached=state.graphView.autoRoutes?.[key];
  const followed=()=>({type,controlPoints:FundsGraphRouting.rebase(cached.controlPoints,cached.source,cached.target,source,target),
    curvePolicy:cached.curvePolicy||'obstacle-aware',lane:0});
  if(!manual&&type==='quadratic'&&cached&&!['screen-right','compact-arc'].includes(cached.curvePolicy)&&source&&target&&typeof FundsGraphRouting!=='undefined')return followed();
  if(!manual&&type==='quadratic'&&source&&target) {
    const control=FundsGraphLabelGeometry.compactControlPoint(source,target);
    if(control)return {type:'quadratic',controlPoints:[control],curvePolicy:'compact-arc',lane:0};
  }
  // Two straight lines, one each way, run side by side instead of on top of
  // each other. Neither is bent: a straight line stays straight.
  if(graphEdgeIsStraight(edge)) {
    const back=graphReverseEdge(edge);
    return {type:'line',controlPoints:[],curvePolicy:null,lane:back&&graphEdgeIsStraight(back)?1:0};
  }
  return {type,controlPoints:points||[],curvePolicy:null,lane:0};
}
// A right-angled line of the canvas default has no corner until the user
// drags one in, and is drawn as the straight line it is.
function graphEdgeIsStraight(edge) {
  const key=edgeKey(edge),type=graphEdgeType(edge);
  return !state.edgeBendPos[key]?.length
    &&(type==='line'||type==='polyline'&&!Object.prototype.hasOwnProperty.call(state.edgeTypes,key));
}
// Running side by side is a property of the pair. When one of the two gains
// or loses a corner, both take the lane a full redraw would give them.
function syncGraphEdgeLanes(item) {
  const graph=state.graph,back=graphReverseEdge(item.getModel());
  for(const member of [item,back&&state.graphView.edgeItems.get(edgeKey(back))]) {
    if(!member||member.destroyed)continue;
    const model=member.getModel(),route=graphEdgeRoute(model);
    if((model.lane||0)===route.lane&&model.type===route.type)continue;
    graph.updateItem(member,{type:route.type,lane:route.lane});syncGraphEdgeLabel(member);
  }
}

// Routing reads complete tracked geometry. Display filters never become a new
// topology and camera/label refreshes never invoke this planner.
function graphRouteWorldBounds(box,unproject) {
  if(!box||!unproject)return null;
  const a=unproject(box.minX,box.minY),b=unproject(box.minX,box.maxY),c=unproject(box.maxX,box.minY),d=unproject(box.maxX,box.maxY);
  return {minX:Math.min(a.x,b.x,c.x,d.x),minY:Math.min(a.y,b.y,c.y,d.y),
    maxX:Math.max(a.x,b.x,c.x,d.x),maxY:Math.max(a.y,b.y,c.y,d.y)};
}
function graphRouteQualityEdge(item,unproject=graphUnprojector()) {
  const model=item.getModel(),path=item.getKeyShape?.()?.attr?.('path');
  return Array.isArray(path)?{id:edgeKey(model),source:model.source,target:model.target,path,
    label:graphRouteWorldBounds(graphLabelBounds(item,'edge'),unproject)}:null;
}
function graphRouteScene(eligibleKeys,{planner=true,quality:measureQuality=true}={}) {
  const graph=state.graph,view=state.graphView,zoom=Math.abs(graph.getZoom?.()||1),unproject=graphUnprojector();
  const world=box=>graphRouteWorldBounds(box,unproject);
  const nodes=[];
  for(const data of state.lastGraph.nodes) {
    const item=graph.findById?.(data.account),m=item?.getModel?.(),p=m||state.positions[data.account];
    if(!Number.isFinite(p?.x)||!Number.isFinite(p?.y))continue;
    const size=m?.size||nodeSize(data),diameter=Array.isArray(size)?Math.max(...size):size;
    let body=item?world(graphNodeBodyBounds(item)):null;
    const shape=item?.getKeyShape?.(),local=shape?.getBBox?.(),matrix=shape?.getTotalMatrix?.();
    if(local&&[local.minX,local.minY,local.maxX,local.maxY].every(Number.isFinite)) {
      const corners=[[local.minX,local.minY],[local.minX,local.maxY],[local.maxX,local.minY],[local.maxX,local.maxY]];
      // Route obstacles are the solid key shape (including its stroke), not
      // its screen-space blur. Fit still measures the complete group envelope;
      // label anchors use the same solid shape. Total matrices retain transforms.
      const points=matrix&&matrix.length===9&&Array.from(matrix).every(Number.isFinite)&&unproject
        ?corners.map(([x,y])=>unproject(matrix[0]*x+matrix[3]*y+matrix[6],matrix[1]*x+matrix[4]*y+matrix[7]))
        :!shape?.getMatrix?.()?corners.map(([x,y])=>({x:p.x+x,y:p.y+y})):null;
      if(points?.every(v=>Number.isFinite(v.x)&&Number.isFinite(v.y)))body={minX:Math.min(...points.map(v=>v.x)),
        minY:Math.min(...points.map(v=>v.y)),maxX:Math.max(...points.map(v=>v.x)),maxY:Math.max(...points.map(v=>v.y))};
    }
    const fallbackBody={minX:p.x-diameter/2,maxX:p.x+diameter/2,minY:p.y-diameter/2,maxY:p.y+diameter/2};
    const actualBody=body||fallbackBody;
    const actualLabel=item?world(graphLabelBounds(item,'node')):null;
    const fullText=actualLabel?null:graphTextSize(m?.fundsLabel??nodeLabel(data),effectiveGraphLabelStyle('node',data.account));
    const label=actualLabel||{minX:p.x-fullText.width/2,maxX:p.x+fullText.width/2,
      minY:actualBody.maxY+6/zoom,maxY:actualBody.maxY+6/zoom+fullText.height};
    nodes.push({id:data.account,x:p.x,y:p.y,body:actualBody,label});
  }
  const byId=new Map(nodes.map(n=>[n.id,n])),liveEdges=new Map(graph.getEdges().map(item=>[edgeKey(item.getModel()),item]));
  const positions=new Map(nodes.map(n=>[n.id,n])),simple=graphHasSimpleGeometry(positions),edges=[],qualityEdges=[];
  for(const data of state.lastGraph.edges) {
    if(!byId.has(data.source)||!byId.has(data.target))continue;
    const id=edgeKey(data),item=liveEdges.get(id),quality=measureQuality&&item&&graphRouteQualityEdge(item,unproject);
    if(quality)qualityEdges.push(quality);
    if(!planner)continue;
    const m=item?.getModel?.()||{...data,...graphEdgeRoute(data,positions,simple)};
    const shape=item?.getKeyShape?.(),path=shape?.attr?.('path');
    const sampled=Array.isArray(path)&&typeof FundsGraphRouteQuality!=='undefined'?FundsGraphRouteQuality.sample(path,{steps:24}):null;
    const size=graphTextSize(m.fundsLabel??edgeLabel(data),effectiveGraphLabelStyle('edge',id));
    const ratio=state.edgeLabelPos[id],manual=Object.prototype.hasOwnProperty.call(state.edgeTypes,id)||!!state.edgeBendPos[id]?.length;
    const labelPath=item&&Number.isFinite(ratio)?edgePts(item):null;
    const anchor=labelPath?ptAtRatio(labelPath,ratio):shape?.getPoint?.(.5);
    const edge={id,source:data.source,target:data.target,type:m.type||graphEdgeType(data),controlPoints:m.controlPoints||[],
      manual:manual||!item||eligibleKeys&&!eligibleKeys.has(id),labelWidth:size.width,labelHeight:size.height,labelRatio:ratio,
      sampledPoints:sampled?.valid&&!sampled.truncated?sampled.points:null,labelAnchor:anchor};
    edges.push(edge);
  }
  return {nodes,edges,simple,qualityEdges,renderedEdges:qualityEdges.length,totalEdges:state.lastGraph.edges.length};
}
function graphActualRouteQuality(scene=graphRouteScene(undefined,{planner:false})) {
  const result=FundsGraphRouteQuality.evaluate({nodes:scene.nodes,edges:scene.qualityEdges,maxChecks:120000});
  return {...result,renderedEdges:scene.renderedEdges,totalEdges:scene.totalEdges};
}
function graphRouteQualityImproves(before,after,changedKeys) {
  if(!before?.valid||!after?.valid||!before.coverage.complete||!after.coverage.complete)return false;
  let improved=false;
  for(const key of ['edgeNode','labelNode','edgeNodeLabel','edgeLabel','labelOverlap','collinearOverlap','crossings']) {
    if(after.counts[key]>before.counts[key])return false;
    const prior=before.collisionKeys?.[key],next=after.collisionKeys?.[key];
    if(!Array.isArray(prior)||!Array.isArray(next)||prior.length!==before.counts[key]||next.length!==after.counts[key]
      ||!prior.concat(next).every(identity=>typeof identity==='string'))return false;
    const allowed=new Set(prior);
    if(allowed.size!==prior.length||new Set(next).size!==next.length||next.some(identity=>!allowed.has(identity)))return false;
    if(after.counts[key]<before.counts[key])improved=true;
  }
  if(improved)return true;
  let beforeLength=before.totalLength,afterLength=after.totalLength;
  if(changedKeys!==undefined) {
    beforeLength=0;afterLength=0;
    for(const key of changedKeys) {
      const prior=before.edgeLengths?.[key],next=after.edgeLengths?.[key];
      if(!Number.isFinite(prior)||!Number.isFinite(next))return false;
      beforeLength+=prior;afterLength+=next;
    }
  }
  return Number.isFinite(beforeLength)&&Number.isFinite(afterLength)
    &&beforeLength-afterLength>=Math.max(8,beforeLength*.03);
}
// Saved positions bypass the first layout. Revisit only overlapping automatic
// labels, using the text boxes already measured for this render. A manual label
// fixes its curve too, so the chosen point stays put.
function improveOpeningLabelRoutes() {
  const { lastGraph: full, graphView: view } = state;
  if (!graphWithinSmallGeometryBudget(full) || view.visibleIds || graphViewIsFiltered()
    || view.nodeItems.size !== full.nodes.length || view.edgeItems.size !== full.edges.length) return;
  const labels = [...view.edgeLabelGeometry], eligibleKeys = new Set();
  for (const [key, {bounds}] of labels) {
    if (!bounds || !view.edgeItems.get(key).getModel().curvePolicy
      || state.edgeLabelPos[key] != null || state.edgeSnapshotLabels[key]?.manual) continue;
    if (labels.some(([other, {bounds:b}]) => key !== other && b && bounds.minX < b.maxX && b.minX < bounds.maxX
      && bounds.minY < b.maxY && b.minY < bounds.maxY)) eligibleKeys.add(key);
  }
  if (!eligibleKeys.size) return;
  // A planner failure must not turn a readable snapshot into a failed open.
  try { improveGraphRoutes({ eligibleKeys }); }
  catch (_) { view.routeQuality = { accepted: false, reason: 'route-error' }; }
}
function improveGraphRoutes({fit=false,eligibleKeys,proposal:preparedProposal}={}) {
  if(typeof FundsGraphRouting==='undefined'||typeof FundsGraphRouteQuality==='undefined')return;
  const graph=state.graph,view=state.graphView;
  const work=preparedProposal?null:{planningMs:0};
  if(work)(view.routeWork||(view.routeWork=Object.create(null)))[state.layout]=work;
  // The planner only chooses between curves. A canvas drawn with straight or
  // right-angled lines keeps that shape; nothing here may bend it.
  if(state.edgeType!=='quadratic'){view.routeQuality={accepted:false,reason:'line-shape',evaluated:false};return;}
  if(state.lastGraph.edges.length>1500||state.lastGraph.nodes.length>3000) {
    view.routeQuality={accepted:false,reason:'obstacle-budget',evaluated:false,coverage:{complete:false},totalEdges:state.lastGraph.edges.length};return;
  }
  const scene=graphRouteScene(eligibleKeys,{planner:!preparedProposal}),before=graphActualRouteQuality(scene);
  if(!before.valid||!before.coverage.complete){
    (view.routeWork||(view.routeWork=Object.create(null)))[state.layout]={planningMs:0};
    view.routeQuality={before,after:before,accepted:false,reason:'quality-budget'};return;}
  const boxes=[...graph.getNodes(),...graph.getEdges()].map(item=>graphItemBounds(item)).filter(Boolean);
  const routingBounds=boxes.length?{minX:Math.min(...boxes.map(b=>b.minX)),minY:Math.min(...boxes.map(b=>b.minY)),
    maxX:Math.max(...boxes.map(b=>b.maxX)),maxY:Math.max(...boxes.map(b=>b.maxY))}:null;
  let proposal=preparedProposal;
  if(!proposal){const started=performance.now();try{proposal=FundsGraphRouting.plan({...scene,maxChecks:120000,maxEdges:320,routingBounds,conservative:true});}
    finally{work.planningMs=performance.now()-started;}}
  if(!proposal.routes.length){view.routeQuality={before,after:before,planner:proposal.stats,accepted:false};return;}
  const clone=value=>JSON.parse(JSON.stringify(value)),cache=clone(view.autoRoutes||{}),camera=graph.get?.('group')?.getMatrix?.();
  const savedCamera=camera?Array.from(camera):null,oldZoom=graph.getZoom?.()||1,fitZoom=view.fitZoom;
  const oldRoutes=new Map(),positions=new Map(scene.nodes.map(n=>[n.id,n]));
  // Measure shortening only for installed geometry that is still changed.
  // Unrelated long relationships must not dilute a local route improvement;
  // the full-scene collision and coverage checks remain authoritative.
  const changedRouteKeys=()=>[...oldRoutes].filter(([item,prior])=>{
    const model=item.getModel();return model.type!==prior.type
      ||JSON.stringify(model.controlPoints||[])!==JSON.stringify(prior.controlPoints);
  }).map(([item])=>edgeKey(item.getModel()));
  const restore=()=>{
    view.autoRoutes=clone(cache);view.fitZoom=fitZoom;
    const group=graph.get?.('group');if(typeof group?.getMatrix==='function')group.setMatrix?.(savedCamera||[1,0,0,0,1,0,0,0,1]);
    for(const [item,route]of oldRoutes){graph.updateItem(item,route);syncGraphEdgeLabel(item);}
    rebuildGraphViewport();applyGraphLabels(false);
  };
  const install=route=>{
    const item=view.edgeItems.get(route.id)||graph.getEdges().find(e=>edgeKey(e.getModel())===route.id);if(!item)return null;
    const m=item.getModel(),source=positions.get(m.source),target=positions.get(m.target);
    if(Object.prototype.hasOwnProperty.call(state.edgeTypes,route.id)||state.edgeBendPos[route.id]?.length||!source||!target||graphEdgeType(m)!=='quadratic')return null;
    if(!oldRoutes.has(item))oldRoutes.set(item,{type:m.type,controlPoints:clone(m.controlPoints||[]),curvePolicy:m.curvePolicy||null});
    view.autoRoutes[route.id]={source:{x:source.x,y:source.y},target:{x:target.x,y:target.y},controlPoints:clone(route.controlPoints)};
    graph.updateItem(item,{type:'quadratic',controlPoints:route.controlPoints,curvePolicy:'obstacle-aware'});syncGraphEdgeLabel(item);return item;
  };
  try {
    for(const route of proposal.routes) {
      const prior=view.autoRoutes[route.id],item=install(route);
      if(preparedProposal&&item) {
        const actual=graphRouteQualityEdge(item),sample=actual&&FundsGraphRouteQuality.sample(actual.path,{steps:24});
        // Control points are not curve extrema: some hosts' container boxes
        // include the whole control hull. Compare the actual sampled path and
        // glyph envelope at the same precision as the routing quality gate.
        const within=sample?.valid&&!sample.truncated&&routingBounds&&sample.points.every(p=>p.x>=routingBounds.minX-1e-6&&p.x<=routingBounds.maxX+1e-6
          &&p.y>=routingBounds.minY-1e-6&&p.y<=routingBounds.maxY+1e-6)&&(!actual.label||actual.label.minX>=routingBounds.minX-1e-6
            &&actual.label.maxX<=routingBounds.maxX+1e-6&&actual.label.minY>=routingBounds.minY-1e-6&&actual.label.maxY<=routingBounds.maxY+1e-6);
        if(!within) {
          if(prior)view.autoRoutes[route.id]=prior;else delete view.autoRoutes[route.id];
          graph.updateItem(item,oldRoutes.get(item));syncGraphEdgeLabel(item);
        }
      }
    }
    rebuildGraphViewport();if(fit)fitGraph();else applyGraphLabels(false);
    const after=graphActualRouteQuality();
    const nodeIds=new Set(scene.nodes.map(n=>n.id));
    const minimumFont=Math.min(...scene.nodes.map(n=>effectiveGraphLabelStyle('node',n.id).fontSize),
      ...state.lastGraph.edges.filter(e=>nodeIds.has(e.source)&&nodeIds.has(e.target)).map(e=>effectiveGraphLabelStyle('edge',edgeKey(e)).fontSize));
    const readingPreserved=Math.min(12,minimumFont*(graph.getZoom?.()||1))+1e-6>=Math.min(12,minimumFont*oldZoom);
    let accepted=readingPreserved&&graphRouteQualityImproves(before,after,changedRouteKeys()),acceptedQuality=accepted?after:before,actualTrials=0;
    if(!accepted) {
      restore();
      const trialScene=graphRouteScene(undefined,{planner:false});
      trialScene.qualityEdges=trialScene.qualityEdges.map(edge=>({...edge,path:edge.path.map(command=>command.slice())}));
      const trialIndices=new Map(trialScene.qualityEdges.map((edge,index)=>[edge.id,index]));
      const trialUnproject=graphUnprojector();
      // G6 attachment points and glyph boxes can differ from the pure planner's
      // approximation. Salvage only independently verified improvements, with
      // a small fixed number of real-render evaluations and no camera changes.
      const severity=new Map();
      for(const [rank,kind]of ['edgeNode','labelNode','edgeNodeLabel','edgeLabel','labelOverlap','crossings'].entries()) {
        for(const witness of before.collisions[kind]||[])for(const value of Object.values(witness)) {
          if(typeof value!=='string')continue;
          const id=value.startsWith('edgeLabel:')?value.slice(10):value;
          if(id.includes('=>')&&!severity.has(id))severity.set(id,rank);
        }
      }
      const trials=[...proposal.routes].sort((a,b)=>(severity.get(a.id)??9)-(severity.get(b.id)??9)||(a.id<b.id?-1:a.id>b.id?1:0));
      for(const route of trials.slice(0,12)) {
        const priorCache=view.autoRoutes[route.id],item=install(route);if(!item)continue;actualTrials++;
        const measured=graphItemBounds(item),inside=measured&&routingBounds&&measured.minX>=routingBounds.minX-1e-6
          &&measured.maxX<=routingBounds.maxX+1e-6&&measured.minY>=routingBounds.minY-1e-6&&measured.maxY<=routingBounds.maxY+1e-6;
        const index=trialIndices.get(route.id),previous=index!==undefined?trialScene.qualityEdges[index]:null;
        const changed=inside&&previous?graphRouteQualityEdge(item,trialUnproject):null;
        if(changed)trialScene.qualityEdges[index]={...changed,path:changed.path.map(command=>command.slice())};
        const trial=changed?graphActualRouteQuality(trialScene):null;
        if(inside&&graphRouteQualityImproves(acceptedQuality,trial,[route.id])){accepted=true;acceptedQuality=trial;continue;}
        if(previous)trialScene.qualityEdges[index]=previous;
        if(priorCache)view.autoRoutes[route.id]=priorCache;else delete view.autoRoutes[route.id];
        graph.updateItem(item,oldRoutes.get(item));syncGraphEdgeLabel(item);
      }
      rebuildGraphViewport();applyGraphLabels(false);
      const final=graphActualRouteQuality();
      if(!accepted||!graphRouteQualityImproves(before,final,changedRouteKeys())){restore();accepted=false;acceptedQuality=before;}else acceptedQuality=final;
    }
    view.routeQuality={before,after:acceptedQuality,proposed:accepted?null:after,planner:proposal.stats,accepted,actualTrials,
      reason:accepted?'actual-curve-improvement':readingPreserved?'actual-quality-retained':'reading-size-retained'};
  } catch(_) {restore();view.routeQuality={before,after:before,accepted:false,reason:'route-recovery'};}
}
function refreshGraphRoutesAndLabels(items=state.graph?.getEdges?.()||[],{labels=true,movingEdges,settledArcs}={}) {
  const graph=state.graph;if(!graph)return;
  window.FundsGraphMotion?.finish(graph);
  const positions={get:id=>graph.findById(id)?.getModel()};
  const simple=graphHasSimpleGeometry(positions);
  if(simple!==state.graphView.routeSimple)items=graph.getEdges?.()||items;
  state.graphView.routeSimple=simple;
  const view=state.graphView;
  const manyArcs=labels && movingEdges?.size>=50 && state.graphSelection?.status?.().dragging
    && !simple && !view.exportDepth && view.clipped?.size>=2000
    && typeof G6!=='undefined' && G6.version==='4.8.19' && view.edgeLabelGeometry;
  const last = manyArcs && view.fanPivot ? view.movingArcs : settledArcs;
  if (movingEdges) view.movingArcs = manyArcs ? new Map() : null;
  for(const item of items) {
    const model=item.getModel(), prior=last?.get(item.getContainer());
    if (prior && model===prior.model && model.curvePolicy==='compact-arc'
      && model.controlPoints===prior.controls && view.mutedEdges.has(prior.key)
      && view.edgeLabelGeometry.get(prior.key)===prior.label
      && item.getKeyShape().attr('path')===prior.path) {
      if (settledArcs && FundsGraphLabelGeometry.currentInlineArc?.(model,prior.label)) {
        // The final pointer sample was already committed. Publish its exact
        // measured label and hit geometry instead of measuring it again.
        rememberGraphAutomaticRoute(model,positions,simple);
        view.hitIndex?.put('edge:'+prior.key,prior.label.bounds,prior.label.text,item,1);
        continue;
      }
      if (manyArcs && movingEdges.has(item)) {
        const c=FundsGraphLabelGeometry.compactControlPoint(prior.source,prior.target);
        if (c) {
          model.controlPoints=[c];
          if (FundsGraphLabelGeometry.moveInlineArc(item,model,prior.label)) {
            prior.controls=model.controlPoints;
            prior.path=item.getKeyShape().attr('path');
            prior.bounds=prior.label.bounds;
            view.movingArcs.set(item.getContainer(),prior);
            continue;
          }
        }
      }
    }
    const route=graphEdgeRoute(model,positions,simple);
    if (movingEdges?.has(item) && model.type === route.type && item.refresh) {
      // G6's move refresh uses the current endpoints and controls without
      // reapplying all element styles or scheduling a second graph update.
      Object.assign(model, route);
      if (manyArcs && route.curvePolicy==='compact-arc' && model.labelPlacement==='inline') {
        const key=edgeKey(model);
        if (view.mutedEdges.has(key) && !view.mirrorDotEdges?.has(key)
          && !Number.isFinite(state.edgeLabelPos[key]) && !state.presentation.edgeLabels[key]?.underline
          && (item.passive ? item.moveInline(view.edgeLabelGeometry.get(key))
            : FundsGraphLabelGeometry.moveInlineArc?.(item,model,view.edgeLabelGeometry.get(key)))) {
          const group=item.getContainer(), style=group.getChildren()[0].attr();
          if (style.opacity===1 && style.strokeOpacity===1 && style.lineCap==='round'
            && !style.lineDash?.length && !style.shadowBlur && !style.matrix && !style.fill
            && typeof style.stroke==='string' && style.lineWidth>0 && style.lineWidth<=8) {
            const label=view.edgeLabelGeometry.get(key);
            view.movingArcs.set(group,{path:style.path,stroke:style.stroke,lineWidth:style.lineWidth,
              bounds:label.bounds,label,key,model,controls:model.controlPoints,
              source:positions.get(model.source),target:positions.get(model.target)});
          }
          // Hit testing is locked to this node until release. The final pass
          // publishes the hit index and the automatic routes together.
          continue;
        }
      }
      item.refresh('move');
    } else if (model.type !== route.type || model.curvePolicy !== route.curvePolicy || (model.lane||0) !== route.lane
      || JSON.stringify(model.controlPoints || []) !== JSON.stringify(route.controlPoints)) {
      if (item.passive && route.curvePolicy==='compact-arc' && route.type===model.type) {
        Object.assign(model,route);
        item.refresh('move');
      } else graph.updateItem(item, route);
    }
    rememberGraphAutomaticRoute(model,positions,simple);
    if(labels)syncGraphEdgeLabel(item, undefined, undefined, !!movingEdges);
  }
  refreshSelectedEdgeAppearance();
  return items;
}
function refreshDraggedGraphGeometry(nodes, { restoreLabels = false, movingEdges, settledArcs } = {}) {
  const graph = state.graph, view = state.graphView, zoom = graph.getZoom?.() || 1;
  // The selection controller already collected the incident edges while
  // updating positions. Reuse that set only for this live fan gesture.
  const collected = view.fanPivot && movingEdges?.size && nodes.length===1;
  const edges = collected ? movingEdges : new Set();
  for (const item of nodes) {
    const { id } = item.getModel();
    syncGraphNodeLabel(item, zoom);
    if (state.presentation.nodeLabels[id]?.underline) FundsGraphPresentation.decorateLabel?.(item,effectiveGraphLabelStyle('node',id));
    if (labelMarked(id)) syncTraceNodeDot(item);
    const annotation = annotationShapes.get(id);
    if (annotation) indexNodeHit(item, annotation, 'annotation:', 4);
    if (collected) continue;
    const attached = item.getEdges?.() || [...view.index?.incidentEdges.get(id) || []].map(key => view.edgeItems.get(key)).filter(Boolean);
    for (const edge of attached) edges.add(edge);
  }
  if (restoreLabels) restoreEdgeLabelPositions(edges);
  const refreshed = refreshGraphRoutesAndLabels([...edges], { movingEdges, settledArcs });
  const rect = view.viewportRect, pad = 120 / zoom;
  if (!view.clipIndex || !rect) return edges;
  const area = {minX:rect.minX-pad,minY:rect.minY-pad,maxX:rect.maxX+pad,maxY:rect.maxY+pad}, inverse = graphUnprojector();
  for (const [kind,items] of [['node',nodes],['edge',refreshed]]) for (const item of items) {
    const arc = kind === 'edge' && movingEdges && view.movingArcs?.get(item.getContainer());
    const key = arc ? arc.key : kind === 'node' ? item.getModel().id : edgeKey(item.getModel());
    const label = arc ? arc.label : kind === 'edge' && view.edgeLabelGeometry.get(key);
    // The convex hull contains the whole quadratic. A muted path has no
    // arrow or shadow and the label envelope is included independently.
    let pathBounds;
    if (arc) {
      const [a,q] = arc.path;
      pathBounds = {minX:Math.min(a[1],q[1],q[3])-12, minY:Math.min(a[2],q[2],q[4])-12,
        maxX:Math.max(a[1],q[1],q[3])+12, maxY:Math.max(a[2],q[2],q[4])+12};
    } else pathBounds = graphItemBounds(item, inverse);
    const bounds = view.clipIndex.replace(kind, key, pathBounds, label?.bounds);
    if (!bounds) continue;
    const visible = FundsGraphViewport.intersects(bounds, area);
    if (setGraphItemVisible(view, item, visible)) {
      view.clipResult = null; view.drawList = null;
      if (kind === 'node') view.drawnNodes += visible ? 1 : -1;
      else view.drawnEdges += visible ? 1 : -1;
    }
  }
  return edges;
}
function rememberGraphAutomaticRoute(model,positions,simple) {
  if(model.curvePolicy!=='compact-arc'||model.type!=='quadratic'||model.controlPoints?.length!==1)return;
  const source=positions.get(model.source),target=positions.get(model.target);if(!source||!target)return;
  const key=edgeKey(model);if(Object.prototype.hasOwnProperty.call(state.edgeTypes,key)||state.edgeBendPos[key]?.length)return;
  const prev=state.graphView.autoRoutes[key], point=model.controlPoints[0];
  // The compact control point is a pure function of the two endpoints.
  // The live model owns it. Avoid duplicating three points, an array and
  // a route record on every large-graph edge. Existing saved recipes and
  // hand-edited or obstacle-aware curves keep their own state.
  if (!prev && state.graphView.index?.nodeIds?.size>=8000) return;
  if (prev?.curvePolicy==='compact-arc' && prev.source.x===source.x && prev.source.y===source.y
    && prev.target.x===target.x && prev.target.y===target.y && prev.controlPoints.length===1
    && prev.controlPoints[0].x===point.x && prev.controlPoints[0].y===point.y) return;
  state.graphView.autoRoutes[key]={source:{x:source.x,y:source.y},target:{x:target.x,y:target.y},
    controlPoints:model.controlPoints.map(p=>({x:p.x,y:p.y})),curvePolicy:'compact-arc'};
}
function syncGraphEdgeLabel(item,outline,anchorOverride,moving=false) {
  if (typeof FundsGraphLabelGeometry === 'undefined' || !item) return;
  if (!item.getKeyShape) { FundsGraphLabelGeometry.plain(item); return; }
  const model = item.getModel(), key = edgeKey(model), view = state.graphView;
  const saved = state.edgeSnapshotLabels[key];
  let ratio = state.edgeLabelPos[key];
  const legacy = ratio == null && saved?.manual !== false && Number.isFinite(saved?.lx) && Number.isFinite(saved?.ly);
  if (item.passive) {
    if (!outline && !anchorOverride && !legacy && !Number.isFinite(ratio) && !view.exportDepth
      && !view.mirrorDotEdges?.has(key) && view.mutedEdges.has(key)) {
      const text=item.getContainer().getChildren()[1],bounds=text.getBBox();
      view.edgeLabelGeometry.set(key,new window.FundsGraphScene.InlineLabel(text));
      view.hitIndex?.put('edge:'+key,bounds,text,item,1);
      return;
    }
    window.FundsGraphScene.promote(item);
  }
  const path = !anchorOverride && (Number.isFinite(ratio) || legacy) ? edgePts(item) : null;
  if (path && legacy) {
    ratio = nearestRatio(path, saved.lx, saved.ly);
    state.edgeLabelPos[key] = ratio;
  }
  const shape = item.getKeyShape(), anchor = anchorOverride || (path ? ptAtRatio(path, ratio) : shape?.getPoint?.(.5));
  const style = graphInteractionEdgeStyle(model, view.mutedEdges.has(key));
  const children = item.getContainer?.()?.get?.('children') || [];
  const a = !Number.isFinite(ratio) && view.routeSimple && shape?.getPoint?.(.48), b = a && shape.getPoint(.52);
  // One of two parallel straight lines carries its amount on its own outer
  // side, level with the chosen point of the line, so the pair never share a spot.
  const lane = model.type === 'line' && model.lane && !model.controlPoints?.length && shape?.getPoint;
  const side = lane ? FundsGraphLabelGeometry.laneNormal?.(shape.getPoint(0), shape.getPoint(1), model.lane) : null;
  const above = !side && !!(a && b && Math.abs(b.y - a.y) <= Math.abs(b.x - a.x) * .12);
  const text = model.label && children.find(s => s.get('name') === 'text-shape');
  if (text) {
    FundsGraphLabelGeometry.useTextLineHit?.(text, graphLabelContext());
    if (typeof G6!=='undefined' && G6.version==='4.8.19') window.FundsGraphViewport?.prepareLabel?.(text);
  }
  raiseGraphEdgeLabel(item, key);
  outline ||= children.find(s => s.get('name') === 'funds-edge-selection-outline');
  const large=view.index?.edgeKeys?.size>=8000;
  const singlePath=large && typeof G6!=='undefined' && G6.version==='4.8.19'
    && model.curvePolicy==='compact-arc' && model.type==='quadratic' && !above && !view.exportDepth;
  const result = FundsGraphLabelGeometry.placeEdge(item, {anchor,above,side,gap:4,style,outline,moving,
    singlePath,skipSnapshot:large,visible:model.label!==undefined});
  if (outline && children[0] !== outline) outline.toBack?.();
  model.labelPlacement = result.mode === 'above' || result.mode === 'side' ? result.mode : 'inline';
  const bounds = result.bbox;
  if (text && anchor) view.edgeLabelGeometry.set(key, {text, anchor:result.anchor || anchor, bounds, displayedBounds:bounds});
  else view.edgeLabelGeometry.delete(key);
  if (state.presentation.edgeLabels[key]?.underline === true) FundsGraphPresentation.decorateLabel?.(item, effectiveGraphLabelStyle('edge',key));
  view.hitIndex?.put('edge:' + key, bounds, text, item, 1);
  syncMirrorDot(item, key, model, result);
  if (typeof G6!=='undefined' && G6.version==='4.8.19') window.FundsGraphViewport?.layerEdgeLabels?.(item);
  const dot = view.mirrorDotEdges?.has(key) && children.find(shape => shape.get('name') === 'funds-mirror-dot-target');
  const dotBounds = dot?.getBBox?.();
  view.hitIndex?.put('dot:' + key, dotBounds, dot, item, 3);
  if (view.clipIndex) {
    if (bounds) view.clipIndex.include('edge', key, bounds);
    if (dotBounds) view.clipIndex.include('edge', key, dotBounds);
  }
}

/* 2+1 in progress (ruling of 2026-12-02): while the background queue still
 * holds the question a dot was drawn for, the dot is blue and breathes. An
 * answered question takes its dot away with the next graph; one the models
 * could not answer leaves the static yellow dot. No text and no count. The
 * dot itself stays a canvas shape with its place, target and click; only its
 * colour changes, and the breathing is a ring outside the canvas. */
const DOT_PAINT={open:{fill:'#ffb81c',stroke:'#7a4b00'},asking:{fill:'#3b9eff',stroke:'#0b4a8f'}};
const ASKING_PULSE_LIMIT=120, ASKING_WATCH_MS=4*60*60*1000, ASKING_READ_MS=30000, ASKING_LIST_MS=10*60*1000, ASKING_REST_MS=60000, ASKING_RELOAD_MS=120000;
const graphAsking={binding:'',positions:new Set(),leaving:new Set(),timer:0,attempts:0,failures:0,started:0,listing:0,waited:false,held:new Map(),sent:new Set(),read:'',rest:0,reloading:null,request:null,pulseTimer:0,layer:null};
function graphAskingBinding() { return `${state.caseId}:${state.canvasId||0}:${state.caseGeneration}:${state.canvasGeneration}`; }
// Only a same-pair group and a traced step are asked in the background.
function graphHitsAsking(hits) {
  const watch=graphAsking;
  if(!watch.positions.size&&!watch.leaving.size||watch.binding!==graphAskingBinding())return false;
  const asked=position=>watch.positions.has(position)||watch.leaving.has(position), step=`trace step:${state.canvasId||0}:`;
  return (hits||[]).some(hit=>hit.kind==='trace'
    ?(hit.anchors||[hit.anchor]).some(anchor=>asked(step+anchor+':target')||asked(step+anchor+':source'))
    :!hit.kind&&hit.group_key!=null&&asked('pair group:'+hit.group_key));
}
function graphNodeAsking(model) {
  const traced=(model?.data?.terminal_subtotals||[]).flatMap(line=>line.trace_anchors||[]).map(anchor=>({kind:'trace',anchor:String(anchor)}));
  return graphHitsAsking([...traced,...[...nodePairHits(model)?.values()||[]].flat()]);
}
function graphDotPaint(shape,asking) {
  if(!shape||shape.destroyed)return false;
  const paint=DOT_PAINT[asking?'asking':'open'];
  if(!!shape.get('fundsAsking')===!!asking&&shape.attr('fill')===paint.fill)return false;
  shape.set('fundsAsking',!!asking);shape.attr(paint);
  return true;
}
// Repaint the dots whose question entered or left the queue. Nothing else of the graph changes.
function applyGraphAsking() {
  const graph=state.graph,view=state.graphView;let changed=false;
  const dot=(item,name)=>item&&!item.destroyed&&(item.getContainer?.()?.get?.('children')||[]).find(shape=>shape.get('name')===name);
  if(graph&&!graph.destroyed&&!view.exportDepth) {
    for(const [key,hits] of view.mirrorDotEdges||[])changed=graphDotPaint(dot(view.edgeItems?.get(key),'funds-mirror-dot'),graphHitsAsking(hits))||changed;
    for(const id of view.traceDotNodes||[]) {
      const item=view.nodeItems?.get(id);
      changed=graphDotPaint(dot(item,'funds-trace-node-dot'),item&&graphNodeAsking(item.getModel()))||changed;
    }
    if(changed&&graph.get?.('autoPaint')!==false)graph.paint();
  }
  // Rings that are in place keep breathing through a read that changed nothing.
  if(changed)scheduleGraphAskingPulses();
}
function clearGraphAskingPulses() {
  clearTimeout(graphAsking.pulseTimer);graphAsking.pulseTimer=0;
  graphAsking.layer?.remove();graphAsking.layer=null;
}
// The rings rest while the picture moves and return where the dots have settled.
function scheduleGraphAskingPulses() {
  const watch=graphAsking;
  if(watch.layer)watch.layer.hidden=true;
  clearTimeout(watch.pulseTimer);watch.pulseTimer=0;
  if(!watch.layer&&!watch.positions.size&&!watch.leaving.size)return;
  watch.pulseTimer=setTimeout(drawGraphAskingPulses,220);
}
function drawGraphAskingPulses() {
  const watch=graphAsking,graph=state.graph,view=state.graphView,container=$('#graphContainer');
  clearGraphAskingPulses();
  // A held preview shows the picture where the camera is not yet, and accounts travelling to a new
  // layout are drawn where they will not stay: wait for either to settle.
  if(view.surfacePan||view.gpu?.zooming||window.FundsGraphMotion?.moving(graph)) { watch.pulseTimer=setTimeout(drawGraphAskingPulses,220);return; }
  if(!graph||graph.destroyed||!container?.appendChild||view.exportDepth||watch.binding!==graphAskingBinding()
    ||window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches)return;
  const width=container.clientWidth,height=container.clientHeight,spots=[];
  const add=(item,name)=>{
    if(spots.length>=ASKING_PULSE_LIMIT||!item||item.destroyed)return;
    const group=item.getContainer?.();
    if(!group||group.get('visible')===false)return;
    const shape=(group.get('children')||[]).find(child=>child.get('name')===name);
    if(!shape||shape.destroyed||shape.get('visible')===false||!shape.get('fundsAsking'))return;
    const box=shape.getCanvasBBox?.();
    if(!box||![box.minX,box.minY,box.maxX,box.maxY].every(Number.isFinite))return;
    const x=(box.minX+box.maxX)/2,y=(box.minY+box.maxY)/2;
    if(x<0||y<0||x>width||y>height)return;
    spots.push({x,y,size:Math.max(6,box.maxX-box.minX)});
  };
  for(const key of view.mirrorDotEdges?.keys()||[])add(view.edgeItems?.get(key),'funds-mirror-dot');
  for(const id of view.traceDotNodes||[])add(view.nodeItems?.get(id),'funds-trace-node-dot');
  if(!spots.length)return;
  const layer=document.createElement('div');layer.className='graph-asking-layer';layer.setAttribute('aria-hidden','true');
  // One clock for every ring, so they breathe together whenever they are redrawn.
  const delay=`-${Date.now()%1800}ms`;
  for(const spot of spots) {
    const ring=document.createElement('i');ring.className='graph-asking-pulse';
    Object.assign(ring.style,{left:`${spot.x}px`,top:`${spot.y}px`,width:`${spot.size}px`,height:`${spot.size}px`,animationDelay:delay});
    layer.appendChild(ring);
  }
  container.appendChild(layer);watch.layer=layer;
}
function graphHasAskableDots() {
  const view=state.graphView;
  if(view.traceDotNodes?.size)return true;
  for(const hits of view.mirrorDotEdges?.values?.()||[])if(hits.some(hit=>hit.kind==='trace'||!hit.kind&&hit.group_key!=null))return true;
  return false;
}
function stopGraphAsking(clear) {
  const watch=graphAsking;
  clearTimeout(watch.timer);watch.timer=0;watch.request?.abort();watch.request=null;
  if(!clear)return;
  if(watch.positions.size||watch.leaving.size) { watch.positions.clear();watch.leaving.clear();applyGraphAsking(); }
  // No question is asked any more: no ring outlives its dot.
  clearGraphAskingPulses();
}
// Another case or canvas: what the former one was asked is withdrawn at once, before its next graph.
function resetGraphAsking() {
  const watch=graphAsking;
  stopGraphAsking(false);
  watch.positions.clear();watch.leaving.clear();watch.binding='';watch.waited=false;watch.held.clear();watch.sent.clear();watch.read='';watch.rest=0;watch.reloading=null;
  clearGraphAskingPulses();
}
/* Read the queue when a graph was drawn, a review card closed or a traced
 * step was sent for review, and keep reading only while the case has work
 * queued. Reads are passive: they never start or restart a question. */
function watchGraphAsking(context=caseContext()) {
  const watch=graphAsking,binding=graphAskingBinding();
  if(!isCurrentCase(context))return;
  watchLedgers(context);
  if(watch.binding!==binding) { resetGraphAsking();watch.binding=binding; }
  if(!graphHasAskableDots()) { stopGraphAsking(true);return; }
  watch.attempts=0;watch.failures=0;watch.started=Date.now();watch.listing=0;
  clearTimeout(watch.timer);watch.timer=setTimeout(()=>pollGraphAsking(context),300);
}
function graphInUse() {
  return state.graphLoading||layoutJob||state.graphView.exportDepth||state.graphSelection?.status?.().dragging
    ||window.FundsGraphMotion?.moving(state.graph)||window.FundsCanvasEditor?.history?.status?.().busy||state.ctx&&!state.ctx.closed;
}
/* While the service derives a case again or compares its books, the figures drawn change by themselves: read again,
 * in place, once they are others. */
const LEDGER_WATCH_MS=10000;
let ledgerWatch=0;
function watchLedgers(context) {
  clearTimeout(ledgerWatch);ledgerWatch=0;
  // Where the comparison broke off the user may start it again from the overview.
  const unread=state.lastGraph?.ledgers_unread;
  if(!unread)return;
  ledgerWatch=setTimeout(async()=>{
    ledgerWatch=0;
    let status;
    try { status=await api(`/api/graph/ledgers-unread?case_id=${encodeURIComponent(context.caseId)}`); } catch(_) { /* The next turn asks again. */ }
    if(!isCurrentCase(context))return;
    // Compared without a finding, no figure changes and none is waiting any more: read again all the same.
    if(status&&(status.analysis_revision!==state.lastGraph?.analysis_revision||status.ledgers_unread!==unread)) {
      if(!graphInUse())try { await reloadGraphAfterAnswer(context); } catch(_) { /* The next turn asks again. */ }
    }
    // The graph just drawn has begun a watch of its own.
    if(isCurrentCase(context)&&!ledgerWatch)watchLedgers(context);
  },LEDGER_WATCH_MS);
}
async function pollGraphAsking(context) {
  const watch=graphAsking,binding=graphAskingBinding();
  const current=()=>isCurrentCase(context)&&watch.binding===binding&&binding===graphAskingBinding();
  watch.timer=0;
  if(!current())return;
  watch.request?.abort();
  const request=watch.request=new AbortController();
  const again=()=>{
    if(Date.now()-watch.started>ASKING_WATCH_MS)return stopGraphAsking(true);
    const wait=++watch.attempts<=6?1500:watch.attempts<=12?3000:10000;
    clearTimeout(watch.timer);watch.timer=setTimeout(()=>pollGraphAsking(context),wait);
  };
  let status;
  // A read that never returns counts as a lost one.
  const expiry=setTimeout(()=>request.abort(),ASKING_READ_MS);
  try { status=await api(`/api/v1/cases/${encodeURIComponent(context.caseId)}/decisions/status`,{signal:request.signal}); }
  catch(error) {
    clearTimeout(expiry);
    if(watch.request!==request||!current())return;
    watch.request=null;
    // A dot is never left blue on a state that can no longer be read.
    if([401,403,404].includes(error?.status)||++watch.failures>=3)return stopGraphAsking(true);
    return again();
  }
  clearTimeout(expiry);
  if(watch.request!==request||!current())return;
  watch.request=null;watch.failures=0;
  // Import questions are queued too; they change no dot and keep no read going.
  const asked=(status.pending||[]).filter(item=>item.domain==='pair'||item.domain==='trace');
  // The background is still listing its questions and gave none of the case yet. Wait for them, but not for
  // ever. A status without the field says so by being busy without a position.
  const listing=!asked.length&&(typeof status.listing==='boolean'?status.listing:!!status.busy&&!(status.pending||[]).length);
  if(!listing) { if(watch.listing)watch.attempts=0;watch.listing=0; }
  else watch.listing=watch.listing||Date.now();
  const goOn=asked.length>0||listing&&Date.now()-watch.listing<=ASKING_LIST_MS;
  const next=new Set(asked.map(item=>`${item.domain} ${item.position}`));
  const drawn=state.lastGraph?.analysis_revision;
  const stale=!!status.analysis_revision&&!!drawn&&status.analysis_revision!==drawn;
  // Every graph read has the case listed anew. Until that list is there, a question missing from it has not ended:
  // its dot stays blue instead of flashing yellow after each answer to another one.
  const relisting=status.listing===true||listing;
  if(relisting)watch.waited=true;
  const missing=[...watch.positions].filter(position=>!next.has(position));
  // What is queued during a listing was already sent. Only then is the reason given for a missing one its own: for
  // one that was merely on the former list it may be that of an earlier revision, and the new list asks it again.
  const over=new Set((status.ended||[]).map(item=>`${item.domain} ${item.position}`));
  const kept=status.listing===true&&goOn?missing.filter(position=>!(over.has(position)&&watch.sent.has(position))
    &&Date.now()-(watch.held.get(position)??Date.now())<=ASKING_LIST_MS):[];
  watch.sent=new Set(status.listing===true?next:[]);
  watch.held=new Map(kept.map(position=>[position,watch.held.get(position)??Date.now()]));
  for(const position of kept)next.add(position);
  const ended=missing.filter(position=>!next.has(position));
  watch.positions=next;
  // An answer was written: the dot stays as it is until the graph that no longer holds it is drawn.
  if(stale)for(const position of ended)watch.leaving.add(position);
  else watch.leaving.clear();
  applyGraphAsking();
  // A question listed and answered between two reads was never seen here: once the list is there, a new revision tells.
  // Nor can a kept one be told from an answered one: that revision is read once.
  if(stale&&(watch.leaving.size||watch.waited&&!relisting||kept.length&&watch.read!==status.analysis_revision)) {
    const busy=watch.reloading&&Date.now()-watch.reloading.began<=ASKING_RELOAD_MS||graphInUse();
    // With more questions to come, a graph that is slow to read is not read again for each answer.
    if(busy||goOn&&Date.now()<watch.rest)return again();
    // One read of the graph per answer. The fresh graph no longer holds an answered dot and starts
    // its own watch; a graph that still holds it shows it as left undecided.
    const began=Date.now(),reloading=watch.reloading={began},answered=[...watch.leaving];
    watch.waited=false;watch.read=status.analysis_revision;
    try { await reloadGraphAfterAnswer(context); } catch(_) { /* The next graph load reads the queue again. */ }
    if(watch.reloading!==reloading)return;
    watch.reloading=null;
    if(!current())return;
    watch.rest=Date.now()+Math.min(ASKING_REST_MS,10*(Date.now()-began));
    // Another question may have been answered while the statistics were read.
    for(const position of answered)watch.leaving.delete(position);
    applyGraphAsking();
    if(!watch.timer&&goOn)again();
    return;
  }
  if(goOn)again();
}
/* An answer written in the background replaces the facts in place: the graph,
 * then the statistics, then the rows shown, each for the binding that asked.
 * The reader owns the table query, so the screen is not withdrawn and the
 * camera, selection and filters stay as the user left them. */
async function reloadGraphAfterAnswer(context) {
  await loadGraph(true,context,{tableQuery:'caller'});
  if(!isCurrentCase(context))return;
  try { await refreshStats(); } catch(_) { /* The header keeps its last numbers. */ }
  if(!isCurrentCase(context))return;
  try { await doSearch(state.search?.page||1,{refresh:true}); } catch(_) { /* The rows are read again with the next query. */ }
}

/* P0-3: a small dot at the amount's top-right corner marks an undecided
 * same-pair edge; clicking it asks the user (a slightly larger transparent
 * target sits under it). Display only: never in the label text, saved canvas
 * or image exports (whose notes carry the count basis instead). */
const MIRROR_DOT_SHAPES=['funds-mirror-dot-target','funds-mirror-dot'];
function syncMirrorDot(item,key,model,placed) {
  const group=item.getContainer?.(), children=group?.get?.('children')||[];
  const existing=MIRROR_DOT_SHAPES.map(name=>children.find(shape=>shape.get('name')===name));
  const box=placed?.bbox, view=state.graphView, hits=view.mirrorDotEdges?.get(key);
  const asking=!!hits&&!view.exportDepth&&graphHitsAsking(hits), paint=DOT_PAINT[asking?'asking':'open'];
  const place=attrs=>{
    MIRROR_DOT_SHAPES.forEach((name,index)=>{
      if(existing[index]){existing[index].attr(attrs[index]);existing[index].show?.();}
      else existing[index]=group?.addShape?.('circle',{name,capture:true,attrs:attrs[index]});
    });
    existing[1]?.set?.('fundsAsking',asking);
    if(asking||graphAsking.layer)scheduleGraphAskingPulses();
  };
  // A source relation without money has no amount label: its direction
  // question's dot sits on the line's midpoint instead.
  const middle=hits?.some(hit=>hit.kind==='direction_question')&&(model.data||model).kind==='source_ledger'
    ?item.getKeyShape?.()?.getPoint?.(.5):null;
  if(middle&&!view.exportDepth&&Number.isFinite(middle.x)&&Number.isFinite(middle.y)){
    place([{x:middle.x,y:middle.y,r:7,fill:'rgba(0,0,0,0)',cursor:'pointer'},{x:middle.x,y:middle.y,r:2.5,...paint,lineWidth:.8,cursor:'pointer'}]);
    return;
  }
  if(!hits||view.exportDepth||model.label===undefined||!box
    ||![box.minX,box.maxX,box.minY].every(Number.isFinite)) {
    if(existing[1]?.get?.('fundsAsking'))scheduleGraphAskingPulses();
    existing.forEach(shape=>shape?.remove?.(true)); return;
  }
  const lines=String(model.label).split('\n');
  // The label is centred: with time or summary lines, the amount line is narrower.
  const right=lines.length>1?(box.minX+box.maxX)/2+Math.max(0,graphTextSize(lines[0],effectiveGraphLabelStyle('edge',key)).width-12)/2:box.maxX;
  const x=right+2,y=box.minY+1;
  place([{x,y,r:7,fill:'rgba(0,0,0,0)',cursor:'pointer'},{x,y,r:2.5,...paint,lineWidth:.8,cursor:'pointer'}]);
}
function syncGraphEdgeLabels() {
  for(const item of state.graph?.getEdges?.()||[])syncGraphEdgeLabel(item);
}
// With a relation selected the control names that relation's line and changes
// only it. With none selected it names the line of the whole canvas.
function syncEdgeTypeControl() {
  const control=$('#edgeTypeSel');if(!control)return;
  const edge=state.graphView.selectedEdge, model=_selItem?.getModel?.();
  control.disabled=!!edge && model?.source===model?.target || state.graphLoading || !!window.FundsCanvasEditor?.history?.status?.().busy || !!layoutJob;
  const label=edge?'所选关系线型':'全部关系线型';
  control.title=label;control.setAttribute?.('aria-label',label);
  control.value=edge?(state.edgeTypes[edge]||state.edgeType):state.edgeType;
}

function findEdgeShapes(edge) {
  const kids = edge.getContainer().get('children') || [];
  return {
    text: kids.find(c => c.get('name') === 'text-shape' || c.get('className') === 'edge-label'),
    bg: kids.find(c => c.get('name') === 'text-bg-shape'),
  };
}

function shapeTx(sh) {
  const m = sh.attr('matrix');
  return m ? { x: m[6], y: m[7] } : { x: sh.attr('x') || 0, y: sh.attr('y') || 0 };
}

function setShapeTx(sh, x, y) {
  sh.set('matrix', [1, 0, 0, 0, 1, 0, x, y, 1]);
}

// 把任意线型（曲线/直线/折线）的边路径统一折算为密集折点 + 累计弧长，
// 标签拖拽按弧长比例定位，三种线型通用
function edgePts(edge) {
  const path = edge.getKeyShape().attr('path');
  if (!path || !path.length) return null;
  const pts = [], spans = [];
  let cur = null;
  for (const s of path) {
    if (!Array.isArray(s)) return null;
    if (s[0] === 'M' || s[0] === 'L') {
      if (![s[1], s[2]].every(Number.isFinite)) return null;
      cur = { x: s[1], y: s[2] };
      pts.push(cur); spans.push(null);
    } else if (s[0] === 'Q') {
      if (!cur || s.length < 5 || !s.slice(1, 5).every(Number.isFinite)) return null;
      const start = cur, at = u => { const v = 1 - u; return {
        x: v * v * start.x + 2 * v * u * s[1] + u * u * s[3],
        y: v * v * start.y + 2 * v * u * s[2] + u * u * s[4] }; };
      for (let i = 1; i <= 24; i++) {
        pts.push(at(i / 24)); spans.push({ at, step: i });
      }
      cur = { x: s[3], y: s[4] };
    } else if (s[0] === 'C') {
      if (!cur || s.length < 7 || !s.slice(1, 7).every(Number.isFinite)) return null;
      const start = cur, at = u => { const v = 1 - u; return {
        x: v * v * v * start.x + 3 * v * v * u * s[1] + 3 * v * u * u * s[3] + u * u * u * s[5],
        y: v * v * v * start.y + 3 * v * v * u * s[2] + 3 * v * u * u * s[4] + u * u * u * s[6] }; };
      for (let i = 1; i <= 24; i++) {
        pts.push(at(i / 24)); spans.push({ at, step: i });
      }
      cur = { x: s[5], y: s[6] };
    }
    // A（弧）/Z（闭合）：直线与折线用不到，跳过
  }
  if (pts.length < 2) return null;
  const acc = [0];
  let total = 0;
  for (let i = 1; i < pts.length; i++) {
    total += Math.hypot(pts[i].x - pts[i - 1].x, pts[i].y - pts[i - 1].y);
    acc.push(total);
  }
  if (!Number.isFinite(total) || total <= 0) return null;
  return { pts, acc, total, spans };
}

// 弧长比例 r∈[0,1] → 路径上的点
function ptAtRatio(P, r) {
  const target = Math.max(0, Math.min(1, r)) * P.total;
  for (let i = 1; i < P.acc.length; i++) {
    if (P.acc[i] >= target) {
      const segLen = (P.acc[i] - P.acc[i - 1]) || 1;
      const u = (target - P.acc[i - 1]) / segLen;
      // Keep the stored chord-length ratio, but evaluate its final parameter
      // on the real curve. Interpolating chord coordinates can visibly detach
      // manual labels from a large bend when the user zooms in.
      const span = P.spans?.[i], point = typeof span?.at === 'function' ? span.at((span.step - 1 + u) / 24) : null;
      if (point && Number.isFinite(point.x) && Number.isFinite(point.y)) return point;
      return { x: P.pts[i - 1].x + (P.pts[i].x - P.pts[i - 1].x) * u,
               y: P.pts[i - 1].y + (P.pts[i].y - P.pts[i - 1].y) * u };
    }
  }
  return P.pts[P.pts.length - 1];
}

// 点 (px,py) 在路径上的最近弧长比例
function nearestRatio(P, px, py) {
  let best = 0.5, bd = Infinity;
  for (let i = 1; i < P.pts.length; i++) {
    const ax = P.pts[i - 1].x, ay = P.pts[i - 1].y;
    const dx = P.pts[i].x - ax, dy = P.pts[i].y - ay;
    const L2 = dx * dx + dy * dy || 1e-6;
    const u = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / L2));
    const qx = ax + dx * u, qy = ay + dy * u;
    const d = (qx - px) * (qx - px) + (qy - py) * (qy - py);
    if (d < bd) {
      bd = d;
      best = (P.acc[i - 1] + Math.sqrt(L2) * u) / P.total;
    }
  }
  return best;
}

function graphEdgeAltPressed(event) {
  const source=event?.originalEvent||event?.event||event;
  return !!source?.altKey;
}
function isLabelShape(target) {
  if (!target || !target.get) return false;
  return target.get('name') === 'text-shape' || target.get('name') === 'text-bg-shape'
      || target.get('className') === 'edge-label';
}

// 手动标签沿完整逻辑路径定位；可见线及选中外圈同步留缝。
function placeEdgeLabel(edge, pt) {
  resetAutoLabelOffset(edge);
  syncGraphEdgeLabel(edge,undefined,pt);
}

// 渲染后恢复用户拖过的标签位置（按弧长比例，任意线型通用）
function restoreEdgeLabelPositions(edges = state.graph.getEdges()) {
  for (const edge of edges) {
    const t = state.edgeLabelPos[edgeKey(edge.getModel())];
    if (t == null) {
      const saved = state.edgeSnapshotLabels[edgeKey(edge.getModel())];
      if (saved?.manual!==false && saved?.lx != null && saved?.ly != null) syncGraphEdgeLabel(edge);
      continue;
    }
    const P = edgePts(edge);
    if (!P) continue;
    const point=ptAtRatio(P,t),key=edgeKey(edge.getModel());
    placeEdgeLabel(edge,point);
    // A lazy label may have no text shape. Keep its saved coordinates current
    // as well, so a full save never serializes the old layout's absolute point.
    state.edgeSnapshotLabels[key]={...state.edgeSnapshotLabels[key],lx:point.x,ly:point.y,manual:true};
  }
}
function captureEdgeLabelRatios(keys = Object.keys(state.edgeSnapshotLabels)) {
  const items=state.graphView.edgeItems;
  for(const key of keys) {
    const saved = state.edgeSnapshotLabels[key];
    if(!saved || state.edgeLabelPos[key]!=null || saved.manual===false || saved.lx==null || saved.ly==null) continue;
    const item=items.get(key);if(!item)continue;
    const path=edgePts(item);if(path) state.edgeLabelPos[key]=nearestRatio(path,saved.lx,saved.ly);
  }
}

function initEdgeLabelDrag(graph) {
  let drag = null;  // { edge, P }

  graph.on('edge:mousedown', e => {
    // Pressing the amount itself slides it along its line. With Alt held
    // (Option on a Mac) the whole relation is the handle: the amount follows
    // the pointer along the line from wherever the line was pressed.
    const onLabel = isLabelShape(e.target), alt = graphEdgeAltPressed(e);
    if (!onLabel && !alt) return;
    if (!e.item || MIRROR_DOT_SHAPES.includes(e.target?.get?.('name'))) return;
    const key=edgeKey(e.item.getModel());
    const anchor=state.graphView.edgeLabelGeometry?.get(key)?.anchor;
    if (!onLabel && (!anchor || e.item.getModel().label === undefined)) return;
    const P = edgePts(e.item);
    if (!P) return;
    if(!startGraphEdgeGesture(e,graph,finish))return;
    const press=onLabel && anchor && Number.isFinite(e.clientX) && Number.isFinite(e.clientY) && graph.getPointByClient(e.clientX,e.clientY);
    drag = { edge: e.item, P, key, offsetX:press?anchor.x-press.x:0, offsetY:press?anchor.y-press.y:0, startX: e.clientX, startY: e.clientY, ratio:state.edgeLabelPos[key],snapshot:state.edgeSnapshotLabels[key],
      context: caseContext(), view: state.graphView, revision: state.graphView.revision };
    e.preventDefault && e.preventDefault();
  });

  // 拖动中用原生事件（鼠标可能离开边线，仍需跟随投影）
  const move = e => {
    if (!drag) return;
    if (!isCurrentGraphGesture(drag, graph)) { drag = null; return; }
    if (!edgeDragStarted(drag, e)) return;
    try {
      const p = graph.getPointByClient(e.clientX, e.clientY);
      let r = nearestRatio(drag.P, p.x+drag.offsetX, p.y+drag.offsetY);
      // Within a few screen pixels of the middle the amount settles on the
      // middle itself, which is also how a moved amount is put back.
      const middle = ptAtRatio(drag.P, .5), at = ptAtRatio(drag.P, r);
      drag.centred = Math.hypot(at.x-middle.x, at.y-middle.y) * (graph.getZoom?.() || 1) <= 6;
      if (drag.centred) r = .5;
      state.edgeLabelPos[edgeKey(drag.edge.getModel())] = r;
      placeEdgeLabel(drag.edge, ptAtRatio(drag.P, r));
    } catch (_) { /* binding may have been revoked */ }
  };

  const finish = cancelled => {
    const active=drag;drag=null;
    if(!active||!isCurrentGraphGesture(active,graph))return;
    if(cancelled && active.moved) {
      if(active.ratio===undefined)delete state.edgeLabelPos[active.key];else state.edgeLabelPos[active.key]=active.ratio;
      if(active.snapshot===undefined)delete state.edgeSnapshotLabels[active.key];else state.edgeSnapshotLabels[active.key]=active.snapshot;
      syncGraphEdgeLabel(active.edge);
    } else if(!cancelled && active.moved && active.centred) {
      // Back on the middle: the amount is no longer a hand-placed one.
      delete state.edgeLabelPos[active.key];delete state.edgeSnapshotLabels[active.key];
      syncGraphEdgeLabel(active.edge);
    }
    finishGraphEdgeGesture(active, cancelled);
  };
  const dispose=bindGraphEdgeGesture(move,finish);
  state.graphDisposers.push(() => { drag = null;dispose(); });


}

/* ---------------- 画布（多桌布）管理 ---------------- */
function promptText(title, defval) {
  // 页面内输入弹窗（不依赖浏览器原生 prompt——内网安全策略可能拦截原生弹窗）
  return new Promise(resolve => {
    const modal = $('#textInputModal');
    const input = $('#tiInput');
    $('#tiTitle').textContent = title || '输入名称';
    input.value = defval || '';
    modal.style.display = 'flex';
    setTimeout(() => { input.focus(); input.select(); }, 50);
    const done = v => {
      modal.style.display = 'none';
      $('#tiOk').onclick = $('#tiCancel').onclick = input.onkeydown = null;
      resolve(v);
    };
    $('#tiOk').onclick = () => done(input.value.trim());
    $('#tiCancel').onclick = () => done(null);
    input.onkeydown = e => {
      if (e.key === 'Enter') done(input.value.trim());
      else if (e.key === 'Escape') done(null);
    };
  });
}

async function refreshCanvasList(keepId, { openRequested = false, openingCase = false, requireTarget = false, optional = false } = {}) {
  const context = caseContext();
  const lst = await api(`/api/canvases?case_id=${context.caseId}`);
  if (!isCurrentCase(context)) return;
  const sel = $('#canvasSel');
  const cur = keepId != null ? keepId : (pendingCanvasId || state.canvasId || 0);
  const wanted = pendingCanvasId;
  const target = pendingGraphContext;
  pendingCanvasId = 0;
  sel.innerHTML = '<option value="0">默认画布</option>' +
    lst.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
  const has = Number(cur) === 0 || lst.some(c => c.id === Number(cur));
  const kept = window.FundsCanvasMemory?.last(context.caseId);
  if (kept && !lst.some(c => c.id === kept)) window.FundsCanvasMemory.remember(context.caseId, 0);
  if (!has && (requireTarget || openRequested) && !optional) {
    sel.value = '';
    throw new Error('指定画布不存在');
  }
  sel.value = has ? String(cur) : '0';
  const resolvedId = Number(sel.value) || 0;
  if (wanted && resolvedId === wanted && resolvedId !== state.canvasId) {
    if (openRequested) {
      return loadCanvas(wanted, { tableQuery: 'caller', openingCase, quiet: optional });
    }
    // ?canvas_id=... 走与用户在下拉里切换完全一致的路径：激活画布、应用快照并重载图谱。
    // 直接 activateCanvas 只会清空图面，不会重新取数。
    setTimeout(() => {
      const node = $('#canvasSel');
      if (!node || node !== sel || pendingGraphContext !== target || !isCurrentCase(context) || node.value !== String(wanted)) return;
      node.value = String(wanted);
      node.dispatchEvent(new Event('change'));
    }, 0);
    return;
  }
  if (wanted && resolvedId !== wanted) revokePendingGraphTarget();
  if (resolvedId !== state.canvasId) {
    activateCanvas(resolvedId, { openingCase });
    if (openingCase && state.firstScreen) state.firstScreen.context = caseContext();
  }
  state.canvasName = state.canvasId
    ? (lst.find(c => c.id === state.canvasId) || {}).name || '' : '';
  return context;
}

function applyCanvasSnapshot(snap) {
  const fullIndex = state.graphView.fullIndex;
  resetGraphView();
  state.graphView.fullIndex = fullIndex;
  state.presentation = newGraphPresentation(snap.display?.edgeKeys === EDGE_KEY_FORMAT ? snap.presentation
    : legacyEdgeStyleKeys(snap.presentation, [...(snap.edges || []), ...(state.lastGraph?.edges || [])]));
  if ((snap.view?.resolution_revision ?? null) !== (state.lastGraph.resolution_revision ?? null)) {
    state.presentation = newGraphPresentation({ ...state.presentation, hiddenAccounts: [], onlyAccounts: null });
  }
  const display = snap.display || {};
  state.layout = ['auto','force','structural','dagre','partition'].includes(display.layout) ? display.layout : 'auto';
  state.layoutDirection = display.layoutDirection === 'TB' ? 'TB' : 'LR';
  if (['quadratic', 'line', 'polyline'].includes(display.edgeType)) state.edgeType = display.edgeType;
  if (Array.isArray(display.edgeLabels)) state.edgeLabels = new Set(display.edgeLabels.filter(key => ['money','time','summary','currency'].includes(key)));
  if (typeof display.showIds === 'boolean') state.showIds = display.showIds;
  if (typeof display.showPhotos === 'boolean') state.showPhotos = display.showPhotos;
  if (['auto', 'focus', 'all'].includes(display.labelMode)) state.graphView.labelMode = display.labelMode === 'all' ? 'all' : 'auto';
  // 快照与导出 HTML 同构：nodes[{id,x,y,label,size,style,img?}] / edges[{source,target,type,controlPoints,label,lx,ly,bw,bh}]
  state.positions = {};
  for (const n of (snap.nodes || [])) state.positions[n.id] = { x: n.x, y: n.y };
  state.edgeLabelPos = {};
  state.edgeBendPos = {}; state.edgeTypes = {};
  state.edgeSnapshotLabels = {};
  for (const e of (snap.edges || [])) {
    const k = edgeKey(e);
    if (Number.isFinite(e.lx) && Number.isFinite(e.ly)) state.edgeSnapshotLabels[k] = { lx:e.lx, ly:e.ly, bw:e.bw, bh:e.bh, manual:e.labelManual!==false };
    if(Number.isFinite(e.labelRatio)&&e.labelRatio>=0&&e.labelRatio<=1)state.edgeLabelPos[k]=e.labelRatio;
    // The three policies are routes this program chose. An older canvas that
    // does not say who chose a route still follows the canvas line for them.
    const automatic=e.routeManual===false||e.routeManual!==true&&['screen-right','compact-arc','obstacle-aware'].includes(e.curvePolicy);
    if(automatic&&['screen-right','compact-arc','obstacle-aware'].includes(e.curvePolicy)&&e.type==='quadratic'&&Array.isArray(e.controlPoints)
      &&e.controlPoints.length===1&&e.controlPoints.every(p=>Number.isFinite(p?.x)&&Number.isFinite(p?.y))) {
      const source=state.positions[e.source],target=state.positions[e.target];
      if(source&&target)state.graphView.autoRoutes[k]={source:{...source},target:{...target},controlPoints:e.controlPoints.map(p=>({x:p.x,y:p.y})),curvePolicy:e.curvePolicy};
    }
    if(!automatic) {
      if (e.controlPoints && e.controlPoints.length) state.edgeBendPos[k] = e.controlPoints.map(p => ({x:p.x,y:p.y}));
      if (['line', 'polyline', 'quadratic', 'loop'].includes(e.type)) state.edgeTypes[k] = e.type;
    }
  }
  // What was made since this save comes over it.
  window.FundsCanvasDrafts?.apply(state.lastGraph);
  state.forceRebuild = true;
  state.forceFit = false;
  window.FundsCanvasEditor?.syncControls?.();
  renderGraph(null, false, { restoringCanvas: true });
  scheduleCanvasOpeningFit();
}

/* Canvases saved before the unambiguous edge key stored edge label and line
 * styles under the plain `source=>target` text. Such a key is restored only
 * when it names exactly one endpoint pair among the saved and current
 * relations; a key two pairs share, or one that cannot be read one way, is
 * dropped rather than applied to a guessed relation. Bend points, routes and
 * label positions are saved with explicit endpoints and need no translation. */
const EDGE_KEY_FORMAT = 'endpoint-pair-v2';
function legacyEdgeStyleKeys(presentation, edges) {
  if (!presentation || typeof presentation !== 'object') return presentation;
  const named = new Map();
  for (const edge of edges) {
    if (edge?.source == null || edge?.target == null) continue;
    const legacy = edge.source + '=>' + edge.target;
    if (!named.has(legacy)) named.set(legacy, new Set());
    named.get(legacy).add(edgeKey(edge));
  }
  const translate = styles => {
    if (!styles || typeof styles !== 'object') return styles;
    const entries = [];
    for (const [key, value] of Object.entries(styles)) {
      const pairs = named.get(key);
      if (pairs?.size === 1) entries.push([[...pairs][0], value]);
      // A relation not on the canvas now: an old key with a single reading
      // (one separator) names its endpoints and moves to their new key.
      else if (!pairs && key.split('=>').length === 2) entries.push([edgeKey({ source: key.split('=>')[0], target: key.split('=>')[1] }), value]);
    }
    return Object.fromEntries(entries);
  };
  return { ...presentation, edgeLabels: translate(presentation.edgeLabels), edgeStyles: translate(presentation.edgeStyles) };
}

function scheduleCanvasOpeningFit() {
  const context=caseContext(),graph=state.graph,view=state.graphView,source=state.lastGraph;
  const investigation=window.FundsInvestigation;
  const windowKey=()=>investigation?.windowKey?.(state.presentation.timeWindow);
  const key=windowKey();
  const camera=()=>JSON.stringify([state.graphCamera?.getIntent?.(),graph?.getZoom?.(),graph?.get?.('group')?.getMatrix?.()||null]);
  let revision=view.revision,layoutRevision=layoutSequence,openingCamera=camera(),timer;
  const cancel=()=>{clearTimeout(timer);if(view.openingFit===intent)view.openingFit=null;};
  const bound=()=>view.openingFit===intent&&isCurrentCase(context)&&graph===state.graph&&view===state.graphView
    &&source===state.lastGraph&&key===windowKey()&&!investigation?.exportWindow?.()?.preview&&!view.exportDepth&&!layoutJob;
  const current=()=>bound()&&revision===view.revision&&layoutRevision===layoutSequence&&openingCamera===camera();
  const consume=()=>{
    if(!current()){cancel();return;}
    // A saved time window may still be awaiting its first projection at 250ms.
    if(investigation?.projectionReady?.()===false)return;
    cancel();
    if(!graph?.getNodes?.().length)return;
    restoreEdgeLabelPositions();
    // Photos are current case records. Saving a canvas never embeds redundant
    // bytes or revives a photo cleared after an older snapshot was written.
    try { fitGraph(1.6); } catch (err) { /* 忽略 */ }
  };
  const intent={cancel,beforeProjection(projectedKey){
    if(projectedKey!==key||!current()){cancel();return null;}
    const previousRevision=revision;
    // Only this projection's synchronous render may advance the opening view.
    // Any user camera action, layout, window/case switch or export cancels it.
    return ()=>{
      if(!bound()||view.revision!==previousRevision+1){cancel();return;}
      revision=view.revision;layoutRevision=layoutSequence;openingCamera=camera();consume();
    };
  }};
  view.openingFit?.cancel();view.openingFit=intent;
  timer=setTimeout(consume,250);
}

// An opening canvas owns one snapshot for the first authoritative publication.
// Keep it on this binding's view so a newer same-binding read may win the race.
// A failed first read replaces the view too. Keep only its unapplied display
// for a retry on this exact binding, never the graph or the right to save.
async function loadOpeningGraph(context, snapshot, options) {
  if (!snapshot) return loadGraph(true, context, options);
  const view = state.graphView, opening = { context, snapshot };
  state.pendingCanvasRestore = view.openingSnapshot = opening;
  try {
    await loadGraph(true, context, options);
    if (opening.error && isCurrentCase(context)) throw opening.error;
  } finally {
    if (view.openingSnapshot === opening) delete view.openingSnapshot;
    else if (state.pendingCanvasRestore === opening) delete state.pendingCanvasRestore;
  }
}

// Claim the new binding before the first asynchronous read. An upgrade or
// import can invalidate its facts, but must never replace its saved view.
async function openBoundCanvas(context, prepare, restore = true) {
  const opening = state.firstScreen = { context, dirty: false };
  try {
    const snapshot = await prepare(opening);
    const target = opening.context;
    if (!isCurrentCase(target)) return;
    if (opening.dirty) {
      opening.dirty = false;
      await refreshStats();
      if (!isCurrentCase(target)) return;
    }
    try {
      await loadOpeningGraph(target, snapshot, { tableQuery: 'caller' });
      if (!isCurrentCase(target)) return;
      if (state.graphLoading) throw new Error('画布尚未载入');
      if (restore) window.FundsWorkspaceSession?.restore();
    } catch (error) {
      // A damaged display must not hide a successfully loaded ledger or
      // let a later save overwrite the stored presentation with defaults.
      if (!isCurrentCase(target) || state.graphLoading) throw error;
      opening.displayError = error;
    }
    await settleFirstScreen(opening, state.search.page || 1);
    if (opening.displayError) throw opening.displayError;
    if (isCurrentCase(target)) return target;
  } catch (error) {
    if (!isCurrentCase(opening.context)) return;
    if (window.FundsUnifiedImport?.pendingWithdrawal?.(opening.context)) {
      withdrawFirstScreen();
      return;
    }
    state.screenFailed = true;
    // A failed query after switching retains the restored display and
    // submitted filters for a read-only retry or another case round trip.
    if (opening.displayError === error) throw error;
    if (opening.queryFailed && !state.graphLoading) window.FundsTableDrafts.withdrawOpening(error);
    else withdrawFirstScreen(error);
    throw error;
  } finally {
    if (state.firstScreen === opening) {
      delete state.firstScreen;
      syncScreenAccess();
    }
  }
}

async function readCanvasSnapshot(context) {
  if (!context.canvasId) return null;
  // Register the target before the GET. A failure leaves only the binding
  // for a read-only retry. A switch or a newer retry retires this request.
  const pending = state.pendingCanvasRestore = { context };
  const saved = await caseRequest(`/api/canvases/${context.canvasId}?case_id=${context.caseId}`);
  if (!isCurrentCase(context) || state.pendingCanvasRestore !== pending) return null;
  if (String(saved.id) !== String(context.canvasId)) throw new Error('返回的画布与请求不一致');
  if (!saved.snapshot || typeof saved.snapshot !== 'object' || Array.isArray(saved.snapshot)) throw new Error('画布快照无效');
  state.canvasName = saved.name ?? state.canvasName;
  window.FundsCanvasDrafts?.receive(context, saved.canvas_draft);
  return saved.snapshot;
}

async function loadCanvas(id, { tableQuery = 'binding', openingCase = false, canSwitch, beforeActivate, quiet = false } = {}) {
  const context = caseContext();
  // A different action may reach the same destination while this one waits.
  // Tell the embedded caller it lost ownership before it can claim that canvas.
  const current = () => {
    if (canSwitch && !canSwitch()) throw new Error('画布已变化，请重新打开');
    return isCurrentCase(context);
  };
  const approved = !hasNodeDrafts() || await leaveNodeDrafts();
  if (!current() || !approved) return;
  let activated;
  if (tableQuery === 'caller') {
    // Startup already resolved the case's requested or scoped canvas.
    // Bind it now, before any failure can leave the default canvas active.
    activateCanvas(id, { openingCase });
    activated = caseContext();
    if (openingCase && state.firstScreen) state.firstScreen.context = activated;
    const snapshot = await readCanvasSnapshot(activated);
    if (!isCurrentCase(activated)) return;
    await loadOpeningGraph(activated, snapshot, { tableQuery: 'caller' });
    if (!isCurrentCase(activated)) return;
    window.FundsWorkspaceSession?.restore();
  } else {
    // An embedded jump must verify its destination before leaving the
    // current canvas. Its caller updates the selector only after success.
    const r = await api(`/api/canvases/${id}?case_id=${context.caseId}`);
    if (!current()) return;
    if (String(r.id) !== String(id)) throw new Error('返回的画布与请求不一致');
    beforeActivate?.();
    if (!current()) return;
    activateCanvas(r.id, { openingCase });
    activated = caseContext();
    state.canvasName = r.name;
    window.FundsCanvasDrafts?.receive(activated, r.canvas_draft);
    const snapshot = Array.isArray(r.snapshot?.nodes) && Array.isArray(r.snapshot.edges) ? r.snapshot : null;
    await openBoundCanvas(activated, () => snapshot);
  }
  if (!isCurrentCase(activated)) return;
  // Reopening where the case was left is not a retrieval the user asked for.
  if (!quiet) toast(`已调阅画布「${state.canvasName}」`);
  return activated;
}

function externalImportPending(context = caseContext()) { return !!window.FundsImportWorkflow?.externalStatus?.(context)?.length; }
function forgetCanvas(context) {
  window.FundsWorkspaceSession?.removeCanvas(context.caseId, context.canvasId);
  window.FundsUnifiedImport?.notifyCanvasDeleted?.(context);
}

function retireMissingCanvas(context) {
  if (!context.canvasId || !isCurrentCase(context)) return;
  retireScreen(new Error('画布已删除，请选择其他画布'), context, { missing: true });
  const selected = $('#canvasSel').selectedOptions?.[0];
  if (selected?.value === String(context.canvasId)) {
    selected.textContent = '画布已删除，请选择其他画布';
    selected.disabled = true;
  }
  forgetCanvas(context);
}

// Only a refusal about this canvas or its full membership disproves the
// screen. A missing flow or rejected optional command does not.
async function reconcileCanvasError(error, context) {
  if (!isCurrentCase(context)) return;
  if (error.status === 404 && error.message === '案件不存在') {
    retireScreen(new Error('案件不存在，请重新选择案件'), context, { missing: true });
  } else if ((error.status === 404 && (error.canvasError === 'missing' || error.message === '画布不存在'))
      || (error.status === 409 && error.message === '核对画布已失效，请重新打开核对')) {
    retireMissingCanvas(context);
  } else if (error.status === 409 && (['membership', 'revision'].includes(error.canvasError) || [
      '图谱依据已更新，请刷新后核对', '图谱上的关系成员已更新，请刷新后核对', '画布追踪已变更，请刷新后重试',
      '流水来源或关联已更新，请重新打开核对', '图谱上的关系成员已更新，请重新打开核对',
      '画布上的流水已在其他窗口变化，请刷新画布后再导出', '来源或关联已更新，请重新分析后导出'].includes(error.message))) {
    await refreshChangedScreen({ retry: true });
  }
}

function bindCanvases() {
  let missingCanvas = null;
  const missingHere = () => missingCanvas && isCurrentCase(missingCanvas);
  const named = () => !!state.canvasId;
  const ready = () => !state.screenFailed && !state.firstScreen && !externalImportPending() && !window.FundsAccountActions?.blocked(caseContext()) && !!state.caseId && !missingHere() && !layoutJob && !state.graphLoading
    && window.FundsInvestigation?.projectionReady?.() !== false
    && !window.FundsMainAccountsActions?.blocked(caseContext())
    && !window.FundsCanvasEditor?.history?.status?.().busy && !cancelAnnotationDrag
    && !state.graphSelection?.status?.().dragging;
  const view = window.FundsCanvasWorkspace.createView(document, { context: caseContext, readName: () => state.canvasName, isCurrent: isCurrentCase });
  const sync = status => {
    view.onState(status);
    operationFeedbackChanged();
    const unavailable = !ready() || status.pending || status.unknown;
    for (const id of ['btnCanvasNew', 'btnCanvasClone', 'btnCanvasSave']) $('#' + id).disabled = unavailable;
    // 删除画布对默认画布不可用：默认画布是案件数据的落点，需先“另存为”再删。
    const removeCanvas = $('#btnCanvasRemove');
    if (removeCanvas) {
      const removeDisabled = unavailable || !named();
      removeCanvas.disabled = removeDisabled;
      removeCanvas.title = removeDisabled
        ? (missingHere() ? '画布已不存在，请在顶栏选择其他画布'
          : !named() ? '默认画布不可删除；如需分离请先“另存为”' : '画布正在处理或结果待核对')
        : `删除画布「${state.canvasName || '当前画布'}」`;
    }
    for (const id of ['btnCanvasRename', 'btnCanvasDel', 'btnCanvasMenuClone']) {
      const row = $('#' + id);
      const disabled = unavailable || (id !== 'btnCanvasMenuClone' && !named());
      row.setAttribute('aria-disabled', String(disabled));
      row.title = disabled ? (missingHere() ? '画布已不存在，请在顶栏选择其他画布' : !named() && id !== 'btnCanvasMenuClone' ? '默认画布请使用另存为' : '画布正在处理或结果待核对') : '';
    }
    // Keep the menu trigger usable so an uncertain result can be reconciled.
    $('#btnCanvasActions').setAttribute('aria-busy', 'false');
    $('#canvasSel').disabled = status.pending || !!window.FundsAccountActions?.blocked(caseContext());
  };
  const actions = window.FundsCanvasWorkspace.create({
    context: caseContext, isCurrent: isCurrentCase, readName: () => state.canvasName,
    deleteBasis: () => ({ revision: state.lastGraph.analysis_revision, membership: state.lastGraph.membership_digest }),
    ready, canLeave: async context => isCurrentCase(context) && (!hasNodeDrafts() || await leaveNodeDrafts()) && isCurrentCase(context),
    ask: view.ask, collect: () => window.__collectSnapshot({ scope: 'all', embedPhotos: false }), holdDraft: () => window.FundsCanvasDrafts?.hold(),
    request: caseRequest, notify: toast, onState: sync, rejected: reconcileCanvasError,
    dismiss: view.dismiss, complete: view.complete, failure: view.failure, showStatus: view.showStatus,
    reconciled: async (rows, context) => {
      // The complete list is for the operation's case. A later selection
      // cannot turn this acknowledgement into a deletion of another canvas.
      const missing = id => id && !rows.some(row => row.id === id);
      const currentMissing = state.caseId === context.caseId && missing(state.canvasId);
      if (missing(context.canvasId) && (!currentMissing || state.canvasId !== context.canvasId)) forgetCanvas(context);
      if (currentMissing) {
        retireMissingCanvas(caseContext());
        // The screen binding was retired, but the unknown write still
        // belongs to the original case and needs a read-only acknowledgement.
        view.showStatus(actions.status(), $('#btnCanvasActions'));
      }
      if (state.caseId !== context.caseId) return;
      const select = $('#canvasSel');
      select.innerHTML = '<option value="0">默认画布</option>' + rows.map(row => `<option value="${row.id}">${esc(row.name)}</option>`).join('');
      if (currentMissing) {
        missingCanvas = caseContext();
        const option = document.createElement('option'); option.value = String(state.canvasId);
        option.textContent = '画布已删除，请选择其他画布'; option.disabled = true;
        select.appendChild(option);
      }
      select.value = String(state.canvasId);
    },
    publish: async (action, context, result, snapshot) => {
      if (!isCurrentCase(context)) return;
      if (action === 'rename' || action === 'save') {
        state.canvasName = result.name;
        const selected = $('#canvasSel').selectedOptions[0];
        if (selected) selected.textContent = result.name;
        try { await refreshCanvasList(context.canvasId); }
        catch (_) { if (isCurrentCase(context)) toast('画布已保存，列表暂未刷新', 'warn', context); return; }
        if (isCurrentCase(context)) toast(action === 'rename' ? '画布已重命名' : '画布形态已保存');
        return;
      }
      const id = action === 'delete' ? 0 : result.canvas_id;
      activateCanvas(id);
      if (action === 'delete') forgetCanvas(context);
      const activated = caseContext();
      state.canvasName = action === 'delete' ? '' : result.name;
      try {
        await openBoundCanvas(activated, async () => {
          await refreshCanvasList(id);
          return action === 'clone' ? snapshot : null;
        }, action === 'delete');
        if (!isCurrentCase(activated)) return;
        toast(action === 'delete' ? '画布已删除，原始流水已保留' : action === 'new' ? '空白画布已创建' : '已另存为新画布，源画布已保留');
      } catch (_) {
        if (isCurrentCase(activated)) toast('画布操作已完成，部分数据未刷新，请重新调阅画布', 'warn', activated);
      }
    }
  });
  view.attach(actions);
  window.FundsCanvasActions = actions;
  for (const [id, action] of [['btnCanvasNew','new'], ['btnCanvasClone','clone'], ['btnCanvasSave','save'],
    ['btnCanvasRemove','delete'], ['btnCanvasRename','rename'], ['btnCanvasDel','delete'], ['btnCanvasMenuClone','clone']]) {
    const button = $('#' + id);
    // 旧宿主/测试桩可能还没有新按钮，缺元素时跳过而不是抛错。
    if (!button) continue;
    button.onclick = event => actions.run(action, id === 'btnCanvasMenuClone' || id === 'btnCanvasRename' || id === 'btnCanvasDel'
      ? $('#btnCanvasActions') : event?.currentTarget || button);
  }
  $('#canvasSel').onchange = async event => {
    let context = caseContext();
    const v = Number(event.target.value) || 0;
    event.target.value = String(state.canvasId);
    const startup = state.firstScreen?.startup;
    if (startup) {
      // As in openManagedCase: the canvas picked during the opening is opened from wherever the opening arrived.
      if (!await startup || !isCurrentCase(context, false)) return;
      context = caseContext(); event.target.value = String(state.canvasId);
    }
    if (v === state.canvasId || actions.status().pending || externalImportPending(context) || window.FundsAccountActions?.blocked(context)) return;
    if (hasNodeDrafts() && !await leaveNodeDrafts()) return;
    if (!isCurrentCase(context) || actions.status().pending || externalImportPending(context)) return;
    missingCanvas = null;
    event.target.value = String(v);
    activateCanvas(v);
    state.canvasName = v ? (event.target.selectedOptions[0] || {}).textContent || '' : '';
    const activated = caseContext();
    try {
      await openBoundCanvas(activated, () => readCanvasSnapshot(activated));
      if (!isCurrentCase(activated)) return;
      await applyPendingFocusEdge();
    } catch (_) { if (isCurrentCase(activated)) toast('画布未能载入，请重新调阅', 'err'); }
    finally { actions.sync(); }
  };
  document.addEventListener('funds:toolbar-menu-change', event => {
    if (event.detail?.open && event.detail.menuId === 'canvasActions') {
      actions.sync();
      if (actions.blocked()) { window.FundsToolbarMenu.close('command'); view.showStatus(actions.status(), $('#btnCanvasActions')); }
    }
  });
  window.addEventListener('funds:graph-metric', () => actions.sync());
  window.addEventListener('funds:import-state', () => actions.sync());
  actions.sync();
}

let graphRequestSequence = 0;
let latestGraphRead = null, publishedGraphSequence = 0;
// The canonical rows are private to a published graph. Keep nested facts
// immutable, but allow the account editor to change its top-level view fields.
const graphFrames = new WeakMap(), streamedMetrics = new WeakMap();
function protectGraphRow(value) {
  if (value && typeof value === 'object') {
    for (const key of Object.keys(value)) protectGraphRow(value[key]);
    Object.freeze(value);
  }
  return value;
}
// Identity and provenance still come exclusively from this one response.
// Equal display values may share immutable storage, never their containing
// account/relationship or an inferred aggregation. Compare every JSON field.
function sameGraphValue(a,b) {
  if (Object.is(a,b)) return true;
  if (!a || !b || typeof a!=='object' || typeof b!=='object' || Array.isArray(a)!==Array.isArray(b)) return false;
  const left=Object.keys(a), right=Object.keys(b);
  if (left.length!==right.length) return false;
  for (let i=0;i<left.length;i++) {
    const k=left[i];
    if (k!==right[i] || !sameGraphValue(a[k],b[k])) return false;
  }
  return true;
}
function graphRowPool() {
  const accounts=new Map(), singles=new Map(), empty=Object.freeze([]);
  const share=(row,field,value)=>{
    if (value!=null && row[field]!=null && sameGraphValue(row[field],value)) {
      row[field]=Object.isFrozen(value) ? value : protectGraphRow(value);
    }
  };
  const array=(row,key)=>{
    const values=row[key];
    if (!Array.isArray(values)) return;
    if (!values.length) row[key]=empty;
    else if (values.length===1 && typeof values[0]==='string') {
      const saved=singles.get(values[0]);
      if (saved) row[key]=saved;
      else if (singles.size<128) singles.set(values[0],Object.freeze(values));
    }
  };
  function endpoint(row,field) {
    const account=accounts.get(row[field]);
    if (!account) return;
    row[field]=account.account;
    const name=field+'_name',names=field+'_names';
    if (typeof account.name==='string' && row[name]===account.name) {
      row[name]=account.name;
      const list=row[names];
      if (Array.isArray(list) && list.length===1 && list[0]===account.name) list[0]=account.name;
    }
    const prefix=field==='source'?'out_':'in_';
    share(row,'funds',account[prefix+'funds']);
    share(row,'amount_totals',account[prefix+'totals']);
    if (typeof row.total==='string' && row.total===account[prefix+'amt']) row.total=account[prefix+'amt'];
  }
  return {
    node(row) {
      accounts.set(row.account,row);
      array(row,'shared_accounts');array(row,'identity_basis');
      array(row,'in_totals');array(row,'out_totals');
    },
    edge(row) {
      endpoint(row,'source');endpoint(row,'target');
      if (typeof row.tmin==='string' && row.tmin===row.tmax) row.tmax=row.tmin;
      array(row,'summaries');array(row,'currencies');
    }
  };
}


function yieldGraphRead() {
  return window.scheduler?.yield ? window.scheduler.yield() : new Promise(resolve=>setTimeout(resolve,0));
}
// First opens can exceed V8's single-string limit. Collect only completed
// UTF-8 records, never publish an intermediate graph or join the full body.
async function readGraphStream(body, current) {
  const reader = body.getReader(), decoder = new TextDecoder('utf-8', {fatal:true});
  const invalid = () => { throw new Error('图谱数据不完整，请重新读取画布'); };
  let graph, nodeCount, edgeCount, measuring, pool, complete = false, pending = '', done = false;
  function accept(record) {
    if (!Array.isArray(record) || complete) invalid();
    const [kind, start, rows, facts] = record;
    if (!graph) {
      if (kind !== 'graph-v1' || record.length !== 4 || !Number.isSafeInteger(start) || start < 0
        || !Number.isSafeInteger(rows) || rows < 0 || !facts || typeof facts !== 'object'
        || Array.isArray(facts) || facts._frame?.base || 'nodes' in facts || 'edges' in facts) invalid();
      nodeCount = start; edgeCount = rows;
      graph = {...facts,nodes:[],edges:[]};
      if (nodeCount>=8000) pool=graphRowPool();
      if (nodeCount>=8000 && state.layout==='auto' && !state.graphInited && window.FundsGraphScene?.measureStream
        && !Object.keys(state.presentation.nodeLabels).length && !Object.keys(state.presentation.edgeLabels).length) {
        measuring=window.FundsGraphScene.measureStream(nodeCount,edgeCount,graphLabelContext(),
          {node:effectiveGraphLabelStyle('node'),edge:effectiveGraphLabelStyle('edge')},current);
      }
    } else if (kind === 'complete') {
      if (record.length !== 1 || graph.nodes.length !== nodeCount || graph.edges.length !== edgeCount) invalid();
      complete = true;
    } else {
      const isNode = graph.nodes.length < nodeCount;
      const target = isNode ? graph.nodes : graph.edges;
      if (kind !== (isNode ? 'nodes' : 'edges') || record.length !== 3 || start !== target.length
        || !Array.isArray(rows) || !rows.length || start + rows.length > (isNode ? nodeCount : edgeCount)) invalid();
      for (const row of rows) {
        if (!row || typeof row !== 'object' || Array.isArray(row)
          || (isNode ? typeof row.account !== 'string' : typeof row.source !== 'string' || typeof row.target !== 'string')) invalid();
        if (pool) {
          if (isNode) pool.node(row);
          else pool.edge(row);
        }
        target.push(graph._frame ? protectGraphRow(row) : row);
      }
      measuring?.add(isNode?'node':'edge',rows,isNode?nodeLabel:edgeLabel);
    }
  }
  try {
    let deadline = performance.now() + 20;
    while (!done) {
      const next = await reader.read();
      if (!current()) return null;
      done = next.done;
      const chunk = decoder.decode(next.value,{stream:!done});
      let from = 0, end;
      while ((end = chunk.indexOf('\n',from)) >= 0) {
        accept(JSON.parse(pending + chunk.slice(from,end)));
        pending = '';
        from = end + 1;
        if (performance.now() > deadline) {
          await yieldGraphRead();
          if (!current()) return null;
          deadline = performance.now() + 20;
        }
      }
      pending += chunk.slice(from);
    }
    if (!complete || pending) invalid();
    if (measuring) {
      const tables=await measuring.finish();
      if (!current()) return null;
      if (tables) streamedMetrics.set(graph,tables);
    }
    return graph;
  } finally {
    measuring?.cancel();
    if (!done) await reader.cancel().catch(()=>{});
    reader.releaseLock();
  }
}
async function expandGraphFrame(payload, base, context, streamed, current) {
  const frame = payload?._frame;
  if (!frame) return payload;
  const { nodes, edges, _frame, ...facts } = payload;
  if (!/^[0-9a-f]{32}$/.test(frame.id) || String(frame.case_id) !== String(context.caseId)
    || String(frame.canvas_id) !== String(context.canvasId || 0)
    || !Array.isArray(nodes) || !Array.isArray(edges)
    || nodes.length !== frame.node_count || edges.length !== frame.edge_count
    || (frame.base !== null && (!base || base.id !== frame.base || !isCurrentCase(base.context)
      || base.revision !== facts.analysis_revision || base.resolution !== facts.resolution_revision))) return null;

  let deadline=performance.now()+12;
  async function expand(rows, prior, isEdge) {
    const result = new Array(rows.length);
    for (let i = 0; i < rows.length; i++) {
      if (i && i%4096===0 && performance.now()>=deadline) {
        await yieldGraphRead();
        if (!current()) return null;
        deadline=performance.now()+12;
      }
      const entry = rows[i], ref = Number.isSafeInteger(entry);
      const row = ref ? (frame.base && entry >= 0 && prior?.[entry]) : entry;
      if (!row || typeof row !== 'object' || Array.isArray(row)
        || (isEdge ? typeof row.source !== 'string' || typeof row.target !== 'string' : typeof row.account !== 'string')) return null;
      rows[i] = ref || streamed ? row : protectGraphRow(row);
      // Only account metadata is editable. Routes, drawn labels and edge
      // styles belong to separate G6 models, never to the money row.
      result[i] = isEdge ? rows[i] : { ...row };
    }
    return result;
  }
  const accounts=await expand(nodes,base?.nodes,false);
  if (!accounts || !current()) return null;
  const relations=await expand(edges,base?.edges,true);
  if (!relations || !current()) return null;
  const graph = {...facts,nodes:accounts,edges:relations};
  if (streamedMetrics.has(payload)) streamedMetrics.set(graph,streamedMetrics.get(payload));
  graphFrames.set(graph,{id:frame.id,context,nodes,edges,revision:facts.analysis_revision,resolution:facts.resolution_revision});
  return graph;
}
function revokeGraphReads() {
  latestGraphRead = { sequence: ++graphRequestSequence, promise: Promise.resolve(null) };
}
async function readGraphData(retry = true, context = caseContext()) {
  if (!isCurrentCase(context)) return null;
  window.FundsEntitySearch?.invalidateAll();
  const read = { sequence: ++graphRequestSequence, promise: null };
  const current = () => isCurrentCase(context) && read.sequence === graphRequestSequence;
  read.promise = (async () => {
    graphMetric('request', { reason: 'load' });
    for (let attempt = 0; ; attempt += 1) {
      try {
        const url = `/api/graph?case_id=${context.caseId}&canvas_id=${context.canvasId || 0}`;
        const prior = graphFrames.get(state.lastGraph);
        const base = prior && isCurrentCase(prior.context) ? prior : null;
        const headers = {'X-FundsTrace-Graph':base ? 'rows-v1:'+base.id : 'rows-v1'};
        if (typeof TextDecoder === 'function' && typeof ReadableStream === 'function') {
          headers.Accept = 'application/x-ndjson';
        }
        let payload = await api(url, {headers});
        const streamed = typeof payload?.body?.getReader === 'function';
        if (streamed) payload = await readGraphStream(payload.body,current);
        if (!current()) return null;
        // A stale or malformed reference must not publish a partial graph.
        let graph = payload?._frame ? await expandGraphFrame(payload,base,context,streamed,current) : payload;
        if (!current()) return null;
        if (!graph) {
          graph = await api(url);
          if (graph?._frame) throw new Error('图谱版本不一致，请刷新后重试');
        }
        return current() ? graph : null;
      } catch (e) {
        if (!current()) return null;
        if (rejectedScreenRead(e, context) || !retry || attempt > 0) throw e;
        // A retry belongs to its original read, never a newer generation.
        await new Promise(r => setTimeout(r, 1500));
        if (!current()) return null;
      }
    }
  })();
  latestGraphRead = read;
  let latest = read, graph = await read.promise;
  // A superseded mutation refresh must wait for the replacement read rather
  // than compensating a committed write against still-stale client state.
  while (isCurrentCase(context) && latest.sequence !== graphRequestSequence) {
    latest = latestGraphRead;
    graph = await latest.promise;
  }
  if (!isCurrentCase(context) || !graph) return null;
  // A conflicting read during membership settlement rules out publishing
  // this snapshot, including through undo. Recheck without an inverse PUT.
  const observed = latest.observedMemberships;
  if (observed && (observed.size !== 1 || !observed.has(graph.membership_digest))) {
    await refreshChangedScreen({ retry: true });
    return null;
  }
  return { graph, sequence: latest.sequence };
}

// Rebind display intent through the same tracked observations, never through
// card text or a persistent identity alias. Amounts and graph facts stay server-owned.
function graphResolutionRebind(previous, next, view, selectedIds, presentation) {
  if ((previous.resolution_revision ?? null) === (next.resolution_revision ?? null)) return null;
  const nodeIds = new Set(next.nodes.map(node => String(node.account)));
  const currentEdges = new Set(next.edges.map(edgeKey));
  const endpoints = graph => {
    const tracked = new Set((graph.tracked_ids || []).map(String)), result = new Map();
    for (const edge of graph.edges || []) for (const rawId of edge.ids || []) {
      const id = String(rawId); if (!tracked.has(id)) continue;
      const pair = { source: edge.source, target: edge.target };
      if (!result.has(id)) result.set(id, pair);
      else {
        const old = result.get(id);
        if (old && (old.source !== pair.source || old.target !== pair.target)) result.set(id, null);
      }
    }
    return result;
  };
  const before = endpoints(previous), after = endpoints(next), targets = new Map(), edgeTargets = new Map();
  const add = (map, key, value) => {
    if (!map.has(key)) map.set(key, new Set());
    map.get(key).add(value);
  };
  for (const [id, old] of before) {
    const current = after.get(id); if (!old || !current) continue;
    add(targets, old.source, current.source); add(targets, old.target, current.target);
    add(edgeTargets, edgeKey(old), edgeKey(current));
  }
  const nodeTargets = id => {
    const result = new Set(targets.get(id) || []);
    if (nodeIds.has(id)) result.add(id);
    return result;
  };
  const one = values => values.size === 1 ? values.values().next().value : null;
  const node = id => id ? one(nodeTargets(id)) : null;
  const edge = key => {
    if (!key) return null;
    const result = new Set(edgeTargets.get(key) || []);
    if (currentEdges.has(key)) result.add(key);
    return one(result);
  };
  const hidden = presentation.hiddenAccounts.map(node);
  const only = presentation.onlyAccounts === null ? null : presentation.onlyAccounts.map(node);
  const previousHidden = new Set(presentation.hiddenAccounts);
  const previousOnly = presentation.onlyAccounts === null ? null : new Set(presentation.onlyAccounts);
  const formerlyVisibleTargets = new Set();
  for (const item of previous.nodes) {
    const id = String(item.account);
    if (!previousHidden.has(id) && (previousOnly === null || previousOnly.has(id))) {
      for (const target of nodeTargets(id)) formerlyVisibleTargets.add(target);
    }
  }
  // Identity filters must follow the same observations as the neighborhood.
  // A split/missing target, or a newly collapsed only/hidden pair, cannot be
  // kept as an apparently complete view of the current funds.
  const filterAmbiguous = hidden.some(id => !id || formerlyVisibleTargets.has(id)) || !!only?.some(id => !id);
  const identityFilters = { hiddenAccounts: [...new Set(hidden)], onlyAccounts: only === null ? null : [...new Set(only)] };
  const root = node(view.root);
  const overview = (!!view.visibleIds && !root) || filterAmbiguous;
  const visibleIds = view.visibleIds && !overview ? new Set() : null;
  if (visibleIds) for (const id of view.visibleIds) for (const target of nodeTargets(id)) visibleIds.add(target);
  return { overview, visibleIds, root, node, edge, identityFilters,
    selection: { nodeIds: [...new Set([...(selectedIds || [])].map(node).filter(Boolean))], edgeKey: edge(view.selectedEdge) } };
}

// Both ordinary publications and history travel replace the graph's facts.
function retireGraphConsumers(context, g) {
  const previous = state.lastGraph;
  if (state.ctx && !state.ctx.closed
      && (previous.analysis_revision !== g.analysis_revision || previous.membership_digest !== g.membership_digest)) {
    // Only an acknowledged in-place judgment may reopen this panel. Even
    // then, retire the old ticket, rows and detail before the next drawing.
    if (state.ctx.reloadingDecision && state.ctx.mirrorSubmitting) beginContextRead(state.ctx, context, g);
    else closeContext();
  }
  if (previous.analysis_revision !== g.analysis_revision || previous.membership_digest !== g.membership_digest) {
    revokeCanvasOutputs();
  }
  if (previous.analysis_revision && previous.analysis_revision !== g.analysis_revision) {
    window.FundsTableDrafts?.withdrawOpening?.();
  } else if (previous.membership_digest && previous.membership_digest !== g.membership_digest) {
    window.FundsTableDrafts?.withdrawMembership?.(g.membership_digest);
  }
}

// The canvas keeps the place of an account that is taken off, for when it comes back. Another account may have been
// put there meanwhile: the one that comes back then gets the nearest free place, and nothing else moves.
function settleReturningAccounts(previous, next) {
  const before=new Set(previous?.withdrawn||(previous?.nodes||[]).map(node=>node.account)), pos=state.positions;
  const placed=next.nodes.filter(node=>Number.isFinite(pos[node.account]?.x)&&Number.isFinite(pos[node.account]?.y));
  if(placed.length<2||placed.every(node=>before.has(node.account)))return;
  const amounts=[],inverse=graphUnprojector(),edges=state.graph?.getEdges?.()||[];
  if(inverse&&edges.length<=800)for(const item of edges){
    const label=graphLabelBounds(item,'edge');if(!label)continue;
    const a=inverse(label.minX,label.minY),b=inverse(label.maxX,label.maxY);
    amounts.push({minX:Math.min(a.x,b.x),minY:Math.min(a.y,b.y),maxX:Math.max(a.x,b.x),maxY:Math.max(a.y,b.y)});
  }
  for(const {id,x,y} of FundsGraphLayout.returnPlaces({amounts,reserved:reservedPlaces(next),nodes:placed.map(node=>({
    ...graphLayoutNode({id:node.account,data:node,fundsLabel:nodeLabel(node),size:nodePhotoUrl(node)?Math.max(40,nodeSize(node)):nodeRenderSize(node),...pos[node.account]},false,placed.length<=500),
    returning:!before.has(node.account)}))})) {
    if(Number.isFinite(x))pos[id]={x,y};
    else delete pos[id];  // Too many for one by one: renderGraph puts them down together.
  }
}

// An account the user fixed keeps its place while it is off the canvas: it comes back there whatever else came.
function reservedPlaces(graph) {
  const present=new Set(graph.nodes.map(node=>node.account));
  return (state.presentation.pinnedAccounts||[]).filter(id=>!present.has(id)&&Number.isFinite(state.positions[id]?.x)
    &&Number.isFinite(state.positions[id]?.y)).map(id=>({x:state.positions[id].x,y:state.positions[id].y}));
}

async function loadGraph(retry = true, context = caseContext()) {
  if (window.FundsUnifiedImport?.pendingWithdrawal?.(context)) return;
  if ((state.screenFailed || state.screenRefreshRequired) && !state.firstScreen) return;
  if (state.pendingCanvasRestore && !state.pendingCanvasRestore.snapshot) return;
  let read;
  do { read = await readGraphData(retry, context); }
  while (read && isCurrentCase(context) && read.sequence !== graphRequestSequence);
  if (!read || !isCurrentCase(context) || read.sequence <= publishedGraphSequence) return;
  const g = read.graph;
  const view = state.graphView;
  const rebinding = graphResolutionRebind(state.lastGraph, g, view, state.graphSelection?.ids, state.presentation);
  // A membership edit can change an existing amount without adding an
  // account. Reconcile only the same full scene, never a filtered projection
  // or an identity revision. Every model still receives its fresh facts.
  const previous = state.lastGraph;
  retireGraphConsumers(context, g);
  const sameSize = !rebinding && !view.visibleIds && !state.justAdded?.size
    && view.nodeItems?.size >= 8000 && view.index === view.fullIndex
    && previous.membership_digest && g.membership_digest && previous.membership_digest !== g.membership_digest
    && previous.analysis_revision === g.analysis_revision
    && view.nodeItems.size === g.nodes.length && view.edgeItems?.size === g.edges.length;
  view.fullIndex = FundsGraphView.createIndex(g);
  const sameRelations = !!sameSize && !graphViewIsFiltered()
    && g.nodes.every(node => view.nodeItems.has(node.account))
    && g.edges.every(edge => view.edgeItems.has(edgeKey(edge)));
  if (rebinding && !rebinding.overview) {
    state.presentation = newGraphPresentation({ ...state.presentation, ...rebinding.identityFilters });
    view.visibleIds = rebinding.visibleIds; view.root = rebinding.root;
    view.selectedAccount = rebinding.node(view.selectedAccount);
    view.hoveredAccount = rebinding.node(view.hoveredAccount);
    view.selectedEdge = rebinding.selection.edgeKey;
  }
  if (view.visibleIds && !rebinding?.overview) {
    // A neighborhood filters display, not subsequent tracing. Reveal exactly
    // the added/explicitly requested flows, without expanding unrelated facts.
    const added = new Set((g.tracked_ids || []).filter(id => !state.tracked.has(id)));
    for (const id of state.justAdded || []) added.add(id);
    view.visibleIds = new Set([...view.visibleIds].filter(id => view.fullIndex.nodeIds.has(id)));
    for (const edge of g.edges) {
      if (!(edge.ids || []).some(id => added.has(id))) continue;
      for (const id of [edge.source, edge.target]) if (view.fullIndex.nodeIds.has(id)) view.visibleIds.add(id);
    }
    const adjacent = view.direction === 'in' ? view.fullIndex.incoming : view.direction === 'out' ? view.fullIndex.outgoing : view.fullIndex.neighbors;
    view.remaining = [...(adjacent.get(view.root) || [])].filter(id => !view.visibleIds.has(id)).length;
  }
  state.lastGraph = g;
  state.graphLoading = false;
  state.tracked = new Set(g.tracked_ids);
  state.mainAccounts = new Set(g.main_accounts || []);
  state.focusNodes = new Map((g.focus_nodes || []).map(f => [f.account, f.scale || 1.6]));
  if (rebinding) window.FundsCanvasEditor?.invalidateResolution?.();
  // Publishing new authority is not an undoable display command and must not
  // be blocked by an edit whose graph refresh discovered the new revision.
  if (view.openingSnapshot) {
    const opening = view.openingSnapshot;
    delete view.openingSnapshot;
    try { applyCanvasSnapshot(opening.snapshot); }
    catch (error) {
      // A damaged display snapshot cannot discard a successful graph read or
      // strand the binding's table refresh. Report it after publishing facts.
      opening.error = error;
      renderGraph();
    }
  } else if (window.FundsCanvasDrafts?.apply(g)) {
    // Reopening the default canvas shows the picture it was left with.
    state.forceRebuild = true; state.forceFit = false;
    renderGraph(null, false, { restoringCanvas: true });
    scheduleCanvasOpeningFit();
  } else {
    settleReturningAccounts(previous, g);
    if (rebinding?.overview) applyGraphOverview(); else renderGraph(rebinding, sameRelations);
  }
  updateHeader();
  publishedGraphSequence = read.sequence;
  refreshStaleTracing(g, context);
  watchGraphAsking(context);
}

/* A case whose traced steps wait for a re-decision (a new rule, or a failed
 * one) is decided again once when it is opened; the canvas says so meanwhile. */
// Automatically drawn steps a withdrawal or refresh took off the canvas are said, as on import.
function traceWithdrawnNotice(answer, context) {
  const steps = Number(answer?.trace_withdrawn?.steps || 0);
  if (steps > 0 && isCurrentCase(context, false)) toast(`有 ${steps} 条追踪的去向没有足够证明，已撤下。`, 'info');
}

const TRACE_REFRESH_BACKOFF = [10000, 30000, 60000];

function refreshStaleTracing(graph, context) {
  // The refresh answers once the case is current, or after at most 20 seconds of a background one
  // under way; a case still waiting is asked again after 10 seconds, and failures back off to 30
  // and 60 seconds, never in a tight loop.
  const key = `${context.caseId}:${context.generation}`;
  if (!graph?.trace_stale) { if (state.traceRefreshFailureKey === key) state.traceRefreshFailures = 0; return; }
  if (state.screenFailed || state.traceRefreshing === key) return;
  if (state.traceRefreshFailureKey !== key) { state.traceRefreshFailureKey = key; state.traceRefreshFailures = 0; }
  const failures = state.traceRefreshFailures;
  const pause = failures ? TRACE_REFRESH_BACKOFF[Math.min(failures, TRACE_REFRESH_BACKOFF.length) - 1]
    : state.traceRefreshTried === key ? TRACE_REFRESH_BACKOFF[0] : 0;
  state.traceRefreshing = key;
  setTimeout(() => {
    // The operation belongs to the case, including a timer spanning a
    // canvas switch. Only a fresh read can publish to the current canvas.
    if (state.screenFailed || !isCurrentCase(context, false) || (!state.graphLoading && !state.lastGraph.trace_stale)) {
      if (state.traceRefreshing === key) state.traceRefreshing = null;
      return;
    }
    void api('/api/track/refresh', { method: 'POST', ...jsonOpts({ case_id: context.caseId }) })
      .then(answer => {
        if (state.screenFailed || !isCurrentCase(context, false)) return;
        if (state.traceRefreshFailureKey === key) state.traceRefreshFailures = 0;
        traceWithdrawnNotice(answer, context);
      })
      .catch(() => { if (state.traceRefreshFailureKey === key) state.traceRefreshFailures += 1; })
      .finally(() => {
        if (state.traceRefreshing === key) state.traceRefreshing = null;
        if (!isCurrentCase(context, false) || state.screenFailed) return;
        state.traceRefreshTried = key;
        void refreshChangedScreen();
      });
  }, pause);
}

function nodeStyle(n) {
  const outgoing=n.out_observation_count ?? n.out_cnt ?? 0, incoming=n.in_observation_count ?? n.in_cnt ?? 0;
  const role=outgoing>0&&incoming>0?'mid':outgoing>0?'src':'sink';
  // A counterparty known by name only is a grey leaf of its own account (F37).
  const fill=n.name_leaf || n.source_ledger?.count && !outgoing && !incoming ? '#8d9ba6' : {src:'#d77d79',mid:'#63b69d',sink:'#7ca6d5'}[role];
  const stroke=n.is_main===1?'#e8c46a':n.is_same_name===1?'#a79be0':n.name_leaf?'#b9c2ca':{src:'#e7a19a',mid:'#9bd6bf',sink:'#b0c8e5'}[role];
  const {shape,icon,...custom}=state.presentation.nodeStyles?.[n.account]||{};
  return {fill,stroke,lineWidth:n.is_main===1?2.8:1.5,shadowBlur:0,
    ...custom};
}
function nodeDisplayShape(id) { return FundsGraphPresentation.sanitizeNode(state.presentation.nodeStyles?.[id]).shape||'circle'; }
function nodeDisplayGroups(id) { return (state.presentation.groups||[]).filter(group=>group.members.includes(id)).map(({id,name,color})=>({id,name,color})); }
function decorateGraphNode(item) {
  const id=item.getModel().id;
  FundsGraphPresentation.decorateNode?.(item,state.presentation.nodeStyles?.[id],{
    groups:nodeDisplayGroups(id),pinned:state.presentation.pinnedAccounts?.includes(id),ink:'#24394c'});
}
function syncGraphDisplayDecorations() {
  const view=state.graphView,presentation=state.presentation,previous=view.displayDecorations||{},
    nodes=new Set([...Object.entries(presentation.nodeStyles||{}).filter(([,style])=>style.icon&&style.icon!=='none').map(([id])=>id),
      ...(presentation.pinnedAccounts||[]),...(presentation.groups||[]).flatMap(group=>group.members)]);
  for(const id of new Set([...nodes,...previous.nodes||[]])) {
    const item=view.nodeItems.get(id);if(item)decorateGraphNode(item);
  }
  const next={nodes};
  for(const [kind,items,styles]of [['node',view.nodeItems,presentation.nodeLabels],['edge',view.edgeItems,presentation.edgeLabels]]) {
    const ids=new Set(Object.entries(styles||{}).filter(([,style])=>style.underline===true).map(([id])=>id));
    for(const id of new Set([...ids,...previous[kind]||[]])) {
      const item=items.get(id);if(item)FundsGraphPresentation.decorateLabel?.(item,effectiveGraphLabelStyle(kind,id));
    }
    next[kind]=ids;
  }
  const dotted=new Set([...view.traceDotNodes||[],...view.cardMarkNodes||[]]);
  for (const key of view.mirrorDotEdges?.keys() || []) {
    view.drawList = null;
    // Keep decisions readable over subsequently appended crossing paths.
    view.edgeItems.get(key)?.getContainer?.()?.toFront?.();
  }
  for(const id of new Set([...dotted,...previous.traceDots||[]])) {
    const item=view.nodeItems.get(id);if(item&&!item.destroyed)syncTraceNodeDot(item);
  }
  next.traceDots=dotted;
  view.displayDecorations=next;
}
/* Mid 4: an undecided traced anchor with no counterparty has no edge; its dot
 * sits at the right end of its own node's subtotal line and opens the trace
 * review at that anchor. Display only, like the edge dot: never in the label
 * text, saved canvas or image exports. A hidden label shows no dot. */
const TRACE_NODE_DOT_SHAPES=['funds-trace-node-dot-target','funds-trace-node-dot'];
/* A node has one label even when its account used several cards: the label shows
 * the card of the latest transaction, and a small circled "!" after that number
 * lists the others on hover (also in the node details). Display only, like the dots. */
const CARD_MARK_SHAPES=['funds-card-mark-target','funds-card-mark','funds-card-mark-text'];
function otherCards(node) {
  if (!node || node.name_leaf) return [];
  // Exclude the number the label shows (the same choice as nodeLabel).
  const shown = String(node.display_account || node.account_number || node.account || '');
  return [...new Set((node.cards || []).map(String).filter(card => card && card !== shown))];
}
function labelMarked(id) {
  const view=state.graphView;
  return !!(view.traceDotNodes?.has(id) || view.cardMarkNodes?.has(id));
}
// The lines under an account's number: its records with no counterparty, then its rows whose direction is open.
function nodeSubtotalLines(data) {
  return [...data?.terminal_subtotals||[],...data?.open_rows?[data.open_rows]:[]];
}
// A node has one dot. As on an edge, a same-pair group is asked before a traced step.
function traceNodeDotLine(model) {
  const lines=nodeSubtotalLines(model?.data), pairs=nodePairHits(model), row=lines.findIndex(line=>pairs?.has(line.label));
  return row>=0?row:lines.findIndex(line=>line.trace_anchors?.length||line.source_id);
}
function nodePairHits(model) {
  return state.graphView.mirrorDotNodes?.get(model?.id);
}
// Marks sit after the right end of one label line, in order; each takes the next free x.
function labelLineMarks(item) {
  const model=item.getModel(), children=item.getContainer?.()?.get?.('children')||[];
  const text=children.find(shape=>shape.get('name')==='text-shape'), box=text?.getBBox?.();
  if(state.graphView.exportDepth||model.label===undefined||!text||text.get?.('visible')===false
    ||!box||![box.minX,box.maxX,box.minY,box.maxY].every(Number.isFinite)) return null;
  const lines=String(text.attr('text')??model.label).split('\n'), height=(box.maxY-box.minY)/lines.length, next=new Map();
  return {lines, place(index, width) {
    if(index<0||index>=lines.length) return null;
    if(!next.has(index)) {
      const ink=Math.max(0,graphTextSize(lines[index],effectiveGraphLabelStyle('node',model.id)).width-12);
      next.set(index,(box.minX+box.maxX)/2+ink/2+.5);
    }
    const x=next.get(index)+2+width/2;
    next.set(index,x+width/2);
    return {x, y:box.minY+height*(index+.5)};
  }};
}
function syncLabelMark(item, names, prefix, spot, attrs, kinds) {
  const group=item.getContainer?.(), children=group?.get?.('children')||[], id=item.getModel().id;
  const existing=names.map(name=>children.find(shape=>shape.get('name')===name));
  if(!spot) { state.graphView.hitIndex?.remove(prefix+id); existing.forEach(shape=>shape?.remove?.(true)); return; }
  names.forEach((name,i)=>{
    if(existing[i]){existing[i].attr(attrs[i]);existing[i].show?.();}
    else group?.addShape?.(kinds[i],{name,capture:i===0,attrs:attrs[i]});
  });
  const bounds=indexNodeHit(item,(group?.get?.('children')||[]).find(shape=>shape.get('name')===names[0]),prefix,3);
  state.graphView.clipIndex?.include('node',id,bounds);
}
function syncTraceNodeDot(item) {
  const model=item.getModel(), view=state.graphView, marks=labelLineMarks(item);
  const others=view.cardMarkNodes?.has(model.id)?otherCards(model.data):[];
  const style=effectiveGraphLabelStyle('node',model.id), ink=style.fill;
  const card=marks&&others.length?marks.place(1,12):null;
  // Top right of the number: lift the circle so its top meets the digits' top (measured at 100% and 150%).
  if(card)card.y-=(Number(style.fontSize)||12)*.16;
  syncLabelMark(item,CARD_MARK_SHAPES,'node-card:',card,card&&[
    {x:card.x,y:card.y,r:8,fill:'rgba(0,0,0,0)',cursor:'help'},
    {x:card.x,y:card.y,r:5.5,fill:'rgba(0,0,0,0)',stroke:ink,lineWidth:1,cursor:'help'},
    {x:card.x,y:card.y+.5,text:'!',fontSize:8,fontWeight:700,fontFamily:'Arial',fill:ink,textAlign:'center',textBaseline:'middle',cursor:'help'}],
    ['circle','circle','text']);
  const subtotals=nodeSubtotalLines(model.data), row=traceNodeDotLine(model);
  const dot=marks&&row>=0&&view.traceDotNodes?.has(model.id)?marks.place(marks.lines.length-subtotals.length+row,5):null;
  const asking=!!dot&&!view.exportDepth&&graphNodeAsking(model);
  syncLabelMark(item,TRACE_NODE_DOT_SHAPES,'node-dot:',dot,dot&&[
    {x:dot.x,y:dot.y,r:7,fill:'rgba(0,0,0,0)',cursor:'pointer'},
    {x:dot.x,y:dot.y,r:2.5,...DOT_PAINT[asking?'asking':'open'],lineWidth:.8,cursor:'pointer'}],['circle','circle']);
  if(dot) {
    (item.getContainer?.()?.get?.('children')||[]).find(shape=>shape.get('name')===TRACE_NODE_DOT_SHAPES[1])?.set?.('fundsAsking',asking);
    if(asking||graphAsking.layer)scheduleGraphAskingPulses();
  }
}

// Commands retain their opening selection and reject callbacks from an old canvas.
window.FundsCanvasDisplay=Object.freeze((()=>{
  const ready=()=>!!state.caseId&&!!state.graph&&!state.graphLoading&&!layoutJob&&!state.graphView.exportDepth
    &&!window.FundsCanvasEditor?.history.status().busy&&!!window.FundsCanvasEditor?.command;
  const snapshot=()=>({context:caseContext(),revision:state.graphView.revision,graph:state.graph,source:state.lastGraph,
    nodeIds:[...(state.graphSelection?.ids||[])].filter(id=>state.graphView.nodeItems.has(id)),
    edgeKeys:state.graphView.selectedEdge?[state.graphView.selectedEdge]:[],
    pinnedIds:[...(state.presentation.pinnedAccounts||[])]});
  const current=token=>!!token&&isCurrentCase(token.context)&&token.revision===state.graphView.revision
    &&token.graph===state.graph&&token.source===state.lastGraph;
  async function edit(label,token,apply,rebuild=false) {
    if(!ready()||!current(token))return false;
    let applied=false;
    const accepted=await window.FundsCanvasEditor.command(label,()=>{
      if(!current(token))return;
      savePositions();apply();state.presentation=newGraphPresentation(state.presentation);
      state.forceFit=false;if(rebuild)state.forceRebuild=true;
      renderGraph();window.FundsCanvasEditor.syncControls();applied=true;
    });
    return accepted===true&&applied;
  }
  function nodeProperty(property,value,token=snapshot()) {
    const safe=FundsGraphPresentation.sanitizeNode({[property]:value});
    if(!Object.hasOwn(safe,property)||!token.nodeIds.length)return Promise.resolve(false);
    return edit(property==='shape'?'更改节点形状':'更改节点图标',token,()=>{
      for(const id of token.nodeIds)Object.defineProperty(state.presentation.nodeStyles,id,{enumerable:true,configurable:true,writable:true,
        value:{...(state.presentation.nodeStyles[id]||{}),[property]:value}});
    },property==='shape');
  }
  return {ready,snapshot,
    setNodeShape:(value,token)=>nodeProperty('shape',value,token),setNodeIcon:(value,token)=>nodeProperty('icon',value,token),
    setUnderline(value,token=snapshot()) {
      if(typeof value!=='boolean'||!token.nodeIds.length&&!token.edgeKeys.length)return Promise.resolve(false);
      return edit('更改标签下划线',token,()=>{
        for(const [map,ids]of [[state.presentation.nodeLabels,token.nodeIds],[state.presentation.edgeLabels,token.edgeKeys]])
          for(const id of ids)Object.defineProperty(map,id,{enumerable:true,configurable:true,writable:true,value:{...(map[id]||{}),underline:value}});
      });
    },
    setPinned(value,token=snapshot()) {
      if(typeof value!=='boolean'||!token.nodeIds.length)return Promise.resolve(false);
      return edit(value?'固定节点布局位置':'取消固定节点布局位置',token,()=>{
        const pinned=new Set(state.presentation.pinnedAccounts||[]);
        for(const id of token.nodeIds)value?pinned.add(id):pinned.delete(id);
        state.presentation.pinnedAccounts=[...pinned];
      });
    },
    preset(name,token=snapshot()) {
      if(!['default','report'].includes(name))return Promise.resolve(false);
      return edit(name==='report'?'应用报告阅读预设':'应用默认阅读预设',token,()=>{
        state.graphView.labelMode=name==='report'?'all':'auto';
        state.edgeLabels=new Set(name==='report'?['money','time']:['money']);
        state.showIds=name==='default';
        // Presets only control reading density; analyst marks, scopes and geometry survive.
      });
    }};
})());
function syncNodeIdentityRings() {
  for(const item of state.graph.getNodes()) {
    const m=item.getModel(),n=m.data||{},group=item.getContainer?.();
    const kind=n.is_main===1?'main':n.is_same_name===1?'same':null;
    let ring=(group?.get?.('children')||[]).find(shape=>shape.get('name')==='funds-identity-ring');
    const custom=state.presentation.nodeStyles?.[m.id];
    let border=(group?.get?.('children')||[]).find(shape=>shape.get('name')==='funds-photo-border');
    if(m.type==='image'&&custom&&(custom.stroke||custom.lineWidth)) {
      const size=Array.isArray(m.size)?Math.max(...m.size):m.size||40;
      const attrs={x:0,y:0,r:size/2,stroke:custom.stroke||nodeRing(n),lineWidth:custom.lineWidth||1.5,fill:null};
      if(border)border.attr(attrs);else group?.addShape?.('circle',{name:'funds-photo-border',capture:false,attrs});
    } else border?.remove?.();
    if(!kind){ring?.remove?.();continue;}
    const size=Array.isArray(m.size)?Math.max(...m.size):m.size||32;
    const attrs={x:0,y:0,r:size/2+2.5,stroke:kind==='main'?'#e8c46a':'#a79be0',lineWidth:1.2,fill:null,shadowBlur:0};
    if(ring)ring.attr(attrs);else ring=group?.addShape?.('circle',{name:'funds-identity-ring',capture:false,attrs});
  }
}

// 节点描边/头像描边色：主账号金 > 同户名蓝 > 角色色
function nodeRing(n) {
  if (n.is_main === 1) return '#e8c46a';
  if (n.is_same_name === 1) return '#a79be0';
  const outgoing=n.out_observation_count ?? n.out_cnt ?? 0, incoming=n.in_observation_count ?? n.in_cnt ?? 0;
  return (outgoing > 0 && incoming > 0) ? '#63b69d' : (outgoing > 0 ? '#d77d79' : '#7ca6d5');
}

// 有照片且开关打开时，节点用圆形头像替代圆点
function nodePhotoUrl(n) {
  if (!state.showPhotos || !n.photo_at) return null;
  return `/api/account-photos/img?case_id=${state.caseId}&account=${encodeURIComponent(n.account)}`
       + `&ring=${encodeURIComponent(nodeRing(n))}&v=${encodeURIComponent(n.photo_at)}`;
}

function nodeSize(n) {
  const scale=state.focusNodes.get(n.account)||1;
  // Past a dozen records the size keeps growing slowly, so busy centers stand out.
  const records=(n.in_observation_count ?? n.in_cnt ?? 0)+(n.out_observation_count ?? n.out_cnt ?? 0);
  const base=state.presentation.nodeStyles?.[n.account]?.size ?? (28+Math.min(24,records*2)+Math.min(24,Math.round(6*Math.log2(Math.max(1,records/12))))+(n.is_main===1?6:n.is_same_name===1?3:0));
  return Math.max(Math.round(base*scale),nodePhotoUrl(n)?Math.round(40*scale):0);
}
function nodeRenderSize(n) {
  const size=nodeSize(n);return !nodePhotoUrl(n)&&nodeDisplayShape(n.account)==='ellipse'?[Math.round(size*1.4),size]:size;
}

function nodeLabel(n) {
  const star = n.is_main === 1 ? '★ ' : (n.is_same_name === 1 ? '◆ ' : '');
  const name = n.name || '(未知)';
  const number = n.display_account || n.account_number || (String(n.account || '').startsWith('fte_') ? '—' : n.account || '');
  // A name leaf has no number; its key is a display key only (F37).
  let t = n.name_leaf ? `${star}${name}` : `${star}${name}\n${number}`;   // 户名 / 卡号或账号，内部实体标识不作号码展示。
  if (state.showIds && n.id_no) t += `\n证件 ${n.id_no}`;   // 身份证号（可在工具栏开关）
  // Records with no counterparty: exact subtotals of this account, one line each (F37).
  for (const line of n.terminal_subtotals || []) // A fee inside a payment is no payment of its own: its line states the amount alone.
    t += `\n${line.label} ${!line.cnt && line.amount_totals?.length ? '' : `${FundsMoney.count(line.cnt)}笔·`}${totalLabel(line.amount_totals, line.total)}`;
  if (n.open_rows) t += `\n收付待定 ${FundsMoney.count(n.open_rows.cnt)}条·${totalLabel(n.open_rows.amount_totals)}`;
  return t;
}

/* ---------- 边标签（多选分行） ---------- */
// 连线标签随画布进入 PNG、PDF 与 HTML。没有时区的零点只证明到日，只写日期（transaction_time.written）。
function fmtEdgeSpan(edge) {
  const a = FundsTime.text(edge, 'tmin'), b = FundsTime.text(edge, 'tmax');
  if (!a) return '';
  return a === b ? a : `${a} ~ ${b}`;    // 完整年月日时分秒
}

function edgeLabel(e) {
  if (e.kind === 'source_ledger') return '';
  const lines = [];
  const s = state.edgeLabels;
  const pendingPair = Boolean(e.source_observation_notice);
  let printedCurrencies = false;
  // Every record counted on another edge (a same-side pair judged one across two
  // edges): no count or amount of its own. A mixed edge keeps its normal label.
  const elsewhere = e.cnt === 0 && Number.isInteger(e.counted_elsewhere) && e.counted_elsewhere > 0;
  const count = fundsCount(e.funds, e.cnt).replace(/ /g, '');
  const countLabel = elsewhere ? '已计入另一连线' : pendingPair ? `${count}（同笔待核）` : count;
  if (elsewhere && s.has('money')) lines.push(countLabel);
  else if (s.has('money') && (e.cnt != null || e.total != null || e.amount_totals?.some(item => item.amount != null))) {
    const currency = e.currencies?.length === 1 ? e.currencies[0] : '';
    const amounts = totalLabel(e.amount_totals, e.total, currency);
    // An explicitly enabled currency field spells out CNY on its own amount.
    lines.push((pendingPair ? '原额合计' : '') + (s.has('currency') ? amounts.replace(/^¥/gm, 'CNY ') : amounts), countLabel);
    printedCurrencies = !!e.amount_totals?.length || (e.total != null && !!currency);
  }
  if (s.has('currency') && !printedCurrencies) {
    const currencies = e.amount_totals?.length ? e.amount_totals.map(item => item.currency || '未标注币种') : e.currencies;
    if (currencies?.length) lines.push(currencies.join(' / '));
  }
  if (s.has('summary') && e.summaries?.length) lines.push(e.summaries.join('\n'));
  if (s.has('time')) {
    const t = fmtEdgeSpan(e);
    if (t) lines.push(t);
  }
  return lines.join('\n');
}

function matchesGraphStyle(current, expected) {
  for (const key in expected) {
    if (!Object.hasOwn(expected,key)) continue;
    const actual = current?.[key], value = expected[key];
    if (actual === value) continue;
    if (Array.isArray(value) && !value.length && Array.isArray(actual) && !actual.length) continue;
    if (typeof value !== 'object' || JSON.stringify(actual) !== JSON.stringify(value)) return false;
  }
  return true;
}

function appendGraphItems(graph, nodes, edges, currentNodes, currentEdges, changed) {
  const additions = [];
  for (const model of nodes) {
    const item = currentNodes.get(model.id);
    if (!item) { changed?.node.add(model.id); additions.push({ type: 'node', model }); continue; }
    const current = item.getModel();
    if (current.type !== model.type || current.img !== model.img || current.x !== model.x || current.y !== model.y
      || JSON.stringify(current.size) !== JSON.stringify(model.size) || current.label !== model.label
      || !matchesGraphStyle(current.style, model.style) || !matchesGraphStyle(current.labelCfg?.style, model.labelCfg.style)) {
      if (changed) {
        changed.node.add(model.id);
        for (const edge of item.getEdges()) changed.edge.add(edgeKey(edge.getModel()));
      }
      graph.updateItem(item, model);
    }
    current.data = model.data;
    current.fundsLabel = model.fundsLabel;
  }
  for (const model of edges) {
    const item = currentEdges.get(edgeKey(model));
    if (!item) { changed?.edge.add(edgeKey(model)); additions.push({ type: 'edge', model }); continue; }
    const current = item.getModel();
    if (current.type !== model.type || current.curvePolicy !== model.curvePolicy || current.label !== model.label
      || (current.lane || 0) !== (model.lane || 0)
      || JSON.stringify(current.controlPoints || []) !== JSON.stringify(model.controlPoints)
      || !matchesGraphStyle(current.style, model.style) || !matchesGraphStyle(current.labelCfg?.style, model.labelCfg.style)) {
      changed?.edge.add(edgeKey(model));
      graph.updateItem(item, model);
    }
    current.data = model.data;
    current.fundsLabel = model.fundsLabel;
  }
  if (additions.length) graph.addItems(additions, false);
  graph.data({ nodes: graph.getNodes().map(item => item.getModel()), edges: graph.getEdges().map(item => item.getModel()) });
}

function renderGraph(rebinding = null, reconcileMembership = false, { restoringCanvas = false } = {}) {
  // A relation or account this drawing takes away takes its ring along.
  if (graphAsking.layer) scheduleGraphAskingPulses();
  closeEdgeTraceDialog(false);
  clearGraphLocateFeedback();
  clearGraphHover();
  state.graphCamera?.resize();
  state.graphCamera?.cancelComposition?.();
  state.graphView.previewAccounts?.clear();
  syncEdgeTypeControl();
  if (!state.graph) return;
  cancelGraphLayout();
  const selectedIds = new Set(rebinding ? rebinding.selection.nodeIds : state.graphSelection?.ids || []);
  const selectedEdgeKey = rebinding ? rebinding.selection.edgeKey : state.graphView.selectedEdge;
  let detail = _selItem && $('#drawer').classList.contains('open') ? {
    node: !_selItem.getModel().source, id: _selItem.getModel().id, key: edgeKey(_selItem.getModel()),
  } : null;
  if (detail && rebinding) {
    const mapped = detail.node ? rebinding.node(detail.id) : rebinding.edge(detail.key);
    detail = mapped ? { ...detail, [detail.node ? 'id' : 'key']: mapped } : null;
  }
  const camera = state.graph.get?.('group')?.getMatrix?.();
  const savedCamera = camera ? Array.from(camera) : null;
  if (_selItem) closeDrawer(false);
  restoreGraphClipping();
  const renderContext = caseContext();
  const view = state.graphView;
  const oldNodes=state.graph.getNodes(),oldEdges=state.graph.getEdges();
  const canPreserveLive=state.graphInited&&!!view.index&&!state.forceRebuild;
  clearTimeout(view.labelTimer); view.labelTimer=null;
  if (view.viewportFrame != null) cancelAnimationFrame(view.viewportFrame);
  view.viewportFrame=null;
  // changeData disposes removed items before emitting geometry notifications.
  // Revoke drawing caches first; rebuild them from the replacement items below.
  const retained = canPreserveLive && oldNodes.length >= 8000 && view.clipIndex && !rebinding
    ? { hits:view.hitIndex, geometry:view.edgeLabelGeometry, dots:view.mirrorDotEdges,
        edgeItems:view.edgeItems, nodeItems:view.nodeItems, muted:view.mutedEdges,
        clip:view.clipIndex, traceNodes:new Set([...view.traceDotNodes||[],...view.cardMarkNodes||[]]) } : null;
  view.gpu?.finishFan?.(); view.fanPivot=null;
  view.movingArcs=null; view.arcPreview=false;
  view.edgeGesture=null; view.overviewMove=null; view.clipIndex=null; view.clipResult=null; view.drawList=null; view.nodeItems=new Map(); view.edgeItems=new Map();
  view.hitIndex = typeof FundsGraphViewport === 'undefined' ? null : FundsGraphViewport.createHitIndex();
  view.edgeLabelGeometry = new Map();
  view.revision += 1;
  const full = state.lastGraph;
  const projected=window.FundsInvestigation?.displayGraph?.(full)||full;
  const scoped = view.visibleIds ? {
    nodes: projected.nodes.filter(node => view.visibleIds.has(node.account)),
    edges: projected.edges.filter(edge => view.visibleIds.has(edge.source) && view.visibleIds.has(edge.target)),
  } : projected;
  // The validated full index already excludes dangling or duplicate IDs.
  // In an unfiltered view with exactly this population, avoid rebuilding
  // the same endpoint and relationship sets just to discard them again.
  const fullScene = scoped === full && !graphViewIsFiltered()
    && view.fullIndex?.nodeById?.size === full.nodes.length
    && view.fullIndex?.edgeByKey?.size === full.edges.length;
  const filtered = !fullScene && typeof FundsGraphPresentation !== 'undefined'
    ? FundsGraphPresentation.displayData(scoped, state.presentation) : scoped;
  const g = window.FundsInvestigation?.scopeGraph?.(filtered, projected) || filtered;
  view.mirrorDotEdges = mergeDotHits(mirrorDotEdgeHits(g.edges, full.mirror_pending, g.nodes),
    sameSideDotEdgeHits(g.edges, full.same_side_pending, g.nodes), traceDotEdgeHits(g.edges, full.trace_pending),
    directionQuestionDotHits(g.edges));
  view.mirrorDotNodes = mergeNodeHits(mirrorDotNodeHits(g.nodes, g.edges, full.mirror_pending),
    sameSideDotNodeHits(g.nodes, g.edges, full.same_side_pending));
  view.traceDotNodes = new Set(g.nodes.filter(n => nodeSubtotalLines(n).some(line => line.trace_anchors?.length || line.source_id
    || view.mirrorDotNodes.get(n.account)?.has(line.label))).map(n => n.account));
  view.cardMarkNodes = new Set(g.nodes.filter(n => otherCards(n).length).map(n => n.account));
  updateGraphLedgerSummary(g.ledger_summary, g.edges.some(edge => edge.source_observation_notice), projected.undrawn, full.trace_stale);
  view.index = projected!==full || view.visibleIds || graphViewIsFiltered() ? FundsGraphView.createIndex(g)
    : (view.fullIndex || FundsGraphView.createIndex(g));
  view.amountWidths = typeof FundsGraphRelations !== 'undefined' && state.presentation.amountWidth.enabled
    ? FundsGraphRelations.encodeWidths(projected.edges, state.presentation.amountWidth.currency) : null;
  const pos = state.positions;
  const hasPosition=id=>Number.isFinite(pos[id]?.x)&&Number.isFinite(pos[id]?.y);
  const oldIds=retained?.nodeItems?.size===oldNodes.length ? retained.nodeItems : new Set(oldNodes.map(node=>node.getModel().id));
  const trulyNew=g.nodes.some(n=>!hasPosition(n.account)&&!oldIds.has(n.account));
  // Only an append takes the live drag geometry as its authority. Ordinary
  // renders must apply explicit align/distribute/history/snapshot positions.
  if(trulyNew&&canPreserveLive)for(const node of oldNodes){const m=node.getModel();
    if(Number.isFinite(m.x)&&Number.isFinite(m.y) && (pos[m.id]?.x!==m.x || pos[m.id]?.y!==m.y)) pos[m.id]={x:m.x,y:m.y};}
  const hasSavedPositions=g.nodes.some(n=>hasPosition(n.account));
  const W = $('#graphContainer').clientWidth || 900, H = $('#graphContainer').clientHeight || 600;
  const nodes = g.nodes.map(n => {
    const p = pos[n.account];
    const focusScale = state.focusNodes.get(n.account) || 1;
    const isFocus = focusScale > 1;
    const nd = {
      id: n.account, type:nodeDisplayShape(n.account), fundsLabel: nodeLabel(n), data: n,
      x: p ? p.x : null, y: p ? p.y : null,
      size: nodeRenderSize(n),
      style: nodeStyle(n),
      labelCfg: {style: effectiveGraphLabelStyle('node',n.account)},
    };
    const purl = nodePhotoUrl(n);
    if (purl) {          // 有照片：圆形头像替代圆点（描边色含在头像图里，
                         // 不能带圆点的 fill/stroke/shadow 样式，否则 G6 会在图下画出色块）
      nd.type = 'image';
      nd.img = purl;
      nd.size = Math.max(nd.size, isFocus ? Math.round(40 * focusScale) : 40);
      nd.style = {};
    }
    return nd;
  });
  const byId = new Map();
  for (const node of nodes) byId.set(node.id,node);
  // Cache the initial uniform layout's dimensions, never a raster or a
  // shortened label. Bound the table to the initial scene and drop it on
  // shrink, replacement, manual typography, font load or context change.
  const coldOverview=!hasSavedPositions && nodes.length>=8000 && state.layout==='auto' && !canPreserveLive;
  const metrics=view.layoutMetrics;
  const font=(coldOverview || (metrics && retained && nodes.length>=oldNodes.length))
    && !Object.keys(state.presentation.nodeLabels).length
    && window.FundsGraphLabelGeometry?.layoutFont?.(graphLabelContext(),effectiveGraphLabelStyle('node'));
  let prepared=streamedMetrics.get(full);
  streamedMetrics.delete(full);
  if (prepared) {
    const matches=(table,f)=>f && table.context===f.context && table.key===f.key
      && table.generation===f.generation && table.measure===f.measure;
    if (!coldOverview || !fullScene || !matches(prepared.node,font) || Object.keys(state.presentation.edgeLabels).length
      || !matches(prepared.edge,FundsGraphLabelGeometry.layoutFont(graphLabelContext(),effectiveGraphLabelStyle('edge')))) prepared=null;
  }
  if (coldOverview && font) {
    view.layoutMetrics=prepared?.node || {...font,slots:new Map(),sizes:new Float64Array(nodes.length*2)};
  } else if (!font || metrics?.key!==font.key || metrics.generation!==font.generation
    || metrics.context!==font.context || metrics.measure!==font.measure) view.layoutMetrics=null;
  const additions=nodes.filter(n=>!Number.isFinite(n.x)||!Number.isFinite(n.y));
  // Added accounts may also return to a place they already had.
  const growth=(additions.length?additions.length<nodes.length:state.justAdded?.size)&&!restoringCanvas&&!view.exportDepth
    ?window.FundsGraphMotion?.capture(state.graph):null;
  if(additions.length&&additions.length<nodes.length&&FundsGraphLayout.placeIncremental) {
    const inverse=graphUnprojector(),obstacles=[];
    const externalOnly=additions.length>32||nodes.length>500||g.edges.length>800||oldEdges.length>800;
    // For the exterior lanes only the union of existing obstacles can
    // affect placement. Accumulate it without retaining each label/curve.
    const obstacle = bounds => {
      if (!externalOnly) { obstacles.push({bounds}); return; }
      if (!Number.isFinite(bounds.minX) || !Number.isFinite(bounds.minY)
        || !Number.isFinite(bounds.maxX) || !Number.isFinite(bounds.maxY)) return;
      if (!obstacles.length) { obstacles.push({bounds:{...bounds}}); return; }
      const box=obstacles[0].bounds;
      box.minX=Math.min(box.minX,bounds.minX); box.minY=Math.min(box.minY,bounds.minY);
      box.maxX=Math.max(box.maxX,bounds.maxX); box.maxY=Math.max(box.maxY,bounds.maxY);
    };
    // Hidden accounts keep their saved slots so restoring a filter cannot
    // reveal a new account on top of an old one.
    for(const n of full.nodes)if(!byId.has(n.account)&&hasPosition(n.account)){
      const p=pos[n.account],d=graphLayoutNode({id:n.account,data:n,fundsLabel:nodeLabel(n),size:nodePhotoUrl(n)?Math.max(40,nodeSize(n)):nodeSize(n)});
      obstacle({minX:p.x-d.width/2,maxX:p.x+d.width/2,minY:p.y+d.offsetY-d.height/2,maxY:p.y+d.offsetY+d.height/2});
    }
    for(const {x,y} of reservedPlaces(full))obstacle({minX:x-100,maxX:x+100,minY:y-30,maxY:y+110});
    for(const item of externalOnly?oldNodes:[...oldNodes,...oldEdges]) {
      // Actual displaced text and the complete curved/manual route are
      // obstacles too; a source-target chord misses a right-bowing branch.
      const label=graphLabelBounds(item,item.getModel().source?'edge':'node');
      if(label&&inverse){const a=inverse(label.minX,label.minY),b=inverse(label.maxX,label.maxY);
        obstacle({minX:Math.min(a.x,b.x),minY:Math.min(a.y,b.y),maxX:Math.max(a.x,b.x),maxY:Math.max(a.y,b.y)});}
    }
    for(const item of oldEdges){try{
      if(externalOnly){const bounds=graphItemBounds(item,inverse);if(bounds)obstacle(bounds);}
      else {const points=edgePts(item)?.pts,{source,target}=item.getModel();if(points)obstacles.push({points,source,target});}
    }catch(_){/* Incomplete host adapter. */}}
    const fresh=new Set(additions.map(n=>n.id)), contacts=[], neighbours=new Set();
    if (externalOnly) for (const edge of g.edges) {
      if (fresh.has(edge.source) || fresh.has(edge.target)) {
        contacts.push({source:edge.source,target:edge.target});
        neighbours.add(edge.source); neighbours.add(edge.target);
      }
    }
    // External lanes depend on the union of the fixed boxes and on
    // contacts with new accounts. Keep one fixed anchor even for an
    // isolated batch, so it cannot restart the initial layout.
    const placementNodes=[];
    let anchored=false;
    for (const n of nodes) {
      const fixed=!fresh.has(n.id), d=graphLayoutNode(n,fixed,!externalOnly,view.layoutMetrics);
      if (!externalOnly || !fixed || !anchored || neighbours.has(n.id)) {
        placementNodes.push(d);
        if (fixed) anchored=true;
      } else {
        obstacle({minX:d.x-d.width/2,maxX:d.x+d.width/2,
          minY:d.y+d.offsetY-d.height/2,maxY:d.y+d.offsetY+d.height/2});
      }
    }
    const placed=FundsGraphLayout.placeIncremental({width:W,height:H,direction:state.layoutDirection,straight:state.edgeType!=='quadratic',anchorId:view.selectedAccount||view.root,
      externalOnly,obstacles,
      nodes:placementNodes,
      edges:externalOnly ? contacts : g.edges.map(e=>{
        const label=graphTextSize(edgeLabel(e),effectiveGraphLabelStyle('edge',edgeKey(e)));
        return {source:e.source,target:e.target,labelWidth:label.width,labelHeight:label.height};})});
    for(const p of placed.nodes){const n=byId.get(p.id);if(n&&fresh.has(p.id)){
      n.x=p.x;n.y=p.y;pos[p.id]={x:p.x,y:p.y};}}
    view.recentNodeIds=fresh;
  }
  // On a cold automatic graph install the bounded layout directly. A
  // stored position, filter refresh or append retains its own geometry.
  // Measure and draw exactly the same string and style on first open.
  // Keep this scoped to the render; a later amount or display edit rebuilds it.
  let overview = null, captions = null;
  if (coldOverview) {
    captions=g.edges.map(edge=>({text:edgeLabel(edge),style:effectiveGraphLabelStyle('edge',edgeKey(edge))}));
    overview = FundsGraphLayout.openingOverview({
      kind:state.layout, direction:state.layoutDirection, width:W, height:H,
      nodes:nodes.map(node => graphLayoutNode(node, false, false,view.layoutMetrics)),
      edges:g.edges.map((edge,i) => {
        const slot=prepared?.edge.slots.get(captions[i].text);
        const box = slot===undefined ? graphTextSize(captions[i].text,captions[i].style,false)
          : {width:prepared.edge.sizes[slot],height:prepared.edge.sizes[slot+1]};
        return { source:edge.source, target:edge.target, labelWidth:box.width, labelHeight:box.height };
      }),
    });
    if (overview) {
      for (const { id, x, y } of overview.nodes) Object.assign(byId.get(id), {x, y});
      view.lastLayout = overview.layout;view.arranged={direction:state.layoutDirection,kind:state.layout,nodes:overview.nodes,layout:overview.layout,width:W,height:H};
      overview = true;
    }
  }
  for (const nd of nodes) {
    if (Number.isFinite(nd.x)&&Number.isFinite(nd.y)) continue;
    Object.assign(nd,FundsGraphLayout.seed(nd.id,W,H));
  }
  view.simpleGraph=FundsGraphLabelGeometry.isSimpleGraph(full);
  const simpleRoutes=graphHasSimpleGeometry(byId);
  view.routeSimple=simpleRoutes;
  const dense=g.edges.length>1000 && view.labelMode!=='all';
  view.labeledNodes = new Set(); view.labeledEdges = new Set();
  for (const node of nodes) {
    node.label = node.fundsLabel || undefined;
    if (node.label) view.labeledNodes.add(node.id);
  }
  view.mutedEdges=new Set(); view.edgeDensityMode=dense; view.focusedEdges=new Set();
  let graph = state.graph;
  const needFit = state.forceFit;
  const needsFirstLayout = nodes.length > 1 && !hasSavedPositions && (graph.getNodes().length === 0||state.forceRebuild);
  // Membership growth normally keeps the existing G6 item identities. Use
  // the replacement path when a scope or an identity removes anything.
  // Table membership additions have no recent-animation marker. The old
  // identities must still all be present before we can retain their G6 items.
  let changed;
  const reconcile = reconcileMembership && retained && retained.hits && !rebinding;
  const append = canPreserveLive && !rebinding && typeof graph.addItems === 'function'
    && (reconcile || ((state.justAdded?.size || (retained && trulyNew))
      && oldNodes.every(item => view.index.nodeIds.has(item.getModel().id))
      && oldEdges.every(item => view.index.edgeKeys.has(edgeKey(item.getModel())))));
  // G6 changeData clears every state and recreates edge groups. On a
  // display-only change with exactly the same IDs, update changed models
  // and rebuild the hit geometry, retaining the unaffected compact groups.
  const restyle = !append && retained && !rebinding && oldNodes.length===nodes.length
    && oldEdges.length===g.edges.length && oldNodes.some(item=>item.passive)
    && oldNodes.every(item=>view.index.nodeIds.has(item.getModel().id))
    && oldEdges.every(item=>view.index.edgeKeys.has(edgeKey(item.getModel())));
  // Consume edits one edge at a time. Reuse text only for the exact same
  // immutable money row and field selection. Routing, style and positions
  // still derive from this rendering, including manual overrides and undo.
  const fields = JSON.stringify([...state.edgeLabels].sort());
  const reuseText = append && retained && view.captionFields === fields;
  // Skip only default, stationary arcs with the identical frozen money
  // row. Selection, per-edge presentation, endpoint changes and manual
  // geometry must still go through the normal style/route comparison.
  const reuseArcs = reuseText && fullScene && dense && state.edgeType==='quadratic'
    && !view.amountWidths && view.baseArcs===graphTheme()
    && !Object.keys(state.presentation.edgeStyles).length && !Object.keys(state.presentation.edgeLabels).length;
  const ordinaryArc = reuseArcs && graphRelationStyle({source:'',target:''},true);
  const ordinaryText = reuseArcs && effectiveGraphLabelStyle('edge');
  function edgeModel(e, i) {
    const key = edgeKey(e), prior = reuseText && retained.edgeItems.get(key)?.getModel();
    const text = prior && prior.data === e && Object.isFrozen(e)
      ? prior.fundsLabel : captions?.[i].text ?? edgeLabel(e);
    const model = {
      source:e.source, target:e.target, data:e, ...graphEdgeRoute(e,byId,simpleRoutes),
      fundsLabel:text, label:text || undefined, style:graphRelationStyle(e,dense),
      labelCfg:{style:captions?.[i].style ?? effectiveGraphLabelStyle('edge',key)},
    };
    rememberGraphAutomaticRoute(model,byId,simpleRoutes);
    if (model.label) view.labeledEdges.add(key);
    if (dense) view.mutedEdges.add(key);
    return model;
  }
  function* editedEdges() {
    for (const e of g.edges) {
      if (reuseArcs && changed && Object.isFrozen(e)) {
        const key=edgeKey(e), prior=retained.edgeItems.get(key)?.getModel();
        if (prior?.data===e && prior.type==='quadratic' && prior.curvePolicy==='compact-arc'
          && retained.muted.has(key) && !changed.edge.has(key) && !state.edgeTypes[key]
          && e.kind!=='source_ledger' && matchesGraphStyle(prior.style,ordinaryArc)
          && matchesGraphStyle(prior.labelCfg?.style,ordinaryText)
          && !state.edgeBendPos[key]?.length && !Number.isFinite(state.edgeLabelPos[key])
          && prior.label===prior.fundsLabel && prior.label) {
          // appendGraphItems visits nodes first and marks every incident
          // edge when its endpoint, size or position has changed.
          view.labeledEdges.add(key);
          view.mutedEdges.add(key);
          continue;
        }
      }
      yield edgeModel(e);
    }
  }
  const edges = append || restyle ? editedEdges() : g.edges.map(edgeModel);
  if (coldOverview) { captions=null; byId.clear(); }
  if (!state.graphInited && !state.forceRebuild) {
    graph.data({ nodes, edges });
    if (prepared) window.FundsGraphScene.render(graph,prepared);
    else graph.render();
    state.graphInited = true;
    state.forceFit = false;
  } else if (state.forceRebuild) {
    // 照片/重点展示/画布切换等变更：销毁旧 Graph 重建——G6 的 clear() 会在 canvas
    // 上留残影（节点重影掉帧），彻底销毁实例是唯一可靠清理方式
    state.forceRebuild = false;
    initGraph();
    graph = state.graph;
    state.graph.data({ nodes, edges });
    if (prepared) window.FundsGraphScene.render(state.graph,prepared);
    else state.graph.render();
    state.graphInited = true;
    restoreEdgeLabelPositions();
    if (needFit && !overview) fitGraph(1.6);
  } else if (append || restyle) {
    graph.setAutoPaint(false);
    if (append && retained && retained.hits) {
      view.hitIndex = retained.hits;
      view.edgeLabelGeometry = retained.geometry;
      changed = {node:new Set([...retained.traceNodes || [],...view.traceDotNodes,...view.cardMarkNodes]),
        edge:new Set([...retained.dots.keys(), ...view.mirrorDotEdges.keys()]), removedNodes:[], removedEdges:[]};
    }
    const currentNodes=retained?.nodeItems?.size===oldNodes.length ? retained.nodeItems
      : new Map(oldNodes.map(item => [item.getModel().id,item]));
    const currentEdges=retained?.edgeItems?.size===oldEdges.length ? retained.edgeItems
      : new Map(oldEdges.map(item => [edgeKey(item.getModel()),item]));
    if (reconcile) {
      // Remove edges first so G6 does not implicitly retire an edge whose
      // label or decision dot is still registered in the hit index.
      for (const [key,item] of currentEdges) if (!view.index.edgeKeys.has(key)) {
        view.hitIndex.remove('edge:'+key); view.hitIndex.remove('dot:'+key);
        view.edgeLabelGeometry.delete(key);
        graph.removeItem(item,false);
        changed.removedEdges.push(key);
        currentEdges.delete(key);
      }
      for (const [id,item] of currentNodes) if (!view.index.nodeIds.has(id)) {
        for (const prefix of ['body:', 'node-text:', 'node-dot:', 'node-card:', 'annotation:']) view.hitIndex.remove(prefix+id);
        graph.removeItem(item,false);
        changed.removedNodes.push(id);
        currentNodes.delete(id);
      }
      view.recentNodeIds.clear();
    }
    appendGraphItems(graph,nodes,edges,currentNodes,currentEdges,changed);
  } else {
    // 关键：changeData 会异步重启布局模拟把节点拉回布局位，
    // 必须先停掉布局，再按 positions 恢复每个节点的位置
    graph.setAutoPaint(false);
    graph.changeData({ nodes, edges });
    try { graph.stopLayout(); } catch (err) { /* 忽略 */ }
    // changeData merges an account's former facts into the ones it is given: a line it no longer has would stay.
    const facts = new Map(g.nodes.map(n => [n.account, n]));
    graph.getNodes().forEach(n => {
      const id = n.getModel().id;
      const upd = {};
      // 1) 恢复拖拽保存的位置
      const p = state.positions[id];
      if (p) {
        const m = n.getModel();
        upd.labelCfg = {style:effectiveGraphLabelStyle('node',id)};
        if (Math.abs(m.x - p.x) > 0.5 || Math.abs(m.y - p.y) > 0.5) upd.x = p.x, upd.y = p.y;
      }
      // 2) 强制同步主账号的标签与样式——G6 的 changeData 不会更新已有节点的这两项
      const nm = facts.get(id);
      if (nm) {
        n.getModel().data = nm;
        const wantImg = nodePhotoUrl(nm);
        const wantLabel = nodeLabel(nm);
        const wantStyle = wantImg ? {} : nodeStyle(nm);   // 照片节点不能带圆点样式（防色块）
        const fs = nodeRenderSize(nm);
        const m = n.getModel();
        if (JSON.stringify(m.size) !== JSON.stringify(fs)) upd.size = fs;   // 重点展示尺寸同步
        if (m.fundsLabel !== wantLabel || JSON.stringify(m.style) !== JSON.stringify(wantStyle)) {
          upd.fundsLabel = wantLabel;
          if (m.label !== undefined) upd.label = wantLabel;
          upd.style = wantStyle;
        }
        // 3) 照片节点与圆点互切（上传/清除/开关后 type 与 img 需同步）
        const wantType = wantImg ? 'image' : nodeDisplayShape(id);
        if (m.type !== wantType) {
          upd.type = wantType;
          if (wantImg) upd.img = wantImg;
        } else if (wantImg && m.img !== wantImg) {
          upd.img = wantImg;
        }
      }
      if (Object.keys(upd).length) {
        try { graph.updateItem(n, upd); } catch (err) { /* 忽略 */ }
      }
    });
    restoreEdgeLabelPositions();
    // 恢复折线折点
    for (const edge of graph.getEdges()) {
      const pts = state.edgeBendPos[edgeKey(edge.getModel())];
      if (pts) {
        try { graph.updateItem(edge, { controlPoints: pts }); } catch (err) { /* 忽略 */ }
      }
    }
  }
  prepared=null;
  view.captionFields = fields;
  view.baseArcs = fullScene && dense && !view.amountWidths
    && !Object.keys(state.presentation.edgeStyles).length && !Object.keys(state.presentation.edgeLabels).length
    ? graphTheme() : null;
  if (savedCamera && !needFit) {
    const group = graph.get?.('group'), live = group?.getMatrix?.();
    if (!live || savedCamera.some((v,i) => v !== live[i])) group?.setMatrix?.(savedCamera);
  }
  syncNodeIdentityRings();
  if (!state.graphSelection) initGraphSelection(graph);
  state.graphSelection?.rebind(selectedIds);
  applyGraphLabels(false, {changed});
  if (overview) {
    savePositions();
    fitGraph(1.6, { labelsReady:true });
  }
  rebuildGraphViewport({ labelsReady: true, retained, changed });
  if (restoringCanvas && hasSavedPositions) improveOpeningLabelRoutes();
  if (selectedEdgeKey && !selectedIds.size) {
    const item = view.edgeItems.get(selectedEdgeKey);
    if (item && !item.destroyed) selectItem(item);
  }
  if (growth) {
    // New accounts come out of the account they were expanded from.
    const grow = new Map(), fresh = new Set(g.nodes.map(n => n.account).filter(id => !growth.has(id)));
    for (let pass = 0, found = true; found && pass < 8; pass++) {
      found = false;
      for (const e of g.edges) for (const [id, from] of [[e.source, e.target], [e.target, e.source]]) {
        if (fresh.has(id) && !grow.has(id) && (!fresh.has(from) || grow.has(from))) { grow.set(id, grow.get(from) ?? from); found = true; }
      }
    }
    window.FundsGraphMotion.play(graph, growth, { grow });
  }
  graph.setAutoPaint(true);
  graph.paint();
  graphMetric('paint');
  if (overview) {
    graphMetric('layout',{outcome:'committed',attempts:1});
  } else if (needsFirstLayout) void relayout(true);
  // Recent additions are feedback, never user selection or animation authority.
  if (state.justAdded && state.justAdded.size) {
    const added = state.justAdded;
    state.justAdded = null;
    const involved = new Set();
    for (const e of g.edges) if ((e.ids || []).some(x => added.has(x))) { involved.add(e.source); involved.add(e.target); }
    const recentRevision=view.revision;
    setTimeout(() => {
      if (!isCurrentCase(renderContext) || graph !== state.graph || view!==state.graphView || recentRevision!==view.revision) return;
      view.pendingRecent=involved;
      applyPendingGraphRecent(view,graph);
    }, 80);
  }
  if (detail) {
    const item = detail.node ? graph.findById(detail.id) : state.graphView.edgeItems.get(detail.key);
    if (item && (!detail.node || (state.graphSelection?.ids.size === 1 && state.graphSelection.ids.has(detail.id)))) {
      if (detail.node) void showNodeDrawer(detail.id, item);
      else void showEdgeDrawer(item.getModel(), item);
    }
  }
  state.forceFit = false;
  if (overview) return;
  const fitRevision = view.revision, fitIntent = state.graphCamera?.getIntent?.();
  setTimeout(() => {
    if (!isCurrentCase(renderContext) || graph !== state.graph || view !== state.graphView || fitRevision !== view.revision
      || fitIntent !== state.graphCamera?.getIntent?.() || layoutJob) return;
    if (changed) {
      savePositions(Array.from(changed.node,id=>view.nodeItems.get(id)).filter(Boolean),
        Array.from(changed.edge,key=>view.edgeItems.get(key)).filter(Boolean));
    } else savePositions();
    if (needFit) fitGraph();
  }, 0);
}

/* ---------------- 主体标注：锚定在节点上，随节点移动 ----------------
   只改变“看见什么”，不动追踪集合、金额或关系事实。
   起始位置二选一：图形正上方（above）或节点文字下方（below）；dx/dy 是相对锚点的微调。 */
const annotationShapes = new Map();
let cancelAnnotationDrag = null, annotationEditor = null;

function annotationList() {
  return Array.isArray(state.presentation?.annotations) ? state.presentation.annotations : [];
}
function annotationFor(id) { return annotationList().find(note => note.id === id) || null; }
function annotationAnchorY(item, note) {
  const graph=state.graph, model=item.getModel?.()||{}, zoom=Math.abs(graph?.getZoom?.()||1);
  const gap=10*(state.graphView.exportLabelScale||1), body=graphNodeBodyBounds(item);
  const label=graphLabelBounds(item,'node');
  if(body&&graph?.getPointByCanvas) {
    const y=note.anchor==='above'?body.minY-gap:Math.max(body.maxY,label?.maxY??body.maxY)+gap;
    return graph.getPointByCanvas((body.minX+body.maxX)/2,y).y-model.y;
  }
  const size=Array.isArray(model.size)?Math.max(...model.size):Number(model.size)||32;
  const labelHeight=graphTextSize(String(model.fundsLabel??model.label??nodeLabel(model.data||{})),effectiveGraphLabelStyle('node',model.id)).height;
  return note.anchor==='above'?-size/2-gap/zoom:size/2+labelHeight+(6+gap)/zoom;
}
function normalizeAnnotationText(value) {
  return FundsGraphPresentation.create({annotations:[{id:'text',text:String(value??'')}]}).annotations[0]?.text||'';
}
function annotationNoteStyle(note) {
  const size=note.size||13;
  return {fontSize:size,lineHeight:Math.round(size*1.4),fontFamily:note.fontFamily||'Arial',fontWeight:'normal',fontStyle:'normal'};
}
function renderNodeAnnotations(paint=true) {
  const graph=state.graph;if(!graph)return;
  for (const [id, shape] of annotationShapes) {
    state.graphView.hitIndex?.remove('annotation:' + id);
    if (!shape.destroyed) shape.remove?.();
  }
  annotationShapes.clear();
  const view=state.graphView, notes=annotationList();
  view.annotationZoom=graph.getZoom?.()||1;
  const inverse=notes.length && !view.exportDepth && view.clipIndex ? graphUnprojector() : null;
  for(const note of notes) {
    const item=graph.findById?.(note.id),container=item?.getContainer?.();if(!container?.addShape)continue;
    const style=annotationNoteStyle(note);
    const shape=container.addShape('text',{name:'funds-node-annotation',capture:false,attrs:{
      x:note.dx||0,y:annotationAnchorY(item,note)+(note.dy||0),text:note.text,...style,
      fill:note.color||'#e3a12b',textAlign:'center',textBaseline:note.anchor==='above'?'bottom':'top'}});
    annotationShapes.set(note.id, shape);
    FundsGraphLabelGeometry.useTextLineHit?.(shape, graphLabelContext());
    indexNodeHit(item, shape, 'annotation:', 4);
    if(inverse) view.clipIndex.include('node',note.id,graphRouteWorldBounds(shape.getCanvasBBox?.(),inverse));
  }
  if(paint)graph.paint?.();
}
function annotationAt(point) {
  if (!point || !annotationList().length) return null;
  const graph=state.graph,padding=6/Math.abs(graph?.getZoom?.()||1);
  // A note behind a foreground account must not intercept its pointer.
  if (annotationShapes.size && state.graphView.hitIndex && graph.get?.('nodeGroup')) {
    const picked = state.graphView.hitIndex.pick(point.x, point.y, () => null);
    if (picked?.get('name') !== 'funds-node-annotation') return null;
    const owner = picked.get('parent')?.get('item');
    return owner && !owner.destroyed ? annotationFor(owner.getModel().id) : null;
  }
  for(const note of [...annotationList()].reverse()) {
    const item=graph?.findById?.(note.id),model=item?.getModel?.()||{};
    if(!Number.isFinite(model.x)||!Number.isFinite(model.y)||item.getContainer?.()?.get?.('visible')===false)continue;
    const style=annotationNoteStyle(note),bounds=graphTextSize(note.text,style);
    const offsetY=annotationAnchorY(item,note)+(note.dy||0),height=bounds.height;
    const top=model.y+offsetY-(note.anchor==='above'?height:0),left=model.x+(note.dx||0)-bounds.width/2;
    if(point.x>=left-padding&&point.x<=left+bounds.width+padding&&point.y>=top-padding&&point.y<=top+height+padding)return note;
  }
  return null;
}
function annotationReady() {
  return !!state.caseId&&!!state.graph&&!state.graphLoading&&!layoutJob&&!state.graphView.exportDepth
    &&!cancelAnnotationDrag&&!state.graphSelection?.status?.().dragging
    &&!window.FundsCanvasEditor?.history?.status?.().busy&&!window.FundsMainAccountsActions?.blocked(caseContext());
}
function annotationEditorCurrent(binding=annotationEditor) {
  return !!binding&&isCurrentCase(binding.context)&&binding.graph===state.graph&&binding.view===state.graphView
    &&binding.revision===state.graphView.revision&&!!state.graph.findById?.(binding.id);
}
function openAnnotationEditor() {
  if(!annotationReady())return false;
  const ids=[...(state.graphSelection?.ids||[])];
  if(ids.length!==1){toast('请先选中一个账户再添加标注','err');return false;}
  const dialog=$('#annotationDialog'),input=$('#annotationText');if(!dialog||!input||!state.graph.findById?.(ids[0]))return false;
  annotationEditor={id:ids[0],context:caseContext(),graph:state.graph,view:state.graphView,revision:state.graphView.revision};
  const note=annotationFor(ids[0]);dialog.dataset.node=ids[0];input.value=note?.text||'';
  for(const radio of dialog.querySelectorAll('input[name="annotationAnchor"]'))radio.checked=radio.value===(note?.anchor==='above'?'above':'below');
  $('#annotationSize').value=String(note?.size||13);$('#annotationFont').value=note?.fontFamily||'Arial';$('#annotationColor').value=note?.color||'#e3a12b';
  $('#annotationDelete').disabled=!note;dialog.showModal();input.focus();return true;
}
function closeAnnotationEditor(){annotationEditor=null;$('#annotationDialog')?.close();}
async function changeAnnotation(notes,label,binding) {
  if(!annotationReady()||!annotationEditorCurrent(binding)||!window.FundsCanvasEditor?.command)return false;
  let applied=false;
  const accepted=await window.FundsCanvasEditor.command(label,()=>{
    if(!annotationEditorCurrent(binding))return;
    state.presentation=newGraphPresentation({...state.presentation,annotations:notes});
    renderNodeAnnotations(false);rebuildGraphViewport();scheduleGraphLabels();state.graph.paint?.();applied=true;
  });
  if(applied&&annotationEditor===binding)closeAnnotationEditor();
  return accepted===true&&applied;
}
function saveAnnotationEditor() {
  const binding=annotationEditor;if(!annotationEditorCurrent(binding))return Promise.resolve(false);
  const id=binding.id,existing=annotationFor(id),notes=annotationList().filter(note=>note.id!==id),text=normalizeAnnotationText($('#annotationText')?.value);
  if(text&&!existing&&notes.length>=200){toast('每张画布最多保存200个标注，请先删除一个标注','err');return Promise.resolve(false);}
  if(text)notes.push({id,text,anchor:[...$('#annotationDialog').querySelectorAll('input[name="annotationAnchor"]')].find(radio=>radio.checked)?.value,
    dx:existing?.dx||0,dy:existing?.dy||0,size:Number($('#annotationSize')?.value),fontFamily:$('#annotationFont')?.value,color:$('#annotationColor')?.value});
  return changeAnnotation(notes,'修改主体标注',binding);
}
function deleteAnnotation() {
  const binding=annotationEditor;if(!annotationEditorCurrent(binding))return Promise.resolve(false);
  return changeAnnotation(annotationList().filter(note=>note.id!==binding.id),'删除主体标注',binding);
}
/* Captured pointer preview owns the same command lock as node/edge geometry. */
function installAnnotationDrag(container,graph=state.graph) {
  if(!container)return ()=>{};
  let drag=null;
  const toModel=event=>{const rect=container.getBoundingClientRect();return graph.getPointByCanvas(event.clientX-rect.left,event.clientY-rect.top);};
  const current=()=>drag&&isCurrentCase(drag.context)&&graph===state.graph&&drag.view===state.graphView&&drag.revision===state.graphView.revision&&annotationFor(drag.note.id)===drag.note;
  const stop=event=>{event.preventDefault();event.stopImmediatePropagation?.();event.stopPropagation();};
  const finish=(commit=false,event)=>{
    if(!drag||event&&event.pointerId!==drag.pointerId)return;
    const active=drag,owned=current();drag=null;cancelAnnotationDrag=null;
    if(!commit){active.note.dx=active.dx;active.note.dy=active.dy;}
    if(owned){renderNodeAnnotations(false);graph.paint?.();}
    window.FundsCanvasEditor?.finishDisplayGesture?.(active.token,'移动主体标注',!!owned&&commit);
    try{container.releasePointerCapture?.(active.pointerId);}catch(_){/* capture already lost */}
    if(event)stop(event);
  };
  const down=event=>{
    if(event.button!==0||event.isPrimary===false||drag||graph!==state.graph||state.graphView.edgeGesture
      ||state.graphSelection?.hasPointer?.()||state.graphSelection?.panMode?.()||!annotationReady())return;
    const point=toModel(event),note=annotationAt(point);if(!note)return;
    const token=window.FundsCanvasEditor?.beginDisplayGesture?.();if(!token)return;
    drag={note,start:point,dx:note.dx||0,dy:note.dy||0,pointerId:event.pointerId,context:caseContext(),view:state.graphView,revision:state.graphView.revision,token};
    cancelAnnotationDrag=()=>finish(false);stop(event);container.focus?.({preventScroll:true});
    try{container.setPointerCapture(event.pointerId);}catch(_){finish(false);}
  };
  const move=event=>{
    if(!drag||event.pointerId!==drag.pointerId)return;
    if(!current())return finish(false,event);
    const point=toModel(event);
    drag.note.dx=Math.max(-400,Math.min(400,Math.round(drag.dx+point.x-drag.start.x)));
    drag.note.dy=Math.max(-400,Math.min(400,Math.round(drag.dy+point.y-drag.start.y)));
    stop(event);renderNodeAnnotations(false);graph.paint?.();
  };
  const up=event=>{if(!current())return finish(false,event);finish(true,event);};
  const cancel=event=>finish(false,event);
  const keydown=event=>{
    if (!drag || event.key!=='Escape') return;
    stop(event); finish(false);
  };
  const blur=()=>finish(false);
  window.addEventListener('blur',blur);
  const events={pointerdown:down,pointermove:move,pointerup:up,pointercancel:cancel,lostpointercapture:cancel,keydown};
  for(const [name,listener]of Object.entries(events))container.addEventListener(name,listener,true);
  return ()=>{
    finish(false); window.removeEventListener('blur',blur);
    for(const [name,listener]of Object.entries(events))container.removeEventListener(name,listener,true);
  };
}
function installAnnotationDialog() {
  const dialog=$('#annotationDialog');if(!dialog)return;
  $('#annotationCancel')?.addEventListener('click',closeAnnotationEditor);
  dialog.addEventListener('close',()=>{annotationEditor=null;});
  $('#annotationDelete')?.addEventListener('click',()=>{void deleteAnnotation();});
  $('#annotationForm')?.addEventListener('submit',event=>{event.preventDefault();void saveAnnotationEditor();});
}
function applyPendingGraphRecent(view,graph) {
  if(view.exportDepth || !view.pendingRecent)return;
  const involved=view.pendingRecent;view.pendingRecent=null;
  const next = new Set([...involved].map(id => graph.findById(id)).filter(Boolean));
  const autoPaint = graph.get?.('autoPaint') !== false;
  graph.setAutoPaint(false);
  try {
    for (const item of view.recentItems || []) {
      if (!item.destroyed && !next.has(item)) graph.setItemState(item, 'recent', false);
    }
    for (const item of next) {
      if (!item.hasState?.('recent')) graph.setItemState(item, 'recent', true);
    }
    view.recentItems = next;
  } finally { graph.setAutoPaint(autoPaint); if (autoPaint) graph.paint(); }
}

function fitGraph(cap = 1.6,{rebuild=false,labelsReady=false}={}) {
  window.FundsGraphMotion?.finish(state.graph);
  state.graphCamera?.resize();
  state.graphCamera?.cancelComposition?.();
  const graph=state.graph;
  const autoPaint=graph?.get?.('autoPaint')!==false;
  try {
    restoreGraphClipping();
    const nodes=graph.getNodes(), container=$('#graphContainer'),view=state.graphView;
    graph.setAutoPaint(false);
    // Frame canonical positions, independent of temporary viewport placement.
    view.fitZoom=graph.getZoom();view.clipResult=null;
    // Measure the admitted labels even when the previous pan put them outside
    // the viewport. Normal clipping resumes after the camera reaches its fit.
    view.fitting=true;
    if (!labelsReady) applyGraphLabels(false,{clipToViewport:false});
    else refreshCenterNames(NaN);
    const width=container.clientWidth||900,height=container.clientHeight||600;
    const items=[...nodes,...graph.getEdges()],maxZoom=Math.min(4,cap),obstacles=graphChromeObstacles();
    let measuredZoom=null,measuredBounds=null;
    const measure=()=>{
      const zoom=graph.getZoom?.()||1;
      if(zoom===measuredZoom)return measuredBounds;
      if (annotationList().length && view.annotationZoom !== zoom) renderNodeAnnotations(false);
      const inverse=graphUnprojector();let bounds=null;
      for(const item of items) {
        const box=graphItemBounds(item,inverse);if(!box)continue;
        if(!bounds)bounds={...box};
        else {bounds.minX=Math.min(bounds.minX,box.minX);bounds.minY=Math.min(bounds.minY,box.minY);
          bounds.maxX=Math.max(bounds.maxX,box.maxX);bounds.maxY=Math.max(bounds.maxY,box.maxY);}
      }
      measuredZoom=zoom;measuredBounds=bounds;return bounds;
    };
    const padding=Math.min(24,Math.max(0,(Math.min(width,height)-1)/2));
    const cameraFit=bounds=>bounds&&FundsGraphLayout.fitViewport({bounds,width,height,obstacles,maxZoom,minZoom:graph.get?.('minZoom') || .02,padding});
    let bounds,fit;
    // Initial automatic overviews have only world-space geometry. One
    // measured transform avoids repeatedly walking every G6 descendant.
    const group = graph.get?.('group');
    const direct = labelsReady && !annotationList().length && !view.exportDepth && nodes.length >= 8000
      && group?.setMatrix && graph.emit && graph.getZoom() === 1 && !state.graphSelection?.ids?.size
      && nodes.every(n => !n.getModel().img && !n.getModel().style?.shadowBlur);
    if (direct) {
      bounds=measure();fit=cameraFit(bounds);
    } else if(graph.getCanvasByPoint&&graph.translate&&graph.zoomTo) {
      // Screen-space shadows change their world footprint at each zoom. Start
      // from the same scale and settle the measured envelope in this command,
      // so repeated Fit cannot creep according to the previous camera.
      graph.zoomTo(maxZoom);
      for(let pass=0;pass<8;pass++) {
        bounds=measure();fit=cameraFit(bounds);if(!fit)break;
        if(Math.abs(graph.getZoom()-fit.zoom)<1e-7)break;
        graph.zoomTo(fit.zoom);
      }
      bounds=measure();fit=cameraFit(bounds);
    }
    if (direct && fit) {
      const z=fit.zoom;
      const matrix=[z,0,0,0,z,0,fit.center.x-fit.worldCenter.x*z,fit.center.y-fit.worldCenter.y*z,1];
      group.setMatrix(matrix);
      graph.emit('viewportchange',{action:'zoom',matrix});
    } else if(fit) {
      const p=graph.getCanvasByPoint((bounds.minX+bounds.maxX)/2,(bounds.minY+bounds.maxY)/2);
      graph.translate(fit.center.x-p.x,fit.center.y-p.y);
    } else {
      graph.fitView([24,24,24,24]);
      if(graph.getZoom()>cap)graph.zoomTo(cap,{x:width/2,y:height/2});
    }
    state.graphCamera?.rebase();
    state.graphView.fitZoom = graph.getZoom();
    state.graphView.cameraFit=fit?{fits:fit.fits,zoom:graph.getZoom(),width,height,edge:graphCanvasEdge(),matrix:Array.from(graph.get?.('group')?.getMatrix?.()||[])}:null;
    view.fitting=false;view.centerZoom=null;
    if(rebuild)rebuildGraphViewport();
    applyGraphViewport();
  } catch (err) { /* A disposed or incomplete host adapter cannot change data. */ }
  finally { state.graphView.fitting=false; if(graph&&!graph.destroyed){graph.setAutoPaint?.(autoPaint);if(autoPaint)graph.paint?.();} }
}

async function locateGraphAdditions() {
  const graph = state.graph, items = [...state.graphView.recentNodeIds || []]
    .filter(id => !state.graphView.index || state.graphView.index.nodeIds.has(id)).map(id => graph?.findById(id)).filter(Boolean);
  if (!items.length) return false;
  const result = await focusGraphItems(items, { readingEnvelope: true, preferredZoom: Math.max(.85, graph.getZoom?.() || 1) });
  return result.ok;
}

// After a trace every account it added to the picture is in view. `before` holds
// the accounts drawn until then. A view that already shows the new ones stays as
// it is; otherwise the whole graph is framed while it is readable.
async function revealGraphAdditions(before) {
  const graph = state.graph, container = $('#graphContainer');
  const items = graph?.getNodes().filter(item => !before.has(item.getModel().id)) || [];
  if (!items.length || !container) return false;
  const width = container.clientWidth, height = container.clientHeight, chrome = graphFocusObstacles();
  // Where they end up, read from the model: their shapes may still be on the way.
  const matrix = graph.get('group')?.getMatrix?.() || [1, 0, 0, 0, 1, 0, 0, 0, 1];
  const boxes = items.map(item => {
    const n = graphLayoutNode(item.getModel(), true);
    return { minX: (n.x - n.width / 2) * matrix[0] + matrix[6], maxX: (n.x + n.width / 2) * matrix[0] + matrix[6],
      minY: (n.y + n.offsetY - n.height / 2) * matrix[4] + matrix[7], maxY: (n.y + n.offsetY + n.height / 2) * matrix[4] + matrix[7] };
  });
  if (boxes.every(box => box.minX >= 0 && box.minY >= 0 && box.maxX <= width && box.maxY <= height
    && !chrome.some(({ bounds }) => box.minX < bounds.maxX && box.maxX > bounds.minX && box.minY < bounds.maxY && box.maxY > bounds.minY))) return false;
  window.FundsGraphMotion?.finish(graph);
  const zoom = graph.getZoom?.() || 1;
  const result = await focusGraphItems(items, { surround: graph.getNodes(), surroundZoom: Math.min(.5, zoom),
    maxZoom: Math.max(.85, zoom), preferredZoom: zoom, readingEnvelope: true, allowHistoryBusy: true });
  return result.ok;
}

/* Layout preparation never mutates the live G6 graph. Only the synchronous
 * commit owns geometry/history; a computing job does not own the camera. */
let layoutSequence = 0, layoutJob = null, layoutMeasurementRevision = 0;
document.fonts?.addEventListener?.('loadingdone',invalidateGraphLayoutMeasurements);
document.fonts?.addEventListener?.('loadingerror',invalidateGraphLayoutMeasurements);
function graphCameraInteractionAllowed() {
  return !!state.graph&&!state.graphLoading&&!state.graphView.exportDepth
    && !state.graphSelection?.hasPointer?.() && !state.graphView.edgeGesture && !cancelAnnotationDrag && !state.graphSelection?.status?.().preview
    && (!layoutJob||layoutJob.phase==='computing')
    && (!window.FundsCanvasEditor?.history.status().busy||layoutJob?.phase==='computing');
}
function invalidateGraphLayoutMeasurements() {
  layoutMeasurementRevision++;
  FundsGraphLabelGeometry.clearTextMeasurements?.();
  layoutJob?.invalidate?.();
}
function releaseIdleGraphLayoutWorker(view=state.graphView) {
  const worker=view?.idleLayoutWorker;if(!worker)return;
  view.idleLayoutWorker=null;worker.onmessage=null;worker.onerror=null;worker.onmessageerror=null;worker.terminate();
}
function graphBackgroundRoutingWorthwhile(input,candidateKind=input.kind) {
  // Learn from this view's actual synchronous planner, not node count alone.
  // Incomplete real baselines never reached planning: do not pre-plan them
  // on every repeat. A changed scene still crosses the fresh real gate.
  // Force moves its baseline on each run: pre-planning that next curve scene
  // repeatedly wastes work when the fresh real quality gate is incomplete.
  return candidateKind!=='force'&&(input.nodes.length>48||input.edges.length>128)
    && (state.graphView.routeWork?.[input.kind]?.planningMs||0)>=50;
}
// This is a proposal scene, not a substitute for real G6 paths/glyphs. Keep the
// old complete graph untouched while the Worker plans at candidate coordinates.
function graphLayoutRouteInput(input,candidate,fit) {
  if(state.lastGraph.edges.length>1500||state.lastGraph.nodes.length>3000)return null;
  const points=new Map(candidate.result.nodes.map(n=>[n.id,n])),dimensions=new Map(input.nodes.map(n=>[n.id,n]));
  const measured=new Map(graphRouteScene(undefined,{planner:false,quality:false}).nodes.map(n=>[n.id,n]));
  const nodes=[];
  for(const data of state.lastGraph.nodes) {
    const p=points.get(data.account)||state.positions[data.account];if(!Number.isFinite(p?.x)||!Number.isFinite(p?.y))continue;
    const d=dimensions.get(data.account)||graphLayoutNode({id:data.account,size:nodeSize(data),fundsLabel:nodeLabel(data)});
    const height=Math.max(0,d.height-d.size-(d.gapWorld??6));
    const old=measured.get(data.account),dx=old?p.x-old.x:0,dy=old?p.y-old.y:0;
    const shift=(box,extra=0)=>({minX:box.minX+dx,maxX:box.maxX+dx,minY:box.minY+dy+extra,maxY:box.maxY+dy+extra});
    nodes.push({id:data.account,x:p.x,y:p.y,
      body:old?.body?shift(old.body):{minX:p.x-d.size/2,maxX:p.x+d.size/2,minY:p.y-d.size/2,maxY:p.y+d.size/2},
      label:old?.label?shift(old.label):{minX:p.x-d.width/2,maxX:p.x+d.width/2,minY:p.y+d.size/2+6,maxY:p.y+d.size/2+6+height}});
  }
  const byId=new Map(nodes.map(n=>[n.id,n])),simple=graphHasSimpleGeometry(byId);
  const edges=[];
  for(const data of state.lastGraph.edges) {
    if(!byId.has(data.source)||!byId.has(data.target))continue;
    const id=edgeKey(data),live=state.graphView.edgeItems.get(id),manual=Object.prototype.hasOwnProperty.call(state.edgeTypes,id)||!!state.edgeBendPos[id]?.length;
    const style=effectiveGraphLabelStyle('edge',id),size=graphTextSize(edgeLabel(data),style);
    // An automatic old route is not the baseline of a fresh layout. Manual
    // bends remain world-space user geometry; do not rebase or simplify them.
    const edge={id,source:data.source,target:data.target,type:graphEdgeType(data),
      controlPoints:manual?(state.edgeBendPos[id]||[]):[],manual:manual||!live,
      labelWidth:size.width,labelHeight:size.height,labelRatio:state.edgeLabelPos[id]};
    if(!manual&&edge.type==='quadratic') {
      const control=FundsGraphLabelGeometry.compactControlPoint(byId.get(data.source),byId.get(data.target));
      if(control)edge.controlPoints=[control];
    }
    const shape=live?.getKeyShape?.(),path=shape?.attr?.('path');
    const unchanged=[data.source,data.target].every(id=>{const a=byId.get(id),b=measured.get(id);return b&&a.x===b.x&&a.y===b.y;});
    // Unchanged manual geometry remains exact, including loops. Automatic
    // routes use the fresh compact recipe even if an old cache is absent.
    if(live&&unchanged&&manual) {
      const sampled=Array.isArray(path)?FundsGraphRouteQuality.sample(path,{steps:24}):null;
      if(sampled?.valid&&!sampled.truncated)edge.sampledPoints=sampled.points;
      const labelPath=Number.isFinite(edge.labelRatio)?edgePts(live):null;
      edge.labelAnchor=labelPath?ptAtRatio(labelPath,edge.labelRatio):shape?.getPoint?.(.5);
    }
    edges.push(edge);
  }
  const boxes=nodes.flatMap(n=>[n.body,n.label]);
  for(const edge of edges) {
    const route=FundsGraphRouting.sampleRoute(edge,byId);
    if(route?.label)boxes.push(route.label);
    if(route?.points)for(const p of route.points)boxes.push({minX:p.x,maxX:p.x,minY:p.y,maxY:p.y});
  }
  const routingBounds=boxes.length?{minX:Math.min(...boxes.map(b=>b.minX)),minY:Math.min(...boxes.map(b=>b.minY)),
    maxX:Math.max(...boxes.map(b=>b.maxX)),maxY:Math.max(...boxes.map(b=>b.maxY))}:null;
  return {nodes,edges,simple,maxChecks:120000,maxEdges:320,routingBounds,conservative:true};
}
function validGraphRouteProposal(proposal,input) {
  if(!proposal||!Array.isArray(proposal.routes)||proposal.routes.length>320||!proposal.stats||typeof proposal.stats!=='object')return false;
  const edges=new Map(input.edges.map(e=>[e.id,e])),seen=new Set();
  return proposal.routes.every(route=>{
    const edge=edges.get(route?.id);
    if(!edge||edge.manual||seen.has(route.id)||route.source!==edge.source||route.target!==edge.target||route.type!=='quadratic'
      ||!Array.isArray(route.controlPoints)||route.controlPoints.length!==1
      ||!route.controlPoints.every(p=>Number.isFinite(p?.x)&&Number.isFinite(p?.y)&&Math.abs(p.x)<=1e12&&Math.abs(p.y)<=1e12))return false;
    seen.add(route.id);return true;
  });
}
function layoutStatus(message = '') {
  const node = $('#graphLayoutStatus');
  if (node) { node.textContent = message; node.hidden = !message; }
  exportWorkspace?.refresh();
}
function cancelGraphLayout({notify=true}={}) {
  cancelGraphImageExport?.();
  layoutSequence += 1;
  if (layoutJob) {
    const job=layoutJob;job.cancelled=true;layoutJob=null;
    clearTimeout(job.timer);clearTimeout(job.deadlineTimer);clearTimeout(job.restartTimer);job.worker?.terminate();job.pendingResolve?.(null);
  }
  layoutStatus();
  if(notify)graphMetric('layout-phase',{layoutPhase:'idle'});
}
// Fitting may shift or a resized window may repack an untouched arrangement
// by a hair. Compare shapes, not absolute coordinates.
function graphAlreadyArranged(graph,result,tolerance=null) {
  const live=new Map(graph.getNodes().map(item=>{const m=item.getModel();return[m.id,m];})),n=result.nodes.length;
  // A plain grid, or a canvas where every account is pinned, reads the same both ways.
  if(!n||live.size!==n||result.layout?.method==='neighborhood-grid'||state.presentation.pinnedAccounts?.length>=n)return false;
  let dx=0,dy=0,minX=Infinity,maxX=-Infinity,minY=Infinity,maxY=-Infinity;
  for(const p of result.nodes){const m=live.get(p.id);if(!m||!Number.isFinite(m.x)||!Number.isFinite(m.y))return false;dx+=(m.x-p.x)/n;dy+=(m.y-p.y)/n;
    minX=Math.min(minX,p.x);maxX=Math.max(maxX,p.x);minY=Math.min(minY,p.y);maxY=Math.max(maxY,p.y);}
  // A shift nobody could see at the fitted scale is not a manual change.
  const slack=tolerance??Math.min(24,Math.max(4,Math.max(maxX-minX,maxY-minY)*.005));
  return result.nodes.every(p=>{const m=live.get(p.id);return Math.abs(m.x-p.x-dx)<=slack&&Math.abs(m.y-p.y-dy)<=slack;});
}
// A panel beside the canvas moves its right edge. A canvas still showing the
// whole picture keeps showing it, and an arrangement nobody has touched is
// spaced again for the new width. A camera the user moved is left alone, and
// so is the canvas when only the query column on its left is dragged.
function graphCanvasEdge() {
  const c=$('#graphContainer'), right=c?.getBoundingClientRect?.().right;
  return Number.isFinite(right)&&right>0?right:c?.clientWidth||0;
}
function sameGraphMatrix(a, b) {
  return !!a?.length&&!!b&&a.every((value,at)=>Math.abs(value-b[at])<=1e-3);
}
function graphEdgeMoved(view) {
  const width=$('#graphContainer')?.clientWidth, fit=view.cameraFit;
  return !!width&&!!fit&&Math.abs(width-fit.width)>=2&&Math.abs(graphCanvasEdge()-fit.edge)>=2;
}
function scheduleGraphSettle(graph, view, attempt = 0) {
  const context=caseContext();
  clearTimeout(view.settleTimer);
  if(!graphEdgeMoved(view)||attempt>40)return;
  view.settleTimer=setTimeout(()=>{
    if(state.graph!==graph||state.graphView!==view||!isCurrentCase(context)||document.hidden)return;
    // A drag, a command or an export finishes first, with the picture it began with.
    if(settleGraphWidth(graph,view)==='busy')scheduleGraphSettle(graph,view,attempt+1);
  },attempt?Math.min(2000,160*1.3**attempt):160);
}
function settleGraphWidth(graph, view) {
  if(graph.destroyed||!graphEdgeMoved(view)||!sameGraphMatrix(view.cameraFit.matrix,graph.get?.('group')?.getMatrix?.()))return 'kept';
  const history=window.FundsCanvasEditor?.history?.status?.();
  if(layoutJob||history?.busy||exportWorkspace?.status?.().pending||!graphCameraInteractionAllowed())return 'busy';
  // Undo steps and bends hold exact coordinates: accounts stay with them.
  if(!history?.count&&graph.getNodes().length<=400&&FundsGraphLayout.directed(state.layout)
    &&view.arranged?.kind===state.layout&&view.arranged.direction===state.layoutDirection
    &&!Object.values(state.edgeBendPos).some(points=>points?.length)
    &&graphAlreadyArranged(graph,view.arranged,1e-6)) {void relayout(true,false,state.layout,null,false,true);return 'respaced';}
  const journey=window.FundsGraphMotion?.capture(graph);
  fitGraph();
  if(journey)window.FundsGraphMotion.play(graph,journey);
  return 'fitted';
}
async function relayout(fit = true, reserveLabels = false, previousLayout = state.layout, inheritedCamera = null, turn = false, quiet = false) {
  if (!state.graph) return;
  window.FundsGraphMotion?.finish(state.graph);
  let mayTurn = turn;
  state.graphCamera?.resize();
  state.graphCamera?.cancelComposition?.();
  cancelGraphLayout({notify:false});
  const graph = state.graph, view = state.graphView, revision = view.revision, context = caseContext(), requestId = layoutSequence;
  const idleWorker=view.idleLayoutWorker;view.idleLayoutWorker=null;
  const job = { requestId, phase:'computing', cancelled: false, worker: idleWorker||null, timer: null, deadlineTimer: null, attempts: [], best: null }; layoutJob = job;
  const owns=()=>!job.cancelled&&layoutJob===job&&isCurrentCase(context)&&state.graph===graph&&state.graphView===view&&view.revision===revision;
  const container = $('#graphContainer');
  const measurementRevision=layoutMeasurementRevision;
  job.invalidate=()=>{
    if(!owns()||job.phase!=='computing')return;
    job.invalidated=true;clearTimeout(job.timer);job.worker?.terminate();job.worker=null;job.pendingResolve?.(null);
    clearTimeout(job.restartTimer);
    // Keep this job/history busy until the latest size/font state is stable.
    // A retired request may release resources, never roll back newer geometry.
    job.restartTimer=setTimeout(()=>{if(owns())void relayout(fit,reserveLabels,previousLayout,cameraBaseline,turn,quiet);},60);
  };
  const current = () => {
    if(!owns()){if(layoutJob===job)cancelGraphLayout();return false;}
    if(job.invalidated)return false;
    if(job.input&&(measurementRevision!==layoutMeasurementRevision||job.fontStatus!==document.fonts?.status||job.input.width!==(container.clientWidth||900)
      ||job.input.height!==(container.clientHeight||600)||job.chromeKey!==JSON.stringify(graphChromeObstacles()))) {
      job.invalidate();return false;
    }
    return true;
  };
  const camera = () => { const matrix=graph.get?.('group')?.getMatrix?.(); return matrix?Array.from(matrix):null; };
  const cameraBaseline=inheritedCamera||{matrix:JSON.stringify(camera()),zoom:graph.getZoom?.(),intent:state.graphCamera?.getIntent?.()};
  const openCamera=cameraBaseline.matrix,openZoom=cameraBaseline.zoom;
  const zoom=Math.abs(graph.getZoom?.()||1);
  let input;
  try { input = { width: container.clientWidth || 900, height: container.clientHeight || 600, kind: state.layout, direction: state.layoutDirection, straight: state.edgeType !== 'quadratic', chromeObstacles:graphChromeObstacles(),
    nodes: graph.getNodes().map(node => {
      const m=node.getModel(),bounds=graphLabelBounds(node,'node',false),shape=node.getKeyShape?.(),body=shape?.getBBox?.();
      const modelSize=Array.isArray(m.size)?Math.max(...m.size):m.size||32;
      // G6 canvas bounds include a fixed screen-pixel shadow. Dividing those
      // bounds by the current zoom makes repeated low-zoom layouts inflate.
      // Local bounds retain real photo/body dimensions; effects are reserved
      // at the canonical 1x scale, then measured again on the final canvas.
      const shadow=Math.max(0,Number(shape?.attr?.('shadowBlur'))||0)*2;
      const bodyWidth=body&&Number.isFinite(body.maxX-body.minX)?body.maxX-body.minX+shadow:modelSize;
      const bodyHeight=body&&Number.isFinite(body.maxY-body.minY)?body.maxY-body.minY+shadow:modelSize;
      // Engine geometry uses a canonical world-space footprint, independent
      // of the user's current camera, including the six-world-unit label gap.
      const size=Math.max(modelSize,bodyWidth,bodyHeight),gapWorld=6;
      return {id:m.id,x:m.x,y:m.y,fixed:state.presentation.pinnedAccounts?.includes(m.id)===true,isMain:m.data?.is_main===1,
        size:reserveLabels?Math.max(size,graphLabelLayoutSize(node)):size,
        width:bounds?Math.max(size,(bounds.maxX-bounds.minX)/zoom):size,
        height:bounds?size+gapWorld+(bounds.maxY-bounds.minY)/zoom:size,
        offsetX:0,offsetY:bounds?(gapWorld+(bounds.maxY-bounds.minY)/zoom)/2:0,
        fontSize:effectiveGraphLabelStyle('node',m.id).fontSize,labelGap:0,gapWorld:bounds?gapWorld:0};
    }),
    edges: graph.getEdges().map(edge => {
      const m=edge.getModel(),bounds=graphLabelBounds(edge,'edge',false);
      return {source:m.source,target:m.target,labelWidth:bounds?(bounds.maxX-bounds.minX)/zoom:0,labelHeight:bounds?(bounds.maxY-bounds.minY)/zoom:0,
        fontSize:effectiveGraphLabelStyle('edge',edgeKey(m)).fontSize};
    }) }; }
  catch(_){finish('画布测量未完成，已保留原图。可重新布局后重试。',true);return;}

  const sameCanvas=Math.abs(view.arranged?.width-input.width)<2&&Math.abs(view.arranged?.height-input.height)<2&&(view.arranged.straight??input.straight)===input.straight;
  if(mayTurn&&sameCanvas&&view.arranged.kind===input.kind&&view.arranged.direction===input.direction&&graphAlreadyArranged(graph,view.arranged)) {
    // Nothing moved since this view was arranged: read it the other way. In a
    // canvas of another size the same direction is spaced for it first.
    mayTurn=false;input.direction=input.direction==='TB'?'LR':'TB';
  }
  job.input=input;job.chromeKey=JSON.stringify(input.chromeObstacles);job.fontStatus=document.fonts?.status;

  if (input.nodes.length < 2) { if (fit) fitGraph();finish();return; }
  if(!quiet)layoutStatus(`正在后台布局 ${fmtCount(input.nodes.length)} 个账户，可继续平移、缩放…`);
  graphMetric('layout-phase',{layoutPhase:'computing'});
  // Each engine crosses the same admission boundary. Fit and incremental
  // placement never enter this pipeline, and candidates cannot write facts.
  let kinds;
  try{kinds=FundsGraphLayoutQuality.candidates(input);}
  catch(_){finish('布局准备未完成，已保留原图。可重新布局后重试。',true);return;}
  function finish(message='',failed=false) {
    clearTimeout(job.timer);clearTimeout(job.deadlineTimer);clearTimeout(job.restartTimer);
    const worker=job.worker;
    if(worker&&!failed&&layoutJob===job&&!job.pendingResolve){
      releaseIdleGraphLayoutWorker(view);worker.onmessage=null;
      const retire=()=>{if(view.idleLayoutWorker===worker)releaseIdleGraphLayoutWorker(view);};
      worker.onerror=retire;worker.onmessageerror=retire;view.idleLayoutWorker=worker;
    }else worker?.terminate();
    job.worker=null;job.pendingResolve?.(null);
    if(layoutJob!==job)return;
    layoutJob=null;
    if(failed){state.layout=previousLayout;window.FundsCanvasEditor?.syncControls?.();}
    // Nobody asked for this run: without a result the canvas is only fitted.
    layoutStatus(quiet&&failed?'':message);if(quiet&&failed&&sameGraphMatrix(view.cameraFit?.matrix,graph.get?.('group')?.getMatrix?.()))fitGraph();
    graphMetric('layout',{outcome:failed?'retained':'committed',attempts:job.attempts.length});
    if (pendingGraphContext?.ready && isCurrentCase(context)) void applyPendingFocusEdge();
  }
  function fail() {
    if(!current())return;
    if(job.best&&!job.applying)return apply(job.best);
    finish('本次布局未完成，已保留原图。可继续操作或重新布局。',true);
  }
  function writePositions(positions) {
    if(graph.getNodes().every(item=>{const m=item.getModel(),p=positions.get(m.id);return m.x===p.x&&m.y===p.y;}))return;
    if(typeof graph.refreshPositions==='function') {
      for(const item of graph.getNodes()){const m=item.getModel(),p=positions.get(m.id);m.x=p.x;m.y=p.y;}
      // G6 updates every connected path in refreshPositions. Install the
      // new controls first so the layout never builds an obsolete arc.
      for (const edge of graph.getEdges()) {
        const model = edge.getModel();
        if (model.curvePolicy !== 'compact-arc') continue;
        const route = graphEdgeRoute(model, positions);
        if (route.type === model.type) Object.assign(model, route);
      }
      graph.refreshPositions();
    } else for(const item of graph.getNodes()){const p=positions.get(item.getModel().id);graph.updateItem(item,{x:p.x,y:p.y});}
  }
  function apply(candidate) {
    if(!current())return;
    if(mayTurn&&graphAlreadyArranged(graph,candidate.result)) {
      // The command found its own arrangement in place: read the other way.
      // Saved state follows only when the new reading is really drawn.
      mayTurn=false;input.direction=input.direction==='TB'?'LR':'TB';job.best=null;
      void calculate(kinds[0]);return;
    }
    job.applying=true;job.phase='committing';graphMetric('layout-phase',{layoutPhase:'committing'});
    const valid=FundsGraphLayoutQuality.validate(input,candidate.result);
    if(!valid.valid)return finish('布局结果无效，已保留原图。可重新布局后重试。',true);
    const positions=new Map(candidate.result.nodes.map(node=>[node.id,node]));
    const clone=value=>JSON.parse(JSON.stringify(value));
    const before={nodes:new Map(graph.getNodes().map(item=>{const m=item.getModel();return[m.id,{x:m.x,y:m.y}];})),
      positions:clone(state.positions),ratios:clone(state.edgeLabelPos),labels:clone(state.edgeSnapshotLabels),
      camera:camera(),lastLayout:view.lastLayout,quality:view.layoutQuality,fitZoom:view.fitZoom,
      autoRoutes:clone(view.autoRoutes||{}),routeQuality:view.routeQuality,cameraFit:view.cameraFit,
      direction:state.layoutDirection,arranged:view.arranged};
    const autoPaint=graph.get?.('autoPaint')!==false,journey=window.FundsGraphMotion?.capture(graph);
    const ownsCamera=fit&&graph.getZoom?.()===openZoom&&JSON.stringify(camera())===openCamera&&cameraBaseline.intent===state.graphCamera?.getIntent?.();
    try {
      graph.setAutoPaint(false);captureEdgeLabelRatios();view.autoRoutes={...view.autoRoutes};
      for(const item of graph.getEdges())delete view.autoRoutes[edgeKey(item.getModel())];
      writePositions(positions);
      refreshGraphRoutesAndLabels(undefined,{labels:false});restoreEdgeLabelPositions();
      // A newer user pan/zoom owns the camera even if its initial layout is
      // still computing. An explicit later Fit remains available.
      if(ownsCamera)fitGraph(1.6,{rebuild:true});
      else {rebuildGraphViewport();applyGraphLabels();}
      improveGraphRoutes({fit:ownsCamera,proposal:candidate.proposal});
      savePositions();
      view.lastLayout=candidate.result.layout||candidate.kind;
      let minimumFontPixels=Infinity,visibleLabels=0;
      for(const item of [...graph.getNodes(),...graph.getEdges()])for(const shape of labelShapes(item)) {
        if(shape.get('name')!=='text-shape'||shape.isVisible?.()===false)continue;
        const fontSize=shape.attr('fontSize');
        if(Number.isFinite(fontSize)){visibleLabels++;minimumFontPixels=Math.min(minimumFontPixels,fontSize*Math.abs(graph.getZoom?.()||1));}
      }
      const rendered={zoom:graph.getZoom?.()||1,visibleLabels,minimumFontPixels:Number.isFinite(minimumFontPixels)?minimumFontPixels:null,
        fits:ownsCamera?view.cameraFit?.fits??null:null};
      view.layoutQuality={requested:input.kind,effective:candidate.kind,assessment:candidate.quality,rendered,
        attempts:job.attempts.map(attempt=>({...attempt})),routing:job.routing?{...job.routing}:null,geometry:'measured-footprint-estimate'};
      state.layoutDirection=input.direction;view.arranged={direction:input.direction,kind:input.kind,nodes:candidate.result.nodes,layout:candidate.result.layout,width:input.width,height:input.height,straight:input.straight};
      // The arrangement is complete without its journey.
      try{if(journey)window.FundsGraphMotion.play(graph,journey);}catch(_){window.FundsGraphMotion.finish(graph);}
      finish();
    } catch(error) {
      // Rendering is a transaction too. Never save half of a candidate.
      state.positions=before.positions;state.edgeLabelPos=before.ratios;state.edgeSnapshotLabels=before.labels;
      state.layoutDirection=before.direction;view.arranged=before.arranged;
      view.lastLayout=before.lastLayout;view.layoutQuality=before.quality;view.fitZoom=before.fitZoom;
      view.autoRoutes=before.autoRoutes;view.routeQuality=before.routeQuality;view.cameraFit=before.cameraFit;
      const restoreCamera=()=>{const group=graph.get?.('group');if(typeof group?.getMatrix==='function')group.setMatrix?.(before.camera||[1,0,0,0,1,0,0,0,1]);};
      try{restoreCamera();}catch(_){/* A disposed host has no camera to restore. */}
      try {writePositions(before.nodes);refreshGraphRoutesAndLabels();restoreEdgeLabelPositions();rebuildGraphViewport();applyGraphLabels();}
      catch(_){/* Model coordinates are restored even if a disposed host cannot redraw. */}
      finally {
        for(const item of graph.getNodes()){const m=item.getModel(),p=before.nodes.get(m.id);if(p){m.x=p.x;m.y=p.y;}}
        state.positions=before.positions;state.edgeLabelPos=before.ratios;state.edgeSnapshotLabels=before.labels;
        try{restoreCamera();}catch(_){/* Keep model recovery independent of host availability. */}
      }
      finish('布局显示未完成，已恢复原图。可重新布局后重试。',true);
    } finally {try{graph.setAutoPaint(autoPaint);if(autoPaint)graph.paint();}catch(_){/* Disposed rendering surfaces do not retain a busy job. */}}
  }
  const validQuality=quality=>quality?.valid===true&&Number.isSafeInteger(quality.overlaps?.count)&&quality.overlaps.count>=0
    && ['exact','sampled'].includes(quality.overlaps.coverage)&&Number.isFinite(quality.fit?.zoom)&&quality.fit.zoom>0
    && Number.isFinite(quality.fit.minimumFontPixels)&&Number.isFinite(quality.fit.targetFontPixels)&&quality.fit.targetFontPixels>0
    && typeof quality.fit.readable==='boolean'&&Number.isFinite(quality.compactness)&&quality.profile?.nodeCount===input.nodes.length;
  let taskSequence=0;
  async function runTask(task,taskInput,valid,attempt) {
    if(!current())return null;
    const taskId=++taskSequence;
    if(typeof Worker!=='undefined') {
      try {
        // One task at a time. A completed view keeps one warm pure-kernel
        // Worker; cancellation/invalid input always retires its active owner.
        const worker=job.worker||new Worker('/static/graph-layout-worker.js?v=clear-amounts-1');job.worker=worker;
        const response=await new Promise(resolve=>{
          let settled=false;
          const stop=value=>{
            if(settled)return;settled=true;clearTimeout(job.timer);
            const retain=!!(value?.result||value?.proposal)&&!value.retry;
            if(!retain){worker.terminate();if(job.worker===worker)job.worker=null;}
            if(job.pendingResolve===stop)job.pendingResolve=null;resolve(value);
          };
          job.pendingResolve=stop;
          const retry=reason=>{if(settled||!current())return;attempt.outcome=reason;stop({retry:true});};
          job.timer=setTimeout(()=>retry('timeout'),8000);
          worker.onmessage=event=>{
            if(settled||!current())return;
            const data=event.data;
            if(data?.protocol!==1||data.requestId!==requestId||data.taskId!==taskId||data.task!==task)return;
            if(data.error)return retry('worker-error');
            if(!valid(data))return retry('invalid-result');
            stop(data);
          };
          worker.onerror=()=>retry('worker-error');worker.onmessageerror=()=>retry('message-error');
          worker.postMessage({protocol:1,requestId,taskId,task,input:taskInput,prepareRoutes:task==='layout'&&graphBackgroundRoutingWorthwhile(input,taskInput.kind)});
        });
        if(!current()||response===null)return null;
        if(!response.retry){attempt.execution='worker';attempt.outcome='valid';return response;}
      } catch(_){clearTimeout(job.timer);job.worker?.terminate();job.worker=null;job.pendingResolve=null;attempt.outcome='worker-unavailable';}
    }
    if(!current())return null;
    attempt.execution='yielding';
    // Worker failure has one same-input recovery. No partly rendered candidate
    // exists during this path, and cancellation is checked before publication.
    const result=task==='layout'?await FundsGraphLayout.run(taskInput,{cancelled:()=>!current()}):null;
    if(!current())return null;
    const response=task==='layout'?{result,quality:FundsGraphLayoutQuality.evaluate(taskInput,result,{fitViewport:FundsGraphLayout.fitViewport})}
      :{proposal:FundsGraphRouting.plan(taskInput)};
    if(!valid(response))throw new Error('Invalid layout task result');
    attempt.outcome='completed';return response;
  }
  async function accept(result,kind,quality) {
    if(!current())return;
    const candidate={result,kind,quality};
    if(!job.best||FundsGraphLayoutQuality.prefer(job.best.quality,quality)===quality)job.best=candidate;
    const best=job.best;
    const ownsCamera=fit&&graph.getZoom?.()===openZoom&&JSON.stringify(camera())===openCamera&&cameraBaseline.intent===state.graphCamera?.getIntent?.();
    const routeInput=graphBackgroundRoutingWorthwhile(input,best.kind)?graphLayoutRouteInput(input,best,ownsCamera):null;
    if(routeInput) {
      job.routing={execution:'pending',outcome:'pending'};
      const planned=await runTask('routes',routeInput,data=>validGraphRouteProposal(data.proposal,routeInput),job.routing);
      if(!current()||!planned)return;
      best.proposal=planned.proposal;
    }
    if(current())apply(best);
  }
  async function calculate(kind) {
    if(!current())return;
    const attempt={kind,execution:'pending',outcome:'pending'};job.attempts.push(attempt);
    const candidateInput={...input,kind};
    // Cache only pure computations with every input field, including force's
    // initial coordinates, plus the font-measurement generation. Two entries,
    // at most 1 MiB each; never cache accepted G6 geometry or transaction facts.
    const key = input.nodes.length > 4000 ? null : JSON.stringify([measurementRevision,candidateInput]);
    const cache=view.layoutComputations||(view.layoutComputations=new Map());
    try {
      let response;
      if(cache.has(key)) {response=JSON.parse(cache.get(key));attempt.execution='cache';attempt.outcome='valid';}
      else {
        response=await runTask('layout',candidateInput,data=>FundsGraphLayoutQuality.validate(input,data.result).valid&&validQuality(data.quality),attempt);
        if(!current()||!response)return;
        const encoded=key && JSON.stringify({result:response.result,quality:response.quality});
        if(key && key.length+encoded.length<=524288){cache.set(key,encoded);while(cache.size>2)cache.delete(cache.keys().next().value);}
      }
      if(!current())return;
      await accept(response.result,kind,response.quality);
    } catch(_){attempt.outcome='error';fail();}
  }
  job.deadlineTimer=setTimeout(()=>{if(current()){for(const attempt of job.attempts)if(attempt.outcome==='pending')attempt.outcome='timeout';fail();}},24000);
  void calculate(kinds[0]);
}

function graphLabelLayoutSize(item) {
  const bounds=graphLabelBounds(item,'node',false),zoom=Math.abs(state.graph.getZoom?.()||1);
  if(!bounds)return item.getModel().size||32;
  return Math.max((bounds.maxX-bounds.minX)/zoom,(bounds.maxY-bounds.minY)/zoom*2+(item.getModel().size||32))+16;
}

function savePositions(nodes = state.graph?.getNodes?.() || [], edges = state.graph?.getEdges?.() || []) {
  nodes.forEach(n => {
    const m = n.getModel();
    if (m.x != null && m.id) state.positions[m.id] = { x: m.x, y: m.y };
  });
  for (const item of edges) cacheEdgeLabel(item);
}
function cacheEdgeLabel(item) {
    const children = item.getContainer?.()?.get?.('children') || [];
    const text = children.find(shape => shape.get('name') === 'text-shape');
    const background = children.find(shape => shape.get('name') === 'text-bg-shape');
    const key=edgeKey(item.getModel()),previous=state.edgeSnapshotLabels[key];
    const geometry = state.graphView.edgeLabelGeometry.get(key);
    if (text && (geometry?.anchor || previous?.manual === false || previous?.lx == null)) state.edgeSnapshotLabels[key] = {
      lx:geometry?.anchor?.x ?? text.attr('x'), ly:geometry?.anchor?.y ?? text.attr('y'),
      bw:background?.attr('width'), bh:background?.attr('height'),
      manual:state.edgeLabelPos[key]!=null || !!(previous?.manual!==false&&previous?.lx!=null),
    };
}

/* ---------------- 右侧抽屉 ---------------- */
let _selItem = null;
let drawerSequence = 0;
let edgeWorkspace = null;
let edgeTraceSelection = null;
function clearEdgeSelectionAppearance(item) {
  if(!item)return;
  state.graphView.selectedEdge = null;
  (item.getContainer?.()?.get?.('children')||[]).find(shape=>shape.get('name')==='funds-edge-selection-outline')?.remove?.();
  try{state.graph?.setItemState(item,'selected',false);}catch(_){/* disposed */}
  syncGraphEdgeLabel(item);
}
function refreshSelectedEdgeAppearance() {
  const key=state.graphView.selectedEdge,item=key&&state.graphView.edgeItems.get(key);if(!item)return;
  if(state.graphView.exportDepth){
    (item.getContainer?.()?.get?.('children')||[]).find(shape=>shape.get('name')==='funds-edge-selection-outline')?.hide?.();
    state.graph.setItemState(item,'selected',false);syncGraphEdgeLabel(item);return;
  }
  const model=item.getModel(),base=graphInteractionEdgeStyle(model,false),styles=item.get?.('styles')||{};
  item.set?.('styles',{...styles,selected:{...styles.selected,...base,shadowBlur:0,shadowColor:'transparent',
    'text-shape':{...styles.selected?.['text-shape'],fontWeight:effectiveGraphLabelStyle('edge',key).fontWeight}}});
  (item.getContainer?.()?.get?.('children')||[]).find(shape=>shape.get('name')==='funds-edge-selection-outline')?.remove?.();
  try{state.graph.setItemState(item,'selected',true);}catch(_){/* disposed */}
  syncGraphEdgeLabel(item);
}
function selectItem(item) {
  if (_selItem?.getModel?.().source || !state.graphSelection) {
    if (_selItem) clearEdgeSelectionAppearance(_selItem);
  }
  if (state.graphSelection && item) {
    const model = item.getModel();
    if (model.source) state.graphSelection.clear();
    else if (state.graphSelection.ids.size !== 1 || !state.graphSelection.ids.has(model.id)) state.graphSelection.select(model.id);
  }
  _selItem = item || null;
  state.graphView.selectedAccount = !_selItem?.getModel?.().source ? _selItem?.getModel?.().id || null : null;
  state.graphView.selectedEdge = _selItem?.getModel?.().source ? edgeKey(_selItem.getModel()) : null;
  if (_selItem && !state.graphSelection && !_selItem.getModel().source) {
    if (_selItem.getModel().source) refreshSelectedEdgeAppearance();
    try { state.graph.setItemState(_selItem, 'selected', true); } catch (_) { /* disposed */ }
  }
  applyGraphEdgeDetail();
  refreshSelectedEdgeAppearance();
  syncEdgeTypeControl();
  window.FundsRibbonCommands?.sync();
}

function closeDrawer(clearSelection = true, { keepSelection = false } = {}) {
  drawerSequence += 1;
  disposeNodeWorkspace();
  if (clearSelection || keepSelection) for (const draft of nodeDrafts.values()) draft.focusIntent = null;
  disposeEdgeWorkspace();
  $('#drawer').classList.remove('open');
  $('#drawer').inert = true;
  $('#drawer').setAttribute('aria-hidden', 'true');
  $('#drawer').setAttribute('aria-busy', 'false');
  $('#drawerBody').innerHTML = '';
  if (keepSelection) { window.FundsRibbonCommands?.sync(); return; }
  if (clearSelection) selectItem(null);
  else {
    if (_selItem?.getModel?.().source) {
      clearEdgeSelectionAppearance(_selItem);
    }
    _selItem = null; state.graphView.selectedEdge = null;
    syncEdgeTypeControl();
  }
  if (clearSelection) state.graphSelection?.clear();
  window.FundsRibbonCommands?.sync();
}

/* ---------------- 账户资料与照片裁剪 ---------------- */
let nodeWorkspace = null, nodeConfirmation = null;
const nodeDrafts = new Map(), nodeWrites = new Map(), retainedNodeInputs = new Map();
// Unlike drawer-local writes, these leases survive canvas/case revocation.
const accountDataWrites = new Set();
const pcState = { file: null, account: null, item: null, binding: null, objectUrl: null, cx: .5, cy: .5, r: .4 };

function nodeDraftKey(context, account) {
  return JSON.stringify([context.caseId, context.canvasId, context.generation, context.canvasGeneration, account]);
}
function nodeWorkspaceIsCurrent(workspace) {
  return !!workspace && workspace === nodeWorkspace && !workspace.closed
    && workspace.sequence === drawerSequence && isCurrentCase(workspace.context)
    && workspace.view === state.graphView && workspace.revision === state.graphView.revision
    && $('#drawer').classList.contains('open');
}
function captureNodeDraft(workspace = nodeWorkspace) {
  if (!workspace || workspace.closed || !isCurrentCase(workspace.context) || !workspace.draft || workspace !== nodeWorkspace) return;
  const id = $('#ndIdInput'), scale = $('#ndFocusScale');
  if (id) workspace.draft.idValue = id.value;
  if (scale) workspace.draft.focusValue = Number(scale.value) || 1;
}
function rememberNodeFocus(workspace, kind) {
  if (!workspace?.draft) return;
  const target = { id: 'ndIdInput', focus: 'ndFocusScale', main: 'ndToggleMain', 'photo-clear': 'ndPhotoUp', photo: 'ndPhotoUp' }[kind];
  const active = document.activeElement;
  if (target && ($('#drawer').contains(active) || active === document.body || active === document.documentElement)) {
    workspace.focusIntent = workspace.draft.focusIntent = { id: target, node: active };
  }
}
function restoreNodeFocus(workspace) {
  if (!nodeWorkspaceIsCurrent(workspace) || workspace.phase !== 'ready' || (nodeWrites.size > 0) || !workspace.draft?.focusIntent) return;
  const focus = workspace.draft.focusIntent, active = document.activeElement;
  if (!active || active === document.body || active === document.documentElement || active.isConnected === false || active === focus.node) {
    const target = $('#' + focus.id);
    (target && !target.disabled ? target : $('#btnCloseDrawer'))?.focus();
  }
  workspace.draft.focusIntent = null; workspace.focusIntent = null;
}
function nodeDraftDirty(draft) {
  return !!draft && (draft.idValue.trim() !== draft.idBase || draft.focusValue !== draft.focusBase);
}
function closeNodeMenu(restore = false) {
  const menu = nodeWorkspace?.menu;
  if (menu) {
    menu.element.hidden = true; menu.trigger.setAttribute('aria-expanded', 'false');
    if (restore && menu.trigger.isConnected && !menu.trigger.disabled) menu.trigger.focus();
  }
  if (nodeWorkspace) nodeWorkspace.menu = null;
  for (const id of ['#nodeMenu', '#nodePhotoMenu']) { const element = $(id); if (element) element.hidden = true; }
}
function disposeNodeWorkspace() {
  const workspace = nodeWorkspace;
  if (!workspace) return;
  captureNodeDraft(workspace);
  if (workspace.draft && $('#drawer').contains(document.activeElement)) workspace.draft.focusIntent = { id: document.activeElement.id, node: document.activeElement };
  else if (workspace.draft && workspace.focusIntent) workspace.draft.focusIntent = workspace.focusIntent;
  closeNodeMenu();
  if (nodeConfirmation?.workspace === workspace) $('#nodeConfirm').close('cancel');
  workspace.closed = true; workspace.scroll?.destroy(); nodeWorkspace = null;
}
function resetNodeWorkspace() {
  disposeNodeWorkspace(); nodeDrafts.clear(); nodeWrites.clear(); retainedNodeInputs.clear();
  if ($('#nodeConfirm')?.open) $('#nodeConfirm').close('cancel');
}
async function nodeWorkspaceRequest(path, options = {}) {
  const writing = options.method && options.method.toUpperCase() !== 'GET';
  let lease = null;
  if (writing) {
    // Closing the drawer does not cancel a submitted edit. A new binding
    // or a different analysis revision does revoke its unsent request.
    const context = caseContext(), revision = state.lastGraph?.analysis_revision;
    const body = typeof options.body === 'string' ? JSON.parse(options.body) : options.body;
    const caseId = body?.case_id ?? body?.get?.('case_id') ?? state.caseId;
    if (window.FundsImportWorkflow && !await window.FundsImportWorkflow.canWrite({caseId})) throw new Error('流水导入尚未结束，请先核对');
    if (!isCurrentCase(context) || String(caseId) !== String(context.caseId) || accountReadOnly()
        || revision !== state.lastGraph?.analysis_revision) throw new Error('当前画布不可编辑，请重新打开');
    if (window.FundsAccountActions?.blocked({ caseId })) throw new Error('账户操作尚未确认，请先在账户与身份页面核对');
    if (window.FundsDataToolsActions?.blocked({ caseId })) throw new Error('本案件资料正在批量更新，请稍后保存');
    if (window.FundsMainAccountsActions?.blocked({ caseId })) throw new Error('主账号标记正在更新，请稍后保存');
    lease = { caseId }; accountDataWrites.add(lease);
  }
  try {
    const response = await fetch(path, options);
    if (!response.ok) {
      let message = await response.text();
      try { message = JSON.parse(message).detail || message; } catch (_) { /* plain text */ }
      const error = new Error(String(message).slice(0, 200)); error.status = response.status; throw error;
    }
    return await response.json();
  } finally { if (lease) accountDataWrites.delete(lease); }
}

function accountReadOnly() {
  return !!state.screenFailed || !!state.firstScreen || !!state.screenRefreshRequired;
}

function confirmNodeAction({ title, message, accept = '确定', cancel = '取消', danger = false, workspace = null }) {
  if (nodeConfirmation) return Promise.resolve(false);
  const dialog = $('#nodeConfirm'), trigger = document.activeElement;
  $('#ndConfirmTitle').textContent = title; $('#ndConfirmMessage').textContent = message;
  $('#ndConfirmAccept').textContent = accept; $('#ndConfirmCancel').textContent = cancel;
  $('#ndConfirmAccept').classList.toggle('danger', danger);
  dialog.returnValue = '';
  return new Promise(resolve => {
    const confirmation = nodeConfirmation = { workspace };
    dialog.onclose = () => {
      if (nodeConfirmation !== confirmation) return;
      nodeConfirmation = null; dialog.onclose = null;
      if (trigger?.isConnected && !trigger.disabled && !trigger.closest('[inert]')) trigger.focus();
      resolve(dialog.returnValue === 'confirm');
    };
    $('#ndConfirmAccept').onclick = () => dialog.close('confirm');
    $('#ndConfirmCancel').onclick = $('#ndConfirmClose').onclick = () => dialog.close('cancel');
    dialog.showModal();
  });
}
function hasNodeDrafts() {
  captureNodeDraft();
  return [...nodeDrafts.values()].some(nodeDraftDirty);
}
async function leaveNodeDrafts() {
  if (!hasNodeDrafts()) return true;
  if (window.FundsWorkspaceSession) { window.FundsWorkspaceSession.capture(); return true; }
  const context = caseContext();
  return await confirmNodeAction({ title: '离开账户资料？', message: '尚有未保存的账户资料。离开当前案件或画布后将放弃这些修改。', accept: '放弃修改', cancel: '继续编辑' }) && isCurrentCase(context);
}
function syncNodeWorkspaceControls(workspace = nodeWorkspace) {
  if (!nodeWorkspaceIsCurrent(workspace) || !workspace.draft) return;
  const pending = (nodeWrites.size > 0), crop = pcState.binding && isCurrentCase(pcState.binding.context);
  const bulk = !!window.FundsAccountActions?.blocked(workspace.context) || !!window.FundsDataToolsActions?.blocked(workspace.context) || !!window.FundsMainAccountsActions?.blocked(workspace.context);
  const unavailable = workspace.phase !== 'ready' || pending || !!crop || workspace.confirming || bulk;
  const busy = unavailable || accountReadOnly();
  for (const button of $('#drawerBody').querySelectorAll('[data-node-action]')) {
    button.disabled = button.id === 'ndBrowse' || button.dataset.nodeCounter != null ? !!unavailable : !!busy;
  }
  for (const id of ['#ndIdInput', '#ndFocusScale', '#ndPhotoFile']) if ($(id)) $(id).disabled = !!busy;
  $('#ndIdSave').disabled = !!busy || workspace.draft.idValue.trim() === workspace.draft.idBase;
  $('#ndFocusApply').disabled = !!busy || workspace.draft.focusValue === workspace.draft.focusBase;
  $('#ndPhotoRe').disabled = !!busy || !workspace.node.photo_at;
  $('#ndPhotoClr').disabled = !!busy || !workspace.node.photo_at;
  $('#ndPhotoMore').disabled = !!busy || !workspace.node.photo_at;
  $('#ndRemove').disabled = !!busy || !nodeRelatedIds(workspace.account).length;
  $('#ndDirty').textContent = nodeDraftDirty(workspace.draft) ? '有未保存修改' : '';
  $('#drawer').setAttribute('aria-busy', String(pending));
  if (pending) $('#ndStatus').textContent = '正在保存…';
  else if ($('#ndStatus').textContent === '正在保存…') $('#ndStatus').textContent = workspace.draft.status || '';
}
function renderNodeStats(workspace = nodeWorkspace) {
  if (!nodeWorkspaceIsCurrent(workspace) || !workspace.profile) return;
  const graph = workspace.scope === 'graph', values = graph ? workspace.node : workspace.profile;
  $('#ndScopeCase').setAttribute('aria-pressed', String(!graph)); $('#ndScopeGraph').setAttribute('aria-pressed', String(graph));
  // The drawing says once for all its accounts whether the statements were compared.
  const unread = graph && state.lastGraph?.ledgers_unread, sums = way => values[way + '_certainty'] || (unread ? { state: unread } : null);
  const got = certainHtml(sums('in'), values.in_cnt, values.in_totals, values.in_amt);
  const paid = certainHtml(sums('out'), values.out_cnt, values.out_totals, values.out_amt);
  const elsewhere = values.questions_elsewhere;
  $('#ndStats').innerHTML = `<div><span>转入 ${esc(got.count)}</span><strong>${got.total}</strong>${got.open}</div>
    <div><span>转出 ${esc(paid.count)}</span><strong>${paid.total}</strong>${paid.open}</div>
    ${elsewhere ? `<p class="open-part">${esc(fundsCount(null, elsewhere))}可能与其他账户的同一笔，待认定</p>` : ''}
    <dl><div><dt>首笔时间</dt><dd>${esc(FundsTime.text(workspace.profile, 'tmin') || '—')}</dd></div><div><dt>末笔时间</dt><dd>${esc(FundsTime.text(workspace.profile, 'tmax') || '—')}</dd></div></dl>`;
  $('#ndStatsScope').hidden = !graph;
  $('#ndStatsScope').textContent = graph ? '当前图谱范围 · 原始金额展示合计（已确认同笔只计一次，两侧账本同一笔也只计一次，其余来源逐条保留）；首末时间为本案件' : '本案件全部流水';
}
function renderNodeWorkspace(workspace) {
  if (!nodeWorkspaceIsCurrent(workspace)) return;
  const { profile, node, account, mainInfo } = workspace, scale = state.focusNodes.get(account) || 1;
  let draft = nodeDrafts.get(workspace.key);
  if (!draft) {
    draft = { idValue: node.id_no || '', idBase: node.id_no || '', focusValue: scale, focusBase: scale, status: '' };
    const retained = retainedNodeInputs.get(account);
    if (retained) { draft.idValue = retained.idValue; draft.focusValue = retained.focusValue; retainedNodeInputs.delete(account); }
    nodeDrafts.set(workspace.key, draft);
  } else {
    if (draft.idValue.trim() === draft.idBase) draft.idValue = draft.idBase = node.id_no || '';
    if (draft.focusValue === draft.focusBase) draft.focusValue = draft.focusBase = scale;
  }
  workspace.draft = draft;
  const name = profile.name || node.name || '(未知)', photo = nodePhotoUrl(node);
  const badge = node.is_main === 1 ? `主账号${mainInfo ? mainInfo.source === 'auto' ? ' · 自动识别' : ' · 手动标记' : ''}` : node.is_same_name === 1 ? (state.lastGraph?.resolution ? '来源户名相同' : '同户名账号 · 本人流水未导入') : '';
  const cardBasis = node.display_card_order === 'undated' ? '当前范围的明确交易卡号缺少时间，稳定选取一张代表卡。' : ({transaction_card: '代表卡取自当前范围最后一笔明确卡号的交易，不表示银行当前有效状态。', tied_transaction_cards: '同刻卡号缺少可比先后依据，稳定选取一张代表卡。', conflicting_transaction_cards: '当前范围的来源卡号存在冲突，已回退账号；卡号保留供检索和复核。', associated_card: '当前范围没有明确交易卡号，使用有依据的关联卡。'})[node.display_basis] || '';
  const avatar = photo ? `<img class="node-avatar" src="${esc(photo)}" alt="${esc(name)}的节点照片">` : '<span class="node-avatar node-avatar-empty"><img class="ui-icon" src="/static/ui-icons/user-search.svg" alt=""></span>';
  const sums = (counter, way) => {
    const {count, total, open} = certainHtml(counter[way + '_certainty'], counter[way + '_cnt'], counter[way + '_totals'], counter[way + '_amt']);
    return `${esc(count)}<br><span class="amt">${total}</span>${open && `<br>${open}`}`;
  };
  $('#drawerBody').innerHTML = `
    <section class="node-identity"><div class="node-person">${avatar}<div><h2>${esc(name)}</h2><div class="mono">${esc(node.display_account || profile.display_account || node.account_number || profile.account_number || account)}</div>${(profile.cards || node.cards || []).length > 0 ? `<details><summary>账号与关联卡号</summary><p class="mono">原账号 ${esc(profile.account_number || node.account_number || '—')}</p><p>${esc(cardBasis)}</p><p class="mono">${(profile.cards || node.cards).map(esc).join('<br>')}</p>${(node.shared_accounts || []).length ? `<p>同卡其他账号</p><p class="mono">${node.shared_accounts.map(esc).join('<br>')}</p>` : ''}</details>` : ''}${(node.identity_basis || []).length ? `<div class="node-identity-basis"><p>号码认定依据</p>${node.identity_basis.map(text => `<p>${esc(text)}</p>`).join('')}</div>` : ''}${profile.kind === 'subaccount' || node.kind === 'subaccount' ? `<p class="mono">子账户 ${esc(profile.account_number || node.account_number)}</p>` : ''}${profile.status === 'conflict' || node.status === 'conflict' ? '<p>卡账关系存在冲突，已保留来源声明</p>' : ''}${badge ? `<span class="node-badge">${esc(badge)}</span>` : ''}</div></div><div class="node-quick"><button class="btn small" id="ndBrowse" data-node-action type="button">查看流水</button><button class="btn small" id="ndNeighborhood" data-node-action type="button">查看已上图邻域</button></div></section>
    <section class="node-section"><h3>身份资料</h3><div class="node-form-grid"><div><label for="ndIdInput">身份证号</label><div class="node-field"><input id="ndIdInput" placeholder="未填写" autocomplete="off" value="${esc(draft.idValue)}"><button class="btn small primary" id="ndIdSave" data-node-action type="button">保存</button></div></div><div class="node-photo"><span class="node-field-label">节点照片</span><div class="node-field">${photo ? `<img id="ndPhotoImg" class="node-photo-thumb" src="${esc(photo)}" alt="当前节点照片">` : ''}<span class="muted">${photo ? '已设置照片' : '未设置照片'}</span><input type="file" id="ndPhotoFile" accept=".jpg,.jpeg,.png,.webp,.bmp" hidden><button class="btn small" id="ndPhotoUp" data-node-action type="button">选择照片</button><button class="btn small icon-button" id="ndPhotoMore" data-node-action type="button" aria-label="照片操作" aria-haspopup="menu" aria-controls="nodePhotoMenu" aria-expanded="false"><img class="ui-icon" src="/static/ui-icons/dots.svg" alt=""></button></div></div></div></section>
    <section class="node-section"><h3>图谱显示</h3><div class="node-form-grid"><div><span class="node-field-label">主账号</span><div class="node-field"><span class="muted">${node.is_main === 1 ? '已标记' : '未标记'}</span><button class="btn small" id="ndToggleMain" data-node-action type="button">${node.is_main === 1 ? '取消主账号标记' : '设为主账号'}</button></div></div><div><label for="ndFocusScale">重点展示</label><div class="node-field"><select id="ndFocusScale"><option value="1">正常大小</option>${[1.5,2,2.5,3,3.5,4].map(value => `<option value="${value}" ${draft.focusValue === value ? 'selected' : ''}>放大 ${value} 倍</option>`).join('')}</select><button class="btn small primary" id="ndFocusApply" data-node-action type="button">应用</button></div></div></div></section>
    <section class="node-section node-statistics"><div class="node-section-head"><h3>交易统计</h3><div class="node-scope" role="group" aria-label="统计范围"><button id="ndScopeCase" class="btn small" type="button" aria-pressed="true">本案件</button><button id="ndScopeGraph" class="btn small" type="button" aria-pressed="false">当前图谱</button></div></div><div id="ndStats" class="node-stats"></div><p id="ndStatsScope" class="muted"></p></section>
    ${profile.source_ledger?.count ? `<section class="node-section"><h3>来源记账 ${fmtCount(profile.source_ledger.count)} 条</h3><p>资金影响未确定 ${fmtCount(profile.source_ledger.unknown_effect_count)} 条；零额 ${fmtCount(profile.source_ledger.zero_count)} 条；有据抵销 ${fmtCount(profile.source_ledger.paired_count)} 条。可用“查看流水”逐条核对。</p>${(profile.source_ledger.records || []).map(row => `<p>${esc(fmtTradeTime(row))} · ${moneyHtml(row.amount, row.currency)}${row.source_ledger ? sourceLedgerHtml(row) : ''}</p>`).join('')}${profile.source_ledger.has_more ? '<p>其余记录请查看流水。</p>' : ''}</section>` : ''}
    <section class="node-ledger" aria-labelledby="ndCounterTitle"><h3 id="ndCounterTitle">交易对手 TOP20 <span>本案件</span></h3><div id="ndCounterScroll" class="node-table-scroll" tabindex="0" role="region" aria-label="账户交易对手，可水平滚动"><table id="ndCounterTable" class="tbl"><thead><tr><th>对手</th><th>转入</th><th>转出</th><th>操作</th></tr></thead><tbody id="ndCounterTbody">${(profile.top_counterparties || []).map(counter => `<tr><td><b>${esc(counter.name || '(未知)')}</b><span class="mono">${esc(counter.display_account || counter.acct)}</span></td><td>${sums(counter, 'in')}</td><td>${sums(counter, 'out')}</td><td class="node-counter-action"><button class="btn small" type="button" data-node-action data-node-counter="${esc(counter.acct)}" aria-label="查看与${esc(counter.name || counter.display_account || counter.acct)}的交易流水">查看流水</button></td></tr>`).join('') || '<tr><td colspan="4" class="edge-empty">暂无交易对手</td></tr>'}</tbody></table></div><div class="flow-horizontal-scroll node-horizontal-scroll" role="group" aria-label="账户交易对手表格水平滚动"><button id="ndScrollLeft" class="btn small icon-button" type="button" aria-label="账户交易对手向左滚动"><img class="ui-icon" src="/static/ui-icons/chevron-left.svg" alt=""></button><input id="ndHorizontalPosition" type="range" min="0" max="0" value="0" aria-label="账户交易对手水平位置"><button id="ndScrollRight" class="btn small icon-button" type="button" aria-label="账户交易对手向右滚动"><img class="ui-icon" src="/static/ui-icons/chevron-right.svg" alt=""></button></div></section>
    <div class="node-status-row"><span id="ndDirty" role="status"></span><span id="ndStatus" role="status" aria-live="polite">${esc(draft.status || '')}</span></div><footer class="node-footer"><span>仅当前案件</span><button id="ndMore" class="btn small" data-node-action type="button" aria-label="账户更多操作" aria-haspopup="menu" aria-controls="nodeMenu" aria-expanded="false"><img class="ui-icon" src="/static/ui-icons/dots.svg" alt="">更多操作</button></footer>`;
  $('#ndFocusScale').value = String(draft.focusValue);
  const capture = () => { captureNodeDraft(workspace); draft.status = ''; $('#ndStatus').textContent = ''; syncNodeWorkspaceControls(workspace); };
  $('#ndIdInput').oninput = capture; $('#ndFocusScale').onchange = capture;
  $('#ndIdSave').onclick = () => writeNodeWorkspace(workspace, 'id');
  $('#ndFocusApply').onclick = () => writeNodeWorkspace(workspace, 'focus');
  $('#ndToggleMain').onclick = () => writeNodeWorkspace(workspace, 'main');
  $('#ndPhotoUp').onclick = () => { if (nodeWorkspaceIsCurrent(workspace) && (nodeWrites.size === 0)) $('#ndPhotoFile').click(); };
  $('#ndPhotoFile').onchange = () => {
    if (!nodeWorkspaceIsCurrent(workspace) || (nodeWrites.size > 0)) return;
    const file = $('#ndPhotoFile').files[0]; if (file) openPhotoCrop(file, account, state.graph?.findById?.(account));
    $('#ndPhotoFile').value = '';
  };
  $('#ndPhotoMore').onclick = () => openNodeMenu(workspace, $('#nodePhotoMenu'), $('#ndPhotoMore'));
  $('#ndMore').onclick = () => openNodeMenu(workspace, $('#nodeMenu'), $('#ndMore'));
  $('#ndBrowse').onclick = () => browseNodeFlows(workspace);
  $('#ndNeighborhood').onclick = () => { if (nodeWorkspaceIsCurrent(workspace) && (nodeWrites.size === 0)) exploreNeighborhood(account); };
  $('#ndCounterTbody').onclick = event => { const button = event.target.closest('[data-node-counter]'); if (button && !button.disabled) browseNodeFlows(workspace, button.dataset.nodeCounter); };
  $('#ndScopeCase').onclick = () => { workspace.scope = 'case'; renderNodeStats(workspace); };
  $('#ndScopeGraph').onclick = () => { workspace.scope = 'graph'; renderNodeStats(workspace); };
  workspace.scroll = bindTableHorizontalScroll({ viewport: $('#ndCounterScroll'), range: $('#ndHorizontalPosition'), left: $('#ndScrollLeft'), right: $('#ndScrollRight'), table: $('#ndCounterTable') });
  renderNodeStats(workspace); syncNodeWorkspaceControls(workspace); restoreNodeFocus(workspace);
}
async function loadNodeWorkspace(workspace = nodeWorkspace) {
  if (!nodeWorkspaceIsCurrent(workspace)) return;
  const read = ++workspace.readSequence; workspace.phase = 'loading';
  $('#drawer').setAttribute('aria-busy', 'true'); $('#drawerBody').innerHTML = '<div class="node-loading" role="status">正在读取账户资料…</div>';
  try {
    const [profile, mainAccounts] = await Promise.all([
      nodeWorkspaceRequest(`/api/accounts/${encodeURIComponent(workspace.account)}/profile?case_id=${workspace.context.caseId}`),
      nodeWorkspaceRequest(`/api/main-accounts?case_id=${workspace.context.caseId}`),
    ]);
    if (!nodeWorkspaceIsCurrent(workspace) || workspace.readSequence !== read) return;
    const rendered = state.graph?.findById?.(workspace.account)?.getModel?.()?.data;
    workspace.profile = profile; workspace.node = { ...(rendered || state.lastGraph.nodes.find(node => node.account === workspace.account) || {}) };
    workspace.mainInfo = mainAccounts.find(info => info.account === workspace.account); workspace.phase = 'ready';
    renderNodeWorkspace(workspace);
  } catch (error) {
    if (!nodeWorkspaceIsCurrent(workspace) || workspace.readSequence !== read) return;
    workspace.phase = 'error'; $('#drawer').setAttribute('aria-busy', 'false');
    $('#drawerBody').innerHTML = `<div class="node-loading"><p role="status">账户资料读取失败：${esc(error.message || error)}</p><button id="ndRetry" class="btn small" type="button">重试</button></div>`;
    $('#ndRetry').onclick = () => loadNodeWorkspace(workspace);
  }
}
async function showNodeDrawer(account, item) {
  disposeNodeWorkspace(); disposeEdgeWorkspace();
  const context = caseContext(), view = state.graphView;
  const key = nodeDraftKey(context, account);
  for (const [other, draft] of nodeDrafts) if (other !== key) draft.focusIntent = null;
  item = state.graph?.findById?.(account) || item; selectItem(item);
  const workspace = nodeWorkspace = { context, view, revision: view.revision, account, key: nodeDraftKey(context, account),
    sequence: ++drawerSequence, readSequence: 0, phase: 'loading', scope: 'case', closed: false, menu: null };
  $('#drawer').classList.remove('edge-detail'); $('#drawer').classList.add('account-detail', 'open');
  $('#drawer').inert = false; $('#drawer').setAttribute('aria-hidden', 'false');
  $('#drawerTitle').textContent = '账户资料'; $('#drawerContext').textContent = (state.cases.find(value => value.id == context.caseId)?.name || ''); $('#drawerContext').hidden = false;
  await loadNodeWorkspace(workspace);
}
async function writeNodeWorkspace(workspace, kind) {
  if (accountReadOnly()) return;
  if (window.FundsAccountActions?.blocked(workspace?.context)) return;
  if (window.FundsDataToolsActions?.blocked(workspace?.context)) return;
  if (window.FundsMainAccountsActions?.blocked(workspace?.context)) return;
  if (!nodeWorkspaceIsCurrent(workspace) || workspace.phase !== 'ready' || (nodeWrites.size > 0) || pcState.binding || workspace.confirming) return;
  captureNodeDraft(workspace); closeNodeMenu();
  if (kind === 'main') return manageNodeMainAccount(workspace);
  const { context, account, key, draft } = workspace, name = workspace.profile.name || workspace.node.name || '';
  let path, body, method = 'POST';
  if (kind === 'id') { body = { id_no: draft.idValue.trim() }; path = '/api/account-ids/set'; if (body.id_no === draft.idBase) return; }
  else if (kind === 'focus') { body = { on: draft.focusValue > 1, scale: draft.focusValue }; path = '/api/focus-nodes/set'; if (draft.focusValue === draft.focusBase) return; }
  else if (kind === 'photo-clear') { body = {}; path = '/api/account-photos/clear'; if (!workspace.node.photo_at) return; }
  else return;
  rememberNodeFocus(workspace, kind);
  const operation = { kind }; nodeWrites.set(key, operation); $('#ndStatus').textContent = '正在保存…'; syncNodeWorkspaceControls(workspace);
  try {
    const result = await nodeWorkspaceRequest(path, { method, ...jsonOpts({ case_id: context.caseId, account, ...body }) });
    if (!isCurrentCase(context) || nodeWrites.get(key) !== operation) return;
    if (kind === 'id') {
      const saved = typeof result.id_no === 'string' ? result.id_no : body.id_no;
      if (draft.idValue.trim() === body.id_no) {
        draft.idValue = saved;
        if (nodeWorkspace?.key === key && nodeWorkspaceIsCurrent(nodeWorkspace) && $('#ndIdInput')?.value.trim() === body.id_no) $('#ndIdInput').value = saved;
      }
      draft.idBase = saved;
      const node = state.lastGraph.nodes.find(value => value.account === account); if (node) node.id_no = saved || null;
      window.FundsEntitySearch?.invalidateAll();
    }
    if (kind === 'focus') { draft.focusBase = body.scale; if (body.on) state.focusNodes.set(account, body.scale); else state.focusNodes.delete(account); }
    draft.status = '已保存';
    const active = nodeWorkspace;
    if (active?.key === key && nodeWorkspaceIsCurrent(active)) $('#ndStatus').textContent = draft.status;
    if (kind === 'id') renderGraph();
    else { state.forceRebuild = true; await loadGraph(true, context); }
  } catch (error) {
    const active = nodeWorkspace;
    if (isCurrentCase(context)) draft.status = '保存未完成：' + String(error.message || error).slice(0, 200);
    if (isCurrentCase(context) && active?.key === key && nodeWorkspaceIsCurrent(active)) $('#ndStatus').textContent = draft.status;
  } finally {
    if (nodeWrites.get(key) === operation) nodeWrites.delete(key);
    if (nodeWorkspace) {
      syncNodeWorkspaceControls(nodeWorkspace);
      if (nodeWorkspace.key === key) restoreNodeFocus(nodeWorkspace);
    }
  }
}
function nodeRelatedIds(account) {
  const ids = new Set();
  for (const edge of state.lastGraph.edges) if (edge.source === account || edge.target === account) for (const id of edge.ids || []) ids.add(id);
  return [...ids];
}
function browseNodeFlows(workspace, counter = '') {
  if (!nodeWorkspaceIsCurrent(workspace) || (nodeWrites.size > 0)) return;
  const account = String(workspace.account), counterAccount = String(counter ?? '');
  const node = workspace.node || {}, profile = workspace.profile || {};
  const party = (profile.top_counterparties || []).find(value => String(value.acct) === counterAccount);
  const counterNode = (state.lastGraph.nodes || []).find(value => String(value.account) === counterAccount);
  const display = String(node.display_account || profile.display_account || node.account_number || profile.account_number || account).trim();
  const counterDisplay = counterAccount ? String(party?.display_account || counterNode?.display_account
    || party?.account_number || counterNode?.account_number || counterAccount).trim() : '';
  closeDrawer(false, { keepSelection: true });
  // A counterparty known by name only has no number: its key selects its records, its name stands in the field.
  if (node.name_leaf) return showAccountFlows(account, String(node.name || '').trim());
  return showAccountFlows(account, display, counterAccount, counterDisplay);
}
function openNodeMenu(workspace, element, trigger) {
  if (!nodeWorkspaceIsCurrent(workspace) || (nodeWrites.size > 0) || trigger.disabled) return;
  const toggled = workspace.menu?.element === element; closeNodeMenu(); if (toggled) return;
  workspace.menu = { element, trigger }; element.hidden = false; trigger.setAttribute('aria-expanded', 'true');
  const rect = trigger.getBoundingClientRect(), drawer = $('#drawer').getBoundingClientRect();
  element.style.left = `${Math.max(8, Math.min(drawer.width - element.offsetWidth - 8, rect.right - drawer.left - element.offsetWidth))}px`;
  element.style.top = `${Math.max(8, Math.min(drawer.height - element.offsetHeight - 8, rect.bottom - drawer.top + 5))}px`;
  element.querySelector('button:not(:disabled)')?.focus();
}
async function removeNodeFromGraph(workspace = nodeWorkspace) {
  if (accountReadOnly() || !nodeWorkspaceIsCurrent(workspace) || (nodeWrites.size > 0)) return;
  const ids = nodeRelatedIds(workspace.account); if (!ids.length) return;
  closeNodeMenu(); workspace.confirming = true; syncNodeWorkspaceControls(workspace);
  const confirmed = await confirmNodeAction({ title: '从图谱移出账户？', message: `将移出「${workspace.profile.name || workspace.account}」关联的 ${ids.length} 条已追踪记录。原始流水保留，可通过撤销恢复。`, accept: '移出图谱', danger: true, workspace });
  workspace.confirming = false;
  if (!nodeWorkspaceIsCurrent(workspace)) return;
  syncNodeWorkspaceControls(workspace);
  if (!confirmed || accountReadOnly()) return;
  const fingerprint = values => values.map(value => `${typeof value}:${value}`).sort().join('|');
  if (fingerprint(ids) !== fingerprint(nodeRelatedIds(workspace.account))) { $('#ndStatus').textContent = '图谱已变化，请重新确认移出范围。'; return; }
  workspace.phase = 'removing'; syncNodeWorkspaceControls(workspace); $('#ndStatus').textContent = '正在移出图谱…';
  try {
    const result = await untrackFlows(ids);
    if (!nodeWorkspaceIsCurrent(workspace)) return;
    if (result === true) closeDrawer(false, { keepSelection: true });
    else $('#ndStatus').textContent = '移出未完成，当前图谱未确认更新。';
  } catch (error) { if (nodeWorkspaceIsCurrent(workspace)) $('#ndStatus').textContent = '移出未完成：' + String(error.message || error).slice(0, 200); }
  finally { if (nodeWorkspaceIsCurrent(workspace)) { workspace.phase = 'ready'; syncNodeWorkspaceControls(workspace); } }
}
function bindNodeWorkspaceUI() {
  $('#ndPhotoRe').onclick = () => { const workspace = nodeWorkspace; if (!nodeWorkspaceIsCurrent(workspace) || (nodeWrites.size > 0) || !workspace.node.photo_at) return; closeNodeMenu(); openPhotoCrop(null, workspace.account, state.graph?.findById?.(workspace.account)); };
  $('#ndPhotoClr').onclick = async () => {
    const workspace = nodeWorkspace;
    if (!nodeWorkspaceIsCurrent(workspace) || (nodeWrites.size > 0) || !workspace.node.photo_at) return;
    rememberNodeFocus(workspace, 'photo-clear');
    closeNodeMenu(); workspace.confirming = true; syncNodeWorkspaceControls(workspace);
    const confirmed = await confirmNodeAction({ title: '移除节点照片？', message: '照片将从该账户移除，节点恢复为圆点。需要恢复时请重新选择照片。', accept: '移除照片', danger: true, workspace });
    workspace.confirming = false;
    if (!nodeWorkspaceIsCurrent(workspace)) return;
    syncNodeWorkspaceControls(workspace);
    if (confirmed) return writeNodeWorkspace(workspace, 'photo-clear');
  };
  $('#ndRemove').onclick = () => removeNodeFromGraph();
  $('#drawer').addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !nodeWorkspace?.menu) return;
    event.preventDefault(); event.stopImmediatePropagation(); closeNodeMenu(true);
  }, true);
  $('#drawerBody').addEventListener('scroll', () => closeNodeMenu(), { capture: true, passive: true });
  document.addEventListener('pointerdown', event => { const menu = nodeWorkspace?.menu; if (menu && !menu.element.contains(event.target) && !menu.trigger.contains(event.target)) closeNodeMenu(); }, true);
  document.addEventListener('focusin', event => { const menu = nodeWorkspace?.menu; if (menu && !menu.element.contains(event.target) && !menu.trigger.contains(event.target)) closeNodeMenu(); });
  window.addEventListener('resize', () => closeNodeMenu());
}

function pcLayout() {
  const img = $('#pcImg'), W = img.clientWidth, H = img.clientHeight;
  if (!W || !H) return;
  const d = 2 * pcState.r * Math.min(W, H), circle = $('#pcCircle');
  circle.style.width = d + 'px'; circle.style.height = d + 'px';
  circle.style.left = (pcState.cx * W - d / 2) + 'px'; circle.style.top = (pcState.cy * H - d / 2) + 'px';
}
function revokePhotoCrop(force = false) {
  if (pcState.binding?.busy && !force) return;
  if (pcState.objectUrl) URL.revokeObjectURL(pcState.objectUrl);
  pcState.objectUrl = null; pcState.binding = null; pcState.file = null; pcState.account = null;
  $('#photoCropModal').style.display = 'none'; $('#photoCropModal').setAttribute('aria-busy', 'false');
  syncNodeWorkspaceControls();
}
function openPhotoCrop(file, account, item) {
  if (accountReadOnly()) return;
  if (window.FundsDataToolsActions?.blocked(caseContext())) return;
  if (window.FundsMainAccountsActions?.blocked(caseContext())) return;
  const context = caseContext(), key = nodeDraftKey(context, account);
  if ((nodeWrites.size > 0) || pcState.binding?.busy) return;
  if (nodeWorkspace?.key === key) rememberNodeFocus(nodeWorkspace, 'photo');
  revokePhotoCrop(true); closeNodeMenu();
  pcState.binding = { context, key, view: state.graphView, revision: state.graphView.revision, busy: false };
  pcState.file = file || null; pcState.account = account; pcState.item = item || null;
  pcState.cx = .5; pcState.cy = .5; pcState.r = .4;
  if (file) pcState.objectUrl = URL.createObjectURL(file);
  $('#pcImg').src = file ? pcState.objectUrl : `/api/account-photos/orig?case_id=${context.caseId}&account=${encodeURIComponent(account)}`;
  $('#pcZoom').value = 40; $('#pcClose').disabled = false; $('#pcConfirm').disabled = false;
  $('#pcConfirm').textContent = '确认并上传'; $('#pcZoom').disabled = false; $('#pcStatus').textContent = '';
  $('#photoCropModal').style.display = 'flex'; syncNodeWorkspaceControls();
}
function bindPhotoCrop() {
  const img = $('#pcImg'), circle = $('#pcCircle'); let dragging = false;
  img.onload = pcLayout;
  circle.addEventListener('pointerdown', event => { if (pcState.binding?.busy) return; dragging = true; try { circle.setPointerCapture(event.pointerId); } catch (_) { /* optional */ } event.preventDefault(); });
  circle.addEventListener('pointermove', event => { if (!dragging || pcState.binding?.busy) return; const rect = img.getBoundingClientRect(); pcState.cx = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)); pcState.cy = Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height)); pcLayout(); });
  const stop = () => { dragging = false; }; circle.addEventListener('pointerup', stop); circle.addEventListener('pointercancel', stop); circle.addEventListener('lostpointercapture', stop);
  $('#pcZoom').oninput = event => { if (pcState.binding?.busy) return; pcState.r = Number(event.target.value) / 100; pcLayout(); };
  $('#pcClose').onclick = () => revokePhotoCrop();
  $('#pcConfirm').onclick = async () => {
    const binding = pcState.binding, account = pcState.account, crop = { cx: pcState.cx, cy: pcState.cy, r: pcState.r };
    const current = () => binding && !accountReadOnly() && pcState.binding === binding && isCurrentCase(binding.context) && binding.view === state.graphView && binding.revision === state.graphView.revision;
    if (!current()) {
      if (binding && pcState.binding === binding) { $('#pcStatus').textContent = '图谱已更新，请重新打开照片裁剪。'; $('#pcConfirm').disabled = true; }
      return;
    }
    if (binding.busy || (nodeWrites.size > 0) || window.FundsMainAccountsActions?.blocked(binding.context) || window.FundsAccountActions?.blocked(binding.context)) return;
    const operation = { kind: 'photo' }; binding.busy = true; nodeWrites.set(binding.key, operation);
    $('#pcClose').disabled = true; $('#pcConfirm').disabled = true; $('#pcConfirm').textContent = '正在上传…'; $('#pcZoom').disabled = true;
    $('#photoCropModal').setAttribute('aria-busy', 'true'); $('#pcStatus').textContent = '正在上传照片…'; syncNodeWorkspaceControls();
    try {
      let file = pcState.file;
      if (!file) { const response = await fetch(`/api/account-photos/orig?case_id=${binding.context.caseId}&account=${encodeURIComponent(account)}`); if (!current()) return; if (!response.ok) throw new Error('无现有照片原图'); file = await response.blob(); if (!current()) return; }
      const data = new FormData(); data.append('file', file, file.name || 'photo.png'); data.append('case_id', binding.context.caseId); data.append('account', account);
      data.append('crop_cx', crop.cx.toFixed(4)); data.append('crop_cy', crop.cy.toFixed(4)); data.append('crop_r', crop.r.toFixed(4));
      const response = await fetch('/api/account-photos/set', { method: 'POST', body: data });
      if (!current()) return;
      const result = await response.json(); if (!current()) return; if (!response.ok) throw new Error(result.detail || '上传失败');
      const draft = nodeDrafts.get(binding.key); if (draft) draft.status = '照片已更新';
      revokePhotoCrop(true); state.forceRebuild = true; await loadGraph(true, binding.context);
    } catch (error) { if (current()) $('#pcStatus').textContent = '上传未完成：' + String(error.message || error).slice(0, 200); }
    finally {
      if (nodeWrites.get(binding.key) === operation) nodeWrites.delete(binding.key);
      if (pcState.binding === binding) {
        binding.busy = false; $('#pcClose').disabled = false; $('#pcConfirm').textContent = '确认并上传';
        $('#pcConfirm').disabled = !current(); $('#pcZoom').disabled = !current();
        $('#photoCropModal').setAttribute('aria-busy', 'false');
        if (!current()) $('#pcStatus').textContent = '图谱已更新，请重新打开照片裁剪。';
      }
      syncNodeWorkspaceControls();
    }
  };
}

function edgeTraceCurrent(workspace) {
  return !!workspace && workspace === edgeTraceSelection && !workspace.closed
    && isCurrentCase(workspace.binding.context) && state.graph === workspace.binding.graph
    && state.graphView === workspace.binding.view && state.graphView.revision === workspace.binding.revision
    && state.graphView.edgeItems.get(workspace.key) === workspace.item;
}
function closeEdgeTraceDialog(restoreFocus = true) {
  const workspace = edgeTraceSelection;
  if (!workspace) return;
  const owned = edgeTraceCurrent(workspace);
  edgeTraceSelection = null; workspace.closed = true; workspace.abort?.abort();
  workspace.scroll?.destroy();
  workspace.selected.clear(); workspace.boxes = [];
  workspace.dialog.close(); workspace.dialog.remove();
  if (restoreFocus && owned) $('#graphContainer').focus?.({ preventScroll: true });
}
function syncEdgeTraceDialog(workspace) {
  if (!edgeTraceCurrent(workspace)) return;
  const busy = workspace.phase === 'loading' || workspace.phase === 'tracking';
  workspace.dialog.setAttribute('aria-busy', String(busy));
  workspace.cancel.disabled = workspace.phase === 'tracking';
  workspace.submit.disabled = workspace.phase !== 'ready' || !workspace.selected.size;
  workspace.submit.textContent = workspace.phase === 'tracking' ? '正在追踪…' : `追踪所选${workspace.direction === 'source' ? '来源' : '去向'}`;
  workspace.prev.disabled = busy || workspace.page <= 1;
  workspace.next.disabled = busy || workspace.page * 50 >= workspace.total;
  workspace.retry.hidden = workspace.phase !== 'error';
  const observations = new Set([...workspace.selected.values()].flat()).size;
  workspace.count.textContent = `已选 ${workspace.selected.size} 笔流水${observations > workspace.selected.size ? ` · ${observations} 条账簿记录` : ''}`;
  workspace.pageInfo.textContent = `第 ${workspace.page} / ${Math.max(1, Math.ceil(workspace.total / 50))} 页`;
  for (const box of workspace.boxes) box.disabled = workspace.phase !== 'ready' || box.traceUnavailable;
}
function renderEdgeTraceRows(workspace, rows) {
  if (!edgeTraceCurrent(workspace)) return;
  const rendered = [], boxes = [];
  for (const row of rows) {
    const ids = [...new Set(flowObservationIds(row).map(String))];
    if (!ids.length || ids.some(id => !workspace.allowed.has(id))) throw new Error('流水响应不属于当前关系，请关闭后重新打开。');
    const key = ids.slice().sort().join(','), tr = document.createElement('tr');
    const cell = document.createElement('td'), box = document.createElement('input');
    box.type = 'checkbox'; box.checked = workspace.selected.has(key); box.traceUnavailable = !!row.source_ledger;
    box.setAttribute('aria-label', `选择流水 ${fmtTradeTime(row)}，${row.payer_name || row.payer_display_account || row.payer_account || '付款方'}至${row.payee_name || row.payee_display_account || row.payee_account || '收款方'}`);
    box.onchange = () => {
      if (!edgeTraceCurrent(workspace) || workspace.phase !== 'ready' || box.traceUnavailable) return;
      if (box.checked) workspace.selected.set(key, ids); else workspace.selected.delete(key);
      syncEdgeTraceDialog(workspace);
    };
    cell.appendChild(box); tr.appendChild(cell);
    const cells = [
      esc(fmtTradeTime(row)),
      `${esc(row.payer_name || '未提供户名')}<span class="mono">${esc(row.payer_display_account || row.payer_account || '—')}</span>`,
      `${esc(row.payee_name || '未提供户名')}<span class="mono">${esc(row.payee_display_account || row.payee_account || '—')}</span>`,
      moneyHtml(row.amount, row.currency),
      esc(flowSummary(row) || '—') + (row.source_ledger ? '<span class="source-ledger-note">来源记账资金影响未确定或已抵销，不能追踪资金。</span>' : ''),
    ];
    for (const [index, html] of cells.entries()) {
      const td = document.createElement('td'); td.innerHTML = html;
      if (index === 3) td.className = 'amt';
      tr.appendChild(td);
    }
    tr.onclick = event => {
      if (event.target?.closest?.('input,button,a') || box.disabled || window.getSelection?.()?.toString()) return;
      box.checked = !box.checked; box.onchange();
    };
    boxes.push(box); rendered.push(tr);
  }
  workspace.boxes = boxes; workspace.tbody.replaceChildren(...rendered);
  workspace.scroll?.sync();
  if (!rows.length) workspace.status.textContent = '当前关系没有可选的流水。';
}
async function loadEdgeTraceRows(workspace, page) {
  if (!edgeTraceCurrent(workspace) || workspace.phase === 'tracking') return;
  workspace.abort?.abort(); workspace.abort = new AbortController();
  const sequence = ++workspace.sequence;
  workspace.page = page; workspace.phase = 'loading'; workspace.status.textContent = '正在读取当前关系的流水…';
  workspace.tbody.replaceChildren(); workspace.boxes = []; syncEdgeTraceDialog(workspace);
  try {
    const data = await api('/api/flows/by-ids', { method: 'POST', signal: workspace.abort.signal,
      ...jsonOpts({ case_id: workspace.binding.context.caseId, canvas_id: workspace.binding.context.canvasId || 0,
        flow_ids: workspace.ids, page, size: 50 }) });
    if (!edgeTraceCurrent(workspace) || sequence !== workspace.sequence) return;
    if (!Array.isArray(data.rows) || !Number.isSafeInteger(data.total) || data.total < 0) throw new Error('流水响应不完整，请重试。');
    if (workspace.analysisRevision && workspace.analysisRevision !== data.analysis_revision) {
      workspace.selected.clear(); throw new Error('案件数据已更新，请关闭后重新打开追踪。');
    }
    workspace.analysisRevision = data.analysis_revision;
    workspace.total = data.total; workspace.status.textContent = '';
    renderEdgeTraceRows(workspace, data.rows); workspace.phase = 'ready'; syncEdgeTraceDialog(workspace);
  } catch (error) {
    if (!edgeTraceCurrent(workspace) || sequence !== workspace.sequence) return;
    workspace.phase = 'error'; workspace.status.textContent = String(error.message || '读取失败，请重试。').slice(0, 240);
    workspace.tbody.replaceChildren(); workspace.boxes = []; syncEdgeTraceDialog(workspace);
  }
}
async function traceEdgeDirection(item, direction) {
  if (!['source', 'target'].includes(direction) || !item || item.destroyed || state.graphLoading || layoutJob
    || state.graphView.exportDepth || state.graphSelection?.status?.().dragging
    || window.FundsCanvasEditor?.history.status().busy) return false;
  const model = item.getModel(), data = model.data || model, key = edgeKey(model);
  if (state.graphView.edgeItems.get(key) !== item) return false;
  if (data.kind === 'source_ledger') {
    toast('来源记账的资金影响尚未确定或已抵销，不能据此追踪资金来源／去向。', 'warn'); return false;
  }
  const ids = [...new Set((data.ids || model.ids || []).map(String))];
  if (!ids.length || ids.some(id => !/^[1-9]\d*$/.test(id))) {
    toast('当前关系没有可追踪的原始流水。', 'warn'); return false;
  }
  const binding = { context: caseContext(), graph: state.graph, view: state.graphView, revision: state.graphView.revision };
  const x = Math.max(1, Math.min(50, Math.floor(Number($('#bulkX').value) || 5)));
  closeEdgeTraceDialog(false);
  if (ids.length === 1) return window.FundsCanvasEditor?.traceAnchors(ids, { direction, x, binding }) ?? false;
  const dialog = document.createElement('dialog'); dialog.className = 'modal trace-anchor-modal';
  const partyLabel = account => {
    const node = state.lastGraph.nodes.find(node => String(node.account ?? node.id) === String(account));
    return [node?.name, node?.display_account || node?.account_number || String(account)].filter(Boolean).join(' · ');
  };
  dialog.setAttribute('aria-labelledby', 'traceAnchorTitle'); dialog.setAttribute('aria-describedby', 'traceAnchorHelp');
  dialog.innerHTML = `<section class="modal-box trace-anchor-dialog"><h3 id="traceAnchorTitle">选择本次追踪${direction === 'source' ? '来源' : '去向'}的锚点流水</h3>
    <p id="traceAnchorHelp">${direction === 'source' ? '按每笔付款方此前转入' : '按每笔收款方此后转出'}的流水延伸，最近 ${x} 笔。以本方账本、同币种和可靠先后为依据；同笔交易的多份账簿记录会一起提交。</p>
    <p class="trace-anchor-parties">${esc(partyLabel(model.source))} → ${esc(partyLabel(model.target))}</p>
    <div id="traceAnchorScroll" class="trace-anchor-table-scroll" tabindex="0" role="region" aria-label="当前关系的锚点流水，可水平滚动"><table class="tbl"><thead><tr><th scope="col"><span class="sr-only">选择</span></th><th scope="col">交易时间</th><th scope="col">付款方</th><th scope="col">收款方</th><th scope="col">金额</th><th scope="col">摘要</th></tr></thead><tbody></tbody></table></div>
    <div class="flow-horizontal-scroll trace-anchor-horizontal-scroll" role="group" aria-label="锚点流水表格水平滚动"><button class="btn small" type="button" data-trace-left aria-label="锚点流水向左滚动"><img class="ui-icon" src="/static/ui-icons/chevron-left.svg" alt=""></button><input data-trace-position type="range" min="0" max="0" value="0" step="1" disabled aria-label="锚点流水水平位置" aria-controls="traceAnchorScroll"><button class="btn small" type="button" data-trace-right aria-label="锚点流水向右滚动"><img class="ui-icon" src="/static/ui-icons/chevron-right.svg" alt=""></button></div>
    <p data-trace-status role="status"></p><div class="trace-anchor-pages"><button class="btn" type="button" data-trace-prev>上一页</button><span data-trace-page></span><button class="btn" type="button" data-trace-next>下一页</button><button class="btn" type="button" data-trace-retry hidden>重新读取</button></div>
    <div class="trace-anchor-actions"><span data-trace-count></span><button class="btn" type="button" data-trace-cancel>取消</button><button class="btn primary" type="button" data-trace-submit>追踪所选${direction === 'source' ? '来源' : '去向'}</button></div></section>`;
  const workspace = edgeTraceSelection = { dialog, binding, item, key, ids, allowed: new Set(ids), direction, x,
    sequence: 0, page: 1, total: 0, phase: 'loading', selected: new Map(), boxes: [], closed: false,
    tbody: dialog.querySelector('tbody'), status: dialog.querySelector('[data-trace-status]'),
    prev: dialog.querySelector('[data-trace-prev]'), next: dialog.querySelector('[data-trace-next]'),
    pageInfo: dialog.querySelector('[data-trace-page]'), retry: dialog.querySelector('[data-trace-retry]'),
    count: dialog.querySelector('[data-trace-count]'), cancel: dialog.querySelector('[data-trace-cancel]'),
    submit: dialog.querySelector('[data-trace-submit]') };
  workspace.cancel.onclick = () => { if (workspace.phase !== 'tracking') closeEdgeTraceDialog(); };
  workspace.prev.onclick = () => { if (!workspace.prev.disabled) void loadEdgeTraceRows(workspace, workspace.page - 1); };
  workspace.next.onclick = () => { if (!workspace.next.disabled) void loadEdgeTraceRows(workspace, workspace.page + 1); };
  workspace.retry.onclick = () => { if (workspace.phase === 'error') void loadEdgeTraceRows(workspace, workspace.page); };
  workspace.submit.onclick = async () => {
    if (!edgeTraceCurrent(workspace) || workspace.phase !== 'ready' || !workspace.selected.size) return false;
    const selected = [...new Set([...workspace.selected.values()].flat())];
    workspace.phase = 'tracking'; workspace.status.textContent = '正在追踪，请稍候…'; syncEdgeTraceDialog(workspace);
    const result = await window.FundsCanvasEditor.traceAnchors(selected, { direction, x, binding });
    if (!edgeTraceCurrent(workspace)) return result;
    if (result) closeEdgeTraceDialog();
    else { workspace.phase = 'ready'; workspace.status.textContent = '本次追踪未完成，请核对提示后重试。'; syncEdgeTraceDialog(workspace); }
    return result;
  };
  dialog.addEventListener('cancel', event => { event.preventDefault(); if (workspace.phase !== 'tracking') closeEdgeTraceDialog(); });
  dialog.addEventListener('close', () => { if (edgeTraceSelection === workspace) closeEdgeTraceDialog(); });
  dialog.onclick = event => { if (event.target === dialog && workspace.phase !== 'tracking') closeEdgeTraceDialog(); };
  document.body.appendChild(dialog); dialog.style.display = 'flex'; dialog.showModal(); workspace.cancel.focus();
  workspace.scroll = bindTableHorizontalScroll({ viewport: dialog.querySelector('.trace-anchor-table-scroll'),
    range: dialog.querySelector('[data-trace-position]'), left: dialog.querySelector('[data-trace-left]'),
    right: dialog.querySelector('[data-trace-right]'), table: dialog.querySelector('table') });
  await loadEdgeTraceRows(workspace, 1); return true;
}

function edgeWorkspaceIsCurrent(workspace) {
  return !!workspace && workspace === edgeWorkspace && !workspace.closed
    && workspace.sequence === drawerSequence && isCurrentCase(workspace.context)
    && workspace.view === state.graphView && workspace.revision === state.graphView.revision
    && workspace.analysis === state.lastGraph.analysis_revision && workspace.membership === state.lastGraph.membership_digest
    && $('#drawer').classList.contains('open');
}

function closeEdgeMenu(restoreFocus = false) {
  const menu = edgeWorkspace?.menu;
  const element = $('#edgeMenu');
  if (element) element.hidden = true;
  if (edgeWorkspace) edgeWorkspace.menu = null;
  if (menu?.trigger?.isConnected) {
    menu.trigger.setAttribute('aria-expanded', 'false');
    if (restoreFocus && !menu.trigger.disabled) menu.trigger.focus();
  }
}

// Keep only the last explicit close position for a graph. Every open still reads a fresh page.
const edgePositions = new WeakMap();
function rememberEdgePosition(w) {
  if (!edgeWorkspaceIsCurrent(w) || w.phase !== 'ready') return;
  const table = $('#edgeTableScroll');
  edgePositions.set(w.view, {context: w.context, revision: w.revision, key: w.key,
    analysis: w.analysis, membership: w.membership, ids: w.ids.join(','), page: w.page,
    top: table.scrollTop, left: table.scrollLeft, drawer: $('#drawerBody').scrollTop});
}

function disposeEdgeWorkspace() {
  closeEdgeMenu(false);
  if (edgeWorkspace) { edgeWorkspace.closed = true; edgeWorkspace.scroll?.destroy(); }
  edgeWorkspace = null;
}

function syncEdgeWorkspaceControls(workspace) {
  if (!edgeWorkspaceIsCurrent(workspace)) return;
  const busy = workspace.phase === 'loading' || workspace.phase === 'removing';
  $('#drawer').setAttribute('aria-busy', String(busy));
  $('#edgePrev').hidden = $('#edgeNext').hidden = workspace.total <= 500;
  $$('#edgeTbody button').forEach(button => { button.disabled = workspace.phase !== 'ready'; });
  $('#edgePrev').disabled = workspace.phase !== 'ready' || workspace.page <= 1;
  $('#edgeNext').disabled = workspace.phase !== 'ready' || workspace.page * 500 >= workspace.total;
  const review = $('#edgeReview');
  if (review) review.disabled = workspace.phase !== 'ready' || !workspace.ids.length;
  if ($('#edgeRemove')) $('#edgeRemove').disabled = workspace.phase !== 'ready';
  workspace.scroll?.sync();
}

/* Listing order shared with the Excel export: zoned rows by UTC instant, then
 * unqualified rows by source wall clock, then undated rows. The displayed
 * source text and the device time zone are never sort keys, and the two
 * clocks are not interleaved because their relative order is unknown. */
function flowTimeOrder(a, b) {
  const key = flow => {
    const zoned = flow.trade_time_utc != null && flow.trade_time_utc !== '';
    const value = zoned ? flow.trade_time_utc : flow.trade_time_wall ?? flow.trade_time;
    if (value == null || value === '') return [2, ''];
    const [clock, fraction = ''] = String(value).replace('T', ' ').replace(/Z$/, '').split('.');
    return [zoned ? 0 : 1, `${clock.length === 16 ? clock + ':00' : clock}.${fraction.padEnd(6, '0')}`];
  };
  const [domainA, clockA] = key(a), [domainB, clockB] = key(b);
  if (domainA !== domainB) return domainA - domainB;
  if (clockA !== clockB) return clockA < clockB ? -1 : 1;
  // Equal clocks: by ID as the workbook orders them, without Number (IDs exceed 2**53).
  const idA = String(a.id), idB = String(b.id);
  return idA.length - idB.length || (idA < idB ? -1 : idA > idB ? 1 : 0);
}

function renderEdgeRows(workspace) {
  if (!edgeWorkspaceIsCurrent(workspace)) return;
  if (workspace.data.source_ledger?.count > 0) {
    const counts = `${fmtCount(workspace.total)} 条（含 ${fmtCount(workspace.data.source_ledger.count)} 条来源观察）`;
    $('#edgeSourceCounts').textContent = counts;
    $('#edgeLedgerCount').textContent = counts;
  }
  const questions = new Set((workspace.data.direction_question?.ids || []).map(String));
  $('#edgeTbody').innerHTML = workspace.rows.length ? workspace.rows.map(flow => {
    const [date, ...clock] = fmtTradeTime(flow).split(' ');
    const note = mirrorRowNote(flow);
    const pending = flow.undecided || (flow.observation_ids || [flow.id]).some(id => questions.has(String(id)));
    // When the relation's rows report different names, each row states its own.
    const names = [workspace.data.source_names?.length > 1 && `付款户名 ${flow.payer_name || '未提供'}`,
      workspace.data.target_names?.length > 1 && `收款户名 ${flow.payee_name || '未提供'}`].filter(Boolean).join(' · ');
    const id = esc(flow.id), count = flow.observation_ids?.length;
    return `<tr data-flow-id="${id}"${foldedRow(flow) ? ' class="mirror-folded"' : ''}>
      <td class="edge-time"><time>${esc(date || '—')}<span>${esc(clock.join(' '))}</span></time></td>
      <td class="amt">${moneyHtml(flow.amount, flow.currency)}</td>
      <td class="edge-summary">${pending ? '<strong>待核</strong> ' : ''}${names ? `<span class="edge-row-names">${esc(names)}</span>` : ''}<span>${esc(flowSummary(flow) || '—')}</span>
        ${note ? `<span class="edge-row-names">${esc(note.slice(1))}</span>` : ''}</td>
      <td class="edge-row-actions"><div class="edge-actions">
        <button type="button" class="btn small edge-original" data-id="${id}" aria-haspopup="dialog" aria-label="展开核对流水 ${id} 的原行${count > 1 ? `，${count} 条观察` : ''}"><img class="ui-icon" src="/static/ui-icons/list.svg" alt="">展开核对${count > 1 ? `（${count} 条）` : ''}</button>
        <button type="button" class="btn edge-context" data-id="${id}" aria-label="查看流水 ${id} 的前后流水">前后流水</button>
        <button type="button" class="btn edge-more" data-id="${id}" aria-haspopup="menu" aria-controls="edgeMenu" aria-expanded="false" aria-label="流水 ${id} 操作"><img class="ui-icon" src="/static/ui-icons/dots.svg" alt=""></button></div></td></tr>`;
  }).join('') : '<tr><td colspan="4" class="edge-empty">该流向暂无已追踪流水</td></tr>';
  $('#edgeDisplayed').textContent = `第 ${workspace.page} / ${Math.ceil(workspace.total / 500) || 1} 页 · 本页 ${fmtCount(workspace.rows.length)} / ${fmtCount(workspace.total)} 条记录`;
  syncEdgeWorkspaceControls(workspace);
}

async function loadEdgeWorkspace(workspace = edgeWorkspace, page = workspace?.page) {
  if (!edgeWorkspaceIsCurrent(workspace) || workspace.phase === 'removing') return;
  const request = ++workspace.readSequence;
  workspace.page = page;
  $('#edgeDisplayed').focus({preventScroll: true});
  $('#edgeTableScroll').scrollTop = 0;
  closeEdgeMenu(false); workspace.phase = 'loading'; workspace.rows = [];
  $('#edgeStatus').textContent = '';
  $('#edgeDisplayed').textContent = '正在读取流水…';
  $('#edgeTbody').innerHTML = '<tr><td colspan="4" class="edge-empty">正在读取流水…</td></tr>';
  syncEdgeWorkspaceControls(workspace);
  try {
    const { caseId, canvasId } = workspace.context;
    const allowed = new Set(workspace.ids.map(String));
    if (!allowed.size || [...allowed].some(id => !/^[1-9]\d*$/.test(id))) throw new Error('当前关系没有有效流水');
    const params = {case_id:caseId, canvas_id:canvasId || 0, size:500, page};
    // Keep large ID sets out of request lines. The selection stays frozen and
    // the service validates tracking, revision and order before pagination.
    const result = allowed.size > 64 || [...allowed].some(value => value.length > 15)
      ? await api('/api/flows/edge-page', {method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({...params, flow_ids:[...allowed], analysis_revision:workspace.analysis,
            membership_digest:workspace.membership}), cache:'no-store'})
      : await api('/api/flows?' + new URLSearchParams({...params, tracked:1,
          ids:[...allowed].join(','), granularity:'events', edge_order:true}));
    if (!edgeWorkspaceIsCurrent(workspace) || request !== workspace.readSequence) return;
    if (result.case_id !== caseId || result.canvas_id !== (canvasId || 0) || result.page !== page
        || result.analysis_revision !== workspace.analysis || result.membership_digest !== workspace.membership
        || !Array.isArray(result.rows) || !Number.isSafeInteger(result.total) || result.total < 0
        || result.rows.some(row => (row.case_id != null && row.case_id !== caseId) || !allowed.has(String(row.id))
          || (row.observation_ids || []).some(id => !allowed.has(String(id))))) {
      throw new Error('流水范围已变化或响应不完整，请刷新图谱。');
    }
    workspace.rows = [...result.rows].sort(flowTimeOrder);
    workspace.total = result.total;
    workspace.phase = 'ready'; renderEdgeRows(workspace);
    const table = $('#edgeTableScroll'), resume = workspace.resume;
    if (resume && page === resume.page) {
      table.scrollTop = resume.top;
      table.scrollLeft = resume.left;
      $('#drawerBody').scrollTop = resume.drawer;
      workspace.scroll.sync();
    }
    workspace.resume = null;
    if (document.activeElement === $('#edgeDisplayed')) table.focus({preventScroll: true});
  } catch (error) {
    if (!edgeWorkspaceIsCurrent(workspace) || request !== workspace.readSequence) return;
    workspace.phase = 'error';
    $('#edgeTbody').innerHTML = '<tr><td colspan="4" class="edge-empty">流水暂时无法读取<button type="button" class="btn edge-retry">重新读取</button></td></tr>';
    $('#edgeStatus').textContent = String(error.message || '请求未完成').slice(0, 220);
    if (workspace.data.source_ledger?.count > 0) {
      $('#edgeSourceCounts').textContent = '未载入';
      $('#edgeLedgerCount').textContent = '未载入';
    }
    $('#edgeDisplayed').textContent = '流水未载入'; syncEdgeWorkspaceControls(workspace);
    $('#edgeTbody .edge-retry').disabled = false;
    if (document.activeElement === $('#edgeDisplayed')) $('#edgeTbody .edge-retry').focus();
  }
}

async function showEdgeDrawer(model, item) {
  disposeNodeWorkspace();
  for (const draft of nodeDrafts.values()) draft.focusIntent = null;
  disposeEdgeWorkspace(); selectItem(item);
  const view = state.graphView, data = model.data || model;
  const hasSource = data.source_ledger?.count > 0;
  const displayAccount = account => (state.lastGraph?.nodes || []).find(node => String(node.account) === String(account))?.display_account || account;
  const span = FundsTime.span(data, 'tmin', 'tmax') || '—';
  const amountBasis = data.source_observation_notice ? '<span>同笔待核，金额为所选原行合计</span>' : '';
  const totals = amountBasis + fundsTotal(data.funds, data.amount_totals, data.total, data.currencies?.[0])
    .split('\n').map(value => `<span>${esc(value)}</span>`).join('');
  const workspace = edgeWorkspace = { context: caseContext(), sequence: ++drawerSequence, view,
    revision: view.revision, key: edgeKey(model), data, ids: [...(model.ids || data.ids || [])],
    source: String(model.source), target: String(model.target),
    analysis: state.lastGraph.analysis_revision, membership: state.lastGraph.membership_digest,
    page: 1, rows: [], total: data.cnt || 0, readSequence: 0, phase: 'loading', menu: null, closed: false };
  $('#drawerTitle').textContent = data.kind === 'source_ledger' ? '来源记账关系' : '资金流向';
  $('#drawerContext').textContent = state.caseName || $('#caseSelect')?.selectedOptions?.[0]?.textContent || '';
  $('#drawerContext').hidden = false;
  $('#drawer').classList.remove('account-detail');
  $('#drawerBody').scrollTop = 0;
  $('#drawer').classList.add('edge-detail', 'open'); $('#drawer').inert = false;
  $('#drawer').setAttribute('aria-hidden', 'false');
  // Several reported names for one endpoint are a stated conflict; each row keeps its own name below.
  const edgePartyNames = names => names?.length > 1 ? `<span class="edge-party-names">所选流水报有 ${names.length} 个户名：${esc(names.join('、'))}；各笔户名见下方明细各行</span>` : '';
  const party = (side, role) => {
    const name = data[side + '_name'], account = displayAccount(data[side] || model[side]);
    return `<div><span>${data.kind === 'source_ledger' ? '来源标注' : ''}${role}</span>
      <b${name ? '' : ' class="mono"'}>${esc(name || account || '未提供账号')}</b>
      <span class="${name ? 'mono' : 'muted'}">${name ? esc(account || '未提供账号') : '未提供户名'}</span>
      ${edgePartyNames(data[side + '_names'])}</div>`;
  };
  $('#drawerBody').innerHTML = `<div class="edge-parties">${party('source', '付款方')}
    <span class="edge-route"><img class="ui-icon" src="/static/ui-icons/chevron-right.svg" alt="转至"></span>${party('target', '收款方')}</div>
    <dl class="edge-facts"><div class="edge-coverage"><dt>${hasSource ? '有效交易' : '已追踪'}</dt><dd>${esc(fundsCount(data.funds, data.cnt))}${data.funds?.observation_count > data.cnt ? `（来源 ${fmtCount(data.funds.observation_count)} 条）` : ''}</dd></div>${hasSource ? '<div><dt>可查明细</dt><dd id="edgeSourceCounts">正在读取…</dd></div>' : ''}
      <div class="edge-totals"><dt>金额合计</dt><dd>${totals}</dd></div>
      <div class="edge-span"><dt>时间跨度${data.tmin?.endsWith('Z') && data.tmax?.endsWith('Z') ? '（UTC）' : ''}</dt><dd>${esc(span)}</dd></div></dl>
    ${data.counted_elsewhere > 0 ? `<p class="source-ledger-note">${esc(countedElsewhereText(data))}</p>` : ''}
    ${data.source_ledger_label ? `<p class="source-ledger-note">${esc(data.source_ledger_label)}；关系沿用来源标注方向，不按负号反转。${data.kind === 'source_ledger' ? '端点的付款／收款角色依来源标注，不表示已证实资金转移。' : ''}</p>` : ''}
    <section class="edge-ledger" aria-labelledby="edgeLedgerTitle"><h3 id="edgeLedgerTitle">${hasSource ? '已追踪明细' : '已追踪流水'}<span${hasSource ? ' id="edgeLedgerCount"' : ''}>${hasSource ? '正在读取…' : esc(fundsCount(data.funds, data.cnt))}</span>
      ${hasSource ? '' : '<button type="button" class="btn small" id="edgeReview" disabled>追踪核对</button>'}</h3>
      <div class="edge-table-scroll" id="edgeTableScroll" tabindex="0" role="region" aria-label="资金流向已追踪流水，可水平滚动"><table class="tbl" id="edgeTable"><thead><tr><th scope="col">时间</th><th scope="col" class="amt">金额</th><th scope="col">摘要</th><th scope="col">操作</th></tr></thead><tbody id="edgeTbody"></tbody></table></div>
      <div class="flow-horizontal-scroll edge-horizontal-scroll" role="group" aria-label="资金流向表格水平滚动"><button class="btn small" id="edgeScrollLeft" type="button" aria-label="资金流向向左滚动"><img class="ui-icon" src="/static/ui-icons/chevron-left.svg" alt=""></button><input id="edgeHorizontalPosition" type="range" min="0" max="0" value="0" step="1" disabled aria-label="资金流向水平位置" aria-controls="edgeTableScroll"><button class="btn small" id="edgeScrollRight" type="button" aria-label="资金流向向右滚动"><img class="ui-icon" src="/static/ui-icons/chevron-right.svg" alt=""></button></div>
    </section><p class="workflow-status" id="edgeStatus" role="status" aria-live="polite"></p><footer class="edge-footer"><button type="button" class="btn" id="edgePrev"><img class="ui-icon" src="/static/ui-icons/chevron-left.svg" alt="">上一页</button>
      <span id="edgeDisplayed" role="status" tabindex="-1"></span><span>仅当前图谱</span>
      <button type="button" class="btn" id="edgeNext">下一页<img class="ui-icon" src="/static/ui-icons/chevron-right.svg" alt=""></button></footer>`;
  workspace.scroll = bindTableHorizontalScroll({ viewport: $('#edgeTableScroll'), range: $('#edgeHorizontalPosition'),
    left: $('#edgeScrollLeft'), right: $('#edgeScrollRight'), table: $('#edgeTable') });
  const saved = edgePositions.get(view);
  edgePositions.delete(view);
  if (saved && isCurrentCase(saved.context) && saved.key === workspace.key && saved.revision === view.revision
      && saved.analysis === workspace.analysis && saved.membership === workspace.membership
      && saved.ids === workspace.ids.join(',')) workspace.resume = saved;
  await loadEdgeWorkspace(workspace, workspace.resume?.page || 1);
}

/* Where an edge's records are counted when their payment is counted on
 * another edge (a same-side pair judged one across two edges): the canvas
 * label stays short, the side panel names the edge (4e3a1a2, low 3). */
function countedElsewhereText(data) {
  const places = (data.counted_on || []).map(edge => `${graphRelationText(edge.source, edge.target)}`);
  // The rule may have folded some of them (the payee's record, say): no "认定" here.
  return `本连线有 ${fmtCount(data.counted_elsewhere)} 条记录计入另一连线${
    places.map(place => `「${place}」`).join('、')}，此处不重复计。`;
}

function openEdgeMenu(trigger) {
  const workspace = edgeWorkspace;
  if (!edgeWorkspaceIsCurrent(workspace) || workspace.phase !== 'ready') return;
  const row = workspace.rows.find(flow => String(flow.id) === trigger.dataset.id);
  if (!row) return;
  const toggling = workspace.menu?.trigger === trigger; closeEdgeMenu(false);
  if (toggling) { trigger.focus(); return; }
  workspace.menu = { trigger, row };
  const menu = $('#edgeMenu'); menu.hidden = false; trigger.setAttribute('aria-expanded', 'true');
  const bounds = trigger.getBoundingClientRect(), box = menu.getBoundingClientRect(), pane = $('#drawer').getBoundingClientRect();
  menu.style.left = `${Math.max(8, Math.min(pane.width - box.width - 8, bounds.right - pane.left - box.width))}px`;
  const below = bounds.bottom - pane.top + 6;
  menu.style.top = `${Math.max(8, Math.min(pane.height - box.height - 8, below + box.height > pane.height ? bounds.top - pane.top - box.height - 6 : below))}px`;
  $('#edgeRemove').focus();
}

async function removeEdgeFlow() {
  const workspace = edgeWorkspace, flow = workspace?.menu?.row;
  if (!flow || !edgeWorkspaceIsCurrent(workspace) || workspace.phase !== 'ready') return;
  closeEdgeMenu(true); workspace.phase = 'removing';
  $('#edgeStatus').textContent = '正在移出当前图谱…'; syncEdgeWorkspaceControls(workspace);
  try {
    const result = await untrackFlows(flowObservationIds(flow));
    if (!edgeWorkspaceIsCurrent(workspace)) return;
    if (result === true) {
      const item = state.graphView.edgeItems.get(workspace.key);
      if (item && !item.destroyed) await showEdgeDrawer(item.getModel(), item);
      else closeDrawer(false);
    } else $('#edgeStatus').textContent = '本次未移出图谱，流水仍保留。';
  } catch (error) {
    if (edgeWorkspaceIsCurrent(workspace)) $('#edgeStatus').textContent = '移出未完成：' + String(error.message || error).slice(0, 220);
  } finally {
    if (edgeWorkspaceIsCurrent(workspace)) { workspace.phase = 'ready'; syncEdgeWorkspaceControls(workspace); }
  }
}

// A relation to review, as the view draws it: its records both ways, and those among them whose payment
// the drawing counts on another relation.
function drawnRelation(view, source, target) {
  const drawn = view.index?.edgeByKey, there = drawn?.get(edgeKey({ source, target }));
  if (!there) return null;
  const reversed = source !== target ? drawn.get(edgeKey({ source: target, target: source })) : null;
  const back = reversed?.kind !== 'source_ledger' ? reversed : null;
  return { view, revision: view.revision, source, target, forward_ids: (there.ids || []).map(String), reverse_ids: (back?.ids || []).map(String),
    elsewhere_ids: [there, back].flatMap(edge => edge?.elsewhere_ids || []).map(String),
    analysis_revision: state.lastGraph.analysis_revision, membership_digest: state.lastGraph.membership_digest };
}

function bindEdgeWorkspaceUI() {
  $('#btnCloseDrawer').addEventListener('click', () => rememberEdgePosition(edgeWorkspace), true);
  $('#edgeRemove').onclick = () => { void removeEdgeFlow(); };
  $('#drawerBody').addEventListener('click', event => {
    const button = event.target.closest?.('button');
    const workspace = edgeWorkspace;
    if (!button || button.disabled || !edgeWorkspaceIsCurrent(workspace)) return;
    if (button.classList.contains('edge-retry')) { void loadEdgeWorkspace(workspace); return; }
    if (button.id === 'edgeRemove') { void removeEdgeFlow(); return; }
    if (workspace.phase !== 'ready') return;
    if (button.id === 'edgePrev' || button.id === 'edgeNext') {
      void loadEdgeWorkspace(workspace, workspace.page + (button.id === 'edgePrev' ? -1 : 1)); return;
    }
    if (button.classList.contains('edge-original')) {
      const flow = workspace.rows.find(row => String(row.id) === button.dataset.id);
      if (flow) showOriginalRows(button, [flow.id, ...(flow.observation_ids || [])], workspace);
      return;
    }
    if (button.id === 'edgeReview') {
      const edge = drawnRelation(workspace.view, workspace.source, workspace.target);
      if (!edge) return;
      if (edge.forward_ids.length > 1024 || edge.reverse_ids.length > 1024) {
        toast('该关系超过单次核对上限，请先缩小画布筛选范围。', 'warn');
        return;
      }
      closeEdgeMenu(false);
      void openContext(null, edge);
      return;
    }
    if (button.classList.contains('edge-more')) openEdgeMenu(button);
    else if (button.classList.contains('edge-context')) {
      const flow = workspace.rows.find(row => String(row.id) === button.dataset.id);
      if (flow) { closeEdgeMenu(false); void openContext(flow.id); }
    }
  });
  $('#drawer').addEventListener('keydown', event => {
    if (!edgeWorkspace?.menu) return;
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); closeEdgeMenu(true); }
    else if (event.key === 'Tab') closeEdgeMenu(true);
    else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) { event.preventDefault(); $('#edgeRemove').focus(); }
  }, true);
  document.addEventListener('pointerdown', event => {
    const menu = edgeWorkspace?.menu;
    if (menu && !$('#edgeMenu').contains(event.target) && !menu.trigger.contains(event.target)) closeEdgeMenu(false);
  });
  document.addEventListener('focusin', event => {
    const menu = edgeWorkspace?.menu;
    if (menu && !$('#edgeMenu').contains(event.target) && !menu.trigger.contains(event.target)) closeEdgeMenu(false);
  });
  $('#drawerBody').addEventListener('scroll', () => closeEdgeMenu(false), { capture: true, passive: true });
  window.addEventListener('resize', () => closeEdgeMenu(false));
}

/* ---------------- 交易上下文与追踪核对 ---------------- */
let contextTableScroll = null;
const contextColumns = 14;

function contextIsCurrent(request, context) {
  return !!request && state.ctx === request && !request.closed && isCurrentCase(context)
    && !state.screenFailed && !state.firstScreen
    && (!request.data || (request.load?.revision === state.lastGraph?.analysis_revision
      && request.load?.membership === state.lastGraph?.membership_digest))
    && $('#ctxModal').style.display !== 'none';
}

function contextEdgeIsCurrent(request) {
  const edge = request.edge;
  return !edge || (edge.view === state.graphView && edge.revision === state.graphView.revision
    && edge.analysis_revision === state.lastGraph.analysis_revision && edge.membership_digest === state.lastGraph.membership_digest);
}

function contextQuery(context) {
  return `case_id=${encodeURIComponent(context.caseId)}&canvas_id=${encodeURIComponent(context.canvasId || 0)}`;
}

function revokeContext(context, token) {
  if (!context || !token) return;
  void fetch('/api/context/review?' + contextQuery(context), {
    method: 'DELETE', headers: { 'X-FundsTrace-Review': token }, keepalive: true,
  }).catch(() => { /* A lost revocation cannot admit a queued write from this view. */ });
}

/* ---------------- 同笔待裁判（工单 P0-2，P0-3 调整） ----------------
 * Groups of two-ledger records that may be one transfer count as recorded
 * until judged; the canvas marks their edges with a small dot. Only clicking
 * 流向追踪 (tracking sources/destinations) or the dot asks for a judgment, for
 * the groups those records touch. Opening a case or canvas, a time window and
 * adding rows (the trace review modal's 同笔 column already lists them) never
 * ask. State stays in memory per case, canvas and binding generation.
 */
const mirrorJudgment = { binding: null, dismissed: new Set(), queue: [], current: null, round: [], decided: new Set(), waiting: false, anchors: new Map() };

/* Edges of this display that show an undecided group (counted as recorded
 * until judged): an open pair of the group (adjacent, not yet answered) whole
 * on the edge, whether or not the group has a suggested pair (a group whose
 * every pair contradicts has none, open PR review 6). A pair the user already
 * told apart marks nothing, even beside a member whose own pair is open but
 * off this edge (second recheck, item 4). Each hit names the group and the
 * row the modal opens at: a suggested pair whole on the edge and still open,
 * else the payer of the first open pair shown. A window showing one side
 * only has no dot. A group listed without open pairs (past the server's
 * limit) is marked by a member of each side on the edge. An open pair whose
 * two records sit on two edges (a counterparty's card on one ledger, its
 * owner's account on the other, linked by name only: F34) marks both, each
 * opening at its own record. */
function mirrorDotEdgeHits(edges, pending, nodes) {
  const groups = [], hits = new Map();
  for (const group of pending || []) {
    if (group?.group_key == null) continue;
    const payers = new Set((group.payer_ids || []).map(String)), payees = new Set((group.payee_ids || []).map(String));
    if (!payers.size || !payees.size) continue;
    const pairs = (group.facts?.pairs || []).filter(pair => pair?.kept != null && pair?.folded != null)
      .map(pair => [String(pair.kept), String(pair.folded)]);
    const open = Array.isArray(group.open_pairs) ? group.open_pairs.map(pair => pair.map(String)) : null;
    groups.push({ group_key: group.group_key, payers, payees, pairs, open });
  }
  if (!groups.length) return hits;
  const drawn = mirrorDrawnIds(edges, nodes);
  for (const edge of edges || []) {
    if (!edge || edge.kind === 'source_ledger') continue;
    const ids = (edge.ids || []).map(String), shown = new Set(ids), found = [];
    for (const group of groups) {
      const whole = ([left, right]) => shown.has(left) && shown.has(right);
      const open = group.open ? group.open.filter(whole) : null;
      const across = open && !open.length
        ? group.open.find(pair => pair.some(id => shown.has(id)) && pair.every(id => drawn.has(id))) : null;
      if (across) {
        found.push({ group_key: group.group_key, anchor: across.find(id => shown.has(id)) });
        continue;
      }
      const payer = open ? open[0]?.[0] : ids.find(id => group.payers.has(id));
      if (payer == null || !open && !ids.some(id => group.payees.has(id))) continue;
      const pair = group.pairs.find(item => whole(item)
        && (!open || open.some(([left, right]) => item.includes(left) && item.includes(right))));
      found.push({ group_key: group.group_key, anchor: pair ? pair[0] : payer });
    }
    if (found.length) hits.set(edgeKey(edge), found);
  }
  return hits;
}

/* Edges holding a record of an open same-side pair (rows of one ledger side
 * no rule proves one payment or two, counted as recorded until judged) whose
 * other record is on the canvas too: on the same edge, or on another one, as
 * when one record's endpoints resolve to typed entities and the other's stay
 * raw accounts (final review of d95b76e, mid 1). Every such edge carries the
 * dot, so the pair is never shown across two edges without one. A group
 * listed without pairs (oversized) is marked on each edge holding one of its
 * records when two of them are on the canvas. Each hit opens the trace
 * review at the pair's record on that edge (the first of the pair when both
 * are). A pair whose other record is off the canvas marks nothing; the
 * review names where that record is. */
function sameSideDotEdgeHits(edges, pending, nodes) {
  const hits = new Map();
  const groups = (pending || []).filter(group => group?.group_key != null).map(group => ({
    group_key: group.group_key, members: new Set((group.member_ids || []).map(String)),
    open: Array.isArray(group.open_pairs) ? group.open_pairs.map(pair => pair.map(String)) : null,
  }));
  if (!groups.length) return hits;
  const edgesOf = new Map(), onLines = subtotalRecords(nodes);
  for (const edge of edges || []) {
    if (!edge || edge.kind === 'source_ledger') continue;
    for (const id of (edge.ids || []).map(String)) {
      if (!edgesOf.has(id)) edgesOf.set(id, []);
      edgesOf.get(id).push(edgeKey(edge));
    }
  }
  const mark = (key, group, anchor) => {
    const found = hits.get(key) || [];
    if (!found.some(hit => hit.group_key === group.group_key)) found.push({ group_key: group.group_key, anchor, kind: 'same_side' });
    hits.set(key, found);
  };
  for (const group of groups) {
    if (group.open) {
      for (const [left, right] of group.open) {
        const leftEdges = edgesOf.get(left) || [], rightEdges = edgesOf.get(right) || [];
        if (!leftEdges.length && !onLines.has(left) || !rightEdges.length && !onLines.has(right)) continue;
        for (const key of leftEdges) mark(key, group, left);
        for (const key of rightEdges) mark(key, group, rightEdges.includes(key) && leftEdges.includes(key) ? left : right);
      }
    } else {
      const shown = [...group.members].filter(id => edgesOf.has(id) || onLines.has(id));
      if (shown.length < 2) continue;
      for (const id of shown) for (const key of edgesOf.get(id) || []) mark(key, group, id);
    }
  }
  return hits;
}

/* Relations holding a row whose registered question (which way it moved, whether
 * it moved at all) neither the rules nor the decision channel (2+1) answered,
 * counted or not: the yellow dot opens that row's detail, whose note names the
 * original cells and why, and takes the user's answer (``rowQuestionMarkup``). */
function directionQuestionDotHits(edges) {
  const hits = new Map();
  for (const edge of edges || []) {
    const found = [], ids = (edge?.direction_question?.ids || []).map(String);
    if (ids.length) found.push({ kind: 'direction_question', anchor: ids[0], ids });
    // A money relation holding a pair the strict reversal pairing refused:
    // both rows count by their proven directions; the dot opens why.
    const suspects = edge && edge.kind !== 'source_ledger' ? (edge.possible_reversal?.ids || []).map(String) : [];
    if (suspects.length) found.push({ kind: 'possible_reversal', anchor: suspects[0], ids: suspects });
    if (found.length) hits.set(edgeKey(edge), found);
  }
  return hits;
}

/* Anchors of a traced step the rule could not decide (F31): nothing was drawn
 * for that step, and the anchor's edge carries the dot, which opens the trace
 * review at the anchor. */
function traceDotEdgeHits(edges, pending) {
  const hits = new Map(), anchors = new Set((pending || []).map(item => String(item.anchor_id)));
  if (!anchors.size) return hits;
  for (const edge of edges || []) {
    if (!edge || edge.kind === 'source_ledger') continue;
    // The dot opens the first undecided step; every one of them keeps it blue while asked.
    const found = (edge.ids || []).map(String).filter(id => anchors.has(id));
    if (found.length) hits.set(edgeKey(edge), [{ anchor: found[0], kind: 'trace', ...(found.length > 1 ? { anchors: found } : {}) }]);
  }
  return hits;
}

async function openDirectionQuestion(id) {
  const loading = openContext(id), selection = state.ctx, load = selection?.load;
  await loading;
  if (selection === state.ctx && selection?.load === load && selection?.data?.review?.token && String(selection.flowId) === String(id))
    await openContextRecord(id, null);
}

// The records drawn: on an edge, or on their own account's subtotal line when they name no counterparty.
// Both are read off this drawing, so a time window or a hidden account takes its records away.
function mirrorDrawnIds(edges, nodes) {
  const drawn = subtotalRecords(nodes);
  for (const edge of edges || []) {
    if (edge && edge.kind !== 'source_ledger') for (const id of edge.ids || []) drawn.add(String(id));
  }
  return drawn;
}

// Records without a counterparty that stand in an open question, on the subtotal lines drawn.
function subtotalRecords(nodes) {
  return new Set((nodes || []).flatMap(node => (node.terminal_subtotals || []).flatMap(line => (line.pair_members || []).map(String))));
}

/* The same for records of one side no rule proves one payment or two: account -> label -> hits. The dot opens the
 * trace review at the record of that line. */
function sameSideDotNodeHits(nodes, edges, pending) {
  const drawn = mirrorDrawnIds(edges, nodes), marked = new Map(), asked = new Map();
  for (const group of pending || []) {
    if (group?.group_key == null) continue;
    const members = (group.member_ids || []).map(String).filter(id => drawn.has(id));
    const open = Array.isArray(group.open_pairs) ? group.open_pairs.map(pair => pair.map(String)).filter(pair => pair.every(id => drawn.has(id))).flat()
      : members.length > 1 ? members : [];
    for (const id of open) asked.set(id, group.group_key);
  }
  if (asked.size) for (const node of nodes || []) for (const line of node.terminal_subtotals || []) for (const id of (line.pair_members || []).map(String)) {
    if (!asked.has(id)) continue;
    const lines = marked.get(node.account) || new Map(), hits = lines.get(line.label) || [];
    if (!hits.some(hit => hit.group_key === asked.get(id))) hits.push({ group_key: asked.get(id), anchor: id, kind: 'same_side' });
    marked.set(node.account, lines.set(line.label, hits));
  }
  return marked;
}

function mergeNodeHits(first, second) {
  for (const [account, lines] of second) {
    const known = first.get(account) || new Map();
    for (const [label, hits] of lines) known.set(label, [...(known.get(label) || []), ...hits]);
    first.set(account, known);
  }
  return first;
}

/* An undecided same-pair group with a record that names no counterparty: that
 * record has no edge, so the dot sits on its account's subtotal line. As on an
 * edge, both records of an open pair must be drawn. Account -> label -> hits. */
function mirrorDotNodeHits(nodes, edges, pending) {
  const drawn = mirrorDrawnIds(edges, nodes), marked = new Map(), groups = new Map();
  for (const group of pending || []) {
    if (group?.group_key == null) continue;
    for (const id of [...(group.payer_ids || []), ...(group.payee_ids || [])]) groups.set(String(id), group);
  }
  for (const node of nodes || []) for (const line of node.terminal_subtotals || []) for (const id of (line.pair_members || []).map(String)) {
    const group = groups.get(id);
    if (!group) continue;
    const asked = Array.isArray(group.open_pairs)
      ? group.open_pairs.some(pair => pair.map(String).includes(id) && pair.every(member => drawn.has(String(member))))
      : [group.payer_ids, group.payee_ids].every(ids => (ids || []).some(member => drawn.has(String(member))));
    if (!asked) continue;
    const lines = marked.get(node.account) || new Map(), hits = lines.get(line.label) || [];
    if (!hits.some(hit => hit.group_key === group.group_key)) hits.push({ group_key: group.group_key, anchor: id });
    marked.set(node.account, lines.set(line.label, hits));
  }
  return marked;
}

/* A place in an original named in an Agent answer (canvas_flows `ftrow:`). Called in the Agent frame's capture phase:
 * the link is claimed before anything loads, and opens that record as the canvas itself does. */
function locateFlowRecord(caseId, event) {
  const link = event.target?.closest?.('a[href^="ftrow:"]');
  if (!link) return;
  event.preventDefault(); event.stopImmediatePropagation();
  const href = link.getAttribute('href');
  const [, id, reference] = /^ftrow:([1-9]\d{0,18})(?::([0-9a-f]{32}))?$/.exec(href) || [];
  if (!id || !event.isTrusted || event.button !== 0 || String(state.caseId) !== caseId) return;
  const context = caseContext();
  if (reference) {
    // Main's generation belongs to the live conversation, never to the Markdown.
    const frame = link.ownerDocument?.defaultView, panel = frame?.parent;
    if (!frame || event.currentTarget !== frame || !(event instanceof frame.MouseEvent)
        || panel.frameElement?.parentElement !== document.getElementById('agentPreviewDock')) return;
    const session = panel.FundsLiveQuery?.()?.id;
    const generation = session && panel.FundsQueryGeneration?.(frame, session);
    const label = link.textContent;
    const current = () => link.isConnected && link.ownerDocument.defaultView === frame && isCurrentCase(context)
      && link.getAttribute('href') === href && link.textContent === label
      && link.closest('[data-conversation-variant="main"]')?.dataset.conversationSession === session
      && panel.FundsQueryGeneration?.(frame, session) === generation;
    if (!Number.isSafeInteger(generation) || generation < 1 || !current() || state.screenFailed ||
        state.graphLoading || state.firstScreen || window.FundsInvestigation?.projectionReady?.() === false) {
      toast('这条原件引用暂不可用，请在当前画布重新查证。', 'warn');
      return;
    }
    return showOriginalRows(link, [id], null, {binding:{session_id:session, generation, reference}, label, current});
  }
  openDirectionQuestion(id).then(() => String(state.ctx?.flowId) === id && !state.ctx.closed && !!state.ctx.data, () => false).then(opened => {
    if (!opened && isCurrentCase(context)) toast('没能打开这笔原始记录，可能流水已撤回或画布还在载入，请稍后再点', 'warn');
  });
}

function mergeDotHits(...maps) {
  const merged = new Map();
  for (const map of maps) for (const [key, hits] of map) merged.set(key, [...(merged.get(key) || []), ...hits]);
  return merged;
}

function mirrorJudgmentBinding() {
  return `${state.caseId}:${state.canvasId || 0}:${state.canvasGeneration}`;
}

function requestMirrorJudgment(trigger, scope = null) {
  // Only 流向追踪 (with the tracked record IDs) and clicking an edge's dot
  // (with the hits that dot was drawn for) ask, and only about those groups.
  if (!['track', 'dot'].includes(trigger) || !scope) return;
  const binding = mirrorJudgmentBinding();
  if (mirrorJudgment.binding !== binding) {
    Object.assign(mirrorJudgment, { binding, dismissed: new Set(), queue: [], current: null, round: [], decided: new Set(), waiting: false, anchors: new Map() });
  }
  const pending = state.lastGraph?.mirror_pending || [];
  // A dot opens each of its groups at that pair's row on the edge; another
  // group that merely has a row on the same edge is not asked about.
  const hits = trigger === 'dot' ? new Map(Array.from(scope, hit => [hit.group_key, String(hit.anchor)])) : null;
  const ids = hits ? null : new Set(Array.from(scope, String));
  // Re-tracking a member brings its group back...
  const touched = pending.filter(group => hits ? hits.has(group.group_key) : group.member_ids.some(id => ids.has(String(id))));
  for (const group of touched) {
    if (hits) mirrorJudgment.anchors.set(group.group_key, hits.get(group.group_key));
    else mirrorJudgment.anchors.delete(group.group_key);
  }
  // ...also out of the open modal's round, so closing it does not dismiss them.
  const again = new Set(touched.map(group => group.group_key));
  again.forEach(key => mirrorJudgment.dismissed.delete(key));
  mirrorJudgment.round = mirrorJudgment.round.filter(key => !again.has(key));
  const queued = new Set(mirrorJudgment.queue);
  for (const group of touched) {
    if (!mirrorJudgment.dismissed.has(group.group_key) && !queued.has(group.group_key)) mirrorJudgment.queue.push(group.group_key);
  }
  pumpMirrorJudgment();
}

/* The row a queued group opens at. A dot's anchor was taken when the dot was
 * clicked; the time window may have changed while the group waited, so it is
 * confirmed against the dots of the current display and taken again from them
 * (or from a member row a displayed relation still holds) when it left. */
function mirrorJudgmentAnchor(key, group) {
  const fallback = group.facts?.pairs?.[0]?.kept || group.member_ids[0];
  if (!mirrorJudgment.anchors.has(key)) return fallback;
  const view = state.graphView, onNodes = [...view?.mirrorDotNodes?.values?.() || []].flatMap(lines => [...lines.values()]);
  // The row the dot was clicked at first, when its group is still shown there.
  const at = onNodes.flat().find(item => item.group_key === key && String(item.anchor) === String(mirrorJudgment.anchors.get(key)));
  if (at) return String(at.anchor);
  for (const hits of [...view?.mirrorDotEdges?.values?.() || [], ...onNodes]) {
    const hit = hits.find(item => item.group_key === key);
    if (hit) return String(hit.anchor);
  }
  const members = new Set(group.member_ids.map(String));
  for (const item of state.graph?.getEdges?.() || []) {
    const model = item.getModel(), data = model.data || model;
    const shown = data.kind === 'source_ledger' ? null : (data.ids || []).map(String).find(id => members.has(id));
    if (shown != null) return shown;
  }
  return fallback;
}

function pumpMirrorJudgment() {
  if (mirrorJudgment.binding !== mirrorJudgmentBinding()) return;
  if (!mirrorJudgment.queue.length) return;
  // Never replace a modal the user is working in, nor interrupt layout or loading.
  // Dialogs are position:fixed, so offsetParent is always null; a shown one
  // has layout boxes and a display:none one has none.
  const otherDialog = [...document.querySelectorAll('dialog[open], [role="dialog"][aria-modal="true"]')]
    .some(node => node.id !== 'ctxModal' && !node.closest?.('#ctxModal') && node.getClientRects().length > 0);
  if ($('#ctxModal').style.display !== 'none' || mirrorJudgment.current || otherDialog) {
    mirrorJudgment.waiting = true;
    if (otherDialog) setTimeout(pumpMirrorJudgment, 500);
    return;
  }
  if (state.graphLoading || layoutJob || window.FundsCanvasEditor?.history?.status?.().busy) {
    setTimeout(pumpMirrorJudgment, 300); return;
  }
  const pending = state.lastGraph?.mirror_pending || [];
  while (mirrorJudgment.queue.length) {
    const key = mirrorJudgment.queue.shift();
    const group = pending.find(item => item.group_key === key);
    if (!group || mirrorJudgment.dismissed.has(key)) continue;
    const anchor = mirrorJudgmentAnchor(key, group);
    mirrorJudgment.current = key;
    // Groups queued before this modal opened form its round; groups that
    // tracking inside the modal adds later stay queued.
    mirrorJudgment.round = [...mirrorJudgment.queue];
    openContext(String(anchor)).then(() => {
      const selection = state.ctx;
      if (!selection || selection.closed || mirrorJudgment.current !== key) return;
      selection.clue = { key: 'mirror-' + key, ids: group.member_ids.map(String) };
      syncContextSelection();
      const row = $('#ctxTbody .clue-row'), viewport = $('#ctxTableScroll'), header = $('#ctxTable thead');
      if (row?.getBoundingClientRect && header) {
        viewport.scrollTop += row.getBoundingClientRect().top - viewport.getBoundingClientRect().top - header.offsetHeight;
      }
    }).catch(() => {
      // A failed open is not retried in this round.
      mirrorJudgment.dismissed.add(key); mirrorJudgment.current = null;
    });
    return;
  }
}

function mirrorJudgmentClosed() {
  const key = mirrorJudgment.current;
  mirrorJudgment.current = null;
  const round = new Set(mirrorJudgment.round); mirrorJudgment.round = [];
  if (key && !mirrorJudgment.decided.has(key)) {
    // Closed without a judgment: this round asks no more.
    mirrorJudgment.dismissed.add(key);
    round.forEach(item => mirrorJudgment.dismissed.add(item));
    mirrorJudgment.queue = mirrorJudgment.queue.filter(item => !round.has(item));
    if (mirrorJudgment.queue.length) setTimeout(pumpMirrorJudgment, 0);
    return;
  }
  if (mirrorJudgment.waiting || key) { mirrorJudgment.waiting = false; setTimeout(pumpMirrorJudgment, 0); }
}

function mirrorGroupBasis(group) {
  const facts = group.facts || {}, money = moneyHtml(facts.amount, facts.currency);
  const multi = (facts.payer_count || 0) > 1 || (facts.payee_count || 0) > 1;
  const conflicts = [facts.reciprocal_balance_gaps && '两侧余额均有缺口，可能缺少同额流水，请核对凭证',
    facts.reference_conflict && (multi ? '含同域不同号的参考号' : '两侧参考号同域不同号'),
    facts.order_conflict && (multi ? '含摘要单号不同的记录' : '两侧摘要单号不同'),
    facts.unnamed === 'no_number' && '两侧都没写对方账号，也没有流水号',
    facts.unnamed === 'same_number' && '两侧都没写对方账号，流水号相同',
    facts.unnamed === 'different_numbers' && '两侧都没写对方账号，流水号不同',
    facts.unnamed === 'one_number' && '两侧都没写对方账号，只有部分记录有流水号',
    facts.ambiguous_accounts && (facts.unnamed || facts.met ? '这些记录可能对应几条，不折叠也不配对' : '号码可能对应多个本方账户，不折叠也不配对'),
    facts.serial_conflict && `时间最近的是第 ${esc(facts.serial_conflict.nearest_row ?? '—')} 行，流水号相同的是第 ${esc(facts.serial_conflict.same_serial_row ?? '—')} 行`,
    facts.answer_contradicted && '此前答过“同一笔”，后来导入的另一本账也有对应的一笔，请重新认定',
    facts.same_serial && '流水号相同', mirrorLeadText(facts.lead)].filter(Boolean).map(text => ` · ${text}`).join('');
  // Two books that write one payment in unlike amounts: each side states its own sum.
  const sums = side => (facts.lead?.[side] || []).map(item => moneyHtml(item.amount, item.currency)).join('＋');
  if (facts.lead?.payer) return `付 ${multi ? `${fmtCount(facts.payer_count)} 条共 ` : ''}${sums('payer')} · 收 ${
    multi ? `${fmtCount(facts.payee_count)} 条共 ` : ''}${sums('payee')}${conflicts}`;
  if (multi) return `付款方 ${fmtCount(facts.payer_count)} 条 · 收款方 ${fmtCount(facts.payee_count)} 条 · 每条 ${money}${conflicts}`;
  // A pair a rule folded, or one the user answered, names its two records'
  // clocks: several of them can hold the same anchor.
  const [paid, received] = Array.isArray(facts.times) ? facts.times.map((stamp, side) => FundsTime.text({ trade_time: String(stamp), written_midnights: facts.written_midnights?.[side] })) : [];
  const sameDay = paid?.length > 10 && received?.length > 10 && paid.slice(0, 10) === received.slice(0, 10);
  const clocks = paid && received ? `付 ${esc(sameDay ? paid.slice(11) : paid)} · 收 ${esc(sameDay ? received.slice(11) : received)} · ` : '';
  const pair = facts.pairs?.[0];
  if (clocks) return clocks + (pair?.gap_seconds != null ? `两侧相差 ${esc(mirrorGapText(pair.gap_seconds))} · ` : '') + money + conflicts;
  if (pair?.gap_seconds != null) return `两侧相差 ${esc(mirrorGapText(pair.gap_seconds))} · ${money}${conflicts}`;
  return `两侧日期 ${esc((pair?.dates || []).join('／'))} · ${money}${conflicts}`;
}

/* What the originals print that lets two differently written records be one
 * payment (mirror_unequal). */
function mirrorLeadText(lead) {
  if (!lead) return '';
  const figure = lead.figure ? ` ${esc(lead.figure)}` : '';
  return { fee: `金额相差原件所印手续费${figure}`, exchange: `按原件所印汇率${figure} 折算相符`,
    parts: `同一批次号${figure}`, payroll: lead.figure ? `付款摘要写明共${figure} 笔` : '付款摘要写明多笔', order: `两侧写有同一订单号${figure}`,
    remark: '两侧摘要互写对方户名或尾号', short: `两侧互写对方账号，收款少${figure}，原件没有写明原因` }[lead.kind] || '';
}

function mirrorGapText(seconds) {
  // The server supplies elapsed whole seconds. Never round a gap across
  // the 120-second matching boundary or turn eight seconds into zero minutes.
  if (seconds === 0) return '不足 1 秒';
  const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds % 3600 / 60), rest = seconds % 60;
  return [hours && `${hours} 小时`, minutes && `${minutes} 分钟`, rest && `${rest} 秒`].filter(Boolean).join(' ');
}

/* "Same" for the whole group states its suggested pairs. It is offered only
 * when those pairs pair every member: when no pair can be stated (every
 * candidate pair carries contradicting scoped references, or was told apart),
 * when the sides differ in size or a member is left unpaired (which record is
 * the counterpart is then the user's to name, open PR review 7), and for a
 * group too large to answer at once. Different order numbers in free
 * summaries only lower the score. */
function mirrorSameUnavailable(group) {
  const facts = group?.facts || {}, count = Number(facts.pair_count);
  // One payment in unlike amounts is one row against one, or against all the parts of it.
  if (facts.lead?.payer) {
    const [paid, got] = [facts.payer_count, facts.payee_count];
    return !!group?.oversize || (mirrorOneToOne(facts.lead) ? paid !== 1 || got !== 1 : paid !== 1 && got !== 1);
  }
  return !!group?.oversize || !(count > 0) || (group?.payer_ids?.length ?? facts.payer_count) !== count
    || (group?.payee_ids?.length ?? facts.payee_count) !== count;
}

/* A fee, an exchange or a small difference stands between two rows; parts and a payroll between one row and several. */
function mirrorOneToOne(lead) { return ['fee', 'exchange', 'short'].includes(lead?.kind); }

function mirrorSameBlocked(group, multi) {
  if (group.oversize) return `记录过多（${fmtCount(group.member_ids.length)} 条），请在下方逐对认定`;
  if (group.facts?.ambiguous_accounts) return `${group.facts.unnamed || group.facts.met ? '这些记录可能对应几条' : '号码可能对应多个本方账户'}，不给建议配对，请在下方逐对认定`;
  if (group.facts?.lead?.payer) return mirrorOneToOne(group.facts.lead) ? '有几种可能的对应，请在下方逐对认定' : '几条记录合不成一笔，不能整组认定';
  if (Number(group.facts?.pair_count) > 0) return '两侧条数不同或有记录配不上，请在下方逐对指定哪一对是同一笔';
  return group.facts?.reference_conflict
    ? `两侧参考号同域不同号，无法配成${multi ? '同一批' : '同一笔'}；可答${multi ? '各自独立' : '两笔'}${multi ? '或逐对认定' : ''}`
    : '各对此前均已认定不是同一笔，无可合并的配对';
}

/* The candidate pairs of a group, a page at a time, each with its two
 * original records (time, amount, summary, and where present its own
 * ledger's serial, balance and original line) and its own answer, so the
 * user names the pair a voucher supports (open PR review 7; second recheck,
 * item 6). */
function mirrorPairsMarkup(group) {
  const page = group.pair_page;
  if (!page || (group.verdict && group.verdict !== 'separate')) return '';
  const key = esc(group.group_key);
  const origin = row => row.source_file && row.source_row != null
    ? ` · ${esc([row.source_file, row.source_sheet].filter(Boolean).join(' · '))} · 原行 ${esc(row.source_row)}` : '';
  const record = (label, row) => `<span class="sg-pair-row"><b>${label}</b> <time>${esc(fmtTradeTime(row) || '—')}</time>
    · ${moneyHtml(row.amount, row.currency)}${row.summary ? ` · ${esc(row.summary)}` : ''}${row.trade_no ? ` · 流水号 ${esc(row.trade_no)}` : ''}${
      row.balance != null ? ` · 余额 ${moneyHtml(row.balance, row.currency)}` : ''}${origin(row)}</span>`;
  const items = (page.items || []).map(item => {
    const suggested = item.suggested && !group.facts?.lead?.payer && item.judged !== 'separate' && group.verdict !== 'separate';
    const tags = [suggested && '建议配对', item.gap_seconds != null && `相差 ${mirrorGapText(item.gap_seconds)}`,
      item.reference_conflict && '参考号同域不同号', item.order_conflict && '摘要单号不同',
      item.judged === 'separate' && '已认定两笔'].filter(Boolean);
    const answer = (verdict, label) => `<button type="button" class="btn small" data-mirror-pair="${verdict}" data-group="${key}"
      data-payer="${esc(item.payer.id)}" data-payee="${esc(item.payee.id)}">${label}</button>`;
    return `<li class="sg-pair${suggested ? ' suggested' : ''}">${record('付', item.payer)}${record('收', item.payee)}
      ${tags.length ? `<span class="sg-pair-tags">${esc(tags.join(' · '))}</span>` : ''}
      <span class="sg-pair-actions">${group.facts?.lead?.payer && !mirrorOneToOne(group.facts.lead) ? '' : answer('same', '同一笔')}${
        item.judged === 'separate' ? answer('open', '撤回认定') : answer('separate', '两笔')}</span></li>`;
  }).join('');
  const shown = (page.items || []).length, last = page.offset + shown;
  const step = (offset, label, open) => `<button type="button" class="btn small" data-mirror-page="${offset}" data-group="${key}"
    ${open ? '' : ' data-locked="true" disabled'}>${label}</button>`;
  const pager = page.total > shown ? `<span class="sg-pair-pager">${step(Math.max(0, page.offset - page.limit), '上一页', page.offset > 0)}
    <span>第 ${fmtCount(page.offset + 1)}–${fmtCount(last)} 对</span>${step(page.offset + page.limit, '下一页', last < page.total)}</span>` : '';
  return `<div class="sg-pairs" role="group" aria-label="逐对认定"><p class="sg-pairs-head">逐对认定 · 候选 ${fmtCount(page.total)} 对</p>
    <ol class="sg-pair-list">${items}</ol>${pager}</div>`;
}

/* The questions like this one between the same two books (mirror_couple_card): every payment with its two original rows,
 * all marked but those the user has left out (``left``); the answer is given for those still marked, and stored for each by itself. */
function mirrorCoupleMarkup(group, left = new Set()) {
  const couple = group.verdict ? null : group.couple;
  if (!couple?.items?.length) return '';
  const key = esc(group.group_key);
  const record = (label, row) => `<span class="sg-pair-row"><b>${label}</b> <time>${esc(fmtTradeTime(row) || '—')}</time>
    · ${moneyHtml(row.amount, row.currency)}${row.summary ? ` · ${esc(row.summary)}` : ''}${row.source_file && row.source_row != null
      ? ` · ${esc([row.source_file, row.source_sheet].filter(Boolean).join(' · '))} · 原行 ${esc(row.source_row)}` : ''}</span>`;
  const items = couple.items.map(item => `<li class="sg-pair"><label class="sg-couple-pair"><input type="checkbox"${left.has(item.group_key) ? '' : ' checked'} data-couple-pick="${esc(item.group_key)}"
    data-group="${key}" data-payer="${esc(item.payer.id)}" data-payee="${esc(item.payee.id)}"><span>${record('付', item.payer)}${record('收', item.payee)}</span></label></li>`).join('');
  const count = couple.items.length, reason = couple.moment ? '大概率为同一笔 · 同一时刻、同一金额' : '相隔不超过两分钟、同一金额';
  const answer = (verdict, label) => `<button type="button" class="btn small" data-couple-verdict="${verdict}" data-group="${key}">${label}</button>`;
  return `<div class="sg-pairs sg-couple" role="group" aria-label="两本账之间同类待认定"><p class="sg-pairs-head">这两本账之间同类待认定 ${fmtCount(couple.total)} 笔${
    couple.total > count ? ` · 先列 ${fmtCount(count)} 笔` : ''} · ${reason}</p>
    <span class="sg-pair-actions sg-group-actions"><span data-couple-count="${key}" aria-live="polite">已选 ${fmtCount(couple.items.filter(item => !left.has(item.group_key)).length)} 笔</span>${answer('same', '都是同一笔')}${answer('separate', '都是两笔')}</span>
    <ol class="sg-pair-list">${items}</ol></div>`;
}

/* same-side-pending-v8: rows of one number are one payment or align as
 * multisets by rule and never reach the user (ruling D3); a related number
 * naming another row's own number with the other facts matching only in part
 * is left to the user (F47). */
const SAME_SIDE_RELATIONS = { possible: '编号写法可能相同', related: '关联编号对应、事实部分相符',
  unproved: '编号相同、原件比对未能证明是同一行', shared: '流水号还写在别的交易上，不能证明是不是同一笔' };

/* 同侧: rows of one ledger side with equal facts that no rule proves one
 * payment or two (two spellings that may be one number, or a row beside one
 * whose cells can no longer be read). Each pair names both original rows and their number cells; the
 * user answers 同一笔 (counted once), 不是同一笔, or withdraws an answer the
 * pair itself carries (an answer reached through other answers, or through
 * the whole group's, is withdrawn there). The pairs come a page at a time;
 * 全部不是同一笔 answers every open pair of the group at once. */
/* Where a record of a same-side pair is when this review does not list it:
 * on another edge of the canvas, or off the canvas (final review of
 * d95b76e, mid 1). */
/* A canvas relation as the user reads it: each end as nodeLabel shows it (its
 * name and number, never an internal entity ID), and whether the ends are
 * accounts resolved from evidence or raw account numbers, since the two kinds
 * of node can show the same number (final review of 4e3a1a2, low 2). */
function graphRelationText(source, target) {
  const graph = typeof state !== 'undefined' ? state.lastGraph : null;
  const name = account => { const node = (graph?.nodes || []).find(item => String(item.account ?? item.id) === String(account));
    const number = node?.display_account || node?.account_number || (node?.name_leaf || String(account).startsWith('fte_') ? '' : String(account));
    return [node?.name, number].filter(Boolean).join(' ') || '—'; };
  const resolved = [source, target].some(account => String(account).startsWith('fte_'));
  return `${name(source)} → ${name(target)}，${resolved ? '证据解析的账户' : '原始账号'}`;
}

function sameSideRecordPlace(id, visible) {
  if (!visible || visible.has(String(id))) return '';
  const graph = typeof state !== 'undefined' ? state.lastGraph : null;
  if (!graph) return '';
  const edge = (graph.edges || []).find(item => item?.kind !== 'source_ledger' && (item.ids || []).map(String).includes(String(id)));
  if (!edge) return '不在当前画布上';
  return `在画布另一条连线上（${graphRelationText(edge.source, edge.target)}）`;
}

function sameSideGroupMarkup(selection, visible = null, place = sameSideRecordPlace) {
  const groups = selection.data.same_side_groups || [];
  if (!groups.length) return '';
  const origin = row => row.source_file && row.source_row != null
    ? ` · ${esc([row.source_file, row.source_sheet].filter(Boolean).join(' · '))} · 原行 ${esc(row.source_row)}` : '';
  const cells = row => (row.number_cells || []).map(cell => ` · ${esc(cell.heading)} ${esc(cell.value)}`).join('');
  const where = row => { const text = place(row.id, visible); return text ? ` · <em class="sg-place">${esc(text)}</em>` : ''; };
  const record = (label, row) => `<span class="sg-pair-row"><b>${label}</b> <time>${esc(fmtTradeTime(row) || '—')}</time>
    · ${moneyHtml(row.amount, row.currency)}${row.currency_note ? ` · ${esc(row.currency_note)}` : ''}${cells(row)}${origin(row)}${where(row)}</span>`;
  const judged = { same: '已认定同一笔', separate: '已认定不是同一笔', excluded: '另一条已与编号不同的记录认定为同一笔，不能再是同一笔' };
  const items = groups.map(group => {
    const key = esc(group.group_key), page = group.pair_page;
    const pairs = (page?.items || []).map(item => {
      const answer = (verdict, label) => `<button type="button" class="btn small" data-same-side="${verdict}" data-group="${key}"
        data-left="${esc(item.left.id)}" data-right="${esc(item.right.id)}">${label}</button>`;
      const actions = item.judged === 'excluded' ? '' : `<span class="sg-pair-actions">${
        item.judged !== 'same' ? answer('same', '同一笔') : ''}${item.judged !== 'separate' ? answer('separate', '不是同一笔') : ''}${
        item.judged && item.withdrawable ? answer('open', '撤回认定') : ''}</span>`;
      const via = item.judged && !item.withdrawable && item.judged !== 'excluded'
        ? (item.judged === 'same' ? '由其他认定连带' : '由整组或其他认定连带') : '';
      const [first, second] = [item.left, item.right].map(row => Date.parse(`${String(row.trade_time || '').replace(' ', 'T')}Z`));
      const unnumbered = item.relation === 'shared' && !(item.left.trade_no && item.right.trade_no);
      const tags = [unnumbered ? `${item.left.balance && item.left.balance === item.right.balance ? '时间、金额和余额' : '时间和金额'}相同，未能证明是同一笔` : SAME_SIDE_RELATIONS[item.relation], Math.abs(first - second) === 864e5 && '相差 1 天', judged[item.judged], via].filter(Boolean);
      /* F47 item 3: a pair whose amounts differ says which record's amount
       * counts once it is judged one payment (the kept record, by the stable
       * content key) and the exact difference left uncounted. */
      const keptRow = item.kept === 'left' ? item.left : item.kept === 'right' ? item.right : null;
      const difference = item.amount_difference ? `相差 ${moneyLabel(item.amount_difference, item.left.currency)}；` : '';
      const kept = !item.kept ? '' : `<span class="sg-pair-amounts">${esc(`两条金额不同，${difference}${
        keptRow ? `认定同一笔时计“${item.kept === 'left' ? '一' : '二'}”的 ${moneyLabel(keptRow.amount, keptRow.currency)}（按原行稳定顺序保留），另一条不计`
          : '已认定同一笔，计组内另一条保留记录的金额，这两条均不计'}`)}</span>`;
      const covers = !item.covers_rows ? '' : `<span class="sg-pair-amounts">${esc(
        `${item.covers_accounts ? `${item.covers_accounts.join('、')} 在同一张表里逐行相同` : '两份文件写的编号种类或对方不同，其余逐行对应'}，认定或撤回都用于这 ${fmtCount(item.covers_rows)} 行${
          Object.entries(item.covers_amounts || {}).map(([currency, amount], at) => `${at ? '、' : '，共 '}${moneyLabel(amount, currency)}`).join('')}`)}</span>`;
      return `<li class="sg-pair">${record('一', item.left)}${record('二', item.right)}
        <span class="sg-pair-tags">${esc(tags.join(' · '))}</span>${kept}${covers}${actions}</li>`;
    }).join('');
    const dormant = (group.dormant || []).map(note => `<p class="sg-judgment">${esc(
      `${note.verdict === 'same' ? '“同一笔”' : '“不是同一笔”'}认定暂不生效：${note.message}`)}</p>`).join('');
    const total = page?.total || 0, shown = (page?.items || []).length, last = (page?.offset || 0) + shown;
    const step = (offset, label, open) => `<button type="button" class="btn small" data-same-side-page="${offset}" data-group="${key}"
      ${open ? '' : ' data-locked="true" disabled'}>${label}</button>`;
    const pager = page && total > shown ? `<span class="sg-pair-pager">${
      step(Math.max(0, page.offset - page.limit), '上一页', page.offset > 0)}<span>第 ${fmtCount(page.offset + 1)}–${
      fmtCount(last)} 对</span>${step(page.offset + page.limit, '下一页', last < total)}</span>` : '';
    const whole = (verdict, label) => `<button type="button" class="btn small" data-same-side-group-verdict="${verdict}"
      data-group="${key}">${label}</button>`;
    const latest = (group.group_verdicts || [])[0];
    const wholeActions = (group.open ? whole('separate', '其余全部不是同一笔') : '')
      + (latest ? whole('open', '撤回整组认定') : '');
    const wholeNote = latest ? `<p class="sg-judgment">${esc(`整组认定（第 ${latest.seq} 项，${fmtLocalStamp(latest.created_at, false)}）：组内各笔互不相同`)}</p>` : '';
    /* A related pair matches the other facts only in part (F47): its amounts
     * or times may differ, so the group is not one of equal time and amount. */
    const facts = (page?.items || []).some(item => item.relation === 'related') ? '同对手' : '同时同额同对手';
    return `<div class="sg-entry" data-same-side-group="${key}"><p class="sg-pairs-head">同一账本、${facts}的 ${
      fmtCount(group.member_ids.length)} 条记录${group.open ? '，未认定的记录暂分别计' : ''} · ${fmtCount(total)} 对${
      group.open ? '' : ' · 均已认定'}</p>
      ${wholeActions ? `<span class="sg-pair-actions sg-group-actions">${wholeActions}</span>` : ''}${wholeNote}
      <ol class="sg-pair-list">${pairs}</ol>${pager}${dormant}</div>`;
  }).join('');
  return `<section class="sgroup"><h3 class="sg-title">同侧</h3>
    <div class="sg-items" tabindex="0" role="region" aria-label="同侧列表">${items}</div></section>`;
}

/* Another page of a same-side group's pairs, bound to this modal's case and
 * analysis revision; a page from a newer revision is not shown. */
async function loadSameSidePairPage(selection, key, offset) {
  const context = selection.context, group = (selection.data?.same_side_groups || []).find(item => item.group_key === key);
  if (!group?.pair_page || selection.mirrorSubmitting || selection.mirrorPaging) return;
  selection.mirrorPaging = true; syncContextSelection();
  try {
    const params = new URLSearchParams({ offset: String(Math.max(0, offset)), limit: String(group.pair_page.limit || 20) });
    if (group.pair_page.anchor) params.set('anchor', group.pair_page.anchor);
    const page = await api(`/api/v1/cases/${encodeURIComponent(context.caseId)}/same-side-groups/${encodeURIComponent(key)}/pairs?${params}`);
    if (!contextIsCurrent(selection, context) || state.ctx !== selection) return;
    if (page?.group_key !== key || page.analysis_revision !== selection.data.analysis_revision) {
      toast('分析已更新，请重新打开追踪核对', 'err'); return;
    }
    group.pair_page = page;
    renderSuggestions(visibleContextRows(selection));
    // Keep the new page in view inside the 同侧 column.
    const list = [...document.querySelectorAll('#ctxSuggest [data-same-side-group]')]
      .find(node => node.dataset.sameSideGroup === key)?.querySelector('.sg-pair-list');
    const box = list?.closest('.sg-items');
    if (list?.getBoundingClientRect && box) box.scrollTop += list.getBoundingClientRect().top - box.getBoundingClientRect().top;
  } catch (error) {
    if (contextIsCurrent(state.ctx, context)) toast(error.message || '候选配对未读取', 'err');
  } finally {
    selection.mirrorPaging = false;
    if (state.ctx && !state.ctx.closed) syncContextSelection();
  }
}

// A decision can move a payment to another relation: the review reads its relation again as it is now
// drawn, inside the window and filter it was opened in.
async function redrawnContextEdge(selection, operation) {
  try { await window.FundsInvestigation?.waitForOpeningProjection?.(); } catch (_) { /* the view is not drawn: no relation */ }
  if (!operation.current()) return false;
  const edge = window.FundsInvestigation?.projectionReady?.() === false ? null
    : drawnRelation(state.graphView, selection.edge.source, selection.edge.target);
  if (edge) { Object.assign(selection.edge, edge); return true; }
  closeContext();
  toast('认定已保存，请在画布上重新打开这条连线。', 'warn');
  return false;
}

/* One answer about two flows of a same-side group (or, with scope "group",
 * every open pair of it); the counts change, so the graph and this modal
 * reload as after a same-pair answer, on the page the user was reading. */
async function submitSameSideDecision(selection, key, verdict, pair, scope = 'pair') {
  const context = selection.context, group = (selection.data?.same_side_groups || []).find(item => item.group_key === key);
  const operation = group && beginMirrorSubmission(selection, context);
  if (!operation) return;
  let answered = false;
  const offset = group.pair_page?.offset || 0;
  try {
    const result = await api(`/api/v1/cases/${encodeURIComponent(context.caseId)}/same-side-decisions`, {
      method: 'POST', ...jsonOpts({ group_key: key, verdict, scope, analysis_revision: selection.data.analysis_revision,
        member_ids: (scope === 'group' ? group.member_ids : pair).map(String) }) });
    answered = true;
    if (result?.group_key !== key || !operation.canRefresh()) return;
    if (operation.current()) selection.reloadingDecision = true;
    await loadGraph();
    await refreshMirrorRows(context);
    if (!operation.current()) return;
    if (selection.edge && !await redrawnContextEdge(selection, operation)) return;
    const scroll = $('#ctxTableScroll').scrollTop;
    await loadContext();
    if (operation.reloaded()) {
      $('#ctxTableScroll').scrollTop = scroll;
      const again = (state.ctx.data?.same_side_groups || []).find(item => item.group_key === key);
      if (offset && again?.pair_page && offset < again.pair_page.total) {
        operation.release();
        await loadSameSidePairPage(state.ctx, key, offset);
      }
    }
  } catch (error) {
    failedMirrorAnswer(operation, error, answered);
  } finally {
    operation.release();
  }
}

// An answer somebody gave stands here, not a rule's fold: pressing it again takes it back.
function mirrorAnswered(group) {
  return !!group?.verdict && !group.facts?.dormant && !group.facts?.rule;
}

function mirrorGroupMarkup(selection, visible) {
  const groups = selection.data.mirror_groups || [];
  if (!groups.length) return '';
  const items = groups.map((group, index) => {
    const dormant = group.facts?.dormant;
    const activeVerdict = dormant ? null : group.verdict;
    const noteId = 'ctx-mirror-dormant-' + index;
    const complete = !group.oversize && group.member_ids.every(id => visible.has(String(id)));
    const multi = group.oversize || group.payer_ids.length > 1 || group.payee_ids.length > 1;
    const score = Number(group.score_same) || 0;
    const unpairable = mirrorSameUnavailable(group);
    const blocked = unpairable ? mirrorSameBlocked(group, multi) : '';
    const together = !unpairable && multi && !group.verdict && !group.facts?.lead?.payer ? ` · 按下列建议配对 ${fmtCount(group.facts?.pair_count)} 对` : '';
    const option = (verdict, label, value) => `<button class="sg-item sg-mirror" type="button" data-mirror-verdict="${verdict}"
        data-group="${esc(group.group_key)}" aria-pressed="${String(activeVerdict === verdict)}"${dormant ? ` aria-describedby="${noteId}"` : ''}${complete && !(verdict === 'same' && unpairable) ? '' : ' disabled'}>
        <span class="sg-main"><b>${label}</b></span>
        <span class="sg-score"><span class="sr-only">评分 </span><b>${esc(`${value}/100`)}</b></span>
        <span class="sg-basis">${verdict === 'same' && blocked ? esc(blocked)
          : verdict === 'separate' && group.oversize ? esc('记录过多，请在下方逐对认定')
          : (activeVerdict === verdict && mirrorAnswered(group) ? '已认定，再点撤回 · '
            : verdict === 'same' && activeVerdict === 'same' && !multi ? '已认定同一笔 · ' : '') + mirrorGroupBasis(group) + (verdict === 'same' ? together : '')}</span></button>`;
    return `<div class="sg-entry" data-mirror-group="${esc(group.group_key)}">
      ${option('same', multi && !group.facts?.lead?.payer ? '同一批' : '同一笔', score)}${option('separate', multi ? '各自独立' : '两笔', 100 - score)}
      <p class="sg-judgment" role="status">${complete || group.oversize ? '' : '筛选后只显示部分相关流水。'}</p>${
        dormant ? `<p class="sg-judgment" id="${noteId}">原答：${group.verdict === 'same' ? '同一笔' : '两笔'}。${esc(dormant)}</p>` : ''}${mirrorPairsMarkup(group)}${mirrorCoupleMarkup(group, selection.coupleLeft)}</div>`;
  }).join('');
  return `<section class="sgroup"><h3 class="sg-title">同笔</h3>
    <div class="sg-items" tabindex="0" role="region" aria-label="同笔列表">${items}</div></section>`;
}

/* Another page of a group's candidate pairs, bound to this modal's case and
 * analysis revision; a page from a newer revision is not shown. */
async function loadMirrorPairPage(selection, key, offset) {
  const context = selection.context, group = (selection.data?.mirror_groups || []).find(item => item.group_key === key);
  if (!group?.pair_page || selection.mirrorSubmitting || selection.mirrorPaging) return;
  selection.mirrorPaging = true; syncContextSelection();
  try {
    const params = new URLSearchParams({ offset: String(Math.max(0, offset)), limit: String(group.pair_page.limit || 20) });
    if (group.pair_page.anchor) params.set('anchor', group.pair_page.anchor);
    const page = await api(`/api/v1/cases/${encodeURIComponent(context.caseId)}/mirror-groups/${encodeURIComponent(key)}/pairs?${params}`);
    if (!contextIsCurrent(selection, context) || state.ctx !== selection) return;
    if (page?.group_key !== key || page.analysis_revision !== selection.data.analysis_revision) {
      toast('分析已更新，请重新打开追踪核对', 'err'); return;
    }
    group.pair_page = page;
    renderSuggestions(visibleContextRows(selection));
    // Keep the new page in view inside the 同笔 column.
    const list = [...document.querySelectorAll('#ctxSuggest [data-mirror-group]')]
      .find(node => node.dataset.mirrorGroup === key)?.querySelector('.sg-pairs');
    const box = list?.closest('.sg-items');
    if (list?.getBoundingClientRect && box) box.scrollTop += list.getBoundingClientRect().top - box.getBoundingClientRect().top;
  } catch (error) {
    if (contextIsCurrent(state.ctx, context)) toast(error.message || '候选配对未读取', 'err');
  } finally {
    selection.mirrorPaging = false;
    if (state.ctx && !state.ctx.closed) syncContextSelection();
  }
}

// A judgment changes which transaction-table rows render light and select
// together; re-read the current page in place.
async function refreshMirrorRows(context) {
  if (isCurrentCase(context) && state.lastGraph.analysis_revision
      && state.lastGraph.analysis_revision !== state.stats?.analysis_revision) await refreshStats();
  if (isCurrentCase(context) && !state.graphLoading) await doSearch(state.search.page || 1, { refresh: true });
}

// Graph and row counts belong to the binding even after another modal
// opens. Selection, feedback and the submit lock belong only to this modal.
function beginMirrorSubmission(selection, context) {
  if (state.ctx !== selection || selection.closed || !isCurrentCase(context) || selection.range?.notice
      || selection.mirrorSubmitting || selection.mirrorPaging) return;
  const token = {};
  selection.mirrorSubmitting = token;
  syncContextSelection();
  const current = () => selection.mirrorSubmitting === token && contextIsCurrent(selection, context);
  return {
    current, round: mirrorJudgment.round,
    // Reloading replaces state.ctx with a copy (workflow-ui.js) that carries this lock.
    reloaded: () => state.ctx?.mirrorSubmitting === token && contextIsCurrent(state.ctx, context),
    canRefresh: () => isCurrentCase(context),
    release() {
      const held = [selection, state.ctx].filter(item => item?.mirrorSubmitting === token);
      held.forEach(item => { item.mirrorSubmitting = false; });
      if (held.length && contextIsCurrent(state.ctx, context)) syncContextSelection();
    },
  };
}

// An answer the server did not take is said so on its canvas also once its card is closed or another one is open.
// Without a status the server's reply was lost: the answer may have been taken.
function failedMirrorAnswer(operation, error, answered) {
  const message = error.message || '认定未完成';
  if (operation.current()) toast(message, 'err');
  else if (!answered && operation.canRefresh()) toast(error.status ? `上一次认定未完成：${message}`
    : '上一次认定是否完成未知，请重新打开追踪核对', 'err');
}

/* With ``pair`` ([payer id, payee id]) the answer is about that pair only, with ``couple`` ([{group_key, payer_id, payee_id}])
 * about each of these questions of the group's card. */
async function submitMirrorDecision(selection, key, verdict, pair = null, couple = null) {
  const context = selection.context, group = (selection.data?.mirror_groups || []).find(item => item.group_key === key);
  const operation = group && beginMirrorSubmission(selection, context);
  if (!operation) return;
  let answered = false;
  if (!pair && !couple && group.verdict === verdict && mirrorAnswered(group)) verdict = 'open';
  try {
    const body = pair ? { group_key: key, member_ids: pair.map(String), verdict, scope: 'pair',
      analysis_revision: selection.data.analysis_revision }
      : { group_key: key, member_ids: group.member_ids.map(String), verdict, analysis_revision: selection.data.analysis_revision };
    const result = couple ? await api(`/api/v1/cases/${encodeURIComponent(context.caseId)}/mirror-couple-decisions`, {
      method: 'POST', ...jsonOpts({ group_key: key, pairs: couple, verdict, analysis_revision: selection.data.analysis_revision }) })
      : await api(`/api/v1/cases/${encodeURIComponent(context.caseId)}/mirror-decisions`, {
      method: 'POST', ...jsonOpts(body) });
    answered = true;
    if ((couple ? result?.decisions !== couple.length : result?.group_key !== key) || !operation.canRefresh()) return;
    if (!operation.current()) {
      await loadGraph(); await refreshMirrorRows(context);
      return;
    }
    if (mirrorJudgment.round === operation.round) for (const one of couple ? [key, ...couple.map(item => item.group_key)] : [key]) {
      mirrorJudgment.decided[verdict === 'open' ? 'delete' : 'add'](one);
    }
    // Counts change: refresh the graph, then reload this modal in place with
    // a fresh token, keeping picks, tab, time range, card filters and scroll.
    const picks = $$('#ctxTbody .ctx-ck:checked').map(box => box.dataset.id);
    const scroll = $('#ctxTableScroll').scrollTop;
    selection.reloadingDecision = true;
    await loadGraph();
    await refreshMirrorRows(context);
    if (!operation.current()) return;
    if (selection.edge && !await redrawnContextEdge(selection, operation)) return;
    selection.keepPicks = picks;
    await loadContext();
    if (operation.reloaded()) {
      $('#ctxTableScroll').scrollTop = scroll;
    }
  } catch (error) {
    failedMirrorAnswer(operation, error, answered);
  } finally {
    operation.release();
  }
}

function closeContext() {
  const previous = state.ctx;
  previous?.checkWatch?.abort();
  previous?.modelTrialRequest?.abort();
  stopContextExplanations(previous);
  if (previous) state.ctx = { ...previous, closed: true, phase: 'closed', data: null, detail: null,
    fieldReceipt: null, submission: null, range: null, lineFunds: null };
  $('#ctxModal').style.display = 'none';
  $('#ctxAnchor').textContent = ''; $('#ctxPos').textContent = '';
  $('#ctxTbody').innerHTML = ''; $('#ctxSuggest').innerHTML = '';
  $('#ctxDetailContent').innerHTML = ''; $('#ctxTrackStatus').textContent = '';
  syncContextSelection();
  revokeContext(previous?.context, previous?.data?.review?.token);
  mirrorJudgmentClosed();
  // The card may have sent its question to the queue.
  if (previous && !previous.closed && state.graph) watchGraphAsking();
}

function contextTimeBound(value, end) {
  if (value.length === 10) return value + (end ? 'T23:59:59.999999' : 'T00:00:00');
  if (value.length === 16) return value + (end ? ':59.999999' : ':00');
  return value;
}

function contextRangeInvalid(start, end) {
  return !!(start && end && contextTimeBound(start, false) > contextTimeBound(end, true));
}

function contextRecordedDebit({ anchor, review }) {
  const proof = review.source_recorded_destination || review.reported_destination;
  return proof?.anchor.id === String(anchor.id) ? proof.debit.id : null;
}

function contextCardRows({ data, cards }) {
  return data.rows.filter(row => !cards || ['payer', 'payee'].every(side =>
    !cards[side].size || cards[side].has(row.review_cards?.[side])));
}

function visibleContextRows(selection) {
  const { data, mode, range, start, end } = selection || {};
  if (!data || range?.notice || ((start || end) && !range?.ids)) return [];
  const recordedDebit = mode === 'target' ? contextRecordedDebit(data) : null;
  return contextCardRows(selection).filter(row =>
    (!range?.ids || range.ids.has(String(row.id)))
    && (mode === 'all' || row.review_roles?.includes(mode) || String(row.id) === recordedDebit));
}

function syncContextSelection() {
  const selection = state.ctx, editable = selection?.phase === 'ready' && !selection.closed
    && (!selection.context || isCurrentCase(selection.context)) && contextEdgeIsCurrent(selection);
  const blocked = !!selection?.range?.notice, ready = editable && !blocked;
  const tracking = selection?.phase === 'tracking', detail = !!selection?.detail;
  const boxes = $$('#ctxTbody .ctx-ck'), picked = boxes.filter(box => box.checked);
  const visible = visibleContextRows(selection);
  $('#ctxSelected').textContent = blocked ? '' : `已选 ${fmtCount(picked.length)} 条`;
  if ($('#ctxTotal')) $('#ctxTotal').textContent = blocked ? '' : `共 ${fmtCount(visible.length)} 条记录，`;
  const trackedIds = new Set([...state.tracked].map(String));
  $('#ctxTrackedCount').textContent = blocked ? '' : `已上图 ${fmtCount(visible.filter(row => trackedIds.has(String(row.id))).length)} 条记录`;
  $('#ctxTrack').disabled = !ready || detail || !picked.length;
  $('#ctxTrackLabel').textContent = tracking ? '正在上图…' : picked.length ? `加入图谱（${fmtCount(picked.length)}）` : '加入图谱';
  const answering = !!selection?.mirrorSubmitting && !selection.closed;
  if ($('#ctxAnswerStatus')) $('#ctxAnswerStatus').textContent = answering ? '正在写入认定并更新图谱…' : '';
  $('#ctxModal').setAttribute('aria-busy', String(selection?.phase === 'loading' || tracking || answering || !!selection?.range?.pending));
  $$('#ctxTabs .stab').forEach(button => { button.disabled = !ready || !!selection?.edge && button.dataset.mode !== 'all'; });
  $('#ctxStart').disabled = !editable; $('#ctxEnd').disabled = !editable; $('#ctxX').disabled = tracking || selection?.phase === 'stale';
  $('#ctxTraceThis').disabled = !ready;
  $('#ctxDetailBack').disabled = !ready;
  boxes.forEach(box => {
    box.disabled = !ready;
    box.closest('tr').classList.toggle('picked-row', box.checked);
  });
  $$('#ctxTbody .ctx-record').forEach(button => { button.disabled = !ready; });
  const active = selection?.clue;
  const highlighted = new Set(active?.ids || []);
  $$('#ctxTbody tr[data-flow-id]').forEach(row => row.classList.toggle('clue-row', highlighted.has(row.dataset.flowId)));
  $$('#ctxSuggest .sg-item').filter(button => button.dataset.mirrorVerdict).forEach(button => {
    const group = selection?.data?.mirror_groups?.find(item => item.group_key === button.dataset.group);
    const visible = new Set(visibleContextRows(selection).map(row => String(row.id)));
    button.disabled = !ready || !!selection?.mirrorSubmitting || !!selection?.mirrorPaging || !!group?.oversize
      || !group?.member_ids.every(id => visible.has(String(id)))
      || button.dataset.mirrorVerdict === 'same' && mirrorSameUnavailable(group);
  });
  $$('#ctxSuggest [data-trace-answer], #ctxSuggest [data-mirror-pair], #ctxSuggest [data-mirror-page], #ctxSuggest [data-same-side], '
    + '#ctxSuggest [data-same-side-page], #ctxSuggest [data-same-side-group-verdict], #ctxSuggest [data-couple-pick], #ctxSuggest [data-couple-verdict]').forEach(button => {
    button.disabled = !ready || !!selection?.mirrorSubmitting || !!selection?.mirrorPaging || button.dataset.locked === 'true';
  });
  $$('#ctxSuggest .sg-item').filter(button => !button.dataset.mirrorVerdict).forEach(button => {
    const selected = active?.key === button.dataset.key;
    button.disabled = !ready;
    button.classList.toggle('picked', selected);
    button.setAttribute('aria-pressed', String(selected));
    const evidence = button.querySelector('.sg-evidence');
    if (evidence) evidence.hidden = !selected;
  });
  contextTableScroll?.sync();
}

function beginContextRead(request, context, graph) {
  const { analysis_revision: revision, membership_digest: membership } = graph;
  const load = { revision, membership };
  const previous = request.context, previousToken = request.data?.review?.token;
  request.modelTrialRequest?.abort();
  request.checkWatch?.abort();
  $('#ctxPairCheck')?.remove?.();
  stopContextExplanations(request);
  Object.assign(request, { context, load, phase: 'loading', data: null, range: null, lineFunds: null, clue: null, detail: null, fieldReceipt: null, reloadingDecision: false });
  $('#ctxAnchor').textContent = '';
  $('#ctxBody').hidden = false; $('#ctxDetail').hidden = true; $('#ctxDetailContent').innerHTML = '';
  $('#ctxTrackStatus').textContent = '';
  $('#ctxPos').textContent = '正在读取流水…';
  $('#ctxTbody').innerHTML = `<tr><td colspan="${contextColumns}" class="context-empty" role="status">正在读取流水…</td></tr>`;
  $('#ctxSuggest').innerHTML = '';
  syncContextSelection();
  revokeContext(previous, previousToken);
  return load;
}

async function openContext(flowId, edge = null, parentEdge = null, ledgerBinding = null) {
  if (state.screenFailed || state.firstScreen || state.graphLoading || window.FundsInvestigation?.projectionReady?.() === false) return;
  if (!edge && !parentEdge && !ledgerBinding && /^[1-9]\d*$/.test(String(flowId))) {
    const trigger = $(`#flowTbody tr[data-id="${flowId}"] [data-original]`);
    if (trigger?.dataset?.original === 'true') {
      const row = trigger.closest('tr[data-id]');
      return showOriginalRows(trigger, [flowId, ...flowObservationIds(row)]);
    }
  }
  const previous = state.ctx;
  previous?.checkWatch?.abort();
  const x = Math.max(1, Math.min(50, Math.floor(Number($('#ctxX').value) || 5)));
  state.ctx = { flowId, edge, parentEdge, ledgerBinding, x, mode: 'all', start: '', end: '', cards: { payer: new Set(), payee: new Set() },
    lineOptions: { dual: true, time: false, remark: false, summary: false, format: 'short' },
    phase: 'loading', closed: false };
  $('#ctxX').value = x; $('#ctxStart').value = ''; $('#ctxEnd').value = '';
  $('#ctxCaseName').textContent = state.cases.find(item => item.id === state.caseId)?.name || `案件 ${state.caseId}`;
  $('#ctxAnchor').textContent = '';
  const range = $('#ctxX').closest?.('.context-range-size');
  if (range) { range.hidden = !!edge; range.open = false; }
  for (const input of [$('#ctxStart'), $('#ctxEnd')]) {
    const group = input.closest?.('.context-date');
    if (group) group.dataset.empty = 'true';
  }
  $('#ctxTableScroll').scrollLeft = 0; $('#ctxTableScroll').scrollTop = 0;
  $('#ctxModal').style.display = 'flex';
  revokeContext(previous?.context, previous?.data?.review?.token);
  await loadContext();
}

async function loadContext() {
  if (!state.ctx || state.ctx.closed || state.ctx.phase === 'tracking') return;
  const context = caseContext(), request = state.ctx;
  const load = beginContextRead(request, context, state.lastGraph);
  const { revision, membership } = load;
  const editor = window.FundsCanvasEditor?.membership;
  const readback = !request.edge && editor?.readbackSequence;
  let value;
  const ownsRead = () => contextIsCurrent(request, context) && request.load === load && contextEdgeIsCurrent(request)
    && revision === state.lastGraph.analysis_revision && membership === state.lastGraph.membership_digest;
  try {
    if (request.edge) {
      if (!contextEdgeIsCurrent(request)) throw new Error('图谱已更新，请重新打开追踪核对');
      const { source, target, forward_ids, reverse_ids, elsewhere_ids, analysis_revision, membership_digest } = request.edge;
      value = await api('/api/context/edge', { method: 'POST', ...jsonOpts({
        case_id: context.caseId, canvas_id: context.canvasId || 0, source, target, forward_ids, reverse_ids, elsewhere_ids, analysis_revision, membership_digest,
      }) });
    } else {
      value = await api(`/api/context/${encodeURIComponent(request.flowId)}?review=true&x=${request.x}&${contextQuery(context)}`);
    }
  } catch (error) {
    if (ownsRead() && [404, 409].includes(error.status)) await reconcileCanvasError(error, context);
    throw error;
  }
  const token = value?.review?.token;
  if (!contextIsCurrent(request, context) || request.load !== load) { revokeContext(context, token); return; }
  const matchingRow = request.edge || String(value?.anchor?.id) === String(request.flowId);
  const changed = (revision && /^[0-9a-f]{32}$/.test(value?.analysis_revision) && value.analysis_revision !== revision)
    || (membership && /^[0-9a-f]{64}$/.test(value?.membership_digest) && value.membership_digest !== membership);
  if (!ownsRead() || value?.analysis_revision !== revision || !matchingRow
      || value?.membership_digest != null && value.membership_digest !== membership) {
    revokeContext(context, token);
    const refresh = ownsRead() && matchingRow && token && changed;
    closeContext();
    // A single-row read can see this window's committed change before
    // the receipt or its graph. Only that command can confirm the new set.
    if (refresh && !request.edge && value.analysis_revision === revision) {
      if (editor?.observeMembershipChange?.(value.membership_digest) || editor?.awaitingGraph) return;
    }
    if (refresh) return refreshChangedScreen({ retry: true });
    toast('画布数据已变化，请重新查询后打开核对。', 'warn');
    return;
  }
  if (!value?.anchor || !Array.isArray(value.rows) || !token) throw new Error('流水核对格式无效');
  // A second window can restore the displayed set after our PUT. A valid
  // card requested during this very readback still contradicts the pending graph.
  if (readback && readback === editor.readbackSequence && value.membership_digest === membership
      && /^[0-9a-f]{64}$/.test(membership)) {
    editor.observeMembershipChange(membership);
    revokeContext(context, token);
    closeContext();
    return;
  }
  request.data = value; request.phase = 'ready';
  renderContextRelation(value);
  const ledger = value.review.pair?.ledger_correspondence;
  const anchor = String(value.anchor.id);
  const peer = ledger?.peer_id;
  const provedPair = !request.edge && anchor === String(request.flowId) && peer && peer !== anchor
    && value.review.pair.candidate_ids.includes(peer) && value.rows.some(row => String(row.id) === peer);
  const debit = !request.edge && !value.anchor.source_ledger && contextRecordedDebit(value);
  const tracked = debit ? new Set(Array.from(state.tracked, String)) : null;
  const anchorOnCanvas = tracked?.has(anchor);
  const pairAvailable = provedPair && (!anchorOnCanvas || !tracked.has(peer));
  request.picksByMode = debit && pairAvailable && peer !== debit
    ? new Map([['all', [anchor, peer]], ['source', []], ['target', [debit]]]) : null;
  const mirror = value.rows.find(row => String(row.id) === anchor)?.mirror_peer_id;
  const defaultPicks = anchorOnCanvas ? [debit] : provedPair ? [anchor, peer] : mirror ? [anchor, mirror] : undefined;
  const kept = request.keepPicks; request.keepPicks = null;
  const picked = kept ?? (request.picksByMode ? request.picksByMode.get(request.mode) : defaultPicks);
  if (contextFiltered(request)) await refreshContextFunds(request, picked);
  else renderContext(picked);
  if (!ownsRead()) return;
  if (!request.edge && ['pair', 'trace'].includes(value.review.model_check?.domain)) watchContextCheck(request, value.review.model_check);
}

function contextLineTime(meta, format) {
  if (!meta?.times?.length) return '—';
  const formatStamp = stamp => {
    const text = FundsTime.text({ trade_time: stamp, written_midnights: meta.written_midnights });
    const iso = /^(\d{4})-(\d{2})-(\d{2})(.*)$/.exec(text);
    if (!iso) return text;
    return `${iso[1]}年${iso[2]}月${iso[3]}日${format === 'long' ? iso[4] : ''}`;
  };
  return [...new Set(meta.times.map(formatStamp))].join(' – ');
}

function contextFundsMarkup(directions, options = {}, aggregate = true) {
  const line = (direction, description) => {
    const booked = directions?.booked?.[direction], meta = directions?.annotations?.[direction];
    const countLabel = booked ? `${fmtCount(booked.cnt)} 笔` : '—';
    const amountLabel = booked ? totalLabel(booked.amount_totals, booked.total).replaceAll('\n', ' / ') : '—';
    const time = options.time ? `<small>${esc(contextLineTime(meta, options.format))}</small>` : '';
    const remark = options.remark ? `<small>备注 ${esc(meta?.remarks?.join(' / ') || '—')}</small>` : '';
    const summary = options.summary ? `<small>摘要 ${esc(meta?.summaries?.join(' / ') || '—')}</small>` : '';
    return `<span class="context-fund-line ${direction}">
      <span class="context-line-caption"><b><span class="sr-only">${description}账面流水 </span>${esc(countLabel)} <span>${esc(amountLabel)}</span></b>
      ${time}${remark}${summary}</span><span class="context-line" aria-hidden="true"></span></span>`;
  };
  return line('forward', '左侧至右侧') + (aggregate && options.dual !== false ? line('reverse', '右侧至左侧') : '');
}

function contextAccount(row, role) {
  return row[role + '_source_account'] || row['raw_' + role + '_account'] || '—';
}

// Card IDs are local ordinal numbers. A fresh review may number the
// same accounts differently when the surrounding row count changes.
function contextCardKey(card) {
  return JSON.stringify([card.account, card.card]);
}

function syncContextAccountChecks(group, cards) {
  for (const input of group.querySelectorAll('[data-context-account]')) {
    const ids = input.dataset.contextAccount.split(',');
    const selectedCount = ids.filter(id => cards.has(id)).length;
    input.checked = selectedCount === ids.length;
    input.indeterminate = selectedCount > 0 && selectedCount < ids.length;
  }
}

function renderContextRelation(value) {
  const a = value.anchor, selection = state.ctx;
  selection.lineFunds = contextFiltered(selection) ? null : value.review.directional_funds;
  const side = role => {
    const cards = value.review.cards?.[role] || [];
    const keys = selection.cardKeys?.[role];
    const chosen = keys?.size ? cards.filter(card => keys.has(contextCardKey(card))) : [];
    if (keys?.size) {
      selection.cards[role] = new Set(chosen.map(card => card.id));
      if (chosen.length !== keys.size) selection.cards[role].add(null);
    }
    const label = chosen.length === 1 ? chosen[0].card || chosen[0].account
      : chosen.length ? `已选 ${chosen.length} 项` : '卡号（合集）';
    const accounts = new Map();
    for (const card of cards) {
      if (!accounts.has(card.account)) accounts.set(card.account, []);
      accounts.get(card.account).push(card);
    }
    const options = [...accounts].map(([account, members]) => `<div class="context-account-group">
      ${account && members.length > 1 ? `<label class="context-account-filter"><input type="checkbox" data-context-account="${esc(members.map(item => item.id).join(','))}"><b>${esc(account)}</b></label>` : ''}
      ${members.map(card => `<label><input type="checkbox" data-context-card${chosen.includes(card) ? ' checked' : ''} value="${esc(card.id)}" data-label="${esc(card.card || card.account)}">
        <span>${esc(card.card || card.account)}${card.card && card.account ? `<small>${esc(card.account)}</small>` : ''}</span></label>`).join('')}</div>`).join('');
    return `<div class="context-party ${role}"><span class="context-avatar" aria-hidden="true"></span>
      <b>${esc(a[role + '_name'] || '未提供户名')}</b>
      ${cards.length ? `<details class="context-cardset" data-side="${role}"><summary>${esc(label)}</summary>
        <div class="context-cardset-panel"><div class="context-card-tools">
          <button type="button" class="context-card-action" data-action="all">全选</button>
          <button type="button" class="context-card-action" data-action="clear">清除</button></div>
        ${options}</div></details>` :
        `<span class="mono">${esc(contextAccount(a, role))}</span>`}</div>`;
  };
  const aggregate = value.review.kind === 'edge';
  $('#ctxAnchor').innerHTML = side('payer') + `<div class="context-relation-tools">
    <details class="context-line-settings"><summary class="context-links" aria-label="关系线条设置">${contextFundsMarkup(selection.lineFunds, selection.lineOptions, aggregate)}</summary>
      <div class="context-line-options">
        ${aggregate ? `<fieldset><legend>连线方向</legend><label><input type="radio" name="ctx-lines-direction" data-line-option="dual" value="no">单向</label>
          <label><input type="radio" name="ctx-lines-direction" data-line-option="dual" value="yes" checked>双向</label></fieldset>` : ''}
        <fieldset><legend>连线显示内容</legend>
          <label><input type="checkbox" data-line-option="time">时间</label>
          <label><input type="checkbox" data-line-option="remark">备注</label>
          <label><input type="checkbox" data-line-option="summary">摘要</label>
          <select data-line-option="format" aria-label="时间格式" disabled><option value="short">短时间</option><option value="long">长时间</option></select>
        </fieldset>
        ${aggregate ? '<dl id="ctxLineTotals" class="context-line-totals"></dl>' : ''}
      </div></details>
    ${!selection.edge && ['pair', 'trace'].includes(value.review.model_check?.domain) ? '<p class="context-check" id="ctxPairCheck" role="status"></p>' : ''}
    ${selection.parentEdge ? '<button type="button" class="context-card-action" id="ctxReturnEdge">返回汇总边</button>' : ''}</div>` + side('payee');
  for (const group of $$('#ctxAnchor .context-cardset')) {
    syncContextAccountChecks(group, selection.cards[group.dataset.side]);
  }
  const options = selection.lineOptions;
  for (const input of $$('#ctxAnchor [data-line-option]')) {
    const field = input.dataset.lineOption;
    if (field === 'format') {
      input.value = options.format;
      input.disabled = !options.time;
    } else {
      input.checked = field === 'dual' ? (input.value === 'yes') === options.dual : options[field];
    }
  }
  renderContextLines(selection);
}

function renderContextLines(selection) {
  const links = $('#ctxAnchor .context-links');
  if (!links) return;
  const funds = selection.lineFunds;
  links.innerHTML = contextFundsMarkup(funds, selection.lineOptions, selection.data.review.kind === 'edge');
  const totals = $('#ctxLineTotals');
  if (totals) {
    const direction = {forward:'左 → 右 ', reverse:'右 → 左 ', balanced:'持平 '};
    const each = write => funds?.totals?.length ? funds.totals.map(write).join('<br>') : '—';
    totals.innerHTML = `<div><dt>总额</dt><dd>${each(item => moneyHtml(item.total, item.currency))}</dd></div>
      <div><dt>净值</dt><dd>${each(item => (direction[item.direction] || '') + moneyHtml(item.net, item.currency))}</dd></div>`;
  }
}

// Clearing a filter or going back to the list retires the local result,
// not evidence that the current ticket's entire canvas has changed.
async function contextTicketRead(selection, url, options) {
  const { context, load } = selection, token = selection.data.review.token;
  try {
    return await api(url, { ...options, headers: { ...options.headers, 'X-FundsTrace-Review': token } });
  } catch (error) {
    if (!contextIsCurrent(selection, context) || selection.load !== load || selection.data?.review?.token !== token) throw error;
    if (options.stopOnDenial && ([401, 403].includes(error.status)
        || error.status === 409 && error.message === '核对窗口已失效，请重新打开核对')) {
      // A refused ticket invalidates this review, not an independent canvas export.
      beginContextRead(selection, context, state.lastGraph);
      selection.phase = 'stale';
      $('#ctxTbody').textContent = '';
      $('#ctxPos').dataset.visible = 'true';
      $('#ctxPos').textContent = '核对窗口已失效，请重新打开核对。';
      syncContextSelection();
    } else if ([404, 409].includes(error.status)) {
      // This refusal disproves the ticket but supplies no new member set.
      // An outstanding local command must still verify its own receipt.
      const editor = window.FundsCanvasEditor?.membership;
      if (error.status === 409 && error.message === '图谱上的关系成员已更新，请重新打开核对'
          && (editor?.observeMembershipChange?.(null, { ticketRejected: true }) || editor?.awaitingGraph)) {
        closeContext();
      } else await reconcileCanvasError(error, context);
    }
    throw error;
  }
}

function contextFiltered(selection) {
  return !!(selection.start || selection.end || selection.badClock || Object.values(selection.cards || {}).some(items => items.size));
}

async function refreshContextFunds(selection, picked = contextPickedIds()) {
  const { load, context, start, end } = selection, token = selection.data.review.token;
  const range = selection.range = {};
  const current = () => contextIsCurrent(selection, context) && contextEdgeIsCurrent(selection)
    && selection.load === load && selection.data?.review?.token === token
    && selection.range === range && selection.phase === 'ready';
  const publish = (notice, pending = false) => {
    range.notice = notice;
    range.pending = pending;
    renderContextLines(selection);
    renderContext(picked);
  };
  if (!contextFiltered(selection)) {
    selection.lineFunds = selection.data.review.directional_funds;
    return publish('');
  }
  selection.lineFunds = null;
  if (Object.values(selection.cards || {}).some(items => items.has(null))) {
    return publish('原选卡号已不在核对范围，请重新选卡或重新打开核对。');
  }
  if (selection.badClock) return publish('请填写完整的交易时间，或清空时间条件。');
  if (contextRangeInvalid(start, end)) return publish('起始时间不能晚于结束时间');
  // Direction tabs only choose which rows to show. The line always uses the
  // reviewed card scope in both directions, then counts its anchor members.
  const binding = { case_id: context.caseId, canvas_id: context.canvasId || 0 };
  let ids = contextCardRows(selection).map(row => String(row.id));
  publish('正在核对筛选范围…', true);
  try {
    if (start || end) {
      const answer = await contextTicketRead(selection, '/api/context/window', { method: 'POST', stopOnDenial: true, ...jsonOpts({
        ...binding, flow_ids: ids, start: contextTimeBound(start, false), end: contextTimeBound(end, true),
      }) });
      if (!current()) return;
      if (answer?.state === 'indeterminate') {
        return publish(answer.message || '原表的时刻精度不足，请按完整小时或整日查询。');
      }
      const scope = new Set(ids);
      if (answer?.state !== 'resolved' || !Array.isArray(answer.flow_ids)
          || !answer.flow_ids.every(id => scope.delete(id))) throw new Error('时段核对结果无效');
      ids = answer.flow_ids;
    }
    const result = await contextTicketRead(selection, '/api/context/summary', {
      method: 'POST', stopOnDenial: true, ...jsonOpts({ ...binding, flow_ids: ids }),
    });
    if (!current()) return;
    range.ids = new Set(ids);
    selection.lineFunds = result;
    publish('');
  } catch (_) {
    if (current()) publish('筛选范围暂无法核证，请调整条件或重新打开核对。');
  }
}

function contextPickedIds() {
  return $$('#ctxTbody .ctx-ck:checked').map(box => box.dataset.id);
}

function renderContext(initiallyPicked) {
  const selection = state.ctx, rows = visibleContextRows(selection), value = selection.data;
  const picked = new Set(initiallyPicked ?? contextPickedIds());
  $$('#ctxTabs .stab').forEach(button => {
    const active = button.dataset.mode === selection.mode;
    button.classList.toggle('active', active); button.setAttribute('aria-pressed', String(active));
  });
  const notes = {
    posting_order_unknown: '同刻记录先后未确定，并列记录单独展示',
    neighbor_boundary_order_unknown: '边界同刻记录无法排序，未任意截取',
    anchor_tie_window_limit: '本笔同刻记录超过窗口上限',
    neighbor_interval_resource_limit: '附近记录超过本次读取上限',
    anchor_time_unknown: '本笔时间缺失，无法确定前后流水',
    undated_context_entries: '存在缺少时间的记录',
    undated_context_limit: '缺少时间的记录较多，可增大窗口查看',
    mixed_time_basis: '两种时间口径无法直接排序',
    edge_context_limit: '关联原行较多，当前仅显示部分账簿流水',
  };
  const pair = value.review.pair || {};
  const notice = selection.range?.notice;
  const check = $('#ctxPairCheck');
  if (check) check.hidden = !!notice || visibleContextRows({ ...selection, mode: 'all' }).length !== value.rows.length;
  $('#ctxPos').dataset.visible = String(!!notice || !!value.ordering?.reasons?.includes('edge_context_limit'));
  $('#ctxPos').textContent = notice ||
    [`当前 ${fmtCount(rows.length)} 条来源记录`, pair.more ? '配对候选超出显示上限' : '',
      ...(value.ordering?.reasons || []).map(key => notes[key])].filter(Boolean).join(' · ');
  for (const input of [$('#ctxStart'), $('#ctxEnd')]) {
    if (notice) input.setAttribute('aria-describedby', 'ctxPos');
    else input.removeAttribute('aria-describedby');
  }
  if (notice) $('#ctxTbody').textContent = '';
  else renderCtxRows(rows, picked);
  renderSuggestions(rows);
  syncContextSelection();
}

function recordedDestinationMarkup(value, visible) {
  if (!value) return '';
  const { debit, bridges, other_credits: other, currency } = value;
  const ids = [debit.id, ...bridges.flatMap(item => [item.payer_id, item.receiver_id]), ...other.map(item => item.id)];
  if (ids.some(id => !visible.has(id))) return '';
  const original = (label, id) => `<button type="button" class="btn small" data-destination-original="${esc(id)}">${esc(label)}</button>`;
  const sources = bridges.map(item => `<li>${original(`付款原行 ${item.payer_row}`, item.payer_id)}
    → ${original(`接收原行 ${item.receiver_row}`, item.receiver_id)}，单独至多承接 ${moneyHtml(item.upper, currency)}。</li>`);
  const alternatives = other.length ? `<p>期间另有入账 ${other.map(item => original(`原行 ${item.source_row}`, item.id)).join(' ')}</p>` : '';
  return `<section>
    <h4>账面去向</h4>
    <p>同一来源表区内，接收账 ${esc(value.receiver_account)} 按原报时钟严格在后最早的已记录支出为
      ${original(`支出原行 ${debit.source_row}`, debit.id)}，金额 ${moneyHtml(debit.amount, currency)}。
      第 ${esc(debit.counterparty_column)} 列原报对手账卡号 ${esc(debit.counterparty)}。</p>
    <p>若所涉记录有效且原交易时钟反映资金可用先后，所选来源合计至多承接 ${moneyHtml(value.joint_upper, currency)}。</p>
    <ul>${sources.join('')}</ul>${alternatives}
    <p>这笔支出的金额只计一次。实际资金份额和交易结算待核。</p>
  </section>`;
}

function ledgerEndText({ state, at, mixed }, role) {
  const source = role === 'source', side = source ? '来源' : '去向', kind = mixed ? '同币种' : '';
  if (state === 'elsewhere') return `对方账本另记有本方${source ? '转入' : '转出'}，${side}无法判定。`;
  if (state === 'held') return `账本另有待核流水，${side}无法判定。`;
  if (state !== 'seen' || !at) return `账本流水可能不全，${side}无法判定。`;
  return source ? `自账本${kind}首笔 ${esc(at)} 起，未见更早的${kind}转入。` : `截至账本${kind}末笔 ${esc(at)}，未见${kind}转出。`;
}

function sourceRecordedDestinationMarkup(value, visible) {
  if (!value || !visible.has(value.anchor.id) || !visible.has(value.debit.id)) return '';
  const { debit } = value;
  return `<section>
    <h4>原表记载的下一笔出账</h4>
    <p>按同账同币的原报交易时间核对，最早的后续出账见
      <button type="button" class="btn small" data-destination-original="${esc(debit.id)}">出账原行 ${esc(debit.source_row)}</button>。</p>
  </section>`;
}

function pendingRecordedDestinationMarkup(value) {
  if (!value) return '';
  const rows = (value.physical_source_rows || []).filter(row => Number.isSafeInteger(row) && row > 0);
  const locations = rows.length ? `涉及原表第 ${esc(rows.join('、'))} 行${value.position_count > rows.length ? '等' : ''}。` : '';
  // A date, or a midnight that may have lost its time, gives only the day: order within it is unknown.
  const dated = (value.time_of_day_unknown_rows || []).length > 0, anchorDated = value.anchor_time_of_day_unknown === true;
  const day = (anchorDated ? '所选入账只写了日期或零点，与同日出账的先后不明。' : '')
    + (dated ? '有只写日期或零点的出账与所选入账或其他出账同日，先后不明。' : '');
  if (value.reason === 'time_of_day_order_unknown') return `<p>下一笔出账还不能确定：${day}${locations}</p>`;
  const reason = value.reason === 'clock_or_source_role_competition' ? '这些原行的交易钟或收付依据仍需核对。' : '';
  return `<p>原表记载的下一笔出账待核。${locations}${day}${reason}</p>`;
}

function reportedDestinationMarkup(value, visible) {
  if (!value) return '';
  const { anchor, debit, other_credits: credits, conditional_upper: upper } = value;
  if ([anchor, debit, ...credits].some(row => !visible.has(row.id))) return '';
  const original = (label, row) => `<button type="button" class="btn small" data-destination-original="${esc(row.id)}">${esc(label)} ${esc(row.source_row)}</button>`;
  const { counterparty_account: account, counterparty_name: name } = debit;
  return `<section>
    <h4>原表记载的下一笔出账</h4>
    <p>在原表第 ${esc(value.first_row)} 至 ${esc(value.last_row)} 行内，按第 ${esc(value.clock_column)} 列的原报交易时间，
    ${original('所选入账原行', anchor)}之后，同账同币最早的已记录出账见${original('出账原行', debit)}。</p>
    <p>第 ${esc(account.column)} 列的原报对端账号 ${esc(account.value)} 与本方账号同值。
    ${name ? `第 ${esc(name.column)} 列的原报对端户名为 ${esc(name.value)}。` : ''}</p>
    ${credits.length ? `<p>同期另有原表入账 ${credits.map(row => original('入账原行', row)).join(' ')}</p>` : ''}
    ${upper ? `<p>若入账和出账均实际有效、原报时钟反映资金可用先后，且两个金额采用同一币种与单位，
      所选入账对这笔出账最多可解释 ${moneyHtml(upper.amount, upper.currency)}。
      ${upper.header_declares_unit ? '' : `第 ${esc(upper.amount_column)} 列表头未标单位，金额按当前导入使用的基础单位计算。`}</p>` : ''}
    <p>实际对端身份、结算和本金归属待核。</p>
  </section>`;
}

/* The user's answer to an open step of a trace. With ``ids``, the button of one candidate, which joins those already
 * chosen, as one sum may go out in several payments; without, what the step itself takes: none of the records shows it, or the answer given is taken back. */
function traceAnswerMarkup(answer, role, ids = null) {
  if (!answer) return '';
  const word = role === 'source' ? '来源' : '去向', chosen = answer.row_ids;
  if (answer.party && ids) return ''; // Whom the original names was judged, not which record: that is taken back first.
  const button = (verdict, label) => `<button type="button" class="btn small" data-trace-answer="${verdict}"
    data-trace-role="${role}" data-trace-mark="${esc(answer.mark || '')}"${ids ? ` data-ids="${esc([...new Set([...(chosen || []), ...ids])].join(','))}"` : ''}>${label}</button>`;
  if (ids) {
    const kept = chosen && ids.every(id => chosen.includes(id));
    return `<span class="sg-pair-actions sg-trace-actions">${kept ? `<span>已认定为${word}</span>` : button('chosen', `认定为${word}`)}</span>`;
  }
  return `<span class="sg-pair-actions sg-trace-actions">${answer.open ? button('unknown', `认定${word}不明`) + (answer.mark ? button('open', '撤回认定') : '')
    : `<span role="status">${answer.party ? '对方按原句判断' : chosen.length ? `已认定 ${fmtCount(chosen.length)} 笔${word}` : `已认定${word}不明`}</span>${button('open', '撤回认定')}`}</span>`;
}

async function submitTraceAnswer(selection, button) {
  const { traceRole: role, traceAnswer: verdict, traceMark: mark, ids } = button.dataset;
  const focused = document.activeElement === button, modal = $('#ctxModal');
  const context = selection.context, operation = beginMirrorSubmission(selection, context);
  if (!operation) return;
  let destination;
  try {
    // The lock disables the button and the reload removes it. Keep focus inside the dialog
    // only while the user has not moved on to another control.
    if (focused && (document.activeElement === button || document.activeElement === document.body)) {
      modal.focus({ preventScroll: true });
      if (!operation.current() || selection.phase !== 'ready' || !button.isConnected) return;
    }
    await api('/api/track/answer', { method: 'POST', ...jsonOpts({ case_id: context.caseId, canvas_id: context.canvasId || 0,
      anchor_id: String(selection.flowId), direction: role, verdict, mark, flow_ids: verdict === 'chosen' ? ids.split(',') : [],
      review_token: selection.data.review.token }) });
    if (!operation.canRefresh()) return;
    const picks = $$('#ctxTbody .ctx-ck:checked').map(box => box.dataset.id), scroll = $('#ctxTableScroll').scrollTop;
    if (operation.current()) selection.reloadingDecision = true;
    await loadGraph();
    if (!operation.current()) return;
    selection.keepPicks = picks;
    // A second load can inherit the same lock. Only this load owns the return focus.
    const pending = loadContext(), reload = state.ctx;
    await pending;
    if (state.ctx !== reload || !operation.reloaded() || reload.phase !== 'ready') return;
    $('#ctxTableScroll').scrollTop = scroll;
    const list = $(`#ctxSuggest [data-trace-list="${role}"]`);
    destination = list?.querySelector(`[data-trace-answer="${verdict === 'open' ? 'unknown' : 'open'}"]`) || list;
  } catch (error) {
    if (operation.current()) {
      toast(error.message || '认定未完成', 'err');
      destination = button;
    }
  } finally {
    operation.release();
    if (focused && document.activeElement === modal && contextIsCurrent(state.ctx, context)
        && destination?.isConnected && !destination.disabled) destination.focus();
  }
}

function renderSuggestions(rows) {
  const wrap = $('#ctxSuggest'), selection = state.ctx, context = selection.context;
  stopContextExplanations(selection);
  if (selection.range?.notice) { wrap.textContent = ''; return; }
  const visible = new Set(rows.map(row => String(row.id))), suggestions = selection.data.suggestions || {};
  const anchorScope = selection.mode === 'all' ? visible : new Set(
    visibleContextRows({ ...selection, mode: 'all' }).map(row => String(row.id)));
  const completeWindow = anchorScope.size === selection.data.rows.length;
  const { review } = selection.data;
  const ref = review.reference;
  const recorded = selection.mode === 'source' ? '' :
    recordedDestinationMarkup(review.recorded_destination, anchorScope)
    || reportedDestinationMarkup(review.reported_destination, anchorScope);
  const sourceDestination = selection.mode === 'source' ? '' :
    sourceRecordedDestinationMarkup(review.source_recorded_destination, anchorScope)
    || (completeWindow ? pendingRecordedDestinationMarkup(review.source_recorded_destination_pending) : '');
  const describeLocation = item => [item.filename, originalSheetName(item), `原行 ${item.source_row}`].filter(Boolean).join(' · ');
  const checkNames = { ledger_roles: '收付角色', currency_amount: '同币金额', order: '时序',
    own_balance: '本方余额', adjacent_balances: '对侧余额', interval_records: '区间流水' };
  const group = (role, title) => {
    // A traced step with nothing to decide shows no dot; its basis is named here so it never reads as decided.
    const step = completeWindow && !selection.edge && (review.trace_steps || []).find(entry => entry.direction === role);
    const list = (suggestions[role + 's'] || []).map((item, index) => {
      const ids = (item.ids || []).map(String).filter(id => visible.has(id));
      if (!ids.length && contextFiltered(selection)) return '';
      const complete = completeWindow && ids.length === item.ids.length
        && (item.anchor_ids || []).every(id => anchorScope.has(String(id)));
      const scopeNotice = complete ? '' : ids.length ? '筛选后只显示部分相关流水。' : '当前范围没有对应流水。';
      const refuted = !selection.edge && review.trace_steps?.some(step =>
        step.direction === role && step.status === 'pending' && step.rule === 'original_refuted'
        && step.row_ids?.some(id => ids.includes(String(id))));
      const basis = complete && !refuted ? item.evidence?.basis : '';
      const locations = complete ? (item.evidence?.locations || []).slice(0, 2).map(describeLocation) : [];
      const checks = complete && item.score != null ? Object.entries(item.evidence?.checks || {}) : [];
      const gaps = checks.filter(([name, passed]) => !passed && checkNames[name]).map(([name]) => checkNames[name]);
      const scoreNote = checks.length ? ` 核对通过 ${checks.filter(([, passed]) => passed).length}/${checks.length} 项${gaps.length ? `，待核${gaps.join('、')}` : ''}。` : '';
      const allocation = complete && (refuted ? '原件与自动对应的结果不符，已保留各笔收支。' : item.evidence?.judgment);
      const receipt = selection.fieldReceipt;
      const fieldCheck = receipt && ids.includes(receipt.flow_id)
        ? `<span class="sg-field-receipt">${esc(contextFieldReviewLabel(receipt))}</span>` : '';
      const description = `ctx-clue-${role}-${index}`;
      return `<div class="sg-entry"><button class="sg-item" type="button" data-key="${role}-${index}" data-ids="${esc(ids.join(','))}"
        aria-pressed="false" aria-describedby="${description}"><span class="sg-main"><b>${esc(item.name || '未提供户名')}</b></span>
        <span class="sg-score sg-check-rate">核对通过率 <b>${esc(complete && item.score != null ? `${item.score}%` : '—')}</b></span>
        <span class="sg-basis">${role === 'source' ? '转入 ' : '转出 '}${esc(contextAccount(selection.data.anchor, role === 'source' ? 'payer' : 'payee'))}${complete && item.total != null ? ` · ${fmtCount(item.cnt)} 笔 ${moneyHtml(item.total, item.currency)}` : ''}</span>
        ${allocation ? `<span class="sg-allocation">${esc(allocation)}</span>` : ''}
        <span class="sg-evidence" hidden>${esc((basis || '可回查高亮的原始记录。') + scoreNote)}${locations.length ? `<br>${esc(locations.join('；'))}` : ''}
        ${fieldCheck}</span></button>
        <p id="${description}" class="sg-judgment" role="status">${esc(scopeNotice)}</p>${
          complete ? traceAnswerMarkup(step?.answer, role, ids) : ''}</div>`;
    }).join('');
    const settled = step?.status === 'none';
    const reviewedRange = step?.status === 'pending' && (step.route_result === 'range' || step.conditional_range === true) || step?.conditional_range === true;
    const proof = (step?.status === 'proven' || reviewedRange) && !step.withdrawn && visible.has(String(selection.flowId))
      && step.row_ids?.length && step.row_ids.every(id => visible.has(String(id))) && step.proof;
    const refusal = step?.rule === 'original_refuted' && !step.row_ids?.some(id => visible.has(String(id)))
      ? '<p class="sg-step-proof">原件与自动对应结果不符，未按这一步追加流水。</p>'
      : step?.status === 'pending' && step.rule === 'payment_returned'
        ? '<p class="sg-step-proof">有支出可能已退回，去向待核。请核对付款和退回记录，退回款的去向从该笔入账另查。</p>'
      : settled && step.until ? `<p class="sg-step-proof">本笔全额留存在账上，直到 ${esc(step.until)} 的下一笔转出。之后的去向待核。</p>` : '';
    const withdrawn = step?.rule === 'destination_withdrawn'
      ? `<p class="sg-step-proof">此前选定的${role === 'source' ? '入账' : '出账'}所属批次已撤回。</p>` : '';
    const grade = proof && Number.isInteger(proof.score) && proof.sentence
      ? `<p class="sg-step-proof"><b>${proof.grade === 'amount_match' ? '金额对应' : proof.grade === 'balance_partial' ? '部分对应' : proof.grade === 'balance_range' ? '区间已核实程度' : '余额核对'} ${esc(proof.score)} 分</b> · ${esc(proof.sentence)}</p>`
      : '';
    const allocations = proof && reviewedRange && Array.isArray(proof.allocations)
      ? proof.allocations.filter(row => step.row_ids.includes(row.flow_id)).map(row =>
        `<p class="sg-step-proof">原第 ${esc(row.source_row)} 行 · 本笔可分配 ${moneyHtml(row.lower, proof.currency)} 至 ${moneyHtml(row.upper, proof.currency)}</p>`).join('') : '';
    const empty = selection.edge && !ref ? '在明细中选择「以此笔追踪」'
      : settled && step.ledger_end ? ledgerEndText(step.ledger_end, role)
      : completeWindow && selection.data.review.principal?.[role]?.reasons?.includes('own_ledger_anchor_missing')
        ? `本案没有${role === 'source' ? '付款方' : '收款方'}的本方账簿，或其中没有可核实的本笔记录。` : '当前范围没有相应流水。';
    const absence = role === 'target' && !sourceDestination && !recorded && !list && completeWindow && selection.mode !== 'source'
      ? review.recorded_destination_absence : null;
    const scoped = absence && anchorScope.has(String(selection.data.anchor.id)) ? `<section>
      <p>原表第 ${esc(absence.first_row)} 至 ${esc(absence.last_row)} 行已查阅。
      依同一本方账簿、同币种和第 ${esc(absence.clock_column)} 列原报交易时间核对 ${esc(absence.matching_rows)} 条原行，
      在此范围内未找到本笔之后的已记录出账。账期覆盖和实际资金归属仍待核。</p>
      <button type="button" class="btn small" data-destination-original="${esc(selection.data.anchor.id)}">查看原第 ${esc(absence.anchor_row)} 行</button>
    </section>` : '';
    const observed = role === 'target' ? sourceDestination + (recorded || scoped) : '';
    return `<section class="sgroup"><h3 class="sg-title">${title}</h3>
      <div class="sg-items" tabindex="0" role="region" aria-label="${title}列表" data-trace-list="${role}">${step?.answer?.open ? '' : traceAnswerMarkup(step?.answer, role)}${refusal}${withdrawn}${grade}${allocations}${observed}${list || (refusal || withdrawn || observed || grade ? '' : `<p class="sg-empty">${empty}</p>`)}${
        step?.answer?.open ? traceAnswerMarkup(step.answer, role) : ''}</div></section>`;
  };
  // Paged decisions and whole-group writes may cover rows outside this cut.
  const within = groups => groups?.filter(group => group.member_ids.every(id => anchorScope.has(String(id))));
  const scoped = contextFiltered(selection) ? { ...selection, data: {
    mirror_groups: within(selection.data.mirror_groups), same_side_groups: within(selection.data.same_side_groups),
  } } : selection;
  const pairs = mirrorGroupMarkup(scoped, visible) + sameSideGroupMarkup(scoped, visible);
  wrap.innerHTML = pairs + group('source', '来源') + group('target', '去向');
  wrap.querySelectorAll('[data-trace-answer]').forEach(button => {
    // Holding Enter must not activate the replacement action.
    button.onkeydown = event => { if (event.key === 'Enter' && event.repeat) event.preventDefault(); };
    button.onclick = () => {
      if (!contextIsCurrent(selection, context) || selection.phase !== 'ready' || !button.isConnected || button.disabled) return;
      void submitTraceAnswer(selection, button);
    };
  });
  wrap.querySelectorAll('[data-same-side]').forEach(button => {
    button.onclick = () => {
      if (!contextIsCurrent(selection, context) || selection.phase !== 'ready' || !button.isConnected || button.disabled) return;
      void submitSameSideDecision(selection, button.dataset.group, button.dataset.sameSide, [button.dataset.left, button.dataset.right]);
    };
  });
  wrap.querySelectorAll('[data-same-side-group-verdict]').forEach(button => {
    button.onclick = () => {
      if (!contextIsCurrent(selection, context) || selection.phase !== 'ready' || !button.isConnected || button.disabled) return;
      void submitSameSideDecision(selection, button.dataset.group, button.dataset.sameSideGroupVerdict, null, 'group');
    };
  });
  wrap.querySelectorAll('[data-same-side-page]').forEach(button => {
    button.onclick = () => {
      if (!contextIsCurrent(selection, context) || selection.phase !== 'ready' || !button.isConnected || button.disabled) return;
      void loadSameSidePairPage(selection, button.dataset.group, Number(button.dataset.sameSidePage));
    };
  });
  [...wrap.querySelectorAll('.sg-item')].filter(button => button.dataset.mirrorVerdict).forEach(button => {
    button.onclick = () => {
      if (!contextIsCurrent(selection, context) || selection.phase !== 'ready' || !button.isConnected || button.disabled) return;
      void submitMirrorDecision(selection, button.dataset.group, button.dataset.mirrorVerdict);
    };
  });
  wrap.querySelectorAll('[data-mirror-pair]').forEach(button => {
    button.onclick = () => {
      if (!contextIsCurrent(selection, context) || selection.phase !== 'ready' || !button.isConnected || button.disabled) return;
      void submitMirrorDecision(selection, button.dataset.group, button.dataset.mirrorPair, [button.dataset.payer, button.dataset.payee]);
    };
  });
  const couplePicks = key => [...wrap.querySelectorAll('[data-couple-pick]')].filter(box => box.dataset.group === key && box.checked);
  wrap.querySelectorAll('[data-couple-pick]').forEach(box => {
    box.onchange = () => {
      // Kept with the window: drawing the column again must not mark what was left out.
      (selection.coupleLeft ||= new Set())[box.checked ? 'delete' : 'add'](box.dataset.couplePick);
      const count = couplePicks(box.dataset.group).length;
      wrap.querySelectorAll('[data-couple-count]').forEach(node => {
        if (node.dataset.coupleCount === box.dataset.group) node.textContent = `已选 ${fmtCount(count)} 笔`;
      });
    };
  });
  wrap.querySelectorAll('[data-couple-verdict]').forEach(button => {
    button.onclick = () => {
      if (!contextIsCurrent(selection, context) || selection.phase !== 'ready' || !button.isConnected || button.disabled) return;
      const picked = couplePicks(button.dataset.group).map(box => ({ group_key: box.dataset.couplePick, payer_id: box.dataset.payer, payee_id: box.dataset.payee }));
      if (!picked.length) { toast('请至少勾选一笔', 'err'); return; }
      void submitMirrorDecision(selection, button.dataset.group, button.dataset.coupleVerdict, null, picked);
    };
  });
  wrap.querySelectorAll('[data-mirror-page]').forEach(button => {
    button.onclick = () => {
      if (!contextIsCurrent(selection, context) || selection.phase !== 'ready' || !button.isConnected || button.disabled) return;
      void loadMirrorPairPage(selection, button.dataset.group, Number(button.dataset.mirrorPage));
    };
  });
  wrap.querySelectorAll('[data-destination-original]').forEach(button => {
    button.onclick = () => {
      if (contextIsCurrent(selection, context) && contextEdgeIsCurrent(selection) && selection.phase === 'ready' && button.isConnected) {
        void openContextRecord(button.dataset.destinationOriginal, button);
      }
    };
  });
  const buttons = [...wrap.querySelectorAll('.sg-item')].filter(button => !button.dataset.mirrorVerdict);
  const explain = completeWindow ? bindContextExplanations(selection, buttons, suggestions) : null;
  buttons.forEach(button => {
    button.onclick = () => {
      if (!contextIsCurrent(selection, context) || !contextEdgeIsCurrent(selection)
        || selection.phase !== 'ready' || !button.isConnected || button.disabled) return;
      if (selection.clue?.key === button.dataset.key) selection.clue = null;
      else selection.clue = { key: button.dataset.key, ids: button.dataset.ids.split(',').filter(Boolean) };
      syncContextSelection();
      $('#ctxTrackStatus').textContent = !selection.clue ? '' : selection.clue.ids.length
        ? `已定位 ${selection.clue.ids.length} 条流水` : '当前范围没有对应流水。';
      const row = $('#ctxTbody .clue-row'), viewport = $('#ctxTableScroll'), header = $('#ctxTable thead');
      if (row?.getBoundingClientRect && header) {
        viewport.scrollTop += row.getBoundingClientRect().top - viewport.getBoundingClientRect().top - header.offsetHeight;
      }
      if (selection.clue) explain?.(button, true);
    };
  });
}

let modelTrialCapability;
let trialLedgerLookupRequest;

function contextModelTrialStatus() {
  modelTrialCapability ??= fetch('/api/v1/model-trial/status')
    .then(response => response.ok ? response.json() : null).catch(() => null);
  return modelTrialCapability;
}

async function trialEnabled() {
  return (await contextModelTrialStatus())?.enabled === true;
}

async function requestContextReview(selection, body, signal, ordinary = false) {
  const { caseId } = selection.context;
  const action = ordinary ? 'review-assistance' : 'review-model-trial';
  const response = await fetch(`/api/v1/cases/${encodeURIComponent(caseId)}/${action}`,
    { method: 'POST', ...jsonOpts(body), signal });
  const data = await response.json();
  if (!response.ok) {
    throw Object.assign(new Error(data.error?.message || '本机复核暂不可用。'),
      { status: response.status, waits: data.error?.code === 'case_waits' });
  }
  const value = ordinary ? { packet: data } : data;
  const facts = value.packet.facts;
  if (String(facts.case_id) !== String(caseId) || facts.kind !== body.kind
    || facts.revision !== selection.data.analysis_revision || facts.anchor_id !== (body.anchor_id ?? null)
    || (facts.group_flow_id ?? null) !== (body.group_flow_id ?? null)
    || JSON.stringify(facts.group_flow_ids ?? []) !== JSON.stringify(body.group_flow_ids ?? [])
    || JSON.stringify(facts.selected_source_flow_ids ?? []) !== JSON.stringify(body.source_flow_ids ?? [])
    || JSON.stringify(facts.selected_target_flow_ids ?? []) !== JSON.stringify(body.target_flow_ids ?? [])
    || (facts.ledger_scope_id ?? null) !== (body.ledger_binding?.scope_id ?? null)
    || String(facts.canvas_id ?? 0) !== body.canvas_id) throw new Error('核对范围已变化，请重新打开。');
  return value;
}

function stopContextExplanations(selection) {
  const batch = selection?.explanationBatch;
  if (!batch) return;
  batch.observer?.disconnect();
  batch.controller.abort();
  selection.explanationBatch = null;
}

function bindContextExplanations(selection, buttons, suggestions) {
  if (!window.FundsDesktopPreferences || !buttons.length || !selection.data.review.token) return null;
  const batch = { controller: new AbortController(), observer: null };
  selection.explanationBatch = batch;
  const { context, load } = selection, reviewToken = selection.data.review.token;
  const completed = selection.clueReviews ??= new Map();
  const queued = new Map(), visible = new Set();
  let queue = Promise.resolve();
  const current = button => button.isConnected && contextIsCurrent(selection, context) && contextEdgeIsCurrent(selection)
    && selection.phase === 'ready' && selection.load === load && selection.data.review.token === reviewToken
    && selection.explanationBatch === batch && !batch.controller.signal.aborted;
  const schedule = (button, selected = false) => {
    if (!current(button)) return;
    const [role, index] = button.dataset.key.split('-');
    const clue = suggestions[role + 's']?.[Number(index)];
    if (!clue?.ids?.length || !button.dataset.ids || button.dataset.ids.split(',').length !== clue.ids.length) return;
    const identity = JSON.stringify([reviewToken, role, clue.ids, selection.ledgerBinding ?? null]);
    const output = button.parentElement.querySelector('.sg-judgment');
    if (completed.has(identity)) {
      output.textContent = completed.get(identity);
      return;
    }
    if (queued.has(identity)) {
      if (selected) queued.set(identity, true);
      return;
    }
    queued.set(identity, selected);
    queue = queue.then(async () => {
      const status = await contextModelTrialStatus();
      if (!status?.enabled || !status.configured || !current(button) || !queued.get(identity) && !visible.has(button)) return;
      const body = { kind: 'trace_' + role, explain: true, review_token: reviewToken, canvas_id: String(context.canvasId || 0),
        group_flow_id: String(clue.ids[0]), ...(selection.edge ? {} : { anchor_id: String(selection.flowId) }),
        ...(selection.ledgerBinding ? { ledger_binding: selection.ledgerBinding } : {}) };
      const value = await requestContextReview(selection, body, batch.controller.signal);
      if (!current(button)) return;
      if (['qwen35-9b', 'qwen35-4b'].includes(value.explanation_model) && value.explanation_calls > 0 && value.explanation) {
        completed.set(identity, value.explanation);
        output.textContent = value.explanation;
      } else {
        output.textContent = '说明暂未通过核对。';
      }
    }).catch(() => {
      if (current(button)) output.textContent = '说明暂不可用。';
    }).finally(() => { queued.delete(identity); });
  };
  if (typeof IntersectionObserver === 'function') {
    batch.observer = new IntersectionObserver(entries => {
      for (const { target, isIntersecting, intersectionRatio } of entries) {
        if (isIntersecting && intersectionRatio >= 0.5) {
          visible.add(target);
          schedule(target);
        } else visible.delete(target);
      }
    }, { threshold: 0.5 });
    buttons.forEach(button => batch.observer.observe(button));
  }
  return schedule;
}

function resetTrialLedgerLookup(resetFields = true) {
  trialLedgerLookupRequest?.abort();
  trialLedgerLookupRequest = null;
  if (resetFields) $('#trialLedgerForm')?.reset?.();
  const button = $('#trialLedgerForm button[type=submit]');
  if (button) button.disabled = false;
  const status = $('#trialLedgerStatus');
  if (status) status.textContent = '';
  $('#trialLedgerResults')?.replaceChildren?.();
}

function bindTrialLedgerLookup() {
  const section = $('#trialLedgerLookup'), form = $('#trialLedgerForm');
  if (!section || !form || !window.FundsDesktopPreferences) return;
  let generation = caseContext().generation;
  window.addEventListener('funds:feedback-binding', event => {
    if (event.detail.generation === generation) return;
    generation = event.detail.generation;
    resetTrialLedgerLookup();
  });
  void trialEnabled().then(enabled => { section.hidden = !enabled; });
  const status = $('#trialLedgerStatus'), output = $('#trialLedgerResults'), submit = form.querySelector('button[type=submit]');
  form.onsubmit = async event => {
    event.preventDefault();
    const context = caseContext(), lookup = Object.fromEntries(new FormData(form));
    const url = `/api/v1/cases/${encodeURIComponent(context.caseId)}/trace-ledgers`;
    form.action = url;
    trialLedgerLookupRequest?.abort();
    const controller = new AbortController();
    trialLedgerLookupRequest = controller;
    const live = () => isCurrentCase(context, false) && trialLedgerLookupRequest === controller && !controller.signal.aborted;
    output.replaceChildren(); status.textContent = '正在回查本案账簿登记…'; submit.disabled = true;
    try {
      const response = await fetch(url, { method: 'POST', ...jsonOpts(lookup), signal: controller.signal });
      const data = await response.json();
      if (!live()) return;
      if (!response.ok) { status.textContent = data.error?.message || '账簿查询未完成。'; return; }
      if (String(data.case_id) !== String(context.caseId)) return;
      const labels = {found: '已查到有登记原据的账簿。', multiple_ledgers: '有多个登记，请选择实际要查的账簿。',
        scope_limited: '登记原件范围未查全，留待核。', evidence_missing: '缺少该卡号或户名的有效账簿登记。',
        period_unproved: '原件未证明所选完整期间的账簿关系。', book_unavailable: '已找到登记，该期间尚无对应原账流水。',
        partial_card: '卡号不完整，请输入登记原件中的完整卡号。'};
      status.textContent = labels[data.status] || '账簿关系待核。';
      const observations = data.source_observations;
      if (observations) {
        for (const match of observations.matches) {
          if (!/^[0-9a-f]{32}$/.test(match.source_id)) continue;
          const branch = document.createElement('details'), title = document.createElement('summary');
          branch.open = true;
          const snapshot = match.role === 'account_snapshot';
          const accountScope = match.account_column
            ? `，原卡号第 ${match.card_column} 列、原账号第 ${match.account_column} 列` : '';
          title.textContent = snapshot ? `开户资料 · ${match.matching_rows} 条原行`
            : match.role === 'matching_card_account' ? `卡号和账号均相符 · ${match.matching_rows} 条流水原行`
            : match.role === 'matching_registered_account' ? `同开户资料账号与币种 · ${match.matching_rows} 条流水原行${match.rows_without_full_card ? `，其中 ${match.rows_without_full_card} 行缺完整本方卡号` : ''}`
            : match.role === 'query_name'
            ? `查询姓名列命中 ${match.matching_rows} 条原行，涉及 ${match.distinct_cards} 个本方卡号${match.rows_without_full_card ? `，其中 ${match.rows_without_full_card} 行缺完整卡号` : ''}`
            : `本方卡号列命中 ${match.matching_rows} 条原行`;
          if (match.distinct_accounts > 1) title.textContent += `，涉及 ${match.distinct_accounts} 个原账号`;
          const scope = document.createElement('p'), original = document.createElement('a');
          const scopeTitle = snapshot ? '关系有效期待核' : match.account_column ? '所查日期内的原流水' : '所选期间';
          scope.textContent = `${scopeTitle} · 表头第 ${match.header_row} 行第 ${match.match_column} 列${accountScope || (match.role === 'query_name' ? `，本方卡号第 ${match.card_column} 列` : '')} · `;
          original.href = `/api/v1/cases/${encodeURIComponent(context.caseId)}/sources/${encodeURIComponent(match.source_id)}/member-file?${new URLSearchParams({ member_path: match.member_path })}`;
          original.download = ''; original.textContent = match.account_column ? '查看来源原件' : '查看来源工作簿';
          scope.append(original); branch.append(title, scope);
          const examples = document.createElement('ul');
          for (const row of match.examples) {
            const item = document.createElement('li');
            const label = [`原始第 ${row.source_row} 行`,
              (match.role === 'query_name' || accountScope) && row.card_suffix && `卡号尾号 ${row.card_suffix}`,
              row.account && `原账号 ${row.account}`,
              row.card_equals_account && '开户资料的卡号和账号原值相同',
              row.clock, row.direction === 'in' ? '入账' : row.direction === 'out' ? '出账' : ''].filter(Boolean).join(' · ');
            if (/^[1-9][0-9]*$/.test(row.flow_id ?? '')) {
              const button = document.createElement('button');
              button.type = 'button'; button.className = 'btn small'; button.textContent = label;
              button.onclick = () => live() && openContext(row.flow_id);
              item.append(button);
            } else item.textContent = label;
            examples.append(item);
          }
          branch.append(examples);
          if (snapshot && match.registration_columns) {
            const cols = match.registration_columns, note = document.createElement('p');
            note.textContent = `第 ${cols.opening}、${cols.closing}、${cols.last_transaction} 列各记开户、销户及最后交易时间。交易时的卡账适用关系待核。`;
            branch.append(note);
          }
          if (match.account_column && match.matching_rows > match.examples.length) {
            const sample = document.createElement('p');
            sample.textContent = `当前列出 ${match.examples.length} 条原行，其余可查来源原件。`;
            branch.append(sample);
          }
          output.append(branch);
        }
        if (!observations.complete) {
          const note = document.createElement('p');
          note.textContent = '原件查找范围未查全，以上为已核位置。';
          output.append(note);
        }
      }
      for (const choice of data.choices) {
        const branch = document.createElement('details'), title = document.createElement('summary');
        title.textContent = `${choice.name} · ${choice.issuer} · ${choice.account}`;
        branch.append(title);
        for (const proof of choice.proofs) {
          const origin = document.createElement('p'), link = document.createElement('a');
          origin.textContent = `${proof.member_path} · 原行 ${proof.source_row} · ${proof.valid_from} 至 ${proof.valid_until} · `;
          link.href = `/api/v1/cases/${encodeURIComponent(context.caseId)}/sources/${encodeURIComponent(proof.source_id)}/member-file?${new URLSearchParams({ member_path: proof.member_path })}`;
          link.download = ''; link.textContent = '下载登记原件';
          origin.append(link); branch.append(origin);
        }
        if (data.coverage_complete && choice.covers_period) {
          for (const row of choice.rows) {
            const button = document.createElement('button');
            button.type = 'button'; button.className = 'btn small';
            button.textContent = `${row.clock} · ${row.direction === 'out' ? '出账' : '入账'} ${row.currency} ${row.amount}`;
            button.onclick = () => live() && openContext(row.id, null, null, { lookup, scope_id: choice.scope_id });
            branch.append(button);
          }
        }
        output.append(branch);
      }
    } catch (error) {
      if (live()) status.textContent = '账簿查询未完成，请重新读取。';
    } finally {
      if (live()) submit.disabled = false;
    }
  };
  form.oninput = () => {
    trialLedgerLookupRequest?.abort();
    output.replaceChildren(); status.textContent = ''; submit.disabled = false;
  };
}

// A successful settlement check replaces a competing group with a two-member
// event. Only the receipt issued for this card can link the two revisions.
function confirmedContextPair(previous, card, position) {
  const anchor = String(previous.anchor.id), receipt = card.review?.pair_check_receipt;
  if (receipt?.kind === 'mirror_pair') {
    const oldGroup = previous.mirror_groups?.find(g => 'group:' + g.group_key === position && g.verdict === null);
    const group = card.mirror_groups?.find(g => g.group_key === receipt.group_key && g.verdict === 'same');
    const members = receipt.member_ids;
    if (!receipt.decision_id || receipt.position !== position || receipt.anchor_id !== anchor
      || receipt.prior_revision !== previous.analysis_revision || receipt.analysis_revision !== card.analysis_revision
      || !oldGroup || !group || !Array.isArray(members) || members.length !== 2 || new Set(members).size !== 2
      || !members.includes(anchor) || group.member_ids?.length !== 2
      || !members.every(id => oldGroup.member_ids?.includes(id) && group.member_ids.includes(id)
        && previous.rows.some(row => String(row.id) === id))) return;
    const [a, b] = members.map(id => card.rows?.find(row => String(row.id) === id));
    if (a && b && String(a.mirror_peer_id) === members[1] && String(b.mirror_peer_id) === members[0]
      && [a.mirror_role, b.mirror_role].sort().join(',') === 'folded,kept') {
      return '双方账簿已核为同一笔，金额只计一次。';
    }
    return;
  }
  const pair = card.review?.pair, sides = pair?.proof?.sides;
  if (previous.review.pair?.reason !== 'reference_reused' || receipt?.position !== position
    || receipt.prior_revision !== previous.analysis_revision || receipt.analysis_revision !== card.analysis_revision
    || receipt.anchor_id !== anchor || !receipt.event_id || receipt.event_id !== card.anchor?.event_id
    || card.anchor.event_state !== 'confirmed' || pair?.status !== 'confirmed' || pair.more
    || pair.proof?.policy !== 'registered-pair-decision-v1' || !Array.isArray(sides) || sides.length !== 2
    || !Array.isArray(receipt.member_ids) || receipt.member_ids.length !== 2) return;
  const peer = receipt.member_ids.find(id => id !== anchor);
  if (!receipt.member_ids.includes(anchor) || !previous.review.pair.candidate_ids?.includes(peer)
    || !previous.rows.some(row => String(row.id) === peer) || pair.candidate_ids?.length !== 2
    || !receipt.member_ids.every(id => pair.candidate_ids.includes(id) && sides.some(side => side.flow_id === id)
      && card.rows?.some(row => row.id === id && row.event_state === 'confirmed' && row.event_id === receipt.event_id))) return;
  const payer = sides.find(side => side.clock_kind === 'initiation');
  const payee = sides.find(side => side.clock_kind === 'credit_posting');
  if (payer?.source_row && payee?.source_row) {
    return `原件已核为同一笔 · 付款原第 ${payer.source_row} 行、收款原第 ${payee.source_row} 行。`;
  }
}

// Why a check ended without a result. A review that read the originals to the end and could not tell is finished,
// whatever class its reason has: it must not read as if it were still to come.
// That the case's books are not compared says more than how the question ended.
const contextCheckEnded = (ended, item) => item?.reason?.startsWith('ledgers_') ? item : ended || item;
function contextCheckWhy(row) {
  return { review_abstained: '已核对完，原件写的内容不足以判定', pair_nothing_written: '两行都没写对方是谁，也没有流水号',
    pair_reopened: '已撤回认定，由你判定', ledgers_pending: '等待后台核对完本案流水',
    ledgers_uncompared: '本案流水未能核对完成，可在“案件与导入”页点“重新核对”' }[row?.reason]
    || { improvable: '核对依据不足', undecidable: '原件无法确定', unfinished: '尚未查完' }[row?.reason_class];
}

// Follow just the question shown in this view. A queue ending is not a
// verification: read the result at its original business endpoint once.
function watchContextCheck(selection, check, detail = null) {
  const output = $(detail ? '#ctxRecordCheck' : '#ctxPairCheck');
  if (!output || !check.position) return;
  const secondary = !detail && selection.data.review.model_checks?.[1];
  const route = !detail && check.domain === 'trace';
  const subject = detail ? '原行对手账号或卡号列' : route ? '资金去向' : '同笔';
  const scope = detail ? '资金去向和本金归属需另行判断。' : '';
  const label = (subject, state, why, result) => {
    return state === 'pending' ? subject + (result?.reason === 'ledgers_pending' ? '待核 · ' + contextCheckWhy(result) : '核对中…')
      : state === 'verified' && result?.domain === 'trace' && result.result === 'range' ? '已核算资金区间，去向仍待确认。'
      : state === 'verified' ? subject + '已通过原件核证。' + scope
      : state === 'unavailable' && result?.retryable
        ? subject + (result.timed_out ? '核对超时' : '核对未完成') + (detail ? '，重新打开原行可重试。' : '，重新打开核对卡可重试。')
      : state === 'unavailable' ? subject + '暂无法核证。'
      : subject + '待核' + (why ? ' · ' + why : '');
  };
  const show = (state, why, result) => {
    output.dataset.state = state;
    output.textContent = label(subject, state, why, result);
  };
  // One live status and one polling budget for the two independent questions.
  const showBoth = (pair, trace, status, stopped) => {
    const describe = (name, item) => {
      const matches = row => row.domain === item.domain && row.position === item.position;
      const why = contextCheckWhy(contextCheckEnded(status?.ended?.find(matches), item));
      if (item.state !== 'pending') return label(name, item.state, why, item);
      // A queue ending can explain a refusal. Only the card can verify a result.
      if (status?.pending && !status.pending.some(matches)) {
        if (why) return label(name, 'unresolved', why);
        if (stopped !== 'unavailable') return name + '结果待回查。';
      }
      if (stopped === 'unavailable') return name + '结果暂时无法读取。';
      return stopped ? name + '尚未查完。' : label(name, item.state, '', item);
    };
    output.dataset.state = stopped || ([pair, trace].some(item => item.state === 'pending') ? 'pending'
      : pair.state === 'verified' && trace.state === 'verified' ? 'verified' : 'unresolved');
    const text = describe('同笔', pair) + '　' + describe('资金去向', trace)
      + (stopped ? '请稍后重新打开。' : '');
    if (output.textContent !== text) output.textContent = text;
  };
  if (secondary) showBoth(check, secondary);
  else show(check.state, contextCheckWhy(check), check);
  const held = () => [check, secondary].filter(item => item?.reason === 'ledgers_pending');
  if (check.state !== 'pending' && secondary?.state !== 'pending' && !held().length) return;
  const controller = selection.checkWatch = new AbortController(), { signal } = controller;
  const { context, load, data, flowId, x } = selection, { token } = data.review;
  const current = () => !signal.aborted && output.isConnected && contextIsCurrent(selection, context)
    && contextEdgeIsCurrent(selection) && selection.load === load && selection.detail === detail
    && selection.data === data && data.review.token === token && selection.checkWatch === controller;
  const same = row => row?.domain === check.domain && row.position === check.position;
  const sameTrace = row => secondary && secondary.domain === 'trace' && row?.domain === 'trace'
    && row.position === secondary.position && row.position === `step:${context.canvasId || 0}:${flowId}:target`;
  function lockPrevious() {
    if (selection.phase === 'stale') return;
    selection.phase = 'stale';
    stopContextExplanations(selection);
    selection.modelTrialRequest?.abort();
    syncContextSelection();
    $$('#ctxDetailContent button, #ctxDetailContent select').forEach(control => { control.disabled = true; });
  }
  function stale() {
    lockPrevious();
    output.dataset.state = 'stale';
    output.textContent = '核对范围已更新，请重新打开追踪核对。';
  }
  let timer, attempts = 0, waiting;
  const unfinished = () => {
    if (secondary) return showBoth(check, secondary, waiting, 'unresolved');
    output.textContent = subject + '尚未查完，请稍后重新打开。';
  };
  const schedule = () => {
    if (++attempts > 30) return unfinished();
    // Keep the 30-read limit while allowing a cold model load to outlast
    // the first 45 seconds. Polls only read state and never restart a job.
    timer = setTimeout(poll, attempts <= 6 ? 1500 : attempts <= 12 ? 3000 : 10000);
  };
  signal.addEventListener('abort', () => clearTimeout(timer), { once: true });
  async function poll() {
    if (!current()) return;
    if (selection.phase !== 'ready' || selection.mirrorSubmitting) return schedule();
    try {
      if (held().length) {
        const books = await api(`/api/graph/ledgers-unread?case_id=${encodeURIComponent(context.caseId)}`, { signal });
        if (!current()) return;
        // A large case is compared for longer than the reads below allow for: this one does not count.
        if (books.ledgers_unread === 'pending') { timer = setTimeout(poll, 3000); return; }
        for (const item of held()) delete item.reason;
        if (secondary) showBoth(check, secondary);
        else show(check.state, contextCheckWhy(check), check);
      }
      const status = await api(`/api/v1/cases/${encodeURIComponent(context.caseId)}/decisions/status`, { signal });
      if (!current()) return;
      if (selection.phase !== 'ready' || selection.mirrorSubmitting) return schedule();
      const changed = status.analysis_revision !== data.analysis_revision;
      if (changed) {
        const mirror = data.mirror_groups?.some(group => group.verdict === null && 'group:' + group.group_key === check.position);
        if (detail || route || !status.analysis_revision || (!mirror && data.review.pair?.reason !== 'reference_reused')) return stale();
        // The old ticket can identify the check but can no longer authorize edits.
        lockPrevious();
      } else if (status.pending.some(row => same(row) || sameTrace(row))) {
        if (secondary) {
          waiting = status;
          showBoth(check, secondary, status);
        }
        return schedule();
      }
      const ended = status.ended?.find(same);
      if (detail) {
        const record = await readContextRecord(selection, detail.id, signal);
        if (!current()) return;
        const receipt = record.verification;
        if (record.model_check && !same(record.model_check)) return stale();
        if (receipt?.business_status === 'verified') {
          if (receipt.flow_id !== detail.id || receipt.analysis_revision !== data.analysis_revision
            || receipt.evidence_status !== 'supported' || !['account', 'card'].includes(receipt.candidate)
            || !receipt.citation?.source_row || !receipt.citation.column) return stale();
          // Leave the user's in-progress citation and its own status untouched.
          output.dataset.state = 'verified';
          output.textContent = contextFieldReviewLabel(receipt) + scope;
          return;
        }
        if (record.model_check?.state === 'pending') return unfinished();
        show(record.model_check?.state === 'unavailable' ? 'unavailable' : 'unresolved', contextCheckWhy(ended || record.model_check), record.model_check);
      } else {
        const card = await api(`/api/context/${encodeURIComponent(flowId)}?review=true&x=${x}&${contextQuery(context)}`,
          { signal, headers: { 'X-FundsTrace-Review': token } });
        // The fresh card issues a separate review. Keep the user's original token, filters and selections.
        if (card.review?.token !== token) revokeContext(context, card.review?.token);
        if (!current()) return;
        if (String(card.anchor?.id) !== String(flowId) || String(data.anchor.id) !== String(flowId)) return stale();
        if (changed || card.analysis_revision !== data.analysis_revision) {
          if (changed && status.analysis_revision !== card.analysis_revision) return stale();
          const confirmed = confirmedContextPair(data, card, check.position);
          if (!confirmed) return stale();
          lockPrevious();
          output.dataset.state = 'verified';
          output.textContent = confirmed + '原勾选已保留，继续操作请重新打开核对。';
          if (card.review.pair_check_receipt?.kind === 'mirror_pair') await loadGraph(true, context);
          return;
        }
        const next = card.review?.model_check;
        if (!same(next)) return stale();
        const trace = route ? next : secondary && card.review.model_checks?.[1];
        if (secondary && (!same(card.review.model_checks?.[0]) || !sameTrace(trace))) return stale();
        if (trace?.state === 'verified') {
          const step = card.review.trace_steps?.find(item => item.direction === 'target');
          if (trace.position !== `step:${context.canvasId || 0}:${flowId}:target`
            || !step?.proof || step.route_result !== trace.result || !step.row_ids?.length
            || (trace.result === 'range' ? step.status !== 'pending' :
              trace.result !== 'destination' || step.status !== 'proven' || step.rule !== 'verified_balance_route')) return stale();
          data.review.trace_steps = card.review.trace_steps;
          renderSuggestions(visibleContextRows(selection));
          if (trace.result === 'destination') {
            await loadGraph(true, context);
            if (!current()) return;
          }
        }
        data.review.model_check = next;
        if (secondary) {
          data.review.model_checks = [next, trace];
          // The card can see newer work than the queue snapshot.
          const pending = next.state === 'pending' || trace.state === 'pending';
          return showBoth(next, trace, { ended: status.ended }, pending ? 'unresolved' : undefined);
        }
        if (next.state === 'pending') return unfinished();
        show(next.state, contextCheckWhy(contextCheckEnded(ended, next)), next);
      }
    } catch (error) {
      if (!current()) return;
      if (selection.phase !== 'stale' && error.waits) return schedule();
      if (selection.phase === 'stale' || error.status === 409) return stale();
      if (secondary) return showBoth(check, secondary, waiting, 'unavailable');
      show('unavailable');
    }
  }
  schedule();
}

function readContextRecord(selection, id, signal, { open = false } = {}) {
  const anchor = encodeURIComponent(selection.flowId ?? 0);
  return contextTicketRead(selection,
    `/api/context/${anchor}/record/${encodeURIComponent(id)}?${contextQuery(selection.context)}${open ? '' : '&check_only=true'}`, { signal });
}

function showOriginalRows(trigger, ids, edge = null, citation = null) {
  if (!trigger.isConnected || !ids.length || document.querySelector('dialog.flow-original[open]')) return;
  const context = caseContext(), view = state.graphView, revision = view.revision;
  const {analysis_revision, membership_digest} = state.lastGraph;
  const current = () => trigger.isConnected && isCurrentCase(context) && view === state.graphView &&
    revision === view.revision && analysis_revision === state.lastGraph?.analysis_revision &&
    membership_digest === state.lastGraph?.membership_digest && (!edge || edgeWorkspaceIsCurrent(edge))
    && (!citation || citation.current());
  const scope = {case_id:context.caseId, canvas_id:context.canvasId || 0, analysis_revision, membership_digest, tracked:!!edge};
  if (citation) scope.citation = citation.binding;
  const read = async (url, options) => {
    const result = await api(url, options);
    if (result.citation?.reference !== citation.binding.reference || result.citation.label !== citation.label)
      throw Object.assign(new Error('原件引用不符'), {status:409});
    return result;
  };
  window.FundsOriginalSheet.open({trigger, ids:[...new Set(ids.map(String))], context, current, api:citation ? read : api, scope});
}

// A text table has no sheet: the name it is kept under says nothing to a reader.
function originalSheetName(original) {
  return original.sheet || (original.member_path === 'table.csv' && /\.(csv|tsv|txt)$/i.test(original.filename || '') ? '' : original.member_path);
}
function contextOriginalMarkup(original) {
  return `<article>
    <p>${[original.filename, originalSheetName(original)].filter(Boolean).map(esc).join(' · ')} · 原行 ${esc(original.source_row)}</p>
    ${original.download_url ? `<a class="btn small" href="${esc(original.download_url)}" download>保存原件副本</a>` : ''}
    <dl>${(original.cells || []).map(cell => `<dt>${esc(cell.header)}</dt><dd>${esc(cell.value || '—')}</dd>`).join('')}</dl></article>`;
}

function renderContextModelTrial(wrap, selection, detail) {
  if (!window.FundsDesktopPreferences || !selection.data.review?.token) return;
  const completeWindow = visibleContextRows({ ...selection, mode: 'all' }).length === selection.data.rows.length;
  if (!completeWindow || (!selection.edge && detail.id !== String(selection.flowId))) return;
  const context = selection.context, review = selection.data.review, load = selection.load;
  const choices = selection.edge ? [] : [{ kind: 'pair', label: '同笔候选' }];
  const singleClues = [];
  for (const direction of ['source', 'target']) {
    const items = selection.data.suggestions?.[direction + 's'] || [];
    const name = direction === 'source' ? '来源' : '去向';
    const grouped = [...new Set(items.flatMap(item => (item.ids || []).map(String)))];
    if (items.length > 1 && grouped.length <= 50)
      choices.push({ kind: 'trace_' + direction, group_flow_ids: grouped, label: `合并核证当前 ${grouped.length} 笔${name}` });
    if (!selection.edge) items.forEach((clue, index) => {
      if (clue.ids?.length === 1 && clue.anchor_ids?.length === 1) {
        singleClues.push({ kind: 'trace_' + direction, group_flow_id: String(clue.ids[0]),
          label: `核对第 ${index + 1} 项${name}线索` });
      }
    });
  }
  const anchor = selection.data.anchor;
  const jointRows = [...new Map([anchor, ...(selection.data.rows || [])].filter(row =>
    row?.id && anchor?.self_account && row.self_account === anchor.self_account
    && ((row.payer_account === anchor.self_account) !== (row.payee_account === anchor.self_account)))
    .map(row => [String(row.id), row])).values()];
  const incoming = jointRows.filter(row => row.payee_account === anchor.self_account);
  const outgoing = jointRows.filter(row => row.payer_account === anchor.self_account);
  const positive = row => typeof row?.amount === 'string' && /^\d+\.\d{2}$/.test(row.amount) && /[1-9]/.test(row.amount);
  const zero = row => row?.amount === '0.00';
  const ordinaryJoint = !selection.edge && !selection.ledgerBinding
    && (positive(anchor) || (zero(anchor) && outgoing.some(row => row.id === anchor.id)))
    && incoming.filter(positive).length >= 2 && outgoing.filter(row => positive(row) || zero(row)).length >= 2;
  if (!selection.edge && incoming.length && outgoing.length && jointRows.length > 2) {
    const kind = anchor.payer_account === anchor.self_account ? 'trace_source' : 'trace_target';
    choices.push({ kind, joint: true, label: '合并核证所选入账与出账' });
  }
  choices.push(...singleClues);
  if (!choices.length) return;
  const section = document.createElement('details');
  section.className = 'context-review-actions';
  section.hidden = true;
  const title = document.createElement('summary');
  title.textContent = '同笔与组合核证';
  const label = document.createElement('label'), picker = document.createElement('select');
  label.textContent = '核对事项 ';
  choices.forEach((choice, index) => {
    const option = document.createElement('option');
    option.value = String(index); option.textContent = choice.label; picker.append(option);
  });
  label.append(picker);
  const button = document.createElement('button'), status = document.createElement('p'), result = document.createElement('div');
  button.className = 'btn small';
  button.type = 'button';
  button.textContent = '核证当前事项';
  status.setAttribute('role', 'status');
  const joint = document.createElement('div');
  const unavailableOrdinary = [];
  joint.hidden = true;
  for (const [role, label, rows] of [['source', '本账入账', incoming], ['target', '本账出账', outgoing]]) {
    const fieldset = document.createElement('fieldset'), legend = document.createElement('legend');
    legend.textContent = label; fieldset.append(legend);
    for (const row of rows) {
      const item = document.createElement('label'), input = document.createElement('input');
      input.type = 'checkbox'; input.name = role; input.value = String(row.id);
      input.checked = input.disabled = String(row.id) === String(selection.flowId);
      item.append(input, ` ${fmtTradeTime(row) || '时刻待核'} · ${row.currency} ${row.amount}`);
      if (!positive(row) && !(role === 'target' && zero(row))) unavailableOrdinary.push(item);
      fieldset.append(item);
    }
    joint.append(fieldset);
  }
  section.append(title, label, joint, button, status, result);
  wrap.append(section);
  const scopeCurrent = () => section.isConnected && contextIsCurrent(selection, context)
    && contextEdgeIsCurrent(selection) && selection.load === load && selection.detail === detail
    && selection.data?.review?.token === review.token;

  function upperBoundOriginal(target, packet, refs = packet.facts.target_refs) {
    const id = /^F([1-9]\d*)$/.exec(target.ref)?.[1];
    const locator = packet.records.find(record => record.id === target.ref)?.locator;
    if (!id || !refs?.includes(target.ref)
      || !(id === String(selection.flowId) || selection.data.rows.some(row => String(row.id) === id))
      || !locator?.file_url || locator.source_row !== target.source_row) return null;

    const open = document.createElement('button');
    open.type = 'button'; open.className = 'btn small';
    open.textContent = `查看原行 ${target.source_row}`;
    open.onclick = async () => {
      if (!scopeCurrent() || !open.isConnected || selection.phase !== 'ready' || open.disabled) return;
      selection.modelTrialRequest?.abort();
      const request = new AbortController();
      selection.modelTrialRequest = request;
      const current = () => scopeCurrent() && selection.modelTrialRequest === request && !request.signal.aborted;
      open.disabled = true;
      try {
        const record = await readContextRecord(selection, id, request.signal);
        if (!current()) return;
        const original = record.originals?.find(row => row.download_url === locator.file_url
          && row.member_path === locator.member_path && row.source_row === locator.source_row && row.cells?.length);
        if (!original) {
          toast('所引原行当前无法回查。', 'warn', context);
          return;
        }
        const previous = [...result.children], back = document.createElement('button'), content = document.createElement('div');
        back.type = 'button'; back.className = 'btn small'; back.textContent = '返回核证结果';
        content.innerHTML = contextOriginalMarkup(original);
        result.replaceChildren(back, content);
        back.focus();
        back.onclick = () => {
          if (!scopeCurrent() || !back.isConnected) return;
          result.replaceChildren(...previous);
          open.focus();
        };
      } catch (error) {
        if (!current()) return;
        if (error.waits) toast(error.message, 'warn', context);
        else if ([404, 409].includes(error.status)) {
          closeContext();
          toast('原件或核对范围已更新，请重新打开核对。', 'warn', context);
        } else toast('原始记录暂不可用。', 'warn', context);
      } finally {
        if (selection.modelTrialRequest === request) selection.modelTrialRequest = null;
        open.disabled = false;
      }
    };
    return open;
  }

  let ordinary = false;
  void trialEnabled().then(enabled => {
    if (!scopeCurrent()) return;
    if (enabled) {
      section.hidden = false;
      return;
    }
    if (!ordinaryJoint) return;
    ordinary = true;
    picker.value = String(choices.findIndex(choice => choice.joint));
    label.hidden = true;
    joint.hidden = false;
    unavailableOrdinary.forEach(item => { item.hidden = true; });
    title.textContent = '所选入账承接上界';
    button.textContent = '核对所选上界';
    section.hidden = false;
  });
  picker.onchange = () => {
    selection.modelTrialRequest?.abort();
    selection.modelTrialRequest = null;
    status.textContent = ''; result.replaceChildren(); button.disabled = false;
    joint.hidden = !choices[Number(picker.value)]?.joint;
  };
  joint.onchange = picker.onchange;
  button.onclick = async () => {
    if (!scopeCurrent() || selection.phase !== 'ready') return;
    selection.modelTrialRequest?.abort();
    const controller = new AbortController();
    selection.modelTrialRequest = controller;
    const current = () => scopeCurrent() && selection.modelTrialRequest === controller && !controller.signal.aborted;
    const { kind, group_flow_id, group_flow_ids, joint: useJoint } = choices[Number(picker.value)];
    const selected = role => [...joint.querySelectorAll(`input[name=${role}]:checked`)].map(input => input.value);
    const source_flow_ids = useJoint ? selected('source') : [];
    const target_flow_ids = useJoint ? selected('target') : [];
    if (ordinary && !useJoint || useJoint && (ordinary ? source_flow_ids.length !== 2 || target_flow_ids.length !== 2
      : !source_flow_ids.length || !target_flow_ids.length || source_flow_ids.length > 50 || target_flow_ids.length > 50)) {
      status.textContent = ordinary ? '请选择两条入账和两条出账。' : '请选择至少一笔入账和一笔出账，每组最多 50 笔。';
      selection.modelTrialRequest = null;
      return;
    }
    status.textContent = '正在核对当前卡…';
    result.replaceChildren(); button.disabled = true;
    const body = { kind, review_token: review.token, canvas_id: String(context.canvasId || 0),
      ...(selection.edge ? {} : { anchor_id: String(selection.flowId) }), ...(group_flow_id ? { group_flow_id } : {}),
      ...(group_flow_ids ? { group_flow_ids } : {}),
      ...(useJoint ? { source_flow_ids, target_flow_ids } : {}),
      ...(kind !== 'pair' && selection.ledgerBinding ? { ledger_binding: selection.ledgerBinding } : {}) };
    try {
      const value = await requestContextReview(selection, body, controller.signal, ordinary);
      if (!current()) return;
      const facts = value.packet.facts;
      if (ordinary) {
        const targetBound = facts.selected_target_amount_bound;
        const upper = targetBound || facts.selected_order_upper_bound;
        const refs = [...(facts.source_refs ?? []), ...(facts.target_refs ?? [])];
        const chosen = new Set([...source_flow_ids, ...target_flow_ids].map(id => `F${id}`));
        const originals = refs.map(ref => {
          const position = targetBound ? targetBound.observations.find(row => row.ref === ref)?.source_row :
            value.packet.records.find(record => record.id === ref)?.locator?.source_row;
          return upperBoundOriginal({ ref, source_row: position }, value.packet, refs);
        });
        if (!upper || refs.length !== 4 || refs.some(ref => !chosen.delete(ref)) || originals.some(item => !item)) {
          status.textContent = '所选上界或四条原位缺少可核证依据，保留待核。';
          return;
        }
        const subject = targetBound ? '所选两条出账' : '所选两条入账';
        status.textContent = upper.joint_upper == null ? '所选上界待核。请核对原行的状态或冲正记载。' :
          `${subject}合计至多承接 ${upper.currency} ${upper.joint_upper}。完整资金区间与实际本金归属待核。`;
        const condition = document.createElement('p'), locations = document.createElement('ul');
        condition.textContent = targetBound
          ? '条件是四条所选原记录有效，采用同一币种与原报金额尺度，两条出账的原报金额均为零。状态记载效力、同刻先后及结算待核。'
          : '条件是所选记录有效，金额采用同一币种及原报尺度，原报交易时钟反映资金可用先后。同一来源容量只计一次。';
        originals.forEach((original, i) => {
          const item = document.createElement('li');
          item.append(i < 2 ? '入账 ' : '出账 ', original);
          locations.append(item);
        });
        result.append(condition, locations);
        return;
      }
      const receipt = value.receipt;
      const range = receipt?.status === 'accepted' && receipt.proposition === 'conditional_range';
      const paired = receipt?.status === 'accepted' && receipt.proposition === 'same_transaction';
      const timeExclusion = value.reason === 'trace_time_exclusion';
      const orderUpper = !range && value.reason !== 'source_unavailable' ? facts.selected_order_upper_bound : null;
      const clockWindow = kind === 'pair' && Number.isInteger(facts.source_card_clock_window_seconds)
        ? facts.source_card_clock_window_seconds : null;
      const windowNote = clockWindow === null ? '' :
        `本案活动来源中，原报时刻差 ${clockWindow} 秒以内且两侧原格互指的候选${facts.candidate_total_exact ? '共' : '至少'} ${facts.candidate_total} 个，已列 ${value.packet.candidates.length} 个。`;
      const ledger = value.state === 'rule' && value.reason === 'ledger_observations_linked' && facts.ledger_correspondence;
      const otherCandidates = ledger && (facts.more_candidates ||
        value.packet.candidates.some(candidate => candidate.id !== `F${ledger.peer_id}`));
      const twoLedger = value.state === 'rule' && value.reason === 'two_ledger_rule_same' && facts.two_ledger_rule;
      status.textContent = twoLedger ? `${twoLedger.statement}（在同笔核对里改答）。` :
        range ? `按可核账面条件，可关联 ${receipt.currency} ${receipt.lower}–${receipt.upper}，实际本金归属待核。` :
        orderUpper ? `按下列条件，所选入账合计至多承接 ${orderUpper.currency} ${orderUpper.joint_upper}。实际份额待核。` :
        paired ? `已核证同笔。保留 ${receipt.observations} 条原始观察，统计一笔 ${receipt.currency} ${receipt.amount}。` :
        ledger ? ['已核实两条原行对应同一笔账面往来，交易结算待核。', windowNote,
          otherCandidates ? '其他候选的对应关系待核。' : ''].filter(Boolean).join(' ') :
        windowNote ? `${windowNote} 同笔对应待核。` :
        facts.account_pair_lead ? '两条原行按本方账号互指，账面余额各自衔接。同笔对应待核。' :
        facts.rule_reason === 'settlement_bridge_missing_correspondence' ? '缺独立清算对应表，留待核。' :
        facts.rule_reason === 'settlement_bridge_missing_scope_statement' ? '清算对应表缺适用范围及双方时钟说明，留待核。' :
        facts.rule_reason === 'source_reference_scope_nonunique' ? '原说明表明该范围的参考号可复用，缺独立对应凭据，留待核。' :
        facts.rule_reason === 'source_reference_scope_unavailable' ? '已登记的参考号适用说明无法核证，留待核。' :
        facts.rule_reason === 'source_reference_scope_unreviewed' ? '已找到本范围的参考号说明，仍需核清适用条件，留待核。' :
        facts.rule_reason === 'settlement_bridge_missing_posting_payer' ? '清算声明对应的付款原行缺失，留待核。' :
        facts.rule_reason === 'settlement_bridge_missing_posting_payee' ? '清算声明对应的收款原行缺失，留待核。' :
        facts.rule_reason?.startsWith('settlement_bridge_currency_conflict_') ? '清算原行与对应账簿原行的币种不一致，留待核。' :
        facts.rule_reason?.startsWith('settlement_bridge_amount_conflict_') ? '清算原行与对应账簿原行的金额不一致，留待核。' :
        value.reason === 'source_clock_scope_unproved' ? '原件没有证明使用同一时基，区间留待核。' :
        value.reason === 'candidate_scope_incomplete' ? '当前候选范围不完整，留待核。' :
        timeExclusion ? '原表交易时钟显示，所选出账早于所选入账。若这一时钟反映资金可用顺序，可排除这组入账为这些出账提供资金。' :
        value.reason === 'ledger_evidence_missing' ? '本方账面余额依据不足，区间保留待核。' :
        value.reason === 'source_unavailable' ? '原件无法核证，保留待核。' :
        value.state === 'rule' ? '已有核对依据。' :
        value.state === 'proposal' ? '已定位建议复查的原行。' : value.state === 'pending' ? '证据不足，保留待核。' :
          '本机模型暂不可用，可继续手动核对。';
      if (value.reason === 'source_unavailable') return;
      if (orderUpper) {
        const condition = document.createElement('p'), limits = document.createElement('ul');
        condition.textContent = '假设所选记录有效，原交易时钟反映资金可用顺序。同笔入账分给各目标的金额合计不超过该笔金额。';
        if (orderUpper.same_direction_ties) {
          condition.textContent += '所选同刻同向的原行各自保留，先后不影响上界。';
        }
        for (const target of orderUpper.targets) {
          const item = document.createElement('li');
          const original = upperBoundOriginal(target, value.packet);
          item.append(original || `原行 ${target.source_row}`,
            ` 出账单独核算，至多承接 ${orderUpper.currency} ${target.upper}。`);
          const later = target.later_source_rows;
          if (later.length) {
            const listed = later.slice(0, 3).join('、');
            item.append(`可排除较晚的入账原行 ${listed}${later.length > 3 ? ` 等 ${later.length} 行` : ''}。`);
          }
          limits.append(item);
        }
        result.append(condition, limits);
        if (useJoint && (await contextModelTrialStatus())?.configured && current()) {
          const explain = document.createElement('button'), output = document.createElement('p');
          explain.type = 'button';
          explain.className = 'btn small';
          explain.textContent = '解释这组上界';
          output.setAttribute('role', 'status');
          output.setAttribute('aria-label', '条件上界说明');
          result.append(explain, output);
          explain.onclick = async () => {
            if (!scopeCurrent() || !explain.isConnected || selection.phase !== 'ready') return;
            selection.modelTrialRequest?.abort();
            const request = new AbortController();
            selection.modelTrialRequest = request;
            const owns = () => scopeCurrent() && explain.isConnected && selection.modelTrialRequest === request
              && !request.signal.aborted;
            explain.disabled = true;
            output.textContent = '正在生成说明…';
            request.signal.addEventListener('abort', () => {
              explain.disabled = false;
              output.textContent = '';
            }, { once: true });
            const stale = () => {
              selection.modelTrialRequest = null;
              result.replaceChildren();
              status.textContent = '原件或所选流水已更新，请重新核对。';
            };
            try {
              const reply = await requestContextReview(selection, { ...body, explain: true }, request.signal);
              if (!owns()) return;
              if (reply.packet.packet_sha256 !== value.packet.packet_sha256) {
                stale();
              } else {
                output.textContent = ['qwen35-9b', 'qwen35-4b'].includes(reply.explanation_model) && reply.explanation_calls > 0 && reply.explanation
                  ? reply.explanation : '说明暂未通过核对。';
              }
            } catch (error) {
              if (!owns()) return;
              if (error.waits) output.textContent = error.message;
              else if ([404, 409].includes(error.status)) stale();
              else output.textContent = '说明暂不可用。';
            } finally {
              if (owns()) { selection.modelTrialRequest = null; explain.disabled = false; }
            }
          };
        }
      }
      if (!current()) return;
      const hasCandidateTotal = Number.isInteger(facts.candidate_total);
      if (kind === 'pair' && !paired && clockWindow === null && (!facts.local_pair_read_only || hasCandidateTotal)) {
        const note = document.createElement('p');
        const count = value.packet.candidates.length;
        note.textContent = hasCandidateTotal
          ? `已列 ${count} 个候选，共${facts.candidate_total_exact ? '' : '至少'} ${facts.candidate_total} 个。可在来源记录按原行查看。`
          : `系统在当前范围召回 ${count} 个候选${facts.more_candidates ? '（还有原行未列出）' : ''}。指定两条原行的比较可在来源记录中查看。`;
        result.append(note);
      }
      if (kind !== 'pair' && !range) {
        const checks = facts.checks || {}, reasons = facts.reasons || [], missing = [];
        if (Number.isInteger(facts.source_count) && Number.isInteger(facts.target_count)
          && facts.source_count + facts.target_count > 2) {
          const group = document.createElement('p');
          group.textContent = `本次核对 ${facts.source_count} 笔入账和 ${facts.target_count} 笔出账。`;
          result.append(group);
        }
        if (checks.own_balance === false) missing.push('本方余额是否为笔后账面余额');
        if (checks.interval_records === false) missing.push('区间内收支是否完整');
        if (checks.order === false || reasons.includes('source_clock_scope_unproved')) missing.push('可比时基或原账记账顺序');
        if (reasons.includes('cancellation_availability_not_established')) missing.push('冲正前金额的可用时点');
        if (missing.length) {
          const note = document.createElement('p');
          note.textContent = `${orderUpper ? '实际份额需核清' : '资金份额待核，需核清'}${missing.join('、')}。`;
          result.append(note);
        }
        if (reasons.includes('unresolved_source_records')) {
          const note = document.createElement('p');
          note.textContent = '案内有尚未界定账簿或时段的来源记录。';
          result.append(note);
        }
      }
      if (paired && facts.proof_clock_basis === 'incomparable') {
        const note = document.createElement('p');
        note.textContent = '清算凭据已逐侧核回。双方时钟口径不可直接比较。';
        result.append(note);
      }
      const advisory = value.packet.selection;
      const refs = range || paired ? receipt.refs
        : kind !== 'pair' ? [...(facts.source_refs || []), ...(facts.target_refs || []), ...(advisory?.refs || [])]
        : facts.ledger_correspondence ? [facts.anchor_ref, `F${facts.ledger_correspondence.peer_id}`]
        : advisory ? [advisory.choice, ...advisory.refs] : value.state === 'rule'
        ? value.packet.records.filter(item => item.id === facts.anchor_ref || item.id.startsWith('W')
          || item.structured.official_candidate).map(item => item.id)
        : [];
      if (range && receipt.evidence_window_truncated) {
        const coverage = document.createElement('p');
        coverage.textContent = `区间核证覆盖 ${receipt.ledger_rows} 条账簿原行，下列为部分回查入口。`;
        result.append(coverage);
      }
      const separate = paired && Array.isArray(facts.open_book_postings) ? facts.open_book_postings : [];
      if (paired && facts.more_open_book_postings) {
        const coverage = document.createElement('p');
        coverage.textContent = '还有其他过账待核。当前仅显示部分位置。';
        result.append(coverage);
      }
      const pendingRefs = new Set(separate.map(item => item.ref));
      for (const ref of new Set([...refs, ...pendingRefs])) {
        const entry = value.packet.records.find(item => item.id === ref), original = entry?.locator;
        if (!original?.file_url || !/^[0-9a-f]{32}$/.test(original.source_id)
          || !Number.isInteger(original.source_row) || original.source_row < 1) continue;
        const source = document.createElement('p'), link = document.createElement('a');
        const bookSide = kind !== 'pair' && (facts.source_refs?.includes(ref) ? '入账' : facts.target_refs?.includes(ref) ? '出账' : '');
        const clock = bookSide && FundsTime.text(entry.raw, entry.raw.trade_time_wall ? 'trade_time_wall' : 'trade_time');
        source.textContent = `${original.sheet || original.member_path} · 原行 ${original.source_row} · ${bookSide ? `${bookSide} · ` : ''}${clock ? `${clock} · ` : ''}`;
        if (pendingRefs.has(ref)) {
          const { reference, reason } = separate.find(item => item.ref === ref);
          const { currency, amount, balance } = entry.raw;
          const missing = reason === 'settlement_bridge_missing_posting_payer' ? '缺付款原行' :
            reason === 'settlement_bridge_missing_posting_payee' ? '缺收款原行' : '缺对向核证';
          source.textContent += `另有账面过账 ${currency} ${amount}，账面余额 ${balance}，参考号 ${reference}，${missing} · `;
        }
        const registered = `/api/v1/cases/${encodeURIComponent(context.caseId)}/sources/${original.source_id}`;
        link.href = facts.pair_proof_kind ? registered + '/member-file?' + new URLSearchParams({ member_path: original.member_path }) :
          registered + '/file';
        link.download = '';
        link.textContent = '保存原件副本';
        source.append(link); result.append(source);
      }
    } catch (error) {
      if (current()) status.textContent = error.message || '本机辅助暂不可用。';
    } finally {
      if (current()) { selection.modelTrialRequest = null; button.disabled = false; }
    }
  };
}

function renderCtxRows(rows, picked) {
  const selection = state.ctx, tracked = new Set([...state.tracked].map(String));
  const text = value => esc(value == null || value === '' ? '—' : value);
  $('#ctxTbody').innerHTML = rows.length ? rows.map(row => {
    const id = String(row.id), fields = row.review_fields || {}, relation = row.context_relation;
    const anchor = relation === 'anchor' || relation === 'same_transaction';
    const marker = anchor ? '本笔' :
      ({ same_time: '同时间', before: '之前', after: '之后', unordered: '先后不明' })[relation] || '';
    const day = fields.trade_time_precision === 'date_or_midnight' ? FundsTime.day(row) : null;
    const date = fields.trade_time_precision === 'date_or_midnight' ? day : fields.trade_time_source_date;
    const stamp = !date && /^(\d{4}-\d{2}-\d{2})[ T](.*)$/.exec(row.trade_time || '');
    const datetime = stamp ? `<span>${esc(stamp[1])}</span><span class="context-time-second">${esc(stamp[2])}</span>` : text(date || row.trade_time);
    const uncertainTime = day ? '<span class="context-ownership">时刻未证</span>' : '';
    const direction = { in: '入账', out: '出账' }[fields.book_direction];
    const basis = { source_own_endpoint: fields.book_direction === 'in' ? '据收款方' : '据付款方',
      user_word: '据您指定', balances: '据余额', amount_sign: '据金额正负' }[fields.book_direction_basis];
    const provisional = direction ? '' : { in: '入账', out: '出账' }[fields.provisional_direction];
    const directionBasis = direction && basis || provisional ? `<span class="context-ownership">${provisional ? '待认定' : basis}</span>` : '';
    const accountPair = (card, account) => `<span class="context-account-pair"><span>${text(card)}</span>
      <span class="context-overview-only"><span class="sr-only">账号 </span>${text(account)}</span></span>`;
    const counterRole = fields.counter_kind === 'account_or_card' && fields.counter_account ?
      `<span class="context-ownership">${esc(fields.counter_column || '对手账卡号')}</span>` : '';
    const checkbox = tracked.has(id) ? '<span class="ctx-on">已上图</span>' :
      `<input type="checkbox" class="ctx-ck" data-id="${esc(id)}"${row.mirror_peer_id ? ` data-mirror-peer="${esc(row.mirror_peer_id)}"` : ''} ${picked.has(id) ? 'checked' : ''}
        aria-label="选择流水 ${esc(fmtTradeTime(row))} ${esc(fields.name || id)}${mirrorRowNote(row)}">`;
    const rowClass = (anchor ? 'anchor' : '') + (foldedRow(row) ? ' mirror-folded' : '');
    return `<tr class="${rowClass.trim()}" data-flow-id="${esc(id)}">
      <td>${checkbox}</td><td class="mono">${accountPair(fields.card, fields.account)}</td><td class="mono context-account-column">${text(fields.account)}</td><td>${text(fields.name)}</td>
      <td class="context-time"><time>${datetime}</time>${uncertainTime}${marker ? `<span class="context-ownership${marker === '先后不明' || anchor ? '' : ' sr-only'}">${marker}</span>` : ''}</td>
      <td>${text(direction || provisional)}${directionBasis}</td><td class="amt">${moneyHtml(row.amount, row.currency)}</td>
      <td class="amt">${row.balance == null ? '—' : moneyHtml(row.balance, row.currency)}</td>
      <td class="mono">${accountPair(fields.counter_card, fields.counter_account)}${counterRole}</td><td class="mono context-account-column">${text(fields.counter_account)}${counterRole}</td>
      <td>${text(fields.counter_name)}</td><td class="context-summary"><span class="context-cell-value">${text(fields.remark)}</span></td><td class="context-summary"><span class="context-cell-value">${text(row.summary)}</span></td>
      <td class="context-row-action"><button type="button" class="btn small ctx-record" data-id="${esc(id)}" aria-label="明细 ${esc(fmtTradeTime(row) || id)}">明细</button>
</td></tr>`;
  }).join('') : `<tr><td colspan="${contextColumns}" class="context-empty">当前范围暂无可查看的流水</td></tr>`;
}

async function openContextRecord(id, button) {
  const selection = state.ctx;
  if (!selection?.data || selection.phase !== 'ready' || !contextIsCurrent(selection, selection.context)
      || !contextEdgeIsCurrent(selection)) return;
  const scope = visibleContextRows({ ...selection, mode: 'all' });
  if (!scope.some(row => String(row.id) === String(id))) return;
  const context = selection.context, token = selection.data.review.token;
  selection.checkWatch?.abort();
  const pairCheck = $('#ctxPairCheck');
  if (pairCheck) pairCheck.hidden = true;
  selection.modelTrialRequest?.abort();
  stopContextExplanations(selection);
  const detail = { button, id };
  selection.detail = detail;
  $('#ctxBody').hidden = true; $('#ctxDetail').hidden = false;
  $('#ctxDetailContent').textContent = '正在回查原始记录…';
  $('#ctxDetailBack').focus();
  syncContextSelection();
  const current = () => contextIsCurrent(selection, context) && contextEdgeIsCurrent(selection)
    && selection.detail === detail && selection.phase === 'ready' && selection.data?.review?.token === token;
  try {
    const record = await readContextRecord(selection, id, undefined, { open: true });
    if (!current()) return;
    const raw = (record.originals || []).map(contextOriginalMarkup).join('');
    const pair = record.pair || selection.data.review.pair || {};
    const candidateIds = new Set(pair.candidate_ids || []);
    const ledger = pair.status === 'confirmed' ? null : pair.ledger_correspondence;
    const contextRow = selection.data.rows.find(row => String(row.id) === detail.id);
    const comparison = scope.filter(row => String(row.id) !== detail.id && candidateIds.has(String(row.id)));
    if (ledger) {
      const index = comparison.findIndex(row => String(row.id) === ledger.peer_id);
      if (index > 0) comparison.unshift(...comparison.splice(index, 1));
    }
    const fields = contextRow?.review_fields;
    const clock = !contextRow?.written_midnights?.length && fields?.trade_time_source_date || fmtTradeTime(contextRow);
    const rowDescription = contextRow ? `<p>${esc(clock || '时间待核')} ·
      ${moneyHtml(contextRow.amount, contextRow.currency)} · 该记录余额 ${contextRow.balance == null ? '—' : moneyHtml(contextRow.balance, contextRow.currency)}</p>` : '';
    const comparisonTitle = '对侧原记录';
    const candidates = comparison.length ? `<section class="context-compare"><h4>${comparisonTitle}</h4>
      ${ledger ? `<p>两侧余额可核对原第 ${ledger.witness_rows.map(rows => rows.map(esc).join('、')).join(' 行及第 ')} 行。</p>` : ''}
      ${comparison.map(row => `<button type="button" class="btn small ctx-peer-record" data-id="${esc(row.id)}">
        ${ledger ? ledger.peer_id === String(row.id) ? '对应原行 · ' : '其他候选原行 · ' : ''}${esc(row.review_fields?.name || row.review_fields?.account || '另一条原记录')} · ${esc(fmtTradeTime(row) || '时间待核')} · ${moneyHtml(row.amount, row.currency)}</button>`).join('')}</section>` : '';
    const fieldOriginal = (record.originals || []).find(original => original.citation_scope && original.cells?.length);
    // A check the product already made against the original is written back to the
    // record (F32); a verified record shows it, and its original stays above for viewing.
    const written = record.verification?.flow_id === detail.id && record.verification.business_status === 'verified'
      ? record.verification : null;
    const fieldReview = written ? `<section class="context-compare" aria-label="对手标识原列核证">
      <p id="ctxFieldStatus" role="status">${esc(contextFieldReviewLabel(written))}</p></section>`
      : fieldOriginal ? `<section class="context-compare" aria-label="对手标识原列核证">
      <label>对手标识来源 <select id="ctxFieldCandidate"><option value="">选择类型</option><option value="account">账号列</option><option value="card">卡号列</option></select></label>
      <label>引文位置 <select id="ctxFieldColumn"><option value="">选择原列</option>
        ${fieldOriginal.cells.map(cell => `<option value="${esc(cell.column)}">第 ${esc(cell.column)} 列 · ${esc(cell.header)}</option>`).join('')}
      </select></label>
      <button type="button" class="btn small" id="ctxVerifyField" disabled>核证所引原列</button>
      <p id="ctxFieldStatus" role="status"></p></section>` : '';
    const check = record.model_check?.domain === 'trace' ? record.model_check : null;
    $('#ctxDetailContent').innerHTML = rowDescription
      + (check ? '<p class="context-check" id="ctxRecordCheck" role="status"></p>' : '') + fieldReview + raw
      + (record.message ? `<p role="status">${esc(record.message)}</p>` : '') + rowQuestionMarkup(record.question) + candidates;
    bindRowQuestion(selection, record.question, current);
    if (check) watchContextCheck(selection, check, detail);
    if (fieldOriginal && !written) bindContextFieldReview(selection, detail, current, fieldOriginal.citation_scope);
    renderContextModelTrial($('#ctxDetailContent'), selection, detail);
    $$('#ctxDetailContent .ctx-peer-record').forEach(peer => {
      peer.onclick = () => { if (current()) return openContextRecord(peer.dataset.id, detail.button); };
    });
  } catch (error) {
    if (current()) $('#ctxDetailContent').textContent = error.message || '原始记录暂不可用';
  }
}

/* The answer a counted row takes: which way it moved, or whether it counts. It is given at the row that asks, which
 * may be another one of the same table, and holds for every row that goes by it, in that row's currency alone. */
const ROW_ANSWERS = { direction: { title: '收付方向', in: '收入', out: '支出' }, status: { title: '是否计入', counted: '计入', not_counted: '不计入' },
  date: { title: '交易日期' }, unit: { title: '金额单位' },
  orientation: { title: '付收方向', as_listed: '按原列付款', reversed: '与原列相反' },
  written_currency: { title: '币种', as_written: '照原文另计' },
  booked_currency: { title: '入账币种', as_original: '按原币金额计' },
  party: { title: '对方账号', account: '对方账号', name: '对方户名', both: '对方账号和户名', none: '不是对方' },
  party_number: { title: '对方号码', as_counted: '照现在计' } };

function rowQuestionMarkup(question) {
  const names = ROW_ANSWERS[question?.field];
  if (!names) return '';
  const unit = question.currency ? `${question.currency} 记录` : '', name = `原第 ${question.source_row} 行${unit ? ` · ${unit}` : ''}${names.title}`;
  const covers = question.covers ? `，同表另有 ${fmtCount(question.covers)} 行${unit ? ` ${unit}` : ''}随本行认定` : '';
  const standing = question.value == null && names[question.counted_as] ? `暂按${names[question.counted_as]}计入` : '';
  // Each day a file prints is offered with the row that prints it.
  const printed = question.days?.map(row => `${row.day}：${row.filename} 原第 ${row.source_row} 行`).join('；') || '';
  return `<section class="context-compare" aria-label="${esc(names.title)}认定">
    <label>${esc(name)} <select id="ctxRowAnswer"><option value="">待定</option>
      ${question.candidates.map(value => `<option value="${esc(value)}"${value === question.value ? ' selected' : ''}>${esc(names[value] ?? value.replace(/^column_(\d+)$/, '以第 $1 列为准'))}</option>`).join('')}</select></label>
    <p id="ctxRowAnswerStatus" role="status">${esc((standing + covers).replace(/^，/, '') || printed)}</p></section>`;
}

function bindRowQuestion(selection, question, current) {
  const choice = $('#ctxRowAnswer');
  if (!choice) return;
  choice.onchange = () => { if (current()) void answerRowQuestion(selection, question, choice); };
}

async function answerRowQuestion(selection, question, choice) {
  const context = selection.context, operation = beginMirrorSubmission(selection, context);
  if (!operation) { choice.value = question.value ?? ''; return; }
  const imports = `/api/v1/cases/${encodeURIComponent(context.caseId)}/imports/`, status = $('#ctxRowAnswerStatus'), before = status.textContent;
  let answered = false;
  choice.disabled = true;
  status.textContent = '正在按所选认定重新入账…';
  try {
    const started = await api(`${imports}${question.source_id}/answers`, { method: 'POST', ...jsonOpts({ answers: [
      { member_path: question.member_path, source_row: question.source_row, field: question.field, value: choice.value || null }] }) });
    // An answer that no original has to be read again for stands already.
    for (let delay = 150; started.started !== false; delay = Math.min(delay * 1.5, 2000)) {
      const job = await api(imports + started.import_id);
      if (job.stage === 'done') break;
      if (job.stage === 'error') throw Object.assign(new Error(job.error || '认定未能写入，原记录未改动'), { status: 409 });
      await new Promise(resolve => setTimeout(resolve, delay));
    }
    answered = true;
    if (!operation.canRefresh()) return;
    // The record may have turned round: the picture and its lists are read anew, and this card belongs to the old one.
    if (operation.current()) closeContext();
    await loadGraph(true, context);
    await refreshMirrorRows(context);
  } catch (error) {
    if (operation.current() && choice.isConnected) { choice.disabled = false; choice.value = question.value ?? ''; status.textContent = before; }
    failedMirrorAnswer(operation, error, answered);
  } finally {
    operation.release();
  }
}

function contextFieldReviewLabel(receipt) {
  const { source_row, column } = receipt.citation;
  if (receipt.evidence_status === 'supported') {
    const kind = receipt.candidate === 'account' ? '账号' : '卡号';
    return receipt.business_status === 'verified'
      ? `原第 ${source_row} 行第 ${column} 列的对手${kind}与本笔一致，已核${receipt.restored_from_package ? '（导出前核证，随案件包带入）' : ''}。`
      : `核证时的修订支持原第 ${source_row} 行第 ${column} 列为对手${kind}来源。业务判断待核。`;
  }
  return receipt.evidence_status === 'refuted' ? '核证时的修订拒绝所引原列。业务判断待核。' : '原列证据不足，业务判断待核。';
}

function bindContextFieldReview(selection, detail, current, scope) {
  const candidateSelect = $('#ctxFieldCandidate'), columnSelect = $('#ctxFieldColumn');
  const button = $('#ctxVerifyField'), status = $('#ctxFieldStatus');
  const previous = selection.fieldReceipt;
  if (previous?.flow_id === detail.id) status.textContent = contextFieldReviewLabel(previous);
  candidateSelect.onchange = columnSelect.onchange = () => {
    button.disabled = !candidateSelect.value || !columnSelect.value;
  };
  button.onclick = async () => {
    if (!current() || !button.isConnected || button.disabled) return;
    const candidate = candidateSelect.value, citation = { ...scope, column: Number(columnSelect.value) };
    const revision = selection.data.analysis_revision;
    const { caseId, canvasId } = selection.context;
    const path = `/api/context/${encodeURIComponent(selection.flowId ?? 0)}/record/${encodeURIComponent(detail.id)}/verify`;
    candidateSelect.disabled = columnSelect.disabled = button.disabled = true;
    selection.fieldReceipt = null;
    status.textContent = '正在核证所引原列…';
    try {
      const receipt = await contextTicketRead(selection, path, { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ case_id: caseId, canvas_id: canvasId || 0, analysis_revision: revision, candidate, citation }),
      });
      if (!current() || !status.isConnected) return;
      if (receipt?.analysis_revision !== revision || receipt?.flow_id !== detail.id || receipt?.candidate !== candidate
          || receipt?.classification !== 'rule_control'
          || receipt?.business_status !== (receipt?.evidence_status === 'supported' ? 'verified' : 'pending')
          || !['supported', 'refuted', 'insufficient'].includes(receipt?.evidence_status)
          || !Object.entries(citation).every(([key, value]) => receipt?.citation?.[key] === value)) {
        throw new Error('原列核证回执与当前选择不一致');
      }
      selection.fieldReceipt = receipt;
      status.textContent = contextFieldReviewLabel(receipt);
    } catch (error) {
      if (current() && status.isConnected) status.textContent = error.waits ? error.message : error.status === 409
        ? '核对范围已变化，请重新打开核对。业务判断待核。' : '原列暂无法核证，业务判断待核。';
    } finally {
      if (current() && button.isConnected) candidateSelect.disabled = columnSelect.disabled = button.disabled = false;
    }
  };
}

function bindContextUI() {
  $('#ctxClose').onclick = closeContext; $('#ctxCancel').onclick = closeContext;
  const editable = () => !!state.ctx && contextIsCurrent(state.ctx, state.ctx.context)
    && contextEdgeIsCurrent(state.ctx) && state.ctx.phase === 'ready';
  function filter(patch, updateFunds = false) {
    if (!editable()) return;
    const selection = state.ctx, { mode, picksByMode } = selection;
    let picked;
    if (picksByMode && patch.mode && patch.mode !== mode) {
      picksByMode.set(mode, contextPickedIds());
      picked = picksByMode.get(patch.mode);
    }
    Object.assign(selection, patch, { clue: null });
    $('#ctxTrackStatus').textContent = '';
    if (selection.detail) {
      selection.modelTrialRequest?.abort();
      selection.checkWatch?.abort();
      selection.detail = null;
      $('#ctxBody').hidden = false; $('#ctxDetail').hidden = true; $('#ctxDetailContent').textContent = '';
    }
    if (updateFunds) return refreshContextFunds(selection, picked);
    renderContext(picked);
  }
  $$('#ctxTabs .stab').forEach(button => { button.onclick = () => {
    if (!state.ctx?.edge || button.dataset.mode === 'all') filter({ mode: button.dataset.mode });
  }; });
  for (const [key, input] of [['start', $('#ctxStart')], ['end', $('#ctxEnd')]]) {
    input.oninput = input.onchange = () => {
      if (!editable()) return;
      const group = input.closest?.('.context-date');
      if (group) group.dataset.empty = String(!input.value && !input.validity?.badInput);
      const badClock = [$('#ctxStart'), $('#ctxEnd')].some(field => field.validity?.badInput);
      if (state.ctx[key] === input.value && !!state.ctx.badClock === badClock) return;
      return filter({ [key]: input.value, badClock }, true);
    };
  }
  function applyCards(group) {
    if (!editable() || !group) return;
    const selected = [...group.querySelectorAll('[data-context-card]:checked')];
    const side = group.dataset.side;
    state.ctx.cards[side] = new Set(selected.map(input => input.value));
    const keys = state.ctx.cardKeys ??= {};
    keys[side] = new Set(state.ctx.data.review.cards[side]
      .filter(card => state.ctx.cards[side].has(card.id)).map(contextCardKey));
    syncContextAccountChecks(group, state.ctx.cards[side]);
    group.querySelector('summary').textContent = selected.length === 1 ? selected[0].dataset.label
      : selected.length ? `已选 ${selected.length} 项` : '卡号（合集）';
    filter({}, true);
  }
  const relation = $('#ctxAnchor');
  relation.addEventListener('change', event => {
    if (!editable()) return;
    const input = event.target, field = input.dataset.lineOption;
    if (field) {
      const options = state.ctx.lineOptions;
      options[field] = field === 'dual' ? input.value === 'yes' : field === 'format' ? input.value : input.checked;
      relation.querySelector('[data-line-option="format"]').disabled = !options.time;
      renderContextLines(state.ctx);
      return;
    }
    const group = input.closest?.('.context-cardset');
    if (input.dataset.contextAccount && group) {
      const ids = new Set(input.dataset.contextAccount.split(','));
      group.querySelectorAll('[data-context-card]').forEach(card => {
        if (ids.has(card.value)) card.checked = input.checked;
      });
    }
    if (group) applyCards(group);
  });
  $('#ctxAnchor').addEventListener('click', event => {
    if (event.target.closest?.('#ctxReturnEdge') && editable() && state.ctx.parentEdge) {
      const edge = state.ctx.parentEdge;
      if (!contextEdgeIsCurrent({ edge })) {
        $('#ctxTrackStatus').textContent = '汇总边已更新，请从画布重新打开核对。';
        return;
      }
      return openContext(null, edge);
    }
    const action = event.target.closest?.('.context-card-action');
    if (!action?.dataset.action || !editable()) return;
    const group = action.closest('.context-cardset');
    group.querySelectorAll('[data-context-card]').forEach(input => { input.checked = action.dataset.action === 'all'; });
    applyCards(group);
  });
  function closeOtherDisclosures(event) {
    relation.querySelectorAll('details[open]').forEach(details => {
      if (!details.contains(event.target)) details.open = false;
    });
  }
  $('#ctxModal').addEventListener('pointerdown', closeOtherDisclosures);
  $('#ctxModal').addEventListener('focusin', closeOtherDisclosures);
  const controls = $('#ctxModal .context-controls');
  if (controls && typeof ResizeObserver !== 'undefined') {
    function placePanel() {
      const panel = $('#ctxAnchor details[open] .context-cardset-panel, #ctxAnchor details[open] .context-line-options, .context-range-size[open] .context-range-panel');
      if (!panel?.offsetParent || !controls.offsetHeight) return;
      const top = controls.getBoundingClientRect().bottom - panel.offsetParent.getBoundingClientRect().top;
      panel.style.insetBlockStart = (top + 5) + 'px';
    }
    const panelResize = new ResizeObserver(placePanel);
    $('#ctxModal').addEventListener('toggle', event => {
      if (!event.target.matches('.context-cardset, .context-line-settings, .context-range-size')) return;
      panelResize.disconnect();
      const open = $('#ctxAnchor details[open], .context-range-size[open]');
      if (!open) return;
      panelResize.observe(controls);
      panelResize.observe(relation);
      panelResize.observe(open);
      placePanel();
    }, true);
  }
  const sizePanel = $('#ctxX').closest?.('.context-range-size');
  sizePanel?.addEventListener('focusout', event => {
    if (!sizePanel.contains(event.relatedTarget)) sizePanel.open = false;
  });
  $('#ctxX').onchange = () => {
    if (!state.ctx || state.ctx.closed || state.ctx.phase === 'tracking') return;
    const value = Math.max(1, Math.min(50, Math.floor(Number($('#ctxX').value) || 5)));
    $('#ctxX').value = value; state.ctx.x = value; return loadContext();
  };
  $('#ctxTbody').addEventListener('change', event => {
    if (!event.target.matches('.ctx-ck')) return;
    // A two-ledger mirror pair is one transfer: its two rows select together.
    const peer = event.target.dataset.mirrorPeer;
    const twin = peer && $$('#ctxTbody .ctx-ck').find(box => box.dataset.id === peer);
    if (twin) twin.checked = event.target.checked;
    syncContextSelection();
  });
  $('#ctxTbody').addEventListener('click', event => {
    const button = event.target.closest('.ctx-record');
    if (button && button.isConnected !== false && !button.disabled && editable()) return openContextRecord(button.dataset.id, button);
  });
  $('#ctxDetailBack').onclick = () => {
    const detail = state.ctx?.detail;
    if (!detail || !editable()) return;
    state.ctx.modelTrialRequest?.abort();
    state.ctx.checkWatch?.abort();
    state.ctx.detail = null;
    if ($('#ctxPairCheck')) {
      $('#ctxPairCheck').hidden = visibleContextRows({ ...state.ctx, mode: 'all' }).length !== state.ctx.data.rows.length;
      const review = state.ctx.data.review;
      if (review.model_check?.state === 'pending' || review.model_checks?.[1]?.state === 'pending') {
        watchContextCheck(state.ctx, review.model_check);
      }
    }
    $('#ctxBody').hidden = false; $('#ctxDetail').hidden = true;
    $('#ctxDetailContent').innerHTML = ''; renderSuggestions(visibleContextRows(state.ctx)); syncContextSelection();
    detail.button.focus({ preventScroll: true });
  };
  $('#ctxTraceThis').onclick = () => {
    if (state.ctx?.detail && editable()) return openContext(state.ctx.detail.id, null, state.ctx.edge || state.ctx.parentEdge);
  };
  contextTableScroll = bindTableHorizontalScroll({ viewport: $('#ctxTableScroll'), range: $('#ctxHorizontalPosition'),
    left: $('#ctxScrollLeft'), right: $('#ctxScrollRight'), table: $('#ctxTable') });
  bindContextDisplay();
}

function bindContextDisplay() {
  const table = $('#ctxTable'), viewport = $('#ctxTableScroll'), body = $('#ctxBody');
  const density = $('#ctxDensity'), text = $('#ctxTextMode'), reset = $('#ctxResetWidth'), expand = $('#ctxExpand');
  if (density) density.onchange = () => { viewport.dataset.density = density.value; contextTableScroll?.sync(); };
  if (text) text.onchange = () => { viewport.dataset.textMode = text.value; contextTableScroll?.sync(); };
  if (expand) expand.onclick = () => {
    const on = body.classList.toggle('is-expanded');
    expand.setAttribute('aria-pressed', String(on));
    expand.setAttribute('aria-label', on ? '恢复双栏' : '展开流水表');
    contextTableScroll?.sync();
  };
  const columns = new Map([...table.querySelectorAll('col[data-field]')].map(col => [col.dataset.field, col]));
  for (const head of table.querySelectorAll('th[data-field]')) {
    const col = columns.get(head.dataset.field);
    if (!col || ['select', 'actions'].includes(head.dataset.field)) continue;
    const handle = document.createElement('span');
    handle.className = 'context-column-resize'; handle.tabIndex = 0;
    handle.setAttribute('role', 'separator'); handle.setAttribute('aria-orientation', 'vertical');
    handle.setAttribute('aria-label', '调整' + head.textContent.trim() + '列宽');
    handle.setAttribute('aria-valuemin', '44'); handle.setAttribute('aria-valuemax', '420');
    handle.setAttribute('aria-valuenow', String(head.offsetWidth || 88));
    head.append(handle);
    function setWidth(value) {
      if (value == null) col.style.removeProperty('width');
      else col.style.width = Math.max(44, Math.min(420, value)) + 'px';
      handle.setAttribute('aria-valuenow', String(head.offsetWidth || 88));
      contextTableScroll?.sync();
    }
    let drag = null;
    handle.onpointerdown = event => {
      if (event.button !== 0) return;
      drag = { x: event.clientX, width: head.offsetWidth };
      handle.setPointerCapture(event.pointerId);
    };
    handle.onpointermove = event => {
      if (drag && handle.hasPointerCapture(event.pointerId)) setWidth(drag.width + event.clientX - drag.x);
    };
    handle.onlostpointercapture = () => { drag = null; };
    handle.ondblclick = () => setWidth(null);
    handle.onkeydown = event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home'].includes(event.key)) return;
      event.preventDefault();
      setWidth(event.key === 'Home' ? null : head.offsetWidth + (event.key === 'ArrowLeft' ? -8 : 8));
    };
  }
  if (reset) reset.onclick = () => {
    columns.forEach(col => col.style.removeProperty('width'));
    table.querySelectorAll('.context-column-resize').forEach(handle =>
      handle.setAttribute('aria-valuenow', String(handle.parentElement.offsetWidth || 88)));
    viewport.scrollLeft = 0;
    contextTableScroll?.sync();
  };
}


async function loadBatches() {
  const context = caseContext(), sequence = ++batchView.request;
  closeBatchMenu(true);
  batchView.context = context;
  const pending = window.FundsUnifiedImport?.pendingWithdrawal?.(context);
  if (pending) {
    batchView.phase = 'pending';
    showBatchFeedback('撤回结果待核对，请重新读取。', () => window.FundsUnifiedImport.retryWithdrawal(context, pending));
    setBatchBusy();
    return false;
  }
  batchView.phase = 'loading';
  showBatchFeedback('正在读取导入批次…'); setBatchBusy();
  const current = () => sequence === batchView.request && isCurrentCase(context);
  try {
    const rows = await batchRequest(`/api/batches?case_id=${encodeURIComponent(context.caseId)}`);
    if (!current()) return;
    if (!Array.isArray(rows)) throw new Error('批次列表格式无效');
    batchView.rows = rows; batchView.phase = rows.length ? 'ready' : 'empty';
    renderBatchRows(context);
    showBatchFeedback(rows.length ? '' : '暂无导入批次');
    return true;
  } catch (error) {
    if (!current()) return;
    batchView.phase = 'error';
    showBatchFeedback('导入批次读取失败：' + batchError(error), () => loadBatches());
    return false;
  } finally { if (current()) setBatchBusy(); }
}

let batchView = { request: 0, context: null, rows: [], phase: 'empty', menu: null, deleting: null, scroll: null, bound: false };
const batchError = error => String(error?.message || error || '请求失败').slice(0, 200);
const batchCurrent = context => context && isCurrentCase(context) && batchView.context && isCurrentCase(batchView.context);

async function batchRequest(path, options) {
  if ((state.screenFailed || state.firstScreen || state.screenRefreshRequired || state.graphLoading) && options?.method === 'DELETE') throw new Error('当前只读，编辑请重新打开');
  const response = await fetch(path, options);
  if (!response.ok) {
    let message = await response.text();
    try { message = JSON.parse(message).detail || message; } catch (_) { /* plain text */ }
    const error = new Error(String(message).slice(0, 200)); error.status = response.status; throw error;
  }
  const result = await response.json();
  if (options?.method === 'DELETE' && result?.ok !== true) throw new Error('批次删除回执无效');
  return result;
}

function showBatchFeedback(message, retry, label = '重新读取') {
  $('#batchFeedback').hidden = !message;
  $('#batchMessage').textContent = message;
  $('#batchRetry').hidden = !retry; $('#batchRetry').textContent = label;
  const context = batchView.context;
  $('#batchRetry').onclick = retry ? () => { if (batchCurrent(context)) return retry(); } : null;
}

function setBatchBusy() {
  const busy = batchView.phase === 'loading' || !!batchView.deleting;
  $('#tab-batches').setAttribute('aria-busy', String(busy));
  $('#batchRetry').disabled = busy; $('#btnBatchImport').disabled = !!batchView.deleting;
  $('#batchList').querySelectorAll('.batch-more').forEach(button => { button.disabled = !!state.screenFailed || !!state.firstScreen || !!state.graphLoading || busy || batchView.phase !== 'ready'; });
  batchView.scroll?.sync();
}

function resetBatchView({ refresh = false } = {}) {
  closeBatchMenu(false);
  // Retire the confirmation with the list, but a DELETE already sent
  // still owns its settlement in this case.
  if (batchView.deleting && !batchView.deleting.sent) window.FundsFeedbackDialogs?.revoke();
  if (!refresh || !batchView.deleting?.sent) batchView.deleting = null;
  batchView.request += 1; batchView.context = batchView.deleting?.context ?? null; batchView.rows = [];
  batchView.phase = 'empty';
  $('#batchList').innerHTML = ''; $('#batchCount').textContent = '';
  $('#batchListScroll').hidden = true; $('#batchHorizontalScroll').hidden = true;
  $('#batchListScroll').scrollLeft = 0; $('#batchListScroll').scrollTop = 0;
  showBatchFeedback(''); setBatchBusy();
  if ((refresh || window.FundsUnifiedImport?.pendingWithdrawal?.()) && $('#tab-batches').style.display === 'flex') void loadBatches();
}

function renderBatchRows(context) {
  const nonzero = value => /^\d+$/.test(String(value)) && !/^0+$/.test(String(value));
  const unread = batch => [[batch.files_unread, '文件'], [batch.sheets_unread, '工作表']].filter(([count]) => nonzero(count)).map(([count, name]) => `${fmtCount(count)} 个${name}`).join('、');
  $('#batchCount').textContent = `${fmtCount(batchView.rows.length)} 个批次`;
  $('#batchListScroll').hidden = !batchView.rows.length; $('#batchHorizontalScroll').hidden = !batchView.rows.length;
  $('#batchList').innerHTML = batchView.rows.map((batch, index) => `<tr data-batch-id="${esc(batch.id)}">
    <td><div class="batch-file"><span class="batch-filename">${esc(batch.filename)}</span><span class="batch-mode">${batch.mode === 'A' ? '双边' : batch.mode === 'B' ? '单账户' : '演示'}</span>${unread(batch) ? `<span class="batch-unread">${esc(unread(batch))}未导入</span>` : ''}</div><time class="batch-time" datetime="${esc(batch.imported_at || '')}">${esc(fmtTime(batch.imported_at).slice(0, 19))}</time></td>
    <td class="batch-number${nonzero(batch.rows_imported) ? '' : ' is-zero'}">${esc(fmtCount(batch.rows_imported ?? 0))}</td>
    <td class="batch-number${nonzero(batch.rows_skipped) ? ' has-skipped' : ' is-zero'}">${esc(fmtCount(batch.rows_skipped ?? 0))}</td>
    <td class="batch-number${nonzero(batch.rows_dup) ? '' : ' is-zero'}">${esc(fmtCount(batch.rows_dup ?? 0))}</td>
    <td class="batch-actions"><button class="btn small icon-button batch-more" id="batch-more-${index}" type="button" data-index="${index}" aria-label="${esc('批次操作：' + batch.filename)}" aria-haspopup="menu" aria-controls="batchMenu" aria-expanded="false"><img class="ui-icon" src="/static/ui-icons/dots.svg" alt=""></button></td></tr>`).join('');
  $('#batchList').querySelectorAll('.batch-more').forEach(button => {
    const batch = batchView.rows[Number(button.dataset.index)];
    button.onclick = () => openBatchMenu(button, batch, context);
    button.onkeydown = event => {
      if (['ArrowDown', 'ArrowUp'].includes(event.key)) { event.preventDefault(); openBatchMenu(button, batch, context); }
    };
  });
  setBatchBusy();
}

function closeBatchMenu(restoreFocus = false) {
  const previous = batchView.menu; batchView.menu = null; $('#batchMenu').hidden = true;
  previous?.trigger.setAttribute('aria-expanded', 'false');
  if (restoreFocus && previous?.trigger.isConnected && !previous.trigger.disabled) previous.trigger.focus();
}

function openBatchMenu(trigger, batch, context) {
  if (!batchCurrent(context) || batchView.deleting || batchView.phase !== 'ready' || trigger.disabled || !trigger.isConnected
    || !$('#batchList').contains(trigger)) return;
  const toggling = batchView.menu?.trigger === trigger;
  closeBatchMenu(false); if (toggling) { trigger.focus(); return; }
  batchView.menu = { trigger, batch, context };
  trigger.setAttribute('aria-expanded', 'true'); $('#batchMenu').hidden = false;
  const anchor = trigger.getBoundingClientRect(), menu = $('#batchMenu').getBoundingClientRect();
  $('#batchMenu').style.left = Math.max(8, Math.min(window.innerWidth - menu.width - 8, anchor.right - menu.width)) + 'px';
  $('#batchMenu').style.top = Math.max(8, Math.min(window.innerHeight - menu.height - 8,
    anchor.bottom + menu.height + 8 <= window.innerHeight ? anchor.bottom + 4 : anchor.top - menu.height - 4)) + 'px';
  $('#batchDelete').focus();
}

async function batchWithdrawalOutcome(context, check) {
  const caseId = String(context.caseId), options = { signal: AbortSignal.timeout(120000) };
  const stats = () => batchRequest('/api/v1/cases/' + encodeURIComponent(caseId) + '/stats', options);
  const before = await stats();
  if (before.case_id !== caseId || !/^[0-9a-f]{32}$/.test(before.analysis_revision)) return false;
  const rows = await batchRequest('/api/batches?case_id=' + encodeURIComponent(caseId), options);
  if (!Array.isArray(rows) || rows.length !== before.batches
      || rows.some(row => String(row.case_id) !== caseId || row.id == null)
      || new Set(rows.map(row => String(row.id))).size !== rows.length) return false;
  const active = rows.some(row => String(row.id) === check.batchId);
  // The list answers what remains, never which writer removed it.
  const result = await batchRequest('/api/batches/' + encodeURIComponent(check.batchId)
    + '/withdrawal?case_id=' + encodeURIComponent(caseId) + '&operation_id=' + encodeURIComponent(check.id), options);
  if (result.operation_id !== check.id || result.case_id !== caseId || result.batch_id !== check.batchId
      || result.source_id !== null || result.analysis_revision !== before.analysis_revision || result.batch_active !== active
      || !['withdrawn', 'not_applied'].includes(result.state) || (active && result.state === 'withdrawn')) return false;
  const after = await stats();
  if (after.case_id !== caseId || after.batches !== rows.length || before.analysis_revision !== after.analysis_revision) return false;
  return result.state;
}

async function deleteBatch(batch, context) {
  if (window.FundsImportWorkflow && !await window.FundsImportWorkflow.canWrite(context)) return;
  if (window.FundsMainAccountsActions?.blocked(context) || window.FundsAccountActions?.blocked(context)) return;
  if (!batchCurrent(context) || !isCurrentCase(context) || batchView.deleting || !batchView.rows.includes(batch)) return;
  const trigger = batchView.menu?.trigger;
  closeBatchMenu(true);
  const task = batchView.deleting = { context, id: batch.id };
  const current = () => batchView.deleting === task && batchCurrent(context);
  setBatchBusy();
  let deleted = false;
  try {
    const accepted = await confirmFeedback({ title: '删除导入批次', message: `删除批次「${batch.filename}」？\n\n将撤回这次导入的流水和资料。其他导入仍有支持的流水及其图谱引用会保留；失去最后一份有效支持的流水会移除。此操作无法撤销。`, accept: '删除批次', danger: true, scope: context });
    if (!current() || !accepted || !isCurrentCase(context)) return;
    if (window.FundsImportWorkflow && !await window.FundsImportWorkflow.canWrite(context)) return;
    if (!current() || !isCurrentCase(context) || !batchView.rows.includes(batch)
        || window.FundsMainAccountsActions?.blocked(context) || window.FundsAccountActions?.blocked(context)
        || state.screenFailed || state.firstScreen || state.screenRefreshRequired || state.graphLoading) return;
    showBatchFeedback('正在删除批次…');
    if (state.ctx?.context?.caseId === context.caseId && !state.ctx.closed) closeContext();
    task.sent = true;
    const caseId = encodeURIComponent(context.caseId);
    const operation = crypto.randomUUID();
    let answer;
    // Files judged beside it are read again: that can take as long as their import, so its step is shown.
    let asking = true, timer;
    const ask = () => {
      timer = setTimeout(async () => {
        const step = await batchRequest(`/api/batches/${encodeURIComponent(task.id)}/withdrawal?case_id=${caseId}&operation_id=${operation}`).catch(() => null);
        if (!asking || !current()) return;
        if (step?.message && step.message !== $('#batchMessage').textContent) showBatchFeedback(step.message);
        ask();
      }, 2000);
    };
    ask();
    try {
      answer = await batchRequest(`/api/batches/${encodeURIComponent(task.id)}?case_id=${caseId}`,
        { method: 'DELETE', headers: { 'X-FundsTrace-Withdrawal': operation } });
      asking = false; clearTimeout(timer);
    } catch (error) {
      asking = false; clearTimeout(timer);
      if (error.status >= 400 && error.status < 500) throw error;
      task.check = { id: operation, batchId: String(task.id) };
      window.FundsUnifiedImport?.notifyWithdrawal?.(context, true, task.check);
      // Check the complete original list between two reads of one case
      // revision. A missing row on a filtered page is not a receipt.
      const outcome = await batchWithdrawalOutcome(context, task.check).catch(() => false);
      if (!outcome) throw error;
      if (outcome === 'not_applied') {
        window.FundsUnifiedImport?.notifyWithdrawal?.(context, false, task.check, outcome);
        return;
      }
      answer = null;
    }
    deleted = true;
    if (answer === null || !current() || !isCurrentCase(context)) {
      window.FundsUnifiedImport?.notifyWithdrawal?.(context, false, task.check);
      return;
    }
    batchView.request += 1; // Reads started before deletion cannot restore the removed batch.
    batchView.rows = batchView.rows.filter(row => String(row.id) !== String(batch.id));
    batchView.phase = batchView.rows.length ? 'ready' : 'empty'; renderBatchRows(context);
    toast('批次已删除');
    // Automatically drawn steps the withdrawal took off the canvas are said, as on import.
    const withdrawnSteps = Number(answer?.trace_withdrawn?.steps || 0);
    if (withdrawnSteps) toast(`有 ${withdrawnSteps} 条追踪的去向没有足够证明，已撤下。`, 'info');
    const again = answer?.import_again?.filenames || [];
    if (again.length) toast(`“${again[0]}”${again.length > 1 ? `等 ${again.length} 份文件` : ''}曾与它一起核对，无法自动重新核对，请撤回后重新导入。`, 'warn');
    try { if(window.FundsAppNavigation) await window.FundsAppNavigation.dataChanged(); else await refreshAll(); }
    catch (_) {
      if (current()) showBatchFeedback('批次已删除，工作区刷新未完成。', async () => {
        try { await refreshAll(); }
        catch (error) { if (batchCurrent(context)) showBatchFeedback('工作区刷新失败：' + batchError(error), () => loadBatches()); }
      }, '刷新工作区');
    }
  } catch (error) {
    if (current()) {
      const rejected = error.status >= 400 && error.status < 500;
      const pending = window.FundsUnifiedImport?.pendingWithdrawal?.(context);
      showBatchFeedback(rejected ? '批次未能删除：' + batchError(error)
        : '删除结果暂未确认，请重新读取批次：' + batchError(error),
        pending ? () => window.FundsUnifiedImport.retryWithdrawal(context, pending) : () => loadBatches());
    }
  } finally {
    if (batchView.deleting === task) {
      batchView.deleting = null; setBatchBusy();
      if (batchCurrent(context) && (!document.activeElement || document.activeElement === document.body || document.activeElement.isConnected === false)) {
        const target = !deleted && trigger?.isConnected ? trigger : $('#btnBatchImport'); target.focus();
      }
    }
  }
}

function bindBatchUI() {
  if (batchView.bound) return; batchView.bound = true;
  $('#btnBatchImport').onclick = () => $('#btnImport').click();
  $('#batchDelete').onclick = () => {
    const menu = batchView.menu; if (menu) return deleteBatch(menu.batch, menu.context);
  };
  document.addEventListener('pointerdown', event => {
    const menu = batchView.menu;
    if (menu && !$('#batchMenu').contains(event.target) && !menu.trigger.contains(event.target)) closeBatchMenu(false);
  });
  document.addEventListener('focusin', event => {
    const menu = batchView.menu;
    if (menu && !$('#batchMenu').contains(event.target) && !menu.trigger.contains(event.target)) closeBatchMenu(false);
  });
  document.addEventListener('keydown', event => {
    if (!batchView.menu) return;
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); closeBatchMenu(true); }
    else if (event.key === 'Tab') closeBatchMenu(true);
    else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) { event.preventDefault(); $('#batchDelete').focus(); }
  });
  $('#batchListScroll').addEventListener('scroll', () => closeBatchMenu(false), { passive: true });
  window.addEventListener('resize', () => closeBatchMenu(false));
  batchView.scroll = bindTableHorizontalScroll({ viewport: $('#batchListScroll'), range: $('#batchHorizontalPosition'),
    left: $('#batchScrollLeft'), right: $('#batchScrollRight'), table: $('#batchTable') });
}

/* ---------------- 事件绑定 ---------------- */
function switchTab(name) {
  closeBatchMenu(false);
  $$('.tab').forEach(tab => {
    const selected = tab.dataset.tab === name;
    tab.classList.toggle('active', selected);
    tab.setAttribute('aria-selected', String(selected));
    tab.tabIndex = selected ? 0 : -1;
  });
  $('#tab-search').style.display = name === 'search' ? '' : 'none';
  $('#tab-batches').style.display = name === 'batches' ? 'flex' : 'none';
  if (name === 'batches') return loadBatches().catch(() => {});
}

/* One export task owns its captured case/canvas, even while the dialog is hidden. */
function installExportWorkspace(options) {
  const dialog = $('#exportActions');
  if (!dialog) return null;
  const inputs = [...dialog.querySelectorAll('input[name="exportFormat"]')];
  const formats = new Set(['png', 'html', 'pdf', 'xlsx']);
  const names = { png: 'PNG', html: 'HTML', pdf: 'PDF', xlsx: 'Excel' };
  const closeButton = $('#btnExportClose'), cancelButton = $('#btnExportCancel'), submitButton = $('#btnExportSubmit');
  const errorLabel = $('#exportError'), feedback = $('#exportFeedback'), busyLabel = $('#exportBusy');
  let context = null, format = 'png', phase = 'idle', pending = null, trigger = null, message = '';
  const same = (a, b) => a && b && ['caseId', 'canvasId', 'generation', 'canvasGeneration'].every(key => a[key] === b[key]);
  const count = value => fmtCount(Math.max(0, Number(value) || 0));
  function blocker(scope) {
    if (!context?.caseId) return '请先选择案件';
    if (window.FundsAccountActions?.blocked(context)) return '账户操作尚未确认，请先核对后再导出';
    if (window.FundsMainAccountsActions?.blocked(context)) return '主账号标记更新尚未结束，请先完成或核对';
    if (format === 'xlsx') return scope.trackedFlows > 0 ? '' : '当前画布暂无追踪流水';
    if (scope.pendingLayout) return '布局计算中，完成后可导出图谱';
    if (!scope.graphReady) return scope.graphAccounts > 0 ? '图谱加载中，完成后可导出' : '当前范围暂无图谱';
    return scope.graphAccounts > 0 ? '' : '当前范围暂无图谱';
  }
  function refresh() {
    if (!context || !options.isCurrent(context)) return;
    const scope = options.getScope(context), labels = options.getLabels(context);
    const sourceLedgerCount = scope.sourceLedgerCount || 0;
    const sourceObservations = scope.funds?.observation_count == null
      ? scope.trackedFlows : scope.funds.observation_count + sourceLedgerCount;
    const transactionCount = scope.transactionCount === undefined
      ? scope.trackedFlows - sourceLedgerCount : scope.transactionCount;
    const transactionDescription = transactionCount === null
      ? '资金交易笔数未确定' : `${count(transactionCount)} 笔资金交易`;
    $('#exportContext').textContent = `当前案件：${labels.caseName} · 画布：${labels.canvasName}`;
    $('#exportScope').textContent = format === 'xlsx' ? '当前画布的全部追踪流水' : scope.description || '当前图谱范围';
    $('#exportContents').textContent = format === 'xlsx'
      ? `${transactionDescription} · ${count(sourceObservations)} 条来源记录${sourceLedgerCount ? ` · 来源记账 ${count(sourceLedgerCount)} 条` : ''} · 待调取账号`
      : `${count(scope.graphAccounts)} 个账户 · ${count(scope.graphRelations)} 条关系`;
    $('#exportPreserves').textContent = format === 'xlsx' ? '追踪流水、资金统计、原始账簿观察、待调取账号及修订／口径说明'
      : format === 'html' ? '当前布局、样式及当前可见标签' : '当前布局、样式及全部标签';
    for (const input of inputs) { input.checked = input.value === format; input.disabled = !!pending; }
    const locked = !!pending && phase === 'capturing';
    dialog.dataset.phase = phase;
    dialog.toggleAttribute('data-capture-locked', locked);
    dialog.setAttribute('aria-busy', pending ? 'true' : 'false');
    closeButton.disabled = cancelButton.disabled = locked;
    cancelButton.textContent = pending ? '收起' : '取消';
    submitButton.disabled = !!pending || !!blocker(scope);
    $('#exportSubmitLabel').textContent = pending ? (phase === 'capturing' ? '正在采样…' : '正在生成…') : `导出 ${names[format] || ''}`;
    errorLabel.hidden = phase !== 'error'; errorLabel.textContent = phase === 'error' ? message : '';
    feedback.textContent = phase === 'done' ? '已开始下载' : pending || phase === 'error' ? '' : blocker(scope);
    busyLabel.hidden = !pending;
    const busyText = busyLabel.querySelector('span');
    if (busyText) busyText.textContent = phase === 'capturing' ? '正在采样图谱…' : '正在生成文件，可收起此窗口';
    operationFeedbackChanged();
  }
  function close() {
    if (pending && phase === 'capturing') return;
    if (dialog.open) dialog.close();
  }
  function revoke() {
    pending = null; phase = 'idle'; message = ''; context = null; format = 'png'; trigger = null;
    dialog.dataset.phase = phase;
    dialog.setAttribute('aria-busy', 'false');
    feedback.textContent = '';
    busyLabel.hidden = true;
    $('#exportContext').textContent = $('#exportContents').textContent = $('#exportScope').textContent = '';
    if (dialog.open) dialog.close();
  }
  function open(opener) {
    const next = options.getContext();
    if (!same(context, next)) { revoke(); context = { ...next }; }
    trigger = opener || trigger;
    if (!pending) { phase = 'idle'; message = ''; }
    refresh();
    if (!dialog.open) dialog.showModal();
  }
  async function submit(requestedFormat) {
    if (pending) return;
    const next = options.getContext();
    if (!same(context, next)) { revoke(); context = { ...next }; }
    const selected = requestedFormat || inputs.find(input => input.checked)?.value;
    if (!formats.has(selected)) { phase = 'error'; message = '请选择导出格式'; refresh(); return; }
    format = selected;
    if (format !== 'xlsx') options.setLegacyFormat?.(format);
    const reason = blocker(options.getScope(context));
    if (reason) { phase = 'error'; message = reason; refresh(); return; }
    message = ''; phase = format === 'xlsx' ? 'generating' : 'capturing';
    const job = { context: { ...context } };
    pending = job;
    job.isCurrent = () => pending === job && options.isCurrent(job.context);
    job.setPhase = value => {
      if (job.isCurrent() && ['capturing', 'generating'].includes(value)) { phase = value; refresh(); }
    };
    refresh();
    try {
      await options.execute(format, job);
      if (!job.isCurrent()) return;
      pending = null; phase = 'done'; refresh();
    } catch (error) {
      if (!job.isCurrent()) return;
      pending = null; phase = 'error';
      const detail = String(error?.message || '文件生成失败，请重试');
      message = /Failed to fetch|NetworkError|Load failed/i.test(detail) ? '连接失败，请重试' : detail.slice(0, 300);
      refresh();
    }
  }
  for (const input of inputs) input.addEventListener('change', () => {
    if (pending) return refresh();
    const selected = inputs.find(item => item.checked)?.value;
    if (!formats.has(selected)) { phase = 'error'; message = '请选择导出格式'; return refresh(); }
    format = selected; phase = 'idle'; message = '';
    if (format !== 'xlsx') options.setLegacyFormat?.(format);
    refresh();
  });
  closeButton.onclick = cancelButton.onclick = close;
  submitButton.onclick = () => submit();
  dialog.addEventListener('cancel', event => { if (pending && phase === 'capturing') event.preventDefault(); });
  dialog.addEventListener('close', () => {
    if (context && options.isCurrent(context) && trigger?.isConnected) trigger.focus();
  });
  return { open, submit, refresh, revoke, status: () => ({ phase, format, pending: !!pending,
    context: context ? { ...context } : null, dialogOpen: dialog.open }) };
}

// A saved file carries the name of its case, and of its canvas where that is not the default one.
function exportFileName(kind, context, suffix = '') {
  const plain = value => String(value || '').replace(/[\\/:*?"<>|\u0000-\u001f]+/g, '_').replace(/[. ]+$/, '').slice(0, 60);
  const name = plain(state.cases?.find(item => String(item.id) === String(context.caseId))?.name) || `案件${context.caseId}`;
  const canvas = context.canvasId ? `_${plain(state.canvasName) || `画布${context.canvasId}`}` : '';
  return `${name}_${kind}${canvas}${suffix}`;
}
function downloadBlob(blob, name) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

async function caseRequest(path, options = {}, binary = false) {
  if (options.method && options.method !== 'GET') {
    if (state.screenFailed) throw new Error('当前只读，编辑请重新打开');
    if (state.firstScreen || state.screenRefreshRequired) throw new Error('画布尚未载入，请稍后再操作');
  }
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = '';
    try { detail = await response.text(); try { detail = JSON.parse(detail).detail || detail; } catch (_) { /* text response */ } } catch (_) { /* status is still known */ }
    const failure = new Error(String(detail || `操作失败（HTTP ${response.status}）`).slice(0, 300));
    failure.status = response.status;
    failure.canvasError = response.headers?.get?.('X-FundsTrace-Canvas-Error');
    throw failure;
  }
  return binary ? response.blob() : response.json();
}

let managedCaseListRequest = 0;
async function refreshManagedCases(canSwitch) {
  const request = ++managedCaseListRequest;
  const cases = await caseRequest('/api/cases');
  if (request !== managedCaseListRequest || (canSwitch && !canSwitch())) return cases;
  state.cases = cases;
  const sel = $('#caseSelect');
  sel.innerHTML = cases.map(item => `<option value="${item.id}">${esc(item.name)}</option>`).join('');
  // Refresh the list without selecting a case or resetting any in-progress edits.
  sel.value = String(state.caseId);
  window.FundsAppNavigation?.sync(true);
  return cases;
}

async function openManagedCase(id, context, options = {}) {
  // The last case chosen is the one that opens. An earlier choice still waiting here gives way to it.
  const choice = options.choice ?? (state.caseChoice = (state.caseChoice || 0) + 1);
  // The case may still be opening, and that opening settles on a canvas of its own. The choice is for the case
  // and holds through it, but not through a canvas the user picks.
  const opening = state.firstScreen;
  const current = () => choice === state.caseChoice && (!options.canSwitch || options.canSwitch())
    && (isCurrentCase(context) || !!opening && isCurrentCase(context, false) && isCurrentCase(opening.context));
  if (!current()) return false;
  const startup = state.firstScreen?.startup;
  if (startup) {
    // The opening settles on a canvas of its own (the one the case last showed, a link's) after the case was
    // chosen. The choice is for the case: it holds while the case does, and goes on from that canvas.
    if (!await startup || choice !== state.caseChoice || !isCurrentCase(context, false) || options.canSwitch && !options.canSwitch()) return false;
    context = caseContext();
  }
  if (window.FundsImportWorkflow) {
    const allowed = await window.FundsImportWorkflow.canWrite(context);
    if (!current()) return false;
    if (!allowed) { toast('流水导入尚未结束，请先在案件与导入核对', 'err'); return false; }
  }
  if (window.FundsAccountActions?.blocked(context)) { toast('账户操作尚未确认，请先在账户与身份页面核对', 'err'); return false; }
  if (window.FundsDataToolsActions?.blocked(context)) { toast('本案件资料更新尚未确认，请先完成数据工具中的操作', 'err'); return false; }
  if (window.FundsMainAccountsActions?.blocked(context)) { toast('主账号标记尚未确认，请先在主账号管理中核对', 'err'); return false; }
  if (!options.discardApproved && hasNodeDrafts() && !await leaveNodeDrafts()) return false;
  if (!current()) return false;
  if ([...accountDataWrites].some(write => String(write.caseId) === String(context.caseId)) || nodeWrites.size || pcState.binding || window.FundsCanvasEditor?.history?.status?.().busy) { toast('当前编辑正在保存，请稍后切换案件', 'err'); return false; }
  if (window.FundsCanvasActions?.blocked()) { toast('画布操作尚未确认，请先在画布管理中核对', 'err'); return false; }
  if (String(id) === String(state.caseId)) return true;
  if (window.FundsAgentOutputs?.confirmFileClose && !await window.FundsAgentOutputs.confirmFileClose()) return false;
  if (!current()) return false;
  selectCase(id);
  if (options.discardApproved && !state.cases.some(item => String(item.id) === String(context.caseId))) { window.FundsWorkspaceSession?.removeCase(context.caseId); window.FundsCanvasMemory?.remember(context.caseId, 0); }
  const opened = caseContext();
  let restoreContext = opened;
  try {
    const target = await openBoundCanvas(opened, async owner => {
      await refreshStats();
      if (!isCurrentCase(opened)) return;
      const retainedCanvas = window.FundsWorkspaceSession?.lastCanvas(id) ?? (window.FundsCanvasMemory?.last(id) || null);
      await refreshCanvasList(retainedCanvas, { openingCase: true });
      if (owner !== state.firstScreen || !isCurrentCase(owner.context)) return;
      restoreContext = owner.context;
      return readCanvasSnapshot(restoreContext);
    });
    if (target && isCurrentCase(target) && $('#tab-batches').style.display === 'flex') await loadBatches();
  } catch (_) { if (isCurrentCase(restoreContext)) toast('案件已打开，部分数据加载失败，请刷新后重试', 'warn', restoreContext); }
  return true;
}

function installCaseWorkspace() {
  return window.FundsCaseWorkspace.create({
    document, context: caseContext, isCurrent: isCurrentCase, autoOpenCreated: true, onState: operationFeedbackChanged,
    readSummary: () => ({ name: state.cases.find(item => item.id === state.caseId)?.name || String(state.caseId || '未选择'),
      canvasName: state.canvasName || '默认画布', flows: state.stats.flows, funds: state.stats.funds, certainty: state.stats.certainty, revision: state.stats.analysis_revision,
      accounts: state.stats.accounts || 0, defaultCase: state.caseId === 1 }),
    listCases: refreshManagedCases,
    listCanvases: async context => {
      const actions = window.FundsCanvasActions, status = actions.status();
      if (!status.unknown || !status.external || status.context.caseId !== context.caseId
          || status.context.canvasId !== context.canvasId || status.context.generation !== context.generation
          || status.context.canvasGeneration !== context.canvasGeneration) throw new Error('请在画布管理中核对原操作');
      const rows = await actions.reconcile();
      if (!rows) throw new Error('画布列表暂时无法核对');
      return rows;
    },
    createCase: name => caseRequest('/api/cases', { method: 'POST', ...jsonOpts({ name }) }),
    importCase: file => { const data = new FormData(); data.append('file', file);
      return caseRequest('/api/cases/import', { method: 'POST', body: data }); },
    caseStats: id => caseRequest(`/api/stats?case_id=${id}`),
    caseCertainty: id => caseRequest(`/api/v1/cases/${id}/stats`).then(stats => stats?.certainty),
    deleteCase: async id => {
      if (window.FundsImportWorkflow && !await window.FundsImportWorkflow.canWrite({caseId:id})) throw new Error('流水导入尚未结束，请先核对');
      if (window.FundsAccountActions?.blocked({caseId:id})) throw new Error('账户操作尚未确认，请先核对后再删除案件');
      if (window.FundsMainAccountsActions?.blocked({ caseId: id })) throw new Error('主账号标记正在更新，请稍后删除案件');
      return caseRequest(`/api/cases/${id}`, { method: 'DELETE' }).then(result => { window.FundsWorkspaceSession?.removeCase(id); return result; });
    },
    exportCase: async id => {
      if (window.FundsImportWorkflow && !await window.FundsImportWorkflow.canWrite({caseId:id})) throw new Error('流水导入尚未结束，请先核对');
      if (window.FundsAccountActions?.blocked({caseId:id})) throw new Error('账户操作尚未确认，请先核对后再导出');
      if (window.FundsDataToolsActions?.blocked({ caseId: id })) throw new Error('本案件资料正在更新，请稍后导出');
      if (window.FundsMainAccountsActions?.blocked({ caseId: id })) throw new Error('主账号标记正在更新，请稍后导出');
      if (await window.FundsCanvasDrafts?.flush(id) === false) throw new Error('画布上的最新改动还没有保存，请稍后再导出');
      return { blob: await caseRequest(`/api/cases/${id}/export`, {}, true), filename: `${exportFileName('案件包', { caseId: id })}.fundcase` };
    },
    saveCanvas: async (context, name) => window.FundsCanvasActions.withWrite(context, async () => {
      if (!isCurrentCase(context)) throw new Error('案件或画布已变化，请重新保存');
      if (layoutJob || state.graphLoading || cancelAnnotationDrag || window.FundsCanvasEditor?.history?.status?.().busy) throw new Error('画布正在处理，请稍后保存');
      const draft = await window.FundsCanvasDrafts?.hold();
      let result;
      try {
        const snapshot = await window.__collectSnapshot({ scope: 'all', embedPhotos: false });
        if (!isCurrentCase(context) || !snapshot || state.screenFailed || state.firstScreen || state.graphLoading
            || window.FundsInvestigation?.projectionReady?.() === false) throw new Error('图谱已变化，请重新保存');
        try {
          result = await caseRequest(context.canvasId ? '/api/canvases/save' : '/api/canvases/clone', {
            method: 'POST', ...jsonOpts({ case_id: context.caseId, name, snapshot,
              ...(context.canvasId ? { canvas_id: context.canvasId, ...draft?.fields } : { from_canvas: 0 }) }) });
        } catch (error) { error.writeSent = true; throw error; }
      } finally { draft?.release(!!result); }
      if (isCurrentCase(context)) {
        if (context.canvasId) state.canvasName = result.name;
        await refreshCanvasList(context.canvasId).catch(() => {
          if (isCurrentCase(context)) toast('画布已保存，画布列表暂未刷新', 'warn', context);
        });
      }
      return result;
    }),
    openCase: openManagedCase,
    canLeave: async context => {
      if (window.FundsImportWorkflow && !await window.FundsImportWorkflow.canWrite(context)) throw new Error('流水导入尚未结束，请先核对');
      if (window.FundsDataToolsActions?.blocked(context)) throw new Error('本案件资料更新尚未确认，请先完成数据工具中的操作');
      if (window.FundsMainAccountsActions?.blocked(context)) throw new Error('主账号标记尚未确认，请先在主账号管理中核对');
      if (window.FundsAgentOutputs?.confirmFileClose && !await window.FundsAgentOutputs.confirmFileClose()) return false;
      return isCurrentCase(context) && (!hasNodeDrafts() || await leaveNodeDrafts()) && isCurrentCase(context);
    },
    download: downloadBlob, notify: toast,
  });
}

async function refreshAccountIdentity(context, authoritativeRows = null) {
  const binding = caseContext(), graph = state.graph, view = state.graphView, revision = view.revision;
  const rows = authoritativeRows || await caseRequest(`/api/account-ids/list?case_id=${encodeURIComponent(context.caseId)}`);
  if (!isCurrentCase(context, false) || !isCurrentCase(binding) || state.graph !== graph || state.graphView !== view || view.revision !== revision) return;
  const identities = new Map(rows.map(row => [String(row.account), row.id_no]));
  window.FundsEntitySearch?.invalidateAll();
  for (const node of state.lastGraph.nodes) node.id_no = identities.get(String(node.account)) || null;
  const nodes = new Map(state.lastGraph.nodes.map(node => [String(node.account), node]));
  const autoPaint = graph?.get?.('autoPaint') !== false;
  graph?.setAutoPaint?.(false);
  try { for (const item of graph?.getNodes?.() || []) {
    const model = item.getModel(), source = nodes.get(String(model.id));
    if (!source) continue;
    const data = { ...(model.data || source), id_no: source.id_no };
    const text = nodeLabel(data), update = { data, fundsLabel: text };
    // Preserve LOD's absent label instead of revealing every hidden label.
    if (model.label !== undefined) update.label = text;
    graph.updateItem(item, update);
  } } finally { graph?.setAutoPaint?.(autoPaint); if (autoPaint) graph?.paint?.(); }
  for (const [key, draft] of nodeDrafts) {
    if (nodeDraftDirty(draft)) continue;
    let account; try { account = JSON.parse(key).at(-1); } catch (_) { continue; }
    draft.idBase = draft.idValue = identities.get(String(account)) || '';
  }
  if (nodeWorkspaceIsCurrent(nodeWorkspace) && nodeWorkspace.phase === 'ready' && !nodeDraftDirty(nodeWorkspace.draft)) {
    const saved = identities.get(String(nodeWorkspace.account)) || '';
    nodeWorkspace.node.id_no = saved || null;
    nodeWorkspace.draft.idBase = nodeWorkspace.draft.idValue = saved;
    if ($('#ndIdInput')) $('#ndIdInput').value = saved;
  }
  rebuildGraphViewport(); applyGraphLabels(); state.graphSelection?.refresh();
  syncNodeWorkspaceControls();
  // Identity is part of the applied entity/counterparty query. Retire its page
  // window before later scroll reads can mix old and newly matched rows.
  await doSearch(state.search.page || 1, { refresh: true });
  if (!isCurrentCase(binding)) return;
  window.FundsAppNavigation?.accountsChanged();
}

async function refreshMainAccountRoles(context, rows) {
  const binding = caseContext(), graph = state.graph, view = state.graphView, revision = view.revision;
  const fresh = await caseRequest(`/api/graph?case_id=${encodeURIComponent(context.caseId)}&canvas_id=${encodeURIComponent(binding.canvasId || 0)}`);
  if (!isCurrentCase(context, false) || !isCurrentCase(binding) || state.graph !== graph || state.graphView !== view || view.revision !== revision) return;
  if (!Array.isArray(fresh.nodes)) throw new Error('图谱账号资料未能读取');
  const roles = new Map(fresh.nodes.map(node => [String(node.account), node]));
  if (roles.size !== state.lastGraph.nodes.length || state.lastGraph.nodes.some(node => !roles.has(String(node.account)))) {
    // Marking or unmarking a main account draws or takes off automatic steps: the canvas is read anew,
    // and nothing of the old graph is patched.
    return loadGraph(true, binding);
  }
  // A role refresh can finish while the user is editing. Release the old
  // geometry and history owner before advancing the view revision.
  view.edgeGesture?.cancel();
  cancelAnnotationDrag?.();
  state.graphSelection?.cancelMove?.();
  const selected = [...(state.graphSelection?.ids || [])];
  const nodeDetail = nodeWorkspaceIsCurrent(nodeWorkspace) ? nodeWorkspace : null;
  const edgeDetail = edgeWorkspaceIsCurrent(edgeWorkspace) ? edgeWorkspace : null;
  if (nodeDetail?.phase === 'ready') captureNodeDraft(nodeDetail);
  revokeGraphReads(); restoreGraphClipping();
  clearTimeout(view.labelTimer); view.labelTimer = null;
  if (view.viewportFrame != null) cancelAnimationFrame(view.viewportFrame);
  view.viewportFrame = null; view.revision += 1;
  state.mainAccounts = new Set(rows.map(row => String(row.account)));
  state.lastGraph.main_accounts = [...state.mainAccounts];
  for (const node of state.lastGraph.nodes) {
    const role = roles.get(String(node.account)); node.is_main = role.is_main === 1 ? 1 : 0; node.is_same_name = role.is_same_name === 1 ? 1 : 0;
  }
  const nodes = new Map(state.lastGraph.nodes.map(node => [String(node.account), node]));
  const autoPaint = graph?.get?.('autoPaint') !== false;
  let applied = false;
  const patch = () => {
    applied = true;
    for (const item of graph?.getNodes?.() || []) {
      const model = item.getModel(), source = nodes.get(String(model.id)); if (!source) continue;
      const data = { ...(model.data || source), is_main: source.is_main, is_same_name: source.is_same_name };
      const text = nodeLabel(data), photo = nodePhotoUrl(data);
      const update = { data, fundsLabel: text, size: nodeSize(data), style: photo ? {} : nodeStyle(data) };
      if (model.label !== undefined) update.label = text;
      if (photo) update.img = photo;
      graph.updateItem(item, update);
    }
  };
  graph?.setAutoPaint?.(false);
  try {
    state.graphSelection?.rebind(selected, patch);
    if (!applied) patch();
    for (const edge of graph?.getEdges?.() || []) edge.refresh?.();
    syncNodeIdentityRings(); syncGraphEdgeLabels(); restoreEdgeLabelPositions();
    view.fullIndex = FundsGraphView.createIndex(state.lastGraph);
    view.index = FundsGraphView.createIndex({ nodes: (graph?.getNodes?.() || []).map(item => item.getModel().data),
      edges: (graph?.getEdges?.() || []).map(item => item.getModel().data).filter(Boolean) });
    rebuildGraphViewport(); applyGraphLabels(); state.graphSelection?.refresh();
  } finally { graph?.setAutoPaint?.(autoPaint); if (autoPaint) graph?.paint?.(); }
  if (nodeDetail) {
    nodeDetail.revision = view.revision; nodeDetail.readSequence += 1;
    const role = nodes.get(String(nodeDetail.account));
    if (role) nodeDetail.node = { ...nodeDetail.node, is_main: role.is_main, is_same_name: role.is_same_name };
    nodeDetail.mainInfo = rows.find(row => row.account === nodeDetail.account);
    if (nodeDetail.phase === 'ready') { nodeDetail.scroll?.destroy(); renderNodeWorkspace(nodeDetail); }
    else if (nodeDetail.phase === 'loading') await loadNodeWorkspace(nodeDetail);
  }
  if (edgeDetail) edgeDetail.revision = view.revision;
  updateGraphViewStatus(); syncNodeWorkspaceControls();
  window.FundsAppNavigation?.accountsChanged();
}

function installMainAccounts() {
  function blocker(context) {
    if (!context.caseId || !isCurrentCase(context, false)) return '请先选择案件';
    if (accountReadOnly()) return '当前画布不可编辑，请重新打开';
    if (window.FundsDataToolsActions?.blocked(context)) return '数据工具操作尚未结束，请先完成或核对';
    const cases = caseWorkspace?.status(), canvas = window.FundsCanvasActions?.status(), exported = exportWorkspace?.status();
    if (externalImportPending(context)) return '流水导入尚未结束，请先核对';
    if (cases?.pending || cases?.phase === 'unknown' || canvas?.pending || canvas?.unknown || exported?.pending) return '案件或画布正在处理，请稍后操作';
    if ([...accountDataWrites].some(write => String(write.caseId) === String(context.caseId)) || nodeWrites.size || pcState.binding || nodeConfirmation || nodeWorkspace?.confirming) return '账户资料正在处理，请稍后操作';
    if (['loading','removing'].includes(nodeWorkspace?.phase) || batchView.deleting) return '案件资料正在处理，请稍后操作';
    if (layoutJob || state.graphLoading || state.graphView.exportDepth || state.graphSelection?.status?.().dragging || window.FundsCanvasEditor?.history?.status?.().busy) return '画布正在处理，请稍后操作';
    return '';
  }
  const view = window.FundsMainAccountsView.create(document, { isCurrent: isCurrentCase,
    readCaseName: context => state.cases.find(row => String(row.id) === String(context.caseId))?.name || `案件 #${context.caseId}` });
  const actions = window.FundsMainAccounts.create({
    context: caseContext, isCurrent: isCurrentCase, ready: (_action, context) => !blocker(context),
    canWrite: async context => {
      if (hasNodeDrafts()) throw new Error('账户资料有未保存修改，请先保存或放弃后再更改主账号');
      const reason = blocker(context); if (reason) throw new Error(reason);
      if (window.FundsImportWorkflow && !await window.FundsImportWorkflow.canWrite(context)) throw new Error('流水导入尚未结束，请先在导入窗口核对结果');
      if (!isCurrentCase(context, false)) return false;
      const after = blocker(context); if (after) throw new Error(after);
      return true;
    },
    request: caseRequest, show: view.show, dismiss: view.dismiss, publish: refreshMainAccountRoles,
    onState: next => {
      operationFeedbackChanged();
      view.onState(next); syncNodeWorkspaceControls(); dataToolsWorkspace?.sync();
      // Refresh the shared history/membership controls from the same lock.
      window.dispatchEvent(new CustomEvent('funds:main-accounts-state', { detail: { blocked: next.pending || next.unknown } }));
    }
  });
  view.attach(actions);
  $('#btnMainActions').onclick = () => {
    if (!actions.open($('#btnMainActions'))) toast(blocker(caseContext()) || '其他案件的主账号操作尚未结束，请先核对', 'err');
  };
  return actions;
}

async function manageNodeMainAccount(workspace) {
  const actions = window.FundsMainAccountsActions;
  if (accountReadOnly() || !actions || !nodeWorkspaceIsCurrent(workspace)) return;
  if (!actions.open($('#btnMainActions'))) { toast('案件或账户资料正在处理，请稍后操作', 'err'); return; }
  if (actions.status().pending || actions.status().unknown || !await actions.refresh() || !nodeWorkspaceIsCurrent(workspace)) return;
  const row = actions.status().rows.find(item => item.account === workspace.account);
  if (row) return actions.prepare('remove', row);
  actions.showSearch();
  if (await actions.search(workspace.account, 1, true) && nodeWorkspaceIsCurrent(workspace)) {
    const candidate = actions.status().candidates.find(item => item.account === workspace.account);
    if (candidate) return actions.prepare('manual', candidate);
  }
}

function installDataTools() {
  const sameCase = context => String(context?.caseId) === String(state.caseId);
  const caseBusy = context => {
    const value = caseWorkspace?.status();
    return String(value?.context?.caseId) === String(context.caseId) && (value.pending || value.phase === 'unknown');
  };
  const ready = (_action, context) => isCurrentCase(context, false) && !accountReadOnly() && !caseBusy(context)
    && !window.FundsMainAccountsActions?.blocked(context)
    && !externalImportPending(context)
    && ![...accountDataWrites].some(write => String(write.caseId) === String(context.caseId))
    && !nodeWrites.size && !pcState.binding && !nodeConfirmation && !nodeWorkspace?.confirming
    && nodeWorkspace?.phase !== 'removing' && !layoutJob && !state.graphLoading
    && !state.graphView.exportDepth && !window.FundsCanvasEditor?.history?.status?.().busy;
  const view = window.FundsDataTools.createView(document, {
    context: caseContext, isCurrent: isCurrentCase,
    readCaseName: context => state.cases.find(row => String(row.id) === String(context.caseId))?.name || `案件 #${context.caseId}`
  });
  const actions = window.FundsDataTools.create({
    context: caseContext, isCurrent: isCurrentCase, ready,
    canWrite: async (context, action) => {
      if (hasNodeDrafts()) throw new Error(`账户资料有未保存修改，请先保存或放弃后再${action === 'demo' ? '加入演示数据' : '导入'}`);
      if (!ready('import', context)) throw new Error('案件或账户资料正在处理，请稍后操作');
      if (window.FundsImportWorkflow && !await window.FundsImportWorkflow.canWrite(context)) throw new Error('流水导入尚未结束，请先在导入窗口核对结果');
      return isCurrentCase(context, false) && ready('import', context);
    },
    request: caseRequest, show: view.show, dismiss: view.dismiss, pickFile: view.pickFile,
    notify: toast,
    onState: value => {
      operationFeedbackChanged();
      view.onState(value); syncNodeWorkspaceControls();
      const otherCase = value.blocked && !sameCase(value.operationContext);
      for (const id of ['btnImportIds', 'btnSample']) {
        const row = $('#' + id);
        // Own pending/unknown work must remain reachable to reopen its status.
        const disabled = otherCase || (!value.blocked && !ready('import', caseContext()));
        row.setAttribute('aria-disabled', String(disabled));
        row.title = disabled ? otherCase ? '其他案件的数据工具操作尚未结束' : '案件资料正在处理，请稍后操作' : '';
      }
      $('#btnIdTpl').setAttribute('aria-disabled', String(value.templatePending));
      $('#btnSample2').disabled = value.blocked || !ready('demo', caseContext());
    },
    publish: async (action, context) => {
      if (!isCurrentCase(context, false)) return;
      if (action === 'import') return refreshAccountIdentity(context);
      await refreshStats();
      if (!isCurrentCase(context, false)) return;
      await doSearch(state.search.page || 1, { refresh: true });
      if (isCurrentCase(context, false)) { await loadBatches(); await window.FundsAppNavigation?.dataChanged(); }
    },
    reconcile: async (action, context) => {
      const reader = caseContext();
      const rows = await caseRequest(`${action === 'import' ? '/api/account-ids/list' : '/api/batches'}?case_id=${encodeURIComponent(context.caseId)}`);
      if (!isCurrentCase(reader) || String(reader.caseId) !== String(context.caseId)) return rows;
      // A read confirms current facts, not whether the unknown write committed.
      if (action === 'import') await refreshAccountIdentity(reader, rows);
      else {
        await refreshStats();
        if (isCurrentCase(reader)) await doSearch(state.search.page || 1, { refresh: true });
        if (isCurrentCase(reader)) await loadBatches();
      }
      return rows;
    },
    downloadTemplate: async context => {
      const blob = await caseRequest('/api/account-ids/template', {}, true);
      if (isCurrentCase(context, false)) downloadBlob(blob, '账号身份证对照表模板.xlsx');
    }
  });
  view.attach(actions);
  $('#btnImportIds').onclick = () => actions.open('import', $('#btnDataActions'));
  $('#btnIdTpl').onclick = () => actions.downloadTemplate();
  $('#btnSample').onclick = () => actions.open('demo', $('#btnDataActions'));
  document.addEventListener('funds:toolbar-menu-change', event => {
    if (event.detail?.open && event.detail.menuId === 'dataActions') actions.sync();
  });
  window.addEventListener('funds:graph-metric', () => actions.sync());
  return actions;
}

function bindWorkspaceCamera() {
  window.addEventListener('fundstrace:workspace-resize', event => {
    const detail=event.detail||{};
    if(detail.phase==='prepare' || detail.phase==='start') {
      // A group-drag preview caches canvas-local coordinates. Finish it before
      // chrome starts moving, retaining the selection and committed geometry.
      if(state.graphSelection?.status?.().dragging)state.graphSelection.rebind([...state.graphSelection.ids]);
    }
    if(detail.reason==='sidebar') {
      if(detail.phase==='prepare')state.graphCamera?.beginSidebar?.({collapsed:detail.sidebarCollapsed});
      if(detail.phase==='end')state.graphCamera?.endSidebar?.();
    } else if(detail.phase==='start')state.graphCamera?.cancelComposition?.();
  });
}

function bindWorkspaceActions() {
  const triggers = new Map();
  $$('.action-dialog').forEach(dialog => {
    if (dialog.id === 'exportActions' || dialog.id === 'caseActions') return;
    dialog.querySelectorAll('[data-dialog-close]').forEach(button => { button.onclick = () => dialog.close(); });
    // Close before the existing action runs, so text inputs/file pickers are not behind the native dialog.
    dialog.addEventListener('click', event => {
      if (event.target.closest?.('[data-dialog-action]')) dialog.close();
    }, true);
    dialog.addEventListener('close', () => {
      const trigger = triggers.get(dialog); triggers.delete(dialog); trigger?.focus();
    });
  });
  $$('[data-action-dialog]').forEach(button => {
    button.onclick = () => {
      window.FundsToolbarMenu?.close('dialog');
      if (button.dataset.actionDialog === 'exportActions') return exportWorkspace?.open(button);
      if (button.dataset.actionDialog === 'caseActions') return caseWorkspace?.open(button);
      const dialog = document.querySelector('#' + button.dataset.actionDialog);
      if (!dialog || dialog.open) return;
      const current = state.cases.find(item => item.id === state.caseId);
      const caseName = current?.name || String(state.caseId || '未选择');
      dialog.querySelectorAll('[data-current-case]').forEach(label => {
        label.textContent = `当前案件：${caseName} · 画布：${state.canvasName || '默认画布'}`;
      });
      triggers.set(dialog, button); dialog.showModal();
    };
  });
}

function bindUI() {
  caseWorkspace = installCaseWorkspace();
  bindWorkspaceActions();
  bindFlowTableView();
  bindFlowTableScroll();
  bindBatchUI();
  // 左侧 tab
  const sidebarTabs = $$('.tab');
  sidebarTabs.forEach((tab, index) => {
    tab.onclick = () => switchTab(tab.dataset.tab);
    tab.onkeydown = event => {
      if (event.ctrlKey || event.altKey || event.metaKey || event.isComposing) return;
      const last = sidebarTabs.length - 1;
      const next = { ArrowLeft: index ? index - 1 : last, ArrowRight: index === last ? 0 : index + 1,
        Home: 0, End: last }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      if (index === next) return;
      sidebarTabs[next].focus();
      switchTab(sidebarTabs[next].dataset.tab);
    };
  });

  // 查询
  $('#btnSearch').onclick = () => doSearch(1);
  $('#btnReset').onclick = () => {
    ['#fAccount', '#fName', '#fCounter', '#fKw', '#fMin', '#fMax', '#fFrom', '#fTo'].forEach(s => $(s).value = '');
    doSearch(1);
  };
  $('#flowTbody').addEventListener('click', e => {
    const tr = e.target.closest('tr[data-id]');
    if (!tr) return;
    const id = tr.dataset.id;
    const button=e.target.closest('.act-track');
    if (button) {
      if (button.disabled) return;
      const ids=flowObservationIds(tr),tracked=new Set([...state.tracked].map(String));
      const included=!ids.some(id=>tracked.has(String(id))),queue=window.FundsCanvasEditor?.membership;
      // Rows clicked one after another wait for their turn, also while the canvas is busy.
      if(queue)void queue.set(ids,included,{announce:true});
      else void (included ? trackFlows : untrackFlows)(ids);
      return;
    }
    openContext(id);
  });
  $('#flowTbody').addEventListener('keydown', event => {
    if (event.isComposing || event.keyCode === 229 || event.repeat || event.ctrlKey || event.metaKey || event.altKey) return;
    const row = event.target.closest('tr[data-id]');
    if (!row || event.target !== row) return;
    if (event.key === 'Enter') { event.preventDefault(); openContext(row.dataset.id); }
    if (event.key === ' ') {
      event.preventDefault(); const checkbox = row.querySelector('.flow-ck');
      if (checkbox) { checkbox.checked = !checkbox.checked; syncFlowCkCount(); }
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      const next = event.key === 'ArrowDown' ? row.nextElementSibling : row.previousElementSibling;
      if (next?.matches('tr[data-id]')) { event.preventDefault(); next.focus(); }
    }
  });
  // 勾选/全选（checkbox 的 click 会冒泡，但 stopPropagation 防止触发行点击）
  $('#flowTbody').addEventListener('change', e => {
    if (e.target.classList.contains('flow-ck')) syncFlowCkCount();
  });
  $('#flowTbody').addEventListener('click', e => {
    if (e.target.classList.contains('flow-ck')) e.stopPropagation();
  }, true);
  $('#flowCkAll').onchange = e => {
    $$('#flowTbody .flow-ck').forEach(c => { c.checked = e.target.checked; });
    syncFlowCkCount();
  };
  // 批量追踪：勾选的每笔流水自动取来源/去向的最近 X 笔（仅本方账单）上图
  $('#btnBulkTrack').onclick = async () => {
    const ids = window.FundsTableDrafts?.selectedIds?.()
      ?? $$('#flowTbody .flow-ck').filter(c => c.checked).flatMap(flowObservationIds);
    if (!ids.length) return toast('请先勾选要追踪的流水', 'err');
    const dir = $('#bulkDir').value;
    const x = Math.max(1, Math.min(50, Number($('#bulkX').value) || 5));
    const btn = $('#btnBulkTrack');
    btn.disabled = true;
    try {
      const r = await api('/api/track/bulk', { method: 'POST',
        ...jsonOpts({ case_id: state.caseId, flow_ids: ids, direction: dir, x, canvas_id: state.canvasId || 0 }) });
      const dirLabel = dir === 'source' ? '来源' : '去向';
      const notMain = (r.skipped_not_main || []).length;
      const zero = (r.detail || []).filter(d => d.picked === 0 && d.is_main && !['pending', 'retained_until', 'range'].includes(d.reason)).length;
      const kept = (r.detail || []).filter(d => ['retained_until', 'range'].includes(d.reason)).length;
      const pendingRows = (r.detail || []).filter(d => d.reason === 'pending'), pending = pendingRows.length;
      // Where each dot is: the record's edge, or its own node's subtotal line
      // when it has no counterparty (Mid 4).
      const onLines = pendingRows.filter(d => d.dot?.on === 'subtotal'), onEdges = pending - onLines.length;
      const lineNames = [...new Set(onLines.map(d => `「${d.dot.label}」`))].join('、');
      const dotPlace = onLines.length && onEdges ? `该记录连线（${onEdges} 条）和本方账户节点的${lineNames}小计行（${onLines.length} 条）`
        : onLines.length ? `本方账户节点的${lineNames}小计行` : '该记录连线';
      let msg = `批量追踪完成：${r.anchors} 条起点记录及其${dirLabel}记录共上图 ${r.tracked} 条`;
      if (r.undrawable?.count) msg += `；${r.undrawable.count} 条两端都没有可显示的账号，未追踪`;
      if (notMain) msg += `；${notMain} 条起点记录被跳过（${dirLabel === '来源' ? '付款' : '收款'}方不是主账号，无法追踪）`;
      if (zero) msg += `；${zero} 条起点记录在本方账单中无${dirLabel}流水（仅上图了该记录）`;
      if (pending + kept) msg += `；${pending + kept} 条起点记录的${dirLabel}未能唯一认定，未上图`
        + (pending ? `，${kept ? `其中 ${pending} 条` : ''}已在${dotPlace}标出小黄点` : '');
      if (r.recorded_destination) msg += '。已找到共同下游原行，可在画布追踪核对查看资金上限。';
      toast(msg);
      state.forceFit = false;
      await loadGraph();
      await doSearch(state.search.page || 1, { refresh: true });
    } catch (err2) {
      toast('批量追踪失败：' + err2.message, 'err');
    } finally {
      btn.disabled = false;
    }
  };

  // Changing cases is explicit and retains the captured generation across draft confirmation.
  $('#caseSelect').onchange = async e => {
    const value = e.target.value, context = caseContext();
    e.target.value = String(state.caseId);
    await openManagedCase(value, context);
  };

  $('#graphLabelMode').onchange = event => {
    state.graphView.labelMode = event.target.value === 'all' ? 'all' : 'auto';
    scheduleGraphLabels();
  };
  if (!window.FundsNeighborhood) {
    $('#btnNeighborhood').onclick = () => exploreNeighborhood($('#neighborAccount').value.trim(), true, { direction: $('#neighborDirection').value });
    $('#neighborAccount').onkeydown = event => { if (event.key === 'Enter' && !event.isComposing && !event.repeat && event.keyCode !== 229) exploreNeighborhood(event.target.value.trim(), true, { direction: $('#neighborDirection').value }); };
    $('#btnExpandNeighbors').onclick = () => exploreNeighborhood(state.graphView.root);
  }
  $('#btnGraphOverview').onclick = showGraphOverview;
  bindMinimapNavigation();
  // 图谱工具
  $('#layoutSel').onchange = e => { const previous=state.layout;state.layout = e.target.value; return relayout(true,false,previous); };
  initEdgeLabels();
  $$('#edgeLabelGroup .edge-ck, #toolbarDisplayExtra .edge-ck').forEach(ck => {
    ck.checked = state.edgeLabels.has(ck.dataset.em);
    ck.onchange = () => {
      if (ck.checked) state.edgeLabels.add(ck.dataset.em);
      else state.edgeLabels.delete(ck.dataset.em);
      saveEdgeLabels();
      renderGraph();
    };
  });
  // 身份证号显示开关（节点标签第三行）
  const idCk = $('#showIdCk');
  if (idCk) {
    idCk.checked = state.showIds;
    idCk.onchange = () => {
      state.showIds = idCk.checked;
      preferenceStorage.setItem('fund_show_ids', state.showIds ? '1' : '0');
      renderGraph();
    };
  }
  // 节点照片显示开关
  const phCk = $('#showPhotoCk');
  if (phCk) {
    phCk.checked = state.showPhotos;
    phCk.onchange = () => {
      state.showPhotos = phCk.checked;
      preferenceStorage.setItem('fund_show_photos', state.showPhotos ? '1' : '0');
      state.forceRebuild = true;   // 照片节点与圆点互切需整图重建
      renderGraph();
    };
  }
  bindPhotoCrop();
  bindCanvases();
  dataToolsWorkspace = installDataTools();
  bindWorkspaceCamera();
  window.FundsDataToolsActions = dataToolsWorkspace;
  dataToolsWorkspace.sync();
  mainAccountsWorkspace = installMainAccounts();
  window.FundsMainAccountsActions = mainAccountsWorkspace;
  mainAccountsWorkspace.sync();
  syncEdgeTypeControl();
  $('#edgeTypeSel').onchange = e => {
    const value=e.target.value,key=state.graphView.selectedEdge;
    if(!['line','polyline','quadratic'].includes(value) || state.graphLoading || layoutJob)return syncEdgeTypeControl();
    if(key && _selItem?.getModel?.().source===_selItem?.getModel?.().target)return;
    // No relation selected: the whole canvas takes this line, and so does
    // everything added, expanded, reopened or exported later. Lines the user
    // set one by one keep their own choice.
    const work=key?()=>{
      captureEdgeLabelRatios();savePositions();state.edgeTypes[key]=value;state.forceFit=false;renderGraph();
    }:()=>{
      if(state.edgeType===value)return;
      captureEdgeLabelRatios();savePositions();state.edgeType=value;state.forceFit=false;renderGraph();
      try{preferenceStorage.setItem('fund_edge_type',value);}catch(_){/* The canvas keeps the choice; only this device's default is not stored. */}
    };
    if(window.FundsCanvasEditor?.command)return window.FundsCanvasEditor.command(key?'修改所选关系线型':'修改全部关系线型',work);
    return work();
  };
  $('#btnRelayout').onclick = () => relayout(true,false,state.layout,null,FundsGraphLayout.directed(state.layout));
  $('#btnArrangeLabels').onclick = () => {const previous=state.layout;state.layout='structural';window.FundsCanvasEditor?.syncControls?.();return relayout(true,true,previous);};
  $('#btnFit').onclick = () => {if(graphCameraInteractionAllowed())fitGraph(1.6);};
  $('#btnClearGraph').onclick = async () => {
    const where = state.canvasName ? `画布「${state.canvasName}」` : '默认画布';
    if (!confirm(`清空${where}的全部追踪（已上图流水）？其他画布不受影响。`)) return;
    await api(`/api/graph?case_id=${state.caseId}&canvas_id=${state.canvasId || 0}`, { method: 'DELETE' });
    state.positions = {};
    state.edgeLabelPos = {}; state.edgeBendPos = {}; state.edgeSnapshotLabels = {}; state.edgeTypes = {};
    toast(`${where}已清空`);
    await loadGraph();
  };

  // PNG and PDF share one mutable G6 canvas. Queue only the sampling step;
  // each job owns its dimensions/camera and relinquishes them before the next.
  /* 打印样式：导出的 PNG/PDF 统一白底黑字（省墨、便于打印）。
     只把文字改成黑墨，节点/关系颜色仍保留原有业务含义；逐项记住原值以便还原屏幕主题。 */
  const PRINT_PAPER = '#ffffff', PRINT_INK = '#111111';
  function applyPrintInk(items) {
    const saved = [];
    for (const item of items) {
      for (const shape of item?.getContainer?.()?.get?.('children') || []) {
        if(shape?.get?.('name')==='funds-label-underline') {
          const before=shape.attr('stroke');saved.push([shape,'stroke',before]);shape.attr('stroke',PRINT_INK);continue;
        }
        if (shape?.get?.('name') === 'funds-edge-selection-outline') continue;
        // 标注的颜色是用户显式选择，打印样式不强行转黑。
        if (shape?.get?.('name') === 'funds-node-annotation') continue;
        if (shape?.get?.('type') !== 'text' || !shape.attr) continue;
        const before = shape.attr('fill');
        if (before == null || before === PRINT_INK) continue;
        saved.push([shape, 'fill', before]);
        shape.attr('fill', PRINT_INK);
      }
    }
    window.FundsGraphViewport?.setPrinting?.(true);
    return () => {
      window.FundsGraphViewport?.setPrinting?.(false);
      for (const [shape, property, value] of saved) shape.attr(property, value);
    };
  }
  const imageExportQueue = [];
  let imageExportActive = false;
  function drainImageExports() {
    if (imageExportActive || !imageExportQueue.length) return;
    const { scale, current, resolve } = imageExportQueue.shift();
    if (!current()) { resolve(null); return drainImageExports(); }
    imageExportActive = true;
    state.graphCamera?.resize();
    const c = $('#graphContainer'), W = c.clientWidth, H = c.clientHeight;
    const graph = state.graph, view = state.graphView;
    const originalMaxZoom = graph.get?.('maxZoom');
    const samplingZoom = typeof graph.set === 'function' && Number.isFinite(originalMaxZoom) && originalMaxZoom > 0;
    const selection=state.graphSelection,visualsVisible=selection?.status?.().visualsVisible!==false;
    const selectedEdgeKey=view.selectedEdge,selectedEdge=selectedEdgeKey&&view.edgeItems.get(selectedEdgeKey);
    const selectedOutline=(selectedEdge?.getContainer?.()?.get?.('children')||[]).find(shape=>shape.get('name')==='funds-edge-selection-outline');
    const edgeOutlineVisible=selectedOutline?.get?.('visible')!==false;
    const recent=(graph.getNodes?.()||[]).filter(item=>item.hasState?.('recent')||(item.getStates?.()||[]).includes('recent'));
    const footerHeight=0;
    let exportGeometry=null,camera = null, finished = false, timer, restorePrintInk = null;
    const done = url => {
      if (finished) return;
      finished = true; clearTimeout(timer);
      if (cancelGraphImageExport === cancel) cancelGraphImageExport = null;
      const owned = current();
      // 打印墨色必须在下一次上屏绘制之前还原，屏幕主题保持原样。
      try{restorePrintInk?.();restorePrintInk = null;}catch(_){/* disposed sampling canvas */}
      try{exportGeometry?.restore();}catch(_){/* disposed canvas */}
      if (samplingZoom) { try { graph.set('maxZoom', originalMaxZoom); } catch (_) { /* disposed sampling graph */ } }
      view.exportDepth = Math.max(0, view.exportDepth - 1);view.exportFooterHeight=0;delete view.exportLabelScale;
      syncMinimapNavigation();
      if (owned) {
        applyGraphTheme({ paint: false });
        try { graph.changeSize(W, H); } catch (_) { /* Release ownership even if G6 restoration fails. */ }
        if (camera) {
          try { graph.get('group').setMatrix(camera); graph.paint(); } catch (_) { /* The graph may be disposing. */ }
          try { applyGraphViewport(); applyGraphLabels(); } catch (_) { /* Keep the queue usable. */ }
        } else { try { fitGraph(1.6); } catch (_) { /* Older host adapters have no camera API. */ } }
        for(const item of recent){try{graph.setItemState(item,'recent',true);}catch(_){/* removed */}}
        try{applyPendingGraphRecent(view,graph);}catch(_){/* Preserve queue ownership on redraw failure. */}
        try{selection?.setVisualsVisible?.(visualsVisible);}catch(_){/* Restore independent adornments even if an adapter fails. */}
        try{
          refreshSelectedEdgeAppearance();
          if(!edgeOutlineVisible&&view.selectedEdge===selectedEdgeKey) {
            (selectedEdge?.getContainer?.()?.get?.('children')||[]).find(shape=>shape.get('name')==='funds-edge-selection-outline')?.hide?.();
          }
          graph.paint();
        }catch(_){/* A rendering failure must not lock the export queue. */}
      }
      state.graphCamera?.resume();
      imageExportActive = false;
      resolve(owned ? url : null);
      Promise.resolve().then(drainImageExports);
    };
    const cancel = () => done(null);
    cancelGraphImageExport = cancel;
    window.FundsGraphMotion?.finish(graph);
    view.exportDepth += 1;view.exportFooterHeight=footerHeight;view.exportLabelScale=scale;
    state.graphCamera?.cancelFocus?.('export');
    syncMinimapNavigation();
    try {
      clearGraphLocateFeedback(); clearGraphHover();
      selection?.setVisualsVisible?.(false);
      for(const item of recent)graph.setItemState(item,'recent',false);
      const group=graph.get?.('group'),matrix=group?.getMatrix?.();
      // G6 represents an untouched identity transform as null. It is still a
      // real camera to restore, unlike an older host with no matrix API.
      camera = matrix ? Array.from(matrix) : typeof group?.setMatrix==='function'&&typeof group?.getMatrix==='function'
        ? [1,0,0,0,1,0,0,0,1] : null;
      restoreGraphClipping(view);
      graph.changeSize(W * scale, H * scale);
      if (samplingZoom) graph.set('maxZoom', originalMaxZoom * scale);
      graph.fitView([40*scale,40*scale,footerHeight+40*scale,40*scale]);
      applyGraphLabels();
      exportGeometry=window.FundsGraphExportGeometry?.prepare({
        graph,width:W*scale,height:H*scale,footerHeight,scale,
        applyLabels:()=>applyGraphLabels(false),
        labelBounds:(item,kind)=>graphLabelBounds(item,kind,true),
        bodyBounds:graphNodeBodyBounds,itemBounds:graphItemBounds,unprojector:graphUnprojector,
        fitViewport:window.FundsGraphLayout?.fitViewport,
        restoreEdge:item=>{
          window.FundsGraphLabelGeometry?.restoreEdge(item,{style:graphRelationStyle(item.getModel())});
          return ()=>{if(current())syncGraphEdgeLabel(item);};
        },
      });
      restorePrintInk = applyPrintInk([...(graph.getNodes?.() || []), ...(graph.getEdges?.() || [])]);
      graph.paint();
      timer = setTimeout(() => {
        if (finished) return;
        if (!current()) return done(null);
        try { done(graph.toDataURL('image/png', PRINT_PAPER)); } catch (_) { done(null); }
      }, 400);
    } catch (_) { done(null); }
  }
  function exportHiResPng(scale = 2, current = () => true) {
    return new Promise(resolve => { imageExportQueue.push({ scale, current, resolve }); drainImageExports(); });
  }



  // 采集当前画布快照：节点坐标/样式、边线型/折点、标注内容及其拖动位置（所见即所得导出用）
  async function collectGraphSnapshot(options = {}) {
    const g = state.graph, context = caseContext(), revision = layoutSequence, view = state.graphView, viewRevision = view.revision;
    const current = () => isCurrentCase(context) && state.graph === g && layoutSequence === revision
      && view === state.graphView && viewRevision === view.revision;
    if (!g || !state.graphInited || state.graphLoading || layoutJob) return null;
    const sel = $('#caseSelect');
    const caseName = sel?.selectedOptions?.[0]?.textContent
      || state.cases.find(item => item.id === context.caseId)?.name || '';
    const container = $('#graphContainer'), width = container.clientWidth, height = container.clientHeight;
    const metadata = (source, keys) => {
      const result = {};
      for (const key of keys) if (source[key] !== undefined) result[key] = source[key];
      // Copy canonical strings and arrays before any photo fetch can yield.
      return JSON.parse(JSON.stringify(result));
    };
    const scope = options.scope === 'all' ? 'all' : 'visible', embedPhotos=options.embedPhotos!==false;
    const projection = scope === 'visible' ? window.FundsInvestigation?.displayGraph(state.lastGraph) || state.lastGraph : state.lastGraph;
    const projectionMetadata = metadata(projection, ['analysis_revision', 'statistics_policy', 'transaction_count']);
    if (projection.funds) Object.assign(projectionMetadata, { source_funds: metadata(projection, ['funds']).funds,
      source_funds_scope: scope === 'visible' && window.FundsInvestigation?.active?.() ? 'time_window_selection' : 'tracked_selection' });
    const liveNodes = g.getNodes(), liveEdges = g.getEdges();
    const nodeItems=new Map(liveNodes.map(item=>[item.getModel().id,item]));
    const edgeItems = new Map(liveEdges.map(item => [edgeKey(item.getModel()), item]));
    const nodeSources = scope === 'all' ? state.lastGraph.nodes.map(source => {
      const live = nodeItems.get(source.account)?.getModel();
      if (live) return {...live,data:source,fundsLabel:nodeLabel(source),size:nodeRenderSize(source),style:nodePhotoUrl(source)?{}:nodeStyle(source)};
      const position = state.positions[source.account] || FundsGraphLayout.seed(source.account, width, height);
      const size=nodeRenderSize(source);
      return {id: source.account, ...position, label: nodeLabel(source), size,
        style: nodePhotoUrl(source) ? {} : nodeStyle(source), data: source};
    }) : liveNodes.map(item => item.getModel());
    const prepared = nodeSources.map(m => {
      const source = m.data || {},item=nodeItems.get(m.id);
      const offset=labelShapes(item||{}).find(shape=>shape.get('name')==='text-shape')?._fundsLabelOffset;
      const custom=state.presentation.nodeStyles?.[m.id];
      return { photoUrl: embedPhotos?nodePhotoUrl(source):null, node: {
        id: m.id, x: Math.round((m.x || 0) * 100) / 100, y: Math.round((m.y || 0) * 100) / 100,
        type:nodeDisplayShape(m.id),displayStyle:FundsGraphPresentation.sanitizeNode(custom),
        groups:nodeDisplayGroups(m.id),pinned:state.presentation.pinnedAccounts?.includes(m.id)===true,
        displayGroups:nodeDisplayGroups(m.id).map(({name,color})=>({name,color})),
        ...(annotationFor(m.id)?{annotation:newGraphPresentation({annotations:[annotationFor(m.id)]}).annotations[0]}:{}),
        label: m.fundsLabel ?? m.label ?? nodeLabel(source), size: m.size || 32, style: (m.style && { ...m.style }) || {},
        labelStyle: effectiveGraphLabelStyle('node',m.id,'dark'),
        labelOffset:{x:offset?offset.x-offset.baseX:0,y:offset?offset.y-offset.baseY:0},
        ...(nodePhotoUrl(source)&&custom?{photoBorder:{stroke:custom.stroke||nodeRing(source),lineWidth:custom.lineWidth||1.5}}:{}),
        labelVisible: true,
        data: metadata(source, ['out_cnt', 'in_cnt', 'out_amt', 'in_amt', 'out_totals', 'in_totals', 'out_funds', 'in_funds', 'out_observation_count', 'in_observation_count', 'is_main', 'is_same_name', 'source_ledger', 'in_certainty', 'out_certainty', 'questions_elsewhere']),
      } };
    });
    const edgeSources = scope === 'all' ? state.lastGraph.edges : liveEdges.map(item => item.getModel().data || item.getModel());
    const snapshotWidths = scope === 'all' && state.presentation.amountWidth.enabled
      ? FundsGraphRelations.encodeWidths(state.lastGraph.edges, state.presentation.amountWidth.currency) : view.amountWidths;
    // Filtered exports still need every hidden endpoint. Reuse the
    // actual exported positions, including the fallback for unseen nodes.
    let positions;
    const edges = edgeSources.map(source => {
      const item = edgeItems.get(edgeKey(source));
      if (!item && !positions) positions = new Map(nodeSources.map(node=>[node.id,node]));
      const m = item?.getModel() || { ...source, label: edgeLabel(source), data: source,
        ...graphEdgeRoute(source,positions) };
      const children = item?.getContainer?.()?.get('children') || [];
      const text = children.find(child => child.get('name') === 'text-shape');
      const background = children.find(child => child.get('name') === 'text-bg-shape');
      const key=edgeKey(m),savedLabel = state.edgeSnapshotLabels[key] || {};
      const ratio=state.edgeLabelPos[key], hasRatio=Number.isFinite(ratio)&&ratio>=0&&ratio<=1;
      const manual=hasRatio || savedLabel.manual!==false&&savedLabel.lx!=null;
      const geometry=view.edgeLabelGeometry.get(key);
      const point=geometry?.anchor || (text && !manual ? {x:text.attr('x'),y:text.attr('y')} : null);
      const offset=text?._fundsLabelOffset;
      const label=scope==='all'?edgeLabel(source):m.fundsLabel ?? m.label ?? edgeLabel(m.data || source);
      return {
        source: m.source, target: m.target, type: m.type || state.edgeType,
        curvePolicy:m.curvePolicy||null,lane:m.type==='line'&&m.lane?1:0,labelPlacement:m.labelPlacement||'inline',
        routeManual:Object.prototype.hasOwnProperty.call(state.edgeTypes,edgeKey(m))||!!state.edgeBendPos[edgeKey(m)]?.length,
        routeAutoEligible:scope==='all'||(!view.visibleIds&&!graphViewIsFiltered())||graphHasSimpleGeometry(),
        style: graphRelationStyle(source, false, 'dark', snapshotWidths), labelStyle: effectiveGraphLabelStyle('edge',edgeKey(source),'dark'),
        labelRatio:hasRatio?ratio:null,labelManual:manual,
        labelOffset:{x:offset?offset.x-offset.baseX:0,y:offset?offset.y-offset.baseY:0},
        controlPoints: (m.controlPoints || []).map(point => ({ x: +(+point.x).toFixed(2), y: +(+point.y).toFixed(2) })),
        label, labelVisible: !!label,
        lx: !item&&hasRatio?null:Number.isFinite(point?.x)?+point.x.toFixed(2):savedLabel.lx??null,
        ly: !item&&hasRatio?null:Number.isFinite(point?.y)?+point.y.toFixed(2):savedLabel.ly??null,
        bw: background != null ? background.attr('width') : savedLabel.bw ?? null,
        bh: background != null ? background.attr('height') : savedLabel.bh ?? null,
        data: {...metadata(scope==='all'?source:m.data || {}, ['cnt', 'ids', 'amount_totals', 'total', 'currencies', 'funds', 'event_summary', 'pending_observation_count', 'pending_pair_observation_count', 'funds_pending', 'time_basis_pending', 'kind', 'source_ledger', 'source_ledger_label']),
          // An exported page has no side panel to say where these records are counted.
          ...(scope==='visible'&&source.counted_elsewhere>0?{counted_on_text:countedElsewhereText(source)}:{})},
      };
    });
    for (const entry of prepared) {
      if (!current()) return null;
      if (!entry.photoUrl) continue;
      try {
        const response = await fetch(entry.photoUrl);
        if (!current()) return null;
        const blob = await response.blob();
        if (!current()) return null;
        entry.node.img = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result); reader.onerror = reject; reader.readAsDataURL(blob);
        });
        if (!current()) return null;
      } catch (_) { if (!current()) return null; /* Photo failure keeps a circle. */ }
    }
    const relationFilter = state.presentation.relationFilter;
    return current() ? { case_id: context.caseId, case_name: caseName, w: width, h: height, nodes: prepared.map(entry => entry.node), edges,
      presentation: newGraphPresentation(state.presentation),
      display: { layout:state.layout,layoutDirection:state.layoutDirection,edgeType:state.edgeType,edgeLabels:[...state.edgeLabels],showIds:state.showIds,showPhotos:state.showPhotos,
        labelMode:view.labelMode,labelRenderPolicy:'clean-midpoint-v1',edgeKeys:EDGE_KEY_FORMAT },
      view: {scope, ...projectionMetadata, ...(state.lastGraph.resolution ? { statistics_policy: state.lastGraph.statistics_policy, resolution_revision: state.lastGraph.resolution.revision } : {}), mode: graphViewIsFiltered() ? 'filtered' : state.graphView.visibleIds ? 'neighborhood' : 'overview',
        ...(scope==='visible'&&window.FundsInvestigation?.exportWindow?.()?{time_window:window.FundsInvestigation.exportWindow()}:{}),
        ...(snapshotWidths?{amount_width:graphAmountWidthMetadata(snapshotWidths)}:{}),
        ...(relationFilter.active ? {relation_filter:{currency:relationFilter.currency,min:relationFilter.min||null,max:relationFilter.max||null}} : {}),
        total_nodes: state.lastGraph.nodes.length, total_edges: state.lastGraph.edges.length,
        visible_nodes: liveNodes.length, visible_edges: liveEdges.length, label_mode: 'all'} } : null;
  }

  window.__collectSnapshot = collectGraphSnapshot;   // 供调试/自动化取快照

  async function exportResponse(response, current, context) {
    if (!current()) return null;
    if (!response.ok) {
      let detail = '';
      try { detail = await response.text(); try { detail = JSON.parse(detail).detail || detail; } catch (_) { /* plain text */ } } catch (_) { /* HTTP status remains useful */ }
      if (!current()) return null;
      const error = Object.assign(new Error(String(detail || `文件生成失败（HTTP ${response.status}）`).slice(0, 300)),
        { status: response.status, canvasError: response.headers?.get?.('X-FundsTrace-Canvas-Error') });
      await reconcileCanvasError(error, context);
      throw error;
    }
    const blob = await response.blob();
    return current() ? blob : null;
  }
  async function executeExportFormat(format, task) {
    const context = task.context;
    if (window.FundsCanvasEditor?.membership?.awaitingGraph) throw new Error('画布成员正在更新，请稍后再导出');
    if (window.FundsAccountActions?.blocked(context)) throw new Error('账户操作尚未确认，请先核对后再导出');
    if (window.FundsMainAccountsActions?.blocked(context)) throw new Error('主账号标记正在更新，请完成或核对后再导出');
    state.graphView.openingFit?.cancel();
    if (format === 'xlsx') {
      task.setPhase('generating');
      const expected = state.lastGraph.analysis_revision, membership = state.lastGraph.membership_digest;
      const members = [...state.tracked], active = task.isCurrent;
      // The job owns its receipt through download and the final success UI.
      // Closing the dialog alone does not retire it.
      task.isCurrent = () => {
        if (!active()) return false;
        // Excel covers the full tracking set. A display-only projection
        // may still be pending after the table verified this exact graph.
        const opening = state.firstScreen;
        if (!state.screenRefreshRequired && !state.screenFailed && !window.FundsUnifiedImport?.pendingWithdrawal?.(context)
            && (!opening || (!opening.dirty && isCurrentCase(opening.context) && window.FundsTableDrafts?.openingCurrent?.()))
            && expected === state.lastGraph.analysis_revision && membership === state.lastGraph.membership_digest
            && members.length === state.tracked.size && members.every(id => state.tracked.has(id))) return true;
        exportWorkspace.revoke();
        return false;
      };
      if (!task.isCurrent()) return;
      const response = await fetch(`/api/export/tracked.xlsx?case_id=${context.caseId}&canvas_id=${context.canvasId || 0}${expected?`&expected_revision=${encodeURIComponent(expected)}`:''}${membership?`&membership_digest=${encodeURIComponent(membership)}`:''}`);
      const blob = await exportResponse(response, task.isCurrent, context);
      if (blob && task.isCurrent()) downloadBlob(blob, `${exportFileName('资金追踪流水', context)}.xlsx`);
      return;
    }
    const graph = state.graph, view = state.graphView, revision = view.revision, layoutRevision = layoutSequence;
    const current = () => task.isCurrent() && graph === state.graph && view === state.graphView
      && revision === view.revision && layoutRevision === layoutSequence;
    const assertGraph = () => { if (task.isCurrent() && !current()) throw new Error('图谱已变化，请重新导出'); return current(); };
    const suffix = view.visibleIds ? `_邻域${graph.getNodes().length}-${state.lastGraph.nodes.length}` : '';
    const filename = exportFileName('资金图谱', context, suffix);
    if (format === 'html') {
      task.setPhase('generating');
      const snapshot = await window.__collectSnapshot();
      if (!assertGraph()) return;
      if (!snapshot?.nodes?.length) throw new Error('当前范围暂无图谱');
      const response = await fetch('/api/export/graph.html', { method: 'POST', ...jsonOpts({ ...snapshot, canvas_id: context.canvasId || 0,
        ...(state.lastGraph.membership_digest ? { membership_digest: state.lastGraph.membership_digest } : {}) }) });
      const blob = await exportResponse(response, current, context);
      if (!assertGraph()) return;
      if (blob) downloadBlob(blob, `${snapshot.case_name || '资金图谱'}_图谱.html`);
      return;
    }
    const description = graphImageExportLines().join('\n'), flowIds = graphImageExportFlowIds();
    const url = await exportHiResPng(format === 'pdf' ? 3 : 2, current);
    if (!assertGraph()) return;
    if (!url?.startsWith('data:image/png')) throw new Error('未获得图像数据，请重试');
    task.setPhase('generating');
    const response = await fetch(`/api/export/graph.${format}`, { method: 'POST', ...jsonOpts({ image: url, description, case_id:context.caseId, canvas_id:context.canvasId || 0, flow_ids:flowIds,
      expected_revision:state.lastGraph.analysis_revision, ...(state.lastGraph.membership_digest ? { membership_digest: state.lastGraph.membership_digest } : {}) }) });
    const blob = await exportResponse(response, current, context);
    if (!assertGraph()) return;
    if (blob) downloadBlob(blob, `${filename}.${format}`);
  }
  exportWorkspace = installExportWorkspace({
    getContext: caseContext, isCurrent: isCurrentCase,
    getLabels: () => ({ caseName: state.cases.find(item => item.id === state.caseId)?.name || String(state.caseId || '未选择'),
      canvasName: state.canvasName || '默认画布' }),
    getScope: () => ({ graphAccounts: state.graph?.getNodes?.().length || 0,
      graphRelations: state.graph?.getEdges?.().length || 0, trackedFlows: state.tracked.size, transactionCount: state.lastGraph?.transaction_count, funds: state.lastGraph?.funds,
      sourceLedgerCount: state.lastGraph?.source_ledger?.count || 0,
      description: graphImageExportLines().join('\n'),
      pendingLayout: !!layoutJob,
      graphReady: !!state.graph && state.graphInited && !state.graphLoading && !cancelAnnotationDrag
        && !window.FundsCanvasEditor?.history?.status?.().busy }),
    setLegacyFormat: format => { $('#exportFmt').value = format; }, execute: executeExportFormat,
  });
  $('#btnExportPng').onclick = () => exportWorkspace?.submit($('#exportFmt').value);
  $('#btnExportXlsx').onclick = () => exportWorkspace?.submit('xlsx');

  // Both demo entrances share the case-bound confirmation and mutation lock.
  $('#btnSample2').onclick = event => dataToolsWorkspace.open('demo', event.currentTarget);

  // 抽屉
  $('#btnCloseDrawer').onclick = () => {
    closeDrawer(false, { keepSelection: true });
    $('#graphContainer').focus({ preventScroll: true });
  };
  bindEdgeWorkspaceUI();
  bindNodeWorkspaceUI();

  // 上下文弹窗：共享表格、焦点层和工作态。
  bindContextUI();

}
