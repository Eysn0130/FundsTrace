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

// The host reloads the case screen after every finished import and refuses writes meanwhile: nothing was sent.
const closedScreen = () => Object.assign(new Error('当前案件不可编辑，请等待读取完成或重新打开。'), { code: 'case_not_editable' });
const waiting = client => createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, editableWaitMs: 1 });

test.each(['preview', 'bind', 'commit'])('a %s that lands on the reloading case screen is made again, and every file is imported once', async step => {
  const { client, calls } = service();
  let refusals = 0;
  for (const [name, owner] of [['preview', client], ['commit', client], ['bind', client.selections]]) {
    const real = owner[name];
    owner[name] = async (...args) => { if (name === step && refusals-- > 0) throw closedScreen(); return real(...args); };
  }
  const commit = client.commit;
  // Longer than any fixed number of tries would cover: the wait ends when the screen is back, not before.
  client.commit = async (...args) => { const value = await commit(...args); if (value?.import_id === 'a.csv-1') refusals = 120; return value; };
  const flow = waiting(client);
  try {
    await flow.start();
    await flow.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
    expect(lines(flow)).toEqual([['a.csv', 'done'], ['b.csv', 'done'], ['c.csv', 'done']]);
    expect(calls.filter(call => call[0] === 'commit').map(call => call[1])).toEqual(['a.csv-1', 'b.csv-2', 'c.csv-3']);
    expect(await client.selections.pending()).toEqual({ case_id: '1', items: [] });
  } finally { flow.dispose(); }
});

test.each(['preview', 'bind', 'commit'])('stopped while its %s waits for the case screen, nothing more is sent once the screen is back', async step => {
  const { client, calls } = service();
  let closed = false, reached;
  const refused = new Promise(resolve => { reached = resolve; });
  for (const [name, owner] of [['preview', client], ['commit', client], ['bind', client.selections]]) {
    const real = owner[name];
    owner[name] = async (...args) => { if (closed && name === step) { reached(); throw closedScreen(); } return real(...args); };
  }
  const commit = client.commit;
  client.commit = async (...args) => { const value = await commit(...args); if (value?.import_id === 'a.csv-1') closed = true; return value; };
  const tasks = new Map();
  const flow = createImportWorkflow({ target: { caseId: '1', name: 'Synthetic selection' }, signal: new AbortController().signal, client, editableWaitMs: 5,
    onTask: task => tasks.set(task.id, task.status) });
  try {
    await flow.start();
    const done = flow.upload(() => [file('a.csv', 1), file('b.csv', 2), file('c.csv', 3)]);
    await refused;
    await new Promise(resolve => setTimeout(resolve, 0)); // a click comes after the refusal has been taken in
    if (step === 'commit') expect(lines(flow)[1]).toEqual(['b.csv', 'committing']);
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
    expect([...tasks]).toEqual([['import:a.csv-1', 'success']]);
  } finally { flow.dispose(); }
});
