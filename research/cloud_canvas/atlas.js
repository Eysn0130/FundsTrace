'use strict';
// Included only in the optional offline HTML. Work entirely in the existing
// G6 graph. A zone is a camera translation at the measured reading scale.
// Every node group and every visible caption must fit inside the overlap.
window.createCanvasAtlas=function installAtlas({graph,make,button,topbar,reader,panel,closeReader,showZoneRow}) {
  const style=make('style',null,document.head);
  style.textContent=[
    '#atlasStart,#atlasBar button,#atlasBar input{box-sizing:border-box;border:1px solid #647792;background:#273242;color:#eff5fe;border-radius:6px;padding:5px 10px;min-height:34px;font:inherit}',
    '#atlasStart,#atlasBar button{cursor:pointer;white-space:nowrap}',
    '#atlasStart[aria-expanded=true],#atlasBar button:hover{background:#314968}',
    '#atlasBar button[aria-disabled=true]{color:#a9b4c6;cursor:default;background:#202a37}',
    '#atlasStart:focus-visible,#atlasBar :focus-visible{outline:2px solid #9bceff;outline-offset:2px}',
    '#atlasBar,#atlasError{box-sizing:border-box;position:fixed;z-index:12;left:50%;transform:translateX(-50%);max-width:calc(100% - 20px);width:max-content;background:#161f2e;color:#f4f7fc;padding:8px 10px;border:1px solid #647792;border-radius:8px;font:14px/1.45 system-ui,sans-serif}',
    '#atlasBar:not([hidden]){display:flex;align-items:center;justify-content:center;gap:8px;flex-wrap:wrap}',
    '#atlasBar output{font-variant-numeric:tabular-nums;display:grid;align-items:center;min-height:3em;text-align:center;width:13em;max-width:100%}',
    '#atlasBar input{width:7em;background:#101720}',
    '#atlasError{max-height:50dvh;overflow:auto}',
    '#atlasRows{background:#161f2e;color:#eff5fe;border:1px solid #586d8b;border-radius:12px;box-sizing:border-box;width:min(42rem,calc(100% - 24px));max-height:90dvh;overflow:auto;padding:0;font:15px/1.55 system-ui,sans-serif;color-scheme:dark}',
    '#atlasRows[open]{display:flex;flex-direction:column}',
    '#atlasRows::backdrop{background:#070b14b8}',
    '#atlasRows header,#atlasRows footer{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;gap:8px;flex-wrap:wrap}',
    '#atlasRows button{font:inherit;color:inherit;border:1px solid #657c9c;border-radius:6px;background:#263a54;padding:6px 12px;cursor:pointer}',
    '#atlasRows button:disabled{color:#98aaba;cursor:default}',
    '#atlasRows :focus-visible{outline:2px solid #9bceff;outline-offset:2px}',
    '#atlasRows ol{overflow:auto;margin:0 8px;padding:0 16px 0 44px;background:#0f1724;overscroll-behavior:contain;min-height:6em;border-radius:6px}',
    '#atlasRows li{padding:12px 0;overflow-wrap:anywhere;white-space:pre-wrap;border-bottom:1px solid #3d4f66;font-variant-numeric:tabular-nums}',
    '#atlasRows li strong{color:#acd5ff}',
    '#atlasRows pre{white-space:pre-wrap;font:14px/1.5 monospace}',
    '#atlasRows summary{padding-top:6px;color:#b2d7ff;cursor:pointer}',
    '@media(max-width:780px){#atlasBar:not([hidden]){display:grid;grid-template-columns:repeat(4,auto)}#atlasBar output{grid-column:span 2;width:100%;min-height:2em}}',
    '#atlasError:empty{display:none}'
  ].join('\n');
  const trigger=button(topbar,'分区看图',()=>session?leave(true,true):start());
  trigger.id='atlasStart';
  trigger.setAttribute('aria-controls','atlasBar');
  trigger.setAttribute('aria-expanded','false');
  const bar=make('nav',null,document.body);
  bar.id='atlasBar';
  bar.setAttribute('aria-label','原图分区');
  bar.hidden=true;
  const back=button(bar,'上一区',()=>move(-1));
  const info=make('output',null,bar);
  info.setAttribute('aria-live','polite');
  const next=button(bar,'下一区',()=>move(1));
  const number=make('input',null,bar);
  number.type='number';number.min='1';number.required=true;number.step='1';
  number.setAttribute('aria-label','分区序号');
  const go=button(bar,'转到',jump);
  // Resolve overlaps by listing every intersecting original caption. The
  // G6 owner at a point is intentionally irrelevant to this membership.
  const detail=button(bar,'本区文字',readHere);
  detail.id='atlasText';
  detail.setAttribute('aria-haspopup','dialog');
  const dialog=make('dialog',null,document.body);
  dialog.id='atlasRows';
  dialog.setAttribute('aria-labelledby','atlasRowTitle');
  const top=make('header',null,dialog);
  const title=make('strong','本区文字',top);
  title.id='atlasRowTitle';
  const dismiss=button(top,'返回图谱',()=>dialog.close());
  dismiss.autofocus=true;
  const scroll=make('ol',null,dialog);
  scroll.tabIndex=0;
  const foot=make('footer',null,dialog);
  const earlier=button(foot,'上一页',()=>readPage(offset-50));
  const status=make('output',null,foot);
  const later=button(foot,'下一页',()=>readPage(offset+50));
  let task=null,offset=0;
  dialog.addEventListener('close',()=>{
    if (dialog.open) return;
    task=null;
    scroll.replaceChildren();
  });
  function readPage(n) {
    if (!task?.rows || !dialog.open) return;
    const {rows}=task;
    offset=Math.max(0,n);
    const end=Math.min(offset+50,rows.length);
    earlier.disabled=offset===0;
    later.disabled=end>=rows.length;
    status.value=rows.length?(offset+1)+'–'+end+' / '+rows.length:'本区没有文字';
    scroll.replaceChildren();
    scroll.start=offset+1;
    for (const item of rows.slice(offset,end)) showZoneRow(scroll,item);
    scroll.scrollTop=0;
  }
  async function readHere() {
    const s=session;
    if (!s?.ready || dialog.open) return;
    const current=task={};
    title.textContent='第 '+(s.page+1)+' 区 · 本区文字';
    earlier.disabled=later.disabled=true;
    scroll.replaceChildren();
    status.value='正在读取…';
    dialog.showModal();
    try {
      const r=element.getBoundingClientRect();
      const a=bar.getBoundingClientRect().bottom-r.top;
      const z=Math.min(r.bottom,document.getElementById('legend').getBoundingClientRect().top,
        document.querySelector('.wm').getBoundingClientRect().top)-r.top;
      let last=performance.now();
      const found=[];
      for (let i=0;i<s.captions.length;i++) {
        if (i%128===0 && performance.now()-last>10) {
          await yieldToMain();
          if (task!==current || session!==s || !dialog.open) return;
          last=performance.now();
        }
        const {shape,item}=s.captions[i],b=shape.getCanvasBBox();
        if (b.maxX>0 && b.minX<r.width && b.minY<z && b.maxY>a) found.push(item);
      }
      current.rows=found;
      readPage(0);
    } catch (_) {
      if (task!==current) return;
      task=null;
      scroll.replaceChildren();
      earlier.disabled=later.disabled=true;
      status.value='无法核对原图，请使用逐条阅读';
    }
  }
  const exit=button(bar,'退出并还原',()=>leave(true,true));
  exit.id='atlasExit';
  const note=make('div',null,document.body);
  note.id='atlasError';
  note.setAttribute('role','status');
  const element=graph.get('canvas').get('el');
  const matrix=()=>graph.get('group').getMatrix().slice();
  const tick=()=>new Promise(resolve=>requestAnimationFrame(resolve));
  const yieldToMain=()=>globalThis.scheduler?.yield?.()??new Promise(resolve=>setTimeout(resolve,0));
  let session=null, applying=false;
  function camera(work) {
    applying=true;
    try {work();} finally {applying=false;}
  }
  function leave(restore,focus) {
    const old=session;
    session=null;
    task=null;
    if (dialog.open) dialog.close();
    trigger.setAttribute('aria-expanded','false');
    bar.hidden=true;
    bar.removeAttribute('aria-busy');
    note.textContent='';
    if (restore && old && !graph.destroyed) camera(()=>{
      const m=old.saved;
      if (Math.abs(m[0]-graph.getZoom())>1e-12) graph.zoomTo(m[0]);
      const after=matrix();
      graph.translate(m[6]-after[6],m[7]-after[7]);
    });
    if (focus) trigger.focus();
  }
  function manual() {
    // A genuine drag, wheel or refit takes ownership of the new camera.
    if (session && !applying) leave(false,false);
  }
  graph.on('viewportchange',manual);
  graph.on('node:dragstart',manual);
  window.addEventListener('resize',manual);
  reader.addEventListener('click',()=>leave(true,false),true);
  window.addEventListener('keydown',event=>{
    if (!session || dialog.open || event.isComposing || event.defaultPrevented) return;
    if (event.key==='Escape') {
      event.preventDefault();leave(true,true);
    } else if (bar.contains(event.target) && event.target!==number &&
        !event.altKey && !event.ctrlKey && !event.metaKey &&
        (event.key==='ArrowLeft' || event.key==='ArrowRight')) {
      event.preventDefault();move(event.key==='ArrowLeft'?-1:1);
    }
  });
  number.addEventListener('keydown',e=>{
    if (e.key==='Enter' && !e.isComposing) {e.preventDefault();jump();}
  });
  function move(amount) {
    if (session?.ready) show(session,session.page+amount);
  }
  function jump() {
    if (session?.ready && number.reportValidity()) show(session,number.valueAsNumber-1);
  }
  function enabled(control,yes) {control.setAttribute('aria-disabled',String(!yes));}
  function pending(s) {
    s.ready=false;bar.setAttribute('aria-busy','true');
    for (const c of [back,next,go,detail]) enabled(c,false);
  }
  function unable(s) {
    if (s!==session) return;
    leave(true,true);
    note.style.top=(element.getBoundingClientRect().top+8)+'px';
    note.textContent='此窗口无法完整显示分区。请扩大窗口或使用逐条阅读。';
  }
  function usable() {
    const r=element.getBoundingClientRect(), legend=document.getElementById('legend');
    const mark=document.querySelector('.wm');
    const top=Math.max(r.top,bar.getBoundingClientRect().bottom)+12;
    const bottom=Math.min(r.bottom,legend.getBoundingClientRect().top,mark.getBoundingClientRect().top)-12;
    if (Math.abs(r.width-graph.getWidth())>1 || Math.abs(r.height-graph.getHeight())>1)
      throw Error('unexpected drawing scale');
    return {left:12,top:top-r.top,width:r.width-24,height:bottom-top};
  }
  // Adjacent drawing windows overlap by at least the largest single
  // label/node on that axis, plus a margin. A Cartesian grid therefore
  // contains a complete view of each such item, even on a four-way seam.
  function spans(lo,hi,largest,room) {
    if (![lo,hi,largest,room].every(Number.isFinite) || hi<lo || room<=largest+8)
      throw Error('no room for an intact caption');
    const first=lo-4, distance=hi-lo+8-room;
    if (distance<=0) return {count:1,at:()=>(lo+hi-room)/2};
    const n=Math.ceil(distance/(room-largest-8));
    return {count:n+1,at:i=>first+(i/n)*distance};
  }
  async function prepare(s) {
    const items=[...graph.getNodes(),...graph.getEdges()],captions=[];
    const nodes=graph.getNodes().length;
    let min=Infinity, visible=0, x1=Infinity, y1=Infinity, x2=-Infinity, y2=-Infinity;
    let widest=0,tallest=0;
    const text=item=>item.getContainer().get('children').find(shape=>
      shape.get('name')==='text-shape' && shape.get('visible')!==false && shape.attr('text'));
    function include(shape,whole) {
      const r=shape.getCanvasBBox();
      if (!r || ![r.minX,r.minY,r.maxX,r.maxY].every(Number.isFinite) ||
          r.maxX<r.minX || r.maxY<r.minY) throw Error('invalid item');
      x1=Math.min(x1,r.minX);y1=Math.min(y1,r.minY);
      x2=Math.max(x2,r.maxX);y2=Math.max(y2,r.maxY);
      if (whole) {
        widest=Math.max(widest,r.maxX-r.minX);
        tallest=Math.max(tallest,r.maxY-r.minY);
      }
    }
    for (let pass=0;pass<2;pass++) {
      let last=performance.now();
      for (let i=0;i<items.length;i++) {
        if (i%64===0 && performance.now()-last>10) {
          await yieldToMain();
          if (s!==session) return;
          last=performance.now();
        }
        const item=items[i], group=item.getContainer();
        if (group.get('visible')===false) continue;
        const label=text(item);
        if (pass===0) {
          if (label) {
            const size=Number(label.attr('fontSize'));
            if (!(size>0 && Number.isFinite(size))) throw Error('invalid font');
            min=Math.min(min,size);visible++;
          }
        } else {
          include(group,i<nodes);
          if (label) {
            if (Number(label.attr('fontSize'))*graph.getZoom()<12) throw Error('scale clamped');
            include(label,true);
            captions.push({shape:label,item,b:label.getCanvasBBox()});
          }
        }
      }
      if (pass===0) {
        if (!visible) throw Error('no visible text');
        camera(()=>graph.zoomTo(Math.max(1,13/min)));
        await tick();await tick();
        if (s!==session) return;
      }
    }
    const space=usable(), start=matrix();
    const x=spans(x1,x2,widest,space.width),y=spans(y1,y2,tallest,space.height);
    const count=x.count*y.count;
    if (!Number.isSafeInteger(count) || count<=0) throw Error('invalid span count');
    // Open at the first tile with a complete caption. Retain the physical
    // row / column numbering and every intervening path-only tile.
    function first(span,room,lo,hi) {
      let a=0,b=span.count-1;
      while (a<b) {
        const m=a+Math.floor((b-a)/2);
        if (span.at(m)+room<hi) a=m+1; else b=m;
      }
      if (span.at(a)>lo || span.at(a)+room<hi) throw Error('uncovered text');
      return a;
    }
    let page=count,last=performance.now();
    for (let i=0;i<captions.length;i++) {
      if (i%512===0 && performance.now()-last>10) {
        await yieldToMain();
        if (s!==session) return;
        last=performance.now();
      }
      const {b}=captions[i];
      const col=first(x,space.width,b.minX,b.maxX),row=first(y,space.height,b.minY,b.maxY);
      page=Math.min(page,row*x.count+col);
    }
    if (page===count) throw Error('no complete captions');
    Object.assign(s,{space,x,y,count,start,captions});
    number.max=String(count);
    await show(s,page,true);
  }
  async function show(s,index,initial=false) {
    if (s!==session || !Number.isSafeInteger(index) || index<0 || index>=s.count) return;
    pending(s);
    try {
      const {space,x,y,start,count}=s, row=Math.floor(index/x.count), col=index%x.count;
      s.page=index;
      number.value=String(index+1);
      info.value='第 '+(index+1)+' / '+count+' 区 · '+(row+1)+' 行 '+(col+1)+' 列';
      const area=usable();
      if (area.top>space.top || area.height<space.height || area.width<space.width) throw Error('resized');
      const m=matrix();
      camera(()=>graph.translate(start[6]-m[6]+space.left-x.at(col),
        start[7]-m[7]+space.top-y.at(row)));
      await tick();await tick();
      if (s!==session) return;
      enabled(back,index>0);enabled(next,index+1<count);enabled(go,true);enabled(detail,true);
      s.ready=true;bar.setAttribute('aria-busy','false');
      if (initial && document.activeElement===exit) (index+1<count?next:detail).focus();
    } catch (_) {unable(s);}
  }
  function start() {
    if (!panel.hidden) closeReader();
    if (session || graph.destroyed) return;
    note.textContent='';
    const s=session={saved:matrix()};
    pending(s);
    trigger.setAttribute('aria-expanded','true');
    bar.style.top=(element.getBoundingClientRect().top+8)+'px';
    bar.hidden=false;
    info.value='正在测量…';number.value='';
    exit.focus();
    prepare(s).catch(()=>unable(s));
  }
};
