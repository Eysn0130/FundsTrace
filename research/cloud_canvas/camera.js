'use strict';
// Only the synthetic workbench opts in to retaining a saved overview camera.
// The original canvas read owns the binding and the new graph owns every fact.
window.addEventListener('DOMContentLoaded',()=>{
  const apply=window.applyCanvasSnapshot;
  const info=window.canvasCamera={restored:0,declined:0};
  function overview() {
    return !state.screenFailed && !state.screenRefreshRequired &&
      !state.graphView.visibleIds && !graphViewIsFiltered() &&
      !window.FundsInvestigation?.active?.() && !layoutJob && !state.graphLoading;
  }
  function observation(id) {
    // The same decimal ID can cross the read boundary as a safe integer or
    // a lossless string. Other JSON types never identify a source row.
    if (typeof id!=='string' && !Number.isSafeInteger(id)) return null;
    const token=String(id);
    return /^[1-9]\d{0,18}$/.test(token) && BigInt(token)<=9223372036854775807n ? token : null;
  }
  function valid(snap,context) {
    const v=snap?.display?.canvasLabCamera, data=state.lastGraph, g=state.graph;
    if (!context || !isCurrentCase(context) || !context.canvasId || !g || g.destroyed || !overview() ||
        snap?.case_id!==context.caseId || snap?.view?.scope!=='all' || snap.view.mode!=='overview' ||
        !data?.membership_digest || !data.analysis_revision ||
        v?.version!==1 || v.digest!==data.membership_digest ||
        snap.view.analysis_revision!==data.analysis_revision ||
        v.resolution!==(data.resolution_revision??null) ||
        v.width!==g.getWidth() || v.height!==g.getHeight() ||
        snap.nodes?.length!==data.nodes.length || snap.edges?.length!==data.edges.length) return false;
    // A digest binds the selected set, not the correspondence of saved
    // positions and relationships to today's projection. Require a bijection
    // and every observation on its original directed relationship.
    if (!Array.isArray(snap.nodes) || !Array.isArray(snap.edges)) return false;
    const nodes=new Set();
    for (const n of snap.nodes) {
      if (typeof n?.id!=='string' || !Number.isFinite(n.x) || !Number.isFinite(n.y)) return false;
      nodes.add(n.id);
    }
    if (nodes.size!==snap.nodes.length || data.nodes.some(n=>!nodes.delete(n.account))) return false;
    const pairs=new Map();
    for (const e of snap.edges) {
      if (typeof e?.source!=='string' || typeof e.target!=='string' ||
          !Array.isArray(e.data?.ids)) return false;
      pairs.set(edgeKey(e),e.data.ids);
    }
    if (pairs.size!==snap.edges.length) return false;
    for (const e of data.edges) {
      const key=edgeKey(e), members=pairs.get(key);
      if (!members || !Array.isArray(e.ids) || e.ids.length!==members.length) return false;
      pairs.delete(key);
      const ids=new Set(members.map(observation));
      if (!members.length || ids.size!==members.length || ids.has(null) ||
          e.ids.some(id=>!ids.delete(observation(id))) || ids.size) return false;
    }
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
      const context=caseContext(), g=state.graph, data=state.lastGraph, view=state.graphView;
      const matrix=g?.get('group')?.getMatrix()?.slice();
      const width=g?.getWidth(),height=g?.getHeight(),index=view?.index,revision=view?.revision;
      const digest=data?.membership_digest,analysis=data?.analysis_revision,resolution=data?.resolution_revision;
      const eligible=options?.scope==='all' && g && !g.destroyed && view && data && overview();
      const snap=await collect.apply(this,arguments);
      if (eligible && snap?.display && snap.view?.mode==='overview' && snap.view.scope==='all' &&
          snap.case_id===context.caseId && snap.view.analysis_revision===analysis &&
          isCurrentCase(context) && data===state.lastGraph && g===state.graph && !g.destroyed &&
          view===state.graphView && index===view.index && revision===view.revision &&
          analysis===data.analysis_revision && resolution===data.resolution_revision &&
          digest===data.membership_digest && overview() && width===g.getWidth() && height===g.getHeight() &&
          matrix?.length===9 && matrix.every((v,i)=>Number.isFinite(v) && v===g.get('group').getMatrix()?.[i])) {
        snap.display.canvasLabCamera={version:1,width,height,matrix,digest,resolution:resolution??null};
      }
      return snap;
    };
  }
  if (window.__collectSnapshot) install();
  else window.addEventListener('load',install,{once:true});
  info.valid=valid;
},{once:true});
