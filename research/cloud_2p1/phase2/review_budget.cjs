'use strict'
// Transport only. The reviewed profile already gives the SDK this same
// allowance. Node fetch can otherwise expire at 300 s while the gate is
// verifying a long SSE stream, even though the SDK still has time left.
// The gate, the SDK and the parent all retain their original timers.
const path = require('node:path')
const modules = path.resolve(path.dirname(process.argv[1]), '../../..')
const ms = Number(process.env.FUNDS_TRACE_REVIEW_MS)
if (!Number.isSafeInteger(ms) || ms < 1 || ms > 1800000 ||
    path.basename(modules) !== 'node_modules' || !process.permission) throw Error('invalid review budget')
const { Agent, setGlobalDispatcher } = require(path.join(modules, 'undici'))
setGlobalDispatcher(new Agent({ headersTimeout: ms, bodyTimeout: ms, allowH2: false }))
