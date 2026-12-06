'use strict';
const path = require('node:path');
const fs = require('node:fs');
const backend = path.resolve(__dirname, '../build/desktop/backend/funds-trace-backend');
const { verifyRuntime, verifyNode } = require('./harness/verify-runtime.cjs');
const { stageRuntime } = require('./harness/stage-runtime.cjs');
const architectures = ['ia32', 'x64', 'armv7l', 'arm64', 'universal'];
const windowsIcon = path.join(__dirname, 'assets/icon.ico');
module.exports = {
  appId: 'com.eysn.fundstrace', productName: 'FundsTrace',
  directories: { output: '../build/desktop/electron' },
  files: ['package.json', 'main.cjs', 'backend.cjs', 'host-policy.cjs', 'preferences.cjs', 'preload.cjs', 'updates.cjs', 'startup.cjs', 'window-shell.cjs', 'appearance.cjs', 'source-copies.cjs', 'models.cjs', 'model-manifest.json',
    'titlebar/index.html', 'titlebar/style.css', 'titlebar/renderer.js', 'titlebar/preload.cjs',
    'startup/index.html', 'startup/style.css', 'startup/renderer.js', 'startup/preload.cjs', 'assets/icon.png', 'assets/icon.ico',
    { from: path.resolve(__dirname, '..'), to: '.', filter: ['LICENSE'] }],
  asar: true,
  electronLanguages: ['en-US', 'zh-CN', 'zh-TW'],
  extraResources: [
    { from: backend, to: 'backend', filter: ['**/*'] },
    { from: path.join(__dirname, 'harness'), to: 'harness-adapter',
      filter:['managed-runtime.mjs', 'child-lifetime.mjs', 'settings-service.mjs', 'settings-host.mjs', 'session-history.mjs'] },
    { from: path.join(__dirname, 'licenses/Apache-2.0.txt'), to: 'licenses/Analytix-Apache-2.0.txt' }
  ],
  beforePack: async context => {
    const manifest = JSON.parse(fs.readFileSync(path.join(backend, 'build-manifest.json'), 'utf8'));

    if (manifest.protocol !== 1 || manifest.platform !== context.electronPlatformName || manifest.arch !== architectures[context.arch]) throw new Error('Build the backend natively for the exact Electron platform and architecture first');
  },
  afterPack: async context => {
    const resources = context.electronPlatformName === 'darwin' ?
      path.join(context.appOutDir, context.packager.appInfo.productFilename + '.app', 'Contents', 'Resources') :
      path.join(context.appOutDir, 'resources');
    const platform = context.electronPlatformName, arch = architectures[context.arch];
    const stage = path.resolve(__dirname, '../build/desktop/harness', platform + '-' + arch + '-rc5');
    await stageRuntime(stage, platform, arch, {allowDownload:true});
    await fs.promises.cp(path.join(stage,'harness-runtime'), path.join(resources,'harness-runtime'), {recursive:true});
    const nodeBin = path.join('bin', platform === 'win32' ? 'node.exe' : 'node');
    await fs.promises.mkdir(path.join(resources,'harness-node','bin'), {recursive:true});
    for (const name of [nodeBin, 'LICENSE']) {
      await fs.promises.copyFile(path.join(stage,'harness-node',name), path.join(resources,'harness-node',name));
    }
    await verifyRuntime(path.join(resources,'harness-runtime'), platform, arch);
    await verifyNode(path.join(resources,'harness-node'), platform, arch);
    for (const name of ['managed-runtime.mjs', 'child-lifetime.mjs', 'settings-service.mjs', 'settings-host.mjs', 'session-history.mjs']) {
      const source = fs.readFileSync(path.join(__dirname, 'harness', name));
      if (!source.equals(fs.readFileSync(path.join(resources, 'harness-adapter', name)))) throw Error('DSH adapter mismatch: ' + name);
    }
  },
  win: { icon: windowsIcon, target: [{ target: 'nsis', arch: ['x64'] }], signExecutable: false },
  nsis: { oneClick: false, perMachine: false, allowElevation: false, allowToChangeInstallationDirectory: true, deleteAppDataOnUninstall: false, installerIcon: windowsIcon, uninstallerIcon: windowsIcon, include: path.join(__dirname, 'installer.nsh'), artifactName: 'FundsTrace-${version}-windows-${arch}-unsigned.${ext}' },
  publish: { provider: 'generic', url: 'https://analytix.top/fundstrace/' }
};
