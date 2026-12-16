/* Binding-scoped graph selection and geometry-only group movement. */
(function (global) {
  'use strict';
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const asIds = values => new Set(Array.from(values || [], String));
  const modelOf = item => {
    // G6 can emit geometry events after removal but before the host rebinds.
    if (!item || item.destroyed) return undefined;
    try { return item.getModel?.(); } catch (_) { return undefined; }
  };
  const itemId = item => modelOf(item)?.id == null ? null : String(modelOf(item).id);

  function create(options) {
    const graph = options?.graph, container = options?.container;
    if (!graph || !container) throw new TypeError('FundsGraphSelection requires a graph and container');
    const document = container.ownerDocument || global.document;
    const context = options.context, ids = asIds(options.ids);
    const selectionColor = typeof options.selectionColor === 'function' ? options.selectionColor : () => '#66d9ef';
    const current = () => !destroyed && !graph.destroyed && (!options.isCurrent || options.isCurrent(context));
    const interactive = () => !options.canInteract || options.canInteract();
    const layer = document.createElement('div');
    layer.className = 'graph-selection-layer'; layer.setAttribute('aria-hidden', 'true');
    Object.assign(layer.style, { position: 'absolute', inset: '0', overflow: 'hidden', pointerEvents: 'none' });
    container.appendChild(layer);
    const oldTabindex = container.getAttribute('tabindex');
    if (oldTabindex === null) container.setAttribute('tabindex', '0');
    const media = global.matchMedia?.('(prefers-reduced-motion: reduce)');
    const halos = new Map(), styled = new Map(), outlines = new Map(), graphEvents = [];
    let hovered = new Set(), feedbackTargets = new Set(), overviewHover = null;
    let spaceHeld = false, pan = null;
    const panMode = () => spaceHeld || !!pan;

    function updatePanCursor() {
      if (panMode()) container.classList.add('graph-pan-mode');
      else container.classList.remove('graph-pan-mode');
    }
    function releasePanKey(event) {
      if (!spaceHeld || event.key !== ' ') return;
      spaceHeld = false;
      updatePanCursor();
    }
    function finishPan(event) {
      if (!pan || event && event.pointerId !== pan.id) return;
      const { id } = pan;
      pan = null;
      if (current()) options.onPanEnd?.();
      if (container.hasPointerCapture?.(id)) container.releasePointerCapture(id);
      updatePanCursor();
    }
    function resetPan() {
      if (!panMode()) return;
      spaceHeld = false;
      finishPan();
      updatePanCursor();
    }
    function startPan(event) {
      if (!spaceHeld || pan || drag || options.otherEditActive?.() || event.button !== 0 || !current() || !interactive() || modalOpen()) return;
      // Capture before G6 can treat the hit shape as a node, bend or amount.
      container.setPointerCapture(event.pointerId);
      pan = { id:event.pointerId, x:event.clientX, y:event.clientY };
      event.preventDefault();
      event.stopImmediatePropagation();
    }
    function movePan(event) {
      if (!pan || pan.id !== event.pointerId) return;
      if (!current() || !interactive() || !(event.buttons & 1)) { finishPan(event); return; }
      const dx = event.clientX - pan.x, dy = event.clientY - pan.y;
      if (options.translatePan) options.translatePan(dx, dy);
      else graph.translate(dx, dy);
      pan.x = event.clientX;
      pan.y = event.clientY;
    }
    let nodes = new Map(), drag = null, destroyed = false, notifying = false, visualsVisible = true,
      suppressUntil = 0, commitCount = 0, lastCommitMs = 0;

    function notify() {
      if (notifying) return;
      notifying = true;
      try { options.onChange?.({ ids: new Set(ids), count: ids.size }); } finally { notifying = false; }
    }
    function getNodes() {
      const index = new Map();
      for (const item of graph.getNodes?.() || []) {
        const id = itemId(item);
        if (id !== null) index.set(id, item);
      }
      return index;
    }
    function node(id) { return nodes.get(String(id)); }
    function focus() { try { container.focus?.({ preventScroll: true }); } catch (_) { container.focus?.(); } }
    function motionAllowed() { return visualsVisible && !drag?.started && !media?.matches && !document.hidden; }
    function modalOpen() {
      return [...(document.querySelectorAll?.('.modal, [role="dialog"], dialog[open]') || [])].some(element => {
        if (element.hidden || element.getAttribute?.('aria-hidden') === 'true' || element.style?.display === 'none') return false;
        const style = global.getComputedStyle?.(element);
        return !style || (style.display !== 'none' && style.visibility !== 'hidden');
      });
    }
    function editing(target) {
      return !!target?.closest?.('input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="textbox"], [role="dialog"], .modal');
    }
    function eventSource(event) { return event?.originalEvent || event?.event || event || {}; }
    function modifier(event) { const source = eventSource(event); return !!(source.ctrlKey || source.metaKey || event?.ctrlKey || event?.metaKey); }
    function stop(event) { event?.preventDefault?.(); eventSource(event).preventDefault?.(); }

    // G6's circle selected style otherwise supplies a white fill. Override only
    // the item state cache; source styles, role shadows and photo models survive.
    function setSelected(item, selected) {
      if (!item || item.destroyed) { styled.delete(item); return; }
      if (selected && item.passive && ids.size>=50) {
        styled.set(item,item.get('styles'));
      } else if (selected) {
        const styles = item.get?.('styles') || {};
        if (!styled.has(item)) styled.set(item, styles);
        const model = modelOf(item), attrs = item.getKeyShape?.()?.attr?.() || {};
        const preserved = {};
        for (const key of ['fill', 'stroke', 'lineWidth', 'lineDash', 'strokeOpacity',
          'shadowColor', 'shadowBlur', 'shadowOffsetX', 'shadowOffsetY', 'img', 'opacity', 'fillOpacity']) {
          if (attrs[key] !== undefined) preserved[key] = attrs[key];
          if (model?.style?.[key] !== undefined) preserved[key] = model.style[key];
        }
        item.set?.('styles', { ...styles, selected: { ...styles.selected, ...preserved,
          'text-shape': { ...styles.selected?.['text-shape'], fontWeight: model.labelCfg?.style?.fontWeight || 'normal' },
          shadowBlur: preserved.shadowBlur ?? 0, shadowColor: preserved.shadowColor ?? 'transparent',
          shadowOffsetX: preserved.shadowOffsetX ?? 0, shadowOffsetY: preserved.shadowOffsetY ?? 0,
          stroke: preserved.stroke ?? 'transparent', lineWidth: preserved.lineWidth ?? 0 } });
      }
      graph.setItemState?.(item, 'selected', selected);
      if (selected) syncOutline(item);
      else {
        removeOutline(item);
        if (styled.has(item)) { item.set?.('styles', styled.get(item)); styled.delete(item); }
      }
    }
    function removeOutline(item) {
      if (item?.passive && !item.destroyed) item.setBulkOutline(null);
      const outline = outlines.get(item)?.shape;
      if (outline && !outline.destroyed) outline.remove?.();
      outlines.delete(item);
    }
    function syncOutline(item) {
      const model = modelOf(item);
      if (!model) { const existed = outlines.has(item); removeOutline(item); return existed; }
      const size = sizeOf(model), border = model.style?.lineWidth ?? item.getKeyShape?.()?.attr?.()?.lineWidth ?? 0;
      const color = selectionColor() || '#66d9ef';
      if (item.passive && ids.size>=50 && ids.has(itemId(item))) {
        // A bulk selection must not inflate the entire graph into fully
        // editable shapes merely to paint a two-unit selection stroke.
        outlines.set(item,null);
        return item.setBulkOutline(visualsVisible && !feedbackTargets.has(itemId(item)) ? color : null);
      }
      const gap = Math.max(3, (finite(border) ? border : 0) / 2 + 2);
      const type = ['rect', 'diamond', 'ellipse'].includes(model.type) ? model.type : 'circle';
      const radius = Math.max(size.width, size.height) / 2 + gap;
      const rx = type === 'circle' ? radius : size.width / 2 + gap;
      const ry = type === 'circle' ? radius : size.height / 2 + gap;
      let outline = outlines.get(item), changed = false;
      if (outline && (outline.shape.destroyed || outline.type !== type)) { removeOutline(item); outline = null; }
      const geometry = () => {
        if (type === 'ellipse') return { x:0, y:0, rx, ry };
        if (type === 'rect') return { x:-rx, y:-ry, width:rx*2, height:ry*2, radius:2 };
        if (type === 'diamond') return { path:[['M',0,-ry],['L',rx,0],['L',0,ry],['L',-rx,0],['Z']] };
        return { x:0, y:0, r:radius };
      };
      if (!outline) {
        // Role borders remain untouched. A single selection uses its DOM ring;
        // multi-selection and hover use this static Canvas contour instead.
        const shape = item.getContainer?.()?.addShape?.(type === 'diamond' ? 'path' : type, { name: 'funds-selection-outline', capture: false,
          attrs: { ...geometry(), stroke: color, lineWidth: 2, fill: null, shadowBlur: 0, lineJoin:'round' } });
        if (!shape) return false;
        outline = { shape, type, rx, ry, color, visible: true }; outlines.set(item, outline); changed = true;
      }
      if (outline.rx !== rx || outline.ry !== ry) { outline.shape.attr?.(geometry()); outline.rx = rx; outline.ry = ry; changed = true; }
      if (outline.color !== color) { outline.shape.attr?.({ stroke: color }); outline.color = color; changed = true; }
      const selected = ids.has(itemId(item)), opacity = selected ? 1 : .5, lineWidth = selected ? 2 : 1.25;
      if (outline.opacity !== opacity || outline.lineWidth !== lineWidth) {
        outline.shape.attr?.({ opacity, lineWidth }); outline.opacity = opacity; outline.lineWidth = lineWidth; changed = true;
      }
      const visible = visualsVisible && !feedbackTargets.has(itemId(item)) && !(selected && ids.size === 1);
      if (outline.visible !== visible) {
        if (visible) outline.shape.show?.(); else outline.shape.hide?.();
        outline.visible = visible; changed = true;
      }
      return changed;
    }
    function withPaint(work) {
      const previous = graph.get?.('autoPaint');
      graph.setAutoPaint?.(false);
      try { work(); } finally { graph.setAutoPaint?.(previous === undefined ? true : previous); }
      graph.paint?.();
    }
    function applySelection(previous) {
      withPaint(() => {
        for (const id of previous) if (!ids.has(id)) setSelected(node(id), false);
        for (const id of ids) if (!previous.has(id)) setSelected(node(id), true);
      });
    }
    function removeHalos() {
      for (const halo of halos.values()) halo.remove();
      halos.clear();
    }
    function pauseMotion() {
      const allowed = motionAllowed();
      for (const halo of halos.values()) {
        const ring = halo.firstElementChild;
        if (allowed && !ring.classList.contains('graph-selection-breathe')) {
          // Resuming the one active ring does not require a JavaScript timer.
          ring.style.animationDelay = `-${Date.now() % 1800}ms`;
          ring.classList.add('graph-selection-breathe');
        } else if (!allowed) ring.classList.remove('graph-selection-breathe');
      }
    }
    function sizeOf(model) {
      const value = model?.size;
      return Array.isArray(value) ? { width: finite(value[0]) ? value[0] : 32, height: finite(value[1]) ? value[1] : value[0] || 32 }
        : { width: finite(value) ? value : 32, height: finite(value) ? value : 32 };
    }
    function project(x, y) { return graph.getCanvasByPoint?.(x, y) || { x, y }; }
    function dimensions() { return { width: container.clientWidth || 0, height: container.clientHeight || 0 }; }
    function refresh() {
      if (!current()) {
        cancelDrag(true); removeHalos();
        for (const item of outlines.keys()) removeOutline(item);
        return;
      }
      let outlineChanged = false;
      const decorated = new Set([...ids, ...hovered]);
      for (const [item] of outlines) if (!decorated.has(itemId(item))) { removeOutline(item); outlineChanged = true; }
      for (const id of decorated) outlineChanged = syncOutline(node(id)) || outlineChanged;
      if (outlineChanged) graph.paint?.();
      positionHalo();
    }
    // At overview scale a Canvas outline can be narrower than one pixel.
    // Project a single pointer-transparent cue, without enlarging hit areas.
    function positionOverviewHover(scale=1,dx=0,dy=0) {
      if (visualsVisible && current() && !drag && !panMode() && !ids.size && hovered.size===1) {
        const id=hovered.values().next().value, model=modelOf(node(id));
        if (model && !feedbackTargets.has(id)) {
          const {width,height}=sizeOf(model), zoom=Math.abs(graph.getZoom?.() || 1)*scale;
          if (Math.max(width,height)*zoom<5) {
            const pos=project(model.x,model.y), x=pos.x*scale+dx, y=pos.y*scale+dy;
            if (x>=0 && y>=0 && x<container.clientWidth && y<container.clientHeight) {
              if (!overviewHover) {
                overviewHover=document.createElement('div');
                overviewHover.className='graph-overview-hover';
                layer.appendChild(overviewHover);
              }
              overviewHover.style.left=x+'px';
              overviewHover.style.top=y+'px';
              return;
            }
          }
        }
      }
      overviewHover?.remove();
      overviewHover=null;
    }
    function positionHalo(scale=1, dx=0, dy=0) {
      positionOverviewHover(scale,dx,dy);
      if (!current() || !visualsVisible || ids.size !== 1 || feedbackTargets.has([...ids][0])) { removeHalos(); return; }
      const zoom = Math.abs(graph.getZoom?.() || 1)*scale, { width, height } = dimensions();
      for (const [id, halo] of halos) if (!ids.has(id)) { halo.remove(); halos.delete(id); }
      for (const id of ids) {
        const model = modelOf(node(id));
        if (!model || !finite(model.x) || !finite(model.y)) { halos.get(id)?.remove(); halos.delete(id); continue; }
        const origin = project(model.x, model.y), size = sizeOf(model);
        const point = {x:origin.x*scale+dx, y:origin.y*scale+dy};
        const outline = outlines.get(node(id));
        const w = Math.max(0.5, (outline?.rx ?? size.width / 2 + 4) * 2 * zoom);
        const h = Math.max(0.5, (outline?.ry ?? size.height / 2 + 4) * 2 * zoom);
        if (!finite(point.x) || !finite(point.y) || point.x + w / 2 < 0 || point.y + h / 2 < 0 || point.x - w / 2 > width || point.y - h / 2 > height) {
          halos.get(id)?.remove(); halos.delete(id); continue;
        }
        let halo = halos.get(id);
        if (!halo) {
          halo = document.createElement('div'); halo.className = 'graph-selection-halo';
          const ring = document.createElement('div'); ring.className = 'graph-selection-ring';
          halo.appendChild(ring); layer.appendChild(halo); halos.set(id, halo);
          Object.assign(halo.style, { position: 'absolute', pointerEvents: 'none', transform: 'translate(-50%, -50%)' });
        }
        Object.assign(halo.style, { left: `${point.x}px`, top: `${point.y}px`, width: `${w}px`, height: `${h}px` });
        const ring = halo.firstElementChild;
        const type = outline?.type || 'circle';
        const full = Math.min(w,h) >= 20;
        const weight = Math.max(.5,Math.min(2,1.5*zoom)) * (type==='diamond' ? Math.SQRT2 : 1);
        if (ring.getAttribute('data-shape') !== type) ring.setAttribute('data-shape',type);
        if (ring.getAttribute('data-depth') !== String(full)) ring.setAttribute('data-depth',String(full));
        ring.style.borderWidth = `${weight}px`;
      }
      pauseMotion();
    }
    function setHover(values = []) {
      if (!current()) return;
      // A hover only changes the old and new endpoints. Selected contours
      // already take precedence, even if the entire graph is selected.
      const previous = hovered;
      hovered = new Set([...asIds(values)].filter(id => nodes.has(id)));
      positionOverviewHover();
      let changed = false;
      for (const id of previous) {
        if (hovered.has(id) || ids.has(id)) continue;
        removeOutline(node(id));
        changed = true;
      }
      for (const id of hovered) {
        if (!previous.has(id) && !ids.has(id)) changed = syncOutline(node(id)) || changed;
      }
      if (changed) graph.paint?.();
    }
    function setFeedbackTargets(values = []) {
      if (!current()) return;
      feedbackTargets = asIds(values); refresh();
    }
    function setVisualsVisible(visible) {
      if (!current()) return false;
      const next = Boolean(visible);
      if (visualsVisible === next) return true;
      visualsVisible = next;
      layer.hidden = !next; layer.style.visibility = next ? '' : 'hidden';
      withPaint(() => { for (const id of ids) syncOutline(node(id)); });
      refresh();
      return true;
    }
    function replace(next, openItem, cancelPending = true) {
      if (!current()) return false;
      if (cancelPending) cancelDrag(false);
      if (!current()) return false;
      const previous = new Set(ids);
      ids.clear(); for (const id of next) if (nodes.has(id)) ids.add(id);
      const changed = ids.size !== previous.size || [...ids].some(id => !previous.has(id));
      if (changed) { applySelection(previous); refresh(); notify(); }
      if (openItem) options.onPrimary?.(openItem);
      return changed;
    }
    function select(id, { toggle = false, open = false, foreground = false } = {}) {
      const item = node(id); if (!item || !current()) return false;
      const key = String(id), next = toggle ? new Set(ids) : new Set();
      if (toggle && next.has(key)) next.delete(key); else next.add(key);
      const changed = replace(next, open && !toggle ? item : null);
      if (foreground && !toggle && current() && ids.size === 1 && ids.has(key)) options.onForeground?.(item);
      return changed;
    }
    function clear() {
      const changed = replace(new Set());
      // Edge details can remain open with no selected nodes. A clear command
      // still tells the host to dismiss those details, without repainting nodes.
      if (!changed && current()) notify();
      return changed;
    }
    function rebind(nextIds = ids, updateModels) {
      if (!current()) { cancelDrag(true); removeHalos(); return; }
      cancelDrag(false);
      if (!current()) return;
      const next = asIds(nextIds), previous = new Set(ids);
      hovered.clear(); feedbackTargets.clear();
      withPaint(() => {
        for (const item of styled.keys()) setSelected(item, false);
        // Refresh business-role styles between removing and restoring the
        // selection decoration, so its base-style cache cannot revive old roles.
        if (typeof updateModels === 'function') updateModels();
        nodes = getNodes(); ids.clear();
        for (const id of next) if (nodes.has(id)) { ids.add(id); setSelected(node(id), true); }
      });
      refresh();
      if (ids.size !== previous.size || [...ids].some(id => !previous.has(id))) notify();
    }
    // Compatibility MouseEvents round coordinates to CSS pixels. Keep
    // the matching primary mouse sample for slow movement at high zoom.
    let pointerSample = null;
    function cancelPointer(event) {
      if (!drag || event.isPrimary === false || (event.pointerType && event.pointerType !== 'mouse') || (drag.pointerId != null && event.pointerId !== drag.pointerId)) return;
      cancelDrag(false);
    }
    function lostNodeCapture(event) {
      const active = drag;
      if (!active || active.capture !== event.target || active.pointerId !== event.pointerId) return;
      const surface = active.capture;
      surface.removeEventListener('lostpointercapture', lostNodeCapture);
      active.capture = null;
      // Chromium can drop capture before mouseup. Only a live primary
      // mouse still held over this canvas may recover once. Never resume
      // after release, blur, revocation or a second loss.
      if ((event.buttons & 1) && event.isPrimary !== false && event.pointerType === 'mouse'
        && !active.recaptured && current() && !document.hidden && document.hasFocus?.() !== false
        && surface.isConnected !== false && !modalOpen()
        && (!document.elementFromPoint || document.elementFromPoint(event.clientX,event.clientY) === surface)) {
        active.recaptured = true;
        captureNodePointer(active);
        if (active.capture) return;
      }
      finishDrag(false);
    }
    function captureNodePointer(active) {
      const surface=active.surface, id=active.pointerId;
      if (id==null || !surface?.setPointerCapture || !surface.hasPointerCapture) return;
      try { surface.setPointerCapture(id); }
      catch (error) {
        // A delayed compatibility mouse event can outlive its pointer.
        if (error.name==='NotFoundError' || error.name==='InvalidStateError') return;
        throw error;
      }
      if (!surface.hasPointerCapture(id)) return;
      active.capture=surface;
      surface.addEventListener('lostpointercapture',lostNodeCapture);
    }
    function rememberPointer(event) {
      if (event.pointerType !== 'mouse' || event.isPrimary === false) return;
      pointerSample = {pointerId:event.pointerId,type:event.type, time:event.timeStamp, x:event.clientX, y:event.clientY};
    }
    function matchingPointer(source) {
      const sample=pointerSample;
      return sample && sample.time===source.timeStamp && sample.type.replace('pointer','mouse')===source.type
        && Math.abs(sample.x-source.clientX)<1 && Math.abs(sample.y-source.clientY)<1 ? sample : null;
    }
    function toWorld(event) {
      const source = eventSource(event), sample = matchingPointer(source);
      const x = sample ? sample.x : finite(source.clientX) ? source.clientX : event?.clientX;
      const y = sample ? sample.y : finite(source.clientY) ? source.clientY : event?.clientY;
      if (!finite(x) || !finite(y)) return null;
      const point = graph.getPointByClient?.(x, y);
      if (point && finite(point.x) && finite(point.y)) return { x: point.x, y: point.y, clientX: x, clientY: y };
      const rect = container.getBoundingClientRect(), zoom = graph.getZoom?.() || 1;
      return { x: (x - rect.left) / zoom, y: (y - rect.top) / zoom, clientX: x, clientY: y };
    }
    function removeDragListeners() {
      pointerSample = null;
      global.removeEventListener?.('pointercancel', cancelPointer, true);
      global.removeEventListener?.('pointermove', rememberPointer, true);
      global.removeEventListener?.('pointerup', rememberPointer, true);
      global.removeEventListener?.('mousemove', onMouseMove);
      global.removeEventListener?.('mouseup', onMouseUp);
      global.removeEventListener?.('blur', onWindowBlur);
      global.removeEventListener?.('mouseout', onWindowExit);
    }
    function takeScene(active) {
      const group = graph.get?.('group');
      if (!group?.getMatrix || !group.setMatrix || !graph.refreshPositions || active.starts.size !== nodes.size) return;
      const matrix = group.getMatrix();
      active.scene = { group, matrix: matrix ? Array.from(matrix) : null, zoom: Math.abs(graph.getZoom?.() || 1), x: 0, y: 0 };
    }
    function restoreScene(active) {
      const scene = active.scene;
      if (!scene) return;
      if (scene.x || scene.y) scene.group.setMatrix(scene.matrix);
      scene.x = 0; scene.y = 0;
      options.onSceneMove?.({ restored: true });
    }
    function commitPositions(active, dx, dy) {
      if (!current()) return false;
      const deltaX = dx - active.appliedX, deltaY = dy - active.appliedY;
      if (!deltaX && !deltaY) return false;
      const startTime = global.performance?.now?.() ?? Date.now();
      withPaint(() => {
        restoreScene(active);
        const preview = !!active.scene;
        options.onBeforeMove?.({ ids: new Set(active.ids), dx: deltaX, dy: deltaY, offsetX: dx, offsetY: dy, preview });
        if (!current()) return;
        const edges = new Set();
        for (const [id, start] of active.starts) {
          const item = node(id), model = modelOf(item);
          if (!model || item.destroyed) continue;
          const point = { x: start.x + dx, y: start.y + dy };
          if (preview) { model.x = point.x; model.y = point.y; }
          else if (item.updatePosition) {
            item.updatePosition(point);
            for (const edge of item.getEdges?.() || []) edges.add(edge);
          } else graph.updateItem?.(item, point);
        }
        if (preview) graph.refreshPositions();
        // The host computes new curve controls and fits the label in the same
        // pass. Refreshing here first would calculate the old curve as well.
        if (options.onAfterMove) options.onAfterMove({ ids: new Set(active.ids), preview, edges });
        else if (!preview) for (const edge of edges) if (!edge.destroyed) edge.refresh?.();
      });
      if (!current()) return false;
      commitCount += 1; lastCommitMs = Math.max(0, (global.performance?.now?.() ?? Date.now()) - startTime);
      active.appliedX = dx; active.appliedY = dy; refresh();
      return true;
    }
    function moveDragFrame(active) {
      if (drag !== active || !current()) return;
      const scene = active.scene;
      if (!scene) { commitPositions(active, active.dx, active.dy); return; }
      const x = active.dx * scene.zoom, y = active.dy * scene.zoom;
      if (x === scene.x && y === scene.y) return;
      let matrix = scene.matrix;
      if (x || y) {
        matrix = matrix ? matrix.slice() : [1,0,0,0,1,0,0,0,1];
        matrix[6] += x; matrix[7] += y;
      }
      scene.x = x; scene.y = y;
      withPaint(() => {
        scene.group.setMatrix(matrix);
        options.onSceneMove?.({ restored: false });
      });
    }
    function scheduleDragFrame(active) {
      if (!active.coalesce || typeof global.requestAnimationFrame !== 'function') { moveDragFrame(active); return; }
      if (active.frame != null) return;
      active.frame = global.requestAnimationFrame(() => {
        active.frame = null; moveDragFrame(active);
      });
    }
    function updateDrag(event) {
      if (!drag) return;
      if (!current()) { cancelDrag(true); return; }
      if (!drag.started && !interactive()) { cancelDrag(false); return; }
      const point = toWorld(event); if (!point) return;
      if (!drag.started && Math.hypot(point.clientX - drag.start.clientX, point.clientY - drag.start.clientY) < 4) return;
      if (!drag.started) {
        const active = drag;
        if (!ids.has(active.id)) replace(new Set([active.id]), null, false);
        if (!current() || drag !== active) { cancelDrag(true); return; }
        active.ids = new Set(ids); active.starts = new Map();
        for (const id of active.ids) {
          const model = modelOf(node(id));
          if (finite(model?.x) && finite(model?.y)) active.starts.set(id, { x: model.x, y: model.y });
        }
        active.coalesce = active.ids.size >= 50 || (node(active.id)?.getEdges?.()?.length || 0) >= 50;
        active.started = true;
        if (event.type==='mousemove') captureNodePointer(active);
        if (active.coalesce) takeScene(active);
        if (active.ids.size === 1) options.onForeground?.(node(active.id));
        options.onMoveStart?.({ ids: new Set(active.ids), preview: !!active.scene });
        if (!current()) { cancelDrag(true); return; }
      }
      const active = drag;
      const scene = active.scene;
      const dx = scene ? (point.clientX - active.start.clientX) / scene.zoom : point.x - active.start.x;
      const dy = scene ? (point.clientY - active.start.clientY) / scene.zoom : point.y - active.start.y;
      if (dx !== active.dx || dy !== active.dy) {
        active.dx = dx; active.dy = dy;
        scheduleDragFrame(active);
      }
      stop(event);
    }
    function finishDrag(cancelled, stale = false) {
      const active = drag; drag = null; removeDragListeners();
      if (!active) return;
      if (active.capture) {
        active.capture.removeEventListener('lostpointercapture',lostNodeCapture);
        if (active.capture.hasPointerCapture(active.pointerId)) active.capture.releasePointerCapture(active.pointerId);
      }
      if (active.frame != null) global.cancelAnimationFrame?.(active.frame);
      if (!active.started) return;
      suppressUntil = Date.now() + 400;
      if (stale || !current()) return;
      const moved = !cancelled && !!(active.dx || active.dy);
      if (moved) commitPositions(active, active.dx, active.dy);
      else if (active.scene) {
        if (active.scene.x || active.scene.y) withPaint(() => restoreScene(active));
        else restoreScene(active);
      } else commitPositions(active, 0, 0);
      options.onMoveEnd?.({ ids: new Set(active.ids), moved, dx: cancelled ? 0 : active.dx, dy: cancelled ? 0 : active.dy,
        preview: !!active.scene, cancelled, committed: moved });
      refresh();
    }
    function cancelDrag(stale) { finishDrag(true, stale); }
    function capturedMove(event) {
      // After the threshold and capture, only the held node owns this
      // movement. Do not let the Canvas adapter synthesize hover/drag for
      // the graph underneath it. Release and cancellation still bubble.
      if (!drag?.started || !drag.capture || drag.capture!==event.target || event.buttons!==1
        || !drag.capture.hasPointerCapture(drag.pointerId) || !options.ownsMove?.() || !current()) return;
      event.stopPropagation();
      updateDrag(event);
    }
    function onMouseMove(event) {
      // The browser can miss mouseup when the pointer is released outside its
      // surface. A later move without the primary button is a completed drag,
      // not an explicit cancellation: retain the last held-button position.
      if (typeof event.buttons === 'number' && !(event.buttons & 1)) { finishDrag(false); return; }
      updateDrag(event);
    }
    function onMouseUp(event) {
      if (event.button != null && event.button !== 0) return;
      if (drag && !drag.started && !interactive()) { cancelDrag(false); return; }
      if (drag && current()) updateDrag(event);
      finishDrag(false);
    }
    // Losing pointer delivery is completion at the last valid drag position.
    // Only an explicit cancellation restores geometry; a revoked binding is
    // still rejected inside finishDrag before any preview can be committed.
    function onWindowBlur() { finishDrag(false); }
    function onWindowExit(event) {
      if (event.relatedTarget!==null) return;
      if ((event.buttons & 1) && drag?.capture?.hasPointerCapture(drag.pointerId)) return;
      finishDrag(false);
    }
    function onContainerMouseDown(event) {
      if (!current() || !interactive() || (event.button != null && event.button !== 0) || editing(event.target) || modalOpen()) return;
      // A fresh native gesture cannot be the previous drag's generated click.
      // Capture also covers modifier presses and blank-canvas mousedown events.
      suppressUntil = 0;
    }
    function onMouseDown(event) {
      if (panMode() || drag || options.otherEditActive?.() || options.canDrag?.(event) === false || !current() || !interactive() || modifier(event) || editing(eventSource(event).target) || modalOpen()) return;
      const source = eventSource(event);
      if (source.button != null && source.button !== 0) return;
      const id = itemId(event.item), start = toWorld(event); if (!node(id) || !start) return;
      focus();
      drag = { id, start, pointerId:pointerSample?.pointerId, surface:matchingPointer(source) ? source.target : null, started: false, dx: 0, dy: 0, appliedX: 0, appliedY: 0 };
      global.addEventListener?.('pointercancel', cancelPointer, true);
      global.addEventListener?.('pointermove', rememberPointer, true);
      global.addEventListener?.('pointerup', rememberPointer, true);
      global.addEventListener?.('mousemove', onMouseMove);
      global.addEventListener?.('mouseup', onMouseUp);
      global.addEventListener?.('blur', onWindowBlur);
      global.addEventListener?.('mouseout', onWindowExit);
    }
    function suppressClick() { return Date.now() < suppressUntil; }
    function onNodeClick(event) {
      // G6 may emit click from canvas mouseup before our window mouseup, with
      // a larger movement threshold. The active drag owns that whole gesture.
      if (panMode() || drag?.started || options.otherEditActive?.() || (eventSource(event).button != null && eventSource(event).button !== 0) || !current() || !interactive() || suppressClick() || editing(eventSource(event).target) || modalOpen()) return;
      if (options.canDrag?.(event) === false) return;
      const toggle = modifier(event), target = event.target;
      const foreground = target && (target === event.item?.getKeyShape?.() || target.get?.('name') === 'text-shape');
      focus(); select(itemId(event.item), { toggle, open: !toggle, foreground });
    }
    function onCanvasClick(event) {
      if (panMode() || drag?.started || options.otherEditActive?.() || (eventSource(event).button != null && eventSource(event).button !== 0) || !current() || !interactive() || suppressClick() || editing(eventSource(event).target) || modalOpen()) return;
      focus(); clear();
    }
    function onKeyDown(event) {
      if (spaceHeld && event.key === ' ') { stop(event); return; }
      if (!current() || event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.repeat || editing(event.target) || modalOpen()
        || !container.contains(event.target || document.activeElement)) return;
      if (!interactive()) { stop(event); return; }
      // Keep one owner from press to release. Escape cancels the active
      // edit; clearing selection is a separate command when idle.
      if (drag || pan || options.otherEditActive?.()) {
        if (event.key === 'Escape' && drag) { stop(event); cancelDrag(false); }
        else if (event.key === ' ' || ((event.ctrlKey || event.metaKey) && String(event.key).toLowerCase()==='a')) stop(event);
        return;
      }
      if (event.key === ' ' && !event.ctrlKey && !event.metaKey && !event.altKey && !drag) {
        stop(event);
        spaceHeld = true;
        options.onPanStart?.();
        updatePanCursor();
      } else if ((event.ctrlKey || event.metaKey) && !event.altKey && String(event.key).toLowerCase() === 'a') {
        stop(event); nodes = getNodes(); replace(new Set(nodes.keys()));
      } else if (event.key === 'Escape') { stop(event); clear(); }
    }
    function onVisibility() { if (document.hidden) { resetPan(); finishDrag(false); } pauseMotion(); }
    function onGraph(name, handler) { graph.on?.(name, handler); graphEvents.push([name, handler]); }
    onGraph('node:click', onNodeClick); onGraph('canvas:click', onCanvasClick); onGraph('node:mousedown', onMouseDown);
    // Node events also arrive before the window drag handler. Its own
    // commit refreshes the selected outlines after the coordinates change.
    onGraph('node:drag', () => { if (!drag) refresh(); });
    for (const name of ['viewportchange', 'afterlayout', 'afterrender', 'aftergraphrefreshposition', 'afterrefreshpositions']) onGraph(name, refresh);
    container.addEventListener('keydown', onKeyDown);
    for (const name of ['pointerdown','pointermove','pointerup']) container.addEventListener(name, rememberPointer, true);
    container.addEventListener('pointerdown', startPan, true);
    container.addEventListener('pointermove', movePan);
    container.addEventListener('pointercancel', finishPan);
    container.addEventListener('lostpointercapture', finishPan);
    container.addEventListener('keyup', releasePanKey);
    container.addEventListener('blur', resetPan);
    global.addEventListener?.('blur', resetPan);
    container.addEventListener('mousedown', onContainerMouseDown, true);
    container.addEventListener('mousemove', capturedMove, true);
    document.addEventListener?.('visibilitychange', onVisibility);
    media?.addEventListener?.('change', pauseMotion);
    if (!media?.addEventListener) media?.addListener?.(pauseMotion);
    global.addEventListener?.('resize', refresh);
    nodes = getNodes();
    // initGraph creates an empty G6 instance before data/render. Keep pending IDs
    // until the caller explicitly rebinds the newly rendered graph.
    withPaint(() => { for (const id of ids) if (nodes.has(id)) setSelected(node(id), true); });
    refresh();

    function destroy() {
      if (destroyed) return;
      cancelDrag(!current());
      if (current()) withPaint(() => { for (const item of styled.keys()) setSelected(item, false); });
      destroyed = true;
      for (const [name, handler] of graphEvents) graph.off?.(name, handler);
      resetPan();
      container.removeEventListener('keydown', onKeyDown);
      for (const name of ['pointerdown','pointermove','pointerup']) container.removeEventListener(name, rememberPointer, true);
      container.removeEventListener('pointerdown', startPan, true);
      container.removeEventListener('pointermove', movePan);
      container.removeEventListener('pointercancel', finishPan);
      container.removeEventListener('lostpointercapture', finishPan);
      container.removeEventListener('keyup', releasePanKey);
      container.removeEventListener('blur', resetPan);
      global.removeEventListener?.('blur', resetPan);
      container.removeEventListener('mousedown', onContainerMouseDown, true);
      container.removeEventListener('mousemove', capturedMove, true);
      document.removeEventListener?.('visibilitychange', onVisibility);
      media?.removeEventListener?.('change', pauseMotion);
      if (!media?.removeEventListener) media?.removeListener?.(pauseMotion);
      global.removeEventListener?.('resize', refresh);
      if (oldTabindex === null) container.removeAttribute('tabindex');
      for (const item of outlines.keys()) removeOutline(item);
      removeHalos(); layer.remove(); styled.clear(); nodes.clear(); ids.clear(); hovered.clear(); feedbackTargets.clear();
    }
    return Object.freeze({ ids, select, clear, rebind, refresh, positionHalo, setHover, setFeedbackTargets, setVisualsVisible, destroy,
      panMode, matchingPointer, hasPointer: () => drag !== null, pointerItem: () => drag && node(drag.id),
      cancelMove: () => cancelDrag(false),
      status: () => ({ count: ids.size, haloCount: halos.size, animatedCount: [...halos.values()].filter(halo => halo.firstElementChild.classList.contains('graph-selection-breathe')).length,
        outlineCount: outlines.size, visualsVisible,
        dragging: !!drag?.started, preview: !!drag?.scene, commitCount, lastCommitMs, destroyed }) });
  }
  global.FundsGraphSelection = Object.freeze({ create });
})(typeof window === 'undefined' ? globalThis : window);
