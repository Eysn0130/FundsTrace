// 知识库查证 in the Agent panel: Electron Main registers a model provider and a preset in a case Host, answers the
// provider's questions over the Host's existing parent pipe and asks the data service (/api/knowledge/home) with the
// session token only Main holds. No desktop bootstrap, database handle or model credential crosses that pipe.
// The provider is used only when the user picks it in the model menu; ordinary chat keeps its own model and tools.
import http from 'node:http'
import {setTimeout as sleep} from 'node:timers/promises'
import {fileURLToPath} from 'node:url'

function call(port,header,bootstrap,request) {
  return new Promise((resolve,reject)=>{
    const data=JSON.stringify(request)
    const outbound=http.request({hostname:'127.0.0.1',port,method:'POST',path:'/api/knowledge/home',
      headers:{[header]:bootstrap,'x-ftkb-owner':'desktop-main','content-type':'application/json',
        'content-length':Buffer.byteLength(data)},agent:false},res=>{
      let buf=''
      res.setEncoding('utf8')
      res.on('data',s=>{buf+=s;if(buf.length>65536)res.destroy()})
      res.on('error',()=>reject(Error('Knowledge service interrupted')))
      res.on('end',()=>{
        try{
          if(res.statusCode!==200)throw Error('Unavailable')
          resolve(JSON.parse(buf))
        }catch{reject(Error('Knowledge service unavailable'))}
      })
    })
    outbound.setTimeout(12000,()=>outbound.destroy(Error('Knowledge service timeout')))
    outbound.on('error',()=>reject(Error('Knowledge request interrupted')))
    outbound.end(data)
  })
}

// Mounted on every case Host of an installation that has the knowledge engine, without asking the data service
// first: a Host start never waits on the knowledge base, and a library bound later still answers. Each question
// checks the bound case (same incarnation) and the product Qwen before anything starts.
export function homeRoute(options,port,header,bootstrap,origin){
  if((options.role||'case')!=='case')return undefined
  const {caseId,caseKey,signal}=options
  const ask=body=>call(port,header,bootstrap,{...body,case:String(caseId)})
  const policies=['qwen35-9b','general-qwen35-9b'].map(model=>({
    provider:'fundstrace-knowledge',model,headroomTokens:512,maxTokens:768
  }))
  return {
    entry:{id:'fundstrace-knowledge',name:fileURLToPath(new URL('./home-provider.mjs',import.meta.url))},
    // A preset of its own with its own compaction policy; the shipping presets stay intact and stay the default.
    // This single-turn route advertises no shell/browser tools.
    preset:{id:'preset-fundstrace-knowledge',name:'@deepseek-ai/dsh-agent-preset',config:{
      id:'fundstrace-knowledge',name:'知识库查证',order:10,plugins:[
        {id:'persona',name:'@deepseek-ai/dsh-persona',config:{
          prefix:'仅查阅所选知识库，按资料范围核实并标注出处。',complete:true,includeRuntimeContext:false}},
        {id:'compaction',name:'cordis:group',group:true,isolate:{compaction:true},config:[
          {id:'compaction-basic',name:'@deepseek-ai/dsh-compaction-basic',config:{modelPolicies:policies}}
        ]}
      ]}},
    attach(child){
      const pending=new Map()
      function abort(id){
        pending.get(id)?.abort()
        pending.delete(id)
      }
      const stop=()=>{for(const id of pending.keys())abort(id)}
      signal.addEventListener('abort',stop,{once:true})
      child.once('exit',()=>{signal.removeEventListener('abort',stop);stop()})
      child.on('message', async message=>{
        const id=message?.id
        if(signal.aborted || typeof id!=='string'||!/^[a-f0-9-]{36}$/.test(id))return
        if(message.type==='ftkb.cancel'){abort(id);return}
        if(message.type!=='ftkb.query'||pending.has(id)||typeof message.question!=='string'
          || message.question.length>1200||message.model!=='9b'
          || !['case','general'].includes(message.scope))return
        const route=message.scope
        const controller=new AbortController()
        pending.set(id,controller)
        const reply=text=>{
          if(!signal.aborted && !controller.signal.aborted && child.connected)
            child.send({type:'ftkb.result',id,text},()=>{})
        }
        let done=false
        try{
          const scope=await ask({op:'catalog'})
          if(!scope.enabled){done=true;reply(scope.text||'当前案件没有挂载知识库。');return}
          if(scope.case_key!==caseKey){done=true;reply('案件已变更，请重新打开本案后再查证。');return}
          if(!scope.nine){done=true;reply('本机 Qwen 模型尚未就绪，下载完成后即可查证。');return}
          let res=await ask({op:'start',id,scope:route,question:message.question,model:message.model,skipped:message.skipped})
          while(res.busy){
            await sleep(850,undefined,{signal:controller.signal})
            res=await ask({op:'status',id,scope:route})
          }
          if(res.references?.length && res.scope!==route)throw Error('Stale source scope')
          done=true
          // Only links assembled below are source controls. Never interpret a model-supplied
          // Markdown link, image or HTML tag as a trusted citation.
          const answer=res.text.replace(/[\\[\]<>]/g,'\\$&')
          let text=route==='general'?'**通用资料 · 仅供参考**\n\n'+answer:answer
          // Links contain only the scope, revision, document number and optional numeric offsets.
          if(res.references?.length&&/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)){
            const links=res.references.map(({name,ordinal,position})=>{
              const label=name.replace(/[\x60*_~<>\[\]\\]/g,'\\$&')
              const location=position?'-b'+position.join('-'):''
              return '['+label+']('+origin+'/api/knowledge/cite#'+route+'-v'+res.revision+'-r'+ordinal+location+')'
            })
            text+='\n\n'+res.caption+(route==='general'?' · 通用知识库 v':' · 本案知识库 v')+res.revision+'\n\n'+links.join('　')
          }
          reply(text)
        }catch{reply('本次查证未完成。请确认当前案件和知识库版本。')}
        finally{
          pending.delete(id)
          if(!done)await ask({op:'cancel',id,scope:route}).catch(()=>{})
        }
      })
    }
  }
}
