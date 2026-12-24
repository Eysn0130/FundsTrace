/* Pure-text label placement and display-only path gaps shared with offline HTML. */
(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.FundsGraphLabelGeometry = api;
})(typeof window === 'undefined' ? globalThis : window, function () {
  'use strict';

  const states = new WeakMap();
  const visibleName = 'funds-edge-visible-path';
  const identity = () => [1, 0, 0, 0, 1, 0, 0, 0, 1];
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const point = value => value && finite(value.x) && finite(value.y);
  const children = item => item?.getContainer?.()?.get?.('children') || [];
  const named = (shape, name) => shape?.get?.('name') === name || shape?.get?.('className') === name;
  const textShape = item => children(item).find(shape => named(shape, 'text-shape') || named(shape, 'edge-label') || named(shape, 'node-label'));
  const plainObject = value => {
    if (!value || typeof value !== 'object') return false;
    const prototype = Object.getPrototypeOf(value);
    return prototype === null || Object.prototype.hasOwnProperty.call(prototype, 'constructor') && prototype.constructor?.name === 'Object';
  };
  function copy(value) {
    if (Array.isArray(value)) return value.map(copy);
    if (!plainObject(value)) return value;
    const result = {};
    for (const key of Object.keys(value)) {
      if (key === '__proto__') Object.defineProperty(result, key, { value:copy(value[key]), enumerable:true, writable:true, configurable:true });
      else result[key] = copy(value[key]);
    }
    return result;
  }
  const equal = (a, b) => {
    if (Object.is(a, b)) return true;
    if (Array.isArray(a) || Array.isArray(b)) return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((value, i) => equal(value, b[i]));
    if (!plainObject(a) || !plainObject(b)) return false;
    const keys = Object.keys(a);
    return keys.length === Object.keys(b).length && keys.every(key => Object.prototype.hasOwnProperty.call(b, key) && equal(a[key], b[key]));
  };
  const attrs = (shape, values) => {
    if (!shape?.attr) return;
    let changed;
    for (const key of Object.keys(values)) {
      if (equal(shape.attr(key), values[key])) continue;
      changed ||= {};
      changed[key] = values[key];
    }
    if (changed) shape.attr(changed);
  };
  const matrixOf = shape => typeof shape?.getMatrix === 'function' ? shape.getMatrix() : shape?.attr?.('matrix');
  const resetMatrix = shape => {
    const matrix = identity();
    if (equal(matrixOf(shape), matrix)) return;
    if (typeof shape.setMatrix === 'function') shape.setMatrix(matrix); else attrs(shape, { matrix });
  };
  let fontGeneration = 0;
  const textFonts = new WeakMap();
  const textHits = new WeakMap();
  let textMeasurements = new WeakMap();
  const maxTextMeasurements = 4096, maxTextCharacters = 262144, maxCachedTextLength = 8192;
  const metricProperties = ['font', 'fontKerning', 'fontStretch', 'fontVariantCaps', 'letterSpacing',
    'wordSpacing', 'textRendering', 'direction', 'lang', 'textAlign', 'textBaseline'];
  const fonts = typeof document === 'undefined' ? null : document.fonts;
  if (typeof fonts?.addEventListener === 'function') {
    fonts.addEventListener('loadingdone', () => { fontGeneration++; });
    fonts.addEventListener('loadingerror', () => { fontGeneration++; });
  }
  function refreshFontBounds(text) {
    if (!text) return;
    const version = fontGeneration + ':' + fonts?.status, previous = textFonts.get(text);
    if (previous !== undefined && previous !== version) text.clearCacheBBox?.();
    textFonts.set(text, version);
  }

  function clearTextMeasurements() { textMeasurements = new WeakMap(); }

  // For a uniform large scene, sample the shaping inputs once per layout,
  // not once per account. A caller must still match the exact string.
  function layoutFont(context, style) {
    if (!context?.measureText || !finite(style.fontSize) || !finite(style.lineHeight)) return null;
    context.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize}px ${style.fontFamily}`;
    return { context, measure:context.measureText, generation:textMeasurements,
      key:JSON.stringify([fontGeneration, fonts?.status, style.fontSize, style.lineHeight,
        metricProperties.map(name => [typeof context[name], context[name]])]) };
  }

  // Only Canvas text metrics are shared. G6 body/glyph/canvas envelopes remain
  // live reads: zoom, shadows, photographs and external shape writes own them.
  function measureText(context, value, style, cacheable = true) {
    const text = String(value ?? ''), lines = text.split('\n');
    if (context) context.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize}px ${style.fontFamily}`;
    let cache = null, key = null;
    if (cacheable && typeof context?.measureText === 'function' && finite(style.fontSize) && finite(style.lineHeight)
      && text.length <= maxCachedTextLength) {
      const version = fontGeneration + ':' + fonts?.status;
      cache = textMeasurements.get(context);
      if (!cache || cache.version !== version || cache.measure !== context.measureText) {
        cache = { version, measure: context.measureText, entries: new Map(), characters: 0 };
        textMeasurements.set(context, cache);
      }
      // Use the context's actual font after assignment: an unsupported Canvas
      // font string can retain its previous value. Other shaping properties
      // can also be edited by a host without changing the requested font.
      key = JSON.stringify([text, style.fontSize, style.lineHeight,
        metricProperties.map(name => [typeof context[name], context[name]])]);
      const saved = cache.entries.get(key);
      if (saved) {
        cache.entries.delete(key); cache.entries.set(key, saved);
        return { width: saved.width, height: saved.height };
      }
    }
    let width = 0;
    for (const line of lines) {
      const metrics = context?.measureText?.(line);
      width = Math.max(width, metrics ? Math.max(metrics.width,
        (metrics.actualBoundingBoxLeft || 0) + (metrics.actualBoundingBoxRight || 0))
        : Array.from(line).length * style.fontSize);
    }
    const result = { width: width + 12,
      height: style.fontSize + Math.max(0, lines.length - 1) * style.lineHeight + 6 };
    if (cache) {
      cache.entries.set(key, { ...result, characters: text.length }); cache.characters += text.length;
      while (cache.entries.size > maxTextMeasurements || cache.characters > maxTextCharacters) {
        const oldest = cache.entries.keys().next().value;
        cache.characters -= cache.entries.get(oldest).characters; cache.entries.delete(oldest);
      }
    }
    return result;
  }

  function isSimpleGraph(data) {
    const nodes = data?.nodes, edges = data?.edges;
    if (!Array.isArray(nodes) || !Array.isArray(edges) || nodes.length > 24 || edges.length > 30) return false;
    const parents = new Map(), degrees = new Map(), pairs = new Map(), locations = new Map();
    for (const node of nodes) {
      const id = node?.id ?? node?.account;
      if (id === undefined || id === null || parents.has(String(id))) return false;
      parents.set(String(id), String(id));
      degrees.set(String(id), 0);
      locations.set(String(id), node);
    }
    function root(id) {
      let current = id;
      while (parents.get(current) !== current) current = parents.get(current);
      return current;
    }
    for (const edge of edges) {
      if (edge?.source === undefined || edge?.source === null || edge?.target === undefined || edge?.target === null) return false;
      const source = String(edge?.source), target = String(edge?.target);
      if (!parents.has(source) || !parents.has(target) || source === target) return false;
      const lower = source < target ? source : target, upper = source < target ? target : source;
      if (pairs.get(lower)?.has(upper)) return false;
      if (!pairs.has(lower)) pairs.set(lower, new Set());
      pairs.get(lower).add(upper);
      degrees.set(source, degrees.get(source) + 1);
      degrees.set(target, degrees.get(target) + 1);
      if (degrees.get(source) > 5 || degrees.get(target) > 5) return false;
      const sourceRoot = root(source), targetRoot = root(target);
      if (sourceRoot === targetRoot) return false;
      parents.set(sourceRoot, targetRoot);
    }
    // Bound topology alone cannot distinguish a sparse tree from the same tree
    // laid out with crossing branches. Missing geometry keeps cache compatibility.
    if ([...locations.values()].every(point)) {
      const segments = edges.map(edge => ({
        source: String(edge.source), target: String(edge.target),
        a: locations.get(String(edge.source)), b: locations.get(String(edge.target))
      }));
      for (let i = 0; i < segments.length; i++) {
        const first = segments[i];
        if (first.a.x === first.b.x && first.a.y === first.b.y) return false;
        for (let j = i + 1; j < segments.length; j++) {
          const second = segments[j];
          if (first.source === second.source || first.source === second.target
            || first.target === second.source || first.target === second.target) continue;
          if (segmentsCross(first.a, first.b, second.a, second.b)) return false;
        }
      }
    }
    return true;
  }

  function orientation(a, b, c) {
    const left = (b.x - a.x) * (c.y - a.y), right = (b.y - a.y) * (c.x - a.x);
    const cross = left - right, tolerance = 1e-9 * Math.max(1, Math.abs(left), Math.abs(right));
    return Math.abs(cross) <= tolerance ? 0 : Math.sign(cross);
  }

  function segmentsCross(a, b, c, d) {
    const abc = orientation(a, b, c), abd = orientation(a, b, d);
    const cda = orientation(c, d, a), cdb = orientation(c, d, b);
    if (abc * abd < 0 && cda * cdb < 0) return true;
    if (abc !== 0 || abd !== 0 || cda !== 0 || cdb !== 0) return false;
    const axis = Math.abs(b.x - a.x) >= Math.abs(b.y - a.y) ? 'x' : 'y';
    const overlap = Math.min(Math.max(a[axis], b[axis]), Math.max(c[axis], d[axis]))
      - Math.max(Math.min(a[axis], b[axis]), Math.min(c[axis], d[axis]));
    return overlap > 1e-9 * Math.max(1, Math.abs(b[axis] - a[axis]), Math.abs(d[axis] - c[axis]));
  }

  // Keep the control point halfway along the directed chord. The perpendicular
  // bend is continuous, bounded and reverses with transfer direction, so the
  // quadratic cannot overshoot its endpoint along that chord.
  function compactControlPoint(source, target) {
    if (!point(source) || !point(target)) return null;
    const dx = target.x - source.x, dy = target.y - source.y, span = Math.hypot(dx, dy);
    const middle = { x: source.x / 2 + target.x / 2, y: source.y / 2 + target.y / 2 };
    if (!finite(span)) return null;
    if (span < 1e-9) return middle;
    const bend = Math.min(28, span * .08);
    return { x: middle.x - dy / span * bend, y: middle.y + dx / span * bend };
  }

  function plain(item) {
    for (const shape of children(item).slice()) {
      if (named(shape, 'text-bg-shape') || named(shape, 'funds-label-leader')) shape.remove?.();
    }
    const text = textShape(item);
    attrs(text, { stroke: null, lineWidth: 0, shadowBlur: 0, shadowColor: 'transparent' });
    return text || null;
  }

  function boxOf(shape) {
    const box = shape?.getBBox?.();
    if (!box) return null;
    const minX = finite(box.minX) ? box.minX : box.x;
    const minY = finite(box.minY) ? box.minY : box.y;
    const maxX = finite(box.maxX) ? box.maxX : minX + box.width;
    const maxY = finite(box.maxY) ? box.maxY : minY + box.height;
    return [minX, minY, maxX, maxY].every(finite)
      ? { minX, minY, maxX, maxY, width: maxX - minX, height: maxY - minY } : null;
  }

  function hitTextLine(x, y) {
    const hit = textHits.get(this);
    if (!hit.original.call(this, x, y)) return false;
    const lines = this.get('textArr');
    if (!lines?.length) return true;
    const {font, fontSize, lineHeight, textAlign, x:anchor} = this.attr();
    const box = boxOf(this);
    if (!box) return false;
    const [localX, localY] = this.invertFromMatrix?.([x,y,1]) || [x,y];
    const height = Number(fontSize), step = lineHeight || height * 1.14;
    // G6 draws each baseline one lineHeight apart. Divide the full bbox
    // between adjacent rows midway through their vertical spacing.
    const row = Math.max(0, Math.min(lines.length-1, Math.floor((localY-box.minY+(step-height)/2)/step)));
    if (!lines[row]?.trim()) return false;
    const version = fontGeneration + ':' + fonts?.status;
    if (hit.lines !== lines || hit.font !== font || hit.align !== textAlign || hit.version !== version) {
      Object.assign(hit, {lines, font, align:textAlign, version, widths:new Map()});
    }
    let bounds = hit.widths.get(row);
    if (!bounds) {
      const context = hit.context;
      context.save();
      try {
        context.font = font;
        context.textAlign = textAlign;
        const metrics = context.measureText(lines[row]);
        bounds = finite(metrics.actualBoundingBoxLeft) && finite(metrics.actualBoundingBoxRight)
          ? [-metrics.actualBoundingBoxLeft, metrics.actualBoundingBoxRight] : [-metrics.width/2, metrics.width/2];
      } finally { context.restore(); }
      hit.widths.set(row,bounds);
    }
    return localX >= anchor+bounds[0] && localX <= anchor+bounds[1];
  }

  function useTextLineHit(text, context) {
    if (typeof text?.isHit !== 'function' || text.isHit === hitTextLine || !text.get('textArr') || !context?.measureText) return;
    // The pinned G6 Canvas's native traversal calls the same isHit method
    // as our spatial index, so an empty part of a multiline bbox can fall
    // through to the actual path below it.
    textHits.set(text,{ original:text.isHit, context });
    text.isHit = hitTextLine;
  }

  function nodeBodyBounds(item, measuredBody) {
    const shape = item?.getKeyShape?.(), matrix = shape?.getTotalMatrix?.();
    if (!matrix || matrix.length !== 9 || !Array.from(matrix).every(finite)) return shape?.getCanvasBBox?.() || null;
    const body = measuredBody || boxOf(shape);
    if (!body) return null;
    // Canvas bounds include a fixed-pixel blur. Anchor to the solid body and
    // stroke instead, so its shadow cannot push a tiny node's name away.
    const points = [[body.minX, body.minY], [body.minX, body.maxY], [body.maxX, body.minY], [body.maxX, body.maxY]]
      .map(([x, y]) => ({ x: matrix[0] * x + matrix[3] * y + matrix[6], y: matrix[1] * x + matrix[4] * y + matrix[7] }));
    return { minX: Math.min(...points.map(p => p.x)), maxX: Math.max(...points.map(p => p.x)),
      minY: Math.min(...points.map(p => p.y)), maxY: Math.max(...points.map(p => p.y)) };
  }

  function placeNode(item, options) {
    const config = options || {}, text = plain(item), body = boxOf(item?.getKeyShape?.());
    if (!text || !body) return { mode: 'none' };
    refreshFontBounds(text);
    const zoom = finite(config.zoom) && config.zoom !== 0 ? Math.abs(config.zoom) : 1;
    // The node and its name share a world-space gap, so zooming out does not
    // leave a fixed screen-space moat around a shrinking label.
    const gap = (finite(config.gap) ? Math.max(0, config.gap) : 6) * zoom;
    const x = (body.minX + body.maxX) / 2, y = body.maxY + gap / zoom;
    // Re-read current glyph/body envelopes rather than caching a node position:
    // photos, emphasis, shadows and external G6 writes can change independently.
    if (equal(matrixOf(text), identity()) && text.attr('textAlign') === 'center' && text.attr('textBaseline') === 'top') {
      const current = boxOf(text), screenBody = nodeBodyBounds(item, body), screenText = text.getCanvasBBox?.();
      const close = (a, b) => finite(a) && finite(b) && Math.abs(a - b) < 1e-9;
      const anchored = screenBody && screenText
        ? close(screenText.minY - screenBody.maxY, gap) && close(screenText.minX + screenText.maxX, screenBody.minX + screenBody.maxX)
        : current && close(current.minY, y) && close(current.minX + current.maxX, x * 2);
      if (current && anchored) return { mode: 'bottom', bbox: current, gap };
    }
    resetMatrix(text);
    attrs(text, { x, y, textAlign: 'center', textBaseline: 'top' });
    const measured = boxOf(text);
    if (!measured) return { mode: 'none' };
    // Measure the actual glyph envelope: multiline baselines, photos and node
    // emphasis sizes must all share the same single, screen-pixel anchor.
    attrs(text, { x: x + x - (measured.minX + measured.maxX) / 2, y: y + y - measured.minY });
    const screenBody = nodeBodyBounds(item, body), screenText = text.getCanvasBBox?.();
    if (screenBody && screenText && [screenBody.minX, screenBody.maxX, screenBody.maxY,
      screenText.minX, screenText.maxX, screenText.minY].every(finite)) {
      // Keep the scaled gap below the current solid body, including local
      // shape transforms, rather than below the shadow envelope.
      attrs(text, { x: text.attr('x') + ((screenBody.minX + screenBody.maxX - screenText.minX - screenText.maxX) / 2) / zoom,
        y: text.attr('y') + (screenBody.maxY + gap - screenText.minY) / zoom });
    }
    return { mode: 'bottom', bbox: boxOf(text), gap };
  }

  function clearClip(shape) { if (shape?.setClip && (typeof shape.getClip !== 'function' || shape.getClip() != null)) shape.setClip(null); }

  // G6 4.8.19's Canvas endArrow:false branch clears startArrowShape instead.
  // G6 updateItem also normalizes a disabled arrow into {path:''}. Suppress
  // these explicit empty paths too; enabled styles remain owned by G6,
  // including their geometry, color and later recreation after an update.
  function syncArrows(shape) {
    if (typeof shape?.attr !== 'function' || typeof shape.get !== 'function' || typeof shape.set !== 'function') return false;
    let changed = false;
    for (const name of ['startArrow', 'endArrow']) {
      const setting = shape.attr(name), path = setting && typeof setting === 'object' ? setting.path : undefined;
      if (setting !== false && path !== '' && !(Array.isArray(path) && path.length === 0)) continue;
      const cache = name + 'Shape', arrow = shape.get(cache);
      if (!arrow) continue;
      shape.set(cache, null);
      arrow.destroy?.();
      changed = true;
    }
    if (changed) shape.clearCacheBBox?.();
    return changed;
  }

  function shapeState(shape, clone = true) {
    if (!shape) return null;
    if (typeof shape.attr !== 'function' || typeof shape.getClip !== 'function') return undefined;
    const clip = shape.getClip(), snapshot = clone ? copy : value => value;
    return { shape, attrs: snapshot(shape.attr()), matrix: snapshot(matrixOf(shape)), visible: shape.get?.('visible'),
      isVisible: shape.isVisible?.(), capture: shape.get?.('capture'), bbox: snapshot(shape.get?.('bbox')),
      bboxMethod: shape.getBBox, clip, clipAttrs: snapshot(typeof clip?.attr === 'function' ? clip.attr() : clip?.attrs),
      clipType: clip?.get?.('type') || clip?.type };
  }
  function sameShape(saved, shape) {
    const current = shapeState(shape, false);
    if (saved === null || current === null) return saved === current;
    if (!saved || !current || saved.shape !== current.shape || saved.clip !== current.clip || saved.bboxMethod !== current.bboxMethod) return false;
    return equal(saved.attrs, current.attrs) && equal(saved.matrix, current.matrix) && saved.visible === current.visible
      && saved.isVisible === current.isVisible && saved.capture === current.capture && equal(saved.bbox, current.bbox)
      && saved.clipType === current.clipType && equal(saved.clipAttrs, current.clipAttrs);
  }
  function retainedEdgeClip(shape, prior, bounds, gap) {
    if (prior?.visible !== shape || prior.input.gap !== gap || !equal(prior.result.bbox, bounds)) return null;
    const saved = prior.visibleState, current = shapeState(shape, false);
    if (!saved || !current?.clip || current.clip !== saved.clip || current.clipType !== saved.clipType
      || !equal(current.clipAttrs, saved.clipAttrs) || !equal(current.attrs, saved.attrs)
      || !equal(current.matrix, saved.matrix)) return null;
    return { type: current.clipType, attrs: current.clipAttrs };
  }
  function rememberPlacement(state, item, text, config, path, anchor, shown, result) {
    // During a drag the next path changes again. Snapshot the settled path
    // on release instead of cloning every shape and its clip on every move.
    if (config.moving || config.skipSnapshot) {
      state.placement = null;
      return result;
    }
    const visible = children(item).find(shape => named(shape, visibleName)), outline = config.outline || null;
    state.placement = { text, visible, outline, group: item.getContainer?.(), children: children(item).slice(), input: copy({ path, anchor, shown,
      above: !!config.above, gap: finite(config.gap) ? Math.max(0, config.gap) : 4, base: state.base,
      fontGeneration, fontStatus: fonts?.status }), keyState: shapeState(state.key), textState: shapeState(text),
      visibleState: shapeState(visible || null), outlineState: shapeState(outline), result: copy(result) };
    return result;
  }
  function priorPlacement(state, item, text, config, path, anchor, shown) {
    const prior = state.placement, list = children(item), outline = config.outline || null;
    if (!prior || prior.text !== text || prior.outline !== outline || prior.group !== item.getContainer?.()
      || prior.visible !== list.find(shape => named(shape, visibleName)) || text && !list.includes(text)
      || outline && !list.includes(outline) || prior.children.length !== list.length || prior.children.some((shape, i) => shape !== list[i])) return null;
    const input = { path, anchor, shown, above: !!config.above, gap: finite(config.gap) ? Math.max(0, config.gap) : 4,
      base: state.base, fontGeneration, fontStatus: fonts?.status };
    if (!equal(prior.input, input) || !sameShape(prior.keyState, state.key) || !sameShape(prior.textState, text)
      || !sameShape(prior.visibleState, prior.visible || null) || !sameShape(prior.outlineState, outline)) return null;
    return copy(prior.result);
  }

  function stateFor(item, style) {
    const key = item?.getKeyShape?.();
    if (!key?.attr) return null;
    let state = states.get(item);
    if (!state || state.key !== key) {
      if (state?.outline) clearClip(state.outline);
      // Path commands belong to the live geometry and are copied only
      // when the visible stroke needs them, never into the style cache.
      const {path: _path, ...attributes} = key.attr() || {};
      state = { key, base: {opacity:1, strokeOpacity:1, fillOpacity:1, ...copy(attributes)}, outline:null };
      states.set(item, state);
    }
    if (style && typeof style === 'object') state.base = { ...state.base, ...copy(style) };
    delete state.base.path;
    return state;
  }

  // Theme changes own paint only. Keep the hit path transparent, and retain
  // arrow geometry, clipping, label anchors and the visible-copy arrangement.
  function paintEdge(item, style, detail = false) {
    if (!style || typeof style !== 'object') return false;
    const state = stateFor(item);
    if (!state) return false;
    const colors = {};
    for (const name of ['stroke', 'fill']) if (typeof style[name] === 'string') colors[name] = style[name];
    const arrowColors = name => {
      const source = style[name], result = {};
      for (const property of ['fill', 'stroke']) {
        if (source && typeof source === 'object' && typeof source[property] === 'string') result[property] = source[property];
      }
      return result;
    };
    const recolor = (values, name) => {
      const setting = values[name];
      if (!setting || typeof setting !== 'object') return setting;
      return { ...copy(setting), ...arrowColors(name) };
    };
    Object.assign(state.base, colors);
    const visiblePath = children(item).find(value => named(value, visibleName));
    const rendering = visiblePath || state.key;
    if (detail) {
      const { lineWidth, strokeOpacity, endArrow } = style;
      const paint = { lineWidth, strokeOpacity, endArrow: copy(endArrow) };
      Object.assign(state.base, paint);
      attrs(rendering, paint);
    }
    for (const name of ['startArrow', 'endArrow']) {
      if (state.base[name] && typeof state.base[name] === 'object') state.base[name] = recolor(state.base, name);
    }
    for (const shape of visiblePath ? [state.key, visiblePath] : [state.key]) {
      const patch = { ...colors };
      for (const name of ['startArrow', 'endArrow']) {
        const setting = shape.attr(name);
        // Never enable an arrow suppressed on the transparent hit target.
        if (setting && typeof setting === 'object') patch[name] = recolor({ [name]: setting }, name);
      }
      attrs(shape, patch);
      syncArrows(shape);
      // G6 caches arrows separately and does not repaint their colours when
      // the parent path's stroke changes. Update that cache without recreating it.
      for (const name of ['startArrow', 'endArrow']) {
        const arrow = shape.get?.(name + 'Shape');
        if (!arrow?.attr) continue;
        const setting = shape.attr(name), patch = arrowColors(name);
        if (!Object.prototype.hasOwnProperty.call(patch, 'stroke') && typeof colors.stroke === 'string'
          && (!setting || typeof setting !== 'object' || !setting.stroke)) patch.stroke = colors.stroke;
        attrs(arrow, patch);
      }
    }
    return true;
  }

  function removeVisible(item) {
    children(item).filter(shape => named(shape, visibleName)).forEach(shape => shape.remove?.());
  }

  // The pinned Canvas paints the path and its arrow under _applyClip,
  // but its hit test uses getClip(). Keep the gap a paint-only operation:
  // the full path still owns the hit below the amount.
  const inkGap = Symbol('inline label gap');
  function paintGap(ctx, clip) {
    if (clip) Object.getPrototypeOf(this)._applyClip.call(this,ctx,clip);
    clipInline(ctx,this[inkGap]);
  }
  function clipInline(ctx,hole) {
    if (!hole) return;
    ctx.beginPath();
    ctx.save();
    ctx.resetTransform();
    ctx.rect(0,0,ctx.canvas.width,ctx.canvas.height);
    ctx.restore();
    ctx.rect(hole.minX-4,hole.minY-4,hole.maxX-hole.minX+8,hole.maxY-hole.minY+8);
    ctx.clip('evenodd');
  }
  function removeGap(key) {
    if (key._applyClip!==paintGap) return;
    delete key._applyClip;
    delete key[inkGap];
    key.onCanvasChange('attr');
  }

  function restoreEdge(item, options) {
    const config = options || {}, state = stateFor(item, config.style);
    if (!state) return { mode: 'none', clip: false, visibleShape: null };
    removeGap(state.key);
    const path = copy(state.key.attr('path'));
    state.placement = null;
    attrs(state.key, { ...copy(state.base), path });
    syncArrows(state.key);
    clearClip(state.key);
    removeVisible(item);
    if (state.outline && state.outline !== config.outline) clearClip(state.outline);
    clearClip(config.outline);
    state.outline = config.outline || null;
    return { mode: 'none', clip: false, visibleShape: null };
  }

  function inverseRectangle(outer, hole) {
    // The opposite winding leaves a real hole under Canvas' nonzero clip rule.
    return [
      ['M', outer.minX, outer.minY], ['L', outer.maxX, outer.minY],
      ['L', outer.maxX, outer.maxY], ['L', outer.minX, outer.maxY], ['Z'],
      ['M', hole.minX, hole.minY], ['L', hole.minX, hole.maxY],
      ['L', hole.maxX, hole.maxY], ['L', hole.maxX, hole.minY], ['Z']
    ];
  }

  // A single quadratic has exactly one midpoint at t=.5. During node
  // movement the label keeps its typography, baseline and gap. Translate its
  // measured box instead of running the generic G6 label layout a second time.
  function currentInlineArc(model, label) {
    return label?.bounds && label.text && label.text.get('visible')!==false
      && label.text.attr('text')===model.label
      && textFonts.get(label.text)===fontGeneration+':'+fonts?.status;
  }
  function moveInlineArc(item, model, previous, held = false) {
    const state = states.get(item), text = previous?.text;
    if (state?.outline || !previous?.bounds || !text || !point(previous.anchor)
      || textFonts.get(text) !== fontGeneration + ':' + fonts?.status
      || typeof item.getShapeCfg !== 'function' || typeof item.clearCache !== 'function') return false;
    const list = children(item), visible = list[0], key = item.getKeyShape();
    const direct = key._applyClip === paintGap;
    if (direct) {
      if (list.length !== 2 || visible !== key || list[1] !== text) return false;
    } else if (state?.key !== key || list.length !== 3 || list[1] !== key || list[2] !== text
      || !named(visible, visibleName) || key.attr('opacity') !== 0) return false;
    if (text.get('visible')===false || text.attr('text')!==model.label
      || (visible.attr('endArrow') && !(held && direct && typeof key.setArrow==='function'))
      || visible.attr('startArrow')) return false;
    const clip = visible.getClip?.();
    if (!direct && !clip?.attr) return false;

    // The simple case needs only the native endpoint intersections. Keep
    // the full shape resolver for anchors, linkCenter and other adapters.
    const c = model.controlPoints[0];
    let a,b;
    if (direct && model.sourceNode?.getLinkPoint && model.targetNode?.getLinkPoint
      && model.sourceAnchor==null && model.targetAnchor==null && !item.get('linkCenter')
      && !item.get('startPoint') && !item.get('endPoint')) {
      a=model.startPoint=model.sourceNode.getLinkPoint(c);
      b=model.endPoint=model.targetNode.getLinkPoint(c);
    } else {
      ({startPoint:a,endPoint:b}=item.getShapeCfg(model,'move'));
    }
    if (!point(a) || !point(b) || !point(c)) return false;
    const anchor = {x:(a.x + 2*c.x + b.x)/4, y:(a.y + 2*c.y + b.y)/4};
    const dx = anchor.x-previous.anchor.x, dy = anchor.y-previous.anchor.y;
    const old = previous.bounds;
    const box = {minX:old.minX+dx, minY:old.minY+dy, maxX:old.maxX+dx, maxY:old.maxY+dy};
    const path = [['M',a.x,a.y],['Q',c.x,c.y,b.x,b.y]];
    key.attr('path',path);
    if (direct) key[inkGap]=box;
    else visible.attr('path',path);
    text.attr({x:text.attr('x')+dx, y:text.attr('y')+dy});
    // The control hull encloses the full curve. Reuse the clip object, never
    // reuse a hole in its old position or change the group's painter order.
    const pad = Math.max(64, (visible.attr('lineWidth') || 1)*4);
    if (!direct) clip.attr('path',inverseRectangle({
      minX:Math.min(a.x,b.x,c.x,box.minX)-pad, minY:Math.min(a.y,b.y,c.y,box.minY)-pad,
      maxX:Math.max(a.x,b.x,c.x,box.maxX)+pad, maxY:Math.max(a.y,b.y,c.y,box.maxY)+pad,
    },{minX:box.minX-4,minY:box.minY-4,maxX:box.maxX+4,maxY:box.maxY+4}));
    item.clearCache();
    if (state) state.placement = null;
    previous.anchor = anchor;
    previous.bounds = previous.displayedBounds = box;
    return true;
  }

  // The caller supplies the anchor on the real path. The cutout follows its
  // label in graph coordinates, including when the canvas clips either one.
  function placeEdge(item, options) {
    const config = options || {}, text = plain(item), key = item?.getKeyShape?.();
    if (!key?.attr) return { mode: 'none', clip: false, visibleShape: null };
    refreshFontBounds(text);
    const path = key.attr('path');
    syncArrows(key);
    let visible = children(item).find(shape => named(shape, visibleName));
    syncArrows(visible);
    const shown = config.visible !== false && text && text.get?.('visible') !== false
      && (typeof text.isVisible !== 'function' || text.isVisible()) && String(text.attr('text') ?? '') !== '';
    const anchor = point(config.anchor) ? config.anchor : key.getPoint?.(0.5);
    // The direct path retains its native style. Only the two-shape fallback
    // needs an independent copy of the original paint and a placement snapshot.
    const direct = config.singlePath && !config.above && !visible
      && !config.outline && !states.get(item)?.outline && config.gap === 4
      && typeof key._applyClip === 'function' && typeof key.onCanvasChange === 'function'
      && (!Object.hasOwn(key, '_applyClip') || key._applyClip === paintGap) && !key.getClip?.();
    const state = direct ? null : stateFor(item, config.style);
    const previous = state?.placement && priorPlacement(state, item, text, config, path, anchor, shown);
    if (previous) return previous;
    if (!shown || !point(anchor) || !Array.isArray(path) || !path.length) {
      const result = restoreEdge(item, config);
      return state ? rememberPlacement(state, item, text, config, path, anchor, shown, result) : result;
    }
    const gap = finite(config.gap) ? Math.max(0, config.gap) : 4;
    const lineWidth = finite(state?.base.lineWidth) ? Math.max(0, state.base.lineWidth) : 1;
    resetMatrix(text);
    attrs(text, { x: anchor.x, y: anchor.y, textAlign: 'center', textBaseline: 'middle' });
    let box = boxOf(text);
    if (!box) return restoreEdge(item, config);
    attrs(text, {
      x: anchor.x + anchor.x - (box.minX + box.maxX) / 2,
      y: config.above ? anchor.y + anchor.y - box.maxY - lineWidth / 2 - gap
        : anchor.y + anchor.y - (box.minY + box.maxY) / 2
    });
    box = boxOf(text);
    if (!box) return restoreEdge(item, config);
    if (config.above) {
      restoreEdge(item, config);
      return rememberPlacement(state, item, text, config, path, anchor, shown,
        { mode: 'above', anchor: { x: anchor.x, y: anchor.y }, bbox: box, gap, clip: false, visibleShape: null });
    }
    const group = item.getContainer?.();
    if (typeof group?.addShape !== 'function' || typeof key.setClip !== 'function') return restoreEdge(item, config);
    if (direct) {
      const old = key[inkGap];
      key[inkGap] = box;
      key._applyClip = paintGap;
      if (old && !equal(old,box)) key.onCanvasChange('attr');
      if (config.style) attrs(key,config.style);
      syncArrows(key);
      return { mode:'inline', anchor, bbox:box, gap, clip:true, visibleShape:null };
    }
    removeGap(key);
    const visibleAttrs = { ...copy(state.base), path: copy(path) };
    if (visible) attrs(visible, visibleAttrs);
    else visible = group.addShape('path', { name: visibleName, capture: false, attrs: visibleAttrs });
    syncArrows(visible);
    if (visible.get?.('capture') !== false) visible.set?.('capture', false);
    if (visible.get?.('visible') !== true) visible.show?.();
    if (children(item)[0] !== visible) visible.toBack?.();
    // Fresh bounds can leave the painted path and text gap unchanged.
    // Retain the live clip and painter order to avoid invalidating the path.
    let clip = retainedEdgeClip(visible, state.placement, box, gap);
    if (!clip) {
      const pathBox = boxOf(key) || box;
      const padding = Math.max(64, lineWidth * 4, gap * 4);
      const outer = {
        minX: Math.min(pathBox.minX, box.minX) - padding,
        minY: Math.min(pathBox.minY, box.minY) - padding,
        maxX: Math.max(pathBox.maxX, box.maxX) + padding,
        maxY: Math.max(pathBox.maxY, box.maxY) + padding
      };
      const hole = { minX: box.minX - gap, minY: box.minY - gap, maxX: box.maxX + gap, maxY: box.maxY + gap };
      clip = { type: 'path', attrs: { path: inverseRectangle(outer, hole) } };
      visible.setClip(clip);
    }
    if (key.get?.('capture') !== true) key.set?.('capture', true);
    attrs(key, { opacity: 0, strokeOpacity: 0, fillOpacity: 0, startArrow: false, endArrow: false });
    syncArrows(key);
    clearClip(key);
    if (state.outline && state.outline !== config.outline) clearClip(state.outline);
    if (config.outline) {
      attrs(config.outline, { path: copy(path) });
      config.outline.setClip?.(copy(clip));
    }
    state.outline = config.outline || null;
    return rememberPlacement(state, item, text, config, path, anchor, shown,
      { mode: 'inline', anchor: { x: anchor.x, y: anchor.y }, bbox: box, gap, clip: true, visibleShape: visibleName });
  }

  // An automatic relation label may rest anywhere along its own path. Where
  // the middle would sit under an account, on an account's name or on another
  // relation's text, pick the nearest clear stretch of the same path instead.
  // Pure geometry: boxes and polylines in one coordinate space. A label the
  // user placed (fixed) stays put and is an obstacle to the others.
  const anchorRatios = [.5];
  for (let step = 1; step <= 9; step++) anchorRatios.push(.5 - step * .04, .5 + step * .04);
  function pathLengths(points) {
    if (!Array.isArray(points) || points.length < 2 || !points.every(point)) return null;
    const lengths = [0];
    for (let i = 1; i < points.length; i++) {
      lengths.push(lengths[i - 1] + Math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y));
    }
    return lengths[lengths.length - 1] > 1e-9 ? lengths : null;
  }
  function pathPoint(points, lengths, ratio) {
    const target = Math.max(0, Math.min(1, ratio)) * lengths[lengths.length - 1];
    let low = 1, high = lengths.length - 1;
    while (low < high) {
      const middle = low + high >> 1;
      if (lengths[middle] >= target) high = middle; else low = middle + 1;
    }
    const span = lengths[low] - lengths[low - 1] || 1, u = (target - lengths[low - 1]) / span;
    return { x: points[low - 1].x + (points[low].x - points[low - 1].x) * u,
      y: points[low - 1].y + (points[low].y - points[low - 1].y) * u };
  }
  const fineStops = new Map();
  function fineRatios(stops) {
    let ratios = fineStops.get(stops);
    if (!ratios) {
      ratios = Array.from({ length: stops + 1 }, (_, stop) => .08 + .84 * stop / stops)
        .sort((a, b) => Math.abs(a - .5) - Math.abs(b - .5) || a - b);
      fineStops.set(stops, ratios);
    }
    return ratios;
  }
  function chooseEdgeAnchors(scene) {
    const result = new Map(), nodes = scene?.nodes || [], edges = scene?.edges || [];
    const margin = finite(scene?.margin) ? Math.max(0, scene.margin) : 2;
    const workLimit = finite(scene?.workLimit) ? scene.workLimit : 250000;
    const labels = [];
    let cell = 0;
    for (const edge of edges) {
      const lengths = finite(edge?.width) && finite(edge.height) && edge.width > 0 && edge.height > 0 ? pathLengths(edge.points) : null;
      if (!lengths) continue;
      const fixed = finite(edge.fixedRatio);
      labels.push({ edge, lengths, fixed, dx: finite(edge.offsetX) ? edge.offsetX : 0, dy: finite(edge.offsetY) ? edge.offsetY : 0 });
      cell = Math.max(cell, edge.width, edge.height);
    }
    if (!labels.length) return result;
    cell = Math.max(48, Math.min(512, cell));
    const grid = new Map();
    const cells = function* (box) {
      const x0 = Math.floor(box.minX / cell), x1 = Math.floor(box.maxX / cell);
      const y0 = Math.floor(box.minY / cell), y1 = Math.floor(box.maxY / cell);
      // One oversized obstacle cannot enumerate an unbounded number of cells.
      if ((x1 - x0 + 1) * (y1 - y0 + 1) > 4096) { yield 'wide'; return; }
      for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) yield x + ':' + y;
    };
    const valid = box => box && [box.minX, box.minY, box.maxX, box.maxY].every(finite) && box.maxX >= box.minX && box.maxY >= box.minY;
    const put = (box, weight, owner) => {
      if (!valid(box)) return null;
      const entry = { box, weight, owner };
      for (const key of cells(box)) {
        const list = grid.get(key);
        if (list) list.push(entry); else grid.set(key, [entry]);
      }
      return entry;
    };
    // Text under an account's body is lost altogether. Text across other text
    // leaves both hard to read.
    for (const node of nodes) { put(node?.body, 12, null); put(node?.label, 4, null); }
    const boxAt = (label, ratio) => {
      const at = pathPoint(label.edge.points, label.lengths, ratio), w = label.edge.width / 2 + margin, h = label.edge.height / 2 + margin;
      return { minX: at.x + label.dx - w, maxX: at.x + label.dx + w, minY: at.y + label.dy - h, maxY: at.y + label.dy + h };
    };
    // Counted work, not elapsed time: the same picture always settles the same way.
    let work = 0;
    const cost = (label, box) => {
      const seen = new Set(), area = (box.maxX - box.minX) * (box.maxY - box.minY) || 1;
      let total = 0;
      const visit = list => {
        if (!list) return;
        work += list.length;
        for (const entry of list) {
          if (entry.owner === label || !entry.weight || seen.has(entry)) continue;
          seen.add(entry);
          const w = Math.min(box.maxX, entry.box.maxX) - Math.max(box.minX, entry.box.minX);
          const h = Math.min(box.maxY, entry.box.maxY) - Math.max(box.minY, entry.box.minY);
          if (w > 0 && h > 0) total += entry.weight * (1 + w * h / area);
        }
      };
      for (const key of cells(box)) visit(grid.get(key));
      visit(grid.get('wide'));
      return total;
    };
    for (const label of labels) if (label.fixed) put(boxAt(label, label.edge.fixedRatio), 4, label);
    // Labels already clear at the middle stay there, whatever happens to the
    // others. The rest are settled shortest path first: it has the least room.
    const free = labels.filter(label => !label.fixed).map(label => ({ label, box: boxAt(label, .5) }));
    for (const entry of free) entry.clear = cost(entry.label, entry.box) === 0;
    const middles = new Map();
    for (const entry of free) for (const key of cells(entry.box)) {
      const list = middles.get(key);
      if (list) list.push(entry); else middles.set(key, [entry]);
    }
    const crowded = new Set();
    for (const list of middles.values()) for (let i = 0; i < list.length; i++) for (let j = i + 1; j < list.length; j++) {
      const a = list[i].box, b = list[j].box;
      if (a.minX < b.maxX && b.minX < a.maxX && a.minY < b.maxY && b.minY < a.maxY) { crowded.add(list[i]); crowded.add(list[j]); }
    }
    const pending = [];
    for (const entry of free) {
      if (entry.clear && !crowded.has(entry)) put(entry.box, 4, entry.label); else pending.push(entry);
    }
    const total = entry => entry.label.lengths[entry.label.lengths.length - 1];
    const order = (a, b) => total(a) - total(b) || (String(a.label.edge.id) < String(b.label.edge.id) ? -1 : String(a.label.edge.id) > String(b.label.edge.id) ? 1 : 0);
    pending.sort(order);
    // A second look lets a label that had to share use a stretch a later one
    // left clear. It starts from the place the first look found and leaves it
    // only for a better one.
    for (let pass = 0; pass < 2; pass++) for (const entry of pending) {
      if (pass && !entry.cost) continue;
      if (entry.placed) entry.placed.weight = 0;
      let best = entry.ratio ?? .5, bestBox = entry.placed ? entry.placed.box : entry.box;
      let bestCost = cost(entry.label, bestBox) + Math.abs(best - .5) * .5;
      const consider = ratio => {
        if (ratio === best) return;
        const box = boxAt(entry.label, ratio), value = cost(entry.label, box) + Math.abs(ratio - .5) * .5;
        if (value < bestCost - 1e-9) { best = ratio; bestBox = box; bestCost = value; }
      };
      // Stops run outward from the middle, so the first clear one is the
      // nearest. A knot of hundreds of amounts has no clear stretch to find:
      // past the budget the remaining amounts keep the place they have.
      for (const ratio of anchorRatios) {
        if (bestCost < 1 || work >= workLimit) break;
        consider(ratio);
      }
      // A long path through a busy stretch: look for a gap between the usual stops.
      const stops = Math.min(48, Math.floor(total(entry) / 12));
      if (stops > 18) for (const ratio of fineRatios(stops)) {
        if (bestCost < 1 || work >= workLimit / 2) break;
        consider(ratio);
      }
      entry.ratio = best;
      entry.placed = put(bestBox, 4, entry.label);
      entry.cost = bestCost >= 1;
      if (best !== .5) result.set(entry.label.edge.id, best); else result.delete(entry.label.edge.id);
    }
    if (scene && typeof scene === 'object' && scene.report) scene.report.work = work;
    return result;
  }

  return Object.freeze({ isSimpleGraph, compactControlPoint, clipInline, measureText, clearTextMeasurements, layoutFont, chooseEdgeAnchors,
    plain, nodeBodyBounds, placeNode, placeEdge, currentInlineArc, moveInlineArc, restoreEdge, paintEdge, syncArrows, useTextLineHit });
});
