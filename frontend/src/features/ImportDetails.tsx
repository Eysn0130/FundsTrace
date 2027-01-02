import { useEffect, useRef, useState } from 'react';
import type { ImportPreview, ImportRecordPage, PreviewFlow, TableSummary as TableSummaryData } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { formatMoney } from '../lib/format';
import { linkAbortSignal } from '../panel/cancellation';
import { SourceFieldEvidence } from './SourceFieldEvidence';
import { ImportDataPreview } from './ImportDataPreview';

import { fieldNames, headingWithoutMoney } from './import-fields';
const feedbackReasons: Record<string, string> = {
  field_note_wrong_header_row: '说明指向数据行，请核对原表头位置',
  signed_leg_outside_scope: '符号说明仅适用于本方腿，此行保留待核',
  signed_leg_unproved: '本行的腿别、币种或符号作用范围待核',
  pdf_candidate: '已提取候选行，仍需核对原页',
  pdf_cell_quality_unavailable: 'MinerU 未提供可核对的单元格置信度，候选行待核',
  pdf_result_limit: '提取结果超出页数、表格或大小限制，需核对原件',
  pdf_result_invalid: '提取结果的页序或表格结构无法核验',
  pdf_no_tables: '未识别到可回查的表格行',
  pdf_page_role_unresolved: '本页未取得可核对的候选行',
  pdf_book_scope_unproven: 'PDF 来源观察待核账簿归属',
  pdf_repeated_page: '已核证的文档复制页，回查原页',
  pdf_page_evidence_conflict: '页面证据不完整或互相矛盾',
  pdf_row_evidence_conflict: '行证据不完整或互相矛盾',
  unsupported_attachment: '附件原件已保留，格式未适配，内部记录数量与资金内容尚未解释', non_business_attachment: '系统元数据文件，原件保留，不生成资金流水',
  intake_member_unreadable: '成员未导入，原件已保留',
  system_metadata: '反馈包内的系统元数据文件，未作为来源资料导入', non_csv_member: '反馈包内的非 CSV 成员，未导入',
  unknown_schema: '反馈包内 CSV 的表头不属于已登记的反馈表，未导入', invalid_archive: '反馈包内成员数据损坏（校验不符），未导入',
  invalid_encoding: '反馈包内成员的编码无法识别，未导入', binary_member: '反馈包内成员含二进制内容，未导入',
  invalid_csv: '反馈包内 CSV 结构无效，未导入', field_size: '反馈包内 CSV 单元格超出长度限制，未导入',
  missing_header: '反馈包内 CSV 缺少表头，未导入', duplicate_header: '反馈包内 CSV 表头重复，未导入',
  csv_width: '反馈包内 CSV 列数与表头不一致，未导入',
    transaction_valid: '按来源方向与金额识别为资金流水', auxiliary_table: '辅助资料，未作为资金流水', feedback_only: '来源反馈，未包含资金流水',
  negative_reversal_text: '负数与冲正描述缺少一致的来源依据', negative_revocation_text: '负数与撤销描述缺少一致的来源依据',
  negative_reversal_revocation_text: '负数与冲正及撤销描述缺少一致的来源依据', negative_unknown: '来源未明确负号含义',
  missing_core: '缺少形成资金流水必需的信息', invalid_amount: '交易金额格式无效', amount_precision: '交易金额超过分精度',
  amount_overflow: '交易金额超出支持范围', zero_amount: '零金额，无资金变动', invalid_direction: '正式导入未识别收付标志',
  csv_tail_source_only: '最后一条非空记录缺少原格，已保留材料。请核对原报表后重新上传。',
  csv_tail_incomplete_record: '本行缺少尚未核明用途的尾部原格，可在来源记录中核对。',
  unsupported_time_role: '只有记账、受理等其他时间，未提供交易时间；未计入资金统计和资金图',
  unsupported_timezone: '显式偏移和UTC瞬间已保留；尚未进入资金统计、资金图或跨无区时间排序',
  invalid_time: '交易时间无效', invalid_currency: '币种无法识别', unknown_status: '交易状态含义缺少适用的来源依据',
  invalid_balance: '交易余额格式无效', balance_precision: '交易余额超过分精度', balance_overflow: '交易余额超出支持范围',
  invalid_cell_type: '单元格类型无法识别',
  reversal_text_requires_review: '历史冲正或撤销记录缺少可确定资金效果的依据',
  own_identity_conflict: '同一来源记录的本方身份资料冲突，已保留且未重复计入金额',
  matched_cancellation: '已配对冲正/撤销，双方均不计有效资金',
  mapping_unknown: '关键字段尚未识别，未推定资金事实', mapping_conflict: '关键字段存在多个冲突解释',
  ambiguous_mapping: '关键字段无法唯一映射', missing_mapping: '缺少交易必需字段映射',
  amount_conflict: '金额字段相互冲突', amount_unit_conflict: '金额单位相互冲突', unknown_amount_unit: '金额单位无法确定',
  conflicting_unit: '金额单位声明相互矛盾',
  balance_amount_conflict: '本笔交易前后账面余额差与金额不一致',
  balance_direction_conflict: '余额变化与收支方向矛盾',
  direction_conflict: '方向字段与金额含义冲突', ambiguous_direction: '资金方向无法唯一确定',
  ambiguous_date: '日期格式存在多种解释', field_conflict: '来源字段相互冲突',
  invalid_row_width: '记录列数与表头不一致', repeated_header: '重复表头，未作为交易',
  non_transaction: '说明或汇总记录，未作为交易', unsupported_document: '来源文件格式尚未适配',
  unknown_table: '表格结构尚不能唯一识别', missing_time: '缺少形成资金流水必需的交易时间', conflicting_time: '多个时间字段不一致',
  missing_amount: '缺少形成资金流水必需的交易金额', conflicting_amount: '多个金额字段换算后不一致', unknown_unit: '金额单位不能唯一确定',
  negative_amount: '来源未明确负号含义', missing_direction: '缺少可确定的收支方向',
  conflicting_direction: '收付方向依据相互矛盾', conflicting_income_expense: '收入与支出同时非零',
  missing_identity: '缺少必要的本方或双边身份', conflicting_field: '同一字段的多个候选列不一致',
  overlap_number_unknown: '已登记的同一行缺少编号证据，无法判断是否同一笔，本行待核',
  direction_answered_elsewhere: '同一笔的另一行已由用户指定相反的收付方向，本行待核',
  repeat_check_unavailable: '本格式的原件尚不能核对是否重复计入，原件已保留，本行待核',
  direction_balanced_elsewhere: '另一份文件里也有这一笔，两份的收付方向相反，本行待核',
  registered_original_unreadable: '已登记原件按其读法回读失败，无法与本行比对，本行待核',
  pdf_unverified: 'PDF 中的余额、小计或合计不能证明本行',
  row_width: '来源记录列数与表头不同', column_count_mismatch: '来源记录列数与表头不同',
  blank_record: '空白记录，未作为交易', preamble: '表头前说明，未作为交易',
  footer_note: '表尾说明行（打印时间、以下空白等），未作为交易',
  total_line_pending: '像合计行但金额与本页各行之和对不上，本页另有未计入的行，本行待核',
  balance_line_pending: '像结余行或结转行，不能证明是一笔交易，本行待核',
  total_line: '合计行，未计入（金额与本页或同方向各行之和的核对见依据）',
  summary_row: '汇总行，未计入（与同一工作簿明细表当天同方向同币种各行之和相等）',
  row_group_part: '与同组首行合读为一笔交易的续行，不另计入',
  header_upper_row: '两行表头的上层，已与下层合读为字段名，未作为交易',
  left_out_by_user: '由用户指定不计入',
  reversal_pair: '冲正与被冲正的交易已配对，双方均不计入',
  limit_change: '限额或额度调整记录，没有资金变动', instruction_receipt: '指令受理记录，不是交易',
  tiered_header_parent: '多层表头的上层，未作为交易',
  failed_transaction: '来源明确标记交易未成功', unsafe_account_number: 'Excel数值账号可能已损失精度', own_identity_masked: '本方账号或卡号带遮蔽符', own_identity_zero: '本方账号或卡号全为零', own_identity_without_digits: '本方账号栏没有数字',
  currency_unit_conflict: '金额单位标注的币种与币种字段矛盾', unsupported_identity_format: 'Excel数字身份显示格式无法唯一解释',
  formula_value: '关键字段是未执行的公式，未推定计算结果',
  region_mapping_conflict: '当前表格区域的字段无法唯一对应',
  cancellation_structure: '来源结构不足以核实冲回关系', cancellation_missing_reference: '冲回缺少原交易引用',
  cancellation_reference_not_unique: '原交易引用不能唯一配对', cancellation_action_unproven: '缺少明确且无矛盾的冲正或撤销说明',
  cancellation_status_unproven: '冲回交易状态无法确定', cancellation_missing_scope: '缺少同账户同币种的核验依据',
  cancellation_original_invalid: '原交易未通过完整校验', cancellation_time_ambiguous: '交易先后关系不能唯一确定',
  cancellation_unlocated_record: '账户时间序列中存在无法定位的记录', cancellation_missing_balance: '缺少完整余额回补证据',
  cancellation_amount_mismatch: '原交易与冲回金额不匹配', cancellation_direction_mismatch: '原交易与冲回的记账方向不一致',
  cancellation_identity_conflict: '原交易与冲回身份字段存在冲突', cancellation_witness_untrusted: '前置余额缺少可靠交易依据',
  cancellation_balance_mismatch: '余额变化不能核实完整冲回', cancellation_validation_failed: '冲回证据未通过一致性校验',
  cancellation_historical_conflict: '冲回证据与本案历史流水冲突，未自动排除',
};
export const feedbackReason = (reason: string) => feedbackReasons[reason] || '其他自动分类结果，详见完整处理报告';
/** Where a record stands in its original: page and row of a PDF, else the row of its table. */
export const originalPlace = (row: { source_row?: number | null; details?: Record<string, string> | null }) => row.details?.document_page
  ? `PDF 第 ${row.details.document_page} 页第 ${row.details.document_line} 笔` : `原始第 ${row.source_row} 行`;
const feedbackRoles: Record<string, string> = { attachment: '未导入成员', transaction: '交易明细', account: '账户信息', client: '客户资料', subaccount: '子账户', address: '地址', phone: '联系方式', task: '查询任务', freeze: '冻结信息' };
/** A reversal found while the table was read is stored as a non-transaction row with its own reason, one matched by
 *  its marks as `cancelled`. The reader sees one number for both, and the other non-transaction rows without them. */
const readReversals = (summary: TableSummaryData) => summary.reason_counts?.reversal_pair ?? 0;
export const reversedCount = (summary: TableSummaryData) => (summary.cancelled ?? 0) + readReversals(summary);
export const nonTransactionCount = (summary: TableSummaryData) => summary.non_transaction - readReversals(summary);
export const unresolvedCount = (feedback: NonNullable<ImportPreview['feedback']>) => (feedback.unresolved ?? 0) + (feedback.review ?? 0);

const mappingRoleNames: Record<string, string> = { source_slip_reference: '传票号', source_log_reference: '日志号', independent_voucher_type: '凭证种类' };
const mappingBasis: Record<string, string> = { exact_header_alias: '按完整表头别名识别并校验', manual_override: '手动指定（已重预览）', source_transaction_id: '使用来源交易流水号', independent_voucher_reference: '凭证号为独立引用，不与交易流水号判冲突', independent_voucher_type: '保留来源凭证种类', source_slip_reference: '独立保留来源传票号', source_log_reference: '独立保留来源日志号', summary: '保留来源摘要原文', remark: '独立保留来源备注原文', explicit_time_format: '明确的日期时间格式',
  header_alias: '已识别', rule_verified: '已识别', model_verified: '已识别', model_agreed: '已识别',
  reading_header_alias: '按常见表头写法识别', paired_split_heading: '收入、支出两列表头成对识别',
  party_word_and_values: '列名写明对方，整列为多个对方账号',
  either_way_heading_over_flags: '列名并列收入与支出，整列写的是收付标志',
  matched_query_account_name: '查询账号与本方账号逐行一致',
  query_condition_owner: '查询条件只有一个值，作为本方', own_account_above_header: '本方账号取自表头上方',
  own_account_in_name: '本方账号取自文件名或工作表名' };
export const mappingExplanation = (item: Record<string, string>, shown: (path: string) => string = path => path) => [
  item.member_path && shown(item.member_path), `${mappingRoleNames[item.basis] || fieldNames[item.field] || item.field || '字段'} ← ${item.column || '未识别'}`,
  /^[1-9]\d*$/.test(item.header_row) && /^[1-9]\d*$/.test(item.column_index) ? `表头第 ${item.header_row} 行第 ${item.column_index} 列` : '',
  item.time_format ? `时间格式：${item.time_format}` : '',
  item.unit && ['amount', 'balance', 'income_amt', 'expense_amt'].includes(item.field) ? `来源单位：${item.unit}` : '', item.unit_factor && ['amount', 'balance', 'income_amt', 'expense_amt'].includes(item.field) ? `金额单位换算系数：${item.unit_factor}` : '',
  item.candidate_count ? `候选列：${item.candidate_count}` : '', item.decided_by === 'balance' ? '按余额变动识别' : Object.hasOwn(mappingBasis, item.basis) ? mappingBasis[item.basis] : '',
].filter(Boolean).join(' · ');
const documentExplanation = (item: Record<string, unknown>, isAttachment: boolean, shown: (path: string) => string) => isAttachment ? `${shown(String(item.member_path))} · 附件原件已保留` : [
  item.member_path ? shown(String(item.member_path)) : '来源表格', item.sheet ? `工作表：${String(item.sheet)}` : '',
  item.header_row != null ? `表头第 ${String(item.header_row)} 行`
    : headingWithoutMoney(item) ? `表头第 ${item.heading_without_money.row} 行` : '未能唯一识别表头',
  item.row_count != null ? `来源记录 ${String(item.row_count)} 条` : '',
  item.pages_without_rows ? `第 ${String(item.pages_without_rows)} 页没有流水` : '',
].filter(Boolean).join(' · ');

export function ResolutionSummary({ value, complete }: { value: NonNullable<ImportPreview['resolution']>; complete: boolean }) {
  if (!(value.unresolved_endpoints || value.conflicts)) return null;
  return <section className="resume-summary" aria-label="账户关联结果">
    <p><strong>{complete ? '账户关联已更新' : '账户资料关联预览'}</strong></p>
    <p>有 {value.unresolved_endpoints} 个账户标识尚未关联，{value.conflicts} 处资料冲突。已知卡号和原始记录继续保留，可在账户详情中核对。</p>
  </section>;
}

/** The figures to hold against the bank's slip, each as the receipt stated it when the file was imported: no
 *  amount is added up or derived here, and reversals stand under their own name. A part that is zero is left out; the parts are not forced to meet the number of original rows. */
export function ReconcileFigures({ summary, duplicates }: { summary: TableSummaryData; duplicates?: number }) {
  const totals = summary.currency_direction_totals;
  const sides = totals && typeof totals === 'object' ? Object.entries(totals).filter(([, value]) => value && typeof value === 'object') : [];
  const parts: Array<[string, number | undefined]> = [['冲正', reversedCount(summary)], ['待判', summary.unresolved], ['无资金变动', summary.non_monetary],
    ['非交易行', nonTransactionCount(summary)], ['辅助资料', summary.auxiliary]];
  // A currency stands under a side only where the receipt has an amount for it there. One whose rows name no side
  // at all has null for income and expense: it is listed under 未分方向 alone, never as a zero or a dash beside them.
  const money = (label: string, side: 'in' | 'out' | 'undirected') => {
    const listed = sides.filter(([, value]) => value[side] != null);
    return listed.length > 0 && <div><dt>{label}</dt>
      <dd>{listed.map(([currency, value]) => <span key={currency} className="mono">{typeof value[side] === 'string' ? formatMoney(value[side] as string) : '—'} {currency || '未标注币种'}</span>)}</dd></div>;
  };
  return <div className="ft-reconcile-row"><span>导入时</span><dl className="ft-reconcile">
    <div><dt>原件行数</dt><dd>{summary.record_total}</dd></div>
    <div><dt>计入笔数</dt><dd>{summary.accepted}{!!duplicates && <small> 其中重复 {duplicates}</small>}</dd></div>
    {parts.map(([label, count]) => !!count && <div key={label}><dt>{label}</dt><dd>{count}</dd></div>)}
    {money('收入合计', 'in')}{money('支出合计', 'out')}{money('未分方向', 'undirected')}
  </dl></div>;
}

/** The receipt counts a whole file. They stand beside one member's report only when that member is the whole file. */
export const memberFigures = (summary: TableSummaryData | null | undefined, memberPath: string, duplicates?: number) =>
  summary && summary.members.length === 1 && summary.members[0].member_path === memberPath
    ? <ReconcileFigures summary={summary} duplicates={duplicates} /> : undefined;

/** 「2 个文件、1 个工作表未导入」, or '' where everything was read. */
export const unreadText = (files = 0, sheets = 0) => {
  const parts = [[files, '文件'], [sheets, '工作表']].filter(([count]) => count).map(([count, name]) => `${count.toLocaleString('zh-CN')} 个${name}`);
  return parts.length ? `${parts.join('、')}未导入` : '';
};
const isSheet = (memberPath: string) => /(^|\/)worksheets\/\d{4}$/.test(memberPath);
/** How many of these members are sheets of a workbook that was read. */
export const sheetsAmong = (members: { member_path: string }[]) => members.filter(member => isSheet(member.member_path)).length;

/** A file or sheet that was not imported and why, as the receipt and the list of imports name it. */
export const refusedMember = (summary: TableSummaryData, failure: NonNullable<TableSummaryData['member_failures']>[number]) =>
  `未导入：${isSheet(failure.member_path) ? failure.reason
    : `${summary.member_names?.[failure.member_path] ?? failure.member_path}（${failure.reason}）`}`;

/** Where rows of a file or sheet wait because their own heading is not known, or a table beside the one read was left out. */
export const unreadRegions = (summary: TableSummaryData) => (summary.unread_regions ?? []).map(region => {
  const file = region.member_path.replace(/(^|\/)worksheets\/\d{4}$/, '');
  const sheet = isSheet(region.member_path) ? summary.documents?.find(document => document.member_path === region.member_path)?.sheet : '';
  const place = [file && (summary.members.length > 1 || file !== region.member_path) ? `${summary.member_names?.[file] ?? file} ` : '', sheet ? `工作表「${sheet}」` : ''].join('');
  const rows = `未计入：${place}第 ${region.source_row} 行起 ${region.rows.toLocaleString('zh-CN')} 行`;
  const [first, last] = region.columns ?? [];
  return first ? `${rows}的第 ${first}${last !== first ? ` 至 ${last}` : ''} 列（可能是并排的另一张表）` : `${rows}（表头认不出）`;
});

/** The columns of a table that was read which no rule reads, as far as they may tell something of its payments. */
export const unreadColumns = (summary: TableSummaryData) => (summary.documents ?? []).flatMap(document => {
  const columns = (document.unread_columns ?? []) as { header_row: number; column: number; heading: string }[];
  if (!columns.length) return [];
  const path = String(document.member_path ?? ''), file = path.replace(/(^|\/)worksheets\/\d{4}$/, '');
  const place = [file && summary.members.length > 1 ? `${summary.member_names?.[file] ?? file} ` : '', isSheet(path) && document.sheet ? `工作表「${document.sheet}」` : ''].join('');
  const names = [...new Set(columns.map(({ column, heading }) => heading ? `「${heading}」` : `第 ${column} 列`))];
  return [`未读取的列：${place}${names.slice(0, 12).join('、')}${names.length > 12 ? ` 等 ${names.length} 列` : ''}`];
});

export function TableSummary({ summary, complete = false, uncertain = false, duplicates }: { summary: TableSummaryData; complete?: boolean; uncertain?: boolean;
  /** Counted rows of this import that repeat one already held (in the case or earlier in the file), known once it is committed. */
  duplicates?: number }) {
  const evidence = summary.mapping_evidence ?? [], documents = summary.documents ?? [], examples = summary.unresolved_examples ?? [];
  const attachmentPaths = new Set(summary.members.filter(member => member.role === 'attachment').map(member => member.member_path));
  // Display only: an archive member's name as written; the path stays the identity.
  const shown = (path: string) => summary.member_names?.[path] ?? path;
  // Nothing counted and no table sheet named a single column under a heading row. A PDF
  // document always lists no columns: it is not a table and never takes this hint.
  const tables = documents.filter(document => !('pdf_status' in document) && document.role !== 'pdf');
  const headerless = summary.accepted === 0 && tables.length > 0 && tables.every(document =>
    document.header_row == null && !headingWithoutMoney(document) && (!Array.isArray(document.columns) || document.columns.length === 0));
  return <section className="resume-summary" aria-label="表格自动识别与全量校验汇总">
    <p><strong>表格自动识别 · 全量校验</strong></p>
    <ReconcileFigures summary={summary} duplicates={duplicates} />
    {summary.accepted === 0 && (summary.documents_kept ?? 0) > 0 && <p role="status">已收下 {summary.documents_kept} 份资料，暂不能读取为流水。</p>}
    {headerless && <p role="note">未能识别表头行。请确认文件第一行是列名后重新导入。</p>}
    {(summary.member_failures ?? []).length > 0 && <ul className="ft-member-failures" aria-label="未导入的文件">{summary.member_failures!.map(failure => <li key={failure.member_path}>{refusedMember(summary, failure)}{failure.detail && <span className="ft-member-failure-detail">读取提示：{failure.detail}</span>}</li>)}</ul>}
    {(summary.unread_regions ?? []).length > 0 && <ul className="ft-member-failures" aria-label="未计入的表">{unreadRegions(summary).map(text => <li key={text}>{text}</li>)}</ul>}
    {unreadColumns(summary).length > 0 && <ul className="ft-member-failures" aria-label="未读取的列">{unreadColumns(summary).map(text => <li key={text}>{text}</li>)}</ul>}
    {(summary.question_counts?.total_line_question ?? 0) > 0 && <p role="note" className="ft-total-question">有 {summary.question_counts!.total_line_question} 行疑似合计但金额对不上，已按交易计入，请核对；逐行依据见来源追溯。</p>}
    {(summary.export_limit_suspects ?? []).length > 0 && <p role="note">有 {summary.export_limit_suspects!.length} 处流水行数恰为整千，疑似受平台导出上限截断，请核对是否还有后续明细。</p>}
    {(summary.reason_counts.unsupported_attachment ?? 0) > 0 && <p role="note">有 {summary.reason_counts.unsupported_attachment} 份附件格式尚未适配，已保留原件。每份按一个来源条目登记，内部交易数量与金额未知，不能将此结果理解为整个目录已完整解析。</p>}
    <p>{complete ? '自动处理已完成，未计入资金流水的记录已' : uncertain ? '处理结果待核实。未计入资金流水的记录按规则' : '未计入资金流水的记录按规则'}保留来源和原因，无需逐条确认；这些记录不参与金额、交易笔数和关系统计。</p>
    {reversedCount(summary) > 0 && <p>已配对记录保留来源和核验依据，双方退出有效资金统计；退款、退货或仅有负号的记录不据此排除。</p>}
    {complete && (summary.excluded_flows ?? 0) > 0 && <p>本案有 {summary.excluded_flows} 条留存来源流水未计入有效统计。</p>}
    {summary.unresolved > 0 && <p role="note">分析仅使用可靠识别的有效流水，可能无法反映完整资金流向、金额和关联关系。未计入不代表金额为零或没有发生交易。</p>}
    {summary.accepted === 0 && <p>文件{complete ? '已处理' : '可保存处理结果'}，暂无可可靠计入的流水。</p>}
    {Object.keys(summary.currency_totals).length > 0 && <><p>可靠识别流水金额合计（按币种，含重复；非本次新增金额或净结算金额）：</p><ul>{Object.entries(summary.currency_totals).map(([currency, amount]) => <li key={currency} className="mono">{formatMoney(amount)} {currency || '未标注币种'}</li>)}</ul></>}
    {evidence.length > 0 && <details open><summary>字段映射、金额单位与方向依据（共 {evidence.length} 项）</summary><ul>{evidence.slice(0, 50).map((item, index) => <li key={index}>{mappingExplanation(item, shown)}</li>)}</ul>{evidence.length > 50 && <p>显示前50项，完整依据见处理报告。</p>}</details>}
    {Object.keys(summary.reason_counts).length > 0 && <details open><summary>全量校验与未计入原因</summary><ul>{Object.entries(summary.reason_counts).map(([reason, count]) => <li key={reason}>{feedbackReason(reason)}：{count} 条</li>)}</ul></details>}
    {examples.length > 0 && <details><summary>未计入记录的来源位置</summary><ul>{examples.map((row, index) => {
      const attachment = attachmentPaths.has(row.member_path);
      return <li key={index}>{shown(row.member_path)}{!attachment && ` · ${originalPlace(row)}`} · {feedbackReason(row.reason_code)}{!attachment && <SourceFieldEvidence details={row.details} />}</li>;
    })}</ul></details>}
    {documents.length > 0 && <details><summary>已检查的来源文件与工作表（共 {documents.length} 项）</summary><ul>{documents.slice(0, 50).map((item, index) => <li key={index}>{documentExplanation(item, attachmentPaths.has(String(item.member_path)), shown)}</li>)}</ul>{documents.length > 50 && <p>显示前50项，完整清单见处理报告。</p>}</details>}
  </section>;
}

export function FeedbackSummary({ feedback, complete = false, uncertain = false }: { feedback: NonNullable<ImportPreview['feedback']>; complete?: boolean; uncertain?: boolean }) {
  const examples = [...(feedback.unresolved_examples ?? []), ...(feedback.review_examples ?? [])].slice(0, 10);
  return <section className="resume-summary" aria-label="银行反馈包识别与处置汇总">
    <p><strong>银行反馈 ZIP · 已自动识别</strong></p><p className="muted">{complete ? '按固定规则自动分类并保存来源与处理结果' : '按固定规则自动分类'}，字段映射与流水模式不可修改。</p>
    <p>原始记录 {feedback.record_total} 条 · 交易明细表记录 {feedback.transaction_total} 条 · 来源已接纳流水 {feedback.accepted} 条 · 导入时已配对冲正/撤销 {feedback.cancelled ?? 0} 条（双方均不计有效资金） · 无资金变动 {feedback.non_monetary ?? 0} 条 · 未计入资金流水 <strong>{unresolvedCount(feedback)}</strong> 条 · 来源反馈 {feedback.non_transaction} 条 · 辅助资料 {feedback.auxiliary} 条</p>
    <p>{complete ? '自动处理已完成，未计入资金流水的记录已' : uncertain ? '处理结果待核实。未计入资金流水的记录按规则' : '未计入资金流水的记录按规则'}保留来源和原因，无需逐条确认；这些记录不参与金额、交易笔数和关系统计。</p>
    <p className="muted">仅按完整来源信息唯一配对冲正/撤销；配对双方保留来源记录，不计入有效资金统计。普通退款按来源记账方向与金额处理，不因摘要含“退款”自动排除。</p>
    {unresolvedCount(feedback) > 0 && <p role="note">分析仅使用可靠识别的有效流水，可能无法反映完整资金流向、金额和关联关系。未计入不代表金额为零或没有发生交易。</p>}
    {complete && (feedback.excluded_flows ?? 0) > 0 && <p>本案有 {feedback.excluded_flows} 条留存来源流水未计入有效统计。</p>}
    {Object.entries(feedback.currency_totals).length ? <><p>来源已接纳流水金额合计（按币种，含重复记录，已排除配对冲正/撤销双方；非本次新增金额或净结算金额）：</p><ul>{Object.entries(feedback.currency_totals).map(([currency, amount]) => <li key={currency} className="mono">{formatMoney(amount)} {currency || '未标注币种'}</li>)}</ul></> : <p>当前没有来源已接纳流水金额。</p>}
    {Object.entries(feedback.reason_counts).length > 0 && <details open><summary>自动分类依据</summary><ul>{Object.entries(feedback.reason_counts).map(([reason, count]) => <li key={reason}>{feedbackReason(reason)}：{count} 条</li>)}</ul></details>}
    {examples.length > 0 && <details><summary>未计入记录的来源示例（前 {examples.length} 条）</summary><ul>{examples.map((row, index) => <li key={index}>{row.member_path} · {originalPlace(row)} · {feedbackReason(row.reason_code)}</li>)}</ul></details>}
    <details><summary>包内来源文件与校验信息</summary><div className="preview-wrap"><table className="preview-table"><thead><tr><th>来源文件</th><th>记录类型</th><th>记录数</th><th>字节数</th><th>编码</th><th>SHA-256</th></tr></thead><tbody>{feedback.members.map(member => <tr key={member.member_path}><td>{member.member_path}</td><td>{feedbackRoles[member.role] || member.role}</td><td>{member.row_count}</td><td>{member.size_bytes}</td><td>{member.encoding || '—'}</td><td className="mono">{member.sha256}</td></tr>)}</tbody></table></div></details>
  </section>;
}

export function ImportRecordEvidence({ caseId, sourceId, client, scopeSignal, memberPath, openPreview = false, focusRow, pdfPage, onClearFocus, compact = false, initialRows = [], filename = '', memberNames }: { caseId: string; sourceId: string; client: FundsCaseClientV1; scopeSignal: AbortSignal; memberPath?: string; openPreview?: boolean; focusRow?: number; pdfPage?: number; onClearFocus?: () => void; compact?: boolean; initialRows?: PreviewFlow[]; filename?: string;
  /** Display only: {member path: name as written} from the import's table summary. */
  memberNames?: Record<string, string> }) {
  const [open, setOpen] = useState(false), [page, setPage] = useState(1), [reload, setReload] = useState(0);
  const [data, setData] = useState<ImportRecordPage | null>(null), [error, setError] = useState(''), [loading, setLoading] = useState(false);
  const recordsElement = useRef<HTMLDivElement>(null), recordPage = focusRow === undefined ? page : 1;
  useEffect(() => { if ((compact || openPreview || focusRow !== undefined) && !scopeSignal.aborted) setOpen(true); }, [compact, openPreview, focusRow, scopeSignal]);
  useEffect(() => { if (data && focusRow !== undefined && !scopeSignal.aborted) { recordsElement.current?.scrollIntoView?.({ block: 'nearest' }); recordsElement.current?.focus({ preventScroll: true }); } }, [data, focusRow, scopeSignal]);
  useEffect(() => {
    if (!open || !client.importRecords || scopeSignal.aborted) return;
    const controller = new AbortController(); let active = true;
    const unlink = linkAbortSignal(scopeSignal, controller);
    const revoke = () => { setData(null); setOpen(false); };
    scopeSignal.addEventListener('abort', revoke, { once: true });
    setData(null); setError(''); setLoading(true);
    const records = pdfPage !== undefined ? client.importRecords(sourceId, recordPage, controller.signal, memberPath, focusRow, pdfPage)
      : focusRow !== undefined ? client.importRecords(sourceId, 1, controller.signal, memberPath, focusRow)
      : memberPath === undefined ? client.importRecords(sourceId, recordPage, controller.signal)
      : client.importRecords(sourceId, recordPage, controller.signal, memberPath);
    records.then(value => {
      if (!active || controller.signal.aborted) return;
      if (value.case_id !== caseId || value.source_id !== sourceId || memberPath !== undefined && value.items.some(item => item.member_path !== memberPath)
        || focusRow !== undefined && value.items.some(item => item.source_row !== focusRow)
        || pdfPage !== undefined && value.items.some(item => item.details.pdf_page !== String(pdfPage)))
        throw new Error('来源记录与当前案件、文件或定位不一致。');
      setData(value);
    }).catch(reason => { if (active && !controller.signal.aborted && reason.name !== 'AbortError') setError(reason.message); })
      .finally(() => { if (active && !controller.signal.aborted) setLoading(false); });
    return () => { active = false; scopeSignal.removeEventListener('abort', revoke); unlink(); controller.abort(); };
  }, [client, caseId, sourceId, scopeSignal, memberPath, recordPage, focusRow, pdfPage, open, reload]);
  if (scopeSignal.aborted) return null;
  if (!client.importRecords) return compact ? <ImportDataPreview memberNames={memberNames} rows={initialRows} filename={filename} /> : null;
  if (compact && focusRow === undefined) return <>
    <ImportDataPreview memberNames={memberNames} rows={data && data.items.some(row => Object.hasOwn(row, 'preview')) ? data.items.flatMap(row => row.preview ? [row.preview] : []) : initialRows} filename={filename} />
    {error && <p role="alert">{error}<button className="ft-text-button" onClick={() => setReload(value => value + 1)}>重试</button></p>}

  </>;
  return <details open={open} className={compact ? 'ft-focused-evidence' : undefined} onToggle={event => setOpen(event.currentTarget.open)}><summary>{pdfPage !== undefined ? `第 ${pdfPage} 页原行与核证结果` : compact ? '来源行' : '来源记录与关联依据'}</summary>
    {!compact && pdfPage === undefined && <p>以下为当前保留的来源记录与关联资料，导入当时统计不变。</p>}
    {focusRow !== undefined && <p className="ft-focused-row" role="status">{data?.items.length ? '已定位原始第' : '定位原始第'} {focusRow} 行{onClearFocus && <button className="ft-text-button" onClick={onClearFocus}>查看该文件全部来源记录</button>}</p>}
    {loading && <p role="status">正在加载来源记录…</p>}
    {error && <p role="alert">{error}<button onClick={() => setReload(value => value + 1)}>重试来源记录</button></p>}
    {data && data.items.some(row => row.preview) && <ImportDataPreview memberNames={memberNames} rows={data.items.flatMap(row => row.preview ? [row.preview] : [])}
      filename={memberPath ? memberNames?.[memberPath] ?? memberPath : '当前来源'} heading="来源行数据预览" note="当前留存流水值 · 原始值与处置见下方" ariaLabel="来源行数据预览，可上下左右滚动" />}
    {data && <div className="ft-record-scroll" ref={recordsElement} role="region" tabIndex={0} aria-label="来源记录预览，可上下左右滚动">{data.items.map(row => <article key={row.record_no} data-focused={row.source_row === focusRow}>
      <p>{memberNames?.[row.member_path] ?? row.member_path} · {pdfPage === undefined ? originalPlace(row) : `页内第 ${row.details.pdf_row} 条`} · {feedbackReason(row.reason_code)}</p>
      <SourceFieldEvidence details={row.details} expanded={pdfPage !== undefined || row.source_row === focusRow} />
    </article>)}</div>}
    {data && data.total === 0 && <p>未保留可查询的来源记录。</p>}
    {data && data.total > data.page_size && <div className="source-pagination"><button aria-label="来源记录上一页" disabled={loading || page <= 1} onClick={() => setPage(value => value - 1)}>上一页</button><span>第 {data.page} / {Math.ceil(data.total / data.page_size)} 页</span><button aria-label="来源记录下一页" disabled={loading || page * data.page_size >= data.total} onClick={() => setPage(value => value + 1)}>下一页</button></div>}
  </details>;
}
