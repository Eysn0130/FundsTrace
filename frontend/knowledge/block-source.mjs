import {
  BlockNoteEditor, BlockNoteSchema, createExtension, createInlineContentSpec, createStyleSpec, defaultBlockSpecs,
  defaultInlineContentSpecs, defaultStyleSpecs
} from '@blocknote/core'
import {zh} from '@blocknote/core/locales'
import {rewriteWiki,shieldPipes} from './wiki-links.mjs'
import {insertOrUpdateBlockForSlashMenu, SuggestionMenu} from '@blocknote/core/extensions'

// Only expose blocks which have a Markdown representation. Files stay in
// the verified originals service. A wiki link is data, never a browser URL.
const wiki=createInlineContentSpec(
  {type:'wiki',propSchema:{syntax:{default:''},label:{default:''}},content:'none'},
  {render(item){
    const dom=document.createElement('span')
    dom.className='reference-token'
    dom.dataset.target=item.props.syntax.slice(2,-2).split('|')[0]
    dom.textContent=item.props.label
    dom.title=item.props.label+' · Ctrl 单击打开'
    dom.setAttribute('role','link')
    dom.tabIndex=0
    return {dom}
  }}
)
const {audio,file,image,video,toggleListItem,...supported}=defaultBlockSpecs
const {bold,italic,code,strike}=defaultStyleSpecs
const highlight=createStyleSpec({type:'highlight',propSchema:'boolean'},
  {render:()=>({dom:document.createElement('mark')})})
export const schema=BlockNoteSchema.create({
  blockSpecs:supported,styleSpecs:{bold,italic,code,strike,highlight},inlineContentSpecs:{...defaultInlineContentSpecs,wiki}
})
export const wikiNode=(syntax,label)=>({type:'wiki',props:{syntax,label}})

// BlockNote 0.46.2 reads two preceding characters for a two-character
// trigger, so the second bracket only opens the menu at a block boundary.
const wikiInput=createExtension(({editor})=>({
  key:'wikiInput',
  mount({dom,signal}){
    const menu=editor.getExtension(SuggestionMenu)
    dom.addEventListener('beforeinput',event=>{
      if(event.inputType!=='insertText'||(event.data!=='['&&event.data!=='[['))return
      if(!event.cancelable||event.defaultPrevented||event.isComposing||editor.headless||
         editor.prosemirrorView.composing||!editor.isEditable||!editor.isFocused()||menu.shown())return
      const {empty,from,$from}=editor.prosemirrorState.selection
      const single=event.data==='['
      if(!empty||(single&&!$from.nodeBefore?.text?.endsWith('[')))return
      if($from.parent.type.spec.code||editor.getActiveStyles().code)return
      event.preventDefault()
      // Let the menu own the whole trigger and clear exactly its query on
      // selection. Replacing the first bracket must not create an undo step.
      editor.transact(tr=>{
        if(single)tr.delete(from-1,from)
        menu.openSuggestionMenu('[[',{deleteTriggerCharacter:true})
      })
    },{signal})
  }
}))

export function newEditor(blocks=undefined){
  return BlockNoteEditor.create({
    schema,dictionary:zh,initialContent:blocks?.length?blocks:undefined,trailingBlock:false,
    extensions:[wikiInput()],
    tabBehavior:'prefer-indent',
    domAttributes:{editor:{'aria-label':'笔记正文',role:'textbox','aria-multiline':'true',spellcheck:'false'}},
    // Never import external images, markup or file attachments from a paste.
    pasteHandler:({event,editor})=>{
      const text=event.clipboardData?.getData('text/plain')
      event.preventDefault()
      if(text)editor.insertInlineContent(text)
      return true
    }
  })
}

// A Markdown table always has a header. Only new tables get this default.
// Otherwise the generic exporter prepends an extra empty row on first save.
/** @param {ReturnType<typeof newEditor>} editor */
export function insertTable(editor){
  return insertOrUpdateBlockForSlashMenu(editor,{
    type:'table',content:{type:'tableContent',headerRows:1,
      rows:[{cells:['','','']},{cells:['','','']}]}
  })
}

function mapContent(blocks,inline){
  return blocks.map(block=>{
    let content=block.content
    if(Array.isArray(content))content=inline(content,block)
    else if(content?.type==='tableContent')content={...content,rows:content.rows.map(row=>({
      ...row,cells:row.cells.map(cell=>Array.isArray(cell)?inline(cell,block):{...cell,content:inline(cell.content,block)})
    }))}
    return {...block,content,children:mapContent(block.children||[],inline)}
  })
}

function markup(raw){
  const input=shieldPipes(raw)
  return window.marked.parse(input,{async:false,gfm:true}).trim()
}

// The Markdown document is authoritative. Only serialize edited blocks.
// Temporary markers protect wiki links, highlights and blank checklist items
// during conversion. No marker may survive into a draft, a save or an export.
function codec(){
  const prefix='KB'+crypto.randomUUID().replaceAll('-','')+'Q'
  const tokens=[]
  function mark(value){tokens.push(value);return prefix+(tokens.length-1)+'Z'}
  const token=new RegExp('('+prefix+'[0-9]+Z)','g')
  function value(s){return tokens[Number(s.slice(prefix.length,-1))]}
  return {prefix,mark,token,value}
}

export function writeBlocks(editor){
  const c=codec()
  const blocks=mapContent(editor.document,(items,block)=>{
    if(!items.length&&block.type==='checkListItem')return [{type:'text',text:c.mark(''),styles:{}}]
    return items.map(item=>{
      if(item.type==='wiki')return {type:'text',text:c.mark(item.props.syntax),styles:{}}
      if(item.type!=='text'||!item.styles?.highlight)return item
      const {highlight,...styles}=item.styles
      return {...item,text:c.mark('==')+item.text+c.mark('=='),styles}
    })
  })
  const text=editor.blocksToMarkdownLossy(blocks).replace(c.token,word=>c.value(word))
  if(text.includes(c.prefix))throw Error('无法无损保存该双链。')
  // GFM treats an empty line between consecutive numbered items as
  // paragraphs inside those items. Keep a contiguous list compact.
  const md=text.replace(/\n$/,'')
  return /^(?: {4}|\x60{3}|~{3})/m.test(md)?md:
    md.replace(/^(\d+[.)] [^\n]+)\n\n(?=\d+[.)] )/gm,'$1\n')
}

let converter
export function readBlocks(raw,book){
  // A Markdown extension unsupported by the editor must never prevent
  // opening the note. The caller keeps the source byte-for-byte on fallback.
  try{return convert(raw,book)}
  catch{return null}
}

function convert(raw,book){
  if(!raw.trim())return undefined
  if(/<\/?[a-z!]|!\[|^[ \t]*[\x60~]{3}.*\[\[/im.test(raw))return null
  const c=codec()
  const encoded=rewriteWiki(raw,(_,ref)=>c.mark('[['+ref+']]'))
    .replace(/^([ \t]*[-+*] +\[[ xX]\])[ \t]*$/gm,(_,before)=>before+' '+c.mark(''))
  converter??=newEditor()
  const input=converter.tryParseMarkdownToBlocks(encoded)
  const blocks=mapContent(input,(items,block)=>items.flatMap(item=>{
    if(item.type!=='text')return [item]
    return item.text.split(c.token).flatMap((s,i)=>{
      if(i%2===0){
        if(!s)return []
        if(item.styles?.code||block.type==='codeBlock')return [{...item,text:s}]
        return s.split(/(==(?:[^=\n]|=(?!=))+==)/g).flatMap((part,j)=>!part?[]:j%2?
          [{...item,text:part.slice(2,-2),styles:{...item.styles,highlight:true}}]:[{...item,text:part}])
      }
      const syntax=c.value(s)
      if(!syntax)return []
      const [key,alias]=syntax.slice(2,-2).split('|')
      const page=book.lookup(key)
      return page&&block.type!=='codeBlock'&&!Object.keys(item.styles||{}).length
        ?[wikiNode(syntax,alias||page.label)]:[{...item,text:syntax}]
    })
  }))
  if(JSON.stringify(blocks).includes(c.prefix))return null
  const exported=writeBlocks({document:blocks,blocksToMarkdownLossy:b=>converter.blocksToMarkdownLossy(b)})
  return markup(raw)===markup(exported)?blocks:null
}
