import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const {instance:{exports:wasm}}=await WebAssembly.instantiate(readFileSync(process.argv[2]));
let seed=2137;
function random(bound) {
  seed=(Math.imul(1664525,seed)+1013904223)>>>0;
  return seed%bound;
}
const rect=(x,y,w,h)=>[x,y,x+w,y+h];
const overlaps=([l,t,r,b],[x,y,u,v])=>l<u && r>x && t<v && b>y;
const viewport=[-3000,-3000,14000,12000];
const inside=([l,t,r,b])=>l>=viewport[0]&&t>=viewport[1]&&r<=viewport[2]&&b<=viewport[3];
// Independent exhaustive collision search, no spatial hash.
for (let round=0;round<100;round++) {
  const fixed=Array.from({length:15},()=>rect(random(13000)-2000,random(13000)-2000,400,400));
  const movable=Array.from({length:96},()=>{
    const w=100+random(2800),h=100+random(500),x=random(13000)-2000,y=random(13000)-2000;
    return [0,-1,1,-2,2,-3,3].map(d=>rect(x+d*540,y+d*275,w,h));
  });
  const live=movable.map(group=>group[0]);
  const choices=movable.map((group,i)=>{
    const blocked=box=>fixed.some(b=>overlaps(box,b))||live.some((b,j)=>i!==j&&overlaps(box,b));
    if (!blocked(group[0])) return 0;
    const next=group.findIndex(box=>inside(box)&&!blocked(box));
    if (next<0) return 0;
    live[i]=group[next];
    return next;
  });
  const words=[...viewport,fixed.length,movable.length,7,...fixed.flat(),...movable.flat(2)];
  const ptr=wasm.reserve(words.length);
  new Int32Array(wasm.memory.buffer,ptr,words.length).set(words);
  const out=wasm.place();
  assert.ok(out);
  assert.deepEqual([...new Uint32Array(wasm.memory.buffer,out,choices.length)],choices);
}

globalThis.window=globalThis;
vm.runInThisContext(readFileSync('static/graph-viewport.js','utf8'));
const nodes=Array.from({length:220},(_,i)=>({id:'A'+i,x:random(5000),y:random(5000),size:32}));
const edges=nodes.slice(1).map((v,i)=>({source:nodes[i].id,target:v.id,
  controlPoints:[{x:random(5000),y:random(5000)}],lx:random(5000),ly:random(5000),bw:162,bh:38}));
const lookup=new Map(nodes.map(n=>[n.id,n]));
const index=FundsGraphViewport.build({nodes,edges});
for (let i=0;i<120;i++) {
  const id=random(nodes.length), n=nodes[id];
  n.x=random(7000)-1000;
  n.y=random(7000)-1000;
  const changed=edges.filter(e=>e.source===n.id||e.target===n.id);
  index.patch([n],changed,key=>lookup.get(key));
  const ref=FundsGraphViewport.build({nodes,edges});
  const x=random(5000),y=random(5000);
  for (const span of [768,320,50]) {
    const box={minX:x-span,minY:y-span,maxX:x+span,maxY:y+span};
    const a=index.query(box),b=ref.query(box);
    assert.deepEqual(a.nodeIds,b.nodeIds);
    assert.deepEqual(a.edgeKeys,b.edgeKeys);
    for (const node of nodes) if (Math.abs(node.x-x)<=span && Math.abs(node.y-y)<=span)
      assert(a.nodeIds.has(node.id));
    for (const e of edges) if (Math.abs(e.lx-x)<=span+81 && Math.abs(e.ly-y)<=span+19)
      assert(a.edgeKeys.has(e.source+'=>'+e.target));
  }
}
const cross=FundsGraphViewport.build({nodes:[{id:'left',x:-2000,y:0},{id:'right',x:2000,y:0}],
  edges:[{source:'left',target:'right'}]}).query({minX:-1,minY:-1,maxX:1,maxY:1});
assert.equal(cross.nodeIds.size,0);
assert.deepEqual([...cross.edgeKeys],['left=>right']);
console.log('9,600 label decisions, 360 patched viewport queries and endpoint-free crossing passed');
