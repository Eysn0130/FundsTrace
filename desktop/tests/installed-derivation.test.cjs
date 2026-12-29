'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { spawnSync } = require('node:child_process');

const load = () => import('../harness/tests/installed-derivation.mjs');

test('the books state every transfer twice, keep their balances and are partly exported again', async () => {
  const { booksOf } = await load();
  const made = booksOf(5000, 12), rows = file => file.text.trimEnd().split('\n').slice(1).map(line => line.split(','));
  assert.equal(made.files.length, 16);
  assert.equal(made.files.reduce((sum, file) => sum + file.rows, 0), made.rows);
  assert.ok(made.rows >= 5000 && made.rows < 5004);
  const books = made.files.slice(0, 12).map(rows), cents = text => BigInt(text.replace('.', ''));
  for (const book of books) for (let i = 1; i < book.length; i++) {
    assert.ok(book[i][0] > book[i - 1][0]);
    assert.equal(cents(book[i][7]) - cents(book[i - 1][7]), cents(book[i][6]) * (book[i][5] === '贷' ? 1n : -1n));
  }
  assert.equal(books.flat().length, made.events + made.inside);
  // A balance below zero is written like any other, one with less than a unit too.
  assert.ok(made.files.flatMap(rows).every(row => /^-?\d+\.\d\d$/.test(row[7])));
  assert.ok(books.flat().filter(row => row[7].startsWith('-')).length > made.rows / 10);
  assert.equal(made.transfers.length, made.inside);
  const posted = new Map(books.flat().map(row => [row[8], row]));
  assert.ok(made.transfers.every(([out, into]) => posted.get(out)[3] === posted.get(into)[1] && posted.get(out)[6] === posted.get(into)[6]));
  const own = books.flat().filter(row => row[3].startsWith('62300000000001'));
  assert.equal(own.length, 2 * made.inside);
  assert.ok(own.every(row => row[1] !== row[3] && row[10] === '本人转账'));
  // The second export states the same postings under the card number.
  assert.deepEqual(rows(made.files[12]).map(row => row.slice(2)), books[0].map(row => row.slice(2, 10)));
});

test('the archive opens with its files unchanged', async t => {
  const { booksOf, zipOf } = await load();
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-old-case-'));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  const { files } = booksOf(300, 12), file = path.join(folder, 'books.zip');
  fs.writeFileSync(file, zipOf(files));
  const python = process.platform === 'win32' ? 'python' : 'python3';
  const read = spawnSync(python, ['-c', 'import json,sys,zipfile;z=zipfile.ZipFile(sys.argv[1]);assert z.testzip() is None;sys.stdout.buffer.write(json.dumps({i.filename:z.read(i).decode("utf-8") for i in z.infolist()}).encode())', file]);
  assert.equal(read.status, 0, String(read.stderr));
  assert.deepEqual(JSON.parse(read.stdout), Object.fromEntries(files.map(({ name, text }) => [name, text])));
});

test('the samples give the peaks of a phase and tell work from rest', async () => {
  const { samplesOf, summaryOf, idle } = await load();
  const samples = samplesOf('noise\r\n1000,900,800,5,70,75,60,10,0\r\n50000,500,400,9,90,120,99,55,1\r\n111000,600,300,7,80,120,99,56,0\r\n1,2,3\r\n');
  assert.equal(samples.length, 3);
  assert.deepEqual(summaryOf(samples, { name: 'derivation', from: 0, to: 60000 }), { name: 'derivation', seconds: 60, samples: 2, leastFreeMiB: 500,
    leastCommitMiB: 400, mostPageFileMiB: 9, mostPrivateMiB: 120, mostMemoryMiB: 99, samplesWithServers: 1 });
  assert.equal(idle(samples, 60, 60000), false);
  assert.equal(idle(samples, 62, 111000), true);
  assert.equal(idle(samples, 60, 40000), false);
});

test('the verdict names each broken promise', async () => {
  const { verdictOf } = await load();
  const marks = { a: 'v2' }, good = { job: { stage: 'done', ok: 5 }, rows: 5, waited: true, cutWaiting: true, cutMarks: { a: 'earlier' }, cutTables: [],
    marks, before: { flows: 5 }, after: { a: 'v2' }, tables: [], figures: { flows: 5 }, line: { samples: 9, samplesWithServers: 0 }, demand: 3, reason: null,
    reads: { figures: { answers: 2, first: 3, longest: 29, failed: 0, caseWaits: 0, waiting: null }, records: { answers: 3, first: 0, longest: 0, failed: 0, caseWaits: 3, waiting: null } },
    rest: { records: { answers: 1, failed: 0, caseWaits: 0 } }, writes: [{ name: '101', during: true, seconds: 1, status: 200, waits: '', stands: true },
      { name: '102', during: true, seconds: 1, status: 409, waits: '{"detail":"后台正在核对本案流水，请稍后再试。"}', repeated: 200, stands: true }], shown: { earlier: 8, before: true, after: true }, compared: 300,
    fresh: { figures: { seconds: 4, failed: 0 }, filtered: { seconds: 320, failed: 0 } },
    counted: { events: 3, shown: 5, missing: 0, twice: 2, open: 2, unasked: 0, asked: 0 } };
  assert.deepEqual(verdictOf(good), []);
  for (const [change, code] of [
    [{ job: { stage: 'done', ok: 4 } }, 'import'],
    [{ waited: false }, 'the_case_did_not_wait'],
    [{ cutWaiting: false }, 'closed_too_late'],
    [{ cutMarks: { a: 'v2' } }, 'closed_but_marked_as_derived'],
    [{ cutTables: ['flows'] }, 'closed_and_changed:flows'],
    [{ after: { a: 'earlier' } }, 'not_derived'],
    [{ tables: ['mirror_pairs'] }, 'tables_differ:mirror_pairs'],
    [{ figures: { flows: 4 } }, 'figures_differ'],
    ...[[{ missing: 1 }, 'payments_missing'], [{ open: 1, unasked: 1 }, 'counted_twice_unasked'], [{ asked: 1 }, 'counted_twice_unasked'],
      [{ events: 4 }, 'payments_not_counted'], [{ shown: 6 }, 'payments_not_counted']].map(([change, code]) => [{ counted: { ...good.counted, ...change } }, code]),
    [{ line: { samples: 0, samplesWithServers: 0 } }, 'not_measured'],
    [{ line: { samples: 9, samplesWithServers: 1 } }, 'models_during_derivation'],
    [{ reason: 'memory' }, 'derivation_memory'],
    [{ reads: { figures: { answers: 2, longest: 31, failed: 0, waiting: null } } }, 'reads_waited:figures'],
    [{ reads: { a: { answers: 0, longest: null, failed: 0, waiting: 700 }, b: { answers: 1, longest: 1, failed: 0, waiting: 121 } } }, 'reads_waited:a+b'],
    [{ reads: { records: { answers: 1, longest: 1, failed: 1, waiting: null } } }, 'reads_without_answer:records'],
    [{ reads: { records: { answers: 0, longest: null, failed: 0, waiting: null } } }, 'reads_without_answer:records'],
    [{ reads: { sources: { answers: 1, longest: 1, failed: 0, caseWaits: 1, waiting: null } } }, 'reads_refused:sources'],
    [{ rest: { records: { answers: 1, failed: 0, caseWaits: 1 } } }, 'reads_at_rest'],
    [{ writes: [] }, 'writes:'],
    ...[{ seconds: 11 }, { during: false }, { stands: false }, { status: 500 }, { status: 409 }, { status: 409, repeated: 200 }, { status: 409, waits: '后台正在核对', repeated: 409 }]
      .map(change => [{ writes: [{ ...good.writes[0], ...change }] }, 'writes:101']),
    [{ shown: { earlier: 5, before: true, after: true } }, 'earlier_figures_not_seen'],
    [{ shown: { earlier: null, before: true, after: true } }, 'earlier_figures_not_seen'],
    [{ shown: { earlier: 8, before: false, after: true } }, 'page_without_earlier_figures'],
    [{ shown: { earlier: 8, before: true, after: false } }, 'page_without_new_figures'],
    [{ fresh: { figures: { seconds: 181, failed: 0 }, canvas: { seconds: null, failed: 0 }, filtered: { seconds: 331, failed: 0 } } }, 'earlier_state_after_the_derivation:figures+canvas+filtered'],
    [{ fresh: { transactions: { seconds: 4, failed: 1 } } }, 'earlier_state_after_the_derivation:transactions'],
    [{ demand: 0 }, 'no_question_asked_for_the_models'],
  ]) assert.deepEqual(verdictOf({ ...good, ...change }), [code]);
});

test('the reads of a page go on by themselves, and one that waits holds no other back', async () => {
  const { askReads, readsOf } = await load();
  const held = [], target = {}, asked = [], context = vm.createContext({ setTimeout, Date, target,
    fetch: url => { asked.push(url); if (url === '/h') { const at = asked.filter(one => one === '/h').length, waits = at === 2 || at === 3 || at === 5;
        return Promise.resolve({ status: waits ? 409 : 200, headers: new Map(waits ? [['X-FundsTrace-Case', 'waits']] : []), text: async () => '' }); } return url === '/a' ? new Promise(resolve => held.push(resolve)) : Promise.resolve({
      status: { '/d': 500, '/e': 409, '/f': 409 }[url] || 200, headers: new Map(url === '/e' ? [['X-FundsTrace-Case', 'waits']] : []),
      text: async () => url === '/g' ? '{"flows":7}' : url === '/f' ? '{"error":{"code":"other"}}' : '' }); } });
  // Its source is sent into the page: it must run with nothing around it.
  vm.runInContext(`(${askReads.toString()})(target,{a:'/a',b:'/b',figures:'/g',d:'/d',e:'/e',f:'/f',filtered:'/h'},40,5)`, context);
  await new Promise(resolve => setTimeout(resolve, 80));
  const found = readsOf(target.ftReads.reads, Date.now() + 200000);
  target.ftReads.over = true;
  assert.equal(asked.filter(url => url === '/a').length, 1);
  assert.ok(found.a.answers === 0 && found.a.waiting >= 200 && found.a.longest === null);
  for (const name of ['b', 'figures', 'e']) assert.ok(found[name].answers > 1 && found[name].failed === 0, name);
  assert.equal(target.ftReads.reads.figures.flows, 7);
  assert.ok(found.filtered.answers > found.b.answers && found.filtered.rounds === 2 && found.filtered.caseWaits === 3 && found.filtered.failed === 0);
  assert.ok(found.e.caseWaits === found.e.answers && found.b.caseWaits === 0 && found.f.caseWaits === 0 && found.f.failed === found.f.answers);
  assert.ok(found.d.failed === found.d.answers && found.d.answers > 1);
});

test('the new state of each page is noted when it first shows, and refusals are counted until then', async () => {
  const { askNew } = await load();
  const target = {}, turns = {}, context = vm.createContext({ setTimeout, Date, target, fetch: async url => {
    const turn = turns[url] = (turns[url] || 0) + 1, reply = (status, body, waits) => ({ status, headers: new Map(waits ? [['X-FundsTrace-Case', 'waits']] : []), text: async () => body, json: async () => JSON.parse(body) });
    if (url === '/now') return reply(200, '{"analysis_revision":"new"}');
    if (url === '/a') return reply(200, JSON.stringify({ analysis_revision: turn < 2 ? 'old' : 'new', flows: turn < 3 ? 8 : 5 }));
    if (url === '/b') return turn < 4 ? reply(409, '', true) : reply(200, '{"analysis_revision":"new","total":3}');
    if (url === '/c') return reply(200, JSON.stringify({ analysis_revision: turn < 2 ? 'old' : 'new' }));
    return reply(500, '');
  } });
  vm.runInContext(`(${askNew.toString()})(target,{a:{url:'/a',field:'flows',value:5},b:{url:'/b',field:'total',value:3},c:{url:'/c'},d:{url:'/d',field:'total',value:1}},'/now',3)`, context);
  await new Promise(resolve => setTimeout(resolve, 120));
  const { a, b, c, d } = target.ftNew;
  assert.ok(a.at && b.at && c.at && d.at === null && d.failed > 1);
  assert.deepEqual([turns['/a'], turns['/b'], turns['/c'], a.refused, b.refused], [3, 4, 2, 0, 3]);
  d.at = 1;
});

test('only 0 or a number of rows the test can hold is taken', async () => {
  const { oldRowsAsked } = await load();
  assert.equal(oldRowsAsked(undefined), 0);
  assert.equal(oldRowsAsked('1000000'), 1000000);
  assert.equal(oldRowsAsked('400000'), 400000);
  for (const value of ['', '-1', '1e6', '99999', '3000000']) assert.throws(() => oldRowsAsked(value));
});
