'use strict';
// Isolated diagnostic only. Observe real worker replies. Fault modes keep
// the captured label publication but must never commit a changed route.
window.curveAudit=(()=>{
  const check=(ok,message)=>{if (!ok) throw Error(message);};
  const frame=()=>new Promise(ok=>requestAnimationFrame(ok));
  let required,captured,control,interrupted,stage,mode='',started=0,ended=0;
  const refine=window.refineCanvasCurves,native=window.Worker;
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
        if (mode==='hold') {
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
    const result=await refine(...args);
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
