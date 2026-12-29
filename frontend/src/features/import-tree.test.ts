import { expect, it } from 'vitest';
import { createElement } from 'react';
import { render, screen } from '@testing-library/react';
import type { ImportItem } from './import-workflow.mjs';
import { buildImportTree, type ImportTreeNode } from './import-tree';
import { ImportTree, filesBookedNothing, filesUnread, importState } from './ImportTree';
import { TableSummary } from './ImportDetails';

function workbook(archive = false): ImportItem {
  const prefix = archive ? 'folder.2026/book.xlsx/' : '';
  const documents = [1,2].map((n) => ({ member_path: prefix + 'worksheets/000' + n, sheet: n === 1 ? '交易明细' : '账户.资料', columns: [], header_row: 3 }));
  return { id: '1', filename: archive ? 'synthetic.zip' : 'book.xlsx', directory: false, phase: 'ready', importId: 'synthetic', job: null, resume: null,
    mode: 'B', mapping: {}, marked: [], selfAccounts: [], selfAccountsText: '', referencePolicy: false, dirty: false, error: '',
    preview: { case_id: '1', import_id: 'synthetic', filename: 'synthetic', mode: 'B', columns: [], mapping: {}, preview: [], self_accounts_in_file: [], stats: { total: 0, ok: 0, skipped: 0 },
      table_summary: { profile: 'synthetic', record_total: 0, accepted: 0, unresolved: 0, non_monetary: 0, non_transaction: 0, auxiliary: 0, currency_totals: {}, reason_counts: {},
        documents, members: documents.map(d => ({ member_path: d.member_path, role: 'table', sha256: '', size_bytes: 1, encoding: 'xlsx', row_count: 0 })) } } };
}
it('shows actual direct workbook sheet names and counts one physical file', () => {
  const [root] = buildImportTree([workbook()]);
  expect(root.fileCount).toBe(1); expect(root.children.map(x => x.name)).toEqual(['交易明细','账户.资料']);
  expect(root.children.map(x => x.kind)).toEqual(['sheet','sheet']);
  expect(root.children[1].memberPaths).toEqual(['worksheets/0002']);
});
it('keeps dotted folders as folders and sheets under the workbook inside an archive', () => {
  const [root] = buildImportTree([workbook(true)]), folder = root.children[0], book = folder.children[0];
  expect(root.fileCount).toBe(1); expect(folder.kind).toBe('folder'); expect(folder.name).toBe('folder.2026');
  expect(book.name).toBe('book.xlsx'); expect(book.children).toHaveLength(2);
  expect(book.children[0].name).toBe('交易明细'); expect(book.children[0].memberPaths).toEqual(['folder.2026/book.xlsx/worksheets/0001']);
});
it('uses registered tabular rows and physical bytes at their own scope', () => {
  const item = workbook(true), summary = item.preview!.table_summary!;
  item.sizeBytes = 4096;
  summary.members[0].row_count = 3;
  summary.members[1].row_count = 7;
  summary.members.push(
    { member_path: 'folder.2026/flows.csv', role: 'table', sha256: '', size_bytes: 0, encoding: 'utf-8', row_count: 0 },
    { member_path: 'folder.2026/scan.pdf', role: 'attachment', sha256: '', size_bytes: 100, encoding: 'binary', row_count: 1 },
  );
  const [root] = buildImportTree([item]), [book, csv, attachment] = root.children[0].children;
  expect([root.sizeBytes, root.dataRows]).toEqual([4096, 10]);
  expect([book.sizeBytes, book.dataRows]).toEqual([undefined, 10]);
  expect(book.children.map(({ sizeBytes, dataRows }) => [sizeBytes, dataRows])).toEqual([[undefined, 3], [undefined, 7]]);
  expect([csv.sizeBytes, csv.dataRows]).toEqual([0, 0]);
  expect([attachment.sizeBytes, attachment.dataRows]).toEqual([100, undefined]);
});
it('uses real progress on its operation root and leaves unmeasured sheet progress indeterminate', () => {
  const item = workbook(); item.phase = 'polling';
  item.job = { case_id: '1', import_id: 'synthetic', stage: 'importing', done: 5, total: 10, message: '写入', result: null, error: null };
  render(createElement(ImportTree, { roots: buildImportTree([item]), items: [item], onOpen: () => {} }));
  expect(screen.getByRole('progressbar', { name: 'book.xlsx处理进度' }).getAttribute('value')).toBe('0.5');
  expect(screen.getByRole('progressbar', { name: '交易明细处理进度' }).hasAttribute('value')).toBe(false);
});
it('does not repeat the selected folder root while retaining its canonical member paths', () => {
  const item = workbook(true); item.directory = true; item.filename = 'folder.2026';
  const [root] = buildImportTree([item]);
  expect(root.name).toBe('folder.2026'); expect(root.children[0].name).toBe('book.xlsx');
  expect(root.fileCount).toBe(1); expect(root.children[0].children[0].memberPaths).toEqual(['folder.2026/book.xlsx/worksheets/0001']);
});
it('opens a one-sheet Excel at the file level without losing its original member identity', () => {
  const item = workbook(), summary = item.preview!.table_summary!;
  summary.members = summary.members.slice(0,1); summary.documents = summary.documents!.slice(0,1);
  const [root] = buildImportTree([item]);
  expect(root.name).toBe('book.xlsx'); expect(root.children).toHaveLength(0); expect(root.fileCount).toBe(1);
  expect(root.memberPaths).toEqual(['worksheets/0001']);
});
it('never labels an unconfirmed or rolled-back archive as completed', () => {
  for (const phase of ['ready','failed'] as const) {
    const item = workbook(true); item.phase = phase;
    const view = render(createElement(ImportTree, { roots: buildImportTree([item]), items: [item], onOpen: () => {} }));
    expect(screen.getAllByRole('treeitem')[0].textContent).toContain(phase === 'ready' ? '待确认' : '失败');
    expect(screen.getAllByRole('treeitem')[0].textContent).not.toContain('已完成');
    view.unmount();
  }
});
it('names the direction words a file waits for, on the sheet they stand in', () => {
  const item = workbook(), documents = item.preview!.table_summary!.documents!;
  item.phase = 'ready';
  documents[1] = { ...documents[1], direction_values: [{ header_row: 1, column: 4, values: [
    { value: '甲', rows: 3, waiting: 3, direction: null }, { value: '乙', rows: 1, waiting: 0, direction: null }] }] };
  const [root] = buildImportTree([item]);
  expect(importState(item, root).label).toBe('收支含义待指定：甲');
  expect(importState(item, root.children.find(node => node.memberPaths.includes(String(documents[1].member_path)))).label).toBe('收支含义待指定：甲');
  expect(importState(item, root.children.find(node => node.memberPaths.includes(String(documents[0].member_path)))).label).toBe('待确认');
});
it('names the columns whose other party the user has to explain, until each is explained', () => {
  const item = workbook(), documents = item.preview!.table_summary!.documents!;
  item.phase = 'ready';
  const column = { header_row: 1, column: 5, heading: '往来方信息', rows: 3, waiting: 3, use: null as string | null };
  documents[1] = { ...documents[1], party_columns: [column] };
  const [root] = buildImportTree([item]);
  expect(importState(item, root).label).toBe('对方信息待指定：往来方信息');
  column.use = 'both';
  expect(importState(item, root).label).toBe('待确认');
});
it('does not count a folder named like an Excel file as one physical workbook', () => {
  const item = workbook(true), summary = item.preview!.table_summary!;
  const documents = [1,2].map(n => ({ member_path: `evidence.xlsx/file${n}.csv`, sheet: '', columns: [] }));
  summary.documents = documents;
  summary.members = documents.map(d => ({ member_path: d.member_path, role: 'table', sha256: '', size_bytes: 1, encoding: 'utf-8', row_count: 1 }));
  const [root] = buildImportTree([item]);
  expect(root.children[0].kind).toBe('folder'); expect(root.fileCount).toBe(2); expect(root.children[0].children).toHaveLength(2);
});

it('pauses uncertain tree progress without exposing the last observed percentage as a current value', () => {
  const item=workbook();item.phase='unknown';
  item.job={case_id:'1',import_id:'synthetic',stage:'importing',done:5,total:10,message:'写入',error:null,result:null};
  const view=render(createElement(ImportTree,{roots:buildImportTree([item]),items:[item],onOpen:()=>{}}));
  const progress=screen.getByRole('progressbar',{name:'book.xlsx处理进度'});
  expect(progress.hasAttribute('value')).toBe(false);
  expect(progress.closest('.ft-progress')?.querySelector('.ft-progress-fill')?.getAttribute('style')).toContain('scaleX(0.5)');
  item.phase='polling';item.queryingOnly=true;
  view.rerender(createElement(ImportTree,{roots:buildImportTree([item]),items:[item],onOpen:()=>{}}));
  expect(screen.getByRole('progressbar',{name:'book.xlsx处理进度'}).hasAttribute('value')).toBe(false);
  expect(document.querySelector('.ft-tree-row .is-spinning')).toBeNull();
});

it('names an unreadable folder member as not imported with its reason, never as pending review', () => {
  const item = workbook(true), summary = item.preview!.table_summary!;
  summary.members = [{ member_path: 'folder/a.csv', role: 'table', sha256: '', size_bytes: 1, encoding: 'utf-8', row_count: 3 },
    { member_path: 'folder/b.xls', role: 'attachment', sha256: '', size_bytes: 1, encoding: 'binary', row_count: 1 }];
  summary.documents = []; summary.member_failures = [{ member_path: 'folder/b.xls', reason: 'XLS工作簿损坏、加密或格式不受支持' }];
  item.phase = 'done';
  item.job = { case_id: '1', import_id: 'synthetic', stage: 'done', done: 4, total: 4, message: '完成', error: null,
    member_results: [{ member_path: 'folder/a.csv', dispositions: { imported: 3 } }, { member_path: 'folder/b.xls', dispositions: { unresolved: 1 } }],
    result: { total: 4, ok: 3, skipped: 1, rows_dup: 0, batch_id: '1', bad_examples: [], self_accounts: [], self_accounts_count: 0, main_matched: [], accounts_in_batch: 0, main_detected: [], table_summary: summary } };
  const [root] = buildImportTree([item]);
  const failed = root.children[0].children.find(node => node.name === 'b.xls')!;
  expect(failed.failure).toBe('XLS工作簿损坏、加密或格式不受支持');
  render(createElement(ImportTree, { roots: [root], items: [item], onOpen: () => {}, showMetadata: true }));
  const row = screen.getAllByRole('treeitem').find(element => element.textContent?.includes('b.xls'))!;
  expect(row.textContent).toContain('未导入');
  expect(row.textContent).not.toContain('待核');
});

it('shows a failed member as not imported before its member results arrive', () => {
  // Review L5: never 「成员处置待核对」 for a member that could not be read.
  const item = workbook(true), summary = item.preview!.table_summary!;
  summary.members = [{ member_path: 'folder/a.csv', role: 'table', sha256: '', size_bytes: 1, encoding: 'utf-8', row_count: 3 },
    { member_path: 'folder/b.xls', role: 'attachment', sha256: '', size_bytes: 1, encoding: 'binary', row_count: 1 }];
  summary.documents = [];
  summary.member_failures = [{ member_path: 'folder/b.xls', reason: '文件损坏、加密或不是能识别的表格', detail: 'XLS工作簿损坏、加密或格式不受支持' }];
  item.phase = 'done';
  item.job = { case_id: '1', import_id: 'synthetic', stage: 'done', done: 4, total: 4, message: '完成', error: null,
    result: { total: 4, ok: 3, skipped: 1, rows_dup: 0, batch_id: '1', bad_examples: [], self_accounts: [], self_accounts_count: 0, main_matched: [], accounts_in_batch: 0, main_detected: [], table_summary: summary } };
  const [root] = buildImportTree([item]);
  render(createElement(ImportTree, { roots: [root], items: [item], onOpen: () => {}, showMetadata: true }));
  const row = screen.getAllByRole('treeitem').find(element => element.textContent?.includes('b.xls'))!;
  expect(row.textContent).toContain('未导入');
  expect(row.textContent).toContain('文件损坏、加密或不是能识别的表格');
  expect(row.textContent).not.toContain('待核对');
});

it('names a batch left uncommitted when the queue stops, and where to continue it', () => {
  // Review L-b: a batch is already a ready import; it was not "not uploaded".
  const item = workbook(true);
  item.phase = 'skipped'; item.batch = { index: 2, count: 3 };
  const [root] = buildImportTree([item]);
  render(createElement(ImportTree, { roots: [root], items: [item], onOpen: () => {}, showMetadata: true }));
  const row = screen.getAllByRole('treeitem')[0];
  expect(row.textContent).toContain('未提交（第2批，共3批），可在导入记录中继续');
  expect(row.textContent).not.toContain('未上传');
});

it('says how many documents were kept when none could be read as transactions', () => {
  // Review L-e: an upload of documents only is kept, not refused.
  const summary = { ...workbook(true).preview!.table_summary!, accepted: 0, documents_kept: 2,
    member_failures: [{ member_path: 'a.pdf', reason: '格式尚未适配，原件已保留' }, { member_path: 'b.docx', reason: '无法作为流水表格读取' }] };
  render(createElement(TableSummary, { summary }));
  expect(screen.getByRole('status').textContent).toBe('已收下 2 份资料，暂不能读取为流水。');
});
it('says how far a running preview has read, its share or that it is summarizing', async () => {
  const { previewProgress } = await import('./ImportTree');
  const item = { ...workbook(true), phase: 'uploading' } as ImportItem;
  expect(previewProgress(item)).toBe('');
  expect(previewProgress({ ...item, rowsRead: 25384 })).toBe('识别中 · 已读 25,384 行');
  expect(previewProgress({ ...item, rowsRead: 25384, previewPercent: 48 })).toBe('识别中 · 48%');
  expect(previewProgress({ ...item, rowsRead: 50768, previewPercent: 99, previewNote: '正在汇总' })).toBe('正在汇总');
  // A repreview from the import records reports the same way.
  expect(previewProgress({ ...item, phase: 'previewing', previewPercent: 12 })).toBe('识别中 · 12%');
  expect(previewProgress({ ...item, phase: 'ready', previewPercent: 12 })).toBe('');
});
it('shows an archive member by its written name and keeps its raw path as the identity', () => {
  const item = workbook(true), summary = item.preview!.table_summary!;
  const raw = '║╧│╔╒╦╗º/═╗┴≈.csv';
  summary.members.push({ member_path: raw, role: 'table', sha256: '', size_bytes: 1, encoding: 'gb18030', row_count: 2 });
  summary.member_names = { [raw]: '合成账户/流水.csv' };
  const [root] = buildImportTree([item]);
  const folder = root.children.find(node => node.path === '║╧│╔╒╦╗º')!, file = folder.children[0];
  expect([folder.name, file.name]).toEqual(['合成账户', '流水.csv']);
  expect([file.path, file.displayPath, file.memberPaths]).toEqual([raw, '合成账户/流水.csv', [raw]]);
  // A member without a written name keeps its own.
  expect(root.children[0].name).toBe('folder.2026');
});
it('names a member by its written name in the summary lists, keeping the raw path behind it', () => {
  const raw = '║╧│╔╒╦╗º.csv';
  const summary = { ...workbook(true).preview!.table_summary!, member_names: { [raw]: '合成流水.csv' },
    member_failures: [{ member_path: raw, reason: '文件损坏或不完整' }],
    unresolved_examples: [{ member_path: raw, source_row: 3, reason_code: 'missing_direction', details: {} }] };
  render(createElement(TableSummary, { summary }));
  expect(screen.getByRole('list', { name: '未导入的文件' }).textContent).toBe('未导入：合成流水.csv（文件损坏或不完整）');
  expect(document.body.textContent).toContain('合成流水.csv · 原始第 3 行');
  expect(document.body.textContent).not.toContain(raw);
});
it('titles a preview row by its member written name', async () => {
  const { ImportDataPreview } = await import('./ImportDataPreview');
  const raw = '║╧│╔╒╦╗º.csv';
  const row = { source_member: raw, source_row: 2 } as unknown as import('../../../contracts/api-v1').PreviewFlow;
  const { container } = render(createElement(ImportDataPreview, { rows: [row], filename: 'synthetic.zip', memberNames: { [raw]: '合成流水.csv' } }));
  expect(container.querySelector('td')?.getAttribute('title')).toBe('合成流水.csv · 原始第 2 行');
});

it('names the imported file whose bytes a member repeats', () => {
  const item = workbook(), summary = item.preview!.table_summary!;
  summary.members = ['worksheets/0001', 'worksheets/0002'].map(sheet => ({ ...summary.members[0], member_path: `内/甲.xls/${sheet}`, role: 'table' }))
    .concat([{ ...summary.members[0], member_path: '乙.csv', role: 'table' }]);
  summary.documents = summary.members.slice(0, 2).map((member, index) => ({ member_path: member.member_path, sheet: `表${index + 1}` }));
  const repeat = (member_path: string, filename: string): { member_path: string; filename: string; source_member: string; archive?: string } => ({ member_path, filename, source_member: 'worksheets/0001' });
  const names = (member_repeats: ReturnType<typeof repeat>[]) => {
    summary.member_repeats = member_repeats;
    const found: Record<string, string | undefined> = {};
    const visit = (node: ImportTreeNode) => { found[node.name] = node.repeats; node.children.forEach(visit); };
    visit(buildImportTree([{ ...item, filename: '资料.zip' }])[0]);
    return found;
  };
  expect(names([repeat('内/甲.xls/worksheets/0001', '单独.xls'), repeat('内/甲.xls/worksheets/0002', '单独.xls')]))
    .toMatchObject({ '甲.xls': '「单独.xls」', 表1: '「单独.xls」', '乙.csv': undefined, '资料.zip': undefined });
  expect(names([{ ...repeat('乙.csv', '乙.csv'), archive: '旧包.zip' }])).toMatchObject({ '乙.csv': '「旧包.zip」里的「乙.csv」' });
  // A workbook only one sheet of which repeats is not that file.
  expect(names([repeat('内/甲.xls/worksheets/0001', '单独.xls')])).toMatchObject({ '甲.xls': undefined, 表1: '「单独.xls」', 表2: undefined });
});

it('never ticks a file, sheet or member of which the receipt holds no row', () => {
  const item = workbook(true), summary = item.preview!.table_summary!;
  const member = (name: string, role: 'table' | 'attachment', row_count: number) => ({ member_path: `folder/${name}`, role, sha256: '', size_bytes: 1, encoding: 'utf-8', row_count });
  summary.members = [member('a.csv', 'table', 3), member('heading.csv', 'table', 0), member('b.xls', 'attachment', 1), member('note.pdf', 'attachment', 1)];
  summary.documents = []; summary.member_failures = [{ member_path: 'folder/b.xls', reason: '文件损坏' }];
  item.phase = 'done';
  const result = { total: 4, ok: 3, skipped: 1, rows_dup: 0, batch_id: '1', bad_examples: [], self_accounts: [], self_accounts_count: 0, main_matched: [], accounts_in_batch: 0, main_detected: [], table_summary: summary };
  item.job = { case_id: '1', import_id: 'synthetic', stage: 'done', done: 4, total: 4, message: '完成', error: null, result,
    member_results: [{ member_path: 'folder/a.csv', dispositions: { imported: 3 } }, { member_path: 'folder/b.xls', dispositions: { unresolved: 1 } }, { member_path: 'folder/note.pdf', dispositions: { auxiliary: 1 } }] };
  const [root] = buildImportTree([item]), files = root.children[0].children;
  const label = (name: string) => importState(item, files.find(node => node.name === name)!).label;
  expect([label('a.csv'), label('heading.csv'), label('b.xls'), label('note.pdf')]).toEqual(['已导入 3 条', '未计入', '未导入', '附件已保留']);
  expect([filesBookedNothing(root), filesUnread(root)]).toEqual([1, 1]);
  // Until the member results arrive nothing is said of a member.
  const [waiting] = buildImportTree([{ ...item, job: { ...item.job, member_results: undefined } }]);
  expect(filesBookedNothing(waiting)).toBe(0);
  // An older receipt lists no members: its own counts say whether anything was booked.
  const bare = (ok: number, rows_dup: number) => { const old = { ...item, id: 'old', filename: 'old.csv', directory: false, preview: null, job: { ...item.job!, member_results: undefined, result: { ...result, ok, rows_dup, table_summary: undefined } } } as typeof item; return importState(old, buildImportTree([old])[0]).label; };
  expect([bare(0, 0), bare(2, 0), bare(0, 2)]).toEqual(['未计入', '处理完成', '处理完成']);
});
