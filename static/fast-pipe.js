'use strict'
// Read-only optical framing. One independently checked FTF3 packet per physical
// codeword. Never treat a payload as a URL, ticket, or device command.
;(function (root,create) {
  if(root && root.FTPrism) {
    root.FTPipe=create(root.FTPrism)
    if(typeof module==='object' && module.exports)module.exports=root.FTPipe
  } else if(typeof module==='object' && module.exports) {
    module.exports=create(require('./prism'))
  } else throw Error('FTPrism required')
})(typeof self==='object'?self:null,function (prism) {
  const SLOT=2048, CAPACITY=3*SLOT, MAX_LANES=4, MAX_PACKET=1911, HEAD=12
  const invalid=()=>Error('光学传输帧无效')
  const validHex=(s,n)=>typeof s==='string' && s.length===n && /^[0-9a-f]+$/.test(s)
  function bytesOf(value){
    if(ArrayBuffer.isView(value)){
      if(value.BYTES_PER_ELEMENT!==1)return null
      return new Uint8Array(value.buffer,value.byteOffset,value.byteLength)
    }
    try {
      const n=Object.getOwnPropertyDescriptor(ArrayBuffer.prototype,'byteLength').get.call(value)
      return new Uint8Array(value,0,n)
    } catch {return null}
  }
  function lanesFor(size){
    if(!Number.isInteger(size)||size<SLOT||size>MAX_LANES*SLOT||size%SLOT)throw invalid()
    return size/SLOT
  }
  function crc(a){return parseInt(prism.crc32(a),16)>>>0}
  function view(a){return new DataView(a.buffer,a.byteOffset,a.byteLength)}
  // Big-endian FTP1 | packet length : u16 | FTF3 index or FTR group : u16 |
  // screen ordinal : u32 | FTF3 | zero fill | CRC32 of [0,2044).
  // An FTF3 packet retains its own independent CRC32.
  function put(out,at,raw,order) {
    const slot=out.subarray(at,at+SLOT),h=view(slot)
    h.setUint32(0,0x46545031)
    h.setUint16(4,raw.length)
    h.setUint16(6,view(raw).getUint16(18)&32767)
    h.setUint32(8,order>>>0)
    slot.set(raw,HEAD)
    h.setUint32(SLOT-4,crc(slot.subarray(0,SLOT-4)))
  }
  function decode(raw){
    if(!raw||raw.length<31||raw.length>MAX_PACKET)return null
    return prism.parseRaw(raw,true)
  }
  function same(f,g){
    return f.version===3&&g.version===3&&!!f.rankCode===!!g.rankCode&&f.rankFormat===g.rankFormat&&f.id===g.id&&f.bytes===g.bytes&&
      f.wireBytes===g.wireBytes&&f.name===g.name&&f.profile===g.profile&&
      f.checksum===g.checksum&&f.count===g.count
  }
  function equal(a,b){
    if(a.length!==b.length)return false
    for(let i=0;i<a.length;i++)if(a[i]!==b[i])return false
    return true
  }
  function validOrder(n){if(!Number.isSafeInteger(n)||n<0)throw invalid()}
  function pack(packets,capacity=CAPACITY,order=0){
    const lanes=lanesFor(capacity)
    validOrder(order)
    if(!Array.isArray(packets)||!packets.length||packets.length>lanes)throw invalid()
    const out=new Uint8Array(capacity)
    let first
    for(let i=0;i<packets.length;i++){
      const raw=bytesOf(packets[i]),frame=decode(raw)
      if(!frame||(first&&!same(first,frame)))throw invalid()
      if(!first)first=frame
      put(out,i*SLOT,raw,order)
    }
    return out
  }
  // Single slots and complete arrays are both legal. Recover surviving slots
  // of the same packet family even if a rolling exposure spans two ordinals.
  // If no family has been selected, reject an ambiguous mixed-file exposure.
  function parse(buffer,expected){
    try {
      const bytes=bytesOf(buffer)
      if(!bytes)return []
      const lanes=lanesFor(bytes.length),out=[]
      const desired=typeof expected==='string'?expected:expected&&expected.id
      if(expected!=null&&!validHex(desired,16))return []
      for(let i=0;i<lanes;i++){
        const at=i*SLOT,s=bytes.subarray(at,at+SLOT),h=view(s)
        if(h.getUint32(0)!==0x46545031)continue
        const n=h.getUint16(4)
        if(n<31||n>MAX_PACKET||h.getUint32(SLOT-4)!==crc(s.subarray(0,SLOT-4)))continue
        const f=decode(s.subarray(HEAD,HEAD+n))
        if(!f||(desired&&f.id!==desired))continue
        if(h.getUint16(6)!==(f.fastRepair?Math.floor((f.index-f.count)/prism.FAST_ROWS):f.index))continue
        if(expected&&typeof expected==='object'&&!same(f,expected))continue
        if(out.length&&!same(f,out[0]))return []
        // This field belongs to a CRC-checked slot. Never use it to
        // accept or drop a packet: two exposures may share one image.
        if(f.rankCode)f.displayOrder=h.getUint32(8)
        const duplicate=out.find(v=>v.index===f.index)
        if(duplicate){
          if(!equal(f.data,duplicate.data))return []
        }else out.push(f)
      }
      return out
    }catch{return []}
  }
  function schedule(wireLength,lanes,seed,incremental){
    const {groups,parity,offsets,indices,count,dataCount,base,extra}=prism.fastStripes(wireLength)
    const screens=Math.ceil(count/lanes),order=new Uint16Array(screens*lanes)
    const permutation=new Uint16Array(count)
    const waves=prism.FAST_ROWS-parity
    const fresh=incremental&&parity>0?Math.floor(waves*groups/lanes):0
    const cycle=screens+fresh
    let cached=-1
    function shuffler(pass){
      let state=(seed^Math.imul(pass+1,0x9e3779b1)^Math.floor(pass/4294967296))>>>0
      function random(n){
        state=(state+0x6d2b79f5)|0
        let x=Math.imul(state^(state>>>15),state|1)
        x^=x+Math.imul(x^(x>>>7),x|61)
        return Math.floor(((x^(x>>>14))>>>0)*(n/4294967296))
      }
      return function shuffle(a,start,end,stride=1){
        for(let k=Math.floor((end-start-1)/stride);k>0;k--){
          const i=start+k*stride,j=start+random(k+1)*stride,t=a[i];a[i]=a[j];a[j]=t
        }
      }
    }
    // Every G consecutive slots of a complete sweep cover all G groups.
    // Every G screens of a band cover every group once IN EACH lane too.
    // Row r normally shifts the lane by G mod lanes. For non-coprime sizes
    // rotate one column at each return to the same residue class.
    let gcd=groups,divisor=lanes
    while(divisor){const remainder=gcd%divisor;gcd=divisor;divisor=remainder}
    const period=lanes/gcd,bandSize=groups*lanes
    const ring=new Uint16Array(groups),band=new Uint16Array(bandSize)
    function fillBand(shuffle,partialRow=-1){
      for(let g=0;g<groups;g++)ring[g]=g
      if(partialRow<0)shuffle(ring,0,groups)
      else {shuffle(ring,0,extra);shuffle(ring,extra,groups)}
      const anchor=partialRow<0?0:Math.floor(partialRow/period)
      for(let row=0;row<lanes;row++){
        const start=row*groups,end=start+groups,shift=groups+Math.floor(row/period)-anchor
        for(let i=0;i<groups;i++)band[start+i]=ring[(i+shift)%groups]
        // Preserve the colour assignment while dephasing periodic misses.
        const stop=row===partialRow?start+extra:end
        for(let i=0;i<lanes;i++)shuffle(band,start+i,stop,lanes)
      }
    }
    function round(pass){
      const shuffle=shuffler(pass)
      permutation.set(indices)
      for(let i=0;i<groups;i++){
        const a=offsets[i],b=offsets[i+1]
        if(!pass){
          shuffle(permutation,a,b-parity)
          shuffle(permutation,b-parity,b)
        }else shuffle(permutation,a,b)
      }
      let at=0
      function stripes(rows,partial,tail){
        for(let row=0;row<rows+Number(partial);row++){
          if(row%lanes===0)fillBand(shuffle,partial&&row+lanes>rows?rows-row:-1)
          const start=(row%lanes)*groups,n=row===rows?extra:groups
          for(let j=0;j<n;j++){
            const i=band[start+j]
            order[at++]=permutation[tail?offsets[i+1]-parity+row:offsets[i]+row]
          }
        }
      }
      stripes(base+(pass?parity:0),extra>0,false)
      if(!pass)stripes(parity,false,true)
      if(at!==count)throw invalid()
      for(let i=count;i<order.length;i++)order[i]=order[(i-count)%count]
      cached=pass
      lastBand=-1
    }
    // Each repair wave supplies a fresh independent row for every group.
    // Keep random access deterministic and bounded to one cached band.
    let lastBand=-1
    function slots(n){
      validOrder(n)
      const pass=Math.floor(n/cycle),tick=n%cycle
      if(tick<screens){
        if(pass!==cached)round(pass)
        const at=tick*lanes
        return order.slice(at,at+lanes)
      }
      const out=new Uint32Array(lanes)
      const offset=tick-screens,key=pass*waves+Math.floor(offset/groups)
      if(lastBand!==key){
        const second=Math.floor(offset/groups)%2
        fillBand(shuffler(key-second+0x514a))
        // Spread each lane over both phases of an every-other-screen
        // camera. On odd-sized bands the start tick itself flips phase.
        if(second){
          const shuffle=shuffler(key+0x514a)
          for(let r=0;r<lanes;r++){
            const start=r*groups,end=start+groups
            for(let i=start;i<start+lanes;i++){
              if(!(groups%2))for(let j=i;j+lanes<end;j+=2*lanes){
                const tmp=band[j];band[j]=band[j+lanes];band[j+lanes]=tmp
              }
              shuffle(band,i,end,2*lanes)
              shuffle(band,i+lanes,end,2*lanes)
            }
          }
        }
        lastBand=key
      }
      for(let i=0;i<lanes;i++){
        const at=offset*lanes+i,wave=Math.floor(at/groups)
        out[i]=count+band[at%bandSize]*prism.FAST_ROWS+parity+wave
      }
      return out
    }
    return {count,dataCount,screens,lanes,firstScreens:Math.ceil(dataCount/lanes),cycle,slots}
  }
  function withProfile(raw,profile){
    if(!profile)return raw
    const at=25+raw[24],out=new Uint8Array(raw.length+34)
    out.set(raw.subarray(0,at));out[18]|=128
    out.set(profile,at)
    out.set(raw.subarray(at,-4),at+34)
    view(out).setUint32(out.length-4,crc(out.subarray(0,-4)))
    return out
  }
  function sender(options){
    const {id,bytes,wire,crc:checksum,name,profile,capacity=CAPACITY}=options
    const lanes=lanesFor(capacity)
    const source=bytesOf(wire),tag=profile==null?null:bytesOf(profile)
    if(!source||(profile!=null&&(!tag||tag.length!==34)))throw invalid()
    const label=tag&&tag.slice()
    if(options.rankFormat!==undefined && (![2,3].includes(options.rankFormat)||typeof options.equation!=='function'))throw invalid()
    const base=prism.sender({id,bytes,wire:source,crc:checksum,name})
    // FTQ1 uses a fixed-size systematic source block followed by whole-part
    // repair rows. Vary lane assignment over the 32768-slot wrap.
    if(options.equation){
      const format=options.rankFormat||1,block=format===2?1024:prism.BLOCK
      const {count,dataCount:k}=prism.plan(source.length,format===3?1:format)
      if(format===3){
        if(bytes!==source.length||name.length!==160||!name.startsWith('RlQ4'))throw invalid()
      }else if(k>(format===2?1984:1152)||source.length<32768)throw invalid()
      const header=base.frame(0),start=25+header[24]
      const slots=n=>{
        validOrder(n)
        const first=(n%32768)*lanes
        return Array.from({length:lanes},(_,i)=>(first+i)%32768)
      }
      const frame=n=>{
        const out=new Uint8Array(capacity),keys=slots(n)
        for(let j=0;j<lanes;j++){
          const raw=new Uint8Array(start+block+4),v=view(raw)
          raw.set(header.subarray(0,start));raw[2]=81;raw[3]=format
          v.setUint16(18,keys[j])
          const body=options.equation(keys[j])
          if(body.length!==block)throw invalid()
          raw.set(body,start)
          v.setUint32(raw.length-4,crc(raw.subarray(0,-4)))
          put(out,j*SLOT,withProfile(raw,label),n)
        }
        return out
      }
      return {count,dataCount:k,screens:Math.ceil(count/lanes),firstScreens:Math.ceil(k/lanes),
        capacity,lanes,cycle:32768,rankCode:true,slots,frame}
    }
    const sequence=schedule(source.length,lanes,parseInt(id.slice(0,8),16)^parseInt(id.slice(8),16),options.incremental!==false)
    if(sequence.count!==base.count)throw invalid()
    function frame(order){
      const out=new Uint8Array(capacity)
      const indexes=sequence.slots(order)
      for(let i=0;i<lanes;i++){
        const extra=indexes[i]-sequence.count
        const raw=extra<0?base.frame(indexes[i]):base.repair(Math.floor(extra/prism.FAST_ROWS),extra%prism.FAST_ROWS)
        put(out,i*SLOT,withProfile(raw,label),order)
      }
      return out
    }
    return {...sequence,capacity,frame}
  }
  return {SLOT,CAPACITY,pack,parse,sender}
})
