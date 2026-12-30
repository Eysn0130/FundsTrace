// 本案文件: the rail entry for the files the case's Agent turns wrote, and the
// left main area page that shows them. The page is upstream's desktop document
// area as is (tab strip, path row, previews, file tree, terminal); FundsTrace
// adds only the rail menu that sorts the case's files into categories the way
// upstream classifies them, the unread marks and the case binding.
(() => {
  'use strict';
  const dock = () => window.agentPreviewDock;
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const encodeSegment = part => encodeURIComponent(part).replace(/%3A/gi, ':');
  const fileAddress = (sessionId, id) => 'dsh-resource://file/session/' + encodeSegment(sessionId) + '/' + id.split('/').map(encodeSegment).join('/');
  const reviewAddress = d => 'dsh-resource://changes-review/session/' + encodeURIComponent(d.sessionId) + '/' + d.seq + '/' + d.turn;

  // Groups and their kinds follow upstream's file-type classification (the one its tab and tree icons use).
  // A group only groups; its kinds hold the files and are what can be pinned to the rail.
  const KINDS = {
    word: {name: 'Word', icon: 'word'}, excel: {name: 'Excel', icon: 'excel'}, ppt: {name: 'PowerPoint', icon: 'ppt'},
    pdf: {name: 'PDF', icon: 'pdf'}, image: {name: '图片', icon: 'image'},
    python: {name: 'Python', icon: 'python'}, code: {name: '其他代码', icon: 'code'}, web: {name: '网页', icon: 'html'},
    text: {name: '文本', icon: 'markdown'},
    browser: {name: '浏览器', page: 'browser', symbol: 'dsw-icon-globe-outline-regular'},
    terminal: {name: '终端', page: 'terminal', symbol: 'dsw-icon-code-outline-regular'},
    // 白板: JSON Canvas boards (.canvas). Upstream has no such type, so its glyph is drawn here in the unified 24x24 outline style.
    board: {name: '白板', svg: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="7.5" height="6" rx="1.5"/><rect x="13.5" y="14" width="7.5" height="6" rx="1.5"/><path d="M10.5 7h4a2.5 2.5 0 0 1 2.5 2.5V14"/></svg>'},
    files: {name: '全部文件', page: 'files', icon: 'folder'},
  };
  // 「···」 (design 第五版修订二): four groups, every item always shown. File kinds list the case's files on hover;
  // tools open directly (白板 lists its boards and starts a new one).
  // The user (12-10 04:21Z) keeps only 办公 and the tools here: PDF, images, code and the rest are opened from 全部文件,
  // where upstream shows each in its own viewer.
  const GROUPS = [
    {name: '办公', kinds: ['word', 'excel', 'ppt']},
    {name: '工具', kinds: ['browser', 'terminal', 'board', 'files']},
  ];
  const kindOf = (type, id) => /\.canvas$/i.test(id) ? 'board'
    : ['word', 'excel', 'ppt', 'pdf'].includes(type) ? type
    : type === 'image' || type === 'video' ? 'image'
    : type === 'python' ? 'python'
    : type === 'html' ? 'web'
    : type === 'markdown' || type === 'other' || type === 'json' || type === 'yaml' ? 'text' : 'code';
  const LISTED = 8, MAX_PINS = 4;

  // ---- state -------------------------------------------------------------
  let caseId = null, files = [], loaded = false, view = null, returnFocus = null;
  let sessions = [], runStart = 0, pollTimer = 0, refreshing = null, generation = 0;
  const metaKey = () => 'fundstrace.agent.outputs.' + (dock()?.caseKey?.(caseId) || caseId);
  const pinKey = 'fundstrace.agent.files.pins', prefKey = 'fund_case_file_pins';
  let meta = {};
  const loadMeta = () => {
    try { meta = JSON.parse(localStorage.getItem(metaKey())) || {}; } catch { meta = {}; }
    for (const key of ['unread', 'seen', 'src', 'diff', 'open']) meta[key] ||= {};
  };
  const saveMeta = () => localStorage.setItem(metaKey(), JSON.stringify(meta));
  // Pins are a global preference kept by the desktop's preference store (the web profile partition is not persistent).
  const store = window.FundsPreferences || null;
  let unsaved = null;
  const readPins = () => { if (unsaved) return unsaved; try { return JSON.parse((store ? store.getItem(prefKey) : localStorage.getItem(pinKey)) || '[]'); } catch { return []; } };
  const writePins = list => {
    try { if (store) store.setItem(prefKey, JSON.stringify(list)); else localStorage.setItem(pinKey, JSON.stringify(list)); unsaved = null; }
    catch { unsaved = list; window.FundsFeedback?.notify?.({scope: caseContext(), title: '置顶未能保存，只在本次使用中有效', severity: 'warning'}); }
  };
  const pins = () => { const p = readPins(); return Array.isArray(p) ? p.filter(k => KINDS[k]) : []; };
  const nameOf = id => id.split('/').pop();
  const fileById = id => files.find(f => f.id === id);
  const running = () => sessions.some(s => s.running);
  // The page's own case context (app.js), the same one its dialogs and notices check against.
  const caseContext = () => (typeof window.caseContext === 'function' ? window.caseContext() : {caseId: new URLSearchParams(location.search).get('case_id')});

  // Upstream's classifier and glyphs live in the embedded Harness client; any live conversation frame provides them.
  function harness() {
    for (const panel of document.querySelectorAll('#agentPreviewDock iframe')) {
      try {
        for (const live of panel.contentDocument?.querySelectorAll('iframe.harness-live') || []) if (live.contentWindow?.FundsFileTypes) return live.contentWindow.FundsFileTypes;
      } catch { /* Not ready. */ }
    }
    return null;
  }
  function categorize(list) {
    const types = harness();
    // Until the conversation frame offers upstream's classifier, fall back to the listing's coarse kind.
    const coarse = f => {
      const ext = f.name.split('.').pop().toLowerCase();
      return f.kind === 'spreadsheet' ? 'excel' : f.kind === 'image' ? 'image'
        : ({pdf: 'pdf', docx: 'word', doc: 'word', pptx: 'ppt', ppt: 'ppt', md: 'markdown', html: 'html', htm: 'html'})[ext] || 'other';
    };
    const found = types ? types.classify(list.map(f => f.name)) : list.map(coarse);
    return list.map((f, i) => ({...f, type: found[i], kind: kindOf(found[i], f.id)}));
  }
  const glyph = kind => { const g = harness()?.glyph(kind); const span = el('span', 'cf-glyph'); span.setAttribute('aria-hidden', 'true'); if (g) span.innerHTML = g; return span; };

  // Upstream's own outline icons are copied once into this page's sprite and drawn with <use>.
  const sprite = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  sprite.setAttribute('aria-hidden', 'true'); sprite.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden';
  document.body.append(sprite);
  function symbolIcon(id, cls = 'cf-glyph') {
    const span = el('span', cls); span.setAttribute('aria-hidden', 'true');
    if (!document.getElementById('ft-' + id)) {
      const markup = harness()?.icon(id);
      if (!markup) return span;
      sprite.insertAdjacentHTML('beforeend', markup.replace('id="' + id + '"', 'id="ft-' + id + '"'));
    }
    span.innerHTML = '<svg width="16" height="16"><use href="#ft-' + id + '"></use></svg>';
    return span;
  }

  function when(ms) {
    const d = new Date(ms), now = new Date(), pad = n => String(n).padStart(2, '0'), hm = pad(d.getHours()) + ':' + pad(d.getMinutes());
    const day = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    if (ms >= day) return hm;
    if (ms >= day - 864e5) return '昨天 ' + hm;
    return d.getFullYear() === now.getFullYear() ? (d.getMonth() + 1) + ' 月 ' + d.getDate() + ' 日' : d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
  }

  // ---- page: upstream's document area --------------------------------------
  const host = document.getElementById('appPageHost');
  const page = el('section'); page.id = 'outputsPage'; page.className = 'outputs-page'; page.setAttribute('aria-label', '本案文件');
  host.append(page);
  const body = el('div', 'op-body');
  const gone = el('div', 'op-gone'); gone.hidden = true;
  // Two upstream documents: the case's (its files, 白板, 文件夹) and the tools' (浏览器, 终端 on a workspace of no
  // case), which stays as it is when the case changes. Only the one in use shows.
  const caseFrame = el('iframe', 'op-frame'); caseFrame.title = '案件文件'; caseFrame.name = 'fundstrace-case-preview';
  const toolsFrame = el('iframe', 'op-frame op-tools'); toolsFrame.title = '浏览器与终端'; toolsFrame.hidden = true;
  const TOOL_TABS = new Set(['browser', 'terminal']);
  let frame = caseFrame;
  body.append(caseFrame, toolsFrame); page.append(body, gone);

  const opening = el('div', 'op-opening');
  const openingStatus = el('span', '', '循迹正在打开网页…');
  openingStatus.setAttribute('role', 'status');
  const cancelOpening = el('button', 'btn small', '取消切换');
  cancelOpening.type = 'button';
  opening.append(openingStatus, cancelOpening); page.append(opening);

  // A fresh preview document boots its own UI before the requested tab exists.
  // Keep that document laid out, but off screen readers and out of the paint.
  const loading = el('div', 'op-loading');
  const mark = el('div'), status = el('span');
  mark.setAttribute('role', 'status');
  mark.append(status);
  const back = el('button', 'btn small', '返回画布');
  back.type = 'button';
  back.onclick = leave;
  loading.append(mark, back);
  body.append(loading);
  let deadline;
  function preparing(next, tab) {
    clearTimeout(deadline);
    const pending = view;
    mark.className = 'ft-loading-mark';
    status.textContent = '循迹正在打开' + (KINDS[tab]?.name || '文件预览') + '…';
    deadline = setTimeout(() => {
      if (pending !== view) return;
      if (page.hasAttribute('data-opening-browser')) unavailable('browser');
      else if (nav.page === 'outputs' && frame === next && !next.hasAttribute('data-presented')) {
        frameTarget = null;
        view = null;
        mark.className = '';
        status.textContent = '打开时间过长，请返回后重试。';
        next.removeAttribute('src');
      }
    }, 90000);
  }

  let previousFile, cancelPrewarm;
  function finishOpening(ready = false) {
    clearTimeout(deadline);
    if (!ready && page.hasAttribute('data-opening-browser')) {
      // Invalidate a pending path lookup and any late ready message. A warm
      // tools document may hold other tabs, so leave it mounted.
      loads++;
      frameTarget = null;
      view = null;
      if (!toolsFrame.hasAttribute('data-presented')) toolsFrame.removeAttribute('src');
    }
    if (previousFile) {
      if (ready) presentFrame(toolsFrame);
      else { view = previousFile.view; frameTarget = previousFile.target; toolsFrame.hidden = true; }
    }
    previousFile = null;
    page.removeAttribute('data-opening-browser'); body.inert = false; toolsFrame.inert = false;
  }
  cancelOpening.onclick = () => {
    finishOpening();
    if (nav.page === 'outputs') frame.focus();
    else { returnFocus?.focus(); returnFocus = null; }
  };
  const nav = window.FundsAppNavigation;
  nav.registerPage('outputs', {element: page, shown(active) { finishOpening(); if (!active) { closeMenu(); fullScreen(false); } else { sync(); queueMicrotask(updateAnnotations); } paintDot(); }});

  // ---- rail entries ------------------------------------------------------
  const rail = document.getElementById('appRail');
  const railSep = el('div', 'op-rail-sep'); railSep.setAttribute('aria-hidden', 'true');
  const railButton = el('button', 'op-rail'); railButton.type = 'button'; railButton.dataset.navPage = 'outputs';
  railButton.setAttribute('aria-label', '更多'); railButton.title = '更多'; railButton.setAttribute('aria-haspopup', 'menu');
  railButton.setAttribute('aria-expanded', 'false');
  let pinButtons = [];
  const ICONS = '/__agent/ui/navigation/art/icons.svg';
  const navIcon = (id, cls = '') => '<svg class="' + cls + '" width="16" height="16" aria-hidden="true"><use href="' + ICONS + '#' + id + '"></use></svg>';
  function paintRailIcon() {
    // The rail shows an outline glyph and fades to its solid twin while active; 「···」 is the same glyph in both.
    const glyph = el('span', 'app-rail-glyph'); glyph.innerHTML = navIcon('i-more') + navIcon('i-more', 'app-rail-solid');
    railButton.replaceChildren(glyph, el('span', 'op-dot'));
    railButton.lastChild.hidden = true;
  }
  paintRailIcon();
  const placeRail = () => {
    const search = rail.querySelector('button[aria-label="全局搜索"]');
    const anchor = search ? search.nextSibling : rail.querySelector('.rail-spacer');
    rail.insertBefore(railSep, anchor);
    for (const b of pinButtons) rail.insertBefore(b, anchor);
    rail.insertBefore(railButton, anchor);
  };
  placeRail();
  // The global search entry mounts from a module that may load after this one.
  new MutationObserver(() => { const s = rail.querySelector('button[aria-label="全局搜索"]'); if (s && s.nextSibling !== railSep) placeRail(); })
    .observe(rail, {childList: true});
  function kindIcon(key) {
    const k = KINDS[key];
    if (k.svg) { const span = el('span', 'cf-glyph'); span.setAttribute('aria-hidden', 'true'); span.innerHTML = k.svg; return span; }
    return k.icon ? glyph(k.icon) : symbolIcon(k.symbol);
  }
  // Pinned kinds are rail buttons of their own, right after 本案文件, in pin order; drag one to reorder.
  function drawPins() {
    for (const b of pinButtons) b.remove();
    pinButtons = pins().map(key => {
      const k = KINDS[key];
      const b = el('button', 'op-rail cf-pin'); b.type = 'button'; b.dataset.kind = key;
      b.setAttribute('aria-label', k.name); b.title = k.name;
      if (!k.page) { b.setAttribute('aria-haspopup', 'menu'); b.setAttribute('aria-expanded', 'false'); }
      const g = kindIcon(key); g.className = 'app-rail-glyph'; b.append(g);
      b.onclick = () => { if (swallow) { swallow = false; return; } k.page ? openPage(k.page, b) : toggleList(b, key); };
      b.addEventListener('pointerdown', event => startDrag(event, b));
      return b;
    });
    // Pinned items sit right above 「···」, in pin order.
    for (const b of pinButtons) railButton.before(b);
  }
  let drag = null, swallow = false;
  function startDrag(event, button) {
    if (event.button !== 0) return;
    drag = {button, y: event.clientY, live: false, pointer: event.pointerId};
  }
  document.addEventListener('pointermove', event => {
    if (!drag || event.pointerId !== drag.pointer) return;
    if (!drag.live) { if (Math.abs(event.clientY - drag.y) < 4) return; drag.live = true; drag.button.setPointerCapture(drag.pointer); drag.button.classList.add('cf-dragging'); }
    const over = pinButtons.find(b => b !== drag.button && event.clientY > b.getBoundingClientRect().top && event.clientY < b.getBoundingClientRect().bottom);
    if (!over) return;
    const list = pins(), from = list.indexOf(drag.button.dataset.kind), to = list.indexOf(over.dataset.kind);
    list.splice(to, 0, list.splice(from, 1)[0]);
    writePins(list);
    if (to > from) over.after(drag.button); else over.before(drag.button);
    pinButtons = list.map(key => pinButtons.find(b => b.dataset.kind === key));
  });
  const endDrag = event => {
    if (!drag || event.pointerId !== drag.pointer) return;
    if (drag.live) { swallow = true; drag.button.classList.remove('cf-dragging'); if (drag.button.hasPointerCapture(drag.pointer)) drag.button.releasePointerCapture(drag.pointer); }
    drag = null;
  };
  document.addEventListener('pointerup', endDrag);
  document.addEventListener('pointercancel', endDrag);

  // ---- 本案文件 menu: groups → kinds; hovering a kind shows its files beside it ----
  const menu = el('div', 'cf-menu'); menu.id = 'caseFilesMenu'; menu.popover = 'auto';
  const tree = el('div', 'cf-tree'); tree.setAttribute('role', 'tree'); tree.setAttribute('aria-label', '本案文件');
  menu.append(tree); document.body.append(menu);
  const list = el('div', 'cf-menu cf-files'); list.id = 'caseFilesList'; list.popover = 'auto';
  list.setAttribute('role', 'menu'); document.body.append(list);
  let menuFor = null, listFor = null, listKind = null, listTimer = 0;
  const byKind = () => {
    const all = categorize(files).sort((a, b) => b.mtime - a.mtime), out = {};
    for (const f of all) (out[f.kind] ||= []).push(f);
    return out;
  };

  function place(pop, anchor, beside = true) {
    const r = anchor.getBoundingClientRect();
    pop.style.left = Math.min(innerWidth - pop.offsetWidth - 8, beside ? r.right + 4 : r.left) + 'px';
    pop.style.top = Math.max(8, Math.min(r.top, innerHeight - pop.offsetHeight - 16)) + 'px';
  }
  function toggleMenu(button) {
    if (menu.matches(':popover-open') && menuFor === button) { menu.hidePopover(); return; }
    closeMenu();
    menuFor = button;
    sync(); refresh(); draw();
    menu.showPopover({source: button});
    place(menu, button);
    button.setAttribute('aria-expanded', 'true');
    tree.querySelector('[role=treeitem]')?.focus();
  }
  function closeList() { closeActions(); clearTimeout(listTimer); if (list.matches(':popover-open')) list.hidePopover(); listFor?.removeAttribute('data-listing'); listFor = listKind = null; }
  function closeMenu() { closeList(); if (menu.matches(':popover-open')) menu.hidePopover(); }
  menu.addEventListener('toggle', event => {
    if (event.newState !== 'closed') return;
    closeList();
    menuFor?.setAttribute('aria-expanded', 'false');
    if (menu.contains(document.activeElement) || document.activeElement === document.body) menuFor?.focus();
  });
  // 「···」 opens on hover (150 ms) and closes 300 ms after the pointer leaves it and the menus; a click keeps it open.
  let fixed = false, hoverTimer = 0;
  const overMenus = () => [railButton, menu, list, actions].some(node => node.matches(':hover'));
  railButton.onclick = () => {
    if (menu.matches(':popover-open') && menuFor === railButton && !fixed) { fixed = true; return; }
    fixed = !(menu.matches(':popover-open') && menuFor === railButton);
    toggleMenu(railButton);
  };
  railButton.addEventListener('pointerenter', () => {
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(() => { if (!menu.matches(':popover-open')) { fixed = false; toggleMenu(railButton); } }, 150);
  });
  const leaveMenus = () => {
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(() => { if (!fixed && menuFor === railButton && !overMenus()) closeMenu(); }, 300);
  };
  for (const node of [railButton, menu, list]) node.addEventListener('pointerleave', leaveMenus);
  railButton.addEventListener('keydown', event => { if (event.key === 'ArrowDown') { event.preventDefault(); fixed = true; if (!menu.matches(':popover-open')) toggleMenu(railButton); } });
  // Clicks inside an iframe never reach this document: close the menus when focus leaves the window.
  // (A frame taking focus by itself, such as the conversation loading, does not close a menu the pointer is on.)
  window.addEventListener('blur', () => { if (!overMenus()) closeMenu(); });
  document.addEventListener('pointerdown', event => {
    if (list.matches(':popover-open') && !list.contains(event.target) && !menu.contains(event.target) && !actions.contains(event.target) && !event.target.closest?.('.cf-pin')) closeList();
  }, true);

  function row(label, {level, icon, count, expandedState, unread, pin, role = 'treeitem', onOpen} = {}) {
    const item = el('div', 'cf-row'); item.setAttribute('role', role); item.tabIndex = -1;
    if (level) item.setAttribute('aria-level', String(level));
    if (expandedState !== undefined) item.setAttribute('aria-expanded', String(expandedState));
    if (icon) item.append(icon);
    item.append(el('span', 'cf-label', label));
    if (unread) { const d = el('span', 'cf-unread'); d.setAttribute('aria-label', '新文件'); item.append(d); }
    if (count != null) item.append(el('span', 'cf-count', String(count)));
    if (pin) item.append(pin);
    item.addEventListener('click', event => { if (!event.target.closest('.cf-pin-toggle')) onOpen?.(item); });
    item.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); onOpen?.(item); } });
    return item;
  }
  function pinToggle(key) {
    const now = pins(), on = now.includes(key), full = !on && now.length >= MAX_PINS;
    const b = el('button', 'cf-pin-toggle'); b.type = 'button'; b.tabIndex = -1;
    // The same pin glyphs as the conversation list: i-pin to pin, i-pinned while pinned, i-unpin on hover.
    b.innerHTML = on ? navIcon('i-pinned', 'cf-pin-on') + navIcon('i-unpin', 'cf-pin-off') : navIcon('i-pin', 'cf-pin-add');
    b.setAttribute('aria-pressed', String(on));
    if (full) b.setAttribute('aria-disabled', 'true');
    b.setAttribute('aria-label', (on ? '取消置顶「' : '置顶「') + KINDS[key].name + '」到导航栏');
    b.title = full ? '最多置顶 ' + MAX_PINS + ' 个' : on ? '取消置顶' : '置顶到导航栏';
    b.onclick = event => {
      event.stopPropagation();
      if (full) return;
      const next = pins().filter(k => k !== key);
      if (!on) next.push(key);
      writePins(next);
      drawPins(); draw();
    };
    return b;
  }
  function draw() {
    const focused = tree.contains(document.activeElement) ? document.activeElement.querySelector?.('.cf-label')?.textContent : null;
    const listing = listFor && tree.contains(listFor) ? listFor.dataset.kind : null;
    const groups = byKind(), items = [];
    const kindRow = key => {
      const k = KINDS[key];
      if (k.page) {
        const r = row(k.name, {level: 2, icon: kindIcon(key), pin: pinToggle(key), onOpen: () => openPage(k.page, menuFor)});
        r.dataset.kind = key; r.addEventListener('pointerenter', closeList);
        return r;
      }
      const members = groups[key] || [];
      const r = row(k.name, {level: 2, icon: kindIcon(key), count: members.length || null, unread: members.some(f => meta.unread[f.id]), pin: pinToggle(key),
        onOpen: item => showList(item, key)});
      r.dataset.kind = key; r.setAttribute('aria-haspopup', 'menu');
      r.addEventListener('pointerenter', () => { clearTimeout(listTimer); listTimer = setTimeout(() => showList(r, key, false), 120); });
      r.addEventListener('pointerleave', () => clearTimeout(listTimer));
      return r;
    };
    for (const g of GROUPS) {
      const head = el('div', 'cf-group', g.name); head.setAttribute('role', 'presentation');
      items.push(head, ...g.kinds.map(kindRow));
    }
    tree.replaceChildren(...items);
    const first = tree.querySelector('[role=treeitem]'); if (first) first.tabIndex = 0;
    // Upstream's file-type glyphs come from the conversation frame once it is ready: draw again then.
    if (!harness()) { clearTimeout(draw.retry); draw.retry = setTimeout(() => { if (menu.matches(':popover-open')) draw(); }, 800); }
    // A refresh redraws the rows: keep the focused row and the row whose files are shown.
    if (listing) { const again = tree.querySelector('[data-kind="' + listing + '"]'); if (again) { listFor = again; again.setAttribute('data-listing', ''); } else closeList(); }
    if (focused) { const row = [...tree.querySelectorAll('[role=treeitem]')].find(r => r.querySelector('.cf-label')?.textContent === focused); if (row) { first && (first.tabIndex = -1); row.tabIndex = 0; row.focus(); } }
  }
  // The second layer: this kind's files, newest first; the last row opens upstream's file tab for the rest.
  function showList(anchor, key, focus = true, force = false) {
    if (!force && listFor === anchor && list.matches(':popover-open')) { if (focus) list.querySelector('[role=menuitem]')?.focus(); return; }
    closeList();
    const members = byKind()[key] || [];
    const items = members.slice(0, LISTED).map(f => {
      const r = row(nameOf(f.id), {role: 'menuitem', icon: glyph(f.type), unread: !!meta.unread[f.id], onOpen: () => openFile(f.id, {focus: menuFor || anchor})});
      r.title = f.id; r.dataset.id = f.id; r.setAttribute('aria-haspopup', 'menu');
      r.insertBefore(el('span', 'cf-when', when(f.mtime)), r.querySelector('.cf-unread') || null);
      const more = el('button', 'cf-more'); more.type = 'button'; more.tabIndex = -1;
      more.setAttribute('aria-label', nameOf(f.id) + ' 更多操作'); more.title = '更多操作';
      more.innerHTML = navIcon('i-more');
      more.addEventListener('click', event => { event.stopPropagation(); const b = more.getBoundingClientRect(); openActions(r, f, b.left, b.bottom + 4); });
      r.append(more);
      // Opened after the button is released: the release would otherwise light-dismiss the new menu (macOS opens on press).
      r.addEventListener('contextmenu', event => {
        event.preventDefault();
        const show = () => openActions(r, f, event.clientX, event.clientY);
        if (event.buttons) window.addEventListener('pointerup', () => setTimeout(show), {once: true}); else show();
      });
      r.addEventListener('keydown', event => {
        if (event.key === 'ContextMenu' || (event.key === 'F10' && event.shiftKey)) { event.preventDefault(); const b = r.getBoundingClientRect(); openActions(r, f, b.left + 24, b.bottom); }
      });
      return r;
    });
    if (key === 'board') items.push(row('新建白板', {role: 'menuitem', icon: kindIcon('board'), onOpen: () => newBoard(menuFor || anchor)}));
    if (members.length > LISTED || (!members.length && key !== 'board')) items.push(row(members.length ? '在「文件」中查看全部' : !caseContext().caseId ? '打开一个案件后显示它的文件' : '当前案件还没有' + KINDS[key].name + '文件', {role: 'menuitem', onOpen: () => openPage('files', menuFor || anchor)}));
    list.setAttribute('aria-label', KINDS[key].name);
    list.replaceChildren(...items);
    listFor = anchor; listKind = key; anchor.setAttribute('data-listing', '');
    list.showPopover({source: anchor});
    place(list, anchor);
    if (focus) list.querySelector('[role=menuitem]')?.focus();
  }
  // File row actions (design §1 correction): rename, show in folder, open in another app, move to trash.
  // Files an Agent turn is still writing cannot be renamed or trashed.
  const actions = el('div', 'cf-menu cf-actions'); actions.id = 'caseFilesActions'; actions.popover = 'auto';
  actions.setAttribute('role', 'menu'); document.body.append(actions);
  let actionsFor = null;
  const writing = f => running() && f.mtime >= runStart && (!meta.src[f.id]?.sessionId || sessions.some(s => s.id === meta.src[f.id].sessionId && s.running));
  async function newBoard(focus) {
    const created = await fileAction('create', {name: '白板'});
    if (!created?.id) { window.FundsFeedback?.notify?.({scope: caseContext(), title: '未能新建白板', severity: 'warning'}); return; }
    await refresh(true);
    openFile(created.id, {focus});
  }
  async function fileAction(action, payload) {
    const response = await fetch('/__agent/outputs/' + action, {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(payload)}).catch(() => null);
    return response?.ok ? response.json() : null;
  }
  function closeActions() { if (actions.matches(':popover-open')) actions.hidePopover(); }
  function editingFile(id) {
    return caseFrame.contentDocument?.defaultView?.FundsEditingFiles?.().some(path=>workspaceFile(path)?.id===id);
  }
  function openActions(item, f, x, y) {
    closeActions(); actionsFor = item;
    const busy = editingFile(f.id) || writing(fileById(f.id) || f);
    // guarded: rename and trash are refused at click time too if a turn started writing the file meanwhile.
    const act = (label, run, disabled = false, hint = '', guarded = false) => {
      const b = el('button', 'cf-row', label); b.type = 'button'; b.setAttribute('role', 'menuitem'); b.tabIndex = -1;
      if (disabled) { b.setAttribute('aria-disabled', 'true'); b.title = hint; }
      b.onclick = () => {
      if (disabled) return;
      if (guarded && (editingFile(f.id) || writing(fileById(f.id) || f))) { window.FundsFeedback?.notify?.({scope: caseContext(), title: hint, severity: 'info'}); closeActions(); return; }
      closeActions(); run();
    };
      return b;
    };
    const hint = editingFile(f.id) ? '请先完成文件编辑或版本选择' : '循迹正在写这个文件，写完后再操作';
    actions.replaceChildren(
      act('重命名', () => rename(item, f), busy, hint, true),
      act('在文件夹中显示', () => fileAction('reveal', {id: f.id})),
      act('用其他应用打开', async () => { const r = await fileAction('open', {id: f.id}); if (!r?.done) window.FundsFeedback?.notify?.({scope: caseContext(), title: '未能打开这个文件', severity: 'warning'}); }),
      act('移到回收站', () => trash(f), busy, hint, true),
    );
    actions.lastChild.classList.add('cf-danger');
    actions.showPopover({source: item});
    actions.style.left = Math.max(8, Math.min(x, innerWidth - actions.offsetWidth - 8)) + 'px';
    actions.style.top = Math.max(8, Math.min(y, innerHeight - actions.offsetHeight - 8)) + 'px';
    actions.querySelector('[role=menuitem]:not([aria-disabled])')?.focus();
  }
  actions.addEventListener('keydown', event => {
    const rows = [...actions.querySelectorAll('[role=menuitem]:not([aria-disabled])')], i = rows.indexOf(document.activeElement);
    const go = r => { if (r) { event.preventDefault(); r.focus(); } };
    if (event.key === 'ArrowDown') go(rows[(i + 1) % rows.length]);
    else if (event.key === 'ArrowUp') go(rows[(i - 1 + rows.length) % rows.length]);
    else if (event.key === 'Escape' || event.key === 'Tab') { event.preventDefault(); event.stopPropagation(); closeActions(); actionsFor?.focus(); }
  });
  document.addEventListener('pointerdown', event => { if (actions.matches(':popover-open') && !actions.contains(event.target)) closeActions(); }, true);
  function rename(item, f) {
    const stamp=generation;
    const label = item.querySelector('.cf-label'), input = el('input', 'cf-rename');
    input.value = nameOf(f.id); input.setAttribute('aria-label', '新文件名');
    label.replaceWith(input); input.focus();
    const dot = input.value.lastIndexOf('.'); input.setSelectionRange(0, dot > 0 ? dot : input.value.length);
    let done = false;
    const finish = async commit => {
      if (done) return; done = true;
      const name = input.value.trim();
      if (!commit || !name || name === nameOf(f.id) || stamp!==generation || editingFile(f.id) || writing(f)) { input.replaceWith(label); item.focus(); return; }
      const result = await fileAction('rename', {id: f.id, name});
      if (stamp!==generation) return;
      if (!result?.id) { window.FundsFeedback?.notify?.({scope: caseContext(), title: '未能重命名：名称无效或已被占用', severity: 'warning'}); input.replaceWith(label); item.focus(); return; }
      for (const key of ['unread', 'seen', 'src', 'diff']) if (meta[key][f.id] !== undefined) { meta[key][result.id] = meta[key][f.id]; delete meta[key][f.id]; }
      saveMeta(); await refresh(true); relist();
    };
    input.addEventListener('keydown', event => {
      event.stopPropagation();
      if (event.key === 'Enter') { event.preventDefault(); finish(true); }
      else if (event.key === 'Escape') { event.preventDefault(); finish(false); }
    });
    input.addEventListener('click', event => event.stopPropagation());
    input.addEventListener('blur', () => finish(true));
  }
  async function trash(f) {
    const stamp=generation;
    const ok = await window.FundsFeedbackDialogs.confirm({title: '把「' + nameOf(f.id) + '」移到回收站？', message: '文件会移到系统回收站，需要时可以从那里恢复。不影响案件数据、原件和对话记录。', accept: '移到回收站', danger: true, scope: caseContext()});
    if (!ok || stamp!==generation || editingFile(f.id) || writing(f)) return;
    const result = await fileAction('trash', {id: f.id});
    if (stamp!==generation) return;
    if (!result?.trashed) { window.FundsFeedback?.notify?.({scope: caseContext(), title: '未能移到回收站', severity: 'warning'}); return; }
    for (const key of ['unread', 'seen', 'src', 'diff']) delete meta[key][f.id];
    saveMeta();
    // An open upstream tab for this file closes with it.
    const sessionId = sessionFor(f.id);
    if (sessionId) caseFrame.contentWindow?.postMessage({type: 'fundstrace-preview:close', path: f.id, sessionId}, location.origin);
    await refresh(true); relist();
  }

  // Redraw the open file list after a change, anchored to its (possibly redrawn) row or rail button.
  function relist() {
    if (!listKind) return;
    // The open list keeps its own anchor (a rail pin or a menu row); a redrawn menu row replaces it only while the menu is open.
    const key = listKind, inMenu = menu.matches(':popover-open') && tree.querySelector('[data-kind="' + key + '"]');
    const anchor = inMenu || (listFor?.isConnected ? listFor : pinButtons.find(b => b.dataset.kind === key));
    if (anchor?.isConnected) showList(anchor, key, true, true); else closeList();
  }
  // A pinned kind on the rail opens its list on its own.
  function toggleList(button, key) {
    if (listFor === button) { closeList(); button.setAttribute('aria-expanded', 'false'); return; }
    closeMenu(); sync(); refresh();
    showList(button, key);
    button.setAttribute('aria-expanded', 'true');
  }
  list.addEventListener('toggle', event => {
    if (event.newState !== 'closed') return;
    document.querySelectorAll('.cf-pin[aria-expanded=true]').forEach(b => b.setAttribute('aria-expanded', 'false'));
    listFor?.removeAttribute('data-listing'); listFor = listKind = null;
  });
  tree.addEventListener('keydown', event => {
    const rows = [...tree.querySelectorAll('[role=treeitem]')], i = rows.indexOf(document.activeElement);
    if (i < 0) return;
    const current = rows[i];
    const move = target => { if (!target) return; event.preventDefault(); closeList(); current.tabIndex = -1; target.tabIndex = 0; target.focus(); };
    if (event.key === 'ArrowDown') move(rows[i + 1]);
    else if (event.key === 'ArrowUp') move(rows[i - 1]);
    else if (event.key === 'Home') move(rows[0]);
    else if (event.key === 'End') move(rows.at(-1));
    else if (event.key === 'ArrowRight') {
      event.preventDefault();
      if (current.getAttribute('aria-expanded') === 'false') current.click();
      else if (current.dataset.kind) showList(current, current.dataset.kind);
    } else if (event.key === 'ArrowLeft') {
      if (current.getAttribute('aria-expanded') === 'true') { event.preventDefault(); current.click(); }
      else if (current.getAttribute('aria-level') === '2') move(rows.slice(0, i).reverse().find(r => r.getAttribute('aria-level') === '1'));
    }
  });
  list.addEventListener('keydown', event => {
    const rows = [...list.querySelectorAll('[role=menuitem]')], i = rows.indexOf(document.activeElement);
    const go = r => { if (r) { event.preventDefault(); r.focus(); } };
    if (event.key === 'ArrowDown') go(rows[(i + 1) % rows.length]);
    else if (event.key === 'ArrowUp') go(rows[(i - 1 + rows.length) % rows.length]);
    else if (event.key === 'ArrowLeft' || event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); const back = listFor; closeList(); back?.focus(); }
  });

  // ---- file view ---------------------------------------------------------
  // Mounting a preview client can announce a newer blank session. The file
  // strip still belongs to its current case session, not that new timestamp.
  let fileSession = null;
  async function currentListing() {
    const stamp = generation;
    if (!loaded) await refresh();
    return !!caseId && stamp === generation && String(caseContext().caseId || '') === caseId;
  }
  function sessionFor(id) {
    const src = id && meta.src[id]?.sessionId;
    if (src && sessions.some(s => s.id === src)) return src;
    if (fileSession && sessions.some(s => s.id === fileSession)) return fileSession;
    return [...sessions].sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))[0]?.id || src || null;
  }
  function enter(focus) {
    closeMenu();
    if (nav.page !== 'outputs') { returnFocus = focus || document.activeElement; nav.show('outputs'); }
  }
  // The standard document tab accepts absolute session file addresses.
  // Resolve only the original File during the user's Open gesture. Never
  // search by basename, import it into the case or put a path in the URL.
  function openTransfer(file, focus) {
    if (nav.page !== 'transfer' || !(file instanceof File)) return false;
    const path = window.fundsTransfer?.previewPath?.(file);
    if (!path || path.slice(path.lastIndexOf('/')+1)!==file.name) return false;
    sync();
    openFile(path,{from:'transfer',focus});
    return true;
  }
  // Keep the marker off the URL and local to the host that received the
  // selected path. It grants no file access and never resolves a new path.
  const transferCSVs = new WeakMap();
  function isTransferCSV(doc, address) {
    return transferCSVs.get(doc)?.has(address) === true;
  }
  function currentTransfer(owner) {
    if (owner?.from !== 'transfer' || view !== owner || nav.page !== 'outputs') return false;
    const context = caseContext();
    return generation === owner.hostGeneration && caseId === owner.caseId &&
      String(context.caseId || '') === owner.caseId && context.generation === owner.caseGeneration;
  }
  function transferAddress(sender, request, sessionId) {
    if (!currentTransfer(view) || request !== view.request || loads !== request ||
        frame !== (view.caseId ? caseFrame : toolsFrame) || sender !== frame.contentWindow ||
        !sessionId || !frameTarget?.transfer ||
        (frameTarget.sessionId && frameTarget.sessionId !== sessionId)) return null;
    const address = fileAddress(sessionId,view.id);
    if (/\.csv$/i.test(view.id)) {
      const doc=frame.contentDocument;
      if (doc) {
        const candidates=transferCSVs.get(doc) || new Set();
        candidates.add(address);
        if (candidates.size > 40) candidates.delete(candidates.values().next().value);
        transferCSVs.set(doc,candidates);
      }
    }
    return address;
  }
  async function openFile(id, {from = 'canvas', focus = null, mode = 'content'} = {}) {
    finishOpening();
    if (from !== 'transfer' && !loaded && !await currentListing()) return;
    view = {id, from, mode: mode === 'diff' && meta.diff[id] ? 'diff' : 'content'};
    if (from === 'transfer') {
      view.caseId = caseId;
      view.hostGeneration = generation;
      view.caseGeneration = caseContext().generation;
    }
    enter(focus);
    if (from !== 'transfer') { delete meta.unread[id]; saveMeta(); paintDot(); }
    show();
  }
  function openPage(tab, focus = null, extra = {}) {
    finishOpening();
    if (tab === 'browser' && extra.url && (nav.page === 'home' || (nav.page === 'outputs' && frame === caseFrame))) {
      closeMenu();
      if (nav.page === 'home') returnFocus = focus || document.activeElement;
      else previousFile = {view, target: frameTarget};
      page.setAttribute('data-opening-browser', '');
      body.inert = nav.page === 'home'; toolsFrame.inert = true;
    } else enter(focus);
    view = {tab, from: 'canvas', ...extra};
    show();
  }
  async function show() {
    if (!view) return;
    cancelPrewarm?.();
    const shown = view, d = view.id && meta.diff[view.id];
    const next = TOOL_TABS.has(view.tab) ? toolsFrame : caseFrame;
    if (!page.hasAttribute('data-opening-browser')) presentFrame(next);
    if (page.hasAttribute('data-opening-browser') || !next.hasAttribute('data-presented')) preparing(next, view.tab);
    if (TOOL_TABS.has(view.tab)) {
      body.hidden = false; gone.hidden = true;
      load({tab: view.tab, ...(view.url ? {url: view.url} : {}), back: '返回画布'});
      return;
    }
    let sessionId = view.sessionId || (view.mode === 'diff' ? d.sessionId : sessionFor(view.id));
    // Like upstream: the file area opens on the case's latest Session, or a new empty one, without any chat first.
    if (!sessionId && (caseId || shown.from !== 'transfer')) sessionId = await dock().previewSession?.().catch(() => null);
    if (view !== shown) return;
    if (shown.from === 'transfer') {
      if (!currentTransfer(shown)) return;
      // The selected host can start its own session. A cold case must
      // never put its file in the persistent browser / terminal host.
      if (!shown.caseId) sessionId = null;
      if (sessionId) fileSession = sessionId;
      body.hidden = false; gone.hidden = true;
      load({transfer:true,sessionId,back:'返回画布'});
      return;
    }
    if (!sessionId) { body.hidden = true; gone.hidden = false; gone.replaceChildren(el('p', '', '案件对话还没准备好，请稍后再试。')); return; }
    body.hidden = false; gone.hidden = true;
    fileSession = sessionId;
    const target = view.tab ? {tab: view.tab, sessionId, ...(view.url ? {url: view.url} : {})}
      : view.mode === 'diff' ? {address: reviewAddress(d), sessionId, params: {index: d.index}} : {address: fileAddress(sessionId, view.id), sessionId};
    // Upstream's own collapse button is 返回 and names where it goes.
    target.back = '返回画布';
    load(target);
  }
  let frameTarget = null, loads = 0;
  function presentFrame(next) {
    if (frame !== next) fullScreen(false);
    frame = next;
    caseFrame.hidden = next !== caseFrame; toolsFrame.hidden = next !== toolsFrame;
  }
  async function load(target) {
    // The latest request wins even if an earlier one is still waiting for the path.
    frameTarget = target;
    const n = ++loads;
    const owner = target.transfer ? view : null;
    if (target.transfer) {
      if (!currentTransfer(owner)) return;
      owner.request = n;
    }
    const tools = TOOL_TABS.has(target.tab) || (target.transfer && !owner.caseId);
    let path;
    try { path = await (tools ? dock().toolsPath?.() : dock().harnessPath?.()); }
    catch { path = null; }
    if (!view || frameTarget !== target || loads !== n || (owner && !currentTransfer(owner))) return;
    if (!path) {
      if (nav.page === 'outputs' || page.hasAttribute('data-opening-browser')) unavailable(target.tab);
      return;
    }
    const nextFrame = tools ? toolsFrame : caseFrame;
    if (previousFile && tools) toolsFrame.hidden = false;
    else presentFrame(nextFrame);
    // A fresh number each time, so choosing the same file again still reaches the frame (the tab strip may have moved on).
    const hash = '#ft-preview=' + encodeURIComponent(JSON.stringify({...target, n}));
    // Only a live Harness document takes a new target by its hash; an empty one (a cancelled load) is loaded afresh.
    let live = false;
    try { live = Boolean(nextFrame.contentDocument?.body?.childElementCount); } catch { live = false; }
    if (live && nextFrame.getAttribute('src')?.startsWith(path)) { nextFrame.contentWindow.location.hash = hash; return; }
    nextFrame.removeAttribute('data-presented');
    preparing(nextFrame, target.tab);
    nextFrame.src = path + hash;
    // A load cancelled under way (the page moving the frame while it switches) leaves an empty document behind the
    // same src: give it one more start.
    const started = loads;
    setTimeout(() => {
      let empty = false;
      try { empty = nextFrame.contentWindow?.location.href === 'about:blank'; } catch { empty = false; }
      if (empty && loads === started && frameTarget === target && view && (!owner || currentTransfer(owner))) { nextFrame.removeAttribute('src'); nextFrame.src = path + hash; }
    }, 1500);
  }
  // Mount only the current case's empty preview shell, never a Session,
  // tab, document, URL or terminal. The ordinary open still owns its cover
  // until the requested tab is actually laid out (data-presented).
  function prewarm(path) {
    if (!window.FundsAgentStartup?.prewarm || !caseId || !page.hidden || view || cancelPrewarm
        || caseFrame.hasAttribute('src') || !/^\/__agent\/[0-9a-f-]{36}\/$/.test(path)) return false;
    const src = path + '#ft-preview=%7B%7D';
    return new Promise(resolve => {
      const listeners = new AbortController();
      const finish = ready => {
        if (cancelPrewarm !== cancel) return;
        cancelPrewarm = null;
        clearTimeout(timer);
        listeners.abort();
        page.classList.remove('op-prewarm');
        caseFrame.inert = false;
        if (!ready && caseFrame.getAttribute('src') === src) caseFrame.removeAttribute('src');
        resolve(ready);
      };
      const cancel = cancelPrewarm = () => finish(false);
      const timer = setTimeout(cancel, 60000);
      page.classList.add('op-prewarm');
      caseFrame.inert = true;
      caseFrame.addEventListener('load', () => {
        try {
          const target = caseFrame.contentWindow;
          if (target.location.href === 'about:blank') return;
          if (target.location.href !== location.origin + src) { cancel(); return; }
          if (target.FundsHarnessEmbed) finish(true);
          else target.addEventListener('fundstrace-embed-ready', () => finish(true), {once:true, signal:listeners.signal});
        } catch { cancel(); }
      }, {signal:listeners.signal});
      caseFrame.src = src;
    });
  }
  // Upstream's full screen fills the window content area here: the Agent panel steps aside and comes back after.
  let foldedForFull = false;
  function fullScreen(on) {
    frame.toggleAttribute('data-ft-fullscreen', on);
    const dockHidden = document.getElementById('agentPreviewDock')?.hidden;
    if (on && !dockHidden) { foldedForFull = true; window.FundsAgentPanel?.toggle(); }
    else if (!on && foldedForFull) { foldedForFull = false; if (dockHidden) window.FundsAgentPanel?.toggle(); }
  }
  // Reopening Agent through its own control also exits the window-wide preview.
  window.addEventListener('resize', () => {
    if (frame.hasAttribute('data-ft-fullscreen') && !document.getElementById('agentPreviewDock')?.hidden) {
      frame.removeAttribute('data-ft-fullscreen');
      foldedForFull = false;
    }
  });
  // 返回 leaves the page; upstream keeps the open tabs for the next visit.
  function leave() {
    if (!frame.hasAttribute('data-presented')) {
      loads++;
      view = frameTarget = null;
      frame.removeAttribute('src');
    }
    closeMenu();
    fullScreen(false);
    const focus = returnFocus; returnFocus = null;
    nav.show('home');
    if (focus?.isConnected) focus.focus();
  }
  // The tools document survives a case switch. Its selected page and the intended
  // conversation must both still match when the user accepts a selection.
  const annotationPages = new WeakMap();
  let pendingLocate = null;
  function workspaceFile(path) {
    if (!path) return null;
    const exact = fileById(path);
    if (exact) return exact;
    const normalized = path.replaceAll('\\','/');
    if (!/^(?:\/|[A-Z]:\/)/i.test(normalized)) return null;
    const matches = files.filter(file => normalized.endsWith('/workspace/'+file.id));
    return matches.length === 1 ? matches[0] : null;
  }
  function missingSource() {
    window.FundsFeedback?.notify?.({scope:caseContext(), title:'原位置已变化，请重新选择。草稿中保留了原摘录。', severity:'info'});
  }
  function locateAnnotation(context,item) {
    pendingLocate = null;
    const source = item.source.kind === 'web' ? toolsFrame : caseFrame;
    const annotationPage = annotationPages.get(source);
    // A retained browser tab belongs to the tools host. Reuse its actual
    // document; the display URL intentionally omits its query and fragment.
    if (source === toolsFrame && annotationPage?.kind === item.source.kind && annotationPage.resource === item.source.resource
        && (nav.page !== 'outputs' || frame !== source)) {
      finishOpening();
      view = {tab:'browser', from:'canvas'};
      presentFrame(source);
      enter();
      updateAnnotations();
    }
    if (nav.page === 'outputs' && annotationPage && !frame.hidden &&
        frame === source && item.source.kind === annotationPage.kind && item.source.resource === annotationPage.resource) {
      frame.contentWindow.postMessage({type:'fundstrace-preview:annotation-reveal',context,id:item.id},location.origin);
      return true;
    }
    if (item.source.kind === 'file') {
      const match = /^dsh-resource:\/\/file\/session\/(session-[\da-f-]+)\/(.+)$/i.exec(item.source.resource);
      let path;
      try { if (match) path = decodeURIComponent(match[2]); } catch { /* Invalid stored address. */ }
      const file = workspaceFile(path);
      if (file && sessions.some(s => s.id === match[1])) {
        pendingLocate = {context,id:item.id,resource:item.source.resource};
        view = {id:file.id,from:'canvas',mode:'content',sessionId:match[1]};
        enter(); load({address:item.source.resource,sessionId:match[1],back:'返回画布'});
        return true;
      }
      window.FundsFeedback?.notify?.({scope:caseContext(),title:'请重新打开引用的文件，再定位选区',severity:'info'});
      return false;
    }
    window.FundsFeedback?.notify?.({scope:caseContext(),title:'请切回引用的网页，再定位所选元素',severity:'info'});
    return false;
  }
  function updateAnnotations() {
    const annotationPage = annotationPages.get(frame);
    if (!annotationPage || nav.page !== 'outputs' || frame.hidden) return;
    const {kind,resource} = annotationPage;
    const target = dock().annotationTarget();
    const draft = target?.draft.items() || [];
    const nextNumber = Math.max(0,...draft.map(item=>item.number))+1;
    const items = draft.filter(item => item.source.kind === kind && item.source.resource === resource);
    frame.contentWindow.postMessage({type:'fundstrace-preview:annotations',kind,resource,
      context:target?.context || '',items,nextNumber,atLimit:draft.length>=64},location.origin);
    if (pendingLocate && pendingLocate.context !== target?.context) pendingLocate = null;
    if (pendingLocate?.resource === resource && items.some(item => item.id === pendingLocate.id)) {
      frame.contentWindow.postMessage({type:'fundstrace-preview:annotation-reveal',...pendingLocate},location.origin);
      pendingLocate = null;
    }
  }
  window.addEventListener('funds:annotations-changed',updateAnnotations);
  window.addEventListener('funds:feedback-binding',updateAnnotations);
  function unavailable(tab) {
    if (!page.hasAttribute('data-opening-browser') && !frame.hasAttribute('data-presented')) {
      mark.className = '';
      status.textContent = '暂时无法打开，请返回后重试。';
      frame.removeAttribute('src');
    }
    finishOpening();
    window.FundsFeedback?.notify?.({scope: caseContext(), title: (KINDS[tab]?.name || '这个工具') + '暂不可用', severity: 'warning'});
  }
  window.addEventListener('message', event => {
    if (event.origin !== location.origin) return;
    const data = event.data;
    if (data?.type === 'fundstrace-preview:annotations-request') {
      const sender = [caseFrame,toolsFrame].find(f => f.contentWindow === event.source);
      if (!sender || !['web','file'].includes(data.kind) || typeof data.resource !== 'string') return;
      annotationPages.set(sender,{kind:data.kind,resource:data.resource});
      updateAnnotations();
      return;
    }
    if (page.hasAttribute('data-opening-browser') && event.source === toolsFrame.contentWindow && event.data?.n === loads) {
      if (event.data.type === 'fundstrace-preview:browser-ready' && event.data.url === frameTarget?.url) {
        finishOpening(true);
        queueMicrotask(updateAnnotations);
        if (nav.page !== 'outputs') nav.show('outputs');
      }
      else if (event.data.type === 'fundstrace-preview:unavailable') unavailable('browser');
      return;
    }
    if (nav.page !== 'outputs' || event.source !== frame.contentWindow) return;
    if (data?.type === 'fundstrace-preview:annotation-missed') {
      const target = dock().annotationTarget();
      if (target && target.context === data.context && target.draft.items().some(item => item.id === data.id)) missingSource();
      return;
    }
    const annotationPage = annotationPages.get(frame);
    if (data?.type === 'fundstrace-preview:annotate' || data?.type === 'fundstrace-preview:annotation-change') {
      const target = dock().annotationTarget();
      if (!target || target.context !== data.context || frame.hidden || !annotationPage) {
        updateAnnotations(); return;
      }
      let ok = false;
      if (data.type === 'fundstrace-preview:annotate' &&
          data.source?.kind === annotationPage.kind && data.source.resource === annotationPage.resource &&
          ['comment','quote'].includes(data.action)) {
        const shown = dock().annotationTarget(true);
        const image = (frame === caseFrame && data.source.kind === 'file') ||
          (frame === toolsFrame && data.source.kind === 'web') ? data.image : null;
        ok = shown?.context === data.context && shown.draft.add(data.source,data.comment || '',data.action === 'quote',image);
      } else if (data.type === 'fundstrace-preview:annotation-change' &&
          target.draft.items().some(item => item.id === data.id && item.source.resource === annotationPage.resource && item.source.kind === annotationPage.kind)) {
        if ((data.action==='edit' && typeof data.comment==='string') || data.action==='delete') {
          ok = target.draft.change(data.id,data.previous,data.action==='delete' ? null : data.comment);
        }
      }
      if (data.request) {
        const stale = !ok && data.type === 'fundstrace-preview:annotation-change' &&
          !target.draft.items().some(item=>item.id===data.id && item.comment===data.previous);
        frame.contentWindow.postMessage({type:'fundstrace-preview:annotation-result',request:data.request,context:target.context,ok,stale},location.origin);
      }
      if (!ok && !data.request) window.FundsFeedback?.notify?.({scope:caseContext(),title:'当前会话无法添加或打开这条注释',severity:'warning'});
      return;
    }
    if (event.data?.type === 'fundstrace-preview:escape') leave();
    // A board's web card: the page opens in the window's 浏览器.
    else if (event.data?.type === 'fundstrace-preview:browser' && /^https?:\/\//i.test(String(event.data.url))) openPage('browser', null, {url: String(event.data.url)});
    else if (event.data?.type === 'fundstrace-preview:toggle-fullscreen') fullScreen(!frame.hasAttribute('data-ft-fullscreen'));
    else if (data?.type === 'fundstrace-preview:unavailable' && data.n === loads) unavailable(data.tab);
  });

  // ---- data --------------------------------------------------------------
  let dirty = false;
  // A change made while a request is in flight asks for one more listing afterwards (the earlier one predates it).
  async function refresh(changed = false) {
    if (changed && refreshing) { dirty = true; await refreshing; return refreshing; }
    const want = caseId, stamp = generation;
    if (!want) return;
    if (refreshing) return refreshing;
    refreshing = (async () => {
      try {
        // The gateway's file list belongs to the window's bound case Host.
        // A case switch can retire it while the new Host is still starting.
        if (window.FundsAgentWorkbench) {
          const path = await dock().harnessPath();
          if (!path || want !== caseId || stamp !== generation) return;
        }
        const response = await fetch('/__agent/outputs/list', {cache: 'no-store'});
        if (!response.ok) throw Error();
        const next = await response.json();
        if (want !== caseId || stamp !== generation) return;
        const firstLook = !meta.initialized;
        for (const f of next) {
          if (meta.seen[f.id] === undefined && !firstLook) meta.unread[f.id] = true;
          meta.seen[f.id] = f.mtime;
        }
        for (const key of ['unread', 'seen', 'src', 'diff']) for (const id of Object.keys(meta[key])) if (!next.some(f => f.id === id)) delete meta[key][id];
        meta.initialized = true; saveMeta();
        files = next; loaded = true;
        // Open documents follow the upstream per-tab resource version.
        // A listing refresh must not navigate the whole preview or steal focus.
        paintDot();
        if (menu.matches(':popover-open')) draw();
      } catch { if (stamp === generation) loaded = true; }
      finally {
        if (stamp === generation) {
          refreshing = null;
          if (dirty) { dirty = false; refresh(); }
        }
      }
    })();
    return refreshing;
  }
  function paintDot() {
    const dot = railButton.querySelector('.op-dot');
    if (dot) dot.hidden = !Object.keys(meta.unread || {}).length;
  }

  // ---- case binding ------------------------------------------------------
  function sync() {
    const next = String(caseContext().caseId || '');
    if (next === caseId) return;
    cancelPrewarm?.();
    finishOpening();
    generation++; refreshing = null; dirty = false; caseId = next; files = []; loaded = false; sessions = []; fileSession = null;
    // A new case closes the old case's file area: its upstream tabs belong to that case's Sessions.
    pendingLocate = null;
    annotationPages.delete(caseFrame);
    caseFrame.removeAttribute('data-presented');
    caseFrame.removeAttribute('src');
    // 浏览器 and 终端 are not the case's: they stay open; anything of the old case closes.
    if (!TOOL_TABS.has(view?.tab)) {
      view = null; frameTarget = null;
      if (nav.page === 'outputs') nav.show('home');
    }
    loadMeta(); paintDot(); closeMenu();
    if (caseId) refresh();
  }
  window.addEventListener('funds:feedback-binding', () => { sync(); });
  // Case deletion: forget its file marks so no file names linger in this profile.
  window.addEventListener('funds:case-deleted', event => {
    const key = event.detail?.caseKey;
    if (key) { localStorage.removeItem('fundstrace.agent.outputs.' + key); localStorage.removeItem('fundstrace.agent.files.open.' + key); }
  });

  // ---- reports from the conversation -------------------------------------
  function produced(report) {
    sync();
    for (const file of report.files) {
      meta.src[file.path] = {sessionId: report.sessionId, title: report.title || ''};
      meta.diff[file.path] = {sessionId: report.sessionId, seq: report.seq, turn: report.turn, index: file.index};
    }
    saveMeta();
    refresh(true);
  }
  // The case folder is the project folder: files anyone puts there (the Agent, the user, another program) show up
  // while 「···」 or the file area is in view, not only when a turn reports them.
  setInterval(() => {
    if (document.visibilityState !== 'visible' || !caseId) return;
    if (menu.matches(':popover-open') || list.matches(':popover-open') || page.classList.contains('is-active') || !page.hidden) void refresh(true);
  }, 3000);
  function activity(list) {
    sync();
    const was = running();
    sessions = list;
    const now = running();
    if (now && !was) runStart = Date.now();
    clearInterval(pollTimer); pollTimer = 0;
    if (now) pollTimer = setInterval(refresh, 2000);
    if (was && !now) void refresh(true);
    // The glyphs come from the live conversation frame; draw them once it is there.
    if (!railButton.querySelector('use')) { paintRailIcon(); paintDot(); drawPins(); }
  }
  // A conversation card: the file or comparison opens here, remembering it came from the canvas.
  async function openTarget(target, focus) {
    // A link the conversation opens in the browser tab (only public http(s) addresses are passed on).
    if (target.tab === 'browser') {
      const url = typeof target.url === 'string' && /^https?:\/\//i.test(target.url) && target.url.length <= 2048 ? target.url : undefined;
      openPage('browser', focus, {sessionId: target.sessionId, ...(url ? {url} : {})});
      return;
    }
    sync();
    if (!loaded && !await currentListing()) return;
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
      id = workspaceFile(path)?.id || null;
      if (!id && path) id = path.split('/').pop();
    }
    if (!id) { window.FundsFeedback?.notify?.({scope: caseContext(), title: '未找到这个文件', severity: 'warning'}); return; }
    openFile(id, {from: 'canvas', focus, mode});
  }

  sync(); drawPins();
  async function confirmFileClose() {
    const preview=caseFrame.contentDocument?.defaultView;
    if (!preview?.FundsPendingFileVersion?.()) return true;
    return await preview.FundsConfirmFileClose();
  }
  window.FundsAgentOutputs = Object.freeze({confirmFileClose,openTransfer,transferAddress,isTransferCSV,openTarget, produced, activity, sync, refresh, locateAnnotation, prewarm});
})();
