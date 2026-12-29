'use strict';
// Explicit display edit. Rust chooses among measured positions on each path.
// Production owns the ratio, gap, label shape, picker, history and export.
window.installClearance = async url => {
  const {instance:{exports:kernel}}=await WebAssembly.instantiateStreaming(fetch(url));
  const ratios=[.5,.42,.58,.34,.66,.26,.74,.18,.82];
  const text=item=>labelShapes(item).find(shape=>shape.get('name')==='text-shape' &&
    shape.get('visible')!==false && shape.attr('text'));
  const box=(b,dx=0,dy=0,pad=2)=>[b.minX+dx-pad,b.minY+dy-pad,b.maxX+dx+pad,b.maxY+dy+pad];
  const valid=r=>r.every(Number.isFinite)&&r[0]<r[2]&&r[1]<r[3];
  const overlap=(a,b)=>a[0]<b[2]&&a[2]>b[0]&&a[1]<b[3]&&a[3]>b[1];
  const inside=(r,b)=>r[0]>=b[0]&&r[1]>=b[1]&&r[2]<=b[2]&&r[3]<=b[3];
  function collect(g,view) {
    const viewport=[0,0,g.getWidth(),g.getHeight()], fixed=[], movable=[];
    const windowItems=view.clipIndex?.query(graphViewportRect(),8);
    const visible=(kind,items)=>windowItems?Array.from(windowItems[kind],id=>items.get(id)):items.values();
    for (const item of visible('nodeIds',view.nodeItems)) {
      if (!item || item.getContainer().get('visible')===false) continue;
      const glyph=text(item);
      for (const shape of [item.getKeyShape(),glyph]) {
        const b=shape?.getCanvasBBox();
        if (b && overlap(viewport,box(b))) fixed.push(box(b));
      }
    }
    for (const item of visible('edgeKeys',view.edgeItems)) {
      if (!item || item.getContainer().get('visible')===false) continue;
      const glyph=text(item);
      if (!glyph) continue;
      const bounds=box(glyph.getCanvasBBox());
      if (!overlap(bounds,viewport)) continue;
      const key=edgeKey(item.getModel()), saved=state.edgeSnapshotLabels[key];
      if (!inside(bounds,viewport) || Number.isFinite(state.edgeLabelPos[key]) ||
          (saved?.manual!==false && saved?.lx!=null) || view.mirrorDotEdges.has(key) ||
          state.edgeBendPos[key]?.length || state.edgeTypes[key]) {
        fixed.push(bounds);
        continue;
      }
      const path=edgePts(item), anchor=view.edgeLabelGeometry.get(key)?.anchor;
      if (!path || !anchor) {fixed.push(bounds);continue;}
      const origin=g.getCanvasByPoint(anchor.x,anchor.y);
      const options=ratios.map((ratio,i)=>{
        if (!i) return bounds;
        const world=ptAtRatio(path,ratio), point=g.getCanvasByPoint(world.x,world.y);
        return box(glyph.getCanvasBBox(),point.x-origin.x,point.y-origin.y);
      });
      movable.push({key,item,options,content:glyph.attr('text')});
    }
    movable.sort((a,b)=>a.key<b.key?-1:a.key>b.key?1:0);
    return {fixed,movable,viewport};
  }
  function plan({fixed,movable,viewport}) {
    if (!movable.length || fixed.length+movable.length>1024) return null;
    const rects=[...fixed,...movable.flatMap(m=>m.options)];
    if (!rects.every(valid)) return null;
    const ptr=kernel.reserve(7+rects.length*4);
    if (!ptr) return null;
    const buf=new Int32Array(kernel.memory.buffer,ptr,7+rects.length*4);
    buf.set([...viewport.map(v=>16*v),fixed.length,movable.length,ratios.length]);
    rects.forEach((r,i)=>buf.set(r.map((v,j)=>j<2?Math.floor(v*16):Math.ceil(v*16)),7+i*4));
    const result=kernel.place();
    return result?new Uint32Array(kernel.memory.buffer,result,movable.length).slice():null;
  }
  async function arrange() {
    const report={moved:[],considered:0};
    const accepted=await FundsCanvasEditor.command('避让重叠金额',context=>{
      const g=state.graph, view=state.graphView;
      if (!isCurrentCase(context) || view.exportDepth || view.surfacePan || view.previewAccounts?.size) return;
      const snapshot=collect(g,view), {movable,viewport,fixed}=snapshot;
      report.considered=movable.length;
      const choices=plan(snapshot);
      if (!choices) return;
      const auto=g.get('autoPaint');
      g.setAutoPaint(false);
      const pending=new Map();
      function restore() {
        for (const [key,item] of pending) {
          delete state.edgeLabelPos[key];
          syncGraphEdgeLabel(item);
        }
      }
      try {
        movable.forEach(({key,item},i)=>{
          if (!choices[i]) return;
          pending.set(key,item);
          state.edgeLabelPos[key]=ratios[choices[i]];
          syncGraphEdgeLabel(item);
        });
        if (!pending.size) return;
        // Promotion of a compact G6 item can change actual glyph bounds.
        // Reject the entire edit if even one moved text is no longer clear.
        const actual=movable.map(({item})=>box(text(item).getCanvasBBox()));
        for (const [i,{key,item,content}] of movable.entries()) {
          if (!pending.has(key)) continue;
          const b=actual[i];
          if (!valid(b) || !inside(b,viewport) || text(item).attr('text')!==content ||
              fixed.some(r=>overlap(r,b)) || actual.some((r,j)=>i!==j && overlap(r,b))) {
            restore();report.rejected=true;return;
          }
        }
        report.moved=[...pending.keys()];
      } catch (error) {restore();throw error;}
      finally {g.setAutoPaint(auto);g.paint();}
    });
    return {...report,accepted};
  }
  window.arrangeCanvasLabels=arrange;
  const button=document.createElement('button');
  button.type='button';button.className='btn small';button.textContent='避让重叠金额';
  button.onclick=async()=>{
    const result=await arrange();
    toast(result.moved.length?'已调整 '+result.moved.length+' 个金额位置':'已保留当前标注位置');
  };
  document.getElementById('toolbarDisplayExtra').append(button);
};
