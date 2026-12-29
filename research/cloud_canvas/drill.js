'use strict';
// The event page and the source observation page have different denominators.
// The original review drawer remains responsible for originals and rivals.
(() => {
  const size=50;
  const stats={aborted:0,stale:0,denied:0};
  let current;
  function retire() {
    if (!current) return;
    current.cancel();
    current.root.remove();
    current=null;
  }
  function mount(workspace,edge) {
    retire();
    const graph=state.lastGraph, context=caseContext(), view=state.graphView;
    const revision=graph.analysis_revision, resolution=graph.resolution_revision??null;
    const digest=graph.membership_digest;
    const isBound=()=> (edge?edgeWorkspaceIsCurrent(workspace):nodeWorkspaceIsCurrent(workspace))
      && isCurrentCase(context) && state.lastGraph===graph && view===state.graphView &&
      graph.analysis_revision===revision && (graph.resolution_revision??null)===resolution &&
      graph.membership_digest===digest && !state.graphLoading;
    if (!isBound() || !revision || !digest) return;
    const ids=new Set();
    const add=id=>{
      if (typeof id==='number' && !Number.isSafeInteger(id) || !/^[1-9]\d*$/.test(String(id)))
        throw Error('来源编号不完整');
      ids.add(String(id));
    };
    if (edge) workspace.ids.forEach(add);
    else {
      const index=view.fullIndex;
      for (const key of index.incidentEdges.get(workspace.account)||[])
        index.edgeByKey.get(key).ids.forEach(add);
    }
    if (!ids.size) return;
    const members=Object.freeze([...ids]);
    // Remember only identity, never row data or actions, across event pages.
    // A membership can have several observations per event. The frozen set
    // must be partitioned exactly once when all event pages have arrived.
    const eventPages=new Map(), eventOwner=new Map();
    let eventTotal;
    function checkEvents(value,next) {
      const count=value.total;
      if (value.page!==next || value.size!==size || !Number.isSafeInteger(count) ||
          count<=0 || count>members.length || (eventTotal!=null && count!==eventTotal) ||
          !Array.isArray(value.rows) || value.rows.length!==Math.min(size,count-(next-1)*size) ||
          !value.rows.length) throw Error('分页结果不完整');
      const seen=new Set(), identity=[];
      for (const row of value.rows) {
        const group=row.observation_ids;
        if (!Array.isArray(group) || !group.length ||
            !group.some(id=>String(id)===String(row.id)) ||
            (row.observation_count!=null && row.observation_count!==group.length))
          throw Error('缺少来源编号');
        for (const id of group) {
          const key=String(id);
          if (!ids.has(key) || seen.has(key) || (eventOwner.has(key) && eventOwner.get(key)!==next))
            throw Error('来源集合不一致');
          seen.add(key);
        }
        identity.push([String(row.id),group.map(String).sort()]);
      }
      const previous=eventPages.get(next), signature=JSON.stringify(identity);
      if (previous!==undefined && previous!==signature) throw Error('本页流水已变更');
      if (previous===undefined && eventPages.size+1===Math.ceil(count/size) &&
          eventOwner.size+seen.size!==members.length) throw Error('来源集合不完整');
      return ()=>{
        eventTotal=count;
        for (const key of seen) eventOwner.set(key,next);
        eventPages.set(next,signature);
      };
    }
    const root=document.createElement('section');
    root.id='labLedger';
    root.style.cssText='padding:10px 0;min-width:0;flex:none;background:var(--surface);color:var(--text-primary)';
    root.setAttribute('aria-label','已追踪流水与来源观察');
    if (!edge) root.style.paddingInline='24px';
    root.innerHTML=`<div style="display:flex;gap:6px;flex-wrap:wrap">
      <button class="btn small" data-kind="events">按笔查看</button>
      <button class="btn small" data-kind="observations">来源观察（${members.length} 条）</button>
      <button class="btn small" data-prev aria-label="上一页">上一页</button>
      <button class="btn small" data-next aria-label="下一页">下一页</button></div>
      <p role="status" style="margin:8px 0" aria-live="polite"></p>
      <div tabindex="0" role="region" aria-label="本页明细" style="max-height:32vh;overflow:auto">
      <table class="tbl" style="width:max-content;white-space:nowrap"><thead><tr>
      <th>核对</th><th>来源编号</th><th>时间</th><th>付款账号</th><th>收款账号</th>
      <th>金额</th><th>状态</th><th>摘要</th></tr></thead><tbody></tbody></table></div>`;
    const find=selector=>root.querySelector(selector);
    const body=find('tbody'), status=find('p');
    const ledger=edge && document.querySelector('.edge-ledger');
    const scroll=body.parentElement.parentElement;
    if (edge) ledger.before(root);
    else {
      const identity=document.querySelector('#drawerBody .node-identity');
      if (identity) identity.after(root);
      else document.querySelector('#drawerBody').prepend(root);
    }
    let seq=0, controller, page=1, kind='observations', total=members.length, rows=[];
    function cancel() {
      seq++;
      if (controller) {stats.aborted++;controller.abort();controller=null;}
    }
    const valid=token=>token===seq && isBound() && root.isConnected;
    const verify=(result,bound)=>{
      if (result.analysis_revision!==revision || (result.resolution?.revision??null)!==resolution ||
        ((bound || 'case_id' in result) && String(result.case_id)!==String(context.caseId)) ||
        ((bound || 'canvas_id' in result) && String(result.canvas_id)!==String(context.canvasId||0)) ||
        ((bound || 'membership_digest' in result) && result.membership_digest!==digest))
        throw Error('画布或账本已更新，请重新打开');
    };
    async function read(next=1,mode=kind) {
      if (!isBound()) {if (current?.root===root) retire();return false;}
      if (!Number.isSafeInteger(next) || next<1 || next>Math.ceil(members.length/size) ||
          !['events','observations'].includes(mode)) return false;
      cancel();
      const token=seq, before=performance.now();
      controller=new AbortController();
      const {signal}=controller;
      scroll.setAttribute('aria-busy','true');
      body.replaceChildren();
      rows=[];
      status.textContent='正在读取…';
      if (edge) {
        closeEdgeMenu(false);
        workspace.phase='loading';
        workspace.rows=[];
        document.querySelector('#edgeTbody').replaceChildren();
        document.querySelector('#edgeDisplayed').textContent='';
        syncEdgeWorkspaceControls(workspace);
        ledger.hidden=true;
      }
      try {
        const part=members.slice((next-1)*size,next*size);
        const observation=async (batch)=>{
          const query=new URLSearchParams({case_id:context.caseId,canvas_id:context.canvasId||0,
            ids:batch.join(','),size,page:1,granularity:'observations'});
          const value=await api('/api/flows?'+query,{signal});
          verify(value,true);
          const byId=new Map(value.rows.map(row=>[String(row.id),row]));
          if (value.page!==1 || value.size!==size || value.total!==batch.length ||
              value.rows.length!==batch.length || value.rows.some(row=>
                row.granularity!=='observation' || row.observation_ids?.length!==1 ||
                String(row.id)!==String(row.observation_ids[0])) ||
              batch.some(id=>!byId.has(id))) throw Error('来源集合不完整');
          return batch.map(id=>byId.get(id));
        };
        let result,count,commit;
        if (mode==='observations') {
          result=await observation(part);
          count=members.length;
        } else {
          const value=await api('/api/flows/by-ids',{method:'POST',signal,
            ...jsonOpts({case_id:context.caseId,canvas_id:context.canvasId||0,flow_ids:members,page:next,size})});
          verify(value,false);
          if (!valid(token)) {stats.stale++;return false;}
          commit=checkEvents(value,next);
          // by-ids intentionally makes no canvas claim. Revalidate the
          // membership and analysis snapshot on a canvas-bound read.
          await observation([members[0]]);
          count=value.total;
          result=value.rows;
        }
        if (!valid(token)) {stats.stale++;return false;}
        commit?.();
        page=next;kind=mode;total=count;rows=result;
        scroll.hidden=edge && kind==='events';
        scroll.scrollTop=scroll.scrollLeft=0;
        if (edge) {
          workspace.phase='ready';
          ledger.hidden=!scroll.hidden;
          if (kind==='events') {
            workspace.rows=rows;
            workspace.total=total;
            renderEdgeRows(workspace);
            document.querySelector('#edgeTableScroll').scrollTop=0;
          } else {
            document.querySelector('#edgeDisplayed').textContent='仅显示来源观察，未重新折计';
            syncEdgeWorkspaceControls(workspace);
          }
        }
        if (!scroll.hidden) for (const row of rows) {
          const tr=body.insertRow();
          tr.dataset.flow=String(row.id);
          const button=document.createElement('button');
          button.className='btn small';
          button.textContent='回查';
          button.onclick=()=>{if (valid(token)) return openContext(String(row.id));};
          tr.insertCell().append(button);
          const values=[(row.observation_ids||[row.id]).join(', '),row.trade_time,row.payer_account,
            row.payee_account,moneyLabel(row.amount,row.currency),
            row.event_state==='unknown'?'未知':row.event_state,row.summary];
          for (const value of values) tr.insertCell().textContent=value??'未知';
        }
        status.textContent=`第 ${page} / ${Math.ceil(total/size)} 页 · 共 ${total} ${kind==='events'?'笔':'条'} · 每页 50`;
        for (const b of root.querySelectorAll('[data-kind]')) {
          b.setAttribute('aria-pressed',String(b.dataset.kind===kind));
          b.classList.toggle('primary',b.dataset.kind===kind);
        }
        find('[data-prev]').disabled=page===1;
        find('[data-next]').disabled=page*size>=total;
        stats.lastMs=performance.now()-before;
        return true;
      } catch (error) {
        if (!valid(token)) {stats.stale++;return false;}
        if (edge) {workspace.phase='error';syncEdgeWorkspaceControls(workspace);}
        stats.denied++;
        status.textContent=error.message+' · 点击查看按钮重试';
        return false;
      } finally {
        if (seq===token) {
          scroll.setAttribute('aria-busy','false');
          controller=null;
        }
      }
    }
    for (const b of root.querySelectorAll('[data-kind]')) b.onclick=()=>read(1,b.dataset.kind);
    find('[data-prev]').onclick=()=>read(page-1);
    find('[data-next]').onclick=()=>read(page+1);
    current={root,read,cancel,isBound,members,get rows(){return rows;},get page(){return page;}};
    return read(1,edge?'events':'observations');
  }
  for (const [name,edge] of [['loadEdgeWorkspace',true],['loadNodeWorkspace',false]]) {
    const original=window[name];
    window[name]=async function(ws=edge?edgeWorkspace:nodeWorkspace) {
      if (!ws || !(edge?edgeWorkspaceIsCurrent(ws):nodeWorkspaceIsCurrent(ws))) return;
      if (edge && ws.phase==='removing') return;
      retire();
      if (edge && ws?.ids?.length && edgeWorkspaceIsCurrent(ws) && ws.phase!=='removing') {
        ++ws.readSequence;
        return mount(ws,true);
      }
      const loading=original.call(this,ws);
      const read=ws.readSequence;
      await loading;
      if (ws.readSequence===read && ws?.phase==='ready' && (edge?edgeWorkspaceIsCurrent(ws):nodeWorkspaceIsCurrent(ws)))
        await mount(ws,edge);
    };
  }
  for (const name of ['disposeEdgeWorkspace','disposeNodeWorkspace','revokeGraphReads']) {
    const original=window[name];
    window[name]=function(...args) {
      if (current && (name==='revokeGraphReads' || !current.isBound() ||
          (name==='disposeEdgeWorkspace'?edgeWorkspace:nodeWorkspace))) retire();
      return original.apply(this,args);
    };
  }
  window.ledgerLab={stats,get current(){return current;}};
})();
