'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');

async function backend(cases) {
  const server = http.createServer((req, res) => {
    res.setHeader('content-type', 'application/json');
    res.end(JSON.stringify(cases.current));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  return { origin: 'http://127.0.0.1:' + server.address().port, close: () => new Promise(r => server.close(r)) };
}

test('opening the Agent removes Harness homes left by deleted or recreated cases', async () => {
  const { createGateway } = await import('../harness/workbench/gateway.mjs');
  const cases = { current: [{ id: 1, created_at: 'a' }, { id: 2, created_at: 'b' }] };
  const api = await backend(cases);
  const started = [], purged = [];
  const startHost = async options => { started.push(options); return { port: 1, peer: 'x', stop: async () => {} }; };
  startHost.purge = async list => { purged.push(list.map(c => c.id + '-' + c.created_at).sort()); };
  const gateway = await createGateway({ backendOrigin: api.origin, bootstrap: 't', startHost });
  try {
    assert.equal(await gateway.prewarm('2'),true);
    assert.deepEqual(purged,[], 'preparing the startup page must not remove any case homes');
    await gateway.open(7, '2');
    assert.equal(started.length,1,'the first window adopts the prewarmed host');
    assert.equal(purged.length,1,'only the formal open performs cleanup');
    assert.deepEqual(purged.at(-1), ['1-a', '2-b']);
    assert.equal(started.at(-1).caseKey, '2-b');
    // Case 2 deleted, case 1 recreated with the same id: neither old incarnation stays live.
    cases.current = [{ id: 1, created_at: 'c' }];
    await gateway.open(7, '1');
    assert.deepEqual(purged.at(-1), ['1-c']);
    assert.equal(started.at(-1).caseKey, '1-c');
    assert.notEqual(started[0].identity, started.at(-1).identity);
  } finally {
    await gateway.dispose();
    await api.close();
  }
});

test('windows on the same case share one Host; it stops with the last of them and restarts after exiting', async () => {
  const { createGateway } = await import('../harness/workbench/gateway.mjs');
  const cases = { current: [{ id: 1, created_at: 'a' }, { id: 2, created_at: 'b' }] };
  const api = await backend(cases);
  const started = [], stopped = [];
  let exitHost;
  const startHost = async options => {
    started.push(options.caseKey);
    let exit; const exited = new Promise(resolve => { exit = resolve; });
    exitHost = exit;
    const host = { port: 1, peer: 'x', exited, stop: async () => { stopped.push(options.caseKey); exit(); } };
    return host;
  };
  startHost.purge = async () => {};
  const gateway = await createGateway({ backendOrigin: api.origin, bootstrap: 't', startHost });
  try {
    await Promise.all([gateway.open(1, '1'), gateway.open(2, '1')]);
    assert.deepEqual(started, ['1-a'], 'one Host for both windows');
    gateway.close(1);
    await new Promise(r => setTimeout(r, 20));
    assert.deepEqual(stopped, [], 'the other window still uses it');
    // Reopening the same case in a window keeps its Host (the new reference comes before the old one goes).
    await gateway.open(2, '1');
    assert.deepEqual(started, ['1-a']);
    gateway.close(2);
    await new Promise(r => setTimeout(r, 20));
    assert.deepEqual(stopped, ['1-a'], 'stopped with the last window');
    await gateway.open(1, '1');
    assert.deepEqual(started, ['1-a', '1-a'], 'a later open starts it again');
    // The Host exits by itself: the window's binding goes, and the next open starts a new Host.
    exitHost();
    await new Promise(r => setTimeout(r, 20));
    await gateway.open(1, '1');
    assert.deepEqual(started, ['1-a', '1-a', '1-a']);
    // An open abandoned before its Host is ready releases it: nothing is left running.
    const pending = gateway.open(3, '2');
    gateway.close(3);
    await pending.catch(() => {});
    await new Promise(r => setTimeout(r, 20));
    assert.ok(!started.includes('2-b') || stopped.includes('2-b'), 'an abandoned open leaves no Host running');
  } finally {
    await gateway.dispose();
    await api.close();
  }
});

test('late model availability reaches each current case once, keeping its work and tools alive', async () => {
  const {createGateway} = await import('../harness/workbench/gateway.mjs');
  const api = await backend({current:[{id:1,created_at:'a'}, {id:2,created_at:'b'}]});
  const starting = Promise.withResolvers(), finish = Promise.withResolvers();
  const started = [], stopped = [], enabled = [];
  const startHost = async ({caseKey, role}) => {
    started.push(caseKey);
    if (caseKey === '2-b') { starting.resolve(); await finish.promise; }
    return {port:1, peer:'test', stop:async () => stopped.push(caseKey),
      enableLocalModel:() => enabled.push(role || caseKey)};
  };
  const gateway = await createGateway({backendOrigin:api.origin, bootstrap:'synthetic', startHost});
  try {
    await gateway.prewarm('1');
    const original = await gateway.open(1, '1');
    await gateway.open(2, '1');
    const tools = await gateway.openTools(1);
    const opening = gateway.open(3, '2');
    await starting.promise;
    const update = gateway.modelsReady();
    gateway.close(3); // its pending start outlives the last owner
    finish.resolve();
    await assert.rejects(opening);
    await update;
    assert.deepEqual(enabled, ['1-a']);
    assert.deepEqual(stopped, ['2-b']);
    assert.equal(await gateway.openTools(1), tools);
    assert(gateway.allowsSocket(1, gateway.origin.replace('http:', 'ws:') + original + 'api/remote.mux'));
    assert.deepEqual(started, ['1-a','fundstrace-tools','2-b']);
  } finally { finish.resolve(); await gateway.dispose(); await api.close(); }
});

test('switching to another case revokes the old binding at once, even if the new one fails; clean-up errors do not block', async () => {
  const { createGateway } = await import('../harness/workbench/gateway.mjs');
  const cases = { current: [{ id: 1, created_at: 'a' }, { id: 2, created_at: 'b' }] };
  const api = await backend(cases);
  const stopped = [];
  const startHost = async options => {
    if (options.caseKey === '2-b') throw Error('synthetic start failure');
    return { port: 1, peer: 'x', exited: new Promise(() => {}), stop: async () => { stopped.push(options.caseKey); } };
  };
  startHost.purge = async () => { throw Error('synthetic clean-up failure'); };
  const gateway = await createGateway({ backendOrigin: api.origin, bootstrap: 't', startHost });
  try {
    const first = await gateway.open(1, '1');
    assert.ok(first, 'a failing clean-up does not stop the open');
    await assert.rejects(gateway.open(1, '2'));
    await new Promise(r => setTimeout(r, 20));
    assert.deepEqual(stopped, ['1-a'], 'case 1 is released although case 2 never opened');
    assert.equal(gateway.allowsSocket(1, gateway.origin.replace('http:', 'ws:') + first + 'api/remote.mux'), false);
  } finally {
    await gateway.dispose();
    await api.close();
  }
});

test('tools startup and demand share one opening, and navigation revokes every waiter', async () => {
  const { createGateway } = await import('../harness/workbench/gateway.mjs');
  const starts = [], stopped = [], ready = Promise.withResolvers();
  const startHost = async ({ role, identity, signal }) => {
    assert.equal(role, 'tools');
    const index = starts.push({ identity, signal });
    if (index === 1) await ready.promise;
    return { port: 1, peer: 'synthetic', stop: async () => { stopped.push(index); } };
  };
  const gateway = await createGateway({ backendOrigin: 'http://127.0.0.1:1', bootstrap: 't', startHost });
  try {
    const first = gateway.openTools(7), wait = gateway.openTools(7);
    const old = Promise.allSettled([first, wait]);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(starts.length, 1);
    gateway.closeAll(7);
    assert.equal(starts[0].signal.aborted, true);
    const reopened = gateway.openTools(7);
    ready.resolve();
    assert.deepEqual((await old).map(item => item.status), ['rejected', 'rejected']);
    const fresh = await reopened;
    assert.equal(await gateway.openTools(7), fresh);
    gateway.close(7);
    assert.equal(await gateway.openTools(7), fresh, 'a case switch keeps the same tools workspace');
    assert.deepEqual(starts.map(item => item.identity), ['tools-0', 'tools-0']);
    assert.deepEqual(stopped, [1]);
  } finally { ready.resolve(); await gateway.dispose(); }
  assert.deepEqual(stopped, [1, 2]);
});

test('a pending tools restart is cancelled when the window is forgotten during shutdown', async () => {
  const { createGateway } = await import('../harness/workbench/gateway.mjs');
  const stopped = Promise.withResolvers();
  let starts = 0;
  const startHost = async () => { starts++; return { port: 1, peer: 't', stop: () => stopped.promise }; };
  const gateway = await createGateway({ backendOrigin: 'http://127.0.0.1:1', bootstrap: 't', startHost });
  await gateway.openTools(1);
  gateway.closeAll(1);
  const pending = assert.rejects(gateway.openTools(1));
  gateway.forget(1);
  const done = gateway.dispose();
  stopped.resolve();
  await Promise.all([done, pending]);
  assert.equal(starts, 1, 'no orphan Host is started after its last reference has gone');
});

test('the workbench preserves business request identities and cannot act as Main', async () => {
  const {createGateway} = await import('../harness/workbench/gateway.mjs');
  const api = http.createServer((req,res) => {
    if (req.headers['x-fundstrace-desktop'] !== 'test-only-bootstrap') return res.writeHead(403).end();
    if (req.url.startsWith('/__desktop/')) {
      res.writeHead(req.headers['sec-fetch-site'] ? 403 : 200).end(); return;
    }
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify(['review','graph','preview-id'].map(name=>req.headers['x-fundstrace-'+name])));
  });
  await new Promise(resolve => api.listen(0,'127.0.0.1',resolve));
  const backendOrigin = 'http://127.0.0.1:' + api.address().port;
  const gateway = await createGateway({backendOrigin, bootstrap:'test-only-bootstrap'});
  try {
    const headers = gateway.headersFor(7);
    const data = await fetch(gateway.origin+'/api/graph', {headers:{...headers,
      'X-FundsTrace-Review':'syn-review','X-FundsTrace-Graph':'syn-graph','X-FundsTrace-Preview-Id':'syn-preview'}});
    assert.deepEqual(await data.json(), ['syn-review','syn-graph','syn-preview']);
    // Whatever a page shows, it loads nothing from outside.
    const policy = data.headers.get('content-security-policy').split('; ');
    for (const kind of ['script','style','img','media','font','connect','worker','object']) assert.ok(policy.some(one=>one.startsWith(kind+'-src ')),kind);
    assert.ok(policy.includes("form-action 'self'") && policy.includes("base-uri 'self'"));
    const outside = policy.join(' ').split(' ').filter(one=>/^(?:\*|https?:|wss?:|\/\/)/.test(one));
    assert.deepEqual(outside,[gateway.origin.replace('http','ws')]);
    assert.equal((await fetch(gateway.origin+'/__desktop/agent-model',{headers})).status,403);
    assert.equal((await fetch(backendOrigin+'/__desktop/agent-model',
      {headers:{'x-fundstrace-desktop':'test-only-bootstrap'}})).status,200);
  } finally {
    await gateway.dispose();
    await new Promise(resolve => api.close(resolve));
  }
});

test('an upstream close applies only to the proxy hop and a reused connection checks each request', async () => {
  const {createGateway} = await import('../harness/workbench/gateway.mjs');
  const api = http.createServer((req, res) => {
    res.setHeader('connection','close');
    res.end(req.url === '/api/cases' ? JSON.stringify([{id:1,created_at:'SYN'}]) : 'ok');
  });
  await new Promise(resolve => api.listen(0,'127.0.0.1',resolve));
  const backendOrigin = 'http://127.0.0.1:' + api.address().port;
  const startHost = async () => ({port:api.address().port,peer:'SYN',stop:async()=>{}});
  const gateway = await createGateway({backendOrigin, bootstrap:'SYN-only', startHost});
  const agent = new http.Agent({keepAlive:true, maxSockets:1});
  function request(headers, path='/api/cases') {
    return new Promise((resolve,reject)=>{
      const req = http.get(gateway.origin+path,{headers,agent},response=>{
        response.on('error',reject);
        response.on('end',()=>resolve([response.statusCode,req.reusedSocket]));
        response.resume();
      });
      req.on('error',reject);
    });
  }
  try {
    const headers = gateway.headersFor(7);
    assert.deepEqual(await request(headers),[200,false]);
    assert.deepEqual(await request(headers),[200,true]);
    assert.deepEqual(await request({}),[403,true]);
    const path = await gateway.open(7, '1');
    assert.deepEqual(await request(headers,path),[200,true]);
    assert.deepEqual(await request(gateway.headersFor(8),path),[410,true]);
    gateway.close(7);
    assert.deepEqual(await request(headers,path),[410,true]);
    gateway.forget(7);
    assert.deepEqual(await request(headers,path),[403,true]);
  } finally {
    await gateway.dispose();
    agent.destroy();
    await new Promise(resolve=>api.close(resolve));
  }
});

test('an open that gives way to a newer request, a case switch or the window closing rejects as Superseded', async () => {
  const {createGateway} = await import('../harness/workbench/gateway.mjs');
  const api = await backend({current:[{id:1,created_at:'a'}, {id:2,created_at:'b'}]});
  const release = Promise.withResolvers();
  const startHost = async ({signal}) => {
    await Promise.race([release.promise, new Promise((_, reject) => signal?.addEventListener('abort', () => reject(signal.reason), {once:true}))]);
    return {port:1, peer:'x', stop:async () => {}};
  };
  startHost.purge = async () => {};
  const gateway = await createGateway({backendOrigin:api.origin, bootstrap:'t', startHost});
  try {
    // A newer open of the same window, while the first waits for its Host.
    const first = gateway.open(1, '1');
    await new Promise(r => setTimeout(r, 20));
    const second = gateway.open(1, '2');
    await assert.rejects(first, {message:'Superseded'});
    // The window revokes its case (a switch away) and then closes.
    const third = gateway.open(2, '1');
    await new Promise(r => setTimeout(r, 20));
    gateway.close(2);
    await assert.rejects(third, {message:'Superseded'});
    const fourth = gateway.open(3, '1');
    gateway.forget(3);
    await assert.rejects(fourth, {message:'Superseded'});
    release.resolve();
    assert.ok(await second);
    // A real failure keeps its own reason.
    await assert.rejects(gateway.open(1, '9'), {message:'Case unavailable'});
  } finally { release.resolve(); await gateway.dispose(); await api.close(); }
});

test('a terminal opens in the folder of the case that is open, and in the tools\' own folder with none', async () => {
  const { createGateway } = await import('../harness/workbench/gateway.mjs');
  const api = await backend({ current: [{ id: 1, created_at: 'a' }, { id: 2, created_at: 'b' }] });
  const named = [];
  let heard = true, held = null;
  const startHost = async ({ role, caseKey }) => ({ port: 1, peer: 'x', exited: new Promise(() => {}), stop: async () => {},
    ...(role === 'tools' ? { work: '/tools', openIn: async folder => { named.push(folder); await held; return heard; } } : { work: '/' + caseKey }) });
  const gateway = await createGateway({ backendOrigin: api.origin, bootstrap: 't', startHost });
  const ask = async () => (await fetch(gateway.origin + '/__agent/outputs/terminal-folder', { method: 'POST', headers: gateway.headersFor(1) })).json();
  try {
    await gateway.openTools(1);
    assert.deepEqual(await ask(), { folder: '' });
    await gateway.open(1, '1');
    assert.deepEqual(await ask(), { folder: 'case:1-a' });
    // Told at the change itself, for a terminal that is started without asking.
    await gateway.open(1, '2');
    assert.deepEqual(named.slice(-2), [null, '/2-b']);
    assert.deepEqual(await ask(), { folder: 'case:2-b' });
    heard = false;
    assert.deepEqual(await ask(), { folder: null });
    heard = true;
    // The case changes while the answer is on its way: it belongs to neither.
    let let_go; held = new Promise(resolve => { let_go = resolve; });
    const asked = ask();
    while (named.at(-1) !== '/2-b' || named.length < 9) await new Promise(resolve => setTimeout(resolve, 5));
    const opening = gateway.open(1, '1');
    let_go(); held = null;
    await opening;
    assert.deepEqual(await asked, { folder: null });
    gateway.close(1);
    assert.equal(named.at(-1), null);
  } finally { await gateway.dispose(); await api.close(); }
});

test('the tools Host starts a terminal in the named folder, and never in one that is gone', async () => {
  const { apply } = await import('../harness/workbench/tools-folder.mjs');
  const { EventEmitter } = require('node:events'), { mkdtempSync, rmdirSync } = require('node:fs');
  const channel = Object.assign(new EventEmitter(), { sent: [], send(message) { this.sent.push(message); } });
  let access;
  apply({ effect: run => run(), on: (_name, listener) => { access = listener; } }, {}, channel);
  const folder = mkdtempSync(require('node:path').join(require('node:os').tmpdir(), 'ft 案件-'));
  const own = async () => 'own';
  assert.equal(await access({ path: null }, own), 'own');
  channel.emit('message', { type: 'fundstrace-tools-folder', path: folder, n: 1 });
  assert.deepEqual(channel.sent, [{ type: 'fundstrace-tools-folder-set', n: 1 }]);
  assert.equal(await access({ path: null }, own), folder);
  assert.equal(await access({ path: 'x' }, own), 'own', 'a folder asked for is left alone');
  rmdirSync(folder);
  assert.equal(await access({ path: null }, own), 'own');
});
