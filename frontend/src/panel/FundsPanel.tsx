import { useEffect, useState, useRef, useCallback, type FormEvent, type ReactNode } from 'react';
import type { CaseStats, Flow, FlowPage, ImportSession } from '../../../contracts/api-v1';
import { formatMoney, displayTime, displayTimeBound, displayTradeTime } from '../lib/format';
import { certainPart, comparing, nextLook, OpenPart } from '../lib/certainty';
import { Modal } from '../components/Modal';
import { ImportDialog } from '../features/ImportDialog';
import { unreadText } from '../features/ImportDetails';
import { ImportHistoryDialog } from '../features/ImportHistoryDialog';
import { RowDirectionsDialog } from '../features/RowDirections';
import { CurrencyQuestionsDialog } from '../features/CurrencyQuestions';
import { DateQuestionsDialog } from '../features/DateQuestions';
import { TableQuestionsDialog } from '../features/TableQuestions';
import { FlowSources } from '../features/FlowSources';
import { FUNDS_PANEL_VERSION, type FundsPanelHostV1, type FundsPanelSessionV1 } from './host';
import { linkAbortSignal, runUnlessAborted, waitForNextPoll } from './cancellation';
import { FeedbackBoundary, type FundsFeedbackPort } from '../feedback/Feedback';


type FlowSort = 'time_desc' | 'time_asc' | 'amount_desc' | 'amount_asc';
type Filters = { account: string; kw: string; page: number; time_from?: string; time_to?: string; min_amount?: string; max_amount?: string; currency?: string; sort?: FlowSort };
type Range = { from: string; to: string; min: string; max: string };
const emptyRange: Range = { from: '', to: '', min: '', max: '' };
const rangeOf = (filters: Filters): Range => ({ from: filters.time_from ?? '', to: filters.time_to ?? '', min: filters.min_amount ?? '', max: filters.max_amount ?? '' });
/** Conditions left empty are left out, so a host that knows only the first three receives only those. */
const compact = ({ account, kw, page, ...rest }: Filters): Filters => ({ account, kw, page, ...Object.fromEntries(Object.entries(rest).filter(([, value]) => value)) });
/** The service's own name for records that state no currency. */
const UNMARKED = '__none__';
/** Totals a newer service reports with the case; an older one leaves them out and their cells stay away. */
type DenseStats = CaseStats & { tmin?: string | null; tmax?: string | null; undecided_groups?: ReadonlyArray<{ currency: string; count: number }> | null; undecided_rows?: ReadonlyArray<{ currency: string; count: number; amount: string | null }>; answered_rows?: number; currency_files?: { waiting: number; answered: number } | null; date_rows?: { waiting: number; answered: number } | null; table_questions?: { waiting: number; answered: number } | null; currency_counts?: ReadonlyArray<{ currency: string; count: number }> };
const emptyFilters: Filters = { account: '', kw: '', page: 1 };
export type FundsQueryDraft = Readonly<{ filters: Filters; account: string; keyword: string; range?: Range; currencies?: readonly string[] }>;
type WorkspacePresentation = { initialDraft?: FundsQueryDraft; onDraftChange?: (draft: FundsQueryDraft) => void; caseActions?: ReactNode; retained?: boolean; navigationPending?: boolean; openImportRequest?: { importId: string; sequence: number }; importSettlement?: { importId: string; sequence: number } };

const waits = (stats: DenseStats | CaseStats | null) => !!stats?.ledgers_pending || comparing(stats?.certainty);

export function FundsPanel({ host, workspace, feedback, active = true, revision = 0 }: { host: FundsPanelHostV1; workspace?: WorkspacePresentation; feedback?: FundsFeedbackPort; active?: boolean; revision?: number }) {
  const session = host.session;
  const binding = session?.client.binding;
  const valid = host.version === FUNDS_PANEL_VERSION && session && binding?.caseId === session.context.caseId && binding.scopeKey === session.scopeKey && binding.generation === session.generation;
  return <div className="funds-trace funds-panel">{valid ? <FeedbackBoundary key={JSON.stringify([session.context.caseId, session.scopeKey, session.generation])} port={feedback} scope={{ caseId: session.context.caseId, generation: session.generation }} signal={session.signal}><SessionBoundary session={session} workspace={workspace} active={active} revision={revision} /></FeedbackBoundary>
    : <section className="main-workspace"><div className="empty-state"><h2>{session ? '案件会话绑定无效' : '未选择案件'}</h2><p>请由宿主提供当前案件会话。</p></div></section>}</div>;
}

function SessionBoundary({ session, workspace, active, revision }: { session: FundsPanelSessionV1; workspace?: WorkspacePresentation; active: boolean; revision: number }) {
  const [revoked, setRevoked] = useState(session.signal.aborted);
  useEffect(() => {
    const abort = () => setRevoked(true);
    if (session.signal.aborted) abort();
    session.signal.addEventListener('abort', abort, { once: true });
    return () => session.signal.removeEventListener('abort', abort);
  }, [session.signal]);
  return revoked || session.signal.aborted ? <section className="main-workspace"><div className="empty-state"><h2>案件会话已撤销</h2><p>请由宿主重新绑定当前案件。</p></div></section> : <BoundFundsPanel session={session} workspace={workspace} active={active} revision={revision} />;
}

function BoundFundsPanel({ session, workspace, active, revision }: { session: FundsPanelSessionV1; workspace?: WorkspacePresentation; active: boolean; revision: number }) {
  const { context, client, actions } = session;
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const [refused, setRefused] = useState(false);
  const [ledgerRead, setLedgerRead] = useState<{ stats: DenseStats; page: FlowPage; revision: number } | null>(null);
  const { stats, page } = ledgerRead?.revision === revision ? ledgerRead : { stats: null, page: null };
  const [loading, setLoading] = useState(false);
  const ledger = useRef<HTMLDivElement>(null);
  const accountInput = useRef<HTMLInputElement>(null);
  const [fullColumns, setFullColumns] = useState(false);
  const [filters, setFilters] = useState<Filters>(() => workspace?.initialDraft?.filters ?? emptyFilters);
  const [accountDraft, setAccountDraft] = useState(() => workspace?.initialDraft?.account ?? '');
  const [keywordDraft, setKeywordDraft] = useState(() => workspace?.initialDraft?.keyword ?? '');
  const [rangeDraft, setRangeDraft] = useState<Range>(() => workspace?.initialDraft?.range ?? rangeOf(workspace?.initialDraft?.filters ?? emptyFilters));
  // An older host answers without the range totals and would ignore these conditions, so their controls stay away.
  const ranged = useRef(Object.keys(workspace?.initialDraft?.filters ?? emptyFilters).length > 3);
  // The currencies of the last good read: the choice must outlive a failed read and a return to this case.
  const [known, setKnown] = useState<readonly string[]>(() => workspace?.initialDraft?.currencies ?? []);
  const refocus = useRef<'time' | 'amount' | null>(null);
  const [selectedFlow, setSelectedFlow] = useState<Flow | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [directionsOpen, setDirectionsOpen] = useState(false);
  const [currenciesOpen, setCurrenciesOpen] = useState(false);
  const [datesOpen, setDatesOpen] = useState(false);
  const [tablesOpen, setTablesOpen] = useState(false);
  const tablesLink = useRef<HTMLButtonElement>(null), tablesLeft = useRef(false);
  const datesLink = useRef<HTMLButtonElement>(null), datesLeft = useRef(false);
  const currenciesLink = useRef<HTMLButtonElement>(null), currenciesLeft = useRef(false);
  const directionsLink = useRef<HTMLButtonElement>(null), directionsLeft = useRef(false);
  // An answer reads the case again, so the control the dialog was opened from is a new one when it closes.
  useEffect(() => {
    if (directionsOpen) directionsLeft.current = true;
    else if (directionsLeft.current && stats) { directionsLeft.current = false; directionsLink.current?.focus({ preventScroll: true }); }
  }, [directionsOpen, stats]);
  useEffect(() => {
    if (currenciesOpen) currenciesLeft.current = true;
    else if (currenciesLeft.current && stats) { currenciesLeft.current = false; currenciesLink.current?.focus({ preventScroll: true }); }
  }, [currenciesOpen, stats]);
  useEffect(() => {
    if (datesOpen) datesLeft.current = true;
    else if (datesLeft.current && stats) { datesLeft.current = false; datesLink.current?.focus({ preventScroll: true }); }
  }, [datesOpen, stats]);
  useEffect(() => {
    if (tablesOpen) tablesLeft.current = true;
    else if (tablesLeft.current && stats) { tablesLeft.current = false; tablesLink.current?.focus({ preventScroll: true }); }
  }, [tablesOpen, stats]);
  const [historyImportId, setHistoryImportId] = useState<string | undefined>();
  const [resumeSession, setResumeSession] = useState<ImportSession | undefined>();
  const [returnToHistory, setReturnToHistory] = useState(false);
  const importObservation = useRef(0);
  const openedRequest = useRef<number | undefined>(undefined);
  const [graphError, setGraphError] = useState('');
  const [graphBusy, setGraphBusy] = useState(false);
  const lifetime = useRef(new AbortController());
  const onDraftChange = useRef(workspace?.onDraftChange);
  onDraftChange.current = workspace?.onDraftChange;
  useEffect(() => { onDraftChange.current?.({ filters: { ...filters }, account: accountDraft, keyword: keywordDraft, range: rangeDraft, currencies: known }); }, [filters, accountDraft, keywordDraft, rangeDraft, known]);
  useEffect(() => {
    if (lifetime.current.signal.aborted) lifetime.current = new AbortController();
    const controller = lifetime.current;
    const unlink = linkAbortSignal(session.signal, controller);
    return () => { unlink(); controller.abort(); };
  }, [session.signal]);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController(); let live = true, correctingPage = false;
    const unlink = linkAbortSignal(session.signal, controller);
    if (controller.signal.aborted) return unlink;
    setLedgerRead(null); setSelectedFlow(null); setLoading(true); setError(''); setRefused(false);
    // The two endpoints can straddle a commit. Retry the submitted pair,
    // never an edited draft or just the response that happened to finish first.
    const read = async () => {
      for (let attempt = 0; attempt < 3; attempt++) {
        const [nextStats, nextPage] = await Promise.all([
          runUnlessAborted(controller.signal, () => client.stats(controller.signal)),
          runUnlessAborted(controller.signal, () => client.flows(filters, controller.signal)),
        ]);
        if (!live || controller.signal.aborted) return;
        if (nextStats.case_id !== context.caseId || nextPage.case_id !== context.caseId || nextPage.items.some(row => row.case_id !== context.caseId)) throw new Error('返回的案件与当前案件不一致，请重新加载。');
        // Older hosts may omit both optional revisions.
        const stamp = nextPage.analysis_revision ?? null;
        if ((nextStats.analysis_revision ?? null) !== stamp ||
            nextPage.items.some(row => row.analysis_revision != null && row.analysis_revision !== stamp)) continue;
        // A withdrawal may retire the saved page while this case is hidden.
        // Re-read only the submitted query, never the text still being edited.
        const lastPage = Math.max(1, Math.ceil(nextPage.total / nextPage.page_size));
        if (filters.page > lastPage) {
          correctingPage = true;
          setFilters(current => current === filters ? { ...current, page: lastPage } : current);
          return;
        }
        if (nextPage.total && !nextPage.items.length) throw new Error('本页流水未完整返回，请重新加载。');
        setLedgerRead({ stats: nextStats, page: nextPage, revision });
        return;
      }
      throw new Error('案件汇总与流水修订不一致，请重新加载。');
    };
    void read().catch(reason => {
      if (!live || controller.signal.aborted || reason.name === 'AbortError') return;
      setError(reason.message); setRefused(reason.code === 'case_waits');
    }).finally(() => { if (live && !controller.signal.aborted && !correctingPage) setLoading(false); });
    return () => { live = false; unlink(); controller.abort(); };
  }, [client, context.caseId, filters, reload, session.signal, active, revision]);
  // While the service still compares the books, the figures and the files to be checked again change by themselves. Only the
  // summary is asked for; the page is read again once its figures are others or it has settled, and not under an open
  // dialog. A page refused meanwhile is read again in the same way.
  const settling = active && (refused || waits(stats)) && !selectedFlow && !directionsOpen && !currenciesOpen && !datesOpen && !tablesOpen && !importOpen && !historyOpen;
  useEffect(() => {
    if (!settling) return;
    const controller = new AbortController();
    const unlink = linkAbortSignal(session.signal, controller);
    const watch = async () => {
      let shown = stats?.analysis_revision;
      for (let turn = 0; ; turn++) {
        await waitForNextPoll(nextLook(turn), controller.signal);
        try {
          const next = await runUnlessAborted(controller.signal, () => client.stats(controller.signal));
          if (controller.signal.aborted) return;
          if (next.case_id !== context.caseId) continue;
          shown ??= next.analysis_revision;
          if (!waits(next) || next.analysis_revision !== shown) { setReload(value => value + 1); return; }
        } catch { if (controller.signal.aborted) return; /* The next turn asks again. */ }
      }
    };
    void watch().catch(() => { /* The session or the page ended. */ });
    return () => { unlink(); controller.abort(); };
  }, [settling, stats?.analysis_revision, client, context.caseId, session.signal]);
  // The comparison of the books broke off. Once it is asked for again the summary says that it waits, and the watch above
  // goes on from there; the button ends, and the focus it held stays in its place.
  const brokeOff = stats?.certainty?.state === 'failed';
  const facts = useRef<HTMLElement>(null), unjudged = useRef<HTMLElement>(null), asking = useRef(false), againLeft = useRef(false);
  useEffect(() => {
    if (!againLeft.current || !stats || brokeOff) return;
    againLeft.current = false;
    if (document.activeElement === document.body) (unjudged.current ?? facts.current)?.focus({ preventScroll: true });
  }, [stats, brokeOff]);
  const [comparingAgain, setComparingAgain] = useState(false);
  const compareAgain = async () => {
    if (asking.current || !client.compareLedgers) return;
    const { signal } = lifetime.current;
    asking.current = true; setComparingAgain(true);
    try {
      await client.compareLedgers(signal);
      if (signal.aborted) return;
      const next = await client.stats(signal);
      if (signal.aborted || next.case_id !== context.caseId) return;
      againLeft.current = true;
      if (!waits(next)) { setReload(value => value + 1); return; }
      setLedgerRead(shown => shown && { ...shown, stats: next });
    } catch (reason) { if (!signal.aborted) setError((reason as Error).message); }
    finally { asking.current = false; if (!signal.aborted) setComparingAgain(false); }
  };
  useEffect(() => {
    if (ledger.current) ledger.current.scrollTop = 0;
  }, [filters]);
  const openOriginalImport = useCallback(async (importId: string, signal = lifetime.current.signal) => {
    const token = ++importObservation.current;
    if (signal.aborted || session.signal.aborted) return;
    setHistoryImportId(importId);
    try {
      const value = await client.imports(signal, importId);
      if (signal.aborted || session.signal.aborted || token !== importObservation.current) return;
      if (value.case_id !== context.caseId || value.items.some(item => item.case_id !== context.caseId)) throw new Error('导入记录与当前案件不一致。');
      const item = value.items.find(item => item.import_id === importId && item.surface === 'v1' && ['parsing', 'importing', 'done'].includes(item.stage));
      if (item) { setResumeSession(item); setReturnToHistory(true); setHistoryOpen(false); setImportOpen(true); }
      else { setImportOpen(false); setResumeSession(undefined); setHistoryOpen(true); }
    } catch (reason) { if (!signal.aborted && !session.signal.aborted && token === importObservation.current) { setError((reason as Error).message); setHistoryOpen(true); } }
  }, [client, context.caseId, session.signal]);
  useEffect(() => {
    const request = workspace?.openImportRequest;
    if (!request || !active || session.signal.aborted || openedRequest.current === request.sequence) return;
    openedRequest.current = request.sequence;
    const controller = new AbortController();
    const unlink = linkAbortSignal(session.signal, controller);
    let settled = false;
    // Opening the original task only reads sessions; it never restores a POST.
    void openOriginalImport(request.importId, controller.signal).then(() => { settled = true; });
    return () => { if (!settled && openedRequest.current === request.sequence) openedRequest.current = undefined; unlink(); controller.abort(); };
  }, [workspace?.openImportRequest?.sequence, active, openOriginalImport, session.signal]);
  const openHistory = () => { importObservation.current += 1; setHistoryImportId(undefined); setHistoryOpen(true); };
  const openImport = () => { importObservation.current += 1; setImportOpen(true); setResumeSession(undefined); setReturnToHistory(false); setHistoryOpen(false); };
  const closeImport = () => {
    importObservation.current += 1;
    if (returnToHistory) setHistoryOpen(true);
    setImportOpen(false); setResumeSession(undefined); setReturnToHistory(false); setReload(value => value + 1);
  };
  const search = (event: FormEvent) => {
    event.preventDefault();
    setFilters(current => compact({ account: accountDraft.trim(), kw: keywordDraft.trim(), page: 1, time_from: rangeDraft.from, time_to: rangeDraft.to,
      min_amount: rangeDraft.min.trim(), max_amount: rangeDraft.max.trim(), currency: current.currency, sort: current.sort }));
  };
  const openGraph = async () => {
    if (!actions?.openGraph || workspace?.navigationPending) return;
    const signal = lifetime.current.signal;
    if (signal.aborted || session.signal.aborted) return;
    setGraphBusy(true); setGraphError('');
    try { await actions.openGraph(signal); }
    catch (reason) { if (!signal.aborted) setGraphError((reason as Error).message); }
    finally { if (!signal.aborted) setGraphBusy(false); }
  };
  const totals = stats?.amount_totals || [];
  // The main figures are what is certain; what a question may take away stands beside them.
  const certain = certainPart(stats?.certainty), listed = certainPart(page?.certainty);
  const sums = certain?.amount_totals ?? totals;
  const count = (value: number) => value.toLocaleString('zh-CN');
  const currencyCount = (currency: string | null) => stats?.currency_counts?.find(item => item.currency === (currency ?? ''))?.count;
  const cover = stats?.import_coverage;
  const coverage = cover ? [['未解读', cover.unresolved_records - (cover.unread_file_records ?? 0)], ['非资金', cover.non_monetary_records], ['已撤销', (cover.cancelled_records ?? 0) + (cover.reversed_records ?? 0)], ['未成功', cover.failed_records ?? 0], ['未计入', cover.excluded_flows ?? 0]]
    .filter((item): item is [string, number] => Number(item[1]) > 0).map(([label, value]) => `${label} ${count(value)}`) : [];
  const unread = unreadText(cover?.unread_files, cover?.unread_sheets);
  // What the list holds beside the payments counted, so that its number follows from theirs.
  const aside = stats?.source_ledger;
  const listedAside = ([['已匹配抵销', aside?.paired_count], ['零额', aside?.zero_count], ['资金影响未确定', aside?.unknown_effect_count]] as const)
    .map(([label, value]) => value ? ` · ${label} ${count(value)} 条` : '').join('');
  const ledgerNotes = !!page?.items.some(bookNote);
  if (page?.cnt != null) ranged.current = true;
  const appliedRange = rangeOf(filters);
  const edited = filters.account !== accountDraft.trim() || filters.kw !== keywordDraft.trim()
    || appliedRange.from !== rangeDraft.from || appliedRange.to !== rangeDraft.to || appliedRange.min !== rangeDraft.min.trim() || appliedRange.max !== rangeDraft.max.trim();
  const applied = Boolean(filters.account || filters.kw || filters.time_from || filters.time_to || filters.min_amount || filters.max_amount || filters.currency);
  const reset = () => {
    setAccountDraft(''); setKeywordDraft(''); setRangeDraft(emptyRange);
    if (applied || filters.sort) setFilters(emptyFilters);
    accountInput.current?.focus();
  };
  const read = stats ? (stats.currency_counts?.length ? stats.currency_counts.map(item => item.currency) : totals.map(item => item.currency ?? '')) : null;
  useEffect(() => { if (read && read.join('\n') !== known.join('\n')) setKnown(read); });
  // What is being filtered is always among the choices, also after its last record was withdrawn.
  const chosen = filters.currency === UNMARKED ? '' : filters.currency;
  const currencies = [...new Set([...(read ?? known), ...(chosen === undefined ? [] : [chosen])])];
  const sort = filters.sort ?? 'time_desc';
  // Amounts in two currencies do not compare, so sorting by amount in a mixed case settles on one of them.
  const sortBy = (column: 'time' | 'amount') => setFilters(current => {
    const next: FlowSort = (current.sort ?? 'time_desc') === `${column}_desc` ? `${column}_asc` : `${column}_desc`;
    // A case that totals in one currency can still hold source records in another, so the order always names one.
    const currency = column === 'amount' && !current.currency && currencies.length ? currencies[0] || UNMARKED : current.currency;
    refocus.current = column;
    return compact({ ...current, page: 1, sort: next, currency });
  });
  useEffect(() => {
    const column = refocus.current;
    if (loading || !column) return;
    refocus.current = null;
    // The table is away while it reads; the order's own heading takes the focus back unless the user moved on, in this page or out of it.
    const owner = ledger.current?.ownerDocument;
    if (owner?.hasFocus() && (!owner.activeElement || owner.activeElement === owner.body)) ledger.current?.querySelector<HTMLButtonElement>(`th[data-sort="${column}"] button`)?.focus();
  }, [loading]);
  const sorted = (column: 'time' | 'amount') => sort.startsWith(column) ? sort.endsWith('asc') ? 'ascending' : 'descending' : undefined;
  const columnsButton = workspace && !!page?.items.length && <button type="button" className="button secondary ledger-columns"
            aria-pressed={fullColumns} aria-label="显示流水号和摘要" onClick={() => setFullColumns(value => !value)}>全部列</button>;
  const totalPages = page ? Math.max(1, Math.ceil(page.total / page.page_size)) : 1;
  return <>
    <section className="main-workspace" aria-label="资金流水面板">

      {!workspace && <div className="topline"><span>案件工作区 <span className="breadcrumb">/</span> 流水核对</span><span className="local-label">本地数据</span></div>}
      <header className={workspace ? "workspace-heading workbench-bar" : "workspace-heading"}>
        <div>
          {!workspace && <p className="eyebrow">流水核对</p>}
          <h1>{context.name}</h1>
          <p className="description">{workspace ? <>案件 ID <span className="mono">{context.caseId}</span>{workspace.retained && <span className="work-retained">工作已保留</span>}</> : '核对交易明细，再进入关系图谱追踪资金流向。'}</p>
        </div>
        <div className="heading-actions">
          <button className="button secondary" onClick={openHistory} aria-haspopup="dialog">{workspace && <img className="ui-icon" src="/static/ui-icons/import-clock.svg" alt="" />}导入记录</button>
          <button className="button primary" onClick={openImport} aria-haspopup="dialog">
            {workspace ? <img className="ui-icon" src="/static/ui-icons/upload.svg" alt="" /> : <span aria-hidden="true">＋</span>} 导入流水
          </button>
          <button className="button secondary" disabled={!actions?.openGraph || graphBusy || workspace?.navigationPending} onClick={() => void openGraph()}>
            {workspace ? '进入画图' : '打开 G6 图谱'} {workspace ? <img className="ui-icon" src="/static/ui-icons/chevron-right.svg" alt="" /> : <span aria-hidden="true">↗</span>}
          </button>
          {workspace?.caseActions}
        </div>
      </header>
      {!actions?.openGraph && <p className="muted">宿主未提供图谱导航能力。</p>}
      {error && <div role="alert" className="error-banner">{error}<button onClick={() => setReload(value => value + 1)}>重新加载</button></div>}
      {graphError && <div role="alert" className="error-banner">{graphError}</div>}
      <section ref={facts} tabIndex={-1} className="case-facts" aria-label="案件汇总" title={stats?.flows === null ? '显示来源观察数量；同笔关系尚未确定，事件笔数和累计金额未确定。' : '当前有效交易，已确认同笔只计一次，两侧账本同一笔也只计一次；来源行和各自余额见来源追溯。'}>
        <div><span>{stats?.flows === null ? '来源观察' : '有效交易笔数'}</span><strong>{stats ? stats.flows == null ? stats.funds ? `${count(stats.funds.observation_count)} 条` : '—' : `${count(certain?.cnt ?? stats.flows)} 笔` : '—'}</strong>
          {stats?.flows != null && <OpenPart certainty={stats.certainty} amounts={false} />}
          {stats?.flows != null && stats.funds && <small>来源记录 {count(stats.funds.observation_count)} 条{stats.funds.confirmed_event_count ? ` · 同笔 ${count(stats.funds.confirmed_event_count)} 笔` : ''}{stats.funds.folded_observation_count ? ` · 对侧 ${count(stats.funds.folded_observation_count)} 条` : ''}{listedAside}</small>}</div>
        <div><span>涉及账户</span><strong>{stats ? count(stats.accounts) : '—'}</strong>
          {stats?.resolution && <small>卡账主体 {count(stats.resolution.entities)}{stats.resolution.conflicts ? ` · 冲突 ${count(stats.resolution.conflicts)}` : ''}</small>}</div>
        <div><span>导入批次</span><strong>{stats ? count(stats.batches) : '—'}</strong>
          {(unread || coverage.length > 0) && <small>{unread && <span className="files-unread">{unread}</span>}{unread && coverage.length > 0 && ' · '}{coverage.join(' · ')}</small>}</div>
        {stats?.undecided_groups && <div><span>待认定组数</span><strong className="pending-groups">{!stats.undecided_groups.length ? '0' : stats.undecided_groups.map(group => <span key={group.currency} className="currency-total">{count(group.count)} <small>{group.currency || '未标注币种'}</small></span>)}</strong>
          {!!client.rowDirections && (!!stats.undecided_rows?.length || !!stats.counted_rows || !!stats.answered_rows) && <button ref={directionsLink} type="button" className="text-button" aria-haspopup="dialog" onClick={() => setDirectionsOpen(true)}>
            收付待定{(stats.undecided_rows ?? []).map(item => ` ${item.amount == null ? '金额待定' : formatMoney(item.amount)} ${item.currency || '未标注币种'}`).join('，') || (stats.counted_rows ? '' : ' 0')}{!!stats.counted_rows && `${stats.undecided_rows?.length ? '，' : ' '}已计入 ${count(stats.counted_rows)} 条`}</button>}
          {!!client.currencyQuestions && !!stats.currency_files && <button ref={currenciesLink} type="button" className="text-button" aria-haspopup="dialog" onClick={() => setCurrenciesOpen(true)}>
            币种待定 {count(stats.currency_files.waiting)} 组</button>}
          {!!client.dateQuestions && !!stats.date_rows && <button ref={datesLink} type="button" className="text-button" aria-haspopup="dialog" onClick={() => setDatesOpen(true)}>
            交易日期待定 {count(stats.date_rows.waiting)} 笔</button>}
          {!!client.tableQuestions && !!stats.table_questions && <button ref={tablesLink} type="button" className="text-button" aria-haspopup="dialog" onClick={() => setTablesOpen(true)}>
            原表待定 {count(stats.table_questions.waiting)} 项</button>}</div>}
        {(!!stats?.unjudged_files || brokeOff) && <div><span>待重新核对</span><strong ref={unjudged} tabIndex={-1}>{stats?.unjudged_files ? `${count(stats.unjudged_files)} 份文件` : '未完成'}</strong>
          {brokeOff && !!client.compareLedgers && <button type="button" className="text-button" title="大案可能需要较长时间" aria-disabled={comparingAgain} onClick={() => void compareAgain()}>重新核对</button>}</div>}
        {(stats?.tmin || stats?.tmax) && <div><span>交易时间范围</span><strong className="range-fact">{displayTimeBound(stats.tmin)} – {displayTimeBound(stats.tmax)}</strong></div>}
        <div className="money-fact"><span>交易金额合计</span><strong>{!stats ? '—' : !sums.length ? (stats.flows === 0 ? '暂无交易' : '金额待定') : sums.map(total => <span key={total.currency} className="currency-total">{total.amount == null ? '金额待定' : formatMoney(total.amount)} <small>{total.currency || '未标注币种'}</small>{(certain ? 'count' in total ? total.count : null : currencyCount(total.currency)) != null && <small className="currency-count">{count((certain ? (total as { count?: number }).count : currencyCount(total.currency))!)} 笔</small>}</span>)}</strong><OpenPart certainty={stats?.certainty} /></div>
      </section>
      {!!stats?.event_summary?.conflict_entries && <p className="source-note">{stats.event_summary.conflict_entries} 条来源的同笔关联资料存在矛盾，同笔结论未确定；原行、账号、方向与金额仍保留。请在导入记录中核对原行与原值。</p>}
      <section className="transactions" aria-label="流水明细" data-columns={fullColumns ? 'all' : 'compact'}>
        <div className="table-heading">
          <h2>交易明细 <span>{page?.total.toLocaleString('zh-CN') ?? '—'}</span></h2>
          {applied && page?.cnt != null && <p className="scope-facts" aria-label="筛选范围合计"><span>{count(listed?.cnt ?? page.cnt)} 笔</span>{(listed?.amount_totals ?? page.amount_totals ?? []).map(total => <span key={total.currency ?? ''} className="currency-total">{total.amount == null ? '金额待定' : formatMoney(total.amount)} <small>{total.currency || '未标注币种'}</small></span>)}<OpenPart certainty={page.certainty} /></p>}
          {ranged.current && columnsButton}
          <form className={ranged.current ? "filters ranged" : "filters"} role="search" aria-label="筛选流水" onSubmit={search}>
            <label><span className="sr-only">账号筛选</span><input ref={accountInput} aria-label="账号筛选" placeholder="付款或收款账号" value={accountDraft} onChange={event => setAccountDraft(event.target.value)} /></label>
            <label className="keyword-filter"><span className="sr-only">摘要或流水号</span><input aria-label="摘要或流水号" placeholder="摘要或流水号" value={keywordDraft} onChange={event => setKeywordDraft(event.target.value)} /></label>
            {ranged.current && <>
              <span className="range-filter"><input type="date" aria-label="起始日期" value={rangeDraft.from} max={rangeDraft.to || undefined} onChange={event => setRangeDraft(value => ({ ...value, from: event.target.value }))} /><span aria-hidden="true">–</span><input type="date" aria-label="截止日期" value={rangeDraft.to} min={rangeDraft.from || undefined} onChange={event => setRangeDraft(value => ({ ...value, to: event.target.value }))} /></span>
              <span className="range-filter amount-range"><input aria-label="最低金额" placeholder="最低金额" inputMode="decimal" value={rangeDraft.min} onChange={event => setRangeDraft(value => ({ ...value, min: event.target.value }))} /><span aria-hidden="true">–</span><input aria-label="最高金额" placeholder="最高金额" inputMode="decimal" value={rangeDraft.max} onChange={event => setRangeDraft(value => ({ ...value, max: event.target.value }))} /></span>
              {(currencies.length > 1 || filters.currency !== undefined) && <select aria-label="币种" value={filters.currency ?? ''} onChange={event => setFilters(current => compact({ ...current, page: 1, currency: event.target.value, sort: !event.target.value && current.sort?.startsWith('amount') ? undefined : current.sort }))}>
                <option value="">全部币种</option>{currencies.map(currency => <option key={currency} value={currency || UNMARKED}>{currency || '未标注币种'}</option>)}</select>}
            </>}
            <button className="button secondary" disabled={loading}>查询</button>
            {(applied || edited || sort.startsWith('amount')) && <button type="button" className="text-button" aria-label="清除筛选" onClick={reset}>重置</button>}
          </form>
          {!ranged.current && columnsButton}
        </div>
        <div className="table-scroll" role="region" ref={ledger} tabIndex={0} aria-label="可横向滚动的流水明细" aria-busy={loading}>
          <table className={workspace ? "flow-table workbench-table" : "flow-table"}>
            <thead><tr>
              <th scope="col" data-sort="time" aria-sort={sorted('time')}>{ranged.current ? <button type="button" className="sort-heading" onClick={() => sortBy('time')}>交易时间</button> : '交易时间'}</th><th scope="col">付款户名</th><th scope="col">付款账号</th><th scope="col" className="flow-arrow" aria-label="流向" />
              <th scope="col">收款户名</th><th scope="col">收款账号</th>
              <th scope="col" className="align-right balance-heading">余额</th>
              <th scope="col" className="summary-heading">摘要</th>
              <th scope="col" className="extra-column">渠道</th><th scope="col" className="extra-column">流水号</th>
              <th scope="col" className="extra-column">付款行</th><th scope="col" className="extra-column">收款行</th>
              {ledgerNotes && <th scope="col">来源记账</th>}
              <th scope="col" className="align-right money-heading" data-sort="amount" aria-sort={sorted('amount')}>{ranged.current ? <button type="button" className="sort-heading" onClick={() => sortBy('amount')}>交易金额</button> : '交易金额'}</th><th scope="col"><span className="sr-only">操作</span></th>
            </tr></thead>
            <tbody>{page?.items.map(row => <tr key={row.id} onClick={event => {
              if ((event.target as Element).closest('button') || event.currentTarget.ownerDocument.getSelection()?.isCollapsed === false) return;
              setSelectedFlow(row);
            }}>
              <td className="mono time-cell">{displayTradeTime(row)}</td>
              <td className="party-cell" title={row.payer_name}>{row.payer_name || '未标注户名'}</td>
              <td className="mono account-cell" title={row.payer_display_account || row.payer_account}>{row.payer_display_account || row.payer_account}</td>
              <td className="flow-arrow">{row.source_ledger?.direction === 'unknown' ? <span aria-label="方向未提供">—</span> : <span aria-label="付给">→</span>}</td>
              <td className="party-cell" title={row.payee_name}>{row.payee_name || '未标注户名'}</td>
              <td className="mono account-cell" title={row.payee_display_account || row.payee_account}>{row.payee_display_account || row.payee_account}</td>
              <td className="align-right mono balance-cell">{row.balance == null ? '' : formatMoney(row.balance)}</td>
              <td className="summary-cell"><span title={summaryOf(row)}>{summaryOf(row)}</span></td>
              <td className="extra-column">{row.channel}</td>
              <td className="mono extra-column" title={row.trade_no}>{row.trade_no}</td>
              <td className="extra-column">{row.payer_bank}</td><td className="extra-column">{row.payee_bank}</td>
              {ledgerNotes && <td className="ledger-source" title={bookNote(row)}>{bookNote(row)}</td>}
              <td className="align-right money-cell mono">{row.undecided && <span className="undecided-dot" role="img" aria-label="待认定" title="待认定" />}<span className="ledger-amount">{row.amount == null ? '—' : formatMoney(row.amount)}</span><small>{row.currency || '未标注币种'}</small></td>
              <td><button className="row-action" aria-haspopup="dialog" aria-label={'核对流水 ' + (row.trade_no || row.id)} onClick={() => setSelectedFlow(row)}>核对</button></td>
            </tr>)}</tbody>
          </table>
        {loading ? <div role="status" className="empty-state"><span className="loading-mark" />正在加载当前案件流水…</div> : page && !page.items.length ? <div className="empty-state"><span className="empty-symbol" aria-hidden="true">▤</span><h3>{applied ? '没有符合筛选条件的流水' : '当前案件还没有流水'}</h3>{!applied && <button className="button primary" onClick={openImport}>导入第一份流水</button>}</div> : null}</div>
        <footer className={workspace ? "table-footer workbench-footer" : "table-footer"}><span role="status">{edited ? '条件已改，待查询 · ' : applied ? '已筛选 · ' : ''}{page ? `${page.total ? (page.page - 1) * page.page_size + 1 : 0}–${Math.min(page.page * page.page_size, page.total)}，共 ${page.total.toLocaleString('zh-CN')} 条` : '等待加载'}</span><div><button className="page-button" aria-label="上一页" disabled={loading || filters.page <= 1} onClick={() => setFilters(value => ({ ...value, page: value.page - 1 }))}>←</button><span>第 {filters.page} / {totalPages} 页</span><button className="page-button" aria-label="下一页" disabled={loading || filters.page >= totalPages} onClick={() => setFilters(value => ({ ...value, page: value.page + 1 }))}>→</button></div></footer>
      </section>

    </section>
    {active && historyOpen && <ImportHistoryDialog key={JSON.stringify([historyImportId, revision])} target={context} client={client} scopeSignal={session.signal} importId={historyImportId} actions={actions} onShowAll={openHistory} onClose={() => { setHistoryOpen(false); setHistoryImportId(undefined); setReload(value => value + 1); }} onOpen={session => { setImportOpen(true); setResumeSession(session); setReturnToHistory(true); setHistoryOpen(false); }} />}
    {importOpen && <ImportDialog key={resumeSession?.import_id ?? 'new'} target={context} client={client} scopeSignal={session.signal} resume={resumeSession} settlementHint={workspace?.importSettlement} actions={actions} active={active} onClose={closeImport} onImported={() => setReload(value => value + 1)} onOpenImport={openOriginalImport} onOpenNewImport={openImport} />}
    {active && datesOpen && <DateQuestionsDialog client={client} scopeSignal={session.signal} onSettled={() => setReload(value => value + 1)} onClose={() => setDatesOpen(false)} />}
    {active && tablesOpen && <TableQuestionsDialog client={client} scopeSignal={session.signal} onSettled={() => setReload(value => value + 1)} onClose={() => setTablesOpen(false)} />}
    {active && currenciesOpen && <CurrencyQuestionsDialog client={client} scopeSignal={session.signal} onSettled={() => setReload(value => value + 1)} onClose={() => setCurrenciesOpen(false)} />}
    {active && directionsOpen && <RowDirectionsDialog client={client} scopeSignal={session.signal} onSettled={() => setReload(value => value + 1)} onClose={() => setDirectionsOpen(false)} />}
    {active && page && selectedFlow && <Modal title="流水核对" className="modal verification-dialog" onClose={() => setSelectedFlow(null)}>
      <FlowDetails row={selectedFlow} caseName={context.name} />
      <FlowSources key={`${selectedFlow.case_id}:${selectedFlow.id}`} caseId={selectedFlow.case_id} flowId={selectedFlow.id} client={client} scopeSignal={session.signal} actions={actions} />
      <footer className="modal-footer"><button className="button primary" onClick={() => setSelectedFlow(null)}>核对完成</button></footer>
    </Modal>}
  </>;
}

/** The summary, then what the original writes in a remark column of its own (备注：…). */
const summaryOf = (row: Flow) => [row.summary, row.source_remarks].filter(Boolean).join('；');

function FlowDetails({ row, caseName }: { row: Flow; caseName: string }) {
  const field = (label: string, value: string | null | undefined, mono = false) =>
    <div><dt>{label}</dt><dd className={mono ? 'mono' : undefined}>{value || '—'}</dd></div>;
  const balance = row.balance == null ? (row.granularity === 'confirmed_event' ? '见各来源流水' : '未提供') : formatMoney(row.balance);
  return <div className="verification-content">
    <dl className="flow-details flow-facts" aria-label="金额与时间">
      {field('交易金额', formatMoney(row.amount) + ' ' + (row.currency || '未标注币种'), true)}
      {field('交易时间', displayTradeTime(row), true)}
      {field('交易后余额', balance, row.balance != null)}
      {row.trade_time_utc ? field('UTC瞬间', displayTime(row.trade_time_utc), true) : field('时间依据', '来源未标明时区')}
      {row.trade_time_utc && field('来源偏移', row.trade_time_offset, true)}
    </dl>
    <dl className="flow-details flow-parties" aria-label="收付双方">
      {field('付款户名', row.payer_name)}
      {field('收款户名', row.payee_name)}
      {field('付款账号／卡号', row.payer_display_account || row.payer_account, true)}
      {field('收款账号／卡号', row.payee_display_account || row.payee_account, true)}
      {field('来源付款标识', row.raw_payer_account || row.payer_account, true)}
      {field('来源收款标识', row.raw_payee_account || row.payee_account, true)}
    </dl>
    <dl className="flow-details" aria-label="流水与批次">
      {bookNote(row) && <div className="ledger-context"><dt>来源记账</dt><dd>{bookNote(row)}</dd></div>}
      {field('摘要', row.summary)}
      {row.source_remarks && field('原件备注', row.source_remarks)}
      {field('渠道', row.channel)}
      {field('所属案件', caseName)}
      {field('交易流水号', row.trade_no, true)}
      {field('流水 ID', row.id, true)}
      {field('批次 ID', row.batch_id, true)}
    </dl>
  </div>;
}

/** Why a listed row is not counted on its own: the second side of a payment (worded as in static/app.js), or a source
 *  posting without a counted amount. */
function bookNote(row: Flow) {
  if (row.mirror_role === 'folded') return row.mirror_peer_id ? '对侧账本记录，与另一行为同一笔' : '与对侧账本的几笔整组对应';
  return row.same_side_role === 'folded' ? '与另一行为同一笔' : sourceLedgerText(row);
}

function sourceLedgerText(row: Flow) {
  const info = row.source_ledger;
  if (!info) return '';
  const effect = {unknown: '资金影响未确定', no_movement: '零额', paired_cancellation: '已匹配抵销'}[info.economic_effect];
  const change = info.balance_change;
  return `${info.direction === 'unknown' ? `方向未提供 · 本方 ${row.raw_self_account || info.self_account}` : `来源标注${info.source_direction}`} · 原值 ${info.signed_amount} · ${effect}；本方余额差 ${change.status === 'observed' ? change.difference : '未确定'}（客观差值）`;
}
