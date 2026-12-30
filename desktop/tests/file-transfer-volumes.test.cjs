'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const { webcrypto, createHash } = require('node:crypto');
const read = k => fs.readFileSync(path.join(__dirname,'../../static',k));
const sha = b => createHash('sha256').update(b).digest();
const MiB = 1048576, CAP = 15*MiB;
const session = '5454aacc00004242';
function mock(lengths, behavior) {
  let started=0,stopped=0;
  class Worker {
    constructor(url){assert.equal(url,'/static/transfer-worker.js'); started++;}
    postMessage(item){
      const {name,op,index,bytes}=item;
      assert.equal(op,'packRecord'); assert(name.endsWith('.part'+index));
      const buf=new ArrayBuffer(lengths[index-1]),v=new DataView(buf);
      v.setUint32(0,buf.byteLength-13);v.setUint32(4,bytes.byteLength);
      v.setUint8(12,buf.byteLength-13===bytes.byteLength?0:1);
      new Uint8Array(buf,13).fill(index);
      if(behavior==='invalid')return this.onmessage({data:{op:'record',record:buf,index:index+1}});
      if(behavior==='stall')return;
      queueMicrotask(()=>this.onmessage?.({data:{op:'record',record:buf,index}}));
    }
    terminate(){stopped++;}
  }
  const window={};
  vm.runInNewContext(read('optical-volumes.js').toString(),{
    window,Worker,Blob,crypto:webcrypto,ArrayBuffer,DataView,Uint8Array,
    navigator:{hardwareConcurrency:4,deviceMemory:4},setTimeout,clearTimeout});
  const api=window.FundsOpticalVolumes;
  const prefix='FTB4-'+session+'-'+'7'.repeat(64)+'-'+(lengths.length*8*MiB).toString(16).padStart(8,'0')+'.part';
  const job={prefix,parts:lengths.length,partIds:lengths.map((_,i)=>new Uint8Array(8).fill(i+1))};
  const run=()=>api.plan(job,async i=>({bytes:new ArrayBuffer(8*MiB+42),name:prefix+i}),()=>true,()=>{});
  return {api,job,run,clean(){assert.equal(started,stopped);}};
}
test('the shipping page binds the compressed planner before the controller',()=>{
  const s=read('index.html').toString();
  const begin=s.indexOf('src="/static/optical-volumes.js"');
  assert(begin>=0 && begin<s.indexOf('src="/static/file-transfer.js"'));
  assert.match(s,/id="transferPage" data-archive="ft8"/);
  assert.match(read('file-transfer.js').toString(),/job\.parts=plan\.volumes\.length/);
});
test('one byte above the compressed ceiling creates a second volume, not another raw record',async()=>{
  for(const n of [CAP-1,CAP,CAP+1]){
    const t=mock([8*MiB,n-8*MiB]),{total,volumes}=await t.run();
    t.clean();assert.equal(total,n);assert.equal(volumes.length,n<=CAP?1:2);
    t.job.volumes=volumes;
    for(let i=0;i<volumes.length;i++){
      const item=await t.api.payload(t.job,i+1,()=>true);
      const h=item.volumeHeader,view=new DataView(h.buffer);
      assert.equal(h.length,120);
      assert.equal(view.getUint32(44),16*MiB);
      assert.equal(view.getUint32(48),n);
      assert.equal(h[3],i+1);
      assert.equal(item.bytes.byteLength,Math.min(CAP,n-i*CAP));
      assert.equal(view.getUint32(52)&0xffffff,i?7*MiB:0);
      assert.deepEqual(Buffer.from(h.subarray(88)),sha(Buffer.from(item.bytes)));
      if(i){
        const prior=await volumes[0].blob.slice(8*MiB).arrayBuffer();
        assert.deepEqual(Buffer.from(h.subarray(56,88)),sha(Buffer.from(prior)));
      }
      const valid={codec:'ft8',volume:i+1,side:173,wire:item.bytes.byteLength,adaptive:true,fastGrid:true,rankCode:true,firstScreens:Math.ceil(item.bytes.byteLength/5184)};
      assert(t.api.matches(t.job,i+1,valid));
      for(const bad of [{volume:0},{side:212},{rankCode:false},{wire:0},{firstScreens:0},{codec:'csv'}])
        assert(!t.api.matches(t.job,i+1,{...valid,...bad}));
    }
  }
});
test('packing refuses stale workers, cancelled sessions and mismatched record numbers',async()=>{
  const t=mock([901,1700],'stall');
  const pending=t.run();await new Promise(resolve=>setImmediate(resolve));
  t.job.cancelPacking();
  await assert.rejects(pending);t.clean();
  const e=mock([125,988],'invalid');
  await assert.rejects(e.run());e.clean();
  const f=mock([921,774]);
  f.job.volumes=(await f.run()).volumes;
  await assert.rejects(f.api.payload(f.job,1,()=>false));
});
test('FTQ3 one-lane loss, late entry and slot wrap at the 15 MiB ceiling',()=>{
  const bin=new WebAssembly.Module(read('rank-volume.wasm'));
  const instance=()=>new WebAssembly.Instance(bin).exports;
  const a=instance(),b=instance(),k=Math.ceil(CAP/1728);
  assert.equal(a.abi(),0x46545133);assert.equal(b.reset(k+1,1),0);
  for(const e of [a,b])assert.equal(e.reset(k,712),k);
  const wire=new Uint8Array(a.memory.buffer,a.data(),k*1728);
  for(let i=0;i<CAP;i++)wire[i]=(i*197+(i>>10)*31+(i>>>14))&255;
  const target=new Uint8Array(b.memory.buffer,b.data(),k*1728);
  const packet=new Uint8Array(a.memory.buffer,a.packet(),1728);
  const input=new Uint8Array(b.memory.buffer,b.packet(),1728);
  let rank=0;
  for(let j=0;j<k+300&&rank<k;j++){
    const i=(32740+3*j)%32768;
    assert.equal(a.encode(i),1728);
    input.set(packet);
    const after=b.push(i);assert(after===rank+1||after===rank);rank=after;
  }
  assert.equal(rank,k);assert(Buffer.from(target).equals(Buffer.from(wire)));
  assert.equal(a.encode(32768),0);
  assert.equal(b.push(32768),-1);
  b.reset(0,0);assert(!target.some(Boolean));assert(!input.some(Boolean));
});

test('a timed-out or short archive read cannot launch an encoder',async()=>{
  const t=mock([125,988]);
  const {volumes}=await t.run();
  t.clean();t.job.volumes=volumes;
  await assert.rejects(t.api.payload(t.job,1,()=>true,()=>Promise.reject(Error('interrupted'))));
  const short=new Uint8Array(1024).fill(8);
  await assert.rejects(t.api.payload(t.job,1,()=>true,async()=>short.buffer));
  assert(!short.some(Boolean));
});
