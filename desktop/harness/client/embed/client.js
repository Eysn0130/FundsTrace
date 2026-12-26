// FundsTrace embeds the official Harness conversation view in its own Agent panel.
// The panel (same origin, parent frame) keeps the confirmed chrome: sidebar,
// composer, model and access choosers, avatar and case/canvas scope. This plugin
// hides the upstream chrome through public slots and exposes public client
// services (sessions, workspaces, model directories, permission presets,
// theme, locale) to that panel. Messages, Markdown, streaming events, tool,
// approval, question, subagent and job views stay upstream.
const ACTIVITY_LABELS = {
  thinking: '循迹思考中', searching: '循迹检索查证中', solving: '循迹深度研判中',
  composing: '循迹整理回复中', waiting: '循迹等待确认',
};
// Whether a tab's address names the file at `relative` in the case's working folder. A tab holds the address it was
// opened with: relative to that folder, or the Host's absolute one, which is …/session/<id>/ followed by the absolute
// path with forward slashes (a POSIX path keeps its leading slash; a Windows one starts at its drive letter). The
// Windows folder is matched in either letter case and separator, the file's own path under it exactly.
function namesCaseFile(sessionId, workRoot, relative) {
  const base = 'dsh-resource://file/session/' + sessionId + '/', root = String(workRoot).replace(/\\/g, '/').replace(/\/+$/, '');
  const windows = /^[A-Za-z]:\//.test(root), rest = '/' + relative;
  return address => {
    if (address === base + relative) return true;
    if (!address.startsWith(base) || !(windows || root.startsWith('/'))) return false;
    const named = windows ? address.slice(base.length).replace(/\\/g, '/') : address.slice(base.length);
    if (!named.endsWith(rest)) return false;
    const folder = named.slice(0, named.length - rest.length);
    return windows ? folder.toLowerCase() === root.toLowerCase() : folder === root;
  };
}
const RUNNING_PREFIX = new RegExp('^(?:深度求索中|' + Object.values(ACTIVITY_LABELS).join('|') + ')(?=，用时|$)');
function orbActivity(state, density) {
  return {state, density, label: ACTIVITY_LABELS[state]};
}
const RUNNING_ICON = 'html[data-ft-embed=""] [data-chat-running] > :last-child > [aria-hidden="true"]:first-child';
function loadRenderer(spec, entry) {
  return Promise.any([import(spec), import('/__agent/loader.js')].map(async source => {
    const mod = await source;
    if (typeof mod[entry] !== 'function') throw Error('Missing FundsTrace renderer: ' + entry);
    return mod;
  }));
}
const conversationFrame = !location.hash.startsWith('#ft-preview=')
  && location.hash !== '#fundstrace-plugins'
  && location.hash !== '#fundstrace-schedules';
const PREWARM_ORB = conversationFrame
  ? loadRenderer('/__agent/ui/navigation/matrix-orb.js', 'mountMatrixOrb').catch(() => null)
  : null;
const workIcons = conversationFrame
  ? loadRenderer('/__agent/ui/navigation/work-icons.js', 'mountWorkIcons').catch(() => null)
  : null;
window.__ModuleLoader__.load({
  id: '@fundstrace/embed',
  factory(require) {
    const source = 'controllerOperation';
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    // The Host's own list of its terminals, read anew, or null where it does not answer.
    const runningTerminals = (ctx, sessionId) => Promise.race([wait(3000).then(() => null), (async () => {
      try { return new Set((await ctx.get('webTerminals').inventory(sessionId).read(true)).keys()); } catch { return null; }
    })()]);
    const failure = result => Error(result?.error?.message || result?.error?.code || '操作未受理');
    return {
      inject: ['slots', 'sessions', 'workspaces', 'uiWorkspace', 'theme', 'locale', 'modelDirectories', 'remote', 'remote.permissionPresets', 'sidebarRight', 'conversation'],
      apply(ctx) {
        // The Agent panel's 插件 and 自动化 pages host the official managers in this frame.
        const managed = {'#fundstrace-plugins': 'plugins', '#fundstrace-schedules': 'schedules'}[location.hash];
        if (managed) return mountManagement(ctx, managed);
        const Empty = () => null;
        // The panel's 本案文件 menu sorts and draws files the way upstream does: its own file-type classification
        // and the same file-type glyphs its tabs and file tree show (rendered once per kind, then reused).
        let primitives = null, createElement, flushSync, createRoot;
        try {
          primitives = require('@deepseek-ai/dsh-client-ui-primitives/client');
          ({createElement} = require('react')); ({flushSync} = require('react-dom')); ({createRoot} = require('react-dom/client'));
        } catch (error) { console.warn('[fundstrace] file types unavailable', error); }
        const glyphs = new Map();
        const glyphOf = kind => {
          if (!glyphs.has(kind)) {
            // Rendered here, then carried out with upstream's resolved colours inlined (its classes stay in this frame).
            const box = document.createElement('div'), root = createRoot(box);
            box.style.cssText = 'position:fixed;left:-99px;top:0;visibility:hidden';
            document.body.append(box);
            flushSync(() => root.render(createElement(primitives.FileTypeIcon, {kind, size: 16})));
            const svg = box.querySelector('svg');
            if (svg) {
              svg.style.color = getComputedStyle(svg).color;
              for (const node of svg.querySelectorAll('[fill^="var("]')) node.setAttribute('fill', getComputedStyle(node).fill);
              // The type mark (W, X, P...) takes its colour from a token on its group: resolve it too, or outside this
              // frame the mark falls back to the icon colour and disappears into it.
              for (const node of svg.querySelectorAll('[color^="var("]')) node.setAttribute('color', getComputedStyle(node).color);
              svg.removeAttribute('class');
            }
            glyphs.set(kind, box.innerHTML); root.unmount(); box.remove();
          }
          return glyphs.get(kind);
        };
        if (primitives) window.FundsFileTypes = Object.freeze({
          classify: names => names.map(name => primitives.classifyFileType(String(name))),
          glyph: kind => glyphOf(String(kind)),
          icon: id => { const symbol = document.getElementById(String(id)); return symbol?.tagName.toLowerCase() === 'symbol' ? symbol.outerHTML : ''; },
        });
        // Each replaced surface has a FundsTrace counterpart in the parent panel.
        for (const name of ['sidebar', 'conversation.header',
          'conversation.hero.brand.mark', 'conversation.hero.workspace', 'conversation.hero.agentPreset']) {
          ctx.slots.inject(name, () => ctx.slots.register({name, priority: -100}, Empty));
        }
        const previewing = location.hash.startsWith('#ft-preview=');
        // Saved web pages are shown, never run: upstream runs their scripts while its developer tools are on.
        if (createElement) ctx.inject(['remote.workspaceFiles'], scope => scope.slots.inject('sidebar.right.tab.document', () => scope.slots.register({
          name: 'sidebar.right.tab.document', key: '@deepseek-ai/dsh-client-ui-sidebar-documentpreview/html', priority: -100,
        }, savedPage(scope, require('react')))));
        // Render the recorded cancellation on its own turn, including after
        // reopening. A user stop or a different withdrawal is not a timeout.
        if (!previewing) ctx.slots.inject('conversation.chat.turnTail', () => ctx.slots.register({
          name:'conversation.chat.turnTail', id:'fundstrace-canvas-expiry',
        }, ({turn}) => {
          const end = turn.end?.data.reason;
          if (end?.kind !== 'aborted' || end.reason.kind !== 'hook'
              || end.reason.reason !== 'fundstrace/canvas-query-expired') return null;
          return createElement('div', {role:'status'}, '已超时停止，未查完。');
        }));
        document.documentElement.dataset.ftEmbed = previewing ? 'preview' : '';
        ctx.effect(() => outsidePictures(), 'fundstrace: outside pictures');
        if (!previewing) ctx.effect(() => {
          let disposed = false, stop;
          workIcons.then(renderer => {
            if (disposed) return;
            if (renderer) stop = renderer.mountWorkIcons();
            else console.error('[fundstrace] work icons unavailable');
          });
          return () => { disposed = true; stop?.(); };
        }, 'fundstrace: work icons');
        // Tab drags in the file area: the tab tears off and follows, the others make room, and it is drawn into its slot.
        if (previewing) ctx.inject(['sidebarRightTabs'], scope => {
          scope.effect(() => retainToolTabs(scope), 'fundstrace: keep visited tool tabs');
        });
        if (previewing) ctx.effect(() => tabMotion(), 'fundstrace: tab motion');
        if (previewing) ctx.effect(() => {
          let disposed = false, stop;
          import('/__agent/ui/preview-annotations.js').then(({mountPreviewAnnotations}) => {
            if (!disposed) stop = mountPreviewAnnotations(ctx, require('react'));
          }).catch(() => {});
          return () => { disposed = true; stop?.(); };
        }, 'fundstrace: document references');
        // The FundsTrace panel draws its own empty state, header and composer over this view.
        const style = document.createElement('style');
        style.textContent = [
          'html[data-ft-embed] [data-home-whale]{display:none!important}',
          // A new Session shows only the upstream composer at the bottom; the panel draws the avatar above it.
          'html[data-ft-embed] [data-content-phase=hero] [data-slot="conversation.session"]{display:none!important}',
          'html[data-ft-embed] [data-content-phase=hero] [data-conversation-scroll]{display:flex!important;flex-direction:column;justify-content:flex-end;height:100%;box-sizing:border-box;overflow:hidden!important}',
          'html[data-ft-embed] [data-content-phase=hero] [data-composer-seat]{margin-top:auto;padding-inline:11px max(0px,calc(11px - (100vw - 100%)))!important}',
          'html[data-ft-embed] [data-content-phase=hero] [data-composer-seat] :is([class*="_headline"],[class*="_footer"]){display:none!important}',
          'html[data-ft-embed] [data-content-phase=hero] [data-composer-seat] :is([class*="_stack"],[class*="_root"]){gap:0!important;padding:0!important;margin:0!important;min-height:0!important}',
          'html[data-ft-embed] [data-content-phase=hero] [data-composer-seat] :is([class*="_hero"],[class*="_composerHero"],[class*="_root"]){height:auto!important;padding-bottom:0!important}',
          'html[data-ft-embed] [data-content-phase=hero] [data-composer-seat] [class*="_heroWorkspaceRow"]{display:none!important}',
          'html[data-ft-embed] [data-conversation-scroll]{padding-top:var(--agent-chrome-inset,0px)}',
          // Messages scrolled under the panel header show through its translucent veil (the confirmed #164 look); no mask here.
          'html[data-ft-embed] [data-content-phase]:not([data-content-phase=hero]) [data-composer-seat]{padding-bottom:var(--agent-composer-inset,0px)}',
          'html[data-ft-embed] [data-ft-picture]{cursor:pointer}',
          'html[data-ft-embed] [data-ft-picture]::after{content:" " attr(data-ft-picture);overflow-wrap:anywhere;text-decoration:underline}',
          // What a confirmation is about to send shows whole: its lines, and a long address wrapped.
          'html[data-ft-embed] [data-approval-key] [class*="_headline"]{white-space:pre-wrap;overflow-wrap:anywhere}',
        ].join('\n');
        if (previewing) style.textContent += [
          '',
          // The left main area shows only the native file preview and diff column.
          'html[data-ft-embed=preview] [data-conversation-content]{display:none!important}',
          // Keep the already visited web viewport sized during tab switches.
          'html[data-ft-embed=preview] [data-dockkit-host=dock][hidden]:has(iframe[data-sidebar-browser-frame]){display:flex!important;visibility:hidden;pointer-events:none}',
          // Docked or in upstream's full screen, the document column is the whole frame (the frame itself is the left area).
          'html[data-ft-embed=preview] :has(> [data-rightbar-col]){grid-template-columns:0 0 minmax(0,1fr)!important}',
          'html[data-ft-embed=preview] :has(> [data-rightbar-col])>:not([data-rightbar-col],[data-shell-overlay]){visibility:hidden;overflow:hidden}',
          'html[data-ft-embed=preview] [data-rightbar-col]{width:auto!important;max-width:none!important;min-width:0!important}',
          // The file view is upstream's desktop document area as is: tab strip with +, split, full screen and the
          // collapse button (which returns to the canvas or 成果 list), path row and file navigator.
          // Documents, sheets, comparisons and their path rows render as upstream draws them; only the theme is mapped.
          // The upstream sheet paints a light canvas even in its dark theme; in the dark appearance it is dimmed (no white page).
          'html[data-ft-embed=preview][data-ft-dark] [data-excel-preview]{filter:invert(.88) hue-rotate(180deg)}',
          'html[data-ft-embed=preview] [data-rightbar-col] [style*="--dsh-sidebar-right-panel-width"]{--dsh-sidebar-right-panel-width:100%!important;width:100%!important;left:0!important;inset-inline-start:0!important}',
          'html[data-ft-embed=preview] [data-ft-icon-host] > :not([data-ft-icon]){display:none!important}',
          'html[data-ft-embed=preview] [data-ft-icon-host] > svg[data-ft-icon]{display:block;flex:none;pointer-events:none}',
        ].join('\n');
        document.head.append(style);
        ctx.effect(() => () => style.remove(), 'fundstrace: embed style');
        fundstraceLocale(ctx);
        let current = null, watched = null, unwatch = () => {}, queued = false, disposed = false;
        let uiSession = null, syncOrb = () => {}, activityTimer;
        const listeners = new Set(), catalogs = new Map(), runSince = new Map(), eventWatches = new Map(), actKeys = new Map();
        let restoreTokens = () => {};

        function binding(id) { return id ? ctx.sessions.binding(id) : undefined; }
        // The public input store enters sending in the submission turn,
        // before nextPaint and attachment encoding finish. Never resample
        // the generation when that delayed RPC reaches the transport.
        const generation = id => window.parent.FundsQueryGeneration?.(window, id);
        const direct = new Map();
        let submission;
        function watchSubmission(b) {
          const id = b.session.sessionId;
          const store = ctx.conversation.input.for(b.ctx).state;
          let sending = store.getSnapshot().phase === 'sending';
          const stop = store.subscribe(() => {
            const next = store.getSnapshot().phase === 'sending';
            if (next === sending) return;
            sending = next;
            submission = next ? {id, generation:generation(id)} : null;
          });
          return () => { stop(); submission = null; };
        }
        if (!previewing) window.FundsQueryRequest = (method, request) => {
          if (!current || request.sessionId !== current) return;
          // An empty prompt is the person's own press of 重试 on a failed turn. It passes no input box.
          if (method === 'session/updateQueue' || Array.isArray(request.content) && !request.content.length) return generation(current);
          if (direct.has(request.requestId)) return direct.get(request.requestId);
          if (submission?.id !== current) return;
          submission.requestId ??= request.requestId;
          if (submission.requestId === request.requestId) return submission.generation;
        };
        let annotations;
        if (!previewing) {
          void import('/__agent/ui/annotation-draft.js').then(({installAnnotations}) => {
            if (disposed) return;
            annotations = installAnnotations(ctx, () => window.parent.FundsLiveAnnotationsChanged?.(window),
              id => window.parent.FundsLocateAnnotation?.(window,id), require('react'));
            annotations.select(current, binding(current));
          }).catch(() => { /* Other composer actions remain available. */ });
        }
        function hasPendingInteraction(id) {
          if (uiSession?.pendingInteractions?.getSnapshot?.()?.get?.(id) !== undefined) return true;
          const b = binding(id);
          const qSnap = b?.session?.projections?.faceOf?.('userQuestions')?.getSnapshot?.();
          if (Array.isArray(qSnap?.active) && qSnap.active.length) {
            const inbox = b?.session?.projections?.faceOf?.('inbox')?.getSnapshot?.();
            const queuedIds = new Set();
            for (const msg of [...(inbox?.['next-step'] || []), ...(inbox?.['next-turn'] || [])]) {
              if (msg?.source?.kind === 'user-question-reply' && typeof msg.source.callId === 'string') queuedIds.add(msg.source.callId);
            }
            if (qSnap.active.some(row => !(row.state === 'continued' && queuedIds.has(row.callId)))) return true;
          }
          return false;
        }
        // Derive FundsTrace matrix-orb state (3x3..6x6) from live Harness signals without touching upstream code.
        function activityOf(id, isRunning, clock) {
          if (!isRunning) { runSince.delete(id); return null; }
          if (hasPendingInteraction(id)) return orbActivity('waiting', 3);
          const entries = binding(id)?.session?.eventSource?.getSnapshot?.()?.entries || [];
          let startIdx = -1, endIdx = -1, turnStartTime = null;
          for (let i = entries.length - 1; i >= 0; i--) {
            const entry = entries[i];
            if (entry?.type !== 'event') continue;
            const t = entry.event?.type;
            if (endIdx < 0 && t === 'turn/end') endIdx = i;
            if (t === 'turn/start') {
              startIdx = i;
              if (typeof entry.event?.time === 'number') turnStartTime = entry.event.time;
              break;
            }
          }
          const turnKey = startIdx >= 0 ? String(entries[startIdx]?.event?.seq ?? startIdx) : 'none:' + endIdx;
          const tracked = runSince.get(id);
          const now = clock?.now ?? Date.now();
          if (!tracked || tracked.key !== turnKey) {
            runSince.set(id, {key: turnKey, at: turnStartTime || now});
          }
          if (endIdx > startIdx) return orbActivity('thinking', 3);

          const toolCalls = new Set(), inFlight = new Set(), waitingCalls = new Set();
          let phase = 'thinking';
          for (let i = Math.max(0, startIdx); i < entries.length; i++) {
            const entry = entries[i];
            if (entry?.type !== 'event' && entry?.type !== 'transient') continue;
            const ev = entry.event;
            const type = ev?.type;
            if (!type) continue;
            if (type === 'turn/start' || type === 'step/start' || type === 'llm/retry') {
              phase = 'thinking';
            } else if (type === 'request/context') {
              // Preparing model request context is not assistant output.
            } else if (type === 'assistant/live-chunk') {
              const chunk = ev.data?.chunk;
              const ct = chunk?.type;
              if (ct === 'reasoning-delta' || (ct === 'block-start' && chunk.blockType === 'reasoning')) {
                phase = 'thinking';
              } else if (ct === 'tool-call-delta' || (ct === 'block-start' && chunk.blockType === 'tool-call')) {
                const cid = chunk.id != null ? String(chunk.id) : '';
                if (cid) toolCalls.add(cid);
                phase = 'searching';
              } else if (ct === 'text-delta') {
                if (typeof chunk.text === 'string' && (chunk.text.trim() !== '' || phase === 'composing')) phase = 'composing';
              } else if (ct === 'block-end') {
                const bt = chunk.block?.type;
                if (bt === 'tool-call') phase = 'searching';
                else if (bt === 'text' && String(chunk.block?.text || '').trim() !== '') phase = 'composing';
                else if (bt === 'reasoning') phase = 'thinking';
              }
            } else if (type === 'tool/call' || type === 'tool/ptc-dispatch-start') {
              const cid = String(ev.data?.callId ?? ev.data?.subCallId ?? ev.seq ?? toolCalls.size);
              toolCalls.add(cid);
              inFlight.add(cid);
              if (ev.data?.name === 'ask_user_question' || ev.data?.name === 'request_user_input') waitingCalls.add(cid);
              phase = 'searching';
            } else if (type === 'tool/result' || type === 'tool/ptc-dispatch') {
              const cid = String(ev.data?.message?.source?.callId ?? ev.data?.callId ?? ev.data?.subCallId ?? '');
              if (cid) { inFlight.delete(cid); waitingCalls.delete(cid); }
              phase = inFlight.size > 0 ? 'searching' : 'thinking';
            } else if (type === 'assistant/message') {
              const blocks = Array.isArray(ev.data?.message?.content) ? ev.data.message.content : [];
              for (const block of blocks) {
                if (block?.type === 'tool-call' || block?.type === 'tool_use') phase = 'searching';
                else if (block?.type === 'text' && String(block.text || '').trim() !== '') phase = 'composing';
                else if (block?.type === 'reasoning' && String(block.text || '').trim() !== '') phase = 'thinking';
              }
            } else if (type === 'turn/end') {
              return null;
            }
          }
          if (waitingCalls.size > 0) return orbActivity('waiting', 3);
          if (phase === 'composing') return orbActivity('composing', 4);
          if (inFlight.size > 0 || phase === 'searching') {
            if (toolCalls.size >= 6) return orbActivity('solving', 6);
            if (toolCalls.size >= 3) return orbActivity('solving', 5);
            return orbActivity('searching', 4);
          }
          const started = runSince.get(id).at;
          if (now >= started + 25_000 || toolCalls.size >= 6) return orbActivity('solving', 6);
          const solving = now >= started + 12_000 || toolCalls.size >= 3;
          if (clock) clock.nextAt = Math.min(clock.nextAt, started + (solving ? 25_000 : 12_000));
          return solving ? orbActivity('solving', 5) : orbActivity('thinking', 3);
        }
        if (!previewing) syncOrb = composerSkin(ctx, () => {
          const live = binding(current)?.session.getSnapshot();
          return activityOf(current, Boolean(live?.running)) || orbActivity('thinking', 3);
        });
        function syncEventWatches() {
          const list = ctx.sessions.list.getSnapshot();
          const activeIds = new Set();
          for (const id of list.ids) if (list.byId[id]?.running) activeIds.add(id);
          if (current) activeIds.add(current);
          for (const [id, entry] of [...eventWatches]) {
            const b = binding(id);
            if (!activeIds.has(id) || !b || entry.session !== b.session) {
              entry.stop(); eventWatches.delete(id); actKeys.delete(id);
            }
          }
          for (const id of activeIds) {
            const b = binding(id);
            if (!b || eventWatches.has(id)) continue;
            const session = b.session;
            const stop = session.eventSource.subscribe(() => {
              const run = Boolean(session.getSnapshot()?.running ?? ctx.sessions.list.getSnapshot().byId[id]?.running);
              const act = activityOf(id, run);
              const key = act ? act.state + ':' + act.density : '';
              if (actKeys.get(id) !== key) {
                actKeys.set(id, key);
                if (id === current) syncOrb();
                emit();
              }
            });
            eventWatches.set(id, {session, stop});
          }
        }
        function snapshot() {
          // A quiet turn can change density without another upstream event. Publish again
          // at the first such deadline across the rows and the open conversation.
          const clock = {now: Date.now(), nextAt: Infinity};
          const list = ctx.sessions.list.getSnapshot();
          const ws = ctx.workspaces.list.getSnapshot();
          const pinned = new Set(ws.pinnedSessionIds || []), archived = new Set(ws.archivedSessionIds || []);
          const owner = new Map();
          for (const item of ws.items || []) for (const id of item.sessionIds) owner.set(id, item.workspaceId);
          const sessions = list.ids.map(id => list.byId[id]).filter(row => row && !row.parentId).map(row => ({
            id: row.id, title: row.title || '', displayTitle: row.displayTitle, updatedAt: row.updatedAt,
            running: row.running, activity: activityOf(row.id, Boolean(row.running), clock),
            blank: row.blank, workspaceId: owner.get(row.id) ?? null,
            pinned: pinned.has(row.id), archived: archived.has(row.id),
          }));
          const live = binding(current)?.session.getSnapshot();
          const activity = live ? activityOf(current, Boolean(live.running), clock) : null;
          clearTimeout(activityTimer);
          if (!disposed && listeners.size && Number.isFinite(clock.nextAt)) {
            activityTimer = setTimeout(emit, Math.max(0, clock.nextAt - Date.now()));
          }
          return {
            phase: list.phase, sessions, current,
            workspaces: (ws.items || []).map(item => ({id: item.workspaceId, path: item.path})),
            state: live ? {running: live.running, activity,
              blank: live.blank, awaiting: live.awaitingFirstTurn,
              error: live.promptError ? String(live.promptError.message || live.promptError.code || '发送失败') : null,
              agentError: live.lastAgentError || null} : null,
          };
        }
        function emit() {
          if (disposed) return;
          const b = binding(current);
          annotations?.select(current, b);
          if (b !== watched) {
            unwatch();
            watched = b;
            const stopSession = b?.session.subscribe(emit);
            const stopSubmission = b && !previewing ? watchSubmission(b) : null;
            unwatch = () => { stopSession?.(); stopSubmission?.(); };
          }
          syncEventWatches();
          if (queued) return;
          queued = true;
          queueMicrotask(() => {
            queued = false;
            if (disposed) return;
            const state = snapshot();
            syncOrb();
            for (const listener of [...listeners]) {
              if (!listeners.has(listener)) continue;
              try { listener(state); } catch { /* One panel cannot stop another. */ }
            }
          });
        }
        ctx.inject(['uiSession'], scope => {
          uiSession = scope.uiSession;
          scope.effect(() => scope.uiSession.pendingInteractions.subscribe(() => { syncOrb(); emit(); }), 'fundstrace: pending interactions');
          scope.effect(() => () => { if (uiSession === scope.uiSession) uiSession = null; }, 'fundstrace: uiSession ref');
          syncOrb();
          emit();
        });
        ctx.effect(() => ctx.sessions.list.subscribe(emit), 'fundstrace: session list');
        // Upstream navigation (branching a message, opening a referenced or subagent Session) moves the main view;
        // the panel follows it so its session row, avatar and canvas binding stay with what is shown.
        if (!previewing) {
          const follow = new MutationObserver(() => {
            const shown = document.querySelector('[data-conversation-variant=main][data-conversation-session]')?.dataset.conversationSession;
            if (shown && current && shown !== current && ctx.sessions.list.getSnapshot().byId[shown]) { current = shown; emit(); }
          });
          follow.observe(document.body, {subtree: true, attributes: true, attributeFilter: ['data-conversation-session'], childList: true});
          ctx.effect(() => () => follow.disconnect(), 'fundstrace: follow navigation');
        }
        ctx.effect(() => ctx.workspaces.list.subscribe(emit), 'fundstrace: workspace list');
        ctx.effect(() => () => {
          disposed = true;
          annotations?.destroy();
          clearTimeout(activityTimer);
          unwatch();
          for (const entry of eventWatches.values()) entry.stop();
          eventWatches.clear();
          actKeys.clear();
          runSince.clear();
          listeners.clear();
          delete window.FundsQueryRequest;
          delete window.FundsHarnessEmbed;
        }, 'fundstrace: bridge');

        async function face(id) {
          for (let i = 0; i < 200; i++) {
            const b = binding(id);
            if (b) return b.session;
            await wait(50);
          }
          throw Error('会话尚未就绪');
        }
        // Rename and similar edits may address a Session the panel does not display.
        async function using(id, operation) {
          const open = binding(id);
          if (open) return operation(open.session);
          return ctx.sessions.using(id, {source}, async reference => operation((await reference.ready).session));
        }
        // The sidebar retains the main Session independently. Changing selection
        // while that reference is opening rejects its ready promise on release.
        let selection = 0;
        async function openConversation(id, valid = () => true) {
          if (disposed || !valid()) return false;
          const intent = ++selection;
          const selected = () => uiSession?.adapter.current.getSnapshot().key;
          const previous = selected();
          if (previous && previous !== id) {
            // A binding alone exists before open completes. using awaits the
            // shared opening and releases its own reference on every exit.
            await ctx.sessions.using(previous, {source}, () => {});
            if (disposed || intent !== selection || !valid() || selected() !== previous) return false;
          }
          current = id;
          ctx.uiWorkspace.openSession(id);
          emit();
          return true;
        }
        // The case's private home is one Harness Workspace; FundsTrace assigns its Sessions to canvases.
        async function workspace() {
          for (let i = 0; i < 200; i++) {
            const {items = [], phase} = ctx.workspaces.list.getSnapshot();
            const root = items.find(item => /[\\/]workspace$/.test(item.path));
            if (root && phase === 'ready' && ctx.sessions.list.getSnapshot().phase === 'ready') return root.workspaceId;
            await wait(50);
          }
          throw Error('工作区尚未就绪');
        }

        // A file or diff card opens in FundsTrace's main area instead of this narrow column.
        function forwardResource() {
          const record = ctx.sidebarRight.active();
          // A browser tab opened here another way (upstream's shortcut) moves to the file area too.
          if (record?.kind === 'browser') {
            const dock = window.parent?.parent?.agentPreviewDock;
            ctx.sidebarRight.close(record.id);
            if (dock?.preview && current) dock.preview(window, {tab: 'browser', sessionId: current});
            return;
          }
          if (!record || !String(record.contentId).startsWith('dsh-resource://')) return;
          const dock = window.parent?.parent?.agentPreviewDock;
          if (!dock?.preview) return;
          const owner = /\/session\/(session-[^/]+)\//.exec(record.contentId)?.[1] ?? current;
          if (!owner) return;
          dock.preview(window, {address: record.contentId, title: record.title, sessionId: owner});
          ctx.sidebarRight.close(record.id);
          if (ctx.sidebarRight.isExpanded()) ctx.sidebarRight.toggleExpanded();
        }
        // A link the conversation opens in the browser tab goes to the file area (the preview frame), like files do.
        if (!previewing) {
          const right = ctx.sidebarRight, openTab = right.openTab;
          try {
            right.openTab = (kind, options) => {
              if (kind !== 'browser') return openTab.call(right, kind, options);
              const dock = window.parent?.parent?.agentPreviewDock, url = options?.params?.url;
              const session = current ?? document.querySelector('[data-conversation-variant=main][data-conversation-session]')?.dataset.conversationSession;
              if (dock?.preview && session) dock.preview(window, {tab: 'browser', sessionId: session, ...(typeof url === 'string' ? {url} : {})});
            };
          } catch { /* A sealed service: the sandbox guard below still applies here. */ }
        }
        if (!previewing) {
          // The narrow column shows the sidebar either docked or as a full-panel overlay.
          let pending = false;
          const watch = new MutationObserver(() => {
            if (pending) return;
            pending = true;
            queueMicrotask(() => { pending = false; if (ctx.sidebarRight.active()) forwardResource(); });
          });
          watch.observe(document.body, {subtree: true, childList: true, attributes: true, attributeFilter: ['data-rightbar-collapsed', 'data-sidebar-right-panel']});
          ctx.effect(() => () => watch.disconnect(), 'fundstrace: resource forwarding');
          // 成果: each turn's change summary (public Host route) names the files it wrote and their comparison index.
          const announced = new Set(), watching = new Map();
          const report = (id, seq) => {
            const key = id + '/' + seq;
            if (announced.has(key)) return;
            announced.add(key);
            fetch('api/changes.summary?' + new URLSearchParams({sessionId: id, seq: String(seq)}), {cache: 'no-store'})
              .then(r => r.ok ? r.json() : null).then(summary => {
                if (!summary || !Array.isArray(summary.files) || typeof summary.cwd !== 'string') return;
                const root = summary.cwd.replace(/\\/g, '/').replace(/\/+$/, '');
                const files = summary.files.map((file, index) => {
                  const path = String(file.path).replace(/\\/g, '/');
                  const rel = path.startsWith('/') || /^[A-Za-z]:\//.test(path) ? (path.startsWith(root + '/') ? path.slice(root.length + 1) : null) : path.replace(/^(\.\/)+/, '');
                  return rel ? {path: rel, index} : null;
                }).filter(Boolean);
                const title = ctx.sessions.list.getSnapshot().byId[id];
                window.parent?.parent?.agentPreviewDock?.produced?.(window, {sessionId: id, title: title?.title || title?.displayTitle || '', seq, turn: summary.turn, files});
              }, () => announced.delete(key));
          };
          const scan = (id, session) => {
            for (const entry of session.eventSource.getSnapshot().entries) {
              const event = entry?.type === 'event' ? entry.event : null;
              if (event?.type === 'workspace/changes' && Number.isSafeInteger(event.seq)) report(id, event.seq);
            }
          };
          const follow = () => {
            for (const id of ctx.sessions.list.getSnapshot().ids) {
              const b = binding(id);
              if (!b || watching.get(id)?.session === b.session) continue;
              watching.get(id)?.stop();
              const session = b.session;
              watching.set(id, {session, stop: session.eventSource.subscribe(() => scan(id, session))});
              scan(id, session);
            }
          };
          ctx.effect(() => ctx.sessions.list.subscribe(follow), 'fundstrace: produced files');
          const followTimer = setInterval(follow, 2000);
          ctx.effect(() => () => { clearInterval(followTimer); for (const w of watching.values()) w.stop(); }, 'fundstrace: produced files');
        } else {
          let openingBrowser, requestedTab;
          const terminalFolders = new Map();
          // Upstream saves a tab's terminal before the Host has started it, and the Host does not list one that is
          // still starting. Only a terminal saved before this page was loaded can have ended with an earlier Host.
          const earlierTerminals = new Set();
          try {
            for (const key of Object.keys(localStorage)) if (key.startsWith('dsh.terminal.binding.')) earlierTerminals.add(JSON.parse(localStorage.getItem(key)));
          } catch { /* Without the saved terminals no tab is closed. */ }
          const show = async (target, hash) => {
            const page = ['files', 'terminal', 'browser'].includes(target?.tab) ? target.tab : null;
            if (!target || (!page && !String(target.address).startsWith('dsh-resource://'))) return;
            // The tools frame (浏览器, 终端 on a workspace of no case) brings no Session: use its latest, or a new empty one.
            if (!target.sessionId && page) {
              for (let i = 0; i < 100 && !ctx.workspaces.list.getSnapshot().items?.length; i++) await wait(100);
              target.sessionId = ctx.sessions.list.getSnapshot().ids?.[0] || await ctx.uiWorkspace.connectWorkspace(await workspace());
            }
            if (!target.sessionId) throw Error('会话尚未就绪');
            // Startup restoration may replace an early navigation; open once the Session is listed.
            for (let i = 0; i < 100 && !ctx.sessions.list.getSnapshot().ids.includes(target.sessionId); i++) await wait(100);
            for (let i = 0; i < 20 && !binding(target.sessionId); i++) {
              ctx.uiWorkspace.openSession(target.sessionId);
              current = target.sessionId;
              await wait(500);
            }
            await face(target.sessionId);
            await wait(100);
            if (location.hash !== hash) return;
            const params = Number.isSafeInteger(target.params?.index) ? {index: target.params.index} : undefined;
            // Upstream's tab strip keeps every opened file and comparison, as in the desktop app.
            // 本案文件's 全部文件, 终端 and 浏览器 open upstream's own pages; files open as resources.
            if (page) {
              // One terminal per case: an open one of this case is focused rather than another started.
              const folder = page !== 'terminal' ? null : await fetch('/__agent/outputs/terminal-folder', {method: 'POST'})
                .then(response => response.ok ? response.json() : null).then(value => value?.folder ?? null, () => null);
              if (location.hash !== hash) return;
              // Which case it would belong to is not certain: none is opened, and none of another case is shown.
              if (page === 'terminal' && folder === null) throw Error('终端暂时无法打开');
              const listed = page === 'terminal' ? (ctx.sidebarRight.tabsIn?.(target.sessionId) || []).filter(record => record.kind === 'terminal') : [];
              // The strip brings back the tabs of a Host that has ended, whose terminals are gone with it. A tab is
              // closed only where the Host itself answers that it no longer has the terminal.
              const running = listed.length ? await runningTerminals(ctx, target.sessionId) : null;
              if (location.hash !== hash) return;
              const terminals = listed.filter(record => {
                const id = running && ctx.get('webTerminals').boundTerminal(target.sessionId, record.contentId);
                if (!id || !earlierTerminals.has(id) || running.has(id)) return true;
                terminalFolders.delete(record.id); ctx.sidebarRight.closeIn(target.sessionId, record.id);
                return false;
              });
              const open = terminals.find(record => terminalFolders.get(record.id) === folder);
              const url = page === 'browser' && typeof target.url === 'string' && /^https?:\/\//i.test(target.url) && target.url.length <= 2048 ? target.url : null;
              openingBrowser = url ? {url, href: new URL(url).href, n: target.n} : null;
              if (open) ctx.sidebarRight.focus(open.id); else ctx.sidebarRight.openTab(page, url ? {params: {url}} : undefined);
              if (page === 'terminal' && !open && ctx.sidebarRight.active()?.kind === 'terminal') terminalFolders.set(ctx.sidebarRight.active().id, folder);
            }
            else ctx.sidebarRight.openResource(target.address, {revealIfOpened: true, ...(params ? {params} : {})});
            // Opening or focusing commits the active record synchronously.
            const active = ctx.sidebarRight.active();
            requestedTab = active && ctx.sidebarRight.tabsIn(target.sessionId).some(tab => tab.id === active.id)
              ? {id:active.id, hash} : null;
            name();
            await wait(100);
            if (location.hash !== hash) return;
            if (!ctx.sidebarRight.isExpanded()) ctx.sidebarRight.toggleExpanded();
            name();
          };
          // Esc returns to where the file was opened from; the light or dark theme follows FundsTrace.
          // Upstream's collapse button stays as is and works as 返回: it closes the file area back to the canvas or the
          // 成果 list, and its tooltip and accessible name say where it goes.
          const backLabel = () => { try { return JSON.parse(decodeURIComponent(location.hash.slice('#ft-preview='.length))).back || '返回'; } catch { return '返回'; } };
          const back = event => {
            const toggle = event.target.closest?.('[data-sidebar-right-toggle]');
            if (!toggle) return;
            event.preventDefault(); event.stopImmediatePropagation();
            window.parent.postMessage({type: 'fundstrace-preview:escape'}, location.origin);
          };
          const SVG_NS = 'http://www.w3.org/2000/svg';
          const FT_ICONS = '/__agent/ui/navigation/art/icons.svg';
          const swapIcon = (button, iconId, size = '16') => {
            if (!button) return;
            let own = button.querySelector(':scope > svg[data-ft-icon]');
            if (!own) {
              if (!button.querySelector('svg')) return;
              own = document.createElementNS(SVG_NS, 'svg');
              own.setAttribute('aria-hidden', 'true');
              own.setAttribute('width', size);
              own.setAttribute('height', size);
              const use = document.createElementNS(SVG_NS, 'use');
              own.append(use);
              button.append(own);
              button.setAttribute('data-ft-icon-host', '');
            }
            if (own.getAttribute('data-ft-icon') === iconId) return;
            own.setAttribute('data-ft-icon', iconId);
            own.firstElementChild?.setAttribute('href', FT_ICONS + '#' + iconId);
          };
          const clearIcons = () => {
            for (const el of document.querySelectorAll('svg[data-ft-icon]')) el.remove();
            for (const host of document.querySelectorAll('[data-ft-icon-host]')) host.removeAttribute('data-ft-icon-host');
          };
          const frameElement = window.frameElement;
          const t = ctx.locale.bind('sidebarRight');
          const browserLabel = ctx.locale.bind('sidebarBrowser');
          const name = () => {
            // A restored tab in another pane cannot release the boot cover.
            if (frameElement && requestedTab?.hash === location.hash && !frameElement.hasAttribute('data-presented')) {
              const id = CSS.escape(requestedTab.id);
              const panel = document.querySelector('[data-dockkit-content="' + id + '"]:not([aria-hidden=true])');
              if (panel?.getClientRects().length && document.querySelector('[data-dockkit-tab="' + id + '"][aria-selected=true]')) {
                frameElement.setAttribute('data-presented', '');
              }
            }
            // Upstream clears aria-busy when its web frame finishes. A refused address
            // has an inline alert instead. Neither requires reading a site's document.
            if (openingBrowser) {
              for (const address of document.querySelectorAll('[data-sidebar-right-panel] form input')) {
                if (address.value !== openingBrowser.url && address.value !== openingBrowser.href) continue;
                const browser = address.form.parentElement;
                const web = browser.querySelector('[aria-busy=false] iframe[data-sidebar-browser-frame]');
                if (address.closest('[data-dockkit-host][hidden]') || !address.getClientRects().length || (web?.src !== openingBrowser.href && !browser.querySelector('[role=alert]'))) continue;
                window.parent.postMessage({type: 'fundstrace-preview:browser-ready', n: openingBrowser.n, url: openingBrowser.url}, location.origin);
                openingBrowser = null;
                break;
              }
            }
            const label = backLabel();
            const full = frameElement ? frameElement.hasAttribute('data-ft-fullscreen') : document.querySelector('[data-sidebar-right-mode]')?.getAttribute('data-sidebar-right-mode') === 'push';
            const modeLabel = t(full ? 'chrome.exitFullscreen' : 'chrome.toFullscreen');
            for (const split of document.querySelectorAll('button[data-dockkit-split-button]')) swapIcon(split, 'i-split');
            for (const mode of document.querySelectorAll('button[data-sidebar-right-mode]')) {
              if (mode.getAttribute('aria-label') !== modeLabel) mode.setAttribute('aria-label', modeLabel);
              swapIcon(mode, full ? 'i-exit-fullscreen' : 'i-fullscreen');
            }
            for (const toggle of document.querySelectorAll('[data-sidebar-right-toggle]')) {
              if (toggle.getAttribute('aria-label') !== label) toggle.setAttribute('aria-label', label);
              // Dedicated return-to-canvas glyph (no upstream horizontal flip class).
              swapIcon(toggle, 'i-return-canvas');
            }
            for (const ext of document.querySelectorAll('[class*="_toolbar"] form + button, button:has(svg[data-icon="dsw-icon-right-up-outline-regular"])')) {
              swapIcon(ext, 'i-external');
            }
            for (const shield of document.querySelectorAll('[class*="_toolbar"] button[aria-pressed]')) {
              const disabled = shield.getAttribute('aria-pressed') === 'true';
              if (shield.getAttribute('aria-label') !== browserLabel(disabled ? 'sandbox.enable' : 'sandbox.disable')) continue;
              swapIcon(shield, disabled ? 'i-shield-off' : 'i-shield-check');
            }
            for (const tip of document.querySelectorAll('[role=tooltip]')) {
              const walker = document.createTreeWalker(tip, NodeFilter.SHOW_TEXT);
              for (let node = walker.nextNode(); node; node = walker.nextNode()) {
                const text = node.data.trim();
                if (/^(收起侧边栏|收起右侧边栏)$/.test(text)) node.data = label;
                else if (text !== modeLabel && (text === t('chrome.toFullscreen') || text === t('chrome.exitFullscreen'))) node.data = modeLabel;
              }
            }
          };
          // Dockkit's narrow-viewport presentation is automatic. Only an explicit
          // fullscreen command (button or configured shortcut) resizes the outer workspace.
          const right = ctx.sidebarRight, originalToggle = right.toggleFullscreen;
          const toggle = target => {
            if (target.host === 'dock' && right.isTargetCurrent(target) && right.isExpanded())
              window.parent.postMessage({type: 'fundstrace-preview:toggle-fullscreen'}, location.origin);
          };
          if (frameElement) right.toggleFullscreen = toggle;
          const naming = new MutationObserver(name);
          naming.observe(document.body, {subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['aria-label', 'aria-pressed', 'aria-selected', 'aria-hidden', 'aria-busy', 'data-sidebar-right-mode']});
          if (frameElement) naming.observe(frameElement, {attributes: true, attributeFilter: ['data-ft-fullscreen']});
          window.addEventListener('click', back, true);
          // Upstream's collapse shortcut (Ctrl/Cmd with Shift or Alt + B) goes back too, instead of emptying the area.
          const backKey = event => {
            if (event.code !== 'KeyB' || !(event.metaKey || event.ctrlKey) || !(event.altKey || event.shiftKey)) return;
            event.preventDefault(); event.stopImmediatePropagation();
            window.parent.postMessage({type: 'fundstrace-preview:escape'}, location.origin);
          };
          window.addEventListener('keydown', backKey, true);
          // A file moved to the trash from 本案文件 closes its open tab here.
          const closeFile = event => {
            if (event.origin !== location.origin || event.source !== window.parent || event.data?.type !== 'fundstrace-preview:close') return;
            const sessionId = String(event.data.sessionId || ''), relative = String(event.data.path || '');
            if (!sessionId || !relative) return;
            const workRoot = String((ctx.workspaces.list.getSnapshot().items || []).find(item => /[\\/]workspace$/.test(item.path))?.path || '');
            const closing = namesCaseFile(sessionId, workRoot, relative);
            for (const record of ctx.sidebarRight.tabsIn?.(sessionId) || []) {
              let decoded = ''; try { decoded = decodeURIComponent(String(record.contentId || '')); } catch { continue; }
              if (closing(decoded)) ctx.sidebarRight.close(record.id);
            }
          };
          window.addEventListener('message', closeFile);
          ctx.effect(() => () => { naming.disconnect(); if (right.toggleFullscreen === toggle) right.toggleFullscreen = originalToggle; clearIcons(); window.removeEventListener('click', back, true); window.removeEventListener('keydown', backKey, true); window.removeEventListener('message', closeFile); }, 'fundstrace: preview back');
          const escape = event => { if (event.key === 'Escape' && !event.defaultPrevented && !document.querySelector('[role=dialog],[role=menu]')) window.parent.postMessage({type: 'fundstrace-preview:escape'}, location.origin); };
          window.addEventListener('keydown', escape);
          // Public theme tokens take the FundsTrace appearance variables (resolved in the parent page).
          const mapping = {'--dsw-alias-bg-base': 'surface', '--dsw-alias-bg-layer-1': 'surface', '--dsw-alias-bg-layer-2': 'surface-control',
            '--dsw-alias-bg-overlay': 'surface-raised', '--dsw-alias-border-l1': 'border', '--dsw-alias-border-l2': 'border-strong',
            '--dsw-alias-brand-primary': 'accent', '--dsw-alias-label-primary': 'text-primary', '--dsw-alias-label-secondary': 'muted',
            '--dsw-alias-state-error-primary': 'state-danger', '--dsw-alias-state-success-primary': 'state-success',
            '--dsw-alias-state-warn-primary': 'state-warning', '--dsw-specific-sidebar-fill': 'surface'};
          let restoreTheme = () => {};
          const theme = () => {
            try {
              const doc = window.parent.document, t = doc.documentElement.dataset.ftTheme, probe = doc.createElement('span');
              ctx.theme.setTheme(t === 'light' ? 'light' : 'dark');
              document.documentElement.toggleAttribute('data-ft-dark', t !== 'light');
              probe.hidden = true; doc.body.append(probe);
              const tokens = {};
              const palette = t === 'light' ? {...mapping, ...lightRoles} : mapping;
              for (const [token, name] of Object.entries(palette)) {
                probe.style.color = 'var(--' + name + ')';
                const value = window.parent.getComputedStyle(probe).color;
                if (value) tokens[token] = {light: value, dark: value};
              }
              for (const name of ['state-success-surface', 'state-danger-surface','action-on','action-fill','shadow-color']) {
                probe.style.color = 'var(--' + name + ')';
                document.documentElement.style.setProperty('--ft-' + name.replace(/^state-/,''), window.parent.getComputedStyle(probe).color);
              }
              probe.remove();
              restoreTheme(); restoreTheme = ctx.theme.overrideTokens('fundstrace-preview', tokens);
            } catch { /* Not inside FundsTrace. */ }
          };
          theme();
          try { window.parent.addEventListener('funds-appearance-change', theme); } catch { /* Not inside FundsTrace. */ }
          ctx.effect(() => () => { window.removeEventListener('keydown', escape); try { window.parent.removeEventListener('funds-appearance-change', theme); } catch { /* Gone. */ } }, 'fundstrace: preview keys and theme');
          const openCurrent = () => {
            const hash = location.hash;
            let target;
            try { target = JSON.parse(decodeURIComponent(hash.slice('#ft-preview='.length))); } catch { return; }
            show(target, hash).catch(() => {
              if (location.hash !== hash) return;
              window.parent.postMessage({type: 'fundstrace-preview:unavailable', tab: target.tab, n: target.n}, location.origin);
            });
          };
          window.addEventListener('pagehide', () => frameElement?.removeAttribute('data-presented'), {once:true});
          window.addEventListener('hashchange', openCurrent);
          ctx.effect(() => () => window.removeEventListener('hashchange', openCurrent), 'fundstrace: preview target');
          openCurrent();
        }

        // Main reports a page that was refused or not found. Upstream already has the words and the button to the system
        // browser for a failed frame; Chromium never raises that event by itself.
        window.FundsWebPageFailed = index => {
          const web = [...document.querySelectorAll('iframe[data-sidebar-browser-frame]')].find(el => el.contentWindow === window[index]);
          // A frame that was just opened still has its own empty document; the report was about the one before it.
          if (!web || web.contentDocument) return;
          web.style.visibility = 'hidden';
          web.dispatchEvent(new Event('error'));
        };

        window.FundsHarnessEmbed = Object.freeze({
          annotationDraft(id) {
            return current && id === current && binding(id) ? annotations : null;
          },
          subscribe(listener) {
            listeners.add(listener);
            listener(snapshot());
            return () => {
              const removed = listeners.delete(listener);
              if (!listeners.size) clearTimeout(activityTimer);
              return removed;
            };
          },
          workspace,
          open: openConversation,
          create(workspaceId) { return ctx.sessions.create({workspaceId}); },
          async start(workspaceId) {
            const id = await ctx.uiWorkspace.connectWorkspace(workspaceId);
            await this.open(id);
            return id;
          },
          async send(id, text, mode = 'queue', submittedGeneration) {
            const requestId = crypto.randomUUID();
            direct.set(requestId, submittedGeneration);
            try {
              const result = await (await face(id)).prompt([{type: 'text', text}], mode, undefined, requestId);
              if (!result.ok) throw failure(result);
              return true;
            } finally { direct.delete(requestId); }
          },
          async command(id, line) {
            const result = await (await face(id)).command(line);
            if (!result.ok) throw failure(result);
            return result.value.matched;
          },
          // A 成果 file goes into the current draft as the same file chip an @ reference makes.
          reference(path) {
            const b = binding(current);
            if (!b || typeof path !== 'string' || !path || /[\u0000-\u001f\u007f-\u009f"]/u.test(path)) return false;
            const input = ctx.conversation.input.for(b.ctx);
            if (!input.canInsertReferences()) return false;
            const mention = /\s/u.test(path) ? '@"' + path + '"' : '@' + path;
            const ok = input.addReferences([{source: 'reference', ref: mention, label: path.split('/').pop(), appearance: 'file', clipboardText: mention}]);
            if (ok) input.focus?.();
            return ok;
          },
          // Text written in the panel before this conversation was there goes into its draft (after any text in it).
          // bound() waits for the Session's binding (opening one is asynchronous upstream); prefill() then writes at
          // once through upstream's own entry, so the caller can read its text in the same step.
          async bound(id) {
            for (let i = 0; i < 200; i++) { if (binding(id)) return true; await wait(50); }
            return false;
          },
          prefill(id, text) {
            const b = binding(id);
            if (!b || typeof text !== 'string' || !text.trim()) return false;
            const applied = ctx.conversation.input.requestDraftInitialization(b, {prompt: text, whenDraftExists: 'append'}) === 'applied';
            if (applied) ctx.conversation.input.for(b.ctx).focus?.();
            return applied;
          },
          async stop(id) {
            const result = await (await face(id)).cancel();
            if (!result.ok) throw failure(result);
            return true;
          },
          async rename(id, title) {
            const result = await using(id, session => session.rename(title));
            if (!result.ok) throw failure(result);
            return result.value.title;
          },
          archive: (id, stopActivity = false) => ctx.uiWorkspace.archiveSession(id, {stopActivity}),
          unarchive: id => ctx.uiWorkspace.unarchiveSession(id),
          pin: id => ctx.uiWorkspace.pinSession(id),
          unpin: id => ctx.uiWorkspace.unpinSession(id),
          fork: id => ctx.uiWorkspace.forkSession(id),
          async models(id) {
            await face(id);
            const directory = ctx.modelDirectories.directoryFor(id);
            catalogs.set(id, directory);
            return directory.load();
          },
          async selectModel(id, selection) {
            const directory = catalogs.get(id) || ctx.modelDirectories.directoryFor(id);
            const result = await directory.select(selection);
            if (!result.ok) throw failure(result);
            return directory.load();
          },
          async permissions(id) {
            const catalog = await ctx.remote.permissionPresets.catalog();
            if (!catalog.ok) throw failure(catalog);
            const session = id ? await face(id) : null;
            return {options: catalog.value.options, current: session?.projections.faceOf('permissions').getSnapshot()?.currentValue ?? null};
          },
          async setPermission(id, preset) {
            const matched = await this.command(id, '/permission ' + preset);
            if (!matched) throw Error('宿主未提供访问模式指令');
            return true;
          },
          appearance({theme, tokens, fonts}) {
            if (theme === 'dark' || theme === 'light') ctx.theme.setTheme(theme);
            // The user's font choices from the settings page (the settings Host owns them; ui-theme is runtime-owned
            // here). A missing value restores the upstream default.
            if (fonts) for (const role of ['text', 'code', 'terminal']) {
              const font = fonts[role] || {}, size = Number.isInteger(font.size) ? font.size : FONT_DEFAULTS[role];
              try { ctx.theme.setFontSize(role, size); } catch { /* Outside the upstream range: keep the current size. */ }
              try { ctx.theme.setFontFamily(role, typeof font.family === 'string' ? font.family : ''); } catch { /* Keep. */ }
            }
            mirrorAppearance();
            syncOrb();
            if (tokens) {
              restoreTokens();
              restoreTokens = ctx.theme.overrideTokens('fundstrace', tokens);
            }
          },
        });
        window.dispatchEvent(new Event('fundstrace-embed-ready'));
      },
    };
  },
});
// Ported from the paired-preview settings surface: the parent page draws the
// FundsTrace-style overview; DSH owns plugin cards, task data, editors and RPC.
// Chinese with FundsTrace's own wording on top: upstream's 工作区 is one case here (工作区内修改 → 案件内修改). A language
// that falls back key by key to upstream's zh, so every other text stays upstream's.
const FT_LOCALE = 'zh-ftrace';
const FT_WORDS = {
  'permission': {'preset.workspaceWrite': '案件内修改'},
  'permission.access': {'preset.workspaceWrite': '案件内修改'},
  'chat': {'chat.deepDiving': '循迹思考中', 'chat.deepDivingFor': '循迹思考中，用时 {duration} ···'},
};
function fundstraceLocale(ctx) {
  try {
    if (!ctx.locale.getSnapshot().locales?.some?.(l => l.id === FT_LOCALE)) {
      ctx.locale.addLanguage({id: FT_LOCALE, label: '中文', fallback: 'zh'});
      for (const [ns, dict] of Object.entries(FT_WORDS)) { try { ctx.locale.register(ns, FT_LOCALE, dict); } catch { /* Registered by another frame. */ } }
    }
    ctx.locale.setLocale(FT_LOCALE);
    document.documentElement.lang = 'zh-CN';
  } catch { ctx.locale.setLocale('zh'); }
}
// Upstream ui-theme defaults (FONT_SIZE_SPECS), used when the settings page has no override.
const FONT_DEFAULTS = {text: 14, code: 11, terminal: 13};
// The panel's appearance variables, resolved in the panel page, for the restyled upstream composer.
// Map only semantic UI colors, leaving source documents and plugin artwork intact.
const lightRoles = {
  '--dsw-alias-label-primary': 'text-primary', '--dsw-alias-label-secondary': 'muted',
  '--dsw-alias-label-tertiary': 'muted', '--dsw-alias-link': 'accent-link',
  '--dsw-alias-button-primary-fill': 'action-fill', '--dsw-alias-button-primary-hover': 'action-hover',
  '--dsw-alias-label-primary-foreground': 'action-on', '--dsw-specific-bubble': 'selection-surface',
  '--dsw-alias-interactive-bg-hover': 'selection-surface', '--dsw-focus-ring-color': 'focus-ring',
};
const MIRRORED = ['accent', 'accent-link', 'action-fill', 'action-hover', 'action-on', 'muted', 'text-primary',
  'selection-surface', 'focus-ring', 'shadow-color', 'font-size-body', 'line-height-body', 'font-size-meta',
  'line-height-meta', 'composer-face', 'composer-edge', 'control-highlight', 'surface-raised', 'border', 'menu-shadow', 'interaction-ease',
  'scope-face', 'state-danger', 'state-warning', 'state-success', 'surface-control', 'border-strong', 'text-subtle'];
function mirrorAppearance() {
  try {
    const parentTheme = window.parent.document.documentElement.dataset.ftTheme;
    if (parentTheme) document.documentElement.dataset.ftTheme = parentTheme;
    const footer = window.parent.document.querySelector('footer');
    if (!footer) return;
    const style = window.parent.getComputedStyle(footer), root = document.documentElement.style;
    for (const name of MIRRORED) {
      const value = style.getPropertyValue('--' + name).trim();
      if (value) root.setProperty('--ft-' + name, value);
    }
  } catch { /* Not inside the FundsTrace panel. */ }
}

// The upstream composer keeps every interaction (quotes, @ references, / commands, attachments,
// drafts, history, queue and steer, stop, context meter); FundsTrace only lays it out as the
// confirmed capsule and tells the panel where its top edge is, so the case/canvas row sits on it.
function composerSkin(ctx, getActivity) {
  const C = 'html[data-ft-embed=""] [data-composer-card]';
  const expanded = `${C}:is(:not(:has([data-composer-placeholder])),:has([data-slot^="conversation.input.attach"] > :not(.ft-note-seat:empty)),:has([data-slot="conversation.input.plan"] > *))`;
  const style = document.createElement('style');
  style.textContent = [
    'html[data-ft-embed=""][data-ft-theme=light] body{' +
      Object.entries(lightRoles).map(([token,name])=>token+':var(--ft-'+name+')').join(';') + '}',
    // The maintainer dropped upstream's usage row (turns/steps/speed, tokens/cache, context ring) under the capsule
    // on 2026-12-09, so every phase keeps image 1's 12px gap below the capsule.
    'html[data-ft-embed=""] [data-composer-seat]{padding-top:30px!important;padding-bottom:12px!important}',
    'html[data-ft-embed=""] [data-composer-dock]{display:none!important}',
    // The panel's case/canvas row (29px) sits on the capsule's top edge; queued messages stack above that row (less the stack gap, plus 4px)
    // and tuck under it exactly as upstream tucks them under the capsule.
    'html[data-ft-embed=""] [data-conversation-variant=main] [data-composer-seat] [data-queue-dock]{margin-bottom:19px!important}',
    // Image 1: the capsule sits 11px from both panel edges; the right side gives back the scroller's stable gutter.
    'html[data-ft-embed=""] [data-content-phase]:not([data-content-phase=hero]) [data-slot="conversation.composer.bar"] > [class*="_root"]{padding-inline:11px max(0px,calc(11px - (100vw - 100%)))!important;padding-bottom:0!important}',
    `${C}{display:grid!important;grid-template-columns:44px minmax(0,1fr) auto;grid-template-areas:"attach draft trail";align-items:center;gap:0;`
      + 'min-height:44px;padding:0 8px 0 0!important;border-radius:35px!important;corner-shape:round!important;border:1px solid var(--ft-composer-edge)!important;'
      + 'background:var(--ft-composer-face)!important;box-shadow:0 3px 10px -5px var(--ft-shadow-color)!important;transition:border-radius .18s}',
    `${C} > :is([class*="_row"],[class*="_accessory"]),${C} [class*="_tools"]:not([hidden]){display:contents!important}`,
    `${C} [class*="_tools"][hidden]{display:none!important}`,
    // Upstream slot wrappers are display:contents, so their rendered children take the grid area.
    // The upstream width handles sit outside a narrow panel; clip keeps focus from scrolling the column sideways.
    `html[data-ft-embed=""] [data-conversation-content][data-conversation-variant=main]{overflow-x:clip}`,
    `${C} > [data-slot^="conversation.input.attach"], ${C} > [data-slot^="conversation.input.attach"] > *{grid-area:files;min-width:0}`,
    `${C} [data-input-scroll]{grid-area:draft;min-width:0;max-height:26px;padding:0!important;margin:0!important;overflow:hidden!important;scrollbar-width:thin}`,
    // The model choice reads as the confirmed text chooser (name and chevron, no icon).
    `${C} [data-slot="conversation.input.model"] button{display:inline-flex!important;align-items:center;gap:4px;min-height:28px;padding:0 5px!important;border-radius:7px!important;color:var(--ft-muted)!important;background:transparent!important;font-size:var(--ft-font-size-meta)!important;line-height:var(--ft-line-height-meta)!important;white-space:nowrap;max-width:none!important}`,
    `${C} [data-slot="conversation.input.model"] button:is(:hover,:focus-visible,[aria-expanded=true]){color:var(--ft-text-primary)!important;background:var(--ft-selection-surface)!important}`,
    `${C} [data-slot="conversation.input.model"] [class*="_triggerIcon"]{display:none!important}`,
    // An open chooser reads as selected (design), not as a focus ring.
    `${C} button[aria-expanded=true]:not(:focus-visible){outline:none!important;box-shadow:none!important}`,
    `${C} [data-slot="conversation.input.model"] button[aria-expanded=true]{outline:none!important;border-color:transparent!important}`,
    `${C} [data-slot="conversation.input.model"] [class*="_triggerLabel"]{display:inline!important;max-width:clamp(4.2em,26vw,15em);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}`,
    `${C} :is([data-composer-input],[data-composer-placeholder]){font-size:var(--ft-font-size-body)!important;line-height:var(--ft-line-height-body)!important;padding:3px 1px!important;min-height:0!important}`,
    `${C} [data-composer-placeholder]{color:transparent!important;inset:0 auto auto 0!important;white-space:nowrap}`,
    `${C} [data-composer-placeholder]::before{content:"询问循迹";color:var(--ft-muted)}`,
    `${expanded} [data-composer-placeholder]::before{content:"输入消息…"}`,
    // With attachments upstream drops its placeholder; the empty draft still reads 输入消息… as in the design.
    // An empty editor is "" or a lone paragraph with a line break; anything typed or referenced adds a span or a block.
    `${C}:not(:has([data-composer-placeholder])) [data-composer-input]:not(:has(span,img,[contenteditable=false]))::before{content:"输入消息…";position:absolute;inset:3px auto auto 1px;color:var(--ft-muted);pointer-events:none;white-space:nowrap}`,
    `${C} [data-composer-input]{position:relative}`,
    `${C}:not(:has([data-composer-placeholder])) [data-composer-input]:not(:has(span,img,[contenteditable=false])):focus::before,${C} [data-input-scroll]:focus-within [data-composer-placeholder]::before{color:var(--ft-text-primary)}`,
    `${C} [data-composer-input]{caret-color:var(--ft-accent-link);width:100%}`,
    `${C} [data-input-scroll] > *{width:100%}`,
    `${C} button[class*="_add"]{grid-area:attach;justify-self:center;width:40px!important;height:40px!important;border-radius:50%!important;color:var(--ft-text-primary)!important;background:transparent!important}`,
    `${C} [class*="_modes"]{grid-area:modes;display:none!important}`,
    `${C} > [class*="_row"] [data-slot="conversation.input.left"]{grid-area:left;display:none!important}`,
    `${C} [class*="_trailing"]{grid-area:trail;display:flex!important;align-items:center;gap:6px;min-width:0}`,
    `${C} [aria-label^="选择模型"] svg{width:13px!important;height:13px!important}`,
    `${C} [aria-label^="访问模式"] [class*="_chevron"]{display:none!important}`,
    // The model trigger ends in the confirmed design's small down chevron, which does not flip while the menu is open.
    `${C} [data-slot="conversation.input.model"] [class*="_trigger"] [class*="_chevron"]{display:none!important}`,
    `${C} [data-slot="conversation.input.model"] [class*="_trigger"]::after{content:"";flex:none;width:13px;height:13px;background:currentColor;-webkit-mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m7.8 9.6 4.2 4.5 4.2-4.5'/%3E%3C/svg%3E") center/contain no-repeat;mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m7.8 9.6 4.2 4.5 4.2-4.5'/%3E%3C/svg%3E") center/contain no-repeat}`,
    `${C} button[class*="_primary"]{width:28px!important;height:28px!important;border-radius:50%!important;background:var(--ft-action-fill)!important;color:var(--ft-action-on)!important;box-shadow:inset 0 1px #ffffff26}`,
    `${C} button[class*="_primary"]:hover:enabled{background:var(--ft-action-hover)!important}`,
    `${C} button[class*="_primary"]:disabled{background:color-mix(in srgb,var(--ft-action-fill) 32%,var(--ft-composer-face))!important;color:var(--ft-muted)!important;box-shadow:none;opacity:1!important}`,
    `${C} :is(button,[role=button]):focus-visible{outline:2px solid var(--ft-focus-ring)!important;outline-offset:2px}`,
    // Expanded: attachments, then the message, then the controls row (as the confirmed design).
    `${expanded}{grid-template-columns:30px auto minmax(0,1fr) auto;grid-template-areas:"files files files files" "draft draft draft draft" "attach modes left trail";`
      + 'align-items:start;min-height:108px;padding:3px 11px 6px 14px!important;border-radius:19px!important;row-gap:0}',
    `${expanded} [data-input-scroll]{max-height:92px;min-height:28px;margin-bottom:8px!important;overflow:auto!important}`,
    `${expanded} button[class*="_add"]{align-self:center;width:29px!important;height:29px!important;background:var(--ft-control-highlight)!important}`,
    `${expanded} [class*="_modes"]{display:flex!important;align-self:center;align-items:center;gap:4px}`,
    `${expanded} > [class*="_row"] [data-slot="conversation.input.left"]{display:flex!important;align-self:center;align-items:center;min-width:0}`,
    `${expanded} [class*="_trailing"]{align-self:center}`,
    `${expanded} button[class*="_primary"]{width:32px!important;height:32px!important}`,
    // Reference and command menus read on a solid FundsTrace surface.
    // The + / @ menus use the same pinned menu geometry as the confirmed design (21ea540 command-theme.css):
    // a frosted surface across the capsule, selection in the workbench's selection colour, selected icon in the link colour.
    'html[data-ft-embed=""] [data-composer-overlay]{--dsw-radius-lg:16px;--dsw-menu-surface-fill:color-mix(in srgb,var(--ft-surface-control) 64%,transparent);--dsw-specific-menu:var(--dsw-menu-surface-fill);'
      + '--dsw-menu-backdrop-filter:blur(40px) saturate(150%);--dsw-alias-interactive-bg-hover:var(--ft-selection-surface);'
      + '--dsw-elevation-prominent:0 0 0 .5px var(--ft-border-strong),0 3px 8px 0 #0000000a,0 0 20px 0 #0000000d}',
    'html[data-ft-embed=""] [data-composer-overlay] [role=option][aria-selected=true]{--dsw-alias-label-primary:var(--ft-text-primary);--dsw-alias-menu-icon:var(--ft-accent-link);--dsw-alias-label-tertiary:var(--ft-text-subtle);color:var(--ft-text-primary)}',
    // Access mode and model menus: the design's compact menu (4px inset, 12px corners, 32px rows, checked row in the selection colour).
    // A submenu is a surface wrapping a role=menu list: skin the surface once and leave the list bare (no double border).
    'html[data-ft-embed=""] [class*="_surface"][class*="_menu"] > [role=menu]{padding:0!important;border:0!important;border-radius:0!important;background:transparent!important;box-shadow:none!important}',
    'html[data-ft-embed=""] :is([role=menu]:not([class*="_surface"] > *),[class*="_surface"][class*="_menu"]):not([data-composer-overlay] *){padding:4px!important;border:1px solid var(--ft-border-strong)!important;border-radius:12px!important;background:var(--ft-surface-control)!important;box-shadow:var(--ft-menu-shadow)!important;-webkit-backdrop-filter:none!important;backdrop-filter:none!important}',
    'html[data-ft-embed=""] [role=menu]:not([data-composer-overlay] *) :is([role=menuitem],[role=menuitemradio],[role=menuitemcheckbox]){min-height:32px!important;padding:4px 8px!important;border-radius:7px!important;font-size:var(--ft-font-size-body)!important;gap:8px}',
    'html[data-ft-embed=""] [role=menu]:not([data-composer-overlay] *) :is([role=menuitem],[role=menuitemradio],[role=menuitemcheckbox]):is(:hover,:focus-visible,[aria-checked=true],[class*="_selected"]){background:var(--ft-selection-surface)!important;color:var(--ft-text-primary)!important}',
    'html[data-ft-embed=""] [role=menu]:not([data-composer-overlay] *) svg{width:15px;height:15px}',
    // Switches in composer menus follow the design's team switch (21ea540): action-fill track, text-primary knob when on.
    'html[data-ft-embed=""] [class*="_settingsMenu"] [role=switch][aria-checked=true]{background:var(--ft-action-fill)!important}',
    'html[data-ft-embed=""] [class*="_settingsMenu"] [role=switch][aria-checked=true] [class*="_thumb"]{background:var(--ft-text-primary)!important}',
    // Values and arrows in menu rows are secondary, as in the confirmed model menu.
    'html[data-ft-embed=""] [role=menu]:not([data-composer-overlay] *) [class*="_cellValue"]{color:var(--ft-text-subtle)!important;font-size:var(--ft-font-size-meta)!important}',
    'html[data-ft-embed=""] [role=menu]:not([data-composer-overlay] *) svg[class*="_cellChevron"]{width:12px;height:12px;color:var(--ft-text-subtle)}',
    `${C} [class*="_modes"] button{min-height:28px;padding:0 5px!important;border-radius:7px!important;background:transparent!important;color:var(--ft-muted)!important;font-size:var(--ft-font-size-meta)!important}`,
    `${C} [class*="_modes"] button:is(:hover,:focus-visible,[aria-expanded=true]){color:var(--ft-text-primary)!important;background:var(--ft-selection-surface)!important}`,
    ...attachmentTiles(),
    // Dragging files over the conversation: the design's dashed outline on the capsule instead of upstream's full-panel mask.
    // The mask stays in the page (upstream's drop handling is unchanged); it is only not drawn.
    'html[data-ft-embed=""] [role=status]:has(> [class*="_wrap"] > [class*="_illustration"]){visibility:hidden!important;background:none!important;-webkit-backdrop-filter:none!important;backdrop-filter:none!important}',
    'html[data-ft-embed=""]:has([role=status] > [class*="_wrap"] > [class*="_illustration"]) [data-conversation-variant=main] [data-composer-card]{outline:2px dashed var(--ft-accent)!important;outline-offset:2px}',
    // The capsule's corner change is motion only when the person allows it.
    '@media (prefers-reduced-motion:no-preference){html[data-ft-embed=""] [data-composer-card]{transition:border-radius .18s var(--ft-interaction-ease,ease)}}',
    '@media (forced-colors:active){html[data-ft-embed=""] [data-composer-card]{border-color:CanvasText!important}}',
    // The decorative seat and the elapsed text are siblings. Match the seat by
    // its role in the running row, independent of upstream CSS-module class names.
    `${RUNNING_ICON}{width:20px!important;height:20px!important;contain:none!important;overflow:visible!important;display:inline-grid!important;place-items:center!important;background:none!important;mask:none!important}`,
    `${RUNNING_ICON} > :not([data-ft-matrix-orb-host]){display:none!important}`,
    `${RUNNING_ICON}:not([data-ft-orb-active])::before{content:"";width:100%;height:100%;background:radial-gradient(circle,var(--ft-orb-ink,var(--ft-accent,currentColor)) 26%,transparent 30%) 0 0 / var(--ft-orb-pitch,33.3333%) var(--ft-orb-pitch,33.3333%)}`,
    `${RUNNING_ICON} > [data-ft-matrix-orb-host]{display:inline-grid;place-items:center;width:20px;height:20px}`,
  ].join('\n');
  document.head.append(style);
  // After a conversation-only reload, the dock's original appearance callback
  // belongs to the previous frame. Keep the output cards and work rows on the
  // same palette using this frame's theme service and the live panel setting.
  const syncPalette = () => {
    mirrorAppearance();
    const theme = document.documentElement.dataset.ftTheme;
    if (theme === 'light' || theme === 'dark') ctx.theme.setTheme(theme);
  };
  syncPalette();
  const stopTiles = tileProgress();
  const stopWording = plainWording();
  const orb = runningOrb(getActivity);
  // The panel restyles itself after it forwards an appearance change; follow its root so the capsule never lags.
  let themeWatch = null;
  try {
    themeWatch = new MutationObserver(() => { syncPalette(); orb.sync(); });
    themeWatch.observe(window.parent.document.documentElement, {attributes: true, attributeFilter: ['style', 'class', 'data-ft-theme', 'data-ft-accent', 'data-ft-translucency']});
  } catch { /* Not inside the FundsTrace panel. */ }
  // Tell the panel where the capsule's top edge is, so the case/canvas row stays attached to it.
  let reported = null;
  const report = () => {
    const seat = document.querySelector('[data-conversation-variant=main] [data-composer-seat]');
    const card = seat?.querySelector('[data-composer-card]');
    // A question or approval card takes the capsule's place (upstream composer block): the panel's row steps aside too.
    const blocked = Boolean(card) && !card.getClientRects().length;
    // The row rests on the topmost thing in the seat: queued messages, a question or approval card, else the capsule.
    // The row always rests on the capsule (image 1); queued messages stack above the row, see the seat CSS.
    const top = card && !blocked ? Math.round(innerHeight - card.getBoundingClientRect().top) : blocked ? 0 : null;
    // An open menu or popover over the capsule takes the case/canvas row's place while it is open.
    // An open menu or popover only hides the part of the case/canvas row it covers: report its rectangles.
    const menu = blocked;
    const holes = blocked ? [] : [...document.querySelectorAll('[role=listbox],[role=menu],[role=dialog],[class*="_surface"][class*="_menu"]')]
      .map(node => node.getBoundingClientRect()).filter(box => box.width && box.height)
      .map(box => [Math.floor(box.left), Math.floor(box.top), Math.ceil(box.right), Math.ceil(box.bottom)])
      // A list inside its menu surface is one hole, not a hole within a hole (even-odd would fill it back in).
      .filter((box, index, all) => !all.some((other, at) => at !== index && other[0] <= box[0] && other[1] <= box[1] && other[2] >= box[2] && other[3] >= box[3]
        && (other.join() !== box.join() || at < index)));
    // Upstream's usage row stays hidden; the panel shows its context ring and turn count beside the case/canvas row.
    const dock = seat?.querySelector('[data-composer-dock]');
    const ring = dock?.querySelector('[aria-label^="上下文已用"]');
    const stats = dock ? [...dock.querySelectorAll('[data-composer-stat] button[aria-label]')].map(node => node.getAttribute('aria-label')) : [];
    const usage = ring || stats.length ? {context: ring?.getAttribute('aria-label') || '', percent: Number(/(\d+(?:\.\d+)?)\s*%/.exec(ring?.getAttribute('aria-label') || '')?.[1] ?? NaN),
      turns: Number(stats.map(text => /(\d+)\s*轮/.exec(text)?.[1]).find(Boolean) ?? NaN), stats} : null;
    const key = top + '|' + menu + '|' + JSON.stringify(holes) + '|' + JSON.stringify(usage);
    if (key === reported) return;
    reported = key;
    try { window.parent.FundsComposerTop?.(window, top, menu, usage, holes); } catch { /* Panel not ready. */ }
  };
  let queued = 0;
  const soon = () => { if (!queued) queued = requestAnimationFrame(() => { queued = 0; report(); }); };
  const sizes = new ResizeObserver(report);
  const watch = new MutationObserver(() => {
    const card = document.querySelector('[data-conversation-variant=main] [data-composer-seat] [data-composer-card]');
    for (const node of [card, document.querySelector('[data-conversation-variant=main] [data-composer-seat]')]) {
      if (node && !node.dataset.ftWatched) { node.dataset.ftWatched = ''; sizes.observe(node); }
    }
    soon();
  });
  watch.observe(document.body, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['hidden', 'data-state', 'open', 'aria-label']});
  window.addEventListener('resize', report);
  ctx.effect(() => () => { stopTiles(); stopWording(); orb.stop(); cancelAnimationFrame(queued); style.remove(); sizes.disconnect(); watch.disconnect(); themeWatch?.disconnect(); window.removeEventListener('resize', report); }, 'fundstrace: composer skin');
  return orb.sync;
}

// Attachments read as the confirmed 56px tiles (21ea540): kind glyph and name, a progress ring with its
// percentage while the file uploads, the remove button once it is ready, thumbnails for images.
// Upstream still stages, uploads, retries and removes; only its cards are drawn this way.
function attachmentTiles() {
  const A = 'html[data-ft-embed=""] [data-composer-card] [data-slot="conversation.input.attachments"]';
  const card = `${A} [class*="_card"]`, image = `${A} [class*="_imageItem"]`;
  const tile = `${A} :is([class*="_card"],.ft-note-tile)`;
  const row = `${A}:has(.ft-note-tile)`;
  const rules = [
    `${A}{--ft-tile-face:color-mix(in srgb,var(--ft-text-primary) 7%,var(--ft-composer-face));--ft-tile-line:color-mix(in srgb,var(--ft-text-primary) 20%,var(--ft-composer-face))}`,
    `${row}{display:flex!important;align-items:center;gap:8px;flex-wrap:wrap;min-width:0;padding:6px 1px 4px;margin:0 0 0 -6px}`,
    `${row} > [class*="_rail"],${row} > [class*="_rail"] > [class*="_root"],${row} [role=group][class*="_rail"]{display:contents!important}`,
    '@property --ft-tile{syntax:"<integer>";inherits:true;initial-value:0}',
    '@keyframes ft-tile-read{from{--ft-tile:0}to{--ft-tile:99}}',
    `${A} > [class*="_rail"]{padding:6px 1px 4px!important;margin:0 0 0 -6px!important}`,
    `${A} [role=group][class*="_rail"]{padding:0!important}`,
    // Tiles wrap onto further rows (8px apart) instead of scrolling sideways, as in the confirmed reference.
    `${A} [role=group][class*="_rail"]{gap:8px!important;flex-wrap:wrap!important;overflow:visible!important}`,
    `${A} [class*="_arrow"]{display:none!important}`,
    `${A} [class*="_item"]{height:56px!important}`,
    `${tile}{position:relative;isolation:isolate;display:flex!important;flex-direction:column;justify-content:space-between;align-items:stretch!important;`
      + 'gap:0!important;width:56px!important;height:56px!important;padding:5px 6px 4px!important;border:0!important;border-radius:12px!important;corner-shape:round!important;background:var(--ft-tile-face)!important;box-shadow:inset 0 0 0 1px var(--ft-tile-line);overflow:hidden}',
    // Upstream's own file-type glyph (FileTypeIcon), only sized to the tile.
    `${card} [class*="_icon"]{width:24px!important;height:24px!important}`,
    `${card} [class*="_icon"] > svg{width:24px!important;height:24px!important}`,
    `${card} :is([class*="_body"],[class*="_retry"]){display:block!important;padding:0!important;min-width:0}`,
    // The name sits on the tile's bottom padding like the design (upstream's body keeps a taller line box).
    `${card} [class*="_body"]{display:block!important;flex:none!important;height:12px!important;min-height:0!important;line-height:12px!important;padding:0!important;margin:0!important;gap:0!important}`,
    `${card} [class*="_name"]{display:block;font-size:9px!important;line-height:12px!important;font-weight:400!important;color:var(--ft-muted)!important;padding:0!important}`,
    `${card} [class*="_meta"]{display:none!important}`,
    `${card} [class*="_metaFailed"]{display:block!important;font-size:9px!important;line-height:12px!important;color:var(--ft-state-danger)!important}`,
    `${card}:has([class*="_metaFailed"]) [class*="_name"]{display:none}`,
    `${card}:has([class*="_metaFailed"])::before{content:"读取失败";position:absolute;left:6px;bottom:4px;font-size:9px;line-height:12px;color:var(--ft-state-danger)}`,
    `${card}:has([class*="_metaFailed"]) [class*="_metaFailed"]{display:none!important}`,
    `${card} :is([class*="_progressTrack"],[class*="_spinner"]){display:none!important}`,
    // Uploading: a ring along the tile edge and its percentage at the top right (the actual share when upstream reports one).
    `${card}:has([class*="_progressTrack"],[class*="_spinner"])::after{content:"";position:absolute;inset:0;border-radius:12px;padding:2px;pointer-events:none;`
      + 'background:conic-gradient(var(--ft-accent) calc(var(--ft-tile) * 1%),transparent 0);'
      + '-webkit-mask:linear-gradient(#000 0 0) content-box exclude,linear-gradient(#000 0 0);mask:linear-gradient(#000 0 0) content-box exclude,linear-gradient(#000 0 0)}',
    `${card}:has([class*="_progressTrack"],[class*="_spinner"])::before{counter-reset:ft-tile var(--ft-tile);content:counter(ft-tile) "%";position:absolute;top:3px;right:3px;padding:0 2px;border-radius:5px;`
      + 'font-size:9px;line-height:15px;font-weight:600;font-variant-numeric:tabular-nums;color:var(--ft-accent-link);pointer-events:none}',
    `${card}:has([class*="_progressTrack"],[class*="_spinner"]):not([data-ft-read]){animation:ft-tile-read 1.1s ease-out forwards}`,
    `${card}:has([class*="_progressTrack"],[class*="_spinner"]) [class*="_remove"]{opacity:0!important;filter:blur(2px)}`,
    `${card}:has([class*="_progressTrack"],[class*="_spinner"]):is(:hover,:focus-within) [class*="_remove"]{opacity:1!important;filter:none}`,
    `${card}:has([class*="_progressTrack"],[class*="_spinner"]):is(:hover,:focus-within)::before{opacity:0}`,
    `${A} :is([class*="_remove"],.ft-note-tile .ft-note-icon){display:grid!important;place-items:center;top:3px!important;right:3px!important;width:16px!important;height:16px!important;border-radius:50%!important;color:var(--ft-text-primary)!important;background:color-mix(in srgb,var(--ft-text-primary) 12%,transparent)!important;opacity:1;transition:opacity .16s ease,filter .16s ease}`,
    `${A} :is([class*="_remove"],.ft-note-tile .ft-note-icon) svg{width:10px!important;height:10px!important}`,
    `${card}:has([class*="_metaFailed"]) [class*="_remove"]{color:var(--ft-state-danger)!important}`,
    `${image}{width:56px!important;height:56px!important}`,
    `${image} [class*="_thumbnail"]{width:56px!important;height:56px!important;border:0!important;border-radius:12px!important;box-shadow:inset 0 0 0 1px var(--ft-tile-line)}`,
    `${image} [class*="_remove"]{color:#fff!important;background:#222a3580!important}`,
    `${image} [class*="_progressTrack"]{left:6px!important;right:6px!important;bottom:4px!important}`,
    // A failed image looks like a failed file tile: plain tile, red text inside, remove button showing; clicking it still retries.
    `${image} [class*="_thumbnailFailed"]{position:relative;background:var(--ft-tile-face)!important;box-shadow:inset 0 0 0 1px var(--ft-tile-line);cursor:pointer}`,
    `${image} [class*="_thumbnailFailed"] :is(img,[class*="_failureGlyph"]){display:none!important}`,
    `${image} [class*="_thumbnailFailed"]::before{content:"读取失败";position:absolute;left:6px;bottom:4px;text-align:start;font-size:9px;line-height:12px;color:var(--ft-state-danger)}`,
    `${image}:has([class*="_thumbnailFailed"]) [class*="_remove"]{color:var(--ft-state-danger)!important;background:color-mix(in srgb,var(--ft-text-primary) 12%,transparent)!important}`,
    '@media (prefers-reduced-motion:reduce){html[data-ft-embed=""] [data-slot="conversation.input.attachments"] [class*="_card"]{animation:none!important;--ft-tile:99}}',
    `@media (forced-colors:active){${card}{border:1px solid CanvasText!important}}`,
  ];
  return rules;
}
// When upstream reports how much of a file has gone up, the ring and percentage show that share.
// Shorter wording for upstream texts in the panel; the upstream catalogs stay untouched and other languages are left alone.
const WORDING = new Map([
  ['通过共享任务板协调多个智能体的分工与进度，复杂任务表现更佳，token 开销也相应更高。', '多个智能体分工协作，复杂任务更稳，用量也更高。'],
]);
// SidebarRight consumes this reference-stable type snapshot when deciding
// which visited bodies to retain. Preserve registration, commands and cleanup.
function retainToolTabs({sidebarRightTabs: types}) {
  const entries=types.entries;
  if (typeof entries!=='function') return;
  const local=Object.hasOwn(types,'entries');
  const keep=new Set(['browser','terminal','files','text','changes-review']);
  let last, projected;
  const snapshot=function() {
    const current=entries.call(this);
    if (last!==current) {
      last=current;
      projected=current.map(t=>keep.has(t.kind) && !t.keepMounted ? {...t,keepMounted:true} : t);
    }
    return projected;
  };
  try { types.entries=snapshot; }
  catch { return; } // A sealed registry retains its upstream policy.
  return ()=>{
    if (types.entries===snapshot) {
      if (local) types.entries=entries;
      else delete types.entries;
    }
    projected=last=null;
  };
}

// Dragging a tab in upstream's dock (dockkit): a layer of motion over upstream's own gesture. Upstream still decides
// where the tab goes (a hit test of the pointer against the tabs' boxes, shown by its caret, data-dockkit-caret) and
// moves it on release; this only draws: the pressed tab comes away as a translucent copy that trails the pointer, and
// on release the copy is drawn into the tab's new place. In its own row the lifted tab keeps its place in the layout,
// and the gap is upstream's own answer worked out here the way upstream works it out (insertion before the first tab
// whose middle is right of the pointer, nothing for a drop that changes nothing) but over the tabs' laid-out boxes,
// without this layer's shifts: the tabs between the lifted tab and that place slide over by one place. At release we
// remove the visual offsets before the upstream hit test, so the gap is where the tab lands. Once the pointer leaves the row the row closes. Rows of other
// panes keep upstream's own caret line. Off when the person prefers reduced motion (upstream's own drag as before).
function tabMotion() {
  const style = document.createElement('style');
  style.textContent = [
    // Upstream's caret line gives way to the opened gap, only in the row this layer is arranging.
    'html[data-ft-tab-drag] [data-ft-tab-strip] [data-dockkit-caret]::before{opacity:0!important}',
    'html[data-ft-tab-drag] [data-ft-tab-lifted],html[data-ft-tab-drag] [data-ft-tab-landing]{opacity:0!important}',
    'html[data-ft-tab-drag] [data-ft-tab-shift]{transition:transform .2s cubic-bezier(.2,.8,.2,1)}',
    '.ft-tab-ghost{position:fixed!important;margin:0!important;z-index:2147483000;pointer-events:none;opacity:.82!important;'
      + 'border-radius:8px;box-shadow:0 8px 24px rgb(0 0 0 / .28),0 0 0 1px rgb(127 127 127 / .18);transition:scale .12s cubic-bezier(.2,.8,.2,1);will-change:translate}',
  ].join('\n');
  document.head.append(style);
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let press = null, drag = null, pointer = {x: 0, y: 0};
  const onDown = event => {
    const chip = event.target?.closest?.('[data-dockkit-tab]');
    press = chip && event.button === 0 ? {chip, x: event.clientX, rect: chip.getBoundingClientRect()} : null;
    pointer = {x: event.clientX, y: event.clientY};
  };
  const onMove = event => { pointer = {x: event.clientX, y: event.clientY}; };
  const dragging = chip => [...chip.classList].some(name => name.endsWith('_tabDragging'));
  const children = strip => [...strip.children];
  const isTab = node => node.hasAttribute('data-dockkit-tab');
  // Upstream's own test for "over this pane's tab row".
  const inRow = () => {
    const box = (drag.strip.closest('[data-dockkit-strip]') || drag.strip).getBoundingClientRect();
    return pointer.x >= box.left && pointer.x <= box.right && pointer.y >= box.top && pointer.y <= box.bottom;
  };
  function start(chip) {
    if (reduced.matches) return;
    const strip = chip.closest('[data-dockkit-strip-tabs]');
    if (!strip) return;
    const rect = chip.getBoundingClientRect();
    // One place in the row: from this tab's start to the next tab's (or from the previous tab's end, for the last).
    const items = children(strip), at = items.indexOf(chip);
    const next = items.slice(at + 1).find(isTab), prev = items.slice(0, at).reverse().find(isTab);
    const step = next ? next.getBoundingClientRect().left - rect.left : prev ? rect.right - prev.getBoundingClientRect().right : rect.width;
    const ghost = chip.cloneNode(true);
    for (const node of [ghost, ...ghost.querySelectorAll('*')]) for (const name of [...node.getAttributeNames()]) if (name.startsWith('data-dockkit') || name === 'id' || name === 'tabindex') node.removeAttribute(name);
    ghost.setAttribute('aria-hidden', 'true'); ghost.inert = true;
    // The copy is the tab as it looks at rest (upstream dims the dragged tab itself), on a solid ground.
    for (const name of [...ghost.classList]) if (name.endsWith('_tabDragging')) ghost.classList.remove(name);
    ghost.classList.add('ft-tab-ghost');
    const look = getComputedStyle(chip);
    let ground = 'Canvas';
    for (let node = strip; node && node !== document.documentElement; node = node.parentElement) {
      const color = getComputedStyle(node).backgroundColor;
      if (color && !/rgba\([^)]*,\s*0\)$/.test(color) && color !== 'transparent') { ground = color; break; }
    }
    const tint = look.backgroundColor;
    Object.assign(ghost.style, {left: rect.left + 'px', top: rect.top + 'px', width: rect.width + 'px', height: rect.height + 'px',
      background: 'linear-gradient(' + tint + ',' + tint + '),' + ground, color: look.color, translate: '0px 0px', scale: '1'});
    document.body.append(ghost);
    requestAnimationFrame(() => { ghost.style.scale = '1.02'; });
    chip.setAttribute('data-ft-tab-lifted', '');
    document.documentElement.setAttribute('data-ft-tab-drag', '');
    strip.setAttribute('data-ft-tab-strip', '');
    drag = {chip, id: chip.getAttribute('data-dockkit-tab'), strip, rect, step,
      offset: press?.chip === chip ? press.x - press.rect.left : rect.width / 2, x: rect.left, y: rect.top, frame: 0, landing: false, inside: true};
    const follow = () => {
      if (!drag || drag.landing) return;
      // Trails the pointer a little (the pull); along the row while near it, free once it leaves the row.
      const tx = pointer.x - drag.offset, near = Math.abs(pointer.y - (rect.top + rect.height / 2)) < rect.height * 1.5;
      const ty = near ? rect.top : pointer.y - rect.height / 2;
      drag.x += (tx - drag.x) * 0.35; drag.y += (ty - drag.y) * 0.35;
      ghost.style.translate = (drag.x - rect.left) + 'px ' + (drag.y - rect.top - 2) + 'px';
      arrange();
      drag.frame = requestAnimationFrame(follow);
    };
    drag.ghost = ghost;
    drag.frame = requestAnimationFrame(follow);
    arrange();
  }
  // Where a tab is laid out: its drawn box less this layer's shift (a translateX only; mid-transition included).
  const laidOut = node => {
    const box = node.getBoundingClientRect(), shift = new DOMMatrixReadOnly(getComputedStyle(node).transform).m41 || 0;
    return {left: box.left - shift, width: box.width};
  };
  function arrange() {
    if (!drag || drag.landing || drag.releasing) return;
    drag.inside = inRow();
    const items = children(drag.strip), from = items.indexOf(drag.chip);
    const tabs = items.filter(isTab), source = tabs.indexOf(drag.chip);
    // Upstream's answer over the laid-out row (dockkit insertionIndex, and no target for a drop in place).
    let to = -1;
    if (drag.inside) {
      let index = 0;
      for (const tab of tabs) { const box = laidOut(tab); if (pointer.x < box.left + box.width / 2) break; index++; }
      if (index !== source && index !== source + 1) to = index;
    }
    const first = to < 0 ? -1 : items.indexOf(tabs[Math.min(to, source)]), last = to < 0 ? -1 : items.indexOf(tabs[Math.max(to, source + 1) - 1]);
    const shiftOf = index => {
      if (index === from) return 0;
      // The tabs between the lifted one and its new place move over by one place (with the slots between them).
      if (to > source) return index > from && index <= last ? -drag.step : 0;
      if (to >= 0) return index >= first && index < from ? drag.step : 0;
      // Over the row with nothing to change: the gap stays where the tab was. Off the row it closes.
      return !drag.inside && index > from ? -drag.step : 0;
    };
    items.forEach((node, index) => {
      const shift = shiftOf(index), next = shift ? 'translateX(' + shift + 'px)' : '';
      if (node.style.transform === next) return;
      node.setAttribute('data-ft-tab-shift', '');
      node.style.transform = next;
    });
  }
  // Back to rest: the row this layer arranged.
  function rest(instant) {
    const reset = [...document.querySelectorAll('[data-ft-tab-shift]')];
    for (const node of reset) { if (instant) node.style.transition = 'none'; node.style.transform = ''; node.removeAttribute('data-ft-tab-shift'); }
    if (instant) requestAnimationFrame(() => { for (const node of reset) node.style.transition = ''; });
    for (const node of document.querySelectorAll('[data-ft-tab-strip]')) node.removeAttribute('data-ft-tab-strip');
  }
  const unmark = () => { for (const node of document.querySelectorAll('[data-ft-tab-lifted],[data-ft-tab-landing]')) { node.removeAttribute('data-ft-tab-lifted'); node.removeAttribute('data-ft-tab-landing'); } };
  function settle() {
    if (!drag || drag.landing) return;
    const current = drag;
    current.landing = true;
    cancelAnimationFrame(current.frame);
    // Upstream moves the tab on release, in the same change that ends its drag: the row goes back to rest now, and two
    // frames later the tab's new place is laid out.
    rest(true);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      const landed = document.querySelector('[data-dockkit-tab="' + CSS.escape(current.id) + '"]');
      // Unseen where it now is until the copy arrives.
      landed?.setAttribute('data-ft-tab-landing', '');
      const at = landed?.getBoundingClientRect();
      const done = () => {
        current.ghost.remove();
        if (drag === current) { drag = null; unmark(); document.documentElement.removeAttribute('data-ft-tab-drag'); }
      };
      const now = getComputedStyle(current.ghost).translate;
      // Drawn in: fast at first, settling without overshoot or change of shape.
      const motion = at && at.width
        ? current.ghost.animate([{translate: now === 'none' ? '0px 0px' : now, scale: '1.02'}, {translate: (at.left - current.rect.left) + 'px ' + (at.top - current.rect.top) + 'px', scale: '1'}],
          {duration: 220, easing: 'cubic-bezier(.16,1,.3,1)', fill: 'forwards'})
        : current.ghost.animate([{opacity: 0.9}, {opacity: 0}], {duration: 120, fill: 'forwards'});
      motion.finished.then(done, done);
    }));
  }
  const watch = new MutationObserver(records => {
    for (const record of records) {
      const node = record.target;
      if (record.attributeName === 'class' && node.hasAttribute?.('data-dockkit-tab')) {
        if (dragging(node) && !drag) start(node);
        else if (drag && node === drag.chip && !dragging(node)) settle();
      }
    }
    arrange();
  });
  watch.observe(document.documentElement, {subtree: true, childList: true, attributes: true, attributeFilter: ['class', 'data-dockkit-caret']});
  addEventListener('pointerdown', onDown, true);
  addEventListener('pointermove', onMove, {capture: true, passive: true});
  // Before upstream's own release handling (capture), restore the measured boxes. Afterwards,
  // settle in case the end of upstream's drag was not seen on the tab itself.
  const end = () => {
    if (!drag || drag.landing) return;
    const current = drag;
    // A transition can still be halfway across a neighbour (including
    // when the pointer has already returned to its original position).
    current.releasing = true;
    rest(true);
    setTimeout(() => { if (drag === current) settle(); }, 0);
  };
  addEventListener('pointerup', end, true);
  addEventListener('pointercancel', end, true);
  return () => {
    watch.disconnect(); style.remove();
    removeEventListener('pointerdown', onDown, true); removeEventListener('pointermove', onMove, true);
    removeEventListener('pointerup', end, true); removeEventListener('pointercancel', end, true);
    if (drag) { cancelAnimationFrame(drag.frame); drag.ghost.remove(); drag = null; }
    rest(true); unmark();
    document.documentElement.removeAttribute('data-ft-tab-drag');
  };
}

function plainWording() {
  const inEditableOrContent = el => Boolean(el && (
    el.isContentEditable
    || el.closest?.('[data-composer-input],input,textarea,code,pre,blockquote,[data-chat-flow-kind]')
  ));
  const rewrite = node => {
    const parent = node.parentElement;
    if (!parent) return;
    const raw = node.data;
    if (inEditableOrContent(parent)) return;
    const mapped = WORDING.get(raw.trim());
    if (mapped && raw !== mapped) node.data = mapped;
  };
  const swap = root => {
    if (!root) return;
    if (root.nodeType === Node.TEXT_NODE) { rewrite(root); return; }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) rewrite(node);
  };
  const watch = new MutationObserver(records => {
    for (const record of records) {
      if (record.type === 'characterData') rewrite(record.target);
      else for (const node of record.addedNodes) swap(node);
    }
  });
  swap(document.body);
  watch.observe(document.body, {childList: true, subtree: true, characterData: true});
  return () => watch.disconnect();
}

// Upstream owns the timer, its accessible status and the shimmer copy. Replace
// only the known prefix in this status row, leaving duration and transcript alone.
function labelRunningStatus(seat, label) {
  const status = seat.closest('[data-chat-running]').querySelector(':scope > [role=status]');
  const text = seat.nextElementSibling;
  for (const root of [status, text]) {
    if (!root) continue;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const next = node.data.replace(RUNNING_PREFIX, label);
      if (node.data !== next) node.data = next;
    }
  }
  for (const copy of text?.querySelectorAll('[data-shimmer-text]') || []) {
    const raw = copy.getAttribute('data-shimmer-text'), next = raw.replace(RUNNING_PREFIX, label);
    if (next !== raw) copy.setAttribute('data-shimmer-text', next);
  }
}

function runningOrb(getActivity) {
  let mountFn = null, disposed = false, loading = false, retryAt = 0, attempts = 0;
  const mounted = new Map();
  const teardownOne = (host, entry) => {
    try { entry.ctrl.destroy(); } catch { /* Already torn down. */ }
    entry.slot.remove();
    host.removeAttribute('data-ft-orb-active');
    mounted.delete(host);
  };
  const ensureModule = () => {
    if (disposed || mountFn || loading || Date.now() < retryAt) return;
    loading = true;
    const req = attempts === 0 && PREWARM_ORB
      ? PREWARM_ORB
      : loadRenderer(attempts === 0 ? '/__agent/ui/navigation/matrix-orb.js' : '/__agent/ui/navigation/matrix-orb.js?retry=' + attempts, 'mountMatrixOrb');
    attempts++;
    req.then(mod => {
      loading = false;
      if (disposed) return;
      if (typeof mod?.mountMatrixOrb === 'function') { mountFn = mod.mountMatrixOrb; sync(); }
      else retryAt = Date.now() + 1500;
    }, () => {
      loading = false;
      retryAt = Date.now() + 1500;
    });
  };
  const sync = () => {
    if (disposed) return;
    const hosts = document.querySelectorAll(RUNNING_ICON);
    const act = getActivity?.() || orbActivity('thinking', 3);
    for (const [host, entry] of mounted) {
      if (!host.isConnected || !host.matches(RUNNING_ICON) || entry.slot.parentNode !== host) teardownOne(host, entry);
      else entry.ctrl.set(act);
    }
    if (!mountFn && hosts.length) ensureModule();
    for (const host of hosts) {
      labelRunningStatus(host, act.label);
      if (mounted.has(host)) continue;
      if (!mountFn) {
        host.style.setProperty('--ft-orb-pitch', (100 / act.density) + '%');
        host.style.setProperty('--ft-orb-ink', act.state === 'waiting' ? 'var(--ft-state-warning)' : act.state === 'composing' ? 'var(--ft-state-success)' : 'var(--ft-accent)');
        continue;
      }
      const slot = document.createElement('span');
      slot.setAttribute('data-ft-matrix-orb-host', '');
      let ctrl = null;
      try {
        ctrl = mountFn(slot, {size: 20, maxDensity: 6, state: act.state, density: act.density, glow: true});
        if (!slot.querySelector('svg[data-ft-matrix-orb]')) throw Error('matrix orb svg missing');
        host.append(slot);
        host.setAttribute('data-ft-orb-active', '');
        mounted.set(host, {slot, ctrl});
      } catch {
        try { ctrl?.destroy?.(); } catch { /* Ignore. */ }
        slot.remove();
        host.removeAttribute('data-ft-orb-active');
      }
    }
  };
  ensureModule();
  const watch = new MutationObserver(sync);
  watch.observe(document.body, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class', 'data-shimmer-text']});
  const timer = setInterval(sync, 1000);
  return {
    sync,
    stop() {
      disposed = true;
      clearInterval(timer);
      watch.disconnect();
      for (const [host, entry] of [...mounted]) teardownOne(host, entry);
    },
  };
}

// A saved web page (.html) with the pictures and styles that lie beside it: no scripts, no frames, and nothing from
// outside. An outside picture shows its address instead.
const PAGE_POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; media-src data:; form-action 'none'; base-uri 'none'";
const PAGE_LEFT_OUT = 'script,base,meta,link,iframe,frame,object,embed,portal,fencedframe,template';
const PAGE_FILES = 64, PAGE_BYTES = 32 * 1024 * 1024;
async function stillPage(bytes, read) {
  const decode = data => { try { return new TextDecoder('utf-8', {fatal: true}).decode(data); } catch { return new TextDecoder('gb18030').decode(data); } };
  const parse = text => new DOMParser().parseFromString(text, 'text/html');
  const doc = parse(decode(bytes));
  let files = 0, total = bytes.byteLength;
  // A file beside the page, or null: another scheme, an absolute path, one too many, or not there.
  const beside = async (reference, folder = '') => {
    const name = String(reference ?? '').trim().replace(/[?#].*$/s, '');
    if (!name || /^(?:[a-z][a-z\d+.-]*:|[/\\])/i.test(name) || files >= PAGE_FILES) return null;
    files++;
    try {
      const data = await read(folder + decodeURIComponent(name));
      total += data.byteLength;
      return total > PAGE_BYTES ? null : data;
    } catch { return null; }
  };
  const inline = async (reference, folder) => {
    if (/^\s*data:/i.test(reference ?? '')) return reference;
    const data = await beside(reference, folder);
    if (!data) return null;
    const ending = /\.([a-z\d]+)(?:[?#]|$)/i.exec(reference)?.[1].toLowerCase();
    const type = {svg: 'image/svg+xml', jpg: 'image/jpeg', mp4: 'video/mp4', mp3: 'audio/mpeg', woff: 'font/woff', woff2: 'font/woff2'}[ending] ?? 'image/' + ending;
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result); reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(new Blob([data], {type}));
    });
  };
  const styled = async (css, folder = '') => {
    let out = '', at = 0;
    for (const found of css.matchAll(/url\(\s*(["']?)([^"')]+)\1\s*\)/gi)) {
      out += css.slice(at, found.index) + 'url("' + (await inline(found[2], folder) ?? 'data:,') + '")';
      at = found.index + found[0].length;
    }
    return out + css.slice(at);
  };
  for (const node of doc.querySelectorAll('style')) node.textContent = await styled(node.textContent);
  for (const node of doc.querySelectorAll('[style]')) node.setAttribute('style', await styled(node.getAttribute('style')));
  for (const link of doc.querySelectorAll('link[rel~=stylesheet i][href]')) {
    const href = link.getAttribute('href'), data = await beside(href);
    if (!data) continue;
    const style = doc.createElement('style');
    style.textContent = await styled(decode(data), href.replace(/[?#].*$/s, '').replace(/[^/]*$/, ''));
    link.replaceWith(style);
  }
  for (const node of doc.querySelectorAll('img,source,video,audio,track,input[src]')) {
    node.removeAttribute('srcset');
    if (node.hasAttribute('poster')) node.setAttribute('poster', await inline(node.getAttribute('poster')) ?? 'data:,');
    if (!node.hasAttribute('src')) continue;
    const src = node.getAttribute('src'), shown = await inline(src);
    if (shown) node.setAttribute('src', shown);
    else if (node.localName === 'img') { const text = doc.createElement('span'); text.textContent = src; node.replaceWith(text); }
    else node.removeAttribute('src');
  }
  for (const node of doc.querySelectorAll('*')) for (const name of ['href', 'xlink:href', 'ping', 'background', 'action', 'formaction', 'http-equiv']) {
    const value = node.getAttribute(name);
    if (value === null || value.startsWith('#')) continue;
    if (name === 'href' && node.localName === 'a' && !node.title) node.title = value;
    const picture = /href$/.test(name) && node.localName === 'image' ? await inline(value) : null;
    if (picture) node.setAttribute(name, picture); else node.removeAttribute(name);
  }
  // Written out and read again until nothing left out comes back from the way it was written.
  let clean = doc;
  for (let i = 0; ; i++) {
    const out = clean.querySelectorAll(PAGE_LEFT_OUT);
    if (i && !out.length) break;
    if (i > 5) throw Error('This page keeps bringing back what was left out');
    for (const node of out) node.remove();
    clean = parse('<!doctype html>' + clean.documentElement.outerHTML);
  }
  return '<!doctype html><meta http-equiv="Content-Security-Policy" content="' + PAGE_POLICY + '">' + clean.documentElement.outerHTML;
}
// The page may not load an outside picture (gateway.mjs, contentPolicy) and upstream then shows its caption alone. Its
// address goes beside the caption, and opens like any outside link: after the user has agreed.
function outsidePictures() {
  const missing = event => {
    const picture = event.target, src = picture?.localName === 'img' && picture.src;
    if (!src || !/^https?:/i.test(src) || new URL(src).origin === location.origin) return;
    // The caption takes the place of the picture and whatever upstream had wrapped around it.
    const places = [];
    for (let node = picture; node.parentElement && places.length < 6; node = node.parentElement) places.push([node.parentElement, [...node.parentElement.children].indexOf(node)]);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      const [seat, at] = places.find(([parent]) => parent.isConnected) ?? [], caption = seat?.children[at];
      if (caption?.localName !== 'span' || !/_imageAlt/.test(caption.className)) return;
      caption.dataset.ftPicture = src; caption.setAttribute('role', 'link'); caption.tabIndex = 0;
    }));
  };
  const open = event => {
    const src = event.target.closest?.('[data-ft-picture]')?.dataset.ftPicture;
    if (src && (event.type === 'click' || event.key === 'Enter')) window.open(src, '_blank', 'noopener,noreferrer');
  };
  document.addEventListener('error', missing, true);
  for (const type of ['click', 'keydown']) document.addEventListener(type, open);
  return () => {
    document.removeEventListener('error', missing, true);
    for (const type of ['click', 'keydown']) document.removeEventListener(type, open);
  };
}
function savedPage(ctx, {createElement, useEffect, useState}) {
  return function SavedPage({content, resourceAddress, useTabInfo, addResource, setResources}) {
    const {tab} = useTabInfo();
    const [shown, setShown] = useState(null);
    const data = content.kind === 'bytes' ? content.data : null;
    useEffect(() => {
      if (!data) return;
      const over = new AbortController(), stop = AbortSignal.any([over.signal, tab.signal]);
      const [, session, path] = /^dsh-resource:\/\/file\/session\/([^/]+)\/(.+)$/.exec(resourceAddress) ?? [];
      const base = path?.split('/').map(decodeURIComponent).join('/');
      setResources([]);
      stillPage(data, async name => {
        const result = await ctx.remote.workspaceFiles.readBytes(decodeURIComponent(session), name, {baseFile: base}, stop);
        if (!result.ok) throw Error(result.error.message);
        addResource('dsh-resource://file/session/' + session + '/' + result.value.absolutePath.replace(/\\/g, '/').split('/').map(part => encodeURIComponent(part).replace(/%3A/gi, ':')).join('/'));
        return result.value.data;
      }).then(html => { if (!stop.aborted) setShown({data, html}); }, () => { if (!stop.aborted) setShown({data}); });
      return () => over.abort();
    }, [data, resourceAddress]);
    if (!data || shown?.data !== data) return null;
    if (shown.html === undefined) return createElement('p', {role: 'alert', style: {margin: 0, padding: 10}}, '暂时无法打开这个网页文件。');
    return createElement('iframe', {title: 'HTML 预览', sandbox: '', srcDoc: shown.html, 'data-html-preview': '',
      style: {display: 'block', width: '100%', height: '100%', minHeight: 240, border: 'none', background: 'var(--dsw-alias-bg-base)'}});
  };
}

function tileProgress() {
  const sync = () => {
    for (const bar of document.querySelectorAll('[data-slot="conversation.input.attachments"] [class*="_card"] [class*="_progressBar"][style]')) {
      const value = Math.max(0, Math.min(99, Math.round(parseFloat(bar.style.width) || 0)));
      const tile = bar.closest('[class*="_card"]');
      tile.dataset.ftRead = ''; tile.style.setProperty('--ft-tile', String(value));
    }
  };
  const watch = new MutationObserver(sync);
  watch.observe(document.body, {subtree: true, childList: true, attributes: true, attributeFilter: ['style']});
  return () => watch.disconnect();
}

function mountManagement(ctx, mode) {
  const parentOrigin = location.origin;
  // Only the FundsTrace panel (same gateway origin) may host the managers; a cross-origin parent throws here.
  let parentHere = false;
  try { parentHere = window.parent !== window && window.parent.location.origin === parentOrigin; } catch { parentHere = false; }
  if (!parentHere) return;
  fundstraceLocale(ctx);
  const tell = type => window.parent.postMessage({type: 'fundstrace-settings:' + type}, parentOrigin);
  const send = (type, payload = {}) => window.parent.postMessage({type: 'fundstrace-schedule:' + type, ...payload}, parentOrigin);
  // In the plugin view the outer dock creates the iframe on behalf of the
  // feature document. Read that same-origin owner directly, just as in preview.
  const owner = window.parent;
  let restoreColors;
  function theme() {
    const doc = owner.document;
    const light = doc.documentElement.dataset.ftTheme === 'light';
    ctx.theme.setTheme(light ? 'light' : 'dark');
    restoreColors?.();
    restoreColors = null;
    if (!light) return;
    const style = owner.getComputedStyle(doc.documentElement);
    const tokens = {};
    for (const [token,name] of Object.entries(lightRoles)) {
      const value = style.getPropertyValue('--'+name).trim();
      if (value && CSS.supports('color',value)) tokens[token]={light:value,dark:value};
    }
    restoreColors = ctx.theme.overrideTokens('fundstrace-management',tokens);
  }
  theme();
  owner.addEventListener('funds-appearance-change', theme);
  ctx.effect(() => () => { owner.removeEventListener('funds-appearance-change',theme); restoreColors?.(); }, 'fundstrace: manager theme');
  const shell = document.createElement('style');
  // Only the selected global panel shows; overlays and confirmations stay operable.
  shell.textContent = [
    'div:has(>[data-shell-overlay]){grid-template-columns:0 minmax(0,1fr) 0!important}',
    'div:has(>[data-shell-overlay])>:not(:has(>[data-global-panel])):not([data-shell-overlay]){display:none!important}',
    '[data-global-panel]{min-width:0}',
    '[data-plugin-header-part=title],[data-plugin-header-part=intro]{display:none}',
    // Upstream's Shell tool setting has no effect here (the Agent shell tools are disabled); it stays hidden.
    // Other upstream plugins stay listed, off by default.
    '[data-plugin-item=shell]{display:none!important}',
  ].join('\n');
  document.head.append(shell);
  ctx.effect(() => () => shell.remove(), 'fundstrace: manager shell');
  if (mode === 'plugins') {
    ctx.inject(['pluginNavigation'], child => {
      child.pluginNavigation.openList();
      // Third-party plugins are not shipped with FundsTrace: adding or installing one needs an explicit confirmation.
      const guard = event => {
        const control = event.target.closest?.('button,[role=menuitem]');
        if (!control) return;
        const label = (control.getAttribute('aria-label') || control.textContent || '').trim();
        if (!/^添加插件/.test(label) && !control.closest('[role=menu]')?.textContent.includes('安装')) return;
        if (window.confirm('第三方插件不随循迹发布，可能联网或读取本机文件。确定要继续添加或安装吗？')) return;
        event.preventDefault();
        event.stopImmediatePropagation();
      };
      document.addEventListener('click', guard, true);
      // Opening the route can precede both the theme presenter and the
      // plugin inventory. Include the empty and error states, not the skeleton.
      let paint;
      const ready = () => {
        paint = null;
        const panel = document.querySelector('[data-plugin-panel]');
        if (!panel || panel.getAttribute('aria-busy') !== 'false' || panel.querySelector('[data-plugin-loading]')) return;
        const scheme = owner.document.documentElement.dataset.ftTheme;
        if (scheme && document.documentElement.style.colorScheme !== scheme) return;
        watch.disconnect();
        tell('ready');
      };
      // The first committed panel can still be idle before the list starts its read.
      const check = () => { paint ??= requestAnimationFrame(ready); };
      const watch = new MutationObserver(check);
      watch.observe(document.body, {subtree:true, childList:true, attributes:true, attributeFilter:['aria-busy']});
      watch.observe(document.documentElement, {attributes:true, attributeFilter:['style']});
      check();
      child.effect(() => () => {
        watch.disconnect();
        if (paint != null) cancelAnimationFrame(paint);
        document.removeEventListener('click', guard, true);
        tell('unavailable');
      });
    });
    return;
  }
  ctx.inject(['remote', 'remote.schedule', 'layout', 'remoteAccess'], child => {
    child.remoteAccess.whenAccess('schedule/catalog', function* () {
      let closed = false, version = 0, loading = false, wantHistory = false, historyVersion = 0;
      let catalog = [], deliveries = new Map(), cursors = new Map(), partial = false, reading = false;
      const publishHistory = (error = false) => { if (!closed) send('history', {records: [...deliveries.values()], more: cursors.size > 0, partial, error}); };
      async function readHistory(reset) {
        if (reset) {
          historyVersion++; deliveries = new Map(); partial = false;
          cursors = new Map(catalog.filter(t => t.lastDelivery).map(t => [t.id, undefined]));
        }
        if (reading || closed) return;
        const token = historyVersion;
        reading = true;
        try {
          for (const [id, before] of [...cursors]) {
            const result = await child.remote.schedule.history({id, limit: 50, ...(before ? {before} : {})});
            if (closed || token !== historyVersion) return;
            if (!result.ok) throw Error('History unavailable');
            const page = result.value;
            if ('code' in page) { cursors.delete(id); partial = true; continue; }
            const task = catalog.find(row => row.id === id);
            for (const record of page.records) deliveries.set(id + '/' + record.messageId, {name: task.title, deliveredAt: record.deliveredAt});
            partial ||= page.earlierRecordsUnavailable || page.earlierRecordsPruned;
            if (page.nextBefore) cursors.set(id, page.nextBefore); else cursors.delete(id);
          }
          publishHistory();
        } catch { if (token === historyVersion) publishHistory(true); }
        finally { reading = false; if (!closed && token !== historyVersion) void readHistory(false); }
      }
      async function refresh() {
        version++;
        if (loading) return;
        loading = true;
        try {
          for (;;) {
            const token = version;
            let result;
            try { result = await child.remote.schedule.catalog(); } catch { result = null; }
            if (closed) return;
            if (token !== version) continue;
            if (!result?.ok) { catalog = []; historyVersion++; cursors.clear(); deliveries.clear(); send('error'); return; }
            catalog = result.value;
            tell('ready');
            send('catalog', {tasks: catalog.map(t => ({id: t.id, name: t.title, status: t.status, kind: t.kind, scheduledAt: t.scheduledAt}))});
            if (wantHistory) void readHistory(true);
            return;
          }
        } finally { loading = false; }
      }
      function command(event) {
        if (event.source !== window.parent || event.origin !== parentOrigin) return;
        switch (event.data?.type) {
          case 'fundstrace-schedule:read': void refresh(); break;
          case 'fundstrace-schedule:history': wantHistory = true; void readHistory(true); break;
          case 'fundstrace-schedule:more': void readHistory(false); break;
          case 'fundstrace-schedule:manage':
            try { child.layout.selectPanel('schedules'); send('manager'); } catch { send('manage-error'); }
            break;
        }
      }
      window.addEventListener('message', command);
      yield () => window.removeEventListener('message', command);
      yield child.remote.$on('schedule/changed', refresh);
      yield () => { closed = true; historyVersion++; send('denied'); tell('unavailable'); };
      void refresh();
    });
  });
}
