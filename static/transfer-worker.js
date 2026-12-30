'use strict';
// Keep the original file and the encoder private to this short-lived worker.
// Local record packing transfers only the chosen encoding to the owning job.
let opticalJob, moduleState, dataFirst = false, tricolor = false, stable = false, mono = false;
const encoder = new TextEncoder();
async function engine() {
  if (!moduleState) {
    moduleState = fetch('/static/transfer-engine.wasm', {mode:'same-origin',redirect:'error'})
      .then(r => { if (!r.ok) throw Error(); return r.arrayBuffer(); })
      .then(buf => WebAssembly.instantiate(buf, {})).then(m => m.instance.exports);
  }
  return moduleState;
}
// The local encoder owns only this payload. A missing optional binary
// leaves the existing DEFLATE/raw plan untouched. No uploads or IPC.
async function compressor() {
  try {
    const r=await fetch('/static/zstd-encoder.wasm',{mode:'same-origin',redirect:'error'});
    if (!r.ok) return null;
    return (await WebAssembly.instantiate(await r.arrayBuffer(),{})).instance.exports;
  } catch {return null;}
}
function offer(rust, codec, bytes, mode) {
  if (!codec) return false;
  try {
    const n=bytes.length, input=codec.input(n);
    if (!input || input+n>codec.memory.buffer.byteLength) return false;
    copyTo(codec,input,bytes);
    const ptr=codec.encode(n,6), size=codec.size();
    if (!ptr || codec.status()!==1 || size<6 || size>=n || ptr+size>codec.memory.buffer.byteLength) return false;
    copyTo(rust,rust.input(),new Uint8Array(codec.memory.buffer,ptr,size));
    return rust.offer_zstd(size,mode)===1;
  } finally {codec.clear();}
}
function copyTo(rust, address, source) {
  new Uint8Array(rust.memory.buffer, address, source.length).set(source);
}
function postGrid(rust, pointer, order) {
  const side = rust.side();
  if (!pointer || ![33,41,57,73,161].includes(side)) throw Error();
  const cells = new Uint8Array(rust.memory.buffer, pointer, side * side).slice();
  postMessage({op:'grid', side, cells, order}, [cells.buffer]);
}
// Run only one extra local encoder, and only for substantial CSV parts.
// Overlap its round trip and Zstd with the ordinary DEFLATE/Zstd comparison.
// There is no speculative publication and no feedback from the phone.
function parallelCSV(data,bytes) {
  if(typeof Worker!=='function' || bytes.length<1048576 || bytes.length>8388761 ||
     !data.fastGrid || !dataFirst || typeof importScripts!=='function' ||
     !/^FTB4-[0-9a-f]{16}-[0-9a-f]{64}-[0-9a-f]{8}\.part([1-9]|10)$/.test(data.name) ||
     bytes[0]<4 || bytes[0]>120 ||
     String.fromCharCode(...bytes.subarray(bytes[0]-3,bytes[0]+1)).toLowerCase()!=='.csv')return null;
  // Missing capability hints are common on restrictive and embedded hosts.
  // Preserve the single-worker path unless both budgets are known adequate.
  try {
    if(typeof navigator==='undefined' || !Number.isSafeInteger(navigator.hardwareConcurrency) ||
       navigator.hardwareConcurrency<4 || !Number.isFinite(navigator.deviceMemory) ||
       navigator.deviceMemory<4)return null;
  } catch {return null;}
  return new Promise(resolve=>{
    let worker,timer,done=false;
    const finish=answer=>{
      if(done)return;
      done=true;
      clearTimeout(timer);
      worker?.terminate();
      resolve(answer);
    };
    try {
      worker=new Worker('/static/transfer-worker.js');
      worker.onerror=event=>{event.preventDefault?.();finish(null);};
      worker.onmessageerror=()=>finish(null);
      worker.onmessage=({data})=>finish(data?.op==='csvResult'?data:null);
      timer=setTimeout(()=>finish(null),1500);
      worker.postMessage({op:'csvCandidate',bytes,prewarm:!!data.prewarm});
    }catch {finish(null);}
  });
}
async function csvCandidate(data) {
  const bytes=data.bytes;
  try {
    if(!(bytes instanceof Uint8Array)||bytes.length<1048576||bytes.length>8388761)throw Error();
    const local=compressor();
    importScripts('/static/fast-prism.js','/static/transform.js','/static/fast-send.js');
    const crc=self.FTPrism.crc32(bytes);
    const codec=await local;
    if(!codec)throw Error();
    const result=await self.FTFastSend.prepareCSV(bytes,codec,data.prewarm,crc);
    if(!result) {
      // A checked, valid file may not have a useful column transform.
      postMessage({op:'csvResult',crc,version:self.FTTransform.version,unsuitable:true});
      return;
    }
    postMessage({op:'csvResult',crc,wireCRC:self.FTPrism.crc32(result),version:self.FTTransform.version,data:result},[result.buffer]);
  }catch{postMessage({op:'noCandidate'});}
  finally{if(bytes instanceof Uint8Array)bytes.fill(0);self.close();}
}
// An archive record remains bounded by the existing decoder limit. The
// user-facing volume limit is applied only once all records have a codec.
let volumeCodec
async function packRecord(data){
  const bytes=new Uint8Array(data.bytes)
  let rust,wire
  try{
    const title=encoder.encode(data.name)
    if(!Number.isInteger(data.index)||data.index<1||data.index>10||!data.name.endsWith('.part'+data.index)||
       !/^FTB4-[0-9a-f]{16}-[0-9a-f]{64}-[0-9a-f]{8}\.part([1-9]|10)$/.test(data.name)||
       bytes.length<35||bytes.length>8388761||title.length>120)throw Error()
    if(!self.FTFastSend)importScripts('/static/fast-prism.js','/static/transform.js','/static/fast-send.js')
    if(!volumeCodec)volumeCodec=compressor()
    rust=await engine()
    const crc=self.FTPrism.crc32(bytes)
    copyTo(rust,rust.name(),title)
    copyTo(rust,rust.input(),bytes)
    if(!rust.prepare_mode(bytes.length,title.length,0,3))throw Error()
    const ptr=rust.prepared_wire(),n=rust.wire_len()
    if(!ptr||n<=0||n>bytes.length||ptr+n>rust.memory.buffer.byteLength)throw Error()
    wire=new Uint8Array(rust.memory.buffer,ptr,n).slice()
    let type=n===bytes.length?0:1
    const codec=await volumeCodec
    if(codec){
      // Compare final bytes inside the common archive. A per-record
      // screen tie does not imply a tie at a volume boundary.
      function prefer(buf,tag){
        if(buf&&buf.length<wire.length){
          wire.fill(0);wire=buf;type=tag
        }else if(buf)buf.fill(0)
      }
      const alt=self.FTFastSend.encodeZstd(codec,bytes,6)
      if(alt){
        copyTo(rust,rust.input(),alt)
        if(rust.grid_zstd(alt.length)===1)prefer(alt,2)
        else alt.fill(0)
      }
      if(self.FTTransform.version===3){
        const csv=await self.FTFastSend.prepareCSV(bytes,codec,true,crc)
        prefer(csv,3)
      }
    }
    const record=new Uint8Array(13+wire.length),v=new DataView(record.buffer)
    v.setUint32(0,wire.length);v.setUint32(4,bytes.length)
    v.setUint32(8,parseInt(crc,16));record[12]=type;record.set(wire,13)
    postMessage({op:'record',index:data.index,record:record.buffer},[record.buffer])
  }finally{
    bytes.fill(0);wire?.fill(0);rust?.clear()
  }
}
async function startVolume(data){
  const input=new Uint8Array(data.bytes),header=data.volumeHeader,id=data.frameId
  try{
    if(data.layout!==1||!data.fastGrid||!data.adaptive||!(id instanceof Uint8Array)||id.length!==8||
       !(header instanceof Uint8Array)||header.length!==120||header[0]!==70||header[1]!==84||header[2]!==56||
       !input.length||input.length>15*1024*1024)throw Error()
    const full=new Uint8Array(await crypto.subtle.digest('SHA-256',input))
    if(!full.every((n,i)=>n===header[i+88]))throw Error()
    importScripts('/static/fast-prism.js','/static/fast-pipe.js','/static/rank.js','/static/fast-grid.js','/static/fast-send.js')
    opticalJob=await self.FTFastSend.makeVolume(input,id,header,data.profile)
    postMessage(opticalJob.plan)
  }finally{input.fill(0)}
}

self.onmessage = async ({data}) => {
  try {
    if(data.op==='packRecord')return await packRecord(data)
    if(data.op==='start' && data.volumeHeader!==undefined)return await startVolume(data)
    if(data.op==='csvCandidate')return await csvCandidate(data);
    if(data.op==='frame' && opticalJob){
      const {side,rows,cells}=opticalJob.draw(data.order)
      const bands=opticalJob.plan.tiles?{tiles:true,rows}:opticalJob.plan.dual?{dual:true,rows}:{}
      postMessage({op:'grid',fastGrid:true,side,...bands,cells,order:data.order,...(data.replay?{replay:data.replay}:{})},[cells.buffer])
      return
    }
    const adaptive=data.op==='start' && data.adaptive===true;
    const zstd=adaptive && !data.mono && data.bytes && data.bytes.byteLength>120
      ? compressor() : null;
    const rust = await engine();
    if (data.op === 'ticket' || data.op === 'computer') {
      const token = value => typeof value === 'string' && /^[0-9a-zA-Z_-]{43}$/.test(value);
      const hasProfile = data.profile !== undefined;
      if (hasProfile && (typeof data.profile !== 'string' || !/^[0-9a-zA-Z_-]{46}$/.test(data.profile))) throw Error();
      let text;
      if (data.op === 'computer') {
        if (!hasProfile) throw Error();
        text = 'FTPC1:' + data.profile;
      } else if (token(data.ticket)) {
        if (hasProfile) text = 'FTX1:' + data.ticket + ':' + data.profile;
      } else if (typeof data.ticket === 'string' && data.ticket.length === 111
          && /^M[0-9a-zA-Z_-]{43}:[0-9a-f]{64}:[123]$/.test(data.ticket)) {
        text = 'FTX4:' + data.ticket + (hasProfile ? ':' + data.profile : '');
      } else if (typeof data.ticket === 'string' && [117,161].includes(data.ticket.length)
          && /^Z[0-9a-f]{7}:[0-9a-f]{64}:[a-zA-Z0-9_-]{43}(:[a-zA-Z0-9_-]{43})?$/.test(data.ticket)) {
        text = 'FTX3:' + data.ticket + (hasProfile ? ':' + data.profile : '');
      } else {
        if (typeof data.ticket !== 'string' || data.ticket.length !== 152) throw Error();
        const [first,second,hash] = data.ticket.split(':');
        if (!token(first) || !token(second) || first === second || !/^[0-9a-f]{64}$/.test(hash)) throw Error();
        text = 'FTX2:' + data.ticket + (hasProfile ? ':' + data.profile : '');
      }
      const value = encoder.encode(text || data.ticket);
      copyTo(rust, rust.input(), value);
      postGrid(rust, text ? rust.tagged(value.length) : rust.ticket(), 0);
      rust.clear();
    } else if (data.op === 'start') {
      const title = encoder.encode(data.name);
      const bytes = new Uint8Array(data.bytes);
      if (!title.length || title.length > 120 || !bytes.length || bytes.length > 15*1024*1024) throw Error();
      // The renderer may retain the same id only while replaying this part
      // in another optical mode. New parts use independent random ids.
      const frameId = data.frameId === undefined ? crypto.getRandomValues(new Uint8Array(8)) : data.frameId;
      if (!(frameId instanceof Uint8Array) || frameId.byteLength !== 8 || frameId.length !== 8) throw Error();
      copyTo(rust, rust.name(), title);
      copyTo(rust, rust.id(), frameId);
      copyTo(rust, rust.input(), bytes);
      const n = bytes.length;

      if (data.profile) {
        if (!(data.profile instanceof Uint8Array) || data.profile.byteLength !== 34) throw Error();
        copyTo(rust,rust.profile(),data.profile);
      }
      tricolor = data.tricolor === true;
      dataFirst = tricolor && data.dataFirst === true && typeof rust.data_first_frame === 'function';
      stable = !tricolor && data.stable === true;
      mono = !tricolor && !stable && data.mono === true;
      const mode=data.compareMode ?? (tricolor?3:stable?2:mono?1:0);
      if (!Number.isInteger(mode)||mode<0||mode>3) throw Error();
      let screens,selected=false;
      try {
        const modern=adaptive && typeof rust.prepare_mode==='function' && typeof rust.offer_zstd==='function';
        const concurrent=modern&&zstd?parallelCSV(data,bytes):null;
        screens=modern ? rust.prepare_mode(n,title.length,data.profile?1:0,mode)
          : rust.prepare(n,title.length,data.profile?1:0);
        if (modern && screens && zstd) {
          const local=await zstd;
          const useGrid=data.fastGrid && dataFirst && rust.wire_len()>=32768 && typeof importScripts==='function';
          const defer=useGrid && mode===3 && typeof rust.grid_zstd==='function';
          if(!defer)selected=offer(rust,local,bytes,mode);
          if(useGrid){
            try {
              if(!self.FTFastSend)importScripts('/static/fast-prism.js','/static/fast-pipe.js',
                '/static/transform.js','/static/rank.js','/static/fast-grid.js','/static/fast-send.js');
              opticalJob=await self.FTFastSend.make(data,bytes,frameId,rust,local,selected,concurrent,defer);
            } catch { opticalJob=null; }
            if(opticalJob){
              rust.clear();
              moduleState=null; // FTQ1 now owns only its immutable wire and renderer.
              postMessage(opticalJob.plan);
              return;
            }
          }
          if (defer) selected=offer(rust,local,bytes,mode);
          if (selected) screens=Math.ceil(rust.packet_count()/3);
        }
      } finally {bytes.fill(0);}
      if (screens && tricolor) screens = rust.color_screens();
      if (screens && stable) screens = rust.stable_screens();
      if (screens && mono) screens = rust.packet_count();
      if (!screens) throw Error();
      postMessage({op:'plan', screens, count:rust.packet_count(), wire:rust.wire_len(),
        ...(adaptive?{adaptive:true, codec:selected?'zstd':rust.wire_len()===n?'raw':'deflate'}:{})});
    } else if (data.op === 'frame') {
      const pointer = dataFirst ? rust.data_first_frame(data.index, data.pass) :
        tricolor ? rust.color_frame(data.index, data.pass) :
        stable ? rust.stable_frame(data.index, data.pass) : rust.frame(data.index, data.pass, mono ? 1 : 0);
      postGrid(rust, pointer, data.order);
    }
  } catch {
    postMessage({op:'error'});
    self.close();
  }
};
