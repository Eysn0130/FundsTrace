'use strict';
// Optional final step of one explicit placement edit. Only newly placed
// automatic labels are eligible. Never infer a new route from a saved ratio.
(()=>{
  const {point,quality,fits}=localCurvePlan;
  const complete=q=>q.valid && q.coverage.complete;
  const vector=p=>({x:p.x,y:p.y});
  const box=b=>b && [b.minX,b.minY,b.maxX,b.maxY].every(Number.isFinite);
  const validatePath=path=>Array.isArray(path) && path.length && path.every(segment=>
    Array.isArray(segment) && segment.length===({M:3,L:3,Q:5,C:7})[segment[0]] &&
    segment.slice(1).every(Number.isFinite));
  const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);

  // Query the production viewport index, including chords with both
  // endpoints offscreen. The convex hull of every new arc must be wholly
  // inside the window whose obstacles were collected.
  function capture(g,v,pending) {
    const bounds=graphViewportRect(),inverse=graphUnprojector();
    if (!box(bounds) || !inverse) return {declined:'camera'};
    const panels=graphChromeObstacles().map(({bounds})=>graphRouteWorldBounds(bounds,inverse));
    if (panels.some(p=>!box(p))) return {declined:'panel'};
    const margin=4/g.getZoom();
    const local=v.clipIndex?.query(bounds,2*margin);
    const accounts=local?.nodeIds || v.index.nodeIds,links=local?.edgeKeys || v.index.edgeKeys;
    if (accounts.size+links.size>2048) return {declined:'broad-limit',accounts:accounts.size,links:links.size};
    // The viewport index is a conservative broad phase. Some long edges
    // are returned for every query. An M/L/Q/C path lies inside the bounds
    // of its control polygon. Reject only when both that whole box and
    // the caption miss the expanded view. Endpoints alone are insufficient.
    const reach={minX:bounds.minX-2*margin,minY:bounds.minY-2*margin,
      maxX:bounds.maxX+2*margin,maxY:bounds.maxY+2*margin};
    const touches=b=>b && b.maxX>=reach.minX && b.minX<=reach.maxX &&
      b.maxY>=reach.minY && b.minY<=reach.maxY;
    function relevant({path,label}) {
      if (touches(label)) return true;
      const r={minX:Infinity,minY:Infinity,maxX:-Infinity,maxY:-Infinity};
      for (const command of path) for (let i=1;i<command.length;i+=2) {
        const x=command[i],y=command[i+1];
        r.minX=Math.min(r.minX,x);r.minY=Math.min(r.minY,y);
        r.maxX=Math.max(r.maxX,x);r.maxY=Math.max(r.maxY,y);
      }
      return touches(r);
    }
    const skipped={};
    bounds.minX+=margin;bounds.minY+=margin;bounds.maxX-=margin;bounds.maxY-=margin;
    const nodes=[],edges=[],targets=[],keys=[],nodeKeys=[],slots=new Map(),intents=[];
    function id(key) {
      if (!slots.has(key)) slots.set(key,String(slots.size));
      return slots.get(key);
    }
    for (const key of [...accounts].sort()) {
      const item=v.nodeItems.get(key),m=item?.getModel();
      if (!m || item.destroyed || !Number.isFinite(m.x+m.y)) return {declined:'node'};
      const body=graphBodyWorld(item,inverse);
      const label=graphRouteWorldBounds(graphLabelBounds(item,'node'),inverse);
      if (!box(body) || ((m.fundsLabel || m.label) && !box(label))) return {declined:'node-label'};
      if (!touches(body) && !touches(label)) continue;
      nodeKeys.push(key);
      nodes.push({id:id(key),x:m.x,y:m.y,body,label});
    }
    for (const key of [...links].sort()) {
      const item=v.edgeItems.get(key),m=item?.getModel();
      if (!m || item.destroyed || v.mirrorDotEdges.has(key)) return {declined:'edge'};
      const edge=graphRouteQualityEdge(item,inverse);
      if (!edge || !validatePath(edge.path)) return {declined:'edge-path'};
      if ((m.fundsLabel || m.label) && !box(edge.label)) return {declined:'edge-label'};
      if (!relevant(edge)) continue;
      const source=id(m.source),target=id(m.target),slot=edges.length;
      keys.push(key);
      edges.push({id:String(slot),source,target,path:edge.path.map(row=>row.slice()),label:edge.label});
      const a=nodes[Number(source)],b=nodes[Number(target)],ratio=state.edgeLabelPos[key];
      if (pending.get(key)!==item) continue;
      let excluded;
      if (m.type!=='quadratic' || m.curvePolicy!=='compact-arc') excluded='route';
      else if (!m.label || m.labelPlacement!=='inline') excluded='caption';
      else if (item.getContainer().get('visible')===false) excluded='hidden';
      else if (m.controlPoints?.length!==1 || source===target || !Number.isFinite(ratio)) excluded='model';
      else if (!a || !b || !fits(a.body,bounds) || !fits(b.body,bounds) || !fits(edge.label,bounds))
        excluded='bounds';
      else if (graphReverseEdge(m)) excluded='reverse';
      else if (Object.hasOwn(state.edgeTypes,key) || state.edgeBendPos[key]?.length ||
          state.edgeSnapshotLabels[key]?.manual) excluded='manual';
      else if (item.getStates().length) excluded='state';
      if (excluded) {
        skipped[excluded]=(skipped[excluded]||0)+1;
        continue;
      }
      const anchor=v.edgeLabelGeometry.get(key)?.anchor;
      if (!anchor || !Number.isFinite(anchor.x+anchor.y)) return {declined:'anchor'};
      targets.push({slot,ratio,anchor:vector(anchor)});
      intents.push(JSON.stringify([key,m.label,m.fundsLabel,m.controlPoints,state.edgeSnapshotLabels[key],
        v.autoRoutes[key],state.presentation.edgeLabels[key]]));
    }
    if (nodes.length+edges.length>256) return {declined:'size',accounts:nodes.length,links:edges.length};
    if (!targets.length) return {declined:'no-targets',skipped};
    return {keys,nodeKeys,intents,scene:{nodes,edges,targets,bounds,panels}};
  }

  function request(scene,current) {
    return new Promise(resolve=>{
      const start=performance.now(),scope=new AbortController();
      let worker,timer;
      function settle(value) {
        if (scope.signal.aborted) return;
        scope.abort();
        worker?.terminate();
        clearTimeout(timer);
        resolve({...value,portMs:performance.now()-start});
      }
      try {
        worker=new Worker('/lab/assets/curve_plan.js');
        const stop=()=>settle({declined:'input'});
        for (const event of ['pointerdown','keydown','wheel','resize','pagehide','visibilitychange']) {
          window.addEventListener(event,stop,{signal:scope.signal,capture:true,passive:true});
        }
        worker.onmessage=event=>settle(current()?event.data:{declined:'stale'});
        worker.onerror=worker.onmessageerror=()=>settle({declined:'worker'});
        timer=setTimeout(()=>settle({declined:'timeout'}),5000);
        worker.postMessage(scene);
      } catch (_) {settle({declined:'unavailable'});}
    });
  }

  // No drawing occurs while trying a proposed batch. The real G6 label
  // gap and node attachments can invalidate a geometric prediction.
  function install(g,v,original,proposal,prior) {
    const {keys,scene}=original;
    if (!complete(prior) || !Array.isArray(proposal) || proposal.length>6) return {declined:'quality'};
    const operations=[],seen=new Set();
    for (const p of proposal) {
      if (!p || !Number.isSafeInteger(p.slot)) return {declined:'slot'};
      const {slot,step}=p,entry=scene.targets.find(t=>t.slot===slot);
      if (!entry || seen.has(slot)) return {declined:'slot'};
      const control=point(scene,slot,step);
      if (!control) return {declined:'control'};
      const key=keys[slot],item=v.edgeItems.get(key),m=item.getModel();
      seen.add(slot);
      operations.push({key,slot,item,control,label:m.label,fundsLabel:m.fundsLabel,
        points:m.controlPoints.map(vector),policy:m.curvePolicy,
        original:v.autoRoutes[key],recorded:Object.hasOwn(v.autoRoutes,key)});
    }
    if (!operations.length) return {declined:'no-improvement'};
    const inverse=graphUnprojector(),paint=g.get('autoPaint'),done=[];
    function draw(op,points,policy) {
      g.updateItem(op.item,{type:'quadratic',controlPoints:points,curvePolicy:policy});
      syncGraphEdgeLabel(op.item);
      if (v.clipIndex) {
        const bounds=graphItemBounds(op.item,inverse);
        const label=v.edgeLabelGeometry.get(op.key)?.bounds;
        if (!v.clipIndex.replace('edge',op.key,bounds,label)) throw Error('curve clip');
        v.clipResult=null;v.drawList=null;
      }
    }
    const edges=scene.edges.slice();
    let committed=false;
    g.setAutoPaint(false);
    try {
      for (const op of operations) {
        done.push(op);
        draw(op,[vector(op.control)],'obstacle-aware');
        const model=op.item.getModel(),actual=graphRouteQualityEdge(op.item,inverse);
        if (!actual || !validatePath(actual.path) || !fits(actual.label,scene.bounds) ||
            localCurvePlan.obscured(actual.label,scene.panels) ||
            model.label!==op.label || model.fundsLabel!==op.fundsLabel ||
            !labelShapes(op.item).some(s=>s.get('name')==='text-shape' &&
              s.get('visible')!==false && s.attr('text')===op.fundsLabel)) return {declined:'caption'};
        const commands=actual.path;
        if (commands.length!==2 || commands[0][0]!=='M' || commands[1][0]!=='Q' ||
            !commands.every(row=>row.slice(1).every((c,j)=>j%2===0?
              c>=scene.bounds.minX && c<=scene.bounds.maxX:c>=scene.bounds.minY && c<=scene.bounds.maxY)))
          return {declined:'outside'};
        edges[op.slot]={...edges[op.slot],path:actual.path,label:actual.label};
      }
      const result=quality({nodes:scene.nodes,edges});
      if (!complete(result) || result.counts.edgeLabel>=prior.counts.edgeLabel ||
          !graphRouteQualityImproves(prior,result,operations.map(o=>String(o.slot))))
        return {declined:'rendered-quality'};
      for (const {key,slot,control} of operations) {
        const e=edges[slot];
        v.autoRoutes[key]={source:vector(scene.nodes[Number(e.source)]),
          target:vector(scene.nodes[Number(e.target)]),
          controlPoints:[vector(control)],curvePolicy:'obstacle-aware'};
      }
      committed=true;
      return {changed:operations.map(o=>o.key),before:prior.counts,after:result.counts};
    } finally {
      try {
        if (!committed) for (const op of done) {
          if (op.recorded) v.autoRoutes[op.key]=op.original;
          else delete v.autoRoutes[op.key];
          draw(op,op.points,op.policy);
        }
      } finally {
        g.setAutoPaint(paint);
        if (!paintWorkspaceResize(g)) g.paint();
      }
    }
  }

  window.refineCanvasCurves=async function refine(context,g,v,pending) {
    const publication=state.lastGraph,index=v.index,revision=v.revision,tracked=state.tracked;
    const stamp=()=>[publication?.membership_digest,publication?.analysis_revision,publication?.resolution_revision??null];
    const binding=stamp();
    const current=()=>g===state.graph && !g.destroyed && isCurrentCase(context) &&
      v===state.graphView && v.revision===revision && v.index===index && state.lastGraph===publication &&
      binding[0] && binding[1] && same(binding,stamp()) && state.tracked===tracked &&
      !state.graphLoading && !state.screenRefreshRequired &&
      !state.firstScreen && !state.screenFailed && !layoutJob && !v.movingArcs && !v.previewAccounts?.size &&
      !v.surfacePan && !v.exportDepth && !v.visibleIds && !graphViewIsFiltered() && !document.hidden;
    if (G6.version!=='4.8.19' || !current()) return {declined:'unbound'};
    const start=performance.now();
    const initial=capture(g,v,pending);
    if (initial.declined) return initial;
    const prior=quality(initial.scene);
    if (!complete(prior)) return {declined:'quality'};
    const settled=localCurvePlan.settled(initial.scene,prior);
    const snapshotMs=performance.now()-start;
    if (settled) {
      const report={declined:'no-improvement',inline:true,trials:0,proposals:0,
        snapshotMs,predicted:settled.projected};
      window.observeCurvePlan?.(initial,settled,report);
      return report;
    }
    const response=await request(initial.scene,current);
    const {answer,computeMs,portMs,declined}=response;
    if (declined || !current()) return {declined:declined || 'stale',portMs};
    const begin=performance.now();
    if (!same(initial,capture(g,v,pending))) return {declined:'geometry',portMs};
    const result=install(g,v,initial,answer?.proposals,prior);
    const applyMs=performance.now()-begin;
    const report={...result,computeMs,portMs,snapshotMs,applyMs,trials:answer?.trials,
      predicted:answer?.projected,proposals:answer?.proposals?.length};
    window.observeCurvePlan?.(initial,answer,report);
    return report;
  };
})();
