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
    meta.tabs = Array.isArray(meta.tabs) ? meta.tabs.filter(id => typeof id === 'string') : [];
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

  // Tab bar: the fixed 成果 tab, the open files as one tablist, the file's own actions, and 返回画布 last.
  const bar = el('header', 'op-bar');
  const sep = () => { const s = el('span', 'op-vr'); s.setAttribute('aria-hidden', 'true'); return s; };
  const home = el('button', 'op-home', '成果'); home.type = 'button';
  const strip = el('div', 'op-tabs'); strip.setAttribute('role', 'tablist'); strip.setAttribute('aria-label', '打开的文件');
  // Native focusgroup (Chromium 150+) gives the strip one Tab stop and arrow-key movement; otherwise a roving tabindex.
  const nativeGroup = Object.hasOwn(HTMLElement.prototype, 'focusGroup');
  if (nativeGroup) strip.setAttribute('focusgroup', 'tablist nomemory');
  const grow = el('span', 'op-grow');
  const seg = el('div', 'op-seg'); seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', '查看内容或改动');
  const segContent = el('button', '', '内容'), segDiff = el('button', '', '改动');
  segContent.type = segDiff.type = 'button'; seg.append(segContent, segDiff);
  const exportButton = el('button', 'op-export', '导出'); exportButton.type = 'button';
  const more = el('button', 'op-more'); more.type = 'button'; more.setAttribute('aria-label', '更多'); more.title = '更多';
  more.dataset.toolbarMenu = 'outputsMoreMenu'; more.append(icon('dots'));
  const toCanvas = el('button', 'op-canvas', '返回画布'); toCanvas.type = 'button';
  bar.append(home, sep(), strip, grow, seg, exportButton, more, sep(), toCanvas);
  const live = el('div', 'op-live'); live.setAttribute('aria-live', 'polite');
  page.append(bar, list, fileView, live);

  // List state
  const listHead = el('header', 'op-head'), heading = el('h1', 'op-title', '成果'), filters = el('div', 'op-filters');
  filters.setAttribute('role', 'group'); filters.setAttribute('aria-label', '按类型筛选');
  listHead.append(heading, filters);
  const rows = el('div', 'op-rows'); rows.setAttribute('role', 'list');
  list.append(listHead, rows);

  // File state: the selected tab's panel
  const body = el('div', 'op-body'); body.setAttribute('role', 'tabpanel');
  const gone = el('div', 'op-gone'); gone.hidden = true;
  fileView.append(body, gone);
  const frame = el('iframe', 'op-frame'); frame.title = '文件内容'; body.append(frame);
  // Tables use FundsTrace's own grid (theme colours, exact cell text); everything else is the Harness preview.
  const grid = el('div', 'op-grid'); grid.hidden = true; body.append(grid);

  // Menus (shared .toolbar-menu behaviour)
  const moreMenu = el('div'); moreMenu.id = 'outputsMoreMenu'; moreMenu.hidden = true;
  const rowMenu = el('div'); rowMenu.id = 'outputsRowMenu'; rowMenu.hidden = true;
  document.body.append(moreMenu, rowMenu);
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
  railButton.onclick = () => { origin = null; if (view) view.from = 'outputs'; window.FundsAppNavigation.show('outputs'); };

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
          // Opened before the list arrived (a restored page, a card clicked early): show it now that it exists.
          else if (!gone.hidden && gone.querySelector('.op-export')) openFile(view.id, {from: view.from, mode: view.mode, focusTab: false});
          else if (before !== undefined && now.mtime !== before && !running()) reloadFrame();
        }
        drawList(); paintWriting(); paintDot();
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
  more.addEventListener('click', () => view && fillMenu(moreMenu, view.id, false), true);

  // ---- file view ---------------------------------------------------------
  function sessionFor(id) {
    const src = meta.src[id]?.sessionId;
    if (src && sessions.some(s => s.id === src)) return src;
    return [...sessions].sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))[0]?.id || src || null;
  }
  async function openFile(id, {from = 'canvas', focus = null, mode = 'content', focusTab = true} = {}) {
    closeMenus();
    if (nav.page !== 'outputs') returnFocus = focus || document.activeElement;
    origin = from;
    if (!loaded) await refresh();
    view = {id, from, mode: mode === 'diff' && meta.diff[id] ? 'diff' : 'content'};
    if (!meta.tabs.includes(id)) meta.tabs.push(id);
    list.hidden = true; fileView.hidden = false;
    if (nav.page !== 'outputs') nav.show('outputs');
    drawTabs();
    if (!fileById(id)) showGone();
    else {
      gone.hidden = true; body.hidden = false;
      delete meta.unread[id];
      meta.recent = [id, ...meta.recent.filter(x => x !== id)].slice(0, 8);
      paintDot(); show();
    }
    saveMeta(); paintActions();
    if (focusTab) currentTab()?.focus({preventScroll: true});
  }
  function show() {
    if (!view) return;
    segContent.setAttribute('aria-pressed', String(view.mode === 'content'));
    segDiff.setAttribute('aria-pressed', String(view.mode === 'diff'));
    const d = meta.diff[view.id], sessionId = view.mode === 'diff' ? d.sessionId : sessionFor(view.id);
    if (!sessionId) { body.hidden = true; gone.hidden = false; gone.replaceChildren(el('p', '', '先在右侧开始一个对话，才能查看文件。')); return; }
    const target = view.mode === 'diff' ? {address: reviewAddress(d), sessionId, params: {index: d.index}} : {address: fileAddress(sessionId, view.id), sessionId};
    if (view.mode === 'content' && /\.(csv|tsv|xlsx)$/i.test(view.id)) { showTable(view.id, target); return; }
    grid.hidden = true; frame.hidden = false;
    load(target);
  }
  let tableToken = 0;
  async function showTable(id, fallback) {
    const token = ++tableToken;
    frame.hidden = true; frame.removeAttribute('src'); frameTarget = null;
    grid.hidden = false; grid.replaceChildren(el('p', 'op-grid-note', '正在读取表格…'));
    const response = await fetch('/__agent/outputs/table?id=' + encodeURIComponent(id), {cache: 'no-store'}).catch(() => null);
    if (token !== tableToken || view?.id !== id || view.mode !== 'content') return;
    if (response?.status === 415) { grid.hidden = true; frame.hidden = false; load(fallback); return; }
    const table = response?.ok ? await response.json().catch(() => null) : null;
    if (token !== tableToken || view?.id !== id) return;
    if (!table) { grid.replaceChildren(el('p', 'op-grid-note', '表格读取失败'), retryButton(() => showTable(id, fallback))); return; }
    drawTable(table, 0);
  }
  function retryButton(run) { const b = el('button', 'op-export', '重试'); b.type = 'button'; b.onclick = run; return b; }
  function drawTable(table, index) {
    const sheet = table.sheets[index], rows = sheet.rows;
    const width = Math.max(1, ...rows.map(row => row.length));
    const scroll = el('div', 'op-grid-scroll');
    const t = el('table', 'op-table'); t.setAttribute('role', 'grid'); t.setAttribute('aria-label', sheet.name);
    const cell = (tag, text, r, c) => { const td = el(tag, '', text); td.dataset.r = r; td.dataset.c = c; td.tabIndex = -1; if (tag === 'td') td.setAttribute('role', 'gridcell'); return td; };
    if (rows.length) {
      const head = el('thead'), tr = el('tr');
      for (let c = 0; c < width; c++) tr.append(cell('th', rows[0][c] ?? '', 0, c));
      head.append(tr); t.append(head);
    }
    const tbody = el('tbody');
    for (let r = 1; r < rows.length; r++) {
      const tr = el('tr');
      for (let c = 0; c < width; c++) tr.append(cell('td', rows[r][c] ?? '', r, c));
      tbody.append(tr);
    }
    t.append(tbody); scroll.append(t);
    // Status bar: the selected cell's full text, then sheets and notes.
    const status = el('div', 'op-grid-status'), value = el('output', 'op-grid-value'), meta = el('span', 'op-grid-meta');
    const notes = [(rows.length ? rows.length - 1 : 0) + ' 行 · ' + width + ' 列'];
    if (sheet.truncated) notes.push('只显示前 ' + rows.length + ' 行');
    if (table.repaired && index === 0) notes.push('表头按全角逗号分列显示，原件未改');
    meta.textContent = notes.join(' · ');
    status.append(value, meta);
    if (table.sheets.length > 1) {
      const tabs = el('div', 'op-grid-sheets'); tabs.setAttribute('role', 'group'); tabs.setAttribute('aria-label', '工作表');
      table.sheets.forEach((s, i) => { const b = el('button', '', s.name); b.type = 'button'; b.setAttribute('aria-pressed', String(i === index)); b.onclick = () => drawTable(table, i); tabs.append(b); });
      status.append(tabs);
    }
    grid.replaceChildren(scroll, status);
    let current = null;
    const select = node => {
      if (!node) return;
      current?.removeAttribute('aria-selected'); current?.setAttribute('tabindex', '-1');
      current = node; node.setAttribute('aria-selected', 'true'); node.tabIndex = 0;
      value.textContent = node.textContent; value.title = node.textContent;
      node.focus({preventScroll: true}); node.scrollIntoView({block: 'nearest', inline: 'nearest', container: 'nearest'});
    };
    const first = t.querySelector('td,th');
    if (first) { first.tabIndex = 0; current = first; value.textContent = first.textContent; first.setAttribute('aria-selected', 'true'); }
    t.addEventListener('click', event => select(event.target.closest('td,th')));
    t.addEventListener('keydown', event => {
      if (!current) return;
      const r = Number(current.dataset.r), c = Number(current.dataset.c);
      const move = {ArrowUp: [r - 1, c], ArrowDown: [r + 1, c], ArrowLeft: [r, c - 1], ArrowRight: [r, c + 1], Home: [r, 0], End: [r, width - 1]}[event.key];
      if (!move) {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'c') { event.preventDefault(); navigator.clipboard?.writeText(current.textContent); }
        return;
      }
      const next = t.querySelector('[data-r="' + move[0] + '"][data-c="' + move[1] + '"]');
      if (next) { event.preventDefault(); select(next); }
    });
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
  function reloadFrame() {
    if (view && !grid.hidden) { show(); return; }
    if (view && frameTarget) { frame.removeAttribute('src'); load(frameTarget, true); }
  }
  segContent.onclick = () => { if (view && view.mode !== 'content') { view.mode = 'content'; show(); } };
  segDiff.onclick = () => { if (view && view.mode !== 'diff' && meta.diff[view.id]) { view.mode = 'diff'; show(); } };
  function paintActions() {
    seg.hidden = !view || !meta.diff[view.id] || !fileById(view.id);
    exportButton.hidden = more.hidden = !view || !fileById(view.id);
  }
  function showGone() {
    body.hidden = true; gone.hidden = false;
    const close = el('button', 'op-export', '关闭这个标签'); close.type = 'button';
    close.onclick = () => view && closeTabs([view.id]);
    gone.replaceChildren(kindIcon('other'), el('p', '', '文件已删除'), close);
  }
  function showList(keepOrigin = false) {
    closeMenus();
    view = null; frameTarget = null; frame.removeAttribute('src'); tableToken++; grid.hidden = true; grid.replaceChildren();
    fileView.hidden = true; list.hidden = false;
    if (!keepOrigin) origin = null;
    drawTabs(); paintActions(); drawList();
  }
  // 返回画布 leaves the page; the open tab stays and comes back with the 成果 rail entry.
  function leave() {
    closeMenus();
    const focus = returnFocus; returnFocus = null;
    nav.show('home');
    if (focus?.isConnected) focus.focus();
  }
  function goBack() {
    if (view?.from === 'canvas') { leave(); return; }
    const id = view?.id;
    showList();
    (rows.querySelector('[data-id="' + CSS.escape(id || '') + '"] .op-open') || home).focus();
  }
  home.onclick = () => { if (view) showList(true); };
  toCanvas.onclick = leave;

  // ---- tabs --------------------------------------------------------------
  let closed = [], tabSeq = 0, drag = null, swallowClick = false, announceTimer = 0;
  const currentTab = () => strip.querySelector('[aria-selected="true"]');
  const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
  function announce(text) {
    clearTimeout(announceTimer); live.textContent = '';
    announceTimer = setTimeout(() => { live.textContent = text; }, 150);
  }
  function tabFor(id) {
    const item = el('div', 'op-tab'); item.setAttribute('role', 'none'); item.dataset.id = id;
    const tab = el('button', 'op-tab-main'); tab.type = 'button'; tab.setAttribute('role', 'tab'); tab.id = 'op-tab-' + (++tabSeq);
    tab.append(kindIcon(fileById(id)?.kind || 'other'), el('span', 'op-tab-label', nameOf(id)));
    tab.title = id;
    // Pointer-only affordance beside the tab (never inside it); keyboard users close with Delete or the context menu.
    const x = el('span', 'op-tab-close'); x.setAttribute('aria-hidden', 'true'); x.title = '关闭'; x.append(icon('x'));
    item.append(tab, x);
    return item;
  }
  function drawTabs() {
    const focused = strip.contains(document.activeElement) ? document.activeElement.closest('.op-tab')?.dataset.id : null;
    strip.replaceChildren(...meta.tabs.map(tabFor));
    paintSelection(); paintWriting();
    if (focused) strip.querySelector('[data-id="' + CSS.escape(focused) + '"] [role=tab]')?.focus({preventScroll: true});
  }
  function paintSelection() {
    home.setAttribute('aria-current', view ? 'false' : 'page');
    const tabs = [...strip.querySelectorAll('[role=tab]')];
    for (const tab of tabs) {
      const on = tab.parentElement.dataset.id === view?.id;
      tab.setAttribute('aria-selected', String(on));
      tab.toggleAttribute('focusgroupstart', on);
      if (!nativeGroup) tab.tabIndex = -1;
    }
    const selected = currentTab();
    if (!nativeGroup && tabs.length) (selected || tabs[0]).tabIndex = 0;
    if (selected) {
      body.setAttribute('aria-labelledby', selected.id);
      selected.parentElement.scrollIntoView({block: 'nearest', inline: 'nearest', container: 'nearest'});
    }
  }
  function paintWriting() {
    const now = running();
    for (const item of strip.children) {
      const id = item.dataset.id, f = fileById(id), src = meta.src[id]?.sessionId;
      const on = !!(now && f && f.mtime >= runStart && (!src || sessions.some(s => s.id === src && s.running)));
      item.toggleAttribute('data-writing', on);
      item.firstChild.ariaDescription = on ? '循迹正在写入' : '';
    }
  }
  function saveOrder() { meta.tabs = [...strip.children].map(item => item.dataset.id); saveMeta(); }
  const place = (item, ref) => strip.moveBefore ? strip.moveBefore(item, ref) : strip.insertBefore(item, ref);
  // FLIP: every tab travels from where it was to where it lands.
  function flip(mutate) {
    const items = [...strip.children], was = new Map(items.map(i => [i, i.getBoundingClientRect().left]));
    mutate();
    if (calm()) return;
    for (const i of items) {
      const dx = was.get(i) - i.getBoundingClientRect().left;
      if (Math.abs(dx) > .5) i.animate([{translate: dx + 'px 0'}, {translate: '0 0'}], {duration: 180, easing: 'cubic-bezier(.2,0,0,1)'});
    }
  }
  const where = item => '「' + nameOf(item.dataset.id) + '」移到第 ' + ([...strip.children].indexOf(item) + 1) + ' 个，共 ' + strip.children.length + ' 个';
  function shift(item, step) {
    const ref = step < 0 ? item.previousElementSibling : item.nextElementSibling?.nextElementSibling ?? null;
    if (step < 0 ? !ref : !item.nextElementSibling) return;
    const tab = item.firstChild, focused = document.activeElement === tab;
    flip(() => place(item, ref));
    if (focused && document.activeElement !== tab) tab.focus({preventScroll: true});
    item.scrollIntoView({block: 'nearest', inline: 'nearest', container: 'nearest'});
    saveOrder(); announce(where(item));
  }
  async function closeTabs(ids, {ask = ids.length > 1} = {}) {
    ids = ids.filter(id => meta.tabs.includes(id));
    if (!ids.length) return;
    if (ask) {
      const ok = await window.FundsFeedbackDialogs.confirm({title: '关闭 ' + ids.length + ' 个标签？', message: '只关闭标签，文件仍在「成果」里，可随时重新打开。', accept: '关闭', scope: caseContext()});
      if (!ok) return;
    }
    const hadFocus = strip.contains(document.activeElement) || fileView.contains(document.activeElement);
    const order = meta.tabs, at = view ? order.indexOf(view.id) : -1;
    meta.tabs = order.filter(id => !ids.includes(id));
    // Remember where each closed tab stood, so reopening puts it back in place.
    closed = [...ids.map(id => ({id, at: order.indexOf(id)})).reverse(), ...closed.filter(c => !ids.includes(c.id))].slice(0, 10);
    saveMeta();
    announce(ids.length > 1 ? '已关闭 ' + ids.length + ' 个标签' : '已关闭「' + nameOf(ids[0]) + '」');
    if (view && ids.includes(view.id)) {
      const next = order.slice(at + 1).find(id => meta.tabs.includes(id)) || order.slice(0, at).reverse().find(id => meta.tabs.includes(id));
      if (next) { openFile(next, {from: view.from, focusTab: hadFocus}); return; }
      showList(true);
    } else drawTabs();
    if (hadFocus) (currentTab() || home).focus({preventScroll: true});
  }
  function reopen() {
    while (closed.length) {
      const {id, at} = closed.shift();
      if (!fileById(id)) continue;
      if (!meta.tabs.includes(id)) meta.tabs.splice(Math.min(at, meta.tabs.length), 0, id);
      openFile(id, {from: view?.from || 'outputs'}); return true;
    }
    return false;
  }

  strip.addEventListener('click', event => {
    const item = event.target.closest('.op-tab');
    if (!item) return;
    if (swallowClick) { swallowClick = false; return; }
    if (event.target.closest('.op-tab-close')) { closeTabs([item.dataset.id]); return; }
    if (view?.id !== item.dataset.id) openFile(item.dataset.id, {from: view?.from || 'outputs'});
  });
  strip.addEventListener('mousedown', event => { if (event.button === 1) event.preventDefault(); });
  strip.addEventListener('auxclick', event => {
    const item = event.button === 1 && event.target.closest('.op-tab');
    if (item) { event.preventDefault(); closeTabs([item.dataset.id]); }
  });
  // A vertical wheel scrolls the row sideways.
  strip.addEventListener('wheel', event => {
    if (event.ctrlKey || Math.abs(event.deltaX) >= Math.abs(event.deltaY) || strip.scrollWidth <= strip.clientWidth) return;
    event.preventDefault(); strip.scrollLeft += event.deltaY;
  }, {passive: false});
  strip.addEventListener('keydown', event => {
    const tab = event.target.closest?.('[role=tab]');
    if (!tab) return;
    const item = tab.parentElement;
    if (event.key === 'Delete') { event.preventDefault(); closeTabs([item.dataset.id]); return; }
    if (event.key === 'ContextMenu' || (event.key === 'F10' && event.shiftKey)) {
      event.preventDefault(); const r = item.getBoundingClientRect(); openCtx(item, r.left, r.bottom + 4); return;
    }
    if ((event.ctrlKey || event.metaKey) && event.shiftKey && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
      event.preventDefault(); event.stopPropagation(); shift(item, event.key === 'ArrowLeft' ? -1 : 1); return;
    }
    if (nativeGroup || event.ctrlKey || event.metaKey || event.altKey) return;
    const tabs = [...strip.querySelectorAll('[role=tab]')], i = tabs.indexOf(tab);
    const next = tabs[{ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: tabs.length - 1}[event.key]];
    if (!next) return;
    event.preventDefault(); tab.tabIndex = -1; next.tabIndex = 0; next.focus();
  });
  page.addEventListener('keydown', event => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey || event.defaultPrevented) return;
    const key = event.key.toLowerCase();
    if (key === 'w' && !event.shiftKey && view) { event.preventDefault(); closeTabs([view.id]); }
    else if (key === 't' && event.shiftKey) { event.preventDefault(); reopen(); }
  });

  // Drag to reorder: the tab itself follows the pointer, the others stay, a line marks where it lands.
  function dropSpot(clientX) {
    const r = strip.getBoundingClientRect();
    const x = Math.min(Math.max(clientX, r.left), r.right) - r.left - strip.clientLeft + strip.scrollLeft;
    for (const i of strip.children) if (i !== drag.item && i.offsetLeft + i.offsetWidth / 2 > x) return i;
    return null;
  }
  function follow() {
    const d = drag;
    d.item.style.translate = (d.lastX - d.x + strip.scrollLeft - d.scroll) + 'px 0';
    d.spot = dropSpot(d.lastX);
    const still = d.spot === d.item.nextElementSibling || (d.spot === null && !d.item.nextElementSibling);
    if (still) { delete bar.dataset.drop; return; }
    const r = strip.getBoundingClientRect(), last = [...strip.children].filter(i => i !== d.item).pop();
    const x = d.spot ? d.spot.getBoundingClientRect().left - 2 : last.getBoundingClientRect().right + 2;
    bar.style.setProperty('--drop-x', Math.min(Math.max(x, r.left + 1), r.right - 1) + 'px');
    bar.style.setProperty('--drop-y', (r.top + (r.height - 24) / 2) + 'px');
    bar.dataset.drop = '';
  }
  function edgeScroll(time) {
    const d = drag;
    if (!d?.live) return;
    const dt = Math.min(48, time - (d.time ?? time)); d.time = time;
    const r = strip.getBoundingClientRect(), zone = Math.min(d.item.offsetWidth, r.width / 3);
    let v = 0;
    if (d.lastX < r.left + zone) v = -Math.min(2, (r.left + zone - d.lastX) / zone);
    else if (d.lastX > r.right - zone) v = Math.min(2, (d.lastX - (r.right - zone)) / zone);
    if (v) { const before = strip.scrollLeft; strip.scrollLeft += v * dt * .6; if (strip.scrollLeft !== before) follow(); }
    d.frame = requestAnimationFrame(edgeScroll);
  }
  function endDrag(commit) {
    const d = drag; drag = null;
    if (!d?.live) return;
    cancelAnimationFrame(d.frame);
    delete bar.dataset.drop; page.classList.remove('op-dragging'); d.item.classList.remove('op-lifted');
    if (d.tab.hasPointerCapture(d.pointer)) d.tab.releasePointerCapture(d.pointer);
    swallowClick = true;
    const moved = commit && d.spot !== undefined && d.spot !== d.item.nextElementSibling && !(d.spot === null && !d.item.nextElementSibling);
    flip(() => { d.item.style.translate = ''; if (moved) place(d.item, d.spot); });
    if (moved) { d.item.scrollIntoView({block: 'nearest', inline: 'nearest', container: 'nearest'}); saveOrder(); announce(where(d.item)); }
    else if (!commit) announce('已取消移动');
  }
  strip.addEventListener('pointerdown', event => {
    swallowClick = false;
    const tab = event.target.closest('[role=tab]');
    if (!tab || event.button !== 0 || drag || event.ctrlKey || event.metaKey || event.shiftKey) return;
    drag = {tab, item: tab.parentElement, pointer: event.pointerId, x: event.clientX, lastX: event.clientX, scroll: strip.scrollLeft, live: false};
  });
  document.addEventListener('pointermove', event => {
    const d = drag;
    if (!d || event.pointerId !== d.pointer) return;
    d.lastX = event.clientX;
    if (!d.live) {
      if (Math.abs(event.clientX - d.x) < 4) return;
      d.live = true; d.tab.setPointerCapture(d.pointer);
      page.classList.add('op-dragging'); d.item.classList.add('op-lifted');
      d.frame = requestAnimationFrame(edgeScroll);
    }
    follow();
  });
  document.addEventListener('pointerup', event => { if (drag && event.pointerId === drag.pointer) { if (drag.live) endDrag(true); else drag = null; } });
  document.addEventListener('pointercancel', event => { if (drag && event.pointerId === drag.pointer) { if (drag.live) endDrag(false); else drag = null; } });
  window.addEventListener('keydown', event => {
    if (event.key === 'Escape' && drag?.live) { event.preventDefault(); event.stopImmediatePropagation(); endDrag(false); }
  }, true);

  // Context menu (pointer or the menu key): a popover sharing .toolbar-menu's look.
  const ctx = el('div', 'toolbar-menu op-ctx'); ctx.id = 'outputsTabMenu'; ctx.setAttribute('role', 'menu'); ctx.setAttribute('aria-label', '标签操作');
  // Manual popover: on macOS the menu opens on the right button's press, and auto light-dismiss would close it on the release.
  ctx.popover = 'manual';
  document.body.append(ctx);
  let ctxFor = null;
  function openCtx(item, x, y) {
    ctxFor = item;
    if (ctx.matches(':popover-open')) ctx.hidePopover();
    const id = item.dataset.id, ids = meta.tabs, i = ids.indexOf(id);
    const act = (label, run, disabled = false) => {
      const b = el('button', 'toolbar-menu-item', label); b.type = 'button'; b.setAttribute('role', 'menuitem'); b.tabIndex = -1;
      if (disabled) b.setAttribute('aria-disabled', 'true');
      b.onclick = () => { if (disabled) return; ctx.hidePopover(); if (item.isConnected) item.firstChild.focus({preventScroll: true}); run(); };
      return b;
    };
    const line = () => { const s = el('div', 'toolbar-menu-separator'); s.setAttribute('role', 'separator'); return s; };
    ctx.replaceChildren(
      act('关闭', () => closeTabs([id])),
      act('关闭其他', () => closeTabs(ids.filter(x => x !== id)), ids.length < 2),
      act('关闭右侧全部', () => closeTabs(ids.slice(i + 1)), i === ids.length - 1),
      line(),
      act('向左移动', () => shift(item, -1), i === 0),
      act('向右移动', () => shift(item, 1), i === ids.length - 1),
      line(),
      act('重新打开关闭的标签', reopen, !closed.some(c => fileById(c.id))),
    );
    ctx.style.left = x + 'px'; ctx.style.top = y + 'px';
    ctx.showPopover();
    const box = ctx.getBoundingClientRect();
    ctx.style.left = Math.max(8, Math.min(x, innerWidth - box.width - 8)) + 'px';
    ctx.style.top = Math.max(8, Math.min(y, innerHeight - box.height - 8)) + 'px';
    ctx.querySelector('[role=menuitem]:not([aria-disabled])')?.focus();
  }
  strip.addEventListener('contextmenu', event => {
    const item = event.target.closest('.op-tab');
    if (!item) return;
    event.preventDefault();
    if (ctx.matches(':popover-open') && ctxFor === item) return;
    const keyboard = event.button !== 2 && !event.clientX && !event.clientY, r = item.getBoundingClientRect();
    openCtx(item, keyboard ? r.left : event.clientX, keyboard ? r.bottom + 4 : event.clientY);
  });
  ctx.addEventListener('keydown', event => {
    const items = [...ctx.querySelectorAll('[role=menuitem]:not([aria-disabled])')], i = items.indexOf(document.activeElement);
    const next = {ArrowDown: items[(i + 1) % items.length], ArrowUp: items[(i - 1 + items.length) % items.length], Home: items[0], End: items.at(-1)}[event.key];
    if (next) { event.preventDefault(); next.focus(); }
    else if (event.key === 'Tab' || event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); ctx.hidePopover(); }
  });
  document.addEventListener('pointerdown', event => { if (ctx.matches(':popover-open') && !ctx.contains(event.target)) ctx.hidePopover(); }, true);
  window.addEventListener('blur', () => { if (ctx.matches(':popover-open')) ctx.hidePopover(); });
  strip.addEventListener('scroll', () => { if (ctx.matches(':popover-open')) ctx.hidePopover(); });
  ctx.addEventListener('toggle', event => {
    if (event.newState === 'closed' && ctxFor?.isConnected && (ctx.contains(document.activeElement) || document.activeElement === document.body)) ctxFor.firstChild.focus({preventScroll: true});
  });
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
    meta.recent = meta.recent.filter(x => x !== id); meta.tabs = meta.tabs.filter(x => x !== id); saveMeta();
    if (view?.id === id) showList(true); else drawTabs();
    await refresh();
    rows.querySelector('.op-open')?.focus();
  }

  // ---- case binding ------------------------------------------------------
  function sync() {
    const next = String(caseContext().caseId || '');
    if (next === caseId) return;
    generation++; caseId = next; files = []; loaded = false; sessions = [];
    loadMeta(); closed = [];
    if (view) showList(); else drawTabs();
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
    refresh().then(paintActions);
  }
  function activity(list) {
    sync();
    const was = running();
    sessions = list;
    const now = running();
    if (now && !was) runStart = Date.now();
    clearInterval(pollTimer); pollTimer = 0;
    if (now) pollTimer = setInterval(refresh, 2000);
    if (was && !now) refresh().then(() => { if (view && fileById(view.id)?.mtime >= runStart - 1000) reloadFrame(); });
    paintWriting();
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
  sync(); paintActions();
  window.FundsAgentOutputs = Object.freeze({openTarget, produced, activity, sync, refresh});
})();
