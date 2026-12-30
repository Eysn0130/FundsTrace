'use strict'
// Run the shipped geometry controller with a CSS layout double. Verify
// initial allocation, quantisation, live resizing, and disposal. Actual
// browser measurements are a separate integration test.
const {test}=require('node:test'), assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm')
const source=fs.readFileSync(path.join(__dirname,'../../static/file-transfer.js'),'utf8')
function part(a,b){
 const start=source.indexOf(a),end=source.indexOf(b,start+1)
 assert(start>0 && end>start,a)
 return source.slice(start,end)
}
const code=new vm.Script([
 "'use strict';",part('  function stopFrames(job)','  function discardNext(job)'),
 part('  function gridPitch(job)','  function inkWords('),
 part('  const opticalInterval=','  function schedule(job)'),
 'this.start=()=>tick(task,1);this.stop=()=>stopFrames(task);'
].join('\n'))
function simulate(ratio,width,height,big=false){
 const paints=[],events=[],actions={get offsetHeight(){return state.has('data-wide-footer')?32:38},offsetWidth:big?502:264}
 const state=new Map(),writes=new Map(),pending=new Map()
 let visible=false,observe,resize,key=0
 const screen={
   get clientWidth(){return visible?width:0},
   setAttribute:(k,v)=>state.set(k,v),removeAttribute:k=>state.delete(k),
   style:{setProperty:(k,v)=>writes.set(k,v)}
 }
 const item={side:212,fastGrid:true,order:0,cells:new Uint8Array(212*212)}
 const map={Code:{width:0},Batch:{hidden:false,offsetWidth:big?515:320,offsetHeight:20},End:{parentElement:actions},Screen:screen}
 const task={queue:new Map([[0,item]]),layout:4,part:1,tiles:true,cursor:0,total:10,deadline:0,rendered:false}
 const ctx={task,el:n=>map[n],page:{clientHeight:height},window:{devicePixelRatio:ratio,addEventListener:(k,f)=>{assert.equal(k,'resize');resize=f}},
   live:j=>j===task,ResizeObserver:class {constructor(f){observe=f}observe(){}},
   document:{hidden:false},performance:{now:()=>1},clearTimeout(){},stopGuard(){},record(){},fill(){},schedule(){},
   requestAnimationFrame:f=>{pending.set(++key,f);return key},cancelAnimationFrame:i=>pending.delete(i),
   showCode(){events.push('visible');visible=true},fail(j,e){throw Error(e)},
   draw(j,x){
     events.push('draw')
     map.Code.width=j.tileScale*212
     paints.push([map.Code.width,x===item,x.order])
     j.displayed=x;j.rendered=true
   }}
 code.runInNewContext(ctx)
 ctx.start()
 return {task,paints,state,pending,events,writes,observe,resize(r){ctx.window.devicePixelRatio=r;resize()},stop:ctx.stop}
}
test('first square is already sized when uploaded and has a single 50ms dwell',()=>{
 const a=simulate(2,1274,690)
 assert.deepEqual(a.events,['visible','draw'])
 assert.deepEqual(a.paints,[[1272,true,0]])
 assert.equal(a.writes.get('--tile-height'),'636px')
 assert(a.state.has('data-wide-footer'))
 assert.equal(a.task.cursor,1)
 assert.equal(a.task.deadline,51)
})
test('new pitch repaints the current map, never another order or another part',()=>{
 const a=simulate(2,1274,690)
 a.resize(1.25);a.resize(1.25);a.resize(3.5)
 assert.deepEqual(a.paints,[[1272,true,0],[636,true,0],[1696,true,0]])
 assert.equal(a.task.cursor,1)
 assert.equal(a.task.part,1)
 assert.equal(a.task.deadline,51)
 a.observe();a.observe()
 assert.equal(a.pending.size,1)
 a.stop()
 assert.equal(a.pending.size,0)
 assert.equal(a.task.displayed,null)
 assert.equal(a.task.raster,null)
})
test('do not select compact geometry if labels cannot fit',()=>{
 for(const a of [simulate(2,675,690),simulate(2,900,690,true)]){
   assert.equal(a.state.has('data-wide-footer'),false)
   assert.deepEqual(a.paints,[[1060,true,0]])
 }
})

test('actual workbench height includes the title-bar inset, still preserves all four quiet modules',()=>{
 const a=simulate(2,876,682)
 assert.deepEqual(a.paints,[[1272,true,0]])
 assert.equal(a.state.has('data-wide-footer'),true)
 const b=simulate(2,876,681)
 assert.deepEqual(b.paints,[[1060,true,0]])
 assert.equal(b.state.has('data-wide-footer'),false)
})
