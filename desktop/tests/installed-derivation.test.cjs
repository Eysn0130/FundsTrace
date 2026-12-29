'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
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
    marks, before: { flows: 5 }, after: { a: 'v2' }, tables: [], figures: { flows: 5 }, line: { samples: 9, samplesWithServers: 0 }, demand: 3 };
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
    [{ line: { samples: 0, samplesWithServers: 0 } }, 'not_measured'],
    [{ line: { samples: 9, samplesWithServers: 1 } }, 'models_during_derivation'],
    [{ demand: 0 }, 'no_question_asked_for_the_models'],
  ]) assert.deepEqual(verdictOf({ ...good, ...change }), [code]);
});

test('only 0 or a number of rows the test can hold is taken', async () => {
  const { oldRowsAsked } = await load();
  assert.equal(oldRowsAsked(undefined), 0);
  assert.equal(oldRowsAsked('1000000'), 1000000);
  for (const value of ['', '-1', '1e6', '20000', '3000000']) assert.throws(() => oldRowsAsked(value));
});
