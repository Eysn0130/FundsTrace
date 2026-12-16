// Compare in order. Looking up a line in a set loses repeated paragraphs and
// reorderings. Trim common ends first and bound the middle on very long notes.
export function revisionLines(before,after){
  const left=before.split('\n'),right=after.split('\n')
  let first=0,a=left.length,b=right.length
  while(first<a&&first<b&&left[first]===right[first])first++
  while(a>first&&b>first&&left[a-1]===right[b-1]){a--;b--}
  const removed=new Set(),added=new Set()
  const h=a-first,w=b-first
  const coarse=h*w>300000
  if(coarse||!h||!w){
    for(let i=first;i<a;i++)removed.add(i)
    for(let j=first;j<b;j++)added.add(j)
  }else{
    const row=w+1,table=new Uint32Array((h+1)*row)
    for(let i=h-1;i>=0;i--)for(let j=w-1;j>=0;j--){
      const k=i*row+j
      table[k]=left[first+i]===right[first+j]?table[k+row+1]+1:Math.max(table[k+1],table[k+row])
    }
    let i=0,j=0
    while(i<h||j<w){
      if(i<h&&j<w&&left[first+i]===right[first+j]){i++;j++;continue}
      const k=i*row+j
      if(i<h&&(j===w||table[k+row]>=table[k+1]))removed.add(first+i++)
      else added.add(first+j++)
    }
  }
  return {left,right,added,removed,coarse}
}

// Filter before computing reachability. A hidden type must not bridge two
// nodes in a two-hop view. Keep the active local scope navigable.
export function graphScope(graph,focus,depth,hidden,showSources=true){
  const nodes=graph.nodes.filter(n=>!hidden.includes(n.page_type))
  const available=new Set(nodes.map(n=>n.slug))
  const edges=graph.edges.filter(e=>available.has(e.source)&&available.has(e.target)&&(showSources||e.relation==='body'))
  if(!depth)return {nodes,edges}
  const found=new Set([focus])
  for(let i=0;i<depth;i++){
    const adjacent=edges.filter(e=>found.has(e.source)||found.has(e.target))
    for(const e of adjacent){found.add(e.source);found.add(e.target)}
  }
  return {nodes:nodes.filter(n=>found.has(n.slug)),edges:edges.filter(e=>found.has(e.source)&&found.has(e.target))}
}


// Both directions can be traversed for discovery. Arrows still reflect the authored citation.
// A shared source or an unverified graph-only relationship cannot stand in for a body link.
export function citationPath(graph,from,to){
  const bySlug=new Map(graph.nodes.map(n=>[n.slug,n]))
  if(!from||!to||from===to||!bySlug.has(from)||!bySlug.has(to))return []
  const outgoing=new Map(),neighbors=new Map()
  for(const n of graph.nodes){outgoing.set(n.slug,new Set());neighbors.set(n.slug,new Set())}
  for(const edge of graph.edges){
    const {source,target}=edge
    if(edge.relation!=='body'||!neighbors.has(source)||!neighbors.has(target)||source===target)continue
    outgoing.get(source).add(target)
    neighbors.get(source).add(target)
    neighbors.get(target).add(source)
  }
  const previous=new Map([[from,null]]),queue=[from]
  for(let n=0;n<queue.length&&!previous.has(to);n++){
    for(const next of neighbors.get(queue[n])){
      if(previous.has(next))continue
      previous.set(next,queue[n])
      queue.push(next)
    }
  }
  if(!previous.has(to))return []
  const result=[]
  for(let current=to;current;current=previous.get(current)){
    const parent=previous.get(current)
    const forward=parent&&outgoing.get(parent).has(current)
    const reverse=parent&&outgoing.get(current).has(parent)
    result.push({node:bySlug.get(current),direction:!parent?'':forward&&reverse?'both':forward?'out':'in'})
  }
  return result.reverse()
}

// A force layout only separates the circles. Place short captions independently
// so that a nearby label never hides the dot it should let the user select.
export function graphCaptions(nodes, focus, width, height){
  const labels=new Map()
  const occupied=nodes.map(n=>[n.x-n.r-2,n.y-n.r-2,n.x+n.r+2,n.y+n.r+2])
  const priority=n=>n.slug===focus?Infinity:n.p.degree
  for(const n of [...nodes].sort((a,b)=>priority(b)-priority(a))){
    const half=4+Array.from(n.caption).reduce((w,c)=>w+(c.charCodeAt(0)>255?6.3:3.8),0)
    const beside=n.r+half+6
    for(const [x,y] of [[0,n.r+18],[0,-n.r-8],[beside,4],[-beside,4]]){
      const left=n.x+x-half,right=n.x+x+half,top=n.y+y-13,bottom=n.y+y+5
      if(left<1||top<1||right>width-1||bottom>height-1)continue
      if(occupied.some(([l,t,r,b])=>left<r&&right>l&&top<b&&bottom>t))continue
      labels.set(n.slug,{x,y})
      occupied.push([left,top,right,bottom])
      break
    }
  }
  return labels
}
