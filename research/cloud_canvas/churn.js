// Capacity stress for a second copy of the served Rust kernel. No graph
// records are changed. The visible G6 publication is audited on both sides.
async ({n,steps,steady})=>{
  const initial=state.lastGraph,idx=state.graphView.fullIndex,g=state.graph;
  await auditCanvas(n,false);
  const {instance:{exports:k}}=await WebAssembly.instantiateStreaming(fetch('/lab/delta.wasm'));
  const m=n-1,words=4+n+3*m,links=2*m;
  const checkpoints=[],calls=[];
  const cap=()=>k.memory.buffer.byteLength;
  const start=performance.now(),opening=cap();
  let checked=0,first,anchor=start;
  function inspect(out,hub,changed,removed) {
    const touched=changed?m:0;
    if (out[0]!==m || out[1]!==touched || out[2]!==removed || out[3]!== (changed?n:0))
      throw Error('counts on hub '+hub);
    const data=n+5;
    // All leaves have one incidence, in ascending target order excluding
    // the current hub. Only the hub has every ordinal, also in that order.
    for (let i=0;i<n;i++) {
      const offset=i+(i>hub?m-1:0);
      if (out[4+i]!==offset) throw Error('offset '+i);
      if (i===hub) {
        for (let j=0;j<m;j++) if (out[data+offset+j]!==j) throw Error('hub '+j);
      } else if (out[data+offset]!==i-(i>hub?1:0)) throw Error('leaf '+i);
    }
    if (out[data-1]!==links) throw Error('bad sentinel');
    for (let j=0;j<touched;j++) if (out[data+links+j]!==j) throw Error('dirty '+j);
    for (let j=0;j<removed;j++) if (out[data+links+touched+j]!==j) throw Error('removed '+j);
    if (out.length!==data+links+touched+removed) throw Error('bad snapshot extent');
    checked+=out.length;
  }
  for (let step=0;step<steps;step++) {
    const hub=steady?0:step%n;
    const ptr=k.reserve(words);
    if (!ptr) throw Error('reserve '+step);
    const input=new Uint32Array(k.memory.buffer,ptr,words);
    input.set([step,step+1,n,m]);
    input.fill(0,4,4+n);
    let offset=4+n;
    for (let i=0;i<n;i++) {
      if (i===hub) continue;
      input[offset++]=hub;input[offset++]=i;input[offset++]=0;
    }
    const t=performance.now(),result=k.update();
    calls.push(performance.now()-t);
    if (!result) throw Error('update '+step);
    const changed=step===0||!steady,removed=step && changed?m:0;
    const out=new Uint32Array(k.memory.buffer,result,5+n+links+(changed?m:0)+removed);
    inspect(out,hub,changed,removed);
    if (!step) first=out.slice();
    if (!step || (step+1)%Math.ceil(steps/4)===0 || step+1===steps)
      checkpoints.push([step+1,cap()]);
    if (performance.now()-anchor>12) {
      if (globalThis.scheduler?.yield) await scheduler.yield();
      else await new Promise(resolve=>setTimeout(resolve,0));
      anchor=performance.now();
    }
  }
  const wall=performance.now()-start;
  inspect(first,0,true,0);
  if (state.lastGraph!==initial || idx!==state.graphView.fullIndex || state.graph!==g)
    throw Error('stress changed visible graph');
  await auditCanvas(n,false);
  calls.sort((a,b)=>a-b);
  const median=(calls[Math.floor((steps-1)/2)]+calls[Math.floor(steps/2)])/2;
  return {n,steps,steady,opening,checkpoints,checked,wall,median,
    p95:calls[Math.ceil(.95*steps)-1],worst:calls.at(-1),delta:cap()-checkpoints[0][1]};
}
