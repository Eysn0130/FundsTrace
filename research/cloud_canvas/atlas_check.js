'use strict';
// Independent test in the downloaded HTML with all network access disabled.
// Inspect the real G6 boxes. Do not use the camera planner's grid or bounds.
window.atlasAudit=(()=>{
  const g=window.__g, bar=document.querySelector('#atlasBar');
  const canvas=g.get('canvas'), el=canvas.get('el');
  const entry=document.querySelector('#atlasStart');
  const number=bar.querySelector('input');
  const [back,next,go,read,exit]=bar.querySelectorAll('button');
  const check=(ok,what)=>{if(!ok) throw Error(what);};
  const camera=()=>[...g.get('group').getMatrix()];
  const initial=camera();
  const all=[...g.getNodes(),...g.getEdges()];
  const nodeCount=g.getNodes().length;
  const kept=()=>JSON.stringify(all.map(item=>{
    const m=item.getModel();
    return [m.id,m.source,m.target,m.x,m.y,m.label,m.labelManual,m.labelRatio,m.routeManual,
      m.controlPoints,m.data];
  }));
  const model=kept();
  const rows=all.map((item,i)=>{
    const group=item.getContainer();
    const text=group.get('children').find(s=>s.get('name')==='text-shape');
    check(text && text.get('visible')!==false && text.attr('text') && group.get('visible')!==false,
      'missing original caption '+i);
    return {i,item,text};
  });
  const labels=new Set(),bodies=new Set(),contacts=new Set(),pages=[];
  const ink={left:Infinity,right:-Infinity,top:Infinity,bottom:-Infinity};
  let minimum=Infinity,wrong=0,tested=0,zoom,maxClipped=0;
  const union=(b,m)=>{
    ink.left=Math.min(ink.left,(b.minX-m[6])/m[0]);ink.right=Math.max(ink.right,(b.maxX-m[6])/m[0]);
    ink.top=Math.min(ink.top,(b.minY-m[7])/m[4]);ink.bottom=Math.max(ink.bottom,(b.maxY-m[7])/m[4]);
  };
  const listed=new Set(), wrongIds=new Set();
  let rowPages=0,rowCount=0;
  const detail=document.querySelector('#atlasText'), dialog=document.querySelector('#atlasRows');
  const frame=()=>new Promise(ok=>requestAnimationFrame(ok));
  async function checkList(touched) {
    const before=camera();
    detail.click();
    check(dialog.open && dialog.contains(document.activeElement),'dialog focus');
    const list=dialog.querySelector('ol');
    const [close,prev,next]=dialog.querySelectorAll('button');
    const status=dialog.querySelector('output');
    const until=performance.now()+30000;
    while (status.value==='正在读取…' && performance.now()<until) await frame();
    let begin=0;
    do {
      const items=[...list.children], count=Math.min(50,touched.length-begin);
      check(items.length===count && dialog.open && list.start===begin+1 &&
        prev.disabled===(begin===0) && next.disabled===(begin+count===touched.length),
        'wrong rows: '+[begin,count,items.length,status.value]);
      check(list.scrollWidth<=list.clientWidth+1 && dialog.scrollWidth<=dialog.clientWidth+1,
        'horizontal overflow in caption list');
      rowPages++;rowCount+=count;
      for (let i=0;i<count;i++) {
        const entry=items[i], {item,text,i:id}=touched[begin+i], m=item.getModel();
        const node=id<nodeCount, index=Number(entry.dataset.index);
        const record=(node?DATA.nodes:DATA.edges)[index];
        const caption=entry.querySelector('[data-label]');
        check(record && entry.dataset.kind===(node?'node':'edge') && (node?
          m.id===record.id:m.source===record.source && m.target===record.target),
          'list identity mismatch '+id);
        check(entry.querySelector('strong').textContent===(node?'账户 '+m.id:m.source+' → '+m.target)
          && caption.textContent===text.attr('text') && caption.textContent===record.label &&
          parseFloat(getComputedStyle(caption).fontSize)>=14 && caption.offsetHeight>0,
          'list caption mismatch '+id);
        listed.add(id);
        if (!node) {
          const ids='流水编号 '+record.data.ids.map(String).join('、');
          check([...entry.children].some(e=>e.textContent===ids),'list lost flow IDs '+id);
        }
      }
      if (count) {
        const entry=items.at(-1),model=(entry.dataset.kind==='node'?DATA.nodes:DATA.edges)[entry.dataset.index];
        entry.querySelector('summary').click();
        while (!entry.querySelector('pre') && performance.now()<until) await frame();
        check(entry.querySelector('pre')?.textContent===JSON.stringify(model.data,null,2),
          'raw detail changed');
      }
      begin+=count;
      if (begin<touched.length) next.click();
    } while (begin<touched.length);
    if (begin>50) {
      prev.click();
      check(list.start===Math.floor((begin-1)/50)*50-49,'back page');
    }
    close.click();
    check(!dialog.open && camera().every((v,i)=>v===before[i]),'camera moved while reading');
  }
  async function measure(index) {
    check(!bar.hidden && !document.querySelector('#atlasError').textContent &&
      bar.getAttribute('aria-busy')==='false' && number.valueAsNumber===index,'wrong page '+index);
    check(back.getAttribute('aria-disabled')===String(index===1) &&
      next.getAttribute('aria-disabled')===String(index===Number(number.max)),'incorrect limits');
    const c=el.getBoundingClientRect(), b=bar.getBoundingClientRect();
    check(b.top>=c.top && b.left>=0 && b.right<=innerWidth && bar.scrollWidth<=bar.clientWidth+1,'toolbar');
    for (const control of [back,number,go,next,read,exit]) {
      const r=control.getBoundingClientRect();
      check(r.width>=24 && r.height>=24 && document.elementFromPoint(
        (r.left+r.right)/2,(r.top+r.bottom)/2)===control,'obscured control');
    }
    const m=camera();
    zoom??=m[0];
    check(zoom===m[0] && m[0]===m[4] && !m[1] && !m[3],'nonuniform camera');
    const h=Math.min(c.bottom,...['#legend','.wm'].map(id=>document.querySelector(id).getBoundingClientRect().top));
    // Use the actual visible rectangle, independent of the extra planner margins.
    const top=b.bottom-c.top, bottom=h-c.top, right=c.width;
    pages.push({left:-m[6]/zoom,right:(right-m[6])/zoom,top:(top-m[7])/zoom,bottom:(bottom-m[7])/zoom});
    const whole=r=>r.minX>=0 && r.minY>=top && r.maxX<=right && r.maxY<=bottom;
    const draw=[],touched=[];
    let clipped=0;
    for (const {i,item,text} of rows) {
      const body=item.getKeyShape().getCanvasBBox(),r=text.getCanvasBBox();
      if (index===1) {union(body,m);union(r,m);}
      if (i<nodeCount && whole(body)) bodies.add(i);
      if (r.maxX>0 && r.minX<right && r.minY<bottom && r.maxY>top) touched.push({item,text,i});
      if (!whole(r)) {
        if (r.maxX>0 && r.minX<right && r.minY<bottom && r.maxY>top) clipped++;
        continue;
      }
      check(item.getContainer().get('visible')!==false && text.get('visible')!==false &&
        text.attr('text')===item.getModel().label,'wrong text '+i);
      const size=text.attr('fontSize')*g.getZoom();
      check(size>=12,'tiny text '+i);
      minimum=Math.min(minimum,size);
      labels.add(i);
      for (const a of draw) if (a.r.minX<r.maxX && a.r.maxX>r.minX && a.r.maxY>r.minY && a.r.minY<r.maxY)
        contacts.add(a.i+'/'+i);
      draw.push({i,r,item});
    }
    maxClipped=Math.max(maxClipped,clipped);
    // One actual node caption and edge caption per populated page.
    for (const node of [true,false]) {
      const row=draw.find(o=>(o.i<nodeCount)===node);
      if (!row) continue;
      const r=row.r;
      const hit=canvas.getShape((r.minX+r.maxX)/2,(r.minY+r.maxY)/2,{type:'mousemove',buttons:0});
      tested++;
      if (hit?.get('parent')?.get('item')!==row.item) {wrong++;wrongIds.add(row.i);}
    }
    await checkList(touched);
    return {page:index,of:Number(number.max),whole:draw.length,seen:labels.size};
  }
  function coverage() {
    // Sweep every slab in world coordinates, covering the entire rectangular
    // extent, including edge segments between the observed labels.
    const eps=1e-6;
    const lines=[ink.top,ink.bottom,...pages.flatMap(r=>[r.top,r.bottom])].sort((a,b)=>a-b);
    check([ink.top,ink.bottom,ink.left,ink.right].every(Number.isFinite),'invalid world bounds');
    for (let i=1;i<lines.length;i++) {
      const y=(lines[i]+lines[i-1])/2;
      if (lines[i]-lines[i-1]<=eps || y<ink.top || y>ink.bottom) continue;
      let covered=ink.left;
      const active=pages.filter(r=>r.top<=y && r.bottom>=y).sort((a,b)=>a.left-b.left);
      for (const r of active) {
        if (r.left>covered+eps) break;
        covered=Math.max(covered,r.right);
      }
      check(covered>=ink.right-eps,'uncovered geometry at '+y);
    }
    check(labels.size===all.length && bodies.size===nodeCount,'incomplete whole views');
    check(listed.size===all.length && [...wrongIds].every(i=>listed.has(i)),'incomplete zone list');
    return {listed:listed.size,rowCount,rowPages,pickMisses:[...wrongIds].slice(0,5),
      pages:pages.length,labels:labels.size,nodes:bodies.size,minimum,zoom,maxClipped,
      overlaps:contacts.size,sampled:tested,wrong};
  }
  function restored() {
    check(bar.hidden && entry.getAttribute('aria-expanded')==='false','toolbar retained');
    check(model===kept(),'offline graph changed');
    const error=Math.max(...camera().map((v,i)=>Math.abs(v-initial[i])));
    check(error<1e-8,'camera changed '+error);
    return error;
  }
  // Separate browser input delay and in-page travel from Playwright wall time.
  // Each observed key must lead to one busy transition and two rendered turns.
  const samples=[];
  let pending=null;
  function arm() {
    check(!pending && !bar.hidden && bar.getAttribute('aria-busy')==='false','invalid timing start');
    const record=pending={busy:false};
    next.addEventListener('keydown',event=>{
      check(event.isTrusted && event.code==='Space','expected a real next-region command');
      const start=performance.now();
      let last=start,gap=0,ticks=0;
      const interval=t=>{
        gap=Math.max(gap,t-last);
        last=t;
      };
      function tick() {
        if (pending!==record) return;
        interval(performance.now());
        ticks++;
        requestAnimationFrame(tick);
      }
      requestAnimationFrame(tick);
      const changed=new MutationObserver(()=>{
        if (bar.getAttribute('aria-busy')==='true') record.busy=true;
        else if (record.busy && bar.getAttribute('aria-busy')==='false') {
          const end=performance.now();
          interval(end);
          changed.disconnect();
          pending=null;
          samples.push({queue:start-event.timeStamp,ready:end-event.timeStamp,gap,ticks});
        }
      });
      changed.observe(bar,{attributes:true,attributeFilter:['aria-busy']});
    },{once:true,capture:true});
  }
  function timings() {
    check(!pending && samples.every(r=>r.ticks>=2 && r.queue>=0 && r.ready>=r.queue &&
      r.gap>=0 && r.gap<=r.ready+.01),'missing key or presentation');
    return samples;
  }
  return {measure,coverage,restored,arm,timings};
})();
