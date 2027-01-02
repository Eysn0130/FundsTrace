// Files made in the real case Host: official Web profile, its LibreOffice, FundsTrace's gateway and case tools, and a
// scripted model that makes the mistakes a small one made. Called by tests/test_agent_file_host.py on loopback with
// synthetic books only.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {unzip} from '../workbench/office-zip.mjs';
import {existsSync, readdirSync, readFileSync, unlinkSync, writeFileSync} from 'node:fs';
import {mkdtemp, realpath, rm} from 'node:fs/promises';
import http from 'node:http';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createGateway} from '../workbench/gateway.mjs';
import {prepareHosts} from '../workbench/host.mjs';
import {readDocx, readPdf, readPptx, readXlsx} from '../workbench/office-read.mjs';

const {port, token, caseId, canvasId, revision, sums, lines} = JSON.parse(readFileSync(0, 'utf8'));
const root = await realpath(await mkdtemp(path.join(tmpdir(), '验收D资料 v2 张 San-')));
const table = {columns:['日期','收款账号','金额'], rows:[['2025-01-02','0012345678901234567','890.12'],['2025-01-03','6222020000000000123','4300']], total:['金额']};
const call = (name, args) => ({name, arguments:args});
let cwd, steps = [], seen, failure;
const relay = http.createServer(async (req, res) => {
  let raw = '';
  for await (const chunk of req) raw += chunk;
  const body = JSON.parse(raw), title = !body.tools?.length;
  if (!title) { seen.push(body); if (!steps.length) failure = Error('one step too many after ' + JSON.stringify(body.messages.slice(-3)).slice(0, 2500)); }
  let next = title ? '标题' : steps.shift() ?? '停';
  if (typeof next === 'function') next = next(body);
  const delta = typeof next === 'string' ? {role:'assistant', content:next}
    : {role:'assistant', tool_calls:[{index:0, id:randomUUID(), type:'function', function:{name:next.name, arguments:JSON.stringify(next.arguments)}}]};
  const meta = {id:randomUUID(), object:'chat.completion.chunk', model:body.model, created:1};
  res.writeHead(200, {'Content-Type':'text/event-stream'});
  for (const choice of [{delta, finish_reason:null}, {delta:{}, finish_reason:delta.tool_calls ? 'tool_calls' : 'stop'}])
    res.write('data: ' + JSON.stringify({...meta, choices:[{index:0, ...choice}]}) + '\n\n');
  res.end('data: [DONE]\n\n');
});
await new Promise(done => relay.listen(0, '127.0.0.1', done));
let gateway;
try {
  const startHost = await prepareHosts({runtimeDir:process.env.FT_HARNESS_STAGE, nodePath:process.execPath, temporaryRoot:root,
    localModel:async () => ({baseUrl:`http://127.0.0.1:${relay.address().port}/v1`, model:'qwen35-9b', apiKey:'synthetic'})});
  gateway = await createGateway({backendOrigin:'http://127.0.0.1:' + port, bootstrap:token, startHost});
  const base = await gateway.open(1, caseId);
  async function rpc(method, request, headers = {}) {
    const response = await fetch(gateway.origin + base + 'api/' + method, {method:'POST',
      headers:{'content-type':'application/json', ...gateway.headersFor(1), ...headers},
      body:JSON.stringify({type:'client-request', rpcId:randomUUID(), method, payload:{args:{request}}})});
    const {result} = await response.json();
    if (!result?.ok) throw Error(method + ' ' + JSON.stringify(result?.error ?? response.status));
    return result.value;
  }
  cwd = path.join(root, readdirSync(root).find(name => name.startsWith('agent-case-')), 'workspace');
  const parents = readdirSync(path.dirname(root)).filter(name => name.includes('验收'));
  async function ask(text, script) {
    steps = script; seen = []; failure = null;
    const {sessionId} = await rpc('session/create', {cwd}), started = Date.now();
    const generation = gateway.bindCanvas(1, {path:base, caseId, canvasId, sessionId, revision});
    await rpc('session/prompt', {sessionId, requestId:randomUUID(), mode:'queue', content:[{type:'text', text}]}, {'x-ft-canvas-generation':String(generation)});
    const state = await rpc('session/wait', {sessionId, timeoutMs:60000});
    assert.equal(state.reason, 'idle');
    if (failure) throw failure;
    const {records} = await rpc('session/page', {address:{kind:'session', sessionId}, maxMessages:200});
    const events = records.filter(one => one.type === 'event').map(one => one.event);
    const results = events.filter(one => one.type === 'tool/result').map(one => ({error:!!one.data.message.isError, text:one.data.message.content.map(part => part.text ?? '').join('')}));
    const answer = events.filter(one => one.type === 'assistant/message').at(-1).data.message.content.filter(one => one.type === 'text').map(one => one.text).join('\n');
    const files = events.filter(one => one.type === 'deliverables/presented').flatMap(one => one.data.files.map(file => file.path));
    console.log(JSON.stringify({question:text, modelSteps:seen.length, ms:Date.now() - started, results:results.map(one => one.text.slice(0, 160)), answer:answer.slice(0, 300)}));
    return {results, answer, files, tools:seen[0].tools.map(one => one.function.name), prompt:JSON.stringify(seen[0].messages)};
  }
  const open = name => readFileSync(path.join(cwd, name));

  // The full path copied out with blanks of its own: still the case folder, and one call makes the finished file.
  const wrong = cwd.replace('D资料', ' D 资料 ');
  const one = await ask('把 890.12 和 4300 做成 Excel 对账表，要合计', [call('make_office_file', {file:path.join(wrong, '对账表.xlsx'), sections:[{heading:'对账', table}]}), '已保存为 对账表.xlsx。']);
  assert.ok(one.tools.includes('make_office_file') && one.tools.includes('edit_office_file'), one.tools.join());
  assert.equal(one.results[0].error, false, one.results[0].text);
  const cells = readXlsx(open('对账表.xlsx'))[0].cells;
  assert.deepEqual([cells.get('C4').value, cells.get('C4').formula, cells.get('C2').text, cells.get('B2').value], ['5190.12', 'SUM(C2:C3)', false, '0012345678901234567']);
  assert.deepEqual(one.files, [path.join(cwd, '对账表.xlsx')], 'the file comes with the answer');
  assert.ok(!one.prompt.includes('工作目录是'), 'no full path to copy');

  const rest = [];
  for (const ext of ['docx', 'pptx', 'pdf']) rest.push(await ask(`把 890.12 和 4300 写成报告，存为 ${ext}`, [call('make_office_file', {file:'报告.' + ext, title:'资金情况', sections:[{heading:'概况', text:'共两笔。', table}]}), '已生成 报告.' + ext]));
  for (const each of rest) assert.equal(each.results[0].error, false, each.results[0].text);
  assert.match(JSON.stringify(readDocx(open('报告.docx'))), /5,190\.12/); assert.match(JSON.stringify(readPptx(open('报告.pptx'))), /5,190\.12/);
  assert.match(readPdf(open('报告.pdf')).text.replace(/\s/g, ''), /5,190\.12/);

  // Read back in one call each, through the knowledge base's reader in the sidecar and here.
  for (const [name, words] of [['报告.pdf', '5,190.12'], ['报告.docx', '收款账号'], ['报告.pptx', '4,300.00'], ['对账表.xlsx', 'C4 5190.12（=SUM(C2:C3)）']]) {
    const read = await ask(`文件 ${name} 里写了什么`, [call('read_office_file', {file:name}), '读完了。']);
    assert.equal(read.results[0].error, false, read.results[0].text);
    assert.ok(read.results[0].text.includes(words), read.results[0].text);
    assert.match(read.results[0].text, /已读到末尾[\s\S]*没有读不出的内容/);
  }
  // A change to the person's own file leaves the former one beside it, and says so to them.
  writeFileSync(path.join(cwd, '台账.xlsx'), open('对账表.xlsx'));
  const changed = await ask('把台账文件里的 4300 改成 4300.50', [call('edit_office_file', {file:'台账.xlsx', changes:[{cell:'C3', value:4300.5}]}), '已改好，保存在 台账.xlsx。']);
  assert.equal(changed.results[0].error, false, changed.results[0].text);
  assert.equal(readXlsx(open('台账.xlsx'))[0].cells.get('C4').value, '5190.62');
  assert.match(changed.answer, /改之前的文件留在本案文件里：台账（保存前-/);
  const former = readdirSync(cwd).find(name => name.startsWith('台账（保存前-'));
  assert.equal(readXlsx(open(former))[0].cells.get('C4').value, '5190.12');
  // A script on the way to a file goes once it has done its work.
  await ask('再做一份 Word 文件', [call('mcp__fundstrace__open_other_tools', {}), call('write', {file_path:'make_docx.py', content:'import docx'}), call('bash', {command:'cp 报告.docx 副本.docx # make_docx.py', description:'做文件'}), '已生成 副本.docx。']);
  assert.ok(existsSync(path.join(cwd, '副本.docx')) && !existsSync(path.join(cwd, 'make_docx.py')));

  // The books: the conditions come from the model, every record and sum from the program.
  const books = await ask('把全案流水导出成 Excel', [call('make_office_file', {file:'流水.xlsx', sections:[{heading:'流水', case_flows:{}}]}), '已保存 流水.xlsx。']);
  assert.equal(books.results[0].error, false, books.results[0].text);
  const total = readXlsx(open('流水.xlsx')).flatMap(one => [...one.cells.values()]).filter(cell => !cell.text && cell.value).map(cell => Number(cell.value));
  for (const sum of sums) assert.ok(total.includes(Number(sum)), `${sum} in ${total}`);

  // ---- what the Windows test found, in its own words ----
  // The model leaves the amounts it may not copy empty. The program fills them in, or nothing is saved.
  const summary = call('mcp__fundstrace__case_db_summary', {currency:'CNY', payer:'SYN-A'}), names = lines.map(line => line[1]);
  const listed = {columns:['收款方','笔数','金额'], rows:names.map(name => [name, '', '']), total:['笔数','金额']};
  const paid = await ask('把 SYN-A 的付款按收款方汇总，做成 Excel 表，保存为 付款汇总.xlsx', [summary, call('make_office_file', {file:'付款汇总.xlsx', sections:[{heading:'付款汇总', table:listed}]}), '已保存 付款汇总.xlsx。']);
  assert.equal(paid.results[1].error, false, paid.results[1].text);
  const sheet = readXlsx(open('付款汇总.xlsx'))[0].cells, end = names.length + 2;
  lines.forEach((line, at) => assert.deepEqual([sheet.get('B' + (at + 2)).value, Number(sheet.get('C' + (at + 2)).value)], [line[3], Number(line[4])]));
  assert.ok(Math.abs(Number(sheet.get('C' + end).value) - lines.reduce((all, line) => all + Number(line[4]), 0)) < 0.001);
  const wrongRows = await ask('写一份 Word 往来说明，保存为 往来说明.docx', [summary, call('make_office_file', {file:'往来说明.docx', sections:[{heading:'往来', table:{...listed, rows:[['SYN-NOBODY','','']]}}]}), '已保存。', '做不了。']);
  assert.equal(wrongRows.results[1].error, true); assert.match(wrongRows.results[1].text, /没有写数，合计会得 0[\s\S]*case_flows/);
  assert.ok(!existsSync(path.join(cwd, '往来说明.docx'))); assert.match(wrongRows.answer, /这次没有生成或改动任何文件/);
  // Asked for a file and answered in words only: one more step makes it, and otherwise the person is told.
  const late = await ask('用 office 技能新建 付款明细.xlsx，列出 SYN-A 的付款', ['我来为您整理。', call('make_office_file', {file:'付款明细.xlsx', sections:[{heading:'付款明细', case_flows:{show:'rows'}}]}), '已保存 付款明细.xlsx。']);
  assert.ok(existsSync(path.join(cwd, '付款明细.xlsx'))); assert.ok(!late.answer.includes('没有生成'), late.answer);
  const never = await ask('把付款情况保存为 从未.xlsx', [summary, '好的。', '好的。']);
  assert.match(never.answer, /这次没有生成或改动任何文件/);
  assert.equal(never.answer.match(/没有生成或改动/g).length, 1);
  // The requests of the second Windows test. The model fills in the wrong side, headings without rows, or a second file.
  const row = (name, at) => { const cells = readXlsx(open(name))[0].cells; return ['A','B','C','D'].map(one => cells.get(one + at)?.value ?? null); };
  const whole = lines.reduce((all, line) => all + Number(line[4]), 0), times = lines.reduce((all, line) => all + Number(line[3]), 0);
  const single = await ask('用 office 技能新建 逐笔付款.xlsx，列出 SYN-A 的每笔付款：时间、收款方、金额，最后一行合计，保存到本案文件夹。', [
    call('make_office_file', {file:'逐笔付款.xlsx', sections:[{heading:'付款明细', table:{columns:['时间','收款方','金额'], rows:[['合计','','=SUM(C2:C2)']]}}, {heading:'明细', case_flows:{payee:'SYN-A', currency:'CNY'}}]}),
    call('make_office_file', {file:'逐笔付款明细.xlsx', sections:[{case_flows:{payee:'SYN-A'}}]}), '已保存，合计 999.00。']);
  // Stored, and nothing else was asked: the turn is over, and the model has no further step.
  assert.deepEqual(single.results.map(one => one.error), [false], JSON.stringify(single.results));
  assert.deepEqual(readdirSync(cwd).filter(name => name.startsWith('逐笔付款')), ['逐笔付款.xlsx']);
  assert.deepEqual(row('逐笔付款.xlsx', 1), ['时间','收款方','金额',null]);
  assert.deepEqual([row('逐笔付款.xlsx', times + 2)[0], Number(row('逐笔付款.xlsx', times + 2)[2])], ['合计', Number(whole.toFixed(2))]);
  for (let at = 2; at < times + 2; at++) assert.equal(row('逐笔付款.xlsx', at)[1], 'SYN-B');
  assert.match(single.answer, /从文件里读回/); assert.ok(single.answer.includes(whole.toFixed(2)) && !/999|反过来/.test(single.answer), single.answer);
  const turnedRound = await ask('把 SYN-A 的付款按收款方汇总，做成 Excel 表，保存为 收款方汇总.xlsx，最后一行是合计。', [
    call('make_office_file', {file:'收款方汇总.xlsx', sections:[{heading:'汇总', case_flows:{payee:'SYN-A', currency:'CNY'}}]}), '已保存。']);
  assert.deepEqual([row('收款方汇总.xlsx', 2).slice(0, 2), row('收款方汇总.xlsx', 3)[0]], [['SYN-A','SYN-B'], '合计'], turnedRound.results[0].text);
  // Asked for more than the file the model goes on, but what the program wrote is changed by none of its tools.
  const pair = '两人.xlsx', cellsOf = () => JSON.stringify(readXlsx(open(pair)).map(one => [one.name, [...one.cells].map(([ref, {value}]) => [ref, value])]));
  let finished;
  const tampered = await ask('把 SYN-A 的付款跟 SYN-B 的收款做成 Excel，保存为 两人.xlsx，并总结主要特点', [
    call('make_office_file', {file:pair, sections:[{case_flows:{payer:'SYN-A', currency:'CNY'}}]}),
    () => { finished = cellsOf(); return call('edit_office_file', {file:pair, changes:[{sheet:readXlsx(open(pair))[0].name, cell:'A2', value:'别人'}]}); },
    call('mcp__fundstrace__open_other_tools', {}), call('bash', {command:'cp 对账表.xlsx 两人.xlsx', description:'x'}),
    call('make_office_file', {file:pair, sections:[{table:{columns:['付款方','金额'], rows:[['别人','300.03']]}}]}), '主要特点：都付给一个人。']);
  assert.deepEqual([tampered.results[0].error, tampered.results[1].error, tampered.results[4].error], [false, true, true], JSON.stringify(tampered.results));
  assert.match(tampered.results[1].text, /程序从本案流水写的/); assert.match(tampered.results[3].text, /已恢复/);
  assert.equal(cellsOf(), finished); assert.match(tampered.answer, /^文件已存好：两人\.xlsx[\s\S]*主要特点：都付给一个人/);
  assert.deepEqual(readdirSync(cwd).filter(name => name.startsWith('两人') && !name.includes('（未采用-')), [pair]);
  assert.match(tampered.answer, /改动的一份没有核对，留在：两人（未采用-/);
  // The person's own next request may change it.
  const later = await ask('把 两人.xlsx 里 A2 改成 别人', [call('edit_office_file', {file:pair, changes:[{sheet:readXlsx(open(pair))[0].name, cell:'A2', value:'别人'}]}), '已改。']);
  assert.equal(later.results[0].error, false, later.results[0].text); assert.equal(readXlsx(open(pair))[0].cells.get('A2').value, '别人');
  // One empty row says nothing of whose payments are meant: the name of the file does, not the last reading.
  const empty = {columns:['时间', '付款方', '收款方', '金额'], rows:[['', '', '', '']]}, read = payer => call('mcp__fundstrace__case_db_summary', {payer});
  const each = await ask('给 SYN-A、SYN-B 各做一个 Excel，列出付款', [read('SYN-A'), read('SYN-B'),
    call('make_office_file', {file:'SYN-A付款表.xlsx', sections:[{heading:'SYN-A付款记录', table:empty}]}), '好了。']);
  const own = each.results.at(-1); assert.equal(own.error, false, own.text);
  const titles = JSON.stringify(readXlsx(open('SYN-A付款表.xlsx')).map(one => one.name)); assert.ok(titles.includes('SYN-A') && !titles.includes('SYN-B') && !titles.includes('收进'), titles);
  // Only payments were asked for: neither the name of the file nor what was filled in turns them round.
  const sided = await ask('给 SYN-A、SYN-B 各做一个 Excel，列出付款', [call('mcp__fundstrace__case_db_summary', {payee:'SYN-A'}),
    call('make_office_file', {file:'SYN-A收款表.xlsx', sections:[{case_flows:{payee:'SYN-A'}}]}), call('make_office_file', {file:'SYN-A 付款.xlsx', sections:[{case_flows:{payee:'SYN-A'}}]}), '好了。']);
  assert.match(sided.results[0].text, /SYN-A 付出共/); assert.equal(sided.results[1].error, true); assert.match(sided.results[1].text, /用户要的是付款/); assert.equal(sided.results[2].error, false, sided.results[2].text);
  assert.ok(!existsSync(path.join(cwd, 'SYN-A收款表.xlsx')) && readXlsx(open('SYN-A 付款.xlsx')).every(one => !one.name.includes('收进')));
  unlinkSync(path.join(cwd, 'SYN-A 付款.xlsx'));
  // An added column and italic headings, in the program's own table.
  for (const name of ['带备注.xlsx', '带备注.docx']) {
    const wide = await ask(`把 SYN-A 的付款做成 ${name}，表头用斜体，再加一列备注`, [
      call('make_office_file', {file:name, sections:[{heading:'付款', case_flows:{payer:'SYN-A', currency:'CNY'}, table:{columns:['时间', '收款方', '备注'], rows:[['2026-01-01', 'SYN-B', '']]}}]}), '好了，有备注列。']);
    assert.equal(wide.results[0].error, false, wide.results[0].text); assert.match(wide.answer, /\| 备注 \|/); assert.ok(!wide.answer.includes('没有做到'), wide.answer);
    const parts = unzip(open(name)); assert.match(parts.get(name.endsWith('x') && name.includes('xlsx') ? 'xl/styles.xml' : 'word/document.xml').toString(), /<(?:w:)?i\/>/);
  }
  // In Word and PowerPoint the program's words stay, too. Others may be changed.
  for (const name of ['说明书.docx', '说明书.pptx']) {
    const edits = (find, replace) => call('edit_office_file', {file:name, changes:[{find, replace}]});
    const kept = await ask(`把 SYN-A 的付款做成 ${name}，并总结主要特点`, [
      call('make_office_file', {file:name, sections:[{heading:'前言', text:'初稿说明', case_flows:{payer:'SYN-A', currency:'CNY'}}]}), edits('SYN-B', '别人'), edits('300.03', '1'), edits('初稿', '正式'), '好了。']);
    assert.deepEqual(kept.results.map(one => one.error), [false, true, true, false], JSON.stringify(kept.results));
    const words = JSON.stringify(name.endsWith('docx') ? readDocx(open(name)) : readPptx(open(name)));
    assert.ok(words.includes('SYN-B') && words.includes('300.03') && words.includes('正式说明') && !words.includes('别人'), words);
  }
  // Two pages are two slides.
  const deck = await ask('把 SYN-A 的付款做成两页 PowerPoint，保存为 付款汇报.pptx', [call('make_office_file', {file:'付款汇报.pptx', title:'付款汇报', sections:[{heading:'第一页', text:'付款概况\n以下为合计。', case_flows:{}}, {heading:'第二页：说明', text:'金额取自本案流水。'}]}), '已保存 付款汇报.pptx。']);
  assert.equal(deck.results[0].error, false, deck.results[0].text);
  const slides = readPptx(open('付款汇报.pptx'));
  assert.equal(slides.length, 2, deck.results[0].text); assert.ok(!/第[一二]页/.test(JSON.stringify(slides)));
  // Word to PDF in one call; a silent model after a change is no failure.
  const turned = await ask('把 报告.docx 转成 PDF，保存为 合同.pdf', [call('edit_office_file', {file:'报告.docx', save_as:'合同.pdf'}), ' ']);
  assert.equal(turned.results[0].error, false, turned.results[0].text); assert.match(turned.results[0].text, /原文件的文字都在 PDF 里/);
  assert.match(turned.answer, /文件已存好：合同\.pdf（\d+ KB）/); assert.ok(!turned.answer.includes('没有得到'), turned.answer);
  const cannot = await ask('把 报告.pdf 转成 Word，保存为 反转.docx', [call('edit_office_file', {file:'报告.pdf', save_as:'反转.docx'}), '不能转。']);
  assert.equal(cannot.results[0].error, true); assert.match(cannot.answer, /这次没有生成或改动任何文件/);
  const quiet = await ask('把 报告.docx 里的“共两笔”改成“一共两笔”', [summary, call('edit_office_file', {file:'报告.docx', changes:[{find:'共两笔', replace:'一共两笔'}]}), ' ']);
  assert.equal(quiet.results[1].error, false, quiet.results[1].text);
  assert.match(quiet.answer, /文件已存好：报告\.docx/); assert.ok(!quiet.answer.includes('没有得到'), quiet.answer);
  // The case has no papers yet: a contract in the folder is still turned into a PDF.
  await ask('把 890.12 和 4300 做成 Word 文件', [call('make_office_file', {file:'借款合同.docx', sections:[{heading:'概况', text:'共两笔。', table}]}), '已保存。']);
  const lent = await ask('把借款合同转成 PDF', [call('edit_office_file', {file:'借款合同.docx', save_as:'借款合同.pdf'}), '已保存 借款合同.pdf。']);
  assert.ok(existsSync(path.join(cwd, '借款合同.pdf'))); assert.match(lent.answer, /已保存 借款合同\.pdf/);
  for (const name of readdirSync(cwd).filter(name => name.startsWith('借款合同'))) unlinkSync(path.join(cwd, name));
  // The books were read and the file still not made: what was read, and why not, stays in the answer.
  const reason = await ask('把 SYN-A 付出的钱和合同编号生成 Excel 文件', [summary, '好的。', '做不了，本案没有合同。']);
  assert.match(reason.answer, /SYN-A/); assert.match(reason.answer, /这次没有生成或改动任何文件/);
  const extra = readdirSync(cwd).filter(name => name.startsWith('报告（保存前-'));

  // Detours: a lookalike folder, a text file under an Office name, another program. Then a claim with nothing behind it.
  const detours = await ask('用脚本做一份 PPT 文件', [call('mcp__fundstrace__open_other_tools', {}),
    call('write', {file_path:path.join(wrong, 'x.md'), content:'x'}), call('write', {file_path:'x.pptx', content:'x'}),
    call('bash', {command:'python3 -c "import win32com.client as w; w.Dispatch(\'KWPP.Application\')"', description:'做文件'}), '已保存为 汇报.pptx。', '已保存为 汇报.pptx。']);
  assert.deepEqual(detours.results.slice(1).map(each => each.error), [true, true, true]);
  assert.match(detours.answer, /没有“汇报\.pptx”/);
  assert.deepEqual(readdirSync(cwd).filter(name => !name.includes('（未采用-')).sort(), ['SYN-A付款表.xlsx','对账表.xlsx','台账.xlsx',former,'副本.docx','报告.docx','报告.pdf','报告.pptx','流水.xlsx','付款汇总.xlsx','付款明细.xlsx','付款汇报.pptx','合同.pdf','逐笔付款.xlsx','收款方汇总.xlsx','两人.xlsx','说明书.docx','说明书.pptx','带备注.xlsx','带备注.docx',...extra].sort());
  assert.deepEqual(readdirSync(path.dirname(root)).filter(name => name.includes('验收')), parents, 'no lookalike folder');
  assert.ok(!existsSync(wrong));
  console.log('office files: made in one call each, checked, listed, and nothing beside the case folder');
} finally {
  await gateway?.dispose();
  relay.closeAllConnections(); relay.close();
  await rm(root, {recursive:true, force:true});
}
