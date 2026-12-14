'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const live = fs.readFileSync(path.join(__dirname, '../../docs/prototypes/agent-workbench/live.js'), 'utf8');
function panel() {
  const events = [], queued = [];
  const frameElement = { isConnected:true, dataset:{caseId:'1'} };
  let reject;
  const opening = new Promise((_, fail) => { reject = fail; });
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
  return {api,events,reject,queued,window,frameElement};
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
