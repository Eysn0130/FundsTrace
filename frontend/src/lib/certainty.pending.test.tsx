import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { certainPart, OpenPart, type Certainty } from './certainty';
import { reportNarrative } from '../features/ImportFundsReport';
import type { ImportReport } from '../../../contracts/api-v1';

const exposure: Certainty = {
  state: 'settled',
  confirmed: { cnt: 1, amount_totals: [{currency: 'CNY', amount: '1000.00', count: 1}] },
  open: { cnt: 0, amount_totals: [{currency: 'CNY', amount: '5.00', count: 0}] },
};

describe('an amount can still change with the same number of payments', () => {
  it('shows the server-confirmed amount and labels the residual without an invented extra payment', () => {
    expect(certainPart(exposure)).toBe(exposure.confirmed);
    const result = render(<OpenPart certainty={exposure}/>);
    expect(result.container.textContent).toMatch(/待认定.*5\.00.*CNY/);
    expect(result.container.textContent).not.toMatch(/0\s*笔/);
    result.rerender(<OpenPart certainty={exposure} amounts={false}/>);
    expect(result.container.textContent).toContain('金额待认定');
    result.rerender(<OpenPart certainty={{ ...exposure, open: { cnt: 0, amount_totals: [] } }}/>);
    expect(result.container.textContent).toBe('');
  });
  it('keeps an unsettled foreign exposure separate, including unknown amounts', () => {
    const forex = { ...exposure, open: { cnt: 0, amount_totals: [{currency:'USD',amount:null,count:1}] } };
    expect(certainPart(forex)).toBe(forex.confirmed);
    const result = render(<OpenPart certainty={forex}/>);
    expect(result.container.textContent).toMatch(/金额待定.*USD/);
    expect(result.container.textContent).not.toMatch(/0\s*笔/);
  });
  it('does not present a raw net as certain together with a pending debit', () => {
    const report = {perspective:'own_ledger', currency:'CNY', accounts:{total:2,items:[]},
      summary:{in_count:0,in_amount:'0.00',out_count:1,out_amount:'1005.00',out_certainty:exposure,net_amount:'-1005.00'}} as unknown as ImportReport;
    const text = reportNarrative(report);
    expect(text).toContain('5.00');
    expect(text).not.toMatch(/待认定0笔|1,005\.00|1005\.00/);
    expect(text).toContain('收支差额未明确');
  });
});
