import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { ImportPreview } from '../../../contracts/api-v1';
import type { ColumnSuggestions, FundsCaseClientV1 } from '../panel/host';
import { ImportDialog } from './ImportDialog';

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
  admission: 'confirm_required' }) as unknown as ColumnSuggestions['decisions'][number];

function clientFor(answers: Partial<ColumnSuggestions>[]): FundsCaseClientV1 {
  let read = 0;
  return { binding: { caseId: '1', scopeKey: 'synthetic-columns', generation: 0 }, stats: vi.fn(), flows: vi.fn(),
    preview: vi.fn(async () => preview), repreview: vi.fn(async () => confirmed),
    columnDecisions: vi.fn(async () => ({ revision, decisions: [], ...answers[Math.min(read++, answers.length - 1)] })),
    commit: vi.fn(async () => ({ case_id: '1', import_id: preview.import_id, started: true })),
    job: vi.fn(), imports: vi.fn(), sources: vi.fn(), cleanup: vi.fn() } as unknown as FundsCaseClientV1;
}
function show(client: FundsCaseClientV1) {
  render(<ImportDialog target={{ caseId: '1', name: '合成列用途案件' }} client={client}
    scopeSignal={new AbortController().signal} onClose={vi.fn()} onImported={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], preview.filename)] } });
}
const row = (heading: string) => within(screen.getByLabelText('字段映射，可上下左右滚动')).getByText(heading).closest('tr')!;

describe('columns the background models suggest', () => {
  it('breathes while they decide, shows the suggestion at its column to confirm, and confirms all in one repreview', async () => {
    const client = clientFor([{ pending: 1 }, { pending: 0, decisions: [decision('model_header_choice')] }]);
    show(client);
    expect((await screen.findByText('正在智能识别 1 个字段')).getAttribute('role')).toBe('status');
    await waitFor(() => expect(row(columns[1]).textContent).toContain('智能映射·待确认'));
    expect(row(columns[1]).textContent).toContain('本方账号');
    expect(screen.queryByText('正在智能识别 1 个字段')).toBeNull();
    expect(row(columns[0]).textContent).toContain('已识别');
    expect(client.commit).not.toHaveBeenCalled();
    expect((screen.getByRole('button', { name: '确认所选（0）' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: '确认本方账号为本列' }));
    fireEvent.click(screen.getByRole('button', { name: '确认所选（1）' }));
    await waitFor(() => expect(row(columns[1]).textContent).toContain('已识别'));
    expect(client.repreview).toHaveBeenCalledWith(preview.import_id, { mode: 'B', mapping: preview.mapping,
      column_decisions: [{ receipt_id: position, confirmed_by_user: true }] }, expect.any(AbortSignal));
    expect(screen.queryByRole('button', { name: /确认所选/ })).toBeNull();
    expect(client.commit).not.toHaveBeenCalled();
  });

  it('names a column prefilled from the user\'s own earlier confirmation as such', async () => {
    const client = clientFor([{ pending: 0, decisions: [decision('remembered_confirmation')] }]);
    show(client);
    await waitFor(() => expect(row(columns[1]).textContent).toContain('沿用上次确认·待确认'));
    expect(screen.getByRole('button', { name: '确认所选（0）' })).toBeTruthy();
  });

  it('shows nothing new when the models name no column', async () => {
    const client = clientFor([{ pending: 0 }]);
    show(client);
    await waitFor(() => expect(client.columnDecisions).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByText(/正在智能识别/)).toBeNull());
    expect(row(columns[1]).textContent).toContain('未映射');
    expect(screen.queryByRole('button', { name: /确认所选/ })).toBeNull();
  });
});

describe('columns mapped by the models\' agreement', () => {
  it('names them as such and takes one back in a repreview without it', async () => {
    const adopted = { ...confirmed, table_summary: { ...confirmed.table_summary!, mapping_evidence: [
      ...(confirmed.table_summary!.mapping_evidence ?? []).filter(entry => entry.field !== 'self_account'),
      { member_path: 'table.csv', header_row: '1', field: 'self_account', column: columns[1], column_index: '2', basis: 'model_agreed',
        candidate_count: '1', receipt_id: position }] } } as unknown as ImportPreview;
    const client = clientFor([{ pending: 0 }]);
    client.preview = vi.fn(async () => ({ ...adopted, column_questions: 0 }) as ImportPreview);
    client.repreview = vi.fn(async () => preview);
    show(client);
    await waitFor(() => expect(row(columns[1]).textContent).toContain('智能映射'));
    expect(row(columns[1]).textContent).not.toContain('待确认');
    fireEvent.click(within(row(columns[1])).getByRole('button', { name: '撤回这项' }));
    await waitFor(() => expect(client.repreview).toHaveBeenCalledWith(preview.import_id, { mode: 'B', mapping: preview.mapping,
      column_decisions: [{ receipt_id: position, rejected_by_user: true }] }, expect.any(AbortSignal)));
  });
});

describe('which suggestions start ticked', () => {
  it('ticks a counterparty name for the user but never a direction or own account', async () => {
    const name = { ...decision('model_header_choice'), field: 'counter_name', column: 3, position: `${revision.slice(0, 12)}:0:1:counter_name` };
    const client = clientFor([{ pending: 0, decisions: [decision('model_header_choice'), name] as ColumnSuggestions['decisions'] }]);
    show(client);
    await waitFor(() => expect(screen.getByRole('button', { name: '确认所选（1）' })).toBeTruthy());
    expect((screen.getByRole('checkbox', { name: '确认本方账号为本列' }) as HTMLInputElement).checked).toBe(false);
  });
});
