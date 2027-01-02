/* Embedded analysis shares only its host's versioned case context. */
(function(root){
  'use strict';
  if(root.parent===root || new URLSearchParams(location.search).get('embedded')!=='1') return;
  const channel='fundstrace:workspace', version=1, pending=new Map();
  const instanceId=root.crypto.randomUUID();
  let binding=null, serial=0, applying=false, dataRevision=-1, feedbackEpoch=0;
  let pendingAlgorithm=null;
  const drafts=new Map();
  const fields=['subjects','cycDays','ffWin','ffTol','pSrc','pDst','pHops','pOrder'];
  const post=message=>parent.postMessage({channel,version,...message},location.origin);
  const postReady=()=>post({type:'ready',instanceId});
  let modalSignature='', modalObserver;
  function publishModal(force=false,open=!!document.querySelector('dialog[open]')){
    if(!binding)return;
    const signature=JSON.stringify([binding.caseId,binding.generation,open]);
    if(!force && signature===modalSignature)return;
    modalSignature=signature;
    post({type:'feedback-modal',caseId:binding.caseId,generation:binding.generation,instanceId,open});
  }
  if(typeof root.MutationObserver==='function'){
    modalObserver=new root.MutationObserver(()=>publishModal());
    modalObserver.observe(document.body,{attributes:true,attributeFilter:['open'],childList:true,subtree:true});
  }
  const feedbackCurrent=token=>!!token && !!binding && token.epoch===feedbackEpoch
    && token.caseId===binding.caseId && token.generation===binding.generation && token.revision===binding.revision;
  root.FundsAnalysisFeedback=Object.freeze({
    capture:()=>binding ? {caseId:binding.caseId,generation:binding.generation,revision:binding.revision,epoch:feedbackEpoch} : null,
    isCurrent:feedbackCurrent,
    publish:(event,token)=>{
      if(!feedbackCurrent(token))return false;
      post({type:'feedback',caseId:token.caseId,generation:token.generation,instanceId,event});return true;
    },
  });
  const request=(action,payload={})=>new Promise((resolve,reject)=>{
    if(!binding) return reject(new Error('工作区尚未连接'));
    const requestId='analysis:'+Date.now()+':'+(++serial);
    pending.set(requestId,{resolve,reject,binding:{...binding}});
    post({type:'request',requestId,instanceId,caseId:binding.caseId,generation:binding.generation,action,payload});
  });
  function capture(){
    if(!caseId) return;
    drafts.set(String(caseId),{fields:Object.fromEntries(fields.map(id=>[id,$('#'+id).value])),algorithms:$$('.alg').filter(input=>input.checked).map(input=>input.value),baseline:draftBaseline});
  }
  function restoreDraft(id){
    const saved=drafts.get(String(id));if(!saved)return;
    for(const field of fields)$('#'+field).value=saved.fields[field];
    for(const input of $$('.alg'))input.checked=saved.algorithms.includes(input.value);
    draftBaseline=saved.baseline;syncAlgorithmFields();
  }
  const ownsShortcut = (message, owner) => owner?.active && message.caseId === owner.caseId
    && message.generation === owner.generation && message.revision === owner.revision;
  function applyShortcut(message){
    if (!ownsShortcut(message, binding) || !Object.hasOwn(analysisMethods, message.algorithm)) return;
    if (analysisBusy() || confirmation) {
      analysisError('当前任务尚未结束，分析方法保持不变。请在任务结束后重新选择。');
      return;
    }
    if (casesLoading || !analysisCases.length) { pendingAlgorithm = message; return; }
    if (String(caseId) !== message.caseId || !analysisCases.some(item => String(item.id) === message.caseId)) return;
    pendingAlgorithm = null;
    for (const input of $$('.alg')) input.checked = input.value === message.algorithm;
    if (invalidField) analysisError();
    showAnalysisConfig(true);
    syncAlgorithmFields();
  }
  function applyContext(message,captureCurrent=true){
    if(!analysisCases.length) {binding=message;publishModal();return;}
    if(String(caseId)!==message.caseId || binding?.generation!==message.generation){
      if(captureCurrent)capture(); applying=true;
      try {
        selectAnalysisCase(message.caseId);
        restoreDraft(message.caseId); void showStats();
      } finally {applying=false;}
      feedbackEpoch++;
    }
    if(dataRevision!==-1 && message.revision!==dataRevision) invalidate();
    binding=message;
    dataRevision=message.revision;
    publishModal();
  }
  function invalidate(){
    revokeAnalysisFeedback('案件数据已更新，原任务的结果未确认；服务端请求可能仍在执行。');
    feedbackEpoch++; caseGeneration++;
    bindAnalysisFeedback();
    analysisRequest++;statsRequest++;resultRevision++;
    const shown=lastRun||lastResults;
    lastRun=lastResults=null;reportPending=false;
    if(analysisPhase==='running') {
      // The run has cleared the page before it started, so nothing else would say that it was cut off.
      $('#pbar').hidden=true;clearResults('案件数据已更新，本次分析已中断','参数已保留，请重新运行');
    }
    setAnalysisPhase('ready');
    // Without a result on the page there is no old one to speak of; an earlier notice stays.
    if(shown) $('#resultScope').textContent='案件数据已更新 · 原结果为历史快照，请重新运行';
    for(const button of $$('#results button'))button.disabled=true;
    for(const link of $$('#results a.btn-graph')) {link.setAttribute('aria-disabled','true');link.removeAttribute('href');}
    void showStats();
  }
  root.addEventListener('message',event=>{
    if(event.origin!==location.origin || event.source!==parent || event.data?.channel!==channel || event.data.version!==version)return;
    const message=event.data;
    if(message.type==='feedback-hello'){postReady();publishModal(true);}
    else if(message.type==='context' && typeof message.caseId==='string' && Number.isSafeInteger(message.generation)){
      if (pendingAlgorithm && !ownsShortcut(pendingAlgorithm, message)) pendingAlgorithm = null;
      applyContext(message);
      setPageShown(message.active === true);
    }
    else if(message.type==='result'){
      const item=pending.get(message.requestId);if(!item)return;pending.delete(message.requestId);
      if(item.binding.caseId!==binding?.caseId || item.binding.generation!==binding?.generation){item.resolve(undefined);return;}
      message.ok || message.superseded?item.resolve(message.result):item.reject(new Error(message.error||'操作未完成'));
    } else if(message.type==='cases-changed') void loadCases();
    else if(message.type==='algorithm')applyShortcut(message);
  });
  // An answer given here changes the sums of every page.
  root.addEventListener('funds:possible-pairs-answered',event=>{
    if(binding && event.detail?.caseId===binding.caseId) void request('data-changed').catch(()=>showStats());
  });
  const originalLoad=loadCases;
  loadCases=async function(){
    capture();const before=analysisContext();
    const loading=originalLoad(), request=caseLoadRequest;
    await loading;
    if (request !== caseLoadRequest) return;
    if(binding){
      // The loader may clear its local selection after a failed read. Never
      // capture those cleared fields over the case's retained editing intent.
      applyContext(binding,false);
      if(!analysisCases.length || before.caseId!==caseId || before.generation!==caseGeneration)restoreDraft(binding.caseId);
      if (pendingAlgorithm && !casesLoading && analysisCases.length && String(caseId) === binding.caseId) {
        const message = pendingAlgorithm; pendingAlgorithm = null;
        applyShortcut(message);
      }
    }
  };
  const originalApi=api;
  api=async function(path,body){return path==='/api/canvases/from-flows'?request('track-cycle',{name:body.name,flow_ids:body.flow_ids,snapshot:body.snapshot}):originalApi(path,body);};
  $('#caseSel').onchange=async event=>{
    const next=event.target.value;$('#caseSel').value=String(caseId||'');
    if(!binding || next===String(caseId))return;
    try{capture();await request('select-case',{caseId:next});}catch(error){analysisError(error.message);}
  };
  $('#backToGraph').onclick=async event=>{
    if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
    event.preventDefault();capture();
    try{await request('open-graph');}catch(error){analysisError(error.message);}
  };
  document.addEventListener('click',async event=>{
    const link=event.target.closest('a.btn-graph');if(!link || event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
    event.preventDefault();if(link.getAttribute('aria-disabled')==='true')return;const url=new URL(link.href,location.href);
    try{await request('open-canvas',{canvasId:url.searchParams.get('canvas_id'),flowId:url.searchParams.get('focus_edge')});}catch(error){analysisError(error.message);}
  });
  root.addEventListener('pagehide',()=>{publishModal(true,false);modalObserver?.disconnect();for(const item of pending.values())item.reject(new Error('分析页面已关闭'));pending.clear();});
  postReady();
  // Initial async loading may already have started before this adapter loads.
  void loadCases();
})(window);
