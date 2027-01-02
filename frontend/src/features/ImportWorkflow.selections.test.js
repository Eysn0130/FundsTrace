import { expect, test } from 'vitest';
import { createImportWorkflow } from './import-workflow.mjs';

// A fake service that keeps the list the way the real one does: a file is still owed until its import is done.
function service() {
  const entries = [], calls = [], stages = new Map();
  let serial = 0;
  const view = rows => ({ case_id: '1', items: rows.map(entry => ({ ...entry, import_ids: [...entry.import_ids],
    state: entry.import_ids.length && entry.import_ids.every(id => stages.get(id) === 'done') ? 'settled' : 'missing' })) });
  const preview = async file => {
    calls.push(['preview', file.name]);
    const import_id = `${file.name}-${++serial}`;
    stages.set(import_id, 'ready');
    return { case_id: '1', import_id, filename: file.name, mode: 'B', mapping: { amount: '交易金额' }, self_accounts_in_file: [],
      automatic: true, stats: { ok: 1 } };
  };
  const client = {
    preview,
    commit: async (importId, body) => { calls.push(['commit', importId, body.material_group_id]); stages.set(importId, 'done'); return { case_id: '1', import_id: importId, started: true }; },
    job: async importId => ({ case_id: '1', import_id: importId, stage: 'done', result: { ok: 1 } }),
    selections: {
      pending: async () => view(entries.filter(entry => !entry.removed)).items.filter(entry => entry.state !== 'settled')
        .reduce((list, entry) => ({ ...list, items: [...list.items, entry] }), { case_id: '1', items: [] }),
      record: async body => {
        calls.push(['record', body.entries.map(entry => entry.name)]);
        const made = body.entries.map(entry => ({ entry_id: `e${entries.length + entry.position}`, group_id: body.group_id, position: entry.position,
          name: entry.name, directory: entry.directory, files: entry.files, import_ids: [] }));
        entries.push(...made);
        return view(made);
      },
      bind: async (entryId, body) => { calls.push(['bind', entryId, body.import_ids, body.automatic]); const entry = entries.find(row => row.entry_id === entryId); entry.import_ids = body.import_ids; return view([entry]); },
      remove: async entryId => { calls.push(['remove', entryId]); entries.find(row => row.entry_id === entryId).removed = true; return { case_id: '1', items: [] }; },
    },
  };
  return { client, calls, entries };
}
const open = client => createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client });
const file = (name, size) => ({ name, size, lastModified: 5 });
const lines = flow => flow.snapshot().items.map(item => [item.filename, item.phase]);

test('the whole selection is listed before the first file is read, and each preview is bound before it is committed', async () => {
  const { client, calls } = service();
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
    expect(calls.map(call => call[0])).toEqual(['record', 'preview', 'bind', 'commit', 'preview', 'bind', 'commit']);
    expect(calls[0][1]).toEqual(['a.csv', 'b.csv']);
    expect(calls[2].slice(1)).toEqual(['e0', ['a.csv-1'], true]);
    expect(await client.selections.pending()).toEqual({ case_id: '1', items: [] });
  } finally { flow.dispose(); }
});

test('nothing is read when the list cannot be kept', async () => {
  const { client, calls } = service();
  client.selections.record = async () => { throw new Error('导入清单未能保存'); };
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1)]);
    expect(calls).toEqual([]);
    expect(flow.snapshot().items).toEqual([]);
    expect(flow.snapshot().error).toBe('导入清单未能保存');
  } finally { flow.dispose(); }
});

test('after a stop the files not reached come back as lines, and choosing them again keeps their batch and order', async () => {
  const { client, calls, entries } = service();
  const first = open(client);
  const commit = client.commit;
  // The process ends while the first file is being committed: the second and third were never read.
  client.commit = async (...args) => { const value = await commit(...args); first.dispose(); return value; };
  await first.start();
  await first.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
  expect(calls.filter(call => call[0] === 'preview').map(call => call[1])).toEqual(['a.csv']);
  client.commit = commit;
  const group = entries[0].group_id;

  const again = open(client);
  try {
    await again.start();
    expect(lines(again)).toEqual([['b.csv', 'failed'], ['c.csv', 'failed']]);
    expect(again.snapshot().items[0].error).toBe('上次没有导完，请重新选择这个文件。');
    calls.length = 0;
    // Chosen in another order, with a file the first selection never had.
    await again.append(() => [file('c.csv', 3), file('new.csv', 9), file('b.csv', 2)]);
    expect(calls.filter(call => call[0] === 'record').map(call => call[1])).toEqual([['new.csv']]);
    expect(calls.filter(call => call[0] === 'commit').map(call => [call[1].split('-')[0], call[2] === group])).toEqual([
      ['b.csv', true], ['c.csv', true], ['new.csv', false]]);
    expect(lines(again)).toEqual([['b.csv', 'done'], ['c.csv', 'done'], ['new.csv', 'done']]);
    expect((await client.selections.pending()).items).toEqual([]);
  } finally { again.dispose(); }
});

test('a line the user removes is not owed any more, and a same-named file of another size does not stand in for it', async () => {
  const { client, calls, entries } = service();
  await client.selections.record({ group_id: 'g'.repeat(32), entries: [
    { position: 0, name: 'b.csv', directory: false, files: [{ relative_name: 'b.csv', size_bytes: 2 }] },
    { position: 1, name: 'c.csv', directory: false, files: [{ relative_name: 'c.csv', size_bytes: 3 }] }] });
  const flow = open(client);
  try {
    await flow.start();
    expect(flow.remove(flow.snapshot().items[1].id)).toBe(true);
    expect(entries[1].removed).toBe(true);
    calls.length = 0;
    await flow.append(() => [file('b.csv', 20)]);
    expect(calls[0]).toEqual(['record', ['b.csv']]);
    expect(lines(flow)).toEqual([['b.csv', 'failed'], ['b.csv', 'done']]);
  } finally { flow.dispose(); }
});

test('a file read again in the same window after it was refused or skipped stands for its own line, not a second one', async () => {
  const { client, entries } = service();
  const preview = client.preview;
  let refuse = true;
  client.preview = async chosen => { if (refuse && chosen.name === 'a.csv') throw Object.assign(new Error('合成拒读'), { status: 400, failureKind: 'file' }); return preview(chosen); };
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
    expect(lines(flow)).toEqual([['a.csv', 'failed'], ['b.csv', 'done']]);
    refuse = false;
    await flow.append(() => [file('a.csv', 1)]);
    expect(entries).toHaveLength(2);
    expect((await client.selections.pending()).items).toEqual([]);
  } finally { flow.dispose(); }
});

test('a line gives up its place only once the new files are listed', async () => {
  const { client, calls } = service();
  await client.selections.record({ group_id: 'g'.repeat(32), entries: [
    { position: 0, name: 'b.csv', directory: false, files: [{ relative_name: 'b.csv', size_bytes: 2 }] }] });
  const record = client.selections.record;
  let fail = true;
  client.selections.record = async body => { if (fail) throw new Error('合成清单失败'); return record(body); };
  const flow = open(client);
  try {
    await flow.start();
    await flow.append(() => [file('b.csv', 2), file('new.csv', 9)]);
    expect(lines(flow)).toEqual([['b.csv', 'failed']]);
    fail = false; calls.length = 0;
    await flow.append(() => [file('b.csv', 2), file('new.csv', 9)]);
    expect(calls.filter(call => call[0] === 'record').map(call => call[1])).toEqual([['new.csv']]);
    expect((await client.selections.pending()).items).toEqual([]);
  } finally { flow.dispose(); }
});

test('nothing is committed from a preview the list does not point at, and the commit binds it first', async () => {
  const { client, calls } = service();
  const bind = client.selections.bind;
  let fail = true;
  client.selections.bind = async (...args) => { if (fail) throw new Error('合成绑定失败'); return bind(...args); };
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1)]);
    expect(lines(flow)).toEqual([['a.csv', 'ready']]);
    expect(calls.some(call => call[0] === 'commit')).toBe(false);
    await flow.commit(flow.snapshot().items[0].id);
    expect(calls.some(call => call[0] === 'commit')).toBe(false);
    fail = false;
    await flow.commit(flow.snapshot().items[0].id);
    expect(calls.filter(call => ['bind', 'commit'].includes(call[0])).map(call => call[0])).toEqual(['bind', 'commit']);
    expect((await client.selections.pending()).items).toEqual([]);
  } finally { flow.dispose(); }
});

test('every batch read from one archive is bound to its line, and removing one batch keeps the line', async () => {
  const { client, calls, entries } = service();
  const preview = client.preview;
  client.preview = async chosen => { const first = await preview(chosen); const next = await preview({ name: 'part-2' });
    return { ...first, automatic: false, next_batches: [{ ...next, automatic: false }] }; };
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => [file('big.zip', 1)]);
    expect(calls.find(call => call[0] === 'bind')[2]).toHaveLength(2);
    expect(flow.remove(flow.snapshot().items[0].id)).toBe(true);
    expect(entries[0].removed).toBeUndefined();
    expect(flow.remove(flow.snapshot().items[0].id)).toBe(true);
    expect(entries[0].removed).toBe(true);
  } finally { flow.dispose(); }
});

test('a selection of more than a thousand files is listed in parts and still imported', async () => {
  const { client, calls } = service();
  client.commit = async importId => { throw Object.assign(new Error('合成停止'), { importId }); };
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => Array.from({ length: 1001 }, (_, index) => file(`f${index}.csv`, index + 1)));
    expect(calls.filter(call => call[0] === 'record').map(call => call[1].length)).toEqual([1000, 1]);
    expect(flow.snapshot().items).toHaveLength(1001);
  } finally { flow.dispose(); }
});

test('a batch left unread does not stand for its archive chosen again, and removing the batches left takes the line off the list', async () => {
  const { client, calls, entries } = service();
  const preview = client.preview;
  client.preview = async chosen => { const first = await preview(chosen); if (chosen.name !== 'big.zip') return first;
    const next = await preview({ name: 'part-2' }); return { ...first, next_batches: [{ ...next, automatic: false }] }; };
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => [file('big.zip', 1)]);
    expect(lines(flow).map(line => line[1])).toEqual(['done', 'ready']);
    flow.stop();
    calls.length = 0;
    await flow.append(() => [file('big.zip', 1)]);
    expect(calls[0]).toEqual(['record', ['big.zip']]);
    expect(entries).toHaveLength(2);
    expect(flow.remove(flow.snapshot().items[1].id)).toBe(true);
    expect(entries[0].removed).toBe(true);
  } finally { flow.dispose(); }
});

test('when a later part of the list cannot be kept, the part already kept is stood for by the files chosen again', async () => {
  const { client, calls, entries } = service();
  const record = client.selections.record;
  let fail = true;
  client.selections.record = async body => { if (fail && body.entries[0].position >= 1000) throw new Error('合成清单失败'); return record(body); };
  client.commit = async () => { throw new Error('合成停止'); };
  const chosen = () => Array.from({ length: 1001 }, (_, index) => file(`f${index}.csv`, index + 1));
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(chosen);
    expect(flow.snapshot().items.filter(item => item.owed)).toHaveLength(1000);
    fail = false; calls.length = 0;
    await flow.append(chosen);
    expect(calls.filter(call => call[0] === 'record').map(call => call[1])).toEqual([['f1000.csv']]);
    expect(entries).toHaveLength(1001);
    expect(flow.snapshot().items.filter(item => item.owed)).toHaveLength(0);
  } finally { flow.dispose(); }
});

// ---- going on from kept copies ---------------------------------------------------------------------------------
function keeping(options = {}) {
  const base = service(), stored = new Set();
  const { client, calls, entries } = base;
  let waits = options.waits ?? 0;
  client.selections.store = async (entryId, ordinal, chosen) => {
    calls.push(['store', entryId, ordinal, chosen.name]);
    if (stopped.has(entryId) || options.full?.(chosen)) throw Object.assign(new Error('暂存空间不足'), { code: 'import_staging_unavailable', status: 507 });
    stored.add(`${entryId}/${ordinal}`);
    return { case_id: '1', entry_id: entryId, ordinal, stored: true };
  };
  const stopped = new Set();
  client.selections.forget = async (ids, byUser) => { calls.push(['forget', ids, byUser]); for (const id of ids) { if (byUser) stopped.add(id); for (const key of [...stored]) if (key.startsWith(id + '/')) stored.delete(key); } return { case_id: '1', items: [] }; };
  client.selections.preview = async entryId => {
    const entry = entries.find(row => row.entry_id === entryId);
    if (!entry.files.every((_, ordinal) => stored.has(`${entryId}/${ordinal}`))) throw Object.assign(new Error('需要重新选择'), { code: 'import_intake_not_staged', status: 409 });
    // As the service: not past an earlier file of the case that has not had its turn.
    if (entries.slice(0, entries.indexOf(entry)).some(earlier => !earlier.removed && !earlier.import_ids.length)) throw Object.assign(new Error('排在前面的文件还没有导入'), { code: 'import_intake_held', status: 409 });
    if (waits-- > 0) { calls.push(['wait', entry.name]); throw Object.assign(new Error('前一个文件尚未导完'), { code: 'import_intake_wait', status: 409 }); }
    calls.push(['kept-preview', entry.name]);
    const value = await client.preview({ name: entry.name });
    calls.pop();
    entry.import_ids = [value.import_id];
    return value;
  };
  const pending = client.selections.pending;
  client.selections.pending = async () => { const list = await pending();
    return { ...list, items: list.items.map(entry => ({ ...entry, interrupted: options.sameProcess ? false : true, staged: entry.state === 'missing' && entry.files.every((_, ordinal) => stored.has(`${entry.entry_id}/${ordinal}`)) })) }; };
  return base;
}
const kinds = calls => calls.map(call => call[0]);

test('each file is previewed from its kept copy: it is sent once, and the service binds it', async () => {
  const { client, calls } = keeping();
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
    expect(kinds(calls).filter(kind => kind !== 'store')).toEqual(['record', 'kept-preview', 'commit', 'kept-preview', 'commit']);
    expect(calls.filter(call => call[0] === 'store').map(call => call[3])).toEqual(['a.csv', 'b.csv']);
    expect(kinds(calls).indexOf('store')).toBeLessThan(kinds(calls).indexOf('kept-preview'));
    expect((await client.selections.pending()).items).toEqual([]);
  } finally { flow.dispose(); }
});

test('a file no copy can be kept of is read directly, as before, and bound by the page', async () => {
  const { client, calls } = keeping({ full: chosen => chosen.name === 'b.csv' });
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
    expect(kinds(calls).filter(kind => kind !== 'store')).toEqual(['record', 'kept-preview', 'commit', 'preview', 'bind', 'commit']);
    expect(lines(flow)).toEqual([['a.csv', 'done'], ['b.csv', 'done']]);
  } finally { flow.dispose(); }
});

test('after a stop the files whose copies were kept go on by themselves, in order, waiting their turn', async () => {
  const { client, calls, entries } = keeping({ waits: 0 });
  const first = open(client);
  const commit = client.commit;
  client.commit = async (...args) => { const value = await commit(...args); first.dispose(); return value; };
  await first.start();
  await first.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
  await new Promise(resolve => setTimeout(resolve, 0));
  client.commit = commit;
  const group = entries[0].group_id;
  calls.length = 0;
  let waits = 2;
  const preview = client.selections.preview;
  client.selections.preview = async entryId => { if (waits-- > 0) { calls.push(['wait']); throw Object.assign(new Error('前一个文件尚未导完'), { code: 'import_intake_wait' }); } return preview(entryId); };
  const again = createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, intakeWaitMs: 1 });
  try {
    await again.start();
    expect(kinds(calls)).toEqual(['wait', 'wait', 'kept-preview', 'commit', 'kept-preview', 'commit']);
    expect(calls.filter(call => call[0] === 'commit').map(call => [call[1].split('-')[0], call[2] === group])).toEqual([['b.csv', true], ['c.csv', true]]);
    expect(lines(again)).toEqual([['b.csv', 'done'], ['c.csv', 'done']]);
    expect((await client.selections.pending()).items).toEqual([]);
  } finally { again.dispose(); }
});

test('behind a file that must be chosen again the rest of its selection waits to be chosen too', async () => {
  const { client, calls } = keeping({ full: chosen => chosen.name === 'b.csv' });
  const first = open(client);
  const commit = client.commit;
  client.commit = async (...args) => { const value = await commit(...args); first.dispose(); return value; };
  await first.start();
  await first.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
  await new Promise(resolve => setTimeout(resolve, 0));
  client.commit = commit;
  calls.length = 0;
  const again = open(client);
  try {
    await again.start();
    expect(lines(again)).toEqual([['b.csv', 'failed'], ['c.csv', 'failed']]);
    expect(calls).toEqual([]);
    await again.append(() => [file('c.csv', 3), file('b.csv', 2)]);
    expect(calls.filter(call => call[0] === 'commit').map(call => call[1].split('-')[0])).toEqual(['b.csv', 'c.csv']);
  } finally { again.dispose(); }
});

test('files the user stopped are not gone on with after a restart: their copies are given up', async () => {
  const { client, calls, entries } = keeping();
  const flow = open(client);
  const preview = client.preview;
  client.preview = async (...args) => { flow.stop(); return preview(...args); };
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(kinds(calls)).toContain('forget');
  } finally { flow.dispose(); }
  client.preview = preview;
  calls.length = 0;
  const again = open(client);
  try {
    await again.start();
    expect(lines(again)).toEqual([['a.csv', 'failed'], ['b.csv', 'failed'], ['c.csv', 'failed']]);
    expect(kinds(calls)).not.toContain('kept-preview');
  } finally { again.dispose(); }
});

test('files chosen before the list of an earlier stop has answered do not push the kept ones out', async () => {
  const { client, calls } = keeping();
  const first = open(client);
  const commit = client.commit;
  client.commit = async (...args) => { const value = await commit(...args); first.dispose(); return value; };
  await first.start();
  await first.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
  await new Promise(resolve => setTimeout(resolve, 0));
  client.commit = commit;
  calls.length = 0;
  const pending = client.selections.pending;
  client.selections.pending = async () => { await new Promise(resolve => setTimeout(resolve, 20)); return pending(); };
  const again = open(client);
  try {
    const started = again.start();
    await again.upload(() => [file('x.csv', 9)]);
    await started;
    await new Promise(resolve => setTimeout(resolve, 30));
    expect(lines(again)).toEqual([['b.csv', 'done'], ['x.csv', 'done']]);
    expect(calls.filter(call => call[0] === 'commit').map(call => call[1].split('-')[0])).toEqual(['b.csv', 'x.csv']);
  } finally { again.dispose(); }
});

test('stopped while it waits its turn, a file is neither sent another way nor left unanswerable', async () => {
  const { client, calls } = keeping();
  const flow = createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, intakeWaitMs: 1 });
  const kept = client.selections.preview;
  client.selections.preview = async entryId => { calls.push(['wait']); setTimeout(() => flow.stop(), 0); throw Object.assign(new Error('前一个文件尚未导完'), { code: 'import_intake_wait', status: 409 }); };
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(kinds(calls)).not.toContain('preview');
    expect(kinds(calls)).toContain('forget');
    expect(lines(flow).map(([, phase]) => phase).every(phase => ['failed', 'skipped'].includes(phase))).toBe(true);
    // Chosen again it is read directly: the service keeps no copy of what the user stopped.
    client.selections.preview = kept;
    await flow.append(() => [file('a.csv', 1), file('b.csv', 2)]);
    expect(lines(flow).filter(([, phase]) => phase === 'done')).toEqual([['a.csv', 'done'], ['b.csv', 'done']]);
    expect(calls.filter(call => call[0] === 'preview').length).toBe(2);
  } finally { flow.dispose(); }
});

test('a kept file that cannot be read from its copy waits to be chosen again, with every kept file behind it', async () => {
  const { client, calls } = keeping();
  const first = open(client);
  const commit = client.commit;
  client.commit = async (...args) => { const value = await commit(...args); first.dispose(); return value; };
  await first.start();
  await first.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
  await new Promise(resolve => setTimeout(resolve, 0));
  client.commit = commit;
  calls.length = 0;
  const kept = client.selections.preview;
  client.selections.preview = async () => { throw Object.assign(new Error('服务内部错误'), { code: 'request_failed', status: 500 }); };
  const again = open(client);
  try {
    await again.start();
    expect(lines(again)).toEqual([['b.csv', 'failed'], ['c.csv', 'failed']]);
    expect(kinds(calls)).not.toContain('commit');
    client.selections.preview = kept;
    await again.append(() => [file('b.csv', 2), file('c.csv', 3)]);
    expect(lines(again)).toEqual([['b.csv', 'done'], ['c.csv', 'done']]);
  } finally { again.dispose(); }
});

test('kept files the disk has no room for say so, each of them, and are not given up', async () => {
  const { client, calls } = keeping();
  const first = open(client);
  const commit = client.commit;
  client.commit = async (...args) => { const value = await commit(...args); first.dispose(); return value; };
  await first.start();
  await first.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
  await new Promise(resolve => setTimeout(resolve, 0));
  client.commit = commit;
  calls.length = 0;
  client.selections.preview = async () => { throw Object.assign(new Error('磁盘剩余空间不足'), { code: 'disk_low', status: 409 }); };
  const again = open(client);
  try {
    await again.start();
    expect(again.snapshot().items.map(item => [item.filename, item.phase, item.error])).toEqual([
      ['b.csv', 'failed', '磁盘剩余空间不足'], ['c.csv', 'failed', '磁盘剩余空间不足']]);
    expect(kinds(calls)).not.toContain('forget');
    expect(kinds(calls)).not.toContain('commit');
  } finally { again.dispose(); }
});

test('an import refused for want of space is a clear no: its preview stays ready and is confirmed again', async () => {
  const { client, calls } = service();
  const full = Object.assign(new Error('磁盘剩余空间不足'), { code: 'disk_low', status: 409 });
  const commit = client.commit;
  client.commit = async () => { throw full; };
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
    expect(flow.snapshot().items.map(item => [item.phase, item.error])).toEqual([['ready', full.message], ['skipped', full.message]]);
    client.commit = commit;
    await flow.commit(flow.snapshot().items[0].id);
    expect(flow.snapshot().items[0].phase).toBe('done');
    expect(calls.filter(call => call[0] === 'commit')).toHaveLength(1);
  } finally { flow.dispose(); }
});

test('a file refused for want of space before it is read can be chosen again', async () => {
  const { client } = service();
  const full = Object.assign(new Error('磁盘剩余空间不足'), { code: 'disk_low', status: 409 });
  const preview = client.preview;
  client.preview = async () => { throw full; };
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
    expect(flow.snapshot().items.map(item => [item.phase, item.error])).toEqual([['failed', full.message], ['skipped', full.message]]);
    client.preview = preview;
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
    expect(lines(flow)).toEqual([['a.csv', 'done'], ['b.csv', 'done']]);
  } finally { flow.dispose(); }
});

test('what another window of the running program listed is not gone on with', async () => {
  const { client, calls } = keeping({ sameProcess: true });
  const first = open(client);
  const commit = client.commit;
  client.commit = async (...args) => { const value = await commit(...args); first.dispose(); return value; };
  await first.start();
  await first.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
  await new Promise(resolve => setTimeout(resolve, 0));
  client.commit = commit;
  calls.length = 0;
  const again = open(client);
  try { await again.start(); expect(lines(again)).toEqual([['b.csv', 'failed']]); expect(calls).toEqual([]); } finally { again.dispose(); }
});

test('a second window does not go on with a case the first one is going on with', async () => {
  const { client, calls } = keeping();
  const first = open(client);
  const commit = client.commit;
  client.commit = async (...args) => { const value = await commit(...args); first.dispose(); return value; };
  await first.start();
  await first.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
  await new Promise(resolve => setTimeout(resolve, 0));
  client.commit = commit;
  calls.length = 0;
  const locks = { request: async (_name, _options, run) => run(null) };  // held elsewhere
  const again = createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, locks });
  try { await again.start(); expect(lines(again)).toEqual([['b.csv', 'failed']]); expect(calls).toEqual([]); } finally { again.dispose(); }
});

test('files skipped behind a failed commit do not keep a later selection waiting', async () => {
  const { client, calls } = keeping();
  const flow = open(client);
  const commit = client.commit;
  client.commit = async (...args) => { if (String(args[0]).startsWith('a.csv')) throw Object.assign(new Error('合成失败'), { status: 500 }); return commit(...args); };
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
    expect(lines(flow).map(([, phase]) => phase)).toEqual(['unknown', 'skipped', 'skipped']);
    client.commit = commit;
    await flow.query?.(flow.snapshot().items[0].id).catch(() => {});
  } finally { flow.dispose(); }
  const again = open(client);
  try {
    await again.start();
    await again.append(() => [file('x.csv', 9)]);
    expect(lines(again).find(([name]) => name === 'x.csv')).toEqual(['x.csv', 'done']);
  } finally { again.dispose(); }
});

test('a file chosen again gives its older copy up before any new byte is sent', async () => {
  const { client, calls } = keeping({ full: chosen => chosen.name === 'b.csv' && chosen.size === 2 });
  const first = open(client);
  const commit = client.commit;
  client.commit = async (...args) => { const value = await commit(...args); first.dispose(); return value; };
  await first.start();
  await first.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
  await new Promise(resolve => setTimeout(resolve, 0));
  client.commit = commit;
  calls.length = 0;
  const again = open(client);
  try {
    await again.start();
    await again.append(() => [file('b.csv', 2), file('c.csv', 3)]);
    const order = kinds(calls);
    expect(calls.find(call => call[0] === 'forget')[2]).toBe(false);
    expect(calls.find(call => call[0] === 'forget')[1].length).toBe(2);
    expect(order.indexOf('forget')).toBeLessThan(order.indexOf('store'));
    expect(lines(again)).toEqual([['b.csv', 'done'], ['c.csv', 'done']]);
  } finally { again.dispose(); }
});

test('a case that cannot be edited for a moment is waited for, not taken for a file to choose again', async () => {
  const { client, calls } = keeping();
  const first = open(client);
  const commit = client.commit;
  client.commit = async (...args) => { const value = await commit(...args); first.dispose(); return value; };
  await first.start();
  await first.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
  await new Promise(resolve => setTimeout(resolve, 0));
  client.commit = commit;
  calls.length = 0;
  let refusals = 3;
  const kept = client.selections.preview;
  client.selections.preview = async entryId => { if (refusals-- > 0) throw Object.assign(new Error('当前案件不可编辑'), { code: 'case_not_editable' }); return kept(entryId); };
  const again = createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, intakeWaitMs: 1 });
  try {
    await again.start();
    expect(lines(again)).toEqual([['b.csv', 'done'], ['c.csv', 'done']]);
  } finally { again.dispose(); }
});

test('a file read straight from the window waits while the case screen reloads, then every file is imported once', async () => {
  // After each finished import the host reloads the case screen and refuses writes for a moment; nothing was sent.
  const { client, calls } = service();
  const closed = () => Object.assign(new Error('当前案件不可编辑，请等待读取完成或重新打开。'), { code: 'case_not_editable' });
  const refuse = { preview: 0, bind: 0, commit: 0 };
  for (const [name, owner] of [['preview', client], ['commit', client], ['bind', client.selections]]) {
    const real = owner[name];
    owner[name] = async (...args) => { if (refuse[name]-- > 0) throw closed(); return real(...args); };
  }
  const commit = client.commit;
  client.commit = async (...args) => { const value = await commit(...args); if (value.import_id === 'a.csv-1') Object.assign(refuse, { preview: 2, bind: 2, commit: 2 }); return value; };
  const flow = createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, intakeWaitMs: 1 });
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
    expect(lines(flow)).toEqual([['a.csv', 'done'], ['b.csv', 'done'], ['c.csv', 'done']]);
    expect(calls.filter(call => call[0] === 'commit').map(call => call[1])).toEqual(['a.csv-1', 'b.csv-2', 'c.csv-3']);
    expect(await client.selections.pending()).toEqual({ case_id: '1', items: [] });
  } finally { flow.dispose(); }
});

test.each(['preview', 'bind', 'commit'])('a case closed to writes for long is waited out: the %s is made when the screen is back, however late', async step => {
  const { client, calls } = service();
  // More refusals than any fixed number of tries would cover: the wait ends when the screen is back, not before.
  let refusals = 120;
  for (const [name, owner] of [['preview', client], ['commit', client], ['bind', client.selections]]) {
    const real = owner[name];
    owner[name] = async (...args) => { if (name === step && refusals-- > 0) throw Object.assign(new Error('当前案件不可编辑，请等待读取完成或重新打开。'), { code: 'case_not_editable' }); return real(...args); };
  }
  const flow = createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, intakeWaitMs: 1 });
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
    expect(refusals).toBeLessThan(0);
    expect(lines(flow)).toEqual([['a.csv', 'done'], ['b.csv', 'done']]);
    expect(calls.filter(call => call[0] === 'commit').map(call => call[1])).toEqual(['a.csv-1', 'b.csv-2']);
    expect(await client.selections.pending()).toEqual({ case_id: '1', items: [] });
  } finally { flow.dispose(); }
});

test.each(['preview', 'bind', 'commit'])('stopped while its %s waits for the case screen, nothing more is sent once the screen is back', async step => {
  const { client, calls } = service();
  let closed = false, waiting;
  const refused = new Promise(resolve => { waiting = resolve; });
  for (const [name, owner] of [['preview', client], ['commit', client], ['bind', client.selections]]) {
    const real = owner[name];
    owner[name] = async (...args) => { if (closed && name === step) { waiting(); throw Object.assign(new Error('当前案件不可编辑，请等待读取完成或重新打开。'), { code: 'case_not_editable' }); } return real(...args); };
  }
  const commit = client.commit;
  // The screen reloads once the first file is in: the second file's step lands there.
  client.commit = async (...args) => { const value = await commit(...args); if (value?.import_id === 'a.csv-1') closed = true; return value; };
  const tasks = new Map();
  const flow = createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, intakeWaitMs: 5,
    onTask: task => tasks.set(task.id, task.state ?? task.status ?? task.phase) });
  try {
    await flow.start();
    const done = flow.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
    await refused;
    await new Promise(resolve => setTimeout(resolve, 0)); // a click comes after the refusal has been taken in
    flow.stop();
    closed = false;
    const sent = calls.length;
    await done;
    await new Promise(resolve => setTimeout(resolve, 30));
    expect(calls.slice(sent)).toEqual([]);
    expect(calls.filter(call => call[0] === 'commit').map(call => call[1])).toEqual(['a.csv-1']);
    expect(lines(flow).map(line => line[1])).not.toContain('unknown');
    expect(lines(flow)[0]).toEqual(['a.csv', 'done']);
    // The user's stop is the only stop: nothing is reported as an unconfirmed task.
    expect(flow.snapshot().items.map(item => item.error).filter(error => /未确认/.test(error ?? ''))).toEqual([]);
    // What was never sent is not left as a task under way.
    expect([...tasks].filter(([id]) => id !== 'import:a.csv-1')).toEqual([]);
    expect(tasks.get('import:a.csv-1')).not.toBe('running');
  } finally { flow.dispose(); }
});

test('a file the reader refuses is reported to the list as unreadable, and the files after it are still imported', async () => {
  const { client, calls } = service();
  const preview = client.preview;
  client.preview = async file => { if (file.name === 'bad.csv') throw Object.assign(new Error('CSV编码无法安全识别'), { status: 400, failureKind: 'file' }); return preview(file); };
  const marked = [];
  client.selections.forget = async (ids, stopped, unreadable) => { marked.push([ids, stopped, unreadable]); return { case_id: '1', items: [] }; };
  const flow = open(client);
  try {
    await flow.start();
    await flow.upload(() => [file('bad.csv', 1), file('b.csv', 2)]);
    expect(lines(flow)).toEqual([['bad.csv', 'failed'], ['b.csv', 'done']]);
    expect(marked).toEqual([[['e0'], false, true]]);
    expect(calls.filter(call => call[0] === 'commit').length).toBe(1);
  } finally { flow.dispose(); }
});

test('a stop that comes while a preview is being listed keeps it from being committed by itself', async () => {
  const { client, calls } = service();
  let release, listing;
  const reached = new Promise(resolve => { listing = resolve; });
  const bind = client.selections.bind;
  client.selections.bind = async (...args) => { listing(); await new Promise(resolve => { release = resolve; }); return bind(...args); };
  const flow = open(client);
  try {
    await flow.start();
    const done = flow.upload(() => [file('a.csv', 1), file('b.csv', 2)]);
    await reached;
    flow.stop();
    release();
    await done;
    await new Promise(resolve => setTimeout(resolve, 10));
    expect(calls.filter(call => call[0] === 'commit')).toEqual([]);
    expect(lines(flow)).toEqual([['a.csv', 'ready'], ['b.csv', 'skipped']]);
  } finally { flow.dispose(); }
});

// ---- a preview that waits for the user ------------------------------------------------------------------------------
async function closedOnPreview(...names) {
  const base = service(), { client, calls, entries } = base, waiting = new Map(), preview = client.preview;
  client.preview = async chosen => { const value = { ...await preview(chosen), automatic: false }; waiting.set(value.import_id, value); return value; };
  const state = { available: true, stage: 'ready' };
  client.imports = async (_signal, importId) => ({ case_id: '1', items: [...waiting.values()].filter(value => value.import_id === importId).map(value => ({
    case_id: '1', import_id: value.import_id, surface: 'v1', filename: value.filename, mode: value.mode, mapping: value.mapping, stage: state.stage,
    source_available: state.available, request: { mode: value.mode, mapping: value.mapping } })) });
  client.repreview = async importId => { calls.push(['repreview', importId]); return waiting.get(importId); };
  const first = open(client);
  await first.start();
  await first.upload(() => names.map((name, index) => file(name, index + 1)));
  expect(lines(first)).toEqual(names.map(name => [name, 'ready']));
  first.stop(); first.dispose();
  calls.length = 0;
  const again = createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, editableWaitMs: 1 });
  return { ...base, client, calls, entries, state, again };
}
const settled = () => new Promise(resolve => setTimeout(resolve, 20));

test('a preview the user closed before confirming it is there again, each when its line is opened, and nothing is booked by it', async () => {
  const { client, calls, entries, again } = await closedOnPreview('a.csv', 'b.csv');
  const read = client.repreview;
  let loading = true; // the case screen refuses the first call
  client.repreview = async (...args) => { if (loading) { loading = false; throw Object.assign(new Error('当前案件不可编辑'), { code: 'case_not_editable' }); } return read(...args); };
  try {
    await again.start();
    expect(calls).toEqual([['repreview', entries[0].import_ids[0]]]);
    expect(again.snapshot().items.map(item => [item.phase, !!item.preview])).toEqual([['ready', true], ['ready', false]]);
    again.select(again.snapshot().items[1].id); await settled();
    expect(calls.slice(1)).toEqual([['repreview', entries[1].import_ids[0]]]);
    expect(again.snapshot().items[1].preview.mapping).toEqual({ amount: '交易金额' });
    expect(again.remove(again.snapshot().items[0].id)).toBe(true);
    expect(entries[0].removed).toBe(true);
  } finally { again.dispose(); }
});

test('the same file chosen again takes the place of its preview', async () => {
  const { client, entries, again } = await closedOnPreview('a.csv');
  try {
    await again.start();
    const earlier = entries[0].import_ids[0];
    await again.append(() => [file('a.csv', 1)]);
    expect(lines(again)).toEqual([['a.csv', 'ready']]);
    expect(entries).toHaveLength(1);
    expect(entries[0].import_ids).not.toEqual([earlier]);
    await again.commit(again.snapshot().items[0].id);
    expect((await client.selections.pending()).items).toEqual([]);
  } finally { again.dispose(); }
});

test.each(['original gone', 'original changed'])('without its original the line says that nothing was booked and takes the file again: %s', async reason => {
  const { client, entries, state, again } = await closedOnPreview('a.csv');
  if (reason === 'original gone') state.available = false;
  else client.repreview = async () => { throw Object.assign(new Error('原件已变化'), { status: 409, code: 'source_changed' }); };
  try {
    await again.start();
    const [item] = again.snapshot().items;
    expect([item.phase, item.importId, item.error]).toEqual(['failed', null, '尚未入账，上次的预览已失效，请重新选择这个文件。']);
    await again.append(() => [file('a.csv', 1)]);
    expect(lines(again)).toEqual([['a.csv', 'ready']]);
    expect(entries).toHaveLength(1);
  } finally { again.dispose(); }
});

test('files can be added while a preview is read again, and a stop starts no further one', async () => {
  const { client, calls, entries, again } = await closedOnPreview('a.csv', 'b.csv');
  const read = client.repreview;
  let release;
  client.repreview = async (...args) => { await new Promise(resolve => { release = resolve; }); return read(...args); };
  try {
    const started = again.start(); await settled();
    await again.append(() => [file('new.csv', 9)]);
    expect(entries).toHaveLength(3);
    expect(lines(again)).toEqual([['a.csv', 'previewing'], ['b.csv', 'ready'], ['new.csv', 'queued']]);
    release(); await started;
    expect(lines(again)).toEqual([['a.csv', 'ready'], ['b.csv', 'ready'], ['new.csv', 'ready']]);
    again.stop(); await settled();
    expect(calls.filter(call => call[0] === 'repreview')).toHaveLength(1);
  } finally { again.dispose(); }
});

test('a preview another window is at, or one submitted meanwhile, is not taken over', async () => {
  for (const [locks, stage, text] of [[{ request: async (_name, _options, run) => run(null) }, 'ready', '这个文件正在另一个窗口中处理。'], [undefined, 'done', '导入状态已变化，请从导入记录核对。']]) {
    const { client, calls, state, again } = await closedOnPreview('a.csv');
    again.dispose(); state.stage = stage;
    const flow = createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, ...(locks ? { locks } : {}) });
    try {
      await flow.start();
      expect(flow.snapshot().items.map(item => [item.phase, item.error])).toEqual([[locks ? 'ready' : 'failed', text]]);
      expect(calls).toEqual([]);
    } finally { flow.dispose(); }
  }
});

test('behind a file that was no statement a preview is still opened again', async () => {
  const { client, entries, calls, again } = await closedOnPreview('a.csv', 'b.csv');
  client.selections.store = client.selections.preview = client.selections.forget = async () => ({ case_id: '1', items: [] });
  Object.assign(entries[0], { unreadable: true, import_ids: [] });
  Object.assign(entries[1], { staged: true, interrupted: true });
  try {
    await again.start();
    again.select(again.snapshot().items[1].id); await settled();
    expect(calls).toEqual([['repreview', entries[1].import_ids[0]]]);
    expect(again.snapshot().items.map(item => item.phase)).toEqual(['failed', 'ready']);
  } finally { again.dispose(); }
});

test.each(['another line is read', 'another line is imported', 'the selected line is removed'])('the next waiting line opens although it was selected while %s', async when => {
  const { client, again } = await closedOnPreview('a.csv', 'b.csv');
  try {
    await again.start();
    const [first, second] = again.snapshot().items.map(item => item.id), read = client.repreview;
    let release;
    const held = write => async (...args) => { await new Promise(resolve => { release = resolve; }); return write(...args); };
    if (when === 'the selected line is removed') again.remove(first);
    else {
      if (when === 'another line is read') client.repreview = held(read); else client.commit = held(client.commit);
      const busy = when === 'another line is read' ? again.repreview(first) : again.commit(first);
      await settled(); again.select(second); client.repreview = read; release(); await busy;
    }
    await settled();
    expect(again.snapshot().items.find(item => item.id === second).preview?.mapping).toEqual({ amount: '交易金额' });
    expect(again.snapshot().selectedId).toBe(second);
  } finally { again.dispose(); }
});

test('a waiting line opens once the other window is closed', async () => {
  const { client, again } = await closedOnPreview('a.csv');
  again.dispose();
  let taken = true;
  const locks = { request: (_name, _options, run) => Promise.resolve(run(taken ? null : {})) };
  const flow = createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, locks });
  try {
    await flow.start();
    const [item] = flow.snapshot().items;
    expect(item).toMatchObject({ phase: 'ready', error: '这个文件正在另一个窗口中处理。', preview: null });
    taken = false; flow.select(item.id); await settled();
    expect(flow.snapshot().items[0]).toMatchObject({ error: '', preview: { mapping: { amount: '交易金额' } } });
  } finally { flow.dispose(); }
});
