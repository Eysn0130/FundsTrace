// Keep text nodes intact. A single match can cross bold, a wiki link and a
// search mark, but may never join different paragraphs or spreadsheet cells.
export function readingText(article){
  const groups=[]
  const walker=article.ownerDocument.createTreeWalker(article,NodeFilter.SHOW_TEXT)
  for(let node=walker.nextNode();node;node=walker.nextNode()){
    const el=node.parentElement
    if(!node.textContent||el.closest('svg,[popover],[hidden],[aria-hidden=true],.quote-paragraph,.byline,.review-notice,.prose-hint,.origins,.muted'))continue
    const parent=el.closest('h1,h2,h3,h4,pre,th,td,dt,dd,p,.list-copy,.source-block>div,.index-content button,blockquote')||el
    let group=groups.at(-1)
    if(!group||group.parent!==parent){
      group={parent,value:'',parts:[]}
      groups.push(group)
    }
    group.parts.push({node,offset:group.value.length})
    group.value+=node.textContent
  }
  return groups
}

// The physical page of a passage. A page can have several: its text, its form fields and its notes.
export const pageOf=block=>Number(/^第 (\d+) 页/.exec(block.where)?.[1]||1)

export function matchRanges(groups,query){
  const term=query.trim()
  if(!term)return []
  const re=new RegExp(term.replace(/[.*+?^$\x7b\x7d()|[\]\\]/g,'\\$&'),'giu')
  const ranges=[]
  for(const {value,parts} of groups){
    let head=0
    for(const match of value.matchAll(re)){
      const start=match.index,end=start+match[0].length
      while(head+1<parts.length&&parts[head+1].offset<=start)head++
      let tail=head
      while(tail+1<parts.length&&parts[tail+1].offset<end)tail++
      const a=parts[head],b=parts[tail]
      const range=a.node.ownerDocument.createRange()
      range.setStart(a.node,start-a.offset)
      range.setEnd(b.node,end-b.offset)
      ranges.push(range)
      head=tail
    }
  }
  return ranges
}

export function selectionInside(parent){
  if(!parent)return ''
  const selection=parent.getRootNode().getSelection?.()||window.getSelection()
  return selection&&parent.contains(selection.anchorNode)&&parent.contains(selection.focusNode)
    ?selection.toString().trim():''
}

// Truncating the beginning of the document hides the reason a row matched.
// Keep the hit near the start of the two-line snippet without clipping IDs.
export function snippet(text,term){
  const key=term.trim()
  if(!key)return text
  const at=text.toLocaleLowerCase().indexOf(key.toLocaleLowerCase())
  if(at<12)return text
  let start=at-9
  while(start>0&&/[\w.,-]/.test(text[start-1]))start--
  if(!start)return text
  if(/[\uDC00-\uDFFF]/.test(text[start]))start--
  return '…'+text.slice(start)
}

// Windows may insert spaces between individual Han characters. Normalize only
// that visual spacing, never a newline, an amount, an identifier or stored evidence.
export function scanBlock(block){
  return /^(?:图片|第 \d+ 页) · 本机识别(?: · 第 \d+ 至 \d+ 字)?$/u.test(block.where)
}

export function passageText(block,term=''){
  if(!scanBlock(block))return block.text
  const compact=block.text.replace(/(\p{Script=Han})[ \u3000]+(?=\p{Script=Han})/gu,'$1')
  const query=term.trim().toLocaleLowerCase()
  if(query&&!compact.toLocaleLowerCase().includes(query)&&block.text.toLocaleLowerCase().includes(query))
    return block.text
  return compact
}
