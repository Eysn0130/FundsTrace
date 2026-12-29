'use strict';
// One trusted gesture at a time. No changes to the application input handlers.
// Stop the clock only after the native interaction has actually taken effect,
// any temporary pan/zoom surface has retired, and G6 can pick the moved node.
window.operatorProbe=(()=>{
  let job=null;
  const frame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
  const now=()=>performance.now();
  function assert(ok,why) { if (!ok) throw Error(why); }
  const canvas=g=>g.get('canvas');
  const id='A102';
  function position(g) {
    const m=g.findById(id).getModel();
    return [m.x,m.y];
  }
  function pose(g) {
    return {matrix:gestures.matrix(),selected:[...state.graphSelection.ids],node:position(g)};
  }
  function background() {
    const g=state.graph, c=canvas(g), element=c.get('el'), r=element.getBoundingClientRect();
    const p=g.getClientByPoint(...position(g));
    for (const dx of [85,-85,95,-95,115,-115]) for (const dy of [63,-63,48,-48]) {
      const x=Math.round(p.x+dx),y=Math.round(p.y+dy);
      if (document.elementFromPoint(x,y)!==element) continue;
      if (!c.getShape(x-r.left,y-r.top,{type:'mousemove',buttons:0})) return [x,y];
    }
    throw Error('no unobstructed nearby background');
  }
  function observe(e) {
    const j=job;
    if (!j || !e.isTrusted) return;
    const t=now(), sample={event:e.type,t:e.timeStamp,dispatch:t,canvas:e.target===j.element};
    j.inputs.push(sample);
    if (e.type==='wheel') {
      sample.delta=e.deltaY;
      const r=j.element.getBoundingClientRect();
      const x=e.clientX-r.left,y=e.clientY-r.top;
      j.focal={x,y,world:j.graph.getPointByCanvas(x,y)};
    }
    requestAnimationFrame(()=>requestAnimationFrame(()=>{sample.end=now();}));
  }
  for (const key of ['wheel','pointerdown','pointerup','pointermove','click']) {
    document.addEventListener(key,observe,{passive:true,capture:true});
  }
  function begin(kind) {
    const g=state.graph,v=state.graphView;
    assert(!job && graphCameraInteractionAllowed() && !v.surfacePan && !v.gpu?.zooming &&
      !v.gpu?.settling && gestures.pickNode(id),'camera not ready for '+kind);
    const prior=pose(g);
    if (kind==='select') assert(!prior.selected.length,'previous selection retained');
    else assert(prior.selected.includes(id),'selection lost before '+kind);
    const j=job={kind,graph:g,view:v,context:caseContext(),data:state.lastGraph,
      before:prior,element:canvas(g).get('el'),inputs:[],ticks:[],began:now()};
    function tick() {
      if (job!==j) return;
      j.ticks.push(now());
      requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  }
  async function finish() {
    const j=job;
    assert(j,'missing gesture');
    try {
      const {kind,graph:g,view:v,before,inputs,element}=j;
      const wheel=kind==='in' || kind==='out';
      const down=wheel?'wheel':'pointerdown';
      let good=0, firstChange=null;
      while (good<2) {
        await frame();
        assert(isCurrentCase(j.context) && state.graph===g && state.lastGraph===j.data &&
          state.graphView===v && !g.destroyed,'retired camera');
        const moved=kind==='select'?state.graphSelection.ids.has(id)
          :kind==='drag'?Math.hypot(...position(g).map((x,i)=>x-before.node[i]))>5
          :kind==='pan'?Math.hypot(...gestures.matrix().slice(6,8).map((x,i)=>x-before.matrix[6+i]))>5
          :Math.abs(g.getZoom()-before.matrix[0])>.001;
        if (moved && firstChange===null) firstChange=now();
        assert(now()-j.began<30000,'unsettled '+kind+' '+JSON.stringify({
          moved,frames:j.ticks.length,events:inputs.map(e=>e.event),camera:gestures.matrix(),
          surface:!!v.surfacePan,zooming:v.gpu?.zooming,settling:v.gpu?.settling}));
        good=moved && inputs.length && inputs.every(e=>e.end) &&
          (!wheel || j.focal) && graphCameraInteractionAllowed() && !state.graphLoading &&
          !FundsCanvasEditor.history.status().busy && !state.graphSelection.status().dragging &&
          !v.surfacePan && !v.gpu?.zooming && !v.gpu?.settling && v.viewportFrame==null?good+1:0;
      }
      const start=inputs.find(e=>e.event===down);
      assert(start?.canvas && inputs.filter(e=>e.event===down).length===1,'wrong input target '+kind);
      if (!wheel) assert(inputs.some(e=>e.event==='pointerup'),'incomplete pointer gesture');
      const contact=inputs.filter(e=>e.t>=start.t);
      const end=contact.at(-1), after=pose(g);
      assert(after.selected.length===1 && after.selected[0]===id,'lost selection on '+kind);
      const p=g.getClientByPoint(...after.node);
      assert(document.elementFromPoint(p.x,p.y)===element && gestures.pickNode(id),'lost pick on '+kind);
      const ready=now();
      const ticks=[start.t,...j.ticks.filter(t=>t>start.t && t<ready),ready];
      const gaps=ticks.slice(1).map((v,i)=>v-ticks[i]);
      let anchor=null;
      if (wheel) {
        const {world,x,y}=j.focal;
        const final=g.getCanvasByPoint(world.x,world.y);
        anchor=Math.hypot(x-final.x,y-final.y);
        assert((kind==='in'?1:-1)*(after.matrix[0]-before.matrix[0])>0,'wrong wheel direction');
      }
      return {kind,before,after,anchor,delta:start.delta,ready:ready-start.t,tail:ready-end.t,
        first:firstChange-start.t,gaps,
        inputs:contact.map(e=>[e.event,e.dispatch-e.t,e.end-e.t,e.canvas])};
    } finally {job=null;}
  }
  return {begin,finish,background};
})();
