// FTQ1. One checked erasure equation per slot. Rust is optional on the
// receiver: a bounded integer implementation also handles delayed startup.
'use strict'
;(function(root,factory){
  if(typeof module!=='undefined'&&module.exports)module.exports=factory()
  else root.FTRank=factory()
})(typeof self==='object'?self:null,function(){
 // Combined hosts share only an idle scrubbed WASM arena. Concurrent
 // sessions never share a basis. Older accelerators keep their own ABI.
 let common=null,commonBusy=false,commonPending=null
 // Only select the full profile on a positively identified non-iOS
 // client. Do not infer the platform from the phone model or SDK number.
 // Node and standalone desktop callers have no global wx.
 function fullVectorPlatform(platform){
   return platform==='android'||platform==='devtools'||platform==='windows'||
     platform==='mac'||platform==='ohos'||platform==='ohos_pc'
 }
 let portableWindow
 function family(BLOCK,MAX,format,abi,name,vectorName){
 const matches=f=>format===2?f.rankFormat===2:f.rankFormat===undefined
 const invalid=()=>Error('文件纠错包无效，请重新接收本片。')
 const seed=id=>(parseInt(id.slice(0,8),16)^parseInt(id.slice(8),16))>>>0
 const size=n=>Math.ceil(n/BLOCK)
 const applicable=n=>Number.isSafeInteger(n)&&n>=32768&&size(n)<=MAX
 let spare,pending,leased=false
 function bind(m) {
   const e=(m.instance||m).exports
   if(e.abi()!==abi||e.reset(MAX+1,0)!==0)throw invalid()
   const memory=e.memory.buffer,a=e.data(),b=e.packet()
   if(!Number.isInteger(a)||!Number.isInteger(b)||a<1||b<1||a+BLOCK*MAX>memory.byteLength||b+BLOCK>memory.byteLength||
      !(a+BLOCK*MAX<=b||b+BLOCK<=a)||typeof e.push!=='function'||typeof e.encode!=='function')throw invalid()
   const wire=new Uint8Array(memory,a,MAX*BLOCK),packet=new Uint8Array(memory,b,BLOCK)
   // Verify real shared memory before consuming the first symbol. Some
   // hosts expose valid-looking exports backed by detached snapshots.
   try{
     if(e.reset(2,13)!==2||memory!==e.memory.buffer)throw invalid()
     packet[0]=83;packet[BLOCK-1]=92
     if(e.push(0)!==1||wire[0]!==83||wire[BLOCK-1]!==92)throw invalid()
     if(e.push(0)!==1)throw invalid()
     packet.fill(51)
     if(e.push(1)!==2||wire[BLOCK]!==51||wire[2*BLOCK-1]!==51)throw invalid()
     if(e.encode(0)!==BLOCK||packet[0]!==83||packet[BLOCK-1]!==92||e.memory.buffer!==memory)throw invalid()
   }finally{e.reset(0,0)}
   if(wire[0]||wire[BLOCK]||packet[0])throw invalid()
   return {e,wire,packet}
 }
 // Never replace a live Rust basis or wait for compilation in the camera
 // callback. A stalled SIMD loader cannot suppress the scalar fallback.
 async function prepare(host,vector){
   if(vector){
     let timer
     try{
       const m=await Promise.race([
         host.instantiate(vectorName,{}),
         new Promise(done=>{timer=setTimeout(()=>done(null),750)})
       ])
       if(m)return {...bind(m),vector:true}
     }catch{}finally{clearTimeout(timer)}
   }
   // Never retain a permanently pending portable loader. A late instance
   // cannot be leased, modify an active receiver or suppress the next scan.
   let timer
   try{
     const m=await Promise.race([
       host.instantiate(name,{}),
       new Promise(done=>{timer=setTimeout(()=>done(null),1500)})
     ])
     if(!m)throw invalid()
     return bind(m)
   }finally{clearTimeout(timer)}
 }
 function park(m){
   if(m.shared){
     if(!common)common=m
   }else if(!spare)spare=m
 }
 function available(){
   return !leased && !!(spare || (common && !commonBusy))
 }
 function take(){
   if(!available())return null
   if(spare){
     const direct=spare
     spare=null
     return direct
   }
   const item=common
   common=null
   try{
     const e=item.e
     if(e.memory.buffer!==item.wire.buffer || e.memory.buffer!==item.packet.buffer)throw invalid()
     if(e.abi()===abi && item.packet.length===BLOCK)return item
     // Only take an idle, scrubbed lease. Recheck both ABI and the
     // live shared-memory probe with the other packet width.
     if(e.select_wire(abi)!==abi)throw invalid()
     return {...bind({exports:e}),shared:true,vector:item.vector}
   }catch{
     // A host failure cannot turn a wider packet into a narrower one.
     return null
   }
 }
 function preload(vector=false){
   if(pending||commonPending)return pending||commonPending
   if(spare||leased||common||commonBusy||typeof WXWebAssembly==='undefined')return
   // No vector initialization on iOS, even before the camera callback.
   try{if(typeof wx!=='undefined'&&!fullVectorPlatform(wx.getDeviceInfo?.()?.platform))vector=false}
   catch{vector=false}
   const host=WXWebAssembly
   pending=Promise.resolve().then(()=>prepare(host,vector))
    .then(v=>{v.shared=format===2&&typeof v.e.select_wire==='function';park(v)})
    .catch(()=>{}).then(()=>{
      if(commonPending===pending)commonPending=null
      pending=null
    })
   if(format===2)commonPending=pending
   return pending
 }
 function claim(m){
   leased=true
   if(m.shared)commonBusy=true
 }
 function acquire(k,id,m) {
   if(m.e.reset(k,seed(id))!==k)throw invalid()
   return m
 }
 function encoder(src,id,module){
   if(!applicable(src.length))throw invalid()
   const m=acquire(size(src.length),id,bind(module))
   m.wire.set(src)
   return i=>{
     if(!Number.isInteger(i)||i<0||i>=32768||m.e.encode(i)!==BLOCK)throw invalid()
     return m.packet
   }
 }
 function mix(x){
   x=Math.imul(x^(x>>>16),0x7feb352d)
   x=Math.imul(x^(x>>>15),0x846ca68b)
   return x^(x>>>16)
 }
 function portable(k,id,storage,saltOverride){
   const words=BLOCK/4,w=Math.ceil(k/32),basis=new Uint32Array(w*k)
   const data=storage?new Uint32Array(storage.buffer,storage.byteOffset,k*words):new Uint32Array(k*words),row=new Uint32Array(w),buf=new Uint32Array(words)
   const src=new Uint8Array(buf.buffer),wire=storage||new Uint8Array(data.buffer),salt=saltOverride===undefined?seed(id):saltOverride
   const occupied=new Uint32Array(w),mixed=new Uint32Array(w)
   let rank=0,repair=false
   // The reduced basis has no other occupied pivot in any row. Batch
   // forward XORs to reduce redundant writes to the same output word.
   return {basis,wire,clear(){
     basis.fill(0);data.fill(0);row.fill(0);buf.fill(0)
     occupied.fill(0);mixed.fill(0)
   },push(i,bytes){
     if(i<k&&!repair){
       // The per-session index bitmap already excluded repeats.
       const q=i>>>5,bit=1<<(i&31)
       occupied[q]|=bit;basis[i*w+q]=bit;wire.set(bytes,i*BLOCK)
       return ++rank
     }
     src.set(bytes)
     if(i<k){
       row.fill(0);row[i>>>5]=1<<(i&31)
     }else{
       let s=(salt+Math.imul(i,0xc2b2ae35))|0
       for(let j=0;j<w;j++)row[j]=mix(s=(s+0x9e3779b9)|0)
       if(k&31)row[w-1]&=0xffffffff>>>(32-(k&31))
       if(!row.some(a=>a))row[0]=1
     }
     let used=0,t0=0,t1=0,t2=0
     for(let q=0;q<w;q++){
       for(let mask=row[q]&occupied[q];mask;mask&=mask-1){
         const bit=mask&-mask
         const j=(q<<5)+31-Math.clz32(bit),d=j*words
         if(mixed[q]&bit){
           const a=j*w
           for(let m=q;m<w;m++)row[m]^=basis[a+m]
         }
         if(used===0)t0=d
         else if(used===1)t1=d
         else if(used===2)t2=d
         else{
           for(let m=0;m<words;m++)buf[m]^=data[t0+m]^data[t1+m]^data[t2+m]^data[d+m]
         }
         used=(used+1)&3
       }
       row[q]&=~occupied[q]
     }
     if(used>0)for(let m=0;m<words;m++)buf[m]^=data[t0+m]
     if(used>1)for(let m=0;m<words;m++)buf[m]^=data[t1+m]
     if(used>2)for(let m=0;m<words;m++)buf[m]^=data[t2+m]
     let b=0
     while(b<w && !row[b])b++
     if(b===w)return buf.some(x=>x)?-1:rank
     const bit=row[b]&-row[b],pivot=(b<<5)+31-Math.clz32(bit)
     for(let q=0;q<=b;q++){
       for(let mask=mixed[q];mask;mask&=mask-1){
         const j=(q<<5)+31-Math.clz32(mask&-mask)
         if(j>=pivot)break
         const a=j*w
         if(!(basis[a+b]&bit))continue
         const d=j*words
         for(let m=b;m<w;m++)basis[a+m]^=row[m]
         for(let m=0;m<words;m++)data[d+m]^=buf[m]
       }
     }
     // Conservatively keep a mixed bit even if a later equation
     // eliminates the last off-diagonal position in that row.
     let extra=row[b]^bit
     for(let m=b+1;m<w&&!extra;m++)extra=row[m]
     if(extra)mixed[b]|=bit
     occupied[b]|=bit
     repair=true
     basis.set(row,pivot*w);data.set(buf,pivot*words)
     return ++rank
   }}
 }
 function receiver(first){
   const {wireBytes,id,checksum,name,bytes,profile}=first
   if(!matches(first)||!applicable(wireBytes)||!Number.isSafeInteger(bytes)||bytes>15*1024*1024||wireBytes>bytes||!first.rankCode)throw invalid()
   const k=size(wireBytes),seen=new Uint8Array(32768)
   let m=take(),js,count=0,unique=0,closed=false
   if(m){
     try{acquire(k,id,m);claim(m)}catch{m=null}
   }
   if(!m)js=portable(k,id)
   // If a cold scan beats compilation, keep accepting in JS. The same
   // receiver may adopt its own validated state once, between deliveries.
   // No old frames, queue, callbacks or replays are retained.
   let transferable=!!(js&&(pending||commonPending))
   let engine=m?'rust':'js',vector=!!m?.vector
   function transfer(){
     transferable=false
     if(!js||!count||count>=k)return
     const little=new Uint32Array([1])
     if(new Uint8Array(little.buffer)[0]!==1)return
     const next=take()
     if(!next)return
     if(typeof next.e.resume_basis!=='function'){park(next);return}
     try{
       acquire(k,id,next)
       const mem=next.e.memory.buffer
       if(mem!==next.wire.buffer||mem!==next.packet.buffer||!mem.byteLength)throw invalid()
       next.wire.set(new Uint8Array(js.basis.buffer))
       const confirmation=next.e.resume_basis(k,seed(id),count,Math.ceil(k/32))
       if(confirmation!==(0x46520000|count)||mem!==next.e.memory.buffer)throw invalid()
       next.wire.set(js.wire)
       if(mem!==next.e.memory.buffer)throw invalid()
     }catch{
       try{next.e.reset(0,0)}catch{}
       return
     }
     // Only a complete import changes the owner. Equal rank, same seen
     // bitmap and same source. Never touch the authoritative JS copy on
     // rejection. A late Promise alone can never advance a file.
     claim(next);m=next;engine='rust';vector=!!m.vector
     js.clear();js=null
   }
   function clear(){
     if(closed)return
     closed=true
     if(m){
       leased=false
       if(m.shared)commonBusy=false
       try{if(m.e.reset(0,0)===0 && m.e.memory.buffer===m.wire.buffer)park(m)}catch{}
       m=null
     }
     if(js)js.clear()
     js=null
   }
   return {clear,required:k,get unique(){return unique},get engine(){return engine},get vector(){return vector},accept(f){
     if(closed||!f||!matches(f)||f.version!==3||!f.rankCode||f.id!==id||f.wireBytes!==wireBytes||
        f.name!==name||f.bytes!==bytes||f.checksum!==checksum||f.profile!==profile||
        !(f.data instanceof Uint8Array)||f.data.length!==BLOCK||
        !Number.isSafeInteger(f.index)||f.index<0||f.index>=32768)throw invalid()
     const i=f.index
     if(transferable&&available()&&count)transfer()
     if(!seen[i]){
       let n
       if(m){m.packet.set(f.data);n=m.e.push(i)}else n=js.push(i,f.data)
       if(!Number.isInteger(n)||n<count||n>count+1||n>k)throw invalid()
       seen[i]=1;unique++;count=n
     }
     let wire=null
     if(count===k){
       const all=(m||js).wire
       if(all.subarray(wireBytes,k*BLOCK).some(x=>x!==0))throw invalid()
       wire=all.slice(0,wireBytes)
       clear()
     }
     // Independent payload-equivalent bytes. Never release a partial wire.
     return {received:Math.floor(wireBytes*count/k),acceptedPackets:count,wire}
   }}
 }
 if(format===1)portableWindow=portable
 return {preload,applicable,encoder,receiver}
 }
 const classic=family(1728,1152,1,0x46545131,'vendor/rank.wasm','vendor/rank-vector.wasm')
 const square=family(1024,1984,2,0x46545132,'vendor/rank-square.wasm','vendor/rank-square-vector.wasm')
// FTQ3. One bounded scalar arena per active volume. The JS fallback
 // follows the same rotating schedule and never allocates a k*k matrix.
 function volumeFamily(){
   const unit=1728,cap=15*1024*1024,max=Math.ceil(cap/unit)
   const valid=n=>Number.isSafeInteger(n)&&n>0&&n<=cap
   const bad=()=>Error('压缩传输片校验失败，请重扫本片。')
   const seed=id=>{
     if(typeof id!=='string'||!/^[0-9a-f]{16}$/.test(id))throw bad()
     return (parseInt(id.slice(0,8),16)^parseInt(id.slice(8),16))>>>0
   }
   function bind(module){
     const e=(module.instance||module).exports,a=e.data(),b=e.packet(),buffer=e.memory.buffer
     if(e.abi()!==0x46545133||!a||!b||a+max*unit>buffer.byteLength||b+unit>buffer.byteLength||
        !(b+unit<=a||a+max*unit<=b)||e.reset(max+1,1)!==0)throw bad()
     const data=new Uint8Array(buffer,a,max*unit),buf=new Uint8Array(buffer,b,unit)
     if(e.reset(1,9)!==1)throw bad()
     buf[0]=78;buf[unit-1]=83
     if(e.push(0)!==1||data[0]!==78||data[unit-1]!==83||e.encode(0)!==unit||
        e.reset(0,0)!==0||data[0]||buf[unit-1]||buffer!==e.memory.buffer)throw bad()
     return {data,buf,e}
   }
   function encoder(wire,id,module){
     if(!(wire instanceof Uint8Array)||!valid(wire.length))throw bad()
     const {data,buf,e}=bind(module),k=Math.ceil(wire.length/unit)
     if(e.reset(k,seed(id))!==k)throw bad()
     data.set(wire)
     return i=>{
       if(!Number.isInteger(i)||i<0||i>=32768||e.encode(i)!==unit)throw bad()
       return buf
     }
   }
   function local(k,id){
     const groups=Math.ceil(k/1152),q=Math.floor(k/groups),more=k%groups
     const data=new Uint8Array(k*unit),salt=seed(id)
     const states=Array.from({length:groups},(_,g)=>{
       const start=g*q+Math.min(g,more),length=q+Number(g<more)
       const engine=portableWindow(length,id,data.subarray(start*unit,(start+length)*unit),
         salt^Math.imul(g+1,0x9e3779b9))
       return {engine,length,count:0}
     })
     let count=0
     function mix(x){
       x=Math.imul(x^(x>>>16),0x7feb352d)
       x=Math.imul(x^(x>>>15),0x846ca68b)
       return (x^(x>>>16))>>>0
     }
     return {data,reset(){for(const w of states)w.engine.clear()},push(i,p){
       const round=Math.floor(i/(3*groups)),lane=i%3
       const tail=round===Math.floor(k/(3*groups))&&k%(3*groups)!==0
       const phase=mix(round>>>1)%groups+(1-groups%2)*(round%2)
       const g=tail?i%groups:(Math.floor(i/3)+lane+phase)%groups
       const index=tail?Math.floor(i/groups):round*3+lane,w=states[g]
       if(w.count===w.length)return count
       const n=w.engine.push(index,p)
       if(n<0)throw bad()
       count+=n-w.count;w.count=n
       return count
     }}
   }
   let idle=null,loading=null,busy=false,epoch=0,timer
   function release(){
     epoch++
     clearTimeout(timer)
     idle=null
   }
   function park(m){
     idle=m
     clearTimeout(timer)
     timer=setTimeout(release,30000)
     if(timer?.unref)timer.unref()
   }
   function preload(){
     if(idle||busy||loading||typeof WXWebAssembly==='undefined')return loading
     // A late completion can only populate an empty idle slot. It cannot
     // replace an active owner or trigger more parallel allocations.
     const turn=epoch,host=WXWebAssembly
     const current=()=>turn===epoch&&!busy&&typeof WXWebAssembly!=='undefined'&&host===WXWebAssembly
     loading=Promise.resolve().then(()=>current()?host.instantiate('vendor/rank-volume.wasm',{}):null)
       .then(obj=>{if(obj&&current())park(bind(obj))}).catch(()=>{}).then(()=>{loading=null})
     return loading
   }
   function receiver(first){
     const {wireBytes,id,bytes,checksum,name,profile}=first
     if(first.rankFormat!==3||!first.rankCode||!valid(wireBytes)||wireBytes!==bytes||
        typeof name!=='string'||!name.startsWith('RlQ4')||name.length!==160)throw bad()
     const k=Math.ceil(wireBytes/unit),salt=seed(id),seen=new Uint8Array(32768),turn=epoch
     let count=0,unique=0,closed=false,ready=false,core=null
     // The first few systematic symbols can arrive before WXWebAssembly
     // resolves. Their rank is known exactly. Keep at most 32 owned copies
     // and import only at a packet boundary, with no callback into the page.
     // Joining mid-cycle can start with repair rows. Until the engine is
     // ready, only distinct systematic rows certify a lower bound on rank.
     // A bounded queue avoids allocating an entire second JS arena simply
     // because the first exposure wasn't systematic.
     const early=[]
     function select(){
       if(k>32&&turn===epoch&&idle&&!busy){
         clearTimeout(timer)
         const m=idle;idle=null
         if(m.e.reset(k,salt)===k&&m.data.buffer===m.e.memory.buffer){
           busy=true
           core={rust:true,data:m.data,push(i,p){m.buf.set(p);return m.e.push(i)},
             reset(){
               busy=false
               try{if(m.e.reset(0,0)===0&&turn===epoch&&m.data.buffer===m.e.memory.buffer)park(m)}catch{}
             }}
         }
       }
       if(!core){if(k>32&&turn===epoch&&loading)release();core=local(k,id)}
       let proven=0
       for(const row of early){
         const n=core.push(row.i,row.p)
         if(!Number.isInteger(n)||n<proven||n>proven+1)throw bad()
         proven=n
         row.p.fill(0)
       }
       if(proven<count)throw bad()
       count=proven
       early.length=0
     }
     function clear(){
       if(closed)return
       closed=true
       for(const row of early)row.p.fill(0)
       early.length=0
       const held=core;core=null
       if(!held&&k>32&&turn===epoch&&loading)release()
       if(held)held.reset()
     }
     if(k>32)preload()
     return {clear,required:k,get unique(){return unique},get engine(){return core?.rust?'rust':'js'},
       accept(f){
         if(closed||ready||!f||f.version!==3||!f.rankCode||f.rankFormat!==3||f.wireBytes!==wireBytes||
            f.bytes!==bytes||f.id!==id||f.checksum!==checksum||f.name!==name||f.profile!==profile||
            !(f.data instanceof Uint8Array)||f.data.length!==unit||
            !Number.isSafeInteger(f.index)||f.index<0||f.index>=32768)throw bad()
         const i=f.index
         const waiting=!core&&k>32&&turn===epoch&&loading&&!idle
         if(!core&&early.length&&!waiting)select()
         if(!seen[i]){
           if(waiting&&early.length<32){
             early.push({i,p:new Uint8Array(f.data)})
             if(i<k)count++
           }else{
             if(!core)select()
             const n=core.push(i,f.data)
             if(!Number.isInteger(n)||n<count||n>count+1||n>k)throw bad()
             count=n
           }
           seen[i]=1;unique++
         }
         if(count===k){
           if(core.data.subarray(wireBytes,k*unit).some(x=>x!==0))throw bad()
           ready=true
           // Ownership passes to the verifier until releaseWire(), avoiding
           // a second 15 MiB allocation at the end of an exposure.
           return {wire:core.data.subarray(0,wireBytes),received:wireBytes,acceptedPackets:k,releaseWire:clear}
         }
         return {wire:null,received:Math.floor(wireBytes*count/k),acceptedPackets:count}
       }}
   }
   return {encoder,receiver,preload,release}
 }
 const volume=volumeFamily()
 return {...classic,square,volume,fullVectorPlatform,receiver:first=>(first?.rankFormat===3?volume:first?.rankFormat===2?square:classic).receiver(first)}
})
