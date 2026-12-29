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
    if (!isBound()) return;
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
    const root=document.createElement('section');
    root.id='labLedger';
    root.style.cssText='padding:10px 0;min-width:0;flex:none;background:var(--surface);color:var(--text-primary)';
    root.innerHTML=`<div style="display:flex;gap:6px;flex-wrap:wrap">
      <button class="btn small" data-kind="events">按笔查看</button>
      <button class="btn small" data-kind="observations">来源观察（${members.length} 条）</button>
      <button class="btn small" data-prev aria-label="上一页">上一页</button>
      <button class="btn small" data-next aria-label="下一页">下一页</button></div>
      <p role="status" style="margin:8px 0" aria-live="polite"></p>
      <div tabindex="0" style="max-height:32vh;overflow:auto">
      <table class="tbl" style="width:max-content;white-space:nowrap"><thead><tr>
      <th>核对</th><th>来源编号</th><th>时间</th><th>付款账号</th><th>收款账号</th>
      <th>金额</th><th>状态</th><th>摘要</th></tr></thead><tbody></tbody></table></div>`;
    const find=selector=>root.querySelector(selector);
    const body=find('tbody'), status=find('p');
    const ledger=edge && document.querySelector('.edge-ledger');
    const scroll=body.parentElement.parentElement;
    if (edge) ledger.before(root);
    else document.querySelector('#drawerBody').prepend(root);
    let seq=0, controller, page=1, kind='observations', total=members.length, rows=[];
    function cancel() {
      seq++;
      if (controller) {stats.aborted++;controller.abort();controller=null;}
    }
    const valid=token=>token===seq && isBound() && root.isConnected;
    const verify=(result,bound)=>{
      if (result.analysis_revision!==revision || (result.resolution?.revision??null)!==resolution ||
        (bound && (String(result.case_id)!==String(context.caseId) ||
          String(result.canvas_id)!==String(context.canvasId||0) || result.membership_digest!==digest)))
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
          if (value.total!==batch.length || value.rows.length!==batch.length ||
              batch.some(id=>!byId.has(id))) throw Error('来源集合不完整');
          return batch.map(id=>byId.get(id));
        };
        let result,count;
        if (mode==='observations') {
          result=await observation(part);
          count=members.length;
        } else {
          const value=await api('/api/flows/by-ids',{method:'POST',signal,
            ...jsonOpts({case_id:context.caseId,canvas_id:context.canvasId||0,flow_ids:members,page:next,size})});
          verify(value,false);
          if (!valid(token)) {stats.stale++;return false;}
          if (value.page!==next || value.size!==size || !Number.isSafeInteger(value.total) ||
              value.total>members.length || value.rows.length!==Math.min(size,value.total-(next-1)*size))
            throw Error('分页结果不完整');
          const seen=new Set();
          for (const row of value.rows) {
            if (!row.observation_ids?.length) throw Error('缺少来源编号');
            for (const id of row.observation_ids) {
              if (!ids.has(String(id)) || seen.has(String(id))) throw Error('来源集合不一致');
              seen.add(String(id));
            }
          }
          // by-ids intentionally makes no canvas claim. Revalidate the
          // membership and analysis snapshot on a canvas-bound read.
          await observation([members[0]]);
          count=value.total;
          result=value.rows;
        }
        if (!valid(token)) {stats.stale++;return false;}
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
            row.payee_account,moneyLabel(row.amount,row.currency),row.event_state,row.summary];
          for (const value of values) tr.insertCell().textContent=value??'未知';
        }
        status.textContent=`第 ${page} / ${Math.ceil(total/size)} 页 · 共 ${total} ${kind==='events'?'笔':'条'} · 每页 50`;
        for (const b of root.querySelectorAll('[data-kind]')) b.setAttribute('aria-pressed',String(b.dataset.kind===kind));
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
        if (seq===token) controller=null;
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
      retire();
      if (edge && ws?.ids?.length && edgeWorkspaceIsCurrent(ws) && ws.phase!=='removing') {
        ++ws.readSequence;
        return mount(ws,true);
      }
      await original.call(this,ws);
      if (ws?.phase==='ready' && (edge?edgeWorkspaceIsCurrent(ws):nodeWorkspaceIsCurrent(ws)))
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
