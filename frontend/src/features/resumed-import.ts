import type { ImportSession, ImportSessionList } from '../../../contracts/api-v1';

/** An import a stop interrupted is redone once at the next start (decision P6). */
export const RESUMED_LINE = '该导入曾因程序关闭中断，重启后已用保存的原文件自动完成，未重复入账';

const key = (caseId: string) => `fundsTrace.resumedImportNotices.${caseId}`;

function noticed(caseId: string, importId: string) {
  try { return (JSON.parse(localStorage.getItem(key(caseId)) || '[]') as string[]).includes(importId); } catch { return false; }
}

function remember(caseId: string, importId: string) {
  try {
    const seen = (JSON.parse(localStorage.getItem(key(caseId)) || '[]') as string[]).filter(id => id !== importId).slice(-49);
    localStorage.setItem(key(caseId), JSON.stringify([...seen, importId]));
  } catch { /* the line may repeat when storage is unavailable */ }
}

const wait = (ms: number, signal: AbortSignal) => new Promise<void>(resolve => {
  const timer = setTimeout(resolve, ms);
  signal.addEventListener('abort', () => { clearTimeout(timer); resolve(); }, { once: true });
});

/** Say once per case and import, when each redone import has completed. */
export async function announceResumedImports(
  imports: (signal?: AbortSignal, importId?: string) => Promise<ImportSessionList>, caseId: string, signal: AbortSignal,
  show: (line: string) => void, interval = 1000) {
  const listed = await imports(signal);
  const pending = listed.items.filter(item => item.case_id === caseId && item.resumed_after_restart
    && ['parsing', 'importing', 'done'].includes(item.stage) && !noticed(caseId, item.import_id));
  for (const item of pending) {
    let found: ImportSession | undefined = item;
    for (let turn = 0; found && ['parsing', 'importing'].includes(found.stage) && turn < 900; turn++) {
      await wait(interval, signal);
      if (signal.aborted) return;
      found = (await imports(signal, item.import_id)).items.find(row => row.import_id === item.import_id && row.case_id === caseId);
    }
    if (signal.aborted || found?.stage !== 'done' || noticed(caseId, item.import_id)) continue;
    // The service words the line: a redo after an update used the current version's reading.
    show(`${found.resumed_notice ?? RESUMED_LINE}：${item.filename}`);
    remember(caseId, item.import_id);
  }
}
