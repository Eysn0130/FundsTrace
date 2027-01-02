import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { ImportPreview, ColumnUseDecisions as ColumnSuggestions } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { ImportDialog } from './ImportDialog';
import { ImportHistoryDialog } from './ImportHistoryDialog';

const revision = 'a'.repeat(32);
const columns = ['SYN-记账日', 'SYN-核算号', 'SYN-发生额'];
const summary = (mapped: Record<string, string>) => ({ profile: 'funds-trace-table-v69', record_total: 2, accepted: 0, unresolved: 2,
  non_monetary: 0, non_transaction: 0, auxiliary: 0, reason_counts: { missing_identity: 2 }, currency_totals: {},
  members: [{ member_path: 'table.csv' }], unresolved_examples: [],
  documents: [{ member_path: 'table.csv', header_row: 1, columns, role: 'transaction' }],
  mapping_evidence: Object.entries(mapped).map(([field, column]) => ({ member_path: 'table.csv', header_row: '1', field, column,
    column_index: String(columns.indexOf(column) + 1), basis: 'header_alias', candidate_count: '1' })) });
const preview = { case_id: '1', import_id: 'SYN-COLUMNS', filename: 'synthetic-columns.csv', mode: 'B', automatic: false, columns,
  mapping: { trade_time: columns[0], amount: columns[2] }, self_accounts_in_file: [], stats: { total: 2, ok: 0, skipped: 2 }, preview: [],
  ready_evidence: { revision }, column_questions: 1,
  table_summary: summary({ trade_time: columns[0], amount: columns[2] }) } as unknown as ImportPreview;
const confirmed = { ...preview, column_questions: 0,
  table_summary: summary({ trade_time: columns[0], self_account: columns[1], amount: columns[2] }) } as unknown as ImportPreview;
const position = `${revision.slice(0, 12)}:0:1:self_account`;
const decision = (basis: string) => ({ position, kind: 'column_use_decision', version: 1, field: 'self_account', column: 2, basis,
  scope: { source_sha256: '0'.repeat(64), member_path: 'table.csv', header_row: 1, region_last_row: 3, preview_revision: revision },
  admission: 'confirm_required', status: 'suggested' }) as unknown as ColumnSuggestions['decisions'][number];

function clientFor(answers: Partial<ColumnSuggestions>[]): FundsCaseClientV1 {
  let read = 0;
  return { binding: { caseId: '1', scopeKey: 'synthetic-columns', generation: 0 }, stats: vi.fn(), flows: vi.fn(),
    preview: vi.fn(async () => preview), repreview: vi.fn(async () => confirmed),
    columnDecisions: vi.fn(async () => ({ revision, decisions: [], ...answers[Math.min(read++, answers.length - 1)] })),
    commit: vi.fn(async () => ({ case_id: '1', import_id: preview.import_id, started: true })),
    job: vi.fn(), imports: vi.fn(), sources: vi.fn(), cleanup: vi.fn() } as unknown as FundsCaseClientV1;
}
function show(client: FundsCaseClientV1) {
  const imported = vi.fn();
  render(<ImportDialog target={{ caseId: '1', name: '合成列用途案件' }} client={client}
    scopeSignal={new AbortController().signal} onClose={vi.fn()} onImported={imported} />);
  fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], preview.filename)] } });
  return imported;
}
const row = (heading: string) => within(screen.getByLabelText('字段映射，可上下左右滚动')).getByText(heading).closest('tr')!;

describe('columns the background models suggest', () => {
  it('shows what the original writes in the column, and claims no check', async () => {
    const client = clientFor([{ pending: 0, decisions: [decision('model_header_choice')] }]);
    client.columnValues = vi.fn(async () => ({ revision, columns: [{ position, values: [
      { source_row: 2, value: 'SYN-0001', excerpt: false }, { source_row: 5, value: 'SYN-LONG', excerpt: true }] }] }));
    show(client);
    await screen.findByText('SYN-0001', {}, { timeout: 2500 });
    expect(client.columnValues).toHaveBeenCalledWith(preview.import_id, revision, [position], expect.any(AbortSignal));
    expect(client.columnValues).toHaveBeenCalledTimes(1);
    const cells = row(columns[1]);
    expect(within(cells).getAllByRole('listitem').map(item => item.textContent)).toEqual(['第 2 行SYN-0001', '第 5 行SYN-LONG…']);
    expect(within(cells).getByRole('checkbox', { description: /^建议 · 待确认 第 2 行 ?SYN-0001 ?第 5 行 ?SYN-LONG…$/ })).toBeTruthy();
    expect(cells.textContent).not.toMatch(/已识别|已确认|已判|已核|核对/);
    expect(client.commit).not.toHaveBeenCalled();
  });

  it('asks again for values a read failed on or left out, and never for those it has', async () => {
    const other = `${revision.slice(0, 12)}:0:1:direction`;
    const client = clientFor([{ pending: 0, decisions: [decision('model_header_choice'),
      { ...decision('model_header_choice'), position: other, field: 'direction', column: 1 }] }]);
    const read = (at: string, value: string) => ({ position: at, values: [{ source_row: 2, value, excerpt: false }] });
    const answers = [() => { throw new Error('synthetic'); }, () => [], () => [read(position, 'SYN-0001')], () => [read(other, 'SYN-入')]];
    let call = 0;
    client.columnValues = vi.fn(async () => ({ revision, columns: answers[call++]!() }));
    show(client);
    await screen.findByText('SYN-0001', {}, { timeout: 12000 });
    await waitFor(() => expect(client.columnValues).toHaveBeenCalledTimes(4));
    expect(vi.mocked(client.columnValues).mock.calls.map(args => args[2])).toEqual(
      [[position, other], [position, other], [position, other], [other]]);
  }, 20000);

  it('keeps the suggestion where the values cannot be read', async () => {
    const client = clientFor([{ pending: 0, decisions: [decision('model_header_choice')] }]);
    client.columnValues = vi.fn(async () => { throw new Error('synthetic'); });
    show(client);
    await screen.findByText('建议 · 待确认', {}, { timeout: 2500 });
    await waitFor(() => expect(client.columnValues).toHaveBeenCalled());
    expect(within(row(columns[1])).queryByRole('list')).toBeNull();
    expect(within(row(columns[1])).getByRole('checkbox', { description: '建议 · 待确认' })).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('breathes while they decide, shows the suggestion at its column to confirm, and confirms all in one repreview', async () => {
    const client = clientFor([{ pending: 1 }, { pending: 0, decisions: [decision('model_header_choice')] }]);
    show(client);
    expect((await screen.findByText('正在识别 1 个字段')).getAttribute('role')).toBe('status');
    await screen.findByText('建议 · 待确认', {}, { timeout: 2500 });
    expect(row(columns[1]).textContent).toContain('建议 · 待确认');
    expect(within(row(columns[1])).getByRole('checkbox', { description: '建议 · 待确认' })).toBeTruthy();
    expect(row(columns[1]).textContent).toContain('本方账号');
    expect(row(columns[1]).textContent).not.toMatch(/已识别|已确认|已判/);
    expect(row(columns[1]).querySelector('.ft-column-pending')).toBeNull();
    expect(screen.getByText(/已识别 2 \/ 3 个字段/)).toBeTruthy();
    expect(screen.queryByText('正在识别 1 个字段')).toBeNull();
    expect(row(columns[0]).textContent).toContain('已识别');
    expect(client.commit).not.toHaveBeenCalled();
    expect((screen.getByRole('button', { name: '确认所选（0）' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: /本方账号，表头第 1 行第 2 列/ }));
    fireEvent.click(screen.getByRole('button', { name: '确认所选（1）' }));
    await waitFor(() => expect(row(columns[1]).textContent).toContain('已识别'));
    expect(client.repreview).toHaveBeenCalledWith(preview.import_id, { mode: 'B', mapping: preview.mapping, ready_revision: revision,
      column_decisions: [{ receipt_id: position, confirmed_by_user: true }] }, expect.any(AbortSignal));
    expect(screen.queryByRole('button', { name: /确认所选/ })).toBeNull();
    expect(client.commit).not.toHaveBeenCalled();
  });

  it('confirms two distinct suggestions in this table in one preview without submitting it', async () => {
    const second = { ...decision('model_header_choice'), position: position.replace('self_account', 'counter_name'),
      column: 4, field: 'counter_name' as const };
    const client = clientFor([{ pending: 0, decisions: [decision('model_header_choice'), second] }]);
    const headings = [...columns, 'SYN-对端'];
    const base = summary(preview.mapping);
    client.preview = vi.fn(async () => ({ ...preview, columns: headings, column_questions: 2,
      table_summary: { ...base, documents: [{ ...base.documents[0], columns: headings }] } }) as unknown as ImportPreview);
    show(client);
    fireEvent.click(await screen.findByRole('button', { name: '全部确认并预览（2）' }));
    await waitFor(() => expect(client.repreview).toHaveBeenCalledTimes(1));
    expect(client.repreview).toHaveBeenCalledWith(preview.import_id, { mode: 'B', mapping: preview.mapping,
      ready_revision: revision, column_decisions: [position, second.position].map(receipt_id => ({
        receipt_id, confirmed_by_user: true })) }, expect.any(AbortSignal));
    expect(client.commit).not.toHaveBeenCalled();
  });

  it('keeps competing uses of one source column as an explicit choice', async () => {
    const first = decision('model_header_choice');
    const client = clientFor([{ pending: 0, decisions: [first,
      { ...first, position: position.replace('self_account', 'counter_name'), field: 'counter_name' }] }]);
    show(client);
    await screen.findByRole('button', { name: '确认所选（0）' });
    expect(screen.queryByRole('button', { name: /全部确认/ })).toBeNull();
    expect(client.repreview).not.toHaveBeenCalled();
  });

  it('names a column prefilled from the user\'s own earlier confirmation as such', async () => {
    const client = clientFor([{ pending: 0, decisions: [decision('remembered_confirmation')] }]);
    show(client);
    await waitFor(() => expect(row(columns[1]).textContent).toContain('上次确认 · 待确认'));
    expect(row(columns[1]).querySelector('.ft-column-pending')).toBeNull();
    expect(screen.getByRole('button', { name: '确认所选（0）' })).toBeTruthy();
  });

  it('names what a table without a counted row still lacks, until its column is chosen', async () => {
    const client = clientFor([{}]);
    client.repreview = vi.fn(async () => ({ ...confirmed, table_summary: { ...confirmed.table_summary!, accepted: 2, unresolved: 0 } }) as ImportPreview);
    show(client);
    expect(await screen.findByText('尚缺本方账号，整表未计入。请指出所在的列；原件没有写明时不能入账。')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('映射本方账号'), { target: { value: columns[1] } });
    fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
    await waitFor(() => expect(client.repreview).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByText(/^尚缺/)).toBeNull());
  });

  it.each([['invalid_direction', 0], ['auxiliary_table', 0], ['csv_physical_source_only', 0], ['unknown_table', 1]])(
    'asks for a column only where the rows wait for one: %s', async (reason, lines) => {
      const client = clientFor([{}]);
      client.preview = vi.fn(async () => ({ ...preview, table_summary: { ...preview.table_summary!, reason_counts: { [reason]: 2 } } }) as ImportPreview);
      show(client);
      await screen.findByLabelText('映射本方账号');
      // The line is held back while the models are asked, and the selects are there before their answer.
      await waitFor(() => expect(client.columnDecisions).toHaveBeenCalled());
      await waitFor(() => expect(screen.queryByText(/正在识别/)).toBeNull());
      expect(screen.queryAllByText(/^尚缺/)).toHaveLength(lines);
    });

  it('says that no amount column was recognised where the service keeps only the direction marks, and offers no choice it refuses', async () => {
    const client = clientFor([{}]);
    client.preview = vi.fn(async () => ({ ...preview, mapping: {}, table_summary: { ...preview.table_summary!, accepted: 0, profile: 'funds-trace-table-v175',
      reason_counts: { csv_physical_source_only: 2 } } }) as ImportPreview);
    show(client);
    expect(await screen.findByText('未识别到交易金额列，整表未计入，这类表暂不能手工指定列。')).toBeTruthy();
    expect(screen.queryByText('调整字段映射')).toBeNull();
    cleanup();
    const earlier = client.preview;
    client.preview = vi.fn(async (...args: Parameters<typeof earlier>) => ({ ...await earlier(...args), columns: ['交易时间', '交易金额(元)'] }) as ImportPreview);
    show(client);
    await screen.findAllByText(/^字段映射/);
    expect(screen.queryByText(/^未识别到交易金额列/)).toBeNull();
  });

  it('shows the headings of a table that names no money, and says so', async () => {
    const client = clientFor([{}]);
    const heading_without_money = { row: 1, columns: ['交易时间', '本方账号', '', '收付标志'] };
    client.preview = vi.fn(async () => ({ ...preview, columns: [], mapping: {}, table_summary: { ...preview.table_summary!, accepted: 0,
      reason_counts: { unknown_table: 3 }, mapping_evidence: [],
      documents: [{ member_path: 'table.csv', header_row: null, columns: [], heading_without_money }] } }) as ImportPreview);
    show(client);
    expect(await screen.findByText('未识别到交易金额列，整表未计入，这类表暂不能手工指定列。')).toBeTruthy();
    expect(screen.getByText('表头第 1 行')).toBeTruthy();
    for (const name of ['交易时间', '本方账号', '收付标志']) expect(screen.getAllByText(name).some(cell => /未映射$/.test(cell.closest('tr')?.textContent ?? ''))).toBe(true);
    expect(screen.queryByText(/未能唯一识别|未能识别表头|来源未提供|调整字段映射/)).toBeNull();
  });

  it('shows nothing new when the models name no column', async () => {
    const client = clientFor([{ pending: 0 }]);
    show(client);
    await waitFor(() => expect(client.columnDecisions).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByText(/正在识别/)).toBeNull());
    expect(row(columns[1]).textContent).toContain('未映射');
    expect(screen.queryByRole('button', { name: /确认所选/ })).toBeNull();
  });
});

function expectRecognizedLikeRule(heading: string) {
  const target = row(heading);
  const status = (element: HTMLElement) => element.querySelector('td:last-child')!;
  expect(status(target).getAttribute('data-tone')).toBe('success');
  expect(within(target).getByText('已识别').outerHTML).toBe(within(row(columns[0])).getByText('已识别').outerHTML);
  expect(target.querySelector('.ft-column-pending, .ft-column-thinking, input[type=checkbox]')).toBeNull();
  expect(document.body.textContent).not.toMatch(/模型|智能映射|model_agreed|model_verified|rule_verified|three_vote/);
  expect(screen.queryByTitle(/模型|智能映射|三票/)).toBeNull();
  expect(screen.getByText(/已识别 3 \/ 3 个字段/)).toBeTruthy();
}

it.each(['model_verified', 'rule_verified', 'model_agreed'])('uses the applied mapping evidence even without a live decision (%s)', async basis => {
  const client = clientFor([{ planned: true, decisions: [] }]);
  client.preview = vi.fn(async () => ({ ...confirmed, table_summary: { ...confirmed.table_summary!,
    mapping_evidence: confirmed.table_summary!.mapping_evidence!.map(entry =>
      entry.field === 'self_account' ? { ...entry, basis } : entry) } }));
  show(client);
  await screen.findByText(/已识别 3 \/ 3 个字段/);
  expectRecognizedLikeRule(columns[1]);
  expect(within(row(columns[1])).queryByRole('button', { name: /撤回这项/ })).toBeNull();
  expect(client.commit).not.toHaveBeenCalled();
});

it('keeps an earlier frozen receipt without current mapping evidence out of the identified fields', async () => {
  const frozen = { ...decision('model_header_choice'), status: 'frozen' as const, proof: { kind: 'three_vote_agreement' } };
  const client = clientFor([{ planned: true, decisions: [frozen] }]);
  show(client);
  await waitFor(() => expect(client.columnDecisions).toHaveBeenCalled());
  expect(row(columns[1]).textContent).toContain('未映射');
  expect(screen.getByText(/已识别 2 \/ 3 个字段/)).toBeTruthy();
  expect(screen.queryByRole('button', { name: /撤回这项/ })).toBeNull();
});

describe('a column the whole-column check adopted by itself', () => {
  const receipt = { ...decision('model_header_choice'), basis: 'rule_column_proof' as const, status: 'frozen' as const, model: 'rule',
    proof: { kind: 'assessed_column', level: 'assessed' } };
  const evidence = { ...confirmed, column_questions: 0, table_summary: { ...confirmed.table_summary!,
    mapping_evidence: confirmed.table_summary!.mapping_evidence!.map(entry =>
      entry.field === 'self_account' ? { ...entry, basis: 'rule_verified' } : entry) } } as ImportPreview;

  it.each([true, false])('reads as the adjacent rule and can be withdrawn, with a plan published or not (%s)', async planned => {
    const client = clientFor([{ planned, pending: 0, decisions: [receipt] }]);
    client.preview = vi.fn(async () => evidence);
    client.repreview = vi.fn(async () => preview);
    show(client);
    const withdraw = await within(await waitFor(() => row(columns[1]))).findByRole('button', { name: /撤回这项/ });
    expectRecognizedLikeRule(columns[1]);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(client.columnDecisions).toHaveBeenCalledTimes(1);
    fireEvent.click(withdraw);
    await waitFor(() => expect(client.repreview).toHaveBeenCalledWith(preview.import_id, { mode: 'B', mapping: preview.mapping, ready_revision: revision,
      column_decisions: [{ receipt_id: position, rejected_by_user: true }] }, expect.any(AbortSignal)));
  });

  it('offers no withdrawal of a column the balances proved', async () => {
    const client = clientFor([{ planned: true, pending: 0, decisions: [{ ...receipt, basis: 'rule_balance_chain' as const,
      proof: { kind: 'balance_chain' } }] }]);
    client.preview = vi.fn(async () => evidence);
    show(client);
    await waitFor(() => expect(client.columnDecisions).toHaveBeenCalled());
    expectRecognizedLikeRule(columns[1]);
    expect(within(row(columns[1])).queryByRole('button', { name: /撤回这项/ })).toBeNull();
  });
});

describe('columns mapped by the models\' agreement', () => {
  it('presents a historical frozen agreement like the adjacent rule and still allows withdrawal', async () => {
    const adopted = { ...confirmed, table_summary: { ...confirmed.table_summary!, mapping_evidence: [
      ...(confirmed.table_summary!.mapping_evidence ?? []).filter(entry => entry.field !== 'self_account'),
      { member_path: 'table.csv', header_row: '1', field: 'self_account', column: columns[1], column_index: '2', basis: 'model_agreed',
        candidate_count: '1' }] } } as unknown as ImportPreview;
    const frozen = { ...decision('model_header_choice'), status: 'frozen' as const, proof: { kind: 'three_vote_agreement' },
      scope: { ...decision('model_header_choice').scope, preview_revision: 'b'.repeat(32) } };
    const client = clientFor([{ pending: 0, decisions: [frozen] }]);
    client.preview = vi.fn(async () => ({ ...adopted, column_questions: 0 }) as ImportPreview);
    client.repreview = vi.fn(async () => preview);
    show(client);
    await waitFor(() => expectRecognizedLikeRule(columns[1]));
    expect(row(columns[1]).textContent).not.toContain('待确认');
    const withdraw = await within(row(columns[1])).findByRole('button', { name: /撤回这项/ });
    expectRecognizedLikeRule(columns[1]);
    fireEvent.click(withdraw);
    await waitFor(() => expect(client.repreview).toHaveBeenCalledWith(preview.import_id, { mode: 'B', mapping: preview.mapping, ready_revision: revision,
      column_decisions: [{ receipt_id: position, rejected_by_user: true }] }, expect.any(AbortSignal)));
  });
});

test('an adopted summary is mapped once and can be withdrawn before committing', async () => {
  const next = 'b'.repeat(32);
  const receipt = `${revision.slice(0, 12)}:0:1:c2`;
  const proposed = { ...decision('model_header_choice'), position: receipt, field: 'summary' as const,
    admission: 'auto' as const, gate: { threshold_basis: 'calibrated_unit' }, agreement: { admitted: true },
    proof: { kind: 'assessed_column', level: 'assessed', calibration_sha256: 'f'.repeat(64) } };
  const client = clientFor([
    { planned: true, pending: 0, decisions: [proposed], questions: [{
      member_path: 'table.csv', header_row: 1, column: 2, field: 'C2', position: receipt, state: 'decided',
      reason: null, reason_class: null }] },
    { revision: next, planned: true, pending: 0, decisions: [{ ...proposed, status: 'frozen' }] },
  ]);
  vi.mocked(client.preview).mockResolvedValue({ ...preview, automatic: false });
  const evidence = { ...summary({ summary: columns[1] }).mapping_evidence[0], basis: 'model_verified' };
  const revised = { ...preview, column_questions: 0, ready_evidence: { ...preview.ready_evidence!, revision: next },
    table_summary: { ...preview.table_summary!, mapping_evidence: [...preview.table_summary!.mapping_evidence!, evidence] } };
  vi.mocked(client.repreview).mockResolvedValueOnce(revised as ImportPreview);
  show(client);
  await waitFor(() => expect(client.repreview).toHaveBeenCalledTimes(1));
  expect(client.repreview).toHaveBeenCalledWith(preview.import_id, { mode: 'B', mapping: preview.mapping,
    ready_revision: revision, column_decisions: [{ receipt_id: receipt, confirmed_by_user: false }] }, expect.any(AbortSignal));
  await waitFor(() => expectRecognizedLikeRule(columns[1]));
  expect(screen.queryByTitle('三模型一致采用')).toBeNull();
  fireEvent.click(await within(row(columns[1])).findByRole('button', { name: /撤回这项/ }));
  await waitFor(() => expect(client.repreview).toHaveBeenLastCalledWith(preview.import_id, { mode: 'B',
    mapping: preview.mapping, ready_revision: next, column_decisions: [{ receipt_id: receipt, rejected_by_user: true }] },
    expect.any(AbortSignal)));
  expect(client.commit).not.toHaveBeenCalled();
});

describe('which suggestions start ticked', () => {
  it('offers identity fields without ticking any and prevents using a column twice', async () => {
    const name = { ...decision('model_header_choice'), field: 'counter_name', column: 2, position: `${revision.slice(0, 12)}:0:1:counter_name` };
    const client = clientFor([{ pending: 0, decisions: [decision('model_header_choice'), name] as ColumnSuggestions['decisions'] }]);
    show(client);
    const own = await screen.findByRole<HTMLInputElement>('checkbox', { name: /本方账号，表头第 1 行第 2 列/ });
    const counter = screen.getByRole<HTMLInputElement>('checkbox', { name: /对手户名/ });
    expect(own.checked || counter.checked).toBe(false);
    fireEvent.click(own);
    fireEvent.click(counter);
    expect(own.checked).toBe(false);
    expect(counter.checked).toBe(true);
    expect(screen.getByRole('button', { name: '确认所选（1）' })).toBeTruthy();
    fireEvent.click(counter);
    expect(screen.getByRole<HTMLButtonElement>('button', { name: '确认所选（0）' }).disabled).toBe(true);
  });
});

it('tracks the original question through a retry even with a prior receipt, then lets the user choose another mapping', async () => {
  const cell = { position, member_path: 'table.csv', header_row: 1, field: 'self_account' as const };
  const client = clientFor([
    { questions: [{ ...cell, state: 'undecided', reason_class: 'unfinished', reason: 'runtime_failed' }] },
    { pending: 0, questions: [{ ...cell, state: 'deciding' }] },
    { pending: 0, questions: [{ ...cell, state: 'decided' }], decisions: [decision('model_header_choice')] },
  ]);
  client.askColumn = vi.fn(async () => ({ queued: true }));
  show(client);
  const retry = await screen.findByRole('button', { name: '重新判断本方账号' });
  expect(retry.closest('td')?.dataset.reason).toBe('runtime_failed');
  fireEvent.click(retry);
  expect(client.askColumn).toHaveBeenCalledWith(preview.import_id, { revision, member_path: 'table.csv', header_row: 1,
    field: 'self_account' }, expect.any(AbortSignal));
  expect(screen.getByText('判断中').closest('tr')?.querySelector('.ft-column-pending')).toBeNull();
  await screen.findByText('建议 · 待确认', {}, { timeout: 2500 });
  fireEvent.click(screen.getByRole('button', { name: '改选本方账号' }));
  const select = screen.getByLabelText('映射本方账号');
  expect(document.activeElement).toBe(select);
  fireEvent.change(select, { target: { value: columns[0] } });
  expect(screen.queryByText('建议 · 待确认')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
  await waitFor(() => expect(client.repreview).toHaveBeenCalledWith(preview.import_id, {
    mode: 'B', mapping: { ...preview.mapping, self_account: columns[0] }, ready_revision: revision }, expect.any(AbortSignal)));
});

it('keeps a duplicate heading distinct, ignores withdrawn decisions and requires confirmation before import', async () => {
  const old = { ...decision('model_header_choice'), column: 1, position: 'old', status: 'rejected' as const };
  const client = clientFor([{ decisions: [old, decision('model_header_choice')] }]);
  const headings = [columns[1], columns[1], columns[2]];
  client.preview = vi.fn(async () => ({ ...preview, columns: headings, table_summary: { ...preview.table_summary!,
    documents: [{ member_path: 'table.csv', header_row: 1, columns: headings }],
    mapping_evidence: [{ member_path: 'table.csv', header_row: '1', field: 'counter_account',
      column: columns[1], column_index: '1', basis: 'header_alias' }] } }));
  show(client);
  const check = await screen.findByRole('checkbox', { name: /本方账号，表头第 1 行第 2 列/ });
  expect(screen.getAllByRole('checkbox')).toHaveLength(1);
  fireEvent.click(check);
  const start = screen.getByRole<HTMLButtonElement>('button', { name: '开始导入' });
  expect(start.disabled).toBe(true);
  fireEvent.click(check);
  expect(start.disabled).toBe(false);
  expect(client.commit).not.toHaveBeenCalled();
});

it('undoes a confirmed mapping by omitting the field and refreshing that revision', async () => {
  const client = clientFor([]);
  const manual = { ...confirmed, mapping: { ...preview.mapping, self_account: columns[1] }, table_summary: { ...confirmed.table_summary!,
    mapping_evidence: confirmed.table_summary!.mapping_evidence!.map(row => row.field === 'self_account' ? { ...row, basis: 'manual_override' } : row) } };
  client.preview = vi.fn(async () => manual);
  client.repreview = vi.fn(async () => preview);
  show(client);
  fireEvent.click(await screen.findByRole('button', { name: /撤销确认，本方账号/ }));
  fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
  await waitFor(() => expect(client.repreview).toHaveBeenCalledWith(preview.import_id,
    { mode: 'B', mapping: preview.mapping, ready_revision: revision }, expect.any(AbortSignal)));
  expect(client.commit).not.toHaveBeenCalled();
});

describe('unverified names in query annotations', () => {
  const title = '姓名(查询条件)';
  const headings = [columns[0], title, columns[2]];
  function withQuery(rowNumber = 1, manual = true) {
    return { ...preview, columns: headings, column_questions: 0, table_summary: { ...preview.table_summary!,
      documents: [{ member_path: 'table.csv', header_row: 1, header_rows: rowNumber === 1 ? [1] : [1, rowNumber],
        columns: headings, pending_mapping: [{ field: 'self_name', reason_code: 'query_name_unverified', manual_choice: manual,
          cells: [{ row: rowNumber, column: 2, value: rowNumber === 1 ? title : '查询对象名称' }] }] }] } };
  }

  it('points at an empty selector and asks for a current repreview only after the user chooses a column', async () => {
    const client = clientFor([]);
    const source = withQuery();
    client.preview = vi.fn(async () => source);
    client.repreview = vi.fn(async () => ({ ...source, mapping: { ...source.mapping, self_name: title },
      table_summary: { ...source.table_summary, documents: [{ member_path: 'table.csv', header_row: 1, columns: headings }],
        mapping_evidence: [...source.table_summary.mapping_evidence!, { member_path: 'table.csv', field: 'self_name',
          column: title, column_index: '2', header_row: '1', basis: 'manual_override' }] } }));
    show(client);
    const edit = await screen.findByRole('button', { name: '改选本方户名，表头第 1 行第 2 列' });
    expect(row(title).textContent).toContain('本方户名待核');
    expect(row(title).textContent).not.toContain('已识别');
    expect(within(row(title)).queryByRole('checkbox')).toBeNull();
    fireEvent.click(edit);
    const select = screen.getByLabelText<HTMLSelectElement>('映射本方户名');
    expect(document.activeElement).toBe(select);
    expect(select.value).toBe('');
    expect(client.repreview).not.toHaveBeenCalled();
    fireEvent.change(select, { target: { value: title } });
    fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
    await waitFor(() => expect(client.repreview).toHaveBeenCalledWith(preview.import_id, {
      mode: 'B', mapping: { ...preview.mapping, self_name: title }, ready_revision: revision }, expect.any(AbortSignal)));
    await waitFor(() => expect(row(title).textContent).toContain('已确认'));
    expect(screen.queryByText('本方户名待核')).toBeNull();
    expect(client.commit).not.toHaveBeenCalled();
  });

  it('locates a later region without attaching its choice to the first heading or to the file-wide editor', async () => {
    const client = clientFor([]);
    client.preview = vi.fn(async () => withQuery(5));
    show(client);
    await screen.findByText('表头第 5 行第 2 列');
    expect(row('查询对象名称').textContent).toContain('未作本方户名');
    expect(row(title).textContent).toContain('未映射');
    expect(screen.queryByRole('button', { name: /改选本方户名/ })).toBeNull();
  });

  it('keeps a restricted annotation read-only', async () => {
    const client = clientFor([]);
    client.preview = vi.fn(async () => withQuery(1, false));
    show(client);
    await screen.findByText('未作本方户名');
    expect(screen.queryByRole('button', { name: /改选本方户名/ })).toBeNull();
  });
});

it('shows a later physical column without borrowing a label or edit control from the first region', async () => {
  const later = { ...decision('model_header_choice'), position: 'later', field: 'counter_name' as const,
    scope: { ...decision('model_header_choice').scope, header_row: 10, region_last_row: 15 } };
  const hold = { position: 'later-identity', member_path: 'table.csv', header_row: 10, field: 'self_name' as const,
    state: 'undecided' as const, reason: 'first_disagree', reason_class: 'unfinished' as const };
  const client = clientFor([{ decisions: [later], questions: [hold] }]);
  client.preview = vi.fn(async () => ({ ...preview, table_summary: { ...preview.table_summary!,
    documents: [{ member_path: 'table.csv', header_row: 1, header_rows: [1, 10], columns,
      region_columns: { '10': ['交易时间', '合成对端', '金额'] } }] } }));
  show(client);
  const check = await screen.findByRole('checkbox', { name: /对手户名，表头第 10 行第 2 列/ });
  expect(row('合成对端').contains(check)).toBe(true);
  expect(row(columns[1]).textContent).not.toContain('待确认');
  expect(screen.queryByRole('button', { name: /改选对手户名|改选本方户名/ })).toBeNull();
  const noColumn = screen.getByText('表头第 10 行').closest('tr')!;
  expect(noColumn.cells[1].textContent).toBe('—');
  expect(noColumn.cells[2].textContent).toContain('本方户名');
  expect(noColumn.querySelectorAll('.ft-column-pending')).toHaveLength(1);
  fireEvent.click(check);
  expect(screen.getByRole('button', { name: '确认所选（1）' })).toBeTruthy();
});

it('reopens an automatically imported single table for review without adopting a new field', async () => {
  const client = clientFor([]);
  const source = { ...preview, column_questions: 0, automatic: true };
  client.preview = vi.fn(async () => source);
  client.job = vi.fn(async () => ({ case_id: '1', import_id: preview.import_id, stage: 'done', source_available: true,
    result: { ok: 2, batch_id: '45', source_id: preview.import_id, table_summary: source.table_summary } })) as unknown as FundsCaseClientV1['job'];
  client.previewLateColumns = vi.fn(async () => ({ committed: false, import_id: 'next', changed: [],
    preview: { ...preview, automatic: false, import_id: 'next', column_questions: 0, ready_evidence: { revision: 'b'.repeat(32), all_regions_sampled: true, scopes: [] } } })) as FundsCaseClientV1['previewLateColumns'];
  show(client);
  fireEvent.click(await screen.findByRole('button', { name: '重新核对字段' }));
  await screen.findByText(/确认导入后将替换原批次 45/);
  expect(client.previewLateColumns).toHaveBeenCalledWith(preview.import_id,
    { manual_review: true, preview_only: true, ready_revision: revision }, expect.any(AbortSignal));
  expect(client.commit).toHaveBeenCalledTimes(1);
  expect(client.repreview).not.toHaveBeenCalled();
});

it.each([['model_verified', true], ['header_alias', false]])(
  'offers another look at any column adopted unaided once its confirmed import is done (%s)', async (basis, offered) => {
    const client = clientFor([{ planned: true, decisions: [] }]);
    const source = { ...confirmed, table_summary: { ...confirmed.table_summary!,
      mapping_evidence: confirmed.table_summary!.mapping_evidence!.map(entry =>
        entry.field === 'self_account' ? { ...entry, basis } : entry) } };
    client.preview = vi.fn(async () => source);
    client.job = vi.fn(async () => ({ case_id: '1', import_id: preview.import_id, stage: 'done', source_available: true,
      result: { ok: 2, batch_id: '45', source_id: preview.import_id, table_summary: source.table_summary } })) as unknown as FundsCaseClientV1['job'];
    client.previewLateColumns = vi.fn();
    const imported = show(client);
    await screen.findByText(/已识别 3 \/ 3 个字段/);
    fireEvent.click(screen.getByRole('button', { name: '开始导入' }));
    await waitFor(() => expect(imported).toHaveBeenCalledTimes(1));
    if (offered) await screen.findByRole('button', { name: '重新核对字段' });
    else expect(screen.queryByRole('button', { name: '重新核对字段' })).toBeNull();
  });

it('does not present an old later-region suggestion under a first-region label', async () => {
  const later = { ...decision('model_header_choice'), position: 'old-later', field: 'counter_name' as const,
    scope: { ...decision('model_header_choice').scope, header_row: 4, region_last_row: 9 } };
  const client = clientFor([{ decisions: [later] }]);
  client.preview = vi.fn(async () => ({ ...preview, table_summary: { ...preview.table_summary!,
    documents: [{ member_path: 'table.csv', header_row: 1, header_rows: [1, 4], columns }] } }));
  show(client);
  const slot = (await screen.findByText('表头第 4 行第 2 列')).closest('tr')!;
  expect(slot.textContent).not.toContain(columns[1]);
  expect(slot.textContent).toContain('建议用途为对手户名，列名待核');
  expect(slot.querySelector('td:nth-child(2)')?.textContent).toBe('—');
  expect(within(slot).queryByRole('checkbox')).toBeNull();
  expect(screen.queryByRole('button', { name: /确认所选/ })).toBeNull();
});

it('recognizes an explicitly repeated heading row without sharing its selection', async () => {
  const later = { ...decision('model_header_choice'), position: 'repeat', field: 'counter_name' as const,
    scope: { ...decision('model_header_choice').scope, header_row: 4, region_last_row: 9 } };
  const client = clientFor([{ decisions: [later] }]);
  client.preview = vi.fn(async () => ({ ...preview, table_summary: { ...preview.table_summary!,
    documents: [{ member_path: 'table.csv', header_row: 1, header_rows: [1, 4], columns,
      region_columns: { '4': 'same_as_first' } }] } }));
  show(client);
  const offered = await screen.findByRole('checkbox', { name: /对手户名，表头第 4 行第 2 列/ });
  expect(offered.closest('tr')!.textContent).toContain(columns[1]);
  expect(screen.getAllByRole('checkbox')).toHaveLength(1);
});

it.each(['runtime_failed', 'investigation_unserved'])(
  'places an unfinished %s retry on the original column and stops polling after publication', async reason => {
  const cell = { position: 'source:0:1:c2', field: 'C2', column: 2, header_row: 1, member_path: 'table.csv' };
  const client = clientFor([
    { planned: true, questions: [{ ...cell, state: 'undecided', reason_class: 'unfinished', reason }] },
    { planned: true, questions: [{ ...cell, state: 'undecided', reason_class: 'improvable', reason: 'new_column_suggested' }] },
  ]);
  client.preview = vi.fn(async () => ({ ...preview, column_questions: 45 }));
  client.askColumn = vi.fn(async () => ({ queued: true }));
  show(client);
  const retry = await screen.findByRole('button', { name: '重新判断第 2 列' });
  expect(retry.closest('tr')).toBe(row(columns[1]));
  expect(retry.closest('.ft-column-pending')).toBeTruthy();
  expect(screen.queryByText(/正在识别/)).toBeNull();
  fireEvent.click(retry);
  expect(client.askColumn).toHaveBeenCalledWith(preview.import_id, { revision, member_path: 'table.csv', header_row: 1,
    field: 'C2' }, expect.any(AbortSignal));
  expect(row(columns[1]).querySelector('.ft-column-pending')).toBeNull();
  expect(row(columns[1]).textContent).toContain('判断中');
  await screen.findByText(/建议保留为新增列/);
  expect(row(columns[1]).querySelectorAll('.ft-column-pending')).toHaveLength(1);
  expect(row(columns[1]).querySelector('td:nth-child(2)')?.textContent).toBe('—');
  expect(row(columns[0]).querySelector('.ft-column-pending')).toBeNull();
  expect(row(columns[1]).textContent).toContain('建议保留为新增列');
  expect(row(columns[0]).textContent).not.toContain('待核');
  expect(client.commit).not.toHaveBeenCalled();
});

it('shows a retry for an unavailable runtime without counting model work during upload', async () => {
  const client = clientFor([{ planned: false, questions: [] }, { planned: true, questions: [
    { position: 'cell-c2', member_path: 'table.csv', header_row: 1, field: 'C2', column: 2,
      state: 'undecided', reason_class: 'unfinished', reason: 'model_not_enabled' },
  ] }]);
  client.preview = vi.fn(async () => ({ ...preview, column_questions: 0, column_review_positions: 1 }));
  client.askColumn = vi.fn(async () => ({ queued: true }));
  show(client);
  const retry = await screen.findByRole('button', { name: '重新判断第 2 列' }, { timeout: 3000 });
  expect(retry.closest('tr')).toBe(row(columns[1]));
  expect(retry.closest('td')?.dataset.reason).toBe('model_not_enabled');
  // Nothing will finish by itself without the models.
  expect(retry.closest('td')?.textContent).toContain('判断模型未启用，请改选');
  expect(screen.queryByText(/尚未查完/)).toBeNull();
  expect(screen.queryByText(/正在识别/)).toBeNull();
});

it('opens the separate time selector for a suggested time-of-day column', async () => {
  const time = { ...decision('model_header_choice'), field: 'time_part' as const, position: 'source:0:1:c2' };
  const client = clientFor([{ planned: true, decisions: [time] }]);
  show(client);
  fireEvent.click(await screen.findByRole('button', { name: '改选交易时刻' }));
  const clock = screen.getByLabelText('映射时间补充');
  expect(document.activeElement).toBe(clock);
  fireEvent.change(clock, { target: { value: columns[1] } });
  fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
  await waitFor(() => expect(client.repreview).toHaveBeenCalledWith(preview.import_id,
    expect.objectContaining({ mapping: { ...preview.mapping, time_part: columns[1] } }), expect.any(AbortSignal)));
  expect(client.commit).not.toHaveBeenCalled();
});

it.each([['missing_direction', 'B', '映射收支方向'], ['invalid_direction', 'B', '映射收支方向'], ['missing_identity', 'B', '映射本方账号'],
  ['missing_identity', 'A', '映射付款账号']] as const)('opens the item still missing for a question about a column: %s, %s', async (reason, mode, label) => {
  const client = clientFor([{ planned: true, questions: [{ position: 'c2', member_path: 'table.csv', header_row: 1, field: 'C2', column: 2,
    state: 'undecided', reason: 'no_agreement', reason_class: 'improvable' }] }]);
  client.preview = vi.fn(async () => ({ ...preview, mode, table_summary: { ...preview.table_summary!, reason_counts: { [reason]: 2 } } }) as ImportPreview);
  show(client);
  fireEvent.click(await screen.findByRole('button', { name: '改选第 2 列' }));
  expect(document.activeElement).toBe(screen.getByLabelText(label));
});

it.each(['表前', '文件名', '工作表名'])('locates unresolved ownership in %s without guessing a column', async source => {
  const values = ['0000222233334444', '0000555566667777'];
  const cells = values.map((value, i) => source === '表前' ? { value, row: i + 1, column: 2 - i } : { value, source });
  const held = { field: 'self_account', cells };
  const doc = { member_path: 'table.csv', header_row: 3, header_rows: [3], columns, pending_mapping: [held] };
  const client = clientFor([{ planned: true, questions: [{ member_path: 'table.csv', header_row: 3, position,
    field: 'self_account', state: 'undecided', reason: 'field_rule_only', reason_class: 'improvable' }] }]);
  client.preview = vi.fn(async () => ({ ...preview, table_summary: { ...preview.table_summary!, mapping_evidence: [], documents: [doc] } }));
  show(client);
  await waitFor(() => expect(client.columnDecisions).toHaveBeenCalled());
  const target = (await screen.findByText(/0000222233334444/)).closest('tr')!;
  expect(target.cells[0].textContent).toContain(values[1]);
  for (const label of source === '表前' ? ['第 1 行第 2 列', '第 2 行第 1 列'] : [source]) expect(target.cells[0].textContent).toContain(label);
  expect(target.cells[1].textContent).toBe('—');
  expect(target.cells[2].textContent).toContain('本方账号');
  expect(document.querySelectorAll('.ft-column-pending')).toHaveLength(1);
  expect(screen.getByRole('button', { name: '改选本方账号' }).closest('tr')).toBe(target);
  expect(within(target).queryByRole('checkbox')).toBeNull();
  expect(client.commit).not.toHaveBeenCalled();
});

it('shows a withdrawn receipt with readable evidence and no internal basis codes', async () => {
  const client = clientFor([]);
  const summaryData = summary({ self_name: columns[0], amount: columns[2] });
  const proof = summaryData.mapping_evidence;
  proof[0].basis = 'matched_query_account_name';
  proof[1].basis = 'old_unknown_basis';
  const source = { ...preview, surface: 'v1', stage: 'done', source_available: true, request: { ready_revision: revision },
    result: { ok: 2, source_id: preview.import_id, batch_id: '42', table_summary: summaryData } };
  client.job = vi.fn(async () => ({ ...source, withdrawn: true })) as unknown as FundsCaseClientV1['job'];
  client.importFundsReport = vi.fn();
  render(<ImportDialog target={{ caseId: '1', name: '合成' }} client={client} scopeSignal={new AbortController().signal}
    resume={source as unknown as import('../../../contracts/api-v1').ImportSession} onClose={vi.fn()} onImported={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: '查看处理结果' }));
  const history = await screen.findByRole('region', { name: '表格自动识别与全量校验汇总' });
  expect(history.textContent).not.toMatch(/matched_query_account_name|old_unknown_basis/);
  expect(history.textContent).toContain('本方户名 ← SYN-记账日');
  expect(history.textContent).toContain('表头第 1 行第 1 列');
  expect(client.columnDecisions).not.toHaveBeenCalled();
});

it('reads the original ready positions without repreviewing or asking again', async () => {
  const client = clientFor([{ planned: true, decisions: [decision('model_header_choice')],
    questions: [{ position: 'c3', field: 'C3', member_path: 'table.csv', header_row: 1,
      column: 3, state: 'undecided', reason: 'investigation_unserved', reason_class: 'unfinished' }] }]);
  const ready = { ...preview, surface: 'v1', stage: 'ready', source_available: true, request: { ready_revision: revision } };
  client.imports = vi.fn(async () => ({ case_id: '1', items: [ready] })) as unknown as FundsCaseClientV1['imports'];
  client.askColumn = vi.fn();
  const open = vi.fn();
  render(<ImportHistoryDialog target={{ caseId: '1', name: '合成' }} scopeSignal={new AbortController().signal}
    client={client} onClose={vi.fn()} onOpen={open} />);
  fireEvent.click(await screen.findByRole('button', { name: '查看字段进度' }));
  expect((await screen.findByText(/第 2 列 · 本方账号 · 待确认/)).textContent).toContain('table.csv');
  expect(screen.getByText(/第 3 列 · 待核/)).toBeTruthy();
  expect(client.columnDecisions).toHaveBeenCalledWith(preview.import_id, revision, expect.any(AbortSignal));
  for (const fn of [open, client.repreview, client.askColumn, client.commit]) expect(fn).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: /继续导入/ }));
  expect(open).toHaveBeenCalledWith(ready);
});

it('can explicitly withdraw a frozen summary from history before renewing the revision', async () => {
  const frozen = { ...decision('model_header_choice'), field: 'summary' as const, status: 'frozen' as const,
    agreement: { withdrawable: true }, proof: { kind: 'assessed_column' } };
  const client = clientFor([{ planned: true, decisions: [frozen] }]);
  client.repreview = vi.fn(async () => ({ ...preview, ready_evidence: { ...preview.ready_evidence!, revision: 'b'.repeat(32) } }));
  const mapping = { ...preview.mapping, summary: columns[1] };
  const ready = { ...preview, surface: 'v1', stage: 'ready', source_available: true, mapping,
    request: { mode: 'B', mapping, ready_revision: revision } };
  client.imports = vi.fn(async () => ({ case_id: '1', items: [ready] })) as unknown as FundsCaseClientV1['imports'];
  const open = vi.fn();
  render(<ImportHistoryDialog target={{ caseId: '1', name: '合成' }} scopeSignal={new AbortController().signal}
    client={client} onClose={vi.fn()} onOpen={open} />);
  fireEvent.click(await screen.findByRole('button', { name: '查看字段进度' }));
  const undo = await screen.findByRole('button', { name: /撤回.*摘要/ });
  expect(client.repreview).not.toHaveBeenCalled();
  fireEvent.click(undo);
  fireEvent.click(undo);
  await waitFor(() => expect(client.repreview).toHaveBeenCalledExactlyOnceWith(preview.import_id, {
    mode: 'B', mapping, ready_revision: revision, column_decisions: [{ receipt_id: position, rejected_by_user: true }],
  }, expect.any(AbortSignal)));
  await waitFor(() => expect(client.imports).toHaveBeenCalledTimes(2));
  expect(client.commit).not.toHaveBeenCalled();
  expect(open).not.toHaveBeenCalled();
});

it.each(['source_changed', 'source_missing'] as const)('retires a ready history action on %s even with a superseded offer', async reason => {
  const client = clientFor([{ planned: true, source_issue: reason,
    decisions: [{ ...decision('model_header_choice'), status: 'superseded' }], questions: [] }]);
  const ready = { ...preview, surface: 'v1', stage: 'ready', source_available: true, request: { ready_revision: revision } };
  client.imports = vi.fn(async () => ({ case_id: '1', items: [ready] })) as unknown as FundsCaseClientV1['imports'];
  const open = vi.fn();
  render(<ImportHistoryDialog target={{ caseId: '1', name: '合成' }} scopeSignal={new AbortController().signal}
    client={client} onClose={vi.fn()} onOpen={open} />);
  fireEvent.click(await screen.findByRole('button', { name: '查看字段进度' }));
  expect(await screen.findByText(reason === 'source_changed' ? /原件已变化/ : /原件缺失/)).toBeTruthy();
  expect(screen.queryByText(/没有待确认或待核/)).toBeNull();
  expect(screen.queryByRole('button', { name: /继续导入/ })).toBeNull();
  expect(open).not.toHaveBeenCalled();
});

it.each(['conflict-first', 'receipt-first'] as const)('keeps the receipt but retires the replacement action: %s', async order => {
  const client = clientFor([]);
  let returnReceipt!: () => void, returnConflict!: () => void;
  client.preview = vi.fn(async () => ({ ...preview, automatic: true }));
  client.job = vi.fn(() => new Promise(resolve => {
    returnReceipt = () => resolve({ case_id: '1', import_id: preview.import_id, stage: 'done', source_available: true,
      result: { ok: 2, batch_id: '45', source_id: preview.import_id, table_summary: preview.table_summary } });
  })) as FundsCaseClientV1['job'];
  client.columnDecisions = vi.fn(() => new Promise(resolve => {
    returnConflict = () => resolve({ revision, source_issue: 'source_changed', planned: true, decisions: [], questions: [] });
  })) as FundsCaseClientV1['columnDecisions'];
  client.previewLateColumns = vi.fn();
  const imported = show(client);
  await waitFor(() => expect(client.columnDecisions).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole('button', { name: '开始导入' }));
  await waitFor(() => expect(client.job).toHaveBeenCalledTimes(1));
  if (order === 'receipt-first') {
    returnReceipt();
    await screen.findByRole('button', { name: '重新核对字段' });
    returnConflict();
  } else {
    returnConflict();
    await waitFor(() => expect(screen.queryByText(/正在识别 1 个字段/)).toBeNull());
    returnReceipt();
  }
  await waitFor(() => expect(imported).toHaveBeenCalledTimes(1));
  await screen.findByText(/原件已变化/);
  expect(screen.queryByRole('button', { name: '重新核对字段' })).toBeNull();
  expect(client.previewLateColumns).not.toHaveBeenCalled();
  expect(client.commit).toHaveBeenCalledTimes(1);
});

it.each([
  ['source_changed', /原件已变化/, false],
  ['source_missing', /原件缺失/, false],
  ['reread_source_changed', /原批次或预览已变化/, false],
  ['ready_evidence_stale', /原批次或预览已变化/, false],
  ['ready_evidence_expired', /预览已到期/, true],
  ['source_unreadable', /暂时无法核对/, true],
] as const)('distinguishes %s when inspecting a replacement from history', async (code, message, renewable) => {
  const client = clientFor([]);
  const ready = { ...preview, surface: 'v1', stage: 'ready', replaces_source_id: 'O',
    source_available: true, request: { ready_revision: revision } };
  client.imports = vi.fn(async () => ({ case_id: '1', items: [ready] })) as unknown as FundsCaseClientV1['imports'];
  client.columnDecisions = vi.fn().mockRejectedValue({ code, status: code === 'source_unreadable' ? 503 : 409 });
  const open = vi.fn();
  render(<ImportHistoryDialog target={{ caseId: '1', name: '合成' }} scopeSignal={new AbortController().signal}
    client={client} onClose={vi.fn()} onOpen={open} />);
  fireEvent.click(await screen.findByRole('button', { name: '查看字段进度' }));
  await screen.findByText(message);
  const resume = screen.queryByRole('button', { name: /继续导入/ });
  if (resume) fireEvent.click(resume);
  expect(open).toHaveBeenCalledTimes(renewable ? 1 : 0);
  expect(client.commit).not.toHaveBeenCalled();
});

it('shows restored locations without using the old withdrawal or confirmation', async () => {
  const frozen = { ...decision('model_header_choice'), position: 'old', field: 'summary' as const,
    status: 'frozen' as const, agreement: { withdrawable: true }, proof: { kind: 'assessed_column' } };
  const client = clientFor([{ planned: true, read_only: true, decisions: [frozen, decision('model_header_choice')] }]);
  const ready = { ...preview, surface: 'v1', stage: 'ready', source_available: true, request: { ready_revision: revision } };
  client.imports = vi.fn(async () => ({ case_id: '1', items: [ready] })) as unknown as FundsCaseClientV1['imports'];
  render(<ImportHistoryDialog target={{ caseId: '1', name: '合成' }} scopeSignal={new AbortController().signal}
    client={client} onClose={vi.fn()} onOpen={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: '查看字段进度' }));
  await screen.findByText(/以下记录仅供查看/);
  expect(screen.getByText(/第 2 列 · 本方账号 · 原建议/)).toBeTruthy();
  expect(screen.queryByRole('button', { name: /撤回.*摘要/ })).toBeNull();
  expect(screen.getByRole('button', { name: /继续导入/ })).toBeTruthy();
  expect(client.repreview).not.toHaveBeenCalled();
});

it('says once for the table which clock is not proved to be the time of its payments', async () => {
  const base = summary(preview.mapping), client = clientFor([{ pending: 0 }]);
  client.preview = vi.fn(async () => ({ ...preview, column_questions: 0, table_summary: { ...base, documents: [{ ...base.documents[0],
    open_clocks: [{ header_row: 1, column: 4, heading: '操作时间', rows: 6 }, { header_row: 1, column: 5, heading: '录入时间', rows: 5 }] }] } } as unknown as ImportPreview));
  show(client);
  expect((await screen.findAllByText(/不能证明是交易时刻/)).map(node => node.textContent)).toEqual([
    '“操作时间”、“录入时间”不能证明是交易时刻，6 笔按交易日期计入，时刻未证。']);
});

describe('a column that names the other party without a rule', () => {
  const heading = '往来方信息', headings = [...columns, heading];
  const open = (use: string | null, waiting: number, suggested?: { use: string; numbers: number }) => {
    const base = summary(preview.mapping);
    return { ...preview, columns: headings, column_questions: 0, table_summary: { ...base, documents: [{ ...base.documents[0], columns: headings,
      party_columns: [{ header_row: 1, column: 4, heading, rows: 5, waiting, use, suggested }] }] } } as unknown as ImportPreview;
  };
  const said = () => screen.findByRole('combobox', { name: /“往来方信息”写的是/ }) as Promise<HTMLSelectElement>;
  it('asks once for the column, sends the answer in one preview and takes it back', async () => {
    const client = clientFor([{ pending: 0 }]);
    client.preview = vi.fn(async () => open(null, 5));
    client.repreview = vi.fn(async () => open('both', 0));
    show(client);
    const choice = await said();
    expect([...choice.options].map(option => option.text)).toEqual(['未指定', '对方账号', '对方户名', '对方账号和户名', '不是对方']);
    expect(row(heading).textContent).toContain('5 行');
    expect(row(heading).textContent).toContain('对方信息待指定');
    fireEvent.change(choice, { target: { value: 'both' } });
    expect(row(heading).textContent).toContain('已确认');
    fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
    await waitFor(() => expect(client.repreview).toHaveBeenCalledWith(preview.import_id, expect.objectContaining({
      party_columns: [{ member_path: 'table.csv', header_row: 1, column: 4, use: 'both' }] }), expect.any(AbortSignal)));
    await waitFor(async () => expect((await said()).disabled).toBe(false));
    expect((await said()).value).toBe('both');
    expect(row(heading).textContent).not.toMatch(/待|5 行/);
    fireEvent.change(await said(), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
    await waitFor(() => expect(client.repreview).toHaveBeenLastCalledWith(preview.import_id, expect.objectContaining({ party_columns: [] }), expect.any(AbortSignal)));
  });
  it('shows what speaks for an answer and chooses nothing by itself', async () => {
    const client = clientFor([{ pending: 0 }]);
    client.preview = vi.fn(async () => open(null, 5, { use: 'account', numbers: 3 }));
    show(client);
    expect((await said()).value).toBe('');
    expect(row(heading).textContent).toContain('建议：对方账号（列内 3 个不同号码，均非本方账号）');
    expect(row(heading).textContent).toContain('对方信息待指定');
  });
  it('says how many rows the answer leaves open', async () => {
    const client = clientFor([{ pending: 0 }]);
    client.preview = vi.fn(async () => open('account', 2));
    show(client);
    expect((await said()).value).toBe('account');
    expect(row(heading).textContent).toContain('已确认 · 2 行待核');
  });
});

describe('what the values of a direction column mean', () => {
  const headings = [...columns, 'SYN-标记'];
  const withFlags = (directions: Record<string, 'in' | 'out' | null>, waiting: number) => {
    const base = summary(preview.mapping);
    return { ...preview, columns: headings, column_questions: 0, mapping: { ...preview.mapping, direction: headings[3] },
      table_summary: { ...base, documents: [{ ...base.documents[0], columns: headings, direction_values: [{ header_row: 1, column: 4, heading: headings[3],
        values: Object.entries(directions).map(([value, direction]) => ({ value, rows: 5, waiting, direction })) }] }],
        mapping_evidence: [...base.mapping_evidence, { member_path: 'table.csv', header_row: '1', field: 'direction', column: headings[3],
          column_index: '4', basis: 'manual_override', candidate_count: '1' }] } } as unknown as ImportPreview;
  };
  it('lets the user give each value a direction, sends them in one preview, and shows what was said', async () => {
    const client = clientFor([{ pending: 0 }]);
    client.preview = vi.fn(async () => withFlags({ 甲: null, 乙: null }, 5));
    client.repreview = vi.fn(async () => withFlags({ 甲: 'in', 乙: 'out' }, 0));
    show(client);
    fireEvent.change(await screen.findByRole('combobox', { name: /“甲”的收支含义/ }), { target: { value: 'in' } });
    expect(row(headings[3]).textContent).toContain('收支含义待指定');
    fireEvent.change(screen.getByRole('combobox', { name: /“乙”的收支含义/ }), { target: { value: 'out' } });
    expect(row(headings[3]).textContent).not.toContain('待指定');
    fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
    await waitFor(() => expect(client.repreview).toHaveBeenCalledWith(preview.import_id, expect.objectContaining({
      direction_values: [{ member_path: 'table.csv', header_row: 1, column: 4, values: { 甲: 'in', 乙: 'out' } }] }), expect.any(AbortSignal)));
    const said = await screen.findByRole('combobox', { name: /“甲”的收支含义/ }) as HTMLSelectElement;
    await waitFor(() => expect(said.disabled).toBe(false));
    expect(said.value).toBe('in');
    // Taking one back sends the other alone.
    fireEvent.change(said, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
    await waitFor(() => expect(client.repreview).toHaveBeenLastCalledWith(preview.import_id, expect.objectContaining({
      direction_values: [{ member_path: 'table.csv', header_row: 1, column: 4, values: { 乙: 'out' } }] }), expect.any(AbortSignal)));
  });
  it('shows the values of a later table under other headings and keeps the words said for a table not shown', async () => {
    const client = clientFor([{ pending: 0 }]), told = withFlags({ 甲: null }, 5);
    const [first] = told.table_summary!.documents as Record<string, unknown>[];
    const said = { value: '丙', rows: 2, waiting: 0, direction: 'out' };
    told.table_summary!.documents = [{ ...first, header_rows: [1, 9], region_columns: { 9: ['SYN-另一', 'SYN-方向'] },
      direction_values: [...first.direction_values as object[], { header_row: 9, column: 2, heading: 'SYN-方向', values: [said] }] },
      { ...first, member_path: 'other.csv', role: 'attachment', direction_values: [{ header_row: 1, column: 4, heading: headings[3], values: [said] }] }] as never;
    client.preview = vi.fn(async () => told);
    show(client);
    const choice = await screen.findByRole('combobox', { name: /“甲”的收支含义/ });
    expect(row('SYN-方向')).toBeTruthy();
    choice.focus();
    fireEvent.change(choice, { target: { value: 'in' } });
    expect(document.activeElement).toBe(screen.getByRole('combobox', { name: /“甲”的收支含义/ }));
    fireEvent.click(screen.getByRole('button', { name: '按当前映射重新预览' }));
    await waitFor(() => expect(client.repreview).toHaveBeenCalled());
    const sent = vi.mocked(client.repreview).mock.calls[0][1].direction_values!;
    expect(sent.map(item => [item.member_path, item.header_row, item.values])).toEqual(expect.arrayContaining([
      ['table.csv', 1, { 甲: 'in' }], ['table.csv', 9, { 丙: 'out' }], ['other.csv', 1, { 丙: 'out' }]]));
  });
  it.each([['exact_header_alias', true, false], ['manual_override', false, false], ['manual_override', true, true]])(
    'offers another look once imported, and says what to do for a column chosen by hand (%s, %s, suggested %s)', async (basis, offered, suggested) => {
      const client = clientFor([{ pending: 0 }]), told = withFlags({ 甲: 'in', 乙: 'out' }, 0);
      told.table_summary!.mapping_evidence = told.table_summary!.mapping_evidence!.map(entry => entry.field === 'direction' ? { ...entry, basis } : entry);
      client.preview = vi.fn(async () => told);
      client.job = vi.fn(async () => ({ case_id: '1', import_id: preview.import_id, stage: 'done', source_available: true,
        result: { ok: 2, batch_id: '45', source_id: preview.import_id, table_summary: told.table_summary,
          ...(suggested ? { model_mapping: told.table_summary!.mapping_evidence!.filter(entry => entry.field === 'direction').map(entry => ({ field: 'direction',
            member_path: entry.member_path ?? 'table.csv', header_row: Number(entry.header_row ?? 1), column: Number(entry.column_index), basis: 'manual_override',
            model_suggested: true, decided_by: 'two_plus_one', proof_kind: 'none' })) } : {}) } })) as unknown as FundsCaseClientV1['job'];
      client.previewLateColumns = vi.fn();
      const imported = show(client);
      fireEvent.click(await screen.findByRole('button', { name: '开始导入' }));
      await waitFor(() => expect(imported).toHaveBeenCalledTimes(1));
      if (offered) await screen.findByRole('button', { name: '重新核对字段' });
      else await screen.findByText('列为手工指定，如需更改，请删除该文件后重新导入');
      expect(!!screen.queryByRole('button', { name: '重新核对字段' })).toBe(offered);
      expect(!!screen.queryByText(/^列为手工指定/)).toBe(!offered);
    });
  it('stops saying a column is confirmed once the confirmation is taken back', async () => {
    const client = clientFor([{ pending: 0 }]);
    client.preview = vi.fn(async () => withFlags({ 甲: null }, 5));
    show(client);
    fireEvent.click(await screen.findByRole('button', { name: /撤销确认，收支方向/ }));
    expect(row(headings[3]).textContent).toContain('已撤销 · 待重新预览');
    expect(row(headings[3]).textContent).not.toContain('已确认');
    expect(screen.queryByRole('combobox', { name: /的收支含义/ })).toBeNull();
  });
});

it('retires the displayed column and its confirmation controls when the values endpoint finds a changed preview', async () => {
  const client = clientFor([{ pending: 0, planned: true, decisions: [decision('model_header_choice')] }]);
  let retire!: (error: Error) => void;
  client.columnValues = vi.fn(() => new Promise<never>((_, reject) => { retire = reject; }));
  show(client);
  await screen.findByText('建议 · 待确认', {}, { timeout: 3000 });
  fireEvent.click(within(row(columns[1])).getByRole('checkbox'));
  expect(screen.getByRole('button', { name: '确认所选（1）' })).toBeTruthy();
  retire(Object.assign(new Error('SYN'), { code: 'ready_evidence_stale', status: 409 }));
  await screen.findByText(/原批次或预览已变化/);
  expect(screen.queryByText('建议 · 待确认')).toBeNull();
  expect(screen.queryByRole('button', { name: /确认所选|全部确认并预览/ })).toBeNull();
  expect(client.repreview).not.toHaveBeenCalled();
  expect(client.commit).not.toHaveBeenCalled();
});
