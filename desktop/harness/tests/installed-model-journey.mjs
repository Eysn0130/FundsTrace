// Disposable GitHub Windows runner, verified NSIS install. Synthetic preview only. Public weights, no user profiles.

import { execFile, spawn } from 'node:child_process';
import { promisify } from 'node:util';
import { promises as fs, createReadStream } from 'node:fs';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import os from 'node:os';
import assert from 'node:assert/strict';
import { largeImport, requireLarge, rowsAsked } from './installed-large-import.mjs';
import { oldCase, oldRowsAsked } from './installed-derivation.mjs';

assert.equal(process.platform,'win32');
assert.equal(process.env.RUNNER_ENVIRONMENT,'github-hosted');
const largeRows=rowsAsked(process.env.FT_LARGE_IMPORT_ROWS);
if(largeRows)console.log('FTQA large original bytes',requireLarge(largeRows));
assert.equal(process.env.GITHUB_ACTIONS,'true');
const oldRows=oldRowsAsked(process.env.FT_OLD_CASE_ROWS);
const install=path.join(process.env.RUNNER_TEMP,'FTModelTest');
const root=path.join(process.env.LOCALAPPDATA,'FundsTrace','models');
const files=JSON.parse(await fs.readFile('desktop/model-manifest.json','utf8')).files;
const first=files[0], local=path.join(root,first.name);
const nativeDialog=fileURLToPath(new URL('choose-verified-model.ps1',import.meta.url));
let stage='launch', child, socket, page, state, sequence=0;
const calls=new Map();
async function send(method,params={},sessionId) {
  const id=++sequence;
  return new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{calls.delete(id);reject(Error('command'));},30000).unref();
    calls.set(id,msg=>{clearTimeout(timer);calls.delete(id);if(msg.error)reject(Error('command'));else resolve(msg.result);});
    socket.send(JSON.stringify({id,method,params,sessionId}));
  });
}
async function evaluate(expression) {
  const result=await send('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true},page);
  if(result.exceptionDetails)throw Error('app evaluation');
  return result.result.value;
}
async function click(selector) {
  const pos=await until(()=>evaluate('(()=>{const el=document.querySelector('+JSON.stringify(selector)+');if(!el||el.disabled||!el.getClientRects().length)return null; const r=el.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2};})()'),20000);
  for(const type of ['mousePressed','mouseReleased'])await send('Input.dispatchMouseEvent',{type,...pos,button:'left',clickCount:1},page);
}

const phase=label=>{ stage=label; console.log('FTQA',stage); };
async function until(read,limit=180000) {
  const end=Date.now()+limit;
  while (Date.now()<end) {
    if (child?.exitCode!==null) throw Error('exit');
    const result=await read();
    if (result) return result;
    await delay(240);
  }
  throw Error('timeout');
}
async function start() {
  const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>!/^(FUND_|FUNDS_TRACE_|ELECTRON_|NODE_OPTIONS|GH_|GITHUB_TOKEN)/i.test(k)));
  child=spawn(path.join(install,'FundsTrace.exe'), ['--remote-debugging-port=0','--remote-debugging-address=127.0.0.1'],
    {cwd:install,env,stdio:['ignore','ignore','pipe']});
  let url,tail='';
  child.stderr.setEncoding('utf8');
  child.stderr.on('data',chunk=>{
    if(url)return;
    tail=(tail+chunk).slice(-4096);
    url=tail.match(/DevTools listening on (ws:\/\/127\.0\.0\.1:\d+\/devtools\/browser\/[a-zA-Z0-9-]+)\s/)?.[1];
  });
  socket=new WebSocket(await until(()=>url,60000));
  await once(socket,'open');
  socket.addEventListener('message',e=>{const msg=JSON.parse(String(e.data));if(msg.id)calls.get(msg.id)?.(msg);});
  phase('workbench');
  let previous='';
  const target=await until(async()=>{
    const {targetInfos:lines}=await send('Target.getTargets');
    const summary=lines.map(({type,url})=>type+'-'+url.split(':')[0]).sort().join(',');
    if(summary!==previous){console.log('FTQA renderers',summary);previous=summary;}
    return lines.find(t=>{
      if(t.type!=='page'||!t.url.startsWith('http://127.0.0.1:'))return false;
      return new URL(t.url).pathname==='/';
    });
  });
  page=(await send('Target.attachToTarget',{targetId:target.targetId,flatten:true})).sessionId;
  const answered=Date.now();
  phase('waiting for model controls');
  await until(()=>evaluate("document.readyState==='complete' && !!document.querySelector('#graphContainer') && !!window.FundsDesktopModels"));
  await until(async()=>!['verifying','unavailable'].includes((await snapshot()).phase));
  return {answered};
}
// Put a file of this computer into the page, as window.ftFile.files[0].
async function hold(file) {
  const {result}=await send('Runtime.evaluate',{expression:"window.ftFile=Object.assign(document.createElement('input'),{type:'file'})"},page);
  await send('DOM.setFileInputFiles',{files:[file],objectId:result.objectId},page);
}
async function snapshot(){
  state=await evaluate('window.FundsDesktopModels.state()');
  return state;
}
async function panel(){
  if(!await evaluate("document.querySelector('#fundsModelPanel').matches(':popover-open')")) await click('funds-desktop-models .funds-model-button');
  await until(()=>evaluate("document.querySelector('#fundsModelPanel').matches(':popover-open')"),15000);
}
async function action(name){
  await panel();
  await click('#fundsModelPanel button[data-action="'+name+'"]');
}
async function stop(){
  if(!child || child.exitCode!==null)return;
  const shutdown=once(child,'exit');
  phase('close installed window');
  const close=spawn('pwsh',['-NoProfile','-NonInteractive','-Command',
    '(Get-Process -Id '+child.pid+').CloseMainWindow()'],{stdio:'ignore'});
  await once(close,'exit');
  await Promise.race([shutdown,delay(30000,0,{ref:false})]);
  console.log('FTQA app exit',child.exitCode);
  assert.equal(child.exitCode,0);
  socket?.close();socket=null;
}
async function verify(file) {
  const p=path.join(root,file.name);
  assert.equal((await fs.stat(p)).size,file.bytes);
  const hash=createHash('sha256');
  for await(const bytes of createReadStream(p))hash.update(bytes);
  assert.equal(hash.digest('hex'),file.sha256);
}
async function progress() {
  const chunks=JSON.parse(await fs.readFile(local+'.part.json','utf8')).written;
  return chunks.reduce((n,x)=>n+x,0);
}
async function choose(offline) {
  phase('native picker');
  const picker=spawn('pwsh',['-NoProfile','-NonInteractive','-File',nativeDialog,'-OwnerProcess',String(child.pid),'-VerifiedFile',offline],{stdio:['ignore','inherit','inherit']});
  const chosen=once(picker,'exit');
  await click('#fundsModelPanel .funds-model-actions button:not(.primary)');
  const picked=(await chosen)[0];console.log('FTQA owned file picker exit',picked);assert.equal(picked,0);
}
async function checkFrozenBackend() {
  phase('preview one synthetic CSV through the installed workbench');
  const source='交易时间,交易金额,标记,账号,对方\n2026-01-01 10:00:00,100.25,J,SYN-A,SYN-B\n\n2026-01-01 10:05:00,22.50,D,SYN-A,SYN-C\n2026-01-01 10:07:00,3.00,J,SYN-A,\n2026-01-01 10:09:00,4.00,D,SYN-A,SYN-D\n';
  const stats=()=>evaluate("(async()=>{const r=await fetch('/api/v1/cases/1/stats');const j=await r.json();return r.ok && j.case_id==='1' && j.flows===0 && j.batches===0 && j.amount_total==='0.00';})()");
  assert.equal(await stats(),true);
  const preview=await evaluate(`(async()=>{
    const f=new FormData(); f.append('file',new File([${JSON.stringify(source)}],'SYN-MODELS.csv',{type:'text/csv'}));
    const r=await fetch('/api/v1/cases/1/imports/preview',{method:'POST',body:f});
    if(!r.ok)return {http:r.status};
    const v=await r.json();
    return {http:r.status,count:v.column_questions,revision:v.ready_evidence.revision,url:'/api/v1/cases/1/imports/'+encodeURIComponent(v.import_id)+'/column-decisions?revision='+encodeURIComponent(v.ready_evidence.revision)};
  })()`);
  console.log('FTQA preview',preview.http,preview.count);
  assert.equal(preview.http,200);
  assert.equal(preview.count,3);
  phase('wait for all preview cells');
  // The review of a weak first answer looks at the table with its tools before it answers. On a runner with four slow
  // processor cores that takes longer than the first version of this wait allowed, which knew only the blind vote.
  const asked=Date.now();
  let seen;
  const result=await until(async()=>{
    const row=await evaluate(`(async()=>{
      const r=await fetch(${JSON.stringify(preview.url)});
      if(!r.ok)return {http:r.status};
      const v=await r.json();
      return {http:r.status,revision:v.revision,pending:v.pending,planned:v.planned,
        count:new Set(v.questions.map(q=>q.position)).size,
        deciding:v.questions.some(q=>q.state==='deciding'),
        questions:v.questions.map(({position,field,column,state,reason})=>({position,field,column,state,reason})),
        decisions:v.decisions.map(d=>({position:d.position,revision:d.scope.preview_revision,field:d.field,
          column:d.column,basis:d.basis,status:d.status,admission:d.admission,first:d.first,review:d.review,
          threshold:d.gate.threshold,reviewAsked:d.material_counts.review_asked}))};
    })()`);
    seen=row;
    assert.equal(row.http,200);
    // The preview precedes publication of its background plan. As in
    // import-workflow.mjs, zero missing replies is meaningful only once
    // every announced cell exists and has reached its terminal state.
    return row.planned && row.count===preview.count && row.pending===0 && !row.deciding && row;
  },1200000).finally(()=>console.log('FTQA preview cells after',Math.round((Date.now()-asked)/1000),'s',JSON.stringify(seen)));
  const {questions,decisions}=result;
  assert.equal(result.revision,preview.revision);
  assert.equal(questions.length,3);
  console.log('FTQA preview outcomes',JSON.stringify(questions.map(q=>q.reason)));
  assert.deepEqual(questions.filter(q=>q.state==='undecided' && q.reason==='field_rule_only').map(q=>q.field).sort(),
    ['counter_account','counter_name']);
  assert.deepEqual(decisions.map(d=>[d.field,d.column,d.basis,d.status,d.admission]),
    [['direction',3,'model_header_choice','suggested','confirm_required']]);
  const [decision]=decisions;
  assert.equal(decision.revision,preview.revision);
  assert(questions.some(q=>q.position===decision.position && q.field==='C3' && q.column===3 &&
    q.state==='decided' && q.reason===null));
  phase('only synthetic column 3 suggested as direction, two counterpart questions retained');
  assert.equal(await stats(),true);

  // import_queue's paired-marker exception requires both first models to name
  // the field, at least one meeting the gate and a matching blind vote if weak.
  const roles=['d1-2b','d3-nano'];
  assert.equal(decision.threshold,'0.75');
  assert.deepEqual(decision.first.map(answer=>answer.model).sort(),roles);
  for(const answer of decision.first){
    assert.equal(answer.choice,'direction');
    assert(['ge_0_95','0_90_0_95','0_75_0_90','lt_0_75'].includes(answer.confidence_bucket));
  }
  const weak=decision.first.filter(answer=>answer.confidence_bucket==='lt_0_75').length;
  if(weak===0){
    assert.equal(decision.review,null);
    assert.equal(decision.reviewAsked,undefined);
  }else{
    assert.equal(weak,1);
    assert.equal(decision.reviewAsked,1);
    assert.deepEqual(decision.review,{model:'qwen35-9b',choice:'direction'});
    roles.push('qwen35-9b');
  }
  phase('verify frozen backend CPU servers and loaded libraries');
  // The lease loads both first roles and starts Qwen on demand. Inspect
  // immediately after the reply, before the 300-second idle unload.
  const script=fileURLToPath(new URL('installed-model-modules.ps1',import.meta.url));
  const {stdout}=await promisify(execFile)('pwsh',['-NoProfile','-NonInteractive','-File',script,
    '-OwnerProcess',String(child.pid)],{timeout:30000,windowsHide:true});
  const {backend,servers}=JSON.parse(stdout);
  assert(Number.isSafeInteger(backend) && backend>0);
  // Below 24 GiB of physical memory the first-answer models and Qwen are never loaded together
  // (model_runtime.SPLIT_BYTES): once the review has been asked, only Qwen is left.
  const resident=os.totalmem()<24*2**30 && roles.includes('qwen35-9b') ? ['qwen35-9b'] : roles;
  assert.deepEqual(servers.map(server=>server.alias).sort(),resident);
  assert.equal(new Set(servers.map(server=>server.pid)).size,resident.length);
  for(const server of servers){
    assert(Number.isSafeInteger(server.pid) && server.pid>0);
    assert.equal(server.parent,backend);
    assert.equal(server.weight,path.join(root,files.find(file=>file.id===server.alias).name));
  }
  console.log('FTQA verified installed CPU roles and module directories',resident.join(','));
}
async function run() {
  console.log('FTQA memory MiB',Math.floor(os.totalmem()/2**20));
  const lowOnly=process.argv[2]==='--low-memory-only', lowMemory=os.totalmem()<14*2**30;
  assert.deepEqual(process.argv.slice(2),lowOnly?['--low-memory-only']:[]);
  if(lowOnly && !lowMemory)throw Error('low-memory-only requires a machine below the memory floor');
  await start();
  if(lowMemory){
    phase('low-memory read-only explanation');
    assert.deepEqual(state,{phase:'unsupported'});
    await panel();
    assert.match(await evaluate("document.querySelector('#fundsModelPanel').innerText"),/内存不足 16 GB/);
    assert.equal(await evaluate("Array.from(document.querySelectorAll('#fundsModelPanel :is(button,input,[role=switch])')).filter(el=>el.getClientRects().length).length"),0);
    // The view blocks these actions itself. Exercise the installed Main through the preload bridge as well.
    for(const call of ['start()','pause()','import()','setAuto(true)','setAuto(false)']){
      phase('low-memory Main refusal '+call);
      assert.deepEqual(await evaluate('window.FundsDesktopModels.'+call),{phase:'unsupported'});
      assert.deepEqual(await snapshot(),{phase:'unsupported'});
    }
    await stop();
    phase('low-memory clean profile');
    await assert.rejects(fs.lstat(root),{code:'ENOENT'});
    const preferences=path.join(process.env.APPDATA,'FundsTrace','preferences.json');
    const saved=await fs.readFile(preferences,'utf8').catch(error=>{
      if(error.code==='ENOENT')return '{}';
      throw error;
    });
    assert.equal(Object.hasOwn(JSON.parse(saved),'fund_model_auto'),false);
    if(!lowOnly){
      phase('low-memory checks complete, full model journey not run');
      throw Error('low-memory');
    }
    phase('low-memory-only passed');
    return;
  }
  phase('entry shown');
  await panel();
  if(state.auto)await click('#fundsModelPanel [role=switch]');
  await until(async()=>!(await snapshot()).auto);
  const invalid=path.join(process.env.RUNNER_TEMP,'SYN-invalid.gguf');
  await fs.writeFile(invalid,'synthetic negative control',{flag:'wx'});
  await choose(invalid);
  await until(async()=>(await snapshot()).importCode==='IMPORT_UNKNOWN',15000);
  assert.equal(state.ready,0);
  phase('invalid file refused and no weights loaded');
  if(['idle','paused','error'].includes(state.phase)) await action('start');
  phase('downloading signed-off public weights');
  await until(async()=>{
    const cur=await snapshot();
    if(cur.phase==='error')throw Error('download');
    return cur.phase==='downloading' && cur.percent>=0.3;
  },240000);
  await action('pause');
  await until(async()=>(await snapshot()).phase==='paused');
  const count=await progress();
  assert(count>0 && count<first.bytes);
  await delay(1200);
  assert.equal(await progress(),count);
  console.log('FTQA paused at bytes',count);
  await action('start');
  await until(async()=>{
    const cur=await snapshot();
    if(cur.phase==='error')throw Error('resume');
    return cur.ready>0 || await progress().catch(()=>0)>count;
  });
  phase('resumed');
  let percent=0;
  await until(async()=>{
    const cur=await snapshot();
    if(cur.phase==='error')throw Error('transfer');
    if(cur.percent>=percent+10){percent=cur.percent; console.log('FTQA progress',percent);}
    return cur.phase==='ready';
  },2400000);
  await until(()=>evaluate("document.querySelector('funds-desktop-models').hidden"));
  for(const file of files)await verify(file);
  assert.equal(state.total,files.length);
  assert.equal(state.ready,files.length);
  phase('all manifest hashes match and entry hidden');
  await stop();
  phase('stage a verified file outside models on the same volume');
  const offline=path.join(await fs.mkdtemp(path.join(path.dirname(root),'offline-')),first.name);
  await fs.rename(local,offline);
  phase('reopen with first weight absent');
  await start();
  phase('wait for the installed workbench to scan the remaining weights');
  await until(async()=>{
    const cur=await snapshot();
    assert.notEqual(cur.phase,'downloading');
    return cur.phase==='paused' && cur.ready===files.length-1;
  },90000);
  assert.equal(state.total,files.length);
  assert.equal(state.ready,files.length-1);assert.equal(state.auto,false);
  await panel();
  await choose(offline);
  await until(async()=>(await snapshot()).phase==='ready');
  assert.equal(state.importCode,'IMPORTED');
  assert.equal(state.total,files.length);
  assert.equal(state.ready,files.length);
  await until(()=>evaluate("document.querySelector('funds-desktop-models').hidden"));
  await verify(first);
  phase('offline import passed and entry hidden');
  await checkFrozenBackend();
  // Only when asked for: a large synthetic import beside the loaded models, for computers below 24 GiB.
  if(largeRows)await largeImport({rows:largeRows,evaluate,until,phase});
  // Only when asked for: a large case an earlier version left, opened again. Run it without the import above.
  if(oldRows)await oldCase({rows:oldRows,python:process.env.FT_DUCKDB_PYTHON,start,stop,hold,evaluate,until,phase});
  await stop();
  phase('passed');
}
try {
  await run();
} catch (failure) {
  console.log('FTQA error',failure.name,failure.code,String(failure.stack).match(/installed-model-journey[.]mjs:(\d+)/)?.[1]);
  console.log('FTQA failed',stage,state?.phase,state?.percent,state?.errorCode,state?.importCode);
  process.exitCode=1;
  await stop().catch(()=>{ if(child?.exitCode===null)child.kill(); });
  socket?.close();
}
