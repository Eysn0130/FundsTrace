// Builds client.js: the board bundled with React Flow, loaded by upstream's browser module loader. React, React DOM
// and the JSX runtime come from upstream's module table (dsh-client-ui-react), never a second copy.
import { build } from 'esbuild';
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';

const result = await build({
  entryPoints: [new URL('./src/index.jsx', import.meta.url).pathname],
  bundle: true, write: false, format: 'cjs', platform: 'browser', target: 'es2022', minify: true, legalComments: 'eof',
  jsx: 'automatic', external: ['react', 'react-dom', 'react-dom/client', 'react/jsx-runtime'],
  loader: {'.css': 'text'}, define: {'process.env.NODE_ENV': '"production"'},
});
const bundle = result.outputFiles[0].text;
// The sources' hash (line endings as LF, as a Windows checkout may turn them) goes in the header: desktop tests check that client.js was rebuilt after src/ changed.
const src = new URL('./src/', import.meta.url), hash = createHash('sha256');
for (const name of (await readdir(src)).sort()) hash.update(name + '\0').update((await readFile(new URL(name, src), 'utf8')).replaceAll('\r\n', '\n')).update('\0');
const header = '// Built by build.mjs from src/index.jsx (React Flow, MIT, bundled). Do not edit.\n// sources sha256 ' + hash.digest('hex') + '\n';
await writeFile(new URL('./client.js', import.meta.url), header + "window.__ModuleLoader__.load({\n  id: '@fundstrace/canvas',\n  factory(require) {\n    const module = {exports: {}}, exports = module.exports;\n"
  + bundle + "\n    return {inject: ['slots', 'documentPreviews', 'sidebarRight'], apply: module.exports.apply};\n  },\n});\n");
console.log('client.js', (bundle.length / 1024).toFixed(0) + ' KB');
