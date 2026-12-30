// Untimed test in a disposable G6 workspace. The captured live frame is
// already held by the caller. No interaction runs inside this synchronous
// experiment. Only a temporary traversal can change, never a scene item.
donor=>{
  const g=state.graph,v=state.graphView,c=g.get('canvas'),data=state.lastGraph;
  const layers=['nodeGroup','edgeGroup'].map(k=>g.get(k));
  const assert=(ok,reason)=>{if (!ok) throw Error(reason);};
  assert(G6.version==='4.8.19' && !state.graphLoading && !v.exportDepth &&
    !v.drawingSlice && !ledgerLab.current && !c.get('drawFrame'),'painting is not idle');
  const identify=(group,i)=>{
    const item=group.get('item'),m=item?.getModel();
    assert(m && !item.destroyed,'missing G6 group');
    const key=i?edgeKey(m):m.id;
    assert(typeof key==='string' && key,'invalid key');
    return key;
  };
  const stable=layers.map(layer=>layer.cfg.children);
  const copy=stable.map(groups=>groups.slice());
  const order=groups=>groups.map((list,i)=>list.map(group=>identify(group,i)));
  const frames={};
  let actual;
  try {
    FundsGraphViewport.withVisibleItems(g,v,()=>{
      const prior=layers.map(layer=>layer.cfg.children);
      actual=order(prior);
      const target=donor||actual;
      const other=actual.map((keys,i)=>{
        const map=new Map(keys.map((key,j)=>[key,prior[i][j]]));
        assert(map.size===keys.length && keys.length===target[i].length &&
          new Set(target[i]).size===keys.length && target[i].every(key=>map.has(key)),
          'mismatched traversal membership');
        return target[i].map(key=>map.get(key));
      });
      function paint(name,nodes,edges) {
        try {
          layers[0].cfg.children=nodes;
          layers[1].cfg.children=edges;
          c._drawAll();
          frames[name]=c.get('el').toDataURL();
        } finally {
          layers.forEach((layer,i)=>{layer.cfg.children=prior[i];});
        }
      }
      // Identical clearing and native draw in every cell. A natural redraw
      // on both sides of the intervention checks reversibility.
      try {
        paint('native',prior[0],prior[1]);
        paint('edges',prior[0],other[1]);
        paint('nodes',other[0],prior[1]);
        paint('both',other[0],other[1]);
        paint('reverse',prior[0],prior[1].slice().reverse());
      } finally {
        paint('restored',prior[0],prior[1]);
      }
    });
  } finally {
    assert(g===state.graph && v===state.graphView && data===state.lastGraph &&
      !v.drawingSlice && layers.every((layer,i)=>layer.cfg.children===stable[i] &&
        stable[i].length===copy[i].length && copy[i].every((item,j)=>stable[i][j]===item)),
      'G6 traversal was not restored');
  }
  return {actual,frames};
}
