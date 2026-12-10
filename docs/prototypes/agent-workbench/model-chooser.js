// Session selections come from the same DSH projections as the native composer.
export function installModelChooser(menu,current,dock,onChange){
  let page='root',epoch=0,busy=false;
  const store=()=>current().composer;
  const selectedModel=s=>s?.groups.find(g=>g.id===s.selected?.provider)?.models.find(m=>m.id===s.selected?.model);
  const el=(tag,text)=>{const node=document.createElement(tag);if(text)node.textContent=text;return node};
  function row(label,value,fn,role='menuitem',checked){
    const b=el('button');b.type='button';b.setAttribute('role',role);
    b.append(el('span',label));if(value)b.append(el('small',value));b.disabled=!fn||busy;
    if(checked!==undefined)b.setAttribute('aria-checked',String(checked));
    b.onclick=fn;menu.append(b);return b;
  }
  function focus(){(menu.querySelector('button[aria-checked=true]:enabled')||menu.querySelector('button:enabled')||menu).focus({preventScroll:true})}
  function draw(){
    menu.replaceChildren();const s=store(),m=selectedModel(s),efforts=m?.reasoning?.efforts||[];
    if(!s){const note=el('p',busy?'正在读取模型…':'没有可用模型');menu.append(note);return}
    const sub=next=>{page=next;draw();focus()};
    if(page==='root'){
      row('模型',(m?.name||'选择模型')+'　›',()=>sub('models'));
      if(efforts.length)row('推理等级',(efforts.find(e=>e.id===s.selected.reasoningEffort)?.name||m.reasoning.defaultEffort||'默认')+'　›',()=>sub('efforts'));
      if(s.team!==null){
        const team=row('启用智能体团队协作','',()=>toggleTeam(s),'switch',s.team);
        team.title='允许当前会话调用智能体团队协作';
        const toggle=el('i');toggle.className='team-switch';toggle.setAttribute('aria-hidden','true');team.append(toggle);
      }
    }else{
      row(page==='models'?'‹　模型':'‹　推理等级','',()=>sub('root'));
      if(page==='models'){
        for(const g of s.groups){
          const heading=el('p',g.name||g.id);menu.append(heading);
          for(const model of g.models)row(model.name||model.id,'',()=>write({op:'selectModel',provider:g.id,model:model.id}),'menuitemradio',g.id===s.selected?.provider&&model.id===s.selected?.model);
        }
        if(!s.groups.some(g=>g.models.length))menu.append(el('p','没有可用模型'));
      }else for(const effort of efforts)row(effort.name||effort.id,'',()=>write({op:'selectModel',provider:s.selected.provider,model:m.id,effort:effort.id}),'menuitemradio',s.selected.reasoningEffort===effort.id);
    }
  }
  async function toggleTeam(s){
    let confirmed=false;const session=current();
    if(s.team&&s.used){
      confirmed=await dock.confirmChat(window,{title:'关闭智能体团队协作？',message:'后续回复将由当前智能体独立完成。',accept:'关闭'});
      if(!confirmed||current()!==session)return;
    }
    await write({op:'setTeam',enabled:!s.team,confirmed});
  }
  async function write(action){
    if(busy||!dock?.storesHistory)return;
    const session=current(),ticket=++epoch;busy=true;draw();
    try{
      const next=await dock.changeHistory(window,session.id,action);
      if(ticket!==epoch||current()!==session)return;
      session.composer=next;page='root';onChange();
    }catch{if(ticket===epoch&&current()===session)dock.chatNotice(window,'模型设置未更新，请重试','error')}
    finally{if(ticket===epoch){busy=false;draw();if(menu.matches(':popover-open'))focus()}}
  }
  menu.tabIndex=-1;
  menu.addEventListener('toggle',async event=>{
    if(event.newState!=='open')return;
    page='root';
    if(dock?.storesHistory)await write({op:'composer'});else{draw();focus()}
  });
  menu.onkeydown=e=>{
    if(e.isComposing)return;
    if((e.key==='Escape'||e.key==='ArrowLeft')&&page!=='root'){e.preventDefault();e.stopPropagation();page='root';draw();focus();return}
    const items=[...menu.querySelectorAll('button:enabled')],at=items.indexOf(document.activeElement);
    if(!items.length||!['ArrowDown','ArrowUp','Home','End'].includes(e.key))return;
    e.preventDefault();items[e.key==='Home'?0:e.key==='End'?items.length-1:(at+(e.key==='ArrowUp'?-1:1)+items.length)%items.length].focus();
  };
  return {
    label(){
      const s=store(),m=selectedModel(s),effort=m?.reasoning?.efforts?.find(e=>e.id===s.selected.reasoningEffort);
      return m?[m.name||m.id,effort?.name].filter(Boolean).join(' '):'模型';
    },
    invalidate(){epoch++;busy=false;page='root'}
  };
}
