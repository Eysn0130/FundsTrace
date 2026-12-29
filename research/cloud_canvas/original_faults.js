// Exercise the unknown-source article on a live drawer. Start with the
// registered row. Only the negative test responses below are synthetic.
async ({key,other,ordinary,accounts})=>{
  const assert=(ok,reason)=>{if (!ok) throw Error(reason);};
  const real=window.fetch, selector='#labOriginal';
  const current=ledgerLab.current;
  const button=current.root.querySelector('[data-flow="'+key+'"] button');
  const request='/lab/unoriented/'+key+'?';
  const once=(test,ready)=>{
    if (test()) return Promise.resolve(true);
    return new Promise((resolve,reject)=>{
      const watch=new MutationObserver(()=>{
        if (!test()) return;
        watch.disconnect();clearTimeout(timer);resolve(true);
      });
      const timer=setTimeout(()=>{watch.disconnect();reject(Error(ready));},45000);
      watch.observe(document.body,{subtree:true,childList:true,characterData:true});
    });
  };
  const wait=()=>once(()=>{
    if (!document.querySelector(selector)) return true;
    const msg=document.querySelector(selector+' [role=status]')?.textContent;
    return msg?.includes('请关闭') || msg?.includes('已核对原件');
  },'article did not settle');
  let target,article,manifest,manifestUrl,opening,claim;
  const evidence='/api/v1/cases/'+state.caseId+'/flows/'+key+'/sources?';
  try {
    window.fetch=async(url,options)=>{
      const response=await real(url,options);
      if (String(url).startsWith('/lab/unoriented/'+key+'/bind?')) {
        opening=url;claim=await response.clone().json();
      }
      if (String(url).startsWith(request)) {target=url;article=await response.clone().json();}
      if (String(url).startsWith(evidence)) {manifestUrl=url;manifest=await response.clone().json();}
      return response;
    };
    button.click();await wait();
  } finally {window.fetch=real;}
  const dialog=()=>document.querySelector(selector);
  assert(target && opening && manifestUrl && dialog().querySelectorAll('dd').length===article.cells.length,'record missing');
  dialog().querySelector('button').click();
  const denied=[],failures=[];
  async function reject(name,changes,expected,id=key) {
    const url=new URL(target,location.href);
    url.pathname='/lab/unoriented/'+id;
    for(const [param,value] of Object.entries(changes)) url.searchParams.set(param,value);
    url.pathname+='/bind';
    const response=await real(url,{method:'POST'});
    const body=await response.json();
    assert(expected.includes(response.status) && !body.cells,'server admitted '+name+' '+response.status);
    denied.push([name,response.status]);
  }
  await reject('analysis',{analysis_revision:'a'.repeat(32)},[409]);
  await reject('membership',{membership_digest:'b'.repeat(64)},[409]);
  await reject('resolution',{resolution_revision:'retired'},[409]);
  await reject('case',{case_id:929},[404,409,422]);
  await reject('canvas',{canvas_id:929},[404,409,422]);
  await reject('record',{record_no:701},[404]);
  await reject('unregistered',{source_id:'f'.repeat(32)},[404]);
  await reject('sibling',{},[404],other);
  await reject('oriented',{},[422],ordinary);
  await reject('invalid',{},[422],'0'+key);
  await reject('absent',{},[404],'9223372036854775807');
  const edits={
    wrongObservation:a=>a.flow_id=other, caseArray:a=>a.case_id=[a.case_id],
    oldCase:a=>a.case_generation++, oldCanvas:a=>a.canvas_generation++,
    switchedBind:(a,m,b)=>b.canvas_id='17',otherSource:(a,m,b)=>b.source_id='f'.repeat(32),
    missingRead:(a,m,b)=>delete b.read_id,wrongGeneration:(a,m,b)=>b.case_generation++,
    revoked:a=>a.analysis_revision='retired',digest:a=>a.membership_digest='retired',
    moved:a=>a.source_row++,otherMember:a=>a.member_path='different.csv',
    wrongSheet:a=>a.sheet='different',wrongFile:a=>a.filename='other.csv',
    truncated:a=>a.cells.pop(),journalDisposition:a=>a.disposition='imported',
    changedParser:a=>a.parser_version='other',wrongRecord:a=>a.record_no++,
    order:a=>a.cells.reverse(),duplicate:a=>a.cells[0]=a.cells[1],
    changedDigest:a=>a.sha256='a'.repeat(64),missing:a=>a.cells=[],
    numericCell:a=>a.cells[0].value=0,arrayCell:a=>a.cells[0].value=['1'],
    foreign:(a,m)=>m.items[0].observation_flow_id=other,
    sourceCount:(a,m)=>m.total++,sourceCase:(a,m)=>m.case_id=[m.case_id],
    unavailable:(a,m)=>m.items[0].source_available=false,
    wrongMoney:(a,m)=>m.items[0].observation_amount='9.99'
  };
  for (const [name,mutate] of Object.entries(edits)) {
    const a=structuredClone(article),m=structuredClone(manifest);
    const b=structuredClone(claim);
    mutate(a,m,b);
    let touched=false;
    try {
      window.fetch=(url,opts)=>{
        if (url===opening) return Promise.resolve(Response.json(b));
        if (url===target) return Promise.resolve(Response.json(a));
        if (url===manifestUrl) {touched=true;return Promise.resolve(Response.json(m));}
        return real(url,opts);
      };
      button.click();await wait();
      assert(touched,name+' did not run');
      if (dialog().querySelector('article') || !dialog().innerText.includes('请关闭')) failures.push(name);
      dialog().querySelector('button').click();
    } finally {window.fetch=real;}
  }
  const holds=[];
  for (const stage of ['manifest','bind','original','journal','recheck']) {
    const pending=Promise.withResolvers(),release=Promise.withResolvers(),done=Promise.withResolvers();
    let signal;
    try {
      window.fetch=async(url,init)=>{
        const result=await real(url,init);
        const hold=stage==='manifest'?url===manifestUrl:stage==='original'?url===target:
          stage==='bind'?url===opening:stage==='journal'?String(url).includes('/records?'):
          String(url).startsWith('/api/flows?') && new URL(url,location.href).searchParams.get('ids')===key;
        if (!hold || signal) return result;
        const body=await result.json();
        signal=init.signal;pending.resolve(true);
        await release.promise;done.resolve();return Response.json(body);
      };
      button.click();
      const arrived=await Promise.race([pending.promise,wait().then(()=>false)]);
      assert(arrived && !dialog().querySelector('article'),'old article appeared '+stage);
      dialog().querySelector('button').click();
      const start=performance.now();
      release.resolve();await done.promise;
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      assert(signal.aborted && !dialog() && current===ledgerLab.current && button.isConnected,
        'retired source published '+stage);
      holds.push([stage,performance.now()-start]);
    } finally {release.resolve();window.fetch=real;}
  }
  {
    // The final drawer owns the same account and graph. Only the workspace
    // generation distinguishes it from the first one.
    const pending=Promise.withResolvers(),release=Promise.withResolvers(),done=Promise.withResolvers();
    let signal;
    try {
      window.fetch=async(url,init)=>{
        const result=await real(url,init);
        if (url!==target || signal) return result;
        const body=await result.json();
        signal=init.signal;pending.resolve(true);
        await release.promise;done.resolve();return Response.json(body);
      };
      button.click();
      assert(await Promise.race([pending.promise,wait().then(()=>false)]),'A→B→A did not hold');
      closeDrawer();
      assert(!dialog() && signal.aborted,'detached article retained');
      await showNodeDrawer(accounts.only,state.graph.findById(accounts.only));
      assert(ledgerLab.current.rows.length===1 && ledgerLab.current.rows[0].summary==='SYN-ONLY','missing B');
      closeDrawer();
      await showNodeDrawer(accounts.unknown,state.graph.findById(accounts.unknown));
      const owner=ledgerLab.current;
      assert(owner!==current && !current.root.isConnected && owner.rows.length===2,'missing reopened A');
      owner.root.querySelector('[data-flow="'+other+'"] button').click();
      await wait();
      const visible=dialog(),body=visible.innerText;
      assert(visible.querySelectorAll('dd').length===article.cells.length &&
        visible.querySelector('h2').textContent.endsWith(' '+other),'missing second article');
      const t=performance.now();
      release.resolve();await done.promise;
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      assert(owner===ledgerLab.current && dialog()===visible && dialog().innerText===body,
        'old article overwrote new A');
      holds.push(['A→B→A',performance.now()-t]);
      visible.querySelector('button').click();
    } finally {release.resolve();window.fetch=real;}
  }
  return {denied,failures,checks:Object.keys(edits).length,holds};
}
