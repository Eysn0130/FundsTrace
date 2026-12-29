import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

// The service also verifies the actual legend and the independent G6
// geometry. Drive the unsafe / detached cases here without wall-clock races.
const signals=new Map(),events=new Map(),updates=new Set();
const observers=new Set();
let busy=false,room=true,unsafe=false;
const box=(left,top,width,height)=>({left,top,width,height,right:left+width,bottom:top+height});
const state={graphInited:true,caseId:1,canvasId:1,generation:1,canvasGeneration:1,
  lastGraph:{analysis_revision:'s',membership_digest:'d'}};
const context=()=>({caseId:state.caseId,canvasId:state.canvasId,
  generation:state.generation,canvasGeneration:state.canvasGeneration});
const graph=state.graph={
  get:()=>({getMatrix:()=>[1,0,0,0,1,0,0,0,1]}),
  getZoom:()=>1,
  on:(name,fn)=>{assert(!events.has(name));events.set(name,fn);},
  off:(name,fn)=>{assert.equal(events.get(name),fn);events.delete(name);}
};
const view=state.graphView={index:{},revision:0};
const style={removeProperty:k=>{delete style[k];}};
const canvas={getBoundingClientRect:()=>box(80,40,800,580)};
const element={style,getClientRects:()=>[1],getBoundingClientRect:()=>{
  const [x,y]=(style.translate || '0px 0px').split(' ').map(parseFloat);
  const k=Number(style.scale || 1);
  return box(96+x,605+y-20*k,130*k+(unsafe && style.translate?75:0),20*k);
}};
class Observer {
  constructor(fn){this.fn=fn;}
  observe(){observers.add(this);}
  disconnect(){assert(observers.delete(this));}
}
const window={addEventListener:(key,fn)=>signals.set(key,fn),
  removeEventListener:(key,fn)=>{assert.equal(signals.get(key),fn);signals.delete(key);}};
let panel;
const env=vm.createContext({window,state,MutationObserver:Observer,ResizeObserver:Observer,
  layoutJob:null,caseContext:context,graphCameraInteractionAllowed:()=>!busy,
  isCurrentCase:value=>JSON.stringify(value)===JSON.stringify(context()),
  graphFocusObstacles:()=>[{bounds:{minX:0,minY:0,maxX:260,maxY:90}}],
  document:{getElementById:id=>({legend:element,graphContainer:canvas,graphMinimapPanel:panel})[id],querySelectorAll:()=>[]},
  FundsCanvasEditor:{membership:{subscribe:fn=>{updates.add(fn);return ()=>updates.delete(fn);}},
    history:{status:()=>({busy})}}});
vm.runInContext(readFileSync(new URL('legend.js',import.meta.url),'utf8'),env);
const scene={viewport:[0,0,800,580],fixed:[[50,520,120,570]],routes:[
  {coords:[16*730,-16*30,16*730,16*620],pad:24}
]};
let collect=()=>scene;
const manager=window.createCanvasLegend(()=>room?collect():null);
const move=()=>manager.move(graph,view);
const empty=()=>{
  assert.equal(style.translate,undefined);assert.equal(style.scale,undefined);
  assert.equal(observers.size,0);assert.equal(events.size,0);
};
const displaced=()=>{
  const [result]=move();
  assert.equal(result.scale,2);
  // Upper left is blocked by a panel. A through-edge blocks the right.
  assert.deepEqual([...result.drawn],[270,15,530,55]);
  assert.equal(observers.size,2);assert(events.size);
};
for (const retire of [
  ()=>state.generation++,()=>state.canvasGeneration++,()=>view.revision++,
  ()=>state.lastGraph={...state.lastGraph},()=>state.lastGraph.analysis_revision+='b',
  ()=>state.lastGraph.membership_digest+='c',()=>busy=true,()=>view.index={},
  ()=>state.lastGraph.resolution_revision=1,
  ()=>{state.caseId=2;state.caseId=1;state.generation+=2;},
  ()=>{state.canvasId=2;state.canvasId=1;state.canvasGeneration+=2;}
]) {
  displaced();retire();for(const fn of updates)fn();empty();busy=false;
}
for(const event of ['beforeupdateitem','viewportchange','beforechangedata','beforelayout']){
  displaced();events.get(event)();empty();
}
for (const event of ['resize','funds:feedback-binding']) {
  displaced();signals.get(event)();empty();
}
displaced();
const stale=[...observers][0].fn;
stale();empty();
displaced();stale();assert(style.translate);manager.clear();empty();
room=false;assert.equal(move(),'incomplete');room=true;
busy=true;assert.equal(move(),'unavailable');busy=false;
view.exportDepth=1;assert.equal(move(),'unavailable');view.exportDepth=0;
unsafe=true;
assert.equal(move(),'no-safe-space');
unsafe=false;
collect=()=>({...scene,fixed:[[0,0,800,580]]});
assert.equal(move(),'no-safe-space');empty();
collect=()=>({...scene,fixed:[]});assert.equal(move(),'clear');
// A through path under the inactive navigation strip leaves its
// neighboring buttons in order. Do not relocate a focused control.
const navEvents=new Map();
let active=false;
const capsule={getBoundingClientRect:()=>{
  const [x,y]=(panel.style.translate || '0px 0px').split(' ').map(parseFloat);
  return box(720+x,570+y,130,24);
}};
panel={id:'graphMinimapPanel',dataset:{expanded:'false'},matches:()=>active,
  querySelector:()=>capsule,style:{removeProperty:k=>{delete panel.style[k];}},
  addEventListener:(name,fn)=>navEvents.set(name,fn),
  removeEventListener:name=>navEvents.delete(name)};
active=true;assert.equal(move(),'clear');
active=false;
const navigation=move();
assert.equal(navigation.length,1);assert.equal(navigation[0].id,'graphMinimapPanel');
assert(panel.style.translate);
active=true;
events.get('viewportchange')();
assert.equal(navEvents.size,2);
assert(panel.style.translate);
active=false;navEvents.get('focusout')();empty();
assert(!panel.style.translate);assert.equal(navEvents.size,0);
panel=undefined;collect=()=>scene;displaced();signals.get('pagehide')();
empty();assert.equal(updates.size,0);
console.log('Legend projection, through path, no space, stale binding, observer teardown and history passed.');
