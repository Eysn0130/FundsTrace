import { useId } from 'react';
import type { ColumnQuestionState, ColumnUseDecision } from '../../../contracts/api-v1';
import { fieldNames } from './import-fields';
import { canWithdrawColumn, type ImportItem, type ImportWorkflow } from './import-workflow.mjs';
import { answersFor, optionName, questionName, valueQuestions, type ValueQuestion } from './import-value-questions';
import { ImportCellValue, ImportTable } from './ImportTable';
import { ImportIcon } from './ImportTree';

const reasonNames = { improvable: '识别依据不足', undecidable: '原件无法确定', unfinished: '尚未查完' };
type Document = Record<string, unknown>;
type Entry = Record<string, string>;
const inRegion = (document: Document, scope: { member_path: string; header_row: number }) =>
  document.member_path === scope.member_path && document.header_row === scope.header_row;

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
export function ImportColumnMappings({ item, documents, mappingRows, classified, disabled, canApply, canAsk, flow, onEdit, onAnswer }: {
  item: ImportItem; documents: Document[]; mappingRows: Entry[]; classified: boolean; disabled: boolean;
  canApply: boolean; canAsk: boolean; flow: ImportWorkflow | null; onEdit(field: string): void; onAnswer?(control: string): void;
}) {
  const checked = item.checkedColumns ?? [];
  const prefix = useId(), complete = item.phase === 'done';
  const queryNames = documents.flatMap(queryNameCells);
  const regions: Document[] = documents.flatMap(document => {
    const headings = document.region_columns as Record<string, unknown> | undefined;
    const headers = Array.isArray(document.header_rows) ? document.header_rows : [];
    // The first heading is already shown. Expand only later regions with
    // a question or decision, never every page of a long statement.
    const relevant = new Set([...(item.columnQuestions ?? []), ...(item.columnDecisions ?? []).map(d => d.scope), ...valueQuestions(document)]
      .filter(scope => scope.member_path === document.member_path).map(scope => scope.header_row));
    return [document, ...headers.filter(row => Number.isInteger(row) && row > 0 && row !== document.header_row && relevant.has(row))
      .map(row => {
        const labels = headings?.[String(row)];
        return { ...document, header_row: row, columns: labels === 'same_as_first' ? document.columns : labels };
      })];
  });
  const rows = regions.flatMap(document => Array.isArray(document.columns)
    ? document.columns.flatMap((column, index) => typeof column === 'string' ? [{ document, column, index: index + 1 }] : []) : []);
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
    const agreed = entries.find(row => row.basis === 'model_agreed');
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
  const canReopen = complete && canApply && !item.loadingMembers && item.job?.source_available && !item.directory && !multiple && !item.job?.withdrawn
    && item.job?.result?.batch_id && item.job.result.source_id === item.importId
    && (item.preview?.ready_evidence?.revision || item.resume?.request?.ready_revision)
    && documents.length === 1 && documents[0].header_row != null
    && (item.preview?.automatic === true || !item.preview && item.resume?.source_available
      || fields.some(field => field.agreed?.field === 'summary'));
  // An answer goes through a preview of the whole source. A finished import opens its replacement with it.
  const sourceDocuments = ((complete ? item.job?.result?.table_summary : item.preview?.table_summary)?.documents ?? []) as Document[];
  const canAnswer = !disabled && !item.dirty && !checked.length && (item.phase === 'ready'
    ? !!(item.preview?.ready_evidence?.revision ?? item.preview?.layout_review?.revision)
    : complete && canApply && !item.loadingMembers && !!item.job?.source_available && !item.job.withdrawn && !item.directory && !item.batch
      && !!item.job.result?.batch_id && item.job.result.source_id === item.importId
      && !!(item.preview?.ready_evidence?.revision || item.resume?.request?.ready_revision)
      && !mappingRows.some(row => row.basis === 'manual_override'));
  function valueStatus(question: ValueQuestion, location: string) {
    const name = questionName(question), label = `${name}，${location}`;
    const answer = (value: ValueQuestion['value']) => {
      onAnswer?.(label);
      void flow?.answerValues(item.id, answersFor(sourceDocuments, question, value));
    };
    return <span key={question.reading} className={`ft-status-cell ft-column-choice${question.value === null ? ' ft-column-pending' : ''}`}
      data-tone={question.value === null ? 'warning' : 'success'}>
      <span>{question.value === null ? '待核' : '已确认'}</span>
      <select data-value-question={question.value === null ? 'open' : 'answered'} aria-label={label} disabled={!canAnswer}
        value={question.value ?? ''} onChange={event => answer(event.target.value as ValueQuestion['value'])}>
        {question.value === null && <option value="" disabled>{name}</option>}
        {question.options.map(value => <option key={value} value={value}>{optionName(question, value)}</option>)}
      </select>
      {question.value !== null && canAnswer && <button type="button" className="ft-text-button" aria-label={`撤回${label}`}
        onClick={() => answer(null)}>撤回</button>}
    </span>;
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
      : cell.reason === 'field_rule_only' ? '请确认原列' : cell.reason_class && reasonNames[cell.reason_class];
    return <span className="ft-status-cell ft-column-choice ft-column-pending">
      {name}待核{detail && ` · ${detail}`}
      {canEditFile && <button type="button" className="ft-text-button" aria-label={`改选${field}`} onClick={() => onEdit(cell.field)}>改选</button>}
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
        <span key={index}>{document.header_row != null ? `表头第 ${String(document.header_row)} 行` : '表头未能唯一识别'}{index < documents.length - 1 ? '；' : ''}</span>)
        : classified ? '表头未识别' : '表头行未确定'}
        {fields.length > 0 && <> · 已识别 {fields.filter(row => row.entries.length).length} / {fields.length} 个字段</>}</p>
      {item.dirty && <span>映射已修改</span>}
      {!!canReopen && <button type="button" className="ft-text-button" disabled={disabled || !!checked.length}
        onClick={() => void flow?.reviewMapping(item.id)}>重新核对字段</button>}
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
    {item.columnError && <p role="alert">{item.columnError}</p>}
    {item.columnHistory && <p role="status">原件曾变化或缺失，原字段记录仅供查看。请重新核对字段后再确认。</p>}
    {complete && !item.columnHistory && !!suggestions.length && <p role="status">本批次尚未采用以下建议。{canApply
      ? '可先预览替换结果，确认导入后才会替换原批次。' : '请在导入记录中核对原件。'}</p>}
    <ImportTable fillToSlot resizable={false} className="ft-mapping-scroll" label="字段映射，可上下左右滚动"
      headings={['原始表头','识别字段','状态']} widths={[234,234,228]}><tbody>
      {fields.map(({ column, index, document, entries, suggestions, frozen }, idx) => {
        const cell = !entries.length ? pending.find(q => q.column === index && inRegion(document, q)) : undefined;
        const manual = entries.find(entry => entry.basis === 'manual_override' && item.mapping[entry.field] === column);
        const name = entries.map(row => fieldNames[row.field] || row.field).join('、');
        const location = `表头第 ${String(document.header_row)} 行第 ${index} 列`;
        const query = !entries.length && !suggestions.length && queryNames.find(cell => cell.document.member_path === document.member_path
          && cell.row === document.header_row && cell.column === index
          && (cell.value === column || `${cell.value} [列${index}]` === column));
        const choose = query && query.manual && editable && !item.directory && !item.mapping.self_name
          && item.preview?.ready_evidence?.revision && item.preview.table_summary?.documents?.length === 1
          && item.preview.columns[index - 1] === column;
        const deciding = cell?.state === 'deciding';
        const values = valueQuestions(document).filter(row => row.header_row === document.header_row && row.column === index);
        const needsReview = !deciding && (choose || cell?.state === 'undecided');
        return <tr key={idx}>
          <td><ImportCellValue>{column}</ImportCellValue>
            {(regions.length > documents.length || !!suggestions.length || !!query || !!cell || !!values.length) && <small>{location}</small>}</td>
          <td>{suggestions.length ? suggestions.map(row => {
            if (item.columnHistory) return <span key={row.position}>{fieldNames[row.field]}</span>;
            const id = prefix + row.position;
            return <div className="ft-column-choice" key={id}>
              <input id={id} type="checkbox" aria-describedby={deciding ? undefined : id + '-status'}
                checked={checked.includes(row.position)} disabled={!allowConfirm}
                onChange={event => change(row, event.target.checked)} />
              <label htmlFor={id}>{fieldNames[row.field]}<span className="ft-sr-only">，{location}</span></label>
              {canEditFile && <button type="button" className="ft-text-button" aria-label={`改选${fieldNames[row.field]}`} onClick={() => onEdit(row.field)}>改选</button>}
            </div>;
          }) : <ImportCellValue>{name || '—'}</ImportCellValue>}</td>
          <td data-reason={cell?.reason ?? undefined}
            data-tone={values.some(row => row.value === null) ? 'warning' : entries.length ? 'success' : needsReview ? 'warning' : 'muted'}>
            {values.map(question => valueStatus(question, location))}
            {values.length > 0 && !deciding && !query && !suggestions.length && !cell && !entries.some(row => row.basis === 'manual_override') && !frozen ? null
              : deciding ? questionStatus(cell) : query ? <span className="ft-status-cell ft-column-choice">
              {choose ? <><span className="ft-column-pending">本方户名待核</span><button type="button" className="ft-text-button"
                aria-label={`改选本方户名，${location}`} onClick={() => onEdit('self_name')}>改选</button></> : '未作本方户名'}
            </span> : suggestions.length ? suggestions.map(row => <div key={row.position} id={prefix + row.position + '-status'} className="ft-column-choice">
              {item.columnHistory ? '原建议 · 仅供查看' : row.basis === 'remembered_confirmation' ? '上次确认 · 待确认' : '建议 · 待确认'}
            </div>) : cell ? questionStatus(cell) : <span className="ft-status-cell ft-column-choice">
              <ImportIcon name={entries.length ? 'import-circle-check' : 'import-circle'} />
              <span>{entries.some(row => row.basis === 'manual_override') ? '已确认' : entries.length ? '已识别' : '未映射'}</span>
              {canEditFile && manual && item.preview?.ready_evidence && <button type="button" className="ft-text-button"
                aria-label={`撤销确认，${name}，${location}`} onClick={() => {
                  const mapping = { ...item.mapping };
                  delete mapping[manual.field];
                  flow?.edit(item.id, { mapping });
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
