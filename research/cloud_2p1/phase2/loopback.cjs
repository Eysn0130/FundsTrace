'use strict'
// Guard the Linux diagnostic process only. No provider, prompt or SDK code is replaced.
const net = require('node:net')
const dgram = require('node:dgram')
const { syncBuiltinESMExports } = require('node:module')
const port = Number(process.env.FUNDS_TRACE_REVIEW_GATE)
if (!Number.isInteger(port) || port < 1 || port > 65535) throw Error('missing gate')
// Optional packages for other platforms make the CLI probe ancestor node_modules.
// Treat an inaccessible manifest as absent. Never allow a search outside the reviewed tree.
const fs = require('node:fs')
const exists = fs.existsSync
fs.existsSync = function (file) {
  if (typeof file === 'string' && file.endsWith('/package.json') && !process.permission.has('fs.read', file)) return false
  return exists.call(this, file)
}
// DSH requires a packaged Linux N-API binding. No add-on may be loaded from a writable directory.
const path = require('node:path')
const modules = path.resolve(path.dirname(process.argv[1]), '../../..')
if (path.basename(modules) !== 'node_modules') throw Error('missing installation')
const loadAddon = process.dlopen
Object.defineProperty(process, 'dlopen', { configurable: false, writable: false, value: function (module, file, ...rest) {
  const real = fs.realpathSync(file)
  if (!real.startsWith(modules + path.sep) || !real.endsWith('.node')) throw Error('outside the reviewed installation')
  return loadAddon.call(this, module, real, ...rest)
} })
const original = net.Socket.prototype.connect
function denied() { throw Error('outside the review gate') }
Object.defineProperty(net.Socket.prototype, 'connect', { writable: false, configurable: false, value: function (...args) {
  const first = Array.isArray(args[0]) ? args[0][0] : args[0]
  const opts = typeof first === 'object' ? first : { port: first, host: args[1] }
  if (!opts || opts.path || opts.host !== '127.0.0.1' || Number(opts.port) !== port) denied()
  return original.apply(this, args)
} })
Object.defineProperty(net.Server.prototype, 'listen', { writable: false, configurable: false, value: denied })
dgram.createSocket = denied
syncBuiltinESMExports()
