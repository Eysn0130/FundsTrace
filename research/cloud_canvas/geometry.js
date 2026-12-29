'use strict';
// Explicit display edit. Rust chooses among measured positions on each path.
// Production owns the ratio, gap, label shape, picker, history and export.
window.installClearance = async url => {
  const {instance:{exports:kernel}}=await WebAssembly.instantiateStreaming(fetch(url));
  const ratios=[.5,.45,.55,.4,.6,.35,.65,.3,.7,.25,.75,.2,.8,.15,.85,.5];
  // Preserve the first pass and its preference order. Offer intermediate
  // positions on the original path when the first grid missed a narrow gap.
  if (kernel.placement_choices?.()>=32) {
    for (let i=1;i<16;i+=2) ratios.push((20-i)/40,(20+i)/40);
  }
  if (kernel.placement_choices?.()>=64) {
    for (let i=1;i<32;i+=2) ratios.push((40-i)/80,(40+i)/80);
  }
  const text=item=>labelShapes(item).find(shape=>shape.get('name')==='text-shape' &&
    shape.get('visible')!==false && shape.attr('text'));
  const box=(b,dx=0,dy=0,pad=2)=>[b.minX+dx-pad,b.minY+dy-pad,b.maxX+dx+pad,b.maxY+dy+pad];
  const valid=r=>r.every(Number.isFinite)&&r[0]<r[2]&&r[1]<r[3];
  const overlap=(a,b)=>a[0]<b[2]&&a[2]>b[0]&&a[1]<b[3]&&a[3]>b[1];
  const inside=(r,b)=>r[0]>=b[0]&&r[1]>=b[1]&&r[2]<=b[2]&&r[3]<=b[3];
  // Subdivide the Bezier control polygon until every control lies within a
  // quarter CSS pixel of the corresponding linear interpolation. By convexity
  // this bounds the entire deviation. Reject paths with unsupported commands.
  function strokes(g,item,key,viewport,out) {
    const shape=item.getKeyShape();
    const path=shape.attr('path');
    if (!Array.isArray(path)) return false;
    const pad=Math.ceil((Math.max(1,(shape.attr('lineWidth')||1)*g.getZoom())/2+.4)*16);
    const mid=(a,b)=>({x:(a.x+b.x)/2,y:(a.y+b.y)/2});
    const add=(points,depth=0)=>{
      if (depth>18 || out.length>=32768) return false;
      if (points.some(p=>!Number.isFinite(p.x+p.y))) return false;
      const margin=pad/16;
      if (points.every(p=>p.x < -margin) || points.every(p=>p.x>viewport[2]+margin) ||
          points.every(p=>p.y < -margin) || points.every(p=>p.y>viewport[3]+margin)) return true;
      const a=points[0],b=points.at(-1),n=points.length-1;
      for (let j=1;j<n;j++) {
        const t=j/n,p=points[j];
        if (Math.hypot(p.x-a.x-(b.x-a.x)*t,p.y-a.y-(b.y-a.y)*t)<=.25) continue;
        const left=[a],right=[b];
        let current=points;
        while (current.length>1) {
          current=current.slice(1).map((v,i)=>mid(current[i],v));
          left.push(current[0]);right.push(current.at(-1));
        }
        return add(left,depth+1) && add(right.reverse(),depth+1);
      }
      const coords=[a.x,a.y,b.x,b.y].map(v=>Math.round(v*16));
      if (!coords.every(v=>Math.abs(v)<=16777216) || pad>65536) return false;
      out.push({key,coords,pad});
      return true;
    };
    let start;
    for (const command of path) {
      const [op,...args]=command;
      if (!['M','L','Q','C'].includes(op) || args.length!==({M:2,L:2,Q:4,C:6})[op] ||
          !args.every(Number.isFinite)) return false;
      const pts=[];
      for (let j=0;j<args.length;j+=2) pts.push(g.getCanvasByPoint(args[j],args[j+1]));
      if (op!=='M' && (!start || !add([start,...pts]))) return false;
      start=pts.at(-1);
    }
    return true;
  }
  function collect(g,view,readOnly=false) {
    const viewport=[0,0,g.getWidth(),g.getHeight()], fixed=[], movable=[], routes=[];
    // A shape can have a valid G6 pick while the DOM legend still covers
    // its glyphs. Use the application's own persistent camera exclusions.
    if (!readOnly && typeof graphChromeObstacles==='function') {
      for (const {bounds} of graphChromeObstacles()) {
        const r=box(bounds);
        if (!valid(r)) return null;
        if (overlap(r,viewport)) fixed.push(r);
      }
    }
    const windowItems=view.clipIndex?.query(graphViewportRect(),8);
    if (readOnly && windowItems && windowItems.nodeIds.size+windowItems.edgeKeys.size>2048) return null;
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
      const key=edgeKey(item.getModel());
      if (!strokes(g,item,key,viewport,routes)) return null;
      const glyph=text(item);
      if (!glyph) continue;
      const bounds=box(glyph.getCanvasBBox());
      if (!overlap(bounds,viewport)) continue;
      if (readOnly) {fixed.push(bounds);continue;}
      const saved=state.edgeSnapshotLabels[key];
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
    return {fixed,movable,viewport,routes};
  }
  function plan({fixed,movable,viewport,routes}) {
    if (!movable.length || fixed.length+movable.length>1024) return null;
    const rects=[...fixed,...movable.flatMap(m=>m.options)];
    if (!rects.every(valid)) return null;
    const words=7+rects.length*4+6*routes.length;
    const ptr=kernel.reserve(words);
    if (!ptr) return null;
    const buf=new Int32Array(kernel.memory.buffer,ptr,words);
    buf.set([...viewport.map(v=>16*v),fixed.length,movable.length,ratios.length]);
    rects.forEach((r,i)=>buf.set(r.map((v,j)=>j<2?Math.floor(v*16):Math.ceil(v*16)),7+i*4));
    const owners=new Map(movable.map((row,i)=>[row.key,i]));
    let pos=7+rects.length*4,frozen=-1;
    for (const {key,coords,pad} of routes) {
      if (!owners.has(key)) owners.set(key,frozen--);
      buf.set([owners.get(key),...coords,pad],pos);
      pos+=6;
    }
    const result=kernel.place();
    return result?new Uint32Array(kernel.memory.buffer,result,movable.length).slice():null;
  }
  const legend=window.createCanvasLegend?.((g,v)=>collect(g,v,true));
  if (legend) {
    window.canvasLegend=legend;
    // Recompute in the newly opened camera. No saved screen coordinates.
    if (Object.keys(state.edgeLabelPos).length) legend.move(state.graph,state.graphView);
  }
  async function arrange({regional=false}={}) {
    const bound=!regional && state.graph && legend?.guard(state.graph,state.graphView);
    if (bound) legend.clear();
    const report={moved:[],considered:0},caption='避让重叠金额';
    const accepted=await FundsCanvasEditor.command(caption,context=>{
      const g=state.graph, view=state.graphView;
      if (!isCurrentCase(context) || view.exportDepth || view.surfacePan || view.previewAccounts?.size) return;
      const snapshot=collect(g,view);
      if (!snapshot) {report.rejected=true;return;}
      const {movable,viewport,fixed,routes}=snapshot;
      report.chords=routes.length;
      report.considered=movable.length;
      const choices=plan(snapshot);
      report.wasmBytes=kernel.memory.buffer.byteLength;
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
          const expected=movable[i].options[choices[i]];
          if (!valid(b) || !inside(b,viewport) || text(item).attr('text')!==content ||
              b.some((v,j)=>Math.abs(v-expected[j])>.05) ||
              fixed.some(r=>overlap(r,b)) || actual.some((r,j)=>i!==j && overlap(r,b))) {
            restore();report.rejected=true;return;
          }
        }
        report.moved=[...pending.keys()];
      } catch (error) {restore();throw error;}
      finally {
        g.setAutoPaint(auto);
        // A moved amount also moves the gap in its route. A local clear can
        // strand old antialiasing outside the change box. Use the workspace's
        // G6-version-checked whole paint once for a completed placement edit.
        report.fullDraw=!!(report.moved.length && !regional && isCurrentCase(context)
          && view===state.graphView && !view.surfacePan && !view.exportDepth
          && typeof paintWorkspaceResize==='function' && paintWorkspaceResize(g));
        if (!report.fullDraw) g.paint();
      }
      // The optional worker starts only after the label edit is verified
      // and painted. History records one operation. A declined or retired
      // proposal leaves the independently accepted label change in place.
      if (report.moved.length && !regional && window.refineCanvasCurves)
        return window.refineCanvasCurves(context,g,view,pending).then(
          result=>{report.curves=result;},
          error=>{report.curves={declined:'error',message:String(error)};}
        );
    });
    if (accepted && report.moved.length && !regional) window.watchPlacementTravel?.(caption);
    if (bound && bound() && report.curves?.declined!=='input')
      report.legend=legend.move(state.graph,state.graphView);
    return {...report,accepted};
  }
  if (typeof window.observeCanvasClearance==='function') {
    window.observeCanvasClearance({snapshot:()=>collect(state.graph,state.graphView),plan,
      ratios:ratios.slice(),passes:kernel.placement_passes?.()??1,
      bytes:()=>kernel.memory.buffer.byteLength});
  }
  window.arrangeCanvasLabels=arrange;
  const button=document.createElement('button');
  button.type='button';button.className='btn small';button.textContent='避让重叠金额';
  button.onclick=async()=>{
    const result=await arrange();
    toast(result.moved.length?'已调整 '+result.moved.length+' 个金额位置':'已保留当前标注位置');
  };
  const actions=window.createCanvasCaptionList?.(button) || button;
  const toolbar=document.getElementById('editorToolbar');
  const extra=document.getElementById('toolbarDisplayExtra');
  const ribbon=document.getElementById('ribbonLabels');
  function placeControl() {
    // A third row is clipped in the wide ribbon. Only the compact menu
    // has vertical space for another row. Keep one live keyboard target.
    const inline=toolbar.dataset.tools==='inline' && !toolbar.classList.contains('is-collapsed');
    const target=inline?ribbon:extra;
    if (actions.parentElement!==target) target.append(actions);
  }
  new MutationObserver(placeControl).observe(toolbar,{attributes:true,attributeFilter:['data-tools','class']});
  placeControl();
};
