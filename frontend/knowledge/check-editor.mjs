// Conversion checks with synthetic samples, never an existing vault. JSDOM comes from the
// frontend package; Marked is the pinned marked.umd.js the application ships
// (argument or FTKB_MARKED, default static/knowledge/marked.umd.js).
import {createRequire} from 'node:module'
import {build} from 'vite'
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

// Exercise real picker selection and an immediate save in the built desk.
// JSDOM has no default typing action, so the first bracket is in the fixture.
async function checkWikiInput(published=false){
  const desk=await build({root:fileURLToPath(new URL('.',import.meta.url)),configFile:false,publicDir:false,
    logLevel:'error',define:{'process.env.NODE_ENV':'"production"'},
    build:{write:false,target:'chrome140',lib:{entry:'main.jsx',name:'Desk',formats:['iife']}}})
  const {window:win}=new JSDOM('<section></section>',{url:'http://127.0.0.1:34265',runScripts:'outside-only',pretendToBeVisual:true})
  const host=win.document.querySelector('section'),handlers={}
  const pending=Promise.withResolvers(),drafts=[],replacements=[]
  let status=()=>Response.json({busy:false}),opening=null
  const context={caseId:'7',generation:1}
  const page={page_type:'concept',version:1,editable:true,source_refs:['doc']}
  const manifest={allowed:true,draft_scope:'instance',draft_context:'ctx',draft_revision:'original',scope:'case',seq:1,selected:'topic',embedding:true,
    history:[],branches:[],desk:{recent:[],favorites:[],archived:[],organized:[],saved:[],tags:{},properties:{}},
    reading:{font:15,widths:{},model:'9b'},view:{documents:[{id:'doc',name:'合成.txt',sha256:'first',bytes:6,
      locations:[{where:'第 1 行',text:'合成'}],chunks:[]}],graph:{nodes:[],edges:[]},pages:[
      {...page,id:'topic',slug:'topic',title:'关联页',content:'整理说明['},
      {...page,id:'guide',slug:'guide',title:'合成指引',content:'示例'}
    ]}}
  Object.assign(win,{FTKB:{host,handlers,window:'test'},FundsAppNavigation:{page:'knowledge'},
    caseContext:()=>({...context}),isCurrentCase:c=>c.caseId===context.caseId&&c.generation===context.generation,
    TextDecoder,TextEncoder,ResizeObserver:class {observe(){} unobserve(){} disconnect(){}},
    matchMedia:()=>({matches:false,addEventListener(){},removeEventListener(){}}),
    async fetch(path,init){
      const op=path.split('/').at(-1)
      if(op==='bind'){
        const {request,case:id}=JSON.parse(init.body)
        await opening
        return Response.json({...manifest,session:'s'+request,page_binding:'p'+request,
          ...(id==='8'?{draft_scope:'another',draft_context:'other',draft:null}:{})})
      }
      if(op==='status')return status()
      if(op==='organize')return Response.json(manifest.desk)
      if(op==='draft'){
        const body=JSON.parse(init.body),{draft}=body
        if(body.request!==1){
          replacements.push(body)
          return Response.json({saved:true,draft_revision:'chosen'})
        }
        if(draft.content==='整理说明[[')return Response.json({saved:true})
        drafts.push(draft.content)
        return pending.promise
      }
      throw Error('Unexpected request '+op)
    }})
  // JSDOM lacks layout, shadow-root stylesheets and selection commands.
  win.document.execCommand=()=>false
  Object.defineProperty(win.HTMLStyleElement.prototype,'sheet',{get(){return new win.CSSStyleSheet()}})
  win.document.elementFromPoint=()=>host
  win.HTMLElement.prototype.scrollIntoView=()=>{}
  win.HTMLElement.prototype.getBoundingClientRect=win.Range.prototype.getBoundingClientRect=()=>new win.DOMRect()
  win.Range.prototype.getClientRects=()=>[]
  win.eval(fs.readFileSync(markedFile,'utf8'))
  win.eval(desk[0].output.find(x=>x.type==='chunk').code)
  const root=host.shadowRoot
  const until=async fn=>{
    for(let i=0;i<200;i++){
      const found=fn()
      if(found)return found
      await new Promise(resolve=>setTimeout(resolve,10))
    }
    throw Error('Editor did not reach '+fn.toString())
  }
  try{
    handlers.shown(true)
    const edit=await until(()=>root.querySelector('[aria-label="编辑提炼页"]'))
    edit.click()
    const dom=await until(()=>root.querySelector('.rich-note [contenteditable=true]'))
    await until(()=>root.activeElement===dom)
    function type(data,options={}){
      const event=new win.InputEvent('beforeinput',{data,inputType:'insertText',bubbles:true,cancelable:true,...options})
      dom.dispatchEvent(event)
      return event.defaultPrevented
    }
    assert.equal(type('@'),false)
    assert.equal(type('[',{isComposing:true}),false)
    assert.equal(type('[',{inputType:'insertFromPaste'}),false)
    assert.equal(type('['),true)
    const choice=await until(()=>root.querySelector('.bn-suggestion-menu-item'))
    assert.ok(choice.textContent.includes('合成指引'))
    const anchor=dom.firstChild // The node measured by BlockNote during dismissal.
    choice.click()
    root.querySelector('.save-note').click()
    await until(()=>drafts.length)
    assert.deepEqual(drafts,['整理说明[[合成指引]]'])
    assert.ok(anchor.isConnected&&dom.firstChild===anchor)
    assert.equal(dom.getAttribute('contenteditable'),'false')
    assert.ok(dom.closest('[inert]'))
    assert.equal(type('[['),false)
    assert.equal(dom.textContent,'整理说明合成指引')
    pending.resolve(Response.json({detail:'暂存失败'},{status:409}))
    await until(()=>root.querySelector('.editor-error'))
    assert.ok(root.querySelector('.rich-note [contenteditable=true]')===dom&&dom.firstChild===anchor)
    assert.equal(dom.closest('[inert]'),null)
    assert.equal(dom.textContent,'整理说明合成指引')
    // The write fails (service down, disk full): closing the window must ask, not silently do nothing.
    assert.equal(await handlers.saveDraft(),'held')
    assert.equal(dom.textContent,'整理说明合成指引')
    console.log('Wiki picker, immediate save lock and draft recovery passed')

    // Another window saved to the same page at the same published edition.
    manifest.draft={id:'topic',version:1,wiki:true,title:'关联页',content:'另窗暂存',aliases:[]}
    manifest.draft_revision='peer'
    status=()=>Response.json({detail:'失效'},{status:409,headers:{'X-FTKB-Binding':'expired'}})
    win.dispatchEvent(new win.Event('focus'))
    const button=label=>[...root.querySelectorAll('button')].find(b=>b.textContent===label)
    const reopen=await until(()=>button('重新打开'))
    assert.ok(!root.textContent.includes('整理说明'))
    status=()=>Response.json({busy:false})
    if(published){
      Object.assign(manifest,{seq:2,draft_context:'second',draft:null})
      Object.assign(manifest.view.pages[0],{version:2,content:'对窗已发布'})
      reopen.click()
      const copy=()=>root.querySelector('.draft-conflict textarea[readonly]')
      assert.equal((await until(copy)).value,drafts[0])
      assert.equal(await handlers.saveDraft(),'held')
      assert.ok(!button('暂存本窗内容')&&!button('用本窗内容替换草稿'))
      for(const change of ['other','recreated','source','page']){
        handlers.shown(false)
        context.caseId=change==='other'?'8':'7'
        context.generation++
        manifest.draft_scope=change==='recreated'?'recreated':'instance'
        manifest.view.documents[0].sha256=change==='source'?'changed':'first'
        manifest.view.pages[0].id=change==='page'?'replacement':'topic'
        handlers.shown(true)
        await until(()=>root.querySelector('.workspace'))
        assert.ok(!copy()&&!root.textContent.includes(drafts[0]))
      }
      handlers.shown(false)
      manifest.view.pages[0].id='topic'
      Object.assign(manifest,{seq:4,draft_context:'restored'})
      handlers.shown(true)
      const text=await until(copy)
      text.focus()
      assert.equal(text.value.slice(text.selectionStart,text.selectionEnd),drafts[0])
      button('放弃本窗修改').click()
      await until(()=>!copy())
      assert.equal(await handlers.saveDraft(),true)
      handlers.shown(false)
      handlers.shown(true)
      await until(()=>root.querySelector('.workspace'))
      assert.ok(!copy()&&!root.textContent.includes(drafts[0]))
      assert.equal(await handlers.saveDraft(),true)
      assert.deepEqual(replacements,[])
      console.log('Earlier edition is copy-only after reauthorization and releases the close guard on discard')
      return
    }
    reopen.click()
    const replace=()=>button('用本窗内容替换草稿')
    await until(replace)
    assert.ok(root.textContent.includes('另窗暂存')&&root.textContent.includes(drafts[0]))
    assert.equal(await handlers.saveDraft(),'held')
    handlers.shown(false)
    assert.equal(await handlers.saveDraft(),'held')
    // The desktop asks before closing and does not wait long: a slow opening must not hold up the answer.
    const slow=Promise.withResolvers()
    opening=slow.promise
    handlers.shown(true)
    assert.equal(await Promise.race([handlers.saveDraft(),new Promise(resolve=>setTimeout(resolve,500,'late'))]),'held')
    opening=null
    slow.resolve()
    await until(replace)
    assert.deepEqual(replacements,[])

    // The user clicked replace, but before the status check returned, the
    // case changed and came back. The old click must not inherit the new grant.
    const late=Promise.withResolvers()
    status=()=>late.promise
    replace().click()
    status=()=>Response.json({busy:false})
    function switchCase(caseId){
      context.caseId=caseId
      context.generation++
      win.dispatchEvent(new win.Event('funds:feedback-binding'))
      assert.equal(root.querySelector('.workspace'),null)
    }
    switchCase('8')
    await until(()=>root.querySelector('.workspace'))
    assert.ok(!root.textContent.includes('另窗暂存')&&!root.textContent.includes(drafts[0]))
    switchCase('7')
    await until(replace)
    late.resolve(Response.json({busy:false}))
    await new Promise(resolve=>setImmediate(resolve))
    assert.deepEqual(replacements,[])
    replace().click()
    await until(()=>root.querySelector('.draft-entry'))
    assert.equal(replacements.length,1)
    assert.equal(replacements[0].draft.content,drafts[0])
    assert.equal(replacements[0].draft_revision,'peer')
    assert.equal(replacements[0].page_binding,'p5')
    assert.equal(await handlers.saveDraft(),true)
    console.log('Conflicting drafts survive close, navigation and delayed decisions across rebinds')
  }finally{handlers.shown(false);win.close()}
}
await checkWikiInput()
await checkWikiInput(true)

report.complete=Object.values(report.results).every(Boolean)
console.log('Editor conversion checks',report.complete,Object.entries(report.results).filter(([,ok])=>!ok).map(([k])=>k))
w.close()
if(!report.complete)process.exitCode=1
