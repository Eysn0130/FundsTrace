// Real preview windows, a synthetic loopback article and an image in the synthetic workspace.
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {mkdir,mkdtemp,readdir,rm,writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {_electron as electron} from 'playwright-core';

const desktop=fileURLToPath(new URL('../../',import.meta.url));
const dir=await mkdtemp(path.join(tmpdir(),'ft-picker-'));
const site=createServer((_req,res)=>res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'}).end(
  '<!doctype html><title>合成页面</title><main style="margin-top:140px;color:#123456;font:18px monospace">' +
  '<div style="width:250px;padding:30px"><span>可见文字</span><span hidden>不可见文字</span>' +
  '<p style="overflow:hidden;white-space:nowrap;text-overflow:ellipsis;width:10px">被截断的文字</p>' +
  '<p style="margin-top:200vh">屏外文字</p></div></main>'));
await new Promise(resolve=>site.listen(0,'127.0.0.1',resolve));
const article='http://127.0.0.1:'+site.address().port+'/article';
const env={...process.env,TMPDIR:dir,FT_HARNESS_TEST_GATE:dir};delete env.ELECTRON_RUN_AS_NODE;
let app;
try {
  app=await electron.launch({args:[desktop,'--synthetic','--agent-workbench','--agent-workbench-acceptance'],env,
    executablePath:process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop,'package.json'))('electron')});
  const context=app.context();context.setDefaultTimeout(30000);
  let page;
  for (let i=0;!page && i<300;i++) {page=context.pages().find(p=>p.url().includes('case_id='));if (!page) await delay(100);}
  assert.ok(page);
  const bounds=await app.evaluate(({BrowserWindow},url)=>BrowserWindow.getAllWindows()
    .flatMap(w=>w.contentView.children).find(v=>v.webContents?.getURL()===url).getBounds(),page.url());
  assert.deepEqual(await page.evaluate(()=>[innerWidth,innerHeight]),[bounds.width,bounds.height]);
  await page.waitForFunction(()=>!!window.FundsAgentPanel);
  await page.evaluate(()=>{
    if (document.getElementById('agentPreviewDock').hidden) window.FundsAgentPanel.toggle();
    window.pickerEvents=[];
    window.addEventListener('message',event=>{
      if (event.origin===location.origin && event.data?.type?.startsWith('fundstrace-preview:annotat')) window.pickerEvents.push(event.data);
    });
  });
  const chat=page.frameLocator('#agentPreviewDock iframe:not([hidden])').first().frameLocator('.harness-live');
  const composer=chat.locator('[data-conversation-variant=main] [data-composer-input][contenteditable=true]').first();
  await composer.fill('FT-BROWSER-LINK '+article);await composer.press('Enter');
  const link=chat.getByRole('link',{name:'合成网页'});
  await link.waitFor();
  // Capture the case home before the browser starts its own, separate tools
  // home. Both have randomized agent-case-* names and directory order varies.
  const root=path.dirname(await app.evaluate(({app})=>app.getPath('userData')));
  const cases=(await readdir(root)).filter(name=>name.startsWith('agent-case-'));
  assert.equal(cases.length,1);
  const work=path.join(root,cases[0],'workspace');
  await link.click();
  const preview=page.frameLocator('.op-tools'), web=preview.frameLocator('iframe[data-sidebar-browser-frame]').first();
  const element=web.locator('main div');
  await element.waitFor();
  const picker=preview.getByRole('button',{name:'选取元素',exact:true});
  await picker.hover();
  await preview.getByRole('tooltip').filter({hasText:'指向网页元素'}).waitFor();
  await picker.press(process.platform==='darwin'?'Meta+Shift+Period':'Control+Shift+Period');
  await preview.locator('.ft-ref-picker:visible').waitFor();
  assert.equal(await picker.getAttribute('aria-pressed'),'true');
  await page.keyboard.press('Escape');
  assert.equal(await picker.getAttribute('aria-pressed'),'false');
  // An ordinary click puts keyboard focus in the external page.
  await element.click({position:{x:10,y:10}});
  // CDP's dispatchKeyEvent skips Electron's native before-input-event route.
  await app.evaluate(({webContents},url)=>{
    const wc=webContents.getAllWebContents().find(w=>w.getURL()===url);
    wc.focus();
    for (const type of ['keyDown','keyUp']) {
      wc.sendInputEvent({type,keyCode:'.',modifiers:[process.platform==='darwin'?'meta':'control','shift']});
    }
  },page.url());
  await preview.locator('.ft-ref-picker:visible').waitFor({timeout:3000});
  await page.keyboard.press('Escape');
  assert.equal(await picker.getAttribute('aria-pressed'),'false');
  for (const number of [1,2]) {
    await picker.click();
    const r=await element.boundingBox();
    await page.mouse.move(r.x+10,r.y+10);
    const card=preview.locator('.ft-ref-inspector:visible');
    await card.waitFor();
    assert.match(await card.innerText(),/div[\s\S]*#123456[\s\S]*18px monospace/);
    await page.mouse.click(r.x+10,r.y+10);
    await preview.getByRole('button',{name:'引用到对话'}).click();
    await preview.getByRole('button',{name:'引用 '+number,exact:true}).waitFor();
    const source=await page.evaluate(()=>window.pickerEvents.filter(e=>e.type.endsWith(':annotate')).at(-1).source);
    assert.equal(source.title,'合成页面');assert.equal(source.excerpt,'可见文字');
  }
  const [one,two]=await preview.locator('.ft-ref-pin').evaluateAll(buttons=>buttons.map(b=>b.getBoundingClientRect().toJSON()));
  assert.ok(one.right<=two.left || two.right<=one.left || one.bottom<=two.top || two.bottom<=one.top);
  await element.evaluate(el=>el.firstElementChild.textContent='内容已变');
  // The document geometry is unchanged. Stale pins must disappear on their own.
  await preview.getByRole('button',{name:'引用 1',exact:true}).waitFor({state:'hidden',timeout:5000});
  await page.evaluate(()=>{
    const {context,draft}=window.agentPreviewDock.annotationTarget();
    document.querySelector('.op-tools').contentWindow.postMessage({type:'fundstrace-preview:annotation-reveal',id:draft.items()[0].id,context},location.origin);
  });
  await page.waitForFunction(()=>window.pickerEvents.some(e=>e.type==='fundstrace-preview:annotation-missed'));
  assert.equal(await preview.getByRole('button',{name:'引用 1',exact:true}).isVisible(),false);
  const sessionId=await page.evaluate(()=>window.agentPreviewDock.previewSession());
  const png=await page.evaluate(()=>{
    const c=document.createElement('canvas');c.width=400;c.height=200;
    const ctx=c.getContext('2d');ctx.fillStyle='red';ctx.fillRect(0,0,400,200);ctx.fillStyle='blue';ctx.fillRect(0,0,200,200);
    return c.toDataURL().split(',')[1];
  });
  await mkdir(work,{recursive:true});await writeFile(path.join(work,'pick.png'),Buffer.from(png,'base64'));
  await page.evaluate(async id=>{
    await window.FundsAgentOutputs.refresh(true);
    await window.FundsAgentOutputs.openTarget({address:'dsh-resource://file/session/'+id+'/pick.png',sessionId:id});
  },sessionId);
  await page.waitForFunction(()=>window.pickerEvents.some(e=>e.type.endsWith(':annotations-request') && e.resource.endsWith('pick.png')));
  await page.waitForFunction(()=>{
    const frame=document.querySelector('.op-frame:not(.op-tools):not([hidden])');
    const image=frame?.contentDocument?.querySelector('[data-image-preview] img');
    return image?.naturalWidth===400 && image.checkVisibility() && image.getBoundingClientRect().width;
  });
  const file=page.frameLocator('.op-frame:not(.op-tools):not([hidden])');
  const img=file.locator('[data-image-preview] img:visible');
  const b=await img.boundingBox();
  await page.mouse.move(b.x+b.width*.1,b.y+b.height*.2);await page.mouse.down();
  await page.mouse.move(b.x+b.width*.4,b.y+b.height*.6,{steps:8});await page.mouse.up();
  await file.getByRole('button',{name:'引用到对话'}).click();
  await page.waitForFunction(()=>window.pickerEvents.some(e=>!!e.image));
  const crop=await page.evaluate(async()=>{
    const {image}=window.pickerEvents.find(e=>e.image);
    const bitmap=await createImageBitmap(new Blob([image.bytes],{type:image.type}));
    const c=document.createElement('canvas');c.width=bitmap.width;c.height=bitmap.height;const ctx=c.getContext('2d');ctx.drawImage(bitmap,0,0);
    return {width:c.width,height:c.height,blue:ctx.getImageData(0,0,c.width,c.height).data.every((byte,i)=>byte===(i%4>=2 ? 255 : 0))};
  });
  assert.ok(Math.abs(crop.width-120)<=2 && Math.abs(crop.height-80)<=2 && crop.blue,JSON.stringify(crop));
  console.log('Native picker shortcuts, visible-only quotation, duplicate pins, stale reveal and image crop passed.',bounds,crop);
} finally {
  await app?.close();site.close();await rm(dir,{recursive:true,force:true});
}
