import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { ColumnPurpose, ColumnPurposes, ImportSession } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { ImportDialog } from './ImportDialog';

const columns = ['SYN-时间', 'SYN-IP', 'SYN-MAC', 'SYN-自定义'];
const column = (index: number, rest: Partial<ColumnPurpose>): ColumnPurpose => ({ header_row: 1, column: index, heading: columns[index - 1],
  purpose: null, basis: null, conflict_row: null, options: ['device', 'note'], ...rest });
const found: ColumnPurposes = { case_id: '1', source_id: 'SYN-SOURCE', member_path: 'table.csv', available: true, columns: [
  column(2, { purpose: 'ip', basis: 'heading', options: ['ip', 'device', 'note'] }), column(3, { conflict_row: 7 }), column(4, {})] };
const session = { case_id: '1', import_id: 'SYN-SOURCE', filename: 'synthetic.csv', mode: 'B', mapping: {}, surface: 'v1', stage: 'done',
  source_available: true, request: {}, withdrawn: false, result: { ok: 2, source_id: 'SYN-SOURCE', batch_id: '42', table_summary: {
    profile: 'funds-trace-table-v69', record_total: 2, accepted: 2, unresolved: 0, non_monetary: 0, non_transaction: 0, auxiliary: 0,
    reason_counts: {}, currency_totals: {}, members: [{ member_path: 'table.csv' }], unresolved_examples: [],
    documents: [{ member_path: 'table.csv', header_row: 1, columns, role: 'transaction' }],
    mapping_evidence: [{ member_path: 'table.csv', header_row: '1', field: 'trade_time', column: columns[0], column_index: '1', basis: 'header_alias' }] } } };

function show(overrides: Partial<FundsCaseClientV1> = {}) {
  const client = { binding: { caseId: '1', scopeKey: 'purposes', generation: 0 }, stats: vi.fn(), flows: vi.fn(), preview: vi.fn(),
    repreview: vi.fn(), commit: vi.fn(), job: vi.fn(async () => session), imports: vi.fn(), sources: vi.fn(), cleanup: vi.fn(),
    columnPurposes: vi.fn(async () => found), ...overrides } as unknown as FundsCaseClientV1;
  const scope = new AbortController();
  render(<ImportDialog target={{ caseId: '1', name: '合成' }} client={client} scopeSignal={scope.signal}
    resume={session as unknown as ImportSession} onClose={vi.fn()} onImported={vi.fn()} />);
  return { client, scope };
}
const row = (heading: string) => within(screen.getByLabelText('字段映射，可上下左右滚动')).getByText(heading).closest('tr')!;

it('shows what each column outside the ledger holds and leaves the mapped ones alone', async () => {
  const { client } = show();
  await screen.findByText('IP地址');
  expect(client.columnPurposes).toHaveBeenCalledWith('SYN-SOURCE', 'table.csv', expect.any(AbortSignal));
  expect(row(columns[1]).textContent).toMatch(/IP地址.*已识别/);
  expect(row(columns[2]).textContent).toMatch(/未识别.*第 7 行不符/);
  expect(row(columns[3]).textContent).toMatch(/未识别.*表头未说明/);
  expect(row(columns[0]).textContent).toMatch(/交易时间.*已识别/);
  expect(screen.getByText(/已识别 2 \/ 4 个字段/)).toBeTruthy();
  // A host that cannot save offers no choice.
  expect(screen.queryByRole('button', { name: /改选用途/ })).toBeNull();
});

it('saves a choice in place, offers only fitting purposes and never previews or commits', async () => {
  const next = { ...found, columns: [found.columns[0], found.columns[1], column(4, { purpose: 'note', basis: 'user' })] };
  const chooseColumnPurpose = vi.fn(async () => next);
  const { client } = show({ chooseColumnPurpose });
  fireEvent.click(await screen.findByRole('button', { name: `改选用途，${columns[3]}，表头第 1 行第 4 列` }));
  const select = screen.getByRole('combobox', { name: `${columns[3]}的用途，表头第 1 行第 4 列` });
  expect(within(select).getAllByRole('option').map(option => option.textContent)).toEqual(['按表头识别', '设备号', '说明']);
  fireEvent.keyDown(select, { key: 'Escape' });
  expect(screen.queryByRole('combobox', { name: /的用途/ })).toBeNull();
  const opener = screen.getByRole('button', { name: new RegExp(`改选用途，${columns[3]}`) });
  expect(document.activeElement).toBe(opener);
  expect(chooseColumnPurpose).not.toHaveBeenCalled();
  fireEvent.click(opener);
  fireEvent.change(screen.getByRole('combobox', { name: /的用途/ }), { target: { value: 'note' } });
  await waitFor(() => expect(row(columns[3]).textContent).toMatch(/说明.*已确认/));
  expect(chooseColumnPurpose).toHaveBeenCalledWith('SYN-SOURCE',
    { member_path: 'table.csv', header_row: 1, column: 4, purpose: 'note' }, expect.any(AbortSignal));
  for (const call of [client.preview, client.repreview, client.commit]) expect(call).not.toHaveBeenCalled();
});

it('keeps the shown purpose when saving fails', async () => {
  show({ chooseColumnPurpose: vi.fn(async () => { throw new Error('合成保存失败'); }) });
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(`改选用途，${columns[1]}`) }));
  fireEvent.change(screen.getByRole('combobox', { name: new RegExp(columns[1]) }), { target: { value: 'note' } });
  expect((await screen.findByText('合成保存失败')).getAttribute('role')).toBe('alert');
  expect(row(columns[1]).textContent).toContain('IP地址');
});

it('ignores an answer for another source and one that arrives after the case is revoked', async () => {
  let answer!: (value: ColumnPurposes) => void;
  const { scope } = show({ columnPurposes: vi.fn(() => new Promise<ColumnPurposes>(resolve => { answer = resolve; })) });
  await waitFor(() => expect(answer).toBeTruthy());
  scope.abort();
  answer(found);
  await Promise.resolve();
  expect(screen.queryByText('IP地址')).toBeNull();
});

it('leaves the columns unmapped when the answer names another case', async () => {
  const { client } = show({ columnPurposes: vi.fn(async () => ({ ...found, case_id: '2' })) });
  await waitFor(() => expect(client.columnPurposes).toHaveBeenCalled());
  await Promise.resolve();
  expect(row(columns[1]).textContent).toContain('未映射');
});
