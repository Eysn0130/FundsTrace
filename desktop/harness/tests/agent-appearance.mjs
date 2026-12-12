// Check the rendered sidebar, chat and nested plugin host across live palette changes.
import assert from 'node:assert/strict';
import {mkdtemp, rm} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {_electron as electron} from 'playwright-core';

const desktop=fileURLToPath(new URL('../../',import.meta.url));
const dir=await mkdtemp(path.join(tmpdir(),'ft-appearance-'));
const env={...process.env,FT_HARNESS_TEST_GATE:dir,TMPDIR:dir};
delete env.ELECTRON_RUN_AS_NODE;
let app;
async function until(read,label) {
  for (let i=0;i<300;i++) {
    const value=await read();
    if (value) return value;
    await delay(120);
  }
  throw Error(label);
}
try {
  app=await electron.launch({args:[desktop,'--synthetic','--agent-workbench','--agent-workbench-acceptance'],env,
    executablePath:process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop,'package.json'))('electron')});
  const page=await until(()=>app.context().pages().find(p=>p.url().includes('case_id=')),'canvas');
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.waitForFunction(()=>!!window.FundsAgentPanel);
  if (await page.locator('#agentPreviewDock').isHidden()) await page.evaluate(()=>window.FundsAgentPanel.toggle());
  const chat=await until(()=>page.frames().find(f=>/\/__agent\/[0-9a-f-]{36}\/$/.test(f.url())),'conversation');
  const panel=chat.parentFrame();
  const drawer=panel.locator('#agentNavigation');
  const colors=async (theme,accent)=>{
    await page.evaluate(value=>window.FundsAppearance.save({...window.FundsAppearance.get(),...value}),{theme,accent});
    await panel.waitForFunction(({theme,accent})=>{
      const data=document.documentElement.dataset;
      return data.ftTheme===theme && data.ftAccent===accent;
    },{theme,accent});
    return page.evaluate(()=>{
      const probe=document.createElement('span');
      document.body.append(probe);
      const palette=Object.fromEntries(['surface-rail','surface-raised','selection-surface','text-primary','muted',
        'accent-link','action-fill','action-hover','action-on'].map(name=>{
        probe.style.color='var(--'+name+')';
        return [name,getComputedStyle(probe).color];
      }));
      probe.remove();
      return palette;
    });
  };
  const color=(el,prop='backgroundColor')=>el.evaluate((node,key)=>getComputedStyle(node)[key],prop);
  const token=(frame,name)=>frame.evaluate(key=>{
    const probe=document.createElement('span');
    document.body.append(probe);
    probe.style.color='var(--dsw-'+key+')';
    const result=getComputedStyle(probe).color;
    probe.remove();
    return result;
  },name);
  const composer=chat.locator('[data-conversation-variant=main] [data-composer-input][contenteditable=true]').first();
  await composer.fill('FT-BROWSER-LINK http://127.0.0.1:43210/article');
  await composer.press('Enter');
  await chat.getByRole('link',{name:'合成网页'}).waitFor();
  await page.locator('#agentPreviewSplitter').press('End');
  if (!await drawer.isVisible()) await panel.locator('#history').click();
  await panel.locator('[data-nav-mode=docked] #agentNavigation').waitFor();
  const current=drawer.locator('.nav-thread[data-active=true] .nav-thread-pick');
  await current.waitFor();
  await page.mouse.move(120,380);
  let palette;
  for (const accent of ['blue','teal','violet','amber','rose']) {
    palette=await colors('light',accent);
    await until(async()=>await token(chat,'specific-bubble')===palette['selection-surface'],'bubble '+accent);
    assert.equal(await color(drawer),palette['surface-rail']);
    assert.equal(await color(panel.locator('.workspace > .panel')),palette['surface-raised']);
    assert.notEqual(palette['surface-rail'],palette['surface-raised']);
    assert.equal(await color(current,'color'),palette['accent-link']);
    assert.equal(await color(composer,'color'),palette['text-primary']);
    assert.equal(await token(chat,'alias-label-tertiary'),palette.muted);
    assert.equal(await token(chat,'alias-link'),palette['accent-link']);
    assert.equal(await color(drawer.locator('.nav-new')),palette['action-fill']);
  }
  await drawer.locator('.nav-new').hover();
  assert.equal(await color(drawer.locator('.nav-new')),palette['action-hover']);
  await current.hover();
  await drawer.locator('.nav-thread[data-active=true] .nav-ellipsis').click();
  await panel.getByRole('button',{name:'重命名',exact:true}).click();
  const save=panel.locator('.nav-dialog .nav-primary');
  await save.hover();
  assert.equal(await color(save),palette['action-hover']);
  assert.equal(await color(save,'color'),palette['action-on']);
  await panel.locator('.nav-dialog:modal').getByRole('button',{name:'取消'}).click();
  const dark=await colors('dark','blue');
  assert.equal(await color(drawer),dark['surface-raised']);
  await page.locator('#agentPreviewSplitter').press('Home');
  if (!await drawer.isVisible()) await panel.locator('#history').click();
  await panel.locator('[data-nav-mode=floating] #agentNavigation').waitFor();
  palette=await colors('light','blue');
  assert.equal(await color(drawer),palette['surface-rail']);
  // Sample the host, plugin toolbar and nested content together. Waiting for
  // eventually matching tokens would miss a single white frame on a dark page.
  await page.evaluate(() => {
    const stats = window.pluginPaint = {dark:0, light:0, mismatch:0, loading:0};
    const sample = () => {
      const host = document.querySelector('#agentDesignPage:not([hidden])')?.contentDocument;
      const frame = host?.querySelector('.fta-agent-settings-frame');
      if (frame?.checkVisibility({visibilityProperty:true})) {
        const theme = document.documentElement.dataset.ftTheme;
        const doc = frame.contentDocument;
        stats[theme]++;
        if (host.documentElement.dataset.ftTheme !== theme || doc.documentElement.style.colorScheme !== theme ||
            doc.body.hasAttribute('data-ds-dark-theme') !== (theme === 'dark')) stats.mismatch++;
        if (!doc.querySelector('[data-plugin-panel][aria-busy=false]') || doc.querySelector('[data-plugin-loading]')) stats.loading++;
      }
      stats.frame = requestAnimationFrame(sample);
    };
    sample();
  });
  await drawer.getByRole('button',{name:'插件',exact:true}).click();
  const manager=await until(()=>page.frames().find(f=>f.url().includes('#fundstrace-plugins')),'plugins');
  await manager.locator('body').waitFor({state:'attached'});
  await page.frameLocator('#agentDesignPage').locator('.fta-agent-settings-frame').waitFor({state:'visible'});
  for (const accent of ['blue','violet']) {
    const next=await colors('light',accent);
    await until(async()=>await token(manager,'alias-button-primary-fill')===next['action-fill'],'plugin '+accent);
    assert.equal(await token(manager,'alias-label-tertiary'),next.muted);
    await colors('dark',accent);
    await until(async()=>await token(manager,'alias-button-primary-fill')!==next['action-fill'],'restore dark');
  }
  const paint = await page.evaluate(async () => {
    for (const theme of ['light','dark','light','dark']) {
      window.FundsAppearance.apply({...window.FundsAppearance.get(),theme});
      await new Promise(requestAnimationFrame);
    }
    cancelAnimationFrame(window.pluginPaint.frame);
    return window.pluginPaint;
  });
  assert.ok(paint.light && paint.dark);
  assert.equal(paint.mismatch,0,'plugin theme lagged the visible workbench');
  assert.equal(paint.loading,0,'plugin shell was revealed before the list was ready');
  assert.deepEqual(errors,[]);
  console.log('Appearance passed: both navigation layouts, 5 accents, chat, rename, plugin and return to dark.');
} finally {
  await app?.close();
  await rm(dir,{recursive:true,force:true});
}
