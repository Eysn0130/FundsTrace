import assert from 'node:assert/strict';
import {test} from 'node:test';
import {connectBotSessions} from '../../docs/prototypes/agent-workbench/bot/session.js';

function deferred(){
  let resolve;
  const promise=new Promise(done=>{resolve=done});
  return {promise,resolve};
}
function eventStream(row){
  return new Response('event: snapshot\ndata: '+JSON.stringify(row)+'\n\n');
}
for(const [action,switchAfterAck] of [['run',false],['goal',false],['run',true]]){
  test('background completion after a late idle snapshot: '+action+', switchAfterAck='+switchAfterAck,async t=>{
    class Events extends EventTarget{
      constructor(){super();Events.latest=this}
      close(){}
    }
    t.mock.method(globalThis,'fetch');
    const previous=Object.getOwnPropertyDescriptor(globalThis,'EventSource');
    Object.defineProperty(globalThis,'EventSource',{value:Events,configurable:true});
    t.after(()=>{if(previous)Object.defineProperty(globalThis,'EventSource',previous);else delete globalThis.EventSource});
    const admitted=deferred(),firstRead=deferred(),updated=deferred();
    const idle={epoch:'one',version:1,turn:1,phase:'done',running:false,available:true};
    let reads=0;
    globalThis.fetch.mock.mockImplementation(async(url,options)=>{
      if(options.method==='POST')return admitted.promise;
      if(++reads===1)return firstRead.promise;
      return eventStream({...idle,version:4,turn:2});
    });
    const session={id:'A'};
    const manager=connectBotSessions({state(){},base(){return 'idle'}},12345,s=>{if(s===session)updated.resolve()});
    manager.select(session);Events.latest.dispatchEvent(new MessageEvent('snapshot',{data:JSON.stringify(idle)}));
    const operation=manager.perform(session,action);
    if(!switchAfterAck)manager.select({id:'B'});
    admitted.resolve(Response.json(action==='run'?{messageId:'accepted'}:{ok:true}));await operation;
    if(switchAfterAck)manager.select({id:'B'});
    // Even an earlier idle+available sample is stale if a newer user turn has been admitted.
    firstRead.resolve(eventStream(idle));
    await Promise.race([updated.promise,new Promise((_,reject)=>{const timer=setTimeout(()=>reject(Error('no completion')),3300);timer.unref()})]);
    assert.equal(Boolean(session.unread),action==='run');
    assert.equal(reads,action==='run'?2:1);
    manager.show(false);
  });
}
