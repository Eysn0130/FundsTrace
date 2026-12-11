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
    const citation = {来源:source.title, 地址:address, 位置:source.location || undefined, 摘录:source.excerpt};
    return '引用 ' + number + '（所选资料）\n' + JSON.stringify(citation) + (comment ? '\n用户注释：' + comment : '');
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

export function installAnnotations(ctx, changed, locate) {
  let input, scope, session, unsubscribe, lastRef, editId = null, newCommentId = null, open = false, pinned = false, closeTimer;
  const pop = document.createElement('section');
  pop.className = 'ft-annotation-detail'; pop.popover = 'manual';
  pop.setAttribute('aria-label','来源注释'); pop.setAttribute('role','dialog');
  const css = document.createElement('link'); css.rel = 'stylesheet'; css.href = '/__agent/ui/annotation-draft.css';
  document.head.append(css); document.body.append(pop);
  const refOf = () => input?.state.getSnapshot().occurrences.find(item => item.source === OWNER)?.ref || null;
  function items() {
    const ref = refOf();
    if (!ref) return [];
    const group = unpack(ref);
    return group.session === session ? group.items : [];
  }
  function hide() {
    clearTimeout(closeTimer); closeTimer = null; editId = null; newCommentId = null; pinned = false; open = false;
    if (pop.matches(':popover-open')) pop.hidePopover();
  }
  function sync() {
    const ref = refOf();
    if (ref === lastRef) return;
    lastRef = ref;
    if (!ref) hide();
    else if (open) draw();
    changed();
  }
  function select(id, binding) {
    const next = binding && ctx.conversation.input.for(binding.ctx);
    if (session === id && input === next) return;
    unsubscribe?.(); hide(); session = id; scope = binding?.ctx; input = next; lastRef = undefined;
    unsubscribe = input?.state.subscribe(sync); sync();
  }
  function commit(next) {
    if (!input?.canInsertReferences() || input.state.getSnapshot().phase !== 'plain' || next.length > 64) return false;
    const prev = refOf(), ref = JSON.stringify({session,items:next});
    const label = next.length + ' 条注释';
    const token = {source:OWNER,ref,label,appearance:'file',clipboardText:'〔'+label+'〕'};
    if (!prev) return next.length > 0 && input.addReferences([token]);
    const state = input.state.getSnapshot();
    const span = chipSpan(state,state.occurrences.find(item => item.source === OWNER && item.ref === prev));
    if (!span) return false;
    return next.length ? input.insertReference(token, span) : scope.bail('slash/input-consume-token', {guard:{kind:'span',span}}) === true;
  }
  function button(text, action) {
    const b = document.createElement('button'); b.type = 'button'; b.textContent = text; b.onclick = action; return b;
  }
  function line(tag, cls, value) {
    const e = document.createElement(tag); e.className = cls; e.textContent = value; return e;
  }
  function error() { input?.notify('error','草稿已变化，请重新操作'); }
  function finishEdit(cancel) {
    const id = editId, field = pop.querySelector('textarea');
    if (!id || !field) return true;
    const all = items();
    const comment = field.value.trim();
    const next = id === newCommentId && (cancel || !comment) ? all.filter(a => a.id !== id)
      : all.map(a => a.id === id && !cancel ? {...a,comment} : a);
    if (!commit(next)) { error(); return false; }
    editId = newCommentId = null;
    if (open) draw();
    return true;
  }
  function draw() {
    pop.replaceChildren();
    for (const item of items()) {
      const row = document.createElement('article'); row.dataset.annotation = item.id;
      row.append(line('strong','source',item.number + ' · ' + item.source.title));
      if (item.source.location) row.append(line('small','location',item.source.location));
      row.append(line('blockquote','excerpt',item.source.excerpt));
      if (item.id === editId) {
        const field = document.createElement('textarea'); field.maxLength = 4096;
        field.setAttribute('aria-label','注释内容'); field.value = item.comment; row.append(field);
        const save = () => {
          if (finishEdit(false)) pop.querySelector('[data-annotation="'+item.id+'"] button')?.focus();
        };
        row.append(button('保存',save),button('取消',() => finishEdit(true)));
        field.onkeydown = e => { if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); save(); } };
      } else {
        if (item.comment) row.append(line('p','comment',item.comment));
        row.append(button('定位',() => { if (locate(item.id)) hide(); }),button('编辑注释',() => show(item.id,true)),button('移除',() => {
          if (!commit(items().filter(a => a.id !== item.id))) error();
          if (!refOf()) input.focus();
        }));
      }
      pop.append(row);
    }
  }
  function position() {
    const chip = document.querySelector('[data-conversation-variant=main] '+CHIP);
    if (!chip || !open) return;
    const box = chip.getBoundingClientRect();
    pop.style.left = Math.max(6, Math.min(innerWidth-pop.offsetWidth-6,box.left))+'px';
    pop.style.top = Math.max(6,box.top-pop.offsetHeight-6)+'px';
  }
  function show(id, edit = false, pin = true) {
    if (editId && editId !== id && !finishEdit(false)) return false;
    if (!refOf()) return false;
    clearTimeout(closeTimer); closeTimer = null; pinned = pin; editId = edit ? id : null; open = true;
    draw(); pop.showPopover(); position();
    const row = id && [...pop.children].find(el => el.dataset.annotation === id);
    if (row) {
      row.setAttribute('aria-current','true');
      row.scrollIntoView({block:'nearest'});
      if (edit) row.querySelector('textarea')?.focus();
    }
    return true;
  }
  function hover(e) {
    if (pop.contains(e.target) || e.target.closest?.(CHIP)) {
      clearTimeout(closeTimer); closeTimer = null;
      if (!open) show(null,false,false);
    } else if (open && !pinned && !closeTimer) closeTimer = setTimeout(() => {closeTimer=null; hide();},250);
  }
  function outside(e) {
    if (!open || pop.contains(e.target) || e.target.closest?.(CHIP)) return;
    if (finishEdit(false)) hide();
  }
  function key(e) {
    if (open && e.key === 'Escape') {e.preventDefault();e.stopPropagation();if (finishEdit(true)) hide();input?.focus();}
  }
  function focusChip(e) {
    if (e.target.closest?.(CHIP)) show(null);
  }
  const events = [['pointerover',hover],['pointerdown',outside],['keydown',key],['focusin',focusChip]];
  for (const [name, handler] of events) document.addEventListener(name,handler,true);
  window.addEventListener('resize',position);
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
    select, items, show,
    add(source,comment,edit) {
      if (!validSource(source) || !string(comment,4096)) return false;
      if (!finishEdit(false)) return false;
      const all = items(), id = crypto.randomUUID(), number = Math.max(0,...all.map(item=>item.number))+1;
      const {kind,resource,title,locator,excerpt,location} = source;
      if (!commit([...all,{id,number,source:{kind,resource,title,locator,excerpt,location},comment}])) return false;
      if (edit) { newCommentId = id; show(id,true); } else input.focus();
      return true;
    },
    destroy() {
      unsubscribe?.(); hide(); for (const [name, handler] of events) document.removeEventListener(name,handler,true);
      window.removeEventListener('resize',position); pop.remove(); css.remove();
    },
  };
}
