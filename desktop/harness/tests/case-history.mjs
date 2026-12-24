// 已归档的会话 and 全局搜索 across cases (synthetic data only): each case keeps its conversations in its own home, and the
// settings Host finds, reads, restores and removes them there, with the case's Host running or not.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node 24.22.3> node desktop/harness/tests/case-history.mjs
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {mkdir, mkdtemp, readFile, readdir, realpath, rm, stat, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {prepareHosts, homeFor} from '../workbench/host.mjs';
import {workbenchSettings, SETTINGS_IDENTITY} from '../workbench/settings.mjs';
import {caseHomeName} from '../workbench/registry.mjs';

const root = await realpath(await mkdtemp(path.join(tmpdir(), 'fundstrace-history-')));
const cases = [1, 2, 3].map(id => ({id: String(id), created: '2026-12-0' + id + ' 08:00:00'}));
const caseRoot = path.join(root, 'cases'), homeOf = id => path.join(caseRoot, caseHomeName(id + '-' + cases[id - 1].created));
const spaceFile = id => path.join(homeOf(id), 'dsh', 'storages', 'workspace.json');
const archivedIn = async id => JSON.parse(await readFile(spaceFile(id), 'utf8')).global.archivedSessionIds;
let settings;
const running = new Set();
try {
  // In a case Host: writes conversations through upstream's own session controller and workspace registry.
  const writer = path.join(root, 'synthetic-writer.mjs');
  await writeFile(writer, `
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
const {createAssistantMessage} = await import(pathToFileURL(createRequire(process.argv[1]).resolve('@deepseek-ai/dsh-llm')).href);
export const inject = ['sessionController', 'sessions', 'workspaceRegistry'];
export function apply(ctx) {
  process.on('message', async message => {
    if (message?.type !== 'synthetic-write') return;
    try {
      const space = ctx.workspaceRegistry.list().find(w => w.path === process.cwd());
      for (const {id, title, text, answer, times = 1, archived} of message.rows) {
        await ctx.sessionController.create({sessionId: id, workspaceId: space.id});
        const {agent: {session}} = await ctx.sessionController.resolveAgent(id);
        session.append([['turn/start', {turn: 1}], ['step/start', {turn: 1, step: 1}],
          ...Array.from({length: times}, (_, i) => ['user/message', {id: i ? id.slice(8, -4) + String(1000 + i) : id.slice(8), role: 'user', source: {kind: 'user'}, content: [{type: 'text', text}]}, {surfaceOp: 'append'}]),
          ...(answer ? [['assistant/message', {turn: 1, step: 1, message: createAssistantMessage({content: [{type: 'text', text: answer}], source: {provider: 'synthetic', model: 'synthetic'}})}, {surfaceOp: 'append'}]] : []),
          ['step/end', {turn: 1, step: 1}], ['turn/end', {turn: 1, reason: {kind: 'completed'}}]]);
        await ctx.sessionController.rename({sessionId: id, title});
        await ctx.sessions.flush(session);
        if (archived) await ctx.workspaceRegistry.archiveSession(id);
      }
      process.send({type: 'synthetic-written'});
    } catch (error) { process.send({type: 'synthetic-written', error: String(error.stack)}); }
  });
}
`);
  const nothing = path.join(root, 'synthetic-nothing.mjs');
  await writeFile(nothing, 'export function apply() {}\n');
  await mkdir(path.join(root, 'data'));
  const children = new Map();
  const startHost = await prepareHosts({runtimeDir: process.env.FT_HARNESS_STAGE, nodePath: process.env.FT_HARNESS_NODE,
    settingsRoot: path.join(root, 'settings'), settingsProfile: () => settings.profile(), caseRoot, dataDir: path.join(root, 'data'), trash: async () => {}});
  settings = workbenchSettings({startHost, settingsHome: homeFor(path.join(root, 'settings'), SETTINGS_IDENTITY), idleMs: 600000});
  await settings.request('read', undefined, () => true);
  // As Main asks (main.cjs).
  const ask = async (action, scopes = cases) => {
    const result = await settings.request('history', {action, scopes, allowLink: false, homes: await startHost.homes?.(scopes) ?? []}, () => true);
    if (result.restoreIn === 'case') { await startHost.unarchive(scopes.find(s => s.id === action.caseId), action.sessionId); return {}; }
    return result;
  };
  const open = async id => {
    const caseKey = id + '-' + cases[id - 1].created;
    const host = await startHost({caseId: String(id), caseKey, identity: caseKey, signal: new AbortController().signal,
      // The place a case Host has for optional plugins (知识库查证 in the app) carries the writer.
      kb: {entry: {id: 'synthetic-writer', name: writer}, preset: {id: 'synthetic-nothing', name: nothing}, attach: child => children.set(id, child)}});
    running.add(host); host.end = async () => { running.delete(host); await host.stop(); };
    return host;
  };
  const write = async (id, rows) => {
    const child = children.get(id);
    const done = new Promise(resolve => child.on('message', message => { if (message?.type === 'synthetic-written') resolve(message); }));
    child.send({type: 'synthetic-write', rows});
    assert.equal((await done).error, undefined);
  };
  const session = () => 'session-' + randomUUID();
  const [kept, away, other, busy, long] = Array.from({length: 5}, session);
  let host = await open(1);
  await write(1, [{id: kept, title: '合成对账讨论', text: '甲公司的合成付款', answer: '助手的合成答复'}, {id: away, title: '合成归档甲', text: '旧的合成问题'},
    {id: long, title: '合成长谈', text: '反复提到', times: 60},
    ...Array.from({length: 14}, (_, i) => ({id: session(), title: '合成批量 ' + i, text: '翻页'}))]);
  await host.end();
  host = await open(2);
  await write(2, [{id: other, title: '合成归档乙', text: '另一案件的合成问题', archived: true}, {id: busy, title: '合成进行中', text: '另一案件的付款'}]);
  // 案件 2 stays open, 案件 1 is closed, 案件 3 was never opened.
  {
    const file = JSON.parse(await readFile(spaceFile(1), 'utf8'));
    file.global.archivedSessionIds = [away];
    await writeFile(spaceFile(1), JSON.stringify(file, null, 2) + '\n');
  }

  const seen = result => result.items.map(row => row.caseId + ' ' + row.title).sort();
  assert.deepEqual(seen(await ask({op: 'archived'})), ['1 合成归档甲', '2 合成归档乙'], 'archived conversations of every case');
  const search = async (query, more = {}) => {
    const items = []; let cursor, pages = 0, incomplete = false;
    do { const page = await ask({op: 'search', query, body: true, archived: false, cursor, ...more}); items.push(...page.items); incomplete ||= page.incomplete; cursor = page.next; pages++; } while (cursor);
    return {items, pages, incomplete};
  };
  assert.deepEqual(seen(await search('对账讨论')), ['1 合成对账讨论'], 'by title');
  assert.deepEqual(seen(await search('付款')), ['1 合成对账讨论', '2 合成进行中'], 'by text, in both cases');
  assert.deepEqual(seen(await search('付款', {body: false})), [], 'text only when asked');
  assert.deepEqual(seen(await search('合成归档')), [], 'archived ones only when asked');
  assert.deepEqual(seen(await search('合成归档', {archived: true})), ['1 合成归档甲', '2 合成归档乙']);
  const many = await search('翻页');
  assert.equal(new Set(many.items.map(row => row.sessionId)).size, 14);
  assert.equal(many.items.length, 14, 'each once across pages');
  assert.ok(many.pages > 1);
  const talk = (await search('反复提到')).items;
  assert.deepEqual([talk.length, new Set(talk.map(row => row.seq)).size], [60, 60], 'one long conversation goes on where the page stopped');
  assert.deepEqual(seen(await search('助手的合成答复')), ['1 合成对账讨论']);
  assert.equal(children.has(3) || await stat(homeOf(3)).then(() => true, () => false), false, 'no case was opened for it');
  // The conversation itself, and only from its own case.
  const page = await ask({op: 'read', caseId: '1', sessionId: kept});
  assert.deepEqual([page.id, page.title, page.messages.map(m => m.text)], [kept, '合成对账讨论', ['甲公司的合成付款', '助手的合成答复']]);
  await assert.rejects(ask({op: 'read', caseId: '2', sessionId: kept}));
  // A case created again under the same number does not get the earlier one's conversations.
  assert.deepEqual(seen(await ask({op: 'archived'}, [{id: '1', created: '2026-12-20 08:00:00'}])), []);
  // Reading leaves the case's files as they were.
  const digest = async folder => { const out = []; for (const entry of (await readdir(folder, {recursive: true, withFileTypes: true})).filter(e => e.isFile()))
    out.push(entry.name + createHash('sha256').update(await readFile(path.join(entry.parentPath, entry.name))).digest('hex')); return out.sort(); };
  const before = await digest(path.join(homeOf(1), 'dsh'));
  await search('翻页'); await ask({op: 'archived'});
  assert.deepEqual(await digest(path.join(homeOf(1), 'dsh')), before);

  // 取消归档: in a closed case, and in an open one through its own Host.
  await assert.rejects(ask({op: 'restoreArchived', caseId: '1', sessionId: kept}), undefined, 'not archived');
  await assert.rejects(ask({op: 'restoreArchived', caseId: '1', sessionId: other}), undefined, 'of another case');
  await ask({op: 'restoreArchived', caseId: '1', sessionId: away});
  await ask({op: 'restoreArchived', caseId: '2', sessionId: other});
  assert.deepEqual([await archivedIn(1), await archivedIn(2)], [[], []]);
  await write(2, [{id: session(), title: '合成归档丙', text: '后来的', archived: true}]);
  assert.equal((await archivedIn(2)).includes(other), false, 'the running Host knows');
  await host.end();
  host = await open(1);
  await write(1, [{id: session(), title: '合成归档丁', text: '重新打开后', archived: true}]);
  assert.equal((await archivedIn(1)).includes(away), false, 'and so does the next Host of the closed case');
  // While a Host starts, its list is not touched.
  await host.end();
  const starting = open(1);
  await new Promise(resolve => setTimeout(resolve, 300));
  await assert.rejects(startHost.unarchive(cases[0], (await archivedIn(1))[0]), {code: 'DSH_CONFLICT'});
  await (await starting).end();

  // 删除 hides it here and in the panel; the journal stays.
  const [gone] = await archivedIn(1);
  await ask({op: 'removeArchived', caseId: '1', sessionId: gone});
  assert.deepEqual(seen(await ask({op: 'archived'})), ['2 合成归档丙']);
  assert.deepEqual((await ask({op: 'removedLive', caseId: '1', created: cases[0].created})).ids, [gone]);
  await assert.rejects(ask({op: 'read', caseId: '1', sessionId: gone}));

  // A case that cannot be read does not hide the others.
  await writeFile(spaceFile(1), '{broken');
  const partly = await ask({op: 'archived'});
  assert.deepEqual([seen(partly), partly.incomplete], [['2 合成归档丙'], true]);
  const found = await search('付款');
  assert.deepEqual([seen(found), found.incomplete], [['2 合成进行中'], true]);
  console.log('case history: archived and searched across cases, open or not; restored, removed; one broken case leaves the rest');
} finally {
  for (const host of running) await host.stop().catch(() => {});
  await settings?.dispose().catch(() => {});
  await rm(root, {recursive: true, force: true});
}
