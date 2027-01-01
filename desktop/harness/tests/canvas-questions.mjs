// Plain questions to the real case Host: official Web profile and its whole tool catalog, FundsTrace's gateway,
// relay and case tools. Called with the synthetic books of tests/test_canvas_questions.py only, on loopback.
// Prints one JSON line per question: the tools called, the turn's end, and the answer.
import {randomUUID} from 'node:crypto';
import {mkdtemp, rm} from 'node:fs/promises';
import {readFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import agent from '../agent-model.cjs';
import {createGateway} from '../workbench/gateway.mjs';
import {prepareHosts} from '../workbench/host.mjs';

const {port, token, caseId, canvasId, revision, questions, timeoutMs} = JSON.parse(readFileSync(0,'utf8'));
const root = await mkdtemp(path.join(tmpdir(),'fundstrace-questions-'));
let gateway;
try {
  const startHost = await prepareHosts({runtimeDir:process.env.FT_HARNESS_STAGE, nodePath:process.execPath,
    temporaryRoot:root, localModel:() => agent.agentModel(port, token, 'x-fundstrace-desktop')});
  gateway = await createGateway({backendOrigin:'http://127.0.0.1:'+port, bootstrap:token, startHost});
  const base = await gateway.open(1, caseId);
  async function rpc(method, request, headers = {}) {
    const response = await fetch(gateway.origin+base+'api/'+method, {method:'POST',
      headers:{'content-type':'application/json', ...gateway.headersFor(1), ...headers},
      body:JSON.stringify({type:'client-request', rpcId:randomUUID(), method, payload:{args:{request}}})});
    const {result} = await response.json();
    if (!result?.ok) throw Error(method+' '+JSON.stringify(result?.error ?? response.status));
    return result.value;
  }
  const cwd = path.join(root, (await import('node:fs')).readdirSync(root).find(n => n.startsWith('agent-case-')), 'workspace');
  for (const {id, text, follow} of questions) {
    const started = Date.now();
    const {sessionId} = await rpc('session/create', {cwd});
    const output = {id, tools:[], waits:[], turns:[]};
    for (const line of [text, ...(follow ?? [])]) {
      const generation = gateway.bindCanvas(1, {path:base, caseId, canvasId, sessionId, revision});
      await rpc('session/prompt', {sessionId, requestId:randomUUID(), mode:'queue', content:[{type:'text',text:line}]},
        {'x-ft-canvas-generation':String(generation)});
      let state;
      do state = await rpc('session/wait', {sessionId, timeoutMs:20000});
      while (state.reason === 'timeout' && Date.now()-started < timeoutMs);
      output.wait = state.reason;
      output.waits.push(state.reason);
      if (state.reason !== 'idle') { await rpc('session/cancel', {sessionId}).catch(() => {}); break; }
    }
    const {records} = await rpc('session/page', {address:{kind:'session',sessionId}, maxMessages:200});
    const events = records.filter(r => r.type === 'event').map(r => r.event);
    for (const e of events) {
      if (e.type === 'tool/call') output.tools.push({name:e.data.name, arguments:e.data.arguments});
      if (e.type === 'tool/result') {
        const call = output.tools.find(t => !('ok' in t));
        if (call) Object.assign(call, {ok:!e.data.message.isError, text:e.data.message.content.map(c => c.text ?? '').join('').slice(0,3000)});
      }
      if (e.type === 'turn/end') {
        output.end = e.data.reason;
        output.turns.push({turn:e.data.turn, end:e.data.reason});
      }
    }
    // Each question's own last words, so a follow-up does not hide the first answer.
    const last = new Map(events.filter(e => e.type === 'assistant/message').map(e => [e.data.turn, e.data.message.content]));
    output.answerTurns = [...last].filter(([, blocks]) => blocks.some(b => b.type === 'text' && b.text.trim()))
      .map(([turn]) => turn);
    output.answer = [...last.values()].map(c => c.filter(b => b.type === 'text').map(b => b.text).join('')).join('\n\n');
    output.thought = [...last.values()].map(c => c.filter(b => b.type === 'reasoning').map(b => b.text).join('')).join('\n').slice(0,1500);
    // What each request had to read again, and what it reused.
    output.usage = events.filter(e => e.type === 'assistant/message').map(e => e.data.usage);
    output.seconds = Math.round((Date.now()-started)/1000);
    console.log(JSON.stringify(output));
  }
} finally {
  await gateway?.dispose();
  await rm(root, {recursive:true, force:true});
}
