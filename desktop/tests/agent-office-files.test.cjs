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
  const own = new Map(), engine = { wrong: null };
  const recalculate = async bytes => {
    const parts = zip.unzip(bytes);
    for (const sheet of read.readXlsx(bytes)) {
      let source = parts.get(sheet.part).toString();
      for (const cell of sheet.cells.values()) {
        const sum = /^SUM\(([A-Z]+)(\d+):\1(\d+)\)$/.exec(cell.formula ?? '');
        if (cell.formula === null) continue;
        let value = 0;
        if (sum) for (let r = +sum[2]; r <= +sum[3]; r++) { const one = sheet.cells.get(sum[1] + r); if (one && !one.text) value += Number(one.value); }
        const share = /^([A-Z]+\d+)\/(\d+)$/.exec(cell.formula);
        if (cell.formula === 'IF(1,"","x")') { source = source.replace(new RegExp(`(<c r="${cell.ref}"[^>]*?)( t="[^"]*")?>(<f>[^<]*</f>)(<v>[^<]*</v>)?</c>`), '$1 t="str">$3<v></v></c>'); continue; }
        const result = engine.wrong ?? (sum ? String(value) : share && +share[2] ? String(Number(sheet.cells.get(share[1]).value) / +share[2]) : null);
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
  assert.deepEqual(calls, [{ conditions: { party: '甲' }, named: { file: '流水' } }, { next: true }]);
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
  const { root, build } = await setup(t), { mountOfficeFiles } = await load('office-plugin'), { claims } = await load('office-claims');
  const hooks = {}, tools = {}, events = [], on = (name, work) => { const before = hooks[name]; hooks[name] = !before ? work : (...args) => work(...args.slice(0, -1), () => before(...args)); };
  const session = { id: 's1', deriveMessages: () => messages, append: (...args) => events.push(args) }, agent = { session };
  let begun = 1, messages = [{ role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text: '做一份 PPT' }] }];
  const ctx = { on, get: () => null, tools: { register: one => { tools[one.name] = one; } },
    agents: { list: () => [agent], turnBoundaryOf: () => ({ openTurnStartSeq: begun, lastTurn: 1 }) } };
  mountOfficeFiles(ctx, { createMcpToolDefinition: (_, one) => one, isAgentLoopRequest: () => true, root });
  assert.deepEqual(Object.keys(tools), ['make_office_file', 'edit_office_file', 'read_office_file']);
  const run = async (name, args, work = async () => {}) => {
    const exec = { name, arguments: args, agent, signal: new AbortController().signal };
    const refused = await hooks['tools/pre-execute'](exec, async () => null);
    if (refused) return refused;
    await work();
    const result = { content: [], isError: false };
    return hooks['tools/post-execute'](exec, result, async () => ({ kind: 'accept' }));
  };
  assert.match((await run('pwsh', { command: '$p = New-Object -ComObject PowerPoint.Application' })).reason, /WPS/);
  assert.match((await run('write', { file_path: 'm.py', content: 'win32com.client.Dispatch("KWPP.Application") # pptx' })).reason, /WPS/);
  // A helper script goes with the answer; the person's own file of that kind stays.
  await fs.writeFile(path.join(root, 'mine.py'), 'import pptx');
  for (const name of ['create_pptx.py', 'mine.py']) await run('write', { file_path: name, content: 'import pptx' }, () => fs.writeFile(path.join(root, name), 'import pptx'));
  const old = Buffer.concat([Buffer.from('d0cf11e0a1b11ae1', 'hex'), Buffer.alloc(600)]);
  const after = await run('pwsh', { command: 'python create_pptx.py' }, () => fs.writeFile(path.join(root, '汇报.pptx'), old));
  assert.match(after.content[0].text, /程序核对：汇报\.pptx 内容不是 \.pptx/);
  assert.match((await run('skill', { name: 'office' })).content[0].text, /make_office_file/);
  // Another question, whose first step calls a tool.
  const next = async () => { begun++; for await (const _ of hooks['llm/stream']({ sessionId: 's1', messages }, async function* () { yield { type: 'tool-call-delta', index: 0, name: 'pwsh' }; yield { type: 'finish', reason: { kind: 'tool-calls' } }; })) assert.ok(_); };
  const answer = async text => {
    const out = [];
    for await (const chunk of hooks['llm/stream']({ sessionId: 's1', messages }, async function* () {
      yield { type: 'block-start', index: 0, blockType: 'text' }; yield { type: 'text-delta', index: 0, text };
      yield { type: 'block-end', index: 0, block: { type: 'text', text } }; yield { type: 'finish', reason: { kind: 'stop' } }; })) out.push(chunk);
    assert.equal(out.at(-1).type, 'finish');
    return out.filter(one => one.type === 'text-delta').slice(1).map(one => one.text).join('');
  };
  assert.match(await answer('已生成 汇报.pptx，并保存了 总结.docx。'), /没有“总结\.docx”[\s\S]*内容不是 \.pptx/);
  assert.deepEqual((await fs.readdir(root)).sort(), ['mine.py', '汇报.pptx']);
  await next();
  await run('pwsh', { command: 'node 做.js' }, () => fs.writeFile(path.join(root, '汇报.pptx'), build.buildPptx([{ kind: 'title', text: '好' }])));
  assert.equal(await answer('已生成 汇报.pptx。'), '');
  await next();
  await run('pwsh', { command: 'node 做.js' }, () => fs.writeFile(path.join(root, '汇报.pptx'), build.buildPptx([{ kind: 'title', text: '合计 5 元' }])));
  assert.match(await answer('已生成 汇报.pptx，合计由公式计算并核对一致。'), /核对一致的说法不是程序核对的结果/);
  // The next question orders a file again, and the one that is there is from before.
  await next();
  assert.equal(await answer('已生成 汇报.pptx。'), '\n\n**程序核对**：这次没有生成或改动任何文件。');
  // Only what is said to be done is held against the files.
  for (const [text, files, want] of [
    ['文件已保存为 汇报.pptx，请查收。', [], '汇报.pptx'], ['已保存为 汇报.pptx，可以直接打开查看。', [], '汇报.pptx'], ['已保存为 汇报.ppt。', [], '汇报.ppt'],
    ['已根据 招行流水.xlsx 生成 报告.docx。', ['报告.docx'], ''], ['已保存到桌面：对账.xlsx', [], '对账.xlsx 别处'], ['已保存为 b.xlsx。', ['ab.xlsx'], 'b.xlsx'],
    ['文件已生成并保存到本案文件夹。', [], '无名'], ['已保存 `对账 表.xlsx`', ['对账 表.xlsx'], ''], ['没有生成 a.docx。需要我保存为 b.docx 吗？', [], ''],
    ['已生成以下文件：\n- 一.docx\n- 二.xlsx\n\n另见 三.pdf', ['一.docx'], '二.xlsx'], ['已将 a.xlsx 保存到本案文件夹', [], 'a.xlsx'], ['将 a.xlsx 保存到本案文件夹', [], ''],
    ['报告存在两处错误，文件没有问题', [], ''], ['已保存为资金报告.docx', ['资金报告.docx'], ''], ['导出失败，a.xlsx 没有生成', [], '']]) {
    const found = claims(text, files.map(name => ({ name })));
    assert.equal([...found.missing.map(one => one.name + (one.elsewhere ? ' 别处' : '')), ...(found.nameless ? ['无名'] : [])].join(), want, text);
  }
  // Without the office engine nothing is saved, and the model is told so.
  const failed = await tools.make_office_file.call({ file: 'x.xlsx', sections: [{ table: { columns: ['项目'], rows: [['甲']] } }] }, { agent, signal: new AbortController().signal });
  assert.ok(failed.isError); assert.match(failed.content[0].text, /^文件没有保存/);
});

test('columns are what their headings and values say', async t => {
  await setup(t);
  const { readTable, shown } = await load('office-values'), read = (columns, rows, more) => readTable({ columns, rows, ...more }, { formulas: true });
  const types = (columns, row) => read(columns, [row]).columns.map(one => one.type).join();
  assert.equal(types(['年份', '合同号', '发票号', '联系方式', '银行卡', '笔数', '序号', '转出', '一月'], ['2024', '20250001', '12345678', '13800001111', '6222020000000000123', '3', '1', 500000, '12,345,678.90']),
    'year,text,text,text,text,integer,integer,amount,amount');
  const year = read(['年份'], [[2024]]);
  assert.equal(shown(year.rows[0][0], 'year'), '2024');
  assert.throws(() => read(['银行卡'], [[6222020000000000123]]), /加引号写成文字/);
  assert.throws(() => read(['项目', { name: '数', type: 'text' }], [['a', '=A2+1']]), /是公式，但这一列是文字/);
  assert.throws(() => read([{ name: '占比', type: 'percent' }], [[0.5]]), /带 % 的百分数/);
  assert.deepEqual(read(['备注'], [['=见附件']]).rows[0][0], { kind: 'text', text: '=见附件' });
});

test('a total is recognised however it is written, and nothing is counted twice', async t => {
  await setup(t);
  const { readTable, plain } = await load('office-values'), read = (rows, more) => readTable({ columns: ['项目', '金额'], rows, ...more }, { formulas: true });
  for (const name of ['合 计', '合计金额', '本页合计', '总　计', '共计：', '合计（元）']) {
    assert.throws(() => read([['a', 1], ['b', 2], [name, 4]]), /按各行相加是 3/, name);
    const { rows } = read([['a', 1], ['b', 2], [name, 3]], { total: ['金额'] });
    assert.deepEqual([rows.length, rows[2][1].formula, plain(rows[2][1].value)], [3, 'SUM(B2:B3)', '3'], name);
  }
  for (const part of [['张三小计', 1], ['小 计', '=SUM(B2:B2)'], ['其中', '=SUM(B2:B2)'], ['其中', '=B2+B4']]) assert.throws(() => read([['a', 1], part, ['b', 2]], { total: ['金额'] }), /重复相加/, part[0]);
  assert.throws(() => read([['a', 1], ['小计', 1], ['合计', '=SUM(B2:B3)']]), /重复相加/);
  assert.equal(plain(read([['收入合计', 5], ['支出合计', 3], ['合计', '=SUM(B2:B3)']]).rows[2][1].value), '8', 'sums alone may be added');
});

test('results of formulas stay as the engine gives them, and a typed total is held to them', async t => {
  const { createOfficeFile, deps, cells } = await setup(t), make = (file, columns, rows) => createOfficeFile({ file, sections: [{ table: { columns, rows } }] }, deps('10 7 999'));
  await make('a.xlsx', ['项目', '数量', '均值', '备注值'], [['a', 10, '=B2/3', '=IF(1,"","x")'], ['b', 7, '=B3/3', '=IF(1,"","x")']]);
  const got = await cells('a.xlsx');
  assert.deepEqual([got.get('C2').value, got.get('D2').value, got.get('D2').text], [String(10 / 3), '', true]);
  await assert.rejects(make('b.xlsx', ['项目', '数量', '税额'], [['a', 10, '=B2/2'], ['b', 7, '=B3/2'], ['合计', '', '999']]), /合计算出 .*写的是 999/);
});

test('every second of a day is written and read back as the same time', async t => {
  const { createOfficeFile, deps, cells } = await setup(t);
  const rows = Array.from({ length: 2160 }, (_, n) => { const s = n * 40 + n % 7; return [`2025-03-${String(n % 28 + 1).padStart(2, '0')} ${[s / 3600, s / 60 % 60, s % 60].map(one => String(Math.floor(one)).padStart(2, '0')).join(':')}`]; });
  // An engine keeps fifteen digits of the fraction.
  const d = deps(''), rounded = async bytes => { const { zip, read } = { zip: await load('office-zip'), read: await load('office-read') }, parts = zip.unzip(bytes), [sheet] = read.readXlsx(bytes);
    parts.set(sheet.part, Buffer.from(parts.get(sheet.part).toString().replace(/<v>(\d+\.\d+)<\/v>/g, (_, one) => `<v>${Number(Number(one).toPrecision(15))}</v>`))); return zip.zip(parts); };
  await createOfficeFile({ file: 't.xlsx', sections: [{ table: { columns: ['时间'], rows } }] }, { ...d, recalculate: rounded });
  assert.equal((await cells('t.xlsx')).size, 2161);
});

test('numbers are found in the person’s words however they are set down, and made-up ones nowhere', async t => {
  const { createOfficeFile, deps } = await setup(t);
  let n = 0;
  const make = (said, columns, ...rows) => createOfficeFile({ file: `${++n}.xlsx`, sections: [{ table: { columns, rows } }] }, deps(said));
  for (const [said, ...money] of [['把890.12，4300做成表格', '890.12', '4300'], ['100，200，300', 100, 200, 300], ['2025-01-02,890.12,货款', '890.12'], ['[890.12,4300.5]', '4300.5'],
    ['共 -890.12', '-890.12'], ['12,345,678.90', '12345678.90'], ['1.2万', 12000]]) await make(said, ['项目', '金额'], ...money.map(one => ['a', one]));
  await assert.rejects(make('没有', ['项目', { name: '金额', type: 'number' }], ['a', '999999.99']), /都找不到/);
  await assert.rejects(make('没有', ['项目', '转出'], ['a', 500000]), /都找不到/);
  await assert.rejects(make('10', ['数量', '金额'], [10, '=88888.88+0']), /公式里写了 88888\.88/);
  await make('没有', ['项目', '笔数'], ['a', 1234]);
});

test('a changed workbook stays whole, or is not changed at all', async t => {
  const { createOfficeFile, editOfficeFile, zip, read, root, deps, cells } = await setup(t), name = path.join(root, 'a.xlsx');
  const start = async (change, book = one => one) => {
    await fs.rm(name, { force: true });
    await createOfficeFile({ file: 'a.xlsx', sections: [{ table: { columns: ['项目', '数'], rows: [['a', 100], ['b', 200], ['c', 300]], total: ['数'] } }] }, deps(''));
    const parts = zip.unzip(await fs.readFile(name)), sheet = 'xl/worksheets/sheet1.xml';
    parts.set(sheet, Buffer.from(change(parts.get(sheet).toString()))); parts.set('xl/workbook.xml', Buffer.from(book(parts.get('xl/workbook.xml').toString())));
    await fs.writeFile(name, zip.zip(parts));
  };
  const edit = (changes, said = '700') => editOfficeFile({ file: 'a.xlsx', changes }, deps(said));
  await start(one => one.replace(/<(\/?)(?=[a-zA-Z])/g, '<$1x:').replace('xmlns=', 'xmlns:x='));
  await edit([{ cell: 'B3', value: 700 }]);
  assert.equal((await cells('a.xlsx')).get('B5').value, '1100');
  assert.ok(read.tagged(zip.unzip(await fs.readFile(name)).get('xl/worksheets/sheet1.xml').toString()));
  await start(one => one.replace(/ r="[A-Z]*\d+"/g, ''));
  await edit([{ cell: 'B4', value: 700 }]);
  assert.equal((await cells('a.xlsx')).get('B5').value, '1000');
  await start(one => one.replace('</sheetData>', '</sheetData><mergeCells count="1"><mergeCell ref="A2:B2"/></mergeCells>'));
  await assert.rejects(edit([{ cell: 'B2', value: 700 }]), /合并单元格 A2:B2 里，请写到 A2/);
  await start(one => one.replace(/<f>/, '<f ref="B5:B6" t="shared" si="0">'));
  const before = await fs.readFile(name);
  await assert.rejects(edit([{ cell: 'B5', value: 700 }]), /公式和其他格共用/);
  assert.deepEqual(await fs.readFile(name), before);
  await start(one => one, one => one.replace('<bookViews>', '<workbookPr date1904="1"/><bookViews>'));
  await edit([{ cell: 'C2', value: '2025-01-02' }]);
  assert.equal((await cells('a.xlsx')).get('C2').value, String(45659 - 1462));
  // A result the engine cannot renew is taken out, not left standing.
  await start(one => one.replace(/<f>SUM\(B2:B4\)/, '<f>_xlfn.REDUCE(0,B2:B4)'));
  assert.match((await edit([{ cell: 'B3', value: 700 }])).text, /B5的公式这里算不了，旧结果已去掉/);
  assert.equal((await cells('a.xlsx')).get('B5').value, null);
  assert.match(zip.unzip(await fs.readFile(name)).get('xl/workbook.xml').toString(), /fullCalcOnLoad="1"/);
  // A heading and its amounts in one call.
  await edit([{ cell: 'D2', value: '12,345,678.90' }, { cell: 'D1', value: '金额' }, { cell: 'E1', value: '卡号' }, { cell: 'E2', value: '12345678' }], '12,345,678.90');
  const got = await cells('a.xlsx');
  assert.deepEqual([got.get('D2').text, got.get('D2').value, got.get('E2').text], [false, '12345678.90', true]);
});

test('what a person saved is never written over', async t => {
  const { createOfficeFile, editOfficeFile, root, own, deps } = await setup(t), name = path.join(root, '对账表.xlsx');
  const make = (more = {}) => createOfficeFile({ file: '对账表.xlsx', sections: [{ table }] }, { ...deps(asked), ...more });
  await make(); assert.equal((await make()).id, '对账表.xlsx', 'its own, unchanged since');
  const theirs = Buffer.concat([await fs.readFile(name), Buffer.from('x')]);
  await fs.writeFile(name, theirs);
  assert.equal((await make()).id, '对账表 2.xlsx');
  assert.deepEqual(await fs.readFile(name), theirs);
  // Saved by the person while the engine works.
  await fs.rm(name); own.clear(); await make();
  const slow = { recalculate: async bytes => { await fs.writeFile(name, theirs); return deps().recalculate(bytes); } };
  await assert.rejects(editOfficeFile({ file: '对账表.xlsx', changes: [{ cell: 'C3', value: 890.12 }] }, { ...deps(asked), ...slow }), /刚刚被别的程序改过/);
  assert.deepEqual(await fs.readFile(name), theirs);
});

test('a place outside is used only when the person puts the file there', async t => {
  const { placeFile } = await setup(t), root = 'C:\\Users\\a\\AppData\\cases\\c1 资料\\workspace';
  for (const [said, name, outside] of [['做一份 Word 文档', 'C:\\Users\\a\\Documents\\a.docx', false], ['存到我的文档', 'C:\\Users\\a\\Documents\\a.docx', true], ['把下载的流水整理一下', 'C:\\Users\\a\\Downloads\\a.docx', false],
    ['把报告放桌面', '桌面/a.docx', true], ['存到D盘', 'D:\\a.docx', true], ['存到D盘的资料文件夹', 'D:\\资料\\a.docx', true], ['存到 D:\\资料2024', 'D:\\资料\\a.docx', false], ['存到 D:\\资料2024', 'D:\\资料2024\\a.docx', true],
    ['存到 D:\\资料\\', 'D:\\资料\\a.docx', true], ['存到 \\\\srv\\share', '\\\\srv\\share\\a.docx', true], ['做个文件', 'D:\\a.docx', false]])
    assert.equal(await placeFile(root, name, { said, p: path.win32, home: 'C:\\Users\\a', folderExists: async () => true }).then(one => !one.inside, () => false), outside, said + ' ' + name);
});

test('a large sheet is looked over and put right in a moment', async t => {
  const { editOfficeFile, auditOfficeFile, build, root, deps } = await setup(t), rows = Array.from({ length: 20_000 }, (_, n) => [{ kind: 'text', text: 'T' + n }, { kind: 'text', text: `${n}.25` }]);
  const bytes = build.buildXlsx([{ name: 'S', table: { columns: [{ name: '摘要', type: 'text' }, { name: '金额', type: 'text' }], rows, totalRow: false } }]);
  await fs.writeFile(path.join(root, 'a.xlsx'), bytes);
  const started = Date.now();
  assert.match(auditOfficeFile('a.xlsx', bytes).join(''), /20000 格金额存成了文字/);
  await editOfficeFile({ file: 'a.xlsx', fix: true }, deps());
  assert.ok(Date.now() - started < 15_000, `${Date.now() - started} ms`);
});

test('cells, formulas and days are read as they are meant, part by part, and what is not read is named', async t => {
  const { createOfficeFile, root, zip, deps } = await setup(t), { readOfficeFile, viewWorkbook } = await load('office-view');
  await createOfficeFile({ file: '对账表.xlsx', sections: [{ heading: '对账', table }] }, deps(asked));
  const found = await readOfficeFile({ file: '对账表.xlsx' }, deps());
  assert.match(found.text, /“对账” 4 行[\s\S]*A2 2025-01-02 \| B2 0012345678901234567 \| C2 890\.12[\s\S]*C4 5190\.12（=SUM\(C2:C3\)）[\s\S]*已读到末尾/);
  const many = Array.from({ length: 400 }, (_, n) => ['2025-01-02', '号' + n, n + 0.25]);
  await createOfficeFile({ file: '多.xlsx', sections: [{ heading: '甲', table: { columns: ['日期', '摘要', '金额'], rows: many } }, { heading: '乙', table }] }, { ...deps(asked), sources: null });
  let args = { file: '多.xlsx' }, words = '', parts = 0;
  while (args) {
    const { text } = await readOfficeFile(args, deps()), next = /sheet:"([^"]+)"、from:"(\d+)"/.exec(text);
    words += text; assert.ok(++parts < 30);
    if (next && parts === 1) assert.match(text, /还没读的工作表：乙/);
    args = next && { file: '多.xlsx', sheet: next[1], from: next[2] };
  }
  for (let n = 0; n < 400; n++) assert.ok(words.includes(`C${n + 2} ${n}.25`));
  const parts2 = zip.unzip(await fs.readFile(path.join(root, '对账表.xlsx')));
  parts2.set('xl/workbook.xml', Buffer.from(parts2.get('xl/workbook.xml').toString().replace('</sheets>', '<sheet name="走势图" sheetId="9" r:id="rId99"/></sheets>')));
  assert.match(viewWorkbook(zip.zip(parts2)).unread.join(), /走势图.*没有读/);
  await fs.writeFile(path.join(root, '合同.pdf'), 'x');
  const reader = async one => { assert.deepEqual([one.kind, one.from], ['.pdf', [2, 3600]]); return { items: [['第 2 页', '乙方：张三']], next: [3, 0], total: 3, unit: '页', unread: ['第 2 页有图片'] }; };
  assert.match((await readOfficeFile({ file: '合同.pdf', from: '2.3600' }, { ...deps(), words: reader })).text, /乙方：张三[\s\S]*from:"3"[\s\S]*没有读到的内容：第 2 页有图片。.*不能猜/);
  await assert.rejects(readOfficeFile({ file: '没有.pdf' }, deps()), /没有找到.*合同\.pdf/);
});

test('a file is called missing only when this answer says it was made, and it is not there', async t => {
  await setup(t);
  const { claims } = await load('office-claims'), files = ['报告.docx', '对账表.xlsx'].map(name => ({ name })), missing = said => claims(said, files).missing.map(one => one.name).join();
  for (const said of ['已保存 报告.docx。', '已导出 报告.docx。', '已创建 报告.docx', '已写入 报告.docx。', '已生成 对账表.xlsx 和 报告.docx。', '已生成Word文档 报告.docx', '已生成 报告.docx（根据 招行.xlsx 和 建行.xlsx）。',
    '已在 报告.docx 中写入 招行.xlsx 的合计。', '附件 合同.pdf 由张三创建。', '合同.pdf 生成于 2024 年，已读完。', '银行出具的 证明.pdf 已保存在知识库中。',
    '按照流水.xlsx生成了报告。', '按报告.docx生成了汇总。', '从报告.docx导出了汇总。', '用报告.docx生成了汇总。', '对报告.docx生成了汇总。', '已制作报告.docx并保存到本案文件夹。', '已用Word制作报告.docx并保存。', '已用流水.csv制作报告.docx并保存。', '通过报告.docx生成了汇总。', '已根据流水.xlsx生成报告。', '已根据流水.xlsx和对账.xlsx生成报告。', '已把 流水.xlsx 转成 报告.docx 并保存。', '报告.docx 的内容已保存。']) assert.equal(missing(said), '', said);
  for (const said of ['已生成 汇总.xlsx。', '已保存 报告.docx 和 汇总.xlsx。', '根据 招行.xlsx 已生成 汇总.xlsx。', '汇总.xlsx 已保存到本案文件夹。', '已生成名为“汇总.xlsx”的表格。', '已生成名为 汇总.xlsx 的 Excel 文件，存入本案文件夹。',
    '已把 流水.xlsx 转成 汇总.xlsx 并保存。', '已由程序生成 汇总.xlsx。']) assert.equal(missing(said), '汇总.xlsx', said);
  for (const name of ['数据报告.docx', '对比报告.docx', '工作报告.docx', '视频制作报告.docx', 'PPT制作报告.docx', '按月汇总.xlsx', '对比表.xlsx', '从业人员名单.xlsx']) assert.equal(missing(`已生成 ${name}。`), name);
  for (const said of ['针对账单.xlsx生成了报告。', '已对账单.xlsx生成了汇总表格。', '用账单.xlsx生成了报告。']) assert.deepEqual(claims(said, [{ name: '账单.xlsx' }]).missing, [], said);
  assert.deepEqual(claims('对账单.xlsx 已生成。', [{ name: '账单.xlsx' }]).missing.map(one => one.name), ['对账单.xlsx']);
  for (const name of ['费用报告.docx', '核对报告.docx', '信用报告.docx']) assert.equal(missing(`${name} 已生成。`), name);
});

test('a workbook is read to its last sheet, with amounts as Office shows them and what stands beside the cells', async t => {
  const { build, root, zip, deps } = await setup(t), { readOfficeFile } = await load('office-view');
  const sheet = name => ({ name, table: { columns: [{ name: '项目', type: 'text' }, { name: '金额', type: 'amount' }], rows: [[{ kind: 'text', text: 'a' }, { kind: 'decimal', value: { units: 435n, scale: 2 } }]], totalRow: false } });
  const parts = zip.unzip(build.buildXlsx([sheet('甲'), sheet('乙')])), first = 'xl/worksheets/sheet1.xml';
  parts.set(first, Buffer.from(parts.get(first).toString().replace('>4.35<', '>4.3499999999999996<')));
  parts.set('xl/worksheets/_rels/sheet1.xml.rels', Buffer.from('<Relationships><Relationship Id="r1" Target="../comments1.xml"/><Relationship Id="r2" Target="../drawings/drawing1.xml"/></Relationships>'));
  parts.set('xl/comments1.xml', Buffer.from('<comments><commentList><comment ref="B2"><text><r><t>实际为 50</t></r></text></comment></commentList></comments>'));
  parts.set('xl/drawings/drawing1.xml', Buffer.from('<xdr:wsDr><xdr:pic></xdr:pic></xdr:wsDr>'));
  await fs.writeFile(path.join(root, 'a.xlsx'), zip.zip(parts));
  const { text } = await readOfficeFile({ file: 'a.xlsx', sheet: '甲' }, deps());
  assert.match(text, /B2 4\.35\n批注：B2 实际为 50\n“甲”已读到末尾。后面还有工作表：乙。[\s\S]*没有读到的内容：“甲”有 1 个图片/);
  await assert.rejects(readOfficeFile({ file: 'a.xlsx', from: '2' }, deps()), /请同时写 sheet/);
});

test('amounts said in words are known, and the last row is held to the rows above it', async t => {
  const { createOfficeFile, deps } = await setup(t);
  const make = (said, columns, rows) => createOfficeFile({ file: '表.xlsx', sections: [{ heading: '表', table: { columns, rows } }] }, deps(said));
  for (const [said, value] of [['借给李四五万元', '50000'], ['借了三千块', '3000'], ['人民币伍万元整', '50000'], ['三万五千二百元', '35200'], ['1.25万元', '12500'], ['一亿二千万', '120000000'],
    ['壹万贰仟叁佰肆拾伍元陆角柒分', '12345.67'], ['八百九十元五角', '890.5'], ['12元5分', '12.05'], ['借给李四五万元五分利', '50000'], ['二十万元三分之一归张三', '200000']]) await make(said, ['借款人', '借款金额'], [['张三', value]]);
  await assert.rejects(make('借给李四五万元', ['借款人', '借款金额'], [['张三', '60000']]), /找不到/);
  await assert.rejects(make('100 200 350', ['项目', '金额'], [['a', '100'], ['b', '200'], ['本月合计', '350']]), /合计写的是 350/);
  assert.match((await make('100 200 300', ['项目', '金额'], [['a', '100'], ['b', '200'], ['本月合计', '300']])).text, /合计公式的结果等于各行相加。这些金额没有和本案流水核对/);
  for (const rows of [[['期初余额', '1000'], ['转入合计', '500']], [['最大单笔', '50000'], ['转入合计', '120000']]]) await make('1000 500 50000 120000', ['项目', '金额'], rows);
  await make('3万元', ['项目', '金额（万元）', '备注（万元）'], [['a', '3', ''], ['b', '', '无']]);
  await make('12500元', ['项目', '金额（元）', '金额（万元）'], [['a', '12500', '=B2/10000']]);
  assert.doesNotMatch((await make('100 200', ['项目', '金额'], [['a', '100'], ['b', '200']])).text, /核对一致/);
});

test('a heading of an Excel table changes in both places, and never to one that is taken or in use', async t => {
  const { editOfficeFile, build, root, zip, deps } = await setup(t), file = path.join(root, 'a.xlsx');
  const columns = ['名称', '金额', '税'].map((name, c) => ({ name, type: c ? 'amount' : 'text' })), cell = units => ({ kind: 'decimal', value: { units, scale: 0 } });
  const parts = zip.unzip(build.buildXlsx([{ name: 'S', table: { columns, rows: [[{ kind: 'text', text: 'a' }, cell(5n), cell(1n)]], totalRow: false } }]));
  parts.set('xl/worksheets/_rels/sheet1.xml.rels', Buffer.from('<Relationships><Relationship Id="r1" Target="../tables/table1.xml"/></Relationships>'));
  parts.set('xl/tables/table1.xml', Buffer.from('<table ref="A1:C2"><tableColumns>' + columns.map((one, n) => `<tableColumn id="${n + 1}" name="${one.name}"/>`).join('') + '</tableColumns></table>'));
  const start = zip.zip(parts), edit = async (...changes) => { await fs.writeFile(file, start); await editOfficeFile({ file: 'a.xlsx', changes: changes.map(([cell, value]) => ({ cell, value })) }, deps()); };
  const names = async () => [...zip.unzip(await fs.readFile(file)).get('xl/tables/table1.xml').toString().matchAll(/name="([^"]+)"/g)].map(one => one[1]).join();
  await assert.rejects(edit(['C1', '金额']), /不重复/); assert.deepEqual(await fs.readFile(file), start);
  await assert.rejects(edit(['B1', '金额'], ['C1', '金额']), /不重复/);
  await edit(['B1', '税'], ['C1', '金额']); assert.equal(await names(), '名称,税,金额');
  await edit(['A1', '项目']); assert.equal(await names(), '项目,金额,税');
  const sheet = parts.get('xl/worksheets/sheet1.xml').toString();
  parts.set('xl/worksheets/sheet1.xml', Buffer.from(sheet.replace('</row></sheetData>', '<c r="D2"><f>SUM(T1[金额])</f><v>5</v></c></row></sheetData>')));
  await fs.writeFile(file, zip.zip(parts));
  await assert.rejects(editOfficeFile({ file: 'a.xlsx', changes: [{ cell: 'B1', value: '数额' }] }, deps()), /有公式用到列名/);
});

// ---- what the Windows test found ---------------------------------------------
const BOOKS = { title: '付款方：林合成', head: ['付款方', '收款方', '币种', '笔数', '合计'], notes: ['其中 1 组待核。'], count: 7, rows: [], more: false,
  sums: [['林合成（2 个账户）', '周样本', 'CNY', '3', '120000.00'], ['林合成（2 个账户）', '吴样本', 'CNY', '2', '50000.00'], ['林合成（2 个账户）', '郑样本', 'CNY', '2', '14000.00']] };
const PAYEES = { columns: ['收款方', '笔数', '金额'], rows: [['周样本', '', ''], ['吴样本', '', ''], ['郑样本', '', '']], total: ['笔数', '金额'] };
const flows = (more = {}) => ({ sources: { given: '', books: '合计 184,000.00', asked: [{ party: '林合成' }] }, carry: async () => BOOKS, ...more });

test('the words of a file cannot count the confirmed and the open payments otherwise than the program', async t => {
  const { createOfficeFile, deps } = await setup(t), notes = ['已确认 6 笔 CNY 176,000.00，待认定 1 笔 CNY 8,000.00。'];
  const make = text => createOfficeFile({ file: '往来.docx', sections: [{ heading: '往来', text, case_flows: { payer: '林合成', show: 'sums' } }] },
    deps('把林合成的付款写成 Word 说明', flows({ carry: async () => ({ ...BOOKS, notes }) })));
  for (const text of ['其中 2 笔待认定。', '待认定 2 笔，已确认 6 笔。', '已确认 7 笔。', '待认定 6 笔。', '待认定两笔。', '未确认 6 笔。', '还有 6 笔没有认定。', '不确定的 6 笔。']) await assert.rejects(make(text), /不一致/, text);
  await assert.rejects(make('待认定 176,000.00 元。'), /不一致|找不到/);
  await assert.rejects(make('已确认 6 笔，其中 1 笔待认定，请核对原件。'), /^Error: stub$/);  // The words are right, and it goes on to the engine.
});

test('a table on the case has its amounts from the program, also where the model left them empty', async t => {
  const { createOfficeFile, root, read, deps, cells } = await setup(t), said = '把林合成的付款按收款方汇总，做成 Excel 表，保存为 付款汇总.xlsx';
  const make = (table, more) => createOfficeFile({ file: '付款汇总.xlsx', sections: [{ heading: '付款汇总', table }] }, deps(said, flows(more)));
  const made = await make(PAYEES), got = await cells('付款汇总.xlsx');
  assert.deepEqual(['B2', 'C2', 'C3', 'C4', 'B5', 'C5'].map(ref => got.get(ref).value), ['3', '120000.00', '50000.00', '14000.00', '7', '184000.00']);
  assert.match(made.text, /184,000\.00[\s\S]*由程序从本案流水取得/);
  assert.match(JSON.stringify([...read.readXlsx(await fs.readFile(path.join(root, '付款汇总.xlsx')))[1].cells.values()]), /数据范围：付款方：林合成.*待核/s);
  // Typed right, with a total row of its own: the same file.
  await make({ ...PAYEES, total: undefined, rows: [['周样本', '3', '120,000.00'], ['吴样本', 2, 50000], ['郑样本', '', ''], ['合计', '', '=SUM(C2:C4)']] });
  assert.equal((await cells('付款汇总.xlsx')).get('C5').value, '184000.00');
  // Anything that does not agree, line by line and as a whole, is not saved, and the model is told what to write.
  const rows = PAYEES.rows;
  for (const [table, more] of [
    [{ ...PAYEES, rows: rows.slice(0, 2) }], [{ ...PAYEES, rows: [...rows, ['钱样本', '', '']] }], [{ ...PAYEES, rows: [rows[0], rows[0], rows[1]] }],
    [{ ...PAYEES, rows: [['周样本', '3', '14000.00'], ...rows.slice(1)] }], [{ ...PAYEES, rows: [['周样本', '9', ''], ...rows.slice(1)] }],
    [{ ...PAYEES, total: undefined, rows: [['周样本', '', ''], ['张三', '', '']] }],
    [PAYEES, { carry: async () => ({ ...BOOKS, sums: [...BOOKS.sums, ['林合成', '周样本', 'USD', '1', '5.00']] }) }],
    [{ ...PAYEES, columns: ['收款方', '付款金额', '退款金额'] }]])
    await assert.rejects(make(table, more), /"case_flows":\{"party":"林合成","show":"sums"\}/, JSON.stringify(table));
  await assert.rejects(make(PAYEES, { carry: async () => ({ refused: '没有查到流水。' }) }), /换成 case_flows，条件照/);
  // Every line of the program's stands under words that mean it, or nothing is filled in.
  const line = (payer, payee, money, kind = 'CNY') => [payer, payee, kind, '1', money], from = sums => ({ carry: async () => ({ ...BOOKS, sums }) }), mine = '林合成（2 个账户）';
  const single = (columns, row) => ({ columns, rows: [row] });
  for (const [table, more] of [
    [{ ...PAYEES, columns: ['收款方', '笔数', '金额（万元）'] }], [single(['姓名', '金额（元）'], ['周样本', '']), from([line(mine, '周样本', '5000.00', 'USD')])],
    [{ columns: ['姓名', '付款金额'], rows: [['周样本', ''], ['郑样本', '']], total: ['付款金额'] }, from([line(mine, '周样本', '120000.00'), line('郑样本', mine, '14000.00')])],
    [{ columns: ['姓名', '金额'], rows: [['周样本', ''], ['郑样本', '']] }, from([line(mine, '周样本', '120000.00'), line('郑样本', mine, '14000.00')])],
    ...['日期', '月份', '摘要', '收款账号', '备注'].map(name => [single(['收款方', name, '金额'], ['周样本', '2025-01-02', '']), from([line(mine, '周样本', '120000.00')])]),
    [single(['姓名', '本方', '金额'], ['钱样本', '林合成', '']), from([line(mine, '周样本', '120000.00')])],
    [single(['收款方', '金额'], ['华样公司（上海）', '']), from([line(mine, '华样公司（北京）', '9.00')])], [single(['收款方', '金额'], ['华样公司', '']), from([line(mine, '华样公司（北京）', '9.00')])],
    [{ ...PAYEES, rows: rows.slice(0, 2), total: undefined }], [{ columns: ['收款方', '笔数', '交易次数', '金额'], rows: rows.map(row => [...row, '']) }],
    // Noughts and headings of other words are as empty; no question before it makes no difference.
    [single(['收款方', '付款数额'], ['周样本', 0])], [single(['收款方', '累计付款'], ['周样本', '']), { sources: { given: '', books: '', asked: [] } }],
    [single(['收款方', { name: '金额', type: 'text' }], ['周样本', '待补充']), { carry: undefined }], [{ ...PAYEES, rows: rows.map(([name]) => [name, 0, 0]) }, { carry: undefined }],
    [PAYEES, { last: '按上次的模板，把林合成的付款做成 Excel 表', carry: undefined }], [PAYEES, { last: '做成 Excel 表，不要留空', carry: undefined }], [PAYEES, { last: '把林合成 2025 年 1 月的付款做成 Excel' }]])
    await assert.rejects(make(table, more), /没有写数[\s\S]*case_flows/, JSON.stringify(table));
  await make({ ...PAYEES, rows: rows.map(([name]) => [name, 0, '0.00']) });
  assert.equal((await cells('付款汇总.xlsx')).get('C5').value, '184000.00');
  for (const [table, more] of [
    [{ columns: ['摘要', '金额'], rows: [['货款', ''], ['工资', '']], total: ['金额'] }, { carry: async () => ({ ...BOOKS, head: ['摘要', ...BOOKS.head], sums: [['货款', ...line(mine, '周样本', '120000.00')], ['工资', ...line('郑样本', mine, '14000.00')]] }) }],
    ...['把林合成三月份的付款做成 Excel 表', '把林合成上半年的付款做成 Excel 表', '第一季度付款'].map(last => [PAYEES, { last }]),
    [{ ...PAYEES, rows: rows.map(([name]) => [name, 0, 0]) }, { carry: undefined, said: '付款中 10,000 元以上的，09:00 以后' }], [{ ...PAYEES, rows: rows.map(([name]) => [name, 0, 0]) }, { carry: undefined, sources: null }]])
    await assert.rejects(make(table, more), /没有写数/, JSON.stringify([table, more]));
  // The books come first: a 零 or 0 in the question, or a word of the model's own, stands for no amount.
  const zeros = { ...PAYEES, rows: rows.map(([name]) => [name, 0, 0]) }, filler = word => ({ ...PAYEES, columns: ['收款方', '笔数', { name: '金额', type: 'text' }], rows: rows.map(([name]) => [name, '', word]) });
  for (const last of ['把林合成的零星付款做成 Excel 表', '把林合成付款中金额大于 0 的做成 Excel 表', '利率按 0% 算，做成 Excel 表']) {
    await make(zeros, { last }); assert.equal((await cells('付款汇总.xlsx')).get('C5').value, '184000.00', last);
    await assert.rejects(make({ ...zeros, rows: zeros.rows.slice(1) }, { last }), /没有写数/, last);
  }
  for (const word of ['由程序填写', '（待填）', '详见流水', 'TBD']) { await make(filler(word)); await assert.rejects(make({ ...filler(word), rows: filler(word).rows.slice(1) }), /没有写数/, word); }
  for (const last of ['做成 Excel 表，避免重复', '把未归还的借款做成 Excel 表']) await assert.rejects(make(zeros, { last, carry: undefined, sources: { given: '', books: '', asked: [] } }), /没有写数/, last);
  for (const last of ['2025-01-01 至 2025-03-31 的付款', '2025.3 的付款', '20250101 到 20250331', '过去三个月的付款', 'Q1 的付款', '春节前后的付款']) await assert.rejects(make(PAYEES, { last }), /when/, last);
  for (const last of ['表里的金额都是 0，重新做一份 Excel 表', '金额不要写 0，把林合成的付款做成 Excel 表', '把林合成未结清的借款做成 Excel 表', '看看还清了没有，把还款做成 Excel 表', '没有付款的月份写 0', '林合成不欠钱了吗，做成 Excel 表'])
    for (const more of [{ carry: undefined, sources: { given: '', books: '', asked: [] } }, { carry: undefined }]) await assert.rejects(make(zeros, { last, ...more }), /没有写数/, last);
  for (const last of ['把林合成单笔 5 万元以上的付款做成 Excel 表', '超过三千元的付款', '10,000 元（含）以上的付款', '单笔 5 万元及以上', '5 万块以上的付款', '1 万元至 5 万元之间的付款', '金额 >50000 的付款', '一共有几笔 5 万元以上的付款', '总共 5 万元以上的付款有哪些', '一共付了多少 5 万元以上的', '一共有哪些超过 5 万元的付款', '一共收到多少大于 50000 元的', '合计超过 10 万元的收款方里单笔 5 万元以上的', '单笔超过三千的付款', '超过 500 的付款', '大于等于 5000 的付款', '5000 到 8000 的付款', '不到 1000 的付款']) {
    await assert.rejects(make(PAYEES, { last }), /at_least/, last);
    await make(PAYEES, { last, sources: { ...flows().sources, asked: [{ party: '林合成', at_least: '50000' }] } });
  }
  for (const last of ['和借款一起做成 Excel 表', '付款至少 3 笔的收款方', '金额大于 0 的付款', '付款不到 10 笔的收款方', '写一份不少于 1000 字的说明，附付款表', '合计超过 10 万元的收款方', '金额用万元表示', '一共付了 17 万元', '收款和付款一块做成 Excel']) await make(PAYEES, { last });
  await assert.rejects(make(PAYEES, { last: '做成 Excel 表', recent: '单笔 5 万元以上付给了谁\n做成 Excel 表' }), /at_least/);
  // A nought is the person's where they said so of the name beside it, whatever was read for an earlier question.
  const own = { columns: ['姓名', '欠款金额'], rows: [['张三', 0], ['李四', 0]] }, unread = { given: '', books: '周样本 120000.00', asked: [] };
  for (const last of ['去掉 0 元的记录，把林合成的付款做成 Excel 表', '把没有欠条的付款做成 Excel 表', '金额怎么都成了 0 元，再做一份',
    '把周样本、吴样本和郑样本未结清的借款做成 Excel 表', '看看周样本、吴样本、郑样本还清了没有，做成 Excel 表', '周样本、吴样本和郑样本都没有结清', '周样本、吴样本、郑样本的金额都是 0，不对，再做一份',
    ...['还清了没', '是不是还清了', '结清情况', '没有按时还清', '结清日期', '金额都是 0，有误', '都是 0，请核实', '付款，缺的补 0', '付款，保留小数点后 0 位', '的金额都是 0，改一下', '的金额都是 0，请改过来', '的金额都是 0，按流水更新', '的金额都是 0 元，换成真实金额', '付款，查不到的写 0'].map(one => `周样本、吴样本、郑样本${one}，做成 Excel 表`)]) await assert.rejects(make(zeros, { last, carry: undefined, sources: unread }), /没有写数/, last);
  for (const last of ['张三和李四的欠款都是 0 元，做成 Excel 表', '张三李四都结清了，欠款写 0', '张三李四都不欠钱了，分别列出']) assert.match((await make(own, { last, carry: undefined, sources: unread })).text, /付款汇总\.xlsx/, last);
  assert.match((await make({ columns: ['项目', '金额'], rows: [['交通费', 120], ['住宿费', 0]] }, { last: '交通费 120，住宿费 0，做成 Excel 表', carry: undefined, sources: { ...unread, given: '交通费 120，住宿费 0' } })).text, /付款汇总\.xlsx/);
  await assert.rejects(make({ columns: ['月份', '收款方', '金额'], rows: [['2025年1月', '周样本', 0], ['2025年2月', '周样本', 0]] }, { last: '周样本每月的付款都是 0 元', carry: undefined, sources: unread }), /没有写数/);
  await assert.rejects(make(PAYEES, { last: '做成 Excel 表', recent: '三月份付了谁\n做成 Excel 表' }), /when/);
  // The person's own tables: words under a heading of money, noughts said in words, a form to fill in.
  const mineOwn = (last, columns, rows) => createOfficeFile({ file: '自己的.xlsx', sections: [{ table: { columns, rows } }] }, deps(last, { last }));
  await mineOwn('张三靠工资，李四靠经营', ['姓名', { name: '收入来源', type: 'text' }], [['张三', '工资'], ['李四', '经营']]);
  await mineOwn('甲方承担运费', ['项目', { name: '费用承担', type: 'text' }], [['运费', '甲方']]); await mineOwn('价款用银行转账', ['合同', { name: '价款支付方式', type: 'text' }], [['A', '银行转账']]);
  await mineOwn('张三工资5000，李四6000，两人都没有迟到', ['姓名', '工资金额', '迟到次数'], [['张三', 5000, 0], ['李四', 6000, 0]]);
  await mineOwn('张三和李四都不欠钱了', ['姓名', '欠款金额'], [['张三', 0], ['李四', 0]]); await mineOwn('做一个费用报销单模板 Excel', ['项目', '金额'], [['交通费', ''], ['住宿费', '']]);
  // Two readings with two answers.
  let turn = 0;
  await assert.rejects(make(PAYEES, { ...flows(), sources: { ...flows().sources, asked: [{ party: '林合成' }, { party: '林合成', when: '2025年' }] },
    carry: async () => turn++ ? { ...BOOKS, sums: BOOKS.sums.map(one => [...one.slice(0, 4), '1.00']) } : BOOKS }), /case_flows/);
  // Before anything was read, and with no word on the books, a sum of nothing is refused all the same.
  await assert.rejects(make(PAYEES, { sources: { given: '', books: '', asked: [] } }), /没有写数，合计会得 0/);
  assert.deepEqual((await fs.readdir(root)).sort(), ['付款汇总.xlsx', '自己的.xlsx']);
  // A form to fill in by hand is one.
  await createOfficeFile({ file: '登记.xlsx', sections: [{ table: { columns: ['姓名', '金额'], rows: [['周样本', '']] } }] }, deps('', { last: '做一张空白登记表', sources: { given: '', books: 'x', asked: [] } }));
});

test('a sum over empty cells is named in a file made another way', async t => {
  const { auditOfficeFile, build } = await setup(t), words = text => ({ kind: 'text', text });
  const book = value => build.buildXlsx([{ name: 'S', table: { columns: [{ name: '收款方', type: 'text' }, { name: '金额', type: 'amount' }],
    rows: [[words('周样本'), value], [words('合计'), { kind: 'formula', formula: 'SUM(B2:B2)', value: { units: 0n, scale: 0 }, raw: '0' }]], totalRow: true } }]);
  assert.match(auditOfficeFile('a.xlsx', book({ kind: 'blank' })).join(''), /B3 的合计加的都是空格子/);
  assert.deepEqual(auditOfficeFile('a.xlsx', book({ kind: 'decimal', value: { units: 0n, scale: 0 } })), []);
});

test('a deck has the pages that were asked for, each with a title of its own', async t => {
  const { slidesOf } = await load('office-build'), { createOfficeFile, pagesAsked, root, read, deps } = await setup(t);
  for (const [text, want] of [['做成两页 PowerPoint，保存为 付款汇报.pptx', 2], ['PPT 做 3 页', 3], ['一个十二页的幻灯片', 12], ['把第2页PPT改一下', null], ['不超过5页的PPT', null], ['PPT 5页以内', null], ['2025年的PPT', null], ['做PPT', null], ['做一份 PowerPoint，里面放两张表', null], ['PPT 附 3 张截图', null], ['做 PPT，讲合同前3页的内容', null], ['做个PPT，放一张汇总表', null], ['三张幻灯片', 3], ['做个PPT，共 5 页', 5], ['PPT 两页', 2], ['做成 PPT，要 3 页', 3], ['PPT，内容分 3 页', 3], ['做成 PPT，最后要一页总结', null], ['做成 PPT，收款和付款各要一页', null], ['做成 PPT，每个对方要一页', null],
    ['做成 PPT，再写一份 Word 报告，要 2 页', null], ['PPT 不要 3 页，要 5 页', null], ['把付款做成 PPT，每个收款方做一页 PPT', null], ['PPT 一页一个收款方', null], ['做成 PPT，再加一页幻灯片写总结', null], ['PPT 要 3 页，每页一个对方', 3], ['把 Word 报告做成 3 页 PPT', 3], ['PPT，封面要 1 页，内容 3 页', null], ['做成 PPT 和 Word，Word 要 3 页', null], ['做 PPT，合同有 3 页要讲', null], ['PPT 分 2 部分，每部分 3 页', null], ['5到8页的PPT', null], ['给 PPT 加 1 页', null], ['做 PPT，另写一份 3 页 Word', null]]) assert.equal(pagesAsked(text), want, text);
  const section = (heading, text, more) => ({ heading, text, ...more }), pdf = async () => { throw Error('printed'); };
  const last = '把林合成的付款做成两页 PowerPoint，保存为 付款汇报.pptx', make = sections => createOfficeFile({ file: '付款汇报.pptx', title: '付款汇报', sections }, deps(last, flows({ last, convert: pdf })));
  await assert.rejects(make([section('甲', '一'), section('乙', '二'), section('丙', '三')]), /用户要 2 页，sections 要正好写 2 节/);
  await assert.rejects(make([section('第一页', '付款概况\n共三个收款方。'), section('第二页：明细', '', { case_flows: { party: '林合成' } })]), /printed/, 'two slides came back as asked and go on to the engine');
  const blocks = [{ kind: 'over', text: '付款汇报' }, { kind: 'heading', text: '付款概况' }, { kind: 'text', text: '共三个。' }, { kind: 'text', text: '数据范围' },
    { kind: 'table', table: { columns: [{ name: 'a', type: 'text' }], rows: Array.from({ length: 8 }, () => [{ kind: 'text', text: 'x' }]) } }, { kind: 'heading', text: '说明' }, { kind: 'text', text: '无' }];
  const slides = slidesOf(blocks);
  assert.deepEqual(slides.map(one => [one.over, one.heading, one.text, one.table?.rows.length]), [['付款汇报', '付款概况', '共三个。\n数据范围', 8], [undefined, '说明', '无', undefined]]);
  assert.equal(slidesOf([{ kind: 'heading', text: '空' }, ...blocks.slice(1)]).length, 3, 'a heading alone keeps its slide');
  assert.deepEqual(await fs.readdir(root), []); assert.ok(read);
});

test('an existing file becomes a PDF in one call, and what cannot be turned is said at once', async t => {
  const { editOfficeFile, CannotTurn, build, root, deps } = await setup(t);
  await fs.writeFile(path.join(root, '借款合同.docx'), build.buildDocx([{ kind: 'text', text: '甲方：周样本' }]));
  await assert.rejects(editOfficeFile({ file: '借款合同.docx', save_as: '借款合同.pdf', changes: [{ find: '甲', replace: '乙' }] }, deps()), /不能同时改内容/);
  const calls = [];
  await assert.rejects(editOfficeFile({ file: '借款合同.docx', save_as: '借款合同.pdf' }, deps('', { convert: async (...args) => { calls.push(args.slice(1)); return Buffer.from('%PDF-'); } })), CannotTurn);
  assert.deepEqual(calls, [['docx', 'pdf']]);
  for (const [file, save_as] of [['a.pdf', 'a.docx'], ['a.doc', 'a.pdf'], ['借款合同.docx', 'a.xlsx']]) await assert.rejects(editOfficeFile({ file, save_as }, deps()), CannotTurn);
  assert.deepEqual(await fs.readdir(root), ['借款合同.docx']);
});

test('which words order a file', async () => {
  const { ordersFile } = await load('office-case');
  for (const text of ['把林合成的付款按收款方汇总，做成 Excel 表，保存为 付款汇总.xlsx', '用 office 技能新建 付款明细.xlsx', '把付款情况做成两页 PowerPoint，保存为 付款汇报.pptx', '把 借款合同.docx 转成 PDF', '把借款合同.docx里的甲方改成李四',
    '导出成 Excel', '把 890.12 和 4300 写成报告，存为 docx', '用脚本做一份 PPT 文件', '把台账文件里的 4300 改成 4300.50', '能不能把明细导出为Excel？', '把付款明细给我一份 Excel', '给我一个 PDF', '要一份 Word 版', '来一份付款台账 xlsx', '帮我列个 Excel 表格', '用 PPT 展示付款情况', '写一份 Word 往来说明，保存为 往来说明.docx', '不要写成 PDF，做成 Word 文件', '做 PPT', '合同转 PDF', '把付款明细放到 Excel 里', '别忘了保存为 Word 文件']) assert.ok(ordersFile(text), text);
  for (const text of ['文件 报告.pdf 里写了什么', '林合成一共付了多少钱', '借款合同.docx 里甲方是谁', '总结一下 借款合同.docx', '合同里怎么写的', '这份 PDF 讲了什么', '本案文件有哪些', '报告里说了什么', '不用生成文件，直接告诉我付了多少', '先不要导出 Excel，说一下合计', '别做成表格，一句话说明', '林合成转给周样本的钱和合同文件对得上吗', '汇总一下这个表格的金额', '银行导出的表格是否完整', '借款合同文件更新过，重新核对金额', '用 PDF 里的合同核对林合成的付款', '放在 Excel 里的明细核对一下', '帮我做 PDF 的摘要']) assert.ok(!ordersFile(text), text);
});

test('only what this answer made is told of, and no file of a person is ever removed', async t => {
  const { root, build } = await setup(t), { mountOfficeFiles } = await load('office-plugin'), { turnFiles } = await load('office-case');
  const hooks = {}, tools = {}, on = (name, work) => { const before = hooks[name]; hooks[name] = !before ? work : (...args) => work(...args.slice(0, -1), () => before(...args)); };
  let begun = 1, messages = [];
  const session = { id: 's9', deriveMessages: () => messages, append: () => {} }, agent = { session }, signal = new AbortController().signal, file = name => path.join(root, name);
  const kit = work => async ({ source, ...rest }) => { const out = path.join(root, '..', 'out-' + Math.random()); await fs.writeFile(out, work(rest)); return { path: out }; };
  const pdf = (await load('office-files')), blank = Buffer.from('%PDF-1 0 obj');
  const ctx = { on, get: () => ({ convertTo: kit(() => blank), recalculate: async ({ source }) => { const out = path.join(root, '..', 'calc'); await fs.writeFile(out, (await source.read()).bytes); return { path: out }; } }),
    tools: { register: one => { tools[one.name] = one; } }, agents: { list: () => [agent], turnBoundaryOf: () => ({ openTurnStartSeq: begun, lastTurn: 1 }) } };
  mountOfficeFiles(ctx, { createMcpToolDefinition: (_, one) => one, isAgentLoopRequest: () => true, root }); assert.ok(pdf);
  const ask = text => { begun++; messages = [{ role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text }] }]; return answer(null); };
  const answer = async text => {
    const out = [];
    for await (const chunk of hooks['llm/stream']({ sessionId: 's9', messages }, async function* () {
      if (text === null) yield { type: 'tool-call-delta', index: 0, name: 'x' }; else yield { type: 'text-delta', index: 0, text };
      yield { type: 'finish', reason: { kind: text === null ? 'tool-calls' : 'stop' } }; })) out.push(chunk);
    return out.filter(one => one.type === 'text-delta').slice(1).map(one => one.text).join('');
  };
  const run = async work => { const exec = { name: 'bash', arguments: { command: 'x' }, agent, signal }; await hooks['tools/pre-execute'](exec, async () => null); await work(); await hooks['tools/post-execute'](exec, { content: [], isError: false }, async () => ({ kind: 'accept' })); };
  const docx = text => build.buildDocx([{ kind: 'text', text }]), sheet = name => tools.make_office_file.call({ file: name, sections: [{ table: { columns: ['姓名'], rows: [['甲']] } }] }, { agent, signal });
  // A command renames the only copy; a person saves beside it; a result has 中间 or 临时 in its name.
  await fs.writeFile(file('台账.docx'), docx('一'));
  await ask('整理一下 Word 文件'); await run(async () => { await fs.rename(file('台账.docx'), file('台账中间版本.docx')); await fs.writeFile(file('临时用电合同.docx'), docx('二')); }); await answer('好了。');
  await ask('把中间账户的往来做成 Excel 表'); assert.ok(!(await sheet('中间账户往来.xlsx')).isError); await tools.edit_office_file.call({ file: '中间账户往来.xlsx', save_as: '中间账户往来.pdf' }, { agent, signal });
  assert.match(await turnFiles.get('s9').words(), /^文件已存好：中间账户往来\.xlsx/); assert.equal(await answer('已保存。'), '');
  for (const name of ['台账中间版本.docx', '临时用电合同.docx', '中间账户往来.xlsx']) await fs.access(file(name));
  // A copy on the way to a PDF goes once the PDF is there; without one it is all there is.
  await ask('把合同转成 PDF'); await sheet('合同临时.xlsx'); await tools.edit_office_file.call({ file: '合同临时.xlsx', save_as: '合同.pdf' }, { agent, signal }); await answer('好。');
  await assert.rejects(fs.access(file('合同临时.xlsx'))); await fs.access(file('合同.pdf'));
  await ask('把纪要转成 PDF'); await sheet('纪要临时.xlsx'); assert.ok((await tools.edit_office_file.call({ file: '纪要临时.doc', save_as: '纪要.pdf' }, { agent, signal })).isError); await answer('没有转成。'); await fs.access(file('纪要临时.xlsx'));
  // What a person saves meanwhile, a file put back as it was, and a kept former version are no result of the answer.
  await ask('把付款做成 Excel 表，保存为 付款.xlsx'); await fs.writeFile(file('别的.docx'), docx('三'));
  const former = await fs.readFile(file('临时用电合同.docx'));
  await run(async () => { await fs.writeFile(file('临时用电合同.docx'), former); await fs.writeFile(file('报告（保存前-a0ab4e37cf4c）.docx'), former); });
  assert.match(await turnFiles.get('s9').missing(), /还没有做出来/); assert.match(await answer('好的。'), /这次没有生成或改动任何文件/);
  // Another tool left the file elsewhere: that is a file, too.
  await ask('把付款做成 Excel 表，保存为 付款.xlsx'); (await load('file-results')).savedOutside.set(session, Date.now());
  assert.equal(await turnFiles.get('s9').missing(), null); assert.equal(await turnFiles.get('s9').words(), ''); assert.equal(await answer('好的。'), ''); (await load('file-results')).savedOutside.delete(session);
  // A text file is a file, but not the one that was asked for.
  const note = async () => { const exec = { name: 'write', arguments: { file_path: '说明.txt', content: 'x' }, agent, signal }; await hooks['tools/pre-execute'](exec, async () => null); await fs.writeFile(file('说明.txt'), 'x'); await hooks['tools/post-execute'](exec, { content: [], isError: false }, async () => ({ kind: 'accept' })); };
  await ask('新建文件 说明.txt'); await note(); assert.equal(await turnFiles.get('s9').missing(), null); assert.equal(await answer('已创建文件。'), '');
  await ask('把付款做成 Excel 表'); await note(); assert.match(await turnFiles.get('s9').missing(), /还没有做出来/); assert.match(await answer('好的。'), /这次没有做成 Word、Excel、PPT 或 PDF 文件。/);
  // So is a script that was asked for; what was to be deleted is gone; a folder is no file.
  await ask('写一个 Python 脚本文件 统计.py'); await run(async () => { await fs.writeFile(file('统计.py'), 'print(1)'); }); assert.equal(await turnFiles.get('s9').missing(), null); assert.equal(await answer('已创建文件。'), '');
  await fs.writeFile(file('旧.docx'), docx('旧'));
  await ask('把 旧.docx 删掉'); await run(async () => { await fs.rm(file('旧.docx')); }); assert.equal(await turnFiles.get('s9').missing(), null); assert.equal(await answer('已删除。'), '');
  await fs.writeFile(file('旧.docx'), docx('旧'));
  await ask('把 旧.docx 转成 PDF，再删掉 Word'); await run(async () => { await fs.rm(file('旧.docx')); }); assert.match(await answer('好的。'), /这次没有做成 Word/);
  for (const [text, work] of [['做一份付款 Excel 表，去掉重复的流水', async () => { await run(() => fs.writeFile(file('临时脚本.py'), '1')); await run(() => fs.rm(file('临时脚本.py'))); }],
    ['把付款整理成 Excel 表，删掉重复的', async () => { await run(() => fs.writeFile(file('临时脚本.py'), '1')); await run(() => fs.rm(file('临时脚本.py'))); }],
    ['做一份新的付款 Excel 表，把 旧.docx 删掉', async () => { await fs.writeFile(file('旧.docx'), docx('旧')); await run(() => fs.rm(file('旧.docx'))); }],
    ['把 付款.csv 做成 Excel 表', () => run(() => fs.writeFile(file('付款.csv'), '1'))], ['把 说明.txt 改好，做成 Word', note], ['生成新文件 汇总.xlsx，把 旧.docx 删掉', async () => { await fs.writeFile(file('旧.docx'), docx('旧')); await run(() => fs.rm(file('旧.docx'))); }], ['根据 付款.csv 生成文件 汇总.xlsx', () => run(() => fs.writeFile(file('付款.csv'), '12'))],
    ...['生成 付款.csv 和 汇总.xlsx', '做一份 Excel 表和一份 付款.csv', '生成 Excel 表并把流水存为 付款.csv', '生成 Excel 表并把脚本旁的流水存为 付款.csv', '做一份 Excel 表汇总 付款.csv 里的流水', '根据 付款.csv 生成一个名为 汇总.xlsx 的文件', '生成 付款.csv 和名为 汇总.xlsx 的文件', '做一份 Excel 的付款表和一份 付款.csv'].map((text, n) => [text, () => run(() => fs.writeFile(file('付款.csv'), '123' + 'x'.repeat(n)))])]) {
    await ask(text); await work(); assert.match(await turnFiles.get('s9').missing(), /还没有做出来/, text); assert.match(await answer('好的。'), /这次没有做成 Word/, text);
  }
  for (const [text, name] of [['把这个 Excel 的内容整理成 说明.txt 文件', '说明.txt'], ['创建一个 说明.txt 文档', '说明.txt'], ['写一份文档 说明.md', '说明.md'], ['做一个表格 付款.csv', '付款.csv'], ['写一个生成 Excel 的脚本 统计.py', '统计.py']]) {
    await ask(text); await run(() => fs.writeFile(file(name), text)); assert.equal(await turnFiles.get('s9').missing(), null, text); assert.equal(await answer('好的。'), '', text);
  }
  await ask('新建一个文件夹 资料'); assert.equal(await turnFiles.get('s9').missing(), null);
  await ask('把付款做成 Excel 表'); await run(async () => { await fs.writeFile(file('做表.py'), 'print(1)'); }); assert.match(await answer('好的。'), /这次没有做成 Word/);
  // A word added while the turn runs takes nothing back.
  await ask('做一份 Excel 表'); await sheet('表一.xlsx'); messages = [...messages, { ...messages[0], id: 'later', content: [{ type: 'text', text: '保存为 Excel 就好' }] }]; await answer(null);
  assert.equal(await answer('已保存 表一.xlsx。'), '');
  // Said to agree with the books, by nobody that looked.
  for (const [text, wrong] of [['已与本案流水核对，完全一致。', true], ['经核对，数据准确无误。', true], ['与流水一致。', true], ['请自行核对无误后使用。', false], ['已保存。', false], ['已转好，金额与原文件核对一致。', false], ['已与本案流水核对一致，金额无误，原文件没有变。', true], ['已改好，重新打开核对，其他内容一致。', false]]) {
    await ask('在 台账中间版本.docx 末尾补上金额，保存为 Word');
    await run(() => fs.writeFile(file('说明' + Math.random() + '.docx'), docx('共 5 元')));
    assert.equal(/不是程序核对的结果/.test(await answer(text)), wrong, text);
  }
  await ask('把甲方改成李四，存为 Word'); await run(() => fs.writeFile(file('无金额.docx'), docx('甲方：李四'))); assert.equal(await answer('已改好，数据核对无误。'), '');
});

// The payments of the second Windows test: 林合成 paid 184,000.00 in five payments and received 200,000.00 in one.
const PAID = [['周测试', '100000.00'], ['周测试', '28000.00'], ['丙测试商行', '30000.00'], ['丙测试商行', '20000.00'], ['戊样例', '6000.00']];
const LIN = '林合成（2 个账户）';
function books(calls = [], { side = 'payer', kinds = ['CNY'] } = {}) {
  const row = (payer, payee, money, at, kind = 'CNY') => [`2025-03-0${at} 10:00:00`, payer, '0001', payee, '0002', kind, money, '货款', 'T' + at, 'a.xlsx 第 2 行', ''];
  const page = (title, sums, rows) => ({ title, head: ['付款方', '收款方', '币种', '笔数', '合计'], sums, notes: [], count: rows.length, rows, more: false });
  const paid = { conditions: { payer: '林合成' } }, got = { conditions: { payee: '林合成' } };
  const answers = {
    payer: () => page('付款方：林合成', kinds.flatMap(kind => [[LIN, '周测试', kind, '2', '128000.00'], [LIN, '丙测试商行', kind, '2', '50000.00'], [LIN, '戊样例', kind, '1', '6000.00']]),
      kinds.flatMap(kind => PAID.map(([payee, money], at) => row(LIN, payee, money, at + 1, kind)))),
    payee: () => page('收款方：林合成', [['钱样例', LIN, 'CNY', '1', '200000.00']], [row('钱样例', LIN, '200000.00', 6)]) };
  return async args => {
    calls.push(args);
    if (args.against) return { against: args.against.filter(one => Number(one) === (side === 'payer' ? 200000 : 184000)) };
    const way = args.conditions.payer ? 'payer' : args.conditions.payee ? 'payee' : null;
    if (args.each) return answers[way]();
    if (side === null) return { refused: '方向不明。', split: [{ name: '林合成付出', ...paid }, { name: '林合成收进', ...got }] };
    return way === side ? answers[way]() : { refused: '方向反了。', right: (side === 'payer' ? paid : got).conditions };
  };
}
const SUMMED = '把林合成的付款按收款方汇总，做成 Excel 表，保存为 付款汇总.xlsx，最后一行是合计。';
const SINGLE = '用 office 技能新建 付款明细.xlsx，列出林合成的每笔付款：时间、收款方、金额，最后一行合计，保存到本案文件夹。';

test('a file holds the direction, the columns and the total of the request, whatever the model fills in', async t => {
  const { createOfficeFile, root, read, deps } = await setup(t);
  const make = async (last, sections, options, file = 'x.xlsx') => {
    const made = await createOfficeFile({ file, sections }, deps(last, { last, carry: books([], options), sources: { given: last, books: '读过 200,000.00 和 184,000.00', asked: [{ payee: '林合成' }] } }));
    return { made, sheets: read.readXlsx(await fs.readFile(path.join(root, file))).map(sheet => { const rows = []; for (const [ref, cell] of sheet.cells) { const [, column, at] = /^([A-Z]+)(\d+)$/.exec(ref); (rows[at - 1] ??= [])[column.charCodeAt(0) - 65] = cell.value; } return { name: sheet.name, rows }; }) };
  };
  const wrong = { payee: '林合成' }, right = { payer: '林合成' };
  for (const flows of [wrong, right]) {
    const { sheets: [summed] } = await make(SUMMED, [{ heading: '汇总', case_flows: flows }]);
    assert.equal(summed.rows.length, 5); assert.deepEqual(summed.rows.at(-1).slice(-2), ['5', '184000.00']);
    assert.ok(!JSON.stringify(summed.rows).includes('200000'));
    // Headings alone, a total of nothing, the payments on another sheet: all of it comes to stand on the one sheet.
    for (const sections of [[{ heading: '付款', case_flows: flows }], [{ heading: '付款', table: { columns: ['时间', '收款方', '金额'], rows: [] } }, { heading: '明细', case_flows: flows }],
      [{ heading: '付款', table: { columns: ['时间', '收款方', '金额'], rows: [['合计', '', '=SUM(C2:C2)']] } }], [{ heading: '付款', case_flows: { ...flows, show: 'sums' } }, { heading: '再来', case_flows: flows }]]) {
      const { made, sheets } = await make(SINGLE, sections), [{ rows }] = sheets, tables = sheets.filter(one => JSON.stringify(one.rows).includes('周测试'));
      assert.equal(tables.length, 1, JSON.stringify(sheets));
      assert.deepEqual(rows[0], ['时间', '收款方', '金额']); assert.equal(rows.length, 7);
      assert.deepEqual(rows.slice(1, 6).map(row => row.slice(1)), PAID); assert.deepEqual([rows[6][0], rows[6][2]], ['合计', '184000.00']);
      // What is told of the file is what was read back from it.
      assert.deepEqual(made.holds.tables.map(one => [one.columns, one.rows.length, one.total]), [[['时间', '收款方', '金额'], 6, true]]);
      assert.match(JSON.stringify(made.holds.tables[0].rows.at(-1)), /184,?000\.00/);
    }
  }
  const { sheets: [got] } = await make('把林合成的收款按付款方汇总成 Excel 表', [{ case_flows: right }], { side: 'payee' });
  assert.deepEqual([got.rows.length, got.rows.at(-1).at(-1)], [3, '200000.00']);
  // No direction in the request: both, each under its name.
  const { sheets: both } = await make('把林合成的流水按对方汇总做成 Excel', [{ heading: '流水', case_flows: wrong }], { side: null });
  assert.deepEqual(both.slice(0, 2).map(one => [one.name, one.rows.at(-1).at(-1)]), [['林合成付出', '184000.00'], ['林合成收进', '200000.00']]);
  // Two currencies are never added up together.
  const { sheets: two } = await make(SUMMED, [{ case_flows: right }], { kinds: ['CNY', 'USD'] });
  assert.deepEqual(two.slice(0, 2).map(one => one.rows.at(-1).at(-1)), ['184000.00', '184000.00']); assert.ok(two[0].name.includes('CNY') && two[1].name.includes('USD'));
  // Text of the other direction does not get into a report on payments.
  const report = '把林合成的付款情况写成一份 Word 报告，保存为 付款报告.docx';
  await assert.rejects(make(report, [{ heading: '付款', text: '另收到 200,000.00 元。', case_flows: right }], {}, '付款报告.docx'), /200,000\.00 元”是相反方向/);
  // The amounts asked for pass this check, and the stand-in for the converter is reached.
  await assert.rejects(make(report, [{ heading: '付款', text: '共付出 184,000.00 元。', case_flows: wrong }], {}, '付款报告.docx'), /^Error: stub$/);
});

test('columns, kind, name and number of files are read from the request', async () => {
  const { columnsAsked, kindAsked, nameAsked, severalAsked, plainName } = await load('office-asked'), names = text => columnsAsked(text)?.map(([name]) => name) ?? null;
  assert.deepEqual(names('金额,原件位置'), ['金额', '原件位置']);
  assert.equal(kindAsked('金额,原件位置'), 'rows');
  assert.equal(names('不需要原件位置'), null);
  assert.deepEqual(names(SINGLE), ['时间', '收款方', '金额']); assert.equal(names(SUMMED), null);
  assert.equal(names('列出时间、收款方、金额、备注'), null); assert.equal(names('不要时间、摘要'), null);
  assert.deepEqual([SUMMED, SINGLE, '林合成的付款做成表'].map(kindAsked), ['sums', 'rows', null]);
  assert.deepEqual([SUMMED, SINGLE, '把 a.xlsx 里的付款做成表'].map(nameAsked), ['付款汇总.xlsx', '付款明细.xlsx', null]);
  assert.deepEqual([SUMMED, SINGLE, '做一份 Word 和一份 Excel', '每个人一份 Excel'].map(severalAsked), [false, false, true, true]);
  assert.deepEqual(['付款明细 2.xlsx', '付款明细（2）.xlsx', '付款明细.xlsx'].map(plainName), Array(3).fill('付款明细.xlsx'));
});

test('one row with every cell in a list of its own is that row, and its amounts still come from the books', async t => {
  const { createOfficeFile, root, deps, cells } = await setup(t), columns = [{ name: '项目' }, { name: '内容' }, { name: '备注' }];
  const made = (file, table, more = {}) => createOfficeFile({ file, sections: [{ heading: '汇总', table, ...more }] }, deps('把林合成的付款做成 Excel', { carry: books(), sources: { given: '把林合成的付款做成 Excel', books: '读过 184,000.00', asked: [{ payer: '林合成' }] } }));
  await made('a.xlsx', { columns, rows: [['样例项目'], ['合成内容'], ['已核对']] });
  const got = await cells('a.xlsx');
  assert.deepEqual(['A2', 'B2', 'C2'].map(ref => got.get(ref)?.value), ['样例项目', '合成内容', '已核对']);
  // Fewer or more lists than columns can be read in more than one way.
  for (const rows of [[['样例项目'], ['合成内容']], [['样例项目'], ['合成内容'], ['已核对'], ['另一项'], ['其他'], ['待核']]]) await assert.rejects(made('b.xlsx', { columns, rows }), /有 1 格，列名有 3 个/);
  const money = [{ name: '项目' }, { name: '笔数' }, { name: '金额（元）', type: 'amount' }];
  const { holds } = await made('c.xlsx', { columns: money, rows: [['林合成付出'], [5], [184000]] }, { case_flows: { payer: '林合成', show: 'sums' } });
  assert.match(JSON.stringify(holds.tables), /184,?000/); assert.doesNotMatch(JSON.stringify(holds.tables), /林合成付出/);
  assert.deepEqual((await fs.readdir(root)).sort(), ['a.xlsx', 'c.xlsx']);
});

test('a section about receipts, payments or transfers between the own accounts has those and no others', async t => {
  const { createOfficeFile, deps } = await setup(t), last = '把资金情况做成 Excel，写明收入、付出和本方账户之间互转。';
  const line = (payer, payee, money, at) => [`2025-03-0${at} 10:00:00`, payer, '0001', payee, '0002', 'CNY', money, '货款', 'T' + at, 'a.xlsx 第 2 行', ''];
  const page = rows => ({ title: '本方', head: ['付款方', '收款方', '币种', '笔数', '合计'], sums: rows.map(row => [row[1], row[3], 'CNY', '1', row[6]]), notes: [], count: rows.length, rows, more: false });
  const inside = line('甲', '乙', '70.00', 1), paid = [inside, line('甲', '赵样例', '500.00', 2)], got = [inside, line('钱样例', '乙', '900.00', 3)];
  const calls = [], carry = async args => {
    calls.push(args);
    const { payer, payee } = args.conditions;
    if (args.inside) return page([inside]);
    if (!args.each && (payer || payee)) return { refused: '用户没有说明是付还是收。', split: [{ name: '本方付出', conditions: { payer: '本方' } }, { name: '本方收进', conditions: { payee: '本方' } }] };
    return page(payer ? paid : payee ? got : [...paid, got[1]]);
  };
  const make = async sections => (await createOfficeFile({ file: 'x.xlsx', sections }, deps(last, { last, carry }))).holds.tables.map(one => one.rows.map(row => row.find(cell => /^\d[\d,]*\.00$/.test(cell)))).map(one => one.slice(0, -1).sort());
  const inn = { heading: '本方收入明细', case_flows: { payee: '本方', show: 'rows' } }, out = { heading: '本方付出明细', case_flows: { payer: '本方', show: 'rows' } }, own = { heading: '本方账户之间互转', case_flows: { show: 'rows' } };
  assert.deepEqual(await make([inn, out, own]), [['70.00', '900.00'], ['500.00', '70.00'], ['70.00']]);
  assert.deepEqual(calls.at(-1), { conditions: {}, each: true, inside: true });
  // One direction alone is no answer to both: then the other stands beside it, as before.
  assert.deepEqual(await make([inn]), [['500.00', '70.00'], ['70.00', '900.00']]);
});

test('a question is still known after the conversation was shortened in its own turn', async () => {
  const { turnMessages, wordsOf } = await load('office-plugin');
  const user = (id, text, kind = 'user') => ({ id, role: 'user', source: { kind }, content: [{ type: 'text', text }] });
  const call = (id, name, args) => ({ id, role: 'assistant', content: [{ type: 'tool-call', id: 'c' + id, name, arguments: JSON.stringify(args) }] });
  const answer = (id, text) => ({ role: 'tool', toolCallId: 'c' + id, content: [{ type: 'text', text }] });
  const before = user('u1', '旧的一问'), asked = user('u2', '做成 Excel，写明2026年3月的收入'), gone = user('u3', '撤回的话'), read = call('a1', 'mcp__fundstrace__case_db_summary', { when: '2026年3月' }), told = answer('a1', '共 8 笔');
  const point = user('k', 'checkpoint', 'compact-checkpoint'), later = call('a2', 'make_office_file', {}), done = answer('a2', '已存入');
  const log = [
    { type: 'user/message', data: before }, { type: 'turn/start', data: {} }, { type: 'user/message', data: asked }, { type: 'user/message', data: gone },
    { type: 'user/message', data: user('r', '本条提问未发送。', 'fundstrace-canvas-withdrawn'), surfaceOp: { op: 'replace' }, sourceEventSeqs: [3] },
    { type: 'assistant/message', data: { message: read } }, { type: 'tool/result', data: { message: told } },
    { type: 'user/message', data: point, surfaceOp: { op: 'replace' }, sourceEventSeqs: [0, 2, 4, 5, 6] },
    { type: 'assistant/message', data: { message: later } }, { type: 'tool/result', data: { message: done } }];
  const session = { seq: log.length, eventAt: seq => log[seq], deriveMessages: () => [point, later, done] };
  assert.equal(wordsOf(session.deriveMessages()).last, '');
  const all = turnMessages(session, 1), words = wordsOf(all);
  assert.deepEqual(all.map(one => one.id ?? one.toolCallId), ['k', 'u2', 'r', 'a1', 'ca1', 'a2', 'ca2']);
  assert.equal(words.last, '做成 Excel，写明2026年3月的收入'); assert.match(words.sources.books, /共 8 笔/); assert.deepEqual(words.sources.asked, [{ when: '2026年3月' }]);
  assert.doesNotMatch(words.said, /撤回的话|旧的一问/);
  // Nothing shortened, or a turn that is over: the conversation as it stands.
  assert.deepEqual(turnMessages({ ...session, deriveMessages: () => [asked] }, 1), [asked]);
  assert.deepEqual(turnMessages(session, null), [point, later, done]);
});

test('a question back, a time or a limit left out is never written down as an answer', async t => {
  const { createOfficeFile, root, deps } = await setup(t), once = new Set();
  const make = (last, flows, carry, more) => createOfficeFile({ file: 'x.xlsx', sections: [{ case_flows: flows }] }, deps(last, { last, carry, ...more }));
  const both = books([], { side: null });
  const half = refusal => async args => args.each && args.conditions.payer ? refusal : both(args);
  await assert.rejects(make('把林合成的往来款做成 Excel', {}, half({ refused: '核对条件：往来款。' })), /核对条件/);
  assert.deepEqual(await fs.readdir(root), []);
  assert.match(JSON.stringify((await make('把林合成的往来款做成 Excel', {}, half({ refused: '没有查到。', empty: true }))).holds), /林合成付出：没有查到/);
  for (const [last, word] of [['把林合成2025年3月3日以后的付款做成 Excel', '时间'], ['林合成单笔3万元以上的付款做成 Excel', '单笔金额']]) {
    const more = { once: what => !once.has(what) && !!once.add(what) };
    await assert.rejects(make(last, { payer: '林合成' }, books(), more), new RegExp(`用户说到了${word}`));
    // Left out again, the file says so itself.
    assert.match(JSON.stringify((await make(last, { payer: '林合成' }, books(), more)).holds.said), new RegExp(`${word}没有作为条件`));
    const given = await make(last, { payer: '林合成', ...(word === '时间' ? { when: '2025-03-03 以后' } : { at_least: '30000' }) }, books());
    assert.doesNotMatch(JSON.stringify(given.holds.said), /没有作为条件/);
  }
});

test('files of two kinds and one for each person are made, and a second try takes the place of the first', async t => {
  const { root } = await setup(t), { mountOfficeFiles } = await load('office-plugin');
  const tools = {}, signal = new AbortController().signal, session = { id: 's12', deriveMessages: () => messages, append: () => {} }, agent = { session };
  let begun = 1, messages = [];
  const copy = async ({ source }) => { const out = path.join(root, '..', 'calc'); await fs.writeFile(out, (await source.read()).bytes); return { path: out }; };
  mountOfficeFiles({ on: () => {}, get: () => ({ recalculate: copy, convertTo: copy }), tools: { register: one => { tools[one.name] = one; } },
    agents: { list: () => [agent], turnBoundaryOf: () => ({ openTurnStartSeq: begun, lastTurn: 1 }) } }, { createMcpToolDefinition: (_, one) => one, isAgentLoopRequest: () => true, root });
  const ask = async text => { begun++; for (const name of await fs.readdir(root)) await fs.rm(path.join(root, name)); messages = [{ role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text }] }]; };
  const make = async (file, who) => { const made = await tools.make_office_file.call({ file, sections: [{ table: { columns: ['姓名'], rows: [[who]] } }] }, { agent, signal }); return made.isError ? made.content[0].text : 'ok'; };
  const kept = async () => (await fs.readdir(root)).sort();
  await ask('把付款做成 Excel，一人一份');
  assert.equal(await make('付款_1.xlsx', '甲'), 'ok'); assert.match(await make('付款_2.xlsx', '乙'), /确实要几个文件/); assert.equal(await make('付款_2.xlsx', '乙'), 'ok');
  assert.deepEqual(await kept(), ['付款_1.xlsx', '付款_2.xlsx']);
  await ask('把付款保存为 付款明细.xlsx');
  assert.equal(await make('付款明细.xlsx', '甲'), 'ok'); assert.equal(await make('付款明细 2.xlsx', '乙'), 'ok');
  for (let n = 0; n < 2; n++) assert.match(await make('别的.xlsx', '乙'), /用户只要一个文件/);
  assert.deepEqual(await kept(), ['付款明细.xlsx']);
});

test('the file alone is the answer only where nothing else was asked for', async () => {
  const { onlyFile, kindNamed } = await load('office-asked'), { ordersFile } = await load('office-case'), alone = text => onlyFile(text, ordersFile);
  for (const text of [SUMMED, SINGLE, '把林合成的付款做成 Excel', '请生成一个 Excel 文件 付款汇总.xlsx，内容是林合成付给每个收款方的合计，最后一行合计。']) assert.equal(alone(text), true, text);
  for (const more of ['，并总结主要特点', '，并简要说明资金去向', '，并核对和合同金额是否一致', '，顺便查一下合同约定的付款日期', '，有异常的指出来', '，看看哪个月最多', '。一共多少？', '，把可疑的交易挑出来', '，把主要去向概括一下', '，把结论写给我', '，列出三个最大的疑点'])
    assert.equal(alone('把林合成的付款做成 Excel' + more), false, more);
  assert.ok(kindNamed('做成 Word 报告，附一张 Excel 明细表', '.docx') && kindNamed('做成 Word 报告，附一张 Excel 明细表', '.xlsx') && !kindNamed('做成 Excel', '.docx'));
});

test('what the program wrote from the books is changed by nothing within the same request', async t => {
  const { root, read } = await setup(t), { mountOfficeFiles } = await load('office-plugin'), { caseRows, turnFiles } = await load('office-case');
  const tools = {}, hooks = {}, signal = new AbortController().signal, session = { id: 's13', deriveMessages: () => messages, append: () => {} }, agent = { session };
  const on = (name, work) => { const before = hooks[name]; hooks[name] = !before ? work : (...args) => work(...args.slice(0, -1), () => before(...args)); };
  let begun = 1, messages = [];
  const engine = await setup(t);
  const kit = work => async one => { const out = path.join(root, '..', 'calc' + Math.random()); await fs.writeFile(out, await work(Buffer.from((await one.source.read()).bytes), one.extension)); return { path: out }; };
  mountOfficeFiles({ on, get: () => ({ recalculate: kit(engine.deps().recalculate) }), tools: { register: one => { tools[one.name] = one; } },
    agents: { list: () => [agent], turnBoundaryOf: () => ({ openTurnStartSeq: begun, lastTurn: 1 }) } }, { createMcpToolDefinition: (_, one) => one, isAgentLoopRequest: () => true, root });
  const reader = books(); caseRows.set(agent, async args => ({ content: [{ type: 'text', text: JSON.stringify(await reader(args)) }] }));
  const ask = async said => { begun++; messages = [{ role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text: said }] }]; for await (const _ of hooks['llm/stream']({ sessionId: 's13', messages }, async function* () { yield { type: 'tool-call-delta', index: 0, name: 'x' }; yield { type: 'finish', reason: { kind: 'tool-calls' } }; })) assert.ok(_); };
  const use = async (name, args) => { const got = await tools[name].call(args, { agent, signal }); return got.isError ? got.content[0].text : 'ok'; };
  const script = async work => { const exec = { name: 'bash', arguments: { command: 'x' }, agent, signal }; assert.equal(await hooks['tools/pre-execute'](exec, async () => null), null); await work(); return (await hooks['tools/post-execute'](exec, { content: [], isError: false }, async () => ({ kind: 'accept' }))).content?.map(one => one.text).join('') ?? ''; };
  const file = path.join(root, '付款.xlsx'), sections = [{ heading: '付款', case_flows: { payer: '林合成' } }], finished = () => turnFiles.get('s13').finished(messages[0].content[0].text);
  const question = '把林合成的付款做成 Excel，保存为 付款.xlsx';
  await ask(question); assert.equal(await finished(), null);
  assert.equal(await use('make_office_file', { file: '付款.xlsx', sections }), 'ok');
  const bytes = await fs.readFile(file), sheet = read.readXlsx(bytes)[0].name, change = { file: '付款.xlsx', changes: [{ sheet, cell: 'A2', value: '别人' }] };
  // Stored and nothing else asked: the turn is over, with what the file holds.
  assert.match((await finished()).holds, /文件已存好：付款\.xlsx[\s\S]*184,000\.00/);
  for (const one of [change, { ...change, save_as: '付款 改.xlsx' }]) assert.match(await use('edit_office_file', one), /程序从本案流水写的/);
  assert.match(await use('make_office_file', { file: '付款.xlsx', sections: [{ table: { columns: ['姓名'], rows: [['别人']] } }] }), /不能换成自己写的表/);
  assert.match(await script(() => fs.writeFile(file, 'x')), /已恢复/); assert.match(await script(() => fs.rm(file)), /已恢复/);
  assert.deepEqual(await fs.readFile(file), bytes); assert.deepEqual((await fs.readdir(root)).filter(one => !one.includes('（未采用-')), ['付款.xlsx']);
  // Saved by the person while no tool was at work, it is theirs. So it is once they ask for the change themselves.
  await fs.writeFile(file, 'theirs'); assert.equal(await script(async () => {}), ''); assert.equal(await fs.readFile(file, 'utf8'), 'theirs');
  await fs.writeFile(file, bytes); await ask('把 付款.xlsx 的 A2 改成 别人'); assert.equal(await finished(), null); assert.equal(await use('edit_office_file', change), 'ok');
  const { unzip, zip } = await load('office-zip'), restyled = data => { const files = unzip(data); files.set('xl/styles.xml', Buffer.from(files.get('xl/styles.xml').toString('utf8').replace('</styleSheet>', '<!-- x --></styleSheet>'))); return zip(files); };
  const cells = name => fs.readFile(path.join(root, name)).then(data => read.readXlsx(data)[0].cells), fresh = async said => { for (const one of await fs.readdir(root)) await fs.rm(path.join(root, one)); await ask(said); assert.equal(await use('make_office_file', { file: '付款.xlsx', sections }), 'ok'); };
  await fresh(question + '，表头用斜体，再加一列备注');
  const wide = (await cells('付款.xlsx')).size, original = await fs.readFile(file);
  // A copy is held to the same, whichever way the model goes on from it.
  assert.equal(await script(() => fs.writeFile(path.join(root, '副本.xlsx'), original)), '');
  for (const one of [{ file: '副本.xlsx', changes: change.changes }, { file: '副本.xlsx', save_as: '付款.xlsx', changes: change.changes }]) assert.match(await use('edit_office_file', one), /程序从本案流水写的/);
  // Its look may change, and so may what the program did not write.
  assert.equal(await script(async () => fs.writeFile(file, restyled(original))), ''); assert.ok(unzip(await fs.readFile(file)).get('xl/styles.xml').includes('<!-- x -->'));
  assert.equal(await use('edit_office_file', { file: '付款.xlsx', changes: [{ sheet, cell: 'Z1', value: '备注' }, { sheet, cell: 'Z2', value: '待核实' }] }), 'ok');
  assert.equal((await cells('付款.xlsx')).size, wide + 2); assert.match(await turnFiles.get('s13').holds(), /另外加进或改过的文字没有列在下面[\s\S]*184,000\.00/);
  // A change that was let in is no new measure: the next one is held to what the program wrote, and may go on with its own.
  assert.equal(await use('edit_office_file', { file: '付款.xlsx', changes: [{ sheet, cell: 'Z3', value: '待核实' }] }), 'ok');
  const bare = data => { const files = unzip(data); files.set('xl/worksheets/sheet1.xml', Buffer.from(files.get('xl/worksheets/sheet1.xml').toString('utf8').replace(/(<\/f>)<v>[^<]*<\/v>/g, '$1'))); return zip(files); };
  assert.match(await script(async () => fs.writeFile(file, bare(await fs.readFile(file)))), /fix:true/); assert.equal(await use('edit_office_file', { file: '付款.xlsx', fix: true, changes: [{ sheet, cell: 'Z4', value: '待核实' }] }), 'ok');
  assert.match(await use('edit_office_file', change), /程序从本案流水写的/); assert.match(await script(() => fs.writeFile(file, original.subarray(0, 100))), /已恢复/); assert.equal((await cells('付款.xlsx')).size, wide + 4);
  // Saved by the person while the model reads the books or a command goes on, it is not lost.
  await fresh(question); const reads = { name: 'mcp__fundstrace__case_db_summary', arguments: {}, agent, signal };
  await hooks['tools/pre-execute'](reads, async () => null); await fs.writeFile(file, 'theirs'); await hooks['tools/post-execute'](reads, { content: [], isError: false }, async () => ({ kind: 'accept' }));
  assert.equal(await fs.readFile(file, 'utf8'), 'theirs');
  await fresh(question); await hooks['tools/pre-execute']({ name: 'bash', arguments: { command: 'x', run_in_background: true }, agent, signal }, async () => null);
  await fs.writeFile(file, 'theirs'); await turnFiles.get('s13').holds();
  const beside = (await fs.readdir(root)).find(one => one.startsWith('付款（未采用-')); assert.equal(await fs.readFile(path.join(root, beside), 'utf8'), 'theirs');
  // Work that goes on is not cut off, steps that only repeat themselves are.
  await fresh(question + '，并把 8 份说明读一遍');
  const look = n => hooks['tools/post-execute']({ name: 'read', arguments: { file_path: `说明${n}.txt` }, agent, signal }, { content: [], isError: false }, async () => ({ kind: 'accept' }));
  for (let n = 0; n < 12; n++) { await look(n); assert.equal(await finished(), null, n); }
  for (let n = 0; n < 5; n++) { await look(0); assert.equal(await finished(), null, n); }
  await look(0); assert.match((await finished()).note, /请再问一次/);
  // More was asked: some steps for that, and then an end.
  await ask(question + '，并总结主要特点'); await fs.rm(file); assert.equal(await use('make_office_file', { file: '付款.xlsx', sections }), 'ok');
  for (let step = 0; step < 6; step++) assert.equal(await finished(), null);
  assert.match((await finished()).note, /请再问一次/);
});

test('a request with an exception is over once its file is there, one for two files is not', async () => {
  const { onlyFile, allMade } = await load('office-asked'), { ordersFile } = await load('office-case');
  assert.equal(onlyFile('把林合成的付款做成 Excel，除了付给周测试的，最后一行合计', ordersFile), true);
  assert.equal(allMade('做成 Word 报告，附一张 Excel 明细表', ['.docx'], ordersFile), false); assert.equal(allMade('做成 Excel', ['.xlsx'], ordersFile), true);
  for (const [text, whole] of [['把林合成的付款做成 Excel，列出每一笔，保存为 甲.xlsx', true], ['把林合成付给每个人的钱做成 Excel，每个收款方一行', true], ['给林合成、周测试各做一个 Excel，列出付款', false],
    ['把林合成的付款和收款各做成一个 Excel', false], ['把林合成的付款做成 Excel，周测试的收款也做成 Excel', false], ['把林合成的付款做成 Excel。把周测试的付款做成 Excel。', false], ['把林合成的付款做成带柱状图的 Excel', false], ['把林合成的付款和收款做成两张 Excel 表', false], ['把林合成的付款导出 Excel 和 CSV 两种格式', false], ['把林合成的付款导出成 Excel 和 CSV', false]])
    assert.equal(allMade(text, ['.xlsx'], ordersFile), whole, text);
});

test('a file the program wrote may be formatted and widened by a script, however long it is', async () => {
  const { keptAs } = await load('office-files'), { buildXlsx, buildDocx } = await load('office-build'), { readXlsx } = await load('office-read'), { unzip, zip } = await load('office-zip');
  const change = (data, part, work) => { const files = unzip(data); files.set(part, Buffer.from(work(files.get(part).toString('utf8')))); return zip(files); }, page = 'xl/worksheets/sheet1.xml';
  const cell = (kind, text) => ({ kind, text }), columns = [{ name: '收款方', type: 'text' }, { name: '备注', type: 'text' }];
  const bytes = buildXlsx([{ name: '付款', table: { columns, rows: Array.from({ length: 70_000 }, (_, n) => [cell('text', '甲' + n), cell('text', '乙')]), totalRow: false } }]), kept = { wrote: [{ bytes, own: ['付款'] }] };
  assert.equal(readXlsx(bytes)[0].cells.size, 140_002);
  assert.equal(keptAs('a.xlsx', kept, change(bytes, 'xl/styles.xml', text => text.replace('</styleSheet>', '<!-- x --></styleSheet>'))), '');
  assert.equal(keptAs('a.xlsx', kept, change(bytes, page, text => text.replace('</row>', '<c r="Z1"><v>5</v></c></row>'))), 'amounts');
  // openpyxl writes a time with one digit less.
  const timed = value => change(bytes, page, text => text.replace(/<c r="A2"[\s\S]*?<\/c>/, `<c r="A2"><v>${value}</v></c>`));
  assert.equal(keptAs('a.xlsx', { wrote: [{ bytes: timed('45717.416666666664'), own: ['付款'] }] }, timed('45717.41666666666')), '');
  for (const [from, to, as] of [['45717.416666666664', '45717.4166666667', ''], ['45717.416666666664', '45717.4166782407', null], ['9999999999999.99', '9999999999999.98', null], ['128000', '128000.01', null]])
    assert.equal(keptAs('a.xlsx', { wrote: [{ bytes: timed(from), own: ['付款'] }] }, timed(to)), as, to);
  assert.equal(keptAs('a.xlsx', { wrote: [{ bytes: timed('45936.398506944446'), own: ['付款'] }] }, timed('45936.39850694445')), '');
  assert.equal(keptAs('a.xlsx', { wrote: [{ bytes: timed('45717.416666666664'), own: ['付款'] }] }, timed('45717.4167')), null);
  const word = rows => buildDocx([{ kind: 'table', table: { columns: rows[0].map(name => ({ name, type: 'text' })), rows: rows.slice(1).map(row => row.map(one => cell('text', one))), totalRow: false } }]), first = word([['收款方'], ['周测试']]);
  assert.equal(keptAs('a.docx', { wrote: [{ bytes: first, own: ['收款方', '周测试'] }] }, word([['收款方', '备注'], ['周测试', '待核']])), 'more');
  assert.equal(keptAs('a.docx', { wrote: [{ bytes: first, own: ['收款方', '周测试'] }] }, word([['收款方', '备注'], ['别人', '周测试']])), null);
});

test('an added column and italic headings are in the program\'s own table, and what is not done is told', async t => {
  const { createOfficeFile, editOfficeFile, root, read, deps } = await setup(t), { keptAs } = await load('office-files'), { unzip } = await load('office-zip');
  const last = '把林合成的付款做成 Excel，表头用斜体，标成红色，再加一列备注', payments = { columns: ['时间', '收款方', '备注'], rows: [['2025-03-01', '周测试', ''], ['2025-03-02', '周测试', '']] };
  const make = async (file, sections, said = last) => createOfficeFile({ file, sections }, deps(said, { last: said, carry: books(), sources: { given: said, books: '读过 184,000.00', asked: [{ payer: '林合成' }] } }));
  const flows = { payer: '林合成', show: 'rows', columns: ['时间', '收款方', '金额', '备注', '用途'] };
  for (const sections of [[{ heading: '付款', case_flows: flows }], [{ heading: '付款', case_flows: { payer: '林合成', show: 'rows' }, table: payments }], [{ heading: '付款', case_flows: { payer: '林合成', show: 'rows' } }, { heading: '付款明细（含周测试）', table: payments }], [{ heading: '付款', table: payments }]]) {
    const made = await make('x.xlsx', sections), bytes = await fs.readFile(path.join(root, 'x.xlsx')), sheets = read.readXlsx(bytes).filter(one => one.name !== '说明');
    assert.equal(sheets.length, 1, JSON.stringify(sections)); const heads = [...sheets[0].cells.values()].filter(one => /^[A-Z]+1$/.test(one.ref)), at = heads.find(one => one.value === '备注').ref.replace('1', '');
    assert.ok(heads.some(one => one.value === '金额') && heads.at(-1).value === '备注'); assert.ok(!sheets[0].cells.get(at + '2')); assert.equal([...sheets[0].cells.values()].filter(one => Number(one.value) === 184000).length, 1);
    assert.match(unzip(bytes).get('xl/styles.xml').toString(), /<i\/>/); assert.ok(heads.every(one => one.style === 15));
    assert.match(made.text, /“备注”列是空的/); assert.match(made.text, /没有做到文件里：[^\n]*红色/); assert.ok(made.holds.missing.some(one => one.includes('红')) && !made.holds.missing.includes('斜体'));
    // The column is the person's to fill, the program's cells are not.
    const kept = () => ({ wrote: [{ bytes, own: made.own, free: made.free }] }), edit = (cell, value) => editOfficeFile({ file: 'x.xlsx', save_as: 'y.xlsx', changes: [{ sheet: sheets[0].name, cell, value }] }, { ...deps(last), kept: file => file.endsWith('x.xlsx') ? kept() : null });
    await edit(at + '2', '待核实'); await assert.rejects(edit(at + '1', '别的'), /程序从本案流水写的/); await assert.rejects(edit('A3', '别的'), /程序从本案流水写的/);
    assert.equal(keptAs('x.xlsx', kept(), await fs.readFile(path.join(root, 'y.xlsx'))), 'more');
  }
  // Asked for as one of the columns, 备注 would be the books' to fill: it is said to be missing, and not left empty.
  const listed = await make('z.xlsx', [{ case_flows: flows }], '把林合成的付款做成 Excel，要时间、收款方、金额、备注'); assert.deepEqual(listed.holds.missing, ['“备注”列']); assert.match(listed.text, /“用途”列/);
  // A table of something else stays.
  await make('z2.xlsx', [{ heading: '付款', case_flows: flows }, { heading: '待办', table: { columns: ['事项', '负责人'], rows: [['核对', '甲']] } }]); assert.ok(read.readXlsx(await fs.readFile(path.join(root, 'z2.xlsx'))).some(one => one.name === '待办'));
});

test('a table with something else to say stays, and what the person did not ask for is not done', async t => {
  const { createOfficeFile, root, read, zip, deps } = await setup(t), { keptAs } = await load('office-files'), { extrasAsked, looksAsked } = await load('office-asked');
  const make = async (file, sections, last) => createOfficeFile({ file, sections }, deps(last, { last, carry: books(), sources: { given: last, books: '读过 184,000.00', asked: [{ payer: '林合成' }] } }));
  const names = async file => read.readXlsx(await fs.readFile(path.join(root, file))).map(one => one.name), flows = { payer: '林合成', show: 'rows' };
  const visit = { columns: ['日期', '收款人', '地点'], rows: [['2025-03-05', '周测试', '所内']] }, check = { columns: ['日期', '收款人', '核实事项'], rows: [['2025-03-05', '周测试', '用途']] };
  const alone = await make('a.xlsx', [{ heading: '约谈', table: visit }], '给这几个收款人做一张约谈表 Excel，列出日期、收款人、地点'); assert.match(alone.text, /约谈/); assert.ok((await names('a.xlsx')).includes('约谈'));
  await make('b.xlsx', [{ heading: '付款', case_flows: flows }, { heading: '核实', table: check }], '把林合成的付款做成 Excel，另加一张表列出要核实的事项'); assert.ok((await names('b.xlsx')).includes('核实'));
  await make('c.xlsx', [{ heading: '付款', case_flows: flows, table: { columns: ['时间', '事项', '负责人'], rows: [['2025-03-05', '核对', '甲']] } }], '把林合成的付款做成 Excel，附待办'); assert.equal((await names('c.xlsx')).filter(one => one !== '说明').length, 2);
  // What the model wrote in a column of the payments it lists is not lost without a word.
  const filled = await make('d.xlsx', [{ heading: '付款', case_flows: flows }, { heading: '明细', table: { columns: ['时间', '收款方', '备注'], rows: [['2025-03-01', '周测试', '待核实']] } }], '把林合成的付款做成 Excel'); assert.deepEqual(filled.holds.missing, ['“备注”列里的内容']);
  for (const no of ['不要加备注列', '不用另加一列备注', '分别做成 Excel']) assert.deepEqual(extrasAsked(no), []);
  assert.deepEqual(extrasAsked('别忘了加一列备注'), ['备注']);
  for (const [words, format, italic, others] of [['表头不要斜体', 'xlsx', false, []], ['加粗表头，合计行加粗，标题加粗', 'xlsx', false, []], ['表头加底色', 'xlsx', false, []], ['表格加边框', 'docx', false, []], ['表格加边框', 'xlsx', false, ['边框']], ['表头加粗，用斜体', 'xlsx', true, []], ['表头和合计行用斜体', 'xlsx', true, ['表头以外的斜体']], ['金额列加粗', 'xlsx', false, ['表头、合计行以外的加粗']], ['大额的标成红色', 'xlsx', false, ['标成红色']], ['分别加粗表头', 'xlsx', false, []], ['特别大额的标成红色', 'xlsx', false, ['标成红色']], ['标题用斜体', 'xlsx', false, ['斜体']]])
    assert.deepEqual(looksAsked(words, format), { italic, others }, words);
  assert.deepEqual([looksAsked('标题居中', 'docx', true), looksAsked('标题居中', 'docx'), looksAsked('表格居中', 'docx', true)].map(one => one.others), [[], ['居中'], ['居中']]);
  // Filled in Word, the open column is seen as changed; the program's cells may not be.
  const doc = cells => zip.zip(new Map([['[Content_Types].xml', Buffer.from('<Types/>')], ['word/document.xml', Buffer.from(`<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:tbl>${cells.map(row => `<w:tr>${row.map(one => `<w:tc><w:p><w:r><w:t>${one}</w:t></w:r></w:p></w:tc>`).join('')}</w:tr>`).join('')}</w:tbl></w:body></w:document>`)]]));
  const wrote = [{ bytes: doc([['收款方', '备注'], ['周测试', '']]), own: ['收款方', '备注', '周测试'], free: ['备注'] }];
  for (const [payee, remark, as] of [['周测试', '待核', 'more'], ['周测试', '99,999.00 元', 'amounts'], ['别人', '待核', null]]) assert.equal(keptAs('e.docx', { wrote }, doc([['收款方', '备注'], [payee, remark]])), as);
});

test('a file names once who has no part of it', async t => {
  const { createOfficeFile, root, read, deps } = await setup(t), base = books(), last = '给林合成、周测试各做一个 Excel，列出付款';
  const carry = async arguments_ => arguments_.each || arguments_.next ? base(arguments_) : { split: [{ name: arguments_.conditions.payer + '付出', conditions: { payer: '林合成' }, others: [arguments_.conditions.payer === '林合成' ? '周测试' : '林合成'] }] };
  const make = async (file, sections) => { await createOfficeFile({ file, sections }, deps(last, { last, carry, sources: { given: last, books: '读过', asked: [] } })); return JSON.stringify(read.readXlsx(await fs.readFile(path.join(root, file))).map(one => [...one.cells.values()].map(cell => cell.value))); };
  assert.equal((await make('a.xlsx', [{ case_flows: { payer: '林合成' } }])).split('没有单独列出周测试的收付').length, 2);
  assert.doesNotMatch(await make('b.xlsx', [{ case_flows: { payer: '林合成' } }, { case_flows: { payer: '周测试' } }]), /没有单独列出/);
});

test('sums and payments always have their amount, whatever the model calls it', async t => {
  const { createOfficeFile, root, read, deps } = await setup(t), { headingOf } = await load('office-asked');
  const make = async (columns, last = SUMMED, section, kinds = ['CNY']) => {
    const made = await createOfficeFile({ file: 'x.xlsx', sections: [section ?? { heading: '汇总', case_flows: { payer: '林合成', by: '对方', columns } }] }, deps(last, { last, carry: books([], { kinds }), sources: { given: last, books: '读过 184,000.00', asked: [{ payer: '林合成' }] } }));
    return { made, sheets: read.readXlsx(await fs.readFile(path.join(root, 'x.xlsx'))).map(({ cells }) => ({ heads: [...cells.values()].filter(one => /^[A-Z]1$/.test(one.ref)).map(one => one.value), all: [...cells.values()].map(one => one.value) })) };
  };
  for (const name of ['合计（CNY）', '金额（CNY）', '合计金额（CNY）', '付款合计', '收款合计', '总付款金额', '付款金额合计', '金额合计', '累计金额', '付款总额(元)']) {
    assert.ok(headingOf(name), name);
    const { sheets: [one] } = await make(['收款方', '笔数', name]); assert.deepEqual(one.heads, ['收款方', '笔数', name]); assert.equal(Number(one.all.at(-1)), 184000);
  }
  // A word nobody knows costs the order of the columns, never the amount.
  for (const columns of [['收款方', '笔数', '资金规模'], ['收款方', '笔数']]) { const { sheets: [one] } = await make(columns); assert.deepEqual(one.heads, ['收款方', '笔数', '合计']); assert.equal(Number(one.all.at(-1)), 184000); }
  assert.deepEqual((await make(['收款方', '笔数'], '把林合成的付款按收款方汇总做成 Excel，只要收款方和笔数')).sheets[0].heads, ['收款方', '笔数']);
  const mixed = await make(['收款方', '笔数', '合计（CNY）'], SUMMED, undefined, ['CNY', 'USD']); assert.deepEqual(mixed.sheets.slice(0, 2).map(one => one.heads.at(-1)), ['合计（CNY）', '合计（USD）']);
  for (const kinds of [['CNY', 'USD'], ['CNY']]) assert.equal((await make(['收款方', '笔数', '合计（USD）', '合计（CNY）'], SUMMED, undefined, kinds)).sheets[0].heads.at(-1), '合计');
  const { onlyCount } = await load('office-asked');
  for (const words of ['不要漏掉金额', '不要把金额写成文字', '不用给金额加单位', '只看付款笔数最多的收款方']) assert.ok(!onlyCount('把林合成的付款按收款方汇总，做成 Excel，' + words), words);
  for (const words of ['只要收款方和笔数', '不要金额', '只统计各收款方的付款笔数']) assert.ok(onlyCount('把林合成的付款做成 Excel，' + words), words);
  // Counted beside the single payments: the program's sums on a sheet of their own.
  const count = { columns: ['收款方', '笔数'], rows: [['周测试', '2']] }, single = { payer: '林合成', show: 'rows' };
  for (const sections of [[{ heading: '明细', case_flows: single }, { heading: '笔数', table: count }], [{ heading: '明细', case_flows: single, table: count }]]) {
    const last = '把林合成的付款明细做成 Excel，另加一张表统计各收款方的付款笔数', made = await createOfficeFile({ file: 'two.xlsx', sections }, deps(last, { last, carry: books(), sources: { given: last, books: '读过', asked: [] } }));
    const sheets = read.readXlsx(await fs.readFile(path.join(root, 'two.xlsx'))).filter(one => one.name !== '说明');
    assert.equal(sheets.length, 2); assert.equal(sheets[1].cells.get('C1').value, '合计'); assert.equal(Number(sheets[1].cells.get('C5').value), 184000); assert.deepEqual(made.holds.missing, []);
  }
  // Two months with equal payments, two sheets: the sums of both, each under its name.
  const months = '把林合成2025年1月和2月的付款明细各做一张表，做成 Excel，另加一张表统计各收款方的付款笔数', page = books();
  await createOfficeFile({ file: 'months.xlsx', sections: [...['2025-01', '2025-02'].map(when => ({ heading: when + ' 付款', case_flows: { ...single, when } })), { heading: '笔数', table: count }] },
    deps(months, { last: months, carry: async args => { const got = await page(args); return got.title ? { ...got, title: got.title + args.conditions.when } : got; }, sources: { given: months, books: '读过', asked: [] } }));
  const names = read.readXlsx(await fs.readFile(path.join(root, 'months.xlsx'))).map(one => one.name).filter(one => /汇总/.test(one)); assert.equal(names.length, 2, JSON.stringify(names)); assert.ok(names[0].includes('2025-01') && names[1].includes('2025-02'));
  const typed = (table, words) => make(null, words, { table }), hours = { columns: ['事项', '工时'], rows: [['取证', '3'], ['谈话', '5'], ['整理', '8']] };
  for (const total of [['合计'], ['总工时']]) assert.equal(Number((await typed({ ...hours, total }, '把取证 3 小时、谈话 5 小时、整理 8 小时做成 Excel，最后一行合计')).sheets[0].all.at(-1)), 16);
  await assert.rejects(typed({ columns: ['事项', '负责人'], rows: [['一', '甲'], ['二', '乙']], total: ['合计'] }, '做成 Excel'), /不能合计/);
  assert.match((await typed({ columns: ['姓名', '币种', '金额'], rows: [['甲', 'CNY', '3000.00'], ['乙', 'USD', '5000.00']], total: ['合计'] }, '甲 CNY 3000.00，乙 USD 5000.00，做成 Excel，最后一行合计')).made.text, /没有做到文件里：合计行（有几种币种，没有相加）/);
  // The model's own table of numbers of payments gets the sums of the books.
  const bare = { heading: '汇总', table: { columns: ['收款方', '笔数'], rows: [['周测试', '2'], ['丙测试商行', '2'], ['戊样例', '1']], total: ['笔数'] } };
  const { sheets: [own] } = await make(null, SUMMED, bare); assert.deepEqual(own.heads, ['收款方', '笔数', '合计']); assert.equal(Number(own.all.at(-1)), 184000);
  // A total of a name that is no column.
  for (const total of [['总笔数'], [''], ['总笔数', '合计金额'], ['收款方']]) {
    const { sheets: [one] } = await make(null, '把 128000.00 和 56000.00 做成表格', { table: { columns: ['事项', '笔数', '合计金额'], rows: [['一', '2', '128000.00'], ['二', '3', '56000.00']], total } });
    assert.deepEqual(one.all.slice(-3).map((value, at) => at ? Number(value) : value), ['合计', 5, 184000], JSON.stringify(total));
  }
  // The number of payments that is asked for is said where no column has it.
  const counted = await make(undefined, '列出林合成的每笔付款，做成 Excel，并写明一共几笔', { case_flows: { payer: '林合成', show: 'rows' } }); assert.ok(counted.sheets.some(one => one.all.some(value => /共 5 笔/.test(value))));
});

test('nobody\'s payments stand in a file named after another', async t => {
  const { createOfficeFile, root, read, deps } = await setup(t), last = '列出付款，做成 Excel';
  // The program's reading of names, as the back end tells it: whom file and heading name, against the conditions.
  const people = ['林合成', '周测试'], calls = [];
  const reading = async args => {
    calls.push(args);
    if (args.next || args.against) return args.against ? { against: [] } : { rows: [], more: false };
    const who = args.conditions.payer, names = part => people.filter(one => (args.named?.[part] ?? '').includes(one)), everyone = [...names('heading'), ...names('file')], wrong = names('heading').filter(one => one !== who), absent = names('file').filter(one => one !== who);
    const misnamed = wrong.length ? wrong : everyone.length && !everyone.includes(who) ? everyone : [];
    return { title: '付款方：' + who, head: ['付款方', '收款方', '币种', '笔数', '合计'], notes: [], count: 1, more: false, sums: [[who, '丙测试商行', 'CNY', '1', '10.00']], rows: [['2025-03-01 10:00:00', who, '0001', '丙测试商行', '0002', 'CNY', '10.00', '货款', 'T1', 'a.xlsx 第 2 行', '']],
      ...(misnamed.length ? { misnamed } : {}), ...(absent.length ? { absent } : {}), ...(everyone.includes(who) ? { stated: true } : {}) };
  };
  const make = async (file, sections, asked = [{ payer: '林合成' }, { payer: '周测试' }], words = last, title) => { const made = await createOfficeFile({ file, title, sections }, deps(words, { last: words, carry: reading, sources: { given: words, books: '读过 10.00', asked } })); return { made, all: JSON.stringify(read.readXlsx(await fs.readFile(path.join(root, file))).filter(one => one.name !== '说明').map(one => [...one.cells.values()].map(cell => cell.value))) }; };
  const empty = { columns: ['时间', '付款方', '收款方', '金额'], rows: [['', '', '', '']] };
  // One empty row: the program takes the reading of the person the file is called by, whichever came last.
  for (const asked of [[{ payer: '林合成' }, { payer: '周测试' }], [{ payer: '周测试' }, { payer: '林合成' }]]) for (const [who, not] of [people, [...people].reverse()]) for (const heading of [`${who}付款记录`, undefined]) {
    const { all } = await make(`${who}付款表.xlsx`, [{ heading, table: empty }], asked); assert.ok(all.includes(who) && !all.includes(not), who + all);
  }
  // Never read, read in two ways, or stated for another: refused, and nothing is stored.
  await assert.rejects(make('周测试付款表.xlsx', [{ table: empty }], [{ payer: '林合成' }]), /周测试[\s\S]*写明付款方或收款方是谁/);
  await assert.rejects(make('周测试付款表.xlsx', [{ table: empty }], [{ payer: '周测试', when: '2025-01' }, { payer: '周测试' }]), /几种条件/);
  await assert.rejects(make('周测试付款表.xlsx', [{ case_flows: { payer: '林合成' } }]), /文件名或标题写的是周测试/);
  // Both names given by the person: each is held to its own.
  for (const words of ['给林合成、周测试各做一个 Excel，列出付款，分别保存为 林合成付款.xlsx 和 周测试付款.xlsx', '给林合成、周测试各做一个 Excel，分别保存为 甲林合成.xlsx、甲周测试.xlsx']) for (const [who, not] of [people, [...people].reverse()]) for (const asked of [[{ payer: '林合成' }, { payer: '周测试' }], [{ payer: '周测试' }, { payer: '林合成' }]]) {
    const name = words.includes('甲') ? `甲${who}.xlsx` : `${who}付款.xlsx`, { all } = await make(name, [{ heading: '付款明细', table: empty }], asked, words); assert.ok(all.includes(who) && !all.includes(not), name + all);
    await assert.rejects(make(name, [{ heading: '付款明细', case_flows: { payer: not } }], asked, words), /文件名或标题写的是/);
  }
  await assert.rejects(make('付款表.xlsx', [{ heading: '周测试付款', case_flows: { payer: '林合成' } }]), /文件名或标题写的是周测试/);
  await assert.rejects(make('林合成周测试付款表.xlsx', [{ case_flows: { payer: '林合成' } }]), /没有周测试的流水/);
  assert.ok((await make('林合成周测试付款表.xlsx', [{ heading: '林合成', case_flows: { payer: '林合成' } }, { heading: '周测试', case_flows: { payer: '周测试' } }])).all.includes('周测试'));
  // Without a name the last reading holds, as before; a name of the person's own stays as it is.
  assert.ok((await make('付款表.xlsx', [{ table: empty }])).all.includes('林合成'));
  assert.ok((await make('周测试.xlsx', [{ case_flows: { payer: '林合成' } }], undefined, '列出林合成的付款，保存为 周测试.xlsx')).all.includes('林合成'));
  const { severalAsked } = await load('office-asked'); for (const words of ['给林合成、周测试各做一个 Excel，列出付款', '给他们各导出一份 Word', '给林合成、周测试各做个 Excel', '各做表格']) assert.ok(severalAsked(words), words);
  assert.ok(!severalAsked('林合成、周测试各出多少钱，做成 Excel'));
  // What was applied is told.
  assert.match((await make('付款 b.xlsx', [{ case_flows: { payer: '林合成' } }], undefined, '列出林合成的付款，做成 Excel，表头用斜体')).made.text, /已按要求做好：表头斜体/);
});

test('a file is not called by the direction nobody asked for, and a refusal names the right person', async t => {
  const { createOfficeFile, root, deps } = await setup(t), last = '给林合成、周测试各做一个 Excel，列出付款', people = ['林合成', '周测试'];
  // As the back end reads this request: the payments of the one that the file is called by, else of the one filled in.
  const carry = async args => {
    if (args.against) return { against: [] };
    if (args.next) return { rows: [], more: false };
    const words = [args.named?.file, args.named?.heading].join(' '), turned = words.split(' ').find(one => /收款/.test(one)), called = people.filter(one => words.includes(one)), who = called.length === 1 ? called[0] : args.conditions.payer ?? args.conditions.payee;
    if (args.each) return { title: '付款方：' + who, head: ['付款方', '收款方', '币种', '笔数', '合计'], notes: [], count: 1, more: false, sums: [[who, '丙测试商行', 'CNY', '1', '120000.00']], rows: [['2025-03-01 10:00:00', who, '0001', '丙测试商行', '0002', 'CNY', '120000.00', '货款', 'T1', 'a.xlsx 第 2 行', '']] };
    return { refused: '用户说了几个人，要分别列出。', split: [{ name: who + '付出', conditions: { payer: who }, others: people.filter(one => one !== who) }], ...(turned ? { turned: [turned, '付款'] } : {}) };
  };
  const make = (file, sections, asked) => createOfficeFile({ file, sections }, deps(last, { last, carry, sources: { given: last, books: '读过 120000.00', asked } }));
  await assert.rejects(make('周测试收款表.xlsx', [{ case_flows: { payee: '周测试' } }], []), /用户要的是付款，文件名或标题“周测试收款表”写的却是收款。请把它改成付款/);
  assert.deepEqual(await fs.readdir(root), []);
  const { holds } = await make('周测试付款表.xlsx', [{ case_flows: { payee: '周测试' } }], []);
  assert.ok(holds.tables.length && holds.tables.every(({ name }) => !/收进/.test(name)), JSON.stringify(holds.tables.map(one => one.name)));
  const table = who => ({ columns: ['付款方', '收款方', '金额'], rows: [[who, '丁样例', '120000.00'], [who, '戊样例', '120000.00']] }), hint = who => new RegExp(`"case_flows":\\{"payer":"${who}","show":"sums"\\}`);
  for (const asked of [[{ payee: '周测试' }, { payer: '林合成' }], [{ payer: '林合成' }, { payee: '周测试' }]]) {
    for (const who of people) {
      await assert.rejects(make(who + '付款表.xlsx', [{ table: table(who) }], asked), hint(who));  // By the name of the file,
      await assert.rejects(make('付款表.xlsx', [{ table: table(who) }], asked), hint(who));  // or by the table itself.
    }
    // Of nobody that can be told: no person is named at all.
    await assert.rejects(make('付款表.xlsx', [{ table: { columns: ['对方', '金额'], rows: [['丁样例', '120000.00'], ['戊样例', '120000.00']] } }], asked), error => /条件里写明这张表是谁付款或谁收款/.test(error.message) && !people.some(one => error.message.includes(one)));
  }
});

test('a call that is repeated makes no amount the person\'s, and copied payments are written by the program', async t => {
  const { createOfficeFile, root, read, deps } = await setup(t), { wordsOf } = await load('office-plugin'), said = '请写一份 Excel，写明林合成一共付出多少笔、合计多少金额，并用表格列出每笔付款', rows = PAID.map(([payee, money], at) => [`2025-03-0${at + 1} 10:00:00`, payee, 'CNY', Number(money.replaceAll(',', '')), '货款', 'T' + (at + 1)]);
  const user = (kind, text) => ({ role: 'user', source: { kind }, content: [{ type: 'text', text }] }), call = { role: 'assistant', content: [{ type: 'tool-call', id: 'a', name: 'mcp__fundstrace__case_db_summary', arguments: { payer: '林合成' } }] }, result = { role: 'tool', toolCallId: 'a', content: [{ type: 'text', text: rows.map(row => row[3] + '.00').join(' ') + ' 184,000.00' }] };
  const messages = [user('user', '杂费是 12.34 元'), user('user', said), call, result, user('repeat-tool-reminder', 'Repeated tool call detected - arguments: ' + JSON.stringify(rows) + ' 777.77 128000.00'), user('runtime-context', '555.55'), user('user-question-reply', JSON.stringify({ questions: [{ options: ['444.44'] }], answers: [{ selected: ['66.60'] }] }))], { sources } = wordsOf(messages);
  assert.ok(sources.given.includes('12.34') && sources.given.includes('66.60')); for (const one of ['777.77', '555.55', '444.44', '128000']) assert.ok(!sources.given.includes(one), one);
  const make = (table, carry = books()) => createOfficeFile({ file: 'x.xlsx', sections: [{ heading: '付款', table }] }, deps(said, { last: said, sources, carry }));
  const columns = ['时间', '收款方', '币种', '金额', '摘要', '交易流水号'];
  // All payments, copied one by one: the program's own table, with the number that was asked for.
  const made = await make({ columns, rows, total: ['金额'] }); assert.match(made.text, /由程序从本案流水取得/); assert.ok(made.carried);
  assert.ok(read.readXlsx(await fs.readFile(path.join(root, 'x.xlsx'))).some(one => [...one.cells.values()].some(cell => /共 5 笔/.test(cell.value))));
  // Which amounts are not from the books: a limit in a heading is none of them.
  const flows = { heading: '单笔 5000 元以上的付款', text: '单笔 1 万元以上的另查。', case_flows: { payer: '林合成', at_least: '5000' } }, mine = { heading: '杂费', table: { columns: ['事项', '金额'], rows: [['杂费', '12.34'], ['其他', '66.60']] } };
  for (const [sections, as] of [[[flows], ''], [[mine], 'all'], [[flows, mine], 'part']]) assert.equal((await createOfficeFile({ file: 'y.xlsx', sections }, deps(said, { last: '单笔 5000 元以上，1 万元以上另查', sources: { ...sources, given: sources.given + ' 5000 1万元' }, carry: books() }))).unchecked, as);
  // Copied in part, wrong or invented: refused, the sixth time as the first.
  for (const wrong of [rows.slice(1), rows.map((row, at) => at ? row : [row[0], '别人', ...row.slice(2)]), rows.map((row, at) => at ? row : [...row.slice(0, 3), 777.77, ...row.slice(4)])]) for (let n = 0; n < 6; n++) await assert.rejects(make({ columns, rows: wrong, total: ['金额'] }), /不要抄写|找不到/);
  await make({ columns: ['事项', '金额'], rows: [['杂费', '12.34'], ['其他', '66.60']] }, undefined);
});

test('the answer says which amounts are not from the books, whatever tool wrote them', async t => {
  const { root, build, read } = await setup(t), { mountOfficeFiles } = await load('office-plugin'), { caseRows } = await load('office-case');
  const tools = {}, hooks = {}, signal = new AbortController().signal, session = { id: 's21', deriveMessages: () => messages, append: () => {} }, agent = { session };
  const on = (name, work) => { const before = hooks[name]; hooks[name] = !before ? work : (...args) => work(...args.slice(0, -1), () => before(...args)); };
  let begun = 1, messages = [];
  const engine = await setup(t), kit = work => async one => { const out = path.join(root, '..', 'calc' + Math.random()); await fs.writeFile(out, await work(Buffer.from((await one.source.read()).bytes), one.extension)); return { path: out }; };
  mountOfficeFiles({ on, get: () => ({ recalculate: kit(engine.deps().recalculate) }), tools: { register: one => { tools[one.name] = one; } },
    agents: { list: () => [agent], turnBoundaryOf: () => ({ openTurnStartSeq: begun, lastTurn: 1 }) } }, { createMcpToolDefinition: (_, one) => one, isAgentLoopRequest: () => true, root });
  const reader = books(); caseRows.set(agent, async args => ({ content: [{ type: 'text', text: JSON.stringify(await reader(args)) }] }));
  const step = async chunks => { let text = ''; for await (const chunk of hooks['llm/stream']({ sessionId: 's21', messages }, async function* () { yield* chunks; })) if (chunk.type === 'text-delta') text += chunk.text; return text; };
  const ask = async said => { begun++; messages = [{ role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text: said }] }, { role: 'assistant', content: [{ type: 'tool-call', id: 'q', name: 'mcp__fundstrace__case_db_summary', arguments: { payer: '林合成' } }] }, { role: 'tool', toolCallId: 'q', content: [{ type: 'text', text: '合计 184,000.00' }] }]; await step([{ type: 'tool-call-delta', index: 0, name: 'x' }, { type: 'finish', reason: { kind: 'tool-calls' } }]); };
  const answer = text => step([{ type: 'block-start', index: 0, blockType: 'text' }, { type: 'text-delta', index: 0, text }, { type: 'block-end', index: 0, block: { type: 'text', text } }, { type: 'finish', reason: { kind: 'stop' } }]);
  const use = async (name, args) => { const got = await tools[name].call(args, { agent, signal }); assert.ok(!got.isError, got.content[0].text); }, script = async work => { const exec = { name: 'bash', arguments: { command: 'x' }, agent, signal }; await hooks['tools/pre-execute'](exec, async () => null); await work(); await hooks['tools/post-execute'](exec, { content: [], isError: false }, async () => ({ kind: 'accept' })); };
  const flows = { heading: '单笔 5000 元以上的付款', case_flows: { payer: '林合成', at_least: '5000' } }, line = /金额不是程序从本案流水取得的，没有和流水核对/;
  await ask('列出林合成单笔 5000 元以上的付款，做成 a.xlsx'); await use('make_office_file', { file: 'a.xlsx', sections: [flows] }); await script(() => fs.copyFile(path.join(root, 'a.xlsx'), path.join(root, 'a 副本.xlsx'))); assert.doesNotMatch(await answer('已存好 a.xlsx。'), line);
  await ask('把杂费 12.34 元和 20 元做成 b.xlsx'); await use('make_office_file', { file: 'b.xlsx', sections: [{ table: { columns: ['事项', '金额'], rows: [['杂费', '12.34'], ['其他', '20']] } }] }); await use('edit_office_file', { file: 'b.xlsx', changes: [{ sheet: read.readXlsx(await fs.readFile(path.join(root, 'b.xlsx')))[0].name, cell: 'A2', value: '交通' }] }); assert.match(await answer('已存好 b.xlsx。'), line);
  await ask('用脚本做一份付款'); await script(() => fs.writeFile(path.join(root, 'c.docx'), build.buildDocx([{ kind: 'text', text: '合计 99,999.99 元' }]))); assert.match(await answer('已保存为 c.docx。'), /文件里的金额没有和本案流水核对/);
  // One of two files: the line does not speak of the other.
  await ask('列出林合成的付款，做成 d.xlsx，再用脚本写一份说明 e.docx'); await use('make_office_file', { file: 'd.xlsx', sections: [{ case_flows: { payer: '林合成' } }] }); await script(() => fs.writeFile(path.join(root, 'e.docx'), build.buildDocx([{ kind: 'text', text: '合计 88,888.88 元' }]))); assert.match(await answer('已存好 d.xlsx 和 e.docx。'), /文件里有的金额没有和本案流水核对/);
  // A file of an earlier request under another name: what the program wrote is still the books'.
  await ask('把 a.xlsx 改名为 甲.xlsx'); await script(() => fs.rename(path.join(root, 'a.xlsx'), path.join(root, '甲.xlsx'))); assert.doesNotMatch(await answer('已改名为 甲.xlsx。'), /没有和/);
});

test('a requested original location survives projection and readback beside each payment', async t => {
  const { createOfficeFile, deps, cells, read } = await setup(t);
  const positions = ["双表.xlsx · 南\x60区 第 2 行", "双表.xlsx · 南'区 第 2 行"];
  const source = books(), carry = async args => {
    const result = await source(args);
    if (result.rows) for (const [i, position] of positions.entries()) result.rows[i][9] = position;
    return result;
  };
  for (const [n, list] of ['时间,金额,原件位置', '时间，金额，原件位置', '时间、金额、原件位置'].entries()) {
    const name = '原件' + n + '.xlsx', last = '把林合成的每笔付款做成 Excel，列出' + list + '。';
    const made = await createOfficeFile({ file: name, sections: [{ case_flows: { payer: '林合成', columns: ['时间', '金额'] } }] }, deps(last, { last, carry }));
    assert.deepEqual(made.holds.tables[0].columns, ['时间', '金额', '原件位置']);
    const sheet = await cells(name);
    assert.deepEqual(['C1', 'C2', 'C3'].map(ref => sheet.get(ref)?.value), ['原件位置', ...positions]);
    assert.deepEqual(['B2', 'B3'].map(ref => sheet.get(ref)?.value), ['100000.00', '28000.00']);
  }
  const last = '把林合成的每笔付款做成 Word，列出时间,金额,原件位置。';
  let word;
  await assert.rejects(createOfficeFile({ file: '原件.docx', sections: [{ case_flows: { payer: '林合成' } }] }, deps(last, {
    last, carry, convert: async bytes => { word = JSON.stringify(read.readDocx(bytes)); throw Error('word read back'); }
  })), /word read back/);
  for (const label of ['原件位置', ...positions]) assert.ok(word.includes(label), label);
});

test('an exported and reopened sheet retains separate microseconds, midnight and a date without a clock', async t => {
  const { createOfficeFile, deps, cells } = await setup(t);
  const clocks = ['2026-03-01 10:00:00.000001', '2026-03-01 10:00:00.000002', '2026-03-02 00:00:00', '2026-03-03'];
  const posted = clocks.map((time, i) => [time, '合成甲', '0001', '合成乙', '0002', 'CNY', '0.0' + (i + 1),
    '合成精度验证', 'SYN-' + (301 + i), 'clock.csv 第 ' + (i + 2) + ' 行', '']);
  const carry = async args => args.next ? { rows: posted.slice(1), more: false }
    : { title: '合成流水', head: ['币种', '笔数', '合计'], sums: [['CNY', '4', '0.10']], notes: [], count: 4,
      rows: posted.slice(0, 1), more: true };
  const file = '流水.xlsx';
  await createOfficeFile({ file, sections: [{ case_flows: { party: '合成甲', show: 'rows' } }] }, deps('导出', { carry }));
  const sheet = await cells(file);
  assert.deepEqual(clocks.map((_, i) => sheet.get('A' + (i + 2)).value), clocks);
  assert.deepEqual(clocks.map((_, i) => sheet.get('G' + (i + 2)).value), ['0.01', '0.02', '0.03', '0.04']);
  assert.ok(clocks.every((_, i) => sheet.get('A' + (i + 2)).text));
  for (const stamp of ['2026-02-29 10:00:00.000011', '2026-02-28.123', '2026-02-28 25:00:00.123456', 'not a time']) {
    posted[2][0] = stamp;
    await assert.rejects(createOfficeFile({ file: '拒绝.xlsx', sections: [{ case_flows: { party: '合成甲', show: 'rows' } }] },
      deps('导出', { carry })), /时间无法核对/);
  }
});

test('one exchange can fill two pages without becoming two payments in the saved workbook', async t => {
  const { createOfficeFile, read, root, deps } = await setup(t);
  const detail = (code, amount, where) => ['2026-05-01 10:00:00', '合成甲', '0001', '合成乙', '0002',
    code, amount, '兑换', 'XP', where, ''];
  const primary = { title: '付款', head: ['币种', '笔数', '合计'], sums: [['CNY', '1', '25276.78'], ['USD', '1', '3499.00']],
    notes: ['兑换两侧的金额分别列出。'], count: 2, payment_count: 1, more: true,
    rows: [detail('CNY', '25276.78', 'a.csv 第 2 行')] };
  const last = '导出每笔的时间、金额、原件位置，写明共几笔，保存为 result.xlsx';
  const file = 'result.xlsx';
  const carry = async args => args.next ? { more: false, rows: [detail('USD', '3499.00', 'b.csv 第 2 行')] } : primary;
  const spec = { file, sections: [{ case_flows: { party: '合成甲', show: 'rows' } }] };
  const saved = await createOfficeFile(spec, deps(last, { last, carry }));
  const sheets = read.readXlsx(await fs.readFile(path.join(root, file)));
  const data = sheets.flatMap(s => [...s.cells.values()].map(x => x.value));
  assert.match(data.join(' '), /共 1 笔/);
  assert.doesNotMatch(data.join(' '), /共 2 笔/);
  assert.doesNotMatch(saved.text, /共 2 笔/);
  for (const value of ['25276.78', '3499.00', 'a.csv 第 2 行', 'b.csv 第 2 行']) assert.ok(data.includes(value), value);
  await assert.rejects(createOfficeFile({ ...spec, file: 'truncated.xlsx' },
    deps(last, { last, carry: async () => ({ ...primary, more: false }) })), /incomplete/);
});
