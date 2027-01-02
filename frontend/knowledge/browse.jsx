import React, {useEffect, useRef, useState} from 'react'
import {
  Archive, BookmarkSimple, CaretDown, CaretRight, Check, Clock,
  DownloadSimple, FileArrowUp, Hash, List,
  ListBullets, MagnifyingGlass, NotePencil, PencilSimple, Plus, SlidersHorizontal,
  SortAscending, Star, Tray, X
} from '@phosphor-icons/react'
import {
  AllItemsIcon, docIconFor, KnowledgeGraphIcon, OriginalDocsIcon, PaneSidebarExpandIcon,
  ReviewPendingIcon, VersionHistoryIcon
} from './icons.jsx'
import {
  Type, DocIcon, Mark, Empty, IconButton, composing, kind, kinds, mentions, shortDate, fullDate,
  updateTime, sourceType, plain
} from './atoms.jsx'
import {snippet,passageText} from './find.mjs'
import {LibraryMenu, ScrollPane} from './surfaces.jsx'

export const sections = {
  inbox:['收件箱',Tray], all:['全部条目',AllItemsIcon], docs:['原始文档',OriginalDocsIcon], graph:['知识图谱',KnowledgeGraphIcon],
  review:['待核对',ReviewPendingIcon], personal:['我的笔记',NotePencil], favorites:['收藏',Star],
  recent:['最近打开',Clock], archived:['归档',Archive]
}
export const titleFor=(view,book)=>sections[view]?.[0]||kinds[view]?.[0]||
  (view.startsWith('tag:')?'# '+view.slice(4):book.documents.find(d=>d.id===view.slice(4))?.name||'条目')

export function entries(book,desk,view,query,sort){
  if(view==='docs')return book.documents.filter(d=>mentions(d.name,query)||d.locations.some(b=>mentions(passageText(b,query)+' '+b.where,query)))
  const pages=book.pages.filter(p=>{
    const archived=desk.archived.includes(p.id)
    if(view==='archived'?!archived:archived&&view!=='review')return false
    const match=view==='all'||view==='inbox'&&!desk.organized.includes(p.id)||view==='archived'||view===p.page_type||
      view==='review'&&p.pending||view==='personal'&&p.manual||
      view==='favorites'&&desk.favorites.includes(p.id)||view==='recent'&&desk.recent.includes(p.id)||
      view.startsWith('tag:')&&desk.tags[p.id]?.includes(view.slice(4))||
      view.startsWith('doc:')&&p.refs.some(d=>d.id===view.slice(4))
    return match && mentions([p.label,p.content,p.risk==='scan'?p.summary:'',...(desk.tags[p.id]||[]),...(p.manual?p.aliases||[]:[]),
      ...Object.entries(desk.properties[p.id]||{}).flat(),...p.refs.map(d=>d.name)].join(' '),query)
  })
  const rank=p=> (p.navigation?-100:p.pending?-5:0)+p.degree+p.refs.length*5+
    (p.page_type==='concept'?3:0)+(p.manual?6:0)
  return pages.sort((a,b)=>{
    if(view==='recent')return desk.recent.indexOf(a.id)-desk.recent.indexOf(b.id)
    if(sort==='title')return a.label.localeCompare(b.label,'zh-CN')
    if(sort==='modified')return b.updated_at.localeCompare(a.updated_at)
    if(sort==='links')return b.degree-a.degree
    return rank(b)-rank(a) || b.content.length-a.content.length || a.label.localeCompare(b.label,'zh-CN')
  })
}

export function Directory({book, name, desk, view, graph, original=null, scope=null, switchLibrary=null, navigate, toggleGraph, tags, add=null, create=null, modal,
  collapsed, toggle, version='', busy=false, draft=null, search, remove=null, select}) {
  const [showTypes,setShowTypes]=useState(true), [showFiles,setShowFiles]=useState(true)
  const [showFav,setShowFav]=useState(true),[showViews,setShowViews]=useState(true)
  const favorites=desk.favorites.map(id=>book.byId.get(id)).filter(p=>p&&!desk.archived.includes(p.id))
  const group=(title,open,change,n)=><button type="button" className="group-title" aria-expanded={open} onClick={()=>change(!open)}>
    {open?<CaretDown size={12} aria-hidden/>:<CaretRight size={12} aria-hidden/>}{title}<span className="grow"/><small>{n}</small></button>
  function row(id,label,Icon,count,onClick,classes=''){
    const selected=graph?id==='graph':view===id
    return <button type="button" key={id} className={'navitem '+classes} aria-current={selected?'page':undefined}
      onClick={onClick} title={label} aria-label={collapsed?label:undefined}>
      <Icon weight={selected?'fill':'regular'} size={17} aria-hidden/><span className="clip">{label}</span>
      {!!count&&<small>{count}</small>}</button>
  }
  const documentsOnly=!add&&!book.pages.length
  const visible=id=>documentsOnly?id==='docs':!!add||id==='personal'&&book.pages.some(p=>p.manual)||!['inbox','personal','archived'].includes(id)
  const main=id=>row(id,...sections[id],id==='graph'?null:entries(book,desk,id,'','rank').length,
    ()=>id==='graph'?toggleGraph(0):navigate(id),id)
  if(collapsed)return <nav aria-label="知识库导航" className="directory narrow">
    <IconButton label="展开侧栏" icon={PaneSidebarExpandIcon} onClick={toggle}/>
    {add&&<IconButton label="添加文档" icon={FileArrowUp} onClick={add} disabled={busy}/>}
    {create&&<IconButton label="写笔记" icon={NotePencil} onClick={create} disabled={busy}/>}
    <IconButton label="快速打开" icon={MagnifyingGlass} onClick={()=>modal('command')}/>
    {['inbox','all','graph','archived','docs','review','personal','favorites'].filter(visible).map(main)}
    <span className="grow"/><IconButton label="整库历史" icon={VersionHistoryIcon} onClick={()=>modal('timeline')}/>
    {add&&<IconButton label="导出" icon={DownloadSimple} onClick={()=>modal('export')} disabled={!(book.pages.length||book.documents.length)||busy}/>}
    {!add&&<IconButton label="阅读与布局" icon={SlidersHorizontal} onClick={()=>modal('appearance')}/>}
  </nav>
  return <nav aria-label="知识库导航" className="directory">
    <div className="brand">
      <LibraryMenu name={name} scope={scope} switchLibrary={switchLibrary} toggle={toggle} modal={modal} add={add} locked={busy||!!draft}
        disabled={!(book.pages.length||book.documents.length)||busy} version={version}/><span className="grow"/>
      <IconButton label="搜索整个知识库　Ctrl Shift F" icon={MagnifyingGlass} onClick={()=>modal('search')}/>
      {add&&<IconButton label="导入文档　Ctrl O" icon={FileArrowUp} onClick={add} disabled={busy||!!draft}/>}
    </div>
    <ScrollPane className="nav-scroll">
      {draft&&row('draft','继续上次草稿',PencilSimple,1,create,'draft-entry')}
      {['inbox','all','graph','docs'].filter(visible).map(main)}
      {!documentsOnly&&group('工作区',showViews,setShowViews)}
      {showViews && ['review','personal','recent','archived'].filter(visible).map(main)}
      {favorites.length>0&&group('收藏',showFav,setShowFav,favorites.length)}
      {showFav&&favorites.map(p=>row('p:'+p.id,p.label,kinds[p.page_type]?.[1]||Star,null,()=>select(p),'kind '+p.page_type))}
      {!!book.pages.length&&group('类型',showTypes,setShowTypes)}
      {showTypes && Object.entries(kinds).filter(([key])=>key!=='synthesis'&&book.pages.some(p=>p.page_type===key)).map(([key,[label,Icon]])=>
        row(key,label,Icon,entries(book,desk,key,'','rank').length,()=>navigate(key),'kind '+key))}
      {tags.length>0&&<><div className="group-title">标签</div>{tags.map(tag=>
        row('tag:'+tag,tag,Hash,entries(book,desk,'tag:'+tag,'','rank').length,()=>navigate('tag:'+tag)))}</>}
      {desk.saved.length>0 && <><div className="group-title">已存搜索</div>{desk.saved.map(q=>
        <div key={q} className="saved-search"><button className="navitem" type="button" title={q}
          onClick={()=>search(q)}><BookmarkSimple size={16} aria-hidden/><span className="clip">{q}</span></button>
          <IconButton icon={X} size={13} label={'移除搜索词 '+q} onClick={()=>remove(q)}/></div>)}</>}
      {!!book.documents.length&&group('按来源',showFiles,setShowFiles,book.documents.length)}
      {showFiles&&book.documents.map(d=>row('doc:'+d.id,d.name,docIconFor(sourceType(d)),book.pages.filter(p=>p.refs.includes(d)).length,()=>d.index_only&&original?original(d):navigate('doc:'+d.id),'origin-row'))}
    </ScrollPane>
  </nav>
}

export function ListPane({book,desk,view,query,setQuery,sort,setSort,select,original,selected,source,
  change,filtered,compact,toggleCompact,saveQuery=null,searchRef,add=null,byFile,multi,setMulti,batch=null,create=null}) {
  const current=useRef(null), anchor=useRef(null)
  const [filtering,showSearch]=useState(false)
  useEffect(()=>{setMulti([]);anchor.current=null},[view,query,sort])
  function pick(e,p,i){
    if(!batch){select(p);return}
    if(e.shiftKey){
      const j=anchor.current??Math.max(0,filtered.indexOf(selected))
      setMulti(filtered.slice(Math.min(i,j),Math.max(i,j)+1).map(row=>row.id))
      return
    }
    anchor.current=i
    if(e.ctrlKey||e.metaKey||multi.length){
      setMulti(m=>m.includes(p.id)?m.filter(id=>id!==p.id):[...m,p.id])
    }else select(p)
  }
  function navKey(e,i){
    if(composing(e))return
    if(e.key==='Escape'&&multi.length){e.preventDefault();setMulti([]);return}
    if(!docs&&batch&&(e.ctrlKey||e.metaKey)&&e.key==='a'){e.preventDefault();setMulti(filtered.map(p=>p.id));return}
    if(!['ArrowUp','ArrowDown'].includes(e.key))return
    e.preventDefault()
    const j=Math.max(0,Math.min(filtered.length-1,i+(e.key==='ArrowUp'?-1:1)))
    if(j!==i){
      const dest=e.currentTarget.parentElement.children[j]
      if(docs)original(filtered[j])
      else if(batch&&e.shiftKey){anchor.current??=i;pick(e,filtered[j],j)}
      else if(!multi.length)select(filtered[j])
      dest?.focus()
    }
  }
  useEffect(()=>{current.current?.scrollIntoView({block:'nearest'})},[selected?.id,source?.id,view,sort,compact])
  const docs=view==='docs', saved=desk.saved.includes(query.trim())
  return <section aria-label="条目列表" className={'list-pane'+(compact?' compact':'')}>
    <header className="list-title"><b className="clip" title={titleFor(view,book)}>{titleFor(view,book)}</b>
      <small>{filtered.length}</small><span className="grow"/>
      {!docs&&view!=='recent' && <label className="sort" title="条目排序"><SortAscending size={18} aria-hidden/>
        <select aria-label="条目排序" value={sort} onChange={e=>setSort(e.target.value)}>
          <option value="rank">综合排序</option><option value="modified">最近修改</option>
          <option value="title">按标题</option><option value="links">关联最多</option>
        </select></label>}
      <IconButton label="筛选此列表" icon={MagnifyingGlass} active={filtering||!!query}
        onClick={()=>{if(filtering||query){showSearch(false);setQuery('')}else{showSearch(true);searchRef.current?.focus()}}}/>
      <IconButton label={compact?'显示正文摘要':'紧凑列表'} icon={compact?ListBullets:List} active={compact} onClick={toggleCompact}/>
      {create&&<IconButton label={docs?'添加文档':'新建笔记'} icon={Plus} onClick={docs?add:create}/>}
    </header>
    <div className={'search-row'+(filtering||query?' expanded':'')}><div className="field"><MagnifyingGlass size={16} aria-hidden/>
      <input type="search" autoComplete="off" maxLength={100} ref={searchRef} placeholder={docs?'搜索文件名和原文':'筛选标题、正文、标签'}
        aria-label="筛选知识库" value={query} onFocus={()=>showSearch(true)} onChange={e=>setQuery(e.target.value)} onKeyDown={e=>{
          if(composing(e))return
          if(e.key==='Escape'){e.stopPropagation();setQuery('');showSearch(false);e.currentTarget.blur()}
          if(e.key==='Enter'&&filtered.length){e.preventDefault();docs?original(filtered[0]):select(filtered[0])}
        }}/>
      {!!query.trim() && !docs && saveQuery && <IconButton label={saved?'取消保存该搜索词':'保存全库搜索词'} size={15}
        active={saved} icon={BookmarkSimple} weight={saved?'fill':'regular'} onClick={()=>saveQuery(!saved)}/>}</div></div>
    {(view.startsWith('tag:')||view.startsWith('doc:')) && <button type="button" className="back-list" onClick={()=>change('all')}>
      <X size={13} aria-hidden/>清除筛选条件</button>}
    {!!multi.length&&<div className="multi"><b>已选 {multi.length}</b><span className="grow"/>
      <IconButton icon={Star} label="批量收藏" onClick={()=>batch('favorites',true)}/>
      <IconButton icon={Check} label="批量标记为已整理" onClick={()=>batch('organized',true)}/>
      <IconButton icon={Archive} label={view==='archived'?'批量移出归档':'批量归档'} onClick={()=>batch('archived',view!=='archived')}/>
      <IconButton icon={X} label="清除多选" onClick={()=>setMulti([])}/></div>}
    <ScrollPane className="entries">
      {!filtered.length && <Empty icon={query?MagnifyingGlass:Tray} title={query?'未找到匹配内容':'当前列表为空'}>
        {query?<button type="button" onClick={()=>setQuery('')}>清除搜索</button>:
          <p>{view==='favorites'?'点击正文上方的星标即可收藏。':view==='review'?'暂时没有需要复核的条目。':view==='recent'?'打开条目后，会在这里显示。':view==='archived'?'归档的条目会显示在这里。':view==='inbox'&&book.pages.length?'没有待整理的条目。':add?'导入文档或写笔记后，条目会显示在这里。':'请选择其他视图。'}</p>}</Empty>}
      {docs?filtered.map((d,i)=>{
        const related=book.pages.filter(p=>p.refs.includes(d)).length
        const marked=d.id===source?.id
        return <button type="button" key={d.id} onKeyDown={e=>navKey(e,i)} onClick={()=>original(d)} title={d.name}
          className={'item docitem'+(marked?' current':'')} ref={marked?current:null} aria-current={marked?'page':undefined}>
          <span className="entry-title"><DocIcon doc={d} size={19}/><b className="clip"><Mark query={query}>{d.name}</Mark></b></span>
          {!compact&&<span className="snippet"><Mark query={query}>{snippet(plain(d.locations.map(b=>passageText(b,query)).join('\n')),query).slice(0,200)}</Mark></span>}
          <small>{sourceType(d).toUpperCase()}　·　{d.bytes.toLocaleString()} B　·　{d.unavailable?<span className="warn">原件损坏或缺失</span>:d.index_only?'已索引，未提炼':related+' 个条目'}</small>
        </button>
      }):filtered.map((p,i)=>{
        const active=selected===p,star=desk.favorites.includes(p.id)
        return <button key={p.id} type="button" ref={active?current:null} title={batch?p.label+' · Ctrl 单选或 Shift 连选':p.label} className={'item '+p.page_type+(active?' current':'')+(multi.includes(p.id)?' multi-active':'')}
          aria-current={active?'page':undefined} aria-pressed={multi.length?multi.includes(p.id):undefined}
          onKeyDown={e=>navKey(e,i)} onClick={e=>pick(e,p,i)}>
          <span className="entry-title">{multi.includes(p.id)&&<Check size={15} aria-hidden/>}<b className="clip"><Mark query={query}>{p.label}</Mark></b>
            <span className="grow"/>{compact&&<Type p={p} iconOnly size={16}/>}
            {star&&<Star className="yellow" size={14} weight="fill" role="img" aria-label="已收藏"/>}
            {p.pending&&<ReviewPendingIcon className="warn" weight="fill" size={15} aria-hidden={!compact || undefined} aria-label={compact?'待核对':undefined}/>}</span>
          {!compact&&<><span className="snippet"><Mark query={query}>{snippet(p.summary||p.label,query).slice(0,200)}</Mark></span>
            <span className="item-meta"><Type p={p} size={14}/>
              {p.pending?<span className="warn">待核对</span>:p.reviewed?<span>已保留摘录</span>:p.edited?<span>用户修订</span>:desk.tags[p.id]?.length?<span className="clip"># {desk.tags[p.id][0]}</span>:
                <span>{p.navigation?'按类型浏览':p.refs.length?p.refs.length+' 份原文':p.degree+' 个关联'}</span>}
              <time title={'更新于 '+fullDate(p.updated_at)}>{updateTime(p.updated_at)}</time>
            </span>
          </>}
        </button>
      })}
    </ScrollPane>
  </section>
}
