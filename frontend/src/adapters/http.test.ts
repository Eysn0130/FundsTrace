import { describe, expect, it, vi } from 'vitest';
import type { CaseStats, ImportSourceMetadata, ImportSession } from '../../../contracts/api-v1';
import type { FundsApi } from '../lib/api';
import { createHttpFundsSession } from './http';

const unused = async (): Promise<never> => { throw new Error('Unexpected synthetic transport call'); };
const statistics: CaseStats = { case_id: '1', flows: 0, accounts: 0, batches: 0, amount_total: '0.00', currency: null, amount_totals: [] };
function transport(overrides: Partial<FundsApi> = {}): FundsApi {
  return { cases: unused, createCase: unused, stats: unused, flows: unused, preview: unused, previewDirectory: unused, repreview: unused, commit: unused, job: unused, imports: unused, sources: unused, downloadSource: unused, downloadImportReport: unused, cleanup: unused, ...overrides };
}

describe('case-bound HTTP adapter', () => {
  it('keeps and gives up copies of chosen files whether or not the case can be edited, and gives up after the panel closed', async () => {
    const stored = vi.fn(async (case_id: string, entry_id: string, ordinal: number) => ({ case_id, entry_id, ordinal, stored: true }));
    const forgotten = vi.fn(async (case_id: string) => ({ case_id, items: [] }));
    const list = async (case_id: string) => ({ case_id, items: [] });
    const bound = createHttpFundsSession({
      context: { caseId: '1', name: 'Synthetic' }, scopeKey: 'panel', generation: 1, canWrite: () => false,
      transport: transport({ selections: list, recordSelection: unused, bindSelection: unused, removeSelection: unused,
        storeSelectionFile: stored, previewSelection: unused, forgetSelectionFiles: forgotten }),
    });
    const selections = bound.session.client.selections!;
    expect(await selections.store!('e'.repeat(32), 0, new Blob(['synthetic']))).toMatchObject({ stored: true });
    await expect(selections.preview!('e'.repeat(32))).rejects.toMatchObject({ code: 'case_not_editable' });
    bound.revoke();
    await selections.forget!(['e'.repeat(32)], true);
    expect(forgotten).toHaveBeenCalledWith('1', ['e'.repeat(32)], true);
  });
  it.each(['answerImport', 'answerRowDirections'] as const)('checks %s again when the saved action is invoked', async method => {
    const submit = vi.fn(async (case_id: string) => ({ case_id, import_id: 'synthetic', started: true }));
    let writable = true;
    const bound = createHttpFundsSession({
      context: { caseId: '1', name: 'Synthetic' }, scopeKey: 'answers', generation: 1, canWrite: () => writable,
      transport: transport({ answerImport: submit, answerRowDirections: submit, imports: async case_id => ({ case_id, items: [] }) }),
    });
    const client = bound.session.client;
    const answer = client[method]!;
    const row = { member_path: 'statement.csv', source_row: 3 };
    const dispatch = method === 'answerImport'
      ? client.answerImport!.bind(null, 'source', { answers: [{ ...row, field: 'direction', value: 'out' }] })
      : client.answerRowDirections!.bind(null, 'source', { rows: [{ ...row, direction: 'out' }] });
    writable = false;
    expect(client[method]).toBeUndefined();
    await expect(dispatch()).rejects.toMatchObject({ code: 'case_not_editable' });
    expect(submit).not.toHaveBeenCalled();
    expect(await client.imports()).toEqual({ case_id: '1', items: [] });
    writable = true;
    expect(client[method]).toBe(answer);
    await expect(dispatch()).resolves.toMatchObject({ case_id: '1', started: true });
    bound.revoke();
    await expect(dispatch()).rejects.toMatchObject({ code: 'session_revoked' });
    expect(submit).toHaveBeenCalledTimes(1);
  });
  it('rechecks captured mutations while keeping receipt and job reads available', async () => {
    const mutate = vi.fn(unused);
    let writable = true;
    const bound = createHttpFundsSession({
      context: { caseId: '1', name: 'Synthetic' }, scopeKey: 'panel', generation: 1, canWrite: () => writable,
      transport: transport({ revertReread: mutate, applyReread: mutate, withdrawImportSource: mutate,
        preview: mutate, cleanup: mutate, imports: async case_id => ({ case_id, items: [] }), job: async () => { throw new Error('Job read'); } }),
    });
    const client = bound.session.client;
    const { revertReread, applyReread, withdrawImportSource } = client;
    writable = false;
    expect(client.revertReread).toBeUndefined();
    expect(client.applyReread).toBeUndefined();
    expect(client.withdrawImportSource).toBeUndefined();
    for (const result of [revertReread!('a'.repeat(32)), applyReread!(), withdrawImportSource!('source', '1'),
      client.preview(new File(['synthetic'], 'synthetic.csv')), client.cleanup(false)]) {
      await expect(result).rejects.toThrow('不可编辑');
    }
    expect(mutate).not.toHaveBeenCalled();
    expect(await client.imports()).toEqual({ case_id: '1', items: [] });
    await expect(client.job('original')).rejects.toThrow('Job read');
    writable = true;
    expect(client.revertReread).toBe(revertReread);
    bound.revoke();
    await expect(applyReread!()).rejects.toMatchObject({ name: 'AbortError' });
    expect(mutate).not.toHaveBeenCalled();
  });
  it.each(['withdrawn', 'revoked', 'active', 'other case', 'other source', 'other batch', 'revision changed', 'offline', 'inactive unknown', 'inactive wrong operation'])(
    'invalidates the original case and checks a lost reply without replaying the DELETE (%s)', async outcome => {
      const post = vi.fn();
      vi.stubGlobal('BroadcastChannel', class { postMessage = post; close() {} });
      const sourceId = '0123456789abcdef', batchId = '9007199254740994';
      const source: ImportSourceMetadata = { case_id: '1', source_id: sourceId, filename: 'synthetic.csv', sha256: 'a'.repeat(64),
        size_bytes: 9, registered_at: '2026-11-19T09:00:00Z', material_name: null, source_available: true, active_batch_id: batchId, withdrawn: false };
      const item = { case_id: '1', import_id: sourceId, stage: 'done',
        result: { source_id: sourceId, batch_id: outcome === 'other batch' ? '7' : batchId } } as ImportSession;
      const withdraw = vi.fn(async () => { throw new Error('lost reply'); });
      const metadata = vi.fn(async () => {
        if (!withdraw.mock.calls.length || outcome === 'active') return source;
        return { ...source, case_id: outcome === 'other case' ? '2' : '1', source_id: outcome === 'other source' ? 'other' : sourceId,
          active_batch_id: null, withdrawn: true };
      });
      const imports = vi.fn(async () => ({ case_id: '1', items: [item] }));
      let reads = 0;
      const stats = vi.fn(async () => {
        if (outcome === 'offline') throw new Error('offline');
        return { ...statistics, analysis_revision: outcome === 'revision changed' && reads++ ? 'b'.repeat(32) : 'a'.repeat(32) };
      });
      const bound = createHttpFundsSession({ context: { caseId: '1', name: 'Synthetic' }, scopeKey: 'receipt', generation: 1,
        transport: transport({ stats, imports, importSourceMetadata: metadata, withdrawImportSource: withdraw,
          withdrawalStatus: async (case_id, batch_id, operation_id, source_id) => ({
            case_id, batch_id, operation_id: outcome === 'inactive wrong operation' ? 'other' : operation_id,
            source_id, analysis_revision: 'a'.repeat(32), state: outcome === 'inactive unknown' ? 'unknown' : 'withdrawn',
            batch_active: false,
          }) }) });
      try {
        const client = bound.session.client;
        await client.importSourceMetadata!(sourceId);
        const remove = client.withdrawImportSource!;
        const result = remove(sourceId, batchId);
        if (outcome === 'revoked') {
          bound.revoke();
          await expect(result).rejects.toMatchObject({ code: 'session_revoked' });
        } else if (outcome === 'withdrawn') {
          await expect(result).resolves.toEqual({ case_id: '1', source_id: sourceId, batch_id: batchId });
        } else await expect(result).rejects.toThrow('尚未确认');
        if (outcome === 'withdrawn' || outcome === 'revoked') expect(stats).toHaveBeenCalledTimes(2);
        const withdrawal = { id: expect.any(String), sourceId, batchId };
        expect(post).toHaveBeenNthCalledWith(1, { caseId: '1', kind: 'withdrawal-pending', withdrawal });
        if (outcome === 'withdrawn' || outcome === 'revoked') {
          expect(post).toHaveBeenCalledTimes(2);
          expect(post).toHaveBeenNthCalledWith(2, { caseId: '1', kind: 'data', withdrawal: post.mock.calls[0][0].withdrawal });
          expect(post.mock.invocationCallOrder[1]).toBeGreaterThan(stats.mock.invocationCallOrder[1]);
        } else expect(post).toHaveBeenCalledOnce();
        expect(stats).toHaveBeenCalledWith('1', expect.any(AbortSignal));
        expect(post.mock.invocationCallOrder[0]).toBeLessThan(stats.mock.invocationCallOrder[0]);
        if (outcome !== 'offline') expect(imports).toHaveBeenCalledExactlyOnceWith('1', expect.any(AbortSignal), sourceId);
        if (!['offline', 'other batch'].includes(outcome)) expect(metadata).toHaveBeenNthCalledWith(2, '1', sourceId, expect.any(AbortSignal));
        expect(client.withdrawImportSource).toBeUndefined();
        await expect(remove(sourceId, batchId)).rejects.toThrow(outcome === 'revoked' ? '会话已撤销' : '状态已变化');
        expect(withdraw).toHaveBeenCalledExactlyOnceWith('1', sourceId, batchId, undefined, post.mock.calls[0][0].withdrawal.id);
      } finally { bound.revoke(); vi.unstubAllGlobals(); }
    });

  it.each(['panel', 'canvas'])('requires fresh confirmation for an unchanged source after a %s refresh', async host => {
    const receipt = { case_id: '1', source_id: '0123456789abcdef', batch_id: '9' };
    const withdraw = vi.fn(async () => receipt);
    let revision = 1;
    const bound = createHttpFundsSession({ context: { caseId: '1', name: 'Synthetic' }, scopeKey: 'receipt', generation: 1,
      withdrawalRevision: host === 'panel' ? () => revision : undefined, transport: transport({ withdrawImportSource: withdraw,
        importSourceMetadata: async () => ({ ...receipt, filename: 'synthetic.csv', sha256: 'a'.repeat(64), size_bytes: 9,
          registered_at: '2026-11-19T09:00:00Z', material_name: null, source_available: true, active_batch_id: receipt.batch_id, withdrawn: false }) }) });
    const client = bound.session.client;
    await client.importSourceMetadata!(receipt.source_id);
    const first = client.withdrawImportSource!;
    const changed = (caseId: string, generation: number) => window.dispatchEvent(new CustomEvent('funds:case-data-changed', { detail: { caseId, generation } }));
    changed('2', 1); changed('1', 0);
    expect(client.withdrawImportSource).toBeDefined();
    if (host === 'panel') revision++;
    else changed('1', 1);
    expect(client.withdrawImportSource).toBeUndefined();
    const menu = new AbortController();
    await client.importSourceMetadata!(receipt.source_id, menu.signal);
    const second = client.withdrawImportSource!;
    menu.abort();
    expect(client.withdrawImportSource).toBeUndefined();
    await client.importSourceMetadata!(receipt.source_id);
    for (const stale of [first, second]) await expect(stale(receipt.source_id, receipt.batch_id)).rejects.toThrow('状态已变化');
    expect(withdraw).not.toHaveBeenCalled();
    await expect(client.withdrawImportSource!(receipt.source_id, receipt.batch_id)).resolves.toEqual(receipt);
    expect(withdraw).toHaveBeenCalledOnce();
    bound.revoke();
  });

  it('keeps old hosts without optional report reads or report export usable', () => {
    const bound = createHttpFundsSession({ context: { caseId: '1', name: 'Synthetic' }, scopeKey: 'old-host', generation: 1, transport: transport() });
    expect(bound.session.client.importFundsReport).toBeUndefined();
    expect(bound.session.client.verifyImportSource).toBeUndefined();
    expect(bound.session.client.importReportRecords).toBeUndefined();
    expect(bound.session.actions!.downloadFundsReport).toBeUndefined();
  });
  it('binds report verification, rows and export to the selected case and forwards revisions unchanged', async () => {
    const report = vi.fn(unused), verify = vi.fn(unused), records = vi.fn(unused), document = vi.fn(async () => {});
    const context = { caseId: '1', name: 'Synthetic' };
    const bound = createHttpFundsSession({ context, scopeKey: 'report', generation: 1, transport: transport({ importFundsReport: report, verifyImportSource: verify, importReportRecords: records }), actions: { downloadFundsReport: document } });
    context.caseId = '2';
    const query = { memberPath: 'data.csv', currency: 'CNY', account: '0009007199254740993', expectedRevision: '9007199254740993' };
    for (const call of [() => bound.session.client.importFundsReport!('source', query), () => bound.session.client.verifyImportSource!('source', query), () => bound.session.client.importReportRecords!('source', { ...query, counterparty: '0002', direction: 'in' })]) await expect(call()).rejects.toThrow('Unexpected synthetic transport call');
    expect(report).toHaveBeenCalledWith('1', 'source', query, expect.any(AbortSignal));
    expect(verify).toHaveBeenCalledWith('1', 'source', query, expect.any(AbortSignal));
    expect(records).toHaveBeenCalledWith('1', 'source', { ...query, counterparty: '0002', direction: 'in' }, expect.any(AbortSignal));
    const source = { sourceId: 'source', filename: 'synthetic.html', ...query };
    await bound.session.actions!.downloadFundsReport!(source);
    expect(document).toHaveBeenCalledWith(source, expect.any(AbortSignal));
    bound.revoke();
    for (const call of [() => bound.session.client.importFundsReport!('source', query), () => bound.session.client.verifyImportSource!('source', query), () => bound.session.client.importReportRecords!('source', query), () => bound.session.actions!.downloadFundsReport!(source)]) await expect(call()).rejects.toMatchObject({ code: 'session_revoked' });
    for (const method of [report, verify, records, document]) expect(method).toHaveBeenCalledOnce();
  });
  it('rejects a report reply from a revoked same-case binding even if its transport ignores cancellation', async () => {
    type Report = Awaited<ReturnType<NonNullable<FundsApi['importFundsReport']>>>;
    let finish!: (value: Report) => void, signal: AbortSignal | undefined;
    const report = vi.fn((_case: string, _source: string, _query: unknown, combined?: AbortSignal) => { signal = combined; return new Promise<Report>(resolve => { finish = resolve; }); });
    const context = { caseId: '1', name: 'Synthetic' }, query = { memberPath: 'data.csv' };
    const old = createHttpFundsSession({ context, scopeKey: 'report', generation: 1, transport: transport({ importFundsReport: report }) });
    const pending = old.session.client.importFundsReport!('source', query), rejected = expect(pending).rejects.toMatchObject({ code: 'session_revoked' });
    old.revoke();
    const next = createHttpFundsSession({ context, scopeKey: 'report', generation: 2, transport: transport({ importFundsReport: unused }) });
    expect(next.session.signal.aborted).toBe(false); expect(signal?.aborted).toBe(true);
    // Revocation must reject before a caller can consume any part of a late payload.
    finish({ case_id: '1' } as Report); await rejected;
    await expect(old.session.client.importFundsReport!('source', query)).rejects.toMatchObject({ code: 'session_revoked' });
    expect(report).toHaveBeenCalledOnce();
  });
  it('rejects an already-aborted report read without revoking the current session', async () => {
    const report = vi.fn(unused), controller = new AbortController(); controller.abort();
    const bound = createHttpFundsSession({ context: { caseId: '1', name: 'Synthetic' }, scopeKey: 'report', generation: 1, transport: transport({ importFundsReport: report }) });
    await expect(bound.session.client.importFundsReport!('source', { memberPath: 'data.csv' }, controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
    expect(report).not.toHaveBeenCalled(); expect(bound.session.signal.aborted).toBe(false);
  });
  it('revokes optional issue navigation including a transport that returns after cancellation',async()=>{
    type Page=Awaited<ReturnType<NonNullable<FundsApi['importReview']>>>;
    let finish!:(value:Page)=>void,signal:AbortSignal|undefined;
    const method=vi.fn((_case:string,_source:string,_member:string,_query:unknown,combined?:AbortSignal)=>{signal=combined;return new Promise<Page>(resolve=>{finish=resolve;});});
    const bound=createHttpFundsSession({context:{caseId:'1',name:'Synthetic'},scopeKey:'review',generation:1,transport:transport({importReview:method})});
    const captured=bound.session.client.importReview!,query={view:'review' as const,page:1,issueIndex:2};
    const pending=captured('SYN-SOURCE','table.csv',query),rejected=expect(pending).rejects.toMatchObject({code:'session_revoked'});
    bound.revoke();expect(signal?.aborted).toBe(true);
    finish({case_id:'1',source_id:'SYN-SOURCE',member_path:'table.csv',view:'review',counts:{all:0,review:0,accepted:0},items:[],page:1,page_size:50,total:0});await rejected;
    await expect(captured('SYN-SOURCE','table.csv',query)).rejects.toMatchObject({code:'session_revoked'});
    expect(method).toHaveBeenCalledOnce();
  });
  it('binds optional source-record reads and revokes dispatched and captured calls', async () => {
    let finish!: (value: Awaited<ReturnType<NonNullable<FundsApi['importRecords']>>>) => void, signal: AbortSignal | undefined;
    const importRecords = vi.fn((_case: string, _source: string, _page = 1, combined?: AbortSignal) => {
      signal = combined; return new Promise<Awaited<ReturnType<NonNullable<FundsApi['importRecords']>>>>(resolve => { finish = resolve; });
    });
    const bound = createHttpFundsSession({ context: { caseId: '1', name: 'Synthetic case' }, scopeKey: 'records', generation: 1, transport: transport({ importRecords }) });
    const captured = bound.session.client.importRecords!;
    const pending = captured('SYN-SOURCE', 2), rejected = expect(pending).rejects.toMatchObject({ code: 'session_revoked' });
    expect(importRecords).toHaveBeenCalledWith('1', 'SYN-SOURCE', 2, expect.any(AbortSignal));
    bound.revoke(); expect(signal?.aborted).toBe(true);
    finish({ case_id: '1', source_id: 'SYN-SOURCE', total: 0, page: 2, page_size: 50, items: [] }); await rejected;
    await expect(captured('SYN-SOURCE')).rejects.toMatchObject({ code: 'session_revoked' });
    expect(importRecords).toHaveBeenCalledOnce();
    const absent = createHttpFundsSession({ context: { caseId: '1', name: 'Synthetic case' }, scopeKey: 'old-host', generation: 0, transport: transport() });
    expect(absent.session.client.importRecords).toBeUndefined();
  });

  it('keeps the chosen case and rejects captured old reads, writes and host actions after revocation', async () => {
    const stats = vi.fn(async () => statistics); const commit = vi.fn(unused); const preview = vi.fn(unused); const cleanup = vi.fn(unused);
    const graph = vi.fn(); const legacy = vi.fn(); const download = vi.fn(async () => {});
    const context = { caseId: '1', name: 'Synthetic case' };
    const bound = createHttpFundsSession({ context, scopeKey: 'scope-one', generation: 0, transport: transport({ stats, commit, preview, cleanup }), actions: { openGraph: graph, openLegacyImport: legacy, downloadSource: download } });
    context.caseId = '2';
    await bound.session.client.stats();
    expect(stats).toHaveBeenCalledWith('1', expect.any(AbortSignal));
    expect(bound.session.context.caseId).toBe('1');
    const oldCommit = bound.session.client.commit; const oldGraph = bound.session.actions!.openGraph!;
    bound.revoke();
    const request = { mode: 'A' as const, mapping: {}, mark_accounts: [], self_accounts: [] };
    for (const run of [
      () => bound.session.client.stats(),
      () => oldCommit('0123456789abcdef0123456789abcdef', request),
      () => bound.session.client.preview(new File(['synthetic'], 'synthetic.csv')),
      () => bound.session.client.cleanup(false),
      () => oldGraph(),
      () => bound.session.actions!.openLegacyImport!('0123456789abcdef0123456789abcdef'),
      () => bound.session.actions!.downloadSource!({ sourceId: '0123456789abcdef0123456789abcdef', filename: 'synthetic.csv' }),
    ]) await expect(run()).rejects.toMatchObject({ code: 'session_revoked' });
    expect(stats).toHaveBeenCalledOnce(); expect(commit).not.toHaveBeenCalled(); expect(preview).not.toHaveBeenCalled(); expect(cleanup).not.toHaveBeenCalled();
    expect(graph).not.toHaveBeenCalled(); expect(legacy).not.toHaveBeenCalled(); expect(download).not.toHaveBeenCalled();
  });

  it('aborts a dispatched request and rejects a late response even if transport ignores cancellation', async () => {
    let resolve!: (value: CaseStats) => void;
    const pending = new Promise<CaseStats>(done => { resolve = done; }); let signal: AbortSignal | undefined;
    const bound = createHttpFundsSession({ context: { caseId: '1', name: 'Synthetic case' }, scopeKey: 'scope-one', generation: 0, transport: transport({ stats: async (_id, combined) => { signal = combined; return pending; } }) });
    const response = bound.session.client.stats();
    const rejected = expect(response).rejects.toMatchObject({ code: 'session_revoked' });
    bound.revoke(); expect(signal?.aborted).toBe(true);
    resolve(statistics); await rejected;
  });

  it('cancels a caller request without revoking the session or dispatching an already-aborted operation', async () => {
    const commit = vi.fn(unused); const stats = vi.fn(async () => statistics);
    const bound = createHttpFundsSession({ context: { caseId: '1', name: 'Synthetic case' }, scopeKey: 'scope-one', generation: 0, transport: transport({ stats, commit }) });
    const controller = new AbortController(); controller.abort();
    await expect(bound.session.client.commit('0123456789abcdef0123456789abcdef', { mode: 'A', mapping: {} }, controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
    expect(commit).not.toHaveBeenCalled(); expect(bound.session.signal.aborted).toBe(false);
    await expect(bound.session.client.stats()).resolves.toEqual(statistics);
  });

  it('aborts a dispatched report download and prevents a captured action from dispatching after revocation', async () => {
    let resolve!: () => void, signal: AbortSignal | undefined;
    const download = vi.fn((_source, combined?: AbortSignal) => { signal = combined; return new Promise<void>(done => { resolve = done; }); });
    const bound = createHttpFundsSession({ context: { caseId: '1', name: 'Synthetic case' }, scopeKey: 'scope-one', generation: 0,
      transport: transport(), actions: { downloadImportReport: download } });
    const captured = bound.session.actions!.downloadImportReport!;
    const source = { sourceId: '0123456789abcdef0123456789abcdef', filename: 'synthetic-report.json' };
    const pending = captured(source);
    const rejected = expect(pending).rejects.toMatchObject({ code: 'session_revoked' });
    expect(download).toHaveBeenCalledWith(source, expect.any(AbortSignal));
    bound.revoke(); expect(signal?.aborted).toBe(true);
    resolve(); await rejected;
    await expect(captured(source)).rejects.toMatchObject({ code: 'session_revoked' });
    expect(download).toHaveBeenCalledOnce();
  });

  it('binds folder uploads to the case and revokes a captured folder action', async () => {
    const previewDirectory = vi.fn(unused);
    const bound = createHttpFundsSession({ context: { caseId: '1', name: 'Synthetic folder case' },
      scopeKey: 'folder', generation: 1, transport: transport({ previewDirectory }) });
    const upload = bound.session.client.previewDirectory!;
    const files = [new File(['synthetic'], 'folder/account.csv')];
    await expect(upload(files)).rejects.toThrow('Unexpected synthetic transport call');
    expect(previewDirectory).toHaveBeenCalledWith('1', files, expect.any(AbortSignal));
    bound.revoke();
    await expect(upload(files)).rejects.toMatchObject({ code: 'session_revoked' });
    expect(previewDirectory).toHaveBeenCalledOnce();
  });
});

it.each(['active', 'finished', 'other operation', 'different revision'])(
  'checks a 500 against the exact source attempt and the active registration (%s)', async outcome => {
    const { api } = await import('../lib/api');
    const sourceId = '0123456789abcdef', batchId = '9007199254740994', revision = 'a'.repeat(32);
    const post = vi.fn();
    vi.stubGlobal('BroadcastChannel', class { postMessage = post; close() {} });
    let operation = '', reads = 0, writes = 0;
    const fetcher = vi.fn(async (path: string, options: RequestInit) => {
      if (options.method === 'DELETE') {
        writes++;
        expect(path).toBe('/api/v1/cases/1/sources/' + sourceId + '/operation?expected_batch_id=' + batchId);
        operation = new Headers(options.headers).get('X-FundsTrace-Withdrawal')!;
        return Response.json({ error: { code: 'internal_error', message: 'synthetic failure' } }, { status: 500 });
      }
      if (path.endsWith('/stats')) return Response.json({ ...statistics, analysis_revision:
        ++reads === 2 && outcome === 'different revision' ? 'b'.repeat(32) : revision });
      if (path.endsWith('/metadata')) return Response.json({ case_id: '1', source_id: sourceId, active_batch_id: batchId, withdrawn: false });
      if (path.includes('/imports?')) return Response.json({ case_id: '1', items: [{ case_id: '1', stage: 'done', import_id: sourceId,
        result: { source_id: sourceId, batch_id: batchId } }] });
      expect(path).toBe('/api/batches/' + batchId + '/withdrawal?case_id=1&operation_id=' + operation + '&source_id=' + sourceId);
      return Response.json({ state: outcome === 'active' ? 'unknown' : 'not_applied', batch_active: true, case_id: '1', batch_id: batchId, source_id: sourceId,
        operation_id: outcome === 'other operation' ? 'other' : operation, analysis_revision: revision });
    });
    vi.stubGlobal('fetch', fetcher);
    const bound = createHttpFundsSession({ context: { caseId: '1', name: 'Synthetic' }, scopeKey: 'receipt', generation: 1, transport: api });
    try {
      const client = bound.session.client;
      await client.importSourceMetadata!(sourceId);
      const remove = client.withdrawImportSource!;
      await expect(remove(sourceId, batchId)).rejects.toThrow(outcome === 'finished' ? '未生效' : '尚未确认');
      expect(operation).toMatch(/^[a-f0-9-]{36}$/);
      const withdrawal = { id: operation, sourceId, batchId };
      expect(post).toHaveBeenNthCalledWith(1, { caseId: '1', kind: 'withdrawal-pending', withdrawal });
      expect(post).toHaveBeenCalledTimes(outcome === 'finished' ? 2 : 1);
      if (outcome === 'finished') expect(post).toHaveBeenLastCalledWith({ caseId: '1', kind: 'withdrawal-not-applied', withdrawal });
      await expect(remove(sourceId, batchId)).rejects.toThrow('状态已变化');
      expect(writes).toBe(1);
    } finally { bound.revoke(); vi.unstubAllGlobals(); }
  });

it('does not credit a late failed withdrawal with the other writer’s successful receipt', async () => {
  const caseId = '1', sourceId = '0123456789abcdef', batchId = '9007199254740994', revision = 'a'.repeat(32);
  let reject!: (reason: Error) => void;
  const early = new Promise<never>((_, fail) => { reject = fail; }), post = vi.fn(), success = vi.fn();
  vi.stubGlobal('BroadcastChannel', class { postMessage = post; close() {} });
  let active = true;
  let attempts = 0;
  const withdraw = vi.fn(async () => {
    if (++attempts === 1) return early;
    active = false;
    return { case_id: caseId, source_id: sourceId, batch_id: batchId };
  });
  const status = vi.fn(async (_case: string, _batch: string, operation_id: string) => ({
    case_id: caseId, source_id: sourceId, batch_id: batchId, operation_id, analysis_revision: revision,
    state: 'not_applied', batch_active: false,
  }));
  const api = transport({
    stats: async () => ({ ...statistics, analysis_revision: revision }),
    imports: async () => ({ case_id: caseId, items: [{ case_id: caseId, import_id: sourceId, stage: 'done',
      result: { source_id: sourceId, batch_id: batchId } } as ImportSession] }),
    importSourceMetadata: async () => ({ case_id: caseId, source_id: sourceId, active_batch_id: active ? batchId : null,
      withdrawn: !active } as ImportSourceMetadata),
    withdrawImportSource: withdraw, withdrawalStatus: status,
  });
  const [a, b] = ['a','b'].map(scopeKey => createHttpFundsSession({ context: { caseId, name: 'Synthetic' },
    scopeKey, generation: 1, transport: api, onWithdrawn: success }));
  try {
    for (const page of [a,b]) await page.session.client.importSourceMetadata!(sourceId);
    const late = a.session.client.withdrawImportSource!(sourceId, batchId);
    await b.session.client.withdrawImportSource!(sourceId, batchId);
    reject(new Error('rollback'));
    await expect(late).rejects.toThrow('本次撤回未生效');
    expect(success).toHaveBeenCalledOnce();
    expect(withdraw).toHaveBeenCalledTimes(2);
    expect(status).toHaveBeenCalledOnce();
    expect(post.mock.calls.map(([message]) => message.kind)).toEqual(['withdrawal-pending','withdrawal-not-applied']);
  } finally { a.revoke(); b.revoke(); vi.unstubAllGlobals(); }
});
