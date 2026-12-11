// References belong to the displayed document occurrence. The parent owns the
// conversation draft and assigns its numbers; this surface owns only anchors.
const FILE = '[data-textpreview-state=text][data-textpreview-url^="dsh-resource://file/session/"]';
const BODY = '[data-textpreview-body]';
const BROWSER = 'iframe[data-sidebar-browser-frame="iframe"]';
const AREA = '[data-pdf-page] [data-document-zoom-surface],[data-image-preview] img,[data-office-viewport] [data-office-surface],.ftc-board .react-flow__pane,iframe[data-html-preview]';
const LIMIT = 4000;
const visible = node => node?.isConnected && node.checkVisibility() && node.getBoundingClientRect().width > 0;
const rectOf = node => node?.getBoundingClientRect();
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};
function relativePath(root, node) {
  const path = [];
  for (; node !== root; node = node.parentNode) {
    if (!node?.parentNode || path.length === 64) return null;
    path.unshift(Array.prototype.indexOf.call(node.parentNode.childNodes, node));
  }
  return path;
}
function nodeAt(root, path) {
  if (!Array.isArray(path) || path.length > 64) return null;
  for (const index of path) root = root?.childNodes[index];
  return root;
}
function fileSource(file) {
  const resource = file.dataset.textpreviewUrl;
  let title;
  try { title = decodeURIComponent(resource.split('/').pop()); } catch { return null; }
  return {kind: 'file', resource, title};
}
function textSignature(text) {
  // Selection.toString includes block separators that Range.toString omits.
  // Keep the range's content signature to validate both endpoints on remount.
  let hash=2166136261;
  for (let i=0;i<text.length;i++) hash=Math.imul(hash^text.charCodeAt(i),16777619);
  return text.length+'/'+(hash>>>0).toString(16);
}
function locationOf(element) {
  const page = element.closest('[data-pdf-page]')?.dataset.pdfPage;
  const line = element.closest('[data-textpreview-line]')?.dataset.textpreviewLine;
  return page ? '第 ' + page + ' 页' : line ? '第 ' + line + ' 行' : '';
}
function textAnchor(body, selection) {
  if (!selection || selection.isCollapsed || selection.rangeCount !== 1) return null;
  const range = selection.getRangeAt(0);
  if (!body.contains(range.startContainer) || !body.contains(range.endContainer)) return null;
  const excerpt = selection.toString();
  if (excerpt.length>LIMIT) return {tooLarge:true,rect:range.getBoundingClientRect()};
  if (!excerpt.trim()) return null;
  const start = relativePath(body, range.startContainer), end = relativePath(body, range.endContainer);
  if (!start || !end) return null;
  const element = range.startContainer.parentElement;
  const loc = {type:'text',start,end,from:range.startOffset,to:range.endOffset,signature:textSignature(range.toString())};
  return {loc, excerpt, location:locationOf(element), rect:range.getBoundingClientRect()};
}
function selectedSheet(body) {
  const grid = body.querySelector('[data-excel-preview]'), area = grid?.querySelector('#luckysheet-cell-selected-boxs .luckysheet-cell-selected:last-child');
  const address = grid?.querySelector('.fortune-name-box')?.textContent.trim();
  const sheet = grid?.querySelector('.luckysheet-sheets-item-active .luckysheet-sheets-item-name')?.textContent.trim();
  if (!area || !address || !sheet) return null;
  return {grid,area,address,sheet};
}
function sheetAnchor(body, target) {
  const cell = selectedSheet(body);
  if (!cell) return null;
  const {grid,area,address,sheet} = cell, basis = area.parentElement;
  // The selection overlay lives in the sheet's scrolling cell plane. Its own
  // position changes on the next selection, so retain geometry in that plane.
  const rect = rectOf(area), base = rectOf(basis);
  const single = /^[A-Z]+[1-9][0-9]*$/.test(address);
  const spoken = grid.querySelector('#sr-selection')?.textContent || '';
  const prefix=address.replace(/([A-Z]+)(\d+)/g,'$1. $2')+' ';
  const value=single && spoken.startsWith(prefix) ? spoken.slice(prefix.length) : '';
  const rowHeader=target.closest('.fortune-row-header'),colHeader=target.closest('.fortune-col-header');
  const kind=rowHeader?'行':colHeader?'列':'';
  const location = sheet + ' · ' + (kind ? kind+' '+address : address);
  const scrollX=grid.querySelector('.luckysheet-scrollbar-x')?.scrollLeft || 0;
  const scrollY=grid.querySelector('.luckysheet-scrollbar-y')?.scrollTop || 0;
  if (value.length>LIMIT) return {tooLarge:true,rect};
  return {loc:{type:'sheet', sheet, address, x:rect.x-base.x+scrollX, y:rect.y-base.y+scrollY, w:rect.width, h:rect.height},
    excerpt:single ? value || '此单元格无显示值' : '所选范围：'+location, location, rect};
}
function regionAnchor(body, area, x1, y1, x2, y2) {
  const box = rectOf(area), path = relativePath(body, area);
  if (!path || !box?.width || !box.height) return null;
  const ratio = n => Math.max(0, Math.min(1, n));
  const a = ratio((Math.min(x1,x2)-box.x)/box.width), b = ratio((Math.min(y1,y2)-box.y)/box.height);
  const c = ratio((Math.max(x1,x2)-box.x)/box.width), d = ratio((Math.max(y1,y2)-box.y)/box.height);
  if ((c-a)*box.width < 3 || (d-b)*box.height < 3) return null;
  const selectedPart = body.querySelector('[role=tab][aria-selected=true]')?.textContent.trim() || '';
  const page = locationOf(area) || selectedPart;
  const location = (page ? page + ' · ' : '') + '区域 ' + [a,b,c,d].map(n => Math.round(n*100)+'%').join('，');
  return {loc:{type:'region',path,a,b,c,d,selectedPart}, location,excerpt:location,
    rect:new DOMRect(box.x+a*box.width,box.y+b*box.height,(c-a)*box.width,(d-b)*box.height)};
}
function rectFor(body, loc) {
  if (loc.type === 'text') {
    const start = nodeAt(body, loc.start), end = nodeAt(body,loc.end);
    if (!start || !end) return null;
    const range = new Range();
    try { range.setStart(start,loc.from); range.setEnd(end,loc.to); } catch { return null; }
    // A changed or reloaded document must still contain the quoted characters.
    return textSignature(range.toString()) === loc.signature ? range.getBoundingClientRect() : null;
  }
  if (loc.type === 'sheet') {
    const cell = selectedSheet(body);
    if (!cell || cell.sheet !== loc.sheet) return null;
    const base = rectOf(cell.area.parentElement);
    const scrollX=cell.grid.querySelector('.luckysheet-scrollbar-x')?.scrollLeft || 0;
    const scrollY=cell.grid.querySelector('.luckysheet-scrollbar-y')?.scrollTop || 0;
    return new DOMRect(base.x+loc.x-scrollX,base.y+loc.y-scrollY,loc.w,loc.h);
  }
  if (loc.type === 'region') {
    const area = nodeAt(body,loc.path);
    if (!area?.matches?.(AREA) || !visible(area) ||
        loc.selectedPart !== (body.querySelector('[role=tab][aria-selected=true]')?.textContent.trim() || '')) return null;
    const box = rectOf(area);
    return new DOMRect(box.x+loc.a*box.width,box.y+loc.b*box.height,(loc.c-loc.a)*box.width,(loc.d-loc.b)*box.height);
  }
  return null;
}
function webResource(frame) {
  try {
    const url = new URL(frame.src);
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password && url.origin !== location.origin ? url.origin + url.pathname : null;
  } catch { return null; }
}

export function mountPreviewAnnotations(ctx, {createElement,useMemo}) {
  if (window.parent === window || window.parent.location.origin !== location.origin) return () => {};
  const send = (type, data) => window.parent.postMessage({type:'fundstrace-preview:' + type,...data}, location.origin);
  const life = new AbortController(), signal = life.signal;
  const layer = el('div','ft-ref-layer'), menu = el('div','ft-ref-menu'), box = el('div','ft-ref-box');
  const tip = el('div','ft-ref-tip'), markers = el('div','ft-ref-markers'), shield = el('div','ft-ref-picker');
  const stylesheet = el('link',''); stylesheet.rel='stylesheet'; stylesheet.href='/__agent/ui/preview-annotations.css'; document.head.append(stylesheet);
  layer.append(box,shield,markers,menu,tip); document.body.append(layer);
  tip.setAttribute('role','tooltip'); tip.id='ft-preview-reference-description';
  tip.hidden = shield.hidden = box.hidden = menu.hidden = true;
  const quote = el('button','','引用到对话'), comment = el('button','','写注释');
  quote.type=comment.type='button'; menu.append(quote,comment);
  // Both built-in spreadsheet slots supply the very bytes they render. A
  // higher-priority entry delegates to that same registered component, with
  // its locale and limits, retaining the bytes only for its mounted occurrence.
  const sheetBytes=new WeakMap(), sheetVersions=new WeakMap(), slotDisposers=[];
  function version(bytes) {
    let known=sheetVersions.get(bytes);
    if (!known) {
      known={value:null};sheetVersions.set(bytes,known);
      known.ready=crypto.subtle.digest('SHA-256',bytes).then(hash => {
        known.value=Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,'0')).join('');
        redraw();return known.value;
      });
    }
    return known;
  }
  const viewer='@deepseek-ai/dsh-client-ui-sidebar-documentpreview/';
  for (const [seat,key] of [['sidebar.right.tab.document',viewer+'excel'],['sidebar.right.tab.document.office.spreadsheet',viewer+'office']]) {
    let dispose;
    const install=() => {
      const upstream=ctx.slots.entries(seat).find(item => item.options.key===key && item.locale==='sidebarExcel');
      if (!upstream || dispose) return;
      const Body=props=>createElement('div',{style:{display:'contents'},'data-ft-sheet-body':'',ref:node=>{
        if (node && props.content.kind==='bytes') sheetBytes.set(node,props.content.data);
      }},createElement(upstream.component,props));
      dispose=()=>{};
      dispose=ctx.slots.register({name:seat,key,priority:-1,locale:upstream.locale,inject:upstream.inject},Body);
    };
    const stop=ctx.slots.subscribe(seat, install); install();
    slotDisposers.push(()=>{stop();dispose?.();});
  }
  // The optional upstream native Office slot owns its document lease and its
  // ordered input queue. Observe the selection reader that this specific
  // mounted view binds; never open another document or read the OS clipboard.
  const nativeReaders=new WeakMap();
  const nativeSeat='sidebar.right.tab.document.office.native';
  let stopNative;
  function mountNative() {
    const entry=ctx.slots.entries(nativeSeat).find(e=>e.locale==='desktopOffice');
    if (!entry || stopNative) return;
    function NativeBody(props) {
      const {tab}=props.useTabInfo();
      const adapter=useMemo(()=>{
        let current;
        const service=props.office.connection;
        const connection=new Proxy(service,{get(target,field) {
          if (field==='document') return (identify,queue,update)=>{
            const actions=target.document(identify,queue,update);
            if (queue) current={identify,actions};
            return actions;
          };
          const member=Reflect.get(target,field,target);
          return typeof member==='function' ? member.bind(target) : member;
        }});
        return {office:{...props.office,connection},async selected() {
          const held=current;
          if (!held || tab.signal.aborted) return null;
          const id=held.identify(), reply=await held.actions.selection('text/plain;charset=utf-8');
          return !tab.signal.aborted && held===current && id===held.identify() && reply.documentId===id ? reply.text : null;
        }};
      },[props.office,tab.signal,props.content.revision]);
      return createElement('div',{style:{display:'contents'},'data-ft-native-office':'',ref:node=>{
        if (node) nativeReaders.set(node,adapter.selected);
      }},createElement(entry.component,{...props,office:adapter.office}));
    }
    stopNative=()=>{};
    stopNative=ctx.slots.register({name:nativeSeat,priority:-1,locale:entry.locale,store:entry.store,inject:entry.inject},NativeBody);
  }
  const stopWatchingNative=ctx.slots.subscribe(nativeSeat,mountNative);mountNative();
  slotDisposers.push(()=>{stopWatchingNative();stopNative?.();});
  const controls = new Map(), buttons = new Map();
  const webInfo = new WeakMap();
  let active = null, context = '', items = [], pending = null, picking = null, drag = null;
  let renderFrame = 0, sweepFrame = 0, hoverToken = 0, webUpdate = 0, selectionContext = '', held = null;
  function hideMenu() { pending=null; menu.hidden=true; }
  function stopPicker() {
    if (picking) controls.get(picking.root)?.setAttribute('aria-pressed','false');
    picking=null; drag=null; delete box.dataset.label; hoverToken++; box.hidden=true; shield.hidden=true;
  }
  function resetMarks() {
    webUpdate++; buttons.clear(); markers.replaceChildren(); items=[]; tip.hidden=true;
  }
  function activate(root, source) {
    if (!source || (active?.root === root && active.source.resource === source.resource)) return;
    hideMenu(); stopPicker(); resetMarks(); context='';
    active={root,source}; send('annotations-request',{kind:source.kind,resource:source.resource});
  }
  function shown() { return visible(active?.root) && visible(window.frameElement) && (!active.root.matches(FILE) || active.root.dataset.textpreviewUrl===active.source.resource); }
  function start(root) {
    if (root.matches(FILE)) {
      const source = fileSource(root);
      if (source) activate(root,source);
    } else {
      const resource = webInfo.get(root)?.resource || webResource(root);
      if (resource) activate(root,{kind:'web',resource,title:new URL(resource).hostname});
    }
  }
  function align(node, left, top) {
    node.style.left=Math.round(left)+'px'; node.style.top=Math.round(top)+'px';
  }
  function cover(node, rect) {
    align(node,rect.x,rect.y); node.style.width=Math.max(0,rect.width)+'px'; node.style.height=Math.max(0,rect.height)+'px'; node.hidden=false;
  }
  function showMenu(capture, at, token) {
    if (!shown() || !token || token !== context || !capture) return;
    if (capture.tooLarge) {
      hideMenu();tip.textContent='选区内容过长，请缩小选区后引用（最多 4000 字）。';tip.hidden=false;
      align(tip,Math.max(4,Math.min(innerWidth-tip.offsetWidth-4,at.x)),Math.max(4,Math.min(innerHeight-tip.offsetHeight-4,at.y+9)));
      return;
    }
    pending={source:{...active.source,location:capture.location,excerpt:capture.excerpt,locator:JSON.stringify(capture.loc)},context,root:active.root};
    menu.hidden = false;
    align(menu,Math.max(4,Math.min(innerWidth-menu.offsetWidth-4,at.x)),Math.max(4,Math.min(innerHeight-menu.offsetHeight-4,at.y+9)));
  }
  for (const [button, action] of [[quote,'quote'],[comment,'comment']]) {
    button.addEventListener('pointerdown', event => event.preventDefault(), {signal});
    button.addEventListener('click', async event => {
      if (!event.isTrusted || !pending || !shown() || pending.root !== active.root || pending.context !== context) return;
      const selected=pending, source={...pending.source};
      const loc=JSON.parse(source.locator), bytes=sheetBytes.get(active.root.querySelector('[data-ft-sheet-body]'));
      const singleCell=/^[A-Z]+[1-9][0-9]*$/.test(loc.address);
      const unavailable=() => {
        if (pending!==selected || context!==selected.context) return;
        const at=rectOf(menu);hideMenu();tip.textContent='无法核对这一选区的显示值，请缩小范围或选择单元格。';
        tip.hidden=false;align(tip,Math.max(4,Math.min(innerWidth-tip.offsetWidth-4,at.x)),Math.max(4,at.y));
      };
      if (loc.nativeSelection) {
        const reader=nativeReaders.get(active.root.querySelector('[data-ft-native-office]'));
        let text;
        try {text=await reader?.();} catch { /* the lease may already be gone */ }
        if (pending!==selected || context!==selected.context) return;
        if (typeof text==='string' && text.length>LIMIT) {showMenu({tooLarge:true},{x:rectOf(menu).x,y:rectOf(menu).y},context);return;}
        if (text) source.excerpt=text;
      }
      if (loc.type==='sheet' && !singleCell) {
        if (!bytes || bytes.byteLength>8*1024*1024) {unavailable();return;}
        menu.inert=true;
        try {
          const kind=source.title.split('.').pop().toLowerCase();
          const body=new Blob([JSON.stringify({kind,sheet:loc.sheet,address:loc.address})+'\n',bytes]);
          const response=await fetch('fundstrace-sheet-quote',{method:'POST',body,signal});
          if (response.status===413 && pending===selected && context===selected.context) {
            showMenu({tooLarge:true},{x:rectOf(menu).x,y:rectOf(menu).y},context); return;
          }
          if (response.ok) {
            const {text}=await response.json();
            source.excerpt=text || '所选范围无显示值';
          } else { unavailable();return; }
        } catch { unavailable();return; }
        finally {menu.inert=false;}
      }
      if (loc.type==='sheet' && bytes) {
        loc.version=await version(bytes).ready;
        source.locator=JSON.stringify(loc);
      }
      if (pending!==selected || context!==selected.context || !shown() || active.root!==selected.root ||
          (active.root.matches(FILE) && active.root.dataset.textpreviewUrl!==source.resource)) return;
      send('annotate',{source,action,context}); hideMenu();
    },{signal});
  }
  function describe(button, item) {
    tip.textContent=item.comment || item.source.excerpt || item.source.location;
    if (!tip.textContent) return;
    tip.hidden=false;
    const b=rectOf(button);
    align(tip,Math.max(4,Math.min(innerWidth-tip.offsetWidth-4,b.x)), Math.max(4,Math.min(innerHeight-tip.offsetHeight-4,b.bottom+4)));
    button.setAttribute('aria-describedby',tip.id);
  }
  function place(item, rect, boundary) {
    let button=buttons.get(item.id);
    // Clip the pin to the same scrollport as its source, including split panes.
    if (!rect || !boundary || rect.right <= boundary.left || rect.left >= boundary.right ||
        rect.bottom <= boundary.top || rect.top >= boundary.bottom || !shown()) {
      if (button) button.hidden=true;
      return;
    }
    if (!button) {
      button=el('button','ft-ref-pin'); button.type='button'; buttons.set(item.id,button); markers.append(button);
      button.addEventListener('pointerenter',() => describe(button,button.ftItem),{signal});
      button.addEventListener('focus',() => describe(button,button.ftItem),{signal});
      const hide = () => {tip.hidden=true;button.removeAttribute('aria-describedby');};
      button.addEventListener('pointerleave',hide,{signal}); button.addEventListener('blur',hide,{signal});
      button.addEventListener('click',event => {
        if (event.isTrusted && shown() && items.includes(button.ftItem)) send('annotation-focus',{id:button.ftItem.id,context});
      },{signal});
    }
    button.ftItem=item; button.hidden=false; button.textContent=String(item.number);
    button.setAttribute('aria-label','引用 '+item.number);
    if (!tip.hidden && (button.matches(':hover') || document.activeElement===button)) describe(button,item);
    align(button,Math.max(boundary.left, Math.min(boundary.right-20,rect.right-8)),Math.max(boundary.top, Math.min(boundary.bottom-20,rect.top-8)));
  }
  function draw() {
    renderFrame=0;
    if (!active || !shown()) { markers.hidden=true; hideMenu(); stopPicker(); return; }
    markers.hidden=false;
    if (picking) cover(shield,rectOf(picking.surface));
    if (!active.root.matches(FILE)) { refreshWebMarks(); return; }
    const body=active.root.querySelector(BODY);
    for (const item of items) {
      let rect=null;
      try {
        const loc=JSON.parse(item.source.locator), bytes=sheetBytes.get(body?.querySelector('[data-ft-sheet-body]'));
        if (body && (loc.type!=='sheet' || (bytes && version(bytes).value===loc.version)))
          rect=rectFor(body,loc);
      } catch { /* stale locator */ }
      place(item,rect,rectOf(body));
    }
  }
  const redraw=() => { if (!renderFrame) renderFrame=requestAnimationFrame(draw); };
  function inspect(frame, mode, coords) {
    if (!visible(frame) || !visible(window.frameElement)) return null;
    return window.parent.FundsAgentWorkbench?.inspectBrowserPoint({name:frame.dataset.ftPickId,mode,...coords});
  }
  async function refreshWebMarks() {
    const generation=++webUpdate, frame=active.root;
    if (!items.length || !visible(frame)) return;
    const base=rectOf(frame);
    await Promise.all(items.map(async item => {
      let rect=null;
      try {
        const loc=JSON.parse(item.source.locator), result=await inspect(frame,'locate',{path:loc.path,documentKey:loc.documentKey,fingerprint:loc.fingerprint});
        if (result?.box) {
          const [x,y,w,h]=result.box; rect=new DOMRect(base.x+x,base.y+y,w,h);
        }
      } catch { /* page navigated */ }
      if (generation===webUpdate) place(item,rect,base);
    }));
  }
  function attach(root,button,surface) {
    controls.set(root,button); button.type='button'; button.classList.add('ft-ref-tool');
    button.setAttribute('aria-pressed','false');
    button.addEventListener('click', event => {
      if (!event.isTrusted) return;
      if (picking?.root===root) { stopPicker(); return; }
      start(root); hideMenu();
      const target=surface();
      if (!target || !context || !shown()) return;
      stopPicker(); picking={root,surface:target,context}; button.setAttribute('aria-pressed','true');
      cover(shield,rectOf(target)); shield.focus({preventScroll:true});
    },{signal});
  }
  function sweep() {
    sweepFrame=0;
    for (const [root,button] of controls) {
      if (!root.isConnected || !button.isConnected) { button.remove(); controls.delete(root); }
    }
    const files=[...document.querySelectorAll(FILE)].filter(visible);
    const webs=[...document.querySelectorAll(BROWSER)].filter(visible);
    for (const root of webs) {
      if (controls.has(root)) continue;
      const toolbar=root.closest('[data-sidebar-right-tab]')?.querySelector('form');
      if (!toolbar || !window.parent.FundsAgentWorkbench?.inspectBrowserPoint) continue;
      root.dataset.ftPickId='ft-pick-'+crypto.randomUUID();
      const button=el('button',''); button.setAttribute('aria-label','选取元素'); button.title='选取网页元素';
      const ns='http://www.w3.org/2000/svg', icon=document.createElementNS(ns,'svg');
      icon.setAttribute('viewBox','0 0 24 24');icon.setAttribute('aria-hidden','true');
      const outline=document.createElementNS(ns,'rect');outline.setAttribute('x','3');outline.setAttribute('y','3');
      outline.setAttribute('width','16');outline.setAttribute('height','16');outline.setAttribute('rx','2');
      outline.setAttribute('stroke-dasharray','3 2');
      const pointer=document.createElementNS(ns,'path');pointer.setAttribute('d','M11 10.5 20.8 15l-4.3 1.1-2.2 4.2z');
      pointer.setAttribute('fill','currentColor');icon.append(outline,pointer);button.append(icon);
      attach(root,button,() => root);
      const address=toolbar.querySelector('input')?.parentElement;
      toolbar.insertBefore(button,address?.parentElement===toolbar ? address : null);
      root.addEventListener('load',() => {
        webInfo.delete(root);
        if (active?.root===root) { active=null; context=''; resetMarks(); hideMenu(); stopPicker(); start(root); }
      },{signal});
    }
    if (active?.root.matches(FILE) && active.root.dataset.textpreviewUrl !== active.source.resource) start(active.root);
    if (!active || !visible(active.root)) {
      const root=files[0] || webs[0];
      if (root) start(root);
      else { active=null;context='';resetMarks();hideMenu();stopPicker(); }
    }
    redraw();
  }
  const scheduleSweep=() => { if (!sweepFrame) sweepFrame=requestAnimationFrame(sweep); };
  const watch=new MutationObserver(records => {
    if (records.some(r => !layer.contains(r.target))) scheduleSweep();
  });
  watch.observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:['hidden','data-textpreview-url','data-textpreview-state','aria-selected']});
  function atPoint(root,x,y) {
    return [...root.querySelectorAll(AREA)].find(target => {
      const r=rectOf(target);return visible(target) && x>=r.left && x<r.right && y>=r.top && y<r.bottom;
    });
  }
  function point(event,frame) { const r=rectOf(frame); return {x:event.clientX-r.x,y:event.clientY-r.y}; }
  shield.tabIndex=-1;
  shield.addEventListener('pointerdown',event => {
    if (!event.isTrusted || !picking || event.button !== 0) return;
    event.preventDefault(); shield.setPointerCapture(event.pointerId);
    drag={x:event.clientX,y:event.clientY,area:atPoint(picking.root,event.clientX,event.clientY)};
  },{signal});
  let moving=false, lastPoint=null;
  async function hover() {
    if (moving || !picking?.root.matches(BROWSER) || !lastPoint) return;
    const selected=picking, token=hoverToken, coords=lastPoint; moving=true;lastPoint=null;
    try {
      const result=await inspect(selected.root,'hover',coords);
      if (token===hoverToken && picking===selected) {
        if (result?.box) {const b=rectOf(selected.root),[x,y,w,h]=result.box;
          box.dataset.label=result.tag+' · '+Math.round(w)+' × '+Math.round(h);cover(box,new DOMRect(b.x+x,b.y+y,w,h));}
        else box.hidden=true;
      }
    } finally { moving=false; if (lastPoint) requestAnimationFrame(hover); }
  }
  shield.addEventListener('pointermove', event => {
    if (!event.isTrusted || !picking) return;
    if (picking.root.matches(BROWSER)) { lastPoint=point(event,picking.root); void hover(); }
    else if (drag?.area) {
      const r=regionAnchor(picking.root.querySelector(BODY),drag.area,drag.x,drag.y,event.clientX,event.clientY);
      if (r) cover(box,r.rect);
    }
  },{signal});
  shield.addEventListener('pointerup',async event => {
    if (!event.isTrusted || !drag || !picking || event.button !== 0) return;
    const selected=picking, start=drag, at={x:event.clientX,y:event.clientY};
    if (selected.root.matches(BROWSER)) {
      const result=await inspect(selected.root,'pick',point(event,selected.root));
      if (!result || selected!==picking || selected.context!==context || !shown()) return;
      if (result.tooLarge) {stopPicker();showMenu({tooLarge:true},at,context);return;}
      const loc={type:'web',path:result.path,tag:result.tag,documentKey:result.documentKey,fingerprint:result.fingerprint}, capture={loc,excerpt:result.excerpt || '<'+result.tag+'>',location:'<'+result.tag+'>'};
      if (active.source.resource!==result.resource) {
        webInfo.set(selected.root,{resource:result.resource}); activate(selected.root,{kind:'web',resource:result.resource,title:new URL(result.resource).hostname});
        // A redirect creates a different source. Wait for its current draft binding.
        held={root:selected.root,capture,at,context:selected.context};
      } else { stopPicker();showMenu(capture,at,selected.context); }
    } else {
      const capture=start.area && regionAnchor(selected.root.querySelector(BODY),start.area,start.x,start.y,at.x,at.y);
      stopPicker(); showMenu(capture,at,selected.context);
    }
  },{signal});
  document.addEventListener('pointerdown',event => {
    if (!event.isTrusted || layer.contains(event.target) || event.target.closest('.ft-ref-tool')) return;
    hideMenu(); tip.hidden=true;
    const root=event.target.closest(FILE);
    if (root) start(root);
    selectionContext=context;
    const body=event.target.closest(BODY);
    if (!body || !root || !context || event.button!==0) return;
    const area=atPoint(root,event.clientX,event.clientY);
    // PDF text keeps its native selection. Drag on a page's empty area or an
    // image to frame it; Alt-drag also frames a region over text/native Office.
    if (area && (event.altKey || area.matches('img') || (area.closest('[data-pdf-page]') && !event.target.closest('[data-pdf-text] span')))) {
      event.preventDefault();event.stopImmediatePropagation();
      picking={root,surface:body,context}; drag={x:event.clientX,y:event.clientY,area};
      cover(shield,rectOf(body));shield.setPointerCapture(event.pointerId);
    }
  },{capture:true,signal});
  function readFileSelection(event) {
    const body=event.target.closest?.(BODY), root=body?.closest(FILE), token=selectionContext;
    if (!root || !token || active?.root!==root || event.target.closest('button,input') && !event.target.closest('[data-excel-preview]')) return;
    const at={x:event.clientX,y:event.clientY};
    requestAnimationFrame(() => {
      if (active?.root!==root || context!==token || !shown()) return;
      let capture=textAnchor(body,window.getSelection());
      const target=event.target;
      if (!capture && target.closest('[data-excel-preview]') && !target.closest('.fortune-sheettab-container,.fortune-fx-editor')) capture=sheetAnchor(body,target);
      if (!capture && target.closest('[data-office-document-area]')) {
        const area=body.querySelector('[data-office-surface]'), selection=body.querySelector('[data-office-selection],[data-office-graphic-selection],[data-office-cell-cursor]');
        const r=rectOf(selection);
        if (area && r) {
          capture=regionAnchor(body,area,r.left,r.top,r.right,r.bottom);
          if (capture) capture.loc.nativeSelection=true;
          const range=target.closest('[data-range]')?.dataset.range;
          if (capture && range) { capture.location=range;capture.excerpt=range; }
        }
      }
      if (capture) showMenu(capture, Number.isFinite(at.x) ? at : {x:capture.rect.x,y:capture.rect.bottom}, token);
    });
  }
  document.addEventListener('pointerup',event => { if (event.isTrusted && event.button===0) readFileSelection(event); },{signal,capture:true});
  document.addEventListener('keyup',event => {
    if (event.isTrusted && event.key==='Shift') { selectionContext=context;readFileSelection(event); }
  },{signal});
  document.addEventListener('keydown',event => {
    if (event.key==='Escape' && (picking || pending || !tip.hidden)) {
      event.preventDefault();event.stopImmediatePropagation();tip.hidden=true;stopPicker();hideMenu();
    }
  },{capture:true,signal});
  document.addEventListener('scroll',() => {hideMenu();tip.hidden=true;redraw();},{signal,capture:true,passive:true});
  window.addEventListener('resize',redraw,{signal});
  async function reveal(id, token) {
    const item=items.find(row=>row.id===id);
    if (!item || !shown() || context!==token) return;
    const loc=JSON.parse(item.source.locator), root=active.root;
    if (root.matches(BROWSER)) {
      await inspect(root,'reveal',{path:loc.path,documentKey:loc.documentKey,fingerprint:loc.fingerprint});
      await refreshWebMarks();
    } else {
      const body=root.querySelector(BODY);
      if (!body) return;
      if (loc.type==='sheet') {
        const cell=selectedSheet(body), bytes=sheetBytes.get(body.querySelector('[data-ft-sheet-body]'));
        if (!cell || cell.sheet!==loc.sheet || !bytes || await version(bytes).ready!==loc.version) return;
        const area=cell.grid.querySelector('.fortune-cell-area');
        const x=cell.grid.querySelector('.luckysheet-scrollbar-x'),y=cell.grid.querySelector('.luckysheet-scrollbar-y');
        x?.scrollTo({left:Math.max(0,loc.x-area.clientWidth/2)});y?.scrollTo({top:Math.max(0,loc.y-area.clientHeight/2)});
      } else {
        const anchor=loc.type==='text' ? nodeAt(body,loc.start)?.parentElement : nodeAt(body,loc.path);
        if (!anchor || !rectFor(body,loc)) return;
        anchor.scrollIntoView({block:'center',inline:'nearest'});
        const r=rectFor(body,loc);
        for (let parent=anchor.parentElement;parent && body.contains(parent);parent=parent.parentElement) {
          if (parent.scrollHeight>parent.clientHeight+2 && /auto|scroll/.test(getComputedStyle(parent).overflowY)) {
            const b=rectOf(parent);parent.scrollBy(0,r.top-b.top-b.height/2);break;
          }
        }
      }
      await new Promise(done=>requestAnimationFrame(done));draw();
    }
    if (!shown() || context!==token || active.root!==root) return;
    const pin=buttons.get(id);
    if (visible(pin)) {pin.focus({preventScroll:true});send('annotation-revealed',{id,context});}
  }
  window.addEventListener('message', event => {
    if (event.data==='ft-reference-geometry' && active?.root.matches(BROWSER) && event.source===active.root.contentWindow && items.length) {
      redraw(); return;
    }
    if (event.source!==window.parent || event.origin!==location.origin) return;
    if (event.data?.type==='fundstrace-preview:annotation-reveal') {void reveal(event.data.id,event.data.context);return;}
    if (event.data?.type!=='fundstrace-preview:annotations') return;
    const {kind,resource,items:rows,context:next}=event.data;
    if (!active || resource!==active.source.resource || kind!==active.source.kind) return;
    if (next!==context) {hideMenu();stopPicker();resetMarks();}
    context=typeof next==='string'?next:'';
    items=context && Array.isArray(rows) ? rows.filter(row => row?.source?.resource===resource && row.source.kind===kind) : [];
    for (const [id,button] of buttons) if (!items.some(row=>row.id===id)) {button.remove();buttons.delete(id);}
    if (held?.root===active.root && held.context===context) showMenu(held.capture,held.at,context);
    held=null;redraw();
  },{signal});
  sweep();
  return () => {
    for (const dispose of slotDisposers) dispose();
    life.abort();watch.disconnect();cancelAnimationFrame(sweepFrame);cancelAnimationFrame(renderFrame);
    for (const button of controls.values()) button.remove();
    layer.remove(); stylesheet.remove();
  };
}
