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
  const selected = [];
  const env = {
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
    quitting:false,checkingQuit:false,quitApproved:false,shutdownComplete:false,fatalShown:false,installUpdate:true,
    previewFrame:()=>true,confirmAllFileWindows:async()=>false,preparation:null,temporaryRoot:null,
    agentGateway:{dispose:async()=>calls.push('gateway')},harnessUnpack:null,sourceCopyService:null,modelService:null,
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
  assert.deepEqual(calls,['close']);
  contents.emit('destroyed');
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(calls,['close','gateway','settings','backend','install']);
});

test('a running case package restore asks before closing, and a page that cannot answer never holds it', async () => {
  const source=fs.readFileSync(path.join(__dirname,'../main.cjs'),'utf8');
  const guard=source.slice(source.indexOf('const restoring = win =>'),source.indexOf('async function confirmAllFileWindows()'));
  const before=source.slice(source.indexOf("  app.on('before-quit'"),source.indexOf("  app.on('window-all-closed'"));
  const {EventEmitter} = require('node:events');
  const scripts=[],answers=[],native=[];let crashed=false;
  const contents={id:7,isDestroyed:()=>false,isCrashed:()=>crashed,executeJavaScript:async command=>{scripts.push(command);
    if(command==='true')return true;const answer=answers.shift();if(answer instanceof Error)throw answer;return answer;}};
  const win={isDestroyed:()=>false,isMinimized:()=>true,restore(){native.push('restore');},focus(){native.push('focus');}};
  const app=new EventEmitter(),checked=[];
  const ctx=vm.createContext({windows:new Set([win]),shells:new Map([[win,{contents}]]),importing:new Set(),app,console,setTimeout,
    dialog:{showMessageBox:async()=>{native.push('dialog');return {response:0};}},
    shutdownComplete:false,quitting:false,checkingQuit:false,quitApproved:false,fatalShown:false,previewFrame:()=>undefined,
    confirmAllFileWindows:async()=>{checked.push('ask');return false;}});
  vm.runInContext(guard+before,ctx);
  assert.equal(await ctx.confirmImport(win),true); assert.deepEqual(scripts,[],'no restore: no question');
  ctx.importing.add(7);
  answers.push(false); assert.equal(await ctx.confirmImport(win),false);
  assert.deepEqual(native,['restore','focus'],'a minimized window comes forward to ask');
  answers.push(true); assert.equal(await ctx.confirmImport(win),true);
  answers.push(new Error('render frame was disposed')); assert.equal(await ctx.confirmImport(win),true,'a page that fails to answer lets it close');
  assert.ok(scripts.filter(command=>command!=='true').every(command=>command.includes('FundsConfirmCaseImportClose')));
  crashed=true; assert.equal(await ctx.confirmImport(win),true,'a crashed page is not asked'); crashed=false;
  app.emit('before-quit',{preventDefault(){}}); await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(checked,['ask'],'a restore holds the quit for the question');
  assert.equal(ctx.quitting,false);
  // A hung page: Main asks natively.
  contents.executeJavaScript=()=>new Promise(()=>{});native.length=0;
  ctx.setTimeout=(callback,ms,value)=>setTimeout(callback,0,value);
  assert.equal(await ctx.confirmImport(win),false); assert.deepEqual(native,['restore','focus','dialog']);
});

test('after a fatal error the quit is not held by a running restore', async () => {
  const source=fs.readFileSync(path.join(__dirname,'../main.cjs'),'utf8');
  const before=source.slice(source.indexOf("  app.on('before-quit'"),source.indexOf("  app.on('window-all-closed'"));
  const {EventEmitter} = require('node:events');
  const app=new EventEmitter(),checked=[];
  const ctx=vm.createContext({windows:new Set([{}]),app,console,updateTimer:null,clearInterval:()=>{checked.push('shutdown');throw Error('stop here');},
    shutdownComplete:false,quitting:false,checkingQuit:false,quitApproved:false,fatalShown:true,previewFrame:()=>undefined,restoring:()=>true,
    confirmAllFileWindows:async()=>{checked.push('ask');return false;}});
  vm.runInContext(before,ctx);
  assert.throws(()=>app.emit('before-quit',{preventDefault(){}}),/stop here/);
  assert.deepEqual(checked,['shutdown']);
});

test('after a fatal error unsaved files are still asked about', async () => {
  const source=fs.readFileSync(path.join(__dirname,'../main.cjs'),'utf8');
  const before=source.slice(source.indexOf("  app.on('before-quit'"),source.indexOf("  app.on('window-all-closed'"));
  const {EventEmitter} = require('node:events');
  const app=new EventEmitter(),checked=[];
  const ctx=vm.createContext({windows:new Set([{}]),app,console,updateTimer:null,clearInterval:()=>checked.push('shutdown'),
    shutdownComplete:false,quitting:false,checkingQuit:false,quitApproved:false,fatalShown:true,previewFrame:()=>({}),restoring:()=>true,
    confirmAllFileWindows:async()=>{checked.push('ask');return false;}});
  vm.runInContext(before,ctx);
  app.emit('before-quit',{preventDefault(){}}); await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(checked,['ask']);
});
