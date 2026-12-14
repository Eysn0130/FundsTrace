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
