/* One set of controls, moved between an Office-style ribbon and a compact strip. */
(function (root) {
  'use strict';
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
    const status = { tab: 'common', collapsed: false, selectionCount: 0, edgeSelectionCount: 0, busy: false, cameraReady:false };
    const commandOverrides = new Map();
    const mixedOptions = new WeakMap(), mixedTitles = new WeakMap();
    let toolbarWidth = null;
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
      toolbarWidth = width;
      for (const bar of [topbar, toolbar]) {
        if (!bar) continue;
        bar.style.setProperty('--toolbar-fit-width', `${width}px`);
        bar.style.setProperty('--toolbar-fit-scale', '1');
      }
      toolbar.setAttribute('data-ribbon-layout', width < 720 ? 'stacked' : width < 1200 ? 'narrow' : 'wide');
      syncScrollRail();
      if (changed && notify) announce('start');
    }

    const adaptiveInline = panel => panel.classList.contains('ribbon-adaptive-popover') && !status.collapsed;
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
        (parent || storage).appendChild(bundle);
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
          node.title=status.busy?'画布更新中，稍后查看详情':singleNode||singleEdge
            ?`${label}；聚焦画布后按 Enter`:'先选择一个节点或一条关系';
        }
        node.disabled = status.busy&&!(status.cameraReady&&cameraCommands.has(command)) || !allowed;
      }
      const output = doc.getElementById('ribbonSelectionStatus');
      if (output) {
        output.textContent = status.busy ? '正在更新画布…' : status.selectionCount ? `已选 ${status.selectionCount} 个节点` :
          status.edgeSelectionCount ? `已选 ${status.edgeSelectionCount} 条关系` : '';
        output.title = output.textContent;
      }
    }
    function setStatus(values = {}) {
      if ('selectionCount' in values) status.selectionCount = Math.max(0, Number(values.selectionCount) || 0);
      if ('edgeSelectionCount' in values) status.edgeSelectionCount = Math.max(0, Number(values.edgeSelectionCount) || 0);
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
    for (const button of doc.querySelectorAll('[data-ribbon-proxy]')) button.addEventListener('click', () => {
      const target = doc.getElementById(button.dataset.ribbonProxy);
      if (!target || target.disabled) return;
      closePopovers();
      target.click();
    });
    for (const node of doc.querySelectorAll('[data-ribbon-command]')) {
      const form = node.tagName === 'SELECT' || node.tagName === 'INPUT';
      node.addEventListener(form ? 'change' : 'click', () => {
        if (node.disabled || node.dataset.planned === 'true') return;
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
    root.addEventListener('fundstrace:workspace-resize', event => setCollapsed(event.detail.toolbarCollapsed));
    const api = { activateTab, setCollapsed, closePopovers, setStatus, setValues, setCommandEnabled, getState: () => ({ ...status }) };
    toolbar.fundsRibbon = api;
    root.FundsRibbon = api;
    updateToolbarFit(false);
    render();
    refreshAvailability();
    return api;
  }
  root.FundsRibbon = { mount };
  // All controls exist before this script; moving them before business binding preserves their identity.
  if (root.document.getElementById('editorToolbar')) mount();
  else root.document.addEventListener('DOMContentLoaded', () => mount(), { once: true });
})(window);
