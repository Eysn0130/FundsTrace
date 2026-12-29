'use strict';
// Injected by binding_lab only. Every gate delays a genuine loopback response.
// A second synthetic client uses the same compare-and-set contract.
window.bindingChecks=(n=>{
  const assert=(ok,message)=>{if (!ok) throw Error(message);};
  const real=window.fetch, editor=FundsCanvasEditor, key='A0=>A1';
  const extra=n+1;
  const get=async()=>api('/api/graph?case_id=1&canvas_id=0');
  const put=async (next,canvas=0,prior=null)=>{
    const expected=prior??(await get()).tracked_ids;
    return api('/api/track/state',{method:'PUT',...jsonOpts({
      case_id:1,canvas_id:canvas,expected_ids:expected,desired_ids:next
    })});
  };
  const original=Array.from({length:n},(_,i)=>i+1);
  async function settled() {
    const deadline=performance.now()+60000;
    for (;;) {
      if (performance.now()>deadline) throw Error('canvas did not settle');
      await new Promise(requestAnimationFrame);
      if (!state.graphLoading && !layoutJob && state.graphView.viewportFrame==null) break;
    }
  }
  async function refresh() {
    await loadGraph(false,caseContext());
    await settled();
  }
  async function confirm(added) {
    await settled();
    assert(state.caseId===1 && !state.canvasId,'unexpected binding');
    await auditCanvas(n,added);
    assert(state.tracked.has(extra)===added,'stale local membership');
    const digest=(await get()).membership_digest;
    assert(state.lastGraph.membership_digest===digest,'stale graph digest');
  }
  async function gate(path,launch,intervene) {
    const arrived=Promise.withResolvers(),release=Promise.withResolvers();
    const t=performance.now(), responses=[];
    let waiting=true,blockMs,timeout;
    const deadline=new Promise((_,reject)=>{
      timeout=setTimeout(()=>reject(Error('test gate timed out '+path)),90000);
    });
    try {
      window.fetch=async function(url,options) {
        if (!String(url).startsWith(path)) return real.apply(this,arguments);
        const delay=waiting;
        waiting=false;
        const response=await real.apply(this,arguments);
        responses.push(response.status);
        if (delay) {
          const start=performance.now();
          arrived.resolve();
          await release.promise;
          blockMs=performance.now()-start;
        }
        return response;
      };
      const pending=launch();
      await Promise.race([deadline,arrived.promise,pending.then(x=>{throw Error('no receipt '+JSON.stringify(x));})]);
      const check=await Promise.race([intervene(),deadline]);
      release.resolve();
      const receipt=await pending;
      await check(receipt);
      return {responses,blockMs,elapsed:performance.now()-t,status:receipt?.status};
    } finally {clearTimeout(timeout);release.resolve();window.fetch=real;}
  }
  let canvas;
  async function setup() {
    await confirm(false);
    const other=await api('/api/canvases/save',{method:'POST',...jsonOpts({
      case_id:1,name:'Synthetic second canvas',snapshot:{}
    })});
    canvas=other.canvas_id;
    await put([extra],canvas,[]);
    return canvas;
  }
  async function roundTrip(mode,holdWrite=false) {
    const old=caseContext();
    const switchTo=mode==='case'?selectCase:activateCanvas;
    switchTo(mode==='case'?2:canvas);
    assert(!isCurrentCase(old) && !ledgerLab.current,'prior drawer alive');
    await refresh();
    const data=state.graphView.edgeItems.get(key)?.getModel().data;
    assert(state.lastGraph.edges.length===1 && data?.ids.length===1,'wrong B topology');
    assert(data.ids[0]===(mode==='case'?n+2:extra) &&
      data.amount_totals[0].amount===(mode==='case'?'123.45':'0.03'),'aliased B facts');
    assert(editor.history.status().count===0,'history crossed binding');
    switchTo(mode==='case'?1:0);
    assert(!isCurrentCase(old),'retired A current');
    if (holdWrite) {
      // New A must wait for the previous A's already-sent write. Return
      // control to gate so it can deliver that receipt before we await A.
      const sequence=graphRequestSequence;
      let finished=false;
      const resuming=refresh().then(()=>{finished=true;});
      await new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)));
      assert(!finished && sequence===graphRequestSequence && !editor.membership.snapshot().available,
        'A read or edited before settlement');
      return {resuming};
    }
    await refresh();
    assert(editor.history.status().count===0,'ABA restored stale history');
  }
  async function retire(mode) {
    return gate('/api/graph?',()=>loadGraph(false,caseContext()),async()=>{
      if (mode==='reorder') {
        await put([...original,extra]);
        await refresh();
      } else await roundTrip(mode);
      const current=state.lastGraph, index=state.graphView.fullIndex,epoch=canvasDelta.epoch;
      return async()=>{
        assert(state.lastGraph===current && state.graphView.fullIndex===index &&
          canvasDelta.epoch===epoch,'late graph republished '+mode);
        await confirm(mode==='reorder');
        if (mode==='reorder') {await put(original);await refresh();await confirm(false);}
      };
    });
  }
  async function burst() {
    return gate('/api/track/state',()=>editor.membership.set([extra],true),async()=>{
      const later=editor.membership.set([extra],false);
      return async early=>{
        const last=await later;
        assert(early.status==='superseded' && last.ok,'wrong final intent '+JSON.stringify([early,last]));
        await confirm(false);
      };
    });
  }
  async function conflict() {
    await put([...original,extra]);
    const receipts=[];
    try {
      window.fetch=async function(url) {
        const res=await real.apply(this,arguments);
        if (String(url).startsWith('/api/track/state')) receipts.push(res.status);
        return res;
      };
      const result=await editor.membership.set([1],false);
      assert(!result.ok && receipts.length===1 && receipts[0]===409,'unexpected overwrite');
      const actual=await get();
      assert(actual.tracked_ids.length===n+1 && actual.tracked_ids.includes(1),'conflict lost data');
      if (!state.tracked.has(extra)) await refresh();
      await confirm(true);
      return {receipts,status:result.status};
    } finally {window.fetch=real;}
  }
  async function switchWrite() {
    return gate('/api/track/state',()=>editor.membership.set([extra],false),async()=>{
      const {resuming}=await roundTrip('canvas',true);
      return async result=>{
        await resuming;
        assert(!result.ok && result.status==='stale','late write activated');
        await confirm(false);
        assert(editor.history.status().count===0,'late history entry');
      };
    });
  }
  async function loseReceipt() {
    let writes=0;
    try {
      window.fetch=async function(url) {
        const response=await real.apply(this,arguments);
        if (!String(url).startsWith('/api/track/state')) return response;
        writes++;
        assert(response.status===200,'missing commit');
        throw TypeError('Synthetic lost receipt after commit');
      };
      const result=await editor.membership.set([extra],true);
      const actual=await get();
      assert(!result.ok && writes===1 && actual.tracked_ids.includes(extra),'blind inversion');
      assert(!editor.membership.snapshot().available && editor.history.status().count===0,
        'unconfirmed scene is editable');
      return {writes,status:result.status,serverCount:actual.tracked_ids.length};
    } finally {window.fetch=real;}
  }
  async function stream() {
    // Ask for a complete fresh stream, hold the first chunk, supersede the
    // request and verify that cancellation propagates through the decoder.
    const start=performance.now();
    const arrived=Promise.withResolvers(),release=Promise.withResolvers(),canceled=Promise.withResolvers();
    let first=true,bytes=0,total=0;
    try {
      window.fetch=async function(url,options) {
        if (!first || !String(url).startsWith('/api/graph?')) return real.apply(this,arguments);
        first=false;
        const headers=new Headers(options.headers);
        headers.set('X-FundsTrace-Graph','rows-v1');
        const response=await real(url,{...options,headers});
        assert(response.headers.get('content-type').includes('ndjson'),'no full stream');
        const reader=response.body.getReader();
        const body=new ReadableStream({
          async pull(sink) {
            const r=await reader.read();
            if (r.done) {sink.close();return;}
            total++;
            bytes+=r.value.byteLength;
            if (total===1) {arrived.resolve();await release.promise;}
            sink.enqueue(r.value);
          },
          cancel(why) {canceled.resolve(performance.now());return reader.cancel(why);}
        });
        return new Response(body,{headers:response.headers});
      };
      const pending=loadGraph(false,caseContext());
      await Promise.race([arrived.promise,pending.then(()=>{throw Error('no stream received');})]);
      const replaced=performance.now();
      await refresh();
      const latest=state.lastGraph, epoch=canvasDelta.epoch;
      const sent=performance.now();
      release.resolve();
      await pending;
      const at=await Promise.race([canceled.promise,new Promise(ok=>setTimeout(()=>ok(null),5000))]);
      assert(at && state.lastGraph===latest && canvasDelta.epoch===epoch,'stale stream published or not canceled');
      await confirm(false);
      return {bytes,total,firstMs:replaced-start,cancelAfterReleaseMs:at-sent,retiredMs:at-replaced};
    } finally {release.resolve();window.fetch=real;}
  }
  return {setup,retire,burst,conflict,switchWrite,loseReceipt,stream,confirm};
});
