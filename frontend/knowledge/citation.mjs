// DSH renders ftkb: as an anchor. Its opaque URL is only a locator, never a
// trusted origin. The live Agent document must belong to this exact gateway.
export function sourceLink(event, origin){
  const link=event.target?.closest?.('a[href]')
  if(!link)return null
  let url
  try{url=new URL(link.href)}catch{return null}
  const legacy=url.origin===origin&&url.pathname==='/api/knowledge/cite'
  if(!legacy&&url.protocol!=='ftkb:')return null
  event.preventDefault()
  event.stopImmediatePropagation()
  if(!event.isTrusted||event.button!==0)return null
  const page=link.ownerDocument.defaultView
  if(!page||origin==='null'||page.origin!==origin||page.location.origin!==origin)return null
  if(legacy){
    const old=/^#(?:(case|general)-)?v\d{1,15}-r\d{1,8}(?:-b\d{1,8}-(\d{1,8})-(\d{1,8}))?$/.exec(url.hash)
    if(url.search||url.username||url.password||!old||old[2]&&Number(old[2])>=Number(old[3]))return null
    return {legacy:true}
  }
  const match=/^ftkb:((case|general)-v([1-9]\d{0,15})-r(\d{1,8})(?:-b(\d{1,8})-(\d{1,8})-(\d{1,8}))?-[0-9a-f]{64})$/.exec(url.href)
  if(!match||!Number.isSafeInteger(Number(match[3]))||match[5]&&Number(match[6])>=Number(match[7]))return null
  return {scope:match[2],locator:match[1]}
}

// Offsets count Unicode code points in the physical row, including coordinate
// labels. A full-text search could select a shorter code inside an earlier cell.
export function citationFocus(block, position){
  const [,start,end]=position
  let offset=0
  const cells=block.cells||[{coordinate:null,value:block.text}]
  for(const {coordinate,value} of cells){
    const chars=Array.from(value)
    if(coordinate)offset+=coordinate.length+1 // materials.sections: "A1　value | D1　value"
    if(start>=offset&&start<end&&end<=offset+chars.length){
      const a=start-offset,b=end-offset
      return {coordinate,before:chars.slice(0,a).join(''),term:chars.slice(a,b).join(''),after:chars.slice(b).join('')}
    }
    offset+=chars.length+3
  }
  return null
}
