import { useEffect, useRef, useState } from 'react';
import type { ColumnPurpose, ColumnPurposes } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { linkAbortSignal } from '../panel/cancellation';

type PurposeName = ColumnPurpose['options'][number];
export const purposeNames: Record<PurposeName, string> = {
  date: '日期', datetime: '日期时间', time: '时刻', excel_date: '日期', ip: 'IP地址', mac: 'MAC地址', device: '设备号',
  terminal: '终端号', teller: '柜员号', branch_code: '网点号', branch_name: '网点名称', merchant_code: '商户号', merchant_name: '商户名称',
  place: '地点', address: '地址', phone: '电话', email: '邮箱', document_number: '证件号码', document_type: '证件类型',
  customer_number: '客户号', log_number: '日志号', slip_number: '传票号', voucher_number: '凭证号', voucher_type: '凭证种类',
  order_number: '订单号', reference_number: '其他流水号', sequence: '序号', cash_flag: '现金标志', counter_balance: '对方余额', note: '说明',
};

const purposeKey = (column: ColumnPurpose) => `${column.header_row}:${column.column}`;
export type ColumnPurposeSource = Readonly<{ client: FundsCaseClientV1; scopeSignal: AbortSignal; sourceId: string; memberPath: string }>;

/** Purposes of one registered table's columns outside the ledger. An answer for another source is never shown. */
export function useColumnPurposes(source: ColumnPurposeSource | undefined) {
  const { client, scopeSignal, sourceId, memberPath } = source ?? {};
  const [state, setState] = useState<{ client?: FundsCaseClientV1; data?: ColumnPurposes; error?: string }>({});
  // The last choice of a column still being saved: reopening it starts from there.
  const pending = useRef(new Map<string, PurposeName | null>()), failed = useRef('');
  const lifetime = useRef<AbortController | undefined>(undefined), saving = useRef<Promise<void>>(Promise.resolve());
  const belongs = (data: ColumnPurposes) =>
    data.case_id === client?.binding.caseId && data.source_id === sourceId && data.member_path === memberPath;
  useEffect(() => {
    setState({});
    if (!client?.columnPurposes || !scopeSignal || !sourceId || !memberPath) return;
    const controller = new AbortController(), unlink = linkAbortSignal(scopeSignal, controller);
    lifetime.current = controller;
    const revoke = () => setState({});
    pending.current = new Map();
    failed.current = '';
    scopeSignal.addEventListener('abort', revoke, { once: true });
    client.columnPurposes(sourceId, memberPath, controller.signal).then(data => {
      if (!controller.signal.aborted) setState(belongs(data) ? { client, data } : {});
    }).catch(() => {}); // Unread columns stay unmapped, as before.
    return () => { scopeSignal.removeEventListener('abort', revoke); unlink(); controller.abort(); };
  }, [client, scopeSignal, sourceId, memberPath]);
  const data = state.data && state.client === client && belongs(state.data) && !scopeSignal?.aborted ? state.data : undefined;
  // Choices made while one is being saved are sent after it, in order.
  function choose(column: ColumnPurpose, purpose: PurposeName | null) {
    const controller = lifetime.current;
    if (!client?.chooseColumnPurpose || !sourceId || !memberPath || !controller) return;
    const key = purposeKey(column), choices = pending.current;
    choices.set(key, purpose);
    saving.current = saving.current.then(async () => {
      if (controller.signal.aborted) return;
      try {
        const next = await client.chooseColumnPurpose!(sourceId,
          { member_path: memberPath, header_row: column.header_row, column: column.column, purpose }, controller.signal);
        if (controller.signal.aborted) return;
        if (!belongs(next)) throw new Error('返回的用途与当前来源不一致。');
        if (failed.current === key) failed.current = '';
        // A later success of another column does not hide what was not saved.
        setState(current => ({ client, data: next, error: failed.current ? current.error : undefined }));
      } catch (error) {
        if (controller.signal.aborted) return;
        failed.current = key;
        setState(current => ({ ...current, error: error instanceof Error ? error.message : '用途未能保存。' }));
      } finally {
        if (choices.get(key) === purpose) choices.delete(key);
      }
    });
  }
  const current = state.client === client && !scopeSignal?.aborted;
  const chosen = (column: ColumnPurpose) => pending.current.get(purposeKey(column));
  return { columns: data?.columns ?? [], chosen, error: current ? state.error : undefined,
    choose: data && client?.chooseColumnPurpose ? choose : undefined };
}

/** Only purposes every cell of the column fits are offered; the first entry returns to the heading's own reading. */
export function ColumnPurposeSelect({ column, chosen, label, onChoose, onClose }: {
  column: ColumnPurpose; chosen?: PurposeName | null; label: string; onChoose(purpose: PurposeName | null): void; onClose(returnFocus: boolean): void;
}) {
  const [initial] = useState<string>((chosen !== undefined ? chosen : column.basis === 'user' ? column.purpose : null) ?? '');
  const [value, setValue] = useState<string>(initial);
  // A closed list changes with every arrow key: those wait for Enter or for
  // leaving the field. An entry picked with the pointer is final at once.
  const typing = useRef(true), closed = useRef(false);
  const finish = (next: string, returnFocus: boolean) => {
    if (closed.current) return;
    closed.current = true;
    if (next !== initial) onChoose((next || null) as PurposeName | null);
    onClose(returnFocus);
  };
  return <select autoFocus style={{ paddingBlock: 1 }} aria-label={label} value={value}
    onPointerDown={() => { typing.current = false; }}
    onChange={event => { setValue(event.target.value); if (!typing.current) finish(event.target.value, true); }}
    onBlur={() => finish(value, false)}
    onKeyDown={event => {
      typing.current = true;
      if (event.key === 'Enter') { event.preventDefault(); finish(value, true); }
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); finish(initial, true); }
    }}>
    <option value="">按表头识别</option>
    {column.options.filter(name => name !== 'excel_date' || !column.options.includes('date')).map(name => <option key={name} value={name}>{purposeNames[name]}</option>)}
  </select>;
}
