import { expect, test } from 'vitest';
import { createImportWorkflow } from './import-workflow.mjs';

const revision = 'a'.repeat(32);
const preview = (importId, extra = {}) => ({
  case_id: '1', import_id: importId, filename: `${importId}.csv`, mode: 'B', mapping: { amount: 'SYN-金额' },
  self_accounts_in_file: [], automatic: true, stats: { ok: 1 }, table_summary: { profile: 'funds-trace-table-v69' },
  ready_evidence: { revision }, ...extra,
});
const suggestion = field => ({ position: `${revision.slice(0, 12)}:0:1:${field}`, field, column: 2, admission: 'confirm_required' });

function harness({ answers, previews, wait }) {
  const calls = { commits: [], repreviews: [], reads: 0 };
  const flow = createImportWorkflow({
    target: { caseId: '1', name: 'SYN' }, signal: new AbortController().signal, columnWaitMs: wait,
    client: {
      preview: async file => previews[file.name],
      repreview: async (importId, body) => { calls.repreviews.push(body); return preview(importId, { automatic: false }); },
      commit: async (importId, body) => { calls.commits.push(importId); return { case_id: '1', import_id: importId, started: true }; },
      job: async importId => ({ case_id: '1', import_id: importId, stage: 'done', result: { ok: 1 } }),
      columnDecisions: async () => ({ revision, ...answers[Math.min(calls.reads++, answers.length - 1)] }),
    },
  });
  return { flow, calls };
}
const until = async test => { for (let i = 0; i < 200 && !test(); i++) await new Promise(resolve => setTimeout(resolve, 20)); };

test('an automatic file with open columns waits for the answers; with nothing to confirm it goes in by itself', async () => {
  const { flow, calls } = harness({
    previews: { first: preview('first', { column_questions: 2 }), second: preview('second') },
    answers: [{ pending: 2, decisions: [] }, { pending: 1, decisions: [] }, { pending: 0, decisions: [] }],
  });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }, { name: 'second', size: 1 }]);
    // The file behind it was not held up.
    expect(calls.commits[0]).toBe('second');
    await until(() => calls.commits.length === 2);
    expect(calls.commits).toEqual(['second', 'first']);
    expect(flow.snapshot().items.map(item => item.phase)).toEqual(['done', 'done']);
  } finally { flow.dispose(); }
});

test('suggestions stay for the user: confirming all sends their receipts in one repreview and nothing is submitted', async () => {
  const { flow, calls } = harness({
    previews: { first: preview('first', { column_questions: 2 }) },
    answers: [{ pending: 1, decisions: [suggestion('self_account')] },
              { pending: 0, decisions: [suggestion('self_account'), suggestion('counter_name')] }],
  });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }]);
    await until(() => flow.snapshot().items[0].columnsPending === 0);
    const [item] = flow.snapshot().items;
    expect(item.phase).toBe('ready');
    expect(item.autoHeld).toBe(false);
    expect(item.columnDecisions.map(decision => decision.field)).toEqual(['self_account', 'counter_name']);
    expect(calls.commits).toEqual([]);
    await flow.confirmColumns('1', [`${revision.slice(0, 12)}:0:1:self_account`, `${revision.slice(0, 12)}:0:1:counter_name`]);
    expect(calls.repreviews).toEqual([{ mode: 'B', mapping: { amount: 'SYN-金额' }, column_decisions: [
      { receipt_id: `${revision.slice(0, 12)}:0:1:self_account`, confirmed_by_user: true },
      { receipt_id: `${revision.slice(0, 12)}:0:1:counter_name`, confirmed_by_user: true }] }]);
    expect(flow.snapshot().items[0].columnDecisions).toBeUndefined();
    expect(calls.commits).toEqual([]);
    await flow.commit('1');
    expect(calls.commits).toEqual(['first']);
  } finally { flow.dispose(); }
});

test('past the wait the rules\' result goes in and an answer that comes later is still shown', async () => {
  const { flow, calls } = harness({
    wait: 0, previews: { first: preview('first', { column_questions: 1 }) },
    answers: [{ pending: 1, decisions: [] }, { pending: 1, decisions: [] }, { pending: 0, decisions: [suggestion('direction')] }],
  });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }]);
    await until(() => flow.snapshot().items[0].columnDecisions?.length === 1);
    expect(calls.commits).toEqual(['first']);
    expect(flow.snapshot().items[0].phase).toBe('done');
    expect(flow.snapshot().items[0].columnDecisions[0].field).toBe('direction');
  } finally { flow.dispose(); }
});

test('the user may import at once while the answers are awaited; it is submitted once', async () => {
  const { flow, calls } = harness({
    previews: { first: preview('first', { column_questions: 1 }) }, answers: [{ pending: 1, decisions: [] }, { pending: 0, decisions: [] }],
  });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }]);
    expect(flow.snapshot().items[0].autoHeld).toBe(true);
    await flow.commit('1');
    await until(() => calls.reads >= 2);
    expect(calls.commits).toEqual(['first']);
  } finally { flow.dispose(); }
});

test('a preview that asks nothing, or a host without the answers, is submitted at once as before', async () => {
  const { flow, calls } = harness({ previews: { first: preview('first') }, answers: [{ pending: 0, decisions: [] }] });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }]);
    expect(calls.commits).toEqual(['first']);
    expect(calls.reads).toBe(0);
  } finally { flow.dispose(); }
});

test('columns all three models chose alike are read in at once, and the file then waits for the user', async () => {
  const auto = { ...suggestion('self_account'), admission: 'auto' };
  const { flow, calls } = harness({
    previews: { first: preview('first', { column_questions: 1 }) }, answers: [{ pending: 0, decisions: [auto] }],
  });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }]);
    await until(() => calls.repreviews.length === 1);
    expect(calls.repreviews).toEqual([{ mode: 'B', mapping: { amount: 'SYN-金额' },
      column_decisions: [{ receipt_id: `${revision.slice(0, 12)}:0:1:self_account` }] }]);
    await new Promise(resolve => setTimeout(resolve, 400));
    expect(calls.commits).toEqual([]);
    expect(flow.snapshot().items[0].phase).toBe('ready');
  } finally { flow.dispose(); }
});

test('with a suggestion to confirm beside an adopted column, the held upload waits for the user', async () => {
  const auto = { ...suggestion('self_account'), admission: 'auto' };
  const { flow, calls } = harness({
    previews: { first: preview('first', { column_questions: 2 }) }, answers: [{ pending: 0, decisions: [auto, suggestion('counter_name')] }],
  });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }]);
    await until(() => calls.repreviews.length === 1);
    await new Promise(resolve => setTimeout(resolve, 400));
    expect(calls.commits).toEqual([]);
    expect(flow.snapshot().items[0].phase).toBe('ready');
  } finally { flow.dispose(); }
});
