import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

globalThis.window=globalThis;
globalThis.addEventListener=(type,fn)=>{if (type==='DOMContentLoaded') fn();};
const context={caseId:1,canvasId:2,generation:3,canvasGeneration:4};
globalThis.isCurrentCase=ctx=>Object.keys(context).every(k=>context[k]===ctx[k]);
globalThis.graphViewIsFiltered=()=>false;
globalThis.layoutJob=null;
globalThis.edgeKey=e=>JSON.stringify([e.source,e.target]);
const members=['9007199254740992','9007199254740993'];
const snapshot={case_id:1,view:{scope:'all',mode:'overview',analysis_revision:'current'},
  nodes:[{id:'d',x:30,y:50},{id:'a=>b',x:70,y:90}],
  edges:[{source:'a=>b',target:'d',data:{ids:[...members]}}],
  display:{canvasLabCamera:{version:1,width:640,height:480,resolution:null,digest:'d1',
    matrix:[1,0,0,0,1,0,100,100,1]}}};
const state=globalThis.state={graphView:{},lastGraph:{membership_digest:'d1',analysis_revision:'current',
  nodes:[{account:'a=>b'},{account:'d'}],edges:[{source:'a=>b',target:'d',ids:[...members].reverse()}]},
  graph:{getWidth:()=>640,getHeight:()=>480,get:()=>undefined,
    getNodes:()=>snapshot.nodes.map(n=>({getModel:()=>n}))}};
let release;
globalThis.caseContext=()=>({...context});
globalThis.__collectSnapshot=async()=>new Promise(ok=>{release=ok;});
vm.runInThisContext(readFileSync(process.argv[2]||'research/cloud_canvas/camera.js','utf8'));
const valid=canvasCamera.valid;
assert(valid(snapshot,context));
for (const key of Object.keys(context)) assert(!valid(snapshot,{...context,[key]:context[key]-1}));
for (const mutate of [
  x=>x.nodes[0].x=NaN, x=>x.nodes[0].id=x.nodes[1].id, x=>x.nodes[0]=null,
  x=>x.edges[0].source='d', x=>x.edges[0].target='unknown',x=>x.edges[0].data.ids[1]=members[0],
  x=>x.edges[0].data.ids=[],x=>x.edges[0].data.ids.pop(),x=>x.edges[0].data.ids[0]='9007199254740994',
  x=>x.edges[0].data.ids[0]=[members[0]], x=>x.edges[0].data.ids[0]=Number(members[0]),
  x=>x.edges[0]=null,x=>x.view.analysis_revision='wrong',x=>x.view.mode='neighborhood',
  x=>x.display.canvasLabCamera.digest='wrong',x=>x.display.canvasLabCamera.resolution='wrong',
  x=>x.display.canvasLabCamera.height=481,x=>x.display.canvasLabCamera.matrix[7]=999,
  x=>x.display.canvasLabCamera.matrix[0]=Infinity
]) {
  const value=structuredClone(snapshot);
  mutate(value);
  assert(!valid(value,context),mutate.toString());
}
state.graphLoading=true;
assert(!valid(snapshot,context));
state.graphLoading=false;
state.graphView.visibleIds=new Set(['d']);
assert(!valid(snapshot,context));
state.graphView.visibleIds=null;
for (const id of [0,-1,'01','9223372036854775808',true,null,[1]]) {
  const x=structuredClone(snapshot),saved=state.lastGraph.edges[0].ids;
  state.lastGraph.edges[0].ids=x.edges[0].data.ids=[id];
  assert(!valid(x,context));
  state.lastGraph.edges[0].ids=saved;
}
const base=structuredClone(snapshot);
delete base.display.canvasLabCamera;
const matrix=()=>snapshot.display.canvasLabCamera.matrix;
state.graph.get=k=>k==='group'?{getMatrix:matrix}:undefined;
state.graphView.index={};state.graphView.revision=10;
const snap=async change=>{
  const result=structuredClone(base);
  result.view.analysis_revision=state.lastGraph.analysis_revision;
  const pending=__collectSnapshot({scope:'all'});
  const restore=change?.(result);
  release(result);
  const settled=await pending;
  restore?.();
  assert.equal(settled,result);
  return result.display.canvasLabCamera;
};
assert.deepEqual(await snap(),snapshot.display.canvasLabCamera);
for (const change of [
  ()=>{context.canvasGeneration+=2;},
  ()=>{context.generation+=2;},
  ()=>{state.graphView={...state.graphView};},
  ()=>{state.graphView.revision++;},
  ()=>{state.graphView.index={};},
  ()=>{state.lastGraph.membership_digest+='!';},
  ()=>{state.lastGraph.analysis_revision+='!';},
  ()=>{state.lastGraph.resolution_revision=3;},
  ()=>{state.screenFailed=true;return ()=>{state.screenFailed=false;};},
  ()=>{state.screenRefreshRequired=true;return ()=>{state.screenRefreshRequired=false;};},
  ()=>{state.graph.destroyed=true;return ()=>{state.graph.destroyed=false;};},
  ()=>{state.graph.getWidth=()=>641;},
  ()=>{state.graph.getHeight=()=>481;},
  ()=>{matrix()[6]++;},
  x=>{x.case_id++;},x=>{x.view.scope='visible';},x=>{x.view.analysis_revision='changed';}
]) assert.equal(await snap(change),undefined,change.toString());
console.log('camera binding, exact directed membership, guarded fit and 17 capture invalidations passed');
