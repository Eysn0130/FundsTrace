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
// Independently clip each segment in parametric coordinates. The Rust
// implementation uses integer separating axes rather than this algorithm.
function touches([l,t,r,b],[owner,x,y,u,v,pad]) {
  let t0=0,t1=1;
  for (const [p,q,min,max] of [[x,u,l-pad,r+pad],[y,v,t-pad,b+pad]]) {
    if (p===q) {
      if (p<min || p>max) return false;
      continue;
    }
    const a=(min-p)/(q-p), z=(max-p)/(q-p);
    t0=Math.max(t0,Math.min(a,z));
    t1=Math.min(t1,Math.max(a,z));
  }
  return t0<=t1;
}
// Independent exhaustive collision search, no spatial hash.
let savedSeed;
const fine=wasm.placement_choices?.()>=32;
const detailed=wasm.placement_choices?.()>=64;
const passes=wasm.placement_passes?.() ?? 1;
for (let round=0;round<(detailed?260:fine?240:200);round++) {
  if (round===200) savedSeed=seed;
  const fixed=Array.from({length:15},()=>rect(random(13000)-2000,random(13000)-2000,400,400));
  const movable=Array.from({length:96},()=>{
    const w=100+random(2800),h=100+random(500),x=random(13000)-2000,y=random(13000)-2000;
    if (round>=200) return Array.from({length:round>=240?64:32},(_,j)=>{
      const d=j%2===0?j/2:-(j+1)/2;
      return rect(x+d*125,y+d*65,w,h);
    });
    return [0,-1,1,-2,2,-3,3].map(d=>rect(x+d*540,y+d*275,w,h));
  });
  const routes=Array.from({length:round>=100?50:0},()=>[
    random(2)?random(movable.length):-1,random(12000)-1000,random(12000)-1000,
    random(12000)-1000,random(12000)-1000,1+random(60)]);
  const live=movable.map(group=>group[0]);
  const choices=movable.map(()=>0);
  for (let pass=0;pass<passes;pass++) movable.forEach((group,i)=>{
    const blocked=box=>fixed.some(b=>overlaps(box,b))||live.some((b,j)=>i!==j&&overlaps(box,b));
    const hits=box=>new Set(routes.filter(s=>s[0]!==i&&touches(box,s)).map(s=>s[0]));
    const before=hits(live[i]);
    const valid=group.map((box,index)=>({box,index,ink:hits(box)}))
      .filter(v=>v.index!==0 && inside(v.box) && !blocked(v.box) && [...v.ink].every(key=>before.has(key)))
      .sort((a,b)=>a.ink.size-b.ink.size || a.index-b.index);
    const next=valid.length && (blocked(live[i]) || valid[0].ink.size<before.size)?valid[0].index:choices[i];
    live[i]=group[next];
    choices[i]=next;
  });
  const words=[...viewport,fixed.length,movable.length,movable[0].length,...fixed.flat(),...movable.flat(2),...routes.flat()];
  const ptr=wasm.reserve(words.length);
  new Int32Array(wasm.memory.buffer,ptr,words.length).set(words);
  const out=wasm.place();
  assert.ok(out);
  assert.deepEqual([...new Uint32Array(wasm.memory.buffer,out,choices.length)],choices);
}

if (fine) seed=savedSeed;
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
console.log((detailed?'24,960':fine?'23,040':'19,200')+' label decisions including stroke clearance, 360 patched viewport queries and endpoint-free crossing passed');
