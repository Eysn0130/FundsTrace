// The child sends only task labels, status, next occurrences and acknowledged delivery times.
export function connectScheduleHost(host,redraw,onClose){
  const seat=document.createElement('section');
  const content=document.querySelector('#content');
  content.before(seat);
  seat.setAttribute('aria-label','DSH 自动化');
  const state={tasks:null,history:null,more:false,partial:false,error:'',historyError:false,manager:false};
  const disposeFrame=host.mountScheduleHost(window,seat,onClose);
  const frame=seat.querySelector('iframe');
  // Live mode assigns the case frame's address after the Harness binding opens; it shares this page's origin.
  const origin=new URL(frame.getAttribute('src')||location.href).origin;
  function post(type){frame.contentWindow.postMessage({type:'fundstrace-schedule:'+type},origin)}
  function showManager(value){
    state.manager=value;seat.hidden=!value && state.tasks!==null;
    seat.style.flex=value?'1':'';
    frame.style.cssText=value?'width:100%;height:100%;display:block;border:0':'';
    content.hidden=value;
  }
  function receive(event){
    if(event.source!==frame.contentWindow||event.origin!==origin)return;
    const msg=event.data;
    switch(msg?.type){
      case 'fundstrace-schedule:catalog':
        state.tasks=msg.tasks;state.error='';showManager(state.manager);break;
      case 'fundstrace-schedule:history':
        state.history=msg.records;state.more=msg.more;state.partial=msg.partial;state.historyError=msg.error;break;
      case 'fundstrace-schedule:manager':showManager(true);break;
      case 'fundstrace-schedule:manage-error':state.error='任务管理器不可用';break;
      case 'fundstrace-settings:unavailable':
      case 'fundstrace-schedule:error':
      case 'fundstrace-schedule:denied':
        state.error='无法读取 DSH 自动化任务';state.tasks=null;state.history=null;showManager(false);break;
      default:return;
    }
    redraw();
  }
  window.addEventListener('message',receive);
  return {state,post,closeManager(){if(!state.manager)return false;showManager(false);redraw();return true},
    dispose(){window.removeEventListener('message',receive);content.hidden=false;disposeFrame();seat.remove()}};
}
