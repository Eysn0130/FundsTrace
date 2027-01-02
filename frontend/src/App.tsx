import { displayOperationalTime } from './lib/format';
import { certainPart, comparing, nextLook, OpenPart, type Certainty } from './lib/certainty';
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { announceResumedImports } from './features/resumed-import';
import type { Case, RereadStatus } from '../../contracts/api-v1';
import { api as defaultApi, ApiError, type FundsApi } from './lib/api';
import { AccountWorkspace } from './accounts/AccountWorkspace';
import type { AccountWorkspaceActions } from './accounts/types';
import { Modal } from './components/Modal';
import { MenuItem, MenuSeparator, MoreMenu } from './components/MoreMenu';
import { EntityPicker, type EntityPickerSearch } from './components/EntityPicker';
import { changeChannel, createHttpFundsSession, notifyChange, withdrawalOutcome, type WithdrawalCheck } from './adapters/http';
import { createBrowserFundsActions } from './standalone/browserActions';
import { FUNDS_PANEL_VERSION, FundsPanel, type FundsCaseContextV1, type FundsHostActionsV1 } from './panel';
import { waitForNextPoll } from './panel/cancellation';
import type { FundsQueryDraft } from './panel/FundsPanel';
import { createWorkspaceBridge, type PendingImport, type WorkspaceBridge, type WorkspaceContext } from './standalone/workspaceBridge';
import { createFeedbackChannel, FeedbackViewport, type FundsFeedbackPort } from './feedback/Feedback';

// Only called for a context accepted by the same-origin workspace bridge.
// A synchronous check closes the gap before the next postMessage arrives.
function panelAccess(context: Pick<WorkspaceContext, 'caseId' | 'generation'>) {
  const parent = window.parent as Window & { FundsAppNavigation?: {
    panelAccess(child: Document, caseId: string, generation: number): { canvasGeneration: number; revision?: number; writable: boolean } | null;
  } };
  return parent.FundsAppNavigation?.panelAccess?.(document, context.caseId, context.generation);
}

async function reportReread(caseId: string, request: Promise<RereadStatus>) {
  try {
    const result = await request;
    if (result.case_id !== caseId) throw new Error('升级重读状态与当前案件不一致。');
    return result;
  } finally {
    // A lost reply or a closed panel cannot prove that the POST was rolled
    // back. Ask for a read of the original case, never a second POST.
    notifyChange(caseId, 'reread');
  }
}

export function App({ api = defaultApi, actionsForCase, embedded = new URLSearchParams(window.location.search).get('embedded') === '1' && window.parent !== window }: { api?: FundsApi; actionsForCase?: (context: FundsCaseContextV1) => FundsHostActionsV1; embedded?: boolean }) {
  const [surface, setSurface] = useState<'cases'|'accounts'>(new URLSearchParams(window.location.search).get('surface') === 'accounts' ? 'accounts' : 'cases');
  const [accountRevision, setAccountRevision] = useState(0);
  const [dataRevision, setDataRevision] = useState(0);
  const withdrawals = useRef(new Map<string, Map<string, WithdrawalCheck>>());
  const [checkingWithdrawals, setCheckingWithdrawals] = useState(new Set<WithdrawalCheck>());
  const [localImports, setLocalImports] = useState<(PendingImport & { caseId: string })[]>([]);
  const [importError, setImportError] = useState<{ caseId: string; importId: string; message: string } | null>(null);
  const [checkingImport, setCheckingImport] = useState<string | null>(null);
  const notifiedImports = useRef(new Set<string>());
  const settledImports = useRef(new Set<string>());
  const [cases, setCases] = useState<Case[]>([]);
  const [caseCounts, setCaseCounts] = useState<Record<string, { count: number; certainty?: Certainty }>>({});
  const [selectedId, setSelectedId] = useState('');
  const [generation, setGeneration] = useState(0);
  const [casesLoading, setCasesLoading] = useState(true);
  const [caseSearch, setCaseSearch] = useState('');
  const [caseListOpen, setCaseListOpen] = useState(true);
  const currentCaseButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (surface === 'cases' && caseListOpen) currentCaseButton.current?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  }, [selectedId, surface, caseListOpen]);
  const [caseQuery, setCaseQuery] = useState({ text: '', id: '' });
  const caseSearchComposing = useRef(false);
  const [error, setError] = useState('');
  const [listReload, setListReload] = useState(0);
  const [creating, setCreating] = useState(false);
  const [caseInfoOpen, setCaseInfoOpen] = useState(false);
  useEffect(() => { setCaseInfoOpen(false); }, [selectedId, generation]);
  const [caseName, setCaseName] = useState('');
  const [createError, setCreateError] = useState('');
  const [createBusy, setCreateBusy] = useState(false);
  const [createdCase, setCreatedCase] = useState<Case | null>(null);
  const [uncertainCreate, setUncertainCreate] = useState<{ name: string; checked: boolean; matches: Case[] } | null>(null);
  const [hostContext, setHostContext] = useState<(WorkspaceContext & { canvasGeneration?: number }) | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [choosingCase, setChoosingCase] = useState(false);
  const operationBusy = actionBusy || choosingCase;
  const wantedCase = useRef<{ id: string } | null>(null);
  const caseChoice = useRef(0);
  const listFailure = useRef('');
  const [openImportRequest, setOpenImportRequest] = useState<{ caseId: string; generation: number; importId: string; sequence: number }>();
  const [importSettlement, setImportSettlement] = useState<{ caseId: string; generation: number; importId: string; sequence: number }>();
  const nextImportSettlement = useRef(0);
  const bridge = useRef<WorkspaceBridge | null>(null);
  const queryDrafts = useRef(new Map<string, FundsQueryDraft>());
  const pageActive = !embedded || hostContext?.active !== false;
  const [connection, setConnection] = useState<{ binding: ReturnType<typeof createHttpFundsSession>; feedback: ReturnType<typeof createFeedbackChannel>; transport: FundsApi; actionsFactory: typeof actionsForCase } | null>(null);
  const currentBinding = useRef<ReturnType<typeof createHttpFundsSession> | null>(null);
  const nextBinding = useRef(0);
  const lifetime = useRef(new AbortController());
  const selected = embedded ? hostContext ? { id: hostContext.caseId, name: hostContext.name, created_at: null } : undefined : cases.find(item => item.id === selectedId);
  useEffect(() => { setImportError(null); setCheckingImport(null); }, [selectedId, generation]);
  useEffect(() => {
    if (!embedded) return;
    const connection = createWorkspaceBridge({
      onContext: context => {
        if (currentBinding.current?.session.generation !== context.generation || currentBinding.current?.session.context.caseId !== context.caseId) currentBinding.current?.revoke();
        setHostContext({ ...context, canvasGeneration: panelAccess(context)?.canvasGeneration });
        if (context.surface) setSurface(context.surface);
        setSelectedId(context.caseId); setGeneration(context.generation); setError('');
      },
      onCasesChanged: () => setListReload(value => value + 1),
      onAccountsChanged: () => setAccountRevision(value => value + 1),
      onDataChanged: () => { setDataRevision(value => value + 1); setAccountRevision(value => value + 1); },
      onOpenImport: importId => {
        const owner = bridge.current?.context;
        if (owner) { setSurface('cases'); setOpenImportRequest(current => ({ caseId: owner.caseId, generation: owner.generation, importId, sequence: (current?.sequence ?? 0) + 1 })); }
      },
      onImportSettled: importId => {
        const owner = bridge.current?.context;
        if (!owner) return;
        settledImports.current.add(JSON.stringify([owner.caseId, owner.generation, importId]));
        setLocalImports(items => items.filter(item => item.caseId !== owner.caseId || item.importId !== importId));
        setImportError(current => current?.caseId === owner.caseId && current.importId === importId ? null : current);
        setImportSettlement({ caseId: owner.caseId, generation: owner.generation, importId, sequence: ++nextImportSettlement.current });
      },
    });
    bridge.current = connection;
    return () => { connection.dispose(); bridge.current = null; currentBinding.current?.revoke(); };
  }, [embedded]);
  const canvasGeneration = hostContext?.canvasGeneration;
  const renderedRevision = useRef<number | undefined>(undefined);
  // A fast host refresh may finish before the invalidation message arrives.
  // Only acknowledge its revision after React retires the old confirmation.
  useLayoutEffect(() => {
    renderedRevision.current = embedded ? panelAccess({ caseId: selectedId, generation })?.revision : dataRevision;
  }, [embedded, selectedId, generation, dataRevision]);
  useEffect(() => {
    if (embedded) return;
    // Keep the original operation across case switches. Only its own
    // terminal notification retires it, even with several writers.
    const receive = (data: { caseId?: string; kind?: string; withdrawal?: WithdrawalCheck }) => {
      const caseId = data?.caseId, check = data?.withdrawal;
      if (!caseId || typeof caseId !== 'string') return;
      const active = currentBinding.current?.session.context.caseId === caseId;
      if (check && typeof check.id === 'string' && check.id && typeof check.batchId === 'string' && check.batchId
          && (check.sourceId === undefined || typeof check.sourceId === 'string' && check.sourceId)) {
        const pending = withdrawals.current.get(caseId) ?? new Map<string, WithdrawalCheck>();
        const key = JSON.stringify([check.id, check.sourceId, check.batchId]);
        if (data.kind === 'withdrawal-pending') {
          if (pending.has(key)) return;
          pending.set(key, check);
          withdrawals.current.set(caseId, pending);
        } else if (data.kind === 'data' || data.kind === 'withdrawal-not-applied') {
          if (pending.delete(key) && active) {
            if (data.kind === 'withdrawal-not-applied') {
              setImportError({ caseId, importId: check.sourceId ?? check.id, message: '本次撤回未生效。请核对最新导入记录。' });
            } else setImportError(current => current?.caseId === caseId
              && (current.importId === check.id || current.importId === check.sourceId) ? null : current);
          }
          if (!pending.size) withdrawals.current.delete(caseId);
        }
      }
      if (active) {
        renderedRevision.current = undefined;
        setDataRevision(value => value + 1);
      }
    };
    const channel = typeof window.BroadcastChannel === 'function' ? new window.BroadcastChannel(changeChannel) : null;
    const local = (event: Event) => {
      event.preventDefault();
      const data = (event as CustomEvent).detail;
      receive(data);
      channel?.postMessage(data);
    };
    window.addEventListener('funds:withdrawal', local);
    if (channel) channel.onmessage = ({ data }) => receive(data);
    return () => { channel?.close(); window.removeEventListener('funds:withdrawal', local); };
  }, [embedded]);
  useEffect(() => {
    if (!selected) { setConnection(null); return; }
    const context = { caseId: selected.id, name: selected.name };
    let feedbackPort: FundsFeedbackPort | undefined;
    const importFeedback = (importId: string, status: 'running' | 'unknown' | 'success' | 'error', detail?: string, progress?: { done: number; total: number }) => feedbackPort?.task({ id: `import:${importId}`, operation: 'import', importId, status, title: status === 'success' ? '流水导入已完成' : status === 'unknown' ? '导入结果待核对' : status === 'error' ? '流水导入未完成' : '正在导入流水', detail, progress, announce: false });
    const isOwnContext = () => bridge.current?.context?.caseId === context.caseId && bridge.current.context.generation === generation;
    const ownBridge = () => {
      const owner = bridge.current;
      if (!owner || owner.context?.caseId !== context.caseId || owner.context.generation !== generation) throw new DOMException('案件工作区已切换。', 'AbortError');
      return owner;
    };
    const importSettled = (importId: string) => settledImports.current.has(JSON.stringify([context.caseId, generation, importId]));
    const forgetImport = (importId: string) => {
      setLocalImports(items => items.filter(item => item.caseId !== context.caseId || item.importId !== importId));
      setImportError(current => current?.caseId === context.caseId && current.importId === importId ? null : current);
    };
    const canWrite = () => {
      if (!embedded) return !withdrawals.current.has(context.caseId) && renderedRevision.current !== undefined;
      const access = panelAccess({ caseId: context.caseId, generation });
      return isOwnContext() && !!access?.writable && access.canvasGeneration === canvasGeneration
        && access.revision === renderedRevision.current;
    };
    const { reread, revertReread, applyReread } = api;
    let offeredRevert = false;
    // Once dispatched, a revision change belongs to its original case. A
    // closed dialog must not suppress the invalidation of other windows.
    const revisions: FundsApi = { ...api,
      reread: reread && (async (id, signal) => {
        try {
          const result = await reread(id, signal);
          if (result.case_id !== id) throw new Error('升级重读状态与当前案件不一致。');
          if (!signal?.aborted) offeredRevert = result.state === 'current' && result.revert_available;
          return result;
        } catch (error) {
          // A failed follow-up must retire a previously offered confirmation.
          // A failed initial read stays visible and never causes a retry loop.
          if (!signal?.aborted && offeredRevert) {
            offeredRevert = false;
            setDataRevision(value => value + 1);
          }
          throw error;
        }
      }),
      revertReread: revertReread && ((id, revision) => reportReread(id, revertReread(id, revision))),
      applyReread: applyReread && ((id, _signal, options) => reportReread(id, applyReread(id, undefined, options))),
    };
    const pendingJobs = new Set<string>();
    const transport: FundsApi = embedded ? { ...revisions,
      commit: async (caseId, importId, body, signal) => {
        const owner = ownBridge();
        await owner.request('import-acquire', { importId }, signal);
        if (signal?.aborted || !canWrite()) {
          if (isOwnContext()) {
            await owner.request('import-release', { importId, rejected: true });
            // Released unsent on the same canvas: the screen only went read-only, so the workflow may ask again.
            if (!signal?.aborted && panelAccess({ caseId: context.caseId, generation })?.canvasGeneration === canvasGeneration) throw Object.assign(new Error('当前案件不可编辑，请等待读取完成或重新打开。'), { code: 'case_not_editable' });
          }
          throw new DOMException('导入窗口已变化。', 'AbortError');
        }
        settledImports.current.delete(JSON.stringify([caseId, generation, importId]));
        setImportSettlement(current => current?.caseId === caseId && current.generation === generation && current.importId === importId ? undefined : current);
        importFeedback(importId, 'running', '正在提交导入，请等待原任务结果。');
        setLocalImports(items => [...items.filter(item => item.caseId !== caseId || item.importId !== importId), { caseId, importId, phase: 'pending' }]);
        try {
          if (signal?.aborted) throw new DOMException('操作已中止。', 'AbortError');
          pendingJobs.add(importId);
          return await api.commit(caseId, importId, body, signal);
        } catch (reason) {
          if (!isOwnContext() || importSettled(importId)) throw reason;
          const status = reason instanceof ApiError ? reason.status : undefined;
          if (status !== undefined && status >= 400 && status < 500) {
            pendingJobs.delete(importId);
            importFeedback(importId, 'error', '导入提交已被拒绝。');
            try { await ownBridge().request('import-release', { importId, rejected: true }); forgetImport(importId); }
            catch { if (!importSettled(importId)) setImportError({ caseId, importId, message: '提交已被拒绝，但宿主尚未核对记录；请核对原任务后再操作。' }); }
          } else {
            importFeedback(importId, 'unknown', '只查询原任务进度，确认前不会再次提交。');
            setLocalImports(items => items.map(item => item.caseId === caseId && item.importId === importId ? { ...item, phase: 'unknown' } : item));
            setImportError({ caseId, importId, message: '导入提交结果尚未确认。请核对原任务；核对只读取进度，不会重新提交。' });
          }
          throw reason;
        }
      },
      answerRowDirections: api.answerRowDirections && (async (caseId, sourceId, body, signal) => {
        const started = await api.answerRowDirections!(caseId, sourceId, body, signal);
        pendingJobs.add(started.import_id);
        return started;
      }),
      answerImport: api.answerImport && (async (caseId, sourceId, body, signal) => {
        const answered = await api.answerImport!(caseId, sourceId, body, signal);
        if (answered.started) pendingJobs.add(answered.import_id);
        return answered;
      }),
      job: async (caseId, importId, signal) => {
        const job = await api.job(caseId, importId, signal);
        if (job.case_id !== caseId || job.import_id !== importId) throw new Error('导入进度与当前案件不一致。');
        // Viewing an old receipt also requests its member journal. This is
        // not a new commit and cannot settle a lease or invalidate a peer.
        if (job.stage !== 'done' && job.stage !== 'error') pendingJobs.add(importId);
        if (!pendingJobs.has(importId) && !bridge.current?.context?.pendingImports?.some(item => item.importId === importId)) return job;
        if (job.stage === 'done' || job.stage === 'error' || !importSettled(importId)) importFeedback(importId, job.stage === 'done' ? 'success' : job.stage === 'error' ? 'error' : 'running', job.stage === 'error' ? '任务未完成，请打开原任务核对结果。' : job.stage === 'done' ? '处理结果已保存，可打开原任务查看。' : '关闭进度后任务仍继续。', job.total > 0 ? { done: job.done, total: job.total } : undefined);
        if ((job.stage === 'done' || job.stage === 'error') && !importSettled(importId)) {
          try {
            await ownBridge().request('import-release', { importId, jobId: job.import_id }, signal); forgetImport(importId);
            pendingJobs.delete(importId);
            const key = `${caseId}:${generation}:${importId}`;
            if (job.stage === 'done' && !notifiedImports.current.has(key)) {
              await ownBridge().request('data-changed', {}, signal); notifiedImports.current.add(key);
            }
          } catch (reason) { if (!signal?.aborted && isOwnContext() && !importSettled(importId)) setImportError({ caseId, importId, message: `导入结果已读取，宿主核对或刷新尚未完成。${(reason as Error).message}` }); }
        }
        return job;
      },
    } : revisions;
    const binding = createHttpFundsSession({ context, canWrite, scopeKey: `standalone:${selected.id}:${++nextBinding.current}`, generation, transport,
      withdrawalRevision: () => renderedRevision.current,
      onWithdrawn: async (result, signal) => {
        const { case_id: caseId, source_id: sourceId } = result;
        if (!embedded || !isOwnContext()) {
          if (!embedded) setImportError(current => current?.caseId === caseId && current.importId === sourceId ? null : current);
          notifyChange(caseId, 'data');
          return;
        }
        if (result.trace_withdrawn?.steps && isOwnContext()) feedbackPort?.notify({ id: `trace-withdrawn:${sourceId}`, operation: 'import',
          severity: 'info', title: `有 ${result.trace_withdrawn.steps} 条追踪的去向没有足够证明，已撤下。` });
        const again = result.import_again?.filenames;
        if (again?.length && isOwnContext()) feedbackPort?.notify({ id: `withdraw-again:${sourceId}`, operation: 'import',
          severity: 'warning', title: `${again.length === 1 ? `“${again[0]}”` : `“${again[0]}”等 ${again.length} 份文件`}曾与它一起核对，无法自动重新核对，请撤回后重新导入。` });
        try {
          await ownBridge().request('data-changed', {}, signal);
        } catch {
          notifyChange(caseId, 'data');
          if (!signal.aborted && isOwnContext()) feedbackPort?.notify({ id: `withdraw-refresh:${sourceId}`, operation: 'import',
            severity: 'warning', title: '已撤回导入，案件刷新未完成' });
        }
      },
      actions: actionsForCase ? actionsForCase(context) : embedded ? {
        ...createBrowserFundsActions(context, api),
        openGraph: signal => bridge.current?.request('open-graph', {}, signal),
        openLegacyImport: (_importId, signal) => bridge.current?.request('open-graph', {}, signal),
        ...(hostContext?.desktopSources ? { sourceCopy: (sourceId: string, action: 'open' | 'reveal', signal?: AbortSignal) => ownBridge().request('source-copy', { sourceId, action }, signal) } : {}),
      } : createBrowserFundsActions(context, api) });
    currentBinding.current = binding;
    const feedbackBinding = { caseId: context.caseId, generation };
    const feedback = createFeedbackChannel({ scope: feedbackBinding, signal: binding.session.signal, publish: embedded ? event => {
      // Late child effects must not reopen a task already settled by its host.
      if (event.kind === 'task' && event.operation === 'import' && event.importId && importSettled(event.importId)
        && event.status !== 'success' && event.status !== 'error') return false;
      return bridge.current?.publishFeedback(event, feedbackBinding) ?? false;
    } : undefined });
    feedbackPort = feedback.port;
    // The standalone workspace says once per case, as G6 does, that an import a stop interrupted was redone at start.
    if (!embedded) void announceResumedImports((signal, importId) => api.imports(context.caseId, signal, importId), context.caseId,
      binding.session.signal, line => feedback.port.notify({ id: `resumed-import:${context.caseId}`, operation: 'import',
        severity: 'success', title: line.slice(0, 150) })).catch(() => {});
    setConnection({ binding, feedback, transport: api, actionsFactory: actionsForCase });
    return () => { binding.revoke(); feedback.dispose(); };
  }, [api, selected?.id, selected?.name, generation, actionsForCase, embedded, hostContext?.desktopSources, canvasGeneration]);
  const binding = connection?.binding;
  const session = connection?.transport === api && connection.actionsFactory === actionsForCase && binding?.session.context.caseId === selectedId && binding.session.context.name === selected?.name && binding.session.generation === generation ? binding.session : null;
  useEffect(() => {
    if (lifetime.current.signal.aborted) lifetime.current = new AbortController();
    return () => lifetime.current.abort();
  }, []);
  useEffect(() => {
    if (!selectedId || embedded) return;
    const url = new URL(window.location.href); url.searchParams.set('case_id', selectedId);
    window.history.replaceState(null, '', url);
  }, [selectedId, embedded]);
  useEffect(() => {
    // A count read before this change, case switch or rebinding may no longer hold: withdraw it, then read again.
    setCaseCounts({});
    if (!cases.length || !api.caseCounts) return;
    const controller = new AbortController();
    // Counting every case can be slow: the list is drawn first, then this fills in. An older service returns no counts.
    // While the books of a case are compared nothing of it is confirmed: read again until they are.
    const read = (turn: number): Promise<void> => api.caseCounts!(controller.signal).then(async result => {
      const items: unknown = result?.items;
      if (controller.signal.aborted || !Array.isArray(items)) return;
      setCaseCounts(Object.fromEntries(items.filter(item => typeof item?.id === 'string' && Number.isSafeInteger(item.flow_count)).map(item => [item.id, { count: item.flow_count, certainty: item.certainty }])));
      if (!items.some(item => item?.flow_count > 0 && comparing(item.certainty))) return;
      await waitForNextPoll(nextLook(turn), controller.signal);
      return read(turn + 1);
    });
    read(0).catch(() => { /* The list stays as drawn. */ });
    return () => controller.abort();
  }, [api, cases, dataRevision, selectedId, generation]);
  useEffect(() => {
    const controller = new AbortController(); let active = true;
    setCasesLoading(true);
    api.cases(controller.signal).then(result => {
      if (!active) return;
      setCases(result.items);
      if (!embedded) setSelectedId(current => {
        if (result.items.some(item => item.id === current)) return current;
        const requested = new URLSearchParams(window.location.search).get('case_id');
        return result.items.find(item => item.id === requested)?.id || result.items[0]?.id || '';
      });
      // Only its own failure: a refused case choice stays readable.
      const failure = listFailure.current; listFailure.current = '';
      if (failure) setError(current => current === failure ? '' : current);
    }).catch(reason => {
      if (!active || reason.name === 'AbortError') return;
      listFailure.current = reason.message; setError(reason.message);
    }).finally(() => { if (active) setCasesLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [api, listReload, embedded]);
  const selectCase = async (id: string) => {
    // While a switch is under way the case it leads to counts as chosen; the one still shown can be chosen back.
    if (id === (wantedCase.current?.id ?? (embedded ? bridge.current?.context?.caseId : undefined) ?? selectedId)) return;
    if (embedded) {
      if (!bridge.current) throw new Error('案件工作区尚未连接，请稍后重试。');
      const wanted = wantedCase.current = { id };
      try { await bridge.current.request('select-case', { caseId: id }, lifetime.current.signal); }
      finally { if (wantedCase.current === wanted) wantedCase.current = null; }
      return;
    }
    // Revoke before React renders a new scope, not after a stale click can run.
    binding?.revoke(); setSelectedId(id); setGeneration(value => value + 1);
  };
  const create = async (event: FormEvent) => {
    event.preventDefault(); if (createBusy || uncertainCreate || !caseName.trim()) return;
    const signal = lifetime.current.signal;
    const startingContext = bridge.current?.context;
    const access = startingContext && panelAccess(startingContext);
    if (embedded && !createdCase && (!access?.writable || access.canvasGeneration !== canvasGeneration)) {
      setCreateError('当前案件不可编辑，请等待读取完成或重新打开。');
      return;
    }
    let item = createdCase;
    let acknowledged = !!createdCase;
    setCreateBusy(true); setCreateError('');
    try {
      item = item ?? await api.createCase(caseName.trim(), signal);
      if (signal.aborted) return;
      if (!item || typeof item.id !== 'string' || !item.id || typeof item.name !== 'string') throw new Error('创建响应不完整。');
      acknowledged = true;
      const confirmed = item;
      setCreatedCase(item);
      setCases(current => [...current.filter(existing => existing.id !== confirmed.id), confirmed]);
      if (embedded && (startingContext?.caseId !== bridge.current?.context?.caseId || startingContext?.generation !== bridge.current?.context?.generation)) {
        setCreateError('案件已创建；当前工作区已切换，请从案件列表打开新案件。'); return;
      }
      await selectCase(item.id);
      if (signal.aborted) return;
      setCreating(false); setCaseName(''); setCreatedCase(null);
    } catch (reason) {
      if (!signal.aborted) {
        const rejected = reason instanceof ApiError && (reason.code === 'case_name_exists' || reason.code === 'invalid_request' || /^http_4(?:00|03|04|05|13)$/.test(reason.code));
        if (!acknowledged && !rejected) {
          setUncertainCreate({ name: caseName.trim(), checked: false, matches: [] });
          setCreateError(`无法确认案件是否已创建。${(reason as Error).message} 请先核对案件列表。`);
        } else setCreateError((reason as Error).message);
      }
    }
    finally { if (!signal.aborted) setCreateBusy(false); }
  };
  const checkUncertainCreate = async () => {
    if (!uncertainCreate || createBusy) return;
    const signal = lifetime.current.signal;
    setCreateBusy(true);
    try {
      const result = await api.cases(signal);
      if (signal.aborted) return;
      setCases(result.items);
      setUncertainCreate(current => current && { ...current, checked: true, matches: result.items.filter(item => item.name === current.name) });
      setCreateError('');
    } catch (reason) { if (!signal.aborted) setCreateError(`无法核对案件列表。${(reason as Error).message}`); }
    finally { if (!signal.aborted) setCreateBusy(false); }
  };
  const openCheckedCase = async (item: Case) => {
    setCreatedCase(item); setUncertainCreate(null); setCreateBusy(true); setCreateError('');
    try { await selectCase(item.id); if (!lifetime.current.signal.aborted) { setCreating(false); setCaseName(''); setCreatedCase(null); } }
    catch (reason) { if (!lifetime.current.signal.aborted) setCreateError((reason as Error).message); }
    finally { if (!lifetime.current.signal.aborted) setCreateBusy(false); }
  };
  const runOperation = async (action: 'import' | 'export' | 'delete') => {
    if (operationBusy) return;
    setActionBusy(true); setError('');
    try {
      if (embedded && bridge.current) await bridge.current.request('case-action', { action }, lifetime.current.signal);
      else window.location.assign(`/?page=cases&case_id=${encodeURIComponent(selectedId)}&case_action=${action}`);
    } catch (reason) { if ((reason as Error).name !== 'AbortError') setError((reason as Error).message); }
    finally { if (!lifetime.current.signal.aborted) setActionBusy(false); }
  };
  const chooseCase = async (id: string) => {
    if (id === wantedCase.current?.id) return; // Already on its way.
    const choice = ++caseChoice.current, latest = () => choice === caseChoice.current;
    setChoosingCase(true); setError('');
    try { await selectCase(id); }
    catch (reason) { if (latest() && (reason as Error).name !== 'AbortError') setError((reason as Error).message); }
    finally { if (latest() && !lifetime.current.signal.aborted) setChoosingCase(false); }
  };
  const pendingImports = [...new Map([...localImports.filter(item => item.caseId === selectedId), ...(hostContext?.pendingImports ?? [])].map(item => [item.importId, item])).values()];
  const pendingWithdrawal = withdrawals.current.get(selectedId)?.values().next().value;
  const checkWithdrawal = async () => {
    if (!pendingWithdrawal || checkingWithdrawals.has(pendingWithdrawal) || !session || session.signal.aborted) return;
    setCheckingWithdrawals(checks => new Set(checks).add(pendingWithdrawal));
    const outcome = await withdrawalOutcome(api, selectedId, pendingWithdrawal).catch(() => undefined);
    setCheckingWithdrawals(checks => {
      const remaining = new Set(checks);
      remaining.delete(pendingWithdrawal);
      return remaining;
    });
    if (withdrawals.current.get(selectedId)?.values().next().value !== pendingWithdrawal) return;
    if (outcome) notifyChange(selectedId, outcome === 'withdrawn' ? 'data' : 'withdrawal-not-applied', pendingWithdrawal);
    else if (!session.signal.aborted) setImportError({ caseId: selectedId, importId: pendingWithdrawal.id, message: '撤回结果仍待核对，请稍后重新读取。' });
  };
  const checkImport = async (importId: string) => {
    if (!bridge.current || checkingImport) return;
    const owner = bridge.current, starting = owner.context;
    const current = () => starting?.caseId === owner.context?.caseId && starting?.generation === owner.context?.generation;
    setCheckingImport(importId); setImportError(current => current?.caseId === selectedId && current.importId === importId ? null : current);
    try {
      await owner.request('import-release', { importId, jobId: importId }, lifetime.current.signal);
      if (!current()) return;
      setLocalImports(items => items.filter(item => item.caseId !== selectedId || item.importId !== importId));
      await owner.request('data-changed', {}, lifetime.current.signal);
    } catch (reason) { if (current() && (reason as Error).name !== 'AbortError' && !settledImports.current.has(JSON.stringify([selectedId, starting?.generation, importId]))) setImportError({ caseId: selectedId, importId, message: (reason as Error).message }); }
    finally { if (!lifetime.current.signal.aborted) setCheckingImport(null); }
  };
  const accountActions = useMemo<AccountWorkspaceActions>(() => {
    const request: WorkspaceBridge['request'] = (action,payload,signal) => {
      if (!bridge.current) return Promise.reject(new Error('账户工作区尚未连接，请稍后重试。'));
      return bridge.current.request(action,payload,signal);
    };
    return {
      mutate: (mutation,signal) => request('account-action',{action:'mutate',mutation},signal),
      reconcile: (operationId,signal) => request('account-action',{action:'reconcile',operationId},signal),
      openMainAccounts: signal => request('account-action',{action:'main-accounts'},signal),
      importIdentity: signal => request('account-action',{action:'import-identity'},signal),
      downloadTemplate: signal => request('account-action',{action:'download-template'},signal),
      viewFlows: (account,signal) => request('account-action',{action:'view-flows',account},signal),
    };
  }, []);
  const retainedCaseIds = hostContext?.retainedCaseIds ?? [];
  const caseActions = <MoreMenu disabled={operationBusy || !pageActive || surface !== 'cases'} resetKey={`${selectedId}:${generation}`}>
    <MenuItem icon="list" opens="dialog" onSelect={() => setCaseInfoOpen(true)}>案件信息</MenuItem>
    <MenuItem icon="download" onSelect={() => void runOperation('export')}>导出案件包</MenuItem>
    <MenuSeparator />
    <MenuItem icon="trash" danger onSelect={() => void runOperation('delete')}>删除案件…</MenuItem>
  </MoreMenu>;
  const normalizeCaseQuery = (value: string) => value.normalize('NFKC').trim().toLocaleLowerCase();
  const visibleCases = cases.filter(item => caseQuery.id ? item.id === caseQuery.id : [item.name, item.id].some(value => normalizeCaseQuery(value).includes(normalizeCaseQuery(caseQuery.text))));
  const searchCaseSuggestions: EntityPickerSearch = async ({ query, offset, limit, signal }) => {
    if (signal.aborted) throw new DOMException('操作已中止。', 'AbortError');
    const q = normalizeCaseQuery(query);
    const matches = cases.filter(item => [item.name, item.id].some(value => normalizeCaseQuery(value).includes(q)));
    const items = matches.slice(offset, offset + limit).map(item => {
      const matchedNumber = normalizeCaseQuery(item.id).includes(q);
      return { key: item.id, label: item.name, number: item.id, value: item.name, detail: item.created_at || undefined,
        matchedField: matchedNumber ? 'number' as const : 'label' as const, matchedText: matchedNumber ? item.id : item.name };
    });
    const hasMore = offset + items.length < matches.length;
    return { items, hasMore, nextOffset: hasMore ? offset + items.length : undefined };
  };
  const submitCaseSearch = () => {
    if (!pageActive || surface !== 'cases' || operationBusy || caseSearchComposing.current) return;
    setCaseListOpen(true);
    setCaseQuery({ text: caseSearch, id: '' });
  };
  const caseSuggestionScope = pageActive && surface === 'cases' && !operationBusy && !casesLoading ? JSON.stringify(['cases', selectedId, generation, dataRevision, listReload, cases.length]) : null;
  return <>
    <div className="funds-trace standalone-surface" hidden={surface !== 'accounts'}>{selected ? <AccountWorkspace feedback={session ? connection?.feedback.port : undefined} active={pageActive && surface === 'accounts'} context={{caseId:selected.id,name:selected.name,generation}} cases={cases} onSelectCase={selectCase} revision={accountRevision} actions={accountActions} unresolvedOperations={hostContext?.unresolvedOperations} /> : <div role="status">正在连接案件账户工作区…</div>}</div>
    <div hidden={surface !== 'cases'} className={`funds-trace app-shell cases-workspace${embedded ? ' embedded-workspace' : ''}`}>
    <aside className="sidebar" aria-label="案件导航">
      <div className="section-heading workbench-bar">
        <h2>案件与导入</h2>
        <button className="case-list-toggle" aria-controls="case-list" aria-expanded={caseListOpen}
          aria-label={caseListOpen ? '收起案件列表' : '展开案件列表'} onClick={() => setCaseListOpen(open => !open)}>
          <img className="ui-icon" src="/static/ui-icons/chevron-down.svg" alt="" />
        </button>
        <button className="button secondary new-case-button" aria-label="新建案件" onClick={() => {
          setCreating(true);
          if (!uncertainCreate) { setCreateError(''); setCreatedCase(null); setCaseName(''); }
        }}><img className="ui-icon" src="/static/ui-icons/file-plus.svg" alt="" />新建</button>
      </div>
      <form className="case-filter-field" onSubmit={event => { event.preventDefault(); submitCaseSearch(); }}>
        <EntityPicker className="case-filter" aria-label="筛选案件" placeholder="案件名称或 ID" value={caseSearch} onValueChange={setCaseSearch}
          scope={caseSuggestionScope} search={searchCaseSuggestions} kind="case" onSelect={item => {
            setCaseListOpen(true); setCaseSearch(item.label); setCaseQuery({ text: '', id: item.key });
          }} onSubmit={submitCaseSearch} onCompositionChange={value => { caseSearchComposing.current = value; }} disabled={operationBusy || !pageActive} />
        {(caseSearch || caseQuery.text || caseQuery.id) && <button type="button" className="case-filter-clear" aria-label="清除案件筛选"
          disabled={operationBusy || !pageActive} onClick={event => {
            event.currentTarget.form?.querySelector('input')?.focus();
            setCaseSearch(''); setCaseQuery({ text: '', id: '' }); setCaseListOpen(true);
          }}><img className="ui-icon" src="/static/ui-icons/x.svg" alt="" /></button>}
        <button type="submit" className="case-filter-submit" aria-label="查询案件" disabled={operationBusy || !pageActive}><img className="ui-icon" src="/static/ui-icons/search.svg" alt="" /></button>
      </form>
      <div className="case-list" id="case-list" aria-label="案件列表" data-expanded={caseListOpen}>
        {/* A list read again stays in place: a click meanwhile must still find its case. */}
        {casesLoading && !cases.length ? <p className="sidebar-hint">正在加载案件…</p> : visibleCases.map(item =>
          <button key={item.id} className={selectedId === item.id ? 'case-item selected' : 'case-item'}
            ref={selectedId === item.id ? currentCaseButton : undefined} aria-label={item.name} aria-pressed={selectedId === item.id}
            disabled={actionBusy} onClick={() => void chooseCase(item.id)}>
            <img className="case-glyph ui-icon" src="/static/ui-icons/folder.svg" alt="" />
            <span className="case-label"><span title={item.name}>{item.name}</span><small>ID {item.id}
              {selectedId === item.id ? ' · 当前案件' : retainedCaseIds.includes(item.id) ? ' · 工作已保留' : ''}
            </small></span>
            {caseCounts[item.id] != null && <span className="case-count">{(certainPart(caseCounts[item.id].certainty)?.cnt ?? caseCounts[item.id].count).toLocaleString('zh-CN')} 笔{caseCounts[item.id].count > 0 && <OpenPart certainty={caseCounts[item.id].certainty} amounts={false} />}</span>}
          </button>)}
        {!casesLoading && !cases.length && <p className="sidebar-hint">新建案件或导入案件包后开始核对。</p>}
        {!casesLoading && !!cases.length && !visibleCases.length && <p className="sidebar-hint">没有匹配的案件。</p>}
      </div>
      <div className="sidebar-footer">
        <p role="status">{visibleCases.length === cases.length ? '共 ' + cases.length + ' 个案件' : '匹配 ' + visibleCases.length + ' / ' + cases.length + ' 个案件'}</p>
        <button className="button secondary" disabled={operationBusy || (embedded && !hostContext)} onClick={() => void runOperation('import')}>
          <img className="ui-icon" src="/static/ui-icons/upload.svg" alt="" />导入案件包
        </button>
      </div>
    </aside>
    <main className="standalone-main">
      {error && <div role="alert" className="error-banner">{error}<button onClick={() => { setError(''); setListReload(value => value + 1); }}>重新加载案件</button></div>}
      {pendingWithdrawal && <section className="warning-banner" aria-label="待核对撤回">
        <p role="status">本案撤回结果尚未确认，核对期间只可查看。</p>
        <button type="button" disabled={checkingWithdrawals.has(pendingWithdrawal)} onClick={() => void checkWithdrawal()}>核对撤回结果</button>
      </section>}
      {pendingImports.length > 0 && <section aria-label="待核对导入" className="warning-banner"><p>本案导入尚未结束或提交结果未确认；请核对原任务后继续写入。</p>{pendingImports.map(item => <button key={item.importId} disabled={!!checkingImport} onClick={() => void checkImport(item.importId)}>{checkingImport === item.importId ? '正在核对…' : '核对导入结果'} · {item.importId}</button>)}</section>}
      {importError?.caseId === selectedId && <p role="alert" className="warning-banner">{importError.message}</p>}
      <FundsPanel feedback={session ? connection?.feedback.port : undefined} active={pageActive && surface === 'cases'} revision={dataRevision} host={{ version: FUNDS_PANEL_VERSION, session }} workspace={{ importSettlement: importSettlement?.caseId === selectedId && importSettlement.generation === generation ? importSettlement : undefined, openImportRequest: openImportRequest?.caseId === selectedId && openImportRequest.generation === generation ? openImportRequest : undefined, initialDraft: queryDrafts.current.get(selectedId), onDraftChange: draft => { if (selectedId) queryDrafts.current.set(selectedId, draft); }, caseActions, retained: retainedCaseIds.includes(selectedId), navigationPending: hostContext?.navigationPending ?? false }} />
    </main>
    {pageActive && surface === 'cases' && caseInfoOpen && selected && <Modal title="案件信息" onClose={() => setCaseInfoOpen(false)}><dl className="case-info"><dt>案件名称</dt><dd>{selected.name}</dd><dt>案件 ID</dt><dd className="mono">{selected.id}</dd><dt>创建时间</dt><dd>{displayOperationalTime(cases.find(item => item.id === selected.id)?.created_at ?? null).replace('—', '未提供')}</dd></dl><p className="case-info-note">本案件的流水、账户资料和画布独立保存。当前会话内保留的编辑现场，请在退出前保存画布。</p><footer className="modal-footer"><button className="button secondary" onClick={() => setCaseInfoOpen(false)}>关闭</button></footer></Modal>}
    {pageActive && surface === 'cases' && creating && <Modal title="新建案件" busy={createBusy} onClose={() => setCreating(false)}><form onSubmit={event => void create(event)} className="create-case-form"><label>案件名称<input data-initial-focus aria-label="案件名称" maxLength={200} disabled={!!createdCase || !!uncertainCreate} value={caseName} onChange={event => setCaseName(event.target.value)} placeholder="输入便于识别的案件名称" /></label>{uncertainCreate && <section className="uncertain-create" aria-label="核对新建案件结果"><p>创建结果尚未确认，请核对“{uncertainCreate.name}”。本次核对只读取案件列表。</p>{uncertainCreate.checked && (uncertainCreate.matches.length ? <><p>找到同名案件，请核对后选择打开：</p>{uncertainCreate.matches.map(item => <button key={item.id} type="button" className="button secondary" disabled={createBusy} onClick={() => void openCheckedCase(item)}>打开 {item.name} · ID {item.id}</button>)}</> : <p>当前列表未找到同名案件。可稍后再次核对，或确认后返回填写。</p>)}</section>}{createdCase && <p className="created-case-note">案件已创建，正在打开工作区。打开失败时可重试，或稍后从案件列表继续。</p>}{createError && <p role="alert" className="error-banner">{createError}</p>}<footer className="modal-footer"><button type="button" className="button secondary" disabled={createBusy} onClick={() => setCreating(false)}>取消</button>{uncertainCreate ? <><button type="button" className="button primary" disabled={createBusy} onClick={() => void checkUncertainCreate()}>{createBusy ? '正在核对…' : '核对案件列表'}</button>{uncertainCreate.checked && !uncertainCreate.matches.length && <button type="button" className="button secondary" disabled={createBusy} onClick={() => { setUncertainCreate(null); setCreateError(''); setCaseName(''); }}>已核对，重新填写</button>}</> : <button className="button primary" disabled={createBusy || !caseName.trim()}>{createBusy ? createdCase ? '正在打开…' : '正在创建…' : createdCase ? '打开已创建案件' : '创建案件'}</button>}</footer></form></Modal>}
  </div>{!embedded && session && connection && <FeedbackViewport store={connection.feedback.store} />}</>;
}
