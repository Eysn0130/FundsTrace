import {historyAvailable,openTranscript,mountHistoryWorkspaces} from './session-history.js';
import {mountArchives} from './archived-conversations.js';
import {openGlobalSearch} from './agent-global-search.js';
window.FundsSessionHistory={mountHistoryWorkspaces,mountArchives,historyAvailable};
if(historyAvailable()&&!location.pathname.startsWith('/synthetic/')){
  const rail=document.querySelector('#appRail'),button=document.createElement('button');
  button.type='button';button.setAttribute('aria-label','全局搜索');button.title='全局搜索';button.setAttribute('aria-haspopup','dialog');
  const glyph=document.createElement('span');glyph.className='app-rail-glyph';glyph.setAttribute('aria-hidden','true');
  glyph.innerHTML='<svg viewBox="0 0 24 24" focusable="false"><use href="/static/ui-icons/rail-navigation.svg#search"></use></svg><svg class="app-rail-solid" viewBox="0 0 24 24" focusable="false"><use href="/static/ui-icons/rail-navigation.svg#search-solid"></use></svg>';
  button.append(glyph);
  rail?.querySelector('.rail-spacer')?.before(button);
  const cases=()=>Array.from(document.querySelector('#caseSelect').options).filter(o=>o.value&&!o.disabled).map(o=>[o.value,o.text]);
  let intent=0;
  const open=()=>{
    if(document.querySelector('.ft-global-search[open]'))return;
    ++intent;openGlobalSearch({caseList:cases,restore:()=>button.focus(),async openTarget(hit){
      const stamp=++intent;
      const before=caseContext(),switching=String(before.caseId)!==hit.caseId,gen=before.generation+(switching?1:0);
      const current=()=>stamp===intent&&String(caseContext().caseId)===hit.caseId&&caseContext().generation===gen;
      try{
        if(!cases().some(([id])=>id===hit.caseId))return false;
        if(switching&&!await openManagedCase(hit.caseId,before)||!current())return false;
        if(hit.history)return await openTranscript(hit,{current,validView:()=>String(caseContext().caseId)===hit.caseId&&caseContext().generation===gen,restore:()=>button.focus()});
        if(hit.canvasId!=null&&String(caseContext().canvasId)!==hit.canvasId){
          const c=document.querySelector('#canvasSel');
          if(c.disabled||!Array.from(c.options).some(o=>o.value===hit.canvasId&&!o.disabled))return false;
          c.value=hit.canvasId;await c.onchange({target:c});
          if(!current()||String(caseContext().canvasId)!==hit.canvasId)return false;
        }
        if(!await window.FundsAppNavigation.showHomeAndWait()||!current())return false;
        if(hit.batchId){
          document.querySelector('#workspace').fundsWorkspaceShell?.setSidebarCollapsed(false);await switchTab('batches');
          if(!current())return false;
          const b=document.querySelector('#batchList [data-batch-id="'+CSS.escape(hit.batchId)+'"] button');
          if(!b)throw Error();b.focus();
        }
        return true;
      }catch{if(stamp===intent)toast('搜索结果已不可用，请重新搜索。','warn');return false}
    }});
  };
  button.onclick=open;window.FundsSessionHistory.open=open;
}
