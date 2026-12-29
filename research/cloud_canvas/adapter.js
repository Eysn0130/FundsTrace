'use strict';
// Installed explicitly by the lab after the opening graph. All production
// routes and money rows stay in the page. A slot is never a business ID.
window.installCanvasDelta = async function installCanvasDelta(url,fullControl) {
  const wasm=fullControl?null:(await WebAssembly.instantiateStreaming(fetch(url))).instance.exports;
  const original = FundsGraphView.createIndex;
  const append = window.appendGraphItems;
  const stats = {updates:0, patches:0, fallbacks:0, epoch:0};
  // Release the previous full graph as soon as its binding is discarded.
  // Only the latest publication can match the kernel's current epoch.
  let prior=new WeakMap(), active;
  function same(a,b) {
    if (a===b) return true;
    if (!a || !b || typeof a!=='object' || typeof b!=='object' ||
        Array.isArray(a)!==Array.isArray(b)) return false;
    const keys=Object.keys(a);
    return keys.length===Object.keys(b).length &&
      keys.every(k=>Object.hasOwn(b,k) && same(a[k],b[k]));
  }
  // Plain graph JSON has dense arrays. Avoid allocating keys and a
  // callback for every array. Geometry and frame references retain the
  // general comparison, since their representations need not be JSON rows.
  function sameRow(a,b) {
    if (a===b) return true;
    if (!a || !b || typeof a!=='object' || typeof b!=='object') return false;
    if (Array.isArray(a)) {
      if (!Array.isArray(b) || a.length!==b.length) return false;
      for (let i=0;i<a.length;i++) if (!sameRow(a[i],b[i])) return false;
      return true;
    }
    if (Array.isArray(b)) return false;
    const keys=Object.keys(a);
    if (keys.length!==Object.keys(b).length) return false;
    for (let i=0;i<keys.length;i++) {
      const k=keys[i];
      if (!Object.hasOwn(b,k) || !sameRow(a[k],b[k])) return false;
    }
    return true;
  }
  // Keep the authority fields by value. A retained object reference alone
  // cannot distinguish a revision edited in place or a retired candidate.
  const currentFacts = p => p && p.data===state.lastGraph && isCurrentCase(p.context) &&
    p.membership===p.data.membership_digest && p.analysis===p.data.analysis_revision &&
    p.resolution===p.data.resolution_revision;
  const compatible = (prev,graph) => currentFacts(prev) && prev.analysis===graph.analysis_revision &&
    prev.resolution===graph.resolution_revision &&
    prev.slots.size===graph.nodes.length && graph.nodes.every(v=>prev.slots.has(v.account));

  function build(data) {
    const n=data.nodes.length,m=data.edges.length;
    if (n+m>1100000 || !Array.isArray(data.tracked_ids)) {
      prior=new WeakMap();
      return original(data);
    }
    const last=prior.get(state.lastGraph);
    const prev=compatible(last,data)?last:null;
    const frame=typeof graphFrames==='undefined'?null:graphFrames.get(data);
    const compare=frame?same:sameRow;
    const epoch=(stats.epoch+1)>>>0 || 1;
    if (fullControl) {
      stats.fullControl=true;
      return publish(data,prev,epoch,fullControl(original,data,prev,frame,compare));
    }
    const slots=prev?.slots || new Map();
    // Register with graph-view's private neighborhood ordering cache.
    const idx=original({nodes:[],edges:[]});
    const {nodeById,edgeByKey,mainNodeIds,nodeIds,edgeKeys}=idx;
    const words=4+n+3*m, ptr=wasm.reserve(words);
    if (!ptr) throw Error('slot capacity');
    const input=new Uint32Array(wasm.memory.buffer,ptr,words);
    input.set([prev?.epoch||0,epoch,n,m]);
    const nodes=new Set(), edges=new Set(), keys=[];
    // Frame accounts are shallow editable copies in app.js. Use the immutable
    // backing row as a hint only. Every model is still checked and rebound.
    const backing=frame?new Map():null;
    let accountOrdinal=0;
    for (const node of data.nodes) {
      const id=node.account;
      if (typeof id!=='string' || nodeById.has(id)) throw Error('ambiguous node');
      if (!prev) slots.set(id,slots.size);
      nodeById.set(id,node);
      nodeIds.add(id);
      if (node.is_main===1 || node.data?.is_main===1) mainNodeIds.add(id);
      const row=frame?.nodes[accountOrdinal++];
      if (backing) backing.set(id,row);
      const dirty=!prev || (row ? prev.backing?.get(id)!==row :
        !compare(prev.idx.nodeById.get(id),node));
      input[4+slots.get(id)]=Number(dirty);
      if (dirty) nodes.add(id);
    }
    let offset=4+n;
    for (const e of data.edges) {
      const a=slots.get(e.source),b=slots.get(e.target);
      if (a===undefined || b===undefined) throw Error('missing endpoint');
      const key=edgeKey(e);
      keys.push(key);
      edgeByKey.set(key,e);
      edgeKeys.add(key);
      input[offset++]=a;
      input[offset++]=b;
      input[offset++]=Number(!prev || !compare(prev.idx.edgeByKey.get(key),e));
    }
    const t=performance.now(), out=wasm.update();
    stats.kernelMs=performance.now()-t;
    if (!out) throw Error('rejected update');
    const header=new Uint32Array(wasm.memory.buffer,out,5+n);
    const links=header[4+n], length=5+n+links+header[1]+header[2];
    const result=new Uint32Array(wasm.memory.buffer,out,length).slice();
    const dirty=5+n+links;
    for (let j=0;j<result[1];j++) edges.add(keys[result[dirty+j]]);
    function get(id, direction) {
      const slot=slots.get(id);
      if (slot===undefined) return undefined;
      const values=new Set();
      for (let i=result[4+slot];i<result[5+slot];i++) {
        const k=keys[result[5+n+i]];
        if (!direction) {values.add(k);continue;}
        const {source,target}=edgeByKey.get(k);
        if (source===target) continue;
        if (source===id && direction!=='in') values.add(target);
        if (target===id && direction!=='out') values.add(source);
      }
      return values;
    }
    idx.incidentEdges={get:id=>get(id),has:id=>slots.has(id),size:n,maxDegree:result[0],
      *values(){for (const id of nodeIds) yield get(id);}};
    idx.incoming={get:id=>get(id,'in')};
    idx.outgoing={get:id=>get(id,'out')};
    idx.neighbors={get:id=>get(id,'both')};
    return publish(data,prev,epoch,{idx,nodes,edges,slots,backing,removed:result[2],rebuilt:result[3]});
  }
  function publish(data,prev,epoch,{idx,nodes,edges,slots,backing,removed,rebuilt}) {
    const context=caseContext();
    const reusable=prev && prev.data.membership_digest && data.membership_digest &&
      prev.data.membership_digest!==data.membership_digest && removed===0 &&
      prev.idx.edgeKeys.size===data.edges.length && prev.idx===state.graphView.fullIndex;
    const view=state.graphView;
    const plan=reusable?{context,idx,nodes,edges,view,graph:state.graph,revision:view.revision}:null;
    prior=new WeakMap([[data,{slots,context,idx,epoch,data,backing,plan,
      membership:data.membership_digest,analysis:data.analysis_revision,resolution:data.resolution_revision}]]);
    Object.assign(stats,{epoch,updates:stats.updates+1,dirtyNodes:nodes.size,
      dirtyEdges:edges.size,rebuilt,removed,wasmBytes:wasm?.memory.buffer.byteLength||0});
    return idx;
  }
  function createIndex(graph) {
    try { return build(graph); }
    catch (error) {
      prior=new WeakMap();
      stats.fallbacks++;
      stats.reason=String(error);
      return original(graph);
    }
  }

  // Check the renderer's own style and geometry invariants as well as Rust's
  // fact frontier. Manual moves and theme changes can affect unchanged rows.
  function partition(models,items,dirty,isEdge) {
    const changed=[];
    for (const m of models) {
      const id=isEdge?edgeKey(m):m.id, current=items.get(id)?.getModel();
      if (dirty.has(id) || !current || current.type!==m.type || current.label!==m.label ||
          (isEdge ? current.curvePolicy!==m.curvePolicy || (current.lane||0)!==(m.lane||0)
               || !same(current.controlPoints||[],m.controlPoints)
             : current.img!==m.img || current.x!==m.x || current.y!==m.y || !same(current.size,m.size)) ||
          !matchesGraphStyle(current.style,m.style) || !matchesGraphStyle(current.labelCfg?.style,m.labelCfg.style)) {
        changed.push(m);
      } else {
        current.data=m.data;
        current.fundsLabel=m.fundsLabel;
      }
    }
    return changed;
  }
  function ready(plan,inside=false) {
    if (!plan || state.screenFailed || state.screenRefreshRequired || !plan.graph || plan.graph.destroyed ||
        plan.graph!==state.graph || plan.view!==state.graphView || plan.view.fullIndex!==plan.idx) return false;
    const publication=prior.get(state.lastGraph);
    // renderGraph itself advances view.revision once before building models.
    const revision=inside && plan.revision!==undefined ? plan.revision+1 : plan.revision;
    return plan.view.revision===revision && currentFacts(publication) && publication.idx===plan.idx &&
      (!inside || plan.view.index===plan.idx);
  }
  function patch(graph,nodes,edges,nodeItems,edgeItems,changed) {
    if (!ready(active,true) || active.graph!==graph)
      return append(graph,nodes,edges,nodeItems,edgeItems,changed);
    const ns=partition(nodes,nodeItems,active.nodes,false);
    const dirty=active.edges;
    stats.patches++;
    const inspected=stats.inspectedByG6=[ns.length,0];
    // On compact scenes editedEdges() reads changed.edge lazily. G6 must
    // finish its node pass and invalidate adjacent routes before that read.
    function* afterNodes() {
      const es=partition(edges,edgeItems,dirty,true);
      inspected[1]=es.length;
      yield* es;
    }
    return append(graph,ns,afterNodes(),nodeItems,edgeItems,changed);
  }
  const render=window.renderGraph;
  window.renderGraph=function(rebinding,reconcile,options) {
    const g=state.graph, v=state.graphView, publication=prior.get(state.lastGraph);
    const plan=publication?.plan;
    if (publication) publication.plan=null;
    if (!ready(plan) || rebinding || options?.restoringCanvas || state.forceRebuild || !state.graphInited ||
        v.visibleIds || graphViewIsFiltered() ||
        v.nodeItems.size!==plan.idx.nodeIds.size || v.edgeItems.size!==plan.idx.edgeKeys.size ||
        ![...plan.idx.nodeIds].every(k=>v.nodeItems.has(k)) || ![...plan.idx.edgeKeys].every(k=>v.edgeItems.has(k)))
      return render.apply(this,arguments);
    const change=g.changeData, oldNodes=v.nodeItems, oldEdges=v.edgeItems;
    // Small scenes otherwise take changeData, even for a single value edit.
    // Keep production layout, labels, clipping, selection and camera handling.
    const reuse=window.prepareCanvasReuse?.(g,v,plan);
    active=plan;
    let retained=false;
    g.changeData=function(data,...rest) {
      // G6 4.8.19 diffItems keeps existing node containers in place but
      // enumerates nodes and freshly created anonymous edges in input order.
      // Edge paint, hits and node-local incidence must follow that order too.
      const layer=g.get('edgeGroup'), children=layer?.get('children');
      const native=()=>change.call(this,data,...rest);
      if (G6.version!=='4.8.19' || !ready(plan,true) || g.get('enabledStack') ||
          g.get('animate') || g.get('edgeMapper') || g.get('nodeMapper') || data.combos ||
          g.getCombos().length || !Array.isArray(data.edges) || !Array.isArray(data.nodes) ||
          data.edges.length!==oldEdges.size || data.nodes.length!==oldNodes.size ||
          !Array.isArray(children) || children.length!==data.edges.length ||
          data.edges.some(e=>e.id || e.stateStyles)) return native();
      const nodes=data.nodes.map(n=>oldNodes.get(n.id));
      const edges=data.edges.map(e=>oldEdges.get(edgeKey(e)));
      const groups=new Set(children);
      if (new Set(nodes).size!==nodes.length || nodes.some(n=>!n || n.destroyed || n.passive) ||
          edges.some(e=>!e || e.destroyed || e.passive || !groups.delete(e.getContainer()))) return native();
      const adj=new Map(nodes.map(n=>[n,[]]));
      for (const e of edges) {
        if (!adj.has(e.getSource()) || !adj.has(e.getTarget())) return native();
        adj.get(e.getSource()).push(e);
        adj.get(e.getTarget()).push(e);
      }
      if (nodes.some(n=>n.getEdges().length!==adj.get(n).length)) return native();
      retained=true;
      g.emit('beforechangedata');
      for (const items of [nodes,edges]) {
        for (const item of items) if (item.getStates().length) g.clearItemStates(item);
      }
      g.set({nodes,edges});
      for (let i=0;i<edges.length;i++) children[i]=edges[i].getContainer();
      // updateItem on a node can refresh adjacent edges. getShapeCfg merges
      // all internal state presets into their models on refresh. A fresh
      // edge model has only the configured presets at first draw. Retain
      // the internal presets for the next interaction in item.get('styles').
      const defaults=g.get('defaultEdge')?.style || {};
      const configured=g.get('edgeStateStyles') || {};
      const supplied=data.edges.map(e=>e.style);
      patch(g,data.nodes,data.edges,oldNodes,oldEdges,reuse?.changed);
      for (let i=0;i<edges.length;i++) {
        const item=edges[i], model=item.getModel();
        for (const k in item.get('styles')) {
          if (Object.hasOwn(model.style,k) && !Object.hasOwn(configured,k) &&
              !Object.hasOwn(defaults,k) && !Object.hasOwn(supplied[i],k)) delete model.style[k];
        }
        // applyGraphEdgeDetail may have replaced the style wholesale for
        // the last viewport's highlighted edges. Supply the graph's preset
        // again before production applies its current focus overrides.
        for (const k in configured) {
          if (!Object.hasOwn(model.style,k)) model.style[k]=configured[k];
        }
      }
      for (const [node,list] of adj) node.set('edges',list);
      g.emit('afterchangedata');
      if (ready(plan,true)) reuse?.install();
      return g;
    };
    try {
      const result=render.apply(this,arguments);
      // A local repaint can omit ink crossing the host boundary. Flush the
      // same version-guarded full draw as the workspace resize handler.
      if (retained && ready(plan,true)) {
        if (paintWorkspaceResize(g)) stats.fullDraws=(stats.fullDraws||0)+1;
        else g.paint();
      }
      return result;
    }
    finally {reuse?.restore();active=null;g.changeData=change;}
  };
  window.appendGraphItems=patch;
  window.FundsGraphView=Object.freeze({...FundsGraphView,createIndex});
  const view=state.graphView;
  if (view.index!==view.fullIndex) throw Error('open an unfiltered scene');
  view.index=view.fullIndex=createIndex(state.lastGraph);
  window.canvasDelta=stats;
  return stats;
};
