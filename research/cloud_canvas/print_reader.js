'use strict';
// Serialized as fixed source alongside the optional offline reader. The
// original report is the sole source of the labels, references and amounts.
window.createCanvasAppendix=function createCanvasAppendix({make,button,heading,entries,text}) {
  const opener=button(heading,'打印清单',open);
  const css=make('style',null,document.head);
  css.textContent=`
    #readerPrint {position:fixed;inset:0;z-index:18;overflow:auto;background:#e9eef4;color:#111d31;
      font:14px/1.45 "Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums;overscroll-behavior:contain}
    #readerPrint nav{position:sticky;top:0;display:flex;flex-wrap:wrap;align-items:center;
      gap:10px;background:#152032;color:white;padding:12px 18px}
    #readerPrint nav output{flex:1 1 190px}
    #readerPrint button,#readerPrint select{font:inherit;color:inherit;background:#253449;border:1px solid #879db8;
      padding:6px 10px;min-height:36px;border-radius:5px;cursor:pointer;max-width:100%}
    #readerPrint button:focus-visible,#readerPrint select:focus-visible{outline:2px solid #88cafe;outline-offset:2px}
    #readerPrint button:disabled{opacity:.6;cursor:default}
    #readerPrint [data-send]{background:#075e87;border-color:#7cdef7}
    #readerPrint main{max-width:186mm;margin:20px auto;background:white;padding:12mm;
      overflow-wrap:anywhere;box-shadow:0 2px 18px #1e3b5220}
    #readerPrint h1{font-size:20px;margin:0 0 4px;color:#10223c}
    #readerPrint header{border-bottom:2px solid #086b78;margin-bottom:4px;padding-bottom:10px;
      break-inside:avoid;break-after:avoid}
    #readerPrint header p{margin:4px 0;color:#344962}
    #readerPrint article{padding:5px 0;border-bottom:1px solid #c6d2de;
      white-space:pre-wrap;break-inside:avoid;orphans:2;widows:2}
    #readerPrint article strong{color:#005d6f;letter-spacing:.02em;margin-right:10px}
    #readerPrint article b{font-weight:600}
    #readerPrint article div{color:#172338}
    #readerPrint article small{font-size:inherit;color:#384f64}
    @media screen and (max-width:780px){#readerPrint main{margin:0;padding:16px}}
    @page canvasIndex {size:A4 portrait;margin:14mm 12mm 15mm;
      @bottom-left{content:"FundsTrace    ·    资金图谱清单";font:10pt sans-serif;color:#344962}
      @bottom-right{content:counter(page) " / " counter(pages);font:10pt sans-serif;color:#344962}}
    @media print {
      body:not(.printingIndex) #readerPrint{display:none}
      body.printingIndex{background:white;overflow:visible;height:auto;page:canvasIndex}
      body.printingIndex>:not(#readerPrint):not(#watermark):not(.wm){display:none!important}
      body.printingIndex #readerPrint{position:static;overflow:visible;inset:auto;z-index:auto;
        background:white;max-height:none;font:10.5pt/1.4 "Microsoft YaHei",sans-serif;page:canvasIndex}
      body.printingIndex #readerPrint nav{display:none}
      body.printingIndex .wm{font-size:10pt}
      body.printingIndex #readerPrint main{box-shadow:none;max-width:none;padding:0;margin:0}
    }
  `;
  const batch=250;
  let active;
  const ordinal=(node,i)=>(node?'N':'E')+String(i+1).padStart(5,'0');
  function monetary(kind,totals,funds) {
    const parts=[];
    for (const t of totals||[]) parts.push('交易额 '+text(t.currency)+' '+text(t.amount));
    for (const r of funds?.totals||[]) {
      const currency=text(r.currency);
      parts.push('资金金额 '+currency+' '+text(r.amount),
        '资金范围 '+currency+' '+text(r.lower)+' 至 '+text(r.upper));
    }
    return parts.length?kind+parts.join('  ·  '):'';
  }
  function record(parent,row,keys) {
    const {node,m,i,label,title}=row, facts=m.data||{};
    const card=make('article',null,parent);
    const tag=ordinal(node,i);
    card.dataset.entry=tag;
    make('strong','['+tag+']',card);
    const compact=s=>s.split('\n').join('  ');
    // References disambiguate repeated display names without changing
    // identity or putting a private internal key in the display label.
    const name=node?compact(label):keys.get(m.source)+' → '+keys.get(m.target)+'   '+compact(title);
    make('b',name,card);
    if (!node) make('span','    '+(compact(label)||'未标注金额'),card);
    if (m.labelVisible===false) make('small','  （原图未显示标签）',card);
    const values=node?[
      monetary('转入  ',facts.in_totals,facts.in_funds),
      monetary('转出  ',facts.out_totals,facts.out_funds)
    ]:[monetary('',facts.amount_totals,facts.funds)];
    for(const value of values) if(value) make('div',value,card);
    if (facts.source_ledger_label) make('div',facts.source_ledger_label,card);
    if (facts.counted_on_text) make('div',facts.counted_on_text,card);
    if (!node) make('small','流水编号 '+(facts.ids?.map(String).join('、')||'未提供'),card);
  }
  function open() {
    if (active) return;
    const all=entries(), keys=new Map();
    for(const row of all) if(row.node) keys.set(row.m.id,ordinal(true,row.i));
    const sheet=active=make('section',null,document.body);
    sheet.id='readerPrint';
    sheet.setAttribute('aria-label','资金图谱打印清单');
    sheet.setAttribute('role','dialog');
    sheet.setAttribute('aria-modal','true');
    const peers=[...document.body.children].filter(e=>e!==sheet && !e.inert);
    for(const e of peers) e.inert=true;
    const bar=make('nav',null,sheet);
    const cancel=button(bar,'返回图谱',close);
    const book=make('select',null,bar);
    book.setAttribute('aria-label','清单范围');
    const count=Math.ceil(all.length/batch);
    make('option','全部 '+all.length+' 条',book).value='all';
    if (count>1) for(let part=0;part<count;part++) {
      const last=Math.min(all.length,(part+1)*batch);
      make('option','分册 '+(part+1)+' / '+count+' （'+(part*batch+1)+'–'+last+'）',book).value=String(part);
    }
    if(count>1) book.value='0';
    const status=make('output',null,bar);
    status.setAttribute('aria-live','polite');
    const send=button(bar,'打印 / 保存 PDF',()=>{
      if (active===sheet && !send.disabled && sheet.dataset.ready===book.value) window.print();
    });
    send.dataset.send='';
    const body=make('main',null,sheet);
    let revision=0;
    function close() {
      if (sheet!==active) return;
      revision++;
      sheet.remove();
      active=null;
      document.body.classList.remove('printingIndex');
      for(const e of peers) e.inert=false;
      opener.focus();
    }
    sheet.addEventListener('keydown',event=>{
      if (event.key==='Escape' && !event.isComposing) {event.preventDefault();close();}
    });
    async function refresh() {
      const generation=++revision, choice=book.value;
      delete sheet.dataset.ready;
      send.disabled=true;body.replaceChildren();sheet.scrollTop=0;
      document.body.classList.remove('printingIndex');
      const whole=choice==='all',start=whole?0:Number(choice)*batch;
      const end=whole?all.length:Math.min(start+batch,all.length);
      status.value='正在准备清单…';
      const report=document.createDocumentFragment(), head=make('header',null,report);
      make('h1','资金图谱清单  ·  '+document.querySelector('#topbar .sub').textContent,head);
      make('strong',book.selectedOptions[0].textContent+(whole?'':'  ·  仅本分册，共 '+all.length+' 条'),head);
      make('p',document.getElementById('viewScope').textContent,head);
      make('p','按导出顺序列出账户 N 和有向关系 E。序号仅供查找，流水编号沿用原件。'+
        '标签、金额和范围取自随附图谱，未重新计算。原始明细请回到来源核对。',head);
      try {
        for(let i=start;i<end;i++) {
          const row=all[i];
          if (!row.node && (!keys.has(row.m.source) || !keys.has(row.m.target)))
            throw Error('关系端点不完整');
          record(report,row,keys);
          if ((i+1-start)%100===0 && i+1<end) {
            status.value='正在准备 '+(i+1-start)+' / '+(end-start);
            await new Promise(resolve=>requestAnimationFrame(resolve));
            if (generation!==revision || active!==sheet) return;
          }
        }
        if (generation!==revision || active!==sheet) return;
        body.append(report);
        sheet.dataset.ready=choice;
        document.body.classList.add('printingIndex');
        send.disabled=false;
        status.value=(whole?'全部':'仅本分册')+' '+(end-start)+' 条，不受查找条件影响';
      } catch {
        if (generation!==revision || active!==sheet) return;
        status.value='清单不完整。请返回图谱检查导出字段。';
      }
    }
    book.addEventListener('change',refresh);
    cancel.focus();refresh();
  }
};
