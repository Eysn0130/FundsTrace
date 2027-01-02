import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { FeedbackSummary, ImportJob, ImportPreview, ImportSession } from '../../../contracts/api-v1';
import type { FundsCaseClientV1, FundsHostActionsV1 } from '../panel/host';
import { ImportDialog } from './ImportDialog';
import { ImportHistoryDialog } from './ImportHistoryDialog';

const feedback: FeedbackSummary = {
  profile: 'funds-trace-bank-feedback-v2', record_total: 6, transaction_total: 5, accepted: 2, review: 0, non_monetary: 1, unresolved: 1,
  non_transaction: 1, auxiliary: 1, reason_counts: { invalid_direction: 1 },
  currency_totals: { CNY: '9007199254740993.07', USD: '0.03' },
  review_examples: [], unresolved_examples: [{ member_path: 'synthetic/交易.txt', source_row: 4, reason_code: 'invalid_direction' }],
  members: [{ member_path: 'synthetic/交易.txt', role: 'transaction', sha256: 'a'.repeat(64), size_bytes: 40, encoding: 'gb18030', row_count: 5 },
    { member_path: 'synthetic/冻结.txt', role: 'freeze', sha256: 'b'.repeat(64), size_bytes: 20, encoding: 'gb18030', row_count: 1 }],
};
const preview: ImportPreview = {
  case_id: '1', import_id: 'SYN-IMPORT', filename: 'synthetic.zip', mode: 'B', columns: ['交易金额'], mapping: { amount: '交易金额' },
  self_accounts_in_file: [], stats: { total: 5, ok: 2, skipped: 3 }, feedback,
  preview: [{ trade_no: 'SYN-1', trade_time: '2026-01-01 10:00:00', payer_name: '', payer_account: 'SYN-A', payer_bank: '',
    payee_name: '', payee_account: '', payee_bank: '', amount: '9007199254740993.07', balance: null, currency: 'CNY',
    summary: '合成交易', channel: '', self_account: 'SYN-A', self_name: '合成本方',
    source_member: 'synthetic/交易.txt', source_row: 2, source_record_no: 1 }],
};
const result = (summary = feedback, ok = 2): NonNullable<ImportJob['result']> => ({ total: summary.transaction_total, ok, skipped: summary.transaction_total - summary.accepted, rows_dup: 0, batch_id: 'SYN-BATCH',
  bad_examples: [], self_accounts: [], self_accounts_count: 0, main_matched: [], accounts_in_batch: 0, main_detected: [],
  source_id: 'SYN-SOURCE', feedback: summary });
const clientFor = (value = preview): FundsCaseClientV1 => ({
  binding: { caseId: '1', scopeKey: 'synthetic', generation: 0 },
  stats: vi.fn(), flows: vi.fn(), preview: vi.fn(async () => value), repreview: vi.fn(async () => value),
  commit: vi.fn(async () => ({ case_id: '1', import_id: 'SYN-IMPORT', started: true })),
  job: vi.fn(async (): Promise<ImportJob> => ({ case_id: '1', import_id: 'SYN-IMPORT', stage: 'done', done: value.stats.ok, total: 3, message: '完成', error: null, result: result(value.feedback!, value.stats.ok) })),
  imports: vi.fn(), sources: vi.fn(), cleanup: vi.fn(),
});
function show(client: FundsCaseClientV1, options: { signal?: AbortSignal; resume?: ImportSession; actions?: FundsHostActionsV1 } = {}) {
  return render(<ImportDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={options.signal ?? new AbortController().signal}
    resume={options.resume} actions={options.actions} onClose={vi.fn()} onImported={vi.fn()} />);
}
async function upload() {
  fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'synthetic.zip', { type: 'application/zip' })] } });
  await viewResults(); await screen.findByText('银行反馈 ZIP · 已自动识别');
}

async function viewResults() {
  const button = await screen.findByRole('button', { name: '查看处理结果' });
  if (button) { await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false)); fireEvent.click(button); }
}

describe('bank feedback ZIP import dialog', () => {
  it('uses the same one-upload automatic commit for fixed bank feedback profiles', async () => {
    const client = clientFor({ ...preview, automatic: true } as ImportPreview);
    show(client); fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'synthetic.zip')] } });
    await screen.findByRole('status', { name: '导入完成' });
    expect(client.commit).toHaveBeenCalledOnce(); expect(client.repreview).not.toHaveBeenCalled();
    expect(client.commit).toHaveBeenCalledWith('SYN-IMPORT', { mode: 'B', mapping: preview.mapping, mark_accounts: [], self_accounts: [], material_group_id: expect.stringMatching(/^[a-f0-9]{32}$/) }, expect.any(AbortSignal));
  });
  it('accepts ZIP and shows fixed mapping, exact currencies and original row metadata without inventing counterparties', async () => {
    const client = clientFor(); show(client);
    expect(screen.getByLabelText('选择流水文件').getAttribute('accept')).toContain('.zip');
    await upload();
    expect(screen.queryByLabelText('流水文件类型')).toBeNull();
    expect(screen.queryByText('检查字段映射')).toBeNull();
    expect(screen.getByText(/字段映射与流水模式不可修改/)).toBeTruthy();
    expect(screen.getByText('9,007,199,254,740,993.07 CNY')).toBeTruthy();
    expect(screen.getByText('0.03 USD')).toBeTruthy();
    expect(screen.getByText('正式导入未识别收付标志：1 条')).toBeTruthy();
    expect(screen.queryByText('invalid_direction')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '返回数据预览' }));
    const rawPreview = screen.getByRole('region', { name: '数据预览，可上下左右滚动' });
    expect(within(rawPreview).getByRole('cell', { name: '2' }).getAttribute('title')).toContain('原始第 2 行 · 记录 1');
    const cells = within(rawPreview).getAllByRole('row')[1].querySelectorAll('td');
    expect(cells[3].textContent).toBe('—');
    expect(cells[4].textContent).toBe(''); expect(cells[6].textContent).toBe(''); expect(cells[7].textContent).toBe('');
    fireEvent.click(screen.getByRole('button', { name: '查看处理结果' }));
    expect(screen.getByText('冻结信息')).toBeTruthy();
    expect(screen.getByText(/来源已接纳流水金额合计.*非本次新增金额或净结算金额/)).toBeTruthy();
    expect(screen.getByText(/未计入资金流水的记录按规则保留来源和原因，无需逐条确认/)).toBeTruthy();
    expect(screen.getByText(/未计入不代表金额为零或没有发生交易/)).toBeTruthy();
    expect(screen.getByText('未计入记录的来源示例（前 1 条）').closest('details')?.open).toBe(false);
    expect(screen.queryByText(feedback.profile)).toBeNull();
    expect(screen.queryByText(/待复核|需复核|保存处置结果/)).toBeNull();
    expect(within(screen.getByText('银行反馈 ZIP · 已自动识别').closest('section')!).queryByText(/跳过/)).toBeNull();
    expect(client.repreview).not.toHaveBeenCalled();
  });

  it('completes an entirely unresolved source without financial adjudication and keeps its report and original ZIP available', async () => {
    const summary = { ...feedback, record_total: 3, transaction_total: 3, accepted: 0, non_monetary: 0, unresolved: 3, non_transaction: 0, auxiliary: 0, currency_totals: {} };
    const value = { ...preview, feedback: summary, preview: [], stats: { total: 3, ok: 0, skipped: 3 } };
    const client = clientFor(value), report = vi.fn(async () => {}), original = vi.fn(async () => {});
    const job = client.job;
    client.job = async (...args) => ({ ...await job(...args), source_available: true });
    show(client, { actions: { downloadImportReport: report, downloadSource: original } }); await upload();
    const save = screen.getByRole('button', { name: '开始导入' });
    expect((save as HTMLButtonElement).disabled).toBe(false); fireEvent.click(save);
    await screen.findByRole('status', { name: '导入完成' });
    expect(screen.queryByText('流水已写入当前案件')).toBeNull();
    expect(within(screen.getByRole('status')).queryByText(/跳过/)).toBeNull();
    expect(screen.getByText(/已保存 3 条记录 · 新增流水记录/)).toBeTruthy();
    expect(screen.getByText(/自动处理已完成，未计入资金流水的记录已保留来源和原因，无需逐条确认/)).toBeTruthy();
    expect(screen.queryByText(/待复核|需复核|保存处置结果/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '下载完整处理报告（JSON）' }));
    await waitFor(() => expect(report).toHaveBeenCalledWith({ sourceId: 'SYN-SOURCE', filename: 'feedback-SYN-SOURCE-dispositions.json' }, expect.any(AbortSignal)));
    await waitFor(() => expect((screen.getByRole('button', { name: '下载原始 ZIP' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: '下载原始 ZIP' }));
    await waitFor(() => expect(original).toHaveBeenCalledWith({ sourceId: 'SYN-SOURCE', filename: 'synthetic.zip' }, expect.any(AbortSignal)));
    expect(client.commit).toHaveBeenCalledWith('SYN-IMPORT', { mode: 'B', mapping: preview.mapping, mark_accounts: [], self_accounts: [], material_group_id: expect.stringMatching(/^[a-f0-9]{32}$/) }, expect.any(AbortSignal));
    expect(client.commit).toHaveBeenCalledOnce();
    expect(client.repreview).not.toHaveBeenCalled();
  });

  it('automatically saves both sides of a paired cancellation without adding effective funds or presenting a review gate', async () => {
    const summary: FeedbackSummary = { ...feedback, profile: 'funds-trace-bank-feedback-v3', record_total: 2, transaction_total: 2,
      accepted: 0, cancelled: 2, excluded_flows: 0, non_monetary: 0, unresolved: 0, non_transaction: 0, auxiliary: 0,
      reason_counts: { matched_cancellation: 2 }, currency_totals: {}, unresolved_examples: [], members: [{ ...feedback.members[0], row_count: 2 }] };
    const client = clientFor({ ...preview, feedback: summary, preview: [], stats: { total: 2, ok: 0, skipped: 2 } });
    show(client); await upload();
    expect(screen.getAllByText(/已配对冲正\/撤销 2 条（双方均不计有效资金）/).length).toBeGreaterThan(0);
    expect(screen.getByText('已配对冲正/撤销，双方均不计有效资金：2 条')).toBeTruthy();
    expect(screen.queryByText(/不自动抵扣或推定配对|待复核|需复核/)).toBeNull();
    expect(screen.queryByText(/留存来源流水未计入有效统计/)).toBeNull();
    const save = screen.getByRole('button', { name: '开始导入' });
    expect((save as HTMLButtonElement).disabled).toBe(false); fireEvent.click(save);
    await screen.findByRole('status', { name: '导入完成' });
    const status = screen.getByRole('status');
    expect(status.textContent).toContain('已保存 2 条记录 · 新增流水记录 0 条 · 重复 0 条');
    expect(status.textContent).toContain('导入时已配对冲正/撤销 2 条（双方均不计有效资金）');
    expect(status.textContent).toContain('无资金变动 0 条 · 未计入资金流水 0 条');
    expect(screen.queryByText(/留存来源流水未计入有效统计/)).toBeNull();
    expect(client.commit).toHaveBeenCalledOnce();
  });

  it('distinguishes zero new flows from retained historical flows excluded by a completed cancellation', async () => {
    const summary: FeedbackSummary = { ...feedback, profile: 'funds-trace-bank-feedback-v3', record_total: 8, transaction_total: 7,
      cancelled: 2, excluded_flows: 1, members: [{ ...feedback.members[0], row_count: 7 }, feedback.members[1]] };
    const source: ImportSession = { case_id: '1', import_id: 'SYN-IMPORT', filename: 'synthetic.zip', surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 1, request: null, result: result(summary, 0) };
    show(clientFor(), { resume: source });
    await screen.findByRole('status', { name: '导入完成' });
    expect(screen.getByRole('status').textContent).toContain('新增流水记录 0 条');
    expect(screen.getByText('本案有 1 条留存来源流水未计入有效统计。')).toBeTruthy();
    expect(screen.getByText(/普通退款按来源记账方向与金额处理/)).toBeTruthy();
  });

  it('adds one line to the finish view of an import redone after a stop, keeping its normal result', async () => {
    const source: ImportSession = { case_id: '1', import_id: 'SYN-IMPORT', filename: 'synthetic.zip', surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 2, resumed_after_restart: true, request: null, result: result() };
    show(clientFor(), { resume: source });
    await screen.findByRole('status', { name: '导入完成' });
    expect(screen.getByText('该导入曾因程序关闭中断，重启后已用保存的原文件自动完成，未重复入账。')).toBeTruthy();
    expect(screen.getByRole('status', { name: '导入完成' }).textContent).toContain('自动处理完成');
  });

  it('shows the line the service gives an import redone after an update', async () => {
    const updated = '该导入曾因程序关闭中断，重启后已按当前版本的读法用保存的原文件自动完成，未重复入账';
    const source: ImportSession = { case_id: '1', import_id: 'SYN-IMPORT', filename: 'synthetic.zip', surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 2, resumed_after_restart: true, resumed_notice: updated, request: null, result: result() };
    show(clientFor(), { resume: source });
    await screen.findByRole('status', { name: '导入完成' });
    expect(screen.getByText(`${updated}。`)).toBeTruthy();
    const client = clientFor(); client.imports = vi.fn(async () => ({ case_id: '1', items: [source] }));
    cleanup();
    render(<ImportHistoryDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={new AbortController().signal} onClose={vi.fn()} onOpen={vi.fn()} />);
    const article = (await screen.findByText('synthetic.zip')).closest('article')!;
    expect(within(article).getByText(`${updated}。`)).toBeTruthy();
  });

  it('disables missing host download actions and aborts an in-flight report when the case binding is revoked', async () => {
    const source: ImportSession = { case_id: '1', import_id: 'SYN-IMPORT', filename: 'synthetic.zip', surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 1, request: null, result: result() };
    const controller = new AbortController(); let reject: (reason: Error) => void = () => {};
    const report = vi.fn((_source, signal?: AbortSignal) => new Promise<void>((_resolve, no) => { reject = no; expect(signal?.aborted).toBe(false); }));
    show(clientFor(), { signal: controller.signal, resume: source, actions: { downloadImportReport: report } });
    await screen.findByRole('status', { name: '导入完成' }); await viewResults();
    expect((screen.getByRole('button', { name: '下载原始 ZIP' }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText('宿主未提供原件下载能力。')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '下载完整处理报告（JSON）' }));
    await waitFor(() => expect(report).toHaveBeenCalledOnce());
    act(() => controller.abort());
    expect(report.mock.calls[0][1]?.aborted).toBe(true);
    await act(async () => { reject(new Error('stale synthetic failure')); });
    expect(screen.queryByText('stale synthetic failure')).toBeNull();
  });

  it('keeps the report available when a historical original ZIP is unavailable', async () => {
    const source: ImportSession = { case_id: '1', import_id: 'SYN-IMPORT', filename: 'synthetic.zip', surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'cleaned', source_available: false, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 1, request: null, result: result() };
    show(clientFor(), { resume: source, actions: { downloadImportReport: vi.fn(async () => {}), downloadSource: vi.fn(async () => {}) } });
    await screen.findByRole('status', { name: '导入完成' }); await viewResults();
    expect((screen.getByRole('button', { name: '下载原始 ZIP' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: '下载完整处理报告（JSON）' }) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByText('原始 ZIP 已不可用；处理报告仍可用于追溯。')).toBeTruthy();
  });

  it('separates a fully duplicate write from the source accepted amounts and keeps classification counts explicit', async () => {
    const client = clientFor();
    client.job = vi.fn(async (): Promise<ImportJob> => ({ case_id: '1', import_id: 'SYN-IMPORT', stage: 'done', done: 2, total: 2, message: '完成', error: null,
      result: { ...result(), ok: 0, rows_dup: 2 } }));
    show(client); await upload(); fireEvent.click(screen.getByRole('button', { name: '开始导入' }));
    await screen.findByRole('status', { name: '导入完成' });
    const status = screen.getByText(/已保存 6 条记录 · 新增流水记录/);
    expect(status.textContent).toContain('新增流水记录 0 条 · 重复 2 条');
    expect(status.textContent).toContain('无资金变动 1 条 · 未计入资金流水 1 条 · 来源反馈 1 条 · 辅助资料 1 条');
    expect(screen.getByText('9,007,199,254,740,993.07 CNY')).toBeTruthy();
    expect(screen.getByText(/配对双方保留来源记录/)).toBeTruthy();
  });

  it('shows retained historical v1 review records as financially unresolved in history without presenting them as skipped', async () => {
    const historical = { ...feedback, profile: 'funds-trace-bank-feedback-v1', non_monetary: undefined, unresolved: undefined, review: 2,
      review_examples: [{ member_path: 'synthetic/交易.txt', source_row: 4, reason_code: 'negative_unknown' }], unresolved_examples: undefined };
    const record: ImportSession = { case_id: '1', import_id: 'SYN-IMPORT', filename: 'synthetic.zip', surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 1, request: null, result: result(historical) };
    const client = clientFor(); client.imports = vi.fn(async () => ({ case_id: '1', items: [record] }));
    render(<ImportHistoryDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={new AbortController().signal} onClose={vi.fn()} onOpen={vi.fn()} />);
    const article = (await screen.findByText('synthetic.zip')).closest('article')!;
    expect(within(article).getByText(/自动处理完成 · 已保存 6 条记录/)).toBeTruthy();
    expect(within(article).getByText(/无资金变动 0 条 · 含义未确定 2 条/)).toBeTruthy();
    expect(within(article).getByText(/原始记录已独立保留|记录已独立保留/)).toBeTruthy();
    expect(within(article).queryByText(/跳过|待复核|需复核/)).toBeNull();
    expect(within(article).getByRole('button', { name: '查看回执' })).toBeTruthy();
  });

  it('shows cancellation and historical exclusion counts separately in import history', async () => {
    const summary: FeedbackSummary = { ...feedback, profile: 'funds-trace-bank-feedback-v3', record_total: 8, transaction_total: 7,
      cancelled: 2, excluded_flows: 1, members: [{ ...feedback.members[0], row_count: 7 }, feedback.members[1]] };
    const record: ImportSession = { case_id: '1', import_id: 'SYN-IMPORT', filename: 'synthetic.zip', surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 1, request: null, result: result(summary, 0) };
    const client = clientFor(); client.imports = vi.fn(async () => ({ case_id: '1', items: [record] }));
    render(<ImportHistoryDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={new AbortController().signal} onClose={vi.fn()} onOpen={vi.fn()} />);
    const article = (await screen.findByText('synthetic.zip')).closest('article')!;
    expect(within(article).getByText(/新增流水记录 0 条 · 重复 0 条 · 导入时已配对冲正\/撤销 2 条（双方均不计有效资金）/)).toBeTruthy();
    expect(within(article).getByText('本案有 1 条留存来源流水未计入有效统计。')).toBeTruthy();
    expect(within(article).queryByText(/跳过|待复核|需复核/)).toBeNull();
  });

  it('shows the upgrade re-read above the records and marks the receipts it wrote', async () => {
    const record: ImportSession = { case_id: '1', import_id: 'SYN-REREAD', filename: 'synthetic.csv', surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 1, upgrade_reread: true, request: null, result: result() };
    const client = clientFor(); client.imports = vi.fn(async () => ({ case_id: '1', items: [record] }));
    client.reread = vi.fn(async () => ({ case_id: '1', generation: 1, state: 'reverted' as const, progress: null, summary: null, message: null,
      revert_available: false, revert_blocked: null, needs_review: [] }));
    render(<ImportHistoryDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={new AbortController().signal} onClose={vi.fn()} onOpen={vi.fn()} />);
    expect(await screen.findByText(/已退回升级前的修订/)).toBeTruthy();
    expect(await screen.findByText(/升级重读/, { selector: 'p' })).toBeTruthy();
  });

  it('names the files and sheets an import left out, past three how many more, and nothing without any', async () => {
    const table: NonNullable<ImportJob['result']>['table_summary'] = { profile: 'synthetic', record_total: 9, accepted: 2, unresolved: 7, non_monetary: 0,
      non_transaction: 0, auxiliary: 0, reason_counts: {}, currency_totals: {}, members: [], member_names: { 'raw.csv': '合成登记.csv' } };
    const failures = [{ member_path: 'raw.csv', reason: '未识别表头', rows: 3 }, { member_path: '网银.xls/worksheets/0002', reason: '网银.xls 第2张表：未识别表头', rows: 2 },
      { member_path: '说明.docx', reason: '文件损坏、加密或不是能识别的表格' }, { member_path: 'c.csv', reason: '未识别表头' }, { member_path: 'd.csv', reason: '未识别表头' }];
    const record = (name: string, count: number): ImportSession => ({ case_id: '1', import_id: `SYN-${count}`, filename: name, surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 1, request: null, result: { ...result(), feedback: undefined, table_summary: { ...table,
        record_total: count > 2 ? 10 : 9, reason_counts: count > 2 ? { intake_member_unreadable: 1, non_business_attachment: 1 } : {}, member_failures: failures.slice(0, count) } } });
    const client = clientFor(); client.imports = vi.fn(async () => ({ case_id: '1', items: [record('five.zip', 5), record('three.zip', 3), record('none.zip', 0)] }));
    render(<ImportHistoryDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={new AbortController().signal} onClose={vi.fn()} onOpen={vi.fn()} />);
    await screen.findByText('five.zip');
    const listed = (name: string) => within(screen.getByText(name).closest('article')!).queryAllByRole('listitem').map(entry => entry.textContent);
    const first = ['未导入：合成登记.csv（未识别表头）', '未导入：网银.xls 第2张表：未识别表头', '未导入：说明.docx（文件损坏、加密或不是能识别的表格）'];
    expect([listed('five.zip'), listed('three.zip'), listed('none.zip')]).toEqual([[...first, '另有 2 个未导入'], first, []]);
    // A file kept as one record is counted as a file, not among the records and undecided rows.
    const text = (name: string) => screen.getByText(name).closest('article')!.textContent;
    expect(text('five.zip')).toContain('已保存 8 条记录 · 4 个文件、1 个工作表未导入');
    expect(text('five.zip')).toContain('未接纳为流水 6 条（含义未确定 6 条）');
    expect(text('none.zip')).toContain('未接纳为流水 7 条（含义未确定 7 条）');
    expect(text('none.zip')).not.toContain('未导入');
  });

  it('names the place of a table whose heading is not known, and leaves its rows among the undecided ones', async () => {
    const table: NonNullable<ImportJob['result']>['table_summary'] = { profile: 'synthetic', record_total: 19, accepted: 2, unresolved: 17, non_monetary: 0,
      non_transaction: 0, auxiliary: 0, reason_counts: { ambiguous_region_header: 17 }, currency_totals: {}, member_names: { 'raw.csv': '合成流水.csv' },
      members: ['raw.csv', '网银.xlsx/worksheets/0002'].map(path => ({ member_path: path, role: 'table', sha256: '', size_bytes: 1, encoding: 'utf-8', row_count: 1 })),
      documents: [{ member_path: '网银.xlsx/worksheets/0002', sheet: '明细', unread_columns: [{ header_row: 1, column: 7, heading: '经办意见' }, { header_row: 1, column: 8, heading: '' }] }],
      unread_regions: [{ member_path: 'raw.csv', source_row: 10, rows: 9 }, { member_path: '网银.xlsx/worksheets/0002', source_row: 2, rows: 8 },
        { member_path: '网银.xlsx/worksheets/0002', source_row: 2, rows: 8, columns: [9, 15] }] };
    const record = (name: string, summary: typeof table): ImportSession => ({ case_id: '1', import_id: `SYN-${name}`, filename: name, surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 1, request: null, result: { ...result(), feedback: undefined, table_summary: summary } });
    const one = { ...table!, member_names: undefined, documents: [], members: [{ ...table!.members[0], member_path: 'table.csv' }], unread_regions: [{ member_path: 'table.csv', source_row: 10, rows: 9 }] };
    const client = clientFor(); client.imports = vi.fn(async () => ({ case_id: '1', items: [record('two.zip', table), record('one.csv', one)] }));
    render(<ImportHistoryDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={new AbortController().signal} onClose={vi.fn()} onOpen={vi.fn()} />);
    await screen.findByText('two.zip');
    const article = (name: string) => screen.getByText(name).closest('article')!;
    const listed = (name: string) => within(article(name)).queryAllByRole('listitem').map(entry => entry.textContent);
    expect(listed('two.zip')).toEqual(['未计入：合成流水.csv 第 10 行起 9 行（表头认不出）', '未计入：网银.xlsx 工作表「明细」第 2 行起 8 行（表头认不出）',
      '未计入：网银.xlsx 工作表「明细」第 2 行起 8 行的第 9 至 15 列（可能是并排的另一张表）']);
    expect(article('two.zip').textContent).toContain('未读取的列：网银.xlsx 工作表「明细」「经办意见」、第 8 列');
    expect(article('one.csv').textContent).not.toContain('未读取的列');
    expect(listed('one.csv')).toEqual(['未计入：第 10 行起 9 行（表头认不出）']);
    expect(article('two.zip').textContent).toContain('含义未确定 17 条');
    expect(article('two.zip').textContent).not.toContain('未导入');
  });

  it('says in one line that an import interrupted by the last stop completed at startup', async () => {
    const record: ImportSession = { case_id: '1', import_id: 'SYN-IMPORT', filename: 'synthetic.zip', surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 2, resumed_after_restart: true, request: null, result: result() };
    const client = clientFor(); client.imports = vi.fn(async () => ({ case_id: '1', items: [record, { ...record, import_id: 'SYN-OTHER', filename: 'other.zip', resumed_after_restart: false }] }));
    render(<ImportHistoryDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={new AbortController().signal} onClose={vi.fn()} onOpen={vi.fn()} />);
    const article = (await screen.findByText('synthetic.zip')).closest('article')!;
    expect(within(article).getByText('该导入曾因程序关闭中断，重启后已用保存的原文件自动完成，未重复入账。')).toBeTruthy();
    expect(within(article).getByText(/已尝试 2 次/)).toBeTruthy();
    const other = screen.getByText('other.zip').closest('article')!;
    expect(within(other).queryByText(/自动完成/)).toBeNull();
  });
});

describe('bank feedback members not imported', () => {
  it('names them in the list of imports, without what the system put into the ZIP', async () => {
    const summary: FeedbackSummary = { ...feedback, not_imported: [{ member_path: 'synthetic/坏.csv', reason: 'invalid_encoding' }, { member_path: 'synthetic/.DS_Store', reason: 'system_metadata' }] };
    const record: ImportSession = { case_id: '1', import_id: 'SYN-IMPORT', filename: 'synthetic.zip', surface: 'v1', mode: 'B', mapping: preview.mapping,
      stage: 'done', source_state: 'retained', source_available: true, recoverable: false, created_at: '2026-01-01T00:00:00Z', expires_at: null,
      error_code: null, attempt: 1, request: null, result: result(summary) };
    const client = clientFor(); client.imports = vi.fn(async () => ({ case_id: '1', items: [record] }));
    render(<ImportHistoryDialog target={{ caseId: '1', name: '合成案件' }} client={client} scopeSignal={new AbortController().signal} onClose={vi.fn()} onOpen={vi.fn()} />);
    const article = (await screen.findByText('synthetic.zip')).closest('article')!;
    expect(article.textContent).toContain('已保存 6 条记录 · 1 个文件未导入');
    expect(within(article).getByRole('list', { name: '未导入的文件' }).textContent).toBe('未导入：synthetic/坏.csv（反馈包内成员的编码无法识别）');
  });

  it('names each member not imported by its own reason and role', async () => {
    const notImported: FeedbackSummary = { ...feedback,
      reason_counts: { ...feedback.reason_counts, non_csv_member: 1, system_metadata: 1 },
      members: [...feedback.members,
        { member_path: 'synthetic/README', role: 'attachment', sha256: 'c'.repeat(64), size_bytes: 12, encoding: 'binary', row_count: 1 },
        { member_path: 'synthetic/.DS_Store', role: 'attachment', sha256: 'd'.repeat(64), size_bytes: 8, encoding: 'binary', row_count: 1 }],
      not_imported: [{ member_path: 'synthetic/README', reason: 'non_csv_member' }, { member_path: 'synthetic/.DS_Store', reason: 'system_metadata' }] };
    const value = { ...preview, feedback: notImported, automatic: true } as ImportPreview;
    const client = clientFor(value);
    client.job = vi.fn(async (): Promise<ImportJob> => ({ case_id: '1', import_id: 'SYN-IMPORT', stage: 'done', done: 2, total: 3, message: '完成', error: null,
      result: result(notImported, 2), member_results: [
        { member_path: 'synthetic/交易.txt', dispositions: { imported: 2, unresolved: 1, non_monetary: 1, non_transaction: 1 } },
        { member_path: 'synthetic/冻结.txt', dispositions: { auxiliary: 1 } },
        { member_path: 'synthetic/README', dispositions: { unresolved: 1 } },
        { member_path: 'synthetic/.DS_Store', dispositions: { auxiliary: 1 } }] }));
    show(client);
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'synthetic.zip')] } });
    await screen.findByRole('status', { name: '导入完成' });
    await viewResults();
    const summary = screen.getByText('包内来源文件与校验信息').closest('details')!;
    expect(within(summary).getAllByText('未导入成员')).toHaveLength(2);
    expect(screen.getByText('反馈包内的非 CSV 成员，未导入：1 条')).toBeTruthy();
    expect(screen.getByText('反馈包内的系统元数据文件，未作为来源资料导入：1 条')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '返回数据预览' }));
    fireEvent.keyDown(within(screen.getByRole('tree')).getByRole('treeitem', { name: /README/ }), { key: 'Enter' });
    const inspector = screen.getByRole('region', { name: '文件识别与预览，可上下滚动' });
    expect(within(inspector).getByText('反馈包内的非 CSV 成员，未导入')).toBeTruthy();
    fireEvent.keyDown(within(screen.getByRole('tree')).getByRole('treeitem', { name: /\.DS_Store/ }), { key: 'Enter' });
    expect(within(inspector).getByText('反馈包内的系统元数据文件，未作为来源资料导入')).toBeTruthy();
  });
});
