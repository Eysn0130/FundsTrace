export const fieldNames: Record<string, string> = {
  trade_no: '流水号', trade_time: '交易时间', time_part: '交易时刻', _time2: '时间补充', amount: '交易金额', balance: '交易后余额', currency: '币种',
  payer_name: '付款户名', payer_account: '付款账号', payer_bank: '付款开户行', payee_name: '收款户名', payee_account: '收款账号', payee_bank: '收款开户行',
  self_account: '本方账号', self_name: '本方户名', counter_account: '对手账号', counter_name: '对手户名', counter_bank: '对手开户行',
  self_card: '本方卡号', counter_card: '对手卡号', feedback_reason: '反馈原因',
  direction: '收支方向', income_amt: '收入金额', expense_amt: '支出金额', summary: '摘要', remark: '备注', voucher_type: '凭证种类', channel: '渠道', status: '交易状态', voucher_reference: '凭证引用',
};
export const fieldsA = ['trade_time', '_time2', 'payer_account', 'payer_name', 'payer_bank', 'payee_account', 'payee_name', 'payee_bank', 'amount', 'trade_no', 'balance', 'currency', 'self_account', 'self_name', 'summary', 'channel'];
export const fieldsB = ['trade_time', '_time2', 'self_account', 'self_name', 'counter_account', 'counter_name', 'counter_bank', 'direction', 'amount', 'income_amt', 'expense_amt', 'trade_no', 'balance', 'currency', 'summary', 'channel'];
export const modeFields = {
  A: new Set([...fieldsA, 'payer_bank', 'payee_bank', 'self_name', 'channel', '_time2', 'time_part']),
  B: new Set([...fieldsB, 'counter_bank', 'channel', '_time2', 'time_part']),
};
/** What a table without a single counted row still lacks: an item no column gives, where the rows were held for want of it. */
export function missingItems(mode: 'A' | 'B', used: ReadonlySet<string>, reasons: Record<string, number>) {
  const has = (...fields: string[]) => fields.some(field => used.has(field));
  const heldFor = (reason: string) => !!(reasons.unknown_table || reasons[reason]);
  return [
    heldFor('missing_time') && !has('trade_time') && '交易时间',
    heldFor('missing_amount') && !has('amount', 'income_amt', 'expense_amt') && '交易金额',
    !!reasons.missing_direction && !has('direction', 'income_amt', 'expense_amt') && '收支方向',
    heldFor('missing_identity') && (mode === 'B' ? !has('self_account', 'self_card') && '本方账号'
      : !(has('payer_account', 'payer_name') && has('payee_account', 'payee_name')) && '付款方和收款方'),
  ].filter((item): item is string => !!item);
}
/** Where choosing begins for a question about a column whose use is open: at the item the table still lacks. */
export function openField(mode: 'A' | 'B', mapping: Record<string, string>, reasons: Record<string, number>) {
  const free = (field: string) => !mapping[field];
  if ((reasons.missing_direction || reasons.invalid_direction || reasons.direction_balance_conflict)
    && mode === 'B' && free('income_amt') && free('expense_amt')) return 'direction';
  const fields = mode === 'A' ? fieldsA : fieldsB;
  const open = fields.filter(field => free(field) && !(field === 'self_account' && mapping.self_card));
  return open.find(field => importFieldRequirement(field, mode, mapping).required) ?? open[0] ?? fields[0];
}
export function importFieldRequirement(field: string, mode: 'A' | 'B', mapping: Record<string, string>) {
  const amounts = mapping.income_amt && mapping.expense_amt;
  if (field === 'trade_time' || (field === 'self_account' && mode === 'B')) return { required: true, note: '必填' };
  const pair = ({ payer_name: 'payer_account', payer_account: 'payer_name',
    payee_name: 'payee_account', payee_account: 'payee_name', counter_name: 'counter_account', counter_account: 'counter_name' } as Record<string, string>)[field];
  if (pair) return { required: !mapping[pair], note: `与${fieldNames[pair]}二选一` };
  if (field === 'amount') return { required: !amounts, note: mode === 'A' ? '必填' : '可用收入与支出列替代' };
  if (field === 'direction') return { required: !amounts, note: '可用收入与支出列替代' };
  if (field === 'income_amt' || field === 'expense_amt') return { required: !mapping.amount, note: '收入与支出列共同替代交易金额' };
  return { required: false, note: '选填' };
}

// A table that names no money is not read at all, but its headings are shown. See _heading_without_money.
type WithoutMoney = Record<string, unknown> & { heading_without_money: { row: number; columns: string[] } };
export function headingWithoutMoney(document: Record<string, unknown>): document is WithoutMoney {
  const heading = document.heading_without_money as WithoutMoney['heading_without_money'] | undefined;
  return document.header_row == null && Number.isInteger(heading?.row) && Array.isArray(heading?.columns);
}
