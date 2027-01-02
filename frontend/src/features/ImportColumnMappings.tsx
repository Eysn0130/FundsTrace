import { useId } from 'react';
import type { ColumnQuestionState, ColumnUseDecision, DirectionValues, PartyColumn } from '../../../contracts/api-v1';
import { fieldNames, headingWithoutMoney, missingItems, openField } from './import-fields';
import { adoptedColumn, amountUnread, namesAmount, canWithdrawColumn, isPacked, packedMapping, type ImportItem, type ImportWorkflow } from './import-workflow.mjs';
import { ImportCellValue, ImportTable } from './ImportTable';
import { ImportIcon } from './ImportTree';

const reasonNames = { improvable: '识别依据不足', undecidable: '原件无法确定', unfinished: '尚未查完' };
type Document = Record<string, unknown>;
type Entry = Record<string, string>;
const inRegion = (document: Document, scope: { member_path: string; header_row: number }) =>
  document.member_path === scope.member_path && document.header_row === scope.header_row;

type OpenFlag = { value: string; rows: number; waiting: number; direction: 'in' | 'out' | null };
type OpenFlags = { header_row: number; column: number; values: OpenFlag[] };
type OpenParty = { header_row: number; column: number; heading: string; waiting: number; use: PartyColumn['use'] | null;
  suggested?: { use: PartyColumn['use']; numbers: number } };
type OpenClock = { heading: string; rows: number };
const openClocks = (document: Document) => (document.open_clocks ?? []) as OpenClock[];
const openParties = (document: Document) => (document.party_columns ?? []) as OpenParty[];
const partyUses: Record<PartyColumn['use'], string> = { account: '对方账号', name: '对方户名', both: '对方账号和户名', none: '不是对方' };
const openFlags = (document: Document) => (document.direction_values ?? []) as OpenFlags[];

// A query annotation names the subject of an inquiry. It supplies a location
// for the user to check, not evidence of a holder or a model decision.
function queryNameCells(document: Document) {
  const pending = document.pending_mapping, headers = document.header_rows;
  if (!Array.isArray(pending) || !Array.isArray(headers)) return [];
  const regions = new Set(headers);
  const cells: { document: Document; row: number; column: number; value: string; manual: boolean }[] = [];
  for (const entry of pending) {
    if (entry?.field !== 'self_name' || entry.reason_code !== 'query_name_unverified' || !Array.isArray(entry.cells)) continue;
    for (const cell of entry.cells) {
      const { row, column, value } = cell ?? {};
      if (!Number.isInteger(row) || row < 1 || !regions.has(row) || !Number.isInteger(column) || column < 1
        || typeof value !== 'string') continue;
      cells.push({ document, row, column, value, manual: entry.manual_choice === true && headers.length === 1 });
    }
  }
  return cells;
}

// Structural conflicts can be outside the header, including the original file
// or sheet name. None of these locations is a selectable header column.
function accountLocations(document: Document) {
  const pending = document.pending_mapping;
  if (!Array.isArray(pending)) return [];
  const locations = new Set<string>();
  for (const entry of pending) {
    if (entry?.field !== 'self_account' || !Array.isArray(entry.cells)) continue;
    for (const cell of entry.cells) {
      const { row, column, value, source } = cell ?? {};
      if (typeof value !== 'string') continue;
      if (source === '文件名' || source === '工作表名') locations.add(`${source} · ${value}`);
      else if (Number.isInteger(row) && row > 0 && Number.isInteger(column) && column > 0)
        locations.add(`原第 ${row} 行第 ${column} 列 · ${value}`);
    }
  }
  return [...locations];
}

// A repeated heading can refer to another physical column, sheet or table region.
// Suggestions and withdrawals always belong to a position, never a heading string.
export function ImportColumnMappings({ item, documents, mappingRows, classified, disabled, canApply, canAsk, flow, onEdit }: {
  item: ImportItem; documents: Document[]; mappingRows: Entry[]; classified: boolean; disabled: boolean;
  canApply: boolean; canAsk: boolean; flow: ImportWorkflow | null; onEdit(field: string): void;
}) {
  const checked = item.checkedColumns ?? [];
  const prefix = useId(), complete = item.phase === 'done';
  const queryNames = documents.flatMap(queryNameCells);
  const regions: Document[] = documents.flatMap(document => {
    const headings = document.region_columns as Record<string, unknown> | undefined;
    const headers = Array.isArray(document.header_rows) ? document.header_rows : [];
    // The first heading is already shown. Expand only later regions with
    // a question or decision, never every page of a long statement.
    const relevant = new Set([...(item.columnQuestions ?? []), ...(item.columnDecisions ?? []).map(d => d.scope)]
      .filter(scope => scope.member_path === document.member_path).map(scope => scope.header_row)
      .concat(openFlags(document).map(flags => flags.header_row)));
    return [document, ...headers.filter(row => Number.isInteger(row) && row > 0 && row !== document.header_row && relevant.has(row))
      .map(row => {
        const labels = headings?.[String(row)];
        return { ...document, header_row: row, columns: labels === 'same_as_first' ? document.columns : labels };
      })];
  });
  const rows = regions.flatMap(document => headingWithoutMoney(document)
    ? document.heading_without_money.columns.flatMap((column, index) => column
      ? [{ document: { ...document, header_row: document.heading_without_money.row }, column, index: index + 1 }] : [])
    : Array.isArray(document.columns)
    ? document.columns.flatMap((column, index) => typeof column === 'string' ? [{ document, column, index: index + 1 }] : []) : []);
  // A clock the table writes that nothing proves to be the payment's: said once for each table.
  const clocks = documents.flatMap(document => openClocks(document).length ? [{ headings: openClocks(document).map(clock => `“${clock.heading}”`).join('、'),
    rows: Math.max(...openClocks(document).map(clock => clock.rows)) }] : []);
  const unpaid = documents.filter(headingWithoutMoney).length;
  if (!rows.length && !classified) {
    item.preview?.columns.forEach((column, index) => rows.push({ document: {}, column, index: index + 1 }));
  }
  const matches = (decision: ColumnUseDecision, document: Document, index: number) =>
    inRegion(document, decision.scope) && decision.column === index;
  const fields = rows.map(({ document, column, index }) => {
    const evidence = mappingRows.filter(entry =>
      (!entry.member_path || entry.member_path === document.member_path) &&
      (!entry.header_row || entry.header_row === String(document.header_row)) &&
      (entry.column_index ? entry.column_index === String(index) : entry.column === column));
    const entries = [...new Map(evidence.map(row => [row.field, row])).values()];
    const decisions = (item.columnDecisions ?? []).filter(row => matches(row, document, index));
    const suggestions = entries.length ? [] : decisions.filter(row => row.status === 'suggested');
    // Mapping evidence determines the displayed field. The matching receipt
    // only enables actions such as withdrawal, never a second status.
    const agreed = entries.find(adoptedColumn);
    const frozen = agreed && decisions.find(row => canWithdrawColumn(row) && row.field === agreed.field);
    return { column, index, document, entries, suggestions, frozen, agreed };
  });
  // Legacy receipts have no trustworthy titles for later regions. Show
  // their physical positions without a checkbox or a borrowed column name.
  const unlabelled = (item.columnDecisions ?? []).filter(decision => decision.status === 'suggested'
    && regions.some(doc => inRegion(doc, decision.scope))
    && !rows.some(row => matches(decision, row.document, row.index)));
  const suggestions = fields.flatMap(row => row.suggestions);
  const selected = checked.filter(id => suggestions.some(row => row.position === id));
  const pending = (item.columnQuestions ?? []).filter(cell => cell.state !== 'decided'
    && regions.some(doc => inRegion(doc, cell)));
  const accountIssues = documents.flatMap(document => {
    const locations = accountLocations(document);
    if (!locations.length || mappingRows.some(entry => entry.field === 'self_account'
      && entry.member_path === document.member_path && entry.header_row === String(document.header_row))) return [];
    const question = pending.find(cell => !cell.column && cell.field === 'self_account' && inRegion(document, cell));
    return [{ document, locations, question }];
  });
  const allowConfirm = !disabled && !item.dirty && (item.phase === 'ready' || complete && canApply && !item.job?.withdrawn);
  // A batch action must never choose between competing suggestions,
  // include an unnamed column, or silently discard another sheet's selection.
  const batch = suggestions.length > 1 && !unlabelled.length && !item.columnsPending
    && selected.length === checked.length && !pending.some(cell => cell.state === 'deciding')
    && suggestions.every(row => inRegion(row.scope, suggestions[0].scope))
    && new Set(suggestions.map(row => row.column)).size === suggestions.length
    && new Set(suggestions.map(row => row.field)).size === suggestions.length
    && fields.every(row => !row.suggestions.length || row.column.trim());
  const editable = !disabled && !item.dirty && item.phase === 'ready';
  const multiple = documents.length > 1 || documents.some(d => Array.isArray(d.header_rows) && d.header_rows.length > 1);
  const canEditFile = editable && !multiple && !item.directory;
  // A file inside an archive has columns of its own.
  const packed = isPacked(item.preview) && documents.length === 1 ? packedMapping(item, String(documents[0].member_path)) : undefined;
  const mode = packed?.mode ?? item.mode, mapping = packed?.mapping ?? item.mapping;
  // Meanings said for words and confirmed suggestions start the review again; a column chosen by hand is not taken over.
  const confirmed = [...item.job?.result?.model_mapping ?? [],
    ...(item.columnDecisions ?? []).filter(row => row.status === 'frozen').map(row => ({ ...row.scope, field: row.field, column: row.column }))];
  const chosen = mappingRows.filter(row => row.basis === 'manual_override');
  const byHand = chosen.some(row => !confirmed.some(own => own.field === row.field && String(own.column) === row.column_index
    && (!row.member_path || own.member_path === row.member_path) && (!row.header_row || String(own.header_row) === row.header_row)));
  const worded = documents.some(document => openFlags(document).some(flags => flags.values.some(row => row.direction))
    || openParties(document).some(row => row.use));
  const retained = complete && canApply && !item.loadingMembers && item.job?.source_available && !item.directory && !multiple && !item.job?.withdrawn
    && item.job?.result?.batch_id && item.job.result.source_id === item.importId
    && (item.preview?.ready_evidence?.revision || item.resume?.request?.ready_revision)
    && documents.length === 1 && documents[0].header_row != null;
  const canReopen = retained && !byHand
    && (item.preview?.automatic === true || !item.preview && item.resume?.source_available
      || worded || chosen.length > 0 || fields.some(field => field.agreed));
  // One table of which nothing counts: say which item no column gives, never only that it was not recognised.
  // An account written above the heading row waits in a row of its own.
  const summary = item.preview?.table_summary;
  const lacking = (editable || canReopen) && !suggestions.length && !item.columnsPending && !accountIssues.length
    && summary?.documents?.length === 1 && regions.length === 1 && documents[0]?.header_row != null && summary.accepted === 0
    ? missingItems(mode, new Set([...fields.flatMap(row => row.entries.map(entry => entry.field)),
      ...Object.keys(mapping).filter(field => mapping[field])]), summary.reason_counts) : [];
  // The list sent is the whole word of the user: it holds every sheet, not only the one shown.
  const stated: DirectionValues[] = item.directionValues ?? (item.preview?.table_summary?.documents as Document[] | undefined ?? documents).flatMap(document => openFlags(document).map(flags => ({
    member_path: String(document.member_path), header_row: flags.header_row, column: flags.column,
    values: Object.fromEntries(flags.values.filter(row => row.direction).map(row => [row.value, row.direction!])) })))
    .filter(row => Object.keys(row.values).length);
  function state(document: Document, flags: OpenFlags, value: string, direction: string) {
    const place = { member_path: String(document.member_path), header_row: flags.header_row, column: flags.column };
    const same = (row: DirectionValues) => inRegion(place, row) && row.column === place.column;
    const values = { ...stated.find(same)?.values };
    if (direction === 'in' || direction === 'out') values[value] = direction; else delete values[value];
    flow?.edit(item.id, { directionValues: [...stated.filter(row => !same(row)),
      ...(Object.keys(values).length ? [{ ...place, values }] : [])] });
  }
  const explained: PartyColumn[] = item.partyColumns ?? (item.preview?.table_summary?.documents as Document[] | undefined ?? documents)
    .flatMap(document => openParties(document).flatMap(row => row.use
      ? [{ member_path: String(document.member_path), header_row: row.header_row, column: row.column, use: row.use }] : []));
  function explain(document: Document, row: OpenParty, use: string) {
    const place = { member_path: String(document.member_path), header_row: row.header_row, column: row.column };
    flow?.edit(item.id, { partyColumns: [...explained.filter(other => !(inRegion(place, other) && other.column === place.column)),
      ...(use ? [{ ...place, use: use as PartyColumn['use'] }] : [])] });
  }
  function change(row: ColumnUseDecision, tick: boolean) {
    // Each original column can be confirmed for at most one field.
    const competing = suggestions.filter(other => matches(other, row.scope, row.column));
    flow?.checkColumns(item.id, [...checked.filter(id => !competing.some(other => other.position === id)), ...(tick ? [row.position] : [])]);
  }
  function questionStatus(cell: ColumnQuestionState, name = '') {
    const field = cell.column ? `第 ${cell.column} 列` : fieldNames[cell.field];
    if (cell.state === 'deciding') return <span className="ft-column-thinking"><i aria-hidden="true" />{name}<span>判断中</span></span>;
    const detail = cell.reason === 'direction_balance_conflict' ? '方向与账面余额增减相反'
      : cell.reason === 'new_column_suggested' ? '建议保留为新增列'
      : cell.reason === 'model_not_enabled' ? '判断模型未启用，请改选'
      : cell.reason === 'field_rule_only' ? '请确认原列' : cell.reason_class && reasonNames[cell.reason_class];
    return <span className="ft-status-cell ft-column-choice ft-column-pending">
      {name}待核{detail && ` · ${detail}`}
      {canEditFile && <button type="button" className="ft-text-button" aria-label={`改选${field}`} onClick={() => onEdit(/^C\d+$/.test(cell.field)
        ? openField(mode, mapping, { ...item.preview?.table_summary?.reason_counts, ...(cell.reason ? { [cell.reason]: 1 } : {}) }) : cell.field)}>改选</button>}
      {editable && canAsk && cell.reason_class === 'unfinished' && cell.reason !== 'question_limit' &&
        <button type="button" className="ft-text-button" aria-label={`重新判断${field}`} onClick={() => void flow?.askColumn(item.id, cell.position)}>重新判断</button>}
    </span>;
  }
  function question(cell: ColumnQuestionState) {
    const label = cell.column ? `第 ${cell.column} 列` : fieldNames[cell.field];
    return <tr key={cell.position}>
      <td>{multiple ? `表头第 ${cell.header_row} 行` : '—'}</td>
      <td>—</td>
      <td data-tone={cell.state === 'undecided' ? 'warning' : 'muted'} data-reason={cell.reason ?? undefined}>
        {questionStatus(cell, label)}
      </td>
    </tr>;
  }
  return <>
    <div className="ft-section-heading">
      <h4>字段映射</h4>
      <p className="ft-header-detection">{documents.length ? documents.map((document, index) =>
        <span key={index}>{document.header_row != null ? `表头第 ${String(document.header_row)} 行`
          : headingWithoutMoney(document) ? `表头第 ${document.heading_without_money.row} 行` : '表头未能唯一识别'}{index < documents.length - 1 ? '；' : ''}</span>)
        : classified ? '表头未识别' : '表头行未确定'}
        {fields.length > 0 && <> · 已识别 {fields.filter(row => row.entries.length).length} / {fields.length} 个字段</>}</p>
      {item.dirty && <span>映射已修改</span>}
      {!!canReopen && <button type="button" className="ft-text-button" disabled={disabled || !!checked.length}
        onClick={() => void flow?.reviewMapping(item.id)}>重新核对字段</button>}
      {!!retained && byHand && <span>列为手工指定，如需更改，请删除该文件后重新导入</span>}
      {!!item.columnsPending && <span className="ft-column-thinking" role="status"><i aria-hidden="true" />正在识别 {item.columnsPending} 个字段</span>}
      {batch && !item.columnHistory && (!complete || canApply) && <button type="button" className="ft-text-button"
        disabled={!allowConfirm} onClick={() => void flow?.confirmColumns(item.id, suggestions.map(row => row.position))}>
        全部确认并预览（{suggestions.length}）</button>}
      {!!suggestions.length && !item.columnHistory && (!complete || canApply) && <button type="button" className="ft-text-button"
        disabled={!allowConfirm || !selected.length} onClick={() => void flow?.confirmColumns(item.id, selected)}>
        {complete ? '确认并预览替换' : '确认所选'}（{selected.length}）</button>}
    </div>
    {!complete && !!checked.length && <p role="status">{selected.length === checked.length
      ? '请先确认所选建议，或取消勾选后按原映射导入。' : '其他工作表有已勾选的建议，请分别确认或取消勾选。'}</p>}
    {unpaid > 0 && <p role="status" data-tone="warning">{documents.length > 1 ? `${unpaid} 张表` : ''}未识别到交易金额列，整表未计入，这类表暂不能手工指定列。</p>}
    {editable && amountUnread(summary) && !namesAmount(item.preview?.columns ?? []) && <p role="status" data-tone="warning">未识别到交易金额列，整表未计入，这类表暂不能手工指定列。</p>}
    {clocks.map(({ headings, rows }, index) => <p key={index} role="status" data-tone="warning">{headings}不能证明是交易时刻，{rows} 笔按交易日期计入，时刻未证。</p>)}
    {!!lacking.length && <p role="status" data-tone="warning">尚缺{lacking.join('、')}，整表未计入。请指出所在的列；原件没有写明时不能入账。</p>}
    {item.columnError && <p role="alert">{item.columnError}</p>}
    {item.columnHistory && <p role="status">原件曾变化或缺失，原字段记录仅供查看。请重新核对字段后再确认。</p>}
    {complete && !item.columnHistory && !!suggestions.length && <p role="status">本批次尚未采用以下建议。{canApply
      ? '可先预览替换结果，确认导入后才会替换原批次。' : '请在导入记录中核对原件。'}</p>}
    <ImportTable fillToSlot resizable={false} className="ft-mapping-scroll" label="字段映射，可上下左右滚动"
      headings={['原始表头','识别字段','状态']} widths={[234,234,228]}><tbody>
      {fields.map(({ column, index, document, entries, suggestions, frozen }, idx) => {
        const cell = !entries.length ? pending.find(q => q.column === index && inRegion(document, q)) : undefined;
        const manual = entries.find(entry => entry.basis === 'manual_override' && mapping[entry.field] === column);
        const name = entries.map(row => fieldNames[row.field] || row.field).join('、');
        const location = `表头第 ${String(document.header_row)} 行第 ${index} 列`;
        const query = !entries.length && !suggestions.length && queryNames.find(cell => cell.document.member_path === document.member_path
          && cell.row === document.header_row && cell.column === index
          && (cell.value === column || `${cell.value} [列${index}]` === column));
        const choose = query && query.manual && editable && !item.directory && !item.mapping.self_name
          && item.preview?.ready_evidence?.revision && item.preview.table_summary?.documents?.length === 1
          && item.preview.columns[index - 1] === column;
        const deciding = cell?.state === 'deciding';
        // The preview still shows the confirmation the user has just taken back.
        const revoked = item.dirty && entries.length > 0 && entries.every(entry => entry.basis === 'manual_override' && mapping[entry.field] !== column);
        const flags = !revoked && entries.some(row => row.field === 'direction') ? regions.flatMap(other =>
          other.member_path === document.member_path && other.header_row === document.header_row
            ? openFlags(other).filter(row => row.header_row === document.header_row && row.column === index) : [])[0] : undefined;
        const meaning = (value: string) => stated.find(row => inRegion(document, row) && row.column === index)?.values[value] ?? '';
        const unsaid = flags?.values.some(row => row.waiting > 0 && !meaning(row.value));
        const party = entries.length ? undefined : regions.flatMap(other =>
          other.member_path === document.member_path && other.header_row === document.header_row
            ? openParties(other).filter(row => row.header_row === document.header_row && row.column === index) : [])[0];
        const use = party && (explained.find(row => inRegion(document, row) && row.column === index)?.use ?? '');
        // Several suggestions for one column share its values.
        const original = (!item.columnHistory && suggestions.length && item.columnValues?.[suggestions[0].position]) || [];
        const needsReview = !deciding && (choose || cell?.state === 'undecided');
        return <tr key={idx}>
          <td><ImportCellValue>{column}</ImportCellValue>
            {(regions.length > documents.length || !!suggestions.length || !!query || !!cell) && <small>{location}</small>}
            {!!original.length &&
              <ul className="ft-column-values" id={prefix + suggestions[0].position + '-values'}>{original.map(row =>
                <li key={row.source_row}><span>第 {row.source_row} 行</span><ImportCellValue>{row.excerpt ? row.value + '…' : row.value}</ImportCellValue></li>)}</ul>}</td>
          <td>{suggestions.length ? suggestions.map(row => {
            if (item.columnHistory) return <span key={row.position}>{fieldNames[row.field]}</span>;
            const id = prefix + row.position;
            return <div className="ft-column-choice" key={id}>
              <input id={id} type="checkbox" aria-describedby={deciding ? undefined : `${id}-status${original.length ? ` ${prefix}${suggestions[0].position}-values` : ''}`}
                checked={checked.includes(row.position)} disabled={!allowConfirm}
                onChange={event => change(row, event.target.checked)} />
              <label htmlFor={id}>{fieldNames[row.field]}<span className="ft-sr-only">，{location}</span></label>
              {canEditFile && <button type="button" className="ft-text-button" aria-label={`改选${fieldNames[row.field]}`} onClick={() => onEdit(row.field)}>改选</button>}
            </div>;
          }) : !party && <ImportCellValue>{revoked ? '—' : name || '—'}</ImportCellValue>}
            {flags?.values.map(row => <div className="ft-column-choice ft-direction-value" key={row.value}>
              <span>{row.value}<small>{row.rows} 行</small></span>
              <select aria-label={`“${row.value}”的收支含义，${location}`} disabled={disabled || item.phase !== 'ready' || !item.preview?.ready_evidence}
                value={meaning(row.value)} onChange={event => state(document, flags, row.value, event.target.value)}>
                <option value="">未指定</option><option value="in">收入</option><option value="out">支出</option>
              </select>
            </div>)}
            {party && <div className="ft-column-choice ft-direction-value">
              <select aria-label={`“${column}”写的是，${location}`} disabled={disabled || item.phase !== 'ready' || !item.preview?.ready_evidence}
                value={use} onChange={event => explain(document, party, event.target.value)}>
                <option value="">未指定</option>
                {Object.entries(partyUses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
              {!use && party.waiting > 0 && <small>{party.waiting} 行</small>}
              {!use && party.suggested && <small>建议：{partyUses[party.suggested.use]}（列内 {party.suggested.numbers} 个不同号码，均非本方账号）</small>}
            </div>}</td>
          <td data-reason={cell?.reason ?? undefined}
            data-tone={unsaid || party && !deciding && (!use || use === party.use && party.waiting > 0) ? 'warning' : party && !deciding ? 'success' : revoked ? 'muted' : entries.length ? 'success' : needsReview ? 'warning' : 'muted'}>
            {deciding ? questionStatus(cell) : query ? <span className="ft-status-cell ft-column-choice">
              {choose ? <><span className="ft-column-pending">本方户名待核</span><button type="button" className="ft-text-button"
                aria-label={`改选本方户名，${location}`} onClick={() => onEdit('self_name')}>改选</button></> : '未作本方户名'}
            </span> : suggestions.length ? suggestions.map(row => <div key={row.position} id={prefix + row.position + '-status'} className="ft-column-choice">
              {item.columnHistory ? '原建议 · 仅供查看' : row.basis === 'remembered_confirmation' ? '上次确认 · 待确认' : '建议 · 待确认'}
            </div>) : cell ? questionStatus(cell) : <span className="ft-status-cell ft-column-choice">
              <ImportIcon name={(entries.length && !revoked && !unsaid || use && !(use === party?.use && party.waiting)) ? 'import-circle-check' : 'import-circle'} />
              <span>{revoked ? '已撤销 · 待重新预览' : unsaid ? '收支含义待指定' : party ? !use ? '对方信息待指定' : use === party.use && party.waiting > 0 ? `已确认 · ${party.waiting} 行待核` : '已确认' : entries.some(row => row.basis === 'manual_override') ? '已确认' : entries.length ? '已识别' : '未映射'}</span>
              {canEditFile && manual && item.preview?.ready_evidence && <button type="button" className="ft-text-button"
                aria-label={`撤销确认，${name}，${location}`} onClick={() => {
                  const rest = { ...mapping };
                  delete rest[manual.field];
                  flow?.edit(item.id, packed ? { memberMappings: [...(item.memberMappings ?? []).filter(row => row.member_path !== packed.member_path),
                    { member_path: packed.member_path, mode: packed.mode, mapping: rest }] } : { mapping: rest });
                }}>撤销确认</button>}
              {editable && frozen && <button type="button" className="ft-text-button" aria-label={`撤回这项，${name}，${location}`}
                onClick={() => void flow?.rejectColumn(item.id, frozen.position)}>撤回这项</button>}
            </span>}
          </td>
        </tr>;
      })}
      {queryNames.filter(cell => !rows.some(row => row.document.member_path === cell.document.member_path
        && row.document.header_row === cell.row && row.index === cell.column
        && (row.column === cell.value || row.column === `${cell.value} [列${cell.column}]`))).map(({ row, column, value }, index) =>
        <tr key={`query-${index}`}>
          <td><ImportCellValue>{value}</ImportCellValue><small>表头第 {row} 行第 {column} 列</small></td>
          <td>—</td><td data-tone="muted">未作本方户名</td>
        </tr>)}
      {unlabelled.map(({ position, scope, column, field }) => <tr key={position}>
        <td>表头第 {scope.header_row} 行第 {column} 列</td>
        <td>—</td>
        <td data-tone="muted">建议用途为{fieldNames[field]}，列名待核，请按原件重新预览</td>
      </tr>)}
      {accountIssues.map(({ document, locations, question }, index) =>
        <tr key={`account-${index}`}>
          <td>{multiple && <small>表头第 {String(document.header_row)} 行</small>}
            {locations.map(location => <div key={location}>{location}</div>)}</td>
          <td>—</td>
          <td data-tone={question?.state === 'deciding' ? 'muted' : 'warning'}>
            {question ? questionStatus(question, fieldNames.self_account) :
              <span className="ft-status-cell ft-column-choice ft-column-pending">本方账号待核</span>}
          </td>
        </tr>)}
      {pending.filter(cell => cell.column ? !rows.some(row => cell.column === row.index && inRegion(row.document, cell))
        : !accountIssues.some(issue => issue.question === cell)).map(question)}
    </tbody></ImportTable>
    {!fields.length && <p>来源未提供可展示的表头。</p>}
  </>;
}
