'use strict';

const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const referenceMac = '4ef401394667ac82e3f843ecf0892a1f1298be9ea26e6fc529d0b205ab996c45';

// Verify the upstream distribution's extracted dsh/ directory, including
// native modules and license files. The manifest digest must come from the
// independently authenticated target release, outside the staged tree.
function manifestPin(platform, arch) {
  if (platform === 'darwin' && arch === 'arm64') return referenceMac;
  if (platform === 'win32' && arch === 'x64') return 'bc7390d0088b9a4e850e3e3bf3c4bf7e3eaf09752c0505d20b6f8215640ee0e8';
  throw Error('Unsupported DSH target platform and architecture');
}

async function verifyNode(dir, platform, arch) {
  manifestPin(platform, arch);
  const expected = platform === 'win32' ?
    'ba4e6d110e8c1592a1ecd390f6b05f3da124b13871a5be62b341a07a853c6c32' :
    '69e76cb4e09d4d25408fb4dbd2bc5ca8a4b1c7d8659d5aca76276c82931240de';
  const binary = platform === 'win32' ? 'node.exe' : 'node';
  const top = await fs.readdir(dir, {withFileTypes:true});
  const bin = await fs.readdir(path.join(dir,'bin'), {withFileTypes:true});
  if (top.length !== 2 || !top.some(e=>e.name==='bin' && e.isDirectory()) ||
      !top.some(e=>e.name==='LICENSE' && e.isFile()) ||
      bin.length !== 1 || bin[0].name !== binary || !bin[0].isFile())
    throw Error('Unexpected file in DSH Node distribution');
  const executable = path.join(dir, 'bin', binary);
  if (digest(await fs.readFile(executable)) !== expected) throw Error('Unexpected DSH Node interpreter');
  const licenseHash = platform === 'win32' ?
    'ed34dd8e3f0a78dbaf00d0444ce8e285b015b765379c2e17880455f70370f8e9' :
    '5888dbb9a1d2b18f2c3e6c5f6af1b39de658372b402a0577b002777f14c62ace';
  if (digest(await fs.readFile(path.join(dir, 'LICENSE'))) !== licenseHash)
    throw Error('Unexpected Node distribution license');
}

async function verifyRuntime(dir, platform, arch) {
  const expectedHash = manifestPin(platform, arch);
  const bytes = await fs.readFile(path.join(dir, 'desktop-runtime.json'));
  if (digest(bytes) !== expectedHash) throw Error('DSH runtime manifest digest mismatch');
  const manifest = JSON.parse(bytes);
  if (manifest.schemaVersion !== 1 || manifest.release.version !== '0.2.2-rc.5' ||
      manifest.platform !== platform || manifest.arch !== arch) throw Error('Wrong target DSH runtime');
  const files = new Map(manifest.files.map(item => [item.path, item]));
  if (!files.has('node_modules/@deepseek-ai/dsh/lib/bin.js') || files.size !== manifest.files.length) throw Error('Invalid DSH runtime inventory');
  async function inspect(relative) {
    for (const entry of await fs.readdir(path.join(dir, relative), {withFileTypes:true})) {
      const name = path.posix.join(relative, entry.name);
      if (entry.isDirectory()) {
        await inspect(name);
        continue;
      }
      if (!entry.isFile()) throw Error('Unexpected special file in DSH runtime');
      if (name === 'desktop-runtime.json') continue;
      const record = files.get(name);
      if (!record) throw Error('Unexpected file in DSH runtime: ' + name);
      const file = await fs.readFile(path.join(dir, name));
      if (file.length !== record.bytes || digest(file) !== record.sha256) throw Error('DSH file mismatch: ' + name);
      files.delete(name);
    }
  }
  await inspect('');
  if (files.size) throw Error('Missing DSH files: ' + files.size);
  return {version:manifest.release.version, platform, arch, files:manifest.files.length, manifestHash:expectedHash};
}
module.exports = {verifyRuntime, verifyNode, manifestPin};
