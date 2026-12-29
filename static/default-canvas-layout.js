/* The default canvas has no saved snapshot. Its account positions, direction and hand-made lines are kept
 * with the case, so that reopening it shows the picture it was left with instead of a newly computed one.
 * Only the arrangement is kept: filters, hidden accounts and amounts always come from the current read. */
(function () {
  'use strict';
  // A larger canvas is written too often for its size; its arrangement is computed again on opening.
  const LIMIT = 2000, DELAY = 600, AGAIN = 30000;
  const LAYOUTS = ['auto', 'force', 'structural', 'dagre', 'partition'], TYPES = ['line', 'polyline', 'quadratic', 'loop'];
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const point = value => finite(value?.x) && finite(value?.y);
  const round = value => Math.round(value * 100) / 100;
  // What the case holds, by case: its canonical text, '' for nothing, or absent where that is not known.
  const stored = new Map(), waiting = new Map();
  let timer = null, sending = false, opened = '';

  // Readings may list the same accounts in another order.
  const ordered = value => Object.fromEntries(Object.entries(value || {}).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
  const text = kept => kept ? JSON.stringify({ layout: kept.layout, direction: kept.direction,
    positions: ordered(kept.positions), lines: ordered(kept.lines) }) : '';

  /* The arrangement on screen, '' where none is kept (an empty or a very large canvas), or null while there is no say. */
  function current() {
    if (!state.caseId || state.canvasId || state.graphLoading || state.firstScreen || state.screenFailed
        || state.screenRefreshRequired || state.pendingCanvasRestore || layoutJob) return null;
    const { nodes, edges } = state.lastGraph;
    if (!nodes.length || nodes.length > LIMIT) return '';
    const positions = [], lines = [];  // Pairs, so that any account text stays an ordinary key.
    for (const { account } of nodes) {
      const at = state.positions[account];
      if (!point(at)) return null;  // Not arranged yet.
      positions.push([account, [round(at.x), round(at.y)]]);
    }
    for (const edge of edges) {
      const key = edgeKey(edge), line = {};
      if (state.edgeBendPos[key]?.length) line.bend = state.edgeBendPos[key].map(p => [round(p.x), round(p.y)]);
      if (finite(state.edgeLabelPos[key])) line.label = state.edgeLabelPos[key];
      if (state.edgeTypes[key]) line.type = state.edgeTypes[key];
      if (Object.keys(line).length) lines.push([key, line]);
    }
    return text({ layout: state.layout, direction: state.layoutDirection,
      positions: Object.fromEntries(positions), lines: Object.fromEntries(lines) });
  }

  // One request at a time: the server gives no order to two that wait for it, and the newest must be the last.
  async function send() {
    if (sending) return;
    sending = true;
    try {
      while (waiting.size) {
        const [caseId, value] = waiting.entries().next().value;
        waiting.delete(caseId);
        if (stored.get(caseId) === value) continue;
        const body = `{"case_id":${caseId},"layout":${value || '{}'}}`;
        try {
          const response = await fetch('/api/canvases/default-layout', { method: 'POST',
            headers: { 'Content-Type': 'application/json' }, body, keepalive: body.length < 20000 });
          if (response.status === 409) {
            // The service is busy with a case for longer: sent again without another change.
            stored.delete(caseId);
            if (!waiting.has(caseId)) waiting.set(caseId, value);
            setTimeout(send, AGAIN);
            return;
          }
          if (!response.ok) throw new Error(String(response.status));
          stored.set(caseId, value);
        } catch (_) {
          // The picture on screen is unaffected, and the next change writes it whole.
          stored.delete(caseId);
        }
      }
    } finally { sending = false; }
  }
  function save() {
    clearTimeout(timer); timer = null;
    const value = current(), caseId = state.caseId;
    if (value === null || !waiting.has(caseId) && !sending && stored.get(caseId) === value) return undefined;
    waiting.set(caseId, value);
    return send();
  }
  function schedule() {
    if (state.canvasId || !state.caseId) return;
    clearTimeout(timer); timer = setTimeout(save, DELAY);
  }

  /* Takes over the kept arrangement with the first graph of an opening, and with that one only. A graph that has
   * outgrown it is arranged anew: few old places among many new accounts make no picture. */
  function apply(graph) {
    const { caseId, canvasId, generation, canvasGeneration } = caseContext();
    const binding = [caseId, canvasId, generation, canvasGeneration].join();
    if (canvasId || opened === binding) return false;
    opened = binding;
    const kept = graph.default_layout;
    if (!sending) stored.set(caseId, text(kept));
    if (!kept || Object.keys(state.positions).length) return false;
    const positions = [];
    for (const { account } of graph.nodes) {
      const at = Object.hasOwn(kept.positions || {}, account) ? kept.positions[account] : null;
      if (Array.isArray(at) && at.length === 2 && at.every(finite)) positions.push([account, { x: at[0], y: at[1] }]);
    }
    if (!positions.length || positions.length < graph.nodes.length * .75) return false;
    state.positions = Object.fromEntries(positions);
    state.layout = LAYOUTS.includes(kept.layout) ? kept.layout : 'auto';
    state.layoutDirection = kept.direction === 'TB' ? 'TB' : 'LR';
    for (const edge of graph.edges) {
      const key = edgeKey(edge), line = Object.hasOwn(kept.lines || {}, key) ? kept.lines[key] : null;
      if (!line) continue;
      const bend = Array.isArray(line.bend) ? line.bend.filter(p => Array.isArray(p) && p.length === 2 && p.every(finite)) : [];
      if (bend.length) state.edgeBendPos[key] = bend.map(([x, y]) => ({ x, y }));
      if (finite(line.label) && line.label >= 0 && line.label <= 1) state.edgeLabelPos[key] = line.label;
      if (TYPES.includes(line.type)) state.edgeTypes[key] = line.type;
    }
    window.FundsCanvasEditor?.syncControls?.();
    return true;
  }

  const originalSave = savePositions;
  savePositions = function (...args) { const result = originalSave.apply(this, args); schedule(); return result; };
  // Lines and amounts moved by hand, and undone edits, do not all pass through savePositions.
  window.addEventListener('funds:graph-metric', schedule);
  document.querySelector('#graphContainer')?.addEventListener('pointerup', schedule);
  // What was moved just before leaving belongs to the canvas being left.
  const originalSelect = selectCase, originalActivate = activateCanvas;
  selectCase = function (...args) { save(); return originalSelect.apply(this, args); };
  activateCanvas = function (...args) { save(); return originalActivate.apply(this, args); };
  window.addEventListener('pagehide', save);
  window.FundsDefaultCanvasLayout = Object.freeze({ apply, save });
})();
