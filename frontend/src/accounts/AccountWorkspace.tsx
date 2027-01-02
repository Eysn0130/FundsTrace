import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { Modal } from '../components/Modal';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { EntityPicker, type EntityPickerItem, type EntityPickerSearch } from '../components/EntityPicker';
import { displayTime, displayTimeBound, formatMoney } from '../lib/format';
import { certainPart, comparing, nextLook, OpenPart, type Certainty } from '../lib/certainty';
import { waitForNextPoll } from '../panel/cancellation';
import { accountRegistryApi, isAccountPage, isAccountProfile, isAccountSuggestions } from './api';
import { orderOf } from './types';
import type { AccountContext, AccountOrder, AccountMutation, AccountPage, AccountProfile, AccountRegistryApi, AccountSource, AccountWorkspaceActions, CurrencyTotal, PhotoCrop, UnresolvedAccountOperation } from './types';
import './styles.css';
import { FeedbackBoundary, useFeedback, type FundsFeedbackPort } from '../feedback/Feedback';

export type AccountWorkspaceProps = {
  context: AccountContext;
  cases: ReadonlyArray<{ id: string; name: string }>;
  onSelectCase(id: string): Promise<void>;
  revision: number;
  actions: AccountWorkspaceActions;
  unresolvedOperations?: ReadonlyArray<UnresolvedAccountOperation>;
  active?: boolean;
  api?: AccountRegistryApi;
  feedback?: FundsFeedbackPort;
};
type Drafts = Map<string, string>;
type OperationError = Error & { code?: string; operationId?: string };
type CropPreview = { file: File | null; url: string; objectUrl: boolean; crop: PhotoCrop; ready: boolean; ratio: number; error: string };
const icon = (name: string) => <img className="aw-icon" src={`/static/ui-icons/${name}.svg`} alt="" />;
const normalizedIdentity = (value: string) => value.replace(/\s/g, '').toUpperCase();
const identityValid = (value: string) => /^(?:\d{15}|\d{17}[\dX])$/.test(value);
const draftKey = (caseId: string, account: string) => JSON.stringify([caseId, account]);
const operationLabel = (kind: AccountMutation['kind']) => ({ 'identity-set': '身份证号', 'photo-set': '照片上传', 'photo-clear': '照片移除', 'photo-crop': '照片裁剪', 'main-set': '主账号标记' })[kind];

export function AccountWorkspace(props: AccountWorkspaceProps) {
  // Only user input is retained here, never fetched profiles, transactions or photos.
  const drafts = useRef<Drafts>(new Map());
  const [feedbackSignal, setFeedbackSignal] = useState(() => new AbortController().signal);
  useEffect(() => {
    const controller = new AbortController(); setFeedbackSignal(controller.signal);
    return () => controller.abort();
  }, [props.context.caseId, props.context.generation]);
  return <div className="funds-trace account-workspace"><FeedbackBoundary port={props.feedback} scope={props.context} signal={feedbackSignal}><BoundAccountWorkspace key={JSON.stringify([props.context.caseId, props.context.generation])} {...props} drafts={drafts.current} /></FeedbackBoundary></div>;
}

function BoundAccountWorkspace({ context, cases, onSelectCase, revision, actions, unresolvedOperations = [], active = true, api = accountRegistryApi, drafts }: AccountWorkspaceProps & { drafts: Drafts }) {
  const feedback = useFeedback();
  const [source, setSource] = useState<AccountSource>('flows');
  const sourceId = useId();
  const sourceTabs = useRef<Partial<Record<AccountSource, HTMLButtonElement | null>>>({});
  const [searchDraft, setSearchDraft] = useState('');
  const [exactAccount, setExactAccount] = useState('');
  const composingSearch = useRef(false);
  const [query, setQuery] = useState<{ q: string; page: number; accountExact?: boolean } & AccountOrder>({ q: '', page: 1 });
  const [knownCurrencies, setKnownCurrencies] = useState<readonly string[]>([]);
  const [orderError, setOrderError] = useState('');
  const refocus = useRef<AccountOrder['sort'] | null>(null);
  // A withdrawn batch can take a currency with it.
  useEffect(() => setKnownCurrencies([]), [revision]);
  const [pageData, setPageData] = useState<{ response: AccountPage; q: string; accountExact?: boolean; revision: number } | null>(null);
  const drawn = useRef(pageData); drawn.current = pageData;
  const page = pageData?.response.case_id === context.caseId && pageData.response.source === source && pageData.response.page === query.page && pageData.q === query.q && pageData.accountExact === query.accountExact && pageData.revision === revision ? pageData.response : null;
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState('');
  const [selectedAccount, setSelectedAccount] = useState('');
  const [showDetails, setShowDetails] = useState(false);
  const listViewport = useRef<HTMLDivElement>(null);
  const profileViewport = useRef<HTMLElement>(null);
  const backToList = useRef<HTMLButtonElement>(null);
  const returnToRow = useRef(false);
  const [profileValue, setProfile] = useState<AccountProfile | null>(null);
  // A pending or rejected search must never leave the previous row editable.
  const currentRow = page?.items.find(item => item.account === selectedAccount);
  const profile = currentRow && profileValue?.case_id === context.caseId && profileValue.account === selectedAccount ? profileValue : null;
  const [profileLoading, setProfileLoading] = useState(false);
  const [profileError, setProfileError] = useState('');
  const [identity, setIdentity] = useState('');
  const [draftVersion, setDraftVersion] = useState(0);
  const [reload, setReload] = useState(0);
  const [statusValue, setStatusValue] = useState<{ account: string; text: string } | null>(null);
  const [actionErrorValue, setActionErrorValue] = useState<{ account: string; text: string } | null>(null);
  const status = statusValue?.account === selectedAccount ? statusValue.text : '';
  const actionError = actionErrorValue?.account === selectedAccount ? actionErrorValue.text : '';
  const setStatus = (text: string) => setStatusValue(text ? { account: selectedAccount, text } : null);
  // Completed actions use the window's short notice, as on the canvas; failures and unknown results stay in place.
  const done = (title: string) => feedback.notify({ severity: 'success', title, operation: 'account' });
  const setActionError = (text: string) => setActionErrorValue(text ? { account: selectedAccount, text } : null);
  const [busy, setBusy] = useState('');
  const [localUnknown, setLocalUnknown] = useState<UnresolvedAccountOperation[]>([]);
  const [unknownError, setUnknownError] = useState('');
  const [clearIdentity, setClearIdentity] = useState(false);
  const [clearPhoto, setClearPhoto] = useState(false);
  const [discardCaseDrafts, setDiscardCaseDrafts] = useState(false);
  const [cropPreview, setCropPreview] = useState<CropPreview | null>(null);
  const busyMessage = busy.startsWith('reconcile:') ? '正在核对写入结果…' : ({
    'identity-set': clearIdentity ? '正在清除身份证号…' : '正在保存身份证号…', 'photo-set': '正在上传账户照片…', 'photo-clear': '正在移除账户照片…', 'photo-crop': '正在保存照片裁剪…', 'main-set': '正在更新主账号标记…',
    'select-case': '正在切换案件…', 'import-identity': '正在打开身份证对照表导入…', 'download-template': '正在下载身份证对照表模板…', 'main-accounts': '正在打开主账号管理…', 'view-flows': '正在打开账户流水…',
  } as Record<string, string>)[busy];
  const lifetime = useAbortLifetime('case');
  const selection = useAbortLifetime(selectedAccount);
  const lastProfileRevision = useRef<number | null>(null);
  const unknown = [...new Map([...localUnknown, ...unresolvedOperations].map(operation => [operation.operationId, operation])).values()];
  const writeBlocked = !active || !!busy || unknown.length > 0;
  const key = draftKey(context.caseId, selectedAccount);
  const dirty = !!profile && normalizedIdentity(identity) !== (profile.id_no || '');
  const caseDraftKeys = [...drafts.keys()].filter(value => JSON.parse(value)[0] === context.caseId);
  const caseHasDrafts = caseDraftKeys.length > 0;
  void draftVersion; // Input changes also update draft indicators on the account list.

  useEffect(() => () => { if (cropPreview?.objectUrl) URL.revokeObjectURL(cropPreview.url); }, [cropPreview?.url, cropPreview?.objectUrl]);
  useEffect(() => {
    if (!active) { setCropPreview(null); setClearIdentity(false); setClearPhoto(false); setDiscardCaseDrafts(false); }
  }, [active]);
  useEffect(() => { setStatus(''); setActionError(''); }, [selectedAccount]);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController(); let current = true; let correctingPage = false; let waiting = false;
    // The same page of the same data read again in another order: its rows stay as drawn, whole, until the new ones have
    // their counts and totals too, so those columns neither empty nor sit beside rows they do not belong to.
    // Rows read before the data changed are withdrawn at once: their numbers may no longer be true.
    const held = drawn.current;
    const keep = !!held && held.response.case_id === context.caseId && held.response.source === source && held.response.page === query.page
      && held.q === query.q && held.accountExact === query.accountExact && held.revision === revision && held.response.items.some(item => item.cnt !== undefined) && !!api.activity;
    setListLoading(true); setListError('');
    if (!keep) setPageData(null);
    api.list(context.caseId, { source, ...query, pageSize: 30 }, controller.signal).then(result => {
      if (!current || controller.signal.aborted) return;
      if (!isAccountPage(result) || result.case_id !== context.caseId || result.source !== source || result.page !== query.page || (query.accountExact && (result.total > 1 || result.items.some(item => item.account !== query.q)))) throw new Error('账户列表与当前案件不一致或响应不完整，请重新加载。');
      const lastPage = Math.max(1, Math.ceil(result.total / result.page_size));
      if (result.page > lastPage) {
        correctingPage = true;
        setQuery(current => current.q === query.q && current.page === query.page ? { ...current, page: lastPage } : current);
        return;
      }
      const plain = { response: result, q: query.q, accountExact: query.accountExact, revision };
      const wait = keep && source === 'flows' && result.items.length > 0;
      // The selection follows the rows on screen: it moves with them, not ahead of them.
      const select = () => setSelectedAccount(current => result.items.some(item => item.account === current) ? current : result.items[0]?.account || '');
      if (!wait) { setPageData(plain); select(); } else waiting = true;
      // Counts and totals cost a second read on a large case: a first list is drawn at once. An older service returns the same rows.
      if (source === 'flows' && result.items.length) void api.activity?.(context.caseId, { source, ...query, pageSize: 30 }, controller.signal).then(detailed => {
        if (!current || controller.signal.aborted) return;
        if (!isAccountPage(detailed) || detailed.case_id !== context.caseId || detailed.total !== result.total
          || detailed.items.length !== result.items.length || detailed.items.some((item, index) => item.account !== result.items[index].account || item.cnt === undefined)) { if (wait) { setPageData(plain); select(); setListLoading(false); } return; }
        setPageData({ response: detailed, q: query.q, accountExact: query.accountExact, revision });
        if (wait) { select(); setListLoading(false); }
      }).catch(() => { if (wait && current && !controller.signal.aborted) { setPageData(plain); select(); setListLoading(false); } /* Otherwise the list stays as drawn. */ });
    }).catch(error => {
      if (!current || controller.signal.aborted) return;
      // An order the service cannot give, such as amounts across currencies it did not list here, falls back to the default list.
      if (query.sort?.endsWith('amount')) { setOrderError(error.message); setQuery(({ sort: _sort, order: _order, currency: _currency, ...rest }) => rest); }
      else { setPageData(null); setListError(error.message); }
    })
      .finally(() => { if (current && !controller.signal.aborted && !correctingPage && !waiting) setListLoading(false); });
    return () => { current = false; controller.abort(); };
  }, [api, context.caseId, source, query, revision, reload, active]);

  useEffect(() => {
    if (!active) return;
    setProfile(null); setProfileError(''); setProfileLoading(!!selectedAccount); setClearIdentity(false); setClearPhoto(false); setCropPreview(null);
    if (!selectedAccount) return;
    const controller = new AbortController(); let current = true;
    api.profile(context.caseId, selectedAccount, controller.signal).then(result => {
      if (!current || controller.signal.aborted || selection.signal.aborted) return;
      if (!isAccountProfile(result) || result.case_id !== context.caseId || result.account !== selectedAccount) throw new Error('账户资料与当前案件或账号不一致或响应不完整，请重新加载。');
      setProfile(result);
      const input = drafts.get(key);
      setIdentity(input ?? result.id_no ?? '');
      if (input !== undefined && normalizedIdentity(input) === (result.id_no || '')) drafts.delete(key);
      if (input !== undefined && lastProfileRevision.current !== null && lastProfileRevision.current !== revision) setStatus('资料已更新，未提交的身份证号已保留；请核对后保存或放弃修改。');
      lastProfileRevision.current = revision;
    }).catch(error => { if (current && !controller.signal.aborted && !selection.signal.aborted) setProfileError(reload > 0 ? `资料刷新失败：${error.message}` : error.message); })
      .finally(() => { if (current && !controller.signal.aborted && !selection.signal.aborted) setProfileLoading(false); });
    return () => { current = false; controller.abort(); };
  }, [api, context.caseId, selectedAccount, selection, revision, reload, key, drafts, active]);
  // Nothing is confirmed while the books are compared. The list and the account are read again once they are, not under
  // an action or an open dialog.
  const compares = active && source === 'flows' && !busy && !cropPreview && !clearIdentity && !clearPhoto && !discardCaseDrafts
    && (comparing(profile?.certainty) || !!page?.items.some(item => comparing(item.certainty)));
  useEffect(() => {
    if (!compares || !api.activity) return;
    const controller = new AbortController();
    const watch = async () => {
      for (let turn = 0; ; turn++) {
        await waitForNextPoll(nextLook(turn), controller.signal);
        try {
          const next = await api.activity!(context.caseId, { source, ...query, pageSize: 30 }, controller.signal);
          if (controller.signal.aborted) return;
          if (!next.items.some(item => comparing(item.certainty))) { setReload(value => value + 1); return; }
        } catch { if (controller.signal.aborted) return; /* The next turn asks again. */ }
      }
    };
    void watch().catch(() => { /* The page or the case was left. */ });
    return () => controller.abort();
  }, [compares, api, context.caseId, source, query]);

  useLayoutEffect(() => {
    if (listViewport.current) listViewport.current.scrollTop = 0;
    setShowDetails(false);
  }, [query, source]);
  useLayoutEffect(() => {
    if (profileViewport.current) profileViewport.current.scrollTop = 0;
  }, [selectedAccount]);
  useLayoutEffect(() => {
    if (showDetails && backToList.current?.getClientRects().length) {
      if (profileViewport.current) profileViewport.current.scrollTop = 0;
      backToList.current.focus({ preventScroll: true });
    }
    if (!showDetails && returnToRow.current) {
      returnToRow.current = false;
      const row = listViewport.current?.querySelector<HTMLButtonElement>('button[aria-pressed="true"]');
      (row ?? sourceTabs.current[source])?.focus({ preventScroll: true });
      row?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    }
  }, [selectedAccount, showDetails, source]);
  function openDetails(account: string) {
    if (busy || !active) return;
    setSelectedAccount(account); setShowDetails(true);
  }
  function closeDetails() {
    returnToRow.current = true;
    setShowDetails(false);
  }

  function changeIdentity(value: string) {
    setIdentity(value); setStatus('');
    if (normalizedIdentity(value) === (profile?.id_no || '')) drafts.delete(key); else drafts.set(key, value);
    setDraftVersion(value => value + 1);
  }
  function abandonIdentity() { drafts.delete(key); setIdentity(profile?.id_no || ''); setDraftVersion(value => value + 1); setStatus(''); }
  function abandonCaseDrafts() {
    if (writeBlocked) return;
    for (const draft of caseDraftKeys) drafts.delete(draft);
    setIdentity(profile?.id_no || ''); setDraftVersion(value => value + 1); setDiscardCaseDrafts(false);
    done(`已放弃 ${caseDraftKeys.length} 个账户的未提交修改`);
  }
  async function mutate(payload: AccountMutation): Promise<'saved' | 'unknown' | 'failed'> {
    if (writeBlocked || !profile || payload.account !== selectedAccount || selection.signal.aborted) return 'failed';
    const signal = selection.signal;
    setBusy(payload.kind); setActionError(''); setStatus('');
    try {
      await actions.mutate(payload, signal);
      if (signal.aborted || lifetime.signal.aborted) return 'failed';
      if (payload.kind === 'identity-set') { drafts.delete(key); setIdentity(payload.idNo); setDraftVersion(value => value + 1); }
      done(`${operationLabel(payload.kind)}已更新`); setReload(value => value + 1);
      return 'saved';
    } catch (reason) {
      if (signal.aborted || lifetime.signal.aborted) return 'failed';
      const error = reason as OperationError;
      if (error.code === 'write-unknown' && error.operationId) {
        setLocalUnknown(current => [...current.filter(item => item.operationId !== error.operationId), { operationId: error.operationId!, account: payload.account, kind: payload.kind }]);
        feedback.task({ id: `account-operation:${error.operationId}`, operation: 'account', status: 'unknown', title: '账户资料写入结果待核对', detail: '请核对状态，核对前不能重复提交。', announce: false });
        setActionError(''); return 'unknown';
      }
      setActionError(error.message || '操作失败，请重试。'); return 'failed';
    } finally { if (!lifetime.signal.aborted) setBusy(''); }
  }
  async function reconcile(operation: UnresolvedAccountOperation) {
    if (!active || busy || lifetime.signal.aborted) return;
    setBusy(`reconcile:${operation.operationId}`); setActionError(''); setUnknownError('');
    try {
      await actions.reconcile(operation.operationId, lifetime.signal);
      if (lifetime.signal.aborted) return;
      setLocalUnknown(current => current.filter(item => item.operationId !== operation.operationId));
      feedback.task({ id: `account-operation:${operation.operationId}`, operation: 'account', status: 'success', title: '账户资料写入结果已核对' });
      setReload(value => value + 1);
    } catch (reason) {
      if (lifetime.signal.aborted) return;
      const error = reason as OperationError;
      if (error.code === 'write-mismatch' || error.code === 'write-not-applied') {
        feedback.task({ id: `account-operation:${operation.operationId}`, operation: 'account', status: 'warning', title: '账户资料尚未达到请求状态', detail: '请检查最新资料后重新确认操作。', announce: false });
        setLocalUnknown(current => current.filter(item => item.operationId !== operation.operationId));
        setActionError('已核对：资料尚未达到请求状态。请检查最新资料后重新确认操作。'); setReload(value => value + 1);
      } else setUnknownError(error.message || '仍无法确认写入结果，请稍后再次核对。');
    } finally { if (!lifetime.signal.aborted) setBusy(''); }
  }
  async function hostAction(name: string, action: (signal: AbortSignal) => void | Promise<void>, readOnly = false) {
    if (!active || busy || (!readOnly && unknown.length > 0) || lifetime.signal.aborted) return;
    setBusy(name); setActionError('');
    try { await action(lifetime.signal); if (!lifetime.signal.aborted) setReload(value => value + 1); }
    catch (error) { if (!lifetime.signal.aborted && (error as Error).name !== 'AbortError') setActionError((error as Error).message); }
    finally { if (!lifetime.signal.aborted) setBusy(''); }
  }
  async function copyAccount() {
    if (!profile || lifetime.signal.aborted) return;
    const account = profile.display_account || profile.account;
    try {
      await navigator.clipboard.writeText(account);
      if (!lifetime.signal.aborted && !selection.signal.aborted) done('账号已复制');
    } catch {
      if (!lifetime.signal.aborted && !selection.signal.aborted) setActionError('无法访问剪贴板，请选择完整账号后手动复制。');
    }
  }
  function submitSearch() {
    if (!active || busy || composingSearch.current) return;
    setQuery(current => ({ q: exactAccount || searchDraft.trim(), page: 1, ...(exactAccount ? { accountExact: true } : {}), ...orderOf(current) }));
  }
  function search(event: FormEvent) { event.preventDefault(); submitSearch(); }
  function changeSearch(value: string) { setSearchDraft(value); setExactAccount(''); }
  function selectSuggestion(item: EntityPickerItem) {
    if (!active || busy || !item.account) return;
    setSearchDraft(item.value); setExactAccount(item.account);
  }
  const suggestionScope = active && !busy && api.suggestions ? JSON.stringify([context.caseId, context.generation, source, revision, reload]) : null;
  const searchSuggestions: EntityPickerSearch = async ({ query: q, offset, limit, signal }) => {
    if (!api.suggestions) throw new Error('当前账户数据源不支持候选读取。');
    const page = await api.suggestions(context.caseId, { source, q, offset, limit }, signal);
    if (!isAccountSuggestions(page) || page.case_id !== context.caseId || page.source !== source || page.query !== q.normalize('NFKC').trim() || page.items.length > limit
      || (page.has_more ? page.items.length !== limit || page.next_offset !== offset + page.items.length : page.next_offset !== null)) throw new Error('账户候选响应不完整或查询范围不一致，请重新输入。');
    return { items: page.items.map(item => ({ key: item.account, label: item.name || item.display_account || item.account, value: item.display_account || item.account, account: item.account, displayAccount: item.display_account, idNo: item.id_no || undefined,
      matchedField: item.matched_field === 'id' ? 'idNo' : item.matched_field === 'name' ? 'label' : 'account', matchedText: item.matched_text })), hasMore: page.has_more, nextOffset: page.next_offset ?? undefined };
  };
  function selectSource(next: AccountSource) {
    if (busy) return;
    setSource(next); setQuery({ q: '', page: 1 }); setSearchDraft(''); setExactAccount('');
  }
  function sourceKey(event: KeyboardEvent<HTMLButtonElement>) {
    if (busy) return;
    const next = event.key === 'Home' ? 'flows' : event.key === 'End' ? 'identity'
      : ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key) ? source === 'flows' ? 'identity' : 'flows' : null;
    if (!next) return;
    event.preventDefault(); selectSource(next); sourceTabs.current[next]?.focus();
  }
  function selectFile(file?: File) {
    if (!file || writeBlocked || !profile) return;
    setActionError('');
    if (!/\.(?:jpe?g|png|webp|bmp)$/i.test(file.name) || (file.type && !/^image\/(?:jpeg|png|webp|bmp|x-ms-bmp)$/i.test(file.type))) { setActionError('请选择 JPG、JPEG、PNG、WebP 或 BMP 图片。'); return; }
    if (file.size > 8 * 1024 * 1024) { setActionError('照片不能超过 8 MB。'); return; }
    setCropPreview({ file, url: URL.createObjectURL(file), objectUrl: true, crop: { cx: 0.5, cy: 0.5, r: 0.4 }, ready: false, ratio: 1, error: '' });
  }
  function recrop() {
    if (!profile?.photo || writeBlocked) return;
    setCropPreview({ file: null, url: api.photoUrl(context.caseId, profile.account, `${profile.photo.updated_at}:${revision}:${reload}`, true), objectUrl: false,
      crop: { cx: profile.photo.crop_cx, cy: profile.photo.crop_cy, r: profile.photo.crop_r }, ready: false, ratio: 1, error: '' });
  }
  async function confirmCrop() {
    if (!cropPreview?.ready || writeBlocked) return;
    const result = await mutate(cropPreview.file ? { kind: 'photo-set', account: selectedAccount, file: cropPreview.file, crop: cropPreview.crop } : { kind: 'photo-crop', account: selectedAccount, crop: cropPreview.crop });
    if (result !== 'failed' && !selection.signal.aborted) setCropPreview(null);
  }
  const showBank = !!page?.items.some(item => item.bank || item.banks?.length);
  const showTotals = !!page?.items.some(item => item.cnt !== undefined);
  useEffect(() => {
    const column = showTotals && refocus.current;
    if (!column) return;
    refocus.current = null;
    // A first list is drawn before its counts, without these headings; the order's own heading takes the focus back unless the user moved on, in this page or out of it.
    const owner = listViewport.current?.ownerDocument;
    if (owner?.hasFocus() && (!owner.activeElement || owner.activeElement === owner.body)) listViewport.current?.querySelector<HTMLButtonElement>(`th[data-sort="${column}"] button`)?.focus();
  }, [showTotals, page]);
  const seen = [...new Set((page?.items ?? []).flatMap(item => [...item.in_totals ?? [], ...item.out_totals ?? []].map(total => total.currency ?? '')))];
  // One page shows only some of the case's currencies: every one met while this case is open stays a choice.
  useEffect(() => { if (seen.some(currency => !knownCurrencies.includes(currency))) setKnownCurrencies(current => [...new Set([...current, ...seen])]); });
  const currencies = [...new Set([...knownCurrencies, ...seen, ...(query.currency ? [query.currency === '__none__' ? '' : query.currency] : [])])];
  // Amounts in two currencies do not compare, so an amount order in a mixed list settles on one of them.
  const sortBy = (sort: NonNullable<AccountOrder['sort']>) => setQuery(current => {
    const order = current.sort === sort ? current.order === 'desc' ? 'asc' : 'desc' : sort === 'account' ? 'asc' : 'desc';
    // The service compares one currency across the whole case, whatever this page happens to show.
    const currency = sort.endsWith('amount') ? current.currency ?? (currencies.length ? currencies[0] || '__none__' : undefined) : undefined;
    setOrderError(''); refocus.current = sort;
    return { q: current.q, page: 1, ...(current.accountExact ? { accountExact: true } : {}), sort, order, ...(currency ? { currency } : {}) };
  });
  const sorted = (sort: AccountOrder['sort']) => query.sort === sort ? query.order === 'asc' ? 'ascending' : 'descending' : undefined;
  const heading = (sort: NonNullable<AccountOrder['sort']>, label: string) => showTotals
    ? <button type="button" className="aw-sort" disabled={!!busy} onClick={() => sortBy(sort)}>{label}</button> : label;
  const totalPages = page ? Math.max(1, Math.ceil(page.total / page.page_size)) : 1;
  const visibleStatus = busyMessage && (clearIdentity || clearPhoto || cropPreview) ? '' : busyMessage || status;
  const pendingSearch = (exactAccount || searchDraft.trim()) !== query.q || Boolean(exactAccount) !== Boolean(query.accountExact);
  const progress = busyMessage && <p className="aw-status" role="status" aria-busy="true">{busyMessage}</p>;

  return <>
    <header className="aw-heading workbench-bar"><h1>账户与身份</h1><label className="aw-case-picker"><span>当前案件</span><select title={context.name} aria-label="当前案件" aria-busy={busy === 'select-case'} value={context.caseId} disabled={writeBlocked} onChange={event => { void hostAction('select-case', () => onSelectCase(event.target.value)); }}>{!cases.some(item => item.id === context.caseId) && <option value={context.caseId}>{context.name}</option>}{cases.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label><div className="aw-heading-actions"><button className="aw-button primary" aria-busy={busy === 'import-identity'} disabled={writeBlocked || caseHasDrafts} onClick={() => void hostAction('import-identity', actions.importIdentity)}>{icon('upload')}导入身份证对照表</button><button className="aw-button" aria-busy={busy === 'main-accounts'} disabled={writeBlocked || caseHasDrafts} onClick={() => void hostAction('main-accounts', actions.openMainAccounts)}>{icon('settings')}主账号管理</button><button className="aw-button" aria-busy={busy === 'download-template'} disabled={!!busy} onClick={() => void hostAction('download-template', actions.downloadTemplate, true)}>{icon('download')}下载模板</button></div></header>
    {caseHasDrafts && <p className="aw-draft-note">有未保存的身份证号修改。导入对照表或管理主账号前，请保存或放弃修改。<button className="aw-text-button" disabled={writeBlocked} onClick={() => setDiscardCaseDrafts(true)}>放弃本案未提交修改</button></p>}
    {unknown.length > 0 && <div className="aw-unknown" role="alert"><strong>有 {unknown.length} 项写入结果尚未确认</strong><p>核对前暂停本案的新写入与案件切换；不会自动重放操作。</p>{unknownError && <p>{unknownError}</p>}{unknown.map(operation => <div key={operation.operationId}><span className="mono">{operation.account}</span><span>{operationLabel(operation.kind)}</span><button className="aw-button" aria-busy={busy === `reconcile:${operation.operationId}`} disabled={!!busy} onClick={() => void reconcile(operation)}>核对状态</button></div>)}</div>}
    {actionError && <p className="aw-error" role="alert">{actionError}</p>}{orderError && <p className="aw-error" role="alert">{orderError}</p>}{visibleStatus && <p className="aw-status" role="status" aria-busy={!!busy}>{visibleStatus}</p>}
    <div className="aw-columns" data-details={showDetails} data-empty={!!listError || page?.items.length === 0}>
      <section className="aw-list" aria-label="账户列表"><div className="aw-list-toolbar"><div className="aw-tabs" role="tablist" aria-label="账户来源">{([{ value: 'flows', label: '本案流水账户' }, { value: 'identity', label: '身份证对照记录' }] as const).map(tab => <button key={tab.value} ref={node => { sourceTabs.current[tab.value] = node; }} id={`${sourceId}-${tab.value}`} role="tab" aria-selected={source === tab.value} aria-controls={`${sourceId}-panel`} tabIndex={source === tab.value ? 0 : -1} disabled={!!busy} onKeyDown={sourceKey} onClick={() => selectSource(tab.value)}>{tab.label}</button>)}</div></div>
        <form className="aw-search" role="search" aria-label="筛选账户" onSubmit={search}><div className="aw-search-field"><EntityPicker aria-label="搜索户名或账号" value={searchDraft} onValueChange={changeSearch} scope={suggestionScope} search={searchSuggestions} onSelect={selectSuggestion} onSubmit={submitSearch} kind="account" onCompositionChange={value => { composingSearch.current = value; }} placeholder="户名、账号或身份证号" disabled={!!busy || !active} /><button className="aw-search-submit" aria-label="查询账户" type="submit" disabled={!!busy || !active}>{icon('search')}</button></div>{(query.q || pendingSearch) && <button type="button" className="aw-text-button" disabled={!!busy} onClick={event => {
          event.currentTarget.form?.querySelector('input')?.focus();
          setSearchDraft(''); setExactAccount('');
          if (query.q) setQuery(current => ({ q: '', page: 1, ...orderOf(current) }));
        }}>重置</button>}{query.sort?.endsWith('amount') && query.currency && currencies.length > 1 && <select className="aw-sort-currency" aria-label="排序币种" value={query.currency} disabled={!!busy} onChange={event => setQuery(current => ({ ...current, page: 1, currency: event.target.value }))}>
          {currencies.map(currency => <option key={currency} value={currency || '__none__'}>{currency || '未标注币种'}</option>)}</select>}</form>
        <div className="aw-table-scroll" tabIndex={0} ref={listViewport} id={`${sourceId}-panel`} role="tabpanel" aria-labelledby={`${sourceId}-${source}`} aria-busy={listLoading}>{listError ? <div className="aw-empty"><p role="alert">{listError}</p><button className="aw-button" onClick={() => setReload(value => value + 1)}>重新加载账户</button></div> : <><table className="aw-account-table workbench-table">
            <thead><tr><th scope="col">户名</th><th scope="col" data-sort="account" aria-sort={sorted('account')}>{heading('account', '账号')}</th>{showTotals && <><th scope="col" className="aw-number" data-sort="count" aria-sort={sorted('count')}>{heading('count', '笔数')}</th><th scope="col" className="aw-number" data-sort="in_amount" aria-sort={sorted('in_amount')}>{heading('in_amount', '收入')}</th><th scope="col" className="aw-number" data-sort="out_amount" aria-sort={sorted('out_amount')}>{heading('out_amount', '支出')}</th></>}<th scope="col">身份证号</th><th scope="col">主账号</th>{showTotals && <th scope="col">交易时间</th>}{showBank && <th scope="col">开户行</th>}<th scope="col">照片</th></tr></thead>
            <tbody>{page?.items.map(item => {
              const selected = selectedAccount === item.account;
              const modified = drafts.has(draftKey(context.caseId, item.account));
              return <tr key={item.account} className={selected ? 'selected' : ''} onClick={event => {
                if ((event.target as Element).closest('button') || event.currentTarget.ownerDocument.getSelection()?.isCollapsed === false) return;
                openDetails(item.account);
              }}>
                <td><button className="aw-account-select" aria-label={'选择账户 ' + (item.display_account || item.account)}
                  aria-pressed={selected} aria-controls={sourceId + '-details'} disabled={!!busy}
                  title={item.name || undefined} onClick={() => openDetails(item.account)}><strong>{item.name || '未提供户名'}</strong></button></td>
                <td className="mono">{item.display_account || item.account}</td>
                {showTotals && <><td className="aw-number">{certainPart(item.certainty)?.cnt ?? item.cnt ?? ''}<OpenPart certainty={item.cnt ? item.certainty : undefined} amounts={false} className="aw-open" />{!!item.questions_elsewhere && <small className="aw-open">{elsewhere(item.questions_elsewhere)}</small>}</td><td className="aw-number mono">{sums(item.in_totals ?? [], item.in_certainty, item.in_cnt)}</td><td className="aw-number mono">{sums(item.out_totals ?? [], item.out_certainty, item.out_cnt)}</td></>}
                <td>{modified ? <span className="aw-modified">有未提交修改</span> : item.id_no ? <span className="mono">{item.id_no}</span> : source === 'identity' && !item.has_flows ? <span className="aw-missing">仅身份对照记录</span> : null}</td>
                <td>{item.is_main && <span className="aw-main-label">{item.main_source === 'auto' ? '自动' : '手动'}</span>}</td>
                {showTotals && <td className="mono">{item.tmin || item.tmax ? `${displayTime(item.tmin ?? null).slice(0, 10)} – ${displayTime(item.tmax ?? null).slice(0, 10)}` : ''}</td>}
                {showBank && <td>{item.banks?.join('、') || item.bank}</td>}
                <td>{item.photo_at && <><img className="aw-icon" src="/static/ui-icons/check.svg" alt="" /><span className="sr-only">已上传</span></>}</td>
              </tr>;
            })}</tbody>
          </table>{listLoading && !page ? <div className="aw-empty" role="status">正在加载当前案件账户…</div> : page && !page.items.length && <div className="aw-empty"><h2>{query.q ? '没有匹配的账户' : source === 'identity' ? '暂无身份证对照记录' : '暂无账户'}</h2>{(query.q || source === 'identity') && <p>{query.q ? '调整户名或账号后重新查询。' : '可导入对照表，或为流水账户补充身份证号。'}</p>}
          {!query.q && source === 'identity' && <button className="aw-button" disabled={!!busy} onClick={() => {
            selectSource('flows'); sourceTabs.current.flows?.focus();
          }}>查看本案流水账户</button>}
        </div>}</>}</div>
        <footer className="aw-pagination workbench-footer"><span>{pendingSearch ? '条件已改，待查询 · ' : query.q ? '已筛选 · ' : ''}{page ? `${page.total ? (page.page - 1) * page.page_size + 1 : 0}–${Math.min(page.page * page.page_size, page.total)}，共 ${page.total} 条` : '等待加载'}</span><div><button className="aw-button icon-only" aria-label="账户上一页" disabled={listLoading || !page || !!busy || query.page <= 1} onClick={() => setQuery(value => ({ ...value, page: value.page - 1 }))}>{icon('chevron-left')}</button><span>{page ? `第 ${page.page} / ${totalPages} 页` : listLoading ? '正在加载页码…' : '暂无页码'}</span><button className="aw-button icon-only" aria-label="账户下一页" disabled={listLoading || !page || !!busy || query.page >= totalPages} onClick={() => setQuery(value => ({ ...value, page: value.page + 1 }))}>{icon('chevron-right')}</button></div></footer>
      </section>

      <aside className="aw-profile" aria-label="账户资料" id={sourceId + '-details'} ref={profileViewport}
        onFocus={() => setShowDetails(true)} onKeyDown={event => {
          if (event.key !== 'Escape' || busy || event.nativeEvent.isComposing || !backToList.current?.getClientRects().length) return;
          event.stopPropagation(); event.preventDefault(); closeDetails();
        }}>
        <div className="aw-profile-heading">
          <button className="aw-text-button aw-back" ref={backToList} disabled={!!busy} onClick={closeDetails}>{icon('chevron-left')}返回账户列表</button>
          <h2>账户资料</h2>
          {profile && <button className="aw-text-button" aria-busy={busy === 'view-flows'} disabled={!!busy || !profile.has_flows} onClick={() => void hostAction('view-flows', signal => actions.viewFlows(profile.account, signal))}>查看流水{icon('chevron-right')}</button>}
        </div>
        {profileLoading || listLoading && !page ? <div className="aw-empty" aria-live="polite">正在读取本案账户资料…</div> : profileError ? <div className="aw-empty"><p role="alert">{profileError}</p><button className="aw-button" onClick={() => setReload(value => value + 1)}>重新加载资料</button></div> : !profile ? <div className="aw-empty"><p>选择账户后查看资料。</p></div> : <>
        <dl className="aw-profile-identity"><div><dt>户名</dt><dd>{profile.name || '未提供户名'}</dd></div><div><dt>{profile.cards?.length ? '关联卡号' : profile.kind === 'identifier' ? '来源账卡标识' : profile.kind === 'subaccount' ? '子账户账号' : '账号'}</dt><dd className="mono aw-profile-account"><span>{profile.display_account || profile.account}</span><button className="aw-text-button" aria-label="复制完整账号" title="复制完整账号" onClick={() => void copyAccount()}>{icon('copy')}</button></dd></div>{profile.account_number && profile.account_number !== profile.display_account && <div><dt>来源账号</dt><dd className="mono">{profile.account_number}</dd></div>}</dl>{(profile.cards?.length ?? 0) > 1 && <details className="aw-counterparties"><summary>关联 {profile.cards!.length} 张卡（未推定当前卡）</summary>{profile.cards!.map(card => <p className="mono" key={card}>{card}</p>)}</details>}{(profile.names?.length ?? 0) > 1 && <details className="aw-counterparties"><summary>来源户名存在差异</summary>{profile.names!.map(name => <p key={name}>{name}</p>)}</details>}{profile.status === 'conflict' && <p className="aw-editor-note">卡账关系存在冲突，原始来源声明已保留。</p>}
        <section className="aw-photo-section"><h3>账户照片</h3><div className="aw-photo-controls"><div className="aw-photo">{profile.photo ? <img src={api.photoUrl(context.caseId, profile.account, `${profile.photo.updated_at}:${revision}:${reload}`)} alt={`${profile.display_account || profile.account} 账户照片`} /> : <>{icon('photo')}<span className="sr-only">尚未设置照片</span></>}</div><div><label className={`aw-button aw-file-label${writeBlocked ? ' disabled' : ''}`}>{icon('upload')}上传照片<input aria-label="选择账户照片" type="file" accept=".jpg,.jpeg,.png,.webp,.bmp,image/jpeg,image/png,image/webp,image/bmp" disabled={writeBlocked} onChange={event => { selectFile(event.target.files?.[0]); event.target.value = ''; }} /></label>{profile.photo && <div className="aw-photo-secondary"><button className="aw-text-button" disabled={writeBlocked} onClick={recrop}>重新裁剪</button><button className="aw-text-button danger" disabled={writeBlocked} onClick={() => setClearPhoto(true)}>移除照片</button></div>}</div></div></section>
        <section className="aw-identity-editor"><h3><label htmlFor="aw-identity-input">身份证号</label></h3><div><input id="aw-identity-input" aria-label="身份证号" className="mono" maxLength={32} value={identity} disabled={writeBlocked} onChange={event => changeIdentity(event.target.value)} placeholder="15 或 18 位身份证号" /><button className="aw-button" aria-busy={busy === 'identity-set'} disabled={writeBlocked || !dirty || !identityValid(normalizedIdentity(identity))} onClick={() => void mutate({ kind: 'identity-set', account: profile.account, idNo: normalizedIdentity(identity) })}>保存</button></div>{dirty && <p className="aw-editor-note">未提交的修改会随账户保留。<button className="aw-text-button" disabled={writeBlocked} onClick={abandonIdentity}>放弃修改</button></p>}{identity && !identityValid(normalizedIdentity(identity)) && <p className="aw-editor-note">请输入 15 位数字，或 17 位数字加数字 / X。</p>}{profile.id_no && <button className="aw-text-button danger" disabled={writeBlocked} onClick={() => setClearIdentity(true)}>清除身份证号…</button>}</section>
        <section className="aw-main-section"><div><h3>主账号标识</h3>{profile.is_main && <span className="aw-main-badge active">{profile.main_source === 'auto' ? '自动' : '手动'}</span>}</div><div className="aw-main-buttons">{profile.main_source === 'auto' && <button className="aw-button" aria-busy={busy === 'main-set'} disabled={writeBlocked} onClick={() => void mutate({ kind: 'main-set', account: profile.account, on: true })}>改为手动</button>}<button className="aw-button" aria-busy={busy === 'main-set'} disabled={writeBlocked || (!profile.has_flows && !profile.is_main)} onClick={() => void mutate({ kind: 'main-set', account: profile.account, on: !profile.is_main })}>{profile.is_main ? '取消主账号' : '设为主账号'}</button></div></section>
        <section className="aw-transactions"><h3>本案交易</h3>
          <dl className="aw-facts"><div><dt>{profile.cnt == null ? '来源观察' : '交易笔数'}</dt><dd>{certainPart(profile.certainty)?.cnt ?? profile.cnt ?? profile.funds?.observation_count ?? '—'}<OpenPart certainty={profile.cnt ? profile.certainty : undefined} amounts={false} className="aw-open" /></dd></div><div><dt>收入笔数</dt><dd>{certainPart(profile.in_certainty)?.cnt ?? profile.in_cnt ?? '—'}</dd></div><div><dt>支出笔数</dt><dd>{certainPart(profile.out_certainty)?.cnt ?? profile.out_cnt ?? '—'}</dd></div><div><dt>最早交易时间</dt><dd className="mono">{displayTimeBound(profile.tmin)}</dd></div><div><dt>最晚交易时间</dt><dd className="mono">{displayTimeBound(profile.tmax)}</dd></div></dl>
          <table className="aw-money-table" aria-label="收支合计"><tbody>
            <tr><th scope="row">收入合计</th><td className="mono">{moneyLines(profile.in_totals, profile.in_cnt, profile.in_certainty)}</td></tr>
            <tr><th scope="row">支出合计</th><td className="mono">{moneyLines(profile.out_totals, profile.out_cnt, profile.out_certainty)}</td></tr>
          </tbody></table>
          {!!profile.questions_elsewhere && <p>{elsewhere(profile.questions_elsewhere)}</p>}
          {profile.source_ledger?.count ? <p>另有来源记账 {profile.source_ledger.count} 条：资金影响未确定 {profile.source_ledger.unknown_effect_count} 条，零额 {profile.source_ledger.zero_count} 条，有据抵销 {profile.source_ledger.paired_count} 条。点击查看流水核对原值与来源方向。</p> : null}
        </section>
        {profile.top_counterparties.length > 0 && <section className="aw-transactions"><h3>主要交易对手</h3>
          <table className="aw-money-table aw-peer-table">{profile.top_counterparties.map(item => <tbody key={item.acct}>
            <tr><th scope="rowgroup" colSpan={3}>{item.name || '未提供户名'}<span className="mono">{item.display_account || item.acct}</span></th></tr>
            <tr><th scope="row">收入</th><td>{item.in_cnt == null ? '—' : `${certainPart(item.in_certainty)?.cnt ?? item.in_cnt} 笔`}</td><td className="mono">{sums(item.in_totals, item.in_certainty, item.in_cnt)}</td></tr>
            <tr><th scope="row">支出</th><td>{item.out_cnt == null ? '—' : `${certainPart(item.out_certainty)?.cnt ?? item.out_cnt} 笔`}</td><td className="mono">{sums(item.out_totals, item.out_certainty, item.out_cnt)}</td></tr>
          </tbody>)}</table>
        </section>}
      </>}</aside>
    </div>

    {active && discardCaseDrafts && <ConfirmDialog title="放弃本案未提交修改" accept="放弃修改" danger busy={!!busy} acceptDisabled={writeBlocked} onAccept={abandonCaseDrafts} onClose={() => setDiscardCaseDrafts(false)}>放弃“{context.name}”中 {caseDraftKeys.length} 个账户的未提交身份证号修改？已保存的资料不受影响。</ConfirmDialog>}
    {active && clearIdentity && profile && <ConfirmDialog title="清除身份证号" accept="清除" danger busy={!!busy} acceptDisabled={writeBlocked} acceptBusy={busy === 'identity-set'} progress={progress}
      onAccept={() => { void mutate({ kind: 'identity-set', account: profile.account, idNo: '' }).then(result => { if (result !== 'failed') setClearIdentity(false); }); }} onClose={() => setClearIdentity(false)}>清除账户 <span className="mono">{profile.display_account || profile.account}</span> 已保存的身份证号？账户和流水不受影响。</ConfirmDialog>}
    {active && clearPhoto && profile && <ConfirmDialog title="移除账户照片" accept="移除" danger busy={!!busy} acceptDisabled={writeBlocked} acceptBusy={busy === 'photo-clear'} progress={progress}
      onAccept={() => { void mutate({ kind: 'photo-clear', account: profile.account }).then(result => { if (result !== 'failed') setClearPhoto(false); }); }} onClose={() => setClearPhoto(false)}>移除账户 <span className="mono">{profile.display_account || profile.account}</span> 的照片及裁剪信息？</ConfirmDialog>}
    {active && cropPreview && <Modal title={cropPreview.file ? '裁剪并上传账户照片' : '重新裁剪账户照片'} busy={!!busy} onClose={() => setCropPreview(null)}><div className="aw-crop"><p>账户 <span className="mono">{selectedAccount}</span> · 调整圆形选区后确认。</p><div className="aw-crop-image" style={{ width: `min(510px, ${45 * cropPreview.ratio}vh)` }}><img src={cropPreview.url} alt="照片裁剪预览" onLoad={event => { const image = event.currentTarget; setCropPreview(current => current && current.url === cropPreview.url ? { ...current, ready: true, ratio: image.naturalWidth && image.naturalHeight ? image.naturalWidth / image.naturalHeight : 1, error: '' } : current); }} onError={() => setCropPreview(current => current && current.url === cropPreview.url ? { ...current, ready: false, error: '无法读取照片，请选择有效的图片文件。' } : current)} /><span className="aw-crop-circle" aria-hidden="true" style={{ left: `${cropPreview.crop.cx * 100}%`, top: `${cropPreview.crop.cy * 100}%`, width: `${Math.min(1, 1 / cropPreview.ratio) * cropPreview.crop.r * 200}%` }} /></div>{cropPreview.error && <p role="alert" className="aw-error">{cropPreview.error}</p>}{(['cx', 'cy', 'r'] as const).map((field, index) => <label key={field}>{['水平位置', '垂直位置', '选区半径'][index]}<input type="range" aria-label={['裁剪水平位置', '裁剪垂直位置', '裁剪半径'][index]} min={field === 'r' ? 5 : 0} max="100" value={Math.round(cropPreview.crop[field] * 100)} disabled={!!busy} onChange={event => { const value = Number(event.target.value) / 100; setCropPreview(current => current && { ...current, crop: { ...current.crop, [field]: value } }); }} /><span>{Math.round(cropPreview.crop[field] * 100)}%</span></label>)}</div>{progress}<footer className="modal-footer"><button className="aw-button" disabled={!!busy} onClick={() => setCropPreview(null)}>取消</button><button className="aw-button primary" aria-busy={busy === 'photo-set' || busy === 'photo-crop'} disabled={writeBlocked || !cropPreview.ready} onClick={() => void confirmCrop()}>{cropPreview.file ? '确认裁剪并上传' : '确认保存裁剪'}</button></footer></Modal>}
  </>;
}

/** Each currency's own total as the service gave it: never added up, and unknown stays unknown. */
function moneyLines(totals: CurrencyTotal[], count: number | null, certainty?: Certainty) {
  return totals.length ? sums(totals, certainty, count) : count === 0 ? '0.00' : '—';
}
/** What is certain of a sum, and beside it what a question may take away. */
const sums = (totals: CurrencyTotal[], certainty: Certainty | undefined, count: number | null | undefined) =>
  <>{moneyList(certainPart(certainty)?.amount_totals as CurrencyTotal[] | undefined ?? totals)}{!!count && <OpenPart certainty={certainty} className="aw-open" />}</>;
const elsewhere = (count: number) => `${count.toLocaleString('zh-CN')} 笔可能与其他账户的同一笔，待认定`;
const moneyList = (totals: CurrencyTotal[]) => totals.map(total => <span key={total.currency}>{total.amount == null ? '—' : formatMoney(total.amount)} <small>{total.currency || '未标注币种'}</small></span>);

function useAbortLifetime(key: string) {
  const scope = useMemo(() => {
    let controller = new AbortController();
    return { get signal() { return controller.signal; }, reset() { if (controller.signal.aborted) controller = new AbortController(); }, abort() { controller.abort(); } };
  }, [key]);
  useEffect(() => { scope.reset(); return () => scope.abort(); }, [scope]);
  return scope;
}
