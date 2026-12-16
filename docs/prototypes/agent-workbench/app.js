import {installModelChooser} from './model-chooser.js';
import {initialChats} from './navigation/session-seeds.js';
import {mountScopePicker} from './scope-picker.js';
import {attachmentStrip, stageFiles, discardAttachment} from './attachments.js';
import {mountWardrobe} from './bot/wardrobe.js';
import {connectBotSessions} from './bot/session.js';
import {liveAvailable, connectLive} from './live.js';
const $=s=>document.querySelector(s);
const ui={work:$('.workspace'),panel:$('.panel'),draft:$('#draft'),form:$('#composer'),files:$('#files'),picker:$('#picker'),send:$('#send'),status:$('#status')};
const sessions=new Map();
let active, pickingFor, navigation;
const chromeHeader = ui.panel.querySelector('header');
const composerFooter = ui.panel.querySelector('footer');
function syncTranscriptInsets(frame) {
 const root = frame?.contentDocument?.documentElement;
 if (!root || !frame.getClientRects().length) return;
 const footerHeight = (ui.panel.clientHeight - composerFooter.offsetTop) + 'px';
 const previousHeight = root.style.getPropertyValue('--agent-composer-inset');
 const atEnd = previousHeight && previousHeight !== footerHeight &&
   root.scrollHeight - root.clientHeight - root.scrollTop <= 2;
 root.style.setProperty('--agent-chrome-inset', chromeHeader.offsetHeight + 'px');
 root.style.setProperty('--agent-composer-inset', footerHeight);
 if (atEnd) root.scrollTop = root.scrollHeight;
}
const chromeSize = new ResizeObserver(() => syncTranscriptInsets(active?.frame));
chromeSize.observe(chromeHeader);
chromeSize.observe(composerFooter);
function wheelTranscript(event, frame) {
 if (!frame || event.ctrlKey || event.shiftKey || Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;
 const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? frame.clientHeight : 1;
 const view = frame.contentDocument?.defaultView;
 if (!view) return;
 view.scrollBy(0, event.deltaY * unit);
 event.preventDefault();
}
chromeHeader.addEventListener('wheel', event => {
 if (!event.target.closest('.popover')) wheelTranscript(event, active?.frame);
}, {passive:false});
function createSession(name,short,seed='new',id=crypto.randomUUID()){
 const s={id,name,short,seed,draft:'',files:[],messages:[],access:seed==='new' && embedded && parent.agentPreviewDock.hasConversationSettings ? conversationPreferences.defaultPermission || null : 'workspace-write',selection:[0,0],frame:null,ready:false};
 sessions.set(s.id,s);return s;
}
const mode = new URLSearchParams(location.search).get('dock');
const embedded = window.parent !== window && (mode === 'new' || mode === 'review');
let conversationPreferences = embedded ? parent.agentPreviewDock.conversationPreferences || {} : {};
function applyConversationPreferences(session) {
 if (!session.ready) return;
 const body = session.frame.contentDocument.body;
 const prefs = conversationPreferences;
 const styles = {
  '--font-size-body': prefs.fontSize && prefs.fontSize+'px',
  '--line-height-body': prefs.fontSize && Math.round(prefs.fontSize*1.55)+'px',
  '--font-family-ui': prefs.textFontFamily,
  '--font-family-mono': prefs.codeFontFamily,
  '--conversation-code-size': prefs.codeFontSize && prefs.codeFontSize+'px',
 };
 for (const [key,value] of Object.entries(styles)) {
  if (value) body.style.setProperty(key,value);
  else body.style.removeProperty(key);
 }
 session.frame.contentWindow.postMessage({kind:'work-step-preferences', view:prefs.transcriptView,
  collapse:prefs.collapseTiming, folded:prefs.foldedReplies, language:prefs.language},location.origin);
}
const beam = ui.form.querySelector('.composer-beam');
function syncBeam() {
 if (!presented || document.hidden || !active?.botOnline) {
  beam.removeAttribute('data-state');
  return;
 }
 const phase = active.botRow?.phase;
 const next = phase==='thinking' || phase==='stream' ? 'active' : 'fading';
 if (next===beam.dataset.state || (next==='fading' && !beam.dataset.state)) return;
 // A short reasoning chunk can end while the light is still fading in.
 const opacity = beam.dataset.state ? getComputedStyle(beam).getPropertyValue('--composer-beam-opacity') : '0';
 beam.style.setProperty('--beam-from', opacity);
 beam.dataset.state=next;
}
beam.addEventListener('animationend', event => {
 if (event.target===beam && event.animationName==='composer-beam-out' && beam.dataset.state==='fading') {
  beam.removeAttribute('data-state');
 }
});
const avatar = mountWardrobe($('#agentBot'));
// The desktop workbench connects the real Harness; the synthetic preview keeps its SDK fixture.
const liveMode = embedded && liveAvailable();
const bots = liveMode ? connectLive(avatar, () => {
 navigation?.refresh();
 if (active) {
  $('#short').textContent=active.short; resize(); syncBeam();
  if(active.harnessId&&!active.composer&&!active.composerAsked){active.composerAsked=true;void loadAccess(active)}
 }
}, {sessions, createSession, activate: s => activate(s), onReady: () => void carryDraft()}) : connectBotSessions(avatar, embedded ? parent.agentPreviewDock.botPort : 0, background => {
 if(background){navigation?.refresh();return}
 if (active) { resize(); syncBeam(); }
});
let inView = true;
let presented = !embedded || (!window.frameElement.hidden && !window.frameElement.parentElement.hidden);
function updateBotVisibility() {
 bots.show(presented && !document.hidden);
 avatar.setVisible(presented && inView && !document.hidden);
}
const visibility = new IntersectionObserver(([entry]) => {
 inView = entry.isIntersecting;
 updateBotVisibility();
});
visibility.observe($('#agentBot'));
document.addEventListener('visibilitychange', updateBotVisibility);
let firstSession;
if (mode === 'new') {
  firstSession = createSession('新会话','新会话');
} else {
  for(const entry of initialChats){
    firstSession=createSession(entry.name,entry.short,entry.seed);
    firstSession.seedKey=entry.seed;
  }
}
let liveBound=false;
function bindFrame(s){
 if(s.frame)return;
 if(liveMode){s.frame=bots.frame;if(liveBound)return;liveBound=true}
 let f=liveMode?bots.frame:document.createElement('iframe');
 if(!liveMode){ f.title=s.name+' · DeepSeek Harness 原生会话'; f.src='dsh/index.html?view=floating-2&seed='+s.seed;}
 f.addEventListener('load', () => {
  const doc = f.contentDocument;
  if (!doc?.defaultView) return;
  syncTranscriptInsets(f);
  if (embedded) window.parent.FundsConversationShortcuts?.attachWindow(doc.defaultView);
  // Live sessions use the upstream double-Esc stop, which already steps aside for menus and approval cards.
  if(!liveMode)doc.addEventListener('keydown',stopShortcut,true);
  for (const type of ['pointerdown','keydown','wheel']) doc.addEventListener(type,avatar.onPresence,{passive:true});
  doc.addEventListener('pointerdown', () => { closePop(); closeComposerMenus(); scopePicker.close(); navigation?.outside(); });
  // An exposed gutter belongs to the transcript even beside a composited iframe overlay.
  doc.addEventListener('wheel', event => {
   const x = event.clientX;
   if (event.clientY >= composerFooter.offsetTop &&
       (x < composerFooter.offsetLeft || x >= composerFooter.offsetLeft + composerFooter.offsetWidth)) {
    wheelTranscript(event, f);
   }
  }, {passive:false});
 });
 s.frame=f;if(!liveMode)$('#transcripts').append(f);
}
function syncMessages(s){
 if(s.ready&&!liveMode)s.frame.contentWindow.postMessage({kind:'local-messages',items:s.messages},location.origin);
}
window.addEventListener('message',e=>{
 if(e.origin!==location.origin||e.data?.kind!=='dsh-ready')return;
 for(const s of sessions.values())if(s.frame?.contentWindow===e.source){s.ready=true;applyConversationPreferences(s);syncMessages(s);break}
});
function displaySessionName(){
 navigation?.refresh();
 $('#short').textContent=active.short;
 $('#history').title=(navigation?'本案工作台 · ':'本案会话 · ')+active.name;
 $('#transcripts').setAttribute('aria-label','当前会话 · '+active.name);
}
async function hydrateJournal(s){
 if(!s.needsJournal)return true;
 if(s.loadingJournal)return s.loadingJournal;
 s.loadingJournal=(async()=>{
   const messages=[];
   do{
     const page=await parent.agentPreviewDock.changeHistory(window,s.id,{op:'read',start:messages.length});
     if(!sessions.has(s.id))return false;
     messages.push(...page.messages.map(m=>({id:m.id,text:m.text,files:[]})));
     if(messages.length>=page.total)break;
   }while(true);
   s.messages=messages;s.needsJournal=false;syncMessages(s);return true;
 })().catch(()=>{if(s===active)report(s,'历史消息未能读取，请重新打开会话。');return false})
 .finally(()=>{s.loadingJournal=null});
 return s.loadingJournal;
}
function activate(s){
 if (active!==s){beam.removeAttribute('data-state');modelChooser.invalidate()}
 closeComposerMenus();
 if(active){active.selection=[ui.draft.selectionStart,ui.draft.selectionEnd]}
 active=s;bots.select(s);bindFrame(s);if(s.needsJournal)void hydrateJournal(s);if(liveMode){s.frame.hidden=false;void loadAccess(s)}else for(const item of sessions.values())if(item.frame)item.frame.hidden=item!==s;
 ui.draft.value=s.draft;ui.draft.setSelectionRange(...s.selection);renderComposerChoices();displaySessionName();
 closePop();drawFiles();resize();
 syncTranscriptInsets(s.frame);
}
const commandNames={goal:'目标',plan:'计划',feedback:'反馈'};
const sendLabels={send:'发送消息',stop:'停止生成',queue:'排队发送',steer:'插话发送',sending:'正在发送消息',continue:'继续生成'};
function refreshActions(){
 const row=active.botRow||{},running=Boolean(row.running),online=bots.online(active);
 const hasDraft=Boolean(ui.draft.value.trim()||active.files.length||active.claim);
 const busyAction=conversationPreferences.busyAction==='steer'?'steer':'queue';
 const mode=(active.submitting||active.historyPending)?'sending':running&&!hasDraft?'stop':!hasDraft&&row.ending!=null&&!row.queued?.length?'continue':running&&hasDraft&&!active.claim?busyAction:'send';
 const stopping=active.stopPending||row.phase==='stop';
 const held=active.files.some(f=>f.state!=='ready');
 const disabled=!online||mode==='sending'||(mode==='stop'?stopping:held||(!hasDraft&&mode!=='continue'));
 ui.send.disabled=Boolean(disabled);
 ui.send.dataset.action=mode;ui.send.setAttribute('aria-busy',String(mode==='sending'));
 const label=mode==='stop'&&stopping?'正在停止':sendLabels[mode];
 ui.send.setAttribute('aria-label',label);ui.send.title=label;
 const icon=['stop','continue','sending'].includes(mode)?mode:'send';
 ui.send.querySelector('use').setAttribute('href','assets/icons.svg#dsh-'+icon);
 const also=$('#alsoStop');also.hidden=!(running&&active.submitting);also.disabled=!online||stopping;
 const chip=$('#claimChip');chip.hidden=!active.claim;
 if(active.claim){chip.textContent='/'+commandNames[active.claim];chip.title='移除'+commandNames[active.claim]+'指令'}
 $('#planMode').hidden=!row.plan;
 $('#goalMode').hidden=!row.goal;
 $('#goalMode').textContent=active.goalText?'目标 · '+active.goalText:'当前目标';
 const queued=$('#queuedPrompts'), ids=row.queued||[];
 queued.hidden=!ids.length;queued.textContent=ids.length?'已排队 '+ids.length+' 条':'';
 queued.title=ids.map(id=>active.messages.find(m=>m.id===id)?.text).filter(Boolean).join('\n');
 queued.disabled=!running||active.submitting;
 $('#sessionMode').hidden=!row.plan&&!row.goal&&!ids.length;
 $('#commandState').hidden=!active.notice;$('#commandState span').textContent=active.notice||'';
}
function resize(){
 const expanded=ui.draft.value.length>0||active.files.length>0||Boolean(active.claim);
 ui.form.classList.toggle('expanded',expanded);ui.draft.placeholder=active.claim==='goal'?(active.botRow?.goal?'当前目标进行中。可输入 edit 修改 / pause 暂停 / resume 继续 / clear 清除':'输入目标，智能体将持续执行'):active.claim==='plan'||active.botRow?.plan?'描述你的任务以生成计划':active.claim==='feedback'?'<text>':expanded?'输入消息…':'询问循迹';ui.draft.style.height='auto';
 ui.draft.style.height=Math.min(expanded?92:26,Math.max(26,ui.draft.scrollHeight))+'px';
 refreshActions();
}
ui.draft.oninput=()=>{active.draft=ui.draft.value;resize()};
ui.draft.onkeydown=e=>{
 if(e.isComposing||e.keyCode===229||e.repeat)return;
 if(e.key==='Backspace'&&active.claim&&ui.draft.selectionStart===0&&ui.draft.selectionEnd===0){
  e.preventDefault();clearClaim();return;
 }
 if(e.key==='Enter'&&!e.shiftKey&&!e.altKey&&!e.getModifierState('AltGraph')&&!(e.ctrlKey&&e.metaKey)){
  e.preventDefault();
  if(ui.send.dataset.action==='stop'){
   if((e.ctrlKey||e.metaKey)&&active.botRow?.queued?.length)void runControl('steer-queued');
   return;
  }
  if(ui.send.disabled&&liveMode&&!bots.online(active)&&ui.draft.value.trim()){notYet();return}
  if(ui.send.disabled||ui.send.dataset.action==='continue')return;
  const action=ui.send.dataset.action;
  if((action==='queue'||action==='steer')&&(e.ctrlKey||e.metaKey))void submitDraft(action==='queue'?'steer':'queue');
  else ui.form.requestSubmit();
 }
};
function svg(id){
 let v=document.createElementNS('http://www.w3.org/2000/svg','svg'),u=document.createElementNS(v.namespaceURI,'use');u.setAttribute('href','assets/icons.svg#'+id);v.setAttribute('aria-hidden','true');v.append(u);return v;
}
const renderFiles=attachmentStrip(ui.files,item=>{
 active.files=active.files.filter(f=>f!==item);
 discardAttachment(item);drawFiles();ui.draft.focus();
});
function drawFiles(){renderFiles(active.files);resize()}
function attach(list,s=active){
 stageFiles(list,s,owner=>{if(owner===active)drawFiles()});
}
// These selections belong to the preview session; live authority comes from Harness.
const standardAccessChoices = [
 {value:'read-only', label:'仅可查看', icon:'read-only'},
 {value:'workspace-write', label:'工作区内修改', icon:'workspace-write'},
 {value:'danger-full-access', label:'完全权限', icon:'danger-full-access'},
];
function accessChoices(){
 const options=conversationPreferences.permissionOptions;
 if(!options)return embedded&&parent.agentPreviewDock.hasConversationSettings?[]:standardAccessChoices;
 return options.map(({value,name})=>{
  const base=standardAccessChoices.find(item=>item.value===value);
  const standardName={'read-only':'Read Only','workspace-write':'Workspace Write','danger-full-access':'Full Access'}[value];
  const label=base && [value,standardName].includes(name) ? base.label : name;
  return {value,label,icon:base?.icon || 'workspace-write'};
 });
}
function pickerTrigger(menu) {
 if(menu.id==='modelMenu')return $('#model');
 const access=$('#access');
 return access.getClientRects().length ? access : $('#attach');
}

function renderComposerChoices() {
 const access=accessChoices().find(option=>option.value===active.access) ||
  standardAccessChoices.find(option=>option.value===active.access) ||
  {label:active.access || (embedded&&parent.agentPreviewDock.hasConversationSettings?'待同步':'工作区内修改'),icon:'workspace-write'};
 const model=modelChooser.label();
 const accessName='访问模式，当前：'+access.label;
 $('#access').toggleAttribute('data-full-access',active.access==='danger-full-access');
 $('#access .access-icon use').setAttribute('href','assets/icons.svg#'+access.icon);
 $('#access .access-label').textContent=access.label;
 $('#access').setAttribute('aria-label',accessName);
 $('#access').title=accessName;
 $('#model .model-name').textContent=model;
 $('#model .model-short').textContent=model;
 $('#model').title='模型与推理等级 · '+model;
 $('#model').setAttribute('aria-label',$('#model').title);
 for(const item of ui.form.querySelectorAll('[data-setting][role="menuitemradio"]')){
  item.setAttribute('aria-checked',String(active[item.dataset.setting]===item.dataset.value));
 }
}

function setupChoiceMenu(menu,setting,choices) {
 const search=document.createElement('input');
 search.type='search';search.className='choice-search';search.hidden=true;
 search.placeholder=setting==='model'?'搜索模型':'搜索访问模式';
 search.setAttribute('aria-label',search.placeholder);menu.append(search);
 const empty=document.createElement('p');empty.textContent='没有匹配项';empty.hidden=true;
 function filter(){
  const query=search.value.trim().toLocaleLowerCase();
  const items=Array.from(menu.querySelectorAll('[role=menuitemradio]'));
  for(const item of items)item.hidden=!item.textContent.toLocaleLowerCase().includes(query);
  empty.hidden=items.some(item=>!item.hidden);
 }
 search.addEventListener('input',filter);
 function setOptions(choices){
 for(const button of menu.querySelectorAll('[role=menuitemradio]'))button.remove();
 for(const option of choices){
  const item=document.createElement('button');
  item.type='button';
  item.setAttribute('role','menuitemradio');
  item.tabIndex=-1;
  item.dataset.setting=setting;
  item.dataset.value=option.value;
  if(option.icon)item.append(svg(option.icon));
  item.append(option.label);
  item.onclick=()=>{
   if(liveMode&&setting==='access'){void changeAccess(active,option.value);menu.hidePopover();pickerTrigger(menu).focus();return}
   active[setting]=option.value;
   renderComposerChoices();
   menu.hidePopover();
   pickerTrigger(menu).focus();
  };
  menu.append(item);
 }
 menu.append(empty);filter();
 }
 setOptions(choices);
 menu.addEventListener('toggle',event=>{
  if(event.newState==='open'){
   (search.hidden?menu.querySelector('[aria-checked=true]'):search)?.focus();
  }else{search.hidden=true;search.value='';filter()}
 });
 menu.addEventListener('keydown',event=>{
  if(event.isComposing)return;
  if(event.target===search&&event.key==='Enter'){event.preventDefault();menu.querySelector('button:not([hidden])')?.click();return}
  if(event.target===search&&['Home','End'].includes(event.key))return;
  if(event.key==='Tab'){menu.hidePopover();pickerTrigger(menu).focus();return}
  if(!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;
  event.preventDefault();
  const items=Array.from(menu.querySelectorAll('button')).filter(item=>item.getClientRects().length);
  if(!items.length)return;
  const index=items.indexOf(document.activeElement);
  if(event.key==='Home')items[0].focus();
  else if(event.key==='End')items.at(-1).focus();
  else if(index<0)(event.key==='ArrowDown'?items[0]:items.at(-1)).focus();
  else items[(index+(event.key==='ArrowDown'?1:-1)+items.length)%items.length].focus();
 });
 return setOptions;
}
const setAccessOptions=setupChoiceMenu($('#accessMenu'),'access',accessChoices());
// Live model choices read and write the Session's Harness model directory.
const liveModels = liveMode ? {
 storesHistory:true,
 confirmChat:(...args)=>parent.agentPreviewDock.confirmChat(...args),
 chatNotice:(...args)=>parent.agentPreviewDock.chatNotice(...args),
 async changeHistory(sender,id,action){
  const s=[...sessions.values()].find(item=>item.id===id);
  const directory=action.op==='selectModel'
   ? await bots.selectModel(s,{provider:action.provider,model:action.model,...(action.effort?{reasoningEffort:action.effort}:{})})
   : await bots.models(s);
  const selected=directory.pending||directory.current;
  return {groups:directory.groups,selected:selected&&{provider:selected.provider,model:selected.model,reasoningEffort:selected.reasoningEffort},team:null,used:false};
 },
} : null;
const modelChooser=installModelChooser($('#modelMenu'),()=>active,liveModels||(embedded?parent.agentPreviewDock:null),renderComposerChoices);
async function loadAccess(s){
 if(s.harnessId&&!s.composer)void liveModels.changeHistory(window,s.id,{op:'composer'}).then(next=>{s.composer=next;if(s===active)renderComposerChoices()},()=>{});
 try{
  const {options,current}=await bots.permissions(s);
  conversationPreferences={...conversationPreferences,permissionOptions:options.map(o=>({value:o.value,name:o.name}))};
  setAccessOptions(accessChoices());
  if(current)s.access=current;else s.access??=options[0]?.value??null;
  if(s===active)renderComposerChoices();
 }catch{}
}
async function changeAccess(s,value){
 try{await bots.setPermission(s,value);s.access=value;if(s===active)renderComposerChoices()}
 catch{report(s,'访问模式未切换，请重试')}
}

function pickFile() {
 pickingFor=active;
 ui.picker.click();
}
function clearClaim(){
 active.claim=null;resize();ui.draft.focus();
}
function report(session,message){
 session.notice=message;
 if(active===session){ui.status.textContent=message;resize()}
}
function setClaim(name){
 if(name==='feedback'&&active.files.length){report(active,'请先移除附件再提交反馈');return}
 active.claim=name;active.notice='';resize();ui.draft.focus();
}
function openChoice(name){
 const menu=$(name==='permission'?'#accessMenu':'#modelMenu');
 const search=menu.querySelector('input');if(search)search.hidden=false;menu.showPopover({source:pickerTrigger(menu)});
}
async function runControl(action) {
 const s=active;
 if(liveMode&&action==='steer-queued')return;
 if(!await bots.perform(s,action))report(s,'当前会话状态已变化，请重试');
}
async function directCommand(name) {
 const s=active;
 if(s.files.length){report(s,'请先移除附件再执行此指令');return}
 const popup=$('#exportDialog');
 if(name==='export'){
  popup.querySelector('strong').textContent='正在导出 Session';
  popup.querySelector('p').textContent='正在准备会话 ZIP 文件';popup.showModal();
 }
 const result=await bots.perform(s,name);
 if(name==='export'){
  if(result?.zip){
   const link=document.createElement('a'),url=URL.createObjectURL(result.zip);link.href=url;link.download='循迹会话-'+s.id+'.zip';link.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
  }
  popup.querySelector('strong').textContent=result?.zip?'Session 导出已开始下载':'Session 导出失败';
  popup.querySelector('p').textContent=result?.zip?'浏览器正在下载会话 ZIP 文件。':'本地 SDK 暂未提供日志。';
 }else report(s,result?'已处理本次上下文压缩请求':'当前会话无法压缩，请稍后重试');
}
function chooseCommand(name){
 if(name==='file'){pickFile();return}
 if(name==='permission'||name==='model'){
  if(active.files.length){report(active,'请先移除附件再从指令菜单切换');return}
  openChoice(name);return;
 }
 if(Object.hasOwn(commandNames,name)){setClaim(name);return}
 void directCommand(name);
}
const closeCommandMenu=HarnessCommandMenu.mountCommandMenu($('#commandOverlay'),$('#attach'),ui.draft,chooseCommand);
$('#claimChip').onclick=clearClaim;
$('#goalMode').onclick=()=>setClaim('goal');
$('#planMode').onclick=()=>setClaim('plan');
$('#queuedPrompts').onclick=()=>void runControl('steer-queued');
$('#commandState button').onclick=()=>report(active,'');
$('#exportDialog button').onclick=()=>$('#exportDialog').close();
$('#alsoStop').onclick=()=>void runControl('stop');
let escapeArm=null;
function stopShortcut(e) {
 if(e.repeat||e.isComposing||e.keyCode===229)return;
 if(e.key!=='Escape'||e.defaultPrevented||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey||
    e.composedPath().some(node=>node.matches?.('dialog,[popover],#commandOverlay,.popover'))){escapeArm=null;return}
 const s=active,row=s.botRow;
 if(!row?.running||row.phase==='stop'||s.stopPending||document.querySelector(':popover-open,dialog[open],.popover:not([hidden]),#commandOverlay [role=listbox]')){escapeArm=null;return}
 const now=performance.now(),owner=e.target.ownerDocument;
 if(escapeArm?.session===s&&escapeArm.turn===row.turn&&escapeArm.owner===owner&&escapeArm.target===e.target&&now-escapeArm.time<=500){
  escapeArm=null;e.preventDefault();void runControl('stop');
 }else escapeArm={session:s,turn:row.turn,owner,target:e.target,time:now};
}
document.addEventListener('keydown',stopShortcut,true);
for(const trigger of [$('#model'),$('#access')])trigger.addEventListener('click',closeCommandMenu);
ui.picker.onchange=()=>{attach(ui.picker.files,pickingFor||active);ui.picker.value='';pickingFor=null;ui.draft.focus()};
ui.form.ondragover=e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault();ui.form.classList.add('drag')}};
ui.form.ondragleave=()=>ui.form.classList.remove('drag');
ui.form.ondrop=e=>{e.preventDefault();ui.form.classList.remove('drag');attach(e.dataTransfer.files);ui.draft.focus()};
ui.draft.onpaste=e=>{if(e.clipboardData.files.length){e.preventDefault();attach(e.clipboardData.files)}};
// Written while the Agent was still starting: kept, said so, and moved into the conversation's input once it is there.
const WAITING_DRAFT='Agent 正在启动，就绪后这段话会放进输入框',KEPT_DRAFT='Agent 暂不可用，这段话已保留';
// Said when sending is not possible yet: waiting for the conversation, or kept because it did not start.
const notYet=()=>report(active,bots.failed?.()?KEPT_DRAFT:WAITING_DRAFT);
async function carryDraft(){
 const s=active;if(!s||!liveMode||!s.draft.trim())return;
 await bots.prefill(s,()=>s===active?ui.draft.value:s.draft,()=>{
  s.draft='';s.selection=[0,0];if(s===active)ui.draft.value='';
  if(s.notice===WAITING_DRAFT)report(s,'');
  if(s===active){resize();refreshActions()}
 }).catch(()=>false);
}
ui.form.onsubmit=e=>{
 e.preventDefault();
 if(ui.send.disabled){if(liveMode&&!bots.online(active)&&ui.draft.value.trim())notYet();return}
 const mode=ui.send.dataset.action;
 if(mode==='stop'||mode==='continue'){void runControl(mode);return}
 void submitDraft(mode);
};
async function submitDraft(mode){
 const s=active, draft=s.draft, files=[...s.files];
 if(s.changing||(s.needsJournal&&!await hydrateJournal(s)))return;
 const claim=s.claim;
 if(claim==='feedback'&&(!draft.trim()||files.length)){report(s,'请填写反馈内容并移除附件');return}
 let intent='';
 if(claim==='goal'){
  const arg=draft.trim();intent=!arg?'show':/^(pause|resume|clear)$/.test(arg)?arg:/^edit\s+/.test(arg)?'edit':'start';
 }else if(claim==='plan')intent=draft.trim()==='off'?'off':draft.trim()?'start':'show';
 const action=claim||(mode==='queue'||mode==='steer'?mode:'run');
 if(liveMode&&files.length){report(s,'附件上传尚未接通，请先移除附件');return}
 const keepHistory=embedded&&parent.agentPreviewDock.storesHistory;
 if(keepHistory){
  if(s.historyPending)return;
  s.historyPending=true;refreshActions();
 }
 try{
 const result=await bots.perform(s,action,intent,{text:draft.trim(),claim});
 if(!result?.ok&&liveMode){report(s,s.liveError||'本次操作未受理，草稿已保留');return}
 if(!result){report(s,'本次操作未受理，草稿已保留');return}
 if(claim==='goal'&&['start','edit'].includes(intent))s.goalText=draft.trim().replace(/^edit\s+/,'');
 if(claim==='goal'&&intent==='clear')s.goalText='';
 if(s.claim===claim)s.claim=null;
 const text=claim?('/'+commandNames[claim]+' '+draft.trim()).trimEnd():draft.trim();
 s.notice=claim==='feedback'?'已在本机合成会话记录反馈':'';
 if(navigation)s.touched=Date.now();
 const retry=s.historyRetry;
 const message={id:result.messageId||(retry?.text===text?retry.id:crypto.randomUUID()),text,files:files.map(f=>({name:f.file.name,size:f.file.size,kind:f.kind}))};
 let historyFailed=false;
 if(keepHistory&&text){
  try{await parent.agentPreviewDock.recordMessage(window,{id:s.id,name:s.name==='新会话'?text.slice(0,40):s.name},message);s.hasJournal=true;s.historyRetry=null}
  catch{
   if(!parent.agentPreviewDock.botPort){s.historyRetry={id:message.id,text};report(s,'消息未能保存，草稿已保留。');return}
   historyFailed=true;
  }
 }
 s.messages.push(message);
 syncMessages(s);
 for(const f of files)if(s.files.includes(f))discardAttachment(f);
 s.files=s.files.filter(f=>!files.includes(f));
 if(s.seed==='new'&&!s.manuallyNamed&&s.messages.length===1){
  s.name=text.slice(0,12)||files[0]?.file.name||s.name;s.short=s.name.slice(0,4);s.frame.title=s.name;
  if(!$('#historyPop').hidden)results();
 }
 if(s.draft===draft){s.draft='';s.selection=[0,0]}
 if(s===active){
  displaySessionName();ui.draft.value=s.draft;drawFiles();ui.draft.focus();
  ui.status.textContent=historyFailed?'消息已受理，历史记录未确认。':liveMode?'已发送':'已在本地预览中显示消息';
 }
 }finally{if(keepHistory){s.historyPending=false;if(s===active)refreshActions()}}
};
function closeComposerMenus(){
 closeCommandMenu();
 for(const menu of ui.form.querySelectorAll('.composer-menu:popover-open'))menu.hidePopover();
}
function closePop(){
 $('#historyPop').hidden=true;
 if(!navigation)$('#history').setAttribute('aria-expanded','false');
}
function toggleHistory(){
 const open=$('#historyPop').hidden;
 closePop();
 if(open){
  $('#historyPop').hidden=false;$('#history').setAttribute('aria-expanded','true');
  $('#search').value='';results();$('#search').focus();
 }
}
function results(){
 const r=$('#results');r.replaceChildren();const term=$('#search').value.trim().toLowerCase();
 for(const s of sessions.values()){
  if(!(s.name+' '+s.draft+' '+s.messages.map(m=>m.text).join(' ')).toLowerCase().includes(term))continue;
  const b=document.createElement('button');b.textContent=s.name;if(s===active)b.setAttribute('aria-current','true');b.onclick=()=>{activate(s);ui.draft.focus()};r.append(b)
 }if(!r.children.length)r.textContent='没有匹配的会话'
}
function newSession(){activate(createSession('新会话','新会话'));ui.draft.focus()}
$('#newInHistory').onclick=newSession;$('#history').onclick=toggleHistory;$('#search').oninput=results;
document.addEventListener('pointerdown',e=>{if(!e.target.closest('.popover,#history'))closePop()});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('#historyPop').hidden){closePop();$('#history').focus()}});
const scopePicker=mountScopePicker($('.scope'),embedded?parent.agentPreviewDock:null);
// The context ring from upstream's hidden usage row: the arc is context used, the number inside is the Session's turn count.
{
  const button=$('#scopeUsage'),detail=$('#usageDetail'),fill=button.querySelector('.usage-fill'),count=button.querySelector('text'),pct=button.querySelector('.usage-pct');
  window.FundsAgentUsage=usage=>{
    const shown=Boolean(usage&&(Number.isFinite(usage.percent)||Number.isFinite(usage.turns)));
    button.hidden=!shown;
    if(!shown){if(detail.matches(':popover-open'))detail.hidePopover();return;}
    const percent=Number.isFinite(usage.percent)?Math.max(0,Math.min(100,usage.percent)):0,turns=Number.isFinite(usage.turns)?usage.turns:0;
    fill.setAttribute('stroke-dasharray',percent+' 100');
    count.textContent=turns>99?'99+':String(turns);
    button.dataset.digits=String(count.textContent.length);
    pct.textContent=Number.isFinite(usage.percent)?Math.round(usage.percent)+'%':'';
    button.dataset.level=percent>=90?'full':percent>=75?'high':'';
    const label=[usage.context,...usage.stats].filter(Boolean);
    button.setAttribute('aria-label',(turns?'第 '+turns+' 轮，':'')+(usage.context||'会话用量'));
    button.title=label.join('\n');
    detail.replaceChildren(...label.map(text=>{const row=document.createElement('p');row.textContent=text;return row;}));
  };
}

// The case, canvas and usage popovers close on a click anywhere else, including inside the conversation
// frame or the rest of the app (both take focus from this document, which the platform's light dismiss misses).
window.addEventListener('blur',()=>{for(const id of ['scopePicker','usageDetail']){const pop=document.getElementById(id);if(pop?.matches(':popover-open'))pop.hidePopover();}});

if (embedded) {
  window.agentPreviewPanel = {
    preferences(next) {
      const catalogChanged=JSON.stringify(next.permissionOptions)!==JSON.stringify(conversationPreferences.permissionOptions);
      conversationPreferences=next;
      if(catalogChanged)setAccessOptions(accessChoices());
      for(const s of sessions.values()){
        if(s.access===null && next.defaultPermission)s.access=next.defaultPermission;
        applyConversationPreferences(s);
      }
      if(active)renderComposerChoices();
      if(active)resize();
    },
    bind(scope, cases, canvases) {
      scopePicker.bind(scope,cases,canvases);
    },
    setPresented(next) { if(!next){scopePicker.close();navigation?.dismiss()}presented=next; updateBotVisibility(); },
    focus() { ui.draft.focus(); },
  };

}

$('#fold').onclick = () => {
 closeComposerMenus();
  if (embedded) return parent.agentPreviewDock.fold(window);
  ui.work.classList.add('collapsed');
  $('#reopen').hidden=false;
  $('#reopen').focus();
};
$('#reopen').onclick=()=>{ui.work.classList.remove('collapsed');$('#reopen').hidden=true;$('#fold').focus()};
window.addEventListener('resize',()=>{closeComposerMenus();resize()});
activate(firstSession);

if (embedded) {
 const {mountNavigation} = await import('./navigation/navigation.js?v=workbench-navigation-3');
 const reviewSession=new URLSearchParams(location.search).get('navOpen')==='1';
 navigation = mountNavigation({
   work:ui.work, panel:ui.panel, sessions, createSession, activate, current:()=>active,
   demo:reviewSession && mode==='review', startOpen:reviewSession && presented,
   hasSdk:liveMode||Boolean(parent.agentPreviewDock.botPort), bots, live:liveMode?bots:null,
 });
 window.agentPreviewPanel.navigation=navigation;
 parent.agentPreviewDock.navigationReady(window);
 parent.FundsConversationShortcuts?.attachWindow(window);
}
