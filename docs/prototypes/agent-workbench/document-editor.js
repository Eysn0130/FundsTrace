// A bounded editing session lives in its own file tab. All saving still goes
// through the version guard, application confirmation and readback.
const make=(tag,cls,text)=>{
  const node=document.createElement(tag);
  if(cls)node.className=cls;
  if(text!=null)node.textContent=text;
  return node;
};
const keys={ArrowDown:1024,ArrowUp:1025,ArrowLeft:1026,ArrowRight:1027,Home:1028,End:1029,
  PageUp:1030,PageDown:1031,Enter:1280,Escape:1281,Tab:1282,Backspace:1283,Delete:1286};

function control(label,text,action){
  const node=make('button','',text);
  node.type='button';node.title=label;node.setAttribute('aria-label',label);
  node.onclick=action;return node;
}

function zoomButtons(footer,change) {
  const zoom=make('div','ft-edit-zoom');
  const reset=control('恢复到 100%','100%',()=>change(100));
  const step=delta=>change(Math.min(250,Math.max(40,parseInt(reset.textContent)+delta)));
  zoom.append(control('缩小','−',()=>step(-10)),reset,control('放大','+',()=>step(10)));
  footer.append(zoom);
  return value=>{reset.textContent=value+'%';};
}

function countText(text){
  let count=0;
  for(const ch of text)if(!/\s/u.test(ch))count++;
  return count.toLocaleString('zh-CN')+' 字';
}

export async function startEditor({root,state,request,notify,finish}) {
  const base=state.live.snapshot.token;
  const lifetime=new AbortController(),signal=AbortSignal.any([state.signal,lifetime.signal]);
  const panel=make('section','ft-document-editor');
  const top=make('div','ft-edit-top'),area=make('div','ft-edit-content'),bottom=make('div','ft-edit-bottom');
  const status=make('span','ft-edit-status','正在打开编辑器…');
  const extent=make('span','ft-edit-extent');
  let busy=false,dirty=false,token,flush=async()=>{},focus=()=>{},failed=false;
  const call=async edit=>{
    const result=await request(state.resource,'edit-file',{base,edit:{...edit,key:token}},signal);
    if(!result || result.error)throw Error(result?.error||'unavailable');
    return result;
  };
  function changed(value=true){
    if(value===dirty && status.textContent==='未保存')return;
    dirty=value;status.textContent=dirty?'未保存':'已保存';
    state.redraw?.();
  }
  function failure(){
    if(signal.aborted || failed)return;
    failed=true;
    status.textContent='编辑器未响应，原文件未改动';
    notify('无法继续编辑，原文件未改动');
  }
  function close(){
    if(lifetime.signal.aborted)return;
    lifetime.abort();panel.remove();root.removeAttribute('data-ft-editing');
    if(token)void request(state.resource,'edit-file',{base,edit:{op:'close',key:token}});
    state.editor=null;
    state.redraw?.();
  }
  const done=control('退出编辑','完成',()=>finish(true));
  const saveButton=control('保存修改','保存',()=>finish(false));
  saveButton.className='ft-edit-save';
  const actions=make('div','ft-edit-actions');
  top.append(actions,status,done,saveButton);
  bottom.append(extent);
  panel.append(top,area,bottom);
  panel.addEventListener('keydown',event=>{
    event.stopPropagation();
    if(!event.isComposing && (event.ctrlKey||event.metaKey) && event.code==='KeyS'){
      event.preventDefault();void finish(false);
    }
  });
  const editor=state.editor={
    get dirty(){return dirty;},
    get busy(){return busy;},
    close,
    async finish(closing) {
      if(busy)return false;
      if(!dirty && closing){close();return true;}
      if(!dirty){notify('文件已保存','success');return false;}
      busy=true;panel.inert=true;
      try {
        await flush();
        if(failed && !closing)throw Error('unavailable');
        const result=await call({op:failed?'discard':'save',closing,text:editor.text?.value});
        if (result.cancelled) return false;
        if (result.discarded){close();return true;}
        if (!result.saved) throw Error();
        close();notify(result.unchanged?'文件已保存':'已保存，原版本已保留','success');
        void window.parent.FundsAgentOutputs?.refresh(true);
        return true;
      } catch(error) {
        if(closing && !failed && !signal.aborted && error.message!=='conflict'){
          const decision=await call({op:'discard',closing:true}).catch(()=>null);
          if(decision?.discarded){close();return true;}
          if(decision?.cancelled)return false;
        }
        if(!signal.aborted)notify(error.message==='conflict'?'文件已被修改，未覆盖原文件。请先保留当前编辑内容。':'保存失败，请检查文件后重试');
        return false;
      } finally {busy=false;panel.inert=false;if(!signal.aborted){focus();editor.repaint?.();}}
    },
  };
  state.signal.addEventListener('abort',close,{once:true,signal:lifetime.signal});
  root.setAttribute('data-ft-editing','');
  root.querySelector('[data-textpreview-content]').append(panel);
  state.redraw?.();
  try {
    const initial=await call({op:'open'});
    token=initial.key;
    if(signal.aborted){void request(state.resource,'edit-file',{base,edit:{op:'close',key:token}});return;}
    changed(false);
    if (typeof initial.text==='string') {
      const text=editor.text=make('textarea','ft-edit-text');
      text.setAttribute('aria-label','编辑文件内容');text.spellcheck=false;
      text.value=initial.text;
      const original=text.value;
      const count=()=>{extent.textContent=countText(text.value);};
      let countFrame;
      text.oninput=()=>{
        changed(text.value!==original);
        if(!countFrame)countFrame=requestAnimationFrame(()=>{countFrame=null;count();});
      };
      area.append(text);count();
      const show=zoomButtons(bottom,value=>{text.style.fontSize=14*value/100+'px';show(value);});
      focus=()=>text.focus();focus();return;
    }
    const office=officeView({initial,area,actions,bottom,extent,signal,call,changed,failure,notify,done});
    flush=office.flush;focus=office.focus;editor.repaint=office.schedule;focus();
  } catch(error){
    close();
    notify(error.message==='busy'?'请先完成另一个文件的编辑':'当前文件暂不能编辑，仍可预览');
  }
}

function officeView({initial,area,actions,bottom,extent,signal,call,changed,failure,notify,done}){
  let info=initial.info,zoom=100,chain=Promise.resolve(),frame,painting=false,again=false;
  const sheet=info.documentType==='spreadsheet',slide=info.documentType==='presentation';
  const scroll=make('div','ft-edit-scroll'),size=make('div','ft-edit-size');
  const canvas=make('canvas','ft-edit-canvas'),context=canvas.getContext('2d');
  const cursor=make('div','ft-edit-marks'),input=make('textarea','ft-edit-input');
  input.setAttribute('aria-label','编辑文档');input.spellcheck=false;
  const body=make('div','ft-edit-body');
  scroll.append(size);body.append(scroll,canvas,cursor,input);area.append(body);
  const rowLabels=make('div','ft-row-labels'),columnLabels=make('div','ft-col-labels');
  if(sheet){
    area.classList.add('ft-sheet-editor');
    area.append(rowLabels,columnLabels);
  }
  function labels(host,list,vertical,offset,ratio){
    const fragment=document.createDocumentFragment();
    for(let i=1;i<list.length;i++){
      const start=list[i-1].size/ratio-offset,end=list[i].size/ratio-offset;
      if(end<=0 || end<=start)continue;
      const label=make('span','',list[i].text);
      label.style[vertical?'top':'left']=start+'px';
      label.style[vertical?'height':'width']=(end-start)+'px';
      fragment.append(label);
    }
    host.replaceChildren(fragment);
  }
  const focus=()=>input.focus({preventScroll:true});
  const scale=()=>zoom/1500;
  const pages=()=>info.rectangles.split(';').map(p=>p.split(',').map(Number)).filter(p=>p.length===4);
  let marks={},cellDraft=false;
  const location=make('input','ft-edit-cell'),formula=make('input','ft-edit-formula');
  function serialize(operation) {
    chain=chain.then(()=>signal.aborted?null:operation()).catch(failure);
    return chain;
  }
  function send(...events) {
    if(!events.length)return;
    serialize(async()=>{
      const result=await call({op:'input',events});
      if(result.revision>0)changed();
      marks=result.marks;
      const target=sheet ? marks.cell : marks.visible!==false && marks.caret;
      if(target && events.some(e=>e.op!=='mouse')){
        const x=target.x*scale(),y=target.y*scale();
        const dx=Math.min(target.width*scale(),scroll.clientWidth/2);
        if(x<scroll.scrollLeft || x+dx>scroll.scrollLeft+scroll.clientWidth)
          scroll.scrollLeft=Math.max(0,x-scroll.clientWidth/3);
        if(y<scroll.scrollTop || y+target.height*scale()>scroll.scrollTop+scroll.clientHeight)
          scroll.scrollTop=Math.max(0,y-scroll.clientHeight/3);
      }
      drawMarks();schedule();
    });
  }
  function command(name){if(name!=='SelectAll')changed();send({op:'command',command:name});focus();}
  // Reject just this insertion, before the worker queue. A failed worker
  // request would otherwise prevent saving the draft that preceded it.
  function fits(length){
    if(length<=65536)return true;
    notify('本次输入过长，请分段粘贴。原有内容已保留。');
    return false;
  }
  const paste=text=>({op:'paste',text});
  const key=(name,modifiers=0)=>({op:'key',key:keys[name],modifiers});
  function commitCell(){
    if(!cellDraft)return;
    cellDraft=false;
    send(formula.value?paste(formula.value):key('Delete'));
  }
  function drawMarks(){
    cursor.replaceChildren();
    const draw=(rect,type)=>{
      if(!rect)return;
      const node=make('i',type);
      const x=rect.x*scale()-scroll.scrollLeft,y=rect.y*scale()-scroll.scrollTop;
      Object.assign(node.style,{left:x+'px',top:y+'px',width:Math.max(1,rect.width*scale())+'px',height:Math.max(2,rect.height*scale())+'px'});
      cursor.append(node);
      if(type==='caret'){input.style.left=Math.max(0,x)+'px';input.style.top=Math.max(0,y)+'px';}
    };
    if(marks.visible!==false && !sheet)draw(marks.caret,'caret');
    draw(marks.cell,'cell');draw(marks.object,'shape');
    for(const r of marks.selection||[])draw(r,'selection');
    if(sheet && !cellDraft && document.activeElement!==formula){
      formula.value=marks.formula||'';
      if(marks.address && document.activeElement!==location)location.value=marks.address;
    }
  }
  function layout(){
    size.style.width=Math.ceil(Math.max(info.width,sheet?55000:0)*scale())+'px';
    size.style.height=Math.ceil(Math.max(info.height,sheet?60000:0)*scale())+'px';
    if(!sheet&&!slide){
      const list=pages();
      const at=(scroll.scrollTop+scroll.clientHeight/2)/scale();
      const current=Math.max(1,list.filter(([,y])=>y<=at).length);
      extent.textContent='第 '+current+' 页 / 共 '+list.length+' 页';
    }
  }
  function schedule(){
    if(signal.aborted || frame || area.closest('[inert]'))return;
    if(painting){again=true;return;}
    frame=requestAnimationFrame(()=>{
      frame=null;
      if(signal.aborted || area.closest('[inert]'))return;
      const width=scroll.clientWidth,height=scroll.clientHeight;
      if(!width||!height)return;
      const ratio=Math.min(devicePixelRatio,2,2900/width,2900/height,Math.sqrt(3000000/(width*height)));
      const w=Math.floor(width*ratio),h=Math.floor(height*ratio);
      const left=scroll.scrollLeft,top=scroll.scrollTop,unit=scale();
      painting=true;
      serialize(async()=>{
        const result=await call({op:'paint',x:Math.round(left/unit),y:Math.round(top/unit),width:Math.round(width/unit),height:Math.round(height/unit),w,h});
        if(signal.aborted)return;
        if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
        canvas.style.width=width+'px';canvas.style.height=height+'px';
        context.putImageData(new ImageData(result.pixels,w,h),0,0);
        if(sheet && result.headers){
          labels(rowLabels,result.headers.rows,true,top,w/width);
          labels(columnLabels,result.headers.columns,false,left,w/width);
        }
        info=result.info;marks=result.marks;
        layout();drawMarks();
      }).finally(()=>{painting=false;if(again){again=false;schedule();}});
    });
  }
  const showZoom=zoomButtons(bottom,value=>{
    const x=scroll.scrollLeft/zoom,y=scroll.scrollTop/zoom;
    zoom=value;showZoom(value);layout();scroll.scrollTo(x*zoom,y*zoom);schedule();focus();
  });
  if(sheet || slide){
    const parts=make('div','ft-edit-parts');bottom.insertBefore(parts,extent);
    for(const part of info.parts){
      const btn=control(part.name || String(part.index+1),sheet?part.name:'第 '+(part.index+1)+' 张',()=>{
        commitCell();serialize(async()=>{
          info=await call({op:'part',part:part.index});
          for(const b of parts.children)b.setAttribute('aria-pressed',String(b===btn));
          scroll.scrollTo(0,0);layout();schedule();focus();
        });
      });
      btn.setAttribute('aria-pressed',String(info.part===part.index));parts.append(btn);
    }
  }
  for(const [title,label,name] of [['撤销','↶','Undo'],['重做','↷','Redo'],['加粗','B','Bold'],['斜体','I','Italic'],['下划线','U','Underline']]){
    if(sheet && !['Undo','Redo'].includes(name))continue;
    const button=control(title,label,()=>{commitCell();command(name);});
    button.dataset.command=name;
    actions.append(button);
  }
  if(sheet){
    location.setAttribute('aria-label','单元格地址');location.value='A1';
    formula.setAttribute('aria-label','单元格内容');
    location.onkeydown=e=>{
      if(e.key!=='Enter'||e.isComposing)return;
      e.preventDefault();
      const text=location.value.toUpperCase().trim();
      if(/^[A-Z]{1,3}[1-9]\d{0,6}$/.test(text)){commitCell();send({op:'cell',text});focus();}
    };
    let lastDraft='';
    formula.onpaste=e=>{
      const selected=formula.selectionEnd-formula.selectionStart;
      if(!fits(formula.value.length-selected+e.clipboardData.getData('text/plain').length))e.preventDefault();
    };
    formula.oninput=()=>{
      if(!fits(formula.value.length)){formula.value=cellDraft?lastDraft:marks.formula||'';return;}
      lastDraft=formula.value;cellDraft=true;changed();
    };
    formula.onkeydown=e=>{
      if(e.isComposing)return;
      if(e.key==='Enter'||e.key==='Tab'){e.preventDefault();commitCell();focus();}
      if(e.key==='Escape'){cellDraft=false;formula.value=marks.formula||'';focus();}
    };
    actions.append(location,formula);
    send({op:'cell',text:'A1'});
  }
  let pressed=false, clicks=1;
  function mouse(event,type){
    const rect=scroll.getBoundingClientRect();
    const x=Math.max(0,Math.round((event.clientX-rect.left+scroll.scrollLeft)/scale()));
    const y=Math.max(0,Math.round((event.clientY-rect.top+scroll.scrollTop)/scale()));
    return {op:'mouse',type,x,y,count:clicks,modifiers:event.shiftKey?4096:0};
  }
  scroll.onmousedown=e=>{
    if(e.button!==0||e.target!==size)return;
    e.preventDefault();commitCell();focus();
    clicks=Math.min(3,e.detail||1);pressed=true;send(mouse(e,0));
  };
  let move;
  window.addEventListener('mousemove',e=>{
    if(!pressed)return;
    const point=mouse(e,2);
    cancelAnimationFrame(move);move=requestAnimationFrame(()=>{if(pressed)send(point);});
  },{signal});
  window.addEventListener('mouseup',e=>{if(pressed){pressed=false;send(mouse(e,1));}},{signal});
  input.setAttribute('aria-description','按 Esc 将焦点移至完成按钮');
  input.onkeydown=e=>{
    if(e.isComposing || e.keyCode===229)return;
    const ctrl=e.ctrlKey||e.metaKey;
    if(e.key==='Escape'){e.preventDefault();send(key('Escape'));done.focus();return;}
    if(ctrl && ['c','x'].includes(e.key.toLowerCase())){
      e.preventDefault();
      const cut=e.key.toLowerCase()==='x';
      serialize(async()=>{
        try{
          const {text}=await call({op:'selection'});
          if(!text || signal.aborted)return;
          await navigator.clipboard.writeText(text);
          if(cut && !signal.aborted){
            const result=await call({op:'input',events:[key('Delete')]});
            marks=result.marks;changed();drawMarks();schedule();
          }
        }catch{notify('未能复制所选文字');}
      });
      return;
    }
    const action=ctrl && ({z:e.shiftKey?'Redo':'Undo',y:'Redo',a:'SelectAll',b:'Bold',i:'Italic',u:'Underline'})[e.key.toLowerCase()];
    if(action){e.preventDefault();command(action);return;}
    if(!Object.hasOwn(keys,e.key))return;
    e.preventDefault();
    if(['Delete','Backspace','Enter'].includes(e.key))changed();
    send(key((sheet || slide && marks.object) && e.key==='Backspace'?'Delete':e.key,(ctrl?8192:0)|(e.shiftKey?4096:0)));
  };
  input.oninput=e=>{
    if(e.isComposing || !input.value)return;
    const text=input.value;input.value='';
    if(!fits(text.length))return;
    if(sheet){formula.value=text;formula.oninput();formula.focus();formula.setSelectionRange(text.length,text.length);}
    else send(paste(text));
    changed();
  };
  input.oncompositionend=()=>queueMicrotask(()=>input.oninput({}));
  input.onpaste=e=>{
    e.preventDefault();
    const text=e.clipboardData.getData('text/plain');
    if(text && fits(text.length)){send(paste(text));changed();}
  };
  const observer=new ResizeObserver(schedule);
  observer.observe(scroll);
  scroll.onscroll=()=>{layout();schedule();};
  signal.addEventListener('abort',()=>{observer.disconnect();cancelAnimationFrame(frame);cancelAnimationFrame(move);},{once:true});
  layout();schedule();
  return {focus,schedule,flush:()=>{commitCell();return chain;}};
}
