import React,{useEffect,useMemo,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {ArrowLeft, ArrowRight, ArrowsOut, ArrowsIn, CaretDown, Code,
  MagnifyingGlass, SlidersHorizontal, Star} from '@phosphor-icons/react'
import {
  AllItemsIcon, KnowledgeBookIcon, KnowledgeGraphIcon, LibraryVaultIcon,
  OriginalDocsIcon, PaneListIcon, PanePropsExpandIcon, SourceTraceIcon, VersionHistoryIcon
} from './icons.jsx'
import {prepare,Dimensions, Type, Empty, IconButton, Modal, Splitter, panes, defaultWidths, documentPage, DocIcon, composing} from './atoms.jsx'
import {Directory,ListPane,entries} from './browse.jsx'
import {Reader,Original} from './reading.jsx'
import {selectionInside} from './find.mjs'
import {GraphView} from './graph.jsx'
import {Inspector} from './inspect.jsx'
import {Palette,Appearance} from './dialogs.jsx'
import './desk.css'
const sample=JSON.parse(document.getElementById('snapshot').textContent)
const views=sample.views
for(const view of views)for(const doc of view.documents){
  doc.locations=sample.sources[doc.id].blocks
  doc.frozen=true
  doc.imagePreview=sample.sources[doc.id].previews?.length>0
}
const names=sample.labels
const interactive=views.length>1
/** @type {Array<[string,string,React.ComponentType<any>]>} */
const sections=[
  ['nav','导航',LibraryVaultIcon],['list','条目',AllItemsIcon],['read','阅读',KnowledgeBookIcon],['graph','图谱',KnowledgeGraphIcon],['props','属性',SlidersHorizontal]
]
const api=async(path,{id,page})=>{
  const item=sample.sources[id]
  if(!item||path!=='source')throw Error('此快照没有这份原件')
  return page?{image:item.previews[page-1]}:{blocks:item.blocks}
}

function App(){
  const [at,goTo]=useState(views.length-1)
  const book=useMemo(()=>prepare(views[at]),[at])
  const [allDesk,setDesk]=useState({organized:[],archived:[],favorites:[],recent:[],saved:[],properties:{}})
  const [lookup,setLookup]=useState(null),[sourceTerm,seek]=useState('')
  const desk=useMemo(()=>({...allDesk,tags:views[at].tags||{},favorites:allDesk.favorites.filter(k=>book.byId.has(k))}),[allDesk,book])
  const [appearance,pref]=useState({scheme:'light',font:15,compact:false})
  const firstDoc=views.at(-1).pages.length?null:views.at(-1).documents[0]
  const [opened,open]=useState(null), [view,navigate]=useState(firstDoc?'docs':'all'), [dialog,modal]=useState(''),[source,read]=useState(firstDoc)
  const [depth,setDepth]=useState(0),[graph,map]=useState(false),[raw,showRaw]=useState(false)
  const [query,search]=useState(''),[sort,order]=useState('rank'), [panel,right]=useState(true),[list,left]=useState(true)
  const [wide,focus]=useState(false),[nav,collapse]=useState(null),[widths,resize]=useState(defaultWidths)
  const [trail,track]=useState({past:[],future:[]}),[enlarged,zoom]=useState(null)
  const [section,activate]=useState('read')
  const searchRef=useRef(null),article=useRef(null),root=useRef(null)
  const {width}=Dimensions(root,{width:1344,height:760})
  const small=width<735
  const showing=key=>small&&section===key
  const filtered=useMemo(()=>entries(book,desk,view,query,sort),[book,desk,view,query,sort])
  const file=view==='docs'&&!graph?source:null
  const page=file?null:book.byId.get(opened)||(view==='docs'?null:filtered[0])
  const favorites=desk.favorites.includes(page?.id)
  const {collapsed,navMax,navW,canSplit,showPanel,showList,listW,listMax,pane,minPanel,panelW,panelMax}=
    panes({width,nav,list,panel,focused:wide||small,graph,source:source&&!file,widths})
  const change=(key,value)=>resize(v=>({...v,[key]:value}))
  const previousSection=graph?'graph':'read'
  const toggleNav=()=>small?activate(showing('nav')?previousSection:'nav'):collapse(collapsed)
  const toggleRight=()=>small?activate(showing('props')?previousSection:'props'):right(!panel)
  const toggleList=()=>{
    if(small){activate(showing('list')?previousSection:'list');return}
    map(false);focus(false);left(!showList)
    if(!canSplit&&!showList)right(false)
  }
  const spot=file?'doc:'+file.id:page?.id
  const remember=next=>{if(spot&&next!==spot)track(a=>({past:[...a.past.slice(-30),spot],future:[]}))}
  const choose=(p,push=true,stay=false)=>{
    if(!p)return
    setLookup(null)
    if(push)remember(p.id)
    if(!filtered.includes(p)){search('');navigate('all')}
    open(p.id);read(null);map(stay);showRaw(false);activate(stay?'graph':'read')
    setDesk(d=>({...d,recent:[p.id,...d.recent.filter(k=>k!==p.id)]}))
  }
  const origin=d=>{focus(false);read(d);right(true);activate('props')}
  const openFile=(d,push=true,term='')=>{
    setLookup(null);seek(term)
    if(push)remember('doc:'+d.id)
    read(d);open(null);map(false);focus(false);navigate('docs');showRaw(false);activate('read')
  }
  const filter=(v,q='')=>{
    setLookup(null);navigate(v);search(q);open(null);read(null);showRaw(false);focus(false);map(false);left(true)
    if(!canSplit)right(false)
    if(v==='docs'&&book.documents.length)openFile(book.documents[0])
    activate('list')
  }
  const showGraph=d=>{
    if(file||!book.graph.nodes.includes(page)){
      const dest=file&&documentPage(book,file)||book.graph.nodes[0]
      open(dest?.id);navigate('all');search('')
    }
    setDepth(d);map(true);focus(false);read(null);activate('graph')
  }
  const showHistory=()=>modal('timeline')
  const close=()=>modal('')
  function moveHistory(from){
    const dest=trail[from].at(-1)
    if(!dest)return
    if(dest.startsWith('doc:')){search('');openFile(book.documents.find(d=>d.id===dest.slice(4)),false)}
    else choose(book.byId.get(dest),false)
    const other=from==='past'?'future':'past'
    track(t=>({...t,[from]:t[from].slice(0,-1),[other]:spot?[...t[other],spot]:t[other]}))
  }
  function switchView(i){
    // Carry identity across publications, not an arbitrary title match. In particular,
    // do not retain a pointer into another snapshot or bleed the last query across it.
    const next=views[i]
    const same=next.pages.find(p=>p.id===page?.id)
    const doc=next.documents.find(d=>d.id===file?.id)||(!next.pages.length?next.documents[0]:null)
    goTo(i);track({past:[],future:[]})
    setLookup(null);search('');seek('');showRaw(false);map(false)
    open(same?.id);read(doc);navigate(doc?'docs':'all');activate('read')
    close()
  }
  function openSection(key){
    if(key==='graph')return showGraph(0)
    if(key==='read')map(false)
    activate(key)
  }
  const star=()=>{if(page)setDesk(o=>({...o,favorites:favorites?o.favorites.filter(id=>id!==page.id):[page.id,...o.favorites]}))}
  const find=()=>{map(false);left(true);focus(false);activate('list');if(!canSplit)right(false)
    requestAnimationFrame(()=>searchRef.current?.focus())}
  function findHere(){
    if(small&&section!=='read'&&section!=='graph')return modal('search')
    if(graph||file){
      const field=root.current.querySelector(graph?'.map-search input':'.paper .original input[type=search]')
      field?.focus();field?.select();return
    }
    if(!page)return find()
    setLookup({page,term:selectionInside(article.current?.querySelector('article')).slice(0,150)||query.trim()})
  }
  const commands=[
    {name:interactive?'查看提炼批次':'查看导出信息',action:showHistory,icon:VersionHistoryIcon},
    {name:'查看原始文档',action:()=>filter('docs'),icon:OriginalDocsIcon},
    ...(book.graph.nodes.length?[{name:'展开知识图谱',action:()=>showGraph(0),icon:KnowledgeGraphIcon}]:[]),
    {name:'在本页查找',action:findHere,icon:MagnifyingGlass,shortcut:'Ctrl F'},
    {name:'全库搜索',action:()=>modal('search'),icon:MagnifyingGlass,shortcut:'Ctrl Shift F'},
    {name:'阅读与布局',action:()=>modal('appearance'),icon:SlidersHorizontal},
  ]
  useEffect(()=>{
    const fn=e=>{
      if(composing(e)||dialog||enlarged||root.current?.getRootNode().querySelector(':popover-open'))return
      if(e.key==='Escape'&&!lookup&&!(graph&&root.current.querySelector('.map-search input')?.value)){map(false);focus(false);activate('read')}
      if(e.altKey&&['ArrowLeft','ArrowRight'].includes(e.key)){
        e.preventDefault();moveHistory(e.key==='ArrowLeft'?'past':'future');return
      }
      if(!e.ctrlKey&&!e.metaKey)return
      const act={f:e.shiftKey?()=>modal('search'):findHere,k:()=>modal('command'),d:star,1:toggleNav,2:toggleList,3:toggleRight}[e.key.toLowerCase()]
      if(act){e.preventDefault();act()}
    }
    window.addEventListener('keydown',fn)
    return ()=>window.removeEventListener('keydown',fn)
  })
  const reset=()=>resize(defaultWidths)
  const byFile=d=>filter('doc:'+d.id)
  const jump=n=>{map(false);showRaw(false);activate('read');requestAnimationFrame(()=>article.current?.querySelector('[data-heading="'+n+'"]')?.scrollIntoView())}
  const tools=small?null:<><IconButton label={wide?'退出专注阅读':'专注阅读'} icon={wide?ArrowsIn:ArrowsOut} onClick={()=>focus(!wide)}/>
    {!wide&&!showPanel&&<IconButton label="显示属性" icon={PanePropsExpandIcon} aria-expanded={false} onClick={()=>right(true)}/>}</>
  /** @type {React.CSSProperties & {'--reading-size':string}} */
  const style={'--reading-size':appearance.font+'px'}
  const version=interactive?(at+1)+' / '+views.length:names[at]
  const canView=section==='read'||section==='graph'
  return <div ref={root} className={'workspace offline theme-'+appearance.scheme+(graph?' mapping':'')+(small?' stacked':'')} style={style}>
    {(small?showing('nav'):!wide)&&<div className="pane" style={{width:small?'100%':navW}}>
      <Directory book={book} name="循迹 · 离线只读" original={openFile} version={version} desk={desk} view={view} graph={graph} navigate={filter} toggleGraph={showGraph} select={choose}
        tags={[...new Set(Object.entries(desk.tags).filter(([id])=>book.byId.has(id)).flatMap(([,tags])=>tags))]} modal={modal} collapsed={collapsed&&!small} toggle={toggleNav} search={q=>filter('all',q)} />
      {!small&&!collapsed&&<Splitter label="导航宽度" min={170} value={navW} max={navMax} reset={defaultWidths.nav} change={v=>change('nav',v)}/>}
    </div>}
    {(small?showing('list'):showList)&&<div className="pane" style={{width:small?'100%':listW}}>
      <ListPane book={book} desk={desk} view={view} query={query} setQuery={search} sort={sort} setSort={order} select={choose}
        original={d=>openFile(d,true,query)} selected={page} source={source} change={filter} filtered={filtered} compact={appearance.compact}
        toggleCompact={()=>pref({...appearance,compact:!appearance.compact})} searchRef={searchRef} byFile={byFile} multi={[]} setMulti={()=>{}}/>
      {!small&&<Splitter label="列表宽度" min={196} value={listW} max={listMax} reset={defaultWidths.list} change={v=>change('list',v)}/>}
    </div>}
    {(!small||canView)&&<section className="paper">
      {!graph&&<div className="pagebar">
        {small?<IconButton label="全库搜索" icon={MagnifyingGlass} onClick={()=>modal('search')}/>:!wide&&<IconButton label="切换列表" icon={PaneListIcon} onClick={toggleList}/>}
        {!!trail.past.length&&<IconButton label="返回上一页　Alt ←" icon={ArrowLeft} onClick={()=>moveHistory('past')}/>}
        {!!trail.future.length&&<IconButton label="前进　Alt →" icon={ArrowRight} onClick={()=>moveHistory('future')}/>}
        <span className="crumb clip">
          {file?<DocIcon doc={file} size={16}/>:page&&<Type p={page}/>}
          <span className="clip">{file?file.name:page?.label??'本地阅览'}</span>
        </span>
        <button type="button" className="snapshot-hint" onClick={showHistory} aria-haspopup="dialog"
          aria-label={(interactive?'切换快照，当前':'查看导出信息，当前')+names[at]}
          title={names[at]+' · 只读，点击查看'+(interactive?'其他版本':'导出信息')}>
          <VersionHistoryIcon size={15} aria-hidden/><span>只读</span>{version}<CaretDown size={11} aria-hidden/>
        </button>
        {page&&<><IconButton label={favorites?'取消本次收藏':'收藏至本次阅览'} icon={Star}
          weight={favorites?'fill':'regular'} className={favorites?'favorite':''} onClick={star}/>
          <IconButton label="Markdown 源文" icon={Code} active={raw} onClick={()=>showRaw(!raw)}/></>}
        {!small&&<span className="bar-line"/>}{tools}
      </div>}
      {graph?<GraphView book={book} page={page} depth={depth} setDepth={setDepth} inspect={p=>choose(p,true,true)}
          open={choose} tools={tools} showLink={!showPanel}/>:
        file?<div className="reader scroll" key={file.id}><article>
          <Original doc={file} api={api} main initialSearch={sourceTerm||query}/>
        </article></div>:
        page?<Reader key={at} page={page} article={article} book={book} choose={choose} open={origin} query={query}
          find={lookup?.page===page?lookup:null} closeFind={()=>setLookup(null)} raw={raw} showSources={!showPanel}/>:<Empty title="暂无匹配内容"><button onClick={()=>filter('all')}>查看全部条目</button></Empty>}
    </section>}
    {(small?showing('props'):showPanel)&&<div className="pane" style={{width:small?'100%':panelW}}>
      {!small&&<Splitter label="属性栏宽度" value={panelW} min={minPanel} max={panelMax} reset={defaultWidths[pane]} change={v=>change(pane,v)} reverse/>}
      <Inspector book={book} mode={file?'file':source?'source':'props'} source={source} page={page} close={toggleRight} select={choose}
        graph={graph} showGraph={()=>showGraph(1)} jump={jump} open={origin} enlarge={zoom} api={api} byFile={byFile}
        tags={desk.tags[page?.id]||[]} history={showHistory} properties={{}} />
    </div>}
    {small&&<nav className="reader-tabs" aria-label="阅读区域">
      {sections.filter(([key])=>key!=='graph'||book.graph.nodes.length).map(([key,label,Icon])=><button key={key} type="button" aria-current={section===key?'page':undefined}
        onClick={()=>openSection(key)}><Icon size={19} aria-hidden weight={section===key?'fill':'regular'}/>{label}</button>)}
    </nav>}
    {dialog==='timeline'&&<Modal title={interactive?'版本快照':'导出信息'} icon={VersionHistoryIcon} wide="timeline" close={close}>
      <p className="subtle">此文件只读，包含导出时的文档文字和已保存的知识页。离线查看不会写回原库或调用模型。</p>
      <ol>{views.map((view,i)=><li key={i} aria-current={i===at?'step':undefined}><span className="tick">{i+1}</span><div>
        <b>{names[i]}</b><small>{view.documents.length} 份资料 · {view.pages.length} 页 · {view.graph.edges.length} 条关联</small></div>
        {i===at?<span className="current-tag">正在查看</span>:<button type="button" onClick={()=>switchView(i)}>查看此版</button>}</li>)}</ol>
    </Modal>}
    {dialog==='appearance'&&<Appearance current={appearance} save={v=>pref(v)} reset={reset} close={close}/>}
    {['command','search'].includes(dialog)&&<Palette book={book} desk={desk} commands={commands} searchOnly={dialog==='search'}
      close={close} choose={(p,term)=>{choose(p);if(term)setLookup({page:p,term})}}
      original={(d,term)=>{search('');openFile(d,true,term)}}/>}
    {enlarged&&<Modal title="原文回查" icon={SourceTraceIcon} close={()=>zoom(null)} wide="original-modal">
      <Original doc={enlarged} page={page} api={api} full/></Modal>}
  </div>
}
const parent=document.getElementById('reader')
const frame=parent.attachShadow({mode:'open'})
const theme=document.getElementById('theme')
if(!(theme instanceof HTMLTemplateElement))throw Error('缺少阅读器样式')
frame.append(theme.content.cloneNode(true))
const root=document.createElement('div')
root.id='root'
frame.append(root)
createRoot(root).render(<App/>)
