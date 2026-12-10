'use strict';
const path = require('node:path');
const fs = require('node:fs');
const backend = path.resolve(__dirname, '../build/desktop/backend/funds-trace-backend');
// The Agent panel's Harness (npm @deepseek-ai/dsh 0.2.3-alpha.4): the reviewed stage and official Node built for the
// target by scripts/build-windows.ps1 (harness/runtime/stage.py), and FundsTrace's adapter and panel UI.
const harnessStage = path.resolve(__dirname, '../build/desktop/harness/stage');
const harnessNode = path.resolve(__dirname, '../build/desktop/harness/node');
const panelUi = path.resolve(__dirname, '../docs/prototypes/agent-workbench');
// Built by scripts/build-windows.ps1 from the stage above (app/services/official_review_runtime.py).
const reviewRuntime = path.resolve(__dirname, '../build/desktop/review-runtime');
const windowsIcon = path.join(__dirname, 'assets/icon.ico');
// The local review models' llama.cpp server (Windows only), staged by scripts/build-windows.ps1 from
// desktop/llama-runtime.json: the pinned upstream files and the harvested Visual C++ runtime, with its receipt.
const llamaStage = path.resolve(__dirname, '../build/desktop/llama');
const llamaReceipt = path.resolve(__dirname, '../build/desktop/llama-receipt.json');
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
    { from: path.join(__dirname, 'licenses/Apache-2.0.txt'), to: 'licenses/Analytix-Apache-2.0.txt' },
        { from: harnessNode, to: 'harness-node', filter: ['**/*'] },
    { from: path.join(__dirname, 'harness'), to: 'harness-adapter',
      filter: ['workbench/**', 'policy/**', 'client/**/client.js', 'client/**/package.json', 'client/**/index.js', 'runtime/verify.cjs', 'runtime/reviewed.json',
        '*.mjs', 'agent-model.cjs', '!tests/**', '!**/node_modules/**', '!**/*.md'] },
    { from: panelUi, to: 'harness-adapter/ui', filter: ['**/*', '!review/**', '!**/*.md', '!**/*.tsx', '!desktop-preview.html'] }
  ],
  beforePack: async context => {
    const manifest = JSON.parse(fs.readFileSync(path.join(backend, 'build-manifest.json'), 'utf8'));
    const architectures = ['ia32', 'x64', 'armv7l', 'arm64', 'universal'];
    if (manifest.protocol !== 1 || manifest.platform !== context.electronPlatformName || manifest.arch !== architectures[context.arch]) throw new Error('Build the backend natively for the exact Electron platform and architecture first');
  },
  // The packed Harness is read in full once here (every start only checks its inventory and native files).
  afterPack: async context => {
    const resources = context.packager.getResourcesDir(context.appOutDir);
    const { verifyStage, verifyNode } = require('./harness/runtime/verify.cjs');
    if (context.electronPlatformName !== process.platform) throw new Error('Pack the Harness on its own platform (its receipts are per target)');
    // The stage is a node_modules tree, which electron-builder will not copy as an extra resource: copied whole here.
    const runtime = path.join(resources, 'harness-runtime');
    await fs.promises.rm(runtime, { recursive: true, force: true });
    await fs.promises.cp(harnessStage, runtime, { recursive: true, verbatimSymlinks: true, errorOnExist: true });
    await verifyStage(path.join(resources, 'harness-runtime'), { mode: 'full' });
    await verifyNode(path.join(resources, 'harness-node', 'bin', process.platform === 'win32' ? 'node.exe' : 'node'));
    await fs.promises.access(path.join(resources, 'harness-adapter', 'ui', 'index.html'));
    // The background review's own tree (Windows only): the review subset of the stage above, its profile and
    // support files, and the same Node under the name excluded from Windows Error Reporting. The backend
    // checks the subset file by file before every first review; here it is only copied whole and its Node checked against the reviewed digest.
    if (process.platform === 'win32') {
      const review = path.join(resources, 'review-runtime');
      await fs.promises.rm(review, { recursive: true, force: true });
      await fs.promises.cp(reviewRuntime, review, { recursive: true, verbatimSymlinks: true, errorOnExist: true });
      // The same reviewed Node bytes as harness-node, under the review's own file name.
      await verifyNode(path.join(review, require('./review-runtime.cjs').NODE_NAME));
    }
    if (context.electronPlatformName === 'win32') require('./llama-runtime.cjs').verifyLlamaRuntime(path.join(resources, 'llama'), { receipt: llamaReceipt });
  },
  win: { icon: windowsIcon, target: [{ target: 'nsis', arch: ['x64'] }], signExecutable: false,
    extraResources: [{ from: llamaStage, to: 'llama', filter: ['**/*'] }] },
  nsis: { oneClick: false, perMachine: false, allowElevation: false, allowToChangeInstallationDirectory: true, deleteAppDataOnUninstall: false, installerIcon: windowsIcon, uninstallerIcon: windowsIcon, include: path.join(__dirname, 'installer.nsh'), artifactName: 'FundsTrace-${version}-windows-${arch}-unsigned.${ext}' },
  publish: { provider: 'generic', url: 'https://analytix.top/fundstrace/' }
};
