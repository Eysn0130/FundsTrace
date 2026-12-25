// Real file preview, synthetic workspace and the workbench confirmation dialog.
// Never inject file contents into the renderer's save request.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFile,readdir,writeFile,mkdtemp,rm,utimes} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {_electron as electron} from 'playwright-core';
import {caseWorkspace} from './case-workspace.mjs';

const desktop=fileURLToPath(new URL('../../',import.meta.url));
const dir=await mkdtemp(path.join(tmpdir(),'ft-file-versions-'));
const env={...process.env,FT_HARNESS_TEST_GATE:dir,TMPDIR:dir};
delete env.ELECTRON_RUN_AS_NODE;
async function until(read) {
  for(let i=0;i<300;i++) {
    const result=await read();
    if(result)return result;
    await delay(100);
  }
  throw Error('Timed out waiting for '+read);
}
let app;
try {
  app=await electron.launch({args:[desktop,'--synthetic','--agent-workbench','--agent-workbench-acceptance'],env,
    executablePath:process.env.FT_ELECTRON_BINARY||createRequire(path.join(desktop,'package.json'))('electron')});
  const page=await until(()=>app.context().pages().find(p=>p.url().includes('case_id=')));
  await page.waitForFunction(()=>!!window.FundsAgentPanel);
  if (await page.locator('#agentPreviewDock').isHidden()) await page.evaluate(()=>window.FundsAgentPanel.toggle());
  const session=await until(()=>page.evaluate(()=>window.agentPreviewDock.previewSession()));
  const work=await caseWorkspace(app);
  const respond=async label=>{
    const dialog=page.locator('dialog.feedback-confirm:modal');
    await dialog.waitFor({state:'visible',timeout:5000});
    const closing=(await dialog.locator('h2').innerText()).includes('关闭');
    assert.deepEqual(await dialog.locator('button').allTextContents(),
      closing ? ['取消','不保存','保存'] : ['取消','替换并保存']);
    assert.equal(await dialog.locator('button:focus').textContent(),'取消');
    assert.match(await dialog.locator('p').innerText(),/report\.(md|png)/);
    const colors=await dialog.evaluate(el=>{
      const probe=document.createElement('div');probe.style.background='var(--surface)';
      el.append(probe);const palette=getComputedStyle(probe).backgroundColor;probe.remove();
      return [palette,getComputedStyle(el).backgroundColor];
    });
    assert.equal(colors[1],colors[0],'dialog follows application surface');
    await dialog.getByRole('button',{name:label,exact:true}).click();
    await dialog.waitFor({state:'hidden'});
  };
  const preview=page.frameLocator('.op-frame:not(.op-tools)');
  const images=await page.evaluate(()=>[80,140].map((width,i)=>{
    const c=document.createElement('canvas');
    c.width=width;c.height=80;
    const context=c.getContext('2d');
    context.fillStyle=i?'#35946e':'#3961d0';context.fillRect(0,0,width,80);
    return c.toDataURL().split(',')[1];
  }));
  for(const ext of ['md','png']){
    await page.evaluate(theme=>window.FundsAppearance.apply({...window.FundsAppearance.get(),theme}),ext==='md'?'dark':'light');
    const name='report.'+ext,file=path.join(work,name);
    const [a,b]=ext==='png'?images.map(s=>Buffer.from(s,'base64')):[Buffer.from('# Earlier'),Buffer.from('# Latest')];
    await writeFile(file,a);
    await page.evaluate(async ([id,name])=>{
      await window.FundsAgentOutputs.refresh(true);
      await window.FundsAgentOutputs.openTarget({sessionId:id,address:'dsh-resource://file/session/'+id+'/'+name});
    },[session,name]);
    const root=preview.locator('[data-textpreview-url$="'+name+'"]:visible');
    const bar=root.getByRole('toolbar',{name:'文件版本'});
    const prev=bar.getByRole('button',{name:'上一版'}),next=bar.getByRole('button',{name:'下一版'}),save=bar.getByRole('button',{name:'保存'});
    const shown=async latest=>{
      if(ext==='png') await until(()=>root.locator('[data-image-preview] img').evaluate((img,width)=>img.complete&&img.naturalWidth===width,latest?140:80));
      else await root.getByText(latest?'Latest':'Earlier',{exact:true}).waitFor();
    };
    await shown(false);
    await until(async()=>await save.getAttribute('aria-disabled')==='false');
    assert.equal(await prev.getAttribute('aria-disabled'),'true');
    await writeFile(file,b);
    await shown(true);
    await until(async()=>await prev.getAttribute('aria-disabled')==='false');
    // A metadata-only update must refresh the ownership token without
    // creating a duplicate visual version.
    const snapshot=page.waitForResponse(r=>r.url().endsWith('/__agent/outputs/version') && r.status()===200);
    const later=new Date(Date.now()+2000);
    await utimes(file,later,later);
    assert.ok((await (await snapshot).json()).token);
    await until(async()=>await prev.getAttribute('aria-disabled')==='false');
    await prev.hover();
    await preview.getByRole('tooltip').filter({hasText:'查看上一版'}).waitFor({timeout:3000});
    await prev.click();await shown(false);
    assert.equal(await save.getAttribute('data-saved'),null);
    assert.deepEqual(await readFile(file),b);
    await next.click();await shown(true);
    await prev.click();await shown(false);
    await save.click();await respond('取消');
    await until(async()=>await save.getAttribute('aria-disabled')==='false');
    assert.deepEqual(await readFile(file),b);
    await save.click();await respond('替换并保存');
    await until(async()=>a.equals(await readFile(file)));
    await page.getByText('已保存，原版本已保留',{exact:true}).first().waitFor();
    const backup=(await readdir(work)).find(f=>f.startsWith('report（保存前-')&&f.endsWith('.'+ext));
    assert.ok(backup);
    assert.deepEqual(await readFile(path.join(work,backup)),b);
    await until(async()=>await next.getAttribute('aria-disabled')==='false'&&await prev.getAttribute('aria-disabled')==='true');
    await next.click();await shown(true);
    assert.deepEqual(await readFile(file),a);
    await save.click();await respond('替换并保存');
    await until(async()=>b.equals(await readFile(file)));
    await until(async()=>await save.getAttribute('data-saved')!==null && await next.getAttribute('aria-disabled')==='true');
    const color=await save.evaluate(el=>getComputedStyle(el).color);
    const [r,g,bChannel]=color.match(/\d+/g).map(Number);
    assert.ok(g>r && g>bChannel,'saved icon is green: '+color);
    assert.equal(await bar.innerText(),'');
    const selected=preview.locator('[data-dockkit-tab][aria-selected=true]:visible').first();
    const tabId=await selected.getAttribute('data-dockkit-tab');
    const close=preview.locator('[data-dockkit-tab-close="'+tabId+'"]').first();
    if(ext==='md'){
      await bar.getByRole('button',{name:'编辑文件'}).click();
      const editor=root.getByRole('textbox',{name:'编辑文件内容'});
      await editor.fill('# 仅供预览');
      const cases=page.locator('#caseSelect');
      const before=await cases.inputValue();
      const other=await cases.evaluate(el=>Array.from(el.options).find(o=>o.value!==el.value && /^\d+$/.test(o.value))?.value);
      assert.ok(other);
      await page.evaluate(()=>window.FundsAppNavigation.show('home'));
      await cases.selectOption(other,{timeout:5000});
      await respond('取消');
      assert.equal(await cases.inputValue(),before);
      await page.evaluate(()=>window.FundsAppNavigation.show('outputs'));
      assert.equal(await editor.inputValue(),'# 仅供预览');
      await close.click();await respond('取消');
      assert.equal(await editor.inputValue(),'# 仅供预览');
      await root.getByRole('button',{name:'退出编辑'}).click();
      await respond('不保存');
      await editor.waitFor({state:'hidden'});
      assert.deepEqual(await readFile(file),b);
    }
    await prev.click();await shown(false);
    if (ext==='png') {
      const requestClose=()=>app.evaluate(({BrowserWindow},url)=>{
        BrowserWindow.getAllWindows().find(w=>w.contentView.children.some(v=>v.webContents?.getURL()===url)).close();
      },page.url());
      await requestClose();await respond('取消');
      await until(async()=>await save.getAttribute('aria-disabled')==='false');
      assert.equal(page.isClosed(),false);
      await app.evaluate(({app})=>app.quit());
      await respond('取消');
      await until(async()=>await save.getAttribute('aria-disabled')==='false');
      assert.equal(page.isClosed(),false,'cancelling quit keeps the preview and gateway alive');
    }
    await close.click();await respond('取消');
    await until(async()=>await save.getAttribute('aria-disabled')==='false');
    await shown(false);
    assert.deepEqual(await readFile(file),b);
    await close.click();await respond(ext==='md'?'不保存':'保存');
    await root.waitFor({state:'hidden'});
    assert.deepEqual(await readFile(file),ext==='md'?b:a);
    console.log('Versions and close decisions passed:',ext);
  }
  // An editor's save gives every cell the explicit alignment "general". Names must still stop at a filled neighbour,
  // amounts stay right-aligned, and a number wider than its column shows ###.
  const ledger=path.join(work,'ledger.xlsx');
  const writeLedger=saved=>execFileSync(process.env.FUNDS_TRACE_PYTHON,['-c',`
import openpyxl, sys
from openpyxl.styles import Alignment
book=openpyxl.Workbook()
sheet=book.active
saved=sys.argv[2]=='saved'
name='合成测试有限责任公司' if saved else None
for row in [['户名','金额','说明','窄列'],[name,12345.67,None,1234567.89],[name,-9876.5,None,2345678.9],[name,True,None,3456789]]: sheet.append(row)
for cell in ('B2','B3','D2','D3','D4'): sheet[cell].number_format='#,##0.00'
sheet.column_dimensions['D'].width=6
if saved: sheet['C4']='改后'
for row in sheet.iter_rows():
    for cell in row: cell.alignment=Alignment(horizontal='general' if saved else None,vertical='bottom')
book.save(sys.argv[1])
`,ledger,saved?'saved':'first']);
  writeLedger(false);
  await page.evaluate(async id=>{
    await window.FundsAgentOutputs.refresh(true);
    await window.FundsAgentOutputs.openTarget({sessionId:id,address:'dsh-resource://file/session/'+id+'/ledger.xlsx'});
  },session);
  const accounts=preview.locator('[data-textpreview-url$="ledger.xlsx"]:visible');
  const plane=accounts.locator('.fortune-cell-area');
  const cell=async(column,row)=>{
    const box=await plane.boundingBox();
    await page.mouse.click(box.x+74*column+30,box.y+20*row+8);
  };
  const spoken=()=>accounts.locator('#sr-selection').textContent();
  const amounts=async()=>{
    await cell(0,0);
    await delay(500);
    const box=await plane.boundingBox();
    return page.screenshot({clip:{x:box.x+76,y:box.y+23,width:68,height:58}});
  };
  await plane.waitFor();
  await cell(2,3);
  await until(async()=>/C\. 4/.test(await spoken()));
  // Without the names nothing can cover the amounts.
  const uncovered=await amounts();
  writeLedger(true);
  await until(async()=>{
    if (!await plane.count()) return false;
    await cell(2,3);
    return (await spoken()).includes('改后');
  });
  assert.ok(uncovered.equals(await amounts()),'the saved amounts are whole and right-aligned beside long names');
  await cell(3,1);
  await until(async()=>/#{3,}/.test(await spoken()));
  // Read the copy as it leaves for the clipboard; the system clipboard is not used.
  const frame=await (await accounts.elementHandle()).ownerFrame();
  const copied=async()=>{
    await frame.evaluate(()=>{
      delete window.ftCopied;
      document.addEventListener('copy',event=>{window.ftCopied=document.activeElement.innerText;event.preventDefault();},{once:true});
    });
    await page.keyboard.press('ControlOrMeta+c');
    await until(()=>frame.evaluate(()=>window.ftCopied!==undefined));
    return (await frame.evaluate(()=>window.ftCopied)).trim().split(/\s+/);
  };
  assert.deepEqual(await copied(),['1,234,567.89']);
  // Two separate cells; the selection menu opens above, clear of the second one.
  await page.keyboard.down('ControlOrMeta');await cell(3,3);await page.keyboard.up('ControlOrMeta');
  assert.deepEqual(await copied(),['1,234,567.89','3,456,789.00']);
  console.log('Saved amounts stay whole and aligned beside long names; a number wider than its column shows ### and copies in full.');
  // A CSV file holds only text and no widths: an amount or account must not be cut into another one.
  await writeFile(path.join(work,'plain.csv'),'账号,金额,摘要\n6222000011112222333,"12,345,678.90\t",合成测试有限责任公司往来款项说明\n');
  await page.evaluate(async id=>{
    await window.FundsAgentOutputs.refresh(true);
    await window.FundsAgentOutputs.openTarget({sessionId:id,address:'dsh-resource://file/session/'+id+'/plain.csv'});
  },session);
  const list=preview.locator('[data-textpreview-url$="plain.csv"]:visible');
  const widths=[];
  let left=(await list.locator('.fortune-cell-area').boundingBox()).x;
  for (let i=0;i<3;i++) {
    const top=(await list.locator('.fortune-cell-area').boundingBox()).y;
    await page.mouse.click(left+10,top+28);
    await until(async()=>(await list.locator('.fortune-name-box').textContent()).trim()==='ABC'[i]+'2');
    const box=await list.locator('.luckysheet-cell-selected').last().boundingBox();
    widths.push(box.width);left=box.x+box.width;
  }
  assert.ok(widths[0]>140 && widths[1]>90 && widths[2]<80,'CSV column widths '+widths);
  if (process.env.FT_VERSIONS_SHOTS) await page.screenshot({path:path.join(process.env.FT_VERSIONS_SHOTS,'csv.png')});
  console.log('CSV amounts and accounts stay whole; ordinary text keeps its column.');
  // The address-box Enter must commit A1 before moving, without inserting
  // a newline into B1. Reopen the new file outside the rendering engine.
  const file=path.join(work,'grid.xlsx');
  const python=source=>execFileSync(process.env.FUNDS_TRACE_PYTHON,['-c',source,file]);
  python(`
import openpyxl, sys
book=openpyxl.Workbook()
book.active.append(['original','untouched','=1+2'])
book.create_sheet('第二张')['A1']='unchanged'
book.save(sys.argv[1])
`);
  await page.evaluate(async id=>{
    await window.FundsAgentOutputs.refresh(true);
    await window.FundsAgentOutputs.openTarget({sessionId:id,address:'dsh-resource://file/session/'+id+'/grid.xlsx'});
  },session);
  const grid=preview.locator('[data-textpreview-url$="grid.xlsx"]:visible');
  await grid.locator('[data-excel-preview]').waitFor();
  await grid.locator('.fortune-zoom-button').last().click();
  await grid.locator('.fortune-zoom-container').filter({hasText:'110%'}).waitFor({timeout:4000});
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.equal(await preview.locator('.ft-ref-menu:visible').count(),0);
  const edit=grid.getByRole('button',{name:'编辑文件'});
  await until(async()=>await edit.getAttribute('aria-disabled')==='false');
  await edit.click();
  const studio=grid.locator('.ft-document-editor');
  await studio.locator('.ft-row-labels span').nth(10).waitFor({timeout:10000});
  const field=studio.getByLabel('单元格内容'),address=studio.getByLabel('单元格地址');
  // Synthetic clipboard events keep the system clipboard untouched.
  const oversized=element=>element.evaluate(input=>{
    const clipboardData=new DataTransfer();
    clipboardData.setData('text/plain','甲'.repeat(65537));
    return !input.dispatchEvent(new ClipboardEvent('paste',{clipboardData,bubbles:true,cancelable:true}));
  });
  await field.fill('新说明');
  assert.ok(await oversized(field));
  assert.equal(await field.inputValue(),'新说明');
  await address.fill('B1');
  await address.press('Enter');
  await until(async()=>await field.inputValue()==='untouched');
  await page.keyboard.press('Escape');
  assert.ok(await studio.getByRole('button',{name:'退出编辑'}).evaluate(b=>document.activeElement===b));
  await studio.getByRole('button',{name:'第二张'}).click();
  await studio.locator('[aria-pressed=true]').filter({hasText:'第二张'}).waitFor();
  await studio.getByRole('button',{name:'保存修改'}).click();
  await page.locator('dialog.feedback-confirm:modal').getByText('替换并保存').click();
  await studio.waitFor({state:'hidden'});
  python(`
import openpyxl, sys
book=openpyxl.load_workbook(sys.argv[1])
assert list(book.worksheets[0].values)[0]==('新说明','untouched','=1+2')
assert book['第二张']['A1'].value=='unchanged'
`);
  console.log('Spreadsheet headers, keyboard focus, sheet switch, draft address and formula readback passed.');
  // A page can extend behind the footer after scrolling. Its annotation
  // hit area must not intercept the layout buttons or the zoom controls.
  const word=path.join(work,'pages.docx');
  execFileSync(process.env.FUNDS_TRACE_PYTHON,['-c',`
import sys, zipfile
with zipfile.ZipFile(sys.argv[1], 'w', zipfile.ZIP_DEFLATED) as z:
    z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    z.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    pages='<w:p><w:r><w:t>甲 乙</w:t><w:br w:type="page"/><w:t>丙</w:t></w:r></w:p>'
    z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+pages+'</w:body></w:document>')
`,word]);
  await page.evaluate(async id=>{
    await window.FundsAgentOutputs.refresh(true);
    await window.FundsAgentOutputs.openTarget({sessionId:id,address:'dsh-resource://file/session/'+id+'/pages.docx'});
  },session);
  const doc=preview.locator('[data-textpreview-url$="pages.docx"]:visible');
  const footer=doc.locator('.ft-page-footer');
  await footer.filter({hasText:'共 2 页'}).waitFor({timeout:15000});
  await until(async()=>/共 2 页\s+3 字/.test(await footer.innerText()));
  const port=doc.locator('[data-document-zoom-scrollport]');
  await port.hover();
  await page.mouse.wheel(0,1100);
  await until(async()=>/第 2 页/.test(await footer.innerText()));
  const gap=()=>doc.locator('[data-pdf-preview]').evaluate(body=>parseFloat(getComputedStyle(body).gap));
  assert.ok(await gap()>0);
  await footer.getByRole('button',{name:'连页视图'}).click();
  assert.equal(await gap(),0);
  await footer.getByRole('button',{name:'分页视图'}).click();
  assert.ok(await gap()>0);
  console.log('Word page counter, whole-body character count and both layouts passed.');
  await doc.getByRole('button',{name:'编辑文件'}).click();
  const input=doc.getByRole('textbox',{name:'编辑文档'});
  await input.waitFor();
  await input.press('Control+End');
  await page.keyboard.insertText('保留草稿');
  assert.ok(await oversized(input));
  await doc.getByRole('button',{name:'保存修改'}).click();
  await page.locator('dialog.feedback-confirm:modal').getByText('替换并保存').click({timeout:8000});
  await input.waitFor({state:'hidden'});
  execFileSync(process.env.FUNDS_TRACE_PYTHON,['-c',`
import sys, zipfile, xml.etree.ElementTree as ET
with zipfile.ZipFile(sys.argv[1]) as z:
    text=''.join(ET.fromstring(z.read('word/document.xml')).itertext())
assert '保留草稿' in text and len(text)<100
`,word]);
  console.log('Rejected oversized paste retained the previous Word and spreadsheet edits.');
} catch(error) {
  await app?.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows().forEach(w=>w.destroy())).catch(()=>{});
  throw error;
} finally {
  await app?.close();
  await rm(dir,{recursive:true,force:true});
}
