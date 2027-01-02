/* Whole-case analysis: explicit runs, immutable result parameters and case-bound reads. */
const preferenceStorage = window.FundsDesktopPreferences || localStorage;
const $ = selector => document.querySelector(selector);
const $$ = selector => [...document.querySelectorAll(selector)];
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const money = (value, currency) => esc(FundsMoney.currency(value, currency));
const count = value => FundsMoney.count(value);
// One count and one amount per currency, as currently decided: the same as the case page, canvas and Excel.
// What is certain comes first; what an open question may take away stands beside it with its number and amount.
const amountSummary = totals => (totals || []).map(total => total.amount == null ? `${total.currency || '未标注币种'} 金额待定` : money(total.amount, total.currency));
const sourceSummary = stats => {
  const { state = 'settled', confirmed, open } = stats?.certainty || {}, sure = confirmed && (open?.cnt || open?.amount_totals?.length);
  return [stats?.flows == null ? stats?.funds ? `来源观察 ${count(stats.funds.observation_count)} 条` : '笔数待定' : `${sure ? '已确认 ' : ''}${count(sure ? confirmed.cnt : stats.flows)} 笔`,
    ...amountSummary(sure ? confirmed.amount_totals : stats?.amount_totals),
    ...(sure ? [open.cnt ? `待认定 ${count(open.cnt)} 笔` : '金额待认定', ...amountSummary(open.amount_totals)] : []),
    ...(state === 'settled' ? [] : ['待重新核对'])].join(' · ');
};
// A run keeps the state it was calculated in, in the words of the path search and the report.
const unsettledNote = result => certaintyState(result?.source_snapshot) === 'settled' ? '' : '各份流水的比对没有完成，笔数和金额尚未确认。';
const percent = value => new Intl.NumberFormat('zh-CN', { style: 'percent', maximumSignificantDigits: 15, useGrouping: false }).format(value);
const settledMoney = (amount, currency) => amount == null ? esc(`${currency || '未标注币种'} 金额待定`) : money(amount, currency);
// Possible same payments a finding still counts apart; nothing when none is open.
const undecidedNote = item => {
  const parts = [[item.undecided_groups, '组'], [item.undecided_payments, '笔']].filter(([number]) => number).map(([number, unit]) => `${count(number)} ${unit}`);
  return parts.length ? `<span class="hint">待认定 ${parts.join('、')}</span>` : '';
};
const dimensionValue = row => {
  const dimension = row.dim || row.dimension;
  if (['total', 'avg_amount'].includes(dimension)) return settledMoney(row.value, row.currency) + undecidedNote(row);
  return esc(String(row.value)) + (['cnt', 'night', 'round'].includes(dimension) ? ' 笔' : dimension === 'counter_size' ? ' 个' : '') + undecidedNote(row);
};
const dimensionLabel = row => ({ cnt: '交易笔数异常多', night: '深夜交易笔数异常多', round: '整额交易笔数异常多',
  counter_size: '交易对手数异常多', total: '交易总额异常大', avg_amount: '单笔均额异常' }[row.dim || row.dimension] || row.explain || '统计维度');
const analysisMethods = {
  cycles: { label: '环路检测', list: 'cycles' }, fast_flows: { label: '快进快出', list: 'pairs' },
  outliers: { label: '离群画像', list: 'outliers' }, paths: { label: '路径追踪', list: 'paths' },
};
const resultOrder = Object.keys(analysisMethods);
let caseId = null, lastResults = null, lastRun = null;
let caseGeneration = 0, analysisRequest = 0, caseLoadRequest = 0, statsRequest = 0, resultRevision = 0;
let shownEmpty = false; // The case had no rows when its figures were last read.
let analysisPhase = 'loading', casesLoading = false, reportPending = false, confirmation = null;
const narrowAnalysis = window.matchMedia?.('(max-width: 820px)');
let configOpen = null, invalidField = null;
let analysisCases = [], currentStats = null, draftBaseline = '', activeResult = null, renderedResults = null, renderedAlgorithms = [];
const resultScrolls = new Map();
let tableSerial = 0;
const analysisEntityPickers = [];
let analysisFeedbackSerial = 0, analysisFeedbackEpoch = 0;
const analysisFeedbackTasks = new Map();

function embeddedAnalysis() { return window.parent && window.parent !== window && new URLSearchParams(window.location.search).get('embedded') === '1'; }
function bindAnalysisFeedback() {
  if (!embeddedAnalysis()) window.FundsFeedback?.bind(analysisContext());
}
function publishAnalysisFeedback(ticket, status, detail) {
  if (!ticket || ticket.epoch !== analysisFeedbackEpoch || !isCurrentAnalysis(ticket.context)) return;
  const event = { id: ticket.id, kind: 'task', operation: ticket.operation, status, title: ticket.title, detail };
  if (embeddedAnalysis()) {
    if (!window.FundsAnalysisFeedback?.isCurrent(ticket.host)) return;
    window.FundsAnalysisFeedback.publish(event, ticket.host);
  } else window.FundsFeedback?.task({ ...event, scope: ticket.context, announce: false });
  if (status === 'running') analysisFeedbackTasks.set(ticket.id, ticket);
  else analysisFeedbackTasks.delete(ticket.id);
}
function startAnalysisFeedback(operation, title, detail) {
  const ticket = { id: `analysis:${operation}:${++analysisFeedbackSerial}`, operation, title,
    context: analysisContext(), epoch: analysisFeedbackEpoch, host: window.FundsAnalysisFeedback?.capture() };
  publishAnalysisFeedback(ticket, 'running', detail);
  return ticket;
}
function revokeAnalysisFeedback(detail) {
  for (const ticket of analysisFeedbackTasks.values()) publishAnalysisFeedback(ticket, 'unknown', detail);
  analysisFeedbackTasks.clear(); analysisFeedbackEpoch += 1;
}
window.addEventListener('funds:feedback-ready', bindAnalysisFeedback);
window.addEventListener('DOMContentLoaded', bindAnalysisFeedback);
window.addEventListener('funds:possible-pairs-answered', event => { if (!embeddedAnalysis() && event.detail?.caseId === caseId) void showStats(); });

function analysisSubjectToken(input) {
  const value = input.value, separator = /[,，;；\s]/u;
  let start = input.selectionStart ?? value.length, end = input.selectionEnd ?? start;
  if (separator.test(value.slice(start, end))) return { query: '', start, end };
  while (start > 0 && !separator.test(value[start - 1])) start -= 1;
  while (end < value.length && !separator.test(value[end])) end += 1;
  return { query: value.slice(start, end), start, end };
}
function installAnalysisEntitySearch() {
  if (!window.FundsEntitySearch) return;
  for (const id of ['pSrc', 'pDst', 'subjects']) {
    const input = $('#' + id);
    const picker = window.FundsEntitySearch.mount(input, {
      caseId: () => caseId, source: 'flows', kind: 'account',
      scope: () => caseId && !input.disabled ? JSON.stringify([caseId, caseGeneration]) : null,
      ...(id === 'subjects' ? { token: analysisSubjectToken, ghost: false, action: false } : {}),
    });
    if (picker) analysisEntityPickers.push({ input, picker });
  }
}

function analysisContext() { return { caseId, generation: caseGeneration }; }
function isCurrentAnalysis(context) { return !!context && context.caseId === caseId && context.generation === caseGeneration; }
function draftFingerprint() {
  return JSON.stringify({ algorithms: $$('.alg').filter(input => input.checked).map(input => input.value),
    fields: ['subjects', 'cycDays', 'ffWin', 'ffTol', 'pSrc', 'pDst', 'pHops', 'pOrder'].map(id => $('#' + id).value) });
}
function hasAnalysisDraft() { return !!draftBaseline && draftFingerprint() !== draftBaseline; }
function analysisBusy() { return analysisPhase === 'running' || reportPending; }
function analysisError(message = '') {
  if (invalidField) invalidField.removeAttribute('aria-invalid');
  invalidField = null;
  $('#analysisError').textContent = message;
  $('#analysisError').hidden = !message;
}
function showAnalysisConfig(preference) {
  configOpen = preference;
  const visible = preference ?? !(narrowAnalysis?.matches && analysisPhase === 'done');
  const panel = $('#panel'), button = $('#btnAnalysisConfig');
  if (!visible && panel.contains(document.activeElement)) button.focus();
  button.setAttribute('aria-expanded', String(visible));
  $('#configToggleLabel').textContent = visible ? '收起配置' : '展开配置';
  panel.hidden = !visible;
  panel.inert = !visible;
}
$('#btnAnalysisConfig').onclick = () => showAnalysisConfig($('#panel').hidden);
narrowAnalysis?.addEventListener('change', () => {
  if (configOpen === null && !$('#panel').contains(document.activeElement)) showAnalysisConfig(null);
});

// The header shows the current source. The finished run says so only when the
// case has changed since: its own snapshot is counted on another basis, so no
// second count or amount is printed beside the header's.
function syncResultScope() {
  if (!lastRun?.revision || !currentStats?.analysis_revision) return;
  $('#resultScope').textContent = lastRun.revision === currentStats.analysis_revision ? '' : '案件数据已更新 · 原结果为历史快照，请重新运行';
}
function disposeResultTables(root = null) {
  for (const [element, control] of resultScrolls) if (!root || root.contains(element)) { control?.destroy(); resultScrolls.delete(element); }
}
function clearResults(message, detail = '') {
  resultRevision += 1; disposeResultTables();
  $('#results').removeAttribute('aria-labelledby');
  $('#analysisScopeNote').textContent = '';
  $('#resultScope').textContent = '';
  $('#results').innerHTML = `<div class="analysis-empty"><span>${esc(message)}</span>${detail ? `<p>${esc(detail)}</p>` : ''}</div>`;
}
function syncAlgorithmFields() {
  const selected = new Set($$('.alg').filter(input => input.checked).map(input => input.value));
  for (const [id, enabled] of [['cycleParams', selected.has('cycles')], ['ffParams', selected.has('fast_flows')], ['pathParams', selected.has('paths')],
    ['subjectParams', ['cycles', 'fast_flows', 'outliers'].some(name => selected.has(name))]]) {
    $('#' + id).hidden = !enabled; $('#' + id).style.display = enabled ? '' : 'none';
  }
  $('#pSrc').required = $('#pDst').required = selected.has('paths');
  $('#pSrc').setAttribute('aria-required', String(selected.has('paths'))); $('#pDst').setAttribute('aria-required', String(selected.has('paths')));
  syncAnalysisControls();
}
function syncAnalysisControls() {
  const busy = analysisBusy(), blocked = busy || !caseId || casesLoading || !!confirmation;
  for (const input of $$('#analysisParams input, #analysisParams textarea, #analysisParams select')) input.disabled = blocked;
  for (const [id, algorithms] of [['cycDays', ['cycles']], ['ffWin', ['fast_flows']], ['ffTol', ['fast_flows']], ['subjects', ['cycles', 'fast_flows', 'outliers']],
    ['pSrc', ['paths']], ['pDst', ['paths']], ['pHops', ['paths']], ['pOrder', ['paths']]]) {
    $('#' + id).disabled = blocked || !$$('.alg').some(input => input.checked && algorithms.includes(input.value));
  }
  for (const { input, picker } of analysisEntityPickers) if (input.disabled) picker.invalidate();
  $('#caseSel').disabled = casesLoading || !analysisCases.length;
  $('#btnRun').disabled = blocked;
  $('#btnRun').setAttribute('aria-busy', String(analysisPhase === 'running'));
  $('#analysisRunLabel').textContent = analysisPhase === 'running' ? '分析中…' : lastRun ? '重新分析' : '开始分析';
  $('#btnReport').disabled = busy || !!confirmation || !lastResults || !lastRun || !isCurrentAnalysis(lastRun) || analysisPhase !== 'done';
  $('#btnReport').setAttribute('aria-busy', String(reportPending));
  $('#results').setAttribute('aria-busy', String(analysisPhase === 'running'));
  const draft = hasAnalysisDraft();
  $('#draftStatus').textContent = draft ? '参数已修改' : '';
  $('#reportHint').textContent = lastRun && draft ? '修改尚未运行，报告按上次参数重新计算' : '';
  syncResultScope();
  $('#resultTabs').hidden = !renderedResults && analysisPhase !== 'running';
  for (const tab of $$('.analysis-result-tab')) tab.disabled = blocked || !renderedAlgorithms.includes(tab.dataset.algorithm) || analysisPhase !== 'done';
}
function setAnalysisPhase(phase) {
  // Embedded data revisions also reset the phase without switching the case.
  for (const { picker } of analysisEntityPickers) picker.invalidate();
  analysisPhase = phase;
  const labels = { loading: '读取中', ready: '', running: '分析中', done: '已完成', error: '未完成', empty: '无案件' };
  $('#runStatus').dataset.state = phase;
  $('#runStatus').innerHTML = `${['running', 'done'].includes(phase) ? `<img class="ui-icon" src="/static/ui-icons/${phase === 'done' ? 'check' : 'refresh'}.svg" alt="">` : ''}<span>${labels[phase] || ''}</span>`;
  syncAnalysisControls();
}
function dismissAnalysisConfirmation() { confirmation?.finish(false); }
function confirmAnalysisAction({ title, message, accept = '确定', cancel = '取消' }) {
  if (confirmation) return Promise.resolve(false);
  const context = analysisContext(), dialog = $('#analysisConfirm'), trigger = document.activeElement;
  $('#confirmTitle').textContent = title; $('#confirmMessage').textContent = message;
  $('#confirmAccept').textContent = accept; $('#confirmCancel').textContent = cancel; dialog.returnValue = '';
  return new Promise(resolve => {
    const pending = confirmation = { context, finish(accepted) {
      if (confirmation !== pending) return;
      confirmation = null; dialog.onclose = null;
      if (dialog.open) dialog.close(accepted ? 'confirm' : 'cancel');
      syncAnalysisControls();
      if (isCurrentAnalysis(context) && trigger?.isConnected && !trigger.disabled) trigger.focus();
      resolve(accepted && isCurrentAnalysis(context));
    } };
    dialog.onclose = () => pending.finish(dialog.returnValue === 'confirm');
    $('#confirmAccept').onclick = () => pending.finish(true);
    $('#confirmCancel').onclick = $('#confirmClose').onclick = () => pending.finish(false);
    dialog.showModal(); syncAnalysisControls();
  });
}
function selectAnalysisCase(id) {
  revokeAnalysisFeedback('案件已切换，原任务的结果未确认；服务端请求可能仍在执行。');
  dismissAnalysisConfirmation();
  caseId = id == null ? null : String(id); caseGeneration += 1; analysisRequest += 1; statsRequest += 1;
  bindAnalysisFeedback();
  for (const { picker } of analysisEntityPickers) picker.invalidate();
  lastResults = lastRun = renderedResults = null; renderedAlgorithms = []; activeResult = null; currentStats = null; reportPending = false;
  $('#caseSel').value = caseId == null ? '' : String(caseId);
  for (const id of ['subjects', 'pSrc', 'pDst']) $('#' + id).value = '';
  $('#pOrder').value = 'amount';
  for (const input of $$('#analysisParams [aria-invalid]')) input.removeAttribute('aria-invalid');
  $('#caseStats').textContent = caseId ? '正在读取统计…' : '暂无案件'; $('#statsRetry').hidden = true;
  $('#reportStatus').textContent = ''; analysisError(); $('#analysisScopeNote').textContent = '';
  $('#pbar').hidden = true; $('#pbar').style.display = 'none';
  clearResults(caseId ? '尚未运行分析' : '暂无案件', caseId ? '' : '返回图谱新建案件');
  draftBaseline = draftFingerprint(); setAnalysisPhase(caseId ? 'ready' : 'empty'); renderResultTabs(); syncAlgorithmFields();
  showAnalysisConfig(null);
  if (caseId) {
    // Only the host may change the saved case while an embedded view is loading.
    if (!embeddedAnalysis()) preferenceStorage.setItem('fund_case', String(caseId));
    const url = new URL(window.location.href); url.searchParams.set('case_id', String(caseId)); window.history.replaceState(null, '', url);
  }
  $('#backToGraph').href = caseId ? `/?case_id=${encodeURIComponent(caseId)}` : '/';
}

/* Reuse the product watermark and supplied brand assets. */
(function wm() {
  const canvas = document.createElement('canvas'); canvas.width = 340; canvas.height = 220;
  const context = canvas.getContext('2d'); context.translate(170, 110); context.rotate(-28 * Math.PI / 180);
  context.font = '15px "Microsoft YaHei"'; context.textAlign = 'center'; context.fillStyle = 'rgba(255,255,255,0.055)'; context.fillText('FundsTrace', 0, 0);
  context.font = '10px "Microsoft YaHei"'; context.fillText(new Date().toLocaleDateString('zh-CN'), 0, 18);
  $('#watermark').style.backgroundImage = `url(${canvas.toDataURL()})`;
})();
async function responseError(response) {
  let message = await response.text();
  try { message = JSON.parse(message).detail || message; } catch (_) { /* plain text */ }
  return String(message).slice(0, 300);
}
async function getJson(path) { const response = await fetch(path); if (!response.ok) throw new Error(await responseError(response)); return response.json(); }
async function api(path, body) {
  const response = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (!response.ok) throw new Error(await responseError(response));
  return response.json();
}
async function loadCases() {
  const request = ++caseLoadRequest; casesLoading = true; $('#caseRetry').hidden = true; syncAnalysisControls();
  try {
    const cases = await getJson('/api/cases');
    if (request !== caseLoadRequest) return;
    if (!Array.isArray(cases)) throw new Error('案件列表格式不正确');
    analysisCases = cases; casesLoading = false;
    $('#caseSel').innerHTML = cases.length ? cases.map(item => `<option value="${esc(item.id)}">${esc(item.name)}</option>`).join('') : '<option value="">暂无案件</option>';
    const saved = new URLSearchParams(window.location.search).get('case_id') || preferenceStorage.getItem('fund_case');
    const pick = cases.find(item => String(item.id) === String(saved)) || cases[0];
    if (String(caseId) !== String(pick?.id ?? null)) selectAnalysisCase(pick?.id ?? null);
    else $('#caseSel').value = String(caseId);
    syncAnalysisControls();
    if (pick) await showStats();
  } catch (error) {
    if (request !== caseLoadRequest) return;
    casesLoading = false; analysisCases = []; selectAnalysisCase(null); setAnalysisPhase('error');
    $('#caseStats').textContent = '案件读取未完成'; $('#caseRetry').hidden = false;
    analysisError('案件读取未完成：' + error.message); clearResults('案件读取未完成', '可重试读取案件');
  }
}
const showHeader = (stats, missing = '') => { $('#caseStats').textContent = `流水 ${sourceSummary(stats)}${missing} · ${count(stats.accounts)} 个账户`; };
// What is confirmed and what is open takes longer to read than the count, which stands until then. The answer is shown
// whole: count, sums and split are of one reading. Where it fails the count does not stand as if it were confirmed.
// The header says that it is being read once that takes a moment. The canvas keeps this page loaded: while the page is not
// shown the reading waits, and a newer count takes its place.
let pageShown = null, splitAwaited = null;
function setPageShown(shown) {
  pageShown = shown;
  if (!shown || !splitAwaited) return;
  const read = splitAwaited; splitAwaited = null; void read();
}
async function showSplit(context, request, counted) {
  const current = () => isCurrentAnalysis(context) && request === statsRequest;
  if (!current()) return;
  let reading = true;
  setTimeout(() => { if (reading && current()) showHeader(counted, ' · 待认定部分读取中'); }, 300);
  try {
    const stats = await getJson(`/api/v1/cases/${encodeURIComponent(context.caseId)}/stats`);
    if (!current()) return;
    if (!stats?.certainty) throw new Error('统计格式不正确');
    currentStats = stats; showHeader(stats); syncResultScope();
    watchLedgers(context, request);
  } catch (_) {
    if (!current()) return;
    showHeader(counted, ' · 待认定部分读取未完成'); $('#statsRetry').hidden = false;
  } finally { reading = false; }
}
const certaintyState = stats => stats?.certainty?.state ?? 'settled';
// While copied books are compared, or after that broke off, the header is read again once they stand otherwise. The canvas
// watches its own graph alone, which an import on another page withdraws.
function watchLedgers(context, request) {
  if (certaintyState(currentStats) === 'settled') return;
  setTimeout(async () => {
    const current = () => isCurrentAnalysis(context) && request === statsRequest;
    if (!current()) return;
    let status;
    try { status = await getJson(`/api/graph/ledgers-unread?case_id=${encodeURIComponent(context.caseId)}`); } catch (_) { /* The next turn asks again. */ }
    if (!current()) return;
    const state = status?.ledgers_unread ? status.ledgers_unread === 'pending' ? 'pending' : 'failed' : 'settled';
    if (status && (state !== certaintyState(currentStats) || status.analysis_revision !== currentStats.analysis_revision)) void showStats();
    else watchLedgers(context, request);
  }, 10000);
}
async function showStats() {
  if (!caseId) return;
  const context = analysisContext(), request = ++statsRequest;
  $('#statsRetry').hidden = true;
  try {
    const stats = await getJson(`/api/stats?case_id=${context.caseId}`);
    if (!isCurrentAnalysis(context) || request !== statsRequest) return;
    currentStats = stats;
    showHeader(stats);
    const empty = String(stats.flows) === '0';
    if (!lastRun && analysisPhase !== 'running' && (empty || shownEmpty)) clearResults(empty ? '当前案件暂无已导入流水' : '尚未运行分析');
    shownEmpty = empty;
    syncResultScope();
    splitAwaited = !stats.certainty && !empty ? () => showSplit(context, request, stats) : null;
    setPageShown(pageShown ?? !embeddedAnalysis());
    watchLedgers(context, request);
    void window.FundsPossiblePairs?.refresh(context, isCurrentAnalysis);
  } catch (error) {
    if (!isCurrentAnalysis(context) || request !== statsRequest) return;
    currentStats = null; $('#caseStats').textContent = '统计读取未完成'; $('#statsRetry').hidden = false; syncResultScope();
  }
}
function parameterError(message, id) { const error = new Error(message); error.field = id; throw error; }
function integerParameter(id, fallback, minimum, maximum, label) {
  const text = $('#' + id).value.trim(), value = text === '' ? fallback : Number(text);
  // Check the entered digits before Number can round a fractional draft up
  // to an apparently valid integer. Empty controls retain their shown default.
  if ($('#' + id).validity?.badInput || text && !/^\d+(?:\.0+)?$/.test(text)
    || value < minimum || value > maximum) parameterError(`${label}须为 ${minimum} 至 ${maximum} 的整数`, id);
  return value;
}
function collectParams() {
  const algs = $$('.alg').filter(input => input.checked).map(input => input.value).filter(name => analysisMethods[name]);
  if (!algs.length) parameterError('请至少选择一类分析算法', null);
  const params = { algorithms: algs };
  if (algs.some(name => name !== 'paths')) params.subjects = $('#subjects').value.split(/[,，;；\n\r\s]+/).map(value => value.trim()).filter(Boolean);
  if (algs.includes('cycles')) params.cycle_window_days = integerParameter('cycDays', 7, 1, 365, '环流时限（天）');
  if (algs.includes('fast_flows')) {
    params.ff_window_minutes = integerParameter('ffWin', 30, 5, 1440, '快进快出窗口（分钟）');
    const text = $('#ffTol').value.trim(), percent = text === '' ? 25 : Number(text);
    if ($('#ffTol').validity?.badInput || !Number.isFinite(percent) || percent < 0 || percent > 100) parameterError('配对金额容差须在 0% 至 100% 之间', 'ffTol');
    params.ff_tolerance = percent / 100;
  }
  if (algs.includes('paths')) {
    const src = $('#pSrc').value.trim(), dst = $('#pDst').value.trim();
    if (!src || !dst) parameterError('路径追踪需要填写起点与终点的账号或户名', !src ? 'pSrc' : 'pDst');
    params.path_src = src; params.path_dst = dst; params.path_max_hops = integerParameter('pHops', 4, 1, 12, '路径跳数');
    params.path_order = $('#pOrder').value === 'time' ? 'time' : 'amount';
  }
  return { algs, params };
}
function setBar() { $('#pbar').hidden = false; $('#pbar').style.display = ''; }
function validateAnalysisResult(result, algorithms, context) {
  if (!result || typeof result !== 'object' || result.case_id != null && String(result.case_id) !== String(context.caseId)) throw new Error('分析结果与当前案件不匹配');
  for (const name of algorithms) if (!result[name] || !Array.isArray(result[name][analysisMethods[name].list])) throw new Error(`${analysisMethods[name].label}结果未完整返回，请重试`);
}
async function run() {
  if (!caseId || casesLoading || analysisBusy() || confirmation) return;
  let collected;
  try { collected = collectParams(); } catch (error) {
    analysisError(error.message);
    showAnalysisConfig(true);
    invalidField = error.field ? $('#' + error.field) : $$('.alg')[0];
    invalidField.setAttribute('aria-invalid', 'true');
    invalidField.focus();
    return;
  }
  const { algs, params } = collected, context = analysisContext(), request = ++analysisRequest;
  const current = () => isCurrentAnalysis(context) && request === analysisRequest;
  const frozenParams = Object.freeze({ ...params, algorithms: Object.freeze([...algs]), ...(params.subjects ? { subjects: Object.freeze([...params.subjects]) } : {}) });
  lastResults = lastRun = renderedResults = null; renderedAlgorithms = []; draftBaseline = draftFingerprint();
  analysisError(); $('#reportStatus').textContent = ''; $('#analysisScopeNote').textContent = '';
  for (const input of $$('#analysisParams [aria-invalid]')) input.removeAttribute('aria-invalid');
  clearResults('正在分析'); setAnalysisPhase('running'); renderResultTabs(); setBar();
  const feedback = startAnalysisFeedback('analysis', '全案分析', '正在按本次参数计算，完成时间暂无法确定。');
  try {
    const result = await api('/api/analysis/run', { case_id: context.caseId, params: frozenParams });
    if (!current()) return;
    validateAnalysisResult(result, algs, context);
    lastResults = result; lastRun = { ...context, revision: result.analysis_revision, params: frozenParams };
    render(result, algs); setAnalysisPhase('done');
    if (narrowAnalysis?.matches && !$('#panel').hidden) showAnalysisConfig(null);
    publishAnalysisFeedback(feedback, 'success', '分析已完成，可在全案分析页面查看本次结果。');
    $('#resultScope').textContent = '';
    // A run on newer data than the header shows, or in another state, means the header is the stale one: read it again before judging the result.
    if (currentStats?.analysis_revision && result.analysis_revision && (currentStats.analysis_revision !== result.analysis_revision
      || certaintyState(currentStats) !== certaintyState(result.source_snapshot))) void showStats();
  } catch (error) {
    if (!current()) return;
    lastResults = lastRun = renderedResults = null; renderedAlgorithms = [];
    clearResults('本次分析未完成', '参数已保留，可重新运行'); setAnalysisPhase('error'); renderResultTabs(); analysisError('分析未完成：' + error.message);
    publishAnalysisFeedback(feedback, 'error', '分析未完成：' + String(error.message || '请求未成功').slice(0, 300));
  } finally {
    if (current()) { $('#pbar').hidden = true; $('#pbar').style.display = 'none'; syncAnalysisControls(); }
  }
}
function card(title, principle, inner, countValue) {
  return `<div class="analysis-result-heading"><h2>${title}</h2>${countValue != null ? `<p>共 ${count(countValue)} 项</p>` : ''}</div>${principle ? `<p class="analysis-result-principle">${principle}</p>` : ''}${inner}`;
}
function tableShell(table, label = '分析结果') {
  const id = `analysisTable${++tableSerial}`;
  return `<div class="analysis-table-shell"><div id="${id}" class="analysis-table-scroll table-scroll" data-table-viewport tabindex="0" role="region" aria-label="${esc(label)}表格，可水平滚动">${table}</div><div class="flow-horizontal-scroll analysis-horizontal-scroll" role="group" aria-label="${esc(label)}表格水平滚动"><button class="btn small" data-scroll-left type="button" aria-label="${esc(label)}向左滚动"><img class="ui-icon" src="/static/ui-icons/chevron-left.svg" alt=""></button><input type="range" data-scroll-range min="0" max="0" value="0" step="1" aria-controls="${id}" aria-label="${esc(label)}水平位置"><button class="btn small" data-scroll-right type="button" aria-label="${esc(label)}向右滚动"><img class="ui-icon" src="/static/ui-icons/chevron-right.svg" alt=""></button></div></div>`;
}
function tbl(head, rows, label = '分析结果') {
  if (Array.isArray(rows)) rows = rows.join('');
  if (!rows) return '<div class="analysis-empty">当前参数下未发现相关结果</div>';
  const columns = head.map((heading, index) => `<th scope="col"${heading === '明细' ? ' class="analysis-table-action"' : ['转入', '短窗内转出', '转出合计 / 差额', '交易边金额合计', '回转比例'].includes(heading) ? ' class="amt"' : ''}>${esc(heading)}</th>`);
  return tableShell(`<table class="analysis-table workbench-table${label === '路径追踪' ? ' analysis-path-table' : ''}"><thead><tr>${columns.join('')}</tr></thead><tbody>${rows}</tbody></table>`, label);
}
function bindResultTables(root = $('#results')) {
  for (const shell of root.querySelectorAll('.analysis-table-shell')) {
    if (resultScrolls.has(shell)) continue;
    resultScrolls.set(shell, window.FundsTableScroll.bind({ viewport: shell.querySelector('[data-table-viewport]'), range: shell.querySelector('[data-scroll-range]'),
      left: shell.querySelector('[data-scroll-left]'), right: shell.querySelector('[data-scroll-right]'), table: shell.querySelector('table') }));
  }
}
function renderResultTabs() {
  $('#resultTabs').innerHTML = resultOrder.map(name => {
    const included = renderedAlgorithms.includes(name), waiting = analysisPhase === 'running' && $$('.alg').some(input => input.checked && input.value === name);
    const possible = included && renderedResults?.[name]?.possible_count ? ` · 可能 ${count(renderedResults[name].possible_count)}` : '';
    const value = included && renderedResults?.[name] ? count(renderedResults[name].count) + possible : waiting ? '待结果' : '未运行';
    return `<button type="button" id="resultTab-${name}" class="analysis-result-tab" role="tab" data-algorithm="${name}" aria-controls="results" aria-selected="${name === activeResult}" tabindex="${name === activeResult ? '0' : '-1'}"${!included ? ' disabled' : ''}>${analysisMethods[name].label}<span class="analysis-tab-count" data-alg-count="${name}">${value}</span></button>`;
  }).join('');
  syncAnalysisControls();
}
// Compact comparisons keep the table's column order and text. The wide
// header and narrow field captions always describe the same cell.
function comparisonCells(headings, cells) {
  return cells.map(([type, text, title], index) =>
    `<td class="${type}" data-caption="${esc(headings[index])}"${title ? ` title="${esc(title)}"` : ''}>${text}</td>`).join('');
}
function pairedFlows(pairs) {
  const headings = ['配对账户', '转入', '短窗内转出', '转出合计 / 差额', '最大延迟', '明细'];
  const rows = pairs.map(item => {
    const incoming = item.in_flow, outgoing = item.out_flows;
    const ids = [incoming.id, ...outgoing.map(flow => flow.id)].map(String).join(',');
    const from = esc(incoming.from_display_account || incoming.from || incoming.from_acct_display_account || incoming.from_acct || '—');
    const entries = outgoing.map(flow => {
      const to = esc(flow.to_display_account || flow.to_acct_display_account || flow.to || flow.to_acct);
      return `<div>${settledMoney(flow.amount, flow.currency)}<span class="hint"> → ${to}${timeSourceNote(flow.time_source, '出账')}</span></div>`;
    });
    const difference = `差额 ${settledMoney(item.diff, item.currency)}`;
    const cells = [
      ['mono', esc(item.display_account || item.account)],
      ['amt', `${settledMoney(incoming.amount, incoming.currency)}<span class="hint">${from} ${esc(FundsTime.text(incoming, 'time'))}${timeSourceNote(incoming.time_source, '入账')}</span>`],
      ['amt', entries.join('')],
      ['amt', `${settledMoney(item.out_total, item.currency)}<span class="hint">${difference}</span>${undecidedNote(item)}`],
      ['analysis-delay', `${esc(item.max_delay_min)} 分钟`],
      ['analysis-table-action', '<button class="btn small btn-detail" type="button" aria-expanded="false">查看明细</button>'],
    ];
    return `<tr class="analysis-comparison analysis-pair" data-ids="${esc(ids)}">${comparisonCells(headings, cells)}</tr>`;
  });
  return tbl(headings, rows, '快进快出');
}
function renderResultCategory(name) {
  if (!renderedAlgorithms.includes(name) || !renderedResults?.[name]) return;
  activeResult = name; resultRevision += 1; disposeResultTables();
  $('#results').scrollTop = 0;
  $('#results').dataset.algorithm = name;
  const res = renderedResults, value = res[name];
  const subjects = res.subjects?.length && name !== 'paths' ? ` · 对象：${esc((res.display_subjects || res.subjects).join('、'))}` : '';
  $('#analysisScopeNote').textContent = `${name === 'paths' ? '按交易段累加，非去重本金。' : ''}${unsettledNote(res)}`;
  let content = '';
  const dateOnly = value.date_only_observations || 0, lacking = (value.unassessed_observations || 0) - dateOnly;
  const deferredNote = (dateOnly ? `${count(dateOnly)} 条流水只写日期或零点，未参与按时刻的分析。` : '')
    + (lacking ? `${count(lacking)} 条流水缺少有效金额或时间，未参与分析。` : '');
  const boundedScope = deferredNote + (value.truncated ? '已达上限，可能还有未列出的结果。' : '');
  if (name === 'cycles') {
    const days = esc(value.window_days ?? 7), possible = value.possible_cycles || [];
    const headings = ['序号', '环路路径', '跳数', '交易边金额合计', '回转比例', '时序（起 → 止）', '明细'];
    const cycleTable = (items, label) => tbl(headings, items.map((item, index) => {
      const ids = item.edges.map(edge => String(edge.id)).join(',');
      const closed = item.loop_names || [...item.accounts_names, item.accounts_names[0]];
      const ratio = typeof item.return_ratio === 'number' ? `${(item.return_ratio * 100).toFixed(1)}%` : '—';
      const ratioTitle = item.first_outflow != null && item.last_inflow != null
        ? `首笔转出 ${money(item.first_outflow, item.currency)} → 末笔回流 ${money(item.last_inflow, item.currency)}`
        : '';
      const span = item.span_days != null ? `${esc(item.span_days)} 天`
        : item.span_days_min != null && item.span_days_max != null ? `${esc(item.span_days_min)}–${esc(item.span_days_max)} 天` : '';
      const timing = item.start_time && item.end_time
        ? `<span>${esc(FundsTime.text(item, 'start_time'))}</span> → <span>${esc(FundsTime.text(item, 'end_time'))}</span>${span ? `<span>（${span}）</span>` : ''}`
        : span || '—';
      const canvasName = `环流 ${closed.join('→')}`.slice(0, 60);
      const firstFlow = String(item.edges?.[0]?.id || '');
      const cells = [
        ['analysis-sequence', index + 1],
        ['analysis-loop', esc(closed.join(' → '))],
        ['analysis-hops', `${esc(item.len)} 跳`],
        ['amt', settledMoney(item.total, item.currency) + undecidedNote(item)],
        ['amt', ratio, ratioTitle],
        ['analysis-timing', timing + (item.temporal_status === 'unknown' ? '（时序未确定）' : '')],
        ['analysis-table-action', `<button class="btn small btn-detail" type="button" aria-expanded="false">查看明细</button><button class="btn small btn-track" type="button" data-canvas="${esc(canvasName)}" title="把这条闭环的 ${esc(item.len)} 笔流水放到独立画布（不与已有上图混在一起）">一键上图</button>`],
      ];
      return `<tr class="analysis-comparison analysis-cycle" data-ids="${esc(ids)}" data-first="${esc(firstFlow)}">${comparisonCells(headings, cells)}</tr>`;
    }).join(''), label);
    const definite = value.cycles.length ? cycleTable(value.cycles, '环路检测')
      : possible.length ? `<p class="analysis-result-principle">没有确定在 ${days} 天内走完的资金闭环。</p>`
        : '<div class="analysis-empty">未发现资金闭环</div>';
    const maybe = possible.length ? `<h3 class="analysis-subheading">可能成环（时刻未知）· ${count(possible.length)} 个</h3><p class="analysis-result-principle">部分记录没有具体时刻，跨度可能超出 ${days} 天，未计入上面的环路数。</p>${cycleTable(possible, '可能成环')}` : '';
    content = card(`环路检测 · ${days} 天内按时序走完${subjects}`, boundedScope,
      definite + maybe, value.count);
  }
  if (name === 'fast_flows') content = card(`快进快出 · ${esc(value.window_minutes)} 分钟内 ±${esc(percent(value.tolerance))}${subjects}`, deferredNote,
    value.pairs.length ? pairedFlows(value.pairs) : '<div class="analysis-empty">当前参数下未发现快进快出配对</div>', value.count);
  if (name === 'outliers') content = card(`离群画像 · 偏离 > ${esc(value.sigma)}σ${subjects}`, deferredNote,
    value.outliers.length ? tbl(['账户', '币种', '异常维度', '数值', 'Z 分数（近似）'], value.outliers.map(item => `<tr><td>${esc(item.name || '')}<br><span class="mono">${esc(item.display_account || item.account)}</span></td><td>${esc(item.currency || '未知币种')}</td><td>${esc(dimensionLabel(item))}</td><td>${dimensionValue(item)}</td><td>${esc(item.z)}</td></tr>`).join(''), '离群画像') : '<div class="analysis-empty">当前参数下未发现离群账户</div>', value.count);
  if (name === 'paths') {
    const headings = ['序号', '交易边金额合计', '跳数', '首跳 → 末跳', '路径'];
    const timeOrder = value.order === 'time';
    const matched = (label, accounts) => accounts && accounts.length > 1
      ? `${esc(label)}（户名匹配 ${esc(accounts.length)} 个账号）` : esc(label);
    content = card(`${matched(value.src_name || value.src_display_account || value.src, value.src_accounts)} → ${matched(value.dst_name || value.dst_display_account || value.dst, value.dst_accounts)} · 最大 ${esc(value.max_hops)} 跳 · ${timeOrder ? '时间优先' : '金额优先'}`, boundedScope,
      value.paths.length ? tbl(headings, value.paths.map((item, index) => {
        const span = `${esc(FundsTime.text(item, 'start_time') || '—')} → ${esc(FundsTime.text(item, 'end_time') || '—')}${item.continuous === true ? '（时序连续）' : item.continuous === false ? '（时序不连续）' : '（时序未确定）'}${hopChecks(item)}`;
        const legs = item.path.map(leg => `<span class="analysis-path-leg">${esc(leg.from_name || leg.from_display_account || leg.from)}<span class="hint"> —${settledMoney(leg.amount, leg.currency)}→ </span>${esc(leg.to_name || leg.to_display_account || leg.to)}</span>`).join('');
        const cells = [
          ['analysis-sequence', String(index + 1).padStart(2, '0')],
          ['amt', settledMoney(item.total, item.currency) + undecidedNote(item)],
          ['analysis-hops', `${esc(item.hops)} 跳`],
          ['analysis-segment-times', span],
          ['analysis-legs', legs],
        ];
        return `<tr class="analysis-comparison analysis-path">${comparisonCells(headings, cells)}</tr>`;
      }).join(''), '路径追踪') : '<div class="analysis-empty">未找到可达路径</div>');
  }
  $('#results').innerHTML = content; $('#results').setAttribute('aria-labelledby', 'resultTab-' + name);
  renderResultTabs(); bindResultTables();
}
function render(result, algorithms) {
  renderedResults = result; renderedAlgorithms = [...algorithms];
  const preferred = activeResult && algorithms.includes(activeResult) ? activeResult : resultOrder.find(name => algorithms.includes(name) && result[name]?.count > 0) || algorithms[0];
  renderResultCategory(preferred);
}
const timeSources = { counterparty_ledger: '时间取自对方账簿', unattributed: '时间所属账簿未标明' };
const hopOrders = { credit_first: '先入后出', debit_first: '先出后入', unknown: '先后未定' };
function timeSourceNote(source, label = '') { return timeSources[source] ? `（${label}${timeSources[source]}）` : ''; }
function hopChecks(item) {
  return (item.hop_checks || []).map(check => {
    const side = name => `${esc(FundsTime.compared(check, name))}${timeSourceNote(check[`${name}_time_source`])}`;
    return `<br><span class="hint">${esc(check.display_account || check.account)}：入账 ${side('credit')} → 出账 ${side('debit')}（${hopOrders[check.order] || '先后未定'}）</span>`;
  }).join('');
}
function detailTable(rows) {
  return `<table class="analysis-table workbench-table mini"><thead><tr>${['时间', '付款方', '收款方', '金额', '余额', '摘要'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${rows.map(row => `<tr><td class="nowrap">${esc(FundsTime.text(row))}</td><td>${esc(row.payer_name || '')}<br><span class="mono">${esc(row.payer_display_account || row.payer_account)}</span></td><td>${esc(row.payee_name || '')}<br><span class="mono">${esc(row.payee_display_account || row.payee_account)}</span></td><td class="amt">${money(row.amount, row.currency)}</td><td class="amt">${row.balance != null ? money(row.balance, row.currency) : '—'}</td><td>${row.undecided ? '<strong>待认定</strong> ' : ''}${esc(row.summary || (row.undecided ? '—' : ''))}</td></tr>`).join('')}</tbody></table>`;
}
async function toggleAnalysisDetail(button) {
  if (button.disabled || analysisBusy() || confirmation || !lastRun || !isCurrentAnalysis(lastRun) || analysisPhase !== 'done') return;
  const row = button.closest('tr');
  if (!row || !$('#results').contains(row)) return;
  const next = row.nextElementSibling;
  if (next?.classList.contains('detail-row')) {
    const failed = next.dataset.state === 'error'; disposeResultTables(next); next.remove();
    button.textContent = '查看明细'; button.setAttribute('aria-expanded', 'false');
    if (!failed) return;
  }
  const run = lastRun, revision = resultRevision, context = analysisContext();
  const current = () => isCurrentAnalysis(context) && lastRun === run && resultRevision === revision && row.isConnected && analysisPhase === 'done';
  const ids = [...new Set((row.dataset.ids || '').split(',').filter(Boolean))];
  const columns = row.children.length;
  const detail = document.createElement('tr'); detail.className = 'detail-row';
  detail.innerHTML = `<td colspan="${columns}" class="analysis-detail-cell">正在读取流水…</td>`; row.after(detail);
  button.disabled = true; button.setAttribute('aria-expanded', 'true');
  try {
    const query = new URLSearchParams({ ids: ids.join(','), case_id: String(context.caseId), size: '500' });
    const result = await getJson('/api/flows?' + query);
    if (!current()) return;
    if (!Array.isArray(result.rows)) throw new Error('流水明细格式不正确');
    detail.innerHTML = `<td colspan="${columns}" class="analysis-detail-cell"><div class="analysis-detail-heading"><span>本次分析相关流水</span><span>已显示 ${count(result.rows.length)} / ${count(result.total ?? ids.length)} 条记录 · 最多读取 500 条记录</span></div>${result.rows.length ? tableShell(detailTable(result.rows), '相关流水明细') : '<span class="muted">流水已不存在</span>'}</td>`;
    button.textContent = '收起明细'; bindResultTables(detail);
  } catch (error) {
    if (!current()) return;
    detail.dataset.state = 'error'; detail.innerHTML = `<td colspan="${columns}" class="analysis-detail-cell analysis-detail-error" role="alert">明细读取未完成：${esc(error.message)}</td>`; button.textContent = '重试明细';
  } finally { if (current()) button.disabled = false; }
}
async function generateAnalysisReport() {
  const run = lastRun;
  if (!lastResults || !run || !isCurrentAnalysis(run) || analysisPhase !== 'done' || analysisBusy() || confirmation) return;
  const caseName = analysisCases.find(item => String(item.id) === String(run.caseId))?.name || `案件 ${run.caseId}`;
  const algorithms = run.params.algorithms.map(name => analysisMethods[name].label).join('、');
  const accepted = await confirmAnalysisAction({ title: '生成分析报告',
    message: `${caseName} · ${algorithms}\n${hasAnalysisDraft() ? '当前修改尚未运行，将使用已完成结果的参数。\n' : ''}使用本次结果的参数和来源修订重新计算并生成 HTML；来源更新后须重新分析。`, accept: '重新计算并生成' });
  if (!accepted || !isCurrentAnalysis(run) || lastRun !== run || analysisBusy()) return;
  const current = () => isCurrentAnalysis(run) && lastRun === run && reportPending;
  reportPending = true; $('#reportStatus').textContent = '正在重新计算并生成报告…'; syncAnalysisControls();
  const feedback = startAnalysisFeedback('download', '生成分析报告', '正在按本次结果参数重新计算并生成 HTML 报告。');
  try {
    const response = await fetch('/api/analysis/report', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ case_id: run.caseId, params: run.params, expected_revision: run.revision }) });
    if (response.status === 409 && response.headers?.get?.('X-FundsTrace-Case') !== 'waits' && current()) {
      lastResults = lastRun = renderedResults = null; renderedAlgorithms = []; reportPending = false;
      clearResults('来源已更新', '请重新运行分析'); setAnalysisPhase('error'); renderResultTabs(); syncAnalysisControls();
      $('#reportStatus').textContent = '来源或关联已更新，旧结果已失效，请重新分析。'; return;
    }
    if (!current()) return;
    if (!response.ok) throw new Error(await responseError(response));
    const blob = await response.blob(); if (!current()) return;
    const link = document.createElement('a'), url = URL.createObjectURL(blob);
    link.href = url; link.download = `${caseName.replace(/[\\/:*?"<>|\u0000-\u001f]+/g, '_').slice(0, 60)}_资金分析报告.html`; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    $('#reportStatus').textContent = '';
    publishAnalysisFeedback(feedback, 'success', '报告已生成，已发起 HTML 文件下载。');
  } catch (error) { if (current()) {
    $('#reportStatus').textContent = '报告生成未完成：' + error.message;
    publishAnalysisFeedback(feedback, 'error', '报告生成未完成：' + String(error.message || '请求未成功').slice(0, 300));
  } }
  finally { if (current()) { reportPending = false; syncAnalysisControls(); } }
}
$('#btnRun').onclick = run; $('#btnReport').onclick = generateAnalysisReport;
// Embedded hosts wrap the loader to rebind the case and restore its draft.
$('#caseRetry').onclick = () => loadCases(); $('#statsRetry').onclick = showStats;
$('#caseSel').onchange = async event => {
  const next = event.target.value;
  if (String(caseId) === String(next)) return;
  $('#caseSel').value = caseId == null ? '' : String(caseId);
  if (confirmation) return;
  if (hasAnalysisDraft() && !await confirmAnalysisAction({ title: '切换分析案件？', message: '尚有未运行的参数修改。切换案件将清理当前分析结果、对象和路径账号。', accept: '切换案件', cancel: '继续编辑' })) return;
  selectAnalysisCase(next); void showStats();
};
$('#backToGraph').onclick = async event => {
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button > 0) return;
  event.preventDefault();
  const context = analysisContext();
  if (hasAnalysisDraft() && !await confirmAnalysisAction({ title: '离开分析页面？', message: '尚有未运行的参数修改。离开后这些修改将不会保留。', accept: '返回图谱', cancel: '继续编辑' })) return;
  if (!isCurrentAnalysis(context)) return;
  try {
    const opener = window.opener;
    if (opener && !opener.closed && opener.location.origin === window.location.origin && opener.location.pathname === '/' && new URLSearchParams(opener.location.search).get('case_id') === String(caseId)) { opener.focus(); window.close(); return; }
  } catch (_) { /* an unrelated opener cannot receive this page's state */ }
  window.location.href = $('#backToGraph').href;
};
$('#resultTabs').onclick = event => {
  const tab = event.target.closest('[data-algorithm]');
  if (!tab || tab.disabled || analysisBusy() || confirmation || !lastRun || !isCurrentAnalysis(lastRun)) return;
  renderResultCategory(tab.dataset.algorithm); $('#resultTab-' + activeResult).focus();
};
$('#resultTabs').onkeydown = event => {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key) || analysisBusy() || confirmation || !lastRun || !isCurrentAnalysis(lastRun)) return;
  const tabs = $$('.analysis-result-tab').filter(tab => !tab.disabled), index = tabs.indexOf(event.target);
  if (index < 0) return;
  const next = event.key === 'Home' ? tabs[0] : event.key === 'End' ? tabs.at(-1) : tabs[(index + (event.key === 'ArrowLeft' ? -1 : 1) + tabs.length) % tabs.length];
  event.preventDefault(); renderResultCategory(next.dataset.algorithm); $('#resultTab-' + activeResult).focus();
};
/* The service creates/reuses a dedicated canvas and tracks the complete loop
   in one transaction. Display names never establish a canvas's ownership. */
const cycleCanvasSnapshot = () => ({ nodes: [], edges: [], display: { layout: 'auto', edgeType: 'quadratic', labelMode: 'auto' } });
async function trackCycle(button) {
  if (button.disabled || !caseId || analysisBusy() || confirmation || !lastRun || !isCurrentAnalysis(lastRun) || analysisPhase !== 'done') return;
  const row = button.closest('tr');
  if (!row || !$('#results').contains(row)) return;
  const context = analysisContext(), run = lastRun, revision = resultRevision;
  const current = () => isCurrentAnalysis(context) && lastRun === run && revision === resultRevision && row.isConnected && analysisPhase === 'done';
  const ids = [...new Set(String(row.dataset.ids || '').split(',').filter(value => /^[1-9]\d*$/.test(value)))];
  if (!ids.length) return;
  const name = String(button.dataset?.canvas || '环流').slice(0, 60);
  const label = button.textContent;
  button.disabled = true; button.textContent = '建画布中…';
  try {
    const result = await api('/api/canvases/from-flows', { case_id: context.caseId, name, flow_ids: ids, snapshot: cycleCanvasSnapshot() });
    if (!current()) return;
    const canvasId = String(result?.canvas_id || '');
    if (!/^[1-9]\d*$/.test(canvasId)) throw new Error('独立画布创建结果未确认，请重试');
    const added = Number(result?.added || 0);
    button.disabled = false;
    button.textContent = added ? `已上图 ${count(added)} 笔` : '已在本画布';
    if (typeof button.after === 'function') {
      const link = row.querySelector('.btn-graph') || document.createElement('a');
      link.className = 'btn small btn-graph';
      const firstFlow = ids.includes(row.dataset.first) ? row.dataset.first : ids[0];
      link.setAttribute('href', `/?case_id=${context.caseId}&canvas_id=${canvasId}&focus_edge=${firstFlow}`);
      // 新窗口打开：分析结果留在原页面，回到原窗口不需要重新计算。
      link.textContent = '打开独立画布';
      link.setAttribute('title', '在新窗口打开，保留当前分析结果');
      link.setAttribute('target', '_blank');
      link.setAttribute('rel', 'noopener');
      button.after(link);
    }
    analysisError();
  } catch (error) {
    if (!current()) return;
    button.disabled = false; button.textContent = label;
    analysisError(`上图失败：${error.message || '请求未成功'}`);
  }
}
document.addEventListener('click', event => {
  const track = event.target.closest('.btn-track'); if (track) { void trackCycle(track); return; }
  const button = event.target.closest('.btn-detail'); if (button) void toggleAnalysisDetail(button);
});
function analysisDraftChanged(event) {
  if (analysisBusy() || confirmation || !$('#analysisParams').contains(event.target)) return;
  if (invalidField && (event.target === invalidField || event.target.classList.contains('alg'))) analysisError();
  syncAlgorithmFields();
}
document.addEventListener('input', analysisDraftChanged); document.addEventListener('change', analysisDraftChanged);
const requestedAlgorithm = new URLSearchParams(window.location.search).get('algorithm');
if (Object.hasOwn(analysisMethods, requestedAlgorithm)) $$('.alg').forEach(input => { input.checked = input.value === requestedAlgorithm; });
installAnalysisEntitySearch();
window.addEventListener('pagehide', () => {
  revokeAnalysisFeedback('分析页面已关闭，原任务的结果未确认；服务端请求可能仍在执行。');
  for (const { picker } of analysisEntityPickers) picker.invalidate();
});
syncAlgorithmFields(); void loadCases();
