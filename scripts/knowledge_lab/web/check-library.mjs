// Only use the JSDOM already locked by the Windows host. All examples are synthetic.
import {createRequire} from 'node:module'
import assert from 'node:assert/strict'
import {readFileSync,writeFileSync} from 'node:fs'
import {createHash} from 'node:crypto'
import {readingText,matchRanges,snippet,passageText} from './find.mjs'
import {revisionLines,graphScope,citationPath,graphCaptions} from './changes.mjs'
import {sourceLink} from './citation.mjs'
const {JSDOM}=createRequire(new URL('../../host/frontend/package.json',import.meta.url))('jsdom')
const {window}=new JSDOM('<article><p>编号 <b>00</b><a>08</a>72 <span popover>000872</span> 与 A+B.</p>'+
  '<p>不能跨段</p><p>查找</p><table><tr><td>34.00</td><td>元</td></tr></table></article>')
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
const origin='http://127.0.0.1:34265'
function click(href,isTrusted=true,button=0){
  const link=window.document.createElement('a')
  link.href=href
  link.append(window.document.createElement('span'))
  let stops=0
  const result=sourceLink({target:link.firstChild,isTrusted,button,
    preventDefault(){stops++},stopImmediatePropagation(){stops++}},origin)
  return [result,stops]
}
const route=origin+'/__lab/knowledge/cite'
test('general_physical_link',()=>assert.deepEqual(click(route+'#general-v1-r0-b0-4-11'),[
  {revision:1,ordinal:0,scope:'general',point:[0,4,11]},2]))
test('older_document_link',()=>assert.deepEqual(click(route+'#v42-r12'),[
  {revision:42,ordinal:12,scope:'case',point:null},2]))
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
const code=['find.mjs','changes.mjs','citation.mjs'].map(f=>createHash('sha256').update(readFileSync(new URL(f,import.meta.url))).digest('hex'))
writeFileSync(new URL('../../logs/library-ui.json',import.meta.url),JSON.stringify({code,checks,complete:true},null,2))
console.log('Library interaction checks',checks.length,'passed')
window.close()
