'use strict';
// CI-only installed EXE smoke. Never import Main, inspect request headers, or log CDP payloads.
// Usage: node installed-app-smoke.cjs <absolute-install-root> --report <absolute-json> [--screenshot <absolute-png>] [--startup-close | --fresh-startup | --upgrade-startup | --presentation-baseline <absolute-config>]
const assert = require('node:assert/strict');
const { spawn, execFile } = require('node:child_process');
const { promisify } = require('node:util');
const fs = require('node:fs/promises');
const net = require('node:net');
const path = require('node:path');
const os = require('node:os');
const { performance } = require('node:perf_hooks');
const { pathToFileURL } = require('node:url');
const { startupTarget, createInstalledStartupProbe, assertNativeClientGeometry, assertNativeWindowBounds,
  assertNativeMaximizedWindowBounds, assertNativeCaptionState, assertSavedPresentationWindow, expectedStartupBounds } = require('./installed-startup-journey.cjs');
const { readWindowState } = require('../preferences.cjs');
const { seedsModelPreference, disableModelDownload } = require('./installed-model-preference.cjs');
const { HEIGHT: CAPTION_HEIGHT, titlebarTarget, createInstalledTitlebarProbe, runInstalledTitlebarJourney, safeTitlebarFailure,
  safeProtocolMethod, protocolError, safeInstalledFailure, createMainErrorMarkerProbe } = require('./installed-titlebar-journey.cjs');
const { runInstalledGraphJourney, safeJourneyFailure } = require('./installed-graph-journey.cjs');
const { workbenchCheckpoint } = require('./upgrade-data-smoke.cjs');
const { createUpdateFixture, runInstalledUpdateJourney } = require('./installed-update-journey.cjs');
const { runInstalledProductionUpdateJourney } = require('./installed-production-update-journey.cjs');
const { runInstalledPresentationBaseline, resizePresentationWindow } = require('./installed-presentation-baseline.cjs');
const { FAILURE_CODES } = require('../updates.cjs');

const SENTINEL = 'FundsTrace synthetic installer lifecycle v1\n';
const SEED_CASE = 'SYN prior installer lifecycle case';
const CREATED_CASE = 'SYN current installer lifecycle case';
const COMPATIBILITY_CASES = ['SYN prior compatibility populated case', 'SYN prior compatibility isolated case',
  'SYN prior compatibility populated case(导入1)', 'SYN prior compatibility populated case(导入2)'];
const VIEWPORTS = [[960, 500], [960, 640], [1280, 640]], DEVICE_SCALES = [1, 1.5, 2];
const report = { schemaVersion: 1, status: 'running', checks: {}, timings: {}, failedCheck: null,
  limits: { windowsServerAutomationOnly: true, windows10And11Interactive: false,
    dpi: false, importRecovery: false, screenshotIsRendererSurface: true,
    nativeGraphExportSaveDialog: false, taskbarAppearance: false,
    simulatedCssViewportOnly: true, actualSystemDpiValidated: false,
    offlineEnforcement: 'not-measured-by-this-helper; see standard-user compatibility report',
    simulatedCssViewports: VIEWPORTS, simulatedDeviceScaleFactors: DEVICE_SCALES } };
const timings = report.timings, owned = [];
let stage = 'ciSyntheticUser', reportPath, reportOwned = false, cdp, page, analysisPage, titlebarPage, analysisTitlebarPage,
  titlebarProbe, updateFixture, productionUpdate = false, presentationPreferences;
let releaseStartupInspection = async () => {};
let workspaceGraphObservationKey=null;
// #290: below its docked width the Agent floats over the workspace by design. Checks of what lies under it
// fold it first with the product's own entry, and reopen it once it can dock again or before closing.
let agentFoldedByCheck=false;
async function settleAgent(target=page) {
  // A window without the Agent workbench has nothing to settle; one whose dock is still loading is waited for.
  // Only the workbench shell mounts the dock; the separate analysis window has the same preload but no shell.
  const read=`(() => { const shell=document.getElementById('appShell'),dock=document.getElementById('agentPreviewDock');
    if(!shell)return null;
    if(!dock||!window.FundsAgentPanel)return window.FundsAgentWorkbench?'loading':null;
    return {overlay:shell.hasAttribute('data-agent-overlay'),hidden:dock.hidden,sliding:shell.hasAttribute('data-agent-sliding')}; })()`;
  let state=await evaluate(read,target);
  if(state==='loading')state=await until(async()=>{const now=await evaluate(read,target);return now!=='loading'&&now;},15000);
  if(!state)return;
  // The page is the truth: an open Agent (after a reload too) is no longer folded by a check.
  if(!state.hidden)agentFoldedByCheck=false;
  const fold=state.overlay&&!state.hidden, reopen=!state.overlay&&state.hidden&&agentFoldedByCheck;
  const hidden=fold||state.hidden&&!reopen;
  // toggle() is a no-op until the panel is bound; its result shows synchronously on the dock.
  if(fold||reopen)await until(async()=>{
    await evaluate(`window.FundsAgentPanel.toggle()`,target);
    return (await evaluate(read,target)).hidden===hidden||(await new Promise(resolve=>setTimeout(resolve,300,false)));
  },10000);
  agentFoldedByCheck=fold||agentFoldedByCheck&&!reopen;
  await until(async()=>{const now=await evaluate(read,target);return !now.sliding&&now.hidden===hidden;},10000);
}

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
async function bounded(promise, ms) {
  let timer;
  try { return await Promise.race([promise, new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error('TIMEOUT')), ms);
  })]); } finally { clearTimeout(timer); }
}
async function until(check, ms) {
  const deadline = performance.now() + ms;
  do { const result = await check(); if (result) return result; await delay(100); }
  while (performance.now() < deadline);
  throw new Error('TIMEOUT');
}
async function check(name, action) {
  stage = name;
  const start = performance.now();
  const result = await action();
  timings[name] = Math.round(performance.now() - start);
  report.checks[name] = true;
  return result;
}
async function windowIcons(installRoot, processId, minimumWindows, taskbarScreenshot) {
  let stdout;
  try {
    ({ stdout } = await promisify(execFile)('pwsh.exe', ['-NoLogo', '-NoProfile', '-NonInteractive', '-File',
      path.resolve(__dirname, '../../scripts/test-windows-brand-icon.ps1'),
      '-InstallRoot', installRoot, '-ExpectedIco', path.resolve(__dirname, '../assets/icon.ico'),
      '-ProcessId', String(processId), ...(taskbarScreenshot ? ['-TaskbarScreenshot', taskbarScreenshot] : [])],
    { timeout: 60000, maxBuffer: 256 * 1024 }));
  } catch (error) {
    // Retain only fixed native stages and icon fingerprints. Compiler/COM
    // messages and process arguments may contain local paths or headers.
    try {
      const raw = String(error.stdout || '');
      if (raw.length > 32768) throw new Error('DIAGNOSTIC_TOO_LARGE');
      const failed = JSON.parse(raw.replace(/^\uFEFF/, ''));
      if (failed.schemaVersion === 1 && failed.status === 'failed') {
        const sources = ['WM_GETICON-small2', 'WM_GETICON-big', 'WM_GETICON-small', 'class-small', 'class-big'];
        report.nativeWindowIconFailure = {
          failedCheck: ['ciPlatform', 'inputBinding', 'nativeIconReader', 'installedProcessBinding', 'visibleWindowIcons'].includes(failed.failedCheck) ? failed.failedCheck : null,
          visibleWindowCount: Number.isInteger(failed.visibleWindowCount) && failed.visibleWindowCount >= 0 && failed.visibleWindowCount <= 64 ? failed.visibleWindowCount : null,
          iconComparisons: Array.isArray(failed.iconComparisons) ? failed.iconComparisons.slice(0, 8).filter(icon =>
            sources.includes(icon?.Source) && typeof icon.Matched === 'boolean'
            && Number.isInteger(icon.Width) && icon.Width > 0 && icon.Width <= 1024
            && Number.isInteger(icon.Height) && icon.Height > 0 && icon.Height <= 1024
            && typeof icon.ActualSha256 === 'string' && typeof icon.ExpectedSha256 === 'string'
            && /^[a-f0-9]{64}$/.test(icon.ActualSha256) && /^[a-f0-9]{64}$/.test(icon.ExpectedSha256)
          ).map(({ Source, Width, Height, Matched, ActualSha256, ExpectedSha256 }) =>
            ({ Source, Width, Height, Matched, ActualSha256, ExpectedSha256 })) : [],
        };
      }
    } catch {}
    throw new Error('NATIVE_WINDOW_ICON_CHECK_FAILED');
  }
  const result = JSON.parse(stdout.replace(/^\uFEFF/, ''));
  assert.equal(result.status, 'passed');
  assert.ok(result.visibleWindowCount >= minimumWindows);
  return result;
}
// The helper's own code and caption step, and both window readings of a geometry mismatch:
// fixed names and integers only, so a failure says what moved without carrying any other text.
const NATIVE_DETAIL_CODES=['TWO_OWNED_WINDOWS_REQUIRED','UNIQUE_WINDOW_REQUIRED','WINDOW_ENUMERATION_FAILED','WINDOW_BINDING_FAILED',
  'WINDOW_BINDING_CHANGED','OWNED_FOREGROUND_REQUIRED','NATIVE_CAPTION_BUTTON_HIT_MISSING','CAPTION_INPUT_HIT_MISMATCH',
  'CAPTION_HIT_UNAVAILABLE','CAPTION_POINT_UNAVAILABLE','CAPTION_DRAG_PREVIEW_HIT_MISMATCH','CAPTION_EXPECTED_NORMAL_WINDOW',
  'CAPTION_UNEXPECTED_WINDOW_STATE','WINDOW_STATE_CHANGED','CAPTION_DRAG_RESIZED_WINDOW','CAPTION_RESTORE_BOUNDS_FAILED',
  'CAPTION_STATE_TIMEOUT','PROCESS_BINDING_FAILED','PATH_BINDING_FAILED','BOUNDS_UNAVAILABLE','BOUNDS_CHANGED',
  'MIN_TRACK_UNAVAILABLE','FRAME_INSETS_UNAVAILABLE','WORK_AREA_UNAVAILABLE','DPI_UNAVAILABLE','DPI_CONTEXT_UNAVAILABLE',
  'INPUT_POINT_UNAVAILABLE','INPUT_DESKTOP_UNAVAILABLE','INPUT_FOREGROUND_UNAVAILABLE','INPUT_KEYS_ALREADY_PRESSED',
  'INPUT_INJECTION_FAILED','INPUT_CURSOR_UNAVAILABLE','other'];
const NATIVE_DETAIL_STEPS=['','before','closeButton','moved','minimizeButton','maximizeButton','restoreButton','after'];
function nativeFailureDetail(value) {
  if(!value||typeof value!=='object')return null;
  const rect=item=>item&&['x','y','width','height'].every(key=>Number.isSafeInteger(item[key]))
    ?{x:item.x,y:item.y,width:item.width,height:item.height}:null;
  const reading=item=>item&&typeof item==='object'
    ?{window:rect(item.window),client:rect(item.client),dpi:Number.isSafeInteger(item.dpi)?item.dpi:null}:null;
  const detail={code:NATIVE_DETAIL_CODES.includes(value.code)?value.code:'other',
    step:NATIVE_DETAIL_STEPS.includes(value.step)?value.step:'unknown'};
  if(value.first||value.final){detail.first=reading(value.first);detail.final=reading(value.final);}
  return detail;
}
// The visible windows the process owned when one was required: count, fixed kind, rectangle, foreground.
const OWNED_WINDOW_KINDS=['chromium-window','tooltip','menu','dialog','other','unknown'];
function nativeOwnedWindows(value) {
  if(!value||typeof value!=='object'||!Number.isSafeInteger(value.count))return null;
  const rect=item=>item&&['x','y','width','height'].every(key=>Number.isSafeInteger(item[key]))
    ?{x:item.x,y:item.y,width:item.width,height:item.height}:null;
  return {code:NATIVE_DETAIL_CODES.includes(value.code)?value.code:'other',count:value.count,
    windows:(Array.isArray(value.windows)?value.windows:[]).slice(0,8).map(item=>({
      kind:OWNED_WINDOW_KINDS.includes(item?.kind)?item.kind:'other',bounds:rect(item?.bounds),foreground:item?.foreground===true}))};
}
async function nativeStartupWindow(installRoot, processId, { action = 'Inspect', widthDip, heightDip, screenshotPath, dragXDip, menuXDip } = {}) {
  const args = ['-NoLogo', '-NoProfile', '-NonInteractive', '-File',
    path.resolve(__dirname, '../../scripts/test-windows-startup-window.ps1'),
    '-InstallRoot', installRoot, '-ProcessId', String(processId), '-Action', action];
  if (widthDip !== undefined) args.push('-WidthDip', String(widthDip), '-HeightDip', String(heightDip));
  if (screenshotPath) args.push('-ScreenshotPath', screenshotPath);
  if (dragXDip !== undefined) args.push('-DragXDip', String(dragXDip), '-MenuXDip', String(menuXDip));
  let stdout;
  try { ({ stdout } = await promisify(execFile)('pwsh.exe', args, { timeout:20000, maxBuffer:128 * 1024, windowsHide:true })); }
  catch (error) {
    if (![1, 2].includes(error.code) || typeof error.stdout !== 'string') throw new Error('STARTUP_NATIVE_WINDOW_FAILED');
    stdout = error.stdout;
  }
  let result;
  try { result = JSON.parse(String(stdout).replace(/^\uFEFF/, '')); }
  catch { throw new Error('STARTUP_NATIVE_REPORT_INVALID'); }
  assert.equal(result.schemaVersion, 1);
  if (result.status === 'failed') {
    const stages = ['ciPlatform','syntheticUserBinding','inputBinding','nativeWindowReader','installedProcessBinding',
      'physicalDpiContext','uniqueVisibleWindow','nativeWindowInspect','nativeWindowResize','screenshotOutputBinding','nativeWindowCapture','nativeCaptionInteraction'];
    const actions=['Inspect','Resize','UserResize','Capture','CaptionProbe','CaptionMaximize','CaptionRestore','CaptionClose','CaptionCloseForeground','ZoomIn','ZoomReset'];
    const codes=['OWNED_WINDOW_COUNT','FOREGROUND_BINDING','HTCLOSE','STATE_TIMEOUT','PROCESS_BINDING','NATIVE_GEOMETRY','CAPTION_POINT',
      'CAPTION_HIT','CAPTION_STATE','CAPTION_GEOMETRY','NATIVE_CLOSE_FAILED','NATIVE_CAPTION_FAILED'];
    report.startupNativeFailure = { action:actions.includes(action) ? action : 'unknown',
      failedCheck:stages.includes(result.failedCheck) ? result.failedCheck : 'unknown', processBound:result.processBound === true,
      failureCode:codes.includes(result.failureCode) ? result.failureCode : action==='CaptionCloseForeground' ? 'NATIVE_CLOSE_FAILED' : 'NATIVE_WINDOW_FAILED' };
    const detail = nativeFailureDetail(result.failureDetail);
    if (detail) report.startupNativeFailure.detail = detail;
    const owned = nativeOwnedWindows(result.ownedWindows);
    if (owned) report.startupNativeFailure.ownedWindows = owned;
  }
  assert.equal(result.processBound, true);
  assert.ok(result.status === 'passed' || ['Capture','CaptionProbe','CaptionClose','CaptionCloseForeground','ZoomIn','ZoomReset'].includes(action) && result.status === 'unavailable');
  return result;
}
async function nativeStartupBounds(config, primary, target) {
  const observe = options => nativeStartupWindow(config.installRoot, primary.child.pid, options);
  const result = report.startup.nativeWindows = { step:'initialInspect', actualSystemDpiValidated:false,
    scope:'actual-installed-HWND-on-Windows-Server; no-system-display-setting-changes' };
  const initial = await observe({});
  result.initial = initial;
  const scale = initial.scaleFactor;
  const { source, maximized = false, x, y, ...expected } = expectedStartupBounds(initial, presentationPreferences?.saved?.fund_window_state);
  const min = { width:expected.minWidth, height:expected.minHeight };
  result.expectedInitialSource=source;
  result.expectedInitialDip=expected;
  result.expectedInitialMaximized=maximized;
  if (maximized) assertNativeMaximizedWindowBounds(initial);
  else {
    assert.equal(initial.maximized,false,'STARTUP_NATIVE_UNEXPECTED_MAXIMIZED');
    assert.equal(initial.minimized,false,'STARTUP_NATIVE_UNEXPECTED_MINIMIZED');
    assertNativeWindowBounds(initial,result.expectedInitialDip);
  }
  const client = async native => {
    await evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))', target);
    const value = await evaluate(`({width:innerWidth,height:innerHeight,dpr:devicePixelRatio,
      outerWidth,outerHeight,screenX,screenY,
      scale:Number(getComputedStyle(document.querySelector('#startup-surface')).getPropertyValue('--brand-scale'))})`, target);
    (result.clientMeasurements ||= []).push(value);
    result.clientChromeInsetDip = assertNativeClientGeometry(native, value, result.clientChromeInsetDip);
    return value;
  };
  result.step = 'defaultCapture';
  if (config.screenshot) result.initialCapture = await observe({ action:'Capture', screenshotPath:`${config.screenshot.slice(0, -4)}.startup-native-default.png` });
  result.step = 'initialClient';
  result.initialClient = await client(initial);
  let normal = initial;
  if (maximized) {
    result.step = 'restoreSavedNormal';
    normal = result.normalRestored = await observe({action:'CaptionRestore'});
    assertNativeCaptionState(normal,false);
    assertNativeWindowBounds(normal,{...expected,x,y});
    result.normalRestoredClient = await client(normal);
  }
  result.step = 'minimumResize';
  const minimum = await observe({ action:'Resize', widthDip:Math.round(min.width), heightDip:Math.round(min.height) });
  result.minimum = minimum;
  assertNativeWindowBounds(minimum,{...min,minWidth:min.width,minHeight:min.height});
  result.minimumClient = await client(minimum);
  result.step = 'minimumCapture';
  if (config.screenshot) result.minimumCapture = await observe({ action:'Capture', screenshotPath:`${config.screenshot.slice(0, -4)}.startup-native-minimum.png` });
  result.step = 'restoreDefault';
  result.restored = await observe({ action:'Resize', widthDip:Math.round(normal.electronWindow.width / scale), heightDip:Math.round(normal.electronWindow.height / scale) });
  assertNativeWindowBounds(result.restored,result.expectedInitialDip);
  await client(result.restored);
  result.step = 'completed';
  return result;
}
function readWorkspaceTools(target) {
  const rect=node=>{if(!node)return null;const r=node.getBoundingClientRect();return {
    left:r.left,top:r.top,right:r.right,bottom:r.bottom,width:r.width,height:r.height};};
  const visible=node=>!!node&&node.getClientRects().length>0&&getComputedStyle(node).visibility!=='hidden';
  const toolbar=document.querySelector('#editorToolbar'),slot=toolbar?.parentElement;
  const header=document.querySelector('#editorToolbar .ribbon-tabbar'),tabs=header?.querySelector('#ribbonTabs');
  const panels=[...document.querySelectorAll('#editorToolbar .ribbon-panel:not([hidden])')].filter(visible);
  const compact=document.querySelector('#ribbonCompact'),compactVisible=visible(compact);
  const bars=[header,...panels,...(compactVisible?[compact]:[])].filter(visible);
  const layout=toolbar?.getAttribute('data-ribbon-layout');
  const slotRect=rect(slot),toolbarRect=rect(toolbar),viewport={left:0,top:0,right:innerWidth,bottom:innerHeight};
  const clipped=(node,bar)=>{
    const r=rect(node),bounds=[viewport,slotRect,toolbarRect,rect(bar)].filter(Boolean);
    for(let parent=node.parentElement;parent&&parent!==slot;parent=parent.parentElement) {
      const style=getComputedStyle(parent),p=rect(parent);
      const nativeHorizontal=/^(auto|scroll)$/.test(style.overflowX);
      const clientBottom=nativeHorizontal&&Number.isFinite(parent.clientHeight)
        ?Math.min(p.bottom,p.top+(parent.clientTop||0)+parent.clientHeight):p.bottom;
      bounds.push({left:/^(hidden|clip|auto|scroll)$/.test(style.overflowX)?p.left:-Infinity,
        right:/^(hidden|clip|auto|scroll)$/.test(style.overflowX)?p.right:Infinity,
        top:/^(hidden|clip|auto|scroll)$/.test(style.overflowY)||nativeHorizontal?p.top:-Infinity,
        bottom:/^(hidden|clip|auto|scroll)$/.test(style.overflowY)||nativeHorizontal?clientBottom:Infinity});
    }
    return {x:bounds.some(b=>r.left<b.left-1||r.right>b.right+1),
      y:bounds.some(b=>r.top<b.top-1||r.bottom>b.bottom+1)};
  };
  const controls=bar=>[...bar.querySelectorAll('button,input,select,a')].filter(visible);
  const nativeScroll=node=>node&&/^(auto|scroll)$/.test(getComputedStyle(node).overflowX)&&node.scrollWidth>node.clientWidth+1;
  // Only command rows and compact-layout tablists may defer horizontal clipping to an actual scroll probe.
  const scrollCandidates=[];let clippedControls=0,permanentClippedControls=0,targetClipped=null;
  bars.forEach((bar,barIndex)=>controls(bar).forEach((node,index)=>{
    const clip=clipped(node,bar),isClipped=clip.x||clip.y;
    if(target?.bar===barIndex&&target.index===index)targetClipped=isClipped;
    if(!isClipped)return;
    clippedControls++;
    const scroller=bar===header?(['narrow','stacked'].includes(layout)&&tabs?.contains(node)?tabs:null):bar;
    if(clip.x&&!clip.y&&nativeScroll(scroller))scrollCandidates.push({bar:barIndex,index,scroller:scroller.id});
    else permanentClippedControls++;
  }));
  const action=panels[0]?.querySelector('.ribbon-action'),table=document.querySelector('#flowTableScroll');
  const required=['caseSelect','canvasSel','btnCanvasSave','btnUndo','btnRedo','btnWorkspaceView',
    'ribbonTab-common','ribbonTab-trace','ribbonTab-style','ribbonTab-view'];
  const style=toolbar?getComputedStyle(toolbar):null;
  return {width:innerWidth,height:innerHeight,dpr:devicePixelRatio,slot:slotRect,slotClientWidth:slot?.clientWidth||0,toolbar:toolbarRect,
    layout,scale:style?Number(style.getPropertyValue('--toolbar-fit-scale')):null,
    logicalWidth:toolbar?.clientWidth||0,cssHeight:style?parseFloat(style.height):null,
    collapsed:toolbar?.classList.contains('is-collapsed')===true,compactVisible,panels:panels.map(node=>node.id),
    requiredControlsVisible:required.every(id=>{const node=document.getElementById(id);return visible(node)&&header?.contains(node);})
      &&visible(header?.querySelector('[data-ribbon-command="inspectSelection"]'))&&visible(header?.querySelector('[data-ribbon-collapse]')),
    bars:bars.map(bar=>({id:bar===header?'ribbon-tabbar':bar.id,client:bar.clientWidth,scroll:bar.scrollWidth,
      overflow:getComputedStyle(bar).overflowX,rect:rect(bar)})),
    clippedControls,permanentClippedControls,scrollCandidates,targetClipped,
    canvasDirectControlsHidden:['btnCanvasClone','btnCanvasRemove'].every(id=>!visible(document.getElementById(id))),
    canvasMenuCommandsPresent:['btnCanvasMenuClone','btnCanvasDel'].every(id=>document.querySelector('#canvasActions')?.contains(document.getElementById(id))),
    action:action?{direction:getComputedStyle(action).flexDirection,font:parseFloat(getComputedStyle(action).fontSize),
      icon:parseFloat(getComputedStyle(action.querySelector('.ui-icon')).width)}:null,
    table:table?{columns:document.querySelectorAll('#flowTable thead th').length,overflow:getComputedStyle(table).overflowX,focusable:table.tabIndex===0}:null,
    duplicateScrollControls:[...document.querySelectorAll('.flow-horizontal-scroll')].filter(visible).length};
}
async function verifyWorkspaceToolReachability(read) {
  // Move only native scroll offsets, never invoke commands, and restore the original positions.
  const initial=read(),candidates=initial.scrollCandidates,saved=new Map();
  const result={checked:0,reached:0,restored:false,stable:false};
  if(candidates.length>256)return result;
  const frame=()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
  const visible=node=>!!node&&node.getClientRects().length>0&&getComputedStyle(node).visibility!=='hidden';
  const header=document.querySelector('#editorToolbar .ribbon-tabbar');
  const bars=[header,...[...document.querySelectorAll('#editorToolbar .ribbon-panel:not([hidden])')].filter(visible),
    ...[document.querySelector('#ribbonCompact')].filter(visible)].filter(visible);
  const controls=bar=>[...bar.querySelectorAll('button,input,select,a')].filter(visible);
  const identities=candidates.map(item=>controls(bars[item.bar])[item.index]);
  try {
    for(const [index,item] of candidates.entries()) {
      const scroller=document.getElementById(item.scroller),node=identities[index];
      result.checked++;
      if(!scroller||!node||!scroller.contains(node)||!/^(auto|scroll)$/.test(getComputedStyle(scroller).overflowX))continue;
      if(!saved.has(scroller))saved.set(scroller,scroller.scrollLeft);
      const r=node.getBoundingClientRect(),s=scroller.getBoundingClientRect();
      const delta=r.left<s.left?r.left-s.left:r.right>s.right?r.right-s.right:0;
      scroller.scrollLeft=Math.max(0,Math.min(scroller.scrollWidth-scroller.clientWidth,scroller.scrollLeft+delta));
      await frame();
      if(controls(bars[item.bar])[item.index]===node&&read(item).targetClipped===false)result.reached++;
    }
  } finally {
    for(const [scroller,left] of saved)scroller.scrollLeft=left;
    await frame();
    result.restored=[...saved].every(([scroller,left])=>Math.abs(scroller.scrollLeft-left)<.05);
    result.stable=candidates.every((item,index)=>controls(bars[item.bar])[item.index]===identities[index]);
  }
  return result;
}
function assertWorkspaceTools(value,{tab,collapsed}) {
  assert.ok(value.slot&&value.toolbar&&value.slot.width>0&&value.toolbar.width>0,'WORKSPACE_TOOLBAR_SLOT_MISSING');
  const r=value.toolbar,s=value.slot,narrow=value.slotClientWidth<1200,stacked=value.slotClientWidth<560;
  assert.ok(r.left>=s.left-1&&r.right<=s.right+1&&r.top>=s.top-1&&r.bottom<=s.bottom+1
    &&Math.abs(r.left-s.left)<=1&&Math.abs(r.right-s.right)<=1,'WORKSPACE_TOOLBAR_SLOT_CLIPPED');
  assert.ok(value.scale===1&&value.logicalWidth===value.slotClientWidth&&Math.abs(r.width-value.logicalWidth)<=1&&Math.abs(r.height-value.cssHeight)<=1,'WORKSPACE_TOOLBAR_SCALE');
  assert.equal(value.layout,stacked?'stacked':narrow?'narrow':'wide','WORKSPACE_TOOLBAR_LAYOUT');
  assert.ok(Math.abs(value.cssHeight-(collapsed?(stacked?115:87):(stacked?145:narrow?117:137)))<.05,'WORKSPACE_TOOLBAR_HEIGHT');
  assert.equal(value.collapsed,collapsed);assert.equal(value.compactVisible,collapsed);
  assert.deepEqual(value.panels,collapsed?[]:[`ribbonPanel-${tab}`]);
  assert.deepEqual(value.bars.map(bar=>bar.id),['ribbon-tabbar',collapsed?'ribbonCompact':`ribbonPanel-${tab}`]);
  assert.ok(value.bars.every((bar,index)=>bar.scroll<=bar.client+1||index>0&&/^(auto|scroll)$/.test(bar.overflow)),'WORKSPACE_TOOLBAR_OVERFLOW');
  assert.equal(value.requiredControlsVisible,true,'WORKSPACE_TOOLBAR_CONTROLS_MISSING');
  assert.equal(value.permanentClippedControls,0,'WORKSPACE_TOOLBAR_CLIPPED');
  assert.equal(value.clippedControls,value.scrollCandidates.length,'WORKSPACE_TOOLBAR_CLIPPED');
  if(value.clippedControls)assert.ok(value.reachability?.checked===value.clippedControls
    &&value.reachability.reached===value.clippedControls&&value.reachability.restored&&value.reachability.stable,'WORKSPACE_TOOLBAR_UNREACHABLE');
  if(narrow)assert.equal(value.canvasDirectControlsHidden,true,'WORKSPACE_CANVAS_DIRECT_CONTROLS');
  assert.equal(value.canvasMenuCommandsPresent,true,'WORKSPACE_CANVAS_MENU_COMMANDS');
  if(value.action){assert.equal(value.action.direction,'column');assert.equal(value.action.font,12);assert.ok(Math.abs(value.action.icon-(narrow?22:24))<.05);}
  assert.deepEqual(value.table,{columns:7,overflow:'auto',focusable:true});
  assert.equal(value.duplicateScrollControls,1,'WORKSPACE_TABLE_HORIZONTAL_CONTROL');
}
function installWorkspaceGraphEventObserver(key) {
  let api=null;
  try {
    const host=window,hostDocument=document,origin=location.origin;
    if (typeof key!=='string'||!key||key.length>160||key in host) return false;
    const frame=hostDocument.querySelector('#casesFrame'),child=frame?.contentWindow,childDocument=frame?.contentDocument;
    if (!child||!childDocument||child.document!==childDocument||child.location.origin!==origin) return false;
    const target=[...childDocument.querySelectorAll('.heading-actions button')].find(node=>node.textContent.trim()==='进入画图');
    if (!target) return false;
    let disposed=false,requestId=null;
    const flags={pointerDown:false,pointerUp:false,click:false,trustedClick:null,requestSeen:false,requestBindingCurrent:null,
      resultSeen:false,resultOk:null,resultBindingRejected:null,resultBusyRejected:null,resultOtherRejected:null};
    const current=()=>host.document===hostDocument&&hostDocument.querySelector('#casesFrame')===frame
      &&frame.contentWindow===child&&frame.contentDocument===childDocument&&child.document===childDocument&&child.location.origin===origin;
    const pointer=event=>{
      try {
        if (disposed||!current()||!(event.target===target||target.contains(event.target))) return;
        if (event.type==='pointerdown') flags.pointerDown=true;
        else if (event.type==='pointerup') flags.pointerUp=true;
        else if (event.type==='click') {
          flags.click=true;flags.trustedClick=flags.trustedClick===true||event.isTrusted===true;
        }
      } catch {}
    };
    const request=event=>{
      try {
        if (disposed||!current()||event.origin!==origin||event.source!==child||requestId!==null) return;
        const data=event.data,id=data?.requestId;
        if (data?.channel!=='fundstrace:workspace'||data.version!==1||data.type!=='request'||data.action!=='open-graph'
          ||typeof id!=='string'||id.length>160) return;
        let binding=null;
        try { if (typeof state==='object'&&state!==null) binding=data.caseId===String(state.caseId)&&data.generation===state.caseGeneration; } catch {}
        requestId=id;flags.requestSeen=true;flags.requestBindingCurrent=binding;
      } catch {}
    };
    const result=event=>{
      try {
        if (disposed||!current()||event.origin!==origin||event.source!==host||requestId===null||flags.resultSeen) return;
        const data=event.data,ok=data?.ok;
        if (data?.channel!=='fundstrace:workspace'||data.version!==1||data.type!=='result'||data.requestId!==requestId||typeof ok!=='boolean') return;
        const reason=ok?null:data.error;
        flags.resultSeen=true;flags.resultOk=ok;
        flags.resultBindingRejected=!ok&&reason==='案件已变化，请重新操作';
        flags.resultBusyRejected=!ok&&reason==='正在切换案件，请稍后操作';
        flags.resultOtherRejected=!ok&&!flags.resultBindingRejected&&!flags.resultBusyRejected;
      } catch {}
    };
    const dispose=()=>{
      if (disposed) return;
      disposed=true;requestId=null;
      let failed=false;
      const remove=(owner,type,listener)=>{try {owner.removeEventListener(type,listener,true);} catch {failed=true;}};
      remove(target,'pointerdown',pointer);remove(target,'pointerup',pointer);remove(target,'click',pointer);
      remove(host,'message',request);remove(child,'message',result);
      try {if (host[key]===api) delete host[key];} catch {failed=true;}
      if (failed) throw new Error('WORKSPACE_OBSERVATION_CLEANUP_FAILED');
    };
    api=Object.freeze({tag:'funds-trace:workspace-graph-observation',key,
      read() {
        if (disposed||!current()) return {available:false};
        return {available:true,...flags,targetConnected:target.isConnected===true,targetEnabled:target.disabled===false,
          alertPresent:!!childDocument.querySelector('[role="alert"]')};
      },dispose});
    host[key]=api;
    const options={capture:true,passive:true};
    target.addEventListener('pointerdown',pointer,options);target.addEventListener('pointerup',pointer,options);target.addEventListener('click',pointer,options);
    host.addEventListener('message',request,options);child.addEventListener('message',result,options);
    return true;
  } catch {
    try {api?.dispose();} catch {}
    return false;
  }
}
function readAndDisposeWorkspaceGraphEventObserver(key) {
  try {
    const api=window[key];
    if (!api||api.tag!=='funds-trace:workspace-graph-observation'||api.key!==key||typeof api.read!=='function'||typeof api.dispose!=='function') return {available:false};
    try {return api.read();} finally {api.dispose();}
  } catch {return {available:false};}
}
async function startWorkspaceGraphEventObservation() {
  try {
    workspaceGraphObservationKey='__fundsTraceWorkspaceGraph_'+require('node:crypto').randomUUID();
    if (await bounded(evaluate('('+installWorkspaceGraphEventObserver.toString()+')('+JSON.stringify(workspaceGraphObservationKey)+')'),3000)!==true) workspaceGraphObservationKey=null;
  } catch {}
}
async function finishWorkspaceGraphEventObservation(record=false) {
  const key=workspaceGraphObservationKey;
  if (!key) {if (record) report.workspaceGraphEventDiagnostic={available:false};return;}
  try {
    const value=await bounded(evaluate('('+readAndDisposeWorkspaceGraphEventObserver.toString()+')('+JSON.stringify(key)+')'),3000);
    if (record) {
      const keys=['available','pointerDown','pointerUp','click','trustedClick','requestSeen','requestBindingCurrent',
        'resultSeen','resultOk','resultBindingRejected','resultBusyRejected','resultOtherRejected','targetConnected','targetEnabled','alertPresent'];
      if (!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).length!==keys.length) throw new Error('WORKSPACE_EVENT_DIAGNOSTIC_INVALID');
      const projection={};
      for (const name of keys) {
        if (!Object.hasOwn(value,name)) throw new Error('WORKSPACE_EVENT_DIAGNOSTIC_INVALID');
        const item=value[name];
        if (item!==null&&typeof item!=='boolean') throw new Error('WORKSPACE_EVENT_DIAGNOSTIC_INVALID');
        projection[name]=item;
      }
      if (projection.available!==true) throw new Error('WORKSPACE_EVENT_DIAGNOSTIC_INVALID');
      report.workspaceGraphEventDiagnostic=projection;
    }
  } catch {if (record) report.workspaceGraphEventDiagnostic={available:false};}
  finally {workspaceGraphObservationKey=null;}
}
function readWorkspaceGraphDiagnostic(expectedName) {
  const current=typeof state==='object'&&state!==null?state:null;
  const doc=typeof document==='object'&&document!==null?document:null;
  const frame=doc?.querySelector('#casesFrame'),graphPage=doc?.querySelector('#graphPage');
  const home=doc?.querySelector('[data-nav-page="home"]'),select=doc?.querySelector('#caseSelect');
  const cases=current&&Array.isArray(current.cases)?current.cases:null;
  const caseId=current&&['string','number'].includes(typeof current.caseId)?String(current.caseId):null;
  const stats=current?.stats,flows=stats?.flows;
  const history=typeof window==='object'&&window!==null?window.FundsCanvasEditor?.history:null;
  const status=typeof history?.status==='function'?history.status():null;
  return {
    pathHome:typeof location==='object'&&location!==null?location.pathname==='/':null,
    documentComplete:doc?doc.readyState==='complete':null,
    statePresent:current!==null,
    graphPresent:current?!!current.graph:null,
    graphLoadingFalse:current?!current.graphLoading:null,
    graphInited:current?!!current.graphInited:null,
    caseNameStrictMatch:cases?cases.find(item=>item.id===current.caseId)?.name===expectedName:null,
    caseNameCoercedMatch:cases&&caseId!==null?cases.find(item=>['string','number'].includes(typeof item.id)&&String(item.id)===caseId)?.name===expectedName:null,
    caseSelectorMatches:select&&caseId!==null?select.value===caseId:null,
    flowsZeroStrict:stats?flows===0:null,
    flowsZeroCoerced:stats&&['string','number'].includes(typeof flows)?Number(flows)===0:null,
    nodesEmpty:Array.isArray(current?.lastGraph?.nodes)?current.lastGraph.nodes.length===0:null,
    edgesEmpty:Array.isArray(current?.lastGraph?.edges)?current.lastGraph.edges.length===0:null,
    casesFramePresent:doc?!!frame:null,
    casesFrameHidden:frame?!!frame.hidden:null,
    graphPageActive:graphPage?!graphPage.inert:null,
    homeCurrent:home?home.getAttribute('aria-current')==='page':null,
    layoutIdle:typeof layoutJob==='undefined'?null:!layoutJob,
    historyIdle:status&&typeof status==='object'?!status.busy:null,
  };
}
// The empty case's import entry opens the React import (ImportDialog, its entry step): a 选择文件 button driving a real,
// enabled, uniquely identified file input that accepts at least the formats the workspace promises.
function readImportEntry() {
  const dialog=document.querySelector('dialog[open].ft-import-dialog'),input=dialog?.querySelector('input[type="file"][aria-label="选择流水文件"]');
  const accept=(input?.accept||'').split(',');
  // The visible 选择文件 drives this very input: its click reaches the input (the picker itself is prevented, so no
  // system dialog opens and nothing is chosen).
  let drives=false;
  const choose=dialog?[...dialog.querySelectorAll('button')].find(button=>button.textContent.trim()==='选择文件'):null;
  if(input&&choose){
    const seen=event=>{drives=true;event.preventDefault();};
    input.addEventListener('click',seen,{capture:true});
    try{choose.click();}finally{input.removeEventListener('click',seen,{capture:true});}
  }
  return {associated:!!input&&!!input.id&&document.getElementById(input.id)===input,drives,type:input?.type||null,
    formats:['.csv','.tsv','.txt','.xlsx','.xls','.zip','.rar'].every(format=>accept.includes(format)),multiple:input?.multiple===true,
    enabled:input?.disabled===false};
}
function argumentsOf() {
  const input = process.argv.slice(2), startupClose = input.includes('--startup-close'), upgradeStartup = input.includes('--upgrade-startup');
  const flags = ['--startup-close', '--fresh-startup', '--upgrade-startup'];
  assert.ok(input.filter(value => flags.includes(value)).length <= 1);
  const args = input.filter(value => !flags.includes(value));
  // Both first starts must prove an empty current library before any current fixture is seeded.
  const freshStartup = input.includes('--fresh-startup') || upgradeStartup;
  assert.ok(args.length === 3 || args.length === 5 || args.length === 7);
  const installRoot = args.shift(), values = {};
  while (args.length) {
    const key = args.shift(), value = args.shift();
    assert.ok(['--report', '--screenshot', '--update-fixture', '--production-update', '--presentation-baseline'].includes(key) && !values[key] && value && path.isAbsolute(value));
    values[key] = path.resolve(value);
  }
  assert.ok(installRoot && path.isAbsolute(installRoot) && values['--report']);
  assert.equal(path.extname(values['--report']).toLowerCase(), '.json');
  if (values['--screenshot']) assert.equal(path.extname(values['--screenshot']).toLowerCase(), '.png');
  assert.ok([startupClose, freshStartup, values['--update-fixture'], values['--production-update'], values['--presentation-baseline']].filter(Boolean).length <= 1);
  return { installRoot: path.resolve(installRoot), reportPath: values['--report'], screenshot: values['--screenshot'],
    updateFixture: values['--update-fixture'], productionUpdate: values['--production-update'],
    presentationBaseline:values['--presentation-baseline'], startupClose, freshStartup, upgradeStartup };
}
function within(root, value) {
  const relative = path.relative(root, value);
  return relative === '' || (!relative.startsWith(`..${path.sep}`) && relative !== '..' && !path.isAbsolute(relative));
}
function businessOrigin(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'http:' && url.hostname === '127.0.0.1' && url.port
      && !url.username && !url.password && url.pathname === '/' ? url.origin : null;
  } catch { return null; }
}
function observeStartupEvents(stream) {
  // Never forward child output. Accept only Main's fixed startup milestones
  // and whole elapsed milliseconds, including lines split across pipe reads.
  const times = {};
  let partial = '';
  stream.setEncoding('utf8');
  stream.on('data', chunk => {
    const lines = (partial + chunk).split('\n');
    partial = lines.pop().slice(0, 256);
    for (const line of lines) {
      const match = /^\[startup\] \{"phase":"(workbench-ready|session-bound|input-ready|entered)","sinceLaunchMs":(\d{1,7})\}\r?$/.exec(line);
      if (match) times[match[1]] ??= Number(match[2]);
    }
  });
  return times;
}

function boot(executable, installRoot, env, debug) {
  const args = debug ? ['--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1'] : [];
  if (updateFixture) args.push('--no-proxy-server', '--host-resolver-rules=MAP analytix.top 127.0.0.1, MAP download.analytix.top 127.0.0.1');
  const child = spawn(executable, args,
    { cwd: installRoot, env, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: false });
  const instance = { child, done: false, failed: false, debugUrl: null, mainErrors:createMainErrorMarkerProbe() };
  owned.push(instance);
  instance.exited = new Promise(resolve => {
    child.once('exit', (code, signal) => { instance.done = true; resolve({ code, signal }); });
    child.once('error', () => { instance.failed = true; instance.done = true; resolve({ code: null, signal: null }); });
  });
  instance.startupEvents = observeStartupEvents(child.stdout);
  let partial = '';
  child.stderr.setEncoding('utf8');
  child.stderr.on('data', chunk => {
    instance.mainErrors.consume(chunk);
    if (!debug || instance.debugUrl) return;
    partial = (partial + chunk).slice(-8192);
    const lines = partial.split('\n'); partial = lines.pop();
    for (const line of lines) {
      const match = /^DevTools listening on (ws:\/\/127\.0\.0\.1:[1-9]\d*\/devtools\/browser\/[A-Za-z0-9-]+)\r?$/.exec(line);
      if (match) { instance.debugUrl = match[1]; partial = ''; break; }
    }
  });
  return instance;
}

// Only method names, result objects and session IDs stay in memory. Protocol errors
// deliberately discard their messages, which can contain URLs or page contents.
// Every change of the workbench page's viewport, set or cleared, here or inside a journey, settles
// the Agent at once: a floating Agent is folded, and one this check folded is reopened once it can
// dock. Checks that follow never meet an Agent left floating by an earlier viewport.
function settleOnViewport(connection) {
  const send = connection.send.bind(connection);
  connection.send = async (method, params, sessionId, timeout) => {
    const result = await send(method, params, sessionId, timeout);
    // A page between documents (a reload in a journey) settles at its next viewport change or check.
    if (/^Emulation\.(set|clear)DeviceMetricsOverride$/.test(method) && page && sessionId === page.sessionId
      && await evaluate(`document.readyState === 'complete'`).catch(() => false)) {
      await evaluate(`new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))`);
      await settleAgent();
    }
    return result;
  };
  return connection;
}
async function connect(url) {
  const socket = new WebSocket(url), pending = new Map();
  let sequence = 0, closed = false, listener = () => {};
  function rejectPending(kind = 'CDP_CLOSED') {
    closed = true;
    for (const { reject, timer, protocolMethod } of pending.values()) { clearTimeout(timer); reject(protocolError(kind,protocolMethod)); }
    pending.clear();
  }
  socket.addEventListener('close', () => rejectPending());
  socket.addEventListener('error', () => rejectPending());
  socket.addEventListener('message', event => {
    let message;
    try { message = JSON.parse(String(event.data)); } catch { rejectPending('CDP_INVALID_JSON'); return; }
    if (message.id) {
      const request = pending.get(message.id); if (!request) return;
      pending.delete(message.id); clearTimeout(request.timer);
      if (message.error) request.reject(protocolError('CDP_COMMAND',request.protocolMethod)); else request.resolve(message.result || {});
    } else {
      try { listener(message); } catch { rejectPending('CDP_LISTENER_FAILED'); }
    }
  });
  try {
    await bounded(new Promise((resolve, reject) => {
      socket.addEventListener('open', resolve, { once: true });
      socket.addEventListener('error', () => reject(protocolError('CDP_CONNECT')), { once: true });
    }), 10000);
  } catch (error) { socket.close(); throw error; }
  return {
    onEvent(handler) { listener = handler; },
    send(method, params = {}, sessionId, timeout = 10000) {
      const protocolMethod=safeProtocolMethod(method);
      if (closed || socket.readyState !== WebSocket.OPEN) return Promise.reject(protocolError('CDP_CLOSED',protocolMethod));
      return new Promise((resolve, reject) => {
        const id = ++sequence;
        const timer = setTimeout(() => { pending.delete(id); reject(protocolError('CDP_TIMEOUT',protocolMethod)); }, timeout);
        pending.set(id, { resolve, reject, timer, protocolMethod });
        try { socket.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) })); }
        catch { pending.delete(id); clearTimeout(timer); reject(protocolError('CDP_SEND',protocolMethod)); }
      });
    },
    close() { listener = () => {}; rejectPending(); socket.close(); },
  };
}
async function evaluate(expression, target = page) {
  const result = await cdp.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }, target.sessionId);
  try {assert.ok(!result.exceptionDetails);}
  catch(error) {error.protocolMethod='Runtime.evaluate';throw error;}
  return result.result?.value;
}
// Read only through this renderer's normal same-origin GETs. Preserve the
// CSV BOM as bytes, and keep all evidence out of the public smoke report.
async function checkWorkbench(config, freeze) {
  const fixture = path.join(path.dirname(config.installRoot), 'upgrade-fixture',
    report.lifecycle.accountRole === 'fresh-standard-user' ? '' : 'current');
  const data = path.join(process.env.APPDATA, 'FundsTrace', 'data-v2');
  const context = `({caseId:String(state.caseId), canvasId:String(state.canvasId),
    caseGeneration:state.caseGeneration, canvasGeneration:state.canvasGeneration, documentStart:performance.timeOrigin})`;
  const binding = await evaluate(context);
  const read = async endpoint => {
    assert.match(endpoint, /^\/api\//);
    const body = await evaluate(`(async () => {
      if (location.origin !== ${JSON.stringify(page.origin)}) throw Error('WORKBENCH_ORIGIN');
      const response = await fetch(${JSON.stringify(endpoint)}, { mode:'same-origin', redirect:'error', cache:'no-store' });
      if (response.status !== 200) throw Error('WORKBENCH_READ');
      return ${endpoint.endsWith('/file') ? 'Array.from(new Uint8Array(await response.arrayBuffer()))' : 'response.text()'};
    })()`);
    return new Response(Array.isArray(body) ? Uint8Array.from(body) : body);
  };
  await workbenchCheckpoint({read}, data, fixture, freeze ? binding : undefined);
  assert.deepEqual(await evaluate(context), binding);
}
// Runtime inspects/layouts the DOM and reads the published update status. Product actions use actual CDP
// pointer input; navigation uses existing links or Page.navigate where no link exists.
function casesFrameExpression(expression, mode='value') {
  assert.ok(['value','point','visible'].includes(mode));
  return `(() => {
    const frame=document.querySelector('#casesFrame');
    if(!frame||frame.tagName!=='IFRAME')throw new Error('CASES_FRAME_MISSING');
    const frameStyle=getComputedStyle(frame),bounds=frame.getBoundingClientRect();
    if(frame.hidden||!frame.getClientRects().length||frameStyle.visibility!=='visible'||frameStyle.display==='none'
      ||Number(frameStyle.opacity)===0||bounds.width<=0||bounds.height<=0)throw new Error('CASES_FRAME_HIDDEN');
    let child;
    try {
      child=frame.contentWindow;
      if(!child||child.location.origin!==location.origin||child.document!==frame.contentDocument)
        throw new Error('CASES_FRAME_CROSS_ORIGIN');
    } catch {throw new Error('CASES_FRAME_CROSS_ORIGIN');}
    const result=((window,document,innerWidth,innerHeight,devicePixelRatio,location,getComputedStyle,requestAnimationFrame)=>(${expression}))
      (child,child.document,child.innerWidth,child.innerHeight,child.devicePixelRatio,child.location,
        child.getComputedStyle.bind(child),child.requestAnimationFrame.bind(child));
    if(${JSON.stringify(mode)}==='value')return result;
    if(!result)return ${mode==='visible'?'false':'null'};
    const sx=bounds.width/frame.offsetWidth,sy=bounds.height/frame.offsetHeight;
    const project=point=>({x:bounds.left+(frame.clientLeft+point.x)*sx,y:bounds.top+(frame.clientTop+point.y)*sy});
    const reachable=point=>point.x>=0&&point.y>=0&&point.x<innerWidth&&point.y<innerHeight
      &&document.elementFromPoint(point.x,point.y)===frame;
    if(${JSON.stringify(mode)}==='visible')return result.every(point=>reachable(project(point)));
    const point=project(result);return reachable(point)?point:null;
  })()`;
}
/** What the window and its case page show, with the requests that took longest; a request still open has no entry. */
function readWorkspaceEntry() {
  const frame=document.querySelector('#casesFrame'),doc=frame?.contentDocument,view=frame?.contentWindow;
  const text=node=>node?.textContent?.trim().slice(0,200)??null;
  const calls=scope=>(scope?.performance.getEntriesByType('resource')??[]).filter(entry=>new URL(entry.name).pathname.startsWith('/api/'))
    .map(entry=>({path:new URL(entry.name).pathname+(new URL(entry.name).searchParams.has('with_counts')?'?with_counts':''),start:Math.round(entry.startTime),ms:Math.round(entry.duration)}));
  const slowest=scope=>calls(scope).sort((a,b)=>b.ms-a.ms).slice(0,12);
  return {readyState:document.readyState,page:new URLSearchParams(location.search).get('page'),now:Math.round(performance.now()),
    selectedCase:text(document.querySelector('#caseSelect')?.selectedOptions[0]),frameHidden:frame?.hidden??null,
    framePath:frame?.src?new URL(frame.src).pathname:null,frameReadyState:doc?.readyState??null,frameNow:view?Math.round(view.performance.now()):null,
    listed:doc?.querySelectorAll('.case-item').length??null,pressed:doc?.querySelector('.case-item[aria-pressed="true"]')?.getAttribute('aria-label')??null,
    heading:text(doc?.querySelector('.workspace-heading h1')),empty:text(doc?.querySelector('.empty-state')),alert:text(doc?.querySelector('[role="alert"]')),
    requests:slowest(window),frameRequests:slowest(view)};
}
async function evaluateCases(expression,target=page) {return evaluate(casesFrameExpression(expression),target);}
async function readyCases(expression,target=page) {
  return readyDocument(casesFrameExpression(`document.readyState==='complete'&&(${expression})`),target);
}
async function clickElement(expression, target = page, {modifiers=0,frame=false} = {}) {
  assert.ok(Number.isInteger(modifiers)&&modifiers>=0&&modifiers<=15,'POINTER_MODIFIERS_INVALID');
  assert.equal(typeof frame,'boolean','POINTER_FRAME_INVALID');
  const probe=`(() => {
    const element = ${expression}; if (!element || element.disabled) return null;
    element.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    const rect = element.getBoundingClientRect(), x = rect.x + rect.width / 2, y = rect.y + rect.height / 2;
    if (rect.width <= 0 || rect.height <= 0 || x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) return null;
    const hit = document.elementFromPoint(x, y); return hit && (hit === element || element.contains(hit)) ? { x, y } : null;
  })()`;
  const point = await evaluate(frame?casesFrameExpression(probe,'point'):probe, target);
  assert.ok(point);
  const modified=modifiers?{modifiers}:{};
  await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', ...point, button: 'left', clickCount: 1, ...modified }, target.sessionId);
  await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', ...point, button: 'left', clickCount: 1, ...modified }, target.sessionId);
}
function visibleControl(expression,{frame=false}={}) {
  const probe=`(() => {
    const element = ${expression}; if (!element || element.disabled) return false;
    const rect = element.getBoundingClientRect(), style = getComputedStyle(element);
    if (style.visibility !== 'visible' || style.display === 'none' || Number(style.opacity) === 0
      || rect.width < 16 || rect.height < 16 || rect.left < -1 || rect.top < -1
      || rect.right > innerWidth + 1 || rect.bottom > innerHeight + 1) return false;
    const points=[[.5,.5],[.2,.2],[.8,.2],[.2,.8],[.8,.8]].map(([rx,ry])=>({x:rect.x+rect.width*rx,y:rect.y+rect.height*ry}));
    const accessible=points.every(({x,y}) => {
      const hit = document.elementFromPoint(x,y);
      return hit && (hit === element || element.contains(hit));
    });
    return accessible?${frame?'points':'true'}:false;
  })()`;
  return frame?casesFrameExpression(probe,'visible'):probe;
}
async function readyDocument(expression, target = page) {
  await until(async () => {
    try { return await evaluate(`document.readyState === 'complete' && (${expression})`, target); }
    catch { return false; } // An actual navigation may replace the execution context.
  }, 20000);
}
async function viewportMatrix(name, target, inspect, controls, reachableControls = [],{frame=false}={}) {
  // Chromium emulation checks the shipped renderer at CSS sizes and emulated
  // DPRs. It does not change Windows display scaling or establish real DPI evidence.
  for (const [width, height] of VIEWPORTS) for (const deviceScaleFactor of DEVICE_SCALES) {
    await check(`${name}Css${width}x${height}Dpr${String(deviceScaleFactor).replace('.', '_')}`, async () => {
      await cdp.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor,
        mobile: false, screenWidth: width, screenHeight: height }, target.sessionId);
      await evaluate(`new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))`, target);
      // The viewport, and no page overflow with the Agent as the product shows it (floating open), then folded.
      const fits=`innerWidth === ${width} && innerHeight === ${height}
        && devicePixelRatio === ${deviceScaleFactor}&&document.documentElement.scrollWidth<=innerWidth+1`;
      assert.equal(await evaluate(fits, target), true);
      await settleAgent(target);
      assert.equal(await evaluate(fits, target), true);
      if(frame)assert.equal(await evaluate(`(() => {
        const frame=document.querySelector('#casesFrame'),r=frame.getBoundingClientRect(),slot=frame.parentElement.getBoundingClientRect();
        return r.left>=slot.left-1&&r.right<=slot.right+1&&r.top>=slot.top-1&&r.bottom<=slot.bottom+1
          &&r.left>=0&&r.top>=0&&r.right<=innerWidth+1&&r.bottom<=innerHeight+1
          &&Math.abs(frame.contentWindow.innerWidth-frame.clientWidth)<=1&&Math.abs(frame.contentWindow.innerHeight-frame.clientHeight)<=1;
      })()`,target),true,'CASES_FRAME_SLOT_GEOMETRY');
      const local=`document.documentElement.scrollWidth<=innerWidth+1&&(${inspect})`;
      assert.equal(await evaluate(frame?casesFrameExpression(local):local,target),true);
      for (const control of controls) assert.equal(await evaluate(visibleControl(control,{frame}), target), true);
      for (const control of reachableControls) {
        // React is an ordinary vertically scrolling document. Check the empty
        // case entry after bringing it into view, including overlay hit tests.
        const scroll=`(${control}).scrollIntoView({block:'center',inline:'nearest'})`;
        await evaluate(frame?casesFrameExpression(scroll):scroll, target);
        assert.equal(await evaluate(visibleControl(control,{frame}), target), true);
      }
      const reset=`(() => {window.scrollTo(0,0);document.querySelector('.standalone-main')?.scrollTo(0,0);})()`;
      await evaluate(frame?casesFrameExpression(reset):reset, target);
    });
  }
}
async function revealSidebarForResize() {
  // Returning from the case list can leave the graph in focus mode.
  // Its sidebar edge receives the click while the separator is inert.
  if (await evaluate(`document.querySelector('#btnSidebarToggle')?.getAttribute('aria-expanded') === 'false'`)) {
    await clickElement(`document.querySelector('#btnSidebarToggle')`);
  }
  const handle = await until(() => evaluate(`(() => {
    const node = document.querySelector('#workspaceSidebarResize'), rect = node.getBoundingClientRect();
    const sidebar = document.querySelector('#left');
    const x = rect.x + rect.width / 2, y = rect.y + rect.height / 4;
    const current = Number(node.getAttribute('aria-valuenow'));
    if (sidebar.inert || rect.width <= 0 || rect.height <= 0 || !current ||
        node.getAttribute('aria-orientation') !== 'vertical' ||
        Math.abs(sidebar.getBoundingClientRect().width - current) > 1 ||
        [sidebar,node.parentElement].some(el => el.getAnimations().some(a => a.playState === 'running'))) return null;
    return {x,y,hit:document.elementFromPoint(x,y)===node,current,maximum:Number(node.getAttribute('aria-valuemax'))};
  })()`), 5000);
  assert.equal(handle.hit, true, 'PRESENTATION_SEPARATOR_REACHABLE');
  return handle;
}
async function portClosed(port) {
  return new Promise(resolve => {
    const socket = net.connect({ host: '127.0.0.1', port });
    const finish = value => { socket.destroy(); resolve(value); };
    socket.once('connect', () => finish(false));
    socket.once('error', error => finish(error.code === 'ECONNREFUSED'));
    socket.setTimeout(1000, () => finish(false));
  });
}
// The workbench origin can be Main's gateway. Bind the directly spawned
// backend independently, before the caption or updater can end this launch.
async function observeInstalledBackend(installRoot, instance, origin, watchPrior = false) {
  const pid = instance.child.pid, port = Number(new URL(origin).port);
  assert.ok(!instance.done && Number.isSafeInteger(pid) && pid > 0);
  const executable = path.win32.join(installRoot, 'resources', 'backend', 'funds-trace-backend.exe')
    .replaceAll('\\', '\\\\').replaceAll("'", "\\'");
  const filter = `ParentProcessId=${pid} AND ExecutablePath='${executable}'`;
  async function count(signal) {
    // Pass WQL as data, never PowerShell source. No command lines, headers
    // or process identifiers are returned to the report.
    const { stdout } = await promisify(execFile)('pwsh.exe', ['-NoLogo', '-NoProfile', '-NonInteractive', '-Command',
      '@(Get-CimInstance Win32_Process -Filter $env:FUNDS_TRACE_CI_BACKEND_FILTER -Property ProcessId -ErrorAction Stop).Count'],
    { env:{...process.env, FUNDS_TRACE_CI_BACKEND_FILTER:filter}, signal, windowsHide:true, maxBuffer:4096 });
    assert.match(stdout.trim(), /^(?:0|[1-9]\d*)$/);
    return Number(stdout.trim());
  }
  assert.equal(await count(AbortSignal.timeout(15000)), 1);
  const checkpoint = watchPrior && await observePriorCheckpoint(filter);
  assert.ok(!instance.done);
  return async () => {
    assert.ok(instance.done);
    if (checkpoint) report.priorCheckpointSha256 = await checkpoint();
    const signal = AbortSignal.timeout(15000);
    return until(async () => {
      const [remaining, closed] = await Promise.all([count(signal), portClosed(port)]);
      signal.throwIfAborted();
      return remaining === 0 && closed;
    }, 15000);
  };
}
// v0.1.17 waits for its data service, then launches the installer BEFORE
// exiting Main. Bind a live direct child handle before any confirmation. A
// write later than that child's exit cannot be its final DuckDB checkpoint.
async function observePriorCheckpoint(filter) {
  const observer = promisify(execFile)('pwsh.exe', ['-NoLogo', '-NoProfile', '-NonInteractive', '-Command', `
    $ErrorActionPreference = 'Stop'
    $owned = @(Get-CimInstance Win32_Process -Filter $env:FUNDS_TRACE_CI_BACKEND_FILTER -Property ProcessId)
    if ($owned.Count -ne 1) { throw 'backend' }
    $backend = [Diagnostics.Process]::GetProcessById($owned[0].ProcessId)
    [void]$backend.Handle
    if ($backend.HasExited) { throw 'early exit' }
    [Console]::WriteLine('bound')
    if (-not $backend.WaitForExit(720000) -or $backend.ExitCode -ne 0) { throw 'exit' }
    $file = Join-Path $env:APPDATA 'FundsTrace/data/fund.duckdb'
    $stream = [IO.File]::Open($file, 'Open', 'Read', 'Read')
    try {
      if ([IO.File]::GetLastWriteTimeUtc($file) -gt $backend.ExitTime.ToUniversalTime() -or
          [IO.File]::Exists($file + '.wal')) { throw 'late write' }
      [Console]::WriteLine((Get-FileHash -InputStream $stream -Algorithm SHA256).Hash.ToLowerInvariant())
    } finally { $stream.Dispose() }
  `], { env:{...process.env, FUNDS_TRACE_CI_BACKEND_FILTER:filter}, windowsHide:true, maxBuffer:4096, timeout:735000 });
  const result = observer.then(({ stdout }) => stdout, () => '');
  let output = '';
  observer.child.stdout.setEncoding('utf8').on('data', chunk => { output += chunk; });
  await until(() => {
    assert.equal(observer.child.exitCode, null, 'PRIOR_BACKEND_NOT_BOUND');
    return /^bound\r?\n/.test(output);
  }, 15000);
  return async () => {
    const lines = await bounded(result, 15000);
    assert.match(lines, /^bound\r?\n[a-f0-9]{64}\r?\n$/);
    return lines.trim().split('\n')[1];
  };
}
async function assertStartupData(userRoot, freshStartup, { presentationBaseline, productionUpdate, upgradeStartup } = {}) {
  assert.equal(await fs.readFile(path.join(userRoot, 'installer-lifecycle-sentinel.txt'), 'utf8'), SENTINEL);
  assert.ok((await fs.lstat(userRoot)).isDirectory(), 'OWNED_USER_ROOT');
  if (presentationBaseline || productionUpdate || upgradeStartup) {
    assert.ok((await fs.lstat(path.join(userRoot, 'data'))).isDirectory());
    assert.ok((await fs.lstat(path.join(userRoot, 'data', 'fund.duckdb'))).isFile());
    assert.ok((await fs.lstat(path.join(userRoot, 'preferences.json'))).isFile());
    await assert.rejects(fs.lstat(path.join(userRoot, 'data-v2')), { code:'ENOENT' });
  } else if (freshStartup) {
    // lstat also rejects a dangling link: a fresh GUI must create its own state.
    for (const relative of ['data', 'data-v2', 'preferences.json'])
      await assert.rejects(fs.lstat(path.join(userRoot, relative)), { code:'ENOENT' });
  } else assert.ok((await fs.lstat(path.join(userRoot, 'data-v2', 'fund.duckdb'))).isFile());
}
async function readPresentationPreferences(userRoot) {
  // The lifecycle sentinel binds this path to the disposable CI user above.
  // Retain only the two presentation keys this journey changes, never case data.
  const file = path.join(userRoot, 'preferences.json');
  const values = await fs.readFile(file, 'utf8').catch(error => {
    if (error.code === 'ENOENT') return '{}';
    throw error;
  });
  assert.ok(Buffer.byteLength(values) <= 16384, 'PRESENTATION_PREFERENCES_TOO_LARGE');
  const current = JSON.parse(values), saved = {};
  assert.ok(current && typeof current === 'object' && !Array.isArray(current));
  for (const key of ['fund_window_state', 'fund_sidebar_width']) {
    if (Object.hasOwn(current, key)) saved[key] = current[key];
  }
  return { file, saved };
}
async function restorePresentationPreferences(snapshot) {
  const values = await fs.readFile(snapshot.file, 'utf8').catch(error => {
    if (error.code === 'ENOENT') return '{}';
    throw error;
  });
  assert.ok(Buffer.byteLength(values) <= 16384, 'PRESENTATION_PREFERENCES_TOO_LARGE');
  const current = JSON.parse(values);
  assert.ok(current && typeof current === 'object' && !Array.isArray(current));
  for (const key of ['fund_window_state', 'fund_sidebar_width']) {
    if (Object.hasOwn(snapshot.saved, key)) current[key] = snapshot.saved[key];
    else delete current[key];
  }
  const temporary = `${snapshot.file}.ci-presentation-${process.pid}.tmp`;
  try {
    await fs.writeFile(temporary, `${JSON.stringify(current)}\n`, { flag:'wx' });
    await fs.rename(temporary, snapshot.file);
  } finally { await fs.rm(temporary, { force:true }); }
}

(async () => {
  const config = await check('ciSyntheticUser', async () => {
    assert.equal(process.platform, 'win32'); assert.equal(process.arch, 'x64');
    assert.equal(process.env.CI, 'true'); assert.equal(process.env.GITHUB_ACTIONS, 'true');
    require('./installed-report.cjs').bindInstalledReport(report);
    assert.ok(Number(process.versions.node.split('.')[0]) >= 22 && typeof WebSocket === 'function');
    const value = argumentsOf();
    assert.ok(process.env.APPDATA && path.isAbsolute(process.env.APPDATA));
    const userRoot = path.join(process.env.APPDATA, 'FundsTrace');
    await assertStartupData(userRoot, value.freshStartup, value);
    // Both journeys inspect the actual pre-launch geometry. Only the ordinary
    // journey owns restoration, even if private fixture preparation later fails.
    if (!value.freshStartup && !value.updateFixture && !value.productionUpdate && !value.presentationBaseline) {
      presentationPreferences = await readPresentationPreferences(userRoot);
      presentationPreferences.restore = true;
    } else if (value.updateFixture) {
      presentationPreferences = await readPresentationPreferences(userRoot);
    }
    // Synthetic test data: long current-client journeys never start a real model download.
    if (seedsModelPreference(value)) await disableModelDownload(userRoot);
    for (const output of [value.reportPath, value.screenshot].filter(Boolean)) {
      assert.ok(!within(userRoot, output) && !within(value.installRoot, output));
    }
    assert.ok((await fs.stat(path.join(value.installRoot, 'FundsTrace.exe'))).isFile());
    return value;
  });
  reportPath = config.reportPath;
  productionUpdate = !!config.productionUpdate;
  const priorPreferences = productionUpdate && await fs.readFile(path.join(process.env.APPDATA, 'FundsTrace', 'preferences.json'));
  const priorClientOnly = productionUpdate || !!config.presentationBaseline || config.freshStartup;
  if (config.freshStartup) {
    report.mode = config.upgradeStartup ? 'upgrade-startup' : 'fresh-startup';
    report.checks[config.upgradeStartup ? 'onlyPriorLibraryPresent' : 'freshStateInitiallyAbsent'] = true;
    report.limits = { windowsServerAutomationOnly:true, windows10And11Interactive:false,
      actualSystemDpiValidated:false, importRecovery:false, firstNormalGuiBeforeSeed:true,
      preferencesWrittenOnlyByInstalledClient:!config.upgradeStartup, preferencesRestoredByHelper:false };
  }
  if (config.startupClose) report.limits = { windowsServerAutomationOnly:true, windows10And11Interactive:false,
    actualSystemDpiValidated:false, importRecovery:false, startupBusinessRendererIntentionallyPaused:true,
    normalWorkbenchJourney:false, nativeCaptionCloseRequired:true, fallbackCloseAllowed:false };
  if (config.presentationBaseline) report.limits = { windowsServerAutomationOnly:true, windows10And11Interactive:false,
    actualSystemDpiValidated:false, importRecovery:false, priorClientPresentationOnly:true,
    nativeUserResizeRequired:true, nativeCaptionCloseRequired:true, fallbackCloseAllowed:false,
    preferencesWrittenOnlyByInstalledClient:true, preferencesRestoredByHelper:false };
  await fs.writeFile(reportPath, `${JSON.stringify(report, null, 2)}\n`, { flag: 'wx' }); reportOwned = true;
  if (config.updateFixture) updateFixture = await check('isolatedUpdateHttpsFixture', () => createUpdateFixture(config.updateFixture));
  if (config.productionUpdate) {
    // Before publication the prior release takes the candidate from the private fixture instead of the official feed.
    const { privateFeed, version } = JSON.parse((await fs.readFile(config.productionUpdate, 'utf8')).replace(/^\uFEFF/, ''));
    if (privateFeed) updateFixture = await check('isolatedUpdateHttpsFixture', () => createUpdateFixture(privateFeed, version));
  }
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) =>
    !/^(FUND_|FUNDS_TRACE_|ELECTRON_|NODE_OPTIONS$)/i.test(name)));
  const executable = path.join(config.installRoot, 'FundsTrace.exe');
  const primary = await check('installedExecutableStarted', async () => {
    const instance = boot(executable, config.installRoot, env, true);
    await bounded(new Promise((resolve, reject) => {
      instance.child.once('spawn', resolve);
      instance.child.once('error', () => reject(new Error('SPAWN_FAILED')));
    }), 10000);
    return instance;
  });
  // Synthetic installation only. Keep the event category and an allowlisted
  // source location, never a URL, exception text, stack, payload or case data.
  function reportPageFault(message) {
    const detail = message.params?.exceptionDetails;
    const frame = (detail?.stackTrace || message.params?.stackTrace)?.callFrames?.[0];
    const line = frame?.lineNumber ?? detail?.lineNumber;
    const script = /\/(live|dock|outputs|app|graph-routing|graph-scene)\.js(?:[?#]|$)/.exec(frame?.url || detail?.url || '')?.[1];
    // The installer wrapper discards child stderr. Retain the projection
    // in the same JSON artifact as the failed check.
    const faults = report.rendererFaults ??= [];
    if (faults.length >= 5) return;
    const coordinate = n => Number.isSafeInteger(n) && n >= 0 && n < 100000 ? n + 1 : 0;
    const fault = {kind:message.method, script:script || 'other', line:coordinate(line)};
    if (!script && fault.line && frame) {
      const source = url => {
        if (!url) return 'dynamic';
        if (url.startsWith('node:electron/')) return 'electron';
        if (url.startsWith('file:')) return 'local';
        if (url.startsWith('blob:')) return 'blob';
        if (url.includes('/__agent/ui/')) return 'agent-ui';
        if (url.includes('/__agent/')) return 'agent';
        if (url.includes('/workspace/')) return 'workspace';
        if (url.includes('/static/')) return 'static';
        return 'other';
      };
      // Only the test's own step name, never frame URLs, messages or arguments.
      fault.step = stage;
      fault.locations = (detail?.stackTrace || message.params.stackTrace).callFrames.slice(0,3)
        .map(item => [source(item.url), coordinate(item.lineNumber), coordinate(item.columnNumber)]);
      // The upstream client bundles several error paths on a single line.
      const site = new Map([
        ['Sidebar Session opening failed:', 'sidebar-open'],
        ['Sidebar layout persistence failed:', 'sidebar-save'],
        ['Sidebar tab close failed:', 'sidebar-close'],
        ['Window close failed', 'window-close'],
      ]).get(message.params.args?.[0]?.value);
      if (site) fault.site = site;
    }
    faults.push(fault);
  }
  let errorCount = 0, instrumentationFailed = false;
  const sessions = new Map();
  let startupInspectionHeld = !priorClientOnly;
  const heldBusinessSessions = new Set(), debuggerSessions = new Set();
  releaseStartupInspection = async () => {
    startupInspectionHeld = false;
    for (const sessionId of debuggerSessions) {
      await cdp.send('Debugger.resume', {}, sessionId, 3000).catch(() => {});
      await cdp.send('Debugger.disable', {}, sessionId, 3000).catch(() => {});
    }
    heldBusinessSessions.clear();
    debuggerSessions.clear();
  };
  await check(config.startupClose ? 'installedStartupCloseInstrumentation' : 'installedWindowReady', async () => {
    const debugUrl = await until(() => {
      assert.ok(!primary.done); return primary.debugUrl;
    }, 30000);
    cdp = settleOnViewport(await connect(debugUrl));
    let startupFrames;
    cdp.onEvent(message => {
      startupFrames?.(message);
      if (message.method === 'Runtime.exceptionThrown' || message.method === 'Inspector.targetCrashed'
        || message.method === 'Target.targetCrashed'
        || message.method === 'Runtime.consoleAPICalled' && message.params?.type === 'error') { errorCount += 1; reportPageFault(message); }
      if (message.method === 'Debugger.paused') {
        const item = [...sessions.values()].find(value => value.sessionId === message.sessionId);
        void (async () => {
          if (!item) return;
          const { targetInfo } = await cdp.send('Target.getTargetInfo', { targetId:item.targetId });
          if (startupInspectionHeld && businessOrigin(targetInfo.url)) {
            item.paused = true;
            item.beforeScriptExecution = message.params?.reason === 'instrumentation';
            heldBusinessSessions.add(item.sessionId);
          } else {
            // An initially blank target may turn out to be the local overlay.
            // Never keep that renderer paused based on stale attachment metadata.
            await cdp.send('Debugger.resume', {}, item.sessionId).catch(() => {});
            if (!startupInspectionHeld || startupTarget(targetInfo.url) || titlebarTarget(targetInfo.url)) {
              await cdp.send('Debugger.disable', {}, item.sessionId).catch(() => {});
              debuggerSessions.delete(item.sessionId);
            }
          }
        })().catch(() => { if (startupInspectionHeld) report.instrumentationFailed = instrumentationFailed = true; });
        return;
      }
      if (message.method !== 'Target.attachedToTarget') return;
      const { sessionId, targetInfo } = message.params;
      const item = { sessionId, targetId:targetInfo.targetId, ready: false, paused:false };
      if (targetInfo.type === 'page') sessions.set(targetInfo.targetId, item);
      void (async () => {
        // A newly created renderer is paused before its execution context
        // exists. Resume it before awaiting Runtime.enable, which otherwise
        // waits for the same paused renderer to initialize.
        await cdp.send('Runtime.runIfWaitingForDebugger', {}, sessionId);
        if (targetInfo.type === 'page') {
          await cdp.send('Runtime.enable', {}, sessionId);
          await cdp.send('Page.enable', {}, sessionId);
          if (startupInspectionHeld) {
            // CI inspection only: hold execution of our own business page while
            // measuring the unmodified shipped startup layer. No fake readiness.
            debuggerSessions.add(sessionId);
            await cdp.send('Debugger.enable', {}, sessionId);
            if (startupInspectionHeld) await cdp.send('Debugger.setInstrumentationBreakpoint', { instrumentation:'beforeScriptExecution' }, sessionId);
            if (!startupInspectionHeld) await cdp.send('Debugger.disable', {}, sessionId).catch(() => {});
          }
        }
        item.ready = true;
      })().catch(() => { report.instrumentationFailed = instrumentationFailed = true; });
    });
    await cdp.send('Target.setAutoAttach', { autoAttach: true, waitForDebuggerOnStart: true, flatten: true });
    if (config.startupClose) {
      page = await check('installedStartupCloseBusinessPaused', () => until(async () => {
        assert.ok(!primary.done && !instrumentationFailed && startupInspectionHeld);
        const held = [...sessions.values()].filter(item => heldBusinessSessions.has(item.sessionId));
        assert.ok(held.length <= 1);
        const item = held[0];
        if (!item?.ready || !item.paused || !item.beforeScriptExecution
          || [...sessions.values()].some(session => !session.ready)) return false;
        const { targetInfo } = await cdp.send('Target.getTargetInfo', { targetId:item.targetId });
        const origin = businessOrigin(targetInfo.url);
        assert.equal(targetInfo.targetId, item.targetId);
        assert.equal(targetInfo.type, 'page');
        if (!origin) return false;
        // Main starts this navigation only after authenticating its owned
        // backend. Keep that real business page paused before any resume.
        return { ...item, origin };
      }, 30000));
      stage = 'installedStartupCloseBackendReleased';
      const waitForBackendRelease = await observeInstalledBackend(config.installRoot, primary, page.origin);
      report.startupClose = { businessRendererPausedBeforeScript:true, backendOriginObserved:true,
        keptPausedForNativeClose:false };
      await check('installedStartupCloseNativeCaption', async () => {
        assert.ok(startupInspectionHeld && heldBusinessSessions.has(page.sessionId)
          && sessions.get(page.targetId)?.paused && sessions.get(page.targetId)?.beforeScriptExecution);
        report.startupClose.keptPausedForNativeClose = true;
        report.startupClose.nativeCaption = await nativeStartupWindow(config.installRoot,primary.child.pid,{action:'CaptionClose'});
        assert.equal(report.startupClose.nativeCaption.status,'passed');
        assert.equal(report.startupClose.nativeCaption.interaction.CloseButtonClicked,true);
        assert.equal(report.startupClose.nativeCaption.interaction.WindowClosedObserved,true);
      });
      await check('installedStartupCloseCleanExit', async () => {
        assert.deepEqual(await bounded(primary.exited,30000),{code:0,signal:null});
      });
      await check('installedStartupCloseBackendReleased', waitForBackendRelease);
      await check('installedStartupCloseNoPageExceptions', async () => {
        assert.ok(!instrumentationFailed); assert.equal(errorCount,0);
      });
      return;
    }
    if (!priorClientOnly) await check('installedStartupAnimationAndBounds', () => bounded((async () => {
      const expectedUrl = pathToFileURL(path.join(config.installRoot, 'resources/app.asar/startup/index.html')).href;
      const startup = await until(async () => {
        assert.ok(!primary.done && !instrumentationFailed);
        const { targetInfos } = await cdp.send('Target.getTargets');
        const pages = targetInfos.filter(target => target.type === 'page');
        assert.ok(pages.length <= 3);
        const overlays = pages.filter(target => startupTarget(target.url));
        const captions = pages.filter(target => titlebarTarget(target.url));
        const business = pages.filter(target => businessOrigin(target.url));
        const pending = pages.filter(target => !target.url || target.url === 'about:blank');
        assert.ok(overlays.length <= 1 && captions.length <= 1 && business.length <= 1
          && overlays.length + captions.length + business.length + pending.length === pages.length);
        const caption = captions[0], captionSession = caption && sessions.get(caption.targetId);
        const target = overlays[0], session = target && sessions.get(target.targetId);
        if (!target || !session?.ready || !captionSession?.ready) return false;
        assert.equal(target.url, expectedUrl);
        assert.equal(caption.url, pathToFileURL(path.join(config.installRoot, 'resources/app.asar/titlebar/index.html')).href);
        titlebarPage = { ...captionSession, targetId:caption.targetId };
        return { ...session, targetId:target.targetId };
      }, 20000);
      await until(() => [...sessions.values()].some(item => heldBusinessSessions.has(item.sessionId) && item.paused), 15000);
      report.startup = { deliberatelyHeldBusinessRenderer:true, measuredUserColdStart:false };
      titlebarProbe = await createInstalledTitlebarProbe({cdp,target:titlebarPage,evaluate,until,
        failureScreenshotPath:config.screenshot ? `${config.screenshot.slice(0,-4)}.startup-caption-failure.png` : undefined});
      report.titlebar = {heightDip:CAPTION_HEIGHT,limits:{windows11Snap:false,windows10And11Interactive:false,actualSystemDpiValidated:false}};
      const environmentReducedMotion = await evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches", startup);
      await cdp.send('Emulation.setEmulatedMedia', {
        features:[{ name:'prefers-reduced-motion', value:'no-preference' }],
      }, startup.sessionId);
      await evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))', startup);
      assert.equal(await evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches", startup), false);
      report.startup.motionPreference = { environmentReducedMotion, tested:'no-preference', emulatedForInspection:true };
      const probe = await createInstalledStartupProbe({ cdp, target:startup, evaluate, until,
        screenshotPrefix:config.screenshot ? `${config.screenshot.slice(0, -4)}.startup` : undefined });
      startupFrames = probe.receive;
      report.startup.nativeWindows = await nativeStartupBounds(config, primary, startup);
      report.startup.waiting = await probe.observeWaitingAndLayout();
      await releaseStartupInspection();
      // The normal packaged entry also waits for the conversation input.
      // Keep the animation deadline independent of the Agent initialization
      // and require actual readiness, not the unavailable-panel fallback.
      report.startup.agent = primary.startupEvents;
      await until(() => {
        assert.ok(!primary.done && !instrumentationFailed, 'STARTUP_AGENT_PROCESS_LOST');
        const times = primary.startupEvents;
        assert.ok(times.entered == null || times['input-ready'] != null, 'STARTUP_AGENT_NOT_READY');
        return times['input-ready'] != null;
      }, 120000);
      assert.ok(primary.startupEvents['session-bound'] <= primary.startupEvents['input-ready'],
        'STARTUP_AGENT_SESSION_NOT_BOUND');
      report.startup.completion = await probe.observeCompletion({ timeoutMs:15000 });
      assert.ok(!instrumentationFailed);
    })(), 45000 + 120000).finally(releaseStartupInspection));
    stage = 'installedWindowReady';
    page = await until(async () => {
      assert.ok(!primary.done && !instrumentationFailed);
      const { targetInfos } = await cdp.send('Target.getTargets');
      const pages = targetInfos.filter(target => target.type === 'page' && !startupTarget(target.url) && !titlebarTarget(target.url));
      assert.ok(pages.length <= 1);
      const target = pages[0];
      const origin = target && businessOrigin(target.url);
      if (!origin) return false;
      const session = sessions.get(target.targetId);
      return session?.ready ? { ...session, targetId: target.targetId, origin } : false;
    }, 90000);
    await until(async () => {
      assert.ok(!primary.done && !instrumentationFailed);
      const session = sessions.get(page.targetId);
      if (!session?.ready) return false;
      page.sessionId = session.sessionId;
      // Navigation can replace the execution context while a first DOM probe
      // is in flight. Retry only this bounded navigation probe.
      try {
        return await evaluate(`document.readyState === 'complete' && !!document.querySelector('#graphContainer')
          && !!document.querySelector('#caseSelect') && typeof state === 'object' && !state.graphLoading && state.graphInited`);
      } catch { return false; }
    }, 15000);
  });
  if (config.startupClose) { report.status = 'passed'; return; }
  if (config.presentationBaseline || config.productionUpdate) await check('priorCaseSelected', async () => {
    assert.equal(await evaluate(`state.cases.find(item => item.id === state.caseId)?.name === ${JSON.stringify(COMPATIBILITY_CASES[0])}
      && String(state.caseId) === document.querySelector('#caseSelect').value
      && String(state.caseId) === window.FundsDesktopPreferences.getItem('fund_case')`), true);
  });
  if (config.freshStartup) {
    await check('authenticatedWorkspaceLoaded', async () => {
      assert.equal(await evaluate(`(async () => {
        const response = await fetch('/api/v1/cases'); if (!response.ok) return false;
        const value = await response.json();
        if (!Array.isArray(value.items) || value.items.length !== 1
          || value.items[0].id !== '1' || value.items[0].name !== '默认案件') return false;
        const statsResponse = await fetch('/api/v1/cases/1/stats'); if (!statsResponse.ok) return false;
        const stats = await statsResponse.json();
        return stats.case_id === '1' && stats.flows === 0 && stats.accounts === 0 && stats.batches === 0
          && stats.amount_total === '0.00' && Array.isArray(stats.amount_totals) && stats.amount_totals.length === 0;
      })()`), true);
      const denied = await fetch(`${page.origin}/api/v1/cases`, { redirect:'manual', signal:AbortSignal.timeout(10000) });
      assert.equal(denied.status, 403); await denied.arrayBuffer();
    });
    report.checks.defaultCaseEmpty = true;
    await check('firstWorkspaceEntered', async () => {
      await until(async () => {
        assert.ok(!primary.done && !instrumentationFailed);
        const times = primary.startupEvents;
        if (times.entered == null) return false;
        // Main also enters after a failed Agent start. The fallback cannot pass.
        assert.ok(times['workbench-ready'] <= times.entered && times['session-bound'] <= times['input-ready']
          && times['input-ready'] <= times.entered, 'FIRST_STARTUP_INCOMPLETE');
        const { targetInfos } = await cdp.send('Target.getTargets');
        assert.ok(targetInfos.some(target => target.targetId === page.targetId && businessOrigin(target.url) === page.origin));
        return !targetInfos.some(target => target.type === 'page' && startupTarget(target.url));
      }, 600000);
      for (const tab of ['trace', 'common']) {
        const control = `document.querySelector('#ribbonTab-${tab}')`;
        await clickElement(control);
        await until(() => evaluate(`${control}.getAttribute('aria-selected') === 'true'`), 5000);
      }
    });
    await check('defaultCaseSelected', async () => {
      assert.equal(await evaluate(`String(state.caseId) === '1' && document.querySelector('#caseSelect').value === '1'
        && window.FundsDesktopPreferences.getItem('fund_case') === '1'`), true);
    });
    await check('activationFree', async () => {
      assert.equal(await evaluate(`(async () => {
        const response = await fetch('/api/license/info'); if (!response.ok) return false;
        const value = await response.json(); return value.activation_required === false && value.activated === false;
      })()`), true);
    });
    await check('noPageExceptions', async () => { assert.ok(!instrumentationFailed); assert.equal(errorCount, 0); });
    stage = 'backendReleasedAfterClose';
    const waitForBackendRelease = await observeInstalledBackend(config.installRoot, primary, page.origin);
    await check('normalClose', async () => {
      const close = report.nativeClose = await nativeStartupWindow(config.installRoot, primary.child.pid, { action:'CaptionClose' });
      assert.equal(close.status, 'passed');
      assert.equal(close.interaction.CloseButtonClicked, true); assert.equal(close.interaction.WindowClosedObserved, true);
      assert.deepEqual(await bounded(primary.exited, 30000), { code:0, signal:null });
      assert.equal(errorCount, 0);
    });
    await check('backendReleasedAfterClose', waitForBackendRelease);
    await check('clientCreatedDefaultData', async () => {
      const userRoot = path.join(process.env.APPDATA, 'FundsTrace');
      assert.ok((await fs.stat(path.join(userRoot, 'data-v2', 'fund.duckdb'))).isFile());
      assert.ok((await fs.stat(path.join(userRoot, 'preferences.json'))).isFile());
      await assert.rejects(fs.stat(path.join(userRoot, 'data-v2', 'license.dat')), { code:'ENOENT' });
    });
    report.status = 'passed'; return;
  }
  if (config.presentationBaseline) {
    const baselineConfig = JSON.parse((await fs.readFile(config.presentationBaseline, 'utf8')).replace(/^\uFEFF/, ''));
    const released = await observeInstalledBackend(config.installRoot, primary, page.origin, true);
    report.presentationBaseline = await runInstalledPresentationBaseline({ config:baselineConfig, primary, evaluate,
      ready:() => until(async () => {
        assert.ok(!primary.done && !instrumentationFailed);
        const { targetInfos } = await cdp.send('Target.getTargets');
        // The old client's real workbench readiness and completed startup fade
        // must precede the native resize. No new caption/graph assertions apply.
        return !targetInfos.some(target => target.type === 'page' && startupTarget(target.url))
          && targetInfos.some(target => target.targetId === page.targetId && businessOrigin(target.url) === page.origin);
      }, 15000),
      nativeWindow:options => nativeStartupWindow(config.installRoot, primary.child.pid, options),
      readPreferences:() => fs.readFile(path.join(process.env.APPDATA, 'FundsTrace', 'preferences.json')),
      until, bounded, backendReleased:released, check });
    await check('priorPresentationNoPageExceptions', async () => {
      assert.ok(!instrumentationFailed); assert.equal(errorCount, 0);
    });
    report.status = 'passed'; return;
  }
  if (!priorClientOnly) await check('installedPersistentCaptionStartup', async () => {
    report.titlebar.startup = await titlebarProbe.finishStartup();
    report.titlebar.readyBody = await titlebarProbe.checkBody(page);
    const waiting = report.startup.nativeWindows.clientMeasurements.at(-1), ready = report.titlebar.readyBody.body;
    assert.ok(Math.abs(waiting.width-ready.width)<=2 && Math.abs((waiting.height-CAPTION_HEIGHT)-ready.height)<=2,
      'TITLEBAR_STARTUP_BUSINESS_VIEWPORT_DIFFERENT');
  });
  if (config.productionUpdate) {
    // The real prior release predates current graph/icon checks. Exercise only
    // its shipped updater here; the lifecycle verifies the new install below.
    const released = await observeInstalledBackend(config.installRoot, primary, page.origin, true);
    const updateCheck = (name, action) => check(name, async () => {
      if (name === 'installedProductionUpdateConfirmedRestart') {
        const userRoot = path.join(process.env.APPDATA, 'FundsTrace');
        await assertStartupData(userRoot, false, config);
        assert.deepEqual(await fs.readFile(path.join(userRoot, 'preferences.json')), priorPreferences,
          'PRIOR_UPDATE_CHANGED_PREFERENCES');
      }
      return action();
    });
    report.updateCycle = await runInstalledProductionUpdateJourney({ configFile: config.productionUpdate,
      primary, evaluate, clickElement, cdp, page, check:updateCheck, screenshot: config.screenshot,
      observations: report.productionUpdateObservations = {} });
    await check('productionUpdateNoPageExceptions', async () => {
      assert.ok(!instrumentationFailed); assert.equal(errorCount, 0);
    });
    await check('productionUpdateOldBackendReleased', released);
    report.status = 'passed'; return;
  }
  report.workspaceWindowIcons = await check('installedWorkspaceWindowIcon', () => windowIcons(config.installRoot, primary.child.pid, 1,
    config.screenshot ? `${config.screenshot.slice(0, -4)}.taskbar.png` : undefined));
  await check('nodeSelectionModuleLoaded', async () => {
    assert.equal(await evaluate(`typeof window.FundsGraphSelection?.create === 'function'
      && !!state.graphSelection && !state.graphSelection.status().destroyed`), true);
  });
  await check('authenticatedWorkspaceLoaded', async () => {
    // The renderer's own normal fetch exercises Main's exact-origin request policy.
    // Return booleans only; never ask CDP for network headers or Main state.
    assert.equal(await evaluate("fetch('/__desktop/agent-model').then(response => response.status === 403)"), true);
    assert.equal(await evaluate(`(async () => {
      const response = await fetch('/api/v1/cases'); if (!response.ok) return false;
      const value = await response.json(), allowed = new Set(${JSON.stringify([SEED_CASE, CREATED_CASE, ...COMPATIBILITY_CASES])});
      return Array.isArray(value.items) && value.items.some(item => item.name === ${JSON.stringify(SEED_CASE)})
        && value.items.some(item => item.name === ${JSON.stringify(CREATED_CASE)})
        && value.items.every(item => item.id === '1' || allowed.has(item.name));
    })()`), true);
    const denied = await fetch(`${page.origin}/api/v1/cases`, { redirect: 'manual', signal: AbortSignal.timeout(10000) });
    assert.equal(denied.status, 403); await denied.arrayBuffer();
  });
  await check('activationFree', async () => {
    assert.equal(await evaluate(`(async () => {
      const response = await fetch('/api/license/info'); if (!response.ok) return false;
      const value = await response.json(); return value.activation_required === false && value.activated === false;
    })()`), true);
  });
  await check('installedPersistentCaptionZoomReloadAndNativeControls', async () => {
    report.titlebar.journey = await runInstalledTitlebarJourney({cdp,page,probe:titlebarProbe,evaluate,until,
      nativeAction:options=>nativeStartupWindow(config.installRoot,primary.child.pid,options)});
  });
  await check('installedMinimumWorkspaceToolsAndSingleTableScroll', async () => {
    const samples = report.minimumWorkspace = [];
    const inspect = async (label,expected) => {
      let value;
      try {
        await until(async()=>{
          value=await evaluate(`(${readWorkspaceTools.toString()})()`);
          return value.collapsed===expected.collapsed&&value.compactVisible===expected.collapsed
            &&value.panels.join(',')===(expected.collapsed?'':`ribbonPanel-${expected.tab}`)
            &&Math.abs(value.cssHeight-(expected.collapsed?(value.slotClientWidth<560?115:87):(value.slotClientWidth<560?145:value.slotClientWidth<1200?117:137)))<.05
            &&value.slotClientWidth>0&&value.logicalWidth===value.slotClientWidth
            &&value.layout===(value.slotClientWidth<560?'stacked':value.slotClientWidth<1200?'narrow':'wide')&&value.scale===1;
        },5000);
        if(value.scrollCandidates.length)value.reachability=await evaluate(`(${verifyWorkspaceToolReachability.toString()})(${readWorkspaceTools.toString()})`);
      } finally { if(value)samples.push({label,...value}); }
      assertWorkspaceTools(value,expected);
    };
    // 1040 is the narrowest docked window of #290 (table 300, canvas 360, Agent 320).
    try {
      for(const size of [null,[1040,688,1],[1280,688,1],[1440,808,1],[1024,648,1.5]]) {
        if(size) await cdp.send('Emulation.setDeviceMetricsOverride',{width:size[0],height:size[1],deviceScaleFactor:size[2],mobile:false},page.sessionId);
        else await cdp.send('Emulation.clearDeviceMetricsOverride',{},page.sessionId);
        await evaluate(`new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))`);
        await settleAgent();
        for(const tab of ['common','trace','style','view']) {
          await clickElement(`document.querySelector('#ribbonTab-${tab}')`);
          await inspect(`${size?size.join('x'):'native'}:${tab}`,{tab,collapsed:false});
        }
        await clickElement(`document.querySelector('[data-ribbon-collapse="true"]')`);
        await inspect(`${size?size.join('x'):'native'}:compact`,{tab:'view',collapsed:true});
        await clickElement(`document.querySelector('#editorToolbar .ribbon-tabbar [data-ribbon-collapse="false"]')`);
      }
    } finally {
      await cdp.send('Emulation.clearDeviceMetricsOverride',{},page.sessionId);
      await evaluate(`new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))`);
      await settleAgent();
      await clickElement(`document.querySelector('#ribbonTab-common')`);
    }
  });
  await check('syntheticWindowContent', async () => {
    assert.equal(await evaluate(`(() => {
      const select = document.querySelector('#caseSelect');
      const option = [...select.options].find(item => item.textContent === ${JSON.stringify(CREATED_CASE)});
      if (!option) return false; select.value = option.value; select.dispatchEvent(new Event('change', { bubbles: true })); return true;
    })()`), true);
    await until(() => evaluate(`!state.graphLoading && state.graphInited && state.graphSelection
      && state.cases.find(item => item.id === state.caseId)?.name === ${JSON.stringify(CREATED_CASE)}
      && state.lastGraph.nodes.length === 0 && state.lastGraph.edges.length === 0`), 15000);
  });
  await viewportMatrix('graphLayout', page, `(() => {
    const graph = document.querySelector('#graphContainer')?.getBoundingClientRect();
    return graph && graph.width > 100 && graph.height > 80 && graph.left >= 0 && graph.top >= 0
      && graph.right <= innerWidth + 1 && graph.bottom <= innerHeight + 1
      && !!document.querySelector('#graphContainer canvas, #graphContainer svg');
  })()`, [`document.querySelector('[data-ribbon-proxy="btnImport"]')`, `document.querySelector('#btnImport2')`]);
  await check('minimalCssViewportScreenshot', async () => {
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: 960, height: 500, deviceScaleFactor: 1,
      mobile: false, screenWidth: 960, screenHeight: 500 }, page.sessionId);
    await evaluate(`new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))`);
    await settleAgent();
    if (config.screenshot) {
      const result = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: true, captureBeyondViewport: false }, page.sessionId);
      assert.ok(typeof result.data === 'string' && result.data.length < 24 * 1024 * 1024);
      const bytes = Buffer.from(result.data, 'base64');
      assert.ok(bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])));
      await fs.writeFile(config.screenshot, bytes, { flag: 'wx' });
    }
  });
  await runInstalledGraphJourney({ cdp, page, evaluate, clickElement, until, check, settleAgent,
    // test-windows-installer.ps1 seeds all four fields before the long journey.
    createdCase: CREATED_CASE, seedCase: SEED_CASE, seededLabels: true,
    captureGraph: config.screenshot ? () => check('installedGraphScreenshot', async () => {
      const result = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: true,
        captureBeyondViewport: false }, page.sessionId);
      assert.ok(typeof result.data === 'string' && result.data.length < 24 * 1024 * 1024);
      const bytes = Buffer.from(result.data, 'base64');
      assert.ok(bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])));
      await fs.writeFile(`${config.screenshot.slice(0, -4)}.graph.png`, bytes, { flag: 'wx' });
    }) : null,
  });
  stage = 'installedWorkbenchSave';
  await checkWorkbench(config, true);
  await check('installedReactWorkspaceOpened', async () => {
    // Which of the waits ran out, when each began, and what the page showed then (synthetic cases only).
    const entered=Date.now(),entryStep=name=>{report.workspaceEntryStep=name;(report.workspaceEntryTimes??={})[name]=Date.now()-entered;};
    try {
    entryStep('redirect');
    const enteringCase=await evaluate(`document.querySelector('#caseSelect').value`);
    assert.ok(typeof enteringCase==='string'&&/^\d+$/.test(enteringCase));
    // Public direct entry must redirect into the real host. Never render a
    // standalone React root or bypass the case-bound embedded bridge.
    await cdp.send('Page.navigate', { url:`${page.origin}/workspace/?case_id=${encodeURIComponent(enteringCase)}` }, page.sessionId);
    await readyDocument(`location.pathname==='/'&&new URLSearchParams(location.search).get('page')==='cases'
      &&new URLSearchParams(location.search).get('case_id')===${JSON.stringify(enteringCase)}
      &&document.querySelector('#caseSelect')?.value===${JSON.stringify(enteringCase)}&&(() => {
        const frame=document.querySelector('#casesFrame');if(!frame||frame.hidden)return false;
        const url=new URL(frame.src);return url.origin===location.origin&&url.pathname==='/workspace/'
          &&url.searchParams.get('embedded')==='1'&&url.searchParams.get('surface')==='cases'
          &&url.searchParams.get('case_id')===${JSON.stringify(enteringCase)};
      })()`);
    entryStep('case-list');
    await readyCases(`!!document.querySelector('.funds-trace .case-list')
      &&[...document.querySelectorAll('.case-item')].some(item=>item.getAttribute('aria-label')===${JSON.stringify(SEED_CASE)})`);
    await clickElement(`[...document.querySelectorAll('.case-item')].find(item=>item.getAttribute('aria-label')===${JSON.stringify(SEED_CASE)})`,page,{frame:true});
    entryStep('case-page');
    await readyCases(`document.querySelector('.workspace-heading h1')?.textContent === ${JSON.stringify(SEED_CASE)}
      && !!document.querySelector('.empty-state h3') && !document.querySelector('[role="alert"]')`);
    entryStep('host-case');
    await readyDocument(`(() => {
      const doc=document.querySelector('#casesFrame').contentDocument,select=document.querySelector('#caseSelect');
      return select.selectedOptions[0]?.textContent===${JSON.stringify(SEED_CASE)}
        &&doc.querySelector('.workspace-heading .description .mono')?.textContent===select.value
        &&doc.querySelector('.case-item[aria-pressed="true"]')?.getAttribute('aria-label')===${JSON.stringify(SEED_CASE)};
    })()`);
    report.workspaceEntry={publicRedirectPreservedCase:true,embeddedCasesSurface:true,caseSelectionLinked:true};
    entryStep('complete');
    } finally {
      report.workspaceEntryTimes.ended=Date.now()-entered;
      report.workspaceEntryPage=await evaluate(`(${readWorkspaceEntry.toString()})()`).catch(()=>null);
    }
    await startWorkspaceGraphEventObservation();
  });
  await viewportMatrix('reactWorkspaceLayout', page, `!!document.querySelector('.main-workspace[aria-label="资金流水面板"]')
    && document.querySelector('.workspace-heading h1')?.textContent === ${JSON.stringify(SEED_CASE)}
    && !document.querySelector('[role="alert"]')`, [
    `document.querySelector('.heading-actions .button.primary')`,
  ], [
    `document.querySelector('.empty-state .button.primary')`,
  ],{frame:true});
  await check('reactEmptyCaseImportEntry', async () => {
    await clickElement(`document.querySelector('.empty-state .button.primary')`,page,{frame:true});
    await readyCases(`!!document.querySelector('dialog[open].ft-import-dialog input[type="file"][aria-label="选择流水文件"]:not([disabled])')`);
    assert.equal(await evaluate(visibleControl(`[...document.querySelectorAll('dialog[open] button')].find(item => item.textContent.trim() === '选择文件')`,{frame:true})), true);
    assert.deepEqual(await evaluateCases(`(${readImportEntry.toString()})()`),
      {associated:true,drives:true,type:'file',formats:true,multiple:true,enabled:true});
    await clickElement(`document.querySelector('dialog[open] button[aria-label="关闭对话框"]')`,page,{frame:true});
    await readyCases(`!document.querySelector('dialog[open]')`);
  });
  await check('workspaceGraphLinkOpened', async () => {
    try {
    report.workspaceGraphStep='wait-enabled';
    await readyCases(`(() => {
      const button=[...document.querySelectorAll('.heading-actions button')].find(node=>node.textContent.trim()==='进入画图');
      return !!button && !button.disabled;
    })()`);
    report.workspaceGraphStep='click';
    await clickElement(`[...document.querySelectorAll('.heading-actions button')].find(node=>node.textContent.trim()==='进入画图')`,page,{frame:true});
    report.workspaceGraphStep='wait-ready';
    await readyDocument(`location.pathname === '/' && typeof state === 'object' && !state.graphLoading
      && state.graphInited && state.cases.find(item => item.id === state.caseId)?.name === ${JSON.stringify(SEED_CASE)}
      &&state.stats.flows===0&&state.lastGraph.nodes.length===0&&document.querySelector('#casesFrame').hidden
      &&document.querySelector('[data-nav-page="home"]').getAttribute('aria-current')==='page'`);
    report.workspaceGraphStep='complete';
    } finally {
      await finishWorkspaceGraphEventObservation(report.workspaceGraphStep!=='complete');
    }
  });
  await check('installedPersistentCaptionNavigation', async () => {
    report.titlebar.navigation = {sameShellTarget:true,caption:await titlebarProbe.read()};
  });
  await check('installedEmbeddedAnalysisCaseLinked', async () => {
    await clickElement(`document.querySelector('#navAnalysis')`);
    await readyDocument(`(() => {
      const frame=document.querySelector('#analysisFrame'),select=frame?.contentDocument?.querySelector('#caseSel');
      return frame&&!frame.hidden&&frame.contentDocument.readyState==='complete'
        &&document.querySelector('#navAnalysis').getAttribute('aria-current')==='page'
        &&select&&!select.disabled&&select.value===document.querySelector('#caseSelect').value
        &&frame.contentDocument.querySelector('#caseStats')?.textContent.includes('流水');
    })()`);
    await clickElement(`document.querySelector('[data-nav-page="home"]')`);
    await readyDocument(`document.querySelector('#analysisFrame').hidden&&!document.querySelector('#graphPage').inert
      &&!state.graphLoading&&state.graphInited&&state.cases.find(item=>item.id===state.caseId)?.name===${JSON.stringify(SEED_CASE)}`);
    report.titlebar.embeddedAnalysis={sameCase:true,returnedToGraph:true,...await titlebarProbe.checkBody(page)};
  });
  await check('analysisLinkClicked', async () => {
    // A floating Agent covers the right end of the toolbar (#290): settle it first, as after a viewport change.
    await evaluate(`new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))`);
    await settleAgent();
    await clickElement(`document.querySelector('#ribbonTab-trace')`);
    // #290 keeps the four algorithm links in the 追踪分析 menu. Record which step and why a control
    // was not usable, without page text, so a timeout names its cause.
    const why=selector=>`(() => { const node=document.querySelector(${JSON.stringify(selector)});
      if(!node)return 'missing'; if(node.disabled)return 'disabled';
      const r=node.getBoundingClientRect(),s=getComputedStyle(node);
      if(s.visibility!=='visible'||s.display==='none'||Number(s.opacity)===0)return 'hidden';
      if(r.width<16||r.height<16)return 'small';
      if(r.left<-1||r.top<-1||r.right>innerWidth+1||r.bottom>innerHeight+1)return 'outside';
      const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
      return hit&&(hit===node||node.contains(hit))?'ok':'covered:'+(hit?.id||hit?.tagName||'none'); })()`;
    const usable=async (step,selector)=>{
      report.analysisLink={step};
      await evaluate(`document.querySelector(${JSON.stringify(selector)})?.scrollIntoView({block:'nearest',inline:'nearest'})`);
      try { await until(()=>evaluate(visibleControl(`document.querySelector(${JSON.stringify(selector)})`)),5000); }
      catch(error) { report.analysisLink={step,reason:await evaluate(why(selector)).catch(()=>'unreadable'),
        menuOpen:await evaluate(`document.querySelector('#btnCaseAlgorithms')?.getAttribute('aria-expanded')`).catch(()=>null)}; throw error; }
    };
    await usable('menu-button','#btnCaseAlgorithms');
    await clickElement(`document.querySelector('#btnCaseAlgorithms')`);
    await usable('menu-item','[data-analysis-algorithm="paths"]');
    report.analysisLink={step:'click'};
    // Ctrl is a real CDP pointer modifier (bit 2), preserving the product's
    // explicit external-window path instead of synthesizing window.open().
    await clickElement(`document.querySelector('[data-analysis-algorithm="paths"]')`,page,{modifiers:2});
  });
  await check('installedAnalysisWindowAttached', async () => {
    analysisPage = await until(async () => {
      assert.ok(!primary.done && !instrumentationFailed);
      const { targetInfos } = await cdp.send('Target.getTargets');
      const pageCount = targetInfos.filter(target => target.type === 'page' && !titlebarTarget(target.url)).length;
      assert.ok(pageCount <= 2);
      if (pageCount !== 2) return false;
      const target = targetInfos.find(target => {
        if (target.type !== 'page' || target.targetId === page.targetId) return false;
        try { const url = new URL(target.url); return url.origin === page.origin && url.pathname === '/analysis'; }
        catch { return false; }
      });
      const session = target && sessions.get(target.targetId);
      return session?.ready ? { ...session, targetId: target.targetId, origin: page.origin } : false;
    }, 20000);
  });
  await check('installedAnalysisCaptionBoundToWindow', async () => {
    assert.notEqual(analysisPage.targetId,page.targetId,'TITLEBAR_ANALYSIS_BUSINESS_TARGET');
    analysisTitlebarPage = await until(async () => {
      const {targetInfos} = await cdp.send('Target.getTargets');
      assert.ok(targetInfos.some(value=>value.targetId===titlebarPage.targetId)
        && targetInfos.some(value=>value.targetId===page.targetId),'TITLEBAR_PRIMARY_TARGETS_LOST_DURING_ANALYSIS_OPEN');
      const captions=targetInfos.filter(value=>value.type==='page' && titlebarTarget(value.url) && value.targetId!==titlebarPage.targetId);
      assert.ok(captions.length<=1,'TITLEBAR_ANALYSIS_CAPTION_AMBIGUOUS');
      const target=captions[0],session=target && sessions.get(target.targetId);
      if(target) assert.ok(target.url===pathToFileURL(path.join(config.installRoot,'resources/app.asar/titlebar/index.html')).href,
        'TITLEBAR_ANALYSIS_CAPTION_FILE');
      return session?.ready ? {...session,targetId:target.targetId} : false;
    },10000);
    const probe = await createInstalledTitlebarProbe({cdp,target:analysisTitlebarPage,evaluate,until});
    report.titlebar.analysis = {...await probe.checkBody(analysisPage),targetSeparation:{distinctBodies:true,distinctCaptions:true,
      newAnalysisCaptionAfterOpen:true,primaryCaptionRetained:true},
      evidenceScope:'distinct-installed-renderer-targets-and-layout; window lifetime checked on close'};
  });
  await check('installedAnalysisLinkOpened', async () => {
    await readyDocument(`location.pathname === '/analysis' && !!document.querySelector('#panel')
      && !!document.querySelector('#results .analysis-empty') && !!document.querySelector('#caseSel')?.options.length
      && document.querySelector('#caseStats')?.textContent.includes('流水')`, analysisPage);
  });
  report.analysisWindowIcons = await check('installedAnalysisWindowIcon', () => windowIcons(config.installRoot, primary.child.pid, 2));
  await viewportMatrix('analysisLayout', analysisPage, `!!document.querySelector('#panel')
    && !!document.querySelector('#results .analysis-empty') && document.querySelector('#caseStats')?.textContent.includes('流水')`, [
    `document.querySelector('#caseSel')`, `document.querySelector('#backToGraph')`,
  ]);
  await check('analysisControlsReachable', async () => {
    await evaluate(`document.querySelector('#btnRun').scrollIntoView({ block: 'center' })`, analysisPage);
    assert.equal(await evaluate(visibleControl(`document.querySelector('#btnRun')`), analysisPage), true);
    report.titlebar.analysis.nativeClose=await nativeStartupWindow(config.installRoot,primary.child.pid,{action:'CaptionCloseForeground'});
    if(report.titlebar.analysis.nativeClose.status==='unavailable') {
      report.titlebar.analysis.nativeClose.fallback='window.close-on-owning-local-shell; not a native button click';
      // A successful close can destroy this execution context before its reply.
      await evaluate('window.close()',analysisTitlebarPage).catch(()=>{});
    } else {
      assert.equal(report.titlebar.analysis.nativeClose.interaction.CloseButtonClicked,true,'TITLEBAR_ANALYSIS_NATIVE_CLOSE_CLICK');
      assert.equal(report.titlebar.analysis.nativeClose.interaction.WindowClosedObserved,true,'TITLEBAR_ANALYSIS_NATIVE_CLOSE_OBSERVED');
    }
    await until(async () => {
      const { targetInfos } = await cdp.send('Target.getTargets');
      const alive=id=>targetInfos.some(target=>target.targetId===id);
      const lifetime={analysisBodyGone:!alive(analysisPage.targetId),analysisCaptionGone:!alive(analysisTitlebarPage.targetId),
        primaryBodyAlive:alive(page.targetId),primaryCaptionAlive:alive(titlebarPage.targetId)};
      report.titlebar.analysis.lifetimeCoupling=lifetime;
      assert.ok(lifetime.primaryBodyAlive && lifetime.primaryCaptionAlive,'TITLEBAR_PRIMARY_TARGET_LOST_ON_ANALYSIS_CLOSE');
      return lifetime.analysisBodyGone && lifetime.analysisCaptionGone;
    }, 10000);
  });
  await check('singleInstance', async () => {
    const second = boot(executable, config.installRoot, env, false);
    assert.deepEqual(await bounded(second.exited, 15000), { code: 0, signal: null });
    assert.ok(!primary.done);
    const { targetInfos } = await cdp.send('Target.getTargets');
    const pages = targetInfos.filter(target => target.type === 'page' && !titlebarTarget(target.url));
    assert.equal(pages.length, 1); assert.equal(pages[0].targetId, page.targetId);
    assert.equal(targetInfos.filter(target=>target.type==='page' && titlebarTarget(target.url)).length,1);
    await titlebarProbe.read();
    assert.equal(businessOrigin(pages[0].url), page.origin);
    assert.equal(await evaluate(`document.readyState === 'complete' && !!document.querySelector('#graphContainer')`), true);
  });
  let rememberedPresentation;
  if (!updateFixture) await check('installedPresentationUserResize', async () => {
    await cdp.send('Emulation.clearDeviceMetricsOverride', {}, page.sessionId);
    const initial = await nativeStartupWindow(config.installRoot, primary.child.pid);
    const scale = initial.scaleFactor, area = initial.workArea;
    const minimum = { width:Math.min(1280, area.width / scale), height:Math.min(720, area.height / scale) };
    const resized = await resizePresentationWindow(initial,
      options => nativeStartupWindow(config.installRoot, primary.child.pid, options), minimum);
    await evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
    const handle = await revealSidebarForResize();
    const right = handle.current + 20 <= handle.maximum;
    const delta = right ? 20 : -20, sidebarWidth = handle.current + delta;
    report.presentationMemory = { scope:'installed-EXE-native-window-edge-and-sidebar-pointer-drag; same-isolated-Windows-user',
      before:initial.electronWindow, changed:resized.electronWindow, scaleFactor:scale,
      changedSize:initial.electronWindow.width !== resized.electronWindow.width || initial.electronWindow.height !== resized.electronWindow.height,
      nativeUserResize:resized.interaction, expectedSidebarWidth:sidebarWidth };
    await cdp.send('Input.dispatchMouseEvent',
      {type:'mousePressed',x:handle.x,y:handle.y,button:'left',buttons:1,clickCount:1}, page.sessionId);
    await cdp.send('Input.dispatchMouseEvent',
      {type:'mouseMoved',x:handle.x+delta,y:handle.y,button:'left',buttons:1}, page.sessionId);
    await cdp.send('Input.dispatchMouseEvent',
      {type:'mouseReleased',x:handle.x+delta,y:handle.y,button:'left',buttons:0,clickCount:1}, page.sessionId);
    report.presentationMemory.sidebarReadback = await evaluate(`({width:document.querySelector('#left').getBoundingClientRect().width,
      saved:window.FundsDesktopPreferences.getItem('fund_sidebar_width')})`);
    await until(() => evaluate(`window.FundsDesktopPreferences.getItem('fund_sidebar_width') === '${sidebarWidth}'
      && Math.abs(document.querySelector('#left').getBoundingClientRect().width - ${sidebarWidth}) <= 1`), 5000);
    // Geometry is Main-owned; the renderer's public preference port cannot read it.
    assert.equal(await evaluate(`window.FundsDesktopPreferences.getItem('fund_window_state')`), null);
    rememberedPresentation = { bounds:Object.fromEntries(Object.entries(resized.electronWindow)
      .map(([key,value]) => [key, value / scale])), minimum, sidebarWidth };
    const savedNormal = await until(async () => {
      const current=readWindowState((await readPresentationPreferences(path.dirname(presentationPreferences.file))).saved.fund_window_state);
      // Main saves a native resize asynchronously. On a small work area
      // the whole gesture can be within the ordinary two-DIP tolerance.
      // Wait for a changed dimension to reflect the new size before
      // freezing the rectangle that maximize must then preserve exactly.
      const moved = current && ['width','height'].some(key => {
        const before = initial.electronWindow[key] / scale, after = rememberedPresentation.bounds[key];
        return Math.abs(current.bounds[key] - after) < Math.abs(current.bounds[key] - before);
      });
      return moved && current.maximized === false && ['x','y','width','height'].every(key =>
        Math.abs(current.bounds[key] - rememberedPresentation.bounds[key]) <= 2) ? current : false;
    },5000);
    // Freeze what Main actually persisted while restored. Subsequent maximize
    // must change only the flag, never replace this rectangle with screen size.
    rememberedPresentation.savedNormalBounds=Object.freeze({...savedNormal.bounds});
    report.presentationMemory.savedNormalBounds=rememberedPresentation.savedNormalBounds;
    report.presentationMemory.windowStateRendererReadable = false;
  });
  if (rememberedPresentation) await check('installedPresentationMaximizedBeforeClose', async () => {
    const maximized=await nativeStartupWindow(config.installRoot,primary.child.pid,{action:'CaptionMaximize'});
    assertNativeCaptionState(maximized,true);
    assertNativeMaximizedWindowBounds(maximized);
    await evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
    const caption=await titlebarProbe.checkBody(page,maximized);
    const persisted=await until(async () => {
      const raw=(await readPresentationPreferences(path.dirname(presentationPreferences.file))).saved.fund_window_state,current=readWindowState(raw);
      return current?.maximized === true ? raw : false;
    },5000);
    assertSavedPresentationWindow(persisted,rememberedPresentation.savedNormalBounds,true);
    report.presentationMemory.maximizedBeforeClose={native:maximized,caption,persistedNormalBoundsUnchanged:true};
  });
  await check('floatingAgentReopens', async () => {
    // Where the Agent cannot sit beside the workspace, the product folds it behind its edge tab on the
    // window size change; that tab, under a real pointer, brings it back floating inside the window.
    // Its docked width counts the query pane, so the pane is opened first at a width where both fit
    // (opening the pane alone never folds it), whatever the runner's own screen width is.
    const wide={width:1440,height:808,deviceScaleFactor:1,mobile:false,screenWidth:1440,screenHeight:808};
    try {
      await cdp.send('Emulation.setDeviceMetricsOverride',wide,page.sessionId);
      if (await evaluate(`document.querySelector('#btnSidebarToggle')?.getAttribute('aria-expanded') === 'false'`))
        await clickElement(`document.querySelector('#btnSidebarToggle')`);
      await until(()=>evaluate(`!document.getElementById('appShell').hasAttribute('data-agent-overlay')
        &&!document.getElementById('agentPreviewDock').hidden&&!document.getElementById('appShell').hasAttribute('data-agent-sliding')
        &&document.querySelector('#btnSidebarToggle')?.getAttribute('aria-expanded')==='true'`),10000);
      await cdp.send('Emulation.setDeviceMetricsOverride',{...wide,width:1024,height:676,screenWidth:1024,screenHeight:676},page.sessionId);
      await until(()=>evaluate(`document.getElementById('appShell').hasAttribute('data-agent-overlay')
        &&document.getElementById('agentPreviewDock').hidden&&!document.getElementById('agentPreviewReopen').hidden
        &&!document.getElementById('appShell').hasAttribute('data-agent-sliding')`),10000);
      assert.equal(agentFoldedByCheck,false,'AGENT_FOLDED_BY_CHECK_NOT_PRODUCT');
      await clickElement(`document.querySelector('#agentPreviewReopen')`);
      await until(()=>evaluate(`!document.getElementById('agentPreviewDock').hidden&&document.getElementById('appShell').hasAttribute('data-agent-overlay')
        &&!document.getElementById('appShell').hasAttribute('data-agent-sliding')`),10000);
      assert.equal(await evaluate(`document.getElementById('agentPreviewDock').getBoundingClientRect().right<=innerWidth+1
        &&document.documentElement.scrollWidth<=innerWidth+1`),true,'AGENT_OVERLAY_OUTSIDE_WINDOW');
    } finally {
      await cdp.send('Emulation.clearDeviceMetricsOverride',{},page.sessionId);
      // Leave the pointer over the canvas, which has no hover title, so no native tooltip window stays up.
      const rest=await evaluate(`(() => { const r=document.querySelector('#graphContainer')?.getBoundingClientRect();
        return r&&r.width>0?{x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2)}:{x:Math.round(innerWidth/2),y:Math.round(innerHeight/2)}; })()`);
      await cdp.send('Input.dispatchMouseEvent',{type:'mouseMoved',x:rest.x,y:rest.y,button:'none'},page.sessionId);
    }
  });
  await check('noPageExceptions', async () => {
    assert.ok(!instrumentationFailed); assert.equal(errorCount, 0);
  });
  stage = 'backendReleasedAfterClose';
  const waitForBackendRelease = await observeInstalledBackend(config.installRoot, primary, page.origin);
  if (updateFixture) report.updateCycle = await runInstalledUpdateJourney({
    fixture: updateFixture, primary, evaluate, clickElement, cdp, page, check, screenshot: config.screenshot,
  });
  await check('normalClose', async () => {
    if (rememberedPresentation) assert.equal(primary.done,false,'PRESENTATION_MAXIMIZED_NATIVE_CLOSE_REQUIRED');
    // Close the actual native caption button when the CI desktop supports real
    // pointer input. A fallback local window.close targets the owning root.
    if (!primary.done) {
      // A passing window of the process (a hover tooltip) may still be up: wait up to a few seconds
      // for exactly one visible window. One that stays fails below, as before.
      // Each wait records the windows seen; any extra one that is not a tooltip (a dialog, a second
      // Chromium window, another kind) is marked even if it then goes, so a brief second window shows.
      const waits=[];
      for (let attempt=0; attempt<5; attempt+=1) {
        const one=await nativeStartupWindow(config.installRoot,primary.child.pid,{}).then(()=>true,()=>false);
        if (one) break;
        const windows=report.startupNativeFailure?.ownedWindows?.windows??[];
        const kinds=windows.map(item=>item.kind);
        const main=kinds.indexOf('chromium-window');
        const extra=kinds.filter((kind,index)=>index!==main);
        waits.push({count:report.startupNativeFailure?.ownedWindows?.count??null,kinds,notTooltip:extra.some(kind=>kind!=='tooltip')});
        await delay(1000);
      }
      if (waits.length) report.normalCloseWindowWaits={waits,notTooltipSeen:waits.some(item=>item.notTooltip)};
      delete report.startupNativeFailure;
      try { report.titlebar.nativeClose = await nativeStartupWindow(config.installRoot,primary.child.pid,{action:'CaptionClose'}); }
      catch (error) {
        // Whether extra windows were passing (a tooltip, a menu) or stay: the same reading a second later.
        if (report.startupNativeFailure?.ownedWindows) {
          const first = report.startupNativeFailure;
          await delay(1000);
          await nativeStartupWindow(config.installRoot,primary.child.pid,{}).then(
            () => { first.ownedWindowsAfter1s = {count:1}; }, () => { first.ownedWindowsAfter1s = report.startupNativeFailure?.ownedWindows ?? null; });
          report.startupNativeFailure = first;
        }
        throw error;
      }
      if (rememberedPresentation) {
        assert.equal(report.titlebar.nativeClose.status,'passed','PRESENTATION_MAXIMIZED_NATIVE_CLOSE_REQUIRED');
        assert.equal(report.titlebar.nativeClose.interaction?.Before?.Maximized,true,'PRESENTATION_CLOSE_EXPECTED_MAXIMIZED');
        assert.equal(report.titlebar.nativeClose.interaction?.Before?.Minimized,false,'PRESENTATION_CLOSE_EXPECTED_VISIBLE');
      }
      if (report.titlebar.nativeClose.status==='unavailable') {
        report.titlebar.nativeClose.fallback='window.close-on-owning-local-shell; not a native button click';
        await evaluate('window.close()',titlebarPage).catch(() => {});
      } else {
        assert.equal(report.titlebar.nativeClose.interaction.CloseButtonClicked,true);
        assert.equal(report.titlebar.nativeClose.interaction.WindowClosedObserved,true);
      }
    }
    assert.deepEqual(await bounded(primary.exited, 30000), { code: 0, signal: null });
    assert.equal(errorCount, 0);
  });
  await check('backendReleasedAfterClose', waitForBackendRelease);
  if (rememberedPresentation) {
    await check('installedPresentationRestoredAfterRelaunch', async () => {
      cdp.close();
      const restarted = boot(executable, config.installRoot, env, true);
      const debugUrl = await until(() => { assert.ok(!restarted.done); return restarted.debugUrl; }, 30000);
      cdp = settleOnViewport(await connect(debugUrl));
      cdp.onEvent(message => {
        if (message.method === 'Runtime.exceptionThrown' || message.method === 'Inspector.targetCrashed'
          || message.method === 'Target.targetCrashed'
          || message.method === 'Runtime.consoleAPICalled' && message.params?.type === 'error') { errorCount += 1; reportPageFault(message); }
      });
      const targets = await until(async () => {
        assert.ok(!restarted.done);
        const {targetInfos} = await cdp.send('Target.getTargets');
        const body = targetInfos.find(value => value.type === 'page' && businessOrigin(value.url));
        const caption = targetInfos.find(value => value.type === 'page' && titlebarTarget(value.url));
        return body && caption ? {body,caption} : false;
      }, 90000);
      const attach = async target => {
        const {sessionId} = await cdp.send('Target.attachToTarget', {targetId:target.targetId,flatten:true});
        await cdp.send('Runtime.enable', {}, sessionId);
        await cdp.send('Page.enable', {}, sessionId);
        return {targetId:target.targetId,sessionId};
      };
      page = {...await attach(targets.body),origin:businessOrigin(targets.body.url)};
      titlebarPage = await attach(targets.caption);
      analysisPage = analysisTitlebarPage = null;
      await readyDocument(`!!document.querySelector('#graphContainer') && typeof state === 'object'
        && !state.graphLoading && state.graphInited`);
      const expected = rememberedPresentation;
      const probe = await createInstalledTitlebarProbe({cdp,target:titlebarPage,evaluate,until});
      await check('installedPresentationMaximizedAfterRelaunch',async () => {
        const maximized=await nativeStartupWindow(config.installRoot,restarted.child.pid);
        assertNativeMaximizedWindowBounds(maximized);
        assertSavedPresentationWindow((await readPresentationPreferences(path.dirname(presentationPreferences.file))).saved.fund_window_state,
          expected.savedNormalBounds,true);
        report.presentationMemory.maximizedAfterRelaunch={native:maximized,
          caption:await probe.checkBody(page,maximized),sameUserRestart:true};
      });
      stage='installedPresentationRestoredAfterRelaunch';
      const restored = await nativeStartupWindow(config.installRoot,restarted.child.pid,{action:'CaptionRestore'});
      assertNativeCaptionState(restored,false);
      assertNativeWindowBounds(restored, {...expected.bounds,minWidth:expected.minimum.width,minHeight:expected.minimum.height});
      for (const key of ['x','y']) assert.ok(Math.abs(restored.electronWindow[key] / restored.scaleFactor - expected.bounds[key]) <= 2,
        'PRESENTATION_NATIVE_POSITION_RESTORED');
      await revealSidebarForResize();
      await until(() => evaluate(`window.FundsDesktopPreferences.getItem('fund_sidebar_width') === '${expected.sidebarWidth}'
        && Math.abs(document.querySelector('#left').getBoundingClientRect().width - ${expected.sidebarWidth}) <= 1`), 5000);
      const persisted=await until(async () => {
        const raw=(await readPresentationPreferences(path.dirname(presentationPreferences.file))).saved.fund_window_state,current=readWindowState(raw);
        return current?.maximized === false ? raw : false;
      },5000);
      assertSavedPresentationWindow(persisted,expected.savedNormalBounds,false);
      report.presentationMemory.restored = { native:restored.electronWindow,scaleFactor:restored.scaleFactor,
        nativeRestore:restored.interaction,persistedNormalBoundsUnchanged:true,
        sidebarWidth:await evaluate(`document.querySelector('#left').getBoundingClientRect().width`),
        caption:await probe.checkBody(page,restored),sameUserRestart:true };
      await checkWorkbench(config, false);
      const waitForRestartedBackendRelease = await observeInstalledBackend(config.installRoot, restarted, page.origin);
      await evaluate('window.close()', titlebarPage).catch(() => {});
      assert.deepEqual(await bounded(restarted.exited, 30000), {code:0,signal:null});
      assert.equal(errorCount, 0);
      await waitForRestartedBackendRelease();
    });
  }
  report.status = 'passed';
})().catch(async error => {
  report.status = 'failed'; report.failedCheck = stage; process.exitCode = 1;
  report.failure=safeInstalledFailure(error);
  if (stage==='workspaceGraphLinkOpened') {
    try {
      const value=await bounded(evaluate(`(${readWorkspaceGraphDiagnostic.toString()})(${JSON.stringify(SEED_CASE)})`),3000);
      const keys=['pathHome','documentComplete','statePresent','graphPresent','graphLoadingFalse','graphInited',
        'caseNameStrictMatch','caseNameCoercedMatch','caseSelectorMatches','flowsZeroStrict','flowsZeroCoerced','nodesEmpty','edgesEmpty',
        'casesFramePresent','casesFrameHidden','graphPageActive','homeCurrent','layoutIdle','historyIdle'];
      if (!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).length!==keys.length) throw new Error('WORKSPACE_DIAGNOSTIC_INVALID');
      const projection={available:true};
      for (const key of keys) {
        if (!Object.hasOwn(value,key)) throw new Error('WORKSPACE_DIAGNOSTIC_INVALID');
        const item=value[key];
        if (item!==null&&typeof item!=='boolean') throw new Error('WORKSPACE_DIAGNOSTIC_INVALID');
        projection[key]=item;
      }
      report.workspaceGraphDiagnostic=projection;
    } catch { report.workspaceGraphDiagnostic={available:false}; }
  }
  if (/^(STARTUP|TITLEBAR)_[A-Z0-9_]{1,80}$/.test(error?.message || '')) {
    report.startupFailure = error.message;
    // These two projections contain only this helper's bounded numeric DOM
    // geometry / frame samples, never protocol errors, URLs or request data.
    if (error.startupLayout) report.startupLayoutFailure = error.startupLayout;
    if (error.startupObservation) report.startupObservationFailure = error.startupObservation;
    if (error.titlebarFailure) report.titlebarFailure = safeTitlebarFailure(error.titlebarFailure);
  }
  if (updateFixture) {
    let errorCode = 'UNAVAILABLE';
    // Read the published status only; do not inspect Main or request headers.
    try {
      const status = await evaluate('window.FundsDesktopUpdates.state()');
      if (FAILURE_CODES.includes(status?.errorCode) || status?.errorCode === 'UNKNOWN') errorCode = status.errorCode;
    } catch {}
    const local = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local');
    const cache = path.join(local, 'fundstrace-updater');
    report.updateFixtureDiagnostics = { ...updateFixture.requests, waitingFor: updateFixture.waitingFor || 'initial',
      lastPhase: updateFixture.lastPhase || 'not-started', errorCode,
      cacheUnderOwnProfile: within(os.homedir(), cache),
      cacheDirectoryPresent: await fs.stat(cache).then(value => value.isDirectory(), () => false),
      cachePendingPresent: await fs.stat(path.join(cache, 'pending')).then(value => value.isDirectory(), () => false),
    };
  }
  const detail = safeJourneyFailure(error) || (['UPDATE_DIALOG_TIMEOUT','UPDATE_DIALOG_FAILED','UPDATE_JOURNEY_TIMEOUT'].includes(error?.message)
    ? { step: 'update', kind: error.message } : null);
  if (detail) report.failureDetail = detail;
  if (productionUpdate) {
    const codes = ['ERR_ASSERTION', 'ECONNRESET', 'ETIMEDOUT', 'ENOTFOUND', 'EAI_AGAIN', 'ENOENT',
      'ECONNREFUSED', 'CERT_HAS_EXPIRED', 'UNABLE_TO_VERIFY_LEAF_SIGNATURE'];
    const kinds = ['UPDATE_JOURNEY_TIMEOUT', 'UPDATE_DIALOG_TIMEOUT', 'UPDATE_DIALOG_FAILED'];
    report.productionFailure = { code: codes.includes(error?.code) ? error.code : 'UNKNOWN',
      kind: kinds.includes(error?.message) ? error.message : 'UNCLASSIFIED' };
    try {
      const value = await evaluate('window.FundsDesktopUpdates.state()');
      report.productionFailure.updatePhase = ['idle','checking','available','downloading','error','ready','installing','current'].includes(value?.phase) ? value.phase : 'unknown';
      report.productionFailure.updateErrorCode = FAILURE_CODES.includes(value?.errorCode) ? value.errorCode : 'UNKNOWN';
    } catch { /* The old renderer may already have exited normally. */ }
  }
}).finally(async () => {
  await finishWorkspaceGraphEventObservation();
  // Best effort graceful close, then only handles spawned above. No process-name
  // discovery, user-data removal, or termination of unrelated installations.
  if (cdp && owned.some(instance => !instance.done)) {
    await releaseStartupInspection();
    if (analysisTitlebarPage || analysisPage) await cdp.send('Page.close', {}, (analysisTitlebarPage||analysisPage).sessionId, 3000).catch(() => {});
    if (titlebarPage || page) await cdp.send('Page.close', {}, (titlebarPage||page).sessionId, 3000).catch(() => {});
    await Promise.all(owned.filter(instance => !instance.done).map(instance => bounded(instance.exited, 5000).catch(() => {})));
  }
  cdp?.close();
  if (updateFixture) await updateFixture.close();
  for (const instance of owned) {
    if (!instance.done) {
      instance.child.kill();
      await bounded(instance.exited, 10000).catch(() => { report.status = 'failed'; report.failedCheck = 'ownedProcessCleanup'; process.exitCode = 1; });
    }
  }
  if (presentationPreferences?.restore) {
    try {
      await restorePresentationPreferences(presentationPreferences);
      report.checks.isolatedPresentationPreferencesRestored = true;
    } catch {
      if (report.status !== 'failed') report.failedCheck = 'isolatedPresentationPreferencesCleanup';
      report.checks.isolatedPresentationPreferencesRestored = false;
      report.status = 'failed'; process.exitCode = 1;
    }
  }
  if (reportOwned) {
    report.mainProcessErrorMarkers={objectDestroyed:false,javascriptErrorInMainProcess:false,uncaughtException:false};
    for(const instance of owned) for(const [key,value] of Object.entries(instance.mainErrors.snapshot())) {
      report.mainProcessErrorMarkers[key] ||= value;
    }
    if(report.status==='passed' && Object.values(report.mainProcessErrorMarkers).some(Boolean)) {
      report.status='failed';report.failedCheck='noMainProcessErrors';process.exitCode=1;
    }
    try { await fs.writeFile(reportPath, `${JSON.stringify(report, null, 2)}\n`, 'utf8'); }
    catch { report.status = 'failed'; report.failedCheck = 'safeReport'; process.exitCode = 1; }
  }
  if (report.status === 'passed') process.stdout.write(`${JSON.stringify(report)}\n`);
  else process.stderr.write(`${report.failedCheck} failed.\n`);
}).catch(() => {
  process.stderr.write('ownedProcessCleanup failed.\n'); process.exitCode = 1;
});
