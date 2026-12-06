import {content,el,icon,art,button,label,choice,input,formDialog,tabs,notice} from './feature-ui.js?v=plugin-art-2';
import {readTasks,saveTask,onTasksChanged} from './schedule-store.js';
import {connectScheduleHost} from './schedule-host.js';

const DAY=86400000;
const weekdays=['周一','周二','周三','周四','周五','周六','周日'];
const zone='Asia/Shanghai';
const dateFormat=new Intl.DateTimeFormat('sv-SE',{timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit'});
const timeFormat=new Intl.DateTimeFormat('zh-CN',{timeZone:zone,hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
const dayKey=stamp=>new Date(stamp).toISOString().slice(0,10);
const monday=stamp=>stamp-((new Date(stamp).getUTCDay()+6)%7)*DAY;
const shortDate=stamp=>{const d=new Date(stamp);return (d.getUTCMonth()+1)+'月'+d.getUTCDate()+'日'};
const rhythm=t=>t.weekday===-1?'每日':'每'+weekdays[t.weekday];
const statuses={active:'已开启',paused:'已暂停',ended:'已结束'};
const kinds={after:'延时',at:'指定时间',every:'固定间隔',daily:'每日',weekly:'每周',cron:'Cron',rrule:'重复规则'};

export function scheduleView(){
  const host=window.parent!==window?window.parent.agentPreviewDock:null;
  const native=Boolean(host?.hasNativeManagement);
  const state={selected:Date.parse(dateFormat.format(new Date())+'T00:00:00Z'),tab:'week'};
  let connection,unsubscribe,update;
  function leave(){
    connection?.dispose();connection=null;unsubscribe?.();unsubscribe=null;update=null;
    if(native&&state.tab==='history')state.tab='week';
  }
  function error(err){
    const msg=err.name==='QuotaExceededError'?'存储空间不足，未保存':err.name==='SecurityError'?'无法访问本地预览存储':err.message;
    notice(msg||'任务未保存');
  }
  function commit(next,previous){
    try{saveTask(next,previous);update();return true}catch(err){error(err);return false}
  }
  function edit(task){
    const name=input(task?.name||''),time=input(task?.time||'09:00','time');
    name.required=true;name.maxLength=100;time.required=true;
    const freq=choice(['每日',...weekdays.map(v=>'每'+v)],task?rhythm(task):'每日');
    const m=formDialog(task?'编辑任务':'新建任务','保存到预览',()=>{
      if(!name.value.trim()){name.focus();return false}
      return commit({id:task?.id||crypto.randomUUID(),name:name.value.trim(),time:time.value,
        weekday:freq.selectedIndex-1,enabled:task?.enabled??true},task);
    });
    m.fields.append(label('任务名称',name),label('重复',freq),label('时间（上海）',time));m.open();
  }
  function manage(){connection.post('manage')}
  function details(task){
    const m=formDialog(task.name);
    if(native){
      m.fields.append(el('p','task-rule',kinds[task.kind]||task.kind),el('p','muted',statuses[task.status]||task.status));
      if(task.status==='active'&&task.scheduledAt)m.fields.append(el('p','task-rule','下次：'+task.date+' '+task.time+' · 上海时间'));
      m.fields.append(button('任务管理',()=>{document.querySelector('#editor').close();manage()},'quiet'));
    }else{
      m.fields.append(el('p','task-rule',rhythm(task)+' '+task.time+' · 上海时间'),el('p','muted',task.enabled?'已开启':'已暂停'));
      const actions=el('div','detail-actions');
      actions.append(button('编辑',()=>edit(task),'quiet','edit'),button(task.enabled?'暂停':'恢复',()=>{
        const next={...task,enabled:!task.enabled};
        if(commit(next,task))details(next);
      },'quiet',task.enabled?'pause':'play'));
      m.fields.append(actions);
    }
    m.open();
  }
  function draw(redraw){
    update=redraw;
    if(native&&!connection)connection=connectScheduleHost(host,redraw,()=>host.closeDesignPage(window));
    if(!native&&!unsubscribe)unsubscribe=onTasksChanged(redraw);
    const pageActions=document.querySelector('#pageActions');
    if(connection?.state.manager){pageActions.replaceChildren();return}
    if(!pageActions.firstElementChild)pageActions.append(native?button('任务管理',manage,'primary'):button('新建',()=>edit(),'primary','plus'));
    const remote=connection?.state;
    if(remote?.error)content.append(el('p','empty',remote.error),button('重试',()=>connection.post('read'),'quiet','refresh'));
    if(native&&!remote.tasks){pageActions.firstElementChild.disabled=true;return}
    pageActions.firstElementChild.disabled=false;
    let tasks;
    try{
      tasks=native?remote.tasks.map(t=>{
        const stamp=Date.parse(t.scheduledAt);
        return {...t,date:Number.isFinite(stamp)?dateFormat.format(stamp):'',time:Number.isFinite(stamp)?timeFormat.format(stamp):'—'};
      }):readTasks();
    }catch(err){content.append(el('p','empty','无法读取自动化任务'),button('重试',redraw,'quiet','refresh'));return}
    const today=Date.parse(dateFormat.format(new Date())+'T00:00:00Z');
    const due=(t,stamp)=>native?t.status==='active'&&t.date===dayKey(stamp):t.enabled&&(t.weekday===-1||t.weekday===(new Date(stamp).getUTCDay()+6)%7);
    const bucketFor=day=>tasks.filter(t=>due(t,day)).sort((a,b)=>a.time.localeCompare(b.time));
    content.append(tabs([['week','周计划'],['list','任务列表'],['history','运行记录']],state.tab,v=>{
      state.tab=v;if(v==='history'&&connection)connection.post('history');redraw();
    }));
    function scheduleRow(t,withRule=false){
      const b=button(t.name,()=>details(t),'schedule-row');
      const timing=el('span','schedule-time');timing.append(art('clock'),el('time','',t.time));
      const rule=native?(t.status==='active'?(kinds[t.kind]||t.kind):statuses[t.status]):t.enabled?rhythm(t):'已暂停';
      b.prepend(timing);b.append(withRule?el('small','muted',rule):icon('next'));return b;
    }
    if(state.tab==='week'){
      const start=monday(state.selected),end=start+6*DAY;
      const top=el('div','week-title'),period=el('div');period.append(art('calendar'),el('strong','',shortDate(start)+' — '+shortDate(end)));
      const step=delta=>{state.selected+=delta*7*DAY;redraw()};
      const nav=el('div','actions');nav.append(button('上一周',()=>step(-1),'icon-btn','back',true),button('今天',()=>{state.selected=today;redraw()},'quiet'),button('下一周',()=>step(1),'icon-btn','next',true));top.append(period,nav);content.append(top);
      const grid=el('div','week-grid');
      for(let i=0;i<7;i++){
        const day=start+i*DAY,items=bucketFor(day);
        const cell=el('div','day');cell.dataset.selected=String(day===state.selected);
        const pick=button(weekdays[i],()=>{state.selected=day;redraw();content.querySelector('.day[data-selected=true] .date-btn')?.focus()},'date-btn');
        pick.setAttribute('aria-label',shortDate(day)+' '+weekdays[i]+'，'+items.length+'项任务');pick.setAttribute('aria-pressed',String(day===state.selected));
        if(day===today)pick.setAttribute('aria-current','date');
        pick.append(el('b','',String(new Date(day).getUTCDate())));
        const dots=el('span','event-dots');dots.ariaHidden='true';items.slice(0,3).forEach(()=>dots.append(el('i')));pick.append(dots);
        cell.append(pick);
        const events=el('div','day-events');for(const t of items){const b=button(t.name,()=>details(t),'calendar-event');b.prepend(el('time','',t.time));b.title=t.name+' '+t.time;events.append(b)}cell.append(events);grid.append(cell);
      }content.append(grid);
      const heading=el('div','subhead');heading.append(el('h2','',shortDate(state.selected)),el('span','muted','上海时间'));content.append(heading);
      const bucket=bucketFor(state.selected);for(const t of bucket)content.append(scheduleRow(t));
      if(!bucket.length)content.append(el('p','empty','当天没有安排'));
    }else if(state.tab==='list'){
      for(const t of tasks)content.append(scheduleRow(t,true));
      if(!tasks.length)content.append(el('p','empty','暂无任务'));
    }else{
      if(native&&remote.history===null){content.append(el('p','empty','正在读取投递记录…'));return}
      const history=[...(remote?.history||[])].sort((a,b)=>Date.parse(b.deliveredAt)-Date.parse(a.deliveredAt));
      for(const item of history){
        const stamp=Date.parse(item.deliveredAt),r=el('div','run-row');r.append(art('clock'),el('span','',item.name),el('small','muted',dateFormat.format(stamp)+' '+timeFormat.format(stamp)),el('span','run-state','已交付'));content.append(r);
      }
      if(remote?.historyError){content.append(el('p','empty','部分投递记录未能读取'),button('重试',()=>connection.post('more'),'quiet'));return}
      if(remote?.more)content.append(button('较早的投递记录',()=>connection.post('more'),'quiet'));
      if(remote?.partial)content.append(el('p','muted','更早的部分记录不可用'));
      if(!history.length)content.append(el('p','empty','暂无投递记录'));
    }
  }
  return {draw,leave,back:()=>connection?.closeManager()||false};
}
