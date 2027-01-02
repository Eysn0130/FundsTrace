import { useCallback, useEffect, useRef, useState } from 'react';
import { RESUMED_LINE } from './resumed-import';
import { UpgradeRereadPanel } from './UpgradeRereadPanel';
import { canWithdrawColumn, sourceIssueMessage } from './import-workflow.mjs';
import { fieldNames } from './import-fields';
import { feedbackReason, refusedMember, reversedCount, sheetsAmong, unreadColumns, unreadRegions, unreadText } from './ImportDetails';
import type { CleanupResult, ColumnUseDecisions, FeedbackSummary, ImportSession, TableSummary } from '../../../contracts/api-v1';
import { Modal } from '../components/Modal';
import { displayOperationalTime } from '../lib/format';
import type { FundsCaseClientV1, FundsCaseContextV1, FundsHostActionsV1 } from '../panel/host';
import { linkAbortSignal } from '../panel/cancellation';

const stages = { ready: '等待确认', parsing: '正在解析', importing: '正在写入', done: '已完成', error: '未完成' };

// Files and sheets that were not imported, in the receipt's words; past a few, how many more it lists.
const LISTED = 3;
const refused = (named: string[]) => named.length > 0 && <ul className="history-refused" aria-label="未导入的文件">{named.slice(0, LISTED).map(text => <li key={text}>{text}</li>)}
  {named.length > LISTED && <li>另有 {named.length - LISTED} 个未导入</li>}</ul>;
// Files kept as one record each because nothing in them could be read: they are files, not undecided rows.
const filesKept = (summary: TableSummary) => (summary.reason_counts.intake_member_unreadable ?? 0) + (summary.reason_counts.unsupported_attachment ?? 0);
// The members of a bank's reply that were left out; what the system put into the ZIP is none of its files.
const leftOut = (summary: FeedbackSummary) => (summary.not_imported ?? []).filter(entry => entry.reason !== 'system_metadata')
  .map(entry => `未导入：${entry.member_path}（${feedbackReason(entry.reason).replace(/，未导入$/, '')}）`);
const systemFiles = (summary: TableSummary) => summary.reason_counts.non_business_attachment ?? 0;
const notImported = (count: number, sheets = 0) => count > 0 && <> · <span className="files-unread">{unreadText(count - sheets, sheets)}</span></>;

// Inspect the saved revision without creating a new preview or scheduling any work.
function ReadyFields({ client, signal, importId, revision, onCheck, onWithdraw, busy }: {
  onCheck: (id: string, revision: string, valid: boolean) => void;
  client: FundsCaseClientV1; signal: AbortSignal; importId: string; revision: string;
  onWithdraw: (position: string) => void; busy: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<ColumnUseDecisions>();
  const [error, setError] = useState('');
  useEffect(() => {
    if (!open || signal.aborted || !client.columnDecisions) return;
    const controller = new AbortController();
    const unlink = linkAbortSignal(signal, controller);
    void client.columnDecisions(importId, revision, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      if (value.revision !== revision || value.decisions.some(row =>
        row.status === 'suggested' && row.scope.preview_revision !== revision)) {
        onCheck(importId, revision, false);
        setError('预览已更新，请刷新记录。');
      } else {
        onCheck(importId, revision, !value.source_issue);
        if (value.source_issue) setError(sourceIssueMessage(value.source_issue));
        else setStatus(value);
      }
    }, failure => {
      if (controller.signal.aborted) return;
      const code = failure?.code;
      const expired = code === 'ready_evidence_expired';
      if (expired || ['source_changed', 'source_missing', 'reread_source_changed', 'ready_evidence_stale'].includes(code)) {
        onCheck(importId, revision, expired);
        setError(sourceIssueMessage(code));
      } else setError('暂时无法核对这次预览，请刷新记录。');
    });
    return () => { unlink(); controller.abort(); };
  }, [client, signal, open, importId, revision, onCheck]);
  const offers = status?.decisions.filter(row => row.status === 'suggested') ?? [];
  const frozen = status?.decisions.filter(row => canWithdrawColumn(row) && row.agreement?.withdrawable === true) ?? [];
  const questions = status?.questions?.filter(cell => cell.state !== 'decided'
    && !offers.some(row => row.position === cell.position)) ?? [];
  return <>
    <button type="button" className="text-button" aria-expanded={open}
      onClick={() => { setStatus(undefined); setError(''); setOpen(!open); }}>{open ? '收起字段进度' : '查看字段进度'}</button>
    {open && <div role="status">
      {error || (!status ? '正在读取字段进度…' : !status.planned ? '字段进度尚未返回，请稍后再查看。'
        : !offers.length && !questions.length && !frozen.length ? '这次预览没有待确认或待核的字段。' : null)}
      {status?.read_only && <p>原件曾变化或缺失，以下记录仅供查看。继续导入时将重新预览。</p>}
      {frozen.map(row => <p key={row.position}>{row.scope.member_path} · 表头第 {row.scope.header_row} 行第 {row.column} 列 · {fieldNames[row.field]} · 原预览已采用
        {!status?.read_only && <button type="button" className="text-button" disabled={busy} onClick={() => onWithdraw(row.position)}
          aria-label={`撤回原预览的${fieldNames[row.field]}，${row.scope.member_path} 表头第 ${row.scope.header_row} 行第 ${row.column} 列`}>撤回这项</button>}</p>)}
      {offers.map(row => <p key={row.position}>{row.scope.member_path} · 表头第 {row.scope.header_row} 行第 {row.column} 列 · {fieldNames[row.field]} · {status?.read_only ? '原建议' : '待确认'}</p>)}
      {questions.map(cell => <p key={cell.position}>{cell.member_path} · 表头第 {cell.header_row} 行
        {cell.column ? `第 ${cell.column} 列` : ` · ${fieldNames[cell.field]}`} · {cell.state === 'deciding' ? '判断中' : '待核'}</p>)}
    </div>}
  </>;
}

export function ImportHistoryDialog({ target, client, scopeSignal, importId, actions, onClose, onOpen, onShowAll }: {
  target: FundsCaseContextV1; client: FundsCaseClientV1; scopeSignal: AbortSignal; importId?: string; actions?: FundsHostActionsV1; onClose: () => void; onOpen: (session: ImportSession) => void; onShowAll?: () => void;
}) {
  const [items, setItems] = useState<ImportSession[]>([]);
  const [unavailable, setUnavailable] = useState<Record<string, string | undefined>>({});
  const checked = useCallback((id: string, revision: string, valid: boolean) => {
    setUnavailable(previous => ({ ...previous, [id]: valid ? undefined : revision }));
  }, []);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const [cleanup, setCleanup] = useState<CleanupResult | null>(null);
  const [cleanBusy, setCleanBusy] = useState(false);
  const [cleanError, setCleanError] = useState('');
  const [actionError, setActionError] = useState('');
  const [actionBusy, setActionBusy] = useState('');
  const lifetime = useRef(new AbortController());
  useEffect(() => {
    if (lifetime.current.signal.aborted) lifetime.current = new AbortController();
    const controller = lifetime.current;
    const unlink = linkAbortSignal(scopeSignal, controller);
    return () => { unlink(); controller.abort(); };
  }, [scopeSignal]);
  useEffect(() => {
    const controller = new AbortController(); let active = true; let timer: ReturnType<typeof setTimeout>;
    const unlink = linkAbortSignal(scopeSignal, controller);
    setLoading(true); setItems([]); setError('');
    const load = async () => {
      if (!active || controller.signal.aborted) return;
      try {
        const value = await (importId ? client.imports(controller.signal, importId) : client.imports(controller.signal));
        if (!active || controller.signal.aborted) return;
        if (value.case_id !== target.caseId || value.items.some(item => item.case_id !== target.caseId)) throw new Error('导入记录与当前案件不一致。');
        const current = importId ? value.items.filter(item => item.import_id === importId && item.surface === 'v1') : value.items;
        setItems(current); setError('');
        if (current.some(item => item.stage === 'parsing' || item.stage === 'importing')) timer = setTimeout(() => void load(), 1500);
      } catch (reason) { if (active && !controller.signal.aborted && (reason as Error).name !== 'AbortError') setError((reason as Error).message); }
      finally { if (active && !controller.signal.aborted) setLoading(false); }
    };
    void load();
    return () => { active = false; clearTimeout(timer); unlink(); controller.abort(); };
  }, [client, target.caseId, importId, reload, scopeSignal]);
  const clean = async (dryRun: boolean) => {
    const signal = lifetime.current.signal;
    if (signal.aborted || scopeSignal.aborted) return;
    setCleanBusy(true); setCleanError('');
    try { const value = await client.cleanup(dryRun, signal); if (!signal.aborted) { setCleanup(value); if (!dryRun) setReload(value => value + 1); } }
    catch (reason) { if (!signal.aborted) setCleanError((reason as Error).message); }
    finally { if (!signal.aborted) setCleanBusy(false); }
  };
  const withdrawing = useRef(false);
  const withdrawField = async (item: ImportSession, position: string) => {
    const signal = lifetime.current.signal, revision = item.request?.ready_revision;
    if (signal.aborted || scopeSignal.aborted || withdrawing.current || !revision || item.stage !== 'ready'
        || item.case_id !== target.caseId || !item.source_available) return;
    withdrawing.current = true;
    setActionBusy(item.import_id); setActionError('');
    try {
      const next = await client.repreview(item.import_id, { mode: item.mode, mapping: item.mapping, ready_revision: revision,
        column_decisions: [{ receipt_id: position, rejected_by_user: true }] }, signal);
      if (signal.aborted) return;
      if (next.import_id !== item.import_id || next.case_id !== item.case_id
          || !next.ready_evidence?.revision || next.ready_evidence.revision === revision) {
        throw new Error('撤回结果尚未核实，请刷新记录。');
      }
      setReload(value => value + 1);
    } catch (reason) {
      if (!signal.aborted) {
        setActionError((reason as Error).message);
        setReload(value => value + 1);
      }
    } finally {
      withdrawing.current = false;
      if (!signal.aborted) setActionBusy('');
    }
  };
  const openLegacy = async (importId: string) => {
    if (!actions?.openLegacyImport) return;
    const signal = lifetime.current.signal;
    if (signal.aborted || scopeSignal.aborted) return;
    setActionBusy(importId); setActionError('');
    try { await actions.openLegacyImport(importId, signal); }
    catch (reason) { if (!signal.aborted) setActionError((reason as Error).message); }
    finally { if (!signal.aborted) setActionBusy(''); }
  };
  return <Modal title="导入记录" onClose={onClose} busy={cleanBusy} className="modal history-dialog"
    headerAction={<button className="button secondary" disabled={loading || cleanBusy} onClick={() => setReload(value => value + 1)}>刷新记录</button>}>
    <div className="modal-context">当前案件 <strong>{target.name}</strong><span>{importId ? '指定导入记录 · 仅本案' : '最近 100 条 · 仅本案'}</span>{importId && onShowAll && <button className="text-button" onClick={onShowAll}>查看最近导入记录</button>}</div>
    <div className="history-toolbar">
      <p>继续导入时会重新预览，不会自动写入。</p>
      <p className="muted">撤回后仍保留导入时的回执。回执不能证明历史问题已解决，当前有效流水以案件统计和现有来源关联为准。</p>
    </div>
    {!importId && <UpgradeRereadPanel client={client} caseId={target.caseId} scopeSignal={scopeSignal} onChanged={() => setReload(value => value + 1)} onReview={onOpen} />}
    {error && <div role="alert" className="error-banner">{error}<button onClick={() => setReload(value => value + 1)}>重试记录查询</button></div>}
    {actionError && <div role="alert" className="error-banner">{actionError}</div>}
    <div className="import-history" aria-busy={loading}>
      {loading && <p role="status" className="source-empty">正在加载本案导入记录…</p>}
      {!loading && !items.length && !error && <p className="source-empty">{importId ? '未找到可在此核对的本案导入记录。' : '本案暂无可查看的导入任务回执。'}</p>}
      {items.map(item => <article className="history-record" key={item.import_id}>
        <div className="history-description"><strong>{item.filename}</strong><p>{displayOperationalTime(item.created_at)} · {item.withdrawn ? '已撤回或已被替换，不再计入' : stages[item.stage]}{item.replaces_source_id && ' · 确认导入后替换原批次'}{item.attempt > 0 ? ` · 已尝试 ${item.attempt} 次` : ''}{item.upgrade_reread ? (item.upgrade_reverted ? ' · 升级重读（已退回）' : ' · 升级重读') : ''}</p>
          {item.result && (item.result.feedback ? <><p>自动处理完成 · 已保存 {item.result.feedback.record_total} 条记录{notImported(leftOut(item.result.feedback).length)}</p><p>新增流水记录 {item.result.ok} 条 · 重复 {item.result.rows_dup} 条 · 导入时已配对冲正/撤销 {item.result.feedback.cancelled ?? 0} 条（双方均不计有效资金） · 无资金变动 {item.result.feedback.non_monetary ?? 0} 条 · 含义未确定 {(item.result.feedback.unresolved ?? 0) + (item.result.feedback.review ?? 0)} 条 · 来源反馈 {item.result.feedback.non_transaction} 条 · 辅助资料 {item.result.feedback.auxiliary} 条</p>{(item.result.feedback.excluded_flows ?? 0) > 0 && <p className="source-note">本案有 {item.result.feedback.excluded_flows} 条留存来源流水未计入有效统计。</p>}<p className="source-note">含义未确定的记录已独立保留，不计入资金统计。</p>{refused(leftOut(item.result.feedback))}</> : item.result.table_summary ? (() => {
            const summary = item.result.table_summary!, kept = filesKept(summary), files = kept + systemFiles(summary), failures = summary.member_failures ?? [];
            return <><p>自动处理完成 · 已保存 {summary.record_total - files} 条记录{notImported(failures.length, sheetsAmong(failures))}</p><p>新增流水记录 {summary.effective_added ?? item.result.ok} 条 · 重复 {item.result.rows_dup} 条 · 本次规则未接纳为流水 {summary.record_total - summary.accepted - files} 条（含义未确定 {summary.unresolved - kept} 条） · 导入时已配对冲正/撤销 {reversedCount(summary)} 条（双方均不计有效资金）</p>{summary.effective_added != null && summary.effective_added !== item.result.ok && <p className="source-note">本次保留来源流水记录 {item.result.ok} 条，其中新增有效流水记录 {summary.effective_added} 条；已有配对依据的记录不重复进入统计。</p>}{(summary.excluded_flows ?? 0) > 0 && <p className="source-note">本案有 {summary.excluded_flows} 条留存来源流水未计入有效统计。</p>}<p className="source-note">未确定记录保留来源和原因。分析仅使用有效流水，未计入不代表金额为零或没有交易。</p>{refused([...failures.map(failure => refusedMember(summary, failure)), ...unreadRegions(summary)])}{unreadColumns(summary).map(text => <p key={text} className="source-note">{text}</p>)}</>;
          })() : <p>新增流水记录 {item.result.ok} 条 · 重复 {item.result.rows_dup} 条 · 跳过 {item.result.skipped} 行</p>)}
          {item.resumed_after_restart && item.stage === 'done' && <p className="source-note">{item.resumed_notice ?? RESUMED_LINE}。</p>}
          {!item.source_available && <p className="source-note">{item.source_state === 'cleaned' ? '原始上传已清理' : '原始上传不可用'}</p>}
          {item.stage === 'error' && <p className="source-note">{item.recoverable ? '任务未完成，原始文件可用于重新预览。' : '任务未完成，当前无法继续；请检查原始文件。'}</p>}
          {item.surface === 'v1' && item.stage === 'ready' && item.source_available && item.request?.ready_revision && client.columnDecisions &&
            <ReadyFields onCheck={checked} key={item.request.ready_revision} client={client} signal={scopeSignal} importId={item.import_id} revision={item.request.ready_revision}
              busy={!!actionBusy || cleanBusy} onWithdraw={position => void withdrawField(item, position)} />}
        </div><div className="history-action">
          {item.surface === 'legacy' ? <div><button className="button secondary" disabled={!actions?.openLegacyImport || actionBusy === item.import_id} onClick={() => void openLegacy(item.import_id)}>在 G6 工作区查看 <span aria-hidden="true">↗</span></button>{!actions?.openLegacyImport && <p className="source-note">宿主未提供旧版工作区导航。</p>}</div>
            : item.stage === 'done' ? <button className="button secondary" onClick={() => onOpen(item)}>查看回执</button>
              : item.stage === 'parsing' || item.stage === 'importing' ? <button className="button secondary" onClick={() => onOpen(item)}>查看进度</button>
                : item.source_available && (!item.request?.ready_revision || unavailable[item.import_id] !== item.request.ready_revision) && (item.stage === 'ready' || item.recoverable) ? <button className="button secondary" disabled={actionBusy === item.import_id} aria-label={`继续导入 ${item.filename}`} onClick={() => onOpen(item)}>继续导入</button> : <span className="muted">无法继续</span>}
        </div>
      </article>)}
    </div>
    <section className="cleanup-section" aria-label="上传留存清理"><div><h3>到期上传文件</h3><p className="muted">先预览本案清理范围；已用于流水追溯的文件受保护。</p></div><button className="button secondary" disabled={cleanBusy} onClick={() => void clean(true)}>预览清理</button>
      {cleanError && <div role="alert" className="error-banner">{cleanError}</div>}
      {cleanup && <div className="cleanup-result" role="status">{cleanup.dry_run ? `可清理 ${cleanup.eligible} 个 · 受保护 ${cleanup.protected} 个 · 待处理 ${cleanup.queued} 个` : `已清理 ${cleanup.deleted} 个 · 已缺失 ${cleanup.missing} 个 · 失败 ${cleanup.failed} 个`}
        {cleanup.dry_run && (cleanup.eligible > 0 || cleanup.queued > 0) && <button className="button secondary" disabled={cleanBusy} onClick={() => void clean(false)}>确认清理本案到期文件</button>}</div>}
    </section>
    <footer className="modal-footer"><button className="button primary" disabled={cleanBusy} onClick={onClose}>返回流水核对</button></footer>
  </Modal>;
}
