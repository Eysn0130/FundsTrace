'use strict';
// A G6 point has a single owner even when two captions share the same
// position. Enumerate the measured visible text independently of that
// pick. Open the real drawer for the explicitly chosen, still-current item.
window.createCanvasCaptionList=placement=>{
  const make=(parent,tag,text,kind)=>{
    const el=document.createElement(tag);
    if (text!==undefined) el.textContent=text;
    if (kind) el.className=kind;
    parent?.append(el);
    return el;
  };
  const button=(parent,name,action)=>{
    const b=make(parent,'button',name,'btn');
    b.type='button';
    b.onclick=action;
    return b;
  };
  make(document.head,'style',`
    #labCaptionActions{display:grid;gap:3px;align-content:center;flex:none}
    #labCaptionActions>.btn{min-height:28px;height:28px;padding:2px 9px;font-size:12px}
    #labCaptions{inset:0;margin:auto;width:min(43rem,94vw);max-width:96vw;
      height:min(43rem,90dvh);max-height:94dvh;padding:0;
      border:1px solid var(--border);border-radius:var(--dialog-radius);
      background:var(--surface);color:var(--text-primary);font:inherit;line-height:1.5}
    #labCaptions:modal{display:grid;grid-template-rows:auto auto minmax(0,1fr) auto;
      overflow:hidden;overscroll-behavior:contain}
    #labCaptions::backdrop{background:rgb(0 0 0 / .54);overflow:hidden;overscroll-behavior:contain}
    #labCaptions :is(header,footer,.cap-search){display:flex;align-items:center;
      gap:10px;justify-content:space-between;flex-wrap:wrap;padding:12px 18px}
    #labCaptions :is(header,footer){background:var(--surface-raised)}
    #labCaptions h2{font-size:17px;margin:0}
    #labCaptions input{flex:1;min-width:8rem;height:34px}
    #labCaptions .btn{min-height:34px;flex:none}
    #labCaptions ol{list-style:none;overflow:auto;overscroll-behavior:contain;
      scrollbar-gutter:stable;border-block:1px solid var(--border)}
    #labCaptions li{display:flex;gap:16px;align-items:center;justify-content:space-between;
      padding:12px 18px;border-bottom:1px solid var(--border)}
    #labCaptions li>div{min-width:0;overflow-wrap:anywhere;white-space:pre-wrap;font-size:15px}
    #labCaptions small{display:block;margin-bottom:4px;color:var(--muted);font-size:13px}
    #labCaptions :focus-visible{outline:2px solid var(--accent);outline-offset:2px}
  `);
  const actions=make(null,'span');
  actions.id='labCaptionActions';
  actions.append(placement);
  const trigger=button(actions,'视区标注',open);
  trigger.id='labOpenCaptions';
  trigger.setAttribute('aria-haspopup','dialog');
  const dialog=make(document.body,'dialog');
  dialog.id='labCaptions';
  const head=make(dialog,'header');
  const title=make(head,'h2','视区标注');
  title.id='labCaptionsTitle';
  dialog.setAttribute('aria-labelledby',title.id);
  button(head,'关闭',()=>finish(session));
  const search=make(dialog,'label','筛选','cap-search');
  const input=make(search,'input');
  input.type='search';input.autofocus=true;input.placeholder='账号、关系或标注文字';
  const list=make(dialog,'ol');
  list.setAttribute('aria-label','当前画面内的账户与关系标注');
  const foot=make(dialog,'footer');
  const previous=button(foot,'上一页',()=>move(-1));
  const count=make(foot,'output');
  const next=button(foot,'下一页',()=>move(1));
  const pageSize=50;
  let session=null;
  const events=['viewportchange','beforechangedata','beforelayout','beforeupdateitem','beforeremoveitem','beforeadditem'];
  const matrix=g=>JSON.stringify(g.get('group')?.getMatrix?.()||null);
  const available=(g,v)=>g && !g.destroyed && v?.index && state.graphInited &&
    !state.firstScreen && !state.graphLoading && !state.screenRefreshRequired && !state.screenFailed &&
    !v.exportDepth && !v.movingArcs && !v.surfacePan && !v.previewAccounts?.size && !layoutJob &&
    !document.hidden && !document.getElementById('drawer').classList.contains('open') &&
    graphCameraInteractionAllowed();
  function finish(s,notice) {
    if (!s || s!==session) return;
    session=null;
    s.scope.abort();s.stop?.();
    if (!s.g.destroyed) for (const name of events) s.g.off(name,s.cancel);
    dialog.close();
    list.replaceChildren();input.value='';count.textContent='';
    s.rows.length=0;s.matches=[];
    if (notice) toast('视图已变化，请重新打开视区标注');
  }
  dialog.addEventListener('close',()=>{if (!dialog.open) finish(session);});
  function ensure(s) {
    if (s && session===s && dialog.open && s.current()) return true;
    finish(s,true);
    return false;
  }
  function read(g,item,edge,key) {
    if (!item || item.destroyed) throw Error('retired item');
    if (item.getContainer().get('visible')===false) return null;
    const shape=labelShapes(item).find(s=>s.get('name')==='text-shape' && s.get('visible')!==false);
    const text=shape?.attr('text');
    if (!text) return null;
    const b=shape.getCanvasBBox(),w=g.getWidth(),h=g.getHeight();
    if (!b || ![b.minX,b.maxX,b.minY,b.maxY].every(Number.isFinite)) throw Error('invalid bounds');
    if (b.minX>=w || b.minY>=h || b.maxX<=0 || b.maxY<=0) return null;
    const m=item.getModel();
    if (m.fundsLabel!==text || (edge?edgeKey(m):m.id)!==key) throw Error('unbound label');
    const clipped=b.minX<0 || b.minY<0 || b.maxX>w || b.maxY>h;
    const name=edge?'关系 · '+m.source+' → '+m.target:'账户 · '+m.id;
    return {edge,key,item,data:m.data,text,name,clipped,x:b.minX,y:b.minY};
  }
  function select(s,row,button) {
    if (!button.isConnected || !list.contains(button) || !ensure(s)) return;
    const {key,edge,item}=row;
    const latest=(edge?s.edges:s.nodes).get(key);
    if (latest!==item) return finish(s,true);
    let actual;
    try {actual=read(s.g,item,edge,key);} catch {return finish(s,true);}
    if (!actual || ['text','data','name','x','y','clipped'].some(k=>actual[k]!==row[k]))
      return finish(s,true);
    finish(s);
    if (!s.current()) return;
    if (edge) void showEdgeDrawer(item.getModel(),item);
    else void showNodeDrawer(key,item);
  }
  function render(s,n) {
    if (!ensure(s)) return;
    const total=s.matches.length,from=Math.max(0,Math.min(n,Math.max(0,total-1)));
    s.offset=from-from%pageSize;
    const block=document.createDocumentFragment();
    for (const row of s.matches.slice(s.offset,s.offset+pageSize)) {
      const li=make(block,'li'),entry=make(li,'div');
      make(entry,'small',row.name+(row.clipped?' · 边界处':''));
      make(entry,'span',row.text);
      const b=button(li,'查看详情',()=>select(s,row,b));
      b.setAttribute('aria-label','查看详情 · '+row.name);
    }
    list.replaceChildren(block);list.scrollTop=0;
    previous.disabled=!s.offset;
    next.disabled=s.offset+pageSize>=total;
    count.textContent=total?
      (s.offset+1)+'–'+Math.min(s.offset+pageSize,total)+' / '+total+' 项':'无匹配标注';
  }
  function move(step) {
    const s=session;
    if (!s?.ready) return;
    render(s,s.offset+step*pageSize);
    const press=step>0?next:previous;
    if (press.disabled && session===s) (step>0?previous:next).focus();
  }
  function filter(s) {
    const term=input.value.trim().toLowerCase();
    s.matches=term?s.rows.filter(row=>row.search.includes(term)):s.rows;
    render(s,0);
  }
  input.oninput=()=>{if (session?.ready) filter(session);};
  async function open() {
    const g=state.graph,v=state.graphView,p=state.lastGraph;
    if (session || !available(g,v) || !p?.analysis_revision || !p.membership_digest)
      return toast('请先关闭详情并等待画布就绪');
    const membership=FundsCanvasEditor.membership;
    const token=membership.snapshot().bindingToken;
    const context=caseContext(),revision=v.revision,index=v.index,full=v.fullIndex,tracked=state.tracked;
    const width=g.getWidth(),height=g.getHeight();
    const nodes=v.nodeItems,edges=v.edgeItems,view=matrix(g);
    const digest=p.membership_digest,analysis=p.analysis_revision,resolution=p.resolution_revision;
    const current=()=>isCurrentCase(context) && g===state.graph && v===state.graphView &&
      v.revision===revision && v.index===index && v.fullIndex===full && v.nodeItems===nodes && v.edgeItems===edges &&
      !membership.awaitingGraph && !g.destroyed && width===g.getWidth() && height===g.getHeight() &&
      p===state.lastGraph && p.membership_digest===digest && p.analysis_revision===analysis &&
      p.resolution_revision===resolution && tracked===state.tracked && available(g,v) && view===matrix(g);
    const s=session={g,nodes,edges,current,rows:[],scope:new AbortController(),ready:false};
    s.cancel=()=>finish(s);
    count.textContent='正在读取当前标注…';
    previous.disabled=next.disabled=true;
    list.setAttribute('aria-busy','true');
    try {
      dialog.showModal();
      for (const name of events) g.on(name,s.cancel);
      for (const name of ['funds:feedback-binding','pagehide','resize'])
        window.addEventListener(name,s.cancel,{signal:s.scope.signal});
      s.stop=membership.subscribe(status=>{
        if (status.bindingToken!==token || status.busy || status.pendingIds.length || !current()) finish(s);
      });
      if (session!==s) {s.stop();return;}
      // Page from the original item maps. The index is only a broad phase,
      // and includes caption and through-edge bounds. Use actual text boxes.
      const local=v.clipIndex?.query(graphViewportRect(),8);
      let last=performance.now();
      for (const [edge,map,keys] of [[false,nodes,local?.nodeIds],[true,edges,local?.edgeKeys]]) {
        for (const key of keys || map.keys()) {
          if (performance.now()-last>=8) {
            await scheduler.yield();
            if (!ensure(s)) return;
            last=performance.now();
          }
          const row=read(g,map.get(key),edge,key);
          if (!row) continue;
          row.search=(row.name+'\n'+row.text).toLowerCase();
          s.rows.push(row);
        }
      }
      if (!ensure(s)) return;
      s.rows.sort((a,b)=>a.y-b.y || a.x-b.x || Number(a.edge)-Number(b.edge) ||
        (a.key<b.key?-1:a.key>b.key?1:0));
      s.ready=true;filter(s);
      list.setAttribute('aria-busy','false');
    } catch {
      finish(s,true);
    }
  }
  return actions;
};
