/* The pairs of the case that may be one transfer and about which nobody is asked (mirror_possible): one line with their
 * number, and a window listing them by the two books, where the user may say of any that it is one transfer, or two. */
(function (root) {
  'use strict';
  const byId = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const count = value => root.FundsMoney.count(value);
  // The one open window: its case, what was read, the pairs marked, and the serial of the last request.
  let shown = null, serial = 0;

  async function request(path, body) {
    const response = await fetch(path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : undefined);
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error(data?.error?.message || data?.message || data?.detail?.message || (typeof data?.detail === 'string' ? data.detail : '') || '读取未完成');
    return data;
  }
  const listPath = (caseId, more = {}) => `/api/v1/cases/${encodeURIComponent(caseId)}/mirror-possible?${new URLSearchParams(more)}`;

  /* The line stands only where the case holds such pairs. */
  async function refresh(context, current) {
    const line = byId('possiblePairs');
    if (!line) return;
    const request_ = ++serial;
    const mine = () => request_ === serial && current(context);
    if (shown && shown.caseId !== context.caseId) byId('possiblePairsDialog').close();
    try {
      const data = await request(listPath(context.caseId));
      if (!mine()) return;
      line.hidden = !data.total;
      line.textContent = `可能为同一笔、未核对 ${count(data.total)} 对`;
      line.onclick = () => open(context, current);
    } catch { if (mine()) line.hidden = true; }
  }

  const keyOf = pair => `${pair.payer.id}:${pair.payee.id}`;
  function row(label, account, item) {
    const place = item.source_file && item.source_row != null ? [item.source_file, item.source_sheet].filter(Boolean).join(' · ') + ` · 原行 ${item.source_row}` : '';
    return `<span class="possible-row"><b>${label}</b> <time>${esc(item.trade_time || '—')}</time> <span class="possible-account">${esc(account)}</span>${
      item.summary ? ` <span>${esc(item.summary)}</span>` : ''}${place ? ` <span class="hint">${esc(place)}</span>` : ''}</span>`;
  }
  function pairMarkup(pair, state) {
    const key = keyOf(pair);
    return `<li><label class="possible-pair"><input type="checkbox" data-pair="${esc(key)}"${state.picked.has(key) ? ' checked' : ''}><span class="possible-amount">${
      esc(root.FundsMoney.currency(pair.payer.amount, pair.payer.currency))}</span><span class="possible-rows">${row('付', pair.payer_account, pair.payer)}${row('收', pair.payee_account, pair.payee)}</span></label></li>`;
  }
  function render() {
    const state = shown;
    if (!state) return;
    const books = item => item.books.map(book => `<span>${esc([book.holder, book.account].filter(Boolean).join(' '))}</span>`).join('<span aria-hidden="true"> ↔ </span>');
    byId('possiblePairsList').innerHTML = state.items.map((item, at) => `<section class="possible-couple" aria-labelledby="possibleCouple${at}">
      <h3 id="possibleCouple${at}">${books(item)} <span class="hint">${count(item.total)} 对</span></h3><ul>${item.pairs.map(pair => pairMarkup(pair, state)).join('')}</ul>${
      item.pairs.length < item.total ? `<button type="button" class="btn small" data-more-pairs="${at}">再显示 ${count(Math.min(20, item.total - item.pairs.length))} 对</button>` : ''}</section>`).join('')
      || '<p class="hint">没有未核对的流水对</p>';
    byId('possiblePairsMore').hidden = state.items.length >= state.couples;
    byId('possiblePairsTitle').textContent = `可能为同一笔、未核对 ${count(state.total)} 对`;
    sync();
  }
  function sync() {
    const state = shown, picked = state?.picked.size || 0;
    byId('possiblePairsPicked').textContent = picked ? `已选 ${count(picked)} 对` : '';
    for (const id of ['possiblePairsSame', 'possiblePairsSeparate']) byId(id).disabled = !picked || !!state?.busy;
    for (const control of byId('possiblePairsDialog').querySelectorAll('[data-more-pairs], [data-pair], #possiblePairsMore')) control.disabled = !!state?.busy;
  }
  function say(message = '', failed = false) {
    const status = byId('possiblePairsStatus');
    status.textContent = message; status.classList.toggle('failed', failed);
  }
  /* One thing at a time; an answer that arrives after the window or the case has gone changes nothing. */
  async function work(state, task) {
    if (state.busy) return;
    state.busy = true; sync();
    try { await task(() => shown === state && state.current(state.context)); }
    catch (error) { if (shown === state) say(error.message, true); }
    finally { state.busy = false; if (shown === state) sync(); }
  }
  async function read(state, live) {
    const data = await request(listPath(state.caseId));
    if (!live()) return;
    Object.assign(state, { items: data.items, total: data.total, couples: data.couples, revision: data.analysis_revision, picked: new Set() });
    render();
  }

  function open(context, current) {
    const dialog = byId('possiblePairsDialog');
    const state = shown = { context, caseId: context.caseId, current, items: [], total: 0, couples: 0, picked: new Set(), revision: '', busy: false };
    say('正在读取…'); render();
    if (!dialog.open) dialog.showModal();
    void work(state, async live => { await read(state, live); if (live()) say(); });
  }
  /* More of the list counts only where the case is still the one read: else the whole list is read again. */
  const take = (state, live, data, add) => {
    if (!live()) return null;
    if (data.analysis_revision !== state.revision) return read(state, live).then(() => { if (live()) say('列表已更新'); });
    add(data.items); render();
    return null;
  };
  function moreCouples() {
    const state = shown;
    void work(state, async live => take(state, live, await request(listPath(state.caseId, { offset: state.items.length })), items => state.items.push(...items)));
  }
  function morePairs(at) {
    const state = shown, item = state.items[at], [one, two] = item.books.map(book => book.account);
    void work(state, async live => take(state, live, await request(listPath(state.caseId, { one, two, start: item.pairs.length })),
      items => item.pairs.push(...(items[0]?.pairs || []))));
  }
  function answer(verdict) {
    const state = shown;
    if (!state?.picked.size) return;
    void work(state, async live => {
      const pairs = [...state.picked].map(key => { const [payer_id, payee_id] = key.split(':'); return { payer_id, payee_id }; });
      say('正在保存…');
      let done;
      try {
        done = await request(`/api/v1/cases/${encodeURIComponent(state.caseId)}/mirror-possible-decisions`, { pairs, verdict, analysis_revision: state.revision });
      } catch (error) {
        // Refused or unknown: the list as it stands now shows what came of it.
        if (live()) { await read(state, live); say(error.message, true); }
        return;
      }
      if (!live()) return;
      await read(state, live);
      if (live()) say(verdict === 'same' ? `已认定 ${count(done.decisions)} 对为同一笔，各只计一次` : `已认定 ${count(done.decisions)} 对各为两笔`);
      root.dispatchEvent(new CustomEvent('funds:possible-pairs-answered', { detail: { caseId: state.caseId } }));
    });
  }

  function bind() {
    const dialog = byId('possiblePairsDialog');
    if (!dialog) return;
    byId('possiblePairsClose').onclick = () => dialog.close();
    dialog.addEventListener('close', () => { shown = null; });
    byId('possiblePairsMore').onclick = moreCouples;
    byId('possiblePairsSame').onclick = () => answer('same');
    byId('possiblePairsSeparate').onclick = () => answer('separate');
    byId('possiblePairsList').addEventListener('click', event => {
      const more = event.target.closest('[data-more-pairs]');
      if (more && shown) morePairs(Number(more.dataset.morePairs));
    });
    byId('possiblePairsList').addEventListener('change', event => {
      const box = event.target.closest('[data-pair]');
      if (!box || !shown) return;
      if (box.checked && shown.picked.size >= 200) { box.checked = false; say('一次最多认定 200 对', true); return; }
      shown.picked[box.checked ? 'add' : 'delete'](box.dataset.pair); sync();
    });
  }
  bind();
  root.FundsPossiblePairs = Object.freeze({ refresh });
})(window);
