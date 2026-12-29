'use strict';
// Exhaustive on the live G6 items, independent of the viewport candidate set.
// A sampled interior point proves inclusion. Merely overlapping the bounding
// box of a quadratic is not sufficient to require that curve in the viewport.
window.canvasCoverage=()=>{
  const g=state.graph, view=state.graphView, canvas=g.get('canvas');
  const w=g.getWidth(),h=g.getHeight(),clip=view.clipIndex?.query(graphViewportRect());
  const inside=p=>p.x>1 && p.x<w-1 && p.y>1 && p.y<h-1;
  const inBox=b=>b.minX>1 && b.minY>1 && b.maxX<w-1 && b.maxY<h-1;
  const center=b=>({x:(b.minX+b.maxX)/2,y:(b.minY+b.maxY)/2});
  const boxAt=(b,p)=>b.minX<=p.x && b.maxX>=p.x && b.minY<=p.y && b.maxY>=p.y;
  const mid=(p,q)=>({x:(p.x+q.x)/2,y:(p.y+q.y)/2});
  const overlap=(a,b)=>a.minX<b.maxX && a.maxX>b.minX && a.minY<b.maxY && a.maxY>b.minY;
  const point=(x,y)=>g.getCanvasByPoint(x,y);
  function interior(points,depth=0) {
    if (points.every(p=>p.x<=1) || points.every(p=>p.y<=1) ||
        points.every(p=>p.x>=w-1) || points.every(p=>p.y>=h-1)) return false;
    if (inside(points[0]) || inside(points.at(-1))) return true;
    if (depth===14) return false;
    const left=[],right=[];
    for (let row=points;row.length;) {
      left.push(row[0]);
      right.push(row.at(-1));
      row=row.slice(1).map((p,i)=>mid(row[i],p));
    }
    return interior(left,depth+1) || interior(right.reverse(),depth+1);
  }
  function crosses(path) {
    if (!Array.isArray(path)) return null;
    let last;
    for (const [op,...values] of path) {
      if (!['M','L','Q','C'].includes(op) || !values.every(Number.isFinite)) return null;
      const points=[];
      for(let i=0;i<values.length;i+=2) points.push(point(values[i],values[i+1]));
      if (last && op!=='M' && interior([last,...points])) return true;
      last=points.at(-1);
    }
    return false;
  }
  const stats={indexed:!!clip,nodes:0,paths:0,through:0,unmeasured:0,missing:[],invisible:[],
    labels:0,clipped:0,tiny:0,overlap:0,bodyOverlap:0,bodyPicks:0,textPicks:0,ambiguous:0,
    missed:[],misplaced:[],outOfIndex:[],minFont:Infinity};
  const bodies=[],texts=[],onScreen=new Set();
  function requireItem(item,id,kind) {
    if (clip && !clip[kind].has(id)) stats.missing.push(id);
    if (item.getContainer().get('visible')===false) stats.invisible.push(id);
  }
  for (const item of g.getNodes()) {
    const m=item.getModel();
    if (!inside(point(m.x,m.y))) continue;
    stats.nodes++;
    onScreen.add(m.id);
    requireItem(item,m.id,'nodeIds');
    bodies.push({id:m.id,item,b:item.getKeyShape().getCanvasBBox()});
  }
  for (const item of g.getEdges()) {
    const m=item.getModel(),id=edgeKey(m);
    const hit=crosses(item.getKeyShape().attr('path'));
    if (hit==null) stats.unmeasured++;
    if (!hit) continue;
    stats.paths++;
    if (!onScreen.has(m.source) && !onScreen.has(m.target)) stats.through++;
    requireItem(item,id,'edgeKeys');
  }
  for (const items of [g.getNodes(),g.getEdges()]) for (const item of items) {
    const m=item.getModel(),edge=m.source!==undefined,id=edge?edgeKey(m):m.id;
    const shape=labelShapes(item).find(s=>s.get('name')==='text-shape');
    if (!shape || !shape.attr('text')) continue;
    const b=shape.getCanvasBBox();
    if (!overlap(b,{minX:0,minY:0,maxX:w,maxY:h})) continue;
    stats.labels++;
    const size=shape.attr('fontSize')*g.getZoom();
    stats.minFont=Math.min(stats.minFont,size);
    if (size<10) stats.tiny++;
    if (shape.get('visible')===false || item.getContainer().get('visible')===false)
      stats.invisible.push('text '+id);
    if (clip && !clip[edge?'edgeKeys':'nodeIds'].has(id)) stats.outOfIndex.push(id);
    if (shape.attr('text')!==m.fundsLabel) stats.misplaced.push(id);
    if (!inBox(b)) stats.clipped++;
    for (const other of texts) if (overlap(b,other.b)) stats.overlap++;
    for (const body of bodies) if (overlap(b,body.b)) stats.bodyOverlap++;
    texts.push({id,item,b});
  }
  const targets=[...bodies,...texts];
  for (const row of targets) {
    const p=center(row.b);
    if (!inside(p)) continue;
    const shape=canvas.getShape(p.x,p.y,{type:'mousemove',buttons:0});
    const item=shape?.get('parent')?.get('item');
    if (item===row.item) {
      if (bodies.includes(row)) stats.bodyPicks++;else stats.textPicks++;
    } else if (item && targets.some(t=>t.item===item && boxAt(t.b,p))) {
      stats.ambiguous++;
    } else {
      const m=item?.getModel();
      stats.missed.push({id:row.id,target:m?.source!==undefined?edgeKey(m):m?.id,position:p});
    }
  }
  return stats;
};
