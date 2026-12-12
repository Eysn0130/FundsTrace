import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createFeedbackStore, type FeedbackAction, type FeedbackNotificationInput, type FeedbackScope, type FeedbackStore, type FeedbackTaskInput } from '../../../static/feedback-core.mjs';
import { mountFeedbackViewport } from '../../../static/feedback-viewport.mjs';
import '../../../static/feedback.css';

export type FeedbackOperation = 'import' | 'account' | 'case' | 'canvas' | 'download' | 'analysis';
type Metadata = { operation?: FeedbackOperation; importId?: string };
export type FundsFeedbackEvent = Readonly<{ id: string; kind: 'toast' | 'task'; operation: FeedbackOperation; status?: FeedbackTaskInput['status']; severity?: FeedbackNotificationInput['severity']; title: string; detail?: string; progress?: { done: number; total: number }; importId?: string }>;
export interface FundsFeedbackPort {
  notify(input: Omit<FeedbackNotificationInput, 'scope'> & Metadata): void;
  task(input: Omit<FeedbackTaskInput, 'scope'> & Metadata): void;
}
const emptyPort: FundsFeedbackPort = { notify() {}, task() {} };
const FeedbackContext = createContext<FundsFeedbackPort>(emptyPort);
export const useFeedback = () => useContext(FeedbackContext);
export function FeedbackProvider({ port, children }: { port: FundsFeedbackPort; children: ReactNode }) { return <FeedbackContext.Provider value={port}>{children}</FeedbackContext.Provider>; }

/** A transport port captures one session; feedback never acquires or releases business leases. */
export function createFeedbackChannel({ scope, signal, publish }: { scope: FeedbackScope; signal: AbortSignal; publish?: (event: FundsFeedbackEvent) => boolean }) {
  const store = createFeedbackStore();
  const binding = store.bind(scope);
  let disposed = false;
  const current = () => !disposed && !signal.aborted;
  const port: FundsFeedbackPort = {
    notify(input) {
      if (!current()) return;
      const id = input.id ?? crypto.randomUUID();
      if (publish) publish({ id, kind: 'toast', operation: input.operation ?? 'analysis', severity: input.severity, title: input.title, detail: input.detail, importId: input.importId });
      else store.notify({ ...input, id, scope: binding });
    },
    task(input) {
      if (!current()) return;
      if (publish) publish({ id: input.id, kind: 'task', operation: input.operation ?? 'analysis', status: input.status, title: input.title, detail: input.detail, progress: input.progress ?? undefined, importId: input.importId });
      else store.task({ ...input, scope: binding });
    },
  };
  const dispose = () => {
    if (disposed) return;
    disposed = true;
    // Revoke the visible binding while subscribers still exist, then release it.
    store.bind(null); store.dispose(); signal.removeEventListener('abort', dispose);
  };
  signal.addEventListener('abort', dispose, { once: true });
  if (signal.aborted) dispose();
  return { port, store, dispose };
}

export function FeedbackBoundary({ port, scope, signal, children }: { port?: FundsFeedbackPort; scope: FeedbackScope; signal: AbortSignal; children: ReactNode }) {
  const [local, setLocal] = useState<ReturnType<typeof createFeedbackChannel> | null>(null);
  const guardedPort = useMemo<FundsFeedbackPort | undefined>(() => port ? {
    notify: input => { if (!signal.aborted) port.notify(input); },
    task: input => { if (!signal.aborted) port.task(input); },
  } : undefined, [port, signal]);
  useEffect(() => {
    if (port || signal.aborted) { setLocal(null); return; }
    const channel = createFeedbackChannel({ scope, signal }); setLocal(channel);
    return channel.dispose;
  }, [port, scope.caseId, scope.generation, signal]);
  return <FeedbackProvider port={guardedPort ?? local?.port ?? emptyPort}>{children}{!port && local && !signal.aborted && <FeedbackViewport store={local.store} />}</FeedbackProvider>;
}

/** Register with the same viewport used by the G6 and analysis hosts. */
export function FeedbackViewport({ store }: { store: FeedbackStore }) {
  const anchor = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const node = anchor.current;
    if (!node) return;
    const panel = node.closest<HTMLElement>('.funds-trace') ?? undefined;
    return mountFeedbackViewport(node.ownerDocument, store, { host: panel }).dispose;
  }, [store]);
  return <span ref={anchor} hidden />;
}
export type { FeedbackAction };
