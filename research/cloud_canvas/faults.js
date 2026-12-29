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
    swappedEndpoints:v=>{
      const r=v.rows[0];[r.payer_account,r.payee_account]=[r.payee_account,r.payer_account];
    },
    emptyTarget:v=>v.rows[0].payee_account=null,
    duplicate:v=>v.rows[0]=v.rows[1],
    missing:v=>v.rows.pop(),
    observation:v=>v.rows[0].observation_ids=['1'],
    granularity:v=>v.rows[0].granularity='confirmed_event',
    wrongPage:v=>v.page=2,
    arrayCase:v=>v.case_id=[1],
    arrayCanvas:v=>v.canvas_id=[0],
    arrayId:v=>v.rows[0].id=[v.rows[0].id],
    arrayEvidence:v=>v.rows[0].observation_ids=[v.rows[0].observation_ids],
    arrayMoney:v=>v.rows[1].amount=[v.rows[1].amount],
    numericMoney:v=>v.rows[1].amount=0.01,
    nonDecimal:v=>v.rows[1].amount='0.009',
    noCurrency:v=>delete v.rows[1].currency,
    unsafeId:v=>v.rows[0].id=9007199254740992,
    invalidRows:v=>v.rows=null,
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
    wrongKind:v=>v.rows[0].granularity='observation',
    foreignPayer:v=>v.rows[1].payer_account='Unrelated',
    nestedPayee:v=>v.rows[0].payee_account=[v.rows[0].payee_account],
    arrayEventCase:v=>v.case_id=[1],
    arrayEventCanvas:v=>v.canvas_id=[0],
    arrayRepresentative:v=>v.rows[0].id=[v.rows[0].id],
    nestedGroup:v=>v.rows[0].observation_ids=[v.rows[0].observation_ids],
    wrongCardinality:v=>v.rows[0].observation_count++,
    missingCount:v=>delete v.rows[0].observation_count,
    numericEvent:v=>v.rows[0].amount=0.01,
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
  // A native renderer that fails after creating active controls must not
  // leave a partial page or permanently accept the wrong group identity.
  const render=window.renderEdgeRows;
  try {
    window.renderEdgeRows=workspace=>{render(workspace);throw Error('after render');};
    assert(!await pager.read(2,'events') && !pager.rows.length && !edgeWorkspace.rows.length &&
      !document.querySelector('#edgeTbody button') && document.querySelector('#edgeReview').disabled,
      'retained failed render');
    failures.push('render');
  } finally {window.renderEdgeRows=render;}
  assert(await pager.read(2,'events') && pager.rows.length===50,'event retry');
  const disabled=()=>Array.from(root().querySelectorAll('button')).every(b=>b.disabled);
  // Hold the real native removal immediately before transport. The failed
  // synthetic write is never submitted. Verify all displayed actions with
  // the old membership both before release and after the failure.
  {
    let release,arrive,writes=0,reads=0;
    const pending=new Promise(ok=>arrive=ok),gate=new Promise(ok=>release=ok);
    const owner=edgeWorkspace, rows=pager.rows, id=String(rows[0].id);
    const trigger=document.querySelector('#edgeTbody button.edge-more');
    try {
      window.fetch=async(url,opts)=>{
        if (String(url).startsWith('/api/flows')) reads++;
        if (String(url)!=='/api/track/state' || opts?.method!=='PUT') return real(url,opts);
        writes++;arrive(JSON.parse(opts.body));await gate;
        return Response.json({detail:'Synthetic denied write'},{status:422});
      };
      trigger.click();
      assert(owner.menu?.row===rows[0],'lost native row');
      const write=removeEdgeFlow();
      const body=await Promise.race([pending,write.then(()=>null)]);
      assert(body && body.expected_ids.map(String).includes(id) && !body.desired_ids.map(String).includes(id)
        && body.expected_ids.length===body.desired_ids.length+1,'wrong selected payment');
      root().querySelector('[data-next]').click();
      assert(owner.phase==='removing' && disabled() && !await pager.read(1,'observations') &&
        !await pager.read(3,'events') && owner.phase==='removing' && trigger.disabled &&
        rows===pager.rows && rows===owner.rows && reads===0,'pager stole active removal');
      release();await write;
      assert(writes===1 && reads===0 && owner===edgeWorkspace && owner.phase==='ready' &&
        rows===pager.rows && rows===owner.rows && !trigger.disabled && !disabled(),'denied write recovery');
      failures.push('native removal');
    } finally {release();window.fetch=real;}
  }
  {
    await showNodeDrawer('Root3');
    const node=ledgerLab.current,owner=nodeWorkspace;
    assert(node?.rows.length===50 && node.members.length===501,'missing source fan');
    let release,arrive,reads=0,write;
    const pending=new Promise(ok=>arrive=ok),gate=new Promise(ok=>release=ok);
    try {
      window.fetch=async(url,opts)=>{
        if (!String(url).startsWith('/api/flows?')) return real(url,opts);
        reads++;
        const response=await real(url,{...opts,signal:undefined});
        arrive();await gate;return response;
      };
      const old=node.read(2,'observations');
      await Promise.race([pending,old.then(()=>{throw Error('read settled before hold');})]);
      write=removeNodeFromGraph();
      assert(owner.confirming && disabled() && !await node.read(1,'events') && reads===1,
        'node confirmation bypass');
      document.getElementById('ndConfirmCancel').click();
      await write;
      release();
      assert(!await old && node===ledgerLab.current && node.rows.length===0 &&
        !owner.confirming && !disabled() && !root().querySelector('tbody button'),'late read on cancel');
      failures.push('native confirmation');
    } finally {release();window.fetch=real;}
    assert(await node.read(2,'observations') && node.rows.length===50,'retry after node cancel');
    await open();
  }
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
  assert(ledgerLab.stats.denied===44,'unexpected denial count '+ledgerLab.stats.denied);
  return {failures,stats:ledgerLab.stats};
};
