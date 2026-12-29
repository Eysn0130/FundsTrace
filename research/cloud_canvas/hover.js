'use strict';
// Diagnostic option for stale ink after G6 4.8.19's local hover repaint.
// Do not replay a pointer, alter an edge or override an editor input guard.
(()=>{
  const host=document.getElementById('graphContainer');
  const stats=window.canvasHover={scheduled:0,cancelled:0,drawn:0,declined:0,ms:0,worst:0};
  let frame=null;
  function cancel() {
    if (frame===null) return;
    cancelAnimationFrame(frame);
    frame=null;
    stats.cancelled++;
  }
  function eligible(g,v) {
    return g && !g.destroyed && v?.index && !v.hoveredAccount && !v.hoveredEdge &&
      !host.hasAttribute('data-graph-hit') && state.graphInited &&
      !state.screenFailed && !state.screenRefreshRequired && !v.exportDepth && !v.surfacePan && !v.movingArcs && g.get('autoPaint')!==false &&
      graphCameraInteractionAllowed();
  }
  const observer=new MutationObserver(records=>{
    cancel();
    if (!records.some(change=>change.oldValue)) return;
    const g=state.graph,v=state.graphView;
    if (!eligible(g,v)) return;
    const revision=v.revision,publication=state.lastGraph,context=caseContext();
    const facts=()=>[publication?.analysis_revision,publication?.resolution_revision,publication?.membership_digest];
    const stamp=facts(),index=v.index;
    stats.scheduled++;
    // The native hover pass and its G6 draw are already queued. Coalesce
    // transitions and redraw only after leaving all targets in the live view.
    frame=requestAnimationFrame(()=>{
      frame=null;
      if (state.graph!==g || state.graphView!==v || v.revision!==revision ||
          state.lastGraph!==publication || v.index!==index || !isCurrentCase(context) ||
          facts().some((v,i)=>v!==stamp[i]) || !eligible(g,v)) {
        stats.cancelled++;
        return;
      }
      const begin=performance.now();
      if (paintWorkspaceResize(g)) stats.drawn++;
      else stats.declined++;
      const ms=performance.now()-begin;
      stats.ms+=ms;
      stats.worst=Math.max(stats.worst,ms);
    });
  });
  observer.observe(host,{attributeFilter:['data-graph-hit'],attributeOldValue:true});
  window.addEventListener('pagehide',()=>{observer.disconnect();cancel();},{once:true});
})();
