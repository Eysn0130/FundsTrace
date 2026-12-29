'use strict';
// Only for source postings for which both native account sides are absent.
// Read the registered sources of this observation, then its verified cells.
// Do not open a made-up account context or offer any financial action.
window.openLabOriginal=function({row,id,context,revision,resolution,digest,valid,verify,recheck}) {
  const make=(parent,tag,text)=>{
    const node=document.createElement(tag);
    if (text!=null) node.textContent=text;
    parent.append(node);
    return node;
  };
  const dialog=make(document.body,'dialog');
  dialog.id='labOriginal';
  dialog.setAttribute('aria-labelledby','labOriginalTitle');
  make(dialog,'style',`
    #labOriginal{inset:0;margin:auto;width:min(42rem,94vw);max-height:92dvh;
      padding:0;overflow:auto;overscroll-behavior:contain;border:1px solid var(--border);
      border-radius:var(--dialog-radius);background:var(--surface);color:var(--text-primary);
      font:inherit;font-size:15px;line-height:1.55;overflow-wrap:anywhere}
    #labOriginal::backdrop{background:rgb(0 0 0 / .54);overscroll-behavior:contain}
    #labOriginal :is(header,footer){display:flex;flex-wrap:wrap;align-items:center;
      justify-content:space-between;gap:8px;padding:12px 16px;background:var(--surface-raised)}
    #labOriginal header{position:sticky;top:0}
    #labOriginal :focus-visible{outline:2px solid var(--accent);outline-offset:2px}
    #labOriginal h2{font-size:17px;margin:0}
    #labOriginal .btn{min-height:36px}
    #labOriginal :is(p,dl,details){margin:12px 16px;white-space:pre-wrap;user-select:text}
    #labOriginal dl{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2fr)}
    #labOriginal :is(dt,dd){margin:0;border-block-start:1px solid var(--border);padding:6px 8px}
    #labOriginal dt{font-weight:600}
  `);
  const head=make(dialog,'header');
  make(head,'h2','方向未知 · 来源观察 '+id).id='labOriginalTitle';
  const button=(root,label,action)=>{
    const b=make(root,'button',label);
    b.type='button';b.className='btn small';b.onclick=action;
    return b;
  };
  button(head,'关闭',finish).autofocus=true;
  const info=row.source_ledger;
  const effect=info.economic_effect==='unknown'?'资金影响未知':
    info.economic_effect==='no_movement'?'无资金变动':info.economic_effect;
  make(dialog,'p',moneyLabel(row.amount,row.currency)+' · '+effect);
  const status=make(dialog,'p');
  status.setAttribute('role','status');
  const body=make(dialog,'div'), foot=make(dialog,'footer');
  const previous=button(foot,'上一原行',()=>show(position-1));
  const next=button(foot,'下一原行',()=>show(position+1));
  const sources=[];
  let position=0, closed=false, controller;
  function finish() {
    if (closed) return;
    closed=true;
    controller?.abort();
    if (dialog.open) dialog.close();
    dialog.remove();
  }
  function live(signal) {
    if (closed || signal.aborted) return false;
    if (dialog.open && dialog.isConnected && valid()) return true;
    finish();return false;
  }
  async function manifest(signal) {
    const seen=new Set();
    let count;
    for (let page=1;;page++) {
      const path='/api/v1/cases/'+encodeURIComponent(context.caseId)+'/flows/'+id+'/sources';
      const value=await api(path+'?page='+page+'&page_size=50',{signal});
      if (!live(signal)) return;
      count??=value.total;
      if (value.case_id!==String(context.caseId) || value.flow_id!==id ||
          !Number.isSafeInteger(count) || count<=0 || count!==value.total ||
          value.page!==page || value.page_size!==50 || !Array.isArray(value.items) ||
          value.items.length!==Math.min(50,count-50*(page-1))) throw Error('来源文件清单不完整');
      // A group can cite siblings. Keep only this observation's registrations.
      for (const source of value.items) {
        if (source.observation_flow_id!==id) continue;
        if (source.observation_amount!==row.amount || source.observation_currency!==row.currency ||
            !Number.isSafeInteger(source.source_row) || source.source_row<1 ||
            !Number.isSafeInteger(source.member_row) || source.member_row<1 ||
            typeof source.source_id!=='string' || !/^[0-9a-f]{12,32}$/.test(source.source_id) ||
            typeof source.sha256!=='string' || !/^[0-9a-f]{64}$/.test(source.sha256))
          throw Error('来源文件或观察不一致');
        const key=source.source_id+'/'+source.source_row;
        if (seen.has(key)) throw Error('来源位置重复');
        seen.add(key);sources.push(source);
      }
      if (page*50>=count) break;
    }
    if (!sources.length) throw Error('这条来源观察没有可核对的登记位置');
  }
  // The link disposition (imported or duplicate) and the original
  // journal's disposition (which may be unresolved) have distinct meanings.
  async function checkJournal(source,value,signal) {
    let count,matches=0;
    const base='/api/v1/cases/'+encodeURIComponent(context.caseId)+'/imports/'+source.source_id+'/records?';
    for (let page=1;;page++) {
      const query=new URLSearchParams({page,page_size:50,member_path:source.member_path,
        source_row:source.member_row});
      const result=await api(base+query,{signal});
      if (!live(signal)) return;
      count??=result.total;
      if (result.case_id!==String(context.caseId) || result.source_id!==source.source_id ||
          !Number.isSafeInteger(count) || count<=0 || result.total!==count ||
          result.page!==page || result.page_size!==50 || !Array.isArray(result.items) ||
          result.items.length!==Math.min(50,count-(page-1)*50)) throw Error('原行清单不完整');
      for (const entry of result.items) {
        if (entry.record_no!==value.record_no) continue;
        if (entry.flow_id!==id || entry.source_row!==value.source_row ||
            entry.member_path!==value.member_path || entry.disposition!==value.disposition)
          throw Error('原行登记与来源观察不一致');
        matches++;
      }
      if (page*50>=count) break;
    }
    if (matches!==1) throw Error('原行登记不唯一');
  }
  async function show(index) {
    controller?.abort();
    controller=new AbortController();
    const {signal}=controller;
    if (!live(signal)) return;
    previous.disabled=next.disabled=true;
    body.replaceChildren();
    status.textContent='正在核对原行…';
    dialog.scrollTop=0;
    try {
      if (!sources.length) await manifest(signal);
      if (!live(signal)) return;
      position=index;
      const source=sources[index];
      if (!source?.source_available) throw Error('原件当前不可用');
      const query=new URLSearchParams({case_id:context.caseId,canvas_id:context.canvasId||0,
        case_generation:context.generation,canvas_generation:context.canvasGeneration,
        analysis_revision:revision,resolution_revision:resolution??'',membership_digest:digest,
        source_id:source.source_id,record_no:source.source_row});
      function registered(response) {
        verify(response,true);
        if (response.case_generation!==context.generation || response.canvas_generation!==context.canvasGeneration ||
            response.flow_id!==id || response.record_no!==source.source_row ||
            response.source_row!==source.member_row || (response.sheet??'')!==(source.sheet??'') ||
            !['imported','duplicate'].includes(source.disposition) ||
            ['source_id','sha256','filename','member_path','parser_version'].some(
              k=>typeof response[k]!=='string' || response[k]!==source[k]))
          throw Error('来源原行或文件已变更');
      }
      const path='/lab/unoriented/'+id;
      const claim=await api(path+'/bind?'+query,{method:'POST',signal});
      if (!live(signal)) return;
      registered(claim);
      if (typeof claim.read_id!=='string' || !/^[0-9a-f]{32}$/.test(claim.read_id))
        throw Error('原行读取未绑定');
      const value=await api(path+'?'+query,{signal,headers:{'X-Canvas-Original':claim.read_id}});
      if (!live(signal)) return;
      registered(value);
      if (claim.disposition!==value.disposition ||
          !Array.isArray(value.cells) || !value.cells.length || value.cells.length!==value.column_count ||
          value.cells.some((c,i)=>!Number.isSafeInteger(c.column) || c.column<1 ||
            (i>0 && c.column<=value.cells[i-1].column) ||
            typeof c.header!=='string' || typeof c.value!=='string'))
        throw Error('来源原行或文件已变更');
      await checkJournal(source,value,signal);
      if (!live(signal)) return;
      await recheck(signal);
      if (!live(signal)) return;
      const stage=document.createDocumentFragment();
      const article=make(stage,'article');
      make(article,'p',value.filename+' · '+(value.sheet||value.member_path)+' · 原行 '+value.source_row);
      const dl=make(article,'dl');
      for (const c of value.cells) {
        const dt=make(dl,'dt',c.header||'第 '+c.column+' 列');
        dt.title='第 '+c.column+' 列';
        const dd=make(dl,'dd',c.value||'—');
        if (!c.value) dd.setAttribute('aria-label','空白');
      }
      const detail=make(article,'details');
      make(detail,'summary','文件与位置');
      make(detail,'p',[source.member_path,'记录 '+source.source_row,source.source_id,
        '来源登记 '+source.disposition,'原行处置 '+value.disposition,
        source.parser_version,'SHA-256 '+source.sha256].join('\n'));
      body.replaceChildren(stage);
      status.textContent='已核对原件 · '+(index+1)+' / '+sources.length;
    } catch(error) {
      if (live(signal)) status.textContent=error.message+' · 请关闭后重新打开';
    } finally {
      if (live(signal) && sources.length>1) {
        previous.disabled=index===0;
        next.disabled=index===sources.length-1;
      }
    }
  }
  dialog.addEventListener('cancel',event=>{event.preventDefault();finish();});
  dialog.addEventListener('close',finish);
  dialog.showModal();
  void show(0);
  return {close:finish};
};
