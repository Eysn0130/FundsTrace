// Real assistant Markdown -> the left browser. Run with --from-file to start with an open case document.
import {caseWorkspace} from './case-workspace.mjs';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {mkdtemp, rm, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {_electron as electron} from 'playwright-core';

const desktop = fileURLToPath(new URL('../../', import.meta.url));
const dir = await mkdtemp(path.join(tmpdir(), 'ft-reply-link-'));
const fromFile = process.argv.includes('--from-file');
const visits = [];
let releaseArticle;
const articleReady = new Promise(resolve => { releaseArticle = resolve; });
const site = createServer(async (req, res) => {
  visits.push(req.url);
  if (req.url === '/article') await articleReady;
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
  const composer = chat.locator('[data-conversation-variant=main] [data-composer-input][contenteditable="true"]').first();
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
  const topRow = async () => {
    await page.waitForFunction(() => {
      const toolbar = document.getElementById('editorToolbar'), slot = document.getElementById('appPageHost');
      return toolbar.dataset.ribbonLayout === (slot.clientWidth < 560 ? 'stacked' : 'narrow') &&
        Math.abs(toolbar.getBoundingClientRect().width - slot.clientWidth) < 1 && !document.getElementById('btnCanvasSave').disabled;
    });
    const [slot, ...controls] = await page.evaluate(() => {
      const header = document.querySelector('.ribbon-tabbar');
      const controls = [...header.querySelectorAll('button, select')];
      return [document.getElementById('appPageHost'), ...controls].map(node => {
        const rect = node.getBoundingClientRect().toJSON();
        if (node.tagName === 'SELECT') {
          const style = getComputedStyle(node);
          rect.textSpace = node.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
          rect.defaultName = 4 * parseFloat(style.fontSize);
        }
        return rect;
      });
    });
    assert.equal(controls.length, 12, 'all four tabs, two selectors and six actions');
    const center = node => node.top + node.height / 2;
    const firstTab = controls[0];
    for (const [i, control] of controls.entries()) {
      const previous = controls[i - 1];
      assert.ok(control.width >= 24 && control.height >= 24 && control.left >= slot.left && control.right <= slot.right, 'all actions fit inside the left pane');
      if (slot.width >= 560) assert.ok(Math.abs(center(control) - center(firstTab)) < 2, 'one row including save, history, view, details and collapse');
      if (previous && previous.bottom > control.top + 1) assert.ok(previous.right <= control.left, 'adjacent controls must not overlap');
    }
    for (const select of controls.slice(4, 6)) {
      assert.ok(Math.abs(center(select) - center(firstTab)) < 2, 'selectors belong in the tabs row');
      assert.ok(select.textSpace >= select.defaultName, 'four Chinese characters fit before the dropdown arrow');
      assert.ok(select.width >= 74 && select.right <= slot.right, 'both names and arrows fit inside the left pane ' + JSON.stringify({slot, select}));
    }
    await page.locator('#ribbonTab-common').press('Tab');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'caseSelect');
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'canvasSel');
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'btnCanvasSave');
    return Math.round(slot.width);
  };
  const slotWidths = [await topRow()];
  const zoom = await host.evaluate(({view}) => view.webContents.getZoomFactor());
  await host.evaluate(({view}, factor) => view.webContents.setZoomFactor(factor), zoom * 1.25);
  await page.locator('#agentPreviewSplitter').press('End');
  await page.waitForFunction(() => document.getElementById('appPageHost').clientWidth <= 420);
  slotWidths.push(await topRow());
  await host.evaluate(({view}, factor) => view.webContents.setZoomFactor(factor), zoom);
  await page.locator('#agentPreviewSplitter').press('End');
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
  if (fromFile) {
    const work = await caseWorkspace(app);
    await writeFile(path.join(work, 'reply-preview.md'), '# Synthetic document\n\nFirst preview fixture');
    await page.evaluate(async () => {
      await window.FundsAgentOutputs.refresh();
      const sessionId = await window.agentPreviewDock.previewSession();
      await window.FundsAgentOutputs.openTarget({sessionId, address:'dsh-resource://file/session/' + sessionId + '/reply-preview.md'});
    });
    const doc = await until(() => page.frames().find(f => f.url().includes('reply-preview.md')), 'case document missing');
    await doc.getByText('First preview fixture').first().waitFor();
    await page.locator('#outputsPage .op-frame:not(.op-tools)').waitFor({state:'visible'});
  }
  // A link opens once the user has agreed to its whole address.
  const agree = page.locator('dialog.feedback-confirm[open]').getByRole('button', {name:'打开'});
  await link.click();
  await agree.click();
  // Hold the web response and sample the surface under the pointer on every animation frame.
  await page.evaluate(file => {
    const previous = document.querySelector(file ? '#outputsPage .op-frame:not(.op-tools)' : '#graphPage');
    window.paintedBeforeArticle = [];
    const sample = () => {
      const {left, top, width, height} = previous.getBoundingClientRect();
      const hit = document.elementFromPoint(left + width / 2, top + height / 2);
      window.paintedBeforeArticle.push(previous.contains(hit));
      window.paintSample = requestAnimationFrame(sample);
    };
    sample();
  }, fromFile);
  await until(() => visits.includes('/article'), 'web request did not start');
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  const keptPrevious = await page.evaluate(() => {
    cancelAnimationFrame(window.paintSample);
    return window.paintedBeforeArticle.length > 1 && window.paintedBeforeArticle.every(Boolean);
  });
  assert.ok(keptPrevious, 'the blank case or starting tools frame appeared before the article');
  releaseArticle();
  await page.waitForFunction(() => new URL(location.href).searchParams.get('page') === 'outputs');
  const left = await until(() => page.frames().find(f => f.url().includes('#ft-preview=') && f.url().includes('browser')), 'file-area browser missing');
  // Background web tabs remain mounted. Only the foreground address belongs
  // to the selected tab, and there must be exactly one in this single pane.
  const address = left.locator('input[aria-label="输入 HTTP(S) 地址"]:visible');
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
  const existingBrowser = await left.evaluateHandle(() => document);
  if (!fromFile) {
    await left.locator('button[data-sidebar-right-toggle]').last().click();
    await page.waitForFunction(() => new URL(location.href).searchParams.get('page') !== 'outputs');
  }
  await chat.locator('a').filter({hasText:'不允许嵌入'}).first().click();
  await agree.click();
  await until(() => visits.includes('/no-embed'), 'second reply link did not open');
  await page.waitForFunction(() => new URL(location.href).searchParams.get('page') === 'outputs');
  assert.equal(await address.count(),1);
  assert.equal(await address.inputValue(), new URL('/no-embed',article).href);
  assert.equal(await left.locator('[data-dockkit-host][hidden] input[aria-label="输入 HTTP(S) 地址"]').inputValue(), article);
  assert.equal(visits.filter(url=>url==='/article').length,1,'switching links must preserve the previous document');
  assert.ok(await existingBrowser.evaluate(doc => doc === document), 'another reply link must reuse the browser document');
  assert.equal(visits.filter(url => url === '/no-embed').length, 1);
  assert.equal((await layout()).changes, 6, 'a non-embeddable page cannot bounce the conversation');
  assert.ok(!left.childFrames().some(f => f.url() === new URL('/no-embed',article).href), 'the browser honored the page’s frame policy');
  console.log('Native window content (DIP):', {initialSize, narrowSize, slotWidths});
  console.log('Reply links loaded in the left area. Narrow/wide resize, button and keyboard fullscreen, return and refused content stayed stable.');
} finally {
  releaseArticle();
  await app?.close();
  site.close();
  await rm(dir, {recursive:true,force:true});
}
