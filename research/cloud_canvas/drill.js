'use strict';
// The event page and the source observation page have different denominators.
// The original review drawer remains responsible for originals and rivals.
(() => {
  const size=50;
  const stats={aborted:0,stale:0,denied:0};
  // IDs arrive as safe integers or original decimal tokens. Do not let
  // arrays, imprecise numbers or a coercible object own a source action.
  function idKey(value) {
    if ((typeof value!=='string' && !Number.isSafeInteger(value)) ||
        !/^[1-9]\d{0,18}$/.test(String(value)) || BigInt(value)>9223372036854775807n)
      throw Error('来源编号不完整');
    return String(value);
  }
  function checkFact(row,observation) {
    const id=idKey(row.id);
    if (!Array.isArray(row.observation_ids) ||
        (observation ? row.granularity!=='observation' :
          row.granularity!==(row.fact_status==='confirmed'?'confirmed_event':'unresolved_observation')))
      throw Error('流水口径不一致');
    if (row.amount!==null) {
      if (typeof row.amount!=='string') throw Error('金额格式不完整');
      FundsMoney.cents(row.amount);
    }
    if (row.currency!==null && typeof row.currency!=='string') throw Error('缺少币种信息');
    return id;
  }
  const bindingId=(v,id)=>(typeof v==='string' || Number.isSafeInteger(v)) && String(v)===String(id);
  // A rendered item can own a copy of an immutable transfer row. Keep the
  // item and publication guards, and check every JSON field before handing
  // a copy to a native action. Preserve array order and scalar types.
  function sameFact(a,b) {
    if (Object.is(a,b)) return true;
    if (!a || !b || typeof a!=='object' || typeof b!=='object' ||
        Array.isArray(a)!==Array.isArray(b) || (Array.isArray(a) && a.length!==b.length)) return false;
    const keys=Object.keys(a);
    return keys.length===Object.keys(b).length &&
      keys.every(k=>Object.hasOwn(b,k) && sameFact(a[k],b[k]));
  }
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
    const digest=graph.membership_digest, tracked=state.tracked;
    const isBound=()=> (edge?edgeWorkspaceIsCurrent(workspace):nodeWorkspaceIsCurrent(workspace))
      && isCurrentCase(context) && state.lastGraph===graph && view===state.graphView &&
      graph.analysis_revision===revision && (graph.resolution_revision??null)===resolution &&
      graph.membership_digest===digest && state.tracked===tracked && !state.graphLoading &&
      !state.screenRefreshRequired && !state.screenFailed;
    if (!isBound() || !revision || !digest) return;
    const ids=new Set();
    const add=id=>ids.add(idKey(id));
    const index=view.fullIndex;
    const relations=edge?[]:[...(index.incidentEdges.get(workspace.account)||[])];
    if (edge) workspace.ids.forEach(add);
    else for (const key of relations) index.edgeByKey.get(key).ids.forEach(add);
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
        const representative=checkFact(row,false), group=row.observation_ids.map(idKey);
        if (!group.includes(representative) || row.observation_count!==group.length)
          throw Error('缺少来源编号');
        for (const id of group) {
          const key=String(id);
          if (!ids.has(key) || seen.has(key) || (eventOwner.has(key) && eventOwner.get(key)!==next))
            throw Error('来源集合不一致');
          seen.add(key);
        }
        identity.push([representative,group.sort()]);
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
    const header=find('thead tr'), initial=[...header.cells].map(cell=>cell.textContent);
    const columns=['操作','付款账号','收款账号','图上标注','来源数'];
    if (relations.length) {
      const option=document.createElement('button');
      option.type='button';
      option.className='btn small';
      option.dataset.kind='relations';
      option.textContent='关联流向（'+relations.length+'）';
      find('[data-prev]').before(option);
    }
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
    // Native confirmation, node writes and removal own the workspace
    // even while a previous fetch can still resolve successfully.
    const blocked=()=>workspace.phase==='removing' || !!workspace.confirming ||
      (!edge && (workspace.phase!=='ready' || nodeWrites.size>0 ||
        !!document.querySelector('#ndBrowse')?.disabled));
    const valid=token=>token===seq && isBound() && root.isConnected && !blocked();
    function sync(owner) {
      if (owner!==workspace || !root.isConnected) return;
      const busy=blocked();
      if (busy && controller) {
        cancel();
        scroll.setAttribute('aria-busy','false');
        status.textContent='读取已取消 · 操作结束后请重新查看';
      }
      for (const button of root.querySelectorAll('button')) {
        button.disabled=busy || (button.hasAttribute('data-prev') && page===1) ||
          (button.hasAttribute('data-next') && page*size>=total);
      }
    }
    const verify=(result,bound)=>{
      if (result.analysis_revision!==revision || (result.resolution?.revision??null)!==resolution ||
        ((bound || 'case_id' in result) && !bindingId(result.case_id,context.caseId)) ||
        ((bound || 'canvas_id' in result) && !bindingId(result.canvas_id,context.canvasId||0)) ||
        ((bound || 'membership_digest' in result) && result.membership_digest!==digest))
        throw Error('画布或账本已更新，请重新打开');
    };
    async function read(next=1,mode=kind) {
      if (current?.root!==root || !root.isConnected) return false;
      if (!isBound()) {retire();return false;}
      const linked=mode==='relations', limit=linked?relations.length:members.length;
      if (blocked() || !Number.isSafeInteger(next) || next<1 || next>Math.ceil(limit/size) ||
          !['events','observations','relations'].includes(mode)) return false;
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
          if (!Array.isArray(value.rows)) throw Error('缺少来源流水');
          const byId=new Map(value.rows.map(row=>[checkFact(row,true),row]));
          if (value.page!==1 || value.size!==size || value.total!==batch.length ||
              value.rows.length!==batch.length || value.rows.some(row=>
                row.observation_ids.length!==1 ||
                idKey(row.id)!==idKey(row.observation_ids[0])) ||
              batch.some(id=>!byId.has(id))) throw Error('来源集合不完整');
          return batch.map(id=>byId.get(id));
        };
        let result,count,commit;
        if (linked) {
          // The case-wide top counterparties are a different universe. Walk
          // the actual directed incidence in the frozen canvas publication.
          await observation([members[0]]);
          if (!valid(token)) {stats.stale++;return false;}
          if (view.fullIndex!==index) throw Error('流向已变更，请重新打开');
          result=relations.slice((next-1)*size,next*size).map(key=>index.edgeByKey.get(key));
          count=relations.length;
        } else if (mode==='observations') {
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
        const native=edge && mode==='events';
        const staged=document.createElement('tbody');
        if (!native) for (const row of result) {
          const tr=staged.insertRow();
          if (linked) {
            // Never guess a direction from an observation's display name.
            // Keep the native action bound to the exact current G6 item.
            const key=edgeKey(row), item=view.edgeItems.get(key);
            tr.dataset.relation=key;
            const live=()=>{
              if (view.fullIndex!==index || index.edgeByKey.get(key)!==row ||
                  !item || item.destroyed || view.edgeItems.get(key)!==item) return null;
              const model=item.getModel();
              if (!model || model.source!==row.source || model.target!==row.target ||
                  !sameFact(model.data,row) || (model.ids!=null && !sameFact(model.ids,row.ids))) return null;
              return model;
            };
            const action=tr.insertCell();
            let caption;
            const model=live();
            if (model) {
              const open=document.createElement('button');
              open.type='button';
              open.textContent='查看流向';
              open.className='btn small';
              open.setAttribute('aria-label','查看流向 '+row.source+' → '+row.target);
              open.onclick=()=>{
                if (!valid(token) || rows!==result) return;
                const selected=live();
                if (selected) return showEdgeDrawer(selected,item);
                status.textContent='流向已变更，请重新打开';
              };
              action.append(open);
              caption=model.fundsLabel;
            } else {
              action.textContent=item?'流向已变更':'当前视图外';
            }
            for (const text of [row.source,row.target,caption||'—',row.ids.length]) {
              const cell=tr.insertCell();
              cell.style.whiteSpace='pre-wrap';
              cell.style.overflowWrap='anywhere';
              cell.style.maxWidth='18em';
              cell.textContent=String(text);
            }
            continue;
          }
          tr.dataset.flow=String(row.id);
          const button=document.createElement('button');
          button.className='btn small';
          button.textContent='回查';
          button.onclick=()=>{if (valid(token) && rows===result) return openContext(String(row.id));};
          tr.insertCell().append(button);
          const values=[row.observation_ids.join(', '),row.trade_time,row.payer_account,
            row.payee_account,moneyLabel(row.amount,row.currency),
            row.event_state==='unknown'?'未知':row.event_state,row.summary];
          for (const value of values) tr.insertCell().textContent=value??'未知';
        }
        scroll.hidden=native;
        scroll.scrollTop=scroll.scrollLeft=0;
        if (edge) {
          workspace.phase='ready';
          ledger.hidden=!scroll.hidden;
          if (native) {
            workspace.rows=result;
            workspace.total=count;
            renderEdgeRows(workspace);
            document.querySelector('#edgeTableScroll').scrollTop=0;
          } else {
            document.querySelector('#edgeDisplayed').textContent='仅显示来源观察，未重新折计';
            syncEdgeWorkspaceControls(workspace);
          }
        }
        header.replaceChildren(...(linked?columns:initial).map(label=>{
          const th=document.createElement('th');
          th.textContent=label;
          return th;
        }));
        body.replaceChildren(...staged.children);
        page=next;kind=mode;total=count;rows=result;
        status.textContent=`第 ${page} / ${Math.ceil(total/size)} 页 · 共 ${total} ${linked?'个流向':kind==='events'?'笔':'条'} · 每页 50`;
        for (const b of root.querySelectorAll('[data-kind]')) {
          b.setAttribute('aria-pressed',String(b.dataset.kind===kind));
          b.classList.toggle('primary',b.dataset.kind===kind);
        }
        sync(workspace);
        commit?.();
        stats.lastMs=performance.now()-before;
        return true;
      } catch (error) {
        if (!valid(token)) {stats.stale++;return false;}
        rows=[];
        body.replaceChildren();
        if (edge) {
          workspace.rows=[];
          workspace.phase='error';
          document.querySelector('#edgeTbody').replaceChildren();
          document.querySelector('#edgeDisplayed').textContent='流水未载入';
          syncEdgeWorkspaceControls(workspace);
        }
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
    // trackedWrite revokes graph reads twice, before the PUT and after its
    // receipt. A locally removing drawer stays inert through both barriers.
    // On rejection it can resume only on the identical publication.
    function holdRemoval() {
      if (workspace.phase!=='removing' || !isBound()) return false;
      sync(workspace);
      return true;
    }
    current={root,read,cancel,sync,isBound,holdRemoval,members,get rows(){return rows;},get page(){return page;}};
    sync(workspace);
    return read(1,edge?'events':'observations');
  }
  for (const name of ['syncEdgeWorkspaceControls','syncNodeWorkspaceControls']) {
    const original=window[name];
    window[name]=function(...args) {
      const result=original.apply(this,args);
      current?.sync(args[0]===undefined && name==='syncNodeWorkspaceControls'?nodeWorkspace:args[0]);
      return result;
    };
  }
  for (const [name,edge] of [['loadEdgeWorkspace',true],['loadNodeWorkspace',false]]) {
    const original=window[name];
    window[name]=async function(ws=edge?edgeWorkspace:nodeWorkspace) {
      if (!ws || !(edge?edgeWorkspaceIsCurrent(ws):nodeWorkspaceIsCurrent(ws))) return;
      if (ws.phase==='removing' || ws.confirming) return;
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
      if (current && (name==='revokeGraphReads' ? !current.holdRemoval() :
          !current.isBound() || (name==='disposeEdgeWorkspace'?edgeWorkspace:nodeWorkspace))) retire();
      return original.apply(this,args);
    };
  }
  window.ledgerLab={stats,get current(){return current;}};
})();
