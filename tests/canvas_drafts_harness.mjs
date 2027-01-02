// static/canvas-drafts.js over a synthetic page and service: what is written, what an opening takes over, who may write.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const read = name => readFileSync(new URL(`../static/${name}`, import.meta.url), 'utf8');
// Rows by case:canvas, with the rule of app/main.py: who has not seen the newest revision is refused.
function service() {
  const rows = new Map(), sent = [];
  return { rows, sent, fail: 0, hold: null,
    async post(path, options) {
      const body = JSON.parse(options.body); sent.push(body);
      assert.equal(path, '/api/canvases/draft'); assert.match(body.revision, /^[0-9a-f]{32}$/);
      await this.hold;
      const answer = (status, error) => ({ ok: status === 200, status, headers: { get: () => error || null } });
      if (this.fail) return answer(this.fail);
      const id = `${body.case_id}:${body.canvas_id}`, row = rows.get(id);
      if (row && !body.known.includes(row.revision)) return answer(409, 'draft');
      rows.set(id, { draft: body.draft, revision: body.revision });
      return answer(200);
    } };
}
function page(server = service()) {
  const timers = new Map(), listeners = {}, told = []; let ids = 0;
  const env = vm.createContext({ crypto, TextEncoder, server, told,
    state: { caseId: 7, canvasId: 0, caseGeneration: 1, canvasGeneration: 1 }, layoutJob: null,
    edgeKey: e => `${e.source}|${e.target}`, savePositions() { return 'kept'; },
    caseContext: () => ({ caseId: env.state.caseId, canvasId: env.state.canvasId, generation: env.state.caseGeneration, canvasGeneration: env.state.canvasGeneration }),
    fetch: (path, options) => server.post(path, options), toast: text => told.push(text),
    setTimeout: run => { timers.set(++ids, run); return ids; }, clearTimeout: id => timers.delete(id),
    document: { querySelector: () => ({ addEventListener: (name, run) => { listeners[name] = run; } }) },
  });
  env.window = env; env.addEventListener = (name, run) => { listeners[name] = run; };
  vm.runInContext(read('graph-presentation.js'), env);
  env.newGraphPresentation = value => env.FundsGraphPresentation.create(value);
  const reset = () => Object.assign(env.state, { positions: {}, edgeBendPos: {}, edgeLabelPos: {}, edgeTypes: {}, edgeSnapshotLabels: {},
    layout: 'auto', layoutDirection: 'LR', edgeType: 'quadratic', edgeLabels: new Set(['money']), showIds: false, showPhotos: true,
    presentation: env.newGraphPresentation(), graphView: { autoRoutes: {}, labelMode: 'auto' }, lastGraph: { nodes: [], edges: [] } });
  env.selectCase = id => { reset(); env.state.caseId = id; env.state.canvasId = 0; env.state.caseGeneration++; };
  env.activateCanvas = id => { reset(); env.state.canvasId = id; env.state.canvasGeneration++; };
  reset(); vm.runInContext(read('canvas-drafts.js'), env);
  const view = { env, server, state: env.state, told, timers, listeners, drafts: env.FundsCanvasDrafts,
    // As the page opens a canvas: a named one shows its own save first.
    open(nodes = ['SYN-A', '__proto__'], snapshot) {
      const { state } = env, id = `${state.caseId}:${state.canvasId}`, row = server.rows.get(id);
      const graph = { nodes: nodes.map(account => ({ account })), edges: nodes.length > 1 ? [{ source: nodes[0], target: nodes[1] }] : [] };
      if (state.canvasId) { view.drafts.receive(env.caseContext(), row); Object.assign(state, snapshot); }
      else if (row) graph.canvas_draft = structuredClone(row);
      state.lastGraph = graph;
      return view.drafts.apply(graph);
    },
    place(x = 10.123) { env.state.positions = Object.fromEntries(env.state.lastGraph.nodes.map(({ account }, at) => [account, { x: x + at, y: 20 }])); },
    note(text, account = 'SYN-A') {
      env.state.presentation = env.newGraphPresentation({ ...env.state.presentation,
        annotations: [...env.state.presentation.annotations, { id: account + text, text }] });
      view.drafts.schedule();
    },
    notes: () => plain(env.state.presentation.annotations.map(item => item.text)),
    async settle() { for (const [id, run] of [...timers]) { timers.delete(id); await run(); } await new Promise(done => setTimeout(done)); },
  };
  return view;
}
// What static/workspace-session.js kept of an earlier visit, perhaps before the newest work.
const session = (one, { notes, x }) => ({ ...plain(one.state), edgeLabels: [], graphView: { labelMode: 'auto' }, autoRoutes: {},
  positions: { 'SYN-A': { x, y: 20 }, ['__proto__']: { x: x + 1, y: 20 } },
  presentation: plain(one.env.newGraphPresentation({ annotations: notes.map(text => ({ id: text, text })), hiddenAccounts: ['SYN-A'] })) });
const plain = value => JSON.parse(JSON.stringify(value));

{ // Notes, groups, fixed accounts, positions and lines of the default canvas are there for the next window.
  const one = page(); one.open(); assert.equal(one.env.savePositions(), 'kept'); await one.settle();
  assert.equal(one.server.sent.length, 0, 'accounts without a place and no work: nothing to keep');
  one.place(); Object.assign(one.state, { layoutDirection: 'TB', edgeType: 'line' });
  one.state.edgeBendPos['SYN-A|__proto__'] = [{ x: 5, y: 6 }]; one.state.edgeLabelPos['SYN-A|__proto__'] = .25;
  one.state.presentation = one.env.newGraphPresentation({ groups: [{ id: 'g', name: 'SYN 分组', members: ['SYN-A', '__proto__'] }],
    pinnedAccounts: ['SYN-A'], hiddenAccounts: ['SYN-A'] });
  one.note('SYN 标注'); await one.settle(); one.env.savePositions(); await one.settle();
  assert.equal(one.server.sent.length, 1, 'an unchanged canvas is not written again');
  const { draft } = one.server.rows.get('7:0');
  assert.deepEqual(Object.entries(draft.positions), [['SYN-A', [10.12, 20]], ['__proto__', [11.12, 20]]]);
  assert.equal('hiddenAccounts' in draft.work, false, 'a filter is no work');

  const two = page(one.server); assert.equal(two.open(['__proto__', 'SYN-A']), true);
  assert.deepEqual(two.notes(), ['SYN 标注']);
  assert.deepEqual(plain(two.state.presentation.groups.map(group => group.members)), [['SYN-A', '__proto__']]);
  assert.deepEqual(plain([two.state.presentation.pinnedAccounts, two.state.presentation.hiddenAccounts]), [['SYN-A'], []]);
  assert.deepEqual([two.state.layoutDirection, two.state.edgeType, two.state.positions['SYN-A'].x], ['TB', 'line', 10.12]);
  two.state.lastGraph.edges = [{ source: 'SYN-A', target: '__proto__' }]; two.state.edgeBendPos = one.state.edgeBendPos; two.state.edgeLabelPos = one.state.edgeLabelPos;
  two.env.savePositions(); await two.settle();
  assert.equal(two.server.sent.length, 1, 'opening alone writes nothing, in whatever order the accounts are read');
  // A later read of the same canvas never replaces what the user has done since.
  two.note('SYN 后来'); assert.equal(two.open(), false); assert.deepEqual(two.notes(), ['SYN 标注', 'SYN 后来']);
}
{ // A note is kept while the picture is computed, on an empty canvas, and where the accounts have outgrown the picture.
  const one = page(); one.open(); one.place(); one.env.savePositions(); await one.settle();
  one.env.layoutJob = {}; one.note('SYN 排布中'); await one.settle();
  assert.deepEqual(Object.keys(one.server.rows.get('7:0').draft.positions), ['SYN-A', '__proto__'], 'with the last picture');
  const two = page(one.server); assert.equal(two.open(Array.from({ length: 9 }, (_, at) => `S${at}`)), false);
  assert.deepEqual([two.notes(), plain(two.state.positions)], [['SYN 排布中'], {}]);
  const empty = page(one.server); empty.open([]); assert.deepEqual(empty.notes(), ['SYN 排布中']);
  await empty.settle(); empty.note('SYN 空'); await empty.settle();
  assert.equal(empty.server.rows.get('7:0').draft.positions !== undefined, false);
  const large = page(one.server); large.open(Array.from({ length: 2001 }, (_, at) => `S${at}`)); large.place(); large.note('SYN 大'); await large.settle();
  assert.deepEqual(plain(large.server.rows.get('7:0').draft.work.annotations.map(item => item.text)), ['SYN 排布中', 'SYN 空', 'SYN 大']);
  assert.equal(large.server.rows.get('7:0').draft.positions, undefined);
}
{ // A named canvas: opening it alone writes nothing, what was made since its save comes over the save.
  const one = page(); one.env.activateCanvas(3); await one.settle();
  one.open(undefined, { positions: { 'SYN-A': { x: 1, y: 1 }, __proto__: null } }); one.place(1);
  one.env.savePositions(); await one.settle(); assert.equal(one.server.sent.length, 0, 'the first arrangement of an opening');
  one.place(50); one.note('SYN 命名'); await one.settle(); assert.equal(one.server.rows.get('7:3').draft.positions['SYN-A'][0], 50);
  const two = page(one.server); two.env.activateCanvas(3); two.open(undefined, { positions: { 'SYN-A': { x: 1, y: 1 } } });
  assert.deepEqual([two.notes(), two.state.positions['SYN-A'].x], [['SYN 命名'], 50]);

  // A named save takes its place; what is made meanwhile waits for it and is kept after it.
  const draft = await two.drafts.hold(); two.note('SYN 保存时'); await two.settle(); assert.equal(two.server.sent.length, 1);
  assert.deepEqual(plain(draft.fields.draft_known), [one.server.rows.get('7:3').revision]);
  two.server.rows.set('7:3', { draft: null, revision: draft.fields.draft_revision }); draft.release(true); await two.settle();
  assert.deepEqual([two.server.sent.length, two.server.rows.get('7:3').draft.work.annotations.length, two.told.length], [2, 2, 0]);
  const failed = await two.drafts.hold(); failed.release(false); await two.settle(); assert.equal(two.told.length, 0);
}
{ // Two windows: the one that has not seen the newest writes nothing over it and says so, once.
  const one = page(); one.open(); one.place(); one.env.savePositions(); await one.settle();
  const two = page(one.server); two.open(); one.note('SYN 一'); await one.settle(); two.note('SYN 二'); await two.settle(); two.note('SYN 三'); await two.settle();
  assert.deepEqual(plain(one.server.rows.get('7:0').draft.work.annotations.map(item => item.text)), ['SYN 一']);
  assert.equal(two.told.length, 1); assert.match(two.told[0], /另一个窗口/); assert.equal(one.server.sent.length, 3);
  // Opened again it shows the newest, tells the session draft so, and may write.
  two.env.selectCase(7); two.open(); assert.deepEqual(two.notes(), ['SYN 一']);
  const older = session(two, { notes: ['SYN 三'], x: 99 }); two.drafts.renew(older);
  assert.deepEqual([older.presentation.annotations.length, older.positions['SYN-A'].x, plain(older.presentation.hiddenAccounts)], [1, 10.12, ['SYN-A']]);
  two.note('SYN 四'); await two.settle(); assert.equal(one.server.rows.get('7:0').draft.work.annotations.length, 2);
  // A window in which nothing was made is not told of a picture it may not write.
  const three = page(one.server); three.open(); two.note('SYN 五'); await two.settle(); three.place(70); three.env.savePositions(); await three.settle();
  assert.equal(three.told.length, 0);
}
{ // Work made just before leaving is written for the case and the canvas it was made in, and never shows in another.
  const one = page(); one.open(); one.place(); one.note('SYN 甲'); one.env.selectCase(8); one.open(); one.place(); one.note('SYN 乙');
  one.env.activateCanvas(5); one.open(); one.env.selectCase(7); await one.settle();
  assert.deepEqual(['7:0', '8:0'].map(id => one.server.rows.get(id).draft.work.annotations[0].text), ['SYN 甲', 'SYN 乙']);
  assert.equal(one.server.rows.has('8:5'), false);
  one.open(); assert.deepEqual(one.notes(), ['SYN 甲']);
}
{ // The session draft of an earlier visit gives its filters and camera, never older work. The same picture stays as it was.
  const one = page(); one.open(); one.place(); one.note('SYN 新'); one.env.selectCase(7); one.open();
  const draft = session(one, { notes: [], x: 10.123 }); one.drafts.renew(draft);
  assert.deepEqual([plain(draft.presentation.annotations).map(item => item.text), draft.positions['SYN-A'].x, plain(draft.presentation.hiddenAccounts)], [['SYN 新'], 10.123, ['SYN-A']]);
  const moved = session(one, { notes: [], x: 40 }); one.drafts.renew(moved); assert.equal(moved.positions['SYN-A'].x, 10.12);
}
for (const saved of [true, false]) { // A write that fails while a named save waits for it never comes back over newer work.
  const one = page(); one.env.activateCanvas(3); one.open(); one.place(); one.env.savePositions(); await one.settle();
  let release; one.server.hold = new Promise(done => { release = done; }); one.server.fail = 409;
  one.note('SYN 先'); for (const [id, run] of [...one.timers]) { one.timers.delete(id); void run(); }
  one.note('SYN 后'); const held = one.drafts.hold(); release(); const draft = await held;
  one.server.fail = 0; one.server.hold = null; const before = one.server.sent.length;
  if (saved) one.server.rows.set('7:3', { draft: null, revision: draft.fields.draft_revision });
  draft.release(saved); await one.settle(); await one.settle();
  assert.equal(one.server.sent.length - before, saved ? 0 : 1);
  if (!saved) assert.equal(one.server.rows.get('7:3').draft.work.annotations.length, 2);
}
{ // Returning before the write has arrived shows the work of this window, not the older answer.
  const one = page(); one.open(); one.place(); one.env.savePositions(); await one.settle();
  let release; one.server.hold = new Promise(done => { release = done; }); one.note('SYN 途中'); one.env.selectCase(7);
  one.open(); assert.deepEqual(one.notes(), ['SYN 途中']); release(); one.server.hold = null; await one.settle();
  one.note('SYN 之后'); await one.settle(); assert.deepEqual([one.server.rows.get('7:0').draft.work.annotations.length, one.told.length], [2, 0]);
}
{ // A write that failed is said and sent again without another change, also from another case. The newest wins.
  const one = page(); one.open(); one.place(); one.server.fail = 507; one.note('SYN 满'); await one.settle(); assert.match(one.told[0], /没有保存/);
  assert.equal(await one.drafts.flush(), false); one.note('SYN 再'); await one.settle(); one.env.selectCase(8);
  one.server.fail = 0; await one.settle(); await one.settle(); assert.equal(one.told.length, 1);
  assert.equal(one.server.rows.get('7:0').draft.work.annotations.length, 2); assert.equal(await one.drafts.flush(7), true);
  // A canvas that is gone, and content too large, are not tried again.
  for (const status of [404, 413]) {
    const other = page(); other.open(); other.place(); other.server.fail = status; other.note('SYN'); await other.settle(); other.env.savePositions(); await other.settle();
    assert.deepEqual([other.server.sent.length, other.told.length], [1, status === 404 ? 0 : 1]);
  }
}
{ // A display that did not open is never written. Closing the window writes at once.
  const one = page(); one.server.rows.set('7:0', { draft: { work: {} }, revision: 'a'.repeat(32) });
  one.state.lastGraph = { nodes: [{ account: 'SYN-A' }], edges: [] }; one.place(); one.note('SYN'); one.listeners.pagehide(); await one.settle();
  assert.equal(one.server.sent.length, 0);
  one.open(); one.note('SYN 关'); one.listeners.pagehide(); assert.equal(one.server.sent.length, 1);
  one.note('SYN 又'); one.listeners.pagehide(); assert.equal(one.server.sent.length, 2, 'beside the one under way');
}
{ // Kept positions that are no positions, or foreign, leave the usual picture.
  for (const draft of [{}, { positions: { 'SYN-A': ['1', null], OTHER: [1, 2] } }, { positions: null }, null]) {
    const one = page(); one.server.rows.set('7:0', { draft, revision: 'b'.repeat(32) });
    assert.equal(one.open(), false); assert.deepEqual(plain(one.state.positions), {});
  }
}
