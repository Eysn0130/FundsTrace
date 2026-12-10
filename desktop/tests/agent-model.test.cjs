'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const { agentModel } = require('../harness/agent-model.cjs');
const { HEADER } = require('../host-policy.cjs');

test('the foreground model is read from the data service with the bootstrap header; anything else means none', async t => {
  let reply = { available: true, baseUrl: 'http://127.0.0.1:41234/v1', model: 'qwen35-4b', apiKey: 'synthetic-relay-key' };
  let status = 200, seen;
  const server = http.createServer((req, res) => { seen = req; res.statusCode = status; res.end(typeof reply === 'string' ? reply : JSON.stringify(reply)); });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise(resolve => server.close(resolve)));
  const port = server.address().port;
  assert.deepEqual(await agentModel(port, 'synthetic-token', HEADER), { baseUrl: 'http://127.0.0.1:41234/v1', model: 'qwen35-4b', apiKey: 'synthetic-relay-key' });
  assert.equal(seen.url, '/__desktop/agent-model');
  assert.equal(seen.headers[HEADER.toLowerCase()], 'synthetic-token');
  assert.equal(Object.keys(seen.headers).some(name => name.startsWith('sec-fetch-')), false, 'no browser-style headers');
  for (const [nextStatus, nextReply] of [[200, { available: false, reason: 'models_missing' }], [404, 'not found'], [200, '{bad'], [200, { available: true, baseUrl: 1 }]]) {
    status = nextStatus; reply = nextReply;
    assert.equal(await agentModel(port, 'synthetic-token', HEADER), null);
  }
  assert.equal(await agentModel(1, 'synthetic-token', HEADER), null, 'an unreachable data service means none');
});

test('a reply that stalls after its headers still ends, within the limit, as none', async t => {
  const server = http.createServer((req, res) => { res.writeHead(200, { 'content-type': 'application/json' }); res.write('{"available":'); });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => { server.closeAllConnections(); return new Promise(resolve => server.close(resolve)); });
  const started = Date.now();
  assert.equal(await agentModel(server.address().port, 'synthetic-token', HEADER, 300), null);
  assert.ok(Date.now() - started < 2000);
});
