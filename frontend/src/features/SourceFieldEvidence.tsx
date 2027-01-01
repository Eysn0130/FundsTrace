const roles: Record<string, string> = {
  source_transaction_id: '主交易标识', independent_voucher_reference: '独立凭证', independent_voucher_type: '凭证种类', row_time_role_declaration: '本行来源的时间角色声明',
  trade_no: '交易编号候选', amount: '交易金额', direction: '收支方向', summary: '摘要', remark: '备注',
  source_slip_reference: '传票号', source_log_reference: '日志号',
  self_account: '本方账号', counter_account: '对手账号', account: '账号', card: '卡号',
};
const eventFields: Record<string, string> = { reference: '跨账簿事件参考号', issuer: '参考号机构', channel: '参考号渠道', business_scope: '参考号业务域' };
type PostingPairProof = {
  source_primary_reference: string; source_counterparty_bank: string; member_path: string; member_sha256: string;
  sides: { own_account: string; source_direction: string; before: string; after: string; difference: string; source_row: number; previous_source_row: number }[];
};
type SinglePostingProof = {
  source_primary_reference: string; own_account: string; own_card: string; currency: string; amount: string;
  member_path: string; member_sha256: string; source_rows: number[];
  balance_change: { before: string; after: string; difference: string; previous_source_row: number; basis: string };
};

const timeRoles = {
  transaction: '交易时间', posting: '记账时间', receipt: '受理时间', settlement: '结算时间', unspecified: '来源时间（角色未明确）',
};
type TimeCell = {
  role: keyof typeof timeRoles; column: string; column_index: number; raw: string;
  wall_clock: string; offset: string | null; utc: string | null; basis?: string;
};

function isTimeCell(item: Partial<TimeCell> | null): item is TimeCell {
  return !!item && typeof item.role === 'string' && Object.hasOwn(timeRoles, item.role)
    && typeof item.column === 'string' && typeof item.column_index === 'number' && Number.isSafeInteger(item.column_index) && item.column_index > 0
    && typeof item.raw === 'string' && typeof item.wall_clock === 'string'
    && (item.offset === null || typeof item.offset === 'string') && (item.utc === null || typeof item.utc === 'string');
}

// Check the retained cell against the reading in table_time_formats.source_time_value.
// Never combine columns or convert a wall clock in the browser's time zone.
function validTimeBasis(cell: TimeCell) {
  const { raw, basis, wall_clock: wall, offset, utc } = cell;
  const stamp = /^(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:\.\d{1,6})?)(Z|[+-]\d\d:?\d\d)$/.exec(raw);
  if (basis === 'source_wall_clock') {
    // Historical readers left compact offsets (+0800) in the literal.
    return wall === raw && offset === null && utc === null && (!stamp || stamp[2].length === 5);
  }
  if (!stamp || wall !== stamp[1] || offset !== stamp[2].replace(/^([+-]\d\d)(\d\d)$/, '$1:$2')) return false;
  if (offset === '-00:00') return basis === 'unknown_offset' && utc === null;
  const [second, fraction = ''] = wall.replace(' ', 'T').split('.');
  const instant = new Date(second + offset);
  const valid = !second.startsWith('0000') && Number.isFinite(instant.valueOf())
    && new Date(second + 'Z').toISOString() === second + '.000Z'
    && instant.getUTCFullYear() >= 1 && instant.getUTCFullYear() <= 9999;
  if (!valid) return basis === 'invalid_offset' && utc === null;
  return basis === 'explicit_offset' && utc === instant.toISOString().replace('.000Z', '.' + fraction.padEnd(6, '0') + 'Z');
}

function readTimeEvidence(raw?: string): { dayBound: boolean; cells: TimeCell[] } | null {
  if (typeof raw !== 'string') return null;
  try {
    const record = JSON.parse(raw);
    const dayBound = record?.policy === 'source-time-roles-v3';
    if (!dayBound && record?.policy !== 'source-time-roles-v1' && record?.policy !== 'source-time-roles-v2') return null;
    const cells = record.values;
    // One damaged competing clock invalidates the set. Never present the surviving cell alone.
    if (!Array.isArray(cells) || !cells.length || !cells.every(isTimeCell)
      || new Set(cells.map(cell => cell.column_index)).size !== cells.length) return null;
    if (dayBound) {
      const ordinary = cells.some(cell => cell.role === 'transaction') ? 'transaction' : 'unspecified';
      if (Object.keys(record).length !== 3 || (record.ordinary_time_role !== null && record.ordinary_time_role !== ordinary)
        || !cells.every(cell => Object.keys(cell).length === 8 && cell.raw.trim() && validTimeBasis(cell))) return null;
    }
    return { dayBound, cells };
  } catch { return null; }
}

function SourceTimes({ dayBound, cells }: { dayBound: boolean; cells: TimeCell[] }) {
  return <div className="source-times">
    <p>{dayBound ? '来源时间与角色按原表列示。交易时刻未证，不补分秒或时区。' : '来源时间与角色；无偏移的时间不推定设备时区，同一瞬间不证明同笔交易。'}</p>
    <ul>{cells.map(item => <li key={item.column_index}>
      {timeRoles[item.role]} · 第 {item.column_index} 列「{item.column}」 · 原值 <code>{JSON.stringify(item.raw)}</code>
      {!dayBound && <>{' · 壁钟 '}<code>{JSON.stringify(item.wall_clock)}</code>{' · 偏移 '}{item.offset === null ? '未提供' : <code>{item.offset}</code>}
        {' · UTC瞬间 '}{item.utc === null ? '未确定' : <code>{item.utc}</code>}</>}
    </li>)}</ul>
  </div>;
}

export function SourceFieldEvidence({ details, expanded = false, expandDayBound = false }: {
  details?: Record<string, string>; expanded?: boolean; expandDayBound?: boolean;
}) {
  if (details?.source_role === 'pdf_observation') {
    let original: string[] = [], boxes: number[][] = [];
    try {
      const values: unknown = JSON.parse(details.pdf_text_original || 'null');
      if (Array.isArray(values) && values.length === 5 && values.every(value => typeof value === 'string')) original = values;
      const positions: unknown = JSON.parse(details.pdf_text_boxes || 'null');
      if (Array.isArray(positions) && positions.length === 5 && positions.every(box =>
        Array.isArray(box) && box.length === 4 && box.every(value => typeof value === 'number' && Number.isFinite(value)))) boxes = positions;
    } catch { /* A preserved observation may only have an original excerpt. */ }
    const labels = ['来源时间', '付款方', '收款方', '金额', '原页余额'];
    return <details open={expanded}><summary>第 {details.pdf_page} 页 · {details.pdf_row === '0' ? '页面核对' : `第 ${details.pdf_row} 条来源观察`}</summary>
      {original.length > 0 && <dl>{original.map((value, index) => <div key={labels[index]}><dt>{labels[index]}</dt>
        <dd>{index === 3 && details.pdf_text_currency && <>{details.pdf_text_currency} </>}{value}
          {boxes[index] && <> · 原页坐标 <code>{boxes[index].join(', ')}</code></>}</dd></div>)}</dl>}
      {details.pdf_text_line && !original.length && <p><code>{details.pdf_text_line}</code></p>}
      {details.pdf_text_copy_of_page && <p>对应第 {details.pdf_text_copy_of_page} 页第 {details.pdf_text_copy_of_row} 条原行。</p>}
      <p>{details.reason || '账簿归属和余额口径待核。'}</p>
    </details>;
  }
  const times = readTimeEvidence(details?.source_time_evidence);
  let items: { role: string; column: string; column_index: number; raw: string }[] = [];
  try {
    const parsed: unknown = JSON.parse(details?.source_field_evidence || '[]');
    if (Array.isArray(parsed)) items = parsed.filter(item => item && typeof item.role === 'string'
      && typeof item.column === 'string' && Number.isInteger(item.column_index) && typeof item.raw === 'string');
  } catch { /* Old records may not have the new source excerpts. */ }
  let declaration: Record<string, string> | null = null;
  try {
    const value = JSON.parse(details?.event_reference_evidence || 'null');
    if (value && !Array.isArray(value) && value.policy === 'scoped-event-reference-v1' && Object.keys(value).length === 5
      && Object.keys(eventFields).every(key => typeof value[key] === 'string' && value[key].trim() === value[key]
        && value[key].length > 0 && Array.from(value[key]).length <= 128)) declaration = value;
  } catch { /* Missing or damaged historical declarations convey no claim. */ }
  let pair: PostingPairProof | null = null;
  try {
    const value = JSON.parse(details?.current_bank_posting_pair_proof || 'null');
    if (value?.policy === 'bank-feedback31-paired-postings-v1'
      && ['source_primary_reference', 'source_counterparty_bank', 'member_path', 'member_sha256'].every(key => typeof value[key] === 'string')
      && Array.isArray(value.sides) && value.sides.length === 2 && value.sides.every((side: PostingPairProof['sides'][number]) => side
        && ['own_account', 'source_direction', 'before', 'after', 'difference'].every(key => typeof side[key as keyof typeof side] === 'string')
        && Number.isInteger(side.source_row) && side.source_row > 0 && Number.isInteger(side.previous_source_row) && side.previous_source_row > 0)) pair = value;
  } catch { /* Only the current, complete proof is displayed. */ }
  const pendingPair = Boolean(details?.current_bank_posting_pair_pending);
  let single: SinglePostingProof | null = null;
  try {
    const value = JSON.parse(details?.current_bank_single_posting_proof || 'null');
    if (value?.policy === 'independent-native31-single-posting-v4'
      && ['source_primary_reference', 'own_account', 'own_card', 'currency', 'amount', 'member_path', 'member_sha256'].every(key => typeof value[key] === 'string')
      && Array.isArray(value.source_rows) && value.source_rows.length === 1 && Number.isInteger(value.source_rows[0]) && value.source_rows[0] > 0
      && value.balance_change?.basis === 'unique_preceding_source_time'
      && ['before', 'after', 'difference'].every(key => typeof value.balance_change[key] === 'string')
      && Number.isInteger(value.balance_change.previous_source_row) && value.balance_change.previous_source_row > 0) single = value;
  } catch { /* Missing or damaged current proof conveys no confirmation. */ }
  const singleContext = Boolean(details?.current_bank_single_posting_proof || details?.current_bank_single_posting_pending
    || details?.current_event_reason?.startsWith('single_posting_'));
  const pendingSingle = Boolean(details?.current_bank_single_posting_pending || singleContext && pendingPair
    || details?.current_event_state === 'unknown' && details?.current_event_reason?.startsWith('single_posting_'));
  const incomparable = details?.current_event_reason === 'time_basis_incomparable';
  const conflict = details?.current_event_state === 'conflict';
  if (pendingPair || pendingSingle || conflict || incomparable) single = null;
  if (single || pendingPair || pendingSingle || conflict || incomparable) pair = null;
  if (!items.length && !declaration && !pair && !single && !pendingPair && !pendingSingle && !times && !details?.source_time_evidence_limited && !details?.source_field_evidence_limited && !conflict && !incomparable) return null;
  const open = expanded || (expandDayBound && !!times?.dayBound);
  return <details open={open}><summary>来源字段与校验依据</summary>{pendingPair && !singleContext && <p>双侧来源存在对应线索，关联依据不足；资金笔数和金额待核对。原流水、各自余额与资金范围保留。</p>}{pendingSingle && <p>独立过账证据尚不足；原始记录和余额保留，不据此确认资金交易笔数。</p>}{incomparable && <p>有区与未标时区的来源时间不可比较，尚不能确定是否同一笔；两份来源原值保留，累计金额待核对。</p>}{conflict && <p>{singleContext ? '当前过账证据存在矛盾，暂不计入有效资金统计；原始记录与原值保留。' : '同笔关联资料存在矛盾，暂不计入有效资金统计；原始记录与原值保留。'}</p>}{items.length > 0 && <ul>{items.map((item, index) => <li key={index}>
    {roles[item.role] || item.role} · 第 {item.column_index} 列「{item.column}」 · 原值 <code>{JSON.stringify(item.raw)}</code>
  </li>)}</ul>}
    {times && <SourceTimes {...times} />}
    {details?.source_time_evidence_limited && <p>时间字段仅显示部分原值，完整记录见原始文件。</p>}{declaration && <><p>来源声明的同笔关联依据</p><dl>{Object.entries(eventFields).map(([key, label]) => <div key={key}><dt>{label}</dt><dd><code>{JSON.stringify(declaration[key])}</code></dd></div>)}</dl></>}{pair && <>
    <p>双侧来源过账关联依据；不证明最终结算或最终权属。</p>
    <dl><div><dt>主流水号</dt><dd><code>{JSON.stringify(pair.source_primary_reference)}</code></dd></div>
      <div><dt>来源对手开户银行</dt><dd><code>{JSON.stringify(pair.source_counterparty_bank)}</code></dd></div>
      <div><dt>证明来源成员</dt><dd><code>{JSON.stringify(pair.member_path)}</code></dd></div>
      <div><dt>成员 SHA-256</dt><dd><code>{pair.member_sha256}</code></dd></div></dl>
    <p>同一来源成员中，双方原账号互指、收付相反、同币同精确时刻同额，且各自余额变化相符；主流水号不作为通用同笔键。</p>
    <ul>{pair.sides.map(side => <li key={side.own_account}>本方 <code>{JSON.stringify(side.own_account)}</code> · 来源第 {side.source_row} 行 · 来源收付 <code>{side.source_direction}</code>
      {' · 前余额 '}<code>{side.before}</code>（来源第 {side.previous_source_row} 行）{' → 本方原余额 '}<code>{side.after}</code>{' · 客观余额差 '}<code>{side.difference}</code></li>)}</ul>
  </>}{single && <>
    <p>本方独立过账依据；仅证明本方账簿变动，不证明外部结算或最终权属。</p>
    <dl><div><dt>主流水号</dt><dd><code>{JSON.stringify(single.source_primary_reference)}</code></dd></div>
      <div><dt>本方账号</dt><dd><code>{JSON.stringify(single.own_account)}</code></dd></div>
      <div><dt>本方原卡号</dt><dd><code>{JSON.stringify(single.own_card)}</code></dd></div>
      <div><dt>原币种及金额</dt><dd><code>{single.currency} {single.amount}</code></dd></div>
      <div><dt>证明来源成员</dt><dd><code>{JSON.stringify(single.member_path)}</code></dd></div>
      <div><dt>成员 SHA-256</dt><dd><code>{single.member_sha256}</code></dd></div></dl>
    <p>来源第 {single.source_rows[0]} 行；唯一前余额来自来源第 {single.balance_change.previous_source_row} 行。
      {' 前余额 '}<code>{single.balance_change.before}</code>{' → 本方原余额 '}<code>{single.balance_change.after}</code>
      {' · 客观余额差 '}<code>{single.balance_change.difference}</code></p>
  </>}{details?.source_field_evidence_limited && <p>这里只显示部分候选字段，完整原值见原始文件。</p>}</details>;
}
