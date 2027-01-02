import React, {useCallback, useEffect, useLayoutEffect, useRef, useState} from 'react'
import {createRoot} from 'react-dom/client'
import {flushSync} from 'react-dom'
import {LockSimple} from '@phosphor-icons/react'
import {Empty} from './atoms.jsx'
import {Workspace} from './workspace.jsx'
import {installSettings} from './settings.jsx'
import './desk.css'

const nav=window.FundsAppNavigation
// rail.mjs (served as /api/knowledge/rail.js) made the page element, the rail button and the window token.
const {host,handlers}=window.FTKB
const shadow=host.attachShadow({mode:'open'})
const style=document.createElement('link')
style.rel='stylesheet'
style.href='/static/knowledge/desk.css'
const container=document.createElement('div')
container.id='root'
shadow.append(style,container)
const root=createRoot(container)
// Workbench shortcuts keep working on this page; only keys the page handled itself, or typing in its fields and
// editors, stay inside it.
host.addEventListener('keydown',e=>{
  const target=e.composedPath()[0]
  const typing=target instanceof Element&&!!target.closest('input,textarea,select,[contenteditable=""],[contenteditable="true"],.cm-editor')
  if(e.defaultPrevented||typing)e.stopPropagation()
})
let selectedScope='case'
let visible=false, binding=null, generation=null, requestId=0, pageBinding=null, citation=null
const epoch=window.FTKB.window
const valid=b=>visible && binding===b && isCurrentCase(b.context,true)
// A peer can only ask us to recheck. No window token, case or grant leaves this page.
const peers=window.BroadcastChannel?new BroadcastChannel('funds-knowledge-binding'):null

async function post(path,payload){
  const form=payload instanceof FormData
  let r
  try{
    r=await fetch('/api/knowledge/'+path,{
      method:'POST',credentials:'same-origin',headers:form?{}:{'Content-Type':'application/json'},
      signal:path==='status'?AbortSignal.timeout(8000):undefined,
      body:form?payload:JSON.stringify(payload)
    })
  }catch{
    throw Error('本机知识库服务未连接，请重新打开循迹并查看当前版本。')
  }
  if(path==='bind'&&!payload.background)peers?.postMessage('recheck')
  if(r.status===409&&r.headers.get('x-ftkb-binding')==='expired'&&binding){
    const page=form?payload.get('page_binding'):payload.page_binding
    if(page&&page===binding.pageBinding)expire(binding)
  }
  if(r.status===413)throw Error('上传内容过大，请分批添加文档。')
  if(!r.headers.get('content-type')?.includes('application/json'))
    throw Error('本机知识库服务未能完成请求，请稍后重新打开。')
  let data
  try{data=await r.json()}catch{throw Error('本机服务返回不完整，请重新打开知识库检查版本。')}
  if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:'请求未完成，请检查上传内容。')
  if(path==='draft'&&data?.saved!==true)throw Error('未能确认草稿已暂存，请重新打开知识库核对。')
  return data
}

// The settings panel also runs on the home page, after the background bind.
handlers.settings=installSettings(async patch=>{
  const context=caseContext(),request=requestId
  await settled
  const page=pageBinding
  const current=()=>page&&page===pageBinding&&request===requestId&&isCurrentCase(context,false)
  if(!current()||(binding&&page!==binding.pageBinding))throw Error('当前案件或会话已经改变。')
  const prefs=await post('reading',{case:String(context.caseId||''),window:epoch,page_binding:page,patch})
  if(!current())throw Error('当前案件或会话已经改变。')
  return prefs
})

/** @extends {React.Component<{children: React.ReactNode}>} */
class Boundary extends React.Component {
  state={failed:false}
  static getDerivedStateFromError(){return {failed:true}}
  render(){
    if(this.state.failed)return <Empty title="知识库打开失败"><button onClick={bind}>重新打开</button></Empty>
    return this.props.children
  }
}

function DraftConflict({local,stored,choose,outdated=false}){
  const [saving,setSaving]=useState(false),[error,setError]=useState('')
  const samePage=!stored||(stored.id===local.id&&stored.version===local.version&&!!stored.wiki===!!local.wiki)
  async function resolve(replace){
    if(saving)return
    setSaving(true)
    try{await choose(replace)}
    catch(e){setError(e.message)}
    finally{setSaving(false)}
  }
  function preview(label,value){
    return <section>
      <h2>{label}</h2>
      {value?<><strong>{value.title||'未命名笔记'}</strong>
        {!!value.aliases?.length&&<p>别名　{value.aliases.join('、')}</p>}
        {outdated?<textarea readOnly aria-label={label} rows={10} value={value.content}
          onFocus={event=>event.currentTarget.select()}/>:<pre>{value.content}</pre>}</>:<p>草稿已被移除。</p>}
    </section>
  }
  return <div className="workspace"><main className="draft-conflict scroll">
    <h1>{outdated?'知识库已更新':'草稿已改变'}</h1>
    {outdated?<p>本窗未保存的修改来自旧版本，只能复制。请先复制需要保留的文字，再放弃本窗修改。</p>:
      <p>本窗的修改还没有保存。请先核对两份内容，选择后只保留一份。</p>}
    {!outdated&&!samePage&&<p>两份草稿属于不同页面，不能直接替换。请先复制需要保留的本窗内容。</p>}
    <div className="draft-options">
      {!outdated&&preview('已暂存',stored)}
      {preview('本窗未保存',local)}
    </div>
    {error&&<p role="alert" className="error">{error}</p>}
    <div className="draft-actions">
      <button type="button" className="outline" disabled={saving} onClick={()=>resolve(false)}>
        {!outdated&&stored?'保留已暂存的草稿':'放弃本窗修改'}</button>
      {!outdated&&samePage&&<button type="button" className="primary" disabled={saving} onClick={()=>resolve(true)}>
        {stored?'用本窗内容替换草稿':'暂存本窗内容'}</button>}
    </div>
  </main></div>
}

const reasons={capacity:'没有足够的空间留存上一版。',stale:'核对对象已改变。',source:'原件或定位信息已改变。',
  protected_note:'提炼会改变已有笔记或页面修订，已停止。',model_budget:'模型未能处理完整内容，请拆分文档或切换模型。',
  missing_wiki:'有片段没有生成可回查的 Wiki，请拆分文档后重试。',no_evidence:'没有查到可核实的原文。',
  length:'文件超过提炼范围。',model_unanswered:'本机模型没有答完这份资料，可稍后重试。',model_failed:'本机模型处理这份资料时连续 3 次异常退出，可稍后重试或拆分资料。',dangling_link:'未能建立准确的反向链接。',shutdown:'未能安全关闭本机引擎。',
  engine:'本机检索引擎没有接受这份资料。',not_indexed:'本机检索引擎未能为这份资料建立索引。',
  unreadable:'无法读出这份资料的内容。',not_tried:'前面连续两份资料处理失败，这份没有处理，可稍后重试。',
  timeout:'处理超过时限，可稍后重试或拆分资料。',sections:'分段结果无法核对，请拆分文档后重试。',ocr:'文件需要先识别图中文字。'}
const toldEndings=new Set()
const cause=code=>reasons[code]||'出现未能识别的问题，已记入本机运行记录。'
// The files a batch went on without: a title, and every name with its cause.
function leftOut(files){
  if(!files?.length)return []
  const groups=new Map()
  for(const {name,reason} of files)groups.set(cause(reason),(groups.get(cause(reason))||'')+'《'+name+'》')
  return [files.length+' 份资料未能收入',[...groups].map(([why,names])=>names+why).join('')]
}

function Library({b,initial}){
  const [data,setData]=useState(initial),[task,setTask]=useState({})
  const [ready,setReady]=useState(false)
  const seq=useRef(initial.seq), pending=useRef(false), poll=useRef(0), clock=useRef(null)
  const lastStatus=useRef(0)
  const api=useCallback(async (path,value={})=>{
    const version=data.seq
    if(!valid(b)||version!==seq.current)throw Error('当前版本已失效。')
    const base={case:String(b.context.caseId||''),session:initial.session,seq:version,
      scope:b.scope,page_binding:initial.page_binding}
    if(path==='source'&&b.cite&&version===initial.seq&&value.id===initial.source)
      value={...value,citation:b.cite.locator}
    if(value instanceof FormData){
      for(const [k,v] of Object.entries(base))value.set(k,String(v))
    }else value={...value,...base}
    const result=await post(path,value)
    if(!valid(b)||version!==seq.current)throw Error('当前版本已失效。')
    if(path==='draft'&&value.stamp===b.stamp)b.draftRevision=result.draft_revision
    if(path==='supply'){
      publish(result.manifest,{source:value.get('id')})
      say('原件已补回，与导入时一致。')
    }
    if(path==='status'){
      if(typeof result?.busy!=='boolean')throw Error('无法核对当前会话。')
      lastStatus.current=performance.now()
    }
    return result
  },[b,data.seq])
  function say(title,severity='success',more={}){
    if(valid(b)&&title)window.FundsFeedback.notify({scope:b.context,severity,title,dedupeKey:'knowledge:'+title,...more})
  }
  const logNotice=useRef(false)
  function warnIfUnlogged(info){
    if(info.diagnostics_unavailable&&!logNotice.current){
      logNotice.current=true
      say('部分运行记录未能写入。保存和撤回结果可在整库历史中核对。','warning')
    }
  }
  b.notice=say
  b.seq=data.seq
  b.draftContext=data.draft_context
  b.recoveryKey=draft=>recoveryKey(data,draft)
  b.saved=()=>{if(valid(b)&&data.seq===seq.current)interrupted.delete(b.draftContext)}
  function publish(manifest,change){
    warnIfUnlogged(manifest)
    b.draftRevision=manifest.draft_revision
    b.conflict=false
    seq.current=manifest.seq
    setData({...manifest,source:change?.source,selected:change?.id})
  }
  // A status probe must never replace the task poll, cancel a submitted write,
  // or use a reply from before a new focus / takeover to uncover the desk.
  useLayoutEffect(()=>{
    let turn=0,timer,focused
    const conceal=()=>{
      turn++
      if(!container.hidden)focused=shadow.activeElement
      container.hidden=container.inert=true
    }
    async function check(uncover=false){
      const ticket=turn
      try{
        const status=await api('status')
        if(ticket!==turn||!valid(b)||data.seq!==seq.current)return false
        if(status.manifest){
          // A local publication is consumed by inspect/run, including its receipt.
          if(pending.current)conceal()
          else expire(b)
          return false
        }
        if(uncover&&!document.hidden){
          container.hidden=container.inert=false
          if(focused?.isConnected&&!shadow.activeElement)focused.focus({preventScroll:true})
          focused=null
        }
        return !container.hidden
      }catch{
        if(ticket===turn&&data.seq===seq.current)expire(b,'无法核对知识库会话，请重新打开。')
        return false
      }
    }
    const resume=()=>{conceal();void check(true)}
    async function idle(){
      // An in-flight submission may not have started its task poll yet.
      if(!pending.current||performance.now()-lastStatus.current>=1000)await check()
      if(valid(b)&&data.seq===seq.current)timer=setTimeout(idle,1000)
    }
    b.check=()=>!container.hidden&&check()
    if(document.hidden)conceal()
    else if(container.hidden)resume()
    timer=setTimeout(idle,1000)
    peers?.addEventListener('message',resume)
    window.addEventListener('focus',resume)
    window.addEventListener('pageshow',resume)
    window.addEventListener('pagehide',conceal)
    document.addEventListener('visibilitychange',resume)
    return ()=>{
      turn++
      delete b.check
      clearTimeout(timer)
      peers?.removeEventListener('message',resume)
      window.removeEventListener('focus',resume)
      window.removeEventListener('pageshow',resume)
      window.removeEventListener('pagehide',conceal)
      document.removeEventListener('visibilitychange',resume)
    }
  },[api])
  function sayEnded({event,total,rejected,reason}){
    const [title,detail]=leftOut(rejected)
    if(event==='published')say(title&&title+'，其余已收入。','warning',{detail})
    else if(event==='failed'){
      if(title&&rejected.length===total)say(title+'，已保留上一版本。','error',{detail})
      else say(cause(reason)+'已保留上一版本。','error',{detail})
    }
  }
  async function inspect(op,report=true){
    try{
      const current=await api('status')
      if(!valid(b) || op!==poll.current)return
      warnIfUnlogged(current)
      if(current.ended){
        // Kept by the service until a page has shown it, whatever else runs and however the page was opened.
        if(!toldEndings.has(current.ended.id))sayEnded(current.ended)
        toldEndings.add(current.ended.id)
        api('status',{shown:current.ended.id}).catch(()=>{})
      }
      if(current.manifest){
        publish(current.manifest,current.mode==='index'?{source:current.manifest.view.documents.at(-1)?.id}:current.change)
        if(report){
          const change=current.change?.kind
          say(change==='exclude'?'已保留原文摘录，生成草稿未采用。':change==='reconsider'?'已放回待核对。':
            change==='wiki_edit'?'页面修订已保存，提炼原稿已保留。':change==='wiki_restore'?'已恢复此页，其他页面保持原样。':
            current.change?'笔记已保存。':current.mode==='index'?'已建立原文索引。可在主页查证，或从原文继续提炼。':
            '原文、Wiki 和图谱已重开核对。')
        }
      }
      pending.current=!!current.busy
      setTask(current)
      setReady(true)
      if(!current.busy&&!current.ended&&report&&current.event==='failed')sayEnded(current)
      if(current.busy)clock.current=setTimeout(()=>inspect(op),current.action==='note'?520:1650)
    }catch(e){
      if(op===poll.current&&data.seq===seq.current)expire(b,'未能读取任务状态，请重新打开知识库。')
    }
  }
  useEffect(()=>{
    if(initial.interrupted?.discarded)say('上次处理未完成，已清理未发布的临时副本。原版本仍可使用。','warning')
    if(initial.interrupted?.retained)say('有临时副本未能安全识别，已原样保留。','warning')
    const lost=initial.view.documents.filter(d=>d.unavailable)
    if(lost.length)say('《'+lost[0].name+'》'+(lost.length>1?'等 '+lost.length+' 份资料的':'的')+'原件已损坏或缺失，依据它的条目暂不显示，其余照常使用。打开这份资料即可补回原件。','warning')
    if(initial.recovered)say('已找回未写入的草稿。请打开草稿检查并保存。','warning')
    inspect(++poll.current,false)
    return ()=>{poll.current++;clearTimeout(clock.current)}
  },[])
  async function run(path,value={}){
    if(!valid(b)||data.seq!==seq.current)throw Error('当前版本已失效。')
    if(pending.current && path!=='cancel')throw Error('当前任务尚未结束。')
    pending.current=true
    const op=++poll.current
    clearTimeout(clock.current)
    setTask({busy:true,action:path,event:'starting'})
    try{
      const response=await api(path,value)
      if(!valid(b) || op!==poll.current)return
      if(['rollback','restore','branch'].includes(path)){
        publish(response)
        pending.current=false
        setTask({})
        say(path==='branch'?'已切换历史。上一份工作保留在整库历史中。':path==='restore'?'资料、笔记、链接和检索范围已恢复。':'已切换到较早版本，可从历史中恢复。')
      }else{
        await inspect(op)
        if(path==='cancel')say('已停止，未发布的内容没有写入当前库。')
      }
    }catch(e){
      if(valid(b)&&op===poll.current){
        pending.current=false
        setTask({})
        if(path==='cancel')await inspect(op)
        throw e
      }
    }
  }
  async function recheck(){
    try{
      const current=await api('status')
      if(valid(b)&&typeof current.embedding==='boolean')setData(value=>({...value,embedding:current.embedding}))
    }catch(e){}
  }
  if(!ready)return null
  const older=previousDraft(data)
  if(older){
    const [context,entry]=older
    return <DraftConflict key={context} outdated local={entry.draft} stored={null} choose={async()=>{
      if(!await b.check?.()||!valid(b)||seq.current!==data.seq||interrupted.get(context)!==entry)return
      interrupted.delete(context)
      setData({...data})
    }}/>
  }
  const held=waitingDraft(b)
  if(held&&b.conflict)return <DraftConflict local={held.draft} stored={data.draft} choose={async replace=>{
    if(!await b.check?.()||!valid(b)||held!==waitingDraft(b))return
    if(replace){
      if(!data.draft_revision)throw Error('无法确认草稿版本，请重新打开知识库。')
      await api('draft',{draft:held.draft,request:b.request,stamp:++b.stamp,draft_revision:data.draft_revision})
    }
    if(!valid(b)||held!==waitingDraft(b))return
    b.saved()
    b.conflict=false
    setData({...data,draft:replace?held.draft:data.draft})
  }}/>
  return <Workspace key={data.seq} data={data} api={api} b={b} run={run} task={task}
     name={initial.case_name} say={say} recheck={recheck}/>
}

// Unwritten text stays in this window, isolated by case incarnation, scope and edition.
// Only a fresh binding can compare it with the current draft.
let settled=Promise.resolve(true),opened=settled
const interrupted=new Map()
// An earlier edition can supply text for copying only after a fresh grant
// for the same case instance, library and page with the same originals.
function recoveryKey(data,draft){
  if(!data.draft_scope)return null
  if(!draft.id)return draft.wiki?null:JSON.stringify([data.draft_scope,null])
  const page=data.view.pages.find(p=>p.id===draft.id)
  if(!page||(draft.wiki?!page.editable:!page.manual))return null
  if(!draft.wiki)return JSON.stringify([data.draft_scope,page.id,'note'])
  const sources=(page.source_refs||[]).map(id=>[id,data.view.documents.find(d=>d.id===id)?.sha256])
  if(sources.some(([,digest])=>!digest))return null
  return JSON.stringify([data.draft_scope,page.id,'wiki',page.slug,sources,page.anchors,page.slices])
}
function previousDraft(data){
  for(const [context,entry] of interrupted){
    if(context!==data.draft_context&&entry.recovery&&entry.recovery===recoveryKey(data,entry.draft))
      return [context,entry]
  }
}
function waitingDraft(b){
  return b?.draftContext&&interrupted.get(b.draftContext)
}
function remember(b,pending){
  if(b.draftContext&&pending)interrupted.set(b.draftContext,{...pending,revision:b.draftRevision,
    recovery:b.recoveryKey(pending.draft)})
}
async function settle(b,detaching=false){
  const held=waitingDraft(b)
  if(b?.conflict)return true // No automatic write, even on close or navigation.
  const pending=b?.capture?.()||held
  if(!pending)return true
  if(!isCurrentCase(b.context,true)){
    remember(b,pending)
    return true
  }
  const payload={case:String(b.context.caseId||''),draft:pending.draft,seq:pending.seq,session:b.session,request:b.request,
    scope:b.scope,page_binding:b.pageBinding,stamp:++b.stamp}
  try{
    if(held)Object.assign(payload,{draft_revision:held.revision})
    const result=await post('draft',payload)
    if(payload.stamp===b.stamp)b.draftRevision=result.draft_revision
    if(held&&held===waitingDraft(b))interrupted.delete(b.draftContext)
    return true
  }catch{
    if(detaching)remember(b,pending)
    else if(b===binding){
      const reason='草稿还没有保存，请检查文字长度和磁盘空间。'
      if(b.onError)b.onError(reason)
      else b.notice?.(reason,'error')
    }
    return false
  }
}
handlers.saveDraft=async()=>{
  const current=binding
  await settled
  if(current!==binding)return false
  const saved=await settle(current)
  if(current!==binding)return false
  // A draft that cannot be written is the user's choice; otherwise the window could never be closed.
  if(!saved)return 'held'
  return interrupted.size?'held':true
}
function expire(b,title='当前案件或会话已经改变。'){
  if(binding!==b)return
  // A takeover in another window can revoke the desk without a local navigation event.
  // Keep unsaved text in memory only. A manual reopen must obtain a fresh binding.
  remember(b,b.capture?.())
  binding=null
  pageBinding=null
  generation=null
  flushSync(()=>root.render(<div className="fallback"><Empty icon={LockSimple} title={title}>
    <button className="outline" type="button" onClick={bind}>重新打开</button>
  </Empty></div>))
  container.hidden=container.inert=false
}
function unbind(){
  if(binding?.capture||waitingDraft(binding))settled=settle(binding,true)
  binding=null
  flushSync(()=>root.render(null))
  container.hidden=container.inert=false
}
function bind(){
  unbind()
  const context=caseContext()
  if(generation!==context.generation)selectedScope='case'
  const b=binding={context, request:++requestId,stamp:0,cite:citation,session:null,seq:null,
    scope:citation?.scope||selectedScope,notice:null,pageBinding:null,check:null,
    draftContext:null,draftRevision:null,recoveryKey:null,conflict:false,
    async switchLibrary(){
      if(!await b.check?.()||!valid(b))return
      if(waitingDraft(b))return b.notice?.('请先保存未写入的草稿。','warning')
      selectedScope=b.scope==='general'?'case':'general'
      bind()
    }
  }
  citation=null
  generation=b.context.generation
  if(!visible)return
  const waiting=text=>root.render(<div className="fallback"><Empty icon={LockSimple} title={text}/></div>)
  waiting(b.scope==='general'?'正在打开通用知识库…':'正在打开本案知识库…')
  const data={case:String(b.context.caseId || ''),generation,request:b.request,window:epoch,scope:b.scope}
  // One opening at a time: a second click waits, and names the binding the service then holds.
  // Kept apart from settled, so that closing the window never waits for a slow opening.
  const opening=Promise.all([settled,opened]).then(async()=>{
    if(!valid(b))return
    let recovery=null
    if(b.cite&&!pageBinding){
      // After a reload this page holds no library yet. The click opens the page, so it is bound like any other opening.
      const first=await post('bind',{...data})
      if(first.allowed&&isCurrentCase(b.context,false))pageBinding=first.page_binding
      if(!valid(b)||!first.allowed)return first
      recovery=first.interrupted // Told once by the service, shown once the citation has opened.
      data.request=b.request=++requestId
    }
    if(b.cite)Object.assign(data,{citation:b.cite.locator,page_binding:pageBinding})
    const payload=await post('bind',data).catch(error=>{if(b.cite)pageBinding=null;throw error})
    if(payload.allowed&&isCurrentCase(b.context,false))pageBinding=payload.page_binding
    if(recovery)payload.interrupted=recovery
    return payload
  })
  opened=opening.then(()=>true,()=>false)
  opening
    .then(payload=>{
      if(!valid(b)||!payload)return
      if(!payload.allowed)return waiting('当前案件已不存在或已关闭，请重新选择案件。')
      if(payload.scope!==b.scope)return waiting('知识库范围已改变，请重新打开。')
      selectedScope=b.scope
      b.session=payload.session
      b.pageBinding=payload.page_binding
      b.draftContext=payload.draft_context
      b.seq=payload.seq
      b.draftRevision=payload.draft_revision
      const held=waitingDraft(b)
      if(held){
        b.conflict=!held.revision||held.revision!==b.draftRevision
        if(!b.conflict){payload.recovered=true;payload.draft=held.draft}
      }
      pageBinding=payload.page_binding
      root.render(<Boundary key={b.request}><Library b={b} initial={payload}/></Boundary>)
    }).catch(e=>{
      if(!valid(b))return
      root.render(<div className="fallback"><Empty icon={LockSimple} title={e.message}>
        <button className="outline" type="button" onClick={()=>bind()}>重新打开</button>
      </Empty></div>)
    })
}

// The link was already claimed by rail.mjs (sourceLink) in the Agent frame's click.
// The Agent stays beside every page, so a citation opens from any of them, the knowledge page included.
handlers.locate=async(caseId,target)=>{
  if(String(caseContext().caseId)!==caseId)return
  if(visible){
    const b=binding
    if(b?.check&&!await b.check()||binding!==b||!visible||String(caseContext().caseId)!==caseId)return
    if(waitingDraft(b))return b.notice?.('请先保存未写入的草稿。','warning')
    citation=target
    return bind()
  }
  syncCase()
  citation=target
  if(!nav.show('knowledge'))citation=null
}
handlers.shown=active=>{
  visible=active
  if(active)bind()
  else unbind()
}
window.addEventListener('funds:feedback-binding',()=>{
  if(visible&&binding&&!isCurrentCase(binding.context,true))bind()
  else if(!visible)syncCase()
})
function syncCase(){
  const context=caseContext()
  if(visible||context.generation===generation)return
  generation=context.generation
  pageBinding=null
  selectedScope='case'
  const data={case:String(context.caseId||''),generation,request:++requestId,window:epoch,background:true}
  // A first click can load this module and require its background binding in the
  // same turn. Wait for that exact window/request before presenting the link.
  settled=settled.then(async()=>{
    if(!isCurrentCase(context,false))return false
    const result=await post('bind',data)
    if(result.allowed&&isCurrentCase(context,false))pageBinding=result.page_binding
    return !!result.allowed
  }).catch(()=>{
    if(!visible&&generation===context.generation)generation=null
    return false
  })
}
// A reload or a closed window lets the next page of the same or another case take the library over.
window.addEventListener('pagehide',()=>{
  void fetch('/api/knowledge/leave',{method:'POST',credentials:'same-origin',keepalive:true,
    headers:{'Content-Type':'application/json'},body:JSON.stringify({window:epoch})}).catch(()=>{})
})
window.addEventListener('funds-trace:workbench',syncCase)
if(window.fundsWorkbenchReady)syncCase()
