'use strict';
// Run on actual confirmed pairs before accepting any page from this drawer.
// Leave the representatives and the union of all member IDs unchanged.
window.checkEventSources=async fan=>{
  const assert=(v,m)=>{if (!v) throw Error(m);};
  const real=window.fetch;
  const edge=state.lastGraph.edges[0], item=state.graphView.edgeItems.get(edgeKey(edge));
  const issues=[], checked=[];
  const mutations={
    crossed:(a,b)=>{
      const mate=r=>r.observation_ids.findIndex(k=>String(k)!==String(r.id));
      const left=mate(a),right=mate(b);
      assert(left>=0 && right>=0,'missing non-representative');
      const key=a.observation_ids[left];
      a.observation_ids[left]=b.observation_ids[right];
      b.observation_ids[right]=key;
    },
    event:(a,b)=>{a.event_id=b.event_id;a.fact_event_id=b.fact_event_id;},
    booking:(a,b)=>{a.amount=b.amount;},
    unit:a=>{a.currency=a.currency==='CNY'?'EUR':'CNY';},
    raw:a=>{a.observation_amount='880.01';},
    source:a=>{a.summary='Different synthetic entry';}
  };
  for (const [name,alter] of Object.entries(mutations)) {
    closeDrawer();
    const before=ledgerLab.stats.denied;
    let injected=0;
    const ids=rows=>rows.flatMap(r=>r.observation_ids.map(String)).sort().join(',');
    try {
      window.fetch=async(url,init)=>{
        const response=await real(url,init);
        if (!String(url).startsWith('/api/flows/by-ids')) return response;
        const value=await response.json(),[a,b]=value.rows, prior=ids(value.rows);
        assert(a.observation_ids.length===2 && b.observation_ids.length===2 &&
          a.fact_status==='confirmed' && b.fact_status==='confirmed' && a.fact_event_id &&
          a.fact_event_id!==b.fact_event_id && a.amount!==b.amount,'real paired events required');
        const saved=JSON.stringify(a);
        alter(a,b);
        assert(JSON.stringify(a)!==saved && ids(value.rows)===prior,'invalid fixture');
        injected++;
        return Response.json(value);
      };
      if (fan) {
        await showNodeDrawer(edge.source,state.graph.findById(edge.source));
        await ledgerLab.current.read(1,'events');
      } else await showEdgeDrawer(item.getModel(),item);
    } finally {window.fetch=real;}
    assert(injected===1,'expected one changed event page');
    const p=ledgerLab.current;
    const rows=document.querySelectorAll(fan?'#labLedger tbody tr':'#edgeTbody tr[data-flow-id]');
    if (!p || p.rows.length || rows.length || ledgerLab.stats.denied!==before+1) issues.push(name);
    else {
      assert(await p.read(1,'events') && p.rows.length>0,'retry '+name);
      checked.push(name);
    }
  }
  closeDrawer();
  if (fan) await showNodeDrawer(edge.source,state.graph.findById(edge.source));
  else await showEdgeDrawer(item.getModel(),item);
  // A page of 50 paired events has two batches of source observations.
  // Deliver the second one after a newer observation view has already won.
  const p=ledgerLab.current;
  let hold=null;
  if (!issues.length && p.members.length>50) {
    const latch=Promise.withResolvers(), resume=Promise.withResolvers();
    let signal,reads=0;
    try {
      window.fetch=async(url,init)=>{
        const response=await real(url,init);
        if (signal || !String(url).startsWith('/api/flows?') ||
            !new URL(url,location.href).searchParams.has('ids') || ++reads!==2) return response;
        const data=await response.json();
        assert(data.rows.length>0,'empty second batch');
        signal=init.signal;
        latch.resolve();
        await resume.promise;
        return Response.json(data);
      };
      const pending=p.read(1,'events');
      await Promise.race([latch.promise,pending.then(()=>{throw Error('no second proof');})]);
      assert(!p.rows.length && !p.root.querySelector('tbody tr') &&
        (fan || !document.querySelector('#edgeTbody tr[data-flow-id]')),'exposed partial proof');
      assert(await p.read(2,'observations') && signal.aborted,'new page failed');
      const visible=p.root.innerText,rows=p.rows,t=performance.now();
      resume.resolve();
      assert(!await pending,'accepted a late batch');
      await new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)));
      assert(ledgerLab.current===p && p.page===2 && rows===p.rows &&
        visible===p.root.innerText && rows.length>0,'late proof replaced page');
      hold={reads,settleMs:performance.now()-t};
    } finally {resume.resolve();window.fetch=real;}
    assert(await p.read(1,'events'),'fresh proof failed');
  }
  return {checked,issues,hold};
};
