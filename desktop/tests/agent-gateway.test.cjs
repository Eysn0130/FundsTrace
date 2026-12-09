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
  startHost.purge = async live => { purged.push([...live].sort()); };
  const gateway = await createGateway({ backendOrigin: api.origin, bootstrap: 't', startHost });
  try {
    await gateway.open(7, '2');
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

