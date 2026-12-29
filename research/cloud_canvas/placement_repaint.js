'use strict';
// A placement command can move both the text and a path break. Observe the
// editor's published status across travel. Never wrap the frozen history,
// replay an action or change its Promise, camera or membership.
window.watchPlacementTravel=caption=>{
  if (window.placementTravel) return;
  const stats=window.placementTravel={scheduled:0,drawn:0,cancelled:0,declined:0,ms:0};
  let prior=null,frame=null;
  function cancel(){
    if(frame===null) return;
    cancelAnimationFrame(frame); frame=null;
    stats.cancelled++;
  }
  function update() {
    const now=FundsCanvasEditor.history.status();
    if (now.busy) {
      cancel();
      if(!prior) prior={...now,context:caseContext()};
      return;
    }
    const before=prior;
    prior=null;
    if(!before || !isCurrentCase(before.context) || before.count!==now.count ||
       before.bytes!==now.bytes || now.message) return;
    if(!(before.undoLabel===caption && now.redoLabel===caption ||
         before.redoLabel===caption && now.undoLabel===caption)) return;
    const g=state.graph,v=state.graphView,publication=state.lastGraph,revision=v?.revision;
    const analysis=publication?.analysis_revision,digest=publication?.membership_digest;
    if(!g || !v?.index || !analysis || !digest) return;
    stats.scheduled++;
    frame=requestAnimationFrame(()=>{
      frame=null;
      if(!isCurrentCase(before.context) || g!==state.graph || g.destroyed ||
          v!==state.graphView || v.revision!==revision || state.lastGraph!==publication ||
          publication.analysis_revision!==analysis || publication.membership_digest!==digest ||
          !state.graphInited || !graphCameraInteractionAllowed() || v.surfacePan || v.movingArcs ||
          v.exportDepth || layoutJob || state.screenFailed || g.get('autoPaint')===false) {
        stats.cancelled++;
        return;
      }
      const start=performance.now();
      if (paintWorkspaceResize(g)) {
        stats.drawn++;
        if (before.redoLabel===caption) window.canvasLegend?.move(g,v);
      }
      else stats.declined++;
      stats.ms+=performance.now()-start;
    });
  }
  const stop=FundsCanvasEditor.membership.subscribe(update);
  window.addEventListener('pagehide',()=>{
    cancel();stop();prior=null;delete window.placementTravel;
  },{once:true});
};
