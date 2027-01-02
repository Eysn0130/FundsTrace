/* What the user makes on a canvas is kept with the case without a save of his own: its notes, groups, fixed accounts,
 * styles, display choices, account positions and hand-made lines. The default canvas has no name and keeps all of it
 * this way; a named canvas keeps what was made since it was last saved. Opening the canvas shows it again.
 * Filters, hidden accounts and amounts are not kept: they always come from the current read.
 *
 * Every write names itself by a new revision and says which ones this page knows. The service refuses a page that has
 * not seen the newest, so that two windows never write over each other unsaid. */
(function () {
  'use strict';
  // The arrangement of a larger canvas is written too often for its size, and is computed again on opening.
  const LIMIT = 2000, DELAY = 600, SOON = 100, AGAIN = 30000, KEEPALIVE = 60000;
  const LAYOUTS = ['auto', 'force', 'structural', 'dagre', 'partition'], TYPES = ['line', 'polyline', 'quadratic', 'loop'];
  const WORK = ['annotations', 'groups', 'pinnedAccounts', 'nodeStyles', 'nodeLabels', 'edgeLabels', 'edgeStyles', 'amountWidth'];
  const ELSEWHERE = '这张画布在另一个窗口有更新的内容，本窗口之后的改动不会自动保存。重新打开画布可查看更新的内容；要留下本窗口的改动，请另存为新画布。';
  const DROPPED = '这张画布在另一个窗口有更新的内容，已按更新的内容显示。本窗口最后的改动没有保存。';
  const UNSAVED = '画布上的改动暂时没有保存，稍后会自动重试。';
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const point = value => finite(value?.x) && finite(value?.y);
  const round = value => Math.round(value * 100) / 100;
  // By case and canvas: what this window last read or handed over for writing, and the revisions it knows.
  const books = new Map(), waiting = new Map();
  let timer = null, due = 0, opened = '', taken = null, received = null, writing = null;

  const binding = (context = caseContext()) => [context.caseId, context.canvasId || 0, context.generation, context.canvasGeneration].join();
  const key = () => `${state.caseId}:${state.canvasId || 0}`;
  // Readings may list the same accounts in another order.
  const ordered = value => Object.fromEntries(Object.entries(value || {}).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
  const arrangementText = kept => kept?.positions ? JSON.stringify({ layout: kept.layout, direction: kept.direction,
    positions: ordered(kept.positions), lines: ordered(kept.lines) }) : '';

  /* The arrangement on screen, '' where none is kept (an empty or a very large canvas), or null while there is none. */
  const arrangement = () => layoutJob ? null : pictureOf(state);
  function pictureOf(view) {
    const { nodes, edges } = state.lastGraph;
    if (!nodes.length || nodes.length > LIMIT) return '';
    const positions = [], lines = [];  // Pairs, so that any account text stays an ordinary key.
    for (const { account } of nodes) {
      const at = view.positions[account];
      if (!point(at)) return null;  // Not arranged yet.
      positions.push([account, [round(at.x), round(at.y)]]);
    }
    for (const edge of edges) {
      const id = edgeKey(edge), line = {};
      if (view.edgeBendPos[id]?.length) line.bend = view.edgeBendPos[id].map(p => [round(p.x), round(p.y)]);
      if (finite(view.edgeLabelPos[id])) line.label = view.edgeLabelPos[id];
      if (view.edgeTypes[id]) line.type = view.edgeTypes[id];
      if (Object.keys(line).length) lines.push([id, line]);
    }
    return arrangementText({ layout: view.layout, direction: view.layoutDirection,
      positions: Object.fromEntries(positions), lines: Object.fromEntries(lines) });
  }
  const workText = () => JSON.stringify({
    ...Object.fromEntries(WORK.map(name => [name, state.presentation[name]])),
    display: { edgeType: state.edgeType, edgeLabels: [...state.edgeLabels].sort(), showIds: state.showIds, showPhotos: state.showPhotos,
      labelMode: state.graphView.labelMode },
  });

  function newRevision() { return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join(''); }
  function say(book, text) { if (book.said !== text) { book.said = text; toast(text, 'warn', null); } }
  // Another window wrote this canvas since this one read it. Nothing more is written from here. A window in which the
  // user made nothing has nothing to say about it.
  function refused(book, work) {
    book.stopped = true;
    if (book.touched || work !== book.opening) say(book, ELSEWHERE);
  }

  async function write(entry) {
    const { book, caseId, canvasId, arrangement: picture, work } = entry, revision = newRevision();
    const body = `{"case_id":${caseId},"canvas_id":${canvasId},"revision":"${revision}","known":${JSON.stringify(book.known.slice(-64))},`
      + `"draft":{${picture ? picture.slice(1, -1) + ',' : ''}"work":${work}}}`;
    book.known.push(revision);  // It may arrive even where its answer is lost.
    let response;
    try {
      response = await fetch('/api/canvases/draft', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body,
        keepalive: new TextEncoder().encode(body).length < KEEPALIVE });
    } catch (_) { response = { ok: false, status: 0 }; }
    if (response.ok) {
      book.known.splice(0, book.known.indexOf(revision));
      if (book.said === UNSAVED) book.said = '';
      return true;
    }
    if (response.status === 409 && response.headers?.get?.('X-FundsTrace-Canvas-Error') === 'draft') { refused(book, work); return true; }
    if (response.status === 404) return true;  // The case or the canvas is gone.
    if ([413, 422].includes(response.status)) { say(book, '画布内容过大，最近的改动没有保存。请减少标注或连线样式后重试。'); return true; }
    // The service is busy with a case for longer, out of reach or short of space: sent again without another change.
    if (response.status !== 409 || entry.again) say(book, UNSAVED);
    return false;
  }
  // Gives the write up, or puts it back for later where it failed and nothing newer waits.
  async function attempt(id, entry) {
    waiting.delete(id);
    if (await write(entry) || waiting.has(id) || entry.book.held) return;
    waiting.set(id, { ...entry, later: true, again: true });
    setTimeout(() => { const kept = waiting.get(id); if (kept?.later) { kept.later = false; void send(); } }, AGAIN);
  }
  const next = () => [...waiting].find(([, entry]) => !entry.book.held && !entry.later);
  // One request at a time, the newest content last.
  async function send() {
    if (writing) return;
    try {
      for (let found; (found = next());) await (writing = attempt(...found));
    } finally { writing = null; }
  }
  const settled = async () => { while (writing) { await writing; await null; } };

  function save() {
    clearTimeout(timer); timer = null;
    const book = books.get(key());
    if (!book || opened !== binding()) return undefined;  // Never what a failed or unfinished opening shows.
    // While another page covers it, a canvas has its work but no picture to go by.
    const work = workText(), shown = document.querySelector('#graphPage')?.inert || state.graphLoading || state.firstScreen || state.screenFailed || state.screenRefreshRequired
      || state.pendingCanvasRestore ? null : arrangement();
    // Opening a named canvas that had to be arranged is no change to it.
    if (book.unsettled && shown !== null) { book.unsettled = false; book.arrangement = shown; }
    const picture = shown ?? book.arrangement;
    if (work === book.work && picture === book.arrangement) return undefined;
    if (book.stopped) { if (book.touched || work !== book.opening) say(book, ELSEWHERE); return undefined; }
    book.work = work; book.arrangement = picture;
    waiting.set(key(), { book, caseId: state.caseId, canvasId: state.canvasId || 0, arrangement: picture, work });
    return send();
  }
  // Ready within this time whatever follows: a graph that keeps reporting itself must not put the write off for ever.
  function schedule(wait = DELAY) {
    if (!state.caseId || opened !== binding()) return;
    const at = Date.now() + wait;
    if (timer !== null && due <= at) return;
    clearTimeout(timer); due = at; timer = setTimeout(save, wait);
  }

  // What the read of a named canvas says of it, for the opening under way.
  function receive(context, draft) { received = { at: binding(context), draft: draft || null }; }

  function place(kept, graph) {
    const positions = [];
    for (const { account } of graph.nodes) {
      const at = Object.hasOwn(kept.positions || {}, account) ? kept.positions[account] : null;
      if (Array.isArray(at) && at.length === 2 && at.every(finite)) positions.push([account, { x: at[0], y: at[1] }]);
    }
    // A graph that has outgrown it is arranged anew: few old places among many new accounts make no picture.
    if (!positions.length || positions.length < graph.nodes.length * .75) return false;
    state.positions = Object.fromEntries(positions);
    state.edgeBendPos = {}; state.edgeLabelPos = {}; state.edgeTypes = {}; state.edgeSnapshotLabels = {}; state.graphView.autoRoutes = {};
    state.layout = LAYOUTS.includes(kept.layout) ? kept.layout : 'auto';
    state.layoutDirection = kept.direction === 'TB' ? 'TB' : 'LR';
    for (const edge of graph.edges) {
      const id = edgeKey(edge), line = Object.hasOwn(kept.lines || {}, id) ? kept.lines[id] : null;
      if (!line) continue;
      const bend = Array.isArray(line.bend) ? line.bend.filter(p => Array.isArray(p) && p.length === 2 && p.every(finite)) : [];
      if (bend.length) state.edgeBendPos[id] = bend.map(([x, y]) => ({ x, y }));
      if (finite(line.label) && line.label >= 0 && line.label <= 1) state.edgeLabelPos[id] = line.label;
      if (TYPES.includes(line.type)) state.edgeTypes[id] = line.type;
    }
    return true;
  }
  function decorate(work) {
    if (!work || typeof work !== 'object') return;
    state.presentation = newGraphPresentation({ ...state.presentation,
      ...Object.fromEntries(WORK.filter(name => Object.hasOwn(work, name)).map(name => [name, work[name]])) });
    const display = work.display || {};
    if (['quadratic', 'line', 'polyline'].includes(display.edgeType)) state.edgeType = display.edgeType;
    if (Array.isArray(display.edgeLabels)) state.edgeLabels = new Set(display.edgeLabels.filter(name => ['money', 'time', 'summary', 'currency'].includes(name)));
    for (const name of ['showIds', 'showPhotos']) if (typeof display[name] === 'boolean') state[name] = display[name];
    if (['auto', 'all'].includes(display.labelMode)) state.graphView.labelMode = display.labelMode;
  }

  /* Takes over what was kept with the first graph of an opening, and with that one only, over the named save if there
   * is one. True where the kept picture is shown. */
  function apply(graph) {
    const at = binding(), id = key();
    if (opened === at) return false;
    const answer = state.canvasId ? received?.at === at ? received.draft : null : graph.canvas_draft;
    received = null;
    const before = books.get(id), own = before && (!answer?.revision || before.known.includes(answer.revision));
    let book = before, kept;
    if (own) {
      // This window wrote the newest, or is about to: the answer may be older than that.
      kept = { ...(before.arrangement ? JSON.parse(before.arrangement) : {}), ...(before.work ? { work: JSON.parse(before.work) } : {}) };
    } else {
      if (waiting.delete(id)) say(before, DROPPED);
      kept = answer?.draft || {};
      book = { known: answer?.revision ? [answer.revision] : [] };
      books.set(id, book);
    }
    const shown = place(kept, graph);
    decorate(kept.work);
    if (!own) {
      book.work = book.opening = workText();
      book.arrangement = arrangementText(kept);
      if (state.canvasId && !kept.positions) {
        // A named canvas shows its own save. What that does not place is arranged first.
        const picture = arrangement();
        book.unsettled = picture === null; book.arrangement = picture ?? '';
      }
    }
    opened = at; taken = { newer: !own, shown };
    window.FundsCanvasEditor?.syncControls?.();
    return shown;
  }

  /* A session draft is how this window last showed the canvas, perhaps some work ago: what is kept of the canvas comes
   * from what this opening took over. The draft gives its filters, camera, selection and query. */
  function renew(draft) {
    if (opened !== binding()) return;
    for (const name of WORK) draft.presentation[name] = state.presentation[name];
    for (const name of ['edgeType', 'showIds', 'showPhotos']) draft[name] = state[name];
    draft.edgeLabels = [...state.edgeLabels]; draft.graphView.labelMode = state.graphView.labelMode;
    if (!taken.newer && (!taken.shown || pictureOf(draft) === pictureOf(state))) return;
    for (const name of ['positions', 'edgeBendPos', 'edgeLabelPos', 'edgeTypes', 'edgeSnapshotLabels', 'layout', 'layoutDirection']) draft[name] = state[name];
    draft.autoRoutes = state.graphView.autoRoutes;
  }

  /* A named save takes the place of the draft. Nothing is written beside it, and it is refused like a draft where
   * another window wrote the canvas since. */
  async function hold() {
    if (!state.canvasId) return null;
    save();
    const book = books.get(key()), id = key();
    if (!book || opened !== binding()) return null;
    const entry = { book, caseId: state.caseId, canvasId: state.canvasId, arrangement: book.arrangement, work: book.work };
    book.held = true; waiting.delete(id);
    await settled();
    const known = book.known.slice(-64), revision = newRevision();
    book.known.push(revision);
    return { fields: { draft_known: known, draft_revision: revision },
      release(saved) {
        book.held = false;
        if (saved) { book.known.splice(0, book.known.indexOf(revision)); book.stopped = false; book.said = ''; }
        else if (!waiting.has(id) && !book.stopped) waiting.set(id, entry);
        void send(); schedule(SOON);
      } };
  }
  /* Everything made so far is stored: false where it could not be. */
  async function flush(caseId = state.caseId) {
    save();
    await settled();
    return ![...waiting.values()].some(entry => String(entry.caseId) === String(caseId));
  }

  const originalSave = savePositions;
  savePositions = function (...args) { const result = originalSave.apply(this, args); schedule(); return result; };
  // Lines and amounts moved by hand, and undone edits, do not all pass through savePositions.
  window.addEventListener('funds:graph-metric', () => schedule());
  document.querySelector('#graphContainer')?.addEventListener('pointerup', () => {
    const book = books.get(key()); if (book) book.touched = true;
    schedule();
  });
  // What was made just before leaving belongs to the canvas being left.
  const originalSelect = selectCase, originalActivate = activateCanvas;
  selectCase = function (...args) { save(); return originalSelect.apply(this, args); };
  activateCanvas = function (...args) { save(); return originalActivate.apply(this, args); };
  // The page may not live until a write under way has answered: what follows it is sent beside it.
  window.addEventListener('pagehide', () => {
    save();
    for (const [id, entry] of [...waiting]) if (!entry.book.held) void attempt(id, entry);
  });
  document.addEventListener?.('visibilitychange', () => { if (document.visibilityState === 'hidden') save(); });
  window.FundsCanvasDrafts = Object.freeze({ apply, receive, save, schedule: () => schedule(SOON), hold, flush, renew });
})();
