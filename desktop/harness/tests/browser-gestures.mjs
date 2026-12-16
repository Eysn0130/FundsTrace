// Check a nested button without activating it, then drag a separate region of that same page.
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {mkdtemp, rm} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {_electron as electron} from 'playwright-core';

const desktop = fileURLToPath(new URL('../../', import.meta.url));
const dir = await mkdtemp(path.join(tmpdir(), 'ft-web-gesture-'));
const site = createServer((_req,res) => res.writeHead(200, {'Content-Type':'text/html; charset=utf-8'})
  .end(`<!doctype html><meta charset="utf-8"><title>月度简报</title>
<style>
  body {background:#f7f8fb;color:#122746;font:16px system-ui;margin:36px}
  h1 {font-size:26px;margin-bottom:6px}
  p {color:#485c75}
  section {background:white;padding:24px;border:1px solid #d8e0eb;border-radius:14px;margin-top:24px}
  button {margin:12px 0;padding:12px 18px;border:0;border-radius:9px;background:#175cd3;color:white;font:600 16px system-ui}
  figure {margin:8px 0;width:270px;height:120px;background:#008659}
</style>
<h1>月度简报</h1><p>本地合成数据 · 12 月</p>
<section><strong>本月已核对 43 项</strong><p>甲组 18 项，乙组 25 项。</p>
<button onclick="this.dataset.clicked='true'"><span>查看明细</span><span hidden>excluded-secret</span></button>
<figure></figure></section>`));
await new Promise(resolve=>site.listen(0,'127.0.0.1',resolve));
const article = 'http://127.0.0.1:'+site.address().port+'/article';
const env = {...process.env,FT_HARNESS_TEST_GATE:dir};
delete env.ELECTRON_RUN_AS_NODE;
let app;
try {
  app = await electron.launch({args:[desktop,'--synthetic','--agent-workbench','--agent-workbench-acceptance'],env,
    executablePath:process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop,'package.json'))('electron')});
  const ctx=app.context();
  ctx.setDefaultTimeout(45000);
  let page;
  for (let i=0;i<300 && !page;i++) {
    page=ctx.pages().find(p=>p.url().includes('case_id='));
    if (!page) await delay(100);
  }
  assert.ok(page,'case canvas must start');
  await page.waitForFunction(()=>Boolean(window.FundsAgentPanel));
  await page.evaluate(()=>{if(document.getElementById('agentPreviewDock').hidden) window.FundsAgentPanel.toggle();});
  const panel=page.frameLocator('#agentPreviewDock iframe:not([hidden])').first();
  const chat=panel.frameLocator('.harness-live');
  const composer=chat.locator('[data-conversation-variant=main] [data-composer-input]').first();
  await composer.fill('FT-BROWSER-LINK '+article); await composer.press('Enter');
  await chat.getByRole('link',{name:'合成网页'}).click();
  const preview=page.frameLocator('.op-tools'), web=preview.frameLocator('iframe[data-sidebar-browser-frame]').first();
  const inner=web.getByText('查看明细',{exact:true});
  await inner.waitFor();
  const picker=preview.getByRole('button',{name:'选取元素',exact:true});
  const menu=preview.locator('.ft-ref-menu');
  const inspector=preview.locator('.ft-ref-inspector');
  const detail=chat.locator('.ft-annotation-detail');
  await picker.click();
  const rect=await inner.boundingBox();
  const x=rect.x+rect.width/2, y=rect.y+rect.height/2;
  await page.mouse.move(x,y);
  await inspector.getByText('span',{exact:true}).waitFor();
  await page.mouse.click(x,y);
  await menu.getByRole('button',{name:'选择父元素'}).waitFor();
  await inner.evaluate(el=>el.parentElement.style.transform='translateY(40px)');
  await menu.getByRole('button',{name:'选择父元素'}).click();
  await preview.getByRole('tooltip').filter({hasText:'原位置已变化'}).waitFor();
  assert.equal(await chat.locator('[data-composer-chip=fundstrace-annotations]').count(),0);
  await inner.evaluate(el=>el.parentElement.style.transform='');
  await picker.click();
  await page.mouse.click(x,y);
  await menu.getByRole('button',{name:'选择父元素'}).click();
  await inspector.getByText('button',{exact:true}).waitFor();
  const computed=await inspector.innerText();
  assert.match(computed,/#175CD3/);
  assert.match(computed,/12px 18px/);
  assert.match(computed,/圆角\s*9px/);
  assert.match(computed,/字重\s*600/);
  assert.match(await menu.locator('code').innerText(),/button/);
  await menu.getByRole('button',{name:'返回子元素'}).click();
  await inspector.getByText('span',{exact:true}).waitFor();
  await menu.getByRole('button',{name:'选择父元素'}).click();
  await inspector.getByText('button',{exact:true}).waitFor();
  assert.equal(await web.locator('button').getAttribute('data-clicked'),null);
  await menu.getByRole('button',{name:'写注释'}).click();
  const field=preview.getByRole('textbox',{name:'注释内容'});
  await field.waitFor({timeout:3000});
  assert.ok(await field.evaluate(el=>document.hasFocus() && document.activeElement===el));
  await page.keyboard.insertText('请核对这个按钮');
  assert.equal(await chat.locator('[data-composer-chip=fundstrace-annotations]').count(),0);
  // A temporarily busy draft may reject the insertion. Keep the entire
  // comment for retry without introducing a placeholder in the draft.
  await page.evaluate(()=>{
    const draft=window.agentPreviewDock.annotationTarget().draft;
    const original=draft.add;
    draft.add=()=>{ draft.add=original; return false; };
  });
  await preview.getByRole('button',{name:'确认注释'}).click();
  await preview.getByText('草稿暂时无法接收，请重试。',{exact:true}).waitFor({timeout:5000});
  await preview.locator('.ft-ref-editor textarea:read-write').waitFor({timeout:3000});
  assert.equal(await field.inputValue(),'请核对这个按钮');
  assert.equal(await chat.locator('[data-composer-chip=fundstrace-annotations]').count(),0);
  await preview.getByRole('button',{name:'确认注释'}).click();
  const chip=chat.getByRole('button',{name:'1 条注释',exact:true});
  await chip.waitFor();
  assert.equal(await detail.isVisible(),false,'a new comment stays in the preview until the count is opened');
  await chip.click();
  await detail.getByText('请核对这个按钮',{exact:true}).waitFor();
  await detail.getByText('元素与样式').click();
  assert.match(await detail.innerText(),/#175CD3/);
  const firstPin=preview.getByRole('button',{name:'引用 1',exact:true});
  await firstPin.hover();
  const outline=await preview.locator('.ft-ref-highlight:visible').boundingBox({timeout:4000});
  const target=await web.locator('button').boundingBox();
  for (const key of ['x','y','width','height']) assert.ok(Math.abs(outline[key]-target[key])<=1,key);
  await picker.click();
  const green=await web.locator('figure').boundingBox();
  await page.mouse.move(green.x+200,green.y+100);
  await page.mouse.down();
  await page.mouse.move(green.x+30,green.y+20,{steps:8});
  await preview.locator('.ft-ref-measure:visible').waitFor();
  await page.mouse.up();
  await menu.getByRole('button',{name:'引用到对话'}).click();
  await chat.getByRole('button',{name:'2 条注释',exact:true}).click();
  const image=detail.getByRole('img',{name:'选区预览'});
  await image.waitFor();
  const pixels=await image.evaluate(async img=>{
    await img.decode();
    const c=document.createElement('canvas');
    c.width=img.naturalWidth;c.height=img.naturalHeight;
    const ctx=c.getContext('2d');ctx.drawImage(img,0,0);
    const bytes=ctx.getImageData(0,0,c.width,c.height).data;
    return {width:c.width,height:c.height,uniform:bytes.every((b,i)=>Math.abs(b-[0,134,89,255][i%4])<=1)};
  });
  assert.ok(pixels.width>0 && pixels.height>0 && pixels.uniform,JSON.stringify(pixels));
  assert.ok(Math.abs(pixels.width/pixels.height-170/80)<0.1);
  await detail.getByRole('button',{name:'附上选区图'}).click();
  await detail.getByRole('button',{name:'移除选区图'}).waitFor();
  await composer.focus(); await composer.press('End'); await composer.pressSequentially('FT-WEB-PICK');
  await chat.locator('[data-conversation-variant=main] [data-composer-card] button[class*="_primary"]:enabled').first().waitFor();
  await composer.press('Enter');
  await chat.getByText('网页检查与框选图均已收到',{exact:true}).waitFor();
  await preview.locator('.ft-ref-pin').first().waitFor({state:'detached'});
  console.log('Nested inspection, parent and child, backwards drag, clean PNG, composer receipt and cleanup passed.', pixels);
} finally {
  await app?.close(); site.close(); await rm(dir,{recursive:true,force:true});
}
