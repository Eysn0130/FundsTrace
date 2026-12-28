'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');

const load = () => import('../harness/tests/installed-large-import.mjs');

test('the large synthetic table has the rows asked for and states their exact total', async () => {
  const { largeTable, tableOf } = await load();
  const { text, total } = tableOf(90000);
  const lines = text.trimEnd().split('\n').slice(1).map(line => line.split(','));
  assert.equal(lines.length, 90000);
  assert.equal(new Set(lines.map(line => line[0])).size, 90000);
  assert(lines.every(line => line.length === 11 && /^\d+\.\d\d$/.test(line[8]) && /^2026-02-0[12] \d\d:\d\d:\d\d$/.test(line[1])));
  const cents = lines.reduce((sum, line) => sum + BigInt(line[8].replace('.', '')), 0n);
  assert.equal(total, `${cents / 100n}.${String(cents % 100n).padStart(2, '0')}`);
  // Its source is sent into the page: it must run with nothing around it.
  assert.equal(new Function(`return (${largeTable.toString()})(3, ['a']).text`)().split('\n').length, 5);
});

test('samples outside the format are left out and a phase counts models only after the time to stop', async () => {
  const { parseSamples, summary } = await load();
  const samples = parseSamples('noise\r\n1000,900,800,70,2\r\n20000,500,400,90,1\r\n30000,600,300,80,0\r\n1,2,3\r\n');
  assert.equal(samples.length, 3);
  assert.deepEqual(summary(samples, [{ name: 'reading', from: 0, to: 40000 }, { name: 'writing', from: 50000, to: 60000 }]), [
    { name: 'reading', seconds: 40, samples: 3, leastFreeMiB: 500, leastCommitMiB: 300, mostBackendMiB: 90, mostServers: 2, samplesAfterStop: 2, withServersAfterStop: 1 },
    { name: 'writing', seconds: 10, samples: 0, leastFreeMiB: null, leastCommitMiB: null, mostBackendMiB: null, mostServers: null, samplesAfterStop: 0, withServersAfterStop: 0 }]);
});

test('the verdict names each broken promise and passes only a complete, measured import', async () => {
  const { verdict } = await load();
  const line = (name, more = {}) => ({ name, samples: 9, samplesAfterStop: 5, withServersAfterStop: 0, ...more });
  const good = { rows: 5, total: '12.30', job: { stage: 'done', ok: 5 }, stats: { flows: 5, amount_total: '12.30' },
    lines: [line('reading'), line('writing')], questions: { finished: true }, before: 1 };
  assert.deepEqual(verdict(good), []);
  for (const [change, code] of [
    [{ before: 0 }, 'no_model_was_loaded_before'],
    [{ job: { stage: 'error', ok: 5 } }, 'import_error'],
    [{ job: { stage: 'done', ok: 4 } }, 'rows_booked'],
    [{ stats: { flows: 6, amount_total: '12.30' } }, 'rows_in_case'],
    [{ stats: { flows: 5, amount_total: '12.31' } }, 'total'],
    [{ lines: [line('reading', { withServersAfterStop: 1 }), line('writing')] }, 'models_during_reading'],
    [{ lines: [line('reading'), line('writing', { withServersAfterStop: 2 })] }, 'models_during_writing'],
    [{ lines: [line('reading'), line('writing', { samples: 0, samplesAfterStop: 0 })] }, 'writing_not_measured'],
    [{ questions: { finished: false } }, 'questions_did_not_continue'],
  ]) assert.deepEqual(verdict({ ...good, ...change }), [code]);
});

test('a phase that ends within the time models have to stop proves nothing, in reading and in writing', async () => {
  const { summary, verdict } = await load();
  // One sample a second with two model servers alive all the time.
  const samples = from => Array.from({ length: 10 }, (_, i) => ({ at: from + i * 1000, free: 1, commit: 1, backend: 1, servers: 2 }));
  const quiet = from => Array.from({ length: 20 }, (_, i) => ({ at: from + i * 1000, free: 1, commit: 1, backend: 1, servers: 0 }));
  const base = { rows: 1, total: '1.00', job: { stage: 'done', ok: 1 }, stats: { flows: 1, amount_total: '1.00' }, questions: { finished: true }, before: 2 };
  const phases = (reading, writing) => [{ name: 'reading', from: 0, to: reading }, { name: 'writing', from: 100000, to: 100000 + writing }];
  assert.deepEqual(verdict({ ...base, lines: summary([...samples(0), ...quiet(100000)], phases(10000, 20000)) }), ['reading_not_measured']);
  assert.deepEqual(verdict({ ...base, lines: summary([...quiet(0), ...samples(100000)], phases(20000, 10000)) }), ['writing_not_measured']);
  assert.deepEqual(verdict({ ...base, lines: summary([...quiet(0), ...quiet(100000)], phases(20000, 20000)) }), []);
});

test('only a whole number of rows of 0 or more is taken', async () => {
  const { rowsAsked } = await load();
  assert.deepEqual([undefined, '0', '300000'].map(value => rowsAsked(value)), [0, 0, 300000]);
  for (const value of ['', ' ', 'abc', '-1', '1.5', '3e5', '300,000', '300000 ', '0300', 'NaN', 'Infinity', '2419201']) assert.throws(() => rowsAsked(value), /whole number/);
});

test('a table below 16 MiB or 100,000 rows is refused, because models may stay beside it', async () => {
  const { requireLarge, tableOf } = await load();
  assert.equal(requireLarge(300000), Buffer.byteLength(tableOf(300000).text));
  assert(requireLarge(300000) >= 16 * 2 ** 20);
  assert.throws(() => requireLarge(100000), /too small/); // Enough rows, 13.8 MiB.
  assert.throws(() => requireLarge(99999, 16 * 2 ** 20), /too small/);
  assert.throws(() => requireLarge(300000, 16 * 2 ** 20 - 1), /too small/);
  assert.throws(() => requireLarge(300000, null), /too small/);
  assert.equal(requireLarge(100000, 16 * 2 ** 20), 16 * 2 ** 20);
});
