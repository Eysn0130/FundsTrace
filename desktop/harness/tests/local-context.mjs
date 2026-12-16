// Synthetic completions only. Run with FT_HARNESS_NODE and FT_HARNESS_STAGE as for persistence.mjs.
// --late opens the first historical Session before the new weight is available.
import assert from 'node:assert/strict';
import {mkdir, mkdtemp, readFile, realpath, rename, rm, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {homeFor, prepareHosts} from '../workbench/host.mjs';

const older = 'qwen35-4b', current = 'qwen35-9b';
const repeat = (count, size) => [1, ...Array(count).fill(size)];
const histories = [
  ['standard', [1]], ['ptc', [1]], ['minimal', [1]], ['cordis', [1]],
  ['standard', repeat(6, 3200)], ['ptc', repeat(5, 1800)],
];

async function waitFor(file) {
  for (let i = 0; i < 600; i++) {
    try { return JSON.parse(await readFile(file, 'utf8')); }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
    await delay(50);
  }
  throw Error('No response from the synthetic Host');
}

// Loaded by the ordinary Web profile in a disposable home. Exercise the public Session commands
// with an actual earlier request header. A model selection alone cannot trigger switch compaction.
export const inject = ['appReady', 'sessionController', 'agents'];
export function apply(ctx) {
  ctx.appReady.onReady(() => setImmediate(async () => {
    const report = [];
    let failure;
    ctx.on('agent/error', ({error}) => { failure = error; });
    try {
      const {run, sessions, late} = await waitFor('start.json');
      const stage = late ? current : process.env.FT_HARNESS_LOCAL_MODEL;
      for (const [i, [agentPreset, sizes]] of (run === 'direct' ? [['standard', repeat(12, 3200)]] : histories).entries()) {
        const {sessionId} = sessions ? sessions[i] : await ctx.sessionController.create({cwd: process.cwd(), agentPreset});
        const {agent, error} = await ctx.sessionController.resolveAgent(sessionId);
        if (error) throw error;
        if (late && i === 0) {
          assert.equal(agent.model.current().model, older);
          await writeFile('opened.tmp', JSON.stringify({pid:process.pid}));
          await rename('opened.tmp', 'opened.json');
          for (let n=0; n<100 && agent.model.current().model !== current; n++) await delay(50);
        }
        assert.equal(agent.model.current().model, stage);
        const events = () => agent.session.snapshotEvents();
        const answers = () => events().filter(e => e.type === 'assistant/message').length;
        const before = answers();
        for (const size of sessions ? [1] : sizes) {
          await ctx.sessionController.prompt({sessionId, requestId: crypto.randomUUID(), mode: 'queue',
            content: [{type: 'text', text: 'Synthetic local context' + ' x'.repeat(size)}]}, AbortSignal.timeout(10000));
          await agent.whenIdle();
          if (failure) throw failure;
        }
        const headers = events().filter(e => e.type === 'request/header').map(e => e.data.header.config.model);
        assert.equal(headers[0], sessions ? older : stage);
        assert.equal(headers.at(-1), stage);
        assert.equal(agent.session.requestContext().contextWindow, 32768);
        assert.equal(answers() - before, sessions ? 1 : sizes.length);
        if (run !== 'old' && sizes.length > 1) assert.ok(events().some(e => e.type === 'compaction/summary'));
        report.push({sessionId});
      }
    } catch (error) { report.push({failure: error.code ?? error.name}); }
    await writeFile('result.tmp', JSON.stringify(report));
    await rename('result.tmp', 'result.json');
  }));
}

async function check() {
  const root = await realpath(await mkdtemp(path.join(tmpdir(), 'fundstrace-context-')));
  const calls = [];
  const endpoint = createServer(async (req, res) => {
    if (req.url !== '/v1/chat/completions' || req.method !== 'POST') { res.writeHead(404).end(); return; }
    let raw = '';
    req.setEncoding('utf8');
    for await (const text of req) raw += text;
    const body = JSON.parse(raw);
    calls.push({model: body.model, authorized: req.headers.authorization === 'Bearer synthetic-local',
      cancelOnDisconnect: req.headers['x-fundstrace-cancel-on-disconnect'],
      timeoutSeconds: req.headers['x-stainless-timeout'], max: body.max_tokens ?? body.max_completion_tokens,
      summary: raw.includes('CONTEXT CHECKPOINT COMPACTION')});
    const meta = {id: crypto.randomUUID(), object: 'chat.completion.chunk', model: body.model, created: 1};
    res.writeHead(200, {'Content-Type':'text/event-stream'});
    for (const choices of [[{index:0, delta:{role:'assistant', content:'Synthetic reply'}, finish_reason:null}],
      [{index:0, delta:{}, finish_reason:'stop'}]]) res.write('data: ' + JSON.stringify({...meta, choices}) + '\n\n');
    res.end('data: [DONE]\n\n');
  });
  try {
    await new Promise((resolve, reject) => endpoint.on('error', reject).listen(0, '127.0.0.1', resolve));
    const port = endpoint.address().port;
    const runtimeDir = process.env.FT_HARNESS_STAGE, nodePath = process.env.FT_HARNESS_NODE;
    let sessions, model = older, unavailable = false;
    const start = await prepareHosts({runtimeDir, nodePath, temporaryRoot: root, localModel: async () => unavailable ? null : ({
      baseUrl: 'http://127.0.0.1:' + port + '/v1', model, apiKey: 'synthetic-local'})});
    for (const run of ['old', 'upgrade', 'direct']) {
      const identity = run === 'direct' ? 'direct' : 'case';
      if (run !== 'old') model = current;
      const home = homeFor(root, identity);
      await mkdir(path.join(home, 'dsh'), {recursive: true});
      await writeFile(path.join(home, 'dsh', 'cordis.patch.yml'),
        '- insert:\n    - id: synthetic-session-driver\n      name: ' + JSON.stringify(fileURLToPath(import.meta.url)) + '\n');
      const launch = run === 'direct' ? await prepareHosts({runtimeDir, nodePath, temporaryRoot: root, localModel: {port, model}}) : start;
      const late = run === 'upgrade' && process.argv.includes('--late');
      unavailable = late;
      const host = await launch({caseId: '1', identity, signal: new AbortController().signal});
      try {
        calls.length = 0;
        await writeFile(path.join(host.work, 'start.tmp'), JSON.stringify({run, late, sessions: run === 'upgrade' ? sessions : undefined}));
        await rename(path.join(host.work, 'start.tmp'), path.join(host.work, 'start.json'));
        if (late) {
          assert(!host.readback.modelProviders.includes('fundstrace-local'));
          assert.equal((await waitFor(path.join(host.work, 'opened.json'))).pid, host.pid);
          unavailable = false;
          await host.enableLocalModel();
        }
        const observed = await waitFor(path.join(host.work, 'result.json'));
        assert.ok(observed.every(item => item.sessionId), JSON.stringify(observed));
        assert.equal(observed.length, run === 'direct' ? 1 : histories.length);
        if (run === 'old') sessions = observed;
        if (run === 'upgrade') assert.deepEqual(observed, sessions);
        assert.ok(calls.length && calls.every(call => call.model === model && call.max > 1));
        if (model === current) {
          assert.ok(calls.every(call => call.cancelOnDisconnect === '1'), 'local requests opt into cancellation');
          assert.ok(calls.every(call => call.timeoutSeconds === '630'), 'local SDK timeout covers the relay');
          if (!late) {
            const patch = await readFile(path.join(home, 'workbench.yml'), 'utf8');
            assert.match(patch, /"streamIdleTimeoutMs":630000/, 'local idle timeout covers the relay');
          }
        }
        if (late) assert.ok(calls.every(call => call.authorized));
        if (run !== 'old') assert.ok(calls.some(call => call.summary && call.max === 4096));
        await rm(path.join(host.work, 'start.json'));
        await rm(path.join(host.work, 'result.json'));
      } finally { await host.stop(); }
    }
    console.log('Local context: all four presets resumed, long histories compacted on the current model.');
  } finally {
    endpoint.close();
    await rm(root, {recursive:true, force:true});
  }
}

if (import.meta.main) await check();
