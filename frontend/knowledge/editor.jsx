import React, {useEffect, useLayoutEffect, useRef, useState} from 'react'
import {flushSync} from 'react-dom'
import {Compartment, EditorState, Prec} from '@codemirror/state'
import {EditorView, keymap, placeholder, drawSelection} from '@codemirror/view'
import {defaultKeymap, history, historyKeymap, undo, redo} from '@codemirror/commands'
import {syntaxHighlighting, defaultHighlightStyle, syntaxTree} from '@codemirror/language'
import {autocompletion, startCompletion, completionKeymap} from '@codemirror/autocomplete'
import {markdown} from '@codemirror/lang-markdown'
import {
  ArrowCounterClockwise, ArrowClockwise, ArrowLeft, CheckSquare, Check, Code, Eye, LinkSimple, ListBullets,
  NotePencil, Table, TextB, TextH, TextItalic, Trash
} from '@phosphor-icons/react'
import {QuoteCiteIcon} from './icons.jsx'
import {IconButton, kind, labels, reference, composing} from './atoms.jsx'
import {Markdown} from './reading.jsx'
import {RichNote} from './blocks.jsx'
import {readBlocks} from './block-source.mjs'

export function noteTitle(value,book,suffix='核对笔记'){
  const name=value.replace(/ · 摘要$/,'').replaceAll('[','［').replaceAll(']','］')
    .replaceAll('|','｜').replace(/[\u0000-\u001f]/g,' ').trim()
  const base=Array.from(name).slice(0,84).join('')+' · '+suffix
  const taken=new Set(book.pages.flatMap(p=>[p.title,p.label,...(p.aliases||[])]).filter(Boolean).map(s=>s.toLowerCase()))
  let title=base
  for(let n=2;taken.has(title.toLowerCase());n++)title=base+' '+n
  return title
}

export function noteSeed(page, quote='', label='',book) {
  const parts = []
  if(page) parts.push('关联 '+reference(page,book))
  if(label)parts.push('## '+label)
  if(quote)parts.push(quote.split('\n').map(s=>'> '+s).join('\n'))
  if(page || quote)parts.push('## 核对记录\n\n- [ ] ')
  return {id:null, version:null, title:page?noteTitle(page.label,book):'', content:parts.join('\n\n'), aliases:[]}
}

export function quotedNote(book,doc,block,reviewPage=null){
  const row=block.number-1
  const start=block.start??0,end=block.end??Array.from(block.text).length
  const targets=book.pages.filter(p=>{
    if(p.page_type!=='summary'||!p.refs.includes(doc))return false
    const slices=p.slices?.[doc.id]
    if(slices)return slices.some(([i,a,b])=>i===row&&start<b&&end>a)
    const anchors=p.anchors?.[doc.id]
    return !anchors||anchors.includes(row)
  })
  const owner=targets[0]
  const location=owner?.label===doc.name+' · 摘要'?block.where:doc.name+' · '+block.where
  const seed=noteSeed(owner,block.text,location,book)
  if(!owner)seed.title=noteTitle(doc.name,book,'摘录')
  const others=targets.slice(1)
  if(reviewPage){
    if(!targets.includes(reviewPage))others.unshift(reviewPage)
    seed.title=noteTitle(reviewPage.label,book)
  }
  if(others.length)seed.content='相关 '+others.map(p=>reference(p,book)).join('、')+'\n\n'+seed.content
  return seed
}

export function Editor({book, initial, seeded, write, busy:publishing, save, close, stop, binding, seq, follow, viewTools}) {
  const [sealing,setSealing]=useState(false)
  const [access]=useState(()=>new Compartment())
  const busy=sealing||publishing
  const host=useRef(null), editor=useRef(null), toolbar=useRef(null), timer=useRef(null), run=useRef(0)
  const [text,setText]=useState(initial.content), [title,setTitle]=useState(initial.title)
  const [alias,setAlias]=useState((initial.aliases||[]).join('、'))
  const rich=useRef(null),heading=useRef(null),submitting=useRef(false),fields=useRef(null)
  const [blocks,setBlocks]=useState(()=>initial.check?null:readBlocks(initial.content,book))
  const [mode,setMode]=useState(initial.check?'preview':blocks===null?'source':'rich')
  const [error,setError]=useState(''), [state,setState]=useState('')
  const [switchHint,setHint]=useState(!initial.check&&blocks===null?'为保留原有排版，已用 Markdown 源码打开。':'')
  const [confirm,setConfirm]=useState(false)
  const caption=initial.wiki?'编辑提炼页':initial.id?'编辑笔记':'新建笔记'
  const form={id:initial.id||null, version:initial.version||null, title, content:text, aliases:labels(alias),
    ...(initial.wiki?{wiki:true}:{})}
  // A selected excerpt already contains user input even before the first key.
  const latest=useRef(form), persisted=useRef(seeded?null:JSON.stringify(form))
  latest.current=form
  useLayoutEffect(()=>{
    binding.onError=setError
    binding.capture=()=>{
      const current={...latest.current,content:editor.current?.state.doc.toString()??latest.current.content}
      return persisted.current!==JSON.stringify(current)?{draft:current,seq}:null
    }
    return ()=>{delete binding.capture;delete binding.onError}
  },[binding,seq])

  async function stash(value){
    clearTimeout(timer.current)
    const op=++run.current
    try{
      setState('正在保存草稿…')
      await write(value)
      if(op===run.current){
        persisted.current=value?JSON.stringify(value):JSON.stringify(latest.current)
        setState(value?'草稿已保存在本机':'');setError('')
      }
      return true
    }catch(e){
      if(op===run.current){setError(e.message);setState('草稿未保存')}
      return false
    }
  }
  useEffect(()=>{
    if(persisted.current===JSON.stringify(form)&&!run.current)return
    setState('编辑中')
    timer.current=setTimeout(()=>stash(latest.current),420)
    return ()=>clearTimeout(timer.current)
  },[text,title,alias])
  function toggleTask(line,checked){
    const view=editor.current
    if(!view||busy||line>view.state.doc.lines)return
    // Re-read the marker from CodeMirror. Escaped pipes in Wiki links change
    // character offsets in the GFM preview but never the physical line.
    const target=view.state.doc.line(line)
    const marker=target.text.match(/^[ \t]*(?:[-+*]|\d+[.)])[ \t]+\[([ xX])\]/)
    if(!marker||(marker[1]!==' ')!==checked)return
    const from=target.from+marker[0].length-2
    view.dispatch({changes:{from,to:from+1,insert:checked?' ':'x'},selection:{anchor:from+1}})
    setError('')
  }
  useLayoutEffect(()=>{
    const completions = book.pages.filter(p=>p.id!==initial.id).map(p=>({
      label:p.label,detail:kind(p),type:'text',
      apply(view,completion,from,to){
        const replace=view.state.sliceDoc(to,to+2)===']]' ? to+2 : to
        const s=reference(p,book).slice(2)
        view.dispatch({changes:{from,to:replace,insert:s}, selection:{anchor:from+s.length}})
      }
    }))
    function complete(context) {
      const target=context.matchBefore(/\[\[[^\[\]\n|]*/)
      if(!target)return null
      for(let node=syntaxTree(context.state).resolveInner(context.pos,-1);node;node=node.parent)
        if(['InlineCode','CodeBlock','FencedCode'].includes(node.name))return null
      return {from:target.from+2,options:completions,validFor:/^[^\[\]|\n]*$/}
    }
    const view=new EditorView({root:host.current.getRootNode(), parent:host.current, state:EditorState.create({
      doc:initial.content,
      extensions:[
        access.of([]),history(), markdown(), syntaxHighlighting(defaultHighlightStyle),drawSelection(),EditorView.lineWrapping,
        EditorView.contentAttributes.of({'aria-label':initial.wiki?'提炼页 Markdown 正文':'笔记 Markdown 正文',spellcheck:'false'}),
        autocompletion({override:[complete],activateOnTypingDelay:80,defaultKeymap:false}),
        Prec.highest(keymap.of(completionKeymap)),
        keymap.of([...historyKeymap,...defaultKeymap]),
        placeholder('写下摘录或想法，输入 [[ 建立双链…'),
        EditorView.updateListener.of(update=>{if(update.docChanged)setText(update.state.doc.toString())})
      ]
    })})
    editor.current=view
    if(initial.check)toggleTask(initial.check.line,initial.check.checked)
    else if(initial.title)view.dispatch({selection:{anchor:view.state.doc.length}})
    else heading.current?.focus()
    return ()=>{view.destroy();editor.current=null}
  },[book])
  useLayoutEffect(()=>{
    const view=editor.current
    if(!view)return
    view.dispatch({effects:access.reconfigure(busy?[
      EditorState.readOnly.of(true),EditorView.editable.of(false),
      EditorState.changeFilter.of(()=>false)
    ]:[])})
  },[access,busy,book])
  useEffect(()=>{
    if(mode==='source'){
      editor.current?.requestMeasure()
      if(initial.title||text)editor.current?.focus()
    }
  },[mode])
  useLayoutEffect(()=>{
    binding.leave=end;binding.submit=commit
    return ()=>{delete binding.leave;delete binding.submit}
  })
  function update(text){
    const view=editor.current
    if(view&&view.state.doc.toString()!==text)view.dispatch({changes:{from:0,to:view.state.doc.length,insert:text}})
  }
  function switchTo(next){
    if(busy)return
    if(next==='rich'){
      const restored=readBlocks(text,book)
      if(restored===null){
        setHint('这段 Markdown 转为富文本会改变排版。请保留源码，可用预览检查。')
        return
      }
      setBlocks(restored)
    }
    setHint('');setMode(next)
  }
  async function locked(action){
    if(busy||submitting.current)return false
    submitting.current=true
    // Freeze the inputs before awaiting the first draft write, including when
    // Ctrl-S came from the host listener outside React's event delegation.
    const focused=fields.current?.getRootNode().activeElement
    if(focused&&fields.current.contains(focused))focused.blur()
    flushSync(()=>setSealing(true))
    try{return await action()}
    catch(e){setError(e.message);return false}
    finally{submitting.current=false;setSealing(false)}
  }
  async function end(){
    return locked(async()=>{
      const next=binding.capture?.()
      if(next&&!await stash(next.draft))return false
      close()
      return true
    })
  }
  async function commit(){
    const content=editor.current?.state.doc.toString()??form.content
    const value={...form,content}
    if(!value.title.trim()||!content.trim()){setError('请填写标题和正文。');return}
    return locked(async()=>{
      if(!await stash(value))return false
      await save(value)
      return true
    })
  }
  function insert(left,right='',sample=''){
    const view=editor.current
    const {from,to}=view.state.selection.main
    const s=view.state.sliceDoc(from,to)||sample
    view.dispatch({changes:{from,to,insert:left+s+right},
      selection:{anchor:from+left.length,head:from+left.length+s.length},scrollIntoView:true})
    view.focus()
    if(left==='[[')startCompletion(view)
  }
  /** @type {[React.ComponentType<any>, string, () => void][]} */
  const tools=[
    [TextH,'二级标题',()=>insert('## ','','标题')],[TextB,'粗体',()=>insert('**','**','加粗文字')],
    [TextItalic,'斜体',()=>insert('*','*','斜体文字')],[QuoteCiteIcon,'引用',()=>insert('> ')],
    [ListBullets,'项目列表',()=>insert('- ')],[CheckSquare,'核对清单',()=>insert('- [ ] ')],
    [Table,'插入表格',()=>insert('\n| 项目 | 原文 | 核对记录 |\n| --- | --- | --- |\n|  |  |  |\n')],
    [LinkSimple,'插入双链',()=>insert('[[')],[ArrowCounterClockwise,'撤销',()=>undo(editor.current)],
    [ArrowClockwise,'重做',()=>redo(editor.current)]
  ]
  function toolbarKeys(e){
    const items=Array.from(toolbar.current.querySelectorAll('button:not([disabled])'))
    const pos=items.indexOf(e.target)
    const index={Home:0,End:items.length-1,ArrowRight:(pos+1)%items.length,ArrowLeft:(pos+items.length-1)%items.length}[e.key]
    if(index===undefined||!items[index])return
    e.preventDefault()
    e.target.tabIndex=-1
    items[index].tabIndex=0
    items[index].focus()
  }
  function key(e){
    if(composing(e)||busy||e.defaultPrevented)return
    const mod=e.ctrlKey||e.metaKey
    if(mod&&e.key.toLowerCase()==='s'){
      e.preventDefault();e.stopPropagation();commit()
    }else if(mod&&e.key==='\\'){
      e.preventDefault();e.stopPropagation();switchTo(mode==='source'?'rich':'source')
    }
  }
  return <section className="writing" aria-label={caption} onKeyDownCapture={key}>
    <header className="pagebar">
      <IconButton label="暂存并返回" icon={ArrowLeft} disabled={busy} onClick={end}/>
      <span className="edit-caption clip">{caption}</span>
      <span className="grow"/>
      <IconButton label="富文本编辑" icon={NotePencil} active={mode==='rich'} disabled={busy} onClick={()=>switchTo('rich')}/>
      <IconButton label="Markdown 源码　Ctrl \\" icon={Code} active={mode==='source'} disabled={busy} onClick={()=>switchTo('source')}/>
      <IconButton label={initial.wiki?'预览修订':'预览笔记'} icon={Eye} active={mode==='preview'} disabled={busy} onClick={()=>switchTo('preview')}/>
      <span className="bar-line"/>
      <IconButton label="放弃草稿" icon={Trash} disabled={busy} onClick={()=>setConfirm(!confirm)}/>
      {publishing?<button type="button" className="text-button" onClick={stop}>停止保存</button>:
       sealing?<button type="button" className="text-button" disabled>保存中…</button>:
        <button type="button" title={initial.wiki?'保存修订 Ctrl S':'保存笔记 Ctrl S'} className="save-note" onClick={commit} disabled={!title.trim()||!text.trim()}>
          <Check size={15} weight="bold" aria-hidden/>保存</button>}
      {viewTools}
    </header>
    {confirm&&<div className="confirm-discard"><span>放弃这份草稿？</span><span className="grow"/>
      <button className="outline" type="button" onClick={()=>setConfirm(false)}>保留</button>
      <button type="button" className="danger" disabled={busy} onClick={()=>locked(async()=>{if(await stash(null))close()})}>放弃草稿</button>
    </div>}
    <div className="reader scroll" inert={busy} ref={fields}><article>
      {initial.wiki?<><h1>{book.byId.get(initial.id)?.label||title}</h1>
        <p className="editor-hint">仅修订本页正文。原稿和出处保留，查证仍以原件为准。</p></>:<>
      <textarea className="edit-title" rows={1} value={title} ref={heading} placeholder="笔记标题" aria-label="笔记标题" maxLength={100}
        onChange={e=>setTitle(e.target.value.replace(/[\r\n]+/g,' '))} disabled={busy}
        onKeyDown={e=>{
          if(e.key!=='Enter'||composing(e))return
          e.preventDefault()
          if(mode==='rich')rich.current?.focus()
          else if(mode==='source')editor.current?.focus()
        }}/>
      <label className="alias-field"><span>别名</span><input aria-label="笔记别名" value={alias} disabled={busy}
        placeholder="可选，用顿号分隔" onChange={e=>setAlias(e.target.value)}/></label></>}
      {switchHint&&<p className="editor-hint" role="status">{switchHint}</p>}
      {mode==='source'&&<div className="format-tools" role="toolbar" ref={toolbar} aria-label="Markdown 格式" onKeyDown={toolbarKeys}>
        {tools.map(([icon,label,action],i)=><IconButton key={label} icon={icon} label={label} tabIndex={i?-1:0}
          disabled={busy} onMouseDown={e=>e.preventDefault()} onClick={action}/>)}
      </div>}
      <div className="cm-box" hidden={mode!=='source'} ref={host} inert={busy}/>
      {mode==='rich'&&<RichNote initial={blocks} book={book} own={initial.id} disabled={busy}
        update={update} methods={rich} follow={follow} autoFocus={!!title}/>}
      {mode==='preview'&&<Markdown page={{content:text,title}} book={book} onTask={busy?null:toggleTask} choose={follow}/>}
    </article></div>
    {error&&<div role="alert" className="editor-error">{error}</div>}
    <div className="editor-meta"><span role="status">{state||(initial.wiki?'用户修订':'个人笔记')}</span>
      <span className="grow"/>
      {mode==='rich'&&<>
        <IconButton label="撤销" icon={ArrowCounterClockwise} disabled={busy} onClick={()=>rich.current?.undo()}/>
        <IconButton label="重做" icon={ArrowClockwise} disabled={busy} onClick={()=>rich.current?.redo()}/>
      </>}
      <span>{Array.from(text).length} 字符</span>
    </div>
  </section>
}
