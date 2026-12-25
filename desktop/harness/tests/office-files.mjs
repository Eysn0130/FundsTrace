// Files made in the real case Host: official Web profile, its LibreOffice, FundsTrace's gateway and case tools, and a
// scripted model that makes the mistakes a small one made. Called by tests/test_agent_file_host.py on loopback with
// synthetic books only.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {existsSync, readdirSync, readFileSync, writeFileSync} from 'node:fs';
import {mkdtemp, realpath, rm} from 'node:fs/promises';
import http from 'node:http';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createGateway} from '../workbench/gateway.mjs';
import {prepareHosts} from '../workbench/host.mjs';
import {readDocx, readPdf, readPptx, readXlsx} from '../workbench/office-read.mjs';

const {port, token, caseId, canvasId, revision, sums} = JSON.parse(readFileSync(0, 'utf8'));
const root = await realpath(await mkdtemp(path.join(tmpdir(), '验收D资料 v2 张 San-')));
const table = {columns:['日期','收款账号','金额'], rows:[['2025-01-02','0012345678901234567','890.12'],['2025-01-03','6222020000000000123','4300']], total:['金额']};
const call = (name, args) => ({name, arguments:args});
let cwd, steps = [], seen, failure;
const relay = http.createServer(async (req, res) => {
  let raw = '';
  for await (const chunk of req) raw += chunk;
  const body = JSON.parse(raw), title = !body.tools?.length;
  if (!title) { seen.push(body); if (!steps.length) failure = Error('one step too many'); }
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
  const total = [...readXlsx(open('流水.xlsx'))[0].cells.values()].filter(cell => !cell.text && cell.value).map(cell => Number(cell.value));
  for (const sum of sums) assert.ok(total.includes(Number(sum)), `${sum} in ${total}`);

  // Detours: a lookalike folder, a text file under an Office name, another program. Then a claim with nothing behind it.
  const detours = await ask('用脚本做一份 PPT 文件', [call('mcp__fundstrace__open_other_tools', {}),
    call('write', {file_path:path.join(wrong, 'x.md'), content:'x'}), call('write', {file_path:'x.pptx', content:'x'}),
    call('bash', {command:'python3 -c "import win32com.client as w; w.Dispatch(\'KWPP.Application\')"', description:'做文件'}), '已保存为 汇报.pptx。']);
  assert.deepEqual(detours.results.slice(1).map(each => each.error), [true, true, true]);
  assert.match(detours.answer, /没有“汇报\.pptx”/);
  assert.deepEqual(readdirSync(cwd).sort(), ['对账表.xlsx','台账.xlsx',former,'副本.docx','报告.docx','报告.pdf','报告.pptx','流水.xlsx'].sort());
  assert.deepEqual(readdirSync(path.dirname(root)).filter(name => name.includes('验收')), parents, 'no lookalike folder');
  assert.ok(!existsSync(wrong));
  console.log('office files: made in one call each, checked, listed, and nothing beside the case folder');
} finally {
  await gateway?.dispose();
  relay.closeAllConnections(); relay.close();
  await rm(root, {recursive:true, force:true});
}
