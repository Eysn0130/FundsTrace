// A loopback-only acceptance host for an actual pinned DSH SDK process and synthetic model replies.
import http from 'node:http';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { createHash, randomUUID } from 'node:crypto';
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

const here = path.dirname(fileURLToPath(import.meta.url));
const [uiOrigin] = process.argv.slice(2);
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(uiOrigin)) throw Error('Expected the synthetic UI loopback origin');
const node = process.execPath;
const cli = process.env.FT_DSH_CLI;
if (!cli) throw Error('Set FT_DSH_CLI to the installed DSH CLI entry');
const expected = '0.2.3-alpha.2';
const manifest = JSON.parse(readFileSync(path.resolve(path.dirname(cli),'../package.json')));
if(process.platform!=='darwin'||manifest.version!==expected||manifest.name!=='@deepseek-ai/dsh')throw new Error('Requires the reviewed Mac DSH package '+expected);
for (const [file, digest] of [
 [cli, 'b293de4609dfd0625b4e5c0a88363fb49efd7d162b41a9ac2e36a1f8e196d133'],
 [node, 'ba7073582822078d8c90bca3facacc46690bc5366fab4b815aeef9148cd6e854'],
]) {
 if (createHash('sha256').update(readFileSync(file)).digest('hex') !== digest)
  throw new Error('Runtime differs from the locally verified build: '+path.basename(file));
}
const dir=mkdtempSync(path.join(tmpdir(),'ft-avatar-sdk-'));
// The browser owns an opaque view id. Only the host assigns SDK root ids.
const rooms=new Map(), bySdkId=new Map(), rpc=new Map(), modelCalls=new Map();
let child,ready=false,stopping=false,msgId=10,nextVersion=0;
const epoch=randomUUID();let watchdog;
function publish(k, phase, turn) {
 const room=rooms.get(k);
 room.row={...room.row,phase:phase ?? room.row.phase,turn:turn ?? room.row.turn,available:ready&&!room.row.running&&!room.admitting,version:++nextVersion};
 for(const peer of room.peers)peer.write('data: '+JSON.stringify({epoch,...room.row})+'\n\n');
}
function unavailable(){
 ready=false;
 for(const onResult of rpc.values())onResult({error:true});
 rpc.clear();modelCalls.clear();
 for(const k of rooms.keys())publish(k,'lost');
}
function request(method,params,onResult){
 const id=++msgId;if(onResult)rpc.set(id,onResult);
 child.stdin.write(JSON.stringify({jsonrpc:'2.0',id,method,params})+'\n');
}
function sdkRequest(method,params){
 return new Promise((resolve,reject)=>request(method,params,msg=>msg.error?reject(Error('SDK refused')):resolve(msg.result)));
}
function control(room,action,extra){
 const id=++msgId;
 return new Promise((resolve,reject)=>{
  rpc.set(id,msg=>msg.error?reject(Error('Control refused')):resolve(msg.result));
  child.stdio[4].write(JSON.stringify({id,action,sessionId:room.id,...extra})+'\n');
 });
}
function listen(server){return new Promise((ok,fail)=>server.once('error',fail).listen(0,'127.0.0.1',()=>ok(server.address().port)))}
function frame(type,data){return 'event: '+type+'\ndata: '+JSON.stringify({type,...data})+'\n\n'}
const model=http.createServer(async(req,res)=>{
 try{
  if(req.method!=='POST'||req.url!=='/v1/messages'){res.writeHead(404).end();return}
  let raw='';for await(const chunk of req){raw+=chunk;if(raw.length>1500000){res.writeHead(413).end();return}}
  const message=JSON.parse(raw);
  const match=[...JSON.stringify(message.messages).matchAll(/FTAVATAR_([a-f0-9-]{36})/g)].at(-1);
  const spec=match&&modelCalls.get(match[1]);if(!spec){res.writeHead(400).end();return}
  const first=spec.calls++===0;const tool=first&&spec.scenario==='read';
  if(spec.scenario==='fault' && !spec.recover){res.writeHead(200,{'content-type':'text/event-stream'});res.end(frame('error',{error:{type:'api_error',message:'Synthetic transient failure'}}));return}
  if (!first && spec.toolId) {
   const result=message.messages.flatMap(m=>Array.isArray(m.content)?m.content:[]).findLast(
    block=>block.type==='tool_result' && block.tool_use_id===spec.toolId);
   const body=Array.isArray(result?.content)?result.content.map(b=>b.text||'').join(' '):result?.content;
   if (!result || result.is_error || typeof body!=='string' || !body.includes('Synthetic record. Two rows.')) {
    res.writeHead(400,{'content-type':'application/json'}).end(JSON.stringify({type:'error',error:{type:'invalid_request_error',message:'Synthetic tool result did not match'}}));return;
   }
  }
  const terminal=spec.scenario==='limit'?'max_tokens':tool?'tool_use':'end_turn';
  const send=(typ,data)=>res.write(frame(typ,data));
  res.writeHead(200,{'content-type':'text/event-stream'});
  send('message_start',{message:{id:'synthetic-'+randomUUID(),type:'message',role:'assistant',model:'deepseek-v4-pro',content:[],usage:{input_tokens:20,output_tokens:0}}});
  send('content_block_start',{index:0,content_block:{type:'thinking',thinking:''}});
  send('content_block_delta',{index:0,delta:{type:'thinking_delta',thinking:'offline fixture'}});
  await delay(850);if(res.destroyed)return;
  send('content_block_stop',{index:0});
  if(tool){
   if(!message.tools?.some(t=>t.name==='read'))throw Error('Missing fixed read tool');
   spec.toolId='read-'+randomUUID();
   send('content_block_start',{index:1,content_block:{type:'tool_use',id:spec.toolId,name:'read',input:{}}});
   send('content_block_delta',{index:1,delta:{type:'input_json_delta',partial_json:JSON.stringify({file_path:path.join(dir,'sample.txt')})}});
  }else{
   send('content_block_start',{index:1,content_block:{type:'text',text:''}});
   send('content_block_delta',{index:1,delta:{type:'text_delta',text:'Synthetic response.'}});await delay(900);if(res.destroyed)return;
  }
  send('content_block_stop',{index:1});send('message_delta',{delta:{stop_reason:terminal},usage:{output_tokens:12}});res.end(frame('message_stop',{}));
 }catch{res.destroy()}
});
const site=http.createServer(async(req,res)=>{
 if(req.headers.host!=='127.0.0.1:'+site.address().port || req.headers.origin!==uiOrigin){
  res.writeHead(403).end();return;
 }
 res.setHeader('Access-Control-Allow-Origin',uiOrigin);
 res.setHeader('Cache-Control','no-store');
 res.setHeader('X-Content-Type-Options','nosniff');
 const route=/^\/([a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12})\/(state|run|limit|fault|queue|steer|steer-queued|stop|continue|goal|plan|compact|feedback|export)$/.exec(req.url);
 if(!route){res.writeHead(404).end();return}
 const [,k,action]=route;
 if(req.method==='OPTIONS'){
  res.writeHead(204,{'Access-Control-Allow-Methods':'GET, POST','Access-Control-Allow-Headers':'X-FT-Demo,X-FT-Turn,X-FT-Ending,X-FT-Intent'}).end();return;
 }
 if(!rooms.has(k)){
  const id=randomUUID();
  rooms.set(k,{id,peers:new Set(),admitting:false,row:{phase:'ready',turn:0,version:0,available:ready,running:false,queued:[],ending:null}});
  bySdkId.set(id,k);
 }
 const room=rooms.get(k);
 if(req.method==='GET'&&action==='state'){
  res.writeHead(200,{'content-type':'text/event-stream','connection':'keep-alive'});
  res.write('event: snapshot\ndata: '+JSON.stringify({epoch,...room.row})+'\n\n');
  room.peers.add(res);res.on('close',()=>room.peers.delete(res));return;
 }
 if(req.method==='POST' && action!=='state' && req.headers['x-ft-demo']==='1'){
  const stopRequest=action==='stop';
  if(!ready || (stopRequest?room.stopping:room.admitting)){res.writeHead(409).end();return}
  const turn=Number(req.headers['x-ft-turn']),ending=Number(req.headers['x-ft-ending']);
  const delivery=['run','limit','fault','queue','steer'].includes(action);
  if((['run','limit','fault'].includes(action)&&!room.row.available) ||
     (['stop','queue','steer','steer-queued'].includes(action)&&(!room.row.running||turn!==room.row.turn)) ||
     (action==='continue'&&(room.row.ending==null||room.row.ending!==ending))){res.writeHead(409).end();return}
  if(stopRequest)room.stopping=true;else room.admitting=true;
  publish(k);
  let admittedMarker;
  try{
   let value={ok:true};
   if(delivery){
    admittedMarker=randomUUID();
    modelCalls.set(admittedMarker,{calls:0,scenario:['run','queue'].includes(action)?'read':action,k});
    const prompt='Synthetic avatar acceptance FTAVATAR_'+admittedMarker;
    value=action==='steer'?await control(room,'steer',{prompt,turn}):await sdkRequest('session/prompt',{sessionId:room.id,contentBlocks:[{type:'text',text:prompt}]});
    if(!value.messageId)throw Error('not admitted');
   }else if(['goal','plan','feedback','compact','export'].includes(action)){
    // Materialize this root without a model request. No draft or attachment bytes enter the SDK.
    await sdkRequest('session/working-directory/get',{sessionId:room.id});
    if(action==='export'){
     const data=await control(room,'export',{});
     res.writeHead(200,{'content-type':'application/zip'}).end(Buffer.from(data.zip,'base64'));return;
    }
    const intent=req.headers['x-ft-intent']||'show';
    let args='';
    if(action==='feedback')args='Synthetic session feedback';
    if(action==='goal'||action==='plan'){
     if(!['show','start','edit','pause','resume','clear','off'].includes(intent))throw Error('invalid intent');
     if(intent==='start'||intent==='edit'){
      admittedMarker=randomUUID();modelCalls.set(admittedMarker,{calls:0,scenario:'command',k});
      args=(intent==='edit'?'edit ':'')+'Synthetic task FTAVATAR_'+admittedMarker;
     }else args=intent==='show'?'':intent;
    }
    value=await control(room,'command',{line:('/'+action+' '+args).trim()});
    if(action==='goal')room.row.goal=value.goal;
   }else{
    if(action==='continue')for(const spec of modelCalls.values())if(spec.k===k&&spec.scenario==='fault')spec.recover=true;
    value=await control(room,action,{turn,ending});
   }
   res.writeHead(202,{'content-type':'application/json'}).end(JSON.stringify(value));
  }catch{
   if(admittedMarker)modelCalls.delete(admittedMarker);
   res.writeHead(409).end();
  }finally{if(stopRequest)room.stopping=false;else room.admitting=false;publish(k)}
  return;
 }
 res.writeHead(404).end();
});
async function close(){
 if(stopping)return;stopping=true;clearTimeout(watchdog);process.stdin.pause();
 for(const room of rooms.values())for(const res of room.peers)res.end();site.close();site.closeAllConnections();model.close();model.closeAllConnections();
 if(child&&child.exitCode===null&&child.signalCode===null){
  const exit=new Promise(ok=>child.once('close',ok));child.stdin.end();const t=setTimeout(()=>child.kill('SIGKILL'),1500);await exit;clearTimeout(t)
 }
 rmSync(dir,{recursive:true,force:true});
}
process.stdin.resume();process.stdin.once('end',close);
process.once('SIGTERM',close);process.once('SIGINT',close);
try{
 const port=await listen(model);
 writeFileSync(path.join(dir,'sample.txt'),'Synthetic record. Two rows.\n');
 const patch=path.join(dir,'preview.yml'),observer=path.join(dir,'observer.mjs');
 writeFileSync(observer,readFileSync(path.join(here,'observer.mjs')));writeFileSync(patch,'- insert:\n    - id: fundstrace-avatar-observer\n      name: '+JSON.stringify(observer)+'\n');
 const sandbox=path.join(dir,'profile.sb'); // sandbox permits this run's workspace and one loopback port
 const sandboxDir=(await import('node:fs')).realpathSync(dir);
 writeFileSync(sandbox,'(version 1)(allow default)(deny file-write*)(allow file-write* (subpath '+JSON.stringify(sandboxDir)+') (literal "/dev/null"))(deny network*)(allow network-outbound (remote ip "localhost:'+port+'"))');
 child=spawn('/usr/bin/sandbox-exec',['-f',sandbox,node,cli,'--profile','sdk','--patch',patch],{cwd:dir,env:{
  HOME:dir,DSH_HOME:path.join(dir,'home'),TMPDIR:dir,PATH:path.dirname(node)+':/usr/bin:/bin',DSH_PRIMARY_RUNTIME:'',DSH_TELEMETRY_DISABLED:'1',
  FT_DSH_ENTRY:cli,DEEPSEEK_API_KEY:'local-synthetic-fixture',DEEPSEEK_BASE_URL:'http://127.0.0.1:'+port,
 },stdio:['pipe','pipe','pipe','pipe','pipe']});
 child.stdin.on('error',unavailable);child.stderr.resume();
 child.on('error',unavailable);child.on('close',()=>{if(!stopping){unavailable();console.error('SDK stopped');close()}});
 createInterface({input:child.stdio[3]}).on('line',l=>{
  const m=JSON.parse(l);
  if(m.ack){if(m.error)console.error('Control refused:',m.error);const callback=rpc.get(m.ack);rpc.delete(m.ack);callback?.({error:m.error,result:m.value});return}
  const k=bySdkId.get(m.sessionId);if(!k)return;
  const room=rooms.get(k);
  for(const key of ['running','queued','ending','plan'])if(Object.hasOwn(m,key))room.row[key]=m[key];
  publish(k,m.phase,m.turn);
 });
 child.stdio[4].on('error',unavailable);
 createInterface({input:child.stdout}).on('line',l=>{
  const m=JSON.parse(l);if(m.id){const f=rpc.get(m.id);rpc.delete(m.id);f?.(m)}
 });
 watchdog=setTimeout(()=>{console.error('SDK handshake timed out');close()},25000);
 request('initialize',{cwd:dir,provider:'deepseek-official',model:'deepseek-v4-pro',maxTokens:400},async j=>{
   if(j.result?.serverInfo?.name!=='deepseek-harness-sdk-runtime'){console.error('SDK handshake rejected');await close();return}
   clearTimeout(watchdog);ready=true;const p=await listen(site);console.log(p);
 });
}catch(e){console.error(e.message);await close();process.exitCode=1}
