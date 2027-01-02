import type { CurrencyQuestionList } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { Modal } from '../components/Modal';
import { placeName, useImportAnswers } from './import-answers';

type Question = CurrencyQuestionList['items'][number];
const AS_COUNTED = 'as_counted';

/** One answer for the rows of an account that a file lists without a currency; the answered files stay to be changed. */
export function CurrencyQuestionsDialog({ client, scopeSignal, onSettled, onClose }: {
  client: FundsCaseClientV1; scopeSignal: AbortSignal; onSettled: () => void; onClose: () => void;
}) {
  const { data, error, busy, choose, shown, retry } = useImportAnswers<Question, CurrencyQuestionList>({ client, scopeSignal, field: 'currency', onSettled,
    read: (from, signal) => from.currencyQuestions!(signal),
    settled: (list, item, value) => ({ ...list, items: list.items.map(other => other === item ? { ...item, value } : other) }) });
  return <Modal title="币种待定" className="modal row-directions-dialog" onClose={onClose} busy={busy}>
    {error && <div role="alert" className="error-banner">{error}{!data && <button onClick={retry}>重新加载</button>}</div>}
    <div className="table-scroll" role="region" tabIndex={0} aria-label="币种待定的原件" aria-busy={!data || busy}>
      <table className="flow-table"><thead><tr>
        <th scope="col">来源</th><th scope="col">账户</th><th scope="col">原因</th><th scope="col" className="align-right">记录</th><th scope="col">币种</th>
      </tr></thead><tbody>
        {data?.items.map(item => <tr key={`${item.source_id}:${item.member_path}:${item.source_row}`}>
          <td title={placeName(item)}>{placeName(item)} · 原始第 {item.source_row} 行起</td>
          <td className="mono">{item.account}</td>
          <td>{item.proven ? `原件未写币种，其他行已证明是 ${item.proven}` : '原件未写币种'}</td>
          <td className="align-right mono">{item.rows.toLocaleString('zh-CN')} 条</td>
          <td><select className="ft-row-direction" aria-label={`${placeName(item)} ${item.account}币种`} value={shown(item, item.value)} disabled={busy || !client.answerImport}
            onChange={event => void choose(event.target, item, event.target.value || null)}>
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
