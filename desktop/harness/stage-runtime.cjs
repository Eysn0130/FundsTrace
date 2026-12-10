'use strict';
const fs = require('node:fs/promises');
const { createReadStream, createWriteStream } = require('node:fs');
const { createHash } = require('node:crypto');
const { pipeline } = require('node:stream/promises');
const path = require('node:path');
const { promisify } = require('node:util');
const execFile = promisify(require('node:child_process').execFile);
const { verifyRuntime, manifestPin, verifyNode } = require('./verify-runtime.cjs');

const windowsInstaller = 'https://download.deepseek.com/dsh-desk/bin/win-x64/stable/deepseek-harness-0.2.2-rc.5-win-x64.exe';
const windowsSha512 = 'fuoQRNZstCSpgmXpmrUrEtx4+dQ0VJg0zkBtMBFqP8E772upeG6Wx3aR+3D2mD57QGCqa+S7u8h5l1x1l6SxIg==';

async function windowsResources(scratch) {
  let installer = process.env.FUNDS_TRACE_HARNESS_INSTALLER;
  if (!installer) {
    installer = path.join(scratch, 'dsh.exe');
    const response = await fetch(windowsInstaller);
    if (!response.ok || !response.body) throw Error('Could not fetch the pinned Windows Harness release');
    await pipeline(response.body, createWriteStream(installer, {flags:'wx'}));
  }
  const hash = createHash('sha512');
  for await (const chunk of createReadStream(installer)) hash.update(chunk);
  if (hash.digest('base64') !== windowsSha512) throw Error('Unexpected Windows Harness installer digest');
  // This authenticated NSIS release embeds a complete 7z at this fixed byte range.
  // libarchive reads the data archive on Windows without running its installer.
  const archive = path.join(scratch, 'payload.7z');
  await pipeline(createReadStream(installer, {start:881587, end:299290583}),
    createWriteStream(archive, {flags:'wx'}));
  const unpack = path.join(scratch, 'unpack');
  await fs.mkdir(unpack);
  const tar = process.platform === 'win32' ? path.join(process.env.SystemRoot, 'System32', 'tar.exe') : '/usr/bin/bsdtar';
  await execFile(tar, ['-xf', archive, '-C', unpack, 'resources/app.asar',
    'resources/app.asar.unpacked/dsh', 'resources/runtime/primary-runtime/dependencies/node/bin/node.exe',
    'resources/runtime/primary-runtime/dependencies/node/LICENSE']);
  return path.join(unpack, 'resources');
}

async function stageRuntime(output, platform = process.platform, arch = process.arch, options = {}) {
  const pin = manifestPin(platform, arch);
  const runtime = path.join(output, 'harness-runtime');
  const node = path.join(output, 'harness-node');
  const exeName = platform === 'win32' ? 'node.exe' : 'node';
  const result = {runtimeDir:runtime, executable:path.join(node, 'bin', exeName)};
  try {
    await fs.access(output);
    await verifyRuntime(runtime, platform, arch);
    await verifyNode(node, platform, arch);
    return result;
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  await fs.mkdir(path.dirname(output), {recursive:true});
  const build = await fs.mkdtemp(path.join(path.dirname(output), 'dsh-stage-'));
  const unpack = await fs.mkdtemp(path.join(path.dirname(output), 'dsh-source-'));
  try {
    let resources = process.env.FUNDS_TRACE_HARNESS_RESOURCES;
    if (!resources && platform === 'darwin') resources = '/Applications/DeepSeek Harness.app/Contents/Resources';
    if (!resources && platform === 'win32' && options.allowDownload) resources = await windowsResources(unpack);
    if (!resources) throw Error('Stage the versioned Harness distribution before starting development');
    const asar = require('@electron/asar');
    const archive = path.join(resources, 'app.asar');
    const metadata = asar.extractFile(archive, path.join('dsh','desktop-runtime.json'));
    if (createHash('sha256').update(metadata).digest('hex') !== pin) throw Error('Wrong upstream DSH runtime manifest');
    const out = path.join(build, 'harness-runtime');
    await fs.mkdir(out);
    await fs.writeFile(path.join(out, 'desktop-runtime.json'), metadata);
    const dirs = new Set([out]);
    for (const entry of JSON.parse(metadata).files) {
      const file = path.join(out, ...entry.path.split('/'));
      const directory = path.dirname(file);
      if (!dirs.has(directory)) {
        await fs.mkdir(directory, {recursive:true});
        dirs.add(directory);
      }
      const content = asar.extractFile(archive, path.join('dsh', ...entry.path.split('/')));
      if (content.length !== entry.bytes || createHash('sha256').update(content).digest('hex') !== entry.sha256) throw Error('Damaged upstream DSH file: ' + entry.path);
      await fs.writeFile(file, content, {mode:entry.executable ? 0o755 : 0o644});
    }
    const sourceNode = path.join(resources, 'runtime', 'primary-runtime', 'dependencies', 'node');
    const stagedNode = path.join(build, 'harness-node');
    await fs.mkdir(path.join(stagedNode,'bin'), {recursive:true});
    await fs.copyFile(path.join(sourceNode, 'bin', exeName), path.join(stagedNode, 'bin', exeName));
    await fs.copyFile(path.join(sourceNode, 'LICENSE'), path.join(stagedNode, 'LICENSE'));
    if (platform !== 'win32') await fs.chmod(path.join(stagedNode, 'bin', exeName), 0o755);
    await verifyNode(stagedNode, platform, arch);
    try { await fs.rename(build, output); }
    catch (error) {
      if (!['EEXIST','ENOTEMPTY','EPERM'].includes(error.code)) throw error;
      await verifyRuntime(runtime, platform, arch);
      await verifyNode(node, platform, arch);
    }
    return result;
  } finally {
    await Promise.all([build, unpack].map(dir => fs.rm(dir, {recursive:true, force:true})));
  }
}
module.exports = {stageRuntime};

if (require.main === module) {
  const output = path.resolve(__dirname, '../../build/desktop/harness', process.platform + '-' + process.arch + '-rc5');
  stageRuntime(output, process.platform, process.arch, {allowDownload:true}).then(
    () => console.log('Verified and staged DSH rc.5 for ' + process.platform + '/' + process.arch),
    error => { console.error(error.message); process.exitCode = 1; },
  );
}
