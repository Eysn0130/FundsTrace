// The workbench supplies admitted cases. DSH owns durable conversations; the
// source preview also provides its disposable, local examples.
import {historyAvailable,historyRequest,openTranscript} from './session-history.js';

export function mountArchives(seat){
  const make=(tag,text,cls)=>{const e=document.createElement(tag);if(text)e.textContent=text;if(cls)e.className=cls;return e};
  const controls=make('div',null,'ft-archive-controls'),search=make('input'),sort=make('select'),cases=make('select');
  search.type='search';search.placeholder='搜索已归档的会话';search.setAttribute('aria-label',search.placeholder);
  sort.setAttribute('aria-label','排序');sort.add(new Option('最近更新','new'));sort.add(new Option('最早更新','old'));sort.add(new Option('会话名称','title'));
  cases.setAttribute('aria-label','筛选案件');controls.append(search,sort,cases);
  const list=make('div',null,'ft-archive-list');seat.replaceChildren(controls,list);
  const dock=window.agentPreviewDock;
  const lifetime=new AbortController();
  let records=[],caseNames=new Map(),generation=0,disposed=false,readable=false,partial=false;
  function render(){
    if(!readable)return;
    const term=search.value.trim().toLocaleLowerCase();
    const rows=records.filter(r=>caseNames.has(r.caseId)&&(!cases.value||cases.value===r.caseId)&&r.title.toLocaleLowerCase().includes(term));
    rows.sort((a,b)=>sort.value==='title'?a.title.localeCompare(b.title,'zh-CN'):(sort.value==='old'?1:-1)*(a.stamp-b.stamp));
    list.replaceChildren();
    const groups=new Map();
    for(const row of rows){if(!groups.has(row.caseId))groups.set(row.caseId,[]);groups.get(row.caseId).push(row)}
    for(const [caseId,items] of groups){
      const group=make('section'),head=make('h4',caseNames.get(caseId),'ft-archive-group');
      head.append(make('small',items.length+' 个会话'));group.append(head);
      for(const r of items){
        const item=make('div',null,'ft-archive-row'),copy=make('div'),title=make('button',r.title,'ft-archive-title');
        title.type='button';
        title.onclick=async()=>{
          const request=generation;
          const current=()=>!disposed&&readable&&request===generation&&item.isConnected&&!seat.hidden;
          try{
            await openTranscript(r,{anchor:seat,current,validView:current,signal:lifetime.signal,restore:()=>title.focus(),
              ...(r.preview?{readPage:args=>dock.readArchivedPreview(r,args)}:{})});
          }catch{if(current()){let error=copy.querySelector('[role=alert]');if(!error){error=make('small');error.setAttribute('role','alert');copy.append(error)}error.textContent='无法打开会话，请重试。'}}
        };
        copy.append(title);
        if(r.stamp){const time=make('time',new Date(r.stamp).toLocaleString('zh-CN',{year:'numeric',month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'}));copy.append(time)}
        const restore=make('button','取消归档'),remove=make('button','删除','ft-archive-danger');
        async function act(deleting){
          const request=generation;
          if(deleting&&!await window.FundsFeedbackDialogs.confirm({title:'删除会话？',message:'「'+r.title+'」将从会话列表和全局搜索中移除。',accept:'删除',danger:true,scope:caseContext()}))return;
          if(disposed||generation!==request||!item.isConnected)return;
          restore.disabled=remove.disabled=true;
          try{
            if(r.preview)await dock.editArchived(r,deleting);
            else{
              await historyRequest({op:deleting?'removeArchived':'restoreArchived',caseId:r.caseId,sessionId:r.sessionId});
              if(!deleting)dock?.restoreHistoryView?.(r);
            }
            await load();
            if(!disposed)(list.querySelector('button')||search).focus({preventScroll:true});
          }catch{if(!disposed){restore.disabled=remove.disabled=false;item.querySelector('[role=alert]')?.remove();
            const error=make('small','操作未完成，请重试。');error.setAttribute('role','alert');item.append(error)}}
        }
        restore.type=remove.type='button';restore.onclick=()=>act(false);remove.onclick=()=>act(true);
        item.append(copy,restore,remove);group.append(item);
      }
      list.append(group);
    }
    if(!rows.length)list.append(make('p',term||cases.value?'没有符合条件的会话':'暂无已归档的会话','fta-description'));
    if(partial)unread('部分历史会话暂时无法读取');
  }
  function unread(message){
    const line=make('p',message,'fta-description'),retry=make('button','重试');
    line.setAttribute('role','status');retry.type='button';retry.onclick=load;list.append(line,retry);
  }
  async function load(){
    const request=++generation;
    const names=new Map([...document.querySelector('#caseSelect').options].filter(o=>o.value&&!o.disabled).map(o=>[o.value,o.text]));
    readable=false;records=[];caseNames=names;list.replaceChildren();
    const selected=cases.value;cases.replaceChildren(new Option('所有案件',''));for(const [id,name] of names)cases.add(new Option(name,id));
    cases.value=names.has(selected)?selected:'';
    try{
      const found=historyAvailable()?await historyRequest({op:'archived'}):{items:[]},native=found.items;
      if(disposed||generation!==request)return;
      const merged=new Map(native.map(r=>[r.caseId+'/'+r.sessionId,r]));
      for(const r of dock?.archivedRecords?.()||[])merged.set(r.caseId+'/'+r.sessionId,r);
      records=[...merged.values()];partial=found.incomplete===true;
      // Nothing listed because nothing could be read is a failure, not an empty archive.
      if(partial&&!records.length)throw Error('Archive unreadable');
      readable=true;render();
    }catch{
      if(disposed||generation!==request)return;
      list.replaceChildren();unread('无法读取已归档的会话');
    }
  }
  search.oninput=sort.onchange=cases.onchange=render;
  window.addEventListener('funds:archives-changed',load);
  window.addEventListener('funds:feedback-binding',load);
  void load();
  return ()=>{disposed=true;generation++;lifetime.abort();window.removeEventListener('funds:archives-changed',load);window.removeEventListener('funds:feedback-binding',load);seat.replaceChildren()};
}
