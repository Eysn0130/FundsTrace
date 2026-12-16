/* Workspace chrome only: never changes graph data, geometry, layout or viewport. */
(function (root) {
  'use strict';

  const tableMinimum = 300, dockedCanvasMinimum = 360;
  const foldDistance = 56;
  function showFoldIntent(handle, overshoot) {
    const ready = overshoot >= foldDistance;
    const stage = ready ? 'ready' : overshoot > 0 ? 'pull' : '';
    if (stage !== handle.getAttribute('data-fold')) handle.setAttribute('data-fold', stage);
    return ready;
  }

  function mount(doc = root.document) {
    const workspace = doc.getElementById('workspace');
    const sidebar = doc.getElementById('left');
    const toolbar = doc.getElementById('editorToolbar');
    const sidebarToggle = doc.getElementById('btnSidebarToggle');
    const toolbarToggle = doc.getElementById('btnToolbarToggle');
    const resizeHandle = doc.getElementById('workspaceSidebarResize');
    if (!workspace || !sidebar || !toolbar || !sidebarToggle || !toolbarToggle || !resizeHandle) return null;
    if (workspace.fundsWorkspaceShell) return workspace.fundsWorkspaceShell;

    const state = { view: 'standard', sidebarCollapsed: false, toolbarCollapsed: false };
    const viewStates = {
      standard: { sidebarCollapsed: false, toolbarCollapsed: false },
      focus: { sidebarCollapsed: true, toolbarCollapsed: true },
      split: { sidebarCollapsed: false, toolbarCollapsed: false },
    };
    const viewLabels = { standard: '标准', focus: '专业', split: '上下分栏' };
    const viewButton = doc.getElementById('btnWorkspaceView');
    const viewCurrent = doc.getElementById('workspaceViewCurrent');
    const viewOptions = {
      standard: doc.getElementById('workspaceViewStandard'),
      focus: doc.getElementById('workspaceViewFocus'),
      split: doc.getElementById('workspaceViewSplit'),
    };
    let previousView = 'standard';
    let drag = null;
    let suppressToggle = false;
    let preferredSidebarWidth = null;
    let preferredBottomHeight = null;
    let savedSidebarWidth = null;
    let sidebarEndTimer = null;
    let sidebarTransitionActive = false;
    let toolbarTransitionActive = false;
    let viewChangeVersion = 0;
    let preferenceStorage = null;
    try {
      preferenceStorage = root.FundsDesktopPreferences || root.localStorage;
      const saved = preferenceStorage?.getItem('fund_sidebar_width');
      if (typeof saved === 'string' && /^(0|[1-9]\d{0,2})$/.test(saved) && Number(saved) <= 760) {
        preferredSidebarWidth = Number(saved);
        savedSidebarWidth = saved;
      }
    } catch (_) { /* Unavailable storage must not prevent the workbench opening. */ }

    function saveSidebarWidth() {
      if (preferredSidebarWidth === null || !preferenceStorage?.setItem) return;
      const value = String(preferredSidebarWidth);
      if (value === savedSidebarWidth) return;
      try {
        preferenceStorage.setItem('fund_sidebar_width', value);
        savedSidebarWidth = value;
      } catch (_) { /* Resizing remains available when the preference cannot be saved. */ }
    }

    function emitResize(reason, phase = 'start') {
      root.dispatchEvent(new root.CustomEvent('fundstrace:workspace-resize', {
        detail: { ...state, reason, phase },
      }));
    }

    function updateToggle(button, expanded, label, icon) {
      button.setAttribute('aria-expanded', String(expanded));
      button.setAttribute('aria-label', label);
      button.title = label;
      const image = button.querySelector('img');
      if (image) image.src = `/static/ui-icons/${icon}.svg`;
    }

    function applySidebarState() {
      const collapsed = state.sidebarCollapsed;
      workspace.classList.toggle('sidebar-collapsed', collapsed);
      sidebar.inert = collapsed;
      sidebar.setAttribute('aria-hidden', String(collapsed));
      resizeHandle.tabIndex = collapsed ? -1 : 0;
      const icon = state.view === 'split'
        ? (collapsed ? 'chevron-up' : 'chevron-down')
        : (collapsed ? 'chevron-right' : 'chevron-left');
      updateToggle(sidebarToggle, !collapsed, collapsed ? '展开查询区' : '收起查询区', icon);
    }

    function applyToolbarState() {
      const collapsed = state.toolbarCollapsed;
      toolbar.classList.toggle('is-collapsed', collapsed);
      updateToggle(toolbarToggle, !collapsed, collapsed ? '展开顶部工具带' : '收起顶部工具带', collapsed ? 'chevron-down' : 'chevron-up');
    }

    function updateViewMenu() {
      for (const [view, option] of Object.entries(viewOptions)) {
        option?.setAttribute('aria-checked', String(view === state.view));
      }
      if (viewCurrent) viewCurrent.textContent = viewLabels[state.view];
    }

    function setView(view) {
      if (!Object.prototype.hasOwnProperty.call(viewStates, view)) return;
      const preset = viewStates[view];
      if (view === state.view && state.sidebarCollapsed === preset.sidebarCollapsed
        && state.toolbarCollapsed === preset.toolbarCollapsed) return;
      if (drag) endResize({ pointerId: drag.pointerId }, false);
      root.clearTimeout?.(sidebarEndTimer); sidebarEndTimer = null;
      sidebarTransitionActive = false;
      workspace.classList.remove('sidebar-transitioning');
      toolbarTransitionActive = false;
      if (view !== 'focus') previousView = view;
      state.view = view;
      Object.assign(state, preset);
      if (state.sidebarCollapsed && (sidebar.contains(doc.activeElement) || doc.activeElement === resizeHandle)) sidebarToggle.focus();
      // A view change is chrome only; its receipt must never request sidebar construction.
      emitResize('workspace-view', 'prepare');
      workspace.classList.add('workspace-view-changing');
      workspace.setAttribute('data-workspace-view', view);
      applySidebarState();
      applyToolbarState();
      updateSidebarBounds('workspace-view', false);
      updateViewMenu();
      emitResize('workspace-view');
      emitResize('workspace-view', 'end');
      const version = ++viewChangeVersion;
      const finishViewChange = () => {
        if (version === viewChangeVersion) workspace.classList.remove('workspace-view-changing');
      };
      if (root.requestAnimationFrame) root.requestAnimationFrame(finishViewChange);
      else finishViewChange();
    }

    function toggleFocus() {
      setView(state.view === 'focus' ? previousView : 'focus');
    }

    function setSidebarCollapsed(collapsed) {
      collapsed = Boolean(collapsed);
      if (collapsed === state.sidebarCollapsed) return;
      if (drag) endResize({ pointerId: drag.pointerId }, false);
      if (collapsed && (sidebar.contains(doc.activeElement) || doc.activeElement === resizeHandle)) sidebarToggle.focus();
      state.sidebarCollapsed = collapsed;
      if (state.view === 'split') viewStates.split.sidebarCollapsed = collapsed;
      // Camera reads the starting geometry before CSS changes the sidebar.
      emitResize('sidebar', 'prepare');
      sidebarTransitionActive = true;
      workspace.classList.add('sidebar-transitioning');
      applySidebarState();
      updateSidebarBounds('sidebar', false);
      emitResize('sidebar');
      root.clearTimeout?.(sidebarEndTimer);
      const reduced = root.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
      const durations = (root.getComputedStyle?.(sidebar).transitionDuration || '0.22s').split(',').map(value => {
        const amount = Number.parseFloat(value) || 0;
        return value.trim().endsWith('ms') ? amount : amount * 1000;
      });
      const duration = Math.max(...durations);
      if (reduced || duration === 0) finishSidebarTransition();
      else sidebarEndTimer = root.setTimeout?.(finishSidebarTransition, duration + 34);
    }

    function setToolbarCollapsed(collapsed) {
      collapsed = Boolean(collapsed);
      if (collapsed === state.toolbarCollapsed) return;
      state.toolbarCollapsed = collapsed;
      if (state.view === 'split') viewStates.split.toolbarCollapsed = collapsed;
      toolbarTransitionActive = true;
      applyToolbarState();
      updateSidebarBounds('toolbar', false);
      emitResize('toolbar');
    }

    function bounds() {
      const viewport = workspace.getBoundingClientRect().width || root.innerWidth;
      // The dock reserves space for both panes. Clamp only the displayed
      // table width, so folding the Agent recovers the user's wider table.
      const dock = doc.getElementById('agentPreviewDock');
      const docked = dock?.parentElement && !dock.hidden && !dock.parentElement.hasAttribute('data-agent-overlay');
      // Keep the existing upper bound in small standalone windows. The 300px
      // floor includes the scrollbar, whose actual width belongs to the table.
      const canvasSpace = docked ? dockedCanvasMinimum : Math.min(200, Math.max(44, viewport - 360));
      const maximum = Math.max(0, Math.min(760, viewport - canvasSpace));
      return { minimum: Math.min(viewport < tableMinimum + 44 ? 288 : tableMinimum, maximum), maximum };
    }

    function updateSidebarBounds(reason, notify = true) {
      if (state.view === 'split') {
        updateBottomBounds(reason, notify);
        return;
      }
      const { minimum, maximum } = bounds();
      // CSS combines this bound with its responsive default or the user's width.
      // Never overwrite the preference with a temporarily constrained width.
      workspace.style.setProperty('--sidebar-maximum-width', `${maximum}px`);
      workspace.style.setProperty('--sidebar-minimum-width', `${minimum}px`);
      workspace.style.setProperty('--sidebar-width', preferredSidebarWidth === null ? '' : `${Math.max(minimum, preferredSidebarWidth)}px`);
      const width = preferredSidebarWidth ?? sidebar.getBoundingClientRect().width;
      const next = Math.round(Math.min(maximum, Math.max(minimum, width)));
      resizeHandle.setAttribute('aria-valuemin', String(minimum));
      resizeHandle.setAttribute('aria-valuemax', String(maximum));
      resizeHandle.setAttribute('aria-valuenow', String(next));
      resizeHandle.setAttribute('aria-valuetext', next + ' 像素');
      resizeHandle.setAttribute('aria-orientation', 'vertical');
      resizeHandle.setAttribute('aria-label', '调整查询区宽度');
      if (notify && !state.sidebarCollapsed) emitResize(reason);
    }

    function bottomBounds() {
      const height = Math.max(0, workspace.getBoundingClientRect().height || 0);
      const maximum = Math.max(0, Math.floor(height - Math.min(140, height)));
      return { minimum: Math.min(240, maximum), maximum, height };
    }

    function updateBottomBounds(reason, notify = true) {
      const { minimum, maximum, height } = bottomBounds();
      if (preferredBottomHeight === null) preferredBottomHeight = Math.round(height * 0.44);
      const next = Math.round(Math.min(maximum, Math.max(minimum, preferredBottomHeight)));
      workspace.style.setProperty('--workspace-bottom-height', `${next}px`);
      resizeHandle.setAttribute('aria-valuemin', String(minimum));
      resizeHandle.setAttribute('aria-valuemax', String(maximum));
      resizeHandle.setAttribute('aria-valuenow', String(next));
      resizeHandle.setAttribute('aria-valuetext', next + ' 像素');
      resizeHandle.setAttribute('aria-orientation', 'horizontal');
      resizeHandle.setAttribute('aria-label', '调整查询区高度');
      if (notify && !state.sidebarCollapsed) emitResize(reason);
    }

    function resizeTo(size, split, limits) {
      const next = Math.round(Math.min(limits.maximum, Math.max(limits.minimum, size)));
      if ((split || preferredSidebarWidth !== null) && Number(resizeHandle.getAttribute('aria-valuenow')) === next) return;
      if (split) preferredBottomHeight = next;
      else preferredSidebarWidth = next;
      updateSidebarBounds(split ? 'sidebar-height' : 'sidebar-width');
    }

    sidebarToggle.addEventListener('click', event => {
      if (!suppressToggle || event.detail === 0) setSidebarCollapsed(!state.sidebarCollapsed);
      suppressToggle = false;
    });
    toolbarToggle.addEventListener('click', () => setToolbarCollapsed(!state.toolbarCollapsed));
    sidebar.addEventListener('transitionend', event => {
      if (event.target === sidebar && (event.propertyName === 'width' || event.propertyName === 'height')) {
        finishSidebarTransition();
      }
    });
    function finishSidebarTransition() {
      if (!sidebarTransitionActive) return;
      sidebarTransitionActive = false;
      workspace.classList.remove('sidebar-transitioning');
      root.clearTimeout?.(sidebarEndTimer); sidebarEndTimer = null;
      updateSidebarBounds('sidebar', false);
      emitResize('sidebar', 'end');
    }
    toolbar.addEventListener('transitionend', event => {
      if (toolbarTransitionActive && event.target === toolbar && event.propertyName === 'height') {
        toolbarTransitionActive = false;
        // Keep the final size correct even where ResizeObserver is unavailable.
        updateSidebarBounds('toolbar', false);
        emitResize('toolbar', 'end');
      }
    });
    for (const [view, option] of Object.entries(viewOptions)) {
      option?.addEventListener('click', () => {
        setView(view);
        viewButton?.focus();
      });
    }

    function markResizing(split) {
      workspace.classList.add('is-resizing');
      doc.body.classList.add('workspace-resizing');
      doc.body.classList.toggle('workspace-resizing-vertical', split);
    }
    function beginResize(handle, event) {
      if (drag || event.button !== 0 || event.isPrimary === false) return;
      suppressToggle = false;
      if (state.sidebarCollapsed || workspace.closest?.('[data-agent-dragging]')) return;
      if (handle === sidebarToggle && sidebarTransitionActive) return;
      finishSidebarTransition();
      handle.focus({ preventScroll: true });
      const split = state.view === 'split';
      drag = { handle, pointerId: event.pointerId, split, startX: event.clientX, startY: event.clientY,
        preference: split ? preferredBottomHeight : preferredSidebarWidth,
        startWidth: sidebar.getBoundingClientRect().width,
        startHeight: sidebar.getBoundingClientRect().height };
      handle.setPointerCapture(event.pointerId);
      if (handle === resizeHandle) markResizing(split);
      event.preventDefault();
    }
    function moveResize(event) {
      if (!drag || event.pointerId !== drag.pointerId) return;
      const delta = drag.split ? drag.startY - event.clientY : event.clientX - drag.startX;
      if (!Number.isFinite(delta) || (!drag.moved && Math.abs(delta) < 3) || drag.delta === delta) return;
      if (!drag.moved && drag.handle === sidebarToggle) markResizing(drag.split);
      drag.moved = true;
      drag.delta = delta;
      const size = (drag.split ? drag.startHeight : drag.startWidth) + delta;
      const limits = drag.split ? bottomBounds() : bounds();
      drag.fold = showFoldIntent(resizeHandle, limits.minimum - size);
      resizeTo(size, drag.split, limits);
    }
    function endResize(event, notify = true, cancel = false) {
      if (!drag || event.pointerId !== drag.pointerId) return;
      const { handle, pointerId, split, preference, moved, fold } = drag;
      drag = null;
      showFoldIntent(resizeHandle, 0);
      if (handle === sidebarToggle) suppressToggle = cancel || moved;
      if (cancel && moved) {
        if (split) preferredBottomHeight = preference;
        else preferredSidebarWidth = preference;
        updateSidebarBounds('cancel', false);
      }
      workspace.classList.remove('is-resizing');
      doc.body.classList.remove('workspace-resizing');
      doc.body.classList.remove('workspace-resizing-vertical');
      if (handle.hasPointerCapture?.(pointerId)) handle.releasePointerCapture(pointerId);
      if (notify && moved) emitResize(split ? 'sidebar-height' : 'sidebar-width', 'end');
      if (notify && fold && !cancel) {
        // Start the transition at the floor. Restore the pre-drag preference
        // for the next expansion without committing a temporary width.
        setSidebarCollapsed(true);
        if (split) preferredBottomHeight = preference;
        else preferredSidebarWidth = preference;
      } else if (moved && !cancel && !split) saveSidebarWidth();
    }
    const cancelResize = event => endResize(event, true, true);
    for (const handle of [resizeHandle, sidebarToggle]) {
      handle.addEventListener('pointerdown', event => beginResize(handle, event));
      handle.addEventListener('pointermove', moveResize);
      handle.addEventListener('pointerup', event => { moveResize(event); endResize(event); });
      handle.addEventListener('pointercancel', cancelResize);
      handle.addEventListener('lostpointercapture', cancelResize);
    }
    root.addEventListener('blur', () => { if (drag) cancelResize(drag); });
    root.addEventListener('keydown', event => {
      if (drag && event.key === 'Escape' && !event.isComposing) {
        event.preventDefault(); event.stopImmediatePropagation?.(); cancelResize(drag);
      }
    }, true);
    resizeHandle.addEventListener('keydown', event => {
      if (state.sidebarCollapsed || drag || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
      const split = state.view === 'split';
      const direction = split
        ? (event.key === 'ArrowUp' ? 1 : event.key === 'ArrowDown' ? -1 : 0)
        : (event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0);
      const limit = event.key === 'Home' ? 'minimum' : event.key === 'End' ? 'maximum' : null;
      if (!direction && !limit) return;
      event.preventDefault();
      finishSidebarTransition();
      const limits = split ? bottomBounds() : bounds();
      const current = sidebar.getBoundingClientRect()[split ? 'height' : 'width'];
      resizeTo(limit ? limits[limit] : current + direction * (event.shiftKey ? 50 : 20), split, limits);
      if (!split) saveSidebarWidth();
    });
    workspace.setAttribute('data-workspace-view', state.view);
    applySidebarState();
    applyToolbarState();
    updateViewMenu();
    updateSidebarBounds('mount', false);

    root.addEventListener('resize', () => updateSidebarBounds('window'));
    if (typeof root.ResizeObserver === 'function') {
      let { width: observedWidth, height: observedHeight } = workspace.getBoundingClientRect();
      const resizeObserver = new root.ResizeObserver(() => {
        const { width, height } = workspace.getBoundingClientRect();
        const changed = state.view === 'split' ? height !== observedHeight : width !== observedWidth;
        observedWidth = width; observedHeight = height;
        // Toolbar and host-slot resizing need the same bounds as browser resizing.
        // updateSidebarBounds clamps display only, retaining the user's preference.
        if (changed) updateSidebarBounds('workspace-size');
      });
      resizeObserver.observe(workspace);
    }

    const controller = {
      minimumDockedWidth: tableMinimum + dockedCanvasMinimum,
      setSidebarCollapsed,
      setToolbarCollapsed,
      setView,
      toggleFocus,
      getState: () => ({ ...state }),
    };
    workspace.fundsWorkspaceShell = controller;
    return controller;
  }

  root.FundsWorkspaceShell = { mount, showFoldIntent };
  if (root.document.readyState === 'loading') root.document.addEventListener('DOMContentLoaded', () => mount(), { once: true });
  else mount();
})(window);
