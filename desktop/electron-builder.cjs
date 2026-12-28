'use strict';
const path = require('node:path');
const fs = require('node:fs');
const crypto = require('node:crypto');
const backend = path.resolve(__dirname, '../build/desktop/backend/funds-trace-backend');
// The Agent panel's Harness (npm @deepseek-ai/dsh 0.2.3-alpha.4): the reviewed stage and official Node built for the
// target by scripts/build-windows.ps1 (harness/runtime/stage.py), and FundsTrace's adapter and panel UI.
const harnessStage = path.resolve(__dirname, '../build/desktop/harness/stage');
const harnessNode = path.resolve(__dirname, '../build/desktop/harness/node');
const panelUi = path.resolve(__dirname, '../docs/prototypes/agent-workbench');
// Built by scripts/build-windows.ps1 from the stage above (app/services/official_review_runtime.py).
const reviewRuntime = path.resolve(__dirname, '../build/desktop/review-runtime');
// Windows: both trees as archives with their receipt (scripts/runtime_archive.py), unpacked after install.
const runtimeArchives = path.resolve(__dirname, '../build/desktop/runtime-archives');
const windowsIcon = path.join(__dirname, 'assets/icon.ico');
// The local review models' llama.cpp server (Windows only), staged by scripts/build-windows.ps1 from
// desktop/llama-runtime.json: the pinned upstream files and the harvested Visual C++ runtime, with its receipt.
const llamaStage = path.resolve(__dirname, '../build/desktop/llama');
const llamaReceipt = path.resolve(__dirname, '../build/desktop/llama-receipt.json');
// The knowledge base's engine (Windows only), staged and checked against the engine build's digest by
// scripts/build-windows.ps1 (desktop/knowledge-engine.cjs), with its receipt.
const knowledgeEngine = path.resolve(__dirname, '../build/desktop/knowledge-engine');
// Keeps the Agent out of the app's data (Windows only), built by scripts/build-windows.ps1 from desktop/agent-guard.
const agentGuard = path.resolve(__dirname, '../build/desktop/agent-guard.exe');
module.exports = {
  appId: 'com.eysn.fundstrace', productName: 'FundsTrace',
  directories: { output: '../build/desktop/electron' },
  files: ['package.json', 'main.cjs', 'backend.cjs', 'host-policy.cjs', 'preferences.cjs', 'preload.cjs', 'updates.cjs', 'startup.cjs', 'window-shell.cjs', 'appearance.cjs', 'source-copies.cjs', 'scratch.cjs', 'models.cjs', 'model-manifest.json', 'runtime-unpack.cjs',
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
      filter: ['workbench/**', 'policy/**', 'knowledge/**', 'client/**/client.js', 'client/**/package.json', 'client/**/index.js', 'runtime/verify.cjs', 'runtime/reviewed.json',
        '*.mjs', 'agent-model.cjs', '!tests/**', '!**/node_modules/**', '!**/*.md'] },
    { from: panelUi, to: 'harness-adapter/ui', filter: ['**/*', '!review/**', '!**/*.md', '!**/*.tsx', '!desktop-preview.html'] },
    { from: path.join(__dirname, 'licenses/agent-workbench-NOTICES.txt'), to: 'licenses/agent-workbench-NOTICES.txt' },
    { from: path.join(__dirname, 'licenses/agent-workbench-bundled-NOTICES.txt'), to: 'licenses/agent-workbench-bundled-NOTICES.txt' }
  ],
  beforePack: async context => {
    const manifest = JSON.parse(fs.readFileSync(path.join(backend, 'build-manifest.json'), 'utf8'));
    const architectures = ['ia32', 'x64', 'armv7l', 'arm64', 'universal'];
    if (manifest.protocol !== 1 || manifest.platform !== context.electronPlatformName || manifest.arch !== architectures[context.arch]) throw new Error('Build the backend natively for the exact Electron platform and architecture first');
  },
  // The packed Harness is read in full once here (Windows: once by the build and once after each unpack).
  afterPack: async context => {
    const resources = context.packager.getResourcesDir(context.appOutDir);
    const { verifyStage, verifyNode } = require('./harness/runtime/verify.cjs');
    if (context.electronPlatformName !== process.platform) throw new Error('Pack the Harness on its own platform (its receipts are per target)');
    const runtime = process.platform === 'win32' ? harnessStage : path.join(resources, 'harness-runtime');
    if (process.platform !== 'win32') {
      // electron-builder skips node_modules, so copy the stage as a whole.
      await fs.promises.rm(runtime, { recursive: true, force: true });
      await fs.promises.cp(harnessStage, runtime, { recursive: true, verbatimSymlinks: true, errorOnExist: true });
    }
    console.log('Checking the packaged Harness stage.');
    await verifyStage(runtime, { mode: 'full' });
    // The panel mounts its command menu before selecting the first Session. Generate it directly in the
    // delivered UI, independently of any ignored preview files on the build machine.
    // Keep esbuild's native service outside electron-builder. Use the
    // verified Node delivered with this build, including on Windows.
    const node = path.join(resources, 'harness-node', 'bin', process.platform === 'win32' ? 'node.exe' : 'node');
    await verifyNode(node);
    const menu = path.join(resources, 'harness-adapter', 'ui', 'dsh');
    console.log('Building the Agent menu with the verified Node runtime.');
    require('node:child_process').execFileSync(node, [
      path.resolve(__dirname, '../scripts/agent_preview/native-ui/build.cjs'), '--checked-stage', runtime, menu,
    ], { stdio: 'inherit', windowsHide: true });
    for (const file of ['command-menu.js', 'command-menu.css']) {
      const entry = await fs.promises.lstat(path.join(menu, file));
      if (!entry.isFile() || !entry.size) throw new Error('Missing packaged menu asset: ' + file);
    }
    console.log('Verified the packaged Agent menu.');
    if (process.platform === 'win32') {
      // Windows ships archives matching their receipts. The build has already checked their contents.
      const receipts = JSON.parse(await fs.promises.readFile(path.join(runtimeArchives, 'runtime-archives.json'), 'utf8'));
      for (const kind of ['harness', 'review']) {
        const { archive, sha256 } = receipts[kind];
        const target = path.join(resources, archive);
        await fs.promises.copyFile(path.join(runtimeArchives, archive), target);
        const digest = crypto.createHash('sha256');
        for await (const chunk of fs.createReadStream(target)) digest.update(chunk);
        if (digest.digest('hex') !== sha256) throw new Error(`${archive} does not match its receipt`);
      }
      await fs.promises.copyFile(path.join(runtimeArchives, 'runtime-archives.json'), path.join(resources, 'runtime-archives.json'));
      // The review's Node stays a plain file: the same reviewed Node bytes as harness-node, under its own file name.
      const reviewNode = path.join(resources, 'review-runtime', require('./host-policy.cjs').REVIEW_NODE);
      await fs.promises.rm(path.dirname(reviewNode), { recursive: true, force: true });
      await fs.promises.mkdir(path.dirname(reviewNode));
      await fs.promises.copyFile(path.join(reviewRuntime, path.basename(reviewNode)), reviewNode);
      await verifyNode(reviewNode);
    }
    await fs.promises.access(path.join(resources, 'harness-adapter', 'ui', 'index.html'));
    const { verifyWorkIconInventory, verifyWorkIconFiles } = await import('./harness/runtime/verify-work-icons.mjs');
    await verifyWorkIconInventory(harnessStage);
    await verifyWorkIconFiles(path.join(resources, 'harness-adapter'));
    if (context.electronPlatformName === 'win32') {
      // Without it no Host starts.
      if (!fs.readFileSync(path.join(resources, 'agent-guard.exe')).equals(fs.readFileSync(agentGuard))) throw new Error('The Agent guard is not the one built');
      require('./llama-runtime.cjs').verifyLlamaRuntime(path.join(resources, 'llama'), { receipt: llamaReceipt });
      const { verifyEngine, engineConfig } = require('./knowledge-engine.cjs');
      const packed = engineConfig(resources);
      if (!packed) throw new Error('The knowledge engine is missing from the package');
      verifyEngine(packed.path, JSON.parse(fs.readFileSync(path.join(knowledgeEngine, 'receipt.json'), 'utf8')).engine.sha256);
    }
  },
  win: { icon: windowsIcon, target: [{ target: 'nsis', arch: ['x64'] }], signExecutable: false,
    extraResources: [{ from: llamaStage, to: 'llama', filter: ['**/*'] }, { from: knowledgeEngine, to: 'knowledge-engine', filter: ['**/*'] }, { from: agentGuard, to: 'agent-guard.exe' }] },
  nsis: { oneClick: false, perMachine: false, allowElevation: false, allowToChangeInstallationDirectory: true, deleteAppDataOnUninstall: false, installerIcon: windowsIcon, uninstallerIcon: windowsIcon, include: path.join(__dirname, 'installer.nsh'), artifactName: 'FundsTrace-${version}-windows-${arch}-unsigned.${ext}' },
  publish: { provider: 'generic', url: 'https://analytix.top/fundstrace/' }
};
