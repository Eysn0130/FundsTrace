// Exercise the real app's append ordering. A manual endpoint can move even
// when its immutable transfer row is perfectly unchanged.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const run=code=>vm.runInThisContext(code);
const text=path=>readFileSync(path,'utf8');
const app=text('static/app.js');
const wasm=readFileSync(process.argv[2]);
globalThis.window=globalThis;
globalThis.fetch=async()=>new Response(wasm,{headers:{'Content-Type':'application/wasm'}});
run(text('static/graph-view.js'));
run(app.slice(app.indexOf('function matchesGraphStyle('),app.indexOf('function renderGraph(')));
run(text('research/cloud_canvas/adapter.js'));
const reference=FundsGraphView.createIndex;
globalThis.caseContext=()=>({caseId:1,canvasId:2,generation:3,canvasGeneration:4});
globalThis.isCurrentCase=c=>JSON.stringify(c)===JSON.stringify(caseContext());
globalThis.edgeKey=e=>e.source+'=>'+e.target;
globalThis.graphViewIsFiltered=()=>false;

const node=id=>({id,type:'circle',x:id==='A'?0:200,y:50,size:32,label:id,
  style:{fill:'#abc'},labelCfg:{style:{fontSize:13}}});
const previous=[node('A'),node('B')],link={source:'A',target:'B',controlPoints:[{x:100,y:22}],
  label:'EUR 12.00',labelCfg:{style:{fontSize:13}},type:'quadratic',style:{stroke:'#123'}};
const edge={getModel:()=>link};
const accounts=new Map(previous.map(m=>[m.id,{getModel:()=>m,getEdges:()=>[edge]}]));
const relations=new Map([['A=>B',edge]]);
const seen=[];
const graph={getNodes:()=>[...accounts.values()],getEdges:()=>[edge],data:()=>{},
  updateItem(item,want) {seen.push(item.getModel().id||edgeKey(item.getModel()));Object.assign(item.getModel(),want);}};
const before={nodes:[{account:'A'},{account:'B'}],
  edges:[{source:'A',target:'B',ids:[1,2],funds:{totals:[{currency:'EUR',lower:'0.00',upper:'12.00',amount:null}]}}],
  analysis_revision:'r1',resolution_revision:null,tracked_ids:[1,2],membership_digest:'first'};
const idx=reference(before);
globalThis.state={graph,graphInited:true,lastGraph:before,
  graphView:{index:idx,fullIndex:idx,nodeItems:accounts,edgeItems:relations}};
globalThis.renderGraph=function() {
  const changed={node:new Set(),edge:new Set()};
  const moved={...node('A'),x:30};
  function* edited() {
    assert.deepEqual([...changed.node],['A'],'app must visit nodes before consuming edges');
    assert.deepEqual([...changed.edge],['A=>B'],'the dependent route must be revisited');
    assert.equal(previous[0].x,30);
    yield {...link,controlPoints:[{x:115,y:22}],data:state.lastGraph.edges[0]};
  }
  appendGraphItems(graph,[moved,node('B')],edited(),accounts,relations,changed);
};
await installCanvasDelta('test');
function publish(change) {
  const next=structuredClone(state.lastGraph);
  change(next);
  const index=FundsGraphView.createIndex(next);
  state.lastGraph=next;
  state.graphView.index=state.graphView.fullIndex=index;
  return [canvasDelta.dirtyNodes,canvasDelta.dirtyEdges];
}
assert.deepEqual(publish(data=>{data.membership_digest='new';}),[0,0]);
renderGraph();
assert.deepEqual(seen,['A','A=>B']);
assert.equal(link.controlPoints[0].x,115);
assert.equal(link.data,state.lastGraph.edges[0]);
assert.equal(canvasDelta.patches,1);
const cases=[
  [e=>{e.funds.totals[0].amount='0.00';},1],
  [e=>{delete e.funds.totals[0].amount;},1],
  [e=>{e.funds.totals[0].currency='CNY';},1],
  [e=>{e.funds.totals[0].lower=null;},1],
  [e=>{e.funds.totals[0].upper='9999999999999999.99';},1],
  [e=>{e.ids=[2,1];},1],
  [e=>{e.ids=['9007199254740992','9007199254740993'];},1],
  [e=>{e.ids=['9007199254740992','9007199254740994'];},1],
  [e=>{e.ids.pop();},1],
  [e=>{e.ids={'0':'9007199254740992'};},1],
  [e=>{e.info=JSON.parse('{"__proto__":0,"hasOwnProperty":1}');},1],
  [e=>{e.info=JSON.parse('{"hasOwnProperty":1,"__proto__":0}');},0],
  [e=>{e.info=JSON.parse('{"hasOwnProperty":1,"another":0}');},1],
  [e=>{e.info=JSON.parse('{"hasOwnProperty":1,"another":"0"}');},1],
];
for (const [mutate,want] of cases) {
  assert.deepEqual(publish(d=>mutate(d.edges[0])),[0,want]);
  assert.deepEqual(publish(()=>{}),[0,0]);
}
assert.deepEqual(publish(d=>{d.nodes[1].name='第二个账户';}),[1,1]);
assert.equal(canvasDelta.fallbacks,0);
console.log('lazy route dependency and 30 row comparisons passed');
