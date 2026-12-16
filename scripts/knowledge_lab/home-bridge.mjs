// Executed only by the isolated Electron Main. Use the Host's existing parent pipe.
// No desktop bootstrap, database access handle or model credential crosses that pipe.
import http from 'node:http'
import {setTimeout as sleep} from 'node:timers/promises'
import {fileURLToPath} from 'node:url'

function call(port,header,bootstrap,request) {
  return new Promise((resolve,reject)=>{
    const data=JSON.stringify(request)
    const outbound=http.request({hostname:'127.0.0.1',port,method:'POST',path:'/__lab/knowledge/home',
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

export async function homeRoute(options,port,header,bootstrap,origin){
  if((options.role||'case')!=='case')return undefined
  const {caseId,caseKey,signal}=options
  const ask=body=>call(port,header,bootstrap,{...body,case:String(caseId)})
  const scope=await ask({op:'catalog'})
  if(!scope.enabled || scope.case_key!==caseKey || signal.aborted)return undefined
  const model=scope.nine?'qwen35-9b':'qwen35-4b'
  const models=scope.nine?['qwen35-9b','qwen35-4b']:['qwen35-4b']
  const policies=[...models,...models.map(id=>'general-'+id)].map(model=>({
    provider:'fundstrace-knowledge',model,headroomTokens:512,maxTokens:768
  }))
  return {
    entry:{id:'fundstrace-knowledge',name:fileURLToPath(new URL('./home-provider.mjs',import.meta.url)),config:{nine:scope.nine}},
    // Web's root compaction row is disabled. A case-specific preset owns its own policy.
    // Keep the shipping presets intact. This single-turn route advertises no shell/browser tools.
    preset:{id:'preset-fundstrace-knowledge',name:'@deepseek-ai/dsh-agent-preset',config:{
      id:'fundstrace-knowledge',name:'知识库查证',order:10,plugins:[
        {id:'persona',name:'@deepseek-ai/dsh-persona',config:{
          prefix:'仅查阅所选知识库，按资料范围核实并标注出处。',complete:true,includeRuntimeContext:false}},
        {id:'compaction',name:'cordis:group',group:true,isolate:{compaction:true},config:[
          {id:'compaction-basic',name:'@deepseek-ai/dsh-compaction-basic',config:{modelPolicies:policies}}
        ]}
      ]}},
    overlay:'- id: agent-default-model\n  config:\n    provider: fundstrace-knowledge\n    model: '+model+
      '\n- id: agent-preset-registry\n  config:\n    default: fundstrace-knowledge\n',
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
          || message.question.length>1200||!['4b','9b'].includes(message.model)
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
              return '['+label+']('+origin+'/__lab/knowledge/cite#'+route+'-v'+res.revision+'-r'+ordinal+location+')'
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
