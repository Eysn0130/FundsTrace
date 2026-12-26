// Synthetic HTTP documents deliberately disallow caching, so re-navigation cannot pass as retention.
import {caseWorkspace} from './case-workspace.mjs';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {_electron as electron} from 'playwright-core';

const desktop=fileURLToPath(new URL('../../',import.meta.url));
const dir=await mkdtemp(path.join(tmpdir(),'ft-tab-life-'));
const counts={'/article':0,'/second':0};
const site=createServer((req,res)=>{
  if (!Object.hasOwn(counts,req.url)) return res.writeHead(404).end();
  counts[req.url]++;
  const title=req.url==='/article'?'蓝色文章':'绿色明细';
  const color=req.url==='/article'?'#3053aa':'#157354';
  setTimeout(()=>res.writeHead(200,{'Cache-Control':'no-store','Content-Type':'text/html; charset=utf-8'}).end(
    '<!doctype html><title>'+title+'</title><body style="background:'+color+';color:white;min-height:300vh">'+
    '<h2 style="position:sticky;top:10px">'+title+'</h2><input aria-label="草稿">'),160);
});
await new Promise(resolve=>site.listen(0,'127.0.0.1',resolve));
const base='http://127.0.0.1:'+site.address().port;
const env={...process.env,TMPDIR:dir,FT_HARNESS_TEST_GATE:dir};
delete env.ELECTRON_RUN_AS_NODE;
let app;
async function until(read,label) {
  for(let i=0;i<300;i++){const result=await read(); if(result)return result;await delay(100);}
  throw Error(label);
}
try {
  app=await electron.launch({args:[desktop,'--synthetic','--agent-workbench','--agent-workbench-acceptance'],env,
    executablePath:process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop,'package.json'))('electron')});
  const page=await until(()=>app.context().pages().find(p=>p.url().includes('case_id=')),'canvas');
  page.setDefaultTimeout(15000);
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  const chat=page.frameLocator('#agentPreviewDock iframe:not([hidden])').first().frameLocator('.harness-live');
  await page.waitForFunction(()=>!!window.FundsAgentPanel);
  if(await page.locator('#agentPreviewDock').isHidden())await page.evaluate(()=>window.FundsAgentPanel.toggle());
  const input=chat.locator('[data-conversation-variant=main] [data-composer-input][contenteditable=true]').first();
  await input.fill('FT-BROWSER-LINK '+base+'/article');
  await input.press('Enter');
  const link=chat.getByRole('link',{name:'合成网页'});
  await link.waitFor();
  const work = await caseWorkspace(app);
  await writeFile(path.join(work,'说明.md'),'# 合成说明\n\n'+('文字段落\n\n').repeat(110));
  await writeFile(path.join(work,'明细.csv'),'编号,说明\n001,合成数据');
  await link.click();
  const outer=page.frameLocator('.op-tools');
  const web=outer.frameLocator('iframe[data-sidebar-browser-frame]:visible').first();
  const tab=outer.locator('[data-dockkit-tab][aria-selected=true]:visible').first();
  const switchTab=async (frame,id)=>frame.locator('[data-dockkit-tab="'+id+'"]:visible').first().click({position:{x:10,y:12}});
  await web.getByText('蓝色文章').waitFor();
  const first=await tab.getAttribute('data-dockkit-tab');
  await web.getByRole('textbox').fill('保留草稿');
  await web.locator('body').evaluate(el=>el.ownerDocument.defaultView.scrollTo(0,260));
  const firstFrame=await outer.locator('iframe[data-sidebar-browser-frame]:visible').first().elementHandle();
  await page.evaluate(url=>window.FundsAgentOutputs.openTarget({tab:'browser',url}),base+'/second');
  await web.getByText('绿色明细').waitFor();
  const second=await tab.getAttribute('data-dockkit-tab');
  assert.notEqual(first,second);
  console.log('two pages',counts,'first still mounted',await firstFrame.evaluate(el=>el.isConnected));
  // Observe painted pixels at the centre of the page while switching.
  const area=await outer.locator('iframe[data-sidebar-browser-frame]:visible').first().boundingBox();
  await app.evaluate(({webContents},{url,area})=>{
    const wc=webContents.getAllWebContents().find(c=>c.getURL()===url);
    const colors=[];
    wc.beginFrameSubscription(false,image=>{
      const rgba=image.crop({x:Math.round(area.x+0.5*area.width),y:Math.round(area.y+0.5*area.height),width:1,height:1}).toBitmap();
      const [b,g,r]=rgba;
      colors.push([r,g,b]);
    });
    globalThis.ftTabFrames=()=>{wc.endFrameSubscription();return colors;};
  },{url:page.url(),area});
  for (let i=0;i<3;i++) {
    await switchTab(outer,first);
    await web.getByText('蓝色文章').waitFor();
    await switchTab(outer,second);
    await web.getByText('绿色明细').waitFor();
  }
  await switchTab(outer,first);
  await web.getByText('蓝色文章').waitFor();
  const saved=await web.getByRole('textbox').inputValue(), y=await web.locator('body').evaluate(el=>el.ownerDocument.defaultView.scrollY);
  console.log('after switching',counts,'same form',saved==='保留草稿','scroll',y);
  const colors=await app.evaluate(()=>globalThis.ftTabFrames());
  // The display's color profile can shift channels. A blank/white frame
  // has neither document's strong green or blue dominant channel.
  const blue=colors.filter(([r,g,b])=>b>g+30 && b>r+30).length;
  const green=colors.filter(([r,g,b])=>g>b+12 && g>r+30).length;
  console.log('painted frames',{blue,green,other:colors.length-blue-green});
  assert.ok(blue && green);
  assert.equal(blue+green,colors.length,'another surface flashed between the two web pages');
  assert.deepEqual(counts,{'/article':1,'/second':1});
  assert.equal(saved,'保留草稿');
  assert.equal(y,260);
  assert.equal(await firstFrame.evaluate(el=>el.isConnected),true);
  const openTool=async kind=>{
    await page.locator('#appRail .op-rail').click();
    await page.locator('#caseFilesMenu [data-kind="'+kind+'"] .cf-label').click();
  };
  await openTool('terminal');
  const term=outer.locator('[data-sidebar-terminal] .xterm-screen:visible').first();
  await term.waitFor();
  const canvas=await term.elementHandle(),terminal=await tab.getAttribute('data-dockkit-tab');
  await switchTab(outer,first);
  await web.getByText('蓝色文章').waitFor();
  await switchTab(outer,terminal);
  await term.waitFor();
  assert.ok(await canvas.evaluate(el=>el.isConnected && el.checkVisibility()),'terminal viewport was recreated');
  await switchTab(outer,first);
  assert.equal(await web.getByRole('textbox').inputValue(),'保留草稿');
  await outer.locator('[data-dockkit-tab-close="'+first+'"]:visible').first().click();
  await switchTab(outer,second);
  await web.getByText('绿色明细').waitFor();
  assert.equal(await firstFrame.evaluate(el=>el.isConnected),false);
  const sid=await page.evaluate(()=>window.agentPreviewDock.previewSession());
  const file=page.frameLocator('.op-frame:not(.op-tools):not([hidden])');
  const selected=file.locator('[data-dockkit-tab][aria-selected=true]:visible').first();
  const openFile=async name=>page.evaluate(([sessionId,n])=>window.FundsAgentOutputs.openTarget({
    sessionId,address:'dsh-resource://file/session/'+sessionId+'/'+encodeURIComponent(n)}),[sid,name]);
  await page.evaluate(()=>window.FundsAgentOutputs.refresh(true));
  await openFile('说明.md');
  const markdown=file.locator('[data-document-markdown]:visible').first();
  await markdown.waitFor();
  const md=await selected.getAttribute('data-dockkit-tab'), doc=await markdown.elementHandle();
  const activeSession=()=>file.locator('body').evaluate(n=>JSON.parse(decodeURIComponent(n.ownerDocument.location.hash.split('=')[1])).sessionId);
  const originalSession=await activeSession();
  await openFile('明细.csv');
  const grid=file.locator('[data-excel-preview]:visible').first();
  await grid.waitFor();
  const csv=await selected.getAttribute('data-dockkit-tab'), sheet=await grid.elementHandle();
  assert.equal(await activeSession(),originalSession);
  await openTool('files');
  await file.locator('[data-files-page]:visible').waitFor();
  const files=await selected.getAttribute('data-dockkit-tab');
  assert.equal(new Set([md,csv,files]).size,3,'unrelated files must share one visible tab strip');
  await switchTab(file,md); await markdown.waitFor();
  assert.ok(await doc.evaluate(el=>el.isConnected && el.checkVisibility()),'Markdown was recreated');
  await switchTab(file,csv); await grid.waitFor();
  assert.ok(await sheet.evaluate(el=>el.isConnected && el.checkVisibility()),'spreadsheet was recreated');
  await switchTab(file,files); await file.locator('[data-files-page]:visible').waitFor();
  // A file written by a tool changes its resource version. The hosting
  // document and sibling tabs must survive both foreground and background edits.
  await openFile('说明.md');
  await markdown.waitFor();
  const host = await file.locator('body').elementHandle();
  const save = async text => {
    await writeFile(path.join(work,'说明.md'), '# ' + text + '\n');
    await page.evaluate(() => window.FundsAgentOutputs.refresh(true));
  };
  await save('已更新的说明');
  await markdown.getByText('已更新的说明',{exact:true}).waitFor();
  assert.ok(await host.evaluate(body=>body.isConnected),'file save reloaded the preview host');
  assert.equal(await selected.getAttribute('data-dockkit-tab'),md);
  await switchTab(file,csv);
  await grid.waitFor();
  await save('后台更新的说明');
  await file.locator('[data-document-markdown]').getByText('后台更新的说明',{exact:true}).waitFor({state:'attached',timeout:5000});
  assert.equal(await selected.getAttribute('data-dockkit-tab'),csv,'background edit stole focus');
  assert.ok(await sheet.evaluate(el=>el.isConnected && el.checkVisibility()),'background edit discarded the spreadsheet');
  await switchTab(file,md);
  await markdown.getByText('后台更新的说明',{exact:true}).waitFor();
  console.log('terminal, markdown, CSV and file tree switched and closed correctly');
  assert.deepEqual(errors,[]);
  // Coming back to the case starts the tools anew: the terminals of the ended Host leave the strip with it.
  const terminals=()=>outer.locator('[data-dockkit-tab]:visible').filter({hasText:/sh|终端/i})
    .evaluateAll(tabs=>tabs.map(el=>el.getAttribute('data-dockkit-tab')));
  for (let i=0;i<2;i++) {
    await page.reload();
    await page.waitForFunction(()=>!!window.FundsAgentPanel && !!window.FundsAgentOutputs);
    if(await page.locator('#agentPreviewDock').isHidden())await page.evaluate(()=>window.FundsAgentPanel.toggle());
    await openTool('terminal');
    // Asked for again while it is starting and once it runs: the same terminal stays.
    const started=await until(async()=>{const now=await terminals();return now.length===1&&now[0];},'a terminal of the ended Host stayed in the strip');
    for (let again=0;again<2;again++) {
      await openTool('terminal');
      await term.waitFor({timeout:40000});
      await delay(1500);
      assert.deepEqual(await terminals(),[started]);
    }
  }
  console.log('one terminal after coming back to the case');
} finally {
  await app?.close();
  site.close();
  await rm(dir,{recursive:true,force:true});
}
