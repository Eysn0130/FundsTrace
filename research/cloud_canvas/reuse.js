'use strict';
// Optional experiment for G6's anonymous-edge changeData path. Keep the
// original viewport rebuild, DOM work, camera, hit order and complete paint.
// The caller opts in on a lab route. An uncertain scene gets the full pass.
window.prepareCanvasReuse=(g,view,plan)=>{
  const gates={
    compact:view.nodeItems.size>=8000,missingHit:!view.hitIndex,missingClip:!view.clipIndex,
    missingGeometry:!view.edgeLabelGeometry,exporting:view.exportDepth,edit:view.edgeGesture||view.movingArcs,
    hover:view.hoveredAccount||view.hoveredEdge,selection:view.selectedAccount||view.selectedEdge,
    recent:view.recentNodeIds?.size,trace:view.traceDotNodes?.size,cards:view.cardMarkNodes?.size,
    dots:view.mirrorDotEdges?.size,preview:view.previewAccounts?.size,timer:view.labelTimer,
    nodes:state.graphSelection?.ids.size,pointer:state.graphSelection?.hasPointer?.(),
    annotations:annotationList().length,fit:state.forceFit,added:state.justAdded?.size,
    invalidZoom:!g.getZoom()
  };
  const denied=Object.keys(gates).filter(k=>gates[k]);
  const report=window.canvasDelta.reuse={reusedNodes:0,refreshedNodes:0,unaligned:0,partial:false,denied};
  if (denied.length) return null;

  const graphThemeAtStart=graphTheme(),zoom=g.getZoom(),mode=view.labelMode;
  const priorHits=view.hitIndex,priorGeometry=view.edgeLabelGeometry;
  const changed={node:new Set(plan.nodes),edge:new Set(plan.edges)};
  for (const key of view.focusedEdges||[]) changed.edge.add(key);
  // A saved ratio or legacy absolute coordinate forces its own refresh.
  // It cannot invalidate unrelated, stationary labels in an unfiltered view.
  for (const key in state.edgeSnapshotLabels) {
    if (state.edgeSnapshotLabels[key]?.manual!==false) changed.edge.add(key);
  }
  for (const dict of [state.edgeBendPos,state.edgeTypes,state.edgeLabelPos]) {
    for (const key in dict) changed.edge.add(key);
  }
  function mark(item) {
    if (item.getType()==='node') {
      changed.node.add(item.getModel().id);
      for (const edge of item.getEdges()) changed.edge.add(edgeKey(edge.getModel()));
    } else changed.edge.add(edgeKey(item.getModel()));
  }
  const update=g.updateItem,labels=window.applyGraphLabels;
  let installed=false;
  function matches(item,want) {
    if (!item?.getModel || item.getType()!=='node' || !want?.labelCfg?.style) return false;
    const m=item.getModel();
    if (changed.node.has(m.id) || m.type!=='circle' || !m.label || item.getStates().length) return false;
    for (const k in want) {
      if (k==='style') {
        if (!matchesGraphStyle(m.style,want.style)) return false;
      } else if (k==='labelCfg') {
        if (Object.keys(want.labelCfg).length!==1 || !matchesGraphStyle(m.labelCfg?.style,want.labelCfg.style))
          return false;
      } else if ((k!=='label' && k!=='fundsLabel') || m[k]!==want[k]) return false;
    }
    // At a different fit zoom even a solid node can carry a sub-pixel
    // correction from placeNode. Keeping it through the next changeData
    // differs from the anchor G6 would rebuild. Use the native path whenever
    // we cannot establish the exact standard anchor. Never round the output.
    const text=labelShapes(item).find(s=>s.get('name')==='text-shape');
    const body=item.getKeyShape()?.getBBox();
    if (!text || !body || text.attr('textAlign')!=='center' || text.attr('textBaseline')!=='top' ||
        text.attr('x')!==(body.minX+body.maxX)/2 || text.attr('y')!==body.maxY+6*zoom/zoom) {
      report.unaligned++;
      return false;
    }
    // On first refresh G6 copies internal state defaults into each model.
    // Let the native method perform that transition even for identical text.
    for (const k in item.get('styles')) if (!Object.hasOwn(m.style,k)) return false;
    return true;
  }
  function install() {
    if (!isCurrentCase(plan.context) || view.index!==plan.idx ||
        view.mirrorDotEdges?.size || view.traceDotNodes?.size || view.cardMarkNodes?.size ||
        view.labelMode!==mode || g.getZoom()!==zoom || graphThemeAtStart!==graphTheme()) return;
    // The retained branch has verified every container and endpoint. Only
    // re-use geometry for items without an outstanding automatic offset.
    for (const items of [g.getNodes(),g.getEdges()]) {
      for (const item of items) {
        if (item._fundsHasLabelLeader || item.getStates().length ||
            labelShapes(item).some(s=>s._fundsLabelOffset)) mark(item);
      }
    }

    view.hitIndex=priorHits;
    view.edgeLabelGeometry=priorGeometry;
    installed=true;
    g.updateItem=function(item,props,...rest) {
      if (matches(item,props)) {report.reusedNodes++;return;}
      if (item?.getModel) {
        mark(item);
        if (item.getType()==='node') report.refreshedNodes++;
      }
      return update.call(this,item,props,...rest);
    };
    window.applyGraphLabels=function(paint,options) {
      restore();
      if (paint!==false || options?.changed || view.index!==plan.idx ||
          !isCurrentCase(plan.context) || state.graph!==g || g.getZoom()!==zoom)
        return labels.call(this,paint,options);
      report.partial=true;
      report.counts=[changed.node.size,changed.edge.size];
      return labels.call(this,paint,{...options,changed});
    };
  }
  function restore() {
    if (!installed) return;
    installed=false;
    g.updateItem=update;
    window.applyGraphLabels=labels;
  }
  return {changed,install,restore};
};
