/* One set of controls, moved between an Office-style ribbon and a compact strip. */
(function (root) {
  'use strict';
  // Native disabled controls don't dispatch interest events. Use one hover
  // owner for those controls, compact icons, and keyboard-accessible menu rows.
  function mountHints(doc) {
    const hint = doc.getElementById('ribbonHint');
    if (!hint?.showPopover) return;
    hint.hidden = false;
    let anchor, timer, title;
    function dismiss() {
      root.clearTimeout(timer);
      if (anchor && title && !anchor.hasAttribute('title')) anchor.title = title;
      anchor = null;
      if (hint.matches(':popover-open')) hint.hidePopover();
    }
    function present(node) {
      const box = node.getBoundingClientRect();
      if (!box.width || !box.height || node.closest('[inert]') || node.getAttribute('aria-expanded') === 'true') return dismiss();
      const disabled = node.disabled || node.getAttribute('aria-disabled') === 'true';
      const name = node.getAttribute('aria-label') || node.textContent.trim();
      const reason = node.getAttribute('aria-description');
      const value = disabled && reason ? reason : node.title || title || reason || name;
      if (!value) return dismiss();
      hint.textContent = node.closest('#ribbonCompact') && name && value !== name ? name + ' · ' + value : value;
      hint.showPopover();
      const width = hint.offsetWidth, height = hint.offsetHeight;
      const menu = node.closest('[role="menu"]');
      const slot = doc.getElementById('graphToolbar').getBoundingClientRect();
      const x = menu ? (box.right + width + 14 <= slot.right ? box.right + 6 : box.left - width - 6)
        : box.left + (box.width - width) / 2;
      const y = menu ? box.top + (box.height - height) / 2 : box.bottom + 5;
      hint.style.left = Math.max(slot.left + 6, Math.min(x, slot.right - width - 6)) + 'px';
      hint.style.top = Math.max(8, Math.min(y, root.innerHeight - height - 8)) + 'px';
    }
    function enter(event) {
      if (event.pointerType === 'touch' || event.buttons || event.target === hint) return;
      const node = event.target.closest?.('#graphToolbar button, :is(.ribbon-command-menu,#canvasActions) [aria-disabled="true"]');
      if (!node || node === anchor || event.type === 'focusin' && !node.matches(':focus-visible')) return;
      dismiss();
      if (!node.title && !node.getAttribute('aria-description') && !node.closest('#ribbonCompact, .ribbon-quick')) return;
      anchor = node;
      title = node.title;
      if (title) node.removeAttribute('title');
      timer = root.setTimeout(() => present(node), event.type === 'focusin' ? 180 : 400);
    }
    function leave(event) {
      if (!anchor || !anchor.contains(event.target) || anchor.contains(event.relatedTarget)) return;
      root.clearTimeout(timer);
      if (event.type === 'focusout' || !hint.matches(':popover-open')) dismiss();
      else timer = root.setTimeout(dismiss, 130);
    }
    hint.addEventListener('pointerenter', () => root.clearTimeout(timer));
    hint.addEventListener('pointerleave', dismiss);
    for (const type of ['pointerover','focusin']) doc.addEventListener(type, enter);
    for (const type of ['pointerout','focusout']) doc.addEventListener(type, leave);
    for (const type of ['pointerdown','funds:toolbar-menu-close']) doc.addEventListener(type, dismiss, true);
    doc.addEventListener('funds:toolbar-menu-change', event => {
      if (!event.detail.open || !anchor?.closest('[role="menu"]')) dismiss();
    });
    for (const type of ['blur','resize','fundstrace:workspace-resize']) root.addEventListener(type, dismiss);
    root.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || !anchor || event.isComposing) return;
      if (hint.matches(':popover-open') && !root.FundsToolbarMenu?.isOpen?.()) {
        event.preventDefault(); event.stopImmediatePropagation();
      }
      dismiss();
    }, true);
    return dismiss;
  }

  function mount(doc = root.document) {
    const toolbar = doc.getElementById('editorToolbar');
    if (!toolbar) return null;
    if (toolbar.fundsRibbon) return toolbar.fundsRibbon;
    const tabs = Array.from(doc.querySelectorAll('[data-ribbon-tab]'));
    const panels = Array.from(doc.querySelectorAll('.ribbon-panel'));
    const bundles = Array.from(doc.querySelectorAll('[data-ribbon-bundle]'));
    const triggers = Array.from(doc.querySelectorAll('[data-ribbon-popover]'));
    const storage = doc.getElementById('ribbonStorage');
    const compact = doc.getElementById('ribbonCompact');
    const scrollRail = doc.getElementById('ribbonScroll');
    const topbar = doc.getElementById('topbar');
    const panelContainer = doc.getElementById('ribbonPanels');
    const tabbar = doc.getElementById('ribbonTabs')?.parentElement;
    const toolbarHost = toolbar.parentElement;
    const dismissHint = mountHints(doc);
    const status = { tab: 'common', collapsed: false, selectionCount: 0, edgeSelectionCount: 0, busy: false, cameraReady:false, retryReason: '' };
    const commandOverrides = new Map();
    const mixedOptions = new WeakMap(), mixedTitles = new WeakMap();
    let toolbarWidth = null;
    let shortRow = false;
    let commandRow;
    const popoverHomes = new Map();
    for (const trigger of triggers) {
      const panel = doc.getElementById(trigger.dataset.ribbonPopover);
      if (panel) {
        popoverHomes.set(panel, { parent: panel.parentElement, next: panel.nextSibling });
        trigger.setAttribute('data-toolbar-menu', panel.id);
        panel.setAttribute('data-toolbar-panel', 'form');
      }
    }

    function syncScrollPosition() {
      if (scrollRail.hidden) return;
      const left = commandRow.scrollLeft;
      scrollRail.value = String(left);
      scrollRail.setAttribute('aria-valuetext', Math.round(left / Number(scrollRail.max) * 100) + '%');
    }

    function syncScrollRail() {
      if (!commandRow) return;
      const width = commandRow.clientWidth;
      const fullWidth = commandRow.scrollWidth;
      const max = fullWidth - width;
      const overflow = width > 0 && max > 0;
      if (!overflow && width > 0 && doc.activeElement === scrollRail) {
        const next = status.collapsed ? tabbar.querySelector('.ribbon-collapse-button') :
          tabs.find(tab => tab.dataset.ribbonTab === status.tab);
        next.focus({ preventScroll: true });
      }
      scrollRail.hidden = !overflow;
      if (scrollRail.hidden) return;
      scrollRail.max = String(max);
      scrollRail.setAttribute('aria-controls', commandRow.id);
      scrollRail.style.setProperty('--ribbon-thumb-width', (100 * width / fullWidth) + '%');
      syncScrollPosition();
    }

    function wheelCommands(event) {
      if (!commandRow || scrollRail.hidden || event.defaultPrevented || !event.cancelable ||
          !event.deltaY || event.deltaX || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey ||
          root.FundsToolbarMenu?.getState()?.open) return;
      if (event.target !== scrollRail && event.target.closest('input,select,textarea,[contenteditable=true],[role=dialog],[role=menu]')) return;
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? commandRow.clientWidth : 1;
      const before = commandRow.scrollLeft;
      commandRow.scrollLeft = before + event.deltaY * unit;
      if (commandRow.scrollLeft !== before) event.preventDefault();
    }
    for (const row of [...panels, compact]) {
      row.addEventListener('scroll', syncScrollPosition, { passive: true });
      row.addEventListener('wheel', wheelCommands, { passive: false });
    }
    scrollRail.addEventListener('wheel', wheelCommands, { passive: false });
    scrollRail.addEventListener('input', () => { commandRow.scrollLeft = Number(scrollRail.value); });
    scrollRail.addEventListener('keydown', event => {
      const page = Math.round(commandRow.clientWidth * .85);
      const delta = { ArrowLeft: -40, ArrowRight: 40, PageUp: -page, PageDown: page }[event.key];
      if (delta === undefined) return;
      event.preventDefault();
      commandRow.scrollLeft += delta;
      syncScrollPosition();
    });

    function updateToolbarFit(notify = true) {
      // The navigation rail occupies viewport space outside the toolbar's slot.
      // Read the host so chrome cannot feed its own geometry back into sizing.
      // Narrow slots reflow context and scroll commands; text is never scaled.
      const hostWidth = toolbarHost?.clientWidth;
      const width = Number.isFinite(hostWidth) ? hostWidth : doc.documentElement?.clientWidth || root.innerWidth || 1280;
      if (width <= 0) return;
      const changed = toolbarWidth !== null && width !== toolbarWidth;
      const announce = phase => root.dispatchEvent(new root.CustomEvent('fundstrace:workspace-resize', {
        detail: { ...doc.getElementById('workspace')?.fundsWorkspaceShell?.getState?.(),
          toolbarCollapsed: status.collapsed, reason: 'toolbar-fit', phase }
      }));
      if (changed && notify) announce('prepare');
      const previousFit = shortRow;
      shortRow = width < 980;
      toolbarWidth = width;
      for (const bar of [topbar, toolbar]) {
        if (!bar) continue;
        bar.style.setProperty('--toolbar-fit-width', `${width}px`);
        bar.style.setProperty('--toolbar-fit-scale', '1');
      }
      toolbar.setAttribute('data-ribbon-layout', width < 560 ? 'stacked' : width < 1200 ? 'narrow' : 'wide');
      toolbar.setAttribute('data-tools', shortRow ? 'grouped' : 'inline');
      if (previousFit !== shortRow) {
        const active = doc.activeElement;
        const trigger = triggers.find(button => {
          const panel = doc.getElementById(button.dataset.ribbonPopover);
          return panel?.classList.contains('ribbon-adaptive-popover') && (panel.contains(active) || button === active);
        });
        closePopovers();
        if (trigger && !status.collapsed) {
          const target = shortRow ? trigger : doc.getElementById(trigger.dataset.ribbonPopover)
            .querySelector('select:enabled, input:enabled, button:enabled');
          const fallback = tabs.find(tab => tab.dataset.ribbonTab === status.tab);
          (validFocus(target) ? target : fallback)?.focus();
        }
      }
      syncScrollRail();
      if (changed && notify) announce('start');
    }

    const adaptiveInline = panel => panel.classList.contains('ribbon-adaptive-popover') && !status.collapsed && !shortRow;
    function validFocus(node) {
      return node && node.isConnected !== false && !node.disabled && !node.inert &&
        (!node.getClientRects || node.getClientRects().length);
    }
    function closePopovers(restore = false) {
      const menu = root.FundsToolbarMenu?.getState?.();
      const ownsMenu = triggers.some(trigger => trigger.dataset.ribbonPopover === menu?.menuId);
      for (const trigger of triggers) {
        const panel = doc.getElementById(trigger.dataset.ribbonPopover);
        if (!panel) continue;
        const open = trigger.getAttribute('aria-expanded') === 'true';
        if (open && (restore || panel.contains(doc.activeElement)) && validFocus(trigger)) trigger.focus({ preventScroll: true });
        trigger.setAttribute('aria-expanded', 'false');
        panel.classList.remove('is-open');
        panel.classList.remove('toolbar-menu');
        for (const property of ['left', 'top', 'maxWidth', 'maxHeight', 'transformOrigin']) panel.style[property] = '';
        const inline = adaptiveInline(panel);
        panel.setAttribute('role', inline ? 'group' : 'dialog');
        panel.hidden = !inline;
        panel.inert = panel.hidden;
        const home = popoverHomes.get(panel);
        if (home && panel.parentElement !== home.parent) {
          home.parent.insertBefore(panel, home.next?.parentElement === home.parent ? home.next : null);
        }
      }
      if (ownsMenu) root.FundsToolbarMenu.close('ribbon');
    }
    function render() {
      closePopovers();
      for (const panel of panels) {
        const active = !status.collapsed && panel.id === `ribbonPanel-${status.tab}`;
        panel.hidden = !active;
        panel.inert = !active;
      }
      for (const tab of tabs) {
        const active = tab.dataset.ribbonTab === status.tab;
        tab.setAttribute('aria-selected', String(active));
        tab.tabIndex = active ? 0 : -1;
      }
      if (tabbar) { tabbar.hidden = false; tabbar.inert = false; }
      const fold = tabbar?.querySelector('.ribbon-collapse-button');
      if (fold) {
        fold.dataset.ribbonCollapse = String(!status.collapsed);
        fold.setAttribute('aria-expanded', String(!status.collapsed));
        const label = doc.getElementById('ribbonCollapseLabel');
        if (label) label.textContent = status.collapsed ? '展开功能区' : '收起功能区';
        fold.title = label?.textContent || '';
        const image = fold.querySelector('img');
        if (image) image.src = `/static/ui-icons/chevron-${status.collapsed ? 'down' : 'up'}.svg`;
      }
      if (panelContainer) { panelContainer.hidden = status.collapsed; panelContainer.inert = status.collapsed; }
      compact.hidden = !status.collapsed;
      compact.inert = !status.collapsed;
      for (const bundle of bundles) {
        const name = bundle.dataset.ribbonBundle;
        const parent = status.collapsed ?
          compact.querySelector(`[data-ribbon-slot="${name}"]`) || doc.querySelector(`[data-ribbon-compact-slot="${name}"]`) :
          doc.getElementById(`ribbonPanel-${bundle.dataset.ribbonHome}`)?.querySelector(`[data-ribbon-slot="${name}"]`);
        const destination = parent || storage;
        if (bundle.parentElement !== destination) destination.appendChild(bundle);
      }
      // Adaptive panels become inline only in the expanded ribbon.
      closePopovers();
      commandRow = status.collapsed ? compact : doc.getElementById(`ribbonPanel-${status.tab}`);
      syncScrollRail();
      const active = doc.activeElement;
      if (active && toolbar.contains(active) && active.closest?.('[hidden]')) {
        (fold || tabs.find(tab => tab.dataset.ribbonTab === status.tab))?.focus();
      }
    }
    function activateTab(name, focus = false) {
      root.FundsToolbarMenu?.close('tab');
      if (!tabs.some(tab => tab.dataset.ribbonTab === name)) return false;
      status.tab = name;
      render();
      if (focus) tabs.find(tab => tab.dataset.ribbonTab === name)?.focus();
      return true;
    }
    function setCollapsed(collapsed) {
      root.FundsToolbarMenu?.close('collapse');
      if (status.collapsed === Boolean(collapsed)) return;
      status.collapsed = Boolean(collapsed);
      render();
    }
    function sendCommand(command, value) {
      doc.dispatchEvent(new root.CustomEvent('funds:ribbon-command', { detail: { command, value } }));
    }
    const selectionCommands = new Set(['clearSelection','invertSelection','inspectSelection','accountDetails','viewFlows','fitSelection','focusSelection','hideSelection','showOnlySelection','alignLeft','alignTop','distributeHorizontal','distributeVertical','emphasize','annotateSelection']);
    const edgeSelectionCommands = new Set(['clearSelection','inspectSelection','viewFlows','fitSelection','focusSelection']);
    const cameraCommands=new Set(['zoomIn','zoomOut','zoomReset','fitSelection','focusSelection','locateNew']);
    const requirements = {
      accountDetails:'请先选择一个账户', annotateSelection:'请先选择一个账户', emphasize:'请先选择一个账户',
      viewFlows:'请选择一个账户或一条关系', focusSelection:'请选择账户或关系', fitSelection:'请选择账户或关系',
      createGroup:'请先选择要分组的账户', addToGroup:'选择账户后可加入已有分组', clearSelection:'还没有选中对象',
      nodeShape:'请先选择账户', nodeIcon:'请先选择账户', fixLayout:'请先选择需要固定的账户', unfixLayout:'请选择已固定的账户',
      selectAll:'当前画布还没有账户', invertSelection:'当前画布还没有账户', locateNew:'当前没有新增账户',
      alignLeft:'至少选择两个账户', alignTop:'至少选择两个账户',
      distributeHorizontal:'至少选择三个账户', distributeVertical:'至少选择三个账户',
      hideSelection:'请先选择账户', showOnlySelection:'请先选择账户', restoreHidden:'当前没有隐藏的账户',
    };
    function syncToggles() {
      const view = doc.getElementById('workspace')?.fundsWorkspaceShell?.getState?.();
      const legend = doc.getElementById('legend');
      for (const btn of doc.querySelectorAll('[data-ribbon-command="toggleLegend"]')) {
        if (legend) btn.setAttribute('aria-pressed', String(!legend.hidden));
      }
      if (!view) return;
      for (const btn of doc.querySelectorAll('[data-ribbon-command="toggleSidebar"]')) {
        btn.setAttribute('aria-pressed', String(!view.sidebarCollapsed));
      }
      for (const btn of doc.querySelectorAll('[data-ribbon-command="focusCanvas"]')) {
        btn.setAttribute('aria-pressed', String(view.view === 'focus'));
      }
    }
    function refreshAvailability() {
      for (const node of doc.querySelectorAll('[data-ribbon-command]')) {
        if (node.dataset.planned === 'true') continue;
        const command = node.dataset.ribbonCommand;
        let allowed = commandOverrides.has(command) ? commandOverrides.get(command) :
          !selectionCommands.has(command) || status.selectionCount > 0 || status.edgeSelectionCount > 0 && edgeSelectionCommands.has(command);
        if(command==='inspectSelection'){
          const singleNode=status.selectionCount===1&&status.edgeSelectionCount===0;
          const singleEdge=status.selectionCount===0&&status.edgeSelectionCount===1;
          allowed=allowed&&(singleNode||singleEdge);
          const label=singleNode?'查看账户详情':singleEdge?'查看资金流向':'查看详情';
          node.setAttribute('aria-label',label);
          node.title = status.retryReason || (status.busy ? '画布更新中，稍后查看详情' :
            singleNode || singleEdge ? `${label}；聚焦画布后按 Enter` : '先选择一个节点或一条关系');
        }
        const blocked = command !== 'toggleSidebar' && command !== 'focusCanvas' &&
          (!!status.retryReason || (status.busy && !(status.cameraReady && cameraCommands.has(command))));
        const disabled = blocked || !allowed;
        // Menu items remain arrow-reachable so the precondition can be read.
        if (node.getAttribute('role') === 'menuitem') node.setAttribute('aria-disabled', String(disabled));
        else node.disabled = disabled;
        const requirement = command === 'addToGroup' && status.selectionCount ? '请先新建分组' : requirements[command];
        if (requirement || cameraCommands.has(command)) {
          node.setAttribute('aria-description', blocked ? status.retryReason || '画布正在更新' : !allowed ? requirement || '' : '');
        }
      }
      const output = doc.getElementById('ribbonSelectionStatus');
      if (output) {
        const message = status.retryReason ? '等待重试' : status.busy ? '正在更新画布…' :
          status.selectionCount ? `已选 ${status.selectionCount} 个节点` : status.edgeSelectionCount ? `已选 ${status.edgeSelectionCount} 条关系` : '';
        if (output.textContent !== message) output.textContent = message;
        const title = status.retryReason || message;
        if (output.title !== title) output.title = title;
      }
    }
    function setStatus(values = {}) {
      if ('selectionCount' in values) status.selectionCount = Math.max(0, Number(values.selectionCount) || 0);
      if ('edgeSelectionCount' in values) status.edgeSelectionCount = Math.max(0, Number(values.edgeSelectionCount) || 0);
      if ('retryReason' in values && status.retryReason !== values.retryReason) {
        dismissHint?.();
        status.retryReason = values.retryReason;
        for (const id of ['btnCanvasSave', 'btnUndo', 'btnRedo']) {
          doc.getElementById(id)?.setAttribute('aria-description', status.retryReason);
        }
      }
      if ('busy' in values) status.busy = Boolean(values.busy);
      if ('cameraReady' in values) status.cameraReady=Boolean(values.cameraReady);
      refreshAvailability();
    }
    function setCommandEnabled(command, enabled) {
      commandOverrides.set(command, Boolean(enabled));
      refreshAvailability();
    }
    function setValues(values = {}) {
      for (const [id, value] of Object.entries(values)) {
        const node = doc.getElementById(id);
        if (!node) continue;
        const mixed = value !== null && typeof value === 'object' && value.mixed === true;
        node.setAttribute('data-mixed', String(mixed));
        if (!mixedTitles.has(node)) mixedTitles.set(node, node.getAttribute('title') || '');
        node.setAttribute('title', mixed ? '混合值：所选对象的此属性不同；修改后统一应用' : mixedTitles.get(node));
        if (node.hasAttribute('aria-pressed')) node.setAttribute('aria-pressed', mixed ? 'mixed' : String(Boolean(value)));
        else if (mixed && node.tagName === 'SELECT') {
          let option = mixedOptions.get(node);
          if (!option) {
            option = doc.createElement('option'); option.value = ''; option.textContent = '混合值';
            option.disabled = true; option.hidden = true;
            node.appendChild(option); mixedOptions.set(node, option);
          }
          node.value = '';
        } else if (mixed) {
          // Colour inputs have no native indeterminate value. The data attribute
          // styles their existing wrapper; keep the picker itself usable.
          node.setAttribute('aria-description', '混合值，修改后应用到全部所选对象');
        } else {
          node.setAttribute('aria-description', '');
          if (node.type === 'checkbox') node.checked = Boolean(value);
          else node.value = String(value ?? '');
        }
      }
    }
    function activateVisibleTab(name, focus = false) {
      activateTab(name, focus);
      if (!status.collapsed) return;
      const shell = doc.getElementById('workspace')?.fundsWorkspaceShell;
      if (shell) shell.setToolbarCollapsed(false); else setCollapsed(false);
    }
    const quick = tabbar?.querySelector('.ribbon-quick');
    if (quick && !('focusGroup' in quick)) {
      quick.addEventListener('keydown', event => {
        if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
        const buttons = [...quick.querySelectorAll('button')].filter(validFocus);
        const index = buttons.indexOf(event.target);
        const offset = { ArrowRight: 1, ArrowLeft: -1, Home: -index, End: buttons.length - index - 1 }[event.key];
        if (index < 0 || offset === undefined) return;
        event.preventDefault();
        buttons[(index + offset + buttons.length) % buttons.length].focus();
      });
    }
    for (const tab of tabs) {
      tab.addEventListener('click', () => activateVisibleTab(tab.dataset.ribbonTab));
      tab.addEventListener('keydown', event => {
        const index = tabs.indexOf(tab);
        let next = null;
        if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
        if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
        if (event.key === 'Home') next = 0;
        if (event.key === 'End') next = tabs.length - 1;
        if (next === null) return;
        event.preventDefault();
        activateVisibleTab(tabs[next].dataset.ribbonTab, true);
      });
    }
    for (const button of doc.querySelectorAll('[data-ribbon-collapse]')) button.addEventListener('click', () => {
      const collapsed = button.dataset.ribbonCollapse === 'true';
      doc.getElementById('workspace')?.fundsWorkspaceShell?.setToolbarCollapsed(collapsed);
    });
    for (const button of doc.querySelectorAll('[data-ribbon-expand-tab]')) button.addEventListener('click', () => {
      activateTab(button.dataset.ribbonExpandTab);
      doc.getElementById('workspace')?.fundsWorkspaceShell?.setToolbarCollapsed(false);
    });
    for (const button of doc.querySelectorAll('[data-ribbon-proxy]')) {
      const target = doc.getElementById(button.dataset.ribbonProxy);
      const unavailable = () => !target || target.disabled || target.getAttribute('aria-disabled') === 'true';
      const sync = () => { button.disabled = unavailable(); };
      sync();
      if (target && root.MutationObserver) {
        new root.MutationObserver(sync).observe(target, { attributeFilter: ['disabled','aria-disabled'] });
      }
      button.addEventListener('click', () => {
        if (unavailable()) return;
        closePopovers();
        target.click();
      });
    }
    for (const node of doc.querySelectorAll('[data-ribbon-command]')) {
      const form = node.tagName === 'SELECT' || node.tagName === 'INPUT';
      node.addEventListener(form ? 'change' : 'click', () => {
        if (node.disabled || node.getAttribute('aria-disabled') === 'true' || node.dataset.planned === 'true') return;
        let value;
        if (form) value = node.type === 'checkbox' ? node.checked : node.value;
        else if (node.id && node.hasAttribute('aria-pressed')) {
          value = node.getAttribute('aria-pressed') !== 'true';
          node.setAttribute('aria-pressed', String(value));
        }
        // The disabled mixed-value placeholder is a display state, never a font
        // or size command (including synthetic or programmatic change events).
        if (form && node.tagName === 'SELECT' && node.getAttribute('data-mixed') === 'true' && node.value === '') return;
        if (node.dataset.ribbonCommand === 'findNode') value = doc.getElementById('graphFindInput').value.trim();
        sendCommand(node.dataset.ribbonCommand, value);
        if (node.dataset.ribbonCommand === 'toggleLegend') syncToggles();
      });
    }
    const more = doc.getElementById('ribbonMore');
    more?.addEventListener('click', event => {
      const action = event.target?.closest?.('button,a[href]');
      if (action && !action.disabled && action.getAttribute('aria-disabled') !== 'true') closePopovers();
    }, true);
    doc.addEventListener('funds:toolbar-menu-change', event => {
      if (!event.detail.open && triggers.some(trigger => trigger.dataset.ribbonPopover === event.detail.menuId)) closePopovers();
    });
    root.addEventListener('resize', () => { closePopovers(); updateToolbarFit(); });
    if (root.ResizeObserver && toolbarHost) {
      // One observer per mounted ribbon, matching the window listeners' lifetime.
      // The mount guard above also prevents duplicate observers on re-entry.
      const fitObserver = new root.ResizeObserver(() => { closePopovers(); updateToolbarFit(); });
      fitObserver.observe(toolbarHost);
      // Group widths can change independently of the slot (fonts and inline controls).
      const contentObserver = new root.ResizeObserver(syncScrollRail);
      for (const node of [...panels, compact, ...doc.querySelectorAll('.ribbon-group'), ...bundles]) contentObserver.observe(node);
    }
    root.addEventListener('fundstrace:workspace-resize', event => {
      setCollapsed(event.detail.toolbarCollapsed);
      if (event.detail.reason === 'sidebar' || event.detail.reason === 'workspace-view') syncToggles();
    });
    const api = { activateTab, setCollapsed, closePopovers, setStatus, setValues, setCommandEnabled, getState: () => ({ ...status }) };
    toolbar.fundsRibbon = api;
    root.FundsRibbon = api;
    updateToolbarFit(false);
    render();
    refreshAvailability();
    syncToggles();
    return api;
  }
  root.FundsRibbon = { mount };
  // All controls exist before this script; moving them before business binding preserves their identity.
  if (root.document.getElementById('editorToolbar')) mount();
  else root.document.addEventListener('DOMContentLoaded', () => mount(), { once: true });
})(window);
