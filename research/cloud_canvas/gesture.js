'use strict';
// Input probes use trusted Playwright actions. Never synthesize money or hits.
window.gestures=(()=>{
  const key=(i,j)=>edgeKey({source:'A'+i,target:'A'+j});
  const node=id=>state.graph.findById(id).getModel();
  const point=id=>{const {x,y}=node(id);return state.graph.getClientByPoint(x,y);};
  const matrix=()=>Array.from(state.graph.get('group').getMatrix());
  const raf=()=>new Promise(resolve=>requestAnimationFrame(resolve));
  const check=(v,what)=>{if(!v) throw Error(what);};
  let pinnedBend;
  function layout(dense) {
    const positions=state.positions;
    for (const {account} of state.lastGraph.nodes) {
      const i=Number(account.slice(1)), w=dense?10:100, row=Math.floor(i/w);
      positions[account]={x:((row%2?w-1-i%w:i%w)-2)*230,y:(row-1)*145};
    }
    if (dense) {
      // Crossing horizontal spans share their initial label midpoint.
      const fixture=[[-410,-230],[410,-230],[-260,-230],[260,-230],
        [-320,200],[320,200],[-400,305],[400,305],[-425,-55],[425,55]];
      fixture.forEach(([x,y],i)=>positions['A'+i]={x,y});
      for (let i=10;i<20;i++) positions['A'+i]={x:(i-15)*230,y:600};
    }
    state.edgeTypes[key(4,5)]='quadratic';
    pinnedBend=dense?{x:-10,y:115}:{x:575,y:-240};
    state.edgeBendPos[key(4,5)]=[{...pinnedBend}];
    state.edgeLabelPos[key(4,5)]=.37;
    state.edgeLabelPos[key(2,3)]=.5;
    state.forceFit=false;
    renderGraph();
    state.graph.zoomTo(1);
    if (dense) {
      const origin=state.graph.getCanvasByPoint(0,0);
      state.graph.translate(state.graph.getWidth()/2-origin.x,state.graph.getHeight()/2-origin.y);
    } else state.graph.focusItem(state.graph.findById('A102'),false);
    applyGraphViewport(true);
    state.graph.paint();
  }
  function inspect() {
    return {matrix:matrix(),selected:[...state.graphSelection.ids],
      history:FundsCanvasEditor.history.status(),zoom:state.graph.getZoom(),labels:{...state.edgeLabelPos},
      bends:JSON.parse(JSON.stringify(state.edgeBendPos)),nodes:state.graph.getNodes().length,
      edges:state.graph.getEdges().length, tracked:state.tracked.size};
  }
  function pick(item) {
    const m=item.getModel();
    const text=m.source && labelShapes(item).find(s=>s.get('name')==='text-shape');
    const pos=text?text.getCanvasBBox():null;
    const p=pos?{x:(pos.minX+pos.maxX)/2,y:(pos.minY+pos.maxY)/2}:state.graph.getCanvasByPoint(m.x,m.y);
    const hit=state.graph.get('canvas').getShape(p.x,p.y,{type:'mousemove',buttons:0});
    return hit?.get('parent')?.get('item')===item;
  }
  // Independent of the planner. Sample rendered strokes through text boxes
  // at approximately one CSS pixel, including crossings between remote nodes.
  function clearance() {
    const g=state.graph, labels=[], ranges=[];
    for (const item of g.getEdges()) {
      if (item.getContainer().get('visible')===false) continue;
      const shape=item.getKeyShape(), id=edgeKey(item.getModel());
      const glyph=labelShapes(item).find(s=>s.get('name')==='text-shape' &&
        s.get('visible')!==false && s.attr('text'));
      if (glyph) {
        const b=glyph.getCanvasBBox();
        if (b.minX>=0 && b.minY>=0 && b.maxX<=g.getWidth() && b.maxY<=g.getHeight())
          labels.push({id,b,text:glyph.attr('text')});
      }
      const path=edgePts(item);
      if (path && shape.getPoint) ranges.push({id,path});
    }
    const hits=new Set();
    let points=0;
    for (const {id,path} of ranges) {
      const count=Math.min(64000,Math.ceil(path.total*g.getZoom()));
      for (let i=0;i<=count;i++) {
        const v=ptAtRatio(path,i/count), p=g.getCanvasByPoint(v.x,v.y);
        if (p.x<0 || p.y<0 || p.x>g.getWidth() || p.y>g.getHeight()) continue;
        points++;
        for (const {id:other,b} of labels) if (other!==id &&
            p.x>=b.minX && p.x<=b.maxX && p.y>=b.minY && p.y<=b.maxY)
          hits.add(id+' / '+other);
      }
    }
    const overlaps=[];
    for (let i=0;i<labels.length;i++) for (let j=0;j<i;j++) {
      const {b:a,id}=labels[i], {b,id:other}=labels[j];
      if (a.minX<b.maxX && a.maxX>b.minX && a.minY<b.maxY && a.maxY>b.minY) overlaps.push([id,other]);
    }
    return {points,overlaps,hits:[...hits].sort(),texts:labels.map(row=>[row.id,row.text]).sort()};
  }
  function verifyPlacement(keys,expected=pinnedBend) {
    const view=state.graphView;
    for (const k of keys) {
      const item=view.edgeItems.get(k);
      check(pick(item),'moved label pick '+k);
      const geometry=view.edgeLabelGeometry.get(k);
      const p=ptAtRatio(edgePts(item),state.edgeLabelPos[k]);
      check(Math.hypot(p.x-geometry.anchor.x,p.y-geometry.anchor.y)<.01,'label detached');
      const clip=view.clipIndex;
      if (clip) check(clip.query({minX:p.x-1,minY:p.y-1,maxX:p.x+1,maxY:p.y+1}).edgeKeys.has(k),'label clip');
    }
    check(state.edgeLabelPos[key(4,5)]===.37 && state.edgeLabelPos[key(2,3)]===.5,'manual ratio lost');
    const saved=state.edgeBendPos[key(4,5)];
    check(saved?.length===1 && saved[0].x===expected.x && saved[0].y===expected.y,'manual bend lost');
    return true;
  }
  function verifyViewport() {
    const clip=state.graphView.clipIndex;
    const bounds=graphViewportRect();
    const result=clip?.query(bounds);
    let tested=0,crossings=0;
    const inside=p=>p.x>bounds.minX && p.x<bounds.maxX && p.y>bounds.minY && p.y<bounds.maxY;
    for (const n of state.graph.getNodes()) {
      const m=n.getModel();
      if (!inside(m)) continue;
      check(!clip || result.nodeIds.has(m.id),'missing visible node '+m.id);
      tested++;
    }
    for (const e of state.graph.getEdges()) {
      const m=e.getModel();
      if (inside(node(m.source)) || inside(node(m.target))) continue;
      const shape=e.getKeyShape();
      if (!shape?.getPoint) continue;
      for (const t of [.1,.25,.5,.75,.9]) {
        const p=shape.getPoint(t);
        if (p && inside(p)) {
          check(!clip || result.edgeKeys.has(edgeKey(m)),'missing crossing '+edgeKey(m));
          crossings++;
          break;
        }
      }
    }
    return {tested,crossings,indexed:!!clip};
  }
  let frame,last,active=false,frames=[],inputs=[],next=[];
  for (const type of ['pointerdown','pointermove','pointerup','wheel','click']) {
    document.addEventListener(type,event=>{
      if (!active || !event.isTrusted) return;
      const start=event.timeStamp;
      inputs.push(performance.now()-start);
      requestAnimationFrame(()=>requestAnimationFrame(()=>{if (active) next.push(performance.now()-start);}));
    },{capture:true,passive:true});
  }
  function start() {
    active=true;
    frames=[];inputs=[];next=[];
    last=performance.now();
    function tick() {
      const now=performance.now();
      frames.push(now-last);
      last=now;
      frame=requestAnimationFrame(tick);
    }
    frame=requestAnimationFrame(tick);
  }
  async function finish() {
    await raf();await raf();await raf();
    cancelAnimationFrame(frame);
    active=false;
    const summarize=a=>{
      a.sort((x,y)=>x-y);
      return [a.length,...[.5,.95,1].map(p=>a[Math.ceil(p*a.length)-1])];
    };
    return {frames:summarize(frames),input:summarize(inputs),twoFrames:summarize(next)};
  }
  return {layout,inspect,point,matrix,clearance,verifyPlacement,verifyViewport,start,finish,
    pickNode:id=>pick(state.graph.findById(id)),position:id=>[node(id).x,node(id).y]};
})();
