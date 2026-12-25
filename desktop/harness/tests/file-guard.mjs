// An existing file of the case against the mistakes a small model made, in the real case Host with a scripted model.
// Synthetic files only, no FundsTrace service.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node 24.22.3> node desktop/harness/tests/file-guard.mjs
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {mkdtemp, readFile, readdir, realpath, rm, writeFile} from 'node:fs/promises';
import http from 'node:http';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {prepareHosts} from '../workbench/host.mjs';
import {zip} from '../workbench/office-zip.mjs';

const root = await realpath(await mkdtemp(path.join(tmpdir(), 'fundstrace-guard 案件 A-')));
const NS = 'http://schemas.openxmlformats.org/', TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.';
const word = amount => zip(Object.entries({
  '[Content_Types].xml':`<Types xmlns="${NS}package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="${TYPE}document.main+xml"/></Types>`,
  '_rels/.rels':`<Relationships xmlns="${NS}package/2006/relationships"><Relationship Id="rId1" Type="${NS}officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>`,
  'word/document.xml':`<w:document xmlns:w="${NS}wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>合计 ${amount} 元</w:t></w:r></w:p></w:body></w:document>`}));
let steps = [], seen = [];
const relay = http.createServer(async (req, res) => {
  let raw = '';
  for await (const chunk of req) raw += chunk;
  const body = JSON.parse(raw), next = body.tools?.length ? steps.shift() ?? '停' : '标题';
  if (body.tools?.length) seen.push(body.tools.map(one => one.function.name));
  const delta = typeof next === 'string' ? {role:'assistant', content:next}
    : {role:'assistant', tool_calls:[{index:0, id:randomUUID(), type:'function', function:{name:next[0], arguments:JSON.stringify(next[1])}}]};
  const meta = {id:randomUUID(), object:'chat.completion.chunk', model:body.model, created:1};
  res.writeHead(200, {'Content-Type':'text/event-stream'});
  for (const choice of [{delta, finish_reason:null}, {delta:{}, finish_reason:delta.tool_calls ? 'tool_calls' : 'stop'}])
    res.write('data: ' + JSON.stringify({...meta, choices:[{index:0, ...choice}]}) + '\n\n');
  res.end('data: [DONE]\n\n');
});
await new Promise(done => relay.listen(0, '127.0.0.1', done));
let host;
try {
  const startHost = await prepareHosts({runtimeDir:process.env.FT_HARNESS_STAGE, nodePath:process.env.FT_HARNESS_NODE, temporaryRoot:root,
    localModel:async () => ({baseUrl:`http://127.0.0.1:${relay.address().port}/v1`, model:'qwen35-9b', apiKey:'synthetic'})});
  host = await startHost({caseId:'1', caseKey:'1-x', identity:'case-1', signal:new AbortController().signal});
  const rpc = async (method, request) => {
    const response = await fetch(`http://127.0.0.1:${host.port}/api/${method}`, {method:'POST', headers:{'content-type':'application/json', 'x-ft-harness':host.peer},
      body:JSON.stringify({type:'client-request', rpcId:randomUUID(), method, payload:{args:{request}}})});
    const {result} = await response.json();
    if (!result?.ok) throw Error(method + ' ' + JSON.stringify(result?.error ?? response.status));
    return result.value;
  };
  const file = path.join(host.work, '说明.docx'), original = word('4,321.00'), source = path.join(root, '新.bin');
  await writeFile(file, original); await writeFile(source, word('5,432.10')); await writeFile(path.join(root, '坏.bin'), word('</w:t> &'));
  const {sessionId} = await rpc('session/create', {cwd:host.work});
  const ask = async script => {
    steps = script;
    await rpc('session/prompt', {sessionId, requestId:randomUUID(), mode:'queue', content:[{type:'text', text:'把说明.docx 里的 4,321.00 改成 5,432.10'}]});
    assert.equal((await rpc('session/wait', {sessionId, timeoutMs:60000})).reason, 'idle');
    const {records} = await rpc('session/page', {address:{kind:'session', sessionId}, maxMessages:200});
    const events = records.filter(one => one.type === 'event').map(one => one.event);
    const words = message => message.content.map(one => one.text ?? '').join('');
    return {results:events.filter(one => one.type === 'tool/result').map(one => words(one.data.message)), answer:words(events.filter(one => one.type === 'assistant/message').at(-1).data.message)};
  };
  const shell = process.platform === 'win32' ? 'pwsh' : 'bash', copy = (from, to) => [shell, {command:process.platform === 'win32' ? `Copy-Item -Force "${from}" "${to}"` : `cp "${from}" "${to}"`, description:'改文件'}];

  // As it happened on the acceptance machine: the plain text tool on a Word file. Then the same by a command.
  const first = await ask([['write', {file_path:file, content:'说明.docx'}], [shell, {command:'echo 说明.docx > 说明.docx', description:'改文件'}], '已改好。']);
  assert.match(first.results[0], /是Word 文件.*没有执行/); assert.match(first.results[1], /已恢复成改之前的文件/);
  assert.match(first.answer, /已改好。[\s\S]*程序核对[\s\S]*已恢复/);
  assert.deepEqual(await readFile(file), original);
  // A whole package whose text no office program can read.
  const torn = await ask([copy(path.join(root, '坏.bin'), file), '已改好。']);
  assert.match(torn.results.at(-1), /已经打不开，已恢复/); assert.deepEqual(await readFile(file), original);
  // A sound change stays, and the former version is there to open.
  const second = await ask([copy(source, file), '已改好。']);
  assert.match(second.results.at(-1), /内容改动 2 处.*4,321\.00.*5,432\.10/);
  const names = await readdir(host.work), kept = names.find(name => name.includes('保存前'));
  assert.deepEqual(names.filter(name => !name.includes('未采用')).sort(), ['说明.docx', kept].sort()); assert.deepEqual(await readFile(path.join(host.work, kept)), original);
  assert.ok(second.answer.includes(kept));
  console.log('file guard: a broken Word file is put back, a sound change keeps the former version beside it');
} finally {
  await host?.stop();
  relay.closeAllConnections(); relay.close();
  await rm(root, {recursive:true, force:true});
}
