// The installed app's default foreground model (synthetic, no model process): each Host start asks for the relay;
// with one, the Host carries the local provider (with its retry policy) and the key only in its environment; without
// one, no local provider is configured and the panel offers 请选择模型.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node 24.22.3> node desktop/harness/tests/local-model.mjs
import assert from 'node:assert/strict';
import {mkdtemp, readFile, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {execFileSync} from 'node:child_process';
import {prepareHosts} from '../workbench/host.mjs';

const root = await mkdtemp(path.join(tmpdir(), 'fundstrace-local-model-'));
try {
  let offer = {baseUrl: 'http://127.0.0.1:41999/v1', model: 'qwen35-4b', apiKey: 'synthetic-relay-key-' + Date.now()};
  let asked = 0;
  const startHost = await prepareHosts({runtimeDir: process.env.FT_HARNESS_STAGE, nodePath: process.env.FT_HARNESS_NODE,
    temporaryRoot: root, localModel: async () => { asked++; return offer; }});
  let host = await startHost({caseId: '1', caseKey: '1-x', identity: 'case-1', signal: new AbortController().signal});
  assert.equal(asked, 1, 'asked at the start');
  assert.ok(host.readback.modelProviders.includes('fundstrace-local'), 'the local provider is configured');
  const patch = await readFile(path.join(path.dirname(host.work), 'workbench.yml'), 'utf8');
  assert.match(patch, /"retryPolicy":\{"mode":"normal","maxRetries":60/, 'retries outlast a background review');
  assert.match(patch, /provider: fundstrace-local\n {4}model: qwen35-4b/, 'it is the default when the user chose none');
  assert.equal(patch.includes(offer.apiKey), false, 'the key is not written to disk');
  const listing = execFileSync('ps', ['-axeww', '-o', 'command='], {encoding: 'utf8'});
  assert.equal(listing.split('\n').some(line => line.includes(offer.apiKey) && line.includes('--profile')), false, 'nor in the arguments');
  await host.stop();
  // Not available (models missing, low memory...): no local provider, no default.
  offer = null;
  host = await startHost({caseId: '2', caseKey: '2-x', identity: 'case-2', signal: new AbortController().signal});
  assert.equal(asked, 2, 'asked again at the next start');
  assert.equal(host.readback.modelProviders.includes('fundstrace-local'), false);
  assert.equal((await readFile(path.join(path.dirname(host.work), 'workbench.yml'), 'utf8')).includes('agent-default-model'), false);
  await host.stop();
  console.log('local model: offered at each start, with retries, key only in the environment; absent means none');
} finally {
  await rm(root, {recursive: true, force: true});
}
