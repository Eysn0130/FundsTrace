// The library suite uses its fresh in-memory build. The CLI can also check a packaged desk.js.
import {pathToFileURL} from 'node:url'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
import {setTimeout as delay} from 'node:timers/promises'

export async function checkHistory(bundle){
  const {JSDOM}=createRequire(new URL('../package.json',import.meta.url))('jsdom')
  const {window:w}=new JSDOM('<section></section>',{url:'http://127.0.0.1:34265',runScripts:'outside-only',pretendToBeVisual:true})
  const host=w.document.querySelector('section'),handlers={}
  const old={names:['清单.txt'],pages:3,edges:1,change:{kind:'wiki_edit',title:'待核条目 abc',version:2}}
  const current={names:['清单.txt'],pages:4,edges:2,change:{kind:'wiki_edit',title:'关联页',version:3}}
  const manifest={allowed:true,scope:'case',seq:4,case_name:'合成资料',draft_context:'ctx',embedding:true,
    desk:{recent:[],favorites:[],archived:[],organized:[],saved:[],tags:{},properties:{}},
    reading:{font:15,widths:{},model:'9b'},view:{documents:[],pages:[],graph:{nodes:[],edges:[]}},
    history:[old,current],branches:[{names:old.names,pages:3,edges:1,number:3,title:old.change.title,notes:0}],
    redo:true,restorable:2,restore_preview:{...current,edges:3,change:{...current.change,title:'下一页',version:4}}}
  Object.assign(w,{FTKB:{host,handlers,window:'test'},FundsAppNavigation:{page:'knowledge'},
    caseContext:()=>({caseId:'7',generation:1}),isCurrentCase:()=>true,
    TextDecoder,TextEncoder,ResizeObserver:class {observe(){} disconnect(){}},
    async fetch(path,init){
      const op=path.split('/').at(-1)
      if(op==='bind')return Response.json({...manifest,session:'s',page_binding:'p'})
      if(op==='status')return Response.json({busy:false})
      if(op==='usage')return Response.json({versions:4})
      if(op==='reading')return Response.json(manifest.reading)
      if(op==='branch'){
        assert.equal(JSON.parse(init.body).number,3)
        return Response.json({...manifest,seq:5,history:[old,{unavailable:true},current],
          restore_preview:{unavailable:true},branches:[{number:4,unavailable:true}]})
      }
      throw Error('Unexpected request '+op)
    }})
  w.HTMLElement.prototype.hidePopover=()=>{}
  w.HTMLElement.prototype.scrollIntoView=()=>{}
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
  w.HTMLDialogElement.prototype.close=function(){this.open=false}
  w.eval(readFileSync(new URL('../../static/knowledge/marked.umd.js',import.meta.url),'utf8'))
  w.eval(bundle)
  const root=host.shadowRoot
  const button=label=>[...root.querySelectorAll('button')].find(b=>b.textContent.trim()===label)
  async function waitButton(label){
    for(let i=0;i<200&&!button(label);i++)await delay(10)
    assert.ok(button(label),label)
    return button(label)
  }
  async function press(label){
    const target=await waitButton(label)
    assert.ok(!target.disabled,label)
    target.click()
  }
  const preview=()=>root.querySelector('.confirm-text').textContent
  try{
    handlers.shown(true)
    await press('整库历史v4')
    await press('撤回最近一次')
    await waitButton('确认撤回')
    assert.match(preview(),/待核条目 abc/)
    assert.match(preview(),/3 个条目和 1 条有向链接/)
    await press('返回')
    await press('恢复上次撤回 (2)')
    await waitButton('确认恢复')
    assert.match(preview(),/下一页/)
    assert.match(preview(),/4 个条目和 3 条有向链接/)
    await press('返回')
    await waitButton('撤回最近一次')
    root.querySelector('.history-choices summary').click()
    const branch=root.querySelector('.history-choices button')
    assert.match(branch.textContent,/待核条目 abc/)
    assert.match(branch.textContent,/1 条链接/)
    branch.click()
    await waitButton('确认切换')
    assert.match(preview(),/待核条目 abc/)
    assert.match(preview(),/3 个条目和 1 条有向链接/)
    await press('确认切换')
    await press('整库历史v5')
    await waitButton('撤回最近一次')
    assert.ok(button('撤回最近一次').disabled && button('恢复上次撤回 (2)').disabled)
    assert.ok(root.querySelector('.history-choices button').disabled)
    assert.match(root.querySelector('.timeline ol').textContent,/无法核验/)
    assert.doesNotMatch(root.querySelector('.timeline').textContent,/0 条链接/)
    await press('回到这里')
    await waitButton('确认撤回')
    assert.match(preview(),/撤回最近 2 次/)
    assert.match(preview(),/1 条有向链接/)
    assert.match(preview(),/无法核验/)
    console.log('History, rollback, restore, branch and unavailable editions passed')
  }finally{w.close()}
}

if(process.argv[1] && pathToFileURL(process.argv[1]).href===import.meta.url){
  await checkHistory(readFileSync(process.argv[2]||new URL('./dist/desk.js',import.meta.url),'utf8'))
}
