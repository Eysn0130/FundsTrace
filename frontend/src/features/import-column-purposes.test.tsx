import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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

function show(overrides: Partial<FundsCaseClientV1> = {}, resume: unknown = session) {
  const client = { binding: { caseId: '1', scopeKey: 'purposes', generation: 0 }, stats: vi.fn(), flows: vi.fn(), preview: vi.fn(),
    repreview: vi.fn(), commit: vi.fn(), job: vi.fn(async () => resume), imports: vi.fn(), sources: vi.fn(), cleanup: vi.fn(),
    columnPurposes: vi.fn(async () => found), ...overrides } as unknown as FundsCaseClientV1;
  const scope = new AbortController();
  render(<ImportDialog target={{ caseId: '1', name: '合成' }} client={client} scopeSignal={scope.signal}
    resume={resume as ImportSession} onClose={vi.fn()} onImported={vi.fn()} />);
  return { client, scope };
}
const row = (heading: string) => within(screen.getByLabelText('字段映射，可上下左右滚动')).getByText(heading).closest('tr')!;

/** An entry picked with the pointer. */
function pick(heading: string, value: string) {
  const list = screen.getByRole('combobox', { name: new RegExp(heading) });
  fireEvent.pointerDown(list);
  fireEvent.change(list, { target: { value } });
}
const settled = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });

it('shows what each column outside the ledger holds and leaves the mapped ones alone', async () => {
  const { client } = show();
  await screen.findByText('IP地址');
  expect(client.columnPurposes).toHaveBeenCalledWith('SYN-SOURCE', 'table.csv', expect.any(AbortSignal));
  expect(row(columns[1]).textContent).toMatch(/IP地址.*已识别/);
  expect(row(columns[2]).textContent).toMatch(/—.*未映射/);
  expect(row(columns[3]).textContent).toMatch(/—.*未映射/);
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
  // Arrow keys on a closed list only move the value; Enter saves it once.
  const list = screen.getByRole('combobox', { name: /的用途/ });
  fireEvent.keyDown(list, { key: 'ArrowDown' });
  fireEvent.change(list, { target: { value: 'device' } });
  fireEvent.keyDown(list, { key: 'ArrowDown' });
  fireEvent.change(list, { target: { value: 'note' } });
  expect(chooseColumnPurpose).not.toHaveBeenCalled();
  fireEvent.keyDown(list, { key: 'Enter' });
  await waitFor(() => expect(row(columns[3]).textContent).toMatch(/说明.*已确认/));
  expect(chooseColumnPurpose).toHaveBeenCalledTimes(1);
  expect(chooseColumnPurpose).toHaveBeenCalledWith('SYN-SOURCE',
    { member_path: 'table.csv', header_row: 1, column: 4, purpose: 'note' }, expect.any(AbortSignal));
  for (const call of [client.preview, client.repreview, client.commit]) expect(call).not.toHaveBeenCalled();
});

it('keeps the shown purpose when saving fails', async () => {
  show({ chooseColumnPurpose: vi.fn(async () => { throw new Error('合成保存失败'); }) });
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(`改选用途，${columns[1]}`) }));
  pick(columns[1], 'note');
  expect((await screen.findByText('合成保存失败')).getAttribute('role')).toBe('alert');
  expect(row(columns[1]).textContent).toContain('IP地址');
});

it('ignores an answer for another source and one that arrives after the case is revoked', async () => {
  let answer!: (value: ColumnPurposes) => void;
  const { scope } = show({ columnPurposes: vi.fn(() => new Promise<ColumnPurposes>(resolve => { answer = resolve; })) });
  await waitFor(() => expect(answer).toBeTruthy());
  scope.abort();
  answer(found);
  await settled();
  expect(screen.queryByText('IP地址')).toBeNull();
});

it('leaves the columns unmapped when the answer names another case', async () => {
  const { client } = show({ columnPurposes: vi.fn(async () => ({ ...found, case_id: '2' })) });
  await waitFor(() => expect(client.columnPurposes).toHaveBeenCalled());
  await settled();
  expect(row(columns[1]).textContent).toContain('未映射');
});

it('sends a second choice after the first one instead of dropping it', async () => {
  const answers: ((value: ColumnPurposes) => void)[] = [];
  const chooseColumnPurpose = vi.fn(() => new Promise<ColumnPurposes>(resolve => { answers.push(resolve); }));
  show({ chooseColumnPurpose });
  for (const heading of [columns[3], columns[1]]) {
    fireEvent.click(await screen.findByRole('button', { name: new RegExp(`改选用途，${heading}`) }));
    pick(heading, 'device');
  }
  await settled();
  expect(answers.length).toBe(1);
  answers[0](found);
  await waitFor(() => expect(answers.length).toBe(2));
  expect((chooseColumnPurpose.mock.calls as unknown[][]).map(call => (call[1] as { column: number }).column)).toEqual([4, 2]);
});

it('drops a saved answer that returns after the case is revoked', async () => {
  let answer!: (value: ColumnPurposes) => void;
  const { scope } = show({ chooseColumnPurpose: vi.fn(() => new Promise<ColumnPurposes>(resolve => { answer = resolve; })) });
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(`改选用途，${columns[3]}`) }));
  pick(columns[3], 'note');
  await waitFor(() => expect(answer).toBeTruthy());
  scope.abort();
  answer({ ...found, columns: [column(4, { purpose: 'note', basis: 'user' })] });
  await settled();
  expect(screen.queryByText('说明')).toBeNull();
});

it('lists the columns of a later table under other headings', async () => {
  const later = { ...column(2, { header_row: 9, heading: 'SYN-柜员', purpose: 'teller', basis: 'heading' }) } as ColumnPurpose;
  const documents = [{ member_path: 'table.csv', header_row: 1, header_rows: [1, 9], columns, role: 'transaction' }];
  show({ columnPurposes: vi.fn(async () => ({ ...found, columns: [...found.columns, later] })) },
    { ...session, result: { ...session.result, table_summary: { ...session.result.table_summary, documents } } });
  await screen.findByText('SYN-柜员');
  expect(row('SYN-柜员').textContent).toMatch(/表头第 9 行第 2 列.*柜员号.*已识别/);
});

it('leaves the table as it was when the purposes cannot be read', async () => {
  const { client } = show({ columnPurposes: vi.fn(async () => { throw new Error('合成读取失败'); }) });
  await waitFor(() => expect(client.columnPurposes).toHaveBeenCalled());
  await settled();
  expect(row(columns[1]).textContent).toMatch(/—.*未映射/);
  expect(screen.queryByRole('alert')).toBeNull();
});

it('saves a keyboard value on leaving the field and reopens from the choice still being saved', async () => {
  const answers: ((value: ColumnPurposes) => void)[] = [];
  const chooseColumnPurpose = vi.fn(() => new Promise<ColumnPurposes>(resolve => { answers.push(resolve); }));
  show({ chooseColumnPurpose });
  const opener = { name: new RegExp(`改选用途，${columns[3]}`) }, field = { name: new RegExp(`${columns[3]}的用途`) };
  fireEvent.click(await screen.findByRole('button', opener));
  fireEvent.keyDown(screen.getByRole('combobox', field), { key: 'ArrowDown' });
  fireEvent.change(screen.getByRole('combobox', field), { target: { value: 'device' } });
  fireEvent.blur(screen.getByRole('combobox', field));
  await waitFor(() => expect(chooseColumnPurpose).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole('button', opener));
  expect((screen.getByRole('combobox', field) as HTMLSelectElement).value).toBe('device');
  pick(columns[3], '');
  answers[0](found);
  await waitFor(() => expect(chooseColumnPurpose).toHaveBeenCalledTimes(2));
  expect((chooseColumnPurpose.mock.calls as unknown[][])[1][1]).toMatchObject({ column: 4, purpose: null });
});

it('keeps an unsaved column on record after another one is saved', async () => {
  const chooseColumnPurpose = vi.fn().mockRejectedValueOnce(new Error('合成保存失败')).mockResolvedValue(found);
  show({ chooseColumnPurpose });
  for (const heading of [columns[3], columns[1]]) {
    fireEvent.click(await screen.findByRole('button', { name: new RegExp(`改选用途，${heading}`) }));
    pick(heading, 'device');
  }
  await waitFor(() => expect(chooseColumnPurpose).toHaveBeenCalledTimes(2));
  await settled();
  expect(screen.getByRole('alert').textContent).toBe('合成保存失败');
});

it('offers no change on a withdrawn import', async () => {
  show({ chooseColumnPurpose: vi.fn() }, { ...session, withdrawn: true });
  const button = await screen.findByRole('button', { name: new RegExp(`改选用途，${columns[1]}`) });
  await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(true));
});
