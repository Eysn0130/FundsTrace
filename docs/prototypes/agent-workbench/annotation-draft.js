// A native Harness reference holds the entire immutable selection group. The normal
// composer owns draft recovery, undo, send/queue settlement and the session boundary.
const OWNER = 'fundstrace-annotations';
const CHIP = '[data-composer-chip="fundstrace-annotations"]';
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const string = (s, max) => typeof s === 'string' && s.length <= max;

export function validSource(s) {
  return s && ['file', 'web'].includes(s.kind) && string(s.resource, 8192) && s.resource.length > 0
    && string(s.title, 1024) && string(s.locator, 32768) && s.locator.length > 0
    && string(s.excerpt, 32768) && (s.location === undefined || string(s.location, 1024))
    && (s.kind === 'file' || /^https?:\/\//i.test(s.resource));
}
function unpack(ref) {
  const group = JSON.parse(ref);
  if (typeof group.session !== 'string' || !uuid.test(group.session.replace(/^session-/,'')) || !Array.isArray(group.items) || !group.items.length || group.items.length > 64
      || group.items.some(item => !uuid.test(item.id) || !Number.isSafeInteger(item.number) || item.number < 1
        || !string(item.comment, 4096) || !validSource(item.source))) throw Error('这组注释无法读取');
  return group;
}
export function modelText(ref) {
  const {items} = unpack(ref);
  return '\n' + items.map(({number, source, comment}) => {
    let address = source.resource;
    if (source.kind === 'web') {
      const url = new URL(address);
      address = url.origin + url.pathname;
    } else {
      const match = /^dsh-resource:\/\/file\/session\/[^/]+\/(.+)$/.exec(address);
      if (match) {
        const file = decodeURIComponent(match[1]);
        address = file;
        if (/^(?:\/|[A-Z]:[\\/])/i.test(file)) {
          const normalized = file.replaceAll('\\','/'), boundary = normalized.indexOf('/workspace/');
          address = boundary < 0 ? source.title : normalized.slice(boundary+'/workspace/'.length);
        }
      }
    }
    const summary = [source.title,address,source.location].filter((value,index,all) =>
      value && value !== source.excerpt && all.indexOf(value) === index);
    // Line prefixes keep newlines in selected material inside the quotation,
    // including source text that would otherwise look like a user's comment.
    const lines = [summary.join(' · '),source.excerpt];
    if (source.kind === 'web' && source.locator.includes('"type":"web"')) {
      // Keep the inspect target first: a page title is not a control label.
      const {excerptKind} = JSON.parse(source.locator);
      const label = excerptKind==='text' ? '元素可见文字' : excerptKind==='alt' ? '图片替代文本'
        : excerptKind==='tag' ? '元素标签' : '元素摘录';
      lines[0] = label + '：' + source.excerpt;
      lines[1] = '选择器与样式：' + source.location;
      lines.push('来源网页：' + source.title, '地址：' + address);
    }
    const quote = lines.join('\n').replace(/\r\n?|\n/g,'\n> ');
    return '引用 ' + number + '\n> ' + quote + (comment ? '\n\n用户注释：' + comment : '');
  }).join('\n\n') + '\n';
}

// Harness accepts revision-guarded edits in editor coordinates. Each quote,
// command or reference occupies one position, irrespective of its display text.
function chipSpan(state, occurrence) {
  const editor = document.querySelector('[data-conversation-variant=main] [data-composer-input]');
  if (!editor) return null;
  let position = 0, index = 0, start = null;
  // Read only the mounted draft. Check every native reference against the published
  // occurrence order before applying a span to this same revision.
  function visit(node) {
    if (node.nodeType === Node.TEXT_NODE) { position += node.length; return true; }
    if (!(node instanceof Element)) return false;
    if (node.hasAttribute('data-composer-chip')) {
      const item = state.occurrences[index++];
      if (!item || node.dataset.composerChip !== item.source) return false;
      if (item === occurrence) start = position;
      position++;
    } else if (node.matches('[data-composer-quote],[data-composer-command]')) position++;
    else if (node.localName === 'br') {
      // Lexical appends a terminal BR for the caret on an empty line.
      if (node.nextSibling) position++;
    } else if (node.getAttribute('contenteditable') === 'false') return false;
    else for (const child of node.childNodes) if (!visit(child)) return false;
    return true;
  }
  for (const block of editor.children) {
    if (!['p','div'].includes(block.localName) || !visit(block)) return null;
    position++; // Paragraph separator in the public insertion coordinates.
  }
  return start === null || index !== state.occurrences.length ? null :
    {start, end:start + 1, draftRev:state.draftRev};
}

function element(tag, cls, text) {
  const node = document.createElement(tag);
  node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}

function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', '/__agent/ui/navigation/art/icons.svg#i-' + name);
  svg.setAttribute('aria-hidden', 'true');
  svg.append(use);
  return svg;
}

function action(label, run, glyph) {
  const button = element('button', glyph ? 'ft-note-icon' : 'ft-note-action');
  button.type = 'button';
  if (glyph) {
    button.setAttribute('aria-label', label);
    button.title = label;
    button.append(icon(glyph));
  } else button.textContent = label;
  button.onclick = run;
  return button;
}

const MAIN = '[data-conversation-variant=main] ';
const TILE = MAIN + '.ft-note-tile';

// Keep image bytes outside serialized references. The attachment slot is the
// normal size, capability, upload and removal boundary for the active session.
function attachmentRail(ctx, {createElement,Fragment,useLayoutEffect}, layout) {
  const name = 'conversation.input.attachments';
  let current, dispose;
  function mount() {
    if (dispose) return;
    const owner = ctx.slots.entries(name).find(entry => entry.locale === 'conversation');
    if (!owner) return;
    function Rail(props) {
      useLayoutEffect(() => {
        current = props;
        layout();
        return () => { if (current === props) current = null; };
      },[props]);
      // The slot owns the seat. File thumbnails and their upload controls stay with Harness.
      return createElement(Fragment,null,createElement(owner.component,props),createElement('div',{className:'ft-note-seat'}));
    }
    dispose = () => {};
    dispose = ctx.slots.register({name,priority:-1,locale:owner.locale,inject:owner.inject,store:owner.store}, Rail);
  }
  const stop = ctx.slots.subscribe(name,mount);
  mount();
  return {
    forSession: id => current?.sessionId === id ? current : null,
    destroy() { stop(); dispose?.(); },
  };
}

export function installAnnotations(ctx, changed, locate, react) {
  let input, scope, session, unsubscribe, lastRef;
  let edit = null, pinned = false, closeTimer, pendingFrame;
  const life = new AbortController();
  const rail = attachmentRail(ctx,react,scheduleLayout);
  const crops = new WeakMap();
  const thumbnails = new Set();
  function clearThumbnails() {
    for (const url of thumbnails) URL.revokeObjectURL(url);
    thumbnails.clear();
  }
  const pop = element('section','ft-annotation-detail');
  pop.id = 'ft-annotation-detail';
  pop.popover = 'manual';
  pop.setAttribute('role','dialog');
  pop.setAttribute('aria-label','来源注释');
  const css = document.createElement('link');
  css.rel = 'stylesheet';
  css.href = '/__agent/ui/annotation-draft.css';
  document.head.append(css);
  document.body.append(pop);
  const isOpen = () => pop.matches(':popover-open');
  const refOf = () => input?.state.getSnapshot().occurrences.find(item => item.source === OWNER)?.ref || null;
  const tile = element('div','ft-note-tile');
  const trigger = element('button','ft-note-open');
  trigger.type='button';
  trigger.setAttribute('aria-controls',pop.id);
  trigger.setAttribute('aria-expanded','false');
  const count = element('span','ft-note-count');
  trigger.append(icon('threads'),count);
  trigger.onclick = () => {
    if (isOpen() && pinned) hide();
    else show(null);
  };
  const clear = action('移除全部注释', () => {
    if (!commit([])) error();
    else input.focus();
  },'close');
  tile.append(trigger,clear);
  function items() {
    const ref = refOf();
    if (!ref) return [];
    const group = unpack(ref);
    return group.session === session ? group.items : [];
  }
  function hide() {
    clearTimeout(closeTimer);
    edit = null;
    pinned = false;
    if (isOpen()) pop.hidePopover();
    clearThumbnails();
    pop.replaceChildren();
    trigger.setAttribute('aria-expanded','false');
  }
  function sync() {
    const ref = refOf();
    if (ref === lastRef) return;
    lastRef = ref;
    const images = crops.get(input);
    if (images) {
      const visible = new Set(items().map(item => item.id));
      for (const [id, crop] of images) {
        if (visible.has(id)) continue;
        images.delete(id);
        if (input.state.getSnapshot().attachmentIds.includes(crop.upload)) {
          rail.forSession(session)?.onRemoveAttachment(crop.upload);
        }
      }
    }
    if (!ref) { tile.remove(); hide(); }
    else if (isOpen()) {
      if (edit && edit.original !== ref) edit = null;
      draw();
    }
    scheduleLayout();
    changed();
  }
  function select(id, binding) {
    const next = binding && ctx.conversation.input.for(binding.ctx);
    if (session === id && input === next) return;
    unsubscribe?.();
    hide();
    session = id;
    scope = binding?.ctx;
    input = next;
    lastRef = undefined;
    unsubscribe = input?.state.subscribe(sync);
    sync();
  }
  function commit(next) {
    if (!input?.canInsertReferences() || input.state.getSnapshot().phase !== 'plain' || next.length > 64) return false;
    const prev = refOf();
    const state = input.state.getSnapshot();
    const span = prev && chipSpan(state,state.occurrences.find(item => item.source === OWNER && item.ref === prev));
    if (prev && !span) return false;
    if (!next.length) return !!span && scope.bail('slash/input-consume-token', {guard:{kind:'span',span}}) === true;
    const label = next.length + ' 条注释';
    const ref = JSON.stringify({session,items:next});
    const token = {source:OWNER,ref,label,appearance:'file',clipboardText:'〔'+label+'〕'};
    return prev ? input.insertReference(token, span) : input.addReferences([token]);
  }
  function error() { input?.notify('error','草稿已变化，请重新操作'); }
  function finishEdit(cancel) {
    if (!edit) return true;
    const {id, field, original} = edit;
    if (original !== refOf()) { error(); return false; }
    const comment = field.value.trim();
    const all = items();
    const next = all.map(a => a.id === id ? {...a,comment} : a);
    const previous = edit;
    edit = null;
    if (cancel || all.find(a=>a.id===id)?.comment === comment) {
      draw();
    } else if (!commit(next)) {
      edit = previous;
      error();
      return false;
    }
    return true;
  }
  function removeOne(id) {
    if (!finishEdit(false)) return;
    const remaining = items().filter(a => a.id !== id);
    if (!commit(remaining)) { error(); return; }
    if (!remaining.length) input.focus();
  }
  function renderCrop(item, body) {
    const crop = crops.get(input)?.get(item.id);
    if (!crop) return;
    const url = URL.createObjectURL(crop.file);
    thumbnails.add(url);
    const preview = element('img','ft-note-crop');
    preview.alt = '选区预览';
    preview.src = url;
    const group = element('div','ft-note-image');
    const attached = () => input.state.getSnapshot().attachmentIds.includes(crop.upload);
    const toggle = action(attached() ? '移除选区图' : '附上选区图', () => {
      const owner = rail.forSession(session);
      if (!owner || !input.canInsertReferences()) { error(); return; }
      if (attached()) owner.onRemoveAttachment(crop.upload);
      else {
        const before = input.state.getSnapshot().attachmentIds;
        owner.onAddFiles([crop.file]);
        crop.upload = input.state.getSnapshot().attachmentIds.find(id => !before.includes(id));
      }
      toggle.textContent = attached() ? '移除选区图' : '附上选区图';
    });
    group.append(preview,toggle);
    body.append(group);
  }
  function caption(item) {
    const {source} = item;
    const info = element('header','ft-note-heading');
    const title = element('button','ft-note-source', source.title);
    title.type = 'button';
    title.setAttribute('aria-label','定位');
    title.title = '定位到来源 · ' + source.title;
    title.prepend(icon(source.kind === 'web' ? 'link' : 'read'));
    title.onclick = () => { if (finishEdit(false) && locate(item.id)) hide(); };
    info.append(title);
    if (source.location && !/^<[^>]+>$/.test(source.location) && source.location !== source.excerpt) {
      const summary = source.kind === 'web' ? source.location.split(' · ').slice(0,2).join(' · ') : source.location;
      const location = element('small','ft-note-location',summary);
      location.title = source.location;
      info.append(location);
    }
    if (edit?.id !== item.id) {
      info.append(action('编辑注释',()=>show(item.id,true),'edit'),action('移除',()=>removeOne(item.id),'trash'));
    }
    return info;
  }
  function draw() {
    const rows = items();
    clearThumbnails();
    pop.replaceChildren();
    if (!rows.length) {
      pop.append(element('p','ft-note-muted','注释来自另一会话，请移除后重新引用。'));
      return;
    }
    for (const item of rows) {
      const row = element('article','ft-note-row');
      row.dataset.annotation = item.id;
      const body = element('div','ft-note-body');
      const isRegion = item.source.locator.includes('"type":"region"');
      const label = isRegion ? '所选区域' : item.source.kind === 'web' && pinned ? '网页元素' : '所选文本';
      if (pinned) body.append(caption(item));
      body.append(element('span','ft-note-muted',label),element('blockquote','ft-note-excerpt',item.source.excerpt));
      if (pinned && item.source.kind === 'web' && !isRegion && item.source.location?.includes(' · ')) {
        const properties = element('details','ft-note-properties');
        properties.append(element('summary','','元素与样式'));
        for (const field of item.source.location.split(' · ')) properties.append(element('code','',field));
        body.append(properties);
      }
      if (pinned && isRegion) renderCrop(item,body);
      if (edit?.id === item.id) {
        const done = element('div','ft-note-actions');
        const save = () => {
          if (finishEdit(false)) pop.querySelector('[data-annotation="'+item.id+'"] .ft-note-source')?.focus();
        };
        done.append(action('取消',()=>finishEdit(true)),action('保存',save));
        edit.field.onkeydown = e => {
          if (e.key === 'Enter' && !e.isComposing && !e.shiftKey) { e.preventDefault(); save(); }
        };
        body.append(edit.field,done);
      } else if (item.comment) {
        body.append(element('span','ft-note-muted','用户评论'),element('p','ft-note-comment',item.comment));
      }
      row.append(element('span','ft-note-number',item.number),body);
      pop.append(row);
    }
    scheduleLayout();
  }
  function position() {
    if (!isOpen()) return;
    const target = tile.isConnected ? tile : document.querySelector(MAIN+CHIP);
    if (!target) return;
    const bounds = target.getBoundingClientRect();
    const top = bounds.top;
    pop.style.left = Math.max(8, Math.min(innerWidth-pop.offsetWidth-8,bounds.left))+'px';
    pop.style.top = Math.max(8, Math.min(innerHeight-pop.offsetHeight-8,top-pop.offsetHeight-6))+'px';
  }
  function scheduleLayout() {
    if (pendingFrame) return;
    pendingFrame = requestAnimationFrame(() => {
      pendingFrame = 0;
      const seat = document.querySelector(MAIN+'.ft-note-seat');
      const ref = refOf();
      if (!seat || !ref) { tile.remove(); return; }
      const label = unpack(ref).items.length+' 条注释';
      if (count.textContent!==label) count.textContent=label;
      if (tile.parentElement!==seat) seat.append(tile);
      position();
    });
  }
  function show(id, editing = false, pin = true) {
    if (edit && !finishEdit(false)) return false;
    if (!refOf()) return false;
    clearTimeout(closeTimer);
    pinned = pin;
    pop.classList.toggle('ft-note-preview',!pinned);
    if (editing) {
      const target = items().find(row => row.id === id);
      if (!target) return false;
      const field = element('textarea','ft-note-input');
      field.maxLength = 4096;
      field.setAttribute('aria-label','注释内容');
      field.placeholder = '写下你的问题或批注…';
      field.value = target.comment;
      edit = {field,id,original:refOf()};
    }
    draw();
    if (!isOpen()) pop.showPopover();
    trigger.setAttribute('aria-expanded','true');
    position();
    const row = id && [...pop.children].find(el => el.dataset.annotation === id);
    if (row) {
      row.setAttribute('aria-current','true');
      row.scrollIntoView({block:'nearest'});
      edit?.field.focus({preventScroll:true});
    }
    return true;
  }
  function inside(node) { return node instanceof Element && (pop.contains(node) || node.closest(TILE)); }
  function hover(e) {
    if (!inside(e.target)) return;
    clearTimeout(closeTimer);
    if (!isOpen() && !e.target.closest('[aria-label="移除全部注释"]')) show(null,false,false);
  }
  function leave(e) {
    if (!inside(e.target) || inside(e.relatedTarget) || pinned) return;
    clearTimeout(closeTimer);
    closeTimer = setTimeout(() => { if (!pinned && !pop.contains(document.activeElement)) hide(); },220);
  }
  function outside(e) {
    if (!isOpen() || inside(e.target)) return;
    if (finishEdit(true)) hide();
  }
  function key(e) {
    if (e.isComposing) return;
    if (isOpen() && e.key === 'Escape') {
      e.preventDefault(); e.stopPropagation();
      if (finishEdit(true)) { hide(); input?.focus(); }
      return;
    }
    if (e.target===trigger && e.key==='ArrowUp') {
      e.preventDefault();
      if (show(null)) pop.querySelector('button')?.focus();
    }
  }
  const events = [['pointerover',hover],['pointerout',leave],['pointerdown',outside],
    ['keydown',key],['focusin',hover],['focusout',leave],['scroll',position]];
  for (const [name,handler] of events) document.addEventListener(name,handler,{capture:true,signal:life.signal});
  window.addEventListener('resize',position,{signal:life.signal});
  // Focus moving into a sibling document does not send pointerdown here.
  window.addEventListener('blur',() => {
    if (isOpen() && finishEdit(true)) hide();
  },{signal:life.signal});
  const dimensions = new ResizeObserver(position);
  dimensions.observe(pop);
  dimensions.observe(tile);
  ctx.inject(['inputTriggers'], scope => scope.effect(() => scope.inputTriggers.registerSource({
    name:OWNER,trigger:'@',showGroupTitle:false,candidates:async()=>[],onPick:()=>undefined,
    codec:{
      clipboardText:ref=>'〔'+unpack(ref).items.length+' 条注释〕',
      serialize:async ref=>{
        if (unpack(ref).session !== session) throw Error('注释来自另一会话，请移除后在当前会话重新引用');
        return modelText(ref);
      },
    },
    openReference:(target,{ref}) => target.sessionId === session && ref === refOf() && show(null),
  })));
  return {
    select, items,
    change(id,previous,comment) {
      const all=items(), target=all.find(item=>item.id===id);
      if (edit || !target || target.comment!==previous || (comment!==null && !string(comment,4096))) return false;
      if (comment===previous) return true;
      return commit(comment===null ? all.filter(item=>item.id!==id)
        : all.map(item=>item.id===id ? {...item,comment} : item));
    },
    add(source,comment,quote,image) {
      if (!validSource(source) || !string(comment,4096) || !finishEdit(false)) return false;
      const all = items(), id = crypto.randomUUID(), number = Math.max(0,...all.map(item=>item.number))+1;
      const {kind,resource,title,locator,excerpt,location} = source;
      if (!commit([...all,{id,number,source:{kind,resource,title,locator,excerpt,location},comment}])) return false;
      if (image?.type === 'image/png' && image.bytes?.byteLength <= 4*1024*1024 && ArrayBuffer.isView(image.bytes)) {
        const file = new File([image.bytes],'选区-'+number+'.png',{type:'image/png'});
        if (!crops.has(input)) crops.set(input,new Map());
        crops.get(input).set(id,{file});
      }
      if (quote) input.focus();
      return true;
    },
    destroy() {
      unsubscribe?.(); hide(); life.abort(); dimensions.disconnect(); tile.remove();
      rail.destroy();
      cancelAnimationFrame(pendingFrame);
      pop.remove(); css.remove();
    },
  };
}
