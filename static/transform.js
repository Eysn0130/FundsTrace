'use strict'
// Use one isolated WASM instance per transfer worker. No file or network APIs.
;(function expose(root) {
  const LIMIT=8*1024*1024+153
  const invalid=()=>new Error('文件预处理格式或长度无效。')
  function valid(bytes) {
    return ArrayBuffer.isView(bytes) && Object.prototype.toString.call(bytes)==='[object Uint8Array]' &&
      bytes.length===bytes.byteLength && bytes.length>=39 && bytes.length<=LIMIT
  }
  function create(e) {
    let ok=false
    try {
      ok=!!e && !!e.memory && ['abi','prepare','run','clear'].every(k=>typeof e[k]==='function') &&
         e.abi()===0x46544333 && e.prepare(LIMIT+1,0)===0
    } catch {}
    let checked=false
    try {checked=ok&&typeof e.restore_checked==='function'&&e.restore_checked(13)===0} catch {}
    function run(src,expected,crc) {
      if (!ok || !valid(src)) throw invalid()
      const n=src.length
      try {
        const at=e.prepare(n,expected)
        const memory=e.memory.buffer
        if (!Number.isSafeInteger(at)||at<=0||at+n+(expected||n)>memory.byteLength) throw invalid()
        new Uint8Array(memory,at,n).set(src)
        if(e.memory.buffer!==memory) throw invalid()
        const length=crc===undefined?e.run():e.restore_checked(crc|0)
        if (e.memory.buffer!==memory || !Number.isSafeInteger(length) ||
            (expected ? length!==expected : length<39 || length>=n)) throw invalid()
        return new Uint8Array(memory,at+n,length).slice()
      } finally { e.clear() }
    }
    return {available:ok,checked,
      restore(packed,expectedLength,crc){
        if(!checked||!Number.isSafeInteger(crc)||crc<0||crc>4294967295||
            !Number.isSafeInteger(expectedLength)||expectedLength>LIMIT||!valid(packed)||
            expectedLength<=packed.length)throw invalid()
        return run(packed,expectedLength,crc)
      },
      pack(raw) {
        try { return run(raw,0) } catch { return null }
      },
      unpack(packed,expectedLength) {
        if (!Number.isSafeInteger(expectedLength) || expectedLength>LIMIT || !valid(packed) ||
            expectedLength<=packed.length) throw invalid()
        try { return run(packed,expectedLength) } catch { throw invalid() }
      }
    }
  }
  const api=Object.freeze({create,version:3,readable:Object.freeze([2,3])})
  if (typeof module!=='undefined' && module.exports) module.exports=api
  else if (root) root.FTTransform=api
})(typeof self==='undefined'?null:self)
