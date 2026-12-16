'use strict';

const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { execFileSync } = require('node:child_process');
const esbuild = require('esbuild');

// The same pinned Harness release the desktop host runs (0.2.3-alpha.4).
const commit = 'da0d9842537f4ce472691d53ad9467eaa5a0b0a8';
const upstream = 'https://github.com/deepseek-ai/deepseek-harness.git';
const source = path.resolve(__dirname, '../../../docs/prototypes/agent-workbench/dsh');

function previewSources(temp) {
  // Build from committed bytes, even when a developer's upstream checkout is dirty.
  let repo = process.argv[2];
  if (!repo) {
    repo = path.join(temp, 'upstream');
    execFileSync('git', ['init', '--quiet', repo]);
    execFileSync('git', ['-C', repo, 'fetch', '--quiet', '--depth=1', upstream, commit], { stdio: 'inherit' });
  }
  const archive = path.join(temp, 'packages.tar');
  execFileSync('git', ['-C', repo, 'archive', '--output', archive, commit,
    'packages/client/ui-input-trigger/src', 'packages/client/ui-primitives/src']);
  execFileSync('tar', ['-xf', archive, '-C', temp]);
}

async function build(temp, stage, output) {
  const client = path.join(temp, 'packages', 'client');
  if (stage) {
    // afterPack has verified this exact tree. Use only the menu sources, resolving build dependencies
    // from this script's lockfile just like the standalone preview.
    for (const name of ['ui-input-trigger', 'ui-primitives']) {
      await fs.promises.cp(path.join(stage, 'node_modules', '@deepseek-ai', 'dsh-client-' + name, 'src'),
        path.join(client, name, 'src'), { recursive: true });
    }
  } else previewSources(temp);
  for (const name of ['command-menu.tsx', 'command-rows.json']) {
    fs.copyFileSync(path.join(source, name), path.join(temp, name));
  }
  const aliases = {
    name: 'pinned-harness-source',
    setup(builder) {
      builder.onResolve({ filter: /^src\// }, args => ({ path: path.join(client, args.path.slice(4)) }));
      // The upstream menu uses four primitives. Keep its independent bundle small.
      builder.onResolve({ filter: /^@deepseek-ai\/dsh-client-ui-primitives\/client$/ }, () => ({ path: 'menu', namespace: 'primitives' }));
      builder.onLoad({ filter: /.*/, namespace: 'primitives' }, () => ({
        resolveDir: path.join(client, 'ui-primitives/src/client'),
        contents: [
          "export {useAnchoredMaxHeight} from './useAnchoredMaxHeight.ts'",
          "export {MenuSurface} from './MenuSurface.tsx'",
          "export {IconChevronRightOutlineRegular} from './icons/index.tsx'",
          "export {ReferenceIconRegular} from './ReferenceIcon.tsx'",
        ].join('\n'),
      }));
    },
  };
  const shared = {
    absWorkingDir: temp, bundle: true, jsx: 'automatic', platform: 'browser', format: 'iife',
    define: { 'process.env.NODE_ENV': '"production"' }, nodePaths: [path.join(__dirname, 'node_modules')],
    loader: { '.module.css': 'local-css', '.woff2': 'dataurl', '.woff': 'dataurl', '.ttf': 'dataurl', '.svg': 'dataurl' },
    plugins: [aliases],
  };
  const built = path.join(temp, 'built');
  await esbuild.build({ ...shared, entryPoints: ['command-menu.tsx'], outfile: path.join(built, 'command-menu.js'), globalName: 'HarnessCommandMenu', minify: true, legalComments: 'inline' });
  for (const name of ['command-menu.js', 'command-menu.css']) {
    const bytes = fs.readFileSync(path.join(built, name));
    const target = path.join(output, name);
    fs.writeFileSync(target, bytes);
    if (!bytes.length || !fs.readFileSync(target).equals(bytes)) throw Error('Invalid Agent menu asset: ' + name);
  }
}

async function buildCommandMenu(stage, output) {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'fundstrace-menu-'));
  try { await build(temp, stage, output); }
  finally { await fs.promises.rm(temp, { recursive: true, force: true }); }
}
module.exports = { buildCommandMenu };
if (require.main === module) {
  const packaged = process.argv[2] === '--checked-stage';
  if (packaged && process.argv.length !== 5) throw new Error('Expected a verified stage and a menu destination');
  const stage = packaged ? path.resolve(process.argv[3]) : null;
  const output = packaged ? path.resolve(process.argv[4]) : source;
  buildCommandMenu(stage, output).catch(error => { console.error(error.message); process.exitCode = 1; })
    .finally(() => esbuild.stop());
}
