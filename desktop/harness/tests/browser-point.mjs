// Real browser bridge, using only content on a synthetic loopback page.
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {mkdtemp, rm} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {_electron as electron} from 'playwright-core';

const desktop=fileURLToPath(new URL('../../',import.meta.url));
const dir=await mkdtemp(path.join(tmpdir(),'ft-web-area-'));
const site=createServer((_req,res)=>res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'}).end(`<!doctype html>
<title>合成页面?query-secret</title>
<style>body{margin:0;min-height:300vh;background:blue}main{position:absolute;top:100px;left:100px;width:200px;height:100px;background:red}
section,div{display:inline-block} button{margin:10px;padding:6px 9px;font:18px monospace;color:#123456;background:#00fa00}
</style>
<main></main><section><div><button id="id-secret" class="class-secret"><span>合成文字</span><span hidden>hidden-secret</span></button></div>
<div><button><span>另一张卡片</span></button></div></section>
<button aria-label="仅标签?label-secret"><i aria-hidden="true">★</i></button><input value="field-secret">`));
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
  await page.waitForFunction(()=>!!window.FundsAgentPanel);
  await page.evaluate(()=>{if(document.getElementById('agentPreviewDock').hidden) window.FundsAgentPanel.toggle();});
  const chat=page.frameLocator('#agentPreviewDock iframe:not([hidden])').first().frameLocator('.harness-live');
  const composer=chat.locator('[data-conversation-variant=main] [data-composer-input][contenteditable=true]').first();
  await composer.fill('FT-BROWSER-LINK '+article);await composer.press('Enter');
  await chat.getByRole('link',{name:'合成网页'}).click();
  const preview=page.frameLocator('.op-tools'), frame=preview.locator('iframe[data-sidebar-browser-frame][data-ft-pick-id]').first();
  const web=frame.contentFrame();
  await web.locator('main').waitFor();
  const name=await frame.getAttribute('data-ft-pick-id');
  const inspect=request=>page.evaluate(args=>window.FundsAgentWorkbench.inspectBrowserPoint(args),{name,...request});
  const shot={mode:'region',x:100,y:100,width:200,height:100};

  const wc=await app.evaluateHandle(({webContents},url)=>webContents.getAllWebContents().find(w=>w.getURL()===url),page.url());
  const pixels=request=>page.evaluate(async args=>{
    const result=await window.FundsAgentWorkbench.inspectBrowserPoint(args);
    if (!result?.image) return result;
    const {image,...source}=result;
    if (!(image.bytes instanceof Uint8Array)) throw Error('expected PNG bytes');
    const bitmap=await createImageBitmap(new Blob([image.bytes],{type:image.type}));
    const c=document.createElement('canvas'); c.width=bitmap.width;c.height=bitmap.height;
    const ctx=c.getContext('2d');ctx.drawImage(bitmap,0,0);
    const bytes=ctx.getImageData(0,0,c.width,c.height).data;
    return {source,width:c.width,height:c.height,png:Array.from(image.bytes.slice(0,8)),type:image.type,
      red:bytes.every((v,i)=>v===(i%4===0||i%4===3?255:0)),
      blue:bytes.every((v,i)=>v===(i%4>=2?255:0))};
  },{name,...request});
  await web.locator('main').evaluate(()=>history.replaceState(null,'','/article?url-secret#fragment-secret'));
  const point=locator=>locator.evaluate(el=>{const r=el.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};});
  const selected=web.locator('span').first(),at=await point(selected);
  const hover=await inspect({mode:'hover',...at});
  assert.equal(hover.tag,'span');assert.equal(hover.canAscend,true);
  assert.equal(await selected.evaluate((el,s)=>document.querySelectorAll(s).length===1 && el.matches(s),hover.selector),true);
  const button=await inspect({mode:'pick',...at,level:1,documentKey:hover.documentKey});
  assert.equal(button.tag,'button');assert.equal(button.excerpt,'合成文字');
  assert.equal(button.color,'rgb(18, 52, 86)');assert.equal(button.backgroundColor,'rgb(0, 250, 0)');
  assert.equal(button.font,'18px monospace');assert.equal(button.padding,'6px 9px');assert.equal(button.margin,'10px');
  assert.equal(await selected.evaluate((el,s)=>document.querySelectorAll(s).length===1 && el.parentElement.matches(s),button.selector),true);
  const container=await inspect({mode:'hover',...at,level:2});
  assert.equal(container.tag,'div');assert.equal(container.level,2);
  assert.equal((await inspect({mode:'hover',...at,level:3})).canAscend,false);
  assert.equal(await inspect({mode:'pick',...at,level:5}),null);
  const icon=await inspect({mode:'pick',...await point(web.locator('i'))});
  assert.equal(icon.tag,'button');
  assert.equal(await inspect({mode:'pick',...await point(web.locator('input'))}),null);
  assert.doesNotMatch(JSON.stringify([hover,button,container,icon]),/secret/);
  const elementLoc={documentKey:button.documentKey,path:button.path,textNodes:button.textNodes,fingerprint:button.fingerprint};
  assert.deepEqual((await inspect({mode:'locate',...elementLoc})).box,button.box);
  const crops=[];
  for (const zoom of [1,1.25,.8]) {
    await wc.evaluate((wc,z)=>wc.setZoomFactor(z),zoom);
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
    const crop=await pixels(shot);
    assert.equal(crop.type,'image/png');assert.deepEqual(crop.png,[137,80,78,71,13,10,26,10]);
    const scale=await page.evaluate(()=>devicePixelRatio);
    assert.ok(Math.abs(crop.width-200*scale)<=5 && Math.abs(crop.height-100*scale)<=5);
    assert.ok(crop.red,'every pixel must belong to the red rectangle');
    assert.equal(crop.source.resource,article);assert.equal(crop.source.title,'合成页面');
    assert.equal(crop.source.documentKey,button.documentKey);
    const edge=await frame.evaluate(f=>{const r=f.getBoundingClientRect();return {x:r.width-50,y:r.height-40,width:50,height:40};});
    const corner=await pixels({mode:'region',...edge});
    assert.ok(corner?.blue,'corner must exclude the splitter and rounded application window');
    crops.push([zoom,crop.width,crop.height,corner.width,corner.height]);
  }
  const full=await frame.evaluate(f=>{const r=f.getBoundingClientRect();return {x:0,y:0,width:r.width,height:r.height};});
  const large=await pixels({mode:'region',...full});
  assert.ok(large?.width>0 && large.height>0 && Math.max(large.width,large.height)<=1280);
  assert.equal(await inspect({...shot,x:-1}),null);
  assert.equal(await inspect({...shot,width:full.width+50}),null);
  assert.equal(await inspect({...shot,name:'ft-pick-00000000-0000-0000-0000-000000000000'}),null);
  const rect=await web.locator('main').boundingBox();
  await page.evaluate(({x,y})=>{
    const toast=document.createElement('div');toast.id='area-toast';toast.className='ff-toast';
    toast.style.cssText='position:fixed;pointer-events:none;width:8px;height:9px;background:green;z-index:20000';
    toast.style.left=x+21+'px';toast.style.top=y+28+'px';document.body.append(toast);
  },rect);
  for (let i=0; i<5; i++) {
    await page.evaluate(async top=>{
      document.getElementById('area-toast').style.top=top+'px';
      await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
    },rect.y+28);
    assert.deepEqual(await pixels(shot),{obscured:true});
    await page.evaluate(()=>{document.getElementById('area-toast').style.top='1px';});
    assert.ok((await pixels(shot)).red,'a moved overlay must not leave stale pixels in the crop');
  }
  await page.evaluate(()=>document.getElementById('area-toast').remove());
  const {source}=await pixels(shot);
  const loc={documentKey:source.documentKey,region:source.region};
  await delay(1200); // The short-lived debugger must be able to detach between requests.
  assert.deepEqual((await inspect({mode:'locate',...loc})).box,source.box);
  await web.locator('main').evaluate(()=>scrollTo(0,600));
  assert.equal((await inspect({mode:'locate',...loc})).box[1],-500);
  assert.deepEqual((await inspect({mode:'reveal',...loc})).box,source.box);
  // Switch away while the native snapshot is in flight. Never return stale bytes.
  await wc.evaluate(contents=>{
    const capture=contents.capturePage;
    contents.capturePage=async function(...args){
      contents.capturePage=capture;
      const image=await capture.apply(contents,args);
      await contents.mainFrame.executeJavaScript('document.querySelector(".op-tools").hidden=true');
      return image;
    };
  });
  assert.equal(await pixels(shot),null);
  await page.evaluate(()=>{document.querySelector('.op-tools').hidden=false;});
  const doc=await (await frame.elementHandle()).contentFrame();
  await Promise.all([doc.waitForNavigation(),doc.evaluate(()=>location.reload())]);
  await web.locator('main').waitFor();
  assert.ok((await pixels(shot))?.red);
  for (const mode of ['locate','reveal']) {
    assert.equal(await inspect({mode,...loc}),null);
    assert.equal(await inspect({mode,...elementLoc}),null);
  }
  assert.equal(await inspect({mode:'pick',...at,documentKey:hover.documentKey}),null);
  console.log('Web inspector, exact PNG crops, occlusion, scroll, owner switch and reload passed.',crops,[large.width,large.height]);
} finally {
  await app?.close();site.close();await rm(dir,{recursive:true,force:true});
}
