import { describe, expect, test, vi } from 'vitest';
import { api } from '../lib/api';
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

test('values left out while the import ran are read once it is done, also after every attempt before failed', async () => {
  let stage = 'importing', reads = 0;
  const offered = suggestion('direction');
  const flow = createImportWorkflow({
    target: { caseId: '1', name: 'SYN' }, signal: new AbortController().signal, columnWaitMs: 0, valueRetryMs: 0,
    client: {
      preview: async () => preview('first', { column_questions: 1 }),
      commit: async importId => ({ case_id: '1', import_id: importId, started: true }),
      job: async importId => ({ case_id: '1', import_id: importId, stage, result: stage === 'done' ? { ok: 1 } : null }),
      columnDecisions: async () => ({ revision, pending: 0, decisions: [offered] }),
      columnValues: async () => { reads++; return { revision, columns: stage === 'done'
        ? [{ position: offered.position, values: [{ source_row: 2, value: 'SYN', excerpt: false }] }] : [] }; },
    },
  });
  try {
    const running = flow.upload(() => [{ name: 'first', size: 1 }]);
    await until(() => reads === 10);
    await new Promise(resolve => setTimeout(resolve, 100));
    expect(reads).toBe(10);
    void flow.commit('1');
    await new Promise(resolve => setTimeout(resolve, 100));
    stage = 'done';
    await until(() => flow.snapshot().items[0].columnValues);
    expect(flow.snapshot().items[0].columnValues[offered.position][0].value).toBe('SYN');
    expect(reads).toBe(11);
    await running;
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
      job: async id => id === 'old' ? previous : ({ case_id: '1', import_id: id, stage: 'done', result: { ok: 1 } }),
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
      job: async () => previous,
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

test.each(['parsing','importing','done'])('reopens %s through completion before the column plan is published', async stage => {
  const result = { ok: 0, source_id: 'old', batch_id: '45', table_summary: { accepted: 0 } };
  const done = { ...preview('old'), surface: 'v1', stage: 'done', source_available: true, result, request: { ready_revision: revision } };
  const resume = stage === 'done' ? done : { ...done, stage, result: null, request: {} };
  const offered = suggestion('direction'), reads = [], writes = [];
  const flow = createImportWorkflow({ target: { caseId: '1' }, signal: new AbortController().signal, resume,
    client: {
      job: async () => done, imports: async () => ({ case_id: '1', items: [done] }),
      columnDecisions: async (id, rev) => {
        reads.push([id, rev]);
        return { revision, pending: 0, planned: reads.length > 1, questions: [], decisions: reads.length > 1 ? [offered] : [] };
      },
      previewLateColumns: (...args) => writes.push(args), commit: (...args) => writes.push(args),
    } });
  try {
    await flow.start();
    await until(() => reads.length === 2);
    expect(reads).toEqual([['old', revision], ['old', revision]]);
    expect(flow.snapshot().items[0].columnDecisions).toEqual([offered]);
    expect(writes).toEqual([]);
  } finally { flow.dispose(); }
});

test.each(['wrong case', 'different batch', 'different revision', 'withdrawn', 'revoked'])('rejects stale progress history on %s', async cause => {
  const scope = new AbortController(), reads = [];
  const resume = { ...preview('old'), surface: 'v1', stage: 'parsing',
    request: cause === 'different revision' ? { ready_revision: 'b'.repeat(32) } : {} };
  const result = { ok: 0, source_id: 'old', batch_id: '45', table_summary: { accepted: 0 } };
  const done = { ...resume, stage: 'done', source_available: true, request: { ready_revision: revision }, result };
  const flow = createImportWorkflow({ target: { caseId: '1' }, signal: scope.signal, resume,
    client: {
      job: async () => ({ ...done, withdrawn: cause === 'withdrawn' }),
      imports: async () => {
        if (cause === 'revoked') scope.abort();
        return { case_id: cause === 'wrong case' ? '2' : '1',
          items: [cause === 'different batch' ? { ...done, result: { ...result, batch_id: '46' } } : done] };
      },
      columnDecisions: async () => { reads.push(1); return { revision, planned: true, decisions: [suggestion('direction')] }; },
    } });
  try {
    await flow.start();
    await new Promise(resolve => setTimeout(resolve, 350));
    expect(reads).toEqual([]);
    expect(flow.snapshot().items[0]?.columnDecisions).toBeUndefined();
    if (cause === 'wrong case' || cause === 'different batch' || cause === 'different revision') {
      expect(flow.snapshot().items[0].columnError).toContain('回执已变化');
    }
  } finally { flow.dispose(); }
});

test('first upload at the wait limit follows the unfinished plan without another commit', async () => {
  const offered = suggestion('direction');
  const { flow, calls } = harness({ wait: 0, previews: { first: preview('first', { column_questions: 1 }) },
    answers: [{ planned: false, pending: 0, questions: [], decisions: [] },
      { planned: true, pending: 0, questions: [{ position: offered.position, state: 'decided' }], decisions: [offered] }] });
  try {
    await flow.upload(() => [{ name: 'first' }]);
    await until(() => calls.reads >= 2);
    expect(calls.commits).toEqual(['first']);
    expect(flow.snapshot().items[0]).toMatchObject({ phase: 'done', columnDecisions: [offered] });
    expect(calls.repreviews).toEqual([]);
    expect(calls.reads).toBe(2);
  } finally { flow.dispose(); }
});

test('continued ready history always uses the displayed revision including on retry', async () => {
  const requests = [];
  const resume = { ...preview('old'), surface: 'v1', stage: 'ready', source_available: true,
    request: { mode: 'B', mapping: {}, ready_revision: revision } };
  const flow = createImportWorkflow({ target: { caseId: '1' }, signal: new AbortController().signal, resume,
    client: { repreview: async (id, body) => { requests.push(body.ready_revision); throw new Error('synthetic'); } } });
  try {
    await flow.start();
    await flow.repreview('1');
    expect(requests).toEqual([revision, revision]);
  } finally { flow.dispose(); }
});

test('the historical receipt does not authorize review before the job reports withdrawal', async () => {
  const job = Promise.withResolvers(), calls = [];
  const resume = { ...preview('old'), surface: 'v1', stage: 'done', source_available: true,
    result: { ok: 1, source_id: 'old', batch_id: '42', table_summary: { accepted: 1 } },
    request: { ready_revision: revision } };
  const flow = createImportWorkflow({ target: { caseId: '1' }, signal: new AbortController().signal, resume,
    client: { job: () => job.promise, previewLateColumns: async () => { calls.push('preview'); throw new Error('withdrawn'); } } });
  try {
    const started = flow.start();
    await flow.reviewMapping('1');
    job.resolve({ ...resume, withdrawn: true });
    await started;
    await flow.reviewMapping('1');
    expect(calls).toEqual([]);
    expect(flow.snapshot().items[0].job.withdrawn).toBe(true);
  } finally { flow.dispose(); }
});

test.each([['preview'], ['commit'], ['poll'], ['poll', 'source_changed'], ['poll', 'source_missing']])(
  'a definite source conflict during %s (%s) retires the old controls', async (step, reason = 'ready_evidence_stale') => {
  const resume = { ...preview('old'), surface: 'v1', stage: 'ready', source_available: true, replaces_source_id: 'original',
    request: { ready_revision: revision, mode: 'B', mapping: {} } };
  const calls = [];
  const conflict = code => { throw Object.assign(new Error('synthetic'), { code, status: 409 }); };
  const flow = createImportWorkflow({ target: { caseId: '1' }, signal: new AbortController().signal, resume,
    client: {
      imports: async () => ({ case_id: '1', items: [{ case_id: '1', import_id: 'original', result: {
        source_id: 'original', batch_id: '42', table_summary: { accepted: 1 } } }] }),
      repreview: async id => {
        calls.push('preview');
        if (step === 'preview') conflict('ready_evidence_stale');
        return preview(id, { column_questions: step === 'poll' ? 1 : 0 });
      },
      columnDecisions: async () => { calls.push('poll'); conflict(reason); },
      commit: async () => { calls.push('commit'); conflict('reread_source_changed'); },
    } });
  try {
    await flow.start();
    if (step === 'commit') await flow.commit('1');
    if (step === 'poll') await until(() => calls.includes('poll'));
    expect(flow.snapshot().items[0]).toMatchObject({ phase: 'failed', preview: null, dirty: false });
    await flow.repreview('1');
    await flow.commit('1');
    expect(calls).toEqual(step === 'preview' ? ['preview'] : ['preview', step]);
  } finally { flow.dispose(); }
});

test.each(['missing', 'empty', 'undecided'])('after the original deadline the %s plan terminates read-only', async kind => {
  vi.useFakeTimers();
  const early = { planned: false, pending: 0, questions: [], decisions: [] };
  const pending = { position: 'p', column: 3, state: 'undecided', reason: 'investigation_unserved' };
  const { flow, calls } = harness({ previews: { first: preview('first', { column_questions: 1 }) },
    answers: [early, kind === 'missing' ? early : { ...early, planned: true, questions: kind === 'empty' ? [] : [pending] }],
    wait: 0 });
  try {
    await flow.upload(() => [{ name: 'first' }]);
    await vi.advanceTimersByTimeAsync(300);
    expect(calls.commits).toEqual(['first']);
    expect(flow.snapshot().items[0].columnsPending).toBe(1);
    await vi.advanceTimersByTimeAsync(31000);
    const [done] = flow.snapshot().items;
    expect(done.phase).toBe('done');
    expect(done.columnsPending).toBe(0);
    expect(done.columnQuestions).toEqual(kind === 'undecided' ? [pending] : []);
    expect(!!done.columnError).toBe(kind === 'missing');
    const reads = calls.reads;
    await vi.advanceTimersByTimeAsync(1000);
    expect(calls.reads).toBe(reads);
    expect(calls.commits).toEqual(['first']);
    expect(calls.repreviews).toEqual([]);
  } finally { flow.dispose(); vi.useRealTimers(); }
});

test.each(['network_error', 'broken_body', '503', 'source_changed', 'source_issue', 'stop', 'revoke', 'edit'])(
  'the queued rule commit while B is uploading survives only a transient progress failure: %s', async action => {
    vi.useFakeTimers();
    const b = Promise.withResolvers(), scope = new AbortController(), commits = [], reads = [];
    const repreview = vi.fn(), askColumn = vi.fn();
    const flow = createImportWorkflow({ target: { caseId: '1' }, signal: scope.signal, columnWaitMs: 0,
      client: {
        preview: async file => file.name === 'A' ? preview('A', { column_questions: 1 }) : b.promise,
        columnDecisions: async id => {
          reads.push(id);
          if (reads.length === 1) return { revision, planned: false, pending: 0, questions: [], decisions: [] };
          if (action === 'source_issue') return { revision, source_issue: 'source_changed', decisions: [] };
          if (action === 'broken_body' || action === '503') {
            vi.stubGlobal('fetch', async () => new Response(new ReadableStream({
              pull(controller) { controller.error(new TypeError('synthetic interrupted body')); },
            }), { status: action === '503' ? 503 : 200 }));
            return api.columnDecisions('1', id, revision, scope.signal);
          }
          throw Object.assign(new Error('synthetic read failure'), { code: action === 'source_changed' ? action : 'network_error' });
        },
        commit: async (id, body) => { commits.push([id, body.ready_revision]); return { case_id: '1', import_id: id }; },
        job: async id => ({ case_id: '1', import_id: id, stage: 'done', result: { ok: 1 } }),
        repreview, askColumn,
      } });
    try {
      const upload = flow.upload(() => [{ name: 'A' }, { name: 'B' }]);
      await vi.advanceTimersByTimeAsync(600);
      expect(reads).toEqual(['A', 'A']);
      expect(commits).toEqual([]);
      if (action === 'stop') flow.stop();
      if (action === 'revoke') scope.abort();
      if (action === 'edit') flow.edit('1', { mapping: {} });
      b.resolve(preview('B'));
      await upload;
      await vi.advanceTimersByTimeAsync(1000);
      expect(commits).toEqual(['network_error', 'broken_body', '503'].includes(action) ? [['B', revision], ['A', revision]]
        : ['source_changed', 'source_issue', 'edit'].includes(action) ? [['B', revision]] : []);
      expect(repreview).not.toHaveBeenCalled();
      expect(askColumn).not.toHaveBeenCalled();
      if (action === 'network_error') expect(flow.snapshot().items[0].columnError).toContain('synthetic');
      if (action === 'broken_body') expect(flow.snapshot().items[0].columnError).toContain('字段进度读取中断');
    } finally { vi.unstubAllGlobals(); flow.dispose(); vi.useRealTimers(); }
  });

test('restored completed suggestions can only start a separate manual review', async () => {
  const offered = suggestion('direction'), next = 'f'.repeat(32);
  const previous = { ...preview('O'), stage: 'done', surface: 'v1', source_available: true,
    result: { ok: 0, source_id: 'O', batch_id: '42', table_summary: { accepted: 0 } },
    request: { ready_revision: revision } };
  const previewLateColumns = vi.fn(async () => ({ import_id: 'N', committed: false, changed: [],
    preview: preview('N', { automatic: false, ready_evidence: { revision: next } }) }));
  const commit = vi.fn();
  const flow = createImportWorkflow({ target: { caseId: '1' }, signal: new AbortController().signal, resume: previous,
    client: { job: async () => previous, columnDecisions: async () => ({
      revision, read_only: true, decisions: [offered], planned: true }), previewLateColumns, commit } });
  try {
    await flow.start();
    await until(() => flow.snapshot().items[0].columnHistory);
    expect(flow.snapshot().items[0].columnDecisions).toEqual([offered]);
    await flow.confirmColumns('1', [offered.position]);
    expect(previewLateColumns).not.toHaveBeenCalled();
    await flow.reviewMapping('1');
    expect(previewLateColumns).toHaveBeenCalledExactlyOnceWith('O',
      { manual_review: true, ready_revision: revision, preview_only: true }, expect.any(AbortSignal));
    expect(flow.snapshot().items[0]).toMatchObject({ importId: 'N', phase: 'ready', columnHistory: false });
    expect(commit).not.toHaveBeenCalled();
  } finally { flow.dispose(); }
});

describe('columns the server checked whole and holds adoptable', () => {
  const assessed = field => ({ ...suggestion(field), basis: 'model_header_choice', admission: 'auto',
    agreement: { admitted: true, reason: null }, gate: { threshold_basis: 'calibrated_unit' },
    proof: { kind: 'assessed_column', level: 'assessed', calibration_sha256: 'c'.repeat(64) } });
  const settled = rows => ({ planned: true, pending: 0, decisions: rows,
    questions: rows.map(row => ({ position: row.position, column: row.column, state: 'decided' })) });
  function late({ rows, automatic = true, changed = [], columnWaitMs }) {
    const calls = { commits: [], repreviews: [], late: [], reads: 0 };
    const flow = createImportWorkflow({
      target: { caseId: '1', name: 'SYN' }, signal: new AbortController().signal, columnWaitMs,
      client: calls.client = {
        preview: async () => preview('first', { automatic, column_questions: rows.length }),
        repreview: async (importId, body) => { calls.repreviews.push(body); return preview(importId, { automatic: false }); },
        commit: async importId => { calls.commits.push(importId); return { case_id: '1', import_id: importId, started: true }; },
        job: async importId => ({ case_id: '1', import_id: importId, stage: 'done', source_available: true, withdrawn: false,
          request: { ready_revision: revision },
          result: { ok: 2, batch_id: `batch-${importId}`, source_id: importId, table_summary: { accepted: 2 } } }),
        previewLateColumns: async (importId, body) => {
          calls.late.push([importId, body]);
          return { import_id: 'second', committed: false, changed, preview: preview('second', { automatic: false, table_summary: { accepted: 3 } }) };
        },
        columnDecisions: async () => { calls.reads++; return { revision, ...settled(rows) }; },
      },
    });
    return { flow, calls };
  }

  test('the rule result goes in first, then one replacement carries every column without a click', async () => {
    const { flow, calls } = late({ rows: [assessed('direction'), assessed('summary')] });
    try {
      await flow.upload(() => [{ name: 'first', size: 1 }]);
      await until(() => calls.commits.length === 2 && flow.snapshot().items[0].phase === 'done');
      expect(calls.commits).toEqual(['first', 'second']);
      expect(calls.late).toEqual([['first', { ready_revision: revision, preview_only: true, column_decisions: [
        { receipt_id: assessed('direction').position, confirmed_by_user: false },
        { receipt_id: assessed('summary').position, confirmed_by_user: false }] }]]);
      expect(calls.repreviews).toEqual([]);
    } finally { flow.dispose(); }
  });

  test.each(['rule_balance_chain', 'rule_column_proof'])('a column a rule froze neither blocks the replacement nor is sent again (%s)', async basis => {
    const ruled = { ...suggestion('balance'), status: 'frozen', basis };
    const { flow, calls } = late({ rows: [ruled, assessed('summary')] });
    try {
      await flow.upload(() => [{ name: 'first', size: 1 }]);
      await until(() => calls.commits.length === 2);
      expect(calls.late[0][1].column_decisions).toEqual([{ receipt_id: assessed('summary').position, confirmed_by_user: false }]);
    } finally { flow.dispose(); }
  });

  test('an answer read before the user stopped replaces nothing when files are added later', async () => {
    const { flow, calls } = late({ rows: [assessed('direction')], columnWaitMs: 1 });
    let release, answered = false;
    const held = new Promise(resolve => { release = resolve; });
    const settledRead = calls.client.columnDecisions, read = calls.client.preview;
    calls.client.columnDecisions = async () => answered ? settledRead()
      : { revision, planned: true, pending: 1, decisions: [], questions: [{ position: assessed('direction').position, state: 'deciding' }] };
    calls.client.preview = async files => files.name === 'second-file' ? (await held, preview('two', { automatic: false })) : read(files);
    try {
      await flow.upload(() => [{ name: 'first', size: 1 }]);
      await until(() => flow.snapshot().items[0].phase === 'done');
      const appended = flow.append(() => [{ name: 'second-file', size: 1 }]);
      await until(() => flow.snapshot().items[1].phase === 'uploading');
      answered = true;
      await until(() => calls.reads > 0);
      await new Promise(resolve => setTimeout(resolve, 50));
      flow.stop();
      release();
      await appended;
      calls.client.preview = async () => preview('three', { automatic: false });
      await flow.append(() => [{ name: 'third', size: 1 }]);
      await until(() => flow.snapshot().items.length === 3 && flow.snapshot().items[2].phase === 'ready');
      await new Promise(resolve => setTimeout(resolve, 700));
      expect(calls.late).toEqual([]);
      expect(calls.commits).toEqual(['first']);
    } finally { release(); flow.dispose(); }
  });

  test('a different reading of the original waits for the user', async () => {
    const { flow, calls } = late({ rows: [assessed('direction')], changed: ['rows_changed'] });
    try {
      await flow.upload(() => [{ name: 'first', size: 1 }]);
      await until(() => calls.late.length === 1 && flow.snapshot().items[0].phase === 'ready');
      expect(calls.commits).toEqual(['first']);
    } finally { flow.dispose(); }
  });

  test('a file waiting for the user is read again with the columns and still waits', async () => {
    const { flow, calls } = late({ rows: [assessed('amount')], automatic: false });
    try {
      await flow.upload(() => [{ name: 'first', size: 1 }]);
      await until(() => calls.repreviews.length === 1);
      expect(calls.repreviews[0].column_decisions).toEqual([{ receipt_id: assessed('amount').position, confirmed_by_user: false }]);
      expect(calls.commits).toEqual([]);
      expect(calls.late).toEqual([]);
    } finally { flow.dispose(); }
  });

  test.each([
    ['one column still needs the user', [assessed('summary'), suggestion('direction')]],
    ['the check names no calibration', [{ ...assessed('summary'), proof: { kind: 'assessed_column', level: 'assessed' } }]],
    ['the admission was taken back', [{ ...assessed('summary'), agreement: { admitted: false } }]],
  ])('nothing is adopted when %s', async (_name, rows) => {
    const { flow, calls } = late({ rows });
    try {
      await flow.upload(() => [{ name: 'first', size: 1 }]);
      await until(() => calls.reads >= 1 && flow.snapshot().items[0].columnsPending === 0);
      expect([calls.repreviews, calls.late, calls.commits]).toEqual([[], [], []]);
    } finally { flow.dispose(); }
  });
});

test('sixteen unavailable positions cannot starve later suggested columns', async () => {
  const rows = Array.from({ length: 41 }, (_, column) => ({
    ...suggestion('direction'), column, position: 'example:' + column,
  }));
  const requests = [];
  const unavailable = new Set(rows.slice(0, 16).map(r => r.position));
  const flow = createImportWorkflow({
    target: { caseId: '1', name: 'SYN' }, signal: new AbortController().signal, valueRetryMs: 0,
    client: {
      preview: async () => preview('first', { column_questions: rows.length, automatic: false }),
      columnDecisions: async () => ({ revision, pending: 0, decisions: rows, planned: true }),
      columnValues: async (_id, _rev, positions) => {
        requests.push(positions);
        return { revision, columns: positions.filter(position => !unavailable.has(position))
          .map(position => ({ position, values: [{ source_row: 2, value: position, excerpt: false }] })) };
      },
    },
  });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }]);
    await until(() => requests.length >= 10);
    const evidence = flow.snapshot().items[0].columnValues;
    expect(requests.every(batch => batch.length <= 16)).toBe(true);
    expect(new Set(requests.slice(0, 3).flat())).toEqual(new Set(rows.map(row => row.position)));
    expect(Object.keys(evidence ?? {})).toHaveLength(25);
    expect(evidence[rows[40].position][0].value).toBe(rows[40].position);
    await new Promise(resolve => setTimeout(resolve, 150));
    for (const row of rows)
      expect(requests.filter(batch => batch.includes(row.position))).toHaveLength(unavailable.has(row.position) ? 10 : 1);
  } finally { flow.dispose(); }
});

test('a same-revision A-B-A replacement cannot inherit the first in-flight sample', async () => {
  const a = suggestion('direction'), b = { ...a, column: 4 };
  let progress = 0, requests = 0, release;
  const flow = createImportWorkflow({
    target: { caseId: '1', name: 'SYN' }, signal: new AbortController().signal, valueRetryMs: 1,
    client: {
      preview: async () => preview('first', { column_questions: 1, automatic: false }),
      columnDecisions: async () => {
        progress++;
        return { revision, pending: progress < 3 ? 1 : 0, decisions: [progress === 2 ? b : a], planned: true };
      },
      columnValues: async () => {
        const id = ++requests;
        if (id === 1) await new Promise(resolve => { release = resolve; });
        return { revision, columns: [{ position: a.position, values: [{ source_row: 2, value: id === 1 ? 'old' : 'fresh', excerpt: false }] }] };
      },
    },
  });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }]);
    await until(() => progress >= 3 && !!release);
    expect(progress).toBe(3);
    release();
    await until(() => !!flow.snapshot().items[0].columnValues?.[a.position]);
    expect(flow.snapshot().items[0].columnValues[a.position][0].value).toBe('fresh');
    expect(requests).toBe(2);
  } finally { release?.(); flow.dispose(); }
});

test.each(['ready_evidence_stale', 'ready_evidence_expired', 'source_missing', 'source_changed', 'reread_source_changed', 'ready_evidence_unavailable'])(
  'a definitive %s after a partial sample removes values and prevents a stale write', async code => {
    const offers = [suggestion('direction'), suggestion('summary')];
    const next = Promise.withResolvers();
    const read = vi.fn(async () => read.mock.calls.length === 1
      ? { revision, columns: [{ position: offers[0].position, values: [{ value: 'SYN-original', source_row: 2 }] }] }
      : next.promise);
    const repreview = vi.fn(), commit = vi.fn();
    const flow = createImportWorkflow({
      target: { caseId: '1', name: 'SYN' }, signal: new AbortController().signal, valueRetryMs: 1,
      client: { repreview, commit, columnValues: read,
        preview: async () => preview('first', { column_questions: 2, automatic: false }),
        columnDecisions: async () => ({ revision, pending: 0, planned: true, decisions: offers }) },
    });
    try {
      await flow.upload(() => [{ name: 'first', size: 1 }]);
      await until(() => read.mock.calls.length === 2);
      const selected = [offers[0].position];
      flow.checkColumns('1', selected);
      expect(flow.snapshot().items[0].columnValues[selected[0]][0].value).toBe('SYN-original');
      expect(flow.snapshot().items[0].checkedColumns).toEqual(selected);
      next.reject(Object.assign(new Error('SYN'), { code, status: 409 }));
      await until(() => flow.snapshot().items[0].phase === 'failed');
      const [item] = flow.snapshot().items;
      expect(item.phase).toBe('failed');
      expect(item.error).toMatch(/原件|预览|原批次/);
      expect(item.columnDecisions).toBeUndefined();
      expect(item.columnValues).toBeUndefined();
      expect(item.checkedColumns).toEqual([]);
      expect(item.preview).toBeNull();
      await flow.confirmColumns('1', selected);
      expect(repreview).not.toHaveBeenCalled();
      expect(commit).not.toHaveBeenCalled();
      expect(read).toHaveBeenCalledTimes(2);
    } finally { flow.dispose(); }
  },
);

test('a late values refusal cannot retire a replacement preview in a new watch', async () => {
  const old = Promise.withResolvers();
  const offered = suggestion('direction');
  const before = preview('first', { column_questions: 1, automatic: false });
  const after = preview('first', { column_questions: 0, automatic: false, ready_evidence: { revision: 'b'.repeat(32) } });
  const read = vi.fn(() => old.promise);
  const flow = createImportWorkflow({
    target: { caseId: '1', name: 'SYN' }, signal: new AbortController().signal,
    client: { preview: async () => before, repreview: async () => after, columnValues: read,
      columnDecisions: async () => ({ revision, pending: 0, planned: true, decisions: [offered] }) },
  });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }]);
    await until(() => read.mock.calls.length === 1);
    await flow.repreview('1');
    expect(flow.snapshot().items[0].preview.ready_evidence.revision).toBe(after.ready_evidence.revision);
    old.reject(Object.assign(new Error('old'), { status: 409, code: 'source_missing' }));
    await Promise.resolve();
    const [item] = flow.snapshot().items;
    expect(item.phase).toBe('ready');
    expect(item.preview.ready_evidence.revision).toBe(after.ready_evidence.revision);
    expect(item.error).toBe('');
  } finally { flow.dispose(); }
});

test('an obsolete values response during booking retires offers but keeps the real job receipt', async () => {
  const late = Promise.withResolvers(), job = Promise.withResolvers();
  const offered = suggestion('direction');
  const read = vi.fn(() => late.promise), readJob = vi.fn(() => job.promise);
  const flow = createImportWorkflow({
    target: { caseId: '1', name: 'SYN' }, signal: new AbortController().signal,
    client: { preview: async () => preview('first', { column_questions: 1, automatic: false }),
      columnValues: read, columnDecisions: async () => ({ revision, pending: 0, planned: true, decisions: [offered] }),
      commit: async id => ({ case_id: '1', import_id: id, started: true }), job: readJob },
  });
  try {
    await flow.upload(() => [{ name: 'first', size: 1 }]);
    await until(() => read.mock.calls.length === 1);
    const booked = flow.commit('1');
    await until(() => readJob.mock.calls.length === 1);
    late.reject(Object.assign(new Error('SYN'), { status: 409, code: 'ready_evidence_stale' }));
    await until(() => !flow.snapshot().items[0].columnDecisions);
    job.resolve({ case_id: '1', import_id: 'first', stage: 'done', result: { ok: 7 }, source_available: true });
    await booked;
    await until(() => flow.snapshot().items[0].phase === 'done');
    const [item] = flow.snapshot().items;
    expect(item.phase).toBe('done');
    expect(item.job.result.ok).toBe(7);
    expect(item.job.source_available).toBe(false);
    expect(item.columnDecisions).toBeUndefined();
    expect(item.columnValues).toBeUndefined();
    expect(read).toHaveBeenCalledTimes(1);
  } finally { flow.dispose(); }
});
