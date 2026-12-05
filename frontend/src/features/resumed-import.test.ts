import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ImportSession } from '../../../contracts/api-v1';
import { RESUMED_LINE, announceResumedImports } from './resumed-import';

const session = (overrides: Partial<ImportSession> = {}): ImportSession => ({
  case_id: '7', import_id: '0123456789abcdef0123456789abcdef', surface: 'legacy', filename: '合成 中断.csv', mode: 'A', mapping: {},
  stage: 'importing', source_state: 'retained', created_at: '2026-01-01T00:00:00Z', expires_at: null, error_code: null, attempt: 2,
  source_available: true, recoverable: false, resumed_after_restart: true, request: null, result: null, ...overrides });

describe('the one-time line for an import redone at start', () => {
  beforeEach(() => localStorage.clear());

  it('waits for a redo still running, says it once per case, and reads legacy sessions through the session list', async () => {
    let checks = 0;
    const imports = vi.fn(async (_signal?: AbortSignal, importId?: string) => ({ case_id: '7',
      items: [session({ stage: importId && ++checks >= 2 ? 'done' : 'importing' })] }));
    const shown: string[] = [];
    await announceResumedImports(imports, '7', new AbortController().signal, line => shown.push(line), 0);
    expect(shown).toEqual([`${RESUMED_LINE}：合成 中断.csv`]);
    expect(imports.mock.calls.slice(1).every(([, importId]) => importId === '0123456789abcdef0123456789abcdef')).toBe(true);
    await announceResumedImports(async () => ({ case_id: '7', items: [session({ stage: 'done' })] }), '7',
      new AbortController().signal, line => shown.push(line), 0);
    expect(shown).toHaveLength(1);
    await announceResumedImports(async () => ({ case_id: '8', items: [session({ case_id: '8', stage: 'done' })] }), '8',
      new AbortController().signal, line => shown.push(line), 0);
    expect(shown).toHaveLength(2); // another case keeps its own record
  });

  it('uses the line the service gives a redo after an update', async () => {
    const updated = '该导入曾因程序关闭中断，重启后已按当前版本的读法用保存的原文件自动完成，未重复入账';
    const shown: string[] = [];
    await announceResumedImports(async () => ({ case_id: '7', items: [session({ stage: 'done', resumed_notice: updated })] }), '7',
      new AbortController().signal, line => shown.push(line), 0);
    expect(shown).toEqual([`${updated}：合成 中断.csv`]);
  });

  it('says nothing for an ordinary import, an unfinished redo, or after the case binding ends', async () => {
    const shown: string[] = [];
    await announceResumedImports(async () => ({ case_id: '7', items: [session({ stage: 'done', resumed_after_restart: false }),
      session({ import_id: 'f'.repeat(32), stage: 'error' })] }), '7', new AbortController().signal, line => shown.push(line), 0);
    const ended = new AbortController(); ended.abort();
    await announceResumedImports(async () => ({ case_id: '7', items: [session()] }), '7', ended.signal, line => shown.push(line), 0);
    expect(shown).toEqual([]);
  });
});
