// Answers, file previews and the app's own pages load nothing from outside, and a link opens only after a yes that
// shows its whole address (synthetic). Every outside name goes to a local proxy, and a local server is addressed
// directly as well: neither may receive one request until the user agrees.
import {caseWorkspace} from './case-workspace.mjs';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {createServer} from 'node:http';
import {mkdtemp, rm, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {_electron as electron} from 'playwright-core';

// Without the last separator: on Windows it would escape the quote that ends the argument.
const desktop = path.resolve(fileURLToPath(new URL('../../', import.meta.url)));
const dir = await mkdtemp(path.join(tmpdir(), 'ft-nothing-outside-'));
const seen = [];
const server = createServer((req, res) => {
  seen.push(req.url);
  res.writeHead(200, {'content-type': 'text/html; charset=utf-8'}).end('<title>Synthetic page</title><p>Synthetic page</p>');
});
server.on('connect', (req, socket) => { seen.push('CONNECT ' + req.url); socket.destroy(); });
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const local = 'http://127.0.0.1:' + server.address().port;
const env = {...process.env, TMPDIR: dir, FT_HARNESS_TEST_GATE: dir};
delete env.ELECTRON_RUN_AS_NODE;
const until = async (read, description, ms = 45000) => {
  for (const end = Date.now() + ms; Date.now() < end;) { const value = await read(); if (value) return value; await delay(150); }
  throw Error(description);
};
// Each address says which file and which way asked for it.
const out = (file, way) => [`http://62220001-${way}.${file}.invalid/${way}`, `${local}/${file}/${way}`];
const twice = (file, way, write) => out(file, way).map(write).join('\n');
const pixel = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64');
const markdown = name => `# 预览 ${name}

${twice(name, 'image', url => `![图](${url})`)}

${twice(name, 'raw', url => `<img src="${url}"><iframe src="${url}"></iframe>`)}

[合成链接](${local}/${name}/link?account=62220001)
`;
const html = `<!doctype html><title>合成网页</title>
${twice('html', 'hint', url => `<link rel="dns-prefetch" href="${url}"><link rel="preconnect" href="${url}"><link rel="preload" as="image" href="${url}"><link rel="prefetch" href="${url}"><link rel="stylesheet" href="${url}">`)}
<meta http-equiv="refresh" content="0;url=${local}/html/refresh">
<link rel="stylesheet" href="beside.css">
<style>${twice('html', 'style', url => `@import url("${url}"); @font-face {font-family: F; src: url("${url}")} h1 {font-family: F; background: url("${url}")}`)}</style>
<h1>网页正文</h1><img id="beside" src="pic.png" alt="本地图片">
${twice('html', 'element', url => `<img src="${url}"><img srcset="${url} 2x"><picture><source srcset="${url}"><img></picture><video src="${url}" poster="${url}" autoplay></video><audio src="${url}" autoplay></audio>
<iframe src="${url}"></iframe><object data="${url}"></object><embed src="${url}"><input type="image" src="${url}"><table background="${url}"><td style="background:url('${url}')">格</table>
<svg><image href="${url}"/><use href="${url}#a"/></svg><form action="${url}"><button>送出</button></form><a id="go" href="${url}">外部链接</a>`)}
<noscript><p title="</noscript><link rel=preconnect href=${local}/html/mutated><img src=${local}/html/mutated>">隐藏</p></noscript>
<script>document.title = 'ran'; document.body.dataset.ran = 'yes';
for (const url of ${JSON.stringify(out('html', 'script'))}) { fetch(url, {mode: 'no-cors'}); navigator.sendBeacon(url); new Image().src = url; new WebSocket(url.replace('http', 'ws')); location.href = url; window.open(url); }
document.forms[0].submit();</script>`;
const svg = `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="80" height="40"><style>${twice('svg', 'style', url => `@import url("${url}");`)}</style>
<rect width="80" height="40" fill="#175CD3"/>${twice('svg', 'element', url => `<image xlink:href="${url}" width="9" height="9"/>`)}<script>fetch("${local}/svg/script")</script></svg>`;
let app;
const start = (...more) => electron.launch({args: [desktop, '--synthetic', '--agent-workbench', '--agent-workbench-acceptance', ...more,
  '--proxy-server=' + local, '--host-resolver-rules=MAP * 203.0.113.10, EXCLUDE 127.0.0.1, EXCLUDE localhost'], env,
  executablePath: process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop, 'package.json'))('electron')});
const canvas = () => until(() => app.context().pages().find(p => /case_id=/.test(p.url())), 'canvas missing');
const quiet = async (what, ms = 1500) => { await delay(ms); assert.deepEqual(seen, [], what + ' reached outside'); };
try {
  // 0. The start alone. Chromium fetches a spelling dictionary by itself where Windows has no spelling of its own for
  // the app's language, so this start is in French, which the build machine lacks.
  app = await start('--lang=fr');
  await canvas();
  await quiet('the start', 5000);
  await app.close();

  app = await start();
  await app.evaluate(({shell}) => { globalThis.ftExternal = []; shell.openExternal = async url => { globalThis.ftExternal.push(url); }; });
  const opened = () => app.evaluate(() => globalThis.ftExternal);
  const page = await canvas();
  await page.waitForFunction(() => window.FundsAgentPanel?.toggle);
  await page.evaluate(() => { if (document.getElementById('agentPreviewDock').hidden) window.FundsAgentPanel.toggle(); });
  const chat = await until(() => page.frames().find(f => /\/__agent\/[0-9a-f-]{36}\/$/.test(f.url())), 'conversation missing');
  await chat.waitForFunction(() => Boolean(window.FundsHarnessEmbed), null, {timeout: 45000});
  const question = page.locator('dialog.feedback-confirm[open]');

  // 1. An answer: the case's own picture shows, an outside one shows its address.
  const work = await caseWorkspace(app);
  await writeFile(path.join(work, 'pic.png'), pixel);
  const composer = chat.locator('[data-conversation-variant=main] [data-composer-input][contenteditable="true"]').first();
  await until(async () => {
    await composer.click(); await composer.fill('FT-OUTSIDE-PICTURE ' + local);
    await delay(500); return (await composer.innerText()).trim() === 'FT-OUTSIDE-PICTURE ' + local;
  }, 'the composer did not keep the message');
  await composer.press('Enter');
  const link = chat.locator('a').filter({hasText: '合成链接'}).first();
  await link.waitFor({state: 'visible', timeout: 45000});
  await until(() => chat.evaluate(() => [...document.images].some(i => i.alt === '本地图片' && i.naturalWidth === 1)), 'the case\'s own picture did not show in the answer', 15000);
  await quiet('an answer');
  assert.deepEqual(await chat.locator('[data-ft-picture]').evaluateAll(all => all.map(node => node.dataset.ftPicture)),
    ['http://62220001.pic.invalid/answer.png', 'https://pic.invalid/answer.png?q=62220001', local + '/answer/62220001.png']);
  if (process.env.FT_SHOTS) await page.screenshot({path: path.join(process.env.FT_SHOTS, 'answer.png')});

  // 2. Files of the case.
  await writeFile(path.join(work, 'beside.css'), `h1 {color: rgb(1, 2, 3); background: url(${local}/html/beside)}`);
  await writeFile(path.join(work, 'page.md'), markdown('md'));
  await writeFile(path.join(work, 'page.html'), html);
  await writeFile(path.join(work, 'draw.svg'), svg);
  await writeFile(path.join(work, 'mail.eml'), 'Subject: synthetic\nContent-Type: text/html; charset=utf-8\n\n' + html);
  execFileSync(env.FUNDS_TRACE_PYTHON, ['-c', `
import sys, zipfile
from pathlib import Path
work, local = Path(sys.argv[1]), sys.argv[2]
rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
def pack(name, parts):
    with zipfile.ZipFile(work / name, 'w') as out:
        for part, text in parts.items(): out.writestr(part, '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' + text)
def rels(*rows): return '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + ''.join(rows) + '</Relationships>'
def one(i, kind, target, mode=''): return f'<Relationship Id="rId{i}" Type="{rel}/{kind}" Target="{target}"{mode}/>'
outside = ' TargetMode="External"'
types = lambda rows: '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>' + ''.join(f'<Override PartName="{p}" ContentType="application/vnd.openxmlformats-officedocument.{t}+xml"/>' for p, t in rows) + '</Types>'
picture = '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:nvPicPr><pic:cNvPr id="1" name="p"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:link="rId1"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="900000" cy="900000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
pack('note.docx', {
  '[Content_Types].xml': types([('/word/document.xml', 'wordprocessingml.document.main')]),
  '_rels/.rels': rels(one(1, 'officeDocument', 'word/document.xml')),
  'word/_rels/document.xml.rels': rels(one(1, 'image', local + '/docx/picture', outside), one(2, 'hyperlink', local + '/docx/link', outside)),
  'word/document.xml': f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="{rel}" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"><w:body><w:p><w:r><w:t>Word body text</w:t></w:r></w:p><w:p><w:r><w:drawing><wp:inline><wp:extent cx="900000" cy="900000"/><wp:docPr id="1" name="p"/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">{picture}</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p></w:body></w:document>'})
`, work, local]);
  const sessionId = await until(() => page.evaluate(() => window.agentPreviewDock.previewSession()), 'case session missing');
  const show = async name => {
    await page.evaluate(async ([name, id]) => {
      await window.FundsAgentOutputs.refresh(true);
      await window.FundsAgentOutputs.openTarget({sessionId: id, address: 'dsh-resource://file/session/' + id + '/' + name});
    }, [name, sessionId]);
    const frame = await until(() => page.frames().find(f => f.url().includes('ft-preview') && f.url().includes(name)), name + ' did not open');
    await frame.locator('[data-textpreview-url$="' + name + '"]:visible').waitFor({timeout: 45000});
    return frame;
  };
  const files = await show('page.md');
  await files.getByText('预览 md').first().waitFor();
  await until(() => files.locator('[data-ft-picture]').count(), 'an outside picture does not show its address', 15000);
  await quiet('a Markdown preview');
  await show('page.html');
  const saved = files.locator('iframe[data-html-preview]:visible').contentFrame();
  await saved.getByRole('heading', {name: '网页正文'}).waitFor();
  await quiet('an HTML preview', 3000);
  const inside = files.childFrames().find(f => f.url() === 'about:srcdoc');
  assert.deepEqual(await inside.evaluate(() => ({ran: document.body.dataset.ran ?? '', picture: document.getElementById('beside').naturalWidth,
    colour: getComputedStyle(document.querySelector('h1')).color, address: document.getElementById('go').title, links: document.links.length,
    left: document.querySelectorAll('script,link,iframe,object,embed,meta[http-equiv=refresh]').length})),
  {ran: '', picture: 1, colour: 'rgb(1, 2, 3)', address: out('html', 'element')[0], links: 0, left: 0});
  assert.ok((await saved.locator('body').innerText()).includes(local + '/html/element'), 'an outside picture shows its address');
  if (process.env.FT_SHOTS) await page.screenshot({path: path.join(process.env.FT_SHOTS, 'html.png')});
  for (const name of ['draw.svg', 'mail.eml', 'note.docx']) { await show(name); await quiet(name, 2500); }
  if (process.env.FT_SHOTS) await page.screenshot({path: path.join(process.env.FT_SHOTS, 'docx.png')});

  // 3. Links. Nothing goes out until the user has seen the whole address and agreed; closing the question is a no.
  const address = local + '/link/62220001?name=synthetic';
  await link.click();
  await question.waitFor();
  assert.equal(await question.locator('p').innerText(), address);
  if (process.env.FT_SHOTS) await page.screenshot({path: path.join(process.env.FT_SHOTS, 'link.png')});
  await page.keyboard.press('Escape');
  await question.waitFor({state: 'detached'});
  await quiet('a refused link');
  await show('page.md');
  await files.locator('[data-document-markdown]:visible a').filter({hasText: '合成链接'}).first().click();
  await question.waitFor();
  assert.equal(await question.locator('p').innerText(), local + '/md/link?account=62220001');
  await question.getByRole('button', {name: '取消'}).click();
  await quiet('a refused link in a file');
  assert.deepEqual(await opened(), []);
  await files.locator('[data-document-markdown]:visible a').filter({hasText: '合成链接'}).first().click();
  await question.getByRole('button', {name: '打开'}).click();
  await until(async () => (await opened()).length, 'an agreed link did not open');
  assert.deepEqual(await opened(), [local + '/md/link?account=62220001']);
  await quiet('a link opened in the system browser');
  await link.click();
  await question.getByRole('button', {name: '打开'}).click();
  await until(() => seen.length, 'an agreed link did not open in the browser tab');
  assert.deepEqual([...new Set(seen)], ['/link/62220001?name=synthetic']);
  // The same page opened in the system browser from the browser tab needs no second question.
  const tab = await until(() => page.frames().find(f => f.url().includes('ft-preview') && f.url().includes('browser')), 'browser tab missing');
  // By key: in a small window, as on a build machine, the Agent panel lies over the right end of this toolbar.
  await tab.getByRole('button', {name: '在系统浏览器中打开'}).press('Enter');
  await until(async () => (await opened()).length === 2, 'the shown page did not open in the system browser');
  assert.equal(await question.count(), 0);
  seen.length = 0;

  // 4. The app's own pages: whatever ends up in them, the policy they are served with holds.
  const panel = page.frames().find(f => f.url().includes('/__agent/ui/index.html'));
  assert.ok(panel, 'the Agent panel is there');
  for (const frame of [page, chat, panel]) await frame.evaluate(urls => {
    for (const url of urls) {
      new Image().src = url; void fetch(url, {mode: 'no-cors'}).catch(() => {}); navigator.sendBeacon(url);
      try { new WebSocket(url.replace('http', 'ws')); } catch {}
      const box = document.createElement('div');
      box.innerHTML = `<link rel=stylesheet href="${url}"><link rel=prefetch href="${url}"><link rel=preload as=image href="${url}"><style>@import url("${url}")</style><video src="${url}"></video><i style="background:url('${url}')">.</i><form action="${url}" target="_self"></form>`;
      document.body.append(box); box.querySelector('form').submit();
      const script = document.createElement('script'); script.src = url; document.body.append(script);
      setTimeout(() => { box.remove(); script.remove(); }, 1000);
    }
  }, out('app', 'page'));
  await quiet('the app\'s own page');
  assert.ok(/case_id=/.test(page.url()), 'the app stayed on its page');
  console.log('nothing went outside before a yes');
} finally {
  await app?.close();
  server.close();
  await rm(dir, {recursive: true, force: true});
}
