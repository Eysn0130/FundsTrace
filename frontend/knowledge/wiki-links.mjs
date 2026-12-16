// The editor and the Python adapter use the same CommonMark syntax tree.
// A literal example is not a navigation target, including in lists or quotes.
import {parser} from '@lezer/markdown'

export function candidates(text){
  const matches=Array.from(text.matchAll(/\[\[([^\[\]\r\n]+)\]\]/g))
  if(!matches.length)return []
  const spans=[]
  parser.parse(text).iterate({enter({name,from,to}){
    if(name==='InlineCode'||name==='FencedCode'||name==='CodeBlock'){
      spans.push({from,to})
      return false
    }
  }})
  let cursor=0
  return matches.map(m=>{
    const from=m.index,to=from+m[0].length
    while(cursor<spans.length&&spans[cursor].to<=from)cursor++
    let start=from
    while(start>0&&text[start-1]==='\\')start--
    return {from,to,raw:m[0],ref:m[1].replaceAll('\\|','|'),
      link:(from-start)%2===0&&!(cursor<spans.length&&spans[cursor].from<to)}
  })
}

export function rewriteWiki(text,convert){
  const parts=[]
  let prev=0
  for(const {from,to,raw,ref,link} of candidates(text)){
    if(!link)continue
    parts.push(text.slice(prev,from),convert(raw,ref))
    prev=to
  }
  parts.push(text.slice(prev))
  return parts.join('')
}

// Pipes in inline or fenced code must not acquire Markdown table escapes.
export const shieldPipes=raw=>rewriteWiki(raw,(_,ref)=>'[['+ref.replaceAll('|','\\|')+']]')
