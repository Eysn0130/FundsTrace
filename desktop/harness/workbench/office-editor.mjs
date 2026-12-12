// One isolated helper per editing window. Only the host can supply file bytes,
// the runtime path or a snapshot destination.
import {fork} from 'node:child_process';
import {fileURLToPath} from 'node:url';

export function officeEditor({node,runtimeDir}) {
  const keep=/^(PATH|HOME|TMP(DIR)?|TEMP|LANG|SystemRoot|WINDIR|USERPROFILE|APPDATA|LOCALAPPDATA|ProgramFiles)$/i;
  const worker=fork(fileURLToPath(new URL('./office-worker.mjs',import.meta.url)),[runtimeDir],{
    execPath:node,execArgv:[],serialization:'json',stdio:['pipe','ignore','ignore','ipc','pipe'],
    cwd:runtimeDir,env:Object.fromEntries(Object.entries(process.env).filter(([k])=>keep.test(k))),
  });
  let stopped=false, pending, queue=Promise.resolve();
  function stop() {
    stopped=true;
    pending?.reject(Error('Editor stopped'));
    pending=null;
  }
  worker.on('error',stop);
  worker.on('exit',stop);
  // Electron and the pinned Node can use incompatible V8 wire versions.
  // Keep JSON on IPC and stream only the current request's raw bytes on pipes.
  let chunks=[],length=0,header;
  function complete(){
    if (!pending || !header || length<header.length) return;
    const bytes=Buffer.concat(chunks,length);
    const value=header.status ? {...header.status,pixels:bytes} : bytes;
    chunks=[];length=0;header=null;
    pending.resolve(value);pending=null;
  }
  worker.stdin.on('error',stop);
  worker.stdio[4].on('error',stop).on('data',chunk=>{
    chunks.push(chunk);length+=chunk.length;complete();
  });
  worker.on('message',answer=>{
    if(answer.length!=null){header=answer;complete();return;}
    if (!pending) return;
    const {resolve,reject}=pending;
    pending=null;
    if (answer.error) reject(Error('Editor operation failed'));
    else resolve(answer.value);
  });
  function call(message) {
    const run=queue.then(()=>new Promise((resolve,reject)=>{
      if (stopped || !worker.connected) {reject(Error('Editor unavailable'));return;}
      const timeout=setTimeout(()=>{stop();worker.kill();},45000);
      pending={resolve:value=>{clearTimeout(timeout);resolve(value);},reject:error=>{clearTimeout(timeout);reject(error);}};
      if(message.op==='open'){
        worker.send({op:'open',format:message.format,length:message.bytes.length},error=>{if(error)stop();});
        worker.stdin.end(message.bytes);
      }else worker.send(message,error=>{if(error)stop();});
    }));
    queue=run.catch(()=>{});
    return run;
  }
  return {call,async close(){
    if(stopped)return;
    try {await call({op:'close'});} finally {if(worker.connected)worker.disconnect();}
  }};
}
