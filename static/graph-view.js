/* Display-only graph policy. Raw transaction/amount values are never transformed. */
(function (global) {
  'use strict';

  const adjacencyOrder = new WeakMap();
  const compareId = (a, b) => a < b ? -1 : a > b ? 1 : 0;
  const accountId = node => typeof node.account === 'string' ? node.account
    : typeof node.id === 'string' ? node.id : null;
  // The unambiguous endpoint-pair key of app.js edgeKey (escaped '%' and '=>').
  const edgeKeyPart = value => String(value).replace(/%/g, '%25').replace(/=>/g, '=%3E');
  const edgeKey = edge => edgeKeyPart(edge.source) + '=>' + edgeKeyPart(edge.target);

  // Store each relation key once. The CSR arrays contain ordinals only,
  // never account numbers, transaction IDs or monetary values. Build the
  // requested set in original edge order at the point of interaction.
  function incidence(nodes, edges) {
    const slots=new Map(), keys=Array.from(edges.keys());
    const offsets=new Uint32Array(nodes.size+1);
    for (const id of nodes.keys()) slots.set(id,slots.size);
    for (const {source,target} of edges.values()) {
      offsets[slots.get(source)+1]++;
      if (target!==source) offsets[slots.get(target)+1]++;
    }
    let maxDegree=0;
    for (let i=1;i<offsets.length;i++) {
      maxDegree=Math.max(maxDegree,offsets[i]);
      offsets[i]+=offsets[i-1];
    }
    const next=offsets.slice(0,-1), links=new Uint32Array(offsets[nodes.size]);
    let n=0;
    for (const {source,target} of edges.values()) {
      links[next[slots.get(source)]++]=n;
      if (target!==source) links[next[slots.get(target)]++]=n;
      n++;
    }
    function get(id) {
      const slot=slots.get(id);
      if (slot===undefined) return undefined;
      const result=new Set();
      for (let j=offsets[slot];j<offsets[slot+1];j++) result.add(keys[links[j]]);
      return result;
    }
    return {get,has:id=>slots.has(id),maxDegree,size:slots.size,
      *values(){for (const id of slots.keys()) yield get(id);}};
  }

  function createIndex(graph) {
    const nodeById = new Map(), edgeByKey = new Map(), mainNodeIds = new Set();
    for (const node of graph.nodes || []) {
      const id = accountId(node);
      if (id === null || nodeById.has(id)) continue;
      nodeById.set(id, node);
      if (node.is_main === 1 || node.data?.is_main === 1) mainNodeIds.add(id);
    }
    for (const edge of graph.edges || []) {
      const { source, target } = edge;
      // A dangling edge must not create a new account or connect two case indexes.
      if (!nodeById.has(source) || !nodeById.has(target)) continue;
      const key = edgeKey(edge);
      edgeByKey.set(key, edge);
    }
    const incidentEdges=incidence(nodeById,edgeByKey);
    // One authoritative incidence list. Most accounts never have their
    // neighborhood expanded. Derive the requested direction in painter order
    // without retaining three more Sets for every account on every reload.
    function adjacency(direction) {
      return { get(id) {
        const incident = incidentEdges.get(id);
        if (!incident) return undefined;
        const result = new Set();
        for (const key of incident) {
          const {source, target} = edgeByKey.get(key);
          if (source === target) continue;
          if (source === id && direction !== 'in') result.add(target);
          if (target === id && direction !== 'out') result.add(source);
        }
        return result;
      }};
    }
    const incoming = adjacency('in'), outgoing = adjacency('out'), neighbors = adjacency('both');
    const index = { nodeById, edgeByKey, mainNodeIds, nodeIds: new Set(nodeById.keys()),
      edgeKeys: new Set(edgeByKey.keys()), incoming, outgoing, neighbors, incidentEdges };
    adjacencyOrder.set(index, new Map());
    return index;
  }

  function orderedAdjacent(index, root, direction = 'both') {
    const cache = adjacencyOrder.get(index), key = direction + ':' + root;
    if (!cache.has(key)) {
      const map = direction === 'in' ? index.incoming : direction === 'out' ? index.outgoing : index.neighbors;
      cache.set(key, [...(map.get(root) || [])].sort(compareId));
    }
    return cache.get(key);
  }

  function expansionLimit(value) {
    return typeof value === 'number' && Number.isFinite(value)
      ? Math.max(1, Math.min(200, Math.floor(value))) : 50;
  }

  function neighborhood(index, root, options = {}) {
    // Ignore foreign/stale visible IDs. The caller owns the returned set and history.
    const nodeIds = new Set();
    for (const id of options.visible || []) if (index.nodeById.has(id)) nodeIds.add(id);
    if (!index.nodeById.has(root)) {
      return { nodeIds, remaining: 0, totalNeighbors: 0, added: 0, rootFound: false };
    }
    nodeIds.add(root);
    const direction = options.direction === 'in' || options.direction === 'out' ? options.direction : 'both';
    const adjacent = orderedAdjacent(index, root, direction), limit = expansionLimit(options.limit);
    let added = 0, remaining = 0;
    for (const id of adjacent) {
      if (nodeIds.has(id)) continue;
      if (added < limit) { nodeIds.add(id); added += 1; }
      else remaining += 1;
    }
    return { nodeIds, remaining, totalNeighbors: adjacent.length, added, rootFound: true };
  }

  global.FundsGraphView = Object.freeze({ createIndex, neighborhood });
})(typeof window === 'undefined' ? globalThis : window);
