import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { ImportPreview, RegionValue } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { ImportDialog } from './ImportDialog';
import { answersFor, valueQuestions } from './import-value-questions';

const columns = ['SYN-记账日', 'SYN-发生额(单位)'];
const unit = { reading: 'unit', header_row: 1, column: 2, columns: [2], options: ['元', '万元'], value: null as string | null, rows: 2 };
let serial = 0;
/** A preview whose tables carry these questions; `waits` as the server says it. */
function view(name: string, documents: Record<string, unknown>[], more: Partial<ImportPreview> = {}) {
  const waits = documents.some(document => (document.value_questions as { value: unknown }[] ?? []).some(row => row.value === null));
  return { case_id: '1', import_id: `SYN-${name}`, filename: name, mode: 'B', automatic: true, columns, mapping: { trade_time: columns[0], amount: columns[1] },
    self_accounts_in_file: [], stats: { total: 2, ok: waits ? 0 : 2, skipped: 0 }, preview: [], ...(waits ? { awaiting_answer: true } : {}),
    ready_evidence: { revision: String(++serial).padStart(32, 'a') },
    table_summary: { profile: 'funds-trace-table-v69', record_total: 2, accepted: waits ? 0 : 2, unresolved: waits ? 2 : 0, non_monetary: 0, non_transaction: 0,
      auxiliary: 0, reason_counts: {}, currency_totals: {}, unresolved_examples: [],
      members: documents.map(document => ({ member_path: document.member_path, role: 'table', row_count: 2 })),
      documents: documents.map(document => ({ header_row: 1, header_rows: [1], columns, ...document })),
      mapping_evidence: documents.map(document => ({ member_path: document.member_path, header_row: '1', field: 'amount', column: columns[1],
        column_index: '2', basis: 'header_alias', candidate_count: '1' })) }, ...more } as unknown as ImportPreview;
}
function clientFor(previews: ImportPreview[], repreview: FundsCaseClientV1['repreview']) {
  const jobs = new Map<string, unknown>();
  return { binding: { caseId: '1', scopeKey: 'synthetic-values', generation: 0 }, stats: vi.fn(), flows: vi.fn(), imports: vi.fn(), sources: vi.fn(), cleanup: vi.fn(),
    preview: vi.fn(async (file: File) => previews.find(row => row.filename === file.name)!), repreview: vi.fn(repreview),
    commit: vi.fn(async (id: string) => { jobs.set(id, true); return { case_id: '1', import_id: id, started: true }; }),
    job: vi.fn(async (id: string) => ({ case_id: '1', import_id: id, stage: 'done', done: 2, total: 2, message: '', source_available: true,
      member_results: [{ member_path: 'table.csv', dispositions: { imported: 2 } }],
      result: { source_id: id, batch_id: '7', ok: 2, total: 2, rows_dup: 0, skipped: 0,
        table_summary: previews.find(row => row.import_id === id)?.table_summary } })) } as unknown as FundsCaseClientV1;
}
function show(client: FundsCaseClientV1, ...names: string[]) {
  render(<ImportDialog target={{ caseId: '1', name: '合成答题案件' }} client={client} scopeSignal={new AbortController().signal} onClose={vi.fn()} onImported={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: names.map(name => new File(['synthetic'], name)) } });
}
const answered = (value: string | null) => [{ member_path: 'table.csv', value_questions: [{ ...unit, value }] }];

describe('a unit only the user can tell', () => {
  it('holds this file alone, takes one choice at its column, and imports only when the user says so', async () => {
    const waiting = view('waits.csv', answered(null)), ready = view('reads.csv', [{ member_path: 'table.csv' }]);
    const client = clientFor([waiting, ready], async (_id, body) => view('waits.csv', answered(body.region_values![0].value), { automatic: false }));
    show(client, 'waits.csv', 'reads.csv');
    const control = await screen.findByRole('combobox', { name: '单位，表头第 1 行第 2 列' });
    await waitFor(() => expect(client.commit).toHaveBeenCalledTimes(1));
    expect(client.commit).toHaveBeenCalledWith('SYN-reads.csv', expect.anything(), expect.anything());
    const cell = control.closest('td')!;
    expect(cell.textContent).toContain('待核');
    expect(cell.dataset.tone).toBe('warning');
    expect(within(control).getAllByRole('option').map(option => option.textContent)).toEqual(['单位', '元', '万元']);
    await waitFor(() => expect((control as HTMLSelectElement).disabled).toBe(false));
    // One press on 待核 leads to the row.
    fireEvent.click(screen.getByRole('button', { name: '待核' }));
    expect(document.activeElement).toBe(control);
    fireEvent.change(control, { target: { value: '万元' } });
    await screen.findByText('已确认');
    expect(client.repreview).toHaveBeenCalledWith('SYN-waits.csv', { mode: 'B', mapping: waiting.mapping, ready_revision: waiting.ready_evidence!.revision,
      region_values: [{ member_path: 'table.csv', header_row: 1, column: 2, reading: 'unit', value: '万元' }] }, expect.any(AbortSignal));
    const after = screen.getByRole('combobox', { name: '单位，表头第 1 行第 2 列' }) as HTMLSelectElement;
    expect(after.value).toBe('万元');
    await waitFor(() => expect(document.activeElement).toBe(after));
    expect(client.commit).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '撤回单位，表头第 1 行第 2 列' }));
    await waitFor(() => expect(screen.getByRole('combobox', { name: '单位，表头第 1 行第 2 列' }).closest('td')!.textContent).toContain('待核'));
    expect(vi.mocked(client.repreview).mock.lastCall![1].region_values![0].value).toBeNull();
  });

  it('keeps the preview and its question when the choice is refused', async () => {
    const waiting = view('waits.csv', answered(null));
    const client = clientFor([waiting], async () => { throw Object.assign(new Error('合成拒绝'), { status: 422, code: 'region_value_changes_booked' }); });
    show(client, 'waits.csv');
    const name = { name: '单位，表头第 1 行第 2 列' };
    await waitFor(() => expect((screen.getByRole('combobox', name) as HTMLSelectElement).disabled).toBe(false));
    fireEvent.change(screen.getByRole('combobox', name), { target: { value: '元' } });
    expect((await screen.findByRole('alert')).textContent).toContain('合成拒绝');
    expect((screen.getByRole('combobox', name) as HTMLSelectElement).disabled).toBe(false);
    expect((screen.getByRole('combobox', name) as HTMLSelectElement).value).toBe('');
    expect(screen.queryByText('按当前映射重新预览')).toBeNull();
    // What reads already can still go in without an answer.
    fireEvent.click(screen.getByRole('button', { name: '开始导入' }));
    await waitFor(() => expect(client.commit).toHaveBeenCalledTimes(1));
  });

  it('answers a finished import in the preview that would replace it', async () => {
    const waiting = view('waits.csv', answered(null)), replacement = { ...view('waits.csv', answered(null)), import_id: 'SYN-REPLACES' };
    const client = clientFor([waiting], async (_id, body) => ({ ...view('waits.csv', answered(body.region_values![0].value)), import_id: 'SYN-REPLACES' }));
    client.previewLateColumns = vi.fn(async () => ({ import_id: 'SYN-REPLACES', committed: false, preview: replacement, changed: [] })) as never;
    show(client, 'waits.csv');
    fireEvent.click(await screen.findByRole('button', { name: '开始导入' }));
    const name = { name: '单位，表头第 1 行第 2 列' };
    await waitFor(() => expect((screen.getByRole('combobox', name) as HTMLSelectElement).disabled).toBe(false));
    fireEvent.change(screen.getByRole('combobox', name), { target: { value: '元' } });
    await screen.findByRole('button', { name: '确认导入并替换' });
    expect(client.previewLateColumns).toHaveBeenCalledWith('SYN-waits.csv', { ready_revision: waiting.ready_evidence!.revision, manual_review: true,
      preview_only: true }, expect.any(AbortSignal));
    expect(vi.mocked(client.repreview).mock.lastCall![0]).toBe('SYN-REPLACES');
    expect(client.commit).toHaveBeenCalledTimes(1);
  });
});

describe('one choice for the tables of one heading', () => {
  const table = (member_path: string, question: object, heading = columns) => ({ member_path, columns: heading, value_questions: [question] });
  const members = (values: RegionValue[]) => values.map(row => [row.member_path, row.value]);

  it('answers the others while they are open and leaves what was chosen for one of them', () => {
    const documents = [table('a', unit), table('b', unit), table('c', { ...unit, value: '元' }), table('d', { ...unit, options: ['元'] }), table('e', unit, ['别的', columns[1]])];
    const [question] = valueQuestions(documents[0]);
    expect(members(answersFor(documents, question, '万元'))).toEqual([['a', '万元'], ['b', '万元']]);
    expect(members(answersFor(documents, question, null))).toEqual([['a', null]]);
  });

  it('always gives a day order to all of them', () => {
    const day = { ...unit, reading: 'day_order', column: 1, columns: [1], options: ['dmy', 'mdy'], value: 'dmy' };
    const documents = [table('a', day), table('b', day), table('c', { ...day, value: null })];
    const [question] = valueQuestions(documents[0]);
    expect(members(answersFor(documents, question, 'mdy'))).toEqual([['a', 'mdy'], ['b', 'mdy'], ['c', 'mdy']]);
    expect(members(answersFor(documents, question, null))).toEqual([['a', null], ['b', null]]);
  });
});
