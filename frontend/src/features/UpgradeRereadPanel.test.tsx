import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { RereadStatus } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { UpgradeRereadPanel } from './UpgradeRereadPanel';

const summary = {
  added: 1, removed: 0, changed: 1, total: 2, verdicts_to_confirm: 1, generation: 1, completed_at_utc: '2026-12-04T00:00:00Z',
  by_currency: [{ currency: 'CNY', added: 1, removed: 0, changed: 1, added_amount: '20.00', removed_amount: '0.00' }],
  rows: [
    { member_path: 'table.csv', source_row: 3, change: 'added' as const, before: null,
      after: { amount: '20.00', currency: 'CNY', payer_account: '000101', payee_account: '000303' } },
    { member_path: 'table.csv', source_row: 4, change: 'changed' as const,
      before: { amount: '100.00', currency: 'CNY', payer_account: '000101', payee_account: '000404' },
      after: { amount: '100.10', currency: 'CNY', payer_account: '000101', payee_account: '000404' } }],
  skipped_sources: [],
};
const status = (overrides: Partial<RereadStatus> = {}): RereadStatus => ({
  case_id: '7', generation: 1, state: 'current', progress: null, summary,
  message: '本次升级改了 2 笔：新增 1，移除 0，金额变化 1；其中 1 笔原有认定需重新确认。',
  revert_available: true, revert_blocked: null, needs_review: [], ...overrides });
const client = (methods: Partial<FundsCaseClientV1>) => methods as FundsCaseClientV1;

describe('the case revision an upgrade re-read wrote', () => {
  it('says what changed, row by row with exact amounts, and reverts after a confirmation', async () => {
    let current = status();
    const revertReread = vi.fn(async () => (current = status({ state: 'reverted', revert_available: false })));
    const changed = vi.fn();
    render(<UpgradeRereadPanel client={client({ reread: async () => current, revertReread })} caseId="7"
      scopeSignal={new AbortController().signal} onChanged={changed} />);
    expect(await screen.findByText(/本次升级改了 2 笔/)).toBeTruthy();
    expect(screen.getByText('CNY：新增 1 笔（20.00），移除 0 笔（0.00），金额变化 1 笔')).toBeTruthy();
    expect(screen.getByText(/table\.csv 第 4 行 · 金额变化 · 100\.00 CNY 000101→000404 → 100\.10 CNY 000101→000404/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '退回上一修订' }));
    expect(revertReread).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '确认退回' }));
    await waitFor(() => expect(revertReread).toHaveBeenCalledOnce());
    expect(await screen.findByText(/已退回升级前的修订/)).toBeTruthy();
    expect(screen.getByRole('button', { name: '重新应用升级' })).toBeTruthy();
    expect(changed).toHaveBeenCalled();
  });

  it('explains a refused revert, lists originals left for review, and shows progress while running', async () => {
    const blocked = '升级后这个案件又有新的导入或认定，不能一键退回';
    const { unmount } = render(<UpgradeRereadPanel client={client({ reread: async () => status({ revert_available: false, revert_blocked: blocked,
      needs_review: [{ source_id: 'a'.repeat(32), filename: '合成 手动映射.csv', reason: 'reread_needs_review' }] }) })} caseId="7"
      scopeSignal={new AbortController().signal} />);
    expect(await screen.findByText(blocked)).toBeTruthy();
    expect(screen.queryByRole('button', { name: '退回上一修订' })).toBeNull();
    expect(screen.getByText('合成 手动映射.csv')).toBeTruthy();
    unmount();
    let calls = 0;
    const reread = vi.fn(async () => ++calls < 2 ? status({ state: 'running', summary: null, message: null, progress: { done: 1, total: 3 } }) : status());
    render(<UpgradeRereadPanel client={client({ reread })} caseId="7" scopeSignal={new AbortController().signal} interval={0} />);
    expect(await screen.findByText('正在按新版本重读本案保存的原文件（1/3）…')).toBeTruthy();
    expect(await screen.findByText(/本次升级改了 2 笔/)).toBeTruthy();
  });

  it('shows nothing without a re-read, for another case, or when the host offers none', async () => {
    const { container, unmount } = render(<UpgradeRereadPanel client={client({ reread: async () => status({ state: 'none', summary: null, message: null }) })}
      caseId="7" scopeSignal={new AbortController().signal} />);
    await waitFor(() => expect(container.textContent).toBe(''));
    unmount();
    render(<UpgradeRereadPanel client={client({ reread: async () => status({ case_id: '8' }) })} caseId="7" scopeSignal={new AbortController().signal} />);
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.queryByText(/本次升级改了/)).toBeNull();
    const bare = render(<UpgradeRereadPanel client={client({})} caseId="7" scopeSignal={new AbortController().signal} />);
    expect(bare.container.textContent).toBe('');
  });
});
