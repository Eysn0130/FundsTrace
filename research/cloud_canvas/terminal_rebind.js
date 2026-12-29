// Native case and canvas switches with an already-complete response held
// past the retirement of its owning drawer. Same membership on both canvases.
async ({accounts,keys,other,mixed})=>{
  const assert=(ok,reason)=>{if (!ok) throw Error(reason);};
  const real=window.fetch;
  const gate=(p,why)=>{
    let timeout;
    return Promise.race([p,new Promise((_,reject)=>{
      timeout=setTimeout(()=>reject(Error('timed out '+why)),90000);
    })]).finally(()=>clearTimeout(timeout));
  };
  async function wait(test) {
    const deadline=performance.now()+90000;
    while (!test()) {
      if (performance.now()>deadline) throw Error('waiting for live page');
      await new Promise(requestAnimationFrame);
    }
  }
  async function load() {
    await loadGraph(false,caseContext());
    await wait(()=>!state.graphLoading && !layoutJob && state.graphView.viewportFrame==null);
  }
  const open=a=>showNodeDrawer(a,state.graph.findById(a));
  const dialog=()=>document.getElementById('labOriginal');
  const button=key=>ledgerLab.current.root.querySelector('[data-flow="'+key+'"] button');
  async function article(key,amount) {
    button(key).click();
    await wait(()=>dialog()?.querySelector('article') || dialog()?.innerText.includes('请关闭'));
    const card=dialog();
    assert(card.querySelector('h2').textContent.endsWith(' '+key) &&
      card.querySelectorAll('dd').length===28 && [...card.querySelectorAll('dt')].some(dt=>
        dt.textContent==='交易金额' && dt.nextElementSibling.textContent===amount),
      'original rebind '+key+' '+card.querySelector('[role=status]')?.textContent);
    return card;
  }
  if (state.caseId!==1 || state.canvasId) {selectCase(1);activateCanvas(0);await load();}
  const results=[];
  for (const mode of ['canvas','case']) for (const stage of ['page','original']) {
    const before=caseContext(), prior=state.lastGraph;
    const switchTo=mode==='case'?selectCase:activateCanvas;
    const waiting=Promise.withResolvers(),release=Promise.withResolvers(),returned=Promise.withResolvers();
    let signal,old,opening;
    try {
      window.fetch=async(url,init)=>{
        const response=await real(url,init);
        const query=new URL(url,location.href),p=query.searchParams;
        const match=stage==='page'?
          query.pathname==='/api/flows' && p.get('account')===accounts.mixed &&
          p.get('tracked')==='1' && p.get('page')===(mixed.length>50?'2':'1') :
          query.pathname==='/lab/unoriented/'+keys[0].key && (init?.method||'GET')==='GET';
        if (signal || !match) return response;
        const body=await response.json();
        assert(response.ok,'held response failed');
        signal=init.signal;waiting.resolve();
        await release.promise;
        returned.resolve();return Response.json(body);
      };
      if (stage==='page') opening=open(accounts.mixed);
      else {
        await open(accounts.unknown);
        button(keys[0].key).click();
      }
      await gate(waiting.promise,mode+' '+stage);
      old=ledgerLab.current;
      if (stage==='page') assert(!old.members.length && !old.rows.length,'partial list');
      else assert(dialog() && !dialog().querySelector('article'),'premature article');
      switchTo(mode==='case'?other.case:other.canvas);
      assert(!isCurrentCase(before) && !ledgerLab.current && !dialog() && signal.aborted,'A still current');
      await load();
      const inCase=mode==='case';
      const target=inCase?{key:other.key,amount:'0.41'}:keys[0];
      assert(state.caseId===(inCase?other.case:1) && (state.canvasId||0)===(inCase?0:other.canvas),'wrong B binding');
      if (!inCase) assert(state.lastGraph.membership_digest===prior.membership_digest,'different canvas set');
      await open(inCase?other.account:accounts.unknown);
      const b=await article(target.key,target.amount);
      b.querySelector('header button').click();
      closeDrawer();
      switchTo(inCase?1:0);
      await load();
      assert(!isCurrentCase(before) && state.caseId===1 && !state.canvasId &&
        prior.membership_digest===state.lastGraph.membership_digest,'new A lost publication');
      let owner,markup,proof;
      if (stage==='page') {
        await open(accounts.mixed);
        owner=ledgerLab.current;
        assert(owner.members.length===mixed.length && mixed.every(k=>owner.members.includes(k)),'lost members');
        assert(await owner.read(Math.ceil(mixed.length/50),'observations'),'last page');
        markup=owner.root.innerText;
      } else {
        await open(accounts.unknown);
        owner=ledgerLab.current;
        proof=await article(keys[1].key,keys[1].amount);
        markup=proof.innerText;
      }
      const released=performance.now();
      release.resolve();
      await gate(returned.promise,stage+' release');
      if (opening) await opening;
      await new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)));
      assert(owner!==old && owner===ledgerLab.current && !old.root.isConnected &&
        (proof?dialog()===proof && proof.innerText===markup:owner.root.innerText===markup && !dialog()) &&
        !await old.read(1,'observations'),'delayed A read escaped');
      results.push({mode,stage,source:target.key,settleMs:performance.now()-released});
      if (proof) proof.querySelector('header button').click();
      closeDrawer();
    } finally {release.resolve();window.fetch=real;}
  }
  return results;
}
