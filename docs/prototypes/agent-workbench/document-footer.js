// Attach to the existing zoom viewport. Its renderer owns the page canvases,
// lazy loading, text selection and pointer-centred zoom.
export function documentFooter(holder,word) {
  let view,footer,port,frame,stats,count;
  const observer=new ResizeObserver(schedule);
  const watch=new MutationObserver(attach);
  watch.observe(holder,{subtree:true,childList:true});
  function schedule(){
    if(!frame)frame=requestAnimationFrame(()=>{frame=null;update();});
  }
  function current(){
    const pages=view.children;
    const middle=port.getBoundingClientRect().top+port.clientHeight/2;
    let first=0,end=pages.length;
    while(first<end){
      const mid=(first+end)>>1;
      if(pages[mid].getBoundingClientRect().bottom<middle)first=mid+1;
      else end=mid;
    }
    return Math.min(first,pages.length-1);
  }
  function update(){
    if(!view?.children.length || !port.clientHeight)return;
    const text='第 '+(current()+1)+' 页 / 共 '+view.children.length+' 页'+
      (Number.isInteger(count)?'　'+count.toLocaleString('zh-CN')+' 字':'');
    if(stats.textContent!==text)stats.textContent=text;
  }
  function reset(){
    observer.disconnect();
    port?.removeEventListener('scroll',schedule);
    footer?.remove();
    view?.removeAttribute('data-ft-continuous');
    view=port=footer=null;
  }
  function attach(){
    const next=holder.querySelector('[data-pdf-preview]');
    if(next===view)return;
    reset();
    if(!next)return;
    view=next;
    port=view.closest('[data-document-zoom-scrollport]');
    if(!port)return;
    footer=document.createElement('footer');
    footer.className='ft-page-footer';
    stats=document.createElement('span');
    if(word)stats.title='正文字符数，不含空白';
    footer.append(stats);
    if(word){
      const modes=document.createElement('div');
      modes.setAttribute('role','group');
      modes.setAttribute('aria-label','页面布局');
      for(const [label,continuous] of [['分页视图',false],['连页视图',true]]){
        const button=document.createElement('button');
        button.type='button';button.textContent=label;
        button.setAttribute('aria-pressed',String(!continuous));
        button.onclick=()=>{
          const anchor=view.children[current()];
          const y=anchor?.getBoundingClientRect().top;
          view.toggleAttribute('data-ft-continuous',continuous);
          for(const item of modes.children)item.setAttribute('aria-pressed',String(item===button));
          if(anchor)port.scrollTop+=anchor.getBoundingClientRect().top-y;
          schedule();
        };
        modes.append(button);
      }
      footer.append(modes);
    }
    port.after(footer);
    port.addEventListener('scroll',schedule,{passive:true});
    observer.observe(view);observer.observe(port);update();
  }
  attach();
  return {count(value){count=value;update();},close(){watch.disconnect();reset();cancelAnimationFrame(frame);}};
}
