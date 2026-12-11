// FundsTrace borderless SVG matrix-dot activity indicator (3x3..6x6 smooth particle morph).
// Zero external dependencies; colours inherit strictly from FundsTrace theme variables.
const NS = 'http://www.w3.org/2000/svg';
const active = new Set();
let raf = 0;
let rafWin = null;
let lastTs = 0;
let seq = 0;

function perimeterOrder(n) {
  const ring = [];
  for (let c = 0; c < n; c++) ring.push([0, c]);
  for (let r = 1; r < n; r++) ring.push([r, n - 1]);
  for (let c = n - 2; c >= 0; c--) ring.push([n - 1, c]);
  for (let r = n - 2; r >= 1; r--) ring.push([r, 0]);
  const map = new Map();
  ring.forEach(([r, c], idx) => map.set(r + ',' + c, {idx, len: ring.length}));
  return map;
}
const PERIMS = {3: perimeterOrder(3), 4: perimeterOrder(4), 5: perimeterOrder(5), 6: perimeterOrder(6)};
const RADII = {3: 2.05, 4: 1.55, 5: 1.18, 6: 0.94};

function clampDensity(n, maxN) {
  const v = Math.round(Number(n) || 3);
  return Math.max(3, Math.min(maxN, v));
}

function particleTarget(slot, n) {
  const r6 = Math.floor(slot / 6), c6 = slot % 6;
  const pad = 2.6, step = (24 - pad * 2) / (n - 1), baseR = RADII[n];
  if (r6 < n && c6 < n) return {x: pad + c6 * step, y: pad + r6 * step, r: baseR, active: true, row: r6, col: c6};
  const pr = Math.min(r6, n - 1), pc = Math.min(c6, n - 1);
  return {x: pad + pc * step, y: pad + pr * step, r: 0.01, active: false, row: pr, col: pc};
}

function readPalette(doc) {
  const root = doc.documentElement;
  const style = doc.defaultView?.getComputedStyle?.(root);
  const pick = (a, b, fallback) => style?.getPropertyValue(a).trim() || style?.getPropertyValue(b).trim() || fallback;
  const isLight = root.dataset.ftTheme === 'light' || root.dataset.theme === 'light';
  return {
    isLight,
    accent: pick('--ft-accent', '--accent', 'currentColor'),
    accentLink: pick('--ft-accent-link', '--accent-link', 'currentColor'),
    warn: pick('--ft-state-warning', '--state-warning', 'currentColor'),
    success: pick('--ft-state-success', '--state-success', 'currentColor'),
    muted: pick('--ft-muted', '--muted', 'currentColor'),
  };
}

function renderOne(inst, sec, lerp, reduced, force = false) {
  if (inst.destroyed) { active.delete(inst); return; }
  if (inst.svg.isConnected) {
    inst.seenConnected = true;
    inst.detachedTicks = 0;
  } else if (!force) {
    if (inst.seenConnected || ++inst.detachedTicks > 10) inst.destroy();
    return;
  }
  const {state, density, maxDensity, particles, gBase, gGlow, fid, glow} = inst;
  const targetN = clampDensity(density, maxDensity);
  const perim = PERIMS[targetN];
  const mid = (targetN - 1) / 2;
  const pal = readPalette(inst.svg.ownerDocument);
  const hiColor = state === 'waiting' ? pal.warn : state === 'composing' ? pal.success : (pal.isLight ? pal.accent : pal.accentLink);
  const useGlow = glow && !pal.isLight;
  const wantFilter = useGlow ? `url(#${fid})` : '';
  if (gGlow.getAttribute('filter') !== wantFilter) gGlow.setAttribute('filter', wantFilter);

  for (let i = 0; i < 36; i++) {
    const p = particles[i];
    const tgt = particleTarget(i, targetN);
    p.x += (tgt.x - p.x) * lerp;
    p.y += (tgt.y - p.y) * lerp;

    let intensity = 0;
    if (tgt.active) {
      const ringInfo = perim.get(tgt.row + ',' + tgt.col);
      if (reduced) {
        intensity = ringInfo ? (ringInfo.idx % 3 === 0 ? 0.9 : 0.45) : 0.65;
      } else {
        let ringEnergy = 0;
        if (ringInfo) {
          if (state === 'waiting') {
            ringEnergy = 0.45 + 0.35 * Math.sin(sec * 2.2);
          } else {
            const speed = state === 'solving' ? 1.05 : state === 'searching' ? 0.85 : state === 'composing' ? 0.55 : 0.72;
            const head = (sec * speed * ringInfo.len) % ringInfo.len;
            const dist = (head - ringInfo.idx + ringInfo.len) % ringInfo.len;
            const tail = Math.max(2.6, ringInfo.len * 0.34);
            const head2 = (head + ringInfo.len / 2) % ringInfo.len;
            const dist2 = (head2 - ringInfo.idx + ringInfo.len) % ringInfo.len;
            const e1 = dist < tail ? Math.pow(1 - dist / tail, 1.55) : 0;
            const e2 = (targetN >= 5 && dist2 < tail * 0.75) ? 0.78 * Math.pow(1 - dist2 / (tail * 0.75), 1.6) : 0;
            ringEnergy = Math.max(e1, e2);
          }
        }
        let innerEnergy = 0;
        if (!ringInfo || state === 'searching' || state === 'composing') {
          if (state === 'thinking') {
            innerEnergy = 0.35 + 0.55 * (0.5 + 0.5 * Math.sin(sec * 3.1 - (tgt.row + tgt.col) * 0.9));
          } else if (state === 'searching') {
            const scan = (sec * 2.4) % (targetN + 1.4);
            const d = Math.abs(tgt.col - scan + tgt.row * 0.18);
            innerEnergy = Math.max(0, 1 - d * 0.75);
          } else if (state === 'solving') {
            const d = Math.hypot(tgt.row - mid, tgt.col - mid);
            const ang = Math.atan2(tgt.row - mid, tgt.col - mid);
            innerEnergy = 0.25 + 0.75 * (0.5 + 0.5 * Math.sin(sec * 4.6 - d * 1.7 + ang));
          } else if (state === 'composing') {
            const wave = Math.sin(sec * 3.6 - tgt.col * 0.95 + Math.sin(tgt.row * 0.7) * 0.5);
            innerEnergy = 0.22 + 0.72 * (0.5 + 0.5 * wave);
          } else {
            innerEnergy = 0.28 + 0.42 * (0.5 + 0.5 * Math.sin(sec * 2.2 - 0.8));
          }
        }
        intensity = ringInfo ? Math.max(ringEnergy, innerEnergy * 0.45) : innerEnergy;
      }
    }

    const targetR = tgt.active ? tgt.r * (0.72 + 0.44 * intensity) : 0.01;
    const targetOp = tgt.active ? (0.18 + 0.82 * intensity) : 0;
    p.r += (targetR - p.r) * lerp;
    p.op += (targetOp - p.op) * lerp;

    p.el.setAttribute('cx', p.x.toFixed(2));
    p.el.setAttribute('cy', p.y.toFixed(2));
    p.el.setAttribute('r', Math.max(0, p.r).toFixed(2));
    p.el.setAttribute('opacity', p.op.toFixed(3));
    const hot = intensity > 0.52;
    p.el.setAttribute('fill', hot ? hiColor : pal.muted);
    const wantParent = (hot && useGlow && intensity > 0.68) ? gGlow : gBase;
    if (p.el.parentNode !== wantParent) wantParent.append(p.el);
  }
}

function stopLoopIfIdle() {
  if (active.size || !raf) return;
  try { rafWin?.cancelAnimationFrame?.(raf); } catch { /* Frame already unloaded. */ }
  raf = 0;
  rafWin = null;
  lastTs = 0;
}

function startLoop(win) {
  if (raf || !active.size || typeof win?.requestAnimationFrame !== 'function') return;
  lastTs = 0;
  rafWin = win;
  raf = win.requestAnimationFrame(step);
}

function step(ts) {
  raf = 0;
  const win = rafWin;
  rafWin = null;
  if (!active.size) { lastTs = 0; return; }
  const dt = lastTs ? Math.min(0.05, (ts - lastTs) / 1000) : 0.016;
  lastTs = ts;
  const lerp = 1 - Math.exp(-dt * 7.5);
  const sec = ts / 1000;
  for (const inst of [...active]) {
    if (inst.reduced || inst.destroyed) { active.delete(inst); continue; }
    renderOne(inst, sec, lerp, false, false);
  }
  if (active.size) {
    const nextWin = [...active][0]?.win || win;
    if (typeof nextWin?.requestAnimationFrame === 'function') {
      rafWin = nextWin;
      raf = nextWin.requestAnimationFrame(step);
    }
  } else {
    lastTs = 0;
  }
}

export function mountMatrixOrb(container, {size = 20, maxDensity = 6, state = 'thinking', density = 3, glow = true} = {}) {
  const doc = container.ownerDocument || document;
  const win = doc.defaultView || window;
  const mql = typeof win.matchMedia === 'function' ? win.matchMedia('(prefers-reduced-motion: reduce)') : null;
  const svg = doc.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', String(size));
  svg.setAttribute('height', String(size));
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('data-ft-matrix-orb', '');
  svg.style.display = 'block';
  svg.style.overflow = 'visible';

  const defs = doc.createElementNS(NS, 'defs');
  const flt = doc.createElementNS(NS, 'filter');
  const fid = 'ft-orb-glow-' + (++seq);
  flt.setAttribute('id', fid);
  flt.setAttribute('x', '-40%'); flt.setAttribute('y', '-40%');
  flt.setAttribute('width', '180%'); flt.setAttribute('height', '180%');
  const blur = doc.createElementNS(NS, 'feGaussianBlur');
  blur.setAttribute('stdDeviation', size >= 32 ? '0.9' : '0.55');
  blur.setAttribute('result', 'b');
  const merge = doc.createElementNS(NS, 'feMerge');
  const n1 = doc.createElementNS(NS, 'feMergeNode'); n1.setAttribute('in', 'b');
  const n2 = doc.createElementNS(NS, 'feMergeNode'); n2.setAttribute('in', 'SourceGraphic');
  merge.append(n1, n2); flt.append(blur, merge); defs.append(flt); svg.append(defs);

  const gBase = doc.createElementNS(NS, 'g');
  const gGlow = doc.createElementNS(NS, 'g');
  svg.append(gBase, gGlow);

  const maxN = Math.max(3, Math.min(6, Number(maxDensity) || 6));
  const initN = clampDensity(density, maxN);
  const particles = [];
  for (let i = 0; i < 36; i++) {
    const t = particleTarget(i, initN);
    const c = doc.createElementNS(NS, 'circle');
    c.setAttribute('cx', t.x.toFixed(2));
    c.setAttribute('cy', t.y.toFixed(2));
    c.setAttribute('r', t.r.toFixed(2));
    gBase.append(c);
    particles.push({el: c, x: t.x, y: t.y, r: t.r, op: t.active ? 1 : 0});
  }
  container.replaceChildren(svg);

  const inst = {
    win, svg, gBase, gGlow, fid, particles, state, density: initN, maxDensity: maxN, glow,
    reduced: Boolean(mql?.matches), destroyed: false, seenConnected: Boolean(svg.isConnected), detachedTicks: 0,
    destroy() {},
  };

  const onMotion = () => {
    if (inst.destroyed) return;
    inst.reduced = Boolean(mql?.matches);
    if (inst.reduced) {
      active.delete(inst);
      stopLoopIfIdle();
      renderOne(inst, 0, 1, true, true);
    } else if (typeof win.requestAnimationFrame === 'function') {
      active.add(inst);
      startLoop(win);
    }
  };
  if (mql) {
    if (typeof mql.addEventListener === 'function') mql.addEventListener('change', onMotion);
    else if (typeof mql.addListener === 'function') mql.addListener(onMotion);
  }

  inst.destroy = () => {
    if (inst.destroyed) return;
    inst.destroyed = true;
    active.delete(inst);
    stopLoopIfIdle();
    if (mql) {
      if (typeof mql.removeEventListener === 'function') mql.removeEventListener('change', onMotion);
      else if (typeof mql.removeListener === 'function') mql.removeListener(onMotion);
    }
    svg.remove();
  };

  // Always paint the initial frame (including off-screen mounts before DOM insertion).
  renderOne(inst, 0, 1, inst.reduced, true);
  if (!inst.reduced && typeof win.requestAnimationFrame === 'function') {
    active.add(inst);
    startLoop(win);
  }
  return {
    set(next = {}) {
      if (inst.destroyed) return;
      if (next.state) inst.state = next.state;
      if (next.density != null) inst.density = clampDensity(next.density, inst.maxDensity);
      if (inst.reduced) renderOne(inst, 0, 1, true, true);
    },
    destroy() { inst.destroy(); },
  };
}
