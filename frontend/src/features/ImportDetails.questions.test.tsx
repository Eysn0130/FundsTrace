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

it('says nothing when no row reads like a total', () => {
  render(<div className="funds-trace"><TableSummary summary={base} /></div>);
  expect(screen.queryByText(/疑似合计/)).toBeNull();
  expect(feedbackReason('total_line_pending')).toContain('待核');
});
