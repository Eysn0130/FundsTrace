import { StrictMode } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AccountWorkspace, type AccountWorkspaceProps } from './AccountWorkspace';
import type { AccountPage, AccountProfile, AccountRegistryApi, AccountRow, AccountSuggestions, AccountWorkspaceActions } from './types';

const accountA = '0009007199254740993'; const accountB = '0009007199254740994';
const context = { caseId: '1', name: '合成资料核对案', generation: 1 };
const cases = [{ id: '1', name: context.name }, { id: '2', name: '合成另一案件' }];
type Mutable<T> = { -readonly [K in keyof T]: T[K] };
const row = (account = accountA, overrides: Partial<AccountRow> = {}): AccountRow => ({ account, name: '合成同名主体', id_no: null, identity_updated_at: null, photo_at: null, is_main: false, main_source: null, main_marked_at: null, has_flows: true, ...overrides });
const profile = (account = accountA, caseId = '1', overrides: Partial<AccountProfile> = {}): AccountProfile => ({ ...row(account), case_id: caseId, photo: null, cnt: 5, in_cnt: 2, out_cnt: 3, in_totals: [{ currency: 'CNY', amount: '9999999999999999.99' }, { currency: 'USD', amount: '0.01' }], out_totals: [{ currency: 'CNY', amount: '100.23' }], in_amt: null, out_amt: '100.23', tmin: '2026-01-01 10:00:00', tmax: '2026-01-20 12:30:00', top_counterparties: [], ...overrides });
function fixture() {
  const api: Mutable<AccountRegistryApi> = {
    list: vi.fn(async (caseId, query) => ({ case_id: caseId, source: query.source, total: 2, page: query.page, page_size: query.pageSize, items: [row(), row(accountB)] })),
    profile: vi.fn(async (caseId, account) => profile(account, caseId)),
    photoUrl: (caseId, account, updatedAt, original) => `/photo/${original ? 'orig' : 'img'}?${new URLSearchParams({ case_id: caseId, account, v: updatedAt })}`,
  };
  const actions: Mutable<AccountWorkspaceActions> = { mutate: vi.fn(async () => {}), reconcile: vi.fn(async () => {}), openMainAccounts: vi.fn(async () => {}), importIdentity: vi.fn(async () => {}), downloadTemplate: vi.fn(async () => {}), viewFlows: vi.fn(async () => {}) };
  const props: AccountWorkspaceProps = { context, cases, revision: 0, actions, api, onSelectCase: vi.fn(async () => {}) };
  return { api, actions, props };
}
function deferred<T>() { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done; }); return { promise, resolve }; }
const details = () => screen.getByRole('complementary', { name: '账户资料' });
const suggestionPage = (caseId: string, q: string, source: 'flows' | 'identity' = 'flows'): AccountSuggestions => ({ case_id: caseId, source, query: q.normalize('NFKC').trim(), items: [accountA, accountB].map((account, index) => ({ account, name: '合成同名主体', id_no: index ? '00000020000202000X' : null, matched_field: 'name', matched_text: '合成同名主体' })), has_more: false, next_offset: null });
function measureSearch(input: HTMLElement) {
  vi.spyOn(input, 'getBoundingClientRect').mockReturnValue({ x: 100, y: 100, left: 100, top: 100, right: 700, bottom: 132, width: 600, height: 32, toJSON: () => ({}) });
  // jsdom has no rendered popover top layer; simulate only its show/hide visibility.
  input.parentElement?.querySelectorAll<HTMLElement>('[popover]').forEach(layer => Object.defineProperties(layer, {
    showPopover: { value: () => { layer.style.display = 'block'; } }, hidePopover: { value: () => { layer.style.display = 'none'; } },
  }));
}
async function ready() { await screen.findByLabelText('身份证号'); }
beforeEach(() => {
  let next = 0;
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: vi.fn(() => `blob:synthetic-${++next}`) });
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: vi.fn() });
});
afterEach(() => vi.restoreAllMocks());

describe('AccountWorkspace', () => {
  it('shows card numbers while sending the stable entity key for exact queries and account actions', async () => {
    const h = fixture(), key = 'fte_synthetic_a', display = '000SYN-CARD-A';
    h.api.list = vi.fn(async (caseId, query) => ({ case_id: caseId, source: query.source, total: 1, page: 1, page_size: 30, items: [row(key, { display_account: display })] }));
    h.api.profile = vi.fn(async (caseId, account) => profile(account, caseId, { display_account: display }));
    h.api.suggestions = vi.fn(async (caseId, query) => ({ ...suggestionPage(caseId, query.q), items: [{ account: key, display_account: display, name: '合成同名主体', id_no: null, matched_field: 'account' as const, matched_text: display }] }));
    render(<AccountWorkspace {...h.props} />); await ready();
    expect(within(details()).getByText(display)).toBeTruthy();
    expect(within(details()).queryByText(key)).toBeNull();
    const input = screen.getByLabelText('搜索户名或账号'); measureSearch(input); input.focus();
    fireEvent.input(input, { target: { value: '000SYN' } });
    fireEvent.click(await screen.findByRole('option', { name: new RegExp(display) }));
    expect((input as HTMLInputElement).value).toBe(display);
    fireEvent.click(screen.getByRole('button', { name: '查询账户' }));
    await waitFor(() => expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'flows', q: key, page: 1, pageSize: 30, accountExact: true }, expect.any(AbortSignal)));
    expect(h.api.profile).toHaveBeenCalledWith('1', key, expect.any(AbortSignal));
  });

  it.each(['SVG', 'Enter'])('only fills the chosen account until %s submits, and clears its exact binding after manual editing', async submit => {
    const h = fixture();
    h.api.suggestions = vi.fn(async (caseId, query) => suggestionPage(caseId, query.q, query.source));
    h.api.list = vi.fn(async (caseId, query) => ({ case_id: caseId, source: query.source, total: query.accountExact ? 1 : 2, page: query.page, page_size: 30, items: query.accountExact ? [row(query.q)] : [row(), row(accountB)] }));
    render(<AccountWorkspace {...h.props} />); await ready();
    const input = screen.getByLabelText('搜索户名或账号'); measureSearch(input); input.focus();
    fireEvent.input(input, { target: { value: '合' } });
    const option = await screen.findByRole('option', { name: new RegExp(accountB) });
    expect(h.api.list).toHaveBeenCalledOnce(); expect(h.actions.mutate).not.toHaveBeenCalled();
    if (submit === 'Enter') {
      fireEvent.keyDown(input, { key: 'End' });
      fireEvent.keyDown(input, { key: 'Enter' });
    } else fireEvent.click(option);
    await act(async () => {});
    expect((input as HTMLInputElement).value).toBe(accountB);
    expect(h.api.list).toHaveBeenCalledOnce(); expect(h.api.profile).toHaveBeenCalledOnce();
    expect(within(details()).getByText(accountA)).toBeTruthy();
    expect(within(details()).queryByText(accountB)).toBeNull();
    if (submit === 'Enter') fireEvent.keyDown(input, { key: 'Enter' });
    else fireEvent.click(screen.getByRole('button', { name: '查询账户' }));
    await waitFor(() => expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'flows', q: accountB, page: 1, pageSize: 30, accountExact: true }, expect.any(AbortSignal)));
    await waitFor(() => expect(h.api.profile).toHaveBeenLastCalledWith('1', accountB, expect.any(AbortSignal)));
    expect((input as HTMLInputElement).value).toBe(accountB);
    fireEvent.input(input, { target: { value: '0009' } });
    fireEvent.click(screen.getByRole('button', { name: '查询账户' }));
    await waitFor(() => expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'flows', q: '0009', page: 1, pageSize: 30 }, expect.any(AbortSignal)));
    expect(h.actions.viewFlows).not.toHaveBeenCalled();
  });

  it('completes text with Shift+Enter without reading profiles, querying the list or saving, and leaves IME Enter to the input method', async () => {
    const h = fixture(); h.api.suggestions = vi.fn(async (caseId, query) => suggestionPage(caseId, query.q, query.source));
    render(<AccountWorkspace {...h.props} />); await ready();
    const input = screen.getByLabelText('搜索户名或账号') as HTMLInputElement; measureSearch(input); input.focus();
    fireEvent.compositionStart(input); fireEvent.input(input, { target: { value: '合' } });
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 229, isComposing: true });
    expect(h.api.suggestions).not.toHaveBeenCalled(); expect(h.api.list).toHaveBeenCalledOnce();
    fireEvent.submit(input.closest('form')!); expect(h.api.list).toHaveBeenCalledOnce();
    fireEvent.compositionEnd(input);
    await screen.findByRole('option', { name: new RegExp(accountA) });
    await waitFor(() => expect(input.parentElement?.querySelector('.fep-ghost-suffix')?.textContent).toBe('成同名主体'));
    fireEvent.keyDown(input, { key: 'Enter', shiftKey: true });
    expect(input.value).toBe('合成同名主体');
    expect(h.api.list).toHaveBeenCalledOnce(); expect(h.api.profile).toHaveBeenCalledOnce(); expect(h.actions.mutate).not.toHaveBeenCalled();
    expect(screen.getByLabelText('身份证号').getAttribute('role')).toBeNull();
  });

  it('revokes a pending suggestion on source changes, hidden pages and A–B–A rebinding even when transport ignores abort', async () => {
    const h = fixture(), requests: { caseId: string; source: 'flows' | 'identity'; signal: AbortSignal; reply: ReturnType<typeof deferred<AccountSuggestions>> }[] = [];
    h.api.suggestions = vi.fn((caseId, query, signal) => { const reply = deferred<AccountSuggestions>(); requests.push({ caseId, source: query.source, signal, reply }); return reply.promise; });
    const { rerender } = render(<AccountWorkspace {...h.props} />); await ready();
    let input = screen.getByLabelText('搜索户名或账号'); measureSearch(input); input.focus(); fireEvent.input(input, { target: { value: '合' } });
    await waitFor(() => expect(requests).toHaveLength(1));
    fireEvent.click(screen.getByRole('tab', { name: '身份证对照记录' }));
    expect(requests[0].signal.aborted).toBe(true);
    await act(async () => requests[0].reply.resolve(suggestionPage('1', '合')));
    expect(document.querySelector('.fep-popup [role="option"]')).toBeNull();
    input.focus(); fireEvent.input(input, { target: { value: '合' } }); await waitFor(() => expect(requests).toHaveLength(2));
    rerender(<AccountWorkspace {...h.props} active={false} />); expect(requests[1].signal.aborted).toBe(true);
    await act(async () => requests[1].reply.resolve(suggestionPage('1', '合', 'identity'))); expect(document.querySelector('.fep-popup [role="option"]')).toBeNull();
    rerender(<AccountWorkspace {...h.props} context={{ caseId: '2', name: cases[1].name, generation: 2 }} />); await ready();
    rerender(<AccountWorkspace {...h.props} context={{ ...context, generation: 3 }} />); await ready();
    input = screen.getByLabelText('搜索户名或账号'); measureSearch(input); input.focus(); fireEvent.input(input, { target: { value: '合' } });
    await waitFor(() => expect(requests).toHaveLength(3));
    rerender(<AccountWorkspace {...h.props} context={{ caseId: '2', name: cases[1].name, generation: 4 }} />); await ready();
    rerender(<AccountWorkspace {...h.props} context={{ ...context, generation: 5 }} />); await ready();
    input = screen.getByLabelText('搜索户名或账号'); measureSearch(input); input.focus(); fireEvent.input(input, { target: { value: '合' } });
    await waitFor(() => expect(requests).toHaveLength(4));
    expect(requests[2].signal.aborted).toBe(true);
    await act(async () => requests[2].reply.resolve(suggestionPage('1', '合'))); expect(document.querySelector('.fep-popup [role="option"]')).toBeNull();
    rerender(<AccountWorkspace {...h.props} context={{ ...context, generation: 5 }} revision={1} />);
    expect(requests[3].signal.aborted).toBe(true);
    await act(async () => requests[3].reply.resolve(suggestionPage('1', '合'))); expect(document.querySelector('.fep-popup [role="option"]')).toBeNull();
  });

  it('keeps same-name accounts separate and shows exact multi-currency totals without requiring graph membership', async () => {
    const h = fixture(); render(<AccountWorkspace {...h.props} />); await ready();
    expect(screen.getAllByRole('button', { name: /^选择账户 / })).toHaveLength(2);
    expect(within(details()).getByText('9,999,999,999,999,999.99')).toBeTruthy();
    expect(within(details()).getByText('0.01')).toBeTruthy();
    expect(within(within(details()).getByRole('row', { name: /^收入合计/ })).getByText('USD')).toBeTruthy();
    expect(within(details()).getByText('2026-01-01 10:00:00')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: `选择账户 ${accountB}` })); await ready();
    await waitFor(() => expect(within(details()).getByText(accountB)).toBeTruthy());
    expect(h.api.profile).toHaveBeenLastCalledWith('1', accountB, expect.any(AbortSignal));
  });

  it('queries, pages and switches sources using case-bound GET filters', async () => {
    const h = fixture(); h.api.list = vi.fn(async (caseId, query) => ({ case_id: caseId, source: query.source, total: 61, page: query.page, page_size: 30, items: [row()] }));
    render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.change(screen.getByLabelText('搜索户名或账号'), { target: { value: '合成同名' } });
    fireEvent.click(screen.getByRole('button', { name: '查询账户' }));
    await waitFor(() => expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'flows', q: '合成同名', page: 1, pageSize: 30 }, expect.any(AbortSignal)));
    await waitFor(() => expect((screen.getByRole('button', { name: '账户下一页' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: '账户下一页' }));
    await waitFor(() => expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'flows', q: '合成同名', page: 2, pageSize: 30 }, expect.any(AbortSignal)));
    fireEvent.click(screen.getByRole('tab', { name: '身份证对照记录' }));
    await waitFor(() => expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'identity', q: '', page: 1, pageSize: 30 }, expect.any(AbortSignal)));
  });

  it('navigates source tabs with arrows, Home and End and exposes one named tab panel', async () => {
    const h = fixture(); render(<AccountWorkspace {...h.props} />); await ready();
    const flows = screen.getByRole('tab', { name: '本案流水账户' }), identity = screen.getByRole('tab', { name: '身份证对照记录' });
    expect(flows.tabIndex).toBe(0); expect(identity.tabIndex).toBe(-1);
    expect(flows.getAttribute('aria-controls')).toBe(screen.getByRole('tabpanel', { name: '本案流水账户' }).id);
    fireEvent.change(screen.getByLabelText('搜索户名或账号'), { target: { value: '未提交检索' } });
    flows.focus(); fireEvent.keyDown(flows, { key: 'ArrowRight' });
    await waitFor(() => expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'identity', q: '', page: 1, pageSize: 30 }, expect.any(AbortSignal)));
    expect(document.activeElement).toBe(identity); expect(identity.tabIndex).toBe(0); expect(flows.tabIndex).toBe(-1);
    expect(identity.getAttribute('aria-controls')).toBe(screen.getByRole('tabpanel', { name: '身份证对照记录' }).id);
    expect((screen.getByLabelText('搜索户名或账号') as HTMLInputElement).value).toBe('');
    fireEvent.keyDown(identity, { key: 'ArrowRight' }); expect(document.activeElement).toBe(flows);
    fireEvent.keyDown(flows, { key: 'End' }); expect(document.activeElement).toBe(identity);
    fireEvent.keyDown(identity, { key: 'Home' }); expect(document.activeElement).toBe(flows);
    fireEvent.keyDown(flows, { key: 'ArrowLeft' }); expect(document.activeElement).toBe(identity);
  });

  it('announces a delayed save, keeps tabs locked and reconciles an unknown result without reporting success or replaying', async () => {
    const h = fixture(), write = deferred<void>(), check = deferred<void>();
    h.actions.mutate = vi.fn(async () => { await write.promise; throw Object.assign(new Error('合成响应中断'), { code: 'write-unknown', operationId: 'delayed-identity' }); });
    h.actions.reconcile = vi.fn(() => check.promise);
    render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '00000020000101000X' } });
    const save = screen.getByRole('button', { name: '保存' }); fireEvent.click(save);
    expect(save.getAttribute('aria-busy')).toBe('true');
    expect(screen.getByRole('status').textContent).toBe('正在保存身份证号…');
    expect(screen.getByRole('status').getAttribute('aria-busy')).toBe('true');
    const flows = screen.getByRole('tab', { name: '本案流水账户' });
    fireEvent.keyDown(flows, { key: 'ArrowRight' });
    expect(flows.getAttribute('aria-selected')).toBe('true');
    expect((screen.getByRole('tab', { name: '身份证对照记录' }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByText('身份证号已更新。')).toBeNull();
    await act(async () => write.resolve()); await screen.findByText(/有 1 项写入结果尚未确认/);
    expect(save.getAttribute('aria-busy')).toBe('false'); expect((save as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByText('身份证号已更新。')).toBeNull(); expect(h.actions.mutate).toHaveBeenCalledOnce();
    const reconcile = screen.getByRole('button', { name: '核对状态' }); fireEvent.click(reconcile);
    expect(reconcile.getAttribute('aria-busy')).toBe('true');
    expect(screen.getByRole('status').textContent).toBe('正在核对写入结果…');
    await act(async () => check.resolve()); await waitFor(() => expect(screen.queryByText(/有 1 项写入结果尚未确认/)).toBeNull());
    expect(h.actions.mutate).toHaveBeenCalledOnce(); expect(h.actions.reconcile).toHaveBeenCalledWith('delayed-identity', expect.any(AbortSignal));
  });

  it('announces the actual host action while its response is pending', async () => {
    const h = fixture(), download = deferred<void>(); h.actions.downloadTemplate = vi.fn(() => download.promise);
    render(<AccountWorkspace {...h.props} />); await ready();
    const trigger = screen.getByRole('button', { name: '下载模板' }); fireEvent.click(trigger);
    expect(trigger.getAttribute('aria-busy')).toBe('true');
    expect(screen.getByRole('status').textContent).toBe('正在下载身份证对照表模板…');
    expect((screen.getByRole('button', { name: '主账号管理' }) as HTMLButtonElement).disabled).toBe(true);
    await act(async () => download.resolve()); await ready();
    expect(trigger.getAttribute('aria-busy')).toBe('false');
    expect(screen.queryByText('正在下载身份证对照表模板…')).toBeNull();
  });

  it('reloads the valid last page when clearing the only identity record on page two reduces the total to thirty', async () => {
    const h = fixture(); let removed = false;
    const correctedPage = deferred<AccountPage>();
    const firstThirty = Array.from({ length: 30 }, (_, index) => row(`SYN-IDENT-${index + 1}`, { id_no: '00000020000101000X' }));
    h.api.list = vi.fn(async (caseId, query) => {
      if (query.source === 'flows') return { case_id: caseId, source: query.source, total: 1, page: 1, page_size: 30, items: [row()] };
      if (removed && query.page === 1) return correctedPage.promise;
      return { case_id: caseId, source: query.source, total: removed ? 30 : 31, page: query.page, page_size: 30, items: query.page === 1 ? firstThirty : removed ? [] : [row(accountA, { id_no: '00000020000101000X' })] };
    });
    h.api.profile = async (caseId, account) => profile(account, caseId, { id_no: removed && account === accountA ? null : '00000020000101000X' });
    h.actions.mutate = vi.fn(async payload => { if (payload.kind === 'identity-set' && !payload.idNo) removed = true; });
    render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.click(screen.getByRole('tab', { name: '身份证对照记录' }));
    await screen.findByText('1–30，共 31 条');
    fireEvent.click(screen.getByRole('button', { name: '账户下一页' }));
    await screen.findByText('31–31，共 31 条'); await ready();
    fireEvent.click(screen.getByRole('button', { name: '清除身份证号…' }));
    fireEvent.click(screen.getByRole('button', { name: '清除' }));
    await waitFor(() => expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'identity', q: '', page: 1, pageSize: 30 }, expect.any(AbortSignal)));
    expect(screen.queryByText('31–30，共 30 条')).toBeNull();
    expect(screen.queryByText('第 2 / 1 页')).toBeNull();
    expect(screen.queryByRole('heading', { name: '暂无身份证对照记录' })).toBeNull();
    await act(async () => correctedPage.resolve({ case_id: '1', source: 'identity', total: 30, page: 1, page_size: 30, items: firstThirty }));
    await screen.findByText('1–30，共 30 条');
    expect(screen.getByText('第 1 / 1 页')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: /^选择账户 / })).toHaveLength(30);
  });

  it('shows identity-only accounts with zero funds and disables unsupported main-account creation', async () => {
    const h = fixture(); h.api.list = async (caseId, query) => ({ case_id: caseId, source: query.source, total: 1, page: 1, page_size: 30, items: [row(accountA, { has_flows: false, id_no: '00000020000101000X' })] });
    h.api.profile = async () => profile(accountA, '1', { has_flows: false, id_no: '00000020000101000X', cnt: 0, in_cnt: 0, out_cnt: 0, in_totals: [], out_totals: [], in_amt: '0.00', out_amt: '0.00', tmin: null, tmax: null });
    render(<AccountWorkspace {...h.props} />); await ready();
    expect(within(details()).getAllByText('0.00')).toHaveLength(2);
    expect((screen.getByRole('button', { name: '设为主账号' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: '查看流水' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('00000020000101000X');
  });

  it('states the first and last time by the day alone where no clock is known', async () => {
    const h = fixture(); h.api.profile = async () => profile(accountA, '1', { tmin: '2026-01-01 00:00:00', tmax: '2026-01-20 12:30:00' });
    render(<AccountWorkspace {...h.props} />); await ready();
    expect(within(details()).getByText('最早交易时间').nextElementSibling?.textContent).toBe('2026-01-01');
    expect(within(details()).getByText('最晚交易时间').nextElementSibling?.textContent).toBe('2026-01-20 12:30:00');
  });

  it('saves identity input as a string and requires explicit confirmation to clear the saved identity', async () => {
    const h = fixture(); let idNo = '';
    h.api.profile = async () => profile(accountA, '1', { id_no: idNo });
    h.actions.mutate = vi.fn(async mutation => { if (mutation.kind === 'identity-set') idNo = mutation.idNo; });
    render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '00000020000101000x' } });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(h.actions.mutate).toHaveBeenCalledWith({ kind: 'identity-set', account: accountA, idNo: '00000020000101000X' }, expect.any(AbortSignal)));
    await screen.findByRole('button', { name: '清除身份证号…' });
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '' } });
    expect((screen.getByRole('button', { name: '保存' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '清除身份证号…' }));
    expect(h.actions.mutate).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '清除' }));
    await waitFor(() => expect(h.actions.mutate).toHaveBeenLastCalledWith({ kind: 'identity-set', account: accountA, idNo: '' }, expect.any(AbortSignal)));
  });

  it('retains unsaved identity drafts across account, source and A–B–A case switches', async () => {
    const h = fixture(); const { rerender } = render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '00000020000101000X' } });
    fireEvent.click(screen.getByRole('button', { name: `选择账户 ${accountB}` }));
    await waitFor(() => expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe(''));
    fireEvent.click(screen.getByRole('tab', { name: '身份证对照记录' }));
    fireEvent.click(await screen.findByRole('button', { name: `选择账户 ${accountA}` }));
    await waitFor(() => expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('00000020000101000X'));
    rerender(<AccountWorkspace {...h.props} context={{ caseId: '2', name: cases[1].name, generation: 2 }} />); await ready();
    expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('');
    rerender(<AccountWorkspace {...h.props} context={{ ...context, generation: 3 }} />); await ready();
    expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('00000020000101000X');
  });

  it('refreshes authoritative bases on revision changes while preserving dirty input', async () => {
    const h = fixture(); const { rerender } = render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '00000020000101000X' } });
    h.api.profile = vi.fn(async () => profile(accountA, '1', { id_no: '00000020000202000X' }));
    rerender(<AccountWorkspace {...h.props} revision={1} />); await ready();
    expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('00000020000101000X');
    expect(await screen.findByText(/资料已更新，未提交的身份证号已保留/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '放弃修改' }));
    expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('00000020000202000X');
  });

  it('allows confirmed case-wide draft discard when the edited account disappears and preserves another case draft', async () => {
    const h = fixture(); let visible = true;
    h.api.list = vi.fn(async (caseId, query) => ({ case_id: caseId, source: query.source, total: caseId === '1' && !visible ? 0 : 1, page: query.page, page_size: 30, items: caseId === '1' && !visible ? [] : [row()] }));
    const { rerender } = render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '00000020000101000X' } });
    rerender(<AccountWorkspace {...h.props} context={{ caseId: '2', name: cases[1].name, generation: 2 }} />); await ready();
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '00000020000202000X' } });
    rerender(<AccountWorkspace {...h.props} context={{ ...context, generation: 3 }} />); await ready();
    visible = false; rerender(<AccountWorkspace {...h.props} context={{ ...context, generation: 3 }} revision={1} />);
    await screen.findByRole('heading', { name: '暂无账户' });
    expect(screen.queryByLabelText('身份证号')).toBeNull();
    expect((screen.getByRole('button', { name: '主账号管理' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '放弃本案未提交修改' }));
    fireEvent.click(within(screen.getByRole('dialog', { name: '放弃本案未提交修改' })).getByRole('button', { name: '取消' }));
    expect((screen.getByRole('button', { name: '导入身份证对照表' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '放弃本案未提交修改' }));
    fireEvent.click(screen.getByRole('button', { name: '放弃修改' }));
    expect(screen.queryByRole('button', { name: '放弃本案未提交修改' })).toBeNull();
    expect((screen.getByRole('button', { name: '主账号管理' }) as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByRole('button', { name: '导入身份证对照表' }) as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: '主账号管理' }));
    await waitFor(() => expect(h.actions.openMainAccounts).toHaveBeenCalledOnce());
    expect(h.actions.mutate).not.toHaveBeenCalled();
    rerender(<AccountWorkspace {...h.props} context={{ caseId: '2', name: cases[1].name, generation: 4 }} />); await ready();
    expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('00000020000202000X');
  });

  it('disables case-wide draft discard during busy or unresolved operations, including its confirmation', async () => {
    const h = fixture(); const download = deferred<void>();
    h.actions.downloadTemplate = vi.fn(() => download.promise);
    const { rerender } = render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '00000020000101000X' } });
    fireEvent.click(screen.getByRole('button', { name: '下载模板' }));
    expect((screen.getByRole('button', { name: '放弃本案未提交修改' }) as HTMLButtonElement).disabled).toBe(true);
    await act(async () => download.resolve()); await ready();
    fireEvent.click(screen.getByRole('button', { name: '放弃本案未提交修改' }));
    rerender(<AccountWorkspace {...h.props} unresolvedOperations={[{ operationId: 'pending-main', account: accountA, kind: 'main-set' }]} />);
    const accept = within(screen.getByRole('dialog', { name: '放弃本案未提交修改' })).getByRole<HTMLButtonElement>('button', { name: '放弃修改' });
    expect(accept.disabled).toBe(true); fireEvent.click(accept);
    expect(screen.getByRole('dialog', { name: '放弃本案未提交修改' })).toBeTruthy();
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: '取消' }));
    expect((screen.getByRole('button', { name: '放弃本案未提交修改' }) as HTMLButtonElement).disabled).toBe(true);
    expect(h.actions.mutate).not.toHaveBeenCalled();
  });

  it('delegates import, template, main-account ledger and flow navigation and guards bulk operations with dirty input', async () => {
    const h = fixture(); render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.click(screen.getByRole('button', { name: '导入身份证对照表' })); await waitFor(() => expect(h.actions.importIdentity).toHaveBeenCalledWith(expect.any(AbortSignal))); await ready();
    fireEvent.click(screen.getByRole('button', { name: '下载模板' })); await waitFor(() => expect(h.actions.downloadTemplate).toHaveBeenCalledWith(expect.any(AbortSignal))); await ready();
    fireEvent.click(screen.getByRole('button', { name: '主账号管理' })); await waitFor(() => expect(h.actions.openMainAccounts).toHaveBeenCalledWith(expect.any(AbortSignal))); await ready();
    fireEvent.click(screen.getByRole('button', { name: '查看流水' })); await waitFor(() => expect(h.actions.viewFlows).toHaveBeenCalledWith(accountA, expect.any(AbortSignal))); await ready();
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '未提交输入' } });
    expect((screen.getByRole('button', { name: '主账号管理' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: '导入身份证对照表' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('delegates automatic-to-manual conversion and cancelling a main account', async () => {
    const h = fixture(); let main = true; let mainSource: 'auto' | 'manual' | null = 'auto';
    h.api.profile = async () => profile(accountA, '1', { is_main: main, main_source: mainSource });
    h.actions.mutate = vi.fn(async mutation => { if (mutation.kind === 'main-set') { main = mutation.on; mainSource = main ? 'manual' : null; } });
    render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.click(screen.getByRole('button', { name: '改为手动' }));
    await waitFor(() => expect(h.actions.mutate).toHaveBeenCalledWith({ kind: 'main-set', account: accountA, on: true }, expect.any(AbortSignal)));
    await ready(); fireEvent.click(screen.getByRole('button', { name: '取消主账号' }));
    await waitFor(() => expect(h.actions.mutate).toHaveBeenLastCalledWith({ kind: 'main-set', account: accountA, on: false }, expect.any(AbortSignal)));
  });

  it('blocks duplicate unknown writes, reconciles read-only and reports a confirmed mismatch without replaying', async () => {
    const h = fixture(); h.actions.mutate = vi.fn(async () => { throw Object.assign(new Error('响应中断'), { code: 'write-unknown', operationId: 'op-identity-1' }); });
    h.actions.reconcile = vi.fn(async () => { throw Object.assign(new Error('未达到请求状态'), { code: 'write-mismatch' }); });
    render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '00000020000101000X' } });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await screen.findByText(/有 1 项写入结果尚未确认/);
    expect((screen.getByRole('button', { name: '保存' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '保存' })); expect(h.actions.mutate).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: '核对状态' }));
    await screen.findByText(/已核对：资料尚未达到请求状态/); await ready();
    expect(h.actions.reconcile).toHaveBeenCalledWith('op-identity-1', expect.any(AbortSignal));
    expect(h.actions.mutate).toHaveBeenCalledOnce();
    expect((screen.getByRole('button', { name: '保存' }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('retains identity input after a definite write failure and retries only on another user action', async () => {
    const h = fixture(); let attempt = 0;
    h.actions.mutate = vi.fn(async () => { if (++attempt === 1) throw new Error('合成写入已拒绝'); });
    render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '00000020000101000X' } });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await screen.findByText('合成写入已拒绝');
    expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('00000020000101000X');
    expect(h.actions.mutate).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(h.actions.mutate).toHaveBeenCalledTimes(2));
  });

  it('honors parent-retained unknown operations after reopening the page, including other accounts', async () => {
    const h = fixture(); render(<AccountWorkspace {...h.props} unresolvedOperations={[{ account: accountB, kind: 'photo-set', operationId: 'host-photo-unknown' }]} />); await ready();
    expect(screen.getByText(/有 1 项写入结果尚未确认/)).toBeTruthy();
    expect((screen.getByLabelText('当前案件') as HTMLSelectElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: '设为主账号' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '核对状态' }));
    await waitFor(() => expect(h.actions.reconcile).toHaveBeenCalledWith('host-photo-unknown', expect.any(AbortSignal)));
    expect(h.actions.mutate).not.toHaveBeenCalled();
  });

  it('rejects oversized or unsupported images and writes a photo only after image load and crop confirmation', async () => {
    const h = fixture(), upload = deferred<void>(); h.actions.mutate = vi.fn(() => upload.promise);
    render(<AccountWorkspace {...h.props} />); await ready();
    const choose = screen.getByLabelText('选择账户照片');
    fireEvent.change(choose, { target: { files: [new File([new Uint8Array(8 * 1024 * 1024 + 1)], 'large.png', { type: 'image/png' })] } });
    expect(screen.getByText('照片不能超过 8 MB。')).toBeTruthy();
    fireEvent.change(choose, { target: { files: [new File(['synthetic'], 'bad.gif', { type: 'image/gif' })] } });
    expect(screen.getByText(/请选择 JPG、JPEG/)).toBeTruthy();
    const file = new File(['synthetic-pixels'], 'synthetic.jpeg', { type: 'image/jpeg' });
    fireEvent.change(choose, { target: { files: [file] } });
    expect(h.actions.mutate).not.toHaveBeenCalled();
    expect((screen.getByRole('button', { name: '确认裁剪并上传' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.load(screen.getByAltText('照片裁剪预览'));
    fireEvent.change(screen.getByLabelText('裁剪水平位置'), { target: { value: '35' } });
    fireEvent.change(screen.getByLabelText('裁剪半径'), { target: { value: '28' } });
    fireEvent.click(screen.getByRole('button', { name: '确认裁剪并上传' }));
    await waitFor(() => expect(h.actions.mutate).toHaveBeenCalledWith({ kind: 'photo-set', account: accountA, file, crop: { cx: 0.35, cy: 0.5, r: 0.28 } }, expect.any(AbortSignal)));
    expect(within(screen.getByRole('dialog', { name: '裁剪并上传账户照片' })).getByRole('status').textContent).toBe('正在上传账户照片…');
    expect(screen.getByRole('button', { name: '确认裁剪并上传' }).getAttribute('aria-busy')).toBe('true');
    await act(async () => upload.resolve());
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:synthetic-1'));
  });

  it('recrops and removes an existing photo through callbacks and refreshes same-second photo URLs', async () => {
    const h = fixture(); let hasPhoto = true;
    h.api.profile = async () => profile(accountA, '1', { photo: hasPhoto ? { updated_at: '2026-01-01 10:00:00', crop_cx: 0.45, crop_cy: 0.55, crop_r: 0.3 } : null });
    h.actions.mutate = vi.fn(async mutation => { if (mutation.kind === 'photo-clear') hasPhoto = false; });
    render(<AccountWorkspace {...h.props} />); await ready();
    const before = screen.getByAltText(`${accountA} 账户照片`).getAttribute('src');
    fireEvent.click(screen.getByRole('button', { name: '重新裁剪' })); fireEvent.load(screen.getByAltText('照片裁剪预览'));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: '确认保存裁剪' })); });
    await waitFor(() => expect(h.actions.mutate).toHaveBeenCalledWith({ kind: 'photo-crop', account: accountA, crop: { cx: 0.45, cy: 0.55, r: 0.3 } }, expect.any(AbortSignal)));
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: '重新裁剪账户照片' })).toBeNull();
      expect(screen.getByAltText(`${accountA} 账户照片`).getAttribute('src')).not.toBe(before);
      expect((screen.getByRole('button', { name: '移除照片' }) as HTMLButtonElement).disabled).toBe(false);
    });
    fireEvent.click(screen.getByRole('button', { name: '移除照片' })); expect(h.actions.mutate).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '移除' }));
    await waitFor(() => expect(h.actions.mutate).toHaveBeenLastCalledWith({ kind: 'photo-clear', account: accountA }, expect.any(AbortSignal)));
  });

  it('releases selected photo bytes and object URLs when the case is switched', async () => {
    const h = fixture(); const { rerender } = render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.change(screen.getByLabelText('选择账户照片'), { target: { files: [new File(['synthetic'], 'synthetic.webp', { type: 'image/webp' })] } });
    expect(screen.getByRole('dialog')).toBeTruthy();
    rerender(<AccountWorkspace {...h.props} context={{ caseId: '2', name: cases[1].name, generation: 2 }} />); await ready();
    expect(screen.queryByRole('dialog')).toBeNull(); expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:synthetic-1'); expect(h.actions.mutate).not.toHaveBeenCalled();
  });

  it('closes top-layer photo previews when inactive while retaining identity drafts and unresolved operations', async () => {
    const h = fixture(); const { rerender } = render(<AccountWorkspace {...h.props} />); await ready();
    fireEvent.change(screen.getByLabelText('身份证号'), { target: { value: '00000020000101000X' } });
    fireEvent.change(screen.getByLabelText('选择账户照片'), { target: { files: [new File(['synthetic'], 'synthetic.png', { type: 'image/png' })] } });
    expect(screen.getByRole('dialog', { name: '裁剪并上传账户照片' })).toBeTruthy();
    const unresolved = [{ operationId: 'retained-main-write', account: accountB, kind: 'main-set' as const }];
    rerender(<AccountWorkspace {...h.props} active={false} unresolvedOperations={unresolved} />);
    expect(screen.queryByRole('dialog')).toBeNull(); expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:synthetic-1');
    rerender(<AccountWorkspace {...h.props} active unresolvedOperations={unresolved} />); await ready();
    expect((screen.getByLabelText('身份证号') as HTMLInputElement).value).toBe('00000020000101000X');
    expect((screen.getByLabelText('身份证号') as HTMLInputElement).disabled).toBe(true);
    expect(screen.getByText(/有 1 项写入结果尚未确认/)).toBeTruthy();
    expect(h.actions.mutate).not.toHaveBeenCalled();
  });

  it('aborts hidden-page reads and ignores their late replies before reading fresh data on reactivation', async () => {
    const h = fixture(); const old = deferred<AccountProfile>(); let firstSignal: AbortSignal | undefined;
    h.api.profile = vi.fn((_caseId, _account, signal) => { firstSignal = signal; return old.promise; });
    const { rerender } = render(<AccountWorkspace {...h.props} />);
    await waitFor(() => expect(h.api.profile).toHaveBeenCalledOnce());
    rerender(<AccountWorkspace {...h.props} active={false} />);
    expect(firstSignal?.aborted).toBe(true);
    await act(async () => old.resolve(profile(accountA, '1', { name: '隐藏后过期资料' })));
    expect(within(details()).queryByText('隐藏后过期资料')).toBeNull();
    h.api.profile = vi.fn(async () => profile(accountA, '1', { name: '重新读取的最新资料' }));
    rerender(<AccountWorkspace {...h.props} active />); await ready();
    expect(within(details()).getByText('重新读取的最新资料')).toBeTruthy();
    expect(within(details()).queryByText('隐藏后过期资料')).toBeNull();
  });

  it('releases a photo preview on unknown writes and prevents a second photo submission before reconciliation', async () => {
    const h = fixture(); h.actions.mutate = vi.fn(async () => { throw Object.assign(new Error('合成上传回执中断'), { code: 'write-unknown', operationId: 'photo-uncertain' }); });
    render(<AccountWorkspace {...h.props} />); await ready();
    const choose = screen.getByLabelText('选择账户照片'); choose.focus();
    fireEvent.change(choose, { target: { files: [new File(['synthetic'], 'synthetic.bmp', { type: 'image/bmp' })] } });
    fireEvent.load(screen.getByAltText('照片裁剪预览'));
    fireEvent.click(screen.getByRole('button', { name: '确认裁剪并上传' }));
    await screen.findByText(/有 1 项写入结果尚未确认/);
    // The receipt can render before preview removal and passive URL/focus cleanup.
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull(); expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:synthetic-1');
      expect((screen.getByLabelText('选择账户照片') as HTMLInputElement).disabled).toBe(true);
      expect(document.activeElement).toBe(screen.getByRole('button', { name: '下载模板' }));
    });
    expect(h.actions.mutate).toHaveBeenCalledOnce();
  });

  it('ignores old profile replies after A–B–A case changes and supports StrictMode effect replay', async () => {
    const h = fixture(); const old = deferred<AccountProfile>(); let calls = 0;
    h.api.profile = vi.fn(async (caseId, account) => { if (caseId === '1' && ++calls === 1) return old.promise; return profile(account, caseId, { name: '最新合成主体' }); });
    const { rerender } = render(<AccountWorkspace {...h.props} />);
    await waitFor(() => expect(h.api.profile).toHaveBeenCalledOnce());
    rerender(<AccountWorkspace {...h.props} context={{ caseId: '2', name: cases[1].name, generation: 2 }} />); await ready();
    rerender(<AccountWorkspace {...h.props} context={{ ...context, generation: 3 }} />); await ready();
    await act(async () => old.resolve(profile(accountA, '1', { name: '过期合成主体' })));
    expect(within(details()).queryByText('过期合成主体')).toBeNull(); expect(within(details()).getByText('最新合成主体')).toBeTruthy();
  });

  it('does not show stale profile facts on errors and retries a failed profile read', async () => {
    const h = fixture(); let failed = true;
    h.api.profile = vi.fn(async (caseId, account) => { if (failed) throw new Error('合成账户资料读取失败'); return profile(account, caseId); });
    render(<StrictMode><AccountWorkspace {...h.props} /></StrictMode>);
    await screen.findByText('合成账户资料读取失败');
    expect(within(details()).queryByText('9,999,999,999,999,999.99')).toBeNull();
    failed = false; fireEvent.click(screen.getByRole('button', { name: '重新加载资料' })); await ready();
    expect(within(details()).getByText('9,999,999,999,999,999.99')).toBeTruthy();
  });

  it('rejects foreign-case list and profile responses', async () => {
    const h = fixture(); h.api.profile = async () => profile(accountA, '2');
    render(<AccountWorkspace {...h.props} />);
    expect(await screen.findByText(/账户资料与当前案件或账号不一致/)).toBeTruthy();
    expect(screen.queryByLabelText('身份证号')).toBeNull();
  });

  it('rejects a foreign-case list before it can select or read an account', async () => {
    const h = fixture(); h.api.list = async (_caseId, query) => ({ case_id: '2', source: query.source, total: 1, page: 1, page_size: 30, items: [row()] });
    render(<AccountWorkspace {...h.props} />);
    expect(await screen.findByText(/账户列表与当前案件不一致/)).toBeTruthy();
    expect(h.api.profile).not.toHaveBeenCalled(); expect(screen.queryByRole('button', { name: `选择账户 ${accountA}` })).toBeNull();
  });
  it('draws the list first, then fills counts, totals and period from the activity read without adding them up', async () => {
    const h = fixture(), detail = deferred<Awaited<ReturnType<AccountRegistryApi['list']>>>();
    const activity = vi.fn<NonNullable<AccountRegistryApi['activity']>>(() => detail.promise); h.api.activity = activity;
    render(<AccountWorkspace {...h.props} />); await ready();
    expect(screen.queryByRole('columnheader', { name: '笔数' })).toBeNull();
    expect(activity).toHaveBeenCalledWith('1', { source: 'flows', q: '', page: 1, pageSize: 30 }, expect.any(AbortSignal));
    const plain = await h.api.list('1', { source: 'flows', q: '', page: 1, pageSize: 30 }, new AbortController().signal);
    await act(async () => detail.resolve({ ...plain, items: plain.items.map((item, index) => ({ ...item, cnt: index + 2, in_cnt: 1, out_cnt: index + 1,
      in_totals: [{ currency: 'CNY', amount: '9999999999999999.99' }, { currency: 'USD', amount: null }], out_totals: [], tmin: '2026-01-01 10:00:00', tmax: '2026-01-02 10:00:00', banks: ['合成银行'] })) }));
    expect(screen.getByRole('columnheader', { name: '笔数' })).toBeTruthy(); expect(screen.getByRole('columnheader', { name: '开户行' })).toBeTruthy();
    const row = screen.getByRole('button', { name: '选择账户 ' + accountA }).closest('tr')!;
    expect(row.textContent).toContain('9,999,999,999,999,999.99'); expect(row.textContent).toContain('2026-01-01');
    expect(row.textContent).not.toMatch(/0\.00|NaN/);
  });

  it('leads with what is certain of each account and sets what is open beside it', async () => {
    const split = (cnt: number, amount: string, open: number, waiting: string) => ({ state: 'settled' as const, confirmed: { cnt, amount_totals: [{ currency: 'CNY', amount }] },
      open: { cnt: open, amount_totals: open ? [{ currency: 'CNY', amount: waiting, count: open }] : [] } });
    const figures = { cnt: 7, in_cnt: 3, out_cnt: 4, in_totals: [{ currency: 'CNY', amount: '300.00' }], out_totals: [{ currency: 'CNY', amount: '400.00' }], tmin: null, tmax: null, questions_elsewhere: 2,
      certainty: split(6, '600.00', 1, '100.00'), in_certainty: split(2, '200.00', 1, '100.00'), out_certainty: split(4, '400.00', 0, '') };
    const h = fixture(); h.api.profile = async () => profile(accountA, '1', figures);
    h.api.activity = vi.fn(async (caseId, query) => ({ case_id: caseId, source: query.source, total: 2, page: query.page, page_size: query.pageSize, items: [row(accountA, figures),
      row(accountB, { ...figures, questions_elsewhere: 0, ...Object.fromEntries(['certainty', 'in_certainty', 'out_certainty'].map(key => [key, { state: 'pending', confirmed: null, open: null }])) })] }));
    render(<AccountWorkspace {...h.props} />); await ready();
    const cells = (account: string) => [...screen.getByRole('button', { name: '选择账户 ' + account }).closest('tr')!.querySelectorAll('.aw-number')].map(cell => cell.textContent!.replace(/\s+/g, ' '));
    await waitFor(() => expect(cells(accountA)).toEqual(['6待认定 1 笔2 笔可能与其他账户的同一笔，待认定', '200.00 CNY待认定 1 笔 100.00 CNY', '400.00 CNY']));
    expect(cells(accountB)).toEqual(['7待重新核对', '300.00 CNY待重新核对', '400.00 CNY待重新核对']);
    expect(within(details()).getByText('交易笔数').nextElementSibling?.textContent).toBe('6待认定 1 笔');
    expect(within(details()).getByText('收入笔数').nextElementSibling?.textContent).toBe('2');
    expect(within(within(details()).getByRole('table', { name: '收支合计' })).getAllByRole('cell').map(cell => cell.textContent)).toEqual(['200.00 CNY待认定 1 笔 100.00 CNY', '400.00 CNY']);
    expect(within(details()).getByText('2 笔可能与其他账户的同一笔，待认定')).toBeTruthy();
  });

  it('reads the accounts again by itself once the books are compared, and asks no more', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const h = fixture(), all = (certainty: object) => Object.fromEntries(['certainty', 'in_certainty', 'out_certainty'].map(key => [key, certainty]));
      let figures: object = all({ state: 'pending', confirmed: null, open: null });
      const counted = { cnt: 7, in_cnt: 3, out_cnt: 4, in_totals: [{ currency: 'CNY', amount: '300.00' }], out_totals: [{ currency: 'CNY', amount: '400.00' }], tmin: null, tmax: null };
      h.api.profile = async () => profile(accountA, '1', { ...counted, ...figures });
      h.api.activity = vi.fn(async (caseId, query) => ({ case_id: caseId, source: query.source, total: 2, page: query.page, page_size: query.pageSize,
        items: [row(accountA, { ...counted, ...figures }), row(accountB, { ...counted, ...figures })] }));
      const view = render(<AccountWorkspace {...h.props} />); await ready();
      await waitFor(() => expect(screen.getAllByText('待重新核对').length).toBeGreaterThan(6));
      figures = all({ state: 'settled', confirmed: { cnt: 7, amount_totals: counted.in_totals }, open: { cnt: 0, amount_totals: [] } });
      await vi.advanceTimersByTimeAsync(2100);
      await waitFor(() => expect(screen.queryByText('待重新核对')).toBeNull());
      await ready();
      const calls = vi.mocked(h.api.activity!).mock.calls.length;
      await vi.advanceTimersByTimeAsync(60000);
      expect(h.api.activity).toHaveBeenCalledTimes(calls);
      view.unmount();
    } finally { vi.useRealTimers(); }
  });

  it('orders the list by the service, one currency for amounts, and falls back when the service refuses the order', async () => {
    const h = fixture();
    const totals = [{ currency: 'CNY', amount: '1.00' }, { currency: '', amount: '2.00' }];
    let shown = totals;
    h.api.activity = vi.fn(async (caseId, query) => ({ case_id: caseId, source: query.source, total: 2, page: query.page, page_size: query.pageSize, items: [row(accountA, { cnt: 0, in_totals: shown, out_totals: [] }), row(accountB, { cnt: 3, in_totals: [], out_totals: shown })] }));
    render(<AccountWorkspace {...h.props} />); await ready();
    const header = (name: string) => screen.getByRole('columnheader', { name });
    await waitFor(() => expect(within(header('笔数')).getByRole('button')).toBeTruthy());
    fireEvent.click(within(header('笔数')).getByRole('button')); await ready();
    expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'flows', q: '', page: 1, pageSize: 30, sort: 'count', order: 'desc' }, expect.any(AbortSignal));
    await waitFor(() => expect(header('笔数').getAttribute('aria-sort')).toBe('descending'));
    fireEvent.click(within(header('笔数')).getByRole('button')); await ready();
    expect(h.api.list).toHaveBeenLastCalledWith('1', expect.objectContaining({ sort: 'count', order: 'asc' }), expect.any(AbortSignal));
    await waitFor(() => expect(within(header('收入')).getByRole('button')).toBeTruthy());
    fireEvent.click(within(header('收入')).getByRole('button')); await ready();
    expect(h.api.list).toHaveBeenLastCalledWith('1', expect.objectContaining({ sort: 'in_amount', order: 'desc', currency: 'CNY' }), expect.any(AbortSignal));
    const currency = await screen.findByRole('combobox', { name: '排序币种' });
    fireEvent.change(currency, { target: { value: '__none__' } }); await ready();
    expect(h.api.list).toHaveBeenLastCalledWith('1', expect.objectContaining({ sort: 'in_amount', currency: '__none__' }), expect.any(AbortSignal));
    // The search and its reset keep the order; a page that shows one currency still names it, and earlier ones stay choices.
    shown = [{ currency: 'CNY', amount: '1.00' }];
    fireEvent.change(screen.getByLabelText('搜索户名或账号'), { target: { value: '合成' } });
    fireEvent.click(screen.getByRole('button', { name: '查询账户' })); await ready();
    expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'flows', q: '合成', page: 1, pageSize: 30, sort: 'in_amount', order: 'desc', currency: '__none__' }, expect.any(AbortSignal));
    await waitFor(() => expect(within(header('账号')).getByRole('button')).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: '重置' })); await ready();
    expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'flows', q: '', page: 1, pageSize: 30, sort: 'in_amount', order: 'desc', currency: '__none__' }, expect.any(AbortSignal));
    await waitFor(() => expect(within(header('账号')).getByRole('button')).toBeTruthy());
    fireEvent.click(within(header('账号')).getByRole('button')); await ready();
    expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'flows', q: '', page: 1, pageSize: 30, sort: 'account', order: 'asc' }, expect.any(AbortSignal));
    await waitFor(() => expect(within(header('支出')).getByRole('button')).toBeTruthy());
    fireEvent.click(within(header('支出')).getByRole('button')); await ready();
    expect(h.api.list).toHaveBeenLastCalledWith('1', expect.objectContaining({ sort: 'out_amount', order: 'desc', currency: 'CNY' }), expect.any(AbortSignal));
    expect([...(await screen.findByRole('combobox', { name: '排序币种' }) as HTMLSelectElement).options].map(option => option.value)).toEqual(['CNY', '__none__']);
    vi.mocked(h.api.list).mockImplementationOnce(async () => { throw new Error('本案有多个币种，按金额排序须指定币种'); });
    await waitFor(() => expect(within(header('收入')).getByRole('button')).toBeTruthy());
    fireEvent.click(within(header('收入')).getByRole('button')); await ready();
    expect((await screen.findByRole('alert')).textContent).toContain('按金额排序须指定币种');
    await waitFor(() => expect(h.api.list).toHaveBeenLastCalledWith('1', { source: 'flows', q: '', page: 1, pageSize: 30 }, expect.any(AbortSignal)));
    await waitFor(() => expect(screen.getAllByRole('button', { name: /^选择账户 / })).toHaveLength(2));
  });

  it('keeps the counted rows whole while the same page is read in another order, then shows the new rows with their own totals', async () => {
    const h = fixture();
    const counted = (first: string, second: string, cnt: [number, number]) => ({ case_id: '1', source: 'flows' as const, total: 2, page: 1, page_size: 30,
      items: [row(first, { cnt: cnt[0], in_totals: [{ currency: 'CNY', amount: `${cnt[0]}.00` }], out_totals: [] }), row(second, { cnt: cnt[1], in_totals: [{ currency: 'CNY', amount: `${cnt[1]}.00` }], out_totals: [] })] });
    const plainOf = (page: ReturnType<typeof counted>) => ({ ...page, items: page.items.map(item => row(item.account)) });
    let next = counted(accountA, accountB, [1, 7]);
    const later = deferred<AccountPage>();
    let hold = false;
    h.api.list = vi.fn(async () => plainOf(next));
    h.api.activity = vi.fn(() => hold ? later.promise : Promise.resolve(next));
    render(<AccountWorkspace {...h.props} />); await ready();
    const lines = () => within(screen.getByRole('tabpanel')).getAllByRole('row').slice(1);
    const cells = () => lines().map(line => within(line).getAllByRole('cell').slice(0, 4).map(cell => cell.textContent).join('|'));
    await waitFor(() => expect(cells()).toEqual([`合成同名主体|${accountA}|1|1.00 CNY`, `合成同名主体|${accountB}|7|7.00 CNY`]));
    next = counted(accountB, accountA, [7, 1]); hold = true;
    fireEvent.click(within(screen.getByRole('columnheader', { name: '笔数' })).getByRole('button')); await ready();
    expect(h.api.list).toHaveBeenLastCalledWith('1', expect.objectContaining({ sort: 'count', order: 'desc' }), expect.any(AbortSignal));
    // The plain list has answered, the counts have not: nothing empties, and no row carries another row's numbers.
    expect(cells()).toEqual([`合成同名主体|${accountA}|1|1.00 CNY`, `合成同名主体|${accountB}|7|7.00 CNY`]);
    expect(screen.queryByText('正在加载当前案件账户…')).toBeNull();
    expect(screen.getByRole('tabpanel').getAttribute('aria-busy')).toBe('true');
    await act(async () => { later.resolve(next); });
    await waitFor(() => expect(cells()).toEqual([`合成同名主体|${accountB}|7|7.00 CNY`, `合成同名主体|${accountA}|1|1.00 CNY`]));
    expect(screen.getByRole('tabpanel').getAttribute('aria-busy')).toBe('false');
    // Counts that never come leave the new rows without them rather than the old rows for good.
    next = counted(accountA, accountB, [1, 7]); hold = false;
    h.api.activity = vi.fn(async () => { throw new Error('合成读取失败'); });
    fireEvent.click(within(screen.getByRole('columnheader', { name: '笔数' })).getByRole('button')); await ready();
    await waitFor(() => expect(lines().map(line => within(line).getAllByRole('cell')[1].textContent)).toEqual([accountA, accountB]));
    await waitFor(() => expect(screen.queryByRole('columnheader', { name: '笔数' })).toBeNull());
  });

  it('withdraws the counted rows at once when the data changes, never leaving totals of withdrawn records on screen', async () => {
    const h = fixture();
    const before = { case_id: '1', source: 'flows' as const, total: 2, page: 1, page_size: 30,
      items: [row(accountA, { cnt: 9, in_totals: [{ currency: 'CNY', amount: '9.00' }], out_totals: [] }), row(accountB, { cnt: 7, in_totals: [{ currency: 'CNY', amount: '7.00' }], out_totals: [] })] };
    const after = { ...before, total: 1, items: [row(accountB)] };
    const later = deferred<AccountPage>();
    let changed = false;
    h.api.list = vi.fn(async () => changed ? after : { ...before, items: before.items.map(item => row(item.account)) });
    h.api.activity = vi.fn(() => changed ? later.promise : Promise.resolve(before));
    const view = render(<AccountWorkspace {...h.props} />); await ready();
    const cells = () => within(screen.getByRole('tabpanel')).getAllByRole('row').slice(1).map(line => within(line).getAllByRole('cell').slice(1, 4).map(cell => cell.textContent).join('|'));
    await waitFor(() => expect(cells()).toEqual([`${accountA}|9|9.00 CNY`, `${accountB}|7|7.00 CNY`]));
    changed = true;
    view.rerender(<AccountWorkspace {...h.props} revision={h.props.revision + 1} />); await ready();
    expect(cells().join()).not.toMatch(/9\.00|7\.00/);
    expect(cells().map(line => line.split('|')[0])).toEqual([accountB]);
    await act(async () => { later.resolve({ ...after, items: [row(accountB, { cnt: 2, in_totals: [{ currency: 'CNY', amount: '2.00' }], out_totals: [] })] }); });
    await waitFor(() => expect(cells()).toEqual([`${accountB}|2|2.00 CNY`]));
  });

  it('keeps the drawn list when the activity read fails or answers for other rows', async () => {
    for (const answer of ['reject', 'other'] as const) {
      const h = fixture(); const plain = await h.api.list('1', { source: 'flows', q: '', page: 1, pageSize: 30 }, new AbortController().signal);
      h.api.activity = vi.fn(async () => { if (answer === 'reject') throw new Error('合成读取失败'); return { ...plain, items: plain.items.map(item => ({ ...item, account: item.account + '-X', cnt: 9 })) }; });
      const view = render(<AccountWorkspace {...h.props} />); await ready(); await act(async () => {});
      expect(screen.queryByRole('columnheader', { name: '笔数' })).toBeNull(); expect(screen.queryByRole('alert')).toBeNull();
      expect(screen.getAllByRole('button', { name: /^选择账户 / })).toHaveLength(plain.items.length); view.unmount();
    }
  });
});

describe('registry list and profile handoff', () => {
  it('keeps the identity draft on return and exposes one selection action per account', async () => {
    const h = fixture(); render(<AccountWorkspace {...h.props} />); await ready();
    const row = screen.getByRole('button', {name:'选择账户 ' + accountB});
    fireEvent.click(row.closest('tr')!.querySelector('td:nth-child(2)')!);
    await within(details()).findByText(accountB);
    expect(row.getAttribute('aria-controls')).toBe(details().id);
    expect(row.closest('tr')!.querySelectorAll('button')).toHaveLength(1);
    fireEvent.change(screen.getByLabelText('身份证号'), { target:{ value:'00000020000101000X' } });
    fireEvent.click(screen.getByRole('button', {name:'返回账户列表'}));
    expect(document.activeElement).toBe(row);
    expect(row.closest('tr')!.textContent).toContain(accountB);
    expect(row.closest('tr')!.textContent).toContain('有未提交修改');
    fireEvent.click(row);
    expect(screen.getByLabelText<HTMLInputElement>('身份证号').value).toBe('00000020000101000X');
    expect(h.actions.mutate).not.toHaveBeenCalled();
  });

  it('does not leave a previous profile editable while a new search is pending or rejected', async () => {
    const h = fixture(); render(<AccountWorkspace {...h.props} />); await ready();
    const pending = deferred<void>();
    h.api.list = vi.fn(async () => { await pending.promise; throw new Error('合成账户列表不可用'); });
    fireEvent.change(screen.getByLabelText('搜索户名或账号'), { target:{ value:'SYN-OTHER' } });
    fireEvent.click(screen.getByRole('button', {name:'查询账户'}));
    expect(screen.queryByLabelText('身份证号')).toBeNull();
    expect(screen.queryByRole('button', {name:'查看流水'})).toBeNull();
    await act(async () => pending.resolve());
    await screen.findByText('合成账户列表不可用');
    expect(screen.queryByRole('button', {name:'设为主账号'})).toBeNull();
    expect(h.actions.mutate).not.toHaveBeenCalled();
  });

  it('distinguishes missing income from a confirmed zero outgoing count', async () => {
    const h = fixture();
    h.api.profile = async () => profile(accountA, '1', {in_cnt:null,out_cnt:0,in_totals:[],out_totals:[],in_amt:null,out_amt:'0.00'});
    render(<AccountWorkspace {...h.props} />); await ready();
    expect(within(details()).getByText('收入笔数').nextElementSibling?.textContent).toBe('—');
    expect(within(details()).getByText('支出笔数').nextElementSibling?.textContent).toBe('0');
    expect(within(within(details()).getByRole('table', { name: '收支合计' })).getAllByRole('cell').map(cell => cell.textContent)).toEqual(['—', '0.00']);
  });
});
