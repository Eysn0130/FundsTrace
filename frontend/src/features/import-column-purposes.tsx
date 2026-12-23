import { useEffect, useRef, useState } from 'react';
import type { ColumnPurpose, ColumnPurposes } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { linkAbortSignal } from '../panel/cancellation';

type PurposeName = ColumnPurpose['options'][number];
export const purposeNames: Record<PurposeName, string> = {
  date: '日期', datetime: '日期时间', time: '时刻', excel_date: '日期（Excel 序号）', ip: 'IP地址', mac: 'MAC地址', device: '设备号',
  terminal: '终端号', teller: '柜员号', branch_code: '网点号', branch_name: '网点名称', merchant_code: '商户号', merchant_name: '商户名称',
  place: '地点', address: '地址', phone: '电话', email: '邮箱', document_number: '证件号码', document_type: '证件类型',
  customer_number: '客户号', log_number: '日志号', slip_number: '传票号', voucher_number: '凭证号', voucher_type: '凭证种类',
  order_number: '订单号', reference_number: '其他流水号', sequence: '序号', cash_flag: '现金标志', counter_balance: '对方余额', note: '说明',
};

export type ColumnPurposeSource = Readonly<{ client: FundsCaseClientV1; scopeSignal: AbortSignal; sourceId: string; memberPath: string }>;

/** Purposes of one registered table's columns outside the ledger. An answer for another source is never shown. */
export function useColumnPurposes(source: ColumnPurposeSource | undefined) {
  const { client, scopeSignal, sourceId, memberPath } = source ?? {};
  const [state, setState] = useState<{ client?: FundsCaseClientV1; data?: ColumnPurposes; loading?: boolean; error?: string }>({});
  const lifetime = useRef<AbortController | undefined>(undefined), saving = useRef<Promise<void>>(Promise.resolve());
  const belongs = (data: ColumnPurposes) =>
    data.case_id === client?.binding.caseId && data.source_id === sourceId && data.member_path === memberPath;
  useEffect(() => {
    setState({});
    if (!client?.columnPurposes || !scopeSignal || !sourceId || !memberPath) return;
    const controller = new AbortController(), unlink = linkAbortSignal(scopeSignal, controller);
    lifetime.current = controller;
    const revoke = () => setState({});
    setState({ client, loading: true });
    scopeSignal.addEventListener('abort', revoke, { once: true });
    client.columnPurposes(sourceId, memberPath, controller.signal).then(data => {
      if (!controller.signal.aborted) setState(belongs(data) ? { client, data } : {});
    }).catch(() => { if (!controller.signal.aborted) setState({ client, error: '未参与记账的列暂无法读取用途。' }); });
    return () => { scopeSignal.removeEventListener('abort', revoke); unlink(); controller.abort(); };
  }, [client, scopeSignal, sourceId, memberPath]);
  const data = state.data && state.client === client && belongs(state.data) && !scopeSignal?.aborted ? state.data : undefined;
  // Choices made while one is being saved are sent after it, in order.
  function choose(column: ColumnPurpose, purpose: PurposeName | null) {
    const controller = lifetime.current;
    if (!client?.chooseColumnPurpose || !sourceId || !memberPath || !controller) return;
    saving.current = saving.current.then(async () => {
      if (controller.signal.aborted) return;
      try {
        const next = await client.chooseColumnPurpose!(sourceId,
          { member_path: memberPath, header_row: column.header_row, column: column.column, purpose }, controller.signal);
        if (controller.signal.aborted) return;
        if (!belongs(next)) throw new Error('返回的用途与当前来源不一致。');
        setState({ client, data: next });
      } catch (error) {
        if (!controller.signal.aborted) setState(current => ({ ...current, error: error instanceof Error ? error.message : '用途未能保存。' }));
      }
    });
  }
  const current = state.client === client && !scopeSignal?.aborted;
  return { columns: data?.columns ?? [], loading: current && !!state.loading, error: current ? state.error : undefined,
    choose: data && client?.chooseColumnPurpose ? choose : undefined };
}

/** Only purposes every cell of the column fits are offered; the first entry returns to the heading's own reading. */
export function ColumnPurposeSelect({ column, label, onChoose, onClose }: {
  column: ColumnPurpose; label: string; onChoose(purpose: PurposeName | null): void; onClose(returnFocus: boolean): void;
}) {
  const initial = column.basis === 'user' ? column.purpose! : '';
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
    {column.options.map(name => <option key={name} value={name}>{purposeNames[name]}</option>)}
  </select>;
}
