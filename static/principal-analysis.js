/* Read-only presentation of the backend's evidence assessment, in existing views. */
(function (root) {
  'use strict';
  const money = () => root.FundsMoney;
  function displayCount(funds) {
    if (funds?.count && funds.count.lower === funds.count.upper) return `${money().count(funds.count.lower)} 笔`;
    const observations = funds?.observation_count;
    return observations == null ? count(funds) : `${money().count(observations)} 条来源记录 · ${count(funds)}`;
  }
  function displayTotals(funds) {
    return totals(funds);
  }
  function count(funds) {
    if (!funds?.count) return '事件数待定';
    const { lower, upper } = funds.count;
    return lower === upper ? `${money().count(lower)} 个事件`
      : `${money().count(lower)}–${upper == null ? '?' : money().count(upper)} 个事件（待核）`;
  }
  function totals(funds) {
    if (!funds?.totals?.length) return funds?.status === 'exact' ? '0.00' : '金额待定';
    return funds.totals.map(row => {
      const unit = row.currency || '币种待定';
      if (row.amount != null) return money().currency(row.amount, unit);
      const lo = money().format(row.lower);
      return row.upper == null ? `${unit} ≥${lo}（上界未知）`
        : `${unit} ${lo}–${money().format(row.upper)}（待核）`;
    }).join(' / ');
  }
  function principal(value) {
    if (!value) return '';
    if (value.source_candidates?.length) {
      return (value.model_scope?.note ? value.model_scope.note + '\n' : '')
        + '逐笔入账的独立条件份额（不认定实际来源，各来源、路径和目标的上界不可相加）。\n' + value.source_candidates.map(candidate =>
        `入账记录 #${candidate.source_flow_id}\n${principal(candidate)}`).join('\n');
    }
    const reasons = (value.assessment || []).filter(item => item.status !== 'established').map(item => item.message).filter(Boolean);
    const lines = [value.status === 'ok' || value.status === 'determined' ? '账面规则下的条件范围。' : '账面规则范围：—。'];
    const limitationText = {ledger_coverage_unknown: '账簿覆盖完整性未确定', credit_availability_unknown: '透支或授信条件未确定', funds_availability_unknown: '资金实际可用性未确定',
      open_rows_outside_closed_balances: '另有来源记录待核，所核账户区间前后余额逐笔衔接，区间内没有缺记',
      open_rows_of_another_currency: '所核账户另有其他币种的来源记录待核，不影响本次币种的金额',
      external_boundary_returns_unknown: '首次离开本次账户范围后，回流不恢复来源标记；现实外部回流仍待核'};
    for (const limitation of value.limitations || []) reasons.push(limitationText[limitation] || limitation);
    const reasonText = {
      path_has_no_internal_ledger: '这条路径只有一段交易，没有可连续核算的内部账簿',
      source_own_entry_not_established: '首段交易缺少范围内已证实的收款方本方记录',
      target_own_entry_not_established: '末段交易缺少范围内已证实的付款方本方记录',
      path_principal_resource_limit: '本次份额计算达到上限，未将已算部分视为完整结果',
      path_principal_budget_limit: '本次路径来源计算达到上限，这条路径的份额尚未计算',
      path_candidate_resource_limit: '首末关系的候选记录超过本次计算上限，未任取其中几笔',
      path_account_resource_limit: '这条路径的内部账户超过本次计算上限',
      no_own_ledger_entries_in_window: '生效时间范围内没有可核算的本方账簿',
      own_ledger_anchor_missing: '本方账簿缺少可核实的本笔锚点，先后与本金归属待核',
      source_candidate_resource_limit: '首段来源候选超过本次计算上限',
      posting_order_unknown: '同刻记账先后尚无可比来源依据',
      boundary_date_precision_unknown: '存在仅能核实日期的流水，同一天的记账先后仍待核',
      opening_balance_unknown: '首笔记录前的账面余额缺少依据',
      internal_transfer_requires_confirmed_opposite_ledgers: '所选账户之间有转账尚未认定为同一笔，或收款时间早于付款',
      network_originals_unavailable: '本次跨账计算涉及的原件不能完整核回',
      internal_event_missing_own_entry: '内部转账缺少范围内双方本方记录',
      unresolved_source_records: '案内有尚未界定账簿或时段的来源记录',
      currency_evidence_unknown: '相关记录币种未确定',
      source_currency_unproved: '原件写了币种但现有依据读不出，这些记录的币种仍待核',
      ambiguous_own_entry_direction: '相关本方记录的收支方向尚未明确'
    };
    for (const reason of value.reasons || []) {
      if (reason === 'internal_transfer_requires_confirmed_opposite_ledgers' && value.internal_transfer_review?.reason === 'opposite_rows_unlinked') {
        reasons.push('两侧账簿已有相符候选原行，仍缺能把它们绑定为同笔的跨账凭据');
      } else {
        reasons.push(reasonText[reason] || '部分账簿条件尚未满足，完整依据见本次结果');
      }
    }
    if (value.model_scope?.note) lines.push(value.model_scope.note);
    if (reasons.length) lines.push([...new Set(reasons)].join('；') + '。');
    for (const item of value.targets || []) {
      const range = item.min == null || item.max == null ? '未知'
        : `${money().format(item.min)}–${money().format(item.max)}`;
      lines.push(`出账 ${money().currency(item.amount, value.currency)}：条件范围 ${range}；FIFO ${item.fifo == null ? '证据不足' : money().format(item.fifo)}。`);
    }
    if (value.targets?.length) lines.push('范围基于账面记录和规则条件；各笔上界不可相加，FIFO 是规则分配。');
    return lines.join('\n');
  }
  function tracking(detail) {
    const values = (detail || []).flatMap(item => item.principal?.source_candidates?.length
      ? item.principal.source_candidates : item.principal ? [item.principal] : []);
    const known = values.filter(value => ['ok', 'determined'].includes(value.status) && value.targets?.length);
    if (!known.length) return '';
    const targets = known.flatMap(value => value.targets.map(target => ({ ...target, currency: value.currency })));
    if (targets.length === 1) {
      const target = targets[0];
      return `；账面条件份额 ${target.currency} ${money().format(target.min)}–${money().format(target.max)}，FIFO ${money().format(target.fifo)}（规则分配，非实际来源认定）`;
    }
    return `；已计算 ${targets.length} 项独立账面条件份额，详情见原“前后流水”（各项上界不可相加）`;
  }
  root.FundsFacts = Object.freeze({ count, totals, displayCount, displayTotals, principal, tracking });
})(typeof globalThis === 'undefined' ? self : globalThis);
