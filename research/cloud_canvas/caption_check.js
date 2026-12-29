'use strict';
// Independent browser checks. Walk every G6 group, without clip index,
// list metadata or the chosen G6 mouse owner defining the reference.
window.captionAudit=(()=>{
  const require=(ok,why)=>{if (!ok) throw Error(why);};
  const el=id=>document.getElementById(id);
  const box=()=>el('labCaptions');
  const list=()=>box().querySelector('ol');
  const button=()=>el('labOpenCaptions');
  const selected=new Set();
  let expected,reference,stamp,ms;
  const pose=()=>{
    const g=state.graph;
    return JSON.stringify([
      g.get('group').getMatrix(),state.edgeBendPos,state.edgeLabelPos,
      g.getNodes().map(x=>{const n=x.getModel();return [n.id,n.x,n.y];}).sort(),
      g.getEdges().map(x=>{const m=x.getModel();
        return [m.source,m.target,m.type,m.curvePolicy,m.controlPoints,m.fundsLabel];}).sort(),
      [...state.tracked].sort(),FundsCanvasEditor.history.status().count
    ]);
  };
  const stable=()=>{
    require(pose()===stamp && state.lastGraph===reference,'view, labels, membership or geometry changed');
    return true;
  };
  function prepare(wide) {
    const g=state.graph;
    if (!wide) {
      gestures.layout(true);
      // Deliberately coincident endpoint and text shapes. A single hit
      // owner cannot identify both independent directed relationships.
      // Use the same unit-zoom positions for wide and compact screens.
      // The old 820px span left both endpoint pairs outside the narrow plot.
      state.positions.A0={x:-240,y:-145};
      state.positions.A1={x:240,y:-145};
      state.positions.A2={...state.positions.A0};
      state.positions.A3={...state.positions.A1};
      for (const key of ['A0=>A1','A2=>A3']) {
        state.edgeTypes[key]='quadratic';
        state.edgeBendPos[key]=[{x:0,y:-90}];
        state.edgeLabelPos[key]=.5;
      }
      renderGraph();
      g.zoomTo(1);
      const pt=g.getCanvasByPoint(0,0);
      g.translate(g.getWidth()/2-pt.x,g.getHeight()/2-pt.y);
    } else {
      gestures.layout(false);
      fitGraph(1,{rebuild:true});
    }
    applyGraphViewport(true);
    g.paint();
  }
  function inspect(full) {
    const g=state.graph,c=g.get('canvas'),w=g.getWidth(),h=g.getHeight();
    const data=[],wrong=[];
    for (const item of [...g.getNodes(),...g.getEdges()]) {
      const group=item.getContainer(),m=item.getModel();
      if (group.get('visible')===false) continue;
      const edge=m.source!==undefined;
      const key=edge?m.source+'=>'+m.target:m.id;
      for (const shape of group.get('children')) {
        if (shape.get('name')!=='text-shape' || shape.get('visible')===false || !shape.attr('text')) continue;
        const r=shape.getCanvasBBox();
        if (!(r.maxX>0 && r.maxY>0 && r.minX<w && r.minY<h)) continue;
        const title=edge?'关系 · '+m.source+' → '+m.target:'账户 · '+m.id;
        const clipped=r.minX<0 || r.minY<0 || r.maxX>w || r.maxY>h;
        require(shape.attr('text')===m.fundsLabel,'native caption '+key);
        data.push({x:r.minX,y:r.minY,key,edge,clipped,title,value:m.fundsLabel});
        if (full || clipped) continue;
        const hit=c.getShape((r.minX+r.maxX)/2,(r.minY+r.maxY)/2,{type:'mousemove',buttons:0});
        if (hit?.get('parent')?.get('item')!==item) wrong.push(key);
      }
    }
    data.sort((a,b)=>a.y-b.y || a.x-b.x || +a.edge-Number(b.edge) ||
      (a.key===b.key?0:a.key<b.key?-1:1));
    if (!full) for (const key of ['A0','A1','A2','A3','A0=>A1','A2=>A3'])
      require(data.some(row=>row.key===key && !row.clipped),'missing complete test caption '+key);
    expected=data;
    reference=state.lastGraph;stamp=pose();selected.clear();
    return {total:data.length,edges:data.filter(item=>item.edge).length,
      clipped:data.filter(item=>item.clipped).length,wrong,zoom:g.getZoom()};
  }
  function measure() {
    ms=null;
    button().addEventListener('click',e=>{
      require(e.isTrusted,'missing trusted caption action');
      const start=e.timeStamp,begin=performance.now();
      let max=0,frames=0,last=begin;
      function tick() {
        const now=performance.now();
        max=Math.max(max,now-last);last=now;frames++;
        if (!box().open || list().getAttribute('aria-busy')!=='false')
          return requestAnimationFrame(tick);
        requestAnimationFrame(()=>{
          const end=performance.now();
          ms={queue:begin-start,ready:end-start,maxGap:Math.max(max,end-last),frames};
        });
      }
      requestAnimationFrame(tick);
    },{once:true,capture:true});
  }
  function luminance(value) {
    const rgb=value.match(/^rgb\((\d+), (\d+), (\d+)\)$/);
    require(rgb,'expected solid text or surface '+value);
    const [r,g,b]=rgb.slice(1).map(x=>{
      const v=Number(x)/255;
      return v<=.04045?v/12.92:((v+.055)/1.055)**2.4;
    });
    return .2126*r+.7152*g+.0722*b;
  }
  function contrast(element) {
    let background;
    for (let el=element;el;el=el.parentElement) {
      const style=getComputedStyle(el);
      require(style.opacity==='1' && style.backgroundImage==='none','unexpected caption compositing');
      if (style.backgroundColor!=='rgba(0, 0, 0, 0)') {background=style.backgroundColor;break;}
    }
    const a=luminance(getComputedStyle(element).color),b=luminance(background);
    return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
  }
  function checkPage(offset) {
    const entries=Array.from(list().children),root=box(),r=root.getBoundingClientRect();
    require(offset>0 || document.activeElement===root.querySelector('input'),'initial search focus');
    require(entries.length===Math.min(expected.length-offset,50),'page length '+offset+' '+entries.length);
    require(root.scrollWidth<=root.clientWidth+1 && list().scrollWidth<=list().clientWidth+1 &&
      r.top>=0 && r.left>=0 && r.bottom<=innerHeight+1 && r.right<=innerWidth+1,'clipped list');
    const [prior,next]=root.querySelectorAll('footer button');
    require(prior.disabled===(offset===0) && next.disabled===(offset+50>=expected.length),'page state');
    const readable=[],ratios=[];
    for (const [i,row] of entries.entries()) {
      const want=expected[offset+i],seen=row.querySelector('small').textContent;
      require(seen===want.title+(want.clipped?' · 边界处':'') &&
        row.querySelector('span').textContent===want.value &&
        row.querySelector('button').getAttribute('aria-label')==='查看详情 · '+want.title,
        'unexpected caption '+(offset+i)+' '+want.key+' '+seen);
      require(!selected.has(want.key),'duplicate entry '+want.key);
      selected.add(want.key);
      const label=row.querySelector('span');
      require(label.checkVisibility({opacityProperty:true,visibilityProperty:true}),'invisible entry');
      const limit=row.querySelector('button').getBoundingClientRect().left;
      const outer=row.getBoundingClientRect();
      for (const text of [label,row.querySelector('small')]) {
        const range=document.createRange();range.selectNodeContents(text);
        const rects=Array.from(range.getClientRects());
        require(rects.length && rects.every(b=>b.left>=outer.left-1 && b.right<=limit+1 &&
          b.top>=outer.top-1 && b.bottom<=outer.bottom+1),'caption crosses control or row '+want.key);
        ratios.push(contrast(text));
      }
      readable.push(parseFloat(getComputedStyle(label).fontSize));
    }
    return {min:Math.min(...readable),contrast:Math.min(...ratios),seen:selected.size};
  }
  function reject(name) {
    const node=list().querySelector('button'),v=state.graphView,p=state.lastGraph;
    const options={
      case:[state,'caseId',-1],canvas:[state,'canvasId',-1],
      caseABA:[state,'caseGeneration',state.caseGeneration+2],
      canvasABA:[state,'canvasGeneration',state.canvasGeneration+2],
      view:[v,'revision',v.revision+1],index:[v,'index',{}],full:[v,'fullIndex',{}],
      loading:[state,'graphLoading',true],failed:[state,'screenFailed',true],
      publication:[state,'lastGraph',{...p}],conflict:[state,'screenRefreshRequired',true],
      membership:[state,'tracked',new Set(state.tracked)],
      analysis:[p,'analysis_revision','obsolete'],digest:[p,'membership_digest','retired'],
      resolution:[p,'resolution_revision','retired']
    };
    const [obj,key,value]=options[name],before=obj[key],had=Object.hasOwn(obj,key);
    try {obj[key]=value;node.click();}
    finally {if(had) obj[key]=before;else delete obj[key];}
    require(!box().open && !el('drawer').classList.contains('open'),'stale drawer '+name);
    node.click();
    require(!el('drawer').classList.contains('open'),'detached action '+name);
    return stable();
  }
  function escapeRace() {
    button().click();
    const held=box().open && list().getAttribute('aria-busy')==='true';
    box().querySelector('header button').click();
    return held && !box().open;
  }
  return {prepare,inspect,measure,checkPage,reject,escapeRace,stable,result:()=>ms};
})();
