import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { StrictMode } from 'react';
import type { CaseStats, Flow, FlowPage, FundsProjection, ImportJob, ImportSession } from '../../../contracts/api-v1';
import { ApiError } from '../lib/api';
import { FundsPanel } from './FundsPanel';
import { FUNDS_PANEL_VERSION, type FundsCaseClientV1, type FundsHostActionsV1, type FundsPanelSessionV1 } from './host';

const stats = (id: string): CaseStats => ({ case_id: id, flows: 1, accounts: 2, batches: 1, amount_total: '9999999999999999.99', currency: 'CNY', amount_totals: [{ currency: 'CNY', amount: '9999999999999999.99' }] });
const flow = (id: string, tradeNo = `HOST-${id}`): Flow & { amount: string } => ({ case_id: id, id: '9007199254740993', batch_id: '9007199254740994', trade_no: tradeNo, trade_time: '2026-01-01 10:00:00', payer_account: '000HOST-A', payer_name: 'Synthetic host sender', payer_bank: '', payee_account: '000HOST-B', payee_name: 'Synthetic host recipient', payee_bank: '', amount: '9999999999999999.99', balance: null, currency: 'CNY', summary: 'Synthetic host record', channel: '', self_account: '', self_name: '' });
const page = (id: string, tradeNo?: string): FlowPage => ({ case_id: id, items: [flow(id, tradeNo)], total: 1, page: 1, page_size: 50 });
const mapping = { trade_time: '交易时间', payer_account: '付款账号', payee_account: '收款账号', amount: '金额' };
const record = (id: string, stage: ImportSession['stage'] = 'importing', surface: ImportSession['surface'] = 'v1'): ImportSession => ({ case_id: id, import_id: '0123456789abcdef0123456789abcdef', surface, filename: 'host-synthetic.csv', mode: 'A', mapping, stage, source_state: 'retained', created_at: '2026-01-01T10:00:00Z', expires_at: null, error_code: null, attempt: 1, source_available: true, recoverable: true, request: { mode: 'A', mapping, mark_accounts: [], self_accounts: [] }, result: null });

function deferred<T>() { let resolve!: (value: T) => void; let reject!: (reason: Error) => void; const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; }); return { promise, resolve, reject }; }

function session(id = '1', scopeKey = 'host-scope-one', generation = 0, overrides: Partial<FundsCaseClientV1> = {}, actions: FundsHostActionsV1 = {}) {
  const controller = new AbortController();
  const client: FundsCaseClientV1 = {
    binding: { caseId: id, scopeKey, generation }, stats: async () => stats(id), flows: async () => page(id),
    preview: async () => ({ case_id: id, import_id: record(id).import_id, filename: 'host-synthetic.csv', mode: 'A', columns: Object.values(mapping), mapping, stats: { total: 1, ok: 1, skipped: 0 }, preview: [flow(id)], self_accounts_in_file: [] }),
    repreview: async () => { throw new Error('Synthetic preview not requested'); },
    commit: async () => ({ case_id: id, import_id: record(id).import_id, started: true }),
    job: async () => ({ case_id: id, import_id: record(id).import_id, stage: 'importing', done: 0, total: 1, message: '处理中', result: null, error: null }),
    imports: async () => ({ case_id: id, items: [] }),
    sources: async (flowId, page = 1) => ({ case_id: id, flow_id: flowId, items: [], total: 0, page, page_size: 50 }),
    cleanup: async dryRun => ({ dry_run: dryRun, eligible: 0, deleted: 0, missing: 0, failed: 0, protected: 0, queued: 0 }),
    ...overrides,
  };
  const value: FundsPanelSessionV1 = { context: { caseId: id, name: `合成宿主案件${id}` }, scopeKey, generation, signal: controller.signal, client, actions };
  return { value, client, controller };
}
const host = (value: FundsPanelSessionV1 | null) => ({ version: FUNDS_PANEL_VERSION, session: value });

// Invoke the actual rendered callback to test the entry guard independently of DOM disabled handling.
function renderedClick(button: HTMLButtonElement) {
  const key = Object.keys(button).find(name => name.startsWith('__reactProps$'));
  if (!key) throw new Error('Rendered React button props are unavailable');
  const props = (button as unknown as Record<string, { onClick?: () => void }>)[key];
  if (typeof props.onClick !== 'function') throw new Error('Rendered button click handler is unavailable');
  return props.onClick;
}

describe('FundsPanel host isolation', () => {
  it('sends the range, currency and order to the service, shows the totals it returns for that range, and offers none of it to a host that does not answer with them', async () => {
    const dense = { ...stats('1'), flows: 3, amount_totals: [{ currency: 'CNY', amount: '300.00' }, { currency: '', amount: null }], currency_counts: [{ currency: 'CNY', count: 2 }, { currency: '', count: 1 }] };
    const flows = vi.fn(async () => ({ ...page('1'), cnt: 2, amount_totals: [{ currency: 'CNY', amount: '9999999999999999.99' }, { currency: '', amount: null }] }) as FlowPage);
    const bound = session('1', 'ranged', 0, { stats: async () => dense as CaseStats, flows });
    const view = render(<FundsPanel host={host(bound.value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect(view.container.querySelector('.scope-facts')).toBeNull();
    fireEvent.change(screen.getByLabelText('起始日期'), { target: { value: '2026-01-01' } });
    fireEvent.change(screen.getByLabelText('截止日期'), { target: { value: '2026-01-31' } });
    fireEvent.change(screen.getByLabelText('最低金额'), { target: { value: ' 0.10 ' } });
    fireEvent.change(screen.getByLabelText('最高金额'), { target: { value: '9007199254740993.01' } });
    expect(flows).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '查询' }));
    await waitFor(() => expect(flows).toHaveBeenLastCalledWith({ account: '', kw: '', page: 1, time_from: '2026-01-01', time_to: '2026-01-31', min_amount: '0.10', max_amount: '9007199254740993.01' }, expect.any(AbortSignal)));
    await waitFor(() => expect(view.container.querySelector('.scope-facts')!.textContent!.replace(/\s+/g, ' ')).toBe('2 笔9,999,999,999,999,999.99 CNY金额待定 未标注币种'));
    const time = screen.getByRole('columnheader', { name: '交易时间' }), amount = screen.getByRole('columnheader', { name: '交易金额' });
    fireEvent.click(within(time).getByRole('button'));
    await waitFor(() => expect(flows).toHaveBeenLastCalledWith(expect.objectContaining({ sort: 'time_asc', time_from: '2026-01-01' }), expect.any(AbortSignal)));
    await waitFor(() => expect(screen.getByRole('columnheader', { name: '交易时间' }).getAttribute('aria-sort')).toBe('ascending'));
    fireEvent.click(within(amount).getByRole('button'));
    await waitFor(() => expect(flows).toHaveBeenLastCalledWith(expect.objectContaining({ sort: 'amount_desc', currency: 'CNY', page: 1 }), expect.any(AbortSignal)));
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.change(screen.getByRole('combobox', { name: '币种' }), { target: { value: '__none__' } });
    await waitFor(() => expect(flows).toHaveBeenLastCalledWith(expect.objectContaining({ sort: 'amount_desc', currency: '__none__' }), expect.any(AbortSignal)));
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.click(screen.getByRole('button', { name: '清除筛选' }));
    await waitFor(() => expect(flows).toHaveBeenLastCalledWith({ account: '', kw: '', page: 1 }, expect.any(AbortSignal)));
    view.unmount();
    // One currency in the totals can still meet another among source records: the order names its currency, keeps it through a query,
    // and a refused order leaves a way back, also after the panel is opened again from its saved draft.
    const single = vi.fn(async (filters: { sort?: string; currency?: string }) => {
      if (filters.sort?.startsWith('amount') && !filters.currency) throw new Error('所选范围有多个币种，按金额排序须指定币种');
      return { ...page('1'), cnt: 1, amount_totals: [{ currency: 'CNY', amount: '1.00' }] } as FlowPage;
    });
    const drafts = vi.fn();
    const one = render(<FundsPanel host={host(session('1', 'single', 0, { flows: single }).value)} workspace={{ onDraftChange: drafts }} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect(screen.queryByRole('combobox', { name: '币种' })).toBeNull();
    fireEvent.click(within(screen.getByRole('columnheader', { name: '交易金额' })).getByRole('button'));
    await waitFor(() => expect(single).toHaveBeenLastCalledWith({ account: '', kw: '', page: 1, sort: 'amount_desc', currency: 'CNY' }, expect.any(AbortSignal)));
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect((screen.getByRole('combobox', { name: '币种' }) as HTMLSelectElement).value).toBe('CNY');
    fireEvent.change(screen.getByLabelText('账号筛选'), { target: { value: 'A' } });
    fireEvent.click(screen.getByRole('button', { name: '查询' }));
    await waitFor(() => expect(single).toHaveBeenLastCalledWith({ account: 'A', kw: '', page: 1, sort: 'amount_desc', currency: 'CNY' }, expect.any(AbortSignal)));
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.change(screen.getByRole('combobox', { name: '币种' }), { target: { value: '' } });
    await waitFor(() => expect(single).toHaveBeenLastCalledWith({ account: 'A', kw: '', page: 1 }, expect.any(AbortSignal)));
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    const saved = drafts.mock.calls.at(-1)![0];
    expect(saved.currencies).toEqual(['CNY']);
    one.unmount();
    const stuck = { ...saved, account: '', filters: { account: '', kw: '', page: 1, sort: 'amount_desc' as const } };
    const again = render(<FundsPanel host={host(session('1', 'single-again', 0, { flows: single }).value)} workspace={{ initialDraft: stuck }} />);
    expect((await screen.findByRole('alert')).textContent).toContain('按金额排序须指定币种');
    fireEvent.click(screen.getByRole('button', { name: '清除筛选' }));
    await waitFor(() => expect(single).toHaveBeenLastCalledWith({ account: '', kw: '', page: 1 }, expect.any(AbortSignal)));
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    again.unmount();
    // A currency whose last record was withdrawn is still what the list is filtered by, and the choice says so.
    const gone = render(<FundsPanel host={host(session('1', 'withdrawn', 0, { flows: async () => ({ ...page('1'), items: [], total: 0, cnt: 0, amount_totals: [] }) as FlowPage }).value)}
      workspace={{ initialDraft: { account: '', keyword: '', filters: { account: '', kw: '', page: 1, currency: 'USD' } } }} />);
    await waitFor(() => expect((screen.getByRole('combobox', { name: '币种' }) as HTMLSelectElement).value).toBe('USD'));
    expect(await screen.findByText('没有符合筛选条件的流水')).toBeTruthy();
    gone.unmount();
    render(<FundsPanel host={host(session('1', 'plain-host', 0).value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect(screen.queryByLabelText('起始日期')).toBeNull();
    expect(screen.queryByRole('combobox', { name: '币种' })).toBeNull();
    expect(within(screen.getByRole('columnheader', { name: '交易金额' })).queryByRole('button')).toBeNull();
  });

  it('leads from the amounts whose direction is open to their rows, and comes back to the renewed figure', async () => {
    const answers = { ...stats('1'), undecided_groups: [{ currency: 'CNY', count: 1 }], undecided_rows: [{ currency: 'CNY', count: 1, amount: '1270.50' }], answered_rows: 0 };
    const row = { source_id: 'a'.repeat(32), record_no: 2, member_path: 'table.csv', source_row: 3, filename: '合成.csv', trade_time: '2026-03-02 10:00:00', amount: '1270.50', currency: 'CNY', summary: '转账', note: '原表没有可认定收付方向的依据', direction: null, party: { account: '', name: '' }, cells: [] };
    const read = vi.fn().mockResolvedValueOnce(answers).mockResolvedValue({ ...answers, undecided_groups: [], undecided_rows: [], answered_rows: 1 });
    const next = 'b'.repeat(32), bound = session('1', 'directions', 0, { stats: read, rowDirections: vi.fn(async () => ({ case_id: '1', page: 1, page_size: 50, total: 1, items: [row] })),
      answerRowDirections: vi.fn(async () => ({ case_id: '1', import_id: next, started: true })), job: vi.fn(async () => ({ case_id: '1', import_id: next, stage: 'done', done: 1, total: 1, message: '', result: null, error: null }) as unknown as ImportJob) });
    render(<FundsPanel host={host(bound.value)} />);
    fireEvent.click(await screen.findByRole('button', { name: '收付待定 1,270.50 CNY' }));
    fireEvent.change(await screen.findByRole('combobox', { name: '合成.csv原始第 3 行收付方向' }), { target: { value: 'in' } });
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    await waitFor(() => expect((screen.getByRole('button', { name: '关闭对话框' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: '关闭对话框' }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('button', { name: '收付待定 0' })));
  });

  it('offers the open rows too where every one of them counts meanwhile', async () => {
    const bound = session('1', 'counted', 0, { stats: vi.fn().mockResolvedValue({ ...stats('1'), undecided_groups: [], counted_rows: 2 }), rowDirections: vi.fn() });
    render(<FundsPanel host={host(bound.value)} />);
    await screen.findByRole('button', { name: '收付待定 已计入 2 条' });
  });

  it('leads from the files whose currency is open to the answer, and comes back to the renewed count', async () => {
    const read = vi.fn().mockResolvedValueOnce({ ...stats('1'), undecided_groups: [], currency_files: { waiting: 1, answered: 0 } }).mockResolvedValue({ ...stats('1'), undecided_groups: [], currency_files: { waiting: 0, answered: 1 } });
    const item = { source_id: 'a'.repeat(32), member_path: 'table.csv', source_row: 4, filename: '合成.csv', account: '62000001', rows: 3, proven: 'USD', value: null };
    const bound = session('1', 'currencies', 0, { stats: read, currencyQuestions: vi.fn(async () => ({ case_id: '1', currencies: ['USD'], items: [item] })),
      answerImport: vi.fn(async () => ({ case_id: '1', import_id: item.source_id, started: false })) });
    render(<FundsPanel host={host(bound.value)} />);
    fireEvent.click(await screen.findByRole('button', { name: '币种待定 1 组' }));
    fireEvent.change(await screen.findByRole('combobox', { name: '合成.csv · table.csv 62000001币种' }), { target: { value: 'USD' } });
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    await waitFor(() => expect((screen.getByRole('button', { name: '关闭对话框' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: '关闭对话框' }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('button', { name: '币种待定 0 组' })));
  });

  it('says how many files were not read apart from undecided rows, and nothing when all were read', async () => {
    const facts = async (id: string, cover: object) => {
      const view = render(<FundsPanel host={host(session('1', id, 0, { stats: async () => ({ ...stats('1'), import_coverage: { scope: 'source_reported_flows', non_monetary_records: 0,
        financial_interpretation_complete: false, ...cover } }) as CaseStats }).value)} />);
      await screen.findByRole('button', { name: '核对流水 HOST-1' });
      const text = within(view.container.querySelector('.case-facts') as HTMLElement).getByText('导入批次').parentElement!.querySelector('small')?.textContent;
      view.unmount();
      return text;
    };
    expect(await facts('file', { unresolved_records: 1, unread_files: 1, unread_file_records: 1 })).toBe('1 个文件未导入');
    expect(await facts('both', { unresolved_records: 4, unread_files: 2, unread_sheets: 1, unread_file_records: 1 })).toBe('2 个文件、1 个工作表未导入 · 未解读 3');
    expect(await facts('rows', { unresolved_records: 3 })).toBe('未解读 3');
    expect(await facts('none', { unresolved_records: 0 })).toBeUndefined();
  });

  it('leads with what is certain, sets what is open beside it by number and amount, and confirms nothing while the books are compared', async () => {
    const part = (cnt: number, amount: string, usd: string | null) => ({ cnt, amount_totals: [{ currency: 'CNY', amount, count: cnt - 1 }, { currency: 'USD', amount: usd, count: 1 }] });
    const split = { state: 'settled', confirmed: part(8, '36600.00', '5.00'), open: { cnt: 6, amount_totals: [{ currency: 'CNY', amount: '9999999999999999.99', count: 6 }] } };
    const counted = { ...stats('1'), flows: 14, amount_totals: [{ currency: 'CNY', amount: '57200.00' }, { currency: 'USD', amount: '5.00' }], currency_counts: [{ currency: 'CNY', count: 13 }, { currency: 'USD', count: 1 }] };
    const open = async (id: string, certainty: unknown) => {
      const items = [{ ...flow('1'), undecided: true }, { ...flow('1', 'HOST-SURE'), id: '7' }];
      const view = render(<FundsPanel host={host(session('1', id, 0, { stats: async () => ({ ...counted, certainty }) as CaseStats,
        flows: async () => ({ ...page('1'), items, total: 2, cnt: 14, amount_totals: counted.amount_totals, certainty }) as FlowPage }).value)}
        workspace={{ initialDraft: { account: 'A', keyword: '', filters: { account: 'A', kw: '', page: 1 } } }} />);
      await screen.findByRole('button', { name: '核对流水 HOST-1' });
      const text = (selector: string) => view.container.querySelector(selector)!.textContent!.replace(/\s+/g, ' ');
      return { view, count: text('.case-facts > div'), money: text('.money-fact'), listed: text('.scope-facts') };
    };
    const settled = await open('split', split);
    expect(settled.count).toBe('有效交易笔数8 笔待认定 6 笔');
    expect(settled.money).toBe('交易金额合计36,600.00 CNY7 笔5.00 USD1 笔待认定 6 笔 9,999,999,999,999,999.99 CNY');
    expect(settled.listed).toBe('8 笔36,600.00 CNY5.00 USD待认定 6 笔 9,999,999,999,999,999.99 CNY');
    // The row in question is marked, the other is not.
    expect(screen.getByRole('img', { name: '待认定' }).closest('tr')!.querySelector('button')!.getAttribute('aria-label')).toBe('核对流水 HOST-1');
    settled.view.unmount();
    for (const state of ['pending', 'failed']) {
      const running = await open(state, { state, confirmed: null, open: null });
      expect([running.count, running.money, running.listed]).toEqual(['有效交易笔数14 笔待重新核对', '交易金额合计57,200.00 CNY13 笔5.00 USD1 笔待重新核对', '14 笔57,200.00 CNY5.00 USD待重新核对']);
      running.view.unmount();
    }
    // Without a question the figures stand alone, as before.
    const none = await open('none', { state: 'settled', confirmed: { cnt: 14, amount_totals: counted.amount_totals }, open: { cnt: 0, amount_totals: [] } });
    expect([none.count, none.money]).toEqual(['有效交易笔数14 笔', '交易金额合计57,200.00 CNY13 笔5.00 USD1 笔']);
  });

  it('lists the period, pending groups and per-currency counts only when the service gives them, and never turns an unknown amount into zero', async () => {
    const dense = { ...stats('1'), flows: 3, tmin: '2026-01-01 10:00:00', tmax: '2026-01-28 10:55:00', undecided_groups: [{ currency: 'CNY', count: 2 }, { currency: '', count: 1 }],
      amount_totals: [{ currency: 'CNY', amount: '9999999999999999.99' }, { currency: 'USD', amount: null }], currency_counts: [{ currency: 'CNY', count: 2 }, { currency: 'USD', count: 1 }] };
    const bound = session('1', 'dense', 0, { stats: async () => dense as CaseStats });
    const view = render(<FundsPanel host={host(bound.value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    const facts = view.container.querySelector('.case-facts')!;
    expect([...within(facts as HTMLElement).getByText('待认定组数').nextElementSibling!.children].map(node => node.textContent)).toEqual(['2 CNY', '1 未标注币种']);
    const money = [...facts.querySelectorAll('.money-fact .currency-total')].map(node => node.textContent!.replace(/\s+/g, ' '));
    expect(within(facts as HTMLElement).getByText('交易时间范围').nextElementSibling?.textContent).toBe('2026-01-01 10:00:00 – 2026-01-28 10:55:00');
    expect(within(facts as HTMLElement).queryByText('待重新核对')).toBeNull();
    expect(money).toEqual(['9,999,999,999,999,999.99 CNY2 笔', '金额待定 USD1 笔']);
    view.unmount();
    const dated = render(<FundsPanel host={host(session('1', 'dated', 0, { stats: async () => ({ ...dense, tmin: '2026-01-01 00:00:00' }) as CaseStats }).value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect(within(dated.container.querySelector('.case-facts') as HTMLElement).getByText('交易时间范围').nextElementSibling?.textContent).toBe('2026-01-01 – 2026-01-28 10:55:00');
    dated.unmount();
    const settled = render(<FundsPanel host={host(session('1', 'settled', 0, { stats: async () => ({ ...dense, undecided_groups: [], unjudged_files: 2 }) as CaseStats }).value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect(within(settled.container.querySelector('.case-facts') as HTMLElement).getByText('待认定组数').nextElementSibling?.textContent).toBe('0');
    expect(within(settled.container.querySelector('.case-facts') as HTMLElement).getByText('待重新核对').nextElementSibling?.textContent).toBe('2 份文件');
    settled.unmount();
    const unknown = render(<FundsPanel host={host(session('1', 'unknown', 0, { stats: async () => ({ ...dense, undecided_groups: null }) as CaseStats }).value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect(unknown.container.querySelector('.case-facts')!.textContent).not.toMatch(/待认定组数/);
    unknown.unmount();
    const plain = session('1', 'plain', 0);
    const old = render(<FundsPanel host={host(plain.value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect(old.container.querySelector('.case-facts')!.textContent).not.toMatch(/待认定组数|交易时间范围|\d 笔\s*$/);
    expect(old.container.querySelector('.currency-total')!.textContent!.replace(/\s+/g, ' ')).toBe('9,999,999,999,999,999.99 CNY');
  });

  it('reads the case again by itself once its books are compared, and asks nothing when none are', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const settled = { ...stats('1'), flows: 60 } as CaseStats, waiting = { ...settled, flows: 120, unjudged_files: 2, ledgers_pending: true } as CaseStats;
      const read = vi.fn().mockResolvedValueOnce(waiting).mockResolvedValueOnce(waiting).mockRejectedValueOnce(new Error('offline')).mockResolvedValue(settled);
      const view = render(<FundsPanel host={host(session('1', 'pending', 0, { stats: read }).value)} />);
      expect((await screen.findByText('待重新核对')).nextElementSibling?.textContent).toBe('2 份文件');
      await vi.advanceTimersByTimeAsync(2100);
      expect(read).toHaveBeenCalledTimes(2);
      expect(screen.getByText('待重新核对')).toBeTruthy();
      await vi.advanceTimersByTimeAsync(4200);
      await waitFor(() => expect(screen.queryByText('待重新核对')).toBeNull());
      await screen.findByText('60 笔');
      const calls = read.mock.calls.length;
      await vi.advanceTimersByTimeAsync(60000);
      expect(read).toHaveBeenCalledTimes(calls);
      view.unmount();
    } finally { vi.useRealTimers(); }
  });

  it('starts a comparison that broke off again, once, and keeps the focus in its place', async () => {
    const failed = { ...stats('1'), flows: 120, unjudged_files: 2, certainty: { state: 'failed', confirmed: null, open: null } } as CaseStats;
    const waiting = { ...failed, ledgers_pending: true, certainty: { state: 'pending', confirmed: null, open: null } } as CaseStats;
    let started!: () => void;
    const compareLedgers = vi.fn(() => new Promise<void>(resolve => { started = resolve; }));
    const read = vi.fn().mockResolvedValueOnce(failed).mockResolvedValue(waiting);
    const view = render(<FundsPanel host={host(session('1', 'again', 0, { stats: read, compareLedgers }).value)} />);
    const button = await screen.findByRole('button', { name: '重新核对' });
    expect(button.title).toBe('大案可能需要较长时间');
    button.focus(); fireEvent.click(button); fireEvent.click(button);
    expect(compareLedgers).toHaveBeenCalledTimes(1);
    await act(async () => { started(); });
    await waitFor(() => expect(screen.queryByRole('button', { name: '重新核对' })).toBeNull());
    await waitFor(() => expect(document.activeElement?.textContent).toBe('2 份文件'));
    view.unmount();
    // A small case is compared before the summary is asked for: its row has gone.
    const quick = render(<FundsPanel host={host(session('1', 'quick', 0, { stats: vi.fn().mockResolvedValueOnce(failed).mockResolvedValue(stats('1')), compareLedgers: async () => {} }).value)} />);
    const press = await screen.findByRole('button', { name: '重新核对' });
    press.focus(); fireEvent.click(press);
    await waitFor(() => expect(document.activeElement?.getAttribute('aria-label')).toBe('案件汇总'));
    expect(screen.queryByText('待重新核对')).toBeNull();
    quick.unmount();
  });

  it('offers no new comparison while one runs or where the host has none, and drops an answer that comes after a switch', async () => {
    const failed = { ...stats('1'), certainty: { state: 'failed', confirmed: null, open: null } } as CaseStats;
    const none = render(<FundsPanel host={host(session('1', 'none', 0, { stats: async () => failed }).value)} />);
    await screen.findByText('未完成');
    expect(screen.queryByRole('button', { name: '重新核对' })).toBeNull();
    none.unmount();
    let started!: () => void;
    const first = session('1', 'first', 0, { stats: vi.fn(async () => failed), compareLedgers: () => new Promise<void>(resolve => { started = resolve; }) });
    const view = render(<FundsPanel host={host(first.value)} />);
    fireEvent.click(await screen.findByRole('button', { name: '重新核对' }));
    const reads = vi.mocked(first.value.client.stats).mock.calls.length;
    view.rerender(<FundsPanel host={host(session('2', 'second', 0, { stats: async () => stats('2') }).value)} />);
    await act(async () => { started(); });
    expect(vi.mocked(first.value.client.stats)).toHaveBeenCalledTimes(reads);
    expect(screen.queryByText('未完成')).toBeNull();
    view.unmount();
  });

  it('settles by itself where the comparison finds nothing and no figure changes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const counted = { ...stats('1'), flows: 60, unjudged_files: 0 } as CaseStats;
      const waiting = { ...counted, certainty: { state: 'pending', confirmed: null, open: null } } as CaseStats;
      const done = { ...counted, certainty: { state: 'settled', confirmed: { cnt: 60, amount_totals: counted.amount_totals }, open: { cnt: 0, amount_totals: [] } } } as CaseStats;
      const read = vi.fn().mockResolvedValueOnce(waiting).mockResolvedValue(done);
      const view = render(<FundsPanel host={host(session('1', 'nothing-found', 0, { stats: read }).value)} />);
      expect((await screen.findAllByText('待重新核对')).length).toBeGreaterThan(0);
      await vi.advanceTimersByTimeAsync(2100);
      await waitFor(() => expect(screen.queryByText('待重新核对')).toBeNull());
      const calls = read.mock.calls.length;
      await vi.advanceTimersByTimeAsync(60000);
      expect(read).toHaveBeenCalledTimes(calls);
      view.unmount();
    } finally { vi.useRealTimers(); }
  });

  it('shows the figures of a derived case while its books are still compared, and reads a refused page again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const earlier = { ...stats('1'), flows: 120, unjudged_files: 2, ledgers_pending: true, analysis_revision: 'r1' } as CaseStats;
      let now = earlier, refuse = false;
      const read = vi.fn(async () => now);
      const flows = vi.fn(async () => {
        if (refuse) throw new ApiError('case_waits', '后台正在核对本案流水，请稍后再试。', 409);
        return { ...page('1'), analysis_revision: now.analysis_revision, items: page('1').items.map(item => ({ ...item, analysis_revision: now.analysis_revision })) };
      });
      const view = render(<FundsPanel host={host(session('1', 'derived', 0, { stats: read, flows }).value)} />);
      await screen.findByText('120 笔');
      now = { ...earlier, flows: 60, analysis_revision: 'r2' };
      await vi.advanceTimersByTimeAsync(2100);
      await screen.findByText('60 笔');
      expect(screen.getByText('待重新核对')).toBeTruthy();
      refuse = true; now = { ...now, flows: 58, analysis_revision: 'r3' };
      await vi.advanceTimersByTimeAsync(2100);
      expect((await screen.findByRole('alert')).textContent).toContain('后台正在核对本案流水，请稍后再试。');
      refuse = false; now = { ...now, unjudged_files: 0, ledgers_pending: false };
      await vi.advanceTimersByTimeAsync(2100);
      await screen.findByText('58 笔');
      expect(screen.queryByRole('alert')).toBeNull();
      view.unmount();
    } finally { vi.useRealTimers(); }
  });

  it('opens the verification dialog from a row click', async () => {
    const bound = session('1', 'row-click', 0);
    render(<FundsPanel host={host(bound.value)} />);
    const row = (await screen.findByRole('button', { name: '核对流水 HOST-1' })).closest('tr')!;
    fireEvent.click(row.querySelector('td')!);
    expect(await screen.findByRole('dialog', { name: '流水核对' })).toBeTruthy();
  });

  it('shows unknown direction with the supplied own account and no transfer arrow', async () => {
    const item: Flow = { ...flow('1'), payer_account: '', payer_name: '', payee_account: '', payee_name: '',
      raw_self_account: 'SYN-OWN', amount: '12.34', source_ledger: {
        policy: 'source-ledger-unoriented-v1', signed_amount: '12.34', source_direction: '', self_account: 'SYN-OWN',
        direction: 'unknown', economic_effect: 'unknown', economic_amount: null, reported_status: 'success',
        source_id: 'SYN-SOURCE', member_path: 'SYN.csv', source_row: 2,
        balance_change: { status: 'unknown', difference: null, before: null, after: null, basis: null,
          reason: 'direction_unknown', source_id: 'SYN-SOURCE', previous_source_row: null } } };
    const bound = session('1', 'unknown-direction', 0, { flows: async () => ({ ...page('1'), items: [item] }) });
    render(<FundsPanel host={host(bound.value)} />);
    const button = await screen.findByRole('button', { name: '核对流水 HOST-1' });
    const row = button.closest('tr')!;
    expect(row.textContent).toContain('方向未提供 · 本方 SYN-OWN');
    expect(row.textContent).toContain('资金影响未确定');
    expect(row.querySelector('.flow-arrow')?.textContent).toBe('—');
    fireEvent.click(button);
    expect(within(await screen.findByRole('dialog', { name: '流水核对' })).getByText(/方向未提供 · 本方 SYN-OWN/)).toBeTruthy();
  });

  it('names every listed row that is not counted on its own, so that the counts add up to the list', async () => {
    const funds = (folded?: number) => ({ policy: 'evidence-bounded-funds-v1', status: 'bounded', observation_count: 5523, confirmed_event_count: 0,
      unresolved_observation_count: 5523, ...(folded ? { folded_observation_count: folded } : {}), count: { lower: 0, upper: 5475 }, totals: [] });
    const aside = (paired_count: number, zero_count = 0, unknown_effect_count = 0) => ({ count: paired_count + zero_count + unknown_effect_count, paired_count, zero_count, unknown_effect_count });
    const small = async (scope: string, values: object) => {
      const view = render(<FundsPanel host={host(session('1', scope, 0, { stats: async () => ({ ...stats('1'), flows: 5475, ...values }) as CaseStats }).value)} />);
      await screen.findByText(/^来源记录/);
      const text = view.container.querySelector('.case-facts small')!.textContent;
      view.unmount();
      return text;
    };
    expect(await small('paired', { funds: funds(48), source_ledger: aside(50) })).toBe('来源记录 5,523 条 · 对侧 48 条 · 已匹配抵销 50 条');
    expect(await small('all-kinds', { funds: funds(48), source_ledger: aside(50, 3, 1) })).toBe('来源记录 5,523 条 · 对侧 48 条 · 已匹配抵销 50 条 · 零额 3 条 · 资金影响未确定 1 条');
    expect(await small('none', { funds: funds(), source_ledger: aside(0) })).toBe('来源记录 5,523 条');
    expect(await small('older-service', { funds: funds() })).toBe('来源记录 5,523 条');
  });

  it('marks the second side of a payment in the list and in its details, and no other row', async () => {
    const row = (id: string, values: Partial<Flow>) => ({ ...flow('1', id), id, ...values });
    const items = [row('KEPT', { mirror_role: 'kept', mirror_peer_id: '2' }), row('SECOND', { mirror_role: 'folded', mirror_peer_id: '1' }),
      row('GROUP', { mirror_role: 'folded', mirror_peer_id: null }), row('SAME-SIDE', { same_side_role: 'folded', same_side_kept_id: '1' }), row('PLAIN', {})];
    const view = render(<FundsPanel host={host(session('1', 'second-side', 0, { flows: async () => ({ ...page('1'), items, total: 5 }) }).value)} />);
    const note = (id: string) => screen.getByRole('button', { name: `核对流水 ${id}` }).closest('tr')!.querySelector('.ledger-source')!.textContent;
    await screen.findByRole('button', { name: '核对流水 KEPT' });
    expect(screen.getByRole('columnheader', { name: '来源记账' })).toBeTruthy();
    expect(['KEPT', 'SECOND', 'GROUP', 'SAME-SIDE', 'PLAIN'].map(note)).toEqual(['', '对侧账本记录，与另一行为同一笔', '与对侧账本的几笔整组对应', '与另一行为同一笔', '']);
    fireEvent.click(screen.getByRole('button', { name: '核对流水 SECOND' }));
    expect(within(await screen.findByRole('dialog', { name: '流水核对' })).getByText('对侧账本记录，与另一行为同一笔')).toBeTruthy();
    view.unmount();
    render(<FundsPanel host={host(session('1', 'no-second-side', 0).value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect(screen.queryByRole('columnheader', { name: '来源记账' })).toBeNull();
  });

  it.each(['confirmed_event', 'observation'] as const)('keeps the null balance description accurate for %s', async granularity => {
    const item = { ...flow('1'), granularity, balance: null };
    const bound = session('1', 'balance-context', 0, { flows: async () => ({ ...page('1'), items: [item] }) });
    render(<FundsPanel host={host(bound.value)} />);
    fireEvent.click(await screen.findByRole('button', { name: '核对流水 HOST-1' }));
    const dialog = await screen.findByRole('dialog', { name: '流水核对' });
    expect(within(dialog).getByText('交易后余额').nextElementSibling?.textContent)
      .toBe(granularity === 'confirmed_event' ? '见各来源流水' : '未提供');
    expect(item.balance).toBeNull();
  });

  it('keeps the Chinese file selection area and footer append associated with the native input', async () => {
    const pending = deferred<Awaited<ReturnType<FundsCaseClientV1['preview']>>>();
    const bound = session('1', 'upload-label', 0, { preview: vi.fn(() => pending.promise) });
    render(<FundsPanel host={host(bound.value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.click(screen.getByRole('button', { name: '导入流水' }));
    const input = screen.getByLabelText<HTMLInputElement>('选择流水文件'), area = screen.getByRole('button', { name: '选择文件' });
    const choose = vi.spyOn(input, 'click'); fireEvent.click(area); expect(choose).toHaveBeenCalledOnce();
    const descriptions = input.getAttribute('aria-describedby')!.split(/\s+/).map(id => document.getElementById(id)?.textContent);
    expect(descriptions).toEqual(['Excel · CSV · PDF · ZIP · RAR',
      '多选文件顺序处理；需要资料相互关联时，请选择整个文件夹。']);
    expect(input.accept).toBe('.csv,.tsv,.txt,.dat,.xlsx,.xls,.xlsm,.et,.html,.htm,.docx,.pdf,.zip,.rar,.7z'); input.focus(); expect(document.activeElement).toBe(input);
    const file = new File(['synthetic'], '中文合成流水.csv', { type: 'text/csv' });
    fireEvent.change(input, { target: { files: [file] } });
    expect(input.disabled).toBe(false);
    const append = screen.getByRole('button', { name: '追加导入' });
    expect(append.closest('footer')).toBe(screen.getByRole('button', { name: '查看处理结果' }).closest('footer'));
    fireEvent.click(append); expect(choose).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('progressbar', { name: '中文合成流水.csv处理进度' }).hasAttribute('value')).toBe(false);
    expect(bound.client.preview).toHaveBeenCalledWith(file, expect.any(AbortSignal));
    await act(async () => pending.reject(new Error('合成解析失败')));
    expect(input.disabled).toBe(false); expect(screen.getByRole('alert').textContent).toContain('合成解析失败');
  });

  it('refreshes on reactivation and data revisions while retaining applied filters and unapplied drafts', async () => {
    const bound = session(); const flows = vi.spyOn(bound.client, 'flows');
    const { rerender } = render(<FundsPanel host={host(bound.value)} active revision={0} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.change(screen.getByLabelText('账号筛选'), { target: { value: 'APPLIED-ACCOUNT' } });
    fireEvent.click(screen.getByRole('button', { name: '查询' }));
    await waitFor(() => expect(flows).toHaveBeenLastCalledWith({ account: 'APPLIED-ACCOUNT', kw: '', page: 1 }, expect.any(AbortSignal)));
    fireEvent.change(screen.getByLabelText('账号筛选'), { target: { value: 'UNSUBMITTED-DRAFT' } });
    const before = flows.mock.calls.length;
    rerender(<FundsPanel host={host(bound.value)} active={false} revision={1} />);
    expect(flows).toHaveBeenCalledTimes(before);
    rerender(<FundsPanel host={host(bound.value)} active revision={1} />);
    await waitFor(() => expect(flows).toHaveBeenCalledTimes(before + 1));
    expect(flows).toHaveBeenLastCalledWith({ account: 'APPLIED-ACCOUNT', kw: '', page: 1 }, expect.any(AbortSignal));
    expect((screen.getByLabelText('账号筛选') as HTMLInputElement).value).toBe('UNSUBMITTED-DRAFT');
    rerender(<FundsPanel host={host(bound.value)} active revision={2} />);
    await waitFor(() => expect(flows).toHaveBeenCalledTimes(before + 2));
  });

  it('rejects a read that finishes after the panel is hidden', async () => {
    const pending = deferred<FlowPage>();
    const bound = session('1', 'active-scope', 0, { flows: () => pending.promise });
    const { rerender } = render(<FundsPanel host={host(bound.value)} active />);
    rerender(<FundsPanel host={host(bound.value)} active={false} />);
    await act(async () => pending.resolve(page('1', 'STALE-HIDDEN')));
    expect(screen.queryByRole('button', { name: '核对流水 STALE-HIDDEN' })).toBeNull();
    bound.client.flows = async () => page('1', 'FRESH-RETURN');
    rerender(<FundsPanel host={host(bound.value)} active />);
    await screen.findByRole('button', { name: '核对流水 FRESH-RETURN' });
  });

  it.each([
    { trigger: '导入记录', title: '导入记录' },
    { trigger: '导入流水', title: '导入流水' },
    { trigger: '核对流水 HOST-1', title: '流水核对' },
  ])('removes the $title dialog while inactive without revoking the session or losing the query draft', async ({ trigger, title }) => {
    const bound = session(); const { container, rerender } = render(<FundsPanel host={host(bound.value)} active />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.change(screen.getByLabelText('账号筛选'), { target: { value: '保留面板草稿' } });
    fireEvent.click(screen.getByRole('button', { name: trigger }));
    const dialog = await screen.findByRole('dialog', { name: title });
    rerender(<FundsPanel host={host(bound.value)} active={false} />);
    expect(container.querySelector('dialog[open]')).toBeNull(); expect(dialog.isConnected).toBe(false); expect(bound.controller.signal.aborted).toBe(false);
    rerender(<FundsPanel host={host(bound.value)} active />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect((screen.getByLabelText('账号筛选') as HTMLInputElement).value).toBe('保留面板草稿');
    if (title !== '流水核对') await screen.findByRole('dialog', { name: title });
    else expect(container.querySelector('dialog[open]')).toBeNull();
  });

  it('preserves a new upload preview, mode, edited mapping and main-account choices across inactive round trips', async () => {
    const bound = session(), parse = bound.client.preview;
    bound.client.preview = vi.fn(async (file, signal) => ({ ...await parse(file, signal), self_accounts_in_file: [{ account: '000HOST-A', name: '合成主账号', count: 1 }] }));
    const repreview = vi.spyOn(bound.client, 'repreview'), commit = vi.spyOn(bound.client, 'commit');
    const { container, rerender } = render(<FundsPanel host={host(bound.value)} active />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.click(screen.getByRole('button', { name: '导入流水' }));
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'host-synthetic.csv')] } });
    await screen.findByRole('button', { name: '确认导入' });
    fireEvent.click(screen.getByRole('checkbox', { name: /合成主账号/ }));
    fireEvent.change(screen.getByLabelText('流水文件类型'), { target: { value: 'B' } });
    fireEvent.change(screen.getByLabelText('映射本方账号'), { target: { value: '付款账号' } });
    for (let round = 0; round < 2; round++) {
      rerender(<FundsPanel host={host(bound.value)} active={false} />);
      expect(container.querySelector('dialog[open]')).toBeNull();
      rerender(<FundsPanel host={host(bound.value)} active />);
      expect(screen.getByRole('heading', { name: 'host-synthetic.csv' })).toBeTruthy();
      expect((screen.getByLabelText('流水文件类型') as HTMLSelectElement).value).toBe('B');
      expect((screen.getByLabelText('映射本方账号') as HTMLSelectElement).value).toBe('付款账号');
      expect((screen.getByRole('checkbox', { name: /合成主账号/ }) as HTMLInputElement).checked).toBe(false);
      expect((screen.getByRole('button', { name: '确认导入' }) as HTMLButtonElement).disabled).toBe(true);
      expect(screen.getByRole('button', { name: '按当前映射重新预览' })).toBeTruthy();
    }
    expect(bound.client.preview).toHaveBeenCalledOnce(); expect(repreview).not.toHaveBeenCalled(); expect(commit).not.toHaveBeenCalled();
  });

  it('uses only the injected current-case client and does not change standalone URL state', async () => {
    const before = window.location.href;
    const fetch = vi.spyOn(globalThis, 'fetch');
    const bound = session(); const statistics = vi.spyOn(bound.client, 'stats');
    const { container } = render(<FundsPanel host={host(bound.value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect(statistics).toHaveBeenCalledWith(expect.any(AbortSignal));
    expect(container.querySelector('.funds-trace.funds-panel > section.main-workspace')).toBeTruthy();
    expect(container.querySelector('main')).toBeNull();
    expect(container.querySelector('.sidebar')).toBeNull();
    expect(screen.queryByRole('button', { name: '新建案件' })).toBeNull();
    fireEvent.change(screen.getByLabelText('账号筛选'), { target: { value: '000HOST-A' } });
    fireEvent.click(screen.getByRole('button', { name: '查询' }));
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect(window.location.href).toBe(before);
    expect(fetch).not.toHaveBeenCalled();
    fetch.mockRestore();
  });

  it.each([{ scopeKey: 'host-scope-two', generation: 0 }, { scopeKey: 'host-scope-one', generation: 1 }])('clears dialogs and late responses when the same case is rebound to %o', async next => {
    const oldStats = deferred<CaseStats>(); const oldPage = deferred<FlowPage>();
    const oldSignals: AbortSignal[] = [];
    const first = session('1', 'host-scope-one', 0, {
      stats: signal => { oldSignals.push(signal!); return oldStats.promise; },
      flows: (_filters, signal) => { oldSignals.push(signal!); return oldPage.promise; },
    });
    const second = session('1', next.scopeKey, next.generation, { flows: async () => page('1', 'NEW-SCOPE') });
    const { rerender } = render(<FundsPanel host={host(first.value)} />);
    fireEvent.click(screen.getByRole('button', { name: '导入流水' }));
    expect(screen.getByRole('dialog', { name: '导入流水' })).toBeTruthy();
    rerender(<FundsPanel host={host(second.value)} />);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(oldSignals.every(signal => signal.aborted)).toBe(true);
    await screen.findByRole('button', { name: '核对流水 NEW-SCOPE' });
    await act(async () => { oldStats.resolve(stats('1')); oldPage.resolve(page('1', 'OLD-SCOPE')); });
    expect(screen.queryByRole('button', { name: '核对流水 OLD-SCOPE' })).toBeNull();
    expect(screen.getByRole('button', { name: '核对流水 NEW-SCOPE' })).toBeTruthy();
  });

  it('clears data and dialogs when the host revokes the current context signal', async () => {
    const bound = session(); const { container } = render(<FundsPanel host={host(bound.value)} />);
    fireEvent.click(await screen.findByRole('button', { name: '核对流水 HOST-1' }));
    expect(screen.getByRole('dialog')).toBeTruthy();
    await act(async () => bound.controller.abort());
    expect(screen.getByRole('heading', { name: '案件会话已撤销' })).toBeTruthy();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(container.textContent).not.toContain('999,999,999');
  });

  it('aborts in-flight progress and stops polling on context removal without claiming server cancellation', async () => {
    const pending = deferred<ImportJob>(); const signals: AbortSignal[] = [];
    const job = vi.fn((_id: string, signal?: AbortSignal) => { signals.push(signal!); return pending.promise; });
    const bound = session('1', 'poll-scope', 0, { imports: async () => ({ case_id: '1', items: [record('1')] }), job });
    const { rerender } = render(<FundsPanel host={host(bound.value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.click(screen.getByRole('button', { name: '导入记录' }));
    fireEvent.click(await screen.findByRole('button', { name: '查看进度' }));
    await waitFor(() => expect(job).toHaveBeenCalledOnce());
    rerender(<FundsPanel host={host(null)} />);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(signals[0].aborted).toBe(true);
    await act(async () => { pending.resolve({ case_id: '1', import_id: record('1').import_id, stage: 'importing', done: 1, total: 2, message: '仍在服务端运行', result: null, error: null }); await new Promise(resolve => setTimeout(resolve, 350)); });
    expect(job).toHaveBeenCalledOnce();
    expect(screen.getByRole('heading', { name: '未选择案件' })).toBeTruthy();
    expect(screen.queryByText('仍在服务端运行')).toBeNull();
  });

  it('keeps a new automatic import running while hidden and refreshes on reactivation without another write', async () => {
    const pending = deferred<ImportJob>();
    const table = { profile: 'funds-trace-table-v5', record_total: 1, accepted: 0, unresolved: 1,
      non_monetary: 0, non_transaction: 0, auxiliary: 0, reason_counts: { missing_amount: 1 },
      currency_totals: {}, members: [], unresolved_examples: [], documents: [], mapping_evidence: [] };
    const commit = vi.fn(async () => ({ case_id: '1', import_id: record('1').import_id, started: true }));
    const job = vi.fn(() => pending.promise), statistics = vi.fn(async () => stats('1'));
    const bound = session('1', 'automatic-retained', 0, { stats: statistics, commit, job,
      preview: async () => ({ case_id: '1', import_id: record('1').import_id, filename: 'host-synthetic.csv', mode: 'A',
        columns: Object.values(mapping), mapping, automatic: true, table_summary: table,
        stats: { total: 1, ok: 0, skipped: 1 }, preview: [], self_accounts_in_file: [] }) });
    const { rerender } = render(<FundsPanel host={host(bound.value)} active />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.click(screen.getByRole('button', { name: '导入流水' }));
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'host-synthetic.csv')] } });
    await waitFor(() => expect(job).toHaveBeenCalledOnce());
    rerender(<FundsPanel host={host(bound.value)} active={false} />);
    expect(screen.queryByRole('dialog')).toBeNull();
    await act(async () => pending.resolve({ case_id: '1', import_id: record('1').import_id, stage: 'done', done: 1, total: 1,
      message: '完成', error: null, result: { total: 1, ok: 0, skipped: 1, rows_dup: 0, batch_id: 'SYN-BATCH',
        bad_examples: [], self_accounts: [], self_accounts_count: 0, main_matched: [], accounts_in_batch: 0, main_detected: [], table_summary: table } }));
    expect(screen.queryByRole('dialog')).toBeNull(); expect(statistics).toHaveBeenCalledOnce();
    rerender(<FundsPanel host={host(bound.value)} active />);
    await screen.findByRole('status', { name: '导入完成' });
    await waitFor(() => expect(statistics).toHaveBeenCalledTimes(2));
    expect(commit).toHaveBeenCalledOnce(); expect(job).toHaveBeenCalledOnce();
    expect(screen.getByText(/已保存 1 条记录 · 新增流水记录/).textContent).toContain('新增流水记录 0 条');
  });

  it('does not start polling after an old in-flight commit returns following unmount', async () => {
    const pending = deferred<{ case_id: string; import_id: string; started: boolean }>();
    let commitSignal: AbortSignal | undefined;
    const job = vi.fn();
    const bound = session('1', 'write-scope', 0, { commit: (_id, _body, signal) => { commitSignal = signal; return pending.promise; }, job });
    const { unmount } = render(<FundsPanel host={host(bound.value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.click(screen.getByRole('button', { name: '导入流水' }));
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'host-synthetic.csv')] } });
    fireEvent.click(await screen.findByRole('button', { name: '确认导入' }));
    await waitFor(() => expect(commitSignal).toBeTruthy());
    unmount(); expect(commitSignal?.aborted).toBe(true);
    await act(async () => { pending.resolve({ case_id: '1', import_id: record('1').import_id, started: true }); });
    expect(job).not.toHaveBeenCalled();
  });

  it('disables missing host navigation and download capabilities with an explanation', async () => {
    const bound = session('1', 'no-actions', 0, {
      imports: async () => ({ case_id: '1', items: [record('1', 'error', 'legacy')] }),
      sources: async flowId => ({ case_id: '1', flow_id: flowId, total: 1, page: 1, page_size: 50, items: [{ source_id: '0123456789abcdef0123456789abcdef', filename: 'host-original.csv', sha256: 'a'.repeat(64), size_bytes: 10, mode: 'A', mapping, sheet: '', row_kind: 'csv_record', source_row: 2, parser_version: 'synthetic', disposition: 'imported', origin: 'upload', imported_at: '2026-01-01T10:00:00Z', source_available: true }] }),
    });
    render(<FundsPanel host={host(bound.value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    expect((screen.getByRole('button', { name: /打开 G6 图谱/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText('宿主未提供图谱导航能力。')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '导入记录' }));
    const legacy = await screen.findByRole('button', { name: /在 G6 工作区查看/ });
    expect((legacy as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText('宿主未提供旧版工作区导航。')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '返回流水核对' }));
    fireEvent.click(await screen.findByRole('button', { name: '核对流水 HOST-1' }));
    const download = await screen.findByRole('button', { name: /下载原始文件/ });
    expect((download as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText('宿主未提供原件下载能力。')).toBeTruthy();
  });

  it('changes only graph availability while navigation is pending without replacing the session or query draft', async () => {
    const openGraph = vi.fn(async (_signal?: AbortSignal) => {}), onDraftChange = vi.fn();
    const bound = session('1', 'navigation-presentation', 0, {}, { openGraph });
    const statistics = vi.spyOn(bound.client, 'stats'), flows = vi.spyOn(bound.client, 'flows');
    const readyWorkspace = { retained: true, navigationPending: false, onDraftChange };
    const pendingWorkspace = { ...readyWorkspace, navigationPending: true };
    const { rerender } = render(<FundsPanel host={host(bound.value)} workspace={readyWorkspace} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    const account = screen.getByLabelText<HTMLInputElement>('账号筛选');
    const keyword = screen.getByLabelText<HTMLInputElement>('摘要或流水号');
    const button = screen.getByRole<HTMLButtonElement>('button', { name: /进入画图/ });
    fireEvent.change(account, { target: { value: 'PENDING-ACCOUNT-DRAFT' } });
    fireEvent.change(keyword, { target: { value: 'PENDING-KEYWORD-DRAFT' } });
    const readSignal = statistics.mock.calls[0][0], draftCalls = onDraftChange.mock.calls.length;
    expect(button.disabled).toBe(false);
    rerender(<FundsPanel host={host(bound.value)} workspace={pendingWorkspace} />);
    expect(screen.getByLabelText('账号筛选')).toBe(account);
    expect(screen.getByLabelText('摘要或流水号')).toBe(keyword);
    expect(button.disabled).toBe(true);
    fireEvent.click(button);
    expect(openGraph).not.toHaveBeenCalled();
    expect(screen.getByRole<HTMLButtonElement>('button', { name: /导入流水/ }).disabled).toBe(false);
    expect(statistics).toHaveBeenCalledOnce(); expect(flows).toHaveBeenCalledOnce();
    expect(readSignal?.aborted).toBe(false); expect(bound.controller.signal.aborted).toBe(false);
    expect(onDraftChange).toHaveBeenCalledTimes(draftCalls);
    rerender(<FundsPanel host={host(bound.value)} workspace={readyWorkspace} />);
    expect(button.disabled).toBe(false);
    expect(account.value).toBe('PENDING-ACCOUNT-DRAFT'); expect(keyword.value).toBe('PENDING-KEYWORD-DRAFT');
    expect(statistics).toHaveBeenCalledOnce(); expect(flows).toHaveBeenCalledOnce();
    expect(readSignal?.aborted).toBe(false); expect(bound.controller.signal.aborted).toBe(false);
    expect(onDraftChange).toHaveBeenCalledTimes(draftCalls);
    await act(async () => { fireEvent.click(button); });
    expect(openGraph).toHaveBeenCalledOnce(); expect(openGraph.mock.calls[0][0]?.aborted).toBe(false);
  });

  it('guards the rendered graph action callback during navigation even when DOM disabled handling is bypassed', async () => {
    const openGraph = vi.fn(async (_signal?: AbortSignal) => {});
    const bound = session('1', 'navigation-entry-guard', 0, {}, { openGraph });
    const pendingWorkspace = { retained: true, navigationPending: true };
    const { rerender } = render(<FundsPanel host={host(bound.value)} workspace={pendingWorkspace} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    const button = screen.getByRole<HTMLButtonElement>('button', { name: /进入画图/ });
    await act(async () => renderedClick(button)());
    expect(openGraph).not.toHaveBeenCalled();
    const readyWorkspace = { ...pendingWorkspace, navigationPending: false };
    rerender(<FundsPanel host={host(bound.value)} workspace={readyWorkspace} />);
    await act(async () => renderedClick(button)());
    expect(openGraph).toHaveBeenCalledOnce(); expect(openGraph.mock.calls[0][0]?.aborted).toBe(false);
  });

  it('keeps an in-flight graph action busy and alive through navigation presentation changes', async () => {
    const gate = deferred<void>(); let received: AbortSignal | undefined;
    const openGraph = vi.fn((signal?: AbortSignal) => { received = signal; return gate.promise; });
    const bound = session('1', 'navigation-existing-action', 0, {}, { openGraph });
    const statistics = vi.spyOn(bound.client, 'stats'), flows = vi.spyOn(bound.client, 'flows');
    const readyWorkspace = { retained: true, navigationPending: false };
    const pendingWorkspace = { ...readyWorkspace, navigationPending: true };
    const { rerender } = render(<FundsPanel host={host(bound.value)} workspace={readyWorkspace} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    const button = screen.getByRole<HTMLButtonElement>('button', { name: /进入画图/ });
    fireEvent.click(button);
    expect(openGraph).toHaveBeenCalledOnce(); expect(button.disabled).toBe(true); expect(received?.aborted).toBe(false);
    rerender(<FundsPanel host={host(bound.value)} workspace={pendingWorkspace} />);
    expect(button.disabled).toBe(true); expect(received?.aborted).toBe(false);
    rerender(<FundsPanel host={host(bound.value)} workspace={readyWorkspace} />);
    expect(button.disabled).toBe(true); expect(received?.aborted).toBe(false);
    fireEvent.click(button); expect(openGraph).toHaveBeenCalledOnce();
    expect(statistics).toHaveBeenCalledOnce(); expect(flows).toHaveBeenCalledOnce();
    await act(async () => gate.resolve());
    expect(button.disabled).toBe(false);
    await act(async () => { fireEvent.click(button); });
    expect(openGraph).toHaveBeenCalledTimes(2);
  });

  it('preserves graph action errors across flag-only navigation updates and supports hosts without the flag', async () => {
    const openGraph = vi.fn(async () => { throw new Error('合成当前导航失败'); });
    const bound = session('1', 'navigation-error-presentation', 0, {}, { openGraph });
    const legacyWorkspace = { retained: true }, pendingWorkspace = { ...legacyWorkspace, navigationPending: true };
    const { rerender } = render(<FundsPanel host={host(bound.value)} workspace={legacyWorkspace} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    const button = screen.getByRole<HTMLButtonElement>('button', { name: /进入画图/ });
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toBe('合成当前导航失败');
    rerender(<FundsPanel host={host(bound.value)} workspace={pendingWorkspace} />);
    expect(screen.getByRole('alert')).toBe(alert); expect(alert.textContent).toBe('合成当前导航失败');
    const readyWorkspace = { ...legacyWorkspace, navigationPending: false };
    rerender(<FundsPanel host={host(bound.value)} workspace={readyWorkspace} />);
    expect(screen.getByRole('alert')).toBe(alert); expect(alert.textContent).toBe('合成当前导航失败');
    expect(button.disabled).toBe(false); expect(openGraph).toHaveBeenCalledOnce();
    expect(bound.controller.signal.aborted).toBe(false);
  });

  it('shows host action errors but discards a late error after the case changes', async () => {
    const pending = deferred<void>();
    const first = session('1', 'actions-one', 0, {}, { openGraph: () => pending.promise });
    const second = session('2', 'actions-two');
    const { rerender } = render(<FundsPanel host={host(first.value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.click(screen.getByRole('button', { name: /打开 G6 图谱/ }));
    rerender(<FundsPanel host={host(second.value)} />);
    await act(async () => pending.reject(new Error('旧宿主导航错误')));
    expect(screen.queryByText('旧宿主导航错误')).toBeNull();
    const failing = session('2', 'actions-three', 0, {}, { openGraph: async () => { throw new Error('当前宿主导航失败'); } });
    rerender(<FundsPanel host={host(failing.value)} />);
    fireEvent.click(screen.getByRole('button', { name: /打开 G6 图谱/ }));
    expect((await screen.findByRole('alert')).textContent).toContain('当前宿主导航失败');
  });

  it('immediately aborts the signal supplied to a non-HTTP host action before React cleanup', async () => {
    const gate = deferred<void>(); let received: AbortSignal | undefined; let sideEffects = 0;
    const openGraph = vi.fn((signal?: AbortSignal) => {
      received = signal;
      return gate.promise.then(() => { if (!signal?.aborted) sideEffects += 1; });
    });
    const bound = session('1', 'non-http-host', 0, {}, { openGraph });
    const { unmount } = render(<StrictMode><FundsPanel host={host(bound.value)} /></StrictMode>);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    const button = screen.getByRole('button', { name: /打开 G6 图谱/ });
    fireEvent.click(button);
    expect(received?.aborted).toBe(false);
    await act(async () => {
      bound.controller.abort();
      // No await/rerender/cleanup between host revocation and this assertion.
      expect(received?.aborted).toBe(true);
      button.click();
      expect(openGraph).toHaveBeenCalledOnce();
      gate.resolve();
      await Promise.resolve();
    });
    expect(sideEffects).toBe(0);
    unmount(); button.click(); expect(openGraph).toHaveBeenCalledOnce();
  });

  it('does not dispatch the next host query when revocation happens inside the preceding query', async () => {
    const flows = vi.fn(async () => page('1'));
    const bound = session('1', 'query-revocation', 0, { flows });
    let received: AbortSignal | undefined;
    bound.client.stats = async signal => { received = signal; bound.controller.abort(); return stats('1'); };
    render(<FundsPanel host={host(bound.value)} />);
    await screen.findByRole('heading', { name: '案件会话已撤销' });
    expect(received?.aborted).toBe(true);
    expect(flows).not.toHaveBeenCalled();
  });

  it('does not dispatch an enabled captured UI action after revocation or unmount', async () => {
    const openGraph = vi.fn(); const bound = session('1', 'old-handler', 0, {}, { openGraph });
    const { unmount } = render(<FundsPanel host={host(bound.value)} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    const button = screen.getByRole('button', { name: /打开 G6 图谱/ });
    expect((button as HTMLButtonElement).disabled).toBe(false);
    act(() => { bound.controller.abort(); button.click(); });
    expect(openGraph).not.toHaveBeenCalled();
    unmount(); button.click(); expect(openGraph).not.toHaveBeenCalled();
  });
});

describe('selected transaction summaries in existing panel', () => {
  it.each([true, false])('counts confirmed pairs once and keeps unresolved records, confirmed=%s', async exact => {
    const funds: FundsProjection = { policy:'evidence-bounded-funds-v1', status:exact ? 'exact' as const : 'bounded' as const, observation_count:2,
      confirmed_event_count:exact ? 1 : 0, unresolved_observation_count:exact ? 0 : 2, count:{lower:exact ? 1 : 0, upper:exact ? 1 : 2},
      totals:[{currency:'CNY',amount:exact ? '100.00' : null,lower:exact ? '100.00' : '0.00',upper:exact ? '100.00' : '200.00'}] };
    const total = exact ? '100.00' : '200.00';
    const statistics = vi.fn(async () => ({...stats('1'),flows:exact ? 1 : 2,amount_total:total,amount_totals:[{currency:'CNY',amount:total}],funds}));
    const flows = vi.fn(async () => ({...page('1'),funds, items:[{...flow('1'),amount:'100.00',balance:'73.25'}]}));
    const bound = session('1', 'funds-projection', 0, {stats:statistics, flows});
    const sources = vi.spyOn(bound.client,'sources');
    render(<FundsPanel host={host(bound.value)} />);
    await screen.findByRole('button', {name:'核对流水 HOST-1'});
    const summary = screen.getByLabelText('案件汇总');
    expect(summary.textContent).toContain(exact ? '1 笔' : '2 笔');
    expect(summary.textContent).toContain(`${total} CNY`);
    expect(summary.textContent).not.toMatch(/待核/);
    expect(screen.queryByLabelText('事件关联口径')).toBeNull();
    expect(within(screen.getByLabelText('流水明细')).getByRole('heading', {level:2}).textContent).toBe('交易明细 1');
    expect(statistics).toHaveBeenCalledTimes(1); expect(flows).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('button', {name:/本金|来源份额/})).toBeNull();
    fireEvent.click(screen.getByRole('button',{name:'核对流水 HOST-1'}));
    expect(await screen.findByRole('dialog',{name:'流水核对'})).toBeTruthy();
    expect(within(screen.getByRole('dialog',{name:'流水核对'})).getByText('73.25')).toBeTruthy();
    await waitFor(() => expect(sources).toHaveBeenCalledWith('9007199254740993',1,expect.any(AbortSignal)));
    expect(statistics).toHaveBeenCalledTimes(1); expect(flows).toHaveBeenCalledTimes(1);
  });
});

describe('FundsPanel feedback ports', () => {
  it.each(['ready', 'error'] as const)('reads and displays an exact older %s task without automatically previewing or writing', async stage => {
    const older = { ...record('1', stage), filename: `synthetic-older-${stage}.csv` };
    const recent = { ...record('1', 'done'), import_id: 'fedcba9876543210fedcba9876543210', filename: 'synthetic-recent.csv' };
    const imports = vi.fn(async (_signal: AbortSignal, importId?: string) => ({ case_id: '1', items: importId ? [older] : [recent] }));
    const bound = session('1', 'older-task', 0, { imports });
    const preview = vi.spyOn(bound.client, 'preview'), repreview = vi.spyOn(bound.client, 'repreview');
    const commit = vi.spyOn(bound.client, 'commit'), job = vi.spyOn(bound.client, 'job');
    render(<FundsPanel host={host(bound.value)} workspace={{ openImportRequest: { importId: older.import_id, sequence: 1 } }} />);
    const dialog = await screen.findByRole('dialog', { name: '导入记录' });
    expect(await within(dialog).findByText(older.filename)).toBeTruthy();
    expect(within(dialog).getByRole('button', { name: `继续导入 ${older.filename}` })).toHaveProperty('disabled', false);
    expect(imports).toHaveBeenCalledWith(expect.any(AbortSignal), older.import_id);
    expect(imports.mock.calls.every(([, importId]) => importId === older.import_id)).toBe(true);
    expect(preview).not.toHaveBeenCalled(); expect(repreview).not.toHaveBeenCalled();
    expect(commit).not.toHaveBeenCalled(); expect(job).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: '查看最近导入记录' }));
    expect(await screen.findByText(recent.filename)).toBeTruthy();
    expect(screen.queryByText(older.filename)).toBeNull();
    expect(imports.mock.calls.at(-1)).toHaveLength(1);
    expect(commit).not.toHaveBeenCalled(); expect(repreview).not.toHaveBeenCalled();
  });

  it.each(['missing', 'foreign', 'different', 'legacy'] as const)('does not substitute another record for an exact %s task', async kind => {
    const original = record('1', 'ready');
    const unexpected = { ...original, filename: 'SYN-DO-NOT-PUBLISH.csv',
      case_id: kind === 'foreign' ? '2' : '1',
      import_id: kind === 'different' ? 'fedcba9876543210fedcba9876543210' : original.import_id,
      surface: kind === 'legacy' ? 'legacy' as const : 'v1' as const };
    const imports = vi.fn(async () => ({ case_id: '1', items: kind === 'missing' ? [] : [unexpected] }));
    const bound = session('1', 'exact-task-boundary', 0, { imports });
    const preview = vi.spyOn(bound.client, 'preview'), commit = vi.spyOn(bound.client, 'commit');
    render(<FundsPanel host={host(bound.value)} workspace={{ openImportRequest: { importId: original.import_id, sequence: 1 } }} />);
    const dialog = await screen.findByRole('dialog', { name: '导入记录' });
    if (kind === 'foreign') await within(dialog).findByText('导入记录与当前案件不一致。');
    else await within(dialog).findByText('未找到可在此核对的本案导入记录。');
    expect(screen.queryByText(unexpected.filename)).toBeNull();
    expect(preview).not.toHaveBeenCalled(); expect(commit).not.toHaveBeenCalled();
  });

  it.each([true, false])('routes an unknown original import through its optional host port (%s)', hosted => {
    const port = { notify: vi.fn(), task: vi.fn() };
    const bound = session('1', 'feedback-scope', 1, { commit: vi.fn(async () => { throw new Error('合成提交回执丢失'); }) });
    const view = render(<FundsPanel host={host(bound.value)} feedback={hosted ? port : undefined} />);
    return (async () => {
      await screen.findByRole('button', { name: '核对流水 HOST-1' });
      fireEvent.click(screen.getByRole('button', { name: '导入流水' }));
      fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'synthetic.csv')] } });
      fireEvent.click(await screen.findByRole('button', { name: '确认导入' }));
      await screen.findByText('合成提交回执丢失');
      if (hosted) {
        await waitFor(() => expect(port.task).toHaveBeenCalledWith(expect.objectContaining({ id: `import:${record('1').import_id}`, status: 'unknown' })));
        expect(document.querySelector('.ff-dock')).toBeNull();
      } else {
        expect(await screen.findByText(/导入结果暂无法确认/)).toBeTruthy();
        expect(screen.getByRole('button', { name: '重新查询进度' })).toBeTruthy();
        expect(document.querySelector('.ff-entry,.ff-panel,.ff-dock')).toBeNull();
      }
      fireEvent.click(screen.getByRole('button', { name: '关闭进度' }));
      expect(screen.queryByRole('dialog', { name: '导入流水' })).toBeNull();
      expect(bound.client.commit).toHaveBeenCalledOnce();
      act(() => bound.controller.abort());
      expect(screen.queryByText('导入结果待核对')).toBeNull();
      view.unmount();
    })();
  });
});

describe('settlement hint lifetime', () => {
  it('never reopens a closed dialog or applies a previous hint to an explicit new attempt using the same import ID', async () => {
    const bound = session('1', 'settlement-lifetime', 1, {
      commit: vi.fn(async () => { throw new Error('合成提交未确认'); }),
      job: vi.fn(async (): Promise<ImportJob> => ({ case_id: '1', import_id: record('1').import_id, stage: 'error', done: 0, total: 1, message: '失败', error: '合成最新任务确认失败', result: null })),
    });
    const view = render(<FundsPanel host={host(bound.value)} workspace={{}} />);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
    fireEvent.click(screen.getByRole('button', { name: '导入流水' }));
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'synthetic.csv')] } });
    fireEvent.click(await screen.findByRole('button', { name: '确认导入' })); await screen.findByText('合成提交未确认');
    fireEvent.click(screen.getByRole('button', { name: '关闭进度' }));
    const hint = { importId: record('1').import_id, sequence: 1 };
    view.rerender(<FundsPanel host={host(bound.value)} workspace={{ importSettlement: hint }} />);
    expect(screen.queryByRole('dialog', { name: '导入流水' })).toBeNull(); expect(bound.client.job).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '导入流水' }));
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'synthetic.csv')] } });
    fireEvent.click(await screen.findByRole('button', { name: '确认导入' })); await screen.findByText('合成提交未确认');
    expect(bound.client.commit).toHaveBeenCalledTimes(2); expect(bound.client.job).not.toHaveBeenCalled();
    view.rerender(<FundsPanel host={host(bound.value)} workspace={{ importSettlement: { ...hint, sequence: 2 } }} />);
    await screen.findByText('合成最新任务确认失败');
    expect(bound.client.job).toHaveBeenCalledOnce(); expect(bound.client.commit).toHaveBeenCalledTimes(2);
    view.unmount();
  });
});

describe('one revision per ledger query', () => {
  it.each(['stats', 'flows'])('rereads both results when %s arrives from an earlier revision', async first => {
    const summary = deferred<CaseStats>(), details = deferred<FlowPage>();
    const readStats = vi.fn<FundsCaseClientV1['stats']>(async () => ({ ...stats('1'), analysis_revision: 'fresh' })).mockImplementationOnce(() => summary.promise);
    const empty = { ...page('1'), total: 0, items: [], analysis_revision: 'fresh' };
    const flows = vi.fn<FundsCaseClientV1['flows']>(async () => empty).mockImplementationOnce(() => details.promise);
    const bound = session('1', 'split', 1, { stats: readStats, flows });
    const filters = { account: 'APPLIED', kw: '', page: 1 };
    render(<FundsPanel host={host(bound.value)} workspace={{ initialDraft: { account: 'APPLIED', keyword: '', filters } }} />);
    await waitFor(() => expect(flows).toHaveBeenCalledOnce());
    fireEvent.change(screen.getByLabelText('账号筛选'), { target: { value: 'DRAFT' } });
    if (first === 'stats') {
      await act(async () => summary.resolve({ ...stats('1'), flows: 7, analysis_revision: 'old' }));
      await act(async () => details.resolve(empty));
    } else {
      await act(async () => details.resolve({ ...page('1', 'OLD'), analysis_revision: 'old' }));
      await act(async () => summary.resolve({ ...stats('1'), analysis_revision: 'fresh' }));
    }
    expect(readStats).toHaveBeenCalledTimes(2);
    expect(flows).toHaveBeenCalledTimes(2);
    expect(flows).toHaveBeenLastCalledWith(filters, expect.any(AbortSignal));
    expect(screen.getByLabelText<HTMLInputElement>('账号筛选').value).toBe('DRAFT');
    expect(screen.getByText('没有符合筛选条件的流水')).toBeTruthy();
    expect(document.querySelector('.case-facts')?.textContent).toContain('1 笔');
    expect(screen.queryByText('OLD')).toBeNull();
  });

  it('stops on persistent disagreement and retries the whole pair on request', async () => {
    let consistent = false;
    const bound = session('1', 'split', 1, {
      stats: async () => ({ ...stats('1'), analysis_revision: 'fresh' }),
      flows: async () => ({ ...page('1'), analysis_revision: consistent ? 'fresh' : 'old' }),
    });
    render(<FundsPanel host={host(bound.value)} />);
    const retry = await screen.findByRole('button', { name: '重新加载' });
    expect(document.querySelector('.case-facts')?.textContent).not.toContain('1 笔');
    expect(screen.queryByText('HOST-1')).toBeNull();
    consistent = true;
    fireEvent.click(retry);
    await screen.findByRole('button', { name: '核对流水 HOST-1' });
  });
});
