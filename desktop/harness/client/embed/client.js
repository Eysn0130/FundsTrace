// FundsTrace embeds the official Harness conversation view in its own Agent panel.
// The panel (same origin, parent frame) keeps the confirmed chrome: sidebar,
// composer, model and access choosers, avatar and case/canvas scope. This plugin
// hides the upstream chrome through public slots and exposes public client
// services (sessions, workspaces, model directories, permission presets,
// theme, locale) to that panel. Messages, Markdown, streaming events, tool,
// approval, question, subagent and job views stay upstream.
window.__ModuleLoader__.load({
  id: '@fundstrace/embed',
  factory(require) {
    const source = 'controllerOperation';
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    const failure = result => Error(result?.error?.message || result?.error?.code || '操作未受理');
    return {
      inject: ['slots', 'sessions', 'workspaces', 'uiWorkspace', 'theme', 'locale', 'modelDirectories', 'remote', 'remote.permissionPresets', 'sidebarRight', 'conversation'],
      apply(ctx) {
        // The Agent panel's 插件 and 自动化 pages host the official managers in this frame.
        const managed = {'#fundstrace-plugins': 'plugins', '#fundstrace-schedules': 'schedules'}[location.hash];
        if (managed) return mountManagement(ctx, managed);
        const Empty = () => null;
        // Each replaced surface has a FundsTrace counterpart in the parent panel.
        for (const name of ['sidebar', 'conversation.header',
          'conversation.hero.brand.mark', 'conversation.hero.workspace', 'conversation.hero.agentPreset']) {
          ctx.slots.inject(name, () => ctx.slots.register({name, priority: -100}, Empty));
        }
        const previewing = location.hash.startsWith('#ft-preview=');
        document.documentElement.dataset.ftEmbed = previewing ? 'preview' : '';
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
          // Messages scrolled under the panel header (avatar and buttons) fade out instead of showing through it.
          'html[data-ft-embed=""] [data-conversation-scroll]{-webkit-mask-image:linear-gradient(to bottom,transparent 0,transparent calc(var(--agent-chrome-inset,0px) - 2px),#000 calc(var(--agent-chrome-inset,0px) + 14px));mask-image:linear-gradient(to bottom,transparent 0,transparent calc(var(--agent-chrome-inset,0px) - 2px),#000 calc(var(--agent-chrome-inset,0px) + 14px))}',
          'html[data-ft-embed] [data-content-phase]:not([data-content-phase=hero]) [data-composer-seat]{padding-bottom:var(--agent-composer-inset,0px)}',
        ].join('\n');
        if (previewing) style.textContent += [
          '',
          // The left main area shows only the native file preview and diff column.
          'html[data-ft-embed=preview] [data-conversation-content]{display:none!important}',
          'html[data-ft-embed=preview] [data-sidebar-collapsed]{grid-template-columns:0 0 minmax(0,1fr)!important}',
          'html[data-ft-embed=preview] [data-sidebar-collapsed]>:not([data-rightbar-col]){visibility:hidden;overflow:hidden}',
          'html[data-ft-embed=preview] [data-rightbar-col]{width:auto!important;max-width:none!important;min-width:0!important}',
          // The file view keeps tab switching and viewer tools; layout, terminal/browser/file-tree entries and internal paths stay hidden.
          'html[data-ft-embed=preview] :is([data-dockkit-add-tab],[data-dockkit-split-button],[data-sidebar-right-mode],[data-sidebar-right-toggle],[data-files-navigator-toggle]){display:none!important}',
          'html[data-ft-embed=preview] [data-path-label] [class*="_directory"]{display:none!important}',
          // The FundsTrace file bar replaces the tab strip and the viewer's own path, reload and file-switch row.
          'html[data-ft-embed=preview] [data-dockkit-strip]{display:none!important}',
          // Reading column (760 wide, 32 aside; 16 under 600) and comparison rows in FundsTrace state surfaces.
          'html[data-ft-embed=preview] [data-document-markdown]{max-width:760px;margin-inline:auto!important;padding-inline:32px!important;box-sizing:content-box}',
          '@media (max-width:600px){html[data-ft-embed=preview] [data-document-markdown]{padding-inline:16px!important}}',
          'html[data-ft-embed=preview] [data-diff-line=add]{background:var(--ft-success-surface)!important}',
          // The upstream sheet draws a light canvas; in the dark appearance it is shown as its dark counterpart.
          'html[data-ft-embed=preview][data-ft-dark] [data-excel-preview]{filter:invert(.88) hue-rotate(180deg)}',
          'html[data-ft-embed=preview] [data-diff-line=del]{background:var(--ft-danger-surface)!important}',
          'html[data-ft-embed=preview] [data-changes-review]>:has([data-review-file]),html[data-ft-embed=preview] [data-document-preview]>:has(>[data-textpreview-path]){display:none!important}',
          'html[data-ft-embed=preview] [data-rightbar-col] [style*="--dsh-sidebar-right-panel-width"]{--dsh-sidebar-right-panel-width:100%!important;width:100%!important;left:0!important;inset-inline-start:0!important}',
        ].join('\n');
        document.head.append(style);
        ctx.effect(() => () => style.remove(), 'fundstrace: embed style');
        ctx.locale.setLocale('zh');
        if (!previewing) composerSkin(ctx);

        const listeners = new Set();
        let current = null, watched = null, unwatch = () => {}, queued = false;
        const catalogs = new Map();
        let restoreTokens = () => {};

        function binding(id) { return id ? ctx.sessions.binding(id) : undefined; }
        function snapshot() {
          const list = ctx.sessions.list.getSnapshot();
          const ws = ctx.workspaces.list.getSnapshot();
          const pinned = new Set(ws.pinnedSessionIds || []), archived = new Set(ws.archivedSessionIds || []);
          const owner = new Map();
          for (const item of ws.items || []) for (const id of item.sessionIds) owner.set(id, item.workspaceId);
          const sessions = list.ids.map(id => list.byId[id]).filter(row => row && !row.parentId).map(row => ({
            id: row.id, title: row.title || '', displayTitle: row.displayTitle, updatedAt: row.updatedAt,
            running: row.running, blank: row.blank, workspaceId: owner.get(row.id) ?? null,
            pinned: pinned.has(row.id), archived: archived.has(row.id),
          }));
          const live = binding(current)?.session.getSnapshot();
          return {
            phase: list.phase, sessions, current,
            workspaces: (ws.items || []).map(item => ({id: item.workspaceId, path: item.path})),
            state: live ? {running: live.running, blank: live.blank, awaiting: live.awaitingFirstTurn,
              error: live.promptError ? String(live.promptError.message || live.promptError.code || '发送失败') : null,
              agentError: live.lastAgentError || null} : null,
          };
        }
        function emit() {
          const b = binding(current);
          if (b !== watched) {
            unwatch();
            watched = b;
            unwatch = b ? b.session.subscribe(emit) : () => {};
          }
          if (queued) return;
          queued = true;
          queueMicrotask(() => {
            queued = false;
            const state = snapshot();
            for (const listener of listeners) { try { listener(state); } catch { /* One panel cannot stop another. */ } }
          });
        }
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
        ctx.effect(() => () => { unwatch(); listeners.clear(); delete window.FundsHarnessEmbed; }, 'fundstrace: bridge');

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
        // The case's private home is one Harness Workspace; FundsTrace assigns its Sessions to canvases.
        async function workspace() {
          for (let i = 0; i < 200; i++) {
            const items = ctx.workspaces.list.getSnapshot().items || [];
            const root = items.find(item => /[\\/]workspace$/.test(item.path));
            if (root) return root.workspaceId;
            await wait(50);
          }
          throw Error('工作区尚未就绪');
        }

        // A file or diff card opens in FundsTrace's main area instead of this narrow column.
        function forwardResource() {
          const record = ctx.sidebarRight.active();
          if (!record || !String(record.contentId).startsWith('dsh-resource://')) return;
          const dock = window.parent?.parent?.agentPreviewDock;
          if (!dock?.preview) return;
          const owner = /\/session\/(session-[^/]+)\//.exec(record.contentId)?.[1] ?? current;
          if (!owner) return;
          dock.preview(window, {address: record.contentId, title: record.title, sessionId: owner});
          ctx.sidebarRight.close(record.id);
          if (ctx.sidebarRight.isExpanded()) ctx.sidebarRight.toggleExpanded();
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
          const show = async () => {
            let target;
            try { target = JSON.parse(decodeURIComponent(location.hash.slice('#ft-preview='.length))); } catch { return; }
            if (!target?.sessionId || !String(target.address).startsWith('dsh-resource://')) return;
            // Startup restoration may replace an early navigation; open once the Session is listed.
            for (let i = 0; i < 100 && !ctx.sessions.list.getSnapshot().ids.includes(target.sessionId); i++) await wait(100);
            for (let i = 0; i < 20 && !binding(target.sessionId); i++) {
              ctx.uiWorkspace.openSession(target.sessionId);
              current = target.sessionId;
              await wait(500);
            }
            await face(target.sessionId);
            await wait(100);
            const params = Number.isSafeInteger(target.params?.index) ? {index: target.params.index} : undefined;
            // One view at a time: an earlier file or comparison tab is closed when another opens.
            const before = ctx.sidebarRight.active();
            ctx.sidebarRight.openResource(target.address, {revealIfOpened: true, ...(params ? {params} : {})});
            const after = ctx.sidebarRight.active();
            if (before && after && before.id !== after.id) ctx.sidebarRight.close(before.id);
            window.parent?.postMessage({type: 'fundstrace-preview:shown', address: target.address}, location.origin);
            await wait(100);
            if (!ctx.sidebarRight.isExpanded()) ctx.sidebarRight.toggleExpanded();
          };
          // Path tooltips would expose the case's internal working directory.
          const untitle = new MutationObserver(() => { for (const e of document.querySelectorAll('[data-path-label][title]')) e.removeAttribute('title'); });
          untitle.observe(document.body, {subtree: true, childList: true, attributes: true, attributeFilter: ['title']});
          ctx.effect(() => () => untitle.disconnect(), 'fundstrace: preview path');
          // Esc returns to where the file was opened from; the light or dark theme follows FundsTrace.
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
              for (const [token, name] of Object.entries(mapping)) {
                probe.style.color = 'var(--' + name + ')';
                const value = window.parent.getComputedStyle(probe).color;
                if (value) tokens[token] = {light: value, dark: value};
              }
              for (const name of ['state-success-surface', 'state-danger-surface']) {
                probe.style.color = 'var(--' + name + ')';
                document.documentElement.style.setProperty('--ft-' + name.slice(6), window.parent.getComputedStyle(probe).color);
              }
              probe.remove();
              restoreTheme(); restoreTheme = ctx.theme.overrideTokens('fundstrace-preview', tokens);
            } catch { /* Not inside FundsTrace. */ }
          };
          theme();
          try { window.parent.addEventListener('funds-appearance-change', theme); } catch { /* Not inside FundsTrace. */ }
          ctx.effect(() => () => { window.removeEventListener('keydown', escape); try { window.parent.removeEventListener('funds-appearance-change', theme); } catch { /* Gone. */ } }, 'fundstrace: preview keys and theme');
          window.addEventListener('hashchange', show);
          ctx.effect(() => () => window.removeEventListener('hashchange', show), 'fundstrace: preview target');
          void show();
        }

        window.FundsHarnessEmbed = Object.freeze({
          subscribe(listener) {
            listeners.add(listener);
            listener(snapshot());
            return () => listeners.delete(listener);
          },
          workspace,
          open(id) { current = id; ctx.uiWorkspace.openSession(id); emit(); },
          async start(workspaceId) {
            const id = await ctx.uiWorkspace.connectWorkspace(workspaceId);
            this.open(id);
            return id;
          },
          async send(id, text, mode = 'queue') {
            const result = await (await face(id)).prompt([{type: 'text', text}], mode);
            if (!result.ok) throw failure(result);
            return true;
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
          appearance({theme, tokens}) {
            if (theme === 'dark' || theme === 'light') ctx.theme.setTheme(theme);
            mirrorAppearance();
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
// The panel's appearance variables, resolved in the panel page, for the restyled upstream composer.
const MIRRORED = ['accent', 'accent-link', 'action-fill', 'action-hover', 'action-on', 'muted', 'text-primary',
  'selection-surface', 'focus-ring', 'shadow-color', 'font-size-body', 'line-height-body', 'font-size-meta',
  'line-height-meta', 'composer-face', 'composer-edge', 'control-highlight', 'surface-raised', 'border', 'menu-shadow', 'interaction-ease'];
function mirrorAppearance() {
  try {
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
function composerSkin(ctx) {
  const C = 'html[data-ft-embed=""] [data-composer-card]';
  const expanded = `${C}:is(:not(:has([data-composer-placeholder])),:has([data-slot^="conversation.input.attach"] > *),:has([data-slot="conversation.input.plan"] > *))`;
  const style = document.createElement('style');
  style.textContent = [
    // The maintainer dropped upstream's usage row (turns/steps/speed, tokens/cache, context ring) under the capsule
    // on 2026-12-09, so every phase keeps image 1's 12px gap below the capsule.
    'html[data-ft-embed=""] [data-composer-seat]{padding-top:30px!important;padding-bottom:12px!important}',
    'html[data-ft-embed=""] [data-composer-dock]{display:none!important}',
    // Image 1: the capsule sits 11px from both panel edges; the right side gives back the scroller's stable gutter.
    'html[data-ft-embed=""] [data-content-phase]:not([data-content-phase=hero]) [data-slot="conversation.composer.bar"] > [class*="_root"]{padding-inline:11px max(0px,calc(11px - (100vw - 100%)))!important;padding-bottom:0!important}',
    `${C}{display:grid!important;grid-template-columns:44px minmax(0,1fr) auto;grid-template-areas:"attach draft trail";align-items:center;gap:0;`
      + 'min-height:44px;padding:0 8px 0 0!important;border-radius:35px!important;border:1px solid var(--ft-composer-edge)!important;'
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
    `${C} [data-slot="conversation.input.model"] [class*="_triggerLabel"]{display:inline!important;max-width:16em;overflow:hidden;text-overflow:ellipsis}`,
    `${C} :is([data-composer-input],[data-composer-placeholder]){font-size:var(--ft-font-size-body)!important;line-height:var(--ft-line-height-body)!important;padding:3px 1px!important;min-height:0!important}`,
    `${C} [data-composer-placeholder]{color:transparent!important;inset:0 auto auto 0!important;white-space:nowrap}`,
    `${C} [data-composer-placeholder]::before{content:"询问循迹";color:var(--ft-muted)}`,
    `${expanded} [data-composer-placeholder]::before{content:"输入消息…"}`,
    `${C} [data-composer-input]{caret-color:var(--ft-accent-link);width:100%}`,
    `${C} [data-input-scroll] > *{width:100%}`,
    `${C} button[class*="_add"]{grid-area:attach;justify-self:center;width:40px!important;height:40px!important;border-radius:50%!important;color:var(--ft-text-primary)!important;background:transparent!important}`,
    `${C} [class*="_modes"]{grid-area:modes;display:none!important}`,
    `${C} > [class*="_row"] [data-slot="conversation.input.left"]{grid-area:left;display:none!important}`,
    `${C} [class*="_trailing"]{grid-area:trail;display:flex!important;align-items:center;gap:6px;min-width:0}`,
    `${C} [aria-label^="选择模型"] svg{width:13px!important;height:13px!important}`,
    `${C} [aria-label^="访问模式"] [class*="_chevron"]{display:none!important}`,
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
    'html[data-ft-embed=""] [data-composer-overlay] :is([role=listbox],[role=menu]){background:var(--ft-surface-raised)!important;border:1px solid var(--ft-border)!important;box-shadow:var(--ft-menu-shadow)!important;-webkit-backdrop-filter:none!important;backdrop-filter:none!important}',
    `${C} [class*="_modes"] button{min-height:28px;padding:0 5px!important;border-radius:7px!important;background:transparent!important;color:var(--ft-muted)!important;font-size:var(--ft-font-size-meta)!important}`,
    `${C} [class*="_modes"] button:is(:hover,:focus-visible,[aria-expanded=true]){color:var(--ft-text-primary)!important;background:var(--ft-selection-surface)!important}`,
    // The capsule's corner change is motion only when the person allows it.
    '@media (prefers-reduced-motion:no-preference){html[data-ft-embed=""] [data-composer-card]{transition:border-radius .18s var(--ft-interaction-ease,ease)}}',
    '@media (forced-colors:active){html[data-ft-embed=""] [data-composer-card]{border-color:CanvasText!important}}',
  ].join('\n');
  document.head.append(style);
  mirrorAppearance();
  // The panel restyles itself after it forwards an appearance change; follow its root so the capsule never lags.
  let themeWatch = null;
  try {
    themeWatch = new MutationObserver(mirrorAppearance);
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
    const cardTop = card && !blocked ? card.getBoundingClientRect().top : 0;
    const edge = card && !blocked ? Math.min(...[...seat.querySelectorAll('[data-queue-dock],[data-question-key],[data-approval-key]')]
      .map(node => node.getBoundingClientRect()).filter(box => box.height > 0).map(box => box.top), cardTop) : 0;
    // The row tucks behind the capsule's empty top padding; queued messages carry text right at their top,
    // so above them the row is lifted clear as a whole pill instead of covering them.
    const lifted = Boolean(card && !blocked && edge < cardTop - .5);
    const top = card && !blocked ? Math.round(innerHeight - edge) : blocked ? 0 : null;
    // An open menu or popover over the capsule takes the case/canvas row's place while it is open.
    const menu = blocked || [...document.querySelectorAll('[role=listbox],[role=menu],[role=dialog]')].some(node => node.getClientRects().length);
    // Upstream's usage row stays hidden; the panel shows its context ring and turn count beside the case/canvas row.
    const dock = seat?.querySelector('[data-composer-dock]');
    const ring = dock?.querySelector('[aria-label^="上下文已用"]');
    const stats = dock ? [...dock.querySelectorAll('[data-composer-stat] button[aria-label]')].map(node => node.getAttribute('aria-label')) : [];
    const usage = ring || stats.length ? {context: ring?.getAttribute('aria-label') || '', percent: Number(/(\d+(?:\.\d+)?)\s*%/.exec(ring?.getAttribute('aria-label') || '')?.[1] ?? NaN),
      turns: Number(stats.map(text => /(\d+)\s*轮/.exec(text)?.[1]).find(Boolean) ?? NaN), stats} : null;
    const key = top + '|' + menu + '|' + lifted + '|' + JSON.stringify(usage);
    if (key === reported) return;
    reported = key;
    try { window.parent.FundsComposerTop?.(window, top, menu, usage, lifted); } catch { /* Panel not ready. */ }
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
  ctx.effect(() => () => { cancelAnimationFrame(queued); style.remove(); sizes.disconnect(); watch.disconnect(); themeWatch?.disconnect(); window.removeEventListener('resize', report); }, 'fundstrace: composer skin');
}

function mountManagement(ctx, mode) {
  const parentOrigin = location.origin;
  // Only the FundsTrace panel (same gateway origin) may host the managers; a cross-origin parent throws here.
  let parentHere = false;
  try { parentHere = window.parent !== window && window.parent.location.origin === parentOrigin; } catch { parentHere = false; }
  if (!parentHere) return;
  ctx.locale.setLocale('zh');
  const tell = type => window.parent.postMessage({type: 'fundstrace-settings:' + type}, parentOrigin);
  const send = (type, payload = {}) => window.parent.postMessage({type: 'fundstrace-schedule:' + type, ...payload}, parentOrigin);
  function theme(event) {
    if (event.origin !== parentOrigin || event.source !== window.parent || event.data?.type !== 'fundstrace:surface-theme') return;
    if (event.data.theme === 'dark' || event.data.theme === 'light') ctx.theme.setTheme(event.data.theme);
  }
  window.addEventListener('message', theme);
  ctx.effect(() => () => window.removeEventListener('message', theme), 'fundstrace: manager theme');
  const shell = document.createElement('style');
  // Only the selected global panel shows; overlays and confirmations stay operable.
  shell.textContent = [
    'div:has(>[data-shell-overlay]){grid-template-columns:0 minmax(0,1fr) 0!important}',
    'div:has(>[data-shell-overlay])>:not(:has(>[data-global-panel])):not([data-shell-overlay]){display:none!important}',
    '[data-global-panel]{min-width:0}',
    '[data-plugin-header-part=title],[data-plugin-header-part=intro]{display:none}',
    // The terminal has no entry in FundsTrace (maintainer decision); other upstream plugins stay listed, off by default.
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
      tell('ready');
      child.effect(() => () => tell('unavailable'));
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
