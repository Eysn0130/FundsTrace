import {rewriteWiki} from './wiki-links.mjs'
import {passageText} from './find.mjs'
import React, {useLayoutEffect, useId, useRef, useState} from 'react'
import {
  Atom, BracketsCurly, Lightbulb, ListBullets, NotePencil, Shapes, Stack, X
} from '@phosphor-icons/react'
import {docIconFor, KnowledgeBookIcon, SummaryEntryIcon} from './icons.jsx'

export const kinds = {
  concept: ['概念', Lightbulb], entity: ['实体', Shapes], summary: ['摘要', SummaryEntryIcon],
  index: ['目录', ListBullets], overview: ['概览', Stack], synthesis: ['笔记', NotePencil],
  comparison: ['对比', BracketsCurly]
}
export const kind = p => (kinds[p?.page_type] || ['条目'])[0]
export const pageName = p => p?.label || p?.title || '未命名'
export const fullDate = date => date ? new Date(date).toLocaleString('zh-CN', {hour12: false}) : ''
export function updateTime(date){
  if(!date)return ''
  const moment=new Date(date)
  return moment.toDateString()===new Date().toDateString() ?
    moment.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false}) : shortDate(date)
}
export const shortDate = date => date ? new Date(date).toLocaleDateString('zh-CN', {month:'short',day:'numeric'}) : ''
export const clamp = (x,lo,hi) => Math.min(Math.max(x,lo),Math.max(lo,hi))
export const composing = e => (e.nativeEvent || e).isComposing || e.keyCode === 229
export const plain = s => s.replace(/\[\[([^\]\n]+?)\]\]/g, (_,ref)=>ref.split('|').at(-1))
  .replace(/^\|[ :|-]+\|$/gm,' ')
  .replace(/^ *\|(.+)\| *$/gm,(_,row)=>' '+row.split('|').map(c=>c.trim()).filter(Boolean).join(' · ')+' ')
  .replace(/^(?:> ?)+/gm,'').replace(/^(?:#{1,6} +|[ \t]*[-+*] +(?:\[[ xX]\] +)?)/gm,'')
  .replace(/==((?:[^=\n]|=(?!=))+)==/g,'$1').replace(/[*_\x60]/g,'').replace(/\s+/g,' ').trim()
export const labels = value => value.split(/[,，、;；\n]+/u).map(s=>s.trim()).filter(Boolean)
export const sourceType = doc => doc.name.split('.').at(-1).toLowerCase()
export const mentions = (value, query) => {
  const term = query.trim().toLocaleLowerCase()
  return !term || value.toLocaleLowerCase().includes(term)
}

export function reference(page,book,display=page.label) {
  const literalTitle=!/[\[\]|\r\n]/.test(page.label)&&book.lookup(page.label)===page
  const name=literalTitle?page.label:page.slug
  const label=display.replaceAll('[','［').replaceAll(']','］').replaceAll('|','｜').replace(/[\r\n]+/g,' ')
  return '[['+name+(name===label?'':'|'+label)+']]'
}

// Show a stable title in Markdown views. Restore always uses the server revision.
export function readable(content,book){
  return rewriteWiki(content,(raw,ref)=>{
    const [key,label]=ref.split('|'),p=book.lookup(key)
    return p?reference(p,book,!label||label===p.title?p.label:label):raw
  })
}
const literal=text=>text.replace(/[.*+?^$\x7b\x7d()|[\]\\]/g,'\\$&')

export function passages(page,doc){
  const positions=page?.anchors?.[doc.id]
  const clips=page?.slices?.[doc.id]
  if(!clips)return positions?.length?positions.map(i=>doc.locations[i]):doc.locations
  return clips.map(([i,a,b])=>{
    const row=doc.locations[i]
    const chars=Array.from(row.text)
    if(!a&&b===chars.length)return row
    return {where:row.where+' · 第 '+(a+1)+' 至 '+b+' 字',text:chars.slice(a,b).join(''),number:i+1,start:a,end:b}
  })
}

export const reviewReason={
  result:'原件未能证实草稿中的办理结果。',qualification:'原件未能支持草稿中的条件或结论。',custody:'交接地点不能直接作为存放或保管地点。',
  payment:'现有原文不足以证明款项到账。',amount:'草稿中的金额与原件不一致。',
  identifier:'原文中没有找到草稿引用的完整编号。',title:'生成标题或地址包含原文未证实的说法。',
  name:'原文没有写明这个姓名到哪个字为止，请对照原件核实是谁。',
  source:'依据的原件已损坏或缺失，内容暂不显示。打开下方来源补回原件后恢复。',
  scan:'涉及本机识别稿，请对照原始图像核实。'
}
export function prepare(view) {
  const documents = view.documents
  const pages = view.pages.map(p => {
    const refs = documents.filter(d=>p.source_refs?.some(r => r.split('|')[0] === d.id))
    const label = p.page_type === 'index' ? '知识目录' :
      p.page_type === 'summary' && refs.length === 1 && !p.masked ? refs[0].name + ' · 摘要'+(p.part?' '+p.part:'') : p.title
    const excerpt=p.excerpt||p.pending?refs.flatMap(d=>passages(p,d).map(b=>passageText(b))).join(' '):p.content
    const summary=plain(excerpt).replace(new RegExp('^(?:'+literal(label)+'[：: ]*){1,2}'),'')
    return {...p, refs, label, summary:p.page_type==='index'?'按类型浏览本库知识页和人工笔记。':summary,
      incoming: [], outgoing: []}
  })
  const bySlug = new Map(pages.map(p => [p.slug, p]))
  const byId = new Map(pages.map(p => [p.id, p]))
  const byTitle = new Map()
  for (const p of pages) {
    for (const title of new Set([p.title, p.label, ...(p.manual ? p.aliases || [] : [])]))
      byTitle.set(title, byTitle.has(title) ? null : p)
    p.outgoing = [...new Set((p.out_links || []).map(k=>bySlug.get(k)).filter(target=>target&&p!==target))]
    p.sources = []
    p.others = []
    for(const target of p.outgoing)target.incoming.push(p)
  }
  const lookup = key => bySlug.get(key) || byTitle.get(key)
  // WeKnora also emits source-to-summary relationships. They need no literal backlink.
  const edges=view.graph.edges.map(e=>{
    const a=bySlug.get(e.source),z=bySlug.get(e.target)
    if(!a||!z)throw Error('Unexpected Wiki edge')
    const relation=a.outgoing.includes(z)?'body':
      a.page_type==='summary'&&a.refs.some(d=>z.refs.includes(d))?'source':'other'
    if(relation!=='body'){
      const bucket=relation==='source'?'sources':'others'
      a[bucket].push(z)
      z[bucket].push(a)
    }
    return {...e,relation}
  })
  for(const p of pages){
    p.neighbors=[...new Set([...p.outgoing,...p.incoming,...p.sources,...p.others])]
    p.degree=p.neighbors.length
  }
  const graph = {nodes:view.graph.nodes.map(n=>bySlug.get(n.slug)).filter(Boolean), edges,
    total:view.graph.meta?.total || view.graph.nodes.length}
  return {pages, bySlug, byId, lookup, documents, graph}
}

export function Type({p, iconOnly=false, size=15}) {
  const Icon = kinds[p.page_type]?.[1] || Atom
  return <span className={'type '+p.page_type}><Icon size={size} weight="duotone" aria-hidden/>{!iconOnly && kind(p)}</span>
}

export function DocIcon({doc, size=21}) {
  const ext = doc.name.includes('.') ? sourceType(doc) : ''
  const Icon = docIconFor(ext)
  return <span className={'doc-icon '+ext}><Icon weight="duotone" size={size} aria-hidden/></span>
}

export function IconButton({label, icon: Icon, active=undefined, className='', onClick, weight=undefined, size=17, ...other}) {
  return <button type="button" title={label} aria-label={label.split('　')[0]} className={'ic '+className+(active?' on':'')}
    aria-pressed={active} onClick={onClick} {...other}><Icon aria-hidden size={size} weight={weight || 'regular'}/></button>
}

export function Modal({title, icon: Icon, close, children, actions=null, wide='', initial=''}) {
  const ref = useRef(null)
  const heading = useId()
  useLayoutEffect(()=>{
    const node = ref.current
    node.showModal()
    node.querySelector(initial || '[data-initial]')?.focus()
    return ()=>node.close()
  },[])
  return <dialog ref={ref} className={'modal '+wide} aria-labelledby={heading}
    onCancel={e=>{ e.preventDefault(); close() }}
    onClick={e=>{ if (e.target === e.currentTarget && !composing(e)) {
      const r=e.currentTarget.getBoundingClientRect()
      if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom) close()
    }}}>
    <header><h2 id={heading}>{Icon && <Icon size={20} weight="duotone" aria-hidden/>}{title}</h2>
      <IconButton label="关闭" icon={X} onClick={close}/></header>
    <div className="modal-main scroll">{children}</div>
    {actions && <footer>{actions}</footer>}
  </dialog>
}

export function Splitter({label, value, min, max, reset, reverse=false, change, commit=null}) {
  const drag=useRef(null)
  function move(x,final=false) {
    const next=Math.round(clamp(x,min,max))
    change(next)
    if(drag.current)drag.current.next=next
    if(final)commit?.(next)
  }
  const dir=reverse?-1:1
  return <div role="separator" tabIndex={0} aria-label={label+'，用左右方向键调整'} aria-orientation="vertical"
    aria-valuemin={min} aria-valuemax={max} aria-valuenow={Math.round(value)} aria-valuetext={Math.round(value)+' 像素'}
    className={'splitter'+(reverse?' reverse':'')} title="拖动或按左右键调整宽度，双击复位"
    onPointerDown={e=>{
      if(e.button!==0||!e.isPrimary)return
      e.preventDefault()
      e.currentTarget.focus({preventScroll:true})
      e.currentTarget.setPointerCapture(e.pointerId)
      drag.current={x:e.clientX, value}
    }} onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId) && drag.current)
      move(drag.current.value + (e.clientX - drag.current.x)*dir)}}
    onLostPointerCapture={()=>{
      if(drag.current?.next!==undefined)commit?.(drag.current.next)
      drag.current=null
    }} onDoubleClick={()=>move(reset,true)}
    onKeyDown={e=>{
      if(e.key==='ArrowLeft'||e.key==='ArrowRight'||e.key==='Home'||e.key==='End'){
        e.preventDefault()
        move(e.key==='Home'?min:e.key==='End'?max:value+dir*(e.key==='ArrowLeft'?-12:12),true)
      }
    }}/>
}

/** @param {{icon?: React.ComponentType<{size: number, weight: 'duotone', 'aria-hidden': boolean}>, title: string, children?: React.ReactNode}} props */
export function Empty({icon: Icon=KnowledgeBookIcon, title, children=null}) {
  return <div className="empty"><Icon size={35} weight="duotone" aria-hidden/><b>{title}</b>{children}</div>
}

export function Mark({children, query=''}) {
  if(!query.trim())return children
  const parts=String(children).split(new RegExp('('+literal(query.trim())+')','ig'))
  return parts.map((s,i)=>i%2 ? <mark key={i}>{s}</mark> : s)
}

export const documentPage=(book,source)=>book.pages.find(p=>p.page_type==='summary'&&p.refs.includes(source))||
  book.pages.find(p=>p.refs.includes(source))
export const defaultWidths={nav:207,list:252,props:244,source:375}
export function panes({width,nav,list,panel,focused,graph,source,widths}){
  const collapsed=nav===null?width<1100:!nav
  const navMax=clamp(width*.21,170,260)
  const navW=focused?0:collapsed?49:clamp(widths.nav,170,navMax)
  const room=width-navW
  const minPanel=source?300:232
  const showPanel=panel&&!focused
  const minPage=350
  const canSplit=room>=196+minPanel+minPage
  const showList=list&&!focused&&!graph&&(!showPanel||canSplit)
  const listMax=Math.max(196,Math.min(370,room-(showPanel?minPanel:0)-minPage))
  const listW=showList?clamp(widths.list,196,listMax):0
  const pane=source?'source':'props'
  const panelMax=Math.max(minPanel,Math.min(590,room-listW-minPage))
  const panelW=showPanel?clamp(widths[pane],minPanel,panelMax):0
  return {collapsed,navMax,navW,canSplit,showPanel,showList,listW,listMax,pane,minPanel,panelW,panelMax}
}

export function Dimensions(ref, initial) {
  const [size, setSize] = useState(initial)
  useLayoutEffect(()=>{
    const node = ref.current
    const observer=new ResizeObserver(([entry])=>{
      const {width,height}=entry.contentRect
      if(width && height)setSize({width:Math.floor(width),height:Math.floor(height)})
    })
    observer.observe(node)
    return ()=>observer.disconnect()
  },[ref])
  return size
}

// Render only when the backend offers more than one model (0.2.1 ships one).
export function Model({model, change, disabled=false, label}) {
  return <select aria-label={label} value={model} onChange={e=>change(e.target.value)} disabled={disabled}>
    <option value="9b">Qwen 3.5 · 9B</option>
    <option value="4b">循迹 · 4B</option>
  </select>
}
