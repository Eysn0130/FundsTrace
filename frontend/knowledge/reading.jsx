import {shieldPipes} from './wiki-links.mjs'
import React, {useEffect, useId, useLayoutEffect, useRef, useState} from 'react'
import {citationFocus} from './citation.mjs'
import {PageFind} from './find.jsx'
import {selectionInside,passageText,scanBlock,pageOf} from './find.mjs'
import {
  ArrowSquareOut, ArrowUpRight, CaretRight, Code, Eye, MagnifyingGlass, MagnifyingGlassMinus,
  MagnifyingGlassPlus, NotePencil, Plus, Sparkle, X, CheckCircle, ArrowCounterClockwise, TextAlignLeft
} from '@phosphor-icons/react'
import {
  OriginalDocsIcon, OriginalHashIcon, QuoteCiteIcon, ReviewPendingIcon, SourceJumpIcon, SourceTraceIcon
} from './icons.jsx'
import {DocIcon, IconButton, Mark, Type, Empty, Modal, kind, plain, sourceType, readable, passages, reviewReason, shortDate, fullDate} from './atoms.jsx'

// Tokenize Wiki links and portable highlights ahead of inline Markdown.
// Raw HTML, links, embeds and code examples are never inserted as HTML.
const readerLexer=new window.marked.Marked({gfm:true,extensions:[
  {name:'wiki',level:'inline',start:s=>s.indexOf('[['),tokenizer(s){
    const part=/^\[\[([^\[\]\n]+)\]\]/.exec(s)
    if(part)return {type:'wiki',raw:part[0]}
  }},
  {name:'highlight',level:'inline',start:s=>s.indexOf('=='),tokenizer(s){
    const part=/^==((?:[^=\n]|=(?!=))+)==/.exec(s)
    if(part)return {type:'highlight',raw:part[0],text:part[1]}
  }}
]})
const bracket = /\[\[([^\[\]\n]+)\]\]/g
const previewLinks='interestForElement' in HTMLButtonElement.prototype&&
  'popover' in HTMLElement.prototype&&CSS.supports('position-area: block-end')
function WikiTarget({page,choose,children}){
  const id=useId()
  const caption=page.pending?'待核对 · 原文摘录':page.reviewed?'仅保留摘录':page.manual?'人工笔记':page.edited?'用户修订':kind(page)
  const detail=page.summary.slice(0,116)
  return <>
    <button type="button" className="wikilink"
      {...(previewLinks?{interestfor:id,'aria-describedby':id}:{title:page.label+' · '+caption+'\n'+detail})}
      onClick={()=>choose(page)}>{children}</button>
    {previewLinks&&<span id={id} popover="hint" role="tooltip" className={'wiki-peek '+page.page_type}>
      <span><Type p={page} iconOnly size={15}/><b>{page.label}</b></span>
      {detail&&<span className="peek-copy">{detail}{page.summary.length>116?'…':''}</span>}
      <small>{caption}{page.refs.length?'　·　'+page.refs.length+' 份原文':''}　·　{page.degree} 个关联</small>
    </span>}
  </>
}

function richText(value, book, choose, query){
  return String(value).replaceAll('\\|','|').split(bracket).map((s,i)=>{
    if(!(i%2)) return <React.Fragment key={i}>{s.split(/(\b[A-Z][\dA-Za-z]*-[\dA-Za-z-]+|\d[\d,]*\.\d{2}\s*元|\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)/g)
      .map((part,n)=>n%2?<span className="unit" key={n}><Mark query={query}>{part}</Mark></span>:
        <Mark key={n} query={query}>{part}</Mark>)}</React.Fragment>
    const [key,label] = s.split('|')
    const page = book.lookup(key)
    return page ? <WikiTarget key={i} page={page} choose={choose}>{!label||label===page.title?page.label:label}</WikiTarget> :
      <span key={i} title="当前版本中未找到唯一目标" className="unresolved">{label || key}</span>
  })
}

export function outline(page) {
  if(!page)return []
  if(page.page_type==='index')return []
  if(page.pending||page.excerpt)return page.refs.flatMap(d=>passages(page,d).map(b=>
    (page.refs.length>1?d.name+' · ':'')+b.where))
  return readerLexer.lexer(page.content).filter(b=>b.type==='heading' && b.text!==page.title)
    .map(b=>plain(b.text))
}

export function Cells({cells,query,links=null,choose=null}) {
  return <dl className="cells">{cells.map(c=><div key={c.coordinate}>
    <dt>{c.coordinate}</dt><dd>{links?.has(c.value) ? <WikiTarget page={links.get(c.value)} choose={choose}>{c.value}</WikiTarget> : <Mark query={query}>{c.value}</Mark>}</dd>
  </div>)}</dl>
}

function Passage({text,query,focus,coordinate=null}){
  if(!focus)return <Mark query={query}>{text}</Mark>
  if(coordinate!==focus.coordinate)return text
  return <>{focus.before}<mark>{focus.term}</mark>{focus.after}</>
}

// Columns and row numbers come exclusively from the source worksheet. A header
// is never inferred from the first visible row (it may be a filtered data row).
function Worksheet({blocks,query,inspect,focus}){
  const sheets=new Map()
  for(const row of blocks){
    const sheet=row.where.replace(/ · 第 \d+ 行(（隐藏[^（）]*）)?$/,'')
    if(!sheets.has(sheet))sheets.set(sheet,{rows:[],columns:new Set()})
    const {rows,columns}=sheets.get(sheet)
    const fields=new Map()
    for(const cell of row.cells){
      const letter=cell.coordinate.replace(/[0-9]+$/,'')
      fields.set(letter,cell)
      columns.add(letter)
    }
    rows.push({row,fields,index:row.cells[0].coordinate.replace(/^[A-Z]+/,'')})
  }
  return <>{[...sheets].map(([title,{rows,columns}])=>{
    const letters=[...columns].sort((a,b)=>a.length-b.length||a.localeCompare(b))
    return <section className="worksheet" key={title}>
      <header><b>{title}</b><small>{rows.length} 行 · {letters.length} 列</small></header>
      <div className="sheet-window scroll" role="region" aria-label={'工作表 '+title} tabIndex={0}>
        <table aria-label={title}>
          <thead><tr><th scope="col">行</th>{letters.map(l=><th scope="col" key={l}>{l}</th>)}
          {inspect&&<th scope="col">摘录</th>}</tr></thead>
          <tbody>{rows.map(({row,fields,index})=><tr key={index}>
            <th scope="row">{index}{/（隐藏[^（）]*）$/.test(row.where)&&<small>{/（(隐藏[^（）]*)）$/.exec(row.where)[1]}</small>}</th>
            {letters.map(l=>{
              const cell=fields.get(l)
              return <td key={l} title={l+index+(cell?.stored?' · 存储值 '+cell.stored:'')}>
                {cell&&<><small><Mark query={focus?'':query}>{cell.coordinate}</Mark></small>
                <span><Passage text={cell.value} coordinate={cell.coordinate} query={query} focus={focus}/></span></>}</td>
            })}
            {inspect&&<td><IconButton icon={QuoteCiteIcon} label={'引用'+title+'第 '+index+' 行到新笔记'} onClick={()=>inspect(row)}/></td>}
          </tr>)}</tbody>
        </table>
      </div>
    </section>
  })}</>
}

function exactRow(raw, rows, book){
  const links=new Map()
  const compact = s=>s.replace(/\s+/gu,' ').trim()
  const value=compact(raw.replaceAll('\\|','|').replace(bracket,(_,ref)=>{
    const [key,label]=ref.split('|'), p=book.lookup(key), text=label||p?.label||key
    if(p)links.set(text,p)
    return text
  }))
  const matches = rows.filter(row=>{
    const source=compact(row.map(c=>c.coordinate+' '+c.value).join(' | '))
    return value===source || value==='| '+source+' |'
  })
  return matches.length===1 ? {cells:matches[0],links} : null
}

// Marked parses GFM. Only known elements and inert text reach React, never source HTML or remote images.
export function Markdown({page, book, choose, query='', onTask=null, excerpt=null}) {
  const rows=(page.refs||[]).flatMap(d=>d.locations.flatMap(b=>b.cells?[b.cells]:[]))
  const input=shieldPipes(String(page.content).replace(/\r\n?/g,'\n'))
  const text=value=>choose?richText(value,book,choose,query):
    <Mark query={query}>{value.replace(bracket,(_,ref)=>{
      const [key,label]=ref.split('|')
      return label||book.lookup(key)?.label||key
    })}</Mark>
  const inline = (raw,tokens) => {
    if(!tokens?.length)return text(raw)
    return tokens.map((token,i)=>{
      const s=token.text ?? token.raw
      switch(token.type){
        case 'wiki': return <React.Fragment key={i}>{text(token.raw)}</React.Fragment>
        case 'highlight':return <mark key={i} className="note-mark">{text(s)}</mark>
        case 'checkbox':return null
        case 'heading':return <strong key={i} className="quoted-heading">{inline(s,token.tokens)}</strong>
        case 'paragraph':return <p key={i}>{inline(s,token.tokens)}</p>
        case 'code':return <pre key={i}><code>{s}</code></pre>
        case 'blockquote':return <blockquote key={i}>{inline(s,token.tokens)}</blockquote>
        case 'text':return <React.Fragment key={i}>{inline(s,token.tokens)}</React.Fragment>
        case 'space':return null
        case 'list':return renderList(token,i,-1)
        case 'strong': return <strong key={i}>{inline(s,token.tokens)}</strong>
        case 'em': return <em key={i}>{inline(s,token.tokens)}</em>
        case 'del': return <del key={i}>{inline(s,token.tokens)}</del>
        case 'codespan': return <code key={i}>{s}</code>
        case 'br': return <br key={i}/>
        case 'link': case 'image': case 'html': return <span key={i}>{token.raw}</span>
        default:return <React.Fragment key={i}>{text(s)}</React.Fragment>
      }
    })
  }
  function renderList(b,i,start){
    const List=b.ordered?'ol':'ul'
      let cursor=start
      return <List key={i} start={b.ordered?b.start:undefined}>{b.items.map((item,n)=>{
        const pos=cursor<0?-1:input.indexOf(item.raw,cursor)
        cursor=pos<0?-1:pos+item.raw.length
        const changeable=item.task&&onTask&&pos>=start&&start>=0&&cursor<=offset
        return <li key={n} className={item.task?'checkline':''}>
          {item.task&&<input type="checkbox" checked={item.checked} aria-label={'核对项 '+plain(item.text)}
            title={changeable?'切换勾选后保存笔记':'只读核对项'} disabled={!changeable}
            onChange={()=>onTask(input.slice(0,pos).split('\n').length,item.checked)}/>}
          <div className="list-copy">{inline(item.text,item.tokens)}</div></li>
      })}</List>
    }
  let heading=0,offset=0
  return <div className="prose">{readerLexer.lexer(input).map((b,i)=>{
    const start=input.indexOf(b.raw,offset)
    if(start>=0)offset=start+b.raw.length
    if(b.type==='space' || b.type==='heading' && b.text===page.title)return null
    if(rows.length && (b.type==='paragraph' || b.type==='table' && !b.rows.length)){
      const row=exactRow(b.type==='table' ? b.header.map(c=>c.text).join(' | '):b.text, rows, book)
      if(row)return <Cells key={i} {...row} query={query} choose={choose}/>
    }
    if(b.type==='heading'){
      const Tag=b.depth>2?'h3':'h2'
      return <Tag key={i} tabIndex={-1} data-heading={heading++}>{inline(b.text,b.tokens)}</Tag>
    }
    if(b.type==='list')return renderList(b,i,start)
    if(b.type==='table')return <div key={i} role="region" tabIndex={0} aria-label="表格内容" className="table-wrap scroll"><table aria-label={page.label||'笔记表格'}>
      <thead><tr>{b.header.map((c,n)=><th key={n} scope="col">{inline(c.text,c.tokens)}</th>)}</tr></thead>
      <tbody>{b.rows.map((row,n)=><tr key={n}>{row.map((c,j)=><td key={j}>{inline(c.text,c.tokens)}</td>)}</tr>)}</tbody>
    </table></div>
    if(b.type==='hr')return <hr key={i}/>
    if(b.type==='code')return <pre key={i}><code>{b.text}</code></pre>
    if(b.type==='html')return <p key={i}>{b.raw}</p>
    if(b.type==='blockquote')return <blockquote key={i}>{inline(b.text,b.tokens)}</blockquote>
    const contents=inline(b.text??b.raw,b.tokens)
    return excerpt?<div key={i} className="paragraph">
      <p>{contents}</p>
      <button type="button" className="quote-paragraph" title="摘录此段到新笔记" aria-label="摘录此段到新笔记"
        onClick={e=>{
          const copy=e.currentTarget.previousElementSibling.cloneNode(true)
          if(!(copy instanceof Element))return
          copy.querySelectorAll('[popover]').forEach(node=>node.remove())
          excerpt(copy.textContent)
        }}>
        <Plus size={15} aria-hidden/></button></div>:<p key={i}>{contents}</p>
  })}</div>
}

function IndexContent({book,choose}){
  const groups=[...new Set(book.pages.filter(p=>p.page_type!=='index').map(p=>p.page_type))]
  return <div className="index-content">
    {groups.map(type=>{
      const items=book.pages.filter(p=>p.page_type===type).sort((a,b)=>a.label.localeCompare(b.label,'zh-CN'))
      return <section key={type}>
        <h3><Type p={items[0]} size={16}/><small>{items.length}</small></h3>
        {items.map(p=><button type="button" key={p.id} onClick={()=>choose(p)}>
          <span>{p.label}</span>{p.pending&&<ReviewPendingIcon className="warn" size={14} role="img" aria-label="待核对"/>}
          <span className="grow"/><small>{p.edited?'用户修订':p.refs.length?p.refs.length+' 份原文':'人工笔记'}</small>
          <ArrowUpRight size={13} aria-hidden/></button>)}
      </section>
    })}
  </div>
}

export function SourceRow({doc, open, caption, active=false}){
  return <button type="button" className={'file-row'+(active?' current':'')} onClick={()=>open(doc)} title={doc.name}>
    <DocIcon doc={doc} size={23}/><span><b>{doc.name}</b>
    <small>{caption || (sourceType(doc).toUpperCase()+'　·　'+doc.bytes.toLocaleString()+' B')}</small></span>
    <SourceJumpIcon size={14} aria-hidden/></button>
}

function Excerpts({page,open,query}){
  let count=0
  return <div className="excerpts">
    {page.refs.map(doc=><section key={doc.id}>
      {(page.page_type!=='summary'||page.refs.length>1)&&<button type="button" className="origin-name" onClick={()=>open(doc)}>
        <DocIcon doc={doc} size={17}/><span className="clip">{doc.name}</span><SourceJumpIcon size={14} aria-hidden/></button>}
      {passages(page,doc).map((part,i)=><div className="source-block" key={i}>
        <div><b tabIndex={-1} data-heading={count++}>{part.where}</b></div>
        {part.cells?<Cells query={query} cells={part.cells}/>:<pre><Mark query={query}>{passageText(part,query)}</Mark></pre>}
      </div>)}
    </section>)}
  </div>
}

export function Reader({page, book, choose, open, edit=null, query, raw, article, setModal=null, showSources, find=null, closeFind=null}) {
  const [selected,setSelected]=useState('')
  const searchOriginals=selected&&page?page.refs.filter(d=>passages(page,d).some(b=>b.text.includes(selected))):[]
  useLayoutEffect(()=>{ if(article.current)article.current.scrollTop=0;setSelected('') },[page?.id,raw])
  if(!page)return <Empty title="当前视图没有条目"/>
  function inspectSelection(event) {
    setSelected(selectionInside(event.currentTarget.querySelector('article')))
  }
  return <>
    <div className="reader scroll" ref={article} tabIndex={-1} onMouseUp={inspectSelection}
    onKeyUp={e=>{if(e.shiftKey)inspectSelection(e)}}>
    <article>
      <header className="reading-title">
        <h1>{page.label}</h1>
        <div className="byline">
          {page.manual?<><NotePencil size={15} aria-hidden/>人工笔记</>:page.navigation?<><TextAlignLeft size={15} aria-hidden/>本库索引</>:
            page.excerpt||page.pending?<><QuoteCiteIcon size={15} aria-hidden weight="fill"/>{page.risk==='scan'?'本机识别稿':'原文摘录'}</>:
            <><Sparkle size={15} aria-hidden weight="duotone"/>模型提炼{page.edited?' · 用户修订':''}</>}
          {!!page.updated_at&&<time title={fullDate(page.updated_at)}>{shortDate(page.updated_at)}更新</time>}
          {!!page.refs.length&&<button type="button" onClick={()=>page.refs.length===1?open(page.refs[0]):
            article.current?.querySelector('.origins')?.scrollIntoView({block:'nearest'})}><SourceTraceIcon size={15} aria-hidden/>{page.edited?'原稿':''}{page.refs.length} 份来源</button>}
        </div>
      </header>
      {page.edited&&<p className="prose-hint">正文由用户修订。原稿出处仅供回查，不能证明修订内容。</p>}
      {(page.pending||page.reviewed)&&<div className={'review-notice'+(page.reviewed?' resolved':'')}>
        {page.reviewed?<CheckCircle size={19} aria-hidden weight="duotone"/>:<ReviewPendingIcon size={19} weight="duotone" aria-hidden/>}
        <div>
          <b>{page.reviewed?'已处理 · 保留摘录':'待核对'}</b>
          <p>{reviewReason[page.risk]||'生成草稿有待核实，请以原件为准。'}</p>
          {!!page.draft&&setModal&&<button type="button" onClick={()=>setModal({type:'draft',page})}>
            {page.reviewed?'查看处理决定':'对照草稿与原文'}<CaretRight size={12} aria-hidden/></button>}
        </div></div>}
      {page.manual && page.aliases?.length>0 && <p className="aliases">别名　{page.aliases.join('、')}</p>}
      {raw?<pre className="markdown-raw">{readable(page.content,book)}</pre>:
        page.pending||page.excerpt?<Excerpts page={page} open={open} query={query}/>:
        page.page_type==='index'?<IndexContent book={book} choose={choose}/>:
        <Markdown page={page} book={book} choose={choose} query={query}
          excerpt={!page.manual&&edit?content=>edit(content):null}
          onTask={page.manual&&edit?(line,checked)=>edit('',{line,checked}):null}/>}
      {page.refs.length>0 && (!page.excerpt||page.refs.length>1||showSources) && <section className="origins">
        <h3>{page.edited?'提炼原稿出处':'引用来源'}</h3>
        {page.refs.map(d=>{
          const places=passages(page,d)
          const caption=places.length>1?places[0].where+' 等 '+places.length+' 处':places[0]?.where
          return <SourceRow key={d.id} doc={d} open={open} caption={caption}/>
        })}
      </section>}
      {page.manual && <div className="prose-hint"><NotePencil size={15} aria-hidden/>人工笔记仅供整理，查证时以原件为准。</div>}
      {edit && page.manual && !page.outgoing.length && <p className="muted">编辑时输入 [[ 即可关联知识页。</p>}
    </article>
    {!!selected && edit && <div className="selection-actions" onMouseDown={e=>e.preventDefault()}>
      {searchOriginals.length>0&&<button type="button" title={searchOriginals[0].name} onClick={()=>{
        open(searchOriginals[0],selected)
        setSelected('');window.getSelection()?.removeAllRanges()
      }}><SourceTraceIcon size={16} aria-hidden/>{searchOriginals.length>1?'定位首份原文':'定位原文'}</button>}
      <button type="button" onClick={()=>{edit(selected);setSelected('')}}><NotePencil size={16} aria-hidden/>记入笔记</button>
      <IconButton label="关闭选段操作" icon={X} onClick={()=>setSelected('')}/>
    </div>}
    </div>
    {find&&<PageFind article={article} request={find} close={closeFind} raw={raw} filter={query}/>}
  </>
}

function positionLabel(text){
  return text.replace(/第 (\d+) 至 \1 行$/u,'第 $1 行')
}

// Without a sound original nothing of the document is shown. The same file, checked against the stored hash, brings it back.
function LostOriginal({doc,api,main}){
  const [error,setError]=useState(''),[sending,setSending]=useState(false)
  const input=useRef(null)
  async function supply(file){
    if(!file)return
    setError('');setSending(true)
    const form=new FormData()
    form.set('id',doc.id);form.set('document',file)
    try{await api('supply',form)}catch(e){setError(e.message);setSending(false)}
  }
  return <div className={'original'+(main?' document':'')}>
    <div className="source-info">{!main&&<DocIcon doc={doc} size={26}/>}<div>
      {main?<h1>{doc.name}</h1>:<b>{doc.name}</b>}
      <small className="warn">原件损坏或缺失</small></div></div>
    <p>{doc.frozen?'导出时这份资料没有可核对的原件，此副本未附原文。':'这份资料的原件与导入时不一致或已找不到，原文和依据它的条目暂不显示，其余资料不受影响。请选择当初导入的同一份文件，核对一致后恢复。'}</p>
    {!doc.frozen&&<><button type="button" className="outline" disabled={sending} onClick={()=>input.current?.click()}>
      <OriginalDocsIcon size={16} aria-hidden/>{sending?'正在核对…':'补回原件'}</button>
      <input ref={input} type="file" hidden aria-label="选择原件" accept={'.'+sourceType(doc)} onChange={e=>{supply(e.target.files?.[0]);e.target.value=''}}/></>}
    {error&&<p role="alert" className="error">{error}</p>}
    <details className="digest"><summary>原件 SHA-256</summary><code>{doc.sha256}</code></details>
  </div>
}
export function Original(props){
  return props.doc.unavailable?<LostOriginal {...props}/>:<SoundOriginal {...props}/>
}
function SoundOriginal({doc, api, page=null, main=false, full=false, enlarge=null, initialSearch='', inspect=null, goFilter=null, blockIndex=null}) {
  const [readback,setSource]=useState(null)
  const source=readback?.blocks
  const [error,setError]=useState('')
  const [img,setImg]=useState(null)
  const [number,setNumber]=useState(null)
  const [zoom,setZoom]=useState(1)
  const [filter,setFilter]=useState(initialSearch)
  const [pinned,pin]=useState(blockIndex)
  const [selection,selectQuote]=useState(null)
  const sourceView=useRef(null)
  function chooseQuote(node,block){
    if(!inspect||scanBlock(block))return
    const text=selectionInside(node)
    const begin=block.text.indexOf(text)
    if(!text.trim()||begin<0||block.text.lastIndexOf(text)!==begin){selectQuote(null);return}
    const start=(block.start||0)+Array.from(block.text.slice(0,begin)).length
    const end=start+Array.from(text).length
    selectQuote({original:block.where,block:{...block,text,start,end,where:source[block.number-1].where+' · 第 '+(start+1)+' 至 '+end+' 字'}})
  }
  const isImage=['png','jpg','jpeg'].includes(sourceType(doc))
  const hasScan=!!Object.keys(doc.scans||{}).length
  const positions=page?.anchors?.[doc.id]
  const restrict=!!positions?.length&&(positions.length<doc.locations.length||!!page?.slices?.[doc.id])
  const [onlyCited,showCited]=useState(restrict)
  useEffect(()=>{setFilter(initialSearch);pin(blockIndex)},[initialSearch,blockIndex])
  useEffect(()=>selectQuote(null),[doc.id,number,filter,onlyCited])
  useLayoutEffect(()=>{
    if(!source||!filter.trim()||number)return
    const first=sourceView.current?.querySelector('mark')
    if(first)first.scrollIntoView({block:'nearest',inline:'nearest'})
  },[source,filter,number,onlyCited])
  useLayoutEffect(()=>{
    let valid=true
    setSource(null);setError('');setNumber(null)
    api('source',{id:doc.id}).then(r=>{if(valid)setSource(r)})
      .catch(e=>{if(valid)setError(e.message)})
    return ()=>{valid=false}
  },[doc.id,api])
  useEffect(()=>{
    setImg(null);setZoom(1)
    if(!number)return
    let active=true
    api('source',{id:doc.id,page:number}).then(r=>{ if(active)setImg(r.image) })
      .catch(e=>{if(active)setError(e.message)})
    return ()=>{active=false}
  },[doc.id, number, api])
  const numbered=(source||[]).map((block,i)=>({...block, number:i+1}))
  const shown=onlyCited&&source?passages(page,{...doc,locations:numbered}):numbered
  const blocks=shown.filter(b=>(pinned===null||pinned===b.number-1)&&(passageText(b,filter)+' '+b.where).toLocaleLowerCase().includes(filter.trim().toLocaleLowerCase()))
  const tableRows=sourceType(doc)==='xlsx'?blocks.filter(b=>b.cells?.length):[]
  if(error)return <p role="alert" className="error">{error}</p>
  if(!source)return <p role="status" className="muted">正在核对原件…</p>
  // Notes and form fields follow the pages, so a passage's position is not its page.
  const sheets=source.filter((b,i)=>source.findIndex(x=>pageOf(x)===pageOf(b))===i),leaf=sheets.find(b=>pageOf(b)===number)
  const focus=pinned!==null&&readback.position?.[0]===pinned&&source[pinned]
    ?citationFocus(source[pinned],readback.position):null
  if(pinned!==null&&(!focus||focus.term!==filter))
    return <p role="alert" className="error">引文位置已变化，请重新查证。</p>
  return <div ref={sourceView} className={'original'+(full?' full':'')+(main?' document':'')+(hasScan?' has-scan':'')}>
    <div className="source-info">{!main&&<DocIcon doc={doc} size={26}/>}<div>
      {main?<h1>{doc.name}</h1>:<b>{doc.name}</b>}
      <small><OriginalHashIcon size={15} weight="duotone" aria-hidden/>{doc.frozen?'导出时已核对原件':'原件哈希一致'}　·　{doc.bytes.toLocaleString()} B</small></div>
      {enlarge && <IconButton icon={ArrowSquareOut} label="放大对照原文" onClick={()=>enlarge(doc)}/>}</div>
    {doc.index_only&&main&&!doc.frozen&&<p className="subtle index-note"><CheckCircle size={16} weight="duotone" aria-hidden/>
      已建索引，可在主页查证。</p>}
    {hasScan&&<p className="scan-note"><ReviewPendingIcon size={16} aria-hidden/>{doc.frozen&&!doc.imagePreview?'识别文字仅供定位，此副本未附原图。请在循迹中核对原件。':'识别文字仅供定位，请对照原图。'}</p>}
    {restrict&&<div className="segment source-scope">
      <button type="button" aria-pressed={onlyCited} onClick={()=>showCited(true)}>本页引用 {positions.length}</button>
      <button type="button" aria-pressed={!onlyCited} onClick={()=>showCited(false)}>全文 {doc.locations.length}</button>
    </div>}
    {number ? <>
      <div className="pdf-tools">
        <button type="button" onClick={()=>setNumber(null)}>返回文本</button>
        {!isImage&&<select aria-label="选择 PDF 原页" value={number} onChange={e=>setNumber(Number(e.target.value))}>
          {sheets.map(b=><option key={pageOf(b)} value={pageOf(b)}>{b.where}</option>)}</select>}
        <span className="grow"/>
        <IconButton icon={MagnifyingGlassMinus} label="缩小" disabled={zoom<=1} onClick={()=>setZoom(Math.max(1,zoom-.5))}/>
        <IconButton icon={MagnifyingGlassPlus} label="放大" disabled={zoom>=4} onClick={()=>setZoom(Math.min(4,zoom+.5))}/>
      </div>
      <div className="page-comparison" key={number}>
        <div className="pdf-zoom scroll" tabIndex={0} aria-label="原页预览">
          {img?<img src={'data:image/png;base64,'+img} alt={doc.name+' 第 '+number+' 页'} style={{width:(zoom*100)+'%'}}/>:<p role="status">生成原页预览…</p>}
        </div>
        <details className="scan-transcript" open={scanBlock(leaf)}>
          <summary>{scanBlock(leaf)?'识别原稿 · 保留原始间距':'本页提取文字'}</summary>
          <pre className="scroll" tabIndex={0}><Mark query={filter}>{leaf.text}</Mark></pre>
        </details>
      </div></> : <>
      {pinned!==null&&source[pinned]&&<div className="source-jump">
        <SourceTraceIcon size={17} weight="duotone" aria-hidden/>
        <span>主页引文　{positionLabel(source[pinned].where)}</span>
        <button type="button" onClick={()=>{pin(null);setFilter('')}}>查看全文</button>
      </div>}
      <div className="field"><MagnifyingGlass size={15} aria-hidden/><input type="search" placeholder={onlyCited?'在本页引用中查找':'在原文中查找'} aria-label="在原文中查找" value={filter}
        onChange={e=>{pin(null);setFilter(e.target.value)}}/><small role="status">{blocks.length}/{shown.length}</small></div>
      {!blocks.length&&<p className="muted">{onlyCited?'本页引用范围内没有匹配内容。':'原文中没有匹配内容。'}
        {onlyCited&&<button type="button" className="text-button" onClick={()=>showCited(false)}>在全文中查找</button>}</p>}
      {tableRows.length>0&&<Worksheet blocks={tableRows} query={filter} inspect={inspect} focus={focus}/>}
      {blocks.filter(b=>!tableRows.includes(b)).map(b=><section className="source-block" key={b.where}><div>
        <b>{positionLabel(b.where)}</b><span className="grow"/>
        {(!doc.frozen||doc.imagePreview)&&(sourceType(doc)==='pdf'||isImage) && <button type="button" onClick={()=>setNumber(pageOf(b))}><Eye size={15} aria-hidden/>{scanBlock(b)?'图文对照':'原页'}</button>}
        {inspect&&selection?.original===b.where?<button type="button" className="quote-selection" onMouseDown={e=>e.preventDefault()}
          onClick={()=>inspect(selection.block)}><QuoteCiteIcon size={15} aria-hidden/>引用选段</button>:
          inspect&&<IconButton icon={QuoteCiteIcon} label="引用此段到新笔记" onClick={()=>inspect(b)}/>}</div>
        {b.cells?<Cells cells={b.cells} query={filter}/>:<pre onMouseUp={e=>chooseQuote(e.currentTarget,b)}
          onKeyUp={e=>{if(e.shiftKey)chooseQuote(e.currentTarget,b)}}><Passage text={passageText(b,filter)} query={filter} focus={focus}/></pre>}
      </section>)}
    </>}
    {goFilter&&!doc.index_only&&<button className="outline" type="button" onClick={()=>goFilter(doc)}><OriginalDocsIcon size={16} aria-hidden/>查看引用本文件的条目</button>}
    <details className="digest"><summary>原件 SHA-256</summary><code>{doc.sha256}</code></details>
  </div>
}

export function DraftComparison({page,book,api,close,draft,busy,write,decide}){
  const [error,report]=useState(''), [saving,save]=useState(false)
  async function resolve(){
    save(true)
    try{await decide()}catch(e){report(e.message);save(false)}
  }
  const [pos,setPos]=useState(0),[raw,setRaw]=useState(false)
  const proposal=useRef(null)
  const doc=page.refs[pos]
  function locate(){
    const hit=[...proposal.current.querySelectorAll('mark')].find(n=>n.textContent===page.riskText)
    if(!hit&&!raw){
      setRaw(true)
      requestAnimationFrame(()=>proposal.current?.querySelector('mark')?.scrollIntoView({block:'center'}))
    }else hit?.scrollIntoView({block:'center'})
  }
  return <Modal title={page.reviewed?'核对记录':'核对生成草稿'} icon={SourceTraceIcon} close={close} wide="review-compare"
    actions={<><small>{error|| (draft?'请先处理已暂存的笔记。':'只影响本版摘录。整库历史可撤回。')}</small>
      <span className="grow"/><button data-initial className="outline" type="button" onClick={close}>返回阅读</button>
      <button type="button" className="primary" disabled={busy||!!draft||saving} onClick={resolve}>
        {page.reviewed?<ArrowCounterClockwise size={17} aria-hidden/>:<CheckCircle size={17} aria-hidden/>}
        {page.reviewed?'放回待核对':page.risk==='scan'?'仅保留识别稿':'只保留原文'}</button></>}>
    <div className="review-columns">
      <section className="review-generated">
        <header><span className="clip" title={page.label}>{page.label}</span><small>{page.reviewed?'未采用':'待核对'}</small>
          <IconButton label={raw?'返回排版视图':'查看草稿源码'} icon={raw?Eye:Code} active={raw} onClick={()=>setRaw(!raw)}/>
        </header>
        <div className="review-reason">
          <ReviewPendingIcon size={16} aria-hidden weight="duotone"/>
          <span>{reviewReason[page.risk]}草稿不用于问答或导出。</span>
          {page.riskText&&page.draft.includes(page.riskText)&&<button type="button" onClick={locate}
            className="clip" title={'定位到“'+page.riskText+'”'}>定位“{page.riskText}”</button>}
        </div>
        <div className="scroll" ref={proposal} tabIndex={0}>
          {raw?<pre><Mark query={page.riskText||''}>{page.draft}</Mark></pre>:
            <Markdown page={{...page,refs:[],content:page.draft}} book={book} choose={null} query={page.riskText||''}/>}
        </div>
      </section>
      {doc&&<section>
        <header><b>原文</b><span className="grow"/>
          {page.refs.length>1?<select value={pos} aria-label="选择用来核对的原文" onChange={e=>setPos(Number(e.target.value))}>
            {page.refs.map((file,i)=><option key={file.id} value={i}>{file.name}</option>)}
          </select>:<small>1 份来源</small>}
        </header>
        <div className="scroll" key={doc.id} tabIndex={0}>
          <Original doc={doc} api={api} page={page} inspect={draft||busy?null:block=>write(doc,block)}/>
        </div>
      </section>}
    </div>
  </Modal>
}
