import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

// The answer buttons of a traced step (static/app.js), with a synthetic answer. No server or browser.
const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const start = app.indexOf('function traceAnswerMarkup('), end = app.indexOf('async function submitTraceAnswer(', start);
assert.ok(start >= 0 && end > start);
const context = vm.createContext({ esc: String, fmtCount: String });
vm.runInContext(app.slice(start, end), context);
const shown = (...args) => context.traceAnswerMarkup(...args).replace(/<button[^>]*data-trace-answer="(\w+)"[^>]*>/g, '[$1:').replace(/<\/button>/g, ']').replace(/<[^>]+>/g, '');

test('an open step offers each candidate and that none shows it', () => {
  assert.equal(shown({ open: true }, 'target', ['1', '2']), '[chosen:认定为去向]');
  assert.equal(shown({ open: true }, 'target'), '[unknown:认定去向不明]');
  assert.equal(shown({ open: true }, 'source', ['1']), '[chosen:认定为来源]');
  // An answer whose record was withdrawn asks again, and can still be taken back.
  assert.equal(shown({ open: true, mark: 'dormant:7' }, 'target'), '[unknown:认定去向不明][open:撤回认定]');
  assert.match(context.traceAnswerMarkup({ open: true, mark: 'dormant:7' }, 'target'), /data-trace-mark="dormant:7"/);
});

test('an answered step says what was answered, takes it back and lets another be chosen', () => {
  const answer = { open: false, row_ids: ['1', '2'] };
  assert.equal(shown(answer, 'target'), '已认定 2 笔去向[open:撤回认定]');
  assert.equal(shown(answer, 'target', ['2', '1']), '已认定为去向');
  assert.equal(shown(answer, 'target', ['1']), '已认定为去向');
  assert.equal(shown(answer, 'target', ['3']), '[chosen:认定为去向]');
  assert.match(context.traceAnswerMarkup(answer, 'target', ['3']), /data-ids="1,2,3"/);
  assert.equal(shown({ open: false, row_ids: [] }, 'target'), '已认定去向不明[open:撤回认定]');
});

test('a step whose other party was judged says so, names no record as chosen, and can be taken back', () => {
  const answer = { open: false, party: true, mark: 'judged:1,2' };
  assert.equal(shown(answer, 'target'), '对方按原件判断[open:撤回认定]');
  assert.equal(shown(answer, 'target', ['1']), '');
});

test('a step that asks nothing has no buttons', () => {
  assert.equal(shown(undefined, 'target'), '');
  assert.equal(shown(undefined, 'target', ['1']), '');
});
