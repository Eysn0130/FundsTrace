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
    { name: 'reading', seconds: 40, samples: 3, leastFreeMiB: 500, leastCommitMiB: 300, mostBackendMiB: 90, mostServers: 2, withServersAfterStop: 1 },
    { name: 'writing', seconds: 10, samples: 0, leastFreeMiB: null, leastCommitMiB: null, mostBackendMiB: null, mostServers: null, withServersAfterStop: 0 }]);
});

test('the verdict names each broken promise and passes only a complete, measured import', async () => {
  const { verdict } = await load();
  const line = (name, more = {}) => ({ name, samples: 9, withServersAfterStop: 0, ...more });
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
    [{ lines: [line('reading'), line('writing', { samples: 0 })] }, 'writing_not_measured'],
    [{ questions: { finished: false } }, 'questions_did_not_continue'],
  ]) assert.deepEqual(verdict({ ...good, ...change }), [code]);
});
