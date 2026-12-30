'use strict'
const test=require('node:test')
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm')
const binary=name=>fs.readFileSync(path.join(__dirname,'..','..','static',name))
const code=binary('file-transfer.js').toString()
function section(a,b){
 const i=code.indexOf(a),j=code.indexOf(b,i+1)
 assert(i>=0&&j>i)
 return code.slice(i,j)
}
// Run the shipped queue, timing and worker handlers. Only the compositor,
// clock and worker transport are synthetic. Never open a real window or file.
const controller=new vm.Script([
 "'use strict';",section('const live = job =>',';')+';',
 section('  function stopFrames(job)','  function discardNext(job)'),
 section('  function requestFrame(job,','  function showCode(job)'),
 section('  function attachWorker(job,','  function checkExpiry(job)'),
 section("  document.addEventListener('visibilitychange'","  for (const event of ['online'"),
 'this.attach=worker=>attachWorker(task,worker);this.stop=()=>stopFrames(task);'
].join('\n'))
function scenario(options={}){
 let now=0,key=0,visibility
 const job={part:1,parts:10,queue:new Map(),cursor:0,requested:0,deadline:0,lastTick:0,...options}
 const paints=[],requests=[],errors=[],raf=new Map(),timers=new Map(),tasks=[]
 const doc={hidden:false,addEventListener:(k,f)=>{visibility=f}}
 const sim={
  task:job,document:doc,page:{hidden:false},visible:true,performance:{now:()=>now},
  queueMicrotask:f=>tasks.push(f),setTimeout:(fn,ms)=>{timers.set(++key,{fn,at:now+ms});return key},
  clearTimeout:id=>timers.delete(id),requestAnimationFrame:fn=>{raf.set(++key,fn);return key},
  cancelAnimationFrame:id=>raf.delete(id),record(){},showCode(){},
  draw:(o,image)=>{assert(!doc.hidden);assert(!sim.page.hidden);if(o.broken)throw Error();o.rendered=true;paints.push(image.order)},
  fail:(o,m)=>{errors.push(m);sim.stop()}
 }
 controller.runInNewContext(sim)
 const worker={terminate(){this.closed=true},postMessage:m=>requests.push(m)}
 sim.attach(worker)
 const post=data=>worker.onmessage({data})
 function advance(ms,render=true){
  const end=now+ms
  while(now<end){
   now=Math.min(end,now+10)
   for(const [id,x] of [...timers])if(x.at<=now){timers.delete(id);x.fn()}
   if(render)for(const [id,fn] of [...raf]){raf.delete(id);fn(now)}
   while(tasks.length)tasks.shift()()
  }
 }
 return {job,worker,requests,paints,errors,raf,timers,advance,page:sim.page,post,
   plan:(screens=7)=>post({op:'plan',screens,adaptive:true}),
   frame:(order,valid=true)=>post({op:'grid',order,fastGrid:true,side:173,cells:new Uint8Array(valid?173*173:0)}),
   hide:value=>{doc.hidden=value;visibility()},stop:sim.stop}
}
test('same-order retry never skips a grid or a part, ignores late/duplicate/bad replies',()=>{
 const s=scenario()
 s.plan();s.frame(0);s.frame(2);s.frame(3);s.frame(2);s.frame(17);s.frame(1,false)
 s.advance(800);assert.deepEqual(s.paints,[0])
 assert.deepEqual(s.requests.map(v=>v.order),[0,1,2,3,4,1])
 assert.deepEqual(s.requests[5],s.requests[1])
 s.frame(1);s.advance(200);s.frame(0);s.frame(1)
 assert.deepEqual(s.paints,[0,1,2,3]);assert.equal(s.job.queue.size,0)
 assert.equal(s.job.part,1);assert.equal(s.errors.length,0)
})
test('lost RAF is recovered once; a stale callback cannot take ownership',()=>{
 const s=scenario()
 s.plan();s.frame(0);s.frame(1)
 const stale=[...s.raf.values()][0]
 s.advance(550,false)
 assert.deepEqual(s.paints,[0]);stale(600);assert.equal(s.raf.size,1)
 s.advance(90);assert.deepEqual(s.paints,[0,1]);s.stop()
 s.advance(5000);assert.equal(s.timers.size,0);assert.equal(s.raf.size,0)
})
test('hidden time never consumes playback retries, plan timeout or paints',()=>{
 const s=scenario()
 s.hide(true);s.advance(20000);s.plan();s.frame(0);s.advance(20000)
 assert.deepEqual(s.paints,[]);assert.equal(s.requests.length,4);assert.equal(s.errors.length,0)
 s.hide(false);s.advance(100);assert.deepEqual(s.paints,[0])
 s.hide(true);s.advance(20000);assert.equal(s.requests.length,5)
 s.frame(1);s.hide(false);s.advance(20);assert.deepEqual(s.paints,[0,1])
})
test('permanent plan failure and permanent missing order both terminate safely',()=>{
 const a=scenario();a.advance(16000);assert.equal(a.errors.length,1);assert(a.worker.closed)
 const b=scenario();b.plan();b.frame(0);b.frame(2);b.advance(3000)
 assert.deepEqual(b.paints,[0]);assert.equal(b.errors.length,1);assert(b.worker.closed)
 assert.equal(b.requests.filter(x=>x.order===1).length,4)
 assert.equal(b.job.part,1);assert.equal(b.raf.size,0);assert.equal(b.timers.size,0)
})
test('single-frame and non-optical jobs never gain automatic playback',()=>{
 const a=scenario();a.plan(1);a.frame(0);a.advance(3000)
 assert.deepEqual(a.paints,[0]);assert.equal(a.timers.size,0)
 for(const flag of ['online','computer']){
   const s=scenario({[flag]:true});s.advance(3000);assert.equal(s.requests.length,0);assert.equal(s.job.guard,undefined)
 }
})
test('actual fast worker regenerates frame zero after a transfer detaches its buffer',async()=>{
 const replies=[],self={}
 const context=vm.createContext({self,TextEncoder,WebAssembly,Uint8Array,ArrayBuffer,DataView,
   fetch:async uri=>({ok:true,arrayBuffer:async()=>Uint8Array.from(binary(path.basename(uri))).buffer}),
   importScripts:(...names)=>names.forEach(uri=>vm.runInContext(binary(path.basename(uri)).toString(),context)),
   postMessage:(m,transfer=[])=>replies.push(structuredClone(m,{transfer}))})
 vm.runInContext(binary('transfer-worker.js').toString(),context)
 let seed=1666
 const buf=Uint8Array.from({length:66000},()=>((seed=Math.imul(seed,1664525)+1013904223)>>>24))
 await self.onmessage({data:{op:'start',adaptive:true,dataFirst:true,fastGrid:true,tricolor:true,
    name:'test.csv',bytes:buf.buffer,frameId:new Uint8Array(8)}})
 assert(replies[0].fastGrid)
 for(const order of [0,1,0])await self.onmessage({data:{op:'frame',order,index:order,pass:0}})
 assert.equal(replies[3].cells.length,173*173)
 assert.deepEqual(replies[1].cells,replies[3].cells)
})

test('a temporary panel hide without visibilitychange does not retire the guard',()=>{
 const s=scenario()
 s.plan();s.frame(0);s.page.hidden=true;s.advance(5000)
 assert.deepEqual(s.paints,[]);assert.equal(s.requests.length,4);assert.equal(s.errors.length,0)
 s.page.hidden=false;s.advance(600);assert.deepEqual(s.paints,[0]);s.stop()
})
test('canvas failure closes the job without exposing the underlying error or advancing a part',()=>{
 const s=scenario({broken:true})
 s.plan();s.frame(0);s.advance(5000)
 assert.equal(s.worker.closed,true);assert.equal(s.errors.length,1)
 assert.deepEqual(s.paints,[]);assert.equal(s.job.part,1)
})
test('shipping ink table decodes bright, grey, red/blue suppressed and green-only images without changing slot data',async()=>{
 const grid=await require('../../static/fast-grid.js').init(binary('ftgrid.wasm'))
 const palette=JSON.parse(code.match(/const gridInk=(.*?);/)[1])
 const fallback=JSON.parse(code.match(/const palette = (.*?);/)[1])
 assert.deepEqual(fallback,Array.from({length:8},(_,i)=>[i&4?255:0,i&2?255:0,i&1?255:0]))
 assert.match(code,/useGridInk\(job\.rapid, image\) \? gridInk : palette/)
 assert.equal(palette.length,8)
 const px=new Uint8Array(519*519*4).fill(255)
 for(const seed of [1,2345,6751,12354]){
   let n=seed
   const data=Uint8Array.from({length:6144},()=>((n=Math.imul(n,1664525)+1013904223)>>>24))
   const q=grid.encode(data)
   for(const mode of ['rgb','grey','grey709','desat','only-green']){
     grid.reset()
     const colors=palette.map(([r,g,b],i)=>{
       const Y=mode==='grey709'?Math.round(.2126*r+.7152*g+.0722*b):Math.round(.30*r+.58*g+.12*b)
       if(mode==='rgb')return [r,g,b]
       if(mode==='only-green')return Array(3).fill(i&2?251:5)
       if(mode==='desat')return [r,g,b].map(x=>Math.round(Y+(x-Y)*.07))
       return [Y,Y,Y]
     })
     for(let y=0;y<519;y++)for(let x=0;x<519;x++){
        const v=colors[q.cells[Math.floor(y/3)*173+Math.floor(x/3)]],k=(y*519+x)*4
        px[k]=v[0];px[k+1]=v[1];px[k+2]=v[2]
     }
     const hit=grid.decode(px,519,519)
     assert.equal(hit?.validMask,mode==='only-green'?1:7,mode)
     for(let j=0;j<3;j++){
       const a=hit.bytes.subarray(2048*j,2048*(j+1))
       if(hit.validMask&(1<<j))assert.deepEqual(a,data.subarray(2048*j,2048*(j+1)))
       else assert(a.every(v=>!v))
     }
   }
 }
})

test('the rank sender reserves two long original RGB slots per 16, other transfers use RGB throughout',()=>{
 const ink=vm.runInNewContext('('+section('function useGridInk(', '  // Quantise')+')')
 for(let order=0;order<129;order++){
   assert.equal(ink(true,{fastGrid:true,order}),![0,9].includes(order%16))
   assert.equal(ink(false,{fastGrid:true,order}),false)
   assert.equal(ink(true,{fastGrid:false,order}),false)
 }
})

test('a compact plan rejects the other square format, preserving its original queue order',()=>{
 for(const fast of [true,false]){
   const s=scenario({layout:1})
   s.post({op:'plan',screens:20,...(fast?{fastGrid:true,rankCode:true,side:173}:{})})
   const emit=(side,flag,v=0)=>s.post({op:'grid',order:0,side,fastGrid:flag,cells:new Uint8Array(side*side).fill(v)})
   emit(fast?73:173,!fast)
   emit(fast?173:73,!fast)
   emit(fast?173:73,fast,8)
   s.advance(760)
   assert.deepEqual(s.paints,[])
   assert.equal(s.requests.at(-1).order,0)
   emit(fast?173:73,fast)
   s.advance(65)
   assert.deepEqual(s.paints,[0])
   assert.equal(s.job.part,1)
   assert.deepEqual(s.errors,[])
   s.stop()
 }
})
