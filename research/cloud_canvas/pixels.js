// Capture the actual G6 canvas separately from UI chrome. Verify all readable
// targets in this camera, including caption alignment, never just item counts.
() => {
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
  return {labels:ordered(labels),bodies:ordered(bodies),paths:ordered(paths),
    ratio:bitmap.width/g.getWidth(),png:bitmap.toDataURL()};
}
