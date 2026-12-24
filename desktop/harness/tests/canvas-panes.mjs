// Real Electron interaction with the disposable desktop seed and synthetic Agent.
// Same FT_HARNESS_STAGE, FT_HARNESS_NODE and FT_PLAYWRIGHT_MODULE as icons.mjs.
import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

const require = createRequire(import.meta.url);
const { _electron: electron } = process.env.FT_PLAYWRIGHT_MODULE
  ? require(process.env.FT_PLAYWRIGHT_MODULE) : await import('playwright-core');
const desktop = fileURLToPath(new URL('../../', import.meta.url));
const gate = await mkdtemp(path.join(tmpdir(), 'ft-canvas-panes-'));
const env = { ...process.env, FT_HARNESS_TEST_GATE: gate };
delete env.ELECTRON_RUN_AS_NODE;
let app;
try {
  app = await electron.launch({
    args: [desktop, '--synthetic', '--agent-workbench', '--agent-workbench-acceptance'],
    executablePath: process.env.FT_ELECTRON_BINARY || require('electron'), env, timeout: 60000,
  });
  const business = () => app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\//.test(p.url()));
  for (let i = 0; !business() && i < 200; i++) await delay(100);
  const page = business();
  assert.ok(page, 'desktop workbench did not open');
  if (process.platform === 'darwin' && process.argv.includes('--isolate-pointer')) {
    // Move only the disposable Electron window out of the way of a user's
    // physical pointer. DOM input, scale, dimensions and assertions stay live.
    const bounds = await app.evaluate(({screen}) => screen.getPrimaryDisplay().workArea);
    const testWindow = await app.browserWindow(page);
    await testWindow.evaluate((win, area) => {
      win.setPosition(area.x + area.width - 24, win.getBounds().y, false);
    }, bounds);
  }
  page.setDefaultTimeout(15000);
  await page.waitForFunction(() => window.fundsWorkbenchReady && window.FundsAgentPanel);
  // The Agent startup layer can still own focus after the data page is ready.
  // Start gestures only once its handoff to the workbench is complete.
  const startup = app.context().pages().find(p => p.url().endsWith('/startup/index.html'));
  if (startup) await startup.waitForEvent('close', {timeout:60000});
  await page.locator('#caseSelect').selectOption({label: '合成演示 · 流水核对'});
  const table = page.locator('#flowTableScroll'), first = table.locator('tr[data-id]').first();
  await first.waitFor();
  const left = page.locator('#workspaceSidebarResize'), right = page.locator('#agentPreviewSplitter');
  const settle = () => page.waitForFunction(() =>
    !document.querySelector('#workspace.sidebar-transitioning, #appShell[data-agent-sliding]'));
  const width = selector => page.locator(selector).evaluate(node => Math.round(node.getBoundingClientRect().width));
  await right.press('Home');
  const payee = first.locator('td:nth-child(4) .mono');
  const account = await payee.textContent();
  assert.ok(account.length > 4);
  await left.press('Home');
  // Let the table's ResizeObserver redistribute the previous width before checking cells.
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  const floor = 300;
  assert.equal(await left.getAttribute('aria-valuemin'), '300');
  assert.equal(await width('#left'), floor);
  assert.equal(await width('#agentPreviewDock'), 320);
  assert.ok(await width('#canvasWrap') >= 360);
  assert.equal(await table.locator('th').count(), 7);
  assert.equal((await first.boundingBox()).height, 34);
  assert.ok((await first.locator('.flow-anchor').boundingBox()).height >= 24);
  assert.ok(await table.evaluate(view => view.querySelector('th:nth-child(4)').getBoundingClientRect().right
    <= view.getBoundingClientRect().left + view.clientLeft + view.clientWidth + 1), 'both parties must fit at minimum width');
  assert.ok(await table.evaluate(view => {
    const header = view.querySelector('th:nth-child(4)');
    const cell = header.getBoundingClientRect(), y = cell.top + cell.height / 2;
    const seam = document.getElementById('workspaceSidebarResize');
    const x = document.getElementById('left').getBoundingClientRect().right;
    return seam.offsetWidth >= 10 && document.elementFromPoint(x, y) === seam
      && document.elementFromPoint(cell.right - 2, y) === header.querySelector('.flow-column-resize')
      && view.contains(document.elementFromPoint(view.getBoundingClientRect().right - 2, cell.bottom + 5));
  }), 'the panel splitter cannot take over the last visible column handle or table scrollbar');
  assert.equal(await payee.innerText(), account, 'the visible suffix must not introduce a newline');
  assert.ok(await payee.evaluate(el => {
    const prefix = el.querySelector('.flow-account-prefix');
    const tail = new Range();
    tail.selectNodeContents(el.lastChild);
    return prefix.scrollWidth > prefix.clientWidth && getComputedStyle(prefix).textOverflow === 'ellipsis'
      && tail.toString() === el.textContent.slice(-4)
      && tail.getBoundingClientRect().right <= el.getBoundingClientRect().right + 1;
  }), 'the narrow preview must keep the final four digits in view');
  await payee.hover();
  const full = page.locator('#flowValuePopover pre');
  await full.waitFor();
  assert.equal((await full.textContent()).split('\n').at(-1), account);
  // The new case's conversation can mount after the table. It must not
  // dismiss the account under the pointer or take the divider's focus.
  const composer = page.frameLocator('#agentPreviewDock > iframe:not([hidden])').frameLocator('iframe.harness-live')
    .locator('[data-conversation-variant=main] [data-composer-input][contenteditable=true]').first();
  await composer.waitFor({timeout:60000});
  assert.ok(await left.evaluate(el => el === document.activeElement), 'late Agent focus interrupted the sidebar');
  assert.ok(await full.isVisible(), 'late Agent focus dismissed the full account');
  await page.keyboard.press('Escape');
  await page.locator('#flowValuePopover').waitFor({state:'hidden'});
  const writes = [];
  page.on('request', request => {
    if (new URL(request.url()).pathname.startsWith('/api/track/') && request.method() !== 'GET') writes.push(request.method());
  });
  await page.locator('#fKw').fill('未提交的合成草稿');
  await first.locator('.flow-ck').check();
  await page.locator('#btnBulkTrack').waitFor();
  await page.locator('#bulkTrackBar').evaluate(bar => Promise.all(bar.getAnimations().map(a => a.finished)));
  const reachable = async id => page.locator('#' + id).evaluate(el => {
    const r = el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
  });
  for (const id of ['fFrom','fTo','btnSearch','btnReset','bulkDir','bulkX','btnBulkTrack','btnFlowDisplay',
    'btnClearFlowAnchors','btnFlowOverview','flowHorizontalPosition']) {
    assert.ok(await reachable(id), id + ' must be reachable at 300px');
  }
  async function drag(edge, amount, stage, cancel = false) {
    const box = await edge.boundingBox();
    const x = Math.round(box.x + box.width / 2), y = Math.round(box.y + box.height * .35);
    await page.mouse.move(x,y); await page.mouse.down();
    try {
      await page.mouse.move(x + amount, y, { steps: 8 });
      await page.waitForFunction(([id, stage]) => document.getElementById(id).dataset.fold === stage,
        [await edge.getAttribute('id'), stage]);
      assert.equal(await width(edge === left ? '#left' : '#agentPreviewDock'), edge === left ? floor : 320);
      const labels = await edge.evaluate(el => [el.title, getComputedStyle(el, '::before').content,
        getComputedStyle(el, '::after').content]);
      assert.deepEqual(labels, edge === left ? ['', 'none', '""'] : ['', '""', 'none'],
        'the divider must not display text over the graph');
      if (cancel) await page.keyboard.press('Escape');
    } finally { await page.mouse.up(); }
    await settle();
  }
  for (const motion of ['no-preference', 'reduce']) {
    await page.emulateMedia({ reducedMotion: motion });
    for (const [edge, sign, panel, restore] of [[left, -1, '#left', '#btnSidebarToggle'],
      [right, 1, '#agentPreviewDock', '#agentPreviewReopen']]) {
      await drag(edge, sign * 55, 'pull');
      assert.ok(await width(panel));
      await edge.press(edge === left ? 'ArrowRight' : 'ArrowLeft');
      const preferred = await width(panel), extra = edge === left ? 20 : 16;
      assert.equal(preferred, (edge === left ? floor : 320) + extra);
      await drag(edge, sign * (56 + extra), 'ready', true);
      assert.equal(await width(panel), preferred);
      await drag(edge, sign * (56 + extra), 'ready');
      assert.equal(await width(panel), 0);
      await page.locator(restore).click(); await settle();
      assert.equal(await width(panel), preferred);
      await edge.press('Home');
    }
  }
  await page.locator('#btnWorkspaceView').click();
  await page.locator('#workspaceViewSplit').click();
  await page.locator('#tab-batches-button').click();
  await page.locator('#tab-batches-button').press('ArrowLeft');
  await page.locator('#btnQueryToggle').click();
  const filter = await page.locator('#queryFields').boundingBox(), result = await table.boundingBox();
  assert.ok(filter.width > 0 && filter.x + filter.width <= result.x + 1, 'filters may not overlap split results');
  for (const id of ['fFrom','fTo','btnSearch','btnReset','btnBulkTrack','btnFlowOverview','flowHorizontalPosition']) {
    assert.ok(await reachable(id), id + ' must be reachable in the bottom pane');
  }
  assert.equal(await page.locator('#fKw').inputValue(), '未提交的合成草稿');
  assert.equal(await first.locator('.flow-ck').isChecked(), true);
  await composer.click();
  assert.ok(await composer.evaluate(el => el === document.activeElement), 'an explicit click must focus the Agent');
  assert.deepEqual(writes, []);
  // Switch again without focusing anything in the left pane. A hover alone
  // should keep the complete account visible while the new composer mounts.
  await page.locator('#btnWorkspaceView').click();
  await page.locator('#workspaceViewStandard').click();
  const cases = page.locator('#caseSelect');
  await cases.selectOption({label: '合成演示 · 同账号隔离对照'});
  await cases.focus();
  await page.waitForFunction(() => {
    const current = document.querySelector('#agentPreviewDock > iframe:not([hidden])');
    return current?.dataset.caseId === document.getElementById('caseSelect').value
      && document.querySelector('#flowTbody tr[data-id]') && !document.getElementById('fKw').value;
  });
  await payee.hover();
  await full.waitFor();
  await composer.waitFor({timeout:60000});
  assert.ok(await cases.evaluate(el => document.activeElement === el));
  assert.ok(await full.isVisible());
  assert.equal((await full.textContent()).split('\n').at(-1), await payee.textContent());
  assert.equal(await width('#left'), floor);
  assert.deepEqual(writes, []);
  console.log('Canvas panes passed: floor, drag cancellation, fold, restoration, reduced motion, split, anchors and draft');
  await checkWorkspacePages(page, app);
  await checkFloatingAgent(page);
  assert.deepEqual(writes, []);
} finally {
  if (app) await app.close();
  await rm(gate, { recursive: true, force: true });
}

// Continue in the same temporary case and desktop. These checks deliberately
// use the public controls shared by the canvas, both React surfaces and analysis.
async function checkWorkspacePages(page, app) {
  const go = async name => {
    const link = page.locator('#appRail [data-nav-page="' + name + '"]');
    await link.click();
    assert.equal(await link.getAttribute('aria-current'), 'page');
  };
  const host = await app.browserWindow(page);
  await host.evaluate(window => window.setSize(1280, 720));
  await page.locator('#caseSelect').selectOption({label:'合成演示 · 流水核对'});
  await page.locator('#flowTbody tr[data-id]').first().waitFor();
  assert.equal(await page.locator('#fKw').inputValue(), '未提交的合成草稿');
  assert.equal(await page.locator('#queryState').textContent(), '待查询');
  await page.waitForFunction(() => {
    const active = document.querySelector('#agentPreviewDock > iframe:not([hidden])');
    return active?.dataset.caseId === document.getElementById('caseSelect').value && !window.FundsRibbon.getState().busy;
  });
  await page.locator('#agentPreviewSplitter').press('End');
  await page.waitForFunction(() => {
    const divider = document.getElementById('agentPreviewSplitter');
    return divider.getAttribute('aria-valuenow') === divider.getAttribute('aria-valuemax')
      && document.getElementById('editorToolbar').clientWidth === document.getElementById('graphPage').clientWidth;
  });
  const settled = () => page.waitForFunction(() =>
    !document.querySelector('#workspace.sidebar-transitioning, #appShell[data-agent-sliding]') &&
    !document.getElementById('editorToolbar').getAnimations({subtree:true}).some(animation => animation.playState === 'running'));
  await settled();
  const bar = page.locator('#editorToolbar');
  const width = await bar.evaluate(el => el.clientWidth);
  assert.ok(width >= 640 && width <= 710, 'test needs a narrow live slot beside the Agent, got ' + width);
  assert.deepEqual(await bar.locator('.ribbon-quick button').evaluateAll(buttons => buttons.map(b => b.id)),
    ['btnCanvasSave','btnUndo','btnRedo']);
  const selectTab = async tab => {
    await page.locator('#ribbonTab-' + tab).click();
    await page.locator('#ribbonPanel-' + tab).waitFor();
    await settled();
  };
  const fit = async row => assert.ok(await row.evaluate(node => {
    const bounds = node.getBoundingClientRect();
    return node.scrollWidth <= node.clientWidth + 1 && [...node.querySelectorAll('button,input,select')].filter(el => el.offsetWidth)
      .every(el => {
        const r = el.getBoundingClientRect();
        return r.left >= bounds.left - 1 && r.right <= bounds.right + 1 && r.bottom <= bounds.bottom + 1;
      });
  }), 'the complete command row must fit next to the Agent');
  for (const tab of ['common','trace','style','view']) {
    await selectTab(tab);
    await fit(page.locator('#ribbonPanel-' + tab));
  }
  await bar.locator('.ribbon-collapse-button').click(); await settled();
  await fit(page.locator('#ribbonCompact'));
  await page.locator('#btnRibbonMore').press('Enter');
  await page.locator('#ribbonMore').waitFor(); await page.keyboard.press('Escape');
  assert.ok(await page.locator('#btnRibbonMore').evaluate(node => node === document.activeElement));
  await selectTab('common');
  await page.locator('#btnGroupActions').press('ArrowDown');
  const unavailable = page.locator('#groupActions [data-ribbon-command=createGroup]');
  await unavailable.waitFor();
  assert.equal(await unavailable.getAttribute('aria-disabled'), 'true');
  await page.locator('#ribbonHint:popover-open').waitFor();
  assert.match(await page.locator('#ribbonHint').innerText(), /选择.*账户/);
  await page.keyboard.press('Enter');
  assert.ok(await unavailable.isVisible(), 'an unavailable menu item may explain itself but must not execute');
  await page.keyboard.press('Escape');
  assert.ok(await page.locator('#btnGroupActions').evaluate(node => node === document.activeElement));
  await page.locator('#btnSelectionActions').press('ArrowDown');
  await page.keyboard.press('Enter');
  await page.waitForFunction(() => document.getElementById('ribbonSelectionStatus').textContent.includes('已选'));
  assert.ok(await page.locator('#btnSelectionActions').evaluate(node => node === document.activeElement));
  await page.locator('#btnSelectionActions').click();
  await page.locator('#selectionActions [data-ribbon-command=clearSelection]').click();
  await page.waitForFunction(() => !document.getElementById('ribbonSelectionStatus').textContent);
  await page.locator('#btnCanvasActions').click();
  assert.ok(await page.locator('#canvasActions #btnClearGraph').isVisible());
  await page.keyboard.press('Escape');

  await go('cases');
  const cases = page.frameLocator('#casesFrame');
  const table = cases.locator('.transactions .table-scroll');
  await table.locator('.ledger-amount').first().waitFor();
  const verifyMoney = async () => table.evaluate(view => {
    const cell = [...view.querySelectorAll('.ledger-amount')].reduce((a,b) => a.innerText.length > b.innerText.length ? a : b);
    const row = cell.closest('tr'), action = row.lastElementChild, range = new Range();
    range.selectNodeContents(cell);
    const initial = range.getBoundingClientRect().left;
    view.scrollTop = row.offsetTop - 110;
    const max = Math.ceil(view.scrollWidth - view.clientWidth);
    for (let offset = 0; offset <= max; offset++) {
      view.scrollLeft = offset;
      const amount = range.getBoundingClientRect(), y = amount.top + amount.height / 2;
      const edge = action.getBoundingClientRect().left;
      if (Math.abs(amount.left - initial) > 1 || amount.left < view.getBoundingClientRect().left || amount.right > edge
        || cell.nextElementSibling.getBoundingClientRect().right > edge
        || ![amount.left + 2, amount.right - 2].every(x => cell.contains(document.elementFromPoint(x,y)))) {
        throw Error('the verification control cut through a financial value at offset ' + offset);
      }
    }
    view.scrollTop = view.scrollLeft = 0;
    return { max, text: cell.innerText };
  });
  const compact = await verifyMoney();
  assert.match(compact.text,/9,999,999,999,999,999\.99/);
  await cases.getByRole('button', {name:'显示流水号和摘要'}).click();
  const full = await verifyMoney();
  assert.equal(full.text,compact.text); assert.ok(full.max > 0);
  const check = table.locator('.row-action').first();
  await check.click();
  await cases.getByRole('dialog',{name:'流水核对'}).waitFor();
  await cases.getByRole('button',{name:'核对完成'}).click();
  await cases.getByRole('button',{name:'导入记录',exact:true}).click();
  await cases.getByRole('dialog',{name:'导入记录'}).waitFor();
  await cases.getByRole('button',{name:'返回流水核对'}).click();
  const keyword = cases.getByLabel('摘要或流水号');
  await keyword.fill('SYN-unsubmitted');

  await go('accounts');
  const account = cases.locator('.aw-account-select').nth(18);
  await account.click();
  const back = cases.getByRole('button',{name:'返回账户列表'});
  await back.waitFor();
  const profile = cases.getByRole('complementary',{name:'账户资料'});
  await profile.getByLabel('身份证号').waitFor();
  assert.equal(await profile.locator('.aw-profile-account > span').innerText(), await account.locator('xpath=ancestor::td/following-sibling::td[1]').textContent());
  await page.keyboard.press('Escape');
  await account.waitFor();
  assert.ok(await account.evaluate(row => row === document.activeElement && row.getBoundingClientRect().top >=
    row.closest('table').querySelector('thead th').getBoundingClientRect().bottom - 1));
  await go('cases'); await keyword.waitFor();
  assert.equal(await keyword.inputValue(),'SYN-unsubmitted');
  await cases.getByRole('button',{name:'进入画图'}).click();
  await bar.waitFor(); await selectTab('trace');
  await page.locator('#btnCaseAlgorithms').click();
  const menu = page.locator('#caseAlgorithms');
  assert.ok(await menu.evaluate(el => el.getBoundingClientRect().right <= document.getElementById('editorToolbar').getBoundingClientRect().right));
  await menu.locator('[data-analysis-algorithm=paths]').click();
  const analysis = page.frameLocator('#analysisFrame');
  await analysis.locator('#pathParams:not([hidden])').waitFor();
  await analysis.locator('#btnAnalysisConfig').click();
  await analysis.locator('#btnRun').click();
  await analysis.locator('#pSrc[aria-invalid=true]').waitFor();
  assert.ok(await analysis.locator('#pSrc').evaluate(input => document.activeElement === input));
  await analysis.locator('.alg[value=paths]').uncheck();
  await analysis.locator('.alg[value=outliers]').check();
  await analysis.locator('#btnRun').click();
  await analysis.locator('#runStatus[data-state=done]').waitFor();
  assert.equal(await analysis.locator('#btnAnalysisConfig').getAttribute('aria-expanded'),'false');
  assert.ok(await analysis.locator('#results').isVisible());
  await analysis.locator('#btnReport').click();
  await analysis.locator('#confirmCancel').click();
  assert.ok(await analysis.locator('#btnReport').evaluate(button => document.activeElement === button));
  await analysis.locator('#backToGraph').click(); await bar.waitFor();
  console.log('Workspace pages passed: ' + width + 'px, five ribbon modes, menus, ' + (full.max+1)
    + ' scroll positions, case/ledger, account handoff, analysis and cancellation');
}

// Below the docked width the Agent floats over the workspace (#290). Folding it with its own
// entry uncovers every canvas toolbar command, and the edge tab brings it back.
async function checkFloatingAgent(page) {
  // The window's minimum size follows the screen; emulate the installed check's 1024px page instead.
  await page.setViewportSize({width: 1024, height: 676});
  const settled = () => page.waitForFunction(() => !document.getElementById('appShell').hasAttribute('data-agent-sliding')
    && !document.getElementById('editorToolbar').getAnimations({subtree:true}).some(a => a.playState === 'running'));
  // Narrowed to where it cannot dock, the product folds it behind its edge tab; the user opens it floating.
  await page.waitForFunction(() => document.getElementById('appShell').hasAttribute('data-agent-overlay')
    && document.getElementById('agentPreviewDock').hidden);
  await settled();
  await page.locator('#agentPreviewReopen').click();
  await page.waitForFunction(() => !document.getElementById('agentPreviewDock').hidden); await settled();
  const reachable = () => page.evaluate(() => [...document.querySelectorAll('#editorToolbar button')]
    .filter(button => button.offsetWidth).every(button => {
      const r = button.getBoundingClientRect(), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      return !!hit && (hit === button || button.contains(hit));
    }));
  // With motion, as an ordinary user, through the panel's own 收起 Agent button.
  await page.emulateMedia({reducedMotion: 'no-preference'});
  await page.frameLocator('#agentPreviewDock > iframe:not([hidden])').locator('#fold').click();
  await page.waitForFunction(() => document.getElementById('agentPreviewDock').hidden); await settled();
  for (const tab of ['common', 'trace', 'style', 'view']) {
    await page.locator('#ribbonTab-' + tab).click(); await settled();
    assert.ok(await reachable(), 'with the Agent folded the ' + tab + ' toolbar is reachable');
  }
  await page.locator('[data-ribbon-collapse="true"]').click(); await settled();
  assert.ok(await reachable(), 'with the Agent folded the compact toolbar is reachable');
  await page.locator('#editorToolbar .ribbon-tabbar [data-ribbon-collapse="false"]').click(); await settled();
  await page.locator('#agentPreviewReopen').click();
  await page.waitForFunction(() => !document.getElementById('agentPreviewDock').hidden
    && document.getElementById('appShell').hasAttribute('data-agent-overlay'));
  console.log('Floating Agent passed: 1024px page, folded by the product and opened floating, folded with its entry, toolbar reachable in every mode, reopened from its edge tab');
}
