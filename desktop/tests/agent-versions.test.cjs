'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');

async function setup(t) {
  const {fileVersions} = await import('../harness/workbench/versions.mjs');
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'ft-versions-'));
  t.after(() => fs.rm(root, {recursive:true,force:true}));
  const work=path.join(root,'workspace');
  await fs.mkdir(work);
  const state={current:true,confirm:async()=>true};
  const versions=fileVersions(work,()=>state.current,(...args)=>state.confirm(...args));
  const take=async (id,bytes)=>{
    const file=path.join(work,id);
    await fs.writeFile(file,bytes);
    const st=await fs.stat(file,{bigint:true});
    const version=[st.dev,st.ino,st.size,st.mtimeNs,st.ctimeNs].join(':');
    return versions({id,version},false);
  };
  return {root,work,state,take,versions};
}

test('restore uses captured bytes, checks the current file, keeps its backup and supports forward again',async t=>{
  const {work,state,take,versions}=await setup(t);
  const id='合成报告.docx', file=path.join(work,id);
  const before=Buffer.from([80,75,0,3,4]),after=Buffer.from([80,75,1,4,0]);
  const a=await take(id,before), b=await take(id,after);
  const input={id,base:b.token,token:a.token,bytes:'client content ignored'};
  state.confirm=async()=>false;
  assert.equal((await versions(input,true)).cancelled,true);
  assert.deepEqual(await fs.readFile(file),after);
  assert.deepEqual(await fs.readdir(work),[id]);
  state.confirm=async()=>true;
  const saved=await versions(input,true);
  assert.ok(saved.saved);
  assert.deepEqual(await fs.readFile(file),before);
  assert.deepEqual(await fs.readFile(path.join(work,saved.backup)),after);
  assert.equal((await versions(input,true)).error,'conflict');
  assert.ok((await versions({id,base:saved.token,token:b.token},true)).saved);
  assert.deepEqual(await fs.readFile(file),after);
});

test('a late edit, changed binding, or disconnected caller cancels replacement',async t=>{
  const {work,state,take,versions}=await setup(t);
  const id='note.md', file=path.join(work,id);
  const a=await take(id,'first');
  for(const change of ['changed','revoked','disconnected']){
    state.current=true;
    const b=await take(id,'second');
    let connected=true;
    state.confirm=async()=>{
      if(change==='changed')await fs.writeFile(file,'newer');
      if(change==='revoked') state.current=false;
      if(change==='disconnected') connected=false;
      return true;
    };
    assert.equal((await versions({id,base:b.token,token:a.token},true,()=>connected)).error,'conflict');
    assert.equal(await fs.readFile(file,'utf8'),change==='changed'?'newer':'second');
  }
  assert.deepEqual(await fs.readdir(work),[id]);
});

test('a saved revision is bound to one file and one window, with no directory traversal or hard links',async t=>{
  const {work,root,take,versions}=await setup(t);
  const id='a.png', a=await take(id,'first'), b=await take('b.png','second');
  assert.equal((await versions({id,base:a.token,token:b.token},true)).error,'expired');
  assert.equal((await versions({id,base:a.token,token:'unknown'},true)).error,'expired');
  assert.equal((await take('../outside.md','outside')).error,'unavailable');
  await fs.link(path.join(root,'outside.md'),path.join(work,'alias.md'));
  const st=await fs.stat(path.join(work,'alias.md'),{bigint:true});
  const version=[st.dev,st.ino,st.size,st.mtimeNs,st.ctimeNs].join(':');
  assert.equal((await versions({id:'alias.md',version},false)).error,'unavailable');
  const {fileVersions}=await import('../harness/workbench/versions.mjs');
  const other=fileVersions(work,()=>true,async()=>true);
  assert.equal((await other({id,base:a.token,token:a.token},true)).error,'expired');
});

test('old versions cannot be used after a case switch, including during confirmation',async t=>{
  const {root,work,take}=await setup(t);
  const {createGateway}=await import('../harness/workbench/gateway.mjs');
  const http=require('node:http');
  const server=http.createServer((req,res)=>res.end(JSON.stringify([{id:1,created_at:'A'},{id:2,created_at:'B'}])));
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const other=path.join(root,'other');await fs.mkdir(other);
  const id='same.md';
  await fs.writeFile(path.join(other,id),'other');
  const gateway=await createGateway({backendOrigin:'http://127.0.0.1:'+server.address().port,bootstrap:'test',
    startHost:async({caseId})=>({port:1,work:caseId==='1'?work:other,stop:async()=>{}}),
    confirmVersion:async owner=>{assert.equal(owner,10);await gateway.open(owner,'2');return true;}});
  t.after(async()=>{await gateway.dispose();server.close();});
  const binding=await gateway.open(10,'1');
  const send=(action,data)=>fetch(gateway.origin+'/__agent/outputs/'+action,{
    method:'POST',headers:gateway.headersFor(10),body:JSON.stringify({binding,id,...data})});
  const capture=async content=>{
    await take(id,content);
    const st=await fs.stat(path.join(work,id),{bigint:true});
    const version=[st.dev,st.ino,st.size,st.mtimeNs,st.ctimeNs].join(':');
    const response=await send('version',{version});
    return (await response.json()).token;
  };
  const token=await capture('before'),base=await capture('after');
  assert.ok(token&&base);
  const response=await send('restore-version',{token,base});
  assert.equal((await response.json()).error,'conflict');
  assert.equal((await send('restore-version',{token,base})).status,410);
  assert.equal(await fs.readFile(path.join(work,id),'utf8'),'after');
  assert.equal(await fs.readFile(path.join(other,id),'utf8'),'other');
});
