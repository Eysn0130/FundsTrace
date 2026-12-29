'use strict';
// Optional browser workbench only. Use the actual, stateful controls. The
// title area is not available in the installed shell or a narrow window.
window.addEventListener('load',()=>{
  const id=name=>document.getElementById(name);
  const header=id('browserCaption'),page=id('graphPage'),wrap=id('canvasWrap');
  const workspace=id('workspace'),edge=id('workspaceSidebarEdge'),handle=id('workspaceSidebarResize');
  const legend=id('legend'),panel=id('graphMinimapPanel'),host=id('graphContainer');
  if (!workspace || !edge || !handle || !header || !page || !wrap || !legend || !panel || !host ||
      id('labCaptionBar') || typeof Element.prototype.moveBefore!=='function') return;

  const style=document.createElement('style');
  style.textContent=`
    #labCaptionBar, #labHeaderSlot {
      flex: none; display: flex; align-items: safe center; gap: 12px;
    }
    #labCaptionBar { margin-inline-start: auto; }
    #labCaptionBar[hidden], #labHeaderSlot:empty { display: none; }
    #labHeaderToggle { min-block-size: 28px; min-inline-size: 24px; }
    #labHeaderToggle[aria-pressed=true] { box-shadow: inset 0 -3px var(--text-primary); }
    #labHeaderToggle:focus-visible { outline: 2px solid var(--text-primary); outline-offset: 2px; }
    #labHeaderResize:empty, #workspaceSidebarEdge:not(:has(#workspaceSidebarResize))::before {
      display: none;
    }
    #labHeaderResize { display: flex; align-items: center; gap: 6px; font-size: 14px; }
    #labHeaderResize::before { content: "查询区宽度"; }
    #labHeaderResize #workspaceSidebarResize {
      position: relative; inset: auto; width: 30px; height: 28px; border-radius: 5px;
      background: var(--surface-raised); border: 1px solid var(--border-strong);
    }
    #labHeaderResize #workspaceSidebarResize::after {
      content: "↔"; display: grid; place-items: center; inset: 0;
      background: transparent; font-size: 19px;
    }
    #labHeaderResize #workspaceSidebarResize:is(:hover,:active) { background: var(--selection-surface); }
    #labHeaderResize #workspaceSidebarResize:focus-visible {
      outline: 2px solid var(--focus-ring); outline-offset: 1px;
    }
    #labHeaderSlot #legend {
      position: static; transform: none; flex: none; inline-size: max-content;
      max-width: none; padding-block: 5px;
    }
    #labHeaderSlot #legend .lg { font-size: 14px; }
    #labHeaderSlot #graphMinimapPanel {
      position: static; --mm-width: 184px; --mm-controls-height: 34px;
    }
    #labHeaderSlot .minimap-button { min-inline-size: 26px; min-block-size: 26px; }
    #labHeaderSlot .minimap-button .ui-icon { width: 13px; height: 13px; }
  `;
  document.head.append(style);
  const bar=document.createElement('div'), slot=document.createElement('div');
  const toggle=document.createElement('button'),notice=document.createElement('span');
  const resize=document.createElement('div');
  resize.id='labHeaderResize';
  bar.id='labCaptionBar';
  slot.id='labHeaderSlot';
  toggle.id='labHeaderToggle';
  toggle.type='button';
  toggle.className='btn';
  toggle.textContent='画布工具置顶';
  toggle.title='将图例、缩放和查询区宽度工具移入或移出标题栏';
  toggle.setAttribute('aria-pressed','false');
  toggle.setAttribute('aria-controls','legend graphMinimapPanel workspaceSidebarResize');
  notice.className='sr-only';
  notice.setAttribute('role','status');
  bar.append(resize,slot,toggle,notice);
  bar.hidden=true;
  header.append(bar);

  const visible=el=>!!el.getClientRects().length &&
    el.checkVisibility({visibilityProperty:true,opacityProperty:true});
  const box=el=>el.getBoundingClientRect();
  const same=(a,b)=>['left','top','width','height'].every(k=>Math.abs(a[k]-b[k])<.1);
  const fits=(a,b)=>a.left>=b.left && a.top>=b.top && a.right<=b.right && a.bottom<=b.bottom;
  const available=()=>!header.hidden && visible(header) && header.clientWidth>=1000 &&
    !page.matches('.page-inactive,[inert]') && visible(page) && visible(host) &&
    !document.hidden && handle.getAttribute('aria-orientation')==='vertical' &&
    !workspace.matches('.sidebar-collapsed,.sidebar-transitioning,.workspace-view-changing');
  const homes=new Map();
  let valid=null,stop=null,deferred=false;
  function restore(message='画布工具已返回原位',leaving=false) {
    if (!valid) return;
    // Native pointer capture must finish before the separator changes parent.
    if (!leaving && workspace.matches('.is-resizing')) {deferred=true;return;}
    deferred=false;
    valid=null;
    stop?.();stop=null;
    // Last moved is first restored so even adjacent siblings keep order.
    for (const [el,{parent,next,destination}] of [...homes].reverse()) {
      if (el.parentNode===destination) parent.moveBefore(el,next?.parentNode===parent?next:null);
    }
    homes.clear();
    toggle.setAttribute('aria-pressed','false');
    notice.textContent=message;
  }
  function fitsHeader() {
    if (!visible(legend) || !visible(panel) || panel.dataset.expanded!=='false' ||
        legend.parentNode!==slot || panel.parentNode!==slot) return false;
    const buttons=panel.querySelectorAll('.minimap-capsule button');
    const outer=box(header), b=box(bar), l=box(legend), p=box(panel);
    const r=box(handle);
    return handle.parentNode===resize && visible(handle) && fits(r,b) && r.right<l.left &&
      r.width>=24 && r.height>=24 && fits(b,outer) && fits(l,b) && fits(p,b) && l.right<p.left &&
      p.right<box(toggle).left && buttons.length>0 &&
      [...buttons].every(btn=>{
        const r=box(btn);
        return r.width>=24 && r.height>=24 && fits(r,p);
      });
  }
  function check() {
    const enabled=available();
    if (valid && (deferred || !enabled || !valid() || !fitsHeader())) restore();
    if (deferred) return;
    if (bar.hidden===enabled) bar.hidden=!enabled;
  }
  function activate() {
    if (valid) {restore();return;}
    const g=state.graph,v=state.graphView,now=state.lastGraph,at=caseContext();
    const revision=v.revision,index=v.index,analysis=now?.analysis_revision;
    const resolution=now?.resolution_revision,digest=now?.membership_digest;
    if (!available() || !g || g.destroyed || !now || !index || !analysis || !digest ||
        !state.graphInited || state.screenFailed || state.screenRefreshRequired ||
        !graphCameraInteractionAllowed() || layoutJob ||
        !visible(legend) || !visible(panel) || panel.dataset.expanded!=='false' ||
        workspace.matches('.is-resizing') || !visible(handle) || handle.parentNode!==edge ||
        legend.parentNode!==wrap || panel.parentNode!==wrap) {
      notice.textContent='请在画布就绪、图例可见且缩略图收起时重试';
      return;
    }
    window.canvasLegend?.clear();
    if ([legend,panel].some(el=>el.style.translate || el.style.scale)) return;
    const area=box(host), fixed=[...header.children].filter(el=>el!==bar).map(el=>[el,box(el)]);
    const focus=document.activeElement;
    valid=()=>isCurrentCase(at) && now===state.lastGraph && g===state.graph && !g.destroyed &&
      !state.screenFailed && !state.screenRefreshRequired && !state.graphLoading &&
      v===state.graphView && v.index===index && revision===v.revision &&
      analysis===now.analysis_revision && resolution===now.resolution_revision &&
      digest===now.membership_digest;
    try {
      for (const [el,destination] of [[legend,slot],[panel,slot],[handle,resize]]) {
        homes.set(el,{parent:el.parentNode,next:el.nextSibling,destination});
        destination.moveBefore(el,null);
      }
      if (!valid() || !fitsHeader() || !same(area,box(host)) ||
          !fixed.every(([el,r])=>same(r,box(el))) || document.activeElement!==focus) {
        restore('标题栏空间不足，画布工具留在原位');
        return;
      }
      const retire=()=>restore();
      g.on('beforechangedata',retire);
      stop=()=>{if (!g.destroyed) g.off('beforechangedata',retire);};
      toggle.setAttribute('aria-pressed','true');
      notice.textContent='图例、缩放和查询区宽度工具已移到标题栏，展开缩略图时返回原位';
    } catch(error) {
      restore();
      throw error;
    }
  }
  toggle.addEventListener('click',activate);
  // Return the same panel before its own native handler opens the map.
  const retire=()=>restore();
  const expand=id('btnMinimapToggle');
  expand.addEventListener('click',retire,true);
  const layout=new ResizeObserver(check);
  for (const el of [header,host,bar,legend,panel]) layout.observe(el);
  const watch=new MutationObserver(check);
  for (const el of [header,page,legend,panel,wrap,workspace,handle]) {
    watch.observe(el,{attributes:true,attributeFilter:['hidden','data-expanded','class','inert','aria-orientation']});
  }
  const unsubscribe=FundsCanvasEditor.membership.subscribe(()=>{
    if (valid && (!valid() || FundsCanvasEditor.history.status().busy)) restore();
  });
  window.addEventListener('funds:feedback-binding',retire);
  document.addEventListener('visibilitychange',check);
  window.addEventListener('pagehide',()=>{
    restore(undefined,true);
    layout.disconnect();watch.disconnect();unsubscribe();
    window.removeEventListener('funds:feedback-binding',retire);
    document.removeEventListener('visibilitychange',check);
    expand.removeEventListener('click',retire,true);
    bar.remove();style.remove();
  },{once:true});
  check();
},{once:true});
