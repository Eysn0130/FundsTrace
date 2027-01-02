import { useEffect, useId, useRef, useState } from 'react';
import type { ImportJob, RowAmountChoice, RowDirectionPage, RowStatusChoice } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { linkAbortSignal } from '../panel/cancellation';
import { Modal } from '../components/Modal';
import { displayTradeTime, formatMoney } from '../lib/format';

export type RowWay = 'in' | 'out' | null;
type Place = Readonly<{ member_path: string; source_row: number }>;

/** Say in or out for one original row, or take it back; resolves with the finished import that replaced its source. */
export async function settleRowDirection(client: FundsCaseClientV1, sourceId: string, { member_path, source_row }: Place, direction: RowWay, signal: AbortSignal): Promise<ImportJob> {
  if (!client.answerRowDirections) throw new Error('当前案件不可编辑，请等待读取完成或重新打开。');
  return finished(client, (await client.answerRowDirections(sourceId, { rows: [{ member_path, source_row, direction }] }, signal)).import_id, '收付方向', signal);
}

/** The same said at once for the ``accounts`` own accounts of the row's table that ask it, or taken back for those told so. */
export async function settleAccountsAlike(client: FundsCaseClientV1, sourceId: string, { member_path, source_row }: Place, direction: RowWay, accounts: number, signal: AbortSignal): Promise<ImportJob> {
  if (!client.answerImport) throw new Error('当前案件不可编辑，请等待读取完成或重新打开。');
  return finished(client, (await client.answerImport(sourceId, { answers: [{ member_path, source_row, field: 'direction', value: direction }], accounts }, signal)).import_id, '收付方向', signal);
}

export type TableAccount = 'statement' | 'dealings' | null;

/** Say whether the account printed above the row's table is the holder's own, or take it back. */
export async function settleTableAccount(client: FundsCaseClientV1, sourceId: string, { member_path, source_row }: Place, value: TableAccount, signal: AbortSignal): Promise<ImportJob> {
  if (!client.answerImport) throw new Error('当前案件不可编辑，请等待读取完成或重新打开。');
  return finished(client, (await client.answerImport(sourceId, { answers: [{ member_path, source_row, field: 'account', value }] }, signal)).import_id, '本方账号', signal);
}

export type RowStatus = RowStatusChoice['value'];

/** Say whether one original row counts, or take it back. */
export async function settleRowStatus(client: FundsCaseClientV1, sourceId: string, { member_path, source_row }: Place, value: RowStatus, signal: AbortSignal): Promise<ImportJob> {
  if (!client.answerImport) throw new Error('当前案件不可编辑，请等待读取完成或重新打开。');
  return finished(client, (await client.answerImport(sourceId, { answers: [{ member_path, source_row, field: 'status', value }] }, signal)).import_id, '是否计入', signal);
}

/** Say what one original row moved that writes no amount ("in:2500.00", or the amount alone where the row says which way), or take it back. */
export async function settleRowAmount(client: FundsCaseClientV1, sourceId: string, { member_path, source_row }: Place, value: string | null, signal: AbortSignal): Promise<ImportJob> {
  if (!client.answerImport) throw new Error('当前案件不可编辑，请等待读取完成或重新打开。');
  return finished(client, (await client.answerImport(sourceId, { answers: [{ member_path, source_row, field: 'amount', value }] }, signal)).import_id, '交易金额', signal);
}

async function finished(client: FundsCaseClientV1, importId: string, what: string, signal: AbortSignal): Promise<ImportJob> {
  for (let delay = 150; ; delay = Math.min(delay * 1.5, 2000)) {
    const job = await client.job(importId, signal);
    if (job.case_id !== client.binding.caseId || job.import_id !== importId) throw new Error('导入进度与当前案件不一致。');
    if (job.stage === 'done') return job;
    if (job.stage === 'error') throw new Error(job.error || `${what}未能写入，原记录未改动。`);
    await new Promise(resolve => setTimeout(resolve, delay));
    if (signal.aborted) throw new DOMException('操作已中止。', 'AbortError');
  }
}

/** ``settled``: the direction shown comes from the whole column or from a rule, so that there is no answer of the row to
 * take back; ``basis`` says what it rests on; ``accounts``: how many accounts of its table one answer may settle. */
export function RowDirectionSelect({ value, place, disabled, settled = false, basis, accounts, onChange }: { value: RowWay; place: string; disabled: boolean; settled?: boolean; basis?: string; accounts?: number; onChange: (value: RowWay, accounts?: number) => void }) {
  // The control that was used is disabled while its answer is written, and takes the focus back after it.
  const control = useRef<HTMLSelectElement>(null), used = useRef(false);
  useEffect(() => {
    if (disabled || !used.current) return;
    used.current = false;
    const now = document.activeElement;
    if (!now || now === document.body || now.contains(control.current)) control.current?.focus({ preventScroll: true });
  }, [disabled]);
  return <select ref={control} className="ft-row-direction" aria-label={`${place}收付方向`} title={basis} aria-description={basis} value={value ?? ''} disabled={disabled}
    onChange={event => {
      used.current = true;
      const [all, way] = event.target.value.split(':');
      if (way === undefined) onChange((all || null) as RowWay); else onChange((way || null) as RowWay, accounts);
    }}>
    {!(settled && value) && <option value="">待定</option>}<option value="in">收入</option><option value="out">支出</option>
    {!!accounts && <optgroup label={`本表 ${accounts} 个账号相同`}>
      {([['', '待定'], ['in', '收入'], ['out', '支出']] as const).filter(([way]) => way !== (value ?? '')).map(([way, name]) => <option key={way} value={`all:${way}`}>{name}</option>)}
    </optgroup>}
  </select>;
}

export function TableAccountSelect({ value, place, disabled, onChange }: { value: TableAccount; place: string; disabled: boolean; onChange: (value: TableAccount) => void }) {
  return <select className="ft-row-direction" aria-label={`${place}表上方的账号`} value={value ?? ''} disabled={disabled}
    onChange={event => onChange((event.target.value || null) as TableAccount)}>
    <option value="">待定</option><option value="statement">本方账号</option><option value="dealings">对方账号</option>
  </select>;
}

const statusNames: Record<NonNullable<RowStatus>, string> = { counted: '计入', not_counted: '不计入' };

/** ``choice.against``: what the original says otherwise, shown beside the answer that stands. */
export function RowStatusSelect({ choice, place, disabled, onChange }: { choice: RowStatusChoice; place: string; disabled: boolean; onChange: (value: RowStatus) => void }) {
  return <><select className="ft-row-direction" aria-label={`${place}是否计入`} title={choice.reason ?? undefined} aria-description={choice.against ?? choice.reason ?? undefined} value={choice.value ?? ''} disabled={disabled}
    onChange={event => onChange((event.target.value || null) as RowStatus)}>
    <option value="">待定</option>{choice.candidates.map(value => <option key={value} value={value}>{statusNames[value]}</option>)}
  </select>{choice.against && <small>{choice.against}</small>}</>;
}

const AMOUNT = /^(?:0|[1-9]\d{0,14})(?:\.\d{1,2})?$/;

/** The amount of a row whose original writes none: what the balances prove stands ready to be taken, anything else is written. */
export function RowAmountEntry({ choice, place, disabled, onChange }: { choice: RowAmountChoice; place: string; disabled: boolean; onChange: (value: string | null) => void }) {
  const standing = choice.value ?? choice.proved ?? '', split = standing.includes(':') ? standing.split(':') : ['', standing];
  const ways = choice.ways.filter(way => way !== 'stated');
  const [way, setWay] = useState(split[0]), [figure, setFigure] = useState(split[1]), hint = useId();
  const plain = figure.trim().replace(/[,，]/g, ''), fits = AMOUNT.test(plain) && Number(plain) > 0 && (!ways.length || !!way);
  const value = `${ways.length ? `${way}:` : ''}${plain}`;
  return <form className="ft-row-amount" aria-label={`${place}交易金额`} onSubmit={event => { event.preventDefault(); if (fits && value !== choice.value) onChange(value); }}>
    {!!ways.length && <select className="ft-row-direction" aria-label={`${place}收付方向`} value={way} disabled={disabled} onChange={event => setWay(event.target.value)}>
      <option value="" disabled>方向</option><option value="in">收入</option><option value="out">支出</option>
    </select>}
    <input className="mono" inputMode="decimal" autoComplete="off" aria-label={`${place}金额`} aria-invalid={!!plain && !AMOUNT.test(plain) || undefined} aria-describedby={choice.note ? hint : undefined}
      value={figure} disabled={disabled} onChange={event => setFigure(event.target.value)} />
    <button type="submit" className="ft-text-button" disabled={disabled || !fits || value === choice.value}>计入</button>
    {choice.value && <button type="button" className="ft-text-button" disabled={disabled} onClick={() => onChange(null)}>撤回</button>}
    {choice.note && <small id={hint}>{choice.note}</small>}
  </form>;
}

/** Every row of the case whose direction its original leaves open, whether it counts, or its amount, the answered ones included. */
export function RowDirectionsDialog({ client, scopeSignal, onSettled, onClose }: {
  client: FundsCaseClientV1; scopeSignal: AbortSignal; onSettled: () => void; onClose: () => void;
}) {
  const [page, setPage] = useState(1), [reload, setReload] = useState(0);
  const [data, setData] = useState<RowDirectionPage>(), [error, setError] = useState(''), [busy, setBusy] = useState('');
  const writing = useRef<AbortController | undefined>(undefined);
  useEffect(() => () => writing.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController(), unlink = linkAbortSignal(scopeSignal, controller);
    client.rowDirections!(page, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      if (value.case_id !== client.binding.caseId || value.page !== page) throw new Error('来源记录与当前案件不一致');
      setData(value); setError('');
    }).catch(reason => { if (!controller.signal.aborted) setError((reason as Error).message); });
    return () => { unlink(); controller.abort(); };
  }, [client, scopeSignal, page, reload]);
  // Answered rows move behind those that wait: what follows them is then this same page, read again.
  const answered = useRef(false);
  const next = () => { if (answered.current) setReload(value => value + 1); else setPage(page + 1); answered.current = false; };
  async function choose(row: RowDirectionPage['items'][number], direction: RowWay, status: RowStatus = null, amount: string | null = null) {
    const controller = writing.current = new AbortController(), unlink = linkAbortSignal(scopeSignal, controller);
    setBusy(`${row.source_id}:${row.record_no}`); setError('');
    try {
      const job = row.row_amount ? await settleRowAmount(client, row.source_id, row, amount, controller.signal) : row.row_status ? await settleRowStatus(client, row.source_id, row, status, controller.signal)
        : await settleRowDirection(client, row.source_id, row, direction, controller.signal);
      // The other rows of that file now belong to the import that replaced it; every row keeps its place in the list.
      setData(current => current && { ...current, items: current.items.map(item => item.source_id !== row.source_id ? item
        : { ...item, source_id: job.import_id, ...(item.record_no !== row.record_no ? {} : row.row_amount ? { row_amount: { ...row.row_amount, value: amount } } : row.row_status ? { row_status: { ...row.row_status, value: status } } : { direction }) }) });
      if (row.row_amount ? row.row_amount.value === null : row.row_status ? row.row_status.value === null : row.direction === null) answered.current = true;
      onSettled();
    } catch (reason) {
      if (!controller.signal.aborted) { setError((reason as Error).message); setReload(value => value + 1); }
    } finally { unlink(); if (!controller.signal.aborted) setBusy(''); }
  }
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  return <Modal title="收付待定" className="modal row-directions-dialog" onClose={onClose} busy={!!busy}>
    {error && <div role="alert" className="error-banner">{error}{!data && <button onClick={() => setReload(value => value + 1)}>重新加载</button>}</div>}
    <div className="table-scroll" role="region" tabIndex={0} aria-label="收付待定的原行" aria-busy={!data || !!busy}>
      <table className="flow-table"><thead><tr>
        <th scope="col">来源</th><th scope="col">交易时间</th><th scope="col">对方</th><th scope="col">原格</th><th scope="col">原因</th>
        <th scope="col" className="align-right">金额</th><th scope="col">认定</th>
      </tr></thead><tbody>
        {data?.items.map(row => <tr key={`${row.filename}:${row.member_path}:${row.record_no}`}>
          <td title={row.filename}>{row.filename} · 原始第 {row.source_row} 行</td>
          <td className="mono time-cell">{displayTradeTime(row)}</td>
          <td>{row.party.name || row.party.account ? <>{row.party.name}{row.party.account && <small className="mono">{row.party.account}</small>}</> : '—'}</td>
          <td className="row-direction-cells">{row.cells.length ? row.cells.map((cell, index) => <span key={index}>{cell.heading}「{cell.raw}」</span>) : row.summary || '—'}</td>
          <td className="row-direction-note">{row.note}{!!row.covers && <small>同表另有 {row.covers} 行{row.currency ? ` ${row.currency} 记录` : ''}随本行认定</small>}</td>
          <td className="align-right money-cell mono"><span className="ledger-amount">{row.amount == null ? '金额待定' : formatMoney(row.amount)}</span><small>{row.currency || '未标注币种'}</small></td>
          <td>{row.row_amount
            ? <RowAmountEntry key={row.row_amount.value ?? ''} choice={row.row_amount} place={`${row.filename}原始第 ${row.source_row} 行`} disabled={!!busy || !client.answerImport}
              onChange={amount => void choose(row, null, null, amount)} />
            : row.row_status
            ? <RowStatusSelect choice={{ ...row.row_status, reason: null }} place={`${row.filename}原始第 ${row.source_row} 行`} disabled={!!busy || !client.answerImport}
              onChange={status => void choose(row, null, status)} />
            : <RowDirectionSelect value={row.direction} place={`${row.filename}原始第 ${row.source_row} 行`} disabled={!!busy || !client.answerRowDirections}
              onChange={direction => void choose(row, direction)} />}
            {row.counted_as && !row.direction && !row.row_status?.value && <small>暂按{row.counted_as === 'in' ? '收入' : '支出'}计入</small>}
            {busy === `${row.source_id}:${row.record_no}` && <small role="status">正在重新核对本文件…</small>}</td>
        </tr>)}
      </tbody></table>
      {!data && !error && <div role="status" className="empty-state"><span className="loading-mark" />正在读取来源记录…</div>}
      {data && !data.items.length && <div className="empty-state"><h3>没有收付待定的原行</h3></div>}
    </div>
    {pages > 1 && <div className="source-pagination"><button className="ft-text-button" disabled={page <= 1 || !!busy} onClick={() => { answered.current = false; setPage(page - 1); }}>上一页</button><span>{page} / {pages}</span>
      <button className="ft-text-button" disabled={page >= pages || !!busy} onClick={next}>下一页</button></div>}
  </Modal>;
}
