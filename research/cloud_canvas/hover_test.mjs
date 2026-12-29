// Drive the one-frame handoff deterministically, including A-B-A retirement.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

let notify,dispose,allowed=true,autopaint=true,hit=null,paintCount=0,ticket=0;
const frames=new Map(), graph={get:key=>key==='autoPaint'?autopaint:null};
const state={graph,graphInited:true,graphView:{index:{},revision:1},lastGraph:{}};
const context={caseId:1,canvasId:1,generation:1,canvasGeneration:1};
const env={
  state,performance,
  document:{getElementById:()=>({hasAttribute:()=>hit!==null})},
  MutationObserver:class {
    constructor(fn) {notify=fn;}
    observe() {}
    disconnect() {notify=null;}
  },
  requestAnimationFrame:fn=>{frames.set(++ticket,fn);return ticket;},
  cancelAnimationFrame:id=>frames.delete(id),
  caseContext:()=>({...context}),
  isCurrentCase:before=>Object.keys(context).every(k=>before[k]===context[k]),
  graphCameraInteractionAllowed:()=>allowed,
  paintWorkspaceResize:g=>{assert.equal(g,state.graph);paintCount++;return true;},
  window:{addEventListener:(event,fn)=>{assert.equal(event,'pagehide');dispose=fn;}}
};
vm.runInNewContext(readFileSync('research/cloud_canvas/hover.js','utf8'),env);
function change(value) {
  const oldValue=hit;
  hit=value;
  notify([{oldValue}]);
}
function exit() {
  change('node');
  change('edge');
  change(null);
  assert.equal(frames.size,1);
}
function flush() {
  for (const [id,fn] of frames) {
    frames.delete(id);
    fn();
  }
}
exit();
change('node');
flush();
assert.equal(paintCount,0);
change(null);
flush();
assert.equal(paintCount,1);
for (const changeBinding of [
  ()=>{context.caseId++;context.caseId--;context.generation+=2;},
  ()=>{context.canvasId++;context.canvasId--;context.canvasGeneration+=2;},
  ()=>{context.caseId++;},()=>{context.canvasId++;},
  ()=>{state.graphView.revision++;},
  ()=>{state.graphView={...state.graphView};},
  ()=>{state.graph={...state.graph};},
  ()=>{state.lastGraph={};},
  ()=>{state.lastGraph.membership_digest='new';},
  ()=>{state.lastGraph.analysis_revision='new';},
  ()=>{state.lastGraph.resolution_revision='new';},
  ()=>{state.graphView.index={};},
  ()=>{state.screenRefreshRequired=true;},
  ()=>{state.screenFailed=true;},
  ()=>{state.graphView.exportDepth=1;},
  ()=>{state.graphView.surfacePan=true;},
  ()=>{allowed=false;},
  ()=>{autopaint=false;}
]) {
  exit();
  changeBinding();
  flush();
  assert.equal(paintCount,1,changeBinding.toString());
  state.screenRefreshRequired=state.screenFailed=false;
  state.graphView.exportDepth=0;
  state.graphView.surfacePan=false;
  allowed=autopaint=true;
}
exit();dispose();flush();
assert.equal(notify,null);
assert.equal(paintCount,1);
const s=env.window.canvasHover;
assert.equal(s.drawn+s.cancelled,s.scheduled);
console.log('hover settlement, coalescing, stale binding and page retirement passed',s.scheduled);
