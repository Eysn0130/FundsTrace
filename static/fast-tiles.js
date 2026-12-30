// FTGrid 3: 3 spatial rows × 3 independently checked FTQ1 slots.
// Only the display worker generates tile payloads. No tickets or URLs.
;(function(root,create){
  if(root&&root.FTPipe)root.FTTiles=create(root.FTPipe)
  if(typeof module==='object'&&module.exports)module.exports=create(require('./fast-pipe'))
})(typeof self==='object'?self:null,function(pipe){
  'use strict'
  function reader(side,rows,abi,format,portable,simd){
  const group=6144,cap=group*3,sensorMax=1920*1080
  const invalid=()=>Error('分区光传模块不可用')
  const bits=[0,1,1,2,1,2,2,3]
  const valid=v=>ArrayBuffer.isView(v)&&v.BYTES_PER_ELEMENT===1&&v.byteLength===group
  // Parse both paths on this side of the Worker boundary. The worker
  // supplies a byte vector; no worker-authored file metadata is trusted.
  function validated(input,mask,points,extra=0){
    if(!Number.isInteger(mask)||mask<1||mask>511||!input||input.length!==cap||
        !points||points.length!==8||!points.every(Number.isFinite))return null
    const masks=[0,0,0],packets=[]
    let accepted=0
    // A rolling exposure can contain consecutive ordinals within a row.
    // Each FTQ1 slot must match its own physical address and file metadata.
    for(let i=0;i<9;i++){
      if(!(mask&(1<<i)))continue
      const row=Math.floor(i/3),lane=i%3
      const parsed=pipe.parse(input.subarray(i*2048,(i+1)*2048))
      if(parsed.length!==1)continue
      const p=parsed[0],a=packets[0]
      if(!p.rankCode||p.rankFormat!==format||!Number.isSafeInteger(p.displayOrder)||p.displayOrder%3!==row||
         ((p.displayOrder*3+lane)&32767)!==p.index)continue
      if(a&&(p.id!==a.id||p.name!==a.name||p.profile!==a.profile||p.bytes!==a.bytes||
        p.wireBytes!==a.wireBytes||p.checksum!==a.checksum||p.count!==a.count))return null
      if(packets.some(v=>v.index===p.index))return null
      masks[row]|=1<<lane;accepted|=1<<i;packets.push(p)
    }
    if(!packets.length)return null
    const codeWidth=Math.round((Math.hypot(points[2]-points[0],points[3]-points[1])+
      Math.hypot(points[6]-points[4],points[7]-points[5]))*side/(2*(side-21)))
    // Recovered is a count of host-validated optical slots. It never
    // contributes directly to transfer progress, speed or a timestamp.
    extra=Number.isInteger(extra)&&extra>=0&&extra<=511?extra&accepted:0
    return {accepted,packets,masks,points:Array.from(points),codeWidth,
      rescued:bits[extra&7]+bits[(extra>>3)&7]+bits[extra>>6]}
  }
  function open(module){
    const e=(module.instance||module).exports
    if(!e||!e.memory||e.init()!==abi||e.width()!==side||e.height()!==rows||
       e.decode(1,1)!==0||e.encode(cap-1)!==0||typeof e.after_verified!=='function'||
       typeof e.skipped!=='function'||e.skipped()!==0)throw invalid()
    const mem=e.memory.buffer,ranges=[]
    // Some bridges return an independent memory snapshot on each read.
    // Fail explicitly so the caller can retire this decoder.
    function checkMemory(){
      if(!mem || !mem.byteLength || e.memory.buffer!==mem)throw invalid()
    }
    checkMemory()
    function region(p,n){
      if(!Number.isSafeInteger(p)||p<=0||p+n>mem.byteLength||ranges.some(([a,b])=>p<b&&a<p+n))throw invalid()
      ranges.push([p,p+n]);return new Uint8Array(mem,p,n)
    }
    const input=region(e.input(),cap),cells=region(e.cells(),side*rows),view=region(e.image(),sensorMax*4)
    // Save the empty optical layout only. A reset erases the previous
    // payload but must retain finder patterns, quiet zone and pilots.
    const cleanLayout=cells.slice()
    const points=new Float32Array(mem,region(e.points(),32).byteOffset,8)
    let revision=0,verified=0,at=-1,repeated=false,skipped=0
    function encode(a,b,c){
      revision++
      if(!valid(a)||!valid(b)||!valid(c))throw invalid()
      verified=0
      try{
        input.set(a);input.set(b,group);input.set(c,group*2)
        if(e.encode(cap)!==side*rows)throw invalid()
        return {side,rows,cells:cells.slice()}
      }finally{input.fill(0)}
    }
    // All host callbacks are generation-scoped. Only a compact, immutable
    // middle-strip message leaves this decoder. The camera is never queued.
    const canSplit=['prepare_lanes','solve_edges','join_strip'].every(name=>typeof e[name]==='function')
    function split(width,height,previous,now,runner,complete,record){
      const begin=record?Date.now():0
      const n=-e.prepare_lanes(width,height,previous)
      checkMemory()
      if(record)record.solve=Date.now()-begin
      if(n<=0)return parse(-n,previous,now,record)
      if(!Number.isInteger(n)||n>132000)throw invalid()
      const generation=revision
      let armed=false,inline=false,reply,yielded=0
      function join(data){
        checkMemory()
        const size=data&&data.byteLength<=7000?data.byteLength:0
        if(size)view.set(data)
        const start=record?Date.now():0
        const mask=e.join_strip(size)
        if(record)record.join=Date.now()-start
        return parse(mask,previous,now,record)
      }
      const postAt=record?Date.now():0
      const accepted=runner.submit(view.subarray(0,n),data=>{
        if(generation!==revision||inline)return
        if(!armed){inline=true;reply=data;return}
        revision++
        const idle=Math.max(0,Date.now()-yielded)
        if(record)record.wait=idle
        let hit
        try{hit=join(data)}catch{complete(null,true);return}
        complete(hit,false,idle)
      })
      const edge=record?Date.now():0
      if(record){record.post=edge-postAt;record.bridged=accepted?n:0}
      e.solve_edges()
      if(record)record.solve+=Date.now()-edge
      if(!accepted||inline){revision++;return join(reply)}
      yielded=Date.now()
      if(runner.yielded)runner.yielded()
      armed=true
      return {pending:true}
    }
    function decode(rgba,width,height,now=Date.now(),runner,complete,record){
      revision++
      const previous=now>at&&now-at<=65?verified:0
      verified=skipped=0;repeated=false
      if(!Number.isInteger(width)||!Number.isInteger(height)||width<250||height<250||
        width>4096||height>4096||width*height>sensorMax||!rgba||rgba.byteLength!==width*height*4)return null
      const raw=ArrayBuffer.isView(rgba)?new Uint8Array(rgba.buffer,rgba.byteOffset,rgba.byteLength):new Uint8Array(rgba)
      if(raw.length!==width*height*4)return null
      checkMemory()
      const t=record?Date.now():0
      view.set(raw)
      const start=record?Date.now():0
      if(record)record.copy=start-t
      if(canSplit&&runner&&runner.ready&&typeof complete==='function')return split(width,height,previous,now,runner,complete,record)
      const mask=previous?e.after_verified(width,height,previous):e.decode(width,height)
      if(record)record.solve=Date.now()-start
      return parse(mask,previous,now,record)
    }
    function parse(mask,previous,now,recording){
      checkMemory()
      if(recording && typeof e.sight==='function'){
        recording.sight=e.sight()>>>0
        recording.motion=e.sight_motion()
        recording.seen0=e.sight_order(0)
        recording.seen1=e.sight_order(1)
        recording.seen2=e.sight_order(2)
        // Optional diagnostics are confined to a development session.
        if(recording.inspectBands&&typeof e.sight_quality==='function'){
          try{
            recording.quality0=e.sight_quality(0)>>>0
            recording.quality1=e.sight_quality(1)>>>0
            recording.quality2=e.sight_quality(2)>>>0
          }catch{
            recording.quality0=recording.quality1=recording.quality2=0
          }
        }
      }
      if(recording && typeof e.located==='function' && e.located()===1 &&
         points.every(Number.isFinite)){
        // Counts only. Vertices and camera bytes stay within this callback.
        recording.located=1
        recording.span=Math.round(Math.hypot(points[2]-points[0],points[3]-points[1])*side/(side-21))
      }
      const omitted=e.skipped()
      if(!Number.isInteger(mask)||mask<0||mask>511||!Number.isInteger(omitted)||
         omitted<0||omitted>511||(omitted&~previous)||(omitted&mask))return null
      skipped=bits[omitted&7]+bits[(omitted>>3)&7]+bits[omitted>>6]
      if(!mask){repeated=omitted===511;return null}
      if(e.length()!==cap||!points.every(Number.isFinite))return null
      let extra=0
      if(typeof e.rescued==='function'){
        try{
          const value=e.rescued()
          if(Number.isInteger(value)&&value>=0&&value<=511)extra=value
        }catch{} // Optional telemetry cannot invalidate a checked packet.
      }
      const hit=validated(input,mask,points,extra)
      if(hit){verified=hit.accepted;at=now;if(recording)recording.validMask=hit.accepted}
      return hit
    }
    return {side,rows,encode,decode,get repeated(){return repeated},get skipped(){return skipped},
      reset(){revision++;verified=skipped=0;at=-1;repeated=false;e.reset();input.fill(0);view.fill(0);cells.set(cleanLayout)}}
  }
  // Keep one optical instance. Probe the packaged SIMD module once on a
  // new host. A rejected or stalled load must not exclude portable FTQ1.
  let disabled
  function portableOnly(){
    if(typeof WXWebAssembly!=='undefined')disabled=WXWebAssembly
  }
  async function init(source=portable,preferVector=false,active=()=>true){
    if(source&&source.exports)return open(source)
    const host=typeof WXWebAssembly!=='undefined'?WXWebAssembly:WebAssembly
    if(preferVector && typeof WXWebAssembly!=='undefined' && disabled!==host){
      let timer
      try{
        const module=await Promise.race([
          host.instantiate(simd,{}),
          new Promise(resolve=>{timer=setTimeout(()=>resolve(null),1000)})
        ])
        if(module && active()){
          const reader=open(module)
          reader.vector=true
          return reader
        }
      }catch{}finally{clearTimeout(timer)}
      if(!active())throw invalid()
      disabled=host
    }
    if(!active())throw invalid()
    const module=await host.instantiate(source,{})
    if(!active())throw invalid()
    return open(module)
  }
  return {init,portableOnly,validated}
  }
  const original=reader(188,353,0x46544733,undefined,'vendor/fttiles.wasm','vendor/ftlanes.wasm')
  const square=reader(212,212,0x46545334,2,'vendor/ftsq.wasm','vendor/ftsq-fast.wasm')
  return {...original,square}
})
