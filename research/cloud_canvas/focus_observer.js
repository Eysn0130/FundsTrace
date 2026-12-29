'use strict';
// Test observer only. Wrap the benchmark camera helper so each visit makes
// its usual single focus call. Never wrap a G6 renderer or a business read.
window.focusObserver=(()=>{
  let pending=null,fan,kind;
  const pages=[];
  // Static graph-scene installs one native example per eligible kind
  // before compact items. Observe actual identities and passive state.
  function items() {
    const g=state.graph;
    function members(list,key) {
      const first=key(list[0].getModel());
      const passive=list.filter(item=>item.passive).map(item=>key(item.getModel()));
      return {first,passive,total:list.length};
    }
    return {nodes:members(g.getNodes(),m=>m.id),edges:members(g.getEdges(),edgeKey)};
  }
  async function read(posture) {
    const v=state.graphView,g=state.graph,graph=state.lastGraph;
    const incident=[...v.index.incidentEdges.get(fan)];
    const focused=[...v.focusedEdges],muted=[...v.mutedEdges];
    const viewport=v.clipResult;
    const current=items();
    const scene=await sceneDigest(),view=await auditVisibleFrame();
    const model=await sceneDigest(true);
    const surface=window.describeFocusSurface();
    const png=g.get('canvas').get('el').toDataURL();
    if (g!==state.graph || graph!==state.lastGraph || ledgerLab.current)
      throw Error('retired or obstructed focus sample');
    const again=await sceneDigest();
    if (JSON.stringify(scene)!==JSON.stringify(again)) throw Error('unstable focus sample');
    return {incident,focused,muted,current,scene,view,model,surface,png,posture,
      dense:v.edgeDensityMode,local:!!viewport?.localDirections,clarity:clarity()};
  }
  function install(account) {
    if (fan) throw Error('focus observer already installed');
    fan=account;
    const original=pagingProbe.focus;
    pagingProbe.focus=async next=>{
      if (pending) throw Error('unconsumed focus sample');
      kind=next;
      const coords=await original(kind);
      pending=await read(coords.posture);
      return coords;
    };
    const capture=pagingProbe.capture;
    pagingProbe.capture=mode=>{
      const got=capture(mode),ledger=ledgerLab.current;
      const native=kind==='edge' && mode==='events';
      const body=document.querySelector(native?'#edgeTbody':'#labLedger tbody');
      if (!ledger.isBound() || !body?.getClientRects().length) throw Error('unpublished table');
      if (mode!=='relations') ledger.rows.forEach((row,i)=>{
        const cell=body.rows[i].cells[native?0:2];
        const time=native?cell.querySelector('time').textContent:cell.textContent;
        const wanted=native?row.trade_time.replace(/[ T]/,''):row.trade_time;
        if (time!==wanted) throw Error('mismatched visible time');
      });
      pages.push(JSON.stringify({kind,mode,got,rows:ledger.rows,table:body.innerHTML}));
      return got;
    };
  }
  function take() {
    if (!pending) throw Error('missing focus sample');
    const current=pending;
    current.pages=pages.splice(0);
    pending=null;
    return current;
  }
  return {items,install,take,after:()=>read(pagingProbe.coordinates().posture)};
})();
