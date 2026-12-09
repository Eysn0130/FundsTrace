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
      inject: ['slots', 'sessions', 'workspaces', 'uiWorkspace', 'theme', 'locale', 'modelDirectories', 'remote', 'remote.permissionPresets', 'sidebarRight'],
      apply(ctx) {
        const Empty = () => null;
        // Each replaced surface has a FundsTrace counterpart in the parent panel.
        for (const name of ['sidebar', 'conversation.header', 'conversation.composer.bar',
          'conversation.hero.brand.mark', 'conversation.hero.workspace', 'conversation.hero.agentPreset']) {
          ctx.slots.inject(name, () => ctx.slots.register({name, priority: -100}, Empty));
        }
        const previewing = location.hash.startsWith('#ft-preview=');
        document.documentElement.dataset.ftEmbed = previewing ? 'preview' : '';
        // The FundsTrace panel draws its own empty state, header and composer over this view.
        const style = document.createElement('style');
        style.textContent = [
          'html[data-ft-embed] [data-content-phase=hero] [data-composer-seat],html[data-ft-embed] [data-home-whale]{display:none!important}',
          'html[data-ft-embed] [data-conversation-scroll]{padding-top:var(--agent-chrome-inset,0px)}',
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
          'html[data-ft-embed=preview] [data-rightbar-col] [style*="--dsh-sidebar-right-panel-width"]{--dsh-sidebar-right-panel-width:100%!important;width:100%!important;left:0!important;inset-inline-start:0!important}',
        ].join('\n');
        document.head.append(style);
        ctx.effect(() => () => style.remove(), 'fundstrace: embed style');
        ctx.locale.setLocale('zh');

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
            ctx.sidebarRight.openResource(target.address, {revealIfOpened: true});
            await wait(100);
            if (!ctx.sidebarRight.isExpanded()) ctx.sidebarRight.toggleExpanded();
          };
          // Path tooltips would expose the case's internal working directory.
          const untitle = new MutationObserver(() => { for (const e of document.querySelectorAll('[data-path-label][title]')) e.removeAttribute('title'); });
          untitle.observe(document.body, {subtree: true, childList: true, attributes: true, attributeFilter: ['title']});
          ctx.effect(() => () => untitle.disconnect(), 'fundstrace: preview path');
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
