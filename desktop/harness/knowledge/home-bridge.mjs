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
// first: a Host start never waits on the knowledge base. Each question connects the library of this Host's own case
// (same incarnation), whatever the pages show, and checks the product Qwen before anything starts.
export function homeRoute(options,port,header,bootstrap,origin){
  if((options.role||'case')!=='case')return undefined
  const {caseId,caseKey,signal}=options
  const ask=body=>call(port,header,bootstrap,{...body,case:String(caseId),case_key:caseKey})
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
      }
      const stop=()=>{for(const id of pending.keys())abort(id)}
      signal.addEventListener('abort',stop,{once:true})
      child.once('exit',()=>{signal.removeEventListener('abort',stop);stop()})
      child.on('message', async message=>{
        const id=message?.id
        if(signal.aborted || !child.connected || typeof id!=='string'||!/^[a-f0-9-]{36}$/.test(id))return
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
        const catalog=()=>ask({op:'catalog',id,scope:route})
        let ticket,done=false
        try{
          const scope=await catalog()
          controller.signal.throwIfAborted()
          if(!scope.enabled){reply(scope.text||'当前案件没有挂载知识库。');return}
          if(scope.case_key!==caseKey){reply('案件已变更，请重新打开本案后再查证。');return}
          if(!scope.nine){reply('本机 Qwen 模型尚未就绪，下载完成后即可查证。');return}
          if(typeof scope.binding!=='string'||!/^[a-f0-9]{64}$/.test(scope.binding))throw Error('No binding')
          ticket={id,scope:route,binding:scope.binding}
          let res=await ask({...ticket,op:'start',question:message.question,model:message.model,skipped:message.skipped})
          while(res.busy){
            await sleep(850,undefined,{signal:controller.signal})
            res=await ask({...ticket,op:'status'})
          }
          done=true
          controller.signal.throwIfAborted()
          // A refusal has no sources. Before releasing a completed answer, check that this
          // Host still owns the exact turn, including after an intervening undo/restore.
          if(res.references!==undefined){
            if(res.scope!==route||res.binding!==ticket.binding||!Array.isArray(res.references))
              throw Error('Stale answer')
            const current=await catalog()
            if(!current.enabled||current.case_key!==caseKey||current.binding!==ticket.binding)
              throw Error('Stale binding')
          }
          const answer=res.text.replace(/[\\[\]<>]/g,'\\$&')
          let text=route==='general'?'**通用资料 · 仅供参考**\n\n'+answer:answer
          if(res.references?.length||res.excerpts){
            // DSH interprets relative destinations as files. This absolute identifier is
            // consumed in capture phase, never registered as an OS or network protocol.
            const gateway=new URL(origin)
            if(gateway.origin!==origin||gateway.protocol!=='http:'||gateway.hostname!=='127.0.0.1'||!gateway.port)
              throw Error('Invalid gateway')
            const plain=value=>value.replace(/[\r\n]+/g,' ').replace(/[\\`*_~<>[\]|#&$]/g,'\\$&')
            // The words the question uses stand out in bold. Only the sentence itself is escaped text.
            const marked=({text:value,hits=[]})=>{
              // Offsets count characters, and a rare name character takes two places in a string.
              const chars=[...value],cut=(from,to)=>plain(chars.slice(from,to).join(''))
              let shown='',at=0
              for(const [start,end] of hits){
                if(!(start>=at&&end>start&&end<=chars.length))continue
                shown+=cut(at,start)+'**'+cut(start,end)+'**';at=end
              }
              return shown+cut(at)
            }
            const link=({name,ordinal,position,locator})=>{
              const point=position?'-b'+position.join('-'):''
              const prefix=route+'-v'+res.revision+'-r'+ordinal+point+'-'
              if(typeof locator!=='string'||!locator.startsWith(prefix)||
                !/^(case|general)-v[1-9]\d*-r\d+(?:-b\d+-\d+-\d+)?-[a-f0-9]{64}$/.test(locator))
                throw Error('Invalid locator')
              return '['+plain(name)+'](ftkb:'+locator+')'
            }
            const edition=(route==='general'?' · 通用知识库 v':' · 本案知识库 v')+res.revision
            if(res.excerpts){
              // The originals' own sentences. Their symbols are text here, never Markdown.
              const {lead,rows,notes}=res.excerpts
              text+=['',...rows.length?[lead,rows.map(row=>'- “'+marked(row)+'”'+(row.other?'（原句写的是其他编号）':row.bare?'（原句未写编号）':' ')+link(row)).join('\n')]:[],
                ...notes.map(note=>note.text+'\n\n'+note.files.map(link).join('　')),'原文摘录'+edition].join('\n\n')
            }else text+='\n\n'+res.caption+edition+'\n\n'+res.references.map(link).join('　')
          }
          reply(text)
        }catch{reply('本次查证未完成。请确认当前案件和知识库版本。')}
        finally{
          if(ticket&&!done)await ask({...ticket,op:'cancel'}).catch(()=>{})
          pending.delete(id)
        }
      })
    }
  }
}
