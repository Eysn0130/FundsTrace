// The preview stages files locally. The visible stroke is bounded by the bytes read.
const formats = {
 image: /^(png|jpe?g|gif|webp|avif|bmp|ico|tiff?|heic|heif|svg)$/,
 spreadsheet: /^(xlsx?|xlsm|xlsb|ods|csv|tsv|numbers)$/,
 presentation: /^(pptx?|pptm|ppsx?|odp|key)$/,
 code: /^(tsx?|jsx?|mjs|cjs|jsonl?|py|rs|go|java|kt|swift|cs|c|cpp|h|hpp|rb|php|sh|sql|html?|css|scss|vue|svelte|xml|ya?ml|toml)$/,
 video: /^(mp4|m4v|mov|webm|mkv|avi|wmv|mpeg|mpg|3gp)$/,
};
function kindOf(file) {
 const mime=file.type.toLowerCase();
 const ext=file.name.split('.').length>1 ? file.name.split('.').pop().toLowerCase() : '';
 for(const [kind,pattern] of Object.entries(formats))if(pattern.test(ext))return kind;
 if(mime.startsWith('image/'))return 'image';
 if(mime.startsWith('video/'))return 'video';
 if(/sheet|excel|csv|tab-separated|numbers/.test(mime))return 'spreadsheet';
 if(/presentation|powerpoint|keynote/.test(mime))return 'presentation';
 if(/javascript|typescript|json|xml|yaml|python/.test(mime))return 'code';
 return 'document';
}

export function stageFiles(list,session,changed) {
 for(const file of list){
  const kind=kindOf(file);
  session.files.push({file,kind,bytes:0,state:'queued',abort:new AbortController(),
   url:kind==='image'?URL.createObjectURL(file):null});
 }
 changed(session);
 if(!session.readingFiles)void readQueue(session,changed);
}

async function readQueue(session,changed) {
 session.readingFiles=true;
 try{
  let item;
  while((item=session.files.find(f=>f.state==='queued'))){
   item.state='loading';item.started=performance.now();
   // Match the reference intake motion for tiny files; slower reads set the pace.
   item.duration=matchMedia('(prefers-reduced-motion: reduce)').matches?0:1100;
   const signal=item.abort.signal;
   let reader,timer;
   const cancel=()=>{reader?.cancel().catch(()=>{});clearTimeout(timer);};
   signal.addEventListener('abort',cancel,{once:true});
   try{
    reader=item.file.stream().getReader();
    changed(session);
    while(!signal.aborted){
     const {done,value}=await reader.read();
     if(done)break;
     item.bytes+=value.byteLength;
    }
    if(signal.aborted)continue;
    const remaining=item.duration-(performance.now()-item.started);
    if(remaining>0)await new Promise(resolve=>{
     const finish=()=>{signal.removeEventListener('abort',finish);resolve()};
     signal.addEventListener('abort',finish,{once:true});timer=setTimeout(finish,remaining);
    });
    if(!signal.aborted)item.state='ready';
   }catch{
    if(!signal.aborted)item.state='error';
   }finally{
    signal.removeEventListener('abort',cancel);
    reader?.releaseLock();changed(session);
   }
  }
 }finally{session.readingFiles=false}
}

export function discardAttachment(item){
 item.abort.abort();
 if(item.url){URL.revokeObjectURL(item.url);item.url=null}
}

function upstreamTypes(){
 try{for(const live of document.querySelectorAll('iframe.harness-live'))if(live.contentWindow?.FundsFileTypes)return live.contentWindow.FundsFileTypes}catch{}
 return null;
}

export function attachmentStrip(container, remove){
 const template=document.getElementById('attachmentTemplate');
 const views=new WeakMap();
 let visible=[],frame=0;
 function make(item){
  const tile=template.content.firstElementChild.cloneNode(true);
  tile.title=item.file.name; tile.dataset.kind=item.kind;
  tile.querySelector('.file-glyph use').setAttribute('href','assets/attachment-kinds.svg#'+item.kind);
  // Upstream's own file-type glyph (FileTypeIcon), as in its composer, once the live Harness frame offers it.
  const types=upstreamTypes(),markup=types?.glyph(types.classify([item.file.name])[0]);
  if(markup){const span=document.createElement('span');span.className='file-glyph upstream';span.setAttribute('aria-hidden','true');span.innerHTML=markup;tile.querySelector('svg.file-glyph').replaceWith(span)}
  tile.querySelector('.file-name').textContent=item.file.name;
  const button=tile.querySelector('button');
  button.setAttribute('aria-label','移除 '+item.file.name);button.title='移除 '+item.file.name;
  button.onclick=()=>remove(item);
  if(item.url){
   const image=new Image();image.alt=item.file.name;image.className='file-thumb';
   image.onerror=()=>{image.remove();tile.classList.remove('has-thumb')};
   tile.classList.add('has-thumb');image.src=item.url;tile.prepend(image);
  }
  const view={tile,ring:tile.querySelector('.file-ring path'),percent:tile.querySelector('.file-percent'),progress:tile.querySelector('progress')};
  view.progress.setAttribute('aria-label','读取 '+item.file.name);views.set(item,view);return view;
 }
 function paint(){
  frame=0;let running=false;
  for(const item of visible){
   const {tile,ring,percent,progress}=views.get(item);
   if(tile.dataset.state===item.state&&item.state!=='loading')continue;
   tile.dataset.state=item.state;
   let value=0;
   if(item.state==='ready')value=100;
   if(item.state==='loading'){
    const actual=item.file.size?item.bytes/item.file.size:1;
    const motion=item.duration?(performance.now()-item.started)/item.duration:1;
    value=Math.max(0,Math.min(99,Math.floor(100*Math.min(actual,motion))));
    running=true;
   }
   const text=value+'%';
   if(percent.textContent!==text){
    percent.textContent=text;progress.value=value;
    ring.setAttribute('stroke-dashoffset',String(100-value));
   }
   progress.hidden=item.state==='error'||item.state==='ready';
   if(item.state==='error')tile.title=item.file.name+' · 读取失败，请移除后重试';
  }
  if(running)frame=requestAnimationFrame(paint);
 }
 return items=>{
  if(frame)cancelAnimationFrame(frame);
  visible=items;
  const keep=new Set(items.map(item=>(views.get(item)||make(item)).tile));
  for(const child of Array.from(container.children))if(!keep.has(child))child.remove();
  items.forEach((item,index)=>{const tile=views.get(item).tile;if(container.children[index]!==tile)container.insertBefore(tile,container.children[index]??null)});
  paint();
 };
}
