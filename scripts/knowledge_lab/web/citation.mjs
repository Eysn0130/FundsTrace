// Called synchronously in the home frame's capture phase. Let its normal
// browser handle every link outside this one local route.
export function sourceLink(event, origin){
  const link=event.target?.closest?.('a[href]')
  if(!link||link.origin!==origin||link.pathname!=='/__lab/knowledge/cite')return null
  event.preventDefault()
  event.stopImmediatePropagation()
  if(!event.isTrusted||event.button!==0||link.search||link.username||link.password)return null
  const match=link.hash.match(/^#(?:(case|general)-)?v(\d+)-r(\d+)(?:-b(\d+)-(\d+)-(\d+))?$/)
  if(!match)return null
  const [scope,revision,ordinal]=[match[1]||'case',Number(match[2]),Number(match[3])]
  const point=match[4]===undefined?null:match.slice(4).map(Number)
  if(![revision,ordinal,...(point||[])].every(Number.isSafeInteger))return null
  if(point&&point[1]>=point[2])return null
  return {scope,revision,ordinal,point}
}
