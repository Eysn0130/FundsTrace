'use strict';
// Same search in the isolated worker and the inline timing control. Only
// ordinal endpoints, projected boxes, paths and label ratios cross the port.
// G6 will resolve the actual attachments again before accepting a change.
(()=>{
  const worker=typeof WorkerGlobalScope!=='undefined' && self instanceof WorkerGlobalScope;
  if (worker) importScripts('/static/graph-routing.js','/static/graph-route-quality.js');
  // Automatic route refinement only chooses between visible curves.
  const heights=[18,-18,28,-28,42,-42,56,-56,70,-70,88,-88,110,-110,144,-144];
  const complete=q=>q.valid && q.coverage.complete;
  function point(scene,slot,step) {
    const edge=scene.edges[slot],a=scene.nodes[Number(edge.source)],b=scene.nodes[Number(edge.target)];
    if (!a || !b || !Number.isInteger(step) || step<0 || step>=heights.length) return null;
    const h=heights[step],dx=b.x-a.x,dy=b.y-a.y,len=Math.hypot(dx,dy);
    if (len<60 || Math.abs(h)>.6*len) return null;
    const x=(a.x+b.x)/2-dy*h/len,y=(a.y+b.y)/2+dx*h/len,r=scene.bounds;
    return x>=r.minX && x<=r.maxX && y>=r.minY && y<=r.maxY ? {x,y} : null;
  }
  function fits(b,r) {
    return b && b.minX>=r.minX && b.minY>=r.minY && b.maxX<=r.maxX && b.maxY<=r.maxY;
  }
  function obscured(b,panels) {
    return panels.some(p=>p.maxX>b.minX && p.minX<b.maxX && p.maxY>b.minY && p.minY<b.maxY);
  }
  function simulate(edge,c,model,lookup,bounds,panels) {
    const {ratio,anchor}=model;
    const route=FundsGraphRouting.sampleRoute({type:'quadratic',source:edge.source,
      target:edge.target,controlPoints:[c],labelRatio:ratio},lookup);
    if (!route) return null;
    const dx=route.midpoint.x-anchor.x,dy=route.midpoint.y-anchor.y;
    const b=edge.label,start=route.points[0],end=route.points.at(-1);
    const label={minX:b.minX+dx,maxX:b.maxX+dx,minY:b.minY+dy,maxY:b.maxY+dy};
    if (!fits(label,bounds) || obscured(label,panels)) return null;
    return {...edge,label,path:[['M',start.x,start.y],['Q',c.x,c.y,end.x,end.y]]};
  }
  function quality(scene) {
    return FundsGraphRouteQuality.evaluate({nodes:scene.nodes,edges:scene.edges,maxChecks:120000});
  }
  function involved(q,id) {
    return q.collisionKeys.edgeLabel.some(pair=>{
      const [path,label]=JSON.parse(pair);
      return path===id || label==='edgeLabel:'+id;
    });
  }
  // An unchanged quality set cannot cause a later target to become
  // involved. This is exactly the plan loop's initial empty case.
  function settled(scene,q) {
    if (!complete(q) || scene.targets.some(t=>involved(q,scene.edges[t.slot].id))) return null;
    const start=q.counts.edgeLabel;
    return {proposals:[],trials:0,skipped:0,start,projected:start};
  }
  function plan(scene) {
    const {nodes,targets,bounds}=scene,edges=scene.edges.slice();
    const proposals=[];
    const result={proposals,trials:0,skipped:0};
    if (nodes.length+edges.length>256) return {...result,reason:'size'};
    let current=quality(scene);
    if (!complete(current)) return {...result,reason:'coverage'};
    const lookup=new Map(nodes.map(n=>[n.id,n]));
    const start=current.counts.edgeLabel;
    for (const target of targets) {
      if (proposals.length>=6 || result.trials>=150 || !current.counts.edgeLabel) break;
      const {slot}=target;
      const original=edges[slot];
      if (!involved(current,original.id)) continue;
      const prior=Object.entries(current.collisionKeys).map(([name,keys])=>[name,new Set(keys)]);
      let best=current,bestStep=-1,replacement;
      for (let step=0;step<heights.length && result.trials<150;step++) {
        const p=point(scene,slot,step);
        const projected=p && simulate(original,p,target,lookup,bounds,scene.panels);
        if (!projected) continue;
        edges[slot]=projected;
        const next=quality({nodes,edges});
        result.trials++;
        if (!complete(next)) {result.skipped++;continue;}
        if (next.counts.edgeLabel>=current.counts.edgeLabel ||
            prior.some(([name,set])=>next.collisionKeys[name].some(k=>!set.has(k)))) continue;
        if (next.counts.edgeLabel<best.counts.edgeLabel ||
            (next.counts.edgeLabel===best.counts.edgeLabel &&
             next.edgeLengths[original.id]<best.edgeLengths[original.id])) {
          best=next;bestStep=step;replacement=projected;
        }
      }
      edges[slot]=replacement || original;
      if (replacement) {
        proposals.push({slot,step:bestStep});
        current=best;
      }
    }
    return {...result,start,projected:current.counts.edgeLabel};
  }
  if (worker) {
    self.onmessage=({data})=>{
      const t=performance.now();
      const answer=plan(data);
      postMessage({answer,computeMs:performance.now()-t});
    };
  } else globalThis.localCurvePlan=Object.freeze({plan,point,quality,fits,obscured,settled});
})();
