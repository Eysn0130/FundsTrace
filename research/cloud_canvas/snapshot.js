'use strict';
// Enhance only complete, unfiltered G6 snapshots in the isolated workbench.
// The application owns the payload. Restore the original numeric values
// only where its exporter applied a known two-decimal coordinate rounding.
(()=>{
  const finite=p=>p && Number.isFinite(p.x) && Number.isFinite(p.y);
  const point=p=>finite(p)?{x:p.x,y:p.y}:null;
  const equal=(a,b)=>a===b || (a && b && a.x===b.x && a.y===b.y);
  const fixed=n=>Number(n.toFixed(2));
  const rounded=n=>Math.round(n*100)/100;
  const matches=(data,p,f)=>p && data.x===f(p.x) && data.y===f(p.y);
  const stamp=data=>JSON.stringify([data.membership_digest,data.analysis_revision,data.resolution_revision]);
  function capture(graph,view) {
    const nodes=new Map(),edges=new Map();
    for (const item of graph.getNodes()) {
      const m=item.getModel(),p=point(m);
      if (!p || nodes.has(m.id)) return null;
      nodes.set(m.id,{item,p});
    }
    for (const item of graph.getEdges()) {
      const m=item.getModel(),key=edgeKey(m),controls=(m.controlPoints||[]).map(point);
      if (edges.has(key) || controls.some(p=>!p)) return null;
      edges.set(key,{item,controls,anchor:point(view.edgeLabelGeometry.get(key)?.anchor)});
    }
    return {nodes,edges};
  }
  function restore(snapshot,before,view) {
    const {nodes,edges}=before;
    if (nodes.size!==snapshot.nodes.length || edges.size!==snapshot.edges.length) return null;
    const preciseNodes=[],preciseEdges=[];
    let moved=0,bends=0,anchors=0;
    for (const row of snapshot.nodes) {
      const old=nodes.get(row.id);
      if (!old || view.nodeItems.get(row.id)!==old.item || old.item.destroyed ||
          !equal(old.p,old.item.getModel()) || !matches(row,old.p,rounded)) return null;
      nodes.delete(row.id);
      if (!equal(old.p,row)) moved++;
      preciseNodes.push({...row,...old.p});
    }
    for (const row of snapshot.edges) {
      const key=edgeKey(row),old=edges.get(key);
      if (!old || view.edgeItems.get(key)!==old.item || old.item.destroyed) return null;
      const {controls,anchor}=old,m=old.item.getModel(),live=m.controlPoints||[];
      if (row.source!==m.source || row.target!==m.target ||
          controls.length!==live.length || controls.length!==row.controlPoints.length ||
          controls.some((p,i)=>!equal(p,live[i]) || !matches(row.controlPoints[i],p,fixed)) ||
          !equal(anchor,point(view.edgeLabelGeometry.get(key)?.anchor))) return null;
      edges.delete(key);
      const copy={...row,controlPoints:controls.map((p,i)=>{
        if (!equal(p,row.controlPoints[i])) bends++;
        return {...row.controlPoints[i],...p};
      })};
      if (anchor) {
        if (row.lx!==fixed(anchor.x) || row.ly!==fixed(anchor.y)) return null;
        if (row.lx!==anchor.x || row.ly!==anchor.y) anchors++;
        copy.lx=anchor.x;
        copy.ly=anchor.y;
      }
      preciseEdges.push(copy);
    }
    if (nodes.size || edges.size) return null;
    window.canvasSnapshotCounts={nodes:moved,controls:bends,anchors};
    return {...snapshot,nodes:preciseNodes,edges:preciseEdges};
  }
  function install() {
    const original=window.__collectSnapshot;
    if (typeof original!=='function' || G6.version!=='4.8.19') return;
    window.__collectSnapshot=async function(...args) {
      const graph=state.graph,view=state.graphView,data=state.lastGraph;
      if (!graph || !view || !data || !state.graphInited || view.visibleIds || graphViewIsFiltered())
        return original.apply(this,args);
      const context=caseContext(),revision=view.revision,index=view.index,binding=stamp(data);
      const valid=()=>isCurrentCase(context) && state.graph===graph && !graph.destroyed &&
        view===state.graphView && view.revision===revision && view.index===index &&
        data===state.lastGraph && stamp(data)===binding && !state.graphLoading && !layoutJob &&
        !state.screenRefreshRequired && !state.screenFailed && !view.visibleIds && !graphViewIsFiltered();
      window.canvasSnapshotCounts=null;
      if (!valid()) return null;
      const before=capture(graph,view);
      if (!before) return null;
      const snapshot=await original.apply(this,args);
      if (!snapshot || !valid() || snapshot.case_id!==context.caseId) return null;
      return restore(snapshot,before,view);
    };
  }
  window.addEventListener('load',install,{once:true});
})();
