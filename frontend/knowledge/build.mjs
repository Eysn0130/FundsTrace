// Builds the knowledge desk, the offline reader and the Node link-mask helper.
// Usage: node build.mjs [output folder]   (default: frontend/knowledge/dist; the application serves static/knowledge)
// Only this build's own files are replaced: the folder keeps the vendored marked.umd.js and its licence.
// Uses the frontend package's own Vite; run `npm --prefix frontend ci` first.
import { build } from '../node_modules/vite/dist/node/index.js'
import { readFile, writeFile, readdir, copyFile, mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'
import { createHash } from 'node:crypto'
import { spawnSync } from 'node:child_process'
import { builtinModules } from 'node:module'
import path from 'node:path'

const root = fileURLToPath(new URL('.', import.meta.url))
const outDir = path.resolve(process.argv[2] || path.join(root, 'dist'))
const hash = value => createHash('sha256').update(value).digest('hex')
const production = { 'process.env.NODE_ENV': '"production"' }
const emojiOff = path.join(root, 'emoji-off.mjs')
const page = {
  root, configFile: false, publicDir: false, logLevel: 'warn', define: production,
  resolve: { alias: { 'emoji-mart': emojiOff, '@emoji-mart/data': emojiOff } }
}
// Libraries' 'use client' markers have no meaning in an IIFE bundle.
const OUTPUTS = ['rail.js', 'desk.js', 'desk.css', 'reader.js', 'reader.css', 'inter.woff2', 'link-mask.mjs', 'THIRD_PARTY_NOTICES.txt']
await Promise.all(OUTPUTS.map(name => rm(path.join(outDir, name), { force: true })))
const rollupOptions = { onwarn(warning, warn) { if (warning.code !== 'MODULE_LEVEL_DIRECTIVE') warn(warning) } }
await build({
  ...page,
  build: {
    outDir, emptyOutDir: false, target: 'chrome140', copyPublicDir: false, rollupOptions,
    lib: { entry: path.join(root, 'main.jsx'), name: 'KnowledgeDesktop', formats: ['iife'],
           fileName: () => 'desk.js', cssFileName: 'desk' }
  }
})
// The entry the workbench loads on every start: no React, no styles, only the button, the page and the loader.
await build({
  ...page,
  build: {
    outDir, emptyOutDir: false, target: 'chrome140', copyPublicDir: false, rollupOptions,
    lib: { entry: path.join(root, 'rail.mjs'), name: 'KnowledgeRail', formats: ['iife'], fileName: () => 'rail.js' }
  }
})
await build({
  ...page,
  build: {
    outDir, emptyOutDir: false, target: ['chrome136', 'safari18.5', 'firefox137'], copyPublicDir: false, rollupOptions,
    lib: { entry: path.join(root, 'reader.jsx'), name: 'KnowledgeReader', formats: ['iife'],
           fileName: () => 'reader.js', cssFileName: 'reader' }
  }
})
// The backend runs this helper with a bare Node next to the shipped assets, where
// no node_modules exists. Bundle every dependency into one ES module.
await build({
  root, configFile: false, publicDir: false, logLevel: 'warn',
  ssr: { noExternal: true, target: 'node' },
  build: {
    outDir, emptyOutDir: false, target: 'node22', copyPublicDir: false, minify: false,
    ssr: path.join(root, 'link-mask.mjs'),
    rollupOptions: { output: { format: 'es', entryFileNames: 'link-mask.mjs', codeSplitting: false } }
  }
})

const read = name => readFile(path.join(outDir, name), 'utf8')
const data = await read('rail.js')
if (data.split('__FTKB_WINDOW__').length !== 2 || /import\(["']https?:/.test(data)) throw Error('Bad window binding')
if ((await read('desk.js')).includes('__FTKB_WINDOW__')) throw Error('The desk must take the window token from rail.js')

// Shipped pages work offline: no remote font, script, style or image. Other URL
// strings (XML namespaces, library error links) are not loaded and are allowed.
const fetched = /\.(woff2?|ttf|otf|eot|m?js|css|png|jpe?g|gif|svg|webp|avif|ico|bmp)([?#]|$)/i
const cdn = /^https?:\/\/(fonts\.(googleapis|gstatic)\.com|cdn\.|unpkg\.com|cdnjs\.|esm\.sh|ga\.jspm\.io)/i
for (const name of ['rail.js', 'desk.js', 'desk.css', 'reader.js', 'reader.css']) {
  const text = await read(name)
  const remote = (text.match(/https?:\/\/[^\s"'`)\\<>]+/g) || []).filter(url => fetched.test(url) || cdn.test(url))
  if (name.endsWith('.css') && /(url\(\s*["']?|@import\s+["']?)(https?:)?\/\//i.test(text)) remote.push('css url')
  if (/import\(\s*["'`]https?:|<(script|link|img)\b[^>]*\b(src|href)=["']?https?:/i.test(text)) remote.push('markup or import')
  if (remote.length) throw Error(`Remote resource in ${name}: ${remote.slice(0, 3).join(', ')}`)
}

// The bundled helper must import only Node built-ins and agree with the package copy.
const helper = await read('link-mask.mjs')
const builtins = new Set(builtinModules.flatMap(m => [m, 'node:' + m]))
const specifiers = [...helper.matchAll(/\b(?:import|export)\b[^'"`;]*?\bfrom\s*["']([^"']+)["']|\bimport\s*\(?\s*["']([^"']+)["']/g)]
  .map(m => m[1] || m[2])
const foreign = specifiers.filter(s => !builtins.has(s))
if (foreign.length || /\brequire\(/.test(helper)) throw Error('Link helper is not self-contained: ' + foreign.join(', '))
const sample = [
  '[[Title|别名]] 与 [[000872]]', '`[[Inline]]` 和 \\[[Escaped]] 及 \\\\[[Doubled]]',
  '```txt\n[[Fenced]]\n```', '    [[Indented]]', '> 引用 [[Quoted]]', '- [ ] [[Task]]',
  '| 来源 | 条目 |\n| --- | --- |\n| 合成 | [[Cell\\|别名]] |', '~~~\n[[Tilde]]\n~~~ [[After]]'
].join('\n\n')
const mask = script => {
  const run = spawnSync(process.execPath, [script], { input: sample, encoding: 'utf8', cwd: path.dirname(script) })
  if (run.status !== 0) throw Error('Link helper failed: ' + run.stderr.slice(0, 300))
  return run.stdout
}
// Run the bundle from a folder with no node_modules above it, as when shipped.
const isolated = await mkdtemp(path.join(tmpdir(), 'ftkb-link-mask-'))
try {
  await copyFile(path.join(outDir, 'link-mask.mjs'), path.join(isolated, 'link-mask.mjs'))
  const expected = mask(path.join(root, 'link-mask.mjs'))
  if (!/^[01]{8,}$/.test(expected) || !expected.includes('0') || !expected.includes('1') ||
      mask(path.join(isolated, 'link-mask.mjs')) !== expected)
    throw Error('Bundled link helper differs from the package copy')
} finally { await rm(isolated, { recursive: true, force: true }) }

const css = await readFile(path.join(outDir, 'desk.css'))
const lock = JSON.parse(await readFile(path.join(root, 'package-lock.json'), 'utf8'))
await copyFile(path.join(root, 'node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2'),
  path.join(outDir, 'inter.woff2'))
const notices = []
for (const name of Object.keys(lock.packages).filter(Boolean)) {
  const dep = path.resolve(root, name)
  const file = (await readdir(dep)).find(s => /^licen[cs]e(-mit|\.(md|txt))?$/i.test(s))
  if (!file) {
    const supplemental = { 'node_modules/use-composed-ref': '1.4.0', 'node_modules/@mantine/utils': '6.0.22' }
    if (supplemental[name] === lock.packages[name].version) continue
    throw Error('Missing notice for ' + name)
  }
  notices.push(name.split('node_modules/').pop() + '  ' + lock.packages[name].version + '\n\n' +
    await readFile(path.join(dep, file), 'utf8'))
}
notices.push(await readFile(path.join(root, 'THIRD_PARTY_SUPPLEMENT.txt'), 'utf8'))
await writeFile(path.join(outDir, 'THIRD_PARTY_NOTICES.txt'), notices.join('\n\n---\n\n'))
console.log(JSON.stringify({ out: outDir, libraries: Object.keys(lock.packages).filter(Boolean).length,
  bundle: hash(data), styles: hash(css), reader: hash(await readFile(path.join(outDir, 'reader.js'))),
  helper: hash(helper), bytes: Buffer.byteLength(data) }))
