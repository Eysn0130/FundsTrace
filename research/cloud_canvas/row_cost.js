// Isolate complete fact comparisons on two server-produced snapshots. This
// never changes the live adapter. Both maps and ordinary ID checks are excluded.
async ({n,iterations})=>{
  const before=state.lastGraph;
  await auditCanvas(n,false);
  const result=await FundsCanvasEditor.membership.set([n+1],true);
  if (!result.ok) throw Error('comparison edit failed');
  const after=state.lastGraph;
  await auditCanvas(n,true);
  const collect=(role,key)=>{
    const prior=new Map(before[role].map(v=>[key(v),v]));
    return after[role].map(v=>[key(v),prior.get(key(v)),v]);
  };
  const accounts=collect('nodes',row=>row.account);
  const edges=collect('edges',edgeKey);
  const records=[...accounts,...edges];
  function original(a,b) {
    if (a===b) return true;
    if (!a || !b || typeof a!=='object' || typeof b!=='object' ||
        Array.isArray(a)!==Array.isArray(b)) return false;
    const keys=Object.keys(a);
    return keys.length===Object.keys(b).length &&
      keys.every(k=>Object.hasOwn(b,k) && original(a[k],b[k]));
  }
  function loop(a,b) {
    if (a===b) return true;
    if (!a || !b || typeof a!=='object' || typeof b!=='object') return false;
    if (Array.isArray(a)) {
      if (!Array.isArray(b) || a.length!==b.length) return false;
      for (let i=0;i<a.length;i++) if (!loop(a[i],b[i])) return false;
      return true;
    }
    if (Array.isArray(b)) return false;
    const keys=Object.keys(a);
    if (keys.length!==Object.keys(b).length) return false;
    for (let i=0;i<keys.length;i++) {
      const k=keys[i];
      if (!Object.hasOwn(b,k) || !loop(a[k],b[k])) return false;
    }
    return true;
  }
  function paired(a,b) {
    if (a===b) return true;
    if (!a || !b || typeof a!=='object' || typeof b!=='object') return false;
    if (Array.isArray(a)) {
      if (!Array.isArray(b) || a.length!==b.length) return false;
      for (let i=0;i<a.length;i++) if (!paired(a[i],b[i])) return false;
      return true;
    }
    if (Array.isArray(b)) return false;
    const keys=Object.keys(a), right=Object.keys(b);
    if (keys.length!==right.length) return false;
    for (let i=0;i<keys.length;i++) {
      const k=keys[i];
      if ((right[i]!==k && !Object.hasOwn(b,k)) || !paired(a[k],b[k])) return false;
    }
    return true;
  }
  function iterated(a,b) {
    if (a===b) return true;
    if (!a || !b || typeof a!=='object' || typeof b!=='object') return false;
    if (Array.isArray(a)) {
      if (!Array.isArray(b) || a.length!==b.length) return false;
      for (let i=0;i<a.length;i++) if (!iterated(a[i],b[i])) return false;
      return true;
    }
    if (Array.isArray(b)) return false;
    let count=0;
    for (const k in a) {
      if (!Object.hasOwn(a,k)) continue;
      if (!Object.hasOwn(b,k) || !iterated(a[k],b[k])) return false;
      count++;
    }
    return count===Object.keys(b).length;
  }
  // Cost control only. Serializing arbitrary mutable client objects can
  // collapse types. Limit this comparison to the actual JSON projections.
  const encoded=(a,b)=>a===b || JSON.stringify(a)===JSON.stringify(b) || loop(a,b);
  const strategies={original,loop,paired,iterated,encoded};
  const names=Object.keys(strategies);
  const times=Object.fromEntries(names.map(k=>[k,[]]));
  const expected=['A0','A0=>A1','A1'];
  for (let pass=0;pass<iterations;pass++) {
    const order=names.slice(pass%names.length).concat(names.slice(0,pass%names.length));
    if (pass%2) order.reverse();
    for (const strategy of order) {
      await new Promise(requestAnimationFrame);
      const run=strategies[strategy];
      const changed=[];
      const start=performance.now();
      for (const [id,a,b] of records) {
        if (!(pass%2?run(b,a):run(a,b))) changed.push(id);
      }
      times[strategy].push(performance.now()-start);
      if (JSON.stringify(changed.sort())!==JSON.stringify(expected))
        throw Error(strategy+' unexpected set '+JSON.stringify(changed.slice(0,10)));
    }
  }
  const distribution=values=>{
    const v=values.slice().sort((a,b)=>a-b);
    return {median:(v[Math.floor((v.length-1)/2)]+v[Math.floor(v.length/2)])/2,
      p95:v[Math.ceil(.95*v.length)-1],worst:v.at(-1)};
  };
  return {n,iterations,frameHints:graphFrames.has(after),equalRefs:records.filter(([,a,b])=>a===b).length,
    timings:Object.fromEntries(names.map(k=>[k,distribution(times[k])]))};
}
