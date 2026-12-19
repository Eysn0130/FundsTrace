// Browser-only fixture, loaded exclusively by check-saving.mjs. Hold the first
// write so the instant between Ctrl S and a busy server is observable.
import React from 'react'
import {createRoot} from 'react-dom/client'
import {Editor,noteSeed,quotedNote} from './editor.jsx'
import {Transfer} from './dialogs.jsx'
import {DocIcon} from './atoms.jsx'
import './desk.css'

const root=createRoot(document.getElementById('mount'))
const tick=()=>new Promise(resolve=>requestAnimationFrame(()=>resolve()))
const check=(ok,reason)=>{if(!ok)throw Error(reason)}
const until=async predicate=>{
  for(let i=0;i<150;i++){if(predicate())return;await tick()}
  throw Error('timeout')
}

async function exercise(mode,fail=false){
  const binding={},book={pages:[],lookup:()=>null},out=[]
  const initial={title:'保存测试',aliases:[],content:mode==='source'?'a\nb 末字':'完整的末字'}
  let release
  const write=()=>new Promise((resolve,reject)=>{release=()=>fail?reject(Error('合成写盘故障')):resolve()})
  root.render(<Editor key={mode+fail} book={book} seq={1} initial={initial} seeded={false} write={write}
    binding={binding} save={value=>out.push(value)} close={()=>{}} stop={()=>{}} busy={false} follow={()=>{}}/>)
  await until(()=>binding.submit&&document.querySelector('.edit-title')&&
    (mode==='source'?document.querySelector('.cm-box:not([hidden])'):document.querySelector('.bn-editor')))
  const done=binding.submit()
  const body=document.querySelector('.writing .reader')
  check(!!release&&body.inert,'draft not sealed')
  check([...body.querySelectorAll('.edit-title,.alias-field input')].every(node=>node.disabled),'editable inputs')
  const content=body.querySelector(mode==='source'?'.cm-content':'.bn-editor')
  const previous=document.activeElement?.className
  content.focus()
  check(!body.contains(document.activeElement),[mode,'focus',previous,document.activeElement?.className,
    content.isContentEditable,body.inert].join(' '))
  check(!content.isContentEditable,mode+' still editable')
  check(!out.length,'premature publication')
  release()
  await done
  await until(()=>!body.inert)
  if(fail)check(!out.length&&document.querySelector('.editor-error')&&document.querySelector('.edit-title').value===initial.title,'lost failed draft')
  else check(out.length===1&&out[0].title===initial.title&&out[0].content===initial.content,'changed last character')
  return mode+(fail?'_recovery':'_sealed')
}
// The browser keeps an invalid item visible while the server numbers only
// files it received. Verify both the displayed selection and the submitted IDs.
async function mixedFiles(){
  const files=[new File([],'empty.txt'),new File(['scan'],'image.png'),new File(['page'],'guide.txt'),new File(['sample'],'unknown.rtf')]
  let sent
  const api=async(op,form)=>{
    if(op!=='plan')return
    check(form.getAll('documents').map(file=>file.name).join(',')==='image.png,guide.txt','filtered input')
    return {ticket:'synthetic',items:[
      {index:0,name:'image.png',characters:9,sections:1,parts:1,recognized:1},
      {index:1,name:'guide.txt',characters:4,sections:1,parts:1,recognized:0}
    ]}
  }
  root.render(<Transfer files={files} model="4b" setModel={()=>{}} nine={false} close={()=>{}}
    submit={async(op,data)=>{sent={op,...data}}} api={api} libraryName="合成验收" redo={false}/>)
  const query=selector=>document.querySelector('.intake-modal '+selector)
  await until(()=>query('.intake-file:not(.blocked) input:checked'))
  const badge=name=>query('[aria-label="导入 '+name+'"]').closest('label').querySelector('.doc-icon svg')
  check(badge('guide.txt').textContent==='TXT'&&badge('image.png').textContent==='PNG','known file badges')
  check(query('[aria-label="导入 unknown.rtf"]').disabled&&!badge('unknown.rtf').textContent.trim(),'unsupported file mislabeled')
  check(query('.ack input')&&query('.primary').disabled&&query('footer small').textContent.includes('2 / 4'),'recognition confirmation')
  query('[aria-label="导入 guide.txt"]').click()
  await tick()
  check(query('.ack input')&&query('.primary').disabled&&query('footer small').textContent.includes('1 / 4'),'scan only')
  query('.ack input').click()
  await tick()
  query('.primary').click()
  await until(()=>sent)
  check(sent.op==='upload'&&sent.scan_ack===true&&sent.selected.join(',')==='0','wrong original')
  return 'mixed_scan_selection'
}
async function fileBadges(){
  const formats={pdf:'PDF',docx:'DOC',xlsx:'XLS',md:'MD',csv:'CSV',txt:'TXT',png:'PNG',jpg:'JPG',jpeg:'JPG',html:'HTML'}
  const extensions=Object.keys(formats)
  root.render(<dl>{extensions.map(ext=>
    <dd className="filetype" key={ext}><DocIcon doc={{name:'fixture.'+ext}} size={17}/>{ext.toUpperCase()}</dd>
  )}</dl>)
  await until(()=>document.querySelectorAll('.filetype').length===extensions.length)
  const selection=window.getSelection()
  for(const [i,row] of [...document.querySelectorAll('.filetype')].entries()){
    const ext=extensions[i],icon=row.querySelector('svg')
    check(icon.textContent===formats[ext]&&icon.getAttribute('aria-hidden')==='true'&&
      icon.getAttribute('focusable')==='false','decorative badge '+ext)
    selection.selectAllChildren(row)
    const value=selection.toString().trim()
    check(value===ext.toUpperCase(),'format selection '+ext+': '+JSON.stringify(value))
    selection.removeAllRanges()
  }
  return 'file_badges'
}

async function run(){
  const checks=[]
  for(const mode of ['source','rich'])for(const broken of [false,true])checks.push(await exercise(mode,broken))
  checks.push(await mixedFiles())
  checks.push(await fileBadges())
  const page={label:'第[01]卷'+('长文件名'.repeat(28))+' · 摘要',slug:'summary/answer'}
  const book={pages:[page],lookup:()=>page}
  const sample=noteSeed(page,'001','第 1 行',book)
  check(Array.from(sample.title).length<=100&&!/[\[\]|]/.test(sample.title)&&
    sample.content.startsWith('关联 [[summary/answer|第［01］卷'),'long filename')
  book.pages.push({label:sample.title,slug:'sample'})
  check(noteSeed(page,'','',book).title===sample.title+' 2','duplicate generated title')
  checks.push('safe_generated_titles')
  const doc={id:'file',name:'长行.txt'}
  const pages=[1,2].map(n=>({label:'长行.txt · 摘要 '+n,slug:'summary/'+n,refs:[doc],page_type:'summary',
    slices:{file:[[0,(n-1)*10,n*10]]}}))
  const source={pages,lookup:name=>pages.find(p=>p.label===name)}
  const quote=(start,end)=>quotedNote(source,doc,{where:'第 1 行',number:1,start,end,text:'摘录'}).content
  check(quote(11,17).includes('摘要 2')&&!quote(11,17).includes('摘要 1'),'wrong part')
  check(quote(8,17).includes('摘要 2')&&quote(8,17).includes('摘要 1'),'spanning quote')
  checks.push('quote_source_ranges')
  root.unmount()
  document.title='OK '+checks.join(' ')
}
run().catch(e=>{document.title='FAIL '+String(e.message).slice(0,90)})
