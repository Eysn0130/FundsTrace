/* Conservative display geometry. No transaction facts enter this index. */
(function (root) {
  'use strict';
  const finite = Number.isFinite;
  // Endpoint escape of the shared edge key (app.js edgeKey): no two pairs collide.
  const edgeKeyPart = value => String(value).replace(/%/g, '%25').replace(/=>/g, '=%3E');
  const intersects = (a, b) => a.minX <= b.maxX && a.maxX >= b.minX && a.minY <= b.maxY && a.maxY >= b.minY;
  const valid = b => b && ['minX','minY','maxX','maxY'].every(k => finite(b[k]));
  const union = (a,b) => valid(b) ? {minX:Math.min(a.minX,b.minX),minY:Math.min(a.minY,b.minY),maxX:Math.max(a.maxX,b.maxX),maxY:Math.max(a.maxY,b.maxY)} : a;
  // G6 normally computes a length table to map a ratio onto a segment.
  // A single quadratic occupies the whole [0, 1] interval. Use the actual
  // clipped endpoints, including an in-progress edit, never the node centres.
  function pointOnArc(t) {
    const path=this.attr('path'), a=path?.[0], q=path?.[1];
    if (path?.length!==2 || a?.[0]!=='M' || a.length!==3 || q?.[0]!=='Q' || q.length!==5
      || !finite(t) || t<0 || t>1 || !finite(a[1]) || !finite(a[2])
      || !finite(q[1]) || !finite(q[2]) || !finite(q[3]) || !finite(q[4])) {
      return Object.getPrototypeOf(this).getPoint.call(this,t);
    }
    const u=1-t, v=2*t*u;
    return {x:u*u*a[1]+v*q[1]+t*t*q[3],y:u*u*a[2]+v*q[2]+t*t*q[4]};
  }

  function prepareItem(item) {
    // 4.8.19 grows shape.cfg one property at a time. V8 promotes the
    // larger objects to dictionaries. Establish the cache slots up front,
    // preserving custom fields, live drawing attributes and object identity.
    for (const shape of item.getContainer().getChildren()) {
      const c=shape.cfg;
      if (!c || (c.type!=='circle' && c.type!=='path' && c.type!=='text')) continue;
      const cfg=shape.cfg={...c, hasChanged:c.hasChanged, totalMatrix:c.totalMatrix,
        parentMatrix:c.parentMatrix, cacheCanvasBBox:c.cacheCanvasBBox,
        canvasBBox:c.canvasBBox, bbox:c.bbox, refresh:c.refresh, isInView:c.isInView};
      if (c.attrs && c.type==='text') cfg.attrs={...c.attrs};
      if (c.type==='path' && c.name==='edge-shape' && c.isKeyShape && !Object.hasOwn(shape,'getPoint')
        && typeof shape.getPoint==='function' && item.getModel().curvePolicy==='compact-arc') {
        shape.getPoint=pointOnArc;
        // G6 will derive these again for length queries and non-quadratic
        // paths. Neither the underlying path nor its native hit area changes.
        cfg.curve=null; cfg.tCache=null; cfg.totalLength=null;
      }
    }
  }

  // Point queries on drawn text, decision dots and account bodies. A larger
  // envelope gets a larger cell size so even a long note occupies <= 4 cells.
  function createHitIndex() {
    const levels = new Map(), entries = new Map();
    // Numeric slots are stable across updates. Never store a second list
    // of cell keys per shape. Retain double precision for boundary picking.
    let bounds = new Float64Array(64 * 4);
    // Each rectangle touches at most four cells. A cell stores just the
    // tail of a circular list; the four link positions belong to its slot.
    // Preserve insertion order and unlink in O(1), even at a dense hub.
    let forward = new Uint32Array(bounds.length), backward = new Uint32Array(bounds.length);
    const shapes = [], items = [], priorities = [], free = [];
    const levelSize = i => 2 ** Math.ceil(Math.log2(Math.max(128,
      bounds[i+2] - bounds[i], bounds[i+3] - bounds[i+1])));
    // Exact for signed 26-bit cell coordinates. Outliers keep an unambiguous key.
    const cell = (x, y) => Math.abs(x) < 33554432 && Math.abs(y) < 33554432
      ? x * 67108864 + y : x + ',' + y;
    let nodeOrder = new WeakMap(), nextNodeOrder = 0;
    let edgeOrder = new WeakMap(), nextEdgeOrder = 0;
    function setEdgeOrder(groups = []) {
      edgeOrder = new WeakMap(); nextEdgeOrder = 0;
      for (const group of groups) edgeToFront(group);
    }
    function edgeToFront(group) { edgeOrder.set(group, ++nextEdgeOrder); }
    function ordered(groups, edges) {
      const rank = edges ? edgeOrder : nodeOrder;
      if (!groups.every(group=>rank.has(group))) return null;
      return groups.sort((a,b)=>rank.get(a)-rank.get(b));
    }
    function setNodeOrder(groups = []) {
      nodeOrder = new WeakMap(); nextNodeOrder = 0;
      for (const group of groups) nodeToFront(group);
    }
    function nodeToFront(group) { nodeOrder.set(group, ++nextNodeOrder); }
    function indexSlot(slot, add) {
      const i = slot * 4, size = levelSize(i);
      let level = levels.get(size);
      if (!level) levels.set(size, level = new Map());
      const x0 = Math.floor(bounds[i] / size), y0 = Math.floor(bounds[i+1] / size);
      const x1 = Math.floor(bounds[i+2] / size), y1 = Math.floor(bounds[i+3] / size);
      // At most two cells per axis. Use bounded counters even for outliers.
      for (let col=0;col<=(x0===x1?0:1);col++) {
        for (let row=0;row<=(y0===y1?0:1);row++) {
          const key = cell(col ? x1 : x0, row ? y1 : y0);
          const tail=level.get(key), link=i+col*2+row;
          if (add) {
            if (tail===undefined) {
              forward[link]=backward[link]=link;
            } else {
              const head=forward[tail];
              forward[link]=head; backward[link]=tail;
              backward[head]=link; forward[tail]=link;
            }
            level.set(key,link);
          } else if (forward[link]===link) {
            level.delete(key);
          } else {
            const prev=backward[link], next=forward[link];
            forward[prev]=next; backward[next]=prev;
            if (tail===link) level.set(key,prev);
          }
        }
      }
      if (!level.size) levels.delete(size);
    }
    function remove(id) {
      const slot = entries.get(id);
      if (slot === undefined) return;
      indexSlot(slot, false);
      entries.delete(id);
      items[slot] = shapes[slot] = null;
      free.push(slot);
    }
    function put(id, box, shape, item, priority) {
      if (!shape || !valid(box)) { remove(id); return; }
      let slot = entries.get(id);
      if (slot === undefined) {
        slot = free.length ? free.pop() : shapes.length;
        entries.set(id, slot);
      } else {
        const i = slot * 4;
        if (shapes[slot] === shape && items[slot] === item && priorities[slot] === priority
          && bounds[i] === box.minX && bounds[i+1] === box.minY
          && bounds[i+2] === box.maxX && bounds[i+3] === box.maxY) return;
        indexSlot(slot, false);
      }
      const i = slot * 4;
      if (i >= bounds.length) {
        const next = new Float64Array(bounds.length * 2);
        next.set(bounds); bounds = next;
        const f=new Uint32Array(bounds.length), b=new Uint32Array(bounds.length);
        f.set(forward); b.set(backward);
        forward=f; backward=b;
      }
      bounds[i] = box.minX; bounds[i+1] = box.minY;
      bounds[i+2] = box.maxX; bounds[i+3] = box.maxY;
      shapes[slot] = shape; items[slot] = item; priorities[slot] = priority;
      indexSlot(slot, true);
    }
    function pick(x, y, nativePick) {
      let priority = 0, topNode = null, topNodeOrder = 0, nodePriority = 0;
      const hits = [];
      // A selected relation's amount is repainted over the accounts, with its
      // review dot. Collect what the pointer meets of each such relation.
      const fronts = [];
      for (const [text, level] of raised) if (level > 1 && !text.destroyed && text.get('parent')) fronts.push({ group:text.get('parent'), text:null, dot:null });
      for (const [size, level] of levels) {
        const bucket = level.get(cell(Math.floor(x / size), Math.floor(y / size)));
        if (bucket === undefined) continue;
        let link=bucket;
        do {
          link=forward[link];
          const slot=link>>>2, i=slot*4;
          if (x < bounds[i] || x > bounds[i+2] || y < bounds[i+1] || y > bounds[i+3]) continue;
          const shape = shapes[slot], item = items[slot], weight = priorities[slot];
          if (item.destroyed || shape.destroyed || shape.get('visible') === false) continue;
          const group = item.getContainer();
          if (group.get('visible') === false) continue;
          const level = raised.size ? raised.get(shape) || 0 : 0;
          const front = fronts.length && fronts.find(entry => entry.group === group);
          if (front && (level > 1 || weight > 1)) {
            // The amount is hit on its whole plate, the dot on its own disc.
            if (level > 1) front.text = shape;
            else if (!shape.isHit || shape.isHit(x, y)) front.dot = shape;
            continue;
          }
          const order = nodeOrder.get(group);
          if (order ? order < topNodeOrder || (order === topNodeOrder && weight < nodePriority)
            : weight < priority) continue;
          // Edge groups are in world space; node groups translate their shapes.
          const m = item.getModel();
          // An amount raised among the amounts is hit on its whole plate.
          if (shape.isHit && !level && !shape.isHit(x - (m.source ? 0 : m.x), y - (m.source ? 0 : m.y))) continue;
          // In G6's typed layers the node group paints above the relations.
          // Compare whole node groups before comparing their internal targets.
          if (order) {
            topNode = shape; topNodeOrder = order; nodePriority = weight;
            continue;
          }
          if (weight > priority) { hits.length = 0; priority = weight; }
          hits.push(shape);
        } while (link!==bucket);
      }
      // Painted after the accounts, in this order: amount, then its dot.
      for (let i = fronts.length - 1; i >= 0; i--) {
        if (fronts[i].dot || fronts[i].text) return fronts[i].dot || fronts[i].text;
      }
      if (topNode) return topNode;
      if (hits.length > 1 && raised.size) {
        // Among the amounts, a raised one is painted above those it covers.
        const up = hits.filter(hit => raised.has(hit));
        if (up.length) hits.splice(0, hits.length, ...up);
      }
      if (hits.length < 2) return hits[0];
      const native = nativePick();
      if (hits.includes(native)) return native;
      // A crossing path can cover several amounts. Descend only branches
      // containing a hit, in the current G6 painter order (including toFront).
      const branches = new Map();
      let root;
      for (const hit of hits) {
        let child = hit;
        for (let parent; (parent = child.get('parent')); child = parent) {
          if (!branches.has(parent)) branches.set(parent, new Set());
          branches.get(parent).add(child);
        }
        root = child;
      }
      let top = root;
      while (branches.has(top)) {
        const candidates = branches.get(top);
        if (candidates.size === 1) top = candidates.values().next().value;
        else if (readingLayers.has(top)) {
          // nativePick has already restored the unfiltered scene by now.
          const subset = ordered([...candidates],true) || top.getChildren().filter(child => candidates.has(child));
          top = readingOrder(top,subset).at(-1);
        } else top = top.getChildren().findLast(child => candidates.has(child));
      }
      return top;
    }
    return { put, remove, pick, setNodeOrder, nodeToFront, setEdgeOrder, edgeToFront, ordered };
  }
  function groupsIn(view,area,changed) {
    const result=area ? view.clipIndex.query(area) : view.clipResult;
    const collect=(keys,items,edges)=>{
      const groups=[];
      for (const id of keys) {
        const group=items.get(id)?.getContainer();
        if (!group) return null;
        if (group.get('visible')!==false && !changed?.has(group)) groups.push(group);
      }
      if (changed) for (const group of changed) {
        if ((group.get('item').getType()==='edge')===edges) groups.push(group);
      }
      return view.hitIndex.ordered(groups,edges);
    };
    const ns=collect(result.nodeIds,view.nodeItems,false);
    const es=collect(result.edgeKeys,view.edgeItems,true);
    return ns && es ? [es,ns] : null;
  }

  // This is only a broad phase. The renderer still tests actual strokes,
  // arrowheads and custom shapes, with the native drawing order restored.
  function pickNearby(graph,view,x,y,work) {
    const nodes=graph.get('nodeGroup')?.cfg, edges=graph.get('edgeGroup')?.cfg;
    if (!view.clipResult || !view.hitIndex?.ordered || view.drawingSlice || view.edgeGesture
      || !Array.isArray(nodes?.children) || !Array.isArray(edges?.children)
      || !finite(x) || !finite(y)) return work();
    const subset=groupsIn(view,{minX:x-12,minY:y-12,maxX:x+12,maxY:y+12});
    if (!subset) return work();
    const [es,ns]=subset;
    const allNodes=nodes.children,allEdges=edges.children;
    try {
      view.drawingSlice=true;
      nodes.children=ns; edges.children=es;
      return work();
    } finally {
      nodes.children=allNodes; edges.children=allEdges;
      view.drawingSlice=false;
    }
  }

  // In a cropped neighborhood, through traffic must not obscure the
  // relationships being read. Keep the same temporary ordering for G6's
  // paint and hit-test traversals. Never change the persisted scene order.
  const readingLayers = new WeakMap();
  function setReadingOrder(graph, view, windowItems, focused) {
    const layer=graph.get?.('edgeGroup');
    if (!layer) return;
    if (!windowItems?.localDirections || view.exportDepth) {
      readingLayers.delete(layer);
      return;
    }
    const front=new Set();
    for (const key of focused) {
      const item=view.edgeItems.get(key);
      if (item && windowItems.nodeIds.has(item.getModel().target)) front.add(item.getContainer());
    }
    const hover=view.edgeItems.get(view.hoveredEdge)?.getContainer();
    const selected=view.edgeItems.get(view.selectedEdge)?.getContainer();
    readingLayers.set(layer,{front,hover,selected});
  }
  function readingOrder(layer,groups) {
    const order=readingLayers.get(layer);
    if (!order) return groups;
    const back=[], front=[];
    let hover,selected;
    for (const group of groups) {
      if (group===order.selected) selected=group;
      else if (group===order.hover) hover=group;
      else if (order.front.has(group)) front.push(group);
      else back.push(group);
    }
    if (hover) front.push(hover);
    if (selected) front.push(selected);
    return back.concat(front);
  }

  // Hide/show alone still makes the pinned G6 Canvas walk every hidden
  // group for each pointer event, dirty-region draw and parent bounds read.
  // Scope its synchronous traversal to the visible painter list. All edits,
  // camera changes, exports and public graph queries retain the full scene.
  function withVisibleItems(graph, view, work) {
    if (!view.clipResult || view.exportDepth || view.drawingSlice) return work();
    const layer = graph.get('edgeGroup');
    if (view.clipped.size < 2000 && !readingLayers.has(layer)) return work();
    const nodes = graph.get('nodeGroup')?.cfg, edges = layer?.cfg;
    if (!Array.isArray(nodes?.children) || !Array.isArray(edges?.children)) return work();
    const allNodes = nodes.children, allEdges = edges.children;
    let slice = view.drawList;
    if (!slice || slice.nodes !== allNodes || slice.edges !== allEdges ||
        slice.nodeCount !== allNodes.length || slice.edgeCount !== allEdges.length) {
      const visible = item => item.get('visible') !== false;
      // For small reading windows the existing index already names all
      // visible items. Sorting just those groups preserves native z-order
      // without visiting the rest of the scene on every overscan boundary.
      const local = view.hitIndex?.ordered && view.clipResult.nodeIds && view.clipResult.edgeKeys
        && view.clipResult.nodeIds.size + view.clipResult.edgeKeys.size <= 2048
        ? groupsIn(view) : null;
      slice = view.drawList = {
        nodes:allNodes, edges:allEdges, nodeCount:allNodes.length, edgeCount:allEdges.length,
        visibleNodes:local ? local[1] : allNodes.filter(visible),
        visibleEdges:local ? local[0] : allEdges.filter(visible),
      };
    }
    view.drawingSlice = true;
    try {
      nodes.children = slice.visibleNodes;
      edges.children = readingOrder(layer,slice.visibleEdges);
      return work();
    } finally {
      nodes.children = allNodes;
      edges.children = allEdges;
      view.drawingSlice = false;
    }
  }

  // Give glyphs a narrow paper-coloured edge at reading sizes. Use the
  // renderer's own multiline baselines, never a rectangular label mask.
  // This pass changes neither the text metrics nor the hit box.
  let detailContext=null, detailScale=0, printing=false;
  // An exported image is white paper whatever theme the screen shows.
  function setPrinting(on) { printing=!!on; }
  function labelEdge() {
    return printing || root.document?.documentElement?.dataset?.ftTheme==='light'
      ? 'rgba(255,255,255,.91)' : 'rgba(24,24,24,.91)';
  }
  function textScale(ctx, text) {
    return ctx===detailContext ? detailScale : Math.abs(text.getTotalMatrix()?.[0] || 1);
  }
  function queueLabel(ctx,label) {
    if (pass?.ctx===ctx) pass.labels.push(label);
    else label.draw(ctx);
  }
  // The amount of the relation under the pointer is painted on a plate of
  // the canvas colour after every other amount, so that it reads in full
  // where amounts lie on each other (level 1). Hovering never changes what
  // is in front of an account. The amount of the selected relation is also
  // painted once more after the accounts (level 2), so that an account or
  // its name cannot hide it either.
  const raised=new Map();
  const companions=text=>(text.get('parent')?.getChildren?.()||[]).filter(shape=>
    shape!==text&&['funds-label-underline','funds-mirror-dot'].includes(shape.get?.('name')));
  function raiseLabel(text,level) {
    // A rebuilt graph destroys its shapes without lowering them first.
    for (const shape of raised.keys()) if (shape.destroyed) raised.delete(shape);
    level=level===true?1:Number(level)||0;
    const previous=text&&raised.get(text)||0;
    if (!text || previous===level) return false;
    if (level) raised.set(text,level); else raised.delete(text);
    // Mark the glyph area for repainting without touching metrics or hit box.
    text.onCanvasChange?.('attr');
    // Over the accounts its dot is repainted too, partly outside that area.
    if (level>1 || previous>1) for (const shape of companions(text)) shape.onCanvasChange?.('attr');
    return true;
  }
  function fillLabel(ctx) {
    const zoom=textScale(ctx,this);
    const size=this.attr('fontSize')*zoom;
    let plate=false;
    if (!printing && raised.has(this)) {
      // The plate is the text's own box. Nothing of a raised amount is
      // painted outside it, so repainting that box always restores the scene.
      const box=this.getBBox?.();
      if (box && [box.minX,box.minY,box.maxX,box.maxY].every(Number.isFinite)) {
        ctx.save();
        try {
          ctx.fillStyle=labelEdge().replace(/,\.91\)$/,',1)');
          ctx.fillRect(box.minX,box.minY,box.maxX-box.minX,box.maxY-box.minY);
          plate=true;
        } finally { ctx.restore(); }
      }
    }
    if (size>=7 && !plate && !this.attr('stroke')) {
      ctx.save();
      try {
        ctx.lineJoin='round';
        ctx.lineWidth=Math.min(5, size*.36)/zoom;
        ctx.strokeStyle=labelEdge();
        this.stroke(ctx);
      } finally { ctx.restore(); }
    }
    Object.getPrototypeOf(this).fill.call(this,ctx);
  }
  function prepareLabel(text) {
    if (!text || Object.hasOwn(text,'fill') || typeof text.fill!=='function'
      || typeof text.stroke!=='function' || typeof text.getTotalMatrix!=='function') return;
    text.fill=fillLabel;
  }

  // G6 normally paints each wire and its text before the next wire. A
  // crossing stroke then covers the amount that wins the actual hit test.
  // Queue the original shapes for this edge layer's synchronous paint only.
  // They keep their G6 metrics, clipping, group order and native hit targets.
  let pass = null;
  function edgeInk(ctx, region, paint) {
    const parent = pass, frame = {ctx, arrows:[], labels:[], dots:[]};
    pass = frame;
    try {
      paint();
      for (const {path,alpha} of frame.arrows) {
        ctx.save();
        try {
          ctx.globalAlpha=alpha;
          path._applyClip(ctx,path.getClip());
          Object.getPrototypeOf(path).afterDrawPath.call(path,ctx);
        } finally { ctx.restore(); }
      }
      // Raised amounts go last, in their own order, over every other amount.
      // An underline lies inside its amount's plate and follows it.
      let labels=frame.labels;
      if (raised.size && labels.some(shape=>raised.has(shape))) {
        const up=labels.filter(shape=>raised.has(shape)),groups=new Set(up.map(shape=>shape.get('parent')).filter(Boolean));
        const follows=shape=>!raised.has(shape)&&groups.has(shape.get('parent'));
        labels=[...labels.filter(shape=>!raised.has(shape)&&!follows(shape)),...up,...labels.filter(follows)];
      }
      for (const batch of [labels, frame.dots]) {
        for (const shape of batch) Object.getPrototypeOf(shape).draw.call(shape,ctx,region);
      }
    } finally { pass = parent; }
  }
  // Draw direction markers over intersecting wires but below amounts.
  // Keep the native arrow shape, clipping and active link opacity.
  function drawDirection(ctx) {
    if (!pass || pass.ctx!==ctx || this.getMatrix?.() || this.get('parent')?.getMatrix?.()) {
      return Object.getPrototypeOf(this).afterDrawPath.call(this,ctx);
    }
    if (this.get('endArrowShape') || this.get('startArrowShape')) {
      pass.arrows.push({path:this,alpha:ctx.globalAlpha});
    }
  }
  function drawLabel(ctx, region) {
    if (!pass || pass.ctx !== ctx || this.get('parent')?.getMatrix?.()) {
      return Object.getPrototypeOf(this).draw.call(this,ctx,region);
    }
    if (region && this.cfg.refresh === false) { this.set('hasChanged',false); return; }
    // The enclosing group's cache is updated before this pass is flushed.
    // Publish the new glyph bounds now so dirty rectangles remain complete.
    if (this.cfg.hasChanged || !this.cfg.cacheCanvasBBox) this.cacheCanvasBBox();
    const target = this.get('name') === 'funds-mirror-dot' ? pass.dots : pass.labels;
    target.push(this);
  }
  // The account layer paints after the relation layer. Repaint the amount of
  // the selected relation, its underline and its review dot right after it,
  // in the same transform and dirty region. Their groups, metrics and place
  // in the scene stay as they are.
  const topped = new WeakSet();
  function raiseOverNodes(edgeLayer) {
    const nodes = edgeLayer.get('parent')?.getChildren?.().find(child => child.get?.('className') === 'node-container');
    if (!nodes || typeof nodes.draw !== 'function' || topped.has(nodes)) return;
    topped.add(nodes);
    const draw = nodes.draw;
    nodes.draw = function (ctx,region) {
      draw.call(this,ctx,region);
      if (!raised.size || printing || this.getMatrix?.() || this.getClip?.()) return;
      for (const [text, level] of raised) {
        if (level < 2) continue;
        const group = text.get('parent');
        // Only what the relation layer itself would paint in this frame.
        if (text.destroyed || text.get('visible') === false || !group || group.get('visible') === false
          || group.getMatrix?.() || group.get('parent') !== edgeLayer || !edgeLayer.getChildren().includes(group)) continue;
        const rest = companions(text);
        for (const shape of [text, ...rest.filter(child => child.get('name') !== 'funds-mirror-dot'),
          ...rest.filter(child => child.get('name') === 'funds-mirror-dot')]) {
          if (shape.get('visible') !== false) Object.getPrototypeOf(shape).draw.call(shape,ctx,region);
        }
      }
    };
  }
  const layered = new WeakSet();
  function layerEdgeLabels(item) {
    const group = item.getContainer(), layer = group?.get?.('parent');
    if (layer?.get?.('className') !== 'edge-container' || typeof layer.draw !== 'function') return;
    if (!layered.has(layer)) {
      layered.add(layer);
      raiseOverNodes(layer);
      const draw = layer.draw;
      layer.draw = function (ctx,region) {
        if (this.getMatrix?.() || this.getClip?.()) return draw.call(this,ctx,region);
        return edgeInk(ctx,region,()=>draw.call(this,ctx,region));
      };
    }
    for (const shape of group.getChildren()) {
      const name=shape.get('name');
      if (name==='edge-shape' || name==='funds-edge-visible-path') {
        if (shape.get('endArrowShape') && typeof shape._applyClip==='function' && typeof shape.afterDrawPath==='function'
          && !Object.hasOwn(shape,'afterDrawPath')) shape.afterDrawPath=drawDirection;
        continue;
      }
      if (!['text-shape','funds-mirror-dot','funds-label-underline'].includes(name)) continue;
      if (typeof shape.cacheCanvasBBox === 'function' && !Object.hasOwn(shape,'draw')) shape.draw = drawLabel;
    }
  }

  // A fitted GPU texture may contain less than a pixel per glyph. When
  // zooming into reading range, rasterize the same groups at the new DPR
  // transform. Keep the original texture intact for immediate reversal.
  function drawZoomDetail(graph, ctx, camera, scale, dx, dy) {
    const matrix=camera.matrix, scene=graph.get('group');
    const edges=graph.get('edgeGroup'), nodes=graph.get('nodeGroup');
    if (!edges || !nodes || matrix[1] || matrix[3] || matrix[4]!==matrix[0]
      || scene.getChildren().some(g=>g!==edges && g!==nodes && g.getChildren?.().length)) return false;
    // Use the world-space index, including labels whose endpoints both lie
    // outside the window. G6's last-paint cache may be empty for a whole
    // group after a dirty draw, and cannot prove that its text is offscreen.
    const groups=camera.groups;
    if (!groups) return false;
    let batch=camera.batch;
    let rebuild=!batch;
    if (batch) for (const group of groups) if (!batch.groups.has(group)) { rebuild=true; break; }
    if (rebuild) {
      const collect=layer=>layer.getChildren().filter(group=>groups.has(group));
      batch=camera.batch={groups,edges:collect(edges),nodes:collect(nodes)};
    }
    const ratio=graph.get('canvas').getPixelRatio();
    const draw=list=>{
      for (const group of list) if (groups.has(group) && (camera.local || group.get('visible')!==false)) group.draw(ctx);
    };
    ctx.save();
    try {
      ctx.resetTransform();
      ctx.clearRect(0,0,ctx.canvas.width,ctx.canvas.height);
      detailContext=ctx; detailScale=matrix[0]*scale;
      ctx.setTransform(matrix[0]*scale*ratio,0,0,matrix[4]*scale*ratio,
        (matrix[6]*scale+dx)*ratio,(matrix[7]*scale+dy)*ratio);
      edgeInk(ctx,undefined,()=>draw(readingOrder(edges,batch.edges)));
      draw(batch.nodes);
    } finally { detailContext=null; detailScale=0; ctx.restore(); }
    return true;
  }

  // In a zoomed-in reading window a hub can have thousands of crossing
  // curves but very few labels inside the bitmap. Keep painter order and
  // independent strokes (merging paths changes alpha at intersections).
  function drawLocalArcs(graph, canvas, view) {
    const arcs = view.movingArcs, rect = view.viewportRect;
    if (!arcs || arcs.size < 50 || !rect || !view.drawingSlice || view.exportDepth
      || view.drawnEdges + view.drawnNodes > arcs.size * 2 + 200) return false;
    const scene = graph.get('group'), matrix = scene.getMatrix();
    const edges = graph.get('edgeGroup'), nodes = graph.get('nodeGroup');
    if (!matrix || matrix[1] || matrix[3] || matrix[0] <= 0 || matrix[0] !== matrix[4]
      || scene.getChildren().some(layer => layer !== edges && layer !== nodes && layer.getChildren?.().length)
      || edges.getMatrix() || nodes.getMatrix()) return false;
    const ctx = canvas.get('context'), el = canvas.get('el'), ratio = canvas.getPixelRatio();
    const pad = 12 / matrix[0];
    const windowBox = {minX:rect.minX-pad, minY:rect.minY-pad, maxX:rect.maxX+pad, maxY:rect.maxY+pad};
    ctx.save();
    try {
      ctx.resetTransform();
      ctx.clearRect(0,0,el.width,el.height);
      ctx.setTransform(matrix[0]*ratio,0,0,matrix[4]*ratio,matrix[6]*ratio,matrix[7]*ratio);
      ctx.lineCap='round';
      edgeInk(ctx,undefined,()=>{
        // Do not move unrelated or emphasized strokes above the background
        // batch. One contiguous run preserves painter order and costs just
        // one WebGL-to-Canvas composite, even when other styles interleave.
        const list=edges.cfg.children;
        let first=-1, length=0;
        if (view.fanPivot && view.gpu?.drawFan && arcs.size>=512) {
          let run=0, ink;
          for (let i=0; i<list.length; i++) {
            const arc=arcs.get(list[i]);
            // The shader reconstructs the path from two circular endpoints.
            // A very short or reversed tangent needs G6's exact intersection.
            const path=arc?.path;
            if (arc && (arc.stroke==='#3f4854' || arc.stroke==='#c9c9c9')
              && arc.lineWidth===.75 && !intersects(arc.bounds,windowBox)
              && (path[1][1]-path[0][1])*(path[1][3]-path[1][1])
                + (path[1][2]-path[0][2])*(path[1][4]-path[1][2])>0) {
              run=ink===arc.stroke ? run+1 : 1;
              ink=arc.stroke;
              if (run>length) { first=i-run+1; length=run; }
            } else run=0;
          }
        }
        for (let i=0; i<list.length; i++) {
          if (i===first && length>=256 && view.gpu.drawFan(ctx,list,view.fanPivot,matrix,ratio,arcs.get(list[i]).stroke,first,length)) {
            i+=length-1;
            continue;
          }
          const group=list[i];
          const arc = arcs.get(group);
          if (!arc || intersects(arc.bounds,windowBox)) {
            group.draw(ctx);
            continue;
          }
          const {path, stroke, lineWidth} = arc;
          ctx.strokeStyle=stroke;
          ctx.lineWidth=lineWidth;
          ctx.beginPath();
          ctx.moveTo(path[0][1],path[0][2]);
          ctx.quadraticCurveTo(path[1][1],path[1][2],path[1][3],path[1][4]);
          ctx.stroke();
        }
      });
      for (const group of nodes.cfg.children) group.draw(ctx);
    } finally { ctx.restore(); }
    for (const shape of canvas.get('refreshElements')) shape.set('hasChanged',false);
    canvas.set('refreshElements',[]);
    view.arcPreview = true;
    return true;
  }

  // The active groups have their own composited plane. G6's shape
  // painters still own paths, gaps, arrowheads and multiline baselines.
  // They need no per-shape previous-paint bounds until the plane rejoins
  // the normal dirty renderer. Only accept the stock, translation-only
  // case; extra decorations or non-default drawing effects use group.draw.
  function foregroundCommands(groups) {
    const result=[];
    for (const group of groups) {
      const item=group.get('item'), list=group.cfg.children;
      if (item?.passive || !list || group.getClip?.()) return null;
      const [key,text]=list, node=key?.get('name')==='circle-keyShape';
      if ((!node && key?.get('name')!=='edge-shape') || text?.get('name')!=='text-shape'
        || !key.drawPath || !text.drawPath || key.getClip() || text.getClip()
        || key.getMatrix() || !key.get('visible') || !text.get('visible')
        || list.slice(2).some(shape=>shape.get('visible')!==false)) return null;
      const a=key.attr(), t=text.attr(), matrix=group.getMatrix();
      if (node ? !matrix || matrix[0]!==1 || matrix[1] || matrix[3] || matrix[4]!==1 : !!matrix) return null;
      if (t.matrix && t.matrix.some((v,i)=>v!==(i%4===0?1:0))) return null;
      if (a.opacity!==1 || a.strokeOpacity!==1 || a.fillOpacity!==1 || a.shadowBlur || a.lineDash?.length
        || typeof a.stroke!=='string' || (node ? typeof a.fill!=='string' : !!a.fill)
        || t.shadowBlur || t.stroke || t.opacity!==1 || t.fillOpacity!==1 || !t.font || typeof t.fill!=='string') return null;
      result.push({group,key,text,node,a,t});
    }
    return result;
  }
  function drawForeground(ctx,commands) {
    for (const {group,key,text,node,a,t} of commands) {
      ctx.save();
      try {
        if (node) {
          const m=group.getMatrix();
          ctx.translate(m[6],m[7]);
          ctx.fillStyle=a.fill;
        }
        ctx.strokeStyle=a.stroke;
        ctx.lineCap=a.lineCap||'butt';ctx.lineJoin=a.lineJoin||'miter';ctx.lineWidth=a.lineWidth;
        if (node) key.drawPath(ctx);
        else {
          ctx.save();
          try {
            key._applyClip(ctx,null);
            key.drawPath(ctx);
          } finally { ctx.restore(); }
        }
        ctx.font=t.font;
        ctx.fillStyle=t.fill;
        ctx.textAlign=t.textAlign;
        ctx.textBaseline=t.textBaseline;
        text.drawPath(ctx);
      } finally { ctx.restore(); }
    }
  }


  // A held node and its incident paths form a temporary foreground at
  // overview scale. Preserve native text, path clips, arrows and hit shapes.
  // Copy the already rendered scene once; repair only the moving groups'
  // old footprint. No bitmap is reused across gestures or camera changes.
  function paintHeld(graph, canvas, gesture, changed, layers, view) {
    if (!gesture || !gesture.groups || gesture.rejected) return false;
    const groups = gesture.groups;
    const matrix = graph.get('group').getMatrix(), surface = canvas.get('el');
    if (!surface || !matrix || groups.some(group => group.destroyed || group.get('visible') === false)
      || [...changed].some(group => !groups.includes(group))) return false;
    const ctx = canvas.get('context'), ratio = canvas.getPixelRatio?.() || 1;
    const transform = context => context.setTransform(matrix[0]*ratio, matrix[1]*ratio,
      matrix[3]*ratio, matrix[4]*ratio, matrix[6]*ratio, matrix[7]*ratio);
    if (!gesture.image) {
      let old = null;
      for (const group of groups) {
        const b = group.cfg.cacheCanvasBBox;
        if (!valid(b)) return false;
        old = old ? union(old,b) : b;
      }
      const x = Math.floor(old.minX-4), y = Math.floor(old.minY-4);
      const w = Math.ceil(old.maxX+4)-x, h = Math.ceil(old.maxY+4)-y;
      if (w*h > graph.getWidth()*graph.getHeight()*.2) return false;
      const image = surface.ownerDocument.createElement('canvas');
      image.width=surface.width; image.height=surface.height;
      const base = image.getContext('2d');
      if (!base) return false;
      base.drawImage(surface,0,0);
      const area = {minX:x, minY:y, maxX:x+w, maxY:y+h};
      base.save();
      base.scale(ratio,ratio);
      base.beginPath(); base.rect(x,y,w,h); base.clip(); base.clearRect(x,y,w,h);
      transform(base);
      // Repair the original footprint from the existing world index. The
      // active groups have already moved and are drawn on the foreground.
      let repair;
      if (view?.clipIndex && view.hitIndex?.ordered && graph.getPointByCanvas) {
        const a=graph.getPointByCanvas(x-4,y-4), b=graph.getPointByCanvas(x+w+4,y+h+4);
        if (a.x<b.x && a.y<b.y) repair=groupsIn(view,{minX:a.x,minY:a.y,maxX:b.x,maxY:b.y});
      }
      const [wires,accounts]=repair || layers.map(layer=>layer.cfg.children);
      const repaint=list=>{
        for (const child of list) {
          const box = child.cfg.cacheCanvasBBox;
          if (box && intersects(box,area) && !groups.includes(child) && child.get('visible') !== false) child.draw(base);
        }
      };
      // Match the native layer order even in the repaired patch. A crossing
      // stroke must not start painting over a stationary amount mid-drag.
      edgeInk(base,undefined,()=>repaint(wires));
      repaint(accounts);
      base.restore();
      gesture.image=image;
      gesture.matrix=matrix.slice();
    }
    if (gesture.image.width!==surface.width || gesture.image.height!==surface.height
      || matrix.some((v,i)=>v!==gesture.matrix[i])) return false;
    ctx.save();
    try {
      ctx.resetTransform();
      const composed=gesture.gpu?.present(gesture,gesture.image);
      if (composed) {
        ctx.clearRect(0,0,surface.width,surface.height);
      } else {
        gesture.gpu?.release(gesture);
        ctx.globalCompositeOperation='copy';
        ctx.drawImage(gesture.image,0,0);
        ctx.globalCompositeOperation='source-over';
      }
      transform(ctx);
      if (composed && gesture.deferred && gesture.commands===undefined) gesture.commands=foregroundCommands(groups);
      if (composed && gesture.deferred && gesture.commands) {
        drawForeground(ctx,gesture.commands);
        gesture.direct=true;
      } else for (const group of groups) group.draw(ctx);
    } finally { ctx.restore(); }
    for (const shape of canvas.get('refreshElements')) shape.set('hasChanged',false);
    canvas.set('refreshElements',[]);
    return true;
  }

  // Detached G6 arrow helpers report world coordinates to the Canvas
  // damage queue. Their parent path already paints the arrow in screen space.
  function drawOverviewRegion(graph, canvas, draw, gesture, view) {
    const dirty = canvas.get('refreshElements'), measure = canvas._getRefreshRegion;
    if (!Array.isArray(dirty) || !dirty.length || dirty.length > 128 || typeof measure !== 'function'
      || dirty.some(shape => shape === canvas || (gesture && shape.destroyed))) return draw();
    // G6 keeps the removed outline's last painted bounds on the tombstone.
    // Include those in damage measurement even though it has no live owner.
    const shapes = dirty.filter(shape => shape.destroyed || !shape.get('isArrowShape'));
    if (shapes.length !== dirty.length && !shapes.some(shape => !shape.destroyed && ['funds-edge-visible-path','edge-shape'].includes(shape.get('name')))) return draw();
    const layers = [graph.get('edgeGroup'), graph.get('nodeGroup')];
    if (!layers.every(layer => Array.isArray(layer?.cfg?.children))) return draw();
    const changed = new Set();
    for (const shape of shapes) {
      if (shape.destroyed) continue;
      let child = shape;
      while (child && !child.get('item')) child = child.get('parent');
      if (!child || !layers.includes(child.get('parent'))) return draw();
      changed.add(child);
    }
    if (paintHeld(graph,canvas,gesture,changed,layers,view)) return;
    if (gesture) { gesture.gpu?.release(gesture); gesture.rejected = true; }
    // A validated foreground repaint is independent of G6's damage
    // rectangle. Measuring every old and new glyph box here allocates
    // temporary G6 bounds even when the whole background stays fixed.
    let region;
    try {
      canvas.set('refreshElements', shapes);
      region = measure.call(canvas);
    } finally {
      canvas.set('refreshElements', dirty);
    }
    if (!valid(region)) return draw();
    // At overview scale this also covers the arrow tip, stroke and antialiasing.
    const area = { minX: region.minX - 3, minY: region.minY - 3, maxX: region.maxX + 3, maxY: region.maxY + 3 };
    const previous = layers.map(layer => layer.cfg.children);
    const parents = [...layers, graph.get('group')].map(group => group.cfg);
    const saved = parents.map(parent => parent.cacheCanvasBBox);
    try {
      // The native refresh would still visit every group. Include both the
      // previously painted bounds and the owners of all pending changes.
      let subset;
      if (view?.clipResult && view.hitIndex?.ordered && graph.getPointByCanvas) {
        const a=graph.getPointByCanvas(area.minX,area.minY);
        const b=graph.getPointByCanvas(area.maxX,area.maxY);
        if (a.x<b.x && a.y<b.y) subset=groupsIn(view,{minX:a.x-12,minY:a.y-12,maxX:b.x+12,maxY:b.y+12},changed);
      }
      layers.forEach((layer,i)=>{
        layer.cfg.children = (subset?.[i] || previous[i]).filter(child => {
          const box = child.cfg.cacheCanvasBBox;
          return !box || intersects(box, area) || changed.has(child);
        });
      });
      canvas._getRefreshRegion = () => area;
      return draw();
    } finally {
      canvas._getRefreshRegion = measure;
      layers.forEach((layer, i) => { layer.cfg.children = previous[i]; });
      // The renderer recomputes parent bounds from the temporary lists.
      // Keep the previous extent too so a later camera refresh clears it.
      parents.forEach((cfg, i) => {
        if (!saved[i]) return;
        const box = union(saved[i], cfg.cacheCanvasBBox);
        cfg.cacheCanvasBBox = { ...box, x:box.minX, y:box.minY,
          width:box.maxX-box.minX, height:box.maxY-box.minY };
        cfg.isInView = true;
      });
    }
  }

  // At a fitted overview every painted pixel is already on the canvas.
  // During a captured pan move that surface as a single compositor layer,
  // then publish one translation to G6. Never do this for a cropped view:
  // newly exposed labels outside the captured rectangle would be missing.
  function translateSurface(graph, view, dx, dy, constrained = false) {
    if (!Number.isFinite(dx) || !Number.isFinite(dy)) return false;
    let preview = view.surfacePan;
    if (!preview) {
      if (!(view.drawnNodes >= 8000) || view.clipped.size || view.exportDepth || !view.clipResult
        || graph.getZoom() > .1 || view.overviewMove || !view.cameraFit?.fits) return false;
      const surface = graph.get('canvas')?.get('el');
      if (!surface?.style || !('translate' in surface.style) || surface.style.translate) return false;
      const box = graph.get('group')?.getCanvasBBox?.();
      if (!valid(box) || box.minX < 1 || box.minY < 1 ||
        box.maxX > graph.getWidth()-1 || box.maxY > graph.getHeight()-1) return false;
      preview = view.surfacePan = { surface, graph, box, dx:0, dy:0,
        selection:surface.parentElement?.querySelector?.('.graph-selection-layer') };
    }
    const { box } = preview;
    const x = preview.dx+dx, y = preview.dy+dy;
    if (!constrained || (x+box.minX < graph.getWidth() && x+box.maxX > 0)) preview.dx=x;
    if (!constrained || (y+box.minY < graph.getHeight() && y+box.maxY > 0)) preview.dy=y;
    // The single-selection halo lives outside the Canvas. Multi-selection
    // outlines and hover rings are already part of the captured pixels.
    const shift = preview.dx + 'px ' + preview.dy + 'px';
    if (preview.selection) preview.selection.style.translate = shift;
    if (!view.gpu?.present(preview,preview.surface,preview.dx,preview.dy)) {
      view.gpu?.release(preview);
      preview.surface.style.translate = shift;
    }
    return true;
  }
  function finishSurface(view, commit) {
    const preview = view.surfacePan;
    if (!preview) return;
    view.gpu?.release(preview);
    view.surfacePan = null;
    preview.surface.style.translate = '';
    if (preview.selection) preview.selection.style.translate = '';
    if (commit && !preview.graph.destroyed && (preview.dx || preview.dy)) {
      const {graph, surface, dx, dy} = preview;
      const canvas = graph.get?.('canvas'), scene = graph.get?.('group');
      const ratio = canvas?.getPixelRatio?.() || 1;
      const copy = canvas?.get('refreshElements')?.length === 0
        && Math.abs(dx*ratio-Math.round(dx*ratio)) < .0001 && Math.abs(dy*ratio-Math.round(dy*ratio)) < .0001;
      graph.translate(dx,dy);
      // An integer physical-pixel translation of a complete frame requires
      // no new rasterization. Only consume the camera's own invalidation.
      const dirty = canvas?.get('refreshElements');
      if (copy && dirty?.length === 1 && dirty[0] === scene && scene.cfg) {
        const ctx=canvas.get('context'), viewport=canvas.getViewRange();
        ctx.save();
        try {
          ctx.resetTransform();
          ctx.globalCompositeOperation='copy';
          ctx.drawImage(surface,Math.round(dx*ratio),Math.round(dy*ratio));
        } finally { ctx.restore(); }
        // G6 already propagated the new matrix. Its dirty renderer also
        // needs the previous-paint rectangles in the new screen coordinates.
        function shift(group) {
          const cfg=group.cfg, b=cfg.cacheCanvasBBox;
          if (b) {
            b.minX+=dx; b.maxX+=dx; b.x=b.minX;
            b.minY+=dy; b.maxY+=dy; b.y=b.minY;
            cfg.isInView=intersects(b,viewport);
          }
          if (cfg.children) for (const child of cfg.children) shift(child);
        }
        shift(scene);
        scene.set('hasChanged',false);
        canvas.set('refreshElements',[]);
      }
    }
  }

  // G6 eagerly walks every descendant of the camera. Commit the active
  // window first, and refresh hidden groups within a small frame budget.
  // A group that enters the window or is measured earlier synchronizes on
  // demand. A later camera commit supersedes the previous iterator.
  function commitZoom(graph, view, matrix, current) {
    const scene=graph.get('group');
    view.syncHidden=null;
    withVisibleItems(graph,view,()=>{
      scene.setMatrix(matrix);
      if (!view.drawingSlice) return;
      deferHidden(view,current);
    });
  }
  function deferHidden(view,current) {
    const remaining=view.clipped.values();
    const sync=item=>{
      if (!view.clipped.has(item) || item.destroyed) return;
      const group=item.getContainer();
      const parent=group.get('parent').getTotalMatrix();
      if (group.get('parentMatrix')!==parent) group.applyMatrix(parent);
    };
    view.syncHidden=sync;
    function progress() {
      if (view.syncHidden!==sync || !current()) return;
      const until=root.performance.now()+2;
      do {
        const next=remaining.next();
        if (next.done) { view.syncHidden=null; return; }
        sync(next.value);
      } while (root.performance.now()<until);
      root.requestAnimationFrame(progress);
    }
    root.requestAnimationFrame(progress);
  }

  // G6 propagates translations to every descendant, including hidden groups.
  // Both Space and drag-canvas enter here for a single synchronous move.
  function pan(graph, view, move) {
    return withVisibleItems(graph, view, () => {
      if (view.drawingSlice) view.panDeferred = true;
      return move();
    });
  }
  function settlePan(view,current) {
    finishSurface(view, true);
    if (!view.panDeferred) return;
    view.panDeferred = false;
    // Items entering the window have already synchronized before show().
    // Hosts without a scoped scheduler complete the same work synchronously.
    if (current && view.clipped.size>=2000 && root.requestAnimationFrame) {
      deferHidden(view,current);
      return;
    }
    for (const item of view.clipped) {
      const group = item.getContainer();
      group.applyMatrix(group.get('parent').getTotalMatrix());
    }
  }

  // Store only world geometry in contiguous doubles. Native picking can
  // reject distant items without dereferencing every G6 display object.
  // The slot map preserves insertion order and permits single-item edits.
  function packedBounds(capacity) {
    let values=new Float64Array(4*capacity);
    const slots=new Map(), ids=[];
    function set(id,b) {
      let p=slots.get(id);
      if (p===undefined) {
        // Reclaim retired slots in insertion order before growing. Repeated
        // undo/redo must not retain an unbounded list of old membership IDs.
        if (ids.length*4===values.length && slots.size<ids.length) {
          let dest=0;
          for (const [key,src] of slots) {
            values.copyWithin(dest,src,src+4);
            ids[dest/4]=key;
            slots.set(key,dest);
            dest+=4;
          }
          ids.length=slots.size;
        }
        p=ids.length*4;
        if (p===values.length) {
          const next=new Float64Array(Math.max(16,values.length*2));
          next.set(values);
          values=next;
        }
        ids.push(id);
        slots.set(id,p);
      }
      values[p]=b.minX; values[p+1]=b.minY;
      values[p+2]=b.maxX; values[p+3]=b.maxY;
    }
    function get(id) {
      const p=slots.get(id);
      if (p===undefined) return;
      return {minX:values[p],minY:values[p+1],maxX:values[p+2],maxY:values[p+3]};
    }
    function collect(area,result) {
      for (let p=0;p<ids.length*4;p+=4) {
        if (values[p]<=area.maxX && values[p+2]>=area.minX
          && values[p+1]<=area.maxY && values[p+3]>=area.minY) result.add(ids[p/4]);
      }
    }
    function remove(id) {
      const p=slots.get(id);
      if (p===undefined) return;
      slots.delete(id);
      ids[p/4]=undefined;
      values[p]=Infinity;
      values[p+2]=-Infinity;
    }
    return {set,get,remove,collect,keys:()=>slots.keys(),has:id=>slots.has(id)};
  }

  function build({ nodes = [], edges = [], live }) {
    const nodeBounds = packedBounds(live ? live.nodes.size : nodes.length);
    const edgeBounds = packedBounds(live ? live.edges.size : edges.length);
    let extent=null, version=0, nearby=null;
    function putNode(n) {
      if (!finite(n.x) || !finite(n.y)) return;
      const radius = Math.max(16, (finite(n.size) ? n.size : 48) / 2) + 8;
      nodeBounds.set(n.id, union({ minX: n.x - radius, minY: n.y - radius, maxX: n.x + radius, maxY: n.y + radius },n.bounds));
      extent=extent?union(extent,nodeBounds.get(n.id)):nodeBounds.get(n.id);
    }
    function putEdge(e,lookup) {
      const a = lookup(e.source), b = lookup(e.target);
      if (!a || !b || !nodeBounds.has(e.source) || !nodeBounds.has(e.target)) return;
      // Include control points and a generous quadratic/loop/arrow envelope.
      const points = [a, b, ...(e.controlPoints || []).filter(p => finite(p.x) && finite(p.y))];
      const pad = Math.max(100, Math.hypot(a.x - b.x, a.y - b.y) * 0.3);
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const p of points) { minX = Math.min(minX, p.x); maxX = Math.max(maxX, p.x); minY = Math.min(minY, p.y); maxY = Math.max(maxY, p.y); }
      if (finite(e.lx) && finite(e.ly)) {
        minX = Math.min(minX, e.lx - (e.bw || 300) / 2); maxX = Math.max(maxX, e.lx + (e.bw || 300) / 2);
        minY = Math.min(minY, e.ly - (e.bh || 80) / 2); maxY = Math.max(maxY, e.ly + (e.bh || 80) / 2);
      }
      const bounds = union(union({ minX: minX - pad, minY: minY - pad, maxX: maxX + pad, maxY: maxY + pad }, e.bounds), e.labelBounds);
      edgeBounds.set(edgeKeyPart(e.source) + '=>' + edgeKeyPart(e.target), bounds);
      extent=extent?union(extent,bounds):bounds;
    }
    if (live) {
      for (const item of live.nodes.values()) putNode(live.measureNode(item));
      const lookup=id=>live.nodes.get(id)?.getModel();
      for (const [key,item] of live.edges) putEdge(live.measureEdge(key,item),lookup);
    } else {
      const byId=new Map();
      for (const n of nodes) { putNode(n); byId.set(n.id,n); }
      const lookup=id=>byId.get(id);
      for (const e of edges) putEdge(e,lookup);
    }
    // The overall extent can stay conservative, just as for a drag. The
    // per-item entries and the candidate window must be current immediately.
    function patch(changedNodes,changedEdges,resolve,removedNodes=[],removedEdges=[]) {
      nearby=null;
      version++;
      for (const key of removedEdges) edgeBounds.remove(key);
      for (const id of removedNodes) nodeBounds.remove(id);
      for (const n of changedNodes) putNode(n);
      for (const e of changedEdges) putEdge(e,resolve);
    }
    // Consecutive wheel steps usually narrow the last reading window.
    // Retain a bounded independent candidate list in insertion order.
    function query(viewport, padding = 0) {
      if (!viewport || !['minX','minY','maxX','maxY'].every(k => finite(viewport[k]))
        || viewport.maxX <= viewport.minX || viewport.maxY <= viewport.minY) {
        return { nodeIds: new Set(nodeBounds.keys()), edgeKeys: new Set(edgeBounds.keys()) };
      }
      const p = finite(padding) ? Math.max(0, padding) : 0;
      const area = { minX: viewport.minX - p, minY: viewport.minY - p, maxX: viewport.maxX + p, maxY: viewport.maxY + p };
      const nodeIds = new Set(), edgeKeys = new Set();
      if (nearby && nearby.area.minX<=area.minX && nearby.area.minY<=area.minY
        && nearby.area.maxX>=area.maxX && nearby.area.maxY>=area.maxY) {
        for (const id of nearby.nodes) if (intersects(nodeBounds.get(id),area)) nodeIds.add(id);
        for (const id of nearby.edges) if (intersects(edgeBounds.get(id),area)) edgeKeys.add(id);
      } else {
        nodeBounds.collect(area,nodeIds);
        edgeBounds.collect(area,edgeKeys);
        nearby = nodeIds.size+edgeKeys.size<=2048 ? {area,nodes:[...nodeIds],edges:[...edgeKeys]} : null;
      }
      return { nodeIds, edgeKeys };
    }
    function include(kind,id,bounds) {
      const map=kind==='node'?nodeBounds:edgeBounds;
      if (valid(bounds) && map.has(id)) replace(kind,id,union(map.get(id),bounds));
    }
    // Drag updates only the moved groups. The extent may remain conservative
    // until the next complete rebuild, but each queried item has fresh bounds.
    function replace(kind,id,bounds,labelBounds) {
      if (!valid(bounds)) return null;
      const map=kind==='node'?nodeBounds:edgeBounds, next=union(bounds,labelBounds);
      map.set(id,next); version++; nearby=null;
      extent=extent?union(extent,next):next;
      return next;
    }
    function containsAll(viewport,padding=0) {
      if(!valid(viewport) || viewport.maxX<=viewport.minX || viewport.maxY<=viewport.minY) return false;
      if(!extent) return true;
      const p=finite(padding)?Math.max(0,padding):0;
      return viewport.minX-p<=extent.minX && viewport.maxX+p>=extent.maxX
        && viewport.minY-p<=extent.minY && viewport.maxY+p>=extent.maxY;
    }
    return Object.freeze({ query, include, replace, patch, containsAll, get version() { return version; } });
  }
  root.FundsGraphViewport = Object.freeze({ build, intersects, textScale, labelEdge, setPrinting, queueLabel, prepareItem, createHitIndex, pickNearby, setReadingOrder, withVisibleItems, prepareLabel, raiseLabel, layerEdgeLabels, drawZoomDetail, drawLocalArcs, commitZoom, pan, settlePan, translateSurface, finishSurface, drawOverviewRegion });
})(typeof window === 'undefined' ? globalThis : window);
