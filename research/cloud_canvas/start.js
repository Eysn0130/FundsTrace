'use strict';
window.addEventListener('load',async()=>{
  const badge=document.querySelector('#browserCaption .preview-badge');
  const mark=(state,label)=>{
    document.documentElement.dataset.canvasLab=state;
    if (badge) badge.textContent='合成数据 · '+label;
  };
  mark('loading','载入中');
  try {
    const end=performance.now()+120000;
    while (state.firstScreen || !state.graphInited || state.graphLoading || layoutJob) {
      if (performance.now()>end || state.screenFailed) throw Error('opening did not settle');
      await new Promise(resolve=>setTimeout(resolve,50));
    }
    if (window.lab) window.lab.reference=FundsGraphView.createIndex;
    await installCanvasDelta('/lab/delta.wasm',window.canvasFullControl);
    await installClearance('/lab/delta.wasm');
    if (canvasDelta.fallbacks) throw Error(canvasDelta.reason);
    mark('ready',canvasDelta.fullControl?'对照 · JS 全量索引':'Rust / Wasm');
  } catch (error) {
    mark('failed','实验模块未就绪');
    console.error(error);
  }
},{once:true});
