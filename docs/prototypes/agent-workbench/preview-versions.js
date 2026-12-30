import {documentFooter} from './document-footer.js';
// Keep the actual preview inputs, scoped to a single live tab. Moving the
// cursor never changes its resource address or writes the working file.
export function versionViews(ctx,{createElement, useLayoutEffect, useRef, useState},lifetime,explain) {
  const histories = new Map();
  const supported = /\.(?:docx?|pptx?|xlsx?|csv|tsv|md|markdown|html?|png|jpe?g|webp|gif|bmp|svg|pdf|txt|log|xml|json|css|ya?ml)$/i;

  const editable=/\.(docx|xlsx|pptx|md|markdown|html?|csv|tsv|txt|json|log|xml|css|ya?ml)$/i;
  async function request(resource,action,options,signal) {
    const match=/^dsh-resource:\/\/file\/session\/[^/]+\/(.+)$/.exec(resource);
    if (!match) return {};
    try {
      const id=decodeURIComponent(match[1]);
      const response=await fetch('/__agent/outputs/'+action,{
        method:'POST',headers:{'Content-Type':'application/json'},signal,
        body:JSON.stringify({id,binding:location.pathname,...options}),
      });
      if(response.headers.get('content-type')==='application/octet-stream'){
        const data=await response.arrayBuffer();
        const length=new DataView(data).getUint32(0,true);
        const status=JSON.parse(new TextDecoder().decode(new Uint8Array(data,4,length)));
        return {...status,pixels:new Uint8ClampedArray(data,4+length)};
      }
      return await response.json();
    } catch { return {error:'unavailable'}; }
  }
  function notify(title, severity='warning') {
    const host=window.parent;
    host.FundsFeedback?.notify({scope:host.caseContext(),title,severity});
  }

  function toolbar(resource) {
    const bar = document.createElement('div');
    bar.className = 'ft-document-versions';
    bar.setAttribute('role','toolbar');
    bar.setAttribute('aria-label','文件版本');
    const labels=['上一版','下一版','保存'];
    if(editable.test(resource))labels.push('编辑文件');
    const buttons = labels.map((label,index) => {
      const button = document.createElement('button');
      button.type='button';
      explain(button);
      button.setAttribute('aria-label',label);
      button.tabIndex = index ? -1 : 0;
      bar.append(button);
      return button;
    });
    bar.onkeydown = event => {
      const index=buttons.indexOf(event.target);
      const n=buttons.length;
      const next={ArrowLeft:(index+n-1)%n,ArrowRight:(index+1)%n,Home:0,End:n-1}[event.key];
      if (next===undefined || event.metaKey || event.altKey || event.ctrlKey) return;
      event.stopPropagation();
      event.preventDefault();
      buttons[index].tabIndex=-1;
      buttons[next].tabIndex=0;
      buttons[next].focus();
    };
    return {bar,buttons};
  }

  const budget=64*1024*1024;
  let bytes=0;
  const remove=row=>{ bytes-=row.size; };
  function reserve(size) {
    if (size>budget) return false;
    for (const tab of histories.values()) for (const state of tab.views.values()) {
      while (bytes+size>budget) {
        const i=state.rows.findIndex(row=>row!==state.live && row!==state.cursor);
        if (i<0) break;
        remove(state.rows.splice(i,1)[0]);
        state.redraw?.();
      }
    }
    if (bytes+size>budget) return false;
    bytes+=size;
    return true;
  }
  function release(tab) {
    for (const state of tab.views.values()) {
      state.editor?.close();
      state.rows.forEach(remove);
      state.bar.remove();
    }
    tab.views.clear();
    if (histories.get(tab.id)===tab) histories.delete(tab.id);
  }
  function viewFor(tab,resource,key) {
    let item=histories.get(tab.id);
    if (item && item.resource!==resource) {release(item);item=null;}
    if (!item) {
      item={id:tab.id,resource,signal:tab.signal,views:new Map()};
      histories.set(tab.id,item);
      tab.signal.addEventListener('abort',()=>release(item),{once:true,signal:lifetime});
    }
    if (!item.views.has(key)) item.views.set(key,{rows:[],cursor:null,resource,signal:tab.signal,...toolbar(resource)});
    item.active=item.views.get(key);
    return item.active;
  }
  async function save(state,closing) {
    if(state.editor)return state.editor.finish(closing);
    const selected=state.cursor || state.live;
    if (state.saving || state.loading || !selected) return false;
    state.saving=true;
    state.redraw?.();
    const result=await request(state.resource,'restore-version',{
      base:state.cursor ? state.base : state.live?.snapshot.token,token:selected.snapshot.token,closing,
    },state.signal);
    state.saving=false;
    if (state.signal.aborted || lifetime.aborted) return false;
    if (result.saved) {
      if (!result.unchanged && state.live!==selected) state.restored=selected;
      state.live=selected;
      if (result.token) selected.snapshot=result;
      state.cursor=null;
      notify(result.unchanged ? '文件已保存' : '已保存，原版本已保留','success');
      void window.parent.FundsAgentOutputs?.refresh(true);
    } else if (result.discarded) {
      state.cursor=null;
    } else if (!result.cancelled) {
      notify(result.error==='conflict' ? '文件已更改，请核对最新版本后再保存' :
        result.error==='preserved' ? '文件发生变化，原内容保留在「'+result.backup+'」' :
        result.error==='verify' ? '无法核实保存结果，请检查文件和备份' :
        result.error==='expired' ? '该版本已失效，未能保存' : '未能保存，请检查文件是否可写');
    }
    state.redraw?.();
    return !!(result.saved || result.discarded);
  }
  const right=ctx.sidebarRight,original=right.closeIn;
  let queue=Promise.resolve();
  const pendingView=item=>[...item.views.values()].find(view=>view.cursor || view.saving || view.editor?.dirty || view.editor?.busy);
  const closeIn=(sessionId,id)=>{
    const item=histories.get(id),state=item && pendingView(item);
    if (!state) return original.call(right,sessionId,id);
    if (state.closing || state.saving) return;
    state.closing=true;
    queue=queue.then(async()=>{
      try {
        if (item.signal.aborted || lifetime.aborted || !await save(state,true)) return;
        if (!item.signal.aborted && histories.get(id)===item) original.call(right,sessionId,id);
      } finally {state.closing=false;}
    }).catch(()=>notify('关闭文件失败，请重试'));
  };
  if (typeof original==='function') right.closeIn=closeIn;
  window.FundsEditingFiles=()=>[...histories.values()]
    .filter(item=>[...item.views.values()].some(view=>view.editor || view.saving || view.cursor))
    .map(item=>decodeURIComponent(item.resource.replace(/^dsh-resource:\/\/file\/session\/[^/]+\//,'')));
  window.FundsPendingFileVersion=()=>[...histories.values()].some(pendingView);
  window.FundsConfirmFileClose=async ()=>{
    await queue;
    for (const item of histories.values()) {
      const pending=pendingView(item);
      if (pending && !await save(pending,true)) return false;
    }
    return true;
  };
  lifetime.addEventListener('abort',()=>{
    if (right.closeIn===closeIn) right.closeIn=original;
    delete window.FundsConfirmFileClose;
    delete window.FundsPendingFileVersion;
    delete window.FundsEditingFiles;
    for (const item of histories.values()) release(item);
  },{once:true});

  // The native spreadsheet worker restarts on every limits identity change.
  // Scope the larger cell budget to selected CSVs; leave XLSX, time/byte
  // limits and any non-default host configuration alone.
  const csvLimits = new WeakMap();
  function previewProps(key, props) {
    const {limits,resourceAddress,content}=props;
    if (!key.endsWith('/excel') || limits?.maxCells!==250000 ||
        content.kind!=='bytes' || content.data.byteLength>8*1024*1024 ||
        !/\.csv$/i.test(resourceAddress) ||
        !window.parent.FundsAgentOutputs?.isTransferCSV?.(document,resourceAddress)) return props;
    if (!csvLimits.has(limits)) csvLimits.set(limits,{...limits,maxCells:800000});
    return {...props,limits:csvLimits.get(limits)};
  }
  return function wrap(upstream, key, previewBytes) {
    return function DocumentView(props) {
      const {tab} = props.useTabInfo();
      const holder=useRef(null), observed=useRef(null);
      const [tick,update]=useState(0);
      const {content,resourceAddress}=props;
      const meta=props.useResource(resourceAddress);
      const enabled=supported.test(resourceAddress) && !!window.frameElement?.matches('.op-frame:not(.op-tools)');
      const source=content.kind==='bytes' ? content.data : content.pages;
      const item=histories.get(tab.id);
      const history=item?.resource===resourceAddress ? item.views.get(key) : null;
      const cursor=history?.cursor;
      const displayed=cursor?.content ?? history?.restored?.content ?? content;
      const footer=useRef(null);
      useLayoutEffect(()=>{
        if(!enabled || !/\.(docx?|pptx?|pdf)$/i.test(resourceAddress))return;
        footer.current=documentFooter(holder.current,/\.docx?$/i.test(resourceAddress));
        return ()=>{footer.current.close();footer.current=null;};
      },[enabled,resourceAddress]);
      useLayoutEffect(()=>{
        const node=holder.current;
        if (displayed.kind==='bytes') previewBytes.set(node,displayed.data);
        if (!enabled) return;
        const file=node.closest('[data-textpreview-url]');
        const path=file?.querySelector('[data-textpreview-path]');
        if (!path) return;
        const state=viewFor(tab,resourceAddress,key);
        const {rows,bar,buttons}=state;
        if (!bar.isConnected) path.before(bar);
        state.redraw=()=>update(n=>n+1);
        if (observed.current!==source && meta.status==='live') {
          observed.current=source;
          const read=state.read={};
          const size=content.kind==='bytes' ? source.byteLength : content.text.length*2;
          const complete=content.kind==='bytes' || content.eof;
          state.loading=true;
          const capture=complete && size<=budget ? request(resourceAddress,'version',{version:meta.value.version},tab.signal) : Promise.resolve({});
          capture.then(snapshot=>{
            if (tab.signal.aborted || lifetime.aborted || state.read!==read) return;
            state.loading=false;
            state.revision=meta.value.version;
            // Matching bytes at a new filesystem revision refresh the token,
            // not the order. A saved earlier view keeps its forward history.
            let found=snapshot.hash && rows.find(r=>r.snapshot.hash===snapshot.hash);
            if (!found && snapshot.token && reserve(size)) {
              found={content,size,snapshot};
              rows.push(found);
              if (rows.length>10) {
                const index=rows.findIndex(row=>row!==state.cursor);
                remove(rows.splice(index,1)[0]);
              }
            }
            if (found) found.snapshot=snapshot;
            state.restored=null;
            state.live=found || null;
            if (!found || state.cursor===found) state.cursor=null;
            state.redraw?.();
          });
        }
        const selected=state.cursor || state.live;
        footer.current?.count(selected?.snapshot.characters);
        const index=rows.indexOf(selected);
        const current=meta.status==='live' && state.revision===meta.value.version;
        const busy=state.loading || state.saving || !current;
        file.toggleAttribute('data-ft-earlier',!!state.cursor);
        buttons[2].toggleAttribute('data-saved',!!selected && !busy && !state.cursor && !state.editor?.dirty);
        buttons.forEach((button,i)=>{
          const disabled=state.editor ? i<2 || state.editor.busy :
            busy || !selected || (i===0 ? index<=0 : i===1 ? index===rows.length-1 : i===3 && !!state.cursor);
          button.setAttribute('aria-disabled',String(!!disabled));
          const label=button.getAttribute('aria-label');
          button.dataset.versionTip=i===2 ? (state.saving ? '正在保存' : !selected || !current ? '此版本暂不能保存' : state.cursor ? '保存所选版本' : '已保存')
            : disabled ? '没有'+label : '查看'+label;
          if(i===3) {
            button.dataset.versionTip=state.editor ? '退出编辑' : state.cursor ? '请先返回已保存版本' : '编辑文件';
            button.setAttribute('aria-pressed',String(!!state.editor));
          }
          if (state.editor && i===2)button.dataset.versionTip=state.editor.dirty?'保存修改':'已保存';
          button.setAttribute('aria-description',button.dataset.versionTip);
          button.onclick=async event=>{
            if (disabled || !event.isTrusted || state.saving || state.loading) return;
            if(i===3){
              if(state.editor){void save(state,true);return;}
              if(pendingView(histories.get(tab.id))){notify('请先完成此文件的版本选择');return;}
              try {
                const {startEditor}=await import('./document-editor.js');
                if(!state.editor && !state.cursor && !tab.signal.aborted && state.live===selected && file.isConnected)
                  await startEditor({state,root:file,request,notify,finish:closing=>save(state,closing)});
              } catch {notify('编辑器暂不可用');}
              return;
            }
            if (i===2) { void save(state,false);return; }
            const pos=rows.indexOf(state.cursor || state.live);
            const next=rows[pos+(i===0?-1:1)];
            if (!next) return;
            const previous=pendingView(histories.get(tab.id));
            if (previous?.saving || previous?.editor) return;
            if (previous && previous!==state) previous.cursor=null;
            if (!state.cursor) state.base=state.live.snapshot.token;
            state.cursor=next===state.live ? null : next;
            state.redraw();
          };
        });
      },[source,cursor,enabled,resourceAddress,tab.signal,meta.status,meta.value?.version,tick]);
      useLayoutEffect(()=>{
        const state=histories.get(tab.id)?.views.get(key);
        const file=holder.current?.closest('[data-textpreview-url]');
        return ()=>{
          if (state) {state.bar.remove();state.redraw=null;}
          file?.removeAttribute('data-ft-earlier');
        };
      },[tab.signal,resourceAddress]);
      return createElement('div',{style:{display:'contents'},'data-ft-byte-body':'',ref:holder},
        createElement(upstream.component,previewProps(key, displayed===content ? props : {...props,content:displayed})));
    };
  };
}
