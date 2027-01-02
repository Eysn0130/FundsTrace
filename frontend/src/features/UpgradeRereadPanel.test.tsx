import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { RereadStatus } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { UpgradeRereadPanel } from './UpgradeRereadPanel';

const summary = {
  added: 1, removed: 0, changed: 1, display: 1, other: 0, sources: 0, total: 2, verdicts_to_confirm: 1, generation: 1, completed_at_utc: '2026-12-04T00:00:00Z',
  by_currency: [{ currency: 'CNY', added: 1, removed: 0, changed: 1, added_amount: '20.00', removed_amount: '0.00' }],
  rows: [
    { filename: 'statement.csv', member_path: 'table.csv', original: 'a1b2c3d4e5f6', source_row: 3, change: 'added' as const, before: null,
      after: { amount: '20.00', currency: 'CNY', payer_account: '000101', payee_account: '000303', trade_time: '2026-01-01 00:00:00', balance: null } },
    { filename: 'statement.csv', member_path: 'table.csv', original: 'a1b2c3d4e5f6', source_row: 4, change: 'changed' as const,
      before: { amount: '100.00', currency: 'CNY', payer_account: '000101', payee_account: '000404', trade_time: null, balance: null },
      after: { amount: '100.10', currency: 'CNY', payer_account: '000101', payee_account: '000404', trade_time: null, balance: null } },
    { filename: 'statement.csv', member_path: 'table.csv', original: 'a1b2c3d4e5f6', source_row: 5, change: 'display' as const,
      before: null, after: null }],
  skipped_sources: [],
};
const status = (overrides: Partial<RereadStatus> = {}): RereadStatus => ({
  case_id: '7', generation: 1, state: 'current', progress: null, summary,
  message: '本次升级改了 2 笔：新增 1，移除 0，金额变化 1；其中 1 笔原有认定需重新确认。',
  revert_available: true, revert_revision: 'a'.repeat(32), revert_blocked: null, needs_review: [], ...overrides });
const client = (methods: Partial<FundsCaseClientV1>) => methods as FundsCaseClientV1;

describe('the case revision an upgrade re-read wrote', () => {
  it('says what changed, row by row with exact amounts, and reverts after a confirmation', async () => {
    let current = status();
    const revertReread = vi.fn(async () => (current = status({ state: 'reverted', revert_available: false })));
    const changed = vi.fn();
    render(<UpgradeRereadPanel client={client({ reread: async () => current, revertReread })} caseId="7"
      scopeSignal={new AbortController().signal} onChanged={changed} />);
    expect(await screen.findByText(/本次升级改了 2 笔/)).toBeTruthy();
    expect(screen.getByText('CNY（按不同流水计）：新增 1 笔（20.00），移除 0 笔（0.00），内容变化 1 笔')).toBeTruthy();
    // A name or summary read anew is shown apart, without facts it does not change.
    expect(screen.getByText('statement.csv · table.csv 第 5 行 · 显示信息变化')).toBeTruthy();
    expect(screen.getByText(/000101→000303 2026-01-01$/)).toBeTruthy();  // a day, no 00:00:00
    expect(screen.getByText(/statement\.csv · table\.csv 第 4 行 · 内容变化 · 100\.00 CNY 000101→000404 → 100\.10 CNY 000101→000404/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '退回上一修订' }));
    expect(revertReread).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '确认退回' }));
    await waitFor(() => expect(revertReread).toHaveBeenCalledOnce());
    expect(revertReread).toHaveBeenCalledWith('a'.repeat(32), expect.any(AbortSignal));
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
    expect(screen.getByText('合成 手动映射.csv · 新版本读法需要重新预览确认映射')).toBeTruthy();
    unmount();
    let calls = 0;
    const reread = vi.fn(async () => ++calls < 2 ? status({ state: 'running', summary: null, message: null, progress: { done: 1, total: 3 } }) : status());
    const finished = vi.fn();
    render(<UpgradeRereadPanel client={client({ reread })} caseId="7" scopeSignal={new AbortController().signal} interval={0}
      onChanged={finished} />);
    expect(await screen.findByText('正在按新版本重读本案保存的原文件（1/3）…')).toBeTruthy();
    expect(await screen.findByText(/本次升级改了 2 笔/)).toBeTruthy();
    expect(finished).toHaveBeenCalledOnce();  // the records list reloads the receipts the re-read wrote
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

describe('a read of originals that came back', () => {
  it('drops an obsolete confirmation without carrying it over to the new write', async () => {
    let settle!: (s: RereadStatus) => void;
    const delayed = new Promise<RereadStatus>(resolve => { settle = resolve; });
    const read = vi.fn().mockResolvedValueOnce(status({ restoring: true })).mockReturnValueOnce(delayed);
    const revert = vi.fn().mockResolvedValue(status({ state: 'reverted', revert_available: false }));
    render(<UpgradeRereadPanel client={client({ reread: read, revertReread: revert })} caseId="7"
      scopeSignal={new AbortController().signal} interval={0} />);
    fireEvent.click(await screen.findByRole('button', { name: '退回上一修订' }));
    const stale = screen.getByRole('button', { name: '确认退回' });
    settle(status({ revert_revision: 'b'.repeat(32) }));
    await waitFor(() => expect(stale.isConnected).toBe(false));
    fireEvent.click(stale);
    expect(revert).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '退回上一修订' }));
    fireEvent.click(screen.getByRole('button', { name: '确认退回' }));
    await waitFor(() => expect(revert).toHaveBeenCalledExactlyOnceWith('b'.repeat(32), expect.any(AbortSignal)));
  });

  it('does not automatically retry a conflict against the next revision', async () => {
    const read = vi.fn().mockResolvedValueOnce(status()).mockResolvedValueOnce(status({ revert_revision: 'c'.repeat(32) }));
    const revert = vi.fn().mockRejectedValue(new Error('重读修订已变化'));
    render(<UpgradeRereadPanel client={client({ reread: read, revertReread: revert })} caseId="7"
      scopeSignal={new AbortController().signal} />);
    fireEvent.click(await screen.findByRole('button', { name: '退回上一修订' }));
    fireEvent.click(screen.getByRole('button', { name: '确认退回' }));
    expect((await screen.findByRole('alert')).textContent).toContain('重读修订已变化');
    expect(read).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: '重新读取重读状态' }));
    await screen.findByRole('button', { name: '退回上一修订' });
    expect(screen.queryByRole('button', { name: '确认退回' })).toBeNull();
    expect(revert).toHaveBeenCalledExactlyOnceWith('a'.repeat(32), expect.any(AbortSignal));
  });

  it('does not submit an unbound request from an older status response', async () => {
    const revert = vi.fn();
    render(<UpgradeRereadPanel client={client({ reread: async () => status({ revert_revision: null }),
      revertReread: revert })} caseId="7" scopeSignal={new AbortController().signal} />);
    expect(await screen.findByText(/缺少退回所需的修订信息/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: '退回上一修订' })).toBeNull();
    expect(revert).not.toHaveBeenCalled();
  });

  it('keeps the revert while it runs and refreshes the records when it ends', async () => {
    let calls = 0;
    const reread = vi.fn(async () => ++calls < 2 ? status({ restoring: true }) : status({
      message: '本次升级改了 3 笔流水（按不同流水计）：新增 2，移除 0，内容变化 1（含恢复原件后的补读）。' }));
    const finished = vi.fn();
    render(<UpgradeRereadPanel client={client({ reread, revertReread: vi.fn() })} caseId="7" scopeSignal={new AbortController().signal}
      interval={0} onChanged={finished} />);
    expect(await screen.findByText(/正在按新版本补读恢复的原件/)).toBeTruthy();
    expect(screen.getByRole('button', { name: '退回上一修订' })).toBeTruthy();
    expect(await screen.findByText(/含恢复原件后的补读/)).toBeTruthy();
    expect(finished).toHaveBeenCalledOnce();
  });
});

describe('a re-read that waits for the user', () => {
  it('offers an immediate re-read for a large case and says the package limit', async () => {
    let current = status({ state: 'deferred', summary: null, message: '案件较大，待案件包分片功能上线后再重读' });
    const applyReread = vi.fn(async () => (current = { ...status({ state: 'pending', summary: null, message: null }), queued: true }));
    render(<UpgradeRereadPanel client={client({ reread: async () => current, applyReread })} caseId="7" scopeSignal={new AbortController().signal} />);
    expect(await screen.findByText('案件较大，待案件包分片功能上线后再重读')).toBeTruthy();
    expect(screen.getByText(/^重读后暂时无法导出案件包：重读保留旧登记的原行记录/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '立即重读' }));
    expect(await screen.findByText('已排队：其他案件正在重读，完成后自动开始。')).toBeTruthy();
    // Said explicitly: the service refuses a large case's re-read without it.
    expect(applyReread).toHaveBeenCalledWith(expect.any(AbortSignal), { forceLarge: true });
  });

  it('lists what the write held and lets the user try again', async () => {
    render(<UpgradeRereadPanel client={client({ reread: async () => status({ state: 'review', summary: null,
      message: '写入时出现了预览时没有的待核行，本案没有写入任何新读法，请核对下列原件',
      needs_review: [{ source_id: 'a'.repeat(32), filename: '合成 账单.csv', reason: 'reread_held_at_write', rows: 2 }] }),
      applyReread: vi.fn() })} caseId="7" scopeSignal={new AbortController().signal} />);
    expect(await screen.findByText('合成 账单.csv · 写入时出现预览时没有的待核行（2 行）')).toBeTruthy();
    expect(screen.getByRole('button', { name: '重新尝试' })).toBeTruthy();
  });

  it.each([['failed', '重新尝试'], ['review', '重新尝试'], ['reverted', '重新应用升级']] as const)(
    'offers a large %s case an immediate re-read that says the package limit', async (state, ordinary) => {
      const applyReread = vi.fn(async () => status({ state: 'pending', summary: null, message: null }));
      render(<UpgradeRereadPanel client={client({ reread: async () => status({ state, summary: null, message: null, large: true,
        needs_review: state === 'review' ? [{ source_id: 'a'.repeat(32), filename: '合成 账单.csv', reason: 'reread_held_at_write', rows: 1 }] : [] }),
        applyReread })} caseId="7" scopeSignal={new AbortController().signal} />);
      fireEvent.click(await screen.findByRole('button', { name: '立即重读' }));
      expect(screen.queryByRole('button', { name: ordinary })).toBeNull();
      expect(screen.getByText(/^重读后暂时无法导出案件包：重读保留旧登记的原行记录/)).toBeTruthy();
      await waitFor(() => expect(applyReread).toHaveBeenCalledWith(expect.any(AbortSignal), { forceLarge: true }));
    });

  it('lists the files judged beside a withdrawn one, whether or not the case was re-read', async () => {
    const beside = [{ source_id: 'a'.repeat(32), filename: '合成 甲.csv', reason: 'judged_beside_withdrawn' },
      { source_id: 'b'.repeat(32), filename: '合成 乙.csv', reason: 'source_judged_beside_withdrawn' }];
    const reviewRereadSource = vi.fn(async () => { throw new Error('合成'); });
    const ports = { reviewRereadSource };
    const { container, unmount } = render(<UpgradeRereadPanel client={client({ ...ports, reread: async () => status({ state: 'none', summary: null, message: null,
      revert_available: false, needs_review: beside }) })} caseId="7" scopeSignal={new AbortController().signal} onReview={vi.fn()} />);
    expect(await screen.findByRole('region', { name: '待重新核对的文件' })).toBeTruthy();
    expect(screen.queryByRole('region', { name: '升级后重读' })).toBeNull();
    expect([...container.querySelectorAll('li')].map(node => node.textContent)).toEqual([
      '合成 甲.csv · 请重新预览后导入，或撤回后重新导入 重新预览', '合成 乙.csv · 保存的原件无法读取，请撤回后重新导入']);
    fireEvent.click(screen.getByRole('button', { name: '重新预览' }));
    await waitFor(() => expect(reviewRereadSource).toHaveBeenCalledWith('a'.repeat(32), expect.any(AbortSignal)));
    unmount();
    render(<UpgradeRereadPanel client={client({ reread: async () => status({ needs_review: beside }) })} caseId="7" scopeSignal={new AbortController().signal} />);
    expect(await screen.findByRole('region', { name: '待重新核对的文件' })).toBeTruthy();
    expect(screen.getByRole('region', { name: '升级后重读' })).toBeTruthy();
    expect(screen.queryByText(/没有自动重读/)).toBeNull();
  });

  it('lists the files an earlier case package brought without the cells of their rows, and no upgrade', async () => {
    const { container } = render(<UpgradeRereadPanel client={client({ reviewRereadSource: vi.fn(), reread: async () => status({ state: 'none', summary: null,
      message: null, revert_available: false, needs_review: [{ source_id: 'a'.repeat(32), filename: '合成 甲.csv', reason: 'source_restored_without_cells' }] }) })}
      caseId="7" scopeSignal={new AbortController().signal} onReview={vi.fn()} />);
    expect((await screen.findByRole('region', { name: '待重新核对的文件' })).textContent).toContain('没有各行账号与卡号的原格');
    expect([...container.querySelectorAll('li')].map(node => node.textContent)).toEqual(['合成 甲.csv · 请重新导入这份原件，已有流水不会重复计入']);
    expect(screen.queryByText(/曾与已撤回的文件/)).toBeNull();
    expect(screen.queryByRole('region', { name: '升级后重读' })).toBeNull();
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('finishes a review whose originals were all handled, saying what it reads again', async () => {
    const applyReread = vi.fn(async () => status({ state: 'none', summary: null, message: null }));
    const { container } = render(<UpgradeRereadPanel client={client({ reread: async () => status({ state: 'review', summary: null,
      message: '待核原件已处理完', needs_review: [], rereadable: 2 }), applyReread })} caseId="7" scopeSignal={new AbortController().signal} />);
    expect(await screen.findByText('待核原件已处理完')).toBeTruthy();
    expect(container.querySelector('ul')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '完成重读（将重读其余 2 份原件）' }));
    await waitFor(() => expect(applyReread).toHaveBeenCalledOnce());
  });

  it('says an original is back and who reads it again, after a revert', async () => {
    render(<UpgradeRereadPanel client={client({ reread: async () => status({ state: 'reverted', summary: null, message: null,
      needs_review: [{ source_id: 'a'.repeat(32), filename: '合成 放回.csv', reason: 'source_restored' }] }),
      reviewRereadSource: vi.fn(), imports: vi.fn(), applyReread: vi.fn() })} caseId="7" scopeSignal={new AbortController().signal}
      onReview={vi.fn()} />);
    expect(await screen.findByText('合成 放回.csv · 保存的原件已恢复可读，可点下方按钮按新版本重读')).toBeTruthy();
    expect(screen.queryByRole('button', { name: '重新预览' })).toBeNull();
    expect(screen.getByRole('button', { name: '重新应用升级' })).toBeTruthy();
  });

  it('lists an original it cannot read now without offering a preview of it', async () => {
    render(<UpgradeRereadPanel client={client({ reread: async () => status({ state: 'none', summary: null, message: null,
      needs_review: [{ source_id: 'a'.repeat(32), filename: '合成 移走.csv', reason: 'source_missing' }] }),
      reviewRereadSource: vi.fn(), imports: vi.fn() })} caseId="7" scopeSignal={new AbortController().signal} onReview={vi.fn()} />);
    expect(await screen.findByText(/^合成 移走\.csv · 保存的原件暂时读不到/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: '重新预览' })).toBeNull();
  });

  it('retries without overriding the large-case wait', async () => {
    const applyReread = vi.fn(async () => status({ state: 'pending', summary: null, message: null }));
    render(<UpgradeRereadPanel client={client({ reread: async () => status({ state: 'failed', summary: null,
      message: '按新版本重读没有完成，案件保持原样' }), applyReread })} caseId="7" scopeSignal={new AbortController().signal} />);
    fireEvent.click(await screen.findByRole('button', { name: '重新尝试' }));
    await waitFor(() => expect(applyReread).toHaveBeenCalledOnce());
    expect(applyReread.mock.calls[0]).toHaveLength(1);
  });
});

describe('an original left for review', () => {
  it('opens its new reading in the import dialog, read without its old registration', async () => {
    const session = { case_id: '7', import_id: 'b'.repeat(32), surface: 'v1', filename: '合成 手动映射.csv', mode: 'B', mapping: {},
      stage: 'ready', source_state: 'retained', created_at: '2026-01-01T00:00:00Z', expires_at: null, error_code: null, attempt: 0,
      source_available: true, recoverable: false, request: null, result: null } as const;
    const reviewRereadSource = vi.fn(async (_sourceId: string) => ({ import_id: session.import_id }) as never);
    const imports = vi.fn(async () => ({ case_id: '7', items: [session] }));
    const opened = vi.fn();
    render(<UpgradeRereadPanel client={client({ reread: async () => status({ state: 'none', summary: null, message: null,
      needs_review: [{ source_id: 'a'.repeat(32), filename: '合成 手动映射.csv', reason: 'reread_needs_review' }] }),
      reviewRereadSource, imports })} caseId="7" scopeSignal={new AbortController().signal} onReview={opened} />);
    fireEvent.click(await screen.findByRole('button', { name: '重新预览' }));
    await waitFor(() => expect(opened).toHaveBeenCalledWith(session));
    expect(reviewRereadSource.mock.calls[0][0]).toBe('a'.repeat(32));
  });

  it('says so when the new preview is not in the records, instead of doing nothing', async () => {
    const reviewRereadSource = vi.fn(async (_sourceId: string) => ({ import_id: 'c'.repeat(32) }) as never);
    const opened = vi.fn();
    render(<UpgradeRereadPanel client={client({ reread: async () => status({ state: 'none', summary: null, message: null,
      needs_review: [{ source_id: 'a'.repeat(32), filename: '合成 手动映射.csv', reason: 'reread_needs_review' }] }),
      reviewRereadSource, imports: vi.fn(async () => ({ case_id: '7', items: [] })) })} caseId="7"
      scopeSignal={new AbortController().signal} onReview={opened} />);
    fireEvent.click(await screen.findByRole('button', { name: '重新预览' }));
    expect(await screen.findByText('没有找到这份原件的新预览，请在导入记录中查看。')).toBeTruthy();
    expect(opened).not.toHaveBeenCalled();
  });
});
