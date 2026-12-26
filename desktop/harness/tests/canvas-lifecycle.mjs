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
const {LlmAdapter,LlmError} = await sdk('dsh-llm');
const {createScope} = await sdk('dsh-scope');
const {createMcpToolDefinition} = await sdk('dsh-mcp-client');
// Exercise the pinned publication's command implementation with synthetic stores.
const {SessionCommandController} = await import(new URL('./types/commands.js',
  pathToFileURL(resolve('@deepseek-ai/dsh-api-session-controller'))));
const ctx = new Context();
for (const name of ['llm','session-projection','session-store','session-data-persisted','system-prompt',
  'tools','tool-registry-native','agent','agent-loop','skill','token-meter','compaction-basic',
  'deepseek-llm-api-extensions','session-log-deepseek','session-query','session-reference']) {
  const mod = await sdk('dsh-'+name);
  await ctx.plugin(mod.default ?? mod, name==='agent-loop'?{agents:[]}:name==='compaction-basic'?{auto:false}:undefined);
}
const commands = new SessionCommandController({agents:ctx.agents,sessionProjections:ctx.sessionProjections,
  attachments:{admitPromptContent: async content=>content},
  fileUploads:{resolve(){},retirePrompt(){},bindPrompt:()=>({commit(){},[Symbol.dispose](){}})}},
  {resolveAgent:async id=>({agent:ctx.agents.get(id)})},process.cwd());
await commands.initialize();
const channel = new EventEmitter(), child = new EventEmitter();
for (const [from,to] of [[child,channel],[channel,child]]) {
  from.connected=true;
  from.send=m=>queueMicrotask(()=>to.emit('message',structuredClone(m)));
}
let offered;
child.on('message',m=>{if(m.type==='ftdb.ready')offered=m.id;});
const {isAgentLoopRequest}=await sdk('dsh-llm');
await ctx.plugin({inject,apply(scope) { mountQueries(scope,channel,{createScope,createMcpToolDefinition,isAgentLoopRequest}); }});
const provider='fundstrace-local',model='qwen35-9b',address='http://127.0.0.1:49122/v1';
const marker='SYNTHETIC-ONLY-41999', prefix='mcp__fundstrace__case_';
const management='mcp__fundstrace__open_other_tools';
let preface='';
const observed=[], issues=[], grants=new Map(), requests=[];
let rejectQuery, blocked, pause, beforeSend, summary, tail, recheck='read', valid=true, broken=false;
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
    if(pause?.beforeReceive)await pause.beforeReceive(opts);
    const messages=JSON.stringify(opts.messages), text=opts.messages.findLast(m=>m.source?.kind==='user')?.content[0]?.text;
    const tools=opts.tools?.filter(t=>t.name.startsWith(prefix)).length??0;
    const skill=(await ctx.skills.list({scope:ctx.agents.get(opts.sessionId)})).some(s=>s.name==='case-database');
    const events=await ctx.agents.get(opts.sessionId).session.readEvents();
    const entered=new Set(events.slice(events.findLastIndex(e=>e.type==='step/start'))
      .filter(e=>e.type==='user/message').map(e=>e.data.id));
    const inputs=opts.messages.filter(m=>m.source?.kind==='user'&&entered.has(m.id)).map(m=>m.content[0]?.text);
    const users=opts.messages.filter(m=>m.source?.kind==='user').map(m=>m.content[0]?.text);
    observed.push({inputs,users,provider:opts.provider,purpose:opts.purpose,text,tools,skill,marked:messages.includes(marker),
      ordinary:opts.messages.some(m=>m.role==='tool'&&JSON.stringify(m).includes('synthetic ordinary error')),
      rejected:messages.includes('请核对工具名称和参数')});
    if (broken&&!opts.purpose) {
      if(broken==='late'){
        yield {type:'block-start',index:0,blockType:'text'};
        yield {type:'text-delta',index:0,text:'x'};
      }
      throw new LlmError('synthetic outage','SERVER');
    }
    if (pause && text==='hold') { pause.started.resolve(); await pause.resume.promise; }
    const program=text?.startsWith('ptc ')&&opts.tools?.some(t=>t.name==='run_code');
    if (!opts.purpose && (program || (tools && (text?.startsWith('ask') || text?.startsWith('open')))) && opts.messages.at(-1).role!=='tool') {
      const id=randomUUID(), name=program?'run_code':text.startsWith('open')?management:prefix+'db_schema';
      const code=text==='ptc follow'?'inspect(typeof printed === "undefined" ? "no state" : printed);':
        (text==='ptc ordinary'?'':'const printed=await tools.'+prefix+'db_schema({});inspect(printed);')+
        (text==='ptc success'?'':'throw new Error("synthetic ordinary error");');
      const args=program?JSON.stringify({description:'Inspect synthetic schema locally',code}):'{}';
      yield {type:'block-start',index:0,blockType:'tool-call'};
      yield {type:'tool-call-delta',index:0,id,name,argumentsDelta:args};
      yield {type:'block-end',index:0,block:{type:'tool-call',id,name,arguments:args}};
      yield {type:'finish',reason:{kind:'tool-calls'}};
      return;
    }
    if(preface&&!opts.purpose&&opts.messages.filter(m=>m.role==='tool').length%2){
      const id=randomUUID(),name=prefix+'db_schema';
      yield {type:'block-start',index:0,blockType:'text'};
      for(const text of preface)yield {type:'text-delta',index:0,text};
      yield {type:'block-end',index:0,block:{type:'text',text:preface}};
      yield {type:'block-start',index:1,blockType:'tool-call'};
      yield {type:'tool-call-delta',index:1,id,name,argumentsDelta:'{}'};
      yield {type:'block-end',index:1,block:{type:'tool-call',id,name,arguments:'{}'}};
      yield {type:'finish',reason:{kind:'tool-calls'}};
      return;
    }
    const answer=opts.purpose==='compaction'?summary:opts.messages.at(-1).source?.kind==='fundstrace-recheck'?recheck:tail;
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
      return json({grant,tools:['db_summary','db_drill','library_search','db_query','db_schema'].map(name=>({name:'case_'+name,description:name,
        inputSchema:{type:'object',properties:{},additionalProperties:false}}))});
    }
    if(b.method==='revoke'){grants.delete(b.grant);return json({});}
    if(!valid||!grants.has(b.grant))return res.writeHead(409).end('{}');
    if(b.params?.arguments.first){
      assert.deepEqual(b.params.arguments,{text:'',first:true});
      return json({content:[{type:'text',text:b.params.question==='what do the papers say'?'no papers yet':''}]});
    }
    if(b.params?.arguments.late)return json({content:[{type:'text',text:requests.length?'found so far':''}]});
    if(b.params?.name==='case_db_answer')return json(b.params.arguments.text==='not read'?{content:[{type:'text',text:''}],again:'look again'}:
      {content:[{type:'text',text:b.params.arguments.text}]});
    if(b.method==='tools/call')requests.push(grants.get(b.grant).generation);
    if(blocked?.method===b.method){blocked.started.resolve();await blocked.resume.promise;}
    if(b.method==='verify')return json({current:true});
    if(rejectQuery)return res.writeHead(400).end('{}');
    return json({content:[{type:'text',text:marker+' x'.repeat(1000)}]});
  }
  const request=b.payload.args.request;
  let result;
  try {
    const value=b.method==='session/prompt'
      ?await commands.prompt(request,{kind:request.content.length?'user':'retry',rpcId:request.requestId})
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
const path2=await gateway.open(2,'1');
let generation, agent;
const bind=(canvasId='0',revision='a'.repeat(32))=>{
  generation=gateway.bindCanvas(1,{caseId:'1',canvasId,sessionId:agent.id,path,revision});
};
function submit(text,action,requestId=randomUUID(),{ticket,mode='queue'}={}){
  const start=ticket??generation, method=action?'session/updateQueue':'session/prompt';
  const request=action?{sessionId:agent.id,itemId:agent.inbox.nextTurn[0].id,action}:
    {sessionId:agent.id,requestId,mode,content:Array.isArray(text)?text:[{type:'text',text}]};
  return async ()=>{
    const reply=await fetch(gateway.origin+(ticket?path2:path)+'api/'+method,{method:'POST',
      headers:{...gateway.headersFor(ticket?2:1),'content-type':'application/json','x-ft-canvas-generation':String(start)},
      body:JSON.stringify({type:'client-request',method,rpcId:randomUUID(),payload:{args:{request}}})});
    assert.equal(reply.status,200);
    return (await reply.json()).result;
  };
}
const ask=async (...args)=>{const r=await submit(...args)();assert.ok(r.ok,JSON.stringify(r));};
const notReady=/后台正在核对流水.*稍后再问/;
const lastWords=async()=>(await agent.session.readEvents()).filter(e=>e.type==='assistant/message').at(-1).data.message.content.map(b=>b.text??'').join('');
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
  gateway.bindCanvas(2,{path:path2});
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
  finally{
    console.log(JSON.stringify({label,observed,issues,calls:requests.length,callGenerations:requests,grants:grants.size}));
    pause?.resume.resolve();pause=null;blocked?.resume.resolve();blocked=null;await drain();
  }
}
try{
  for(const [second,shown] of [['read','read'],['not read','not read']])await scenario('an answer handed back once: '+second,async()=>{
    tail='not read';recheck=second;
    await ask('question');await drain();
    const events=await agent.session.readEvents();
    const texts=events.filter(e=>e.type==='assistant/message').map(e=>e.data.message.content.filter(b=>b.type==='text').map(b=>b.text).join(''));
    // The first words never reach the page, and there is no third step whatever the second one says.
    assert.deepEqual(texts,['',second==='read'?shown:'']);
    assert.equal(events.filter(e=>e.type==='turn/end').length,1);
    assert.equal(events.filter(e=>e.type==='user/message'&&e.data.source.kind==='fundstrace-recheck').length,1);
    recheck='read';
  });
  await scenario('a long word before another call does not lose the call',async()=>{
    for(const said of ['已查到合计 CNY 66,048.17，共 8 笔，另有美元 3,000.00 一笔，收款最多的是合成戊咨询，为 36,650.25 元，其次是合成乙商贸。接下来再查另一边。','[[R1]] 接下来再查另一边。','先说几句，']){
      preface=said.padEnd(200,'x');tail='done';requests.length=0;
      await ask('ask twice');await drain();
      assert.equal(requests.length,2);
      preface='';
    }
  });
  await scenario('a failed question tried again has its tools, or is told to wait',async()=>{
    for(const [how,lent] of [['at once',true],['late',true],['at once',false]]){
      broken=how;await ask('ask 一共花了多少');await drain();broken=false;
      observed.length=requests.length=0;
      if(!lent)gateway.bindCanvas(1,{path});
      await ask([]);await drain();
      assert.deepEqual(observed.map(o=>[o.tools,o.skill,o.text]),lent?Array(2).fill([5,true,'ask 一共花了多少']):[]);
      assert.equal(requests.length,Number(lent));
      if(!lent)assert.match(await lastWords(),notReady);
    }
  });
  await scenario('what needs no model is answered without it, and the next question goes on',async()=>{
    await ask('what do the papers say');await drain();
    assert.equal(observed.length,0);
    assert.equal(await lastWords(),'no papers yet');
    let events=await agent.session.readEvents();
    assert.deepEqual(events.filter(e=>e.type==='turn/end').map(e=>e.data.reason.kind),['completed']);
    assert.ok(!events.some(e=>e.type==='user/message'&&e.surfaceOp?.op==='replace'));
    await ask('ask 一共花了多少');await drain();
    assert.equal(requests.length,1);
    assert.deepEqual(observed[0].users,['what do the papers say','ask 一共花了多少']);
  });
  await scenario('a title asks the model nothing',async()=>{
    for(const [text,title] of [['Generate:\n'+JSON.stringify([{seq:1,text:'  他一共\n花了多少钱？'}]),'他一共 花了多少钱？'],['unreadable','案件问答']]){
      let said='';
      for await(const c of ctx.llm.stream({provider,model,purpose:'session-title',messages:[{role:'user',id:randomUUID(),
        source:{kind:'user'},content:[{type:'text',text}]}]}))if(c.type==='text-delta')said+=c.text;
      assert.equal(said,title);
    }
    assert.equal(observed.length,0);
  });
  for(const [name,read] of [['after a read',true],['before any',false]])await scenario('the time limit '+name,async()=>{
    pause={started:Promise.withResolvers(),resume:Promise.withResolvers()};
    if(read)beforeSend=()=>child.send({type:'ftdb.late',id:offered});
    await ask(read?'ask':'hold');
    if(!read){await pause.started.promise;child.send({type:'ftdb.late',id:offered});await tick();}
    await drain();
    const events=await agent.session.readEvents();
    const said=events.filter(e=>e.type==='assistant/message').at(-1).data.message.content.filter(b=>b.type==='text').map(b=>b.text).join('');
    assert.equal(said,read?'found so far':'');
    const ends=events.filter(e=>e.type==='turn/end');
    assert.equal(ends.length,1);
    assert.deepEqual(ends[0].data.reason,{kind:'aborted',reason:{kind:'hook',reason:'fundstrace/canvas-query-expired'}});
  });
  await scenario('management tools stay out until asked for, per question',async()=>{
    const keep=[], hidden=['ask_user_question','pwsh','schedule_create','skill','subagent','workflow'];
    const register=name=>ctx.tools.register({name,description:name,
      parameters:{type:'object',properties:{}},output:{schema:{type:'string'},render:()=>[]},
      async execute(){throw Error('unrequested tool');}});
    const dispose=[...keep,...hidden].map(register);
    const catalogs=[];
    let loaded=false;
    dispose.push(ctx.on('llm/stream',(request,next)=>{
      catalogs.push(request.tools.map(t=>t.name).filter(n=>!n.startsWith('mcp__fundstrace__case_')).sort());
      // One of ours and one of a plugin's own, both loaded in the middle of the turn.
      if(!loaded){loaded=true;dispose.push(register('plugin_manager'),register('wiki_search'));}
      return next();
    }));
    try{
      await ask('ask 一共花了多少');await drain();
      const usual=[...keep,management].sort(), late=['plugin_manager','wiki_search'], all=[...usual,...late,...hidden].sort();
      assert.deepEqual(catalogs.splice(0),[usual,[...usual,...late].sort()]);
      assert.deepEqual(observed.map(x=>[x.tools,x.skill,x.marked]),[[5,true,false],[5,true,true]]);
      assert.equal(requests.length,1);
      await ask('open 每天提醒我');await drain();
      assert.deepEqual(catalogs.splice(0),[usual,all]);
      await ask('ordinary');await drain();
      assert.deepEqual(catalogs.splice(0),[usual]);
      gateway.bindCanvas(1,{path});
      await ask('ordinary');await drain();
      // Without a canvas to lend, no model and no other tool is given the question.
      assert.deepEqual(catalogs.splice(0),[]);
      assert.match(await lastWords(),notReady);
      assert.equal(requests.length,1);
    }finally{for(const stop of dispose)stop();}
  });
  const {formatSessionReferenceMention}=await sdk('dsh-session-reference');
  for (const kind of ['answer','summary','clean']) await scenario('reference '+kind,async()=>{
    const source=agent;
    const reference=formatSessionReferenceMention({sessionId:source.id,label:'synthetic'});
    if(kind==='answer')tail=marker;
    if(kind==='summary')summary=marker;
    await ask(kind==='clean'?'ordinary':'ask source');await drain();
    if(kind==='summary')assert.ok(await ctx.compaction.compactNow(source,new AbortController().signal));
    tail='done';summary='brief';
    agent=await ctx.agentLoop.create(randomUUID(),{provider,model});bind();
    await ask('read '+reference);await drain();
    const allowed=kind==='clean';
    const snapshot=agent.session.deriveMessages().find(m=>m.source?.kind==='session-reference');
    assert.ok(snapshot);
    assert.equal(JSON.stringify(snapshot).includes(marker),!allowed);
    assert.equal(observed.at(-1).marked,!allowed);
    const direct=await other(agent.session);
    if(allowed){
      // The source changes only after the reference was captured.
      const target=agent;
      agent=source;bind();await ask('ask later');await drain();agent=target;bind();
    }
    assert.ok(await ctx.compaction.compactNow(agent,new AbortController().signal));
    const seed=await agent.session.readEvents();
    const restored=await ctx.agents.create({sessionId:randomUUID(),seed,agentOptions:{provider,model}});
    try {
      const expected={log:allowed,delivered:allowed};
      assert.deepEqual([direct,await other(agent.session),await other(restored.agent.session)],[expected,expected,expected]);
    } finally {await restored.dispose();}
  });
  for(const kind of ['remote','nested','missing'])await scenario('reference '+kind,async()=>{
    const source=await ctx.agents.create({sessionId:randomUUID(),agentOptions:{provider,model}});
    const target=agent;
    const mention=()=>formatSessionReferenceMention({sessionId:agent.id,label:'synthetic'});
    try {
      agent=source.agent;bind();tail=marker;
      await ask(kind==='missing'?'ordinary':'ask source');await drain();
      const ref=mention();
      agent=target;bind();
      if(kind==='remote')agent.model.select({provider:'offline-other',model});
      await ask('read '+ref);await drain();
      if(kind==='remote'){
        assert.ok(agent.session.deriveMessages().some(m=>m.source?.kind==='session-reference'));
        assert.ok(!observed.some(o=>o.provider==='offline-other'));
      }else if(kind==='nested'){
        const nested=mention();
        agent=await ctx.agentLoop.create(randomUUID(),{provider,model});bind();
        await ask('second '+nested);await drain();
        assert.ok(observed.at(-1).marked);
      }else{
        assert.deepEqual(await other(agent.session),{log:true,delivered:true});
        await source.dispose();
        assert.ok(!ctx.sessions.get(source.agent.id));
      }
      assert.deepEqual(await other(agent.session),{log:false,delivered:false});
    }finally{await source.dispose();}
  });
  const second=()=>gateway.bindCanvas(2,{caseId:'1',canvasId:'0',sessionId:agent.id,path:path2,revision:'a'.repeat(32)});
  const unbind=()=>gateway.bindCanvas(1,{path});
  const queuedTexts=()=>agent.inbox.nextTurn.map(m=>m.content[0].text);
  const settled=async()=>{
    await drain();await tick();await drain();
    assert.equal(agent.status,'idle');
    assert.equal(agent.inbox.nextStep.length,0);
    return (await agent.session.readEvents()).filter(e=>e.type==='turn/end')
      .map(e=>e.data.reason.reason?.kind??e.data.reason.kind);
  };
  for(const kind of ['head','tail','same window','both valid','deleted','claimed','closing','between turns'])await scenario('ordinary queue '+kind,async()=>{
    const ticket=second(), first=generation;
    pause={started:Promise.withResolvers(),resume:Promise.withResolvers()};
    const otherWindow=text=>ask(text,null,randomUUID(),{ticket});
    await otherWindow('hold');await pause.started.promise;
    if(kind==='tail')await otherWindow('ask C');
    await ask('ask B');
    if(kind==='deleted')await ask(null,{kind:'remove'});
    if(kind==='same window'){unbind();bind();await ask('ask C');}
    else if(kind!=='tail')await otherWindow('ask C');
    const next=agent.inbox.nextTurn.find(m=>m.content[0].text==='ask C');
    const delivered=[];
    const stop=ctx.on('llm-pi-ai/request-headers',(request,_,proceed)=>{
      const last=request.messages.at(-1);
      if(last.role==='tool'&&JSON.stringify(last).includes(marker))delivered.push(last.toolCallId);
      return proceed();
    });
    let dispose;
    if(kind==='claimed'){
      dispose=ctx.on('agent/pre-step',async ({messages},proceed)=>{
        if(messages.some(m=>m.content[0].text==='ask B')){unbind();await tick();}
        return proceed();
      },{prepend:true});
    }else if(kind==='between turns'){
      dispose=ctx.on('session/event',(session,event)=>{
        if(session===agent.session&&event.type==='turn/end'&&event.data.turn===1)unbind();
      });
    }else if(kind==='closing'){
      dispose=ctx.on('agent/turn-stopping',async ({turn})=>{
        if(turn===1){unbind();await tick();}
      });
    }else if(kind==='head'||kind==='tail')unbind();
    try{
      await tick();pause.resume.resolve();
      const outcomes=await settled();
      const both=kind==='both valid';
      const expected=both?['ask B','ask C']:['ask C'];
      assert.deepEqual(queuedTexts(),[]);
      assert.deepEqual(observed.flatMap(o=>o.inputs),['hold',...expected]);
      if(!both)assert.ok(!observed.some(o=>o.users.includes('ask B')));
      assert.deepEqual(requests,both?[first,ticket]:[kind==='same window'?generation:ticket]);
      assert.deepEqual(observed.filter(o=>o.inputs.includes('ask C')).map(o=>[o.tools,o.skill]),[[5,true]]);
      const events=await agent.session.readEvents();
      assert.equal(events.filter(e=>e.type==='user/message'&&e.data.id===next.id).length,1);
      // Check each actual tool tail, not the marker from a prior reply.
      const calls=events.filter(e=>e.type==='assistant/message')
        .flatMap(e=>e.data.message.content.filter(b=>b.type==='tool-call').map(b=>b.id));
      assert.equal(calls.length,expected.length);
      assert.deepEqual(delivered,calls);
      // After abort DSH needs a wake with the same ID. Normal completion
      // must consume the original occurrence without any reinsertion.
      const inserts=events.filter(e=>e.type==='agent/inbox/spliced'&&e.data.inserted.some(m=>m.id===next.id));
      assert.equal(inserts.length,kind==='claimed'?2:1);
      assert.equal(outcomes.includes('hook'),kind==='claimed');
    }finally{dispose?.();stop();}
  });
  for(const kind of ['stop before','stop settled','only unbind','unbind before'])await scenario('read then '+kind,async()=>{
    const first=generation,ticket=second();
    const ready=Promise.withResolvers(),finish=Promise.withResolvers();
    beforeSend=async()=>{ready.resolve();await finish.promise;};
    try{
      await ask('ask A');await ready.promise;
      await ask('ask B',null,randomUUID(),{ticket});
      const item=agent.inbox.nextTurn[0];
      const stopped=kind.startsWith('stop');
      if(kind==='unbind before'){unbind();await tick();}
      if(kind!=='only unbind')assert.ok(commands.cancel({sessionId:agent.id}).accepted);
      if(kind==='stop settled'){finish.resolve();await drain();}
      if(kind!=='unbind before'){unbind();await tick();}
      finish.resolve();
      assert.deepEqual(await settled(),stopped?['user']:['hook','completed']);
      assert.deepEqual(observed.flatMap(o=>o.inputs),stopped?['ask A']:['ask A','ask B']);
      assert.deepEqual(requests,stopped?[first]:[first,ticket]);
      assert.deepEqual(queuedTexts(),stopped?['ask B']:[]);
      if(stopped){
        assert.equal(agent.inbox.nextTurn[0].id,item.id);
        assert.ok([...grants.values()].some(g=>g.generation===ticket));
        await ask(null,{kind:'remove'},randomUUID(),{ticket});
        assert.deepEqual(queuedTexts(),[]);
      }else assert.equal(observed.filter(o=>o.text==='ask B'&&o.marked&&o.tools===5).length,1);
    }finally{finish.resolve();}
  });
  for(const kind of ['stop then unbind','stop then resume','stop then remove','unbind before delivery',
    'stop before delivery','unbind after delivery','stop after route','unbind after route',
    'stop after delivery'])await scenario('claimed input '+kind,async()=>{
    const first=generation,ticket=second();
    const send2=text=>ask(text,null,randomUUID(),{ticket});
    const returned=kind.startsWith('stop then');
    const stopped=kind.startsWith('stop');
    const routed=kind.endsWith('after route'), delivered=kind.endsWith('after delivery'), resume=kind==='stop then resume';
    const checkGrants=async expected=>{
      // The sidecar receives Main's revoke over HTTP after the driver is idle.
      for(let i=0;grants.size>expected.length&&i<100;i++)await new Promise(r=>setTimeout(r,5));
      assert.deepEqual([...grants.keys()],expected);
    };
    const received=[],tails=[],ids=messages=>messages.filter(m=>m.source?.kind==='user').map(m=>m.id);
    pause={started:Promise.withResolvers(),resume:Promise.withResolvers()};
    await send2('hold');await pause.started.promise;
    // Identical questions from distinct windows must retain independent identities.
    await ask('ask same');await send2('ask same');
    const [b,c]=agent.inbox.nextTurn, [grantB,grantC]=[...grants.keys()].slice(-2);
    const hold=agent.session.deriveMessages().find(m=>m.source?.kind==='user').id;
    let accepted,intercepted=false,cause;
    const stopClaim=ctx.on('agent/inbox/claimed',({agent:owner,message})=>{
      if(!returned||owner!==agent||message.id!==b.id||intercepted)return;
      intercepted=true;
      queueMicrotask(()=>{accepted=commands.cancel({sessionId:agent.id}).accepted;});
    });
    const interrupt=async signal=>{
      intercepted=true;
      if(stopped)accepted=commands.cancel({sessionId:agent.id}).accepted;
      else unbind();
      await tick();
      cause=signal.reason?.kind;
      signal.throwIfAborted();
    };
    const stopStream=ctx.on('llm/stream',(request,next)=>{
      if(returned||delivered||routed||intercepted||ids(request.messages).at(-1)!==b.id)return next();
      return (async function*(){
        await interrupt(request.signal);
        yield* next();
      })();
    });
    // Allow Main to receive the claim before the receiver accepts any body.
    pause.beforeReceive=async request=>{
      const batch=ids(request.messages);
      if(routed&&batch.at(-1)===b.id&&!intercepted){
        await tick();
        await interrupt(request.signal);
      }
      received.push(batch);
      const last=request.messages.at(-1);
      if(last.role==='tool'&&JSON.stringify(last).includes(marker))tails.push(last.toolCallId);
    };
    try{
      if(delivered)blocked={method:'tools/call',started:Promise.withResolvers(),resume:Promise.withResolvers()};
      pause.resume.resolve();
      if(delivered){
        await blocked.started.promise;
        if(stopped)accepted=commands.cancel({sessionId:agent.id}).accepted;
        else unbind();
        await tick();blocked.resume.resolve();
      }
      const outcomes=await settled();
      if(!returned&&!delivered)assert.equal(cause,stopped?'user':'hook');
      if(stopped){
        assert.equal(accepted,true);
        assert.deepEqual(outcomes,['completed','user']);
        assert.deepEqual(ids(agent.inbox.nextTurn),returned?[b.id,c.id]:[c.id]);
        await checkGrants(returned?[grantB,grantC]:[grantC]);
        assert.ok(!ctx.tools.getAll(agent).some(t=>t.name.startsWith(prefix)));
        assert.ok(!(await ctx.skills.list({scope:agent})).some(s=>s.name==='case-database'));
        if(kind==='stop then remove')await ask(null,{kind:'remove'});
        else if(!resume){unbind();await tick();}
        assert.deepEqual(ids(agent.inbox.nextTurn),resume?[b.id,c.id]:[c.id]);
        await checkGrants(resume?[grantB,grantC]:[grantC]);
        assert.deepEqual(received,delivered?[[hold,b.id]]:[]);
        await send2('continue');await settled();
      }else assert.deepEqual(outcomes,['completed','hook','completed']);
      const events=await agent.session.readEvents();
      const original=events.filter(e=>e.type==='user/message'&&e.surfaceOp==='append').map(e=>e.data);
      assert.deepEqual(original.filter(m=>m.id===b.id).map(m=>m.source.rpcId),
        !returned||resume?[b.source.rpcId]:[]);
      assert.equal(original.filter(m=>m.id===c.id).length,1);
      const prior=resume||delivered?[hold,b.id]:[hold], withC=[...prior,c.id];
      const expected=[...(resume?[prior,prior]:delivered?[prior]:[]),withC,withC];
      if(stopped)expected.push([...withC,ids(original).at(-1)]);
      assert.deepEqual(received,expected);
      assert.deepEqual(ids(agent.session.deriveMessages()),expected.at(-1));
      assert.deepEqual(requests,resume||delivered?[first,ticket]:[ticket]);
      const calls=events.filter(e=>e.type==='assistant/message').flatMap(e=>
        e.data.message.content.filter(b=>b.type==='tool-call').map(b=>b.id));
      assert.equal(calls.length,requests.length);
      assert.deepEqual(tails,delivered?calls.slice(1):calls);
      assert.ok(observed.every(o=>o.tools===5&&o.skill));
      assert.deepEqual(issues,[]);
      assert.deepEqual(queuedTexts(),[]);
      assert.ok(!ctx.tools.getAll(agent).some(t=>t.name.startsWith(prefix)));
      if(kind==='unbind before delivery'){
        const restored=await ctx.agents.create({sessionId:randomUUID(),seed:events,agentOptions:{provider,model}});
        try{assert.deepEqual(ids(restored.agent.session.deriveMessages()),withC);}
        finally{await restored.dispose();}
      }
    }finally{stopClaim();stopStream();}
  });
  await scenario('undelivered input with reference',async()=>{
    const ref=formatSessionReferenceMention({sessionId:agent.id,label:'synthetic'});
    await ask(marker);await drain();
    agent=await ctx.agentLoop.create(randomUUID(),{provider,model});bind();
    const ticket=second();
    observed.length=0;
    const stop=ctx.on('llm/stream',(request,next)=>{
      if(request.sessionId!==agent.id||!request.messages.some(m=>m.source.kind==='session-reference'))return next();
      return (async function*(){
        unbind();await tick();request.signal.throwIfAborted();
        yield* next();
      })();
    });
    try{
      await ask('withheld '+ref);
      assert.deepEqual(await settled(),['hook']);
    }finally{stop();}
    const events=await agent.session.readEvents();
    const reference=events.find(e=>e.type==='user/message'&&e.data.source.kind==='session-reference');
    assert.ok(JSON.stringify(reference?.data.content)?.includes(marker));
    // Taken from the model only: the panel shows appended events, so a reload finds the question and that it was stopped.
    assert.deepEqual(events.filter(e=>e.type==='user/message'&&e.surfaceOp==='append'&&e.data.source.kind==='user')
      .map(e=>e.data.content[0].text.startsWith('withheld ')),[true]);
    assert.equal(events.findLast(e=>e.type==='turn/end').data.reason.kind,'aborted');
    assert.deepEqual(observed,[]);
    await ask('plain',null,randomUUID(),{ticket});await drain();
    // No tool calls: the original local events alone must exclude raw log contribution.
    assert.deepEqual(await other(agent.session),{log:false,delivered:true});
    assert.deepEqual(requests,[]);
    assert.deepEqual(observed.map(o=>[o.users,o.marked]),[[['plain'],false],[['plain'],false]]);
  });
  for(const kind of ['expired first','expired last','both valid','unregistered','expired before steer'])await scenario('mixed '+kind,async()=>{
    const ticket=second();
    pause={started:Promise.withResolvers(),resume:Promise.withResolvers()};
    await ask('hold');await pause.started.promise;
    const first=generation;
    await ask('ask B');await ask(null,{kind:'steer'});
    const interrupted=kind==='expired before steer';
    if(interrupted)bind('2','b'.repeat(32));
    await ask('ask C',null,randomUUID(),{ticket:kind==='unregistered'?ticket+100:ticket,mode:'steer'});
    // With no content returned on hold, revocation aborts this turn.
    // Native steer then queues C for the next turn. Also cover both
    // messages already steered together before the first grant expires.
    const texts=items=>items.map(message=>message.content[0].text);
    assert.deepEqual(texts(agent.inbox.nextStep),interrupted?['ask B']:['ask B','ask C']);
    assert.deepEqual(texts(agent.inbox.nextTurn),interrupted?['ask C']:[]);
    if(kind==='expired first')bind('2','b'.repeat(32));
    if(kind==='expired last')second();
    pause.resume.resolve();await settled();
    assert.deepEqual(queuedTexts(),[]);
    const active=observed.filter(o=>o.tools===5&&o.text!=='hold');
    const inputs=active.flatMap(o=>o.inputs);
    for(const text of ['ask B','ask C']){
      const expired=text==='ask B'?(interrupted||kind==='expired first'):kind==='expired last';
      const plain=kind==='unregistered'&&text==='ask C';
      assert.equal(inputs.filter(t=>t===text).length,Number(!expired&&!plain),text);
      if(expired)assert.ok(!observed.some(o=>o.users.includes(text)));
      else if(plain){assert.ok(!observed.some(o=>o.inputs.includes(text)));assert.match(await lastWords(),notReady);}
      else assert.ok(active.some(o=>o.text===text&&o.marked&&o.skill));
    }
    assert.deepEqual(requests,kind==='both valid'?[first,ticket]:[interrupted||kind==='expired first'?ticket:first]);
  });
  for(const next of ['ask new','format only'])await scenario('same window '+next,async()=>{
    pause={started:Promise.withResolvers(),resume:Promise.withResolvers()};
    await ask('hold');await pause.started.promise;
    await ask('ask old');await ask(null,{kind:'steer'});
    bind('0','b'.repeat(32));
    await ask(next,null,randomUUID(),{mode:'steer'});
    pause.resume.resolve();await drain();
    assert.ok(!observed.some(o=>o.users.includes('ask old')));
    assert.equal(observed.filter(o=>o.inputs.includes(next)&&o.tools===5&&o.skill).length,1);
    assert.deepEqual(requests,next==='ask new'?[generation]:[]);
  });
  for(const kind of ['keep','verify','remove','expire','stop','user stop'])await scenario('two windows '+kind,async()=>{
    const ticket=second();
    const first=generation;
    blocked={method:kind==='verify'?'verify':'tools/call',started:Promise.withResolvers(),resume:Promise.withResolvers()};
    await ask('ask A');await blocked.started.promise;
    await ask('ask B',null,randomUUID(),{ticket});
    assert.equal(agent.inbox.nextTurn.length,1);
    if(kind==='remove')await ask(null,{kind:'remove'},randomUUID(),{ticket});
    if(kind==='expire')second();
    if(kind==='user stop')assert.ok(commands.cancel({sessionId:agent.id}).accepted);
    bind('2');await tick();
    if(kind==='stop')agent.cancel({kind:'user'});
    blocked.resume.resolve();blocked=null;
    await drain();await tick();await drain();
    const keep=kind==='keep'||kind==='verify';
    assert.equal(observed.filter(o=>o.text==='ask B'&&o.marked&&o.tools===5).length,Number(keep));
    assert.equal(observed.some(o=>o.text==='ask A'&&o.marked),false);
    assert.deepEqual(requests,keep?[first,ticket]:[first]);
    if(!keep)assert.ok(!observed.some(o=>o.text==='ask B'));
    if(kind==='user stop'){
      // The official stop preserves B for manual handling.
      assert.equal(agent.inbox.nextTurn.length,1);
      await ask(null,{kind:'remove'},randomUUID(),{ticket});
    }
  });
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
    if(wanted)assert.ok(observed.some(o=>o.tools===5&&o.skill&&o.marked));
  });
  await scenario('rejected edit preserves original',async()=>{
    pause={started:Promise.withResolvers(),resume:Promise.withResolvers()};
    await ask('hold');await pause.started.promise;await ask('ask B');
    const result=await submit(null,{kind:'edit',content:[{type:'text',text:' '}]})();
    assert.equal(result.ok,false);
    pause.resume.resolve();await drain();
    assert.ok(observed.some(o=>o.text==='ask B' && o.marked && o.tools===5));
  });
  await scenario('rejection',async()=>{
    const r=await submit([{type:'file',receiptId:'expired'}])();
    assert.equal(r.error.code,'session/attachment-invalid');await drain();
  });
  await scenario('duplicate',async()=>{
    const id=randomUUID(); for(let i=0;i<2;i++){await ask('normal',null,id);await drain();}
    assert.equal(observed.length,1);
  });
  await scenario('ordinary parameter error',async()=>{
    rejectQuery=true;
    try{await ask('ask incorrect');await drain();}finally{rejectQuery=false;}
    assert.ok(observed.at(-1).rejected);
  });
  // Same Node runtime and per-Agent registry as the PTC preset. Programs
  // use the synthetic MCP schema in the isolated test home only.
  for(const name of ['fs-local','working-directory','subprocess-local','sandbox-policy','sandbox-local','ptc-runtime-node']){
    const mod=await sdk('dsh-'+name);
    await ctx.plugin(mod.default,name==='working-directory'?{defaultDirectory:process.env.HOME}:undefined);
  }
  for(const what of ['success','ordinary','valid failure','revoke','revision'])await scenario('ptc '+what,async()=>{
    await agent.ctx.plugin(await sdk('dsh-tool-registry-ptc'));
    const stale=['revoke','revision'].includes(what);
    if(stale)beforeSend=async()=>{if(what==='revoke')bind('2');else valid=false;await tick();};
    await ask('ptc '+what);await drain();
    beforeSend=null;
    const events=await agent.session.readEvents();
    const result=events.find(e=>e.type==='tool/result')?.data.message;
    const child=events.find(e=>e.type==='tool/ptc-dispatch');
    assert.ok(result);
    console.log('PTC',what,{child:child?.data.name,error:result.isError,marked:JSON.stringify(result).includes(marker)});
    assert.equal(!!result.isError,what!=='success');
    if(what==='ordinary'){
      assert.ok(observed.at(-1).ordinary);
      return;
    }
    assert.equal(child?.data.isError,false);
    assert.equal(requests.length,1);
    assert.ok(JSON.stringify(result).includes(marker));
    assert.equal(observed.some(o=>o.marked),!stale);
    valid=true;bind('0','b'.repeat(32));await ask('continue');await drain();
    assert.equal(observed.at(-1).text,'continue');
    assert.equal(observed.at(-1).marked,!stale);
    assert.equal(observed.at(-1).ordinary,!stale&&what!=='success');
    await ask('ptc follow');await drain();
    const follow=(await agent.session.readEvents()).findLast(e=>e.type==='tool/result').data.message;
    assert.ok(!follow.isError);
    assert.equal(JSON.stringify(follow).includes(marker),!stale);
    assert.equal(JSON.stringify(follow).includes('no state'),stale);
    if(stale){
      const restored=await ctx.agents.create({sessionId:randomUUID(),seed:events,agentOptions:{provider,model}});
      try{
        agent=restored.agent;bind();
        await agent.ctx.plugin(await sdk('dsh-tool-registry-ptc'));
        await ask('reopen');await drain();
        assert.equal(observed.at(-1).text,'reopen');
        assert.equal(observed.at(-1).marked,false);
      }finally{await restored.dispose();}
    }
  });
}finally{
  await gateway.dispose();api.close();await ctx.fiber.dispose();
}
assert.deepEqual(failed,[]);
