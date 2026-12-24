// Official loop and pi-ai, synthetic Main sidecar and HTTP receivers only.
// No prompt, grant or header values in diagnostics, including on failure.
import assert from 'node:assert/strict';
import {randomBytes, randomUUID} from 'node:crypto';
import {EventEmitter, once} from 'node:events';
import http from 'node:http';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {canvasBridge} from '../workbench/canvas-query.mjs';
import {inject, mountQueries} from '../workbench/canvas-plugin.mjs';

const runtime = createRequire(process.env.FT_HARNESS_STAGE+'/package.json');
const undici = runtime('undici'), originalDispatcher = undici.getGlobalDispatcher();
const sdk = name => import(pathToFileURL(runtime.resolve('@deepseek-ai/'+name)).href);
const {Context} = await sdk('cordis');
const {createScope} = await sdk('dsh-scope');
const {createMcpToolDefinition} = await sdk('dsh-mcp-client');
const {createUserMessage,isAgentLoopRequest} = await sdk('dsh-llm');
const ctx = new Context(), child = new EventEmitter(), channel = new EventEmitter();
for (const [from,to] of [[child,channel],[channel,child]]) {
  from.connected = true;
  from.send = message => queueMicrotask(()=>to.emit('message',structuredClone(message)));
}
const header='x-fundstrace-inference', issued=new Map(), grants=new Set(), history=[], received=[];
const provider='fundstrace-local', model='qwen35-9b';
const question='核对已登记的支出。';
const visible = raw => raw.toLowerCase().includes(header) || raw.toLowerCase().includes('x-ft-canvas-attempt') ||
  [...issued.keys(),...history].some(value=>raw.includes(value));
let leaked=false, blocked, mode, toolCalls=0, checks=0, redirects=0, parallel;
channel.on('message',m=>{if(m.type!=='ftdb.ticket')leaked ||= visible(JSON.stringify(m));});
child.on('message',m=>{leaked ||= visible(JSON.stringify(m));});
const servers=[];
async function listen(handle) {
  const server=http.createServer(async(req,res)=>{
    leaked ||= 'x-ft-canvas-attempt' in req.headers;
    let raw=''; for await(const part of req)raw+=part;
    handle(req,res,raw);
  });
  servers.push(server);
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  return server.address().port;
}
const sidecar=await listen((req,res,raw)=>{
  const b=JSON.parse(raw), json=value=>res.end(JSON.stringify(value));
  leaked ||= !!req.headers[header];
  if(b.method==='tools/list'){
    grants.add(b.grant);
    history.push(b.grant);
    return json({grant:b.grant,tools:['db_summary','db_drill','library_search','db_query','db_schema'].map(s=>({
      name:'case_'+s,description:s,inputSchema:{type:'object',properties:{}}}))});
  }
  if(!grants.has(b.grant))return res.writeHead(409).end('{}');
  if(b.method==='revoke'){grants.delete(b.grant);return json({});}
  if(b.method==='verify')return json({current:true});
  if(b.method==='inference'){
    checks++;
    assert.deepEqual(Object.keys(b).sort(),['grant','method']);
    if(mode==='denied')return res.writeHead(409).end('{}');
    if(mode==='invalid')return json({ticket:'A'.repeat(64)});
    const ticket=randomBytes(32).toString('hex');
    issued.set(ticket,b.grant);
    if(blocked){blocked.resolve(()=>json({ticket}));return;}
    return json({ticket});
  }
  assert.equal(b.method,'tools/call');
  if(b.params?.name==='case_db_answer')return json({content:[{type:'text',text:b.params.arguments.text}]});
  leaked ||= visible(JSON.stringify(b.params));
  toolCalls++;
  json({content:[{type:'text',text:'synthetic schema'}]});
});
const elsewhere=await listen((req,res)=>{
  redirects++;
  leaked ||= header in req.headers;
  res.writeHead(400).end('{}');
});
const relay=await listen((req,res,raw)=>{
  const value=req.headers[header], grant=issued.get(value);
  if(raw==='{}'){
    leaked ||= header in req.headers;
    return res.end('{}');
  }
  leaked ||= visible(raw) || (value!==undefined && !grant);
  received.push({grant,valid:!!grant&&grants.has(grant),index:[...issued.keys()].indexOf(value)});
  if(mode==='redirect')return res.writeHead(307,{location:'http://127.0.0.1:'+elsewhere+'/other'}).end();
  if(mode==='retry'&&received.length===1)
    return res.writeHead(429,{'retry-after-ms':'1'}).end('{"error":{"message":"busy"}}');
  const body=JSON.parse(raw);
  const call=['retry','next'].includes(mode) && body.messages.at(-1).role!=='tool';
  const delta=call?{role:'assistant',tool_calls:[{index:0,id:randomUUID(),type:'function',
    function:{name:'mcp__fundstrace__case_db_schema',arguments:'{}'}}]}:{role:'assistant',content:'done'};
  res.writeHead(200,{'content-type':'text/event-stream'});
  for(const choice of [{delta,finish_reason:null},{delta:{},finish_reason:call?'tool_calls':'stop'}])
    res.write('data: '+JSON.stringify({id:'synthetic',model,created:1,object:'chat.completion.chunk',choices:[{index:0,...choice}]})+'\n\n');
  res.end('data: [DONE]\n\n');
});
const address='http://127.0.0.1:'+relay+'/v1';
const lifetime=new AbortController();
const canvas=canvasBridge(sidecar,'synthetic','1-syn',lifetime.signal).attach(child);
try{
  for(const name of ['llm','session-projection','session-store','session-data-persisted','system-prompt',
    'tools','tool-registry-native','agent','agent-loop','skill','llm-retry']){
    const mod=await sdk('dsh-'+name);
    await ctx.plugin(mod.default??mod,name==='agent-loop'?{agents:[]}:undefined);
  }
  await ctx.plugin({inject,apply(scope){
    mountQueries(scope,channel,{createScope,createMcpToolDefinition,isAgentLoopRequest,undici});
  }});
  canvas.enable(address);
  process.env.FT_SYNTHETIC_TEST='synthetic';
  await ctx.plugin(await sdk('dsh-llm-pi-ai'),{providers:{[provider]:{api:'openai-completions',baseURL:address,
    apiKeyEnv:'FT_SYNTHETIC_TEST',models:[{id:model,contextWindow:32768}],
    headers:{'X-FundsTrace-Inference':'0'.repeat(64)},retryPolicy:{mode:'normal',maxRetries:1}}}});
  ctx.on('llm-pi-ai/request-headers',(_req,_headers,next)=>{
    const headers=next();
    if(mode==='spoof')headers.set(header,'1'.repeat(64));
    if(mode==='parallel')parallel=fetch(address+'/chat/completions',{method:'POST',body:'{}'});
    return headers;
  },{prepend:true});
  for(mode of ['retry','ordinary','next','missing','denied','invalid','redirect','stop','revoke','concurrent','edit','spoof','parallel']){
    received.length=0;checks=0;
    const agent=await ctx.agentLoop.create(randomUUID(),{provider,model});
    const abort=new AbortController(),sessionId=agent.id;
    const text=mode==='ordinary'?'普通问候':question;
    const request={sessionId,requestId:randomUUID(),content:[{type:'text',text}]};
    const owner={sessionId,canvasId:'0',generation:1,revision:'a'.repeat(32),signal:abort.signal};
    const registration=['missing','spoof'].includes(mode)?null:await canvas.prepare(owner,request);
    const start=issued.size;
    if(['stop','revoke','concurrent'].includes(mode))blocked=Promise.withResolvers();
    if(mode==='edit'){
      const prior={...request,requestId:randomUUID()};
      const original=await canvas.prepare(owner,prior);
      const m=createUserMessage({source:{kind:'user',rpcId:prior.requestId},content:prior.content});
      agent.inbox.append('next-step',m);
      original.settled();
      await new Promise(resolve=>setImmediate(resolve));
      const edit=await canvas.prepare(owner,{sessionId,itemId:m.id,action:{kind:'edit',content:m.content}},true);
      assert.ok(edit);
      assert.ok(agent.inbox.replace(m.id,{...m}));
      edit.settled();
    }
    agent.followup(createUserMessage({source:{kind:'user',rpcId:request.requestId},content:request.content}));
    registration?.settled();
    if(blocked){
      const finish=await Promise.race([blocked.promise,agent.whenIdle().then(()=>assert.fail('no ticket check'))]);
      blocked=null;
      if(mode==='concurrent'){
        for await(const _ of ctx.llm.stream({sessionId,provider,model,purpose:'compaction',
          messages:agent.session.deriveMessages()})){}
        const other=await ctx.agentLoop.create(randomUUID(),{provider,model});
        other.followup(createUserMessage({source:{kind:'user',rpcId:randomUUID()},content:request.content}));
        await other.whenIdle();
      }else if(mode==='stop')agent.cancel({kind:'user'});
      else abort.abort();
      await new Promise(resolve=>setImmediate(resolve));
      finish();
    }
    await agent.whenIdle();
    if(mode==='parallel')await (await parallel).text();
    const events=await agent.session.readEvents();
    const reason=events.findLast(e=>e.type==='turn/end').data.reason;
    const attempts=received.map(r=>r.index<0?0:r.index-start+1);
    console.log(mode,{attempts,terminal:reason.kind,checks});
    assert.ok(!leaked&&!visible(JSON.stringify(events)),mode+' leaked');
    assert.equal(checks,['denied','invalid'].includes(mode)?1:issued.size-start);
    if(!['stop','revoke','redirect'].includes(mode))assert.equal(reason.kind,'completed');
    if(mode==='retry'){
      assert.deepEqual(attempts,[1,2,3]);
      assert.ok(received.every(r=>r.valid&&r.grant===received[0].grant));
      assert.equal(events.filter(e=>e.type==='llm/retry').length,1);
      assert.equal(toolCalls,1);
    }else if(mode==='next'){
      assert.deepEqual(attempts,[1,2]);
      assert.equal(toolCalls,2);
    }else if(mode==='redirect'){
      assert.deepEqual(attempts,[1]);
      assert.equal(redirects,1);
    }else if(mode==='concurrent')assert.deepEqual(attempts,[0,0,1]);
    else if(['parallel','ordinary'].includes(mode))assert.deepEqual(attempts,[1]);
    else if(mode==='edit'){
      assert.deepEqual(attempts,[1,2]);
      // Both messages were claimed together. The edit owns the new grant,
      // then the other question resumes with its own original grant.
      assert.ok(received[0].grant===history.at(-1)&&received[1].grant===history.at(-3));
    }else if(['stop','revoke'].includes(mode)){
      assert.deepEqual(attempts,[]);
      assert.equal(reason.kind,'aborted');
      assert.equal(reason.reason.kind,mode==='stop'?'user':'hook');
    }else{
      assert.deepEqual(attempts,[0]);
      assert.equal(checks,Number(['denied','invalid'].includes(mode)));
    }
  }
}finally{
  lifetime.abort();
  await ctx.fiber.dispose();
  for(const server of servers)server.close();
}
assert.ok(undici.getGlobalDispatcher()===originalDispatcher);
