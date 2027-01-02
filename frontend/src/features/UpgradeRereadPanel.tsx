import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { ImportSession, RereadFact, RereadStatus } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { displayTimeBound } from '../lib/format';
import { linkAbortSignal } from '../panel/cancellation';

const changes = { added: '新增', removed: '移除', changed: '内容变化', display: '显示信息变化', other: '其他变化' } as const;
const reasons: Record<string, string> = {
  disk_full: '磁盘空间不足，没有重读',
  reread_needs_review: '新版本读法需要重新预览确认映射',
  reread_one_side_missing: '旧的合计缺少收入或支出一侧，请重新预览后导入',
  reread_zero_rows_wait: '原先按零金额略过的行写有未认定的数，请重新预览后导入',
  reread_loses_payments: '新的读法会漏掉已经计入的流水，仍按原读法保留，其中的金额可能有误',
  reread_held_at_write: '写入时出现预览时没有的待核行',
  evidence_context_overlap: '其中有文件与本案另一来源是同一份原件，仍按原读法保留',
  historical_evidence_overlap: '其中有文件与本案另一来源是同一份原件，仍按原读法保留',
  invalid_table_file: '保存的原件这次没有读出，请重新预览',
  pdf_read_interrupted: '其中的 PDF 没有读完，请重新预览',
  judged_beside_withdrawn: '请重新预览后导入，或撤回后重新导入',
  source_judged_beside_withdrawn: '保存的原件无法读取，请撤回后重新导入',
  source_restored_without_cells: '请重新导入这份原件，已有流水不会重复计入',
  source_missing: '保存的原件暂时读不到（被移走或所在磁盘未连接），放回原处后下次启动会按新版本重读',
};
// An original back after it could not be read: read again at a start only after a re-read that
// finished; after a revert, a failure or a review, the user decides.
const restored = (state: string) => ['current', 'none', 'pending', 'waiting'].includes(state)
  ? '保存的原件已恢复可读，下次启动时按新版本重读'
  : '保存的原件已恢复可读，可点下方按钮按新版本重读';

// Exact decimal strings as the service gives them; never converted to numbers.
const fact = (value: RereadFact | null) => value
  ? `${value.amount} ${value.currency ?? ''} ${value.payer_account ?? '—'}→${value.payee_account ?? '—'}${value.trade_time ? ` ${displayTimeBound(value.trade_time)}` : ''}`
  : '不计入';

/** The revision an upgrade re-read wrote for this case (decision P5): what changed, and one-click revert. */
export function UpgradeRereadPanel({ client, caseId, scopeSignal, onChanged, onReview, interval = 1500 }: {
  client: FundsCaseClientV1; caseId: string; scopeSignal: AbortSignal; onChanged?: () => void;
  onReview?: (session: ImportSession) => void; interval?: number;
}) {
  const [status, setStatus] = useState<RereadStatus | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirmation, setConfirmation] = useState<{ caseId: string; revision: string } | null>(null);
  const [reload, setReload] = useState(0);
  const [queued, setQueued] = useState(false);
  const lifetime = useRef(new AbortController());
  const lastState = useRef<string | null>(null);
  useLayoutEffect(() => {
    const controller = new AbortController();
    lifetime.current = controller;
    const clear = () => {
      lastState.current = null;
      setStatus(null); setConfirmation(null); setError(''); setBusy(false); setQueued(false);
    };
    clear();
    const unlink = linkAbortSignal(scopeSignal, controller);
    controller.signal.addEventListener('abort', clear, { once: true });
    return () => {
      controller.signal.removeEventListener('abort', clear);
      unlink(); controller.abort();
    };
  }, [caseId, client, scopeSignal]);
  useEffect(() => {
    const read = client.reread;
    if (!read) return;
    const controller = new AbortController(); let active = true; let timer: ReturnType<typeof setTimeout>;
    const unlink = linkAbortSignal(scopeSignal, controller);
    const load = async () => {
      try {
        const value = await read(controller.signal);
        if (!active || controller.signal.aborted) return;
        if (value.case_id !== caseId) throw new Error('升级重读状态与当前案件不一致。');
        const busyNow = value.state === 'running' || value.state === 'pending' || value.restoring === true;
        const finished = lastState.current === 'busy' && !busyNow;
        lastState.current = busyNow ? 'busy' : value.state;
        setConfirmation(previous => previous && value.revert_available && previous.caseId === value.case_id &&
          previous.revision === value.revert_revision ? previous : null);
        setStatus(value); setError('');
        if (finished) onChanged?.();  // the re-read wrote receipts: the records list reads them
        if (value.state === 'running' || value.state === 'pending' || value.restoring) timer = setTimeout(() => void load(), interval);
      } catch (reason) {
        if (!active || controller.signal.aborted || (reason as Error).name === 'AbortError') return;
        setStatus(null); setConfirmation(null); setError((reason as Error).message);
      }
    };
    void load();
    return () => { active = false; clearTimeout(timer); unlink(); controller.abort(); };
  }, [client, caseId, scopeSignal, reload, interval]);
  const act = async (method?: (signal?: AbortSignal) => Promise<RereadStatus>) => {
    const signal = lifetime.current.signal;
    if (!method || busy || signal.aborted) return;
    setBusy(true); setError(''); setConfirmation(null);
    try {
      const value = await method(signal);
      if (signal.aborted) return;
      if (value.case_id !== caseId) throw new Error('升级重读状态与当前案件不一致。');
      setStatus(value); setQueued(value.queued === true); onChanged?.(); setReload(count => count + 1);
    } catch (reason) {
      if (!signal.aborted) { setStatus(null); setError((reason as Error).message); }
    }
    finally { if (!signal.aborted) setBusy(false); }
  };
  const openReview = async (sourceId: string) => {
    const signal = lifetime.current.signal;
    if (!client.reviewRereadSource || !onReview || busy || signal.aborted) return;
    setBusy(true); setError('');
    try {
      // Read as a fresh upload without its old registration; confirming it replaces that registration.
      const preview = await client.reviewRereadSource(sourceId, signal);
      const listed = await client.imports(signal, preview.import_id);
      const session = listed.items.find(item => item.import_id === preview.import_id && item.case_id === caseId);
      if (signal.aborted) return;
      if (!session) throw new Error('没有找到这份原件的新预览，请在导入记录中查看。');
      onReview(session);
    } catch (reason) { if (!signal.aborted) setError((reason as Error).message); }
    finally { if (!signal.aborted) setBusy(false); }
  };
  if (!client.reread || scopeSignal.aborted) return null;
  const alert = error ? <div role="alert" className="error-banner">{error}</div> : null;
  if (!status || status.case_id !== caseId) return error ? <div>{alert}
    <button className="text-button" onClick={() => { setError(''); setReload(n => n + 1); }}>重新读取重读状态</button>
  </div> : null;
  const revision = status.revert_revision;
  const confirm = confirmation?.caseId === caseId && confirmation.revision === revision ? confirmation : null;
  const { state, summary, progress } = status;
  // Files that count as they were judged beside one withdrawn since: no matter of an upgrade.
  const beside = status.needs_review.filter(item => item.reason.endsWith('judged_beside_withdrawn'));
  // Files of a case package written before it carried the account and card cells of their rows.
  const packaged = status.needs_review.filter(item => item.reason === 'source_restored_without_cells');
  const review = status.needs_review.filter(item => !beside.includes(item) && !packaged.includes(item));
  const files = (items: typeof review) => <ul>{items.map((item, index) => <li key={`${item.source_id}:${item.reason}:${index}`}>
    {`${item.filename} · ${item.reason === 'source_restored' ? restored(state) : reasons[item.reason] ?? item.reason}${item.rows ? `（${item.rows} 行）` : ''}`}
    {client.reviewRereadSource && onReview && !item.reason.startsWith('source_') && <> <button className="text-button" disabled={busy}
      onClick={() => void openReview(item.source_id)}>重新预览</button></>}</li>)}</ul>;
  const besideList = beside.length + packaged.length > 0 && <section className="upgrade-reread" aria-label="待重新核对的文件">
    <h3>待重新核对的文件</h3>
    {beside.length > 0 && <div className="source-note"><p>以下文件曾与已撤回的文件一起核对，计入结果可能有误：</p>{files(beside)}</div>}
    {packaged.length > 0 && <div className="source-note"><p>以下文件随早期版本的案件包恢复，包内没有各行账号与卡号的原格，本人账户间的转账可能认不全、计为两笔：</p>{files(packaged)}</div>}
  </section>;
  if (state === 'none' && !review.length) return <>{besideList}{alert}</>;
  // A case too large for one package member is re-read only when the user says so, knowing
  // its package cannot be exported until case packages split large tables.
  const large = state === 'deferred' || status.large === true;
  const applyButton = (label: string) => <div className="upgrade-reread-confirm">
    <button className="button secondary" disabled={busy || !client.applyReread} onClick={() => void act(client.applyReread
      && (large ? (signal?: AbortSignal) => client.applyReread!(signal, { forceLarge: true }) : client.applyReread))}>{label}</button>
    {large && <span className="source-note">重读后暂时无法导出案件包：重读保留旧登记的原行记录，案件超出案件包单个成员的上限，待案件包分片功能上线后可以导出。</span>}</div>;
  return <>{besideList}<section className="upgrade-reread" aria-label="升级后重读">
    <h3>升级后按新版本重读</h3>
    {(state === 'running' || state === 'pending') && <p role="status">{state === 'running' && progress && progress.total
      ? `正在按新版本重读本案保存的原文件（${progress.done}/${progress.total}）…`
      : queued ? '已排队：其他案件正在重读，完成后自动开始。' : '已排队按新版本重读本案保存的原文件…'}</p>}
    {status.message && !['running', 'pending', 'reverted'].includes(state) && <p>{status.message}</p>}
    {status.restoring && <p role="status">正在按新版本补读恢复的原件；这仍是同一次升级，退回照常可用。</p>}
    {state === 'current' && summary && summary.by_currency.map(entry => <p key={entry.currency} className="source-note">
      {`${entry.currency || '未知币种'}（按不同流水计）：新增 ${entry.added} 笔（${entry.added_amount}），移除 ${entry.removed} 笔（${entry.removed_amount}），内容变化 ${entry.changed} 笔`}</p>)}
    {state === 'current' && summary && summary.rows.length > 0 && <details>
      <summary>{`查看变化的原行（${summary.rows.length >= 100 ? '前 100 行' : summary.rows.length}）`}</summary>
      <ul>{summary.rows.map((row, index) => <li key={`${row.original}:${row.member_path}:${row.source_row}:${index}`}>
        {`${row.filename} · ${row.member_path} 第 ${row.source_row} 行 · ${changes[row.change]}`
          + (row.before || row.after ? ` · ${fact(row.before)} → ${fact(row.after)}` : '')}</li>)}</ul>
    </details>}
    {state === 'current' && (status.revert_available
      ? (!revision || !/^[a-f0-9]{32}$/.test(revision)
        ? <p className="source-note">缺少退回所需的修订信息，请更新客户端后重新查看。</p>
        : confirm ? <div className="upgrade-reread-confirm"><p>退回后本案恢复到升级前的流水和认定，画布布局不变。之后可以重新应用升级。</p>
          <button className="button secondary" disabled={busy || !client.revertReread}
            onClick={() => void act(client.revertReread && (signal => client.revertReread!(confirm.revision, signal)))}>确认退回</button>
          <button className="text-button" disabled={busy} onClick={() => setConfirmation(null)}>取消</button></div>
        : <button className="button secondary" disabled={busy || !client.revertReread}
            onClick={() => setConfirmation({ caseId, revision })}>退回上一修订</button>)
      : status.revert_blocked && <p className="source-note">{status.revert_blocked}</p>)}
    {state === 'reverted' && <><p>已退回升级前的修订；之后启动不再自动重读这一版本。</p>
      {applyButton(large ? '立即重读' : '重新应用升级')}</>}
    {state === 'failed' && applyButton(large ? '立即重读' : '重新尝试')}
    {state === 'review' && applyButton(!review.length
      ? (status.rereadable ? `完成重读（将重读其余 ${status.rereadable} 份原件）` : '完成重读')
      : large ? '立即重读' : '重新尝试')}
    {state === 'deferred' && applyButton('立即重读')}
    {review.length > 0 && <div className="source-note"><p>以下原件按新版本读法需要核对，没有自动重读：</p>
      {files(review)}</div>}
    {alert}
  </section></>;
}
