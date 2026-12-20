// Follow the canonical log across compaction, reopen and inherited prefixes.
// DSH caches this fold by definition and applies just the new events.
const query = block => block.name?.startsWith('mcp__fundstrace__case_db_') ||
  (block.name === 'run_code' && block.arguments?.includes('mcp__fundstrace__case_db_'));
const withdrawn = '本次查证已失效，须重新核查。';
const history = {
  key:'fundstrace.canvasQueries',
  init:() => ({sensitive:false, calls:[], pending:[]}),
  apply(state, event) {
    const {type, data} = event;
    if (type === 'assistant/message') {
      const sensitive = state.sensitive || data.message.content.some(b => b.type === 'tool-call' && query(b));
      return {sensitive, calls:[], pending:[]};
    }
    if (['tool/call','tool/ptc-dispatch-start','tool/ptc-dispatch'].includes(type) && query(data))
      return {...state, sensitive:true, calls:[...state.calls, data.rootCallId ?? data.callId]};
    if (type !== 'tool/result' || data.message.isError || !state.calls.includes(data.message.toolCallId)) return state;
    const pending = state.pending.filter(item => item.data.message.toolCallId !== data.message.toolCallId);
    if (event.surfaceOp?.op !== 'replace' || data.message.content[0]?.text !== withdrawn) pending.push(event);
    return {...state,pending};
  },
};
const read = session => session?.readonlyView().evaluateState(history);

export function protectHistory(ctx, {local, unavailable, current, verify}) {
  const lookup = id => id && ctx.get('sessions').get(id);
  ctx.inject(['sessionLogDeepSeek'], scope => {
    scope.sessionLogDeepSeek.registerExclusion(({sessionId}) => !!read(lookup(sessionId))?.sensitive);
  });

  // An unanswered result belongs only to its originating turn. Replace its
  // live projection before a new question, retaining the original log entry.
  ctx.on('agent/pre-step', ({agent,step,messages}, next) => {
    const session = agent.session, {pending} = read(session);
    if (pending.length) {
      const task = current(session.id);
      for (const {seq, data} of pending) {
        const {message} = data;
        if (task?.reads?.has(message.toolCallId) || !session.surface.nodes.includes(seq)) continue;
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
    if (!local(request) && (state?.sensitive || request.messages.some(m =>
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
