// Real file preview, synthetic workspace and the workbench confirmation dialog.
// Never inject file contents into the renderer's save request.
import assert from 'node:assert/strict';
import {readFile,readdir,writeFile,mkdtemp,rm,utimes} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {_electron as electron} from 'playwright-core';
import {caseWorkspace} from './case-workspace.mjs';

const desktop=fileURLToPath(new URL('../../',import.meta.url));
const dir=await mkdtemp(path.join(tmpdir(),'ft-file-versions-'));
const env={...process.env,FT_HARNESS_TEST_GATE:dir,TMPDIR:dir};
delete env.ELECTRON_RUN_AS_NODE;
async function until(read) {
  for(let i=0;i<300;i++) {
    const result=await read();
    if(result)return result;
    await delay(100);
  }
  throw Error('Timed out waiting for '+read);
}
let app;
try {
  app=await electron.launch({args:[desktop,'--synthetic','--agent-workbench','--agent-workbench-acceptance'],env,
    executablePath:process.env.FT_ELECTRON_BINARY||createRequire(path.join(desktop,'package.json'))('electron')});
  const page=await until(()=>app.context().pages().find(p=>p.url().includes('case_id=')));
  await page.waitForFunction(()=>!!window.FundsAgentPanel);
  if (await page.locator('#agentPreviewDock').isHidden()) await page.evaluate(()=>window.FundsAgentPanel.toggle());
  const session=await until(()=>page.evaluate(()=>window.agentPreviewDock.previewSession()));
  const work=await caseWorkspace(app);
  const respond=async label=>{
    const dialog=page.locator('dialog.feedback-confirm:modal');
    await dialog.waitFor({state:'visible',timeout:5000});
    const closing=(await dialog.locator('h2').innerText()).includes('关闭');
    assert.deepEqual(await dialog.locator('button').allTextContents(),
      closing ? ['取消','不保存','保存'] : ['取消','替换并保存']);
    assert.equal(await dialog.locator('button:focus').textContent(),'取消');
    assert.match(await dialog.locator('p').innerText(),/report\.(md|png)/);
    const colors=await dialog.evaluate(el=>{
      const probe=document.createElement('div');probe.style.background='var(--surface)';
      el.append(probe);const palette=getComputedStyle(probe).backgroundColor;probe.remove();
      return [palette,getComputedStyle(el).backgroundColor];
    });
    assert.equal(colors[1],colors[0],'dialog follows application surface');
    await dialog.getByRole('button',{name:label,exact:true}).click();
    await dialog.waitFor({state:'hidden'});
  };
  const preview=page.frameLocator('.op-frame:not(.op-tools)');
  const images=await page.evaluate(()=>[80,140].map((width,i)=>{
    const c=document.createElement('canvas');
    c.width=width;c.height=80;
    const context=c.getContext('2d');
    context.fillStyle=i?'#35946e':'#3961d0';context.fillRect(0,0,width,80);
    return c.toDataURL().split(',')[1];
  }));
  for(const ext of ['md','png']){
    await page.evaluate(theme=>window.FundsAppearance.apply({...window.FundsAppearance.get(),theme}),ext==='md'?'dark':'light');
    const name='report.'+ext,file=path.join(work,name);
    const [a,b]=ext==='png'?images.map(s=>Buffer.from(s,'base64')):[Buffer.from('# Earlier'),Buffer.from('# Latest')];
    await writeFile(file,a);
    await page.evaluate(async ([id,name])=>{
      await window.FundsAgentOutputs.refresh(true);
      await window.FundsAgentOutputs.openTarget({sessionId:id,address:'dsh-resource://file/session/'+id+'/'+name});
    },[session,name]);
    const root=preview.locator('[data-textpreview-url$="'+name+'"]:visible');
    const bar=root.getByRole('toolbar',{name:'文件版本'});
    const prev=bar.getByRole('button',{name:'上一版'}),next=bar.getByRole('button',{name:'下一版'}),save=bar.getByRole('button',{name:'保存'});
    const shown=async latest=>{
      if(ext==='png') await until(()=>root.locator('[data-image-preview] img').evaluate((img,width)=>img.complete&&img.naturalWidth===width,latest?140:80));
      else await root.getByText(latest?'Latest':'Earlier',{exact:true}).waitFor();
    };
    await shown(false);
    await until(async()=>await save.getAttribute('aria-disabled')==='false');
    assert.equal(await prev.getAttribute('aria-disabled'),'true');
    await writeFile(file,b);
    await shown(true);
    await until(async()=>await prev.getAttribute('aria-disabled')==='false');
    // A metadata-only update must refresh the ownership token without
    // creating a duplicate visual version.
    const snapshot=page.waitForResponse(r=>r.url().endsWith('/__agent/outputs/version') && r.status()===200);
    const later=new Date(Date.now()+2000);
    await utimes(file,later,later);
    assert.ok((await (await snapshot).json()).token);
    await until(async()=>await prev.getAttribute('aria-disabled')==='false');
    await prev.hover();
    await preview.getByRole('tooltip').filter({hasText:'查看上一版'}).waitFor({timeout:3000});
    await prev.click();await shown(false);
    assert.equal(await save.getAttribute('data-saved'),null);
    assert.deepEqual(await readFile(file),b);
    await next.click();await shown(true);
    await prev.click();await shown(false);
    await save.click();await respond('取消');
    await until(async()=>await save.getAttribute('aria-disabled')==='false');
    assert.deepEqual(await readFile(file),b);
    await save.click();await respond('替换并保存');
    await until(async()=>a.equals(await readFile(file)));
    await page.getByText('已保存，原版本已保留',{exact:true}).first().waitFor();
    const backup=(await readdir(work)).find(f=>f.startsWith('report（保存前-')&&f.endsWith('.'+ext));
    assert.ok(backup);
    assert.deepEqual(await readFile(path.join(work,backup)),b);
    await until(async()=>await next.getAttribute('aria-disabled')==='false'&&await prev.getAttribute('aria-disabled')==='true');
    await next.click();await shown(true);
    assert.deepEqual(await readFile(file),a);
    await save.click();await respond('替换并保存');
    await until(async()=>b.equals(await readFile(file)));
    await until(async()=>await save.getAttribute('data-saved')!==null && await next.getAttribute('aria-disabled')==='true');
    const color=await save.evaluate(el=>getComputedStyle(el).color);
    const [r,g,bChannel]=color.match(/\d+/g).map(Number);
    assert.ok(g>r && g>bChannel,'saved icon is green: '+color);
    assert.equal(await bar.innerText(),'');
    const selected=preview.locator('[data-dockkit-tab][aria-selected=true]:visible').first();
    const tabId=await selected.getAttribute('data-dockkit-tab');
    const close=preview.locator('[data-dockkit-tab-close="'+tabId+'"]').first();
    await prev.click();await shown(false);
    if (ext==='png') {
      const requestClose=()=>app.evaluate(({BrowserWindow},url)=>{
        BrowserWindow.getAllWindows().find(w=>w.contentView.children.some(v=>v.webContents?.getURL()===url)).close();
      },page.url());
      await requestClose();await respond('取消');
      await until(async()=>await save.getAttribute('aria-disabled')==='false');
      assert.equal(page.isClosed(),false);
      await app.evaluate(({app})=>app.quit());
      await respond('取消');
      await until(async()=>await save.getAttribute('aria-disabled')==='false');
      assert.equal(page.isClosed(),false,'cancelling quit keeps the preview and gateway alive');
    }
    await close.click();await respond('取消');
    await until(async()=>await save.getAttribute('aria-disabled')==='false');
    await shown(false);
    assert.deepEqual(await readFile(file),b);
    await close.click();await respond(ext==='md'?'不保存':'保存');
    await root.waitFor({state:'hidden'});
    assert.deepEqual(await readFile(file),ext==='md'?b:a);
    console.log('Versions and close decisions passed:',ext);
  }
} finally {
  await app?.close();
  await rm(dir,{recursive:true,force:true});
}
