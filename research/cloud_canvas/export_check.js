'use strict';
// Test observation only, just before the application's own G6 PNG capture.
// Report failed readability separately from the storage-level pixel check.
window.observePrint=()=>{
  const g=state.graph, original=g.toDataURL, samples=[];
  g.toDataURL=function(...args) {
    const view=state.graphView;
    if (this===g && view.exportDepth) {
      const scale=view.exportLabelScale, zoom=g.getZoom(), boxes=[];
      const w=g.getWidth(),h=g.getHeight();
      let small=0,clipped=0,hidden=0,mismatch=0,overlaps=0,bodyHits=0;
      let nodes=0,edges=0,min=Infinity;
      const bodies=[];
      for (const [kind,items] of [['node',g.getNodes()],['edge',g.getEdges()]]) {
        for (const item of items) {
          const model=item.getModel();
          const text=labelShapes(item).find(s=>s.get('name')==='text-shape');
          if (kind==='node') bodies.push(item.getKeyShape().getCanvasBBox());
          if (!text || text.get('visible')===false || !text.attr('text') ||
              item.getContainer().get('visible')===false) {hidden++;continue;}
          if (text.attr('text')!==model.fundsLabel) mismatch++;
          if (kind==='node') nodes++; else edges++;
          const b=text.getCanvasBBox(), px=text.attr('fontSize')*zoom;
          if (![b.minX,b.minY,b.maxX,b.maxY,px].every(Number.isFinite)) throw Error('print geometry');
          if (b.minX<0 || b.minY<0 || b.maxX>w || b.maxY>h) clipped++;
          if (px<10) small++;
          min=Math.min(min,px);
          boxes.push(b);
        }
      }
      // Independent horizontal sweep. Count each pair once, including
      // off-camera labels on the full printed overview.
      const all=[...boxes.map(b=>({b,text:true})),...bodies.map(b=>({b,text:false}))];
      all.sort((a,b)=>a.b.minX-b.b.minX);
      for (let i=0;i<all.length;i++) {
        const a=all[i];
        for (let j=i+1;j<all.length && all[j].b.minX<a.b.maxX;j++) {
          const c=all[j];
          if (a.b.minY>=c.b.maxY || c.b.minY>=a.b.maxY) continue;
          if (a.text && c.text) overlaps++;
          else if (a.text!==c.text) bodyHits++;
        }
      }
      samples.push({w,h,scale,zoom,nodes,edges,hidden,mismatch,min,small,clipped,overlaps,bodyHits});
    }
    return original.apply(this,args);
  };
  window.finishPrint=()=>{g.toDataURL=original;return samples;};
};
