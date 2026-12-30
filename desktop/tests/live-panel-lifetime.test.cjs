'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const live = fs.readFileSync(path.join(__dirname, '../../docs/prototypes/agent-workbench/live.js'), 'utf8');
const bridge = fs.readFileSync(path.join(__dirname, '../harness/client/embed/client.js'), 'utf8');

test('replacing the main Session waits for the previous sidebar and rechecks navigation', async () => {
  const code = bridge.slice(bridge.indexOf('let selection = 0;'), bridge.indexOf('async function workspace()'));
  for (const change of ['none', 'superseded', 'detached', 'upstream', 'disposed']) {
    let selected = 'SYN-old', valid = true, finish;
    const opened = [];
    const opening = new Promise(resolve => { finish = resolve; });
    const state = { disposed:false, current:null, source:'controllerOperation', emit() {},
      uiSession:{adapter:{current:{getSnapshot:()=>({key:selected})}}},
      ctx:{
        sessions:{using:async (id,options,act)=>{
          assert.equal(id,'SYN-old');
          assert.equal(options.source,'controllerOperation');
          await opening;
          return act();
        }},
        uiWorkspace:{openSession(id){opened.push(id);selected=id;}},
      }};
    const open = vm.runInNewContext(code+';openConversation',state);
    const result = open('SYN-new', () => valid);
    assert.deepEqual(opened, []);
    if (change === 'superseded') await open('SYN-old');
    if (change === 'detached') valid = false;
    if (change === 'upstream') selected = 'SYN-branch';
    if (change === 'disposed') state.disposed = true;
    finish();
    assert.equal(await result, change === 'none');
    assert.deepEqual(opened,change === 'none' ? ['SYN-new'] : change === 'superseded' ? ['SYN-old'] : []);
  }
});

test('the previous sidebar retention notification cannot undo a panel selection', async () => {
  const apply = live.slice(live.indexOf('let switching = null;'), live.indexOf('  const ready ='));
  const show = live.slice(live.indexOf('async function showSession('), live.indexOf('async function sessionFor('));
  const rows = ['SYN-old','SYN-requested','SYN-branch'].map(harnessId=>({harnessId}));
  const selected = [], published = [];
  const env = {
    queryChanged:()=>published.push(env.state.current),
    state:{current:rows[0].harnessId}, active:rows[1], connected:()=>true,
    dock:()=>({}), creating:0, seen:new Set(), removed:new Set(), owners:()=>({}), known:new Map(), canvas:'0',
    sessions:new Map(rows.map(row=>[row.harnessId,row])), workspaceId:'SYN', onSessions:null,
    activate:session=>selected.push(session.harnessId), claim(){}, invalidate(){},
    frame:{style:{}}, syncComposer(){}, embed:{},
  };
  const api = vm.runInNewContext(apply+show+';({apply,showSession})',env);
  env.embed.open = async () => {
    api.apply({current:rows[0].harnessId,sessions:[]});
    assert.deepEqual(selected, []);
    api.apply({current:rows[2].harnessId,sessions:[]});
    return false;
  };
  assert.equal(await api.showSession(rows[1]),false);
  assert.deepEqual(selected, ['SYN-branch']);
  api.apply({current:rows[0].harnessId,sessions:[]});
  assert.deepEqual(selected, ['SYN-branch','SYN-old']);
  assert.deepEqual(published, ['SYN-old','SYN-branch','SYN-old']);
});

test('a cloned canvas never claims another canvas’s unsent draft', async () => {
  const code = live.slice(live.indexOf('async function sessionFor('),live.indexOf('  return {\n    frame, ready,'));
  for (const owner of [undefined, '0', '1', '2']) {
    const claims = [], created = [], opened = [];
    const active = {};
    const acquire = vm.runInNewContext(code+';sessionFor',{
      active, ready:Promise.resolve(), connected:()=>true, creating:0,
      canvas:'1', workspaceId:'SYN-workspace', sessions:new Map([['new',active]]),
      state:{sessions:[{workspaceId:'SYN-workspace',blank:true,id:'SYN-empty'}]},
      owners:()=>({'SYN-empty':owner}), claim:id=>claims.push(id),
      embed:{create:async id=>{created.push(id);return 'SYN-minted';}},
      showSession:async session=>opened.push(session.harnessId),
    });
    const expected = owner === '1' ? 'SYN-empty' : 'SYN-minted';
    assert.equal(await acquire(active), expected);
    assert.deepEqual(claims,[expected]);
    assert.deepEqual(opened,[expected]);
    assert.deepEqual(created,owner === '1' ? [] : ['SYN-workspace']);
  }
});

function panel() {
  const events = [], queued = [];
  const frameElement = { isConnected:true, dataset:{caseId:'1'} };
  let resolve, reject;
  const opening = new Promise((done, fail) => { resolve = done; reject = fail; });
  const dock = {
    caseOf:()=>'1', canvasOf:()=>'0', harness:()=>opening,
    annotationsChanged:()=>events.push('annotations'),
    startupReport:status=>events.push(status),
  };
  const window = { frameElement, addEventListener() {},
    parent:{agentPreviewDock:dock, addEventListener() {},removeEventListener() {}} };
  const element = () => ({ style:{}, append() {}, setAttribute() {}, classList:{remove() {}} });
  const document = { documentElement:{toggleAttribute() {}},createElement:element,
    querySelector:selector=>selector==='#transcripts'?element():null };
  const {connectLive} = vm.runInNewContext(live.replaceAll('export function ', 'function ')+'\n;({connectLive})',
    {window,document,queueMicrotask:f=>queued.push(f),setTimeout,clearTimeout});
  const api=connectLive({state:state=>events.push(state)},()=>events.push('invalidated'),{sessions:new Map()});
  return {api,events,resolve,reject,queued,window,frameElement};
}

for(const detached of ['removed','self','active'])test('late Harness open rejection with panel '+detached,async()=>{
  const {api,events,reject,queued,window,frameElement}=panel();
  api.select({harnessId:'SYN-prior'});
  if(detached!=='active'){
    frameElement.isConnected=false; window.frameElement=null;
    window.parent=detached==='removed'?null:window;
  }
  reject(new Error('SYN cancelled'));
  await assert.rejects(api.ready,/SYN cancelled/);
  for(const callback of queued)callback();
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(events,detached==='active'?['ready','lost','invalidated','failed','annotations']:['ready']);
});

for (const change of ['removed panel', 'replaced document']) test('a late composer cannot guard focus after a '+change, async () => {
  const {api,events,resolve,frameElement}=panel();
  let loaded;
  api.frame.addEventListener=(name,callback)=>{if(name==='load')loaded=callback};
  api.frame.contentDocument={defaultView:{FundsHarnessEmbed:{}}};
  resolve('/synthetic/');
  await new Promise(done=>setImmediate(done));
  loaded();
  // The ready event has resolved, but focus is not claimed until the next microtask.
  if(change==='removed panel')frameElement.isConnected=false;
  else api.frame.contentDocument={defaultView:{}};
  Object.defineProperty(api.frame.contentDocument,'documentElement',{get:()=>assert.fail('retired focus owner')});
  await assert.rejects(api.ready,/Superseded/);
  if(change==='removed panel')assert.deepEqual(events,[]);
});

test('workspace list waits for the Host and discards a switch away and back while opening', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../../docs/prototypes/agent-workbench/outputs.js'), 'utf8');
  const refreshCode = source.slice(source.indexOf('let dirty = false;'), source.indexOf('function paintDot()'));
  const calls = [], openings = [];
  const state = {
    window:{FundsAgentWorkbench:{}}, caseId:'1', generation:1, refreshing:null, loaded:false,
    dock:()=>({harnessPath:()=>new Promise(resolve=>openings.push(resolve))}),
    fetch:async url=>{calls.push(url);return {ok:true,json:async()=>[]}},
    files:null, meta:{seen:{},unread:{},src:{},diff:{}},saveMeta(){},paintDot(){},menu:{matches:()=>false},
  };
  const refresh = vm.runInNewContext(refreshCode+';refresh',state);
  const old = refresh();
  assert.deepEqual(calls, []);
  state.generation += 2;
  state.refreshing = null;
  const current = refresh();
  openings[0]('/old/');
  await old;
  assert.deepEqual(calls, []);
  assert.equal(state.loaded,false);
  openings[1]('/new/');
  await current;
  assert.deepEqual(calls,['/__agent/outputs/list']);
  assert.equal(state.loaded,true);
});

function transferPreview(id, preview, harness) {
  const source = fs.readFileSync(path.join(__dirname, '../../docs/prototypes/agent-workbench/outputs.js'), 'utf8');
  const methods = source.slice(source.indexOf('function openTransfer('), source.indexOf('// Mount only the current case'));
  const makeFrame = () => ({ contentDocument:{}, contentWindow:{}, hasAttribute:()=>false, removeAttribute(){} });
  const caseFrame = makeFrame(), toolsFrame = makeFrame();
  class File { constructor(name){ this.name = name; } }
  const context = {caseId:id, generation:1};
  const calls = [];
  const state = {
    caseFrame, toolsFrame, frame:caseFrame, caseId:id, generation:1, caseContext:()=>context,
    nav:{page:'transfer'}, window:{fundsTransfer:{previewPath:file=>'/synthetic/'+file.name}},
    meta:{diff:{}}, File, sync(){}, finishOpening(){}, enter(){state.nav.page='outputs';},
    sessionFor:()=>null, page:{hasAttribute:()=>false}, body:{}, gone:{}, view:null, fileSession:null,
    preparing(){}, cancelPrewarm:null, previousFile:null, fullScreen(){}, setTimeout(){}, TOOL_TABS:new Set(),
    fileAddress:(session,path)=>session+path, unavailable:()=>calls.push('unavailable'),
    dock:()=>({previewSession:preview, harnessPath:()=>{calls.push('case');return harness();},
      toolsPath:()=>{calls.push('tools');return '/tools';}}),
  };
  const methodsUnderTest = vm.runInNewContext(methods+';({openTransfer,transferAddress})',state);
  function open(name) {
    state.nav.page='transfer';
    assert(methodsUnderTest.openTransfer(new File(name)));
  }
  return {calls, context, state, open, address:methodsUnderTest.transferAddress, caseFrame, toolsFrame};
}

test('a cold case resolves the original only inside its own host, never the tools document', async () => {
  const t=transferPreview('A',async()=>null,async()=>'/case-A/');
  t.open('first.csv');
  await new Promise(setImmediate);
  assert.deepEqual(t.calls,['case']);
  assert(t.caseFrame.src.startsWith('/case-A/'));
  assert(!t.caseFrame.src.includes('first.csv'));
  assert.equal(t.toolsFrame.src,undefined);
  assert.equal(t.address(t.toolsFrame.contentWindow,1,'tool'),null);
  assert.equal(t.address(t.caseFrame.contentWindow,1,'worker'),'worker/synthetic/first.csv');
  t.context.caseId='B';
  assert.equal(t.address(t.caseFrame.contentWindow,1,'worker'),null);
  t.context.caseId='A';
  t.context.generation+=2;
  assert.equal(t.address(t.caseFrame.contentWindow,1,'worker'),null);
});

test('late session and host lookups lose the original across a switch back or a new Open', async () => {
  for (const waitFor of ['session','path']) {
    let resume;
    const gate=new Promise(resolve=>{resume=resolve;});
    const t=transferPreview('A',async()=>waitFor==='session'?gate:'S',async()=>gate);
    t.open('old.txt');
    await new Promise(setImmediate);
    t.context.generation+=2;
    resume(waitFor==='session'?'S':'/case-A/');
    await new Promise(setImmediate);
    assert.equal(t.caseFrame.src,undefined);
    assert.equal(t.toolsFrame.src,undefined);
    assert.equal(t.address(t.caseFrame.contentWindow,1,'S'),null);
  }
  const t=transferPreview('A',async()=>'S',async()=>'/case-A/');
  t.open('first.csv');
  await new Promise(setImmediate);
  t.open('second.csv');
  assert.equal(t.address(t.caseFrame.contentWindow,1,'S'),null);
  await new Promise(setImmediate);
  assert.equal(t.address(t.caseFrame.contentWindow,2,'different'),null);
  assert.equal(t.address(t.caseFrame.contentWindow,2,'S'),'S/synthetic/second.csv');
});

test('only a file selected without an active case can use the tools session', async () => {
  const t=transferPreview('',async()=>assert.fail('no case'),async()=>assert.fail('no case'));
  t.open('public.txt');
  await new Promise(setImmediate);
  assert.deepEqual(t.calls,['tools']);
  assert(t.toolsFrame.src.startsWith('/tools#'));
  assert.equal(t.address(t.caseFrame.contentWindow,1,'S'),null);
  assert.equal(t.address(t.toolsFrame.contentWindow,1,'S'),'S/synthetic/public.txt');
  t.context.caseId='A';
  assert.equal(t.address(t.toolsFrame.contentWindow,1,'S'),null);
});

test('URL launch restores only a registered transfer page, never an empty document host',()=>{
  const source=fs.readFileSync(path.join(__dirname,'../../static/app-navigation.js'),'utf8');
  const start=source.lastIndexOf('const requested=');
  const boot=source.slice(start,source.indexOf('\n  });',start));
  assert(start>0 && boot.includes('show('));
  for(const [requested,registered,expected] of [
    ['home',true,'home'],['transfer',true,'transfer'],['transfer',false,'home'],
    ['outputs',true,'home'],['analysis',false,'analysis'],['accounts',false,'accounts']]){
    let actual;
    vm.runInNewContext(boot,{window:{FundsEarlyNavigation:{take:()=>requested}},
      extraPages:new Set(registered?['transfer','outputs']:[]),show:s=>{actual=s;}});
    assert.equal(actual,expected);
  }
});

test('publishing a binding never reads a browser error document through its WindowProxy', () => {
  const source = fs.readFileSync(path.join(__dirname, '../../docs/prototypes/agent-workbench/dock.js'), 'utf8');
  const start = source.indexOf('  function publish()');
  const end = source.indexOf('  function bind()', start);
  const helper = source.match(/  const panelOf = .*;/)?.[0] || '';
  assert.ok(start >= 0 && end > start);
  let calls = 0;
  const frame = {
    contentDocument:null,
    get contentWindow() {throw new Error('SYN inaccessible frame');},
  };
  const publish = vm.runInNewContext(helper + '\n' + source.slice(start,end) + '\npublish', {
    current:frame, scope:()=>({caseId:'2'}), options:()=>[], cases:{}, canvases:{},
  });
  publish();
  assert.equal(calls,0);
  frame.contentDocument = {defaultView:{agentPreviewPanel:{bind(binding){
    assert.equal(binding.caseId,'2');calls++;
  }}}};
  publish();
  assert.equal(calls,1);
});

test('a failed inner navigation cannot attach shortcuts or consume wheel events', () => {
  const source = fs.readFileSync(path.join(__dirname, '../../docs/prototypes/agent-workbench/app.js'), 'utf8');
  const wheel = source.slice(source.indexOf('function wheelTranscript('), source.indexOf('chromeHeader.addEventListener(\'wheel\''));
  const bind = source.slice(source.indexOf('let liveBound='),source.indexOf('function syncMessages('));
  let load;
  const frame = {contentDocument:null, addEventListener(type,fn){if(type==='load')load=fn;},
    get contentWindow(){throw new Error('SYN inaccessible frame');}};
  const api = vm.runInNewContext(wheel+bind+';({bindFrame,wheelTranscript})',
    {liveMode:true,embedded:true,bots:{frame},syncTranscriptInsets(){},
      window:{parent:{FundsConversationShortcuts:{attachWindow:()=>assert.fail()}}}});
  api.bindFrame({});
  load();
  api.wheelTranscript({deltaY:5,deltaX:0,preventDefault:()=>assert.fail()},frame);
});

test('file close respects a real pending version and never queries an inaccessible frame', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../../docs/prototypes/agent-workbench/outputs.js'), 'utf8');
  const functions = source.slice(source.indexOf('function editingFile('),source.indexOf('function openActions('))
    + source.slice(source.indexOf('async function confirmFileClose()'),source.indexOf('window.FundsAgentOutputs ='));
  const caseFrame = {contentDocument:null, get contentWindow(){throw new Error('SYN inaccessible frame');}};
  const api = vm.runInNewContext(functions+';({confirmFileClose,editingFile})',{caseFrame,workspaceFile:id=>({id})});
  assert.ok(!api.editingFile('SYN'));
  assert.equal(await api.confirmFileClose(),true);
  caseFrame.contentDocument={defaultView:{FundsEditingFiles:()=>['SYN'],FundsPendingFileVersion:()=>true,
    FundsConfirmFileClose:async()=>false}};
  assert.equal(api.editingFile('SYN'),true);
  assert.equal(await api.confirmFileClose(),false);
});

test('pending, cancelled and in-page navigation keep the active document until a main-frame commit', () => {
  const {EventEmitter} = require('node:events');
  const source = fs.readFileSync(path.join(__dirname,'../main.cjs'),'utf8');
  const start = source.indexOf('const contentsId = contents.id;');
  const end = source.indexOf('windows.add(win)',start);
  assert.ok(start > 0 && end > start);
  const contents = Object.assign(new EventEmitter(), {id:7});
  const events = [];
  const agentGateway = {closeAll:id=>events.push(['revoke',id]), forget:id=>events.push(['forget',id])};
  vm.runInNewContext(source.slice(start,end), {contents,agentWorkbench:true,agentGateway});
  contents.emit('did-start-navigation',{},'http://127.0.0.1/workspace/',false,true);
  contents.emit('did-fail-load',{},-3,'ERR_ABORTED','http://127.0.0.1/workspace/',true);
  contents.emit('did-navigate-in-page',{},'#tools',true);
  contents.emit('did-frame-navigate',{},'about:blank',200,'OK',false);
  assert.deepEqual(events,[]);
  contents.emit('did-start-navigation',{},'http://127.0.0.1/workspace/',false,true);
  assert.deepEqual(events,[]);
  contents.emit('did-navigate',{},'http://127.0.0.1/workspace/',200,'OK');
  assert.deepEqual(events,[['revoke',7]]);
  contents.emit('destroyed');
  assert.deepEqual(events,[['revoke',7],['forget',7]]);
});

test('approved quit waits for both business views even if native close returns first', async () => {
  const {EventEmitter} = require('node:events');
  const source = fs.readFileSync(path.join(__dirname,'../main.cjs'),'utf8');
  const start = source.indexOf('async function closeAgentWindows()');
  const end = source.indexOf('if (modelTrial && app.isPackaged)', start);
  assert.ok(start > 0 && end > start);
  const windows = new Set(), shells = new Map(), calls = [];
  const views = [0,1].map(index=>{
    const contents = Object.assign(new EventEmitter(),{isDestroyed:()=>false});
    const win = {isDestroyed:()=>false,close(){calls.push(index);windows.delete(win);}};
    windows.add(win);shells.set(win,{contents});
    return contents;
  });
  let finished=false;
  const close = vm.runInNewContext(source.slice(start,end)+';closeAgentWindows',{windows,shells});
  const quit=close().then(()=>{finished=true;});
  assert.deepEqual(calls,[0,1]);
  views[1].emit('destroyed');
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(finished,false);
  views[0].emit('destroyed');
  await quit;
  assert.equal(finished,true);
});

test('cancelled quit keeps the live gateway and an approved update waits for the view and services', async () => {
  const source=fs.readFileSync(path.join(__dirname,'../main.cjs'),'utf8');
  const close=source.slice(source.indexOf('async function closeAgentWindows()'),source.indexOf('if (modelTrial && app.isPackaged)'));
  const before=source.slice(source.indexOf("  app.on('before-quit'"),source.indexOf("  app.on('window-all-closed'"));
  const {EventEmitter} = require('node:events');
  const calls=[],app=new EventEmitter(),contents=Object.assign(new EventEmitter(),{isDestroyed:()=>false});
  const win={isDestroyed:()=>false,close(){calls.push('close');}};
  const ctx=vm.createContext({
    windows:new Set([win]),shells:new Map([[win,{contents}]]),app,console,clearInterval,updateTimer:null,
    quitting:false,checkingQuit:false,quitApproved:false,shutdownComplete:false,installUpdate:true,
    previewFrame:()=>true,confirmAllFileWindows:async()=>false,preparation:null,temporaryRoot:null,
    agentGateway:{dispose:async()=>calls.push('gateway')},harnessUnpack:null,sourceCopyService:null,modelService:null,
    transferHost:{dispose:async()=>calls.push('transfers')},
    harnessSettings:{dispose:async()=>{calls.push('settings');return true;}},
    backend:{stop:async()=>{calls.push('backend');return true;}},
    updateService:{snapshot:()=>({phase:'installing'}),install:()=>calls.push('install')},
  });
  vm.runInContext(close+before,ctx);
  const quit=async()=>{app.emit('before-quit',{preventDefault(){}});await new Promise(resolve=>setImmediate(resolve));};
  await quit();
  assert.deepEqual(calls,[]);
  ctx.quitApproved=true;
  await quit();
  assert.deepEqual(calls,['transfers','close']);
  contents.emit('destroyed');
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(calls,['transfers','close','gateway','settings','backend','install']);
});

test('only the current live Session lends a canvas, and folding leaves the same registration alone', () => {
  const dock = fs.readFileSync(path.join(__dirname, '../../docs/prototypes/agent-workbench/dock.js'), 'utf8');
  const subject = {caseId:'1', canvasId:'4', generation:2, canvasGeneration:7};
  const liveSession = {id:'SYN1',workspaceId:'work'};
  const owner = {SYN1:'4'};
  const window = {addEventListener() {}};
  const panel = {connected:()=>true, embed:{}, active:{harnessId:'SYN1'}, state:{current:'SYN1',state:{},sessions:[liveSession]},
    caseId:'1',canvas:'4', workspaceId:'work', removed:new Set(), owners:()=>owner, dock:()=>({caseOf:()=> '1.born'}),
    window, frame:{src:'http://127.0.0.1/__agent/fixture/'}, URL};
  vm.runInNewContext(live.slice(live.indexOf('  const created = dock()'),live.indexOf('  async function readRemoved()')),panel);
  const issued = [];
  const current = {dataset:{caseId:'1',canvasId:'4'},contentDocument:{defaultView:window}};
  const state = {lastGraph:{analysis_revision:'a'.repeat(32)}};
  const sync = vm.runInNewContext(dock.slice(dock.indexOf('  let lastQuery'),dock.indexOf('  function bind()'))+';syncQuery',
    {live:true,window:{FundsAgentWorkbench:{bindCanvas:s=>issued.push(s)}},state,current,scope:()=>subject,
      caseContext:()=>subject,caseStamp:()=> 'born'});
  sync();
  current.hidden=true; sync(); current.hidden=false; sync();
  assert.equal(issued.length,1);
  assert.equal(issued[0].sessionId,'SYN1');
  assert.equal(issued[0].path,'/__agent/fixture/');
  subject.canvasGeneration += 2;
  sync();
  assert.equal(issued.length,2);
  state.lastGraph.analysis_revision='b'.repeat(32);
  sync();
  assert.equal(issued.at(-1).revision,'b'.repeat(32));
  for (const [target,key,value] of [[panel.state,'current','SYN2'],[owner,'SYN1','5'],[liveSession,'archived',true],
    [subject,'caseId','2'],[subject,'canvasId','5'],[state,'lastGraph',{}],[panel,'connected',()=>false]]) {
    const before=target[key];
    target[key]=value; sync();
    assert.deepEqual({...issued.at(-1)},{path:'/__agent/fixture/'});
    target[key]=before; sync();
    assert.equal(issued.at(-1).sessionId,'SYN1');
  }
});

test('a sending composer keeps the original generation across paint, attachment serialization and ABA', async () => {
  const {installTransport} = await import('../harness/workbench/canvas-plugin.mjs');
  const start = bridge.indexOf('const generation = id => window.parent.FundsQueryGeneration');
  const end = bridge.indexOf('let annotations;',start);
  assert.ok(start > 0 && end > start);
  let phase='plain', publish, generation=7;
  const state={getSnapshot:()=>({phase}), subscribe:listener=>{publish=listener;return ()=>{};}};
  const env={window:{parent:{FundsQueryGeneration:()=>generation}},current:'s1',previewing:false,Headers,
    ctx:{conversation:{input:{for:()=>({state})}}},
    fetch:(url,init)=>({url,body:init.body,generation:new Headers(init.headers).get('x-ft-canvas-generation')})};
  const stop=vm.runInNewContext('('+installTransport.toString()+')();'+bridge.slice(start,end)+
    ';watchSubmission({session:{sessionId:"s1"}})',env);
  function post(requestId,method='session/prompt') {
    const body=JSON.stringify({method,payload:{args:{request:{sessionId:'s1',requestId}}}});
    const result=env.__DSH_TRANSPORT__.fetch('api/'+method,{body});
    assert.equal(result.body,body);
    return result.generation;
  }
  for (const change of [1,2,0]) {
    const before=generation;
    phase='sending';publish();
    await new Promise(resolve=>setImmediate(resolve));
    generation+=change;publish();
    assert.equal(post('first'),String(before));
    assert.equal(post('other'),null);
    phase='plain';publish();
    assert.equal(post('late'),null);
  }
  assert.equal(post('edit','session/updateQueue'),String(generation));
  assert.equal(post('other','session/rename'),null);
  stop();
});

test('a panel send waiting for a Session cannot acquire the binding published after the click', async () => {
  const submit = live.slice(live.indexOf('async perform(session,'),live.indexOf('// Text the panel kept'));
  const lookup = bridge.slice(bridge.indexOf('const generation = id =>'),bridge.indexOf('let annotations;'));
  const send = bridge.slice(bridge.indexOf('async send(id, text'),bridge.indexOf('async command(id, line)'));
  for (const [id, before, after] of [['S', null, 2], [null, null, 2], ['S', 2, 4], ['S', 4, 4]]) {
    const opening = Promise.withResolvers();
    const active = {harnessId:id};
    const frame = {contentWindow:{}};
    let current = before, received;
    const window = {FundsQueryGeneration:(sender,sessionId) =>
      sender===frame.contentWindow && sessionId==='S' ? current : null};
    const client = {parent:window};
    frame.contentWindow = client;
    const embed = vm.runInNewContext(lookup+';({'+send+'})', {
      window:client, current:'S', previewing:false, crypto,
      face:async()=>({prompt(_content,_mode,_signal,requestId){
        received=client.FundsQueryRequest('session/prompt',{sessionId:'S',requestId});
        return {ok:true};
      }}),
    });
    const panel = vm.runInNewContext('({'+submit+'})', {window,frame,embed,active,invalidate(){},
      sessionFor:()=>opening.promise,showSession:async()=>true});
    const done = panel.perform(active,'run','',{text:'synthetic'});
    assert.equal(active.submitting,true);
    current=after;
    active.harnessId='S';
    opening.resolve('S');
    assert.equal((await done).ok,true);
    assert.equal(received,before);
  }
});

test('a file moved to the trash closes its tab under either address, on Windows as on POSIX', () => {
  const code = bridge.slice(bridge.indexOf('function namesCaseFile('), bridge.indexOf('const RUNNING_PREFIX'));
  const names = vm.runInNewContext(code + ';namesCaseFile');
  const base = 'dsh-resource://file/session/SYN-1/';
  const posix = names('SYN-1', '/data/case/workspace', '图/白板.canvas');
  for (const address of [base + '图/白板.canvas', base + '/data/case/workspace/图/白板.canvas']) assert.equal(posix(address), true, address);
  for (const address of [base + '白板.canvas', base + '/data/case/workspace/白板.canvas', base + '/data/Case/workspace/图/白板.canvas',
    base + '/data/other/workspace/图/白板.canvas', 'dsh-resource://file/session/SYN-2/图/白板.canvas', base + 'data/case/workspace/图/白板.canvas'])
    assert.equal(posix(address), false, address);
  // The Windows working folder has backslashes; the Host names the file from its drive letter with forward slashes.
  for (const root of ['D:\\数据\\案件\\workspace', 'D:/数据/案件/workspace', 'd:\\数据\\案件\\workspace\\']) {
    const windows = names('SYN-1', root, '图/白板.canvas');
    for (const address of [base + '图/白板.canvas', base + 'D:/数据/案件/workspace/图/白板.canvas', base + 'd:/数据/案件/Workspace/图/白板.canvas', base + 'D:\\数据\\案件\\WORKSPACE/图/白板.canvas',
      base + 'D:\\数据\\案件\\workspace\\图\\白板.canvas']) assert.equal(windows(address), true, root + ' ' + address);
    for (const address of [base + '白板.canvas', base + 'E:/数据/案件/workspace/图/白板.canvas', base + 'D:/数据/别案/workspace/图/白板.canvas',
      base + 'D:/数据/案件/workspace/白板.canvas', base + 'D:/数据/案件/workspace/图/白板.CANVAS', base + 'D:/数据/案件/workspace/x/图/白板.canvas', 'dsh-resource://file/session/SYN-2/D:/数据/案件/workspace/图/白板.canvas'])
      assert.equal(windows(address), false, root + ' ' + address);
  }
  // No working folder known: only the relative address is the file.
  const bare = names('SYN-1', '', '白板.canvas');
  assert.equal(bare(base + '白板.canvas'), true); assert.equal(bare(base + '/白板.canvas'), false);
});

test('the trash notice closes exactly the tabs that name the file, in the session it names', () => {
  const start = bridge.indexOf('const closeFile = event => {'), code = bridge.slice(start, bridge.indexOf("window.addEventListener('message', closeFile);", start));
  const helper = bridge.slice(bridge.indexOf('function namesCaseFile('), bridge.indexOf('const RUNNING_PREFIX'));
  const parent = {}, closed = [], base = 'dsh-resource://file/session/SYN-1/';
  const tabs = [['relative', base + encodeURIComponent('白板.canvas')], ['full', base + encodeURIComponent('D:/案/workspace/白板.canvas')],
    ['other', base + encodeURIComponent('D:/案/workspace/别的.canvas')], ['elsewhere', base + encodeURIComponent('E:/案/workspace/白板.canvas')], ['broken', '%E0%A4%A']];
  const context = { location: { origin: 'http://synthetic.local' }, window: { parent }, decodeURIComponent,
    ctx: { workspaces: { list: { getSnapshot: () => ({ items: [{ path: 'D:\\案\\workspace' }] }) } },
      sidebarRight: { tabsIn: id => id === 'SYN-1' ? tabs.map(([id, contentId]) => ({ id, contentId })) : [], close: id => closed.push(id) } } };
  const closeFile = vm.runInNewContext(helper + code + ';closeFile', context);
  const notice = { origin: 'http://synthetic.local', source: parent, data: { type: 'fundstrace-preview:close', sessionId: 'SYN-1', path: '白板.canvas' } };
  for (const ignored of [{ ...notice, origin: 'http://other.local' }, { ...notice, source: {} }, { ...notice, data: { ...notice.data, type: 'other' } },
    { ...notice, data: { ...notice.data, sessionId: 'SYN-2' } }, { ...notice, data: { ...notice.data, path: '' } }]) closeFile(ignored);
  assert.deepEqual(closed, []);
  closeFile(notice);
  assert.deepEqual(closed, ['relative', 'full']);
});
