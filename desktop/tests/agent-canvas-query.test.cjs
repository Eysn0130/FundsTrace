'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {randomUUID} = require('node:crypto');
const {EventEmitter, once} = require('node:events');
const http = require('node:http');
const fs = require('node:fs');
const vm = require('node:vm');
const names = ['db_summary', 'db_drill', 'library_search', 'db_query', 'db_schema'].map(s => 'case_' + s);
const address = 'http://127.0.0.1:42001/v1';
const local = {provider:'fundstrace-local', model:'qwen35-9b'};

async function serve(t, handler) {
  const server = http.createServer(async (req,res) => {
    let text = '';
    for await (const chunk of req) text += chunk;
    await handler(req, res, text && JSON.parse(text));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => new Promise(resolve => server.close(resolve)));
  return server.address().port;
}

// Exercise the same Main and plugin callbacks without an installed runtime.
// The real ToolStep, MCP definition, skill, relay and DuckDB run in test_canvas_query.py.
async function setup(t, {isAgentLoopRequest, reply} = {}) {
  const {createGateway} = await import('../harness/workbench/gateway.mjs');
  const {mountQueries} = await import('../harness/workbench/canvas-plugin.mjs');
  const grants = new Map(), calls = [], registrations = [], forwarded = [];
  const trouble = [];
  let hold;
  const port = await serve(t, async (req,res,body) => {
    assert.equal(req.headers['x-fundstrace-desktop'], 'synthetic-main');
    if (req.url === '/api/cases') return res.end(JSON.stringify([{id:1,created_at:'one'},{id:2,created_at:'two'}]));
    assert.equal(req.url, '/__desktop/canvas-query');
    if (req.headers['sec-fetch-site']) return res.writeHead(403).end();
    assert.equal(req.headers['x-ft-canvas-owner'], 'desktop-main');
    if (body.method === 'tools/list') {
      const grant = body.grant;
      registrations.push(body);
      if (trouble.length) {
        const status = trouble.shift();
        if (status) return res.writeHead(status).end('{}');
        return;  // Never answered.
      }
      grants.set(grant, body);
      return res.end(JSON.stringify({grant, tools:names.map(name => ({name}))}));
    }
    if (body.method === 'revoke') {
      grants.delete(body.grant);
      return res.end('{}');
    }
    calls.push({...grants.get(body.grant), question:body.params?.question});
    if (hold) { hold.started.resolve(); await hold.done.promise; }
    res.end(JSON.stringify(reply?.(body.params) ?? {content:[{type:'text',text:'synthetic result'}]}));
  });
  const messages = new Map();
  const hostPort = await serve(t, async (req,res,body) => {
    assert.equal(req.headers['x-fundstrace-desktop'], undefined);
    assert.equal(req.headers['x-ft-canvas-owner'], undefined);
    assert.equal(req.headers['x-ft-canvas-generation'], undefined);
    forwarded.push(body);
    const {sessionId,requestId,content} = body.payload.args.request;
    const message = {id:randomUUID(), source:{kind:content?.length === 0 ? 'retry' : 'user',rpcId:requestId}, content:content?.length === 0 ? [] : [{type:'text',text:'synthetic'}]};
    messages.set(requestId,message);
    const host = hosts.find(h => h.agents.has(sessionId));
    if (host) host.ctx.emit('agent/inbox/inserted',{agent:host.agents.get(sessionId),message});
    res.end(JSON.stringify({type:'server-response',rpcId:body.rpcId,result:{ok:true,value:{accepted:true}}}));
  });
  const hosts = [];
  const startHost = async ({canvasBridge}) => {
    const child = new EventEmitter(), channel = new EventEmitter(), ctx = new EventEmitter();
    const tools = new Map(), writes = [];
    ctx.effect = ctx.inject = () => {};
    for (const [from,to] of [[child,channel],[channel,child]]) {
      from.connected = true;
      from.send = value => {
        assert.doesNotMatch(JSON.stringify(value), /synthetic-main|synthetic question|"grant"/);
        if (from === child) writes.push(value);
        to.emit('message', value);
      };
    }
    mountQueries(ctx, channel, {
      createScope:(_ctx, agent) => ({dispose(){},ctx:{get(){},tools:{getAll:() => [{name:'read_file'}],restrict({deny}) { denied.push(...deny); return () => {}; },register(definition) {
        const owned = tools.get(agent) || new Map();
        tools.set(agent, owned);
        owned.set(definition.rawName, definition);
        return () => owned.delete(definition.rawName);
      }}}}),
      createMcpToolDefinition:(_ctx, def) => def, isAgentLoopRequest,
    });
    const denied = [];
    ctx.mute = () => channel.removeAllListeners('message');
    const canvas = canvasBridge.attach(child);
    const host = {ctx, denied, agents:new Map(), tools, writes, canvas, port:hostPort, peer:'fixture', stop:async () => child.emit('exit')};
    hosts.push(host);
    return host;
  };
  const gateway = await createGateway({backendOrigin:'http://127.0.0.1:'+port, bootstrap:'synthetic-main', startHost});
  t.after(() => gateway.dispose());
  const open = async (id, sessionId, caseId='1') => {
    const path = await gateway.open(id, caseId);
    let generation;
    const bind = (selection={}) => generation = gateway.bindCanvas(id, {path,caseId,sessionId,canvasId:'0',revision:'a'.repeat(32),...selection});
    bind();
    const mark = value => generation = value;
    const post = async (url,body) => fetch(gateway.origin+url, {method:'POST',
      headers:{...gateway.headersFor(id),'x-ft-canvas-generation':String(generation),'content-type':'application/json','x-ft-canvas-owner':'desktop-main'},
      body:JSON.stringify(body)});
    const prompt = async (changes={}) => {
      const request = {sessionId, requestId:randomUUID(), mode:'queue', content:[{type:'text',text:'synthetic question'}],...changes};
      const body = {type:'client-request',rpcId:randomUUID(),method:'session/prompt',payload:{args:{request}}};
      const reply = await post(path+'api/session/prompt',body);
      assert.deepEqual(await reply.json(), {type:'server-response',rpcId:body.rpcId,result:{ok:true,value:{accepted:true}}});
      assert.deepEqual(forwarded.at(-1), body);
      return messages.get(request.requestId);
    };
    return {bind,mark,prompt,post,path};
  };
  return {gateway, hosts, calls, registrations, trouble, forwarded, open, block(){
    hold = {started:Promise.withResolvers(),done:Promise.withResolvers()};
    return hold;
  }};
}

function session(host,id) {
  const {ctx,tools} = host;
  const history = [];
  const agent = {session:{id, deriveMessages:() => history}, model:{current:()=>local}, cancel(cause,options) {
    assert.equal(cause.kind,'hook'); assert.equal(options.keepInbox,true);
  }};
  host.agents.set(id,agent);
  function claim(message) {
    ctx.emit('agent/inbox/claimed', {agent,message,turn:1});
    history.push({role:'user', ...message});
    return tools.get(agent)?.get('case_db_schema');
  }
  const route = (baseURL=address) => ctx.emit('llm-pi-ai/request-headers',
    {...local,sessionId:id,baseURL},{},()=>({}));
  const call = (def, as=agent, signal=new AbortController().signal) =>
    def.call({}, {agent:as,toolStep:{agent:as},signal});
  return {agent,claim,route,call};
}

test('expiration after a database read reports an unfinished turn without reissuing the question', async t => {
  const {open,hosts,calls,registrations} = await setup(t);
  const win = await open(1,'s1'), host = hosts[0];
  host.canvas.enable(address);
  const {claim,route,call,agent} = session(host,'s1');
  const stopped = [];
  agent.cancel = (cause,options) => stopped.push({cause,options});
  const timer = t.mock.method(global,'setTimeout');
  const tool = claim(await win.prompt());
  route();
  await call(tool);
  const timers = ms => timer.mock.calls.filter(c=>c.arguments[1]===ms);
  assert.equal(timers(1_710_000).length,1);
  clearTimeout(timers(1_710_000)[0].result);
  timers(1_710_000)[0].arguments[0]();
  assert.equal(timers(90_000).length,1);
  assert.equal(stopped.length,0);
  timers(90_000)[0].arguments[0]();
  assert.equal(stopped.length,1);
  assert.deepEqual(stopped[0].options,{keepInbox:true});
  await assert.rejects(call(tool),/失效/);
  assert.equal(registrations.length,1);
  assert.equal(calls.length,1);

  // Mount the embedded client's contribution up to the first DOM effect.
  const client = fs.readFileSync(require.resolve('../harness/client/embed/client.js'),'utf8');
  let plugin, render;
  const mounted = Error('slots mounted');
  vm.runInNewContext(client,{location:{hash:''},window:{__ModuleLoader__:{load(p){plugin=p;}}},
    document:{documentElement:{dataset:{}}}});
  const slots = {inject(name,register){register();},register({name},view){
    if(name==='conversation.chat.turnTail')render=view;
  }};
  const react = {createElement:(tag,props,text)=>({tag,props,text})};
  assert.throws(()=>plugin.factory(()=>react).apply({slots,inject(){},effect(){throw mounted;}}),e=>e===mounted);
  assert.equal(typeof render,'function');
  const tail = reason => render({turn:{end:{data:{reason}}}});
  const notice = tail({kind:'aborted',reason:stopped[0].cause});
  assert.equal(notice.props.role,'status');
  assert.match(notice.text,/超时.*未查完/);
  for(const reason of [{kind:'user'},{kind:'hook',reason:'other'}])
    assert.equal(tail({kind:'aborted',reason}),null);
  assert.equal(tail({kind:'completed'}),null);
});

test('a shared case follows the originating window through canvas and case ABA, without reusing old work', async t => {
  const {open, hosts, calls, registrations, gateway, block} = await setup(t);
  await gateway.prewarm('1');
  const first = await open(1,'s1'), second = await open(2,'s2');
  assert.equal(hosts.length,1);
  const host = hosts[0];
  host.canvas.enable(address);
  const one = session(host,'s1'), two = session(host,'s2');
  assert.equal((await first.post('/__desktop/canvas-query',{})).status,403);
  assert.equal((await second.post(first.path+'api/session/prompt',{})).status,410);
  const old = one.claim(await first.prompt());
  assert.deepEqual([...host.tools.get(one.agent).keys()],['open_other_tools',...names]);
  await assert.rejects(one.call(old),/失效/);
  one.route();
  const other = two.claim(await second.prompt());
  two.route();
  await assert.rejects(one.call(old,two.agent),/失效/);
  assert.equal(calls.length,0);
  const paused = block();
  const late = assert.rejects(one.call(old),/失效/);
  await paused.started.promise;
  first.bind({canvasId:'9'});
  first.bind();
  paused.done.resolve();
  await late;
  await assert.rejects(one.call(old),/失效/);
  assert.equal((await two.call(other)).content[0].text,'synthetic result');
  const fresh = one.claim(await first.prompt());
  one.route();
  assert.notEqual(registrations[0].generation, registrations[2].generation);
  await open(1,'s3','2');
  const back = await open(1,'s1');
  assert.notEqual(first.path,back.path);
  await assert.rejects(one.call(fresh),/失效/);
  assert.equal((await two.call(other)).content[0].text,'synthetic result');
  assert.equal(host.writes.filter(m=>m.type==='ftdb.result').length,2);
  first.bind();
  const renewed = one.claim(await back.prompt());
  one.route();
  assert.equal((await one.call(renewed)).content[0].text,'synthetic result');
  gateway.forget(1);
  await assert.rejects(one.call(renewed),/失效/);
  assert.deepEqual(calls.map(c=>[c.caseKey,c.sessionId]),[['1-one','s1'],['1-one','s2'],['1-one','s2'],['1-one','s1']]);
});

test('only a local current prompt can use its registration, including queued and cancelled questions', async t => {
  const {open, hosts, calls, registrations} = await setup(t);
  const win = await open(1,'s1'), host = hosts[0];
  const {claim,route,call,agent} = session(host,'s1');
  assert.equal(claim(await win.prompt()), undefined);
  host.canvas.enable(address);
  await win.prompt({sessionId:'s2'});
  assert.equal(registrations.length,0);
  const queued = await win.prompt();
  win.bind({sessionId:'s2'}); win.bind();
  await win.prompt({requestId:queued.source.rpcId});
  assert.equal(claim(queued), undefined);
  const old = claim(await win.prompt());
  assert.throws(()=>route('http://127.0.0.1:42002/v1'),/失效/);
  await assert.rejects(call(old),/失效/);
  const remote = {...local,provider:'some-other-model'};
  agent.model.current = () => remote;
  assert.equal(claim(await win.prompt()), undefined);
  agent.model.current = () => local;
  const switched = claim(await win.prompt());
  route();
  for (const data of [remote,local]) host.ctx.emit('session/event',agent.session,{type:'model/selection',data});
  await assert.rejects(call(switched),/失效/);
  const current = claim(await win.prompt());
  route();
  const signal = AbortSignal.abort();
  await assert.rejects(call(current,agent,signal),/失效/);
  win.bind({revision:'b'.repeat(32)});
  await assert.rejects(call(current),/失效/);
  const guarded = host.ctx.listeners('llm/stream').at(-2);  // The last tells that the case is not ready.
  const messages = [{content:[{type:'tool-call', name:'mcp__fundstrace__case_db_schema'}]}];
  assert.throws(()=>guarded({...remote,messages},()=>assert.fail()), /失效/);
  assert.equal(guarded({...remote,messages:[]},()=>true),true);
  assert.equal(calls.length,0);
});

test('an oversized or broken-off reply fails at once and a long one arrives whole', {timeout:20000}, async t => {
  const {canvasBridge} = await import('../harness/workbench/canvas-query.mjs');
  for (const [size, cut, arrives] of [[90_000,false,true],[300_000,false,false],[90_000,true,false]]) {
    let asked = 0;
    const port = await serve(t, async (req,res,body) => {
      if (body.method === 'tools/list') asked++;
      const raw = JSON.stringify({grant:body.grant, tools:[], pad:'x'.repeat(size)});
      res.writeHead(200, {'content-length':raw.length});
      for (let at=0; at<raw.length; at+=20_000) {
        if (cut && at) return res.destroy();
        res.write(raw.slice(at, at+20_000));
        await new Promise(setImmediate);
      }
      res.end();
    });
    const child = Object.assign(new EventEmitter(), {connected:true, send(message) {
      this.last = message;
      if (message.type === 'ftdb.refuse') this.emit('message', {type:'ftdb.refused', id:message.id});
    }});
    const bridge = canvasBridge(port, 'token', '1-x', new AbortController().signal, 3000).attach(child);
    bridge.enable(address);
    const owner = {sessionId:'s1', canvasId:'0', generation:1, revision:'a'.repeat(32), signal:new AbortController().signal};
    const started = Date.now();
    const lent = bridge.prepare(owner, {sessionId:'s1', requestId:'r1', content:[{}]});
    if (arrives) {
      while (child.last?.type !== 'ftdb.offer') await new Promise(resolve => setTimeout(resolve, 5));
      child.emit('message', {type:'ftdb.ready', id:child.last.id});
      (await lent).close();
    } else {
      assert.equal(await lent, undefined);
      assert.ok(asked > 1 && Date.now() - started < 3500, 'failed at once and asked again, not held until the time limit');
      assert.equal(child.last.type, 'ftdb.refuse');
    }
  }
});

// What the person is told: the stream of a step, with the provider standing by.
async function told({ctx}, sessionId, next=() => { throw Error('the model was asked'); }) {
  let text = '';
  for await (const chunk of ctx.listeners('llm/stream').at(-1)({...local, sessionId, messages:[]}, next)) if (chunk.type === 'text-delta') text += chunk.text;
  return text;
}
const waits = /后台正在核对流水.*稍后再问/;

test('a question whose tools could not be lent is told to wait and never reaches the model', {timeout:60000}, async t => {
  const {open,hosts,registrations,trouble,calls} = await setup(t);
  const win = await open(1,'s1'), host = hosts[0];
  host.canvas.enable(address);
  const {ctx} = host, {claim,route,call,agent} = session(host,'s1');
  const over = turn => ctx.emit('session/event',agent.session,{type:'turn/end',data:{turn,reason:{kind:'completed'}}});
  // Bound to books that have changed: not asked again.
  trouble.push(409);
  assert.equal(claim(await win.prompt()),undefined);
  assert.equal(registrations.length,1);
  assert.match(await told(host,'s1'),waits);
  over(1);
  // The page has no canvas to lend yet.
  win.mark(0);
  claim(await win.prompt());
  assert.match(await told(host,'s1'),waits);
  over(1);
  // Busy for a moment: asked again, and the question is answered as any other.
  win.bind();
  trouble.push(503,503);
  const tool = claim(await win.prompt());
  assert.equal(registrations.length,4);
  assert.deepEqual(host.denied,['read_file']);
  route();
  assert.equal((await call(tool)).content[0].text,'synthetic result');
  over(1);
  // Bound anew after the tools were lent and before the question is in the inbox.
  const {agents} = host;
  host.agents = {get:id => agents.get(id), has(id) { win.bind({revision:'b'.repeat(32)}); host.agents = agents; return agents.has(id); }};
  assert.equal(claim(await win.prompt()),undefined);
  assert.equal(host.agents,agents);
  assert.match(await told(host,'s1'),waits);
  over(1);
  // Queued under another model, and the local one chosen before it is taken.
  agent.model.current = () => ({provider:'other',model:'cloud'});
  const waiting = await win.prompt();
  agent.model.current = () => local;
  assert.equal(claim(waiting),undefined);
  assert.match(await told(host,'s1'),waits);
  over(1);
  // A failed turn tried again has the tools and the words it was asked with, or is told the same.
  const failed = await win.prompt();
  failed.content = [{type:'text',text:'asked of another model'},{type:'file'}];
  agent.model.current = () => ({provider:'other',model:'cloud'});
  claim(failed);
  over(1);
  agent.model.current = () => local;
  host.denied.length = 0;
  const again = claim(await win.prompt({content:[]}));
  assert.deepEqual(host.denied,[]);  // It has a file to be read.
  route();
  await call(again);
  assert.deepEqual(calls.map(c => c.question),['synthetic','asked of another model']);
  over(1);
  trouble.push(409);
  assert.equal(claim(await win.prompt({content:[]})),undefined);
  assert.match(await told(host,'s1'),waits);
  over(1);
  // Another conversation of the page asks for nothing and is left alone.
  assert.equal(await told(host,'s2',async function* () { yield {type:'text-delta',text:'plain'}; }),'plain');
  // Another provider is not held back.
  trouble.push(409);
  agent.model.current = () => ({provider:'other',model:'cloud'});
  claim(await win.prompt());
  const other = {provider:'other',model:'cloud',sessionId:'s1',messages:[]};
  assert.equal(ctx.listeners('llm/stream').at(-1)(other, () => 'asked'),'asked');
});

test('a registration that is never answered ends within its time', {timeout:20000}, async t => {
  const {canvasBridge} = await import('../harness/workbench/canvas-query.mjs');
  let deadline;
  const port = await serve(t, (_req,res,body) => {
    if (body.method !== 'tools/list') return res.end('{}');
    deadline = body.deadline;
    t.after(() => res.destroy());
  });
  const sent = [], child = Object.assign(new EventEmitter(), {connected:true, send(message) {
    sent.push(message);
    if (message.type === 'ftdb.refuse') this.emit('message', {type:'ftdb.refused', id:message.id});
  }});
  const bridge = canvasBridge(port, 'token', '1-x', new AbortController().signal, 2000).attach(child);
  bridge.enable(address);
  const owner = {sessionId:'s1', canvasId:'0', generation:1, revision:'a'.repeat(32), signal:new AbortController().signal};
  const started = Date.now();
  assert.equal(await bridge.prepare(owner, {sessionId:'s1', requestId:'r1', content:[{}]}), undefined);
  assert.ok(Date.now()-started >= 1900 && Date.now()-started < 5000);
  assert.ok(deadline <= started+2100);
  assert.deepEqual(sent.slice(1).map(({type,sessionId,requestId}) => [type,sessionId,requestId]), [['ftdb.refuse','s1','r1']]);
});

test('a reply that is no registration, and a prompt too long to read, are not passed on as they are', {timeout:20000}, async t => {
  const {canvasBridge} = await import('../harness/workbench/canvas-query.mjs');
  const port = await serve(t, (_req,res) => res.end('null'));
  const sent = [], child = Object.assign(new EventEmitter(), {connected:true, send(message) {
    sent.push(message.type);
    if (message.type === 'ftdb.refuse') this.emit('message', {type:'ftdb.refused', id:message.id});
  }});
  const bridge = canvasBridge(port, 'token', '1-x', new AbortController().signal, 1000).attach(child);
  bridge.enable(address);
  const owner = {sessionId:'s1', canvasId:'0', generation:1, revision:'a'.repeat(32), signal:new AbortController().signal};
  assert.equal(await bridge.prepare(owner, {sessionId:'s1', requestId:'r1', content:[{}]}), undefined);
  assert.equal(sent.at(-1),'ftdb.refuse');
  const {open,hosts,forwarded} = await setup(t);
  const win = await open(1,'s1');
  hosts[0].canvas.enable(address);
  assert.equal((await win.post(win.path+'api/session/prompt',{pad:'x'.repeat(1024*1024)})).status,413);
  assert.equal(forwarded.length,0);
});

test('a prompt the case Host cannot be told about does not go', {timeout:20000}, async t => {
  const {open,hosts,trouble,forwarded} = await setup(t);
  const win = await open(1,'s1'), host = hosts[0];
  host.canvas.enable(address);
  trouble.push(409);
  host.ctx.mute();
  const {post,path} = win;
  const body = {type:'client-request',rpcId:randomUUID(),method:'session/prompt',payload:{args:{request:{sessionId:'s1',requestId:randomUUID(),content:[{type:'text',text:'synthetic question'}]}}}};
  assert.equal((await post(path+'api/session/prompt',body)).status,502);
  assert.equal(forwarded.length,0);
});

test('looking around for a document of the library is no other work, and a file that was read is', async t => {
  const {libraryFirst} = await import('../harness/workbench/office-case.mjs');
  let library = true;
  const answers = [];
  const {open,hosts} = await setup(t, {isAgentLoopRequest:() => true, reply:params => {
    if (params?.name !== 'case_db_answer') return;
    if (params.arguments.first) return {content:[{type:'text',text:''}], library};
    answers.push(params.arguments.other);
    return {content:[{type:'text',text:'checked'}]};
  }});
  const win = await open(1,'s1'), host = hosts[0];
  host.canvas.enable(address);
  const one = session(host,'s1');
  // One step of the model, through the handler that holds the answer back.
  const step = async chunks => {
    const request = {...local, sessionId:'s1', messages:one.agent.session.deriveMessages()}, seen = [];
    const run = host.ctx.listeners('llm/stream').find(one => String(one).includes('case_db_answer'))(request, async function* () { yield* chunks; });
    for await (const chunk of run) seen.push(chunk);
    return seen;
  };
  const tool = name => [{type:'block-end', index:0, block:{type:'tool-call', name}}, {type:'finish', reason:{kind:'tool-calls'}}];
  const words = [{type:'block-end', index:0, block:{type:'text', text:'文件夹里没有这个文件'}}, {type:'finish', reason:{kind:'stop'}}];
  const ask = async (names, read) => {
    const call = one.claim(await win.prompt());
    for (const name of names) await step(tool(name));
    one.route();
    const held = libraryFirst.get(one.agent);
    assert.equal(Boolean(held), library);
    if (held) {
      assert.equal(held.searched, false);
      await one.call(call);
      assert.equal(held.searched, true);
      if (read) held.read = true;
    }
    assert.equal((await step(words)).find(c => c.type === 'text-delta').text, 'checked');
    return answers.at(-1);
  };
  const looking = ['mcp__fundstrace__open_other_tools','glob','read'];
  assert.equal(await ask(looking), false);
  assert.equal(await ask(looking, true), true);
  assert.equal(await ask([...looking,'write']), true);
  library = false;  // Nothing of the question before it stays.
  assert.equal(await ask(looking), true);
  assert.equal(libraryFirst.has(one.agent), false);
});

test('what the program says of a stored file is not held to what the model has read, and the model\'s own figure is', async t => {
  const {turnFiles} = await import('../harness/workbench/office-case.mjs'), {mountText, TITLE} = await import('../harness/workbench/command-text.mjs');
  const told = '文件已存好：付款.xlsx。合计 128,000.00 元。';
  const {open,hosts} = await setup(t, {isAgentLoopRequest:() => true, reply:params => params?.name === 'case_db_answer' ? {content:[{type:'text',text:params.arguments.first ? '' : params.arguments.text}]} : undefined});
  const win = await open(1,'s1'), host = hosts[0], hooks = {};
  host.canvas.enable(address);
  mountText({subprocess:{spawn(){}}, effect:work => work(), on:(name,work) => { hooks[name] = work; }}, {isAgentLoopRequest:() => true});
  const one = session(host,'s1');
  t.after(() => turnFiles.delete('s1'));
  // The check of the model's words stands outside the canvas plugin's own handler, as in the Host.
  const answer = async words => {
    const request = {...local, sessionId:'s1', messages:one.agent.session.deriveMessages()}, inner = host.ctx.listeners('llm/stream').find(one => String(one).includes('case_db_answer'));
    let text = '';
    for await (const chunk of hooks['llm/stream'](request, () => inner(request, async function* () { yield {type:'block-end', index:0, block:{type:'text', text:words}}; yield {type:'finish', reason:{kind:'stop'}}; }))) if (chunk.type === 'text-delta') text += chunk.text;
    return text;
  };
  one.claim(await win.prompt());
  one.route();
  one.agent.session.deriveMessages().push({role:'assistant', content:[{type:'tool-call', id:'r', name:'read', arguments:'{"file_path":"说明.txt"}'}]}, {role:'tool', toolCallId:'r', content:[{type:'text', text:'这份说明写着合计 5,000.00 元。'}]});
  turnFiles.set('s1', {finished:async () => ({holds:told, note:''}), missing:async () => null, words:async () => '', holds:async () => ''});
  assert.equal(await answer('不会用到'), told);
  turnFiles.set('s1', {finished:async () => null, missing:async () => null, words:async () => '', holds:async () => ''});
  assert.ok((await answer('合计 987,654.32 元。')).includes(TITLE));
});
