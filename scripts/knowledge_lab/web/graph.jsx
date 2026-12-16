import React, {useId, useLayoutEffect, useMemo, useRef, useState} from 'react'
import {forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY} from 'd3-force'
import {
  ArrowSquareOut, ArrowUpRight, Crosshair, MagnifyingGlass, Minus, Plus,
  ArrowRight, ArrowLeft, ArrowsLeftRight, Path, X, LinkSimple
} from '@phosphor-icons/react'
import {KnowledgeGraphIcon} from './icons.jsx'
import {Dimensions, Empty, IconButton, clamp, kinds, mentions, composing, Type, Mark} from './atoms.jsx'

import {citationPath, graphScope, graphCaptions} from './changes.mjs'

function layout(data,focus,mini,width,height){
  if(!data.nodes.length)return []
  const nodes=data.nodes.map(p=>({slug:p.slug, p, r:mini ? p.slug===focus?7:3.1+Math.min(1.5,p.degree/10)
    : p.slug===focus?11:5+Math.min(4.5,Math.sqrt(p.degree))}))
  const edges=data.edges.map(({source,target})=>({source,target}))
  const center=nodes.find(n=>n.slug===focus)
  const ratio=width/Math.max(height,1)
  if(center && mini){center.fx=0;center.fy=0}
  // d3 owns all physics objects. Keep the server snapshot immutable for filtering, counts and history.
  const sim=forceSimulation(nodes).stop().force('links',forceLink(edges).id(n=>n.slug).distance(95).strength(.15))
    .force('apart',forceManyBody().strength(-700)).force('collision',forceCollide(44).iterations(3))
    .force('x',forceX(0).strength(.11)).force('y',forceY(0).strength(.1*ratio*ratio))
  sim.tick(125)
  const mapAxis=(axis,len,pad)=>{
    const ext=Math.max(1,...nodes.map(n=>Math.abs(n[axis])))
    const min=mini ? -ext:Math.min(...nodes.map(n=>n[axis]))
    const max=mini ? ext:Math.max(...nodes.map(n=>n[axis]))
    for(const n of nodes)n[axis]=max===min?len/2:pad+(len-2*pad)*(n[axis]-min)/(max-min)
  }
  mapAxis('x',width,mini?16:78)
  mapAxis('y',mini?height:height-28,mini?13:58)
  // Resolve rectangular label overlaps after d3's circular collision pass.
  if(!mini && nodes.length<120)for(let k=0;k<24;k++){
    for(let a=0;a<nodes.length;a++)for(let b=a+1;b<nodes.length;b++){
      const u=nodes[a],v=nodes[b],dx=u.x-v.x,dy=u.y-v.y
      if(Math.abs(dx)>118 || Math.abs(dy)>56)continue
      const x=(118-Math.abs(dx))/2,y=(56-Math.abs(dy))/2
      if(x < y*1.5){
        const step=dx>0 ? x:-x
        u.x=clamp(u.x+step,70,width-70); v.x=clamp(v.x-step,70,width-70)
      }else{
        const step=dy>0?y:-y
        u.y=clamp(u.y+step,57,height-86);v.y=clamp(v.y-step,57,height-86)
      }
    }
  }
  return nodes
}

const matchesNode=(p,q)=>mentions(p.label,q)||p.aliases?.some(a=>mentions(a,q))

function short(label){
  let n=0, s=''
  for(const char of label){
    n+=char.charCodeAt(0)>255?2:1
    if(n>18)return s+'…'
    s+=char
  }
  return s
}

function MapView({data,focus,mini=false,select,open,query='',locate=null,route=[]}) {
  const box=useRef(null), gesture=useRef(null), noClick=useRef(false)
  const {width,height}=Dimensions(box,{width:mini?245:760,height:mini?145:550})
  const id=useId().replace(/[^a-z0-9]/gi,'')
  const [pan,setPan]=useState({x:0,y:0,k:1}), [hover,setHover]=useState(null)
  const [offsets,setOffsets]=useState(new Map())
  const active=hover || focus, {k,x,y}=pan
  const order=new Map(route.map(({node},index)=>[node.slug,index]))
  const points=useMemo(()=>layout(data,focus,mini,width,height),[data,mini,width,height,mini?focus:''])
  const coords=useMemo(()=>new Map(points.map(n=>[n.slug,{...n,...offsets.get(n.slug),
    caption:short(n.p.page_type==='summary'?n.p.label.replace(/ · 摘要$/,''):n.p.label.replace(/ · 摘要 · 核对笔记$/,' · 核对'))
  }])),[points,offsets])
  const captions=useMemo(()=>!mini&&coords.size<120?graphCaptions([...coords.values()],focus,width,height):null,
    [mini,coords,focus,width,height])
  const connected=new Set([active])
  const center=coords.get(active)
  useLayoutEffect(()=>{
    if(!locate)return
    const p=coords.get(locate.slug)
    if(p)setPan(current=>({...current,x:width/2-current.k*p.x,y:height/2-current.k*p.y}))
  },[locate,points])
  const reset=()=>{setPan({x:0,y:0,k:1});setOffsets(new Map())}
  function zoom(newK, px=width/2,py=height/2){
    const ratio=clamp(newK,.55,3.8)/k
    setPan({k:k*ratio,x:px-(px-x)*ratio,y:py-(py-y)*ratio})
  }
  function start(e,n){
    if(e.button!==0||!e.isPrimary)return
    noClick.current=false
    if(mini)return
    e.currentTarget.setPointerCapture(e.pointerId)
    gesture.current={n,x:e.clientX,y:e.clientY,pan}
    e.stopPropagation()
  }
  function move(e){
    const g=gesture.current
    if(!g)return
    const dx=e.clientX-g.x,dy=e.clientY-g.y
    if(!noClick.current && Math.hypot(dx,dy)<4)return
    noClick.current=true
    if(g.n)setOffsets(old=>new Map(old).set(g.n.slug,{x:g.n.x+dx/k,y:g.n.y+dy/k}))
    else setPan({...g.pan,x:g.pan.x+dx,y:g.pan.y+dy})
  }
  function key(e){
    if(e.key==='+'||e.key==='=')zoom(k*1.2)
    else if(e.key==='-')zoom(k/1.2)
    else if(e.key==='Home')reset()
    else if(['ArrowLeft','ArrowRight','ArrowDown','ArrowUp'].includes(e.key)){
      setPan({...pan,x:x+({ArrowLeft:30,ArrowRight:-30}[e.key]||0),y:y+({ArrowUp:30,ArrowDown:-30}[e.key]||0)})
    }else return
    e.preventDefault()
  }
  return <div className={'map-view'+(mini?' mini':'')} ref={box}
    onWheel={e=>{if(!mini){const r=e.currentTarget.getBoundingClientRect()
      zoom(k*(e.deltaY<0?1.12:1/1.12),e.clientX-r.x,e.clientY-r.y)}}}>
    {!points.length ? <Empty icon={KnowledgeGraphIcon} title="当前范围暂无关联节点"/> :
      <svg width="100%" height="100%" role="group" aria-label={mini?'本页的一度关系':'知识图谱，可用方向键移动，加减号缩放，Home 复位'}
        tabIndex={mini?-1:0} onPointerDown={e=>start(e,null)} onPointerMove={move}
        onLostPointerCapture={()=>{gesture.current=null}} onKeyDown={mini?undefined:key}>
        <defs>
          <marker id={'arrow'+id} orient="auto" markerUnits="userSpaceOnUse" markerWidth="7" markerHeight="7"
            refX="6" refY="3.5"><path d="M0,0 L7,3.5 L0,7 L1.5,3.5 Z" fill="var(--accent)"/></marker>
        </defs>
        <g transform={'translate('+x+' '+y+') scale('+k+')'}>
          {data.edges.map((e,i)=>{
            const s=coords.get(e.source),t=coords.get(e.target)
            if(!s||!t)return null
            const primary=route.length?e.relation==='body'&&order.has(s.slug)&&order.has(t.slug)&&
              Math.abs(order.get(s.slug)-order.get(t.slug))===1:s.slug===active||t.slug===active
            if(primary){connected.add(s.slug);connected.add(t.slug)}
            const dx=t.x-s.x,dy=t.y-s.y,len=Math.hypot(dx,dy)||1
            const end=(t.r+4)/len
            return <path key={i} d={'M'+s.x+','+s.y+' Q'+((s.x+t.x)/2-dy*.055)+','+
              ((s.y+t.y)/2+dx*.055)+' '+(t.x-dx*end)+','+(t.y-dy*end)}
              className={'edge '+e.relation+(primary?' highlighted':'')} fill="none"
              markerEnd={primary&&!mini&&e.relation==='body'?'url(#arrow'+id+')':undefined}/>
          })}
          {[...coords.values()].map(n=>{
            const matched=!!query&&matchesNode(n.p,query),selected=n.slug===focus
            const faded=query?!matched:route.length?!order.has(n.slug):!!hover&&!connected.has(n.slug)
            const priority=selected||matched||active===n.slug||order.has(n.slug)||hover&&connected.has(n.slug)
            const caption=captions?.get(n.slug)||(!captions||priority?{x:0,y:n.r+18}:null)
            return <g role="button" aria-label={n.p.label} aria-pressed={selected} tabIndex={0} key={n.slug}
              className={'node '+n.p.page_type+(faded?' dim':'')+(selected?' chosen':'')}
              transform={'translate('+n.x+' '+n.y+')'} onPointerDown={e=>start(e,n)}
              onMouseEnter={()=>setHover(n.slug)} onMouseLeave={()=>setHover(null)}
              onFocus={()=>setHover(n.slug)} onBlur={()=>setHover(null)}
              onClick={e=>{if(!noClick.current||e.detail===0)select(n.p)}} onDoubleClick={()=>open(n.p)}
              onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();open(n.p)}}}>
              <title>{n.p.label+' · '+n.p.degree+' 个邻接条目'}</title>
              {(selected || matched || active===n.slug||order.has(n.slug))&&<circle className="halo" r={n.r+(mini?5:8)}/>}
              <circle r={n.r} className="dot"/>
              <circle r={Math.max(12,n.r)} fill="transparent"/>
              {!mini&&caption&&(data.nodes.length<85||k>1.55||priority)&&
                <text x={caption.x} y={caption.y} textAnchor="middle">{n.caption}</text>}
            </g>
          })}
        </g>
      </svg>}
    {mini && center && hover && <div className="map-hint clip">{center.p.label}</div>}
    {!mini && <div className="zoom-dock"><IconButton icon={Minus} label="缩小" onClick={()=>zoom(k/1.2)}/>
      <button aria-label="恢复默认视图" type="button" onClick={reset}>{Math.round(100*k)}%</button>
      <IconButton icon={Plus} label="放大" onClick={()=>zoom(k*1.2)}/>
      <IconButton icon={Crosshair} label="复位图谱与节点" onClick={reset}/></div>}
  </div>
}

export function Neighbors({book,page,choose,show}){
  const data=useMemo(()=>graphScope(book.graph,page.slug,1,[]),[book,page])
  if(!data.nodes.length)return null
  return <section className="neighborhood">
    <div className="mini-title"><b>局部图谱</b><small>{Math.max(0,data.nodes.length-1)} 个邻接条目</small>
      <span className="grow"/><IconButton icon={ArrowSquareOut} label="展开局部图谱" onClick={show} size={15}/></div>
    <MapView data={data} focus={page.slug} mini select={choose} open={choose}/>
  </section>
}

export function GraphView({book, page, depth, setDepth, inspect, open, tools=null, showLink=true}){
  const [hidden,setHidden]=useState([]), [query,setQuery]=useState('')
  const [cursor,setCursor]=useState(0),[locate,setLocation]=useState(null)
  const listId=useId(),matchList=useRef(null)
  const focus=page?.slug
  const [withSources,includeSources]=useState(true)
  const [pair,setPair]=useState(null)
  const pinnedType=depth?page?.page_type:null
  const data=useMemo(()=>graphScope(book.graph,focus,depth,hidden.filter(t=>t!==pinnedType),withSources),
    [book,depth,hidden,withSources,depth?focus:''])
  const route=useMemo(()=>pair?citationPath(data,pair.from,pair.to):[],[data,pair])
  const belongs=data.edges.filter(e=>e.relation==='source').length
  const direct=data.edges.filter(e=>e.relation==='body').length
  const matching=!!query.trim()
  const matched=matching?data.nodes.filter(p=>matchesNode(p,query))
    .sort((a,b)=>Number(b.label===query)-Number(a.label===query)||b.degree-a.degree):[]
  const active=Math.min(cursor,matched.length-1)
  useLayoutEffect(()=>{
    if(active>=0)matchList.current?.children[active]?.scrollIntoView({block:'nearest'})
  },[active,query])
  function choose(p){
    setQuery('');setCursor(0)
    if(pair){
      setPair(v=>v.from===p.slug?{from:v.from,to:''}:{...v,to:p.slug})
    }else{
      setLocation({slug:p.slug})
      inspect(p)
    }
  }
  function findKey(e){
    if(composing(e))return
    if(e.key==='Escape'&&query){e.preventDefault();e.stopPropagation();setQuery('');return}
    if(!matched.length)return
    if(e.key==='ArrowDown'||e.key==='ArrowUp'){
      e.preventDefault()
      setCursor((active+(e.key==='ArrowDown'?1:-1)+matched.length)%matched.length)
    }
    if(e.key==='Enter'){e.preventDefault();choose(matched[active])}
  }
  const types=[...new Set(book.graph.nodes.map(n=>n.page_type))]
  const canScope=book.graph.nodes.includes(page)
  return <section className="graph-work">
    <header><b>知识图谱</b><small>{data.nodes.length} 个节点　{data.edges.length} 条边<span className="counts">　·　正文 {direct}　同源 {belongs}</span></small>
      <span className="grow"/>
      <button type="button" className="trace-pages" aria-pressed={!!pair} disabled={!pair&&data.nodes.length<2}
        onClick={()=>setPair(pair?null:{from:data.nodes.includes(page)?page.slug:data.nodes[0].slug,to:''})} title="沿正文引用查找两个条目的关联">
        <Path size={16} aria-hidden/>查关联</button>
      <div className="segment">{['全库','一度','二度'].map((label,i)=>
        <button type="button" key={label} aria-pressed={i===depth} disabled={!!i&&!canScope} onClick={()=>{setPair(null);setDepth(i)}}>{label}</button>)}</div>
      {tools}
    </header>
    {pair&&<section className="route-work" aria-label="正文关联路径">
      <div>
        <LinkSimple size={16} aria-hidden/>
        {['from','to'].map((key,i)=><React.Fragment key={key}>
          {!!i&&<span>与</span>}
          <select aria-label={i?'关联终点':'关联起点'} value={pair[key]} onChange={e=>{
            const val=e.currentTarget.value
            setPair({...pair,[key]:val,...(key==='from'&&val===pair.to?{to:''}:{})})
          }}>
            <option value="" disabled>{i?'选择终点或点图中节点':'选择起点'}</option>
            {data.nodes.filter(n=>!i||pair.from!==n.slug).map(n=><option value={n.slug} key={n.slug}>{n.label}</option>)}
          </select>
        </React.Fragment>)}
        <IconButton icon={X} label="关闭关联查找" onClick={()=>setPair(null)}/>
      </div>
      <div className="route-output" role="status">
        {!pair.to?'仅沿正文双链查找，可以逆向浏览。':!route.length?'在当前范围内没有正文引用路径，同源不会计入。':<>
          <small>{route.length-1} 步 · 箭头表示引用方向</small>
          {route.map(({node,direction})=>{
            const Arrow=direction==='out'?ArrowRight:direction==='in'?ArrowLeft:ArrowsLeftRight
            return <React.Fragment key={node.slug}>
              {!!direction&&<Arrow size={15} aria-label={direction==='out'?'引用':direction==='in'?'被引用':'互相引用'}/>}
              <button type="button" title={node.label} className="clip" onClick={()=>open(node)}>{node.label}</button>
            </React.Fragment>
          })}
        </>}
      </div>
    </section>}
    <div className="map-stage">
      <MapView key={String(depth)+hidden.join(',')} data={data} route={route} focus={pair?.from||focus}
        select={p=>{setLocation(null);if(pair)choose(p);else{setQuery('');inspect(p)}}}
        open={open} query={query.trim()} locate={locate?.slug===focus?locate:null}/>
      <div className="field map-search" onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget))setQuery('')}}><MagnifyingGlass size={16} aria-hidden/><input value={query} type="search" placeholder="定位节点"
        role="combobox" aria-label="查找图谱节点" aria-expanded={matching} aria-controls={listId} aria-autocomplete="list"
        aria-activedescendant={active>=0?listId+'-'+active:undefined}
        onChange={e=>{setQuery(e.target.value);setCursor(0)}} onKeyDown={findKey}/>
        {matching&&<small role="status">{matched.length} 个</small>}
        <div ref={matchList} id={listId} className="map-matches scroll" role="listbox" aria-label="当前范围内的匹配节点" hidden={!matching}>
          {!matched.length&&<small>当前范围内没有匹配节点</small>}
          {matched.map((p,i)=><button type="button" key={p.id} role="option" id={listId+'-'+i} aria-selected={active===i} tabIndex={-1}
            onMouseDown={e=>e.preventDefault()} onMouseMove={()=>setCursor(i)} onClick={()=>choose(p)}>
            <Type iconOnly p={p}/><span className="clip"><Mark query={query}>{p.label}</Mark></span><small>{p.degree} 个关联</small>
          </button>)}
        </div>
      </div>
      {page && showLink && <button type="button" className="map-open" onClick={()=>open(page)}><span className="clip">{page.label}</span>
        <ArrowUpRight size={16} aria-hidden/></button>}
    </div>
    <footer>{types.map(t=><button key={t} type="button" aria-pressed={pinnedType===t||!hidden.includes(t)} disabled={pinnedType===t}
      title={pinnedType===t?'局部图谱保留中心节点的类别':undefined} className={'legend '+t}
      onClick={()=>{setPair(null);setHidden(hidden.includes(t)?hidden.filter(x=>t!==x):[...hidden,t])}}>
      <span/>{kinds[t]?.[0]||'其他'}</button>)}<span className="grow"/>
      <label className="edge-filter" title="摘要与条目出自相同原件，未必有正文链接"><input type="checkbox" checked={withSources}
        onChange={e=>includeSources(e.target.checked)}/>同源虚线</label><small>双击节点阅读正文</small></footer>
  </section>
}
