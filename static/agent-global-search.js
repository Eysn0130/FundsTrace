import {historyAvailable,historyRequest} from "./session-history.js";
const types=[['all','全部'],['chat','聊天'],['image','图像'],['document','文档'],['page','页面'],['project','项目']];
const dateFormat=new Intl.DateTimeFormat('zh-CN',{month:'long',day:'numeric'});
const clean=value=>String(value??'').replace(/\s+/g,' ').trim();
function matchPart(text,query){
  const normalized=clean(text),index=normalized.toLocaleLowerCase().indexOf(query);
  if(index<0)return '';
  const start=Math.max(0,index-24);
  return (start?'…':'')+normalized.slice(start,start+160);
}
function highlight(node,text,query){
  const value=clean(text),i=query?value.toLocaleLowerCase().indexOf(query):-1;
  if(i<0){node.textContent=value;return}
  const mark=document.createElement('mark');mark.textContent=value.slice(i,i+query.length);
  node.append(value.slice(0,i),mark,value.slice(i+query.length));
}

export function openGlobalSearch({caseList,chatRows=()=>[],openTarget,restore}){
  const dialog=document.createElement('dialog');
  dialog.className='ft-global-search';dialog.setAttribute('closedby','any');dialog.setAttribute('aria-label','全局搜索');
  dialog.innerHTML=`<div class="gs-input-row"><input type="text" role="combobox" aria-label="搜索所有案件" aria-autocomplete="list" aria-expanded="true" aria-controls="gs-results" placeholder="搜索…" autocomplete="off" autofocus><button type="button" class="gs-clear" hidden>清除</button><button type="button" class="gs-close" aria-label="关闭搜索"></button></div>
  <div class="gs-filters" hidden><div role="group" aria-label="结果类型"></div><button type="button" class="gs-options" aria-label="搜索选项" aria-expanded="false"></button></div>
  <div class="gs-options-menu" hidden><label><input type="checkbox" name="body" checked>搜索聊天正文</label><label><input type="checkbox" name="archive">包含已归档聊天</label></div>
  <div class="gs-scroll"><div class="gs-recent">最近聊天</div><div id="gs-results" role="listbox" aria-label="搜索结果"></div><p class="gs-status" role="status"></p></div>`;
  document.body.append(dialog);
  const $=s=>dialog.querySelector(s);
  const input=$('[role=combobox]'),clear=$('.gs-clear'),filters=$('.gs-filters'),list=$('#gs-results'),scroller=$('.gs-scroll'),status=$('.gs-status'),menu=$('.gs-options-menu'),options=$('.gs-options');
  const controller=new AbortController(),filesAndPages=[];
  let historyRows=[],historyKey,historyTimer,historyBusy=false,historyFailed=false,historyController;
  function searchHistory(query,body,archived,enabled){
    const key=JSON.stringify([query,body,archived,enabled]);
    if(key===historyKey)return;
    historyKey=key;historyRows=[];historyFailed=false;historyController?.abort();clearTimeout(historyTimer);
    historyBusy=historyAvailable()&&enabled;
    if(!historyBusy)return;
    const request=new AbortController();historyController=request;
    historyTimer=setTimeout(async()=>{
      let cursor;
      try{
        do {
          const page=await historyRequest({op:'search',query,body,archived,cursor},request.signal);
          if(request.signal.aborted||!dialog.open)return;
          historyRows.push(...page.items);historyFailed ||= page.incomplete;cursor=page.next;
          render(true);
        }while(cursor);
      }catch{if(!request.signal.aborted)historyFailed=true}
      finally{if(!request.signal.aborted){historyBusy=false;if(dialog.open)render(true)}}
    },query?120:0);
  }
  let kind='all',entries=[],active=-1,loading=false,started=false,incomplete=false,navigate=false;
  for(const [id,label] of types){
    const button=document.createElement('button');button.type='button';button.textContent=label;button.dataset.type=id;
    button.onclick=()=>{kind=id;render();input.focus()};filters.firstElementChild.append(button);
  }
  async function loadMetadata(cases){
    started=true;loading=true;
    const queue=Array.from(cases.keys());
    async function read(){
      while(queue.length&&!controller.signal.aborted){
        const caseId=queue.shift();
        for(const [resource,type] of [['canvases','page'],['batches','document']]){
          try{
            const response=await fetch('/api/'+resource+'?case_id='+encodeURIComponent(caseId),{signal:controller.signal});
            if(!response.ok)throw Error('unavailable');
            const rows=await response.json();
            if(type==='page')filesAndPages.push({caseId,type,title:'默认画布',canvasId:'0'});
            for(const row of rows){
              filesAndPages.push({caseId,type,title:type==='page'?row.name:row.filename,
                ...(type==='page'?{canvasId:String(row.id)}:{batchId:String(row.id)}),
                stamp:Date.parse(row.updated_at||row.imported_at)||0});
            }
          }catch{if(controller.signal.aborted)return;incomplete=true}
        }
      }
    }
    await Promise.all(Array.from({length:Math.min(3,queue.length)},read));
    loading=false;if(dialog.open)render(true);
  }
  function selectIndex(index,scroll=false){
    active=index;
    for(let i=0;i<list.children.length;i++)list.children[i].setAttribute('aria-selected',String(i===index));
    const selected=list.children[index];
    if(selected){input.setAttribute('aria-activedescendant',selected.id);if(scroll)selected.scrollIntoView({block:'nearest'})}
    else input.removeAttribute('aria-activedescendant');
  }
  function choose(index){
    const row=entries[index];if(!row||navigate)return;
    if(row.history)row.query=input.value;
    navigate=true;dialog.close();
    void openTarget(row).then(opened=>{if(!opened)restore()});
  }
  function makeCaseLabel(title){const note=document.createElement('small');note.textContent=title;note.className='gs-case-label';return note}
  function closeMenu(){menu.hidden=true;options.setAttribute('aria-expanded','false')}
  function render(preserve=false){
    const query=clean(input.value).toLocaleLowerCase(),allowed=new Map(caseList());
    const previous=preserve?entries[active]:null,oldScroll=preserve?scroller.scrollTop:0;
    if(!query){kind='all';closeMenu()}
    filters.hidden=!query;clear.hidden=!input.value;$('.gs-recent').hidden=!!query;
    for(const btn of filters.firstElementChild.children)btn.setAttribute('aria-pressed',String(btn.dataset.type===kind));
    const includeArchived=Boolean(query&&menu.querySelector('[name=archive]').checked);
    searchHistory(query,menu.querySelector('[name=body]').checked,includeArchived,kind==='all'||kind==='chat');
    let rows=chatRows(allowed,includeArchived);
    if(query){
      if(!started)void loadMetadata(allowed);
      rows.push(...filesAndPages.filter(r=>allowed.has(r.caseId)));
      for(const [caseId,title] of allowed)rows.push({caseId,title,type:'project'});
      rows=rows.filter(row=>kind==='all'||row.type===kind).flatMap(row=>{
        let snippet='';
        if(row.type==='chat'&&menu.querySelector('[name=body]').checked){
          for(const part of row.parts||[]){snippet=matchPart(part,query);if(snippet)break}
        }
        if(!matchPart(row.title,query)&&!snippet)return [];
        return [{...row,snippet:snippet||[row.detail,allowed.get(row.caseId)].filter(Boolean).join(' · ')}];
      });
    }else rows=rows.filter(row=>row.type==='chat');
    // A conversation open in a panel is listed once: as its message found in the history, otherwise as the panel's own.
    const open=new Set(rows.filter(r=>r.type==='chat'&&r.harnessId).map(r=>r.caseId+'/'+r.harnessId));
    const durable=historyRows.filter(r=>allowed.has(r.caseId)&&(r.seq!=null||!open.has(r.caseId+'/'+r.sessionId)));
    const backed=new Set(durable.map(r=>r.caseId+'/'+r.sessionId));
    rows=rows.filter(r=>r.type!=='chat'||!backed.has(r.caseId+'/ft-view-'+r.sessionId)&&!backed.has(r.caseId+'/'+r.harnessId));
    rows.push(...durable);
    rows.sort((a,b)=>(b.stamp||0)-(a.stamp||0));
    entries=query?rows:rows.slice(0,6);
    // Identically titled chats in different cases need a visible distinction.
    const firstCase=new Map(),ambiguous=new Set();
    for(const row of entries)if(row.type==='chat'){
      if(firstCase.has(row.title)&&firstCase.get(row.title)!==row.caseId)ambiguous.add(row.title);
      else firstCase.set(row.title,row.caseId);
    }
    list.replaceChildren();
    for(const [index,row] of entries.entries()){
      const item=document.createElement('button');item.type='button';item.tabIndex=-1;item.className='gs-result';item.setAttribute('role','option');item.id='gs-hit-'+index;
      item.dataset.type=row.type;item.title=[allowed.get(row.caseId),row.title].join(' · ');
      const glyph=document.createElement('i');glyph.className='gs-glyph';glyph.setAttribute('aria-hidden','true');
      const copy=document.createElement('span');copy.className='gs-copy';
      const title=document.createElement('span');highlight(title,row.title,query);copy.append(title);item.append(glyph,copy);
      if(query){
        const owner=allowed.get(row.caseId),snippetText=row.snippet&&ambiguous.has(row.title)&&row.snippet!==owner?owner+' · '+row.snippet:row.snippet||owner;
        if(snippetText&&row.title!==snippetText){const sub=document.createElement('small');highlight(sub,snippetText,query);copy.append(sub)}
        if(row.thumbnail?.startsWith('blob:')){const img=document.createElement('img');img.alt='';img.src=row.thumbnail;item.append(img)}
        if(row.stamp){const time=document.createElement('time');time.textContent=dateFormat.format(new Date(row.stamp));item.append(time)}
      }
      if(!query&&ambiguous.has(row.title))item.append(makeCaseLabel(allowed.get(row.caseId)));
      item.onclick=()=>choose(index);item.onpointermove=()=>{if(active!==index)selectIndex(index)};list.append(item);
    }
    const keep=previous?entries.findIndex(r=>r.type===previous.type&&r.caseId===previous.caseId&&r.sessionId===previous.sessionId&&r.canvasId===previous.canvasId&&r.batchId===previous.batchId&&r.seq===previous.seq&&r.messageId===previous.messageId&&r.title===previous.title):-1;
    selectIndex(keep>=0?keep:query&&entries.length?0:-1);
    status.textContent=historyFailed?'部分历史会话暂时无法读取':incomplete&&query?'部分案件的资料暂时无法读取':entries.length?'':(loading||historyBusy)?'正在搜索…':query?'没有匹配结果':'暂无最近聊天';
    scroller.scrollTop=oldScroll;
  }
  input.oninput=()=>render();
  clear.onclick=()=>{input.value='';render();input.focus()};
  $('.gs-close').onclick=()=>dialog.close();
  options.onclick=()=>{menu.hidden=!menu.hidden;options.setAttribute('aria-expanded',String(!menu.hidden));if(!menu.hidden)menu.querySelector('input').focus()};
  menu.onchange=()=>{closeMenu();render();input.focus()};
  dialog.addEventListener('pointerdown',e=>{if(!menu.contains(e.target)&&!options.contains(e.target))closeMenu()});
  dialog.addEventListener('cancel',e=>{if(!menu.hidden){e.preventDefault();closeMenu();options.focus()}});
  input.onkeydown=e=>{
    if(e.isComposing||e.keyCode===229)return;
    if(e.key==='Enter'&&entries.length){e.preventDefault();choose(active<0?0:active)}
    if((e.key==='ArrowDown'||e.key==='ArrowUp')&&entries.length){
      e.preventDefault();selectIndex(e.key==='ArrowDown'?Math.min(active+1,entries.length-1):active<0?entries.length-1:Math.max(0,active-1),true);
    }
  };
  function refreshBindings(){if(dialog.open){historyKey=undefined;render(true)}}
  window.addEventListener('funds:history-workspace',refreshBindings);
  dialog.addEventListener('close',()=>{window.removeEventListener('funds:history-workspace',refreshBindings);controller.abort();historyController?.abort();clearTimeout(historyTimer);dialog.remove();if(!navigate)restore()},{once:true});
  render();dialog.showModal();input.focus();
  return dialog;
}
