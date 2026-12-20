// The knowledge page's entry, served by /api/knowledge/rail.js with this window's token. Small and React-free: it adds
// the navigation button (same structure as the other rail buttons) and registers the page, and loads the full desk
// (desk.js) only after the workbench is ready, when idle, or at once on the first use: opening the page, a citation
// from 知识库查证, the settings tab or a draft check.
import {sourceLink} from './citation.mjs'

// A workbench without the navigation, the page host or the analysis button (an older or broken shell) gets no
// knowledge page: like the empty script served without an engine, the rest of the workbench is untouched.
const nav=window.FundsAppNavigation
const pageHost=document.querySelector('#appPageHost')
const analysis=document.querySelector('#navAnalysis')
if(nav?.registerPage&&nav.show&&pageHost&&analysis)install()

function install(){
  const host=document.createElement('section')
  host.id='knowledgePage'
  host.hidden=true
  host.setAttribute('aria-label','知识库')
  Object.assign(host.style,{position:'absolute',inset:'0'})
  pageHost.append(host)

  const rail=document.createElement('button')
  rail.type='button'
  rail.id='navKnowledge'
  rail.title='知识库'
  rail.setAttribute('aria-label','知识库')
  rail.dataset.navPage='knowledge'
  rail.innerHTML='<span class="app-rail-glyph" aria-hidden="true">'
    +'<svg viewBox="0 0 24 24" focusable="false"><use href="/static/ui-icons/rail-navigation.svg#knowledge"></use></svg>'
    +'<svg class="app-rail-solid" viewBox="0 0 24 24" focusable="false"><use href="/static/ui-icons/rail-navigation.svg#knowledge-solid"></use></svg></span>'
  rail.onclick=()=>nav.show('knowledge')
  analysis.after(rail)

  // The desk fills `handlers` (shown, locate, saveDraft, settings) when it loads.
  const handlers={}
  window.FTKB=Object.freeze({window:'__FTKB_WINDOW__',host,handlers})
  let loading=null
  const script=src=>new Promise((resolve,reject)=>{
    const element=document.createElement('script')
    element.src=src
    element.onload=resolve
    element.onerror=()=>reject(Error('知识库页面未能加载'))
    document.head.append(element)
  })
  // marked (the Markdown reader the desk uses as window.marked) first, then the desk.
  function load(){
    return loading??=script('/static/knowledge/marked.umd.js').then(()=>script('/static/knowledge/desk.js'))
      .catch(error=>{loading=null;throw error})
  }
  const warm=()=>void load().catch(()=>{})
  const idle=()=>window.requestIdleCallback?requestIdleCallback(warm,{timeout:3000}):setTimeout(warm,1000)
  if(window.fundsWorkbenchReady)idle()
  else window.addEventListener('funds-trace:workbench',idle,{once:true})

  let navigation=0
  nav.registerPage('knowledge',{element:host,shown(active){
    const request=++navigation
    if(handlers.shown)return handlers.shown(active)
    if(active)load().then(()=>{
      if(request===navigation&&nav.page==='knowledge')handlers.shown?.(true)
    }).catch(()=>{})
  }})
  // Called in the Agent frame's capture phase: the link is claimed (preventDefault) before anything loads.
  window.FundsKnowledgeLocate=(caseId,event)=>{
    const target=sourceLink(event,window.location.origin)
    if(!target||nav.page!=='home')return
    const context=caseContext(),node=/** @type {Element} */(event.target)
    const doc=node.ownerDocument
    if(String(context.caseId)!==caseId)return
    if(target.legacy){
      window.FundsFeedback.notify({scope:context,severity:'warning',dedupeKey:'knowledge:legacy',title:'旧引文无法核对来源，请重新查证。'})
      return
    }
    const request=++navigation
    load().then(()=>{
      if(request===navigation&&isCurrentCase(context,false)&&node.isConnected&&doc.defaultView?.document===doc)
        handlers.locate?.(caseId,target)
    }).catch(()=>{})
  }
  // Nothing can be unsaved before the desk has loaded.
  window.FundsKnowledgeSaveDraft=async()=>handlers.saveDraft?handlers.saveDraft():true
  window.FundsKnowledgeSettings=Object.freeze({
    mount(seat){
      let off=null,gone=false
      load().then(()=>{if(!gone)off=handlers.settings.mount(seat)}).catch(()=>{})
      return ()=>{gone=true;off?.()}
    },
    searchEntries(){
      return handlers.settings?.searchEntries()||[['knowledge','正文字号','[data-kb-font]','字体 阅读 排版'],
        ['knowledge','紧凑列表','[data-kb-compact]','摘要 条目'],['knowledge','加宽正文','[data-kb-wide]','页面 分栏 阅读宽度']]
    }
  })
}
