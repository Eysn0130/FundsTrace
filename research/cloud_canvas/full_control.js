'use strict';
// Browser benchmark only. Keep the same scene adapter, eligibility, data,
// render and checks. Rebuild the full application index, then scan its
// complete current directed edge map to find the rendering frontier.
// No ordinal kernel or incremental incidence is used by this control.
window.canvasFullControl=function(original,data,prev,frame,equal) {
  const idx=original(data);
  if (idx.nodeIds.size!==data.nodes.length || idx.edgeKeys.size!==data.edges.length)
    throw Error('ambiguous full control');
  const nodes=new Set(),edges=new Set(),backing=frame?new Map():null;
  for (let j=0;j<data.nodes.length;j++) {
    const node=data.nodes[j],key=node.account,row=frame?.nodes[j];
    if (typeof key!=='string' || idx.nodeById.get(key)!==node) throw Error('node in full control');
    if (backing) backing.set(key,row);
    if (!prev || (row?row!==prev.backing?.get(key):!equal(node,prev.idx.nodeById.get(key)))) nodes.add(key);
  }
  let common=0;
  for (const [key,edge] of idx.edgeByKey) {
    const previous=prev?.idx.edgeByKey.get(key);
    if (previous) common++;
    if (!previous || nodes.has(edge.source) || nodes.has(edge.target) || !equal(edge,previous)) edges.add(key);
  }
  const removed=prev?prev.idx.edgeKeys.size-common:0;
  return {idx,nodes,edges,slots:idx.nodeById,backing,removed,rebuilt:idx.nodeIds.size};
};
