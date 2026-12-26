/* Deterministic display-only layout kernel. No account amounts are converted or summed here. */
(function (root) {
  'use strict';
  function hash(id) { let h = 2166136261; for (const c of String(id)) h = Math.imul(h ^ c.charCodeAt(0), 16777619); return h >>> 0; }
  function seed(id, width, height) {
    const h = hash(id), angle = (h % 6283) / 1000, radius = 0.12 + ((h >>> 13) % 1000) / 4000;
    return { x: width / 2 + Math.cos(angle) * width * radius, y: height / 2 + Math.sin(angle) * height * radius };
  }
  const compareId = (a, b) => a < b ? -1 : a > b ? 1 : 0;

  // Screen-space camera geometry. Corner overlays block only their own area,
  // rather than reserving their full height across the complete canvas.
  function fitViewport(input = {}) {
    const bounds = input.bounds, width = input.width, height = input.height;
    if (!bounds || ![bounds.minX, bounds.minY, bounds.maxX, bounds.maxY, width, height].every(Number.isFinite) ||
        bounds.maxX < bounds.minX || bounds.maxY < bounds.minY || width <= 0 || height <= 0) return null;
    const minZoom = Number.isFinite(input.minZoom) && input.minZoom > 0 ? input.minZoom : 0.02;
    const maxZoom = Math.max(minZoom, Number.isFinite(input.maxZoom) && input.maxZoom > 0 ? input.maxZoom : 1.6);
    const padding = Math.max(0, Number.isFinite(input.padding) ? input.padding : 24);
    const outer = { minX: padding, minY: padding, maxX: width - padding, maxY: height - padding };
    if (outer.maxX <= outer.minX || outer.maxY <= outer.minY) return null;
    const obstacles = [];
    for (const obstacle of input.obstacles || []) {
      const b = obstacle?.bounds;
      if (!b || ![b.minX, b.minY, b.maxX, b.maxY].every(Number.isFinite) || b.maxX <= b.minX || b.maxY <= b.minY) continue;
      const box = { minX: Math.max(outer.minX, b.minX - padding), minY: Math.max(outer.minY, b.minY - padding),
        maxX: Math.min(outer.maxX, b.maxX + padding), maxY: Math.min(outer.maxY, b.maxY + padding) };
      if (box.minX < box.maxX && box.minY < box.maxY) obstacles.push(box);
    }
    const xs = [...new Set([outer.minX, outer.maxX, ...obstacles.flatMap(b => [b.minX, b.maxX])])].sort((a, b) => a - b);
    const worldWidth = Math.max(1, bounds.maxX - bounds.minX), worldHeight = Math.max(1, bounds.maxY - bounds.minY);
    let best = null;
    const consider = viewport => {
      const w = viewport.maxX - viewport.minX, h = viewport.maxY - viewport.minY;
      if (w <= 0 || h <= 0) return;
      const availableZoom = Math.min(maxZoom, w / worldWidth, h / worldHeight);
      const center = { x: (viewport.minX + viewport.maxX) / 2, y: (viewport.minY + viewport.maxY) / 2 };
      const distance = (center.x - width / 2) ** 2 + (center.y - height / 2) ** 2, area = w * h;
      if (!best || availableZoom > best.availableZoom + 1e-9 || Math.abs(availableZoom - best.availableZoom) <= 1e-9 &&
          (distance < best.distance - 1e-9 || Math.abs(distance - best.distance) <= 1e-9 && area > best.area)) {
        best = { availableZoom, distance, area, center, viewport };
      }
    };
    // Every maximal empty rectangle has vertical sides on the canvas or an
    // obstacle. For each such strip, merged blocked Y intervals expose all
    // maximal free rectangles; overlay counts stay small in the host UI.
    for (let left = 0; left < xs.length - 1; left++) for (let right = left + 1; right < xs.length; right++) {
      const minX = xs[left], maxX = xs[right];
      const blocked = obstacles.filter(b => b.minX < maxX && b.maxX > minX).sort((a, b) => a.minY - b.minY || a.maxY - b.maxY);
      let y = outer.minY;
      for (const box of blocked) {
        if (box.minY > y) consider({ minX, minY: y, maxX, maxY: box.minY });
        y = Math.max(y, box.maxY);
      }
      if (y < outer.maxY) consider({ minX, minY: y, maxX, maxY: outer.maxY });
    }
    if (!best) return null;
    return { zoom: Math.max(minZoom, best.availableZoom), center: best.center, viewport: best.viewport,
      worldCenter: { x: bounds.minX / 2 + bounds.maxX / 2, y: bounds.minY / 2 + bounds.maxY / 2 },
      fits: best.availableZoom >= minZoom };
  }

  // Geometry only: a degree anchor is never a business main-account decision.
  // Sparse multi-source BFS replaces all-pairs distances. Crowded levels spill
  // into more rings; coordinates may exceed the viewport instead of collapsing
  // thousands of nodes into overlapping positions. The host owns fit/zoom.
  function* structuralPositions(input) {
    const width = Number.isFinite(input.width) && input.width > 0 ? input.width : 900;
    const height = Number.isFinite(input.height) && input.height > 0 ? input.height : 600;
    const source = input.nodes || [], index = new Map(), adjacency = source.map(() => new Set());
    let diameter = Number.isFinite(input.nodeSize) && input.nodeSize > 0 ? input.nodeSize : 48;
    let work = 0, interactions = 0;
    const checkpoint = () => ++work % 256 === 0;
    for (let i = 0; i < source.length; i++) {
      const node = source[i];
      if (typeof node.id !== 'string' || index.has(node.id)) throw new Error('structural layout requires unique string node IDs');
      index.set(node.id, i);
      if (Number.isFinite(node.size) && node.size > 0) diameter = Math.max(diameter, node.size);
      if (Number.isFinite(node.width) && node.width > 0) diameter = Math.max(diameter, node.width + 2 * (Number.isFinite(node.offsetX) ? Math.abs(node.offsetX) : 0));
      if (Number.isFinite(node.height) && node.height > 0) diameter = Math.max(diameter, node.height + 2 * (Number.isFinite(node.offsetY) ? Math.abs(node.offsetY) : 0));
      if (checkpoint()) yield;
    }
    for (const edge of input.edges || []) {
      const a = index.get(edge.source), b = index.get(edge.target);
      if (a !== undefined && b !== undefined && a !== b) { adjacency[a].add(b); adjacency[b].add(a); }
      if (checkpoint()) yield;
    }
    const byId = (a, b) => compareId(source[a].id, source[b].id);
    const order = source.map((_, i) => i).sort(byId);
    const adjacent = [];
    for (const neighbors of adjacency) { adjacent.push([...neighbors].sort(byId)); if (checkpoint()) yield; }
    const spacing = diameter + 16, componentGap = spacing * 1.5;
    const seen = new Set(), components = [], depth = new Int32Array(source.length).fill(-1);
    for (const start of order) {
      if (seen.has(start)) continue;
      const queue = [start]; seen.add(start);
      for (let head = 0; head < queue.length; head++) {
        for (const next of adjacent[queue[head]]) {
          interactions++;
          if (!seen.has(next)) { seen.add(next); queue.push(next); }
          if (checkpoint()) yield;
        }
        if (checkpoint()) yield;
      }
      const members = queue.sort(byId);
      let anchors = members.filter(i => source[i].isMain === true || source[i].isMain === 1);
      const explicit = anchors.length > 0;
      if (!explicit) {
        let best = members[0];
        for (const i of members) { if (adjacent[i].length > adjacent[best].length) best = i; if (checkpoint()) yield; }
        anchors = [best];
      }
      const bfs = [...anchors], groups = [anchors.slice()];
      anchors.forEach(i => { depth[i] = 0; });
      for (let head = 0; head < bfs.length; head++) {
        const current = bfs[head];
        for (const next of adjacent[current]) {
          interactions++;
          if (depth[next] === -1) {
            depth[next] = depth[current] + 1;
            if (!groups[depth[next]]) groups[depth[next]] = [];
            groups[depth[next]].push(next); bfs.push(next);
          }
          if (checkpoint()) yield;
        }
        if (checkpoint()) yield;
      }
      const points = new Map(), maxDepth = groups.length - 1;
      // A very deep path/ring is folded into a bounded-area BFS grid instead
      // of consuming one new radius per hop. No topology or edge is removed.
      const grid = members.length > 16 && maxDepth > Math.sqrt(members.length) * 2;
      if (grid) {
        const columns = Math.max(2, Math.ceil(Math.sqrt(members.length * Math.min(2, Math.max(0.5, width / height)))));
        for (let i = 0; i < bfs.length; i++) {
          const row = Math.floor(i / columns), col = i % columns;
          points.set(bfs[i], { x: (row % 2 ? columns - col - 1 : col) * spacing, y: row * spacing });
          if (checkpoint()) yield;
        }
      } else {
        let radius = 0;
        const rotation = (hash(source[anchors[0]].id) % 6283) / 1000;
        for (let level = 0; level < groups.length; level++) {
          const group = groups[level];
          if (level === 0 && group.length === 1) { points.set(group[0], { x: 0, y: 0 }); continue; }
          let placed = 0;
          while (placed < group.length) {
            radius += spacing;
            // Chord distance, rather than circumference alone, bounds spacing.
            const capacity = Math.max(1, Math.floor(Math.PI / Math.asin(Math.min(1, spacing / (2 * radius)))));
            const count = Math.min(capacity, group.length - placed);
            for (let slot = 0; slot < count; slot++) {
              const angle = rotation + radius / spacing * 0.37 + 2 * Math.PI * slot / count;
              points.set(group[placed++], { x: Math.cos(angle) * radius, y: Math.sin(angle) * radius });
              if (checkpoint()) yield;
            }
          }
        }
      }
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const point of points.values()) {
        minX = Math.min(minX, point.x - diameter / 2); minY = Math.min(minY, point.y - diameter / 2);
        maxX = Math.max(maxX, point.x + diameter / 2); maxY = Math.max(maxY, point.y + diameter / 2);
        if (checkpoint()) yield;
      }
      components.push({ members, anchors, explicit, points, minX, minY,
        width: maxX - minX, height: maxY - minY, method: grid ? 'bfs-grid' : 'bfs-rings' });
      if (checkpoint()) yield;
    }
    components.sort((a, b) => b.members.length - a.members.length || byId(a.members[0], b.members[0]));
    let area = 0, largestWidth = 0;
    for (const component of components) {
      area += (component.width + componentGap) * (component.height + componentGap);
      largestWidth = Math.max(largestWidth, component.width);
      if (checkpoint()) yield;
    }
    const targetWidth = Math.max(largestWidth, Math.sqrt(area * Math.min(2, Math.max(0.5, width / height))));
    let x = 0, y = 0, rowHeight = 0, worldWidth = 0, worldHeight = 0;
    for (const component of components) {
      if (x > 0 && x + component.width > targetWidth) { x = 0; y += rowHeight + componentGap; rowHeight = 0; }
      component.x = x; component.y = y;
      x += component.width + componentGap; rowHeight = Math.max(rowHeight, component.height);
      worldWidth = Math.max(worldWidth, component.x + component.width);
      worldHeight = Math.max(worldHeight, component.y + component.height);
      if (checkpoint()) yield;
    }
    const offsetX = 70 + Math.max(0, (width - 140 - worldWidth) / 2);
    const offsetY = 70 + Math.max(0, (height - 140 - worldHeight) / 2);
    const positioned = new Map(), summaries = [];
    for (const component of components) {
      for (const [i, point] of component.points) {
        positioned.set(i, { x: offsetX + component.x + point.x - component.minX,
          y: offsetY + component.y + point.y - component.minY });
        if (checkpoint()) yield;
      }
      summaries.push({ nodeCount: component.members.length, anchorIds: component.anchors.map(i => source[i].id),
        anchorReason: component.explicit ? 'explicit' : 'degree', method: component.method,
        bounds: { x: offsetX + component.x, y: offsetY + component.y, width: component.width, height: component.height } });
    }
    const nodes = [];
    for (let i = 0; i < source.length; i++) { nodes.push({ id: source[i].id, ...positioned.get(i) }); if (checkpoint()) yield; }
    return { nodes, interactions, structure: { componentCount: summaries.length, components: summaries, spacing,
      bounds: { x: offsetX, y: offsetY, width: worldWidth, height: worldHeight } } };
  }
  function structuralSimulation(input) {
    const iterator = structuralPositions(input);
    let result = null, steps = 0;
    return { step() {
      if (result) return false;
      steps++;
      const next = iterator.next();
      if (!next.done) return true;
      result = { ...next.value, iterations: steps }; return false;
    }, result: () => result || { nodes: [], iterations: steps, interactions: 0 } };
  }
  function multilineRestLength(edge, a, b) {
    const singleLineHeight = Number.isFinite(edge.fontSize) && edge.fontSize > 0 ? edge.fontSize + 6 : 19;
    // Measured extra lines need a resting distance as well as width. Ordinary
    // single lines retain the previous force calculations exactly; this is a
    // conservative spring preference, not a guarantee for every routed label.
    return Number.isFinite(edge.labelHeight) && edge.labelHeight > singleLineHeight + 1e-7
      ? edge.labelHeight + a.height / 2 + b.height / 2 + 24 : 0;
  }
  function smallForceSimulation(input) {
    const width = Math.max(180, input.width || 900), height = Math.max(180, input.height || 600);
    const source = input.nodes || [], order = source.map(node => node.id), dimensions = [];
    const nodes = [...source].sort((a, b) => compareId(a.id, b.id)).map(node => {
      const size = Number.isFinite(node.size) && node.size > 0 ? node.size : 48;
      dimensions.push({ width: Number.isFinite(node.width) && node.width > 0 ? Math.max(size, node.width) : size,
        height: Number.isFinite(node.height) && node.height > 0 ? Math.max(size, node.height) : size,
        offsetX: Number.isFinite(node.offsetX) ? node.offsetX : 0, offsetY: Number.isFinite(node.offsetY) ? node.offsetY : 0 });
      return { id: node.id, ...seed(node.id, width, height),
        ...(Number.isFinite(node.x) && Number.isFinite(node.y) ? { x: node.x, y: node.y } : {}) };
    });
    const index = new Map(nodes.map((node, i) => [node.id, i]));
    const baseLength = Math.max(100, Math.sqrt(width * height / Math.max(1, nodes.length)) * 0.62);
    const edges = (input.edges || []).map(edge => {
      const a = index.get(edge.source), b = index.get(edge.target);
      if (a === undefined || b === undefined || a === b) return null;
      const labelWidth = Number.isFinite(edge.labelWidth) && edge.labelWidth > 0 ? edge.labelWidth : 0;
      const orderLength = Math.max(baseLength, labelWidth + dimensions[a].width / 2 + dimensions[b].width / 2 + 24);
      return { a, b, orderLength, length: Math.max(orderLength, multilineRestLength(edge, dimensions[a], dimensions[b])) };
    }).filter(Boolean).sort((a, b) => a.a - b.a || a.b - b.b || a.orderLength - b.orderLength || a.length - b.length);
    const gap = 18, iterations = 160;
    let iteration = 0, interactions = 0, separated = false;
    // Finish with deterministic rectangular collision removal. This consumes
    // measured node + text extents and can extend world coordinates. It never
    // compresses labels back into the initial viewport.
    function separate() {
      const overlaps = (point, dim, other, otherDim) =>
        Math.abs(point.x + dim.offsetX - other.x - otherDim.offsetX) < (dim.width + otherDim.width) / 2 + gap - 1e-7 &&
        Math.abs(point.y + dim.offsetY - other.y - otherDim.offsetY) < (dim.height + otherDim.height) / 2 + gap - 1e-7;
      for (let i = 0; i < nodes.length; i++) {
        const point = nodes[i], dim = dimensions[i], origin = { x: point.x, y: point.y };
        if (!nodes.slice(0, i).some((other, j) => overlaps(point, dim, other, dimensions[j]))) continue;
        const xs = [origin.x], ys = [origin.y];
        for (let j = 0; j < i; j++) {
          const x = nodes[j].x + dimensions[j].offsetX - dim.offsetX, y = nodes[j].y + dimensions[j].offsetY - dim.offsetY;
          xs.push(x - (dim.width + dimensions[j].width) / 2 - gap, x + (dim.width + dimensions[j].width) / 2 + gap);
          ys.push(y - (dim.height + dimensions[j].height) / 2 - gap, y + (dim.height + dimensions[j].height) / 2 + gap);
        }
        let best = null, bestDistance = Infinity;
        // At least the outermost boundary on either axis is free. Testing
        // one-axis moves preserves the force layout's neighborhoods better
        // than replacing it with a grid or tree.
        for (const candidate of [...xs.map(x => ({ x, y: origin.y })), ...ys.map(y => ({ x: origin.x, y }))]) {
          const distance = (candidate.x - origin.x) ** 2 + (candidate.y - origin.y) ** 2;
          if (distance >= bestDistance || nodes.slice(0, i).some((other, j) => overlaps(candidate, dim, other, dimensions[j]))) continue;
          best = candidate; bestDistance = distance;
        }
        if (best) { point.x = best.x; point.y = best.y; }
      }
      separated = true;
    }
    function step() {
      if (iteration >= iterations || nodes.length < 2) { if (!separated) separate(); return false; }
      const n = nodes.length, dx = new Float64Array(n), dy = new Float64Array(n);
      for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
        let x = nodes[i].x + dimensions[i].offsetX - nodes[j].x - dimensions[j].offsetX;
        let y = nodes[i].y + dimensions[i].offsetY - nodes[j].y - dimensions[j].offsetY;
        if (Math.hypot(x, y) < 0.1) {
          const angle = (hash(`${nodes[i].id}|${nodes[j].id}`) % 6283) / 1000;
          x = Math.cos(angle); y = Math.sin(angle);
        }
        const distance = Math.max(1, Math.hypot(x, y)), ux = x / distance, uy = y / distance;
        const extent = Math.abs(ux) * (dimensions[i].width + dimensions[j].width) / 2 +
          Math.abs(uy) * (dimensions[i].height + dimensions[j].height) / 2 + gap;
        // Distant charges from every branch must not stretch each real edge
        // far beyond its measured resting length. Near-field box separation
        // remains strong, while long-range charge only untangles neighbors.
        const repulsion = baseLength * baseLength / distance * 0.08 + Math.max(0, extent - distance) * 2;
        const fx = ux * repulsion, fy = uy * repulsion;
        dx[i] += fx; dy[i] += fy; dx[j] -= fx; dy[j] -= fy; interactions++;
      }
      for (const edge of edges) {
        const a = nodes[edge.a], b = nodes[edge.b], x = a.x - b.x, y = a.y - b.y;
        const distance = Math.max(1, Math.hypot(x, y)), force = (distance - edge.length) * 2.4;
        const fx = x / distance * force, fy = y / distance * force;
        dx[edge.a] -= fx; dy[edge.a] -= fy; dx[edge.b] += fx; dy[edge.b] += fy;
      }
      const temperature = (1 - iteration / iterations) * Math.min(width, height) * 0.06 + 0.5;
      // Center attraction limits the whole tree's spread without hard walls.
      // A two-account relationship already has an explicit resting length;
      // compressing it toward the viewport center would waste its label gap.
      const gravity = n > 2 ? 0.16 : 0;
      for (let i = 0; i < n; i++) {
        dx[i] += (width / 2 - nodes[i].x) * gravity; dy[i] += (height / 2 - nodes[i].y) * gravity;
        const distance = Math.hypot(dx[i], dy[i]) || 1, amount = Math.min(distance, temperature);
        nodes[i].x += dx[i] / distance * amount; nodes[i].y += dy[i] / distance * amount;
      }
      iteration++;
      if (iteration === iterations) { separate(); return false; }
      return true;
    }
    return { step, result: () => {
      const positions = new Map(nodes.map(node => [node.id, node]));
      return { nodes: order.map(id => positions.get(id)), iterations: iteration, interactions };
    } };
  }
  function dimensions(node) {
    const size = Number.isFinite(node.size) && node.size > 0 ? node.size : 48;
    return { width: Number.isFinite(node.width) && node.width > 0 ? Math.max(size, node.width) : size,
      height: Number.isFinite(node.height) && node.height > 0 ? Math.max(size, node.height) : size,
      offsetX: Number.isFinite(node.offsetX) ? node.offsetX : 0, offsetY: Number.isFinite(node.offsetY) ? node.offsetY : 0 };
  }
  function nodeBounds(point, dim, gap = 0) {
    return { minX: point.x + dim.offsetX - dim.width / 2 - gap, maxX: point.x + dim.offsetX + dim.width / 2 + gap,
      minY: point.y + dim.offsetY - dim.height / 2 - gap, maxY: point.y + dim.offsetY + dim.height / 2 + gap };
  }
  function intersects(a, b) { return a.minX < b.maxX - 1e-7 && b.minX < a.maxX - 1e-7 && a.minY < b.maxY - 1e-7 && b.minY < a.maxY - 1e-7; }
  function unionBounds(boxes) {
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const box of boxes) { minX = Math.min(minX, box.minX); minY = Math.min(minY, box.minY); maxX = Math.max(maxX, box.maxX); maxY = Math.max(maxY, box.maxY); }
    return Number.isFinite(minX) ? { minX, minY, maxX, maxY } : { minX: 0, minY: 0, maxX: 0, maxY: 0 };
  }
  function graphModel(input, outside = false) {
    const source = input.nodes || [], index = new Map(), dim = source.map(dimensions);
    source.forEach((node, i) => { if (typeof node.id !== 'string' || index.has(node.id)) throw new Error('layout requires unique string node IDs'); index.set(node.id, i); });
    const byId = (a, b) => compareId(source[a].id, source[b].id), order = source.map((_, i) => i).sort(byId);
    if (outside) {
      // Lane placement only walks from new nodes. Fixed neighbours mark
      // attachment and anchor priority, but never need adjacency lists of
      // their own, directed edge copies or a connected-component traversal.
      const adjacent = source.map(n => n.fixed === true && Number.isFinite(n.x) && Number.isFinite(n.y)
        ? null : new Set());
      for (const edge of input.edges || []) {
        const a = index.get(edge.source), b = index.get(edge.target);
        if (a === undefined || b === undefined || a === b) continue;
        adjacent[a]?.add(b); adjacent[b]?.add(a);
      }
      const adj = adjacent.map(values => values && [...values].sort(byId));
      return { source, index, dim, byId, order, adj, edges: [] };
    }
    const adjacent = source.map(() => new Set()), outgoing = source.map(() => new Set()), incoming = source.map(() => new Set()), edges = [], edgeOut = source.map(() => []), edgeIncident = source.map(() => []);
    for (const edge of input.edges || []) {
      const a = index.get(edge.source), b = index.get(edge.target);
      if (a === undefined || b === undefined) continue;
      const geometry = { a, b, labelWidth: Number.isFinite(edge.labelWidth) && edge.labelWidth > 0 ? edge.labelWidth : 0,
        labelHeight: Number.isFinite(edge.labelHeight) && edge.labelHeight > 0 ? edge.labelHeight : 13,
        singleLineHeight: Number.isFinite(edge.fontSize) && edge.fontSize > 0 ? edge.fontSize + 6 : 19 };
      edges.push(geometry); edgeOut[a].push(geometry); edgeIncident[a].push(geometry); if (a !== b) edgeIncident[b].push(geometry);
      if (a !== b) { adjacent[a].add(b); adjacent[b].add(a); outgoing[a].add(b); incoming[b].add(a); }
    }
    const adj = adjacent.map(values => [...values].sort(byId)), out = outgoing.map(values => [...values].sort(byId)), inc = incoming.map(values => [...values].sort(byId));
    const seen = new Set(), components = [];
    for (const start of order) {
      if (seen.has(start)) continue;
      const queue = [start]; seen.add(start);
      for (let h = 0; h < queue.length; h++) for (const next of adj[queue[h]]) if (!seen.has(next)) { seen.add(next); queue.push(next); }
      components.push(queue.sort(byId));
    }
    components.sort((a, b) => b.length - a.length || byId(a[0], b[0]));
    return { source, index, dim, byId, order, adj, out, inc, edges, edgeOut, edgeIncident, components };
  }
  function* positionedPack(input, graph, parts, method) {
    const gap = 72, width = Number.isFinite(input.width) && input.width > 0 ? input.width : 900;
    const height = Number.isFinite(input.height) && input.height > 0 ? input.height : 600;
    const aspect = Math.min(2, Math.max(0.55, width / height));
    let area = 0, largest = 0, totalWidth = 0, work = 0;
    for (const part of parts) {
      part.box = unionBounds([...part.points].map(([i, p]) => nodeBounds(p, graph.dim[i])));
      // In a small canvas a group also owns the room of its own amounts.
      if (part.extent) part.box = unionBounds([part.box, part.extent]);
      part.width = part.box.maxX - part.box.minX; part.height = part.box.maxY - part.box.minY;
      area += (part.width + gap) * (part.height + gap); largest = Math.max(largest, part.width); totalWidth += part.width; yield;
    }
    totalWidth += Math.max(0, parts.length - 1) * gap;
    const sortedWidths = parts.map(part => part.width).sort((a, b) => b - a), targets = new Set();
    const addTarget = value => { if (Number.isFinite(value)) targets.add(Math.max(1, largest, value)); };
    addTarget(largest); addTarget(Math.sqrt(area * aspect)); addTarget(Math.sqrt(area * aspect) * 0.8); addTarget(Math.sqrt(area * aspect) * 1.2); addTarget(totalWidth);
    // Width thresholds are discrete: a continuous square-root estimate can
    // narrowly miss two complete regions and accidentally create a tall column.
    // Sample individual widths and cumulative 2/3/... column thresholds, with
    // at most 16 sequential and logarithmically many large-column candidates.
    for (let sample = 0; sample < Math.min(16, sortedWidths.length); sample++) addTarget(sortedWidths[Math.floor(sample * sortedWidths.length / Math.min(16, sortedWidths.length))]);
    let cumulative = 0;
    for (let i = 0; i < sortedWidths.length; i++) {
      cumulative += sortedWidths[i] + (i ? gap : 0); const count = i + 1;
      if (count <= 16 || (count & (count - 1)) === 0 || count === sortedWidths.length) addTarget(cumulative);
      if (++work % 256 === 0) yield;
    }
    function* arrange(target) {
      let x = 0, y = 0, rowHeight = 0, maxX = 0, rows = parts.length ? 1 : 0;
      const placements = [];
      for (const part of parts) {
        if (x > 0 && x + part.width > target + 1e-7) { x = 0; y += rowHeight + gap; rowHeight = 0; rows++; }
        placements.push({ x, y }); maxX = Math.max(maxX, x + part.width);
        x += part.width + gap; rowHeight = Math.max(rowHeight, part.height);
        if (++work % 256 === 0) yield;
      }
      const maxY = y + rowHeight, bounds = { minX: 0, minY: 0, maxX, maxY };
      const fit = fitViewport({ bounds, width, height, obstacles: input.chromeObstacles || [], padding: 24, maxZoom: 1.6 });
      // Use the actual available ratio even below the minimum interactive zoom;
      // clamping every huge candidate to minZoom would hide packing differences.
      const zoom = fit ? Math.min(1.6, (fit.viewport.maxX - fit.viewport.minX) / Math.max(1, maxX), (fit.viewport.maxY - fit.viewport.minY) / Math.max(1, maxY)) :
        Math.min(1.6, Math.max(1, width - 48) / Math.max(1, maxX), Math.max(1, height - 48) / Math.max(1, maxY));
      return { placements, zoom, area: maxX * maxY, rows, bounds };
    }
    let best = null;
    for (const target of [...targets].sort((a, b) => a - b)) {
      const candidate = yield* arrange(target);
      if (!best || candidate.zoom > best.zoom + 1e-9 || Math.abs(candidate.zoom - best.zoom) <= 1e-9 &&
          (candidate.area < best.area - 1e-7 || Math.abs(candidate.area - best.area) <= 1e-7 && candidate.rows < best.rows)) best = candidate;
      yield;
    }
    const points = new Map(), regions = [];
    for (let index = 0; index < parts.length; index++) {
      const part = parts[index], { x, y } = best.placements[index];
      for (const [i, p] of part.points) { points.set(i, { x: x + p.x - part.box.minX, y: y + p.y - part.box.minY }); }
      regions.push({ method: part.method, nodeIds: [...part.points.keys()].map(i => graph.source[i].id),
        bounds: { minX: x, minY: y, maxX: x + part.width, maxY: y + part.height }, ...(part.details || {}) }); yield;
    }
    const bounds = unionBounds([...points].map(([i, p]) => nodeBounds(p, graph.dim[i])));
    const dx = Math.max(24, (width - (bounds.maxX - bounds.minX)) / 2) - bounds.minX;
    const dy = Math.max(24, (height - (bounds.maxY - bounds.minY)) / 2) - bounds.minY;
    const nodes = graph.source.map((node, i) => ({ id: node.id, x: points.get(i).x + dx, y: points.get(i).y + dy }));
    for (const region of regions) for (const key of ['minX', 'maxX', 'minY', 'maxY']) region.bounds[key] += key.endsWith('X') ? dx : dy;
    return { nodes, interactions: graph.edges.length, layout: { method, componentCount: graph.components.length, regions,
      packing: { method: 'candidate-shelves', candidateCount: targets.size, rows: best.rows, fitZoom: best.zoom } } };
  }
  // Iterative Kosaraju avoids recursive call-stack limits. SCCs are geometric
  // blocks only: original account membership and directed edges are untouched.
  const maximum = (values, fallback = 0) => values.reduce((best, value) => Math.max(best, value), fallback);
  const memberEdges = (graph, members) => members.flatMap(i => graph.edgeOut[i]);
  function* partitionParts(input, graph, members) {
    const allowed = new Set(members), discovery = new Map(), low = new Map(), parent = new Map(), bridges = new Set();
    const pair = (a, b) => a < b ? `${a}|${b}` : `${b}|${a}`; let clock = 0, work = 0;
    for (const start of members) {
      if (discovery.has(start)) continue;
      discovery.set(start, ++clock); low.set(start, clock); const stack = [{ i: start, next: 0 }];
      while (stack.length) {
        const frame = stack[stack.length - 1];
        if (frame.next < graph.adj[frame.i].length) {
          const next = graph.adj[frame.i][frame.next++]; if (!allowed.has(next)) continue;
          if (!discovery.has(next)) { parent.set(next, frame.i); discovery.set(next, ++clock); low.set(next, clock); stack.push({ i: next, next: 0 }); }
          else if (parent.get(frame.i) !== next) low.set(frame.i, Math.min(low.get(frame.i), discovery.get(next)));
        } else {
          stack.pop(); const p = parent.get(frame.i);
          if (p !== undefined) { low.set(p, Math.min(low.get(p), low.get(frame.i))); if (low.get(frame.i) > discovery.get(p)) bridges.add(pair(p, frame.i)); }
        }
        if (++work % 128 === 0) yield;
      }
    }
    const seen = new Set(), rawGroups = [];
    for (const start of members) {
      if (seen.has(start)) continue;
      const queue = [start]; seen.add(start);
      for (let q = 0; q < queue.length; q++) for (const next of graph.adj[queue[q]]) {
        if (allowed.has(next) && !seen.has(next) && !bridges.has(pair(queue[q], next))) { seen.add(next); queue.push(next); }
        if (++work % 128 === 0) yield;
      }
      rawGroups.push(queue.sort(graph.byId));
    }
    // Bridge-separated dense blocks are meaningful geometric regions. Attach
    // tree tendrils to their nearest block; this is not a business grouping.
    let groups = rawGroups.filter(group => group.length > 1), owner = new Map();
    groups.forEach((group, id) => group.forEach(i => owner.set(i, id)));
    if (groups.length) {
      const queue = [...owner.keys()];
      for (let q = 0; q < queue.length; q++) for (const next of graph.adj[queue[q]]) if (allowed.has(next) && !owner.has(next)) { const id = owner.get(queue[q]); owner.set(next, id); groups[id].push(next); queue.push(next); }
    } else groups = [members.slice()];
    const bounded = [];
    for (const group of groups) {
      if (group.length <= 64) { bounded.push(group.sort(graph.byId)); continue; }
      const pending = new Set(group), sorted = group.slice().sort((a, b) => graph.adj[b].length - graph.adj[a].length || graph.byId(a, b));
      const traversal = [];
      for (const start of sorted) {
        if (!pending.has(start)) continue;
        const queue = [start]; pending.delete(start);
        for (let q = 0; q < queue.length; q++) {
          traversal.push(queue[q]);
          for (const next of graph.adj[queue[q]]) {
            if (pending.has(next)) { queue.push(next); pending.delete(next); }
            if (++work % 128 === 0) yield;
          }
        }
      }
      // Traverse the complete existing bridge/community group before cutting
      // it. Removing a hub at a chunk boundary must not strand each leaf in
      // its own region. Balanced batches also avoid a one-node final sliver.
      const count = Math.ceil(traversal.length / 48); let offset = 0;
      for (let index = 0; index < count; index++) {
        const size = Math.ceil((traversal.length - offset) / (count - index));
        bounded.push(traversal.slice(offset, offset + size).sort(graph.byId)); offset += size; yield;
      }
    }
    const parts = [];
    for (const group of bounded) {
      const ids = new Set(group.map(i => graph.source[i].id));
      const subset = { width: Math.max(380, Math.sqrt(group.length) * 130), height: Math.max(320, Math.sqrt(group.length) * 100),
        nodes: group.map(i => ({ ...graph.source[i], x: undefined, y: undefined })), edges: memberEdges(graph, group).filter(edge => ids.has(graph.source[edge.b].id)).map(edge => ({ source: graph.source[edge.a].id, target: graph.source[edge.b].id,
          labelWidth: edge.labelWidth, labelHeight: edge.labelHeight, fontSize: edge.singleLineHeight - 6 })) };
      const model = smallForceSimulation(subset);
      while (model.step()) yield;
      const points = new Map(model.result().nodes.map(node => [graph.index.get(node.id), { x: node.x, y: node.y }]));
      parts.push({ points, method: 'partition-local-force', details: { partitionReason: bridges.size ? 'bridge-blocks' : 'bounded-neighborhoods' } }); yield;
    }
    return parts;
  }
  // ---- Directed small graphs and hub neighbourhoods -------------------------
  // Both kernels below think left to right. The top-to-bottom reading is the
  // same computation on mirrored axes, so the two readings stay equivalent.
  // Text measured at another zoom differs in the last decimals. Whole sizes
  // keep a repeated layout identical instead of letting noise break ties.
  function wholePixels(graph) {
    const up = v => Math.ceil(v + .25);
    graph.dim.forEach(d => { d.width = up(d.width); d.height = up(d.height); d.offsetX = Math.round(d.offsetX * 2) / 2; d.offsetY = Math.round(d.offsetY * 2) / 2; });
    for (const edge of graph.edges) if (edge.labelWidth) { edge.labelWidth = up(edge.labelWidth); edge.labelHeight = up(edge.labelHeight); }
    return graph;
  }
  const mirrorPoint = p => ({ x: p.y, y: p.x });
  function mirrorGraph(graph) {
    const turned = new Map();
    const turn = edge => { let t = turned.get(edge); if (!t) turned.set(edge, t = { ...edge, labelWidth: edge.labelWidth ? edge.labelHeight : 0, labelHeight: edge.labelWidth || 13 }); return t; };
    return { ...graph, mirrored: true, dim: graph.dim.map(d => ({ width: d.height, height: d.width, offsetX: d.offsetY, offsetY: d.offsetX })),
      edges: graph.edges.map(turn), edgeOut: graph.edgeOut.map(list => list.map(turn)), edgeIncident: graph.edgeIncident.map(list => list.map(turn)) };
  }
  // Which end of a cycle reads first. Greedy source/sink peeling keeps most
  // payments pointing forward, and equal choices always fall to the lower ID.
  function* readingSequence(graph, members) {
    const inside = new Set(members), live = new Set(members), indegree = new Map(), outdegree = new Map();
    for (const i of members) { indegree.set(i, graph.inc[i].filter(j => inside.has(j)).length); outdegree.set(i, graph.out[i].filter(j => inside.has(j)).length); }
    const head = [], tail = [], ready = members.filter(i => !indegree.get(i) || !outdegree.get(i));
    const remove = i => {
      live.delete(i);
      for (const j of graph.out[i]) if (live.has(j)) { indegree.set(j, indegree.get(j) - 1); if (!indegree.get(j)) ready.push(j); }
      for (const j of graph.inc[i]) if (live.has(j)) { outdegree.set(j, outdegree.get(j) - 1); if (!outdegree.get(j)) ready.push(j); }
    };
    let work = 0;
    while (live.size) {
      for (let at = 0; at < ready.length; at++) {
        const i = ready[at]; if (!live.has(i)) continue;
        if (!indegree.get(i)) head.push(i); else tail.push(i);
        remove(i); if (++work % 256 === 0) yield;
      }
      ready.length = 0;
      let best, bestScore = -Infinity;
      for (const i of members) if (live.has(i)) { const score = outdegree.get(i) - indegree.get(i); if (score > bestScore) { best = i; bestScore = score; } }
      if (best !== undefined) { head.push(best); remove(best); }
      yield;
    }
    return new Map([...head, ...tail.reverse()].map((i, at) => [i, at]));
  }
  // Nearest positions to the wanted ones that keep the order and every gap.
  function spreadInOrder(wanted, gaps, weights) {
    const blocks = []; let shift = 0;
    for (let i = 0; i < wanted.length; i++) {
      if (i) shift += gaps[i];
      let block = { value: wanted[i] - shift, weight: weights[i], count: 1 };
      while (blocks.length && blocks[blocks.length - 1].value > block.value) {
        const last = blocks.pop(), weight = last.weight + block.weight;
        block = { value: (last.value * last.weight + block.value * block.weight) / weight, weight, count: last.count + block.count };
      }
      blocks.push(block);
    }
    const result = []; shift = 0;
    for (const block of blocks) for (let n = 0; n < block.count; n++) { if (result.length) shift += gaps[result.length]; result.push(block.value + shift); }
    return result;
  }
  // The space inside the canvas, seen in the direction being read. Cases too
  // large to be shown at once use one fixed shape.
  const shapeOf = graph => graph.window ? [Math.max(240, graph.window.width - 48), Math.max(240, graph.window.height - 48)] : graph.mirrored ? [720, 1200] : [1200, 720];
  // A closed loop is shown as one: out along the top, back along the bottom.
  function loopPart(graph, members) {
    if (members.length < 4 || members.some(i => graph.adj[i].length !== 2)) return null;
    const start = members[0], ahead = graph.out[start].find(i => i !== start) ?? graph.adj[start][0], ring = [start];
    for (let from = start, at = ahead; at !== start; [from, at] = [at, graph.adj[at].find(i => i !== from)]) ring.push(at);
    if (ring.length !== members.length) return null;
    // Money that splits and gathers again also has a closed outline, yet it
    // has a first payer. Only a round trip of payments is drawn as a loop.
    const pays = (from, to) => graph.out[from].includes(to), after = at => ring[(at + 1) % ring.length];
    if (!ring.every((i, at) => pays(i, after(at))) && !ring.every((i, at) => pays(after(at), i))) return null;
    let width = 0, height = 0, along = 0, across = 0, reachX = 0, reachY = 0;
    for (const i of members) { const d = graph.dim[i]; reachX = Math.max(reachX, d.width / 2 + Math.abs(d.offsetX)); reachY = Math.max(reachY, d.height / 2 + Math.abs(d.offsetY)); width = Math.max(width, d.width); height = Math.max(height, d.height);
      for (const e of graph.edgeOut[i]) { along = Math.max(along, e.labelWidth); across = Math.max(across, e.labelWidth ? e.labelHeight : 0); } }
    const n = ring.length, shape = shapeOf(graph), body = maximum(members.map(i => graph.source[i].size > 0 ? graph.source[i].size : 48));
    // Full names clear full amounts, or, where that would shrink the picture,
    // names and amounts share the direction names do not hang in.
    const roomy = [Math.max(width + 24, reachX * 2) + along + 20, Math.max(height + 20, reachY * 2) + across + 14];
    const close = graph.mirrored ? [roomy[0], Math.max(height + 20, reachY * 2, body + across + 14)] : [Math.max(width + 24, reachX * 2, body + along + 14), roomy[1]];
    let columns = 0, best = -1, [X, Y] = roomy;
    for (const [x, y] of [roomy, close]) for (let c = 2; c <= Math.ceil(n / 2); c++) { const side = Math.ceil((n - c * 2) / 2), zoom = Math.min(1.6, shape[0] / (c * x), shape[1] / ((side + 2) * y)); if (zoom > best * 1.02) { best = zoom; columns = c; X = x; Y = y; } }
    // The top takes one account more when the loop has an odd count.
    const rest = n - columns, right = Math.max(0, Math.ceil((n - columns * 2) / 2)), left = Math.max(0, Math.floor((n - columns * 2) / 2)), bottom = rest - right - left, rows = right + 1;
    const points = new Map(), put = (at, x, y) => { const d = graph.dim[ring[at]]; points.set(ring[at], { x: x * X - d.offsetX, y: y * Y - d.offsetY }); };
    for (let c = 0; c < columns; c++) put(c, c, 0);
    for (let k = 0; k < right; k++) put(columns + k, columns - 1 + .35, k + 1);
    for (let k = 0; k < bottom; k++) put(columns + right + k, bottom === 1 ? (columns - 1) / 2 : (columns - 1) * (1 - k / (bottom - 1)), rows);
    for (let k = 0; k < left; k++) put(n - 1 - k, -.35, (k + 1) * rows / (left + 1));
    return { points, method: 'closed-loop', details: { rankCount: columns, rowCount: rows + 1 } };
  }
  function* directedPart(graph, members) {
    const loop = loopPart(graph, members); if (loop) return loop;
    const inside = new Set(members), sequence = yield* readingSequence(graph, members);
    const links = [], linkOf = new Map();
    for (const a of members) for (const edge of graph.edgeOut[a]) {
      if (edge.a === edge.b || !inside.has(edge.b)) continue;
      const forward = sequence.get(edge.a) < sequence.get(edge.b), from = forward ? edge.a : edge.b, to = forward ? edge.b : edge.a, key = `${from}|${to}`;
      let link = linkOf.get(key);
      if (!link) { linkOf.set(key, link = { from, to, along: 0, across: 0 }); links.push(link); }
      link.along = Math.max(link.along, edge.labelWidth); link.across = Math.max(link.across, edge.labelWidth ? edge.labelHeight : 0);
    }
    // Equal layers keep this order, so it may not come from the input.
    links.sort((a, b) => graph.byId(a.from, b.from) || graph.byId(a.to, b.to));
    const next = new Map(members.map(i => [i, []])), prev = new Map(members.map(i => [i, []])), rank = new Map(members.map(i => [i, 0]));
    for (const link of links) { next.get(link.from).push(link.to); prev.get(link.to).push(link.from); }
    const ordered = [...members].sort((a, b) => sequence.get(a) - sequence.get(b));
    for (const i of ordered) for (const j of next.get(i)) rank.set(j, Math.max(rank.get(j), rank.get(i) + 1));
    // A payer that only enters halfway belongs beside its first payee.
    for (const i of [...ordered].reverse()) if (!prev.get(i).length && next.get(i).length) rank.set(i, Math.min(...next.get(i).map(j => rank.get(j))) - 1);
    const first = Math.min(...rank.values()), layers = [], cells = [];
    const cell = (item, layer) => { const c = { item, layer, up: [], down: [], y: 0, at: 0 }; cells.push(c); (layers[layer] ||= []).push(c); return c; };
    const cellOf = new Map(ordered.map(i => [i, cell(i, rank.get(i) - first)]));
    // Long relations hold a lane in every layer they cross, while affordable.
    const lanes = links.reduce((sum, link) => sum + rank.get(link.to) - rank.get(link.from) - 1, 0), keepLanes = lanes <= 4000;
    for (const link of links) {
      let from = cellOf.get(link.from); const to = cellOf.get(link.to);
      if (keepLanes) for (let layer = from.layer + 1; layer < to.layer; layer++) { const lane = cell(-1, layer); from.down.push(lane); lane.up.push(from); from = lane; }
      from.down.push(to); to.up.push(from);
    }
    yield;
    const number = () => { for (const layer of layers) layer.forEach((c, at) => { c.at = at; }); };
    const crossings = () => {
      let count = 0; number();
      for (let l = 0; l + 1 < layers.length; l++) {
        const tree = new Int32Array(layers[l + 1].length + 2); let total = 0;
        for (const c of layers[l]) {
          const targets = c.down.filter(d => d.layer === l + 1);
          for (const d of targets) { let seen = 0; for (let p = d.at + 1; p > 0; p -= p & -p) seen += tree[p]; count += total - seen; }
          for (const d of targets) { total++; for (let p = d.at + 1; p < tree.length; p += p & -p) tree[p]++; }
        }
      }
      return count;
    };
    const before = crossings(); let least = before, kept = layers.map(layer => layer.slice());
    for (let sweep = 0; sweep < 16 && least; sweep++) {
      const down = sweep % 2 === 0;
      for (let s = 1; s < layers.length; s++) {
        const layer = layers[down ? s : layers.length - 1 - s], score = new Map();
        for (const c of layer) { const near = down ? c.up : c.down; score.set(c, near.length ? near.reduce((sum, n) => sum + (n.at + .5) / layers[n.layer].length, 0) / near.length : (c.at + .5) / layer.length); }
        layer.sort((a, b) => score.get(a) - score.get(b) || a.at - b.at); layer.forEach((c, at) => { c.at = at; });
      }
      yield;
      const now = crossings(); if (now < least) { least = now; kept = layers.map(layer => layer.slice()); }
    }
    layers.forEach((_, l) => { layers[l] = kept[l]; }); number();
    const half = c => c.item < 0 ? 9 : graph.dim[c.item].height / 2;
    const breadth = layers.map(layer => maximum(layer.map(c => c.item < 0 ? 0 : graph.dim[c.item].width)));
    const gapAfter = layers.map(() => 56), between = layers.map(() => 0);
    for (const link of links) { const a = cellOf.get(link.from).layer; if (cellOf.get(link.to).layer === a + 1) { between[a] = Math.max(between[a], link.along); gapAfter[a] = Math.max(gapAfter[a], link.along + 28); } }
    // The amount rests halfway between the two bodies. Text drawn to one side
    // of a body therefore needs its reach twice before that middle is clear.
    const reach = (layer, sign) => maximum(layer.map(c => c.item < 0 ? 0 : graph.dim[c.item].width / 2 + sign * graph.dim[c.item].offsetX));
    const lean = layers.map(layer => maximum(layer.map(c => c.item < 0 ? 0 : graph.dim[c.item].offsetX), 0));
    for (let l = 0; l + 1 < layers.length; l++) {
      const amount = between[l];
      if (amount) gapAfter[l] = Math.max(gapAfter[l], 2 * Math.max(reach(layers[l], 1), reach(layers[l + 1], -1)) + amount + 12 - (breadth[l] + breadth[l + 1]) / 2 + lean[l + 1] - lean[l]);
    }
    // Names hang below the accounts, so left to right an amount only has to
    // clear the bodies. A canvas too small for the roomy spacing gives that
    // spare room up first, and no more of it than the picture needs.
    const [wideSpace, highSpace] = shapeOf(graph), sum = list => list.reduce((a, b) => a + b, 0), along = sum(breadth) + sum(gapAfter.slice(0, -1));
    const body = layer => maximum(layer.map(c => c.item < 0 ? 0 : (graph.source[c.item].size > 0 ? graph.source[c.item].size : 48) / 2));
    const floors = gapAfter.slice(0, -1).map((gap, l) => graph.mirrored ? gap : Math.min(gap, Math.max(34, between[l] ? body(layers[l]) + body(layers[l + 1]) + between[l] + 7.75 - (breadth[l] + breadth[l + 1]) / 2 + lean[l + 1] - lean[l] : 0)));
    const tightZoom = Math.min(1.6, wideSpace / (sum(breadth) + sum(floors)));
    // Amounts of siblings sit halfway to their shared account, where the
    // spokes are half as far apart. Short fans get room for that text.
    const labelAcross = maximum(links.map(link => link.across));
    const gaps = layers.map(layer => { const roomy = layer.filter(c => c.item >= 0).length <= 8;
      const apart = (c, at, text) => !at ? 0 : Math.max(half(c) + half(layer[at - 1]) + 20, roomy && c.item >= 0 && layer[at - 1].item >= 0 ? text : 0);
      const full = layer.map((c, at) => apart(c, at, labelAcross * 2 + 8)), close = layer.map((c, at) => apart(c, at, labelAcross + 8));
      const excess = sum(full) + (layer.length ? half(layer[0]) + half(layer[layer.length - 1]) : 0) - highSpace / tightZoom, spare = sum(full) - sum(close);
      const share = excess > 0 && spare > 0 ? Math.min(1, excess / spare) : 0; return full.map((gap, at) => gap - (gap - close[at]) * share); });
    layers.forEach((layer, l) => { let y = 0; layer.forEach((c, at) => { y += gaps[l][at]; c.y = y; }); for (const c of layer) c.y -= y / 2; });
    // A relation passing other accounts is drawn straight: its ends line up
    // with the free lane, not with the accounts it passes.
    const pull = c => c.item < 0 ? 4 : 1;
    for (let sweep = 0; sweep < 12; sweep++) {
      const both = sweep >= 8, down = sweep % 2 === 0;
      for (let s = 0; s < layers.length; s++) {
        const l = down ? s : layers.length - 1 - s, layer = layers[l], near = layer.map(c => both ? [...c.up, ...c.down] : down ? c.up : c.down);
        const placed = spreadInOrder(layer.map((c, at) => near[at].length ? near[at].reduce((sum, n) => sum + n.y * pull(n), 0) / near[at].reduce((sum, n) => sum + pull(n), 0) : c.y), gaps[l], near.map(n => n.length || .25));
        layer.forEach((c, at) => { c.y = placed[at]; });
      }
      yield;
    }
    const tall = maximum(layers.map(layer => maximum(layer.map(c => c.y + half(c)), 0) - Math.min(...layer.map(c => c.y - half(c)))), 1);
    const excess = along - wideSpace / Math.min(1.6, highSpace / tall), spare = along - sum(breadth) - sum(floors);
    if (excess > 0 && spare > 0) floors.forEach((gap, l) => { gapAfter[l] -= (gapAfter[l] - gap) * Math.min(1, excess / spare); });
    const xs = [0]; for (let l = 1; l < layers.length; l++) xs[l] = xs[l - 1] + (breadth[l - 1] + breadth[l]) / 2 + gapAfter[l - 1];
    const points = new Map();
    for (const c of cells) if (c.item >= 0) { const d = graph.dim[c.item]; points.set(c.item, { x: xs[c.layer] - d.offsetX, y: c.y - d.offsetY }); }
    let rows = 1;
    const tallest = maximum(layers.map(layer => layer.length));
    if (layers.length > 6 && tallest <= 3) {
      // A long thin chain turns back like a river instead of becoming a line
      // too wide to read. Each bend keeps consecutive accounts adjacent.
      const step = maximum(breadth) + maximum(gapAfter.slice(0, -1)), box = unionBounds([...points].map(([i, p]) => nodeBounds(p, graph.dim[i])));
      const height = box.maxY - box.minY, turn = height + Math.max(48, maximum(links.map(link => link.across)) * 2 + 20);
      const shape = shapeOf(graph), zoom = (w, h) => Math.min(1.6, shape[0] / w, shape[1] / h);
      let best = zoom(box.maxX - box.minX, height);
      for (let count = 2; count <= Math.ceil(layers.length / 3); count++) {
        const columns = Math.ceil(layers.length / count), score = zoom(columns * step, turn * count);
        if (score > best * (rows === 1 ? 1.35 : 1.02)) { best = score; rows = count; }
      }
      // A closed loop returns along its own edge when the turns come in pairs.
      if (rows > 1 && rows % 2 && links.some(link => cellOf.get(link.from).layer === 0 && cellOf.get(link.to).layer === layers.length - 1)) rows++;
      if (rows > 1) {
        const columns = Math.ceil(layers.length / rows);
        for (const c of cells) if (c.item >= 0) {
          const row = Math.floor(c.layer / columns), column = c.layer % columns, p = points.get(c.item);
          p.x = (row % 2 ? columns - 1 - column : column) * step - graph.dim[c.item].offsetX; p.y += row * turn;
        }
      }
    }
    return { points, method: 'directed-layers', details: { rankCount: layers.length, rowCount: rows, crossingBefore: before, crossingAfter: least } };
  }

  // Centers are geometric only: an account many others gather around. This is
  // never a business judgment about a main account or a group.
  function chooseCenters(graph, members) {
    const degree = i => graph.adj[i].length, mean = members.reduce((sum, i) => sum + degree(i), 0) / members.length;
    const order = [...members].sort((a, b) => degree(b) - degree(a) || graph.byId(a, b)), centers = new Set();
    for (const i of order) {
      if (degree(i) < 3) break;
      let leaves = 0, beside = false;
      for (const j of graph.adj[i]) { if (degree(j) === 1) leaves++; if (centers.has(j)) beside = true; }
      if (leaves >= 3 || !beside || degree(i) >= Math.max(8, mean * 4) || graph.source[i].isMain) centers.add(i);
    }
    if (!centers.size) centers.add(order[0]);
    return order.filter(i => centers.has(i));
  }
  // Positions on one ellipse whose neighbours never collide. Distances are in
  // cells, so a wide account label automatically widens the ring.
  // Slightly squared rings leave the same clearance on the diagonals as on the
  // axes, which packs rectangular labels closer than circles would.
  // A narrow canvas stretches them upwards by the same factor they lose in width.
  const ringPoint = (angle, r, stretch = 1) => { const c = Math.cos(angle), s = Math.sin(angle), k = r / Math.cbrt(Math.abs(c) ** 3 + Math.abs(s) ** 3); return { x: c * k / stretch, y: s * k * stretch }; };
  const RING_STEP = 1.24;
  function ringLengths(stretch) { const RING = [0];
    for (let a = 1; a <= 720; a++) { const p = ringPoint((a - 1) * Math.PI / 360, 1, stretch), q = ringPoint(a * Math.PI / 360, 1, stretch); RING[a] = RING[a - 1] + Math.max(Math.abs(p.x - q.x), Math.abs(p.y - q.y)); }
    return RING; }
  const ringCapacity = (RING, radius, open = 1) => Math.max(1, Math.floor(RING[720] * radius * open * .96));
  function ringAngles(RING, count, blocked, turn) {
    const open = []; let total = 0;
    for (let a = 0; a < 720; a++) {
      const angle = (a + .5) * Math.PI / 360;
      if (blocked.some(b => Math.abs(Math.atan2(Math.sin(angle - b.angle), Math.cos(angle - b.angle))) < b.half)) continue;
      const length = RING[a + 1] - RING[a]; open.push({ angle, from: total }); total += length;
    }
    const angles = [];
    // Relations all around leave no side free. The ring is then shared.
    if (!open.length) return blocked.length ? ringAngles(RING, count, [], turn) : angles;
    for (let n = 0, at = 0; n < count; n++) {
      const wanted = ((n + turn) / count) % 1 * total;
      if (at && open[at].from > wanted) at = 0;
      while (at + 1 < open.length && open[at + 1].from <= wanted) at++;
      angles.push(open[at].angle);
    }
    return angles;
  }
  // Rectangles around whole neighbourhoods, addressed by numeric cells.
  function regionIndex(size) {
    const cells = new Map(), key = (x, y) => (x + 1048576) * 2097152 + y + 1048576; let stamp = 0;
    const each = (box, visit) => { const x1 = Math.floor(box.maxX / size), y1 = Math.floor(box.maxY / size);
      for (let x = Math.floor(box.minX / size); x <= x1; x++) for (let y = Math.floor(box.minY / size); y <= y1; y++) visit(key(x, y)); };
    return { add(box, item) { const entry = { box, item, seen: 0 }; item.entry = entry; each(box, k => { const list = cells.get(k); if (list) list.push(entry); else cells.set(k, [entry]); }); },
      remove(item) { const entry = item.entry; item.entry = null; each(entry.box, k => { const list = cells.get(k); list.splice(list.indexOf(entry), 1); }); },
      query(box) { const found = [], mark = ++stamp; each(box, k => { for (const entry of cells.get(k) || []) if (entry.seen !== mark) { entry.seen = mark; if (intersects(box, entry.box)) found.push(entry.item); } }); return found; } };
  }
  const THROUGH = 2.5;
  function* gatheredPart(graph, members, tight = null) {
    const degree = i => graph.adj[i].length, centers = chooseCenters(graph, members), centerSet = new Set(centers);
    const items = [], itemOf = new Map(), parent = new Map(); let work = 0;
    for (const center of centers) { const item = { center, members: [], key: graph.source[center].id }; itemOf.set(center, item); items.push(item); }
    // An account next to several centers belongs between them, not to one.
    const queue = [...centers], shared = new Map(), order = new Map(centers.map((i, at) => [i, at]));
    for (const center of centers) for (const i of graph.adj[center]) {
      if (itemOf.has(i)) continue;
      const near = graph.adj[i].filter(j => centerSet.has(j)).sort((a, b) => order.get(a) - order.get(b));
      let item;
      if (near.length === 1) item = itemOf.get(center);
      else {
        const key = near.join('|'); item = shared.get(key);
        if (!item) { shared.set(key, item = { center: -1, members: [], key: graph.source[i].id, between: near }); items.push(item); }
      }
      itemOf.set(i, item); item.members.push(i); queue.push(i); if (++work % 256 === 0) yield;
    }
    for (let q = 0; q < queue.length; q++) for (const j of graph.adj[queue[q]]) if (!itemOf.has(j)) {
      const item = itemOf.get(queue[q]); itemOf.set(j, item); item.members.push(j); parent.set(j, queue[q]); queue.push(j); if (++work % 256 === 0) yield;
    }
    const cellSize = list => {
      let width = 0, height = 0, labelWidth = 0, labelHeight = 0;
      for (const i of list) { const d = graph.dim[i]; width = Math.max(width, d.width); height = Math.max(height, d.height);
        for (const e of graph.edgeOut[i]) if (e.labelWidth) { labelWidth = Math.max(labelWidth, e.labelWidth); labelHeight = Math.max(labelHeight, e.labelHeight); } }
      return { width, height, labelWidth, labelHeight };
    };
    const others = members.filter(i => !centerSet.has(i)), world = cellSize(others.length ? others : members), CW = world.width + 18, CH = world.height + 14;
    const [wide, high] = shapeOf(graph), stretch = tight?.stretched ? Math.max(1 / 1.5, Math.min(1.5, Math.sqrt(CW / CH * high / wide))) : 1, RING = ringLengths(stretch);
    items.forEach((item, at) => { item.at = at; item.near = new Map(); });
    for (const i of members) for (const j of graph.out[i]) {
      const a = itemOf.get(i), b = itemOf.get(j); if (!b || a === b) continue;
      const ab = a.near.get(b) || { weight: 0, flow: 0 }, ba = b.near.get(a) || { weight: 0, flow: 0 };
      ab.weight++; ab.flow++; ba.weight++; ba.flow--; a.near.set(b, ab); b.near.set(a, ba);
      if (++work % 256 === 0) yield;
    }
    for (const item of items) {
      if (item.center < 0) {
        const c = cellSize(item.members), n = item.members.length, few = n <= 12;
        item.cw = c.width + 20; item.ch = Math.max(c.height + 14, few ? c.labelHeight * 2 + 8 : 0);
        item.columns = n <= 7 ? 1 : Math.max(1, Math.round(Math.sqrt(n * item.ch / item.cw / 2.2))); item.rows = Math.ceil(n / item.columns);
        item.hw = item.columns * item.cw / 2 / CW; item.hh = item.rows * item.ch / 2 / CH; item.size = Math.max(item.hw, item.hh);
      } else {
        const direct = item.members.filter(i => !parent.has(i)), c = cellSize(item.members.length ? item.members : [item.center]), hub = graph.dim[item.center], few = direct.length <= 16;
        item.direct = direct; item.cw = Math.max(c.width + 18, few ? c.labelWidth * (tight ? .8 : 1.6) : 0); item.ch = c.height + 14;
        const weights = [...item.near].map(([other]) => other.center < 0 ? .13 : .05), total = weights.reduce((a, b) => a + b, 0);
        item.reserve = Math.min(.5, total); item.reserveScale = total ? item.reserve / total : 0;
        const least = tight ? Math.max((c.labelWidth + 60) / item.cw * stretch, (c.labelHeight + (c.height + hub.height) / 2 + 6) / item.ch / stretch, 1.3)
          : Math.max((c.labelWidth + (c.width + hub.width) / 2 + 16) / item.cw, (c.labelHeight * 2 + (c.height + hub.height) / 2 + 10) / item.ch, 1.3);
        let radius = least, rings = [];
        // The rings stay between R and 2R. The middle of every spoke then
        // falls in the clear band around the center, where amounts are read.
        if (direct.length) for (let first = null;; radius += .08) {
          let room = 0; rings = [];
          for (let r = radius; room < direct.length && (r === radius || r <= radius * 2 - .5); r += RING_STEP) { rings.push(r); room += ringCapacity(RING, r, 1 - item.reserve); }
          // One ring a little further out can be smaller than two.
          if (room >= direct.length && (!tight || rings.length === 1)) { if (first && rings[0] >= first[first.length - 1]) rings = first; break; }
          if (room >= direct.length) first ||= rings;
        }
        item.rings = rings;
        const outer = rings.length ? rings[rings.length - 1] : 0, tail = item.members.length - direct.length;
        const reach = tail ? Math.max(outer + RING_STEP, Math.sqrt(outer * outer + tail / 2)) : outer;
        item.radius = Math.max(.6, reach + .55); item.hw = Math.max(item.radius / stretch * item.cw, hub.width / 2 + 9) / CW; item.hh = Math.max(item.radius * stretch * item.ch, hub.height / 2 + 7) / CH; item.size = Math.max(item.hw, item.hh);
      }
      if (++work % 32 === 0) yield;
    }
    // Place the largest neighbourhood, then always the one most connected to
    // what is already drawn, at the nearest clear place beside its relations.
    const mx = Math.min(1.2, world.labelWidth / CW * (tight ? .3 : .7)) + .15, my = Math.min(1.2, world.labelHeight / CH) + .15;
    let grid, pull, waiting, placed, spread = 0;
    const boxOf = (item, x, y, wide = 0, high = 0) => ({ minX: x - item.hw - wide, maxX: x + item.hw + wide, minY: y - item.hh - high, maxY: y + item.hh + high });
    const clash = (item, x, y) => grid.query(boxOf(item, x, y, mx, my)).some(other => {
      const dx = Math.abs(x - other.x), dy = Math.abs(y - other.y);
      if (item.center >= 0 && other.center >= 0) return Math.hypot(dx / (item.hw + other.hw + mx), dy / (item.hh + other.hh + my)) < 1;
      const round = item.center >= 0 ? item : other.center >= 0 ? other : null, flat = round === item ? other : item;
      if (!round) return true;
      return Math.hypot(Math.max(0, dx - flat.hw) / (round.hw + mx), Math.max(0, dy - flat.hh) / (round.hh + my)) < 1;
    });
    const frame = { x: Math.sqrt(wide / high) * CW, y: Math.sqrt(high / wide) * CW };
    // Where nearly everything relates to everything no place is out of the way.
    // Counted, never timed, so one case always takes the same path.
    const between = items.reduce((sum, item) => sum + item.near.size, 0) / 2, tangled = between > Math.max(130, items.length * 1.2);
    const crowded = items.length > 400 || tangled, angles = crowded ? 12 : 24;
    // Every relation between two neighbourhoods, listed once for all searches.
    const links = [], passing = []; let passed = 0;
    if (items.length <= 80 && !tangled) for (const o of items) for (const b of o.near.keys()) if (b.at > o.at) { links.push([o, b]); passing.push({ a: null, b: null, minX: 0, maxX: 0, minY: 0, maxY: 0 }); }
    let sumX = 0, sumY = 0, area = 0;
    const settle = item => { grid.add(boxOf(item, item.x, item.y), item);
      const mass = item.hw * item.hh; sumX += item.x * mass; sumY += item.y * mass; area += mass; };
    const lift = item => { grid.remove(item); const mass = item.hw * item.hh; sumX -= item.x * mass; sumY -= item.y * mass; area -= mass; };
    const search = item => {
      const near = [...item.near].filter(([other]) => other.entry).sort((a, b) => b[1].weight - a[1].weight || compareId(a[0].key, b[0].key));
      const seeds = near.length ? near.slice(0, crowded ? 2 : 3) : [[placed.find(o => o.entry), { weight: 1, flow: 0 }]], heart = { x: sumX / area, y: sumY / area };
      const extent = boxOf(placed.find(o => o !== item), 0, 0);
      extent.minX = extent.minY = Infinity; extent.maxX = extent.maxY = -Infinity;
      for (const o of placed) if (o !== item) {
        extent.minX = Math.min(extent.minX, o.x - o.hw); extent.maxX = Math.max(extent.maxX, o.x + o.hw); extent.minY = Math.min(extent.minY, o.y - o.hh); extent.maxY = Math.max(extent.maxY, o.y + o.hh);
      }
      passed = 0;
      for (const [a, b] of links) if (a !== item && b !== item && a.entry && b.entry) { const line = passing[passed++]; line.a = a; line.b = b;
        line.minX = Math.min(a.x, b.x); line.maxX = Math.max(a.x, b.x); line.minY = Math.min(a.y, b.y); line.maxY = Math.max(a.y, b.y); }
      const measure = (x, y, limit = Infinity) => { let score = Math.hypot(x - heart.x, y - heart.y) * .6;
        // Fill the shape of the canvas instead of reaching out of it.
        score += spread * Math.max((Math.max(extent.maxX, x + item.hw) - Math.min(extent.minX, x - item.hw)) * CW / frame.x, (Math.max(extent.maxY, y + item.hh) - Math.min(extent.minY, y - item.hh)) * CH / frame.y);
        for (let n = 0; n < near.length && n < 12; n++) score += Math.hypot(x - near[n][0].x, y - near[n][0].y) * Math.min(4, 1 + Math.log2(near[n][1].weight));
        if (score >= limit) return score;
        // Keep out from under relations that already run past.
        const own = { minX: x - item.hw * .8, maxX: x + item.hw * .8, minY: y - item.hh * .8, maxY: y + item.hh * .8 };
        for (let n = 0; n < passed; n++) { const line = passing[n];
          if (line.minX <= own.maxX && line.maxX >= own.minX && line.minY <= own.maxY && line.maxY >= own.minY && segmentHitsBox(line.a, line.b, own) && (score += (item.size + 1) * THROUGH) >= limit) return score; }
        for (const [o, l] of near.slice(0, crowded ? 2 : 4)) {
          if (score >= limit) return score;
          const scale = item.size + o.size + 1, dx = x - o.x, dy = y - o.y, length = Math.hypot(dx, dy) || 1, flow = Math.sign(-l.flow);
          score += (1 - (item.center < 0 && !flow ? Math.abs(dx) : flow * dx) / length) * scale * .5;
          // A column of shared accounts is read from its sides. From above or
          // below, every relation would run over the whole column.
          const column = item.center < 0 ? item : o.center < 0 ? o : null;
          if (column?.rows > 1) score += Math.max(0, Math.abs(dy) / length - .5) * scale * Math.max(4, spread);
          const from = { x, y }, to = { x: o.x, y: o.y }, hits = crowded && length > 40 ? [] : grid.query({ minX: Math.min(x, o.x), maxX: Math.max(x, o.x), minY: Math.min(y, o.y), maxY: Math.max(y, o.y) });
          for (const b of hits) if (b !== o && segmentHitsBox(from, to, { minX: b.x - b.hw * .8, maxX: b.x + b.hw * .8, minY: b.y - b.hh * .8, maxY: b.y + b.hh * .8 })) score += scale * THROUGH;
          // Accounts two centers share stand in line between those centers.
          if (o.center < 0) for (const p of o.near.keys()) if (p !== item && p.entry) { const ox = p.x - o.x, oy = p.y - o.y; score += (1 + (ox * dx + oy * dy) / (length * (Math.hypot(ox, oy) || 1))) * scale * 1.2; }
        }
        return score; };
      let best = item.placed ? { x: item.x, y: item.y } : null, bestScore = best ? measure(best.x, best.y) - 1e-3 : Infinity;
      for (const [other] of seeds) for (let a = 0; a < angles; a++) {
        const angle = a * 2 * Math.PI / angles, ux = Math.cos(angle), uy = Math.sin(angle), w = item.hw + other.hw + mx, h = item.hh + other.hh + my;
        let reach = item.center >= 0 && other.center >= 0 ? 1 / Math.hypot(ux / w, uy / h) : 1 / Math.max(Math.abs(ux) / w, Math.abs(uy) / h), x, y, tries = 0;
        for (reach *= 1.0001; tries < 60; tries++, reach += Math.max(.35, Math.min(item.size, 3) * .3, reach * .06)) { x = other.x + ux * reach; y = other.y + uy * reach; if (!clash(item, x, y)) break; }
        if (tries === 60) continue;
        const score = measure(x, y, bestScore); if (score < bestScore - 1e-9) { bestScore = score; best = { x, y }; }
      }
      return best || { x: maximum(placed.map(o => o.x + o.hw)) + item.hw + mx, y: heart.y };
    };
    function* arrange(weight) {
      spread = weight; grid = regionIndex(6); pull = new Float64Array(items.length); waiting = new Set(items); placed = []; sumX = sumY = area = 0;
      for (const item of items) { item.placed = false; delete item.entry; }
      while (waiting.size) {
        let item = null;
        for (const candidate of waiting) if (!item || pull[candidate.at] > pull[item.at] || pull[candidate.at] === pull[item.at] && (candidate.size > item.size || candidate.size === item.size && compareId(candidate.key, item.key) < 0)) item = candidate;
        waiting.delete(item);
        Object.assign(item, placed.length ? search(item) : { x: 0, y: 0 }); item.placed = true; placed.push(item); settle(item);
        for (const [other, link] of item.near) if (waiting.has(other)) pull[other.at] += link.weight;
        yield;
      }
      // Early places were chosen before later relations were known. Look again.
      for (let round = 0; placed.length > 2 && placed.length <= 400 && round < (tangled ? 1 : placed.length <= 80 ? 4 : placed.length <= 150 ? 2 : 1); round++) {
        let moved = false;
        for (const item of [...placed].reverse()) { lift(item); const next = search(item); if (next.x !== item.x || next.y !== item.y) { Object.assign(item, next); moved = true; } settle(item); yield; }
        if (!moved) break;
      }
      const box = { minX: Infinity, maxX: -Infinity, minY: Infinity, maxY: -Infinity };
      for (const o of placed) { box.minX = Math.min(box.minX, o.x - o.hw); box.maxX = Math.max(box.maxX, o.x + o.hw); box.minY = Math.min(box.minY, o.y - o.hh); box.maxY = Math.max(box.maxY, o.y + o.hh); }
      return { places: items.map(o => ({ x: o.x, y: o.y })), order: placed, extent: Math.max((box.maxX - box.minX) * CW / frame.x, (box.maxY - box.minY) * CH / frame.y) };
    }
    // Relations alone would string neighbouring centers out in one line. Lean
    // towards the canvas shape only as far as it visibly enlarges the picture.
    let chosen = null;
    for (const weight of tight?.weight ? [tight.weight] : items.length < 4 ? (tight ? [1, 6] : [1]) : tangled || items.length > 150 ? [6] : items.length > 60 ? [4, 10] : [1, 3, 6, 12]) {
      const option = yield* arrange(weight);
      if (!chosen || option.extent * (tight ? 1 : 1.08) < chosen.extent) chosen = { ...option, weight };
    }
    placed = chosen.order; items.forEach((o, at) => Object.assign(o, chosen.places[at]));
    const points = new Map(), put = (i, x, y) => { const d = graph.dim[i]; points.set(i, { x: x - d.offsetX, y: y - d.offsetY }); };
    for (const item of placed) {
      const X = item.x * CW, Y = item.y * CH;
      if (item.center < 0) {
        const n = item.members.length;
        // Read down each column in the order the relations arrive.
        item.members.forEach((i, at) => { const column = Math.floor(at / item.rows), inColumn = Math.min(item.rows, n - column * item.rows);
          put(i, X + (column - (item.columns - 1) / 2) * item.cw, Y + (at % item.rows - (inColumn - 1) / 2) * item.ch); });
        continue;
      }
      put(item.center, X, Y); if (!item.members.length) continue;
      const toward = other => Math.atan2((other.y * CH - Y) / item.ch, (other.x * CW - X) / item.cw);
      const blocked = [...item.near.keys()].map(other => ({ angle: toward(other), half: Math.max(.05, (other.center < 0 ? .13 : .05) * item.reserveScale * Math.PI) }));
      const openShare = 1 - item.reserve, slots = []; let left = item.direct.length;
      let room = item.rings.reduce((sum, r) => sum + ringCapacity(RING, r, openShare), 0);
      item.rings.forEach((r, ring) => { const capacity = ringCapacity(RING, r, openShare), count = Math.min(capacity, Math.ceil(left * capacity / room)); left -= count; room -= capacity;
        for (const angle of ringAngles(RING, count, blocked, ring % 2 ? 0 : .5)) { const p = ringPoint(angle, r, stretch); slots.push({ r, ring, angle, x: Math.round(p.x * 1e6) / 1e6, y: Math.round(p.y * 1e6) / 1e6, free: true }); } });
      const side = i => { const pays = graph.out[i].includes(item.center), gets = graph.inc[i].includes(item.center); return pays === gets ? 0 : pays ? -1 : 1; };
      const cells = new Map(), cellKey = (x, y) => (x + 1048576) * 2097152 + y + 1048576, occupy = (x, y) => { const key = cellKey(Math.round(x), Math.round(y)), list = cells.get(key); if (list) list.push({ x, y }); else cells.set(key, [{ x, y }]); };
      const free = (x, y) => { for (let a = Math.round(x) - 1; a <= Math.round(x) + 1; a++) for (let b = Math.round(y) - 1; b <= Math.round(y) + 1; b++) { const list = cells.get(cellKey(a, b)); if (list) for (const p of list) if (Math.abs(p.x - x) < .999 && Math.abs(p.y - y) < .999) return false; } return true; };
      const at = new Map([[item.center, { x: 0, y: 0 }]]); occupy(0, 0);
      const take = (i, slot) => { slot.free = false; at.set(i, slot); occupy(slot.x, slot.y); put(i, X + slot.x * item.cw, Y + slot.y * item.ch); };
      const branches = new Set(item.members.filter(i => parent.has(i)).map(i => parent.get(i)));
      const outward = item.direct.map(i => ({ i, others: [...new Set(graph.adj[i].map(j => itemOf.get(j)).filter(o => o && o !== item))] })).filter(o => o.others.length);
      const plain = new Set(item.direct);
      for (const { i, others } of outward.length * slots.length > 4e6 ? [] : outward) {
        const x = others.reduce((s, o) => s + Math.cos(toward(o)), 0), y = others.reduce((s, o) => s + Math.sin(toward(o)), 0); let best = null, score = -Infinity;
        for (const slot of slots) if (slot.free) { const value = (slot.x * x + slot.y * y) / (Math.hypot(x, y) || 1); if (value > score) { score = value; best = slot; } }
        if (best) { take(i, best); plain.delete(i); }
      }
      // Payers gather on the incoming side and payees on the outgoing side.
      const rest = [...plain].sort((a, b) => side(a) - side(b) || graph.byId(a, b)), openSlots = slots.filter(slot => slot.free).sort((a, b) => a.x - b.x || a.y - b.y);
      for (let from = 0; from < rest.length;) {
        let to = from; while (to < rest.length && side(rest[to]) === side(rest[from])) to++;
        const group = rest.slice(from, to).sort((a, b) => branches.has(b) - branches.has(a) || graph.byId(a, b));
        const some = openSlots.slice(from, to).sort((a, b) => b.ring - a.ring || a.angle - b.angle);
        group.forEach((i, n) => take(i, some[n])); from = to;
      }
      const filled = new Map();
      for (const i of item.members) if (parent.has(i)) {
        const p = at.get(parent.get(i)), angle = Math.atan2(p.y, p.x), base = Math.hypot(p.x, p.y); let found = null;
        // Rings already filled on this side stay filled for the next account.
        const sector = `${Math.round(base * 2)}|${Math.round(angle * base / 4)}`;
        for (let out = filled.get(sector) || 0; !found; out++) { filled.set(sector, out); const r = base + 1.2 + out * .5;
          for (let n = 0; !found && n < Math.max(5, Math.min(40, r * 4)); n++) { const t = angle + (n % 2 ? 1 : -1) * Math.ceil(n / 2) * .5 / r, x = Math.cos(t) * r, y = Math.sin(t) * r; if (free(x, y)) found = { x, y }; } }
        at.set(i, found); occupy(found.x, found.y); put(i, X + found.x * item.cw, Y + found.y * item.ch); if (++work % 64 === 0) yield;
      }
      yield;
    }
    // Whatever the estimate missed is resolved against the measured boxes.
    const taken = geometryIndex(); let right = -Infinity;
    for (const item of placed) for (const i of item.center < 0 ? item.members : [item.center, ...item.members]) {
      const p = points.get(i), d = graph.dim[i], home = { ...p }; let box = nodeBounds(p, d, 5), found = !taken.query(box).length;
      for (let r = 1; !found && r <= 40; r++) for (let n = 0; !found && n < 12; n++) { p.x = home.x + Math.cos(n * Math.PI / 6) * r * 40; p.y = home.y + Math.sin(n * Math.PI / 6) * r * 24; box = nodeBounds(p, d, 5); found = !taken.query(box).length; }
      if (!found) { p.x = right + d.width; p.y = home.y; box = nodeBounds(p, d, 5); }
      taken.add(box); right = Math.max(right, box.maxX); if (++work % 256 === 0) yield;
    }
    return { points, method: 'gathered-centers', details: { centerIds: centers.map(i => graph.source[i].id), sharedGroups: shared.size }, effort: { between, weight: chosen.weight } };
  }
  // Every arrangement is judged by the size it reaches in the canvas it will be
  // shown in, along the direction it is read.
  function* readingPart(graph, members, options) {
    const flip = options.vertical, view = flip ? options.mirrored : graph;
    const turn = part => { if (flip) for (const [i, p] of part.points) part.points.set(i, mirrorPoint(p)); return { ...part, details: { ...part.details, direction: flip ? 'TB' : 'LR' } }; };
    if (options.layersOnly) return turn(yield* directedPart(view, members));
    // Layers keep the direction of payments readable. Gathering wins where the
    // case really is a few accounts, each surrounded by its own counterparties.
    if (members.length > 12 && members.some(i => graph.adj[i].length > 2)) {
      const centers = new Set(chooseCenters(graph, members)), own = new Map(), small = members.length <= 60;
      for (const i of members) if (!centers.has(i)) { const near = graph.adj[i].filter(j => centers.has(j)); if (near.length === 1) own.set(near[0], (own.get(near[0]) || 0) + 1); }
      const gathered = [...own.values()].reduce((sum, n) => sum + (n >= 4 ? n : 0), 0) / members.length >= .4;
      const zoom = part => { const box = unionBounds([...part.points].map(([i, p]) => nodeBounds(p, view.dim[i]))), [wide, high] = shapeOf(view); return Math.min(1.2, wide / (box.maxX - box.minX), high / (box.maxY - box.minY)); };
      // Amounts keep clear of names while the picture stays readable. Below
      // that, larger text is worth more than the clearance.
      const gather = function* () {
        const roomy = yield* gatheredPart(view, members); if (members.length > 400 || zoom(roomy) >= 1) return roomy;
        let best = roomy, most = zoom(roomy) * 1.1;
        // Counted, never timed: closely related centers get one more attempt with the balance already found.
        const { between, weight } = roomy.effort;
        for (const stretched of members.length > 150 || between > 30 ? [true] : [true, false]) { const tight = yield* gatheredPart(view, members, { stretched, weight: between > 30 ? weight : 0 }), size = zoom(tight); if (size > most) { best = tight; most = size; } }
        return best;
      };
      if (!small && (gathered || members.length > 3000)) return turn(yield* gather());
      const layers = yield* directedPart(view, members), layerZoom = zoom(layers);
      // Past sixty accounts only a sparse case, such as a deep tree, gains by it.
      const sparse = () => members.length <= 400 && members.reduce((sum, i) => sum + graph.adj[i].length, 0) / 2 <= members.length * 1.1;
      if (layerZoom < .6 && (small || sparse())) { const round = yield* gather(); if (zoom(round) > layerZoom * (small ? 1.1 : 1.5)) return turn(round); }
      return turn(layers);
    }
    return turn(yield* directedPart(view, members));
  }

  // A case with thousands of accounts still reads as centers and their own
  // counterparties when most accounts belong to one. Bound the number of
  // neighbourhoods so the same case always takes the same path.
  function* gatheredOverview(input, limit) {
    const graph = wholePixels(graphModel(input)), degree = i => graph.adj[i].length, centers = new Set(chooseCenters(graph, graph.order)), own = new Map(), groups = new Set();
    if (centers.size > limit) return null;
    for (const i of graph.order) if (!centers.has(i) && degree(i)) {
      const near = graph.adj[i].filter(j => centers.has(j));
      if (near.length === 1) own.set(near[0], (own.get(near[0]) || 0) + 1); else if (near.length) groups.add(near.join('|'));
    }
    const gathered = [...own.values()].reduce((sum, n) => sum + (n >= 4 ? n : 0), 0);
    if (gathered < graph.order.length * .4 || centers.size + groups.size > limit) return null;
    const vertical = input.direction === 'TB', view = vertical ? mirrorGraph(graph) : graph, parts = [];
    for (const members of graph.components) {
      const part = members.length > 12 ? yield* gatheredPart(view, members) : yield* directedPart(view, members);
      if (vertical) for (const [i, p] of part.points) part.points.set(i, mirrorPoint(p));
      parts.push(part); yield;
    }
    return yield* positionedPack(input, graph, parts, 'gathered-overview');
  }
  // Very large automatic overviews need useful positions before the first
  // paint. Keep each DFS branch contiguous, then bisect the available grid
  // along its longer physical dimension. Only the balanced grid recurses.
  function largeOverview(input) {
    const nodes = input.nodes;
    if (input.kind !== 'auto' || nodes.length < 8000) return null;
    // Assign dense ordinals in stable ID order. Only the ordinals and
    // offsets are integers. Account IDs and all geometry stay lossless.
    const index = new Map();
    let width = 0, height = 0, amountWidth = 0, amountHeight = 0;
    for (const node of nodes) {
      index.set(node.id, 0);
      const size = dimensions(node);
      width = Math.max(width, size.width + 2 * Math.abs(size.offsetX));
      height = Math.max(height, size.height + 2 * Math.abs(size.offsetY));
    }
    const ids = [...index.keys()].sort(compareId);
    for (let i = 0; i < ids.length; i++) index.set(ids[i], i);
    const count = ids.length, offsets = new Uint32Array(count + 1), indegree = new Uint32Array(count);
    const edges = input.edges || [];
    for (const edge of edges) {
      const a = index.get(edge.source), b = index.get(edge.target);
      if (a === undefined || b === undefined) continue;
      if (a !== b) { offsets[a+1]++; offsets[b+1]++; indegree[b]++; }
      if (Number.isFinite(edge.labelWidth)) amountWidth = Math.max(amountWidth, edge.labelWidth);
      if (Number.isFinite(edge.labelHeight)) amountHeight = Math.max(amountHeight, edge.labelHeight);
    }
    // A compressed sparse row holds both directions for the layout walk.
    // Retain repeated neighbours and the directed in-degree tie breaker.
    for (let i=1;i<=count;i++) offsets[i]+=offsets[i-1];
    const neighbors = new Uint32Array(offsets[count]), write = offsets.slice(0,count);
    for (const edge of edges) {
      const a = index.get(edge.source), b = index.get(edge.target);
      if (a === undefined || b === undefined || a === b) continue;
      neighbors[write[a]++] = b;
      neighbors[write[b]++] = a;
    }
    const degree = i => offsets[i+1]-offsets[i];
    const roots = Array.from({length:count}, (_,i)=>i);
    roots.sort((a,b)=>indegree[a]-indegree[b] || degree(b)-degree(a) || a-b);
    const ordered = new Uint32Array(count), visited = new Uint8Array(count), stack = [];
    let componentCount = 0, cursor = 0;
    for (const start of roots) {
      if (visited[start]) continue;
      componentCount++;
      stack.push(start);
      while (stack.length) {
        const id = stack.pop();
        if (visited[id]) continue;
        visited[id] = 1;
        ordered[cursor++] = id;
        if (degree(id)>1) neighbors.subarray(offsets[id],offsets[id+1]).sort();
        for (let i=offsets[id+1]-1;i>=offsets[id];i--) if (!visited[neighbors[i]]) stack.push(neighbors[i]);
      }
    }
    const dx = Math.max(220, width + Math.min(220, amountWidth) + 26);
    const dy = Math.max(150, height + Math.min(110, amountHeight) + 40);
    const aspect = Math.max(.55, Math.min(2, (input.width || 900) / (input.height || 600)));
    const cols = Math.max(1, Math.ceil(Math.sqrt(ordered.length * aspect * dy / dx)));
    const rows = Math.ceil(ordered.length / cols);
    const result = [], points = new Array(count);
    function place(x, y, w, h) {
      if (result.length === ordered.length) return;
      if (w === 1 && h === 1) {
        const slot = ordered[result.length], id = ids[slot];
        const point = { id, x:(x + .5 + (y % 2) * .18) * dx, y:(y + .5 + (x % 2) * .14) * dy };
        points[slot]=point;
        result.push(point);
      } else if (h === 1 || w > 1 && w * dx >= h * dy) {
        const n = Math.floor(w / 2);
        place(x, y, n, h);
        place(x + n, y, w - n, h);
      } else {
        const n = Math.floor(h / 2);
        place(x, y, w, n);
        place(x, y + n, w, h - n);
      }
    }
    place(0, 0, cols, rows);
    // Move a branch point toward its children only when the sum of
    // affected edge lengths falls and the longest local edge does not grow.
    const length = (p,q) => Math.sqrt((p.x-q.x)**2 + (p.y-q.y)**2);
    for (const id of ordered) {
      // Chains keep their order. Bounding both degrees prevents quadratic
      // scans of a hub and its leaves.
      if (degree(id)<3 || degree(id)>12) continue;
      const adjacent=neighbors.subarray(offsets[id],offsets[id+1]);
      const a=points[id];
      let best=null, gain=0;
      for (const peer of adjacent) {
        if (degree(peer)>12) continue;
        const others=neighbors.subarray(offsets[peer],offsets[peer+1]);
        const b=points[peer];
        let delta=0, oldMax=0, newMax=0;
        for (const neighbor of adjacent) if (neighbor!==peer) {
          const p=points[neighbor], was=length(a,p), next=length(b,p);
          delta+=was-next; oldMax=Math.max(oldMax,was); newMax=Math.max(newMax,next);
        }
        for (const neighbor of others) if (neighbor!==id) {
          const p=points[neighbor], was=length(b,p), next=length(a,p);
          delta+=was-next; oldMax=Math.max(oldMax,was); newMax=Math.max(newMax,next);
        }
        if (newMax<=oldMax && delta>gain+1e-6) { gain=delta; best=b; }
      }
      if (best) {
        [a.x,best.x]=[best.x,a.x];
        [a.y,best.y]=[best.y,a.y];
      }
    }
    return { nodes:result, interactions:input.edges?.length || 0,
      layout:{ method:'neighborhood-grid', componentCount, columns:cols, rows } };
  }

  // An amount always stands in the middle of its own relation, so in a small
  // case only the places of the accounts can keep it readable. Starting from
  // the arrangement already found, move accounts a little until no amount lies
  // under a body, a name or another amount, then take back the room not needed.
  // Work is counted, never timed: the same case always ends the same way. The
  // limit is that of the whole canvas, so many small groups cost no more than one.
  const SMALL_ACCOUNTS = 14, SMALL_RELATIONS = 36, BEND = .16;
  function* clearAmounts(graph, part, members, { vertical, straight }) {
    const { min, max, abs, log, imul, sqrt: root } = Math, n = members.length, at = new Map(members.map((i, k) => [i, k]));
    if (n < 2 || !graph.window) return part;
    const drawn = new Map(); for (const i of members) for (const e of graph.edgeOut[i]) if (e.a !== e.b) {
      const key = `${at.get(e.a)}|${at.get(e.b)}`; let line = drawn.get(key); if (!line) drawn.set(key, line = { a: at.get(e.a), b: at.get(e.b), w: 0, h: 0 });
      if (e.labelWidth) { line.w = max(line.w, e.labelWidth / 2); line.h = max(line.h, e.labelHeight / 2); }
    }
    const lines = [...drawn.values()];
    if (!lines.some(l => l.w)) return part;
    lines.sort((p, q) => p.a - q.a || p.b - q.b);
    const m = lines.length; for (const l of lines) l.beside = straight && drawn.has(`${l.b}|${l.a}`);
    const half = members.map(i => Math.ceil(graph.source[i].size > 0 ? graph.source[i].size : 48) / 2), dim = members.map(i => graph.dim[i]);
    // Sides of each account around its own point: the body, then its name.
    const west = dim.map((d, k) => min(d.offsetX - d.width / 2, -half[k])), east = dim.map((d, k) => max(d.offsetX + d.width / 2, half[k]));
    const north = dim.map((d, k) => min(d.offsetY - d.height / 2, -half[k])), south = dim.map((d, k) => max(d.offsetY + d.height / 2, half[k]));
    const under = members.map(i => max(0, graph.source[i].gapWorld || 0));
    const X = new Float64Array(n), Y = new Float64Array(n), LX = new Float64Array(m), LY = new Float64Array(m), PX = new Float64Array(m * 7), PY = new Float64Array(m * 7);
    members.forEach((i, k) => { const p = part.points.get(i); X[k] = p.x; Y[k] = p.y; });
    const homeX = X.slice(), homeY = Y.slice(), [wide, high] = shapeOf(graph), PAD = 3;
    // Payments keep reading forward: linked accounts of different steps stay in order.
    const along = vertical ? homeY : homeX, order = [];
    for (const l of lines) { const from = along[l.a] < along[l.b] ? l.a : l.b, to = from === l.a ? l.b : l.a, least = half[from] + half[to] + 24; if (along[to] - along[from] >= least && !order.some(o => o[0] === from && o[1] === to)) order.push([from, to, least]); }
    let covered = 0, zoom = 1, work = 0, allowed = .12, extent = null;
    const measure = () => {
      work++; covered = 0; const now = vertical ? Y : X; let cost = 0;
      for (const [a, b, least] of order) if (now[b] - now[a] < least) return Infinity;
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (let k = 0; k < n; k++) {
        minX = min(minX, X[k] + west[k]); maxX = max(maxX, X[k] + east[k]); minY = min(minY, Y[k] + north[k]); maxY = max(maxY, Y[k] + south[k]);
        for (let j = 0; j < k; j++) if (X[k] + west[k] < X[j] + east[j] + 12 && X[j] + west[j] < X[k] + east[k] + 12 && Y[k] + north[k] < Y[j] + south[j] + 12 && Y[j] + north[j] < Y[k] + south[k] + 12) return Infinity;
        cost += (abs(X[k] - homeX[k]) + abs(Y[k] - homeY[k])) * .0012;
      }
      for (let e = 0; e < m; e++) {
        const l = lines[e], ax = X[l.a], ay = Y[l.a], bx = X[l.b], by = Y[l.b], dx = bx - ax, dy = by - ay, span = root(dx * dx + dy * dy) || 1;
        const cx = (ax + bx) / 2 - (straight ? 0 : dy * BEND), cy = (ay + by) / 2 + (straight ? 0 : dx * BEND);
        // The line starts at the outline of each body, facing its bend.
        const ra = half[l.a] / (root((cx - ax) ** 2 + (cy - ay) ** 2) || 1), rb = half[l.b] / (root((cx - bx) ** 2 + (cy - by) ** 2) || 1);
        const sx = ax + (cx - ax) * ra, sy = ay + (cy - ay) * ra, tx = bx + (cx - bx) * rb, ty = by + (cy - by) * rb;
        LX[e] = (sx + tx) / 4 + cx / 2; LY[e] = (sy + ty) / 4 + cy / 2;
        if (l.beside) { const nx = -dy / span, ny = dx / span, out = 11 + abs(nx) * l.w + abs(ny) * l.h; LX[e] += nx * out; LY[e] += ny * out; }
        for (let q = 0; q < 7; q++) { const t = (q + 1) / 8, u = 1 - t; PX[e * 7 + q] = u * u * sx + 2 * u * t * cx + t * t * tx; PY[e * 7 + q] = u * u * sy + 2 * u * t * cy + t * t * ty; }
        if (l.w) { minX = min(minX, LX[e] - l.w); maxX = max(maxX, LX[e] + l.w); minY = min(minY, LY[e] - l.h); maxY = max(maxY, LY[e] + l.h); }
      }
      const hide = (x, y, w, h, x0, x1, y0, y1) => {
        const ox = min(x + w, x1) - max(x - w, x0) + PAD, oy = min(y + h, y1) - max(y - h, y0) + PAD;
        if (ox <= 0 || oy <= 0) return; if (ox > PAD && oy > PAD && (ox - PAD) * (oy - PAD) > allowed * 4 * w * h) covered++; cost += 6 + 14 * min(1, ox * oy / (4 * w * h));
      };
      for (let e = 0; e < m; e++) {
        const l = lines[e];
        for (let k = 0; k < n; k++) {
          if (l.w) { hide(LX[e], LY[e], l.w, l.h, X[k] - half[k], X[k] + half[k], Y[k] - half[k], Y[k] + half[k]);
            if (south[k] > half[k] + 1) hide(LX[e], LY[e], l.w, l.h, X[k] + west[k], X[k] + east[k], Y[k] + half[k] + under[k], Y[k] + south[k]); }
          // A line that runs through a third account looks like its own relation.
          if (k !== l.a && k !== l.b) { let hits = 0; for (let q = e * 7; q < e * 7 + 7; q++) if (abs(PX[q] - X[k]) < half[k] + 4 && abs(PY[q] - Y[k]) < half[k] + 4) hits++; if (hits) cost += 3; }
        }
        if (l.w) for (let f = 0; f < e; f++) if (lines[f].w) hide(LX[e], LY[e], l.w, l.h, LX[f] - lines[f].w, LX[f] + lines[f].w, LY[f] - lines[f].h, LY[f] + lines[f].h);
      }
      extent = { minX, maxX, minY, maxY }; zoom = min(1.6, wide / (maxX - minX), high / (maxY - minY));
      return cost - 9 * log(zoom);
    };
    // A corner that touches a name does not cost a straight row its shape.
    let best = measure(); const asFound = extent ? { ...part, extent } : part;
    if (!covered || n > SMALL_ACCOUNTS) return asFound;
    allowed = .06; measure();
    let bestCovered = covered, bestZoom = zoom; const startCovered = covered, budget = 24000;
    let keepX = X.slice(), keepY = Y.slice(), current = best;
    const tryMove = change => { const x = X.slice(), y = Y.slice(); change(); const cost = measure(); if (cost < current - 1e-9) { current = cost; return true; } X.set(x); Y.set(y); return false; };
    const stretch = (fx, fy) => () => { let mx = 0, my = 0; for (let k = 0; k < n; k++) { mx += X[k] / n; my += Y[k] / n; } for (let k = 0; k < n; k++) { X[k] = mx + (X[k] - mx) * fx; Y[k] = my + (Y[k] - my) * fy; } };
    const STEPS = [96, 48, 24, 12, 6], AIM = [[0, 1], [0, -1], [1, 0], [-1, 0], [.7, .7], [-.7, .7], [.7, -.7], [-.7, -.7]];
    function* settle(limit) {
      for (let moved = true, round = 0; moved && work < limit && round < 14; round++) {
        moved = false;
        for (const [fx, fy] of [[1.15, 1], [1, 1.15], [1.15, 1.15], [.9, 1], [1, .9], [.96, .96]]) if (tryMove(stretch(fx, fy))) moved = true;
        for (const step of STEPS) for (let k = 0; k < n && work < limit; k++) for (const [ux, uy] of AIM) if (tryMove(() => { X[k] += ux * step; Y[k] += uy * step; })) moved = true;
        for (let k = 1; k < n && work < limit; k++) for (let j = 0; j < k; j++) if (tryMove(() => { const x = X[k], y = Y[k]; X[k] = X[j]; Y[k] = Y[j]; X[j] = x; Y[j] = y; })) moved = true;
        yield;
      }
    }
    // Fixed numbers, so every run of one case shakes the picture alike.
    let seed = 20261224; const random = () => (seed = (imul(seed, 1103515245) + 12345) & 0x7fffffff) / 0x7fffffff;
    const keep = () => { if (current < best - 1e-9) { best = current; measure(); bestCovered = covered; bestZoom = zoom; keepX = X.slice(); keepY = Y.slice(); } };
    yield* settle(budget); keep();
    for (let shake = 1, idle = 0; work < budget && (bestCovered || bestZoom < 1.2 && idle < 10); shake++) {
      X.set(keepX); Y.set(keepY); const reach = 40 + 30 * (shake % 4);
      if (shake % 3 === 0) stretch(1.2, 1.2)();
      for (let k = 0; k < n; k++) if (random() < .5) { X[k] += (random() - .5) * 2 * reach; Y[k] += (random() - .5) * 2 * reach; }
      current = measure(); if (current === Infinity) current = 1e9; yield* settle(budget); const was = best; if (current < 1e9) keep(); idle = best < was - .3 ? 0 : idle + 1;
    }
    if (bestCovered >= startCovered) return asFound;
    // Accounts that nearly line up are lined up, unless an amount needs the step.
    X.set(keepX); Y.set(keepY); measure();
    for (const axis of [X, Y]) for (const near of [12, 30, 54]) for (let k = 1; k < n; k++) for (let j = 0; j < k; j++) {
      const gap = abs(axis[k] - axis[j]); if (gap < .5 || gap > near) continue;
      const was = axis.slice(), level = axis[j], from = axis[k];
      // Accounts already level with either one keep in line with it.
      for (const to of [level, from]) { const other = to === level ? from : level;
        for (let i = 0; i < n; i++) if (abs(was[i] - other) < .5) axis[i] = to;
        const cost = measure(); if (covered <= bestCovered && zoom >= bestZoom * .97 && cost < best + 2) break; axis.set(was); }
    }
    const points = new Map(part.points); members.forEach((i, k) => { X[k] = Math.round(X[k]); Y[k] = Math.round(Y[k]); points.set(i, { x: X[k], y: Y[k] }); }); measure();
    return { ...part, points, extent, details: { ...part.details, coveredAmounts: bestCovered } };
  }

  function* adaptivePositions(input) {
    const many = input.kind === 'auto' && input.nodes.length >= 8000;
    if (many) { const gathered = yield* gatheredOverview(input, 6000); return gathered || largeOverview(input); }
    let graph = graphModel(input); const parts = []; yield;
    if (input.kind !== 'partition') graph = { ...wholePixels(graph), window: { width: input.width || 900, height: input.height || 600 } };
    const vertical = input.direction === 'TB', reading = { vertical, mirrored: vertical ? { ...mirrorGraph(graph), mirrored: true, window: graph.window && { width: graph.window.height, height: graph.window.width } } : null, layersOnly: input.kind === 'dagre' };
    const small = new Set(graph.edges.map(e => `${e.a}|${e.b}`)).size <= SMALL_RELATIONS;
    for (const members of graph.components) {
      if (input.kind === 'partition') parts.push(...yield* partitionParts(input, graph, members));
      else { const part = yield* readingPart(graph, members, reading); parts.push(small ? yield* clearAmounts(graph, part, members, { vertical, straight: input.straight === true }) : part); }
      yield;
    }
    return yield* positionedPack(input, graph, parts, input.kind === 'dagre' ? 'flow-layered' : input.kind);
  }
  // Spatial hash stores complete label/body boxes. Long segments use overflow
  // storage instead of allocating an unbounded number of grid cells.
  function geometryIndex(cellSize = 160) {
    const cells = new Map(), overflow = [], entries = [];
    function keys(box) {
      const x0 = Math.floor(box.minX / cellSize), x1 = Math.floor(box.maxX / cellSize), y0 = Math.floor(box.minY / cellSize), y1 = Math.floor(box.maxY / cellSize);
      // Finite world coordinates can still exceed the integer precision of a
      // cell index: x++ would stop advancing. Use the bounded overflow scan.
      if (![x0, x1, y0, y1].every(Number.isSafeInteger) || (x1 - x0 + 1) * (y1 - y0 + 1) > 256) return null;
      const result = []; for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) result.push(`${x},${y}`); return result;
    }
    return { add(box, extra = {}) {
      const entry = { box, ...extra }, id = entries.push(entry) - 1, occupied = keys(box);
      if (!occupied) overflow.push(id); else for (const key of occupied) { if (!cells.has(key)) cells.set(key, []); cells.get(key).push(id); }
    }, query(box) {
      const occupied = keys(box); if (!occupied) return entries.filter(entry => intersects(box, entry.box));
      const ids = new Set(overflow); for (const key of occupied) for (const id of cells.get(key) || []) ids.add(id);
      return [...ids].map(id => entries[id]).filter(entry => intersects(box, entry.box));
    } };
  }
  function segmentHitsBox(a, b, box) {
    if (a.x < box.minX && b.x < box.minX || a.x > box.maxX && b.x > box.maxX || a.y < box.minY && b.y < box.minY || a.y > box.maxY && b.y > box.maxY) return false;
    let lo = 0, hi = 1; const dx = b.x - a.x, dy = b.y - a.y;
    for (let side = 0; side < 4; side++) {
      const p = side === 0 ? -dx : side === 1 ? dx : side === 2 ? -dy : dy, q = side === 0 ? a.x - box.minX : side === 1 ? box.maxX - a.x : side === 2 ? a.y - box.minY : box.maxY - a.y;
      if (Math.abs(p) < 1e-12) { if (q < 0) return false; continue; }
      const t = q / p; if (p < 0) lo = Math.max(lo, t); else hi = Math.min(hi, t); if (lo > hi) return false;
    }
    return true;
  }
  function segmentCrosses(a, b, c, d) {
    const cross = (p, q, r) => (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x);
    return cross(a, b, c) * cross(a, b, d) < -1e-7 && cross(c, d, a) * cross(c, d, b) < -1e-7;
  }
  // Places the accounts added to a small graph one by one. Accounts that are
  // already there never move; the amounts of all relations keep to the middle
  // of their lines, so only the new accounts can make room for them.
  function amountPlacement(graph, input, positions, occupied, order, gap) {
    const { abs, max, min, sqrt } = Math, vertical = input.direction === 'TB', straight = input.straight === true;
    const radius = i => (graph.source[i].size > 0 ? graph.source[i].size : 48) / 2, drawn = new Map(), pays = new Set(graph.edges.map(e => `${e.a}|${e.b}`));
    for (const e of graph.edges) if (e.a !== e.b) {
      const key = `${e.a}|${e.b}`, line = drawn.get(key) || { a: e.a, b: e.b, w: 0, h: 0 };
      line.w = max(line.w, e.labelWidth || 0); line.h = max(line.h, e.labelHeight || 0); drawn.set(key, line);
    }
    const lines = [...drawn.values()], pairs = new Set(lines.map(l => l.a < l.b ? `${l.a}|${l.b}` : `${l.b}|${l.a}`));
    const tree = pairs.size === lines.length && pairs.size === graph.source.length - graph.components.length;
    const touching = i => lines.filter(l => l.a === i || l.b === i);
    // Where the line and its amount will be: the canvas draws a bend of BEND
    // on arcs and lifts the amount of a level line above it in a plain tree.
    const trace = (line, p, q) => {
      const dx = q.x - p.x, dy = q.y - p.y, span = sqrt(dx * dx + dy * dy) || 1, bend = straight ? 0 : BEND;
      const cx = (p.x + q.x) / 2 - dy * bend, cy = (p.y + q.y) / 2 + dx * bend, ra = radius(line.a) / span, rb = radius(line.b) / span;
      const sx = p.x + (cx - p.x) * min(.9, 2 * ra), sy = p.y + (cy - p.y) * min(.9, 2 * ra), tx = q.x + (cx - q.x) * min(.9, 2 * rb), ty = q.y + (cy - q.y) * min(.9, 2 * rb);
      let mx = (sx + tx) / 4 + cx / 2, my = (sy + ty) / 4 + cy / 2;
      if (straight && pays.has(`${line.b}|${line.a}`)) { const nx = -dy / span, ny = dx / span, out = 11 + abs(nx) * line.w / 2 + abs(ny) * line.h / 2; mx += nx * out; my += ny * out; }
      const level = tree && abs(dy) <= abs(dx) * .18, sure = tree && abs(dy) <= abs(dx) * .1, points = [];
      for (let k = 0; k <= 12; k++) { const t = k / 12, u = 1 - t; points.push({ x: u * u * sx + 2 * u * t * cx + t * t * tx, y: u * u * sy + 2 * u * t * cy + t * t * ty }); }
      return { points, box: line.w ? { minX: mx - line.w / 2 - 5, maxX: mx + line.w / 2 + 5, minY: my - line.h * (level ? 1 : .5) - (level ? 8 : 4), maxY: my + (sure ? 0 : line.h / 2 + 4) } : null };
    };
    const routes = [], bodies = geometryIndex(), near = (box, point) => point.x > box.minX && point.x < box.maxX && point.y > box.minY && point.y < box.maxY;
    const crossed = (one, other) => { for (let a = 1; a < one.length; a++) for (let b = 1; b < other.length; b++) if (segmentCrosses(one[a - 1], one[a], other[b - 1], other[b])) return true; return false; };
    // A line that is on the canvas runs as it is drawn, also where the user bent it.
    const real = new Map();
    for (const { source, target, points } of input.obstacles || []) {
      const a = graph.index.get(source), b = graph.index.get(target);
      if (a === undefined || b === undefined || !(points?.length > 1) || !points.every(p => Number.isFinite(p?.x) && Number.isFinite(p?.y))) continue;
      const path = [points[0]];
      for (let k = 1; k < points.length; k++) {
        const p = points[k - 1], q = points[k], parts = min(64, Math.ceil(sqrt((q.x - p.x) ** 2 + (q.y - p.y) ** 2) / 32) || 1);
        for (let t = 1; t <= parts; t++) path.push({ x: p.x + (q.x - p.x) * t / parts, y: p.y + (q.y - p.y) * t / parts });
      }
      real.set(`${a}|${b}`, path);
    }
    const existing = line => {
      const route = trace(line, positions.get(line.a), positions.get(line.b)), points = real.get(`${line.a}|${line.b}`); if (!points) return route;
      const p = points[Math.floor((points.length - 1) / 2)], q = points[Math.ceil((points.length - 1) / 2)], was = route.points[6], dx = (p.x + q.x) / 2 - was.x, dy = (p.y + q.y) / 2 - was.y;
      return { points, box: route.box && { minX: route.box.minX + dx, maxX: route.box.maxX + dx, minY: route.box.minY + dy, maxY: route.box.maxY + dy } };
    };
    const keep = (line, route) => { routes.push({ line, points: route.points }); if (route.box) occupied.add(route.box); };
    for (const line of lines) if (positions.has(line.a) && positions.has(line.b)) keep(line, existing(line));
    for (const i of positions.keys()) bodies.add(nodeBounds(positions.get(i), graph.dim[i], 2), { i });
    // New accounts that hang on one and the same account share its height.
    const place = i => { const from = graph.adj[i].filter(j => positions.has(j)), payer = from.filter(j => pays.has(`${j}|${i}`)); return { from: payer.length ? payer : from, sign: payer.length ? 1 : -1 }; };
    const groups = new Map(); for (const i of order) { const { from, sign } = place(i); if (from.length === 1) { const key = `${from[0]}|${sign}`; if (!groups.has(key)) groups.set(key, []); groups.get(key).push(i); } }
    const along = vertical ? 'y' : 'x', across = vertical ? 'x' : 'y';
    return i => {
      const { from, sign } = place(i); if (!from.length) return null;
      const dim = graph.dim[i], links = touching(i).filter(l => positions.has(l.a === i ? l.b : l.a)), base = {};
      for (const axis of ['x', 'y']) base[axis] = from.reduce((sum, j) => sum + positions.get(j)[axis] / from.length, 0);
      const front = from.reduce((best, j) => sign * positions.get(j)[along] > sign * best ? positions.get(j)[along] : best, base[along]);
      // An amount next to a name starts beyond it, on lines that climb or fall too.
      const step = links.reduce((best, l) => { const j = l.a === i ? l.b : l.a, other = graph.dim[j]; return max(best, vertical ? l.h + other.height + radius(i) + 48 : max(l.w + other.width + 64, (dim.width + other.width) / 2 + gap)); }, 150);
      // Amounts sit halfway, where neighbouring lines are half as far apart.
      const pitch = max((vertical ? dim.width : dim.height) + gap, ...links.map(l => 2 * ((vertical ? l.w : l.h) + 12)));
      if (from.length === 1 && !groups.has(`${from[0]}|${sign}`)) groups.set(`${from[0]}|${sign}`, order.filter(k => !positions.has(k) && graph.adj[k].includes(from[0]) && place(k).from.length === 1 && place(k).sign === sign));
      const peers = from.length === 1 ? groups.get(`${from[0]}|${sign}`) : [i], level = base[across] + (max(0, peers.indexOf(i)) - (peers.length - 1) / 2) * pitch;
      let best = null, bestCost = Infinity;
      for (const side of [sign, -sign]) for (const reach of [1, 1.35, 1.8, 2.5]) for (let k = 0; k <= 64; k++) {
        const shift = (k % 2 ? 1 : -1) * Math.ceil(k / 2) * pitch / 4, point = { [along]: (side === sign ? front : base[along]) + side * step * reach, [across]: level + shift };
        let cost = (reach - 1) * step + abs(shift) + (side === sign ? 0 : step * 3); if (cost >= bestCost) continue;
        const box = nodeBounds(point, dim, gap / 2); if (occupied.query(box).length) continue;
        cost += routes.filter(route => route.points.some(p => near(box, p))).length * step * 2;
        const own = links.map(line => ({ line, ...trace(line, line.a === i ? point : positions.get(line.a), line.b === i ? point : positions.get(line.b)) }));
        own.forEach((route, at) => {
          if (route.box) cost += (occupied.query(route.box).length + (intersects(route.box, nodeBounds(point, dim, 2)) ? 1 : 0) + own.slice(0, at).filter(o => o.box && intersects(o.box, route.box)).length) * step * 20;
          const hit = new Set(); for (const p of route.points) for (const entry of bodies.query({ minX: p.x - 1, maxX: p.x + 1, minY: p.y - 1, maxY: p.y + 1 })) if (entry.i !== route.line.a && entry.i !== route.line.b) hit.add(entry.i);
          cost += hit.size * step * 2;
          for (const other of routes) if (other.line.a !== route.line.a && other.line.a !== route.line.b && other.line.b !== route.line.a && other.line.b !== route.line.b && crossed(route.points, other.points)) cost += step * 2;
        });
        if (cost < bestCost - 1e-7) { best = { point, own }; bestCost = cost; }
      }
      if (!best) return null;
      occupied.add(nodeBounds(best.point, dim, gap / 2)); bodies.add(nodeBounds(best.point, dim, 2), { i });
      for (const route of best.own) keep(route.line, route);
      return best.point;
    };
  }
  function* incrementalPositions(input) {
    const graph = graphModel(input, input.externalOnly === true), positions = new Map(), occupied = geometryIndex(), segments = geometryIndex(), fixed = [];
    const gap = Math.max(18, Number.isFinite(input.gap) ? input.gap : 24); let work = 0, interactions = 0;
    for (const i of graph.order) if (graph.source[i].fixed === true && Number.isFinite(graph.source[i].x) && Number.isFinite(graph.source[i].y)) {
      const point = { x: graph.source[i].x, y: graph.source[i].y }; positions.set(i, point); fixed.push(i); if (!input.externalOnly) occupied.add(nodeBounds(point, graph.dim[i], gap / 2));
      if (++work % 128 === 0) yield;
    }
    if (!fixed.length) return yield* adaptivePositions({ ...input, kind: 'auto' });
    const oldBounds = unionBounds(fixed.map(i => nodeBounds(positions.get(i), graph.dim[i]))), center = { x: (oldBounds.minX + oldBounds.maxX) / 2, y: (oldBounds.minY + oldBounds.maxY) / 2 };
    let allBounds = { ...oldBounds };
    const addSegment = (a, b) => { if (!input.externalOnly && [a?.x, a?.y, b?.x, b?.y].every(Number.isFinite)) segments.add({ minX: Math.min(a.x, b.x) - 10, minY: Math.min(a.y, b.y) - 10, maxX: Math.max(a.x, b.x) + 10, maxY: Math.max(a.y, b.y) + 10 }, { a, b }); };
    for (const edge of graph.edges) { if (positions.has(edge.a) && positions.has(edge.b)) addSegment(positions.get(edge.a), positions.get(edge.b)); if (++work % 128 === 0) yield; }
    for (const obstacle of input.obstacles || []) {
      const box = obstacle?.bounds;
      if (box && [box.minX, box.minY, box.maxX, box.maxY].every(Number.isFinite)) { if (!input.externalOnly) occupied.add(box); allBounds = unionBounds([allBounds, box]); }
      const points = obstacle?.points || [];
      for (let p = 1; p < points.length; p++) { if (![points[p - 1]?.x, points[p - 1]?.y, points[p]?.x, points[p]?.y].every(Number.isFinite)) continue; addSegment(points[p - 1], points[p]); allBounds = unionBounds([allBounds, { minX: Math.min(points[p - 1].x, points[p].x), maxX: Math.max(points[p - 1].x, points[p].x), minY: Math.min(points[p - 1].y, points[p].y), maxY: Math.max(points[p - 1].y, points[p].y) }]); }
      if (++work % 128 === 0) yield;
    }
    // Existing bounds are protected as a whole once the graph has a core. This
    // conservative rule keeps new labels out of dense crossing regions; it may
    // use more world space instead of disturbing the user's old mental map.
    const protectedCore = fixed.length >= 3 ? oldBounds : null;
    const pending = new Set(graph.order.filter(i => !positions.has(i))), order = [], queued = new Set(), queue = [];
    const anchor = graph.index.get(input.anchorId);
    const starts = [...pending].filter(i => graph.adj[i].some(j => positions.has(j))).sort((a, b) => {
      const aa = anchor !== undefined && graph.adj[a].includes(anchor) ? 1 : 0, bb = anchor !== undefined && graph.adj[b].includes(anchor) ? 1 : 0;
      return bb - aa || graph.byId(a, b);
    });
    for (const start of [...starts, ...graph.order]) {
      if (!pending.has(start) || queued.has(start)) continue;
      queue.push(start); queued.add(start);
      for (let q = 0; q < queue.length; q++) { const i = queue[q]; order.push(i); for (const next of graph.adj[i]) if (pending.has(next) && !queued.has(next)) { queued.add(next); queue.push(next); } }
      queue.length = 0; yield;
    }
    if (input.externalOnly === true) {
      let area = 0, maxWidth = 0;
      for (const i of order) { const dim = graph.dim[i]; area += (dim.width + gap) * (dim.height + gap); maxWidth = Math.max(maxWidth, dim.width); }
      const aspect = Math.min(2, Math.max(0.55, (input.width || 900) / (input.height || 600)));
      const laneWidth = Math.max(maxWidth, 380, Math.sqrt(area * aspect)), left = allBounds.maxX + gap * 2;
      let x = 0, y = allBounds.minY, rowHeight = 0;
      for (const i of order) {
        const dim = graph.dim[i];
        if (x > 0 && x + dim.width > laneWidth) { x = 0; y += rowHeight + gap; rowHeight = 0; }
        positions.set(i, { x: left + x + dim.width / 2 - dim.offsetX, y: y + dim.height / 2 - dim.offsetY });
        x += dim.width + gap; rowHeight = Math.max(rowHeight, dim.height); interactions++; yield;
      }
      return { nodes: graph.source.map((node, i) => ({ id: node.id, ...positions.get(i) })), interactions,
        layout: { method: 'incremental', quality: 'external-lanes', fixedCount: fixed.length, addedCount: order.length, outsideCount: order.length, protectedBounds: oldBounds } };
    }
    // A small picture is read by its amounts: an added account goes on in the
    // direction of its payments, clear of every amount that is or will be drawn.
    const beside = graph.source.length <= 120 && new Set(graph.edges.map(e => `${e.a}|${e.b}`)).size <= SMALL_RELATIONS && graph.edges.some(e => e.labelWidth > 0)
      ? amountPlacement(graph, input, positions, occupied, order, gap) : null;
    let outsideCount = 0, disconnectedCount = 0;
    for (const i of order) {
      const clear = beside?.(i);
      if (clear) {
        positions.set(i, clear); const box = nodeBounds(clear, graph.dim[i], gap / 2); allBounds = unionBounds([allBounds, box]);
        for (const j of graph.adj[i]) if (positions.has(j)) addSegment(clear, positions.get(j));
        if (!intersects(nodeBounds(clear, graph.dim[i]), oldBounds)) outsideCount++;
        yield; continue;
      }
      const dim = graph.dim[i], neighbors = graph.adj[i].filter(j => positions.has(j)), halfW = dim.width / 2 + Math.abs(dim.offsetX), halfH = dim.height / 2 + Math.abs(dim.offsetY);
      let anchorPoint;
      if (neighbors.length) anchorPoint = neighbors.reduce((sum, j) => ({ x: sum.x + positions.get(j).x / neighbors.length, y: sum.y + positions.get(j).y / neighbors.length }), { x: 0, y: 0 });
      else { anchorPoint = { x: allBounds.maxX + halfW + gap + 80, y: allBounds.minY + halfH }; disconnectedCount++; }
      const baseAngle = Math.atan2(anchorPoint.y - center.y, anchorPoint.x - center.x), angles = Array.from({ length: 24 }, (_, p) => baseAngle + (p % 2 ? -1 : 1) * Math.ceil(p / 2) * Math.PI / 12);
      let desired = Math.max(150, dim.width + gap + 32);
      for (const edge of graph.edgeIncident[i]) if ((edge.a === i && positions.has(edge.b)) || (edge.b === i && positions.has(edge.a))) desired = Math.max(desired, edge.labelWidth + dim.width / 2 + graph.dim[edge.a === i ? edge.b : edge.a].width / 2 + 36);
      const candidates = [];
      for (let ring = 1; ring <= 4; ring++) for (const angle of angles) candidates.push({ x: anchorPoint.x + Math.cos(angle) * desired * ring, y: anchorPoint.y + Math.sin(angle) * desired * ring });
      for (const b of [oldBounds, allBounds]) candidates.push({ x: b.maxX + halfW + gap, y: anchorPoint.y }, { x: b.minX - halfW - gap, y: anchorPoint.y }, { x: anchorPoint.x, y: b.maxY + halfH + gap }, { x: anchorPoint.x, y: b.minY - halfH - gap });
      let best = null, bestScore = Infinity;
      for (const point of candidates) {
        const box = nodeBounds(point, dim, gap / 2); interactions++;
        if (protectedCore && intersects(box, protectedCore) || occupied.query(box).length) continue;
        const nearby = segments.query(box); if (nearby.some(segment => segmentHitsBox(segment.a, segment.b, box))) continue;
        let score = Math.hypot(point.x - anchorPoint.x, point.y - anchorPoint.y), crossings = 0;
        for (const j of neighbors) {
          const neighbor = positions.get(j), pathBox = { minX: Math.min(point.x, neighbor.x) - 1, maxX: Math.max(point.x, neighbor.x) + 1, minY: Math.min(point.y, neighbor.y) - 1, maxY: Math.max(point.y, neighbor.y) + 1 };
          for (const segment of segments.query(pathBox)) if (segmentCrosses(point, neighbor, segment.a, segment.b)) crossings++;
        }
        score += crossings * desired * 6;
        const outward = Math.cos(Math.atan2(point.y - anchorPoint.y, point.x - anchorPoint.x) - baseAngle); score += (1 - outward) * desired * 0.22;
        if (score < bestScore - 1e-7) { best = point; bestScore = score; }
        if (++work % 32 === 0) yield;
      }
      if (!best) {
        // Guaranteed external lane beyond every known node/label/path extent.
        best = { x: allBounds.maxX + halfW + gap + 40, y: allBounds.minY + halfH + gap };
      }
      positions.set(i, best); for (const j of neighbors) addSegment(best, positions.get(j)); const box = nodeBounds(best, dim, gap / 2); occupied.add(box); allBounds = unionBounds([allBounds, box]);
      if (!intersects(nodeBounds(best, dim), oldBounds)) outsideCount++;
      yield;
    }
    return { nodes: graph.source.map((node, i) => ({ id: node.id, ...positions.get(i) })), interactions,
      layout: { method: 'incremental', quality: 'scored-sectors', fixedCount: fixed.length, addedCount: order.length, outsideCount, disconnectedCount, protectedBounds: oldBounds } };
  }
  // Accounts that come back to the canvas with the place they had. ``nodes``: every account with a place, with
  // ``returning`` on those that come back. One whose place is free, or fixed by the user, keeps it; the others get the
  // nearest free place. ``reserved``: centres of fixed accounts that are off the canvas for now. Gives only the accounts
  // that move: the rest of the picture stays as it is. More than ``most`` of them come without a place: they are for
  // placeIncremental to put down together, as accounts new to the canvas.
  function returnPlaces(input = {}) {
    const gap = 24, touch = 6, most = 32, taken = geometryIndex(), boxes = [], moved = [];
    const usable = node => Number.isFinite(node?.x) && Number.isFinite(node?.y);
    const take = box => { taken.add(box); boxes.push(box); };
    const back = [];
    for (const node of input.nodes || []) if (usable(node)) {
      if (node.returning === true && node.fixed !== true) back.push(node); else take(nodeBounds(node, dimensions(node)));
    }
    // The size of a reserved account is not known here. Its middle keeps others from staying, its full width from coming.
    const reserved = (input.reserved || []).filter(usable);
    const middle = geometryIndex();
    for (const { x, y } of reserved) middle.add({ minX: x - 48, maxX: x + 48, minY: y - 20, maxY: y + 45 });
    // Names that only touch were left so by the user or by a layout.
    back.sort((a, b) => compareId(a.id, b.id));
    const left = back.filter(node => {
      const box = nodeBounds(node, dimensions(node));
      const inner = nodeBounds(node, dimensions(node), -touch);
      if (taken.query(inner).length || middle.query(inner).length) return true;
      take(box); return false;
    });
    if (left.length > most) return left.map(node => ({ id: node.id }));
    for (const { x, y } of reserved) take({ minX: x - 100, maxX: x + 100, minY: y - 30, maxY: y + 110 });
    // An amount covers no account, yet an account that moves anyway is not put on one.
    if (left.length) for (const box of input.amounts || []) if (box && [box.minX, box.minY, box.maxX, box.maxY].every(Number.isFinite)) take(box);
    for (const node of left) {
      const dim = dimensions(node), free = point => !taken.query(nodeBounds(point, dim, gap - 1e-6)).length;
      const own = nodeBounds(node, dim), halfW = dim.width / 2, halfH = dim.height / 2;
      const away = box => Math.max(box.minX - own.maxX, own.minX - box.maxX, box.minY - own.maxY, own.minY - box.maxY);
      const near = boxes.map(box => ({ box, away: away(box) })).sort((a, b) => a.away - b.away);
      let best = null;
      // The nearest free place touches, at the gap, the sides of what is in the way.
      for (let count = 24; !best && count <= 96; count *= 2) {
        const some = near.slice(0, count).map(entry => entry.box), points = [];
        const xs = [node.x], ys = [node.y];
        for (const box of some) {
          xs.push(box.minX - gap - halfW - dim.offsetX, box.maxX + gap + halfW - dim.offsetX);
          ys.push(box.minY - gap - halfH - dim.offsetY, box.maxY + gap + halfH - dim.offsetY);
        }
        for (const x of new Set(xs)) for (const y of new Set(ys)) points.push({ x, y, d: (x - node.x) ** 2 + (y - node.y) ** 2 });
        best = points.sort((a, b) => a.d - b.d || a.x - b.x || a.y - b.y).find(free) || null;
        if (count >= near.length) break;
      }
      if (!best) {
        const all = unionBounds(boxes);
        const sides = [{ x: all.minX - gap - halfW - dim.offsetX, y: node.y }, { x: all.maxX + gap + halfW - dim.offsetX, y: node.y },
          { x: node.x, y: all.minY - gap - halfH - dim.offsetY }, { x: node.x, y: all.maxY + gap + halfH - dim.offsetY }];
        best = sides.sort((a, b) => Math.hypot(a.x - node.x, a.y - node.y) - Math.hypot(b.x - node.x, b.y - node.y))[0];
      }
      const point = { x: best.x, y: best.y };
      take(nodeBounds(point, dim)); moved.push({ id: node.id, ...point });
    }
    return moved;
  }
  function generatorSimulation(iterator) {
    let result = null, steps = 0;
    return { step() { if (result) return false; steps++; const next = iterator.next(); if (!next.done) return true; result = { ...next.value, iterations: steps }; return false; },
      result: () => result || { nodes: [], iterations: steps, interactions: 0 } };
  }
  function placeIncremental(input = {}) { const model = generatorSimulation(incrementalPositions(input)); while (model.step()) { /* bounded caller-owned batch */ } return model.result(); }

  function unconstrainedSimulation(input) {
    if (input.kind === 'incremental') return generatorSimulation(incrementalPositions(input));
    if (['dagre', 'partition', 'auto'].includes(input.kind)) return generatorSimulation(adaptivePositions(input));
    if (input.kind === 'structural') return structuralSimulation(input);
    if (input.kind !== 'dagre' && input.nodes.length <= 80) return smallForceSimulation(input);
    return largeForceSimulation(input);
  }
  function* anchoredPositions(input, result) {
    const source=new Map(input.nodes.map(node=>[node.id,node])), positions=new Map(result.nodes.map(node=>[node.id,{...node}]));
    const fixed=input.nodes.filter(node=>node.fixed===true&&Number.isFinite(node.x)&&Number.isFinite(node.y)).sort((a,b)=>compareId(a.id,b.id));
    if(!fixed.length)return result;
    // Translate the candidate around the analyst's anchors, then resolve free
    // footprints around those exact positions. Anchors are never a business role.
    const dx=fixed.reduce((sum,node)=>sum+(node.x-positions.get(node.id).x)/fixed.length,0);
    const dy=fixed.reduce((sum,node)=>sum+(node.y-positions.get(node.id).y)/fixed.length,0);
    for(const point of positions.values()){point.x+=dx;point.y+=dy;}
    const fixedIds=new Set(fixed.map(node=>node.id)),occupied=geometryIndex(),gap=18;
    let all=null,work=0;
    const occupy=(point,node)=>{const box=nodeBounds(point,dimensions(node),gap/2);occupied.add(box);all=all?unionBounds([all,box]):box;};
    for(const node of fixed){const point=positions.get(node.id);point.x=node.x;point.y=node.y;occupy(point,node);}
    for(const point of [...positions.values()].filter(point=>!fixedIds.has(point.id)).sort((a,b)=>compareId(a.id,b.id))) {
      const node=source.get(point.id),d=dimensions(node),origin={x:point.x,y:point.y},candidates=[origin],seen=new Set();let chosen=null;
      for(let tries=0;candidates.length&&tries<24;tries++) {
        candidates.sort((a,b)=>(a.x-origin.x)**2+(a.y-origin.y)**2-(b.x-origin.x)**2-(b.y-origin.y)**2||a.x-b.x||a.y-b.y);
        const next=candidates.shift(),key=`${next.x},${next.y}`;if(seen.has(key))continue;seen.add(key);
        const hits=occupied.query(nodeBounds(next,d,gap/2));
        if(!hits.length){chosen=next;break;}
        for(const {box}of hits.slice(0,8))candidates.push(
          {x:box.minX-d.width/2-gap/2-d.offsetX,y:next.y},{x:box.maxX+d.width/2+gap/2-d.offsetX,y:next.y},
          {x:next.x,y:box.minY-d.height/2-gap/2-d.offsetY},{x:next.x,y:box.maxY+d.height/2+gap/2-d.offsetY});
      }
      if(!chosen)chosen={x:all.maxX+d.width/2+gap/2-d.offsetX,y:origin.y};
      point.x=chosen.x;point.y=chosen.y;occupy(point,node);if(++work%32===0)yield;
    }
    return {...result,nodes:result.nodes.map(node=>positions.get(node.id)),layout:{...(result.layout||{}),pinnedCount:fixed.length}};
  }
  function simulation(input) {
    const model=unconstrainedSimulation(input);
    if(input.kind==='incremental'||!input.nodes.some(node=>node.fixed===true&&Number.isFinite(node.x)&&Number.isFinite(node.y)))return model;
    let done=false,repair=null,result=null;
    return {step(){
      if(result)return false;
      if(!done){if(model.step())return true;done=true;repair=anchoredPositions(input,model.result());}
      const next=repair.next();if(!next.done)return true;result=next.value;return false;
    },result:()=>result||model.result()};
  }
  function largeForceSimulation(input) {
    const width = Math.max(180, input.width || 900), height = Math.max(180, input.height || 600);
    const source = input.nodes || [], order = source.map(node => node.id), sorted = [...source].sort((a, b) => compareId(a.id, b.id));
    const dim = sorted.map(dimensions), nodes = sorted.map(node => ({ id: node.id, ...seed(node.id, width, height),
      ...(Number.isFinite(node.x) && Number.isFinite(node.y) ? { x: node.x, y: node.y } : {}) }));
    const index = new Map();
    nodes.forEach((node, i) => { if (typeof node.id !== 'string' || index.has(node.id)) throw new Error('layout requires unique string node IDs'); index.set(node.id, i); });
    const k = Math.sqrt(width * height / Math.max(1, nodes.length)) * 0.62, k2 = k * k, gap = 18;
    const edges = (input.edges || []).map(edge => {
      const a = index.get(edge.source), b = index.get(edge.target);
      if (a === undefined || b === undefined || a === b) return null;
      const labelWidth = Number.isFinite(edge.labelWidth) && edge.labelWidth > 0 ? edge.labelWidth : 0;
      const orderLength = Math.max(k, labelWidth + dim[a].width / 2 + dim[b].width / 2 + 24);
      return { a, b, orderLength, length: Math.max(orderLength, multilineRestLength(edge, dim[a], dim[b])) };
    }).filter(Boolean).sort((a, b) => a.a - b.a || a.b - b.b || a.orderLength - b.orderLength || a.length - b.length);
    const iterations = nodes.length > 1000 ? 70 : 110;
    let iteration = 0, interactions = 0, separator = null, separated = false;
    // Resolve residual collisions against already accepted complete body/text
    // footprints. Search is bounded per node; the nearest exterior side is a
    // guaranteed free fallback, rather than an unbounded pairwise relaxation.
    function* separate() {
      const occupied = geometryIndex(), maximumQueries = 24;
      let all = null, work = 0;
      for (let i = 0; i < nodes.length; i++) {
        const point = nodes[i], d = dim[i], origin = { x: point.x, y: point.y }, candidates = [origin];
        const queued = new Set([`${origin.x},${origin.y}`]);
        const enqueue = candidate => { const key = `${candidate.x},${candidate.y}`; if (!queued.has(key)) { queued.add(key); candidates.push(candidate); } };
        let chosen = null;
        for (let query = 0; candidates.length && query < maximumQueries; query++) {
          candidates.sort((a, b) => (a.x - origin.x) ** 2 + (a.y - origin.y) ** 2 - (b.x - origin.x) ** 2 - (b.y - origin.y) ** 2 || a.x - b.x || a.y - b.y);
          const candidate = candidates.shift(), hits = occupied.query(nodeBounds(candidate, d, gap / 2)); interactions++;
          if (!hits.length) { chosen = candidate; break; }
          // A few nearby boundaries suffice for local repair. Overflow/crowded
          // cells cannot turn this into the cubic small-graph candidate scan.
          for (const { box } of hits.slice(0, 8)) for (const next of [
            { x: box.minX - d.width / 2 - gap / 2 - d.offsetX, y: candidate.y },
            { x: box.maxX + d.width / 2 + gap / 2 - d.offsetX, y: candidate.y },
            { x: candidate.x, y: box.minY - d.height / 2 - gap / 2 - d.offsetY },
            { x: candidate.x, y: box.maxY + d.height / 2 + gap / 2 - d.offsetY }]) enqueue(next);
          if (++work % 32 === 0) yield;
        }
        if (!chosen) {
          const exterior = [
            { x: all.minX - d.width / 2 - gap / 2 - d.offsetX, y: origin.y },
            { x: all.maxX + d.width / 2 + gap / 2 - d.offsetX, y: origin.y },
            { x: origin.x, y: all.minY - d.height / 2 - gap / 2 - d.offsetY },
            { x: origin.x, y: all.maxY + d.height / 2 + gap / 2 - d.offsetY }];
          exterior.sort((a, b) => (a.x - origin.x) ** 2 + (a.y - origin.y) ** 2 - (b.x - origin.x) ** 2 - (b.y - origin.y) ** 2 || a.x - b.x || a.y - b.y);
          chosen = exterior[0];
        }
        point.x = chosen.x; point.y = chosen.y;
        const box = nodeBounds(point, d, gap / 2); occupied.add(box); all = all ? unionBounds([all, box]) : box;
        if (++work % 32 === 0) yield;
      }
    }
    function step() {
      if (iteration >= iterations || nodes.length < 2) {
        if (separated) return false;
        if (!separator) separator = separate();
        const next = separator.next(); separated = next.done; return !separated;
      }
      const n = nodes.length;
      // Keep at most 13x13 occupied cells even when the world grows beyond the
      // viewport. Near cells use bounded exact samples; far cells a centroid.
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (let i = 0; i < n; i++) { const x = nodes[i].x + dim[i].offsetX, y = nodes[i].y + dim[i].offsetY; minX = Math.min(minX, x); maxX = Math.max(maxX, x); minY = Math.min(minY, y); maxY = Math.max(maxY, y); }
      const cellSize = Math.max(width, height, maxX - minX, maxY - minY) / 12, cells = new Map();
      for (let i = 0; i < n; i++) {
        const x = nodes[i].x + dim[i].offsetX, y = nodes[i].y + dim[i].offsetY;
        const gx = Math.floor((x - minX) / cellSize), gy = Math.floor((y - minY) / cellSize), key = `${gx},${gy}`;
        let c = cells.get(key); if (!c) { c = { gx, gy, x: 0, y: 0, items: [] }; cells.set(key, c); }
        c.items.push(i); c.x += x; c.y += y;
      }
      for (const c of cells.values()) { c.x /= c.items.length; c.y /= c.items.length; }
      const dx = new Float64Array(n), dy = new Float64Array(n);
      for (let i = 0; i < n; i++) {
        const p = nodes[i], px = p.x + dim[i].offsetX, py = p.y + dim[i].offsetY;
        const gx = Math.floor((px - minX) / cellSize), gy = Math.floor((py - minY) / cellSize);
        for (const c of cells.values()) {
          if (Math.abs(gx - c.gx) <= 1 && Math.abs(gy - c.gy) <= 1) {
            const sample = c.items.slice(0, 24);
            for (const j of sample) {
              if (j === i) continue;
              let x = px - nodes[j].x - dim[j].offsetX, y = py - nodes[j].y - dim[j].offsetY;
              if (x * x + y * y < 0.01) { const angle = (hash(`${p.id}|${nodes[j].id}`) % 6283) / 1000; x = Math.cos(angle); y = Math.sin(angle); }
              const distance = Math.max(0.1, Math.hypot(x, y)), ux = x / distance, uy = y / distance;
              const extent = Math.abs(ux) * (dim[i].width + dim[j].width) / 2 + Math.abs(uy) * (dim[i].height + dim[j].height) / 2 + gap;
              const repulsion = k2 / distance + Math.max(0, extent - distance) * 2;
              dx[i] += ux * repulsion; dy[i] += uy * repulsion; interactions++;
            }
            if (c.items.length > sample.length) {
              const x = px - c.x || ((hash(p.id) % 23) - 11) / 100 || 0.1, y = py - c.y || 0.1, d2 = Math.max(0.01, x * x + y * y);
              dx[i] += x * k2 * (c.items.length - sample.length) / d2; dy[i] += y * k2 * (c.items.length - sample.length) / d2; interactions++;
            }
          } else {
            const x = px - c.x, y = py - c.y, d2 = Math.max(0.01, x * x + y * y);
            dx[i] += x * k2 * c.items.length / d2; dy[i] += y * k2 * c.items.length / d2; interactions++;
          }
        }
      }
      for (const edge of edges) {
        const x = nodes[edge.a].x - nodes[edge.b].x, y = nodes[edge.a].y - nodes[edge.b].y, distance = Math.max(1, Math.hypot(x, y));
        const factor = Math.max(0, distance - edge.length) / Math.max(1, k);
        dx[edge.a] -= x * factor; dy[edge.a] -= y * factor; dx[edge.b] += x * factor; dy[edge.b] += y * factor;
      }
      const temperature = (1 - iteration / iterations) * Math.min(width, height) * 0.1 + 2;
      for (let i = 0; i < n; i++) {
        const p = nodes[i]; dx[i] += (width / 2 - p.x) * 0.06; dy[i] += (height / 2 - p.y) * 0.06;
        const distance = Math.hypot(dx[i], dy[i]) || 1, limit = Math.min(distance, temperature);
        p.x += dx[i] / distance * limit; p.y += dy[i] / distance * limit;
      }
      iteration++; return true;
    }
    return { step, result: () => { const positions = new Map(nodes.map(node => [node.id, node])); return { nodes: order.map(id => positions.get(id)), iterations: iteration, interactions }; } };
  }

  async function run(input, options = {}) {
    const model = simulation(input), pause = options.pause || (() => new Promise(resolve => setTimeout(resolve, 0)));
    while (!options.cancelled?.()) { if (!model.step()) return model.result(); await pause(); }
    return null;
  }
  // The first paint waits for these positions, so only a case with few
  // neighbourhoods gathers here. The explicit command has the Worker's time.
  function openingOverview(input) {
    if (input.kind !== 'auto' || input.nodes.length < 8000) return null;
    const model = generatorSimulation(gatheredOverview(input, 300)); while (model.step()) { /* synchronous first paint */ }
    const gathered = model.result(); return gathered.nodes?.length ? gathered : largeOverview(input);
  }
  // Only these arrangements read along the direction of payments.
  const directed = kind => kind === 'auto' || kind === 'dagre';
  root.FundsGraphLayout = Object.freeze({ directed, seed, simulation, run, fitViewport, placeIncremental, returnPlaces, largeOverview, openingOverview });
  if (typeof document === 'undefined' && typeof root.postMessage === 'function' && typeof root.importScripts === 'function') {
    root.onmessage = event => { const { requestId, input } = event.data; try { const model = simulation(input); while (model.step()) { /* worker can be terminated between requests */ } root.postMessage({ requestId, result: model.result() }); } catch (error) { root.postMessage({ requestId, error: String(error.message || error) }); } };
  }
})(typeof globalThis === 'undefined' ? self : globalThis);
