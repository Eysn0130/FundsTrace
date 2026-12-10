// Offline acceptance fixture loaded only into the test's private DSH profile.
import {mkdir} from 'node:fs/promises';
import {createRequire} from 'node:module';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
export function apply(ctx){
  if(!process.send||!process.env.FT_HISTORY_FIXTURE||process.env.DSH_HOME!==path.join(process.env.FT_HISTORY_FIXTURE,'data','agent-harness','dsh'))throw Error('Expected isolated test profile');
  ctx.inject(['sessions','sessionPersistence','workspaceRegistry','sessionTitle'],host=>{
    process.on('message',async packet=>{
      if(packet!=='seed-history')return;
      try{
        const require=createRequire(process.argv[1]);
        const {createUserMessage,createAssistantMessage}=await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-llm')));
        const receipt={};
        for(const key of ['A','B','unbound']){
          const cwd=path.join(process.env.FT_HISTORY_FIXTURE,'workspace-'+key);await mkdir(cwd,{recursive:true});
          const w=await host.workspaceRegistry.create(cwd,'合成工作区 '+key);
          const s=host.sessions.create('journal-'+key,{meta:{cwd:w.path}}),writer=await host.sessionPersistence.create(s.header);
          try{
            await w.attachSession(s.id);host.sessionTitle.rename(s,'同名会话');
            for(let turn=1;turn<=32;turn++){
              s.append('turn/start',{turn});s.append('step/start',{turn,step:1});
              const user=createUserMessage({source:{kind:'user'},content:[{type:'text',text:'合成提问 '+key+' '+turn}]});
              const assistant=createAssistantMessage({source:{provider:'synthetic',model:'fixture'},content:[{type:'reasoning',text:'不应检索的内部文本'},{type:'text',text:'合成答复 '+key+' '+turn+(turn===17?' 银杏校验词':'')}]});
              s.append('user/message',user,{surfaceOp:'append'});
              const event=s.append('assistant/message',{turn,step:1,message:assistant,stream:[]},{surfaceOp:'append'});
              if(turn===17)receipt[key]={workspaceId:w.id,sessionId:s.id,messageId:assistant.id,seq:event.seq};
              s.append('step/end',{turn,step:1});s.append('turn/end',{turn,reason:{kind:'completed'}});
            }
            await host.sessions.flush(s);
          }finally{await writer.close()}
        }
        process.send({receipt});
      }catch(e){process.send({failure:String(e)})}
    });
    process.send({fixtureReady:true});
  });
}
