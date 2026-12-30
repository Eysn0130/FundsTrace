'use strict'
// Exercise the bundled sender and its handoff without a camera or host UI.
// The package reader maps fixed, local static paths to files and never fetches.
const test=require('node:test')
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),crypto=require('node:crypto')
const read=name=>fs.readFileSync(path.join(__dirname,'../../static',name))
const workerScript=new vm.Script(read('transfer-worker.js').toString())
const main=read('file-transfer.js').toString()
const bytes=Buffer.from(Array.from({length:25000},(_,i)=>
  [String(i).padStart(12,'0'),'X'+String((i*132127)%912331).padStart(9,'0'),
    '分区'+i%169+'区域'+i%703,'5.'+String(i%100).padStart(2,'0'),'普通记录'+i%23].join(',')+'\n').join(''))
const title=Buffer.from('sample.csv')
const packet=Buffer.concat([Buffer.from([title.length]),title,crypto.createHash('sha256').update(bytes).digest(),bytes])
const partName='FTB4-'+'a'.repeat(16)+'-'+'d'.repeat(64)+'-'+(16777216+bytes.length).toString(16).padStart(8,'0')+'.part3'
async function fixture(mode){
 const replies=[],workers=[]
 function boot(child,send){
  const self={close(){this.closed=true}}
  const local=uri=>{assert.match(uri,/^\/static\/[a-z-]+\.(wasm|js)$/);return read(path.basename(uri))}
  class Worker{
   constructor(url){
    assert(!child)
    assert.equal(url,'/static/transfer-worker.js')
    if(mode==='denied')throw Error('no nested workers')
    workers.push(this)
   }
   terminate(){this.ended=true}
   postMessage(msg){
    assert.equal(msg.op,'csvCandidate')
    if(mode==='timeout')return
    if(mode==='error')return this.onerror({preventDefault(){}})
    if(mode==='bad')return this.onmessage({data:{op:'csvResult',crc:'broken',data:new Uint8Array(30)}})
    const copy=structuredClone(msg)
    const target=boot(true,(m,transfer)=>{
     assert.equal(m.op,'csvResult')
     this.good=true
     this.onmessage({data:structuredClone(m,{transfer})})
    })
    void target.onmessage({data:copy})
   }
  }
  const budgets={
    unknown:{},noCores:{deviceMemory:8},noMemory:{hardwareConcurrency:8},
    weak:{hardwareConcurrency:2,deviceMemory:8},small:{hardwareConcurrency:8,deviceMemory:2},
    invalid:{hardwareConcurrency:4,deviceMemory:NaN},
    restricted:{get hardwareConcurrency(){throw Error('restricted')}}
  }
  const navigator=budgets[mode]||{hardwareConcurrency:8,deviceMemory:8}
  const ctx=vm.createContext({self,navigator,TextEncoder,WebAssembly,Uint8Array,ArrayBuffer,DataView,
   Worker:mode==='serial'?undefined:Worker,clearTimeout,
   setTimeout:(fn,n)=>setTimeout(fn,mode==='timeout'?1:n),
   fetch:async (uri,o)=>{assert.equal(o.mode,'same-origin');assert.equal(o.redirect,'error')
     return {ok:true,arrayBuffer:async()=>Uint8Array.from(local(uri)).buffer}},
   importScripts:(...names)=>names.forEach(uri=>vm.runInContext(local(uri).toString(),ctx)),
   postMessage:send})
  workerScript.runInContext(ctx);return self
 }
 const self=boot(false,(m,transfer=[])=>replies.push(structuredClone(m,{transfer})))
 const request={op:'start',name:partName,bytes:Uint8Array.from(packet).buffer,frameId:new Uint8Array(8),
   adaptive:true,dataFirst:true,tricolor:true,fastGrid:true,prewarm:true}
 await self.onmessage({data:request})
 const plan=replies.shift()
 assert.equal(plan?.op,'plan')
 assert.equal(plan.codec,'csv')
 assert(plan.rankCode)
 const hashes=[]
 for(const n of [0,1,plan.firstScreens,plan.screens,0]){
  await self.onmessage({data:{op:'frame',order:n,replay:3}})
  const f=replies.shift();assert.equal(f.replay,3)
  hashes.push(crypto.createHash('sha256').update(f.cells).digest('hex'))
 }
 assert.equal(hashes[0],hashes.at(-1))
 assert(workers.every(w=>w.ended))
 if(mode==='parallel')assert.equal(workers.filter(w=>w.good).length,1)
 if(['unknown','noCores','noMemory','weak','small','invalid','restricted'].includes(mode))
   assert.equal(workers.length,0,mode)
 return {plan,hashes}
}
test('parallel and unavailable CSV assistants retain identical plan, first image and repair sequence',async()=>{
 assert(packet.length>1048576)
 const serial=await fixture('serial')
 for(const mode of ['parallel','timeout','denied','error','bad','unknown','noCores','noMemory','weak','small','invalid','restricted'])assert.deepEqual(await fixture(mode),serial,mode)
})
const section=(a,b)=>{const i=main.indexOf(a),j=main.indexOf(b,i+1);assert(i>=0&&j>i,a);return main.slice(i,j)}
const playback=new vm.Script([
 "'use strict';",section('const live = job =>',';')+';',
 section('  function stopFrames(job)','  function reset('),
 section('  function requestFrame(job,','  function showCode(job)'),
 section('  function opticalPayload(','  function checkExpiry(job)'),
 section('  const hex = bytes =>','  async function changePart('),
 'this.start=(b,f)=>startParts(task,b,"example.csv",f);this.go=n=>playPart(task,n);this.shutdown=()=>release(task);',
 'this.fire=()=>tick(task,performance.now());this.prepare=()=>prepareNext(task);this.show=()=>showPart(task)'
].join('\n'))
function renderer(){
 const job={online:false},workers=[],frames=[],nodes={},raf=new Map()
 let key=0,t=5
 const plan={op:'plan',wire:100000,adaptive:true,rankCode:true,fastGrid:true,tiles:true,side:188,rows:353,screens:9}
 class Worker{
  constructor(uri){assert.equal(uri,'/static/transfer-worker.js');workers.push(this);this.sent=[]}
  deliver(m){if(!this.closed)this.onmessage({data:m})}
  terminate(){this.closed=true}
  postMessage(m){
    if(m.op==='start'){this.index=Number(m.name.split('.part')[1]);return this.deliver(plan)}
    this.sent.push(m)
    const cells=new Uint8Array(188*353)
    cells[0]=this.index
    const response={...plan,op:'grid',cells,order:m.order,replay:m.replay}
    if(this.hold)return this.held=response
    this.deliver(response)
  }
 }
 const el=k=>nodes[k]??={setAttribute(){},removeAttribute(){},focus(){}}
 const sim={task:job,visible:true,page:{hidden:false},document:{hidden:false},Worker,el,
   TextEncoder,encoder:new TextEncoder(),Uint8Array,crypto:crypto.webcrypto,partSize:8388608,computer:null,
   performance:{now:()=>t},setTimeout,clearTimeout,clearInterval,queueMicrotask,
   requestAnimationFrame:fn=>{raf.set(++key,fn);return key},cancelAnimationFrame:n=>raf.delete(n),
   draw:(j,f)=>{frames.push({part:j.part,order:f.order,colour:f.cells[0]});j.rendered=true},
   fail:(j,msg)=>assert.fail(msg),gridPitch(){},showCode(){sim.show()},record(){}}
 playback.runInNewContext(sim)
 const step=()=>{t+=51;const all=[...raf.values()];raf.clear();all.forEach(f=>f(t))}
 const closed=()=>{sim.visible=false;sim.shutdown();assert(workers.every(w=>w.closed))}
 return {sim,workers,frames,job,step,closed}
}
test('manual previous/next replays isolated verified neighbours with no stale grids or orphan worker',async t=>{
 const {sim,job,workers,frames,step,closed}=renderer()
 t.after(closed)
 const b=new ArrayBuffer(2*8388608+512)
 new Uint8Array(b).fill(3)
 const file=new Blob([b])
 await sim.start(b,file)
 assert.equal(job.source,file);assert(new Uint8Array(b).every(v=>!v))
 step();assert.equal(job.part,1)
 const pending=job.nextPart
 await sim.go(2)
 assert(pending.ready&&job.part===2)
 const first=workers[0],second=workers[1]
 assert.equal(job.previousPart.worker,first)
 assert.equal(job.worker,second)
 await job.nextPart.done
 const third=job.nextPart.worker
 first.hold=true
 await sim.go(1)
 assert.equal(job.nextPart.worker,second);assert(third.closed)
 assert.equal(job.worker,first)
 assert.equal(job.queue.size,0)
 first.deliver({...first.held,replay:0});assert.equal(job.queue.size,0)
 first.deliver(first.held);assert.equal(job.queue.size,1)
 first.hold=false
 await sim.go(2)
 assert.equal(job.worker,second)
 assert.deepEqual(frames.map(f=>[f.part,f.order,f.colour]),[[1,0,1],[2,0,2],[1,0,1],[2,0,2]])
 await job.nextPart.done
 await sim.go(3)
 assert(first.closed);assert.equal(job.previousPart.worker,second)
 for(let i=0;i<15;i++)step()
 assert.equal(job.part,3)
 assert(workers.filter(w=>!w.closed).length<=3)
})
test('stopping while preparatory read is outstanding cancels promotion and closes all workers',async()=>{
 const {sim,job,closed,workers,step}=renderer()
 let unblock
 const data=new ArrayBuffer(16*1048576)
 const file={size:data.byteLength,slice(a,b){
   return {arrayBuffer:()=>a?new Promise(r=>{unblock=r}):Promise.resolve(data.slice(a,b))}
 }}
 await sim.start(data,file);step()
 const next=sim.go(2)
 closed();unblock(new ArrayBuffer(8388608));await next
 await new Promise(r=>setImmediate(r))
 assert.equal(job.part,1);assert.equal(workers.length,1);assert.equal(job.source,null)
})
test('a changed source slice of identical size is rejected before its worker is launched',async t=>{
 const {sim,workers,closed}=renderer()
 t.after(closed)
 const b=new ArrayBuffer(16*1048576)
 const file={size:b.byteLength,slice(a,n){return {arrayBuffer:async()=>new Uint8Array(n-a).fill(99).buffer}}}
 await assert.rejects(sim.start(b,file),/文件已更改/)
 assert.equal(workers.length,0)
})
test('a failed adjacent plan is retired without affecting the displayed part',async t=>{
 const {sim,workers,step,job,closed}=renderer()
 t.after(closed)
 const b=new ArrayBuffer(16*1048576),file=new Blob([b])
 await sim.start(b,file);step();await job.nextPart.done
 const broken=job.nextPart.worker
 broken.onerror()
 assert.equal(job.nextPart,null);assert(broken.closed)
 await sim.go(2);step()
 assert.equal(job.part,2);assert(job.previousPart)
 const old=job.previousPart.worker
 old.deliver({op:'error'})
 assert.equal(job.previousPart,null);assert(old.closed)
 assert.equal(job.part,2);assert(!job.worker.closed)
 await sim.go(1);step()
 assert.equal(job.part,1);assert.equal(workers.length,4)
})
test('960 ms in-flight stage keeps the old screen and promotes exactly once',async t=>{
 const {sim,job,step,workers,frames,closed}=renderer()
 t.after(closed)
 const Original=sim.Worker
 let starts=0,early=false
 sim.Worker=class extends Original{
  postMessage(m){
   if(m.op==='start'&&m.name.endsWith('.part2')){
    starts++
    return setTimeout(()=>{early=!!this.closed;super.postMessage(m)},960)
   }
   super.postMessage(m)
  }
 }
 const b=new ArrayBuffer(16*1048576)
 await sim.start(b,new Blob([b]));step()
 const first=job.worker
 const waiting=sim.go(2)
 await new Promise(r=>setTimeout(r,100))
 step();step()
 assert.equal(job.part,1);assert.equal(job.worker,first)
 assert(frames.length>=3&&frames.every(f=>f.part===1))
 await sim.go(2)
 await waiting
 assert.equal(starts,1);assert(!early)
 assert.equal(workers.length,2);assert.equal(job.part,2)
 assert(!job.switching&&frames.at(-1).part===2)
})
test('staging fault, malformed reply, blocked sender and timeout settle without a duplicate worker',async t=>{
 for(const condition of ['error','message','missing','throw','timeout']){
  const {sim,job,step,workers,frames,closed}=renderer()
  try{
   const Original=sim.Worker
   if(condition==='timeout')sim.setTimeout=(fn,n)=>setTimeout(fn,n===15000?70:n)
   sim.Worker=class extends Original{
    postMessage(m){
     if(this.throwOnFrame)throw Error('failed queue')
     if(m.op==='start'&&m.name.endsWith('.part2')){
      if(condition==='error')return this.onerror()
      if(condition==='message')return this.onmessageerror()
      if(condition==='missing')return this.deliver(null)
      if(condition==='timeout')return
      this.throwOnFrame=true
     }
     super.postMessage(m)
    }
   }
   const b=new ArrayBuffer(16*1048576)
   await sim.start(b,new Blob([b]));step()
   const first=job.worker
   await sim.go(2);step()
   assert.equal(job.part,1,condition);assert.equal(job.worker,first)
   assert.equal(job.nextPart,null)
   assert(!job.switching&&!sim.el('NextPart').disabled)
   assert.equal(workers.length,2);assert(workers[1].closed)
   assert(frames.every(f=>f.part===1))
  }finally{closed()}
 }
})
test('hidden UI suspends manual promotion without duplicating or discarding the verified stage',async t=>{
 const {sim,job,step,workers,closed}=renderer()
 t.after(closed)
 const b=new ArrayBuffer(16*1048576)
 await sim.start(b,new Blob([b]));step()
 sim.document.hidden=true
 await sim.go(2)
 assert(!job.switching&&job.nextPart.ready&&job.part===1)
 sim.document.hidden=false
 await sim.go(2)
 assert.equal(job.part,2);assert.equal(workers.length,2)
})
test('a parked plan is the original snapshot, evicted slices require the same digest on reread',async t=>{
 const {sim,job,step,workers,closed}=renderer()
 t.after(closed)
 const data=new ArrayBuffer(2*8388608+512),reads=[]
 const snapshot=new Uint8Array(data.byteLength).fill(37)
 new Uint8Array(data).set(snapshot)
 const file={size:snapshot.length,slice(a,b){
   reads.push(a)
   return {arrayBuffer:async()=>snapshot.slice(a,b).buffer}
 }}
 await sim.start(data,file);step();await sim.go(2)
 const old=job.previousPart.worker,second=job.worker
 snapshot[0]=38
 await sim.go(1)
 assert.equal(job.worker,old);assert.equal(reads.filter(n=>n===0).length,1)
 await sim.go(2);assert.equal(job.worker,second)
 await sim.go(3);assert(old.closed)
 await sim.go(2)
 const count=workers.length
 await assert.rejects(sim.go(1),/文件已更改/)
 assert.equal(reads.filter(n=>n===0).length,2);assert.equal(workers.length,count)
})
test('a stalled first slice expires once, clears its late buffer and cannot construct a worker',async t=>{
 const {sim,job,workers,closed}=renderer()
 t.after(closed)
 let release
 const file={size:2*8388608,slice(){return {arrayBuffer:()=>new Promise(r=>{release=r})}}}
 const pending=new ArrayBuffer(8388608)
 new Uint8Array(pending).fill(77)
 const old=sim.setTimeout
 sim.setTimeout=(fn,ms)=>old(fn,ms===15000?1:ms)
 await assert.rejects(sim.start(new ArrayBuffer(file.size),file),/读取已终止/)
 assert.equal(job.cancelRead,null)
 release(pending);await new Promise(r=>setImmediate(r))
 assert(new Uint8Array(pending).every(n=>!n))
 assert.equal(workers.length,0)
})
test('a manual tap can promote grid zero while three queued replies are still in flight',async t=>{
 const {sim,job,step,workers,closed,frames}=renderer()
 t.after(closed)
 const Original=sim.Worker,delay=[]
 sim.Worker=class extends Original{
  deliver(m){
   if(this.index===2&&m.op==='grid'&&m.order>0&&m.order<4){delay.push(()=>super.deliver(m));return}
   super.deliver(m)
  }
 }
 const bytes=new ArrayBuffer(16*1048576)
 await sim.start(bytes,new Blob([bytes]));step()
 await job.nextPart.done
 assert.equal(job.nextPart.queue.size,1);assert.equal(job.part,1)
 await sim.go(2)
 assert.equal(frames.at(-1).order,0);assert.equal(job.part,2)
 assert.equal(workers.length,2)
 delay.reverse().forEach(fn=>fn())
 step();step();step();step()
 assert.deepEqual(frames.map(v=>[v.part,v.order]),[[1,0],[2,0],[2,1],[2,2],[2,3],[2,4]])
})
test('an interrupted request cannot auto-promote on return, even when the stage is good',async t=>{
 const {sim,job,step,workers,closed}=renderer()
 t.after(closed)
 let resume
 const bytes=new ArrayBuffer(16*1048576),file={
  size:bytes.byteLength,slice(a,b){return {arrayBuffer:()=>a?
   new Promise(r=>{resume=()=>r(bytes.slice(a,b))}):Promise.resolve(bytes.slice(a,b))}}
 }
 await sim.start(bytes,file);step()
 const go=sim.go(2)
 sim.document.addEventListener=(_,f)=>{sim.visibility=f}
 vm.runInNewContext(section("  document.addEventListener('visibilitychange'","  for (const event of ['online'"),sim)
 sim.document.hidden=true;sim.visibility()
 sim.document.hidden=false;sim.visibility()
 resume();await go
 assert.equal(job.part,1);assert(!job.switching);assert(job.nextPart.ready)
 await sim.go(2)
 assert.equal(job.part,2);assert.equal(workers.length,2)
})
test('corrupt or wrong-generation first grids retire only the staged worker',async()=>{
 for(const kind of ['replay','colour']){
  const {sim,job,step,workers,closed}=renderer()
  try{
   const Original=sim.Worker
   sim.Worker=class extends Original{
    deliver(m){
     if(this.index===2&&m.op==='grid'){
      if(kind==='replay')m.replay=17
      else m.cells[35000]=8
     }
     super.deliver(m)
    }
   }
   const data=new ArrayBuffer(16*1048576)
   await sim.start(data,new Blob([data]));step()
   await job.nextPart.done
   assert.equal(job.part,1);assert.equal(job.nextPart,null)
   assert(workers[1].closed&&!workers[0].closed)
  }finally{closed()}
 }
})

test('a mismatched first raster cannot promote a staged square or evict the current part',async t=>{
 const {sim,step,job,frames,workers,closed}=renderer()
 t.after(closed)
 job.layout=1
 const Base=sim.Worker
 sim.Worker=class extends Base{
   postMessage(m){
     if(m.op==='start'){
       this.part=Number(m.name.split('.part')[1])
       return this.deliver({op:'plan',wire:90000,adaptive:true,rankCode:true,fastGrid:true,side:173,screens:21})
     }
     const side=this.part===2?73:173
     this.deliver({op:'grid',order:m.order,side,fastGrid:side===173,cells:new Uint8Array(side*side)})
   }
 }
 const b=new ArrayBuffer(16*1048576)
 await sim.start(b,new Blob([b]));step()
 const pending=job.nextPart
 await pending.done
 assert.equal(job.nextPart,null)
 assert.equal(job.frameSide,173)
 assert(workers[1].closed&&!workers[0].closed)
 assert.equal(job.part,1)
 assert.deepEqual(frames.map(v=>v.part),[1])
})
