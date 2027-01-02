import { useEffect, useRef, useState } from 'react';
import type { ImportJob } from '../../../contracts/api-v1';
import type { FundsCaseClientV1 } from '../panel/host';
import { linkAbortSignal } from '../panel/cancellation';

type Place = Readonly<{ source_id: string; member_path: string; source_row: number; field?: string }>;

/** Follows the import that replaces an answered one until it stands. */
export async function finished(client: FundsCaseClientV1, importId: string, what: string, signal: AbortSignal): Promise<ImportJob> {
  for (let delay = 150; ; delay = Math.min(delay * 1.5, 2000)) {
    const job = await client.job(importId, signal);
    if (job.case_id !== client.binding.caseId || job.import_id !== importId) throw new Error('导入进度与当前案件不一致。');
    if (job.stage === 'done') return job;
    if (job.stage === 'error') throw new Error(job.error || `${what}未能写入，原记录未改动。`);
    await new Promise(resolve => setTimeout(resolve, delay));
    if (signal.aborted) throw new DOMException('操作已中止。', 'AbortError');
  }
}

/** What a dialog lists of one question (`read`), and the answer of each item, written one at a time. `settled` gives the
 * list as it stands after an answer; without it the list is read again. `field`: of every item, where it names none itself. */
export function useImportAnswers<Item extends Place, List extends Readonly<{ case_id: string; items: readonly Item[] }>>({ client, scopeSignal, field, read, settled, onSettled }: {
  client: FundsCaseClientV1; scopeSignal: AbortSignal; field?: string; read: (client: FundsCaseClientV1, signal: AbortSignal) => Promise<List>;
  settled?: (list: List, item: Item, value: string | null) => List; onSettled: () => void;
}) {
  const [data, setData] = useState<List>(), [error, setError] = useState(''), [chosen, setChosen] = useState<Readonly<{ item: Item; value: string | null }>>(), [reload, setReload] = useState(0);
  const busy = !!chosen;
  const writing = useRef<AbortController | undefined>(undefined), used = useRef<HTMLSelectElement | null>(null), reading = useRef(read);
  useEffect(() => () => writing.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController(), unlink = linkAbortSignal(scopeSignal, controller);
    reading.current(client, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      if (value.case_id !== client.binding.caseId) throw new Error('来源记录与当前案件不一致');
      setData(value); setChosen(undefined);
    }).catch(reason => { if (!controller.signal.aborted) { setError((reason as Error).message); setChosen(undefined); } });
    return () => { unlink(); controller.abort(); };
  }, [client, scopeSignal, reload]);
  // The control shows the answer while it is written, disabled, and takes the focus back after it.
  useEffect(() => { if (!busy && used.current) { used.current.focus({ preventScroll: true }); used.current = null; } }, [busy]);
  const again = () => setReload(count => count + 1);
  async function choose(control: HTMLSelectElement, item: Item, value: string | null) {
    const controller = writing.current = new AbortController(), unlink = linkAbortSignal(scopeSignal, controller);
    used.current = control; setChosen({ item, value }); setError('');
    try {
      const written = await client.answerImport!(item.source_id, { answers: [{ member_path: item.member_path, source_row: item.source_row, field: (item.field ?? field)!, value }] }, controller.signal);
      if (written.started) await finished(client, written.import_id, '认定', controller.signal);
      if (settled) { setData(current => current && settled(current, item, value)); setChosen(undefined); } else again();
      onSettled();
    } catch (reason) {
      if (!controller.signal.aborted) { setError((reason as Error).message); setChosen(undefined); again(); }
    } finally { unlink(); }
  }
  return { data, error, busy, choose, shown: (item: Item, value: string | null) => (chosen?.item === item ? chosen.value : value) ?? '', retry: () => { setError(''); again(); } };
}

/** The name of a file, and of its member where that says more: a sheet's path is no name the user knows, a file of an archive has its own. */
export const placeName = (item: Readonly<{ filename: string; member_path: string }>) =>
  item.member_path === item.filename || /(^|\/)worksheets\/\d+$/.test(item.member_path) ? item.filename : `${item.filename} · ${item.member_path}`;
