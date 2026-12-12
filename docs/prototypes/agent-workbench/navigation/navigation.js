import {discardAttachment} from '../attachments.js';
import {seedMessages} from '../dsh/seed-copy.js';
import {extraChatNames} from './session-seeds.js';
import {installLayout} from './layout.js';

let mountMatrixOrb=null,orbLoading=null,orbRetryAt=0,orbAttempts=0,orbRetryTimer=0;
function ensureMatrixOrb(onLoaded){
  if(mountMatrixOrb)return;
  if(orbLoading)return;
  const now=Date.now();
  if(now<orbRetryAt){
    if(onLoaded&&!orbRetryTimer){
      orbRetryTimer=setTimeout(()=>{orbRetryTimer=0;ensureMatrixOrb(onLoaded)},orbRetryAt-now+50);
    }
    return;
  }
  const spec=orbAttempts===0?'./matrix-orb.js':'./matrix-orb.js?retry='+orbAttempts;
  orbAttempts++;
  const sources=[import(spec)];
  if(window.parent.agentPreviewDock?.harness)sources.push(import('/__agent/loader.js'));
  orbLoading=Promise.any(sources.map(async source=>{
    const mod=await source;
    if(typeof mod.mountMatrixOrb!=='function')throw Error('Missing point matrix renderer');
    return mod;
  })).then(mod=>{
    orbLoading=null;
    mountMatrixOrb=mod.mountMatrixOrb;onLoaded?.();return true;
  },()=>{
    orbLoading=null;orbRetryAt=Date.now()+1500;
    if(onLoaded&&!orbRetryTimer){
      orbRetryTimer=setTimeout(()=>{orbRetryTimer=0;ensureMatrixOrb(onLoaded)},1550);
    }
    return false;
  });
}

const destinations={plugins:['layers','插件'],tasks:['calendar','自动化']};
function el(tag,cls,text){
  const n=document.createElement(tag);if(cls)n.className=cls;if(text)n.textContent=text;return n;
}
const glyphs={list:'threads',layers:'plugins',calendar:'tasks',dots:'more',folder:'archive',
  'layout-sidebar-left-collapse':'fold','chevron-up':'up','chevron-down':'down','chevron-left':'back',
  'import-clock':'clock',filter:'sort','grip-vertical':'sort',pencil:'edit',eye:'read',network:'branch'};
function icon(name){
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),use=document.createElementNS(ns,'use');
  const glyph=glyphs[name]||name;svg.setAttribute('class','nav-icon');svg.setAttribute('aria-hidden','true');
  use.setAttribute('href',new URL('art/icons.svg#i-'+(glyph==='up'?'down':glyph),import.meta.url).href);
  if(glyph==='up')svg.style.transform='rotate(180deg)';
  svg.append(use);return svg;
}
function button(label,glyph,action,cls='',text=true){
  const b=el('button',cls);b.type='button';b.title=label;b.setAttribute('aria-label',label);
  if(glyph)b.append(icon(glyph));if(text)b.append(el('span','nav-label',label));b.onclick=action;return b;
}
// Leave unchanged rows connected while Harness publishes streaming snapshots.
function syncChildren(parent, nodes) {
  const keep = new Set(nodes);
  let changed = false;
  for (const child of Array.from(parent.children)) if (!keep.has(child)) { child.remove(); changed = true; }
  let cursor = parent.firstElementChild;
  for (const node of nodes) {
    if (node !== cursor) {
      if (node.parentNode === parent && parent.moveBefore) parent.moveBefore(node, cursor);
      else parent.insertBefore(node, cursor);
      changed = true;
    }
    cursor = node.nextElementSibling;
  }
  return changed;
}

export function mountNavigation({work,panel,sessions,createSession,activate,current,demo,startOpen,hasSdk,bots,live}){
  const sheet=document.createElement('link');sheet.rel='stylesheet';sheet.href=new URL('navigation.css?v=workbench-navigation-2',import.meta.url);document.head.append(sheet);
  const trigger=panel.querySelector('#history');
  const drawer=el('aside','nav-drawer');drawer.id='agentNavigation';drawer.setAttribute('aria-label','本案工作台');
  const grip=el('div','nav-resize');grip.tabIndex=0;grip.setAttribute('role','separator');grip.setAttribute('aria-orientation','vertical');grip.setAttribute('aria-controls',drawer.id);grip.setAttribute('aria-label','功能区宽度');grip.title='拖动调整功能区宽度';
  const head=el('div','nav-head'), tabs=el('nav','nav-tabs'), tools=el('div','nav-tools'), body=el('div','nav-body');
  tabs.setAttribute('aria-label','功能入口');
  drawer.append(head,tabs,tools,body);
  work.prepend(drawer,grip);
  const pop=el('div','nav-menu');pop.popover='auto';drawer.append(pop);
  const dialog=el('dialog','nav-dialog');dialog.setAttribute('closedby','any');work.append(dialog);
  const dock=window.parent.agentPreviewDock;
  const order=[...sessions.values()].reverse();
  if(demo && order.length>=2){
    for(const name of extraChatNames){
      const session=createSession(name,name.slice(0,4));session.seedKey=name;order.push(session);
    }
    order[1].pinned=true;order[3].unread=true;
  }
  order.forEach((s,i)=>s.touched??=Date.now()-i*60000);
  const rows = new Map();
  function clearRows() {
    if (orbRetryTimer) { clearTimeout(orbRetryTimer); orbRetryTimer = 0; }
    for (const view of rows.values()) view.destroy();
    rows.clear();
    body.replaceChildren();
  }
  let visibleLimit=5,sort='recent',filter='active',dragged=null,menuOwner=null;
  const keyOf=n=>n?.dataset.focusKey||n?.getAttribute('aria-label');
  function notify(text,severity,undo){dock.chatNotice(window,text,severity,undo)}
  function closePop(){if(pop.matches(':popover-open'))pop.hidePopover()}
  const layout=installLayout(work,drawer,grip,trigger,()=>{closePop();if(dialog.open)dialog.close();clearRows()});
  window.addEventListener('pagehide',clearRows);
  ensureMatrixOrb(render);
  const collapse=button('收起会话侧栏','fold',()=>layout.close(true),'nav-icon-btn nav-collapse',false);
  collapse.setAttribute('aria-controls',drawer.id);
  function open(focus=false){
    layout.show();render();
    if(focus)(drawer.querySelector('.nav-thread-pick[aria-current=true]')||head.querySelector('button')).focus();
  }
  function dismiss(){closePop();layout.close()}
  function outside(){closePop();if(!layout.split&&!dialog.open)layout.close()}
  trigger.setAttribute('aria-label','本案工作台');trigger.setAttribute('aria-controls',drawer.id);
  trigger.onclick=()=>layout.open?layout.close(true):open(true);
  function navButton(key){
    const [glyph,label]=destinations[key];
    return button(label,glyph,()=>{closePop();window.parent.agentPreviewDock.openDesignPage(window,key)},'nav-dest');
  }
  function menu(anchor,items){
    if(pop.matches(':popover-open')&&menuOwner===anchor){closePop();return}
    closePop();menuOwner=anchor;anchor.setAttribute('aria-expanded','true');pop.replaceChildren();
    for(const item of items){
      const [label,glyph,action,selected,disabled]=item;
      const b=button(label,glyph,()=>{closePop();anchor.focus();action()},'nav-menu-row');
      if(glyph==='trash')b.classList.add('nav-danger');
      b.disabled=!!disabled;if(selected!==undefined){b.setAttribute('aria-pressed',String(selected));if(selected)b.append(icon('check'))}
      pop.append(b);
    }
    pop.showPopover({source:anchor});
    positionMenu(anchor);
    pop.querySelector('button:enabled')?.focus();
  }
  function positionMenu(anchor){
    const a=anchor.getBoundingClientRect(),w=pop.offsetWidth,h=pop.offsetHeight;
    pop.style.left=Math.max(6,Math.min(a.right-w,innerWidth-w-6))+'px';
    pop.style.top=Math.max(6,Math.min(a.bottom+3+h<=innerHeight?a.bottom+3:a.top-h-3,innerHeight-h-6))+'px';
  }
  pop.addEventListener('beforetoggle',e=>{if(e.newState==='closed')menuOwner?.setAttribute('aria-expanded','false')});
  pop.addEventListener('toggle',()=>{if(!pop.matches(':popover-open'))menuOwner?.setAttribute('aria-expanded','false')});
  pop.addEventListener('keydown',e=>{
    const items=[...pop.querySelectorAll('button:enabled')],i=items.indexOf(document.activeElement);
    if(e.key==='Escape'){e.preventDefault();e.stopPropagation();closePop();menuOwner?.focus()}
    if(['ArrowDown','ArrowUp','Home','End'].includes(e.key)){e.preventDefault();items[e.key==='Home'?0:e.key==='End'?items.length-1:(i+(e.key==='ArrowDown'?1:-1)+items.length)%items.length]?.focus()}
  });
  function prompt(title,initial,accept,commit,extra){
    closePop();dialog.replaceChildren();const form=el('form'),heading=el('h3','',title);heading.id='navPromptTitle';dialog.setAttribute('aria-labelledby',heading.id);form.append(heading);
    const input=el('input');if(initial!==null){input.required=true;input.maxLength=100;input.value=initial;input.setAttribute('aria-label',title);form.append(input)}
    if(extra)form.append(extra);
    const actions=el('div','nav-form-actions');actions.append(button('取消',null,()=>dialog.close()),Object.assign(button(accept,null,null,'nav-primary'),{type:'submit'}));form.append(actions);
    form.onsubmit=e=>{e.preventDefault();if(initial!==null&&!input.value.trim()){input.focus();return}dialog.close();commit(input.value.trim());render()};dialog.append(form);dialog.showModal();(initial!==null?input:actions.firstElementChild).focus();
    if(initial!==null)input.select();
  }
  function select(s){
    if(s.archived){notify('取消归档后可打开会话');return}
    s.unread=false;activate(s);render();if(!layout.split)layout.close();panel.querySelector('#draft').focus();
  }
  function newThread(){
    const reusable=s=>s&&!s.archived&&!s.manuallyNamed&&s.seed==='new'&&s.name==='新会话'&&!s.messages.length&&!s.submitting&&!s.botRow?.running;
    let s=reusable(current())?current():order.find(reusable);
    if(!s){s=createSession('新会话','新会话');order.unshift(s)}
    s.touched=Date.now();filter='active';select(s);

  }
  async function persistEdit(s,fields){
    if(live&&fields.op==='rename'){
      try{await live.rename(s,fields.title);return true}catch{notify('会话未更新，请重试');return false}
    }
    if(!window.parent.agentPreviewDock.storesHistory)return true;
    if(s.historyPending){notify('消息正在保存，请稍后重试');return false}
    try{await window.parent.agentPreviewDock.changeHistory(window,s.id,fields);return true}
    catch{notify('会话未更新，请重试');return false}
  }
  function applyArchive(id,status){
    const s=sessions.get(id);if(!s)return;
    if(status==='removed'){
      const index=order.indexOf(s);if(index!==-1)order.splice(index,1);
      sessions.delete(s.id);
    }else s.archived=status==='archived';
    if(status!=='restored'){
      s.pinned=false;
      if(current()===s){
        const next=order.find(t=>!t.archived);
        if(next)activate(next);else{const blank=createSession('新会话','新会话');order.unshift(blank);activate(blank)}
      }
    }
    if(status==='removed'){if(!live)s.frame?.remove();s.files.forEach(discardAttachment)}
    render();
  }
  async function changeChat(s,status){
    if(s.historyPending||s.submitting||s.changing||!sessions.has(s.id))return;
    s.changing=true;
    try{
      // Live removal already records the decision against its captured case.
      if (live && status === 'removed') {
        await live.remove(s);
        applyArchive(s.id,status);
        return;
      }
      if(live&&(s.harnessId||status!=='restored'))await live.archive(s,status!=='restored',false);
      await dock.updateChat(window,s,status);applyArchive(s.id,status);
      if(status==='archived')notify('会话已归档','success',()=>s.archived&&changeChat(s,'restored'));
      else if(status==='restored')notify('已取消归档','success');
    }catch(error){notify(error?.code==='ARCHIVED_ONLY'?error.message:'会话未更新，请重试','error')}finally{s.changing=false}
  }
  const archive=s=>changeChat(s,s.archived?'restored':'archived');
  async function removeChat(s){
    if(s.historyPending||s.submitting||s.botRow?.running){notify('请等当前任务结束后再删除');return}
    const version=s.operationVersion;
    if(!await dock.confirmChat(window,{title:'删除会话？',message:'「'+s.name+'」将从会话列表和全局搜索中移除。',accept:'删除',danger:true}))return;
    if(s.historyPending||s.submitting||s.botRow?.running||version!==s.operationVersion){notify('会话已变化，请重新确认');return}
    await changeChat(s,'removed');
  }
  async function requestArchive(s){
    if(s.archived || !hasSdk){archive(s);return}
    if(s.submitting){notify('消息正在提交，请稍后归档');return}
    const operation=s.operationVersion;
    let state;try{state=await bots.snapshot(s)}catch{notify('无法核实会话状态，请重试');return}
    if(s.archived)return;
    if(operation!==s.operationVersion || s.submitting || (s.botRow?.epoch===state.epoch && s.botRow.version>state.version)){
      notify('会话已更新，请重新确认');return;
    }
    if(!state.running){if(state.available)archive(s);else notify('会话暂不可归档');return}
    if(await dock.confirmChat(window,{title:'停止任务并归档？',message:'「'+s.name+'」的当前任务仍在运行。',accept:'停止并归档',danger:true})){
      if(s.archived || s.submitting)return;
      let now;try{now=await bots.snapshot(s)}catch{notify('无法核实会话状态');return}
      if(s.submitting || operation!==s.operationVersion || now.epoch!==state.epoch || now.turn!==state.turn){notify('会话已更新，请重新确认');return}
      s.botRow=now;
      const completionVersion=(s.operationVersion||0)+(now.running?1:0);
      if(now.running && !await bots.perform(s,'stop')){notify('任务未停止，会话仍在列表中');return}
      try{now=await bots.snapshot(s,row=>row.epoch!==state.epoch || row.turn!==state.turn || (!row.running && row.available))}catch{notify('未收到停止回执，请重试');return}
      if(now.epoch!==state.epoch || now.turn!==state.turn || now.running || !now.available || (s.operationVersion||0)!==completionVersion || s.submitting){notify('任务状态已变化，请重试');return}
      if(!s.archived)archive(s);
    }
  }
  function fork(s){
    const branch=createSession(s.name+(hasSdk?' · 副本':' · 分支'),s.short,s.seed);
    branch.messages=structuredClone(s.messages);branch.touched=Date.now();order.unshift(branch);select(branch);
  }
  function reorder(s,delta){
    const group=order.filter(t=>!t.archived&&!!t.pinned===!!s.pinned),target=group[group.indexOf(s)+delta];
    if(target)move(s,target);
  }
  function move(s,target){
    if(s===target||!target||!!s.pinned!==!!target.pinned||s.archived||target.archived)return;
    const at=order.indexOf(target);order.splice(order.indexOf(s),1);order.splice(at,0,s);sort='manual';render();
  }
  function rowMenu(s,b){
    const group=order.filter(t=>!t.archived&&!!t.pinned===!!s.pinned),i=group.indexOf(s);
    const items=s.archived?[]:[
      [s.pinned?'取消置顶':'置顶会话',s.pinned?'unpin':'pin',()=>togglePin(s)],
      ['重命名','pencil',()=>prompt('重命名会话',s.name,'保存',async name=>{if(!await persistEdit(s,{op:'rename',title:name}))return;s.manuallyNamed=true;s.name=name;s.short=name.slice(0,4);if(s.frame)s.frame.title=name;if(s===current())activate(s);else render()})],
      [s.unread?'标为已读':'标为未读','eye',()=>{s.unread=!s.unread;render()}],
      live?['分叉会话','network',async()=>{try{await live.fork(s)}catch{notify('会话未分叉，请重试')}},undefined,!s.harnessId||s.botRow?.running]
        :[hasSdk?'复制可见记录':'分叉会话','network',()=>fork(s),undefined,!s.messages.length&&!['review','usd'].includes(s.seed)],
    ];
    if(sort==='manual'&&!s.archived)items.push(['上移','chevron-up',()=>reorder(s,-1),undefined,i===0],['下移','chevron-down',()=>reorder(s,1),undefined,i===group.length-1]);
    items.push(['复制会话 ID','copy',async()=>{try{await navigator.clipboard.writeText(s.harnessId||s.id);notify('已复制会话 ID')}catch{notify('浏览器未允许复制')}}],
      [s.archived?'取消归档':'归档会话','folder',()=>requestArchive(s)],
      ['删除','trash',()=>removeChat(s),undefined,s.submitting||s.historyPending||s.botRow?.running]);
    menu(b,items);
  }
  function createRow(s) {
    const r = el('div', 'nav-thread');
    const pick = button(s.name, null, () => select(s), 'nav-thread-pick');
    const label = pick.querySelector('.nav-label');
    const unread = el('i', 'nav-unread'), folder = icon('folder');
    const work = el('span', 'nav-working');
    work.setAttribute('aria-hidden', 'true');
    const more = button(s.name+'的操作', 'dots', e => rowMenu(s, e.currentTarget), 'nav-ellipsis', false);
    more.setAttribute('aria-haspopup', 'true');
    const unpin = button('取消置顶聊天', 'pinned', async () => {
      await togglePin(s);
      if (pick.isConnected) pick.focus({preventScroll:true});
    }, 'nav-unpin', false);
    let orb = null;
    function destroy() {
      orb?.destroy();
      orb = null;
    }
    r.oncontextmenu=e=>{e.preventDefault();rowMenu(s,more)};
    r.ondragstart=e=>{dragged=s;e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',s.id)};
    r.ondragover=e=>{if(dragged)e.preventDefault()};r.ondrop=e=>{e.preventDefault();if(dragged)move(dragged,s);dragged=null};r.ondragend=()=>dragged=null;
    function update() {
      const running = Boolean(!s.archived && s.botRow?.running);
      if (menuOwner === more && pop.matches(':popover-open') &&
          (running !== (work.parentNode === pick) || !!s.pinned !== (unpin.parentNode === r) ||
           !!s.archived !== (folder.parentNode === pick) || !!s.unread !== (unread.parentNode === pick))) {
        // The available actions changed. An unchanged stream keeps the menu and its focus.
        closePop();
        more.focus({preventScroll:true});
      }
      r.dataset.active = String(s === current());
      r.draggable = sort === 'manual' && !s.archived;
      if (s === current()) pick.setAttribute('aria-current', 'true');
      else pick.removeAttribute('aria-current');
      pick.dataset.focusKey = 'thread-' + s.id;
      more.dataset.focusKey = 'actions-' + s.id;
      if (label.textContent !== s.name) {
        label.textContent = s.name;
        pick.setAttribute('aria-label', pick.title = s.name);
        more.setAttribute('aria-label', more.title = s.name + '的操作');
      }
      const children = [];
      if (s.unread) children.push(unread);
      if (running) children.push(work);
      if (s.archived) children.push(folder);
      syncChildren(pick, [...children, label]);
      syncChildren(r, s.pinned ? [pick, unpin, more] : [pick, more]);
      if (running) {
        const act = s.botRow.activity || {state:'thinking', density:3};
        pick.setAttribute('aria-description', act.label || '循迹思考中');
        work.dataset.activity = act.state;
        work.style.setProperty('--ft-orb-pitch', (100 / Math.min(4, act.density)) + '%');
        if (orb) orb.set(act);
        else if (mountMatrixOrb) {
          try { orb = mountMatrixOrb(work, {size:16, maxDensity:4, state:act.state, density:act.density}); }
          catch { /* The CSS dots remain visible. */ }
        } else ensureMatrixOrb(render);
      } else {
        pick.removeAttribute('aria-description');
        destroy();
      }
      return r;
    }
    return {element:r, update, destroy};
  }
  function row(s) {
    if (!rows.has(s)) rows.set(s, createRow(s));
    return rows.get(s).update();
  }
  async function togglePin(s){
    const next=!s.pinned;
    if(live){try{await live.pin(s,next)}catch{notify('会话未更新，请重试');return}}
    s.pinned=next;render();
  }
  const groupLabels = [];
  let rangeButton;
  const empty = el('p','nav-empty');
  function threads(){
    const focused = body.contains(document.activeElement) ? document.activeElement : null;
    const focusKey = keyOf(focused);
    const nodes = [];
    const filtered=order.filter(s=>filter==='all'||(filter==='archived')===!!s.archived);
    if(sort==='recent')filtered.sort((a,b)=>b.touched-a.touched);
    const pins=filtered.filter(s=>s.pinned),rest=filtered.filter(s=>!s.pinned);
    const caption = filter==='archived'?'归档会话':pins.length?'已置顶':'最近会话';
    if (label.textContent !== caption) label.textContent = caption;
    if(pins.length)nodes.push(...pins.map(row));
    if(rest.length){
      const attention=rest.findLastIndex((s,i)=>i<50&&(s===current()||s.unread||s.botRow?.running));
      visibleLimit=Math.max(visibleLimit,attention+1);
      const visible=rest.slice(0,visibleLimit);
      const today=new Date(),yesterday=new Date(today);
      yesterday.setDate(today.getDate()-1);
      let previousGroup, groupIndex = 0;
      for(const session of visible){
        const date=new Date(session.touched).toDateString();
        const group=filter==='archived'?'已归档':sort==='manual'?'本案会话':
          date===today.toDateString()?'今天':date===yesterday.toDateString()?'昨天':'更早';
        if(group!==previousGroup) {
          const heading = groupLabels[groupIndex] ??= el('div','nav-group');
          if (heading.textContent !== group) heading.textContent = group;
          nodes.push(heading);
          groupIndex++;
        }
        previousGroup=group;
        nodes.push(row(session));
      }
      const expand = rest.length > visibleLimit;
      if (expand || visibleLimit > Math.max(5,attention+1)) {
        const text = expand ? '展开其余 '+(rest.length-visibleLimit)+' 个会话' : '收起';
        if (rangeButton?.title !== text) {
          rangeButton = button(text, expand ? 'chevron-down' : 'chevron-up', () => {
            visibleLimit = expand ? visibleLimit + 5 : 5;
            render();
          }, 'nav-expand');
        }
        nodes.push(rangeButton);
      }
    }
    if (!filtered.length) {
      empty.textContent = filter === 'archived' ? '暂无已归档会话' : '暂无会话';
      nodes.push(empty);
    }
    const reordered = syncChildren(body, nodes);
    for (const [session, view] of rows) {
      if (view.element.parentNode === body) continue;
      if (view.element.contains(menuOwner)) closePop();
      view.destroy();
      rows.delete(session);
    }
    if (reordered && body.contains(menuOwner) && pop.matches(':popover-open')) positionMenu(menuOwner);
    if (reordered && focusKey && document.activeElement === document.body) {
      // insertBefore may drop focus during a reorder on older renderers.
      const match = [...body.querySelectorAll('button')].find(button => keyOf(button) === focusKey);
      match?.focus({preventScroll:true});
    }
  }
  function views(anchor){menu(anchor,[
    ['最近更新','import-clock',()=>{sort='recent';render()},sort==='recent'],['手动排序','grip-vertical',()=>{sort='manual';render()},sort==='manual'],
    ...[['active','隐藏已归档'],['all','全部对话'],['archived','仅已归档']].map(([key,label])=>[label,'folder',async()=>{
      filter=key;render();
      if(live && key!=='active'){
        try{await live.prepareArchiveList()}catch{if(filter===key)notify('归档会话尚未就绪，请重试')}
      }
    },filter===key])
  ])}
  function openSearch(){window.parent.agentPreviewDock.openSearch(window)}
  function searchRecords(){
    return order.filter(s=>s.name!=='新会话'||s.manuallyNamed||s.messages.length||s.draft||s.files.length).map(s=>{
      return {id:s.id,seedKey:s.seedKey,name:s.name,touched:s.touched,
        archived:!!s.archived,parts:[s.draft,...s.messages.map(m=>m.text),...seedMessages(s.seed)].filter(Boolean),
        files:[...s.files.map(f=>({name:f.file.name,kind:f.kind,thumbnail:f.url})),...s.messages.flatMap(m=>(m.files||[]).map(f=>({...f,messageId:m.id})))]};
    });
  }
  // Live sessions arrive from Harness after mount; the map is authoritative for membership.
  function adopt(){
    for(const s of sessions.values())if(!order.includes(s)){s.touched??=Date.now();order.unshift(s)}
    for(let i=order.length-1;i>=0;i--)if(sessions.get(order[i].id)!==order[i])order.splice(i,1);
  }
  const newButton=button('新建会话','new-chat',newThread,'nav-new');
  head.append(newButton,collapse);
  tabs.append(...Object.keys(destinations).map(navButton));
  const actions=el('div','nav-actions'), label=el('span','nav-caption');
  actions.append(label,
    button('全局搜索','search',openSearch,'nav-icon-btn',false),
    button('视图选项','filter',e=>views(e.currentTarget),'nav-icon-btn',false));
  tools.append(actions);
  function render(){
    adopt();
    if(layout.open)threads();
  }
  document.addEventListener('pointerdown',e=>{if(!drawer.contains(e.target)&&!trigger.contains(e.target)&&e.target!==grip&&!dialog.contains(e.target))outside()},true);
  drawer.addEventListener('keydown',e=>{if(e.key==='Escape'&&!e.defaultPrevented&&!pop.matches(':popover-open')){layout.close(true);e.preventDefault();e.stopPropagation()}});
  function restoreRecord(row){
    let session=sessions.get(row.id);
    if(!session&&row.seedKey){
      const placeholder=order.find(s=>s.seedKey===row.seedKey);
      // Two windows can independently turn the same example into distinct journals.
      if(placeholder&&(placeholder.hasJournal||placeholder.historyPending||placeholder.messages.length||
          placeholder.composer||placeholder.draft||placeholder.files.length||placeholder.submitting||placeholder.manuallyNamed)){
        delete placeholder.seedKey;
      }else session=placeholder;
    }
    if(!session&&row.status==='removed')return;
    if(!session){session=createSession(row.title,row.short,row.seed);order.push(session)}
    if(session.id!==row.id){sessions.delete(session.id);session.id=row.id;sessions.set(row.id,session)}
    if(row.seedKey)session.seedKey=row.seedKey;
    if(row.title){session.name=row.title;session.short=row.short;session.touched=row.stamp}
    if(row.messages)session.messages=row.messages;
    if(row.hasJournal&&!session.messages.length){session.hasJournal=true;session.needsJournal=true}
    if(session===current()&&row.status==='restored')activate(session);
    applyArchive(session.id,row.status);
  }
  dock.previewConversationRows(window).forEach(restoreRecord);
  work.dataset.navDesign='approved';
  render();
  if(startOpen)open();
  const shortcuts = {
    'sidebar.left.toggle': () => trigger.click(),
    'session.new': newThread,
    'session.search': () => {
      if (!layout.open) open();
      openSearch();
    },
  };
  return {show:open,dismiss,outside,shortcuts,searchRecords,applyArchive,restoreRecord,
    openRecord(hit){
      const target=order.find(s=>hit.sessionId?s.id===hit.sessionId:s.seedKey===hit.seedKey);
      if(!target)return false;
      if(target.archived){
        filter='archived';visibleLimit=Math.max(visibleLimit,order.length);open();
        body.querySelector('[data-focus-key="'+CSS.escape('actions-'+target.id)+'"]')?.focus();
      }else{
        let attachment;
        if(hit.type==='document'||hit.type==='image'){
          const files=hit.messageId?target.messages.find(m=>m.id===hit.messageId)?.files:target.files.map(f=>({name:f.file.name}));
          if(!files?.some(f=>f.name===hit.title))return false;
        }
        select(target);
        if(hit.type==='document'||hit.type==='image'){
          attachment=hit.messageId?target.frame?.contentDocument?.querySelector('[data-message-id="'+CSS.escape(hit.messageId)+'"]'):
            [...panel.querySelectorAll('#files .tile')].find(tile=>tile.title===hit.title);
          if(attachment){attachment.tabIndex=-1;attachment.focus();attachment.scrollIntoView({block:'nearest'})}
        }
      }
      return true;
    },
    focusSearch(){(drawer.hidden?trigger:tools.querySelector('[aria-label="全局搜索"]'))?.focus()},
    refresh:render};
}
