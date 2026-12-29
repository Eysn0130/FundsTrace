// Executed in a fresh context with the network disabled, over the actual
// downloaded HTML. Compare against a fresh parse of its embedded evidence.
async n=>{
  const g=window.__g;
  if (!g || G6.version!=='4.8.19') throw Error('missing offline G6');
  const line=Array.from(document.scripts,s=>s.textContent).find(s=>s.includes('var DATA = '));
  const raw=line.split('var DATA = ')[1].split(';\nfunction buildWM(')[0];
  const data=JSON.parse(raw);
  const key=e=>JSON.stringify([e.source,e.target]);
  const eq=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  const coverage={nodes:0,edges:0,hidden:0,tiny:0,clipped:0,zoom:g.getZoom()};
  const w=g.getWidth(),h=g.getHeight();
  for (const kind of ['nodes','edges']) {
    const node=kind==='nodes';
    const ids=new Map(data[kind].map(x=>[node?x.id:key(x),x]));
    const items=node?g.getNodes():g.getEdges();
    if (ids.size!==n || items.length!==n) throw Error('offline size '+kind);
    for (const item of items) {
      const m=item.getModel(), id=node?m.id:key(m), expected=ids.get(id);
      if (!expected || !eq(m.data,expected.data) || m.label!==expected.label ||
          m.labelVisible!==expected.labelVisible) throw Error('offline fact '+id);
      ids.delete(id);
      if (node && (m.x!==expected.x || m.y!==expected.y)) throw Error('offline position '+id);
      if (!node && (m.labelRatio!==expected.labelRatio && expected.labelManual ||
          expected.routeManual && !eq(m.controlPoints,expected.controlPoints))) throw Error('manual '+id);
      const label=item.getContainer().get('children').find(s=>s.get('name')==='text-shape');
      if (!label || label.get('visible')===false || !label.attr('text') ||
          item.getContainer().get('visible')===false) {coverage.hidden++;continue;}
      const b=label.getCanvasBBox();
      if (b.minX<0 || b.minY<0 || b.maxX>w || b.maxY>h) coverage.clipped++;
      if (label.attr('fontSize')*coverage.zoom<10) coverage.tiny++;
      coverage[kind]++;
    }
    if (ids.size) throw Error('offline membership');
  }
  const node=g.findById('A4'),model=node.getModel();
  g.zoomTo(1);
  g.focusItem(node,false);
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  const p=g.getCanvasByPoint(model.x,model.y);
  const hit=g.get('canvas').getShape(p.x,p.y,{type:'mousemove',buttons:0});
  if (hit?.get('parent')?.get('item')!==node) throw Error('offline pick');
  const text=node.getContainer().get('children').find(s=>s.get('name')==='text-shape');
  if (!text || text.get('visible')===false || text.attr('fontSize')*g.getZoom()<10)
    throw Error('unreadable focused account');
  return {...coverage,hit:model.id,focusedFont:text.attr('fontSize')*g.getZoom()};
}
