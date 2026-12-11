// Open a real assistant link, select elements in the isolated web page, and verify the model receives them.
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
const dir = await mkdtemp(path.join(tmpdir(), 'ft-annotation-'));
const site = createServer((_req,res) => res.writeHead(200, {'Content-Type':'text/html; charset=utf-8'})
  .end('<!doctype html><title>合成读数</title><main><p>合成样本甲为 43</p><p>合成样本乙为 26</p></main>'));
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
  await web.getByText('合成样本甲为 43').waitFor();
  // A pre-existing, unrelated native file chip must survive edits to the annotation group.
  assert.ok(await composer.evaluate(el=>el.ownerDocument.defaultView.FundsHarnessEmbed.reference('合成笔记.txt')));
  async function pick(text, action) {
    const picker=preview.getByRole('button',{name:'选取元素',exact:true});
    await picker.waitFor();
    assert.equal(await picker.locator('svg[viewBox="0 0 24 24"] rect[stroke-dasharray]').isVisible(),true,
      'element picker must retain its visible dashed selection glyph');
    await picker.click();
    const rect=await web.getByText(text,{exact:true}).boundingBox();
    await page.mouse.click(rect.x+rect.width/2,rect.y+rect.height/2);
    await preview.getByRole('button',{name:action,exact:true}).click();
  }
  await pick('合成样本甲为 43','引用到对话');
  await chat.getByText('1 条注释',{exact:true}).waitFor();
  const detail=chat.locator('.ft-annotation-detail');
  const clear=chat.getByRole('button',{name:'移除全部注释'});
  await chat.getByText('1 条注释',{exact:true}).hover();
  await detail.getByText('合成样本甲为 43',{exact:true}).waitFor();
  await clear.click();
  await preview.getByRole('button',{name:'引用 1',exact:true}).waitFor({state:'detached'});
  assert.equal(await chat.locator('[data-composer-chip="reference"]').innerText(),'合成笔记.txt');
  await pick('合成样本甲为 43','引用到对话');
  await pick('合成样本乙为 26','写注释');
  await detail.getByRole('textbox',{name:'注释内容'}).press('Escape');
  await chat.getByText('1 条注释',{exact:true}).waitFor();
  await pick('合成样本乙为 26','写注释');
  await detail.getByRole('textbox',{name:'注释内容'}).fill('编辑前的评论');
  await detail.getByRole('button',{name:'保存'}).click();
  await detail.locator('article').last().getByRole('button',{name:'编辑注释'}).click();
  await detail.getByRole('textbox',{name:'注释内容'}).fill('第二处评论');
  await detail.getByRole('textbox',{name:'注释内容'}).press('Enter');
  await detail.getByText('第二处评论',{exact:true}).waitFor();
  await chat.getByText('2 条注释',{exact:true}).waitFor();
  await preview.getByRole('button',{name:'引用 2',exact:true}).hover();
  await preview.getByRole('tooltip').getByText('第二处评论',{exact:true}).waitFor();
  await preview.getByRole('button',{name:'引用 2',exact:true}).click();
  assert.match(await detail.innerText(),/合成样本乙为 26/);
  await preview.locator('button[data-sidebar-right-toggle]').last().click();
  await page.waitForFunction(()=>window.FundsAppNavigation.page==='home');
  await chat.getByText('2 条注释',{exact:true}).hover();
  await detail.locator('article').last().getByRole('button',{name:'定位'}).click();
  await preview.getByRole('button',{name:'引用 2',exact:true}).waitFor();
  await preview.locator('.ft-ref-pin[aria-label="引用 2"]:focus').waitFor();
  // A preview lives longer than a chat. An old selection event must not edit the next draft.
  const prior=await page.evaluate(()=>window.agentPreviewDock.annotationTarget().context);
  await page.locator('#agentPreviewSplitter').press('End');
  if (!await panel.locator('.nav-new').isVisible()) await panel.locator('#history').click();
  const original=await panel.locator('[data-active=true] [data-focus-key^="thread-"]').getAttribute('data-focus-key');
  await panel.locator('.nav-new').click();
  await page.waitForFunction(previous=>{
    const current=window.agentPreviewDock.annotationTarget()?.context;
    return Boolean(current && current!==previous);
  },prior);
  await preview.getByRole('button',{name:'引用 1',exact:true}).waitFor({state:'detached'});
  await preview.locator('body').evaluate((el,{prior,article})=>{
    el.ownerDocument.defaultView.parent.postMessage({type:'fundstrace-preview:annotate',context:prior,action:'quote',
      source:{kind:'web',resource:article,title:'过期',locator:'p',excerpt:'过期选区'}},location.origin);
  },{prior,article});
  assert.equal(await chat.locator('[data-composer-chip=fundstrace-annotations]').count(),0);
  if (!await panel.locator('.nav-new').isVisible()) await panel.locator('#history').click();
  await panel.locator('[data-focus-key="'+original+'"]').click();
  await preview.getByRole('button',{name:'引用 2',exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>window.agentPreviewDock.annotationTarget().context),prior);
  // Add and remove a third reference, preserving both existing ones and user-typed draft text.
  // The middle of a short draft can itself be the inline file opener.
  await composer.focus(); await composer.press('End'); await composer.pressSequentially('FT-ANNOTATION-RECEIPT');
  await pick('合成样本甲为 43','引用到对话');
  await chat.getByText('3 条注释',{exact:true}).hover();
  await detail.locator('article').last().getByRole('button',{name:'移除'}).click();
  await chat.getByText('2 条注释',{exact:true}).waitFor();
  assert.equal(await chat.locator('[data-composer-chip="reference"]').innerText(),'合成笔记.txt');
  await composer.focus(); await composer.press('Enter');
  await chat.getByText('引用到达模型 11111',{exact:true}).waitFor();
  assert.equal(await chat.locator('[data-composer-chip=fundstrace-annotations]').count(),0);
  await preview.getByRole('button',{name:'引用 1',exact:true}).waitFor({state:'detached'});
  console.log('Native browser selections reached the model with source, both excerpts, edited comment and typed draft; source markers cleared after send.');
} finally {
  await app?.close(); site.close(); await rm(dir,{recursive:true,force:true});
}
