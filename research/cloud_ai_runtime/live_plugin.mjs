// Synthetic CLI profile rider. No persistence, shell, filesystem or external services.
import { createUserMessage } from '/stage/node_modules/@deepseek-ai/dsh-llm/lib/index.js'
import { installModelSelection } from '/stage/node_modules/@deepseek-ai/dsh-agent/lib/index.js'
import { strict as assert } from 'node:assert'

export const name = 'local-archive-conversation'
export const inject = ['agentDefaultModel', 'agents', 'sessions']

async function exchange(message) {
  const authority = process.env.FUNDS_TRACE_REVIEW_KEY
  const port = Number(process.env.FUNDS_TRACE_REVIEW_GATE)
  const response = await fetch(`http://127.0.0.1:${port}/driver`, {
    method: 'POST', body: JSON.stringify(message),
    headers: { Authorization: `Bearer ${authority}`, 'Content-Type': 'application/json' },
    redirect: 'error',
  })
  assert.equal(response.status, 200)
  return await response.json()
}

async function run(ctx) {
  await ctx.get('loader')?.await()
  const agents = ctx.get('agents')
  const sessions = ctx.get('sessions')
  const current = new Map()
  let next = await exchange({ event: 'ready' })
  let i = 0
  while (!next.end) {
    const { session, prompt, turn } = next
    assert.equal(turn, ++i)
    assert.ok(i <= 64 && (session === 1 || session === 2))
    assert.ok(prompt && typeof prompt === 'string')
    const sessionId = 'synthetic-' + session
    if (!current.has(session)) {
      const created = await agents.create({
        sessionId, meta: { cwd: process.cwd() },
        agentOptions: { ...ctx.get('agentDefaultModel').currentSelection() },
        setup: scope => { installModelSelection(scope) },
      })
      current.set(session, created.agent)
    }
    const a = current.get(session)
    assert.equal(agents.get(sessionId), a)
    await a.whenIdle()
    const start = a.session.seq
    const data = []
    const offStream = a.ctx.on('agent/assistant-stream', ({ agent, frame }) => {
      if (agent !== a || frame.type !== 'chunk' || frame.chunk.type !== 'text-delta') return
      if (frame.chunk.text) data.push({ type: 'text', text: frame.chunk.text,
        observed: process.hrtime.bigint().toString(), revision: frame.revision })
    })
    const off = a.ctx.on('session/event', (owner, event) => {
      if (owner !== a.session || event.seq < start) return
      if (event.type === 'assistant/message') {
        const value = event.data.message.content
        const text = Array.isArray(value)
          ? value.filter(v => v.type === 'text').map(v => v.text).join('')
          : value
        if (text) data.push({ type: 'answer', text })
      } else if (event.type === 'turn/end') {
        data.push({ type: 'end', kind: event.data.reason?.kind })
      }
    })
    try {
      a.followup(createUserMessage({ content: [{ type: 'text', text: prompt }], source: { kind: 'user' } }))
      await a.whenIdle()
      await sessions.flush(a.session)
    } finally {
      offStream()
      off()
    }
    assert.equal(a.status, 'idle')
    next = await exchange({ event: 'result', session, turn, start, seq: a.session.seq, data })
  }
  console.log(JSON.stringify({ turns: i, sessions: current.size }))
}

export function apply(ctx) {
  const exit = ctx.get('appExit')
  run(ctx).then(() => exit(0), e => {
    console.error('Synthetic conversation stopped', e.name, e.code ?? '', String(e.message).slice(0,180), e.stack?.split('\n')[1])
    exit(1)
  })
}
