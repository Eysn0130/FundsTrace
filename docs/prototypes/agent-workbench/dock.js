// Shared by the desktop gateway and the disposable synthetic preview.
(() => {
  'use strict';
  const demoCase = document.currentScript.dataset.demoCase;
  // Live mode: the desktop gateway serves this panel and one isolated Harness per case.
  const live = document.currentScript.dataset.harness === 'live' && window.FundsAgentWorkbench;
  // A failed iframe navigation can fire load with a browser error page.
  // Only a document still accessible to this origin can receive case data.
  const panelOf = frame => frame?.contentDocument?.defaultView?.agentPreviewPanel;
  const base = new URL('.', document.currentScript.src).pathname;
  let harnessCase = null, harnessPath = null, stopFonts = () => {};
  // One Harness binding per window: the case's conversation, file view and managers share it.
  // The installed app may still be unpacking the Harness (first use): everything that opens one waits for it here.
  // onProgress sees {state:'preparing'|'idle', done, total}; a failure rejects with its reason code.
  function runtimeReady(onProgress) {
    const api = window.FundsRuntimeState;
    if (!live || !api) return Promise.resolve();
    return new Promise((resolve, reject) => {
      let settled = false, stop = () => {};
      const look = state => {
        if (settled) return;
        if (!state || state.state === 'ready' || state.state === 'off') { settled = true; stop(); resolve(); return; }
        if (state.state === 'failed') { settled = true; stop(); reject(Object.assign(Error('RUNTIME_FAILED'), {reason: state.reason || '', advice: state.advice})); return; }
        onProgress?.(state);
      };
      stop = api.subscribe(look);
      api.get().then(look, () => { if (!settled) { settled = true; stop(); resolve(); } });
    });
  }
  // A tree in use can still fail its background full check (runtime-unpack.cjs, a later start): the open
  // conversation keeps working, new opens are refused, and the next start unpacks it afresh. Said once, in the app's
  // own notice; nothing else changes on screen.
  if (live && window.FundsRuntimeState?.subscribe) {
    let wasReady = false, told = false;
    window.FundsRuntimeState.subscribe(state => {
      if (state?.state === 'ready') wasReady = true;
      else if (state?.state === 'failed' && wasReady && !told) {
        told = true;
        window.FundsFeedback?.notify({scope: caseContext(), severity: 'warning', title: 'Agent 组件校验未通过',
          detail: '当前对话可继续使用；重新打开应用会自动修复。', dedupeKey: 'agent-runtime-recheck'});
      }
    });
    // Main sends only changes: a window that opens (or reloads) after the tree became ready learns it here.
    window.FundsRuntimeState.get().then(state => { if (state?.state === 'ready') wasReady = true; }, () => {});
  }
  function harnessFor(caseId) {
    if (harnessCase === caseId) return harnessPath;
    // Both preparation and the Host start can outlive this claim, even on a return to the same case.
    harnessCase = caseId;
    const claim = harnessPath = runtimeReady().then(async () => {
      if (harnessPath !== claim) throw Error('Superseded');
      const path = await window.FundsAgentWorkbench.open(caseId);
      if (harnessPath !== claim || !path) throw Error('Superseded');
      if (path.unprotected !== undefined) throw Object.assign(Error('RUNTIME_FAILED'), {reason: 'data_unprotected', advice: path.unprotected});
      return path;
    });
    claim.catch(() => { if (harnessPath === claim) { harnessCase = null; harnessPath = null; } });
    return claim;
  }
  const settingsOrigin = document.currentScript.dataset.dshSettingsOrigin;
  const sectionNames={plugins:'插件管理',schedules:'自动化'};
  let conversationPreferences=Object.freeze({});
  function syncConversationPreferences(){
    const service=window.FundsConversationSettings;
    if(!service)return;
    conversationPreferences=service.preferences();
    for(const f of frames.values())panelOf(f)?.preferences?.(conversationPreferences);
    featureFrame?.contentDocument?.defaultView?.agentFeatures?.refreshInventory?.();
  }
  const managementFrame=(container,mode,onClose,onPlugins)=>{
    // Live: the case's own Harness frame (same gateway origin). Paired preview: a separate loopback Web Host.
    const frameOrigin = live ? location.origin : settingsOrigin;
    if (!live) {
      if (!settingsOrigin) throw new Error('未配置 DSH Web 宿主');
      const allowed = new URL(settingsOrigin);
      if (allowed.origin !== settingsOrigin || allowed.protocol !== 'http:' || allowed.hostname !== '127.0.0.1' || !allowed.port || allowed.origin === location.origin) throw new Error('无效的 DSH 管理地址');
    }
    const owner = container.ownerDocument, frame = owner.createElement('iframe');
    frame.className='fta-agent-settings-frame'; frame.title=sectionNames[mode];
    frame.referrerPolicy='origin'; frame.inert=true;frame.style.visibility='hidden';
    frame.sandbox='allow-scripts allow-same-origin allow-forms allow-downloads allow-popups allow-popups-to-escape-sandbox';
    const opening=live?harnessFor(scope().caseId):Promise.resolve(settingsOrigin+'/');
    const status=owner.createElement('p');
    status.className='ft-loading-mark';status.setAttribute('role','status');
    const label=owner.createElement('span');
    label.textContent='循迹正在打开'+sectionNames[mode]+'…';
    status.append(label);
    const unavailable=()=>{
      status.className='fta-description';
      status.textContent=sectionNames[mode]+'暂时不可用。';
      status.hidden=false;
    };
    const timeout=setTimeout(unavailable,9000);
    opening.then(path=>{if(frame.isConnected)frame.src=path+'#fundstrace-'+mode},unavailable);
    function appearance(){
      const probe=owner.createElement('span');probe.hidden=true;container.append(probe);
      const colors={};
      for(const key of ['surface-raised','surface-input','surface-control','text-primary','text-subtle','accent','action-fill','action-on','selection-surface','border','focus-ring']){
        probe.style.color='var(--'+key+')';colors[key]=owner.defaultView.getComputedStyle(probe).color;
      }
      probe.remove();
      frame.contentWindow?.postMessage({type:'fundstrace:surface-theme',theme:document.documentElement.dataset.ftTheme,colors},frameOrigin);
    }
    const recipient=owner.defaultView;
    function receive(event){
      if(event.origin!==frameOrigin||event.source!==frame.contentWindow)return;
      switch(event.data?.type){
        case 'fundstrace-settings:ready':clearTimeout(timeout);status.hidden=true;frame.inert=false;frame.style.visibility='visible';appearance();break;
        case 'fundstrace-settings:unavailable':frame.inert=true;frame.style.visibility='hidden';clearTimeout(timeout);unavailable();break;
        case 'fundstrace-settings:close':onClose();break;
        case 'fundstrace-settings:plugins':onPlugins();break;
      }
    }
    recipient.addEventListener('message',receive);recipient.addEventListener('funds-appearance-change',appearance);
    container.replaceChildren(status,frame);
    return ()=>{clearTimeout(timeout);recipient.removeEventListener('message',receive);recipient.removeEventListener('funds-appearance-change',appearance);container.replaceChildren()};
  };
  const requested = new URLSearchParams(location.search).get('navDesign');
  const reviewSession = ['list', 'rail', 'case', 'approved'].includes(requested);
  const frameKey = ({caseId,canvasId}) => reviewSession ? caseId : caseId+'/'+canvasId;
  const botPort = reviewSession ? 0 : Number(document.currentScript.dataset.botPort) || 0;
  const shell = document.getElementById('appShell');
  const cases = document.getElementById('caseSelect');
  const canvases = document.getElementById('canvasSel');
  const dock = document.createElement('aside');
  dock.id = 'agentPreviewDock';
  if (new URLSearchParams(location.search).get('preview') === 'compact-minimum') dock.dataset.minimum = '';
  dock.setAttribute('aria-label', 'Agent 工作台');
  shell.append(dock);

  // Told when the window crosses the width that fits the Agent beside the workspace (below).
  let layoutChanged = null;
  const setDockHidden = installDockSplitter();
  function installDockSplitter() {
    const rail = document.getElementById('appRail');
    const workspace = document.getElementById('workspace');
    const { minimumDockedWidth } = window.FundsWorkspaceShell.mount();
    const edge = document.createElement('div');
    edge.id = 'agentPreviewSplitter';
    edge.tabIndex = 0;
    edge.setAttribute('role', 'separator');
    edge.setAttribute('aria-orientation', 'vertical');
    edge.setAttribute('aria-label', 'Agent 工作台宽度');
    edge.setAttribute('aria-controls', dock.id);
    edge.setAttribute('aria-description', '左右方向键调整宽度，Shift 加大步长，Home 和 End 到达两端。回车切换宽度，最窄处继续右拖可收起，Esc 取消拖动。');
    edge.innerHTML = '<span class="splitter-grip" aria-hidden="true"><svg viewBox="0 0 18 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="m6.5 5-3 3 3 3"/><path d="m11.5 5 3 3-3 3"/></svg></span>';
    shell.insertBefore(edge, dock);

    const minimum = 320;
    const readingWidth = 460;
    const start = dock.hasAttribute('data-minimum') ? minimum : null;
    const preferred = {split:start, overlay:start};
    let layout;
    let lastWide = readingWidth;
    let lower, upper, initialWidth, shown;
    let drag = null;
    let frame = 0;
    let suppressClick = false;

    function paint() {
      const width = Math.min(upper, Math.max(lower, preferred[layout] ?? initialWidth));
      shell.style.setProperty('--agent-pane-width', width + 'px');
      edge.setAttribute('aria-valuenow', String(width));
      edge.setAttribute('aria-valuetext', width + ' 像素');
      edge.dataset.limit = width === lower ? 'min' : width === upper ? 'max' : '';
      shown = width;
    }
    function measure(reason) {
      const inset = parseFloat(getComputedStyle(shell).getPropertyValue('--app-page-inset')) || 0;
      const available = Math.max(0, shell.clientWidth - rail.offsetWidth - 2 * inset);
      const sideQuery = !workspace.classList.contains('sidebar-collapsed') && workspace.dataset.workspaceView !== 'split';
      const keepLeft = sideQuery ? minimumDockedWidth : 400;
      const overlay = available < minimum + keepLeft;
      const nextLayout = overlay ? 'overlay' : 'split';
      const maxWidth = Math.min(660, overlay ? available : available - keepLeft);
      if (drag && (nextLayout !== layout || maxWidth !== upper)) finish(true);
      // Opening the left query must not also widen the Agent over that query.
      if (layout === 'split' && overlay) preferred.overlay = shown;
      const crossed = nextLayout !== layout;
      layout = nextLayout;
      // Only startup and window size changes fold or reopen it, never opening or closing the query pane.
      // At a fitting width every such change is told, so an Agent folded for want of room opens again
      // even when the query pane, not the window, is what made it fit.
      if (reason !== 'pane' && (crossed || !overlay)) queueMicrotask(() => layoutChanged?.(overlay));
      shell.toggleAttribute('data-agent-overlay', overlay);
      upper = maxWidth;
      lower = Math.min(minimum, upper);
      initialWidth = overlay ? 390 : Math.min(530, Math.round(shell.clientWidth * .3));
      edge.setAttribute('aria-valuemin', String(lower));
      edge.setAttribute('aria-valuemax', String(upper));
      edge.hidden = dock.hidden; // A pane at its only available width can still be pulled closed.
      paint();
    }
    function moveTo(width) {
      const next = Math.min(upper, Math.max(lower, Math.round(width)));
      if (shown === next) return;
      preferred[layout] = next;
      paint();
    }
    function toggleWidth() {
      if (shown > lower) {
        lastWide = shown;
        moveTo(lower);
      } else {
        moveTo(lastWide);
      }
    }
    function flushDrag() {
      frame = 0;
      if (!drag?.moved) return;
      const size = drag.width + drag.x - drag.latest;
      drag.fold = window.FundsWorkspaceShell.showFoldIntent(edge, lower - size);
      moveTo(size);
    }
    function finish(cancelled) {
      if (!drag) return;
      cancelAnimationFrame(frame);
      if (cancelled) {
        preferred[layout] = drag.preference;
        paint();
      } else {
        flushDrag();
      }
      suppressClick = cancelled || drag.moved;
      const {id, fold, preference} = drag;
      drag = null;
      frame = 0;
      window.FundsWorkspaceShell.showFoldIntent(edge, 0);
      shell.removeAttribute('data-agent-dragging');
      if (edge.hasPointerCapture(id)) edge.releasePointerCapture(id);
      if (fold && !cancelled && !dock.hidden && current) {
        window.agentPreviewDock.fold(current.contentWindow);
        preferred[layout] = preference;
      }
    }

    edge.addEventListener('pointerdown', event => {
      if (drag || !event.isPrimary || event.button !== 0 || edge.hidden || workspace.classList.contains('is-resizing')) return;
      edge.focus({preventScroll:true});
      edge.setPointerCapture(event.pointerId);
      drag = {id:event.pointerId, x:event.clientX, latest:event.clientX, width:shown, preference:preferred[layout], moved:false};
      suppressClick = false;
      shell.setAttribute('data-agent-dragging', '');
      event.preventDefault();
    });
    edge.addEventListener('pointermove', event => {
      if (drag?.id !== event.pointerId) return;
      drag.latest = event.clientX;
      if (Math.abs(drag.x - drag.latest) >= 3) drag.moved = true;
      if (drag.moved && !frame) frame = requestAnimationFrame(flushDrag);
    });
    edge.addEventListener('pointerup', event => {
      if (drag?.id !== event.pointerId) return;
      drag.latest = event.clientX;
      if (Math.abs(drag.x - drag.latest) >= 3) drag.moved = true;
      finish(false);
    });
    for (const type of ['pointercancel','lostpointercapture']) {
      edge.addEventListener(type, event => { if (drag?.id === event.pointerId) finish(true); });
    }
    window.addEventListener('blur', () => finish(true));
    edge.addEventListener('click', event => {
      if (!suppressClick || event.detail === 0) toggleWidth();
      suppressClick = false;
    });
    window.addEventListener('keydown', event => {
      if (event.key === 'Escape' && drag && !event.isComposing) {
        event.preventDefault(); event.stopImmediatePropagation(); finish(true);
      }
    }, true);
    edge.addEventListener('keydown', event => {
      if (drag || event.isComposing || event.altKey || event.metaKey || event.ctrlKey) return;
      const step = event.shiftKey ? 64 : 16;
      switch (event.key) {
        case 'ArrowLeft': moveTo(shown + step); break;
        case 'ArrowRight': moveTo(shown - step); break;
        case 'Home': moveTo(lower); break;
        case 'End': moveTo(upper); break;
        case 'Enter':
        case ' ': if (!event.repeat) toggleWidth(); break;
        default: return;
      }
      event.preventDefault();
    });
    const observer = new ResizeObserver(measure);
    observer.observe(shell);
    observer.observe(rail);
    new MutationObserver(() => measure('pane')).observe(workspace, {attributes:true, attributeFilter:['class','data-workspace-view']});
    measure();
    let transition = 0;
    return hidden => {
      finish(true);
      const current = ++transition;
      shell.setAttribute('data-agent-sliding', '');
      dock.inert = hidden;
      dock.hidden = hidden;
      measure();
      // Keep logical visibility immediate for the frame and its shortcuts.
      // Only the fold button animates. Dragging and ordinary resizes track 1:1.
      const slides = dock.getAnimations().filter(animation => animation.transitionProperty);
      Promise.allSettled(slides.map(slide => slide.finished)).then(() => {
        if (current === transition) shell.removeAttribute('data-agent-sliding');
      });
    };
  }

  const reopen = document.createElement('button');
  reopen.type = 'button';
  reopen.id = 'agentPreviewReopen';
  reopen.title = '展开 Agent';
  reopen.setAttribute('aria-label', '展开 Agent');
  reopen.setAttribute('aria-controls', dock.id);
  reopen.innerHTML = '<img class="ui-icon" src="/static/ui-icons/layout-sidebar-left-expand.svg" alt=""><span>Agent</span>';
  reopen.hidden = true;
  const caption = document.getElementById('browserCaption');
  caption.append(reopen);

  let current = null;
  let featureFrame = null;
  const frames = new Map();
  let searchDialog,searchOpening=false,searchIntent=0;
  const searchCases=()=>Array.from(cases.options).filter(option=>option.value&&!option.disabled).map(option=>[option.value,option.text]);
  // Only the synthetic shell has example sessions without a DSH journal. Remember
  // their UI lifecycle per case incarnation so reload cannot recreate a removed seed.
  const recordPrefix='fundstrace.preview.conversations.v1/';
  function caseStamp(id){return state.cases.find(c=>String(c.id)===id)?.created_at}
  function previewRows(){
    const rows=[];
    for(let i=0;i<localStorage.length;i++){
      const key=localStorage.key(i);
      if(!key?.startsWith(recordPrefix))continue;
      const row=JSON.parse(localStorage.getItem(key));
      if(caseStamp(row.caseId)&&row.created===caseStamp(row.caseId))rows.push(row);
    }
    return rows;
  }
  function writePreview(row){
    if(!caseStamp(row.caseId)||row.created!==caseStamp(row.caseId))throw Error('案件已变化');
    localStorage.setItem(recordPrefix+JSON.stringify([row.caseId,row.created,row.key,row.seedKey||row.id]),JSON.stringify(row));
  }
  function frameFor(sender){
    const frame=[...frames.values()].find(f=>f.contentWindow===sender);
    if(!frame||!caseStamp(frame.dataset.caseId))throw Error('会话已关闭');
    return frame;
  }
  function archivalEvent(){window.dispatchEvent(new Event('funds:archives-changed'))}
  window.addEventListener('storage',e=>{
    if(e.storageArea!==localStorage||!e.key?.startsWith(recordPrefix)||!e.newValue)return;
    const row=JSON.parse(e.newValue);
    if(row.created!==caseStamp(row.caseId))return;
    panelOf(frames.get(row.key))?.navigation?.restoreRecord(row);
    archivalEvent();
    window.dispatchEvent(new CustomEvent('funds:history-workspace',{detail:row.caseId}));
  });
  function searchAvailable(sender){
    return current?.contentWindow===sender&&!dock.hidden&&!current.hidden&&current.dataset.key===frameKey(scope());
  }
  async function openSearchTarget(hit){
    const intent=++searchIntent;
    try{
      const offered=()=>searchCases().some(([id])=>id===hit.caseId);
      if(!offered())throw Error();
      const before=caseContext(),switching=String(before.caseId)!==hit.caseId;
      const generation=before.generation+(switching?1:0);
      if(switching&&!await openManagedCase(hit.caseId,before))return false;
      if(intent!==searchIntent||!offered()||scope().caseId!==hit.caseId||caseContext().generation!==generation)return false;
      if(hit.history){
        const {openTranscript}=await import('/static/session-history.js');
        const stillCurrent=()=>intent===searchIntent&&caseContext().generation===generation&&scope().caseId===hit.caseId&&!dock.hidden&&!current?.hidden;
        if(!stillCurrent())return false;
        return await openTranscript(hit,{anchor:dock,current:stillCurrent,validView:()=>caseContext().generation===generation&&scope().caseId===hit.caseId&&!dock.hidden&&!current?.hidden,restore:()=>panelOf(current)?.navigation?.focusSearch()});
      }
      if(hit.canvasId!=null && scope().canvasId!==hit.canvasId){
        if(canvases.disabled||!Array.from(canvases.options).some(o=>!o.disabled&&o.value===hit.canvasId))throw Error();
        canvases.value=hit.canvasId;
        await canvases.onchange({target:canvases});
      }
      if(intent!==searchIntent||caseContext().generation!==generation||scope().caseId!==hit.caseId||(hit.canvasId!=null&&scope().canvasId!==hit.canvasId))return false;
      if(hit.type==='project'||hit.type==='page'||hit.batchId){
        if(!await window.FundsAppNavigation.showHomeAndWait()||intent!==searchIntent||caseContext().generation!==generation)return false;
      }
      if(hit.type==='project'||hit.type==='page')return true;
      if(hit.batchId){
        document.getElementById('workspace').fundsWorkspaceShell?.setSidebarCollapsed(false);
        await switchTab('batches');if(intent!==searchIntent||caseContext().generation!==generation)return false;
        const row=document.querySelector('#batchList [data-batch-id="'+CSS.escape(hit.batchId)+'"] button');
        if(!row)throw Error();
        row.focus();return true;
      }
      const frame=current;
      if(!frame||!searchAvailable(frame.contentWindow))return false;
      // A newly visited case creates its panel asynchronously.
      if(!panelOf(frame)?.navigation){
        await new Promise((resolve,reject)=>{
          const ready=e=>{if(e.detail===frame){cleanup();resolve()}};
          const timeout=setTimeout(()=>{cleanup();reject(Error())},8000);
          function cleanup(){clearTimeout(timeout);window.removeEventListener('funds-search-panel-ready',ready)}
          window.addEventListener('funds-search-panel-ready',ready);
        });
      }
      if(intent!==searchIntent||current!==frame||!searchAvailable(frame.contentWindow)||caseContext().generation!==generation)return false;
      if(!panelOf(frame)?.navigation?.openRecord(hit))throw Error();
      return true;
    }catch{if(intent===searchIntent)toast('搜索结果已不可用，请重新搜索。','warn');return false}
  }

  function scope() {
    const {caseId, canvasId} = caseContext();
    return {caseId: String(caseId), canvasId: String(canvasId || 0)};
  }
  function options(select) {
    return Array.from(select.options, option => [option.value, option.text]);
  }
  function publish() {
    if (!current) return;
    const binding = scope();
    panelOf(current)?.bind(binding, options(cases), options(canvases));
  }
  // A fold changes presentation only. A new graph generation, revision or
  // Session ends the old grant synchronously, even if this panel is reused.
  let lastQuery = null, queryGeneration = null;
  function syncQuery() {
    if (!live || !window.FundsAgentWorkbench.bindCanvas) return;
    const {caseId, canvasId} = scope();
    const {generation, canvasGeneration} = caseContext();
    const session = current?.dataset.caseId === caseId && current.dataset.canvasId === canvasId
      && current.contentDocument?.defaultView?.FundsLiveQuery?.();
    const revision = state.lastGraph?.analysis_revision;
    const next = session && revision && caseStamp(caseId) === session.created
      ? {path:session.path, sessionId:session.id, caseId, canvasId, generation, canvasGeneration, revision} : null;
    if (JSON.stringify(next) === JSON.stringify(lastQuery)) return;
    queryGeneration = window.FundsAgentWorkbench.bindCanvas(next || {path:lastQuery.path});
    lastQuery = next;
  }
  function bind() {
    const {caseId, canvasId} = scope();
    const key = frameKey({caseId,canvasId});
    if (current?.dataset.key !== key) {
      if(searchDialog?.open)searchDialog.close();
      // A panel can still be loading before either it or the files page has claimed a Host.
      // Retire it before removal can run pagehide. Keep this case's other canvases mounted.
      if (live) {
        for (const [k, frame] of frames) {
          if (frame.dataset.caseId === caseId) continue;
          frames.delete(k);
          if (current === frame) current = null;
          frame.remove();
        }
        if (harnessCase !== null && harnessCase !== caseId) {
          harnessCase = null; harnessPath = null;
          window.FundsAgentWorkbench.revoke();
        }
      }
      if (current) {
        panelOf(current)?.setPresented(false);
        current.hidden = true;
      }
      current = frames.get(key);
      if (!current) {
        const frame = document.createElement('iframe');
        frame.title = 'Agent 工作台面板';
        frame.dataset.key = key;
        frame.dataset.caseId=caseId;frame.dataset.canvasId=canvasId;
        const seed = caseId === demoCase && canvasId === '0' ? 'review' : 'new';
        frame.src = base + 'index.html?dock=' + seed + (reviewSession ? '&navOpen=1' : '');
        frame.addEventListener('load', () => {
          if (current !== frame || !frame.isConnected || frame.dataset.key !== frameKey(scope())) return;
          if (!frame.contentDocument) {
            window.agentPreviewDock.startupReport('failed', 'session_failed');
            window.FundsFeedback?.notify({scope:caseContext(), severity:'warning', title:'Agent 面板加载失败'});
            return;
          }
          publish();
        });
        dock.append(frame);
        frames.set(key, frame);
        current = frame;
      }
      current.hidden = !!featureFrame && !featureFrame.hidden;
      panelOf(current)?.setPresented(!dock.hidden && !current.hidden);
    }
    syncQuery();
    // bindFeedback fires before the graph has updated both native selectors.
    queueMicrotask(publish);
  }

  window.agentPreviewDock = {
    botPort: live ? 0 : botPort,
    get storesHistory(){return !live && Boolean(document.querySelector('meta[name=funds-session-history]'))},
    harness: live ? (async (sender, page) => {
      const frame = frameFor(sender);
      // The WindowProxy can survive a navigation. Only the requesting document may use this claim.
      const owns = () => page && frame.isConnected && frame.contentDocument === page && frame.dataset.caseId === scope().caseId;
      if (!owns()) throw Error('Superseded');
      const claim = harnessFor(frame.dataset.caseId);
      const path = await claim;
      if (claim !== harnessPath || !owns()) throw Error('Superseded');
      return path;
    }) : undefined,
    canvasOf(sender){return frameFor(sender).dataset.canvasId},
    queryGeneration(sender, id) {
      if (current?.contentWindow !== sender) return null;
      syncQuery();
      return lastQuery?.sessionId === id ? queryGeneration : null;
    },
    queryChanged(sender) { if (current?.contentWindow === sender) syncQuery(); },
    // Files and diffs from the conversation open in the left main area's 成果 page.
    preview(sender, target) {
      if (!live || !current || sender.frameElement?.ownerDocument?.defaultView !== current.contentWindow) return;
      window.FundsAgentOutputs?.openTarget(target, current);
    },
    produced(sender, report) {
      // Sent by the Harness conversation nested inside a panel frame.
      const owner = [...frames.values()].find(f => f.contentWindow === sender.parent);
      if (!live || !owner || owner.dataset.caseId !== harnessCase) return;
      window.FundsAgentOutputs?.produced(report);
    },
    activity(sender, sessions) {
      const owner = [...frames.values()].find(f => f.contentWindow === sender);
      if (!live || !owner || owner.dataset.caseId !== harnessCase) return;
      window.FundsAgentOutputs?.activity(sessions);
    },
    harnessPath: () => live && scope().caseId ? harnessFor(scope().caseId) : null,
    // The window's tools Host (浏览器, 终端), started once and kept across cases.
    runtimeReady,
    // Told once per event to the startup page (desktop/preload.cjs FundsAgentStartup); nothing outside the desktop app.
    startupReport(name, reason) {
      if (!live) return;
      const startup = window.FundsAgentStartup;
      const accepted = startup?.report(name, reason);
      if (name !== 'input-ready' || !startup?.prewarm || !harnessPath) return;
      // Main admits only the first window's initial input-ready. Reuse the
      // existing binding without asking for a new Host or a Session.
      const claim = harnessPath, owner = current;
      void Promise.resolve(accepted).then(async allowed => {
        if (allowed !== true) return;
        let ready = false;
        try {
          const path = await claim;
          if (claim === harnessPath && owner === current && harnessCase === scope().caseId) {
            ready = await window.FundsAgentOutputs?.prewarm(path);
          }
        } finally { void startup.report(ready ? 'files-ready' : 'files-failed'); }
      }).catch(() => {});
    },
    // The gateway owns reuse and revocation. Never cache a retired path here.
    toolsPath: () => live ? runtimeReady().then(() => window.FundsAgentWorkbench.tools()) : null,
    // A Session for the file area even before any chat (see live.js FundsLivePreviewSession).
    previewSession: async () => (live && scope().caseId ? current?.contentDocument?.defaultView?.FundsLivePreviewSession?.() ?? null : null),
    caseKey: id => id + '.' + caseStamp(id),
    annotationTarget(reveal = false) {
      if (!live || !current || current.hidden || current.dataset.key !== frameKey(scope())) return null;
      if (reveal && dock.hidden) reopen.click();
      const target = current?.contentDocument?.defaultView?.FundsLiveAnnotationTarget?.();
      if (!target) return null;
      const context = JSON.stringify([this.caseOf(current.contentWindow), scope().canvasId, target.id]);
      return {context, draft:target.draft};
    },
    annotationsChanged(sender) {
      if (current?.contentWindow === sender) window.dispatchEvent(new Event('funds:annotations-changed'));
    },
    locateAnnotation(sender,id) {
      const target = this.annotationTarget();
      const item = sender === current?.contentWindow && target?.draft.items().find(a => a.id === id);
      return !!item && window.FundsAgentOutputs?.locateAnnotation(target.context,item);
    },
    // 在对话中引用: the workspace-relative name goes into the open conversation's draft.
    quote(id) {
      if (dock.hidden) return false;
      const live = current?.contentDocument?.defaultView?.FundsLiveReference;
      if (live) return live(id);
      const draft = current?.contentDocument?.querySelector('#draft');
      if (!draft || dock.hidden) return false;
      const text = '`' + id + '` ';
      draft.focus(); draft.setRangeText(text, draft.selectionStart, draft.selectionEnd, 'end');
      draft.dispatchEvent(new Event('input', {bubbles: true}));
      return true;
    },
    caseOf(sender){const id=frameFor(sender).dataset.caseId;return id+'.'+caseStamp(id)},
    appearanceFor(embed){
      const theme=()=>embed.appearance({theme:document.documentElement.dataset.ftTheme==='dark'?'dark':'light'});
      theme();window.addEventListener('funds-appearance-change',theme);
      // Font sizes and families from the settings page reach the open conversation (and follow later changes).
      const settings=window.FundsDesktopHarnessSettings;
      if(!settings)return;
      const fonts=async()=>{
        let view;try{view=await settings.read();}catch{return;}
        const f=view?.fields||{},v=k=>f[k]?.value;
        try{embed.appearance({fonts:{text:{size:v('fontSize'),family:v('textFontFamily')},code:{size:v('codeFontSize'),family:v('codeFontFamily')},
          terminal:{size:v('terminalFontSize'),family:v('terminalFontFamily')}}});}catch{/* The conversation closed. */}
      };
      stopFonts();void fonts();stopFonts=settings.subscribe(fonts);
    },
    confirmChat(sender,options){
      if(!searchAvailable(sender))return false;
      return window.FundsFeedbackDialogs.confirm({...options,scope:caseContext()});
    },
    chatNotice(sender,title,severity='info'){
      if(!searchAvailable(sender))return;
      window.FundsFeedback.notify({scope:caseContext(),title,severity});
    },
    previewConversationRows(sender){
      if(live)return [];
      const frame=frameFor(sender);return previewRows().filter(r=>r.key===frame.dataset.key);
    },
    async removedLiveSessions(sender) {
      const {caseId} = frameFor(sender).dataset;
      const {historyRequest} = await import('/static/session-history.js');
      const {ids} = await historyRequest({op:'removedLive',caseId,created:caseStamp(caseId)});
      return ids;
    },
    async prepareLiveRemoval(sender, sessionId) {
      if (!searchAvailable(sender)) throw Error('案件已切换');
      const {caseId} = frameFor(sender).dataset, created = caseStamp(caseId);
      const {historyRequest} = await import('/static/session-history.js');
      const scope = {caseId,created};
      const {ids} = await historyRequest({op:'removedLive',...scope});
      if (!searchAvailable(sender) || caseStamp(caseId) !== created) throw Error('案件已切换');
      return ids.includes(sessionId) ? null : () => historyRequest({op:'removeLive',...scope,sessionId});
    },
    async updateChat(sender,session,status){
      if(!searchAvailable(sender))throw Error('案件已切换');
      if(live){archivalEvent();return}
      const frame=frameFor(sender),caseId=frame.dataset.caseId,created=caseStamp(caseId);
      if(this.storesHistory)await this.changeHistory(sender,session.id,status==='removed'?{op:'remove'}:{op:'archive',archived:status==='archived'});
      const row={key:frame.dataset.key,caseId,created,id:session.id,sessionId:'ft-view-'+session.id,seedKey:session.seedKey,status,stamp:Date.now()};
      if(status!=='removed')Object.assign(row,{title:session.name,seed:session.seed,short:session.short,hasJournal:session.hasJournal||false,
        messages:this.storesHistory?undefined:session.messages});
      writePreview(row);archivalEvent();
    },
    restoreHistoryView(record){
      if(!/^ft-view-[a-f0-9-]{36}$/.test(record.sessionId)||!caseStamp(record.caseId))return;
      const id=record.sessionId.slice(8);
      const saved=previewRows().find(row=>row.id===id&&row.caseId===record.caseId);
      const row={...saved,id,sessionId:record.sessionId,caseId:record.caseId,created:caseStamp(record.caseId),
        key:saved?.key||frameKey({caseId:record.caseId,canvasId:'0'}),seed:saved?.seed||'new',title:record.title,
        short:record.title.slice(0,4),hasJournal:record.hasMessages!==false,stamp:record.stamp,status:'restored'};
      writePreview(row);
      panelOf(frames.get(row.key))?.navigation?.restoreRecord(row);
      archivalEvent();
    },
    async readArchivedPreview(record,request){
      const row=previewRows().find(r=>r.id===record.id&&r.key===record.key&&r.status==='archived');
      if(!row)throw Error('会话已变化');
      if(row.hasJournal&&this.storesHistory){
        const {historyRequest}=await import('/static/session-history.js');return historyRequest(request);
      }
      const {seedMessages}=await import('./dsh/seed-copy.js');
      const seeded=seedMessages(row.seed).map((text,i)=>({text,role:i%2?'assistant':'user',id:'preview-'+i}));
      const messages=[...seeded,...(row.messages||[]).map(m=>({...m,role:'user'}))].map((m,i)=>({...m,seq:i}));
      const start=request.start||0;
      return {id:row.sessionId,title:row.title,start,total:messages.length,messages:messages.slice(start,start+25)};
    },
    archivedRecords(){return previewRows().filter(r=>r.status==='archived').map(r=>({...r,preview:true}))},
    async editArchived(record,deleting){
      const row=previewRows().find(r=>r.caseId===record.caseId&&r.key===record.key&&r.id===record.id&&r.status==='archived');
      if(!row)throw Error('会话已变化');
      if(this.storesHistory){
        const {historyRequest}=await import('/static/session-history.js');
        await historyRequest({op:deleting?'remove':'archive',archived:false,caseId:row.caseId,sessionId:row.sessionId});
      }
      const status=deleting?'removed':'restored';
      if(deleting){delete row.messages;delete row.title;delete row.short}
      writePreview({...row,status});
      panelOf(frames.get(row.key))?.navigation?.applyArchive(row.id,status);
      archivalEvent();
    },
    async changeHistory(sender,id,fields){
      if(!searchAvailable(sender))throw Error('案件已切换');
      const binding=scope(),{historyRequest}=await import('/static/session-history.js');
      if(!searchAvailable(sender)||scope().caseId!==binding.caseId)throw Error('案件已切换');
      return historyRequest({...fields,caseId:binding.caseId,sessionId:'ft-view-'+id});
    },
    async recordMessage(sender,session,message){
      if(!searchAvailable(sender))throw Error('案件已切换');
      const binding=scope(),{historyRequest}=await import('/static/session-history.js');
      if(!searchAvailable(sender)||scope().caseId!==binding.caseId)throw Error('案件已切换');
      return historyRequest({op:'record',caseId:binding.caseId,sessionId:'ft-view-'+session.id,title:session.name,messageId:message.id,text:message.text});
    },
    navigationReady(sender){
      if(current?.contentWindow===sender)window.dispatchEvent(new CustomEvent('funds-search-panel-ready',{detail:current}));
    },
    async openSearch(sender){
      if(searchOpening||searchDialog?.open||!searchAvailable(sender))return;
      searchOpening=true;searchIntent++;
      try{
        const {openSearch}=await import('./navigation/global-search.js');
        if(!searchAvailable(sender))return;
        searchDialog=openSearch({caseList:searchCases,frames,demoCase,reviewSession,openTarget:openSearchTarget,previewRows,
          restore(){if(searchAvailable(sender))panelOf(current)?.navigation?.focusSearch()}});
      }finally{searchOpening=false}
    },
    shortcutActions() {
      if (!current || dock.hidden || current.hidden || current.dataset.key !== frameKey(scope())) return null;
      return panelOf(current)?.navigation?.shortcuts || null;
    },
    hasNativeManagement:Boolean(settingsOrigin || live),
    get hasConversationSettings(){return !!window.FundsConversationSettings},
    get hasPluginInventory(){return !!window.FundsConversationSettings?.snapshot?.inventory},
    get conversationPreferences(){return conversationPreferences},
    mountPluginInventory(sender,container,close){
      if(featureFrame?.contentWindow!==sender || container.ownerDocument.defaultView!==sender)throw Error('无效的插件清单');
      return window.FundsConversationSettings.mountInventory(container);
    },
    mountScheduleHost(sender,container,close){
      if(featureFrame?.contentWindow!==sender || container.ownerDocument.defaultView!==sender)throw Error('无效的自动化面板');
      return managementFrame(container,'schedules',close,()=>{});
    },
    mountPluginManager(sender,container,close){
      if(featureFrame?.contentWindow!==sender || container.ownerDocument.defaultView!==sender)throw Error('无效的插件面板');
      return managementFrame(container,'plugins',close,()=>{});
    },
    openDesignPage(sender, page) {
      if (dock.hidden || (current?.contentWindow !== sender && featureFrame?.contentWindow !== sender) || !['plugins','tasks'].includes(page)) return;
      location.hash='agent-design/'+page;
    },
    closeDesignPage(sender) {
      if (!featureFrame || featureFrame.contentWindow !== sender) return;
      history.replaceState(history.state,'',location.pathname+location.search);
      syncDesignPage();
    },
    fold(sender) {
      if (!current || (current.contentWindow !== sender && featureFrame?.contentWindow !== sender)) return;
      narrowFolded = false; // The user's own fold stays until the user reopens.
      panelOf(current)?.setPresented(false);
      if(searchDialog?.open)searchDialog.close();
      setDockHidden(true);
      (caption.hidden ? shell : caption).append(reopen);
      reopen.hidden = false;
      reopen.focus();
      window.dispatchEvent(new Event('resize'));
    },
    create(sender, field) {
      const binding=scope();
      if (current?.contentWindow !== sender || current.dataset.key !== frameKey(binding) || dock.hidden) return;
      if (field==='canvas') {
        document.getElementById('btnCanvasNew').click();
      } else if (field==='case') {
        document.getElementById('btnCaseActions').click();
        const dialog=document.getElementById('caseActions');
        // If a previous operation is awaiting reconciliation, resume its existing dialog.
        if (dialog.open && !document.getElementById('caseHome').hidden)
          document.getElementById('btnNewCase').click();
      }
    },
    choose(sender, field, id) {
      const binding=scope();
      if (current?.contentWindow !== sender || dock.hidden || current.dataset.key !== frameKey(binding)) return;
      const select = field === 'case' ? cases : field === 'canvas' ? canvases : null;
      if (!select || select.disabled || !Array.from(select.options).some(o => o.value === id && !o.disabled)) return;
      if (select.value !== id) {
        select.value = id;
        select.dispatchEvent(new Event('change', {bubbles:true}));
        // A cancelled or deferred native switch leaves the previous binding active.
        publish();
      }
    },
  };
  reopen.onclick = () => {
    narrowFolded = false;
    // Opened by the user where it cannot sit beside the workspace: it floats, and stays open.
    openedNarrow = shell.hasAttribute('data-agent-overlay');
    setDockHidden(false);
    panelOf(current)?.setPresented(!current.hidden);
    reopen.hidden = true;
    if (featureFrame && !featureFrame.hidden) featureFrame.focus();
    else panelOf(current)?.focus();
    window.dispatchEvent(new Event('resize'));
  };
  // Where the Agent cannot sit beside the workspace (at startup or when the window narrows), it starts
  // folded behind its edge tab, so the toolbar stays reachable; the panel itself is unchanged. One the
  // user opens there floats as before and is not folded again. Back at a width that fits it beside,
  // an Agent folded this way opens again. Focus never moves for these automatic changes.
  let narrowFolded = false, openedNarrow = false;
  layoutChanged = overlay => {
    if (overlay) {
      if (dock.hidden || openedNarrow) return;
      narrowFolded = true;
      // Focus inside the Agent goes to its edge tab; focus elsewhere stays where it is.
      const inside = dock.contains(document.activeElement);
      panelOf(current)?.setPresented(false);
      if (searchDialog?.open) searchDialog.close();
      setDockHidden(true);
      (caption.hidden ? shell : caption).append(reopen);
      reopen.hidden = false;
      if (inside) reopen.focus();
      window.dispatchEvent(new Event('resize'));
      return;
    }
    openedNarrow = false;
    if (!narrowFolded) return;
    narrowFolded = false;
    if (!dock.hidden) return;
    setDockHidden(false);
    panelOf(current)?.setPresented(!current?.hidden);
    reopen.hidden = true;
    window.dispatchEvent(new Event('resize'));
  };
  function syncDesignPage() {
    const page = location.hash.match(/^#agent-design\/(plugins|tasks)$/)?.[1];
    if (!page) {
      if (!featureFrame || featureFrame.hidden) return;
      featureFrame?.contentDocument?.defaultView?.agentFeatures?.leave?.();
      featureFrame.hidden = true;
      if (current) {
        current.hidden = false;
        panelOf(current)?.setPresented(!dock.hidden);
        if (!dock.hidden) panelOf(current)?.focus();
      }
      return;
    }
    if (!featureFrame) {
      featureFrame = document.createElement('iframe');
      featureFrame.id = 'agentDesignPage';
      featureFrame.src = base + 'navigation/feature-page.html?v=plugin-rows-3';
      featureFrame.addEventListener('load', () => {
        if (!featureFrame.contentDocument) return;
        window.FundsConversationShortcuts?.attachWindow(featureFrame.contentWindow);
        publish();
        const page = location.hash.match(/^#agent-design\/(plugins|tasks)$/)?.[1];
        if (page) featureFrame?.contentDocument?.defaultView?.agentFeatures?.show(page);
      });
      dock.append(featureFrame);
    }
    if (current) {
      panelOf(current)?.setPresented(false);
      current.hidden = true;
    }
    featureFrame.hidden = false;
    featureFrame.title = page === 'plugins' ? 'Agent 插件' : 'Agent 自动化';
    publish();
    featureFrame?.contentDocument?.defaultView?.agentFeatures?.show(page);
    if (!dock.hidden) featureFrame.focus();
  }
  window.addEventListener('hashchange',syncDesignPage);
  syncDesignPage();
  const dismissFloating = () => panelOf(current)?.navigation?.outside();
  document.addEventListener('pointerdown', event => {
    if (!event.target.closest('#agentPreviewSplitter,.ft-global-search,.feedback-confirm,.funds-feedback')) dismissFloating();
  }, true);
  for (const page of document.querySelectorAll('#casesFrame, #analysisFrame')) {
    const listen = () => page.contentDocument?.addEventListener('pointerdown', dismissFloating, true);
    page.addEventListener('load', listen);
    listen();
  }
  window.addEventListener('funds-conversation-settings-change',syncConversationPreferences);
  syncConversationPreferences();
  window.addEventListener('funds:feedback-binding', bind);
  window.addEventListener('funds:graph-metric', event => {
    if (event.detail?.phase === 'paint' || event.detail?.phase === 'reset') syncQuery();
  });
  const lists = new MutationObserver(publish);
  for (const select of [cases, canvases]) lists.observe(select, {childList:true, subtree:true, characterData:true});
  window.FundsAgentPanel = {
    toggle() {
      if (dock.hidden) reopen.onclick();
      else if (current) window.agentPreviewDock.fold(current.contentWindow);
    },
  };
  const workbenchReady = event => {
    if (event.detail !== 'ready') return;
    bind();
    const detail=new URLSearchParams(location.search).get('detail');
    if(detail==='archived-chats')window.FundsAppearance.openSettings('archives');
    else if(window.FundsConversationSettings){
      if(detail==='dsh-settings')window.FundsAppearance.openSettings('models');
      else if(['appearance','conversation','privacy','shortcuts','about','models'].includes(detail))window.FundsAppearance.openSettings(detail);
    }
  };
  if (window.fundsWorkbenchReady) workbenchReady({detail:'ready'});
  else window.addEventListener('funds-trace:workbench', workbenchReady, {once:true});
})();
