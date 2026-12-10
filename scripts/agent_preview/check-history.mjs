// Cold-start the packaged application twice using only a disposable profile and its bundled DSH.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdtemp,mkdir,rm,writeFile} from 'node:fs/promises';
import {fileURLToPath,pathToFileURL} from 'node:url';
import path from 'node:path';
const appPath=process.argv[2];if(process.platform!=='darwin'||!path.isAbsolute(appPath||''))throw Error('Pass a locally built macOS FundsTrace.app path');
const {_electron}=await import(process.env.FT_PLAYWRIGHT_MODULE?pathToFileURL(process.env.FT_PLAYWRIGHT_MODULE):'playwright');
const root=await mkdtemp('/private/tmp/ft-cold-history-'),resources=path.join(appPath,'Contents/Resources');
const node=path.join(resources,'harness-node/bin/node'),cli=path.join(resources,'harness-runtime/node_modules/@deepseek-ai/dsh/lib/bin.js');
let app,child;
async function seed(){
  const home=path.join(root,'data/agent-harness'),dsh=path.join(home,'dsh');await mkdir(dsh,{recursive:true});
  const fixture=fileURLToPath(new URL('./history-fixture.mjs',import.meta.url)),patch=root+'/fixture.yml';
  await writeFile(patch,'- insert:\n    - id: isolated-history-source\n      name: '+JSON.stringify(fixture)+'\n');
  const sb=root+'/deny.sb';await writeFile(sb,'(version 1)(allow default)(deny file-write*)(allow file-write* (subpath '+JSON.stringify(root)+') (literal "/dev/null"))(deny network-outbound)(allow network-outbound (remote ip "localhost:*"))');
  child=spawn('/usr/bin/sandbox-exec',['-f',sb,node,'--expose-internals',cli,'--profile','web','--patch',patch,'--no-open','--host','127.0.0.1','--port','0'],{cwd:root,env:{HOME:home,DSH_HOME:dsh,FT_HISTORY_FIXTURE:root,PATH:path.dirname(node)+':/usr/bin:/bin',TMPDIR:root,DSH_TELEMETRY_DISABLED:'1'},stdio:['ignore','ignore','ignore','ipc']});
  const result=await new Promise((ok,fail)=>{
    const timer=setTimeout(()=>fail(Error('Seed timeout')),30000);
    child.once('exit',()=>{clearTimeout(timer);fail(Error('Seed exited'))});child.on('message',m=>{
      if(m.fixtureReady)child.send('seed-history');
      if(m.receipt||m.failure){clearTimeout(timer);m.receipt?ok(m.receipt):fail(Error(m.failure))}
    });
  });
  const ended=once(child,'exit');child.kill('SIGTERM');const t=setTimeout(()=>child.kill('SIGKILL'),3500);await ended;clearTimeout(t);child=null;
  return result;
}
async function launch(){
  app=await _electron.launch({executablePath:path.join(appPath,'Contents/MacOS/FundsTrace'),
    args:['--user-data-dir='+root+'/data','--proxy-server=http://127.0.0.1:1','--proxy-bypass-list=127.0.0.1;localhost'],
    cwd:root,env:{PATH:'/usr/bin:/bin',HOME:root,TMPDIR:root,LANG:'zh_CN.UTF-8'},timeout:50000});
  assert.equal(await app.evaluate(({app})=>app.isPackaged),true);
  const limit=Date.now()+50000;let p;
  while(!(p=app.context().pages().find(p=>/^http:\/\/127\.0\.0\.1:\d+\//.test(p.url())))){if(Date.now()>limit)throw Error('Workbench not ready');await new Promise(r=>setTimeout(r,100))}
  await p.waitForFunction(()=>!!window.FundsSessionHistory?.open&&document.querySelector('#caseSelect')?.options.length>0);
  p.setDefaultTimeout(18000);return p;
}
async function chooseCase(p,id){await p.locator('#caseSelect').selectOption(id);await p.waitForFunction(id=>String(caseContext().caseId)===id,id)}
async function bind(p,id,key){
  await chooseCase(p,id);await p.locator('#navSettings').click();const m=p.locator('#fundsAppearanceSettings');
  await m.getByRole('tab',{name:'会话',exact:true}).click();
  const row=m.locator('.ft-pref-row').filter({hasText:'合成工作区 '+key});
  await row.getByRole('button',{name:'关联到本案'}).click();
  await m.getByRole('dialog',{name:'关联工作区？'}).getByRole('button',{name:'关联工作区',exact:true}).click();
  await row.getByRole('button',{name:'解除关联'}).waitFor();await m.locator('[data-settings-close]').click();
}
try{
  const source=await seed();
  let p=await launch();
  const ids=await p.evaluate(async()=>{
    const a=await fetch('/api/cases',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:'合成验收甲案'})}).then(r=>r.json());
    const b=await fetch('/api/cases',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:'合成验收乙案'})}).then(r=>r.json());
    await refreshManagedCases();return [String(a.id),String(b.id)];
  });
  await bind(p,ids[0],'A');await bind(p,ids[1],'B');
  const firstPid=app.process().pid;
  await app.close();app=null;
  p=await launch();assert.notEqual(app.process().pid,firstPid);await chooseCase(p,ids[1]);
  await p.getByRole('button',{name:'全局搜索',exact:true}).click();
  const dlg=p.getByRole('dialog',{name:'全局搜索'}),input=dlg.getByRole('combobox');
  await input.fill('银杏校验词');
  const a=dlg.getByRole('option').filter({hasText:'合成答复 A 17'});await a.waitFor();
  await dlg.getByRole('option').filter({hasText:'合成答复 B 17'}).waitFor();
  assert.equal(await dlg.getByRole('option').count(),2);
  if(process.env.FT_HISTORY_SCREENSHOTS){
    await mkdir(process.env.FT_HISTORY_SCREENSHOTS,{recursive:true});
    await p.screenshot({path:path.join(process.env.FT_HISTORY_SCREENSHOTS,'乙案搜索历史正文.png'),scale:'css'});
  }
  await a.click();const panel=p.locator('.ft-history-transcript');
  await panel.locator('article[aria-current=true] mark').waitFor();
  assert.equal(await p.locator('#caseSelect').inputValue(),ids[0]);assert.equal(await panel.getAttribute('data-session-id'),source.A.sessionId);
  const message=panel.locator('article[aria-current=true]');
  assert.deepEqual(await message.evaluate(e=>[e.dataset.messageId,Number(e.dataset.seq),e.dataset.role,e===document.activeElement]),[source.A.messageId,source.A.seq,'assistant',true]);
  assert.equal(await message.locator('mark').innerText(),'银杏校验词');
  assert.ok(await message.evaluate(e=>{const box=e.getBoundingClientRect(),clip=e.parentElement.getBoundingClientRect();return box.top>=clip.top&&box.bottom<=clip.bottom}));
  if(process.env.FT_HISTORY_SCREENSHOTS){await p.screenshot({path:path.join(process.env.FT_HISTORY_SCREENSHOTS,'重启后定位消息.png'),scale:'css'})}
  await p.getByRole('button',{name:'全局搜索',exact:true}).click();await p.getByRole('combobox',{name:'搜索所有案件'}).press('Escape');
  const initialCount=await panel.locator('article').count();
  await panel.getByRole('button',{name:'查看后续消息'}).click();await p.waitForFunction(n=>document.querySelectorAll('.ft-history-scroll article').length>n,initialCount);
  await panel.getByRole('button',{name:'查看更早消息'}).click();
  const result=await p.evaluate(async({ids,source})=>{
    const history=window.FundsDesktopHarnessSettings.history;
    const refuse=async action=>{try{await history(action);return false}catch{return true}};
    const req={op:'read',caseId:ids[0],...source.A};
    const safe=await history({op:'search',query:'不应检索的内部文本'});let cursor,seen=new Set();
    do{const page=await history({op:'search',query:'合成提问 A',cursor});for(const h of page.items)seen.add(h.messageId);cursor=page.next}while(cursor);
    return [await refuse({...req,caseId:ids[1]}),await refuse({...req,messageId:source.B.messageId}),await refuse({...req,sessionId:source.unbound.sessionId}),safe.items.length,seen.size];
  },{ids,source});
  assert.deepEqual(result,[true,true,true,0,32]);
  await p.locator('#navSettings').click();
  const settings=p.locator('#fundsAppearanceSettings');await settings.getByRole('tab',{name:'会话',exact:true}).click();
  await settings.locator('.ft-pref-row').filter({hasText:'合成工作区 A'}).getByRole('button',{name:'解除关联'}).click();
  await settings.getByRole('dialog',{name:'解除关联？'}).getByRole('button',{name:'解除关联',exact:true}).click();
  await panel.waitFor({state:'detached'});await settings.locator('[data-settings-close]').click();
  const afterUnlink=await p.evaluate(()=>window.FundsDesktopHarnessSettings.history({op:'search',query:'银杏校验词'}));
  assert.deepEqual(afterUnlink.items.map(h=>h.caseId),[ids[1]]);
  await chooseCase(p,ids[1]);
  console.log('PASS packaged cold restart; two same-title cases; assistant body-only hit from case B routed to case A, native session/message ID and seq, focused visible match; pagination 32/32; wrong-case, wrong-ID and unbound reads rejected; reasoning excluded');
}finally{await app?.close();child?.kill('SIGKILL');await rm(root,{recursive:true,force:true})}
