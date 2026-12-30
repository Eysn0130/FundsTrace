'use strict';
// Untimed, one settled projection throughout. Count local draw calls without
// rescheduling them. Only use controlled references after the last live read.
window.headerCycle=(()=>{
  const g=state.graph,v=state.graphView,c=g.get('canvas'),el=c.get('el');
  const ctx=el.getContext('2d'),w=el.width,h=el.height;
  const toggle=document.getElementById('labHeaderToggle');
  const panel=document.getElementById('graphMinimapPanel');
  const legend=document.getElementById('legend'),slot=document.getElementById('labHeaderSlot');
  const frame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
  const require=(ok,why)=>{if(!ok) throw Error(why);};
  const image=()=>{
    require(w===el.width && h===el.height && !ctx.isContextLost?.(),'invalid canvas');
    return new Uint32Array(ctx.getImageData(0,0,w,h).data.buffer);
  };
  function pixels(a,b){
    require(a.length===b.length && a.length===w*h,'size mismatch');
    let count=0;
    for(let i=0;i<a.length;i++) if(a[i]!==b[i]) count++;
    return count;
  }
  const undo=[],calls={};
  for(const [target,key] of [[g,'paint'],[g,'changeSize'],[c,'draw'],[c,'_drawAll'],[c,'_drawRegion'],
                             [ctx,'clearRect']]){
    const saved=Object.getOwnPropertyDescriptor(target,key),fn=target[key];
    require(typeof fn==='function','missing draw method');
    calls[key]=0;
    target[key]=function(...args){calls[key]++;return fn.apply(this,args);};
    undo.push(()=>{if(saved) Object.defineProperty(target,key,saved);else delete target[key];});
  }
  function dispose(){for(const restore of undo.splice(0)) restore();}
  let initial,armed=false,used=0;
  const images=[];
  function arm(suppress){
    require(!armed && images.length,'unready header');
    armed=true;
    toggle.addEventListener('click',e=>{
      require(e.isTrusted && armed,'trusted action required');
      if(suppress){e.preventDefault();e.stopImmediatePropagation();}
      armed=false;used++;
    },{capture:true,once:true});
  }
  async function observe(active){
    require(!armed && used===images.length,'missing activation');
    await frame();await frame();
    const snap=await headerCheck.signature();
    const ink=image();
    require(!pixels(ink,image()),'unstable readback');
    require(g===state.graph && v===state.graphView && !c.get('drawFrame') &&
      !v.drawingSlice && !v.exportDepth && !v.hoveredEdge && !v.hoveredAccount,'unsettled view');
    require(captionAudit.stable(),'geometry');
    if(!initial) initial=snap;
    const changed=headerCheck.compare(initial.facts,snap.facts);
    const same=headerCheck.positions.every(p=>(document.elementFromPoint(p.x,p.y)===el)===active);
    require(!used || document.activeElement===toggle,'lost focus');
    require(same && toggle.getAttribute('aria-pressed')===String(active),'placement or pointer changed');
    if(active){
      require(panel.parentNode===slot && legend.parentNode===slot &&
        !snap.blocked.length && !snap.overlays.length,'controls still obstruct labels');
    }else{
      require(headerCheck.home() && JSON.stringify([snap.blocked,snap.overlays])===
        JSON.stringify([initial.blocked,initial.overlays]),'control return');
    }
    const delta=images.length?pixels(images[0],ink):0;
    const prior=images.length?pixels(images.at(-1),ink):0;
    images.push(ink);
    const counts={...calls};
    for(const k in calls) calls[k]=0;
    return {active,used,changed,delta,prior,counts,blocked:snap.blocked.length,overlays:snap.overlays.length};
  }
  async function finish(){
    dispose();
    require(G6.version==='4.8.19' && images.length===9 && headerCheck.home() &&
      !c.get('drawFrame') && !pixels(image(),images.at(-1)),'unsettled final image');
    const paint=()=>{c._drawAll();return image();};
    const visible=()=>FundsGraphViewport.withVisibleItems(g,v,paint);
    const raw=paint(),viewport=visible();
    require(!pixels(raw,paint()) && !pixels(viewport,visible()),'unstable G6 references');
    const end=await headerCheck.signature();
    require(captionAudit.stable() && headerCheck.compare(initial.facts,end.facts)
      .every(k=>k==='scene.bitmap'),'reference changed the scene');
    return {rawViewport:pixels(raw,viewport),raw:images.map(x=>pixels(x,raw)),
      viewport:images.map(x=>pixels(x,viewport))};
  }
  return {arm,observe,finish,dispose};
})();
