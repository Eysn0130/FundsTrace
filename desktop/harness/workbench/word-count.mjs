// Only the Word body contributes. The converted PDF can have unloaded pages,
// running headers and soft wraps. Never extract archive paths to the filesystem.
import {inflateRaw} from 'node:zlib';
import {promisify} from 'node:util';
import {createRequire} from 'node:module';
import path from 'node:path';

const inflate=promisify(inflateRaw);
const limit=8*1024*1024;
async function body(bytes){
  const end=bytes.lastIndexOf(Buffer.from([80,75,5,6]));
  if(end<0 || end+22>bytes.length)return;
  let pos=bytes.readUInt32LE(end+16);
  const count=bytes.readUInt16LE(end+10);
  for(let i=0;i<count && pos+46<=end && bytes.readUInt32LE(pos)===0x02014b50;i++){
    const len=bytes.readUInt16LE(pos+28);
    if(len===17 && bytes.toString('utf8',pos+46,pos+46+len)==='word/document.xml'){
      const start=bytes.readUInt32LE(pos+42),size=bytes.readUInt32LE(pos+20);
      if(start+30>pos || bytes.readUInt32LE(start)!==0x04034b50 || bytes.readUInt32LE(pos+24)>limit)return;
      const offset=start+30+bytes.readUInt16LE(start+26)+bytes.readUInt16LE(start+28);
      if(offset+size>pos || size>limit)return;
      const data=bytes.subarray(offset,offset+size);
      const method=bytes.readUInt16LE(pos+10);
      if(method===0)return data;
      if(method===8)return inflate(data,{maxOutputLength:limit});
      return;
    }
    pos+=46+len+bytes.readUInt16LE(pos+30)+bytes.readUInt16LE(pos+32);
  }
}

export async function wordCount(bytes,runtimeDir){
  try {
    const xml=await body(bytes);
    if(!xml)return;
    const {SaxesParser}=createRequire(path.join(runtimeDir,'package.json'))('saxes');
    const parser=new SaxesParser({xmlns:true});
    let reading=false,count=0;
    parser.on('opentag',tag=>{reading=tag.local==='t' && tag.uri.endsWith('/wordprocessingml/2006/main') || tag.local==='t' && tag.uri.endsWith('/wordprocessingml/main');});
    parser.on('closetag',()=>{reading=false;});
    parser.on('text',value=>{if(reading)for(const char of value)if(!/\s/u.test(char))count++;});
    parser.write(new TextDecoder('utf-8',{fatal:true}).decode(xml)).close();
    return count;
  } catch {return undefined;} // Missing statistics must never block preview or saving.
}
