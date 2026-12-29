async n=>{
  const p=document.getElementById('graphReader');
  const [prev,next]=p.querySelectorAll('nav button');
  const nodes=DATA.nodes,edges=DATA.edges,seen=new Set(),ids=new Set();
  if (nodes.length!==n || edges.length!==n || !prev.disabled) throw Error('first page');
  const byId=new Map(nodes.map(m=>[m.id,m.label]));
  let rows=0,pages=0,minFont=Infinity;
  for (;;) {
    const items=p.querySelectorAll('li');
    if (items.length!==Math.min(50,2*n-rows)) throw Error('wrong page length');
    for (const item of items) {
      const node=rows<n,slot=rows%n,src=node?nodes[slot]:edges[slot],key=(node?'n':'e')+slot;
      if (seen.has(key) || item.dataset.kind!==(node?'node':'edge') ||
          Number(item.dataset.index)!==slot || item.querySelector('[data-label]').textContent!==src.label)
        throw Error('row '+key);
      seen.add(key);
      if (!node) {
        const flow=Number(src.source.slice(1))+1;
        const title=item.firstElementChild.textContent;
        const left=byId.get(src.source),right=byId.get(src.target);
        if (title!==left+' → '+right || ids.has(flow) || String(src.data.ids[0])!==String(flow) ||
            src.data.ids.length!==1 || !item.textContent.includes('流水编号 '+flow))
          throw Error('membership '+flow);
        const expected=flow===2?'EUR 9999999999999999.99':'CNY 10.01';
        if (!item.textContent.includes('交易额 '+expected) ||
            !item.textContent.includes('资金范围 '+expected.replace(' ',' 0.00 至 ')))
          throw Error('amount or range '+flow);
        ids.add(flow);
      }
      rows++;
    }
    minFont=Math.min(minFont,parseFloat(getComputedStyle(items[0]).fontSize));
    if (minFont<14 || p.scrollWidth>p.clientWidth+1) throw Error('label size or overflow');
    pages++;
    if (next.disabled) break;
    next.click();
    if (pages%10===0) await new Promise(requestAnimationFrame);
  }
  if (ids.size!==n || rows!==2*n || pages!==Math.ceil(2*n/50)) throw Error('incomplete');
  if (pages>1) {
    prev.click();
    if (next.disabled) throw Error('back');
  }
  return {rows,pages,flows:ids.size,minFont,a4:nodes.findIndex(m=>m.id==='A4')};
}
