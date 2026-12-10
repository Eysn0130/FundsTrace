// Only opaque session IDs and phase metadata cross this preview boundary.
// Drafts, file contents and case identifiers stay in the workbench.
export function connectBotSessions(avatar, port, invalidate) {
  const origin = port ? 'http://127.0.0.1:' + port : '';
  let active, stream, visible = true;

  const background = new Map();
  let polling = false;
  async function snapshot(session,accept=()=>true) {
    const controller=new AbortController();
    const timeout=setTimeout(()=>controller.abort(),4000);
    try{
      const response=await fetch(origin+'/'+session.id+'/state',{credentials:'omit',signal:controller.signal});
      if(!response.ok)throw Error('状态不可用');
      const reader=response.body.getReader(),decoder=new TextDecoder();
      let data='';
      for(;;){
        const part=await reader.read();
        if(part.done)throw Error('状态未返回');
        data+=decoder.decode(part.value,{stream:true});
        let end;
        while((end=data.indexOf('\n\n'))>=0){
          const event=data.slice(0,end);data=data.slice(end+2);
          const line=event.split('\n').find(text=>text.startsWith('data: '));
          if(!line)continue;
          const row=JSON.parse(line.slice(6));
          if(accept(row))return row;
        }
        if(data.length>16384)throw Error('状态帧过大');
      }
    }finally{clearTimeout(timeout);controller.abort()}
  }
  async function pollBackground(){
    if(polling || !origin || !visible || !background.size)return;
    polling=true;
    try{
      for(const [session,seen] of [...background]){
        if(!visible)break;
        let row;try{row=await snapshot(session)}catch{continue}
        if(background.get(session)!==seen||session===active)continue;
        const old=session.botRow;
        if(old?.epoch===row.epoch && old.version>row.version)continue;
        session.botRow=row;
        if(!row.running && row.available && !session.submitting){
          const admitted=session.admittedAfter;
          if(admitted && admitted.epoch===row.epoch && row.turn<=admitted.turn)continue;
          background.delete(session);
          const completed=seen.epoch===row.epoch && (row.turn>seen.turn || (row.turn===seen.turn && seen.running));
          if(completed&&!session.archived){session.unread=true;session.touched=Date.now()}
          invalidate(session);
        }
      }
    }finally{polling=false;if(visible&&background.size)setTimeout(pollBackground,1200)}
  }
  function close() {
    stream?.close();
    stream = null;
  }
  function subscribe() {
    close();
    if (!active || !visible) return;
    const session = active;
    if (!origin) {
      avatar.state('ready', true);
      return;
    }
    session.botOnline = false;
    avatar.state('lost', true, session.botBase);
    const source = new EventSource(origin + '/' + session.id + '/state');
    stream = source;
    function receive(event, baseline) {
      if (source !== stream) return;
      const row = JSON.parse(event.data);
      const old = session.botRow;
      if (!baseline && old?.epoch !== row.epoch) return;
      if (old?.epoch === row.epoch && row.version < old.version) return;
      session.botOnline = true;
      session.botRow = row;
      if (baseline || old?.turn !== row.turn || old?.phase !== row.phase) {
        avatar.state(row.phase, baseline, session.botBase);
        if (row.phase !== 'lost') session.botBase = avatar.base();
      }
      invalidate();
    }
    source.addEventListener('snapshot', event => receive(event, true));
    source.onmessage = event => receive(event, false);
    source.onerror = () => {
      if (source !== stream) return;
      session.botOnline = false;
      avatar.state('lost', true, session.botBase);
      invalidate();
    };
  }

  return {
    select(session) {
      if (session === active) return;
      const seen=active?.botRow,admitted=active?.admittedAfter;
      if(seen && (seen.running || active.submitting || (admitted?.epoch===seen.epoch && seen.turn<=admitted.turn))){
        background.set(active,seen);
      }
      background.delete(session);active = session;
      subscribe();void pollBackground();
    },
    show(next) {
      if (next === visible) return;
      visible = next;
      subscribe();if(next)void pollBackground();
      invalidate();
    },
    snapshot,
    online(session) { return !origin || session.botOnline; },
    async perform(session, action, intent = '') {
      if (!origin) return action==='run' ? {ok:true} : null;
      const stopping=action==='stop';
      if (stopping ? session.stopPending : session.submitting) return null;
      session.operationVersion=(session.operationVersion||0)+1;
      if (stopping)session.stopPending=true;else session.submitting=true;
      invalidate();
      try {
        const row=session.botRow;
        const headers={'X-FT-Demo':'1'};
        if(row && Object.hasOwn(row,'running')){
          headers['X-FT-Turn']=String(row.turn);
          headers['X-FT-Ending']=String(row.ending??'');
          headers['X-FT-Intent']=intent;
        }
        const response=await fetch(origin+'/'+session.id+'/'+action,{
          method:'POST',credentials:'omit',headers,
        });
        if(!response.ok)return null;
        if(action==='export')return {zip:await response.blob()};
        const result=await response.json().catch(()=>({ok:true}));
        if(row && result.messageId && ['run','limit','fault'].includes(action)){
          session.admittedAfter={epoch:row.epoch,turn:row.turn};
        }
        return result;
      } catch {
        return null;
      } finally {
        if(stopping)session.stopPending=false;else session.submitting=false;
        invalidate();
      }
    },
  };
}
