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
 function portable(k,id){
   const words=BLOCK/4,w=Math.ceil(k/32),basis=new Uint32Array(w*k)
   const data=new Uint32Array(k*words),row=new Uint32Array(w),buf=new Uint32Array(words)
   const src=new Uint8Array(buf.buffer),wire=new Uint8Array(data.buffer),salt=seed(id)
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
 return {preload,applicable,encoder,receiver}
 }
 const classic=family(1728,1152,1,0x46545131,'vendor/rank.wasm','vendor/rank-vector.wasm')
 const square=family(1024,1984,2,0x46545132,'vendor/rank-square.wasm','vendor/rank-square-vector.wasm')
 return {...classic,square,fullVectorPlatform,receiver:first=>(first?.rankFormat===2?square:classic).receiver(first)}
})
