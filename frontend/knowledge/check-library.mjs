// Uses the JSDOM locked by the frontend package. All examples are synthetic.
import {createRequire} from 'node:module'
import assert from 'node:assert/strict'
import {readingText,matchRanges,snippet,passageText} from './find.mjs'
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
console.log('Library interaction checks',checks.length,'passed')
window.close()
