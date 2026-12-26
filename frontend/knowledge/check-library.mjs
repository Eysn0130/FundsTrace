// Uses the JSDOM locked by the frontend package. All examples are synthetic.
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
import {build} from 'vite'
import {checkOriginal} from './check-original.mjs'
import {checkHistory} from './check-history.mjs'
import assert from 'node:assert/strict'
import {readingText,matchRanges,snippet,passageText,pageOf} from './find.mjs'
import {revisionLines,graphScope,citationPath,graphCaptions} from './changes.mjs'
import {sourceLink,citationFocus} from './citation.mjs'
const {JSDOM}=createRequire(new URL('../package.json',import.meta.url))('jsdom')
const origin='http://127.0.0.1:34265'
const {window}=new JSDOM('<article><p>编号 <b>00</b><a>08</a>72 <span popover>000872</span> 与 A+B.</p>'+
  '<p>不能跨段</p><p>查找</p><table><tr><td>34.00</td><td>元</td></tr></table></article>',{url:origin+'/host/'})
globalThis.NodeFilter=window.NodeFilter
const checks=[]
function test(name,run){
  run()
  checks.push(name)
}
const doc=window.document.querySelector('article'),groups=readingText(doc)
const results=term=>matchRanges(groups,term).map(r=>r.toString())
test('cross_inline_skip_tooltip',()=>assert.deepEqual(results('000872'),['000872']))
test('literal_and_case',()=>assert.deepEqual(results('a+b.'),['A+B.']))
test('isolate_cells',()=>assert.deepEqual(results('34.00元'),[]))
test('isolate_paragraphs',()=>assert.deepEqual(results('跨段查找'),[]))
test('whitespace',()=>assert.deepEqual(results(' '),[]))
test('preserve_identifier',()=>assert.ok(snippet('很长的引文。'.repeat(30)+'ABC-000012345-9056','9056').includes('ABC-000012345-9056')))
const scan={where:'第 2 页 · 本机识别',text:'清 泉 档 案\n材　料 QS-4178 金 额 1 000.00'}
test('ocr_search_preserves_values',()=>assert.equal(passageText(scan,'清泉档案'),'清泉档案\n材料 QS-4178 金额 1 000.00'))
test('page_of_note',()=>assert.deepEqual(['第 12 页','第 2 页 · 批注 1','图片 · 本机识别'].map(where=>pageOf({where})),[12,2,1]))
test('ocr_spacing_literal',()=>assert.equal(passageText(scan,'清 泉'),scan.text))
test('document_spacing_unchanged',()=>assert.equal(passageText({...scan,where:'正文 · 第 2 段'}),scan.text))
test('repeated_lines',()=>assert.deepEqual([...revisionLines('导语\n甲\n甲\n乙','导语\n甲\n乙').removed],[2]))
test('move',()=>{const r=revisionLines('1\n2\n3','2\n1\n3');assert.equal(r.added.size,1);assert.equal(r.removed.size,1)})
test('same',()=>assert.equal(revisionLines('1\n\n2','1\n\n2').added.size,0))
test('large_change_is_explicit',()=>assert.ok(revisionLines('甲\n'.repeat(720),'乙\n'.repeat(710)).coarse))
const graph={nodes:['A','B','C','D','E'].map(slug=>({slug,page_type:slug==='B'?'concept':'entity'})),
  edges:[['A','B'],['C','B'],['C','D'],['D','C'],['A','C','source'],['D','E','other']].map(([source,target,relation='body'])=>({source,target,relation}))}
test('one_hop',()=>assert.deepEqual(graphScope(graph,'A',1,[]).nodes.map(n=>n.slug),['A','B','C']))
test('only_text',()=>assert.deepEqual(graphScope(graph,'A',1,[],false).nodes.map(n=>n.slug),['A','B']))
test('hidden_type_not_bridge',()=>assert.deepEqual(graphScope(graph,'A',2,['concept'],false).nodes.map(n=>n.slug),['A']))
test('path_keeps_arrows',()=>assert.deepEqual(citationPath(graph,'A','D').map(x=>[x.node.slug,x.direction]),
  [['A',''],['B','out'],['C','in'],['D','both']]))
test('no_path_through_source',()=>assert.deepEqual(citationPath(graphScope(graph,'A',0,['concept']),'A','D'),[]))
test('no_path_through_others',()=>assert.deepEqual(citationPath(graph,'A','E'),[]))
test('missing_target',()=>assert.deepEqual(citationPath(graph,'X','A'),[]))
test('label_does_not_cover_neighbor',()=>{
  const nodes=[{slug:'a',x:120,y:116,r:10,caption:'银行入账回单',p:{degree:5}},
    {slug:'b',x:120,y:142,r:9,caption:'青禾',p:{degree:1}}]
  const captions=graphCaptions(nodes,'a',390,505)
  assert.equal(captions.size,2)
  assert.ok(captions.get('a').y<0)
  assert.ok(captions.get('b').y>0)
})
function click(href,isTrusted=true,button=0,expected=origin){
  const link=window.document.createElement('a')
  link.href=href
  link.append(window.document.createElement('span'))
  let stops=0
  const result=sourceLink({target:link.firstChild,isTrusted,button,
    preventDefault(){stops++},stopImmediatePropagation(){stops++}},expected)
  return [result,stops]
}
const route=origin+'/api/knowledge/cite'
const locator='general-v1-r0-b0-4-11-'+'f'.repeat(64)
const href='ftkb:'+locator
test('general_physical_link',()=>assert.deepEqual(click(href),[{scope:'general',locator},2]))
test('code_point_offsets_choose_the_physical_cell_not_the_first_substring',()=>{
  const row={text:'A4　🚀AA-100-X | D4　AA-100 金额100元。',cells:[
    {coordinate:'A4',value:'🚀AA-100-X'},{coordinate:'D4',value:'AA-100 金额100元。'}]}
  const offset=Array.from('A4　🚀AA-100-X | D4　').length
  assert.deepEqual(citationFocus(row,[1,offset,offset+6]),{coordinate:'D4',before:'',term:'AA-100',after:' 金额100元。'})
  assert.equal(citationFocus(row,[1,offset-1,offset+6]),null)
  assert.deepEqual(citationFocus({text:'🚀AA-100-X AA-100'},[0,10,16]),
    {coordinate:null,before:'🚀AA-100-X ',term:'AA-100',after:''})
})
test('legacy_cannot_locate_by_ordinal',()=>{
  for(const hash of ['#v42-r12','#general-v1-r0-b0-4-11'])assert.deepEqual(click(route+hash),[{legacy:true},2])
})
test('wrong_frame_or_untrusted',()=>{
  for(const expected of ['null',origin+'0',origin.replace('34265','34266'),'https://127.0.0.1:34265'])
    assert.deepEqual(click(href,true,0,expected),[null,2])
  assert.deepEqual(click(href,false),[null,2])
  assert.deepEqual(click(href,true,1),[null,2])
})
test('malformed_or_network_locator',()=>{
  for(const url of [href+'?',href+'#x',href.slice(0,-1),href.replace('-4-11-','-11-4-'),'ftkb://host/'+locator])
    assert.deepEqual(click(url),[null,2])
  assert.deepEqual(click(route+'#'+locator),[null,2])
})
test('foreign_or_ordinary_link',()=>{
  for(const url of [route.replace('34265','34266')+'#v1-r0',origin+'/help#v1-r0'])
    assert.deepEqual(click(url),[null,0])
})
test('malformed_citation_blocked',()=>{
  for(const suffix of ['#case-v1-r0-b0-8-7','#general-v1-r100000000000000000000','#not-a-route','?x#v1-r0'])
    assert.deepEqual(click(route+suffix),[null,2])
})
test('untrusted_click',()=>{
  assert.deepEqual(click(route+'#case-v2-r1',false),[null,2])
  assert.deepEqual(click(route+'#case-v2-r1',true,1),[null,2])
})
// Exercise the actual rail entry while its desk scripts are still loading.
const {document}=window
document.body.innerHTML='<div id="appPageHost"></div><button id="navAnalysis"></button><a id="ref">SYN</a>'
const target=document.querySelector('#ref')
target.href=href
const event={target,isTrusted:true,button:0,preventDefault(){},stopImmediatePropagation(){}}
let generation=1,shown
const located=[]
window.FundsAppNavigation={page:'home',registerPage(name,config){shown=config.shown},show(){}}
Object.assign(globalThis,{window,document,caseContext:()=>({caseId:7,generation}),
  isCurrentCase:context=>context.generation===generation})
await import('./rail.mjs')
window.FTKB.handlers.locate=(id,link)=>located.push([id,link])
window.FundsKnowledgeLocate('7',event)
generation+=2
document.head.querySelector('script').onload()
await Promise.resolve()
document.head.querySelectorAll('script')[1].onload()
await new Promise(resolve=>setImmediate(resolve))
test('case_changed_during_load',()=>assert.deepEqual(located,[]))
window.FundsKnowledgeLocate('7',event)
shown(false)
await Promise.resolve()
test('navigation_superseded_click',()=>assert.deepEqual(located,[]))
window.FundsKnowledgeLocate('7',event)
await Promise.resolve()
test('fresh_click',()=>assert.deepEqual(located,[['7',{scope:'general',locator}]]))
// The Agent is docked beside every page: a second citation is clicked while the knowledge page is open.
window.FundsAppNavigation.page='knowledge'
located.length=0
window.FundsKnowledgeLocate('7',event)
await Promise.resolve()
test('click_beside_the_knowledge_page',()=>assert.deepEqual(located,[['7',{scope:'general',locator}]]))
// Exercise the real desk bundle and history dialogs with a synthetic HTTP boundary.
// Only layout, native popovers and modal presentation are stubbed in JSDOM.
const {window:w}=new JSDOM('<section id="desk"></section>',{url:origin,runScripts:'outside-only',pretendToBeVisual:true})
const host=w.document.querySelector('#desk'),handlers={},requests=[],notices=[]
const manifest={allowed:true,scope:'case',seq:1,case_name:'合成资料',draft_context:'ctx',embedding:true,
  history:[{names:['合成资料'],pages:0,edges:0}],desk:{recent:[],favorites:[],archived:[],organized:[],saved:[],tags:{},properties:{}},
  reading:{font:15,widths:{},model:'9b'},view:{documents:[],pages:[],graph:{nodes:[],edges:[]}}}
const reply=(data,status=200)=>Response.json(data,{status})
const pending=Promise.withResolvers()
let expired=false
const revoked=()=>Response.json({detail:'会话已失效'},{status:409,headers:{'X-FTKB-Binding':'expired'}})
let status=()=>reply({busy:false})
Object.assign(w,{FTKB:{host,handlers,window:'test'},FundsAppNavigation:{page:'knowledge'},
  FundsFeedback:{notify:item=>notices.push(item)},caseContext:()=>({caseId:'7',generation:1}),isCurrentCase:()=>true,
  TextDecoder,TextEncoder,ResizeObserver:class {observe(){} disconnect(){}},
  async fetch(path,init){
    const op=path.split('/').at(-1),body=JSON.parse(init.body)
    requests.push({op,...body})
    if(op==='bind')return reply({...manifest,session:'s'+body.request,page_binding:'p'+body.request})
    if(op==='status')return status(body)
    if(op==='usage')return reply({versions:1})
    if(op==='reading')return reply(manifest.reading)
    if(expired)return revoked()
    if(op==='rollback'&&body.session==='s1')return pending.promise
    if(op==='rollback')return reply({...manifest,seq:2,history:[],redo:true,restorable:1})
    if(op==='restore')return reply({...manifest,seq:3})
    throw Error('Unexpected request '+op)
  }})
w.HTMLElement.prototype.hidePopover=()=>{}
w.HTMLElement.prototype.scrollIntoView=()=>{}
w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
w.HTMLDialogElement.prototype.close=function(){this.open=false}
w.eval(readFileSync(new URL('../../static/knowledge/marked.umd.js',import.meta.url),'utf8'))
const desk=await build({root:fileURLToPath(new URL('.',import.meta.url)),configFile:false,publicDir:false,
  logLevel:'error',define:{'process.env.NODE_ENV':'"production"'},
  build:{write:false,target:'chrome140',lib:{entry:'main.jsx',name:'Desk',formats:['iife']}}})
const bundle=desk[0].output.find(x=>x.type==='chunk').code
w.eval(bundle)
const until=async (find)=>{
  for(let i=0;i<200;i++){
    const value=find()
    if(value)return value
    await new Promise(resolve=>setTimeout(resolve,10))
  }
  throw Error('Desk did not reach the expected state: '+host.shadowRoot.textContent.slice(0,190))
}
const press=async label=>(await until(()=>[...host.shadowRoot.querySelectorAll('button')].find(b=>
  (b.getAttribute('aria-label')||b.textContent.trim())===label))).click()
handlers.shown(true)
await until(()=>requests.find(x=>x.op==='status'))
await press('整库历史v1')
await press('撤回最近一次')
await press('确认撤回')
const undo=await until(()=>requests.find(x=>x.op==='rollback'))
assert.deepEqual(undo,{op:'rollback',steps:1,case:'7',session:'s1',seq:1,scope:'case',page_binding:'p1'})
// Rebind while the first confirmation is still in flight.
handlers.shown(true)
await until(()=>requests.find(x=>x.op==='status'&&x.page_binding==='p2'))
pending.resolve(reply({...manifest,seq:2}))
await press('整库历史v1')
await until(()=>requests.find(x=>x.op==='usage'&&x.page_binding==='p2'))
assert.equal(requests.at(-1).seq,1)
assert.equal(notices.length,0)
checks.push('late_rollback_ignored_after_rebind')
await press('撤回最近一次')
await press('确认撤回')
await press('整库历史v2')
await press('恢复上次撤回 (1)')
await press('确认恢复')
const restore=await until(()=>requests.find(x=>x.op==='restore'))
assert.equal(restore.page_binding,'p2')
assert.equal(restore.seq,2)
checks.push('fresh_history_actions')
await press('整库历史v3')
expired=true
await press('撤回最近一次')
await press('确认撤回')
await until(()=>host.shadowRoot.textContent.includes('重新打开'))
assert.equal(host.shadowRoot.querySelector('.workspace'),null)
expired=false
await press('重新打开')
await until(()=>requests.find(x=>x.op==='status'&&x.page_binding==='p3'))
const panel=w.document.createElement('div')
const unmount=handlers.settings.mount(panel)
await until(()=>requests.find(x=>x.op==='reading'&&x.page_binding==='p3'))
unmount()
checks.push('revoked_desk_removed_and_reopened')

// Same edition and same case number do not revive a revoked window. Exercise the
// built UI with no peer notification, as when another client takes the binding.
manifest.view.pages=[{id:'p',slug:'page',title:'合成登记',content:'登记金额 8600.00 元',editable:true,page_type:'concept'}]
manifest.view.graph.nodes=[{slug:'page'}]
const root=host.shadowRoot,container=root.querySelector('#root')
const live=()=>root.querySelector('button[aria-label="编辑提炼页"]')
const removed=async()=>{
  await until(()=>root.textContent.includes('当前案件或会话已经改变。'))
  assert.equal(root.querySelector('.workspace,dialog,input,[role=option]'),null)
  assert.ok(!root.textContent.includes('合成登记'))
}
const reopen=async()=>{
  status=()=>reply({busy:false})
  await press('重新打开')
  await until(live)
}
const firstStatus=Promise.withResolvers()
const context={caseId:'7',generation:1,canvasId:3,canvasGeneration:1}
w.caseContext=()=>({...context})
w.isCurrentCase=(c,canvas)=>c.caseId===context.caseId&&c.generation===context.generation&&
  (!canvas||c.canvasId===context.canvasId&&c.canvasGeneration===context.canvasGeneration)
status=()=>firstStatus.promise
handlers.shown(true)
await until(()=>requests.some(r=>r.op==='status'&&r.page_binding==='p4'))
assert.equal(root.querySelector('.workspace'),null)
status=()=>reply({busy:false})
firstStatus.resolve(status())
await until(live)
await press('搜索整个知识库')
const input=await until(()=>root.querySelector('dialog input'))
const slow=Promise.withResolvers()
status=()=>slow.promise
Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype,'value').set.call(input,'8600.00')
input.dispatchEvent(new w.Event('input',{bubbles:true}))
await new Promise(resolve=>setImmediate(resolve))
assert.equal(root.querySelector('dialog [role=option]'),null)
assert.equal(input.value,'8600.00')
status=()=>reply({busy:false})
slow.resolve(status())
await until(()=>root.querySelector('[role=option]')?.textContent.includes('8600.00'))
checks.push('open_palette_waits_for_authority_before_showing_matches')
const beforeFocus=Promise.withResolvers(),afterFocus=Promise.withResolvers()
status=()=>beforeFocus.promise
w.dispatchEvent(new w.Event('focus'))
assert.ok(container.hidden&&container.inert)
status=()=>afterFocus.promise
w.document.dispatchEvent(new w.Event('visibilitychange'))
beforeFocus.resolve(reply({busy:false}))
await new Promise(resolve=>setImmediate(resolve))
assert.ok(container.hidden&&container.inert)
afterFocus.resolve(revoked())
await removed()
assert.equal(requests.filter(r=>r.op==='bind').length,4)
checks.push('takeover_during_search_disallows_late_foreground_reply')
for(const action of ['搜索整个知识库','编辑提炼页','整库历史v1','导出知识库…']){
  await reopen()
  const delayed=Promise.withResolvers(),start=requests.length
  status=()=>delayed.promise
  await press(action)
  await new Promise(resolve=>setImmediate(resolve))
  assert.deepEqual(requests.slice(start).map(r=>r.op),['status'])
  assert.equal(root.querySelector('dialog,.writing'),null)
  delayed.resolve(revoked())
  await removed()
}
checks.push('revoked_local_entries_check_before_open')
await reopen()
status=revoked
await removed()
checks.push('idle_takeover_without_focus')
await reopen()
const late=Promise.withResolvers()
status=()=>late.promise
w.dispatchEvent(new w.Event('pageshow'))
status=()=>reply({busy:false})
for(const next of [{canvasGeneration:2},{caseId:'8',generation:2},{caseId:'7',generation:3}]){
  Object.assign(context,next)
  w.dispatchEvent(new w.Event('funds:feedback-binding'))
  assert.equal(root.querySelector('.workspace'),null)
  await until(live)
}
late.resolve(revoked())
await new Promise(resolve=>setImmediate(resolve))
assert.ok(live()&&!container.hidden)
assert.deepEqual(requests.filter(r=>r.op==='bind').slice(-3).map(r=>r.case),['7','8','7'])
checks.push('old_expiry_after_canvas_and_case_roundtrip_is_ignored')
status=()=>reply({busy:false,manifest:{...manifest,seq:2,draft_context:'different'}})
w.dispatchEvent(new w.Event('focus'))
await removed()
checks.push('unrelated_revision_cannot_keep_old_view')
await reopen()
status=()=>reply({detail:'未连接'},503)
w.dispatchEvent(new w.Event('focus'))
await until(()=>root.textContent.includes('无法核对知识库会话'))
assert.equal(root.querySelector('.workspace'),null)
checks.push('unverifiable_foreground_fails_closed')
// The service's own rule: a citation is opened only by the page binding it holds now. Replies take a moment.
let held=null
const answer=w.fetch
w.fetch=async(path,init)=>{
  if(!path.endsWith('/bind'))return answer(path,init)
  const body=JSON.parse(init.body),fits=!body.citation||body.page_binding===held
  // A background bind never takes a library over from the page that held it before the reload.
  if(body.background)return reply({allowed:false,busy:true})
  requests.push({op:'bind',...body,fits})
  if(fits)held='p'+body.request
  await new Promise(resolve=>setTimeout(resolve,40))
  if(!fits||body.citation==='gone')return reply({detail:'无法核对这份引文'},409)
  return reply({...manifest,session:'s'+body.request,page_binding:'p'+body.request,
    interrupted:body.citation?null:{discarded:1}})
}
const cited=start=>requests.slice(start).filter(r=>r.op==='bind')
const opened=async(start,citation)=>{
  await until(()=>cited(start).at(-1)?.citation===citation)
  await until(live)
  assert.ok(cited(start).every(r=>r.fits)&&!root.textContent.includes('无法核对'))
}
// A page that holds no library (reloaded, or taken over) opens its own first, and the citation then names that binding.
handlers.shown(false)
let from=requests.length
status=()=>reply({busy:false})
Object.assign(w.FundsAppNavigation,{page:'home',show(){handlers.shown(true);return true}})
notices.length=0
handlers.locate('7',{scope:'case',locator:'first'})
await opened(from,'first')
assert.deepEqual(cited(from).map(r=>r.citation),[undefined,'first'])
await until(()=>notices.length)
assert.deepEqual(notices.map(n=>n.title),['上次处理未完成，已清理未发布的临时副本。原版本仍可使用。'])
checks.push('citation_after_reload_binds_the_page_first')
// How an import ended is kept by the service until a page has shown it, once, also while something else is running.
const skipped=[{name:'甲.txt',reason:'engine'},{name:'乙.txt',reason:'new_code'}]
const why='《甲.txt》本机检索引擎没有接受这份资料。《乙.txt》出现未能识别的问题，已记入本机运行记录。'
for(const [ended,title,detail] of [
  [{event:'published',total:3,rejected:skipped},'2 份资料未能收入，其余已收入。',why],
  [{event:'failed',total:2,rejected:skipped,reason:'engine'},'2 份资料未能收入，已保留上一版本。',why],
  [{event:'failed',total:3,rejected:skipped,reason:'capacity'},'没有足够的空间留存上一版。已保留上一版本。',why],
  [{event:'failed',total:3,rejected:null,reason:'new_code'},'出现未能识别的问题，已记入本机运行记录。已保留上一版本。',undefined]]){
  handlers.shown(false)
  from=requests.length
  notices.length=0
  const id=title+ended.total
  let acknowledged=false
  const working=ended.total===2
  status=body=>{
    acknowledged||=body.shown===id
    return reply({busy:working,action:'consult',...(acknowledged?{}:{ended:{id,...ended}})})
  }
  handlers.locate('7',{scope:'case',locator:id})
  await opened(from,id)
  await until(()=>acknowledged)
  const said=()=>notices.filter(n=>n.title!=='上次处理未完成，已清理未发布的临时副本。原版本仍可使用。')
  assert.deepEqual(said().map(n=>[n.title,n.detail]),[[title,detail]])
}
status=()=>reply({busy:false})
checks.push('files_left_out_are_named_with_their_causes')
from=requests.length
handlers.locate('7',{scope:'case',locator:'second'})
await opened(from,'second')
assert.equal(cited(from).length,1)
checks.push('second_citation_opens_from_the_knowledge_page')
// A double click, on the home page and on the knowledge page, before the first reply is back.
for(const home of [true,false]){
  if(home)handlers.shown(false)
  from=requests.length
  handlers.locate('7',{scope:'case',locator:'third'})
  await new Promise(resolve=>setTimeout(resolve,10))
  handlers.locate('7',{scope:'case',locator:'fourth'})
  await opened(from,'fourth')
}
checks.push('double_click_opens_the_last_citation')
handlers.locate('7',{scope:'case',locator:'gone'})
await until(()=>root.textContent.includes('无法核对'))
from=requests.length
handlers.locate('7',{scope:'case',locator:'fifth'})
await opened(from,'fifth')
checks.push('a_refused_citation_does_not_spoil_the_next')
await until(live)
handlers.shown(false)
const last=w.fetch
let left=null
w.fetch=async(path,init)=>path.endsWith('/leave')?(left={...JSON.parse(init.body),keepalive:init.keepalive},reply({ok:true})):last(path,init)
w.dispatchEvent(new w.Event('pagehide'))
await until(()=>left)
assert.deepEqual(left,{window:w.FTKB.window,keepalive:true})
checks.push('a_page_going_away_lets_the_library_go')
w.close()
console.log('Library interaction checks',checks.length,'passed')
window.close()
await checkHistory(bundle)
await checkOriginal(bundle)
