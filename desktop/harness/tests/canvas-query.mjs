// Called with the repository's synthetic books only by tests/test_canvas_query.py.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {spawn} from 'node:child_process';
import {readFileSync} from 'node:fs';
import http from 'node:http';
import vm from 'node:vm';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {createGateway} from '../workbench/gateway.mjs';
import * as plugin from '../workbench/canvas-plugin.mjs';

const input = JSON.parse(readFileSync(0, 'utf8'));
const {port, caseId, owner, rivals} = input;
const resolve = createRequire(process.env.FT_HARNESS_STAGE + '/package.json').resolve;
const sdk = name => import(pathToFileURL(resolve('@deepseek-ai/' + name)).href);
const {Context} = await sdk('cordis');
const {installConnection} = await sdk('dsh-client-connection/client');
const ctx = new Context();
try {
  if (process.send) await runAgent();
  else await runDesktop();
} finally {
  await ctx.fiber.dispose();
}

async function runDesktop() {
  // The child resolves dependencies from the runtime, as it does from the
  // installed CLI. The application and the installed runtime remain untouched.
  const child = spawn(process.execPath, ['--input-type=module','--eval','await import('+JSON.stringify(import.meta.url)+')',
    process.env.FT_HARNESS_STAGE+'/package.json'], {stdio:['pipe','inherit','inherit','ipc']});
  const exited = once(child,'exit');
  const ready = once(child,'message');
  child.stdin.end(JSON.stringify(input));
  let gateway;
  try {
    const [started] = await Promise.race([ready, exited]);
    assert.equal(started?.type,'synthetic-ready');
    gateway = await createGateway({backendOrigin:'http://127.0.0.1:'+port, bootstrap:'a'.repeat(64),
      startHost:async ({canvasBridge}) => {
        const canvas = canvasBridge.attach(child);
        canvas.enable(started.address);
        return {port:started.port, peer:'fixture', canvas, stop:async () => {}};
      }});
    const path = await gateway.open(1, caseId);
    const {sessionId, canvasId, revision} = owner;
    const generation = gateway.bindCanvas(1, {path, caseId, canvasId, sessionId, revision});
    const request = {sessionId, requestId:randomUUID(), mode:'queue', content:[{type:'text',text:'Synthetic books'}]};
    const browser = {Headers,window:{FundsQueryRequest:(method, payload) =>
      method==='session/prompt' && payload.requestId===request.requestId ? generation : null},
      fetch:(url, init) => fetch(gateway.origin+path+url, {...init,
        headers:{...Object.fromEntries(new Headers(init.headers)),...gateway.headersFor(1)}})};
    vm.runInNewContext(started.transport,browser);
    installConnection(ctx, {transport:browser.__DSH_TRANSPORT__});
    const response = await ctx.connection.rpc.call('/api','session/prompt',{args:{request}});
    assert.deepEqual(response, {ok:true, value:{accepted:true}});
    assert.deepEqual(await exited, [0,null]);
  } finally {
    await gateway?.dispose();
    if (child.exitCode === null && child.signalCode === null) child.kill();
    await exited;
  }
}

async function runAgent() {
  const {createUserMessage} = await sdk('dsh-llm/message');
  const failures = [];
  ctx.on('internal/error', error => failures.push(error));
  ctx.on('agent/error', ({error}) => failures.push(error));
  for (const name of ['llm','session-projection','session-store','session-data-persisted','system-prompt',
    'tools','tool-registry-native','agent','agent-loop','skill']) {
    const mod = await sdk('dsh-' + name);
    ctx.plugin(mod.default ?? mod, name === 'agent-loop' ? {agents:[]} : undefined);
  }
  const ready = Promise.withResolvers();
  ctx.plugin({inject:plugin.inject, async apply(scope) {
    try { await plugin.apply(scope); ready.resolve(); } catch (error) { ready.reject(error); }
  }});
  await ready.promise;

  const prefix = 'mcp__fundstrace__case_db_';
  const names = ['summary', 'drill', 'query', 'schema'].map(key => prefix + key).concat('mcp__fundstrace__case_library_search');
  const plan = [
    ['schema', {}],
    ['query', {sql:rivals}],
    ['query', {sql:"select trade_no,time_precision from ledger_rows join source_records using(flow_no) where trade_no='SYN-R1'"}],
    ['summary', {payer:'本方', party:'SYN-B'}],
    ['summary', {payer:'SYN-A', payee:'SYN-B'}],
    ['query', {sql:"select flow_no from ledger_rows where trade_no='SYN-P1'"}],
  ];
  const places = [], sent = [];
  let agent;
  function answer(body) {
    assert.deepEqual(body.tools.map(item => item.function.name).sort(), [...names].sort());
    const messages = body.messages.filter(m => m.role === 'tool');
    assert.equal(messages.length, sent.length);
    const last = messages.at(-1)?.content;
    if (last) {
      console.log(JSON.stringify({tool:sent.at(-1), returned:last}));
      if (sent.length === 1) assert.match(last, /pending_members/);
      if (sent.length === 2) assert.deepEqual(last.split('\n').slice(1, -1),
        ['SYN-P1 | SYN-A | payer', 'SYN-P2 | SYN-A | payer', 'SYN-Q1 | SYN-B | payee']);
      if (sent.length === 3) assert.match(last, /SYN-R1 \| minute/);
      // Both parties are holders. The first request must be refused before we
      // can ask for the exact direction and drill through the two originals.
      if (sent.length === 4) {
        assert.match(last, /SYN-B.*本方.*payer.*payee/);
        assert.doesNotMatch(last, /\[\[R\d+\]\]/);
      }
      if (sent.length === 5) assert.match(last, /\[\[R1\]\]/);
      if (sent.length === 6) plan.push(['drill', {handle:last.split('\n')[1]}]);
      if (sent.length === 7) {
        const rows = last.split('\n').slice(1,-1);
        assert.equal(rows.length, 2);
        for (const line of rows) plan.push(['drill', {handle:line.split(' ')[0]}]);
      }
      if (sent.length > 7) {
        const original = JSON.parse(last);
        assert.equal(original['表头行'], 1);
        assert.ok(original['列号、原表头、原值'].some(([col, label, value]) => col===9 && label==='交易金额' && value==='100.01'));
        assert.doesNotMatch(last, /账号|SYN-A/);
        places.push(original['成员'] + ':' + original['物理行']);
      }
    }
    if (!plan.length) return {role:'assistant', content:'SYN-B 付给 SYN-A 987,654.00 元。\n\nSynthetic investigation complete'};
    const [key, args] = plan.shift();
    console.log(JSON.stringify({request:prefix+key, arguments:args}));
    sent.push(key);
    return {role:'assistant', tool_calls:[{index:0, id:randomUUID(), type:'function',
      function:{name:prefix+key, arguments:JSON.stringify(args)}}]};
  }
  async function listen(handler) {
    const server = http.createServer(async (req, res) => {
      try {
        let raw = '';
        for await (const chunk of req) raw += chunk;
        await handler(req, res, JSON.parse(raw));
      } catch (error) { failures.push(error); res.writeHead(400).end(); }
    });
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    return server;
  }
  const relay = await listen(async (req, res, body) => {
    assert.equal(req.url, '/v1/chat/completions');
    assert.ok((await ctx.skills.list({scope:agent})).some(s => s.name === 'case-database'));
    const delta = answer(body);
    const meta = {id:randomUUID(), object:'chat.completion.chunk', model:body.model, created:1};
    res.writeHead(200, {'Content-Type':'text/event-stream'});
    for (const choice of [{delta, finish_reason:null},{delta:{},finish_reason:delta.tool_calls?'tool_calls':'stop'}])
      res.write('data: '+JSON.stringify({...meta, choices:[{index:0,...choice}]})+'\n\n');
    res.end('data: [DONE]\n\n');
  });
  const address = 'http://127.0.0.1:'+relay.address().port+'/v1';
  const provider = 'fundstrace-local', model = 'qwen35-9b';
  process.env.FT_SYNTHETIC_TEST = 'synthetic';
  ctx.plugin(await sdk('dsh-llm-pi-ai'), {providers:{[provider]:{api:'openai-completions', baseURL:address,
    apiKeyEnv:'FT_SYNTHETIC_TEST', models:[{id:model, contextWindow:32768}], retryPolicy:{mode:'normal',maxRetries:0}}}});
  const admitted = Promise.withResolvers();
  const harness = await listen(async (req, res, rpc) => {
    assert.equal(req.url, '/api/session/prompt');
    const request = rpc.payload.args.request;
    assert.equal(request.sessionId, agent.session.id);
    agent.followup(createUserMessage({source:{kind:'user', rpcId:request.requestId}, content:request.content}));
    res.end(JSON.stringify({type:'server-response', rpcId:rpc.rpcId, result:{ok:true, value:{accepted:true}}}));
    admitted.resolve();
  });
  try {
    agent = await ctx.agentLoop.create(owner.sessionId, {provider, model});
    assert.equal(ctx.tools.getAll(agent).length, 0);
    const table = [];
    ctx.emit('webserver/index-inject',table);
    assert.equal(table[0].placement,'head');
    process.send({type:'synthetic-ready', port:harness.address().port, address, transport:table[0].text});
    await admitted.promise;
    await agent.whenIdle();
    if (failures.length) throw new AggregateError(failures);
    assert.deepEqual(places.sort(), ['copy.csv:2','payer.csv:2']);
    const events = await agent.session.readEvents();
    // What the person is shown: the program's result, and not the model's own words.
    const shown = events.findLast(e => e.type==='assistant/message').data.message.content.at(-1).text;
    assert.match(shown, /\| 付款方 \| 收款方 \| 币种 \|/);
    assert.doesNotMatch(shown, /Synthetic investigation complete|987,654/);
    assert.equal(ctx.tools.getAll(agent).length, 0);
    assert.ok(!(await ctx.skills.list({scope:agent})).some(s => s.name === 'case-database'));
    assert.deepEqual(sent, ['schema', 'query', 'query', 'summary', 'summary', 'query', 'drill', 'drill', 'drill']);
    assert.equal(events.filter(e => e.type==='tool/result' && !e.data.message.isError).length, sent.length);
    console.log('Official DSH loop + MCP + synthetic relay:', sent.join(' -> '), places);
  } finally {
    relay.close();
    harness.close();
  }
}
