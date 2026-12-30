'use strict'
const test=require('node:test')
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm')
const file=name=>fs.readFileSync(path.join(__dirname,'..','..','static',name))
const script=file('file-transfer.js').toString()
const css=file('file-transfer.css').toString()
const width=181,rows=317,area=width*rows
const title='FTB4-'+'1'.repeat(16)+'-'+'2'.repeat(64)+'-01010000.part3'
async function boot(mode='normal',name=title) {
 const fetched=[],imports=[],draws=[],replies=[],self={}
 const mock={async init(binary){
   assert.equal(binary.byteLength,4)
   return {encode(a,b){
     assert.equal(a.length,6144);assert.equal(b.length,6144)
     const read=v=>self.FTPipe.parse(v).map(f=>[f.displayOrder,f.index,f.rankCode])
     draws.push([read(a),read(b)])
     const cells=mode==='view'?new Uint8Array(area+64).subarray(20,20+area):new Uint8Array(area)
     cells[0]=draws.at(-1)[0][0][0]%8
     return {side:181,rows:mode==='invalid'?181:317,cells}
   }}
 }}
 const context=vm.createContext({self,TextEncoder,WebAssembly,Uint8Array,ArrayBuffer,DataView,
   fetch:async (uri,opts)=>{
     assert.match(uri,/^\/static\/[a-z-]+\.wasm$/)
     assert.equal(opts.mode,'same-origin')
     fetched.push(uri)
     const name=path.basename(uri)
     if(name==='ftbands.wasm')return {ok:mode!=='missing-wasm',arrayBuffer:async()=>new ArrayBuffer(4)}
     return {ok:true,arrayBuffer:async()=>Uint8Array.from(file(name)).buffer}
   },
   importScripts:(...names)=>names.forEach(uri=>{
     imports.push(uri)
     if(uri==='/static/fast-tiles.js')throw Error('force the six-packet tier')
     if(uri==='/static/fast-bands.js'){
       if(mode==='missing-js')throw Error('not installed')
       self.FTBands=mock;return
     }
     vm.runInContext(file(path.basename(uri)).toString(),context)
   }),
   postMessage:(m,transfer=[])=>replies.push(structuredClone(m,{transfer}))})
 vm.runInContext(file('transfer-worker.js').toString(),context)
 let seed=49827
 const bytes=Uint8Array.from({length:65574},()=>((seed=Math.imul(seed,1664525)+1013904223)>>>24))
 bytes.set([5,...Buffer.from('s.pdf')])
 await self.onmessage({data:{op:'start',adaptive:true,dataFirst:true,fastGrid:true,tricolor:true,name,
   bytes:bytes.buffer,frameId:new Uint8Array(8)}})
 const plan=replies.shift()
 assert.equal(plan.op,'plan')
 async function draw(order) {
   await self.onmessage({data:{op:'frame',order,index:order%plan.screens,pass:Math.floor(order/plan.screens)}})
   return replies.shift()
 }
 return {fetched,imports,draws,plan,draw}
}
test('a dual screen consumes two successive FTQ1 triplets with no gap or wrap at plan boundaries',async()=>{
 const {draw,plan,draws}=await boot()
 assert.equal(plan.dual,true);assert.equal(plan.rows,317);assert.equal(plan.side,181)
 assert.equal(plan.firstScreens,Math.ceil(plan.wire/1728/6))
 assert.equal(plan.screens,Math.ceil(plan.count/6))
 let first
 for(const order of [0,1,plan.firstScreens-1,plan.firstScreens,plan.screens,5461,10922,32768,0]){
   const image=await draw(order)
   assert.equal(image.op,'grid');assert.equal(image.order,order)
   assert(image.fastGrid&&image.dual&&image.side===181&&image.rows===317&&image.cells.length===area)
   const pair=draws.at(-1)
   for(let i=0;i<2;i++){
     const index=order*2+i
     assert.deepEqual(Array.from(pair[i],a=>Array.from(a)),[0,1,2].map(j=>[index,(index*3+j)%32768,true]))
   }
   if(!order){
     if(first)assert.deepEqual(image.cells,first)
     first=image.cells
   }
 }
})
test('a borrowed matrix never transfers the surrounding WASM memory',async()=>{
 const {plan,draw}=await boot('view')
 assert.equal(plan.dual,true)
 const f=await draw(0)
 assert.equal(f.cells.byteOffset,0)
 assert.equal(f.cells.buffer.byteLength,area)
})
test('missing optional band resources or invalid first raster retain the ordinary FTGrid plan',async()=>{
 for(const mode of ['missing-js','missing-wasm','invalid']){
   const {plan,draw}=await boot(mode)
   assert(plan.fastGrid&&plan.rankCode&&!plan.dual)
   assert.equal(plan.screens,Math.ceil(plan.count/3))
   assert.equal((await draw(0)).cells.length,173*173)
 }
 const single=await boot('ordinary','s.pdf')
 assert(single.plan.fastGrid&&!single.plan.dual&&!single.plan.rankCode)
 assert(!single.fetched.includes('/static/ftbands.wasm'))
 assert(!single.imports.includes('/static/fast-bands.js'))
})
function section(a,b){
 const begin=script.indexOf(a),end=script.indexOf(b,begin+1)
 assert.ok(begin>=0&&end>begin)
 return script.slice(begin,end)
}
const controller=new vm.Script([
 "'use strict';",section('const live = job =>',';')+';',
 section('  function stopFrames(job)','  function release(job)'),
 section('  const palette =','  function showCode(job)'),
 section('  function attachWorker(job,','  function checkExpiry(job)'),
 section('  async function prepareNext(job)','  function showPart(job)'),
 'this.attach=worker=>attachWorker(task,worker);this.stage=()=>prepareNext(task);this.swap=()=>showPrepared(task,task.nextPart);this.stop=()=>stopFrames(task)'
].join('\n'))
function renderer() {
 const job={part:1,parts:3,queue:new Map(),cursor:0,requested:0,deadline:0,lastTick:0}
 const attrs={},props={},raf=new Map(),workers=[],painted=[]
 let key=0,now=1,resize
 const elScreen={setAttribute(k,v){attrs[k]=v},style:{setProperty(k,v){props[k]=v}}}
 const canvas={getContext(){return {
   createImageData(w,h){return {data:new Uint8ClampedArray(w*h*4),width:w,height:h}},
   putImageData(frame){
     assert.equal(frame.width,canvas.width);assert.equal(frame.height,canvas.height)
     painted.push({n:job.cursor,t:now,part:job.part,width:frame.width,height:frame.height,
       last:[...frame.data.slice(-4)]})
   }
 }}}
 const plan={op:'plan',adaptive:true,rankCode:true,fastGrid:true,dual:true,side:181,rows:317,screens:7}
 class Worker{
  constructor(){this.sent=[];workers.push(this)}
  terminate(){this.closed=true}
  send(data){this.onmessage({data})}
  postMessage(m){
    if(m.op==='start')return this.send(plan)
    this.sent.push(m.order)
    const cells=new Uint8Array(area)
    cells[area-1]=7
    this.send({op:'grid',fastGrid:true,dual:true,side:181,rows:317,cells,order:m.order})
  }
 }
 const window={devicePixelRatio:2,addEventListener:(key,fn)=>{if(key==='resize')resize=fn}}
 const sim={window,task:job,document:{hidden:false},page:{hidden:false},visible:true,performance:{now:()=>now},
  el:key=>key==='Code'?canvas:elScreen,Worker,showCode(){},record(){},partPayload:async()=>({op:'start',bytes:new ArrayBuffer(1)}),
  opticalPayload:p=>p,requestAnimationFrame:f=>{raf.set(++key,f);return key},cancelAnimationFrame:id=>raf.delete(id),
  clearTimeout(){},setTimeout(){return ++key},queueMicrotask,fail:()=>assert.fail('unexpected failure')}
 controller.runInNewContext(sim)
 const current=new Worker()
 sim.attach(current);current.send(plan)
 function advance(frames) {
  for(let i=0;i<frames;i++){
    now+=1000/60
    const queue=[...raf.values()];raf.clear()
    for(const callback of queue)callback(now)
  }
 }
 return {job,attrs,props,painted,advance,workers,stage:sim.stage,swap:sim.swap,stop:sim.stop,zoom:r=>{window.devicePixelRatio=r;resize()}}
}
test('181 by 317 raster stays portrait and paints 20 times per second at 60 Hz without changing parts',async()=>{
 const r=renderer()
 r.advance(60);assert.equal(r.painted.length,20)
 assert.equal(r.attrs['data-grid'],'181')
 assert.equal(r.props['--send-step'],'90.5px')
 r.zoom(1.25);assert.equal(r.props['--send-step'],'144.8px')
 assert.equal(r.job.part,1);assert.equal(r.job.queue.size,4)
 for(const [i,grid]of r.painted.entries()){
   assert.equal(grid.n,i);assert.equal(grid.width,724);assert.equal(grid.height,1268)
   assert.deepEqual(grid.last,[0,9].includes(i%16)?[255,255,255,255]:[236,234,243,255])
   if(i)assert(Math.abs(grid.t-r.painted[i-1].t-50)<.01)
 }
 await r.stage()
 assert.equal(r.job.nextPart.ready,true)
 assert.deepEqual(r.workers[1].sent,[0,1,2,3])
 assert.equal(r.job.part,1);assert.equal(r.painted.length,20)
 r.swap()
 assert(r.workers[0].closed);assert(r.job.dual)
 assert.equal(r.job.part,2);assert.equal(r.painted.at(-1).n,0)
 r.advance(60)
 assert.equal(r.painted.length,41)
 assert.deepEqual(r.workers[1].sent,Array.from({length:25},(_,i)=>i))
 r.stop()
 assert.match(css,/data-grid="181"\] #sendCode \{aspect-ratio:181 \/ 317/)
 assert.match(css,/100cqh - var\(--band-reserve\).*181 \/ 317/)
 assert.match(css,/round\(down,max\(var\(--send-step\)/)
 assert.doesNotMatch(file('index.html').toString().split('id="transferPage"')[1].split('<\/section>')[0],/<select|档位|sendOptics/)
})
