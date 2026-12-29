'use strict';
// Only the synthetic workbench opts in to retaining a saved overview camera.
// The original canvas read owns the binding and the new graph owns every fact.
window.addEventListener('DOMContentLoaded',()=>{
  const apply=window.applyCanvasSnapshot;
  const info=window.canvasCamera={restored:0,declined:0};
  function overview() {
    return !state.graphView.visibleIds && !graphViewIsFiltered() &&
      !window.FundsInvestigation?.active?.() && !layoutJob && !state.graphLoading;
  }
  function valid(snap,context) {
    const v=snap?.display?.canvasLabCamera, data=state.lastGraph, g=state.graph;
    if (!context || !isCurrentCase(context) || !context.canvasId || !overview() ||
        snap?.case_id!==context.caseId || snap?.view?.scope!=='all' || snap.view.mode!=='overview' ||
        !data?.membership_digest || !data.analysis_revision ||
        v?.version!==1 || v.digest!==data.membership_digest ||
        snap.view.analysis_revision!==data.analysis_revision ||
        v.resolution!==(data.resolution_revision??null) ||
        v.width!==g.getWidth() || v.height!==g.getHeight() ||
        snap.nodes?.length!==data.nodes.length || snap.edges?.length!==data.edges.length) return false;
    const m=v.matrix;
    if (!Array.isArray(m) || m.length!==9 || !m.every(Number.isFinite) || m[0]!==m[4] ||
        m[0]<Math.max(.1,g.get('minZoom')||0) || m[0]>(g.get('maxZoom')||10) ||
        m[8]!==1 || [1,2,3,5].some(i=>m[i]!==0)) return false;
    // Never restore a blank viewport, even if the user saved one.
    return g.getNodes().some(item=>{
      const n=item.getModel(), x=n.x*m[0]+m[6], y=n.y*m[4]+m[7];
      return x>=0 && x<v.width && y>=0 && y<v.height;
    });
  }
  window.applyCanvasSnapshot=function(snapshot) {
    const opening=state.pendingCanvasRestore;
    const result=apply.apply(this,arguments);
    if (!snapshot?.display?.canvasLabCamera) return result;
    if (opening?.snapshot!==snapshot || state.pendingCanvasRestore!==opening ||
        !valid(snapshot,opening.context)) {info.declined++;return result;}
    const g=state.graph;
    state.graphView.openingFit?.cancel();
    restoreEdgeLabelPositions();
    g.get('group').setMatrix(snapshot.display.canvasLabCamera.matrix.slice());
    applyGraphViewport(true);
    g.paint();
    info.restored++;
    return result;
  };
  // bindUI installs __collectSnapshot in the app's DOMContentLoaded listener.
  // The script also works as a browser init script, before that listener.
  function install() {
    const collect=window.__collectSnapshot;
    if (typeof collect!=='function') return;
    window.__collectSnapshot=async function(options) {
      const context=caseContext(), g=state.graph, data=state.lastGraph;
      const matrix=g?.get('group')?.getMatrix()?.slice();
      const snap=await collect.apply(this,arguments);
      if (snap && options?.scope==='all' && snap.view?.mode==='overview' && overview() &&
          isCurrentCase(context) && data===state.lastGraph && g===state.graph &&
          matrix && matrix.every((v,i)=>v===g.get('group').getMatrix()?.[i])) {
        snap.display.canvasLabCamera={version:1,width:g.getWidth(),height:g.getHeight(),matrix,
          digest:data.membership_digest,resolution:data.resolution_revision??null};
      }
      return snap;
    };
  }
  if (window.__collectSnapshot) install();
  else window.addEventListener('load',install,{once:true});
  info.valid=valid;
},{once:true});
