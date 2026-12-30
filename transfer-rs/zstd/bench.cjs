'use strict'
// Offline synthetic data only. Run with Node.js 22.22.1 or newer.
const fs=require('node:fs'), assert=require('node:assert/strict')
const {constants:c,zstdDecompressSync,zstdCompressSync}=require('node:zlib')
const binary=fs.readFileSync(require('node:path').join(__dirname,'../../desktop/zstd-encoder.wasm'))
const mod=new WebAssembly.Module(binary)
assert.deepEqual(WebAssembly.Module.imports(mod),[])
const e=new WebAssembly.Instance(mod).exports
const MiB=1048576
let seed=837111
function random(n) {
  const a=Buffer.alloc(n)
  for(let i=0;i<n;i++){
    seed=(Math.imul(seed,1664525)+1013904223)>>>0
    a[i]=seed>>>24
  }
  return a
}
function repeated(n){return Buffer.alloc(n,Buffer.from('000001,合成数据,2026-01-01,7000.00\n'))}
function table(n){
  const a=Buffer.alloc(n)
  for(let at=0,i=0;at<n;i++){
    const row=Buffer.from([i%4096, '合成数据', i, i%13, (i*13)%13733].join(',')+'\n')
    at+=row.copy(a,at)
  }
  return a
}
const now=()=>performance.now()
const options=level=>({params:{[c.ZSTD_c_compressionLevel]:level,[c.ZSTD_c_windowLog]:21,[c.ZSTD_c_contentSizeFlag]:0}})
function test(data,level){
  const n=data.length
  let t=now()
  const ptr=e.input(n)
  assert.ok(ptr)
  new Uint8Array(e.memory.buffer,ptr,n).set(data)
  const start=now()
  const dest=e.encode(n,level)
  const coded=now()
  const size=e.size(),status=e.status()
  const packed=dest?Buffer.from(new Uint8Array(e.memory.buffer,dest,size)):null
  e.clear()
  const end=now()
  const native=zstdCompressSync(data,options(level))
  const finished=now()
  const fit=n>=4096&&native.length<=(n<=15*MiB?n-Math.max(1024,Math.ceil(n*3/100)):15*MiB)
  assert.equal(status,fit?1:0)
  assert.equal(!!packed,fit)
  if (packed) {
    assert.ok(zstdDecompressSync(packed).equals(data))
    assert.ok(packed.length<=(n<=15*MiB?n-Math.max(1024,Math.ceil(n*3/100)):15*MiB))
  } else assert.equal(size,0)
  assert.equal(e.size(),0)
  return {n,level,size,nativeSize:native.length,encodeMs:coded-start,wasmMs:end-t,nativeMs:finished-end,heapMiB:e.memory.buffer.byteLength/MiB}
}
// A block can require more temporary room than its final compressed bytes.
// Exercise equality at the 1024-byte saving threshold and both adjacent sizes.
{
 const keep=seed
 seed=88123
 const base=random(4096)
 seed=keep
 for(const size of [3071,3072,3073]){
  const input=Buffer.from(base)
  input.fill(0,size-20)
  const outcome=test(input,9)
  assert.equal(outcome.nativeSize,size)
  assert.equal(outcome.size,size<=3072?size:0)
 }
}
assert.equal(e.input(32*MiB+1),0)
assert.equal(e.status(),-1)
assert.equal(e.input(0),0)
assert.equal(e.encode(4096,9),0)
assert.equal(e.status(),-1)
for(const n of [4095,4096,32000,34501]){
 for(const cut of [0,500,1024,1280,3072,n]){
  const a=random(n)
  a.fill(47,n-cut)
  test(a,9)
 }
}
for(const [label,make] of [['5 MiB repetitive',()=>repeated(5*MiB)],['5 MiB structured',()=>table(5*MiB)],['5 MiB random',()=>random(5*MiB)],['32 MiB repetitive',()=>repeated(32*MiB)],['32 MiB random',()=>random(32*MiB)]]){
 const data=make()
 for(const level of [6,9]) {
   const runs=Array.from({length:3},()=>test(data,level))
   const median=key=>+runs.map(r=>r[key]).sort((a,b)=>a-b)[1].toFixed(2)
   const row={label,level}
   for(const k of Object.keys(runs[0]))row[k]=median(k)
   console.log(JSON.stringify(row))
 }
}
