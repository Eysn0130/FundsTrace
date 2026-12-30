import {createRequire} from 'node:module';
import fs from 'node:fs/promises';
import {tmpdir} from 'node:os';
import pathUtil from 'node:path';
import assert from 'node:assert/strict';
import {createInterface} from 'node:readline';
const require = createRequire(new URL('../desktop/harness/tests/package.json',import.meta.url));
const {chromium} = require('playwright-core');
assert.equal(require('playwright-core/package.json').version,require('./package.json').devDependencies['playwright-core']);
const [cid, count, canvas] = process.argv.slice(2).map(Number);
const pending = new Map(), log = console.error;
let key = 0;
let wire = Promise.resolve();
const stall = setTimeout(() => {
  log('The synthetic browser stopped responding after transport step',key);
  void browser.close().finally(()=>process.exit(2));
}, 150000);
stall.unref();
const input = createInterface({input:process.stdin,crlfDelay:Infinity});
const ids = await new Promise(resolve => input.once('line', line => resolve(JSON.parse(line))));
input.on('line', line => {
  const data = JSON.parse(line);
  pending.get(data.key)(data);
  pending.delete(data.key);
});
const browser = await chromium.launch({executablePath:process.env.FT_BROWSER,
  args:['--disable-background-networking','--disable-component-update','--no-first-run']});
const [width,height]=(process.env.FT_SIZE || '1440x960').split('x').map(Number);
const page = await browser.newPage({viewport:{width,height},serviceWorkers:'block',
  deviceScaleFactor:Number(process.env.FT_DPR || 1),reducedMotion:process.env.FT_MOTION || 'no-preference'});
if (process.env.FT_THEME) {
  assert.ok(['light','dark'].includes(process.env.FT_THEME));
  await page.addInitScript(theme => {
    localStorage.setItem('fund_appearance',JSON.stringify({version:1,theme,accent:'blue',translucency:false}));
  },process.env.FT_THEME);
}
function send(path,method,type,body) {
  // With small synchronous named pipes on Windows, two queues of large
  // writes can block each other. Allow only one request on the wire until
  // its reply is received. Browser delivery and rendering remain concurrent.
  const receipt = wire.then(() => new Promise(resolve=>{
    pending.set(++key,resolve);
    process.stdout.write(JSON.stringify({key,path,method,type,body})+'\n');
  }));
  wire = receipt.then(() => undefined);
  return receipt;
}
const {sourceCopies}=require('../../source-copies.cjs');
const folder=await fs.mkdtemp(pathUtil.join(tmpdir(),'FT-sheet-test-'));
const frame={url:'http://synthetic.invalid/'};
const owner={sender:{mainFrame:frame,isDestroyed:()=>false},senderFrame:frame};
let expectedCopy,opened=0;
const copies=sourceCopies({
  temporaryDirectory:folder,origin:'http://synthetic.invalid',token:'synthetic-only',
  app:{getFileIcon:async()=>{throw new Error('No OS icon in synthetic check');}},
  shell:{async openPath(file){
    assert.equal(pathUtil.dirname(pathUtil.dirname(file)),folder);
    assert.equal(pathUtil.basename(file),'syn.csv');
    assert.deepEqual(await fs.readFile(file),expectedCopy);
    assert.equal((await fs.stat(file)).mode & 0o200,0);
    opened++; return '';
  }},
  async fetchSource(url,options){
    const owned=new URL(url);
    assert.equal(owned.origin,'http://synthetic.invalid');
    assert.ok(owned.pathname.startsWith('/api/v1/cases/'+cid+'/sources/'));
    assert.equal(options.redirect,'error');
    const reply=await send(owned.pathname,'GET');
    expectedCopy=Buffer.from(reply.body,'base64');
    return new Response(expectedCopy,{status:reply.status,headers:{'content-disposition':reply.disposition}});
  }
});
await page.exposeFunction('sourceAction',(action,arg)=>{
  if(!['prepare','perform','release'].includes(action))throw new Error('Unknown test action');
  return copies[action](owner,arg);
});
await page.addInitScript(()=>{
  const events=window.testSourceCopies={prepared:[],opened:[],released:[]};
  window.FundsDesktopSources={
    async prepare(value){events.prepared.push(value);return window.sourceAction('prepare',value);},
    async perform(value){await window.sourceAction('perform',value);events.opened.push(value);},
    async release(value){await window.sourceAction('release',value);events.released.push(value);}
  };
  const now=()=>performance.now(), json=Response.prototype.json;
  document.addEventListener('click',e=>{
    if(e.target.closest('[data-ribbon-command="viewFlows"],.edge-original,#edgeNext,#edgePrev,.edge-retry'))
      window.ftSample={click:now()};
  },true);
  Response.prototype.json=async function(){
    const s=window.ftSample;
    if(!s || !/edge_order=true|\/flows\/edge-page|\/original\/table/.test(this.url)) return json.call(this);
    s.bodyStart=now();
    const value=await json.call(this);
    s.decoded=now();
    s.ready=new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(now()))));
    return value;
  };
});
async function timing(label) {
  const result=await page.evaluate(async()=>{
    const s=window.ftSample, end=await s.ready;
    return {clickToBody:s.bodyStart-s.click,bodyAndJSON:s.decoded-s.bodyStart,
      decodedToSecondFrame:end-s.decoded,clickToSecondFrame:end-s.click};
  });
  assert.ok(Object.values(result).every(Number.isFinite));
  log('FT19 ms',count,label,result);
}
const origin = 'http://synthetic.invalid', failures = [], requests = [];
page.setDefaultTimeout(45000);
page.on('pageerror', e => { failures.push(e.message); log('page error',e.message); });
page.on('console', e => { if (e.type()==='error') log('console',e.text().slice(0,150)); });
await page.route('**/*',async route=>{
  const r = route.request(), u = new URL(r.url());
  if (u.origin !== origin) {failures.push('nonlocal request'); return route.abort();}
  const path = u.pathname+u.search;
  if (u.pathname.endsWith('/edge-page')) {
    assert.equal(r.method(),'POST');
    assert.equal(u.search,'');
    const selection=r.postDataJSON();
    assert.equal(new Set(selection.flow_ids).size,count);
    assert.deepEqual([...selection.flow_ids].sort(),[...ids].sort());
    assert.ok(selection.analysis_revision && selection.membership_digest);
  }
  const data = await send(path,r.method(),r.headers()['content-type'],r.postData());
  if (data.status>=400) log('HTTP',data.status,u.pathname);
  if (!u.pathname.startsWith('/static/')) requests.push(path);
  await route.fulfill({status:data.status,contentType:data.type,body:Buffer.from(data.body,'base64')}).catch(()=>{});
});
const shot = async name=>{
  await page.evaluate(()=>document.fonts.ready);
  const notification=page.locator('.ff-toast-stack > :visible').first();
  if(await notification.count())await notification.waitFor({state:'hidden',timeout:9000});
  await page.evaluate(()=>Promise.all(document.getAnimations().filter(a=>a.playState==='running' && a.effect?.getComputedTiming().iterations!==Infinity)
    .map(a=>a.finished.catch(()=>{}))));
  await page.screenshot({path:process.env.FT_OUT+'/'+count+'-'+name+'.png'});
};
async function open(){
  await page.goto(origin+'/?case_id='+cid+'&canvas_id='+canvas,{waitUntil:'domcontentloaded'});
  if(count===0) {
    const row=page.locator('#flowTbody tr[data-id]').first();
    await row.waitFor();
    await row.press('Enter');
    await page.getByText(/没有已登记的原行/).waitFor();
    await shot('missing');
    await page.keyboard.press('Escape');
    assert.ok(!requests.some(p=>p.startsWith('/api/context/')));
    log('No ends. Table Enter opens only the read-only unavailable state.');
    return;
  }
  await page.waitForFunction(n=>typeof state!=='undefined' && state.graph && !state.graphLoading && !state.firstScreen &&
    [...state.graphView.edgeItems.values()].some(e=>e.getModel().data.ids.length===n),count);
  await page.waitForFunction(()=>!layoutJob);
  await page.waitForFunction(()=>{
    const m=JSON.stringify(state.graph.get('group').getMatrix());
    if(window.lastCamera!==m){ window.lastCamera=m; window.lastMove=performance.now(); }
    return performance.now()-window.lastMove>650;
  });
  const point = await page.evaluate(n=>{
    const e=[...state.graphView.edgeItems.values()].find(e=>e.getModel().data.ids.length===n);
    const p=e.getKeyShape().getPoint(.5);
    return state.graph.getClientByPoint(p.x,p.y);
  },count);
  await page.mouse.click(point.x,point.y);
  log('hit',point,await page.evaluate(()=>[!!state.graphView.selectedEdge,state.graphSelection.ids.size]));
  assert.ok(await page.evaluate(()=>!!state.graphView.selectedEdge),'edge selection');
  const button = page.locator('[data-ribbon-command="viewFlows"]:visible').first();
  if (!await button.count()) await page.locator('#ribbonTab-trace').click();
  await button.click();
  await page.locator('#edgeTbody tr[data-flow-id]').first().waitFor();
  await timing('first open');
}
try {
  await open();
  if (count && !canvas) {
    const shown = await page.locator("#edgeTbody tr[data-flow-id]").count();
    log("Boundary",shown,await page.locator("#edgeDisplayed").innerText());
    assert.equal(shown,500);
    assert.equal(await page.locator("#edgeNext:enabled").count(),1,"Can reach next page");
  }
  if (canvas && count===1) {
    const button=page.locator('#edgeTbody .edge-original').first();
    await button.click();
    const sheet=page.locator('dialog.flow-original[open]');
    const view=sheet.locator('.original-sheet-scroll');
    const header=sheet.locator('thead th[scope="col"]');
    await sheet.locator('tr[data-line="53"][aria-current]').waitFor({timeout:7000});
    assert.equal(await header.count(),28);
    assert.equal(await sheet.locator('.sheet-count').innerText(),'73 行');
    await page.waitForFunction(()=>document.querySelector('.original-grid thead th[scope="col"]')?.textContent==='交易卡号',null,{timeout:3500});
    await shot('physical');
    await view.press('Home');
    await page.waitForFunction(()=>document.querySelector('.original-grid thead th[scope="col"]')?.textContent==='date');
    assert.equal(await header.nth(1).textContent(),'payer_account');
    await shot('first-section');
    const filter=sheet.getByRole('textbox',{name:'查找原表'});
    await filter.fill('交易卡号');
    await sheet.locator('tr[data-line="38"] td.sheet-hit').waitFor({timeout:3500});
    await page.waitForFunction(()=>{
      const view = document.querySelector('.original-sheet-scroll').getBoundingClientRect();
      const row = document.querySelector('tr[data-line="38"] .sheet-hit').getBoundingClientRect();
      return row.top>=view.top+31 && row.bottom<view.bottom && row.left>=view.left;
    },null,{timeout:3000});
    await shot('second-heading');
    await filter.fill('');
    await sheet.locator('.sheet-search span:empty').waitFor({state:'attached'});
    await view.press('Home');
    await view.press('End');
    await page.waitForFunction(()=>document.querySelector('.original-grid thead th[scope="col"]')?.textContent==='交易卡号');
    assert.equal(await header.nth(1).textContent(),'交易账号');
    await sheet.locator('.jump-original').click();
    await page.waitForFunction(()=>document.querySelector('tr[data-line="53"][aria-current]')?.getBoundingClientRect().top>0);
    assert.ok(await sheet.locator('.original-place').innerText().then(s=>s.includes('syn-mixed.csv')));
    await page.route('**/api/flows/*/original/table',route=>
      route.fulfill({status:409,contentType:'application/json',body:'{}'}),{times:1});
    await sheet.getByRole('button',{name:'打开文件'}).click();
    await sheet.getByText('原件或画布已变化，请重新核对。',{exact:true}).waitFor({timeout:4500});
    assert.equal(await sheet.locator('td').count(),0);
    assert.equal(await sheet.locator('.source-file:visible').count(),0);
    assert.deepEqual(await page.evaluate(()=>[window.testSourceCopies.opened.length,window.testSourceCopies.released.length]),[0,1]);
    assert.equal(opened,0);
    assert.deepEqual(await fs.readdir(folder),[]);
    await page.keyboard.press('Escape');
    log('Real registered 28-column regions, header switch, file recheck and retirement passed.');
  }
  if (canvas && count!==1) {

    const rows = page.locator('#edgeTbody tr[data-flow-id]');
    const total = Math.ceil(count/500);
    async function verify(n) {
      await page.waitForFunction(()=>document.querySelector('#drawer').getAttribute('aria-busy')==='false');
      const visible=await rows.evaluateAll(rs=>rs.map(r=>r.dataset.flowId));
      log('page',count,n,visible.length,await page.locator('#edgeDisplayed').innerText());
      assert.deepEqual(visible,ids.slice(500*(n-1),500*n));
      assert.equal(await page.locator('#edgePrev').isDisabled(),n===1);
      assert.equal(await page.locator('#edgeNext').isDisabled(),n===total);
      assert.equal(await page.locator('#edgeTableScroll').evaluate(t=>t.scrollTop),0);
      assert.equal(await page.evaluate(()=>document.activeElement.id),'edgeTableScroll');
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    }
    async function turn(selector,key,n) {
      await page.locator(selector).press(key);
      await rows.first().waitFor();
      await verify(n);
      await timing('page '+n);
    }
    await shot('first');
    await verify(1);
    const geometry=await page.evaluate(()=>{
      const box=selector=>document.querySelector(selector).getBoundingClientRect();
      const body=box('#drawerBody'),parties=box('.edge-parties'),sum=box('.edge-totals'),pageBar=box('.edge-footer');
      const row=box('#edgeTbody tr[data-flow-id]'),actions=box('#edgeTbody .edge-row-actions');
      return {theme:document.documentElement.dataset.ftTheme,top:Math.round(parties.top-body.top),bottom:Math.round(body.bottom-pageBar.bottom),
        sumVisible:sum.top>=body.top-1&&sum.bottom<=body.bottom+1,rowsBeforeFooter:Math.floor((pageBar.top-row.top+1)/row.height),
        actionsAccessible:actions.right<=body.right+1,
        scroll:document.querySelector('#drawerBody').scrollTop,
        motion:matchMedia('(prefers-reduced-motion: reduce)').matches,
        transition:getComputedStyle(document.querySelector('#drawer')).transitionDuration};
    });
    log('Opening layout', JSON.stringify(geometry));
    if(process.env.FT_THEME)assert.equal(geometry.theme,process.env.FT_THEME);
    if(width>=960 && height>=640) {
      assert.equal(geometry.scroll,0);
      assert.ok(geometry.top>=-1 && geometry.bottom>=-1 && geometry.sumVisible && geometry.actionsAccessible);
      assert.ok(geometry.rowsBeforeFooter>=2);
    }
    if(geometry.motion)assert.ok(geometry.transition.split(',').every(t=>parseFloat(t)===0));
    assert.match(await rows.nth(0).innerText(),/未标注币种.*0\.00/s);
    assert.match(await rows.nth(1).innerText(),/12\.34.*待核/s);
    assert.match(await rows.nth(2).innerText(),/09:02:00\.123456\+08:00/);
    async function inspect(i,physical) {
      const trigger=rows.nth(i).locator('.edge-original');
      await trigger.focus();
      const box=await trigger.boundingBox();
      assert.ok(box.width>=24 && box.height>=24);
      if (physical===3) {
        await trigger.click();
        log('original target CSS pixels',box.width,box.height);
      } else await trigger.press('Enter');
      const dialog=page.locator('dialog.flow-original[open]');
      const viewport=dialog.locator('.original-sheet-scroll');
      const current=dialog.locator('.original-grid tbody tr[aria-current=true]');
      await current.first().waitFor({timeout:9000});
      await timing('source '+physical);
      const tr=dialog.locator('.original-grid tbody tr[data-line="'+physical+'"]');
      assert.equal(await tr.count(),1);
      assert.equal(await current.getAttribute('data-line'),String(physical));
      assert.equal(await tr.locator('td').nth(3).textContent(),physical===2?'0.00':physical===3?'12.34':'7.77');
      assert.equal(await tr.locator('td').last().textContent(),'合成<记录>');
      assert.deepEqual(await dialog.locator('th[scope="col"]').allTextContents(),[
        '交易时间','本方账号','对方账号','交易金额','收付标志','交易币种','交易状态','摘要'
      ]);
      assert.equal(await dialog.locator('thead [aria-sort="ascending"]').count(),1);
      assert.equal(await dialog.locator('[aria-rowcount]').getAttribute('aria-rowcount'),'1002');
      assert.equal(await dialog.getByRole('button',{name:/上一来源|下一来源/}).count(),0);
      await page.waitForFunction(()=>{
        const q=s=>document.querySelector('dialog.flow-original '+s);
        const tr=q('tr[aria-current]'),vp=q('.original-sheet-scroll');
        if(!tr||!vp)return false;
        const a=tr.getBoundingClientRect(),b=vp.getBoundingClientRect();
        return a.top>=b.top+31 && a.bottom<=b.bottom+1;
      },null,{timeout:3000});
      // Measure final CSS geometry after the compositor has retired the
      // entering transform. A translated DOMRect can differ by one float ULP.
      await dialog.evaluate(d=>Promise.all(d.getAnimations().filter(a=>a.playState==='running')
        .map(a=>a.finished.catch(()=>{}))));
      const geometry=await dialog.evaluate(d=>{
        const rect=s=>d.querySelector(s).getBoundingClientRect();
        const view=rect('.original-sheet-scroll'), head=rect('.sheet-search'), foot=rect('.original-place');
        return {width:d.clientWidth,position:Math.round(rect('tr[aria-current]').top-view.top),
          left:foot.left<view.left+5,foot:foot.top>=view.bottom,search:head.bottom<=view.top && head.left>d.clientWidth/2,
          rows:Math.round(view.height/30),overflow:d.scrollWidth-d.clientWidth,
          color:getComputedStyle(d.querySelector('tr[aria-current] td')).backgroundColor,
          rowHeight:rect('tr[aria-current]').height};
      });
      log('Source row and frame', physical, geometry);
      assert.equal(geometry.rowHeight,30);
      assert.equal(geometry.color,'rgb(255, 226, 191)');
      assert.ok(geometry.left && geometry.foot && geometry.search && geometry.rows>=14 && geometry.overflow<=1);
      if (physical===3) {
        const search=dialog.getByRole('textbox',{name:'查找原表'});
        assert.equal(await dialog.getByRole('button',{name:'关闭',exact:true}).count(),1);
        if(process.env.FT_MOTION==='reduce') assert.equal(await dialog.evaluate(d=>d.getAnimations({subtree:true}).length),0);
        await shot('original');
        const open=dialog.getByRole('button',{name:'打开文件'});
        await open.click();
        await page.waitForFunction(()=>window.testSourceCopies.opened.length===1);
        assert.deepEqual(await page.evaluate(()=>Object.keys(window.testSourceCopies.prepared[0]).sort()),['caseId','sourceId']);
        const command=await page.evaluate(()=>window.testSourceCopies.opened[0]);
        assert.equal(command.action,'open'); assert.match(command.ticket,/^[0-9a-f-]{36}$/);
        assert.deepEqual(Object.keys(command).sort(),['action','ticket']);
        assert.equal(opened,1);
        log('Verified retained bytes, read-only copy and exact desktop action up to the OS boundary.');
        await search.fill('账号');
        await dialog.getByText('1 / 2',{exact:true}).waitFor();
        await search.press('Enter');
        await dialog.getByText('2 / 2',{exact:true}).waitFor();
        await search.press('Shift+Enter');
        await dialog.getByText('1 / 2',{exact:true}).waitFor();
        await search.fill('合成<记录>');
        await dialog.getByText('1 / 1,001',{exact:true}).waitFor();
        await search.press('Shift+Enter');
        await dialog.locator('tr[data-line="1002"] .sheet-hit').waitFor();
        await search.fill('');
        await dialog.locator('tr[data-line="3"][aria-current]').waitFor();
        await viewport.press('End');
        await dialog.locator('tr[data-line="1002"]').waitFor();
        await viewport.press('Home');
        await dialog.locator('tr[data-line="2"]').waitFor();
        await dialog.locator('.jump-original').click();
        await viewport.focus();
      }
      if (physical===502) {
        await page.waitForFunction(()=>{
          const q=s=>document.querySelector('dialog.flow-original '+s).getBoundingClientRect();
          const vp=q('.original-sheet-scroll'), tr=q('tr[aria-current]');
          return Math.abs(tr.top+tr.height/2 - (vp.top+vp.height/2+16)) < 3;
        },null,{timeout:3000});
        await shot('centered');
        const search=dialog.getByRole('textbox',{name:'查找原表'});
        await search.fill('12.34');
        await dialog.locator('tr[data-line="3"] .sheet-hit').waitFor();
        await dialog.locator('.jump-original').click();
        await dialog.locator('tr[data-line="502"][aria-current]').waitFor();
      }
      if (physical===1002) await shot('last-source');
      await page.keyboard.press('Escape');
      await dialog.waitFor({state:'detached'});
      assert.ok(await trigger.evaluate(t=>t===document.activeElement));
    }
    if(count===1001) {
      await page.locator('#btnCloseDrawer').click();
      await page.locator('[data-ribbon-command="viewFlows"]:visible').first().click();
      await rows.first().waitFor();
      await timing('repeat open');
      await verify(1);
      await inspect(1,3);
      for (const i of [0,1,3,4,499]) if(i!==1) await inspect(i,i+2);
      await shot('boundary');
    }
    if(count===1001) {
      const target=rows.nth(1).locator('.edge-original');
      const dialog=page.locator('dialog.flow-original[open]');
      const pattern='**/api/flows/*/original/table';
      // The representative can be the later ID. Keep every other posting, but
      // never open the lower ID as a substitute for the displayed observation.
      const originalIds=await page.evaluate(()=>{
        const [first, row] = edgeWorkspace.rows;
        const old = row.observation_ids;
        row.observation_ids = [first.id,row.id,first.id];
        return old;
      });
      await target.click();
      await dialog.locator('tr[data-line="3"][aria-current]').waitFor({timeout:6000});
      await dialog.getByText('观察 1 / 2',{exact:true}).waitFor();
      await dialog.getByRole('button',{name:'下一来源'}).click();
      await dialog.locator('tr[data-line="2"][aria-current]').waitFor();
      await dialog.getByRole('button',{name:'上一来源'}).click();
      await dialog.locator('tr[data-line="3"][aria-current]').waitFor();
      await page.keyboard.press('Escape');
      await dialog.waitFor({state:'detached'});
      await page.evaluate(old=>{edgeWorkspace.rows[1].observation_ids=old;},originalIds);
      log('Displayed observation leads when it is the later ID, with each other source visited once.');
      const headers=Array.from({length:87},(_,i)=>i===0?'':i===2||i===85?'金额':'原始列 '+(i+1));
      const values=Array.from({length:87},(_,i)=>i===0?'':i===1?'<b>原样文字</b>':i===85?'0'.repeat(111)+'7.77':'保持原样 '+(i+1));
      function reply(route) {
        const url=new URL(route.request().url()), q=route.request().postDataJSON();
        const headerHit=q.query==='金额'&&{rank:0,header:true,index:Math.abs(q.hit)%2,total:2,column:q.hit%2?85:2};
        return {case_id:cid,canvas_id:canvas,flow_id:url.pathname.split('/').at(-3),position:1,total:1,
          membership_digest:q.membership_digest,analysis_revision:q.analysis_revision,
          original:{filename:'合成.csv',source_id:'f'.repeat(32),verified:true,sheet:'源表',source_row:3,
            table:{headers,widths:headers.map(()=>13),offset:0,center:0,count:1,anchor:0,key:'a'.repeat(32),
              match:headerHit||null,column:null,mixed:false,rows:[{line:3,values,heading:false}]}}};
      }
      const respond=async route=>route.fulfill({json:reply(route)});
      await page.route(pattern,respond);
      await target.click();
      await dialog.locator('tr[data-line]').waitFor();
      assert.equal(await dialog.locator('th[scope="col"]').count(),87);
      assert.equal(await dialog.locator('td[aria-label="空单元格"]').count(),1);
      assert.equal(await dialog.locator('td b').count(),0);
      assert.equal(await dialog.locator('tr[data-line] td').nth(85).textContent(),values[85]);
      const search=dialog.getByRole('textbox',{name:'查找原表'});
      await search.fill('金额');
      await dialog.getByText('1 / 2',{exact:true}).waitFor();
      await search.press('Enter');
      await dialog.getByText('2 / 2',{exact:true}).waitFor();
      await page.waitForFunction(()=>{
        const vp=document.querySelector('.original-sheet-scroll');
        const target=vp.querySelector('th.sheet-hit');
        return target && vp.scrollLeft>8000 && target.getBoundingClientRect().right<=vp.getBoundingClientRect().right+1;
      });
      await shot('wide-source');
      await search.fill('不匹配的词');
      await dialog.getByText('未找到',{exact:true}).waitFor();
      await page.keyboard.press('Escape');
      await dialog.waitFor({state:'detached'});
      await page.unroute(pattern,respond);
      const full='一段原文\n'.repeat(15)+'Z'.repeat(32768);
      const longValue=async route=>{
        const payload=reply(route), q=route.request().postDataJSON();
        const lines=Array.from({length:40},(_,i)=>({line:i===19?3:i+10,
          values:[String(i),full.slice(0,195)],clipped:[1],heading:false,
          ...(i===18 || i===20 ? {kinds:{1:i===18?'formula':'saved'}} : {})}));
        const grid={headers:['顺序','长备注'],widths:[8,55],offset:0,center:q.center??19,
          anchor:19,key:'b'.repeat(32),count:40,match:null,column:null,mixed:false,rows:lines};
        payload.original.table=q.column==null?grid:{key:grid.key,cell:{line:lines[q.center].line,column:q.column,value:full}};
        await route.fulfill({json:payload});
      };
      await page.route(pattern,longValue);
      await target.click();
      const selected=dialog.locator('tr[aria-current=true] td[data-clipped]');
      await selected.waitFor();
      await page.waitForFunction(()=>{
        const vp=document.querySelector('.original-sheet-scroll').getBoundingClientRect();
        const tr=document.querySelector('.original-grid tr[aria-current]').getBoundingClientRect();
        return Math.abs(tr.top+tr.height/2-(vp.top+vp.height/2+16))<3;
      },null,{timeout:3000});
      assert.deepEqual(await dialog.locator('tr[data-line]').evaluateAll(all=>[...new Set(all.map(r=>r.offsetHeight))]),[30]);
      await selected.click();
      await dialog.locator('.sheet-value:popover-open pre').waitFor({timeout:3000});
      assert.equal(await dialog.locator('.sheet-value pre').textContent(),full);
      assert.equal(await dialog.locator('.sheet-value strong').isVisible(),false);
      for(const [kind,label] of [['formula','原表公式'],['saved','公式的留存结果']]){
        await page.keyboard.press('Escape');
        await dialog.locator('.sheet-value:popover-open').waitFor({state:'hidden'});
        const original=dialog.locator('td[data-kind="'+kind+'"][data-clipped]');
        assert.equal(await original.getAttribute('title'),label+' · 查看完整单元格');
        await original.click();
        await dialog.locator('.sheet-value:popover-open strong').waitFor({timeout:3000});
        assert.equal(await dialog.locator('.sheet-value strong').textContent(),label);
        await shot('provenance-'+kind);
        assert.equal(await dialog.locator('.sheet-value pre').textContent(),full);
      }
      await page.keyboard.press('Escape');
      await dialog.locator('.sheet-value:popover-open').waitFor({state:'hidden'});
      await dialog.locator('.original-sheet-scroll').press('End');
      await dialog.locator('.original-sheet-scroll').press('Home');
      await dialog.locator('.jump-original').click();
      await selected.waitFor();
      await page.keyboard.press('Escape');
      await dialog.waitFor({state:'detached'});
      await page.unroute(pattern,longValue);
      log('Multiline clipped previews remained 30px and the complete 32 KiB value was reopened.');

      await page.route(pattern,route=>route.fulfill({json:{...reply(route),flow_id:'9007199254740995'}}),{times:1});
      await target.press('Enter');
      const reload=dialog.getByRole('button',{name:'重试'});
      await reload.waitFor();
      assert.equal(await dialog.locator('td').count(),0);
      await reload.press('Enter');
      await dialog.locator('tr[aria-current] td').first().waitFor();
      assert.equal(await dialog.locator('tr[aria-current] td').count(),8);
      await page.keyboard.press('Escape');
      await dialog.waitFor({state:'detached'});
      log('Wide source, duplicate and blank headers, unchanged literal text, exact value, recovery and wrong-ID rejection passed.');
    }

    for(let n=2;n<=total;n++) {
      await turn('#edgeNext','Enter',n);
      if(count===1001) await inspect(0,(n-1)*500+2);
    }
    await shot('last');
    for(let n=total-1;n>=1;n--) await turn('#edgePrev','Space',n);
    assert.ok(!requests.some(path=>path.startsWith('/api/context/')));
    if(count===501) {
      await page.route('**/api/flows/edge-page',async route=>{
        await route.fulfill({status:503,contentType:'application/json',body:'{"detail":"合成读取失败"}'});
      },{times:1});
      await page.locator('#edgeNext').press('Space');
      const retry=page.locator('#edgeTbody .edge-retry');
      await retry.waitFor();
      assert.ok(await retry.evaluate(b=>document.activeElement===b));
      assert.equal(await rows.count(),0);
      await page.keyboard.press('Enter');
      await rows.first().waitFor();
      await verify(2);
      await timing('retry');
      await page.reload({waitUntil:'domcontentloaded'});
      await page.waitForFunction(()=>typeof state!=='undefined' && state.graph && !state.firstScreen && !state.graphLoading);
      assert.equal(await page.locator('#edgeTbody tr').count(),0);
      await open();
      await verify(1);
      log('503 retry retained page 2. Reopened page 1 after reload.');
      // Simulate an old response arriving after A -> B -> A in one task.
      const trigger=rows.first().locator('.edge-original');
      let release;
      const delayed=new Promise(done=>{release=done});
      let caught;
      const started=new Promise(done=>{caught=done});
      await page.route('**/api/flows/*/original/table',async route=>{
        caught();
        await delayed;
        await route.fulfill({status:409,body:'{}',contentType:'application/json'}).catch(()=>{});
      },{times:1});
      await trigger.click();
      await started;
      await page.evaluate(()=>{
        const owner=state.caseId;
        state.caseGeneration++;
        state.caseId=owner+1;
        state.caseGeneration++;
        state.caseId=owner;
      });
      release();
      await page.locator('dialog.flow-original').waitFor({state:'detached'});
      assert.equal(await page.locator('.original-place,dialog.flow-original td').count(),0);
      log('Retired binding rejected after A to B to A.');

    }
  }
  assert.deepEqual(failures,[]);
} catch(e) {
  log('requests', requests.map(x=>x.split('?')[0]).slice(-24));
  await shot('failure').catch(()=>{});
  throw e;
} finally {
  clearTimeout(stall); await browser.close();
  await copies.dispose();
  await fs.rm(folder,{recursive:true,force:true});
  input.close(); process.stdin.pause();
}
