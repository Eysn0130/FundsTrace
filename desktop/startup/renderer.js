(() => {
  'use strict';
  const surface = document.querySelector('#startup-surface');
  const brand = document.querySelector('.startup-brand');
  const opticalCanvas = document.querySelector('#startup-optical');
  const psfCanvas = document.querySelector('#startup-psf');
  const statusLabel = document.querySelector('.startup-wait-label');
  const statusPct = document.querySelector('.startup-wait-pct');
  const opticalCtx = opticalCanvas?.getContext?.('2d') || null;
  const psfCtx = psfCanvas?.getContext?.('2d') || null;
  const media = matchMedia('(prefers-reduced-motion: reduce)');
  const bridge = window.FundsTraceStartup;

  const ACCENTS = {
    blue: { hex: '#367cff', rgb: [54, 124, 255] },
    teal: { hex: '#14b8a6', rgb: [20, 184, 166] },
    violet: { hex: '#8b5cf6', rgb: [139, 92, 246] },
    rose: { hex: '#e75b85', rgb: [231, 91, 133] },
    amber: { hex: '#e6ad39', rgb: [230, 173, 57] },
  };
  let theme = 'dark';
  let accent = 'blue';

  const clamp = value => Math.max(0, Math.min(1, value));
  const ease = value => { const x = clamp(value); return x * x * x * (x * (x * 6 - 15) + 10); };
  const step = (time, start, end) => ease((time - start) / (end - start));
  const easeInOutCubic = value => {
    const x = clamp(value);
    return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
  };
  const cubicPt = (p0, p1, p2, p3, t) => {
    const u = 1 - t, tt = t * t, uu = u * u;
    return {
      x: uu * u * p0.x + 3 * uu * t * p1.x + 3 * u * tt * p2.x + tt * t * p3.x,
      y: uu * u * p0.y + 3 * uu * t * p1.y + 3 * u * tt * p2.y + tt * t * p3.y,
    };
  };

  // 32 three-tier depth-of-field converging streamlines (14 far, 12 mid, 6 focal)
  const STREAMS = [];
  const tierCounts = [14, 12, 6];
  let streamIndex = 0;
  for (let tier = 0; tier < 3; tier++) {
    const count = tierCounts[tier];
    for (let j = 0; j < count; j++) {
      const side = j < count / 2 ? -1 : 1;
      const localIdx = j % (count / 2);
      const halfN = Math.max(1, count / 2 - 1);
      const rawNorm = count / 2 === 1 ? 0 : (localIdx / halfN) * 2 - 1;
      const spreadY = rawNorm < 0
        ? rawNorm * (0.48 + tier * 0.04)
        : rawNorm * (0.34 + (tier === 0 ? 0.06 : 0.02));
      const isAmber = tier === 2 && side > 0 && localIdx >= 1;
      STREAMS.push({
        tier,
        side,
        norm: rawNorm,
        spreadY,
        ctrl1Y: spreadY * 0.68 + Math.sin(streamIndex * 1.43) * 0.055,
        ctrl2Y: rawNorm * 0.06 + (rawNorm > 0 ? -0.02 : 0.02),
        speed: tier === 0 ? (0.14 + (j % 4) * 0.015) : tier === 1 ? (0.22 + (j % 4) * 0.018) : (0.29 + (j % 3) * 0.022),
        phase: (streamIndex * 0.317) % 1,
        width: tier === 0 ? 0.48 : tier === 1 ? 0.85 : 1.28,
        baseOp: tier === 0 ? 0.032 : tier === 1 ? 0.058 : 0.088,
        pulseOp: tier === 0 ? 0.24 : tier === 1 ? 0.44 : 0.68,
        tailLen: tier === 0 ? 0.11 : tier === 1 ? 0.16 : 0.20,
        isAmber,
      });
      streamIndex++;
    }
  }

  // Stationary 7-stop farthest-corner cosine-Gaussian veil profile (zero shrinking ellipse)
  const VEIL_STOPS = [0, 18, 35, 52, 68, 84, 100];
  const VEIL_BELLS = VEIL_STOPS.map(s => 0.5 * (1 + Math.cos(Math.PI * Math.pow(s / 100, 1.12))));

  const FINISH_MS = 1650;
  const REDUCED_FINISH_MS = 140;
  const LOCKIN_MS = 180;
  // Real startup milestones from Main. The bar moves to each stage's mark and
  // never runs ahead of the stage actually reached.
  const STAGES = Object.freeze({
    start: { mark: 0.06, text: '正在启动' },
    backend: { mark: 0.2, text: '正在启动数据服务' },
    database: { mark: 0.4, text: '正在准备案件库' },
    workbench: { mark: 0.65, text: '正在打开工作台' },
    data: { mark: 0.85, text: '正在加载案件数据' },
  });
  // A first start (the Agent's runtime is unpacked and checked once after an install or upgrade) gives the data line
  // the first third of the bar and the Agent the rest, so minutes of real unpacking keep the bar moving.
  const FIRST_MARKS = Object.freeze({ start: 0.02, backend: 0.06, database: 0.12, workbench: 0.2, data: 0.3 });
  // The Agent's real steps after the data line (desktop/startup.cjs AGENT_KEYS and AGENT_REASONS; a source test keeps them
  // the same). Main sends each step's position; the text names what is being done.
  const AGENT_TEXT = Object.freeze({
    'agent-unpack': () => '正在准备智能助手',
    'agent-check': () => '正在校验组件',
    'agent-settings': () => '正在应用设置',
    'agent-host': () => '正在启动智能助手',
    'agent-session': () => '正在打开会话',
    'agent-failed': view => 'Agent 暂不可用：' + AGENT_REASONS[view.reason] + '。其余功能可以正常使用',
  });
  const AGENT_REASONS = Object.freeze({
    tar_missing: '系统缺少解压组件', disk_full: '磁盘空间不足', verify_failed: '组件校验未通过', unpack_failed: '组件解包失败',
    path_too_long: '用户目录路径过长', data_unprotected: '案件数据所在磁盘无法设置访问保护', harness_start_failed: 'Agent 组件未能启动', session_failed: '会话未能启动', timeout: '准备时间过长',
  });
  const STAGE_EASE_MS = 600;
  const startedAt = performance.now();
  const rendered = new Map();
  const amber = document.querySelector('.startup-amber-light');
  const animations = [
    document.querySelector('.startup-original-sweep').animate([
      { transform: 'translateX(-32%)' }, { transform: 'translateX(32%)' },
    ], { duration: 1800, delay: 120, easing: 'cubic-bezier(.17,.6,.22,1)', fill: 'both' }),
    amber.animate([{ opacity: 0 }, { opacity: 0.55 }], { duration: 1300, delay: 800, easing: 'ease', fill: 'both' }),
    amber.animate([{ opacity: 0.55, easing: 'ease-in-out' }, { opacity: 0.62, offset: 0.5, easing: 'ease-in-out' }, { opacity: 0.3 }], { duration: 3600, delay: 2100, easing: 'linear' }),
    amber.animate([{ opacity: 0.3, easing: 'ease-in-out' }, { opacity: 0.62, offset: 0.5, easing: 'ease-in-out' }, { opacity: 0.3 }], { duration: 3600, delay: 5700, easing: 'linear', iterations: Infinity }),
  ];
  for (const animation of animations) { animation.pause(); animation.currentTime = 0; }

  let phase = 'waiting';
  let stage = 'start';
  let firstStart = false;
  let agentView = null;
  let stageFrom = 0;
  let stageAt = 0;
  let opticalDrawnAt = -Infinity;
  let opticalDpr = 1;
  let reduced = media.matches;
  let handoffAt = 0;
  let handoffStartProgress = 0;
  let finishDuration = FINISH_MS;
  let currentProgress = 0;
  let lastElapsed = 0;
  let lastHandoffP = 0;
  let lastIsReady = false;
  let displayedStageText = '';
  let stageChangedAt = -1000;
  let vw = 1200, vh = 800, dpr = 1;
  // The approved 132px mark is drawn slightly larger; layout stays in 132px units.
  const BRAND_SCALE = 1.12;
  const LOGO_HALF = 66;
  let logoAnchor = { x: 600, y: 400, size: 132 * BRAND_SCALE };
  let raf = null, handoffTimer;
  let unsubscribe = () => {};

  function setRaw(name, text) {
    if (rendered.get(name) === text) return;
    rendered.set(name, text);
    surface.style.setProperty(`--${name}`, text);
  }
  function property(name, value, unit = '') {
    setRaw(name, `${value.toFixed(5)}${unit}`);
  }

  // Where the bar heads now: the Agent's step once Main sends it, otherwise the data line's stage on the current scale.
  // It never heads below where it already is.
  function stageMark(name) { return firstStart ? FIRST_MARKS[name] : STAGES[name].mark; }
  function targetMark() { return Math.max(stageFrom, agentView ? agentView.at : stageMark(stage)); }
  function waitingProgress(elapsed) {
    const mark = targetMark();
    if (reduced) return mark;
    return clamp(stageFrom + (mark - stageFrom) * ease((elapsed - stageAt) / STAGE_EASE_MS));
  }

  function statusFor(isReady) {
    return isReady ? '工作区准备就绪' : agentView ? AGENT_TEXT[agentView.key](agentView) : STAGES[stage].text;
  }

  function drawPsfStar(c, x, y, intensity, amberBias, isLight, wingScale = 1) {
    if (intensity <= 0.01) return;
    const [ar, ag, ab] = ACCENTS[accent].rgb;
    c.save();
    c.globalCompositeOperation = isLight ? 'source-over' : 'lighter';
    const layers = [
      { len: 62 * wingScale, lw: 0.7, a: 0.14 * intensity, col: `${ar},${ag},${ab}` },
      { len: 32 * wingScale, lw: 0.85, a: 0.30 * intensity, col: amberBias > 0.5 ? '245,185,71' : `${ar},${ag},${ab}` },
      { len: 15 * wingScale, lw: 1.0, a: 0.64 * intensity, col: isLight ? `${ar},${ag},${ab}` : '236,245,255' },
      { len: 5.5 * wingScale, lw: 1.3, a: 0.96 * intensity, col: amberBias > 0.4 ? '255,238,190' : (isLight ? `${ar},${ag},${ab}` : '255,255,255') },
    ];
    for (const l of layers) {
      const g = c.createLinearGradient(x - l.len, y, x + l.len, y);
      g.addColorStop(0, `rgba(${l.col},0)`);
      g.addColorStop(0.5, `rgba(${l.col},${(isLight ? l.a * 0.88 : l.a).toFixed(4)})`);
      g.addColorStop(1, `rgba(${l.col},0)`);
      c.strokeStyle = g;
      c.lineWidth = l.lw;
      c.beginPath();
      c.moveTo(x - l.len, y);
      c.lineTo(x + l.len, y);
      c.stroke();
    }
    const vLen = 5.2 * wingScale;
    const vg = c.createLinearGradient(x, y - vLen, x, y + vLen);
    const vCol = amberBias > 0.4 ? '255,232,172' : (isLight ? `${ar},${ag},${ab}` : '236,246,255');
    vg.addColorStop(0, `rgba(${vCol},0)`);
    vg.addColorStop(0.5, `rgba(${vCol},${(0.54 * intensity).toFixed(4)})`);
    vg.addColorStop(1, `rgba(${vCol},0)`);
    c.strokeStyle = vg;
    c.lineWidth = 0.65;
    c.beginPath();
    c.moveTo(x, y - vLen);
    c.lineTo(x, y + vLen);
    c.stroke();

    const coreR = c.createRadialGradient(x, y, 0, x, y, 3.8);
    coreR.addColorStop(0, isLight ? `rgba(${ar},${ag},${ab},${(0.95 * intensity).toFixed(3)})` : `rgba(255,250,236,${(0.98 * intensity).toFixed(3)})`);
    coreR.addColorStop(0.45, amberBias > 0.4 ? `rgba(245,185,71,${(0.46 * intensity).toFixed(3)})` : `rgba(${ar},${ag},${ab},${(0.38 * intensity).toFixed(3)})`);
    coreR.addColorStop(1, 'rgba(0,0,0,0)');
    c.fillStyle = coreR;
    c.beginPath();
    c.arc(x, y, 3.8, 0, Math.PI * 2);
    c.fill();
    c.restore();
  }

  function drawPsfProgress(progress, elapsed, handoffP, isReady) {
    if (!psfCtx || !psfCanvas) return;
    const w = 320, h = 32, cy = h * 0.5;
    psfCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    psfCtx.clearRect(0, 0, w, h);

    const [ar, ag, ab] = ACCENTS[accent].rgb;
    const isLight = theme === 'light';
    const pad = 12, trackW = w - pad * 2;

    const baseG = psfCtx.createLinearGradient(pad, cy, w - pad, cy);
    const baseCol = isLight ? '41,40,37' : '182,208,238';
    baseG.addColorStop(0, `rgba(${baseCol},0)`);
    baseG.addColorStop(0.14, `rgba(${baseCol},0.17)`);
    baseG.addColorStop(0.86, `rgba(${baseCol},0.17)`);
    baseG.addColorStop(1, `rgba(${baseCol},0)`);
    psfCtx.strokeStyle = baseG;
    psfCtx.lineWidth = 0.8;
    psfCtx.beginPath();
    psfCtx.moveTo(pad, cy);
    psfCtx.lineTo(w - pad, cy);
    psfCtx.stroke();

    const tipX = pad + trackW * progress;
    if (progress <= 0.005) return;

    psfCtx.save();
    psfCtx.globalCompositeOperation = isLight ? 'source-over' : 'lighter';
    const sheath = psfCtx.createLinearGradient(pad, cy, tipX, cy);
    sheath.addColorStop(0, `rgba(${ar},${ag},${ab},0)`);
    sheath.addColorStop(0.32, `rgba(${ar},${ag},${ab},${isLight ? 0.12 : 0.24})`);
    sheath.addColorStop(0.90, `rgba(245,185,71,${isLight ? 0.15 : 0.28})`);
    sheath.addColorStop(1, 'rgba(255,240,200,0.06)');
    psfCtx.strokeStyle = sheath;
    psfCtx.lineWidth = 4.6;
    psfCtx.beginPath();
    psfCtx.moveTo(pad, cy);
    psfCtx.lineTo(tipX, cy);
    psfCtx.stroke();

    const core = psfCtx.createLinearGradient(pad, cy, tipX, cy);
    core.addColorStop(0, `rgba(${ar},${ag},${ab},0.06)`);
    core.addColorStop(0.24, `rgba(${ar},${ag},${ab},0.88)`);
    core.addColorStop(0.86, isLight ? `rgba(${ar},${ag},${ab},1)` : 'rgba(235,245,255,0.96)');
    core.addColorStop(1, isLight ? 'rgba(212,146,26,1)' : 'rgba(255,232,174,1)');
    psfCtx.strokeStyle = core;
    psfCtx.lineWidth = 1.4;
    psfCtx.beginPath();
    psfCtx.moveTo(pad, cy);
    psfCtx.lineTo(tipX, cy);
    psfCtx.stroke();

    if (!reduced && !isReady && tipX - pad > 40) {
      const pWave = (elapsed % 1900) / 1900;
      const wx = pad + easeInOutCubic(pWave) * (tipX - pad);
      const wg = psfCtx.createLinearGradient(wx - 28, cy, wx + 28, cy);
      const wOp = 0.55 * step(pWave, 0.05, 0.22) * (1 - step(pWave, 0.78, 0.96));
      wg.addColorStop(0, 'rgba(255,255,255,0)');
      wg.addColorStop(0.5, isLight ? `rgba(${ar},${ag},${ab},${(wOp * 0.7).toFixed(3)})` : `rgba(240,248,255,${wOp.toFixed(3)})`);
      wg.addColorStop(1, 'rgba(255,255,255,0)');
      psfCtx.strokeStyle = wg;
      psfCtx.lineWidth = 1.6;
      psfCtx.beginPath();
      psfCtx.moveTo(Math.max(pad, wx - 28), cy);
      psfCtx.lineTo(Math.min(tipX, wx + 28), cy);
      psfCtx.stroke();
    }

    if (!reduced && handoffP > 0 && handoffP < 0.55) {
      const gOp = step(handoffP, 0, 0.14) * (1 - step(handoffP, 0.22, 0.52));
      const hg = psfCtx.createLinearGradient(pad, cy, w - pad, cy);
      hg.addColorStop(0, 'rgba(255,255,255,0)');
      hg.addColorStop(0.35, `rgba(${ar},${ag},${ab},${(0.45 * gOp).toFixed(3)})`);
      hg.addColorStop(0.65, `rgba(255,236,184,${(0.75 * gOp).toFixed(3)})`);
      hg.addColorStop(1, 'rgba(255,255,255,0)');
      psfCtx.strokeStyle = hg;
      psfCtx.lineWidth = 2.4;
      psfCtx.beginPath();
      psfCtx.moveTo(pad, cy);
      psfCtx.lineTo(w - pad, cy);
      psfCtx.stroke();
    }
    psfCtx.restore();

    if (!reduced) {
      drawPsfStar(psfCtx, tipX, cy, isReady ? 1.18 : 0.96, isReady ? 0.85 : 0.36, isLight, isReady ? 1.32 : 0.98);
    }
  }

  function drawOpticalField(elapsed, progress, handoffP) {
    if (!opticalCtx || !opticalCanvas) return;
    opticalCtx.setTransform(opticalDpr, 0, 0, opticalDpr, 0, 0);
    opticalCtx.clearRect(0, 0, vw, vh);
    if (reduced) return;

    const [ar, ag, ab] = ACCENTS[accent].rgb;
    const isLight = theme === 'light';
    const cx = logoAnchor.x;
    const cy = logoAnchor.y;
    const halfIcon = logoAnchor.size * 0.48;
    const dimOnHandoff = handoffP > 0 ? (1 - step(handoffP, 0.22, 0.78)) : 1;
    const sweepPeak = step(elapsed, 120, 780) * (1 - step(elapsed, 1100, 2100));
    const breathe = 0.5 + 0.5 * Math.sin((elapsed / 3800) * Math.PI * 2);
    const energy = 0.52 + 0.48 * progress;

    // 1. Dual-tone volumetric backlight core behind Logo (sapphire + bottom-right sovereign amber)
    const radCore = opticalCtx.createRadialGradient(cx - 18, cy - 14, 14, cx, cy, Math.max(vw, vh) * 0.42);
    radCore.addColorStop(0, `rgba(${ar},${ag},${ab},${((isLight ? 0.11 : 0.23 * energy + 0.045 * sweepPeak + 0.03 * breathe) * dimOnHandoff).toFixed(4)})`);
    radCore.addColorStop(0.40, `rgba(${ar},${ag},${ab},${((isLight ? 0.035 : 0.075 * energy) * dimOnHandoff).toFixed(4)})`);
    radCore.addColorStop(1, 'rgba(0,0,0,0)');
    opticalCtx.fillStyle = radCore;
    opticalCtx.fillRect(0, 0, vw, vh);

    const radAmber = opticalCtx.createRadialGradient(cx + 36, cy + 32, 6, cx + 28, cy + 26, 210);
    radAmber.addColorStop(0, `rgba(245,185,71,${((isLight ? 0.10 : 0.15 * energy + 0.04 * breathe) * dimOnHandoff).toFixed(4)})`);
    radAmber.addColorStop(0.55, `rgba(245,185,71,${((isLight ? 0.025 : 0.042 * energy) * dimOnHandoff).toFixed(4)})`);
    radAmber.addColorStop(1, 'rgba(0,0,0,0)');
    opticalCtx.fillStyle = radAmber;
    opticalCtx.fillRect(0, 0, vw, vh);

    // 2. 32 three-tier depth-of-field converging streamlines flowing into Logo center
    opticalCtx.save();
    opticalCtx.globalCompositeOperation = isLight ? 'source-over' : 'lighter';
    const convergeBoost = handoffP > 0 ? 1 + step(handoffP, 0, 0.28) * 1.65 : 1;
    for (const s of STREAMS) {
      const p0 = { x: s.side < 0 ? -48 : vw + 48, y: cy + s.spreadY * vh };
      const p1 = { x: cx + s.side * vw * 0.34, y: cy + s.ctrl1Y * vh };
      const p2 = { x: cx + s.side * vw * 0.13, y: cy + s.ctrl2Y * vh };
      const p3 = { x: cx + s.side * 6, y: cy + s.norm * 10 };

      const lg = opticalCtx.createLinearGradient(p0.x, p0.y, p3.x, p3.y);
      const col = s.isAmber ? '245,185,71' : `${ar},${ag},${ab}`;
      const bOp = (isLight ? s.baseOp * 1.35 : s.baseOp * (0.75 + 0.35 * progress)) * dimOnHandoff;
      lg.addColorStop(0, `rgba(${col},0)`);
      lg.addColorStop(0.18, `rgba(${col},${(bOp * 0.75).toFixed(4)})`);
      lg.addColorStop(0.76, `rgba(${col},${(bOp * 1.15).toFixed(4)})`);
      lg.addColorStop(0.92, `rgba(${col},${(bOp * 0.40).toFixed(4)})`);
      lg.addColorStop(1, `rgba(${col},0)`);

      opticalCtx.beginPath();
      opticalCtx.moveTo(p0.x, p0.y);
      opticalCtx.bezierCurveTo(p1.x, p1.y, p2.x, p2.y, p3.x, p3.y);
      opticalCtx.strokeStyle = lg;
      opticalCtx.lineWidth = s.width * 0.78;
      opticalCtx.stroke();

      const tHead = ((elapsed * 0.00025 * s.speed * 4.4 * convergeBoost) + s.phase) % 1;
      const segs = 7;
      for (let k = 0; k < segs; k++) {
        const tA = tHead - ((k + 1) / segs) * s.tailLen;
        const tB = tHead - (k / segs) * s.tailLen;
        if (tB <= 0.02 || tA >= 0.96) continue;
        const ca = cubicPt(p0, p1, p2, p3, clamp(tA));
        const cb = cubicPt(p0, p1, p2, p3, clamp(tB));
        const dist = Math.hypot(cb.x - cx, cb.y - cy);
        const absorbFade = step(dist, 48, 92);
        const env = step(tHead, 0.04, 0.22) * absorbFade;
        const segFade = 1 - k / segs;
        const alpha = (isLight ? s.pulseOp * 0.75 : s.pulseOp) * segFade * env * energy * dimOnHandoff;
        if (alpha <= 0.005) continue;
        opticalCtx.beginPath();
        opticalCtx.moveTo(ca.x, ca.y);
        opticalCtx.lineTo(cb.x, cb.y);
        opticalCtx.strokeStyle = s.isAmber
          ? `rgba(255,222,140,${alpha.toFixed(4)})`
          : (k === 0 && s.tier === 2 && !isLight ? `rgba(236,246,255,${(alpha * 1.18).toFixed(4)})` : `rgba(${ar},${ag},${ab},${alpha.toFixed(4)})`);
        opticalCtx.lineWidth = s.width * (0.45 + 0.85 * segFade);
        opticalCtx.lineCap = 'round';
        opticalCtx.stroke();
      }
    }

    // 3. Soft sweep-coupled atmospheric backlight pulse (zero outer border around icon)
    if (!isLight && sweepPeak > 0.01) {
      const sweepGlow = opticalCtx.createRadialGradient(cx - 10, cy - 10, 8, cx, cy, halfIcon * 1.65);
      sweepGlow.addColorStop(0, `rgba(218,238,255,${(0.14 * sweepPeak * dimOnHandoff).toFixed(4)})`);
      sweepGlow.addColorStop(0.55, `rgba(${ar},${ag},${ab},${(0.08 * sweepPeak * dimOnHandoff).toFixed(4)})`);
      sweepGlow.addColorStop(1, 'rgba(0,0,0,0)');
      opticalCtx.fillStyle = sweepGlow;
      opticalCtx.fillRect(cx - halfIcon * 1.8, cy - halfIcon * 1.8, halfIcon * 3.6, halfIcon * 3.6);
    }
    opticalCtx.restore();

    // 4. Typography & Progress Sanctuary Mask behind title & rail
    opticalCtx.save();
    const sancY = cy + logoAnchor.size * 0.5 + 114 * logoAnchor.size / 132;
    // Unit circle squashed into a 260x150 ellipse so the fade has no straight edge.
    opticalCtx.translate(cx, sancY);
    opticalCtx.scale(1, 150 / 260);
    const sancGrad = opticalCtx.createRadialGradient(0, 0, 45, 0, 0, 260);
    const bgRgb = isLight ? '247,246,242' : '5,9,16';
    sancGrad.addColorStop(0, `rgba(${bgRgb},${(0.86 * dimOnHandoff).toFixed(4)})`);
    sancGrad.addColorStop(0.55, `rgba(${bgRgb},${(0.52 * dimOnHandoff).toFixed(4)})`);
    sancGrad.addColorStop(1, `rgba(${bgRgb},0)`);
    opticalCtx.fillStyle = sancGrad;
    opticalCtx.fillRect(-260, -260, 520, 520);
    opticalCtx.restore();
  }

  function resize() {
    if (phase === 'complete' || phase === 'disposed') return;
    vw = Math.max(1, surface.clientWidth);
    vh = Math.max(1, surface.clientHeight);
    const bw = Math.max(1, brand.offsetWidth);
    const bh = Math.max(1, brand.offsetHeight);
    // The mark's centre sits at the window centre and the caption and progress
    // hang below it. In a short window the group first rises (never past the
    // 24px margin) and only shrinks when the whole group no longer fits.
    const scale = Math.max(0, Math.min(BRAND_SCALE, (vw - 48) / bw, (vh - 48) / bh));
    const lift = Math.max(0, vh * 0.5 + (bh - LOGO_HALF) * scale - (vh - 24));
    property('brand-scale', scale);
    property('brand-lift', lift, 'px');
    dpr = Math.min(2, window.devicePixelRatio || 1);
    // Soft light needs no high-DPI buffer; this keeps low-end GPUs and CPU raster cheap.
    opticalDpr = 1;
    if (opticalCanvas) {
      const ow = Math.round(vw * opticalDpr), oh = Math.round(vh * opticalDpr);
      if (opticalCanvas.width !== ow || opticalCanvas.height !== oh) {
        opticalCanvas.width = ow;
        opticalCanvas.height = oh;
      }
    }
    if (psfCanvas) {
      const pw = Math.round(320 * dpr), ph = Math.round(32 * dpr);
      if (psfCanvas.width !== pw || psfCanvas.height !== ph) {
        psfCanvas.width = pw;
        psfCanvas.height = ph;
      }
    }
    logoAnchor = {
      x: vw * 0.5,
      y: vh * 0.5 - lift,
      size: 132 * scale,
    };
    drawOpticalField(lastElapsed, currentProgress, lastHandoffP);
    drawPsfProgress(currentProgress, lastElapsed, lastHandoffP, lastIsReady);
  }

  const unsubscribeAppearance = bridge.onAppearance?.(value => {
    theme = value.theme === 'light' ? 'light' : 'dark';
    accent = Object.hasOwn(ACCENTS, value.accent) ? value.accent : 'blue';
    document.documentElement.dataset.theme = value.theme;
    document.documentElement.dataset.translucency = String(value.translucency);
    document.documentElement.style.setProperty('--startup-accent', ACCENTS[accent].hex);
    drawOpticalField(lastElapsed, currentProgress, lastHandoffP);
    drawPsfProgress(currentProgress, lastElapsed, lastHandoffP, lastIsReady);
  });

  const observer = new ResizeObserver(resize);
  observer.observe(surface);
  // Font resolution may change intrinsic height without changing the viewport.
  observer.observe(brand);

  // Keep the optical track, CSS rail and number on the same five-decimal
  // value, including frames just below a half-percent rounding boundary.
  const trackValue = value => Number(value.toFixed(5));

  function renderTelemetry(elapsed, progress, isReady) {
    const pctText = `${String(Math.round(progress * 100)).padStart(2, '0')}%`;
    if (statusPct && statusPct.textContent !== pctText) statusPct.textContent = pctText;
    const nextStage = statusFor(isReady);
    if (nextStage !== displayedStageText) {
      const hadPrevious = displayedStageText !== '';
      displayedStageText = nextStage;
      if (statusLabel) statusLabel.textContent = nextStage;
      if (hadPrevious) stageChangedAt = elapsed;
    }
    const fadeAge = elapsed - stageChangedAt;
    const labelOp = (!reduced && stageChangedAt >= 0 && fadeAge >= 0 && fadeAge < 180)
      ? (0.28 + 0.72 * ease(fadeAge / 180))
      : 1;
    property('label-opacity', labelOp);
  }

  function renderWaiting(now) {
    const elapsed = Math.max(0, now - startedAt);
    lastElapsed = elapsed;
    lastHandoffP = 0;
    lastIsReady = false;
    currentProgress = trackValue(waitingProgress(elapsed));
    property('backdrop-opacity', 1);
    setRaw('veil-mask', 'none');
    property('content-opacity', 1);
    property('content-scale', 1);
    property('progress', currentProgress);
    renderTelemetry(elapsed, currentProgress, false);
  }

  function renderHandoff(now) {
    const elapsed = Math.max(0, now - startedAt);
    const handoffElapsed = Math.max(0, now - handoffAt);
    const handoffP = clamp(handoffElapsed / finishDuration);
    lastElapsed = elapsed;
    lastHandoffP = handoffP;
    if (reduced) {
      currentProgress = 1;
      lastIsReady = true;
      property('progress', 1);
      property('backdrop-opacity', 1);
      setRaw('veil-mask', 'none');
      property('content-opacity', 1);
      property('content-scale', 1);
      property('exit-opacity', 1 - step(handoffP, 0.04, 0.96));
      renderTelemetry(elapsed, 1, true);
      return handoffElapsed >= finishDuration;
    }

    currentProgress = trackValue(handoffStartProgress + (1 - handoffStartProgress) * ease(clamp(handoffElapsed / 260)));
    lastIsReady = currentProgress >= 0.995;
    property('progress', currentProgress);
    property('backdrop-opacity', 1);
    renderTelemetry(elapsed, currentProgress, lastIsReady);

    const p = clamp((handoffElapsed - LOCKIN_MS) / Math.max(1, finishDuration - LOCKIN_MS));
    if (p <= 0) {
      setRaw('veil-mask', 'none');
      property('content-opacity', 1);
      property('content-scale', 1);
      property('exit-opacity', 1);
    } else {
      const edgeA = Math.pow(1 - ease(clamp(p / 0.48)), 1.25);
      const centerA = Math.pow(1 - ease(clamp((p - 0.28) / 0.72)), 1.35);
      const parts = VEIL_STOPS.map((s, idx) => {
        const a = edgeA + (centerA - edgeA) * VEIL_BELLS[idx];
        return `rgba(0,0,0,${clamp(a).toFixed(4)}) ${s}%`;
      });
      setRaw('veil-mask', `radial-gradient(ellipse farthest-corner at 50% 50%, ${parts.join(', ')})`);
      property('content-opacity', 1 - step(p, 0.26, 0.86));
      property('content-scale', 1 + 0.014 * ease(clamp((p - 0.26) / 0.64)));
      property('exit-opacity', 1 - step(p, 0.72, 1));
    }
    return handoffElapsed >= finishDuration;
  }

  function renderVisuals(now) {
    const elapsed = Math.max(0, now - startedAt);
    if (!reduced) for (const animation of animations) animation.currentTime = elapsed;
    // The light field runs at 30 fps, and at about 12 fps once a start is slow,
    // so the curtain does not compete with the data service for CPU.
    const interval = phase === 'waiting' && elapsed > 10_000 ? 80 : 33;
    if (phase !== 'waiting' || now - opticalDrawnAt >= interval) {
      opticalDrawnAt = now;
      drawOpticalField(elapsed, currentProgress, lastHandoffP);
    }
    drawPsfProgress(currentProgress, elapsed, lastHandoffP, lastIsReady);
  }

  function cleanup() {
    cancelAnimationFrame(raf);
    clearTimeout(handoffTimer);
    observer.disconnect();
    unsubscribe();
    unsubscribeAppearance?.();
    media.removeEventListener('change', motionChanged);
    for (const animation of animations) animation.cancel();
  }

  function onFrame(now) {
    raf = null;
    tick(now);
  }

  function tick(now) {
    if (phase === 'complete' || phase === 'disposed') return;
    if (phase === 'waiting') {
      renderWaiting(now);
    } else {
      const done = renderHandoff(now);
      if (done) {
        property('exit-opacity', 0);
        phase = 'complete';
        surface.dataset.phase = phase;
        cleanup();
        bridge.complete();
        return;
      }
    }
    renderVisuals(now);
    raf = requestAnimationFrame(onFrame);
  }

  // A visible curtain can stop receiving frames. Only finish a ready handoff
  // with a frame still pending, never one whose drawing failed.
  function checkHandoffEnd() {
    if (phase !== 'handoff' || raf === null) return;
    const now = performance.now();
    const remaining = finishDuration - (now - handoffAt);
    if (remaining > 0) handoffTimer = setTimeout(checkHandoffEnd, Math.ceil(remaining));
    else tick(now);
  }

  function beginHandoff() {
    if (phase !== 'waiting') return;
    const now = performance.now();
    renderWaiting(now);
    renderVisuals(now);
    handoffAt = now;
    handoffStartProgress = currentProgress;
    finishDuration = reduced ? REDUCED_FINISH_MS : FINISH_MS;
    phase = 'handoff';
    surface.dataset.phase = phase;
    handoffTimer = setTimeout(checkHandoffEnd, finishDuration);
  }

  function motionChanged() {
    // Keep an in-flight handoff on its original duration and curve.
    if (phase !== 'waiting') return;
    reduced = media.matches;
    document.documentElement.dataset.motion = reduced ? 'reduce' : 'full';
    const now = performance.now();
    renderWaiting(now);
    renderVisuals(now);
  }

  document.documentElement.dataset.motion = reduced ? 'reduce' : 'full';
  resize();
  renderWaiting(startedAt);
  renderVisuals(startedAt);
  media.addEventListener('change', motionChanged);
  const restart = () => { stageFrom = currentProgress; stageAt = Math.max(0, performance.now() - startedAt); };
  const unsubscribeStage = bridge.onStage?.(name => {
    if (phase !== 'waiting' || !Object.hasOwn(STAGES, name) || STAGES[name].mark <= STAGES[stage].mark) return;
    restart();
    stage = name;
  }) || (() => {});
  const unsubscribeScale = bridge.onScale?.(name => {
    if (phase !== 'waiting' || name !== 'first' || firstStart) return;
    restart();
    firstStart = true;
  }) || (() => {});
  const unsubscribeAgent = bridge.onAgent?.(view => {
    if (phase !== 'waiting' || !view || !Object.hasOwn(AGENT_TEXT, view.key) || (agentView && view.at < agentView.at)) return;
    if (view.key === 'agent-failed' && !Object.hasOwn(AGENT_REASONS, view.reason)) return;
    // A stream of count updates must not keep restarting the ease from zero.
    if (view.key !== agentView?.key || view.n === undefined) restart();
    agentView = view;
  }) || (() => {});
  const unsubscribeReady = bridge.onReady(beginHandoff);
  unsubscribe = () => { unsubscribeStage(); unsubscribeScale(); unsubscribeAgent(); unsubscribeReady(); };
  window.addEventListener('pagehide', () => {
    if (phase === 'complete' || phase === 'disposed') return;
    phase = 'disposed';
    cleanup();
  }, { once: true });
  raf = requestAnimationFrame(onFrame);
})();
