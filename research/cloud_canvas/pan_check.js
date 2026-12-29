'use strict';
// Diagnostics only. The driver uses the workspace's own Space-pan capture.
// Never move a G6 item or change the camera from this probe.
window.panCheck=(()=>{
  let job=null;
  const assert=(ok,why)=>{if(!ok)throw Error(why);};
  const frame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
  const matrix=g=>Array.from(g.get('group').getMatrix());
  const selected=()=>[state.graphView.selectedAccount,state.graphView.selectedEdge,
    [...state.graphSelection.ids].sort()];
  const time=()=>performance.now();
  for (const name of ['keydown','pointerdown','pointermove','pointerup','keyup']) {
    window.addEventListener(name,e=>{
      if (!job || !e.isTrusted || name.startsWith('key') && e.key!==' ') return;
      const t=time();
      job.events.push({name,t:e.timeStamp,queue:t-e.timeStamp,onCanvas:e.target===job.el});
    },{capture:true,passive:true});
  }
  function label(target) {
    const v=state.graphView;
    const item=(target.edge?v.edgeItems:v.nodeItems).get(target.key);
    assert(item && !item.destroyed && item.getContainer().get('visible')!==false,'retired target');
    const s=labelShapes(item).find(s=>s.get('name')==='text-shape' && s.get('visible')!==false);
    assert(s && s.attr('text')===target.text && item.getModel().fundsLabel===target.text,'lost caption');
    const b=s.getCanvasBBox();
    return {item,b,x:(b.minX+b.maxX)/2,y:(b.minY+b.maxY)/2,px:s.attr('fontSize')*state.graph.getZoom()};
  }
  function plan(target) {
    const {x,y}=label(target),g=state.graph,el=g.get('canvas').get('el');
    const {left,top,width,height}=el.getBoundingClientRect();
    // Bring the caption to the middle on both axes. Keep start and end
    // well inside the canvas. Space owns the gesture even over a path.
    const dx=Math.round(width/2-x),dy=Math.round(height/2-y);
    const sx=Math.round(left+(width-dx)/2),sy=Math.round(top+(height-dy)/2);
    const ex=sx+dx,ey=sy+dy;
    assert(document.elementFromPoint(sx,sy)===el && document.elementFromPoint(ex,ey)===el,
      'pan endpoint covered');
    return [[sx,sy],[ex,ey]];
  }
  function arm() {
    const g=state.graph,v=state.graphView;
    assert(!job && graphCameraInteractionAllowed() && !v.surfacePan && !layoutJob,'busy');
    const current=job={g,v,data:state.lastGraph,ctx:caseContext(),el:g.get('canvas').get('el'),
      camera:matrix(g),selection:JSON.stringify(selected()),events:[],ticks:[]};
    function tick() {
      if (job!==current) return;
      current.ticks.push(time());
      requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  }
  async function finish(points) {
    const j=job,{g,v,events,camera}=j,limit=time()+30000;
    try {
      const [a,b]=points,dx=b[0]-a[0],dy=b[1]-a[1];
      let error,valid=0;
      while(valid<2) {
        await frame();
        assert(j.data===state.lastGraph && g===state.graph && !g.destroyed &&
          v===state.graphView && isCurrentCase(j.ctx),'binding changed');
        const m=matrix(g);
        error=Math.hypot(m[6]-camera[6]-dx,m[7]-camera[7]-dy);
        assert(m.every((e,i)=>i===6 || i===7 || e===camera[i]),'non-translation');
        assert(time()<limit,'pan did not settle '+JSON.stringify({dx,dy,error,events:events.map(e=>e.name)}));
        valid=error<=1.5 && !state.graphSelection.panMode() && !v.surfacePan && !v.gpu?.zooming &&
          !v.gpu?.settling && v.viewportFrame==null && !layoutJob && graphCameraInteractionAllowed()?valid+1:0;
      }
      const end=time();
      const [kd,pd,...rest]=events,up=rest.at(-1),pu=rest.at(-2);
      assert(kd?.name==='keydown' && pd?.name==='pointerdown' && pd.onCanvas &&
        up?.name==='keyup' && pu?.name==='pointerup' && rest.length>2 &&
        rest.slice(0,-2).every(e=>e.name==='pointermove'),'unexpected pan input');
      assert(j.selection===JSON.stringify(selected()),'selection changed');
      const ticks=[kd.t,...j.ticks.filter(t=>t>kd.t && t<end),end];
      const gap=Math.max(...ticks.slice(1).map((v,i)=>v-ticks[i]));
      return {elapsed:end-kd.t,tail:end-up.t,gap,error,events:events.length,
        queue:Math.max(...events.map(e=>e.queue))};
    } finally {job=null;}
  }
  async function observe(target) {
    const g=state.graph, c=g.get('canvas'), el=c.get('el');
    const scene=await sceneDigest(),frame=await auditVisibleFrame(),detail=clarity(true);
    const {pairs,...visible}=detail;
    const {overlays,blocked,...checks}=frame;
    const evidence={...scene,...checks,...visible,overlays,blocked,selection:selected()};
    if (!target) return {evidence};
    const {item,b,x,y,px}=label(target),rect=el.getBoundingClientRect();
    const owner=c.getShape(x,y,{type:'mousemove',buttons:0})?.get('parent')?.get('item');
    const same=([kind,key])=>key===target.key && (kind==='edge')===target.edge;
    const at=[x+rect.left,y+rect.top];
    const result={whole:b.minX>=0 && b.minY>=0 && b.maxX<=g.getWidth() && b.maxY<=g.getHeight(),
      owner:owner===item,exposed:document.elementFromPoint(...at)===el,
      free:!overlays.some(same) && !blocked.some(same),separate:!pairs.some(p=>p.includes(target.key)),
      readableSize:px>=13};
    return {evidence,result,at,px};
  }
  return {plan,arm,finish,observe};
})();
