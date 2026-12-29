// A phase benchmark on two real publications. No timing here includes the
// network, scene or financial projection. Never replace state on the live page.
async ({n,iterations})=>{
  const check=(ok,message)=>{if(!ok) throw Error(message);};
  const equal=(a,b)=>{
    if (a===b) return true;
    if (!a || !b || typeof a!=='object' || typeof b!=='object' ||
        Array.isArray(a)!==Array.isArray(b)) return false;
    // Give full recomputation the same dense array fast path on plain
    // publications. Its independent dirty-set and ordering checks still run.
    if (plain && Array.isArray(a)) {
      if (a.length!==b.length) return false;
      for (let i=0;i<a.length;i++) if (!equal(a[i],b[i])) return false;
      return true;
    }
    const keys=Object.keys(a);
    if (keys.length!==Object.keys(b).length) return false;
    for (const key of keys) if (!Object.hasOwn(b,key) || !equal(a[key],b[key])) return false;
    return true;
  };
  const initial=state.lastGraph, plain=!graphFrames.has(initial);
  await auditCanvas(n,false);
  const receipt=await FundsCanvasEditor.membership.set([n+1],true);
  check(receipt.ok,'add');
  const added=state.lastGraph;
  await auditCanvas(n,true);
  const full=lab.reference;
  const host=document.createElement('iframe');
  host.hidden=true;
  document.body.append(host);
  try {
    const realm=host.contentWindow;
    const before=full(initial);
    const local={lastGraph:initial,graphView:{index:before,fullIndex:before}};
    Object.assign(realm,{FundsGraphView:{...FundsGraphView,createIndex:full},
      state:local,caseContext,isCurrentCase,edgeKey,graphFrames});
    // Retain the ABI output address to check the exact changed ordinals
    // outside the timed call. Never write through that address.
    const instantiate=realm.WebAssembly.instantiateStreaming.bind(realm.WebAssembly);
    let ptr,memory;
    realm.WebAssembly.instantiateStreaming=async (...args)=>{
      const {instance:{exports}}=await instantiate(...args);
      memory=exports.memory;
      return {instance:{exports:{...exports,update(){ptr=exports.update();return ptr;}}}};
    };
    const script=realm.document.createElement('script');
    script.src=new URL('/lab/assets/adapter.js',location.href).href;
    await new Promise((ok,fail)=>{
      script.onload=ok;script.onerror=fail;
      realm.document.head.append(script);
    });
    await realm.installCanvasDelta(new URL('/lab/delta.wasm',location.href).href);
    const frameMap=data=>{
      const frame=graphFrames.get(data);
      if (!frame) return null;
      const result=new Map();
      for(let i=0;i<data.nodes.length;i++) result.set(data.nodes[i].account,frame.nodes[i]);
      return result;
    };
    let prior=before, backing=frameMap(initial);
    function recompute(data) {
      const idx=full(data), hints=frameMap(data), nodes=new Set(), edges=new Set();
      for (const [key,row] of idx.nodeById) {
        if (hints ? hints.get(key)===backing?.get(key) : equal(row,prior.nodeById.get(key))) continue;
        nodes.add(key);
        for (const edge of idx.incidentEdges.get(key)) edges.add(edge);
      }
      for (const [key,row] of idx.edgeByKey) if (!equal(row,prior.edgeByKey.get(key))) edges.add(key);
      return {idx,nodes,edges,hints};
    }
    const times=[];
    function measure(fn) {
      const start=performance.now(),value=fn();
      return [performance.now()-start,value];
    }
    const orders=[['plain','full','rust'],['rust','full','plain'],['full','plain','rust'],
      ['rust','plain','full'],['plain','rust','full'],['full','rust','plain']];
    for (let round=0;round<iterations;round++) {
      await new Promise(requestAnimationFrame);
      const next=round%2?initial:added;
      const jobs={plain:()=>full(next),full:()=>recompute(next),
        rust:()=>realm.FundsGraphView.createIndex(next)};
      const elapsed={}, rows={};
      for (const k of orders[round%orders.length]) [elapsed[k],rows[k]]=measure(jobs[k]);
      const {idx,nodes,edges,hints}=rows.full;
      const stats=realm.canvasDelta;
      check(!stats.fallbacks && stats.updates===round+2,'kernel fallback');
      check(nodes.size===2 && nodes.has('A0') && nodes.has('A1') &&
        edges.size===3 && edges.has('A0=>A1') && edges.has('A1=>A2') &&
        edges.has('A'+(n-1)+'=>A0'),'unexpected independent frontier');
      const header=new Uint32Array(memory.buffer,ptr,5+n);
      const keys=new Uint32Array(memory.buffer,ptr+(5+n+header[4+n])*4,header[1]);
      check(header[2]===0 && header[3]===0 && keys.length===edges.size &&
        equal(Array.from(keys),next.edges.flatMap((row,i)=>edges.has(edgeKey(row))?[i]:[])),
        'dirty order / rebuild');
      for (const actual of [rows.rust,rows.plain]) {
        for (const name of ['nodeIds','edgeKeys','mainNodeIds'])
          check(equal([...idx[name]],[...actual[name]]),'order '+name);
        for (const [key,node] of idx.nodeById) {
          check(actual.nodeById.get(key)===node,'node facts');
          for (const k of ['incidentEdges','incoming','outgoing','neighbors'])
            check(equal([...idx[k].get(key)],[...actual[k].get(key)]),'adjacency '+k);
        }
        for (const [key,row] of idx.edgeByKey) check(actual.edgeByKey.get(key)===row,'edge facts');
      }
      times.push({...elapsed,kernel:stats.kernelMs});
      prior=idx;backing=hints;
      local.lastGraph=next;
      local.graphView.index=local.graphView.fullIndex=rows.rust;
    }
    const distribution=k=>{
      const v=times.map(r=>r[k]).sort((a,b)=>a-b);
      return {median:(v[Math.floor((v.length-1)/2)]+v[Math.floor(v.length/2)])/2,
        p95:v[Math.ceil(v.length*.95)-1],worst:v.at(-1)};
    };
    check(state.lastGraph===added,'modified the live publication');
    return {n,iterations,frameHints:!!backing,bytes:memory.buffer.byteLength,
      ...Object.fromEntries(['plain','full','rust','kernel'].map(k=>[k,distribution(k)]))};
  } finally {host.remove();}
}
