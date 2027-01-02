import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import type { Case, CaseStats, Flow, FlowPage, ImportPreview, ImportJob, ImportSession, ImportSessionList, FlowSource, FlowSourceList } from '../../contracts/api-v1';
import { App } from './App';
import { ApiError, type FundsApi } from './lib/api';
import { WORKSPACE_CHANNEL } from './standalone/workspaceBridge';
import * as feedbackModule from './feedback/Feedback';

const cases: Case[] = [{ id: '1', name: '合成案件甲', created_at: null }, { id: '2', name: '合成案件乙', created_at: null }];
const stats = (id: string): CaseStats => ({ case_id: id, flows: 1, accounts: 2, batches: 1, amount_total: '9999999999999999.99', currency: 'CNY', amount_totals: [{ currency: 'CNY', amount: '9999999999999999.99' }] });
const row = (id: string): Flow & { amount: string } => ({ id: '9007199254740993', case_id: id, batch_id: '9007199254740994', trade_no: `SYN-${id}`, trade_time: '2026-01-01 10:00:00', payer_name: `Synthetic ${id}`, payer_account: '000SYN-A', payer_bank: '', payee_name: 'Synthetic recipient', payee_account: '000SYN-B', payee_bank: '', amount: '9999999999999999.99', balance: null, currency: 'CNY', summary: 'Synthetic transfer', channel: '', self_account: '', self_name: '' });
const page = (id: string, items: Flow[] = [row(id)]): FlowPage => ({ case_id: id, items, total: items.length, page: 1, page_size: 50 });
const preview: ImportPreview = { case_id: '1', import_id: '0123456789ab', filename: 'synthetic.csv', mode: 'A', columns: ['交易时间', '付款账号', '收款账号', '交易金额'], mapping: { trade_time: '交易时间', payer_account: '付款账号', payee_account: '收款账号', amount: '交易金额' }, stats: { total: 1, ok: 1, skipped: 0 }, preview: [row('1')], self_accounts_in_file: [] };
const completed: ImportJob = { case_id: '1', import_id: preview.import_id, stage: 'done', done: 1, total: 1, message: '完成', error: null, result: { total: 1, ok: 1, skipped: 0, rows_dup: 0, batch_id: '10', bad_examples: [], self_accounts: [], self_accounts_count: 0, main_matched: [], accounts_in_batch: 2, main_detected: [] } };
const session = (overrides: Partial<ImportSession> = {}): ImportSession => ({ case_id: '1', import_id: preview.import_id, surface: 'v1', filename: preview.filename, mode: preview.mode, mapping: preview.mapping, stage: 'error', source_state: 'retained', created_at: '2026-01-01 10:00:00', expires_at: '2026-02-01 10:00:00', error_code: 'interrupted', attempt: 1, source_available: true, recoverable: true, request: { mode: preview.mode, mapping: preview.mapping, mark_accounts: [], self_accounts: ['SYN-DECLARED'] }, result: null, ...overrides });
const source = (overrides: Partial<FlowSource> = {}): FlowSource => ({ source_id: '0123456789abcdef0123456789abcdef', filename: 'source.csv', sha256: 'a'.repeat(64), size_bytes: 128, mode: 'A', mapping: preview.mapping, sheet: '', row_kind: 'csv_record', source_row: 6, parser_version: 'synthetic-v1', disposition: 'imported', origin: 'upload', imported_at: '2026-01-01 10:00:00', source_available: true, ...overrides });

function fakeApi(): FundsApi {
  return {
    cases: async () => ({ items: cases }), createCase: async name => ({ id: '3', name, created_at: null }),
    stats: async id => stats(id), flows: async id => page(id),
    preview: async () => preview, repreview: async () => preview,
    commit: async () => ({ case_id: '1', import_id: preview.import_id, started: true }), job: async () => completed,
    imports: async id => ({ case_id: id, items: [] }),
    sources: async (id, flowId, page = 1) => ({ case_id: id, flow_id: flowId, items: [], total: 0, page, page_size: 50 }),
    downloadSource: async () => {}, downloadImportReport: async () => {},
    cleanup: async (_id, dryRun = true) => ({ dry_run: dryRun, eligible: 0, deleted: 0, missing: 0, failed: 0, protected: 0, queued: 0 }),
  };
}

function deferred<T>() { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done; }); return { promise, resolve }; }

function embeddedHost() {
  const host = window as Window & { FundsAppNavigation?: { panelAccess: () => { canvasGeneration: number; writable: boolean } } };
  const access = { canvasGeneration: 1, revision: 0, writable: true };
  host.FundsAppNavigation = { panelAccess: () => access };
  const messages = vi.spyOn(window, 'postMessage').mockImplementation(() => {});
  const send = (data: Record<string, unknown>) => act(() => window.dispatchEvent(new MessageEvent('message', { origin: window.location.origin, source: window, data: { channel: WORKSPACE_CHANNEL, version: 1, ...data } })));
  const bind = (extra = {}) => send({ type: 'context', caseId: '1', name: '合成案件甲', generation: 1, retainedCaseIds: [], active: true, ...extra });
  const requests = () => messages.mock.calls.map(call => call[0]).filter(message => message.type === 'request');
  const answer = async (action: string, ok = true, error?: string) => {
    await waitFor(() => expect(requests().at(-1)?.action).toBe(action));
    const request = requests().at(-1)!; send({ type: 'result', requestId: request.requestId, ok, error }); return request;
  };
  const upload = async () => {
    fireEvent.click(screen.getByRole('button', { name: '导入流水' }));
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'synthetic.csv', { type: 'text/csv' })] } });
    fireEvent.click(await screen.findByRole('button', { name: '确认导入' }));
  };
  return { messages, send, bind, requests, answer, upload, access, close: () => { delete host.FundsAppNavigation; messages.mockRestore(); } };
}

describe('FundsTrace case workspace', () => {
  it('presents host navigation pending without recreating the same-case session, requests or query draft', async () => {
    const h = embeddedHost(), api = fakeApi();
    const stats = vi.spyOn(api, 'stats'), flows = vi.spyOn(api, 'flows');
    const openGraph = vi.fn(), actionsForCase = vi.fn(() => ({ openGraph }));
    try {
      render(<App api={api} actionsForCase={actionsForCase} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      const input = screen.getByLabelText('账号筛选');
      const graph = screen.getByRole('button', { name: '进入画图' }) as HTMLButtonElement;
      const statsSignal = stats.mock.calls[0][1], flowSignal = flows.mock.calls[0][2];
      expect(graph.disabled).toBe(false); // A host that omits the new field remains usable.
      fireEvent.change(input, { target: { value: 'UNSUBMITTED-NAVIGATION-DRAFT' } });
      for (const navigationPending of [true, false, true, false]) {
        await act(async () => h.bind({ navigationPending }));
        expect(graph.disabled).toBe(navigationPending);
        expect(screen.getByLabelText('账号筛选')).toBe(input);
        expect((input as HTMLInputElement).value).toBe('UNSUBMITTED-NAVIGATION-DRAFT');
        expect(stats).toHaveBeenCalledOnce(); expect(flows).toHaveBeenCalledOnce();
        expect(actionsForCase).toHaveBeenCalledOnce();
        expect(statsSignal?.aborted).toBe(false); expect(flowSignal?.aborted).toBe(false);
        expect(screen.queryByRole('heading', { name: '案件会话已撤销' })).toBeNull();
        if (navigationPending) {
          fireEvent.click(graph); expect(openGraph).not.toHaveBeenCalled();
          expect((screen.getByRole('button', { name: '导入流水' }) as HTMLButtonElement).disabled).toBe(false);
        }
      }
      fireEvent.click(graph); await waitFor(() => expect(openGraph).toHaveBeenCalledOnce());
    } finally { h.close(); }
  });

  it('accepts a pending target context as case-selection confirmation without an old-bound result', async () => {
    const h = embeddedHost(), api = fakeApi();
    try {
      render(<App api={api} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      fireEvent.click(screen.getByRole('button', { name: '合成案件乙' }));
      await waitFor(() => expect(h.requests().at(-1)?.action).toBe('select-case'));
      const selection = h.requests().at(-1)!;
      h.bind({ navigationPending: true });
      h.bind({ caseId: '2', name: '合成案件乙', generation: 2, navigationPending: true });
      await screen.findByRole('button', { name: '核对流水 SYN-2' });
      await waitFor(() => expect((screen.getByRole('button', { name: '合成案件甲' }) as HTMLButtonElement).disabled).toBe(false));
      expect((screen.getByRole('button', { name: '进入画图' }) as HTMLButtonElement).disabled).toBe(true);
      h.send({ type: 'result', requestId: selection.requestId, ok: false, error: '旧绑定结果不能恢复旧案件' });
      expect(screen.queryByText('旧绑定结果不能恢复旧案件')).toBeNull();
      expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('合成案件乙');
      h.bind({ caseId: '2', name: '合成案件乙', generation: 2, navigationPending: false });
      expect((screen.getByRole('button', { name: '进入画图' }) as HTMLButtonElement).disabled).toBe(false);
      expect(h.requests().filter(request => request.action === 'select-case')).toHaveLength(1);
    } finally { h.close(); }
  });

  it('sends every quick case choice, also back to the case shown, and stays quiet about the ones given up', async () => {
    const h = embeddedHost();
    try {
      render(<App api={fakeApi()} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      const choices = () => h.requests().filter(request => request.action === 'select-case');
      const first = screen.getByRole('button', { name: '合成案件甲' }), second = screen.getByRole('button', { name: '合成案件乙' });
      fireEvent.click(second); fireEvent.click(second);
      expect(choices().map(request => request.payload)).toEqual([{ caseId: '2' }]);
      await act(async () => { await Promise.resolve(); });
      fireEvent.click(first);
      expect(choices().map(request => request.payload)).toEqual([{ caseId: '2' }, { caseId: '1' }]);
      await act(async () => h.send({ type: 'result', requestId: choices()[0].requestId, ok: false, superseded: true, error: '合成让位' }));
      await act(async () => h.send({ type: 'result', requestId: choices()[1].requestId, ok: true }));
      expect(screen.queryByRole('alert')).toBeNull();
      expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('合成案件甲');
      expect((screen.getByRole('button', { name: '导入流水' }) as HTMLButtonElement).disabled).toBe(false);
      fireEvent.click(first); expect(choices()).toHaveLength(2);
    } finally { h.close(); }
  });

  it('keeps the case list in place while it is read again', async () => {
    const h = embeddedHost(), api = fakeApi(), read = api.cases;
    try {
      render(<App api={api} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      let answer = () => {};
      api.cases = vi.fn(signal => new Promise<void>(done => { answer = done; }).then(() => read(signal)));
      await act(async () => h.send({ type: 'cases-changed' }));
      expect(api.cases).toHaveBeenCalledOnce();
      fireEvent.click(screen.getByRole('button', { name: '合成案件乙' }));
      expect(h.requests().at(-1)).toMatchObject({ action: 'select-case', payload: { caseId: '2' } });
      await act(async () => answer());
      expect(screen.getByRole('button', { name: '合成案件乙' })).toBeTruthy();
    } finally { h.close(); }
  });

  it('keeps a refused case choice readable after the list it caused is read again', async () => {
    const h = embeddedHost(), api = fakeApi(), read = api.cases;
    try {
      render(<App api={api} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      fireEvent.click(screen.getByRole('button', { name: '合成案件乙' }));
      let answer = () => {};
      api.cases = vi.fn(signal => new Promise<void>(done => { answer = done; }).then(() => read(signal)));
      await act(async () => h.send({ type: 'cases-changed' }));
      await act(async () => h.send({ type: 'result', requestId: h.requests().at(-1)!.requestId, ok: false, error: '合成案件已不存在' }));
      await act(async () => answer());
      expect(screen.getByRole('alert').textContent).toContain('合成案件已不存在');
      api.cases = read; fireEvent.click(screen.getByRole('button', { name: '重新加载案件' }));
      expect(screen.queryByRole('alert')).toBeNull();
    } finally { h.close(); }
  });

  it('keeps a current operation error visible when the idle context precedes its result', async () => {
    const h = embeddedHost();
    try {
      render(<App api={fakeApi()} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      fireEvent.click(screen.getByRole('button', { name: '合成案件乙' }));
      await waitFor(() => expect(h.requests().at(-1)?.action).toBe('select-case'));
      const request = h.requests().at(-1)!;
      h.bind({ navigationPending: true }); h.bind({ navigationPending: false });
      h.send({ type: 'result', requestId: request.requestId, ok: false, error: '合成导航操作失败' });
      await screen.findByText('合成导航操作失败');
      await act(async () => { await Promise.resolve(); });
      expect(screen.getByRole('alert').textContent).toContain('合成导航操作失败');
      expect(h.requests().filter(message => message.action === 'select-case')).toHaveLength(1);
    } finally { h.close(); }
  });

  it('filters a case candidate without switching the current case until its existing open button is clicked', async () => {
    const api = fakeApi(); api.stats = vi.fn(api.stats);
    render(<App api={api} />); await screen.findByRole('button', { name: '核对流水 SYN-1' });
    const input = screen.getByLabelText('筛选案件');
    vi.spyOn(input, 'getBoundingClientRect').mockReturnValue({ x: 20, y: 100, left: 20, top: 100, right: 320, bottom: 132, width: 300, height: 32, toJSON: () => ({}) });
    // jsdom cannot render the browser's native popover top layer.
    input.parentElement?.querySelectorAll<HTMLElement>('[popover]').forEach(layer => Object.defineProperties(layer, {
      showPopover: { value: () => { layer.style.display = 'block'; } }, hidePopover: { value: () => { layer.style.display = 'none'; } },
    }));
    input.focus(); fireEvent.input(input, { target: { value: '合成案件' } });
    const option = await screen.findByRole('option', { name: /合成案件乙.*2/ });
    expect(screen.getByRole('button', { name: '合成案件甲' })).toBeTruthy();
    fireEvent.click(option);
    expect(screen.queryByRole('button', { name: '合成案件甲' })).toBeNull();
    expect(screen.getByRole('button', { name: '核对流水 SYN-1' })).toBeTruthy();
    expect(api.stats).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: '合成案件乙' }));
    await screen.findByRole('button', { name: '核对流水 SYN-2' });
    expect(api.stats).toHaveBeenLastCalledWith('2', expect.any(AbortSignal));
  });

  it('executes a free case keyword with its SVG button while IME draft input never filters or opens a case', async () => {
    const api = fakeApi(); api.stats = vi.fn(api.stats);
    render(<App api={api} />); await screen.findByRole('button', { name: '核对流水 SYN-1' });
    const input = screen.getByLabelText('筛选案件');
    fireEvent.compositionStart(input); fireEvent.input(input, { target: { value: '乙' } }); fireEvent.submit(input.closest('form')!);
    expect(screen.getByRole('button', { name: '合成案件甲' })).toBeTruthy(); expect(api.stats).toHaveBeenCalledOnce();
    fireEvent.compositionEnd(input); fireEvent.click(screen.getByRole('button', { name: '查询案件' }));
    expect(screen.queryByRole('button', { name: '合成案件甲' })).toBeNull(); expect(screen.getByRole('button', { name: '合成案件乙' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '核对流水 SYN-1' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '新建案件' }));
    expect(screen.getByRole('textbox', { name: '案件名称' })).toBeTruthy();
  });

  it('shows each case count only as the service gives it, and withdraws it when the next read fails', async () => {
    const api = fakeApi(); let reads = 0;
    api.caseCounts = vi.fn(async () => { if (++reads > 1) throw new Error('合成读取失败'); return { items: [{ id: '1', flow_count: 12345 }, { id: '2', flow_count: null }] }; });
    const { container } = render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    await waitFor(() => expect(container.querySelectorAll('.case-count')).toHaveLength(1));
    expect(container.querySelector('.case-count')!.textContent).toBe('12,345 笔');
    expect(container.querySelector('.case-count')!.closest('button')!.textContent).toContain('合成案件甲');
    fireEvent.click(screen.getByRole('button', { name: '合成案件乙' }));
    await screen.findByRole('button', { name: '核对流水 SYN-2' });
    await waitFor(() => expect(api.caseCounts).toHaveBeenCalledTimes(2));
    expect(container.querySelector('.case-count')).toBeNull();
  });

  it('leads each case count with what is certain and sets what is open beside it', async () => {
    const api = fakeApi();
    api.caseCounts = vi.fn(async () => ({ items: [{ id: '1', flow_count: 14, certainty: { state: 'settled' as const, confirmed: { cnt: 8, amount_totals: [] }, open: { cnt: 6, amount_totals: [] } } },
      { id: '2', flow_count: 3, certainty: { state: 'failed' as const, confirmed: null, open: null } }] }));
    const { container } = render(<App api={api} />);
    await waitFor(() => expect([...container.querySelectorAll('.case-count')].map(node => node.textContent)).toEqual(['8 笔待认定 6 笔', '3 笔待重新核对']));
  });

  it('reads the counts again while the books of a case are compared, and no more once they are', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const api = fakeApi(), settled = { state: 'settled' as const, confirmed: { cnt: 14, amount_totals: [] }, open: { cnt: 0, amount_totals: [] } };
      let certainty: { state: 'pending' | 'settled'; confirmed: null | typeof settled.confirmed; open: null | typeof settled.open } = { state: 'pending', confirmed: null, open: null };
      api.caseCounts = vi.fn(async () => ({ items: [{ id: '1', flow_count: 14, certainty }] }));
      const { container, unmount } = render(<App api={api} />), shown = () => container.querySelector('.case-count')?.textContent;
      await waitFor(() => expect(shown()).toBe('14 笔待重新核对'));
      certainty = settled;
      await vi.advanceTimersByTimeAsync(2100);
      await waitFor(() => expect(shown()).toBe('14 笔'));
      const calls = vi.mocked(api.caseCounts).mock.calls.length;
      await vi.advanceTimersByTimeAsync(60000);
      expect(api.caseCounts).toHaveBeenCalledTimes(calls);
      unmount();
    } finally { vi.useRealTimers(); }
  });

  it('draws the case list without counts on a service that does not offer them', async () => {
    const api = fakeApi(); api.caseCounts = vi.fn(async () => ({ items: [{ id: '1' }, { id: '2' }] }));
    const { container } = render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' }); await waitFor(() => expect(api.caseCounts).toHaveBeenCalled());
    await act(async () => {}); expect(container.querySelector('.case-count')).toBeNull();
  });

  it('closes the case actions menu on Escape, outside click, focus departure and case change', async () => {
    render(<App api={fakeApi()} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    const trigger = screen.getByRole('button', { name: '更多' }), open = () => trigger.getAttribute('aria-expanded') === 'true';
    fireEvent.click(trigger); expect(open()).toBe(true);
    const items = screen.getAllByRole('menuitem'); expect(items.map(item => item.textContent)).toEqual(['案件信息', '导出案件包', '删除案件…']);
    expect(document.activeElement).toBe(items[0]);
    fireEvent.keyDown(items[0], { key: 'ArrowDown' }); expect(document.activeElement).toBe(items[1]);
    fireEvent.keyDown(items[1], { key: 'End' }); expect(document.activeElement).toBe(items[2]);
    fireEvent.keyDown(items[2], { key: 'ArrowDown' }); expect(document.activeElement).toBe(items[0]);
    fireEvent.keyDown(items[0], { key: 'Escape' });
    expect(open()).toBe(false); expect(screen.queryByRole('menu')).toBeNull(); expect(document.activeElement).toBe(trigger);
    fireEvent.click(trigger); fireEvent.pointerDown(screen.getByLabelText('筛选案件')); expect(open()).toBe(false);
    fireEvent.click(trigger); fireEvent.blur(screen.getByRole('menu'), { relatedTarget: screen.getByLabelText('筛选案件') }); expect(open()).toBe(false);
    fireEvent.click(trigger); fireEvent.click(screen.getByRole('button', { name: '合成案件乙' }));
    await screen.findByRole('button', { name: '核对流水 SYN-2' }); expect(screen.getByRole('button', { name: '更多' }).getAttribute('aria-expanded')).toBe('false');
  });

  it('closes the case menu before opening case information and returns focus to its visible trigger', async () => {
    render(<App api={fakeApi()} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    const trigger = screen.getByRole('button', { name: '更多' });
    fireEvent.click(trigger); fireEvent.click(screen.getByRole('menuitem', { name: '案件信息' }));
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(within(screen.getByRole('dialog', { name: '案件信息' })).getByRole('button', { name: '关闭' }));
    expect(document.activeElement).toBe(trigger);
  });

  it('closes the case menu after dispatch and prevents reopening during the host operation', async () => {
    const h = embeddedHost();
    try {
      render(<App api={fakeApi()} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      const trigger = screen.getByRole<HTMLButtonElement>('button', { name: '更多' }), open = () => trigger.getAttribute('aria-expanded') === 'true';
      fireEvent.click(trigger); fireEvent.click(screen.getByRole('menuitem', { name: '导出案件包' }));
      await waitFor(() => expect(h.requests().at(-1)?.action).toBe('case-action'));
      expect(open()).toBe(false); expect(trigger.getAttribute('aria-disabled')).toBe('true'); expect(trigger.disabled).toBe(false);
      fireEvent.click(trigger); fireEvent.keyDown(trigger, { key: 'ArrowDown' }); expect(open()).toBe(false);
      await h.answer('case-action');
      await waitFor(() => expect(trigger.getAttribute('aria-disabled')).toBe('false'));
      fireEvent.click(trigger); expect(open()).toBe(true);
      await act(async () => h.bind({ generation: 2 }));
      expect(screen.getByRole('button', { name: '更多' }).getAttribute('aria-expanded')).toBe('false');
    } finally { h.close(); }
  });

  it('returns keyboard focus to the case menu trigger when the host rejects an action', async () => {
    const h = embeddedHost();
    try {
      render(<App api={fakeApi()} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      const trigger = screen.getByRole('button', { name: '更多' });
      fireEvent.click(trigger); fireEvent.click(screen.getByRole('menuitem', { name: '导出案件包' }));
      await h.answer('case-action', false, '合成导出被拒绝'); await screen.findByText('合成导出被拒绝');
      expect(trigger.getAttribute('aria-expanded')).toBe('false'); expect((trigger as HTMLButtonElement).disabled).toBe(false); expect(document.activeElement).toBe(trigger);
    } finally { h.close(); }
  });

  it.each(['新建案件', '案件信息'])('unmounts the %s modal while the cases surface is hidden and preserves its draft on return', async title => {
    const h = embeddedHost();
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ case_id: '1', source: 'flows', total: 0, page: 1, page_size: 30, items: [] }));
    try {
      const { container } = render(<App api={fakeApi()} embedded />); h.bind({ surface: 'cases' });
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      fireEvent.change(screen.getByLabelText('账号筛选'), { target: { value: '保留查询草稿' } });
      if (title === '新建案件') {
        fireEvent.click(screen.getByRole('button', { name: title }));
        fireEvent.change(screen.getByLabelText('案件名称'), { target: { value: '保留新建草稿' } });
      } else {
        fireEvent.click(screen.getByRole('button', { name: '更多' })); fireEvent.click(screen.getByRole('menuitem', { name: title }));
      }
      for (const hidden of [{ surface: 'accounts' }, { active: false }]) {
        const dialog = screen.getByRole('dialog', { name: title });
        await act(async () => h.bind(hidden));
        expect(container.querySelector('dialog[open]')).toBeNull(); expect(dialog.isConnected).toBe(false);
        await act(async () => h.bind({ surface: 'cases', active: true }));
        await screen.findByRole('dialog', { name: title });
        expect((screen.getByLabelText('账号筛选') as HTMLInputElement).value).toBe('保留查询草稿');
        if (title === '新建案件') expect((screen.getByLabelText('案件名称') as HTMLInputElement).value).toBe('保留新建草稿');
      }
    } finally { fetch.mockRestore(); h.close(); }
  });

  it('releases a hidden busy create modal without aborting or resending the in-flight create', async () => {
    const h = embeddedHost(), api = fakeApi(), pending = deferred<Case>(); let createSignal: AbortSignal | undefined;
    api.createCase = vi.fn((_name, signal) => { createSignal = signal; return pending.promise; });
    try {
      const { container } = render(<App api={api} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      fireEvent.click(screen.getByRole('button', { name: '新建案件' }));
      fireEvent.change(screen.getByLabelText('案件名称'), { target: { value: '合成延迟创建' } });
      fireEvent.click(screen.getByRole('button', { name: '创建案件' }));
      h.bind({ active: false }); expect(container.querySelector('dialog[open]')).toBeNull(); expect(createSignal?.aborted).toBe(false);
      h.bind({ active: true });
      expect((screen.getByRole('button', { name: '正在创建…' }) as HTMLButtonElement).disabled).toBe(true);
      expect((screen.getByLabelText('案件名称') as HTMLInputElement).value).toBe('合成延迟创建');
      await act(async () => pending.resolve({ id: '3', name: '合成延迟创建', created_at: null }));
      await h.answer('select-case', false, '合成打开尚未确认'); await screen.findByText('合成打开尚未确认');
      expect(api.createCase).toHaveBeenCalledOnce(); expect(createSignal?.aborted).toBe(false);
    } finally { h.close(); }
  });

  it('keeps the sent import alive while hidden and retains its completed receipt without another POST', async () => {
    const h = embeddedHost(), api = fakeApi(), pending = deferred<{ case_id: string; import_id: string; started: boolean }>();
    let commitSignal: AbortSignal | undefined;
    api.commit = vi.fn((_caseId, _importId, _body, signal) => { commitSignal = signal; return pending.promise; }); const job = vi.spyOn(api, 'job');
    try {
      const { container } = render(<App api={api} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      await h.upload(); await h.answer('import-acquire'); await waitFor(() => expect(api.commit).toHaveBeenCalledOnce());
      h.bind({ active: false }); expect(container.querySelector('dialog[open]')).toBeNull(); expect(commitSignal?.aborted).toBe(false);
      await act(async () => pending.resolve({ case_id: '1', import_id: preview.import_id, started: true }));
      await h.answer('import-release'); await h.answer('data-changed');
      expect(container.querySelector('dialog[open]')).toBeNull();
      await act(async () => h.bind({ active: true })); await screen.findByText('流水已写入当前案件');
      expect(screen.queryByRole('region', { name: '待核对导入' })).toBeNull();
      expect(api.commit).toHaveBeenCalledOnce(); expect(job).toHaveBeenCalledOnce(); expect(commitSignal?.aborted).toBe(false);
      expect(h.requests().filter(request => request.action === 'import-acquire')).toHaveLength(1);
      expect(screen.getByText(`批次 ${completed.result!.batch_id} · ${preview.filename}`)).toBeTruthy();
    } finally { h.close(); }
  });

  it('refreshes after hidden host reactivation and current data changes without losing filter drafts', async () => {
    const h = embeddedHost(), api = fakeApi(); const flows = vi.spyOn(api, 'flows');
    try {
      render(<App api={api} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      fireEvent.change(screen.getByLabelText('账号筛选'), { target: { value: 'UNSUBMITTED' } });
      const before = flows.mock.calls.length;
      h.bind({ active: false }); h.send({ type: 'data-changed', caseId: '1', generation: 1 });
      expect(flows).toHaveBeenCalledTimes(before);
      h.bind({ active: true }); await waitFor(() => expect(flows).toHaveBeenCalledTimes(before + 1));
      expect((screen.getByLabelText('账号筛选') as HTMLInputElement).value).toBe('UNSUBMITTED');
      h.send({ type: 'data-changed', caseId: '1', generation: 0 }); expect(flows).toHaveBeenCalledTimes(before + 1);
      h.send({ type: 'data-changed', caseId: '1', generation: 1 }); await waitFor(() => expect(flows).toHaveBeenCalledTimes(before + 2));
    } finally { h.close(); }
  });

  it('requires parent acquisition before POST and publishes completion only after terminal release', async () => {
    const h = embeddedHost(), api = fakeApi(); const commit = vi.spyOn(api, 'commit');
    try {
      render(<App api={api} embedded />); h.bind(); await screen.findByRole('button', { name: '核对流水 SYN-1' });
      await h.upload(); await waitFor(() => expect(h.requests().at(-1)?.action).toBe('import-acquire'));
      expect(commit).not.toHaveBeenCalled(); await h.answer('import-acquire');
      await waitFor(() => expect(commit).toHaveBeenCalledOnce());
      const release = await h.answer('import-release'); expect(release.payload).toEqual({ importId: preview.import_id, jobId: preview.import_id });
      await h.answer('data-changed'); await screen.findByText('流水已写入当前案件');
      expect(commit).toHaveBeenCalledOnce();
    } finally { h.close(); }
  });

  it.each([undefined, 500])('keeps an unknown submission locked and explicitly reconciles without another POST (status %s)', async status => {
    const h = embeddedHost(), api = fakeApi(); api.commit = vi.fn(async () => { throw new ApiError('synthetic_failure', '合成提交未确认', status); });
    try {
      render(<App api={api} embedded />); h.bind(); await screen.findByRole('button', { name: '核对流水 SYN-1' });
      await h.upload(); await h.answer('import-acquire'); await screen.findByText('合成提交未确认');
      expect(h.requests().filter(request => request.action === 'import-release')).toHaveLength(0);
      fireEvent.click(screen.getByRole('button', { name: '关闭进度' }));
      const notice = screen.getByRole('region', { name: '待核对导入' });
      fireEvent.click(within(notice).getByRole('button', { name: /核对导入结果/ }));
      await h.answer('import-release', false, '合成任务仍在运行'); await screen.findByText('合成任务仍在运行');
      expect(api.commit).toHaveBeenCalledOnce();
      fireEvent.click(within(screen.getByRole('region', { name: '待核对导入' })).getByRole('button', { name: /核对导入结果/ }));
      await h.answer('import-release'); await h.answer('data-changed');
      await waitFor(() => expect(screen.queryByRole('region', { name: '待核对导入' })).toBeNull());
      expect(api.commit).toHaveBeenCalledOnce();
    } finally { h.close(); }
  });

  it('releases a known 4xx only through the parent rejection verification', async () => {
    const h = embeddedHost(), api = fakeApi(); api.commit = vi.fn(async () => { throw new ApiError('invalid_request', '合成请求被拒绝', 422); });
    try {
      render(<App api={api} embedded />); h.bind(); await screen.findByRole('button', { name: '核对流水 SYN-1' });
      await h.upload(); await h.answer('import-acquire');
      const release = await h.answer('import-release'); expect(release.payload).toEqual({ importId: preview.import_id, rejected: true });
      await screen.findByText('合成请求被拒绝'); fireEvent.click(screen.getByRole('button', { name: '关闭进度' }));
      expect(screen.queryByRole('region', { name: '待核对导入' })).toBeNull(); expect(api.commit).toHaveBeenCalledOnce();
    } finally { h.close(); }
  });

  it('never dispatches a POST from an acquisition acknowledgement after A–B–A rebinding', async () => {
    const h = embeddedHost(), api = fakeApi(); const commit = vi.spyOn(api, 'commit');
    try {
      render(<App api={api} embedded />); h.bind(); await screen.findByRole('button', { name: '核对流水 SYN-1' });
      await h.upload(); await waitFor(() => expect(h.requests().at(-1)?.action).toBe('import-acquire'));
      const request = h.requests().at(-1)!;
      h.bind({ caseId: '2', name: '合成案件乙', generation: 2 }); h.bind({ generation: 3 });
      h.send({ type: 'result', requestId: request.requestId, ok: true });
      await screen.findByRole('button', { name: '核对流水 SYN-1' }); expect(commit).not.toHaveBeenCalled();
    } finally { h.close(); }
  });

  it('restores each case query draft and page while loading fresh authoritative rows', async () => {
    const api = fakeApi();
    api.flows = vi.fn(async (id, filters) => ({ ...page(id), total: 120, page: filters.page }));
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.change(screen.getByLabelText('账号筛选'), { target: { value: '000SYN-A' } });
    fireEvent.click(screen.getByRole('button', { name: '查询' }));
    await waitFor(() => expect(api.flows).toHaveBeenLastCalledWith('1', { account: '000SYN-A', kw: '', page: 1 }, expect.any(AbortSignal)));
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    await waitFor(() => expect(api.flows).toHaveBeenLastCalledWith('1', { account: '000SYN-A', kw: '', page: 2 }, expect.any(AbortSignal)));
    fireEvent.change(screen.getByLabelText('摘要或流水号'), { target: { value: '尚未提交的关键词' } });
    fireEvent.click(screen.getByRole('button', { name: '合成案件乙' }));
    await screen.findByRole('button', { name: '核对流水 SYN-2' });
    expect((screen.getByLabelText('账号筛选') as HTMLInputElement).value).toBe('');
    fireEvent.click(screen.getByRole('button', { name: '合成案件甲' }));
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    expect((screen.getByLabelText('账号筛选') as HTMLInputElement).value).toBe('000SYN-A');
    expect((screen.getByLabelText('摘要或流水号') as HTMLInputElement).value).toBe('尚未提交的关键词');
    expect(api.flows).toHaveBeenLastCalledWith('1', { account: '000SYN-A', kw: '', page: 2 }, expect.any(AbortSignal));
  });

  it('keeps the current case and its work when creating a new case fails', async () => {
    const api = fakeApi(); api.createCase = async () => { throw new ApiError('invalid_request', '合成创建失败'); };
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.change(screen.getByLabelText('账号筛选'), { target: { value: '未提交的账号' } });
    fireEvent.click(screen.getByRole('button', { name: '新建案件' }));
    fireEvent.change(screen.getByRole('textbox', { name: '案件名称' }), { target: { value: '失败案件' } });
    fireEvent.click(screen.getByRole('button', { name: '创建案件' }));
    await screen.findByText('合成创建失败');
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('合成案件甲');
    fireEvent.click(screen.getByRole('button', { name: '取消' }));
    expect((screen.getByLabelText('账号筛选') as HTMLInputElement).value).toBe('未提交的账号');
  });

  it('checks the case list after an uncertain create result and opens only after explicit selection', async () => {
    const api = fakeApi(); let written = false;
    api.cases = vi.fn(async () => ({ items: written ? [...cases, { id: '3', name: '响应丢失案件', created_at: null }] : cases }));
    api.createCase = vi.fn(async () => { written = true; throw new ApiError('network_error', '合成连接中断'); });
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(screen.getByRole('button', { name: '新建案件' }));
    fireEvent.change(screen.getByLabelText('案件名称'), { target: { value: '响应丢失案件' } });
    fireEvent.click(screen.getByRole('button', { name: '创建案件' }));
    await screen.findByText(/无法确认案件是否已创建/);
    const dialog = screen.getByRole('dialog', { name: '新建案件' });
    expect(document.activeElement).toBe(screen.getByLabelText('案件名称'));
    fireEvent.submit(dialog.querySelector('form')!);
    expect(api.createCase).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: '核对案件列表' }));
    const open = await screen.findByRole('button', { name: '打开 响应丢失案件 · ID 3' });
    expect(api.createCase).toHaveBeenCalledOnce();
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('合成案件甲');
    fireEvent.click(open);
    await screen.findByRole('button', { name: '核对流水 SYN-3' });
    expect(api.createCase).toHaveBeenCalledOnce();
  });

  it('preserves uncertain-create protection when the dialog is reopened and requires a read check before returning to input', async () => {
    const api = fakeApi(); api.createCase = vi.fn(async () => { throw new ApiError('network_error', '合成连接中断'); });
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(screen.getByRole('button', { name: '新建案件' }));
    fireEvent.change(screen.getByLabelText('案件名称'), { target: { value: '待核对案件' } });
    fireEvent.click(screen.getByRole('button', { name: '创建案件' }));
    await screen.findByText(/无法确认案件是否已创建/);
    fireEvent.click(screen.getByRole('button', { name: '取消' }));
    fireEvent.click(screen.getByRole('button', { name: '新建案件' }));
    expect(screen.queryByRole('button', { name: '创建案件' })).toBeNull();
    expect(screen.queryByRole('button', { name: '已核对，重新填写' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '核对案件列表' }));
    fireEvent.click(await screen.findByRole('button', { name: '已核对，重新填写' }));
    expect((screen.getByLabelText('案件名称') as HTMLInputElement).value).toBe('');
    expect((screen.getByRole('button', { name: '创建案件' }) as HTMLButtonElement).disabled).toBe(true);
    expect(api.createCase).toHaveBeenCalledOnce();
  });

  it('uses parent-controlled case selection and retains the old case until a new-case context arrives', async () => {
    const { messages, send, close } = embeddedHost();
    const api = fakeApi(); const flows = vi.spyOn(api, 'flows'); const create = vi.spyOn(api, 'createCase');
    try {
      render(<App api={api} embedded />);
      await screen.findByRole('button', { name: '合成案件甲' });
      expect(flows).not.toHaveBeenCalled();
      send({ type: 'context', caseId: '1', name: '合成案件甲', generation: 1, retainedCaseIds: ['1'] });
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      fireEvent.click(screen.getByRole('button', { name: '新建案件' }));
      fireEvent.change(screen.getByRole('textbox', { name: '案件名称' }), { target: { value: '合成案件丙' } });
      fireEvent.click(screen.getByRole('button', { name: '创建案件' }));
      await waitFor(() => expect(messages.mock.calls.at(-1)?.[0]).toMatchObject({ type: 'request', caseId: '1', generation: 1, action: 'select-case', payload: { caseId: '3' } }));
      let request = messages.mock.calls.at(-1)![0];
      send({ type: 'result', requestId: request.requestId, ok: false, error: '合成保留失败' });
      await screen.findByText('合成保留失败');
      fireEvent.click(screen.getByRole('button', { name: '打开已创建案件' }));
      await waitFor(() => expect(messages.mock.calls.at(-1)?.[0].requestId).not.toBe(request.requestId));
      request = messages.mock.calls.at(-1)![0];
      expect(create).toHaveBeenCalledOnce();
      send({ type: 'result', requestId: request.requestId, ok: true });
      expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('合成案件甲');
      expect(screen.getByRole('dialog', { name: '新建案件' })).toBeTruthy();
      send({ type: 'context', caseId: '3', name: '合成案件丙', generation: 2, retainedCaseIds: ['1'] });
      await screen.findByRole('button', { name: '核对流水 SYN-3' });
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(screen.getByRole('button', { name: '合成案件甲' }).textContent).toContain('工作已保留');
    } finally { close(); }
  });

  it('displays exact money and bigint identity in the verification dialog', async () => {
    render(<App api={fakeApi()} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(screen.getByRole('button', { name: '核对流水 SYN-1' }));
    const dialog = screen.getByRole('dialog', { name: '流水核对' });
    expect(within(dialog).getByText('9007199254740993')).toBeTruthy();
    expect(within(dialog).getByText('9007199254740994')).toBeTruthy();
    expect(within(dialog).getByText('9,999,999,999,999,999.99 CNY')).toBeTruthy();
    expect(within(dialog).getByText('未提供')).toBeTruthy();
  });

  it('discards a previous case response even when the transport ignores cancellation', async () => {
    const oldStats = deferred<CaseStats>(); const oldPage = deferred<FlowPage>();
    const api = fakeApi();
    api.stats = id => id === '1' ? oldStats.promise : Promise.resolve(stats(id));
    api.flows = id => id === '1' ? oldPage.promise : Promise.resolve(page(id));
    render(<App api={api} />);
    await screen.findByRole('button', { name: /合成案件乙/ });
    fireEvent.click(screen.getByRole('button', { name: /合成案件乙/ }));
    await screen.findByRole('button', { name: '核对流水 SYN-2' });
    await act(async () => { oldStats.resolve(stats('1')); oldPage.resolve(page('1')); });
    expect(screen.queryByRole('button', { name: '核对流水 SYN-1' })).toBeNull();
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('合成案件乙');
    expect(new URLSearchParams(window.location.search).get('case_id')).toBe('2');
  });

  it('rejects a mismatched case result rather than displaying its rows', async () => {
    const api = fakeApi(); api.flows = async () => page('2');
    render(<App api={api} />);
    expect((await screen.findByRole('alert')).textContent).toContain('返回的案件与当前案件不一致');
    expect(screen.queryByRole('button', { name: '核对流水 SYN-2' })).toBeNull();
  });

  it('rejects a foreign-case row even when its page envelope has the current case ID', async () => {
    const api = fakeApi(); api.flows = async () => page('1', [row('2')]);
    render(<App api={api} />);
    expect((await screen.findByRole('alert')).textContent).toContain('返回的案件与当前案件不一致');
    expect(screen.queryByRole('button', { name: '核对流水 SYN-2' })).toBeNull();
  });

  it('creates a case through an HTML dialog without native prompt', async () => {
    const api = fakeApi(); const create = vi.spyOn(api, 'createCase');
    render(<App api={api} />);
    await screen.findByRole('button', { name: /合成案件甲/ });
    fireEvent.click(screen.getByRole('button', { name: '新建案件' }));
    fireEvent.change(screen.getByRole('textbox', { name: '案件名称' }), { target: { value: '合成案件丙' } });
    fireEvent.click(screen.getByRole('button', { name: '创建案件' }));
    await waitFor(() => expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('合成案件丙'));
    expect(create).toHaveBeenCalledWith('合成案件丙', expect.any(AbortSignal));
    expect(new URLSearchParams(window.location.search).get('case_id')).toBe('3');
  });

  it('creates a fresh scope when the standalone host actions are replaced for the same case', async () => {
    const api = fakeApi(); const firstGraph = vi.fn(); const nextGraph = vi.fn();
    const firstActions = () => ({ openGraph: firstGraph }); const nextActions = () => ({ openGraph: nextGraph });
    const { rerender } = render(<App api={api} actionsForCase={firstActions} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入流水' }));
    expect(screen.getByRole('dialog', { name: '导入流水' })).toBeTruthy();
    rerender(<App api={api} actionsForCase={nextActions} />);
    expect(screen.queryByRole('dialog')).toBeNull();
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(screen.getByRole('button', { name: /进入画图/ }));
    await waitFor(() => expect(nextGraph).toHaveBeenCalledOnce());
    expect(firstGraph).not.toHaveBeenCalled();
    expect(screen.queryByRole('heading', { name: '案件会话已撤销' })).toBeNull();
  });

  it('requires a fresh preview after mapping changes and commits only the bound case', async () => {
    const api = fakeApi(); const commit = vi.spyOn(api, 'commit'); const repreview = vi.spyOn(api, 'repreview');
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入流水' }));
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'synthetic.csv')] } });
    await screen.findByRole('heading', { name: 'synthetic.csv' });
    const select = screen.getByLabelText('映射付款账号');
    fireEvent.change(select, { target: { value: '收款账号' } });
    expect((screen.getByRole('button', { name: '确认导入' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
    await waitFor(() => expect((screen.getByRole('button', { name: '确认导入' }) as HTMLButtonElement).disabled).toBe(false));
    expect(repreview).toHaveBeenCalledWith('1', preview.import_id, expect.objectContaining({ mapping: expect.objectContaining({ payer_account: '收款账号' }) }), expect.any(AbortSignal), expect.stringMatching(/^[0-9a-f]{32}$/));
    fireEvent.click(screen.getByRole('button', { name: '确认导入' }));
    await screen.findByText('流水已写入当前案件');
    expect(commit).toHaveBeenCalledWith('1', preview.import_id, expect.objectContaining({ mark_accounts: [] }), expect.any(AbortSignal));
  });

  it.each(['A', 'B'] as const)('removes incompatible mapping keys when switching from mode %s', async initialMode => {
    const api = fakeApi();
    const mapping = initialMode === 'A' ? preview.mapping : { trade_time: '交易时间', amount: '交易金额', self_account: '付款账号', counter_account: '收款账号', direction: '交易金额' };
    api.preview = async () => ({ ...preview, mode: initialMode, mapping });
    const repreview = vi.spyOn(api, 'repreview');
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入流水' }));
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'synthetic.csv')] } });
    await screen.findByRole('heading', { name: 'synthetic.csv' });
    const next = initialMode === 'A' ? 'B' : 'A';
    fireEvent.change(screen.getByLabelText('流水文件类型'), { target: { value: next } });
    fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
    await waitFor(() => expect(repreview).toHaveBeenCalledOnce());
    const submitted = repreview.mock.calls[0][2];
    expect(submitted.mode).toBe(next);
    for (const key of next === 'A' ? ['counter_account', 'direction'] : ['payer_account', 'payee_account']) expect(submitted.mapping).not.toHaveProperty(key);
    expect(submitted.mapping).toHaveProperty('trade_time', '交易时间');
  });

  it('allows clearing an automatically detected supplementary time column', async () => {
    const api = fakeApi();
    api.preview = async () => ({ ...preview, columns: [...preview.columns, '时分'], mapping: { ...preview.mapping, _time2: '时分' } });
    const repreview = vi.spyOn(api, 'repreview');
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入流水' }));
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'synthetic.csv')] } });
    await screen.findByRole('heading', { name: 'synthetic.csv' });
    fireEvent.change(screen.getByLabelText('映射时间补充'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
    await waitFor(() => expect(repreview).toHaveBeenCalledWith('1', preview.import_id, expect.objectContaining({ mapping: expect.objectContaining({ _time2: '' }) }), expect.any(AbortSignal), expect.stringMatching(/^[0-9a-f]{32}$/)));
  });

  it('resumes only after preview and preserves frozen empty marks and declared accounts', async () => {
    const api = fakeApi(); api.imports = async id => ({ case_id: id, items: [session()] });
    api.repreview = async () => ({ ...preview, self_accounts_in_file: [{ account: 'SYN-MAIN', name: 'Synthetic main', count: 1 }] });
    const commit = vi.spyOn(api, 'commit'); const repreview = vi.spyOn(api, 'repreview');
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入记录' }));
    fireEvent.click(await screen.findByRole('button', { name: '继续导入 synthetic.csv' }));
    const checkbox = await screen.findByRole('checkbox', { name: /Synthetic main/ }) as HTMLInputElement;
    expect(checkbox.checked).toBe(false);
    expect(commit).not.toHaveBeenCalled();
    expect(repreview).toHaveBeenCalledWith('1', preview.import_id, { mode: preview.mode, mapping: preview.mapping }, expect.any(AbortSignal), expect.stringMatching(/^[0-9a-f]{32}$/));
    fireEvent.change(screen.getByLabelText('映射付款账号'), { target: { value: '收款账号' } });
    fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
    await waitFor(() => expect(repreview).toHaveBeenCalledTimes(2));
    expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: '确认导入' }));
    await screen.findByText('流水已写入当前案件');
    expect(commit).toHaveBeenCalledWith('1', preview.import_id, expect.objectContaining({ mark_accounts: [], self_accounts: ['SYN-DECLARED'] }), expect.any(AbortSignal));
  });

  it('discards late import history after switching cases', async () => {
    const api = fakeApi(); const oldHistory = deferred<ImportSessionList>();
    api.imports = id => id === '1' ? oldHistory.promise : Promise.resolve({ case_id: id, items: [session({ case_id: id, filename: 'case-two.csv' })] });
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入记录' }));
    fireEvent.click(screen.getByRole('button', { name: /合成案件乙/ }));
    await screen.findByRole('button', { name: '核对流水 SYN-2' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入记录' }));
    await screen.findByText('case-two.csv');
    await act(async () => { oldHistory.resolve({ case_id: '1', items: [session({ filename: 'late-case-one.csv' })] }); });
    expect(screen.queryByText('late-case-one.csv')).toBeNull();
    expect(screen.getByText('case-two.csv')).toBeTruthy();
  });

  it('offers an explicit retry when restoring a preview fails without automatically importing', async () => {
    const api = fakeApi(); api.imports = async id => ({ case_id: id, items: [session()] });
    let attempts = 0;
    api.repreview = async () => { if (++attempts === 1) throw new Error('合成预览错误'); return preview; };
    const commit = vi.spyOn(api, 'commit');
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入记录' }));
    fireEvent.click(await screen.findByRole('button', { name: '继续导入 synthetic.csv' }));
    await screen.findByText('合成预览错误');
    fireEvent.click(screen.getByRole('button', { name: '重试恢复预览' }));
    await screen.findByRole('button', { name: '确认导入' });
    expect(attempts).toBe(2);
    expect(commit).not.toHaveBeenCalled();
  });

  it('downloads an automatic import report through the current case browser action', async () => {
    const api = fakeApi();
    const table = { profile: 'funds-trace-table-v5', record_total: 1, accepted: 0, unresolved: 1,
      non_monetary: 0, non_transaction: 0, auxiliary: 0, reason_counts: { missing_amount: 1 },
      currency_totals: {}, members: [], unresolved_examples: [], documents: [], mapping_evidence: [] };
    api.preview = vi.fn(async () => ({ ...preview, automatic: true, table_summary: table, stats: { total: 1, ok: 0, skipped: 1 }, preview: [] }));
    api.job = vi.fn(async () => ({ ...completed, result: { ...completed.result!, ok: 0, skipped: 1,
      source_id: 'SYN-REPORT-SOURCE', table_summary: table } }));
    const commit = vi.spyOn(api, 'commit'), report = vi.spyOn(api, 'downloadImportReport');
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(screen.getByRole('button', { name: '导入流水' }));
    fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], 'synthetic.csv')] } });
    await screen.findByRole('status', { name: '导入完成' });
    expect(commit).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: '查看处理结果' }));
    fireEvent.click(screen.getByRole('button', { name: '下载完整处理报告（JSON）' }));
    await waitFor(() => expect(report).toHaveBeenCalledWith('1', 'SYN-REPORT-SOURCE',
      'feedback-SYN-REPORT-SOURCE-dispositions.json', expect.any(AbortSignal)));
  });

  it('pages source records without pretending package metadata has a downloadable file', async () => {
    const api = fakeApi();
    api.sources = async (id, flowId, page = 1) => ({ case_id: id, flow_id: flowId, total: 52, page, page_size: 50, items: page === 1 ? [source()] : [source({ filename: 'package.xlsx', sheet: 'Synthetic sheet', row_kind: 'worksheet_row', origin: 'package', source_available: true, disposition: 'duplicate' }), source({ source_id: 'abcdef0123456789abcdef0123456789', filename: 'unavailable.csv', source_available: false })] });
    const sources = vi.spyOn(api, 'sources'); const downloadSource = vi.spyOn(api, 'downloadSource');
    render(<App api={api} />);
    fireEvent.click(await screen.findByRole('button', { name: '核对流水 SYN-1' }));
    const download = await screen.findByRole('button', { name: /下载原始文件/ });
    fireEvent.click(download);
    await waitFor(() => expect(downloadSource).toHaveBeenCalledWith('1', '0123456789abcdef0123456789abcdef', 'source.csv', expect.any(AbortSignal)));
    expect(screen.getByText('CSV 第 6 条逻辑记录（含表头和空记录）')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '来源下一页' }));
    await screen.findByText('package.xlsx');
    expect(screen.getByText('工作表「Synthetic sheet」 · 第 6 行')).toBeTruthy();
    expect(screen.getByText('重复记录关联')).toBeTruthy();
    expect(screen.getByText('案件包携带的来源元数据；包内不含原始上传文件。再次添加相同的原件后即可查看，不会重复计入。')).toBeTruthy();
    expect(screen.getByText('原始上传文件当前不可用，保留来源元数据。')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /下载原始文件/ })).toBeNull();
    expect(sources).toHaveBeenLastCalledWith('1', '9007199254740993', 2, expect.any(AbortSignal));
  });

  it('discards a late source response when a different case opens its ledger', async () => {
    const api = fakeApi(); const oldSources = deferred<FlowSourceList>();
    api.sources = (id, flowId) => id === '1' ? oldSources.promise : Promise.resolve({ case_id: id, flow_id: flowId, items: [], total: 0, page: 1, page_size: 50 });
    render(<App api={api} />);
    fireEvent.click(await screen.findByRole('button', { name: '核对流水 SYN-1' }));
    fireEvent.click(screen.getByRole('button', { name: /合成案件乙/ }));
    fireEvent.click(await screen.findByRole('button', { name: '核对流水 SYN-2' }));
    await screen.findByText('未记录来源。历史流水无法据此还原原始文件或源行位置。');
    await act(async () => { oldSources.resolve({ case_id: '1', flow_id: row('1').id, items: [source({ filename: 'late-source.csv' })], total: 1, page: 1, page_size: 50 }); });
    expect(screen.queryByText('late-source.csv')).toBeNull();
    expect(screen.queryByRole('button', { name: /下载原始文件/ })).toBeNull();
  });

  it('previews cleanup and requires a separate explicit action to execute it for this case', async () => {
    const api = fakeApi(); api.cleanup = async (_id, dryRun = true) => ({ dry_run: dryRun, eligible: 1, deleted: dryRun ? 0 : 1, missing: 0, failed: 0, protected: 2, queued: 0 });
    const cleanup = vi.spyOn(api, 'cleanup');
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入记录' }));
    fireEvent.click(screen.getByRole('button', { name: '预览清理' }));
    await screen.findByText('可清理 1 个 · 受保护 2 个 · 待处理 0 个');
    expect(cleanup).toHaveBeenCalledExactlyOnceWith('1', true, expect.any(AbortSignal));
    fireEvent.click(screen.getByRole('button', { name: '确认清理本案到期文件' }));
    await screen.findByText('已清理 1 个 · 已缺失 0 个 · 失败 0 个');
    expect(cleanup).toHaveBeenLastCalledWith('1', false, expect.any(AbortSignal));
  });

  it('says of a withdrawn import that it no longer counts', async () => {
    const api = fakeApi(); api.imports = async id => ({ case_id: id, items: [session({ stage: 'done', withdrawn: true }), session({ import_id: 'c'.repeat(32), stage: 'done' })] });
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入记录' }));
    expect(await screen.findAllByText(/已撤回或已被替换，不再计入/)).toHaveLength(1);
    expect(screen.getAllByText(/ · 已完成/)).toHaveLength(1);
  });

  it('routes legacy import records to the same-case G6 surface', async () => {
    const api = fakeApi(); api.imports = async id => ({ case_id: id, items: [session({ surface: 'legacy' })] });
    const repreview = vi.spyOn(api, 'repreview'); const commit = vi.spyOn(api, 'commit'); const navigate = vi.fn();
    render(<App api={api} actionsForCase={context => ({ openLegacyImport: importId => navigate(context.caseId, importId) })} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入记录' }));
    const button = await screen.findByRole('button', { name: /在 G6 工作区查看/ });
    fireEvent.click(button);
    await waitFor(() => expect(navigate).toHaveBeenCalledWith('1', preview.import_id));
    expect(screen.queryByRole('button', { name: '继续导入 synthetic.csv' })).toBeNull();
    expect(repreview).not.toHaveBeenCalled(); expect(commit).not.toHaveBeenCalled();
  });

  it('opens an active task as progress without automatically committing again', async () => {
    const api = fakeApi(); api.imports = async id => ({ case_id: id, items: [session({ stage: 'importing' })] });
    const pending = deferred<ImportJob>(); api.job = () => pending.promise;
    const commit = vi.spyOn(api, 'commit');
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(within(screen.getByRole('main')).getByRole('button', { name: '导入记录' }));
    fireEvent.click(await screen.findByRole('button', { name: '查看进度' }));
    expect(screen.getByRole('button', { name: '关闭进度' })).toBeTruthy();
    expect(commit).not.toHaveBeenCalled();
    await act(async () => { pending.resolve(completed); });
    await screen.findByText('流水已写入当前案件');
    expect(commit).not.toHaveBeenCalled();
  });
});

describe('parent-owned import feedback', () => {
  it('opens a closed original progress task on a scoped host command without any new POST', async () => {
    const h = embeddedHost(), api = fakeApi();
    const commit = vi.spyOn(api, 'commit'), repreview = vi.spyOn(api, 'repreview');
    const imports = vi.spyOn(api, 'imports').mockResolvedValue({ case_id: '1', items: [session({ stage: 'importing', recoverable: false })] });
    const job = vi.spyOn(api, 'job').mockResolvedValue({ ...completed, stage: 'importing', done: 0, total: 0, result: null });
    try {
      const view = render(<App api={api} embedded />); h.bind();
      await screen.findByRole('button', { name: '核对流水 SYN-1' });
      h.send({ type: 'feedback-open-import', caseId: '1', generation: 0, importId: preview.import_id });
      expect(imports).not.toHaveBeenCalled();
      h.send({ type: 'feedback-open-import', caseId: '1', generation: 1, importId: preview.import_id });
      await screen.findByRole('dialog', { name: '导入流水' });
      await waitFor(() => expect(job).toHaveBeenCalledWith('1', preview.import_id, expect.any(AbortSignal)));
      fireEvent.click(screen.getByRole('button', { name: '关闭进度' }));
      expect(screen.queryByRole('dialog', { name: '导入流水' })).toBeNull();
      h.send({ type: 'feedback-open-import', caseId: '1', generation: 1, importId: preview.import_id });
      await screen.findByRole('dialog', { name: '导入流水' });
      expect(commit).not.toHaveBeenCalled(); expect(repreview).not.toHaveBeenCalled();
      expect(h.messages.mock.calls.some(([message]) => message.type === 'feedback' && message.event?.importId === preview.import_id)).toBe(true);
      expect(document.querySelector('.ff-dock')).toBeNull();
      view.unmount();
    } finally { h.close(); }
  });
});

describe('embedded source withdrawal', () => {
  const receipt = { case_id: '1', source_id: preview.import_id, batch_id: completed.result!.batch_id };

  async function openConfirmation(h: ReturnType<typeof embeddedHost>, api: FundsApi) {
    api.job = async () => ({ ...completed, result: { ...completed.result!, source_id: receipt.source_id } });
    api.importSourceMetadata = async (caseId, sourceId) => ({
      case_id: caseId, source_id: sourceId, filename: preview.filename, sha256: 'a'.repeat(64), size_bytes: 9,
      registered_at: '2026-11-19T09:00:00Z', material_name: null, source_available: true, active_batch_id: receipt.batch_id, withdrawn: false,
    });
    render(<App api={api} embedded />); h.bind();
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    await h.upload();
    await h.answer('import-acquire'); await h.answer('import-release'); await h.answer('data-changed');
    const file = await screen.findByRole('treeitem', { name: /synthetic\.csv/ });
    fireEvent.contextMenu(file, { clientX: 100, clientY: 120 });
    fireEvent.click(await screen.findByRole('menuitem', { name: '删除文件…' }));
    return { file, confirmation: screen.getByRole('dialog', { name: '删除文件的导入？' }) };
  }

  it('reads the members of a past receipt without reporting a new write', async () => {
    const h = embeddedHost(), api = fakeApi();
    api.imports = async id => ({ case_id: id, items: [session({ stage: 'done', result: completed.result })] });
    const job = vi.spyOn(api, 'job');
    try {
      render(<App api={api} embedded />); h.bind();
      fireEvent.click(await screen.findByRole('button', { name: '导入记录' }));
      fireEvent.click(await screen.findByRole('button', { name: '查看回执' }));
      await waitFor(() => expect(job).toHaveBeenCalledOnce());
      expect(h.requests()).toEqual([]);
    } finally { h.close(); }
  });

  it.each([true, false])('notifies the current host once after withdrawal and removes the file when refresh acknowledgment is %s', async refreshed => {
    const h = embeddedHost(), api = fakeApi();
    const withdraw = vi.fn(async () => receipt);
    api.withdrawImportSource = withdraw;
    try {
      const { file, confirmation } = await openConfirmation(h, api);
      const before = h.requests().length;
      fireEvent.click(within(confirmation).getByRole('button', { name: '删除导入' }));
      await waitFor(() => expect(h.requests().slice(before)).toEqual([
        expect.objectContaining({ action: 'data-changed', caseId: '1', generation: 1, payload: {} }),
      ]));
      await h.answer('data-changed', refreshed, refreshed ? undefined : '合成宿主刷新失败');
      await waitFor(() => expect(file.isConnected).toBe(false));
      expect(withdraw).toHaveBeenCalledOnce();
      expect(withdraw).toHaveBeenCalledWith('1', receipt.source_id, receipt.batch_id);
      expect(h.requests()).toHaveLength(before + 1);
      const notices = h.messages.mock.calls.map(([message]) => message).filter(message =>
        message.type === 'feedback' && message.event?.id === `withdraw-refresh:${receipt.source_id}`);
      expect(notices).toEqual(refreshed ? [] : [expect.objectContaining({ caseId: '1', generation: 1,
        event: expect.objectContaining({ kind: 'toast', title: '已撤回导入，案件刷新未完成', severity: 'warning' }) })]);
    } finally { h.close(); }
  });

  it.each(['mismatched receipt', 'rejected withdrawal'])('does not refresh or remove the item after a %s', async outcome => {
    const h = embeddedHost(), api = fakeApi();
    api.withdrawImportSource = vi.fn(async () => {
      if (outcome === 'rejected withdrawal') throw new ApiError('source_operation_changed', '该原件的导入状态已变化', 409);
      return { ...receipt, batch_id: '99' };
    });
    try {
      const { file, confirmation } = await openConfirmation(h, api);
      const before = h.requests().length;
      fireEvent.click(within(confirmation).getByRole('button', { name: '删除导入' }));
      const alert = await within(confirmation).findByRole('alert');
      expect(alert.textContent).toContain(outcome === 'rejected withdrawal' ? '该原件的导入状态已变化' : '撤回回执与当前原件不一致');
      expect(file.isConnected).toBe(true);
      expect(h.requests()).toHaveLength(before);
    } finally { h.close(); }
  });

  it.each(['read-only', 'new canvas'])('rechecks the host at withdrawal dispatch before the next context event (%s)', async reason => {
    const h = embeddedHost(), api = fakeApi();
    const withdraw = vi.fn(async () => receipt);
    api.withdrawImportSource = withdraw;
    try {
      const { file, confirmation } = await openConfirmation(h, api);
      if (reason === 'new canvas') h.access.canvasGeneration++;
      else h.access.writable = false;
      fireEvent.click(within(confirmation).getByRole('button', { name: '删除导入' }));
      await waitFor(() => expect((within(confirmation).getByRole('button', { name: '删除导入' }) as HTMLButtonElement).disabled).toBe(true));
      expect(withdraw).not.toHaveBeenCalled();
      expect(file.isConnected).toBe(true);
    } finally { h.close(); }
  });

  it.each(['rebind', 'switch', 'return'])('settles a dispatched withdrawal only for the original case after %s', async change => {
    const h = embeddedHost(), api = fakeApi(), pending = deferred<typeof receipt>();
    const post = vi.fn();
    vi.stubGlobal('BroadcastChannel', class { postMessage = post; close() {} });
    const withdraw = api.withdrawImportSource = vi.fn((_caseId: string, _sourceId: string, _batchId: string, signal?: AbortSignal) =>
      new Promise<typeof receipt>((resolve, reject) => {
        signal?.addEventListener('abort', () => reject(new DOMException('cancelled', 'AbortError')));
        void pending.promise.then(resolve);
      }));
    try {
      const { confirmation } = await openConfirmation(h, api);
      const before = h.requests().length;
      fireEvent.click(within(confirmation).getByRole('button', { name: '删除导入' }));
      await waitFor(() => expect(withdraw).toHaveBeenCalledOnce());
      if (change === 'rebind') h.bind({ generation: 2 });
      else h.bind({ caseId: '2', name: cases[1].name, generation: 2 });
      if (change === 'return') h.bind({ generation: 3 });
      expect(withdraw.mock.calls[0][3]).toBeUndefined();
      expect(confirmation.isConnected).toBe(false);
      await act(async () => pending.resolve(receipt));
      expect(post).toHaveBeenCalledExactlyOnceWith({ caseId: '1', kind: 'data' });
      expect(h.requests()).toHaveLength(before);
      expect(withdraw).toHaveBeenCalledOnce();
      expect(screen.queryByRole('dialog', { name: '删除文件的导入？' })).toBeNull();
      await screen.findByRole('button', { name: change === 'switch' ? '核对流水 SYN-2' : '核对流水 SYN-1' });
    } finally { h.close(); vi.unstubAllGlobals(); }
  });

  it('retires the open deletion confirmation even after the same screen becomes writable again', async () => {
    const h = embeddedHost(), api = fakeApi();
    const withdraw = api.withdrawImportSource = vi.fn(async () => receipt);
    try {
      const { confirmation } = await openConfirmation(h, api);
      const remove = within(confirmation).getByRole<HTMLButtonElement>('button', { name: '删除导入' });
      h.access.revision++;
      h.access.writable = false;
      h.send({ type: 'data-changed', caseId: '1', generation: 1 });
      h.access.writable = true;
      h.bind();
      expect(remove.disabled).toBe(true);
      fireEvent.click(remove);
      expect(withdraw).not.toHaveBeenCalled();
    } finally { h.close(); }
  });
});

describe('verified parent import settlement', () => {
  it('clears only the original local unknown banner after a trusted current parent settlement without posting again', async () => {
    const h = embeddedHost(), api = fakeApi();
    api.commit = vi.fn(async () => { throw new ApiError('synthetic_lost_receipt', '合成提交回执丢失'); });
    try {
      render(<App api={api} embedded />); h.bind(); await screen.findByRole('button', { name: '核对流水 SYN-1' });
      await h.upload(); await h.answer('import-acquire'); await screen.findByText('合成提交回执丢失');
      fireEvent.click(screen.getByRole('button', { name: '关闭进度' }));
      h.bind({ pendingImports: [] });
      expect(screen.getByRole('region', { name: '待核对导入' })).toBeTruthy();
      expect(screen.getByText(/导入提交结果尚未确认/)).toBeTruthy();
      for (const message of [
        { caseId: '2', generation: 1, importId: preview.import_id },
        { caseId: '1', generation: 0, importId: preview.import_id },
        { caseId: '1', generation: 1, importId: 'abcdefabcdef' },
      ]) {
        h.send({ type: 'feedback-import-settled', ...message });
        expect(screen.getByRole('region', { name: '待核对导入' })).toBeTruthy();
        expect(screen.getByText(/导入提交结果尚未确认/)).toBeTruthy();
      }
      const requests = h.requests().length;
      h.send({ type: 'feedback-import-settled', caseId: '1', generation: 1, importId: preview.import_id });
      await waitFor(() => expect(screen.queryByRole('region', { name: '待核对导入' })).toBeNull());
      expect(screen.queryByText(/导入提交结果尚未确认/)).toBeNull();
      expect(h.requests()).toHaveLength(requests); expect(api.commit).toHaveBeenCalledOnce();
    } finally { h.close(); }
  });
});

describe('late local import transport replies', () => {
  it('does not revive a local unknown banner when the parent already verified and settled the original import', async () => {
    const h = embeddedHost(), api = fakeApi();
    let reject!: (reason: Error) => void;
    api.commit = vi.fn(() => new Promise<Awaited<ReturnType<FundsApi['commit']>>>((_resolve, fail) => { reject = fail; }));
    try {
      render(<App api={api} embedded />); h.bind(); await screen.findByRole('button', { name: '核对流水 SYN-1' });
      await h.upload(); await h.answer('import-acquire'); await waitFor(() => expect(api.commit).toHaveBeenCalledOnce());
      h.send({ type: 'feedback-import-settled', caseId: '1', generation: 1, importId: preview.import_id });
      expect(screen.queryByRole('region', { name: '待核对导入' })).toBeNull();
      await act(async () => reject(new Error('合成本地回执迟到失败')));
      await screen.findByText('流水已写入当前案件');
      expect(screen.queryByText('合成本地回执迟到失败')).toBeNull();
      expect(screen.queryByRole('button', { name: '重新查询进度' })).toBeNull();
      expect(screen.queryByRole('region', { name: '待核对导入' })).toBeNull();
      expect(screen.queryByText(/导入提交结果尚未确认/)).toBeNull();
      expect(api.commit).toHaveBeenCalledOnce();
    } finally { h.close(); }
  });
});


describe('settled original import result observation', () => {
  it('drops late nonterminal child feedback after settlement while forwarding the actual error receipt', async () => {
    const createFeedback = feedbackModule.createFeedbackChannel;
    let port: feedbackModule.FundsFeedbackPort | undefined;
    const feedback = vi.spyOn(feedbackModule, 'createFeedbackChannel').mockImplementation(options => {
      const channel = createFeedback(options); if (options.publish) port = channel.port; return channel;
    });
    const h = embeddedHost(), api = fakeApi(), receipt = deferred<ImportJob>();
    api.commit = vi.fn(async () => { throw new Error('合成POST回执丢失'); });
    api.job = vi.fn(() => receipt.promise);
    try {
      render(<App api={api} embedded />); h.bind(); await screen.findByRole('button', { name: '核对流水 SYN-1' });
      await h.upload(); await h.answer('import-acquire'); await screen.findByText('合成POST回执丢失');
      const requests = h.requests().length;
      h.send({ type: 'feedback-import-settled', caseId: '1', generation: 1, importId: preview.import_id });
      await waitFor(() => expect(api.job).toHaveBeenCalledOnce());
      const before = h.messages.mock.calls.length;
      for (const status of ['running', 'unknown'] as const) port!.task({ id: `import:${preview.import_id}`,
        operation: 'import', importId: preview.import_id, status, title: '合成迟到状态' });
      await act(async () => receipt.resolve({ ...completed, stage: 'error', error: '合成服务端确认失败', result: null }));
      await screen.findByText('合成服务端确认失败');
      const tasks = h.messages.mock.calls.slice(before).map(([message]) => message)
        .filter(message => message.type === 'feedback' && message.event?.kind === 'task');
      expect(tasks.some(message => message.event.status === 'error')).toBe(true);
      expect(tasks.every(message => message.event.status === 'error')).toBe(true);
      expect(api.commit).toHaveBeenCalledOnce(); expect(h.requests()).toHaveLength(requests);
    } finally { feedback.mockRestore(); h.close(); }
  });

  it.each(['done', 'error'] as const)('reads the real %s receipt into an already-open unknown dialog without another POST or release request', async stage => {
    const h = embeddedHost(), api = fakeApi();
    api.commit = vi.fn(async () => { throw new Error('合成POST回执丢失'); });
    api.job = vi.fn(async (): Promise<ImportJob> => stage === 'done' ? completed : { ...completed, stage: 'error', error: '合成服务端确认失败', result: null });
    try {
      render(<App api={api} embedded />); h.bind(); await screen.findByRole('button', { name: '核对流水 SYN-1' });
      await h.upload(); await h.answer('import-acquire'); await screen.findByText('合成POST回执丢失');
      const requests = h.requests().length, feedbackBefore = h.messages.mock.calls.length;
      h.send({ type: 'feedback-import-settled', caseId: '1', generation: 1, importId: preview.import_id });
      if (stage === 'done') await screen.findByText('流水已写入当前案件');
      else await screen.findByText('合成服务端确认失败');
      expect(api.job).toHaveBeenCalledWith('1', preview.import_id, expect.any(AbortSignal));
      expect(api.commit).toHaveBeenCalledOnce(); expect(h.requests()).toHaveLength(requests);
      expect(h.messages.mock.calls.slice(feedbackBefore).filter(([message]) => message.type === 'feedback' && message.event?.kind === 'task').every(([message]) => ['success', 'error'].includes(message.event.status))).toBe(true);
      expect(screen.queryByText('合成POST回执丢失')).toBeNull();
      expect(screen.queryByRole('button', { name: '重新查询进度' })).toBeNull();
      expect(screen.queryByRole('region', { name: '待核对导入' })).toBeNull();
    } finally { h.close(); }
  });
});

describe('case ledger controls', () => {
  it('clears a list filter without changing the open case or issuing a ledger query', async () => {
    const api = fakeApi(); api.flows = vi.fn(api.flows);
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.click(screen.getByRole('button', { name: '收起案件列表' }));
    const input = screen.getByLabelText('筛选案件');
    fireEvent.change(input, { target: { value: '乙' } });
    fireEvent.click(screen.getByRole('button', { name: '查询案件' }));
    expect(screen.getByRole('button', { name: '收起案件列表' }).getAttribute('aria-expanded')).toBe('true');
    expect(screen.queryByRole('button', { name: '合成案件甲' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '清除案件筛选' }));
    expect(document.activeElement).toBe(input);
    expect(screen.getByRole('button', { name: '合成案件甲' }).getAttribute('aria-pressed')).toBe('true');
    expect(api.flows).toHaveBeenCalledOnce();
  });

  it('separates draft reset, applied reset and column disclosure without losing full row values', async () => {
    const api = fakeApi(); api.flows = vi.fn(api.flows);
    render(<App api={api} />);
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    const account = screen.getByLabelText<HTMLInputElement>('账号筛选');
    fireEvent.change(account, { target: { value: '000SYN-A' } });
    const toggle = screen.getByRole('button', {name: '显示流水号和摘要'});
    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByText('Synthetic transfer')).toBeTruthy();
    expect(screen.getByText('SYN-1')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', {name:'清除筛选'}));
    expect(document.activeElement).toBe(account); expect(account.value).toBe('');
    expect(api.flows).toHaveBeenCalledOnce();
    fireEvent.change(account, { target: { value: '000SYN-A' } });
    fireEvent.click(screen.getByRole('button', {name:'查询'}));
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    expect(api.flows).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', {name:'清除筛选'}));
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    expect(api.flows).toHaveBeenCalledTimes(3);
    expect(api.flows).toHaveBeenLastCalledWith('1', { account:'', kw:'', page:1 }, expect.any(AbortSignal));
  });

  it('does not present missing currency totals as confirmed zero', async () => {
    const api = fakeApi();
    api.stats = async id => ({ ...stats(id), flows:null, amount_total:null, currency:null, amount_totals:[] });
    render(<App api={api} />); await screen.findByRole('button', { name: '核对流水 SYN-1' });
    const summary = screen.getByLabelText('案件汇总');
    expect(summary.textContent).toContain('金额待定'); expect(summary.textContent).not.toContain('0.00');
  });
});

it('returns to the last available page after a case shrinks without submitting the retained draft', async () => {
  const api = fakeApi();
  let reduced = false;
  const reads = vi.fn(async (id: string, filters: {account:string; kw:string; page:number}) => {
    const total = reduced ? 10 : 51;
    return { ...page(id, reduced && filters.page > 1 ? [] : [row(id)]), page:filters.page, total };
  });
  api.flows = reads;
  render(<App api={api} />);
  await screen.findByText('第 1 / 2 页');
  fireEvent.click(screen.getByRole('button', { name: '下一页' }));
  await screen.findByText('第 2 / 2 页');
  fireEvent.change(screen.getByLabelText('摘要或流水号'), { target:{ value:'未提交' } });
  fireEvent.click(screen.getByRole('button', { name: '合成案件乙' }));
  await screen.findByRole('button', { name: '核对流水 SYN-2' });
  reduced = true;
  fireEvent.click(screen.getByRole('button', { name: '合成案件甲' }));
  await waitFor(() => expect(reads.mock.calls.slice(-2).map(([id,filter])=>[id,filter.page,filter.kw])).toEqual([['1',2,''],['1',1,'']]));
  await screen.findByRole('button', { name:'核对流水 SYN-1' });
  expect(screen.getByText('第 1 / 1 页')).toBeTruthy();
  expect(screen.getByLabelText<HTMLInputElement>('摘要或流水号').value).toBe('未提交');
  expect(screen.queryByText('当前案件还没有流水')).toBeNull();
});

it('pairs both parties in the verification dialog without replacing the source identifiers or reinterpreting time', async () => {
  const api = fakeApi();
  api.flows = async id => page(id, [{...row(id), payer_display_account:'00000000000000000001', payee_display_account:'90071992547409931234',
    raw_payer_account:'RAW-DEBIT', raw_payee_account:'RAW-CREDIT', trade_time_utc:'2026-01-01T02:00:00', trade_time_offset:'+08:00'}]);
  render(<App api={api} />);
  fireEvent.click(await screen.findByRole('button', {name:'核对流水 SYN-1'}));
  const dialog = within(screen.getByRole('dialog',{name:'流水核对'}));
  const value = (label: string) => dialog.getByText(label).nextElementSibling?.textContent;
  expect(value('交易时间')).toBe('2026-01-01 10:00:00');
  expect(value('UTC瞬间')).toBe('2026-01-01 02:00:00');
  expect(value('来源偏移')).toBe('+08:00');
  expect(value('付款账号／卡号')).toBe('00000000000000000001');
  expect(value('收款账号／卡号')).toBe('90071992547409931234');
  expect(value('来源付款标识')).toBe('RAW-DEBIT');
  expect(value('来源收款标识')).toBe('RAW-CREDIT');
  expect(value('交易金额')).toBe('9,999,999,999,999,999.99 CNY');
  expect(value('交易后余额')).toBe('未提供');
  expect(dialog.getByRole('region',{name:'流水来源'})).toBeTruthy();
});

it('retires a pending revert on current host invalidation while keeping the case draft', async () => {
  const h = embeddedHost(), api = fakeApi();
  const revert = vi.fn();
  api.revertReread = revert;
  api.reread = async id => ({ case_id: id, state: 'current', generation: 26, message: null,
    progress: null, summary: null, needs_review: [], revert_available: true, revert_revision: '8'.repeat(32), revert_blocked: null });
  try {
    render(<App api={api} embedded />); h.bind();
    await screen.findByRole('button', { name: '核对流水 SYN-1' });
    fireEvent.change(screen.getByLabelText('账号筛选'), { target: { value: 'SYN-DRAFT' } });
    fireEvent.click(screen.getByRole('button', { name: '导入记录' }));
    fireEvent.click(await screen.findByRole('button', { name: '退回上一修订' }));
    const previous = screen.getByRole('button', { name: '确认退回' });
    h.send({ type: 'data-changed', caseId: '2', generation: 1 });
    expect(previous.isConnected).toBe(true);
    h.access.revision++;
    fireEvent.click(previous);
    expect(revert).not.toHaveBeenCalled();
    h.send({ type: 'data-changed', caseId: '1', generation: 1 });
    expect(previous.isConnected).toBe(false);
    fireEvent.click(previous);
    expect(revert).not.toHaveBeenCalled();
    await screen.findByRole('button', { name: '退回上一修订' });
    expect(screen.getByLabelText<HTMLInputElement>('账号筛选').value).toBe('SYN-DRAFT');
  } finally { h.close(); }
});

it('withdraws a previously offered confirmation on status failure without retrying a failed first read', async () => {
  const h = embeddedHost(), api = fakeApi();
  const revert = api.revertReread = vi.fn();
  let reads = 0;
  api.reread = async id => {
    if (++reads > 1) throw new Error('合成状态读取失败');
    return { case_id: id, state: 'current', generation: 26, message: null, restoring: true,
      progress: null, summary: null, needs_review: [], revert_available: true, revert_revision: '8'.repeat(32), revert_blocked: null };
  };
  try {
    render(<App api={api} embedded />); h.bind();
    fireEvent.click(await screen.findByRole('button', { name: '导入记录' }));
    fireEvent.click(await screen.findByRole('button', { name: '退回上一修订' }));
    const confirmation = screen.getByRole('button', { name: '确认退回' });
    await waitFor(() => expect(confirmation.isConnected).toBe(false), { timeout: 3500 });
    await screen.findByText('合成状态读取失败');
    expect(screen.queryByRole('button', { name: '确认退回' })).toBeNull();
    expect(revert).not.toHaveBeenCalled();
    expect(reads).toBe(3);
  } finally { h.close(); }
});

it('passes the original revert request through and notifies its original case after a rebind', async () => {
  const h = embeddedHost(), api = fakeApi(), post = vi.fn();
  const result = { case_id: '1', state: 'current' as const, generation: 26, message: null,
    progress: null, summary: null, needs_review: [], revert_available: true, revert_revision: '8'.repeat(32), revert_blocked: null };
  const pending = deferred<typeof result>();
  const revert = api.revertReread = vi.fn(() => pending.promise);
  api.reread = async () => result;
  vi.stubGlobal('BroadcastChannel', class { postMessage = post; close() {} });
  try {
    render(<App api={api} embedded />); h.bind();
    fireEvent.click(await screen.findByRole('button', { name: '导入记录' }));
    fireEvent.click(await screen.findByRole('button', { name: '退回上一修订' }));
    fireEvent.click(screen.getByRole('button', { name: '确认退回' }));
    expect(revert).toHaveBeenCalledWith('1', '8'.repeat(32));
    h.bind({ caseId: '2', name: '合成案件乙', generation: 2 });
    expect(screen.queryByRole('dialog', { name: '导入记录' })).toBeNull();
    await act(async () => pending.resolve(result));
    expect(post).toHaveBeenCalledExactlyOnceWith({ caseId: '1', kind: 'reread' });
    expect(revert).toHaveBeenCalledOnce();
  } finally { vi.unstubAllGlobals(); h.close(); }
});

it('keeps a peer withdrawal read-only when reopening a standalone receipt menu', async () => {
  let channel: { onmessage?: (event: { data: unknown }) => void };
  vi.stubGlobal('BroadcastChannel', class {
    onmessage?: (event: { data: unknown }) => void;
    constructor() { channel = this; }
    postMessage() {}
    close() {}
  });
  const api = fakeApi(), sourceId = preview.import_id, batchId = completed.result!.batch_id;
  const result = { ...completed.result!, source_id: sourceId };
  api.imports = async id => ({ case_id: id, items: [session({ stage: 'done', result })] });
  api.job = async () => ({ ...completed, result });
  const withdraw = api.withdrawImportSource = vi.fn(async () => ({ case_id: '1', source_id: sourceId, batch_id: batchId }));
  api.importSourceMetadata = vi.fn(async () => ({
    case_id: '1', source_id: sourceId, filename: preview.filename, sha256: 'a'.repeat(64), size_bytes: 9,
    registered_at: '2026-11-19T09:00:00Z', material_name: null, source_available: true, active_batch_id: batchId, withdrawn: false,
  }));
  const withdrawal = { id: 'pending-one', sourceId, batchId };
  const receive = async (kind: string, check?: typeof withdrawal) => act(async () => {
    channel.onmessage?.({ data: { caseId: '1', kind, withdrawal: check } });
  });
  try {
    render(<App api={api} embedded={false} />);
    fireEvent.click(await screen.findByRole('button', { name: '导入记录' }));
    fireEvent.click(await screen.findByRole('button', { name: '查看回执' }));
    const file = await screen.findByRole('treeitem', { name: /synthetic\.csv/ });
    const menu = async () => {
      fireEvent.contextMenu(file, { clientX: 100, clientY: 120 });
      return screen.findByRole<HTMLButtonElement>('menuitem', { name: '删除文件…' });
    };
    await receive('withdrawal-pending', withdrawal);
    await receive('data');
    await receive('data', { ...withdrawal, id: 'other' });
    const remove = await menu();
    fireEvent.click(remove);
    const confirm = screen.queryByRole('button', { name: '删除导入' });
    if (confirm) fireEvent.click(confirm);
    await act(async () => {});
    expect(api.importSourceMetadata).toHaveBeenCalled();
    expect(withdraw).not.toHaveBeenCalled();
    expect(remove.disabled).toBe(true);
    fireEvent.keyDown(remove, { key: 'Escape' });
    expect(remove.isConnected).toBe(false);
    await receive('withdrawal-not-applied', withdrawal);
    expect(screen.getByText(/本次撤回未生效/)).toBeTruthy();
    await receive('data');
    expect(screen.queryByText(/原批次仍在/)).toBeNull();
    const fresh = await menu();
    expect(fresh.disabled).toBe(false);
    expect(api.importSourceMetadata).toHaveBeenCalledTimes(2);
    expect(withdraw).not.toHaveBeenCalled();
    fireEvent.click(fresh);
    fireEvent.click(screen.getByRole('button', { name: '删除导入' }));
    await waitFor(() => expect(file.isConnected).toBe(false));
    expect(withdraw).toHaveBeenCalledOnce();
    expect(screen.queryByText(/本次撤回未生效/)).toBeNull();
  } finally { vi.unstubAllGlobals(); }
});

it('keeps a standalone check with its case and releases only the verified rollback', async () => {
  let receive!: (event: { data: unknown }) => void;
  const post = vi.fn(), api = fakeApi();
  vi.stubGlobal('BroadcastChannel', class {
    set onmessage(listener: typeof receive) { receive = listener; }
    postMessage = post;
    close() {}
  });
  const id = 'synthetic-attempt', batchId = '9007199254740994', revision = 'a'.repeat(32);
  const check = { id, batchId };
  let completed = false;
  api.stats = async caseId => ({ ...stats(caseId), analysis_revision: revision });
  api.flows = async caseId => ({ ...page(caseId), analysis_revision: revision });
  api.withdrawalStatus = vi.fn(async () => ({ state: 'not_applied', batch_active: true, case_id: '1', source_id: null, batch_id: batchId,
    operation_id: completed ? id : 'another', analysis_revision: revision }));
  const retry = () => screen.queryByRole('button', { name: '核对撤回结果' });
  try {
    render(<App api={api} embedded={false} />);
    const choose = async (index: number) => {
      fireEvent.click(await screen.findByRole('button', { name: cases[index].name }));
      await screen.findByRole('button', { name: '核对流水 SYN-' + cases[index].id });
    };
    await choose(0);
    act(() => receive({ data: { caseId: '1', kind: 'withdrawal-pending', withdrawal: check } }));
    expect(retry()).not.toBeNull();
    await choose(1);
    expect(retry()).toBeNull();
    act(() => receive({ data: { caseId: '2', kind: 'data', withdrawal: check } }));
    await choose(0);
    fireEvent.click(retry()!);
    await screen.findByText(/撤回结果仍待核对/);
    expect(post).not.toHaveBeenCalled();
    completed = true;
    fireEvent.click(retry()!);
    await screen.findByText(/本次撤回未生效/);
    expect(retry()).toBeNull();
    expect(post).toHaveBeenCalledExactlyOnceWith({ caseId: '1', kind: 'withdrawal-not-applied', withdrawal: check });
    expect(api.withdrawalStatus).toHaveBeenCalledTimes(2);
    expect(api.withdrawalStatus).toHaveBeenCalledWith('1', batchId, id, undefined, expect.any(AbortSignal));
  } finally { vi.unstubAllGlobals(); }
});
