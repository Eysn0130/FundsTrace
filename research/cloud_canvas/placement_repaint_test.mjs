// Real history serialization with small synthetic camera and drawing doubles.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const callbacks=new Set(),frames=new Map();
let frame=0,painted=0,close,allowed=true,accept=true,position=1;
const context={caseId:1,canvasId:1,generation:1,canvasGeneration:1};
const graph={get:key=>key==='autoPaint'};
const state={graph,graphInited:true,graphView:{index:{},revision:0},
  lastGraph:{analysis_revision:'synthetic',membership_digest:'A'}};
const window={addEventListener:(name,fn)=>{assert.equal(name,'pagehide');close=fn;}};
const env=vm.createContext({
  window,state,performance,layoutJob:null,
  caseContext:()=>({...context}),
  isCurrentCase:before=>Object.keys(context).every(k=>before[k]===context[k]),
  requestAnimationFrame:fn=>{frames.set(++frame,fn);return frame;},
  cancelAnimationFrame:id=>frames.delete(id),
  graphCameraInteractionAllowed:()=>allowed && !history.status().busy,
  paintWorkspaceResize:g=>{assert.equal(g,state.graph);painted++;return true;}
});
const run=path=>vm.runInContext(readFileSync(path,'utf8'),env);
run('static/canvas-history.js');
const history=window.FundsCanvasHistory.create({
  capture:()=>({position}),
  restore:async target=>{
    if(!accept) return false;
    position=target.position;
    state.graphView.revision++;
    return true;
  },
  onChange:()=>{for(const fn of callbacks) fn();}
});
env.FundsCanvasEditor={history,membership:{subscribe(fn){
  callbacks.add(fn);fn();return ()=>callbacks.delete(fn);
}}};
run('research/cloud_canvas/placement_repaint.js');
const caption='placement';
history.record(caption,{position:0},{position:1});
window.watchPlacementTravel(caption);
window.watchPlacementTravel(caption);
assert.equal(callbacks.size,1);
function flush(){
  for(const [key,callback] of frames) {frames.delete(key);callback();}
}
async function toggle() {
  const old=position;
  assert.equal(await (old?history.undo():history.redo()),true);
  assert.equal(position,1-old);
  assert.equal(frames.size,1);
}
for(const change of [
  ()=>context.generation++,()=>context.canvasGeneration++,
  ()=>{state.lastGraph={...state.lastGraph};},
  ()=>state.graphView.revision++,
  ()=>{state.graphView={...state.graphView};},
  ()=>{state.lastGraph.analysis_revision+='1';},
  ()=>{state.lastGraph.membership_digest+='1';},
  ()=>{allowed=false;},
  ()=>{state.graphView.exportDepth=1;},
  ()=>{state.graphView.surfacePan=true;},
  ()=>{env.layoutJob={};}
]) {
  await toggle();
  change();flush();assert.equal(painted,0);
  allowed=true;state.graphView.exportDepth=0;state.graphView.surfacePan=false;env.layoutJob=null;
}
await toggle();await toggle();flush();
assert.equal(painted,1);
accept=false;
assert.equal(await (position?history.undo():history.redo()),false);
assert.equal(frames.size,0);
accept=true;
history.reset();
history.record('other',{position:0},{position:1});
assert.equal(await history.undo(),true);
assert.equal(frames.size,0);
history.record(caption,{position:0},{position:1});
await history.undo();
assert.equal(frames.size,1);
close();flush();
assert.equal(painted,1);
assert.equal(callbacks.size,0);
assert.equal(window.placementTravel,undefined);
console.log('Placement travel, guarded paints, failed restore, binding, overlap, unrelated steps and close passed.');
