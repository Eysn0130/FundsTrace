// 成果: the left main area's page for files the case's Agent turns wrote.
// The list and file view are one page beside the canvas, case and analysis
// pages. Files come from Main by workspace-relative identifier; the content
// itself is the official Harness preview, opened through its public resource
// addresses. Pins, unread marks and recorded sources stay on the FundsTrace side.
(() => {
  'use strict';
  const script = document.currentScript, base = new URL('.', script.src).pathname;
  const dock = () => window.agentPreviewDock;
  const kindsSprite = base + 'assets/attachment-kinds.svg#';
  const icons = '/static/ui-icons/';
  const kindNames = {document: '文档', spreadsheet: '表格', image: '图片', other: '其他'};
  const glyph = {document: 'document', spreadsheet: 'spreadsheet', image: 'image', other: 'page'};
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const icon = name => { const i = el('img', 'ui-icon'); i.src = icons + name + '.svg'; i.alt = ''; return i; };
  const kindIcon = kind => {
    const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), u = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('class', 'op-kind'); s.setAttribute('aria-hidden', 'true');
    u.setAttribute('href', kindsSprite + (glyph[kind] || 'page')); s.append(u); return s;
  };
  const encodeSegment = part => encodeURIComponent(part).replace(/%3A/gi, ':');
  const fileAddress = (sessionId, id) => 'dsh-resource://file/session/' + encodeSegment(sessionId) + '/' + id.split('/').map(encodeSegment).join('/');
  const reviewAddress = d => 'dsh-resource://changes-review/session/' + encodeURIComponent(d.sessionId) + '/' + d.seq + '/' + d.turn;

  // ---- state -------------------------------------------------------------
  let caseId = null, files = [], loaded = false, filter = 'all', view = null, origin = null, returnFocus = null;
  let sessions = [], runStart = 0, pollTimer = 0, refreshing = null, generation = 0;
  const metaKey = () => 'fundstrace.agent.outputs.' + (dock()?.caseKey?.(caseId) || caseId);
  let meta = {};
  const loadMeta = () => {
    try { meta = JSON.parse(localStorage.getItem(metaKey())) || {}; } catch { meta = {}; }
    for (const key of ['pins', 'unread', 'seen', 'src', 'diff']) meta[key] ||= {};
    meta.recent ||= [];
  };
  const saveMeta = () => localStorage.setItem(metaKey(), JSON.stringify(meta));
  const nameOf = id => id.split('/').pop();
  const fileById = id => files.find(f => f.id === id);
  const running = () => sessions.some(s => s.running);

  // ---- page --------------------------------------------------------------
  const host = document.getElementById('appPageHost');
  const page = el('section'); page.id = 'outputsPage'; page.className = 'outputs-page'; page.setAttribute('aria-label', '成果');
  host.append(page);
  const list = el('div', 'op-list'), fileView = el('div', 'op-file');
  page.append(list, fileView);

  // List state
  const listHead = el('header', 'op-head'), heading = el('h1', 'op-title', '成果'), filters = el('div', 'op-filters');
  filters.setAttribute('role', 'group'); filters.setAttribute('aria-label', '按类型筛选');
  listHead.append(heading, filters);
  const rows = el('div', 'op-rows'); rows.setAttribute('role', 'list');
  list.append(listHead, rows);

  // File state
  const bar = el('header', 'op-bar');
  const back = el('button', 'op-back'); back.type = 'button';
  const backLabel = el('span'); back.append(icon('chevron-left'), backLabel);
  const vr = el('span', 'op-vr'); vr.setAttribute('aria-hidden', 'true');
  const nameButton = el('button', 'op-name'); nameButton.type = 'button'; nameButton.dataset.toolbarMenu = 'outputsFileMenu';
  const nameText = el('span', 'op-name-text'); const nameKind = el('span', 'op-name-kind');
  nameButton.append(nameKind, nameText, icon('chevron-down'));
  const writing = el('span', 'op-writing'); writing.append(el('span', 'op-breath'), el('span', '', '循迹正在写入')); writing.hidden = true;
  const grow = el('span', 'op-grow');
  const seg = el('div', 'op-seg'); seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', '查看内容或改动');
  const segContent = el('button', '', '内容'), segDiff = el('button', '', '改动');
  segContent.type = segDiff.type = 'button'; seg.append(segContent, segDiff);
  const exportButton = el('button', 'op-export', '导出'); exportButton.type = 'button';
  const more = el('button', 'op-more'); more.type = 'button'; more.setAttribute('aria-label', '更多'); more.title = '更多';
  more.dataset.toolbarMenu = 'outputsMoreMenu'; more.append(icon('dots'));
  bar.append(back, vr, nameButton, writing, grow, seg, exportButton, more);
  const body = el('div', 'op-body');
  const gone = el('div', 'op-gone'); gone.hidden = true;
  fileView.append(bar, body, gone);
  const frame = el('iframe', 'op-frame'); frame.title = '文件内容'; body.append(frame);

  // Menus (shared .toolbar-menu behaviour)
  const fileMenu = el('div'); fileMenu.id = 'outputsFileMenu'; fileMenu.hidden = true;
  const moreMenu = el('div'); moreMenu.id = 'outputsMoreMenu'; moreMenu.hidden = true;
  const rowMenu = el('div'); rowMenu.id = 'outputsRowMenu'; rowMenu.hidden = true;
  document.body.append(fileMenu, moreMenu, rowMenu);
  const menuItem = (label, iconName, run, cls = '') => {
    const b = el('button', 'toolbar-menu-item ' + cls); b.type = 'button'; b.setAttribute('role', 'menuitem');
    if (iconName) b.append(icon(iconName));
    b.append(el('span', '', label)); b.onclick = run; return b;
  };

  // Rail entry
  const rail = document.getElementById('appRail');
  const railButton = el('button'); railButton.type = 'button'; railButton.dataset.navPage = 'outputs';
  railButton.setAttribute('aria-label', '成果'); railButton.title = '成果'; railButton.className = 'op-rail';
  railButton.innerHTML = '<span class="app-rail-glyph" aria-hidden="true"><svg viewBox="0 0 24 24" focusable="false"><use href="/static/ui-icons/rail-navigation.svg#outputs"></use></svg><svg class="app-rail-solid" viewBox="0 0 24 24" focusable="false"><use href="/static/ui-icons/rail-navigation.svg#outputs-solid"></use></svg></span><span class="op-dot" hidden></span>';
  const railSep = el('div', 'op-rail-sep'); railSep.setAttribute('aria-hidden', 'true');
  const placeRail = () => {
    const search = rail.querySelector('button[aria-label="全局搜索"]');
    const anchor = search ? search.nextSibling : rail.querySelector('.rail-spacer');
    rail.insertBefore(railSep, anchor); rail.insertBefore(railButton, anchor);
  };
  placeRail();
  // The global search entry mounts from a module that may load after this one.
  new MutationObserver(() => { const s = rail.querySelector('button[aria-label="全局搜索"]'); if (s && s.nextSibling !== railSep) placeRail(); })
    .observe(rail, {childList: true});
  railButton.onclick = () => { origin = null; window.FundsAppNavigation.show('outputs'); };

  const nav = window.FundsAppNavigation;
  nav.registerPage('outputs', {element: page, shown(active) {
    if (active) { sync(); if (!view) showList(); refresh(); }
    else closeMenus();
    paintDot();
  }});

  // ---- data --------------------------------------------------------------
  async function refresh() {
    const want = caseId, stamp = generation;
    if (!want) return;
    if (refreshing) return refreshing;
    refreshing = (async () => {
      try {
        const response = await fetch('/__agent/outputs/list', {cache: 'no-store'});
        if (!response.ok) throw Error();
        const next = await response.json();
        if (want !== caseId || stamp !== generation) return;
        const firstLook = !meta.initialized;
        for (const f of next) {
          const seen = meta.seen[f.id];
          if (seen === undefined && !firstLook && !(nav.page === 'outputs' && !view)) meta.unread[f.id] = true;
          meta.seen[f.id] = f.mtime;
        }
        for (const id of Object.keys(meta.unread)) if (!next.some(f => f.id === id)) delete meta.unread[id];
        meta.initialized = true; saveMeta();
        const before = view && fileById(view.id)?.mtime;
        files = next; loaded = true;
        if (view) {
          const now = fileById(view.id);
          if (!now) showGone();
          else if (before !== undefined && now.mtime !== before) {
            writing.hidden = !running();
            if (!running()) reloadFrame();
          }
        }
        drawList(); paintDot();
      } catch { if (want === caseId) { loaded = true; drawList(); } }
      finally { refreshing = null; }
    })();
    return refreshing;
  }
  function paintDot() {
    const dot = railButton.querySelector('.op-dot');
    dot.hidden = !(Object.keys(meta.unread || {}).length && nav.page !== 'outputs');
  }

  // ---- list --------------------------------------------------------------
  function when(ms) {
    const d = new Date(ms), now = new Date(), pad = n => String(n).padStart(2, '0'), hm = pad(d.getHours()) + ':' + pad(d.getMinutes());
    const day = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    if (ms >= day) return hm;
    if (ms >= day - 6 * 864e5) return '周' + '日一二三四五六'[d.getDay()] + ' ' + hm;
    return (d.getMonth() + 1) + ' 月 ' + d.getDate() + ' 日';
  }
  function group(f) {
    if (meta.pins[f.id]) return 'pinned';
    const now = new Date(), day = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const week = day - ((now.getDay() + 6) % 7) * 864e5;
    return f.mtime >= day ? 'today' : f.mtime >= week ? 'week' : 'earlier';
  }
  function drawFilters() {
    const present = new Set(files.map(f => f.kind));
    if (filter !== 'all' && !present.has(filter)) filter = 'all';
    filters.replaceChildren();
    for (const key of ['all', 'document', 'spreadsheet', 'image', 'other']) {
      if (key !== 'all' && !present.has(key)) continue;
      const b = el('button', '', key === 'all' ? '全部' : kindNames[key]); b.type = 'button';
      b.setAttribute('aria-pressed', String(filter === key));
      b.onclick = () => { filter = key; drawList(); b.focus(); };
      filters.append(b);
    }
    filters.hidden = present.size < 1;
  }
  function drawList() {
    if (view) return;
    drawFilters();
    rows.replaceChildren();
    if (!loaded) return;
    const shown = files.filter(f => filter === 'all' || f.kind === filter);
    if (!shown.length) { rows.append(el('p', 'op-empty', '让循迹生成小结或清单后，会出现在这里')); return; }
    const titles = {pinned: '已置顶', today: '今天', week: '本周', earlier: '更早'};
    for (const key of ['pinned', 'today', 'week', 'earlier']) {
      const members = shown.filter(f => group(f) === key);
      if (!members.length) continue;
      const g = el('div', 'op-group'); g.setAttribute('role', 'presentation');
      if (key === 'pinned') g.append(icon('star'));
      g.append(el('span', '', titles[key])); rows.append(g);
      for (const f of members) rows.append(rowFor(f));
    }
  }
  function rowFor(f) {
    const row = el('div', 'op-row'); row.setAttribute('role', 'listitem'); row.dataset.id = f.id;
    const open = el('button', 'op-open'); open.type = 'button';
    open.append(kindIcon(f.kind), el('span', 'op-row-name', nameOf(f.id)));
    if (meta.unread[f.id]) { const u = el('span', 'op-unread'); u.setAttribute('aria-label', '未读'); open.append(u); }
    const src = meta.src[f.id];
    open.append(el('span', 'op-from', (src?.title ? src.title + ' · ' : '') + when(f.mtime)));
    open.onclick = () => openFile(f.id, {from: 'outputs', focus: open});
    const dots = el('button', 'op-row-more'); dots.type = 'button'; dots.setAttribute('aria-label', nameOf(f.id) + ' 更多操作');
    dots.dataset.toolbarMenu = 'outputsRowMenu'; dots.append(icon('dots'));
    dots.addEventListener('click', () => fillMenu(rowMenu, f.id, true), true);
    row.append(open, dots);
    return row;
  }

  // ---- menus -------------------------------------------------------------
  function closeMenus() { if (window.FundsToolbarMenu?.isOpen()) window.FundsToolbarMenu.close('programmatic'); }
  function fillMenu(menu, id, fromList) {
    const pinned = !!meta.pins[id];
    menu.replaceChildren(
      menuItem(pinned ? '取消置顶' : '置顶', 'star', () => { if (pinned) delete meta.pins[id]; else meta.pins[id] = true; saveMeta(); drawList(); }),
      ...(fromList ? [menuItem('导出', 'file-export', () => exportFile(id))] : []),
      menuItem('在对话中引用', 'link', () => quote(id)),
      menuItem('删除', 'trash', () => remove(id), 'danger'),
    );
  }
  function fillFileMenu() {
    fileMenu.replaceChildren();
    const recent = meta.recent.filter(id => fileById(id)).slice(0, 5);
    const add = (title, ids) => {
      if (!ids.length) return;
      fileMenu.append(el('div', 'op-menu-group', title));
      for (const id of ids) {
        const item = menuItem(nameOf(id), null, () => openFile(id, {from: view?.from || 'outputs', focus: origin}));
        item.prepend(kindIcon(fileById(id).kind));
        if (view?.id === id) { item.append(icon('check')); item.setAttribute('aria-current', 'true'); }
        fileMenu.append(item);
      }
    };
    add('最近打开', recent);
    add('本案全部', files.map(f => f.id).filter(id => !recent.includes(id)));
    fileMenu.append(menuItem('查看全部成果', null, () => showList(true)));
  }
  nameButton.addEventListener('click', fillFileMenu, true);
  more.addEventListener('click', () => view && fillMenu(moreMenu, view.id, false), true);

  // ---- file view ---------------------------------------------------------
  function sessionFor(id) {
    const src = meta.src[id]?.sessionId;
    if (src && sessions.some(s => s.id === src)) return src;
    return [...sessions].sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))[0]?.id || src || null;
  }
  async function openFile(id, {from = 'canvas', focus = null, mode = 'content'} = {}) {
    closeMenus();
    if (!view) returnFocus = focus || document.activeElement;
    origin = from;
    if (!loaded) await refresh();
    view = {id, from, mode: mode === 'diff' && meta.diff[id] ? 'diff' : 'content'};
    list.hidden = true; fileView.hidden = false;
    if (nav.page !== 'outputs') nav.show('outputs');
    const f = fileById(id);
    backLabel.textContent = from === 'canvas' ? '返回画布' : '返回成果';
    nameText.textContent = nameOf(id);
    nameKind.replaceChildren(kindIcon(f?.kind || 'other'));
    if (!f) { showGone(); nameButton.focus(); return; }
    gone.hidden = true; body.hidden = false;
    if (meta.unread[id]) { delete meta.unread[id]; }
    meta.recent = [id, ...meta.recent.filter(x => x !== id)].slice(0, 8); saveMeta(); paintDot();
    seg.hidden = !meta.diff[id];
    exportButton.hidden = more.hidden = false;
    show();
    nameButton.focus();
  }
  function show() {
    if (!view) return;
    segContent.setAttribute('aria-pressed', String(view.mode === 'content'));
    segDiff.setAttribute('aria-pressed', String(view.mode === 'diff'));
    const d = meta.diff[view.id], sessionId = view.mode === 'diff' ? d.sessionId : sessionFor(view.id);
    if (!sessionId) { body.hidden = true; gone.hidden = false; gone.replaceChildren(el('p', '', '先在右侧开始一个对话，才能查看文件。'), backButton()); return; }
    const target = view.mode === 'diff' ? {address: reviewAddress(d), sessionId, params: {index: d.index}} : {address: fileAddress(sessionId, view.id), sessionId};
    load(target);
  }
  let frameTarget = null;
  async function load(target, force = false) {
    const path = await dock().harnessPath?.();
    if (!path || !view) return;
    frameTarget = target;
    const hash = '#ft-preview=' + encodeURIComponent(JSON.stringify(target));
    if (!force && frame.getAttribute('src')?.startsWith(path)) frame.contentWindow.location.hash = hash;
    else frame.src = path + hash;
  }
  function reloadFrame() { if (view && frameTarget) { frame.removeAttribute('src'); load(frameTarget, true); } }
  segContent.onclick = () => { if (view && view.mode !== 'content') { view.mode = 'content'; show(); } };
  segDiff.onclick = () => { if (view && view.mode !== 'diff' && meta.diff[view.id]) { view.mode = 'diff'; show(); } };
  function backButton() { const b = el('button', 'op-export', origin === 'canvas' ? '返回画布' : '返回成果'); b.type = 'button'; b.onclick = goBack; return b; }
  function showGone() {
    body.hidden = true; seg.hidden = exportButton.hidden = more.hidden = true; writing.hidden = true;
    gone.hidden = false; gone.replaceChildren(kindIcon('other'), el('p', '', '文件已删除'), backButton());
  }
  function showList(keepOrigin = false) {
    closeMenus();
    view = null; frameTarget = null; frame.removeAttribute('src');
    fileView.hidden = true; list.hidden = false;
    if (!keepOrigin) origin = null;
    drawList();
  }
  function goBack() {
    closeMenus();
    const from = view?.from, focus = returnFocus;
    returnFocus = null;
    if (from === 'canvas') { showList(); nav.show('home'); }
    else { const id = view?.id; showList(); focus?.isConnected ? focus.focus() : rows.querySelector('[data-id="' + CSS.escape(id || '') + '"] .op-open')?.focus(); return; }
    if (focus?.isConnected) focus.focus();
  }
  back.onclick = goBack;
  page.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !view || window.FundsToolbarMenu?.isOpen() || document.querySelector('dialog[open]')) return;
    event.preventDefault(); goBack();
  });
  // Esc inside the preview frame arrives as a message from the embedded client.
  window.addEventListener('message', event => {
    if (event.origin !== location.origin || event.source !== frame.contentWindow) return;
    if (event.data?.type === 'fundstrace-preview:escape' && view) goBack();
  });

  function exportFile(id) {
    const a = el('a'); a.href = '/__agent/outputs/file?id=' + encodeURIComponent(id); a.download = nameOf(id);
    document.body.append(a); a.click(); a.remove();
  }
  exportButton.onclick = () => view && exportFile(view.id);
  function quote(id) {
    if (dock()?.quote?.(id)) return;
    window.FundsFeedback?.notify?.({scope: caseContext(), title: '请先打开右侧对话', severity: 'info'});
  }
  async function remove(id) {
    const ok = await window.FundsFeedbackDialogs.confirm({title: '删除「' + nameOf(id) + '」？', message: '只删除这一个文件，不影响案件数据、原件和对话记录。删除后无法恢复。', accept: '删除', danger: true, scope: caseContext()});
    if (!ok) return;
    const response = await fetch('/__agent/outputs/delete', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({id})}).catch(() => null);
    const result = response?.ok ? await response.json() : null;
    if (!result?.deleted) { window.FundsFeedback?.notify?.({scope: caseContext(), title: '未能删除文件', severity: 'warning'}); return; }
    delete meta.pins[id]; delete meta.unread[id]; delete meta.src[id]; delete meta.diff[id]; delete meta.seen[id];
    meta.recent = meta.recent.filter(x => x !== id); saveMeta();
    if (view?.id === id) showList();
    await refresh();
    rows.querySelector('.op-open')?.focus();
  }

  // ---- case binding ------------------------------------------------------
  function sync() {
    const next = String(caseContext().caseId || '');
    if (next === caseId) return;
    generation++; caseId = next; files = []; loaded = false; sessions = [];
    loadMeta();
    if (view) showList();
    drawList(); paintDot();
    if (caseId) refresh();
  }
  window.addEventListener('funds:feedback-binding', () => { sync(); });

  // ---- reports from the conversation -------------------------------------
  function produced(report) {
    sync();
    for (const file of report.files) {
      meta.src[file.path] = {sessionId: report.sessionId, title: report.title || ''};
      meta.diff[file.path] = {sessionId: report.sessionId, seq: report.seq, turn: report.turn, index: file.index};
    }
    saveMeta();
    refresh().then(() => { if (view && meta.diff[view.id]) seg.hidden = false; });
  }
  function activity(list) {
    sync();
    const was = running();
    sessions = list;
    const now = running();
    if (now && !was) runStart = Date.now();
    clearInterval(pollTimer); pollTimer = 0;
    if (now) pollTimer = setInterval(refresh, 2000);
    if (was && !now) { writing.hidden = true; refresh().then(() => { if (view && fileById(view.id)?.mtime >= runStart - 1000) reloadFrame(); }); }
    if (view) { const src = meta.src[view.id]?.sessionId; writing.hidden = !(now && (!src || sessions.some(s => s.id === src && s.running)) && fileById(view.id)?.mtime >= runStart); }
  }
  // A conversation card: the file or comparison opens here, remembering it came from the canvas.
  async function openTarget(target, focus) {
    sync();
    if (!loaded) await refresh();
    const address = String(target.address);
    const review = /^dsh-resource:\/\/changes-review\/session\/([^/]+)\/(\d+)\/(\d+)/.exec(address);
    let id = null, mode = 'content';
    if (review) {
      const sessionId = decodeURIComponent(review[1]), seq = Number(review[2]);
      const entries = Object.entries(meta.diff).filter(([, d]) => d.sessionId === sessionId && d.seq === seq).sort((a, b) => a[1].index - b[1].index);
      id = entries[0]?.[0] || null; mode = 'diff';
    } else {
      const m = /^dsh-resource:\/\/file\/session\/[^/]+\/(.+)$/.exec(address);
      const path = m ? m[1].split('/').map(decodeURIComponent).join('/') : '';
      id = files.find(f => path === f.id || path.endsWith('/' + f.id))?.id || null;
      if (!id && path) id = path.split('/').pop();
    }
    if (!id) { window.FundsFeedback?.notify?.({scope: caseContext(), title: '未找到这个文件', severity: 'warning'}); return; }
    openFile(id, {from: nav.page === 'outputs' && !view ? 'outputs' : 'canvas', focus, mode});
  }

  list.hidden = false; fileView.hidden = true;
  sync();
  window.FundsAgentOutputs = Object.freeze({openTarget, produced, activity, sync, refresh});
})();
