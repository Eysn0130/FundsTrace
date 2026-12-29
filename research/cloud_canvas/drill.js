'use strict';
// The event page and the source observation page have different denominators.
// The original review drawer remains responsible for originals and rivals.
(() => {
  const size=50;
  // Decimal tokens have already passed idKey. Even adjacent IDs above
  // Number.MAX_SAFE_INTEGER must have a reproducible page and slot.
  const compareId=(a,b)=>a.length-b.length || (a<b?-1:a>b?1:0);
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
    const index=view.fullIndex;
    const revision=graph.analysis_revision, resolution=graph.resolution_revision??null;
    const digest=graph.membership_digest, tracked=state.tracked;
    const isBound=()=> (edge?edgeWorkspaceIsCurrent(workspace):nodeWorkspaceIsCurrent(workspace))
      && isCurrentCase(context) && state.lastGraph===graph && view===state.graphView &&
      graph.analysis_revision===revision && (graph.resolution_revision??null)===resolution &&
      graph.membership_digest===digest && state.tracked===tracked && view.fullIndex===index && !state.graphLoading &&
      !state.screenRefreshRequired && !state.screenFailed;
    if (!isBound() || !revision || !digest) return;
    const ids=new Set(), affected=new Map(), terminals=new Map();
    const relations=edge?[]:[...(index.incidentEdges.get(workspace.account)||[])];
    const register=(key,route)=>{
      const id=idKey(key);
      if (affected.has(id) && affected.get(id)!==route) throw Error('来源流水的流向不一致');
      ids.add(id);
      affected.set(id,route);
      return id;
    };
    if (edge) for (const id of workspace.ids) register(id,workspace);
    else {
      // Keep G6, the index and all source arrays in their published order.
      // Only the node drawer's private copy is ordered for page navigation.
      const minimum=new Map();
      for (const key of relations) {
        const route=index.edgeByKey.get(key);
        let first;
        for (const raw of route.ids) {
          const id=register(raw,route);
          if (first===undefined || compareId(id,first)<0) first=id;
        }
        if (first!==undefined) minimum.set(key,first);
      }
      relations.sort((a,b)=>{
        if (minimum.has(a) && minimum.has(b)) return compareId(minimum.get(a),minimum.get(b));
        if (minimum.has(a)!==minimum.has(b)) return minimum.has(a)?-1:1;
        return a<b?-1:a>b?1:0;
      });
    }
    // Subtotals and unoriented postings are on nodes without a connecting
    // edge. The exact-account read owns the selection. Only tracked IDs not
    // already on ANY directed relationship can extend this node's list.
    let absent=null;
    if (!edge) {
      const node=index.nodeById.get(workspace.account);
      if (node?.terminal_subtotals?.length || node?.source_ledger?.count || !relations.length) {
        absent=new Set(graph.tracked_ids.map(idKey));
        for (const route of graph.edges) for (const id of route.ids) absent.delete(idKey(id));
        if (!absent.size) absent=null;
      }
    }
    if (!ids.size && !absent) return;
    const empty=Object.freeze([]);
    const orderedMembers=()=>Object.freeze(edge?[...ids]:[...ids].sort(compareId));
    let members=absent?null:orderedMembers();
    const endpoints=row=>[row.payer_account,row.payee_account,row.self_account,
      row.source_counter_id,row.own_transfer,row.source_ledger,row.trade_time,row.trade_no,
      row.raw_self_account,row.source_counter_account,row.summary];
    const savedFact=row=>({endpoints:endpoints(row),money:[row.amount,row.currency]});
    function verifyDirection(id,row) {
      const route=affected.get(id);
      if (!route) {
        const saved=terminals.get(id);
        if (!saved || !sameFact(saved.endpoints,endpoints(row)) ||
            (row.granularity!=='confirmed_event' && !sameFact(saved.money,[row.amount,row.currency])))
          throw Error('来源流水的归属或内容已变更');
        return;
      }
      // A grey name-only leaf has a graph key and no source account.
      // Use the existing node designation. Do not resolve identity here.
      const matches=(key,value)=>key===value ||
        ((value==='' || value===null) && !!index.nodeById.get(key)?.name_leaf);
      if (!matches(route.source,row.payer_account) || !matches(route.target,row.payee_account))
        throw Error('来源流水的流向不一致');
    }
    // Remember only identity, never row data or actions, across event pages.
    // A membership can have several observations per event. The frozen set
    // must be partitioned exactly once when all event pages have arrived.
    const eventPages=new Map(), eventOwner=new Map(), eventLocation=new Map();
    let eventTotal;
    function checkEvents(value,next) {
      const count=value.total;
      if (value.page!==next || value.size!==size || !Number.isSafeInteger(count) ||
          count<=0 || count>members.length || (eventTotal!=null && count!==eventTotal) ||
          !Array.isArray(value.rows) || value.rows.length!==Math.min(size,count-(next-1)*size) ||
          !value.rows.length) throw Error('分页结果不完整');
      const seen=new Map(), confirmed=new Set(), identity=[];
      for (const row of value.rows) {
        const representative=checkFact(row,false), group=row.observation_ids.map(idKey);
        verifyDirection(representative,row);
        if (!group.includes(representative) || row.observation_count!==group.length)
          throw Error('缺少来源编号');
        if (row.fact_status==='confirmed') {
          const key=row.fact_event_id;
          if (typeof key!=='string' || !key || key!==row.event_id || confirmed.has(key) ||
              (eventLocation.has(key) && eventLocation.get(key)!==next))
            throw Error('本页事件编号不一致');
          confirmed.add(key);
        } else if (row.fact_status!=='unresolved' || group.length!==1 || row.fact_event_id!==null) {
          throw Error('未确认的观察不能合并');
        }
        for (const id of group) {
          const key=String(id);
          if (!ids.has(key) || seen.has(key) || (eventOwner.has(key) && eventOwner.get(key)!==next))
            throw Error('来源集合不一致');
          seen.set(key,row);
        }
        identity.push([representative,group.sort(compareId),row.fact_event_id]);
      }
      const previous=eventPages.get(next), signature=JSON.stringify(identity);
      if (previous!==undefined && previous!==signature) throw Error('本页流水已变更');
      if (previous===undefined && eventPages.size+1===Math.ceil(count/size) &&
          eventOwner.size+seen.size!==members.length) throw Error('来源集合不完整');
      return {claims:seen,commit(){
        eventTotal=count;
        for (const key of seen.keys()) eventOwner.set(key,next);
        for (const key of confirmed) eventLocation.set(key,next);
        eventPages.set(next,signature);
      }};
    }
    const root=document.createElement('section');
    root.id='labLedger';
    root.style.cssText='padding:10px 0;min-width:0;flex:none;background:var(--surface);color:var(--text-primary)';
    root.setAttribute('aria-label','已追踪流水与来源观察');
    if (!edge) root.style.paddingInline='24px';
    root.innerHTML=`<div style="display:flex;gap:6px;flex-wrap:wrap">
      <button class="btn small" data-kind="events">按笔查看</button>
      <button class="btn small" data-kind="observations">来源观察${members?'（'+members.length+' 条）':'（核对中）'}</button>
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
    let seq=0, controller, original, page=1, kind='observations', total=members?.length||0, rows=[];
    function cancel() {
      seq++;
      original?.close();original=null;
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
      if (busy) {original?.close();original=null;}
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
    async function readObservations(batch,signal,check=verifyDirection){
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
      return batch.map(id=>{
        const row=byId.get(id);
        check(id,row);
        return row;
      });
    }
    // by-ids does not assert a canvas. Check every proposed observation
    // against the native snapshot, including the other side of each pair.
    // Compare the server's projected and original values separately.
    async function confirmSources(claims,signal,token) {
      const keys=[...claims.keys()];
      for (let i=0;i<keys.length;i+=size) {
        if (!valid(token)) return false;
        await readObservations(keys.slice(i,i+size),signal,(key,row)=>{
          verifyDirection(key,row);
          const claim=claims.get(key);
          if (row.fact_status!==claim.fact_status || row.fact_event_id!==claim.fact_event_id ||
              row.fact_amount!==claim.amount || row.fact_currency!==claim.currency)
            throw Error('事件与来源观察不一致');
          if (key===String(claim.id) && (!sameFact(endpoints(row),endpoints(claim)) ||
              row.amount!==claim.observation_amount || row.currency!==claim.observation_currency ||
              row.balance!==claim.observation_balance || row.event_id!==claim.event_id ||
              row.event_state!==claim.event_state))
            throw Error('原观察与代表行不一致');
        });
      }
      return valid(token);
    }
    async function completeMembership(signal,token) {
      const staged=new Map(),seen=new Set(),aliases=new Map();
      const a=workspace.account, node=index.nodeById.get(a);
      let ledgerCount=0;
      let count;
      for (let n=1; ;n++) {
        const params=new URLSearchParams({case_id:context.caseId,canvas_id:context.canvasId||0,
          account_exact:1,account:workspace.account,tracked:1,granularity:'observations',page:n,size});
        const value=await api('/api/flows?'+params,{signal});
        if (!valid(token)) return false;
        verify(value,true);
        if (count===undefined) count=value.total;
        if (!Number.isSafeInteger(count) || count<0 || count>graph.tracked_ids.length ||
            count!==value.total || n!==value.page || size!==value.size || !Array.isArray(value.rows) ||
            value.rows.length!==Math.min(size,count-(n-1)*size)) throw Error('账户来源分页不完整');
        for (const row of value.rows) {
          const id=checkFact(row,true);
          if (seen.has(id) || row.observation_ids.length!==1 || id!==idKey(row.observation_ids[0]))
            throw Error('账户来源集合不一致');
          seen.add(id);
          if (ids.has(id)) {verifyDirection(id,row);continue;}
          // Only canonical endpoints can extend this node. A printed
          // alias must be confirmed on a second, ID-scoped read before
          // excluding it. It never moves a payment from another edge.
          const owner=row.payer_account===a || row.payee_account===a ||
            (!row.payer_account && !row.payee_account && (row.self_account===a || row.source_counter_id===a));
          if (!owner) {
            if (![row.raw_self_account,row.self_account,row.source_counter_account,row.source_counter_id].includes(a) ||
                !graph.tracked_ids.some(k=>idKey(k)===id)) throw Error('账户来源归属不一致');
            aliases.set(id,savedFact(row));
            continue;
          }
          if (!absent.has(id)) throw Error('账户来源不在当前画布');
          if (row.source_ledger) ledgerCount++;
          staged.set(id,savedFact(row));
        }
        if (seen.size===count) break;
      }
      // The financial counter can collapse several observations into
      // one event. Use it as a lower bound only. The source-ledger count
      // is per posting, including those already on directed edges.
      const minimum=(node?.terminal_subtotals||[]).reduce((n,line)=>n+line.cnt,0);
      const attached=relations.reduce((n,key)=>n+(index.edgeByKey.get(key).source_ledger?.count||0),0);
      if ((!staged.size && !ids.size) || staged.size<minimum || [...ids].some(id=>!seen.has(id)) ||
          attached+ledgerCount!==(node?.source_ledger?.count||0)) throw Error('账户来源不完整');
      const keys=[...aliases.keys()];
      for (let i=0;i<keys.length;i+=size) {
        if (!valid(token)) return false;
        await readObservations(keys.slice(i,i+size),signal,(id,row)=>{
          if (!sameFact(aliases.get(id),savedFact(row))) throw Error('账户来源归属已变更');
        });
      }
      if (!valid(token)) return false;
      for (const [id,fields] of staged) {ids.add(id);terminals.set(id,fields);}
      members=orderedMembers();absent=null;
      total=members.length;
      find('[data-kind=observations]').textContent='来源观察（'+total+' 条）';
      return true;
    }
    async function read(next=1,mode=kind) {
      if (current?.root!==root || !root.isConnected) return false;
      if (!isBound()) {retire();return false;}
      const linked=mode==='relations', limit=linked?relations.length:members?.length||1;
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
        if (!members && !await completeMembership(signal,token)) {stats.stale++;return false;}
        if (!valid(token)) {stats.stale++;return false;}
        const part=members.slice((next-1)*size,next*size);
        const observation=batch=>readObservations(batch,signal);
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
          const plan=checkEvents(value,next);
          if (!await confirmSources(plan.claims,signal,token)) {stats.stale++;return false;}
          commit=plan.commit;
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
          const unknown=row.source_ledger?.direction==='unknown' &&
            !row.payer_account && !row.payee_account;
          if (unknown) {
            button.textContent='查看原行';
            button.setAttribute('aria-haspopup','dialog');
          }
          button.onclick=()=>{
            if (!valid(token) || rows!==result) return;
            const id=idKey(row.id);
            if (!unknown) return openContext(id);
            original?.close();
            original=openLabOriginal({id,row,context,revision,resolution,digest,verify,
              valid:()=>valid(token) && rows===result && button.isConnected,
              recheck:signal=>readObservations([id],signal)});
          };
          tr.insertCell().append(button);
          const notes=[row.event_state==='unknown'?'未知':row.event_state];
          if (row.own_transfer==='unknown' || row.source_ledger?.direction==='unknown') notes.push('方向未知');
          if (row.source_ledger?.economic_effect==='unknown') notes.push('资金影响未知');
          const values=[row.observation_ids.join(', '),row.trade_time,row.payer_account||'未提供',
            row.payee_account||'未提供',moneyLabel(row.amount,row.currency),notes.join(' · '),row.summary];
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
        if (!edge && kind!=='events')
          status.textContent+=linked?' · 按最小来源编号升序':' · 按来源编号升序';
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
    current={root,read,cancel,sync,isBound,holdRemoval,get members(){return members||empty;},get rows(){return rows;},get page(){return page;}};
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
