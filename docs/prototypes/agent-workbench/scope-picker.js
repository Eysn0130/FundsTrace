// Both selectors stay bound to the host's current options, including unsaved-switch guards.
export function mountScopePicker(strip,host){
 const dialog=strip.querySelector('#scopePicker'),search=dialog.querySelector('input'),rows=dialog.querySelector('.scope-options'),create=dialog.querySelector('.scope-create');
 const buttons=Array.from(strip.querySelectorAll('[data-scope]'));
 const labels={case:'案件',canvas:'画布'};
 const options={case:[],canvas:[]},chosen={case:null,canvas:null};
 let field='case',trigger;
 function filter(){
  rows.replaceChildren();
  const query=search.value.trim().toLocaleLowerCase();
  for(const [id,name] of options[field]){
   if(!name.toLocaleLowerCase().includes(query))continue;
   const row=document.createElement('button');row.type='button';row.className='scope-option';row.title=name;
   row.dataset.id=id;
   const icon=document.createElement('span');icon.className='scope-icon '+field;icon.ariaHidden='true';
   const text=document.createElement('span');text.className='scope-name';text.textContent=name;
   row.append(icon,text);
   if(id===chosen[field]){row.setAttribute('aria-current','true');const tick=document.createElement('span');tick.className='scope-tick';tick.ariaHidden='true';row.append(tick)}
   row.onclick=()=>{close();host?.choose(window,field,id)};rows.append(row);
  }
  if(!rows.childElementCount){const empty=document.createElement('p');empty.textContent='没有匹配的'+labels[field];rows.append(empty)}
 }
 function close(){if(dialog.matches(':popover-open'))dialog.hidePopover()}
 for(const button of buttons){
  button.onclick=()=>{
   const same=trigger===button&&dialog.matches(':popover-open');close();if(same)return;
   trigger=button;field=button.dataset.scope;
   dialog.style.setProperty('position-anchor','--pick-'+field);
   dialog.setAttribute('aria-label','选择'+labels[field]);search.value='';search.placeholder='搜索'+labels[field];search.setAttribute('aria-label',search.placeholder);
   create.querySelector('.scope-name').textContent='新建'+labels[field];create.disabled=!host;
   filter();dialog.showPopover({source:button});button.setAttribute('aria-expanded','true');search.focus({preventScroll:true});
  };
 }
 dialog.addEventListener('toggle',()=>{
  for(const b of buttons)b.setAttribute('aria-expanded',String(dialog.matches(':popover-open')&&b===trigger));
 });
 search.oninput=filter;
 create.onclick=()=>{close();host?.create(window,field)};
 dialog.onkeydown=e=>{
  if(e.isComposing)return;
  const items=[search,...dialog.querySelectorAll('button:enabled')];
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){
   e.preventDefault();items[(items.indexOf(document.activeElement)+(e.key==='ArrowDown'?1:-1)+items.length)%items.length].focus();
  }else if(e.key==='Enter'&&e.target===search&&search.value.trim()){
   e.preventDefault();rows.querySelector('button')?.click();
  }else if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close();trigger.focus()}
 };
 return {close, bind(scope,cases,canvases){
  options.case=cases;options.canvas=canvases;chosen.case=scope.caseId;chosen.canvas=scope.canvasId;
  for(const b of buttons)b.title=options[b.dataset.scope].find(([id])=>id===chosen[b.dataset.scope])?.[1]||labels[b.dataset.scope];
  if(dialog.matches(':popover-open'))filter();
 }};
}
