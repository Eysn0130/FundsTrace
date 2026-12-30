// FTGrid 1. Keep this wrapper identical on the desktop and the phone.
;(function(root){
  'use strict'
  const side=173,capacity=6144,maxPixels=1920*1080
  const invalid=()=>Error('FTGrid optical codec unavailable')
  function bytesOf(v) {
    if (ArrayBuffer.isView(v))return new Uint8Array(v.buffer,v.byteOffset,v.byteLength)
    if (v instanceof ArrayBuffer)return new Uint8Array(v)
    throw TypeError('FTGrid expects binary bytes')
  }
  function bind(instance) {
    const e=instance&&instance.exports
    if(!e||!e.memory||!['init','input','cells','image','points','length','encode','decode','reset']
      .every(k=>typeof e[k]==='function')||e.init()!==0x46544731)throw invalid()
    const mem=e.memory.buffer
    if(!mem||!Number.isInteger(mem.byteLength))throw invalid()
    const ranges=[]
    function region(ptr,n){
      if(!Number.isInteger(ptr)||ptr<=0||ptr+n>mem.byteLength||
        ranges.some(([start,end])=>ptr<end&&ptr+n>start))throw invalid()
      ranges.push([ptr,ptr+n])
      return new Uint8Array(mem,ptr,n)
    }
    const data=region(e.input(),capacity),grid=region(e.cells(),side*side),
      image=region(e.image(),4*maxPixels),pointBytes=region(e.points(),32)
    if(pointBytes.byteOffset%4||e.encode(0)!==0||e.encode(capacity+1)!==0||e.decode(0,0)!==0)throw invalid()
    const pts=new Float32Array(mem,pointBytes.byteOffset,8)
    function encode(value){
      const src=bytesOf(value)
      if(!src.length||src.length>capacity)throw RangeError('FTGrid capacity is 6144 bytes')
      data.set(src)
      if(e.encode(src.length)!==side)throw invalid()
      return {side,cells:grid.slice()}
    }
    // Bit 0=green, bit 1=red, bit 2=blue. Only validMask is authoritative.
    // Keep metrics for the last attempt only, including rejected matrices.
    let last=null
    function diagnostics(){
      return last?{...last}:{firstMask:0,adaptiveMask:0,recoveredMask:0,validMask:0,codeWidth:0}
    }
    function decode(rgba,width,height,afterTriplet=false,afterPartial=false){
      last=null
      if(!Number.isInteger(width)||!Number.isInteger(height)||width<250||height<250||
        width>4096||height>4096||width*height>maxPixels)return null
      if(!rgba||rgba.byteLength!==width*height*4)return null
      image.set(bytesOf(rgba))
      const validMask=afterTriplet&&typeof e.after_triplet==='function'?e.after_triplet(width,height):
        afterPartial&&typeof e.after_partial==='function'?e.after_partial(width,height):e.decode(width,height)
      if(!Number.isInteger(validMask)||validMask<0||validMask>7)return null
      const diag=typeof e.diagnostics==='function'?e.diagnostics():validMask
      const firstMask=diag&validMask
      const adaptiveMask=(diag>>3)&validMask&~firstMask
      let codeWidth=0
      if(validMask||(diag&256)){
        for(let i=0;i<8;i+=2){
          const j=(i+2)%8
          codeWidth+=Math.hypot(pts[i]-pts[j],pts[i+1]-pts[j+1])
        }
        codeWidth=Math.round(codeWidth*side/(4*152))
      }
      last={firstMask,adaptiveMask,recoveredMask:validMask^firstMask,validMask,codeWidth}
      if(diag&512)last.repeated=true
      if(diag&1024){last.paired=true;last.pairMask=(diag>>>11)&validMask}
      if(!validMask)return null
      const n=e.length()
      if(!Number.isInteger(n)||n<1||n>capacity)return null
      const available=validMask & ((1<<Math.ceil(n/2048))-1)
      if(!available)return null
      return {bytes:data.slice(0,n),points:Array.from(pts),...last}
    }
    return {side,capacity,encode,decode,diagnostics,reset(){last=null;e.reset()}}
  }
  async function init(source='ftgrid.wasm') {
    if(source&&source.exports)return bind(source)
    if(source&&source.instance)return bind(source.instance)
    const host=typeof WXWebAssembly!=='undefined' ? WXWebAssembly :
      typeof WebAssembly!=='undefined' ? WebAssembly : null
    if(!host)throw invalid()
    if(typeof source==='string'&&typeof WXWebAssembly==='undefined'){
      if(typeof fetch!=='function')throw invalid()
      const res=await fetch(source)
      if(!res.ok)throw invalid()
      source=await res.arrayBuffer()
    }
    const module=await host.instantiate(source,{})
    return bind(module.instance||module)
  }
  const api={init,capacity,side}
  if(typeof module!=='undefined'&&module.exports)module.exports=api
  if(root)root.FTGrid=api
})(typeof self!=='undefined'?self:null)
