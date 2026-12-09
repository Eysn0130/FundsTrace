// Live Harness sessions for the confirmed panel. One official Harness client per
// case and canvas renders the conversation; this module keeps the FundsTrace
// chrome (sidebar, composer, avatar) in step with its public services.
const dock = () => window.parent.agentPreviewDock;

export function liveAvailable() {
  return window.parent !== window && Boolean(dock()?.harness);
}

export function connectLive(avatar, invalidate, {sessions, createSession, onSessions}) {
  const host = document.querySelector('#transcripts');
  const frame = document.createElement('iframe');
  frame.title = '循迹会话 · DeepSeek Harness';
  frame.className = 'harness-live';
  host.append(frame);
  let embed = null, workspaceId = null, active = null, visible = true, state = null, epoch = 0, creating = 0;
  const known = new Map();
  // Canvas ownership is FundsTrace metadata; Sessions without a mark belong to the first canvas.
  const mapKey = 'fundstrace.agent.canvas.' + dock().caseOf(window);
  const canvas = String(dock().canvasOf(window));
  const owners = () => { try { return JSON.parse(localStorage.getItem(mapKey)) || {}; } catch { return {}; } };
  const claim = id => { const map = owners(); map[id] = canvas; localStorage.setItem(mapKey, JSON.stringify(map)); };

  function rowFor(session) {
    const id = session.harnessId;
    const live = id && state?.current === id ? state.state : null;
    const listed = id ? state?.sessions.find(item => item.id === id) : null;
    const running = Boolean(live ? live.running : listed?.running);
    const error = live?.error || null;
    return {epoch, turn: session.turns || 0, running, available: Boolean(embed) && !running,
      phase: !embed ? 'lost' : running ? 'stream' : error ? 'failed' : session.finished ? 'done' : 'ready',
      queued: [], ending: null, version: ++session.rowVersion};
  }
  function apply(next) {
    state = next;
    dock().activity?.(window, next.sessions.filter(item => item.workspaceId === workspaceId)
      .map(item => ({id: item.id, title: item.title || item.displayTitle || '', running: Boolean(item.running), updatedAt: item.updatedAt || 0})));
    const map = owners();
    const mine = next.sessions.filter(item => item.workspaceId === workspaceId && (map[item.id] ?? '0') === canvas && !(item.blank && !item.title && !known.has(item.id) && ![...sessions.values()].some(s => s.harnessId === item.id)));
    for (const item of mine) {
      let session = [...sessions.values()].find(s => s.harnessId === item.id);
      if (!session) {
        // A Session this panel is creating is claimed when its id returns.
        if (creating) continue;
        session = createSession(item.displayTitle || '新会话', (item.displayTitle || '新会话').slice(0, 4), 'live', item.id);
        session.harnessId = item.id;
      }
      known.set(item.id, session);
      session.harness = item;
      session.rowVersion ??= 0;
      if (!session.manuallyNamed || item.title) {
        session.name = item.title || item.displayTitle || session.name;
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
      if (!mine.some(item => item.id === id) && sessions.get(session.id) === session && session !== active) { sessions.delete(session.id); known.delete(id); }
    }
    onSessions?.();
    invalidate();
  }
  const ready = (async () => {
    const path = await dock().harness(window);
    frame.src = path;
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(Error('Harness 会话未能启动')), 30000);
      const check = () => {
        const found = frame.contentWindow?.FundsHarnessEmbed;
        if (found) { clearTimeout(timer); resolve(found); return true; }
        return false;
      };
      frame.addEventListener('load', () => {
        if (check()) return;
        frame.contentWindow.addEventListener('fundstrace-embed-ready', check, {once: true});
      });
    }).then(found => { embed = found; });
    epoch++;
    workspaceId = await embed.workspace();
    embed.subscribe(apply);
    dock().appearanceFor?.(embed);
    return embed;
  })();
  ready.catch(() => { avatar.state('lost', true); invalidate(); });

  async function sessionFor(session) {
    await ready;
    if (session.harnessId) return session.harnessId;
    session.creating ??= (async () => {
      creating++;
      try {
        const id = await embed.start(workspaceId);
        claim(id);
        session.harnessId = id;
        if (session.manuallyNamed) await embed.rename(session.harnessId, session.name).catch(() => {});
      } finally { creating--; session.creating = null; }
      if (session === active) { frame.style.visibility = ''; embed.open(session.harnessId); }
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
      avatar.state(session.botRow?.phase || 'ready', true, session.botBase);
      // A panel session without a Harness Session yet shows the panel's own empty state.
      frame.style.visibility = session.harnessId ? '' : 'hidden';
      if (session.harnessId) void ready.then(() => embed.open(session.harnessId));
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
      if (action === 'stop') session.stopPending = true; else session.submitting = true;
      invalidate();
      try {
        const id = await sessionFor(session);
        if (session === active) embed.open(id);
        session.finished = false;
        if (action === 'stop') return {ok: await embed.stop(id)};
        if (claim === 'goal' || claim === 'plan' || claim === 'feedback') {
          const line = ('/' + claim + ' ' + text).trim();
          return {ok: await embed.command(id, line)};
        }
        if (action === 'compact') return {ok: await embed.command(id, '/compact')};
        if (['run', 'queue', 'steer'].includes(action)) {
          if (text.startsWith('/')) return {ok: await embed.command(id, text)};
          return {ok: await embed.send(id, text, action === 'steer' ? 'steer' : 'queue')};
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
