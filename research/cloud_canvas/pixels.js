// Capture the actual G6 canvas separately from UI chrome. Verify all readable
// targets in this camera, including caption alignment, never just item counts.
(distinct) => {
  const g=state.graph, canvas=g.get('canvas'), bitmap=canvas.get('el');
  const labels=[], bodies=[], paths=[];
  const identify=shape=>{
    const owner=shape?.get('parent')?.get('item')?.getModel();
    return owner?.source?edgeKey(owner):owner?.id;
  };
  const sample=(shape,id,kind)=>{
    const b=shape.getCanvasBBox();
    if (b.minX>=g.getWidth()||b.maxX<=0||b.minY>=g.getHeight()||b.maxY<=0) return;
    const x=(b.minX+b.maxX)/2,y=(b.minY+b.maxY)/2;
    const hit=identify(canvas.getShape(x,y,{type:'mousemove',buttons:0}));
    const row={id,kind,box:[b.minX,b.minY,b.maxX,b.maxY],hit,
      text:shape.attr('text'),size:shape.attr('fontSize')};
    (kind==='body'?bodies:labels).push(row);
  };
  for (const item of [...g.getNodes(),...g.getEdges()]) {
    if (item.getContainer().get('visible')===false) continue;
    const m=item.getModel(),id=m.source?edgeKey(m):m.id;
    const glyph=labelShapes(item).find(s=>s.get('name')==='text-shape'&&s.get('visible')!==false);
    if (glyph && glyph.attr('text')) sample(glyph,id,m.source?'edge':'node');
    if (!m.source) sample(item.getKeyShape(),id,'body');
    else {
      const s=item.getKeyShape(),b=s.getCanvasBBox();
      if (b.minX<g.getWidth() && b.maxX>0 && b.minY<g.getHeight() && b.maxY>0)
        paths.push({id,path:s.attr('path'),stroke:s.attr('stroke'),arrow:s.attr('endArrow')});
    }
  }
  const ordered=rows=>rows.sort((a,b)=>a.id<b.id?-1:a.id>b.id?1:0);
  // Approximate intersections independently of the picker. Subdivide
  // visible Q paths to subpixel accuracy on the comparison grid.
  const segmentList=[];
  const point=(x,y)=>g.getCanvasByPoint(x,y);
  for (const {id,path} of paths) {
    if (path?.length!==2 || path[0][0]!=='M' || path[1][0]!=='Q') continue;
    const [,x,y]=path[0], [,a,b,u,v]=path[1];
    const steps=Math.min(4096,Math.max(8,Math.ceil(Math.sqrt(
      Math.hypot(x+u-2*a,y+v-2*b)*g.getZoom()/.025))));
    let prev=point(x,y);
    for (let i=1;i<=steps;i++) {
      const t=i/steps,s=1-t;
      const next=point(s*s*x+2*s*t*a+t*t*u,s*s*y+2*s*t*b+t*t*v);
      if (Math.max(prev.x,next.x)>=0 && Math.min(prev.x,next.x)<g.getWidth() &&
          Math.max(prev.y,next.y)>=0 && Math.min(prev.y,next.y)<g.getHeight())
        segmentList.push({id,p:prev,dx:next.x-prev.x,dy:next.y-prev.y});
      prev=next;
    }
  }
  // Verification only. One getShape per exact binary coordinate per
  // synchronous snapshot. No rounding, no cache across frames or inputs.
  // The 'audit' control additionally calls G6 for every repeated hit.
  const crossings=[],points=new Map();
  let checked=0;
  const at=(x,y)=>{
    const pick=()=>identify(canvas.getShape(x,y,{type:'mousemove',buttons:0}));
    if (!distinct) return pick();
    let ys=points.get(x);
    if (!ys) points.set(x,ys=new Map());
    if (!ys.has(y)) {ys.set(y,pick());checked++;}
    else if (distinct==='audit' && ys.get(y)!==pick()) throw Error('unstable repeated G6 hit');
    return ys.get(y);
  };
  for (let i=0;i<segmentList.length;i++) {
    const a=segmentList[i];
    for (let j=0;j<i;j++) {
      const b=segmentList[j];
      if (a.id===b.id) continue;
      const det=a.dx*b.dy-a.dy*b.dx;
      if (!det) continue;
      const dx=b.p.x-a.p.x,dy=b.p.y-a.p.y;
      const t=(dx*b.dy-dy*b.dx)/det, u=(dx*a.dy-dy*a.dx)/det;
      if (t<0 || t>=1 || u<0 || u>=1) continue;
      const x=a.p.x+t*a.dx,y=a.p.y+t*a.dy;
      if (x<0 || x>=g.getWidth() || y<0 || y>=g.getHeight()) continue;
      const hit=at(x,y);
      crossings.push({id:[a.id,b.id].sort().join(' / '),
        x:distinct?x:+x.toFixed(3),y:distinct?y:+y.toFixed(3),hit});
    }
  }
  const visibleIds=new Set(paths.map(r=>r.id));
  const order=(g.get('edgeGroup')?.get('children')||[]).flatMap(group=>{
    const model=group.get('item')?.getModel();
    const id=model && edgeKey(model);
    return visibleIds.has(id)?[id]:[];
  });
  const records=ordered(crossings);
  const report=distinct?{pairs:records.length,checked,text:JSON.stringify(records)}:records;
  return {order,crossings:report,labels:ordered(labels),bodies:ordered(bodies),paths:ordered(paths),
    ratio:bitmap.width/g.getWidth(),png:bitmap.toDataURL()};
}
