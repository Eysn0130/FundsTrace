import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const program=readFileSync(new URL('./snapshot.js',import.meta.url),'utf8');
const makeItem=m=>({getModel:()=>m});
const n=makeItem({id:'a',x:22.125,y:-11.125});
const b=makeItem({id:'b',x:4,y:5});
const edge=makeItem({source:'a',target:'b',controlPoints:[{x:-10.123456789,y:6.25}]});
const anchor={x:17.1234545,y:7.33456};
const view={revision:17,index:{},nodeItems:new Map([['a',n],['b',b]]),edgeItems:new Map([['a=>b',edge]]),
  edgeLabelGeometry:new Map([['a=>b',{anchor}]])};
const graph={getNodes:()=>[n,b],getEdges:()=>[edge]};
const data={membership_digest:'m',analysis_revision:'a',resolution_revision:4};
const state={graph,graphView:view,lastGraph:data,graphInited:true};
const context={caseId:1,canvasId:7,generation:5,canvasGeneration:9};
const fixture={case_id:1,nodes:[{id:'b',x:4,y:5},{id:'a',x:22.13,y:-11.12}],
  edges:[{source:'a',target:'b',controlPoints:[{x:-10.12,y:6.25}],lx:17.12,ly:7.33,
    labelRatio:.37,routeManual:true,data:{ids:['9007199254740993'],amount:'9999999999999999.99'}}]};
let release,filtered=false;
const scope={state,G6:{version:'4.8.19'},edgeKey:e=>e.source+'=>'+e.target,layoutJob:null,
  graphViewIsFiltered:()=>filtered,caseContext:()=>({...context}),
  isCurrentCase:c=>Object.keys(c).every(k=>c[k]===context[k]),
  window:{addEventListener:(event,f)=>{assert.equal(event,'load');f();},
    __collectSnapshot:async()=>new Promise(ok=>{release=ok;})}};
vm.runInNewContext(program,scope);
const collect=scope.window.__collectSnapshot;
const native=structuredClone(fixture);
const request=collect();
release(native);
const settled=JSON.parse(JSON.stringify(await request));
assert.deepEqual(native,fixture);
const expected=structuredClone(fixture);
expected.nodes[1]={...n.getModel()};
expected.edges[0].controlPoints=structuredClone(edge.getModel().controlPoints);
Object.assign(expected.edges[0],{lx:anchor.x,ly:anchor.y});
assert.deepEqual(settled,expected);
assert.deepEqual({...scope.window.canvasSnapshotCounts},{nodes:1,controls:1,anchors:1});

async function reject(mutator) {
  const copy=structuredClone(fixture);
  const pending=collect();
  const undo=mutator(copy);
  release(copy);
  assert.equal(await pending,null);
  undo?.();
}
await reject(()=>{context.canvasId++;context.canvasGeneration++;context.canvasId--;context.canvasGeneration++;});
await reject(()=>{context.caseId++;context.generation++;context.caseId--;context.generation++;});
await reject(()=>{data.resolution_revision++;});
await reject(()=>{data.analysis_revision='b';});
await reject(()=>{data.membership_digest='n';});
await reject(()=>{state.screenFailed=true;return ()=>{state.screenFailed=false;};});
await reject(()=>{state.screenRefreshRequired=true;return ()=>{state.screenRefreshRequired=false;};});
await reject(()=>{view.revision++;});
await reject(()=>{view.index={};});
await reject(()=>{state.lastGraph={...data};return ()=>{state.lastGraph=data;};});
await reject(()=>{anchor.x+=.00001;});
await reject(()=>{edge.getModel().controlPoints[0].x+=.00001;});
await reject(()=>{n.getModel().x+=.00001;});
await reject(s=>{s.nodes[1]={...s.nodes[0]};});
await reject(s=>{s.edges[0].controlPoints[0].y=6.26;});
await reject(s=>{s.edges.pop();});
await reject(()=>{filtered=true;return ()=>{filtered=false;};});
filtered=true;
const pass=collect();
release(native);
assert.equal(await pass,native);
console.log('Exact node, bend and anchor, native metadata, 17 retired or inconsistent snapshots and filtered passthrough passed');
