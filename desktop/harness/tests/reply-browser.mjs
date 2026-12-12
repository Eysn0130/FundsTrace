// Real assistant Markdown -> the left file-area browser. All networking stays on loopback.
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
const dir = await mkdtemp(path.join(tmpdir(), 'ft-reply-link-'));
const visits = [];
const site = createServer((req, res) => {
  visits.push(req.url);
  if (req.url === '/no-embed') res.setHeader('X-Frame-Options', 'DENY');
  res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8'}).end('<title>Synthetic browser page</title><p>Local synthetic article</p>');
});
await new Promise(resolve => site.listen(0, '127.0.0.1', resolve));
const article = 'http://127.0.0.1:' + site.address().port + '/article';
const env = {...process.env, FT_HARNESS_TEST_GATE: dir};
delete env.ELECTRON_RUN_AS_NODE;
const until = async (read, description) => {
  const deadline = Date.now() + 45000;
  while (Date.now() < deadline) {
    const value = await read();
    if (value) return value;
    await delay(100);
  }
  throw Error(description);
};
let app;
try {
  app = await electron.launch({args: [desktop, '--synthetic', '--agent-workbench', '--agent-workbench-acceptance'], env,
    executablePath: process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop, 'package.json'))('electron')});
  const page = await until(() => app.context().pages().find(p => /case_id=/.test(p.url())), 'canvas missing');
  await page.waitForFunction(() => Boolean(window.FundsAgentPanel));
  await page.evaluate(() => { if (document.getElementById('agentPreviewDock').hidden) window.FundsAgentPanel.toggle(); });
  const chat = await until(() => page.frames().find(f => /\/__agent\/[0-9a-f-]{36}\/$/.test(f.url())), 'conversation missing');
  await chat.waitForFunction(() => Boolean(window.FundsHarnessEmbed), null, {timeout: 45000});
  const composer = chat.locator('[data-conversation-variant=main] [data-composer-input]').first();
  await composer.click(); await composer.pressSequentially('FT-BROWSER-LINK ' + article); await composer.press('Enter');
  const link = chat.locator('a').filter({hasText:'合成网页'}).first();
  await link.waitFor({state: 'visible'});
  const host = await app.evaluateHandle(({BrowserWindow}, url) => {
    for (const win of BrowserWindow.getAllWindows()) {
      const view = win.contentView.children.find(child => child.webContents?.getURL() === url);
      if (view) return {win, view};
    }
    throw Error('native window containing the case canvas missing');
  }, page.url());
  const assertWindowFilled = async () => {
    const {content, view, zoom} = await host.evaluate(({win, view}) => ({
      content: win.getContentBounds(), view: view.getBounds(), zoom: view.webContents.getZoomFactor()
    }));
    assert.equal(view.x, 0);
    assert.equal(view.width, content.width);
    assert.equal(view.y + view.height, content.height);
    const rendered = await page.evaluate(() => {
      const shell = document.getElementById('appShell').getBoundingClientRect();
      const dock = document.getElementById('agentPreviewDock');
      const bounds = dock.getBoundingClientRect(), style = getComputedStyle(dock);
      return {width: innerWidth, height: innerHeight, shellRight: shell.right, shellBottom: shell.bottom,
        dockRight: bounds.right + parseFloat(style.marginRight), dockBottom: bounds.bottom + parseFloat(style.marginBottom)};
    });
    assert.ok(Math.abs(rendered.width * zoom - view.width) <= 1, 'renderer must fill native view width');
    assert.ok(Math.abs(rendered.height * zoom - view.height) <= 1, 'renderer must fill native view height');
    for (const right of [rendered.shellRight, rendered.dockRight]) assert.ok(Math.abs(right - rendered.width) <= 1, 'unused strip on right');
    for (const bottom of [rendered.shellBottom, rendered.dockBottom]) assert.ok(Math.abs(bottom - rendered.height) <= 1, 'unused strip below');
    return [content.width, content.height];
  };
  const initialSize = await assertWindowFilled();
  // Resize the real desktop window. Viewport emulation can leave the native surface unpainted.
  const resizeWindow = async ([width, height]) => {
    await host.evaluate(({win}, [w, h]) => win.setContentSize(w, h), [width, height]);
    await until(() => host.evaluate(({win, view}, [w, h]) => {
      const bounds = view.getBounds(), [cw, ch] = win.getContentSize();
      return cw === w && ch === h && bounds.width === w && bounds.y + bounds.height === h;
    }, [width, height]), 'native business view did not resize');
  };
  await resizeWindow([Math.min(1280, initialSize[0]), Math.min(760, initialSize[1])]);
  await page.locator('#agentPreviewSplitter').press('End');
  await page.waitForFunction(() => document.getElementById('appPageHost').clientWidth < 768);
  await page.evaluate(() => {
    window.dockVisibilityChanges = 0;
    new MutationObserver(records => {window.dockVisibilityChanges += records.length;}).observe(
      document.getElementById('agentPreviewDock'), {attributes: true, attributeFilter: ['hidden']});
  });
  await chat.evaluate(() => {
    window.chatBrowserPainted = false;
    const observer = new MutationObserver(() => {
      if (document.querySelector('[data-sidebar-right-panel] input[aria-label="输入 HTTP(S) 地址"]')) window.chatBrowserPainted = true;
    });
    observer.observe(document.body, {subtree:true,childList:true});
  });
  await link.click();
  const left = await until(() => page.frames().find(f => f.url().includes('#ft-preview=') && f.url().includes('browser')), 'file-area browser missing');
  const address = left.locator('input[aria-label="输入 HTTP(S) 地址"]').first();
  await address.waitFor({state:'attached', timeout:45000});
  const actual = await until(() => left.childFrames().find(f => f.url() === article), 'left browser never loaded reply URL');
  assert.match(await actual.locator('body').innerText(), /Local synthetic article/);
  const layout = () => page.evaluate(() => {
    const preview = document.querySelector('.op-tools'), panel = preview.contentDocument.querySelector('[data-sidebar-right-panel]');
    const outer = preview.getBoundingClientRect(), inner = panel?.getBoundingClientRect();
    return {dockHidden: document.getElementById('agentPreviewDock').hidden, changes: window.dockVisibilityChanges,
      width: outer.width, offset: inner?.x, panelWidth: inner?.width};
  });
  await delay(1400); // Let responsive layouts settle across several transition frames.
  const opened = await layout();
  const narrowSize = await assertWindowFilled();
  assert.equal(opened.changes, 0, 'opening a link must not fold or reopen the conversation');
  assert.equal(opened.dockHidden, false);
  assert.ok(Math.abs(opened.offset) < 2 && Math.abs(opened.panelWidth - opened.width) < 2, 'browser should occupy the entire file area');
  assert.equal(await address.inputValue(), article);
  assert.equal(await chat.locator('input[aria-label="输入 HTTP(S) 地址"]').count(), 0, 'browser mounted in the conversation');
  assert.equal(await chat.evaluate(() => window.chatBrowserPainted), false, 'conversation briefly opened its own browser');
  assert.equal(visits.filter(url => url === '/article').length, 1, 'one click loaded the article once');
  // Crossing the upstream breakpoint in either direction cannot change the outer dock.
  await page.locator('#agentPreviewSplitter').press('Home');
  await until(async () => {
    const wide = await layout();
    return wide.width > 768 && Math.abs(wide.offset) < 2 && Math.abs(wide.width - wide.panelWidth) < 2;
  }, 'the wide browser did not fill the file area');
  await page.locator('#agentPreviewSplitter').press('End');
  await until(async () => (await layout()).width < 768, 'did not reach the narrow layout');
  await resizeWindow(initialSize);
  await assertWindowFilled();
  assert.equal((await layout()).changes, 0);
  const mode = left.locator('button[data-sidebar-right-mode]').last();
  await mode.click();
  await page.waitForFunction(() => document.getElementById('agentPreviewDock').hidden);
  await mode.click();
  await page.waitForFunction(() => !document.getElementById('agentPreviewDock').hidden);
  await delay(500);
  assert.equal((await layout()).changes, 2, 'one fold and one restore for explicit fullscreen');
  const shortcut = process.platform === 'darwin' ? 'Meta+Alt+Enter' : 'Control+Alt+Enter';
  await address.press(shortcut);
  await page.waitForFunction(() => document.getElementById('agentPreviewDock').hidden);
  await address.press(shortcut);
  await page.waitForFunction(() => !document.getElementById('agentPreviewDock').hidden);
  assert.equal((await layout()).changes, 4, 'configured shortcut toggled once each way');
  await mode.click();
  await page.locator('#agentPreviewReopen').click();
  await until(async () => await mode.getAttribute('aria-label') === '全屏', 'agent reopen left a stale fullscreen button');
  await left.locator('button[data-sidebar-right-toggle]').last().click();
  await page.waitForFunction(() => new URL(location.href).searchParams.get('page') !== 'outputs');
  await chat.locator('a').filter({hasText:'不允许嵌入'}).first().click();
  await until(() => visits.includes('/no-embed'), 'second reply link did not open');
  await delay(500);
  assert.equal(await address.inputValue(), new URL('/no-embed',article).href);
  assert.equal((await layout()).changes, 6, 'a non-embeddable page cannot bounce the conversation');
  assert.ok(!left.childFrames().some(f => f.url() === new URL('/no-embed',article).href), 'the browser honored the page’s frame policy');
  console.log('Native window content (DIP):', {initialSize, narrowSize});
  console.log('Reply links loaded in the left area. Narrow/wide resize, button and keyboard fullscreen, return and refused content stayed stable.');
} finally {
  await app?.close();
  site.close();
  await rm(dir, {recursive:true,force:true});
}
