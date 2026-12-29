'use strict';
// Keep the application's live legend, including its accessibility text.
// A valid G6 pick alone cannot detect another DOM element over the amount.
window.createCanvasLegend=collect=>{
  const element=document.getElementById('legend'),canvas=document.getElementById('graphContainer');
  if (!element || !canvas) return;
  const finite=b=>b.every(Number.isFinite) && b[0]<b[2] && b[1]<b[3];
  const overlaps=(a,b)=>a[0]<b[2] && a[2]>b[0] && a[1]<b[3] && a[3]>b[1];
  const margin=(b,p)=>[b[0]-p,b[1]-p,b[2]+p,b[3]+p];
  const matrix=g=>JSON.stringify(g.get('group')?.getMatrix?.() || null);
  let release=null,valid=null;
  const guard=(g,v)=>{
    const at=caseContext(),publication=state.lastGraph,revision=v.revision;
    const analysis=publication?.analysis_revision,membership=publication?.membership_digest;
    const saved=matrix(g),resolution=publication?.resolution_revision,index=v.index;
    return (includeCamera=true)=>isCurrentCase(at) && g===state.graph && !g.destroyed && v===state.graphView &&
      v.revision===revision && publication===state.lastGraph && analysis && membership &&
      publication.analysis_revision===analysis && publication.membership_digest===membership &&
      publication.resolution_revision===resolution && v.index===index && (!includeCamera || matrix(g)===saved);
  };
  function clear() {
    if (release) {const end=release;release=null;valid=null;end();}
  }
  function move(g,v) {
    clear();
    if (document.getElementById('labHeaderSlot')?.contains?.(element)) return 'header';
    if (!g || g!==state.graph || v!==state.graphView || !v.index || g.destroyed ||
        !state.graphInited || state.screenFailed || !graphCameraInteractionAllowed() ||
        v.exportDepth || v.surfacePan || v.movingArcs || v.previewAccounts?.size || layoutJob ||
        element.hidden || !element.getClientRects().length || element.style.scale || element.style.translate)
      return 'unavailable';
    const check=guard(g,v);
    if (!check()) return 'stale';
    const content=collect(g,v);
    if (!content || content.fixed.length>1024) return 'incomplete';
    const {fixed,routes,viewport}=content;
    const origin=canvas.getBoundingClientRect();
    const relative=r=>[r.left-origin.left,r.top-origin.top,r.right-origin.left,r.bottom-origin.top];
    const home=relative(element.getBoundingClientRect());
    if (!finite(home) || !fixed.every(finite)) return 'bounds';
    // Include endpoint-free paths. Expand their chord boxes past the
    // stroke, quarter-pixel subdivision tolerance and arrowhead vicinity.
    const ink=fixed.slice();
    for (const {coords:[x,y,u,w],pad} of routes) {
      ink.push(margin([Math.min(x,u)/16,Math.min(y,w)/16,Math.max(x,u)/16,
        Math.max(y,w)/16],pad/16+Math.max(12,16*g.getZoom())));
    }
    const panel=document.getElementById('graphMinimapPanel');
    const capsule=panel?.dataset?.expanded==='false' && panel.querySelector('.minimap-capsule');
    const navHome=capsule && !panel.style.translate && !panel.matches(':hover,:focus-within') &&
      relative(capsule.getBoundingClientRect());
    const crowded=b=>b && finite(b) && ink.some(box=>overlaps(b,box));
    if (!crowded(home) && !crowded(navHome)) return 'clear';
    const occupied=ink.concat(graphFocusObstacles().map(({bounds:b})=>
      [b.minX,b.minY,b.maxX,b.maxY]));
    for (const el of document.querySelectorAll('#canvasWrap > :not(#graphContainer):not(#legend):not(.sr-only)')) {
      if (!el.getClientRects().length || el.id==='graphMinimapPanel') continue;
      const b=relative(el.getBoundingClientRect());
      if (finite(b)) occupied.push(b);
    }
    const [,,width,height]=viewport;
    const free=b=>{
      if (!finite(b) || b[0]<8 || b[1]<8 || b[2]>width-8 || b[3]>height-8) return false;
      const padded=margin(b,5);
      return !occupied.some(rect=>overlaps(padded,rect));
    };
    const changes=[];
    function tryPosition(el,measure,from,scale,x,y) {
      const w=scale*(from[2]-from[0]),h=scale*(from[3]-from[1]);
      if (!free([x,y,x+w,y+h])) return false;
      if (scale!==1) el.style.scale=String(scale);
      el.style.translate=(x-from[0])+'px '+(y+h-from[3])+'px';
      const applied=[el.style.scale,el.style.translate];
      const restore=()=>{
        if (scale!==1 && el.style.scale===applied[0]) el.style.removeProperty('scale');
        if (el.style.translate===applied[1]) el.style.removeProperty('translate');
      };
      const drawn=relative(measure.getBoundingClientRect());
      if (!free(drawn) || Math.abs(drawn[2]-drawn[0]-w)>.1 ||
          Math.abs(drawn[3]-drawn[1]-h)>.1 || !check()) {
        restore();return false;
      }
      changes.push({el,measure,scale,drawn,restore,home:from});
      occupied.push(drawn);
      return true;
    }
    // The native transform is 0.5 anchored at the lower left. Prefer
    // restoring the 12 px key when there is room. Never reduce it.
    if (crowded(home)) {
      legend: for (const scale of [2,1]) {
        const w=scale*(home[2]-home[0]),h=scale*(home[3]-home[1]);
        for (const y of [15,height-15-h,(height-h)/2]) for (const x of [16,width-16-w,(width-w)/2]) {
          if (tryPosition(element,element,home,scale,x,y)) break legend;
        }
      }
    }
    // Only the collapsed, inactive controls may move. Keep the capsule on
    // its bottom or right edge and leave vertical space to expand the map.
    let navMoved=false;
    if (crowded(navHome)) {
      const [x,y]=navHome;
      for (let d=24;d<Math.min(Math.max(x,y),1200);d+=24) {
        if ((x-d>=16 && tryPosition(panel,capsule,navHome,1,x-d,y)) ||
            (y-d>=120 && tryPosition(panel,capsule,navHome,1,x,y-d))) {
          navMoved=true;break;
        }
      }
    }
    if (!changes.length) return 'no-safe-space';
    // Temporary display choice. Invalidate before any new scene uses the
    // old measurements. A zoom click must not move the next click target
    // out from under the pointer or remove keyboard focus.
    let engaged=false;
    function camera() {
      if (!navMoved || !panel.matches(':hover,:focus-within') || !check(false)) return clear();
      // Enter a separate short-lived state. Zoom also sends item refresh
      // and minimap mutations, which would retire the normal measurement.
      engaged=true;
      const navigation=changes.find(row=>row.el===panel);
      clear();
      function leave() {
        if (release===done && !panel.matches(':hover,:focus-within')) clear();
      }
      function done() {
        panel.removeEventListener('pointerleave',leave);
        panel.removeEventListener('focusout',leave);
        navigation.restore();
      }
      release=done;
      valid=()=>check(false);
      panel.addEventListener('pointerleave',leave);
      panel.addEventListener('focusout',leave);
    }
    if (navMoved) {
      panel.addEventListener('pointerdown',camera,true);
      panel.addEventListener('keydown',camera,true);
    }
    const events=['beforechangedata','beforeremoveitem','beforeadditem',
      'beforeupdateitem','beforelayout','beforegraphrefreshposition'];
    for (const event of events) g.on(event,clear);
    g.on('viewportchange',camera);
    const watch=new MutationObserver(()=>{if (release===end) clear();});
    watch.observe(element,{childList:true,characterData:true,subtree:true,attributeFilter:['hidden','class']});
    for (const el of document.querySelectorAll('#graphMinimapPanel,.graph-status-stack')) {
      watch.observe(el,{attributeFilter:['data-expanded','hidden'],childList:true,characterData:true,subtree:true});
    }
    const resize=new ResizeObserver(()=>{
      if (release!==end) return;
      const now=canvas.getBoundingClientRect();
      if (now.width!==origin.width || now.height!==origin.height) return clear();
      for (const {measure,drawn} of changes) {
        const rect=relative(measure.getBoundingClientRect());
        if (rect.some((v,i)=>Math.abs(v-drawn[i])>.1)) return clear();
      }
    });
    resize.observe(canvas);
    for (const {measure} of changes) resize.observe(measure);
    function end() {
      watch.disconnect();resize.disconnect();
      if (!g.destroyed) {
        g.off('viewportchange',camera);
        for (const event of events) g.off(event,clear);
      }
      if (navMoved) {
        panel.removeEventListener('pointerdown',camera,true);
        panel.removeEventListener('keydown',camera,true);
      }
      for (const row of changes) if (!engaged || row.el!==panel) row.restore();
    }
    release=end;valid=check;
    return changes.map(({el,scale,home,drawn})=>({id:el.id,scale,home,drawn}));
  }
  const stop=FundsCanvasEditor.membership.subscribe(()=>{
    if (release && (!valid() || FundsCanvasEditor.history.status().busy)) clear();
  });
  const events=['funds:feedback-binding','resize'];
  for (const type of events) window.addEventListener(type,clear);
  window.addEventListener('pagehide',()=>{
    clear();stop();
    for (const type of events) window.removeEventListener(type,clear);
  },{once:true});
  return {move,clear,guard};
};
