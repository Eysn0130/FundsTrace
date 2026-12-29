'use strict';
// Isolated diagnostic only. Observe real worker replies. Fault modes keep
// the captured label publication but must never commit a changed route.
window.curveAudit=(()=>{
  const check=(ok,message)=>{if (!ok) throw Error(message);};
  const frame=()=>new Promise(ok=>requestAnimationFrame(ok));
  let required,captured,control,interrupted,stage,mode='',started=0,ended=0;
  const refine=window.refineCanvasCurves,native=window.Worker;
  let delivery=null;
  // Exercise retirements at the instant an authentic worker message is
  // delivered. All overrides are local to this synthetic page. Never edit
  // a row or the backend. The ABA cases use an older captured generation
  // with the same current identifiers. Separate binding tests switch views.
  async function deliverRetired(args,shape,camera) {
    const [binding,g,v,labels]=args,ctx={...binding},history=[];
    const publication=state.lastGraph;
    const trials=[
      ['case',ctx,'caseId',-1],['canvas',ctx,'canvasId',-1],
      ['case-aba',ctx,'generation',ctx.generation-2],
      ['canvas-aba',ctx,'canvasGeneration',ctx.canvasGeneration-2],
      ['view',v,'revision',v.revision+1],['index',v,'index',{}],
      ['graph',state,'lastGraph',{...publication}],
      ['membership',state,'tracked',new Set(state.tracked)],
      ['conflict',state,'screenRefreshRequired',true],
      ['camera',v,'surfacePan',true],['export',v,'exportDepth',1],
      ['pending-layout',v,'movingArcs',true]
    ];
    // A frozen publication is tested by replacement above. Where the
    // ordinary parsed header is mutable test its revision fields too.
    for (const key of ['analysis_revision','membership_digest','resolution_revision']) {
      if (Object.getOwnPropertyDescriptor(publication,key)?.writable)
        trials.push([key,publication,key,'retired']);
    }
    for (const [name,obj,key,substitute] of trials) {
      const previous=obj[key],own=Object.hasOwn(obj,key);
      let tested=false;
      delivery=notify=>{
        try {obj[key]=substitute;tested=true;notify();}
        finally {if (own) obj[key]=previous;else delete obj[key];}
      };
      let reply;
      try {reply=await refine(ctx,g,v,labels);}
      finally {delivery=null;}
      check(tested && reply.declined==='stale' && started===ended && shape===pose() &&
        JSON.stringify(camera)===JSON.stringify(gestures.matrix()),'retirement '+name);
      history.push(name);
    }
    return history;
  }
  function verifyPayload(scene) {
    // Every string is a path opcode or a dense numerical ordinal.
    const inspect=value=>{
      if (Array.isArray(value)) return value.forEach(inspect);
      if (value && typeof value==='object') return Object.values(value).forEach(inspect);
      check(value==null || Number.isFinite(value) ||
        (typeof value==='string' && /^(?:[MLQC]|[0-9]{1,4})$/.test(value)),'unexpected worker value');
    };
    inspect(scene);
  }
  window.Worker=class TrialWorker extends native {
    constructor(url,...args) {
      super(url,...args);
      if (!String(url).endsWith('/curve_plan.js')) return;
      started++;
      this.addEventListener('message',e=>{
        if (delivery) {
          e.stopImmediatePropagation();
          check(e.data.answer.proposals.length>0,'need a positive proposal for invalidation');
          delivery(()=>this.onmessage(e));
        } else if (mode==='hold' || mode==='timeout') {
          e.stopImmediatePropagation();
          interrupted={port:this,reply:e.data};
        } else if (mode==='invalid') {
          e.data.answer.proposals=[{slot:-1,step:0}];
        } else if (mode==='rollback') {
          const q=localCurvePlan.quality(captured);
          const clear=captured.targets.find(({slot})=>!q.collisionKeys.edgeLabel.some(pair=>{
            const [path,owner]=JSON.parse(pair);
            return path===String(slot) || owner==='edgeLabel:'+slot;
          }) && localCurvePlan.point(captured,slot,0));
          check(clear,'missing clear control');
          // Moving a contact-free item alone cannot remove a contact.
          e.data.answer.proposals=[{slot:clear.slot,step:0}];
        }
      },true);
    }
    postMessage(value,...rest) {
      if (value?.bounds && value?.targets) {
        verifyPayload(value);
        captured=structuredClone(value);
      }
      super.postMessage(value,...rest);
    }
    terminate() {
      ended++;
      return super.terminate();
    }
  };
  function pose() {
    const data=state.graph.getEdges().map(item=>{
      const m=item.getModel();
      return [edgeKey(m),m.type,m.curvePolicy,m.controlPoints,m.fundsLabel];
    }).sort((a,b)=>a[0]<b[0]?-1:a[0]>b[0]?1:0);
    return JSON.stringify(data);
  }
  window.refineCanvasCurves=async (...args)=>{
    required={edgeKeys:new Set(),nodeIds:new Set()};
    const evidence=canvasCoverage(required);
    check(!evidence.unmeasured && !evidence.missing.length && !evidence.outOfIndex.length,
      'unable to validate complete local obstacles');
    const shape=pose(),camera=gestures.matrix(),text=gestures.clearance();
    const retired=mode==='retire'?await deliverRetired(args,shape,camera):null;
    const result=await refine(...args);
    if (retired) result.retired=retired;
    stage={hits:text.hits,unchanged:shape===pose(),text:JSON.stringify(text.texts)===
      JSON.stringify(gestures.clearance().texts),camera:JSON.stringify(camera)===JSON.stringify(gestures.matrix())};
    return result;
  };
  window.observeCurvePlan=(initial,answer,report)=>{
    if (report.inline) {
      verifyPayload(initial.scene);
      captured=structuredClone(initial.scene);
      check(JSON.stringify(localCurvePlan.plan(captured))===JSON.stringify(answer),'missed a curve proposal');
    }
    check(JSON.stringify(initial.scene)===JSON.stringify(captured),'different worker input');
    check([...required.edgeKeys].every(key=>initial.keys.includes(key)) &&
      [...required.nodeIds].every(key=>initial.nodeKeys.includes(key)),'omitted visible obstacle');
    report.required=[required.nodeIds.size,required.edgeKeys.size];
    report.packed=[initial.scene.nodes.length,initial.scene.edges.length];
    control=structuredClone(answer);
  };
  function trial(kind) {
    mode=kind;interrupted=null;stage=null;
    window.curveSettled=false;
    window.testFlight=arrangeCanvasLabels().finally(()=>{window.curveSettled=true;});
  }
  async function finish() {
    const result=await window.testFlight;
    mode='';
    if (interrupted) {
      const before=pose();
      interrupted.port.dispatchEvent(new MessageEvent('message',{data:interrupted.reply}));
      await frame();
      check(before===pose(),'late result installed');
      interrupted=null;
    }
    check(stage?.text && stage.camera && started===ended,'text, camera or worker lifetime');
    return {result,stage,started,ended};
  }
  async function compare(worker) {
    check(control && captured,'no worker projection');
    const before=JSON.stringify(captured);
    await frame();
    let open=true,maxGap=0,ticks=0,last=performance.now();
    const tick=()=>{
      if (!open) return;
      const now=performance.now();
      maxGap=Math.max(maxGap,now-last);last=now;ticks++;
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
    const start=last;
    const result=worker?await new Promise((resolve,reject)=>{
      const port=new native('/lab/assets/curve_plan.js');
      port.onmessage=e=>{port.terminate();resolve(e.data);};
      port.onerror=e=>{port.terminate();reject(new Error(e.message));};
      port.postMessage(captured);
    }):{answer:localCurvePlan.plan(captured),computeMs:performance.now()-start};
    const end=performance.now();
    open=false;
    maxGap=Math.max(maxGap,end-last);
    check(JSON.stringify(captured)===before && JSON.stringify(result.answer)===JSON.stringify(control),
      'plan or snapshot mismatch');
    check(started===ended,'worker retained');
    return {worker,compute:result.computeMs,wall:end-start,maxGap,ticks};
  }
  function checkGeometry(saved,keys) {
    const original=JSON.parse(saved),actual=JSON.parse(pose()),planned=new Set(keys);
    check(actual.length===original.length,'edge count');
    for (let i=0;i<original.length;i++) {
      const [id,type,policy,points,label]=actual[i];
      if (!planned.has(id)) check(JSON.stringify(actual[i])===JSON.stringify(original[i]),'changed '+id);
      else {
        const prior=original[i],recipe=state.graphView.autoRoutes[id];
        check(id===prior[0] && type===prior[1] && label===prior[4] && policy==='obstacle-aware' &&
          points.length===1 && JSON.stringify(points)===JSON.stringify(recipe?.controlPoints) &&
          !Object.hasOwn(state.edgeTypes,id) && !state.edgeBendPos[id]?.length,'invalid route '+id);
        const {source:a,target:b}=recipe,c=points[0],dx=b.x-a.x,dy=b.y-a.y;
        check(Math.abs(dx*(c.y-a.y)-dy*(c.x-a.x))/Math.hypot(dx,dy)>=1,'flattened automatic curve');
        planned.delete(id);
      }
    }
    check(!planned.size,'unknown proposal');
    return true;
  }
  return {trial,finish,held:()=>!!interrupted,compare,pose,checkGeometry};
})();
