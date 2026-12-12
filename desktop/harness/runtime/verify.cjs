// Only the numbered receipts committed alongside this module authorize an acceptance copy.
const { createHash } = require('node:crypto')
const fs = require('node:fs/promises')
const path = require('node:path')
const { createReadStream } = require('node:fs')
const approved = require('./reviewed.json')

const sha256 = (bytes) => createHash('sha256').update(bytes).digest('hex')

function currentReceipt() {
  let target = process.platform + '-' + process.arch
  if (process.platform === 'linux' && process.report?.getReport().header.glibcVersionRuntime) {
    target += '-glibc'
  }
  const receipt = approved[target]
  if (!receipt) throw new Error('Unreviewed Harness platform')
  return { receipt, target }
}

async function verifyNode(nodePath) {
  if (!path.isAbsolute(nodePath)) throw new Error('Expected an absolute path to Node')
  const { receipt } = currentReceipt()
  const verified = await fs.realpath(nodePath)
  if (!(await fs.lstat(verified)).isFile()) throw new Error('Invalid Harness Node executable')
  const hash = createHash('sha256')
  for await (const bytes of createReadStream(verified)) hash.update(bytes)
  if (hash.digest('hex') !== receipt.nodeSha256) throw new Error('Unreviewed Harness Node executable')
  return verified
}

// mode 'full' (packaging, first start after install) reads every file; 'quick' (every start) checks the reviewed
// inventory, that exactly its files are present, and the digests of the CLI and every native file. Both guard against
// a damaged or partial install, not tampering: the install folder is the user's to write. 'manifest' is for a tree
// its caller has just checked itself (runtime-unpack.cjs, before handing it over): the reviewed inventory and its CLI.
async function verifyStage(stagePath, { mode = 'full', onProgress = () => {} } = {}) {
  const root = path.resolve(stagePath)
  const rootStat = await fs.lstat(root)
  if (!rootStat.isDirectory() || rootStat.isSymbolicLink()) throw new Error('Invalid Harness stage')
  const { receipt, target } = currentReceipt()
  const manifestPath = path.join(root, 'manifest.json')
  if (!(await fs.lstat(manifestPath)).isFile()) throw new Error('Invalid Harness inventory')
  const bytes = await fs.readFile(manifestPath)
  const manifestSha256 = sha256(bytes)
  if (manifestSha256 !== receipt.manifestSha256) throw new Error('Unreviewed Harness inventory')
  const manifest = JSON.parse(bytes)
  if (manifest.target !== target || manifest.lockSha256 !== approved.lockSha256) {
    throw new Error('Harness target or lock mismatch')
  }
  if (mode === 'manifest') {
    const cliPath = path.join(root, manifest.cli)
    const cli = await fs.lstat(cliPath).catch(() => null)
    if (!cli?.isFile() || cli.isSymbolicLink()) throw new Error('Missing Harness file')
    return { cliPath, manifestPath, manifestSha256 }
  }

  const files = Object.keys(manifest.files)
  const dirs = new Set()
  for (const file of files) {
    let parent = path.posix.dirname(file)
    while (parent !== '.' && !dirs.has(parent)) {
      dirs.add(parent)
      parent = path.posix.dirname(parent)
    }
  }
  const pendingDirs = ['']
  let seen = 0
  onProgress(seen, files.length)
  while (pendingDirs.length) {
    const current = pendingDirs.pop()
    const entries = await fs.readdir(path.join(root, current), { withFileTypes: true })
    const toHash = []
    for (const entry of entries) {
      const relative = path.posix.join(current, entry.name)
      if (relative === 'manifest.json' && entry.isFile()) continue
      if (entry.isDirectory() && dirs.has(relative)) {
        pendingDirs.push(relative)
      } else if (entry.isFile() && Object.hasOwn(manifest.files, relative)) {
        if (mode !== 'quick' || relative === manifest.cli || Object.hasOwn(manifest.native || {}, relative)) toHash.push(relative)
        else seen++
      } else {
        throw new Error('Unexpected entry in Harness stage')
      }
    }
    for (let i = 0; i < toHash.length; i += 16) {
      await Promise.all(toHash.slice(i, i + 16).map(async (relative) => {
        const data = await fs.readFile(path.join(root, relative))
        if (sha256(data) !== manifest.files[relative]) throw new Error('Harness file digest mismatch')
      }))
    }
    seen += toHash.length
    onProgress(seen, files.length)
  }
  if (seen !== files.length) throw new Error('Missing Harness file')
  return { cliPath: path.join(root, manifest.cli), manifestPath, manifestSha256 }
}

module.exports = { verifyStage, verifyNode }
