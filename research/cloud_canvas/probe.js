'use strict';
// Injected only in the isolated browser. Timers are inclusive and may nest.
window.auditWorkbenchTools=()=>{
  const keys=['prepareCanvasReuse','refineCanvasCurves','createCanvasAtlas','arrangeCanvasLabels'];
  const flags=['canvasHover','canvasLegend','canvasExact','canvasCamera','ledgerLab'];
  if (keys.some(k=>typeof window[k]!=='function') || flags.some(k=>!window[k]) ||
      !document.querySelector('#labOpenCaptions') || !document.querySelector('#labReaderChoice')) throw Error('missing workbench tool');
  return true;
};
window.lab = (() => {
  const now = () => performance.now();
  let events=[], times, gaps, start, last, active, down, initial, query, frame, protocol, hitMs;
  const record = (key, elapsed) => {
    if (active) times[key] = (times[key] || 0) + elapsed;
  };
  function timed(fn, key) {
    return function (...args) {
      if (!active) return fn.apply(this, args);
      const t = now();
      const value = fn.apply(this, args);
      if (value instanceof Promise) return value.finally(() => record(key, now()-t));
      record(key, now()-t);
      return value;
    };
  }
  const originalFetch = window.fetch;
  window.fetch = function (url, ...args) {
    if (active && String(url).includes('/api/graph?')) query = now();
    return originalFetch.call(this, url, ...args);
  };
  document.addEventListener('pointerdown', e => {
    if (active && !down) down = [e.timeStamp,now()];
  }, true);
  document.addEventListener('change', e => {
    if (active && e.target.matches('.flow-ck')) start = now();
  }, true);
  function wrap(group, keys) {
    const copy = {...window[group]};
    for (const key of keys) if (copy[key]) copy[key] = timed(copy[key],key);
    window[group] = Object.freeze(copy);
  }
  function install() {
    if (PerformanceObserver.supportedEntryTypes.includes('event')) {
      new PerformanceObserver(list=>{
        for (const event of list.getEntries()) {
          if (active && event.interactionId) events.push({name:event.name,duration:event.duration,
            queued:event.processingStart-event.startTime,handler:event.processingEnd-event.processingStart});
        }
      }).observe({type:'event',durationThreshold:16});
    }
    window.lab.reference ??= FundsGraphView.createIndex;
    if (G6.version !== '4.8.19') throw Error('unexpected renderer');
    wrap('FundsGraphView',['createIndex']);
    wrap('FundsGraphLayout',['placeIncremental','openingOverview','run','fitViewport']);
    wrap('FundsGraphLabels',['select']);
    for (const key of ['renderGraph','applyGraphLabels','applyGraphViewport','rebuildGraphViewport',
        'readGraphStream','readGraphData','appendGraphItems','refreshGraphRoutesAndLabels','relayout']) {
      if (typeof window[key] === 'function') window[key] = timed(window[key],key);
    }
    const fetchGraph=window.fetch;
    window.fetch=async function(url,...options) {
      const response=await fetchGraph.call(this,url,...options);
      if (active && String(url).includes('/api/graph?')) {
        Object.defineProperty(response,'json',{configurable:true,value:timed(response.json,'consumeJSON')});
      }
      return response;
    };
    const expand = expandGraphFrame;
    window.expandGraphFrame = timed(function (payload,...args) {
      if (active) protocol = payload._frame.base ? 'references' : 'full-frame';
      return expand(payload,...args);
    },'expand');
    const g = state.graph;
    g.paint = timed(g.paint,'paint');
    const canvas = g.get('canvas');
    for (const key of ['_drawAll','_drawRegion','draw']) if (canvas[key]) canvas[key] = timed(canvas[key],key);
    return [G6.version, navigator.userAgent, PerformanceObserver.supportedEntryTypes];
  }
  function camera() {
    const g = state.graph;
    g.zoomTo(1);
    g.focusItem(g.findById('A0'), false);
    applyGraphViewport(true);
    g.paint();
  }
  function begin() {
    initial = state.lastGraph;
    start = down = query = null;
    protocol = 'json';
    gaps = []; events=[];
    times = {};
    last = now();
    active = true;
    performance.clearResourceTimings();
    function tick() {
      const t = now();
      gaps.push(t-last);
      last = t;
      if (active) frame = requestAnimationFrame(tick);
    }
    frame = requestAnimationFrame(tick);
  }
  const raf = () => new Promise(resolve => requestAnimationFrame(resolve));
  async function end() {
    await new Promise(resolve=>setTimeout(resolve,0));
    await raf();
    await raf();
    const g = state.graph, m = g.findById('A0').getModel();
    const {x,y} = g.getCanvasByPoint(m.x,m.y);
    const t = now();
    const shape = g.get('canvas').getShape(x,y,{type:'mousemove',buttons:0});
    hitMs = now()-t;
    const hit = shape?.get('parent')?.get('item')?.getModel()?.id;
    const point=g.getClientByPoint(m.x,m.y);
    const pointerTarget=document.elementFromPoint(point.x,point.y);
    const enabled=graphCameraInteractionAllowed() && pointerTarget===g.get('canvas').get('el');
    const ready = now();
    active = false;
    cancelAnimationFrame(frame);
    if (!enabled || !query || !start || !down || hit !== 'A0' || initial === state.lastGraph)
      throw Error(JSON.stringify({query,start,down,hit,x,y,enabled,target:pointerTarget?.id,changed:initial!==state.lastGraph}));
    initial = null;
    const net = performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/graph?'))
      .map(e=>({ttfb:e.responseStart-e.requestStart,body:e.responseEnd-e.responseStart,bytes:e.encodedBodySize}));
    // Reconstruct only after the usable-frame timestamp. Clip the first
    // and last gaps to the query window, including all final hit-test time.
    const intervals=[];
    let left=ready-query;
    for (let i=gaps.length;i>=0 && left>0;i--) {
      const span=Math.min(left,i===gaps.length?ready-last:gaps[i]);
      if (span>0) intervals.push(span);
      left-=span;
    }
    if (left>.001) throw Error('incomplete query frame spans');
    return {queryMs:ready-query, editMs:ready-start, inputMs:down[1]-down[0],intervals:intervals.reverse(),
      events,hitMs,enabled,protocol,times,net,
      frame95:gaps.slice().sort((a,b)=>a-b)[Math.ceil(.95*gaps.length)-1],
      over50:gaps.filter(t=>t>50).length, worstMs:Math.max(...gaps),frames:gaps.length,
      heap:performance.memory?.usedJSHeapSize, zoom:g.getZoom()};
  }
  function settled(id, included) {
    return !state.graphLoading && !layoutJob && !FundsCanvasEditor.history.status().busy
      && state.graphView.viewportFrame == null && state.tracked.has(id) === included
      && (!active || initial !== state.lastGraph);
  }
  return {install,camera,begin,end,settled};
})();
