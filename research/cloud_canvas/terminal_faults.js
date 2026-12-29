// Runs via Playwright on the loopback workbench only. Every mutation starts
// with a real response. Release a complete JSON body after cancellation too.
async ({accounts, mixed, unknown}) => {
  const assert=(ok,reason)=>{if (!ok) throw Error(reason);};
  const problems=[], denied=[], held=[];
  const real=window.fetch;
  const isQuery=(url,account)=>{
    const req=new URL(url,location.href), p=req.searchParams;
    return req.pathname==='/api/flows' && p.get('account')===account &&
      p.get('account_exact')==='1' && p.get('tracked')==='1' &&
      p.get('granularity')==='observations' && p.get('size')==='50';
  };
  const open=a=>showNodeDrawer(a,state.graph.findById(a));
  const members=(pager,list)=>pager.members.length===list.length && list.every(id=>pager.members.includes(id));
  const empty=p=>!p.rows.length && !p.root.querySelector('tbody tr') &&
    !p.root.querySelector('[aria-busy="true"]');
  const test=(name,ok)=>(ok?denied:problems).push(name);
  const pick=value=>{
    const row=value.rows.find(r=>r.summary.startsWith('SYN-SINGLE-'));
    assert(row,'target terminal missing');return row;
  };
  const adjustments={
    staleDigest:[1,v=>v.membership_digest='old'],
    staleCase:[1,v=>v.case_id=[v.case_id]],
    nestedId:[1,v=>pick(v).id=[pick(v).id]],
    duplicate:[1,v=>v.rows[1]=v.rows[0]],
    untracked:[1,v=>{const r=pick(v);r.id='9223372036854775806';r.observation_ids=[r.id];}],
    partial:[1,v=>v.rows.pop()],
    orphan:[1,v=>{
      const r=pick(v);r.self_account='foreign';r.raw_self_account='foreign';
      if (r.payer_account) r.payer_account='foreign';
      if (r.payee_account) r.payee_account='foreign';
    }],
    forgedAlias:[1,v=>{
      const r=pick(v);r.self_account='foreign';r.raw_self_account=accounts.mixed;
      if (r.payer_account) r.payer_account='foreign';
      if (r.payee_account) r.payee_account='foreign';
    }],
    laterRevision:[2,v=>v.analysis_revision='retired'],
    laterResolution:[2,v=>v.resolution={revision:'retired'}],
    laterCount:[2,v=>v.total--],
    laterPage:[2,v=>v.page=1],
    laterCanvas:[2,v=>v.canvas_id=99],
    repeatedFirst:[2,(v,first)=>v.rows[0]=first],
    laterMissing:[2,v=>v.rows.pop()],
    lost:[2,()=>{throw new TypeError('lost second page');}]
  };
  for (const [name,[page,mutate]] of Object.entries(adjustments)) {
    let applied=0, first;
    const before=ledgerLab.stats.denied;
    try {
      window.fetch=async(url,init)=>{
        const response=await real(url,init);
        if (!isQuery(url,accounts.mixed)) return response;
        const body=await response.json();
        if (body.page===1) first=structuredClone(body.rows[0]);
        if (body.page===page) {applied++;mutate(body,first);}
        return Response.json(body);
      };
      if (!ledgerLab.current) await open(accounts.mixed);
      else await ledgerLab.current.read(1,'observations');
    } finally {window.fetch=real;}
    const p=ledgerLab.current;
    assert(applied===1 && p,name+' did not run');
    test(name,empty(p) && !p.members.length && ledgerLab.stats.denied===before+1);
    if (p.members.length) closeDrawer();
  }
  if (!ledgerLab.current) await open(accounts.mixed);
  else assert(await ledgerLab.current.read(1,'observations'),'retry failed');
  assert(members(ledgerLab.current,mixed) && ledgerLab.current.rows.length===50,'retry coverage');
  closeDrawer();
  for (const action of ['supersede','reopen','other']) {
    const gate=Promise.withResolvers(), arrived=Promise.withResolvers();
    let blocked=false, signal, opening;
    const before={...ledgerLab.stats};
    try {
      window.fetch=async(url,init)=>{
        const response=await real(url,init);
        if (blocked || !isQuery(url,accounts.mixed) || new URL(url,location.href).searchParams.get('page')!=='2')
          return response;
        const body=await response.json();
        blocked=true;signal=init.signal;arrived.resolve(true);
        await gate.promise;
        return Response.json(body);
      };
      opening=open(accounts.mixed);
      assert(await Promise.race([arrived.promise,opening.then(()=>false)]),'page not held');
      const p=ledgerLab.current;
      assert(!p.members.length && !p.rows.length && !p.root.querySelector('tbody tr') &&
        p.root.querySelector('[aria-busy="true"]'),'published partial node');
      if (action==='supersede') assert(await p.read(1,'events'),'newer events lost');
      else {
        closeDrawer();
        await open(action==='other'?accounts.only:accounts.mixed);
      }
      const newer=ledgerLab.current, rows=newer.rows, body=newer.root.innerText;
      const released=performance.now();
      gate.resolve();await opening;
      const settle=performance.now()-released;
      assert(signal.aborted && ledgerLab.stats.stale>before.stale &&
        ledgerLab.stats.aborted>before.aborted && ledgerLab.current===newer && newer.rows===rows &&
        newer.root.innerText===body && (!p.root.isConnected || p===newer) &&
        (action==='other'?rows.length===1 && rows[0].summary==='SYN-ONLY':
          members(newer,mixed) && rows.length===50),'late response escaped '+action);
      held.push({action,settleMs:settle});
    } finally {
      gate.resolve();window.fetch=real;closeDrawer();
    }
  }
  await open(accounts.unknown);
  const p=ledgerLab.current;
  assert(members(p,unknown) && p.rows.length===2,'unknown missing');
  const changes={
    forcedDirection:v=>v.rows[0].source_ledger.direction='in',
    forcedEffect:v=>v.rows.find(r=>r.amount==='12.34').source_ledger.economic_effect='no_movement',
    changedCurrency:v=>v.rows[0].currency='USD',
    changedAmount:v=>v.rows[0].amount='9.99',
    changedOwner:v=>v.rows[0].self_account='foreign'
  };
  for (const [name,mutate] of Object.entries(changes)) {
    let applied=0;
    const before=ledgerLab.stats.denied;
    try {
      window.fetch=async(url,init)=>{
        const response=await real(url,init);
        if (!String(url).startsWith('/api/flows?') || !new URL(url,location.href).searchParams.has('ids')) return response;
        const v=await response.json();
        applied++;mutate(v);
        return Response.json(v);
      };
      const published=await p.read(1,'observations');
      assert(applied===1,name+' did not run');
      test(name,!published && empty(p) && ledgerLab.stats.denied===before+1);
    } finally {window.fetch=real;}
  }
  assert(await p.read(1,'observations') && p.rows.length===2 && members(p,unknown),'final retry');
  closeDrawer();
  return {denied,problems,held};
}
