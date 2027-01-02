/* Classic script loaded after app.js. Its shared lexical bindings are the command
 * adapter boundary; transient selection stays outside persistent history.
 * History contains IDs, display choices and geometry only, never graph facts/photos. */
(function () {
  'use strict';

  const copy = value => JSON.parse(JSON.stringify(value));
  const order = (a, b) => a < b ? -1 : a > b ? 1 : 0;
  const point = value => value && Number.isFinite(value.x) && Number.isFinite(value.y)
    ? { x: value.x, y: value.y } : null;
  const cameraOffset = () => point(state.graphCamera?.getOffset?.()) || { x: 0, y: 0 };
  function cameraTransform(value, offset) {
    return value && Number.isFinite(value.scale) && value.scale > 0 && point(value)
      ? { scale: value.scale, x: value.x, y: value.y } : { scale: 1, ...offset };
  }
  function restoreCamera(snapshot) {
    state.graphCamera?.resize?.();
    state.graphCamera?.cancelFocus?.('history');
    const matrix = copy(snapshot.camera), current = cameraTransform(state.graphCamera?.getTransform?.(), cameraOffset());
    const captured = cameraTransform(snapshot.cameraTransform, point(snapshot.cameraOffset) || { x: 0, y: 0 });
    const scale = current.scale / captured.scale;
    // Apply current chrome affine × inverse(captured chrome affine). This keeps
    // both composition zoom and translation outside geometry undo/rollback.
    for (const i of [0, 1, 3, 4]) matrix[i] *= scale;
    matrix[6] = (matrix[6] - captured.x) * scale + current.x;
    matrix[7] = (matrix[7] - captured.y) * scale + current.y;
    const group = state.graph?.get?.('group'), live = group?.getMatrix?.();
    if (!live || matrix.some((v,i) => v !== live[i])) group?.setMatrix?.(matrix);
  }
  let gesture = null, bound = false;
  let membershipToken = 0, membershipSequence = 0, membershipDraining = false;
  let membershipContext = caseContext(), membershipDesired = new Map(), membershipActive = new Map();
  let membershipFailures = new Map(), membershipWaiters = [], membershipSettled = 0;
  const membershipListeners = new Set(), trackedWrites = new Set();
  const controls = '#btnBulkTrack,#btnClearGraph,#layoutSel,#btnRelayout,#btnArrangeLabels,#showIdCk,#showPhotoCk,#graphLabelMode,#btnNeighborhood,#btnExpandNeighbors,#btnGraphOverview,#neighborAccount,#neighborDirection,#edgeLabelGroup .edge-ck, #toolbarDisplayExtra .edge-ck';

  function copyPositions(source) {
    const positions={};
    for (const id of Object.keys(source)) {
      const p=point(source[id]);
      if (p) positions[id]=p;
    }
    return positions;
  }

  function livePositions() {
    const positions=copyPositions(state.positions);
    for (const node of state.graph?.getNodes() || []) {
      const model = node.getModel(), saved = positions[model.id];
      if (saved && saved.x===model.x && saved.y===model.y) continue;
      const p = point(model); if (p) positions[model.id] = p;
    }
    return positions;
  }

  function capture({ includeDerived = true } = {}) {
    // Async commands can finish between animation/ResizeObserver samples.
    state.graphCamera?.resize?.();
    const positions=livePositions();
    const edgeSnapshotLabels = {};
    for (const id of Object.keys(state.edgeSnapshotLabels)) {
      const value = state.edgeSnapshotLabels[id];
      if (!includeDerived && value.manual === false) continue;
      const geometry = {};
      for (const key of ['lx', 'ly', 'bw', 'bh']) if (Number.isFinite(value[key])) geometry[key] = value[key];
      if(typeof value.manual==='boolean')geometry.manual=value.manual;
      if (Object.keys(geometry).length) edgeSnapshotLabels[id] = geometry;
    }
    const edgeLabelPos = {}, edgeBendPos = {};
    for (const [id, ratio] of Object.entries(state.edgeLabelPos)) if (Number.isFinite(ratio)) edgeLabelPos[id] = ratio;
    for (const [id, values] of Object.entries(state.edgeBendPos)) edgeBendPos[id] = values.map(point).filter(Boolean);
    const view = state.graphView;
    const edgeTypes = Object.fromEntries(Object.entries(state.edgeTypes).filter(([, type]) => ['line', 'polyline', 'quadratic', 'loop'].includes(type)));
    const autoRoutes={};
    for (const id of Object.keys(view.autoRoutes || {})) {
      const route = view.autoRoutes[id];
      // A manual line may retain a previous automatic recipe for the next
      // switch back. Only discard arcs the live edge will actually rebuild.
      if (!includeDerived && route.curvePolicy === 'compact-arc'
        && state.graphView.edgeItems.get(id)?.getModel().curvePolicy === 'compact-arc'
        && !state.edgeTypes[id] && !state.edgeBendPos[id]?.length) continue;
      const source=point(route.source),target=point(route.target),controlPoints=(route.controlPoints||[]).map(point).filter(Boolean);
      if(!source||!target||controlPoints.length!==1)continue;
      autoRoutes[id]={source,target,controlPoints};
      if(['screen-right','compact-arc','obstacle-aware'].includes(route.curvePolicy))autoRoutes[id].curvePolicy=route.curvePolicy;
    }
    // Stable positions go first so a membership edit need not store two
    // copies of the unchanged prefix of a large canvas history entry.
    return { positions, trackedIds: [...state.tracked].sort(order), resolutionRevision: state.lastGraph.resolution_revision ?? null,
      edgeLabelPos, edgeBendPos, edgeSnapshotLabels, edgeTypes,
      autoRoutes,
      layout: state.layout, layoutDirection: state.layoutDirection, edgeType: state.edgeType, edgeLabels: [...state.edgeLabels].sort(order),
      showIds: state.showIds, showPhotos: state.showPhotos, presentation: newGraphPresentation(state.presentation),
      graphView: { visibleIds: view.visibleIds ? [...view.visibleIds].sort(order) : null,
        root: view.root, direction: view.direction, labelMode: view.labelMode },
      ...captureCamera() };
  }

  function captureCamera() {
    const matrix = state.graph?.get?.('group')?.getMatrix?.(), offset = cameraOffset();
    return { camera: matrix ? Array.from(matrix) : [1, 0, 0, 0, 1, 0, 0, 0, 1],
      cameraOffset: offset, cameraTransform: cameraTransform(state.graphCamera?.getTransform?.(), offset) };
  }

  function syncControls() {
    syncEdgeTypeControl();
    for (const [selector, value] of [['#layoutSel', state.layout],
      ['#graphLabelMode', state.graphView.labelMode], ['#neighborAccount', state.graphView.root || ''],
      ['#neighborDirection', state.graphView.direction]]) {
      const node = $(selector); if (node && (!selector.startsWith('#neighbor') || !window.FundsNeighborhoodActions)) node.value = value;
    }
    if ($('#showIdCk')) $('#showIdCk').checked = state.showIds;
    if ($('#showPhotoCk')) $('#showPhotoCk').checked = state.showPhotos;
    $$('#edgeLabelGroup .edge-ck, #toolbarDisplayExtra .edge-ck').forEach(node => { node.checked = state.edgeLabels.has(node.dataset.em); });
    window.FundsRibbonCommands?.sync();
    window.FundsNeighborhoodActions?.update();
  }

  const editsBlocked = () => !!state.firstScreen || !!state.screenFailed
    || !!window.FundsImportWorkflow?.externalStatus?.(caseContext())?.length || !!window.FundsAccountActions?.blocked(caseContext()) || !!window.FundsMainAccountsActions?.blocked(caseContext());

  function update(status = history.status()) {
    window.FundsCanvasDrafts?.schedule();
    const unavailable = status.busy || state.graphLoading || !state.caseId || !!layoutJob || !!gesture || editsBlocked();
    for (const [selector, available, label, name, shortcut] of [
      ['#btnUndo', status.canUndo, status.undoLabel, '撤销', 'Ctrl+Z / ⌘Z'], ['#btnRedo', status.canRedo, status.redoLabel, '重做', 'Ctrl+Shift+Z / ⇧⌘Z'],
    ]) {
      const node = $(selector); if (!node) continue;
      node.disabled = unavailable || !available;
      const action = available ? name : `暂无可${name}的画布编辑`;
      node.title = `${action}（${shortcut}）${label ? '：' + label : ''}${status.message ? '；' + status.message : ''}`;
    }
    if (!bound) { publishMembership(); return; }
    $$(controls).forEach(node => { node.disabled = unavailable; });
    if ($('#btnNeighborhood')) $('#btnNeighborhood').disabled = unavailable || !state.lastGraph.nodes.length;
    if ($('#btnExpandNeighbors')) $('#btnExpandNeighbors').disabled = unavailable || !state.graphView.visibleIds || !state.graphView.remaining;
    if ($('#btnGraphOverview')) $('#btnGraphOverview').disabled = unavailable || (!state.graphView.visibleIds && !graphViewIsFiltered());
    $$('#flowTbody .act-track,#drawer .act-track').forEach(node => { node.disabled = unavailable; });
    const container = $('#graphContainer');
    if (container) container.style.pointerEvents = status.busy&&layoutJob?.phase!=='computing' ? 'none' : '';
    if ($('#btnFit')) $('#btnFit').disabled=!graphCameraInteractionAllowed();
    syncMinimapNavigation(true);
    for(const selector of ['#btnCanvasSave','#btnCanvasClone','#btnExportPng'])if($(selector))$(selector).disabled=unavailable;
    window.FundsCanvasActions?.sync();
    syncEdgeTypeControl();
    window.FundsRibbonCommands?.sync();
    publishMembership();
    window.FundsNeighborhoodActions?.update();
    window.FundsNodeFinderActions?.update();
  }

  function waitLayout(context) {
    return new Promise((resolve, reject) => {
      const deadline = Date.now() + 30000;
      let timer;
      const done = (value, error) => {
        clearTimeout(timer); window.removeEventListener('funds:graph-metric', check);
        if (error) reject(error); else resolve(value);
      };
      function check() {
        clearTimeout(timer);
        if (!isCurrentCase(context)) return done(false);
        if (!layoutJob) return done(true);
        if (Date.now() >= deadline) {
          cancelGraphLayout({notify:false}); return done(false, new Error('布局未能完成，请重新布局后重试。'));
        }
        timer = setTimeout(check, 50);
      }
      window.addEventListener('funds:graph-metric', check);
      // Existing renderer zero-delay camera/save work must finish before capture-after.
      timer = setTimeout(check, 0);
    });
  }

  async function refreshRows(context) {
    try { await doSearch(state.search.page || 1, { refresh: true }); }
    catch (error) {
      if (isCurrentCase(context)) toast('画布已更新，流水表格暂未刷新', 'warn', context);
      return;
    }
  }

  function revealMembership(ids) {
    // Appending is a membership change, not a request to shrink the view.
    // The renderer records genuinely new accounts for explicit navigation.
    if(ids.size&&state.graphView.recentNodeIds?.size)updateGraphViewStatus();
  }

  // A withdrawal or replacement screen retires this operation even when
  // the case and canvas binding itself does not change.
  function membershipOwner(context) {
    const token = membershipToken;
    return () => token === membershipToken && isCurrentCase(context)
      && !state.screenRefreshRequired && !state.screenFailed && !state.firstScreen
      && !window.FundsUnifiedImport?.pendingWithdrawal?.(context);
  }

  // The tracked Set is replaced on publication. Retire its files at the
  // first authoritative receipt, without cancelling this command's readback.
  const supersededMembers = new WeakSet();
  function trackedWrite(context, write) {
    const record = { context, current: membershipOwner(context), promise: null };
    // Retain the sent operation independently of any open table or history binding.
    record.promise = Promise.resolve().then(() => {
      if (!record.current()) throw new Error('画布已变化，请重新确认。');
      revokeGraphReads();
      return write();
    }).then(result => {
      const ids = result?.tracked_ids;
      if (record.current() && Array.isArray(ids)) {
        if (ids.length !== state.tracked.size || !ids.every(id => state.tracked.has(id))) {
          supersededMembers.add(state.tracked);
          revokeCanvasOutputs();
          window.FundsTableDrafts?.withdrawMembership?.(null);
        } else supersededMembers.delete(state.tracked);
      }
      return result;
    }).finally(() => {
      // Includes compensation writes: no read taken before or during the
      // transaction may restore membership that it has just replaced.
      if (isCurrentCase(context)) revokeGraphReads();
    });
    trackedWrites.add(record);
    return record.promise.finally(() => { trackedWrites.delete(record); }).catch(async error => {
      if (record.current()) await reconcileCanvasError(error, context);
      // A failed write has no readback. An independent contradiction
      // still retires its original graph, even on an unrelated PUT error.
      if (record.current() && record.disproved === state.tracked) await refreshChangedScreen({ retry: true });
      throw error;
    });
  }
  const replaceTracked = (context, expected, desired, review, authorized) => trackedWrite(context, () => {
    if (authorized && !authorized()) throw new Error('画布已变化，请重新确认。');
    if (review && !review.current()) throw new Error('核对窗口已失效，请重新打开核对。');
    return api('/api/track/state', { method: 'PUT',
      ...jsonOpts({ case_id: context.caseId, canvas_id: context.canvasId || 0,
        expected_ids: expected, desired_ids: desired, ...(review ? { review_token: review.token } : {}) }) });
  });

  function uncertain(context) {
    if (!isCurrentCase(context)) return;
    // Revoke the unconfirmed facts as well as their undo chain. Re-selecting the
    // canvas (or reloading) fetches authoritative state before editing resumes.
    activateCanvas(state.canvasId);
    const scope = caseContext();
    window.FundsFeedback?.task({ id: 'canvas:tracking', scope, status: 'unknown', title: '追踪结果待核对',
      detail: '尚不能确认本次上图结果。重新读取当前画布，不会再次提交。', actions: [{ id: 'read', label: '重新读取画布', run: async () => {
        if (!isCurrentCase(scope)) return;
        try {
          await loadGraph(true, scope);
          if (!isCurrentCase(scope) || state.graphLoading || state.screenRefreshRequired) return;
          window.FundsFeedback?.task({ id: 'canvas:tracking', scope, status: 'success', title: '画布状态已重新读取', detail: '请核对当前画布后继续操作。' });
        } catch (_) { if (isCurrentCase(scope)) toast('画布状态暂不可用，请稍后再次读取。', 'warn', scope); }
      } }] });
  }

  async function mutateTracked(context, write, prepare, before = capture()) {
    const current = membershipOwner(context);
    const previous = { forceFit: state.forceFit, justAdded: state.justAdded,
      lastGraph: state.lastGraph, mainAccounts: state.mainAccounts, focusNodes: state.focusNodes };
    let result;
    try { result = await write(before.trackedIds); }
    catch (error) {
      // HTTP rejections are explicit failures. A missing fetch/JSON receipt may
      // follow a committed write, so the old graph cannot remain authoritative.
      if (current() && (error.name === 'TypeError' || error.name === 'SyntaxError')) uncertain(context);
      throw error;
    }
    if (!current()) return null;
    const afterIds = result.tracked_ids;
    if (!Array.isArray(afterIds)) {
      uncertain(context);
      throw new Error('追踪响应缺少完整集合，状态无法确认，请重新加载当前画布。');
    }
    try {
      if (prepare) prepare(result);
      // The editor owns the one row refresh after checking the write receipt.
      const previousPublication = publishedGraphSequence;
      await loadGraph(true, context, { tableQuery: 'caller' });
      if (!current()) return null;
      if (publishedGraphSequence === previousPublication
          || JSON.stringify([...state.tracked].sort(order)) !== JSON.stringify([...afterIds].sort(order))) {
        // No publication or a competing membership is not a failed read
        // of our own edit. Neither authorizes an inverse write.
        uncertain(context);
        return null;
      }
      await waitLayout(context);
    } catch (error) {
      if (!current()) return null;
      try { await replaceTracked(context, afterIds, before.trackedIds); }
      catch (_) {
        if (!current()) return null;
        uncertain(context);
        throw new Error('追踪状态无法确认，请重新加载当前画布。');
      }
      if (!current()) return null;
      if (before.resolutionRevision !== (state.lastGraph.resolution_revision ?? null)) {
        // Compensation changes tracked membership only. It cannot undo newly
        // imported account evidence or make the previous graph authoritative.
        try {
          await loadGraph(false, context);
          if (current()) applyGraphOverview();
        } catch (_) { if (current()) uncertain(context); }
        throw error;
      }
      // Failed reads leave the old drawing intact; layout/render failure can
      // occur after publication, so that case also redraws the old geometry.
      const published = state.lastGraph !== previous.lastGraph;
      for (const key of ['positions', 'edgeLabelPos', 'edgeBendPos', 'edgeSnapshotLabels', 'edgeTypes']) state[key] = copy(before[key]);
      Object.assign(state, previous);
      state.tracked = new Set(before.trackedIds);
      state.graphView.fullIndex = FundsGraphView.createIndex(previous.lastGraph);
      const view = state.graphView, saved = before.graphView;
      view.autoRoutes=copy(before.autoRoutes||{});
      view.visibleIds = saved.visibleIds ? new Set(saved.visibleIds) : null;
      view.root = saved.root; view.direction = saved.direction; view.labelMode = saved.labelMode;
      const adjacent = view.direction === 'in' ? view.fullIndex.incoming : view.direction === 'out' ? view.fullIndex.outgoing : view.fullIndex.neighbors;
      view.remaining = view.visibleIds ? [...(adjacent.get(view.root) || [])].filter(id => !view.visibleIds.has(id)).length : 0;
      if (published) {
        try {
          cancelGraphLayout(); state.forceFit = false; state.justAdded = null; state.forceRebuild = true;
          renderGraph(); state.forceRebuild = false;
          restoreCamera(before); state.graph?.paint();
          scheduleGraphViewport(); scheduleGraphLabels();
          state.forceFit = previous.forceFit; state.justAdded = previous.justAdded;
        } catch (_) {
          uncertain(context);
          throw new Error('追踪状态无法确认，请重新加载当前画布。');
        }
      }
      if (window.FundsTableDrafts?.membershipChanged) await refreshRows(context);
      throw error;
    }
    if (!current()) return null;
    await refreshRows(context);
    return current() ? result : null;
  }

  async function restore(target, expected) {
    const context = caseContext(), current = membershipOwner(context);
    const selectedIds = new Set(state.graphSelection?.ids || []);
    if (!current() || !state.caseId || state.graphLoading) return false;
    // An old history entry cannot disprove an already-current display.
    if (expected.trackedIds.length !== state.tracked.size || !expected.trackedIds.every(id => state.tracked.has(id))) return false;
    const revision = state.lastGraph.resolution_revision ?? null;
    if (target.resolutionRevision !== revision || expected.resolutionRevision !== revision) {
      invalidateResolution(); return false;
    }
    let written = target.trackedIds;
    try {
      const receipt = await replaceTracked(context, expected.trackedIds, target.trackedIds);
      if (Array.isArray(receipt?.tracked_ids)) written = receipt.tracked_ids;
    }
    catch (error) {
      if (current() && (error.name === 'TypeError' || error.name === 'SyntaxError')) uncertain(context);
      throw error;
    }
    if (!current()) return false;
    let read;
    try {
      do { read = await readGraphData(false, context); }
      while (read && current() && read.sequence !== graphRequestSequence);
    }
    catch (error) {
      if (current()) {
        try {
          await replaceTracked(context, written, expected.trackedIds);
          if (current() && window.FundsTableDrafts?.membershipChanged) await refreshRows(context);
        } catch (_) {
          if (!current()) return false;
          uncertain(context);
          throw new Error('恢复失败且未能确认追踪集合回滚，请重新打开当前画布。');
        }
      }
      throw error;
    }
    if (!current()) return false;
    if (!read) return false;
    const graph = read.graph;
    const same = (left, right) => JSON.stringify([...left].sort(order)) === JSON.stringify([...right].sort(order));
    if (Array.isArray(graph.tracked_ids) && !same(written, target.trackedIds) && same(graph.tracked_ids, written)) {
      // The ledger changed since: a step whose anchor came back drew what holds now. The history no longer applies.
      await loadGraph(false, context);
      if (current()) { invalidateResolution(); applyGraphOverview(); }
      return false;
    }
    if (!Array.isArray(graph.tracked_ids)
      || (target.membershipDigest && graph.membership_digest!==target.membershipDigest)
      || JSON.stringify([...graph.tracked_ids].sort(order)) !== JSON.stringify([...target.trackedIds].sort(order))) {
      uncertain(context);
      return false;
    }
    try {
      if ((graph.resolution_revision ?? null) !== target.resolutionRevision) {
        await loadGraph(false, context);
        if (current()) { invalidateResolution(); applyGraphOverview(); }
        return false;
      }
      applyHistorySnapshot(target, read, selectedIds, expected);
      await refreshRows(context);
      return current();
    } catch (error) {
      // The tracked-set write is already committed. Revoke a partial display
      // instead of retaining an undo chain or overwriting a concurrent writer.
      if (current()) uncertain(context);
      throw error;
    }
  }

  // Only a pure membership change may retain the previous scene. Compare
  // display inputs and the coordinates of every surviving item after the
  // authoritative membership and resolution checks in restore().
  function reusableMembership(target, expected, graph) {
    const view=state.graphView;
    if (!expected || !state.graphInited || !view.clipIndex || view.exportDepth || state.forceRebuild
      || graph.nodes.length<8000 || view.nodeItems.size<8000 || view.visibleIds || target.graphView.visibleIds
      || graphViewIsFiltered() || !state.graph.removeItem || !state.graph.addItems
      || target.trackedIds.length===expected.trackedIds.length || view.pendingRecent
      || view.recentItems?.size || view.openingSnapshot || view.openingFit) return false;
    for (const key of ['layout','layoutDirection','edgeType','edgeLabels','showIds','showPhotos','presentation','graphView',
      'edgeLabelPos','edgeBendPos','edgeTypes','edgeSnapshotLabels','autoRoutes']) {
      if (JSON.stringify(target[key])!==JSON.stringify(expected[key])) return false;
    }
    for (const node of graph.nodes) {
      const id=node.account, next=target.positions[id], live=view.nodeItems.get(id)?.getModel();
      if (!next || (live && (live.x!==next.x || live.y!==next.y))) return false;
    }
    return true;
  }

  function applyHistorySnapshot(target, read, selectedIds, expected) {
    const graph = read.graph;
    const reuse = reusableMembership(target,expected,graph), journey = window.FundsGraphMotion?.capture(state.graph);
    retireGraphConsumers(caseContext(), graph);
    closeDrawer(); cancelGraphLayout();
    if (!reuse) resetGraphView();
    state.lastGraph = graph; state.tracked = new Set(graph.tracked_ids);
    state.mainAccounts = new Set(graph.main_accounts || []);
    state.focusNodes = new Map((graph.focus_nodes || []).map(value => [value.account, value.scale || 1.6]));
    // History travel passes a freshly decoded snapshot (or a detached
    // coordinate dictionary reconstructed for one membership edit).
    // Geometry compensation alone may share points with its rollback copy.
    state.positions=expected ? target.positions : copyPositions(target.positions || {});
    for (const key of ['edgeLabelPos', 'edgeBendPos', 'edgeSnapshotLabels', 'edgeTypes']) state[key] = copy(target[key] || {});
    for (const key of ['layout', 'edgeType', 'showIds', 'showPhotos']) state[key] = target[key];
    state.layoutDirection = target.layoutDirection === 'TB' ? 'TB' : 'LR';
    state.edgeLabels = new Set(target.edgeLabels);
    state.presentation = newGraphPresentation(target.presentation);
    const view = state.graphView, saved = target.graphView;
    view.autoRoutes=copy(target.autoRoutes||{});
    view.fullIndex = FundsGraphView.createIndex(graph);
    view.visibleIds = saved.visibleIds ? new Set(saved.visibleIds.filter(id => view.fullIndex.nodeById.has(id))) : null;
    view.root = saved.root; view.direction = saved.direction; view.labelMode = saved.labelMode;
    const adjacent = saved.direction === 'in' ? view.fullIndex.incoming : saved.direction === 'out' ? view.fullIndex.outgoing : view.fullIndex.neighbors;
    view.remaining = view.visibleIds ? [...(adjacent.get(saved.root) || [])].filter(id => !view.visibleIds.has(id)).length : 0;
    state.forceFit = false; state.justAdded = null; state.forceRebuild = !reuse;
    renderGraph(null, reuse); state.forceRebuild = false;
    window.watchGraphAsking?.();
    restoreCamera(target);
    state.graphSelection?.rebind(selectedIds);
    state.graphSelection?.refresh();
    // Text is measured on the final shapes, before any of them starts to travel.
    if (journey && state.graphView.clipIndex) applyGraphViewport(); else scheduleGraphViewport();
    if (!state.graphView.clipIndex) scheduleGraphLabels();
    if (journey) window.FundsGraphMotion.play(state.graph, journey);
    state.graph?.paint();
    syncControls();
    // The membership write and authoritative read have already succeeded.
    // A preference-store failure must not revoke the restored graph.
    try {
      saveEdgeLabels();
      preferenceStorage.setItem('fund_edge_type', state.edgeType);
      preferenceStorage.setItem('fund_show_ids', state.showIds ? '1' : '0');
      preferenceStorage.setItem('fund_show_photos', state.showPhotos ? '1' : '0');
    } catch (_) {
      toast('画布已恢复，显示偏好未能保存到本机。', 'warn', caseContext());
    }
    updateHeader(); updateGraphViewStatus();
    publishedGraphSequence = read.sequence;
  }

  // Absolute coordinates anchor each move. Replaying the forward delta from
  // those originals preserves the recorded floats without accumulating drift.
  function movePosition(row, after, delta) {
    return after ? { x: row[3] ?? row[1] + delta[0], y: row[4] ?? row[2] + delta[1] }
      : { x: row[1], y: row[2] };
  }

  function edgeMoveGeometry(key) {
    const ratio = state.edgeLabelPos[key], saved = state.edgeSnapshotLabels[key], route = state.graphView.autoRoutes[key];
    // A known ratio supplies its own label anchor. Compact arcs and automatic
    // label coordinates are rebuilt from the current path and endpoints.
    return [state.edgeBendPos[key] || null, Number.isFinite(ratio) ? ratio : null,
      !Number.isFinite(ratio) && saved?.manual !== false && Number.isFinite(saved?.lx) ? saved : null,
      route && route.curvePolicy !== 'compact-arc' && route.curvePolicy !== 'screen-right' ? route : null];
  }

  // Rows can arrive in a different order. Reuse the current scene only if
  // the fresh server view still has exactly the same facts and annotations.
  function sameGraphData(incoming) {
    // restoreDelta already verified the tracked set and membership digest.
    // DuckDB may return that set in a different physical order on a reread.
    const { nodes, edges, tracked_ids: tracked, ...metadata } = incoming;
    const { nodes: previousNodes, edges: previousEdges, tracked_ids: priorIDs, ...previous } = state.lastGraph;
    const index = state.graphView.fullIndex;
    if (!Array.isArray(priorIDs) || priorIDs.length!==tracked.length || !priorIDs.every(id=>state.tracked.has(id))
      || !index || index.nodeById.size !== nodes.length || index.edgeByKey.size !== edges.length
      || previousNodes.length !== nodes.length || previousEdges.length !== edges.length
      || JSON.stringify(metadata) !== JSON.stringify(previous)) return false;
    // Referenced rows share their immutable, possibly nested facts. Compare
    // the editable top level too. An unshared or edited record still needs
    // the full equality check before keeping the current scene.
    const shared = typeof graphFrames !== 'undefined' && graphFrames.has(incoming) && graphFrames.has(state.lastGraph);
    const equal = (row, old) => {
      if (!old) return false;
      if (shared) {
        const keys=Object.keys(row);
        if (keys.length===Object.keys(old).length && keys.every(key => row[key]===old[key])) return true;
      }
      return JSON.stringify(row) === JSON.stringify(old);
    };
    return nodes.every(row => equal(row,index.nodeById.get(row.account)))
      && edges.every(row => equal(row,index.edgeByKey.get(edgeKey(row))));
  }

  function restoreMovedNodes(positions, camera, sequence) {
    const graph = state.graph;
    const moved = [], edges = new Set();
    const autoPaint = graph.get('autoPaint') !== false;
    graph.setAutoPaint(false);
    try {
      clearGraphHover();
      clearGraphLocateFeedback();
      restoreCamera(camera);
      for (const [id, point] of positions) {
        const node = graph.findById(id);
        node.updatePosition(point);
        moved.push(node);
        for (const edge of node.getEdges()) edges.add(edge);
      }
      refreshDraggedGraphGeometry(moved, { movingEdges:edges });
      savePositions(moved, edges);
      // setData clears the minimap's camera rectangle. Publish geometry
      // before the viewport so undo/redo cannot leave an empty indicator.
      if (typeof minimapExpanded !== 'undefined' && !minimapExpanded && state.graphView.nodeItems.size >= 8000) {
        state.graphView.minimapDirty = true;
      } else {
        state.minimap?.setData({nodes:graph.getNodes().map(graphMinimapNode)});
        state.graphView.minimapDirty = false;
      }
      applyGraphViewport();
      state.graphSelection?.refresh();
      publishedGraphSequence = sequence;
    } finally {
      graph.setAutoPaint(autoPaint);
      if (autoPaint) graph.paint();
    }
  }

  // Sparse membership edits leave almost all coordinates and IDs untouched.
  // Save changes in both directions, and retain the camera and manual display
  // settings. Never infer membership from the visible or filtered nodes.
  function membershipDelta(start,end) {
    if (!start.membershipDigest || !end.membershipDigest
      || start.membershipDigest===end.membershipDigest
      || start.resolutionRevision!==end.resolutionRevision) return null;
    const {positions:a,trackedIds:x,...before}=start;
    const {positions:b,trackedIds:y,...after}=end;
    const removed=[],added=[],points=[];
    // Both lists are sorted, unique legacy ID sets. Preserve the exact wire
    // type and fall back to complete captures for mixed representations.
    for (let i=0,j=0;i<x.length || j<y.length;) {
      if (i===x.length) added.push(y[j++]);
      else if (j===y.length) removed.push(x[i++]);
      else if (typeof x[i]!==typeof y[j]) return null;
      else if (x[i]===y[j]) { i++;j++; }
      else if (x[i]<y[j]) removed.push(x[i++]);
      else added.push(y[j++]);
      if (added.length+removed.length>32768) return null;
    }
    if (!removed.length && !added.length) return null;
    for (const id of Object.keys(a)) {
      const p=a[id],q=b[id];
      if (!q || p.x!==q.x || p.y!==q.y) points.push([id,p,q||null]);
      if (points.length>32768) return null;
    }
    for (const id of Object.keys(b)) {
      if (!Object.hasOwn(a,id)) points.push([id,null,b[id]]);
      if (points.length>32768) return null;
    }
    return {kind:'membership',context:caseContext(),before,after,removed,added,points};
  }

  function restoreMembership(change,direction) {
    const undo=direction<0, expected=undo?change.after:change.before, target=undo?change.before:change.after;
    if (state.lastGraph.membership_digest!==expected.membershipDigest
      || state.lastGraph.tracked_ids.length!==state.tracked.size
      || !state.lastGraph.tracked_ids.every(id=>state.tracked.has(id))) {
      throw new Error('画布追踪已变更，请刷新后重试');
    }
    const members=new Set(state.tracked);
    for (const id of undo?change.added:change.removed) if (!members.delete(id)) return false;
    for (const id of undo?change.removed:change.added) {
      if (members.has(id)) return false;
      members.add(id);
    }
    const positions=livePositions();
    for (const row of change.points) {
      const id=row[0],live=positions[id],prior=row[undo?2:1],next=row[undo?1:2];
      if (live?.x!==prior?.x || live?.y!==prior?.y) return false;
      if (next) positions[id]=next;
      else delete positions[id];
    }
    // Keep the authoritative compare-and-set. The current Set is already
    // checked against the published graph and need not be sorted for CAS.
    return restore({...target,trackedIds:[...members],positions},
      {...expected,trackedIds:[...state.tracked]});
  }

  async function restoreDelta(change, direction) {
    const context = caseContext(), view = state.graphView, revision = view.revision, graph = state.graph;
    const current = () => isCurrentCase(context) && isCurrentCase(change.context) && !state.graphLoading
      && graph === state.graph && view === state.graphView && revision === view.revision;
    if (!current()) return false;
    if (change.kind==='membership') return restoreMembership(change,direction);
    let read;
    do { read = await readGraphData(false, context); }
    while (read && current() && read.sequence !== graphRequestSequence);
    if (!current() || !read) return false;
    const tracked = read.graph.tracked_ids;
    if (!Array.isArray(tracked) || tracked.length !== state.tracked.size || !tracked.every(id => state.tracked.has(id))
        || (state.lastGraph.membership_digest && state.lastGraph.membership_digest !== read.graph.membership_digest)
        || state.lastGraph.analysis_revision !== read.graph.analysis_revision) {
      await refreshChangedScreen({ retry: true });
      return false;
    }
    if ((read.graph.resolution_revision ?? null) !== change.resolutionRevision) {
      await loadGraph(false, context);
      if (isCurrentCase(context)) { invalidateResolution(); applyGraphOverview(); }
      return false;
    }
    const memberKey = ids => JSON.stringify([...ids].sort(order));
    const sameMembership = change.digest
      ? change.digest === read.graph.membership_digest : memberKey(tracked) === memberKey(change.trackedIds);
    if (!sameMembership) {
      throw new Error('画布追踪已变更，请刷新后重试');
    }

    const after = direction > 0;
    const newPositions = [];
    for (const row of change.nodes) {
      const item = view.nodeItems.get(row[0]) || graph.findById?.(row[0]);
      const live = item?.getModel(), was = movePosition(row, !after, change.delta);
      if (!live || live.x !== was.x || live.y !== was.y) return false;
      newPositions.push([row[0], movePosition(row, after, change.delta)]);
    }
    for (const [key, before, afterState] of change.edges) {
      if (JSON.stringify(edgeMoveGeometry(key)) !== JSON.stringify(after ? before : afterState)) return false;
    }
    const original = capture(), previous = { graph: state.lastGraph, sequence: publishedGraphSequence };
    const camera = change.camera[after ? 1 : 0];
    if (!change.edges.length && newPositions.length && graph.findById
      && newPositions.every(([id]) => graph.findById(id)?.updatePosition)
      && sameGraphData(read.graph)) {
      try {
        restoreMovedNodes(newPositions, camera, read.sequence);
        // The visible graph is retained, so advance its independent wire
        // baseline too. Otherwise repeated travel would keep an evicted key.
        if (typeof graphFrames !== 'undefined' && graphFrames.has(read.graph)) {
          graphFrames.set(state.lastGraph,graphFrames.get(read.graph));
        }
      } catch (error) {
        try { applyHistorySnapshot(original, previous, new Set(state.graphSelection?.ids || [])); }
        catch (_) { uncertain(context); }
        throw error;
      }
      return isCurrentCase(context);
    }
    const target = { ...original, ...camera,
      positions: { ...original.positions, ...Object.fromEntries(newPositions) },
      edgeBendPos: { ...original.edgeBendPos }, edgeLabelPos: { ...original.edgeLabelPos },
      edgeSnapshotLabels: { ...original.edgeSnapshotLabels }, autoRoutes: { ...original.autoRoutes } };
    const fields = ['edgeBendPos', 'edgeLabelPos', 'edgeSnapshotLabels', 'autoRoutes'];
    for (const [key, before, afterState] of change.edges) {
      const values = after ? afterState : before;
      fields.forEach((field, i) => {
        if (values[i] === null) delete target[field][key];
        else target[field][key] = values[i];
      });
    }
    const selectedIds = new Set(state.graphSelection?.ids || []);
    try {
      applyHistorySnapshot(target, read, selectedIds);
      // Derived label coordinates are deliberately absent from the delta.
      for (const [key] of change.edges) {
        const edge = state.graphView.edgeItems.get(key);
        if (edge) cacheEdgeLabel(edge);
      }
    } catch (error) {
      if (isCurrentCase(context)) {
        try { applyHistorySnapshot(original, previous, selectedIds); }
        catch (_) { uncertain(context); }
      }
      throw error;
    }
    await refreshRows(context);
    return isCurrentCase(context);
  }

  // The default arc and automatic label come from the endpoints. Keeping
  // two copies in every display edit can exhaust the entire undo budget.
  function captureHistory() {
    const snapshot=capture({includeDerived:false});
    if (snapshot.trackedIds.length>=8000 && state.lastGraph.membership_digest) {
      snapshot.membershipDigest=state.lastGraph.membership_digest;
    }
    return snapshot;
  }
  const history = window.FundsCanvasHistory.create({ capture:captureHistory, restore, restoreDelta,
    snapshotDelta:membershipDelta, onChange:update, packSnapshots:true });

  // A graph publication replaces its tracked Set. Pointer gestures only
  // change availability, so keep the immutable sorted projection per Set.
  const memberLists = new WeakMap();
  function confirmedList(tracked) {
    let result = memberLists.get(tracked);
    if (!result) {
      result = Object.freeze([...new Set(Array.from(tracked, String))].sort(order));
      memberLists.set(tracked, result);
    }
    return result;
  }
  // An intent is taken while the canvas is busy: a command, a layout, a pointer
  // gesture or a view being read ends by itself, and the queue waits for it. A
  // screen without its graph (graphLoading) or without authority to edit refuses it.
  const membershipAccepted = () => !!state.caseId && !!state.graph && !state.graphLoading && !editsBlocked() && !state.screenRefreshRequired
    && (window.FundsInvestigation?.projectionReady?.() !== false || window.FundsInvestigation?.projectionPending?.() === true);
  const membershipReady = () => membershipAccepted() && !gesture && !layoutJob
    && window.FundsInvestigation?.projectionReady?.() !== false;
  async function waitMembershipReady(current) {
    const deadline = Date.now() + 30000;
    while (current() && !membershipReady()) {
      if (Date.now() >= deadline) throw new Error('画布尚未就绪，请稍后重试。');
      await new Promise(resolve => setTimeout(resolve, 50));
    }
  }
  // Written rows are drawn once the view in force (a time window, a scope) has been read with them.
  async function waitMembershipDrawn(current) {
    const view = window.FundsInvestigation, deadline = Date.now() + 30000;
    while (current() && view?.projectionReady?.() === false && view.projectionPending?.() === true && Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 50));
    }
  }
  function membershipSnapshot() {
    const current = isCurrentCase(membershipContext);
    const confirmed = current ? confirmedList(state.tracked) : Object.freeze([]);
    const desired = current && membershipDesired.size ? new Set(confirmed) : null;
    const pending = new Set();
    if (current) {
      for (const id of membershipActive.keys()) pending.add(id);
      for (const [id, intent] of membershipDesired) {
        intent.included ? desired.add(id) : desired.delete(id);
        pending.add(id);
      }
    }
    const failures = {};
    if (current) for (const [id, failure] of membershipFailures) {
      // Another command has done since what failed here: the failure is over, also after an undo.
      if (state.tracked.has(Number(id)) === failure.included) membershipFailures.delete(id);
      else failures[id] = failure.message;
    }
    return Object.freeze({ token: membershipToken, bindingToken: membershipToken,
      context: Object.freeze({ ...membershipContext }),
      confirmedIds: confirmed, desiredIds: desired ? Object.freeze([...desired].sort(order)) : confirmed,
      pendingIds: Object.freeze([...pending].sort(order)), failures: Object.freeze(failures),
      busy: current && (membershipDraining || history.status().busy),
      available: current && membershipAccepted() });
  }

  function publishMembership() {
    for (const listener of membershipListeners) {
      try { listener(membershipSnapshot()); } catch (_) { /* The view does not own commands. */ }
    }
  }

  function finishMembershipWaiter(waiter, status, error) {
    if (waiter.done) return;
    waiter.done = true;
    waiter.resolve({ ok: status === 'confirmed', status, ids: [...waiter.ids], ...(error ? { error } : {}) });
  }

  function settleMembershipWaiters() {
    for (const waiter of membershipWaiters) {
      if (waiter.done) continue;
      if (waiter.token !== membershipToken || !isCurrentCase(waiter.context)) {
        finishMembershipWaiter(waiter, 'stale', '案件或画布已切换，未发送的上图操作已取消。');
        continue;
      }
      const failure = waiter.ids.map(id => membershipFailures.get(id))
        .find(value => value && value.sequence >= waiter.sequence);
      if (failure) { finishMembershipWaiter(waiter, 'failed', failure.message); continue; }
      if (waiter.ids.some(id => membershipDesired.has(id) || membershipActive.has(id))) continue;
      if (waiter.ids.every(id => state.tracked.has(Number(id)) === waiter.included)) {
        finishMembershipWaiter(waiter, 'confirmed');
      } else if (waiter.sequence <= membershipSettled) {
        // The write stands without them: no account at either end, or taken back by a reversal.
        finishMembershipWaiter(waiter, 'omitted', '所选流水没有上图。');
      }
    }
    membershipWaiters = membershipWaiters.filter(waiter => !waiter.done);
  }

  function invalidateMembership() {
    for (const waiter of membershipWaiters) {
      finishMembershipWaiter(waiter, 'stale', '案件或画布已切换，未发送的上图操作已取消。');
    }
    // Row clicks that never went out belong to the canvas that was left, or read again.
    const unsent = [...membershipDesired].filter(([id, intent]) => intent.announce && membershipActive.get(id) !== intent).length;
    if (unsent) toast(`${unsent} 条流水的上图操作未执行`, 'warn');
    membershipToken += 1;
    membershipContext = caseContext(); membershipDesired = new Map(); membershipActive = new Map();
    membershipFailures = new Map(); membershipWaiters = []; membershipDraining = false;
  }

  // `holds` leaves out what was taken back before the message.
  function announceMembership(added, removed, result, holds = () => true) {
    // Left out: records with no account at either end are counted, not drawn (L6); those
    // taken back by a reversal of another file count nowhere. The write may hold other rows too.
    const tracked = new Set(result.tracked_ids.map(String)), written = added.filter(id => tracked.has(String(id)));
    const undrawable = Math.min(added.length - written.length, Number(result.undrawable?.count || 0));
    const drawn = written.filter(id => holds(id, true)).length, gone = removed.filter(id => holds(id, false)).length;
    const text = [drawn || written.length < added.length ? `已上图 ${drawn} 条记录` : '', gone ? `已移除 ${gone} 条记录` : '',
      undrawable ? `${undrawable} 条两端都没有可显示的账号，未上图（原始流水仍在明细中）` : ''].filter(Boolean).join('；');
    if (text) toast(text, undrawable ? 'warn' : 'ok');
  }

  async function drainMembership() {
    if (membershipDraining || !membershipDesired.size) return;
    const token = membershipToken, context = membershipContext;
    membershipDraining = true; publishMembership();
    try {
      while (token === membershipToken && isCurrentCase(context) && membershipDesired.size) {
        let batch = [], announce = null;
        const current = () => token === membershipToken && isCurrentCase(context);
        try {
          await waitMembershipReady(current);
          if (!current()) break;
          const waiting = [...membershipDesired.values()];
          const label = !waiting.every(intent => intent.announce) ? '更新流水上图状态'
            : waiting.every(intent => intent.included) ? '流水上图' : waiting.some(intent => intent.included) ? '更新流水上图状态' : '移除流水';
          // History owns serialization against layout, undo and the existing commands.
          // The batch is captured when its turn starts, so unsent intermediate intents
          // collapse to the latest value without bypassing that command boundary.
          await history.run(label, async () => {
            // A command that ran first may have left the canvas busy: wait for it again, outside the lock.
            if (!current() || !membershipReady()) return;
            for (const [id, intent] of membershipDesired) {
              if (state.tracked.has(Number(id)) === intent.included) membershipDesired.delete(id);
              else batch.push([id, intent]);
            }
            if (!batch.length) return;
            membershipActive = new Map(batch); publishMembership();
            const announced = batch.filter(([, intent]) => intent.announce);
            const added = new Set(announced.filter(([, intent]) => intent.included).map(([id]) => id));
            const before = capture();
            const result = await mutateTracked(context, expected => {
              const desired = new Set(expected);
              for (const [id, intent] of batch) intent.included ? desired.add(Number(id)) : desired.delete(Number(id));
              return replaceTracked(context, expected, [...desired].sort(order));
            }, result => {
              state.forceFit = false;
              // A row's own button adds as the other commands do: the first ones are laid out and shown.
              if (added.size) { state.justAdded = new Set(result.tracked_ids.filter(id => added.has(String(id)))); return; }
              state.positions = copyPositions(before.positions);
              // Keep the complete camera, including offscreen additions.
              state.justAdded = null;
            }, before);
            if (!result || token !== membershipToken || !isCurrentCase(context)) return;
            membershipSettled = Math.max(membershipSettled, ...batch.map(([, intent]) => intent.sequence));
            if (!added.size) try {
              if (before.resolutionRevision === (state.lastGraph.resolution_revision ?? null)) restoreCamera(before);
              revealMembership(new Set(batch.filter(([, intent]) => intent.included).map(([id]) => Number(id))));
              state.graph?.paint(); scheduleGraphViewport();
              if (!state.graphView.clipIndex) scheduleGraphLabels();
            } catch (error) { uncertain(context); throw error; }
            for (const [id, intent] of batch) {
              if (membershipDesired.get(id) === intent) membershipDesired.delete(id);
              membershipFailures.delete(id);
            }
            const removed = announced.filter(([, intent]) => !intent.included).map(([id]) => id);
            if (removed.length) closeDrawer();
            if (announced.length) announce = () => announceMembership([...added], removed, result,
              (id, included) => state.tracked.has(Number(id)) === included);
          });
          // Outside the lock: the rows stay waiting, other commands go on.
          // The write stands even if that view fails. A canvas that was left shows its rows when it is
          // opened again; nothing is claimed about it here, where they can no longer be checked.
          await waitMembershipDrawn(current);
          if (current()) announce?.();
        } catch (error) {
          if (token !== membershipToken || !isCurrentCase(context)) {
            // Refused because this canvas changed elsewhere: it was read again, which ended the queue.
            if (isCurrentCase(context) && batch.some(([, intent]) => intent.announce)) toast(error.message || '画布操作失败', 'err');
            break;
          }
          // An explicit failure rolls back only this flight. Later intent remains
          // queued; successfully confirmed changes from earlier flights stay intact.
          const failed = batch.length ? batch : [...membershipDesired];
          for (const [id, intent] of failed) {
            if (membershipDesired.get(id) !== intent) continue;
            membershipDesired.delete(id);
            membershipFailures.set(id, { sequence: intent.sequence, included: intent.included, message: error.message || '上图操作失败，请重试。' });
          }
          if (failed.some(([, intent]) => intent.announce)) toast(error.message || '画布操作失败', 'err');
        }
        if (token !== membershipToken || !isCurrentCase(context)) break;
        membershipActive = new Map(); settleMembershipWaiters(); publishMembership();
      }
    } finally {
      if (token === membershipToken) {
        membershipActive = new Map(); membershipDraining = false;
        settleMembershipWaiters(); publishMembership();
      }
    }
  }

  // `announce`: said to the user as the other commands are, for a click outside the overview, which has its own status line.
  function setMembership(ids, included, { announce = false } = {}) {
    if (!Array.isArray(ids) || typeof included !== 'boolean') {
      return Promise.resolve({ ok: false, status: 'failed', ids: [], error: '上图操作需要流水ID数组和明确的勾选状态。' });
    }
    const normalized = [...new Set(Array.from(ids, id => {
      if ((typeof id !== 'number' && typeof id !== 'string') || !/^\d+$/.test(String(id))) return null;
      const value = Number(id);
      return Number.isSafeInteger(value) && value > 0 ? String(value) : null;
    }))];
    if (normalized.includes(null)) {
      return Promise.resolve({ ok: false, status: 'failed', ids: [], error: '流水ID无效，未发送上图操作。' });
    }
    const snapshot = membershipSnapshot();
    if (!snapshot.available) {
      if (announce) toast('当前画布尚未就绪，请稍后重试。', 'warn');
      return Promise.resolve({ ok: false, status: 'unavailable', ids: normalized, error: '当前画布尚未就绪，请稍后重试。' });
    }
    if (!normalized.length) return Promise.resolve({ ok: true, status: 'confirmed', ids: [] });
    const sequence = ++membershipSequence, changed = new Set(normalized);
    for (const waiter of membershipWaiters) {
      if (waiter.included !== included && waiter.ids.some(id => changed.has(id))) finishMembershipWaiter(waiter, 'superseded');
    }
    for (const id of normalized) {
      membershipDesired.set(id, { included, sequence, announce }); membershipFailures.delete(id);
    }
    const result = new Promise(resolve => {
      membershipWaiters.push({ token: membershipToken, context: membershipContext, sequence,
        ids: normalized, included, resolve, done: false });
    });
    settleMembershipWaiters(); publishMembership(); void drainMembership();
    return result;
  }

  const currentWrite = () => [...trackedWrites].find(record => record.current());
  function pendingMembershipRead() {
    return supersededMembers.has(state.tracked) && latestGraphRead?.sequence > publishedGraphSequence
      ? latestGraphRead : null;
  }

  const membership = Object.freeze({ set: setMembership, snapshot: membershipSnapshot, syncAvailability: update,
    // A page can retire the display before the write is acknowledged.
    // Only requests sent after that receipt can attest to a return to the old set.
    get readbackSequence() {
      const read = pendingMembershipRead();
      return read && !currentWrite() ? read.sequence : null;
    },
    observeMembershipChange(digest, { ticketRejected = false } = {}) {
      const write = currentWrite();
      if (!ticketRejected && !/^[0-9a-f]{64}$/.test(digest)) return write?.promise;
      // A page or card can observe a commit before the PUT receipt. Once
      // the receipt arrives, its pending graph may itself be overtaken.
      if (write) {
        write.disproved = state.tracked;
        supersededMembers.add(state.tracked);
        revokeCanvasOutputs();
      } else if (!ticketRejected) {
        // A later arrival can be an older snapshot. Keep all distinct
        // evidence for this read until the graph is checked.
        const read = pendingMembershipRead();
        if (read) (read.observedMemberships ??= new Set()).add(digest);
      }
      return write?.promise;
    },
    get awaitingGraph() { return supersededMembers.has(state.tracked); },
    withdraw() { invalidateMembership(); invalidateResolution(); },
    subscribe(listener) {
      if (typeof listener !== 'function') throw new TypeError('Membership subscription requires a function.');
      membershipListeners.add(listener);
      try { listener(membershipSnapshot()); } catch (_) { /* Isolate view observers. */ }
      return () => { membershipListeners.delete(listener); };
    } });
  function invalidateResolution() {
    gesture = null;
    history.invalidate();
    syncControls();
  }
  // Schedule only after the editor has compared the committed membership
  // with a fresh graph and finished recording the original user command.
  const inflightTraceReviews = new Set();
  async function reviewTraceRoutes(context, tickets) {
    if (!isCurrentCase(context)) return;
    const body = { case_id: context.caseId, canvas_id: context.canvasId || 0, trace_reviews: tickets };
    const revoke = () => {
      if (inflightTraceReviews.delete(revoke)) {
        void api('/api/track/review', { method: 'DELETE', ...jsonOpts(body) }).catch(() => {});
      }
    };
    inflightTraceReviews.add(revoke);
    // Stop observing at the queue's run budget. Losing a status response
    // cannot cancel the original request. Keep its revoker for navigation
    // until the server confirms settlement or the binding changes.
    const watchUntil = Date.now() + 4 * 60 * 60 * 1000;
    const live = () => inflightTraceReviews.has(revoke) && isCurrentCase(context);
    const observe = () => ({ stopOnDenial: true, signal: window.AbortSignal?.timeout?.(30000) });
    try {
      const { checks } = await api('/api/track/review', { method: 'POST', ...jsonOpts(body), ...observe() });
      if (!live()) return;
      // The steps were sent after their graph was drawn: let the canvas read the queue once more,
      // also when none was sent here, since the background may list questions of its own.
      window.watchGraphAsking?.(context);
      if (!checks.length) { inflightTraceReviews.delete(revoke); return; }
      const positions = new Set(checks.map(item => item.position));
      // Only the host owns the investigation deadline. A slow, still
      // pending review does not invalidate its original canvas ticket.
      let failures = 0;
      for (let attempt = 0; live() && Date.now() < watchUntil; attempt++) {
        await new Promise(resolve => setTimeout(resolve, attempt < 6 ? 1500 : 10000));
        if (!live()) return;
        let status;
        try {
          status = await api(`/api/v1/cases/${encodeURIComponent(context.caseId)}/decisions/status`, observe());
          failures = 0;
        } catch (error) {
          if (!live()) return;
          if ([401, 403].includes(error?.status) || ++failures >= 3) throw error;
          continue;
        }
        if (!live()) return;
        if (status.pending.some(item => item.domain === 'trace' && positions.has(item.position))) continue;
        if (history.status().busy || state.graphLoading || state.graphView.exportDepth) continue;
        // A queue ending alone proves no destination. Only consume the graph
        // as published by the server, without replaying a tracking command.
        inflightTraceReviews.delete(revoke);
        await loadGraph(true, context, { tableQuery: 'caller' });
        if (isCurrentCase(context)) await refreshRows(context);
        return;
      }
    } catch (error) {
      if ([401, 403].includes(error?.status)) revoke();
    }
    if (!isCurrentCase(context)) revoke();
    else toast('暂时无法更新资金去向核对进度，请稍后查看。', 'warn', context);
  }
  function traceAnchors(values, { direction = 'target', x = $('#bulkX').value, binding } = {}) {
    const ids = [...new Set(Array.from(values || [], String))];
    const current = () => !binding || (isCurrentCase(binding.context) && state.graph === binding.graph
      && state.graphView === binding.view && state.graphView.revision === binding.revision);
    if (!current() || state.graphView.exportDepth || state.graphSelection?.status?.().dragging) return Promise.resolve(false);
    if (!ids.length || ids.some(id => !/^[1-9]\d*$/.test(id)) || !['source', 'target'].includes(direction)) return Promise.resolve(false);
    const count = Math.max(1, Math.min(50, Math.floor(Number(x) || 5)));
    const dirLabel = direction === 'source' ? '来源' : '去向';
    let confirmed = false, revealedIds = [], review;
    return command(`追踪${dirLabel}`, async context => {
      if (!current()) return;
      const drawn = new Set(state.graph?.getNodes().map(item => item.getModel().id));
      const result = await mutateTracked(context, before => trackedWrite(context, () => api('/api/track/bulk', {
        method: 'POST', ...jsonOpts({ case_id: context.caseId, canvas_id: context.canvasId || 0,
          flow_ids: ids, direction, x: count, expected_ids: before }) })), result => {
        const revealed = new Set([...ids, ...(result.detail || []).flatMap(item => item.picked_ids || [])].map(String));
        // Keep the receipt's wire ID representation; never round a string ID.
        state.justAdded = new Set(result.tracked_ids.filter(id => revealed.has(String(id)))); state.forceFit = false;
        revealedIds = [...state.justAdded];
      });
      if (result && isCurrentCase(context)) {
        confirmed = true;
        // What was traced is what the user wants to see next, before the outcome is reported.
        try { await window.revealGraphAdditions?.(drawn); } catch (_) { /* The trace is written; only the view stays. */ }
        if (!isCurrentCase(context)) return;
        if (result.trace_reviews?.length) review = () => reviewTraceRoutes(context, result.trace_reviews);
        window.requestMirrorJudgment?.('track', revealedIds);
        const notMain = (result.skipped_not_main || []).length;
        // An undecided step (F31) is reported once, as such, whatever its ordering notes.
        const pendingRows = (result.detail || []).filter(item => item.reason === 'pending'), pending = pendingRows.length;
        // Where each dot is: the anchor's edge, or its own node's subtotal
        // line when the anchor has no counterparty (Mid 4).
        const onLines = pendingRows.filter(item => item.dot?.on === 'subtotal'), onEdges = pending - onLines.length;
        const lineNames = [...new Set(onLines.map(item => `「${item.dot.label}」`))].join('、');
        const dotPlace = onLines.length && onEdges ? `锚点连线（${onEdges} 项）和本方账户节点的${lineNames}小计行（${onLines.length} 项）`
          : onLines.length ? `本方账户节点的${lineNames}小计行` : '锚点连线';
        // The listed records' ordering notes concern only anchors the rule left without an answer;
        // a proven or judged step read its own window (L4 of the re-review).
        const uncertain = (result.detail || []).filter(item => item.ordering?.reasons?.length && item.reason !== 'pending'
          && !['proven', 'judged'].includes(item.decision?.status)).length;
        const zero = (result.detail || []).filter(item => item.picked === 0 && item.is_main && !item.ordering?.reasons?.length && item.reason !== 'pending').length;
        let message = `${dirLabel}追踪完成：已处理 ${result.anchors ?? ids.length} 条原始锚点记录`;
        if (result.undrawable?.count) message += `；${result.undrawable.count} 条两端都没有可显示的账号，未追踪`;
        if (notMain) message += `；${notMain} 项锚点的${direction === 'source' ? '付款' : '收款'}方不是主账号，保留锚点但未延伸`;
        if (zero) message += `；${zero} 项锚点在本方账单中无${dirLabel}候选`;
        if (pending) message += `；${pending} 项锚点的${dirLabel}未能唯一认定，未上图，已在${dotPlace}标出小黄点`;
        if (uncertain) message += `；${uncertain} 项锚点存在先后依据不足的记录，未按导入顺序选取`;
        message += window.FundsFacts?.tracking?.(result.detail) || '';
        toast(message, result.undrawable?.count || notMain || pending || uncertain ? 'warn' : 'ok');
      }
    }).then(ok => {
      if (ok === true && confirmed) void review?.();
      return ok === true && confirmed;
    });
  }
  let clearScope;
  function revokeClear() {
    if (clearScope) window.FundsFeedbackDialogs?.revoke();
    clearScope = null;
  }
  window.FundsCanvasEditor = Object.freeze({ history, membership, revokeClear, command, traceAnchors, syncControls, invalidateResolution, captureDisplay: () => { const {trackedIds, ...display} = capture(); return display; }, beginDisplayGesture, finishDisplayGesture });

  const readGraph = loadGraph;
  loadGraph = async function (retry = true, context = caseContext()) {
    // A -> B -> A must read after any already-sent old A write settles. Its old
    // callback still cannot publish into the newly created binding generation.
    const previous = [...trackedWrites].filter(record => record.context.caseId === context.caseId
      && record.context.canvasId === context.canvasId
      && (record.context.generation !== context.generation || record.context.canvasGeneration !== context.canvasGeneration
        || !record.current()));
    if (previous.length) await Promise.allSettled(previous.map(record => record.promise));
    if (!isCurrentCase(context)) return;
    const result = await readGraph.call(this, retry, context);
    if (isCurrentCase(context)) publishMembership();
    return result;
  };

  function reset() {
    for (const revoke of inflightTraceReviews) revoke();
    gesture = null; invalidateMembership(); history.reset(caseContext()); syncControls();
  }
  for (const [name, original] of [['selectCase', selectCase], ['activateCanvas', activateCanvas]]) {
    const wrapped = function (...args) { const result = original.apply(this, args); reset(); return result; };
    if (name === 'selectCase') selectCase = wrapped; else activateCanvas = wrapped;
  }

  function command(label, action) {
    const context = caseContext();
    if (history.status().busy || gesture || state.graphLoading || !state.caseId || layoutJob || editsBlocked()) {
      syncControls(); return Promise.resolve(false);
    }
    // A command that takes longer than a moment says that it is running. A quick one shows nothing.
    const status = $('#canvasCommandStatus');
    const notice = status && setTimeout(() => {
      if (isCurrentCase(context)) { status.textContent = `正在处理：${label}…`; status.hidden = false; }
    }, 800);
    return history.run(label, async () => {
      if (!isCurrentCase(context) || state.screenFailed || state.firstScreen) return;
      await action(context);
      if (isCurrentCase(context)) await waitLayout(context);
    }).catch(error => { if (isCurrentCase(context)) toast(error.message || '画布操作失败', 'err'); return false; })
      .finally(() => { if (status) { clearTimeout(notice); status.hidden = true; status.textContent = ''; } });
  }

  function track(ids, remove, review) {
    if (!ids?.length) { if (!remove) toast('未选择流水', 'err'); return Promise.resolve(false); }
    ids = [...ids];
    return command(remove ? '移除流水' : '流水上图', async context => {
      const result = await mutateTracked(context, before => {
        const desired = new Map(before.map(id => [String(id), id]));
        for (const id of ids) {
          const key = String(id);
          if (remove) desired.delete(key);
          else if (!desired.has(key)) desired.set(key, id);
        }
        return replaceTracked(context, before, [...desired.values()].sort(order), review);
      }, result => { if (!remove) {
        const added = new Set(ids.map(String));
        state.justAdded = new Set(result.tracked_ids.filter(id => added.has(String(id)))); state.forceFit = false;
      } });
      if (result && isCurrentCase(context)) {
        if (remove) closeDrawer();
        announceMembership(remove ? [] : ids, remove ? ids : [], result);
      }
    });
  }
  trackFlows = (ids, review) => track(ids, false, review);
  untrackFlows = ids => track(ids, true);
  const neighborhood = exploreNeighborhood, overview = showGraphOverview;
  exploreNeighborhood = async (...args) => {
    let applied = false;
    const accepted = await command('查看账号邻域', async () => { applied = await neighborhood(...args) === true; });
    return accepted === true && applied;
  };
  showGraphOverview = (...args) => command('显示完整图谱', () => overview(...args));

  function homePageActive() {
    const page = $('#graphPage');
    return !page?.inert && !page?.classList.contains('page-inactive');
  }

  async function travel(redo) {
    if (!homePageActive() || history.status().busy || gesture || state.graphLoading || layoutJob || editsBlocked()) return false;
    const context = caseContext();
    try { return await (redo ? history.redo() : history.undo()); }
    catch (error) { if (isCurrentCase(context)) toast('无法恢复画布：' + error.message, 'err'); return false; }
  }

  function wrap(selector, property, label) {
    $$(selector).forEach(node => {
      const original = node[property]; if (typeof original !== 'function') return;
      node[property] = function (event) {
        const value = node.value, checked = node.checked;
        return command(label, async () => {
          node.value = value; node.checked = checked;
          await original.call(node, event);
        });
      };
    });
  }

  const geometry = snapshot => JSON.stringify([snapshot.positions, snapshot.edgeLabelPos, snapshot.edgeBendPos, snapshot.edgeSnapshotLabels,snapshot.autoRoutes,snapshot.presentation]);
  // Display gestures share the normal command lock and snapshot boundary.
  // The token prevents a late pointer from finishing another binding's gesture.
  function beginDisplayGesture() {
    if (gesture || history.status().busy || state.graphLoading || !state.caseId || layoutJob || editsBlocked()) return null;
    const token = {};
    gesture = { context: caseContext(), before: captureHistory(), token };
    update();
    return token;
  }
  function finishDisplayGesture(token, label, commit = true) {
    if (!token || gesture?.token !== token) return false;
    if (!commit) { gesture = null; update(); return false; }
    endGesture(label);
    return true;
  }
  function startGesture(event) {
    // Node gestures are captured only after crossing the drag threshold. A
    // selection click must not traverse the entire graph or create undo work.
    if (event.button !== undefined && event.button !== 0) return;
    // Native blank-canvas input belongs to the camera while computation runs.
    // Custom node/edge gestures still hit the geometry/history lock below.
    if(event.type==='mousedown'&&layoutJob?.phase==='computing'&&!state.graphLoading)return;
    if (history.status().busy || state.graphLoading || layoutJob) {
      event.preventDefault(); event.stopImmediatePropagation(); return;
    }
    if (state.graphSelection && event.type === 'mousedown') return;
    gesture = { context: caseContext(), before: captureHistory() };
  }
  function endGesture(label = '调整节点或连线') {
    const current = gesture; gesture = null;
    if (current?.before && isCurrentCase(current.context) && !history.status().busy) {
      const after = captureHistory();
      if (geometry(current.before) !== geometry(after)) history.record(label, current.before, after);
    }
    update();
  }

  function startGeometryMove(event) {
    const { ids, key } = event.detail || {};
    if (!ids && !key) { startGesture(event); return; }
    if (history.status().busy || state.graphLoading || layoutJob) {
      event.preventDefault(); event.stopImmediatePropagation(); return;
    }
    state.graphCamera?.resize?.();
    const graph = state.graph, view = state.graphView, keys = new Set(key ? [key] : []), nodes = [];
    for (const id of ids || []) {
      const item = view.nodeItems.get(id) || graph.findById?.(id), model = point(item?.getModel());
      if (!model) continue;
      nodes.push({ item, id, x: model.x, y: model.y });
      for (const key of view.index?.incidentEdges.get(id) || []) keys.add(key);
    }
    const edges = new Map();
    for (const key of keys) {
      const before = edgeMoveGeometry(key);
      if (before.some(value => value !== null)) edges.set(key, copy(before));
    }
    gesture = { context: caseContext(), graph, view, revision: view.revision, nodes, keys, edges,
      digest: state.lastGraph.membership_digest,
      trackedIds: state.lastGraph.membership_digest ? undefined : [...state.tracked].sort(order),
      resolutionRevision: state.lastGraph.resolution_revision ?? null, camera: captureCamera() };
    update();
  }

  function endGeometryMove(event) {
    const move = gesture;
    const label = event.type === 'funds:edge-drag-end'
      ? (event.detail?.removed ? '调整连线折点' : '调整连线或标注') : '移动选中节点';
    if (!move?.nodes) { endGesture(label); return; }
    gesture = null;
    if (isCurrentCase(move.context) && state.graph === move.graph && state.graphView === move.view
      && move.revision === move.view.revision && !history.status().busy && event.detail?.committed) {
      const { dx = 0, dy = 0 } = event.detail, nodes = [], edges = [];
      for (const { item, id, x, y } of move.nodes) {
        const after = point(item.getModel());
        if (!after || (after.x === x && after.y === y)) continue;
        const row = [id, x, y];
        if (x + dx !== after.x || y + dy !== after.y) row.push(after.x, after.y);
        nodes.push(row);
      }
      const emptyEdge = [null, null, null, null];
      for (const key of move.keys) {
        const before = move.edges.get(key) || emptyEdge, after = edgeMoveGeometry(key);
        if (before === emptyEdge && after.every(value => value === null)) continue;
        if (JSON.stringify(before) !== JSON.stringify(after)) edges.push([key, before, after]);
      }
      if ((nodes.length || edges.length) && history.recordDelta(label, {
        context: move.context, resolutionRevision: move.resolutionRevision, digest:move.digest, trackedIds:move.trackedIds,
        delta: [dx, dy], nodes, edges, camera: [move.camera, captureCamera()],
      })) return; // recordDelta already notified update() after appending.
    }
    update();
  }

  window.addEventListener('DOMContentLoaded', () => {
    bound = true;
    $('#btnUndo').onclick = () => travel(false); $('#btnRedo').onclick = () => travel(true);
    wrap('#layoutSel', 'onchange', '更改布局'); wrap('#btnRelayout', 'onclick', '重新布局');
    wrap('#btnArrangeLabels','onclick','按文字整理布局');
    // Selected-edge line type owns its command; wrapping it again nests history.
    wrap('#edgeLabelGroup .edge-ck, #toolbarDisplayExtra .edge-ck', 'onchange', '更改连线标注');
    wrap('#showIdCk', 'onchange', '切换证件号显示'); wrap('#showPhotoCk', 'onchange', '切换照片显示');
    wrap('#graphLabelMode', 'onchange', '更改方向箭头');
    $('#btnBulkTrack').onclick = () => {
      const ids = window.FundsTableDrafts?.selectedIds?.()
        ?? $$('#flowTbody .flow-ck').filter(node => node.checked).flatMap(flowObservationIds).map(String);
      if (!ids.length) { $('#flowCkCount').textContent = '请先勾选要追踪的流水'; $('#flowCkAll').focus(); return Promise.resolve(false); }
      const field = $('#bulkX');
      if (!/^0*(?:[1-9]|[1-4]\d|50)$/.test(field.value)) {
        field.focus();
        field.setCustomValidity?.('请输入 1 到 50 之间的整数');
        field.reportValidity?.(); field.setCustomValidity?.('');
        return Promise.resolve(false);
      }
      return traceAnchors(ids, { direction: $('#bulkDir').value, x: Number(field.value) });
    };
    $('#btnClearGraph').onclick = async () => {
      const where = state.canvasName ? `画布「${state.canvasName}」` : '默认画布';
      const scope = clearScope = caseContext(), token = membershipToken;
      const expected = [...state.tracked].sort(order);
      const { analysis_revision, membership_digest } = state.lastGraph;
      const current = () => token === membershipToken && isCurrentCase(scope) && !editsBlocked()
        && !state.graphLoading && !state.screenRefreshRequired
        && state.lastGraph.analysis_revision === analysis_revision && state.lastGraph.membership_digest === membership_digest
        && state.tracked.size === expected.length && expected.every(id => state.tracked.has(id));
      const accepted = await confirmFeedback({ title: '清空当前画布', message: `清空${where}的全部追踪（已上图流水）？其他画布不受影响，原始流水保留。`, accept: '清空当前画布', danger: true, scope });
      if (clearScope !== scope) return false;
      clearScope = null;
      if (!accepted || !current()) return false;
      return command('清空画布', async context => {
        const result = await mutateTracked(context, () => replaceTracked(context, expected, [], null, current), () => {
          state.positions = {}; state.edgeLabelPos = {}; state.edgeBendPos = {}; state.edgeSnapshotLabels = {}; state.edgeTypes = {};state.graphView.autoRoutes={};
        });
        if (result && isCurrentCase(context)) toast(`${where}已清空`);
      });
    };
    const container = $('#graphContainer');
    container.addEventListener('mousedown', startGesture, true);
    container.addEventListener('dblclick', event => {
      if (state.graphSelection || history.status().busy || state.graphLoading || layoutJob) return;
      const context = caseContext(), before = capture();
      Promise.resolve().then(() => {
        if (!isCurrentCase(context) || history.status().busy) return;
        const after = capture();
        if (geometry(before) !== geometry(after)) history.record('调整连线折点', before, after);
      });
    }, true);
    window.addEventListener('mouseup', () => {
      // Window listeners registered at pointer-down run after this listener.
      // Let the selection controller commit its preview before ending history.
      if (gesture?.nodes || state.graphSelection?.status?.()?.dragging || gesture?.token) return;
      Promise.resolve().then(() => endGesture());
    });
    window.addEventListener('funds:selection-drag-start', startGeometryMove);
    window.addEventListener('funds:edge-drag-start', startGeometryMove);
    window.addEventListener('funds:selection-drag-end', endGeometryMove);
    window.addEventListener('funds:edge-drag-end', endGeometryMove);
    window.addEventListener('keydown', event => {
      if (!homePageActive() || event.altKey || event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.repeat || window.FundsToolbarMenu?.isOpen()) return;
      const target = event.target;
      if (target?.closest?.('input,select,textarea,[contenteditable]:not([contenteditable="false"]),[role="textbox"],[role="searchbox"],.flow-column-resize,#btnFlowColumnsReset')) return;
      if ($$('.modal,dialog,[role="dialog"]').some(node => node.open || (!node.hidden && node.style.display !== 'none' && node.getClientRects().length))) return;
      const key = event.key.toLowerCase();
      if (gesture || state.graphSelection?.hasPointer?.() || state.graphSelection?.panMode?.()) {
        if (container.contains(target) && ['delete','backspace'].includes(key)) event.preventDefault();
        return;
      }
      if ((key === 'delete' || key === 'backspace') && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
        if (!container.contains(target)) return;
        event.preventDefault();
        const nodes = state.graphSelection?.ids || new Set(), selectedEdge = state.graphView.selectedEdge, ids = new Set();
        // A node removal includes its tracked relationships outside the current
        // filter, matching the existing account drawer's removal command.
        for (const edge of state.lastGraph.edges) {
          if (nodes.has(edge.source) || nodes.has(edge.target) || edgeKey(edge) === selectedEdge) {
            for (const id of edge.ids || []) ids.add(id);
          }
        }
        if (ids.size) void untrackFlows([...ids]);
        return;
      }
      if (!(event.ctrlKey || event.metaKey)) return;
      // 焦点在图谱容器上只是常见情形，不是必要条件：文档承诺"对话框关闭且焦点不在
      // 输入控件内"即可撤销。原先额外要求容器持有焦点，会让刚点过功能区或侧栏后
      // 按下的 Ctrl+Z 静默失效（例如双击进邻域后焦点落到按钮上就撤不回去）。
      // 文本编辑与打开的对话框仍由上面的两个判断保留原生键盘行为。
      if (key !== 'z' && key !== 'y') return;
      event.preventDefault(); travel(key === 'y' || event.shiftKey);
    });
    // Geometry completion emits its own synchronous end event with the final
    // history state. The intermediate metric still describes a locked gesture.
    window.addEventListener('funds:graph-metric', event => {
      if (event.detail?.phase !== 'node-drag' || !gesture) update();
    });
    window.addEventListener('funds:main-accounts-state', () => update());
    window.addEventListener('funds:account-state', () => update());
    window.addEventListener('funds:import-state', () => update());
    reset();
  });
})();
