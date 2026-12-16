import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { ImportJob, ImportPreview, ImportSession } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { FeedbackProvider, type FundsFeedbackPort } from '../feedback/Feedback';
import { ImportDialog } from './ImportDialog';
const preview: ImportPreview = { case_id: '1', import_id: '0123456789ab', filename: 'synthetic.csv', mode: 'A', columns: [], mapping: {}, self_accounts_in_file: [], stats: { total: 1, ok: 1, skipped: 0 }, preview: [] };
const job: ImportJob = { case_id: '1', import_id: preview.import_id, stage: 'importing', done: 0, total: 0, message: '正在写入', error: null, result: null };
const resume: ImportSession = { case_id: '1', import_id: preview.import_id, filename: preview.filename, surface: 'v1', mode: 'A', mapping: {}, stage: 'importing', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null, error_code: null, attempt: 1, request: null, result: null };
function clientFor(): FundsCaseClientV1 {
  return { binding: { caseId: '1', scopeKey: 'feedback-test', generation: 1 }, stats: vi.fn(), flows: vi.fn(), preview: vi.fn(async () => preview), repreview: vi.fn(), commit: vi.fn(async () => { throw new Error('合成连接中断'); }), job: vi.fn(async () => job), imports: vi.fn(), sources: vi.fn(), cleanup: vi.fn() };
}
describe('import feedback state', () => {
  it('keeps an uncertain submit amber, closes observation, and reopens the original ID using reads only', async () => {
    const client = clientFor(), close = vi.fn(), open = vi.fn();
    const feedback: FundsFeedbackPort = { notify: vi.fn(), task: vi.fn() };
    const signal = new AbortController().signal;
    const view = render(<FeedbackProvider port={feedback}><ImportDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={signal} onClose={close} onImported={vi.fn()} onOpenImport={open} /></FeedbackProvider>);
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], preview.filename)] } });
    fireEvent.click(await screen.findByRole('button', { name: '确认导入' }));
    const alert = await screen.findByRole('alert'); expect(alert.className).toBe('warning-banner');
    expect(document.querySelector('.ft-import-steps')?.getAttribute('data-outcome')).toBe('unknown');
    expect(screen.getByRole('progressbar', {name:'导入处理进度，结果待核对'}).hasAttribute('value')).toBe(false);
    expect(document.querySelector('.error-banner')).toBeNull();
    expect(client.commit).toHaveBeenCalledOnce(); expect(client.job).not.toHaveBeenCalled();
    await waitFor(() => expect(feedback.task).toHaveBeenCalledWith(expect.objectContaining({ id: `import:${preview.import_id}`, importId: preview.import_id, status: 'unknown', announce: false })));
    const event = vi.mocked(feedback.task).mock.calls.at(-1)![0];
    fireEvent.click(screen.getByRole('button', { name: '关闭进度' })); expect(close).toHaveBeenCalledOnce();
    event.actions![0].run(); expect(open).toHaveBeenCalledWith(preview.import_id);
    view.unmount();
    const reopened = render(<ImportDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={signal} resume={resume} onClose={close} onImported={vi.fn()} />);
    await waitFor(() => expect(client.job).toHaveBeenCalledWith(preview.import_id, expect.any(AbortSignal)));
    expect(client.commit).toHaveBeenCalledOnce(); expect(client.repreview).not.toHaveBeenCalled();
    const progress = screen.getByRole('progressbar', { name: '导入处理进度' }); expect(progress.getAttribute('value')).toBe('0');
    reopened.unmount();
  });
  it.each([0, 12000])('keeps the file busy before completion even when the writer reports %i rows', async done => {
    const client = clientFor();
    client.job = vi.fn(async () => ({ ...job, done, total: 12000, message: '核对账户' }));
    const view = render(<ImportDialog target={{ caseId: '1', name: '合成案件' }} client={client}
      scopeSignal={new AbortController().signal} resume={resume} onClose={vi.fn()} onImported={vi.fn()} />);
    const status = await screen.findByText('核对账户');
    expect(status.closest('[role=treeitem]')?.querySelector('progress')?.hasAttribute('value')).toBe(false);
    expect(screen.getByRole('progressbar', { name: '导入处理进度' }).getAttribute('value')).toBe('0');
    expect(client.commit).not.toHaveBeenCalled();
    view.unmount();
  });
  it('labels an upload without a known total as indeterminate', async () => {
    const client = clientFor(); let resolve!: (value: ImportPreview) => void;
    client.preview = vi.fn(() => new Promise<ImportPreview>(done => { resolve = done; }));
    const view = render(<ImportDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={new AbortController().signal} onClose={vi.fn()} onImported={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], preview.filename)] } });
    const row = screen.getByRole('treeitem', { name: new RegExp(preview.filename) });
    const progress = row.querySelector('progress')!;
    expect(progress.hasAttribute('value')).toBe(false); expect(progress.hasAttribute('max')).toBe(false);
    expect(row.querySelector('.is-spinning')?.getAttribute('style')).toContain('import-loader.svg');
    await act(async () => resolve(preview)); view.unmount();
  });
});

describe('classified import outcome wording', () => {
  it.each(['table', 'feedback'] as const)('keeps the %s summary uncertain after its automatic commit receipt is lost', async kind => {
    const client = clientFor();
    const classified: ImportPreview = { ...preview, automatic: true, stats: { total: 3, ok: 1, skipped: 2 },
      ...(kind === 'table' ? { table_summary: { profile: 'synthetic-table', record_total: 3, accepted: 1, unresolved: 1, non_monetary: 1, non_transaction: 0, auxiliary: 0, reason_counts: {}, currency_totals: {}, members: [] } }
        : { feedback: { profile: 'synthetic-feedback', record_total: 3, transaction_total: 3, accepted: 1, review: 0, unresolved: 1, non_monetary: 1, non_transaction: 0, auxiliary: 0, reason_counts: {}, currency_totals: {}, members: [], review_examples: [] } }) };
    vi.mocked(client.preview).mockResolvedValue(classified);
    render(<ImportDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={new AbortController().signal} onClose={vi.fn()} onImported={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], preview.filename)] } });
    await screen.findByRole('button', { name: '重新查询进度' });
    expect(screen.getByText(/^处理结果待核实。/)).toBeTruthy();
    expect(screen.queryByText(/会正常完成|自动处理已完成/)).toBeNull();
    expect(screen.getByRole('alert').className).toBe('warning-banner');
    expect(client.commit).toHaveBeenCalledOnce(); expect(client.job).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: '开始导入' })).toBeNull();
  });
});

describe('verified settlement display hints', () => {
  it.each(['done', 'error'] as const)('reads an actual %s outcome and rejects a late POST callback without guessing from the hint', async stage => {
    const client = clientFor(), imported = vi.fn();
    let rejectCommit!: (reason: Error) => void, resolveJob!: (value: ImportJob) => void;
    client.commit = vi.fn(() => new Promise<Awaited<ReturnType<FundsCaseClientV1['commit']>>>((_resolve, reject) => { rejectCommit = reject; }));
    client.job = vi.fn(() => new Promise<ImportJob>(resolve => { resolveJob = resolve; }));
    const signal = new AbortController().signal;
    const props = { target: { caseId: '1', name: '合成案件' }, client, scopeSignal: signal, onClose: vi.fn(), onImported: imported };
    const view = render(<ImportDialog {...props} />);
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], preview.filename)] } });
    fireEvent.click(await screen.findByRole('button', { name: '确认导入' }));
    view.rerender(<ImportDialog {...props} settlementHint={{ importId: 'abcdefabcdef', sequence: 1 }} />);
    expect(client.job).not.toHaveBeenCalled();
    view.rerender(<ImportDialog {...props} settlementHint={{ importId: preview.import_id, sequence: 2 }} />);
    await waitFor(() => expect(client.job).toHaveBeenCalledWith(preview.import_id, expect.any(AbortSignal)));
    expect(screen.queryByText('流水已写入当前案件')).toBeNull(); expect(screen.queryByText('合成原任务确认失败')).toBeNull();
    const terminal: ImportJob = { ...job, stage, done: 1, total: 1, message: stage === 'done' ? '完成' : '失败', error: stage === 'error' ? '合成原任务确认失败' : null,
      result: stage === 'done' ? { total: 1, ok: 1, skipped: 0, rows_dup: 0, batch_id: 'SYNTHETIC-BATCH', bad_examples: [], self_accounts: [], self_accounts_count: 0, main_matched: [], accounts_in_batch: 0, main_detected: [] } : null };
    await act(async () => resolveJob(terminal));
    await screen.findByText(stage === 'done' ? '流水已写入当前案件' : '合成原任务确认失败');
    await act(async () => rejectCommit(new Error('合成迟到的旧POST错误')));
    expect(screen.queryByText('合成迟到的旧POST错误')).toBeNull(); expect(screen.queryByRole('button', { name: '重新查询进度' })).toBeNull();
    view.rerender(<ImportDialog {...props} settlementHint={{ importId: preview.import_id, sequence: 3 }} />);
    expect(client.job).toHaveBeenCalledOnce(); expect(client.commit).toHaveBeenCalledOnce(); expect(client.repreview).not.toHaveBeenCalled();
    expect(imported).toHaveBeenCalledTimes(stage === 'done' ? 1 : 0);
  });
});
