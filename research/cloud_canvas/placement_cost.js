'use strict';
// Test-only observer. Match the application boxes and route data. The
// exhaustive reference has no spatial index or dependency on the Wasm ABI.
window.observeCanvasClearance=({snapshot,plan,ratios,passes,bytes})=>{
  const check=(ok,message)=>{if(!ok) throw Error(message);};
  const eq=(a,b)=>a.length===b.length && a.every((v,i)=>v===b[i]);
  const quant=r=>r.map((v,j)=>j<2?Math.floor(v*16):Math.ceil(v*16));
  const overlap=([l,t,r,b],[x,y,u,v])=>l<u && r>x && t<v && b>y;
  const inside=([l,t,r,b],viewport)=>l>=viewport[0] && t>=viewport[1] && r<=viewport[2] && b<=viewport[3];
  function touches(rect,stroke){
    // Liang-Barsky clipping, independent of the Rust separating-axis test.
    let enter=0,exit=1;
    for(let j=0;j<2;j++){
      const a=stroke.coords[j], d=stroke.coords[j+2]-a;
      const low=rect[j]-stroke.pad,high=rect[j+2]+stroke.pad;
      if(!d){if(a<low || a>high) return false;continue;}
      const u=(low-a)/d,v=(high-a)/d;
      enter=Math.max(enter,Math.min(u,v));exit=Math.min(exit,Math.max(u,v));
      if(enter>exit) return false;
    }
    return true;
  }
  function scene(data){
    const fixed=data.fixed.map(quant);
    const viewport=quant(data.viewport);
    const options=data.movable.map(row=>row.options.map(quant));
    const live=options.map(r=>r[0]);
    const boxed=(i,r)=>fixed.some(b=>overlap(b,r)) || live.some((b,j)=>i!==j && overlap(b,r));
    function ink(i,r){
      const hits=new Set(),own=data.movable[i].key;
      for(const route of data.routes) if(route.key!==own && touches(r,route)) hits.add(route.key);
      return hits;
    }
    return {viewport,options,live,boxed,ink};
  }
  function exhaustive(data){
    const {viewport,options,live,boxed,ink}=scene(data);
    const choices=new Array(options.length).fill(0);
    for(let pass=0;pass<passes;pass++) {
      let changed=false;
      for(let i=0;i<options.length;i++){
        const group=options[i], prior=ink(i,live[i]);
        let best=prior.size+Number(boxed(i,live[i])), where=choices[i];
        for(let j=1;j<group.length && best;j++) {
          const r=group[j];
          if(!inside(r,viewport) || boxed(i,r)) continue;
          const now=ink(i,r);
          if(now.size<best && [...now].every(k=>prior.has(k))) {
            where=j;best=now.size;
          }
        }
        if(where!==choices[i]){
          choices[i]=where;live[i]=group[where];changed=true;
        }
      }
      if(!changed) break;
    }
    return choices;
  }
  // Outside the timed comparison, test each residual against a finer
  // 0.001 grid, holding all other final rectangles and the real routes fixed.
  function audit(data,choices){
    const {viewport,options,live,boxed,ink}=scene(data);
    choices.forEach((j,i)=>{live[i]=options[i][j];});
    const results=[];
    for(const [i,row] of data.movable.entries()) {
      const prior=ink(i,live[i]);
      if(!prior.size && !boxed(i,live[i])) continue;
      const anchor=state.graphView.edgeLabelGeometry.get(row.key).anchor;
      const g=state.graph, p=g.getCanvasByPoint(anchor.x,anchor.y), path=edgePts(row.item);
      const result={key:row.key,prior:[...prior].sort(),clear:0,free:0,nearest:null};
      for(let j=1;j<1000;j++){
        const world=ptAtRatio(path,j/1000),q=g.getCanvasByPoint(world.x,world.y);
        const rect=quant(row.options[0].map((v,k)=>v+(k%2?q.y-p.y:q.x-p.x)));
        if(!inside(rect,viewport) || boxed(i,rect)) continue;
        result.free++;
        if(!ink(i,rect).size){
          result.clear++;
          if(result.nearest===null || Math.abs(500-j)<Math.abs(500-result.nearest)) result.nearest=j;
        }
      }
      results.push(result);
    }
    return results;
  }
  window.measureClearance=async iterations=>{
    const timings={snapshot:[],rust:[],full:[]};
    const index=state.graphView.index,binding=caseContext();
    let signature;
    for(let i=0;i<iterations;i++){
      await new Promise(requestAnimationFrame);
      check(state.graphView.index===index && isCurrentCase(binding),'stale benchmark');
      const start=performance.now(),data=snapshot();
      timings.snapshot.push(performance.now()-start);
      check(data && data.movable.length>0,'no movable labels');
      const algorithms={rust:plan,full:exhaustive},results={};
      for(const name of i%2?['rust','full']:['full','rust']){
        const t=performance.now(),out=algorithms[name](data);
        timings[name].push(performance.now()-t);
        check(out,'rejected input');
        results[name]=Array.from(out);
      }
      check(eq(results.rust,results.full),'exhaustive reference mismatch');
      const selected=data.movable.flatMap(({key},j)=>results.rust[j]?[key+'@'+ratios[results.rust[j]]]:[]);
      if(signature) check(eq(signature,selected),'unstable snapshot');
      else signature=selected;
    }
    const data=snapshot(),choices=plan(data);
    function report(values) {
      const sorted=values.slice().sort((a,b)=>a-b);
      const n=sorted.length;
      return {median:(sorted[(n-1)>>1]+sorted[n>>1])/2,
        p95:sorted[Math.ceil(n*.95)-1],worst:sorted[n-1]};
    }
    return {iterations,selected:signature,passes,bytes:bytes(),ratios:ratios.length,
      movable:data.movable.length,fixed:data.fixed.length,routes:data.routes.length,
      times:Object.fromEntries(Object.entries(timings).map(([k,values])=>[k,report(values)])),
      remaining:audit(data,choices)};
  };
};
