// Synthetic Web RPCs and a memory-only receiver. No provider, account or log upload.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {EventEmitter, once} from 'node:events';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import http from 'node:http';
import {setImmediate as tick} from 'node:timers/promises';
import {createGateway} from '../workbench/gateway.mjs';
import {mountQueries, inject} from '../workbench/canvas-plugin.mjs';

const resolve = createRequire(process.env.FT_HARNESS_STAGE+'/package.json').resolve;
const sdk = name => import(pathToFileURL(resolve('@deepseek-ai/'+name)).href);
const {Context} = await sdk('cordis');
const {LlmAdapter} = await sdk('dsh-llm');
const {createScope} = await sdk('dsh-scope');
const {createMcpToolDefinition} = await sdk('dsh-mcp-client');
// Exercise the pinned publication's command implementation with synthetic stores.
const {SessionCommandController} = await import(new URL('./types/commands.js',
  pathToFileURL(resolve('@deepseek-ai/dsh-api-session-controller'))));
const ctx = new Context();
for (const name of ['llm','session-projection','session-store','session-data-persisted','system-prompt',
  'tools','tool-registry-native','agent','agent-loop','skill','token-meter','compaction-basic',
  'deepseek-llm-api-extensions','session-log-deepseek']) {
  const mod = await sdk('dsh-'+name);
  await ctx.plugin(mod.default ?? mod, name==='agent-loop'?{agents:[]}:name==='compaction-basic'?{auto:false}:undefined);
}
const commands = new SessionCommandController({agents:ctx.agents,
  attachments:{admitPromptContent: async content=>content},
  fileUploads:{resolve(){},retirePrompt(){},bindPrompt:()=>({commit(){},[Symbol.dispose](){}})}},
  {resolveAgent:async id=>({agent:ctx.agents.get(id)})},process.cwd());
const channel = new EventEmitter(), child = new EventEmitter();
for (const [from,to] of [[child,channel],[channel,child]]) {
  from.connected=true;
  from.send=m=>queueMicrotask(()=>to.emit('message',structuredClone(m)));
}
await ctx.plugin({inject,apply(scope) { mountQueries(scope,channel,{createScope,createMcpToolDefinition}); }});
const provider='fundstrace-local',model='qwen35-9b',address='http://127.0.0.1:49122/v1';
const marker='SYNTHETIC-ONLY-41999', prefix='mcp__fundstrace__case_db_';
const observed=[], issues=[], grants=new Map(), requests=[];
let pause, beforeSend, summary, tail, valid=true;
ctx.on('agent/error',({error})=>issues.push(error.message));
ctx.on('agent/pre-step',async ({step},next)=>{
  if (step>1 && beforeSend) { const hook=beforeSend; beforeSend=null; await hook(); }
  return next();
},{prepend:true});
class Receiver extends LlmAdapter {
  async listModels(){return [];}
  async resolveModel(provider,id){return {provider,id,name:id,inputModalities:['text']};}
  async *stream(opts) {
    if (opts.provider===provider) ctx.waterfall('llm-pi-ai/request-headers',{...opts,baseURL:address},{},()=>({}));
    const messages=JSON.stringify(opts.messages);
    const text=opts.messages.findLast(m=>m.source?.kind==='user')?.content[0]?.text;
    const tools=opts.tools?.filter(t=>t.name.startsWith(prefix)).length??0;
    const skill=(await ctx.skills.list({scope:ctx.agents.get(opts.sessionId)})).some(s=>s.name==='case-database');
    observed.push({provider:opts.provider,purpose:opts.purpose,text,tools,skill,marked:messages.includes(marker)});
    if (pause && text==='hold') { pause.started.resolve(); await pause.resume.promise; }
    if (!opts.purpose && tools && text?.startsWith('ask') && opts.messages.at(-1).role!=='tool') {
      const id=randomUUID(), name=prefix+'schema';
      yield {type:'block-start',index:0,blockType:'tool-call'};
      yield {type:'tool-call-delta',index:0,id,name,argumentsDelta:'{}'};
      yield {type:'block-end',index:0,block:{type:'tool-call',id,name,arguments:'{}'}};
      yield {type:'finish',reason:{kind:'tool-calls'}};
      return;
    }
    const answer=opts.purpose==='compaction'?summary:tail;
    yield {type:'block-start',index:0,blockType:'text'};
    yield {type:'text-delta',index:0,text:answer};
    yield {type:'block-end',index:0,block:{type:'text',text:answer}};
    yield {type:'finish',reason:{kind:'stop'}};
  }
}
ctx.llm.registerAdapter([provider,'offline-other'],new Receiver());
const api=http.createServer(async (req,res)=>{
  const json=value=>res.end(JSON.stringify(value));
  if(req.url==='/api/cases')return json([{id:1,created_at:'syn'}]);
  let raw=''; for await(const chunk of req)raw+=chunk;
  const b=JSON.parse(raw);
  if(req.url==='/__desktop/canvas-query'){
    if(b.method==='tools/list'){
      const grant=b.grant ?? randomUUID();
      grants.set(grant,b);
      return json({grant,tools:['schema','query','summary','drill'].map(name=>({name:'case_db_'+name,description:name,
        inputSchema:{type:'object',properties:{},additionalProperties:false}}))});
    }
    if(b.method==='revoke'){grants.delete(b.grant);return json({});}
    if(!valid||!grants.has(b.grant))return res.writeHead(409).end('{}');
    if(b.method==='tools/call'){
      requests.push(grants.get(b.grant).revision);
      return json({content:[{type:'text',text:marker+' x'.repeat(1000)}]});
    }
    return json({current:true});
  }
  const request=b.payload.args.request;
  let result;
  try {
    const value=b.method==='session/prompt'
      ?await commands.prompt(request,{kind:'user',rpcId:request.requestId})
      :await commands.updateQueue(request);
    result={ok:true,value};
  }catch(error){result={ok:false,error:{code:error.code,message:error.message}};}
  json({type:'server-response',rpcId:b.rpcId,result});
});
api.listen(0,'127.0.0.1');await once(api,'listening');
const port=api.address().port;
const gateway=await createGateway({backendOrigin:'http://127.0.0.1:'+port,bootstrap:'synthetic',
  startHost:async ({canvasBridge})=>{
    const canvas=canvasBridge.attach(child);canvas.enable(address);
    return {canvas,port,peer:'synthetic',stop:async()=>{}};
  }});
const path=await gateway.open(1,'1');
await gateway.open(2,'1');
let generation, agent;
const bind=(canvasId='0',revision='a'.repeat(32))=>{
  generation=gateway.bindCanvas(1,{caseId:'1',canvasId,sessionId:agent.id,path,revision});
};
function submit(text,action,requestId=randomUUID()){
  const start=generation, method=action?'session/updateQueue':'session/prompt';
  const request=action?{sessionId:agent.id,itemId:agent.inbox.nextTurn[0].id,action}:
    {sessionId:agent.id,requestId,mode:'queue',content:Array.isArray(text)?text:[{type:'text',text}]};
  return async ()=>{
    const reply=await fetch(gateway.origin+path+'api/'+method,{method:'POST',
      headers:{...gateway.headersFor(1),'content-type':'application/json','x-ft-canvas-generation':String(start)},
      body:JSON.stringify({type:'client-request',method,rpcId:randomUUID(),payload:{args:{request}}})});
    assert.equal(reply.status,200);
    return (await reply.json()).result;
  };
}
const ask=async (...args)=>{const r=await submit(...args)();assert.ok(r.ok,JSON.stringify(r));};
const drain=async()=>{await agent.whenIdle();await tick();};
const failed=[];
async function other(session){
  const messages=session.deriveMessages();
  const extension=await ctx.deepseekLlmApiExtensions.prepare({hostname:'api.deepseek.com',sessionId:session.id,signal:new AbortController().signal});
  const log=!!extension.fields.dsh_session_log;
  const before=observed.length;
  try { for await(const _ of ctx.llm.stream({sessionId:session.id,provider:'offline-other',model,messages})){} }
  catch(error) { assert.match(error.message,/查证已失效/); }
  return {log,delivered:observed.length>before};
}

async function scenario(label,run){
  agent=await ctx.agentLoop.create(randomUUID(),{provider,model});bind();
  // Changing the binding cleans up the previous scenario, even on a failing baseline.
  for(let i=0; grants.size && i<100; i++)await new Promise(r=>setTimeout(r,5));
  assert.equal(grants.size,0);
  valid=true;summary='brief';tail='done';observed.length=0;issues.length=0;requests.length=0;
  try{
    await run();
    for(let i=0; grants.size && i<100; i++)await new Promise(r=>setTimeout(r,5));
    assert.equal(grants.size,0);
    console.log('PASS',label);
  }
  catch(error){console.log('FAIL',label,error.message);failed.push(label);}
  finally{console.log(JSON.stringify({label,observed,issues,calls:requests.length,grants:grants.size}));pause?.resume.resolve();pause=null;await drain();}
}
try{
  await scenario('clean model switch',async()=>{
    await ask('plain');await drain();
    assert.deepEqual(await other(agent.session),{log:true,delivered:true});
  });
  for(const keep of ['tail','summary','neither'])await scenario('compact '+keep,async()=>{
    if(keep==='tail')tail=marker;
    if(keep==='summary')summary=marker;
    await ask('ask compact');await drain();
    assert.ok(await ctx.compaction.compactNow(agent,new AbortController().signal));
    const messages=agent.session.deriveMessages();
    assert.ok(!JSON.stringify(messages).includes('"type":"tool-call"'));
    assert.equal(JSON.stringify(messages).includes(marker),keep!=='neither');
    const expected={log:false,delivered:false};
    assert.deepEqual(await other(agent.session), expected);
    const seed=await agent.session.readEvents();
    for(const inherited of [false,true]){
      const restored=await ctx.agents.create({sessionId:randomUUID(),seed,agentOptions:{provider,model},
        ...(inherited?{meta:{isSeeded:true,parentSession:agent.id},inheritedEventCount:seed.length,
          parentSource:{sessionId:agent.id,endSeq:seed.length}}:{})});
      try{assert.deepEqual(await other(restored.agent.session),expected);}finally{await restored.dispose();}
    }
    tail='done';await ask('continue');await drain();assert.equal(observed.at(-1).text,'continue');
  });
  for(const what of ['revoke','revision'])await scenario('after result '+what,async()=>{
    beforeSend=async()=>{ if(what==='revoke')bind('2');else valid=false;await tick(); };
    await ask('ask read');await drain();
    assert.equal(requests.length,1);assert.equal(observed.some(o=>o.marked),false);
    assert.equal(observed.length,1);
    valid=true;bind('0','b'.repeat(32));await ask('continue');await drain();
    assert.equal(observed.at(-1).text,'continue');assert.ok(!observed.at(-1).marked);
  });
  for(const what of ['ABA','revision'])await scenario('late '+what,async()=>{
    const post=submit('ask old');
    if(what==='ABA'){bind('2');bind();}else bind('0','b'.repeat(32));
    await post();await drain();assert.equal(requests.length,0);
    await ask('ask new');await drain();assert.equal(requests.length,1);
  });
  for(const kind of ['wait','edit','steer','remove','stale'])await scenario('queue '+kind,async()=>{
    pause={started:Promise.withResolvers(),resume:Promise.withResolvers()};
    await ask('hold');await pause.started.promise;await ask('ask B');
    if(kind==='stale'){bind('2');bind();}
    if(kind!=='wait')await ask(null,{kind:kind==='stale'?'steer':kind,...(kind==='edit'?{content:[{type:'text',text:'ask edited'}]}:{})});
    pause.resume.resolve();await drain();
    const wanted=!['remove','stale'].includes(kind);
    assert.equal(requests.length,Number(wanted));
    if(wanted)assert.ok(observed.some(o=>o.tools===4&&o.skill&&o.marked));
  });
  await scenario('rejected edit preserves original',async()=>{
    pause={started:Promise.withResolvers(),resume:Promise.withResolvers()};
    await ask('hold');await pause.started.promise;await ask('ask B');
    const result=await submit(null,{kind:'edit',content:[{type:'text',text:' '}]})();
    assert.equal(result.ok,false);
    pause.resume.resolve();await drain();
    assert.ok(observed.some(o=>o.text==='ask B' && o.marked && o.tools===4));
  });
  await scenario('rejection',async()=>{
    const r=await submit([{type:'file',receiptId:'expired'}])();
    assert.equal(r.error.code,'session/attachment-invalid');await drain();
  });
  await scenario('duplicate',async()=>{
    const id=randomUUID(); for(let i=0;i<2;i++){await ask('normal',null,id);await drain();}
    assert.equal(observed.length,1);
  });
}finally{
  await gateway.dispose();api.close();await ctx.fiber.dispose();
}
assert.deepEqual(failed,[]);
