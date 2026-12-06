'use strict';

const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { execFileSync } = require('node:child_process');
const esbuild = require('esbuild');

const commit = '4b399c39a6d1479cd84ca591b4d7c88e24d38a96';
const upstream = 'https://github.com/deepseek-ai/deepseek-harness.git';
const output = path.resolve(__dirname, '../../../docs/prototypes/agent-workbench/dsh');

async function build(temp) {
  // Build from committed bytes, even when a developer's upstream checkout is dirty.
  let repo = process.argv[2];
  if (!repo) {
    repo = path.join(temp, 'upstream');
    execFileSync('git', ['init', '--quiet', repo]);
    execFileSync('git', ['-C', repo, 'fetch', '--quiet', '--depth=1', upstream, commit], { stdio: 'inherit' });
  }
  const archive = path.join(temp, 'packages.tar');
  execFileSync('git', ['-C', repo, 'archive', '--output', archive, commit, 'packages', ':(glob)tsconfig*.json']);
  execFileSync('tar', ['-xf', archive, '-C', temp]);
  const packages = path.join(temp, 'packages');
  const roots = new Map();
  for (const group of fs.readdirSync(packages, { withFileTypes: true })) {
    if (!group.isDirectory()) continue;
    for (const name of fs.readdirSync(path.join(packages, group.name))) {
      const dir = path.join(packages, group.name, name);
      const manifest = path.join(dir, 'package.json');
      if (fs.existsSync(manifest)) roots.set(JSON.parse(fs.readFileSync(manifest, 'utf8')).name, dir);
    }
  }
  for (const name of ['preview-fixture.tsx', 'seed-copy.js', 'command-menu.tsx', 'command-rows.json']) {
    fs.copyFileSync(path.join(output, name), path.join(temp, name));
  }
  const aliases = {
    name: 'pinned-harness-source',
    setup(builder) {
      builder.onResolve({ filter: /^src\// }, args => ({ path: path.join(packages, 'client', args.path.slice(4)) }));
      // The upstream menu uses four primitives. Keep its independent bundle small.
      if (builder.initialOptions.globalName) {
        builder.onResolve({ filter: /^@deepseek-ai\/dsh-client-ui-primitives$/ }, () => ({ path: 'menu', namespace: 'primitives' }));
        builder.onLoad({ filter: /.*/, namespace: 'primitives' }, () => ({
          resolveDir: path.join(packages, 'client/ui-primitives/src'),
          contents: [
            "export {useAnchoredMaxHeight} from './useAnchoredMaxHeight.ts'",
            "export {MenuSurface} from './MenuSurface.tsx'",
            "export {IconChevronRightOutlineRegular} from './icons/index.tsx'",
            "export {ReferenceIconRegular} from './ReferenceIcon.tsx'",
          ].join('\n'),
        }));
      }
      builder.onResolve({ filter: /^@deepseek-ai\// }, args => {
        const [scope, name, ...parts] = args.path.split('/');
        const dir = roots.get(scope + '/' + name);
        if (!dir) return;
        const subpath = parts.join('/');
        const entries = { '': 'src/index.ts', client: 'src/client/index.ts', notice: 'src/notice.ts' };
        return { path: path.join(dir, entries[subpath] ?? subpath) };
      });
    },
  };
  const shared = {
    absWorkingDir: temp, bundle: true, jsx: 'automatic', platform: 'browser', format: 'iife',
    define: { 'process.env.NODE_ENV': '"production"' }, nodePaths: [path.join(__dirname, 'node_modules')],
    loader: { '.module.css': 'local-css', '.woff2': 'dataurl', '.woff': 'dataurl', '.ttf': 'dataurl', '.svg': 'dataurl' },
    plugins: [aliases],
  };
  const built = path.join(temp, 'built');
  await esbuild.build({ ...shared, entryPoints: ['preview-fixture.tsx'], outfile: path.join(built, 'app.js') });
  await esbuild.build({ ...shared, entryPoints: ['command-menu.tsx'], outfile: path.join(built, 'command-menu.js'), globalName: 'HarnessCommandMenu', minify: true, legalComments: 'inline' });
  for (const name of ['app.js', 'app.css', 'command-menu.js', 'command-menu.css']) {
    fs.copyFileSync(path.join(built, name), path.join(output, name));
  }
}
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'fundstrace-preview-build-'));
build(temp).catch(error => { console.error(error.message); process.exitCode = 1; })
  .finally(() => fs.rmSync(temp, { recursive: true, force: true }));
