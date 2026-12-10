// Local SDK acceptance profile. Only phase metadata for this isolated SDK leaves fd 3.
import { Socket } from 'node:net';
import { createInterface } from 'node:readline';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
const runtime=createRequire(process.env.FT_DSH_ENTRY);
const {createUserMessage}=await import(pathToFileURL(runtime.resolve('@deepseek-ai/dsh-llm')).href);
const archive=await import(pathToFileURL(runtime.resolve('@deepseek-ai/dsh-session-log-export')).href);
const events=new Socket({fd:3,readable:false,writable:true});
const output=value=>events.write(JSON.stringify(value)+'\n');
const recoverable=new Set(['RATE_LIMIT','SERVER','TIMEOUT','TRANSPORT','EMPTY_RESPONSE','STREAM_CLOSED']);

const terminalPhase = new Map(Object.entries({
  completed: 'done', aborted: 'cancel', blocked: 'blocked', error: 'failed',
  'max-tokens': 'limit', interrupted: 'interrupted', forked: 'forked',
}));

export const inject=['agents','commands'];
export function apply(ctx) {
  const sessions = new Map();
  function owned(session) {
    let s = sessions.get(session.id);
    if (!s) {
      s = { session, turn: 0, step: 0, seq: -1, open: false, pending: new Set(), phase: 'ready', revision: -1, attempt: null };
      sessions.set(session.id, s);
    }
    if (s.session === session) return s;
  }
  function phase(s, next, force = false) {
    if (s.phase === next && !force) return;
    s.phase = next;
    output({sessionId:s.session.id,turn:s.turn,phase:next,running:s.open,ending:s.ending??null});
  }
  ctx.on('session/event', (session, event) => {
    const s = owned(session);
    if (!s || event.seq <= s.seq) return;
    s.seq = event.seq;
    const d = event.data;
    if(event.type==='agent/inbox/spliced' && d.target==='next-turn'){
      const pending=s.queue??=[];
      pending.splice(d.start,d.removedCount??0,...d.inserted);
      output({sessionId:session.id,queued:pending.filter(m=>m.source.kind==='user').map(m=>m.id)});
    }
    if(event.type==='plan/mode')output({sessionId:session.id,plan:d.active});
    if(event.type==='user/message' && event.surfaceOp==='append' &&
       ((d.source.kind==='user' && d.content.length) || d.source.kind==='retry'))s.admitted=true;
    if(event.type==='step/start'||event.type==='assistant/message')s.failedAttempt=false;
    if(event.type==='assistant/attempt')s.failedAttempt=true;
    if (event.type === 'turn/start' && d.turn > s.turn) {
      s.admitted=false;s.failedAttempt=false;s.ending=null;
      s.turn = d.turn; s.step = 0; s.open = true; s.attempt = null; s.pending.clear();
      phase(s, 'accepted', true);
      return;
    }
    if (!s.open || d.turn !== s.turn) return;
    if (event.type === 'turn/end') {
      s.ending=d.reason.kind==='error' && recoverable.has(d.reason.error?.code) && s.admitted && s.failedAttempt ? event.seq : null;
      s.open = false; s.pending.clear(); s.attempt = null;
      phase(s, terminalPhase.get(d.reason.kind) ?? 'unrecognized', true);
    } else if (event.type === 'step/start' && d.step > s.step) {
      s.step = d.step; s.attempt = null;
      phase(s, s.pending.size ? 'tool' : 'accepted');
    } else if (d.step === s.step && event.type === 'tool/call') {
      s.pending.add(d.callId); phase(s, 'tool');
    } else if (d.step === s.step && event.type === 'tool/result' && s.pending.delete(d.message.toolCallId)) {
      phase(s, s.pending.size ? 'tool' : 'resume');
    }
  }, {global:true});
  ctx.on('agent/assistant-stream', ({agent, frame}) => {
    const s = owned(agent.session);
    if (!s?.open || frame.revision < s.revision) return;
    if (frame.type === 'start') {
      if (frame.turn !== s.turn || frame.step !== s.step || frame.revision <= s.revision) return;
      s.revision = frame.revision; s.attempt = frame.attemptId; s.index = -1;
      if (!s.pending.size) phase(s, 'accepted');
      return;
    }
    if (frame.revision <= s.revision || s.attempt !== frame.attemptId) return;
    s.revision = frame.revision;
    if (frame.type === 'end') {
      s.attempt = null;
      if (frame.outcome.kind === 'abandoned' && !s.pending.size) phase(s,'accepted');
    } else if (frame.index > s.index) {
      s.index = frame.index;
      if (s.pending.size || typeof frame.chunk.text !== 'string' || !frame.chunk.text.length) return;
      if (frame.chunk.type === 'reasoning-delta') phase(s, 'thinking');
      else if (frame.chunk.type === 'text-delta') phase(s, 'stream');
    }
  }, {global:true});

  const controls=createInterface({input:new Socket({fd:4,readable:true,writable:false})});
  ctx.on('dispose',()=>controls.close());
  controls.on('line',async line=>{
    const cmd=JSON.parse(line);
    try{
      const agent=ctx.agents.get(cmd.sessionId),s=agent&&owned(agent.session);
      if(!agent||!s)throw Error('no-session');
      let value={ok:true};
      if(cmd.action==='stop'||cmd.action==='steer'||cmd.action==='steer-queued'){
        if(!s.open||s.turn!==cmd.turn||agent.status!=='running')throw Error('stale-turn');
        if(cmd.action==='stop'){
          agent.cancel({kind:'user'},{keepInbox:true});
          if(s.open)phase(s,'stop');
        }else if(cmd.action==='steer'){
          const message=createUserMessage({content:[{type:'text',text:cmd.prompt}],source:{kind:'user'}});
          agent.steer(message);value.messageId=message.id;
        }else{
          const pending=[...agent.inbox.nextTurn].filter(m=>m.source.kind==='user');
          if(!pending.length)throw Error('empty-queue');
          for(const m of pending){if(!agent.inbox.nextTurn.some(item=>item.id===m.id))break;agent.inbox.remove(m.id);agent.steer(m)}
        }
      }else if(cmd.action==='continue'){
        await agent.runMaintenance(async()=>{
          if(s.ending==null||s.ending!==cmd.ending||agent.inbox.nextTurn.length||agent.inbox.nextStep.some(m=>m.source.kind==='user'))throw Error('not-retryable');
          agent.followup(createUserMessage({content:[],source:{kind:'retry'}}));
        });
      }else if(cmd.action==='export'){
        const deps=archive.sessionLogExportDeps(ctx),signal=new AbortController().signal;
        await archive.flushLiveSessionLog(deps,cmd.sessionId,signal);
        const log=await archive.readSessionLogText(deps.sessionPersistence,cmd.sessionId,signal);
        if(log==null)throw Error('no-log');
        const zip=archive.streamSessionLogZip(deps,log,cmd.sessionId,false,archive.DEFAULT_SESSION_LOG_COMPRESSION_LEVEL,signal);
        value.zip=Buffer.from(await new Response(zip).arrayBuffer()).toString('base64');
      }else if(cmd.action==='command'){
        const execution=await ctx.commands.execute(agent,cmd.line,[],new AbortController().signal);
        if(!execution||execution.result?.kind==='error')throw Error('command-refused');
        value.goal=Boolean(ctx.get('goals')?.get(agent));
      }else throw Error('unknown-action');
      output({ack:cmd.id,value});
    }catch(error){output({ack:cmd.id,error:String(error.message).slice(0,240)})}
  });
}
