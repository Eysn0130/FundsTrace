// Live Harness sessions for the confirmed panel. One official Harness client per
// case and canvas renders the conversation; this module keeps the FundsTrace
// chrome (sidebar, composer, avatar) in step with its public services.
const dock = () => window.parent.agentPreviewDock;

export function liveAvailable() {
  return window.parent !== window && Boolean(dock()?.harness);
}

const RUNTIME_REASONS = {
  tar_missing: '系统缺少解压组件', disk_full: '磁盘空间不足', verify_failed: '组件校验未通过',
  unpack_failed: '组件解包失败', path_too_long: '用户目录路径过长', data_unprotected: '案件数据未能设置访问保护', harness_start_failed: 'Agent 组件未能启动',
};

const unavailable = (error, otherwise) => 'Agent 暂不可用：' + (error?.advice ? error.advice + '，再重新打开应用。'
  : (RUNTIME_REASONS[error?.reason] || otherwise) + '。重新打开应用会再试一次。');

export function connectLive(avatar, invalidate, {sessions, createSession, onSessions, activate, onReady}) {
  const host = document.querySelector('#transcripts');
  const frame = document.createElement('iframe');
  frame.title = '循迹会话';
  frame.className = 'harness-live';
  host.append(frame);
  let embed = null, workspaceId = null, active = null, visible = true, state = null, epoch = 0, creating = 0;
  // The upstream composer inside the frame is the input; the panel keeps only the case/canvas row on top of it.
  let composerTop = null, composerMenu = false, composerHoles = [];
  // Cut the parts of the case/canvas row that an upstream menu covers, so the row stays put and the menu shows whole.
  const cutRow = () => {
    const row = document.querySelector('footer .scope');
    if (!row) return;
    const at = frame.getBoundingClientRect(), box = row.getBoundingClientRect();
    const cuts = composerHoles.map(([l, t, r, b]) => [l + at.left - box.left, t + at.top - box.top, r + at.left - box.left, b + at.top - box.top])
      .filter(([l, t, r, b]) => r > 0 && b > 0 && l < box.width && t < box.height);
    row.style.clipPath = cuts.length ? `path(evenodd, "M0 0H${box.width}V${box.height}H0Z${cuts.map(([l, t, r, b]) => `M${l} ${t}H${r}V${b}H${l}Z`).join('')}")` : '';
  };
  const syncComposer = () => {
    const on = composerTop != null && frame.style.visibility !== 'hidden';
    if (!on) window.FundsAgentUsage?.(null);
    document.documentElement.toggleAttribute('data-upstream-composer', on);
    document.documentElement.toggleAttribute('data-upstream-menu', on && composerMenu);
    if (on) document.querySelector('footer')?.style.setProperty('--upstream-top', composerTop + 'px');
    if (!on) composerHoles = [];
    cutRow();
  };
  window.FundsLiveReference = path => Boolean(embed?.reference(path));
  window.FundsLiveAnnotationTarget = () => {
    const id = active?.harnessId;
    if (!id || frame.style.visibility === 'hidden') return null;
    const draft = embed?.annotationDraft(id);
    return draft && {id, draft};
  };
  window.FundsLiveAnnotationsChanged = sender => {
    if (sender === frame.contentWindow) dock().annotationsChanged(window);
  };
  window.FundsLocateAnnotation = (sender,id) => sender === frame.contentWindow && dock().locateAnnotation(window,id);
  window.FundsComposerTop = (sender, top, menu = false, usage = null, holes = []) => {
    if (sender !== frame.contentWindow) return;
    composerTop = top; composerMenu = menu; composerHoles = Array.isArray(holes) ? holes.filter(hole => Array.isArray(hole) && hole.length === 4 && hole.every(Number.isFinite)) : [];
    syncComposer(); window.FundsAgentUsage?.(usage);
  };
  const known = new Map();
  let seen = new Set();
  // Another canvas's panel may claim a Session; re-read ownership when it does.
  window.addEventListener('storage', event => { if (event.key === mapKey && state) apply(state); });
  // Canvas ownership is FundsTrace metadata; Sessions without a mark belong to the first canvas.
  const mapKey = 'fundstrace.agent.canvas.' + dock().caseOf(window);
  const canvas = String(dock().canvasOf(window));
  const owners = () => { try { return JSON.parse(localStorage.getItem(mapKey)) || {}; } catch { return {}; } };
  const claim = id => { const map = owners(); map[id] = canvas; localStorage.setItem(mapKey, JSON.stringify(map)); };
  const removed = new Set();
  let removedKnown = false;
  const panel = window.frameElement;
  const caseId = panel.dataset.caseId;
  const connected = () => panel.isConnected && window.frameElement === panel && panel.contentDocument === document;
  const created = dock().caseOf(window).slice(caseId.length + 1);
  const queryChanged = () => { if (connected()) dock().queryChanged?.(window); };
  window.FundsQueryGeneration = (sender, id) => connected() && sender === frame.contentWindow
    ? dock().queryGeneration?.(window, id) : null;
  window.FundsLiveQuery = () => {
    const id = active?.harnessId;
    if (!id || !connected() || !embed || state?.current !== id || !state.state || removed.has(id)
        || !state.sessions.some(s => s.id === id && !s.archived && s.workspaceId === workspaceId)
        || (owners()[id] ?? '0') !== canvas) return null;
    return {path:new URL(frame.src).pathname, id, created};
  };
  window.addEventListener('pagehide', () => { window.FundsLiveQuery = null; queryChanged(); }, {once:true});
  async function readRemoved() {
    for (const id of await dock().removedLiveSessions(window)) removed.add(id);
    removedKnown = true;
    if (state) apply(state);
  }
  const historyChanged = event => {
    if (event.detail === caseId) void readRemoved().catch(() => {});
  };
  const owner = window.parent;
  owner.addEventListener('funds:history-workspace', historyChanged);
  window.addEventListener('pagehide', () => owner.removeEventListener('funds:history-workspace', historyChanged), {once:true});

  function rowFor(session) {
    const id = session.harnessId;
    const live = id && state?.current === id ? state.state : null;
    const listed = id ? state?.sessions.find(item => item.id === id) : null;
    const running = Boolean(live ? live.running : listed?.running);
    const activity = running ? (live?.activity || listed?.activity || {state: 'thinking', density: 3}) : null;
    const error = live?.error || null;
    return {epoch, turn: session.turns || 0, running, activity, available: Boolean(embed) && !running,
      phase: !embed ? 'lost' : running ? 'stream' : error ? 'failed' : session.finished ? 'done' : 'ready',
      queued: [], ending: null, version: ++session.rowVersion};
  }
  let switching = null;
  function apply(next) {
    if (!connected()) return;
    state = next;
    dock().activity?.(window, next.sessions.filter(item => item.workspaceId === workspaceId)
      .map(item => ({id: item.id, title: item.title || item.displayTitle || '', running: Boolean(item.running), updatedAt: item.updatedAt || 0})));
    // A Session upstream navigated to from this canvas (a branch, for instance) joins this canvas when it is new
    // since the last snapshot; while the panel itself is switching or creating, the panel's choice stands.
    // Retaining the previous Session while it opens also publishes its list.
    // Follow a real upstream change, not that old selection echoed back to us.
    const shown = !creating && active?.harnessId && next.current && next.current !== switching?.from
      && active.harnessId !== next.current ? next.current : null;
    if (shown && owners()[shown] == null && !seen.has(shown)) claim(shown);
    seen = new Set(next.sessions.map(item => item.id));
    const map = owners();
    const mine = next.sessions.filter(item => item.workspaceId === workspaceId && (map[item.id] ?? '0') === canvas &&
      !removed.has(item.id) && (!item.archived || removedKnown) &&
      !(item.blank && !item.title && !known.has(item.id) && ![...sessions.values()].some(s => s.harnessId === item.id)));
    for (const item of mine) {
      let session = [...sessions.values()].find(s => s.harnessId === item.id);
      if (!session) {
        // A Session this panel is creating is claimed when its id returns.
        if (creating) continue;
        const label = item.title || (item.blank ? '新会话' : item.displayTitle) || '新会话';
        session = createSession(label, label.slice(0, 4), 'live', item.id);
        session.harnessId = item.id;
      }
      known.set(item.id, session);
      session.harness = item;
      session.rowVersion ??= 0;
      if (!session.manuallyNamed || item.title) {
        session.name = item.title || (item.blank ? '新会话' : item.displayTitle) || session.name;
        session.short = session.name.slice(0, 4);
      }
      session.touched = item.updatedAt || session.touched;
      session.pinned = item.pinned;
      session.archived = item.archived;
      const wasRunning = session.botRow?.running;
      const row = rowFor(session);
      if (wasRunning && !row.running) {
        session.finished = true;
        session.turns = (session.turns || 0) + 1;
        if (session !== active) { session.unread = true; }
        row.phase = row.phase === 'failed' ? 'failed' : 'done';
      }
      const changed = session.botRow?.phase !== row.phase;
      session.botRow = row;
      session.botOnline = true;
      if (session === active && changed) avatar.state(row.phase, false, session.botBase);
    }
    for (const [id, session] of known) {
      if (!mine.some(item => item.id === id) && (session !== active || removed.has(id))) {
        if (sessions.get(session.id) === session) sessions.delete(session.id);
        known.delete(id);
      }
    }
    onSessions?.();
    const target = removed.has(active?.harnessId)
      ? [...sessions.values()].find(s => !s.archived && !removed.has(s.harnessId)) || createSession('新会话','新会话','new')
      : shown && [...sessions.values()].find(s => s.harnessId === shown);
    if (target && target !== active) activate?.(target);
    queryChanged();
    invalidate();
  }
  // The first composer can mount after a case switch while a workbench
  // control already owns focus. A late autofocus would also close a menu
  // portaled to the body. Guard only until the first controls appear.
  let bindingFocus;
  const releaseFocus = () => bindingFocus?.abort();
  const guardFocus = () => {
    const root = frame.contentDocument.documentElement;
    if (root.inert) return;
    bindingFocus = new AbortController();
    const { signal } = bindingFocus, owner = window.parent.document;
    const sync = () => {
      const focused = owner.activeElement;
      const outsideAgent = focused && focused !== owner.body && focused !== owner.documentElement
        && !focused.closest('#agentPreviewDock, #agentPreviewReopen');
      root.inert = !!(outsideAgent || owner.querySelector('#flowTableScroll:hover, #editorToolbar:hover, .toolbar-menu:hover'));
    };
    owner.addEventListener('focusin', sync, {signal});
    owner.addEventListener('pointerover', sync, {signal});
    window.addEventListener('pagehide', releaseFocus, {signal});
    // Let the first press reach its target. Merely crossing the frame should
    // still protect the table if the pointer comes back without a click.
    frame.contentWindow.addEventListener('pointerover', () => { root.inert = false; }, {capture:true, signal});
    frame.contentWindow.addEventListener('pointerdown', releaseFocus, {capture:true, signal});
    signal.addEventListener('abort', () => { root.inert = false; }, {once:true});
    sync();
  };
  const ready = (async () => {
    // First use of the installed app: the Harness may still be unpacking. Progress shows in place of the conversation;
    // a failure says why (no paths) and leaves the rest of the app working.
    const note = document.createElement('p');
    const label = document.createElement('span');
    note.append(label);
    note.className = 'harness-preparing ft-loading-mark'; note.setAttribute('role', 'status');
    // Claim this window's case at once, as before; the open itself waits for the tree (dock.harnessFor).
    const opening = dock().harness(window, document);
    opening.catch(() => {});
    try {
      await dock().runtimeReady?.(state => {
        if (!connected()) return;
        // Everything in place (done === total): the tree is being checked or the Harness started, which is starting.
        label.textContent = state.total && state.done >= state.total ? 'Agent 正在启动…'
          : state.total ? 'Agent 组件准备中… ' + Math.min(99, Math.floor(state.done * 100 / state.total)) + '%' : 'Agent 组件准备中…';
        if (!note.isConnected) host.append(note);
      });
    } catch (error) {
      if (!connected()) throw error;
      note.classList.remove('ft-loading-mark');
      note.textContent = unavailable(error, '组件未能准备好');
      if (!note.isConnected) host.append(note);
      throw error;
    }
    // The tree is ready; the case's Harness still starts (on a first start that can take a minute). Say so until the
    // conversation answers, and why if it does not.
    if (connected()) {
      label.textContent = 'Agent 正在启动…';
      if (!note.isConnected) host.append(note);
    }
    try {
    const path = await opening;
    if (!connected()) throw Error('Superseded');
    frame.src = path;
    await new Promise((resolve, reject) => {
      // A first start on a slow, scanned machine can take long to load the conversation page.
      const timer = setTimeout(() => reject(Error('Harness 会话未能启动')), 120000);
      const check = () => {
        const found = frame.contentDocument?.defaultView?.FundsHarnessEmbed;
        if (found) { clearTimeout(timer); resolve(found); return true; }
        return false;
      };
      frame.addEventListener('load', () => {
        if (check()) return;
        const view = frame.contentDocument?.defaultView;
        if (!view) {
          clearTimeout(timer);
          reject(Error('Harness 会话未能启动'));
          return;
        }
        view.addEventListener('fundstrace-embed-ready', check, {once: true});
      });
    }).then(found => { embed = found; });
    if (!connected() || frame.contentDocument?.defaultView?.FundsHarnessEmbed !== embed) throw Error('Superseded');
    frame.contentWindow.addEventListener('pagehide', () => { window.FundsLiveQuery = null; queryChanged(); }, {once:true});
    guardFocus();
    // A source link in a 知识库查证 answer opens the cited passage on the knowledge page, and a place in an original
    // that record on the canvas, only while this panel is still the frame of its case; the page checks the case
    // again. A frame made inert by guardFocus gets no click.
    frame.contentWindow.addEventListener('click', event => {
      if (!connected() || !visible || frame.style.visibility === 'hidden') return;
      window.parent.FundsKnowledgeLocate?.(caseId, event);
      window.parent.FundsRecordLocate?.(caseId, event);
    }, true);
    epoch++;
    workspaceId = await embed.workspace();
    if (!connected()) throw Error('Superseded');
    // Active chats can start immediately; archived rows wait for the case's removal markers.
    void readRemoved().catch(() => {});
    embed.subscribe(apply);
    dock().appearanceFor?.(embed);
    } catch (error) {
      if (!connected()) throw error;
      note.classList.remove('ft-loading-mark');
      note.textContent = unavailable(error, '会话未能启动');
      if (!note.isConnected) host.append(note);
      throw error;
    }
    note.remove();
    queueMicrotask(() => { if (connected()) onReady?.(); });
    return embed;
  })();
  let failed = false;
  ready.catch(error => {
    // A case change removes the old panel before cancelling its Host.
    // Its late rejection must never report failure to the new case.
    if (!connected()) return;
    failed = true; avatar.state('lost', true); invalidate();
    dock().startupReport?.('failed', error?.reason || 'session_failed');
  });
  // For the startup page: the active Session bound, then the conversation's own input showing.
  void ready.then(async () => {
    for (let i = 0; i < 600 && !active && connected(); i++) await new Promise(resolve => setTimeout(resolve, 100));
    if (!active || !connected()) return;
    const id = await sessionFor(active);
    if (!await embed.bound(id) || !connected()) return;
    dock().startupReport?.('session-bound');
    // A layout inset may already exist while the editor is inert. Check the
    // actual control in the bound Session, including a pending user decision.
    const deadline = performance.now() + 120000;
    while (connected() && frame.isConnected && performance.now() < deadline) {
      const main = frame.contentDocument?.querySelector('[data-conversation-variant=main]');
      if (main && main.dataset.conversationSession === active?.harnessId) {
        const controls = main.querySelectorAll('[data-composer-seat] [data-composer-input][contenteditable=true], ' +
          '[data-composer-seat] :is([data-approval-key],[data-question-key]) :is(button,input,textarea):enabled');
        const visibleControls = [...controls].filter(control => control.checkVisibility({visibilityProperty:true}));
        if (visibleControls.some(control => {
          const disabled = control.closest('[inert]');
          return !disabled || disabled === frame.contentDocument.documentElement;
        })) releaseFocus();
        // Where the window is too narrow to dock it, the Agent starts folded behind its edge tab: its
        // input is there and enabled, only not shown, and it takes input the moment it is opened.
        // (The focus guard may hold the frame inert meanwhile; that only keeps focus where the user is.)
        const folded = window.parent.document.getElementById('agentPreviewDock')?.hidden;
        if (folded ? [...controls].some(control => {
          const disabled = control.closest('[inert]');
          return !disabled || disabled === frame.contentDocument.documentElement;
        }) : visibleControls.some(control => !control.closest('[inert]'))) {
          dock().startupReport?.('input-ready');
          return;
        }
      }
      await new Promise(resolve => setTimeout(resolve, 100));
    }
  }).catch(() => {}).finally(releaseFocus);
  // The file area (files, browser, terminal, boards) works on a Session as upstream's right sidebar does: the case's
  // most recent one, or a new empty one in the case folder (nothing is sent; no model runs). Used before any chat.
  window.FundsLivePreviewSession = async () => {
    await ready;
    const mine = (state?.sessions || []).filter(item => item.workspaceId === workspaceId && !item.archived)
      .sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
    return mine[0]?.id || embed.start(workspaceId);
  };

  async function showSession(session) {
    const id = session.harnessId;
    const valid = () => connected() && active === session && session.harnessId === id;
    const request = switching = {from: state?.current};
    try {
      if (!await embed.open(id, valid) || !valid()) return false;
      frame.style.visibility = '';
      syncComposer();
      return true;
    } finally {
      if (switching === request) switching = null;
    }
  }

  async function sessionFor(session) {
    await ready;
    if (!connected()) throw Error('Superseded');
    if (session.harnessId) return session.harnessId;
    session.creating ??= (async () => {
      creating++;
      try {
        // Reuse this canvas's unsent blank Session before asking Harness for one, so reloads do not pile up blanks.
        const held = id => [...sessions.values()].some(other => other !== session && other.harnessId === id);
        const map = owners();
        const spare = state?.sessions.find(item => item.workspaceId === workspaceId && item.blank && !item.title && !item.archived
          && (map[item.id] ?? '0') === canvas && !held(item.id));
        // connectWorkspace can return another canvas's blank Session, including
        // its unsent draft. Mint a new one when this canvas has no spare.
        const id = spare ? spare.id : await embed.create(workspaceId);
        if (!connected()) throw Error('Superseded');
        claim(id);
        session.harnessId = id;
        if (session.manuallyNamed) await embed.rename(session.harnessId, session.name).catch(() => {});
      } finally { creating--; session.creating = null; }
      if (session === active) await showSession(session);
      return session.harnessId;
    })();
    return session.creating;
  }
  return {
    frame, ready,
    get embed() { return embed; },
    async blank() {
      await ready;
      return embed.start(workspaceId);
    },
    select(session) {
      active = session;
      queryChanged();
      queueMicrotask(() => { if (connected() && active === session) dock().annotationsChanged(window); });
      avatar.state(session.botRow?.phase || 'ready', true, session.botBase);
      // A panel session without a Harness Session yet shows the panel's own empty state.
      frame.style.visibility = session.harnessId && state?.current === session.harnessId ? '' : 'hidden';
      syncComposer();
      if (session.harnessId) void ready.then(() => {
        if (connected() && active === session) return showSession(session);
      }, () => { /* ready.catch reports startup failure once. */ }).catch(() => {
        if (connected() && active === session) { avatar.state('lost', true); invalidate(); }
      });
      // A new panel session gets its Harness Session at once, so even the first message uses the upstream composer.
      else void sessionFor(session).catch(() => {});
    },
    show(next) { visible = next; },
    online() { return Boolean(embed); },
    async snapshot(session, until) {
      if (!until) return rowFor(session);
      for (let i = 0; i < 100; i++) {
        const row = rowFor(session);
        if (until(row)) return row;
        await new Promise(resolve => setTimeout(resolve, 100));
      }
      throw Error('会话状态未变化');
    },
    async perform(session, action, intent = '', {text = '', claim = null} = {}) {
      if (!embed) return null;
      if (action === 'stop' ? session.stopPending : session.submitting) return null;
      // Opening a Session may span a redraw, a switch or creation of the
      // first Session. Only the binding at submission can lend tools.
      const submitted = session.harnessId;
      const generation = submitted && ['run', 'queue', 'steer'].includes(action)
        ? window.FundsQueryGeneration(frame.contentWindow, submitted) : null;
      if (action === 'stop') session.stopPending = true; else session.submitting = true;
      invalidate();
      try {
        const id = await sessionFor(session);
        if (session === active && !await showSession(session)) return null;
        session.finished = false;
        if (action === 'stop') return {ok: await embed.stop(id)};
        if (claim === 'goal' || claim === 'plan' || claim === 'feedback') {
          const line = ('/' + claim + ' ' + text).trim();
          return {ok: await embed.command(id, line)};
        }
        if (action === 'compact') return {ok: await embed.command(id, '/compact')};
        if (['run', 'queue', 'steer'].includes(action)) {
          if (text.startsWith('/')) return {ok: await embed.command(id, text)};
          return {ok: await embed.send(id, text, action === 'steer' ? 'steer' : 'queue', id === submitted ? generation : null)};
        }
        return null;
      } catch (error) {
        session.liveError = error.message;
        return null;
      } finally {
        if (action === 'stop') session.stopPending = false; else session.submitting = false;
        invalidate();
      }
    },
    // Text the panel kept while the conversation was starting goes into this conversation's own input. Everything
    // that waits comes first; then read() gives the text as it is now, it is written, and done() clears it, in one step.
    async prefill(session, read, done) {
      await ready;
      const id = await sessionFor(session);
      if (session === active && !await showSession(session)) return false;
      if (!await embed.bound(id)) return false;
      const text = read();
      if (!text.trim() || !embed.prefill(id, text)) return false;
      done(text);
      return true;
    },
    failed() { return failed; },
    async remove(session) {
      await ready;
      const id = session.harnessId;
      if (!id) return;
      // Capture authorization before changing upstream. Once confirmed, closing
      // the drawer does not redirect the marker to the next canvas or case.
      const save = await dock().prepareLiveRemoval(window, id);
      if (save) {
        const item = state?.sessions.find(row => row.id === id);
        if (!item || item.running) throw Error('会话状态已变化');
        if (!item.archived) await embed.archive(id, false);
        try { await save(); }
        catch (error) {
          if (!item.archived) {
            try { await embed.unarchive(id); }
            catch { throw Object.assign(Error('会话已归档，移除未完成，请在归档列表重试'), {code:'ARCHIVED_ONLY'}); }
          }
          throw error;
        }
      }
      removed.add(id);
      queryChanged();
    },
    async prepareArchiveList() { if (!removedKnown) await readRemoved(); },
    async rename(session, title) {
      await ready;
      // A blank panel session takes its title when Harness creates it.
      return session.harnessId ? embed.rename(session.harnessId, title) : title;
    },
    async archive(session, archived, stopActivity) {
      await ready;
      if (!session.harnessId) return;
      return archived ? embed.archive(session.harnessId, stopActivity) : embed.unarchive(session.harnessId);
    },
    // Upstream fork: the copy opens in the main view and the panel follows it into this canvas.
    async fork(session) {
      await ready;
      if (!session.harnessId) return;
      const id = await embed.fork(session.harnessId);
      if (!connected()) return;
      claim(id);
      await embed.open(id, () => connected() && active === session);
    },
    async pin(session, pinned) {
      await ready;
      const id = await sessionFor(session);
      return pinned ? embed.pin(id) : embed.unpin(id);
    },
    async models(session) { await ready; return embed.models(await sessionFor(session)); },
    async selectModel(session, selection) { await ready; return embed.selectModel(await sessionFor(session), selection); },
    async permissions(session) { await ready; return embed.permissions(session.harnessId); },
    async setPermission(session, preset) { await ready; return embed.setPermission(await sessionFor(session), preset); },
  };
}
