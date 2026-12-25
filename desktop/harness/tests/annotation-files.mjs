// Real file viewers, the ordinary session composer and the accepted model request share one synthetic case.
import {caseWorkspace} from './case-workspace.mjs';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import path from 'node:path';
import {mkdtemp,mkdir,writeFile,rm} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {tmpdir} from 'node:os';
import {createRequire} from 'node:module';
import {setTimeout as delay} from 'node:timers/promises';
import {_electron as electron} from 'playwright-core';
const desktop=fileURLToPath(new URL('../../',import.meta.url)),tmp=await mkdtemp(path.join(tmpdir(),'ft-annotation-files-'));
const env={...process.env,TMPDIR:tmp,FT_HARNESS_TEST_GATE:tmp}; delete env.ELECTRON_RUN_AS_NODE;
async function until(fn,desc,ms=45000) {for (let i=0;i<ms/200;i++) {const val=await fn();if(val)return val;await delay(200);}throw Error(desc);}
let app;
try {
app=await electron.launch({args:[desktop,'--synthetic','--agent-workbench','--agent-workbench-acceptance'],executablePath:createRequire(path.join(desktop,'package.json'))('electron'),env});
const page=await until(()=>app.context().pages().find(p=>p.url().includes('case_id=')),'canvas');
await page.waitForFunction(()=>window.FundsAgentPanel?.toggle); await page.evaluate(()=>{if (document.getElementById("agentPreviewDock")?.hidden) window.FundsAgentPanel.toggle();}); await page.waitForFunction(()=>window.agentPreviewDock);
const sessionId=await until(()=>page.evaluate(()=>window.agentPreviewDock.previewSession()),'case session');
const work = await caseWorkspace(app);
await mkdir(work,{recursive:true});await writeFile(path.join(work,'quote.md'),'# 选区\n\nA distinct synthetic sentence in the current file.\n');await writeFile(path.join(work,'grid.csv'),'城市,数值\n成都,120\n武汉,345\n');
execFileSync(process.env.FUNDS_TRACE_PYTHON, ['-c', `
import openpyxl, sys
from pathlib import Path
dest = Path(sys.argv[1])
book = openpyxl.Workbook()
sheet = book.active
sheet.title = '甲组'
book.create_sheet('乙组').append(['另一张表','不要引用'])
for row in [['编号','值'],['0012','0.3330'],['0013',123]]: sheet.append(row)
for col,(v,fmt) in enumerate([(0.375,'0.0%'), (42,'000000'), (987654,'"仅显示标签"'), (45292,'yyyy-mm-dd')],1):
    cell = sheet.cell(4,col,v)
    cell.number_format = fmt
sheet.cell(4,5,'不应引用的隐藏列')
sheet.column_dimensions['E'].hidden=True
sheet.cell(5,2,'不应引用的隐藏行')
sheet.cell(4,6,-1234567.89).number_format='#,##0.00'
sheet.column_dimensions['F'].width=6
sheet.column_dimensions['C'].width=11
sheet.row_dimensions[5].hidden=True
book.save(dest/'grid.xlsx')
data=bytearray(b'%PDF-1.4\\n')
offsets=[0]
stream=b'BT /F1 16 Tf 70 720 Td (Synthetic file text.) Tj ET'
objects=[b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
 b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 500 800] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
 b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>', b'<< /Length %d >>\\nstream\\n'%len(stream)+stream+b'\\nendstream']
for i,obj in enumerate(objects,1):
    offsets.append(len(data))
    data+=b'%d 0 obj\\n'%i+obj+b'\\nendobj\\n'
start=len(data)
data+=b'xref\\n0 6\\n0000000000 65535 f \\n'
for off in offsets[1:]: data+=b'%010d 00000 n \\n'%off
data+=b'trailer\\n<< /Size 6 /Root 1 0 R >>\\nstartxref\\n%d\\n%%%%EOF'%start
(dest/'pages.pdf').write_bytes(data)
`,work]);
const chat = page.frameLocator('#agentPreviewDock iframe:not([hidden])').first().frameLocator('.harness-live');
const detail=chat.locator('.ft-annotation-detail');
async function note(text) {
  const field=frame.getByRole('textbox',{name:'注释内容'});
  await field.waitFor({timeout:4000});
  assert.ok(await field.evaluate(el=>document.hasFocus() && document.activeElement===el));
  await page.keyboard.insertText(text);
  await frame.getByRole('button',{name:'确认注释'}).click();
}
await page.evaluate(()=>window.FundsAgentOutputs.refresh(true));await delay(400);
async function open(name){await page.evaluate(([n,id])=>window.FundsAgentOutputs.openTarget({address:'dsh-resource://file/session/'+id+'/'+encodeURIComponent(n),sessionId:id}),[name,sessionId]);
const f=await until(()=>page.frames().find(f=>f.url().includes('ft-preview')),'preview');
await f.locator('[data-textpreview-url$="'+name+'"]:visible').waitFor();return f;}
let frame=await open('quote.md');
const para=frame.locator('[data-document-markdown] p:visible').first();await para.waitFor();
await page.locator('.op-frame:not(.op-tools)').waitFor({state:'visible'});
await page.waitForFunction(()=>!!window.agentPreviewDock.annotationTarget());
await frame.evaluate(()=>document.fonts.ready.then(()=>true));
const textBounds=await para.evaluate(p=>{const t=p.firstChild,r=new Range();r.setStart(t,0);r.setEnd(t,20);return r.getBoundingClientRect().toJSON();});
const fb=await (await frame.frameElement()).boundingBox();
await page.mouse.move(fb.x+textBounds.x+0.5,fb.y+textBounds.y+4);
await page.mouse.down();await page.mouse.move(fb.x+textBounds.right,fb.y+textBounds.y+4,{steps:10});await page.mouse.up();
await frame.getByRole('button',{name:'写注释'}).click({timeout:6000});
await note('来源批注');
await page.waitForFunction(()=>window.agentPreviewDock.annotationTarget()?.draft.items().length===1);const ref=await page.evaluate(()=>window.agentPreviewDock.annotationTarget()?.draft.items()[0]);
assert.equal(ref.source.excerpt,'A distinct synthetic');
// Use the native file input in both themes. A reference must share the file
// rail, never appear twice or replace unrelated uploaded files.
const attachments=chat.locator('[data-conversation-variant=main] [data-slot="conversation.input.attachments"]');
await chat.locator('input[type=file]').first().setInputFiles([path.join(work,'quote.md'),path.join(work,'pages.pdf')]);
const tiles=attachments.locator('[class*="_card"],.ft-note-tile');
await tiles.nth(2).waitFor({timeout:10000});
for (const theme of ['light','dark']) {
  await page.evaluate(theme=>window.FundsAppearance.save({...window.FundsAppearance.get(),theme}),theme);
  await chat.locator('html[data-ft-theme="'+theme+'"]').waitFor({state:'attached',timeout:5000});
  const boxes=await tiles.evaluateAll(nodes=>nodes.map(el=>{
    const style=getComputedStyle(el), box=el.getBoundingClientRect();
    return {x:box.x,y:box.y,width:box.width,height:box.height,fill:style.backgroundColor,border:style.boxShadow,
      face:getComputedStyle(el.closest('[data-composer-card]')).backgroundColor};
  }));
  assert.equal(boxes.length,3);
  for (const [i,box] of boxes.entries()) {
    assert.equal(box.width,56);assert.equal(box.height,56);
    assert.equal(box.y,boxes[0].y);assert.equal(box.x,boxes[0].x+i*64);
    assert.equal(box.fill,boxes[0].fill);assert.equal(box.border,boxes[0].border);
    assert.notEqual(box.fill,box.face);assert.notEqual(box.border,'none');
  }
  assert.equal(await chat.locator('[data-composer-input] [data-composer-chip=fundstrace-annotations]').isVisible(),false);
}
await attachments.locator('.ft-note-tile').click({position:{x:3,y:28}});
await detail.getByRole('button',{name:'编辑注释'}).waitFor({timeout:5000});
await page.keyboard.press('Escape');
await attachments.getByRole('button',{name:'移除文件 quote.md'}).click();
await attachments.getByRole('button',{name:'移除文件 pages.pdf'}).click();
await attachments.getByRole('button',{name:'1 条注释',exact:true}).waitFor();
await frame.getByRole('button',{name:'引用 1'}).focus();await frame.getByRole('tooltip').filter({hasText:'来源批注'}).waitFor();
await frame.getByRole('button',{name:'引用 1'}).click();
const inline=frame.getByRole('textbox',{name:'注释内容'});
assert.equal(await inline.inputValue(),'来源批注');
assert.equal(await frame.evaluate(()=>[...CSS.highlights.get('ft-reference')][0].toString()),'A distinct synthetic');
await inline.fill('这次修改不保存');
await inline.press('Escape');
assert.equal(await frame.evaluate(()=>CSS.highlights.has('ft-reference')),false);
await attachments.getByRole('button',{name:'1 条注释',exact:true}).click();
await detail.getByText('来源批注',{exact:true}).waitFor();
await detail.getByRole('button',{name:'定位',exact:true}).click();
await frame.waitForFunction(()=>document.activeElement?.matches('.ft-ref-pin'));
frame=await open('grid.csv');
const grid=frame.locator('[data-excel-preview]:visible').first();await grid.waitFor();
const cell=grid.locator('.fortune-cell-area').first();await cell.waitFor();await delay(250);
const b=await cell.boundingBox();
await page.mouse.move(b.x+10,b.y+30);await page.mouse.down();await page.mouse.move(b.x+130,b.y+54,{steps:10});await page.mouse.up();
await frame.getByRole('button',{name:'引用到对话'}).click({timeout:8000});
await page.waitForFunction(()=>window.agentPreviewDock.annotationTarget()?.draft.items().length===2);const range=await page.evaluate(()=>window.agentPreviewDock.annotationTarget()?.draft.items().at(-1).source);
assert.equal(range.resource.endsWith('grid.csv'),true);assert.equal(JSON.parse(range.locator).type,'sheet');assert.match(range.excerpt,/A2 = 成都/);assert.match(range.excerpt,/B3 = 345/);
frame=await open('grid.xlsx');
const excel=frame.locator('[data-excel-preview]:visible').first();await excel.waitFor({timeout:30000});
const plane=excel.locator('.fortune-cell-area');const r=await plane.boundingBox();
await page.mouse.move(r.x+10,r.y+30);await page.mouse.down();await page.mouse.move(r.x+130,r.y+54,{steps:12});await page.mouse.up();
await frame.getByRole('button',{name:'引用到对话'}).click({timeout:6000});await page.waitForFunction(()=>window.agentPreviewDock.annotationTarget()?.draft.items().length===3);
const xRange=await page.evaluate(()=>window.agentPreviewDock.annotationTarget()?.draft.items().at(-1).source);assert.match(xRange.excerpt,/A2 = 0012/);assert.match(xRange.excerpt,/B3 = 123/);
const rowBox=await excel.locator('.fortune-row-header').boundingBox();await page.mouse.click(rowBox.x+10,r.y+30);
await frame.getByRole('button',{name:'写注释'}).click();await note('选中这一行');await page.waitForFunction(()=>window.agentPreviewDock.annotationTarget()?.draft.items().length===4);
const rowSource=await page.evaluate(()=>window.agentPreviewDock.annotationTarget()?.draft.items().at(-1).source);assert.match(rowSource.excerpt,/A2 = 0012/);assert.doesNotMatch(rowSource.excerpt,/B3 =/);
const colBox=await excel.locator('.fortune-col-header').boundingBox();await page.mouse.click(r.x+125,colBox.y+5);
await frame.getByRole('button',{name:'引用到对话'}).click();await page.waitForFunction(()=>window.agentPreviewDock.annotationTarget()?.draft.items().length===5);
const colSource=await page.evaluate(()=>window.agentPreviewDock.annotationTarget()?.draft.items().at(-1).source);assert.match(colSource.excerpt,/B3 = 123/);assert.doesNotMatch(colSource.excerpt,/A2 =|不应引用的隐藏行/);
// Compare formatted values from the actual grid's screen-reader representation
// to a quote of that same row, including its literal display mask.
const row4=await excel.locator('.fortune-row-header').boundingBox();
await page.mouse.click(row4.x+10,r.y+77);
await frame.getByRole('button',{name:'引用到对话'}).click();
await page.waitForFunction(()=>window.agentPreviewDock.annotationTarget()?.draft.items().length===6);
const formatted=await page.evaluate(()=>window.agentPreviewDock.annotationTarget()?.draft.items().at(-1).source);
assert.match(formatted.excerpt,/37\.5%/);assert.match(formatted.excerpt,/000042/);assert.match(formatted.excerpt,/仅显示标签/);assert.match(formatted.excerpt,/2024-01-01/);assert.match(formatted.excerpt,/F4 = -1,234,567\.89/);assert.doesNotMatch(formatted.excerpt,/987654|不应引用的隐藏列|不要引用/);
for (const [index,expected] of ['37.5%','000042','仅显示标签','2024-01-01'].entries()) {
 await page.mouse.click(r.x+[15,88,165,260][index],r.y+77);
 const shown=await excel.locator('#sr-selection').textContent();
 assert.ok(shown.includes(expected),'visible selected cell '+index+' = '+shown);
}
await excel.locator('.luckysheet-sheets-item-name').filter({hasText:'乙组'}).click();
await excel.locator('.luckysheet-sheets-item-active').filter({hasText:'乙组'}).waitFor();
await chat.getByRole('button',{name:'6 条注释',exact:true}).click();
await detail.locator('article').last().getByRole('button',{name:'定位'}).click();
await excel.locator('.luckysheet-sheets-item-active').filter({hasText:'甲组'}).waitFor();
await frame.locator('.ft-ref-pin[aria-label="引用 6"]:focus').waitFor();
frame=await open('pages.pdf');const pdf=frame.locator('[data-pdf-page] [data-document-zoom-surface]').first();await pdf.waitFor();
assert.equal(await frame.getByRole('button',{name:'框选区域'}).count(),0);
await delay(450);
const p=await pdf.boundingBox();
await page.mouse.move(p.x+100,p.y+220);await page.mouse.down();await page.mouse.move(p.x+210,p.y+255,{steps:6});await page.mouse.up();
await frame.getByRole('button',{name:'写注释'}).click({timeout:7000});
const regionBox=frame.locator('.ft-ref-box[data-region]:visible');
const area=await regionBox.boundingBox({timeout:3000});
assert.ok(area && Math.abs(area.width-110)<=1 && Math.abs(area.height-35)<=1,'PDF outline remains while writing');
await note('查看这个区域');
const pdfPin=frame.getByRole('button',{name:'引用 7',exact:true});
await pdfPin.hover();
await frame.locator('.ft-ref-highlight[data-region]:visible').waitFor({timeout:3000});
await pdfPin.click();
const recalled=await frame.locator('.ft-ref-highlight:visible').boundingBox();
for (const key of ['x','y','width','height']) assert.ok(Math.abs(recalled[key]-area[key])<=1,key);
await frame.getByRole('button',{name:'取消',exact:true}).click();
assert.equal(await frame.locator('.ft-ref-highlight:visible').count(),0);
await chat.getByRole('button',{name:'7 条注释',exact:true}).click();
await detail.locator('article').last().getByRole('button',{name:'编辑注释'}).click();
const selectedImage = detail.getByRole('img',{name:'选区预览'});
await selectedImage.waitFor({timeout:6000});
assert.ok(await selectedImage.evaluate(async img=>{await img.decode();return img.naturalWidth > 0 && img.naturalHeight > 0;}));
const controlsVisible = await detail.evaluate(async card => {
  await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
  const footer=card.querySelector('.ft-note-actions').getBoundingClientRect();
  const bounds=card.getBoundingClientRect();
  return footer.bottom<=bounds.bottom && footer.top>=bounds.top;
});
assert.ok(controlsVisible,'the selected region preview must leave both comment actions visible');
await detail.getByRole('button',{name:'附上选区图'}).click();
await detail.getByRole('button',{name:'移除选区图'}).click({timeout:6000});
await detail.getByRole('button',{name:'附上选区图'}).click();
assert.equal(await detail.getByRole('textbox',{name:'注释内容'}).inputValue(),'查看这个区域');
await detail.getByRole('button',{name:'保存'}).click();
await page.waitForFunction(()=>window.agentPreviewDock.annotationTarget()?.draft.items().at(-1)?.source.resource.endsWith('pages.pdf'));
const region=await page.evaluate(()=>window.agentPreviewDock.annotationTarget()?.draft.items().at(-1).source);
assert.match(region.location,/第 1 页/);assert.equal(JSON.parse(region.locator).type,'region');
const pdfText=frame.getByText('Synthetic file text.',{exact:true}).first();
await pdfText.scrollIntoViewIfNeeded();
const line=await pdfText.boundingBox();
await page.mouse.move(line.x+0.4,line.y+line.height/2);await page.mouse.down();
await page.mouse.move(line.x+line.width-0.2,line.y+line.height/2,{steps:14});await page.mouse.up();
await frame.getByRole('button',{name:'引用到对话'}).click();
await page.waitForFunction(()=>window.agentPreviewDock.annotationTarget()?.draft.items().length===8);
assert.match(await page.evaluate(()=>window.agentPreviewDock.annotationTarget().draft.items().at(-1).source.excerpt),/^Synthetic file text/);
// A number wider than its column is drawn and spoken as ###; its quote carries the full display value.
frame=await open('grid.xlsx');await excel.waitFor();await delay(450);
const at=await plane.boundingBox();await page.mouse.click(at.x+345,at.y+77);
assert.match(await excel.locator('#sr-selection').textContent(),/#{3,}/);
await frame.getByRole('button',{name:'引用到对话'}).click({timeout:6000});
await page.waitForFunction(()=>window.agentPreviewDock.annotationTarget()?.draft.items().length===9);
assert.equal(await page.evaluate(()=>window.agentPreviewDock.annotationTarget().draft.items().at(-1).source.excerpt),'-1,234,567.89');
const composer=chat.locator('[data-conversation-variant=main] [data-composer-input]').first();
await composer.click();await composer.press('End');await composer.pressSequentially('FT-FILE-ANNOTATION');await composer.press('Enter');
await chat.getByText('文件选区送达 11111111',{exact:true}).waitFor({timeout:30000});
console.log('Markdown, CSV selection, Excel row/column and displayed formats, and PDF region reached the model through the native composer.');
}finally {await app?.close();await rm(tmp,{recursive:true,force:true});}
