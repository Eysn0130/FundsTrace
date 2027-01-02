import { render, screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import type { TableSummary as TableSummaryData } from '../../../contracts/api-v1';
import { memberFigures, ReconcileFigures, TableSummary } from './ImportDetails';

const base: TableSummaryData = {
  profile: 'funds-trace-table-v69', record_total: 12, accepted: 7, cancelled: 2, unresolved: 1, non_monetary: 0, non_transaction: 2,
  auxiliary: 0, reason_counts: {}, currency_totals: { CNY: '31.55' }, members: [],
};
const figures = (container: HTMLElement) => Object.fromEntries([...container.querySelectorAll('.ft-reconcile > div')]
  .map(row => [row.querySelector('dt')!.textContent, row.querySelector('dd')!.textContent]));

it('lists each figure of the receipt as it stands, and leaves out the parts that are zero', () => {
  const { container } = render(<div className="funds-trace"><ReconcileFigures summary={base} /></div>);
  expect(figures(container)).toEqual({ 原件行数: '12', 计入笔数: '7', 冲正: '2', 待判: '1', 非交易行: '2' });
});

it('counts a reversal found while reading as a reversal, not as a row that is no transaction', () => {
  const summary = { ...base, record_total: 7, accepted: 4, cancelled: 0, unresolved: 0, non_transaction: 3,
    reason_counts: { transaction_valid: 4, reversal_pair: 2, failed_transaction: 1 } };
  const { container } = render(<div className="funds-trace"><TableSummary summary={summary} complete /></div>);
  expect(figures(container)).toEqual({ 原件行数: '7', 计入笔数: '4', 冲正: '2', 非交易行: '1' });
  expect(screen.getByText(/已配对记录保留来源和核验依据/)).toBeTruthy();
});

it('shows original and counted rows even at zero, and does not make the parts meet the total', () => {
  const { container } = render(<div className="funds-trace"><ReconcileFigures
    summary={{ ...base, record_total: 0, accepted: 0, cancelled: undefined, unresolved: 5, non_transaction: 0, auxiliary: 3 }} /></div>);
  expect(figures(container)).toEqual({ 原件行数: '0', 计入笔数: '0', 待判: '5', 辅助资料: '3' });
});

it('names the duplicates among the counted rows once the import is committed', () => {
  const { container, rerender } = render(<div className="funds-trace"><TableSummary summary={base} complete duplicates={3} /></div>);
  expect(figures(container).计入笔数).toBe('7 其中重复 3');
  expect(figures(container)).not.toHaveProperty('重复');
  rerender(<div className="funds-trace"><TableSummary summary={base} complete duplicates={0} /></div>);
  expect(figures(container).计入笔数).toBe('7');
  rerender(<div className="funds-trace"><TableSummary summary={base} /></div>);
  expect(figures(container).计入笔数).toBe('7');
});

it('gives income, expense and undirected amounts by currency exactly as the receipt writes them', () => {
  const totals = { CNY: { in: '90071992547409931234.50', out: '0.10', undirected: '5.00' }, USD: { in: null, out: null, undirected: '12.50' }, EUR: { in: '0.00', out: '7.00' }, '': { in: '0.2', out: '0.1', undirected: null } };
  const { container, rerender } = render(<div className="funds-trace"><ReconcileFigures
    summary={{ ...base, currency_direction_totals: totals } as unknown as TableSummaryData} /></div>);
  const row = (label: string) => [...container.querySelectorAll('.ft-reconcile > div')].find(item => item.querySelector('dt')!.textContent === label) as HTMLElement;
  const shown = (label: string) => [...row(label).querySelectorAll('dd > span')].map(item => item.textContent);
  // A currency whose rows name no side (USD) is under 未分方向 alone: neither a zero nor a dash beside the sides.
  expect(shown('收入合计')).toEqual(['90,071,992,547,409,931,234.50 CNY', '0.00 EUR', '0.20 未标注币种']);
  expect(shown('支出合计')).toEqual(['0.10 CNY', '7.00 EUR', '0.10 未标注币种']);
  // Only the currencies that have such an amount; the three are never added up here.
  expect(shown('未分方向')).toEqual(['5.00 CNY', '12.50 USD']);
  expect(within(container).queryByText(/— USD|0\.00 USD/)).toBeNull();
  expect(within(container).queryByText(/0\.30|5\.10|净/)).toBeNull();
  expect(container.querySelector('.ft-reconcile-row > span')!.textContent).toBe('导入时');
  rerender(<div className="funds-trace"><ReconcileFigures summary={{ ...base, currency_direction_totals: { CNY: { in: '1.00', out: '2.00' } } } as unknown as TableSummaryData} /></div>);
  expect(figures(container)).not.toHaveProperty('未分方向');
  // Nothing of the file names a side: the two sides are not shown at all.
  rerender(<div className="funds-trace"><ReconcileFigures summary={{ ...base, currency_direction_totals: { CNY: { in: null, out: null, undirected: '12.50' } } } as unknown as TableSummaryData} /></div>);
  expect(shown('未分方向')).toEqual(['12.50 CNY']);
  for (const label of ['收入合计', '支出合计']) expect(figures(container)).not.toHaveProperty(label);
  rerender(<div className="funds-trace"><ReconcileFigures summary={base} /></div>);
  for (const label of ['收入合计', '支出合计', '未分方向']) expect(figures(container)).not.toHaveProperty(label);
  for (const broken of [null, 'x', { CNY: null }, {}]) {
    rerender(<div className="funds-trace"><ReconcileFigures summary={{ ...base, currency_direction_totals: broken } as unknown as TableSummaryData} /></div>);
    expect(figures(container)).not.toHaveProperty('收入合计');
  }
  // A value of the wrong kind is not read as an amount.
  rerender(<div className="funds-trace"><ReconcileFigures summary={{ ...base, currency_direction_totals: { CNY: { in: 5, out: '1.00', undirected: 2 } } } as unknown as TableSummaryData} /></div>);
  expect(shown('收入合计')).toEqual(['— CNY']); expect(shown('未分方向')).toEqual(['— CNY']);
  expect(screen.queryByText('金额格式错误')).toBeNull();
});

it('stands beside one member\'s report only when that member is the whole file', () => {
  const member = (path: string) => ({ member_path: path, role: 'table', row_count: 1, size_bytes: 1, encoding: 'utf-8', sha256: 'a'.repeat(64) });
  const one = { ...base, members: [member('table.csv')] }, two = { ...base, members: [member('a.csv'), member('b.csv')] };
  const { container } = render(<div className="funds-trace">{memberFigures(one, 'table.csv', 4)}</div>);
  expect(figures(container).计入笔数).toBe('7 其中重复 4');
  for (const none of [memberFigures(one, 'other.csv', 4), memberFigures(two, 'a.csv', 4), memberFigures(base, 'table.csv'), memberFigures(null, 'table.csv'), memberFigures(undefined, 'table.csv')])
    expect(none).toBeUndefined();
});
