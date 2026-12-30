// Large payloads only. One local worker owns a single immutable part.
// The old plan remains live until the grid and the first screen are valid.
'use strict'
;(function(root){
  const hex=bytes=>Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('')
  async function binary(name) {
    const r=await fetch('/static/'+name,{mode:'same-origin',redirect:'error'})
    if(!r.ok)throw Error('Missing optical module')
    return r.arrayBuffer()
  }
  function encodeZstd(codec,src,level) {
    const n=src.length,at=codec.input(n)
    try {
      if(!at||at+n>codec.memory.buffer.byteLength)return null
      new Uint8Array(codec.memory.buffer,at,n).set(src)
      const ptr=codec.encode(n,level),len=codec.size()
      if(!ptr||codec.status()!==1||len<9||len>=n||ptr+len>codec.memory.buffer.byteLength)return null
      return new Uint8Array(codec.memory.buffer,ptr,len).slice()
    }finally{codec.clear()}
  }
  // The same code runs locally or in a private child of the file worker.
  // Return an eligible, fully round-tripped candidate, never a display plan.
  async function prepareCSV(bytes,codec,prewarm,crc) {
    if (!codec || bytes[0]<4 || bytes[0]>120 || bytes[0]+33>=bytes.length ||
        String.fromCharCode(...bytes.subarray(bytes[0]-3,bytes[0]+1)).toLowerCase()!=='.csv')return null
    let transformed,packed
    const prism=root.FTPrism
    try {
      const {instance}=await WebAssembly.instantiate(await binary('ftxform.wasm'),{})
      const transform=root.FTTransform.create(instance.exports)
      transformed=transform.pack(bytes)
      if(!transformed)return null
      const back=transform.checked?transform.restore(transformed,bytes.length,parseInt(crc,16))
        :transform.unpack(transformed,bytes.length)
      try {
        if(back.length!==bytes.length||(!transform.checked&&prism.crc32(back)!==crc))throw Error()
        for(let i=0;i<bytes.length;i++)if(back[i]!==bytes[i])throw Error()
      }finally{back.fill(0)}
      packed=encodeZstd(codec,transformed,prewarm||transformed.length>=1048576?18:6)
      if(!packed||packed.length+8>=bytes.length)return null
      const candidate=new Uint8Array(8+packed.length),v=new DataView(candidate.buffer)
      v.setUint32(0,transformed.byteLength)
      v.setUint32(4,parseInt(prism.crc32(transformed),16))
      candidate.set(packed,8)
      return candidate
    }finally{if(transformed)transformed.fill(0);if(packed)packed.fill(0)}
  }
  // FTQ1 sends source blocks first. The ordinary three-slot renderer can
  // still handle a very small compressed part that no longer qualifies for
  // FTQ1. Compare source screens first, then the nominal repair pass. Re-run
  // the comparison at each actual layout before committing a single frame.
  function preferred(plans,bands,part,square=false){
    const {FTPrism:prism,FTRank:rank}=root
    let best,first=Infinity,nominal=Infinity
    for(const p of plans){
      const n=p.bytes.length
      const selected=square?rank?.square:rank
      const coded=part&&selected&&selected.applicable(n)
      const {count,dataCount}=prism.plan(n,coded&&square?2:1)
      const lanes=3*(coded?bands:1)
      const start=Math.ceil(dataCount/lanes),cycle=Math.ceil(count/lanes)
      if(start<first || start===first&&cycle<nominal){
        first=start;nominal=cycle;best=p
      }
    }
    return best
  }
  async function make(data,bytes,frameId,rust,codec,wasZstd,concurrent,defer=false) {
    const ptr=rust.prepared_wire(),len=rust.wire_len()
    if(!ptr||len<32768||ptr+len>rust.memory.buffer.byteLength)return null
    // The desktop always requests a square. Keep older worker callers
    // wire-compatible without offering any selectable display profile.
    if(data.layout!==undefined && data.layout!==4 && data.layout!==1)throw Error('Unsupported optical layout')
    // The desktop starts on the field-tested 173-cell, three-channel
    // square. This is a sender/receiver contract, never a user setting.
    const classic=data.layout===1
    const squareOnly=data.layout===4
    const prism=root.FTPrism,ft=root.FTPipe
    const crc=prism.crc32(bytes),profile=data.profile
    const part=/^FTB4-[0-9a-f]{16}-[0-9a-f]{64}-[0-9a-f]{8}\.part([1-9]|10)$/.exec(data.name)
    const zName=part?data.name.replace('FTB4-','FTB5-Z-'):':Z:'+data.name
    const label64=text=>prism.encodeName(new TextEncoder().encode(text))
    const initial=new Uint8Array(rust.memory.buffer,ptr,len).slice()
    const plans=[{bytes:initial,label:wasZstd?zName:data.name,method:wasZstd?'zstd':len===bytes.length?'raw':'deflate'}]
    function offerZstd(level){
      if(!codec)return
      let packed
      try {
        packed=encodeZstd(codec,bytes,level)
        if(!packed)return
        if(defer){
          const p=rust.input()
          if(!p||p+packed.length>rust.memory.buffer.byteLength)return
          new Uint8Array(rust.memory.buffer,p,packed.length).set(packed)
          if(rust.grid_zstd(packed.length)!==1)return
        }
        plans.push({bytes:packed,label:zName,method:'zstd'})
        packed=null
      }catch{}finally{if(packed)packed.fill(0)}
    }
    if(defer)offerZstd(6)
    if(part&&codec){
      try {
        const other=concurrent&&await concurrent
        // Never accept a stale, truncated or mismatched worker response.
        const b=other?.data
        const matched=other&&other.crc===crc&&other.version===root.FTTransform.version
        const unsuitable=matched&&other.unsuitable===true&&b===undefined
        const frame=matched&&
          b instanceof Uint8Array && b.length>16 && b.length<bytes.length &&
          b.byteOffset===0 && b.byteLength===b.buffer.byteLength && new DataView(b.buffer)
        const candidate=unsuitable ? null : frame && frame.getUint32(0)<bytes.length && frame.getUint32(0)>b.length-8 &&
          frame.getUint32(8,true)===0xfd2fb528 && prism.crc32(b)===other.wireCRC ? b : await prepareCSV(bytes,codec,data.prewarm,crc)
        if(candidate)plans.push({bytes:candidate,label:data.name.replace('FTB4-',root.FTTransform.version===3?'FTB7-C-':'FTB6-C-'),method:'csv'})
      }catch{ /* Keep the already verified DEFLATE/raw/Zstandard plan. */ }
      const best=preferred(plans,classic?1:3,part,squareOnly)
      if(best.method!=='csv' && data.prewarm && best.bytes.length<bytes.length)offerZstd(18)
    }
    let wire,label,algorithm,selected,tx,rankInstance,noRank=false,squareRank=false
    // Plan identity is stable across preflight retries and navigation.
    // A switch of codec or parity family must not contaminate a partial
    // receiver, even if the worker had to fall back for this very part.
    function planId(global){
      const b=new Uint8Array(frameId),v=new DataView(b.buffer,b.byteOffset,8)
      const mode=({raw:1,deflate:2,zstd:3,csv:4})[algorithm]+(global?squareRank?16:8:0)
      v.setUint32(4,v.getUint32(4)^((mode<<24)|wire.length))
      return hex(b)
    }
    async function choose(bands){
      const useSquare=squareOnly&&bands===3
      const rank=useSquare?root.FTRank?.square:root.FTRank
      const pick=preferred(plans,bands,noRank?false:part,useSquare)
      if(selected!==pick||squareRank!==useSquare){
        if(squareRank!==useSquare){squareRank=useSquare;rankInstance=null}
        selected=pick;wire=pick.bytes;label=pick.label;algorithm=pick.method
        let equation
        if(part&&!noRank&&rank&&rank.applicable(wire.length)){
          try{
            if(!rankInstance)rankInstance=await WebAssembly.instantiate(await binary(useSquare?'rank-square.wasm':'rank.wasm'),{})
            equation=rank.encoder(wire,planId(true),rankInstance)
          }catch{
            noRank=!useSquare
            // Re-evaluate at three slots, including smaller non-FTQ1 plans.
            if(bands>1){selected=null;return false}
          }
        }
        tx=ft.sender({id:planId(!!equation),bytes:bytes.length,wire,crc,name:label64(label),profile,capacity:ft.CAPACITY,equation,rankFormat:equation&&useSquare?2:undefined})
      }
      return !!tx.rankCode
    }
    function ready(draw,bands) {
      const first=draw(0)
      for(const p of plans)if(p!==selected)p.bytes.fill(0)
      plans.length=0
      return {plan:{op:'plan',adaptive:true,fastGrid:true,rankCode:!!tx.rankCode,codec:algorithm,wire:wire.length,
          count:tx.count,screens:Math.ceil(tx.screens/bands),firstScreens:Math.ceil(tx.firstScreens/bands),
          side:first.side,...(bands===3?{tiles:true,rows:first.rows}:bands===2?{dual:true,rows:first.rows}:{})},
        draw:order=>order===0&&first.cells.length?first:draw(order)}
    }
    // Probe each multi-region renderer with its first real triplets before
    // publishing a plan. Never switch density or wrap at the screen count
    // after publication. Every lane retains the same rank stream identity.
    function portrait(image,width,height) {
      if(image.side!==width||image.rows!==height||!(image.cells instanceof Uint8Array)||
         image.cells.length!==width*height)throw Error('Invalid optical matrix')
      const map=image.cells
      for(let i=0;i<map.length;i++)if(map[i]>7)throw Error('Invalid optical colour')
      // A borrowed cell map must not transfer the surrounding WASM heap.
      const cells=map.buffer.byteLength===map.length?map:new Uint8Array(map)
      return {side:width,rows:height,cells}
    }
    if(squareOnly){
      if(await choose(3)){
        try {
          if(!root.FTTiles)importScripts('/static/fast-tiles.js')
          const grid=await root.FTTiles.square.init(await binary('ftsq.wasm'))
          return ready(order=>portrait(grid.encode(tx.frame(order*3),tx.frame(order*3+1),
            tx.frame(order*3+2)),212,212),3)
        }catch{ /* Preflight only. The compatible fallback is square too. */ }
      }
    }else if(!classic&&await choose(3)){
      try {
        if(!root.FTTiles)importScripts('/static/fast-tiles.js')
        const tiles=await root.FTTiles.init(await binary('fttiles.wasm'))
        return ready(order=>portrait(tiles.encode(
          tx.frame(order*3),tx.frame(order*3+1),tx.frame(order*3+2)),188,353),3)
      } catch { /* Nothing published. Try the existing six-packet renderer. */ }
    }
    if(!classic&&!squareOnly&&!noRank&&await choose(2)){
      try {
        if(!root.FTBands)importScripts('/static/fast-bands.js')
        const dual=await root.FTBands.init(await binary('ftbands.wasm'))
        return ready(order=>portrait(dual.encode(tx.frame(order*2),tx.frame(order*2+1)),181,317),2)
      } catch { /* Nothing published. Retain the single-grid stream. */ }
    }
    await choose(1)
    const grid=await root.FTGrid.init(await binary('ftgrid.wasm'))
    return ready(order=>{
      const image=grid.encode(tx.frame(order))
      if(image.side!==grid.side||image.cells.length!==grid.side**2)throw Error('Invalid matrix')
      return image
    },1)
  }
async function makeVolume(wire,frameId,header,profile){
    const prism=root.FTPrism,ft=root.FTPipe,id=hex(frameId)
    const [rank,grid]=await Promise.all([
      binary('rank-volume.wasm').then(m=>WebAssembly.instantiate(m,{})),
      binary('ftgrid.wasm').then(m=>root.FTGrid.init(m))
    ])
    const equation=root.FTRank.volume.encoder(wire,id,rank)
    const tx=ft.sender({id,bytes:wire.length,wire,crc:prism.crc32(wire),
      name:prism.encodeName(header),profile,capacity:ft.CAPACITY,equation,rankFormat:3})
    const draw=order=>{
      const image=grid.encode(tx.frame(order))
      if(image.side!==173||image.cells.length!==173*173)throw Error('Invalid optical matrix')
      return {side:173,cells:image.cells}
    }
    const first=draw(0)
    return {plan:{op:'plan',adaptive:true,fastGrid:true,rankCode:true,volume:header[3],codec:'ft8',wire:wire.length,
      count:tx.count,screens:Math.max(2,tx.screens),firstScreens:tx.firstScreens,side:173},
      draw:order=>order===0&&first.cells.length?first:draw(order)}
  }
  root.FTFastSend={make,prepareCSV}
  // Archive extensions share the exact same codec and palette.
  Object.assign(root.FTFastSend,{makeVolume,encodeZstd})
})(self)
