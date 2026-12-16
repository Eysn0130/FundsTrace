import React,{useLayoutEffect,useRef,useState} from 'react'
import {CaretDown,CaretUp,MagnifyingGlass,X} from '@phosphor-icons/react'
import {composing,IconButton} from './atoms.jsx'
import {readingText,matchRanges} from './find.mjs'

export function PageFind({article,request,close,raw,filter}){
  const input=useRef(null),cache=useRef([]),ranges=useRef([])
  const [term,setTerm]=useState(request.term), [index,select]=useState(0),[count,setCount]=useState(0)
  useLayoutEffect(()=>{
    if(request.term)setTerm(request.term)
    input.current.focus({preventScroll:true})
    input.current.select()
  },[request])
  useLayoutEffect(()=>{
    const node=article.current?.querySelector('article')
    cache.current=node?readingText(node):[]
  },[article,raw,filter])
  useLayoutEffect(()=>{
    const matches=matchRanges(cache.current,term)
    ranges.current=matches
    setCount(matches.length)
    select(0)
    const registry=CSS.highlights
    if(!registry||typeof Highlight==='undefined')return
    const all=new Highlight()
    for(const hit of matches)all.add(hit)
    registry.set('ftkb-results',all)
    return ()=>{registry.delete('ftkb-results')}
  },[term,article,raw,filter])
  useLayoutEffect(()=>{
    const card=article.current, range=ranges.current[index]
    if(!card||!range)return
    const pos=range.getBoundingClientRect(),rect=card.getBoundingClientRect()
    if(pos.top<rect.top+12||pos.bottom>rect.bottom-12)
      card.scrollTop+=pos.top-rect.top-rect.height*.32
    const table=range.startContainer.parentElement?.closest('.table-wrap')
    if(table){
      const box=table.getBoundingClientRect()
      if(pos.left<box.left||pos.right>box.right)table.scrollLeft+=pos.left-box.left-12
    }
    if(!CSS.highlights||typeof Highlight==='undefined'){
      range.startContainer.parentElement.scrollIntoView({block:'center',inline:'nearest'})
      return
    }
    const current=new Highlight(range)
    current.priority=1
    CSS.highlights.set('ftkb-match',current)
    return ()=>{CSS.highlights.delete('ftkb-match')}
  },[term,article,index,count,raw,filter])
  function advance(dir){
    if(count)select(n=>(n+dir+count)%count)
    input.current.focus({preventScroll:true})
  }
  function leave(){
    close()
    article.current?.focus({preventScroll:true})
  }
  return <div className="page-find" role="search" aria-label="在本页查找"
    onKeyDown={e=>{
      if(composing(e))return
      if(e.key==='Escape'){e.preventDefault();e.stopPropagation();leave()}
    }}>
    <MagnifyingGlass size={15} aria-hidden/>
    <input type="search" maxLength={150} ref={input} value={term} aria-label="查找当前知识页"
      placeholder={raw?'在 Markdown 源码中查找':'在当前页查找'}
      onChange={e=>setTerm(e.target.value)}
      onKeyDown={e=>{
        if(composing(e)||e.key!=='Enter')return
        e.preventDefault()
        advance(e.shiftKey?-1:1)
      }}/>
    <small role="status" aria-atomic="true">{!term.trim()?'':count?(index+1)+' / '+count:'未找到'}</small>
    <IconButton icon={CaretUp} label="上一个　Shift Enter" size={15} disabled={!count} onClick={()=>advance(-1)}/>
    <IconButton icon={CaretDown} label="下一个　Enter" size={15} disabled={!count} onClick={()=>advance(1)}/>
    <IconButton icon={X} label="关闭查找　Esc" size={15} onClick={leave}/>
  </div>
}
