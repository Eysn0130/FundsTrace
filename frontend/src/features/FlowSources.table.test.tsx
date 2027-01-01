import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { FlowSourceList } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { FlowSources } from './FlowSources';

describe('versioned table source positions', () => {
  it.each([['Synthetic second', 'worksheets/0002', '工作表「Synthetic second」 · 第 2 行'],
    ['', 'nested.zip/transactions.csv', '来源成员「nested.zip/transactions.csv」 · CSV 第 2 条逻辑记录（含表头和空记录）']])(
    'shows the actual original position for %s', async (sheet, memberPath, expected) => {
      const client = { sources: async () => ({ case_id: '1', flow_id: '2', total: 1, page: 1, page_size: 100, items: [{
        source_id: 'a'.repeat(32), filename: 'synthetic.xlsx', sha256: 'b'.repeat(64), size_bytes: 100,
        mode: 'A', mapping: {}, sheet: 'workbook', row_kind: 'table_record', source_row: 19,
        parser_version: 'funds-trace-table-v5', disposition: 'imported', origin: 'package',
        imported_at: '2026-01-01T00:00:00Z', source_available: false,
        member_path: memberPath, member_row: 2, record_details: { sheet },
      }] }) } as unknown as FundsCaseClientV1;
      render(<FlowSources caseId="1" flowId="2" client={client} scopeSignal={new AbortController().signal} />);
      expect(await screen.findByText(expected)).not.toBeNull();
      expect(screen.queryByText(/行号口径未标定/)).toBeNull();
    });
});

describe('account readings', () => {
  it('states on what account a masked or scientific-notation number is read, and why (F15/F12)', async () => {
    const sentence = '按可见位 6222…4444 与户名李四，认定为账号 6222000033334444（规则）';
    const client = { sources: async () => ({ case_id: '1', flow_id: '2', total: 0, page: 1, page_size: 50, items: [],
      account_readings: [sentence] }) } as unknown as FundsCaseClientV1;
    render(<FlowSources caseId="1" flowId="2" client={client} scopeSignal={new AbortController().signal} />);
    expect(await screen.findByText(sentence)).not.toBeNull();
    expect(screen.getByLabelText('认定依据')).not.toBeNull();
  });
});

describe('source clock ownership', () => {
  const note = '原第 2 行：原表的时刻「14:32:15」旁的日期列写有零点，无法确定交易时刻，本行按日期计入。';
  const clock = JSON.stringify({ policy: 'source-time-roles-v3', ordinary_time_role: 'unspecified', values: [
    { role: 'unspecified', column: '日期', column_index: 1, raw: '2026-05-01 00:00:00', wall_clock: '2026-05-01 00:00:00', offset: null, utc: null, basis: 'source_wall_clock' },
    { role: 'unspecified', column: '时间', column_index: 2, raw: '14:32:15', wall_clock: '14:32:15', offset: null, utc: null, basis: 'source_wall_clock' },
  ] });
  const source = (page = 1): FlowSourceList => ({
    case_id: '1', flow_id: '2', total: 2, page, page_size: 1, account_readings: page === 1 ? [note] : [],
    items: [{ source_id: String(page).repeat(32), filename: page === 1 ? 'S382.csv' : 'S385.csv', sha256: 'b'.repeat(64), size_bytes: 358,
      mode: 'B', mapping: {}, sheet: '', row_kind: 'table_record', source_row: 1, member_row: 2, member_path: 'table.csv',
      parser_version: 'funds-trace-table-v69', disposition: 'imported', origin: 'upload', imported_at: '2027-01-01T17:13:13Z',
      source_available: true, record_details: page === 1 ? { source_time_evidence: clock } : {} }],
  });
  const client = (sources: FundsCaseClientV1['sources']) => ({ sources }) as FundsCaseClientV1;
  it.each([{ case_id: '2' }, { flow_id: '1' }, { page: 2 }])('withholds the note, cells and controls for a mismatched reply %o', async mismatch => {
    render(<FlowSources caseId="1" flowId="2" client={client(async () => ({ ...source(), ...mismatch }))} scopeSignal={new AbortController().signal} />);
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.queryByText(note)).toBeNull();
    expect(screen.queryByText('来源字段与校验依据')).toBeNull();
    expect(screen.queryByRole('button', { name: '下载原始文件' })).toBeNull();
  });
  it('never revives a late first response on A to B to A', async () => {
    let finish!: (data: FlowSourceList) => void;
    const first = new Promise<FlowSourceList>(resolve => { finish = resolve; });
    const bind = (id: string, value: Promise<FlowSourceList>) =>
      <FlowSources caseId={id} flowId="2" client={client(() => value)} scopeSignal={new AbortController().signal} />;
    const { rerender } = render(bind('1', first));
    rerender(bind('2', Promise.resolve({ ...source(), case_id: '2' })));
    expect(await screen.findByText(note)).toBeTruthy();
    rerender(bind('1', Promise.resolve({ ...source(), items: [], total: 0, account_readings: [] })));
    expect(await screen.findByText(/未记录来源/)).toBeTruthy();
    await act(async () => finish(source()));
    expect(screen.queryByText(note)).toBeNull();
    expect(screen.queryByText('来源字段与校验依据')).toBeNull();
    expect(screen.queryByRole('button', { name: '下载原始文件' })).toBeNull();
  });
  it('keeps the download focusable while suppressing another activation until it settles', async () => {
    let finish!: () => void, calls = 0;
    const pending = new Promise<void>(resolve => { finish = resolve; });
    render(<FlowSources caseId="1" flowId="2" client={client(async () => source())} scopeSignal={new AbortController().signal}
      actions={{ downloadSource: () => { calls++; return pending; } }} />);
    const button = await screen.findByRole<HTMLButtonElement>('button', { name: '下载原始文件' });
    button.focus();
    fireEvent.click(button);
    expect(button.disabled).toBe(false);
    expect(button.getAttribute('aria-disabled')).toBe('true');
    fireEvent.click(button);
    expect(calls).toBe(1);
    await act(async () => finish());
    expect(button.hasAttribute('aria-disabled')).toBe(false);
    expect(document.activeElement).toBe(button);
    fireEvent.click(button);
    await act(async () => pending);
    expect(calls).toBe(2);
  });
  it('retires an in-flight download with its source page even after returning to the same page', async () => {
    let fail!: (error: Error) => void, signal: AbortSignal | undefined;
    const request = new Promise<void>((_, reject) => { fail = reject; });
    render(<FlowSources caseId="1" flowId="2" client={client(async (_, page) => source(page))} scopeSignal={new AbortController().signal}
      actions={{ downloadSource: (_, current) => { signal = current; return request; } }} />);
    expect(await screen.findByText(note)).toBeTruthy();
    expect(screen.getByText('"14:32:15"').closest('details')?.open).toBe(true);
    expect(screen.getByText(/来源时间与角色/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '下载原始文件' }));
    fireEvent.click(screen.getByRole('button', { name: '来源下一页' }));
    expect(await screen.findByText('S385.csv')).toBeTruthy();
    expect(screen.queryByText(note)).toBeNull();
    expect(screen.queryByText('"14:32:15"')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '来源上一页' }));
    expect(await screen.findByText(note)).toBeTruthy();
    await act(async () => fail(new Error('late download')));
    expect(signal?.aborted).toBe(true);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByRole<HTMLButtonElement>('button', { name: '下载原始文件' }).disabled).toBe(false);
  });
});
