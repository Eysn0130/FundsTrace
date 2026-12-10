export const content=document.querySelector('#content');
export const dialog=document.querySelector('#editor');
export function el(tag,cls,text){
  const n=document.createElement(tag);
  if(cls)n.className=cls;
  if(text!==undefined)n.textContent=text;
  return n;
}
export function icon(id){
  const ns='http://www.w3.org/2000/svg';
  const svg=document.createElementNS(ns,'svg'),use=document.createElementNS(ns,'use');
  svg.setAttribute('aria-hidden','true');svg.setAttribute('class','line-icon');
  use.setAttribute('href','art/icons.svg?v=refresh-2#i-'+id);svg.append(use);return svg;
}
export function art(id){
  const img=el('img','feature-art');img.src='art/model-icons/'+id+'.svg?v=original-b';img.alt='';img.width=30;img.height=30;
  return img;
}
export function button(label,onclick,cls='',glyph='',iconOnly=false){
  const b=el('button',cls);b.type='button';b.onclick=onclick;
  if(glyph)b.append(icon(glyph));
  if(iconOnly){b.setAttribute('aria-label',label);b.title=label}
  else b.append(el('span','button-label',label));
  return b;
}
export function toggle(name,on,change){
  const b=button(name,()=>change(!on),'switch','',true);
  b.setAttribute('role','switch');b.setAttribute('aria-checked',String(on));return b;
}
export function label(name,input){
  const l=el('label','field');l.append(el('span','',name),input);return l;
}
export function choice(values,value){
  const select=el('select');
  for(const v of values)select.add(new Option(v,v));
  select.value=value;return select;
}
export function input(value,type='text'){
  const n=el('input');n.type=type;n.value=value;return n;
}
export function formDialog(title,saveName,save){
  if(dialog.open)dialog.close();
  const form=el('form');
  const head=el('div','dialog-head'),heading=el('h2','',title);heading.id='editorTitle';
  head.append(heading,button('关闭',()=>dialog.close(),'icon-btn','close',true));
  const fields=el('div','fields'),actions=el('div','dialog-actions');
  if(saveName){
    const commit=button(saveName,null,'primary');commit.type='submit';
    actions.append(button('取消',()=>dialog.close(),'quiet'),commit);
    form.onsubmit=e=>{e.preventDefault();if(save()!==false)dialog.close()};
  }else form.onsubmit=e=>e.preventDefault();
  form.append(head,fields,actions);dialog.replaceChildren(form);return {fields,open:()=>dialog.showModal()};
}
let timer;
export function notice(message){
  const n=document.querySelector('#notice');n.textContent=message;
  clearTimeout(timer);if(message)timer=setTimeout(()=>n.textContent='',2600);
}
export function tabs(items,active,change){
  const nav=el('div','tabs');nav.setAttribute('role','group');
  for(const [id,text] of items){
    const b=button(text,()=>change(id));b.setAttribute('aria-pressed',String(active===id));nav.append(b);
  }return nav;
}
