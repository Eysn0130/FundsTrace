'use strict'
const test=require('node:test')
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm')
const file=name=>fs.readFileSync(path.join(__dirname,'..','..','static',name))
const title='FTB4-'+'d'.repeat(16)+'-'+'e'.repeat(64)+'-01010000.part3'
const width=188,rows=353,area=width*rows
const core=[[0,0,0],[0,60,250],[0,182,0],[0,242,250],[228,5,0],[228,65,250],[228,187,0],[228,247,250]]
const inks=[[0,0,0],[0,53,248],[0,156,0],[0,209,248],[225,24,0],[225,77,248],[225,180,0],[225,233,248]]
async function boot(mode='',name=title,layout) {
 const imports=[],replies=[],draws=[],self={close(){this.ended=true}}
 const mock={async init(binary){
   assert.equal(binary.byteLength,4)
   if(mode==='init')throw Error('missing capability')
   return {encode(...bands){
     assert.equal(bands.length,3)
     const ids=bands.map(v=>{
       assert.equal(v.length,6144)
       return Array.from(self.FTPipe.parse(v),x=>[x.displayOrder,x.index,x.rankCode])
     })
     draws.push(ids)
     if(mode==='late'&&draws.length>1)throw Error('fault after publication')
     const cells=new Uint8Array(area+64).subarray(23,23+area)
     cells[0]=ids[0][0][0]&7
     cells[1]=mode==='colour'?8:7
     return {side:width,rows:mode==='shape'?rows-1:rows,cells}
   }}
 }}
 const context=vm.createContext({self,TextEncoder,WebAssembly,Uint8Array,ArrayBuffer,DataView,
   fetch:async(uri,opts)=>{
     assert.match(uri,/^\/static\/[a-z-]+\.wasm$/)
     assert.equal(opts.mode,'same-origin')
     const n=path.basename(uri)
     if(n==='fttiles.wasm' && mode!=='real')return {ok:mode!=='missing-wasm',arrayBuffer:async()=>new ArrayBuffer(4)}
     return {ok:true,arrayBuffer:async()=>Uint8Array.from(file(n)).buffer}
   },
   importScripts:(...names)=>names.forEach(uri=>{
     imports.push(uri)
     if(uri==='/static/fast-tiles.js' && mode!=='real'){
       if(mode==='missing-js'||mode==='single')throw Error('tiles missing')
       self.FTTiles=mock
       return
     }
     if(uri==='/static/fast-bands.js' && mode==='single')throw Error('bands missing')
     vm.runInContext(file(path.basename(uri)).toString(),context)
   }),
   postMessage:(m,transfer=[])=>replies.push(structuredClone(m,{transfer}))})
 vm.runInContext(file('transfer-worker.js').toString(),context)
 let seed=833
 const bytes=Uint8Array.from({length:65574},()=>((seed=Math.imul(seed,1664525)+1013904223)>>>24))
 bytes.set([5,...Buffer.from('x.pdf')])
 await self.onmessage({data:{op:'start',adaptive:true,dataFirst:true,fastGrid:true,tricolor:true,
   name,bytes:bytes.buffer,frameId:new Uint8Array(8),layout}})
 const plan=replies.shift()
 assert.equal(plan?.op,'plan')
 async function draw(order){
   await self.onmessage({data:{op:'frame',order,index:order%plan.screens,pass:Math.floor(order/plan.screens)}})
   return replies.shift()
 }
 return {plan,draw,draws,imports,self}
}
test('manual FTGrid1 uses one square, three checked packets and the same numbering after replay', async () => {
 const t=await boot('real',title,1)
 assert(t.plan.fastGrid && t.plan.rankCode && !t.plan.tiles && !t.plan.dual)
 assert.equal(t.plan.side,173)
 assert.equal(t.plan.firstScreens,Math.ceil(t.plan.wire/1728/3))
 assert(!t.imports.some(u=>u.includes('fast-tiles')||u.includes('fast-bands')))
 const reader=await t.self.FTGrid.init(file('ftgrid.wasm'))
 const scale=3,edge=173*scale
 const rgba=new Uint8Array(edge*edge*4)
 const expected=Buffer.alloc(65574)
 let seed=833
 for(let k=0;k<expected.length;k++)expected[k]=(seed=Math.imul(seed,1664525)+1013904223)>>>24
 expected.set([5,...Buffer.from('x.pdf')])
 assert.equal(t.plan.codec,'raw')
 let first=null
 for(const order of [0,1,t.plan.firstScreens-1,t.plan.firstScreens,t.plan.screens,10922,10923,32768,0]){
   const image=await t.draw(order)
   assert.equal(image.order,order)
   assert.equal(image.side,173)
   assert.equal(image.cells.length,173*173)
   assert(!image.tiles&&!image.dual)
   if(!order){if(first)assert.deepEqual(image.cells,first);first=image.cells}
   for(let y=0;y<edge;y++)for(let x=0;x<edge;x++){
     const colour=image.cells[Math.floor(y/scale)*173+Math.floor(x/scale)]
     const p=(y*edge+x)*4
     rgba[p]=colour&4?255:0
     rgba[p+1]=colour&2?255:0
     rgba[p+2]=colour&1?255:0
     rgba[p+3]=255
   }
   reader.reset()
   const hit=reader.decode(rgba,edge,edge)
   assert.equal(hit?.validMask,7)
   const packets=t.self.FTPipe.parse(hit.bytes)
   assert.equal(packets.length,3)
   for(const [j,p] of packets.entries()){
     assert(p.rankCode && p.rankFormat===undefined)
     assert.equal(p.index,(order*3+j)%32768)
     assert.equal(p.displayOrder,order)
     const start=p.index*1728
     if(start<expected.length){
       const src=expected.subarray(start,start+1728)
       assert(Buffer.from(p.data).subarray(0,src.length).equals(src))
       assert(p.data.subarray(src.length).every(v=>v===0))
     }
   }
   const damaged=hit.bytes.slice()
   damaged[1024]^=1
   assert.equal(t.self.FTPipe.parse(damaged).length,2)
 }
})

test('tiles carry three successive triplets across systematic, repair and wrap boundaries',async()=>{
 const t=await boot()
 assert(t.plan.tiles&&!t.plan.dual&&t.plan.rankCode)
 assert.equal(t.plan.firstScreens,Math.ceil(t.plan.wire/1728/9))
 assert.equal(t.plan.screens,Math.ceil(t.plan.count/9))
 assert(!t.imports.includes('/static/fast-bands.js'))
 let first
 for(const n of [0,1,t.plan.firstScreens-1,t.plan.firstScreens,t.plan.screens,3640,3641,10922,10923,32768,0]){
   const f=await t.draw(n)
   assert(f.tiles&&!f.dual&&f.fastGrid&&f.order===n&&f.side===width&&f.rows===rows)
   assert.equal(f.cells.buffer.byteLength,area)
   assert.equal(f.cells.byteOffset,0)
   for(let i=0;i<3;i++){
     const group=n*3+i
     assert.deepEqual(t.draws.at(-1)[i],[0,1,2].map(j=>[group,(group*3+j)%32768,true]))
   }
   if(!n){if(first)assert.deepEqual(f.cells,first);first=f.cells}
 }
})
test('only preflight can select tiles, bands or a single grid',async()=>{
 for(const mode of ['missing-js','missing-wasm','init','shape','colour','single']){
   const t=await boot(mode),f=await t.draw(0)
   assert(!t.plan.tiles&&!f.tiles)
   assert(t.imports.indexOf('/static/fast-tiles.js')<t.imports.indexOf('/static/fast-bands.js'))
   assert.equal(f.side,mode==='single'?173:181)
   assert.equal(!!f.dual,mode!=='single')
 }
 const ordinary=await boot('','simple.pdf')
 assert(!ordinary.plan.tiles&&!ordinary.plan.dual)
 assert(!ordinary.imports.includes('/static/fast-tiles.js'))
 const t=await boot('late')
 assert(t.plan.tiles&&(await t.draw(0)).tiles)
 assert.equal((await t.draw(1)).op,'error')
 assert(t.self.ended&&!t.imports.includes('/static/fast-bands.js'))
})
const code=file('file-transfer.js').toString()
function section(a,b){
 const i=code.indexOf(a),j=code.indexOf(b,i+1)
 assert(i>=0&&j>i)
 return code.slice(i,j)
}
const controller=new vm.Script([
 "'use strict';",section('const live = job =>',';')+';',
 section('  function stopFrames(job)','  function release(job)'),
 section('  const palette =','  function showCode(job)'),
 section('  function attachWorker(job,','  function checkExpiry(job)'),
 section('  async function prepareNext(job)','  function showPart(job)'),
 'this.attach=worker=>attachWorker(task,worker);this.stage=()=>prepareNext(task);this.swap=()=>showPrepared(task,task.nextPart);this.valid=validPlan;this.fits=matchesGrid;this.stop=()=>stopFrames(task)'
].join('\n'))
function renderer(){
 const job={part:1,parts:3,queue:new Map(),cursor:0,requested:0,deadline:0,lastTick:0}
 const attrs={},props={},raf=new Map(),workers=[],painted=[]
 let key=0,now=1,resize,observe
 const screen={clientWidth:800,setAttribute(k,v){attrs[k]=v},style:{setProperty(k,v){props[k]=v}}}
 const page={hidden:false,clientHeight:900}
 const canvas={getContext(){return {
   createImageData(w,h){return {data:new Uint8ClampedArray(w*h*4),width:w,height:h}},
   putImageData(frame){
     assert.equal(frame.width,canvas.width);assert.equal(frame.height,canvas.height)
     painted.push({n:job.cursor,t:now,part:job.part,width:frame.width,height:frame.height,first:[...frame.data.slice(0,4)]})
   }
 }}}
 const el=k=>k==='Code'?canvas:k==='Batch'?{offsetHeight:24}:k==='End'?{parentElement:{offsetHeight:38}}:screen
 const plan={op:'plan',adaptive:true,rankCode:true,fastGrid:true,tiles:true,side:width,rows,screens:7}
 class Worker{
  constructor(){this.sent=[];workers.push(this)}
  terminate(){this.closed=true}
  send(data){this.onmessage({data})}
  postMessage(m){
    if(m.op==='start')return this.send(plan)
    this.sent.push(m.order)
    const cells=new Uint8Array(area);cells[0]=m.order%8
    this.send({op:'grid',fastGrid:true,tiles:true,side:width,rows,cells,order:m.order})
  }
 }
 const window={devicePixelRatio:2,addEventListener:(key,fn)=>{if(key==='resize')resize=fn}}
 const sim={window,task:job,document:{hidden:false},page,visible:true,performance:{now:()=>now},
  el,Worker,ResizeObserver:class{constructor(fn){observe=fn}observe(){}},
  showCode(){},record(){},partPayload:async()=>({op:'start',bytes:new ArrayBuffer(1)}),
  opticalPayload:p=>p,requestAnimationFrame:f=>{raf.set(++key,f);return key},cancelAnimationFrame:id=>raf.delete(id),
  clearTimeout(){},setTimeout(){return ++key},queueMicrotask,fail:()=>assert.fail('unexpected failure')}
 controller.runInNewContext(sim)
 const current=new Worker()
 sim.attach(current);current.send(plan)
 function advance(frames,rate=60) {
  for(let i=0;i<frames;i++){
    now+=1000/rate
    const queue=[...raf.values()];raf.clear()
    for(const callback of queue)callback(now)
  }
 }
 function fit(w,h,dpr){
   screen.clientWidth=w;page.clientHeight=h;window.devicePixelRatio=dpr;resize();observe()
   const pitch=Math.floor(Math.min((w-14)/width,(h-124)/rows)*dpr)
   assert.equal(job.tileScale,pitch)
   assert(Math.abs((parseFloat(props['--tile-width'])-14)*dpr-width*pitch)<1e-6)
   assert(Math.abs(parseFloat(props['--tile-height'])*dpr-rows*pitch)<1e-6)
 }
 return {sim,plan,job,attrs,props,painted,advance,workers,fit}
}
test('one calibrated 188 × 353 matrix per exposure at 20 Hz, no automatic part change',async()=>{
 const r=renderer()
 r.advance(60)
 assert.equal(r.painted.length,20)
 assert.equal(r.attrs['data-grid'],'188')
 assert.equal(r.job.part,1)
 for(const [i,f]of r.painted.entries()){
   assert.equal(f.n,i)
   assert.equal(f.width,188*4);assert.equal(f.height,353*4)
   assert.deepEqual(f.first,[...inks[i%8],255])
   if(i)assert(Math.abs(f.t-r.painted[i-1].t-50)<.01)
 }
 await r.sim.stage()
 assert.equal(r.job.nextPart.ready,true);assert.equal(r.job.nextPart.tiles,true)
 assert.deepEqual(r.workers[1].sent,[0,1,2,3]);assert.equal(r.job.part,1)
 r.sim.swap()
 assert(r.workers[0].closed&&r.job.tiles&&!r.job.dual)
 assert.equal(r.job.part,2);assert.equal(r.painted.at(-1).n,0)
 r.advance(120,120);assert.equal(r.painted.length,41)
 for(const [w,h,d]of [[840,800,1],[580,750,1.25],[500,900,1.5],[410,1040,2],[900,1490,2]]){
   r.fit(w,h,d);r.advance(4)
   const last=r.painted.at(-1)
   assert.equal(last.width*353,last.height*188)
 }
 assert(!r.sim.valid({...r.plan,dual:true}))
 assert(!r.sim.valid({...r.plan,rows:317}))
 assert(!r.sim.fits(r.job,{...r.plan,tiles:false,cells:new Uint8Array(area)}))
 r.sim.stop()
 assert.match(file('file-transfer.css').toString(),/aspect-ratio:188 \/ 353/)
})
test('shipped nine-slot worker, raster colours and local WASM decoder round-trip over wrap',async()=>{
 const t=await boot('real')
 assert(t.plan.tiles&&!t.plan.dual)
 const reader=await t.self.FTTiles.init(file('fttiles.wasm'))
 const pitch=3,w=width*pitch,h=rows*pitch
 const rgba=new Uint8Array(w*h*4)
 const orders=[0,1,t.plan.screens,3640,3641,10922,10923,32768,0]
 let first
 for(const order of orders){
   const image=await t.draw(order)
   assert.equal(image.order,order);assert(image.tiles&&image.cells.length===area)
   if(!order){if(first)assert.deepEqual(image.cells,first);first=image.cells}
   for(let y=0;y<h;y++)for(let x=0;x<w;x++){
     const tone=y>=119*pitch&&y<234*pitch?core:inks
     const rgb=tone[image.cells[Math.floor(y/pitch)*width+Math.floor(x/pitch)]]
     const off=4*(y*w+x)
     rgba[off]=rgb[0];rgba[off+1]=rgb[1];rgba[off+2]=rgb[2];rgba[off+3]=255
   }
   reader.reset()
   const recovered=reader.decode(rgba,w,h)
   assert.deepEqual(Array.from(recovered?.masks||[]),[7,7,7])
   assert.deepEqual(Array.from(recovered.packets,f=>f.index),Array.from({length:9},(_,i)=>(order*9+i)%32768))
   assert.deepEqual(Array.from(recovered.packets,f=>f.displayOrder),Array.from({length:9},(_,i)=>order*3+Math.floor(i/3)))
 }
})
test('equal-pitch manual transitions reuse the complete raster and release erases it',async()=>{
 const r=renderer()
 r.advance(3)
 const prior=r.job.raster
 assert(prior&&prior.data.some(v=>v!==0))
 await r.sim.stage()
 r.sim.swap()
 assert.equal(r.job.raster,prior)
 assert.equal(r.job.part,2)
 assert.equal(r.painted.at(-1).n,0)
 r.sim.stop()
 assert(prior.data.every(v=>v===0))
})
