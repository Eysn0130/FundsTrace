'use strict'
const test=require('node:test')
const strict=require('node:assert/strict')
const vm=require('node:vm'),fs=require('node:fs'),path=require('node:path')
const file=key=>fs.readFileSync(path.join(__dirname,'..','..','static',key))
function prepare(){
 const context=vm.createContext({self:{},TextEncoder,WebAssembly,Uint8Array,ArrayBuffer,DataView})
 for(const key of ['fast-prism','rank','fast-send']){
   const src=file(key+'.js').toString('utf8')
   // Only the test process obtains the private comparator.
   vm.runInContext(src.replace('root.FTFastSend={make,prepareCSV}','root.FTFastSend={make,prepareCSV,preferred}'),context)
 }
 return context.self
}
function candidate(n){return {bytes:{length:n}}}
test('grid planning uses real rank gates and reranks after losing a renderer',()=>{
 const {FTFastSend:sender}=prepare()
 const large=candidate(33100),small=candidate(32760),plans=[large,small]
 strict.equal(sender.preferred(plans,3,true),large)
 strict.equal(sender.preferred(plans,2,true),large)
 strict.equal(sender.preferred(plans,1,true),small)
 strict.equal(sender.preferred(plans,3,false),small)
 // The final byte over the FTQ1 limit changes the available lane count.
 const last=candidate(1152*1728),over=candidate(1152*1728+1)
 strict.equal(sender.preferred([over,last],3,true),last)
})
test('ties keep the existing reversible stream, no ranking gain from unused padding',()=>{
 const {FTFastSend:sender}=prepare()
 for(const bands of [1,2,3]){
  const a=candidate(39871),b=candidate(39870)
  strict.equal(sender.preferred([a,b],bands,true),a)
  strict.equal(sender.preferred([b,a],bands,true),b)
 }
})
test('explicit packet-count oracle agrees at all valid block transitions',()=>{
 const {FTFastSend:sender}=prepare()
 const cost=(bytes,t)=>{
   const k=Math.ceil(bytes/1728)
   const rows=Math.ceil(k/24)
   const repair=k===1?0:Math.max(2,Math.ceil(k/(4*rows)))
   const slots=bytes>=32768&&k<=1152?3*t:3
   return Math.ceil(k/slots)*65536+Math.ceil((k+rows*repair)/slots)
 }
 for(const bands of [1,2,3]){
   for(let n=1728;n<15*1024*1024;n+=1728){
     const a=candidate(n+1),b=candidate(n)
     strict.equal(sender.preferred([a,b],bands,true),cost(n+1,bands)<=cost(n,bands)?a:b)
   }
 }
})
