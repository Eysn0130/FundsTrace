/* Shows accounts travelling to positions that are already final. The model,
 * history, saved canvas and camera never hold an intermediate frame: only the
 * drawn shapes move, and ending early simply shows the finished picture. */
(function (root) {
  'use strict';
  const DURATION = 480, LIMIT = 20000, DETAILED = 400, FADE = 160, SLOW_FRAME = 90;
  const IDENTITY = [1, 0, 0, 0, 1, 0, 0, 0, 1];
  // A calm start and a soft landing. The path between is never overshot.
  const ease = t => t < .5 ? 4 * t * t * t : 1 - (2 - 2 * t) ** 3 / 2;
  let active = null;
  const matrixOf = element => { const m = element?.getMatrix?.(); return m && m.length === 9 ? Array.from(m) : IDENTITY.slice(); };
  const cameraOf = graph => matrixOf(graph.get?.('group'));
  function reduced() {
    try { return !!root.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches || root.document?.visibilityState === 'hidden'; } catch (_) { return true; }
  }
  // Where every account is on the screen now, including mid-journey.
  function capture(graph) {
    if (!graph || graph.destroyed || reduced()) return null;
    const nodes = graph.getNodes?.() || [];
    if (!nodes.length || nodes.length > LIMIT) return null;
    const camera = cameraOf(graph), live = active?.graph === graph ? active.now : null, points = new Map();
    if (camera[1] || camera[3] || !(camera[0] > 0)) return null;
    for (const item of nodes) {
      const model = item.getModel(), p = live?.get(model.id) || { x: model.x, y: model.y, scale: 1 };
      if (Number.isFinite(p.x) && Number.isFinite(p.y)) points.set(model.id, { x: p.x * camera[0] + camera[6], y: p.y * camera[4] + camera[7], scale: camera[0] * p.scale });
    }
    return points;
  }
  function finish(graph) {
    if (!active || graph && active.graph !== graph) return;
    const run = active; active = null;
    root.cancelAnimationFrame?.(run.frame);
    for (const [target, type, listener] of run.listeners) target.removeEventListener(type, listener, true);
    if (run.sketch) { run.sketch.canvas.remove(); run.sketch.surface.style.opacity = run.sketch.opacity; return; }
    if (run.graph.destroyed) return;
    const autoPaint = run.graph.get?.('autoPaint') !== false;
    run.graph.setAutoPaint?.(false);
    try { restore(run); }
    finally { run.graph.setAutoPaint?.(autoPaint); if (autoPaint) run.graph.paint?.(); }
  }
  function restore(run) {
    // An edit made during the journey owns its shape. Put back only what this
    // module wrote and nobody has replaced since.
    for (const part of [...run.nodes, ...run.edges.flatMap(edge => edge.parts)]) {
      const shape = part.shape; if (shape.destroyed || shape.get?.('destroyed')) continue;
      if (part.path) { if (shape.attr('path') === part.drawn) shape.attr('path', part.path); }
      else if (part.drawn && sameMatrix(shape.getMatrix(), part.drawn)) shape.setMatrix(part.original);
      if (part.fades && shape.attr('opacity') === part.faded) shape.attr('opacity', part.opacity);
    }
  }
  const sameMatrix = (a, b) => !!a && a.length === 9 && b.every((value, i) => Math.abs(value - a[i]) < 1e-6);
  // Whoever writes a shape during the journey owns it from then on.
  function taken(part) {
    if (!part.taken && part.drawn) part.taken = part.path ? part.shape.attr('path') !== part.drawn : !sameMatrix(part.shape.getMatrix(), part.drawn);
    return part.taken;
  }
  function place(part, matrix) { part.shape.setMatrix(matrix); part.drawn = matrix; }
  function movedPath(path, map) {
    return path.map(command => { const next = [command[0]]; for (let i = 1; i + 1 < command.length; i += 2) { const p = map(command[i], command[i + 1]); next.push(p.x, p.y); } return next; });
  }
  const movable = path => Array.isArray(path) && path.every(command => Array.isArray(command) && ['M', 'L', 'Q', 'C', 'Z'].includes(command[0]));
  function draw(run, progress) {
    const rest = 1 - progress;
    for (const node of run.nodes) {
      const { from, to } = node, scale = from.scale + (1 - from.scale) * progress;
      const x = from.x + (to.x - from.x) * progress, y = from.y + (to.y - from.y) * progress;
      run.now.set(node.id, { x, y, scale });
      if (node.shape.destroyed || taken(node)) continue;
      const m = node.original || IDENTITY; // Keep any scale the node itself owns.
      place(node, [m[0] * scale, m[1] * scale, 0, m[3] * scale, m[4] * scale, 0, x + (m[6] - to.x) * scale, y + (m[7] - to.y) * scale, 1]);
    }
    for (const edge of run.edges) {
      const a = run.now.get(edge.source), b = run.now.get(edge.target), p = edge.from, q = edge.to;
      if (!a || !b) continue;
      // The similarity that carries the finished chord onto the present one
      // carries the finished curve with it, so its bend and ends stay whole.
      const cx = q.x - p.x, cy = q.y - p.y, square = cx * cx + cy * cy, dx = b.x - a.x, dy = b.y - a.y;
      const u = square > 1e-6 ? (dx * cx + dy * cy) / square : 1, v = square > 1e-6 ? (dy * cx - dx * cy) / square : 0;
      const map = (x, y) => ({ x: a.x + u * (x - p.x) - v * (y - p.y), y: a.y + v * (x - p.x) + u * (y - p.y) });
      const middle = map(edge.middle.x, edge.middle.y), scale = edge.scale + (1 - edge.scale) * progress;
      for (const part of edge.parts) {
        if (part.shape.destroyed || taken(part)) continue;
        if (part.path) { part.drawn = movedPath(part.path, map); part.shape.attr('path', part.drawn); }
        else {
          const m = part.original || IDENTITY, x = edge.middle.x, y = edge.middle.y;
          place(part, [m[0] * scale, m[1] * scale, 0, m[3] * scale, m[4] * scale, 0, middle.x + (m[6] - x) * scale, middle.y + (m[7] - y) * scale, 1]);
        }
        if (part.fades) { part.faded = part.opacity * Math.max(0, 1 - rest * 2); part.shape.attr('opacity', part.faded); }
      }
    }
  }
  // Redrawing thousands of curves and captions cannot keep up with the screen.
  // A large picture travels as plain dots and lines above the finished canvas,
  // which is already painted and simply comes back at the end.
  function sketchOf(graph, run, camera) {
    const surface = graph.get?.('canvas')?.get?.('el'), document = root.document;
    if (!surface?.parentNode || !surface.style || !document?.createElement) return null;
    const canvas = document.createElement('canvas'), context = canvas.getContext?.('2d'); if (!context) return null;
    const width = surface.clientWidth, height = surface.clientHeight, ratio = Math.min(2, root.devicePixelRatio || 1);
    canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
    canvas.style.cssText = `position:absolute;left:${surface.offsetLeft}px;top:${surface.offsetTop}px;width:${width}px;height:${height}px;pointer-events:none`;
    canvas.setAttribute('aria-hidden', 'true');
    const strokes = new Map(), fills = new Map(), into = (map, key, value) => { if (!map.has(key)) map.set(key, []); map.get(key).push(value); };
    for (const item of graph.getEdges()) {
      const model = item.getModel(), a = run.byId.get(model.source), b = run.byId.get(model.target); if (!a || !b || a === b) continue;
      const bend = model.type === 'quadratic' && model.controlPoints?.length === 1 ? model.controlPoints[0] : null;
      const cx = b.to.x - a.to.x, cy = b.to.y - a.to.y, square = cx * cx + cy * cy;
      into(strokes, model.style?.stroke || '#7f8b99', { a, b, along: bend && square ? ((bend.x - a.to.x) * cx + (bend.y - a.to.y) * cy) / square : .5,
        aside: bend && square ? ((bend.y - a.to.y) * cx - (bend.x - a.to.x) * cy) / square : 0 });
    }
    for (const node of run.nodes) into(fills, node.fill, node);
    return { canvas, context, surface, opacity: surface.style.opacity, width, height, ratio, camera, strokes, fills };
  }
  function drawSketch(run, progress) {
    const { context: c, camera, width, height, ratio, strokes, fills } = run.sketch, z = camera[0];
    for (const node of run.nodes) {
      const { from, to } = node, scale = from.scale + (1 - from.scale) * progress;
      const x = from.x + (to.x - from.x) * progress, y = from.y + (to.y - from.y) * progress;
      run.now.set(node.id, { x, y, scale }); node.x = x * z + camera[6]; node.y = y * z + camera[7]; node.r = Math.max(1, node.radius * scale * z);
    }
    c.setTransform(ratio, 0, 0, ratio, 0, 0); c.clearRect(0, 0, width, height); c.lineWidth = Math.max(.5, Math.min(1.4, 1.4 * z));
    for (const [color, edges] of strokes) {
      c.strokeStyle = color; c.beginPath();
      for (const { a, b, along, aside } of edges) {
        const dx = b.x - a.x, dy = b.y - a.y; c.moveTo(a.x, a.y);
        if (aside) c.quadraticCurveTo(a.x + dx * along - dy * aside, a.y + dy * along + dx * aside, b.x, b.y); else c.lineTo(b.x, b.y);
      }
      c.stroke();
    }
    for (const [color, nodes] of fills) {
      c.fillStyle = color; c.beginPath();
      for (const n of nodes) if (n.x > -40 && n.y > -40 && n.x < width + 40 && n.y < height + 40) { c.moveTo(n.x + n.r, n.y); c.arc(n.x, n.y, n.r, 0, Math.PI * 2); }
      c.fill();
    }
  }
  /* start: the result of capture() before the change. grow: account ID → the
   * account it appears from. Returns whether a journey began. */
  function play(graph, start, { grow } = {}) {
    finish(graph);
    if (!start?.size || !graph || graph.destroyed || reduced() || typeof root.requestAnimationFrame !== 'function') return false;
    const items = graph.getNodes(); if (items.length > LIMIT) return false;
    const camera = cameraOf(graph), run = { graph, nodes: [], edges: [], now: new Map(), listeners: [], frame: 0 };
    if (camera[1] || camera[3] || !(camera[0] > 0)) return false;
    const world = p => ({ x: (p.x - camera[6]) / camera[0], y: (p.y - camera[7]) / camera[4], scale: p.scale / camera[0] });
    const large = items.length + graph.getEdges().length > DETAILED;
    let travel = 0; const fresh = new Set();
    for (const item of items) {
      const model = item.getModel(), shape = large ? null : item.getContainer?.(); if (!large && !shape) continue;
      const to = { x: model.x, y: model.y }, seen = start.get(model.id), origin = !seen && start.get(grow?.get(model.id));
      const from = seen ? world(seen) : origin ? { ...world(origin), scale: .2 } : { ...to, scale: .2 };
      if (!seen) fresh.add(model.id);
      // One screen pixel of drift is not worth a journey.
      travel = Math.max(travel, Math.abs(from.x - to.x) * camera[0], Math.abs(from.y - to.y) * camera[0], Math.abs(from.scale - 1) * 24);
      if (large) run.nodes.push({ id: model.id, from, to, radius: (Array.isArray(model.size) ? Math.max(...model.size) : model.size || 32) / 2, fill: model.style?.fill || '#7f8b99' });
      else run.nodes.push({ id: model.id, shape, from, to, original: shape.getMatrix?.() ? matrixOf(shape) : null });
    }
    if (travel < 1.5) return false;
    const ends = run.byId = new Map(run.nodes.map(node => [node.id, node]));
    if (large && !(run.sketch = sketchOf(graph, run, camera))) return false;
    if (!large) for (const item of graph.getEdges()) {
      const model = item.getModel(), a = ends.get(model.source), b = ends.get(model.target), group = item.getContainer?.();
      if (!a || !b || !group || group.get?.('visible') === false) continue;
      const still = n => Math.abs(n.from.x - n.to.x) + Math.abs(n.from.y - n.to.y) < 1e-6 && Math.abs(n.from.scale - 1) < 1e-6;
      if (still(a) && still(b)) continue;
      const shapes = group.get('children') || [], point = item.getKeyShape?.()?.getPoint?.(.5);
      const middle = point && Number.isFinite(point.x) ? { x: point.x, y: point.y } : { x: (a.to.x + b.to.x) / 2, y: (a.to.y + b.to.y) / 2 };
      const known = start.values().next().value, scale = (fresh.has(model.source) ? b : a).from.scale, fades = fresh.has(model.source) || fresh.has(model.target);
      const parts = [];
      for (const shape of shapes) {
        const path = shape.get('type') === 'path' && shape.attr('path');
        const opacity = shape.attr('opacity') ?? 1;
        if (movable(path) && !shape.getMatrix?.()) parts.push({ shape, path, fades, opacity });
        else parts.push({ shape, original: shape.getMatrix?.() ? matrixOf(shape) : null, fades, opacity });
      }
      run.edges.push({ source: model.source, target: model.target, from: a.to, to: b.to, middle, scale: fades && fresh.has(model.source) && fresh.has(model.target) ? known.scale / camera[0] : scale, parts });
    }
    // Any press, wheel or key wants the finished canvas, at once.
    for (const type of ['pointerdown', 'wheel', 'keydown']) {
      const listener = () => finish(graph); run.listeners.push([root, type, listener]); root.addEventListener?.(type, listener, { capture: true, passive: true });
    }
    // Frames stop while the page is hidden, so nothing may wait for the next.
    if (root.document?.addEventListener) { const listener = () => finish(graph); run.listeners.push([root.document, 'visibilitychange', listener]); root.document.addEventListener('visibilitychange', listener, true); }
    active = run;
    if (large) {
      drawSketch(run, 0); run.sketch.surface.after(run.sketch.canvas); run.sketch.surface.style.opacity = '0';
    } else {
      const autoPaint = graph.get?.('autoPaint') !== false;
      if (autoPaint) graph.setAutoPaint?.(false);
      try { draw(run, 0); } finally { if (autoPaint) graph.setAutoPaint?.(true); }
    }
    let began = null, last = null, slow = 0;
    const step = now => {
      if (active !== run) return;
      if (graph.destroyed || root.document?.visibilityState === 'hidden') return finish(graph);
      if (began === null) { began = now; last = now; }
      // Time spent committing the layout is not part of the journey.
      const spent = now - last; last = now; if (spent > SLOW_FRAME && ++slow >= 3) return finish(graph);
      if (spent > 50) began += spent - 50;
      const t = (now - began) / DURATION;
      if (large) {
        const back = (now - began - DURATION) / FADE; if (back >= 1) return finish(graph);
        if (back <= 0) drawSketch(run, ease(Math.min(1, t)));
        else { if (!run.landed) { run.landed = true; drawSketch(run, 1); } run.sketch.surface.style.opacity = String(back); run.sketch.canvas.style.opacity = String(1 - back); }
        run.frame = root.requestAnimationFrame(step); return;
      }
      if (t >= 1) return finish(graph);
      const painting = graph.get?.('autoPaint') !== false;
      graph.setAutoPaint?.(false);
      try { draw(run, ease(t)); }
      catch (_) { graph.setAutoPaint?.(painting); return finish(graph); }
      graph.setAutoPaint?.(painting); graph.paint?.();
      run.frame = root.requestAnimationFrame(step);
    };
    run.frame = root.requestAnimationFrame(step);
    return true;
  }
  root.FundsGraphMotion = Object.freeze({ capture, play, finish, moving: graph => !!active && (!graph || active.graph === graph) });
})(typeof globalThis === 'undefined' ? window : globalThis);
