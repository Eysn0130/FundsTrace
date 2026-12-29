'use strict';
window.auditCanvas = async (n, added, fan=0) => {
  const g = state.graph, data = state.lastGraph, view = state.graphView;
  const context=caseContext();
  const full = await (await fetch('/api/graph?'+new URLSearchParams({
    case_id:context.caseId,canvas_id:context.canvasId||0
  }))).json();
  if (!isCurrentCase(context) || data!==state.lastGraph) throw Error('retired graph audit');
  const assert = (v, msg) => { if (!v) throw Error(msg); };
  const object = x => x && typeof x === 'object';
  function compare(x,y,path) {
    if (x === y) return;
    if (!object(x) || !object(y) || Array.isArray(x)!==Array.isArray(y)
        || Object.keys(x).length!==Object.keys(y).length)
      throw Error(path+' mismatch '+String(x).slice(0,80)+' / '+String(y).slice(0,80));
    for (const key of Object.keys(x)) {
      assert(Object.hasOwn(y,key),'missing '+path+'.'+key);
      compare(x[key],y[key],path+'.'+key);
    }
  }
  // Plain GET may order graph rows differently. Index order is checked separately.
  const by = (xs,key) => Object.fromEntries(xs.map(x=>[key(x),x]));
  const group = x => ({...x, nodes:by(x.nodes,v=>v.account),edges:by(x.edges,edgeKey),
    tracked_ids:x.tracked_ids.slice().sort((a,b)=>a-b)});
  assert(full.nodes.length===n && full.edges.length===n+fan,'full size');
  compare(group(data),group(full),'graph');
  const idx = view.fullIndex;
  const ref = lab.reference(data);
  for (const key of ['nodeIds','mainNodeIds','edgeKeys']) compare([...idx[key]],[...ref[key]],key);
  assert(idx.incidentEdges.maxDegree===ref.incidentEdges.maxDegree,'max degree');
  for (const id of ref.nodeIds) {
    for (const kind of ['incoming','outgoing','neighbors','incidentEdges'])
      compare([...idx[kind].get(id)],[...ref[kind].get(id)],id+kind);
    assert(idx.nodeById.get(id)===ref.nodeById.get(id),'stale account');
  }
  const count = n+Number(added)+fan;
  const cents=BigInt(n-1)*1001n+(added?3n:0n)+BigInt(fan)*7n;
  const cny=String(cents/100n)+'.'+String(cents%100n).padStart(2,'0');
  compare(data.funds.totals,[
    {currency:'CNY',lower:'0.00',upper:cny,amount:null},
    {currency:'EUR',lower:'0.00',upper:'9999999999999999.99',amount:null}
  ],'whole graph bounded totals');
  assert(data.funds.observation_count===count,'whole graph observation count');
  const expected=Array.from({length:n+Number(added)},(_,i)=>i+1);
  for (let i=2;i<fan+2;i++) expected.push(n+i);
  compare(group(data).tracked_ids,expected,'membership');
  assert(data.nodes.length===n && data.edges.length===n+fan && g.getNodes().length===n && g.getEdges().length===n+fan,'scene size');
  for (let i=0;i<n;i++) {
    const source='A'+i, target='A'+((i+1)%n), key=edgeKey({source,target});
    const e=idx.edgeByKey.get(key), extra=i===0 && added;
    assert(e && e===ref.edgeByKey.get(key),'directed edge '+key);
    const amount=i===1?'9999999999999999.99':extra?'10.04':'10.01', currency=i===1?'EUR':'CNY';
    compare(e.ids.slice().sort((a,b)=>a-b),extra?[1,n+1]:[i+1],key);
    compare(e.amount_totals,[{currency,amount}],key);
    compare(e.funds.totals,[{currency,lower:'0.00',upper:amount,amount:null}],key);
    assert(e.cnt===e.ids.length && e.funds.observation_count===e.cnt,'count');
    const node=view.nodeItems.get(source).getModel(), edge=view.edgeItems.get(key).getModel();
    compare(node.data,idx.nodeById.get(source),'node model '+source);
    compare(edge.data,e,'edge model '+key);
    assert(Number.isFinite(node.x)&&Number.isFinite(node.y),'geometry');
    assert(edge.fundsLabel===edgeLabel(e),'edge label '+key);
  }
  if (fan) {
    const outgoing=idx.outgoing.get('A0');
    assert(outgoing.size===fan+1 && outgoing.has('A1'),'fan count');
    assert(idx.incidentEdges.get('A0').size===fan+2 && idx.incidentEdges.maxDegree===fan+2,'hub degree');
    assert(g.findById('A0').getEdges().length===fan+2,'G6 hub degree');
    for (let j=2;j<fan+2;j++) {
      const target='A'+j,key=edgeKey({source:'A0',target});
      const e=idx.edgeByKey.get(key),model=view.edgeItems.get(key)?.getModel();
      assert(outgoing.has(target) && e===ref.edgeByKey.get(key) && model?.target===target,'fan '+key);
      compare(e.ids,[n+j],key);
      compare(e.amount_totals,[{currency:'CNY',amount:'0.07'}],key);
      compare(e.funds.totals,[{currency:'CNY',lower:'0.00',upper:'0.07',amount:null}],key);
      assert(e.cnt===1 && e.funds.observation_count===1 && model.fundsLabel===edgeLabel(e),'fan facts');
      compare(model.data,e,'fan model '+key);
    }
  }
  return {checked:n};
};

window.clarity = (debug=false) => {
  const g=state.graph, w=g.getWidth(), h=g.getHeight(), boxes=[], pairs=[];
  let clipped=0, small=0, collisions=0, nodes=0, edges=0;
  for (const [kind,items] of [['node',g.getNodes()],['edge',g.getEdges()]]) {
    for (const item of items) {
      if (item.getContainer().get('visible')===false) continue;
      const text=labelShapes(item).find(s=>s.get('name')==='text-shape' && s.get('visible')!==false);
      if (!text || !text.attr('text')) continue;
      const b=text.getCanvasBBox();
      if (b.maxX<0 || b.maxY<0 || b.minX>w || b.minY>h) continue;
      if (b.minX<0 || b.minY<0 || b.maxX>w || b.maxY>h) clipped++;
      if (text.attr('fontSize')*g.getZoom()<10) small++;
      const id=kind==='node'?item.getModel().id:edgeKey(item.getModel());
      for (const a of boxes) if (b.minX<a.maxX && a.minX<b.maxX && b.minY<a.maxY && a.minY<b.maxY) {
        collisions++;
        if (debug) pairs.push([a.id,id]);
      }
      boxes.push({id,minX:b.minX,minY:b.minY,maxX:b.maxX,maxY:b.maxY});
      if (kind==='node') nodes++; else edges++;
    }
  }
  return {nodes,edges,clipped,small,collisions,...(debug?{pairs}:{})};
};

// Compare all model geometry, independent of G6 auto-generated item IDs.
window.sceneDigest = async (capture=false) => {
  const ordered = (_,x) => x && typeof x==='object' && !Array.isArray(x)
    ? Object.fromEntries(Object.keys(x).sort().map(k=>[k,x[k]])) : x;
  const hash = async rows => {
    const bytes = new TextEncoder().encode(JSON.stringify(rows,ordered));
    const digest = await crypto.subtle.digest('SHA-256',bytes);
    return Array.from(new Uint8Array(digest), b=>b.toString(16).padStart(2,'0')).join('');
  };
  const g = state.graph;
  const rows = items => items.map(item=>{
    const m=item.getModel();
    return [m.source?edgeKey(m):m.id,m.x,m.y,m.size,m.type,m.label,m.fundsLabel,m.controlPoints,m.lane,m.curvePolicy,
      m.style,m.labelCfg?.style];
  }).sort((a,b)=>a[0]<b[0]?-1:a[0]>b[0]?1:0);
  if (capture) return JSON.stringify([rows(g.getNodes()),rows(g.getEdges())]);
  const canvas=g.get('canvas').get('el');
  const pixels=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height);
  const bytes=await crypto.subtle.digest('SHA-256',pixels.data);
  const bitmap=Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,'0')).join('');
  return {bitmap,nodeHash:await hash(rows(g.getNodes())),edgeHash:await hash(rows(g.getEdges())),
    camera:g.get('group').getMatrix()};
};

// Run outside the timer, after preserving the live bitmap. Distinguish equal
// counts from equal readable content, placement, centre picks and draw order.
// The comparison intentionally records failures instead of fixing the drawing.
window.auditVisibleFrame = async () => {
  const g=state.graph, graph=state.lastGraph, canvas=g.get('canvas');
  const width=g.getWidth(), height=g.getHeight(), zoom=g.getZoom();
  const texts=[], boxes=[], picks=[];
  // G6 cannot see a DOM sibling over its target, and a pointer-transparent
  // legend can mask glyphs even when the browser still returns the canvas.
  const el=canvas.get('el'),rect=el.getBoundingClientRect();
  const controls=[],overlays=[],blocked=[];
  for (const host of document.querySelectorAll('#legend,#graphMinimapPanel,.graph-status-stack > :not(:empty),#drawer.open')) {
    const item=host.dataset.expanded==='false'?host.querySelector('.minimap-capsule'):host;
    if (!item?.checkVisibility({opacityProperty:true,visibilityProperty:true})) continue;
    const r=item.getBoundingClientRect();
    if (r.width>0 && r.height>0) controls.push({id:host.id,r});
  }
  let mismatched=0, wrongOwner=0, minimum=Infinity;
  const idOf=item=>{
    const m=item?.getModel();
    return !m?null:m.source!==undefined?edgeKey(m):m.id;
  };
  function target(item,kind,shape) {
    const b=shape.getCanvasBBox();
    if (b.maxX<0 || b.maxY<0 || b.minX>width || b.minY>height) return;
    const id=idOf(item), x=(b.minX+b.maxX)/2, y=(b.minY+b.maxY)/2;
    if (kind!=='body') {
      const text=shape.attr('text'), size=shape.attr('fontSize')*zoom;
      if (!Number.isFinite(size) || size<=0) throw Error('invalid text size '+id);
      if (text!==item.getModel().fundsLabel) mismatched++;
      minimum=Math.min(minimum,size);
      texts.push([kind,id,text]);
      boxes.push([kind,id,size,b.minX,b.minY,b.maxX,b.maxY]);
    }
    for (const c of controls) if (b.maxX+rect.left>c.r.left && b.minX+rect.left<c.r.right &&
        b.maxY+rect.top>c.r.top && b.minY+rect.top<c.r.bottom) overlays.push([kind,id,c.id]);
    if (x<0 || y<0 || x>=width || y>=height) return;
    const top=document.elementFromPoint(rect.left+x,rect.top+y);
    if (top!==el) blocked.push([kind,id,top?.id || top?.tagName || 'outside']);
    const owner=canvas.getShape(x,y,{type:'mousemove',buttons:0})?.get('parent')?.get('item');
    if (owner!==item) wrongOwner++;
    picks.push([kind,id,idOf(owner)]);
  }
  for (const [kind,items] of [['node',g.getNodes()],['edge',g.getEdges()]]) {
    for (const item of items) {
      if (item.getContainer().get('visible')===false) continue;
      if (kind==='node' && item.getKeyShape().get('visible')!==false)
        target(item,'body',item.getKeyShape());
      const text=labelShapes(item).find(s=>s.get('name')==='text-shape' && s.get('visible')!==false);
      if (text?.attr('text')) target(item,kind,text);
    }
  }
  const compare=(a,b)=>a[0]<b[0]?-1:a[0]>b[0]?1:a[1]<b[1]?-1:a[1]>b[1]?1:0;
  const digest=async value=>{
    const data=new TextEncoder().encode(JSON.stringify(value));
    const bytes=await crypto.subtle.digest('SHA-256',data);
    return Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,'0')).join('');
  };
  const paint=group=>g.get(group).get('children').map(child=>idOf(child.get('item')));
  const layers=[paint('nodeGroup'),paint('edgeGroup')];
  if (layers.some(ids=>ids.includes(null)) || layers[0].length!==graph.nodes.length ||
      layers[1].length!==graph.edges.length) throw Error('incomplete G6 group order');
  const [wire,order,labels,positions,hits]=await Promise.all([
    digest([graph.nodes.map(r=>r.account),graph.edges.map(edgeKey)]),digest(layers),
    digest(texts.sort(compare)),digest(boxes.sort(compare)),digest(picks.sort(compare))
  ]);
  if (graph!==state.lastGraph || g!==state.graph) throw Error('retired frame');
  return {wire,order,labels,positions,hits,visible:texts.length,minimum,targets:picks.length,
    mismatched,wrongOwner,overlays:overlays.sort(compare),blocked:blocked.sort(compare)};
};
