import { expect, test } from 'vitest';
import { createImportWorkflow } from './import-workflow.mjs';

const revision = 'a'.repeat(32);
const preview = (importId, extra = {}) => ({
  case_id: '1', import_id: importId, filename: `${importId}.csv`, mode: 'B', mapping: { amount: 'SYN-金额' },
  self_accounts_in_file: [], automatic: true, stats: { ok: 1 }, table_summary: { profile: 'funds-trace-table-v69' },
  ready_evidence: { revision }, ...extra,
});
const suggestion = field => ({ position: `${revision.slice(0, 12)}:0:1:${field}`, field, column: field === 'counter_name' ? 3 : 2, admission: 'confirm_required', status: 'suggested', scope: { preview_revision: revision, member_path: 'table.csv', header_row: 1 } });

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
    expect(calls.repreviews).toEqual([{ mode: 'B', mapping: { amount: 'SYN-金额' }, ready_revision: revision, column_decisions: [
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

test.each(['direction', 'self_account', 'self_name', 'counter_account', 'counter_name'])(
  'never adopts an unconfirmed %s even when the response says auto', async field => {
    const { flow, calls } = harness({
      previews: { first: preview('first', { column_questions: 1 }) },
      answers: [{ pending: 0, decisions: [{ ...suggestion(field), admission: 'auto' }] }],
    });
    try {
      await flow.upload(() => [{ name: 'first', size: 1 }]);
      await until(() => calls.reads === 1);
      expect(flow.snapshot().items[0].columnDecisions[0].field).toBe(field);
      expect(calls.repreviews).toEqual([]);
      expect(calls.commits).toEqual([]);
    } finally { flow.dispose(); }
  });

test.each(['edit', 'repreview', 'remove', 'revoke', 'stop'])('an outstanding answer cannot write after %s', async action => {
  const scope = new AbortController();
  let resolveRead, writes = 0;
  const flow = createImportWorkflow({ target: { caseId: '1' }, signal: scope.signal,
    client: {
      preview: async () => preview('first', { column_questions: 1 }),
      repreview: async id => preview(id, { ready_evidence: { revision: 'b'.repeat(32) } }),
      columnDecisions: () => new Promise(resolve => { resolveRead = resolve; }),
      commit: async () => { writes++; },
    } });
  try {
    await flow.upload(() => [{ name: 'first' }]);
    await until(() => resolveRead);
    if (action === 'edit') flow.edit('1', { mapping: { direction: 'SYN-direction' } });
    if (action === 'repreview') await flow.repreview('1');
    if (action === 'remove') flow.remove('1');
    if (action === 'revoke') scope.abort();
    if (action === 'stop') flow.stop();
    resolveRead({ revision, pending: 0, decisions: [] });
    await Promise.resolve();
    expect(writes).toBe(0);
    const [item] = flow.snapshot().items;
    if (action === 'remove' || action === 'revoke') expect(item).toBeUndefined();
    if (action === 'repreview' || action === 'edit') expect(item.columnDecisions).toBeUndefined();
  } finally { flow.dispose(); }
});

test('a stale suggestion cannot be confirmed even when its envelope names the current revision', async () => {
  const stale = suggestion('self_name');
  stale.scope.preview_revision = 'b'.repeat(32);
  const { flow, calls } = harness({ previews: { first: preview('first', { column_questions: 1 }) },
    answers: [{ pending: 0, decisions: [stale] }] });
  try {
    await flow.upload(() => [{ name: 'first' }]);
    await until(() => calls.reads > 0);
    expect(flow.snapshot().items[0].columnError).toContain('不一致');
    await flow.confirmColumns('1', [stale.position]);
    expect(calls.repreviews).toEqual([]);
    expect(calls.commits).toEqual([]);
  } finally { flow.dispose(); }
});

test('reopens a completed import, prepares a replacement once, then commits only the replacement revision', async () => {
  const calls = [], ready = 'f'.repeat(32), offered = suggestion('direction');
  const previous = { ...preview('old'), surface: 'v1', stage: 'done', source_available: true,
    result: { ok: 0, source_id: 'old', batch_id: '9007199254740993', table_summary: { accepted: 0 } },
    request: { ready_revision: revision, mark_accounts: ['SYN-A'], self_accounts: ['SYN-B'] } };
  const flow = createImportWorkflow({ target: { caseId: '1' }, signal: new AbortController().signal, resume: previous,
    client: {
      columnDecisions: async (id, rev) => { calls.push(['read', id, rev]); return { revision, decisions: [offered] }; },
      previewLateColumns: async (id, body) => {
        calls.push(['preview', id, body]);
        return { import_id: 'new', committed: false, changed: ['rows_changed'],
          preview: preview('new', { ready_evidence: { revision: ready }, automatic: false }) };
      },
      commit: async (id, body) => { calls.push(['commit', id, body]); return { case_id: '1', import_id: id }; },
      job: async id => ({ case_id: '1', import_id: id, stage: 'done', result: { ok: 1 } }),
    } });
  try {
    await flow.start();
    await until(() => calls.length > 0);
    await Promise.all([flow.confirmColumns('1', [offered.position]), flow.confirmColumns('1', [offered.position])]);
    expect(calls).toEqual([['read', 'old', revision], ['preview', 'old', { ready_revision: revision, preview_only: true,
      column_decisions: [{ receipt_id: offered.position, confirmed_by_user: true }] }]]);
    expect(flow.snapshot().items[0]).toMatchObject({ phase: 'ready', importId: 'new',
      replacement: { batchId: '9007199254740993', rowsChanged: true } });
    await flow.commit('1');
    expect(calls[2]).toEqual(['commit', 'new', { mode: 'B', mapping: { amount: 'SYN-金额' }, ready_revision: ready,
      mark_accounts: ['SYN-A'], self_accounts: ['SYN-B'] }]);
  } finally { flow.dispose(); }
});

test.each([true, false])('a reopened replacement checks the original batch before preview (current: %s)', async current => {
  const calls = [];
  const flow = createImportWorkflow({ target: { caseId: '1' }, signal: new AbortController().signal,
    resume: { ...preview('new'), surface: 'v1', stage: 'ready', replaces_source_id: 'old', source_available: true,
      request: { ready_revision: revision, mode: 'B', mapping: {} } },
    client: {
      imports: async (_signal, id) => ({ case_id: '1', items: [{ case_id: '1', import_id: id, request: { mark_accounts: [] },
        result: { source_id: 'old', batch_id: '11', table_summary: { accepted: 5 } } }] }),
      importSourceMetadata: async id => ({ case_id: '1', source_id: id, active_batch_id: current ? '11' : '12' }),
      repreview: async (id, body) => { calls.push([id, body]); return preview(id, { ready_evidence: { revision: 'c'.repeat(32) } }); },
    } });
  try {
    await flow.start();
    if (current) {
      expect(calls).toEqual([['new', { mode: 'B', mapping: {}, ready_revision: revision }]]);
      expect(flow.snapshot().items[0]).toMatchObject({ phase: 'ready', replacement: { batchId: '11', rowsChanged: true } });
    } else {
      expect(calls).toEqual([]);
      expect(flow.snapshot().items[0].error).toContain('原批次已变化');
    }
  } finally { flow.dispose(); }
});

test('a remembered suggestion arriving before the plan does not hide a subsequent answer', async () => {
  const remembered = { ...suggestion('self_name'), basis: 'remembered_confirmation' };
  const next = suggestion('counter_name');
  const { flow, calls } = harness({ previews: { first: preview('first', { column_questions: 2 }) },
    answers: [{ questions: [], pending: 0, decisions: [remembered] },
      { questions: [{ position: next.position, state: 'decided' }], pending: 0, decisions: [remembered, next] }] });
  try {
    await flow.upload(() => [{ name: 'first' }]);
    await until(() => calls.reads >= 2);
    expect(flow.snapshot().items[0].columnDecisions).toEqual([remembered, next]);
    expect(calls.commits).toEqual([]);
  } finally { flow.dispose(); }
});

test('a query name awaiting evidence never holds up an otherwise complete import', async () => {
  const pending = { field: 'self_name', reason_code: 'query_name_unverified', manual_choice: true,
    cells: [{ row: 1, column: 1, value: '姓名(查询条件)' }] };
  const { flow, calls } = harness({ previews: { first: preview('first', { table_summary: {
    documents: [{ member_path: 'table.csv', header_row: 1, header_rows: [1], pending_mapping: [pending] }] } }) }, answers: [] });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }]);
    expect(calls).toEqual({ commits: ['first'], reads: 0, repreviews: [] });
    expect(flow.snapshot().items[0].mapping).toEqual({ amount: 'SYN-金额' });
  } finally { flow.dispose(); }
});

test('manual review reopens with a fresh revision but never submits the old or new batch automatically', async () => {
  const calls = [];
  const previous = { ...preview('old'), surface: 'v1', stage: 'done', source_available: true,
    result: { ok: 1, source_id: 'old', batch_id: '42', table_summary: { accepted: 1 } },
    request: { ready_revision: revision, mark_accounts: [], self_accounts: [] } };
  const flow = createImportWorkflow({ target: { caseId: '1' }, signal: new AbortController().signal, resume: previous,
    client: {
      previewLateColumns: async (id, body) => {
        calls.push([id, body]);
        return { import_id: 'review', committed: false, changed: [],
          preview: preview('review', { automatic: false, ready_evidence: { revision: 'b'.repeat(32) } }) };
      },
      commit: async () => { throw new Error('no automatic commit'); },
    } });
  try {
    await flow.start();
    await Promise.all([flow.reviewMapping('1'), flow.reviewMapping('1')]);
    expect(calls).toEqual([['old', { ready_revision: revision, manual_review: true, preview_only: true }]]);
    expect(flow.snapshot().items[0]).toMatchObject({ phase: 'ready', importId: 'review', replacement: { batchId: '42' } });
  } finally { flow.dispose(); }
});
