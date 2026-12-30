/* A local, single-file workspace. It never reads case data, file paths, upload
 * credentials, or arbitrary paths. Only Send and Open may read a chosen File. */
(() => {
  'use strict';
  const nav = window.FundsAppNavigation;
  const page = document.getElementById('transferPage');
  if (!nav || !page) return;
  const el = name => page.querySelector('#send' + name);
  const bridge = window.fundsTransfer;
  const encoder = new TextEncoder();
  const limit = 80 * 1024 * 1024;
  const opticalLimit = 15 * 1024 * 1024;
  // Internal restore records are bounded independently of optical volumes.
  const partSize = 8 * 1024 * 1024;
  const archive = page.dataset?.archive==='ft8';
  const volumes = archive ? window.FundsOpticalVolumes : null;
  const acceptName = name => name && name.trim() === name && !name.startsWith('.') &&
    !name.includes('..') && encoder.encode(name).length <= 120 &&
    !/[\p{C}\p{Zl}\p{Zp}<>:"/\\|?*]/u.test(name) &&
    !/^(con|prn|aux|nul|com[1-9]|lpt[1-9])\s*\./i.test(name) &&
    /\.(txt|csv|pdf|docx|xlsx|png|jpe?g|zip|7z|rar|tar|tgz|gz|tbz|tbz2|bz2|txz|xz)$/i.test(name);
  const fmt = n => n < 1024 ? n + ' B' : n < 1048576 ?
    +(n/1024).toFixed(1) + ' KiB' : +(n/1048576).toFixed(2) + ' MiB';
  let computer = null;
  // Only a random installation id and coarse component descriptions enter
  // the QR. No user name, host name, account, serial number or network address.
  function profile(info) {
    if (!info?.ok || !/^[a-f0-9]{24}$/.test(info.id) || !/^[A-Za-z0-9 +\-]{0,11}$/.test(info.cpu)) return null;
    const bytes = new Uint8Array(34);
    bytes[0]=1;
    for (let i=0;i<12;i++) bytes[i+1]=Number.parseInt(info.id.slice(2*i,2*i+2),16);
    const view=new DataView(bytes.buffer);
    bytes.set([info.os,info.major,info.minor],13);
    view.setUint16(16,info.build);
    bytes.set([info.arch,info.threads],18);
    view.setUint16(20,info.ramUnits);
    bytes[22]=info.kind;
    bytes.set(encoder.encode(info.cpu),23);
    const text=btoa(String.fromCharCode(...bytes)).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
    return {bytes,text};
  }
  let generation=0, pickerGeneration=0, pendingProfile=false;
  async function init() {
    const id=++generation;
    computer=null;
    el('Computer').hidden=true;
    pendingProfile=!!bridge?.profile;
    if (pendingProfile) {
      try {
        const data=profile(await bridge.profile());
        if (visible && generation===id) {
          computer=data;
          el('Computer').hidden=!data || phase!=='pick';
        }
      } catch { /* An unavailable system description cannot block file transfer. */ }
      finally {
        if (visible && generation===id) {pendingProfile=false;review();}
      }
    }
  }
  const timestamp = new Intl.DateTimeFormat('zh-CN',{hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  let visible = false, phase = 'pick', selection = null, task = null, revision = 0;
  const isBundle = name => /\.(zip|7z|rar|tar|tgz|gz|tbz|tbz2|bz2|txz|xz)$/i.test(name);
  let relayBundles = false;
  // Old relays don't accept archives. Use the same visible channel from
  // review to send, even when the user drops a replacement selection.
  const selectedRoute = () => route === 'online' && !relayBundles && isBundle(selection?.name)
    ? 'offline' : route;
  let route = 'checking', reason = '', dragDepth = 0;
  const ledger = []; // Deliberately local to this window and case binding.
  const live = job => visible && task === job && !page.hidden;
  const free = () => phase === 'pick' || phase === 'review';
  let warningRow = null;
  function error(message = '', row = null) {
    warningRow = row;
    el('Error').textContent = message;
    el('Error').hidden = !message;
  }
  function paper(node, name) {
    const ext = name.split('.').pop().toLowerCase();
    node.dataset.kind = ext;
    node.textContent = ext.toUpperCase();
  }
  // Browser-granted handles only, scoped to one window and its current binding.
  // A basename or a workspace search can never identify the original file.
  const originals = new WeakMap();
  function openEntry(row,owner) {
    if (confirmation || !visible || row===task?.row || !ledger.includes(row)) return;
    if (task) return toast('请先结束当前传输');
    const file=originals.get(row);
    if (!file || file.size!==row.size) return toast('文件不可用，请重新选择');
    // Open only through the same document host as the Files rail. A
    // missing host must never replace the transfer page with a local reader.
    const outputs=window.FundsAgentOutputs;
    if (typeof outputs?.openTransfer!=='function') return toast('文件插件未就绪，请稍后重试');
    try {
      if (!outputs.openTransfer(file,owner)) toast('无法打开原文件，请重新选择');
    } catch {
      toast('文件打开失败，请重试');
    }
  }
  let confirmation;
  async function removeEntry(row) {
    if (confirmation || !visible || row===task?.row || !ledger.includes(row)) return;
    const owner=confirmation={generation};
    let confirmed=false;
    try {
      confirmed=await confirmFeedback({
        title:'删除传输记录？', message:'仅删除「'+row.name+'」的传输记录，保留原文件。',
        accept:'删除', danger:true
      });
    } finally {
      if (confirmation===owner) confirmation=null;
    }
    const i=ledger.indexOf(row);
    if (!confirmed || i<0 || !visible || generation!==owner.generation || row===task?.row) return;
    originals.delete(row);
    ledger.splice(i,1);
    history();
    toast('传输记录已删除');
    const buttons=el('History').querySelectorAll('.send-remove');
    (buttons[Math.min(i, buttons.length-1)] || el('Now').offsetParent && el('Now') ||
      el('End').offsetParent && el('End') || el('Browse')).focus({preventScroll:true});
  }
  function history() {
    const list = el('History').querySelector('ul');
    const has = ledger.length > 0;
    el('History').hidden = !has;
    el('Empty').hidden = has;
    list.replaceChildren();
    for (const row of ledger) {
      const li = document.createElement('li');
      li.className = 'send-row';
      const icon = document.createElement('span');
      icon.className = 'send-paper';
      icon.setAttribute('aria-hidden','true');
      paper(icon,row.name);
      const body = document.createElement('div');
      body.className = 'send-row-body';
      const title = document.createElement('strong');
      title.dir = 'auto';
      title.textContent = title.title = row.name;
      const meta = document.createElement('span');
      meta.className = 'send-row-meta';
      meta.textContent = fmt(row.size);
      body.append(title,meta);
      const end = document.createElement('div');
      end.className = 'send-row-end';
      const status = document.createElement('span');
      status.textContent = row.status;
      if (row === task?.row) status.dataset.active = 'true';
      if (row.failed) status.dataset.failed = 'true';
      const time = document.createElement('time');
      time.dateTime = new Date(row.at).toISOString();
      time.textContent = timestamp.format(row.at);
      time.title = new Date(row.at).toLocaleString('zh-CN');
      if (row.status!=='已展示') end.append(status);
      end.append(time);
      li.append(icon,body,end);
      if (row !== task?.row) {
        const remove=el('Remove').cloneNode(true);
        remove.removeAttribute('id');
        remove.hidden=false;
        remove.title='删除记录';
        remove.setAttribute('aria-label','删除「'+row.name+'」的传输记录');
        remove.onclick=()=>removeEntry(row);
        const open=document.createElement('button');
        open.className='send-open';
        open.type='button';
        open.textContent='打开';
        open.setAttribute('aria-label','打开「'+row.name+'」');
        open.onclick=()=>openEntry(row,open);
        li.append(open,remove);
      }
      list.append(li);
    }
  }
  function record(job, status, failed = false) {
    if (!job.row) {
      const {name,size} = selection;
      job.row = {name, size, at:Date.now(), online:job.online};
      originals.set(job.row,selection.file);
      ledger.unshift(job.row);
      if (ledger.length > 40) {
        const removed=ledger.pop();
        originals.delete(removed);
      }
    }
    Object.assign(job.row,{status,failed,online:job.online});
    history();
  }
  function setRoute(value, detail = '') {
    route = value;
    reason = detail;
    el('Route').dataset.route = value;
    review();
  }
  function review() {
    if (phase !== 'review') return;
    const route = selectedRoute();
    el('Route').dataset.route = route;
    const manual = route==='offline' && selection?.size > opticalLimit;
    el('Now').disabled = pendingProfile || (route !== 'online' && route !== 'offline');
    el('Now').textContent = route==='failed' ? '重新连接' : '开始传输';
    if (route==='failed') el('Now').disabled=false;
    el('Notice').toggleAttribute('data-privacy',route==='online' || route==='offline');
    const batches = selection ? Math.ceil(selection.size/(32*1024*1024)) : 1;
    el('Notice').textContent = route==='failed' ? reason : route==='checking' ? '正在检查连接' :
      manual && archive ? '压缩后按实际大小分片，每片最多 15 MiB。请勿让他人扫码。' :
      manual ? '离线共 '+Math.ceil(selection.size/partSize)+' 片。请按手机提示手动切换，避免他人扫码。' :
      route==='online' ? (selection?.size > opticalLimit ? '共 '+batches+' 批，经循迹中转。'+(batches>1?'手机确认后自动换码，请持续对准。':'')+'请勿分享领取码。' : '文件经循迹中转，请勿分享领取码') :
      isBundle(selection?.name) ? '离线传输。接收后在手机「文件」中轻点压缩包解压。' :
      '请留意周围，避免他人扫码';
    el('Now').setAttribute('aria-description', route==='online'
      ? '通过循迹中转发送，断网时在屏幕上展示文件码。' : '文件码将显示在当前屏幕。');
  }
  const canFallback = reply => reply?.ok===false && reply.safeOffline===true &&
    ['OFFLINE','UNCONFIGURED'].includes(reply.code);
  async function probe() {
    if (!visible || !free()) return;
    const id = ++revision;
    if (!bridge || navigator.onLine===false) {
      setRoute('offline', !bridge ? '本机预览使用离线传输' : '');
      return;
    }
    setRoute('checking');
    let response;
    try { response = await bridge.ready(); } catch { /* No silent change of channel on an ambiguous failure. */ }
    if (revision !== id || !visible || !free()) return;
    relayBundles=response?.archives===true;
    if (response?.ok===true) setRoute('online');
    else if (canFallback(response)) setRoute('offline',response.message);
    else setRoute('failed',response?.message || '无法确认中转服务状态。');
  }
  function resetDrag() { dragDepth = 0; page.querySelector('.send-drag').hidden = true; }
  function display(next) {
    phase = next;
    page.dataset.phase = phase;
    el('Pick').hidden = phase !== 'pick';
    el('Review').hidden = !['review','preparing','uploading'].includes(phase);
    el('Screen').hidden = !['playing','ticket','computer'].includes(phase);
    el('Upload').hidden = phase !== 'uploading';
    el('Computer').hidden = phase!=='pick' || !computer;
    el('Now').parentElement.hidden = phase !== 'review';
    el('Cancel').textContent = phase === 'uploading' ? '停止发送' : '取消';
    el('Cancel').hidden = phase === 'review';
    page.toggleAttribute('data-playing',!el('Screen').hidden);
    page.toggleAttribute('data-ticket',phase === 'ticket' || phase==='computer');
    el('Remove').hidden = phase !== 'review';
    el('Guide').hidden = el('Instruction').hidden = phase !== 'review';

    resetDrag();
    error();
    review();
  }
  function select(file) {
    if (!free() || !visible || !file) return;
    if (!file.size || file.size > limit) return rejectChoice('请选择不超过 80 MiB 的非空文件。');
    const name = file.name.normalize('NFC');
    if (!acceptName(name)) return rejectChoice('不支持此文件类型或文件名。支持 PDF、DOCX、XLSX、CSV、TXT、PNG、JPG 以及 ZIP、7z、RAR、TAR 等压缩包。');
    // Dropping a replacement while already on the review page doesn't
    // remount the guide. Restart the walkthrough for this selection too.
    if (phase==='review') {
      for (const motion of el('Guide').getAnimations({subtree:true})) {
        motion.currentTime=0;
        motion.play();
      }
    }
    selection = {file,name,size:file.size};
    paper(el('FileIcon'),name);
    el('Name').textContent = name;
    el('Size').textContent = fmt(file.size);
    display('review');
    el('Now').focus({preventScroll:true});
  }
  function stopFrames(job) { retireFrames(job,false); }
  function retireFrames(job,reuseSurface) {
    stopGuard(job);
    clearTimeout(job.watchdog);
    clearTimeout(job.unlockTimer);
    cancelAnimationFrame(job.raf);
    job.worker?.terminate();
    job.queue?.clear();
    if (job.fitRaf!=null) cancelAnimationFrame(job.fitRaf);
    job.fitRaf=job.displayed=null;
    // Reuse only a fully overwritten optical surface during a synchronous
    // handoff. On release, error or cold navigation the backing is erased.
    if (!reuseSurface) {
      job.raster?.data.fill(0);
      job.raster=job.ctx=null;
    }
    job.worker=job.queue=job.raf=null;
    job.total=job.replay=0;
    job.frameSide=0;
    job.firstImage=null;
    job.rendered=false;
  }
  function discardNext(job) {
    const pending=job.nextPart;
    if (!pending) return;
    job.nextPart=null;
    pending.settled?.();
    clearTimeout(pending.timer);
    pending.worker?.terminate();
    pending.queue.clear();
  }
  function discardPrevious(job){
    const old=job.previousPart;
    if(!old)return;
    job.previousPart=null;
    old.worker.terminate();
    old.queue.clear();
  }
  // Retain only one previously displayed FTQ1 plan, never a queue of
  // arbitrary files. Its worker owns the checked wire (at most 1152 blocks).
  // No encoder round trip or pending response can drive the active canvas.
  function parkCurrent(job,target){
    discardPrevious(job);
    if(!job.firstImage || !job.rapid || !job.worker || !Number.isSafeInteger(job.wire) ||
       job.wire<32768 || job.wire>(job.layout===4?1984*1024:1152*1728) || Math.abs(target-job.part)!==1)return;
    const field=target<job.part?'nextPart':'previousPart';
    const worker=job.worker;
    // This replays the exact verified bytes of the original file snapshot.
    // An evicted part must pass the original per-part digest on re-read.
    const entry=job[field]={layout:job.layout,frameSide:job.frameSide,index:job.part,worker,wire:job.wire,rapid:true,tiles:job.tiles,dual:job.dual,
      replay:(job.replay||0)+1,total:job.total,ready:true,requested:1,
      queue:new Map([[0,job.firstImage]])};
    const drop=()=>{
      if(job[field]!==entry)return;
      if(field==='nextPart')discardNext(job);
      else discardPrevious(job);
    };
    worker.onmessage=({data})=>{if(data?.op==='error')drop();};
    worker.onerror=worker.onmessageerror=drop;
    job.worker=null;
  }
  function release(job) {
    job.cancelRead?.();
    job.cancelPacking?.();
    job.volumes=null;
    discardPrevious(job);
    discardNext(job);
    clearTimeout(job.poll);
    clearInterval(job.timer);
    stopFrames(job);
    job.source=null;
    if (job.hashes) {for(const h of job.hashes)h.fill(0);job.hashes=null;}
    if (job.online && bridge) void bridge.close().then(result=>{
      if (job.row && ledger.includes(job.row) && job.row.status==='待核对' && result?.ok) {
        if (!job.expiresAt && result.beforeUpload===true) job.row.status='已取消';
        else if (job.expiresAt && result.revoked===true) job.row.status='已撤回';
        else return;
        if (warningRow === job.row) error();
        history();
      }
    }).catch(()=>{});
  }
  function reset(status, message = '', failed = false) {
    ++revision;
    invalidatePicker();
    const old = task;
    task = null;
    if (old) {
      release(old);
      if (status && !old.computer) record(old,status,failed);
    }
    selection = null;
    for (const id of ['Name','Size','Notice']) el(id).textContent = '';
    el('Code').width = el('Code').height = 1;
    el('Screen').removeAttribute('data-batch');
    el('Screen').removeAttribute('data-part');
    el('Screen').removeAttribute('data-grid');
    el('Screen').removeAttribute('data-wide-footer');
    el('PrevPart').hidden=el('NextPart').hidden=true;
    el('NextPart').textContent='下一片';
    el('Screen').removeAttribute('data-preparing');
    el('Batch').hidden=true;
    el('Batch').textContent='';
    display('pick');
    if (message) error(message, old?.row);
    if (visible) {
      el('Browse').focus({preventScroll:true});
      queueMicrotask(probe);
    }
  }
  function closeConfirmation() {
    if (confirmation) {
      confirmation=null;
      window.FundsFeedbackDialogs?.revoke();
    }
  }
  function abandon() {
    reset(!task ? null : task.online ? (task.submitted ? '待核对':'已关闭') : task.parts && task.row ? '已结束' : task.rendered ? '已展示' : '已取消');
  }
  function fail(job, message) {
    if (live(job)) reset(job.online && job.submitted ? '待核对' : '未发送',message,true);
  }
  const palette = [[0,0,0],[0,0,255],[0,255,0],[0,255,255],[255,0,0],[255,0,255],[255,255,0],[255,255,255]];
  // Counteract the weaker red and blue contrast on a subsampled camera.
  // Conventional QR, machine, and ticket symbols retain the original inks.
  const gridInk=[[0,0,0],[0,30,243],[0,185,0],[0,215,243],[236,19,0],[236,49,243],[236,204,0],[236,234,243]];
  // The three-region grid is calibrated for this palette on every exposure.
  // Spatial rows maximise RGB separation. The centre has an independent
  // green stream: protect it when red/blue contrast is nearly lost.
  const coreInk=[[0,0,0],[0,60,250],[0,182,0],[0,242,250],[228,5,0],[228,65,250],[228,187,0],[228,247,250]];
  const tileInk=[[0,0,0],[0,53,248],[0,156,0],[0,209,248],[225,24,0],[225,77,248],[225,180,0],[225,233,248]];
  // Two long slots per 16, at opposite phases of a 30 Hz capture.
  // Old luminance-only readers can still collect fresh rank symbols.
  // Non-rank transfers (including a single screen) keep the old palette.
  function useGridInk(rapid, image) {
    if (!rapid || !image.fastGrid) return false;
    const slot = image.order % 16;
    return slot !== 0 && slot !== 9;
  }
  // Quantise the outer limit in CSS using one *physical* pixel per
  // module as the step. Recompute it on a monitor change or browser zoom.
  function gridPitch(job) {
    if (!job?.grid) return;
    job.ratio=window.devicePixelRatio || 1;
    const screen=el('Screen');
    screen.style.setProperty('--send-step',(job.grid/job.ratio)+'px');
    if (!job.tiles || !screen.clientWidth || !page.clientHeight) return;
    // Read layout only on resize or a new part. Reserve actual wrapped
    // controls and label, two gaps, frame, and outer padding. The same
    // physical pitch is used horizontally and vertically, even at 125%.
    const text=el('Batch'),actions=el('End').parentElement;
    // Keep the normal reservation independent of a previous compact
    // layout. Otherwise crossing a pitch boundary can oscillate on resize.
    const square=job.grid===212;
    const manual=square&&job.part&&!text.hidden&&actions;
    const buttons=Math.max(actions?.offsetHeight||0,manual?38:0);
    const avail=page.clientHeight-62-(text.offsetHeight||0)-buttons;
    const cols=job.grid===212?212:188,rows=job.grid===212?212:353;
    const width=screen.clientWidth-14;
    let pitch=Math.max(1,Math.floor(Math.min(width/cols,avail/rows)*job.ratio));
    if (square) {
      // Keep every module an integer number of physical pixels; the
      // rasterizer is bounded to eight pixels per module. On wide windows
      // only, try the text and buttons in one row directly below the code.
      pitch=Math.min(pitch,8);
      // At a 682 px content height the one-line caption fits a
      // 636 px canvas, 2 × 3 px frame, 4 px gap, 2 × 2 px container
      // insets and the actual 32 px controls. Text can grow independently.
      const frame=14;
      const large=Math.min(8,Math.floor(Math.min(width,page.clientHeight-frame-32)*job.ratio/cols));
      if (manual && large>pitch && width>=680) {
        screen.setAttribute('data-wide-footer','');
        const footer=Math.max(actions.offsetHeight,text.offsetHeight);
        const room=text.offsetWidth+actions.offsetWidth+16<=screen.clientWidth &&
          rows*large/job.ratio+frame+footer<=page.clientHeight;
        if (room) pitch=large;
        else screen.removeAttribute('data-wide-footer');
      } else screen.removeAttribute('data-wide-footer');
    }
    job.tileScale=pitch;
    screen.style.setProperty('--tile-width',(cols*pitch/job.ratio+14)+'px');
    screen.style.setProperty('--tile-height',(rows*pitch/job.ratio)+'px');
  }
  function fitVisible(job) {
    if(!job?.grid)return;
    gridPitch(job);
    // A resize can fall between two presentations. Repaint the exact
    // current order at its new integer pitch without touching the queue.
    if (job.displayed && job.rendered && job.tiles && job.grid===212 &&
        el('Code').width!==212*job.tileScale) {
      try { draw(job,job.displayed); }
      catch { fail(job,'无法显示接收码，请重试。'); }
    }
  }
  window.addEventListener('resize',()=>fitVisible(task));
  if (typeof ResizeObserver==='function') {
    const watch=new ResizeObserver(()=>{
      const job=task;
      if(!job?.tiles)return;
      if (job.layout!==4) return gridPitch(job);
      // Defer the write out of ResizeObserver. Caption and font changes
      // can otherwise invalidate the observer's own measurement.
      if (job.fitRaf!=null)return;
      job.fitRaf=requestAnimationFrame(()=>{
        job.fitRaf=null;
        if(live(job) && job.tiles && job.rendered)fitVisible(job);
      });
    });
    for (const node of [page,el('Screen'),el('Batch'),el('End').parentElement]) {
      if (node) watch.observe(node);
    }
  }
  // Native words are derived from RGBA bytes, not an assumed endianness.
  // Expand one short scanline then clone its rows in native memory. No
  // partly written buffer can reach the canvas, including on a bad symbol.
  function inkWords(colours) {
    const bytes=Uint8Array.from(colours.flatMap(rgb=>[...rgb,255]));
    return new Uint32Array(bytes.buffer);
  }
  const outerWords=inkWords(tileInk),middleWords=inkWords(coreInk);
  function paintTiles(raster,cells,scale,side=188) {
    const square=side===212,cols=square?212:188,rows=square?212:353;
    const pivot=(rows-8)/3;
    if (cells.length!==cols*rows || !(Number.isInteger(scale)&&scale>=1&&scale<=(square?8:5)))
      throw Error('无效的分区码尺寸');
    const stride=cols*scale,bytes=raster.data;
    if (bytes.byteLength!==stride*rows*scale*4) throw Error('分区码画布尺寸不匹配');
    const dst=new Uint32Array(bytes.buffer,bytes.byteOffset,bytes.byteLength/4);
    for(let y=0;y<rows;y++){
      const line=y*stride*scale;
      const ink=y>=4+pivot && y<4+2*pivot ? middleWords : outerWords;
      let at=line;
      for(let i=y*cols,end=i+cols;i<end;i++){
        const word=ink[cells[i]];
        if(word===undefined)throw Error('分区码颜色无效');
        dst[at++]=word;
        if(scale>=2)dst[at++]=word;
        if(scale>=3)dst[at++]=word;
        if(scale>=4)dst[at++]=word;
        if(scale>=5)dst[at++]=word;
        if(scale>=6)dst[at++]=word;
        if(scale>=7)dst[at++]=word;
        if(scale>=8)dst[at++]=word;
      }
      if(scale>1)dst.copyWithin(at,line,at);
      if(scale>2)dst.copyWithin(at+stride,line,line+stride*Math.min(2,scale-2));
      if(scale>4)dst.copyWithin(at+3*stride,line,line+stride*(scale-4));
    }
  }
  function draw(job, image) {
    const {side,rows=side,cells} = image;
    // FTGrid includes its own four-cell quiet zone.
    const border=image.fastGrid ? 0 : 4;
    const modules=side+border*2;
    const canvas = el('Code');
    if (!job.online && !job.computer && (job.grid!==modules || job.ratio!==(window.devicePixelRatio || 1))) {
      job.grid=modules;
      el('Screen').setAttribute('data-grid',String(job.grid));
      gridPitch(job);
    }
    // Match tiled backing pixels to the display when possible. Keep the
    // allocation bounded on very large monitors and scale by nearest neighbour.
    const scale=job.tiles ? Math.min(side===212?8:5,job.tileScale||4) : side < 100 ? 8 : 4;
    const edge=modules*scale, height=(rows+border*2)*scale;
    if (!job.raster || canvas.width!==edge || canvas.height!==height) {
      if (job.raster) job.raster.data.fill(0);
      if (canvas.width!==edge) canvas.width=edge;
      if (canvas.height!==height) canvas.height=height;
      job.ctx = canvas.getContext('2d',{alpha:false});
      job.raster = job.ctx.createImageData(edge,height);
      // paintTiles writes every pixel (including alpha and quiet margins).
      if (!job.tiles) job.raster.data.fill(255);
    }
    if(job.tiles)paintTiles(job.raster,cells,scale,side);
    else {
      const ink = useGridInk(job.rapid, image) ? gridInk : palette;
      const pixels = job.raster.data;
      const stride = edge * 4;
      for (let y=0;y<rows;y++) {
        const line = (y+border) * scale * stride;
        let offset = line + border*scale*4;
        for (let x=0;x<side;x++) {
          const rgb = ink[cells[y*side+x]];
          for (let k=0;k<scale;k++) {
            pixels[offset]=rgb[0]; pixels[offset+1]=rgb[1]; pixels[offset+2]=rgb[2]; offset+=4;
          }
        }
        for (let k=1;k<scale;k++) pixels.copyWithin(line+k*stride,line,line+stride);
      }
    }
    job.ctx.putImageData(job.raster,0,0);
    if (job.layout===4 && job.tiles) job.displayed=image;
    job.rendered = true;
  }
  // A bounded queue holds module maps, not screenshots. At a missed deadline,
  // keep the last complete screen. Never skip a packet to catch up to the clock.
  function requestFrame(job,order) {
    job.worker.postMessage({op:'frame',order,index:order%job.total,pass:Math.floor(order/job.total),
      ...(job.replay?{replay:job.replay}:{})});
  }
  function matchesGrid(job,data) {
    // Each foreground, preloaded or replayed worker owns exactly one
    // representation. A 73-cell FTS1 needs margins; FTGrid already has them.
    if (job.layout===1) {
      const side=job.frameSide;
      if ((side!==73 && side!==173) || data.side!==side || (data.rows!==undefined && data.rows!==side) ||
          data.tiles || data.dual || (side===173 ? data.fastGrid!==true : data.fastGrid) ||
          !ArrayBuffer.isView(data.cells) || data.cells.BYTES_PER_ELEMENT!==1 ||
          data.cells.length!==side*side) return false;
      for (const cell of data.cells) if (cell<0 || cell>7) return false;
      return true;
    }
    if (job.tiles) return data.tiles===true && !data.dual && data.fastGrid===true &&
      (job.layout===4 ? data.side===212 && data.rows===212 && data.cells?.length===212*212 :
         data.side===188 && data.rows===353 && data.cells?.length===188*353);
    if (data.tiles) return false;
    if (job.dual) return data.fastGrid===true && data.dual===true &&
      data.side===181 && data.rows===317 && data.cells?.length===181*317;
    return !data.dual && (data.rows===undefined || data.rows===data.side) &&
      [33,41,57,73,161,173].includes(data.side) && data.cells?.length===data.side*data.side;
  }
  function validPlan(data,layout,job,index) {
    if(job?.volumes ? !volumes.matches(job,index,data) : data.volume!==undefined)return false;
    if (layout===1) {
      const side=data.fastGrid===true ? 173 : 73;
      if (data.tiles || data.dual || (data.fastGrid && data.fastGrid!==true) ||
          (side===173 ? data.side!==side : data.rankCode || (data.side!==undefined && data.side!==side)) ||
          (data.rows!==undefined && data.rows!==side)) return false;
    }
    if(layout===4 && data.dual)return false;
    return Number.isSafeInteger(data.screens) && data.screens>0 &&
      (!data.tiles || (data.tiles===true && !data.dual && data.fastGrid===true && data.rankCode===true &&
        (layout===4 ? data.side===212 && data.rows===212 : data.side===188 && data.rows===353))) &&
      (!data.dual || (data.dual===true && data.fastGrid===true && data.rankCode===true &&
        data.side===181 && data.rows===317));
  }
  function fill(job) {
    const windowSize = Math.min(4,job.total);
    if (job.total === 1 && job.rendered) return;
    while (job.requested < job.cursor + windowSize) {
      try { requestFrame(job,job.requested++); }
      catch { return fail(job,'无法生成接收码，请重试。'); }
    }
  }
  function stopGuard(job) {
    if (job.guard) clearTimeout(job.guard.timer);
    job.guard=null;
  }
  // Only the foreground optical worker owns a guard. A staged part, online
  // ticket, hidden window or retired worker can never advance this cursor.
  function startGuard(job) {
    stopGuard(job);
    if (!job.worker || job.online || job.computer || document.hidden ||
        (job.total===1 && job.rendered)) return;
    const worker=job.worker;
    const guard=job.guard={since:performance.now(),retries:0};
    const attached=()=>job.guard===guard && job.worker===worker && task===job;
    function check() {
      if (!attached()) return;
      const now=performance.now(),elapsed=now-guard.since;
      // The panel can be temporarily suppressed without a document event.
      if (!live(job) || document.hidden) {
        guard.since=now;
        queueMicrotask(arm);
        return;
      }
      if (!job.total) {
        if (elapsed>=15000) return fail(job,'生成接收码超时，请重试。');
      } else if (elapsed>=500) {
        if (job.queue.has(job.cursor)) {
          // A queued animation callback may never run after an occlusion.
          // Paint exactly one due frame, then return to ordinary pacing.
          cancelAnimationFrame(job.raf);
          tick(job,now);
        } else {
          if (guard.retries>=3) return fail(job,'接收码生成中断，请重新选择文件。');
          guard.retries++;
          guard.since=now;
          try { requestFrame(job,job.cursor); }
          catch { return fail(job,'无法生成接收码，请重试。'); }
        }
      }
      // Let a completed paint, cancellation or worker handoff retire us.
      queueMicrotask(arm);
    }
    function arm() {
      if (attached()) guard.timer=setTimeout(check,250);
    }
    arm();
  }
  // Keep each image on screen for several camera exposures. Do not
  // catch up after a late paint by shortening the next exposure.
  // Sustained completion won over peak packet rate in fixed-device tests.
  // The sender is offline and cannot infer camera quality or receipt.
  const opticalInterval=1000/6;
  function tick(job, now) {
    job.raf=null;
    if (!live(job) || document.hidden) return;
    const refresh=now-job.lastTick;
    job.lastTick=now;
    const image=job.queue.get(job.cursor);
    if (image && now+0.75>=job.deadline) {
      const first=!job.rendered;
      // A hidden first frame has no measured CSS dimensions. Resolve the
      // square geometry synchronously in this same rendering turn, before
      // allocating the backing raster or uploading its first pixels.
      const measureFirst=first&&job.layout===4&&job.tiles&&image.side===212;
      try {
        if (measureFirst) {
          showCode(job);
          job.grid=212;
          el('Screen').setAttribute('data-grid','212');
          gridPitch(job);
        }
        draw(job,image);
      }
      catch { return fail(job,'无法显示接收码，请重试。'); }
      job.queue.delete(job.cursor++);
      if (job.guard) {
        job.guard.since=now;
        job.guard.retries=0;
        if (job.total===1) stopGuard(job);
      }
      if (first) {
        if (job.part && job.rapid && job.hashes) job.firstImage=image;
        clearTimeout(job.watchdog);
        if (!measureFirst) {
          showCode(job);
          if (job.tiles) gridPitch(job);
        }
        record(job,'展示中');
      }
      const aligned=!first && refresh>0 && refresh<=20 && now-job.deadline<refresh-0.75;
      // Keep the three channels in one complete paint, even after a delayed RAF.
      const dwell=!image.fastGrid ? opticalInterval : (job.tiles || job.dual) ? 1000/20 : job.rapid ?
        (job.cursor%4===0?2:3)*(1000/60) : 1000/15+(job.cursor%13===0?1000/60:0);
      // The RAF timestamp is the start of the rendering opportunity.
      // A stalled renderer can run it late. Do not immediately overwrite
      // the first complete grid on the next callback after that stall.
      const finished=job.tiles || (job.layout===1 && image.fastGrid) ? performance.now() : now;
      const late=finished-now>Math.min(20,refresh>0?refresh:16);
      job.deadline=(late ? finished : aligned ? job.deadline : now)+dwell;
      fill(job);
    }
    if (job.total>1) schedule(job);
  }
  function schedule(job) {
    if (job.raf!=null || document.hidden) return;
    const worker=job.worker;
    const id=requestAnimationFrame(t=>{if (job.worker===worker && job.raf===id) tick(job,t);});
    job.raf=id;
  }
  function showCode(job) {
    display(job.computer?'computer':job.online?'ticket':'playing');
    el('Code').setAttribute('aria-label',job.computer ? '本机二维码' : '用循迹小程序扫码接收文件');
    el('End').disabled=false;
    el('End').textContent=job.computer ? '返回' : '结束并返回';
    if (job.part) return showPart(job);
    if (!job.online && !job.computer) {
      el('Screen').removeAttribute('data-preparing');
      job.switching=false;
    }
    if (job.batch) {
      el('Screen').removeAttribute('data-preparing');
      el('Screen').setAttribute('data-batch',String(job.batch));
      el('Batch').hidden=false;
      el('Batch').textContent='第 '+job.batch+' / '+job.batches+' 批 · '+(job.batches>1 ? '保持对准，自动换码' : '扫码后自动合并');
    }
    if (!job.batch || job.batch===1) el('End').focus({preventScroll:true});
  }
  function opticalPayload(payload) {
    return Object.assign(payload,{layout:1,adaptive:true,tricolor:true,dataFirst:true,fastGrid:true,
      frameId:payload.frameId || crypto.getRandomValues(new Uint8Array(8))});
  }
  function startWorker(job,payload) {
    if (payload.op==='start') opticalPayload(payload);
    const worker=new Worker('/static/transfer-worker.js');
    attachWorker(job,worker);
    job.queue=new Map();
    job.cursor=job.requested=job.deadline=0;
    worker.postMessage(payload,payload.bytes?[payload.bytes]:[]);
  }
  function attachWorker(job,worker) {
    job.worker=worker;
    job.worker.onerror = job.worker.onmessageerror = () => { if (worker===job.worker && !job.revoking) fail(job,'无法生成接收码，请检查桌面版本。'); };
    if (!job.online && !job.computer) startGuard(job);
    else job.watchdog = setTimeout(()=>{
      if (job.worker===worker) fail(job,'生成接收码超时，请重试。');
    },15000);
    job.worker.onmessage = ({data}) => {
      if (!live(job) || job.worker!==worker || job.revoking) return;
      if (data.op === 'error') return fail(job,'无法生成接收码，请重新选择文件。');
      if (data.op === 'plan') {
        if (job.total) return;
        if (!validPlan(data,job.layout,job,job.part))
          return fail(job,'接收码生成失败，请重试。');
        if (job.guard) job.guard.since=performance.now();
        Object.assign(job,{wire:data.wire,total:data.screens,rapid:!!data.rankCode,tiles:!!data.tiles,dual:!!data.dual});
        job.frameSide=data.fastGrid ? data.side : 73;
        if (data.adaptive) job.adaptive=true;
        fill(job);
      } else if (job.online || job.computer) {
        clearTimeout(job.watchdog);
        draw(job,data);
        job.worker.terminate();
        showCode(job);
        if(job.computer)return;
        record(job,'待领取');
        checkExpiry(job);
        if (live(job)) job.timer=setInterval(()=>checkExpiry(job),1000);
      } else {
        // A retried order may return twice. Keep only the first complete
        // grid in the outstanding window, never an obsolete or detached one.
        if (data.op!=='grid' || (data.replay||0)!==(job.replay||0) || !Number.isSafeInteger(data.order) ||
            data.order<job.cursor || data.order>=job.requested || job.queue.has(data.order) ||
            !matchesGrid(job,data)) return;
        job.queue.set(data.order,data);
        schedule(job);
      }
    };

  }
  function checkExpiry(job) {
    if (!live(job)) return;
    const left=Math.ceil((job.expiresAt-Date.now())/1000);
    if (left<=0) return reset(job.batch?'确认超时，请核对手机':'已过期');
  }
  function showTicket(job, result) {
    clearInterval(job.timer);
    clearTimeout(job.watchdog);
    job.worker?.terminate();
    job.batch=result.batch;
    job.batches=result.batches;
    job.expiresAt=result.expiresAt;
    startWorker(job,{op:'ticket',ticket:result.ticket,profile:computer?.text});
  }
  async function poll(job) {
    if (!live(job) || !job.online) return;
    let result;
    try {result=await bridge.status();} catch { /* A failed poll is not evidence of delivery. */ }
    if (!live(job) || !job.online) return;
    if (job.revoking) return;
    if (job.batch && result?.ok && result.state==='confirmed' && result.batch===job.batches) {
      return reset('手机已确认');
    }
    if (result?.state==='gone' && !result.ok) return fail(job,result.message || '下一批未发出，请重新发送同一文件。');
    if (job.batch && result?.ok && result.batch===job.batch+1) {
      // The prior code has been consumed. Keep the same layout while waiting
      // for the next receipt, and retire its timer before a slow upload.
      clearInterval(job.timer);
      el('Screen').setAttribute('data-preparing','');
      el('Batch').textContent='第 '+result.batch+' / '+result.batches+' 批 · 请继续对准屏幕';
      if (result.state==='ready' && result.ticket) showTicket(job,result);
    }
    if (result?.ok && result.state === 'sending' && phase === 'uploading') {
      if (result.batch) el('Notice').textContent='第 '+result.batch+' / '+result.batches+' 批 · '+(result.compressing?'正在分片压缩…':'正在上传…');
      else if (result.compressing) el('Notice').textContent='正在准备文件…';
      else el('Notice').textContent='正在上传至循迹中转服务…';
      const percent=Math.min(99,Math.floor(100*result.received/(result.wireSize||selection.size)));
      if (Number.isFinite(percent)) {
        el('Upload').querySelector('progress').value=percent;
        el('Upload').querySelector('output').textContent=percent+'%';
      }
    }
    if (result?.ok && result.state === 'receiving' && job.row?.status === '待领取') {
      record(job,'领取中');
      if (job.batch) el('Batch').textContent='第 '+job.batch+' / '+job.batches+' 批 · 等待手机校验确认';
    }
    if (result?.ok && result.state === 'gone' && !job.revoking) return reset(Date.now()>=job.expiresAt?'已过期':job.batch?'请核对手机':'领取码已失效');
    job.poll=setTimeout(()=>poll(job),phase==='uploading'?350:job.batch ? (result?.state==='sending'?400:result?.state==='receiving'?650:1400) : 1800);
  }
  // Keep the selected File and per-part digests. Release the temporary
  // whole-file buffer before creating any display workers.
  const hex = bytes => Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
  const sha256 = async bytes => new Uint8Array(await crypto.subtle.digest('SHA-256',bytes));
  // Foreground reads happen before a worker exists. Bound the wait and
  // retire late reads without handing data to a cancelled or newer job.
  // A staged slice has its own independent timer in prepareNext().
  function readSource(job,blob,ms) {
    return new Promise((resolve,reject)=>{
      let done=false,timer;
      function finish(err,buffer) {
        if(done) {
          if(buffer?.byteLength) new Uint8Array(buffer).fill(0);
          return;
        }
        done=true;
        clearTimeout(timer);
        job.readers.delete(cancel);
        if(!job.readers.size)job.cancelRead=null;
        if(err)reject(err); else resolve(buffer);
      }
      const cancel=()=>finish(Error('读取已终止'));
      // Packing can have more than one isolated File.slice read in flight.
      // Retire all readers on rebind and scrub any late byte buffers.
      if(!job.readers)job.readers=new Set();
      job.readers.add(cancel);
      job.cancelRead=()=>{for(const abort of job.readers)abort();};
      timer=setTimeout(cancel,ms);
      try { blob.arrayBuffer().then(bytes=>finish(null,bytes),cancel); }
      catch { cancel(); }
    });
  }
  async function startParts(job, bytes, name, file) {
    job.source=file;
    job.parts=Math.ceil(bytes.byteLength/partSize);
    job.partIds=Array.from({length:job.parts},()=>crypto.getRandomValues(new Uint8Array(8)));
    job.title=encoder.encode(name);
    el('Notice').textContent=job.archive ? '正在校验文件…' : '共 '+job.parts+' 片 · 正在准备第 1 片，请留意手机提示';
    const session=hex(crypto.getRandomValues(new Uint8Array(8)));
    // Keep the snapshot hash and two bounded slice lanes in flight. Verify
    // the first independent File read while the remaining hashes complete.
    // No renderer starts until both identities and all slices are confirmed.
    const parts=new Array(job.parts);
    let failed=false,first,verified=0;
    async function hashes(lane){
      for(let i=lane;i<job.parts;i+=2){
        if(failed || !live(job))return;
        const offset=i*partSize;
        const digest=await sha256(new Uint8Array(bytes,offset,Math.min(partSize,bytes.byteLength-offset)));
        if(failed || !live(job)){digest.fill(0);return;}
        parts[i]=digest;
        verified++;
      }
    }
    async function checkFirst(){
      const slice=new Uint8Array(await readSource(job,file.slice(0,partSize),15000));
      try {
        if(failed || !live(job))return;
        if(slice.length!==partSize)throw Error('文件已更改，请重新选择。');
        const hash=await sha256(slice);
        if(!failed && live(job))first={slice,hash};
      } finally {if(!first)slice.fill(0);}
    }
    try {
      const [digest]=await Promise.all([sha256(bytes),hashes(0),hashes(1),checkFirst()]);
      if (!live(job)) return;
      if (!first || verified!==job.parts)throw Error('文件校验中断。');
      job.prefix='FTB4-'+session+'-'+hex(digest)+'-'+bytes.byteLength.toString(16).padStart(8,'0')+'.part';
      job.hashes=parts;
    } finally {
      failed=job.hashes!==parts;
      new Uint8Array(bytes).fill(0);bytes=null;
      if(failed){
        job.cancelRead?.();
        first?.slice.fill(0);
        for(const h of parts)h?.fill(0);
      }
    }
    if(job.archive){
      if(!volumes){first.slice.fill(0);throw Error('请更新桌面端。');}
      // 0.2.1 loads the FT8 planner before this controller. A declared
      // archive host must never silently fall back after a planning error.
      let staged=first;
      first=null;
      try{
        el('Notice').textContent='正在压缩…';
        const plan=await volumes.plan(job,async i=>{
          const initial=staged;staged=null;
          return partPayload(job,i,null,initial);
        },()=>live(job),(done,total)=>{
          if(live(job))el('Notice').textContent='正在压缩 '+Math.floor(100*done/total)+'%';
        },blob=>readSource(job,blob,15000));
        if(!live(job))return;
        job.volumes=plan.volumes;
        job.parts=plan.volumes.length;
        job.encodedSize=plan.total;
        job.partIds=job.volumes.map(()=>crypto.getRandomValues(new Uint8Array(8)));
        el('Notice').textContent='压缩后 '+fmt(plan.total)+' · 共 '+job.parts+' 片';
        return playPart(job,1);
      }finally{staged?.slice.fill(0);}
    }
    return playPart(job,1,first);
  }
  async function playPart(job,index,initial) {
    if (!live(job) || job.switching || index<1 || index>job.parts) return;
    job.switching=true;
    el('PrevPart').disabled=el('NextPart').disabled=true;
    const pending=index<job.part?job.previousPart:job.nextPart;
    if (pending?.index===index) {
      // The existing stage owns a single deadline and settles on success,
      // cancellation, timeout or fault. Never start a second job for it.
      const visibility=job.visibility;
      if (pending.done && !pending.ready) await pending.done;
      if (!live(job)) return;
      if (pending.ready && (job.nextPart===pending || job.previousPart===pending)) {
        if (!document.hidden && visibility===job.visibility) return showPrepared(job,pending);
      } else {
        // The current worker and canvas never stopped. Retry only on a new tap.
        el('Batch').textContent='第 '+job.part+' / '+job.parts+' 片 · 下一片准备失败，请重试';
      }
      job.switching=false;
      el('PrevPart').disabled=job.part===1;
      el('NextPart').disabled=false;
      return;
    }
    discardNext(job);
    parkCurrent(job,index);
    stopFrames(job);
    job.part=index;
    el('Screen').setAttribute('data-preparing','');
    el('Batch').textContent=job.volumes&&job.parts===1?'正在生成动态码…':'正在准备第 '+index+' / '+job.parts+' 片';
    el('Code').width=el('Code').height=1;
    const payload=await partPayload(job,index,null,initial);
    if (payload && live(job)) startWorker(job,payload);
  }
  async function partPayload(job,index,pending,initial) {
    if(job.volumes){
      const ready=await volumes.payload(job,index,()=>live(job)&&(!pending||job.nextPart===pending),
        blob=>readSource(job,blob,15000));
      return {...ready,profile:computer?.bytes.slice()};
    }
    const offset=(index-1)*partSize;
    const source=job.source;
    const size=Math.min(partSize,source.size-offset);
    const region=initial ? null : source.slice(offset,offset+size);
    const slice=initial?.slice || new Uint8Array(await (pending?region.arrayBuffer():readSource(job,region,15000)));
    let payload;
    try {
      if(!live(job) || (pending && job.nextPart!==pending))return;
      if(slice.length!==size)throw Error('文件已更改，请重新选择。');
      const hash=initial ? initial.hash : await sha256(slice);
      if(!live(job) || (pending && job.nextPart!==pending))return;
      if(!hash.every((b,i)=>b===job.hashes[index-1][i]))throw Error('文件已更改，请重新选择。');
      const title=job.title;
      payload=new Uint8Array(1+title.length+hash.length+slice.length);
      payload[0]=title.length;
      payload.set(title,1);
      payload.set(hash,1+title.length);
      payload.set(slice,1+title.length+hash.length);
    } finally {slice.fill(0);}
    // Keep the exact same plan and identity on back/next, even if staging was interrupted.
    return {op:'start',name:job.prefix+index,frameId:job.partIds[index-1].slice(),prewarm:index>1,bytes:payload.buffer,profile:computer?.bytes.slice()};
  }
  // Only the next part may be staged. It has its own encoder, frame id and
  // bounded queue. No callback on this path can paint or switch the screen.
  async function prepareNext(job) {
    if (!job.adaptive || job.part>=job.parts || job.nextPart || !live(job)) return;
    const index=job.part+1;
    const next=job.nextPart={index,queue:new Map()};
    next.done=new Promise(resolve=>{next.settled=resolve;});
    const current=()=>live(job) && job.nextPart===next && job.part+1===index;
    const abort=()=>{if(job.nextPart===next)discardNext(job);};
    try {
      next.timer=setTimeout(abort,15000);
      const payload=await partPayload(job,index,next);
      if(!payload || !current())return abort();
      const worker=next.worker=new Worker('/static/transfer-worker.js');
      worker.onerror=worker.onmessageerror=abort;
      worker.onmessage=({data})=>{
        if(!current())return;
        if(!data)return abort();
        if(data.op==='plan' && data.adaptive && validPlan(data,job.layout,job,index) && !next.total) {
          next.total=data.screens;
          next.rapid=!!data.rankCode;
          next.layout=job.layout;
          next.frameSide=data.fastGrid ? data.side : 73;
          next.tiles=!!data.tiles;
          next.dual=!!data.dual;
          next.wire=data.wire;
          next.requested=Math.min(4,next.total);
          try {
            for(let order=0;order<next.requested;order++)
              worker.postMessage({op:'frame',order,index:order,pass:0});
          } catch {abort();}
        } else if(data.op==='grid' && (data.replay===undefined || data.replay===0) &&
                  data.order===next.queue.size && data.order<next.requested &&
                  (next.tiles || next.dual || data.side===73 || data.fastGrid && data.side===173) && matchesGrid(next,data)) {
          // A bad staged image must not displace the visible worker.
          if(!ArrayBuffer.isView(data.cells) || data.cells.BYTES_PER_ELEMENT!==1)return abort();
          for(let i=0;i<data.cells.length;i++)if(data.cells[i]>7 || data.cells[i]<0)return abort();
          next.queue.set(data.order,data);
          // A checked first grid is sufficient for a manual handoff.
          // Remaining requested orders follow the same worker and queue,
          // under the foreground watchdog once promoted.
          if (next.queue.size===1){
            clearTimeout(next.timer);
            next.ready=true;
            next.settled();
          }
        } else abort();
      };
      worker.postMessage(opticalPayload({...payload,prewarm:true}),[payload.bytes]);
    } catch {abort();}
  }
  function showPrepared(job,next) {
    if(job.previousPart===next){
      job.previousPart=null;
      discardNext(job);
    }else job.nextPart=null;
    parkCurrent(job,next.index);
    retireFrames(job,job.tiles && next.tiles);
    Object.assign(job,{part:next.index,frameSide:next.frameSide,replay:next.replay||0,queue:next.queue,wire:next.wire,rapid:next.rapid,tiles:next.tiles,dual:next.dual,total:next.total,requested:next.requested,
      cursor:0,deadline:0,lastTick:0});
    attachWorker(job,next.worker);
    // Draw the complete first frame in the same task as the user's click.
    // Leave showPart's double-click guard in force without delaying paint.
    tick(job,performance.now());
    if (!job.rendered) schedule(job);
  }
  function showPart(job) {
    void prepareNext(job);
    const last=job.part===job.parts;
    el('Screen').removeAttribute('data-preparing');
    el('Screen').setAttribute('data-part',String(job.part));
    el('Batch').hidden=false;
    const one=job.volumes && job.parts===1;
    el('Batch').textContent=one ? fmt(job.encodedSize)+' · 持续对准，手机保存成功后点「传输完成」' :
      '第 '+job.part+' / '+job.parts+' 片 · '+(last
      ? '请确认手机已合并文件，再点「传输完成」'
      : '手机提示本片接收成功后，再点「下一片」');
    el('PrevPart').hidden=!!one;
    el('NextPart').hidden=false;
    el('NextPart').textContent=last?'传输完成':'下一片';
    const unlock=()=>{
      if (!live(job)) return;
      job.switching=false;
      el('PrevPart').disabled=job.part===1;
      el('NextPart').disabled=false;
      el('NextPart').focus({preventScroll:true});
    };
    // Don't let a double click on Next accept another part or the final action.
    const delay=(job.unlockAt || 0)-performance.now();
    if (delay>0) job.unlockTimer=setTimeout(unlock,delay);
    else unlock();
  }
  async function changePart(delta,event) {
    const job=task;
    if (!job?.part || !live(job) || phase!=='playing' || job.switching || confirmation || event.detail>1) return;
    if (delta===1 && job.part===job.parts) {
      const owner=confirmation={generation};
      let done=false;
      try {
        done=await window.FundsFeedbackDialogs.confirm({
          title:job.volumes&&job.parts===1?'手机已保存文件吗？':'手机已合并文件吗？',message:'请先在手机上确认能看到完整文件。电脑只会记录本次手动完成。',
          accept:'手动完成'
        });
      } finally {
        if (confirmation===owner) confirmation=null;
      }
      if (done===true && live(job) && generation===owner.generation) reset('手动完成');
      return;
    }
    job.unlockAt=performance.now()+480;
    try { await playPart(job,job.part+delta); }
    catch { if (live(job)) fail(job,'无法生成当前分片，请重新选择文件。'); }
  }
  async function send() {
    if (!visible || phase !== 'review' || !selection || el('Now').disabled || task) return;
    const route = selectedRoute();
    if (route==='failed') return probe();
    const {file,name,size} = selection;
    const job=task={layout:1,archive,online:route==='online' && navigator.onLine!==false};
    ++revision;
    display('preparing');
    el('Notice').textContent='正在准备文件…';
    try {
      let bytes=await readSource(job,file,45000);
      if (!live(job)){new Uint8Array(bytes).fill(0);return;}
      if (bytes.byteLength !== size) return fail(job,'文件已更改，请重新选择。');
      if (navigator.onLine===false) job.online=false;
      if (job.online) {
        display('uploading');
        el('Upload').querySelector('progress').removeAttribute('value');
        el('Upload').querySelector('output').textContent='';
        el('Notice').textContent='正在上传至循迹中转服务…';
        job.submitted=true;
        const sending=bridge.send({name,bytes});
        job.poll=setTimeout(()=>poll(job),350);
        const result=await sending;
        if (!live(job)) return;
        if (result.ok===true) {
          showTicket(job,result);
          return;
        }
        if (!canFallback(result)) {
          job.submitted=result.code==='UNKNOWN';
          return fail(job,result.message || '联网发送未完成，请核对接收情况。');
        }
        // Only a failed preflight known to precede the POST can fall back.
        clearTimeout(job.poll);
        job.online=false;
        job.submitted=false;
        setRoute('offline',result.message);
        display('preparing');
      }
      if (size>opticalLimit) {
        const pending=startParts(job,bytes,name,file);
        bytes=null;
        return await pending;
      }
      el('Notice').textContent='正在生成动态码…';
      startWorker(job,{op:'start',bytes,name,profile:computer?.bytes.slice()});
    } catch {
      if (!live(job)) return;
      fail(job,job.submitted ? '发送结果未确认，请先核对手机。' : '无法读取文件，请重新选择。');
    }
  }
  async function end() {
    const job=task;
    if (!job || job.revoking) return;
    if (!job.online) return abandon();
    job.revoking=true;
    // Remove the bearer code from view before waiting for the server.
    el('Code').width=el('Code').height=1;
    el('End').disabled=true;
    el('End').textContent='正在结束…';
    let result;
    try {result=await bridge.revoke();} catch {}
    if (!live(job)) return;
    if (result?.ok && result.revoked===true) reset('已撤回');
    else if (result?.ok && result.state==='gone') reset('领取码已失效');
    else reset('待核对','未能确认撤回，领取码在过期前仍可能有效。');
  }
  function rejectChoice(message) {
    reset(null,message);
  }
  function choose(files) {
    if (files?.length === 1) select(files[0]);
    else if (files?.length) rejectChoice('每次请选择一个文件。');
  }
  function invalidatePicker() {
    // A native picker may finish after navigation. Replace the input and
    // retire its handler so the old FileList cannot reach the next case.
    const old=el('Picker'), fresh=old.cloneNode(false);
    old.onchange=null;
    old.value='';
    old.replaceWith(fresh);
    const token=++pickerGeneration;
    fresh.onchange=()=>{
      if (token===pickerGeneration && visible && free()) choose(fresh.files);
      fresh.value='';
    };
  }
  invalidatePicker();
  el('Browse').onclick=()=>{invalidatePicker();el('Picker').click();};
  el('Computer').onclick=()=>{
    if (!visible || phase!=='pick' || !computer) return;
    const job=task={computer:true};
    display('computer');
    el('End').textContent='返回';
    el('End').disabled=false;
    try {startWorker(job,{op:'computer',profile:computer.text});}
    catch { fail(job,'无法生成本机二维码。'); }
  };
  // Only a bundled, reviewed mini-program image can enable the WeChat
  // scan walkthrough. Otherwise the search path has no unscannable target.
  const entry = el('MiniCode');
  if (entry.getAttribute('src')==='/static/transfer-mini-code.jpg') {
    entry.decode().then(()=>{
      if (entry.naturalWidth < 280 || entry.naturalHeight!==entry.naturalWidth) return;
      el('Guide').classList.add('has-code');
      el('Instruction').textContent='微信扫一扫，打开循迹';
    }).catch(()=>{});
  }
  el('Now').onclick=send;
  el('Cancel').onclick=abandon;
  el('End').onclick=end;
  el('PrevPart').onclick=event=>changePart(-1,event);
  el('NextPart').onclick=event=>changePart(1,event);
  el('Remove').onclick=()=>{ if (phase==='review') abandon(); };
  page.addEventListener('keydown',event=>{
    if (event.defaultPrevented) return;
    if (task?.part && event.repeat && (event.key==='Enter' || event.key===' ')) {
      event.preventDefault();
      return;
    }
    if (event.key==='Escape' && !el('Screen').hidden) void end();
    else if (event.key==='Escape' && phase==='review') abandon();
  });
  for (const type of ['dragenter','dragleave','dragover','drop']) page.addEventListener(type,event=>{
    if (!event.dataTransfer?.types.includes('Files') && type!=='dragleave') return;
    event.preventDefault();
    if (!free() || !visible) return;
    event.stopPropagation();
    if (type==='dragenter') {dragDepth++;page.querySelector('.send-drag').hidden=false;}
    if (type==='dragleave' && --dragDepth<=0) resetDrag();
    if (type==='dragover') event.dataTransfer.dropEffect='copy';
    if (type==='drop') {resetDrag();choose(event.dataTransfer.files);}
  });
  document.addEventListener('visibilitychange',()=>{
    if (!task || task.online || task.computer) return;
    if (document.hidden) {
      task.visibility=(task.visibility||0)+1;
      stopGuard(task);
      cancelAnimationFrame(task.raf);
      task.raf=null;
    } else {
      startGuard(task);
      task.deadline=performance.now();
      task.lastTick=undefined;
      if (task.total && (task.total>1 || !task.rendered)) schedule(task);
    }
  });
  for (const event of ['online','offline']) window.addEventListener(event,probe);
  window.addEventListener('pagehide',()=>{ visible=false; abandon(); ledger.length=0; history(); });
  window.FundsFileTransfer=Object.freeze({
    revoke() {
      generation++;
      closeConfirmation();
      abandon();
      if (visible) queueMicrotask(init);
      ledger.length=0;
      history();
    }
  });
  nav.registerPage('transfer',{element:page,shown(active){
    if (active===visible) return;
    visible=active;
    generation++;
    if (!active) {closeConfirmation();computer=null;pendingProfile=false;abandon();}
    else {display('pick');history();queueMicrotask(()=>{if(visible){probe();init();}});}
  }});
})();
