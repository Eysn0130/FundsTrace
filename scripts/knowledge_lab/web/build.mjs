import { build } from '../../host/frontend/node_modules/vite/dist/node/index.js'
import { readFile, writeFile, readdir, copyFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { createHash } from 'node:crypto'
import path from 'node:path'

const root = fileURLToPath(new URL('.', import.meta.url))
const outDir = path.resolve(root, '../../compiled')
const hash = value => createHash('sha256').update(value).digest('hex')
await build({
  root, configFile: false, publicDir: false, logLevel: 'warn',
  define: { 'process.env.NODE_ENV': '"production"' },
  build: {
    outDir, emptyOutDir: true, target: 'chrome140', copyPublicDir: false,
    lib: { entry: path.join(root, 'main.jsx'), name: 'KnowledgeDesktop', formats: ['iife'],
           fileName: () => 'desk.js', cssFileName: 'desk' }
  }
})
await build({
  root, configFile:false, publicDir:false, logLevel:'warn', define:{'process.env.NODE_ENV':'"production"'},
  build:{outDir,emptyOutDir:false,target:['chrome136','safari18.5','firefox137'],copyPublicDir:false,
    lib:{entry:path.join(root,'reader.jsx'), name:'KnowledgeReader',formats:['iife'],
         fileName:()=> 'reader.js',cssFileName:'reader'}}
})
const data = await readFile(path.join(outDir, 'desk.js'), 'utf8')
if (data.split('__FTKB_WINDOW__').length !== 2 || /import\(["']https?:/.test(data)) throw Error('Bad window binding')
const css = await readFile(path.join(outDir, 'desk.css'))
const lock = JSON.parse(await readFile('package-lock.json', 'utf8'))
await copyFile('node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2', path.join(outDir,'inter.woff2'))
const notices = []
for (const name of Object.keys(lock.packages).filter(Boolean)) {
  const dep = path.resolve(root, name)
  const file = (await readdir(dep)).find(s => /^licen[cs]e(-mit|\.(md|txt))?$/i.test(s))
  if (!file) {
    const supplemental = {'node_modules/use-composed-ref':'1.4.0','node_modules/@mantine/utils':'6.0.22'}
    if (supplemental[name] === lock.packages[name].version) continue
    throw Error('Missing notice for ' + name)
  }
  notices.push(name.split('node_modules/').pop() + '  ' + lock.packages[name].version + '\n\n' +
    await readFile(path.join(dep, file), 'utf8'))
}
notices.push(await readFile(path.join(root, 'THIRD_PARTY_SUPPLEMENT.txt'), 'utf8'))
await writeFile(path.join(outDir, 'THIRD_PARTY_NOTICES.txt'), notices.join('\n\n---\n\n'))
console.log(JSON.stringify({ libraries: Object.keys(lock.packages).filter(Boolean).length, bundle: hash(data), styles: hash(css), reader:hash(await readFile(path.join(outDir,'reader.js'))), bytes: Buffer.byteLength(data) }))
