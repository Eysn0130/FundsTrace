import { useEffect, useRef, useState } from 'react';
import type { CurrencyQuestionList } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { linkAbortSignal } from '../panel/cancellation';
import { Modal } from '../components/Modal';

type Question = CurrencyQuestionList['items'][number];
const AS_COUNTED = 'as_counted';

/** One answer for the rows of an account that a file lists without a currency; the answered files stay to be changed. */
export function CurrencyQuestionsDialog({ client, scopeSignal, onSettled, onClose }: {
  client: FundsCaseClientV1; scopeSignal: AbortSignal; onSettled: () => void; onClose: () => void;
}) {
  const [data, setData] = useState<CurrencyQuestionList>(), [error, setError] = useState(''), [chosen, setChosen] = useState<Readonly<{ item: Question; value: string | null }>>(), [reload, setReload] = useState(0);
  const busy = !!chosen;
  const writing = useRef<AbortController | undefined>(undefined), used = useRef<HTMLSelectElement | null>(null);
  useEffect(() => () => writing.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController(), unlink = linkAbortSignal(scopeSignal, controller);
    client.currencyQuestions!(controller.signal).then(value => {
      if (controller.signal.aborted) return;
      if (value.case_id !== client.binding.caseId) throw new Error('来源记录与当前案件不一致');
      setData(value);
    }).catch(reason => { if (!controller.signal.aborted) setError((reason as Error).message); });
    return () => { unlink(); controller.abort(); };
  }, [client, scopeSignal, reload]);
  // The control shows the answer while it is written, disabled, and takes the focus back after it.
  useEffect(() => { if (!busy && used.current) { used.current.focus({ preventScroll: true }); used.current = null; } }, [busy]);
  async function choose(item: Question, value: string | null) {
    const controller = writing.current = new AbortController(), unlink = linkAbortSignal(scopeSignal, controller);
    setChosen({ item, value }); setError('');
    try {
      await client.answerImport!(item.source_id, { answers: [{ member_path: item.member_path, source_row: item.source_row, field: 'currency', value }] }, controller.signal);
      setData(current => current && { ...current, items: current.items.map(other => other === item ? { ...item, value } : other) });
      onSettled();
    } catch (reason) {
      if (!controller.signal.aborted) { setError((reason as Error).message); setReload(count => count + 1); }
    } finally { unlink(); if (!controller.signal.aborted) setChosen(undefined); }
  }
  // A sheet's path is no name the user knows; a file of an archive has its own.
  const name = (item: Question) => item.member_path === item.filename || /(^|\/)worksheets\/\d+$/.test(item.member_path) ? item.filename : `${item.filename} · ${item.member_path}`;
  return <Modal title="币种待定" className="modal row-directions-dialog" onClose={onClose} busy={busy}>
    {error && <div role="alert" className="error-banner">{error}{!data && <button onClick={() => { setError(''); setReload(count => count + 1); }}>重新加载</button>}</div>}
    <div className="table-scroll" role="region" tabIndex={0} aria-label="币种待定的原件" aria-busy={!data || busy}>
      <table className="flow-table"><thead><tr>
        <th scope="col">来源</th><th scope="col">账户</th><th scope="col">原因</th><th scope="col" className="align-right">记录</th><th scope="col">币种</th>
      </tr></thead><tbody>
        {data?.items.map(item => <tr key={`${item.source_id}:${item.member_path}:${item.source_row}`}>
          <td title={name(item)}>{name(item)} · 原始第 {item.source_row} 行起</td>
          <td className="mono">{item.account}</td>
          <td>{item.proven ? `原件未写币种，其他行已证明是 ${item.proven}` : '原件未写币种'}</td>
          <td className="align-right mono">{item.rows.toLocaleString('zh-CN')} 条</td>
          <td><select className="ft-row-direction" aria-label={`${name(item)} ${item.account}币种`} value={(chosen?.item === item ? chosen.value : item.value) ?? ''} disabled={busy || !client.answerImport}
            onChange={event => { used.current = event.target; void choose(item, event.target.value || null); }}>
            <option value="">待定</option>
            {[...new Set([...data.currencies, ...(item.value && item.value !== AS_COUNTED ? [item.value] : [])])].map(currency => <option key={currency} value={currency}>{currency}</option>)}
            <option value={AS_COUNTED}>人民币（照现在计）</option>
          </select></td>
        </tr>)}
      </tbody></table>
      {!data && !error && <div role="status" className="empty-state"><span className="loading-mark" />正在读取来源记录…</div>}
      {data && !data.items.length && <div className="empty-state"><h3>没有币种待定的原件</h3></div>}
    </div>
  </Modal>;
}
