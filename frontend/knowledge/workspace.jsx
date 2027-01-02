import React, {useEffect, useMemo, useRef, useState} from 'react'
import {
  Archive, ArrowLeft, ArrowRight, ArrowsIn, ArrowsOut, CaretRight,
  CheckCircle, Code, Command, DownloadSimple, FileArrowUp,
  MagnifyingGlass, NotePencil, PencilSimple, SlidersHorizontal,
  Star, Stop, Tag, PencilLine, Sparkle
} from '@phosphor-icons/react'
import {
  DocPdfIcon, DocSheetIcon, DocWordIcon, KnowledgeBookIcon, KnowledgeGraphIcon,
  LibraryVaultIcon, OriginalDocsIcon, PaneListIcon, PanePropsExpandIcon,
  SourceTraceIcon, VersionHistoryIcon
} from './icons.jsx'
import {
  Dimensions, Empty, IconButton, Modal, Model, Splitter, Type, panes, defaultWidths, composing, prepare, readable, DocIcon, documentPage
} from './atoms.jsx'
import {entries, Directory, ListPane} from './browse.jsx'
import {PageMenu} from './surfaces.jsx'
import {Export, Palette, Revisions, Tags, Timeline, Transfer, Properties} from './dialogs.jsx'
import {Editor, noteSeed, quotedNote} from './editor.jsx'
import {Reader, Original, DraftComparison} from './reading.jsx'
import {selectionInside} from './find.mjs'
import {GraphView} from './graph.jsx'
import {Inspector} from './inspect.jsx'
import {changeReading,openReading,useReading} from './settings.jsx'

const stages={
  starting:'正在提交',consulting:'主页正在核对原文', loading:'正在加载本机模型', writing:'正在保存独立笔记版本',stage:'正在准备独立版本',
  ready:'资料库就绪',uploaded:'已接收原文，正在建立索引',processing:'正在自动提炼 Wiki',
  chunks:'正在核对原文分块',candidate:'正在核对页面和链接',cold_verified:'重开核对通过',
  finalizing:'正在补全目录和反向链接',retrieving:'循迹正在查阅本案资料',published:'已发布'
}

function Welcome({general,add,write,busy,restorable,history}){
  return <div className="welcome scroll">
    <div className="welcome-inner">
      <div className="doc-set" aria-hidden>
        <DocWordIcon size={50} weight="duotone"/><DocPdfIcon size={55} weight="duotone"/><DocSheetIcon size={50} weight="duotone"/>
      </div>
      <h1>{general?'建立通用知识库':'从第一份资料开始'}</h1>
      <p>{general?'集中管理制度、工作方法和模板。通用资料与本案原文分开存放。':'导入本案资料，自动整理成可回查、可撤回的知识页。'}</p>
      <div className="welcome-actions">
        <button type="button" className="primary" disabled={busy} onClick={add}><FileArrowUp size={18} aria-hidden/>导入文档</button>
        <button type="button" className="outline" disabled={busy} onClick={write}><NotePencil size={18} aria-hidden/>新建笔记</button>
      </div>
      <p className="upload-hint">也可将文件拖到这里。支持 PDF、Word、Excel、Markdown、TXT、CSV 和图片。</p>
      <small>本机处理 · 单份不超过 12 MiB，每批最多 12 份</small>
      {restorable>0&&<div><button className="text-button restore-hint" type="button" disabled={busy} onClick={history}>
        <VersionHistoryIcon size={16} aria-hidden/>有 {restorable} 批已撤回内容，打开历史恢复</button></div>}
    </div>
  </div>
}

function Progress({task,stop}){
  return <div className="work-progress">
    <progress aria-label="当前任务正在进行"/>
    <span role="status">{task.parts>1?'第 '+task.part+' / '+task.parts+' 段　':''}{task.total>1?'第 '+Math.min(task.total,task.finished+1)+' / '+task.total+' 份　':''}
      {task.waiting?'本机模型正忙，等候中，空闲后自动继续':task.action==='review'?'正在保存核对决定':task.index_only&&task.event==='processing'?'正在建立原文索引':stages[task.event] || '处理中'}</span>
    {task.seconds>0&&<small>{Math.floor(task.seconds/60)} 分 {task.seconds%60} 秒</small>}
    {task.run&&<button type="button" onClick={stop}><Stop size={13} weight="fill" aria-hidden/>停止</button>}
  </div>
}

// Until the local embedding model is in, the page shows the desktop download's own progress (the rail entry's
// snapshot: phase and percent of all model files) and asks again as soon as the download is complete.
function ModelPending({recheck}){
  const bridge=/** @type {any} */(window).FundsDesktopModels
  const [state,setState]=useState(/** @type {any} */(null))
  useEffect(()=>{
    if(!bridge)return
    let live=true
    const unsubscribe=bridge.subscribe?.((/** @type {any} */value)=>{if(live)setState(value)})
    Promise.resolve().then(()=>bridge.state?.()).then((/** @type {any} */value)=>{if(live)setState(current=>current??value)}).catch(()=>{})
    return ()=>{live=false;unsubscribe?.()}
  },[bridge])
  const phase=state?.phase
  useEffect(()=>{if(phase==='ready')recheck()},[phase])
  const percent=Math.floor(Math.max(0,Math.min(100,Number(state?.percent)||0)))
  const open=()=>/** @type {HTMLElement|null} */(document.querySelector('funds-desktop-models .funds-model-button'))?.click()
  const text=phase==='downloading'?'正在下载本机模型 '+percent+'%':phase==='paused'?'本机模型下载已暂停 '+percent+'%':
    phase==='verifying'||phase==='importing'||phase==='ready'?'正在核对本机模型':'本机检索模型尚未下载'
  return <div className="work-progress">
    {(phase==='downloading'||phase==='paused')&&<progress max={100} value={percent} aria-label="本机模型下载进度"/>}
    <span role="status">{text}，完成后可导入资料和写笔记</span>
    {bridge&&phase!=='ready'&&<button type="button" onClick={open}>查看下载</button>}
  </div>
}

export function Workspace({data,b,api,name,run,task,say,recheck}){
  const book=useMemo(()=>prepare(data.view),[data.view])
  const [desk,setDesk]=useState(data.desk)
  const originDocument=book.documents.find(d=>d.id===data.source)||(!book.pages.length?book.documents[0]:null)
  const starting = originDocument?'docs':data.selected || !entries(book,desk,'inbox','','rank').length ? 'all' : 'inbox'
  const selectedDoc=source=>documentPage(book,source)
  const home=originDocument ?
    selectedDoc(originDocument)
    : book.byId.get(data.selected) || entries(book,data.desk,starting,'','rank')[0]
  const [id,setId]=useState(home?.id), [view,setView]=useState(starting)
  const [multi,setMulti]=useState([])
  const [find,setFind]=useState(null)
  const [sourceQuery,setSourceQuery]=useState(data.sourceTerm||'')
  const [sourceBlock,setSourceBlock]=useState(data.sourceBlock??null)
  const [query,setQuery]=useState(''), [sort,setSort]=useState('rank'), [raw,setRaw]=useState(false)
  const [checking,setChecking]=useState(null)
  const [opened,setSource]=useState(originDocument||null),[showOutline,setOutline]=useState(0)
  const libraryName=data.scope==='general'?'通用知识库':'本案知识库'
  const [screen,setScreen]=useState(null),[graph,setGraph]=useState(false),[depth,setDepth]=useState(0)
  const [nav,setNav]=useState(null),[list,setList]=useState(true),[panel,setPanel]=useState(true)
  const appearance=useReading(data.reading)
  const [widths,setWidths]=useState({...defaultWidths,...appearance.widths}),[focused,setFocused]=useState(false)
  useEffect(()=>{setWidths({...defaultWidths,...appearance.widths})},[JSON.stringify(appearance.widths)])
  const [wiki,setWiki]=useState(appearance.model)
  const [draft,setDraft]=useState(data.draft), [dragging,setDragging]=useState(false)
  const [trail,setTrail]=useState({past:[],future:[]})
  const picker=useRef(null),searchRef=useRef(null),article=useRef(null),self=useRef(null)
  const updates=useRef(Promise.resolve()), lastStamp=useRef(0),dragDepth=useRef(0)
  const {width}=Dimensions(self,{width:1310,height:750})
  const versionMode=screen?.type
  const editing=versionMode==='edit'
  // A document kept open across a publication is shown as the new edition has it (an original just supplied).
  const current=doc=>doc&&(book.documents.find(d=>d.id===doc.id)||doc)
  const source=current(opened)
  const detail=editing?current(screen.source):source
  const file=view==='docs'&&!graph?source:null
  const busy=!!task.busy, page=file?null:book.byId.get(id)
  const tags=desk.tags[id]||[]
  const favorite=desk.favorites.includes(id), archived=desk.archived.includes(id)
  const allTags=[...new Set(Object.values(desk.tags).flat())]
  const filtered=useMemo(()=>entries(book,desk,view,query,sort),[book,desk,view,query,sort])
  const empty=!book.documents.length&&!book.pages.length&&!editing&&!draft
  const {collapsed,navMax,navW,canSplit,showPanel,showList,listW,listMax,pane,minPanel,panelW,panelMax}=
    panes({width,nav,list:list&&!empty,panel:panel&&!empty,focused,graph,source:detail&&(editing||!file),widths})
  function toggleList(){
    if(!canSplit&&!showList)setPanel(false)
    setFocused(false);setList(!showList)
  }
  /** @type {React.CSSProperties & {'--reading-size': string}} */
  const theme={'--reading-size':appearance.font+'px'}
  // These screens (including full-text search) can open entirely from the
  // local manifest. Check the same page before disclosing it, even between polls.
  const opening=useRef(0)
  async function modal(type,info){
    const request=++opening.current
    if(!await b.check?.()||request!==opening.current)return
    if(type==='edit'){
      const owner=book.byId.get(info.value.id)
      if(owner)select(owner)
      setGraph(false);setMulti([])
    }
    setScreen({type,...info})
  }
  const close=()=>{opening.current++;setScreen(null)}
  async function checkSearch({target}){
    if(!(target instanceof HTMLInputElement&&target.matches('[type=search],[role=combobox]')))return
    // Keep the input mounted for typing and IME. Only the latest check can
    // disclose matches, including when the palette was open before takeover.
    const request=b.check?.()
    if(!request||target!==searchRef.current&&!['command','search'].includes(versionMode))return
    setChecking({request,list:target===searchRef.current})
    await request
    setChecking(current=>current?.request===request?null:current)
  }
  const fail=e=>say(e.message||'操作失败，原版本保留。','error')
  const apiCall=(path,data)=>run(path,data).catch(fail)
  function organize(action, options={}){
    const op=updates.current.then(()=>api('organize',{action,id,...options})).then(result=>{setDesk(result);return result})
    updates.current=op.catch(()=>{})
    return op
  }
  function toggleStar(){
    if(page)organize('favorites',{on:!favorite}).then(()=>say(favorite?'已取消收藏。':'已添加到收藏。')).catch(fail)
  }
  function batch(action,on,ids=multi){
    if(!ids.length)return
    organize(action,{ids,on}).then(next=>{
      setMulti([])
      const available=entries(book,next,view,query,sort)
      if(!available.includes(page)&&view!=='docs'&&!graph){
        setId(available[0]?.id)
        setSource(null)
      }
      const description=action==='favorites'?'已收藏':action==='archived'?(on?'已归档':'已移出归档'):(on?'已整理':'已放回收件箱')
      say(description+' '+ids.length+' 个条目。')
    }).catch(fail)
  }
  function archive(){
    if(!page)return
    organize('archived',{on:!archived}).then(next=>{
      const go=archived?'all':view
      const first=entries(book,next,go,query,sort)[0]
      setId(archived||view==='docs'?id:first?.id)
      setView(go)
      setGraph(false)
      setSource(null)
      say(archived?'已移出归档。':'已归档，资料仍可查证和导出。')
    }).catch(fail)
  }
  const spot=file?'doc:'+file.id:id
  function remember(next){
    if(spot&&spot!==next)setTrail(t=>({past:[...t.past.slice(-49),spot],future:[]}))
  }
  function select(p,{map=false,trace=true,inside=false}={}){
    if(!p)return
    if(trace)remember(p.id)
    setGraph(map)
    setRaw(false)
    setSource(null)
    if(!inside&&!filtered.includes(p)){
      setView(desk.archived.includes(p.id)?'archived':'all')
      setQuery('')
    }
    setId(p.id)
    if(p.id!==id||!desk.recent.includes(p.id))organize('recent',{id:p.id,on:true}).catch(fail)
    if(map){setPanel(true);setFocused(false)}
  }
  function travel(back){
    const chain=back?trail.past:trail.future
    if(!chain.length)return
    const current=spot?[spot]:[]
    setTrail(back?{past:chain.slice(0,-1),future:[...trail.future,...current]}:
      {future:chain.slice(0,-1),past:[...trail.past,...current]})
    const destination=chain.at(-1)
    if(destination.startsWith('doc:')){
      setQuery('');openFile(book.documents.find(d=>d.id===destination.slice(4)),false)
    }else select(book.byId.get(destination),{trace:false})
  }
  function open(doc,term=''){
    setSourceBlock(null);setSourceQuery(term)
    if(editing)setScreen(current=>({...current,source:doc}))
    else setSource(doc)
    setPanel(true)
    setFocused(false)
  }
  function openFile(doc,trace=true,term=''){
    setSourceBlock(null);setSourceQuery(term)
    if(trace)remember('doc:'+doc.id)
    setId(selectedDoc(doc)?.id)
    setSource(doc);setView('docs')
    setMulti([]);setGraph(false);setRaw(false);setFocused(false)
  }
  function openGraph(d=0){
    if(!book.graph.nodes.length)return say(book.documents.length?(data.batch?'在原始文档中选择「提炼 Wiki」后可查看关联。':'提炼 Wiki 后可查看关联。'):'添加文档或笔记后可查看关联。','info')
    setFocused(false)
    setGraph(true)
    setDepth(d)
    setRaw(false)
    setSource(null)
    if(file || !book.graph.nodes.includes(page)){
      const dest=file&&selectedDoc(file)||book.graph.nodes[0]
      if(dest)setId(dest.id)
      setView('all');setQuery('')
    }
  }
  function navigate(next,term=''){
    setFocused(false);setList(true);setGraph(false);setQuery(term);setView(next);setRaw(false)
    const items=entries(book,desk,next,term,sort)
    if(next==='docs'){
      if(items.length){openFile(items[0]);if(!canSplit)setPanel(false)}
      else{open(null);setId(null)}
      return
    }
    if(!canSplit)setPanel(false)
    setSource(null)
    if(items.length)select(items.includes(page)?page:items[0],{inside:true})
    else setId(null)
  }
  const byFile=doc=>navigate('doc:'+doc.id)
  const saveSearch=(on,q=query.trim())=>organize('saved',{query:q,on}).then(()=>say(on?'已保存全库搜索词。':'已移除搜索词。')).catch(fail)
  const choose=p=>select(p)
  const history=()=>modal('timeline')
  const versions=()=>modal('versions')
  const enlarge=doc=>modal('source',{doc})
  const editTags=()=>modal('tags')
  // The engine indexes everything with the local embedding model; until it is downloaded nothing can be added.
  function modelMissing(){
    if(data.embedding!==false)return false
    const download=/** @type {HTMLElement|null} */(document.querySelector('funds-desktop-models .funds-model-button'))
    say('本机检索模型尚未下载完成，下载完成后才能导入资料和写笔记。','info',download?
      {actions:[{id:'models',label:'去下载模型',run:()=>download.click()}]}:{detail:'请在桌面版左下角的模型下载中完成下载。'})
    return true
  }
  function edit(value=noteSeed(),comparison=source){
    if(busy)return say('请等待本次任务完成。','info')
    if(modelMissing())return
    if(draft&&value!==draft){modal('resume',{value});return}
    if(!value.id&&value!==draft&&Array.from(value.content).length>24000)
      return say('这段原文超过单篇笔记的容量。请选取较短的文字，再记入笔记。','warning')
    const seeded=!book.byId.has(value.id)&&value!==draft&&!!(value.title||value.content)
    modal('edit',{value,seeded,source:seeded?comparison:null})
  }
  function writeNote(text='',check=null){
    if(!page)return edit()
    if(page.manual && !text){
      edit({...page,content:readable(page.content,book),check})
      return
    }
    edit(noteSeed(page,text,'',book))
  }
  function editWiki(){
    if(!page?.editable)return
    edit({wiki:true,id:page.id,version:page.version,title:page.title,aliases:[],content:readable(page.body??page.content,book)})
  }
  async function writeDraft(value){
    const stamp=++b.stamp
    lastStamp.current=stamp
    await api('draft',{draft:value,request:b.request,stamp})
    if(stamp===lastStamp.current){b.saved();setDraft(value)}
  }
  function attachQuote(block){
    edit(quotedNote(book,source,block),source)
  }
  async function findHere(){
    if(empty)return modal('search')
    if(!await b.check?.())return
    if(graph||file){
      const box=self.current?.querySelector(graph?'.map-search input':'.paper .original input[type="search"]')
      if(box){box.focus();box.select();return}
    }
    if(!page||graph)return focusSearch()
    setFind({page,term:selectionInside(article.current?.querySelector('article')).slice(0,150)||query.trim()})
  }
  function focusSearch(){
    setFocused(false)
    if(graph)setGraph(false)
    if(!canSplit)setPanel(false)
    setList(true)
    requestAnimationFrame(()=>{searchRef.current?.focus();searchRef.current?.select()})
  }
  function jump(index){
    setRaw(false);setGraph(false)
    requestAnimationFrame(()=>{
      const node=article.current?.querySelector('[data-heading="'+index+'"]')
      node?.focus({preventScroll:true})
      node?.scrollIntoView({block:'start'})
    })
  }
  function add(){
    if(modelMissing())return
    if(draft)return say('请先保存或放弃当前笔记草稿。','info')
    if(!busy)picker.current?.click()
  }
  function stage(files){
    if(!files.length||modelMissing())return
    if(busy||draft)return say('请先处理笔记草稿或等待当前任务完成。','info')
    if(files.length>12)return say('每批最多选择 12 份资料，请分批添加。','warning')
    setWiki(appearance.model)
    modal('upload',{files})
  }
  function cancel(){
    if(task.run)apiCall('cancel',{run:task.run})
  }
  const writeLabel=page?.editable?'编辑提炼页':page?.manual?'编辑笔记':'新建关联笔记'
  const pageCommands=page?[
      ...page.editable?[{name:writeLabel,icon:PencilLine,action:editWiki}]:[],
      {name:page.manual?'编辑笔记':'新建关联笔记',icon:PencilSimple,action:()=>writeNote()},
      {name:favorite?'取消收藏':'收藏当前条目',icon:Star,action:toggleStar,shortcut:'Ctrl D'},
      {name:desk.organized.includes(id)?'放回收件箱':'标记为已整理',icon:CheckCircle,action:()=>batch('organized',!desk.organized.includes(id),[id]),shortcut:'Ctrl E'},
      {name:archived?'移出归档':'归档此页',icon:Archive,action:archive},
      {name:'页面历史',icon:VersionHistoryIcon,action:versions,separator:true},
      {name:'管理标签',icon:Tag,action:editTags},
      {name:'在本页查找',icon:MagnifyingGlass,action:findHere,shortcut:'Ctrl F'},
      {name:raw?'返回阅读':'查看 Markdown 源码',icon:Code,action:()=>{setGraph(false);setRaw(!raw)},shortcut:'Ctrl \u005c'},
      {name:'导出知识库',icon:DownloadSimple,action:()=>modal('export'),separator:true},
  ]:[]
  const commands=[
    {name:draft?'继续草稿':'新建笔记',icon:NotePencil,action:()=>edit(draft||noteSeed()),shortcut:'Ctrl N'},
    {name:'添加文档',icon:FileArrowUp,action:add,shortcut:'Ctrl O'},
    {name:'查看原始文档',icon:OriginalDocsIcon,action:()=>navigate('docs')},
    {name:'查看知识图谱',icon:KnowledgeGraphIcon,action:()=>openGraph(0)},
    {name:'整库历史与恢复',icon:VersionHistoryIcon,action:history},
    {name:'知识库设置 · 阅读与布局',icon:SlidersHorizontal,action:openReading},
    {name:'搜索整个知识库',icon:MagnifyingGlass,action:()=>modal('search'),shortcut:'Ctrl Shift F'},
    {name:data.scope==='general'?'切换到本案知识库':'切换到通用知识库',icon:LibraryVaultIcon,action:()=>{
      if(busy||draft)return say('请先完成当前任务或保存草稿。','info')
      b.switchLibrary()
    }},
    ...pageCommands
  ]
  useEffect(()=>{
    function keys(e){
      if(self.current?.parentElement?.hidden||composing(e)||e.defaultPrevented||document.querySelector('dialog:modal')
        ||self.current?.getRootNode().querySelector('.library-menu:popover-open'))return
      if(e.key==='Escape'&&graph&&self.current?.querySelector('.map-search input')?.value)return
      const mod=e.ctrlKey||e.metaKey
      if(editing&&mod&&e.key.toLowerCase()==='s'){
        e.preventDefault();e.stopPropagation();b.submit?.();return
      }
      if(screen)return
      const key=e.key.toLowerCase()
      const actions={
        k:()=>modal('command'), p:()=>modal('command'), f:()=>e.shiftKey?modal('search'):findHere(),d:toggleStar,
        e:()=>{if(page&&!graph)batch('organized',!desk.organized.includes(id),[id])},
        n:()=>edit(draft||noteSeed()),o:add,
        1:()=>setNav(collapsed),2:toggleList,3:()=>{setPanel(!panel);setFocused(false)},
        '\\':()=>{if(page){setGraph(false);setRaw(!raw)}},
        t:()=>{if(page){setGraph(false);open(null);setOutline(t=>t+1)}}
      }
      let fn=mod&&(key!=='t'||e.shiftKey)?actions[key]:null
      if(e.altKey && ['arrowleft','arrowright'].includes(key))fn=()=>travel(key==='arrowleft')
      if(key==='escape'&&find&&find.page===page&&!graph){fn=()=>{setFind(null);article.current?.focus({preventScroll:true})}}
      else if(key==='escape' && (graph||focused))fn=()=>{setGraph(false);setFocused(false)}
      if(fn){e.preventDefault();e.stopPropagation();fn()}
    }
    window.addEventListener('keydown',keys,true)
    return ()=>window.removeEventListener('keydown',keys,true)
  })
  // Leaving the paper must not unmount it until the local draft is durable.
  const afterEdit=fn=>!editing?fn:async(...args)=>{if(await b.leave?.())fn(...args)}
  const controller={book,desk,view,query,busy:busy||editing,select:afterEdit(select),modal:afterEdit(modal)}
  useEffect(()=>{
    setFind(previous=>previous?.page===page&&!graph&&!editing?previous:null)
  },[page,graph,editing])
  const stop=()=>modal('stop',{run:task.run})
  const title=page?.label
  const viewTools=<><IconButton icon={focused?ArrowsIn:ArrowsOut} label={focused?'退出专注阅读':'专注阅读'} active={focused}
    onClick={()=>setFocused(!focused)}/>
    {!empty&&!focused&&!showPanel&&<IconButton icon={PanePropsExpandIcon} aria-expanded={false} label="展开属性栏　Ctrl 3"
      onClick={()=>setPanel(true)}/>}</>
  const resize=(name,value)=>setWidths(current=>({...current,[name]:value}))
  const commitWidth=(key,value)=>{
    const sizes=Object.fromEntries(Object.entries({...widths,[key]:value}).filter(([k,v])=>v!==defaultWidths[k]))
    changeReading({widths:sizes}).catch(fail)
  }
  return <div className={'workspace theme-host'+(appearance.wide?' wide':'')+(graph?' mapping':'')} ref={self}
    style={theme}
    aria-busy={!!checking} onInput={checkSearch}
    onDragEnter={e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault();dragDepth.current++;setDragging(!screen)}}}
    onDragOver={e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault();e.dataTransfer.dropEffect=screen?'none':'copy'}}}
    onDragLeave={()=>{if(--dragDepth.current<=0){dragDepth.current=0;setDragging(false)}}}
    onDrop={e=>{if(e.dataTransfer.types.includes('Files')){
      e.preventDefault();setDragging(false);dragDepth.current=0;if(!screen)stage([...e.dataTransfer.files])
    }}}>
    <input ref={picker} type="file" multiple hidden accept=".pdf,.txt,.md,.docx,.xlsx,.pptx,.csv,.jpg,.jpeg,.png"
      onChange={e=>{stage([...e.target.files]);e.target.value=''}}/>
    {!focused&&<div className="pane" style={{width:navW}}>
      <Directory {...controller} original={afterEdit(openFile)} name={name} scope={data.scope} switchLibrary={b.switchLibrary} version={'v'+data.seq} tags={allTags} navigate={afterEdit(navigate)} collapsed={collapsed} toggle={()=>setNav(collapsed)}
        toggleGraph={afterEdit(openGraph)} create={editing?null:()=>edit(draft||noteSeed())} search={afterEdit(q=>navigate('all',q))}
        remove={q=>saveSearch(false,q)} draft={editing?null:draft} add={add} graph={graph}/>
      {!collapsed&&<Splitter label="导航宽度" min={170} max={navMax} value={navW}
        reset={defaultWidths.nav} change={v=>resize('nav',v)} commit={v=>commitWidth('nav',v)}/>}
    </div>}
    {showList&&<div className="pane" style={{width:listW}}>
      <ListPane {...controller} sort={sort} setSort={setSort} selected={editing&&!screen.value.id?null:page} source={source} change={afterEdit(navigate)}
        setQuery={setQuery} original={afterEdit(doc=>openFile(doc,true,query.trim()))} filtered={checking?.list?[]:filtered} compact={appearance.compact} searchRef={searchRef}
        saveQuery={saveSearch} byFile={afterEdit(byFile)} add={add} create={editing?null:()=>edit(draft||noteSeed())}
        multi={multi} setMulti={setMulti} batch={editing?null:batch} toggleCompact={()=>changeReading({compact:!appearance.compact}).catch(fail)}/>
      <Splitter label="列表宽度" min={196} max={listMax} value={listW}
        reset={defaultWidths.list} change={v=>resize('list',v)} commit={v=>commitWidth('list',v)}/>
    </div>}
    <section className="paper" aria-label="知识内容">
      {editing?<Editor book={book} binding={b} seq={data.seq} initial={screen.value} seeded={screen.seeded} write={writeDraft} close={close}
        stop={cancel} save={values=>run('note',values)} busy={busy} follow={afterEdit(choose)} viewTools={viewTools}/>:<>
      {!graph&&!empty&&<div className="pagebar">
        {!focused&&<IconButton label="切换条目列表　Ctrl 2" icon={PaneListIcon} onClick={toggleList}/>}
        {(trail.past.length>0||trail.future.length>0)&&<>
          <IconButton label="后退　Alt ←" icon={ArrowLeft} disabled={!trail.past.length} onClick={()=>travel(true)}/>
          <IconButton label="前进　Alt →" icon={ArrowRight} disabled={!trail.future.length} onClick={()=>travel(false)}/></>}
        <span className="crumb clip" title={file?.name||title}>
          {file?<><DocIcon doc={file} size={16}/><span className="crumb-label">原文</span></>:page&&<Type p={page}/>}
          {(file||page)&&<CaretRight size={11} aria-hidden/>}
          <span className="clip">{file?file.name:page?title:'知识库'}</span>
        </span>
        {page&&<>
          <IconButton icon={Star} active={favorite} className={favorite?'favorite':''} weight={favorite?'fill':'regular'}
            label={favorite?'取消收藏　Ctrl D':'收藏　Ctrl D'} onClick={toggleStar}/>
          <button type="button" data-related="" className="paper-write" aria-label={writeLabel} title={writeLabel} disabled={busy} onClick={page.editable?editWiki:()=>writeNote()}>
            {page.manual||page.editable?<PencilLine size={16} aria-hidden/>:<NotePencil size={17} aria-hidden/>}
            <span>{page.manual||page.editable?'编辑':'关联笔记'}</span></button>
          {raw&&<IconButton icon={KnowledgeBookIcon} label="返回阅读" active onClick={()=>setRaw(false)}/>}
          <PageMenu heading={title} commands={[
            ...pageCommands.map(c=>({label:c.name,icon:c.icon,key:c.shortcut,run:c.action,separator:c.separator})),
            {label:'全部操作',icon:Command,key:'Ctrl K',run:()=>modal('command'),separator:true}
          ]}/>
        </>}
        {file?.index_only&&data.batch&&<button type="button" className="paper-write" aria-label="提炼 Wiki" disabled={busy||!!draft}
          onClick={()=>{setWiki(appearance.model);modal('compile',{file})}}><Sparkle size={16} aria-hidden/><span>提炼 Wiki</span></button>}
        <span className="bar-line"/>{viewTools}
      </div>}
      {empty?<Welcome general={data.scope==='general'} add={add} write={()=>edit(noteSeed())} busy={busy}
        restorable={data.restorable} history={history}/>:
      graph ? <GraphView book={book} page={page} depth={depth} setDepth={setDepth} open={choose} showLink={!showPanel}
        tools={viewTools} inspect={p=>select(p,{map:true})}/> :
      file?<div className="reader scroll" key={file.id}><article>
        <Original doc={file} api={api} main inspect={attachQuote} initialSearch={sourceQuery} blockIndex={sourceBlock}/>
      </article></div>:
      page?<Reader page={page} raw={raw} book={book} article={article} query={query} choose={choose} open={open}
        setModal={setScreen} edit={writeNote} showSources={!showPanel} find={find?.page===page?find:null} closeFind={()=>setFind(null)}/>:
        <Empty title={book.pages.length?'选择其他条目':book.documents.length?'还没有 Wiki 条目':'从第一份资料开始'} icon={KnowledgeBookIcon}>
          {!book.pages.length&&book.documents.length?<><p>已建立原文索引，可直接搜索或选择文档提炼。</p>
            <button type="button" className="outline" onClick={()=>navigate('docs')}>查看原始文档</button></>:
            !book.pages.length?<><p>{data.scope==='general'?'这里保存通用制度、工作方法和模板。':'这里保存本案原件、提炼条目和笔记。'}<br/>
            {data.scope==='general'?'案件资料不会自动进入这里。':'可先搜索原文，也可以自动提炼成相互链接的知识页。'}</p>
            <div className="pair"><button type="button" onClick={add} disabled={busy} className="primary"><FileArrowUp size={16} aria-hidden/>添加文档</button>
              <button type="button" disabled={busy} onClick={()=>edit(draft||noteSeed())} className="outline"><NotePencil size={16} aria-hidden/>写笔记</button></div>
            <small>PDF、Word、Excel、Markdown、TXT、CSV、PNG 与 JPEG</small>
            <small>单份 12 MiB 以内，每批最多 12 份。扫描件可在本机识别。</small></>:
            <button type="button" className="outline" onClick={()=>navigate('all')}>查看全部条目</button>}
        </Empty>}
      </>}
    </section>
    {showPanel&&<div className="pane" style={{width:panelW}}>
      <Splitter label="详情宽度" min={minPanel} max={panelMax} value={panelW} reverse
        change={v=>resize(pane,v)} commit={v=>commitWidth(pane,v)} reset={defaultWidths[pane]}/>
      <Inspector writing={editing?draft||screen.value:null} mode={!editing&&file?'file':detail?'source':'props'} close={()=>setPanel(false)} book={book} page={page} select={afterEdit(choose)}
        graph={graph} showGraph={afterEdit(()=>openGraph(1))} showOutline={showOutline} jump={afterEdit(jump)} source={detail} open={open}
        enlarge={afterEdit(enlarge)} api={api} sourceQuery={sourceQuery} byFile={afterEdit(byFile)} quote={editing?null:attachQuote} tags={tags}
        tag={afterEdit(editTags)} versions={afterEdit(versions)} history={afterEdit(history)}
        properties={desk.properties[id]||{}} custom={afterEdit(()=>modal('properties'))}
        makeLink={editing?null:()=>edit(noteSeed(page,'','',book))}
        organized={desk.organized.includes(id)} onOrganize={afterEdit(()=>batch('organized',!desk.organized.includes(id),[id]))}/>
    </div>}
    {busy&&!(editing&&task.action==='note')&&<Progress task={task} stop={stop}/>}
    {!busy&&data.embedding===false&&<ModelPending recheck={recheck}/>}
    {dragging&&<div className="drop"><FileArrowUp size={48} weight="duotone" aria-hidden/><b>松开以添加到当前知识库</b><span>确认模型后开始提炼</span></div>}
    {(versionMode==='command'||versionMode==='search')&&<Palette key={versionMode} searchOnly={versionMode==='search'}
      commands={checking?[]:commands} book={checking?{pages:[],documents:[]}:book} desk={desk} close={close}
      choose={(p,term)=>{select(p);if(term&&(p.label+' '+p.summary).toLocaleLowerCase().includes(term.toLocaleLowerCase()))setFind({page:p,term})}}
      original={(doc,term)=>{setQuery('');openFile(doc,true,term)}}/>}
    {versionMode==='timeline'&&<Timeline data={data} run={run} close={close} busy={busy} draft={draft} api={api}/>}

    {versionMode==='compile'&&<Modal title="从原文提炼 Wiki" icon={Sparkle} close={close}
      actions={<><button type="button" className="outline" data-initial onClick={close}>取消</button>
        <button type="button" className="primary" disabled={busy||!!draft} onClick={async()=>{
          try{await run('compile',{id:screen.file.id,model:wiki});close()}catch(e){fail(e)}
        }}>开始提炼</button></>}>
      <p><b>{screen.file.name}</b></p>
      <p className="subtle">保留现有原文和索引，待生成内容重开核对后再更新。处理期间可继续阅读。</p>
      {data.choice&&<div className="pair model-choice"><b>本机模型</b><Model model={wiki} change={setWiki} label="提炼文档的本机模型"/></div>}
      {data.redo&&<p className="caution">确认后将从当前版本继续。</p>}
    </Modal>}
    {versionMode==='upload'&&<Transfer api={api} libraryName={libraryName} files={screen.files} choice={data.choice} batch={data.batch} model={wiki} setModel={setWiki} close={close} submit={run} redo={data.redo}/>}
    {versionMode==='source'&&<Modal title="原文回查" icon={SourceTraceIcon} close={close} wide="original-modal">
      <Original doc={current(screen.doc)} api={api} page={page} full/></Modal>}
    {versionMode==='export'&&<Export data={data} api={api} close={close}/>}
    {versionMode==='properties'&&<Properties current={desk.properties[id]||{}} close={close} save={values=>organize('properties',{values})}/>}
    {versionMode==='tags'&&<Tags tags={tags} all={allTags} close={close} save={value=>organize('tags',{tags:value})}/>}
    {versionMode==='resume'&&<Modal title="有一份未完成的草稿" close={close} icon={NotePencil}
      actions={<><button type="button" className="outline" onClick={close}>返回</button>
        <button type="button" className="primary" onClick={()=>edit(draft)}>继续这份草稿</button></>}>
      <p>{draft?.title||'未命名笔记'}</p><p className="subtle">保存或放弃草稿后，可再写一份新笔记。</p></Modal>}
    {versionMode==='versions'&&<Revisions page={page} book={book} api={api} run={run} close={close} busy={busy}
      draft={draft} copy={entry=>edit(noteSeed(page,readable(entry.content,book),'历史摘录 · 第 '+entry.version+' 版',book))}/>}
    {versionMode==='draft'&&screen.page===page&&<DraftComparison page={page} book={book} api={api}
      close={close} draft={draft} busy={busy} decide={async()=>{
        await run('review',{id:page.id,resolved:!page.reviewed})
        close()
      }} write={(doc,block)=>edit(quotedNote(book,doc,block,page),doc)}/>}
    {versionMode==='stop'&&<Modal title="停止本次处理？" icon={Stop} close={close}
      actions={<><button type="button" className="outline" onClick={close}>继续处理</button>
        <button type="button" className="danger" disabled={!busy||task.run!==screen.run} onClick={()=>{close();cancel()}}>确认停止</button></>}>
      <p>尚未发布的版本不会写入本库，当前原文、笔记和历史不变。</p></Modal>}
  </div>
}
