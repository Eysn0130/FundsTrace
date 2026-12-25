import {versionViews} from './preview-versions.js';
import {fullText,restoreCopied,settleSheets,textMeasure,withoutGeneralAlignment} from './sheet-display.js';
// References belong to the displayed document occurrence. The parent owns the
// conversation draft and assigns its numbers; this surface owns only anchors.
const FILE = '[data-textpreview-state=text][data-textpreview-url^="dsh-resource://file/session/"]';
const BODY = '[data-textpreview-body]';
const BROWSER = 'iframe[data-sidebar-browser-frame="iframe"]';
const AREA = '[data-pdf-page] [data-document-zoom-surface],[data-image-preview] img,[data-office-viewport] [data-office-surface],.ftc-board .react-flow__pane,iframe[data-html-preview]';
const LIMIT = 4000;
const DRAG_THRESHOLD = 5;
function colorText(value) {
  const rgb = /^rgb\((\d+), (\d+), (\d+)\)$/.exec(value);
  if (rgb) return '#' + rgb.slice(1).map(n=>Number(n).toString(16).padStart(2,'0')).join('').toUpperCase();
  return value === 'rgba(0, 0, 0, 0)' ? '透明' : value;
}
function dimensions(rect) {
  return Math.round(rect.width) + ' × ' + Math.round(rect.height);
}
const visible = node => node?.isConnected && node.checkVisibility({visibilityProperty:true}) && node.getBoundingClientRect().width > 0;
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
  const loc = {type:'text',page:element.closest('[data-pdf-page]')?.dataset.pdfPage,start,end,from:range.startOffset,to:range.endOffset,signature:textSignature(range.toString())};
  return {loc, excerpt, location:locationOf(element), rect:range.getBoundingClientRect()};
}
function selectedSheet(body) {
  const grid = body.querySelector('[data-excel-preview]'), area = grid?.querySelector('#luckysheet-cell-selected-boxs .luckysheet-cell-selected:last-child');
  const address = grid?.querySelector('.fortune-name-box')?.textContent.trim();
  const sheet = grid?.querySelector('.luckysheet-sheets-item-active .luckysheet-sheets-item-name')?.textContent.trim();
  if (!area || !address || !sheet) return null;
  return {grid,area,address,sheet};
}
const columnNumber=name=>[...name].reduce((n,ch)=>n*26+ch.charCodeAt(0)-64,0);
// The read-only spreadsheet renderer already provides formatted display text
// (m). Never interpret or send the underlying value, formula, or other sheets.
function sheetExcerpt(sheets,{sheet,address}) {
  const parts=/^([A-Z]{0,3})(\d*):([A-Z]{0,3})(\d*)$/.exec(address);
  const selected=sheets?.filter(s=>s.name===sheet);
  if (!parts || !parts[1] && !parts[2] || !!parts[1]!==!!parts[3] || !!parts[2]!==!!parts[4] ||
      selected?.length!==1 || !Array.isArray(selected[0].celldata)) return null;
  const first=columnNumber(parts[1]) || 1, last=columnNumber(parts[3]) || 16384;
  const top=Number(parts[2]) || 1, bottom=Number(parts[4]) || 1048576;
  if (first>last || top>bottom || last>16384 || bottom>1048576) return null;
  const {config,celldata}=selected[0];
  const lines=[];
  let length=0;
  for (const {r,c,v} of celldata) {
    if (!Number.isInteger(r) || !Number.isInteger(c)) return null;
    if (r+1<top || r+1>bottom || c+1<first || c+1>last ||
        config?.rowhidden?.[r]===0 || config?.colhidden?.[c]===0) continue;
    if (v?.mc && (v.mc.r!==r || v.mc.c!==c)) continue;
    const shown=fullText(v);
    if (typeof shown!=='string') return null;
    if (!shown) continue;
    let name='';
    for (let n=c+1;n;n=Math.floor((n-1)/26)) name=String.fromCharCode(65+(n-1)%26)+name;
    const line=name+(r+1)+' = '+shown;
    if ((length+=line.length+1)>LIMIT+1) return {tooLarge:true};
    lines.push(line);
  }
  return {text:lines.join('\n') || '所选范围无显示值'};
}
// The view speaks what it draws. A cell drawn shortened or as ### is quoted by its full display text.
function cellExcerpt(sheets,{sheet,address}) {
  const selected=sheets?.filter(s=>s.name===sheet), [,letters,row]=/^([A-Z]+)(\d+)$/.exec(address);
  const c=columnNumber(letters)-1;
  return selected?.length===1 ? fullText(selected[0].celldata?.find(item=>item.c===c && item.r===row-1)?.v) : undefined;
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
  const port=rectOf(area.closest('[data-document-zoom-scrollport]') || body);
  x2=Math.max(port.left, Math.min(x2,port.right)); y2=Math.max(port.top,Math.min(y2,port.bottom));
  const ratio = n => Math.max(0, Math.min(1, n));
  const a = ratio((Math.min(x1,x2)-box.x)/box.width), b = ratio((Math.min(y1,y2)-box.y)/box.height);
  const c = ratio((Math.max(x1,x2)-box.x)/box.width), d = ratio((Math.max(y1,y2)-box.y)/box.height);
  if ((c-a)*box.width < 3 || (d-b)*box.height < 3) return null;
  const selectedPart = body.querySelector('[role=tab][aria-selected=true]')?.textContent.trim() || '';
  const page = locationOf(area) || selectedPart;
  const location = (page ? page + ' · ' : '') + '区域 ' + [a,b,c,d].map(n => Math.round(n*100)+'%').join('，');
  return {loc:{type:'region',path,a,b,c,d,selectedPart,page:area.closest('[data-pdf-page]')?.dataset.pdfPage}, location,excerpt:location,
    rect:new DOMRect(box.x+a*box.width,box.y+b*box.height,(c-a)*box.width,(d-b)*box.height)};
}
// Only crop pixels of the selected image or the already rendered PDF page.
// Neither the surrounding document nor the application window is captured.
async function cropRegion(body, loc) {
  const area=nodeAt(body,loc.path), rect=rectFor(body,loc);
  const image=area?.matches?.('[data-image-preview] img') ? area : area?.querySelector('canvas');
  const port=rectOf(area?.closest?.('[data-document-zoom-scrollport]'));
  if (!rect || !image || !port || !visible(image) || rect.left<port.left-0.1 || rect.top<port.top-0.1 ||
      rect.right>port.right+0.1 || rect.bottom>port.bottom+0.1) return null;
  const bounds=rectOf(image), sx=(image.naturalWidth || image.width)/bounds.width, sy=(image.naturalHeight || image.height)/bounds.height;
  const x=Math.ceil((rect.left-bounds.left)*sx), y=Math.ceil((rect.top-bounds.top)*sy);
  const w=Math.floor((rect.right-bounds.left)*sx)-x, h=Math.floor((rect.bottom-bounds.top)*sy)-y;
  if (w<1 || h<1 || x<0 || y<0 || x+w>(image.naturalWidth || image.width) || y+h>(image.naturalHeight || image.height)) return null;
  const canvas=document.createElement('canvas'), scale=Math.min(1,1280/Math.max(w,h));
  canvas.width=Math.max(1,Math.round(w*scale));canvas.height=Math.max(1,Math.round(h*scale));
  canvas.getContext('2d').drawImage(image,x,y,w,h,0,0,canvas.width,canvas.height);
  const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
  if (!blob || !blob.size || blob.size>4*1024*1024) return null;
  return {type:'image/png',bytes:new Uint8Array(await blob.arrayBuffer())};
}
function textRange(body,loc) {
  const start=nodeAt(body,loc.start), end=nodeAt(body,loc.end);
  if (!start || !end) return null;
  const range=new Range();
  try { range.setStart(start,loc.from); range.setEnd(end,loc.to); } catch { return null; }
  // Only mark characters still matching the original selection.
  return textSignature(range.toString())===loc.signature ? range : null;
}
function rectFor(body, loc) {
  if (loc.type === 'text') {
    const range=textRange(body,loc);
    return range && [...range.getClientRects()].findLast(r=>r.width && r.height);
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

export function mountPreviewAnnotations(ctx, React) {
  const {createElement,useMemo}=React;
  if (window.parent === window || window.parent.location.origin !== location.origin) return () => {};
  const send = (type, data) => window.parent.postMessage({type:'fundstrace-preview:' + type,...data}, location.origin);
  const life = new AbortController(), signal = life.signal;
  const layer = el('div','ft-ref-layer'), menu = el('div','ft-ref-menu'), box = el('div','ft-ref-box');
  const tip = el('div','ft-ref-tip'), markers = el('div','ft-ref-markers'), shield = el('div','ft-ref-picker');
  const stylesheet = el('link',''); stylesheet.rel='stylesheet'; stylesheet.href='/__agent/ui/preview-annotations.css'; document.head.append(stylesheet);
  const highlight=el('div','ft-ref-highlight');highlight.hidden=true;
  const card=el('div','ft-ref-inspector');
  const tag=el('span',''), size=el('span',''), color=el('span',''), font=el('span','');
  const background=el('span',''), padding=el('span',''), margin=el('span','');
  const radius=el('span',''), weight=el('span','');
  card.append(tag,size,el('span','','颜色'),color,el('span','','背景'),background,el('span','','字体'),font,
    el('span','','内边距'),padding,el('span','','外边距'),margin,el('span','','圆角'),radius,el('span','','字重'),weight);
  const measure=el('span','ft-ref-measure');
  measure.hidden=true;
  card.hidden=true;
  layer.append(box,highlight,shield,markers,menu,tip,card,measure); document.body.append(layer);
  tip.setAttribute('role','tooltip'); tip.id='ft-preview-reference-description';
  tip.hidden = shield.hidden = box.hidden = menu.hidden = true;
  const quote = el('button','','引用到对话'), comment = el('button','','写注释');
  const actions=el('div','ft-ref-actions'), pathRow=el('div','ft-ref-path');
  const selector=el('code',''), up=el('button','','↑'), down=el('button','','↓');
  for (const [button,label] of [[up,'选择父元素'],[down,'返回子元素']]) {
    button.title=label;
    button.setAttribute('aria-label',label);
    button.type='button';
  }
  const copySelector=el('button','','复制');
  copySelector.type='button';
  copySelector.setAttribute('aria-label','复制选择器');
  copySelector.addEventListener('click',async () => {
    const current=pending;
    if (!current?.element) return;
    try {
      await navigator.clipboard.writeText(current.element.selector);
      if (pending===current) copySelector.textContent='已复制';
    } catch {
      if (pending===current) {
        const range=new Range();
        range.selectNodeContents(selector);
        window.getSelection()?.removeAllRanges();
        window.getSelection()?.addRange(range);
        copySelector.textContent='手动复制';
      }
    }
  },{signal});
  pathRow.append(up,down,selector,copySelector);
  quote.type=comment.type='button'; actions.append(quote,comment);
  menu.append(pathRow,actions);
  menu.setAttribute('role','group');menu.setAttribute('aria-label','选区操作');
  // Compose locally. Until confirmation there is no draft token, attachment or allocated number.
  const editor=el('dialog','ft-ref-editor'), field=el('textarea',''), confirm=el('button','');
  const controlsRow=el('div','ft-ref-edit-actions');
  const discard=el('button','ft-ref-delete'), cancel=el('button','ft-ref-cancel','取消');
  discard.type=cancel.type='button';
  discard.title='删除注释';discard.setAttribute('aria-label','删除注释');
  const trash=document.createElementNS('http://www.w3.org/2000/svg','svg');
  const glyph=document.createElementNS(trash.namespaceURI,'use');
  glyph.setAttribute('href','/__agent/ui/navigation/art/icons.svg#i-trash');
  trash.setAttribute('aria-hidden','true');trash.append(glyph);discard.append(trash);
  const warning=el('span','ft-ref-warning');
  warning.setAttribute('role','alert');
  const previewPin=el('span','ft-ref-pending');
  previewPin.hidden=true;
  previewPin.setAttribute('aria-hidden','true');
  editor.setAttribute('aria-label','写注释');
  editor.popover='auto';
  field.rows=1; field.maxLength=4096; field.autofocus=true;
  field.placeholder='添加可选评论…';
  field.setAttribute('aria-label','注释内容');
  confirm.type='button'; confirm.title='确认注释 (Enter)';
  confirm.setAttribute('aria-label','确认注释');
  const check=document.createElementNS('http://www.w3.org/2000/svg','svg');
  check.setAttribute('viewBox','0 0 20 20'); check.setAttribute('aria-hidden','true');
  const tick=document.createElementNS(check.namespaceURI,'path');
  tick.setAttribute('d','M4 10.5 8.5 15 16 5');
  check.append(tick);
  controlsRow.append(discard,cancel,confirm);
  editor.append(field,controlsRow,warning);layer.append(previewPin,editor);
  // Built-in binary previews supply the very bytes they render. A
  // higher-priority entry delegates to that same registered component, with
  // its locale and limits, retaining the bytes only for its mounted occurrence.
  const wrap=versionViews(ctx,React,signal,explain);
  const previewBytes=new WeakMap(), previewVersions=new WeakMap(), slotDisposers=[];
  // Only the case preview has the built-in dsh-excel worker. Bind the
  // existing display result to the mounted document before its copy transfers.
  // Other workers and the system clipboard are not involved.
  const displayedSheets=new WeakMap();
  const WorkerClass=window.Worker;
  let textWidth;
  if (window.frameElement.classList.contains('op-frame') && !window.frameElement.classList.contains('op-tools')) {
    const observe=new Proxy(WorkerClass,{construct(target,args,newTarget){
      const worker=Reflect.construct(target,args,newTarget);
      if (args[1]?.name!=='dsh-excel' || !String(args[0]).startsWith('blob:'+location.origin+'/')) return worker;
      const post=worker.postMessage;
      worker.postMessage=function(message,...rest) {
        delete worker.postMessage;
        // Pad the display matrix only. Share the original allocation ceiling
        // across all sheets, including sparse and very wide workbooks.
        worker.addEventListener('message',event=>{
          const sheets=event.data?.value?.sheets;
          if(!event.isTrusted || !event.data?.ok || !Array.isArray(sheets))return;
          let spare=message.limits.maxCells-sheets.reduce((n,s)=>n+s.row*s.column,0);
          for(const s of sheets){
            const rows=Math.max(s.row,200),cols=Math.max(s.column,52);
            const extra=rows*cols-s.row*s.column;
            if(extra<=spare){s.row=rows;s.column=cols;spare-=extra;}
          }
          settleSheets(sheets,textWidth ||= textMeasure());
        },{capture:true,once:true,signal});
        const copy=message?.bytes;
        if (copy instanceof Uint8Array && copy.byteLength<=message.limits.maxBytes) {
          for (const view of document.querySelectorAll('[data-ft-byte-body]')) {
            const bytes=previewBytes.get(view);
            const file=view.closest(FILE);
            if (!file || fileSource(file)?.title.split('.').pop().toLowerCase()!==message.format ||
                !bytes || bytes.length!==copy.length) continue;
            let i=0;
            while (i<bytes.length && bytes[i]===copy[i]) i++;
            if (i!==bytes.length) continue;
            worker.addEventListener('message',event=>{
              const sheets=event.data?.value?.sheets;
              if (event.isTrusted && event.data?.ok===true && Array.isArray(sheets) &&
                  view.isConnected && previewBytes.get(view)===bytes) displayedSheets.set(view,{bytes,sheets});
            },{once:true,signal});
          }
        }
        if (message?.format!=='xlsx' || !(copy instanceof Uint8Array)) return post.call(this,message,...rest);
        withoutGeneralAlignment(copy).catch(()=>copy).then(bytes=>{
          if (bytes===copy || bytes.length>message.limits.maxBytes) post.call(worker,message,...rest);
          else post.call(worker,{...message,bytes},[bytes.buffer]);
        }).catch(()=>worker.dispatchEvent(new Event('error')));
      };
      return worker;
    }});
    window.Worker=observe;
    document.addEventListener('copy',()=>{
      const table=document.activeElement?.closest('#fortune-copy-content')?.querySelector('table');
      const body=table && [...document.querySelectorAll('[data-ft-byte-body]')].find(b=>visible(b.querySelector('[data-excel-preview]'))), at=body && selectedSheet(body);
      const sheets=at && displayedSheets.get(body)?.sheets.filter(s=>s.name===at.sheet);
      if (sheets?.length!==1) return;
      const [,letters,row]=/^([A-Z]*)(\d*)/.exec(at.address);
      restoreCopied(table.rows,sheets[0],(Number(row) || 1)-1,Math.max(1,columnNumber(letters))-1);
    },{capture:true,signal});
    slotDisposers.push(()=>{if (window.Worker===observe) window.Worker=WorkerClass;});
  }
  function version(bytes) {
    let known=previewVersions.get(bytes);
    if (!known) {
      known={value:null};previewVersions.set(bytes,known);
      known.ready=crypto.subtle.digest('SHA-256',bytes).then(hash => {
        known.value=Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,'0')).join('');
        redraw();return known.value;
      });
    }
    return known;
  }
  const viewer='@deepseek-ai/dsh-client-ui-sidebar-documentpreview/';
  for (const [seat,key,locale] of [
    ['sidebar.right.tab.document',viewer+'markdown','documentMarkdown'],
    ['sidebar.right.tab.document',viewer+'html','documentHtml'],
    ['sidebar.right.tab.document',viewer+'text',undefined],
    ['sidebar.right.tab.document',viewer+'code','sidebarCodePreview'],
    ['sidebar.right.tab.document',viewer+'excel','sidebarExcel'],
    ['sidebar.right.tab.document.office.spreadsheet',viewer+'office','sidebarExcel'],
    ['sidebar.right.tab.document',viewer+'pdf','sidebarPdf'],
    ['sidebar.right.tab.document.office.pdf',viewer+'office','sidebarPdf'],
    ['sidebar.right.tab.document',viewer+'image','sidebarImage'],
  ]) {
    let dispose;
    const install=() => {
      const upstream=ctx.slots.entries(seat).find(item => item.options.key===key && item.locale===locale);
      if (!upstream || dispose) return;
      const Body=wrap(upstream,key,previewBytes);
      dispose=()=>{};
      dispose=ctx.slots.register({name:seat,key,priority:-1,locale:upstream.locale,store:upstream.store,inject:upstream.inject},Body);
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
  const bytesOf=root=>previewBytes.get(root.querySelector('[data-ft-byte-body]'));
  let tipOwner=null, leaveTip;
  function dismissTip() {
    clearTimeout(leaveTip);
    if (tipOwner?.ftItem && !pending?.writing) clearHighlight();
    tipOwner?.removeAttribute('aria-describedby');
    delete tip.dataset.comment;
    tipOwner=null; tip.hidden=true;
  }
  let active = null, context = '', items = [], pending = null, picking = null, drag = null;
  let renderFrame = 0, sweepFrame = 0, hoverToken = 0, webUpdate = 0, selectionContext = '', held = null;
  let nextNumber=1, atLimit=false;
  function hideMenu() {
    if (pending?.writing) {
      previewPin.hidden=true;
      clearHighlight();
      if (editor.matches(':popover-open')) editor.hidePopover();
      field.readOnly=discard.disabled=confirm.disabled=false;
      field.value=warning.textContent='';
      if (pending.selection) window.getSelection()?.removeAllRanges();
    }
    pending=null;
    menu.hidden=true;
    if (card.parentElement===menu) layer.append(card);
    box.classList.remove('ft-ref-locked');
    delete box.dataset.region;
    if (!picking) box.hidden=card.hidden=true;
  }
  function stopPicker() {
    if (picking) controls.get(picking.root)?.setAttribute('aria-pressed','false');
    picking=null; drag=null; hoverToken++; lastPoint=null; card.hidden=true; box.hidden=true; shield.hidden=true;
    markers.inert=false;
    measure.hidden=true;
    delete box.dataset.region;
    delete layer.dataset.capturing;
  }
  function resetMarks() {
    webUpdate++; buttons.clear(); markers.replaceChildren(); items=[]; dismissTip();
  }
  function activate(root, source) {
    if (!source || (active?.root === root && active.source.resource === source.resource)) return;
    hideMenu(); stopPicker(); resetMarks(); context='';
    active={root,source}; send('annotations-request',{kind:source.kind,resource:source.resource});
  }
  function shown() { return !active?.root.matches('[data-ft-earlier],[data-ft-editing]') && visible(active?.root) && visible(window.frameElement) && (!active.root.matches(FILE) || active.root.dataset.textpreviewUrl===active.source.resource); }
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
    if (node===box) node.style.removeProperty('--ft-padding');
    align(node,rect.x,rect.y); node.style.width=Math.max(0,rect.width)+'px'; node.style.height=Math.max(0,rect.height)+'px'; node.hidden=false;
  }
  function beside(node, rect, edge='center', gap=7) {
    const w=node.offsetWidth,h=node.offsetHeight;
    const x=edge==='left' ? rect.left : rect.left+(rect.width-w)/2;
    const above=rect.top-h-gap;
    const minY=node===card ? rectOf(active.root).top+5 : 5;
    const y=above>=minY || rect.bottom+gap+h>innerHeight-5 ? Math.max(minY,above) : rect.bottom+gap;
    align(node,Math.max(6,Math.min(innerWidth-w-6,x)),Math.max(5,Math.min(innerHeight-h-5,y)));
  }
  function showMenu(capture, at, token) {
    if (!shown() || !token || token !== context || !capture) return;
    dismissTip();
    const rect=capture.rect && capture.rect.height<innerHeight-80 && capture.rect.width<innerWidth
      ? capture.rect : new DOMRect(at.x,at.y,0,0);
    if (capture.tooLarge || capture.clipped) {
      hideMenu();tip.textContent=capture.clipped ? '文字未完整显示，请选取较小的元素。' : '选区内容过长，请缩小选区后引用（最多 4000 字）。';tip.hidden=false;
      beside(tip,rect);
      return;
    }
    pending={rect,source:{...active.source,title:capture.title || active.source.title,location:capture.location,excerpt:capture.excerpt,locator:JSON.stringify(capture.loc)},context,root:active.root,bytes:bytesOf(active.root),selection:capture.loc.type==='text',
      element:capture.element, origin:capture.origin, point:capture.point, image:capture.image};
    pathRow.hidden=!capture.element;
    if (capture.element) {
      const element=capture.element;
      selector.textContent=element.selector;
      selector.title=element.selector;
      copySelector.textContent='复制';
      up.disabled=!element.canAscend;
      down.disabled=!element.level;
      menu.insertBefore(card,actions);
      showElement(element);
      box.classList.add('ft-ref-locked');
    } else if (capture.loc.type==='region' && capture.rect) {
      cover(box,capture.rect);
      box.dataset.region='';
    }
    menu.hidden = false;
    beside(menu,rect,'center',6);
    if (capture.element) {
      selector.scrollLeft=selector.scrollWidth;
      const bounds=rectOf(active.root);
      if (rect.right+8+menu.offsetWidth<=bounds.right || rect.left-8-menu.offsetWidth>=bounds.left) {
        const x=rect.right+8+menu.offsetWidth<=bounds.right ? rect.right+8 : rect.left-8-menu.offsetWidth;
        align(menu,x,Math.max(bounds.top+4,Math.min(bounds.bottom-menu.offsetHeight-4,rect.top)));
      }
    }
  }
  function positionEditor() {
    if (!pending?.writing || !editor.matches(':popover-open')) return;
    if (pending.pin) {
      beside(editor,rectOf(pending.pin),'center',8);
      return;
    }
    const rect=pending.rect, bounds=rectOf(active.root);
    const x=Math.max(6,Math.min(innerWidth-previewPin.offsetWidth-6,rect.right));
    const y=Math.max(bounds.top,rect.top-previewPin.offsetHeight-2);
    align(previewPin,x,y);
    const gap=6;
    const top=y-editor.offsetHeight-gap;
    const below=rect.bottom+gap;
    const fitsAbove=top>=bounds.top+gap;
    const preferTop=fitsAbove || below+editor.offsetHeight>innerHeight-gap;
    const left=x+(previewPin.offsetWidth-editor.offsetWidth)/2;
    align(editor,Math.max(gap,Math.min(innerWidth-editor.offsetWidth-gap,left)),
      Math.max(gap,Math.min(innerHeight-editor.offsetHeight-gap,preferTop ? top : below)));
  }
  function writeComment() {
    pending.writing=true;
    menu.hidden=true;
    const item=pending.original;
    editor.toggleAttribute('data-edit',!!item);
    editor.setAttribute('aria-label',item ? '编辑注释' : '写注释');
    discard.hidden=cancel.hidden=!item;
    confirm.setAttribute('aria-label',item ? '保存' : '确认注释');
    confirm.title=item ? '保存 (Enter)' : '确认注释 (Enter)';
    confirm.replaceChildren(item ? '保存' : check);
    field.value=item?.comment || '';
    previewPin.textContent=String(nextNumber);
    previewPin.hidden=!!item;
    if (pending.selection && window.getSelection()?.rangeCount) {
      CSS.highlights.set('ft-reference',new Highlight(window.getSelection().getRangeAt(0).cloneRange()));
    }
    editor.showPopover();
    field.setSelectionRange(field.value.length,field.value.length);
    positionEditor();
  }
  function editPin(pin) {
    const item=pin?.ftItem;
    if (!item || !shown() || !items.includes(item) || pin.hidden) return;
    dismissTip(); hideMenu();
    pending={root:active.root,context,pin,original:item,rect:rectOf(pin)};
    highlightPin(pin);
    writeComment();
  }
  cancel.addEventListener('click',hideMenu,{signal});
  discard.addEventListener('click',()=>{
    if (pending?.pin && validSelection()) void submit('delete',null);
  },{signal});
  editor.addEventListener('toggle',()=>{
    if (!editor.matches(':popover-open') && pending?.writing) hideMenu();
  },{signal});
  // The preview, the canvas and the Agent use separate browsing contexts.
  const cancelOutside=()=>{if (pending?.writing && !pending.request) hideMenu();};
  window.addEventListener('blur',cancelOutside,{signal});
  window.parent.document.addEventListener('pointerdown',cancelOutside,{capture:true,signal});
  field.addEventListener('input',positionEditor,{signal});
  field.addEventListener('keydown',event=>{
    if (event.isComposing || event.keyCode===229) return;
    if (event.key==='Enter' && !event.shiftKey) {
      event.preventDefault();
      if (!event.repeat) confirm.click();
    }
  },{signal});
  for (const button of [quote,comment]) {
    button.addEventListener('pointerdown', event => event.preventDefault(), {signal});
    button.addEventListener('click',event=>{
      if (!event.isTrusted || pending?.writing || pending?.saving || !validSelection()) return;
      if (atLimit) {
        const rect=rectOf(menu); hideMenu(); tip.textContent='最多可添加 64 条注释，请先移除一条。';
        tip.hidden=false;beside(tip,rect);return;
      }
      if (button===comment) writeComment();
      else void submit('quote','');
    },{signal});
  }
  function validSelection() {
    return pending && shown() && pending.root===active.root && pending.context===context;
  }
  confirm.addEventListener('click',()=>{
    if (pending?.writing && editor.matches(':popover-open') && validSelection()) void submit(pending.pin?'edit':'comment',field.value.trim());
  },{signal});
  function retryComment(message) {
    pending.request=null;
    pending.saving=field.readOnly=discard.disabled=confirm.disabled=false;
    warning.textContent=message;
    positionEditor();
    field.focus({preventScroll:true});
  }
  async function submit(action,text) {
    if (pending.saving) return;
    pending.saving=true;
    if (pending.writing) field.readOnly=discard.disabled=confirm.disabled=true;
    const selected=pending;
    if (selected.pin) {
      const {id,comment:previous}=selected.original;
      selected.request=crypto.randomUUID();
      send('annotation-change',{context,id,previous,action,comment:text,request:selected.request});
      return;
    }
    const source={...selected.source};
    const loc=JSON.parse(source.locator), bytes=selected.bytes;
    if (selected.root.matches(BROWSER)) {
      const match=await inspect(selected.root,'locate',loc);
      if (pending!==selected || selected.context!==context || !shown()) return;
      if (!match?.box) { unavailablePick('原位置已变化，请重新选择。');return; }
    }
    const singleCell=/^[A-Z]+[1-9][0-9]*$/.test(loc.address);
    const anchor=rectOf(selected.writing ? editor : menu);
    const unavailable=(message='无法核对这一选区的显示值，请缩小范围或选择单元格。') => {
      if (pending!==selected || context!==selected.context) return;
      if (selected.writing) { retryComment(message); return; }
      hideMenu();tip.textContent=message;
      tip.hidden=false;align(tip,Math.max(4,Math.min(innerWidth-tip.offsetWidth-4,anchor.x)),Math.max(4,anchor.y));
    };
    if (loc.nativeSelection) {
      const reader=nativeReaders.get(active.root.querySelector('[data-ft-native-office]'));
      let text;
      try {text=await reader?.();} catch { /* the lease may already be gone */ }
      if (pending!==selected || context!==selected.context) return;
      if (typeof text==='string' && text.length>LIMIT) {unavailable('选区内容超过 4000 字，请缩小选区。');return;}
      if (text) source.excerpt=text;
    }
    if (loc.type==='sheet' && !singleCell) {
      const display=displayedSheets.get(selected.root.querySelector('[data-ft-byte-body]'));
      const excerpt=display && display.bytes===bytes && sheetExcerpt(display.sheets,loc);
      if (!excerpt) { unavailable();return; }
      if (excerpt.tooLarge) { unavailable('选区内容超过 4000 字，请缩小选区。');return; }
      source.excerpt=excerpt.text;
    } else if (loc.type==='sheet') {
      const display=displayedSheets.get(selected.root.querySelector('[data-ft-byte-body]'));
      if (!display || display.bytes!==bytes) { unavailable();return; }
      const full=cellExcerpt(display.sheets,loc);
      if (full?.length>LIMIT) { unavailable('选区内容超过 4000 字，请缩小选区。');return; }
      if (full) source.excerpt=full;
    }
    let image=selected.image;
    if (bytes && loc.type==='region') {
      try { image=await cropRegion(selected.root.querySelector(BODY),loc); } catch { /* unreadable surface */ }
      if (!image) source.excerpt='仅引用位置 · '+source.excerpt;
    }
    if (bytes) {
      loc.version=await version(bytes).ready;
      source.locator=JSON.stringify(loc);
    }
    if (pending!==selected || context!==selected.context || !shown() || active.root!==selected.root ||
        bytes!==bytesOf(active.root) || (active.root.matches(FILE) && active.root.dataset.textpreviewUrl!==source.resource)) return;
    if (selected.writing) selected.request=crypto.randomUUID();
    send('annotate',{source,action,comment:text,context,request:selected.request,...(image && {image})});
    if (selected.writing) return;
    hideMenu();
    if (selected.selection) window.getSelection()?.removeAllRanges();
  }
  function clearHighlight() {
    CSS.highlights.delete('ft-reference');
    highlight.hidden=true;
  }
  function highlightPin(pin) {
    clearHighlight();
    const loc=JSON.parse(pin.ftItem.source.locator);
    if (loc.type==='text') {
      const body=active.root.querySelector(BODY);
      const range=body && textRange(body,loc);
      if (range) CSS.highlights.set('ft-reference',new Highlight(range));
      return;
    }
    const {rect,boundary}=pin.ftSurface;
    const x=Math.max(rect.left,boundary.left), y=Math.max(rect.top,boundary.top);
    const w=Math.min(rect.right,boundary.right)-x, h=Math.min(rect.bottom,boundary.bottom)-y;
    if (w<=0 || h<=0) return;
    highlight.toggleAttribute('data-region',loc.type==='region');
    cover(highlight,new DOMRect(x,y,w,h));
  }
  function describe(button) {
    const versionTip=button.dataset.versionTip;
    if (versionTip && pending && !pending.writing) hideMenu();
    if ((!versionTip && !shown()) || button.hidden || picking || pending) return;
    dismissTip();tipOwner=button;
    const item=button.ftItem;
    if (item) {
      highlightPin(button);
      tip.dataset.comment='';
      tip.textContent=item.comment || item.source.excerpt || item.source.location;
    }
    else if (versionTip) tip.textContent=versionTip;
    else tip.replaceChildren('指向网页元素检查样式，拖动框选截图',el('kbd','',/Mac/.test(navigator.platform)?'⇧⌘.':'Ctrl Shift .'));
    if (!tip.textContent) return;
    tip.hidden=false; beside(tip,rectOf(button),'center',item ? 10 : 5);
    button.setAttribute('aria-describedby',tip.id);
  }
  function leaveBubble() {
    clearTimeout(leaveTip);
    leaveTip=setTimeout(dismissTip,180);
  }
  tip.addEventListener('pointerenter',()=>clearTimeout(leaveTip),{signal});
  tip.addEventListener('pointerleave',leaveBubble,{signal});
  tip.addEventListener('pointerdown',event=>event.preventDefault(),{signal});
  tip.addEventListener('click',event=>{if (event.isTrusted) editPin(tipOwner);},{signal});
  function explain(button) {
    button.addEventListener('pointerenter',()=>describe(button),{signal});
    button.addEventListener('click',()=>{if (button.dataset.versionTip) dismissTip();},{signal});
    button.addEventListener('focus',()=>describe(button),{signal});
    const hide=()=>{if (tipOwner===button) button.ftItem ? leaveBubble() : dismissTip();};
    button.addEventListener('pointerleave',hide,{signal});button.addEventListener('blur',hide,{signal});
  }
  function place(item, rect, boundary, occupied, surface=rect) {
    let button=buttons.get(item.id);
    if (!rect || !boundary || rect.right <= boundary.left || rect.left >= boundary.right ||
        rect.bottom <= boundary.top || rect.top >= boundary.bottom || !shown()) {
      if (button) {
        button.hidden=true;
        if (tipOwner===button) dismissTip();
        if (pending?.pin===button) hideMenu();
      }
      return;
    }
    if (!button) {
      button=el('button','ft-ref-pin'); button.type='button'; buttons.set(item.id,button); markers.append(button);
      explain(button);
      button.addEventListener('click',event => {
        if (event.isTrusted) editPin(button);
      },{signal});
    }
    button.ftItem=item; button.ftSurface={rect:surface,boundary}; button.hidden=false;
    if (button.textContent!==String(item.number)) button.textContent=String(item.number);
    button.setAttribute('aria-label','引用 '+item.number);
    const w=button.offsetWidth,h=button.offsetHeight;
    const x0=Math.max(boundary.left,Math.min(boundary.right-w,rect.right-1));
    const y0=Math.max(boundary.top,Math.min(boundary.bottom-h,rect.top-h-1));
    // Search nearby slots in draft order. Even identical anchors must have
    // distinct hit areas, including when the cluster is against a corner.
    for (let radius=0;radius<=occupied.length+1;radius++) {
      for (let dy=-radius;dy<=radius;dy++) for (let dx=-radius;dx<=radius;dx++) {
        if (Math.max(Math.abs(dx),Math.abs(dy))!==radius) continue;
        const x=x0+dx*(w+3),y=y0+dy*(h+3);
        if (x<boundary.left || x+w>boundary.right || y<boundary.top || y+h>boundary.bottom ||
            occupied.some(b=>x<b.right+1 && x+w>b.left-1 && y<b.bottom+1 && y+h>b.top-1)) continue;
        occupied.push(new DOMRect(x,y,w,h));align(button,x,y);
        if (tipOwner===button) describe(button);
        if (pending?.pin===button) {highlightPin(button); positionEditor();}
        return;
      }
    }
    button.hidden=true;
  }
  function draw() {
    renderFrame=0;
    if (!active || !shown()) { markers.hidden=true; hideMenu(); stopPicker(); return; }
    markers.hidden=false;
    if (picking) cover(shield,rectOf(picking.surface));
    if (!active.root.matches(FILE)) { refreshWebMarks(); return; }
    const body=active.root.querySelector(BODY), occupied=[];
    for (const item of items) {
      let rect=null;
      try {
        const loc=JSON.parse(item.source.locator), bytes=bytesOf(active.root);
        if (body && (!loc.version || (bytes && version(bytes).value===loc.version)))
          rect=rectFor(body,loc);
      } catch { /* stale locator */ }
      place(item,rect,rectOf(body?.querySelector('[data-document-zoom-scrollport]') || body),occupied);
    }
  }
  const redraw=() => { if (!renderFrame) renderFrame=requestAnimationFrame(draw); };
  async function inspect(frame, mode, coords) {
    if (!visible(frame) || !visible(window.frameElement)) return null;
    const {x,y,width,height,path,documentKey,fingerprint,textNodes,u,v,level,region}=coords;
    try {
      return await window.parent.FundsAgentWorkbench?.inspectBrowserPoint(
        {name:frame.dataset.ftPickId,mode,x,y,width,height,path,documentKey,fingerprint,textNodes,u,v,level,region});
    } catch {
      return null; // The tools host can be retired during navigation.
    }
  }
  async function refreshWebMarks() {
    const generation=++webUpdate, frame=active.root, rows=items;
    if (!rows.length || !visible(frame)) return;
    const base=rectOf(frame),occupied=[];
    const rects=await Promise.all(rows.map(async item => {
      try {
        const loc=JSON.parse(item.source.locator), result=await inspect(frame,'locate',loc);
        if (result?.box) {
          const [x,y,w,h]=result.box;
          const surface=new DOMRect(base.x+x,base.y+y,w,h);
          // Large elements pin at the click point, but highlight the actual element.
          const anchor=(w>180 || h>80) && Number.isFinite(loc.u) && Number.isFinite(loc.v)
            ? new DOMRect(surface.x+w*loc.u,surface.y+h*loc.v,1,1) : surface;
          return {anchor,surface};
        }
      } catch { /* page navigated */ }
      return null;
    }));
    if (generation===webUpdate && rows===items) rows.forEach((item,i)=>place(item,rects[i]?.anchor,base,occupied,rects[i]?.surface));
  }
  function togglePicker(root) {
    dismissTip(); hideMenu();
    if (picking?.root===root) { stopPicker(); return; }
    start(root);
    if (!context || !shown() || root!==active.root) return;
    stopPicker(); picking={root,surface:root,context}; controls.get(root).setAttribute('aria-pressed','true');
    markers.inert=true;
    cover(shield,rectOf(root)); shield.focus({preventScroll:true});
  }
  function attach(root,button) {
    controls.set(root,button);button.type='button';button.classList.add('ft-ref-tool');
    button.setAttribute('aria-pressed','false');
    button.setAttribute('aria-keyshortcuts',/Mac/.test(navigator.platform)?'Meta+Shift+.':'Control+Shift+.');
    explain(button);
    button.addEventListener('click',event=>{if (event.isTrusted) togglePicker(root);},{signal});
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
      const button=el('button',''); button.setAttribute('aria-label','选取元素');
      const ns='http://www.w3.org/2000/svg', icon=document.createElementNS(ns,'svg');
      icon.setAttribute('viewBox','0 0 24 24');icon.setAttribute('aria-hidden','true');
      const outline=document.createElementNS(ns,'rect');outline.setAttribute('x','3');outline.setAttribute('y','3');
      outline.setAttribute('width','16');outline.setAttribute('height','16');outline.setAttribute('rx','4');
      outline.setAttribute('stroke-dasharray','3 2');
      const pointer=document.createElementNS(ns,'path');pointer.setAttribute('d','M11 10.5 20.8 15l-4.3 1.1-2.2 4.2z');
      pointer.setAttribute('fill','currentColor');icon.append(outline,pointer);button.append(icon);
      attach(root,button);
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
  watch.observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:['hidden','data-ft-earlier','data-ft-editing','data-textpreview-url','data-textpreview-state','aria-selected','data-document-zoom-mode']});
  watch.observe(window.frameElement,{attributes:true,attributeFilter:['hidden']});
  function atPoint(root,x,y) {
    return [...root.querySelectorAll(AREA)].find(target => {
      const r=rectOf(target);return visible(target) && x>=r.left && x<r.right && y>=r.top && y<r.bottom;
    });
  }
  function point(event,frame) { const r=rectOf(frame); return {x:event.clientX-r.x,y:event.clientY-r.y}; }
  function regionRect(start,event,root) {
    const bounds=rectOf(root);
    const left=Math.max(bounds.left,Math.min(start.x,event.clientX));
    const right=Math.min(bounds.right,Math.max(start.x,event.clientX));
    const top=Math.max(bounds.top,Math.min(start.y,event.clientY));
    const bottom=Math.min(bounds.bottom,Math.max(start.y,event.clientY));
    return new DOMRect(left,top,Math.max(0,right-left),Math.max(0,bottom-top));
  }
  function clippedBox(result) {
    const b=rectOf(active.root),[x,y,w,h]=result.box;
    return new DOMRect(b.x+Math.max(0,x),b.y+Math.max(0,y),
      Math.min(b.width,x+w)-Math.max(0,x),Math.min(b.height,y+h)-Math.max(0,y));
  }
  function showElement(result) {
    const rect=clippedBox(result);
    cover(box,rect);
    // Only shade the content rectangle when the whole border box is on screen.
    if (result.insets?.every(Number.isFinite) && result.insets.some(value=>value>2) &&
        rect.width===result.box[2] && rect.height===result.box[3]) {
      box.style.setProperty('--ft-padding',result.insets.map(n=>Math.max(0,n-2)+'px').join(' '));
    }
    tag.textContent=result.tag;
    size.textContent=dimensions({width:result.box[2],height:result.box[3]});
    color.textContent=colorText(result.color);
    background.textContent=colorText(result.backgroundColor);
    color.style.setProperty('--sample',result.color);
    background.style.setProperty('--sample',result.backgroundColor);
    font.textContent=result.font;
    padding.textContent=result.padding;
    margin.textContent=result.margin;
    radius.textContent=result.radius;
    weight.textContent=result.weight;
    card.hidden=false;
    if (card.parentElement===layer) beside(card,rect,'left',8);
  }
  function webCapture(result,coords,origin=result) {
    const [x,y,w,h]=result.box;
    const loc={type:'web',excerptKind:result.excerptKind,path:result.path,tag:result.tag,documentKey:result.documentKey,fingerprint:result.fingerprint,
      textNodes:result.textNodes,u:(coords.x-x)/w,v:(coords.y-y)/h};
    const style=[result.selector,dimensions({width:w,height:h}), '颜色 '+colorText(result.color),
      '背景 '+colorText(result.backgroundColor), '字体 '+result.font,'内边距 '+result.padding,'外边距 '+result.margin,
      '圆角 '+result.radius,'字重 '+result.weight].join(' · ');
    return {loc,title:result.title,excerpt:result.excerpt || '<'+result.tag+'>',location:style,
      element:result,origin,point:coords,rect:clippedBox(result)};
  }
  async function changeLevel(delta) {
    const selected=pending;
    if (!selected?.element || !shown()) return;
    const level=selected.element.level+delta;
    const anchor=selected.origin;
    const coords={...selected.point,level,documentKey:anchor.documentKey};
    const original=await inspect(selected.root,'locate',anchor);
    if (selected!==pending || !shown() || selected.context!==context) return;
    if (!original?.box || original.box.some((n,i)=>Math.abs(n-anchor.box[i])>1)) {
      unavailablePick('原位置已变化，请重新选择。');return;
    }
    const result=await inspect(selected.root,'pick',coords);
    if (selected!==pending || !shown() || selected.context!==context) return;
    if (!result?.box || result.documentKey!==anchor.documentKey ||
        result.path.length!==anchor.path.length-level || result.path.some((n,i)=>n!==anchor.path[i])) {
      unavailablePick('无法选取这一层，请重新选择。');
      return;
    }
    showMenu(webCapture(result,coords,anchor),rectOf(box),context);
  }
  up.onclick=()=>changeLevel(1);
  down.onclick=()=>changeLevel(-1);
  function unavailablePick(message) {
    stopPicker(); hideMenu();
    tip.textContent=message;
    tip.hidden=false;
    beside(tip,rectOf(controls.get(active.root)));
  }
  async function captureWeb(selected, start, event) {
    const root=selected.root, bounds=rectOf(root);
    const at={x:event.clientX,y:event.clientY};
    const area=regionRect(start,event,root);
    const isDrag=Math.max(area.width,area.height)>=DRAG_THRESHOLD;
    const current=()=>!signal.aborted && selected===picking && selected.context===context && shown();
    if (isDrag && Math.min(area.width,area.height)<DRAG_THRESHOLD) {
      unavailablePick('选区过窄，请重新框选。');
      return;
    }
    const coords=isDrag ? {x:area.x-bounds.x,y:area.y-bounds.y,width:area.width,height:area.height} : point(event,root);
    selected.reading=true;
    hoverToken++; lastPoint=null;
    card.hidden=box.hidden=measure.hidden=true;
    if (isDrag) {
      // Wait for the selection outlines and existing pins to leave the captured surface.
      layer.dataset.capturing='';
      await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
    }
    let result;
    try {
      if (current()) result=await inspect(root,isDrag?'region':'pick',coords);
    } finally {
      if (isDrag && selected===picking) {delete layer.dataset.capturing;redraw();}
    }
    if (!current()) return;
    if (result?.obscured) { unavailablePick('选区被遮挡，请关闭浮层后重新框选。');return; }
    if (result?.tooLarge || result?.clipped) {stopPicker();showMenu(result,at,context);return;}
    if (!result?.box || (isDrag && !result.image)) {
      unavailablePick(isDrag ? '网页内容已变化，请重新框选。' : '此处无法选取元素，可拖动框选截图。');
      return;
    }
    stopPicker();
    let capture;
    if (isDrag) {
      const [left,top,width,height]=result.box;
      const rect=new DOMRect(bounds.x+left,bounds.y+top,width,height);
      const label='网页截图 · '+dimensions(rect);
      capture={loc:{type:'region',region:result.region,documentKey:result.documentKey},
        rect,title:result.title,image:result.image,location:label,excerpt:label};
    } else capture=webCapture(result,coords);
    if (active.source.resource!==result.resource) {
      webInfo.set(root,{resource:result.resource});
      activate(root,{kind:'web',resource:result.resource,title:new URL(result.resource).hostname});
      held={root,capture,at,context:selected.context};
    } else showMenu(capture,at,selected.context);
  }
  shield.tabIndex=-1;
  shield.addEventListener('pointerdown',event => {
    if (!event.isTrusted || !picking || picking.reading || event.button !== 0) return;
    event.preventDefault(); shield.setPointerCapture(event.pointerId);
    drag={x:event.clientX,y:event.clientY,area:atPoint(picking.root,event.clientX,event.clientY)};
  },{signal});
  let moving=false, lastPoint=null;
  shield.addEventListener('pointercancel',stopPicker,{signal});
  shield.addEventListener('pointerleave',()=>{
    if (picking?.root.matches(BROWSER)) {lastPoint=null; hoverToken++; card.hidden=true; box.hidden=true;}
  },{signal});
  async function hover() {
    if (moving || drag || picking?.reading || !picking?.root.matches(BROWSER) || !lastPoint) return;
    const selected=picking, token=hoverToken, coords=lastPoint; moving=true;lastPoint=null;
    try {
      const result=await inspect(selected.root,'hover',coords);
      if (token===hoverToken && picking===selected && !drag) {
        if (!result?.box) {box.hidden=card.hidden=true;return;}
        showElement(result);
      }
    } finally { moving=false; if (lastPoint) requestAnimationFrame(hover); }
  }
  shield.addEventListener('pointermove', event => {
    if (!event.isTrusted || !picking || picking.reading) return;
    if (picking.root.matches(BROWSER)) {
      if (!drag) {lastPoint=point(event,picking.root);void hover();return;}
      const area=regionRect(drag,event,picking.root);
      if (Math.max(area.width,area.height)<DRAG_THRESHOLD) return;
      box.dataset.region='';
      card.hidden=true;
      cover(box,area);
      measure.textContent=dimensions(area);
      measure.hidden=false;
      beside(measure,area);
    }
    else if (drag?.area) {
      const r=regionAnchor(picking.root.querySelector(BODY),drag.area,drag.x,drag.y,event.clientX,event.clientY);
      if (r) cover(box,r.rect);
    }
  },{signal});
  shield.addEventListener('pointerup',async event => {
    if (!event.isTrusted || !drag || !picking || event.button !== 0) return;
    const selected=picking, start=drag, at={x:event.clientX,y:event.clientY};
    if (selected.root.matches(BROWSER)) {
      try { await captureWeb(selected,start,event); }
      catch { if (selected===picking) unavailablePick('网页选取未完成，请重试。'); }
    } else {
      const capture=start.area && regionAnchor(selected.root.querySelector(BODY),start.area,start.x,start.y,at.x,at.y);
      stopPicker(); showMenu(capture,at,selected.context);
    }
  },{signal});
  document.addEventListener('pointerdown',event => {
    if (!event.isTrusted || editor.matches(':popover-open') || layer.contains(event.target) || event.target.closest('.ft-ref-tool')) return;
    hideMenu(); dismissTip(); stopPicker();
    const root=event.target.closest(FILE);
    // A scrolled page can extend behind the footer. Those clicks belong to
    // the controls, even when the unclipped page rectangle contains them.
    if (root?.hasAttribute('data-ft-editing') || event.target.closest('.ft-page-footer,[data-document-zoom-controls]')) {
      selectionContext=null;return;
    }
    if (root) start(root);
    selectionContext=context;
    const body=event.target.closest(BODY);
    if (!body || !root || !context || event.button!==0) return;
    const area=atPoint(root,event.clientX,event.clientY);
    // The viewer reserves a normal drag for panning an enlarged image.
    if (area?.matches('img[data-pan="available"]') && !event.altKey) return;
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
    if (!root || !token || active?.root!==root || event.target.closest('.fortune-sheet-area-right,.fortune-zoom-container,.fortune-sheettab-container,.fortune-fx-editor')) return;
    if (event.target.closest('button,input') && !event.target.closest('[data-excel-preview]')) return;
    const at={x:event.clientX,y:event.clientY};
    requestAnimationFrame(() => {
      if (active?.root!==root || context!==token || !shown()) return;
      let capture=textAnchor(body,window.getSelection());
      const target=event.target;
      if (!capture && target.closest('[data-excel-preview]')) capture=sheetAnchor(body,target);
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
  function shortcut(event) {
    if (editor.matches(':popover-open')) return;
    if (event.isTrusted && !event.isComposing && event.code==='Period' && (event.ctrlKey || event.metaKey) && event.shiftKey && !event.altKey &&
        shown() && active.root.matches(BROWSER) && controls.has(active.root)) {
      event.preventDefault(); event.stopImmediatePropagation(); if (!event.repeat) togglePicker(active.root);
    }
  }
  window.parent.addEventListener('keydown',shortcut,{capture:true,signal});
  window.addEventListener('fundstrace:picker-shortcut', () => {
    const root = document.activeElement;
    if (visible(root) && controls.has(root) && root.matches(BROWSER)) togglePicker(root);
  },{signal});
  document.addEventListener('keydown',event => {
    shortcut(event);
    if (event.isComposing || event.keyCode===229) return;
    if (event.key==='Escape' && (picking || pending || !tip.hidden)) {
      event.preventDefault();event.stopImmediatePropagation();dismissTip();stopPicker();hideMenu();window.getSelection()?.removeAllRanges();
    }
  },{capture:true,signal});
  document.addEventListener('selectionchange',()=>{
    if (!pending?.writing && pending?.selection && !menu.contains(document.activeElement)) {
      const body=active?.root.querySelector(BODY),selection=body && textAnchor(body,window.getSelection());
      if (JSON.stringify(selection?.loc)!==pending.source.locator) hideMenu();
    }
  },{signal});
  document.addEventListener('scroll',event => {
    if (menu.contains(event.target) || editor.contains(event.target)) return;
    hideMenu();dismissTip();redraw();
  },{signal,capture:true,passive:true});
  window.addEventListener('resize',()=>{hideMenu();dismissTip();redraw();},{signal});
  const zoomWatch=new MutationObserver(records=>{
    if (records.some(record=>record.target.matches('[data-document-zoom-frame]'))) redraw();
  });
  zoomWatch.observe(document.body,{subtree:true,attributes:true,attributeFilter:['style']});
  let revealNumber=0;
  async function reveal(id, token) {
    const item=items.find(row=>row.id===id);
    if (!item || !shown() || context!==token) return;
    const root=active.root, number=++revealNumber;
    const current=()=>!signal.aborted && number===revealNumber && shown() && context===token &&
      active.root===root && items.some(row=>row.id===id && row.source.locator===item.source.locator);
    const painted=()=>new Promise(done=>requestAnimationFrame(done));
    let found=false;
    try {
      const loc=JSON.parse(item.source.locator);
      stopPicker();hideMenu();dismissTip();
      if (root.matches(BROWSER)) {
        if (!await inspect(root,'reveal',loc) || !current()) return;
        await painted();
        if (!current()) return;
        await refreshWebMarks();
      } else {
        const body=root.querySelector(BODY);
        if (!body) return;
        const bytes=bytesOf(root);
        if (loc.version && (!bytes || await version(bytes).ready!==loc.version || !current() || bytes!==bytesOf(root))) return;
        if (loc.type==='sheet') {
          const grid=body.querySelector('[data-excel-preview]');
          if (selectedSheet(body)?.sheet!==loc.sheet) {
            const tab=[...grid.querySelectorAll('.luckysheet-sheets-item .luckysheet-sheets-item-name')]
              .find(n=>visible(n) && n.textContent.trim()===loc.sheet);
            if (!tab) return;
            tab.click();await painted();
          }
          if (!current() || bytes!==bytesOf(root) || selectedSheet(body)?.sheet!==loc.sheet) return;
          const area=grid.querySelector('.fortune-cell-area');
          grid.querySelector('.luckysheet-scrollbar-x')?.scrollTo({left:Math.max(0,loc.x-area.clientWidth/2)});
          grid.querySelector('.luckysheet-scrollbar-y')?.scrollTo({top:Math.max(0,loc.y-area.clientHeight/2)});
        } else {
          // A reopened PDF mounts placeholders before it paints pages near the viewport.
          if (loc.page && /^\d+$/.test(loc.page)) {
            const page=body.querySelector('[data-pdf-page="'+loc.page+'"]');
            if (!page) return;
            page.scrollIntoView({block:'center',inline:'nearest'});
            const deadline=performance.now()+3500;
            while (current() && performance.now()<deadline && !visible(page.querySelector('[data-document-zoom-surface]'))) await painted();
          }
          if (!current() || bytes!==bytesOf(root)) return;
          const anchor=loc.type==='text' ? nodeAt(body,loc.end)?.parentElement : nodeAt(body,loc.path);
          if (!anchor || !rectFor(body,loc)) return;
          anchor.scrollIntoView({block:'center',inline:'nearest'});
          const r=rectFor(body,loc);
          for (let parent=anchor.parentElement;parent && body.contains(parent);parent=parent.parentElement) {
            const style=getComputedStyle(parent),b=rectOf(parent);
            const dx=parent.scrollWidth>parent.clientWidth && /auto|scroll/.test(style.overflowX) ? r.right-b.left-b.width/2 : 0;
            const dy=parent.scrollHeight>parent.clientHeight && /auto|scroll/.test(style.overflowY) ? r.top-b.top-b.height/2 : 0;
            if (dx || dy) {parent.scrollBy(dx,dy);break;}
          }
        }
        await painted(); if (!current()) return;
        draw();
      }
      if (!current()) return;
      const pin=buttons.get(id);
      if (visible(pin)) {pin.focus({preventScroll:true});describe(pin);found=true;}
    } catch { /* Document changed or the locator is stale. */ }
    finally {
      if (current()) {
        if (!found && buttons.has(id)) buttons.get(id).hidden=true;
        send(found ? 'annotation-revealed' : 'annotation-missed',{id,context});
      }
    }
  }
  window.addEventListener('message', event => {
    if (event.data==='ft-reference-geometry' && active?.root.matches(BROWSER) && event.source===active.root.contentWindow && items.length) {
      redraw(); return;
    }
    if (event.source!==window.parent || event.origin!==location.origin) return;
    if (event.data?.type==='fundstrace-preview:annotation-result') {
      if (!pending?.writing || !pending.request || pending.request!==event.data.request) return;
      if (event.data.ok || event.data.context!==context) hideMenu();
      else if (event.data.stale && pending.pin) {
        const rect=pending.rect;
        hideMenu();dismissTip();
        tip.textContent='注释已变化，请重新打开。';
        tip.hidden=false;beside(tip,rect);
      } else retryComment('草稿暂时无法接收，请重试。');
      return;
    }
    if (event.data?.type==='fundstrace-preview:annotation-reveal') {void reveal(event.data.id,event.data.context);return;}
    if (event.data?.type!=='fundstrace-preview:annotations') return;
    const {kind,resource,items:rows,context:next}=event.data;
    if (!active || resource!==active.source.resource || kind!==active.source.kind) return;
    if (next!==context) {hideMenu();stopPicker();resetMarks();}
    context=typeof next==='string'?next:'';
    nextNumber=event.data.nextNumber;atLimit=event.data.atLimit;
    if (pending?.writing && !pending.saving) previewPin.textContent=String(nextNumber);
    items=context && Array.isArray(rows) ? rows.filter(row => row?.source?.resource===resource && row.source.kind===kind) : [];
    if (pending?.pin && !pending.saving && !items.some(row=>row.id===pending.original.id && row.comment===pending.original.comment)) hideMenu();
    for (const [id,button] of buttons) if (!items.some(row=>row.id===id)) {if (tipOwner===button) dismissTip();button.remove();buttons.delete(id);}
    if (held?.root===active.root && held.context===context) showMenu(held.capture,held.at,context);
    held=null;redraw();
  },{signal});
  sweep();
  return () => {
    for (const dispose of slotDisposers) dispose();
    life.abort();watch.disconnect();zoomWatch.disconnect();cancelAnimationFrame(sweepFrame);cancelAnimationFrame(renderFrame);
    for (const button of controls.values()) button.remove();
    dismissTip();hideMenu();layer.remove(); stylesheet.remove();
  };
}
