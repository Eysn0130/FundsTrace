'use strict';
// Loaded only by the synthetic benchmark, in both arms. No application
// event is synthesized here. Actions come from the browser input driver.
window.pagingProbe=(()=>{
  const assert=(test,why)=>{if (!test) throw Error(why);};
  const frame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
  const now=()=>performance.now();
  const queue=[],resources=[];
  const traffic=new PerformanceObserver(list=>{if (armed) resources.push(...list.getEntries());});
  traffic.observe({type:'resource'});
  let armed=null,target=null,accounts;
  const observer=new PerformanceObserver(list=>queue.push(...list.getEntries().filter(e=>e.interactionId)));
  observer.observe({type:'event',buffered:true,durationThreshold:16});
  function setup(config) {
    const g=state.graph;
    accounts=config.accounts;
    const nodes=state.lastGraph.nodes;
    const leaf=nodes.filter(n=>n.name_leaf);
    assert(leaf.length===1,'fixture leaf');
    accounts.leaf=leaf[0].account;
    const a=accounts,xy=state.positions;
    const preset={mixed:[0,0],reverse:[430,0],leaf:[-430,0],only:[0,300],unknown:[0,-300],
      edge:[2100,0],target:[2600,0],fan:[6500,0]};
    for (const [k,[x,y]] of Object.entries(preset)) xy[a[k]]={x,y};
    config.peers.forEach((id,i)=>{
      const phi=2*Math.PI*i/config.peers.length,d=1150+210*(i%6);
      xy[id]={x:6500+Math.cos(phi)*d,y:Math.sin(phi)*d};
    });
    for (let i=0;i<config.number;i++) {
      const y=Math.floor(i/100);
      xy['R'+i]={x:(y%2?99-i%100:i%100)*240,y:y*160+3400};
    }
    assert(nodes.every(n=>xy[n.account]),'unknown active graph item');
    state.forceFit=false;
    renderGraph();
    g.zoomTo(1);
    g.focusItem(g.findById(a.mixed),false);
    applyGraphViewport(true);
    g.paint();
    return a.leaf;
  }
  // Observe actual reuse without wrapping or rewriting any response. Keep
  // only weak references to the prior backing rows up to the next edit.
  let previous;
  function transfer(last) {
    const next=graphFrames.get(state.lastGraph);
    const reuse=(rows,set)=>rows?.reduce((sum,row)=>sum+Number(!!set?.has(row)),0)||0;
    const proof={framed:!!next,streams:canvasExact.streams,
      nodeRefs:reuse(next?.nodes,previous?.nodes),edgeRefs:reuse(next?.edges,previous?.edges)};
    previous=last || !next?null:{nodes:new WeakSet(next.nodes),edges:new WeakSet(next.edges)};
    return proof;
  }
  function inventory() {
    const g=state.graph,v=state.graphView,data=state.lastGraph;
    const same=(a,b)=>a===b || !!a && !!b && typeof a==='object' && typeof b==='object' &&
      Array.isArray(a)===Array.isArray(b) && Object.keys(a).length===Object.keys(b).length &&
      Object.keys(a).every(k=>Object.hasOwn(b,k) && same(a[k],b[k]));
    const drawn=g.getNodes().map(item=>{
      const m=item.getModel(),node=v.fullIndex.nodeById.get(m.id);
      assert(v.nodeItems.get(m.id)===item && m.data.account===node.account && same(m.data,node),'node mismatch');
      const position=state.positions[m.id];
      assert(m.x===position.x && m.y===position.y,'position moved');
      return [m.id,m.x,m.y,m.fundsLabel];
    });
    const links=g.getEdges().map(item=>{
      const m=item.getModel(),key=edgeKey(m),e=v.fullIndex.edgeByKey.get(key);
      assert(e && v.edgeItems.get(key)===item && m.source===e.source && m.target===e.target &&
        m.fundsLabel===edgeLabel(e) && same(m.data,e),'edge mismatch');
      return [m.source,m.target,m.data.ids.map(String),m.data.amount_totals,m.fundsLabel];
    });
    const incident=new Map(data.nodes.map(n=>[n.account,new Set()]));
    for (const e of data.edges) {
      const key=edgeKey(e);
      incident.get(e.source).add(key);
      incident.get(e.target).add(key);
      assert(same(e,v.fullIndex.edgeByKey.get(key)),'stale edge');
    }
    for (const n of data.nodes) {
      const id=n.account;
      assert(same(n,v.fullIndex.nodeById.get(id)),'stale node');
      assert(same([...incident.get(id)],[...v.fullIndex.incidentEdges.get(id)]),'incidence order');
    }
    return {drawn,links,frame:graphFrames.has(data),streams:canvasExact.streams,tracked:[...state.tracked].map(String),published:data.tracked_ids.map(String),
      data,updates:window.canvasDelta?.updates||0,fallbacks:window.canvasDelta?.fallbacks||0,
      wasmBytes:window.canvasDelta?.wasmBytes||0};
  }
  // The native close button intentionally keeps selection. Compare the
  // first walk and later walks separately without clearing the selection.
  function posture() {
    const v=state.graphView;
    const account=id=>id==null?null:
      Object.keys(accounts).find(tag=>accounts[tag]===id)||'outside';
    const link=key=>key==null?null:
      key===edgeKey({source:accounts.edge,target:accounts.target})?'edge':'outside';
    return {account:account(v.selectedAccount),edge:link(v.selectedEdge),
      selected:[...state.graphSelection.ids].map(account).sort(),
      hover:account(v.hoveredAccount),hoverEdge:link(v.hoveredEdge)};
  }
  function coordinates() {
    const g=state.graph,canvas=g.get('canvas'),rect=canvas.get('el').getBoundingClientRect();
    const item=target.item,model=item.getModel(),text=labelShapes(item).find(s=>s.get('name')==='text-shape');
    const box=text?.getCanvasBBox(), pos=target.edge?
      {x:(box.minX+box.maxX)/2,y:(box.minY+box.maxY)/2}:g.getCanvasByPoint(model.x,model.y);
    const hit=canvas.getShape(pos.x,pos.y,{type:'mousemove',buttons:0});
    const client={x:pos.x+rect.left,y:pos.y+rect.top};
    const dom=document.elementFromPoint(client.x,client.y);
    const owner=hit?.get('parent')?.get('item');
    assert(owner===item && dom===canvas.get('el'),'target obscured '+target.kind+' '+dom?.id);
    return {client,posture:posture(),caption:text?.attr('text'),font:text?.attr('fontSize'),
      box:box&&[box.minX,box.minY,box.maxX,box.maxY],
      clipped:!box || box.minX<0 || box.minY<0 || box.maxX>rect.width || box.maxY>rect.height};
  }
  async function focus(kind) {
    const g=state.graph,v=state.graphView,a=accounts;
    const edge=kind==='edge',key=edge?edgeKey({source:a.edge,target:a.target}):a[kind];
    const item=edge?v.edgeItems.get(key):g.findById(key);
    assert(item && !item.destroyed && !ledgerLab.current,'invalid target');
    target={item,key,edge,kind};
    g.zoomTo(1);
    g.focusItem(g.findById(a[kind]),false);
    applyGraphViewport(true);
    g.paint();
    await frame();await frame();
    return coordinates();
  }
  for (const name of ['pointerdown','keydown']) window.addEventListener(name,e=>{
    if (!armed || armed.event!=null || !e.isTrusted || armed.type!==name) return;
    if (name==='keydown' && e.key!=='Enter') return;
    armed.event=e.timeStamp;armed.start=now();
  },true);
  function arm(job) {
    assert(!armed,'overlapping timer');
    queue.length=0;observer.takeRecords();
    resources.length=0;traffic.takeRecords();
    const current=ledgerLab.current;
    const sample=armed={...job,type:job.name==='open'?'keydown':'pointerdown',
      prior:current?.rows,gaps:[],last:now(),deadline:now()+180000};
    function interval() {
      if (sample!==armed) return;
      const t=now();
      if (sample.event!=null) sample.gaps.push(t-sample.last);
      sample.last=t;
      requestAnimationFrame(interval);
    }
    requestAnimationFrame(interval);
  }
  function ready(job) {
    if (job.event==null || state.graphLoading || layoutJob || state.graphView.viewportFrame!=null) return false;
    const p=ledgerLab.current,v=state.graphView;
    if (job.name==='pick') return !p && (target.edge?v.selectedEdge===target.key:
      state.graphSelection.ids.size===1 && state.graphSelection.ids.has(target.key));
    if (job.name==='close') return !p && !document.getElementById('drawer').classList.contains('open');
    if (job.name==='article') {
      const dialog=document.getElementById('labOriginal');
      if (dialog?.innerText.includes('请关闭')) throw Error('article failed '+dialog.innerText.slice(0,96));
      return dialog?.matches(':modal') && dialog.querySelectorAll('dd').length===28;
    }
    if (job.name==='articleClose') return p && !document.getElementById('labOriginal');
    if (!p || !p.root.isConnected || !p.isBound() || p.root.querySelector('[aria-busy=true]')) return false;
    if (p.root.querySelector('p')?.textContent.includes('重试')) throw Error('page denied '+p.root.querySelector('p').textContent);
    if (p.rows===job.prior || p.page!==job.page || p.rows.length!==job.count ||
        p.members.length!==job.total || !p.root.querySelector('[data-kind='+job.mode+'][aria-pressed=true]')) return false;
    const native=target.edge && job.mode==='events';
    const table=document.querySelector(native?'#edgeTbody':'#labLedger tbody');
    const first=table?.querySelector('tr button:not(:disabled)');
    return table?.rows.length===job.count && first && first.getClientRects().length && p.root.getClientRects().length;
  }
  async function finish() {
    const job=armed;
    try {
      for (;;) {
        if (now()>job.deadline) throw Error('deadline '+JSON.stringify([job.name,target.kind,
          job.mode,job.page,ledgerLab.current?.page,ledgerLab.current?.rows.length,
          ledgerLab.current?.root.querySelector('p')?.textContent,state.graphView.selectedAccount,
          state.graphView.selectedEdge,document.activeElement?.id]));
        await frame();
        if (ready(job)) break;
      }
      const readyAt=now();
      await frame();await frame();
      assert(ready(job),'unstable '+job.name);
      const at=now();
      const observed=queue.concat(observer.takeRecords()).filter(e=>e.interactionId &&
        e.startTime>=job.event-1 && e.startTime<=at);
      // Record same-origin waits by route class. No URL, query or payload
      // leaves the page. Concurrent requests can overlap.
      const requests=resources.concat(traffic.takeRecords()).filter(r=>r.initiatorType==='fetch' &&
        r.startTime>=job.event-1 && r.responseEnd<=at && new URL(r.name).origin===location.origin);
      const last=requests.length?Math.max(...requests.map(r=>r.responseEnd)):null;
      const service=[];
      for (const r of requests) for (const m of r.serverTiming||[]) {
        if (/^cv_[a-z]+$/.test(m.name)) service.push([m.name.slice(3),m.duration,
          r.startTime-job.event,r.responseStart-job.event,r.responseEnd-job.event,r.encodedBodySize]);
      }
      const gaps=job.gaps;
      assert(gaps.length>=2 && job.event!=null,'no trusted event');
      return {start:job.event,end:at,elapsed:at-job.event,queue:job.start-job.event,
        ready:readyAt-job.event,frames:gaps.length,worst:Math.max(...gaps),
        service,fetches:requests.length,bytes:requests.reduce((sum,r)=>sum+r.encodedBodySize,0),
        slowest:requests.length?Math.max(...requests.map(r=>r.duration)):null,
        toLast:last===null?null:last-job.event,afterLast:last===null?null:at-last,
        over50:gaps.filter(n=>n>50).length,over100:gaps.filter(n=>n>100).length,
        event:observed.length?Math.max(...observed.map(e=>e.duration)):null};
    } finally {armed=null;}
  }
  function capture(mode) {
    const p=ledgerLab.current;
    const native=target.edge && mode==='events',table=document.querySelector(native?'#edgeTbody':'#labLedger tbody');
    assert(p && p.isBound() && table && p.rows.length===table.rows.length,'row publication');
    const rows=p.rows.map((r,i)=>{
      const el=table.rows[i];
      if (mode==='relations') {
        const item=state.graphView.edgeItems.get(edgeKey(r));
        assert(el.dataset.relation===edgeKey(r) && el.querySelector('button:enabled') &&
          el.cells[1].textContent===r.source && el.cells[2].textContent===r.target &&
          el.cells[3].textContent===item.getModel().fundsLabel &&
          el.cells[4].textContent===String(r.ids.length),'relation');
        return [r.source,r.target,r.ids.map(String),r.amount_totals];
      }
      assert((native?el.dataset.flowId:el.dataset.flow)===String(r.id),'row ID');
      const amount=(r.currency==='CNY'?'¥':'EUR ')+r.amount;
      assert(['CNY','EUR'].includes(r.currency) && /^\d+\.\d{2}$/.test(r.amount),'fixture amount');
      if (native) {
        assert(el.cells[1].textContent===amount && el.cells[2].textContent.endsWith(r.summary) &&
          [...el.querySelectorAll('button:enabled')].length===2 &&
          [...el.querySelectorAll('button')].every(b=>b.dataset.id===String(r.id)),'native fields');
      } else {
        assert(el.cells[1].textContent===r.observation_ids.join(', ') &&
          el.cells[3].textContent===(r.payer_account||'未提供') &&
          el.cells[4].textContent===(r.payee_account||'未提供') &&
          el.cells[5].textContent===amount &&
          el.cells[7].textContent===r.summary,'visible fields');
        if (r.source_ledger?.direction==='unknown') {
          const status=el.cells[6].textContent;
          assert(status.includes('方向未知') &&
            status.includes('资金影响未知')===(r.source_ledger.economic_effect==='unknown'),'unknown');
        }
      }
      return [String(r.id),r.observation_ids.map(String),r.payer_account,r.payee_account,
        r.amount,r.currency,r.summary,r.source_ledger?.direction,r.source_ledger?.economic_effect];
    });
    return {rows,members:p.members,page:p.page,status:p.root.querySelector('p').textContent,
      last:p.root.querySelector('[data-next]').disabled,first:p.root.querySelector('[data-prev]').disabled};
  }
  return {setup,transfer,inventory,focus,arm,finish,capture,coordinates};
})();
