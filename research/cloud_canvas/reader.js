'use strict';
// Opt-in on the synthetic workbench. The application still owns the snapshot,
// POST, conflict check, job lifetime and final download. Append a fixed script
// to the checked file. Never put a record or URL into executable source.
(()=>{
  const formats=document.querySelector('#exportActions .export-formats');
  if (!formats) return;
  const label=document.createElement('label'),option=document.createElement('input');
  option.type='checkbox';
  option.id='labReaderChoice';
  label.append(option,' HTML 附加查找、逐条阅读与分区看图');
  formats.after(label);
  const refresh=()=>{label.hidden=!formats.querySelector('input[value=html]').checked;};
  formats.addEventListener('change',refresh);
  new MutationObserver(refresh).observe(formats.closest('dialog'),{attributeFilter:['open']});
  refresh();

  const fetch=window.fetch;
  window.fetch=async function(input,options) {
    const request=input instanceof Request?input:null;
    const enhance=option.checked && (options?.method || request?.method)==='POST' &&
      new URL(request?.url || input,location.href).href===location.origin+'/api/export/graph.html';
    const res=await fetch.apply(this,arguments);
    if (!enhance || !res.ok || res.redirected ||
        !/^text\/html\b/i.test(res.headers.get('content-type') || '')) return res;
    const original=res.blob.bind(res);
    Object.defineProperty(res,'blob',{configurable:true,value:async()=>{
      const file=await original(), suffix='</body></html>';
      if (await file.slice(-suffix.length).text()!==suffix) throw Error('无法附加离线查找，请重新导出');
      const script='<'+'script id="canvasReader">('+offlineReader.toString()+')('+
        window.createCanvasAppendix.toString()+','+window.createCanvasAtlas.toString()+');<'+'/script>';
      return new Blob([file.slice(0,-suffix.length),script,suffix],{type:file.type});
    }});
    return res;
  };

  // Self-contained offline code. Only the original graph and DATA are used.
  function offlineReader(installAppendix,installAtlas) {
    const graph=window.__g, data=window.DATA;
    if (!graph || window.G6?.version!=='4.8.19' || !data) return;
    const make=(tag,text,parent)=>{
      const el=document.createElement(tag);
      if (text!=null) el.textContent=text;
      parent.append(el);
      return el;
    };
    function button(parent,text,action) {
      const el=make('button',text,parent);
      el.type='button';
      el.addEventListener('click',action);
      return el;
    }
    const css=make('style',null,document.head);
    css.textContent=[
      '#readGraph,#graphReader button,#graphReader input{font:inherit;color:inherit;border:1px solid #566479;border-radius:6px;background:#273242;padding:5px 10px;min-height:34px;box-sizing:border-box}',
      '#readGraph,#graphReader button{cursor:pointer}',
      '#graphReader button:disabled{opacity:.55;cursor:default}',
      '#graphReader button:hover:enabled,#readGraph:hover{background:#384b61}',
      '#graphReader :focus-visible,#readGraph:focus-visible{outline:2px solid #81c8ff;outline-offset:2px}',
      '#graphReader{position:fixed;z-index:12;right:0;bottom:0;width:min(400px,100vw);background:#171e29;color:#eff5fe;border-left:1px solid #3b4759;display:flex;flex-direction:column;font-size:14px;line-height:1.55;box-sizing:border-box;padding:12px;overflow:auto;gap:9px}',
      '#graphReader[hidden]{display:none}',
      '#graphReader header,#graphReader nav{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px}',
      '#graphReader strong{font-size:16px}',
      '#graphReader input{width:100%;background:#101720;min-height:38px}',
      '#graphReader input::placeholder{color:#b7c9df}',
      '#graphReader ol{list-style:none;margin:0;padding:0 6px 0 0;flex:1;min-height:120px;overflow:auto;overscroll-behavior:contain}',
      '#graphReader li{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:3px 8px;align-items:center;white-space:pre-wrap;overflow-wrap:anywhere;border-top:1px solid #394659;padding:10px;line-height:1.55}',
      '#graphReader li>div,#graphReader li>details{grid-column:1/-1;min-width:0;font-variant-numeric:tabular-nums}',
      '#graphReader li>div:first-child{white-space:normal;grid-area:1/1;color:#a4d3ff;font-weight:600}',
      '#graphReader li>button{grid-area:1/2}',
      '#graphReader li[aria-current]{background:#20354d;box-shadow:inset 3px 0 #74bdfa}',
      '#graphReader>output{min-height:1.55em}',
      '#graphReader summary{cursor:pointer;color:#bfd5ec;padding:6px 0}',
      '#graphReader pre{font:13px/1.55 monospace;white-space:pre-wrap;overflow-wrap:anywhere;margin:0}',
      '#graphReader output{font-variant-numeric:tabular-nums}',
      '@media(max-width:760px){#graphReader{width:100%;height:min(54vh,100%);top:auto!important;border-top:1px solid #46576e;padding:8px 12px;gap:6px}#graphReader li{padding:7px 10px;row-gap:2px}}'
    ].join('\n');
    const topbar=document.getElementById('topbar'), header=document.getElementById('exportHeader');
    const before=header.offsetHeight;
    const toggle=button(topbar,'逐条阅读',open);
    toggle.id='readGraph';
    toggle.setAttribute('aria-expanded','false');
    toggle.setAttribute('aria-controls','graphReader');
    const panel=make('aside',null,document.body);
    panel.id='graphReader';
    panel.hidden=true;
    panel.setAttribute('aria-label','离线图谱查找');
    const heading=make('header',null,panel);
    make('strong','逐条阅读',heading);
    const restore=button(heading,'还原视角',reset);
    restore.disabled=true;
    installAppendix({make,button,heading,entries:()=>all,text});
    button(heading,'关闭',close);
    const input=make('input',null,panel);
    input.type='search';
    input.setAttribute('aria-label','账号、标签或 #流水编号');
    input.placeholder='账号、标签或 #流水编号';
    const bar=make('nav',null,panel);
    const prev=button(bar,'上一页',()=>show(offset-limit));
    const status=make('output',null,bar);
    const next=button(bar,'下一页',()=>show(offset+limit));
    const list=make('ol',null,panel);
    list.tabIndex=0;
    const note=make('output',null,panel);
    const offsetPanel=()=>{panel.style.top=header.offsetHeight+'px';};
    window.addEventListener('resize',()=>{
      offsetPanel();
      // The original export fits a new viewport on resize.
      camera=null;
      restore.disabled=true;
    });
    const limit=50;
    let all, edgeItems, rows, zoneRows, offset=0, camera=null;
    installAtlas({graph,make,button,topbar,reader:toggle,panel,closeReader:close,showZoneRow});
    if (header.offsetHeight!==before) window.dispatchEvent(new Event('resize'));
    function build() {
      const names=new Map(data.nodes.map(n=>[n.id,String(n.label || n.name || '未标注账户')]));
      const name=id=>names.get(id) || '未标注账户';
      all=data.nodes.map((m,i)=>({m,i,node:true,title:'账户',label:name(m.id)}));
      for (let i=0;i<data.edges.length;i++) {
        const m=data.edges[i];
        all.push({m,i,node:false,title:name(m.source)+' → '+name(m.target),label:String(m.label ?? '')});
      }
      edgeItems=new Map();
      for (const item of graph.getEdges()) {
        const m=item.getModel();
        if (!edgeItems.has(m.source)) edgeItems.set(m.source,new Map());
        const links=edgeItems.get(m.source);
        links.set(m.target,links.has(m.target)?null:item);
      }
      rows=all;
    }
    function open() {
      if (!panel.hidden) {close();return;}
      if (!all) build();
      offsetPanel();
      panel.hidden=false;
      toggle.setAttribute('aria-expanded','true');
      show(offset);
      input.focus();
    }
    function close() {
      reset();
      panel.hidden=true;
      toggle.setAttribute('aria-expanded','false');
      toggle.focus();
    }
    panel.addEventListener('keydown',event=>{
      if (event.key==='Escape' && !event.isComposing) {event.preventDefault();close();}
    });
    input.addEventListener('input',()=>{
      const q=input.value.trim().toLowerCase();
      rows=!q?all:all.filter(v=>q.startsWith('#')?
        v.m.data?.ids?.some(id=>String(id)===q.slice(1)):
        v.title.toLowerCase().includes(q) || v.label.toLowerCase().includes(q));
      show(0);
    });
    function text(value) {
      return value==null || value===''?'未知':String(value);
    }
    function amounts(parent,kind,totals,ranges) {
      for (const row of Array.isArray(totals)?totals:[]) {
        make('div',kind+'交易额 '+text(row.currency)+' '+text(row.amount),parent);
      }
      for (const row of Array.isArray(ranges)?ranges:[]) {
        make('div',kind+'资金范围 '+text(row.currency)+' '+text(row.lower)+' 至 '+text(row.upper),parent);
      }
    }
    function showZoneRow(root,item) {
      if (!all) build();
      if (!zoneRows) {
        zoneRows=new Map();
        for (const row of all) {
          const m=row.m,original=row.node?graph.findById(m.id):edgeItems.get(m.source)?.get(m.target);
          if (original) zoneRows.set(original,row);
        }
      }
      const row=zoneRows.get(item);
      if (!row) throw Error('unbound export item');
      drawRow(root,row,true);
    }
    function drawRow(root,row,zone) {
      const item=make('li',null,root),facts=row.m.data || {};
      item.dataset.kind=row.node?'node':'edge';
      item.dataset.index=row.i;
      if (zone) {
        make('strong',row.node?'账户 '+row.m.id:row.m.source+' → '+row.m.target,item);
      } else {
        make('div',row.title,item);
        const locate=button(item,'定位到图谱',()=>focus(row,item));
        locate.setAttribute('aria-label','定位到图谱 '+row.title+' '+row.label);
      }
      const caption=make('div',row.label,item);
      caption.dataset.label='';
      if (row.node) {
        amounts(item,'转入',facts.in_totals,facts.in_funds?.totals);
        amounts(item,'转出',facts.out_totals,facts.out_funds?.totals);
      } else {
        amounts(item,'',facts.amount_totals,facts.funds?.totals);
        if (facts.counted_on_text) make('div',facts.counted_on_text,item);
        if (facts.ids) make('div','流水编号 '+facts.ids.map(String).join('、'),item);
      }
      const details=make('details',null,item);
      make('summary','查看导出字段',details);
      details.addEventListener('toggle',()=>{
        if (details.open && details.childElementCount===1)
          make('pre',JSON.stringify(facts,null,2),details);
      });
    }
    function show(start) {
      offset=Math.max(0,Math.min(start,Math.max(0,rows.length-1)));
      const end=Math.min(offset+limit,rows.length);
      prev.disabled=offset===0;
      next.disabled=end===rows.length;
      status.value=rows.length?(offset+1)+'–'+end+' / '+rows.length:'无匹配项';
      list.replaceChildren();
      list.start=offset+1;
      note.value='';
      for (const row of rows.slice(offset,end)) {
        drawRow(list,row,false);
      }
      list.scrollTop=0;
    }
    function reset() {
      if (!camera) return;
      graph.zoomTo(camera[0]);
      const m=graph.get('group').getMatrix();
      graph.translate(camera[6]-m[6],camera[7]-m[7]);
      camera=null;
      restore.disabled=true;
      list.querySelector('[aria-current]')?.removeAttribute('aria-current');
      note.value='';
    }
    function focus(row,li) {
      const m=row.m,item=row.node?graph.findById(m.id):edgeItems.get(m.source)?.get(m.target);
      if (!item) {note.value='无法唯一定位，请查阅导出字段';return;}
      const label=item.getContainer().get('children').find(s=>s.get('name')==='text-shape');
      const shown=label && label.get('visible')!==false && label.attr('text');
      if (!camera) camera=graph.get('group').getMatrix().slice();
      restore.disabled=false;
      const size=shown && Number(label.attr('fontSize'));
      graph.zoomTo(Math.max(graph.getZoom(),1,size>0?14/size:1));
      const box=(shown?label:item.getKeyShape()).getCanvasBBox();
      const bounds=panel.getBoundingClientRect(),view=graph.get('canvas').get('el').getBoundingClientRect();
      const narrow=bounds.left<view.width/2;
      const w=narrow?view.width:bounds.left-view.left;
      const h=narrow?Math.max(1,bounds.top-view.top):view.height;
      graph.translate((w-box.minX-box.maxX)/2,(h-box.minY-box.maxY)/2);
      list.querySelector('[aria-current]')?.removeAttribute('aria-current');
      li.setAttribute('aria-current','true');
      note.value=shown?'已定位。完整标签与金额见列表。':'原视图未显示此标签，详情见列表。';
      li.scrollIntoView({block:li.offsetHeight<=list.clientHeight?'nearest':'start',inline:'nearest'});
    }
  }
})();
