// Two independently protected FTQ1 groups in one physical exposure.
// Never combine identities, synthesize a missing slot or dispatch a ticket.
;(function(root,create){
  if(root&&root.FTPipe)root.FTBands=create(root.FTPipe)
  if(typeof module==='object'&&module.exports)module.exports=create(require('./fast-pipe'))
})(typeof self==='object'?self:null,function(pipe){
  'use strict'
  const side=181,rows=317,group=6144,cap=group*2,sensorMax=1920*1080
  const bad=()=>Error('双区光传模块不可用')
  function validBand(bytes,mask,band){
    const packets=pipe.parse(bytes)
    if(!packets.length||packets.length!==[0,1,1,2,1,2,2,3][mask])return []
    let lanes=0
    for(const p of packets){
      if(!p.rankCode||p.rankFormat!==undefined||!Number.isSafeInteger(p.displayOrder)||
         (p.displayOrder&1)!==band||p.displayOrder!==packets[0].displayOrder)return []
      const lane=(p.index-3*p.displayOrder)&32767
      if(lane>2)return []
      lanes|=1<<lane
    }
    return lanes===mask?packets:[]
  }
  function open(module){
    const e=(module.instance||module).exports
    if(!e||!e.memory||e.init()!==0x46544732||e.width()!==side||e.height()!==rows||
       e.decode(1,1)!==0||e.encode(cap-1)!==0)throw bad()
    const mem=e.memory.buffer,ranges=[]
    function region(p,n){
      if(!Number.isSafeInteger(p)||p<=0||p+n>mem.byteLength||ranges.some(([a,b])=>p<b&&a<p+n))throw bad()
      ranges.push([p,p+n]);return new Uint8Array(mem,p,n)
    }
    const input=region(e.input(),cap),cells=region(e.cells(),side*rows),view=region(e.image(),sensorMax*4)
    // Save the empty optical layout only. A reset erases the previous
    // payload but must retain finder patterns, quiet zone and pilots.
    const cleanLayout=cells.slice()
    const points=new Float32Array(mem,region(e.points(),32).byteOffset,8)
    function encode(a,b){
      if(!ArrayBuffer.isView(a)||a.BYTES_PER_ELEMENT!==1||a.byteLength!==group||
        !ArrayBuffer.isView(b)||b.BYTES_PER_ELEMENT!==1||b.byteLength!==group)throw bad()
      try{
        input.set(a);input.set(b,group)
        if(e.encode(cap)!==side*rows)throw bad()
        return {side,rows,cells:cells.slice()}
      }finally{input.fill(0)}
    }
    let allowSkip=false,repeated=false
    function decode(rgba,width,height){
      const skip=allowSkip
      allowSkip=repeated=false
      if(!Number.isSafeInteger(width)||!Number.isSafeInteger(height)||width<250||height<250||
         width>4096||height>4096||width*height>sensorMax||!rgba||rgba.byteLength!==width*height*4)return null
      const raw=ArrayBuffer.isView(rgba)?new Uint8Array(rgba.buffer,rgba.byteOffset,rgba.byteLength):new Uint8Array(rgba)
      if(raw.length!==width*height*4)return null
      view.set(raw)
      const mask=skip?e.after_full(width,height):e.decode(width,height)
      if(skip&&mask===64){repeated=true;return null}
      if(!Number.isInteger(mask)||mask<1||mask>63||e.length()!==cap)return null
      const masks=[mask&7,mask>>3],packets=[]
      for(let i=0;i<2;i++){
        if(!masks[i])continue
        const rows=validBand(input.slice(i*group,(i+1)*group),masks[i],i)
        if(!rows.length){masks[i]=0;continue}
        const a=packets[0],b=rows[0]
        if(a&&(a.id!==b.id||a.name!==b.name||a.profile!==b.profile||a.bytes!==b.bytes||
           a.wireBytes!==b.wireBytes||a.checksum!==b.checksum||a.count!==b.count))return null
        packets.push(...rows)
      }
      if(!packets.length||!points.every(Number.isFinite))return null
      const codeWidth=Math.round((Math.hypot(points[2]-points[0],points[3]-points[1])+
        Math.hypot(points[6]-points[4],points[7]-points[5]))*side/(2*(side-21)))
      allowSkip=packets.length===6&&packets[0].displayOrder+1===packets[3].displayOrder
      return {packets,masks,points:Array.from(points),codeWidth}
    }
    return {side,rows,encode,decode,get repeated(){return repeated},reset(){allowSkip=repeated=false;e.reset();input.fill(0);view.fill(0);cells.set(cleanLayout)}}
  }
  async function init(source='vendor/ftbands.wasm'){
    if(source&&source.exports)return open(source)
    const host=typeof WXWebAssembly!=='undefined'?WXWebAssembly:WebAssembly
    return open(await host.instantiate(source,{}))
  }
  return {init}
})
