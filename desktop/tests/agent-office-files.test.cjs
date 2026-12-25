'use strict';
// Word, Excel, PowerPoint and PDF files the Agent makes. Synthetic data; the office engine is a stand-in here that
// adds up plain sums. The real one is covered by harness/tests/office-files.mjs.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const load = name => import(pathToFileURL(path.join(__dirname, '../harness/workbench', name + '.mjs')).href);

async function setup(t, folder = '验收D资料 v2 测试') {
  const [files, read, zip, paths, build] = await Promise.all(['office-files', 'office-read', 'office-zip', 'office-paths', 'office-build'].map(load));
  const base = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(), 'fundstrace-office-'))), root = path.join(base, folder);
  t.after(() => fs.rm(base, { recursive: true, force: true }));
  await fs.mkdir(root);
  const own = new Set(), engine = { wrong: null };
  const recalculate = async bytes => {
    const parts = zip.unzip(bytes);
    for (const sheet of read.readXlsx(bytes)) {
      let source = parts.get(sheet.part).toString();
      for (const cell of sheet.cells.values()) {
        const sum = /^SUM\(([A-Z]+)(\d+):\1(\d+)\)$/.exec(cell.formula ?? '');
        if (cell.formula === null) continue;
        let value = 0;
        if (sum) for (let r = +sum[2]; r <= +sum[3]; r++) { const one = sheet.cells.get(sum[1] + r); if (one && !one.text) value += Number(one.value); }
        const result = engine.wrong ?? (sum ? String(value) : null);
        source = source.replace(new RegExp(`(<c r="${cell.ref}"[^>]*?)( t="[^"]*")?>(<f>[^<]*</f>)(<v>[^<]*</v>)?</c>`),
          (_, tag, kind, f) => result === null ? `${tag} t="e">${f}<v>#DIV/0!</v></c>` : `${tag}>${f}<v>${result}</v></c>`);
      }
      parts.set(sheet.part, Buffer.from(source));
    }
    return zip.zip(parts);
  };
  const deps = (said = '', more = {}) => ({ root, said, sources: { given: said, books: '' }, own, recalculate, convert: async () => { throw new files.OfficeFileError('stub'); }, ...more });
  const cells = async name => read.readXlsx(await fs.readFile(path.join(root, name)))[0].cells;
  return { ...files, ...paths, read, zip, build, base, root, own, engine, deps, cells };
}
const table = { columns: ['日期', '收款账号', '金额'], rows: [['2025-01-02', '0012345678901234567', '890.12'], ['2025年1月3日', '6222020000000000123', '4300']], total: ['金额'] };
const asked = '把 890.12 和 4300 做成表格并合计';

test('amounts and dates are numbers, account numbers keep every digit, and the sum has its result', async t => {
  const { createOfficeFile, auditOfficeFile, root, base, deps, cells } = await setup(t);
  const made = await createOfficeFile({ file: '对账表.xlsx', sections: [{ heading: '对账', table }] }, deps(asked));
  assert.match(made.text, /已存入本案文件夹.*对账表\.xlsx[\s\S]*金额合计 5,190\.12/);
  const got = await cells('对账表.xlsx');
  assert.deepEqual(['A2', 'C2', 'C3'].map(ref => got.get(ref).text), [false, false, false]);
  assert.deepEqual([got.get('A2').value, got.get('C2').value, got.get('B2').value, got.get('B2').text], ['45659', '890.12', '0012345678901234567', true]);
  assert.match(got.get('A2').format, /yyyy/);
  assert.deepEqual([got.get('C4').formula, got.get('C4').value], ['SUM(C2:C3)', '5190.12']);
  assert.deepEqual(auditOfficeFile('对账表.xlsx', await fs.readFile(path.join(root, '对账表.xlsx'))), []);
  assert.deepEqual(await fs.readdir(base), [path.basename(root)], 'nothing beside the case folder');
});

test('a wrong sum, a formula without a result and a formula that misses rows are never saved', async t => {
  const { createOfficeFile, root, engine, deps } = await setup(t);
  const make = (rows, more = {}) => createOfficeFile({ file: 'a.xlsx', sections: [{ table: { ...table, rows, total: undefined, ...more } }] }, deps(asked + ' 5190.13'));
  await assert.rejects(make([...table.rows, ['合计', '', '5190.13']]), /按各行相加是 5190\.12/);
  await assert.rejects(make([...table.rows, ['合计', '', '=SUM(C2:C2)']]), /没有正好覆盖/);
  await assert.rejects(make([...table.rows, ['x', '', '=C2/0']]), /算不出结果|不是有效日期/);
  engine.wrong = '0';
  await assert.rejects(make(table.rows, { total: ['金额'] }), /两者不符/);
  assert.deepEqual(await fs.readdir(root), []);
});

test('amounts the person did not give are refused, and those of the books come over by the program', async t => {
  const { createOfficeFile, root, deps, cells } = await setup(t);
  const typed = createOfficeFile({ file: 'a.xlsx', sections: [{ table: { columns: ['金额'], rows: [['9999.99']] } }] }, deps('导出', { sources: { given: '导出', books: '9,999.99' } }));
  await assert.rejects(typed, /case_flows/);
  await assert.rejects(createOfficeFile({ file: 'a.xlsx', sections: [{ table: { columns: ['金额'], rows: [['123.45']] } }] }, deps('导出')), /都找不到/);
  const row = (at, money) => [at, '甲', '0001', '乙', '0002', '人民币', money, '货款', 'T1', 'a.xlsx 第 2 行', ''];
  const pages = [{ title: '全案', head: ['币种', '笔数', '合计'], sums: [['人民币', '2', '5190.12']], notes: [], count: 2, rows: [row('2025-01-02 10:00:00', '890.12')], more: true },
    { rows: [row('2025-01-03', '4300.00')], more: false }], calls = [];
  const spec = { file: '流水.xlsx', sections: [{ case_flows: { party: '甲', show: 'rows' } }] };
  await createOfficeFile(spec, deps('导出', { carry: async args => { calls.push(args); return pages[calls.length - 1]; } }));
  assert.deepEqual(calls, [{ conditions: { party: '甲' } }, { next: true }]);
  const got = await cells('流水.xlsx');
  assert.deepEqual([got.get('G2').value, got.get('G2').text, got.get('G3').value, got.get('C2').value], ['890.12', false, '4300.00', '0001']);
  await assert.rejects(createOfficeFile({ ...spec, file: 'b.xlsx' }, deps('导出', { carry: async () => ({ refused: '案件有新变化。' }) })), /案件有新变化/);
  assert.deepEqual(await fs.readdir(root), ['流水.xlsx']);
});

test('an existing file stays, a file of this conversation is written again, and text amounts can be put right', async t => {
  const { createOfficeFile, editOfficeFile, auditOfficeFile, build, root, own, deps, cells } = await setup(t);
  await fs.writeFile(path.join(root, '对账表.xlsx'), 'the person’s own');
  const make = () => createOfficeFile({ file: '对账表.xlsx', sections: [{ table }] }, deps(asked));
  assert.equal((await make()).id, '对账表 2.xlsx');
  assert.equal(await fs.readFile(path.join(root, '对账表.xlsx'), 'utf8'), 'the person’s own');
  own.clear();
  // Amounts kept as text and a sum without its result, as a script writes them.
  const words = value => ({ kind: 'text', text: value });
  await fs.writeFile(path.join(root, '坏.xlsx'), build.buildXlsx([{ name: 'S', table: { columns: [{ name: '项目', type: 'text' }, { name: '金额', type: 'text' }],
    rows: [[words('甲'), words('890.12')], [words('乙'), words('4300')], [words('合计'), { kind: 'formula', formula: 'SUM(B2:B3)' }]], totalRow: false } }]));
  assert.match(auditOfficeFile('坏.xlsx', await fs.readFile(path.join(root, '坏.xlsx'))).join(''), /2 格金额存成了文字.*没有计算结果/);
  await editOfficeFile({ file: '坏.xlsx', fix: true }, deps());
  const got = await cells('坏.xlsx');
  assert.deepEqual([got.get('B2').text, got.get('B3').value, got.get('B4').value], [false, '4300', '5190.12']);
  await editOfficeFile({ file: '坏.xlsx', changes: [{ cell: 'B3', value: '4,300.50' }] }, deps('改成 4300.50'));
  assert.equal((await cells('坏.xlsx')).get('B4').value, '5190.62');
  await assert.rejects(editOfficeFile({ file: '坏.xlsx', changes: [{ cell: 'B3', value: '777' }] }, deps('改一下')), /都找不到/);
  await assert.rejects(editOfficeFile({ file: '没有.xlsx', fix: true }, deps()), /没有找到.*坏\.xlsx/);
});

test('the format is what the name says', async t => {
  const { auditOfficeFile } = await setup(t);
  const old = Buffer.concat([Buffer.from('d0cf11e0a1b11ae1', 'hex'), Buffer.alloc(600)]);
  for (const name of ['a.pptx', 'a.docx', 'a.xlsx']) assert.match(auditOfficeFile(name, old).join(''), /旧格式或加了密码/);
  assert.match(auditOfficeFile('a.pdf', old).join(''), /不是完整的 PDF/);
  assert.match(auditOfficeFile('a.pptx', Buffer.from('text')).join(''), /不是完整的 PowerPoint/);
});

test('a file name goes to the case folder, a lookalike of its path too, and another place only when named', async t => {
  const { placeFile, OfficeFileError } = await setup(t), none = async () => false;
  for (const [p, root, home] of [[path.posix, '/tmp/张 San/验收D资料 v2/workspace', '/home/张 San'],
    [path.win32, 'C:\\Users\\张 San\\AppData\\Local\\循迹Data\\cases\\c1 验收D资料\\workspace', 'C:\\Users\\张 San']]) {
    const place = (name, said = '', folderExists = none) => placeFile(root, name, { said, p, home, folderExists });
    const at = p.join(root, '报告', '对账表A.xlsx');
    for (const name of ['报告/对账表A.xlsx', './报告/对账表A.xlsx', at, at.replace(/验收D资料/, '验收 D 资料'), at.replace(/张 San/, '张San'), at.replaceAll('\\', '/'),
      at.replace(/^(?:[A-Z]:)?[\\/]/, '').replace(/D资料/, 'D 资料')])
      assert.deepEqual([(await place(name)).file, (await place(name)).id], [at, '报告/对账表A.xlsx'], name);
    for (const name of ['../a.docx', '', 'a?.docx', 'CON.docx', '.a.docx', p.join(home, 'a.docx'), '桌面/x/../../a.docx']) await assert.rejects(place(name), OfficeFileError, name);
    const desktop = p.join(home, 'Desktop'), there = async folder => folder === desktop;
    assert.deepEqual(await place('桌面/a.docx', '存到桌面', there), { file: p.join(desktop, 'a.docx'), id: null, inside: false });
    assert.equal((await place(p.join(desktop, 'a.docx'), '放桌面上', there)).inside, false);
    await assert.rejects(place(p.join(desktop, 'a.docx'), '做个文件', there), /不在本案文件夹/);
  }
  await assert.rejects(placeFile('C:\\' + 'a'.repeat(190), '很长的名字'.repeat(6) + '.docx', { p: path.win32 }), /太长/);
});

test('no tool runs on a path that only looks like the case folder', async t => {
  const { pathObjection } = await setup(t);
  for (const [p, root] of [[path.posix, '/data/张 San/验收D资料/workspace'], [path.win32, 'C:\\Users\\张 San\\验收D资料\\workspace']]) {
    const wrong = root.replace('D资料', ' D 资料');
    assert.match(pathObjection({ file_path: p.join(wrong, 'a.md'), content: 'x' }, root, '', p), /路径抄错/);
    assert.match(pathObjection({ command: `mkdir -p "${wrong}" && python x.py` }, root, '', p), /路径抄错/);
    for (const args of [{ file_path: p.join(root, 'a.md') }, { file_path: 'a.md' }, { command: `cd "${root}" && ls` }, { file_path: 'a.md', content: wrong }, { command: 'ls /' }])
      assert.equal(pathObjection(args, root, '', p), null, JSON.stringify(args));
    assert.equal(pathObjection({ file_path: p.join(wrong, 'a.md') }, root, '存到 ' + wrong, p), null, 'named by the person');
  }
});

test('the plugin refuses detours, checks what commands leave, clears its helper scripts and corrects a false "saved"', async t => {
  const { root, build } = await setup(t), { mountOfficeFiles, unsaved } = await load('office-plugin');
  const hooks = {}, tools = {}, events = [];
  const session = { id: 's1', deriveMessages: () => messages, append: (...args) => events.push(args) }, agent = { session };
  let messages = [{ role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text: '做一份 PPT' }] }];
  const ctx = { on: (name, work) => { hooks[name] = work; }, get: () => null, tools: { register: one => { tools[one.name] = one; } },
    agents: { list: () => [agent], turnBoundaryOf: () => ({ openTurnStartSeq: 1, lastTurn: 1 }) } };
  mountOfficeFiles(ctx, { createMcpToolDefinition: (_, one) => one, isAgentLoopRequest: () => true, root });
  assert.deepEqual(Object.keys(tools), ['make_office_file', 'edit_office_file']);
  const run = async (name, args, work = async () => {}) => {
    const exec = { name, arguments: args, agent, signal: new AbortController().signal };
    const refused = await hooks['tools/pre-execute'](exec, async () => null);
    if (refused) return refused;
    await work();
    const result = { content: [], isError: false };
    return hooks['tools/post-execute'](exec, result, async () => ({ kind: 'accept' }));
  };
  assert.match((await run('write', { file_path: 'a.pptx', content: 'x' })).reason, /make_office_file/);
  assert.match((await run('pwsh', { command: '$p = New-Object -ComObject PowerPoint.Application' })).reason, /WPS/);
  assert.match((await run('write', { file_path: 'm.py', content: 'win32com.client.Dispatch("KWPP.Application") # pptx' })).reason, /WPS/);
  // A helper script goes with the answer; the person's own file of that kind stays.
  await fs.writeFile(path.join(root, 'mine.py'), 'import pptx');
  for (const name of ['create_pptx.py', 'mine.py']) await run('write', { file_path: name, content: 'import pptx' }, () => fs.writeFile(path.join(root, name), 'import pptx'));
  const old = Buffer.concat([Buffer.from('d0cf11e0a1b11ae1', 'hex'), Buffer.alloc(600)]);
  const after = await run('pwsh', { command: 'python create_pptx.py' }, () => fs.writeFile(path.join(root, '汇报.pptx'), old));
  assert.match(after.content[0].text, /程序核对：汇报\.pptx 内容不是 \.pptx/);
  assert.match((await run('skill', { name: 'office' })).content[0].text, /make_office_file/);
  const answer = async text => {
    const out = [];
    for await (const chunk of hooks['llm/stream']({ sessionId: 's1' }, async function* () {
      yield { type: 'block-start', index: 0, blockType: 'text' }; yield { type: 'text-delta', index: 0, text };
      yield { type: 'block-end', index: 0, block: { type: 'text', text } }; yield { type: 'finish', reason: { kind: 'stop' } }; })) out.push(chunk);
    assert.equal(out.at(-1).type, 'finish');
    return out.filter(one => one.type === 'text-delta').slice(1).map(one => one.text).join('');
  };
  assert.match(await answer('已生成 汇报.pptx，并保存了 总结.docx。'), /没有“总结\.docx”[\s\S]*内容不是 \.pptx/);
  assert.deepEqual((await fs.readdir(root)).sort(), ['mine.py', '汇报.pptx']);
  await fs.writeFile(path.join(root, '汇报.pptx'), build.buildPptx([{ kind: 'title', text: '好' }]));
  assert.equal(await answer('已生成 汇报.pptx。'), '');
  assert.deepEqual(unsaved('没有生成 a.docx。需要我保存为 b.docx 吗？', []), []);
  // Without the office engine nothing is saved, and the model is told so.
  const failed = await tools.make_office_file.call({ file: 'x.xlsx', sections: [{ table: { columns: ['项目'], rows: [['甲']] } }] }, { agent, signal: new AbortController().signal });
  assert.ok(failed.isError); assert.match(failed.content[0].text, /^文件没有保存/);
});
