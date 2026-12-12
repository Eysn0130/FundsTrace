// Executed by the verified Harness Node. No credentials, paths from the
// document, dynamic commands, shell access or network requests in this bridge.
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import path from 'node:path';
import {createWriteStream} from 'node:fs';
const output=createWriteStream(null,{fd:4});
const resolve=createRequire(path.join(process.argv[2],'package.json')).resolve;
const {openDocument}=await import(pathToFileURL(resolve('@deepseek-ai/libreoffice-kit/editor')));
let doc;
let marks={};
const commands=new Set(['Undo','Redo','SelectAll','Bold','Italic','Underline','Delete']);
const keys=new Set([1024,1025,1026,1027,1028,1029,1030,1031,1280,1281,1282,1283,1286]);
const integer=(x,max=100000000)=>Number.isSafeInteger(x)&&x>=0&&x<=max;
function rect(value) {
  const [x,y,width,height]=value.split(',',4).map(Number);
  return [x,y,width,height].every(Number.isFinite)?{x,y,width,height}:null;
}
function onEvent(e) {
  if(e.kind!=='callback')return;
  const {type,payload}=e;
  if(type===1)marks.caret=rect(payload);
  if(type===5)marks.visible=payload==='true';
  if(type===2)marks.selection=payload.split(';').slice(0,200).map(rect).filter(Boolean);
  if(type===6)marks.object=rect(payload);
  if(type===19)marks.formula=payload.slice(0,65536);
  if(type===17){
    marks.cell=rect(payload);
    const [,,,,col,row]=payload.split(',').map(Number);
    let n=col+1,letters='';
    while(n>0 && n<20000){letters=String.fromCharCode(65+((n-1)%26))+letters;n=Math.floor((n-1)/26);}
    marks.address=letters?letters+(row+1):'';
  }
}
async function operate(m) {
  if(m.op==='close') {await doc?.close();doc=null;return true;}
  if(m.op==='open' && !doc && ['docx','pptx','xlsx'].includes(m.format) && m.bytes instanceof Uint8Array) {
    doc=await openDocument({bytes:m.bytes,format:m.format,writable:true,renderBackend:'raster'});
    doc.onEvent(onEvent);
    return doc.initialInfo;
  }
  if(!doc)throw Error();
  switch(m.op) {
    case 'selection':{
      const text=await doc.getSelection('text/plain;charset=utf-8');
      if(text.length>1048576)throw Error();
      return {text};
    }
    case 'export':return (await doc.exportSnapshot()).bytes;
    case 'part':
      if(!integer(m.part,doc.initialInfo.parts.length-1))throw Error();
      marks={};await doc.setPart(m.part);return doc.getInfo();
    case 'paint':{
      const {x,y,width,height,w,h}=m;
      if(![x,y,width,height].every(n=>integer(n)) || !integer(w,3000)||!integer(h,3000)||!width||!height||!w||!h||w*h>3200000)throw Error();
      await doc.setViewport({x,y,width,height,pixelSize:w,twipSize:width});
      const {pixels}=await doc.render({x,y,width,height},w,h);
      const headers=doc.initialInfo.documentType==='spreadsheet' ?
        JSON.parse(await doc.getValues('ViewRowColumnHeaders',{x,y,width,height})) : undefined;
      return {pixels,marks,headers,info:await doc.getInfo()};
    }
    case 'input':{
      if(!Array.isArray(m.events)||m.events.length>128)throw Error();
      for(const event of m.events){
        const {type,x,y,count,modifiers,key,text,command}=event;
        if(event.op==='mouse' && integer(type,2)&&integer(x)&&integer(y)&&integer(count,3)&&[0,4096].includes(modifiers)){
          await doc.input({op:'mouse',type,x,y,count,buttons:1,modifiers});
        } else if(event.op==='key'&&keys.has(key)&&[0,4096,8192,12288].includes(modifiers)){
          for(const phase of [0,1])await doc.input({op:'key',key:key|modifiers,character:0,type:phase});
        } else if(event.op==='paste'&&typeof text==='string'&&text.length<=65536) {
          await doc.input({op:'paste',mime:'text/plain;charset=utf-8',text});
        } else if(event.op==='cell'&&/^[A-Z]{1,3}[1-9]\d{0,6}$/.test(text)&&doc.initialInfo.documentType==='spreadsheet'){
          await doc.dispatch('GoToCell',{ToPoint:{type:'string',value:text}});
        } else if(event.op==='command'&&commands.has(command))await doc.dispatch(command);
        else throw Error();
      }
      return {revision:doc.revision,marks};
    }
    default:throw Error();
  }
}
process.on('message',async message=>{
  try {
    if(message.op==='open'){
      const chunks=[];
      for await(const chunk of process.stdin)chunks.push(chunk);
      message.bytes=Buffer.concat(chunks);
      if(message.bytes.length!==message.length)throw Error();
    }
    const value=await operate(message);
    if(!process.connected)return;
    if(message.op==='paint'){
      const {pixels,...status}=value;
      process.send({length:pixels.byteLength,status});
      output.write(Buffer.from(pixels.buffer,pixels.byteOffset,pixels.byteLength));
    }else if(message.op==='export'){
      process.send({length:value.byteLength});output.write(value);
    }else process.send({value});
  }
  catch {if(process.connected)process.send({error:true});}
});
process.on('disconnect',async()=>{try{await doc?.close();}finally{process.exit();}});
