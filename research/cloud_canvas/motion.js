'use strict';
// Opt-in instrumentation on the two measured arms only. A trusted pointer
// travels continuously over the canvas while the real table edit settles.
window.canvasMotion=(()=>{
  const frame=()=>new Promise(ok=>requestAnimationFrame(ok));
  let current, result;
  const now=()=>performance.now();
  const dist=values=>{
    const v=values.slice().sort((a,b)=>a-b);
    return v.length?{count:v.length,median:(v[(v.length-1)>>1]+v[v.length>>1])/2,
      p95:v[Math.ceil(.95*v.length)-1],worst:v.at(-1)}:{count:0};
  };
  const before=[];
  const trace=new MutationObserver(()=>{
    const view=state.graphView;
    const target=current?.running?current.visits:before;
    target.push([view.hoveredAccount,view.hoveredEdge]);
    if (target===before && target.length>64) target.shift();
  });
  trace.observe(document.getElementById('graphContainer'),{attributes:true,attributeFilter:['data-graph-hit']});
  const real=window.fetch;
  window.fetch=function(input,...args) {
    if (current && String(input).includes('/api/graph?')) current.query=now();
    return real.call(this,input,...args);
  };
  const observed=PerformanceObserver.supportedEntryTypes.includes('longtask');
  const tasks=observed?new PerformanceObserver(records=>{
    if (current) current.long.push(...records.getEntries());
  }):null;
  if (tasks) tasks.observe({type:'longtask'});
  document.addEventListener('pointermove',event=>{
    if (!event.isTrusted || !current?.running) return;
    const session=current, t=event.timeStamp;
    const target=event.target===session.canvas?'canvas':
      event.target.id || event.target.className || event.target.tagName;
    const row={start:t,handler:now(),x:event.clientX,target:String(target)};
    session.moves.push(row);
    requestAnimationFrame(()=>requestAnimationFrame(()=>{row.end=now();}));
  },{capture:true,passive:true});

  function points() {
    const g=state.graph,a=g.findById('A0').getModel(),p=g.getClientByPoint(a.x,a.y);
    const c=g.get('canvas').get('el'),r=c.getBoundingClientRect();
    const path=Array.from({length:16},(_,i)=>{
      const angle=i*Math.PI/8;
      return [Math.round(p.x+112*Math.cos(angle)),Math.round(p.y+13*Math.sin(angle))];
    });
    if (path.some(([x,y])=>x<r.left || x>=r.right || y<r.top || y>=r.bottom))
      throw Error('motion path leaves graph');
    return path;
  }
  function arm() {
    if (current) throw Error('motion still active');
    current={canvas:state.graph.get('canvas').get('el'),moves:[],long:[],visits:[]};
    lab.begin();
  }
  function drive(id,added) {
    const session=current;
    session.before=before.splice(0);
    session.running=true;
    session.start=now();
    session.guard=()=>document.getElementById('graphContainer').style.pointerEvents==='none';
    session.initialGuard=session.guard();
    result=(async()=>{
      try {
        while (!lab.settled(id,added)) {
          if (now()-session.start>120000) throw Error('motion settlement timeout');
          await frame();
          if (!session.guard() && session.reenabled==null) session.reenabled=now();
        }
        if (session.reenabled==null && !session.guard()) session.reenabled=now();
        const measured=await lab.end();
        session.running=false;
        session.finish=now();
        // Include the tail of the last input. Keep the settlement timer
        // independent of the host's next command and of this observer.
        await frame();await frame();
        const {moves,start,finish,query}=session;
        if (tasks) session.long.push(...tasks.takeRecords());
        const during=moves.filter(m=>m.start>=query && m.start<=finish);
        if (!during.length || moves.some(m=>!m.end)) throw Error('incomplete trusted pointer sample');
        const times=[start,...moves.map(m=>m.handler),finish];
        const long=session.long.filter(t=>t.startTime>=query && t.startTime<finish).map(t=>t.duration);
        const targets={};
        for (const entry of during) targets[entry.target]=(targets[entry.target]||0)+1;
        measured.motion={span:finish-start,moves:moves.length,targets,before:session.before,visits:session.visits,initialGuard:session.initialGuard,
          queryUntilEnabled:session.reenabled!=null?Math.max(0,session.reenabled-query):null,
          range:[Math.min(...moves.map(m=>m.x)),Math.max(...moves.map(m=>m.x))],
          inputs:during.map(m=>[m.target,m.handler-m.start,m.end-m.start]),
          queue:dist(during.map(m=>m.handler-m.start)),twoFrames:dist(during.map(m=>m.end-m.start)),
          gap:dist(times.slice(1).map((t,i)=>t-times[i])),long:observed?dist(long):null};
        return measured;
      } catch (error) {return {failure:String(error)};}
      finally {current=null;window.motionSettled();}
    })();
  }
  return {points,arm,drive,collect:()=>result};
})();
