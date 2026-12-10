import assert from 'node:assert/strict';
import {mkdtemp, readFile, realpath, rm, stat} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import { _electron as electron } from 'playwright-core';
import {verifyHarnessFlow} from './flow.mjs';

const desktop = fileURLToPath(new URL('../../',import.meta.url));
const gateDir = await mkdtemp(path.join(tmpdir(),'fundstrace-flow-'));
// 完全权限 (the default) reaches files outside the case folder; a FundsTrace-protected place stays refused.
const outsideDir = await mkdtemp(path.join(tmpdir(),'fundstrace-outside-')), guardedDir = await mkdtemp(path.join(tmpdir(),'fundstrace-guarded-'));
const env = {...process.env, FT_HARNESS_TEST_GATE:gateDir, FT_AGENT_PROTECTED_PATHS:guardedDir};
delete env.ELECTRON_RUN_AS_NODE;
let app;
async function until(read,description) {
  for(let i=0;i<180;i++){ const result=await read(); if(result)return result; await delay(250); }
  throw Error(description);
}
try {
  app = await electron.launch({args:[desktop,'--synthetic','--agent-workbench','--agent-workbench-acceptance'],
    executablePath:process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop,'package.json'))('electron'),env,timeout:60000});
  const page=await until(()=>app.context().pages().find(p=>/^http:\/\/127\.0\.0\.1:\d+\//.test(p.url())), 'The synthetic canvas did not open');
  await page.locator('#caseSelect option').first().waitFor({state:'attached'});
  await page.waitForFunction(()=>typeof window.FundsAgentPanel?.toggle==='function' && new URL(location.href).searchParams.has('case_id'));
  assert.equal(await page.locator('#ft-agent-workbench').count(),0);
  const choices=await page.locator('#caseSelect').evaluate(select=>Array.from(select.options,option=>option.value).filter(id=>/^[1-9]\d*$/.test(id)));
  const original=await page.locator('#caseSelect').inputValue(), other=choices.find(id=>id!==original);
  assert.ok(other,'the seed must contain a second case');
  // The Agent panel docks beside the canvas; its live conversation is the official Harness frame inside it.
  const chatFrame = () => page.frames().find(f => /\/__agent\/[0-9a-f-]{36}\/$/.test(f.url()) && f.parentFrame()?.url().includes('/__agent/ui/'));
  async function open(previous) {
    await page.waitForFunction(() => !document.getElementById('agentPreviewDock')?.hidden || (window.FundsAgentPanel?.toggle(), false), null, {timeout:45000}).catch(() => {});
    const frame=await until(()=>{ const f=chatFrame(); return f && f.url()!==previous ? f : null; },'Official frame never navigated');
    assert.equal(new URL(frame.url()).origin,new URL(page.url()).origin);
    return frame;
  }
  const first=await open();
  const proof=await verifyHarnessFlow(first,gateDir);
  const transcriptText=()=>first.locator('[data-conversation-region="chat"]').first().innerText();
  async function askWrite(target){
    const composer=first.locator('[data-conversation-variant=main] [data-composer-input]').first();
    await composer.click(); await composer.pressSequentially('FT-WRITE '+target,{delay:5}); await composer.press('Enter');
    return until(async()=>{const text=await transcriptText();const at=text.lastIndexOf('FT-WRITE '+target);const after=at<0?'':text.slice(at);
      return /write-ok/.test(after)?'ok':/write-denied/.test(after)?'denied':null;},'No answer to the write check');
  }
  const outsideFile=path.join(await realpath(outsideDir),'agent-note.md'), guardedFile=path.join(await realpath(guardedDir),'planted.md');
  assert.equal(await askWrite(outsideFile),'ok','完全权限 did not write outside the case folder');
  assert.equal((await readFile(outsideFile,'utf8')).trim(),'synthetic file-access check');
  assert.equal(await askWrite(guardedFile),'denied','a protected place was writable');
  assert.equal(await stat(guardedFile).then(()=>true,()=>false),false);
  // 案件内修改 in the same conversation: upstream itself keeps writes inside the case folder.
  const composerNow=first.locator('[data-conversation-variant=main] [data-composer-input]').first();
  await composerNow.click(); await composerNow.pressSequentially('/permission workspace-write',{delay:5}); await composerNow.press('Enter');
  await delay(1500);
  const narrowFile=path.join(await realpath(outsideDir),'narrow.md');
  // Upstream asks before writing outside (an escalation the user may approve); unanswered, nothing is written.
  const narrowAnswer=await askWrite(narrowFile).catch(()=>'awaiting approval');
  assert.notEqual(narrowAnswer,'ok','案件内修改 wrote outside the case folder without approval');
  assert.equal(await stat(narrowFile).then(()=>true,()=>false),false);
  const oldPath=new URL(first.url()).pathname;
  // A captured path alone is not sufficient admission even while active.
  assert.equal((await fetch(first.url())).status,403);
  await page.evaluate(path=>new Promise((resolve,reject)=>{
    const url=new URL(path+'api/remote.mux',location.origin);url.protocol='ws:';
    const socket=new WebSocket(url);
    socket.onopen=()=>{window.oldAgentSocket=socket;resolve();};socket.onerror=reject;
  }),oldPath);
  await page.locator('#caseSelect').selectOption(other);
  await page.waitForFunction(()=>window.oldAgentSocket.readyState===WebSocket.CLOSED,null,{timeout:45000});
  const staleStatus=()=>page.evaluate(path=>fetch(path,{cache:'no-store'}).then(r=>r.status),oldPath);
  assert.equal(await staleStatus(),410);
  const second=await open(first.url());
  await second.locator('[data-conversation-variant=main] [data-composer-input]').first().waitFor({timeout:45000});
  assert.notEqual(new URL(second.url()).pathname,oldPath);
  const isolated=await second.evaluate(async sessionId=>{
    const method='session/page';
    const response=await fetch('api/'+method,{method:'POST',headers:{'content-type':'application/json'},
      body:JSON.stringify({type:'client-request',rpcId:crypto.randomUUID(),method,
        payload:{args:{request:{address:{kind:'session',sessionId},maxMessages:12}}}})});
    const {result}=await response.json();
    return {ok:result.ok,records:result.value?.records?.length};
  },proof.sessionId);
  assert.ok(isolated.ok===false || isolated.records===0);
  assert.ok(!await second.locator('body').innerText().then(text=>text.includes(proof.input)));
  await page.locator('#caseSelect').selectOption(original);
  // Back on the first case its conversation opens again (a fresh case Host carrying the same settings).
  const third=await open(second.url());
  await third.locator('[data-conversation-variant=main] [data-composer-input]').first().waitFor({timeout:45000});
  assert.equal(await staleStatus(),410);
  // Font choices on the settings page reach the open conversation and follow a later change back.
  const setFont=value=>page.evaluate(async value=>{const s=window.FundsDesktopHarnessSettings;const v=await s.read();
    await s.change({type:'set',id:'fontSize',value,revision:v.fields.fontSize.revision});},value);
  const fontPx=()=>third.evaluate(()=>getComputedStyle(document.body).getPropertyValue('--dsh-content-font-size').trim());
  const fontBefore=await fontPx();
  await setFont(17);
  await until(async()=>await fontPx()==='17px','The conversation did not take the font size');
  await setFont(Number.parseInt(fontBefore,10)||14);
  await until(async()=>await fontPx()===fontBefore,'The conversation did not follow the font size back');
  console.log(JSON.stringify({fullAccessWritesOutside:true,protectedRefused:true,caseOnlyOutsideNotWritten:true,fontSizeFollowsSettings:true,caseRebind:'A-B-A',reopened:true,staleHttp:410,oldSocket:'closed',priorSessionUnreadable:true,unownedHttp:403,flow:proof}));
} finally {
  await app?.close();
  await rm(gateDir,{recursive:true,force:true});
  await rm(outsideDir,{recursive:true,force:true}); await rm(guardedDir,{recursive:true,force:true});
}
