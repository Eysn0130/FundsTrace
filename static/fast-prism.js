'use strict'
// FTF3 binary packets. Keep this module standalone for the local sender.
const FTPrism=(()=>{
  // At 15 MiB the original 24-bit sizes and 16-bit indices still fit.
  const MAX=15*1024*1024, BLOCK=1728, GROUP=24
  const HEADER=25, MAX_NAME=120, PROFILE=34, MAX_PACKET=HEADER+MAX_NAME+PROFILE+BLOCK+4
  const validSize=n=>Number.isInteger(n)&&n>0&&n<=MAX
  const validID=s=>typeof s==='string'&&s.length===16&&/^[a-f0-9]+$/.test(s)
  const validCRC=s=>typeof s==='string'&&s.length===8&&/^[a-f0-9]+$/.test(s)
  const hex=n=>('00000000'+n.toString(16)).slice(-8)
  const table=new Uint32Array(256)
  for(let i=0;i<256;i++){
    let v=i
    for(let j=0;j<8;j++)v=(v>>>1)^((v&1)?0xedb88320:0)
    table[i]=v
  }

  // The portable implementation also runs in the self-contained sender.
  // All packet layers still check the exact original bytes independently.
  const slices=new Uint32Array(8*256)
  slices.set(table)
  for(let i=256;i<slices.length;i++){
    const n=slices[i-256]
    slices[i]=(n>>>8)^table[n&255]
  }
  function portableCRC(data){
    let crc=0xffffffff,i=0
    const len=data.length
    if(typeof data==='string'){
      for(;i<len;i++)crc=(crc>>>8)^table[(crc^data.charCodeAt(i))&255]
    }else{
      if(len>=32 && ArrayBuffer.isView(data) && data.BYTES_PER_ELEMENT===1){
        const v=new DataView(data.buffer,data.byteOffset,data.byteLength),t=slices
        for(;i<=len-8;i+=8){
          const a=crc^v.getUint32(i,true),b=v.getUint32(i+4,true)
          crc=t[1792+(a&255)]^t[1536+((a>>>8)&255)]^t[1280+((a>>>16)&255)]^t[1024+(a>>>24)]^
              t[768+(b&255)]^t[512+((b>>>8)&255)]^t[256+((b>>>16)&255)]^t[b>>>24]
        }
      }
      for(;i<len;i++)crc=(crc>>>8)^table[(crc^data[i])&255]
    }
    return hex((crc^0xffffffff)>>>0)
  }

  // Only the continuous receiver asks for the optional accelerator. No
  // asynchronous work and no module swap in the middle of parsing a slot.
  let accelerated,loading
  const capacity=2048,tag=4294967296
  function bindCRC(module){
    const e=(module.instance||module).exports
    if(e.slot_size()!==capacity)return
    const p=e.workspace(),memory=e.memory.buffer
    if(!Number.isInteger(p)||p<1||p+capacity>memory.byteLength||
       e.checksum(capacity+1)!==0||e.memory.buffer!==memory)return
    const view=new Uint8Array(memory,p,capacity)
    // Reject echo stubs and detached or stale copies. Test a short tail
    // and every byte of the largest slot before exposing the fast path.
    view.set([49,50,51,52,53,54,55,56,57])
    if(e.checksum(9)!==tag+0xcbf43926||view[0]||view[8])return
    view.fill(211)
    const expected=parseInt(portableCRC(view),16)
    if(e.checksum(capacity)!==tag+expected||view[capacity-1]||e.memory.buffer!==memory)return
    return function digest(data){
      if(memory!==e.memory.buffer||!view.length||data.buffer===memory)return null
      try{
        view.set(data)
        const n=e.checksum(data.length)
        if(Number.isSafeInteger(n)&&n>=tag&&n<tag*2&&memory===e.memory.buffer&&
           !view[0]&&!view[data.length-1])return hex(n-tag)
      }catch{}
      try{view.fill(0)}catch{}
      return null
    }
  }
  function preloadCRC(host){
    if(!host)return
    if(!loading){
      let timer
      loading=Promise.race([
        Promise.resolve().then(()=>host.instantiate('vendor/wire-crc.wasm',{})),
        new Promise(done=>{timer=setTimeout(()=>done(null),750)})
      ]).then(m=>{
        if(m)accelerated=bindCRC(m)
        return !!accelerated
      }).catch(()=>false).finally(()=>clearTimeout(timer))
    }
    return loading
  }
  function crc32(data){
    if(accelerated&&data.length>=128&&data.length<=capacity&&data instanceof Uint8Array){
      const value=accelerated(data)
      if(value!==null)return value
      accelerated=null
    }
    return portableCRC(data)
  }

  // Standard, padded Base64 only. No platform codec or stringified binary.
  const alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
  const values=new Int16Array(128).fill(-1)
  for(let i=0;i<64;i++)values[alphabet.charCodeAt(i)]=i
  function decode(s,limit){
    if(typeof s!=='string'||!s.length||s.length%4||s.length>4*Math.ceil(limit/3))return null
    const pad=s.endsWith('==')?2:s.endsWith('=')?1:0
    const length=s.length/4*3-pad
    if(length>limit)return null
    const out=new Uint8Array(length)
    let bits=0,acc=0,pos=0
    for(let i=0;i<s.length-pad;i++){
      const v=values[s.charCodeAt(i)]
      if(!(v>=0))return null
      acc=(acc<<6)|v
      bits+=6
      if(bits>=8){bits-=8;out[pos++]=(acc>>>bits)&255}
    }
    return acc&((1<<bits)-1)?null:out
  }
  function encodeName(raw){
    let bits=0,acc=0,s=''
    for(let i=0;i<raw.length;i++){
      acc=(acc<<8)|raw[i]
      bits+=8
      while(bits>=6){bits-=6;s+=alphabet[(acc>>>bits)&63]}
    }
    if(bits)s+=alphabet[(acc<<(6-bits))&63]
    while(s.length%4)s+='='
    return s
  }

  // Spread the last stripe over all groups. Group sizes differ by at most
  // one data block. A full group has 24 data and six Cauchy repair rows.
  function shape(n,unit=BLOCK){
    if(!validSize(n))throw Error('文件长度无效')
    const dataCount=Math.ceil(n/unit),groups=Math.ceil(dataCount/GROUP)
    const base=Math.floor(dataCount/groups),extra=dataCount%groups
    const parity=dataCount===1?0:Math.max(2,Math.ceil(dataCount/(groups*4)))
    const count=dataCount+groups*parity
    // Rotate successive rounds when the stripe count would lock the same
    // groups to a repeating camera cadence. Keep triplets distinct at wraps.
    let step=0
    if(groups>=3){
      while(step<Math.max(1,groups-3)){
        const span=groups-step
        if(span%2&&span%3&&span%5&&span%7&&span%11)break
        step++
      }
    }
    return {n,dataCount,count,groups,base,extra,parity,step}
  }
  function plan(n,format=1){
    if(format!==1&&format!==2)throw Error('不支持的光传协议')
    const {count,dataCount}=shape(n,format===2?1024:BLOCK)
    return {count,dataCount}
  }
  function position(layout,index){
    const {n,count,groups,base,extra,parity,step}=layout
    if(!Number.isInteger(index)||index<0||index>=count)return null
    // The screen presents t, t+ceil(count/3), t+2*ceil(count/3). Interleave
    // in presentation order; the last lane may end two screen ticks early.
    const period=Math.ceil(count/3)
    const t=index%period,channel=Math.floor(index/period)
    const serial=groups===1?index:2*t+Math.min(t,count-2*period)+channel
    const round=Math.floor(serial/groups)
    // End at rotation zero: a partial last round serves groups [0, extra).
    const group=(serial+((round-base-parity)*step%groups)+groups)%groups
    const first=base*group+Math.min(group,extra)
    const k=base+Number(group<extra)
    const length=round<k?Math.min(BLOCK,n-(first+round)*BLOCK):BLOCK
    return {group,first,k,round,length}
  }

  // GF(256), polynomial 0x11d. The Cauchy matrix 1/(x XOR y) uses disjoint
  // field elements for columns [0,23] and repair rows [24,255]. FTF3
  // still uses only [24,29]. The extra rows exist only in binary FTP1.
  const FAST_ROWS=256-GROUP
  const fastPackets=new WeakMap()
  function repairPosition(layout,group,row){
    const {base,extra,groups,parity}=layout
    if(!parity||!Number.isInteger(group)||group<0||group>=groups||
       !Number.isInteger(row)||row<parity||row>=FAST_ROWS)return null
    const first=base*group+Math.min(group,extra),k=base+Number(group<extra)
    return {group,first,k,round:k+row,length:BLOCK}
  }
  // The scheduler obtains the exact same layout as the legacy sender.
  function fastStripes(n){
    const layout=shape(n),{count,groups,base,extra,parity}=layout
    const offsets=new Uint16Array(groups+1),indices=new Uint16Array(count)
    for(let i=0;i<=groups;i++)offsets[i]=i*(base+parity)+Math.min(i,extra)
    for(let i=0;i<count;i++){
      const {group,round}=position(layout,i)
      indices[offsets[group]+round]=i
    }
    return {...layout,offsets,indices}
  }
  const exp=new Uint8Array(510),log=new Uint8Array(256)
  for(let i=0,v=1;i<255;i++){
    exp[i]=exp[i+255]=v
    log[v]=i
    v<<=1
    if(v&256)v^=0x11d
  }
  const inv=a=>exp[255-log[a]]
  const coefficient=(row,column)=>inv((GROUP+row)^column)
  const products=[]
  function times(scalar){
    if(!products[scalar]){
      const row=products[scalar]=new Uint8Array(256)
      for(let i=1;i<256;i++)row[i]=exp[log[scalar]+log[i]]
    }
    return products[scalar]
  }
  function add(to,from,factor){
    if(!factor)return
    const t=times(factor)
    for(let i=0;i<from.length;i++)to[i]^=t[from[i]]
  }
  function scale(row,factor){
    const t=times(factor)
    for(let i=0;i<row.length;i++)row[i]=t[row[i]]
  }
  const block=(wire,i)=>wire.subarray(BLOCK*i,BLOCK*(i+1))
  const write24=(v,at,n)=>{v.setUint8(at,n>>>16);v.setUint16(at+1,n&65535)}
  const read24=(v,at)=>v.getUint8(at)*65536+v.getUint16(at+1)

  // Big endian: FTF3 | id:8 | original:3 | wire:3 | index:2 | file CRC:4
  // | name length:1 | name bytes | data or repair bytes | packet CRC:4.
  function sender({id,bytes,wire,crc,name}){
    const title=decode(name,MAX_NAME)
    if(!(wire instanceof Uint8Array)||!validSize(bytes)||!validSize(wire.length)||wire.length>bytes||
       !validID(id)||!validCRC(crc)||!title)throw Error('无效的文件')
    const layout=shape(wire.length)
    const head=new Uint8Array(HEADER+title.length)
    const h=new DataView(head.buffer)
    head.set([70,84,70,51])
    h.setUint32(4,parseInt(id.slice(0,8),16))
    h.setUint32(8,parseInt(id.slice(8),16))
    write24(h,12,bytes)
    write24(h,15,wire.length)
    h.setUint32(20,parseInt(crc,16))
    head[24]=title.length
    head.set(title,HEADER)
    function render(pos,index,fast){
      if(!pos)throw Error('无效的帧号')
      const {round,first,k,length}=pos
      const raw=new Uint8Array(head.length+length+4)
      raw.set(head)
      // Fast-only FTR | row element (24+row) | same metadata, with group
      // at offset 18 instead of an FTF3 index. Both checksums cover the tag.
      if(fast){raw[2]=82;raw[3]=GROUP+round-k}
      const v=new DataView(raw.buffer)
      v.setUint16(18,index)
      const body=raw.subarray(head.length,-4)
      if(round<k)body.set(block(wire,first+round))
      else for(let j=0;j<k;j++)add(body,block(wire,first+j),coefficient(round-k,j))
      v.setUint32(raw.length-4,parseInt(crc32(raw.subarray(0,-4)),16))
      return raw
    }
    return {
      count:layout.count,
      frame(index){return render(position(layout,index),index,false)},
      repair(group,row){return render(repairPosition(layout,group,row),group,true)}
    }
  }
  function parse(text){
    if(typeof text!=='string'||text.length>5+4*Math.ceil(MAX_PACKET/3)||!text.startsWith('FTF3:'))return null
    return parseRaw(decode(text.slice(5),MAX_PACKET))
  }
  function parseRaw(raw,allowFast=false){
    if(!(raw instanceof Uint8Array)||raw.length<HEADER+6||raw.length>MAX_PACKET||
       raw[0]!==70||raw[1]!==84)return null
    const fast=allowFast===true&&raw[2]===82
    const rank=allowFast===true&&raw[2]===81&&(raw[3]===1||raw[3]===2||raw[3]===3)
    const square=rank&&raw[3]===2
    if(!rank&&!fast&&(raw[2]!==70||raw[3]!==51))return null
    const v=new DataView(raw.buffer,raw.byteOffset,raw.byteLength)
    const bytes=read24(v,12),wireBytes=read24(v,15),field=v.getUint16(18)&0x7fff,nameLen=raw[24]
    if(!validSize(bytes)||!validSize(wireBytes)||wireBytes>bytes||!nameLen||nameLen>MAX_NAME)return null
    const layout=shape(wireBytes,square?1024:BLOCK)
    // The high bit is unused by all supported packet counts. Older
    // receivers reject the flagged index instead of saving shifted data.
    const tagged=(raw[18]&128)!==0
    const row=raw[3]-GROUP
    const index=fast?layout.count+field*FAST_ROWS+row:field
    const volume=rank&&raw[3]===3
    if(volume&&(wireBytes!==bytes||nameLen!==120||raw[25]!==70||raw[26]!==84||raw[27]!==56))return null
    if(rank && !volume && (wireBytes<32768||layout.dataCount>(square?1984:1152)))return null
    const pos=rank?{length:square?1024:BLOCK}:fast?repairPosition(layout,field,row):position(layout,field)
    const nameEnd=HEADER+nameLen,start=nameEnd+(tagged?PROFILE:0)
    if(!pos||raw.length!==start+pos.length+4||
        crc32(raw.subarray(0,-4))!==hex(v.getUint32(raw.length-4)))return null
    const packet={version:3,id:hex(v.getUint32(4))+hex(v.getUint32(8)),bytes,wireBytes,index,
      checksum:hex(v.getUint32(20)),name:encodeName(raw.subarray(HEADER,nameEnd)),
      ...(tagged ? {profile:encodeName(raw.subarray(nameEnd,start)).slice(0,46).replace(/\+/g,'-').replace(/\//g,'_')} : {}),
      data:new Uint8Array(raw.subarray(start,-4)),count:layout.count}
    if(rank)packet.rankCode=true
    if(square||volume)packet.rankFormat=volume?3:2
    if(fast){
      packet.fastRepair=true
      fastPackets.set(packet,index)
    }
    return packet
  }

  // Solve only the missing columns (legacy 6x6, fast <=24x24). Buffers become
  // the right-hand sides. Received packets are never mutated.
  function solve(matrix,rows){
    for(let i=0;i<rows.length;i++){
      const pivot=matrix[i][i]
      if(!pivot)throw Error('修复帧无效')
      const factor=inv(pivot)
      scale(matrix[i],factor)
      scale(rows[i],factor)
      for(let j=0;j<rows.length;j++)if(j!==i){
        const multiple=matrix[j][i]
        add(matrix[j],matrix[i],multiple)
        add(rows[j],rows[i],multiple)
      }
    }
  }
  function receiver(first){
    const {id,bytes,wireBytes,checksum,name,profile}=first
    if(first.rankCode||first.version!==3||!validSize(bytes)||!validSize(wireBytes)||wireBytes>bytes||
        !validID(id)||!validCRC(checksum)||!decode(name,MAX_NAME))throw Error('无效的文件')
    const layout=shape(wireBytes)
    const wire=new Uint8Array(wireBytes),seen=new Uint8Array(layout.dataCount)
    const pending=new Array(layout.groups)
    let received=0,acceptedPackets=0
    function put(i,source){
      const dest=block(wire,i)
      dest.set(source.subarray(0,dest.length))
      seen[i]=1
      received+=dest.length
    }
    function finishGroup(group,first,k,repairs){
      const absent=[],known=[]
      for(let j=0;j<k;j++)(seen[first+j]?known:absent).push(j)
      if(!absent.length){pending[group]=null;return}
      if(!repairs||absent.length>repairs.count)return
      const matrix=[],rows=[]
      for(let i=0;i<repairs.parts.length&&rows.length<absent.length;i++){
        const row=repairs.parts[i]
        if(!row)continue
        for(const j of known)add(row,block(wire,first+j),coefficient(i,j))
        matrix.push(new Uint8Array(absent.map(j=>coefficient(i,j))))
        rows.push(row)
      }
      solve(matrix,rows)
      for(let j=0;j<absent.length;j++)put(first+absent[j],rows[j])
      pending[group]=null
    }
    return {accept(f){
      if(!f||f.rankCode||f.version!==3||f.profile!==profile||f.id!==id||f.bytes!==bytes||f.wireBytes!==wireBytes||
          f.checksum!==checksum||f.name!==name||f.count!==layout.count)throw Error('文件信息不一致')
      const logical=f.index-layout.count
      const pos=f.fastRepair===true ?
        (fastPackets.has(f)&&fastPackets.get(f)===f.index&&repairPosition(layout,Math.floor(logical/FAST_ROWS),logical%FAST_ROWS)) :
        position(layout,f.index)
      if(!pos||!(f.data instanceof Uint8Array)||f.data.length!==pos.length)throw Error('无效的分片')
      const {group,first,k,round}=pos
      let repairs=pending[group]
      if(repairs!==null){
        if(round<k){
          if(!seen[first+round]){
            acceptedPackets++
            put(first+round,f.data)
            finishGroup(group,first,k,repairs)
          }
        }else{
          if(!repairs)repairs=pending[group]={count:0,parts:[]}
          if(!repairs.parts[round-k]){
            repairs.parts[round-k]=new Uint8Array(f.data)
            acceptedPackets++
            repairs.count++
            finishGroup(group,first,k,repairs)
          }
        }
      }
      // The caller inflates the wire, if needed, before checking the file CRC.
      const result={received,wire:received===wireBytes?wire:null}
      // Expose independent contributions without changing the enumerable
      // fields of a legacy result (received stays actual recovered bytes).
      Object.defineProperty(result,'acceptedPackets',{value:acceptedPackets})
      return result
    }}
  }
  return {MAX,BLOCK,crc32,preloadCRC,plan,sender,parse,receiver,decode,encodeName,parseRaw,FAST_ROWS,fastStripes}
})()
self.FTPrism=FTPrism
