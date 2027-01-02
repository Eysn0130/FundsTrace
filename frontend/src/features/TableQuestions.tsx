import type { TableQuestionList } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { Modal } from '../components/Modal';
import { displayTradeTime, formatMoney } from '../lib/format';
import { placeName, useImportAnswers } from './import-answers';

type Question = TableQuestionList['items'][number];
const SUBJECTS: Record<Question['field'], string> = { unit: '金额单位', orientation: '付收方向', written_currency: '币种', booked_currency: '入账币种',
  party: '对方账号', party_number: '对方号码' };
/** What an answer is called that is no word of the original. */
const NAMES: Record<string, string> = { as_listed: '按原列付款', reversed: '与原列相反', as_written: '照原文另计', as_original: '按原币金额计', account: '对方账号', name: '对方户名',
  both: '对方账号和户名', none: '不是对方', as_counted: '照现在计' };
const named = (value: string) => NAMES[value] ?? value.replace(/^column_(\d+)$/, '以第 $1 列为准');

/** What an original asks of a whole table: one answer holds for every row it is about; the answered ones stay to be changed. */
export function TableQuestionsDialog({ client, scopeSignal, onSettled, onClose }: {
  client: FundsCaseClientV1; scopeSignal: AbortSignal; onSettled: () => void; onClose: () => void;
}) {
  const { data, error, busy, choose, shown, retry } = useImportAnswers<Question, TableQuestionList>({ client, scopeSignal, onSettled,
    read: (from, signal) => from.tableQuestions!(signal) });
  return <Modal title="原表待定" className="modal row-directions-dialog" onClose={onClose} busy={busy}>
    {error && <div role="alert" className="error-banner">{error}{!data && <button onClick={retry}>重新加载</button>}</div>}
    <div className="table-scroll" role="region" tabIndex={0} aria-label="原表待定的内容" aria-busy={!data || busy}>
      <table className="flow-table"><thead><tr>
        <th scope="col">来源</th><th scope="col">原因</th><th scope="col">原格</th><th scope="col">涉及记录</th><th scope="col">认定</th>
      </tr></thead><tbody>
        {data?.items.map(item => <tr key={`${item.source_id}:${item.member_path}:${item.source_row}:${item.field}`}>
          <td>{placeName(item)}{item.sheet && <small>工作表「{item.sheet}」</small>}</td>
          <td className="row-direction-note">{item.reason}</td>
          <td className="row-direction-cells">{item.cells.map((cell, index) => <span key={index}>{cell.heading}「{cell.raw}」</span>)}</td>
          <td>{item.rows.map(row => <div key={row.source_row}>原始第 {row.source_row} 行 <span className="mono">{displayTradeTime(row)} {row.amount == null ? row.printed ?? '金额待定' : formatMoney(row.amount)} {row.currency || '未标注币种'}</span></div>)}
            {item.count > item.rows.length && <small>共 {item.count} 行</small>}</td>
          <td><select className="ft-row-direction" aria-label={`${placeName(item)}${item.sheet && `工作表「${item.sheet}」`}${SUBJECTS[item.field]}`} value={shown(item, item.value)}
            disabled={busy || !item.answerable || !client.answerImport} onChange={event => void choose(event.target, item, event.target.value || null)}>
            <option value="">待定</option>{item.candidates.map(value => <option key={value} value={value}>{named(value)}</option>)}
          </select></td>
        </tr>)}
      </tbody></table>
      {!data && !error && <div role="status" className="empty-state"><span className="loading-mark" />正在读取来源记录…</div>}
      {data && !data.items.length && <div className="empty-state"><h3>原表没有待定的内容</h3></div>}
    </div>
  </Modal>;
}
