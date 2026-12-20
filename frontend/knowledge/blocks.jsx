import React, {useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react'
import {BlockNoteView} from '@blocknote/mantine'
import {filterSuggestionItems, SuggestionMenu} from '@blocknote/core/extensions'
import {zh} from '@blocknote/core/locales'
import {
  BasicTextStyleButton, BlockTypeSelect, blockTypeSelectItems, DragHandleMenu, FormattingToolbar,
  FormattingToolbarController, getDefaultReactSlashMenuItems, NestBlockButton, RemoveBlockItem,
  SideMenu, SideMenuController, SuggestionMenuController, UnnestBlockButton, useBlockNoteEditor, useComponentsContext
} from '@blocknote/react'
import '@blocknote/core/style.css'
import '@blocknote/react/style.css'
import '@blocknote/mantine/style.css'
import {Highlighter} from '@phosphor-icons/react'
import {insertTable, newEditor, schema, wikiNode, writeBlocks} from './block-source.mjs'
import {composing, kind, mentions, reference, Type} from './atoms.jsx'

const supportedTypes=blockTypeSelectItems(zh).filter(item=>!item.props?.isToggleable&&item.type!=='toggleListItem')
function Format(){
  const components=useComponentsContext()
  const editor=useBlockNoteEditor(schema)
  return <FormattingToolbar>
    <BlockTypeSelect items={supportedTypes}/>
    <BasicTextStyleButton basicTextStyle="bold"/>
    <BasicTextStyleButton basicTextStyle="italic"/>
    <BasicTextStyleButton basicTextStyle="strike"/>
    <BasicTextStyleButton basicTextStyle="code"/>
    <components.FormattingToolbar.Button className="bn-button" label="高亮" mainTooltip="高亮"
      secondaryTooltip="Ctrl Shift M" icon={<Highlighter size={16}/>} isSelected={!!editor.getActiveStyles().highlight}
      onClick={()=>{editor.focus();editor.toggleStyles({highlight:true})}}/>
    <NestBlockButton/><UnnestBlockButton/>
  </FormattingToolbar>
}
const BlockActions=()=><DragHandleMenu><RemoveBlockItem>删除此块</RemoveBlockItem></DragHandleMenu>
const Handle=()=><SideMenu dragHandleMenu={BlockActions}/>
// The workbench stops editor keystrokes at its shadow host. Let the Wiki
// picker see Escape before that boundary without deleting the typed query.
const wikiPopover={useDismissProps:{capture:{escapeKey:true}}}

export function RichNote({initial,book,own,disabled,update,follow,methods,autoFocus}){
  const node=useRef(null)
  const editor=useMemo(()=>newEditor(initial),[])
  const lastDoc=useRef(editor.prosemirrorState.doc)
  useLayoutEffect(()=>{
    // Changing BlockNoteView's editable prop remounts its DOM while a
    // closing suggestion menu still measures it. Lock the mounted view.
    const menu=editor.getExtension(SuggestionMenu)
    if(disabled&&menu.shown())menu.closeMenu()
    editor.isEditable=!disabled
  },[editor,disabled])
  function changed(){
    // The editable setter also emits an update, even without a document edit.
    const doc=editor.prosemirrorState.doc
    if(doc===lastDoc.current||!editor.isEditable)return
    lastDoc.current=doc
    update(writeBlocks(editor))
  }
  const [ime,setIme]=useState(false)
  /** @returns {'dark'|'light'} */
  const theme=()=>document.documentElement.dataset.ftTheme==='dark'?'dark':'light'
  const [color,setColor]=useState(theme)
  const insertion=useMemo(()=>{
    const disabled=new Set(Object.entries(zh.slash_menu)
      .filter(([key])=>key==='emoji'||key.startsWith('toggle_')).map(([,v])=>v.title))
    const items=getDefaultReactSlashMenuItems(editor).filter(item=>!disabled.has(item.title))
      .map(item=>item.title===zh.slash_menu.table.title?{...item,onItemClick:()=>{insertTable(editor)}}:item)
    return async value=>filterSuggestionItems(items,value)
  },[editor])
  /** @type {(query: string) => Promise<import('@blocknote/react').DefaultReactSuggestionItem[]>} */
  const suggestions=useMemo(()=>async query=>{
    if(editor.getTextCursorPosition().block.type==='codeBlock'||editor.getActiveStyles().code)return []
    const targets=book.pages.filter(p=>p.id!==own&&mentions([p.label,...(p.aliases||[])].join(' '),query))
      .sort((a,b)=>Number(b.label===query)-Number(a.label===query)||b.degree-a.degree)
    return targets.slice(0,20).map(p=>({
      title:p.label,group:'知识库',subtext:kind(p),icon:<Type p={p} iconOnly size={18}/>,
      onItemClick:()=>editor.insertInlineContent([wikiNode(reference(p,book),p.label)])
    }))
  },[book,editor,own])
  useEffect(()=>{
    const sync=()=>setColor(theme())
    window.addEventListener('funds-appearance-change',sync)
    methods.current=editor
    if(autoFocus){
      editor.setTextCursorPosition(editor.document.at(-1),'end')
      editor.focus()
    }
    return ()=>{methods.current=null;window.removeEventListener('funds-appearance-change',sync)}
  },[editor])
  function go(node){
    const tag=node.closest?.('.reference-token')
    if(!tag)return false
    const target=book.lookup(tag.dataset.target)
    if(target)follow(target)
    return true
  }
  function keys(e){
    if(composing(e)||ime||disabled)return
    if(e.key==='Enter'&&go(e.target)){e.preventDefault();e.stopPropagation();return}
    if(!e.metaKey&&!e.ctrlKey)return
    const key=e.key.toLowerCase()
    if(e.shiftKey&&(key==='arrowup'||key==='arrowdown')){
      e.preventDefault();e.stopPropagation()
      if(key==='arrowup')editor.moveBlocksUp()
      else editor.moveBlocksDown()
    }else if(e.shiftKey&&key==='m'){
      e.preventDefault();e.stopPropagation();editor.toggleStyles({highlight:true})
    }else if(!e.shiftKey&&key==='t'){
      const {block}=editor.getTextCursorPosition()
      if(block.content&&Array.isArray(block.content)&&block.type!=='codeBlock'){
        e.preventDefault();e.stopPropagation()
        editor.updateBlock(block,{type:block.type==='checkListItem'?'paragraph':'checkListItem'})
      }
    }
  }
  return <div className="rich-note" ref={node} onCompositionStart={()=>setIme(true)} onCompositionEnd={()=>setIme(false)}
    onKeyDownCapture={keys} onClickCapture={e=>{
      if(e.target instanceof Element&&e.target.closest('a[href]')){e.preventDefault();e.stopPropagation()}
      if((e.ctrlKey||e.metaKey)&&go(e.target)){e.preventDefault();e.stopPropagation()}
    }} onDropCapture={e=>{
      if(!node.current?.contains(e.target)||e.dataTransfer.files.length||e.dataTransfer.types.includes('text/uri-list')){
        e.preventDefault();e.stopPropagation()
      }
    }}>
    <BlockNoteView editor={editor} theme={color} onChange={changed}
      formattingToolbar={false} sideMenu={false} slashMenu={false} linkToolbar={false} emojiPicker={false} filePanel={false}>
      {!ime&&<FormattingToolbarController formattingToolbar={Format}/>}
      <SideMenuController sideMenu={Handle}/>
      <SuggestionMenuController triggerCharacter="/" getItems={insertion}/>
      <SuggestionMenuController triggerCharacter="[[" getItems={suggestions} floatingUIOptions={wikiPopover}/>
      <SuggestionMenuController triggerCharacter="@" getItems={suggestions} floatingUIOptions={wikiPopover}/>
    </BlockNoteView>
  </div>
}
