import {candidates} from './wiki-links.mjs'
import React, {useEffect, useRef, useState} from 'react'
import {
  ArrowLeft, ArrowSquareOut, CaretDown, CaretRight,
  FileText, Hash, LinkSimple, List, Stack, Circle, Plus,
  Tag, SlidersHorizontal, Info, BookOpenText
} from '@phosphor-icons/react'
import {
  PanePropsCollapseIcon, ReviewPendingIcon, ScanOcrIcon, SourceTraceIcon, VersionHistoryIcon
} from './icons.jsx'
import {Type, Empty, IconButton, fullDate, sourceType, DocIcon, plain, readable} from './atoms.jsx'
import {Neighbors} from './graph.jsx'
import {Original, outline} from './reading.jsx'

function Relation({page,entry,select}) {
  const incoming=page.incoming.includes(entry),outgoing=page.outgoing.includes(entry)
  const label=incoming&&outgoing?'互引':incoming?'反链':outgoing?'引用':page.sources.includes(entry)?'同源':'关联'
  const meaning={互引:'互相引用',反链:'引用当前页',引用:'当前页引用',同源:'同一原件的摘要关联',关联:'其他图谱关联'}
  return <button type="button" className={'source-tag '+entry.page_type} onClick={()=>select(entry)}
    title={meaning[label]+' · '+entry.label}>
    <Type p={entry} iconOnly size={13}/><span className="clip">{entry.label}</span><span className="direction">{label}</span>
  </button>
}

function FileDetails({book,doc,select,byFile,history}){
  const related=book.pages.filter(p=>p.refs.includes(doc)).sort((a,b)=>
    Number(b.page_type==='summary')-Number(a.page_type==='summary')||b.degree-a.degree)
  return <>
    <section className="properties first">
      <dl>
        <dt><Stack size={14} aria-hidden/>类型</dt><dd className="filetype"><DocIcon doc={doc} size={17}/>{sourceType(doc).toUpperCase()}</dd>
        <dt><FileText size={14} aria-hidden/>文件大小</dt><dd>{doc.bytes.toLocaleString()} B</dd>
        <dt><List size={14} aria-hidden/>原文位置</dt>{doc.unavailable?<dd className="warn">原件损坏或缺失</dd>:<dd>{doc.locations.length} 处</dd>}
        {doc.parts?.length>1&&<><dt><Stack size={14} aria-hidden/>分段提炼</dt><dd>{doc.parts.length} 段</dd></>}
        {Object.keys(doc.scans||{}).length>0&&<><dt><ScanOcrIcon size={14} aria-hidden/>本机识别</dt>
          <dd className="warn">{Object.keys(doc.scans).length} 页待核图</dd></>}
        {doc.unread?.length>0&&<><dt><ReviewPendingIcon size={14} aria-hidden/>未读出</dt>
          <dd className="warn">{doc.unread.map(text=><div key={text}>{text}</div>)}</dd></>}
      </dl>
    </section>
    <section className="properties">
      <h4><LinkSimple size={14} aria-hidden/>引用本文件 <small>{related.length}</small></h4>
      {related.map(p=><button key={p.id} className={'source-tag '+p.page_type} type="button" title={p.label} onClick={()=>select(p)}>
        <Type p={p} iconOnly size={14}/><span className="clip">{p.label}</span></button>)}
      {!!related.length&&<button className="revision-link" type="button" onClick={()=>byFile(doc)}>在列表中查看<CaretRight size={12} aria-hidden/></button>}
    </section>
    <section className="properties">
      <h4><VersionHistoryIcon size={14} aria-hidden/>历史</h4>
      <button type="button" className="revision-link" onClick={history}>查看整库历史 <CaretRight size={13} aria-hidden/></button>
    </section>
  </>
}

function DraftDetails({draft,book,select,open}){
  const targets=[...new Set(candidates(draft.content).filter(m=>m.link)
    .map(m=>book.lookup(m.ref.split('|')[0].trim())).filter(p=>p&&p.id!==draft.id))]
  const sources=draft.wiki?book.byId.get(draft.id).refs:[...new Set(targets.flatMap(p=>p.refs))]
  return <>
    <section className="properties first">
      <dl>
        <dt><Stack size={14} aria-hidden/>类型</dt><dd>{draft.wiki?'提炼页修订':<span className="kind-chip synthesis"><Type p={{page_type:'synthesis'}}/></span>}</dd>
        <dt><Circle size={14} aria-hidden/>状态</dt><dd>编辑中</dd>
        {draft.version&&<><dt><VersionHistoryIcon size={14} aria-hidden/>基于</dt><dd>第 {draft.version} 版</dd></>}
        <dt><BookOpenText size={14} aria-hidden/>正文字数</dt><dd>{Array.from(plain(draft.content).replace(/\s/g,'')).length}</dd>
      </dl>
    </section>
    {sources.length>0&&<section className="properties">
      <h4><SourceTraceIcon size={14} aria-hidden/>{draft.wiki?'提炼原稿出处':'关联页的原文'}</h4>
      {sources.map(doc=><button type="button" key={doc.id} className="source-tag" onClick={()=>open(doc)}>
        <SourceTraceIcon size={13} aria-hidden/><span className="clip">{doc.name}</span></button>)}
    </section>}
    <section className="properties">
      <h4><LinkSimple size={14} aria-hidden/>正文中的双链 <small>{targets.length}</small></h4>
      {targets.map(p=><button key={p.id} className={'source-tag '+p.page_type} type="button" title={p.label} onClick={()=>select(p)}>
        <Type p={p} iconOnly size={14}/><span className="clip">{p.label}</span></button>)}
      {!targets.length&&<small>输入 [[ 关联当前库的条目。</small>}
    </section>
  </>
}

export function Inspector({mode,close,book,page,select,graph,showGraph,showOutline=0,jump,writing=null,
  source,open,enlarge,api,byFile,sourceQuery='',quote=null,tags,tag=null,versions=null,properties,custom=null,organized=false,onOrganize=null,makeLink=null,history}){
  const sections=outline(page)
  const [allLinks,expandLinks]=useState(false)
  useEffect(()=>expandLinks(false),[page?.id])
  const markdown=page?readable(page.content,book):''
  const length=Array.from(plain(markdown).replace(/\s/gu,'')).length
  const toc=useRef(null)
  const isSource=mode==='source'&&source
  useEffect(()=>{
    if(toc.current&&showOutline){
      toc.current.open=true
      toc.current.scrollIntoView({block:'nearest'})
    }
  },[showOutline])
  return <aside className="inspector" aria-label="页面属性">
    <header>
      {isSource?<button type="button" className="back-props" title="返回属性" onClick={()=>open(null)}>
        <ArrowLeft size={16} aria-hidden/>原文对照</button>:<><SlidersHorizontal size={16} aria-hidden/><b>属性</b></>}
      <span className="grow"/>
      <IconButton label="收起属性栏　Ctrl 3" aria-expanded={true} icon={PanePropsCollapseIcon} size={17} onClick={close}/>
    </header>
    <div className="inspect-body scroll" key={mode+page?.id+(source?.id||'')} tabIndex={0}>
      {mode==='file'&&source?<FileDetails book={book} doc={source} select={select} byFile={byFile} history={history}/>:
      isSource?<Original doc={source} initialSearch={sourceQuery} api={api} page={page} enlarge={enlarge} inspect={quote} goFilter={byFile}/> :
      writing?<DraftDetails draft={writing} book={book} open={open} select={select}/>:
      page ? <>
        {graph && <section className="focus-node"><h3>{page.label}</h3>
          <p>{page.summary.slice(0,100)}{page.summary.length>100?'…':''}</p>
          <button type="button" className="outline" onClick={()=>select(page)}><ArrowSquareOut size={15} aria-hidden/>阅读正文</button>
        </section>}
        <section className="properties first">
          <dl>
            <dt><Stack size={14} aria-hidden/>类型</dt><dd><span className={'kind-chip '+page.page_type}><Type p={page}/></span></dd>
            {onOrganize&&<><dt><Circle size={14} aria-hidden/>状态</dt><dd><select aria-label="整理状态" title="只改变收件箱整理状态，不改变核验结论" className="chip-select"
              value={organized?'sorted':'inbox'} onChange={onOrganize}>
              <option value="inbox">收件箱</option><option value="sorted">已整理</option></select></dd></>}
            {(tag||tags.length>0)&&<><dt><Tag size={14} aria-hidden/>标签</dt><dd>{tag?
              <button type="button" onClick={tag}>{tags.length?tags.join('、'):'添加标签'}</button>:tags.join('、')}</dd></>}
            <dt><BookOpenText size={14} aria-hidden/>内容</dt><dd className={page.pending?'warn':''}>{page.pending?'待核对':page.reviewed?'已保留摘录':page.manual?'人工笔记':page.navigation?'导航':page.edited?'用户修订':'模型提炼'}</dd>
            {Object.entries(properties).map(([k,v])=><React.Fragment key={k}><dt><Hash size={14} aria-hidden/>{k}</dt>
              <dd><button type="button" onClick={custom}>{v}</button></dd></React.Fragment>)}
          </dl>
          {custom&&<button type="button" className="prop-add" onClick={custom}><Plus size={14} aria-hidden/>{Object.keys(properties).length?'管理属性':'添加属性'}</button>}
        </section>
        {page.refs.length>0&&<section className="properties sources">
          <h4><SourceTraceIcon size={14} aria-hidden/>{page.edited?'提炼原稿出处':'原文出处'}</h4>
          {page.refs.map(d=>
            <button key={d.id} type="button" className="source-tag" onClick={()=>open(d)} title={'对照 '+d.name}>
              <SourceTraceIcon size={13} aria-hidden/><span className="clip">{d.name}</span></button>)}
        </section>}
        {(page.degree>0||!page.navigation)&&<section className="properties linked">
          <h4><LinkSimple size={15} aria-hidden/>关联条目 <small>{page.degree}</small></h4>
          {page.neighbors.slice(0,allLinks?undefined:3).map(p=>
            <Relation key={p.id} page={page} entry={p} select={select}/>)}
          <div className="prop-tools">{makeLink&&<button type="button" className="prop-add" onClick={makeLink}>
            <Plus size={14} aria-hidden/>关联笔记</button>}
            {page.degree>3&&<button type="button" aria-expanded={allLinks} className="prop-add"
              onClick={()=>expandLinks(!allLinks)}>{allLinks?'收起':'另有 '+(page.degree-3)+' 个'}<CaretDown size={12} aria-hidden/></button>}
          </div>
        </section>}
        {sections.length>0&&!graph&&<details ref={toc} className="toc"><summary>
          <List size={15} aria-hidden/>页面目录 <small>{sections.length}</small><CaretDown size={14} aria-hidden/></summary>
          {sections.map((s,i)=><button type="button" key={i} onClick={()=>jump(i)} className="clip">{s}</button>)}
        </details>}
        {!graph&&page.degree>0&&<Neighbors book={book} page={page} choose={select} show={showGraph}/>}
        <details className="toc further-info"><summary><Info size={15} aria-hidden/>页面信息<CaretDown size={14} aria-hidden/></summary>
          <section className="properties"><dl>
            <dt>创建时间</dt><dd>{fullDate(page.created_at).split(' ')[0]}</dd>
            <dt>最近修改</dt><dd>{fullDate(page.updated_at).split(' ')[0]}</dd>
            <dt title="不计部分 Markdown 标记与空白">正文字数</dt><dd>{length}</dd>
            <dt title="当前 Markdown 的 UTF-8 字节数">大小</dt><dd>{new TextEncoder().encode(markdown).length.toLocaleString()} B</dd>
          </dl></section>
        </details>
        <section className="properties">
          <h4><VersionHistoryIcon size={14} aria-hidden/>历史</h4>
          {versions&&<button type="button" className="revision-link" onClick={versions}>第 {page.version} 版　·　查看页面历史</button>}
          <button type="button" className="revision-link" onClick={history}>查看整库历史 <CaretRight size={13} aria-hidden/></button>
        </section>
        {page.sources.length>0&&<p className="association-note">虚线连接出自同一原件的摘要和条目，正文未必互相链接。</p>}
      </> : <Empty title="选择一个条目"/>}
    </div>
  </aside>
}
