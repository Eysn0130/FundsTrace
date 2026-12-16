import React, {useEffect, useState, useSyncExternalStore} from 'react'
import {createRoot} from 'react-dom/client'
import {flushSync} from 'react-dom'

let request, preferences=null, queued=Promise.resolve()
const listeners=new Set()
const subscribe=listener=>{listeners.add(listener);return ()=>listeners.delete(listener)}
export const useReading=initial=>useSyncExternalStore(subscribe,()=>preferences)||initial
export const openReading=()=>window.FundsAppearance.openSettings('knowledge')

// Reading preferences are shared by the host settings and list header. The
// window-scoped endpoint returns no case data, even when there is no open case.
export function changeReading(patch){
  const op=queued.then(()=>request(patch)).then(value=>{
    preferences=value
    listeners.forEach(fn=>fn())
  })
  queued=op.catch(()=>{})
  return op
}

function Settings(){
  const [error,setError]=useState(''),[saving,setSaving]=useState(false)
  const prefs=useReading(null)
  useEffect(()=>{changeReading(undefined).catch(e=>setError(e.message))},[])
  const update=async patch=>{
    setError('');setSaving(true)
    try{await changeReading(patch)}catch(e){setError(e.message)}
    finally{setSaving(false)}
  }
  return <div>
    {error&&<p className="fta-status" data-error="true" role="alert">{error}</p>}
    {!prefs&&!error&&<p role="status">正在读取设置…</p>}
    {prefs&&<>
      <h4 className="fta-group-title">阅读与布局</h4>
      <div className="ft-native-settings"><label className="ft-pref-row"><span className="ft-pref-text">
        <strong>正文字号</strong><small>颜色与主题跟随循迹的外观设置。</small></span>
        <select data-kb-font="" value={prefs.font} disabled={saving} aria-label="正文字号"
          onChange={e=>update({font:Number(e.target.value)})}>
          {[14,15,16,17,18].map(n=><option value={n} key={n}>{n} 像素</option>)}
        </select>
      </label></div>
      <label className="fta-visual-row fta-material"><span className="ft-pref-text">
        <strong>紧凑列表</strong><small>隐藏条目摘要，留出更多浏览空间。</small></span>
        <input data-kb-compact="" type="checkbox" role="switch" aria-label="紧凑列表" disabled={saving}
          checked={prefs.compact} onChange={e=>update({compact:e.target.checked})}/>
      </label>
      <label className="fta-visual-row fta-material"><span className="ft-pref-text">
        <strong>加宽正文</strong><small>让长表格与宽屏上的正文使用更多横向空间。</small></span>
        <input data-kb-wide="" aria-label="加宽正文" type="checkbox" role="switch" disabled={saving}
          checked={prefs.wide} onChange={e=>update({wide:e.target.checked})}/>
      </label>
      <div className="fta-visual-row"><span className="ft-pref-text"><strong>分栏宽度</strong>
        <small>拖动边界调整，双击可单独复位。</small></span>
        <button type="button" disabled={saving||!Object.keys(prefs.widths).length} onClick={()=>update({widths:{}})}>恢复默认宽度</button>
      </div>
      <h4 className="fta-group-title" style={{marginTop:'var(--space-24)'}}>文档处理</h4>
      {prefs.choice&&<div className="ft-native-settings"><label className="ft-pref-row"><span className="ft-pref-text"><strong>文档提炼模型</strong>
        <small>用于新导入的资料。问答模型在主页会话中选择。</small></span>
        <select data-kb-model="" value={prefs.model} disabled={saving} aria-label="文档提炼模型" onChange={e=>update({model:e.target.value})}>
          <option value="9b">Qwen3.5 · 9B</option><option value="4b">循迹 · 4B</option></select>
      </label></div>}
      <div className="fta-visual-row"><span className="ft-pref-text"><strong>资料与网络</strong>
        <small>本案库和通用库分别存储。在主页模型菜单选择查询范围，文档解析、提炼和查证均在本机完成。</small></span></div>
    </>}
  </div>
}

export function installSettings(call){
  request=call
  window.FundsKnowledgeSettings=Object.freeze({mount(seat){
    const root=createRoot(seat)
    flushSync(()=>root.render(<Settings/>))
    return ()=>root.unmount()
  },
  // The host settings search. The model row is listed only once the service has offered a model.
  searchEntries(){
    return [['knowledge','正文字号','[data-kb-font]','字体 阅读 排版'],['knowledge','紧凑列表','[data-kb-compact]','摘要 条目'],
      ['knowledge','加宽正文','[data-kb-wide]','页面 分栏 阅读宽度'],
      ...(preferences?.choice?[['knowledge','文档提炼模型','[data-kb-model]','Wiki 知识库 本机']]:[])]
  }})
}
