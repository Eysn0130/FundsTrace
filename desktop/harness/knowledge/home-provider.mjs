// Official Web Host extension point (registered by home-bridge.mjs). The data service's isolated worker owns retrieval
// and verification; this adapter only forwards the user's latest question to Main and streams back the checked answer.
import {randomUUID} from 'node:crypto'
import {createRequire} from 'node:module'
import {pathToFileURL} from 'node:url'

const resolve=createRequire(process.argv[1]).resolve
const {LlmAdapter}=await import(pathToFileURL(resolve('@deepseek-ai/dsh-llm')).href)
const provider='fundstrace-knowledge'
export const inject=['llm']

function request(model, question, signal, skipped, scope) {
  const id=randomUUID()
  return new Promise((accept,reject)=>{
    signal?.throwIfAborted()
    function finish(error, value) {
      process.off('message',receive)
      signal?.removeEventListener('abort',cancel)
      clearTimeout(limit)
      if(error)reject(error)
      else accept(value)
    }
    function receive(m){
      if(m?.type!=='ftkb.result'||m.id!==id)return
      if(typeof m.text!=='string')return finish(Error('所选知识库暂不可用。'))
      finish(null,m)
    }
    function cancel(){
      if(process.connected)process.send({type:'ftkb.cancel',id})
      finish(signal?.reason || Error('查证超时。'))
    }
    const limit=setTimeout(cancel,540_000)
    process.on('message',receive)
    signal?.addEventListener('abort',cancel,{once:true})
    if(!process.connected)return finish(Error('案件会话已结束。'))
    process.send({type:'ftkb.query',id,model,question,skipped,scope},e=>{if(e)finish(Error('未能连接所选知识库。'))})
  })
}

export function apply(ctx){
  // The product Qwen only.
  const catalog=['case','general'].map(scope=>({
    provider,id:(scope==='general'?'general-':'')+'qwen35-9b',
    name:'知识库查证 · '+(scope==='general'?'通用知识库':'本案知识库'),
    description:'本机 Qwen3.5 9B，只查'+(scope==='general'?'通用资料':'本案原文')+'，不转发历史对话',inputModalities:['text']
  }))
  class Knowledge extends LlmAdapter {
    providerInfo(){return {id:provider,name:'循迹 · 本机查证'}}
    async listModels(){return catalog}
    async resolveModel(key,id) {
      const found=catalog.find(item=>key===provider&&item.id===id)
      if(!found)throw Error('模型不在本机知识库目录中。')
      // No history reaches the knowledge base: stream() sends only the latest question. The window is the
      // Harness's measure for compaction, which a session switching here from ordinary chat prices with that
      // session's own compactor (default 64K headroom). An 8K window failed every such switch.
      return {...found,context:{contextWindow:262144},defaultMaxTokens:768}
    }
    async *stream(options) {
      await this.resolveModel(options.provider,options.model)
      // Runtime context, skills and notices can follow the human message with the same role.
      const latest=options.messages.findLast(message=>message.role==='user'&&message.source?.kind==='user')
      const blocks=latest?.content||[]
      const query=blocks.filter(x=>x.type==='text').map(x=>x.text).join('\n').trim()
      // The panel asks for an auxiliary conversation title separately. Do not start a second retrieval for it.
      let text
      if(options.purpose && !/title/i.test(options.purpose))throw Error('本机单问查证不支持自动改写会话。请新建对话继续。')
      if(options.purpose) text=(query.slice(0,30)||'知识库查证')
      else if(!query || query.length>600 || blocks.some(x=>x.type==='image'||x.type==='file'))
        text='知识库按当前问题查证。请先在知识库中添加文档，再输入 1 至 600 字的独立问题。'
      else {
        const skipped=options.messages.slice(options.messages.lastIndexOf(latest)+1).filter(x=>x.role==='user').length
        const route=options.model.startsWith('general-')?'general':'case'
        const result=await request(options.model.slice(-2),query,options.signal,skipped,route)
        options.signal?.throwIfAborted()
        text=result.text
      }
      yield {type:'block-start',index:0,blockType:'text'}
      yield {type:'text-delta',index:0,text}
      yield {type:'block-end',index:0,block:{type:'text',text}}
      yield {type:'finish',reason:{kind:'stop'}}
    }
  }
  ctx.llm.registerAdapter([provider],new Knowledge())
}
