import { createHash } from 'node:crypto';

// A fixed, read-only hit test in the external document. No IPC, app objects, or
// host callbacks enter the page. Its answer is untrusted display data.
function hitTest(mode, x, y, path, appOrigin, textNodes, level) {
  const url = new URL(location.href);
  if (url.origin===appOrigin || !['http:','https:'].includes(url.protocol) || url.username || url.password) return null;
  // Geometry invalidations carry no page or host data. The preview checks the
  // source window and redraws only pins already belonging to its active draft.
  if (mode!=='hover' && !globalThis.ftReferenceResize) {
    let pending=false;
    const invalidate=() => {
      if (!pending) { pending=true; requestAnimationFrame(() => {pending=false;parent.postMessage('ft-reference-geometry','*');}); }
    };
    addEventListener('scroll',invalidate,true);addEventListener('resize',invalidate);
    globalThis.ftReferenceResize=new ResizeObserver(invalidate);
    globalThis.ftReferenceContent=new MutationObserver(invalidate);
  }
  const page=url.href;
  const title=mode==='pick' || mode==='region' ? document.title.split(/[?#]/,1)[0].trim().slice(0,100) : undefined;
  // A location alone cannot distinguish two loads of the same document.
  const instance=globalThis.ftReferenceDocument ??= crypto.getRandomValues(new Uint32Array(4)).join('-');
  if (mode==='region') return {page,title,instance,scrollX,scrollY,innerWidth,innerHeight};
  let element=document.documentElement;
  const restricted='input,textarea,select,[contenteditable]:not([contenteditable=false]),iframe,object,embed';
  const allowed=el=>el && el!==document.body && el!==document.documentElement &&
    !el.closest(restricted+', [hidden], [inert], [aria-hidden=true]') && !el.querySelector(restricted) &&
    el.checkVisibility({opacityProperty:true,visibilityProperty:true});
  if (mode==='locate' || mode==='reveal') {
    for (const n of path) { element=element?.children[n]; if (!element) return null; }
  } else {
    element=document.elementFromPoint(x,y);
    if (!element || element.closest(restricted)) return null;
    if (element.closest('[aria-hidden=true]')) element=element.closest('button[aria-label],[role=button][aria-label]');
    for (let i=0;i<level;i++) element=element?.parentElement;
  }
  if (!allowed(element)) return null;
  const rect=element.getBoundingClientRect();
  if (rect.width<=0 || rect.height<=0) return null;
  const tag=element.localName.slice(0,30);
  const result={page,instance,tag,box:[rect.x,rect.y,rect.width,rect.height]};
  if (mode==='hover' || mode==='pick') {
    const style=getComputedStyle(element);
    // Stop at the first unique structural selector. Names, URLs, classes,
    // IDs and form values never become part of a copied selector.
    let selector='';
    const unique=()=>document.querySelectorAll(selector).length===1 && element.matches(selector);
    for (let node=element,depth=0;node;node=node.parentElement) {
      if (++depth>64 || !/^[a-z][a-z0-9_-]{0,63}$/i.test(node.localName)) return null;
      const suffix=selector ? ' > '+selector : '';
      selector=node.localName+suffix;
      if (unique()) break;
      const siblings=[...node.parentElement.children].filter(el=>el.localName===node.localName);
      if (siblings.length>1) {
        selector=node.localName+':nth-of-type('+(siblings.indexOf(node)+1)+')'+suffix;
        if (unique()) break;
      }
    }
    const sides = ['Top','Right','Bottom','Left'];
    const insets = sides.map(side => parseFloat(style['padding'+side]) + parseFloat(style['border'+side+'Width']));
    result.inspection={tag,box:result.box,level,canAscend:level<4 && !!allowed(element.parentElement),selector,insets,
      color:style.color.slice(0,100),backgroundColor:style.backgroundColor.slice(0,100),
      font:(style.fontSize+' '+style.fontFamily.split(/[?#]/,1)[0]).slice(0,160),
      padding:style.padding.slice(0,100),margin:style.margin.slice(0,100),
      radius:style.borderRadius.slice(0,100),weight:style.fontWeight.slice(0,16)};
    if (mode==='hover') return result;
  }
  globalThis.ftReferenceResize.observe(element);
  // Same-size text replacement does not notify ResizeObserver. Limit this
  // observer to picked elements, and revalidate in the original isolated world.
  globalThis.ftReferenceContent.observe(element,{subtree:true,childList:true,characterData:true,
    attributes:true,attributeFilter:['hidden','aria-hidden','inert','class','style']});
  const indices = [];
  for (let el = element; el && el !== document.documentElement; el = el.parentElement) {
    indices.unshift(Array.prototype.indexOf.call(el.parentElement.children, el));
    if (indices.length > 64) return null;
  }
  // innerText follows rendered text, including its line breaks. Controls and
  // editable fields nested in a container do not become part of a quotation.
  const walker=document.createTreeWalker(element,NodeFilter.SHOW_TEXT);
  // A clipped container quotes only the visible text nodes. Remember their
  // ordinals, never the unselected text, so scroll/reveal checks the same subset.
  const displayed=[], included=[];
  let filtered=Boolean(textNodes), index=-1, length=0;
  function clipped(parent, r) {
    if (mode!=='pick') return false;
    if (r.left < 0 || r.top < 0 || r.right > innerWidth || r.bottom > innerHeight) return true;
    for (let node=parent;node && node!==document.documentElement;node=node.parentElement) {
      const style=getComputedStyle(node);
      if (style.overflowX==='visible' && style.overflowY==='visible') continue;
      const bounds=node.getBoundingClientRect();
      if ((style.overflowX!=='visible' && (r.left<bounds.left || r.right>bounds.right)) ||
          (style.overflowY!=='visible' && (r.top<bounds.top || r.bottom>bounds.bottom))) return true;
    }
    return false;
  }
  for (let text=walker.nextNode();text;text=walker.nextNode()) {
    const parent=text.parentElement;
    if (!text.textContent.trim()) continue;
    index++;
    if (textNodes && textNodes[included.length]!==index) continue;
    if (!parent?.checkVisibility({opacityProperty:true,visibilityProperty:true}) || parent.closest('[inert],[aria-hidden=true],script,style')) {
      filtered=true; continue;
    }
    const range=new Range();range.selectNodeContents(text);
    const r=range.getBoundingClientRect();
    if (r.width<1 || r.height<1 || clipped(parent,r)) {filtered=true;continue;}
    if ((length+=text.textContent.trim().length)>4000) return {...result,tooLarge:true};
    displayed.push(text.textContent);
    included.push(index);
  }
  if (textNodes && included.length!==textNodes.length) return null;
  // An icon-only labelled button is inspectable. Keep its non-rendered
  // accessibility label and any decorative/hidden children out of the quotation.
  if (mode==='pick' && filtered && !included.length && !element.matches('button[aria-label],[role=button][aria-label]'))
    return {...result,clipped:true};
  const excerpt=String((filtered ? displayed.join(' ') : element.innerText) || (element.localName==='img' && element.getAttribute('alt')) || '').trim();
  if (excerpt.length>4000) return {...result,tooLarge:true};
  const excerptKind = !excerpt ? 'tag' : element.localName==='img' ? 'alt' : 'text';
  return {...result, title, path:indices, excerpt, excerptKind, textNodes:filtered ? included : undefined};
}

// Only the two trusted owner documents can supply the offset into the owned
// WebContents. Never accept an application/window coordinate from a renderer.
function captureBounds(frame, current, box, zoom) {
  if (frame!==current || document.hidden || visualViewport.scale!==1) return null;
  const host=frame.ownerDocument.defaultView.frameElement;
  const [x,y,width,height]=box;
  let left=x,top=y,right=x+width,bottom=y+height,originX=0,originY=0;
  for (const owner of [frame,host]) {
    const doc=owner.ownerDocument, rect=owner.getBoundingClientRect();
    if (Math.abs(rect.width-owner.offsetWidth)>1 || Math.abs(rect.height-owner.offsetHeight)>1) return null;
    const ox=rect.left+owner.clientLeft,oy=rect.top+owner.clientTop;
    left+=ox;top+=oy;originX+=ox;originY+=oy;
    right=Math.min(right+ox,rect.right);
    bottom=Math.min(bottom+oy,rect.bottom);
    // The rounded page host clips the bottom corners of the web surface.
    const shell=owner.closest('#appPageHost');
    if (shell) {
      const bounds=shell.getBoundingClientRect(),radius=parseFloat(getComputedStyle(shell).borderBottomLeftRadius);
      if (bottom>bounds.bottom-radius) {
        left=Math.max(left,bounds.left+radius);
        right=Math.min(right,bounds.right-radius);
      }
    }
    // The split handle overlaps the rightmost few pixels of the web surface.
    const splitter=doc.getElementById('agentPreviewSplitter');
    if (splitter?.checkVisibility()) right=Math.min(right,splitter.getBoundingClientRect().left);
    if (right-left<2 || bottom-top<2) return null;
    for (const px of [left+1,(left+right)/2,right-1]) {
      for (const py of [top+1,(top+bottom)/2,bottom-1]) {
        if (doc.elementFromPoint(px,py)!==owner) return {obscured:true};
      }
    }
    // A toast or pointer-transparent picker can cover only part of the crop
    // and escape hit testing. Keep the product watermark and empty overlay roots.
    for (const el of doc.querySelectorAll('body *')) {
      if (el.contains(owner) || el.id==='watermark') continue;
      const r=el.getBoundingClientRect();
      if (!r.width || !r.height || r.left>=right || r.right<=left || r.top>=bottom || r.bottom<=top ||
          !el.checkVisibility({opacityProperty:true,visibilityProperty:true})) continue;
      const style=getComputedStyle(el);
      if (style.pointerEvents!=='none' || style.backgroundColor!=='rgba(0, 0, 0, 0)' ||
          style.backgroundImage!=='none' || !el.childElementCount) return {obscured:true};
    }
  }
  // capturePage consumes integral device-independent pixels. Round *inwards*
  // at both ends, including when an iframe is positioned on a half pixel.
  const sx=Math.ceil(left*zoom),sy=Math.ceil(top*zoom);
  const w=Math.floor(right*zoom)-sx,h=Math.floor(bottom*zoom)-sy;
  if (sx<0 || sy<0 || w<1 || h<1) return null;
  return {bounds:{x:sx,y:sy,width:w,height:h},box:[left-originX,top-originY,right-left,bottom-top]};
}

// One short-lived debugger connection per owned WebContents. Refuse an
// existing debugger owned by a different feature, and release only our attach.
const leases = new WeakMap();
function acquire(contents) {
  const debug=contents.debugger;
  let lease=leases.get(contents);
  if (!lease) {
    if (debug.isAttached()) return null;
    debug.attach('1.3');
    lease={count:0,timer:0};
    leases.set(contents,lease);
    debug.once('detach',() => { clearTimeout(lease.timer); leases.delete(contents); });
  }
  clearTimeout(lease.timer); lease.count++;
  return () => {
    if (--lease.count || leases.get(contents)!==lease) return;
    // A short grace period coalesces rapid hover events inside a picking gesture.
    lease.timer=setTimeout(() => {
      if (leases.get(contents)===lease && !contents.isDestroyed() && debug.isAttached()) debug.detach();
    },900);
  };
}
const frameName = /^ft-pick-[0-9a-f-]{36}$/i;
const validPath = path => Array.isArray(path) && path.length > 0 && path.length <= 64 &&
  path.every(i => Number.isSafeInteger(i) && i >= 0 && i < 1000000);

export async function inspectBrowserPoint(contents, toolsUrl, request, active) {
  if (!request || !frameName.test(request.name) || !['hover','pick','locate','reveal','region'].includes(request.mode)) return null;
  const {name, mode, x, y, width, height, level=0} = request;
  const locating=mode==='locate' || mode==='reveal';
  const region=locating ? request.region : undefined;
  if (!Number.isInteger(level) || level<0 || level>4) return null;
  if (mode==='region' && ![width,height].every(n=>Number.isFinite(n) && n>0 && n<100000)) return null;
  if (region!=null && (!Array.isArray(region) || region.length!==4 ||
      !region.every((n,i)=>Number.isFinite(n) && (i<2 ? Math.abs(n)<1e8 : n>0 && n<100000)))) return null;
  const textNodes=locating ? request.textNodes : undefined;
  if (textNodes!=null && (!Array.isArray(textNodes) || textNodes.length>4000 ||
      !textNodes.every((n,i) => Number.isSafeInteger(n) && n>=0 && (!i || n>textNodes[i-1])))) return null;
  if (locating ? !region && !validPath(request.path) :
    ![x,y].every(value => Number.isFinite(value) && value >= 0 && value < 100000)) return null;
  // The trusted app DOM identifies the *visible iframe element*, including when
  // several tabs opened the same URL. CDP resolves that exact owner to a frame.
  const select = (name, toolsUrl) => {
    const host = document.querySelector('#outputsPage .op-frame.op-tools:not([hidden])');
    const visible={opacityProperty:true,visibilityProperty:true};
    if (!host?.checkVisibility(visible) || host.contentWindow.location.href.split('#')[0] !== toolsUrl) return null;
    return [...host.contentDocument.querySelectorAll('iframe[data-sidebar-browser-frame]')]
      .find(f => f.dataset.ftPickId === name && f.checkVisibility(visible) && f.getBoundingClientRect().height) || null;
  };
  const expression = '(' + select.toString() + ')(...' + JSON.stringify([name,toolsUrl]) + ')';
  const debug = contents.debugger;
  let session, object, release;
  try {
    release=acquire(contents); if (!release) return null;
    const call = (method, params, target) => debug.sendCommand(method,params,target);
    const {result} = await call('Runtime.evaluate',{expression});
    object=result?.objectId;
    if (!object || !active()) return null;
    const {node} = await call('DOM.describeNode',{objectId:object,depth:0});
    if (!node.frameId || node.localName !== 'iframe') return null;
    const options={frameId:node.frameId,worldName:'fundstrace-browser-reference'};
    let world;
    try { world=await call('Page.createIsolatedWorld',options); }
    catch {
      // Site-isolated out-of-process iframes have their own target session.
      ({sessionId:session}=await call('Target.attachToTarget',{targetId:node.frameId,flatten:true}));
      world=await call('Page.createIsolatedWorld',options,session);
    }
    if (!active()) return null;
    const evaluate=async expression=>(await call('Runtime.evaluate',{
      expression,contextId:world.executionContextId,returnByValue:true},session)).result?.value;
    const script='(' + hitTest.toString() + ')(...' + JSON.stringify([region?'region':mode,x,y,
      locating && !region ? request.path : null,new URL(toolsUrl).origin,textNodes,level]) + ')';
    const answer=await evaluate(script);
    if (!active() || !answer || !await contents.mainFrame.executeJavaScript('Boolean('+expression+')')) return null;
    // The same iframe node can navigate during a hit test. Resolving its live
    // URL inside the original execution context also rejects destroyed worlds.
    if (await evaluate('location.href')!==answer.page || !active()) return null;
    const actual=new URL(answer.page);
    if (actual.origin===new URL(toolsUrl).origin) return null;
    const documentKey=createHash('sha256').update(actual.href+'\n'+answer.instance).digest('hex');
    if ((locating || request.documentKey!=null) && request.documentKey!==documentKey) return null;
    if (mode==='region' || region) {
      if (region) {
        const locate=(instance,page,[x,y,w,h],reveal)=>{
          if (location.href!==page || globalThis.ftReferenceDocument!==instance) return null;
          if (reveal) scrollTo({left:x+(w-innerWidth)/2,top:y+(h-innerHeight)/2,behavior:'instant'});
          return {box:[x-scrollX,y-scrollY,w,h]};
        };
        const found=await evaluate('('+locate.toString()+')(...'+JSON.stringify([answer.instance,actual.href,region,mode==='reveal'])+')');
        return active() ? found : null;
      }
      if (x+width>answer.innerWidth+1 || y+height>answer.innerHeight+1) return null;
      const box=[x,y,width,height], zoom=contents.getZoomFactor();
      const measure=async ()=>(await call('Runtime.callFunctionOn',{objectId:object,returnByValue:true,
        functionDeclaration:'function(){return ('+captureBounds.toString()+')(this,'+expression+','+JSON.stringify(box)+','+zoom+')}'})).result?.value;
      const area=await measure();
      if (!area || !active()) return null;
      if (area.obscured) return {obscured:true};
      // Layout can already report a clear rectangle while the compositor
      // still holds the previous toast or selector overlay. Wait in the
      // owning document, then check both the document and the clip again.
      const painted=await contents.mainFrame.executeJavaScript(`new Promise(resolve => {
        const timer = setTimeout(() => resolve(false), 800);
        requestAnimationFrame(() => requestAnimationFrame(() => {
          clearTimeout(timer);
          resolve(!document.hidden);
        }));
      })`);
      if (!painted || !active() || contents.getZoomFactor()!==zoom ||
          JSON.stringify(await measure())!==JSON.stringify(area) ||
          JSON.stringify(await evaluate(script))!==JSON.stringify(answer) || !active()) return null;
      const image=await contents.capturePage(area.bounds,{stayHidden:true});
      // Never return pixels after a change of owner, document, scroll or layout.
      if (!active() || image.isEmpty() || contents.getZoomFactor()!==zoom) return null;
      const after=await measure();
      if (!active() || !after) return null;
      if (after.obscured) return {obscured:true};
      if (JSON.stringify(after)!==JSON.stringify(area) ||
          JSON.stringify(await evaluate(script))!==JSON.stringify(answer) || !active()) return null;
      const {width:w,height:h}=image.getSize();
      const thumbnail=Math.max(w,h)>1280 ? image.resize(w>=h ? {width:1280} : {height:1280}) : image;
      const bytes=thumbnail.toPNG();
      if (!bytes.length || bytes.length>4*1024*1024) return null;
      const [left,top,wide,high]=area.box;
      return {box:area.box,documentKey,region:[left+answer.scrollX,top+answer.scrollY,wide,high],
        title:answer.title || actual.hostname,resource:actual.origin+actual.pathname,
        image:{type:'image/png',bytes:new Uint8Array(bytes)}};
    }
    if (mode==='hover') return {...answer.inspection,documentKey};
    if (answer.clipped) return {clipped:true};
    if (answer.tooLarge) return mode==='pick' ? {tooLarge:true} : null;
    if (locating) {
      const fingerprint=createHash('sha256').update(answer.tag+'\n'+answer.excerpt).digest('hex');
      if (request.fingerprint!==fingerprint) return null;
      if (mode==='reveal') {
        const scroll=(path,page,instance,u,v) => {
          if (location.href!==page || globalThis.ftReferenceDocument!==instance) return;
          let node=document.documentElement;
          for (const index of path) node=node?.children[index];
          node?.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
          if (node && Number.isFinite(u) && Number.isFinite(v) && u>=0 && u<=1 && v>=0 && v<=1) {
            const r=node.getBoundingClientRect(),x=r.x+r.width*u,y=r.y+r.height*v;
            if (x<0 || x>=innerWidth || y<0 || y>=innerHeight)
              window.scrollBy({left:x-innerWidth/2,top:y-innerHeight/2,behavior:'instant'});
          }
        };
        await call('Runtime.evaluate',{expression:'('+scroll.toString()+')(...'+JSON.stringify([request.path,actual.href,answer.instance,request.u,request.v])+')',contextId:world.executionContextId},session);
      }
      return {box:answer.box};
    }
    if (!validPath(answer.path) || typeof answer.excerpt!=='string' || answer.excerpt.length>4000) return null;
    const fingerprint=createHash('sha256').update(answer.tag+'\n'+answer.excerpt).digest('hex');
    return {...answer.inspection,title:answer.title || actual.hostname,resource:actual.origin+actual.pathname,documentKey,fingerprint,path:answer.path,excerpt:answer.excerpt,excerptKind:answer.excerptKind,textNodes:answer.textNodes};
  } catch { return null; }
  finally {
    if (session) await debug.sendCommand('Target.detachFromTarget',{sessionId:session}).catch(()=>{});
    if (object) await debug.sendCommand('Runtime.releaseObject',{objectId:object}).catch(()=>{});
    release?.();
  }
}
