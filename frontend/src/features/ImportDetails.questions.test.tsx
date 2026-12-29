import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import type { TableSummary as TableSummaryData } from '../../../contracts/api-v1';
import { TableSummary, feedbackReason } from './ImportDetails';

const base: TableSummaryData = {
  profile: 'funds-trace-table-v69', record_total: 3, accepted: 3, unresolved: 0, non_monetary: 0, non_transaction: 0,
  auxiliary: 0, reason_counts: { transaction_valid: 3 }, currency_totals: { CNY: '31.55' }, members: [],
};

it('names the counted rows that read like totals', () => {
  render(<div className="funds-trace"><TableSummary summary={{ ...base, question_counts: { total_line_question: 1 } }} /></div>);
  expect(screen.getByText(/有 1 行疑似合计但金额对不上，已按交易计入，请核对/)).toBeTruthy();
});

it('keeps adjacent amounts distinct from reversal or total alerts', () => {
  render(<div className="funds-trace"><TableSummary summary={{ ...base, question_counts: { party_account_question: 2 } }} /></div>);
  expect(screen.getByText(/有 2 行旁边还写有金额或另一张表/)).toBeTruthy();
  expect(screen.queryByText(/疑似合计/)).toBeNull();
});

it('says nothing when no row reads like a total', () => {
  render(<div className="funds-trace"><TableSummary summary={base} /></div>);
  expect(screen.queryByText(/疑似合计/)).toBeNull();
  expect(feedbackReason('total_line_pending')).toContain('待核');
});

it('points a file without a heading row to its way out', () => {
  const headerless = { ...base, accepted: 0, unresolved: 3, reason_counts: { unknown_table: 3 },
    documents: [{ member_path: 'table.csv', header_row: null, columns: [] }] } as unknown as TableSummaryData;
  render(<div className="funds-trace"><TableSummary summary={headerless} /></div>);
  expect(screen.getByText('未能识别表头行。请确认文件第一行是列名后重新导入。')).toBeTruthy();
});

it('gives no heading hint once a column is named', () => {
  const named = { ...base, accepted: 0, unresolved: 3, reason_counts: { unknown_table: 3 },
    documents: [{ member_path: 'table.csv', header_row: 1, columns: ['交易时间'] }] } as unknown as TableSummaryData;
  render(<div className="funds-trace"><TableSummary summary={named} /></div>);
  expect(screen.queryByText(/未能识别表头行/)).toBeNull();
});

it('gives no heading hint for a PDF that counted nothing', () => {
  const pdf = { ...base, accepted: 0, unresolved: 1, reason_counts: { pdf_review_required: 1 },
    documents: [{ member_path: 'statement.pdf', columns: [], pdf_status: 'needs_review' }] } as unknown as TableSummaryData;
  render(<div className="funds-trace"><TableSummary summary={pdf} /></div>);
  expect(screen.queryByText(/未能识别表头行/)).toBeNull();
});

it('keeps the same original column and unit in the summary irrespective of the automatic decision source', () => {
  const proof = { member_path: 'table.csv', header_row: '1', column_index: '3', column: '发生额', field: 'amount',
    unit: '分', unit_factor: '0.01', candidate_count: '1' };
  const view = (basis: string) => <TableSummary complete summary={{ ...base, mapping_evidence: [{ ...proof, basis }] }} />;
  const { rerender } = render(view('rule_verified'));
  const line = () => screen.getByText(/交易金额 ← 发生额/).textContent;
  const rule = line();
  expect(rule).toContain('table.csv');
  expect(rule).toContain('来源单位：分 · 金额单位换算系数：0.01');
  expect(rule).not.toMatch(/rule_verified|规则|模型/);
  for (const basis of ['model_agreed', 'model_verified']) {
    rerender(view(basis));
    expect(line()).toBe(rule);
    expect(document.body.textContent).not.toMatch(/model_|智能|模型|三票/);
  }
});
