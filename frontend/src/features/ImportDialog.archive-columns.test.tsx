import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { ImportPreview } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { ImportDialog } from './ImportDialog';

// Two synthetic files of one archive; the second writes its direction in a column no rule reads.
const revision = 'b'.repeat(32);
const first = ['时间', '账号', '金额', '借贷标志'], second = ['日期', '卡号', '发生额', '标记'];
const base = (columns: string[]) => ({ trade_time: columns[0], self_account: columns[1], amount: columns[2] });
const document = (member_path: string, columns: string[], mapping: Record<string, string>) =>
  ({ member_path, header_row: 1, header_rows: [1], columns, mapping, mode: 'B', role: 'transaction' });
function previewOf(mappings: Record<string, Record<string, string>>) {
  const documents = [document('甲.csv', first, mappings['甲.csv']), document('乙.csv', second, mappings['乙.csv'])];
  return { case_id: '1', import_id: 'SYN-PACK', filename: '合成.zip', mode: 'B', automatic: false, columns: first, mapping: mappings['甲.csv'],
    self_accounts_in_file: [], stats: { total: 4, ok: 2, skipped: 2 }, preview: [], ready_evidence: { revision },
    table_summary: { profile: 'funds-trace-table-archive-v66', record_total: 4, accepted: 2, unresolved: 2, non_monetary: 0,
      non_transaction: 0, auxiliary: 0, reason_counts: { missing_direction: 2 }, currency_totals: {}, unresolved_examples: [],
      members: documents.map(({ member_path }) => ({ member_path })), documents,
      mapping_evidence: documents.flatMap(({ member_path, columns, mapping }) => Object.entries(mapping).map(([field, column]) => ({ member_path,
        header_row: '1', field, column, column_index: String(columns.indexOf(column) + 1), basis: 'exact_header_alias', candidate_count: '1' }))) },
  } as unknown as ImportPreview;
}
const before = { '甲.csv': { ...base(first), direction: first[3] }, '乙.csv': base(second) };

it('offers a file inside an archive its own columns and sends the choice for that file alone', async () => {
  const client = { binding: { caseId: '1', scopeKey: 'synthetic-pack', generation: 0 }, stats: vi.fn(), flows: vi.fn(),
    preview: vi.fn(async () => previewOf(before)),
    repreview: vi.fn(async () => previewOf({ ...before, '乙.csv': { ...before['乙.csv'], direction: '标记' } })),
    commit: vi.fn(), job: vi.fn(), imports: vi.fn(), sources: vi.fn(), cleanup: vi.fn() } as unknown as FundsCaseClientV1;
  render(<ImportDialog target={{ caseId: '1', name: '合成压缩包案件' }} client={client}
    scopeSignal={new AbortController().signal} onClose={vi.fn()} onImported={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('选择流水文件'), { target: { files: [new File(['synthetic'], '合成.zip')] } });

  fireEvent.click(await screen.findByText('乙.csv'));
  const direction = await screen.findByLabelText<HTMLSelectElement>('映射收支方向');
  expect(within(direction).getAllByRole('option').map(option => option.textContent)).toEqual(['不使用', ...second]);
  expect(direction.value).toBe('');
  fireEvent.change(direction, { target: { value: '标记' } });
  expect(direction.value).toBe('标记');
  fireEvent.click(screen.getByText('甲.csv'));
  expect(screen.getByLabelText<HTMLSelectElement>('映射收支方向').value).toBe('借贷标志');

  fireEvent.click(screen.getByText('按当前映射重新预览'));
  await waitFor(() => expect(client.repreview).toHaveBeenCalledTimes(1));
  expect(vi.mocked(client.repreview).mock.calls[0][1]).toEqual({ mode: 'B', mapping: before['甲.csv'], ready_revision: revision,
    member_mappings: [{ member_path: '乙.csv', mode: 'B', mapping: { ...base(second), direction: '标记' } }] });
  expect(client.commit).not.toHaveBeenCalled();
});
