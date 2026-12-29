'use strict';
// Test-only faults, always against the isolated synthetic service.
window.detailFailures = async function () {
  const assert=(ok,message)=>{if (!ok) throw Error(message);};
  const real=window.fetch;
  const root=()=>document.getElementById('labLedger');
  const open=async()=>{
    const item=state.graphView.edgeItems.get(edgeKey({source:'Root2',target:'Target'}));
    await showEdgeDrawer(item.getModel(),item);
    assert(ledgerLab.current?.rows.length===50,'drawer missing');
  };
  const failures=[];
  await open();
  const pager=ledgerLab.current;
  const edits={
    case_id:v=>v.case_id++,
    canvas_id:v=>v.canvas_id++,
    analysis_revision:v=>v.analysis_revision='stale',
    resolution:v=>v.resolution={revision:'stale'},
    membership_digest:v=>v.membership_digest='stale',
    duplicate:v=>v.rows[0]=v.rows[1],
    missing:v=>v.rows.pop(),
    observation:v=>v.rows[0].observation_ids=['1'],
    granularity:v=>v.rows[0].granularity='confirmed_event',
    wrongPage:v=>v.page=2,
    foreign:v=>v.rows[0].id='9223372036854775806',
  };
  for (const [name,mutate] of Object.entries(edits)) {
    try {
      window.fetch=async (url,opts)=>{
        const response=await real(url,opts);
        if (!String(url).startsWith('/api/flows?')) return response;
        const value=await response.json();
        mutate(value);
        return Response.json(value);
      };
      assert(!await pager.read(1,'observations'),'published '+name);
      assert(!pager.rows.length && !root().querySelector('tbody tr') &&
        !document.querySelector('#edgeTbody button'),'stale actions '+name);
      failures.push(name);
    } finally {window.fetch=real;}
  }
  assert(await pager.read(1,'events'),'retry after denial');
  const first=pager.rows[0];
  const eventFaults={
    priorPage:v=>v.rows[0]=first,
    wrongRepresentative:v=>v.rows[0].id=first.id,
    duplicateEvidence:v=>v.rows[1].observation_ids.push(v.rows[0].observation_ids[0]),
    changedTotal:v=>v.total--,
    partial:v=>v.rows.splice(0,1),
    foreignCase:v=>v.case_id=999,
    foreignCanvas:v=>v.canvas_id=999,
    wrongDigest:v=>v.membership_digest='stale',
    invalidRevision:v=>v.analysis_revision='stale'
  };
  for (const [name,mutate] of Object.entries(eventFaults)) {
    try {
      window.fetch=async (url,opts)=>{
        const response=await real(url,opts);
        if (!String(url).startsWith('/api/flows/by-ids')) return response;
        const value=await response.json();
        mutate(value);
        return Response.json(value);
      };
      assert(!await pager.read(2,'events'),'published '+name);
      assert(!pager.rows.length && !document.querySelector('#edgeTbody button'),'stale actions '+name);
      failures.push(name);
    } finally {window.fetch=real;}
  }
  try {
    window.fetch=(url,opts)=>String(url).startsWith('/api/flows/by-ids')
      ? Promise.reject(new TypeError('offline')):real(url,opts);
    assert(!await pager.read(2,'events') && !pager.rows.length,'lost transport published');
    failures.push('offline');
  } finally {window.fetch=real;}
  assert(await pager.read(2,'events') && pager.rows.length===50,'event retry');
  const before=state.lastGraph.membership_digest;
  const bad=await real('/api/track/state',{method:'PUT',...jsonOpts({
    case_id:1,canvas_id:0,expected_ids:[],desired_ids:[10001]})});
  assert(bad.status===409,'CAS should conflict');
  const check=await api('/api/flows?case_id=1&canvas_id=0&size=1');
  assert(check.membership_digest===before,'CAS changed members');
  const other=await api('/api/canvases/save',{method:'POST',...jsonOpts({
    case_id:1,name:'Synthetic B',snapshot:{}})});
  for (const mode of ['canvas','case']) {
    let arrived,release;
    const pending=new Promise(r=>arrived=r), gate=new Promise(r=>release=r);
    const owner=ledgerLab.current, context=caseContext();
    const t=performance.now();
    try {
      let first=true;
      window.fetch=async(url,opts)=>{
        if (!first || !String(url).startsWith('/api/flows?')) return real(url,opts);
        first=false;
        const response=await real(url,{...opts,signal:undefined});
        arrived();await gate;
        return response;
      };
      const old=owner.read(2,'observations');
      await pending;
      const switcher=mode==='canvas'?activateCanvas:selectCase;
      switcher(mode==='canvas'?other.canvas_id:2);
      assert(!root() && !ledgerLab.current,'B retained A');
      switcher(mode==='canvas'?0:1);
      assert(!isCurrentCase(context),'old A became current');
      await loadGraph(false,caseContext());
      await open();
      const replacement=ledgerLab.current;
      release();
      assert(!await old && replacement!==owner && replacement===ledgerLab.current &&
        replacement.page===1 && replacement.rows.length===50,'late publication '+mode);
      failures.push([mode,performance.now()-t]);
    } finally {release();window.fetch=real;}
  }
  return {failures,stats:ledgerLab.stats};
};
