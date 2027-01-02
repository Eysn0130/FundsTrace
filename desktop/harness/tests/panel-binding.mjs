// Offline browser regression. FT_CHROMIUM_BINARY=<browser> node desktop/harness/tests/panel-binding.mjs
// The application, selectors, loader, dock, outputs and live panel are the shipped scripts.
// Supply only synthetic responses and the desktop / upstream Harness endpoints.
import assert from 'node:assert/strict';
import {after, before, test} from 'node:test';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright-core';

const root = new URL('../../../', import.meta.url);
const origin = 'https://workbench.invalid';
const ui = '/__agent/ui/';
const panel = '#agentPreviewDock > iframe[data-case-id]:not([hidden])';
let browser;
before(async () => {
  browser = await chromium.launch({executablePath:process.env.FT_CHROMIUM_BINARY,
    args:['--disable-background-networking', '--disable-component-update', '--host-resolver-rules=MAP * ~NOTFOUND']});
  console.log('Chromium',browser.version());
});
after(() => browser?.close());

function fixture({pathname, searchParams}) {
  const case_id = searchParams.get('case_id'), canvas_id = searchParams.get('canvas_id') || '0';
  const analysis_revision = case_id?.repeat(32), membership_digest = canvas_id.repeat(64);
  switch (pathname) {
    case '/api/cases': return [1,2].map(id => ({id, name:'合成案件'+id, created_at:'SYN-'+id}));
    case '/api/stats': return {case_id, analysis_revision, flows:0, accounts:0};
    case '/api/graph': return {case_id, canvas_id, analysis_revision, membership_digest, nodes:[], edges:[], tracked_ids:[]};
    case '/api/flows': return {case_id, canvas_id, analysis_revision, membership_digest, rows:[], page:1, size:20, total:0};
    case '/api/canvases': return [{id:7, name:'合成画布'}];
    case '/api/canvases/7': return {id:7, name:'合成画布', snapshot:{nodes:[], edges:[]}};
    case '/__agent/outputs/list': return [];
  }
  if (/^\/api\/v1\/cases\/[12]\//.test(pathname)) return {case_id:pathname.split('/')[4], items:[]};
  if (pathname === '/api/graph/ledgers-unread') return {};
}

// Only the small upstream surface used to open a local, empty Session.
const conversation = `<!doctype html><main data-conversation-variant="main">
  <div data-composer-seat><div data-composer-input contenteditable="true"></div></div></main>
  <script>
    const id = location.pathname + parent.frameElement.dataset.canvasId;
    let update;
    window.FundsHarnessEmbed = {
      workspace:async () => 'SYN', subscribe:fn => {update=fn}, appearance(){},
      create:async () => id, bound:async key => key === id,
      open:async key => {
        document.querySelector('main').dataset.conversationSession=key;
        update({current:key, state:{}, sessions:[{id:key, workspaceId:'SYN'}]});
        return true;
      },
    };
  </script>`;

async function workbench(t, width, gate) {
  const page = await browser.newPage({viewport:{width,height:760}, offline:true, serviceWorkers:'block'});
  page.setDefaultTimeout(8000);
  const errors = [], outputs = Promise.withResolvers();
  const first = Promise.withResolvers(), second = Promise.withResolvers();
  const panels = [first, second];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', e => { if (e.type() === 'error') errors.push(e.text()); });
  t.after(async () => {
    first.resolve(); second.resolve(); outputs.resolve();
    await page.close();
    assert.deepEqual(errors, []);
  });
  await page.route('**/*', async route => {
    const url = new URL(route.request().url()), path = url.pathname;
    if (url.origin === origin) {
      const local = name => route.fulfill({path:fileURLToPath(new URL(name,root))});
      const script = body => route.fulfill({contentType:'application/javascript',body});
      if (path === '/') return local('static/index.html');
      if (path.startsWith('/static/')) return local(path.slice(1));
      if (path === '/api/knowledge/rail.js') return script('');
      if (path === '/__agent/loader.js') return local('desktop/harness/workbench/loader.js');
      if (path === ui+'outputs.js') await outputs.promise;
      // Gate the parser-blocking generated menu independently in each of the first two panels.
      if (path === ui+'dsh/command-menu.js') {
        await panels.shift()?.promise;
        return script('window.HarnessCommandMenu={mountCommandMenu:()=>()=>{}}');
      }
      if (path === ui+'dsh/command-menu.css') return route.fulfill({contentType:'text/css',body:''});
      if (path.startsWith(ui)) return local('docs/prototypes/agent-workbench/'+path.slice(ui.length));
      if (path.startsWith('/__agent/SYN-')) return route.fulfill({contentType:'text/html',body:conversation});
      const json = fixture(url);
      if (json) return route.fulfill({json});
    }
    errors.push('Unexpected request '+path);
    await route.abort();
  });
  await page.addInitScript(gate => {
    if (window !== top) return;
    const seen = window.seen = {opens:[], revokes:0, grants:[], startup:[], workbench:[]};
    window.pending = Promise.withResolvers();
    if (gate === 'runtime') window.FundsRuntimeState = {
      get:() => pending.promise, subscribe:() => () => {},
    };
    window.FundsAgentWorkbench = {
      async open(id) {
        const n = seen.opens.push(id);
        if (gate === 'open' && n === 1) await pending.promise;
        return '/__agent/SYN-'+id+'-'+n+'/';
      },
      revoke() { seen.revokes++; },
      bindCanvas(selection) { return seen.grants.push(selection); },
    };
    window.FundsAgentStartup = {report:name => seen.startup.push(name)};
    window.addEventListener('funds-trace:workbench', event => seen.workbench.push(event.detail));
  },gate);
  await Promise.all([
    page.waitForRequest(origin+ui+'dsh/command-menu.js'),
    page.waitForRequest(origin+ui+'outputs.js'),
    page.goto(origin+'/?case_id=1',{waitUntil:'domcontentloaded'}),
  ]);
  await page.waitForFunction(() => window.fundsWorkbenchReady);
  await page.frameLocator(panel).locator('#draft').waitFor({state:'attached'});
  await page.evaluate(selector => {
    window.original = document.querySelector(selector);
    window.oldSender = original.contentWindow;
    window.oldDocument = original.contentDocument;
    addEventListener('funds:feedback-binding', () => {
      seen.connectedAtSwitch = original.isConnected;
    }, {once:true});
  },panel);
  assert.deepEqual(await page.evaluate(() => seen.opens),[]);
  return {page, first, second, outputs};
}

async function choose(page, id) {
  await page.locator('#caseSelect').selectOption(id);
  await page.waitForFunction(want => String(caseContext().caseId) === want && !state.firstScreen && !state.graphLoading, id);
}

async function ready(page, caseId, canvasId='0') {
  await page.waitForFunction(([id,canvas]) => {
    const grant = seen.grants.at(-1);
    return !state.firstScreen && !state.graphLoading && !state.screenFailed && !state.screenRefreshRequired &&
      grant?.caseId === id && grant.canvasId === canvas && seen.startup.at(-1) === 'input-ready';
  },[caseId,canvasId]);
  const actual = await page.evaluate(selector => {
    const frame = document.querySelector(selector);
    const inner = frame.contentDocument.querySelector('.harness-live');
    const session = inner.contentDocument.querySelector('main').dataset.conversationSession;
    return {caseId:frame.dataset.caseId, canvasId:frame.dataset.canvasId, path:new URL(inner.src).pathname,
      session, generation:frame.contentWindow.FundsQueryGeneration(inner.contentWindow,session)};
  },panel);
  const {grants, opens} = await page.evaluate(() => seen);
  const path = '/__agent/SYN-'+caseId+'-'+opens.length+'/';
  assert.deepEqual(actual,{caseId,canvasId,path,session:path+canvasId,generation:grants.length});
  assert.equal(grants.at(-1).path,path);
  assert.equal(await page.evaluate(() => agentPreviewDock.harnessPath()),path);
}

async function denied(page, other=false) {
  assert.equal(await page.evaluate(other => agentPreviewDock.queryGeneration(
    other ? otherSender : oldSender, seen.grants.at(-1).sessionId), other),null);
  await assert.rejects(page.evaluate(async other => other ? agentPreviewDock.harness(otherSender,otherDocument)
    : agentPreviewDock.harness(oldSender,oldDocument),other), /会话已关闭|Superseded/);
}

for (const width of [1024,1280]) test('pending A retires before '+(width === 1024 ? 'outputs → B → A' : 'A → B → outputs'), async t => {
  const {page, first, second, outputs} = await workbench(t,width);
  await choose(page,'2');
  if (width === 1024) {
    outputs.resolve();
    await page.waitForFunction(() => window.FundsAgentOutputs && seen.opens.length);
    second.resolve();
    await ready(page,'2');
    first.resolve();
  } else {
    first.resolve();
    await page.waitForFunction(() => !original.isConnected || oldSender.agentPreviewPanel);
    assert.deepEqual(await page.evaluate(() => seen.opens),[]);
    second.resolve();
    await ready(page,'2');
    outputs.resolve();
  }
  await page.waitForFunction(() => window.FundsAgentOutputs && (!original.isConnected || oldSender.agentPreviewPanel));
  const actual = await page.evaluate(() => seen);
  assert.deepEqual(actual.opens,['2']);
  assert.equal(actual.connectedAtSwitch,false);
  assert.equal(actual.revokes,0);
  assert.deepEqual(actual.workbench,['ready']);
  assert.deepEqual(actual.startup,['session-bound','input-ready']);
  assert.deepEqual(actual.grants.map(g => g.caseId),['2']);
  await denied(page);
  assert.equal(await page.locator('#outputsPage').count(),1);
  // hidden is synchronous. The dock's display transition ends on the splitter's own signal.
  const settled = () => page.waitForFunction(() => !document.getElementById('appShell').hasAttribute('data-agent-sliding'));
  assert.equal(await page.locator('#agentPreviewDock').evaluate(dock => dock.hidden),width === 1024);
  await settled();
  assert.equal(await page.locator('#agentPreviewDock').isHidden(),width === 1024);
  if (width === 1024) await page.locator('#agentPreviewReopen').press('Enter');
  await settled();
  const input = page.frameLocator(panel).frameLocator('.harness-live').locator('[data-composer-input]');
  await input.waitFor();
  assert.ok(await input.isEditable());
  assert.ok(await page.evaluate(() => document.scrollingElement.scrollWidth <= innerWidth));
  await ready(page,'2');
  if (process.env.FT_PANEL_SHOTS) await page.screenshot({path:process.env.FT_PANEL_SHOTS+'/panel-'+width+'.png'});
});

test('A → B → A before any Host claim uses a fresh panel and never lends it to either old sender', async t => {
  const {page, first, second, outputs} = await workbench(t,1280);
  await choose(page,'2');
  await page.frameLocator(panel).locator('#draft').waitFor({state:'attached'});
  await page.evaluate(selector => {
    window.other = document.querySelector(selector);
    window.otherSender = other.contentWindow;
    window.otherDocument = other.contentDocument;
  },panel);
  await choose(page,'1');
  first.resolve(); second.resolve(); outputs.resolve();
  await ready(page,'1');
  assert.equal(await page.evaluate(() => original.isConnected || other.isConnected),false);
  await denied(page);
  await denied(page,true);
  assert.deepEqual(await page.evaluate(() => seen.opens),['1']);
  assert.equal(await page.locator('#agentPreviewDock > iframe').count(),1);
});

for (const phase of ['runtime','success','failure']) test('A → B → A with a pending '+phase+' cannot settle a retired request', async t => {
  const {page, first, second, outputs} = await workbench(t,1280,phase === 'runtime' ? 'runtime' : 'open');
  first.resolve(); outputs.resolve();
  await page.waitForFunction(() => oldSender.agentPreviewPanel && window.FundsAgentOutputs);
  assert.deepEqual(await page.evaluate(() => seen.opens),phase === 'runtime' ? [] : ['1']);
  await page.evaluate(() => {
    window.results = Promise.allSettled([agentPreviewDock.harness(oldSender,oldDocument),agentPreviewDock.harnessPath()]);
  });
  await choose(page,'2');
  second.resolve();
  await page.waitForFunction(selector => document.querySelector(selector).contentWindow.agentPreviewPanel, panel);
  if (phase !== 'runtime') await ready(page,'2');
  await choose(page,'1');
  await page.waitForFunction(selector => document.querySelector(selector).contentWindow.agentPreviewPanel, panel);
  if (phase !== 'runtime') await ready(page,'1');
  const before = await page.evaluate(() => seen);
  const outcomes = await page.evaluate(async phase => {
    if (phase === 'failure') pending.reject(Error('Synthetic start failed'));
    else pending.resolve({state:'ready'});
    return (await results).map(result => result.status);
  }, phase);
  assert.deepEqual(outcomes,['rejected','rejected']);
  await ready(page,'1');
  await denied(page);
  const actual = await page.evaluate(() => seen);
  assert.equal(actual.connectedAtSwitch,false);
  assert.equal(actual.revokes,2);
  assert.deepEqual(actual.opens,phase === 'runtime' ? ['1'] : ['1','2','1']);
  if (phase !== 'runtime') assert.deepEqual(actual,before);
  assert.deepEqual(actual.startup,Array(phase === 'runtime' ? 1 : 2).fill(['session-bound','input-ready']).flat());
});

test('a warm case keeps its other canvas and its draft, then retires both panels together', async t => {
  const {page, first, second, outputs} = await workbench(t,1280);
  outputs.resolve();
  await page.waitForFunction(() => seen.opens.length);
  first.resolve();
  await ready(page,'1');
  const input = page.frameLocator(panel).frameLocator('.harness-live').locator('[data-composer-input]');
  await input.fill('合成草稿');
  second.resolve();
  await page.locator('#canvasSel').selectOption('7');
  await ready(page,'1','7');
  assert.equal(await input.innerText(),'');
  assert.equal(await page.evaluate(() => original.isConnected && original.hidden),true);
  await page.locator('#canvasSel').selectOption('0');
  await ready(page,'1');
  assert.equal(await input.innerText(),'合成草稿');
  assert.deepEqual(await page.evaluate(() => seen.opens),['1']);
  await choose(page,'2');
  await ready(page,'2');
  assert.equal(await input.innerText(),'');
  assert.equal(await page.locator('#agentPreviewDock > iframe').count(),1);
  assert.equal(await page.evaluate(() => seen.revokes),1);
  await denied(page);
});
