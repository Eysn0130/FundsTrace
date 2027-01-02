import {snippet,passageText} from './find.mjs'
import {revisionLines} from './changes.mjs'
import React, {useEffect, useMemo, useRef, useState} from 'react'
import {
  ArrowCounterClockwise, ArrowDown, ArrowUp, ArrowUpRight, Command,
  CheckCircle, DownloadSimple, FileArrowUp, FolderOpen, MagnifyingGlass, PaintBrush, SlidersHorizontal, Plus, Sparkle, Tag, X
} from '@phosphor-icons/react'
import {
  DocHtmlIcon, DocMdIcon, OriginalHashIcon, ReviewPendingIcon, VersionHistoryIcon
} from './icons.jsx'
import {
  Modal, DocIcon, IconButton, Mark, Type, Model, kind, labels, fullDate, composing, mentions, readable
} from './atoms.jsx'

export function Palette({book, close, commands, desk, choose, original, searchOnly=false}) {
  const [query,setQuery]=useState(''),[index,setIndex]=useState(0)
  const scroll=useRef(null)
  const pages=book.pages.filter(p=>mentions([p.label,p.summary,...(p.manual?p.aliases||[]:[]),...(desk.tags[p.id]||[]),
    ...Object.entries(desk.properties[p.id]||{}).flat(),...p.refs.map(doc=>doc.name)].join(' '),query))
  const score=p=>p.label===query?3:p.label.startsWith(query)?2:mentions(p.label,query)?1:0
  const summary=(title,content)=>searchOnly&&query.trim()&&!mentions(title,query)&&mentions(content,query)
    ?snippet(content,query).slice(0,125):''
  const rows=[
    ...(searchOnly?[]:commands.filter(c=>mentions(c.name,query))),
    ...pages.sort((a,b)=>score(b)-score(a)).map(p=>({
      name:p.label, entry:p, detail:summary(p.label,p.summary), action:()=>choose(p,searchOnly?query.trim():''), shortcut:p.edited?'用户修订':desk.archived.includes(p.id)?'归档':p.pending?'待核对':kind(p)
    })),
    ...book.documents.map(doc=>({doc,content:doc.locations.map(c=>passageText(c,query)).join('\n')}))
      .filter(({doc,content})=>mentions(doc.name+' '+content,query))
      .map(({doc,content})=>({name:doc.name,doc,detail:summary(doc.name,content),action:()=>original(doc,searchOnly&&mentions(content,query)?query.trim():''),shortcut:'原文'}))
  ]
  function run(row){if(row){close();row.action()}}
  useEffect(()=>{
    scroll.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({block:'nearest'})
  },[index])
  function onKey(e){
    if(composing(e)||!rows.length)return
    if(e.key==='Enter'){e.preventDefault();run(rows[index]);return}
    const delta={ArrowDown:1,ArrowUp:-1}[e.key]
    if(delta){e.preventDefault();setIndex(i=>(i+rows.length+delta)%rows.length)}
  }
  return <Modal title={searchOnly?'搜索整个知识库':'快速打开'} icon={searchOnly?MagnifyingGlass:Command} wide="palette" close={close} initial="input">
    <div className="command-field"><MagnifyingGlass size={20} aria-hidden/><input value={query} onKeyDown={onKey}
      onChange={e=>{setIndex(0);setQuery(e.target.value)}} placeholder={searchOnly?'查找标题、正文、原文或标签…':'输入操作、知识页、原文或标签…'}
      role="combobox" aria-label="搜索知识库和操作" aria-expanded="true" aria-controls="commands" aria-autocomplete="list"
      aria-activedescendant={rows.length?'command-'+index:undefined}/><kbd>Esc</kbd></div>
    <div className="scroll command-list" id="commands" role="listbox" ref={scroll}>
      {!rows.length&&<p className="muted">找不到匹配内容</p>}
      {rows.map((row,i)=><button type="button" tabIndex={-1} key={i} id={'command-'+i}
        aria-selected={i===index} role="option" onClick={()=>run(row)} onMouseMove={()=>setIndex(i)}>
        {row.entry?<Type p={row.entry} iconOnly size={17}/>:row.doc?<DocIcon doc={row.doc} size={17}/>:<row.icon size={17} aria-hidden/>}
        <span className="result-title"><span className="clip"><Mark query={query}>{row.name}</Mark></span>
          {row.detail&&<small className="clip"><Mark query={query}>{row.detail}</Mark></small>}</span><span className="grow"/>
        {row.shortcut&&<kbd>{row.shortcut}</kbd>}</button>)}
    </div><div className="keys">{searchOnly&&<small role="status">{pages.length} 页 · {rows.length-pages.length} 份原文</small>}<ArrowUp size={13} aria-hidden/><ArrowDown size={13} aria-hidden/>选择　<kbd>Enter</kbd> 打开　<kbd>Esc</kbd> 关闭</div>
  </Modal>
}

function DiskUsage({api}){
  const [info,update]=useState(null),[error,setError]=useState('')
  const size=bytes=>bytes>=1024**3?(bytes/1024**3).toFixed(1)+' GiB':bytes?(bytes/1024**2).toFixed(1)+' MiB':'0 B'
  useEffect(()=>{
    let alive=true
    api('usage').then(v=>{if(alive)update(v)}).catch(e=>{if(alive)setError(e.message)})
    return ()=>{alive=false}
  },[api])
  if(error)return <p role="alert" className="error">{error}</p>
  if(!info)return <p role="status" className="subtle">正在统计版本占用…</p>
  return <details className="storage-info">
    <summary><span>{info.versions} 份快照 · {size(info.active+info.history)}</span>
      <span className={info.free<info.needed?'warn':''}>磁盘可用 {size(info.free)}</span></summary>
    <p>当前版本 {size(info.active)}，其余历史 {size(info.history)}。同一快照只计一次，独立导出和模型另计。</p>
    <p>新增版本至少需要 {size(info.needed)}，导入新文件还会增加用量。撤回内容后可以恢复，旧版本仍占用空间。</p>
  </details>
}

function EditionPreview({item,action}){
  if(!item||item.unavailable)return <p className="caution">无法核验目标版本，请重新打开知识库后再试。</p>
  const title=item.change?.title||item.title||item.target
  return <p>{title&&<>目标版本　<bdi>{title}</bdi><br/></>}{action} {item.names.length} 份原文、{item.pages} 个条目和 {item.edges} 条有向链接。</p>
}

export function Timeline({data, run, close, busy, draft, api}) {
  const [steps,setSteps]=useState(0),[redo,setRedo]=useState(false)
  const [branch,selectBranch]=useState(null),[error,setError]=useState('')
  const history=data.history
  const previous=history.at(-steps-1)??{names:[],pages:0,edges:0}
  const outgoing=steps&&!previous.unavailable?history.at(-1).names.slice(previous.names.length):[]
  const removed=steps?history.slice(-steps):[]
  const incomplete=removed.some(item=>item.unavailable)
  const reviews=item=>['exclude','reconsider'].includes(item.change?.kind)
  const changedNotes=removed.filter(item=>item.change&&!reviews(item)).length
  const changedReviews=removed.filter(reviews).length
  async function submit(){
    setError('')
    try{await run(branch?'branch':redo?'restore':'rollback',branch?{number:branch.number}:{steps});close()}
    catch(e){setError(e.message)}
  }
  return <Modal title="整库历史" icon={VersionHistoryIcon} wide="timeline" close={close}
    actions={<>
      {branch||redo||steps>0 ? <>
        <button className="outline" type="button" disabled={busy} onClick={()=>{setError('');selectBranch(null);setRedo(false);setSteps(0)}}>返回</button><span className="grow"/>
        <button className="primary" type="button" onClick={submit} disabled={busy||!!draft}>{busy?'核验中…':branch?'确认切换':redo?'确认恢复':'确认撤回'}</button></> :
      <>
        {data.redo && <button type="button" className="outline" disabled={busy||!!draft||data.restore_preview?.unavailable} onClick={()=>setRedo(true)}>
          <ArrowCounterClockwise size={16} aria-hidden/>恢复上次撤回 ({data.restorable})</button>}
        <span className="grow"/><button type="button" className="outline" onClick={close}>关闭</button>
        {!!history.length && <button type="button" disabled={busy||!!draft||history.at(-2)?.unavailable} className="primary" onClick={()=>setSteps(1)}>撤回最近一次</button>}
      </>}
    </>}>
    {error&&<p className="error" role="alert">{error}</p>}
    {branch?<section className="confirm-text">
      <b>打开保留的历史 v{branch.number}？</b>
      <EditionPreview item={branch} action="将打开"/>
      {!!branch.notes&&<p>其中有 {branch.notes} 篇个人笔记。</p>}
      <div className="undo-list">{branch.names.map((n,i)=><div key={i}>{n}</div>)}
        {!!branch.restorable&&<small>此版本还有 {branch.restorable} 次撤回可恢复。</small>}</div>
      <p>当前内容和撤回记录会完整保留，可从「整库历史」再次切回。</p>
    </section>:steps||redo ? <section className="confirm-text">
      <b>{redo?'恢复下一份完整快照？':'撤回最近 '+steps+' 次内容变更？'}</b>
      <EditionPreview item={redo?data.restore_preview:previous} action={redo?'恢复后将有':'撤回后会保留'}/>
      {!redo&&outgoing.length>0&&<div className="undo-list"><b>将从当前库移出 {outgoing.length} 份原文</b>
        <ul>{outgoing.map((name,i)=><li key={i}>{name}</li>)}</ul></div>}
      {incomplete&&<p className="caution">部分中间版本无法核验，不能确定修订和核对次数。恢复时需逐版核验。</p>}
      {!incomplete&&changedNotes>0&&<p>另含 {changedNotes} 次笔记或页面修订，可在整库历史中按顺序恢复。</p>}
      {!incomplete&&changedReviews>0&&<p>同时撤回 {changedReviews} 次草稿核对决定。</p>}
      <p>原件、笔记、Wiki、关系图和检索范围将一起切换。独立导出、收藏和标签不会被改写。</p>
      {!redo&&!incomplete&&<p>撤回的内容可以依次恢复。撤回后再编辑，原有的后续内容可在「保留的历史」找回。</p>}
    </section> : <>
      <p className="subtle">{draft?'先保存或放弃当前草稿，再切换版本。':'在每次文档生成或人工保存后保留一份本机快照。'}</p>
      <DiskUsage api={api}/>
      {data.restore_preview?.unavailable&&<p className="caution">下一份已撤回版本无法核验，暂不能恢复。</p>}
      {!!data.branches?.length&&<details className="history-choices">
        <summary>保留的历史 · {data.branches.length}</summary>
        {data.branches.map(item=>item.unavailable?
          <button type="button" disabled key={item.number}><ReviewPendingIcon size={16} aria-hidden/>v{item.number}　此份历史无法核验</button>:
          <button type="button" disabled={busy||!!draft} key={item.number} onClick={()=>selectBranch(item)}>
          <VersionHistoryIcon size={16} aria-hidden/><span className="clip" title={item.title}>v{item.number}　{item.title||item.names.at(-1)||'空库'}</span>
          <small>{item.names.length} 份原文 · {item.pages} 个条目 · {item.edges} 条链接</small><ArrowUpRight size={14} aria-hidden/></button>)}
      </details>}
      {!history.length&&<p className="muted">暂无已发布的内容。</p>}
      <ol>{history.map((item,i)=>{
        if(item.unavailable)return <li key={i}><span className="tick">{i+1}</span><div>此版本无法核验，暂不能回到这里。</div></li>
        const incoming=history[i-1]?.unavailable?'无法核验新增文档':item.names.slice(history[i-1]?.names.length||0).join('、')
        const change=item.change
        const summary=change?{create:'新建笔记',edit:'编辑笔记',revert:'单页恢复',wiki_edit:'修订提炼页',wiki_restore:'恢复提炼页',exclude:'已改用原文',reconsider:'放回待核对'}[change.kind]:item.mode==='index'?'建立原文索引':item.mode==='compile'?'提炼 Wiki':'添加文档'
        const label=change?change.title:item.target||incoming
        const newest=i===history.length-1
        return <li key={i} aria-current={newest?'step':undefined}>
          <span className="tick">{i+1}</span>
          <div><small>{summary}　{change?'第 '+change.version+' 版':item.model?.replace('qwen35-','').toUpperCase()}</small>
            <b>{label}</b><small>{item.names.length} 份文档　·　{item.pages} 个条目　·　{item.edges} 条链接</small></div>
          {newest ? <span className="current-tag">当前</span> :
            <button type="button" disabled={busy||!!draft} onClick={()=>setSteps(history.length-1-i)}>回到这里</button>}
        </li>
      }).reverse()}</ol>
    </>}
  </Modal>
}

export function Revisions({page,book,api,run,close,busy,draft,copy}){
  const [entries,setEntries]=useState([]), [error,setError]=useState(''),[index,setIndex]=useState(1)
  const [confirm,setConfirm]=useState(false)
  useEffect(()=>{
    let current=true
    api('versions',{id:page.id}).then(v=>{if(current)setEntries(v.versions)}).catch(e=>{if(current)setError(e.message)})
    return ()=>{current=false}
  },[api,page.id])
  const selected=entries[index]
  const current=entries[0]
  const comparison=useMemo(()=>selected?revisionLines(readable(selected.content,book),readable(current.content,book)):null,
    [selected,current,book])
  async function restore(){
    try{await run('note',{id:page.id,version:page.version,restore:selected.version,...(page.editable?{wiki:true}:{})})}
    catch(e){setError(e.message);setConfirm(false)}
  }
  function column(entry,lines,changes,label){
    const aliases=(entry.aliases||[]).join('、')
    const renamed=selected.title!==current.title
    const changedAlias=(selected.aliases||[]).join('、')!==(current.aliases||[]).join('、')
    return <section><h4>{label}　·　第 {entry.version} 版{entry.edited?' · 用户修订':entry.restorable!=null?' · 提炼原稿':''}</h4>
      <b className={renamed?'changed':''}>{entry.title}</b>
      {(aliases||changedAlias)&&<small className={changedAlias?'changed':''}>别名　{aliases||'无'}</small>}
      <pre>{lines.map((line,i)=><span key={i} className={changes.has(i)?'changed':''}>{line+'\n'}</span>)}</pre>
    </section>
  }
  return <Modal title="页面历史" icon={VersionHistoryIcon} wide="revision" close={close} actions={<>
    <span className="muted">{draft?'请先处理草稿':confirm?'只恢复本页，当前内容保留在历史中。':!comparison?'':comparison.coarse?'变动范围较大，已标出两端相同内容之间的整段。':
        comparison.removed.size||comparison.added.size?'正文移除 '+comparison.removed.size+' 行，新增 '+comparison.added.size+' 行。':'正文一致，标题与别名单独对照。'}</span>
    <span className="grow"/>
    <button className="outline" type="button" onClick={()=>confirm?setConfirm(false):close()}>{confirm?'取消':'关闭'}</button>
    {selected&&(page.manual||page.editable&&selected.restorable?
      <button className="primary" type="button" disabled={busy||!!draft} onClick={()=>confirm?restore():setConfirm(true)}>
        {busy?'核验中…':confirm?'确认恢复':'恢复此版'}</button>:
      <button className="primary" type="button" disabled={busy||!!draft} onClick={()=>copy(selected)}>另存为笔记</button>)}
  </>}>
    {error&&<p role="alert" className="error">{error}</p>}
    {!entries.length&&!error&&<p role="status">正在核对已发布的页面版本…</p>}
    {entries.length===1&&<p>本库只发布过当前页面的一个版本。{page.manual||page.editable?'编辑保存后可对比和恢复。':'可以新建关联笔记补充说明。'}</p>}
    {selected&&<><div className="pair"><select aria-label="选择历史修订" value={index} disabled={confirm}
      onChange={e=>setIndex(Number(e.target.value))}>{entries.slice(1).map((x,i)=>
        <option key={x.version} value={i+1}>第 {x.version} 版　{fullDate(x.updated_at)}</option>)}</select>
      {!page.manual&&<span>生成页只展示当时的安全阅读内容</span>}</div>
      <div className="compare">{column(selected,comparison.left,comparison.removed,'历史内容')}{column(current,comparison.right,comparison.added,'当前内容')}</div></>}
  </Modal>
}

export function Transfer({files,choice,batch,model,setModel,close,submit,redo,api,libraryName}){
  const [error,setError]=useState(''),[posting,setPosting]=useState(false)
  const [plan,show]=useState(null),[selected,setSelected]=useState([]),[ack,confirm]=useState(false)
  const [attempt,retry]=useState(0),[chosenIndexOnly,setIndexOnly]=useState(false)
  // Without the batch tier only indexing is offered.
  const indexOnly=chosenIndexOnly||!batch
  useEffect(()=>{
    let active=true,ticket
    const form=new FormData()
    const included=[], problems=[]
    for(const [i,file] of files.entries()){
      let error=''
      if(!file.size)error='文件为空。'
      else if(file.size>12582912)error='超过 12 MiB，请拆分或压缩。'
      else if(!/\.(pdf|docx|xlsx|pptx|txt|md|csv|png|jpe?g)$/i.test(file.name))error='暂不支持这种格式。'
      if(error)problems[i]={index:i,error,name:file.name}
      else{included.push(i);form.append('documents',file)}
    }
    if(!included.length){show({items:problems,ticket:null});return}
    const forget=()=>api('discard-plan',{ticket}).catch(()=>{})
    api('plan',form).then(result=>{
      ticket=result.ticket
      if(!active){forget();return}
      const items=[...problems]
      for(const file of result.items)items[included[file.index]]=file
      setSelected(items.flatMap((f,i)=>f.error?[]:[i]))
      show({...result,items})
    }).catch(e=>{if(active)setError(e.message)})
    return ()=>{active=false;if(ticket)forget()}
  },[files,api,attempt])
  // The display list includes locally rejected files. Only submit() uses server indices.
  const chosen=plan?selected.map(i=>plan.items[i]):[]
  const scanned=chosen.some(f=>f.recognized)
  const parts=chosen.reduce((n,f)=>n+f.parts,0)
  async function start(){
    setPosting(true)
    try{
      const positions=chosen.map(f=>f.index)
      await submit('upload',{ticket:plan.ticket,selected:positions,model,scan_ack:ack,index_only:indexOnly})
      close()
    }
    catch(e){setError(e.message);setPosting(false)}
  }
  return <Modal title={'导入'+libraryName} icon={FileArrowUp} close={()=>{if(!posting)close()}} wide="intake-modal" actions={<>
    <small role="status">{plan?'已选 '+chosen.length+' / '+files.length+' 份'+(parts>chosen.length?'，共 '+parts+' 段':''):'本机解析'}</small>
    <span className="grow"/>
    <button type="button" className="outline" onClick={close} disabled={posting}>取消</button>
    {error?<button type="button" className="primary" onClick={()=>{setError('');show(null);setSelected([]);confirm(false);retry(v=>v+1)}}>重新检查</button>:
      <button type="button" className="primary" disabled={posting||!chosen.length||(scanned&&!ack)} onClick={start}>
        <Sparkle aria-hidden size={16} weight="duotone"/>{posting?'正在提交':indexOnly?'只建立索引':'添加并提炼 Wiki'}</button>}</>}>
    {!plan&&!error&&<div className="checking"><progress aria-label="正在检查原件"/><span>正在解析并定位原文，扫描件会在本机识别…</span></div>}
    <div className="check-files">{(plan?.items||files).map((f,i)=>
      <label key={i} className={'intake-file'+(f.error?' blocked':'')}>
        <input type="checkbox" disabled={!plan||!!f.error||posting} checked={selected.includes(i)} aria-label={'导入 '+f.name}
          onChange={e=>{const enabled=e.currentTarget.checked;confirm(false)
            setSelected(indexes=>enabled?[...indexes,i].sort((a,b)=>a-b):indexes.filter(n=>n!==i))}}/>
        <DocIcon doc={f} size={25}/>
        <span><b title={f.name}>{f.name}</b><small>{f.error||(!plan?'检查中…':
          f.characters.toLocaleString()+' 字　·　'+f.sections+' 处原文'+(f.parts>1?'　·　分 '+f.parts+' 段提炼':'')+
          (f.recognized?'　·　'+f.recognized+' 页识别稿':''))}</small>
          {f.unread?.length>0&&<small className="warn">未读出：{f.unread.join('、')}</small>}</span>
        {plan&&(f.error?<ReviewPendingIcon size={18} role="img" aria-label="无法导入"/>:<CheckCircle size={18} weight="duotone" role="img" aria-label="通过检查"/>)}
      </label>)}</div>
    {batch&&<div className="pair"><b>处理方式</b><div className="segment method" role="group" aria-label="处理方式">
      <button type="button" aria-pressed={!indexOnly} disabled={posting} onClick={()=>setIndexOnly(false)}>自动提炼 Wiki</button>
      <button type="button" aria-pressed={indexOnly} disabled={posting} onClick={()=>setIndexOnly(true)}>先建索引</button>
    </div></div>}
    {indexOnly?<p className="subtle">{batch?'可搜索原文、在主页查证。之后从「原始文档」选择要提炼的文件。':'建立原文索引后，可搜索原文、在主页查证。'}</p>:
      choice&&<div className="pair"><b>提炼模型</b><Model model={model} change={setModel} disabled={posting} label="Wiki 提炼模型"/></div>}
    {!indexOnly&&parts>1&&<p className="batch-advice">本机将逐段提炼，长文可能需要几十分钟。急用时可先建索引。</p>}
    <p className="subtle"><OriginalHashIcon size={16} aria-hidden/>原件和索引保留在本机。选中的文档全部核对通过后才会更新知识库。</p>
    {scanned&&<label className="ack"><input type="checkbox" checked={ack} onChange={e=>confirm(e.target.checked)}/>
      <span>我会对照原图核实。识别文字仅用于检索和定位，不能替代原件。</span></label>}
    {redo&&<p className="caution">从这里继续添加后，原来的后续内容会保留在整库历史中。</p>}
    {error&&<p className="error" role="alert">{error}</p>}
  </Modal>
}

export function Export({close,api,data}){
  const [result,setResult]=useState(null),[error,setError]=useState(''),[waiting,setWaiting]=useState(false)
  const [reader,asReader]=useState(!data.view.pages.length)
  const [previews,setPreviews]=useState(false)
  const hasImages=data.view.documents.some(d=>/\.(pdf|png|jpe?g)$/i.test(d.name))
  async function start(){
    setWaiting(true);setError('')
    try{setResult(await api('export',{reader,previews:reader&&hasImages&&previews}))}catch(e){setError(e.message)}
    finally{setWaiting(false)}
  }
  return <Modal title={result?'已核对导出结果':'导出知识库'} icon={DownloadSimple} close={()=>{if(!waiting)close()}} wide="export-dialog" actions={
    result?<><button type="button" className="outline" onClick={()=>api('show-export').catch(e=>setError(e.message))}>
      <FolderOpen size={17} aria-hidden/>打开文件夹</button><button type="button" onClick={close} className="primary">完成</button></>:
    <><span className="grow"/>
      <button type="button" disabled={waiting} className="primary" onClick={start}>{waiting?'正在校验…':'导出到本机'}</button></>}>
    {result ? <>
      <p>{result.reader?<b>已导出 {result.count?result.count+' 篇知识页和 ':''}{result.files} 份文档的文字。</b>:
        <b>{result.count} 篇 Markdown、{result.types} 份类型定义、{result.links} 处双链，已逐个回读。</b>}
        {!!result.unlinked && '有 '+result.unlinked+' 处没有唯一目标，已保留为文字。'}</p>
      {result.previews&&<p className="caution">文件同时包含原页和图片预览，请与原件同样保管。</p>}
      <pre className="folder">{result.folder}</pre>
    </> : <>
      <div className="format-choice" role="group" aria-label="选择导出格式">
        <button type="button" aria-pressed={!reader} disabled={waiting||!data.view.pages.length} onClick={()=>asReader(false)}>
          <DocMdIcon size={28} weight="duotone" aria-hidden/><span><b>Markdown 文件夹</b>
          <small>{data.view.pages.length?'双链、属性与来源摘要可在其他编辑器中使用。':'仅建索引的文件还没有可导出的知识页。'}</small></span></button>
        <button type="button" aria-pressed={reader} disabled={waiting} onClick={()=>asReader(true)}>
          <DocHtmlIcon size={28} weight="duotone" aria-hidden/><span><b>离线阅览文件</b>
          <small>双击 HTML 可搜索、看图谱、查阅原文，无需安装模型。</small></span></button>
      </div>
      {reader&&hasImages&&<label className="ack preview-choice"><input type="checkbox" disabled={waiting} checked={previews}
        onChange={e=>setPreviews(e.currentTarget.checked)}/><span>包含 PDF 原页和图片预览
        <small>可离线核对扫描件。预览会包含图中的全部可见信息。</small></span></label>}
      <p className={reader?'caution':'subtle'}>{reader?'包含归档内容、文档文字、识别稿和已保存笔记。请妥善保管。':
        '包括已归档页面。待核对页仅导出摘录，未生成知识页的原文不在 Markdown 中。'}</p>
      <p className="subtle">不含原始附件、生成草稿、数据库或访问凭据。导出副本不会随整库撤回。</p>
    </>}
    {error&&<p role="alert" className="error">{error}</p>}
  </Modal>
}

export function Tags({tags,all,save,close}){
  const [value,setValue]=useState(tags.join('、'))
  const [error,setError]=useState('')
  async function commit(){
    try{await save(labels(value));close()}catch(e){setError(e.message)}
  }
  return <Modal title="管理标签" icon={Tag} close={close} initial="input" actions={<>
    <button type="button" className="outline" onClick={close}>取消</button>
    <button type="button" className="primary" onClick={commit}>保存标签</button></>}>
    <input aria-label="标签" className="line-input" placeholder="例如“待补件、复核”，用顿号分隔" value={value}
      onChange={e=>setValue(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&!composing(e))commit()}}/>
    <p className="subtle">标签仅用于当前库的整理，不会修改原文或改变查证结论。</p>
    <div className="chips">{all.map(tag=><button type="button" key={tag}
      onClick={()=>setValue([...new Set([...labels(value),tag])].join('、'))}># {tag}</button>)}</div>
    {error&&<div role="alert" className="error">{error}</div>}
  </Modal>
}

export function Appearance({current,save,close,reset}){
  const [values,set]=useState(current)
  const [error,setError]=useState('')
  return <Modal title="阅读与布局" icon={PaintBrush} close={close} actions={<>
    <button type="button" className="outline" onClick={reset}>重置分栏宽度</button>
    <span className="grow"/><button type="button" className="primary" onClick={async()=>{
      try{await save(values);close()}catch(e){setError(e.message)}
    }}>应用</button></>}>
    <div className="pair"><b>主题</b><div className="segment">{[['system','系统'],['light','浅色'],['hybrid','混合'],['dark','深色']].map(([key,name])=>
      <button key={key} type="button" aria-pressed={key===values.scheme} onClick={()=>set({...values,scheme:key})}>{name}</button>)}</div></div>
    <div className="pair"><label htmlFor="font">正文字号　{values.font}</label>
      <input id="font" type="range" min="14" max="18" step="1" value={values.font} onChange={e=>set({...values,font:Number(e.target.value)})}/></div>
    <div className="pair"><label htmlFor="compact">使用紧凑条目列表</label>
      <input id="compact" type="checkbox" checked={values.compact} onChange={e=>set({...values,compact:e.target.checked})}/></div>
    <p className="subtle">拖动分栏边界调整宽度。聚焦边界后可按左右方向键，双击恢复初始宽度。</p>
    {error&&<div role="alert" className="error">{error}</div>}
  </Modal>
}

export function Properties({current,save,close}){
  const [pairs,setPairs]=useState(Object.keys(current).length?Object.entries(current):[['','']])
  const [error,setError]=useState('')
  const update=(i,j,text)=>setPairs(old=>old.map((pair,n)=>n===i?pair.map((v,k)=>j===k?text:v):pair))
  async function commit(){
    const values=pairs.filter(([k,v])=>k.trim()||v.trim()).map(([k,v])=>[k.trim(),v.trim()])
    if(values.some(([k,v])=>!k||!v)||new Set(values.map(([k])=>k)).size!==values.length){
      setError('请填写每项的名称和内容。属性名称不能重复。')
      return
    }
    try{await save(Object.fromEntries(values));close()}catch(e){setError(e.message)}
  }
  return <Modal icon={SlidersHorizontal} title="自定义属性" initial="input" close={close} actions={<>
    <button type="button" className="outline" onClick={close}>取消</button>
    <button type="button" className="primary" onClick={commit}>保存属性</button></>}>
    <p className="subtle">为条目添加备注。自定义属性可搜索，导出时带“备注”前缀。</p>
    {pairs.map(([k,v],i)=><div className="attribute-input" key={i}>
      <input value={k} maxLength={24} className="line-input" placeholder="如 资料批次" aria-label={'属性名 '+(i+1)} onChange={e=>update(i,0,e.target.value)}/>
      <input value={v} maxLength={200} className="line-input" placeholder="属性值" aria-label={'属性值 '+(i+1)} onChange={e=>update(i,1,e.target.value)}/>
      <IconButton label="移除此属性" icon={X} onClick={()=>setPairs(old=>old.filter((_,n)=>n!==i))}/></div>)}
    {pairs.length<12&&<button className="text-button" type="button" onClick={()=>setPairs([...pairs,['','']])}><Plus size={14} aria-hidden/>添加一项</button>}
    {error&&<div role="alert" className="error">{error}</div>}
  </Modal>
}
