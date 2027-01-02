// Plain questions to the real case Host: official Web profile and its whole tool catalog, FundsTrace's gateway,
// relay and case tools. Called with the synthetic books of tests/test_canvas_questions.py only, on loopback.
// Writes one JSON line per question. Host startup timing stays on stdout.
import {captureTurn, digest, observedBridge, watchRequest} from './canvas-evidence.mjs';
import {channel} from 'node:diagnostics_channel';
import {randomUUID} from 'node:crypto';
import {mkdtemp, rm} from 'node:fs/promises';
import {closeSync, openSync, readFileSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import agent from '../agent-model.cjs';
import {createGateway} from '../workbench/gateway.mjs';
import {prepareHosts} from '../workbench/host.mjs';

const {port, token, caseId, canvasId, revision, questions, timeoutMs, report} = JSON.parse(readFileSync(0,'utf8'));
const root = await mkdtemp(path.join(tmpdir(),'fundstrace-questions-'));
// Only an independently bound test observer may publish these in-process
// digest comparisons. Missing observations keep the journal diagnostic.
const observations = channel('fundstrace.test.canvas.delivery');
let gateway, answers, watcher, address;
const record = fact => watcher?.witness(fact);
observations.subscribe(record);
try {
  answers = openSync(report, 'wx');
  const start = await prepareHosts({runtimeDir:process.env.FT_HARNESS_STAGE, nodePath:process.execPath,
    temporaryRoot:root, localModel:async () => {
      const model = await agent.agentModel(port, token, 'x-fundstrace-desktop');
      address = model?.baseUrl;
      return model;
    }});
  const startHost = options => start({...options, canvasBridge:observedBridge(options.canvasBridge,
    (side, message) => watcher?.observe(side, message))});
  gateway = await createGateway({backendOrigin:'http://127.0.0.1:'+port, bootstrap:token, startHost});
  const base = await gateway.open(1, caseId);
  async function rpc(method, request, headers = {}) {
    const rpcId = randomUUID();
    const response = await fetch(gateway.origin+base+'api/'+method, {method:'POST',
      headers:{'content-type':'application/json', ...gateway.headersFor(1), ...headers},
      body:JSON.stringify({type:'client-request', rpcId, method, payload:{args:{request}}})});
    const reply = await response.json();
    const {result} = reply;
    if (!response.ok || reply.type !== 'server-response' || reply.rpcId !== rpcId || result?.ok !== true
        || (method === 'session/prompt' && result.value?.accepted !== true)) throw Error(method+' failed '+response.status);
    return result.value;
  }
  const cwd = path.join(root, (await import('node:fs')).readdirSync(root).find(n => n.startsWith('agent-case-')), 'workspace');
  for (const {id, text, follow} of questions) {
    const started = Date.now();
    const {sessionId} = await rpc('session/create', {cwd});
    const output = {id, traceVersion:3, session:digest(sessionId), scope:digest(JSON.stringify([caseId,canvasId,revision])),
      tools:[], waits:[], turns:[], usage:[]};
    let prefix;
    try {
      for (const line of [text, ...(follow ?? [])]) {
        const generation = gateway.bindCanvas(1, {path:base, caseId, canvasId, sessionId, revision});
        const requestId = randomUUID();
        const request = {turn:output.turns.length + 1, sessionId, requestId, generation, text:line,
          caseId, scope:output.scope, address};
        watcher = watchRequest(request);
        await rpc('session/prompt', {sessionId, requestId, mode:'queue', content:[{type:'text',text:line}]},
          {'x-ft-canvas-generation':String(generation)});
        let state;
        do state = await rpc('session/wait', {sessionId, timeoutMs:20000});
        while (state.reason === 'timeout' && Date.now()-started < timeoutMs);
        output.wait = state.reason;
        output.waits.push(state.reason);
        if (state.reason !== 'idle') await rpc('session/cancel', {sessionId}).catch(() => {});
        const page = await rpc('session/page', {address:{kind:'session',sessionId}, maxMessages:400});
        const result = captureTurn(page, {...request, wait:state.reason}, watcher, prefix);
        prefix = result.prefix;
        watcher = undefined;
        output.turns.push(result.row);
        output.tools.push(...result.tools);
        output.usage.push(...result.usage);
        output.end = result.row.end;
        if (state.reason !== 'idle') break;
      }
    } finally {
      // If a later RPC fails, preserve every earlier turn for diagnosis.
      watcher = undefined;
      output.answerTurns = output.turns.filter(t => t.answer.trim()).map(t => t.turn);
      output.answer = output.turns.map(t => t.answer).join('\n\n');
      output.seconds = Math.round((Date.now()-started)/1000);
      writeFileSync(answers, JSON.stringify(output) + '\n');
    }
  }
} finally {
  observations.unsubscribe(record);
  if (answers !== undefined) closeSync(answers);
  await gateway?.dispose();
  await rm(root, {recursive:true, force:true});
}
