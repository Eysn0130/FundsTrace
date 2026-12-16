// Conversion checks with synthetic samples, never an existing vault. JSDOM comes from the
// frontend package; Marked is the pinned marked.umd.js the application ships
// (argument or FTKB_MARKED, default static/knowledge/marked.umd.js).
import {createRequire} from 'node:module'
import fs from 'node:fs'
const {JSDOM}=createRequire(new URL('../package.json',import.meta.url))('jsdom')
const {window:w}=new JSDOM('<!doctype html><body></body>',{url:'https://example.invalid/',pretendToBeVisual:true})
for(const name of ['window','document','DOMParser','Node','HTMLElement','Element','MutationObserver','DOMRect','NodeFilter','CustomEvent','Text','DocumentFragment','HTMLAnchorElement','HTMLInputElement','HTMLImageElement','ShadowRoot','HTMLTableElement','File','getComputedStyle','requestAnimationFrame','cancelAnimationFrame','XMLSerializer','navigator'])Object.defineProperty(globalThis,name,{value:w[name],configurable:true})
import assert from 'node:assert/strict'
import crypto from 'node:crypto'
import path from 'node:path'
import {fileURLToPath} from 'node:url'
// marked 18.4.2, package/lib/marked.umd.js; the same pin as app/services/knowledge/offline.py.
const MARKED_SHA256='ea991c98719f156fce04f95081916679f274f1e5c54ae37f33df69daf162b70e'
const markedFile=path.resolve(process.argv[2]||process.env.FTKB_MARKED||
  fileURLToPath(new URL('../../static/knowledge/marked.umd.js',import.meta.url)))
if(!fs.existsSync(markedFile))throw Error('marked.umd.js not found: '+markedFile)
if(crypto.createHash('sha256').update(fs.readFileSync(markedFile)).digest('hex')!==MARKED_SHA256)
  throw Error('marked.umd.js does not match the pinned release')
w.marked=createRequire(import.meta.url)(markedFile)
const {insertTable,newEditor,readBlocks,writeBlocks}=await import('./block-source.mjs')
const {candidates,rewriteWiki,shieldPipes}=await import('./wiki-links.mjs')
const book={lookup:name=>['Title','000872','sheet.xlsx · 摘要','青禾'].includes(name)?{label:name}:null}
const samples={
  paired:'**查阅** [[Title|别名]] 与 [[000872]]',
  alias:'[[sheet.xlsx · 摘要]] 和 [[青禾]]',
  check:'- [ ] [[000872]]\n- [x] 009',
  empty:'## 核对记录\n\n- [ ] ',
  table:'| 位置 | 原文 |\n| --- | --- |\n| A2 | 000872 |',
  table_link:'| 来源 | 条目 |\n| --- | --- |\n| 合成 | [[Title|别名]] |',
  blank_heading:'|  |  |\n| --- | --- |\n| 编号 | 金额 |\n| 000872 | 8600.00 |',
  highlight_and_link:'==核对== [[Title|原文]] 和 ==000872==。',
  equals:'==A=1== 与 ==B=2==',
  inline_example:'`[[Title|示例]]` 和 `[[Unused]]` 与 [[Title]]',
  fenced_example:'```txt\n[[Title]]\n[[Unused]]\n```\n\n[[Title]]',
  code_literal:'`==000872==` 及 [[青禾]]',
  composed:'==核对原文，000872==\n\n| 编号 | 金额 | 状态 |\n| --- | --- | --- |\n| 000872 | 8600.00 | 未确认 |\n\n- [ ] [[Title]]',
  formatted:'**重点** 与 *斜体* ~~改正~~ 及 `行内代码`',
  quote:'## 核对\n\n> A2　000872 | B2　缴存回执 | C2　FX-0472',
  original:'关联 [[sheet.xlsx · 摘要]]\n\n## sheet.xlsx · 补件 · 第 2 行\n\n> A2　000872 | B2　缴存回执 | C2　FX-0472\n\n## 核对记录\n\n- [ ] [[000872]]',
  list:'1. 第一条\n2. 第二条\n\n---\n\n末尾。',
  highlight:'核对 ==000872== 和 ==关键原件==。',
  identifiers:'记录 000872、009、8,600.00 元和 YS-4826。',
  language:'```javascript\nconst n = "009"\n```'
}
const report={results:{},complete:false}
for(const [name,text] of Object.entries(samples)){
  try{
    const first=readBlocks(text,book)
    if(!first){
      const converter=newEditor()
      const exported=converter.blocksToMarkdownLossy(converter.tryParseMarkdownToBlocks(text))
      const structural=value=>w.marked.parse(value).replace(/[^\x00-\x7F]/g,'_').replaceAll('\n','')
      console.log(name,'source-only',structural(text),structural(exported))
      report.results[name]=false;continue
    }
    const second=writeBlocks(newEditor(first))
    const again=readBlocks(second,book)
    assert.ok(again)
    assert.equal(writeBlocks(newEditor(again)),second)
    assert.deepEqual(second.match(/\[\[[^\]]+\]\]/g),text.match(/\[\[[^\]]+\]\]/g))
    assert.ok(!second.includes('KBREF'))
    if(name==='check'||name==='empty')assert.ok(first.some(b=>b.type==='checkListItem'))
    if(name==='table'||name==='table_link')assert.ok(first[0].type==='table')
    if(name==='blank_heading')assert.equal(again[0].content.rows.length,3)
    if(name==='equals')assert.equal(again[0].content.filter(t=>t.styles?.highlight).length,2)
    if(name.endsWith('_example'))assert.deepEqual(candidates(second).filter(c=>c.link).map(c=>c.ref),['Title'])
    if(name==='code_literal')assert.ok(first[0].content[0].styles.code&&!first[0].content[0].styles.highlight)
    if(name==='composed'){
      assert.equal(again[1].content.headerRows,1)
      assert.equal(again[1].content.rows.length,2)
      assert.equal(again[2].type,'checkListItem')
    }
    if(name==='highlight'||name==='highlight_and_link')assert.equal(first[0].content.filter(t=>t.styles?.highlight).length,2)
    if(name==='identifiers')for(const s of ['000872','009','8,600.00','YS-4826'])assert.ok(second.includes(s))
    report.results[name]=true
  }catch(err){report.results[name]=false;console.log(name,String(err).slice(0,245))}
}
const markedExamples='\\[[Title]]\n\n    [[Unused]]\n\n`[[Title|示例]]` 和 [[Title|原文]]'
report.results.literal_scope=rewriteWiki(markedExamples,()=>'*')===markedExamples.replace('[[Title|原文]]','*')&&
  shieldPipes(markedExamples)===markedExamples.replace('Title|原文','Title\\|原文')
const typed=newEditor()
const table=insertTable(typed)
report.results.new_table=table.content.headerRows===1&&table.content.rows.length===2&&
  writeBlocks(typed).trim().split('\n').length===3
report.results.html=readBlocks('<img src="x">',book)===null
report.results.image=readBlocks('![off](https://example.invalid/image.png)',book)===null
report.results.syntax=readBlocks('a\nb',book)===null
report.complete=Object.values(report.results).every(Boolean)
console.log('Editor conversion checks',report.complete,Object.entries(report.results).filter(([,ok])=>!ok).map(([k])=>k))
w.close()
if(!report.complete)process.exitCode=1
