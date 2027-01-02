import type { DateQuestionList } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { Modal } from '../components/Modal';
import { formatMoney } from '../lib/format';
import { placeName, useImportAnswers } from './import-answers';

type Question = DateQuestionList['items'][number];

/** The day of each payment that two files of one account print a day apart; the answered ones stay to be changed. */
export function DateQuestionsDialog({ client, scopeSignal, onSettled, onClose }: {
  client: FundsCaseClientV1; scopeSignal: AbortSignal; onSettled: () => void; onClose: () => void;
}) {
  const { data, error, busy, choose, shown, retry } = useImportAnswers<Question, DateQuestionList>({ client, scopeSignal, field: 'date', onSettled,
    read: (from, signal) => from.dateQuestions!(signal) });
  return <Modal title="交易日期待定" className="modal row-directions-dialog" onClose={onClose} busy={busy}>
    {error && <div role="alert" className="error-banner">{error}{!data && <button onClick={retry}>重新加载</button>}</div>}
    <div className="table-scroll" role="region" tabIndex={0} aria-label="交易日期待定的交易" aria-busy={!data || busy}>
      <table className="flow-table"><thead><tr>
        <th scope="col">账户</th><th scope="col">各份原件所写日期</th><th scope="col">时刻</th><th scope="col" className="align-right">金额</th><th scope="col">交易日期</th>
      </tr></thead><tbody>
        {data?.items.map(item => <tr key={`${item.source_id}:${item.member_path}:${item.source_row}`}>
          <td className="mono">{item.account}</td>
          <td>{item.days.map(row => <div key={row.day} title={placeName(row)}><span className="mono">{row.day}</span> {placeName(row)} · 原始第 {row.source_row} 行</div>)}</td>
          <td className="mono time-cell">{item.clock}</td>
          <td className="align-right money-cell mono"><span className="ledger-amount">{item.amount == null ? '金额待定' : formatMoney(item.amount)}</span><small>{item.currency || '未标注币种'}</small></td>
          <td><select className="ft-row-direction" aria-label={`${item.account} ${item.counted_as} ${item.clock}交易日期`} value={shown(item, item.value)} disabled={busy || !client.answerImport}
            onChange={event => void choose(event.target, item, event.target.value || null)}>
            <option value="">待定</option>
            {item.days.map(row => <option key={row.day} value={row.day} disabled={!row.answerable}>{row.day}</option>)}
          </select>{!item.value && <small>暂按 {item.counted_as} 计入</small>}</td>
        </tr>)}
      </tbody></table>
      {!data && !error && <div role="status" className="empty-state"><span className="loading-mark" />正在读取来源记录…</div>}
      {data && !data.items.length && <div className="empty-state"><h3>没有交易日期待定的交易</h3></div>}
    </div>
  </Modal>;
}
