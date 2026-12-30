// FT8: immutable, compressed records first, physical volumes second.
// The source File never leaves this process and there is no return channel.
'use strict';
(() => {
  const cap=15*1024*1024, block=8*1024*1024;
  const hash=async b=>new Uint8Array(await crypto.subtle.digest('SHA-256',b));
  function check(ok) {if(!ok)throw Error('压缩结果校验失败，请重新选择文件。');}
  const fromHex=text=>Uint8Array.from(text.match(/../g),a=>parseInt(a,16));
  // One owner per worker. A late result from another record cannot be used
  // as the current blob, even if both records have the same encoded size.
  function lane() {
    const worker=new Worker('/static/transfer-worker.js');
    let rejectCurrent,closed=false;
    function stop() {
      if(closed)return;
      closed=true;
      worker.terminate();
      rejectCurrent?.();
    }
    function compress(input,index) {
      check(!closed&&!rejectCurrent);
      const n=input.bytes.byteLength;
      return new Promise((resolve,reject)=>{
        let ended=false;
        function finish(value) {
          if(ended)return;
          ended=true;
          clearTimeout(timeout);
          rejectCurrent=worker.onmessage=worker.onmessageerror=worker.onerror=null;
          if(value)resolve(value);else reject(Error('压缩中断，请重试。'));
        }
        const timeout=setTimeout(()=>finish(),45000);
        rejectCurrent=worker.onerror=worker.onmessageerror=()=>finish();
        worker.onmessage=({data})=>{
          try {
            check(data?.op==='record'&&data.index===index&&data.record instanceof ArrayBuffer);
            const v=new DataView(data.record),len=v.getUint32(0),codec=v.getUint8(12);
            check(len>0&&len+13===v.byteLength&&v.getUint32(4)===n&&codec<=3&&
              (codec===0?len===n:len<n));
            const blob=new Blob([data.record]);
            new Uint8Array(data.record).fill(0);
            finish(blob);
          }catch{finish();}
        };
        try { worker.postMessage({op:'packRecord',index,name:input.name,bytes:input.bytes},[input.bytes]); }
        catch {finish();}
      });
    }
    return {compress,stop};
  }
  const readBlob=blob=>blob.arrayBuffer();
  async function plan(job,record,alive,progress,read=readBlob) {
    const match=/^FTB4-([0-9a-f]{16})-([0-9a-f]{64})-([0-9a-f]{8})\.part$/.exec(job.prefix);
    check(match);
    const session=fromHex(match[1]),sha=fromHex(match[2]),size=parseInt(match[3],16);
    const count=Math.ceil(size/block),chunks=new Array(count),lanes=[];
    check(size>cap&&size<=10*block&&count===job.parts);
    let cursor=0,finished=0,stopped=false;
    function cancel(){stopped=true;for(const w of lanes)w.stop();}
    const active=()=>!stopped&&alive();
    job.cancelPacking=cancel;
    async function run(w) {
      while(active()&&cursor<count){
        const index=++cursor,input=await record(index);
        if(!active()||!input){
          if(input?.bytes?.byteLength)new Uint8Array(input.bytes).fill(0);
          return;
        }
        chunks[index-1]=await w.compress(input,index);
        if(active())progress(++finished,count);
      }
    }
    try{
      lanes.push(lane());
      // The worst-case workspaces of the reversible transform and Zstd
      // are private to each worker. Never scale to all available cores.
      let target=1;
      try{
        const {hardwareConcurrency:cores,deviceMemory:ram}=navigator;
        if(Number.isSafeInteger(cores)&&Number.isFinite(ram))
          target=cores>=8&&ram>=8?3:cores>=4&&ram>=4?2:1;
      }catch{/* A restricted browser keeps a single encoder. */}
      while(lanes.length<Math.min(count,target))lanes.push(lane());
      await Promise.all(lanes.map(run));
      check(active()&&finished===count);
    }finally{
      cancel();
      job.cancelPacking=null;
    }
    // A Blob retains immutable extents for back/next and avoids duplicating
    // the entire file in the renderer. Only one incomplete record can span
    // a volume cut. Its exact prefix is also bound into the next header.
    const stream=new Blob(chunks),total=stream.size;
    const endPoints=[];
    let cursorBytes=0;
    for(const chunk of chunks)endPoints.push(cursorBytes+=chunk.size);
    check(cursorBytes===total&&total>0&&total<=size+count*166);
    const volumes=[];
    for(let pos=0;pos<total;pos+=cap){
      check(alive());
      const end=Math.min(pos+cap,total),first=endPoints.findIndex(p=>p>pos);
      const passed=endPoints.filter(p=>p<=end).length;
      check(first>=0&&passed>first&&passed<=count);
      const start=first===0?0:endPoints[first-1],carry=pos-start;
      const header=new Uint8Array(120),v=new DataView(header.buffer);
      header.set([70,84,56,volumes.length+1]);
      header.set(session,4);header.set(sha,12);
      v.setUint32(44,size);v.setUint32(48,total);
      v.setUint32(52,carry);header[52]=(first<<4)|(passed-1);
      if(carry){
        const prefix=await read(stream.slice(start,pos));
        try {check(alive()&&prefix.byteLength===carry);header.set(await hash(prefix),56);}finally{new Uint8Array(prefix).fill(0);}
      }
      const blob=stream.slice(pos,end);
      volumes.push({blob,header});
    }
    check(alive()&&volumes.length===Math.ceil(total/cap));
    return {volumes,total};
  }
  async function payload(job,index,alive,read=readBlob) {
    const volume=job.volumes[index-1];
    check(volume);
    const bytes=await read(volume.blob);
    let handoff=false;
    try{
      check(alive()&&volume.blob.size===bytes.byteLength);
      const sum=await hash(bytes);
      check(alive());
      const header=volume.header.slice();
      header.set(sum,88);
      handoff=true;
      return {op:'start',volumeHeader:header,frameId:job.partIds[index-1].slice(),bytes};
    }finally{if(!handoff)new Uint8Array(bytes).fill(0);}
  }
  function matches(job,index,data) {
    if(!job.volumes)return data.volume===undefined;
    const part=job.volumes[index-1];
    return !!part&&data.codec==='ft8'&&data.volume===index&&data.wire===part.blob.size&&
      data.adaptive===true&&data.rankCode===true&&data.fastGrid===true&&data.side===173&&
      data.firstScreens===Math.ceil(part.blob.size/5184);
  }
  window.FundsOpticalVolumes=Object.freeze({plan,payload,matches});
})();
