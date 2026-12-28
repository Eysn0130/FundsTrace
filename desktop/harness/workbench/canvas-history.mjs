// Follow the canonical log across compaction, reopen and inherited prefixes.
// DSH caches this fold by definition and applies just the new events.
import {randomUUID} from 'node:crypto';
import {officeTools} from './office-case.mjs';

export const retired = 'fundstrace-canvas-withdrawn';
// Keep the human transcript intact. DSH puts a prepared reference snapshot
// immediately after its direct input, so retire it with that input only.
export function retireInput(ctx, session, start) {
  const nodes = session.surface.nodes;
  const index = nodes.indexOf(start);
  if (index < 0) return;
  const next = nodes[index+1] === start+1 && session.eventAt(start+1);
  const end = next?.type === 'user/message' && next.data.source.kind === 'session-reference' ? start+1 : start;
  const seqs = end === start ? [start] : [start,end];
  const meter = ctx.get('tokenMeter');
  const changes = [];
  if (meter) changes.push(['compaction/prune', {shadowedRange:{start,end}, shadowedSeqs:seqs,
    shadowedTokenCount:seqs.reduce((n,seq) => n + meter.estimateMessage(session.eventAt(seq).data), 0)}]);
  changes.push(['user/message', {role:'user', id:randomUUID(), source:{kind:retired},
    content:[{type:'text',text:'本条提问未发送。'}]},
    {surfaceOp:{op:'replace',startSeq:start,endSeq:end},sourceEventSeqs:seqs}]);
  session.append(changes);
}

const query = block => block.name?.startsWith('mcp__fundstrace__case_db_') ||
  // A file filled from the books reports their sums.
  (officeTools.includes(block.name) && JSON.stringify(block.arguments ?? '').includes('case_flows')) ||
  (block.name === 'run_code' && block.arguments?.includes('mcp__fundstrace__case_db_'));
const withdrawn = '本次查证已失效，须重新核查。';
const history = {
  key:'fundstrace.canvasQueries',
  init:() => ({first:Infinity, references:[], calls:[], pending:[]}),
  apply(state, event) {
    const {type, data} = event;
    if (type === 'user/message' && data.source.kind === retired) return {...state,omitLog:true};
    if (type === 'user/message' && data.source.kind === 'session-reference')
      return {...state, references:[...state.references, {seq:event.seq, source:data.source}]};
    if (type === 'assistant/message') {
      const used = data.message.content.some(b => b.type === 'tool-call' && query(b));
      return {...state, first:used ? Math.min(state.first,event.seq) : state.first, calls:[], pending:[]};
    }
    if (['tool/call','tool/ptc-dispatch-start','tool/ptc-dispatch'].includes(type) && query(data)) {
      const first = Math.min(state.first,event.seq);
      // A successful PTC child can already have printed its value when
      // run_code later fails. Track delivery by the outer result id.
      if (type === 'tool/ptc-dispatch-start' || data.isError) return {...state,first};
      const call = {id:data.rootCallId ?? data.callId, child:type === 'tool/ptc-dispatch'};
      return {...state, first, calls:[...state.calls, call]};
    }
    if (type !== 'tool/result' || !state.calls.some(call =>
      call.id === data.message.toolCallId && (!data.message.isError || call.child))) return state;
    const pending = state.pending.filter(item => item.data.message.toolCallId !== data.message.toolCallId);
    if (event.surfaceOp?.op !== 'replace' || data.message.content[0]?.text !== withdrawn) pending.push(event);
    return {...state,pending};
  },
};
// The released session API also exposes the immutable ordered log.
// Fail closed if any part of the inherited prefix cannot be read.
function read(session) {
  if (!session) return;
  const view = session.readonlyView();
  if (typeof view.evaluateState === 'function') return view.evaluateState(history);
  const end = session.seq;
  if (!Number.isSafeInteger(end) || end < 0) throw Error('Incomplete session log');
  let state = history.init();
  for (let seq = 0; seq < end; ++seq) {
    const event = session.eventAt(seq);
    if (!event || event.seq !== seq) throw Error('Incomplete session event');
    state = history.apply(state, event);
  }
  return state;
}

export function protectHistory(ctx, {local, unavailable, current, verify}) {
  const lookup = id => id && ctx.get('sessions').get(id);
  // A reference is a copy of a prefix, without its tool events. Look up
  // that exact cut, including earlier references, even after compaction.
  function restricted(state, messages = []) {
    if (state?.first < Infinity) return true;
    const pending = state?.references.map(r => r.source) ?? [];
    for (const m of messages) if (m.source?.kind === 'session-reference') pending.push(m.source);
    const checked = new Map();
    while (pending.length) {
      const {version, references} = pending.pop();
      if (version !== 1 || !Array.isArray(references) || !references.length) return true;
      for (const {sessionId, capturedFormatVersion, capturedThroughSeq:cut} of references) {
        const session = lookup(sessionId);
        if (!session || session.header.version !== capturedFormatVersion) return true;
        if (cut === null) continue; // Empty snapshot.
        if (!Number.isSafeInteger(cut) || cut < 0 || cut >= session.seq) return true;
        if (checked.get(sessionId) >= cut) continue;
        checked.set(sessionId, cut);
        const source = read(session);
        if (source.first <= cut) return true;
        for (const ref of source.references) if (ref.seq <= cut) pending.push(ref.source);
      }
    }
    return false;
  }
  ctx.inject(['sessionLogDeepSeek'], scope => {
    scope.sessionLogDeepSeek.registerExclusion(({sessionId}) => {
      const state = read(lookup(sessionId));
      return state?.omitLog || restricted(state);
    });
  });

  // An unanswered result belongs only to its originating turn. Replace its
  // live projection before a new question, retaining the original log entry.
  ctx.on('agent/pre-step', async ({agent,step,messages}, next) => {
    const session = agent.session, {pending, calls} = read(session);
    if (pending.length) {
      const task = current(session.id);
      const stale = pending.filter(e => !task?.reads?.has(e.data.message.toolCallId));
      // Retained PTC variables can hold the same unsubmitted output even
      // after a failed program. Retire only this Agent's environment first.
      if (stale.some(e => calls.some(call => call.child && call.id === e.data.message.toolCallId)))
        await agent.ctx.get('ptcRuntime')?.release(agent);
      for (const {seq, data} of stale) {
        const {message} = data;
        if (!session.surface.nodes.includes(seq)) continue;
        const meter = ctx.get('tokenMeter');
        if (meter) session.append('compaction/prune', {shadowedRange:{start:seq,end:seq},
          shadowedSeqs:[seq], shadowedTokenCount:meter.estimateMessage(message)});
        session.append('tool/result', {...data, message:{...message,content:[{type:'text',text:withdrawn}]}},
          {surfaceOp:{op:'replace',startSeq:seq,endSeq:seq},sourceEventSeqs:[seq]});
      }
      if (!task && step > 1 && !messages.some(m => m.source.kind === 'user')) throw unavailable();
    }
    return next();
  }, {prepend:true});

  ctx.on('llm/stream', (request, next) => {
    const state = read(lookup(request.sessionId));
    if (!local(request) && (restricted(state, request.messages) || request.messages.some(m =>
      m.content.some(b => b.type === 'tool-call' && query(b))))) throw unavailable();
    const task = current(request.sessionId);
    if (!state?.pending.length && !task?.reads?.size) return next();
    if (!task || !state || !local(request) ||
        state.pending.some(e => !task.reads?.has(e.data.message.toolCallId))) throw unavailable();
    return (async function* () {
      await verify(task, request.signal);
      if (current(request.sessionId) !== task) throw unavailable();
      yield* next();
    })();
  }, {prepend:true});
}
