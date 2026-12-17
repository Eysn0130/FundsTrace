import React, {useId, useLayoutEffect, useRef, useState} from 'react'
import {CaretDown, DownloadSimple, FileArrowUp, ArrowsLeftRight, DotsThree, SlidersHorizontal} from '@phosphor-icons/react'
import {LibraryVaultIcon, PaneSidebarCollapseIcon, VersionHistoryIcon} from './icons.jsx'

// Both scroll panes keep their full native scroll width. The thumb floats in
// the trailing text inset and has no role in the width of the selected row.
export function ScrollPane({className,children}){
  const area=useRef(null), content=useRef(null), thumb=useRef(null), drag=useRef(null)
  useLayoutEffect(()=>{
    const node=area.current, grip=thumb.current
    let timer
    function place(){
      const size=node.clientHeight, limit=node.scrollHeight-size
      grip.hidden=limit<=0||size<32
      if(grip.hidden)return
      const h=Math.max(26,size*size/node.scrollHeight)
      grip.style.height=h+'px'
      grip.style.transform='translateY('+node.scrollTop*(size-h)/limit+'px)'
    }
    function scroll(){
      place()
      grip.classList.add('moving')
      clearTimeout(timer)
      timer=setTimeout(()=>grip.classList.remove('moving'),650)
    }
    const watcher=new ResizeObserver(place)
    watcher.observe(node);watcher.observe(content.current)
    node.addEventListener('scroll',scroll,{passive:true})
    place()
    return ()=>{watcher.disconnect();node.removeEventListener('scroll',scroll);clearTimeout(timer)}
  },[])
  return <div className="scroll-pane">
    <div ref={area} className={className+' scroll'}><div ref={content}>{children}</div></div>
    <div className="overlay-thumb" aria-hidden ref={thumb}
      onPointerDown={e=>{
        if(e.button!==0||!e.isPrimary)return
        e.preventDefault()
        e.currentTarget.setPointerCapture(e.pointerId)
        const a=area.current
        drag.current={y:e.clientY,top:a.scrollTop,ratio:(a.scrollHeight-a.clientHeight)/
          Math.max(1,a.clientHeight-e.currentTarget.offsetHeight)}
      }}
      onPointerMove={e=>{
        const d=drag.current
        if(d&&e.currentTarget.hasPointerCapture(e.pointerId))area.current.scrollTop=d.top+(e.clientY-d.y)*d.ratio
      }}
      onLostPointerCapture={()=>{drag.current=null}}
      onWheel={e=>{area.current.scrollTop+=e.deltaY}}/>
  </div>
}

const nativeGroup='focusGroup' in HTMLElement.prototype
const nativeCommand='commandForElement' in HTMLButtonElement.prototype

export function LibraryMenu({name,toggle,modal,add,disabled,locked,version,scope=null,switchLibrary=null}){
  const commands=[
    ...(switchLibrary?[{label:scope==='general'?'切换到本案知识库':'切换到通用知识库',
      icon:ArrowsLeftRight,run:switchLibrary,disabled:locked}]:[]),
    ...(add?[{label:'导入文档…',icon:FileArrowUp,run:add,disabled:locked,key:'Ctrl O'},
      {label:'导出知识库…',icon:DownloadSimple,run:()=>modal('export'),disabled}]:[]),
    {label:add?'整库历史':'版本与导出信息',icon:VersionHistoryIcon,run:()=>modal('timeline'),key:version},
    ...(!add?[{label:'阅读与布局',icon:SlidersHorizontal,run:()=>modal('appearance')}]:[]),
    {label:'收起侧栏',icon:PaneSidebarCollapseIcon,run:toggle,key:'Ctrl 1',separator:true}
  ]
  return <ActionMenu title={name+' · 知识库菜单'} heading={name} commands={commands}>
    <LibraryVaultIcon size={18} weight="duotone" aria-hidden/><b>{scope==='general'?'通用知识库':scope==='case'?'本案知识库':'知识库'}</b>
    <CaretDown size={11} aria-hidden/>
  </ActionMenu>
}

export function PageMenu({heading,commands}){
  return <ActionMenu title="更多页面操作" heading={heading} page commands={commands}>
    <DotsThree size={20} weight="bold" aria-hidden/>
  </ActionMenu>
}

function ActionMenu({title,heading,commands,page=false,children}){
  const button=useRef(null),popup=useRef(null),entry=useRef(null)
  const [opened,setOpened]=useState(false)
  const id=useId()
  function options(){return Array.from(popup.current.querySelectorAll('button:enabled'))}
  function openAt(where){
    if(!popup.current.matches(':popover-open')){entry.current=where;button.current.click()}
    else options().at(where==='last'?-1:0)?.focus()
  }
  function close(){
    button.current.focus({preventScroll:true})
    popup.current.hidePopover()
  }
  useLayoutEffect(()=>{
    if(!opened)return
    const root=popup.current.getRootNode()
    const outside=e=>{
      if(e.target!==button.current&&!popup.current?.contains(e.target))popup.current?.hidePopover()
    }
    root.addEventListener('focusin',outside)
    return ()=>root.removeEventListener('focusin',outside)
  },[opened])
  function keys(e){
    if(e.key==='Tab'){close();return}
    if(e.key==='Escape'){e.preventDefault();close();return}
    if(!['Home','End'].includes(e.key)&&(nativeGroup||!['ArrowUp','ArrowDown'].includes(e.key)))return
    e.preventDefault()
    const items=options(),i=items.indexOf(e.target)
    items[e.key==='Home'?0:e.key==='End'?items.length-1:(i+items.length+(e.key==='ArrowUp'?-1:1))%items.length]?.focus()
  }
  return <>
    <button className={page?'ic page-trigger':'library-trigger'} type="button" ref={button} id={id+'-label'}
      aria-label={page?title:undefined} aria-haspopup="menu" aria-expanded={opened} title={title}
      {...(nativeCommand?{commandfor:id,command:'toggle-popover'}:{})}
      onPointerDown={e=>{if(e.button===0)e.preventDefault()}}
      onClick={e=>{
        if(!e.detail&&!entry.current)entry.current='first'
        if(!nativeCommand){
          e.preventDefault()
          if(popup.current.matches(':popover-open'))close()
          else popup.current.showPopover({source:button.current})
        }
      }}
      onKeyDown={e=>{
        if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();openAt(e.key==='ArrowUp'?'last':'first')}
        else if(e.key==='Tab'&&opened)close()
      }}>
      {children}
    </button>
    <div id={id} className={'library-menu'+(page?' page-actions':'')+(nativeCommand?'':' position-fallback')} popover="auto" ref={popup}
      onToggle={e=>{
        const menu=e.currentTarget
        const state=menu.matches(':popover-open')
        setOpened(state)
        if(state){
          if(!CSS.supports('position-area: block-end')||!nativeCommand){
            const rect=button.current.getBoundingClientRect()
            menu.style.left=Math.max(7,Math.min(innerWidth-menu.offsetWidth-7,page?rect.right-menu.offsetWidth:rect.left))+'px'
            menu.style.top=Math.max(7,Math.min(innerHeight-menu.offsetHeight-7,rect.bottom+5))+'px'
          }
          const target=entry.current?options().at(entry.current==='last'?-1:0):button.current
          target?.focus({preventScroll:true})
        }
        entry.current=null
      }}>
      <div className="library-scope clip" title={heading}>{heading}</div>
      <div {...{focusgroup:'menu nomemory'}} role={nativeGroup?undefined:'menu'} aria-labelledby={id+'-label'} onKeyDown={keys}>
        {commands.map(c=><React.Fragment key={c.label}>
          {c.separator&&<hr/>}
          <button type="button" role={nativeGroup?undefined:'menuitem'} tabIndex={nativeGroup?undefined:-1} disabled={c.disabled}
            onPointerMove={e=>{if(e.pointerType==='mouse')e.currentTarget.focus({preventScroll:true})}}
            onClick={()=>{close();c.run()}}>
            <c.icon size={16} aria-hidden/>{c.label}<span className="grow"/>{c.key&&<kbd aria-hidden>{c.key}</kbd>}
          </button>
        </React.Fragment>)}
      </div>
    </div>
  </>
}
