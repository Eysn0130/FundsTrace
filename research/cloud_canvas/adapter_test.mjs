// Run from repository root with Node 22 and a path to the built module.
import assert from 'node:assert/strict';
import {isDeepStrictEqual} from 'node:util';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
const wasm = readFileSync(process.argv[2]);
globalThis.window = globalThis;
globalThis.fetch = async () => new Response(wasm,{headers:{'Content-Type':'application/wasm'}});
for (const file of ['static/graph-view.js','research/cloud_canvas/adapter.js'])
  vm.runInThisContext(readFileSync(file,'utf8'),{filename:file});
const control=process.argv.includes('--full-control');
if (control) vm.runInThisContext(readFileSync('research/cloud_canvas/full_control.js','utf8'));
const ref = FundsGraphView.createIndex;
let binding = {caseId:1,canvasId:0,generation:1,canvasGeneration:1};
globalThis.caseContext = () => ({...binding});
globalThis.isCurrentCase = x => Object.keys(binding).every(k=>binding[k]===x[k]);
globalThis.edgeKey = e => [e.source,e.target].map(id=>id.replaceAll('%','%25').replaceAll('=>','=%3E')).join('=>');
const ids = ['A','A=>B','B=>C','C','A=%3EB','空',''];
const pairs = ids.flatMap(a=>ids.map(b=>[a,b]));
const make = step => ({
  nodes:ids.map((account,i)=>({account,is_main:Number(i===step%ids.length)})),
  edges:pairs.filter((_,i)=>(step+i)%5).map(([source,target],i)=>({source,target,ids:[i+step]})),
  membership_digest:String(step),analysis_revision:'r1',resolution_revision:null,tracked_ids:[]
});
const first = make(0);
const base = ref(first);
globalThis.state={lastGraph:first,graphView:{index:base,fullIndex:base}};
await installCanvasDelta('test',window.canvasFullControl);
assert.equal(!!canvasDelta.fullControl,control);
assert.equal(canvasDelta.wasmBytes===0,control);
function check(actual,expected) {
  for (const name of ['nodeById','edgeByKey','nodeIds','edgeKeys','mainNodeIds'])
    assert.deepEqual([...actual[name]],[...expected[name]]);
  for (const id of [...ids,'unknown']) {
    for (const name of ['incoming','outgoing','neighbors','incidentEdges'])
      assert.deepEqual(actual[name].get(id),expected[name].get(id));
    assert.deepEqual(FundsGraphView.neighborhood(actual,id),FundsGraphView.neighborhood(expected,id));
  }
  assert.equal(actual.incidentEdges.maxDegree,expected.incidentEdges.maxDegree);
  assert.deepEqual([...actual.incidentEdges.values()],[...expected.incidentEdges.values()]);
}
const snapshot=state.graphView.index;
for (let i=1;i<=120;i++) {
  if (i===30 || i===31) binding={...binding,caseId:i===30?2:1,generation:i};
  if (i===60 || i===61) binding={...binding,canvasId:i===60?1:0,canvasGeneration:i};
  const data=make(i);
  if (i===80) data.analysis_revision='r2';
  if (i===90) data.resolution_revision='other';
  if (i%2===0) {data.nodes.reverse();data.edges.reverse();}
  const actual=FundsGraphView.createIndex(data);
  check(actual,ref(data));
  const reset=[30,31,60,61,80,81,90,91].includes(i);
  const previous=state.lastGraph;
  const oldRow=(key,rows,match)=>rows.find(r=>match(r)===key);
  const changed=new Set(data.nodes.filter(row=>reset||
    !isDeepStrictEqual(row,oldRow(row.account,previous.nodes,n=>n.account))).map(row=>row.account));
  const dirty=data.edges.filter(row=>changed.has(row.source)||changed.has(row.target)||
    !isDeepStrictEqual(row,oldRow(edgeKey(row),previous.edges,edgeKey)));
  const removed=previous.edges.filter(row=>!oldRow(edgeKey(row),data.edges,edgeKey));
  assert.equal(canvasDelta.dirtyNodes,changed.size);
  assert.equal(canvasDelta.dirtyEdges,dirty.length);
  assert.equal(canvasDelta.removed,reset?0:removed.length);
  if (control||reset) assert.equal(canvasDelta.rebuilt,ids.length);
  state.lastGraph=data;
  state.graphView.index=state.graphView.fullIndex=actual;
}
check(snapshot,base);
assert.equal(canvasDelta.fallbacks,0);
for (const corrupt of [g=>g.nodes.push(g.nodes[0]),g=>g.edges.push(g.edges[0]),
                      g=>g.edges.push({source:'missing',target:'A'})]) {
  const data=make(1);
  corrupt(data);
  check(FundsGraphView.createIndex(data),ref(data));
}
assert.equal(canvasDelta.fallbacks,3);
console.log(control?'Full JS':'Rust','120 full-index comparisons, retained snapshot, scope switches and 3 fallback checks passed');
