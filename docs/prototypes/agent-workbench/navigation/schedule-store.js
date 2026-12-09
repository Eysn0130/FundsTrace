const prefix='fundstrace.preview.schedule.v1/';
const samples=[
  {id:'fixture-refunds',name:'退款登记复核',time:'09:00',weekday:0,enabled:true},
  {id:'fixture-reminder',name:'材料到期提醒',time:'17:00',weekday:-1,enabled:true},
  {id:'fixture-accounts',name:'本周账户变动',time:'16:30',weekday:4,enabled:true},
  {id:'fixture-vouchers',name:'未核对凭证汇总',time:'10:00',weekday:-1,enabled:false},
];
function valid(task,id){
  return task?.id===id && typeof task.name==='string' && task.name.trim() && task.name.length<=100 &&
    /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(task.time) && Number.isInteger(task.weekday) &&
    task.weekday>=-1 && task.weekday<=6 && typeof task.enabled==='boolean';
}
function stored(id){
  const json=localStorage.getItem(prefix+id);
  if(json===null)return samples.find(task=>task.id===id);
  const task=JSON.parse(json);
  if(!valid(task,id))throw Error('自动化任务无法读取');
  return task;
}
export function readTasks(){
  const ids=new Set(samples.map(task=>task.id));
  for(let i=0;i<localStorage.length;i++){
    const key=localStorage.key(i);
    if(key?.startsWith(prefix))ids.add(key.slice(prefix.length));
  }
  return Array.from(ids,stored).filter(Boolean);
}
export function saveTask(next,previous){
  if(!valid(next,next.id))throw Error('请检查任务名称、时间和重复规则');
  const before=stored(next.id);
  if(JSON.stringify(before)!==JSON.stringify(previous))throw Error('任务已更改，请重新打开');
  localStorage.setItem(prefix+next.id,JSON.stringify(next));
}
export function onTasksChanged(callback){
  const changed=event=>{
    if(event.storageArea===localStorage && (event.key===null||event.key.startsWith(prefix)))callback();
  };
  window.addEventListener('storage',changed);
  return ()=>window.removeEventListener('storage',changed);
}
