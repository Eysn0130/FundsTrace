// The outer workbench splitter controls total Agent width; this splitter spends
// only the space left after reserving a readable conversation.
export function installLayout(work, drawer, grip, trigger, onClose) {
  const min=208, chatMin=328, gap=8, threshold=min+gap+chatMin+16;
  let preferred=244, open=false, split=false, drag=null;
  function maximum(){return Math.min(312,work.clientWidth-chatMin-gap)}
  function measure(){
    split=work.clientWidth>=threshold;
    const width=split?Math.max(min,Math.min(preferred,maximum())):0;
    work.style.setProperty('--nav-width',width+'px');
    work.dataset.navMode=split?'docked':'floating';work.toggleAttribute('data-nav-open',open);
    drawer.hidden=!open;grip.hidden=!split||!open;
    trigger.setAttribute('aria-expanded',String(open));
    grip.setAttribute('aria-valuemin',String(min));grip.setAttribute('aria-valuemax',String(Math.max(min,maximum())));
    grip.setAttribute('aria-valuenow',String(width||min));grip.setAttribute('aria-valuetext',width+' 像素');
    if(!split && drag)finish(true);
  }
  function setWidth(value){preferred=Math.min(maximum(),Math.max(min,value));measure()}
  function show(){open=true;measure()}
  function close(focus=false){if(!open)return;open=false;finish(false);onClose();measure();if(focus)trigger.focus()}
  function finish(cancel){
    if(!drag)return;
    const old=drag;drag=null;delete work.dataset.navDragging;
    if(grip.hasPointerCapture(old.id))grip.releasePointerCapture(old.id);
    if(cancel){preferred=old.preferred;measure()}
  }
  grip.onpointerdown=e=>{
    if(!split||e.button!==0)return;
    drag={id:e.pointerId,x:e.clientX,width:drawer.offsetWidth,preferred};
    grip.setPointerCapture(e.pointerId);grip.focus();work.dataset.navDragging='';e.preventDefault();
  };
  grip.onpointermove=e=>{if(drag?.id===e.pointerId)setWidth(drag.width+e.clientX-drag.x)};
  grip.onpointerup=e=>{if(drag?.id===e.pointerId)finish(false)};
  grip.onpointercancel=grip.onlostpointercapture=()=>finish(true);
  grip.ondblclick=()=>setWidth(244);
  grip.onkeydown=e=>{
    const step=e.shiftKey?32:8;
    if(e.key==='Escape'&&drag)finish(true);
    else if(e.key==='ArrowLeft')setWidth(drawer.offsetWidth-step);
    else if(e.key==='ArrowRight')setWidth(drawer.offsetWidth+step);
    else if(e.key==='Home')setWidth(min);
    else if(e.key==='End')setWidth(maximum());
    else return;
    e.preventDefault();e.stopPropagation();
  };
  new ResizeObserver(measure).observe(work);measure();
  return {show,close,get open(){return open},get split(){return split}};
}
