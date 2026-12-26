// Electron Main. The case Host is shared. Only the owner of the actual session/prompt
// RPC can lend a registration, never whichever window happens to be focused later.
import http from 'node:http';
import {randomUUID} from 'node:crypto';

function sidecar(port, bootstrap, body, timeout, stop) {
  return new Promise((resolve, reject) => {
    const data = JSON.stringify(body);
    const fail = () => reject(Error('Case query unavailable'));
    const req = http.request({hostname:'127.0.0.1', port, method:'POST', path:'/__desktop/canvas-query',
      agent:false, signal:AbortSignal.any([AbortSignal.timeout(timeout), ...stop ? [stop] : []]), headers:{'x-fundstrace-desktop':bootstrap,
        'x-ft-canvas-owner':'desktop-main', 'content-type':'application/json', 'content-length':Buffer.byteLength(data)}},
    res => {
      let raw = '';
      res.setEncoding('utf8');
      res.on('data', s => { raw += s; if (raw.length > 262144) { fail(); res.destroy(); } });
      res.on('error', fail);
      res.on('close', fail);
      res.on('end', () => {
        try { resolve({status:res.statusCode, result:JSON.parse(raw)}); }
        catch { fail(); }
      });
    });
    req.on('error', fail);
    req.end(data);
  });
}

// A document of the case folder for the Agent: its bytes come from the Host, and the sidecar's reader gives its words.
function readDocument(port, bootstrap, {kind, from, data}, signal) {
  return new Promise((resolve, reject) => {
    const fail = () => reject(Error('Document reader unavailable')), body = Buffer.concat([Buffer.from(JSON.stringify({kind, from}) + '\n'), Buffer.from(data, 'base64')]);
    const req = http.request({hostname:'127.0.0.1', port, method:'POST', path:'/__desktop/read-document', agent:false, signal:AbortSignal.any([AbortSignal.timeout(250_000), signal]),
      headers:{'x-fundstrace-desktop':bootstrap, 'x-ft-canvas-owner':'desktop-main', 'content-type':'application/octet-stream', 'content-length':body.length}}, res => {
      const parts = [];
      let size = 0;
      res.on('data', part => { parts.push(part); if ((size += part.length) > 1_048_576) { fail(); res.destroy(); } });
      res.on('error', fail);
      res.on('close', fail);
      res.on('end', () => { try { if (res.statusCode !== 200) throw Error(); resolve(JSON.parse(Buffer.concat(parts))); } catch { fail(); } });
    });
    req.on('error', fail);
    req.end(body);
  });
}

// `patience`: how long a question waits for the case to be ready. A read queues behind the pages' own, some seconds each
// on a large library, and never behind a write.
export function canvasBridge(port, bootstrap, caseKey, signal, patience = 20_000) {
  const ask = (body, timeout = 4000, stop) => sidecar(port, bootstrap, body, timeout, stop);
  return {
    attach(child) {
      let address;
      const tasks = new Map();
      const send = message => { if (child.connected) child.send(message, () => {}); };
      const refusals = new Map();
      // The Host must know before the prompt itself arrives over HTTP.
      function refuse(sessionId, named) {
        const id = randomUUID(), noted = Promise.withResolvers();
        refusals.set(id, noted);
        const timer = setTimeout(() => noted.resolve(false), 3000);
        send({type:'ftdb.refuse', id, sessionId, ...named});
        return noted.promise.finally(() => { clearTimeout(timer); refusals.delete(id); });
      }
      function revoke(id, expired = false) {
        const task = tasks.get(id);
        if (!task) return;
        tasks.delete(id);
        clearTimeout(task.timer);
        task.owner.signal.removeEventListener('abort', task.close);
        task.ready.resolve(false);
        send({type:'ftdb.withdraw', id, expired});
        void ask({method:'revoke', grant:task.grant}).catch(() => {});
      }
      const stop = () => { for (const id of tasks.keys()) revoke(id); };
      signal.addEventListener('abort', stop, {once:true});
      child.once('exit', () => { signal.removeEventListener('abort', stop); stop(); });
      child.on('message', async message => {
        if (message?.type === 'ftdb.refused') return refusals.get(message.id)?.resolve(true);
        if (message?.type === 'ftfile.read') {
          const {id} = message;
          if (typeof id !== 'string' || id.length > 64 || typeof message.data !== 'string' || message.data.length > 17_000_000) return;
          const result = await readDocument(port, bootstrap, message, signal).catch(() => null);
          return send({type:'ftfile.words', id, result});
        }
        const task = tasks.get(message?.id);
        if (!task) return;
        const {type, id, call, params} = message;
        if (type === 'ftdb.ready') return task.ready.resolve(true);
        if (type === 'ftdb.end') return revoke(id);
        if (type === 'ftdb.inserted' && !task.messageId) {
          task.messageId = message.messageId;
          clearTimeout(task.timer);
          // A tool call already under way may take a minute more.
          task.timer = setTimeout(() => {
            send({type:'ftdb.late', id});
            task.timer = setTimeout(() => revoke(id, true), 90_000);
          }, 1_710_000);
          return;
        }
        if (type === 'ftdb.claim') {
          if (message.sessionId !== task.owner.sessionId || message.requestId !== task.requestId
              || message.address !== address || task.claimed) return revoke(id);
          task.claimed = true;
          return;
        }
        // A model attempt may precede the first route check. Its ticket
        // neither claims the tool registration nor acknowledges delivery.
        if (type === 'ftdb.inference' && typeof call === 'string' && call.length <= 64) {
          const bound = task.messageId && message.messageId === task.messageId &&
            message.requestId === task.requestId && message.sessionId === task.owner.sessionId &&
            message.address === address;
          const reply = bound && await ask({method:'inference', grant:task.grant}, 15_000).catch(() => null);
          if (tasks.get(id) !== task) return;
          const value = reply?.status === 200 && reply.result?.ticket;
          const ticket = typeof value === 'string' && /^[0-9a-f]{64}$/.test(value) ? value : null;
          send({type:'ftdb.ticket', id, call, ticket});
          return;
        }
        // Asked before the model is. The words are the program's own and hold nothing of the case.
        // No reply in time, or any other failure, leaves the question to the model as before.
        if (type === 'ftdb.before' && typeof call === 'string' && call.length <= 64) {
          const bound = task.messageId && message.messageId === task.messageId && message.sessionId === task.owner.sessionId
            && message.requestId === task.requestId && message.address === address && typeof params === 'string';
          const reply = bound && await ask({method:'tools/call', grant:task.grant, params:{name:'case_db_answer',
            arguments:{text:'', first:true}, question:params}}).catch(() => null);
          if (tasks.get(id) !== task) return;
          const text = reply?.status === 200 && reply.result?.content?.[0]?.text;
          send({type:'ftdb.said', id, call, text:typeof text === 'string' ? text : '', library:reply?.status === 200 && reply.result?.library === true});
          return;
        }
        if (!['ftdb.call','ftdb.verify'].includes(type) || !task.claimed || typeof call !== 'string' || call.length > 64) return;
        const verify = type === 'ftdb.verify';
        const response = await ask(verify ? {method:'verify', grant:task.grant}
          : {method:'tools/call', grant:task.grant, params}, 60000).catch(() => null);
        if (tasks.get(id) !== task) return;
        if (!verify && response?.status === 400) {
          send({type:'ftdb.result', id, call, result:{isError:true, content:[{type:'text', text:'请核对工具名称和参数。'}]}});
        } else if (response?.status === 200 && (!verify || response.result?.current === true)) {
          send({type:'ftdb.result', id, call, result:response.result});
        } else revoke(id);
      });
      return {
        get enabled() { return !!address; },
        enable(url) {
          if (address && address !== url) stop();
          address = url;
          send({type:'ftdb.route', address});
        },
        // A question that asked for the case's tools and got none is never left to the general assistant, which would
        // look for the books in the computer's files. False: not even that could be told, and the prompt must not go.
        async prepare(owner, request, update) {
          const registration = await register(owner, request, update).catch(() => undefined);
          if (registration) return registration;
          const {sessionId, itemId, requestId} = request ?? {};
          if (!address || typeof sessionId !== 'string' || !update && !Array.isArray(request.content)
              || update && !['edit','steer'].includes(request.action?.kind)) return;
          return await refuse(sessionId, update ? {itemId} : {requestId}) ? undefined : false;
        },
      };
      async function register(owner, request, update) {
        if (!address || !owner || owner.signal.aborted || signal.aborted || !child.connected
            || request?.sessionId !== owner.sessionId) return;
        // Editing and steering reuse the queued message id. Reconfirm only
        // the original window's live queue item, never a reloaded old row.
        let previous;
        if (update) {
          if (!['edit','steer'].includes(request.action?.kind) || !request.itemId) return;
          previous = [...tasks.values()].find(t => t.owner === owner && !t.claimed && t.messageId === request.itemId);
          if (!previous) return;
        } else if (!Array.isArray(request.content)) return;  // Empty: a failed turn is tried again.
        const requestId = update ? previous.requestId : request.requestId;
        if (typeof requestId !== 'string' || !requestId || requestId.length > 256) return;
        const {sessionId, canvasId, generation, revision} = owner;
        // Know which grant to retire even if the response is lost. The
        // sidecar also checks the deadline under its registration lock.
        const deadline = Date.now() + patience;
        let grant, reply;
        for (;;) {
          grant = randomUUID();
          const left = deadline - Date.now();
          reply = await ask({method:'tools/list', caseKey, canvasId, generation, revision, sessionId,
            grant, deadline}, left, owner.signal).catch(() => null);
          if (reply?.status === 200 && reply.result?.grant === grant) break;
          void ask({method:'revoke', grant}).catch(() => {});
          // Refused for what it is bound to: asking again would change nothing.
          if ([400,403,409].includes(reply?.status) || owner.signal.aborted || signal.aborted || !child.connected
              || deadline - Date.now() < 1500) return;
          await new Promise(resolve => setTimeout(resolve, 1000));
        }
        const {result} = reply;
        const id = randomUUID(), ready = Promise.withResolvers();
        const close = () => revoke(id);
        const task = {owner, requestId, grant, ready, close, timer:setTimeout(close, 3000)};
        tasks.set(id, task);
        if (!child.connected || owner.signal.aborted || signal.aborted) return close();
        owner.signal.addEventListener('abort', close, {once:true});
        send({type:'ftdb.offer', id, sessionId, requestId, tools:result.tools, address,
          replaces:previous?.id, itemId:update ? request.itemId : undefined});
        if (!await ready.promise || !tasks.has(id)) return;
        clearTimeout(task.timer);
        // The plugin's acknowledgement precedes admission. Only inserted
        // extends the short pending lifetime to cover a user queue.
        task.timer = setTimeout(close, 30000);
        return {close, settled:() => send({type:'ftdb.settled',id})};
      }
    },
  };
}

// Leave other RPCs, file uploads, large prompts and unknown wire formats to the
// official client. Never reserialize the prompt or keep its text in the grant.
export async function preparePrompt(req, res, binding, owner, next) {
  const chunks = [];
  try {
    for await (const chunk of req) chunks.push(chunk);
    const raw = Buffer.concat(chunks);
    try {
      const rpc = JSON.parse(raw);
      const update = rpc.method === 'session/updateQueue';
      if (rpc.type === 'client-request' && req.url === binding.path+'api/'+rpc.method) {
        const registration = await binding.host.canvas.prepare(owner, rpc.payload?.args?.request, update);
        if (registration === false) return next.destroy(Error('Case Host does not answer'));
        if (registration) {
          if (res.destroyed || next.destroyed) registration.close();
          else {
            next.once('error', registration.close);
            next.once('response', response => settleAdmission(response, registration, rpc.rpcId));
          }
        }
      }
    } catch { /* Not a prompt of the known form. */ }
    if (!next.destroyed && !res.destroyed) next.end(raw);
  } catch { next.destroy(); }
}

// Observe a bounded copy while the unmodified upstream receipt is forwarded.
// A successful duplicate may still have inserted nothing. The Host knows that
// synchronously by the time the service has returned its receipt.
function settleAdmission(response, {close, settled}, rpcId) {
  if (response.statusCode !== 200) return close();
  let raw = '';
  response.on('data', chunk => { if (raw.length <= 32768) raw += chunk.toString('utf8'); });
  response.once('error', close);
  response.once('aborted', close);
  response.once('end', () => {
    try {
      const rpc = JSON.parse(raw);
      if (rpc.type === 'server-response' && rpc.rpcId === rpcId && rpc.result?.ok === true
          && rpc.result.value?.accepted === true) return settled();
    } catch { /* Unknown receipt. */ }
    close();
  });
}
