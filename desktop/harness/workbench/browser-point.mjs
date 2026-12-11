import { createHash } from 'node:crypto';

// A fixed, read-only hit test in the external document. No IPC, app objects, or
// host callbacks enter the page. Its answer is untrusted display data.
function hitTest(mode, x, y, path, appOrigin, textNodes) {
  const url = new URL(location.href);
  if (url.origin===appOrigin || !['http:','https:'].includes(url.protocol) || url.username || url.password) return null;
  let element = document.documentElement;
  if (mode === 'locate' || mode==='reveal') {
    for (const n of path) { element = element?.children[n]; if (!element) return null; }
  } else element = document.elementFromPoint(x, y);
  if (!element || element === document.body || element === document.documentElement ||
      element.closest('input,textarea,select,[contenteditable]:not([contenteditable=false]),iframe,object,embed')) return null;
  const rect = element.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  const result = {page: url.href, box: [rect.x, rect.y, rect.width, rect.height]};
  if (mode === 'hover') {
    const style=getComputedStyle(element);
    return {...result,tag:element.localName.slice(0,30),color:style.color.slice(0,100),
      font:(style.fontSize+' '+style.fontFamily).slice(0,160)};
  }
  // Geometry invalidations carry no page or host data. The preview checks the
  // source window and redraws only pins already belonging to its active draft.
  if (!globalThis.ftReferenceResize) {
    let pending=false;
    const invalidate=() => {
      if (!pending) { pending=true; requestAnimationFrame(() => {pending=false;parent.postMessage('ft-reference-geometry','*');}); }
    };
    addEventListener('scroll',invalidate,true);addEventListener('resize',invalidate);
    globalThis.ftReferenceResize=new ResizeObserver(invalidate);
    globalThis.ftReferenceContent=new MutationObserver(invalidate);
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
  if (element.querySelector('input,textarea,select,[contenteditable]:not([contenteditable=false])')) return null;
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
  if (mode==='pick' && filtered && !included.length) return {...result,clipped:true};
  const excerpt=String((filtered ? displayed.join(' ') : element.innerText) || (element.localName==='img' && element.getAttribute('alt')) || '').trim();
  if (excerpt.length>4000) return {...result,tooLarge:true};
  const tag = element.localName.slice(0, 30);
  const title=mode==='pick' ? document.title.split(/[?#]/,1)[0].trim().slice(0,100) : undefined;
  return {...result, title, resource:url.origin + url.pathname, path: indices, tag, excerpt, textNodes:filtered ? included : undefined};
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
  if (!request || !frameName.test(request.name) || !['hover','pick','locate','reveal'].includes(request.mode)) return null;
  const {name, mode, x, y} = request;
  const textNodes=['locate','reveal'].includes(mode) ? request.textNodes : undefined;
  if (textNodes!=null && (!Array.isArray(textNodes) || textNodes.length>4000 ||
      !textNodes.every((n,i) => Number.isSafeInteger(n) && n>=0 && (!i || n>textNodes[i-1])))) return null;
  if (['locate','reveal'].includes(mode) ? !validPath(request.path) :
    ![x,y].every(value => Number.isFinite(value) && value >= 0 && value < 100000)) return null;
  // The trusted app DOM identifies the *visible iframe element*, including when
  // several tabs opened the same URL. CDP resolves that exact owner to a frame.
  const select = (name, toolsUrl) => {
    const host = document.querySelector('#outputsPage .op-frame.op-tools:not([hidden])');
    if (!host?.checkVisibility() || host.contentWindow.location.href.split('#')[0] !== toolsUrl) return null;
    return [...host.contentDocument.querySelectorAll('iframe[data-sidebar-browser-frame]')]
      .find(f => f.dataset.ftPickId === name && f.checkVisibility() && f.getBoundingClientRect().height) || null;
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
    const script='(' + hitTest.toString() + ')(...' + JSON.stringify([mode,x,y,['locate','reveal'].includes(mode)?request.path:null,new URL(toolsUrl).origin,textNodes]) + ')';
    const read=await call('Runtime.evaluate',{expression:script,contextId:world.executionContextId,returnByValue:true},session);
    const answer=read.result?.value;
    if (!active() || !answer || !await contents.mainFrame.executeJavaScript('Boolean('+expression+')')) return null;
    // The same iframe node can navigate during a hit test. Resolving its live
    // URL inside the original execution context also rejects destroyed worlds.
    const now=await call('Runtime.evaluate',{expression:'location.href',contextId:world.executionContextId,returnByValue:true},session);
    if (now.result?.value!==answer.page || !active()) return null;
    const actual=new URL(answer.page);
    if (actual.origin===new URL(toolsUrl).origin) return null;
    if (mode==='hover') return {box:answer.box,tag:answer.tag,color:answer.color,font:answer.font};
    if (answer.clipped) return {clipped:true};
    if (answer.tooLarge) return mode==='pick' ? {tooLarge:true} : null;
    const documentKey=createHash('sha256').update(actual.href).digest('hex');
    if (mode==='locate' || mode==='reveal') {
      const fingerprint=createHash('sha256').update(answer.tag+'\n'+answer.excerpt).digest('hex');
      if (request.documentKey!==documentKey || request.fingerprint!==fingerprint) return null;
      if (mode==='reveal') {
        const scroll=(path,page,u,v) => {
          if (location.href!==page) return;
          let node=document.documentElement;
          for (const index of path) node=node?.children[index];
          node?.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
          if (node && Number.isFinite(u) && Number.isFinite(v) && u>=0 && u<=1 && v>=0 && v<=1) {
            const r=node.getBoundingClientRect(),x=r.x+r.width*u,y=r.y+r.height*v;
            if (x<0 || x>=innerWidth || y<0 || y>=innerHeight)
              window.scrollBy({left:x-innerWidth/2,top:y-innerHeight/2,behavior:'instant'});
          }
        };
        await call('Runtime.evaluate',{expression:'('+scroll.toString()+')(...'+JSON.stringify([request.path,actual.href,request.u,request.v])+')',contextId:world.executionContextId},session);
      }
      return {box:answer.box};
    }
    if (!validPath(answer.path) || typeof answer.excerpt!=='string' || answer.excerpt.length>4000) return null;
    const fingerprint=createHash('sha256').update(answer.tag+'\n'+answer.excerpt).digest('hex');
    return {box:answer.box,title:answer.title || actual.hostname,resource:actual.origin+actual.pathname,documentKey,fingerprint,path:answer.path,tag:answer.tag,excerpt:answer.excerpt,textNodes:answer.textNodes};
  } catch { return null; }
  finally {
    if (session) await debug.sendCommand('Target.detachFromTarget',{sessionId:session}).catch(()=>{});
    if (object) await debug.sendCommand('Runtime.releaseObject',{objectId:object}).catch(()=>{});
    release?.();
  }
}
