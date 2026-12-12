const endpoint=document.querySelector('meta[name=funds-session-history]')?.content;
const desktop=window.FundsDesktopHarnessSettings;
const bindingEvents=typeof BroadcastChannel==='function'?new BroadcastChannel('funds-history-workspaces'):null;
const revisions=new Map();
function bindingChanged(caseId){
  if(typeof caseId!=='string'||!/^\d+$/.test(caseId))return;
  revisions.set(caseId,1+(revisions.get(caseId)||0));
  window.dispatchEvent(new CustomEvent('funds:history-workspace',{detail:caseId}));
  window.dispatchEvent(new Event('funds:archives-changed'));
}
if(bindingEvents)bindingEvents.onmessage=event=>{
  bindingChanged(event.data);
};
export function historyAvailable(){return Boolean(desktop?.history||endpoint)}
export async function historyRequest(action,signal){
  if(signal?.aborted)throw new DOMException('Aborted','AbortError');
  let result;
  if(desktop?.history)result=await desktop.history(action);
  else{
    if(!endpoint)throw Error('会话历史不可用');
    const r=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(action),signal,cache:'no-store'});
    if(!r.ok)throw Error('会话历史不可用');
    result=await r.json();
  }
  if(['link','unlink','archive','restoreArchived','remove','removeArchived','removeLive'].includes(action.op)){
    bindingChanged(action.caseId);bindingEvents?.postMessage(action.caseId);
  }
  return result;
}
const make=(tag,content,cls)=>{const e=document.createElement(tag);if(content!=null)e.textContent=content;if(cls)e.className=cls;return e};
let disposeTranscript;
export async function openTranscript(hit,{anchor=document.querySelector('#appShell'),current,validView=current,restore,readPage=historyRequest,signal}){
  const request={op:'read',caseId:hit.caseId,sessionId:hit.sessionId,messageId:hit.messageId,seq:hit.seq};
  const revision=revisions.get(hit.caseId);
  const page=await readPage(request);
  if(!current()||revisions.get(hit.caseId)!==revision)return false;
  disposeTranscript?.();
  const panel=make('section',null,'ft-history-transcript');panel.dataset.sessionId=page.id;
  panel.setAttribute('aria-label','历史会话');panel.dataset.caseId=hit.caseId;
  const head=make('header'),back=make('button','返回'),heading=make('h2',page.title);
  back.type='button';head.append(back,heading);
  const scroller=make('div',null,'ft-history-scroll');panel.append(head,scroller);anchor.append(panel);
  const cleanUp=()=>{signal?.removeEventListener('abort',cleanUp);window.removeEventListener('funds:feedback-binding',check);window.removeEventListener('funds:history-workspace',check);panel.remove();if(disposeTranscript===cleanUp)disposeTranscript=undefined};
  function check(){if(!validView()||revisions.get(hit.caseId)!==revision)cleanUp()}
  signal?.addEventListener('abort',cleanUp,{once:true});
  disposeTranscript=cleanUp;window.addEventListener('funds:feedback-binding',check);window.addEventListener('funds:history-workspace',check);
  back.onclick=()=>{cleanUp();restore?.()};
  panel.onkeydown=e=>{if(e.key==='Escape'){e.preventDefault();back.click()}};
  let start=page.start,end=start+page.messages.length,pending=false;
  function row(m){
    const item=make('article');item.tabIndex=-1;item.dataset.messageId=m.id;item.dataset.seq=m.seq;item.dataset.role=m.role;
    item.setAttribute('aria-label',m.role==='assistant'?'助手消息':'用户消息');
    const body=make('div',m.text,'ft-history-message');
    if(m.id===hit.messageId&&m.seq===hit.seq){
      item.setAttribute('aria-current','true');
      const q=String(hit.query||'').trim().split(/\s+/).filter(Boolean).map(w=>w.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('\\s+');
      const match=q&&new RegExp(q,'iu').exec(m.text);
      if(match){const mark=make('mark',match[0]);body.replaceChildren(m.text.slice(0,match.index),mark,m.text.slice(match.index+match[0].length))}
    }
    item.append(body);return item;
  }
  if(!page.total)scroller.append(make('p','暂无消息'));
  const earlier=make('button','查看更早消息'),later=make('button','查看后续消息'),error=make('p');
  error.setAttribute('role','alert');earlier.type=later.type='button';
  scroller.append(earlier,...page.messages.map(row),later,error);
  function controls(total){earlier.hidden=start===0;later.hidden=end>=total}
  controls(page.total);
  async function more(before){
    if(pending||!validView())return;pending=true;
    const oldStart=start,offset=before?Math.max(0,start-25):end;
    try{
      const next=await readPage({...request,start:offset});
      if(!panel.isConnected||!validView())return;
      const data=before?next.messages.slice(0,oldStart-offset):next.messages;
      const elements=data.map(row);
      if(before){earlier.after(...elements);start=offset}else{later.before(...elements);end+=data.length}
      error.textContent='';controls(next.total);(before?elements.at(-1):elements[0])?.focus();
    }catch{if(panel.isConnected)error.textContent='这部分消息暂时无法读取。'}finally{pending=false}
  }
  earlier.onclick=()=>more(true);later.onclick=()=>more(false);
  const target=scroller.querySelector('[aria-current=true]')||scroller.querySelector('article');
  target?.focus({preventScroll:true});(target?.querySelector('mark')||target)?.scrollIntoView({block:'center'});
  return true;
}

export async function mountHistoryWorkspaces(node,section){
  if(!historyAvailable())return;
  const scope=caseContext(),id=String(scope.caseId),current=()=>node.isConnected&&isCurrentCase(scope,false);
  if(!scope.caseId)return;
  const show=async()=>{
    const {items}=await historyRequest({op:'workspaces',caseId:id});
    if(!current()||!items.length)return;
    const heading=make('h4','历史会话','ft-pref-group');
    const label=document.querySelector('#caseSelect')?.selectedOptions[0]?.textContent||id;
    const rows=items.map(w=>{
      const item=make('div',null,'ft-pref-row'),name=make('span',items.filter(other=>other.title===w.title).length>1?w.title+' · '+w.id:w.title),button=make('button',w.linked?'解除关联':'关联到本案');button.type='button';
      button.onclick=async()=>{
        const verb=w.linked?'解除关联':'关联工作区';
        if(!await section.confirm(verb+'？',w.title+' → '+label,verb)||!current())return;
        button.disabled=true;
        try{await historyRequest({op:w.linked?'unlink':'link',caseId:id,workspaceId:w.id});if(current())await show()}
        catch{if(current()){button.disabled=false;button.title='工作区已变化，请重新打开设置。';toast(button.title,'warn')}}
      };
      item.append(name,button);return item;
    });
    node.replaceChildren(heading,...rows);
  };
  await show().catch(()=>{});
}
