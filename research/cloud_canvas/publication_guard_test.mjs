// One candidate plan may bridge createIndex and its own render only.
// Exercise individual invalidations without touching the production renderer.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const read=name=>readFileSync(name,'utf8');
const ref=read('static/graph-view.js');
const candidate=read('research/cloud_canvas/adapter.js');
const control=read('research/cloud_canvas/full_control.js');
const wasm=readFileSync(process.argv[2]);
const graph=()=>({nodes:[{account:'a'},{account:'b'}],
  edges:[{source:'a',target:'b',ids:[1]}],tracked_ids:[1],
  analysis_revision:'a',resolution_revision:'r',membership_digest:'old'});
const failures=[];
let count=0;
for (const mode of ['Rust','JS']) {
  async function run(phase,key,change,expected) {
    const binding={caseId:1,canvasId:0,generation:2,canvasGeneration:3};
    const before=graph();
    const state={lastGraph:before,graph:{},graphInited:true};
    let reuse=0,appends=0;
    const env={state,binding,WebAssembly,performance,caseContext:()=>({...binding}),
      isCurrentCase:c=>Object.keys(binding).every(k=>binding[k]===c[k]),
      fetch:async()=>new Response(wasm,{headers:{'Content-Type':'application/wasm'}}),
      edgeKey:e=>e.source+'=>'+e.target,graphViewIsFiltered:()=>false,
      prepareCanvasReuse:()=>{reuse++;},
      appendGraphItems:()=>{appends++;},
      renderGraph:()=>{
        state.graphView.revision++;
        if (phase==='inside' && !appends) change(env);
        const v=state.graphView;
        env.appendGraphItems(state.graph,[],[],v.nodeItems,v.edgeItems);
      }};
    env.window=env;
    vm.createContext(env);
    vm.runInContext(ref,env);
    if (mode==='JS') vm.runInContext(control,env);
    vm.runInContext(candidate,env);
    const initial=env.FundsGraphView.createIndex(before);
    const view=state.graphView={revision:6,fullIndex:initial,index:initial,
      nodeItems:new Map([['a',{}],['b',{}]]),edgeItems:new Map([['a=>b',{}]])};
    const stats=await env.installCanvasDelta('test',env.canvasFullControl);
    if (phase==='prior') change(env);
    const next=structuredClone(before);
    next.membership_digest='new';
    next.edges[0].ids.push(2);
    next.tracked_ids.push(2);
    view.fullIndex=env.FundsGraphView.createIndex(next);
    state.lastGraph=next;
    view.index=view.fullIndex;
    if (phase==='entry') change(env);
    env.renderGraph();
    // Never carry a plan over to another render of the same publication.
    env.renderGraph();
    count++;
    try {
      assert.deepEqual([reuse,stats.patches,appends,stats.dirtyNodes,stats.fallbacks],expected);
    } catch {
      failures.push([mode,phase,key,[reuse,stats.patches,appends,stats.dirtyNodes,stats.fallbacks],expected]);
    }
  }
  await run('normal','full publication',null,[1,1,2,0,0]);
  for (const key of ['membership_digest','analysis_revision','resolution_revision'])
    await run('prior',key,e=>{e.state.lastGraph[key]+='!';},[0,0,2,2,0]);
  const invalidate={
    case:e=>{e.binding.caseId++;},canvas:e=>{e.binding.canvasId++;},
    caseABA:e=>{e.binding.caseId++;e.binding.caseId--;e.binding.generation+=2;},
    canvasABA:e=>{e.binding.canvasId++;e.binding.canvasId--;e.binding.canvasGeneration+=2;},
    membership:e=>{e.state.lastGraph.membership_digest='other';},
    analysis:e=>{e.state.lastGraph.analysis_revision='other';},
    resolution:e=>{e.state.lastGraph.resolution_revision='other';},
    revision:e=>{e.state.graphView.revision++;},
    sameViewData:e=>{e.state.graphView={...e.state.graphView};},
    graph:e=>{e.state.graph={...e.state.graph};},
    retired:e=>{e.state.graph.destroyed=true;},
    invalid:e=>{e.state.screenFailed=true;},
    refresh:e=>{e.state.screenRefreshRequired=true;},
    fullIndex:e=>{e.state.graphView.fullIndex={};},
    sameFacts:e=>{e.state.lastGraph=structuredClone(e.state.lastGraph);},
    superseded:e=>{e.FundsGraphView.createIndex(structuredClone(e.state.lastGraph));},
    projection:e=>{e.FundsGraphView.createIndex({nodes:[],edges:[]});}
  };
  for (const [key,fn] of Object.entries(invalidate)) {
    await run('entry',key,fn,[0,0,2,0,0]);
    await run('inside',key,fn,[1,0,2,0,0]);
  }
}
console.log(count,'publication guards, rejected expectations',failures.length);
assert.deepEqual(failures,[]);
