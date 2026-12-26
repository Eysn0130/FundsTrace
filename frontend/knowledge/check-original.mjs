// A damaged original: refused with another file, and shown again in place once the registered file is supplied.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
import {setTimeout as delay} from 'node:timers/promises'

export async function checkOriginal(bundle){
  const {JSDOM}=createRequire(new URL('../package.json',import.meta.url))('jsdom')
  const {window:w}=new JSDOM('<section></section>',{url:'http://127.0.0.1:34265',runScripts:'outside-only',pretendToBeVisual:true})
  const host=w.document.querySelector('section'),handlers={},notices=[]
  const sound={id:'d1',name:'登记.txt',sha256:'a'.repeat(64),bytes:342,chunks:[],scans:{},parts:[],unread:[],
    locations:[{where:'原文 · 第 1 行',text:'合成登记'}]}
  const lost={...sound,locations:[],unavailable:true}
  const manifest=doc=>({allowed:true,scope:'case',seq:1,case_name:'合成资料',draft_context:'ctx',embedding:true,history:[],
    desk:{recent:[],favorites:[],archived:[],organized:[],saved:[],tags:{},properties:{}},
    reading:{font:15,widths:{},model:'9b'},view:{documents:[doc],pages:[],graph:{nodes:[],edges:[]}}})
  Object.assign(w,{FTKB:{host,handlers,window:'test'},FundsAppNavigation:{page:'knowledge'},
    FundsFeedback:{notify:item=>notices.push(item.title)},caseContext:()=>({caseId:'7',generation:1}),isCurrentCase:()=>true,
    TextDecoder,TextEncoder,ResizeObserver:class {observe(){} disconnect(){}},
    async fetch(path,init){
      const op=path.split('/').at(-1)
      if(op==='bind')return Response.json({...manifest(lost),session:'s',page_binding:'p'})
      if(op==='status')return Response.json({busy:false})
      if(op==='usage')return Response.json({versions:1})
      if(op==='source')return Response.json({blocks:sound.locations})
      if(op==='supply'){
        assert.equal(init.body.get('id'),'d1')
        assert.equal(init.body.get('seq'),'1')
        return init.body.get('document').name==='登记.txt'?Response.json({manifest:{...manifest(sound),seq:2}})
          :Response.json({detail:'这份文件与导入时的原件不一致'},{status:400})
      }
      throw Error('Unexpected request '+op)
    }})
  w.HTMLElement.prototype.hidePopover=()=>{}
  w.HTMLElement.prototype.scrollIntoView=()=>{}
  w.eval(readFileSync(new URL('../../static/knowledge/marked.umd.js',import.meta.url),'utf8'))
  w.eval(bundle)
  const root=host.shadowRoot
  async function until(find,label){
    for(let i=0;i<200&&!find();i++)await delay(10)
    assert.ok(find(),label)
  }
  function choose(name){
    const input=root.querySelector('input[aria-label="选择原件"]')
    Object.defineProperty(input,'files',{configurable:true,value:[new w.File(['合成'],name)]})
    input.dispatchEvent(new w.Event('change',{bubbles:true}))
  }
  try{
    handlers.shown(true)
    await until(()=>root.querySelector('input[aria-label="选择原件"]'),'The damaged file offers to take its original')
    assert.match(notices.join(),/登记\.txt.*损坏或缺失/)
    assert.doesNotMatch(root.textContent,/0 处/)
    choose('另一份.txt')
    await until(()=>root.querySelector('[role=alert]')?.textContent.includes('不一致'),'Another file is refused')
    assert.ok(![...root.querySelectorAll('button')].find(b=>b.textContent==='补回原件').disabled)
    choose('登记.txt')
    await until(()=>root.textContent.includes('原件哈希一致'),'The open document follows the new edition')
    assert.ok(!root.querySelector('input[aria-label="选择原件"]'))
    assert.ok(notices.includes('原件已补回，与导入时一致。'))
    console.log('Damaged original, refused file and supplied original passed')
  }finally{w.close()}
}
