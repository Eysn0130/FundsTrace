'use strict';
// The knowledge base's engine (WeKnora Lite, scripts/knowledge): built by .github/workflows/knowledge-engine.yml,
// staged by scripts/build-windows.ps1 into resources/knowledge-engine with the build's receipt.json, and started by
// the backend only after it has checked the executable against the digest Main hands it in the bootstrap (read from
// that receipt by host-policy.cjs). Build-time only: this module is not packed into app.asar.
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const EXECUTABLE = 'fundstrace-kb.exe';
const RECEIPT = 'receipt.json';
const sha256 = file => crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');

function files(folder, prefix = '') {
  return fs.readdirSync(path.join(folder, prefix), { withFileTypes: true }).flatMap(entry => {
    const name = prefix ? `${prefix}/${entry.name}` : entry.name;
    if (entry.isDirectory()) return files(folder, name);
    if (!entry.isFile()) throw new Error(`Unexpected entry in the knowledge engine: ${name}`);
    return [name];
  });
}

/** The folder holds exactly the files its receipt lists, each with its digest, and the executable is `expected`. */
function verifyEngine(folder, expected) {
  if (!/^[0-9a-f]{64}$/.test(expected || '')) throw new Error('Give the knowledge engine digest');
  const receipt = JSON.parse(fs.readFileSync(path.join(folder, RECEIPT), 'utf8'));
  if (receipt.engine?.name !== EXECUTABLE || receipt.engine.sha256 !== expected) throw new Error('The knowledge engine receipt names another engine');
  const listed = Object.keys(receipt.files).sort();
  const present = files(folder).filter(name => name !== RECEIPT).sort();
  if (JSON.stringify(present) !== JSON.stringify(listed)) throw new Error('The knowledge engine holds other files than its receipt');
  for (const name of listed) {
    const file = path.join(folder, ...name.split('/'));
    if (fs.statSync(file).size !== receipt.files[name].bytes || sha256(file) !== receipt.files[name].sha256) throw new Error(`${name} differs from its receipt`);
  }
  if (sha256(path.join(folder, EXECUTABLE)) !== expected) throw new Error('The knowledge engine differs from its digest');
  return receipt;
}

/** Packaging takes only the engine locked in scripts/knowledge/upstream.json (engine.sha256), whatever the build said. */
const LOCK = path.resolve(__dirname, '../scripts/knowledge/upstream.json');
function checkLocked(expected, lockFile = LOCK) {
  const locked = JSON.parse(fs.readFileSync(lockFile, 'utf8')).engine?.sha256;
  if (!/^[0-9a-f]{64}$/.test(locked || '')) throw new Error('scripts/knowledge/upstream.json locks no engine digest');
  if (expected !== locked) throw new Error(`The knowledge engine ${expected} is not the locked ${locked}`);
}

/** The installed engine for the bootstrap, {path, sha256}, or undefined: then the knowledge base runs without it. */
function engineConfig(resourcesPath) {
  try {
    const folder = path.join(resourcesPath, 'knowledge-engine');
    const { engine } = JSON.parse(fs.readFileSync(path.join(folder, RECEIPT), 'utf8'));
    return engine?.name === EXECUTABLE && /^[0-9a-f]{64}$/.test(engine.sha256) ? { path: folder, sha256: engine.sha256 } : undefined;
  } catch { return undefined; }
}

/** Copies the checked engine at `from` to `to` (replacing it) and checks the copy against the same digest. */
function stage(from, expected, to, lockFile = LOCK) {
  checkLocked(expected, lockFile);
  verifyEngine(from, expected);
  fs.rmSync(to, { recursive: true, force: true });
  // File by file, not fs.cpSync: Node 22's native cpSync hands std::filesystem the UTF-8 path as a narrow string,
  // which Windows reads in the ANSI code page, so a checkout under a Chinese folder got the copy in a garbled one.
  for (const name of files(from)) {
    const target = path.join(to, ...name.split('/'));
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.copyFileSync(path.join(from, ...name.split('/')), target, fs.constants.COPYFILE_EXCL);
  }
  return verifyEngine(to, expected);
}

module.exports = { EXECUTABLE, verifyEngine, engineConfig, checkLocked, stage };

// node desktop/knowledge-engine.cjs stage <built engine folder> <sha256> <output folder>
if (require.main === module) {
  const [command, from, expected, to] = process.argv.slice(2);
  if (command !== 'stage' || !from || !to) throw new Error('Usage: knowledge-engine.cjs stage <engine folder> <sha256> <output folder>');
  stage(from, expected, to);
  console.log(`Staged the knowledge engine ${expected}.`);
}
